"""Deployment switches read from the environment."""
import os

# Set DEV_MODE=1 when running on your own machine. Without it the app assumes other people
# can reach it: the session cookie requires HTTPS, sign-in codes are only ever emailed
# (never written to the log), and data from before accounts existed is not handed to
# whoever signs up first.
DEV_MODE = os.getenv("DEV_MODE", "0") == "1"

# Outside DEV_MODE, the one address allowed to adopt data logged before accounts existed.
ADOPT_EXISTING_DATA_FOR = os.getenv("ADOPT_EXISTING_DATA_FOR", "").strip().lower()

# The AI features (see backend/README.md) exist only when the operator sets both of these.
# Switching them on sends what the README lists to Anthropic, and the bill is the operator's.
AI_FEATURES = os.getenv("AI_FEATURES", "").strip().lower() == "on"
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
AI_MODEL = os.getenv("AI_MODEL", "").strip() or "claude-fable-5-2"
# Questions a day from everyone together: the ceiling on the operator's bill however many accounts sign up.
AI_MAX_QUESTIONS_PER_DAY = int(os.getenv("AI_MAX_QUESTIONS_PER_DAY", "").strip() or 500)
