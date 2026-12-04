# API

The capture service launches Google Chrome through Playwright for screenshot
capture, ROI drawing, and the live preview.

## Linux server without Docker

Install Python 3.12, Google Chrome, Playwright's system dependencies, and Xvfb:

```bash
cd api
python3.12 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
playwright install --with-deps chrome
sudo apt-get install -y xvfb
```

The API starts Xvfb automatically at startup when `DISPLAY` is unset, so
screenshot capture, ROI capture, and the live preview all use headed Chrome on
a virtual display. A virtual display provides a server-side desktop but does
not guarantee access to websites that restrict automated browsing.

The **Network capture** workspace opens a game from its dedicated capture
catalog in a server-side Playwright browser, streams an interactive preview
with mouse, wheel, and keyboard input, and records dynamic HTTP responses and
WebSocket frames. Each session writes
comma-terminated, parser-compatible JSON records into separate GET, POST, and
WebSocket files, plus a capture summary and `session.json`, beneath
`apps/api/data/network_logs/<provider>/<game>/<date>/<session-id>/`, with
lowercase provider and game folder names, separately from screenshot data. Each
capture session runs in its own worker process and
browser, so concurrently launched games cannot share browser state or log
files. Up to 50 network captures can run concurrently; actual capacity depends
on the server's available CPU and memory. The workspace lists log filenames
grouped by game and session, with one archive download per session. It accepts a CSV with
`game_name`, `provider`, and `url` columns and stores the imported rows in the
separate `network_capture_games` table, not in the OCR `games` or
`game_providers` tables. Re-importing the same case-insensitive provider/game
pair updates only its URL. Downloaded archives place files beneath
`<provider>/<game>/` (lowercase) and are named with the lowercase sanitized
game name and session start date and time in UTC. Logs and summaries can be
deleted while retaining session metadata, or a session's full history and
metadata can be permanently deleted. Active captures are stopped before
deletion. Game-wide history deletion does not remove the game from the imported
network capture games list. The workspace also supports permanently deleting
all saved capture history across games in one action, while retaining that
catalog. It can be searched and paginated, with URL editing and game deletion
available in the workspace. Active captures can be searched,
sorted by start time, paginated, and opened individually. As
in `save.py`, a legacy copy of every GET/POST response and WebSocket frame is
also written under the session's `legacy/` folder, including static and noise
traffic; its filenames appear in the workspace and its files are included in
the session archive. Primary logs still filter static and common noise
traffic. Cookie and authorization headers are not written. URLs and payloads
may still contain session data, so restrict access to the API host and
downloaded logs. CSVs imported before this separation remain in the existing
OCR catalog; re-import them to add them to the new network capture catalog.
They are not moved or deleted automatically because their original source
cannot be reliably inferred.

If starting a capture returns `Not Found`, restart the API process from
`apps/api` so it loads the Network capture routes.

Capture start/stop diagnostics are written to the API process logs. Each
finished capture includes its session ID, final status, stop reason, duration,
record counts, tracker errors, pending response tasks, and sanitized error or
warning details. Reasons include an explicit stop request, preview idle
timeout, no open browser pages, navigation/browser errors, a closed worker
pipe, or a worker process exit without a final update. For PM2 deployments,
inspect them with `pm2 logs ocr-backend`.

Start the API normally:

```bash
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000
```

The API logs whether it started Xvfb or fell back to headless Chrome. If you
already have an X server, set `DISPLAY` and the API will use it instead of
starting another one.

The Web data extraction page accepts a URL and CSS selectors for the list
container, repeated item, and text to extract on every run. It uses the same
Playwright browser configuration as screenshot capture: local Windows
development uses headed Chrome on the local desktop, while Linux deployment
starts Xvfb when `DISPLAY` is unset and headless mode is not explicitly enabled.
No Xvfb is started on Windows. Only publicly reachable HTTP(S) pages are
allowed. The extraction logs navigation status and selector progress, and
reports blocked responses instead of waiting for a selector timeout.

Optional environment variables:

- `BROWSER_HEADLESS=true` keeps headless Chrome and skips Xvfb. Use this only
  for providers that work without a display.
- `BROWSER_NO_SANDBOX=true` adds `--no-sandbox`. Chrome refuses to start as
  root without it; enable it only on a dedicated capture server.
- `CAPTURE_VIEWPORT=1280x720` sets the fixed viewport shared by the ROI editor
  and screenshot capture. Xvfb is sized large enough to fit it.

## Docker

Build the image from the repository root:

```powershell
docker build -f api/Dockerfile -t game-automation-api .
```

Run it with the database URL used by your deployment and persist the screenshot
directory:

```powershell
docker run --name game-automation-api -p 8000:8000 `
  -e DATABASE_URL="mysql+aiomysql://USER:PASSWORD@HOST:3306/DATABASE" `
  -v game-automation-screenshots:/app/data `
  game-automation-api
```

The image installs Google Chrome, its system dependencies, and Xvfb. Chrome runs
headed on the virtual display, so the preview and ROI flows behave like the
Linux server setup above.
