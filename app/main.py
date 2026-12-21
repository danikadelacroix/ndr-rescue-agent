"""NDR Rescue web app: entry point and routes."""

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

APP_NAME = "NDR Rescue"

# Templates sit next to this file, so the path works from any working directory.
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

app = FastAPI(title=APP_NAME)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    """Liveness check. The host and the uptime monitor call this."""
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def home(request: Request) -> HTMLResponse:
    """Landing page."""
    return templates.TemplateResponse(request, "home.html", {"app_name": APP_NAME})
