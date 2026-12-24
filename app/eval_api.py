"""Test endpoints: a harness plays the customer through these two calls.

What they promise, whatever goes wrong behind them, is written out as tests in
tests/test_contract.py: an answer within the request's time budget, a planned
status for every failure, and never a 500.
"""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app import budget, conversation, tms
from app.tms import TmsRejected, TmsUnavailable

router = APIRouter(prefix="/api/eval")

LONGEST_AWB = 100  # characters. No tracking number comes near this
NO_SUCH_DELIVERY = "No failed delivery found for this AWB."
KEY_REFUSED = "The TMS refused this API key."
# Sent with every 503. Nothing was done, so the same call can be sent again.
TRY_AGAIN = {"Retry-After": "5"}


class StartRequest(BaseModel):
    awb: str
    tms_api_key: str


class MessageRequest(BaseModel):
    text: str


@router.post("/conversations")
def start_conversation(request: StartRequest) -> dict:
    """Start the conversation for a shipment's failed delivery."""
    key = request.tms_api_key
    if not (key.isascii() and key.isprintable()):
        # It could not even be put in a request header, so no TMS would take it.
        raise HTTPException(401, KEY_REFUSED)
    if len(request.awb) > LONGEST_AWB:
        raise HTTPException(404, NO_SUCH_DELIVERY)

    with budget.for_request():
        client = tms.client_for(key)
        try:
            ndr = client.find_ndr(request.awb)
        except TmsRejected as refusal:
            if refusal.status in (401, 403):
                raise HTTPException(401, KEY_REFUSED)
            ndr = None  # any other refusal means the TMS has no such delivery
        except TmsUnavailable:
            raise HTTPException(503, "The TMS did not answer in time. Please try again.", headers=TRY_AGAIN)
        finally:
            client.close()
        if ndr is None:
            raise HTTPException(404, NO_SUCH_DELIVERY)

        try:
            conversation_id, messages = conversation.start(ndr, key)
        except conversation.UnreadableOrder:
            raise HTTPException(404, NO_SUCH_DELIVERY)
    return {"conversation_id": conversation_id, "messages": [{"text": text} for text in messages]}


@router.post("/conversations/{conversation_id}/messages")
def deliver_message(conversation_id: str, request: MessageRequest) -> dict:
    """Deliver one customer message. Answers once it has been acted on, or when the request's time is up."""
    with budget.for_request():
        messages = conversation.handle_message(conversation_id, request.text)
    if messages is None:
        raise HTTPException(404, "Unknown conversation.")
    return {"messages": [{"text": text} for text in messages]}
