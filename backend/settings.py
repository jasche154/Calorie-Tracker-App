"""Deployment switches read from the environment."""
import logging
import os

logger = logging.getLogger(__name__)


MAX_SETTING_DIGITS = 9


def whole_number(name: str, default: int) -> int:
    """A numeric setting; a value that is not a whole number is reported and the default used,
    so a typo in an optional setting never keeps the app from starting."""
    raw = os.getenv(name, "").strip()
    # The length limit keeps int() from ever refusing an absurdly long number.
    if raw.isdecimal() and len(raw) <= MAX_SETTING_DIGITS:
        return int(raw)
    if raw:
        # An error, not a warning: for a spending cap, the default may be far from what was meant.
        logger.error("%s is not a whole number, so the default of %s is used.", name, default)
    return default


# Set DEV_MODE=1 when running on your own machine. Without it the app assumes other people
# can reach it: the session cookie requires HTTPS, sign-in codes are only ever emailed
# (never written to the log), and data from before accounts existed is not handed to
# whoever signs up first.
DEV_MODE = os.getenv("DEV_MODE", "0") == "1"

# Outside DEV_MODE, the one address allowed to adopt data logged before accounts existed.
ADOPT_EXISTING_DATA_FOR = os.getenv("ADOPT_EXISTING_DATA_FOR", "").strip().lower()

# The AI features (see backend/README.md) exist only when the operator sets both of these.
# Switching them on sends what the README lists to Anthropic, and the bill is the operator's.
AI_FEATURES_SETTING = os.getenv("AI_FEATURES", "").strip().lower()
AI_FEATURES = AI_FEATURES_SETTING == "on"
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
AI_MODEL = os.getenv("AI_MODEL", "").strip() or "claude-fable-5-2"
# Questions a day from everyone together: the ceiling on the operator's bill however many accounts sign up.
AI_MAX_QUESTIONS_PER_DAY = whole_number("AI_MAX_QUESTIONS_PER_DAY", 500)
