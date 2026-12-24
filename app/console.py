"""The operations console: its pages, and what its buttons do.

Every address under /console needs someone to be signed in. The pages show the
chats of one TMS account, the one whose API key is in the settings. What the
pages read is in app/desk.py. What the buttons change is in
app/conversation.py, under "What the desk does".
"""

import json
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app import clock, config, conversation, desk, sessions, tms

router = APIRouter()

# The templates sit next to this file. Everything they print is escaped, so a
# customer's message is shown as the text it is and never run as HTML.
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")

# The words the pages use for what the database holds.
STATUSES = {"open": "Open", "flagged": "Flagged", "taken_over": "Taken over", "resolved": "Resolved", "opted_out": "Opted out"}
STATES = {
    "open": "Open",
    "awaiting_confirmation": "Waiting for a yes",
    "awaiting_pincode": "Waiting for a pincode",
    "closed": "Resolved",
    "opted_out": "Opted out",
}
LANGUAGES = {"en": "English", "hinglish": "Hinglish", "hi": "Hindi", "ta": "Tamil"}
EVENTS = {
    "started": "Chat opened",
    "message_in": "Customer wrote",
    "model_call": "Model asked",
    "decided": "Assistant decided",
    "flagged": "Flagged for the desk",
    "reply_out": "Assistant replied",
    "reminder": "Reminder sent",
    "step_saved": "TMS update saved",
    "step_result": "TMS answered",
    "taken_over": "Taken over",
    "desk_reply": "Desk replied",
    "handed_back": "Handed back",
}
SENDERS = {"customer": "Customer", "assistant": "Assistant", "desk": "Desk"}


def account() -> str | None:
    """The TMS account whose chats the console shows. None until its API key is in the settings."""
    return tms.tenant_of(config.TMS_API_KEY) if config.TMS_API_KEY else None


def signed_in(request: Request) -> str:
    """The email of the person at the desk. Anyone who is not signed in is sent to the sign-in page."""
    email = sessions.who(request.cookies.get(sessions.COOKIE))
    if email is None:
        raise HTTPException(303, headers={"Location": "/sign-in"})
    return email


async def form(request: Request) -> dict[str, str]:
    """The fields of an HTML form that was posted here, each as text."""
    try:
        fields = parse_qs((await request.body()).decode("utf-8", "replace"), keep_blank_values=True, max_num_fields=10)
    except ValueError:  # more fields than any form of ours has
        raise HTTPException(400)
    return {name: values[-1] for name, values in fields.items()}


# Signing in and out


@router.get("/")
def front_door(request: Request) -> RedirectResponse:
    """The console for someone who is signed in, and the sign-in page for anyone else."""
    is_signed_in = sessions.who(request.cookies.get(sessions.COOKIE))
    return RedirectResponse("/console" if is_signed_in else "/sign-in", status_code=303)


