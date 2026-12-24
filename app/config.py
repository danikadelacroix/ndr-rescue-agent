"""Settings read from environment variables."""

import os
from pathlib import Path

TMS_BASE_URL = os.environ.get("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net")

# The eval endpoints let a test harness play the customer. Off unless switched on.
EVAL_HOOKS_ENABLED = os.environ.get("EVAL_HOOKS_ENABLED", "") == "1"

# How long one TMS call may keep trying before giving up. After a 429 the TMS
# makes us wait until its minute ends, which can be up to 60 seconds. 45 sits
# out most of those waits and still answers the caller inside a minute.
TMS_CALL_BUDGET_SECONDS = float(os.environ.get("TMS_CALL_BUDGET_SECONDS", "45"))

# How long one request to the eval endpoints may take in all, however many TMS
# calls it makes. Long enough to sit out one short rate-limit wait, and short
# enough to answer a caller who waits a minute. When it runs out, a write that
# is not confirmed yet is left with the outbox, and the reply says so.
REQUEST_BUDGET_SECONDS = float(os.environ.get("REQUEST_BUDGET_SECONDS", "50"))

# How long a customer is given to reply before the one reminder goes out, and
# how long after the reminder before the chat is flagged for the operations
# desk. The second wait is the same as the first unless it is set.
REMINDER_AFTER_MINUTES = float(os.environ.get("REMINDER_AFTER_MINUTES", "30"))
FLAG_AFTER_REMINDER_MINUTES = float(os.environ.get("FLAG_AFTER_REMINDER_MINUTES") or REMINDER_AFTER_MINUTES)

# The TMS account whose failed deliveries the console shows: the API key of the
# courier's own account. Empty means the console has nothing to show.
TMS_API_KEY = os.environ.get("TMS_API_KEY", "")

# The one account that can sign in to the console. With no password set, nobody can.
CONSOLE_EMAIL = os.environ.get("CONSOLE_EMAIL", "desk@dellivery.example")
CONSOLE_PASSWORD = os.environ.get("CONSOLE_PASSWORD", "")
# Set to 1 on a demo site. The sign-in page then has a button that signs in as that account with nothing typed.
DEMO_SIGN_IN = os.environ.get("DEMO_SIGN_IN", "") == "1"

# How a customer can reach a person at the operations desk. Given in the reply to an angry message.
DESK_CONTACT = os.environ.get("DESK_CONTACT", "help@dellivery.example")

# The SQLite database file. The default sits in data/ next to the code. In the
# container it points into the mounted volume, so it survives a redeploy.
DATABASE_PATH = os.environ.get("DATABASE_PATH", str(Path(__file__).parent.parent / "data" / "ndr_rescue.db"))

# The language model that reads the messages the word rules cannot. With no key
# the model is off and the app runs on the word rules alone. The key is an
# Anthropic API key. It has its own name here so that a key set in a shell for
# some other tool is never picked up by accident.
MODEL_API_KEY = os.environ.get("MODEL_API_KEY", "")
MODEL_NAME = os.environ.get("MODEL_NAME", "claude-haiku-5-5")
# One try, this long at most. After that the word rules decide.
MODEL_TIMEOUT_SECONDS = float(os.environ.get("MODEL_TIMEOUT_SECONDS", "8"))
# The most model calls in one day, counted in Indian time. It caps what a day can cost.
MODEL_DAILY_CALL_CAP = int(os.environ.get("MODEL_DAILY_CALL_CAP", "500"))
# The provider's price in US dollars for a million tokens, in and out. Used to log what each call cost.
MODEL_USD_PER_MTOK_IN = float(os.environ.get("MODEL_USD_PER_MTOK_IN", "0.10"))
MODEL_USD_PER_MTOK_OUT = float(os.environ.get("MODEL_USD_PER_MTOK_OUT", "0.50"))

# The page a customer chats on. Whoever has a chat's link can read that chat
# and write in it without signing in, so the page is off unless switched on.
CUSTOMER_CHAT_ENABLED = os.environ.get("CUSTOMER_CHAT_ENABLED", "") == "1"

# The brands in the pilot, with commas between them: the brands whose customers
# are written to when a delivery fails. The timer reads the failed deliveries
# of the TMS_API_KEY account and opens a chat for each one of these brands.
# With no brand named it opens none, and the TMS's list is never read.
PILOT_BRANDS = [name.strip() for name in os.environ.get("PILOT_BRANDS", "").split(",") if name.strip()]
