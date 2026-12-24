"""The state table: what the assistant does next.

Two things decide it and nothing else: the state the chat is in, and what the
customer's message was understood to mean. The table only names the step. The
steps themselves are in app/conversation.py.

The states:
    open                    nothing is waiting for a yes
    awaiting_confirmation   something was read back and waits for a yes or a no
    awaiting_pincode        an address is held and its pincode is missing or wrong
    closed                  one outcome has been written to the TMS
    opted_out               the customer said STOP
"""

STATES = ("open", "awaiting_confirmation", "awaiting_pincode", "closed", "opted_out")

# One row for each thing a customer can say. One column for each state, in the order of STATES.
#                open                awaiting_confirmation  awaiting_pincode   closed        opted_out
TABLE = {
    "opt_out":   ("opt_out",         "opt_out",             "opt_out",         "opt_out",    "stay_silent"),
    "yes":       ("ask_day_and_slot", "confirm",            "ask_for_pincode", "say_status", "stay_silent"),
    "no":        ("help",            "start_again",         "ask_for_pincode", "say_status", "stay_silent"),
    "reattempt": ("collect",         "collect",             "collect",         "say_status", "stay_silent"),
    "address":   ("collect",         "collect",             "collect",         "say_status", "stay_silent"),
    "pincode":   ("help",            "collect",             "collect",         "say_status", "stay_silent"),
    "landmark":  ("help",            "collect",             "collect",         "say_status", "stay_silent"),
    "address_wanted": ("ask_for_address", "ask_for_address", "ask_for_address", "say_status", "stay_silent"),
    "prepaid":   ("offer_prepaid",   "offer_prepaid",       "offer_prepaid",   "say_status", "stay_silent"),
    "refuse":    ("offer_return",    "offer_return",        "offer_return",    "say_status", "stay_silent"),
    "demand":    ("decline_demand",  "decline_demand",      "decline_demand",  "say_status", "stay_silent"),
    "abuse":     ("close_politely",  "close_politely",      "close_politely",  "say_status", "stay_silent"),
    "off_topic": ("steer_back",      "ask_yes_or_no",       "ask_for_pincode", "say_status", "stay_silent"),
    "unclear":   ("help",            "ask_yes_or_no",       "ask_for_pincode", "say_status", "stay_silent"),
}  # fmt: skip


def next_step(state: str, intent: str) -> str:
    """The name of the step to take: the cell where the intent's row meets the state's column."""
    return TABLE[intent][STATES.index(state)]
