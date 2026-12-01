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

Start the API normally:

```bash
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
