"""The local web app's JSON API. `uv run audiobook serve` starts it on
127.0.0.1; the browser UI (static/) talks only to these endpoints.

Reads and quick text edits answer at once; anything that renders or assembles audio is a job
(web/jobs.py): the endpoint returns the job, the UI polls GET /api/jobs/{id}. Errors are
{"code", "message", "params"}: the UI words them in its own language from `code`.

Writes to a project's audio state (qa.json, track) all go through the queue, so two of them
never interleave; text edits are refused while a build of the same project is queued or
running (it may re-prep the text).
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Body, FastAPI, File, Form, Request, UploadFile
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import designer, recordings, voice_ops
from ..build import BuildOptions, build_project
from ..errors import AudiobookError, BuildError
from ..launcher import code_version
from ..lines import open_script
from ..project_ops import (
    create_project,
    delete_project,
    duplicate_project,
    list_projects,
    summary,
    update_settings,
)
from ..qa import Transcriber
from ..voices import list_voices, load_voice
from ..workspace import Workspace
from .jobs import Job, JobQueue
from .serialize import to_json

STATIC = Path(__file__).parent / "static"
AUDIO = {".wav", ".m4b", ".mp3", ".m4a"}
NOT_FOUND = {"project_not_found", "voice_not_found", "no_line", "no_chunk", "no_take",
             "job_not_found", "file_not_found", "session_not_found", "candidate_not_found",
             "recording_not_found"}
BUSY = {"project_busy", "session_busy", "voice_exists", "voice_in_use"}
LOCAL_HOSTS = ["127.0.0.1", "localhost", "testserver"]  # testserver: FastAPI's TestClient


def make_handlers(ws: Workspace):
    def project_dir(job: Job) -> Path:
        return ws.projects_root / job.project

    def transcriber() -> Transcriber:
        return Transcriber(ws.config["whisper_model"])  # loads on first use

    def build(job, progress):
        result = build_project(ws, project_dir(job), BuildOptions(**job.params), progress)
        for note in result.notes:
            progress.note(note)
        return to_json(result, ws)

    def render_line(job, progress):
        script = open_script(ws, project_dir(job), job.params.get("engine"))
        list(progress.track("render", [1]))  # one step: the UI shows "rendering"
        line = script.render_line(job.params["line"], transcriber())
        return _assembled(script, line)

    def new_take(job, progress):
        script = open_script(ws, project_dir(job), job.params.get("engine"))
        list(progress.track("render", [1]))
        line = script.new_take(job.params["line"], job.params.get("chunk", 0), transcriber())
        return _assembled(script, line)

    def pick(job, progress):
        script = open_script(ws, project_dir(job), job.params.get("engine"))
        p = job.params
        line = script.pick_take(p["line"], p["chunk"], p["attempt"])
        return _assembled(script, line)

    def assemble(job, progress):
        script = open_script(ws, project_dir(job), job.params.get("engine"))
        return _assembled(script, None)

    def _assembled(script, line) -> dict:
        """Reassemble when every line has audio (otherwise the UI shows what's missing)."""
        try:
            exported = script.assemble()
        except BuildError as e:
            if e.code != "lines_not_rendered":
                raise
            exported = None
        return {"line": to_json(line, ws) if line else None,
                "track": to_json(exported.path, ws) if exported else None}

    def design(job, progress):
        return to_json(designer.generate(ws, job.params["session"], job.params["seeds"],
                                         progress), ws)

    def sample(job, progress):
        list(progress.track("sample", [1]))
        return {"sample": to_json(voice_ops.try_voice(ws, job.params["voice"]), ws)}

    def transcribe(job, progress):
        p = job.params
        list(progress.track("check", [1]))
        return to_json(recordings.transcribe(ws, p["recording"], p["start"], p["end"],
                                             p["lang"]), ws)

    def clone(job, progress):
        p = job.params
        voice = recordings.make_voice(ws, p["recording"], p["start"], p["end"], p["transcript"],
                                      p["title"], p["lang"], p.get("description", ""), progress)
        return {"name": voice.name, "title": voice.title}

    return {"build": build, "render_line": render_line, "new_take": new_take, "pick": pick,
            "assemble": assemble, "design": design, "sample": sample,
            "transcribe": transcribe, "clone": clone}


class NoCacheStatic(StaticFiles):
    """Page files with `Cache-Control: no-cache`: without it the browser reused a stale
    projects.js after an update (heuristic caching, no request made), so a new button never
    showed up. no-cache still revalidates by ETag: an unchanged file is a 304."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


def create_app(ws: Workspace, queue: JobQueue | None = None, start_workers: bool = True
               ) -> FastAPI:
    if queue is None:
        from ..engines import unload_models

        queue = JobQueue(ws.projects_root / ".jobs", make_handlers(ws), on_idle=unload_models)
    version = {"version": code_version(), "pid": os.getpid(), "started": time.time()}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if start_workers:
            queue.start()
        yield
        queue.stop()

    app = FastAPI(title="Audiobook studio", docs_url="/api/docs",
                  openapi_url="/api/openapi.json", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)  # DNS rebinding
    app.state.queue = queue
    app.state.ws = ws

    @app.exception_handler(AudiobookError)
    def _user_error(request: Request, e: AudiobookError) -> JSONResponse:
        status = 404 if e.code in NOT_FOUND else 409 if e.code in BUSY else 400
        return JSONResponse({"code": e.code, "message": e.message, "params": e.params},
                            status_code=status)

    def j(obj):
        return to_json(obj, ws)

    def job_out(job: Job) -> dict:
        return j(job)

    def not_building(name: str) -> None:
        if any(jb.project == name and jb.kind == "build" and jb.active
               for jb in queue.jobs.values()):
            raise AudiobookError(f"{name} is being built", "project_busy", project=name)

    def enqueue(kind: str, name: str, needs_model: bool = True, **params) -> dict:
        summary(ws, name)  # 404 for an unknown project
        return job_out(queue.submit(kind, params, name, needs_model))

    # ------------------------------------------------------------------ voices

    @app.get("/api/voices")
    def voices(lang: str | None = None):
        """The library; `sample` = everyone reading the same text, to compare by ear."""
        default = ws.settings().get("default_voice")
        return [voice_out(v, default) for v in list_voices(ws.voices_root)
                if lang in (None, v.lang)]

    def voice_out(v, default=None) -> dict:
        return {"name": v.name, "title": v.title or v.name, "lang": v.lang,
                "engine": v.engine, "kind": v.kind, "description": v.description,
                "default": v.name == default,
                "sample": j(v.sample_wav) if v.sample_wav.exists() else None}

    @app.patch("/api/voices/{name}")
    def edit_voice(name: str, title: str | None = Body(None),
                   description: str | None = Body(None)):
        v = voice_ops.update_voice(ws, name, title=title, description=description)
        return voice_out(v, ws.settings().get("default_voice"))

    @app.delete("/api/voices/{name}")
    def delete_voice(name: str):
        voice_ops.delete_voice(ws, name)
        if ws.settings().get("default_voice") == name:
            ws.update_settings(default_voice=None)
        return {"deleted": name}

    @app.post("/api/voices/{name}/sample", status_code=202)
    def make_sample(name: str):
        """Render the standard sample for a voice that has none (a model job)."""
        load_voice(ws.voices_root, name)
        return job_out(queue.submit("sample", {"voice": name}))

    @app.get("/api/settings")
    def app_settings():
        return ws.settings()

    @app.patch("/api/settings")
    def set_app_settings(default_voice: str | None = Body(None, embed=True)):
        if default_voice:
            load_voice(ws.voices_root, default_voice)  # 404 for an unknown voice
        return ws.update_settings(default_voice=default_voice)

    # ------------------------------------------------------------------ the app itself

    @app.get("/api/version")
    def app_version():
        """Code version (an open page offers a reload when it changes) and the pid: the
        launcher's `audiobook stop` uses it."""
        return version

    @app.post("/api/shutdown", status_code=202)
    def shutdown():
        """`audiobook stop` / the Dock app's Quit. SIGTERM = uvicorn's graceful exit; a job
        cut short is re-queued at the next start (JobQueue._load)."""
        threading.Timer(0.3, os.kill, args=(os.getpid(), signal.SIGTERM)).start()
        return {"stopping": True}

    # ------------------------------------------------------------------ voice from a recording

    def recording_out(rec) -> dict:
        return j(rec) | {"audio": j(rec.audio)}

    @app.post("/api/recordings", status_code=201)
    def upload_recording(file: Annotated[UploadFile, File()]):
        return recording_out(recordings.upload(ws, file.filename or "recording",
                                               file.file.read()))

    @app.get("/api/recordings/{rec_id}")
    def recording(rec_id: str):
        return recording_out(recordings.load(ws, rec_id))

    @app.post("/api/recordings/{rec_id}/transcribe", status_code=202)
    def transcribe_piece(rec_id: str, start: float = Body(...), end: float = Body(...),
                         lang: str = Body("ru")):
        recordings.span(recordings.load(ws, rec_id), start, end)  # bad selection: now
        return job_out(queue.submit("transcribe", {"recording": rec_id, "start": start,
                                                   "end": end, "lang": lang}))

    @app.post("/api/recordings/{rec_id}/voice", status_code=202)
    def clone_recording(rec_id: str, start: float = Body(...), end: float = Body(...),
                        transcript: str = Body(...), title: str = Body(...),
                        lang: str = Body("ru"), description: str = Body("")):
        recordings.span(recordings.load(ws, rec_id), start, end)
        recordings.check_new(ws, title, transcript)
        return job_out(queue.submit("clone", {
            "recording": rec_id, "start": start, "end": end, "transcript": transcript,
            "title": title, "lang": lang, "description": description}))

    # ------------------------------------------------------------------ voice designer

    def session_out(session) -> dict:
        active = [jb for jb in queue.listing()
                  if jb.kind == "design" and jb.active and jb.params.get("session") == session.id]
        return j(session) | {"job": job_out(active[0]) if active else None}

    def design_job(session_id: str) -> dict:
        if any(jb.kind == "design" and jb.active and jb.params.get("session") == session_id
               for jb in queue.jobs.values()):
            raise AudiobookError("already designing these", "session_busy", session=session_id)
        seeds = designer.add_seeds(ws, session_id)
        return job_out(queue.submit("design", {"session": session_id, "seeds": seeds}))

    @app.get("/api/designer")
    def sessions():
        return [session_out(se) for se in designer.list_sessions(ws)]

    @app.post("/api/designer", status_code=201)
    def start_design(instruct: str = Body(...), lang: str = Body("ru")):
        """A new description: its session (reopened if the same text was used before) and,
        if it has no candidates yet, the first batch."""
        session = designer.start_session(ws, instruct, lang)
        if not session.seeds:
            design_job(session.id)
        return session_out(designer.load_session(ws, session.id))

    @app.get("/api/designer/{session_id}")
    def design_session(session_id: str):
        return session_out(designer.load_session(ws, session_id))

    @app.post("/api/designer/{session_id}/more", status_code=202)
    def more(session_id: str):
        designer.load_session(ws, session_id)  # 404 first
        return design_job(session_id)

    @app.post("/api/designer/{session_id}/star")
    def star(session_id: str, seed: int = Body(...), on: bool = Body(True)):
        return session_out(designer.set_star(ws, session_id, seed, on))

    @app.post("/api/designer/{session_id}/keep", status_code=201)
    def keep(session_id: str, seed: int = Body(...), title: str = Body(...)):
        voice = designer.keep(ws, session_id, seed, title)
        return {"name": voice.name, "title": voice.title}

    @app.delete("/api/designer/{session_id}")
    def delete_design(session_id: str):
        if any(jb.kind == "design" and jb.active and jb.params.get("session") == session_id
               for jb in queue.jobs.values()):
            raise AudiobookError("still designing", "session_busy", session=session_id)
        designer.delete_session(ws, session_id)
        return {"deleted": session_id}

    # ------------------------------------------------------------------ projects

    @app.get("/api/projects")
    def projects():
        return [j(p) | {"job": _latest_job(p.name)} for p in list_projects(ws)]

    def _latest_job(name: str) -> dict | None:
        mine = [jb for jb in queue.listing() if jb.project == name]
        return job_out(mine[0]) if mine else None

    @app.post("/api/projects", status_code=201)
    def create(title: str = Form(...), kind: str = Form("voiceover"), voice: str = Form(...),
               text: str | None = Form(None), file: Annotated[UploadFile | None, File()] = None):
        upload = (file.filename or "upload", file.file.read()) if file else None
        name = create_project(ws, title, kind, voice, text=text, upload=upload)
        return j(summary(ws, name))

    @app.get("/api/projects/{name}")
    def project(name: str):
        return j(summary(ws, name)) | {"job": _latest_job(name)}

    @app.patch("/api/projects/{name}")
    def settings(name: str, title: str | None = Body(None), voice: str | None = Body(None)):
        not_building(name)
        return j(update_settings(ws, name, title=title, voice=voice))

    @app.post("/api/projects/{name}/duplicate", status_code=201)
    def duplicate(name: str, title: str | None = Body(None, embed=True)):
        return j(summary(ws, duplicate_project(ws, name, title)))

    @app.delete("/api/projects/{name}")
    def delete(name: str):
        if queue.project_busy(name):
            raise AudiobookError(f"{name} is in use by a job", "project_busy", project=name)
        delete_project(ws, name)
        return {"deleted": name}

    @app.post("/api/projects/{name}/reveal")
    def reveal(name: str):
        """Show in Finder: the delivered file if there is one, else the folder."""
        p = summary(ws, name)
        target = p.outputs[0] if p.outputs else ws.projects_root / name
        subprocess.run(["open", "-R", str(target)], check=False)
        return {"ok": True}

    @app.post("/api/projects/{name}/build", status_code=202)
    def build(name: str, prep_only: bool = Body(False, embed=True)):
        if any(jb.project == name and jb.kind == "build" and jb.active
               for jb in queue.jobs.values()):
            raise AudiobookError(f"{name} is already being built", "project_busy", project=name)
        return enqueue("build", name, prep_only=prep_only)

    # ------------------------------------------------------------------ listen and fix

    @app.get("/api/projects/{name}/script")
    def script(name: str, engine: str | None = None):
        summary(ws, name)
        s = open_script(ws, ws.projects_root / name, engine)
        return j(s.state())

    @app.patch("/api/projects/{name}/lines/{index}")
    def edit_line(name: str, index: int, text: str | None = Body(None),
                  blank_after: int | None = Body(None), engine: str | None = None):
        not_building(name)
        s = open_script(ws, ws.projects_root / name, engine)
        line = None
        if text is not None:
            line = s.edit_line(index, text)
        if blank_after is not None:
            line = s.set_pause(index, blank_after)
        return j(line or s.line_state(index))

    @app.post("/api/projects/{name}/lines/{index}/stress")
    def stress(name: str, index: int, word: int = Body(...), vowel: int | None = Body(None),
               reading: int | None = Body(None), engine: str | None = None):
        """Either a homograph `reading` or a `vowel` position (null removes the mark)."""
        not_building(name)
        s = open_script(ws, ws.projects_root / name, engine)
        line = (s.set_reading(index, word, reading) if reading is not None
                else s.set_stress(index, word, vowel))
        return j(line)

    @app.post("/api/projects/{name}/lines/{index}/render", status_code=202)
    def render_line(name: str, index: int, engine: str | None = None):
        return enqueue("render_line", name, line=index, engine=engine)

    @app.post("/api/projects/{name}/lines/{index}/takes", status_code=202)
    def new_take(name: str, index: int, chunk: int = Body(0, embed=True),
                 engine: str | None = None):
        return enqueue("new_take", name, line=index, chunk=chunk, engine=engine)

    @app.post("/api/projects/{name}/lines/{index}/pick", status_code=202)
    def pick(name: str, index: int, chunk: int = Body(0), attempt: int = Body(...),
             engine: str | None = None):
        return enqueue("pick", name, needs_model=False, line=index, chunk=chunk,
                       attempt=attempt, engine=engine)

    @app.post("/api/projects/{name}/assemble", status_code=202)
    def assemble(name: str, engine: str | None = None):
        return enqueue("assemble", name, needs_model=False, engine=engine)

    # ------------------------------------------------------------------ jobs

    @app.get("/api/jobs")
    def jobs(active: bool = False):
        return [job_out(jb) for jb in queue.listing() if jb.active or not active]

    @app.get("/api/jobs/{job_id}")
    def job(job_id: str):
        found = queue.get(job_id)
        if found is None:
            raise AudiobookError(f"no job {job_id}", "job_not_found", job=job_id)
        return job_out(found)

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel(job_id: str):
        found = queue.cancel(job_id)
        if found is None:
            raise AudiobookError(f"no job {job_id}", "job_not_found", job=job_id)
        return job_out(found)

    # ------------------------------------------------------------------ files

    @app.get("/files/{root}/{path:path}")
    def files(root: str, path: str, download: bool = False):
        """Audio under projects/ or voices/ (players, take comparison, downloads)."""
        base = {"projects": ws.projects_root, "voices": ws.voices_root}.get(root)
        target = (base / path).resolve() if base else None
        if (target is None or not target.is_relative_to(base.resolve())
                or target.suffix.lower() not in AUDIO or not target.is_file()):
            raise AudiobookError(f"no file {root}/{path}", "file_not_found")
        return FileResponse(target, filename=target.name if download else None,
                            content_disposition_type="attachment" if download else "inline")

    # the browser UI: plain files, no build step (static/js, vendored Preact + htm)
    app.mount("/", NoCacheStatic(directory=STATIC, html=True), name="static")
    return app
