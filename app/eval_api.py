"""Test endpoints: a harness plays the customer through these two calls."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app import config, conversation
from app.tms import TmsClient, TmsRejected, TmsUnavailable

router = APIRouter(prefix="/api/eval")

# Conversations are kept in memory for now, so a restart forgets them.
conversations: dict[str, conversation.Conversation] = {}


class StartRequest(BaseModel):
    awb: str
    tms_api_key: str


class MessageRequest(BaseModel):
    text: str


def make_tms_client(api_key: str) -> TmsClient:
    return TmsClient(config.TMS_BASE_URL, api_key)


@router.post("/conversations")
def start_conversation(request: StartRequest) -> dict:
    """Start the conversation for a shipment's failed delivery."""
    tms = make_tms_client(request.tms_api_key)
    try:
        ndr = tms.find_ndr(request.awb)
    except TmsRejected as error:
        status = 401 if error.status == 401 else 502
        raise HTTPException(status, "The TMS refused the lookup.")
    except TmsUnavailable:
        raise HTTPException(503, "The TMS did not answer. Please try again.")
    if ndr is None:
        raise HTTPException(404, "No failed delivery found for this AWB.")

    convo, messages = conversation.start(ndr, tms)
    conversations[convo.id] = convo
    return {"conversation_id": convo.id, "messages": [{"text": text} for text in messages]}


@router.post("/conversations/{conversation_id}/messages")
def deliver_message(conversation_id: str, request: MessageRequest) -> dict:
    """Deliver one customer message. Answers only after acting on it."""
    convo = conversations.get(conversation_id)
    if convo is None:
        raise HTTPException(404, "Unknown conversation.")
    messages = conversation.handle_message(convo, request.text)
    return {"messages": [{"text": text} for text in messages]}