@router.get("/sign-in", response_class=HTMLResponse)
def sign_in_page(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(request, "sign_in.html", {"demo": config.DEMO_SIGN_IN})


@router.post("/sign-in")
def sign_in(request: Request, fields: dict = Depends(form)):
    if not sessions.right_account(fields.get("email", ""), fields.get("password", "")):
        context = {"demo": config.DEMO_SIGN_IN, "wrong": True}
        return templates.TemplateResponse(request, "sign_in.html", context, status_code=401)
    return _let_in(request)


@router.post("/sign-in/demo")
def demo_sign_in(request: Request) -> RedirectResponse:
    """The button on a demo site: in as the desk account with nothing typed. Anywhere else this address does not exist."""
    if not config.DEMO_SIGN_IN:
        raise HTTPException(404)
    return _let_in(request)


def _let_in(request: Request) -> RedirectResponse:
    """Start a session, put its token in a cookie, and go to the console."""
    response = RedirectResponse("/console", status_code=303)
    response.set_cookie(
        sessions.COOKIE,
        sessions.begin(config.CONSOLE_EMAIL),
        max_age=sessions.HOURS_SIGNED_IN * 3600,
        httponly=True,  # no script on a page can read it
        samesite="lax",  # a form on some other site cannot post to us with it
        # Only ever sent over HTTPS when the visitor came over HTTPS. The proxy
        # in front of the live site says which of the two it was.
        secure=request.headers.get("x-forwarded-proto", request.url.scheme) == "https",
    )
    return response


@router.post("/sign-out")
def sign_out(request: Request) -> RedirectResponse:
    sessions.end(request.cookies.get(sessions.COOKIE))
    response = RedirectResponse("/sign-in", status_code=303)
    response.delete_cookie(sessions.COOKIE)
    return response


# The pages


@router.get("/console", response_class=HTMLResponse)
def deliveries(
    request: Request, email: str = Depends(signed_in), status: str = "", reason: str = "", page: int = 1
) -> HTMLResponse:
    """The list of chats, with the four numbers above it."""
    chats, total = desk.chats(account(), status, reason, page)
    context = {
        "email": email,
        "numbers": desk.numbers(account()),
        "chats": chats,
        "status": status,
        "reason": reason,
        "reasons": desk.reasons(account()),
        "page": max(page, 1),
        "pages": max(1, -(-total // desk.PAGE_SIZE)),  # rounded up
    }
    return templates.TemplateResponse(request, "chats.html", context)


@router.get("/console/chats/{conversation_id}", response_class=HTMLResponse)
def one_chat(request: Request, conversation_id: str, email: str = Depends(signed_in)) -> HTMLResponse:
    """One chat: the conversation, and the timeline of its delivery."""
    chat = desk.chat(account(), conversation_id)
    if chat is None:
        raise HTTPException(404)
    return templates.TemplateResponse(request, "chat.html", {"email": email, "chat": chat})


# The buttons on a chat's page


@router.post("/console/chats/{conversation_id}/take-over")
def take_over(conversation_id: str, email: str = Depends(signed_in)) -> RedirectResponse:
    return _back_to_the_chat(conversation_id, conversation.take_over(conversation_id, account(), email))


@router.post("/console/chats/{conversation_id}/hand-back")
def hand_back(conversation_id: str, email: str = Depends(signed_in)) -> RedirectResponse:
    return _back_to_the_chat(conversation_id, conversation.hand_back(conversation_id, account(), email))


@router.post("/console/chats/{conversation_id}/reply")
def reply(conversation_id: str, email: str = Depends(signed_in), fields: dict = Depends(form)) -> RedirectResponse:
    sent = conversation.desk_reply(conversation_id, account(), email, fields.get("text", ""))
    return _back_to_the_chat(conversation_id, sent)


def _back_to_the_chat(conversation_id: str, outcome: str | None) -> RedirectResponse:
    """After a button: 404 if this account has no such chat, otherwise the chat's page again, which shows how it stands now."""
    if outcome is None:
        raise HTTPException(404)
    return RedirectResponse(f"/console/chats/{conversation_id}", status_code=303)


# How the pages print things


def _time(at: str) -> str:
    """A stored time as the desk reads it: Indian time, to the minute."""
    return datetime.fromisoformat(at).astimezone(clock.IST).strftime("%d %b, %H:%M")


def _words(code: str | None) -> str:
    """A code such as COD_NOT_READY as words: COD not ready."""
    words = " ".join(word if word in ("COD", "RTO") else word.lower() for word in (code or "").split("_"))
    return words[:1].upper() + words[1:]


def _duration(minutes: float | None) -> str:
    """A number of minutes as the desk reads it: 45 min, or 2 h 5 min."""
    if minutes is None:
        return "-"
    if minutes < 1:
        return "under 1 min"
    hours, rest = divmod(round(minutes), 60)
    return f"{hours} h {rest} min" if hours else f"{rest} min"


def _details(event: dict) -> str:
    """What is worth knowing about one event in the timeline, on one line."""
    detail = event["detail"]
    facts = ", ".join(
        f"{name.replace('_', ' ')}: {value if isinstance(value, str) else json.dumps(value)}"
        for name, value in detail.items()
        if name != "text" and value not in (None, "", [], {})
    )
    if "text" not in detail:
        return facts
    # A message: its words come first, as they are, then who wrote it.
    return f"{detail['text']} ({facts})" if facts else detail["text"]


templates.env.filters.update(time=_time, words=_words, duration=_duration, details=_details)
templates.env.globals.update(statuses=STATUSES, states=STATES, languages=LANGUAGES, events=EVENTS, senders=SENDERS)
templates.env.globals.update(customer_view=lambda: config.CUSTOMER_CHAT_ENABLED)  # whether a chat links to its customer page
