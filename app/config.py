"""Settings read from environment variables."""

import os

TMS_BASE_URL = os.environ.get("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net")

# The eval endpoints let a test harness play the customer. Off unless switched on.
EVAL_HOOKS_ENABLED = os.environ.get("EVAL_HOOKS_ENABLED", "") == "1"
