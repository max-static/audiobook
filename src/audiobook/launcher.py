"""Running the web app as a Mac app: start/stop the server in the background, the Dock app.

The Dock app (`install_app`) is a stay-open AppleScript applet, not a shell script in a bundle:
only an app that handles Apple Events gets the Dock's Quit and the "reopen" event when you
clicks the icon of an app that is already running. The applet does little itself: it calls
`audiobook start` / `audiobook stop` here, so the logic is in Python and tested.

    run     -> [git pull] -> audiobook start -> open the page
    reopen  -> open the page
    idle    -> server gone for ~20 s (stopped from the terminal) -> the applet quits too
    quit    -> busy? ask -> audiobook stop
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from .errors import AudiobookError

DEFAULT_PORT = 8765
APP_NAME = "Озвучка"
LOG_DIR = Path.home() / "Library" / "Logs" / "Ozvuchka"
# while `restart` runs, the applet must not take the gap for "stopped" and quit
RESTARTING = LOG_DIR / "restarting"
PACKAGE = Path(__file__).resolve().parent


class LauncherError(AudiobookError):
    pass


def code_version() -> str:
    """Changes whenever the code or the page files change (git pull): an open page compares it
    with the version it was loaded with and offers a reload."""
    h = hashlib.sha1()
    for path in sorted(PACKAGE.rglob("*")):
        if path.suffix in {".py", ".js", ".css", ".html", ".json", ".yaml"} and path.is_file():
            h.update(str(path.relative_to(PACKAGE)).encode())
            h.update(path.read_bytes())
    return h.hexdigest()[:12]


def url(port: int = DEFAULT_PORT) -> str:
    return f"http://127.0.0.1:{port}"


def _request(port: int, path: str, method: str = "GET", timeout: float = 2.0):
    req = urllib.request.Request(url(port) + path, method=method,
                                 data=b"{}" if method == "POST" else None,
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read() or b"null")


def running(port: int = DEFAULT_PORT) -> dict | None:
    """The server's /api/version ({version, pid, started}) if one answers on the port."""
    try:
        info = _request(port, "/api/version", timeout=1.0)
    except (OSError, ValueError):
        return None
    return info if isinstance(info, dict) and "pid" in info else None


def active_jobs(port: int = DEFAULT_PORT) -> list[dict]:
    try:
        return _request(port, "/api/jobs?active=1")
    except (OSError, ValueError):
        return []


def describe_jobs(jobs: list[dict], lang: str = "ru") -> str:
    """One line per unfinished job, for the terminal and the Quit dialog."""
    kinds = {"ru": {"build": "сборка", "design": "новый голос", "clone": "голос из записи",
                    "transcribe": "текст записи", "sample": "образец голоса"},
             "en": {"build": "build", "design": "new voice", "clone": "voice from a recording",
                    "transcribe": "recording transcript", "sample": "voice sample"}}
    names = kinds.get(lang, kinds["en"])
    lines = []
    for j in jobs:
        what = names.get(j["kind"], j["kind"].replace("_", " "))
        where = f" «{j['project']}»" if j.get("project") else ""
        state = ("в очереди" if lang == "ru" else "queued") if j["status"] == "queued" else (
            f"{j.get('done', 0)}/{j['total']}" if j.get("total") else "…")
        eta = f", ~{max(1, round(j['eta_s'] / 60))} мин" if j.get("eta_s") and lang == "ru" else (
            f", ~{max(1, round(j['eta_s'] / 60))} min" if j.get("eta_s") else "")
        lines.append(f"{what}{where}: {state}{eta}")
    return "\n".join(lines)


def start(port: int = DEFAULT_PORT, wait_s: float = 90.0, cwd: Path | None = None) -> dict:
    """Start `audiobook serve` detached (if none is running) and wait until it answers.
    Detached for real: the applet's `do shell script` returns only once our output closes."""
    info = running(port)
    if info:
        return info | {"already": True}
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log = LOG_DIR / "server.log"
    with log.open("a", encoding="utf-8") as out:
        out.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} start\n")
        out.flush()
        proc = subprocess.Popen([sys.executable, "-m", "audiobook", "serve", "--no-browser",
                                 "--port", str(port)], cwd=cwd, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=out, start_new_session=True)
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        info = running(port)
        if info:
            return info | {"already": False}
        if proc.poll() is not None:
            break
        time.sleep(0.3)
    tail = log.read_text("utf-8", errors="replace").splitlines()[-15:]
    raise LauncherError("the server did not start:\n" + "\n".join(tail), "server_start_failed",
                        log=str(log))


def stop(port: int = DEFAULT_PORT, force: bool = False, wait_s: float = 30.0) -> bool:
    """Ask the server to shut down (jobs are re-queued for the next start); False if none was
    running. force: kill it (a hung model)."""
    info = running(port)
    if not info:
        return False
    if force:
        os.kill(info["pid"], signal.SIGKILL)
    else:
        try:
            _request(port, "/api/shutdown", method="POST")
        except (OSError, ValueError):
            pass  # it may close the connection on its way out
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        if not running(port):
            return True
        time.sleep(0.3)
    raise LauncherError(f"the server (pid {info['pid']}) did not stop; try --force",
                        "server_stop_failed", pid=info["pid"])


def wait_idle(port: int = DEFAULT_PORT, poll_s: float = 5.0, on_wait=None) -> None:
    while jobs := active_jobs(port):
        if on_wait:
            on_wait(jobs)
        time.sleep(poll_s)


def restart(port: int = DEFAULT_PORT, cwd: Path | None = None) -> dict:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    RESTARTING.touch()
    try:
        stop(port)
        return start(port, cwd=cwd)
    finally:
        RESTARTING.unlink(missing_ok=True)


