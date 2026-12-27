"""Job queue for the web server: long work runs here, the API only enqueues and reports.

- One **model** thread runs every job that needs a model (build, a new take, voice design):
  one MLX model in memory at a time (engines.load_mlx_model), and jobs wait their turn.
- One **light** thread runs jobs that need no model (reassemble a track: ffmpeg, seconds),
  so a pick doesn't wait hours behind a book. A light job waits while a model job for the
  same project runs or is queued ahead of it: they'd write the same files.
- Every job is a JSON file in projects/.jobs/, rewritten as it progresses, so a closed tab
  or a restarted server loses nothing: on start, jobs that were running or queued run again
  (the render cache makes a re-run cheap).
- Cancel is cooperative: the job stops at its next progress step.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import traceback
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..errors import AudiobookError, Note
from ..progress import Progress

log = logging.getLogger(__name__)

KEEP_FINISHED = 100     # finished jobs kept on disk for the list
IDLE_UNLOAD_S = 600     # models freed after 10 min without a model job
SAVE_EVERY_S = 1.0      # progress writes are throttled to this


class Cancelled(Exception):
    pass


@dataclass
class Job:
    id: str
    kind: str                      # build, render_line, new_take, assemble, ...
    params: dict
    project: str | None = None
    needs_model: bool = True
    status: str = "queued"         # queued | running | done | failed | cancelled
    stage: str | None = None       # prep, render, check, design, sample, assemble
    label: str | None = None
    done: int = 0
    total: int = 0
    stage_started: float | None = None
    created: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None
    resumed: bool = False          # was interrupted by a server restart and re-queued
    cancel_requested: bool = False
    error: dict | None = None      # {code, message, params}
    result: dict | None = None
    notes: list[dict] = field(default_factory=list)

    @property
    def active(self) -> bool:
        return self.status in ("queued", "running")

    @property
    def eta_s(self) -> float | None:
        """Time left in the current stage, from its pace so far."""
        if not (self.status == "running" and self.done and self.total and self.stage_started):
            return None
        pace = (time.time() - self.stage_started) / self.done
        return round(pace * (self.total - self.done), 1)


Handler = Callable[[Job, Progress], dict | None]


class JobProgress(Progress):
    def __init__(self, queue: JobQueue, job: Job):
        self.queue, self.job = queue, job
        self._saved = 0.0

    def _check(self) -> None:
        if self.job.cancel_requested:
            raise Cancelled

    def on_stage(self, stage: str, total: int, label: str) -> None:
        self._check()
        j = self.job
        j.stage, j.label, j.total, j.done, j.stage_started = stage, label, total, 0, time.time()
        self.queue.save(j)

    def on_step(self, stage: str, done: int, total: int) -> None:
        self.job.done = done
        if time.monotonic() - self._saved > SAVE_EVERY_S or done == total:
            self._saved = time.monotonic()
            self.queue.save(self.job)
        self._check()

    def note(self, note: Note) -> None:
        self.job.notes.append(asdict(note))
        self.queue.save(self.job)


class JobQueue:
    def __init__(self, directory: Path, handlers: dict[str, Handler],
                 on_idle: Callable[[], None] | None = None, idle_s: float = IDLE_UNLOAD_S):
        self.dir = directory
        self.handlers = handlers
        # models stay loaded between jobs (the next take is seconds, not a reload) but the app
        # may stay open all day: after idle_s with no model job, on_idle frees the ~5-10 GB
        self.on_idle, self.idle_s = on_idle, idle_s
        self._model_done: float | None = None  # monotonic end of the last model job; None: unloaded
        self.jobs: dict[str, Job] = {}
        self._cond = threading.Condition()
        self._threads: list[threading.Thread] = []
        self._stop = False
        self._running: dict[bool, Job | None] = {True: None, False: None}  # by needs_model
        self._load()

    # ------------------------------------------------------------------ persistence

    def _load(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        known = set(Job.__dataclass_fields__)
        for path in sorted(self.dir.glob("*.json")):
            try:
                data = json.loads(path.read_text("utf-8"))
                job = Job(**{k: v for k, v in data.items() if k in known})
            except (ValueError, TypeError):
                log.warning("unreadable job file %s, skipped", path)
                continue
            if job.status == "running":  # the server stopped mid-job: run it again
                job.status, job.resumed = "queued", True
            self.jobs[job.id] = job
        finished = sorted((j for j in self.jobs.values() if not j.active),
                          key=lambda j: j.finished or j.created)
        for job in finished[:-KEEP_FINISHED] if len(finished) > KEEP_FINISHED else []:
            (self.dir / f"{job.id}.json").unlink(missing_ok=True)
            del self.jobs[job.id]

    def save(self, job: Job) -> None:
        path = self.dir / f"{job.id}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(job), ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(path)  # never a half-written file

    # ------------------------------------------------------------------ API side

    def submit(self, kind: str, params: dict | None = None, project: str | None = None,
               needs_model: bool = True) -> Job:
        if kind not in self.handlers:
            raise ValueError(f"unknown job kind {kind!r}")
        job = Job(uuid.uuid4().hex[:12], kind, params or {}, project, needs_model)
        with self._cond:
            self.jobs[job.id] = job
            self.save(job)
            self._cond.notify_all()
        return job

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def listing(self) -> list[Job]:
        """Running first, then queued in order, then finished, newest first."""
        order = {"running": 0, "queued": 1}
        return sorted(self.jobs.values(), key=lambda j: (
            order.get(j.status, 2), j.created if j.active else -(j.finished or j.created)))

    def project_busy(self, project: str) -> bool:
        """A model job (a build, a take) for it is queued or running: its files are in use."""
        return any(j.project == project and j.active and j.needs_model
                   for j in self.jobs.values())

    def cancel(self, job_id: str) -> Job | None:
        with self._cond:
            job = self.jobs.get(job_id)
            if job is None or not job.active:
                return job
            if job.status == "queued":
                job.status, job.finished = "cancelled", time.time()
            else:
                job.cancel_requested = True
            self.save(job)
            return job

    # ------------------------------------------------------------------ workers

    def _next(self, needs_model: bool) -> Job | None:
        queued = sorted((j for j in self.jobs.values()
                         if j.status == "queued" and j.needs_model == needs_model),
                        key=lambda j: j.created)
        for job in queued:
            if not needs_model and job.project and any(
                    j.project == job.project and j.needs_model and j.active
                    and j.created < job.created for j in self.jobs.values()):
                continue  # wait for the model job on the same project queued before it
            return job
        return None

    def run_one(self, needs_model: bool) -> Job | None:
        """Run the next job of this lane in the calling thread (the workers do; so do tests)."""
        with self._cond:
            job = self._next(needs_model)
            if job is None:
                return None
            job.status, job.started = "running", time.time()
            self._running[needs_model] = job
            self.save(job)
        if needs_model:
            self._model_done = None
        try:
            job.result = self.handlers[job.kind](job, JobProgress(self, job))
            job.status = "done"
        except Cancelled:
            job.status = "cancelled"
        except AudiobookError as e:
            job.status = "failed"
            job.error = {"code": e.code, "message": e.message, "params": e.params}
        except Exception as e:  # a bug or a model failure: keep the server alive, show it
            log.exception("job %s (%s) failed", job.id, job.kind)
            job.status = "failed"
            job.error = {"code": "internal", "message": f"{type(e).__name__}: {e}",
                         "params": {"trace": traceback.format_exc(limit=5)}}
        with self._cond:
            job.finished = time.time()
            if needs_model:
                self._model_done = time.monotonic()
            self._running[needs_model] = None
            self.save(job)
            self._cond.notify_all()
        return job

    def drain(self) -> None:
        """Run everything queued, in this thread (tests)."""
        while self.run_one(False) or self.run_one(True):
            pass

    def idle_due(self) -> bool:
        return (self.on_idle is not None and self._model_done is not None
                and time.monotonic() - self._model_done >= self.idle_s)

    def unload_if_idle(self) -> bool:
        if not self.idle_due():
            return False
        self._model_done = None
        log.info("no model job for %.0f s: unloading models", self.idle_s)
        self.on_idle()
        return True

    def _worker(self, needs_model: bool) -> None:
        while True:
            with self._cond:
                while not self._stop and self._next(needs_model) is None:
                    if needs_model and self.idle_due():
                        break
                    self._cond.wait(timeout=5)
                if self._stop:
                    return
            if needs_model and self.unload_if_idle():
                continue
            self.run_one(needs_model)

    def start(self) -> None:
        for needs_model in (True, False):
            t = threading.Thread(target=self._worker, args=(needs_model,), daemon=True,
                                 name=f"jobs-{'model' if needs_model else 'light'}")
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        with self._cond:
            self._stop = True
            self._cond.notify_all()
