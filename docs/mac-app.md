# The Mac app: Dock icon, second macOS account, updates

The web app (`audiobook serve`) wrapped as a Dock app: «Озвучка» in `~/Applications`.
Click it to start the server and open the page; click it again to reopen the page; Quit from
the Dock stops the server. If something is still being made, Quit asks first; whatever it
was is re-queued and carries on at the next launch. The page shows a banner when the server
was stopped, and offers a reload after an update. After 10 minutes with no model job, the
models are unloaded (~5–10 GB freed); the next job loads them again.

## Your account (the main checkout)

```bash
uv run audiobook install-app        # -> ~/Applications/Озвучка.app, drag it to the Dock
uv run audiobook stop               # asks if something is being made (--wait, --yes, --force)
uv run audiobook restart            # after git pull / a commit: the Dock app stays open
uv run audiobook start              # without the Dock app; log: ~/Library/Logs/Ozvuchka/
```

Re-run `install-app` only after moving the repo or changing the launcher (`launcher.py`).
An open page notices the new code within ~15 s and offers «Обновить страницу».

## A second macOS account (a second checkout)

Another account can't read your home folder (macOS makes it `drwxr-x---`), and the models
cache, `uv` and the projects are per user anyway. So the other account gets its own checkout,
which follows a shared bare repo in `/Users/Shared`, plus its own projects and models (~10 GB
downloaded again, on the first build). Homebrew's ffmpeg in `/opt/homebrew/bin` works for every account.

**Once, in your account:**

```bash
git init --bare /Users/Shared/audiobook.git
git remote add shared /Users/Shared/audiobook.git
git push shared main
# designed/cloned voices: the wavs are git-ignored, so they travel as a zip
uv run audiobook voices export -o /Users/Shared/audiobook-voices.zip
```

**Once, in the other account (Terminal):**

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh        # then open a new Terminal window
git config --global --add safe.directory /Users/Shared/audiobook.git   # owned by you
git clone /Users/Shared/audiobook.git ~/Audiobook
cd ~/Audiobook
uv sync --all-extras
uv run audiobook voices import /Users/Shared/audiobook-voices.zip
uv run audiobook install-app --pull      # --pull: git pull at every launch
```

Then drag `~/Applications/Озвучка.app` to the Dock. The first build downloads the models: it
takes a while, with nothing on the page to show it yet (ROADMAP: the missing states).

## Updates

- **Code:** commit in your account, then `git push shared main`. The other account's app
  pulls at its next start; if it is running, the update arrives after a quit and restart.
  (It uses `git pull --ff-only`: if that checkout has local changes, the pull fails quietly,
  it's in the log, and the old version keeps running.)
- **New voices you made:** run `voices export` again; in the other account, `voices import`
  adds only the files it lacks (`--replace` overwrites). Voices made there stay there; to move
  one back, do the same the other way round, through `/Users/Shared`.
- **Projects** stay in each account; nothing syncs them.

## How it works (launcher.py)

The app is a stay-open AppleScript applet (`osacompile -s`), not a shell script in a bundle:
only an app that handles Apple Events gets the Dock's Quit and the "reopen" event (a click on
an app that is already running). The applet does little itself:

| event | does |
|---|---|
| run | `git pull` (with `--pull`), `audiobook start` (detached server, waits until it answers), open the page |
| reopen | open the page |
| idle, every 5 s | server gone for ~20 s (stopped from the terminal) → the applet quits too; `restart` leaves a marker so its gap doesn't count |
| quit | `audiobook stop --check` → ask if busy → `audiobook stop --yes` |

The applet gets a bare PATH when started from the Dock, so `install-app` writes in the full
paths to uv and ffmpeg. The icon is drawn by `app_icon.py` (no binary in git); osacompile's
`Assets.car` is removed so the Dock shows it. The bundle is re-signed ad hoc after the icon is
swapped, and it isn't quarantined (it was made on this Mac, not downloaded), so Gatekeeper
doesn't ask about it.
