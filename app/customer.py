"""The page a customer chats on.

It is the customer's side of one conversation, as they would have it on their
phone: what we sent them, what they wrote, and a box to write in. A message
typed here goes through app/conversation.py like any other, so every rule of
the assistant holds on this page too.

There is no sign-in. The address carries the chat's id, which is 32 random
characters, and whoever has the address has that one chat and no other. The
page reads two things from the database and nothing else: the chat's language
and state, and the messages of that chat.
"""

import json
import logging
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from app import budget, clock, config, conversation, db, replies

log = logging.getLogger(__name__)

SENDER = "Dellivery"  # who the messages are from, as the customer knows them

# The events that are messages. The first is the customer's. The rest are ours,
# and the customer sees them all the same way, whether the assistant, the timer
# or a person at the desk wrote them.
THEIRS = "message_in"
OURS = ("reply_out", "reminder", "desk_reply")

# The few words on the page that are not messages, in each language a chat can be in.
WORDS = {
    "en": {"message": "Message", "send": "Send", "not_sent": "Not sent. Please try again."},
    "hinglish": {"message": "Message", "send": "Send", "not_sent": "Message nahi gaya. Kripya dobara bhejein."},
    "hi": {"message": "संदेश", "send": "भेजें", "not_sent": "संदेश नहीं गया। कृपया दोबारा भेजें।"},
    "ta": {"message": "செய்தி", "send": "அனுப்பு", "not_sent": "செய்தி அனுப்பப்படவில்லை. மீண்டும் முயற்சிக்கவும்."},
}
# What a browser and a screen reader are told the page is written in.
HTML_LANGUAGES = {"en": "en", "hinglish": "hi-Latn", "hi": "hi", "ta": "ta"}

# The most bytes one posted message can be: every character of the longest
# message, four bytes each, each byte written as three characters in a form,
# and a little room for the field's name.
LONGEST_BODY = conversation.LONGEST_MESSAGE * 4 * 3 + 100

# The address is the key to the chat, and the page holds a customer's words. So
# no browser or proxy keeps a copy, no search engine lists it, and no other
# site is told the address.
PRIVATE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"}
# Sent when a message could not be taken. Nothing was done, so it can be sent again.
TRY_AGAIN = {"Retry-After": "5"}

# Everything the template prints is escaped, so a message is shown as the text it is and never run as HTML.
templates = Jinja2Templates(directory=Path(__file__).parent / "templates")


def switched_on() -> None:
    """The page is off unless the settings switch it on. While it is off, its addresses do not exist."""
    if not config.CUSTOMER_CHAT_ENABLED:
        raise HTTPException(404)


router = APIRouter(dependencies=[Depends(switched_on)])


async def typed(request: Request) -> str | None:
    """The message typed into the box, with the spaces around it dropped. None if the body is too big to be one."""
    body = b""
    async for piece in request.stream():
        body += piece
        if len(body) > LONGEST_BODY:
            return None  # stop reading: nobody types this much
    try:
        fields = parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True, max_num_fields=5)
    except ValueError:  # more fields than the form has
        raise HTTPException(400)
    return fields.get("text", [""])[-1].strip()


@router.get("/chat/{conversation_id}", response_class=HTMLResponse)
def chat_page(request: Request, conversation_id: str, after: str = "") -> Response:
    """The chat. Asked with the mark of what the page already shows, the answer is empty when nothing is new."""
    chat = _chat(conversation_id)
    if chat and after and after == chat["mark"]:
        return Response(status_code=204, headers=PRIVATE)
    return _show(request, chat)


@router.post("/chat/{conversation_id}")
def send(request: Request, conversation_id: str, text: str | None = Depends(typed)) -> Response:
    """Take one message from the customer, act on it, and show the chat again."""
    if _chat(conversation_id) is None:
        return _show(request, None)
    if text is None:
        return _show(request, _chat(conversation_id), status=413, failed=True)
    if text:
        try:
            with budget.for_request():
                conversation.handle_message(conversation_id, text)
        except Exception:
            # Nothing is on record, so the customer is told and gets their words back to send again.
            log.exception("a message typed on the chat page could not be taken")
            return _show(request, _chat(conversation_id), status=503, failed=True, draft=text, headers=TRY_AGAIN)
    # Back to the page, which shows the message and whatever was answered.
    return RedirectResponse(f"/chat/{conversation_id}", status_code=303, headers=PRIVATE)


def _show(request: Request, chat: dict | None, status: int = 200, **more) -> Response:
    """The page for one chat. For no chat, a page that says the link leads nowhere."""
    headers = {**PRIVATE, **more.pop("headers", {})}
    if chat is None:
        return templates.TemplateResponse(request, "customer.html", {"sender": SENDER}, 404, headers)
    context = {"sender": SENDER, "chat": chat, "longest": conversation.LONGEST_MESSAGE, "failed": False, "draft": "", **more}
    return templates.TemplateResponse(request, "customer.html", context, status, headers)


def _chat(conversation_id: str) -> dict | None:
    """What the page shows of one chat: its messages, and whether there is still a box to write in. None for no chat."""
    with db.transaction() as connection:
        row = connection.execute("SELECT id, language, state FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        if row is None:
            return None
        events = connection.execute(
            f"SELECT id, at, kind, detail FROM events WHERE conversation_id = ? AND kind IN ({', '.join('?' * (1 + len(OURS)))})"
            " ORDER BY id",
            (row["id"], THEIRS, *OURS),
        ).fetchall()
    language = row["language"]
    messages, day_before = [], None
    for event in events:
        at = datetime.fromisoformat(event["at"]).astimezone(clock.IST)
        messages.append(
            {
                "mine": event["kind"] == THEIRS,
                "text": json.loads(event["detail"]).get("text", ""),
                "time": at.strftime("%H:%M"),
                # Above the first message of each day: the day, in the chat's language.
                "day": None if at.date() == day_before else f"{at.day} {replies.MONTHS[language][at.month - 1]}",
            }
        )
        day_before = at.date()
    # A customer who has said STOP is sent nothing more, so there is nothing left to write to.
    can_write = row["state"] != "opted_out"
    return {
        "id": row["id"],
        "lang": HTML_LANGUAGES[language],
        "words": WORDS[language],
        "messages": messages,
        "can_write": can_write,
        # Changes whenever what the page shows would change: a new message, or the box going away.
        "mark": f"{events[-1]['id'] if events else 0}{'' if can_write else 'x'}",
    }
