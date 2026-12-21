"""The words the assistant says. English only for now."""

OPENER = (
    "Hi {name}, this is Dellivery, the delivery partner for {brand}. "
    "We could not deliver your order ({item}) today. "
    "When should we try again? Please reply with a day and a time of day: "
    "morning, afternoon or evening. Reply STOP to stop these messages."
)
READ_BACK = "To confirm: we will deliver on {day} in the {slot}. Is this correct?"
BOOKED = "Done. Your delivery is booked for {day} in the {slot}. Thank you."
ALREADY_BOOKED = "Your delivery is already booked for {day} in the {slot}."
ASK_DAY_AND_SLOT = (
    "Please tell me a day (today, tomorrow or the day after tomorrow) "
    "and a time of day: morning, afternoon or evening."
)
ASK_WHAT_TO_CHANGE = "No problem. Which day and time of day would suit you?"
COULD_NOT_BOOK = "Sorry, we could not book that. Please choose another day and time of day."
NOT_CONFIRMED_YET = "We have received your request and will confirm it shortly."