# --------------------------------------------------------------------------- the Dock app


APPLET = r'''
property repo : "{repo}"
property uvPath : "{uv}"
property pathEnv : "{path_env}"
property logFile : "{log}"
property marker : "{marker}"
property port : {port}
property pullOnStart : {pull}
property misses : 0

on sh(cmd)
	return do shell script "export PATH=" & quoted form of pathEnv & "; export LANG=en_US.UTF-8; cd " & quoted form of repo & " && " & cmd
end sh

on audiobook(args)
	return sh(quoted form of uvPath & " run --quiet audiobook " & args)
end audiobook

on lang()
	try
		if (user locale of (system info)) starts with "ru" then return "ru"
	end try
	return "en"
end lang

on openPage()
	do shell script "open " & quoted form of ("http://127.0.0.1:" & port & "/")
end openPage

on run
	if pullOnStart then
		try
			sh("git pull --ff-only -q >> " & quoted form of logFile & " 2>&1")
		end try
	end if
	try
		audiobook("start --port " & port)
	on error msg
		if lang() is "ru" then
			set head to "Не получилось запустить."
		else
			set head to "Could not start."
		end if
		display dialog head & return & return & msg & return & return & logFile buttons {{"OK"}} default button 1 with icon stop
		continue quit
		return
	end try
	set misses to 0
	openPage()
end run

on reopen
	openPage()
end reopen

on idle
	try
		do shell script "curl -sf -m 2 http://127.0.0.1:" & port & "/api/version > /dev/null"
		set misses to 0
	on error
		try
			do shell script "test -e " & quoted form of marker
		on error
			set misses to misses + 1
		end try
		if misses ≥ 4 then continue quit
	end try
	return 5
end idle

on quit
	set busy to ""
	try
		set busy to audiobook("stop --check --lang " & lang() & " --port " & port)
	end try
	if busy is not "" then
		if lang() is "ru" then
			set q to "Сейчас делается:" & return & busy & return & return & "Остановить? Начатое продолжится при следующем запуске."
			set btns to {{"Не останавливать", "Остановить"}}
		else
			set q to "Still working on:" & return & busy & return & return & "Stop? It will carry on next time the app starts."
			set btns to {{"Keep running", "Stop"}}
		end if
		set answer to button returned of (display dialog q buttons btns default button 1 with icon caution)
		if answer is item 1 of btns then return
	end if
	try
		audiobook("stop --yes --port " & port)
	end try
	continue quit
end quit
'''


def _ensure(cond: bool, message: str, code: str) -> None:
    if not cond:
        raise LauncherError(message, code)


def install_app(repo: Path, target_dir: Path | None = None, name: str = APP_NAME,
                port: int = DEFAULT_PORT, pull: bool = False) -> Path:
    """Write <target_dir>/<name>.app (default ~/Applications) for this user and this checkout.
    Safe to re-run: the old app is replaced (after a repo move, or a new launcher)."""
    from .app_icon import write_icns

    _ensure(sys.platform == "darwin", "the Dock app is macOS only", "not_macos")
    _ensure(bool(shutil.which("osacompile")), "osacompile not found", "no_osacompile")
    uv = os.environ.get("UV") or shutil.which("uv")
    _ensure(bool(uv), "uv not found: install it first (https://docs.astral.sh/uv/)", "no_uv")
    ffmpeg = shutil.which("ffmpeg")
    # an app from the Dock gets a bare PATH: give it uv's and ffmpeg's directories
    dirs = [str(Path(uv).parent)] + ([str(Path(ffmpeg).parent)] if ffmpeg else []) + [
        "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    path_env = ":".join(dict.fromkeys(dirs))
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    script = APPLET.format(repo=_as(repo.resolve()), uv=_as(uv), path_env=_as(path_env),
                           log=_as(LOG_DIR / "server.log"), marker=_as(RESTARTING), port=port,
                           pull="true" if pull else "false")
    target_dir = target_dir or Path.home() / "Applications"
    target_dir.mkdir(parents=True, exist_ok=True)
    app = target_dir / f"{name}.app"
    tmp = target_dir / f".{name}.tmp.app"
    shutil.rmtree(tmp, ignore_errors=True)
    src = LOG_DIR / "launcher.applescript"
    src.write_text(script, "utf-8")
    subprocess.run(["osacompile", "-s", "-o", str(tmp), str(src)], check=True,
                   capture_output=True)
    plist = tmp / "Contents" / "Info.plist"
    for key, value in (("CFBundleName", name), ("CFBundleDisplayName", name),
                       ("CFBundleIdentifier", "local.audiobook.studio")):
        subprocess.run(["plutil", "-replace", key, "-string", value, str(plist)], check=True)
    # newer osacompile also writes Assets.car + CFBundleIconName, which win over applet.icns:
    # drop them so the Dock shows our icon, not the generic script one
    subprocess.run(["plutil", "-remove", "CFBundleIconName", str(plist)], check=False,
                   capture_output=True)
    (tmp / "Contents" / "Resources" / "Assets.car").unlink(missing_ok=True)
    write_icns(tmp / "Contents" / "Resources" / "applet.icns")
    # the icon change breaks osacompile's ad-hoc signature: sign again (ad-hoc, this Mac)
    subprocess.run(["codesign", "--force", "--deep", "-s", "-", str(tmp)], check=True,
                   capture_output=True)
    shutil.rmtree(app, ignore_errors=True)
    tmp.rename(app)
    subprocess.run(["touch", str(app)], check=False)  # Finder/Dock pick up the new icon
    return app


def _as(value) -> str:
    """A string literal for AppleScript ("…" with \\ and " escaped)."""
    return str(value).replace("\\", "\\\\").replace('"', '\\"')
