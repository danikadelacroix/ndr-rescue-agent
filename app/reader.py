"""Reading a customer's message: the word rules first, a language model for the rest.

Every message takes one of three paths. The path is saved with the decision.

    rule       The word rules read it and that was enough. It had a fixed
               shape (STOP, a yes or a no, an address, one day and one slot, a
               pincode). Or it looks like an address, which is never shown to
               a model. Or the chat is already over.
    model      The rules were not sure, so the message was masked and a model
               read it. Its answer is checked below before it is used.
    degraded   A model should have read it and could not: no key, too slow,
               an error, an answer outside the fixed shape, or the day's
               calls used up. The word rules' read stands.

The model only ever says what a message means. What to do about it is decided
in app/policy.py and done in app/conversation.py, the same as for a rule.
"""

from dataclasses import dataclass

from app import extract, mask, model
from app.understand import STOP_COMMANDS, Understanding, understand


@dataclass(frozen=True)
class Reading:
    said: Understanding
    path: str  # rule, model or degraded
    call: model.Call | None = None  # the model call, if the model was asked


# What the model is told the assistant is waiting for. Nothing from the order is in these.
WAITING_FOR = {
    "open": "The assistant is waiting for the customer to say what they want done about the delivery.",
    "awaiting_pincode": "The assistant holds a new address from the customer and has asked for its 6-digit pincode.",
    "awaiting_confirmation": "The assistant has read back {what} and asked the customer to confirm with yes or no.",
}
READ_BACK = {
    "reattempt": "a new delivery day and time of day",
    "address": "a corrected delivery address",
    "address_and_reattempt": "a corrected delivery address with a new delivery day and time of day",
    "prepaid": "a switch from cash on delivery to online payment",
    "rto": "the return of the parcel to the seller",
}
# A model's opt-out is believed only for a message with one of these, or a "not" word, in it.
STOP_HINTS = {*STOP_COMMANDS, "band", "बंद", "remove", "block", "நிறுத்து", "நிறுத்துங்கள்"}


def read(text: str, chat) -> Reading:
    """What this message means, and which path read it. `chat` is the Conversation it belongs to."""
    said = understand(text)
    if said.sure or chat.state in ("closed", "opted_out"):
        return Reading(said, "rule")
    if said.intent == "pincode" and chat.line1:
        return Reading(said, "rule")  # the pincode for the address this chat holds
    if extract.looks_like_address(text):
        # An address stays in the app. If the rules could not read it either, it is asked for again.
        if said.intent in ("unclear", "pincode"):
            said = Understanding("address_wanted", unreadable=True)
        return Reading(said, "rule")

    call = model.ask(mask.mask(text, chat.names, chat.places), _waiting_for(chat))
    if call.answer is None:
        return Reading(said, "degraded", call)
    return Reading(_checked(call.answer, said, text), "model", call)


def _waiting_for(chat) -> str:
    return WAITING_FOR[chat.state].format(what=READ_BACK.get(chat.proposal, "a request"))


def _checked(answer: model.Answer, rules: Understanding, text: str) -> Understanding:
    """The model's answer as an Understanding, after the checks code keeps for itself."""
    words = set(extract.normalise(text).split())
    intent = answer.intent

    if intent == "unclear":
        return rules  # the model has no better idea than the word rules
    if intent == "yes":
        if rules.intent in ("demand", "refuse"):
            return rules  # a yes with a price demand or a refusal in it is not a plain yes
        if words & extract.NEGATIONS:
            intent = "unclear"  # "yes, but not tomorrow": the assistant asks again
    if intent == "opt_out" and not words & (extract.NEGATIONS | STOP_HINTS):
        intent = "unclear"  # an opt-out is the one write that needs no yes, so it needs a stop word

    if intent == "reattempt":
        return Understanding("reattempt", answer.day, answer.slot)
    if intent == "change_address":
        return Understanding("address_wanted", answer.day, answer.slot)
    if intent == "refuse":
        return Understanding("refuse", refusal=answer.refusal or "not_wanted")
    return Understanding(intent)
