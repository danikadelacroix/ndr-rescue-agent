"""NDR Rescue web app: entry point and routes."""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app import background, config, console, customer, db, eval_api, mask

APP_NAME = "NDR Rescue"
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Runs once when the app starts, and again (after the yield) when it stops."""
    set_up_logging()
    db.create_tables()
    background.start()
    yield
    background.stop()


def set_up_logging() -> None:
    """The app's own log lines go to the console, through the mask. Libraries that talk HTTP stay quiet."""
    console = logging.StreamHandler()
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    console.addFilter(mask.LogFilter())
    ours = logging.getLogger("app")
    ours.handlers, ours.level = [console], logging.INFO
    ours.propagate = False  # only the masked console writes these lines, whatever else is listening
    # At a lower level these print each request, and a request to the model carries a customer's words.
    for library in ("httpx2", "httpx", "httpcore", "anthropic"):
        logging.getLogger(library).setLevel(logging.WARNING)


app = FastAPI(title=APP_NAME, lifespan=lifespan)

app.include_router(console.router)  # the sign-in page and the operations console
app.include_router(customer.router)  # the page a customer chats on, when it is switched on
if config.EVAL_HOOKS_ENABLED:
    app.include_router(eval_api.router)


@app.middleware("http")
async def never_a_500(request: Request, call_next):
    """The last net, under every route. An error nothing else caught becomes a 503 with a plain body.

    The error report goes to the app's own log, which is masked. Left alone,
    the web server would print it unmasked and answer 500.
    """
    try:
        return await call_next(request)
    except Exception:
        log.exception("unhandled error on %s %s", request.method, request.url.path)
        body = {"detail": "Something went wrong on our side. Please try again."}
        return JSONResponse(body, status_code=503, headers=eval_api.TRY_AGAIN)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    """Liveness check. The host and the uptime monitor call this."""
    return {"status": "ok"}
