"""Deployment switches read from the environment."""
import os

# Set DEV_MODE=1 when running on your own machine. Without it the app assumes other people
# can reach it: the session cookie requires HTTPS, sign-in codes are only ever emailed
# (never written to the log), and data from before accounts existed is not handed to
# whoever signs up first.
DEV_MODE = os.getenv("DEV_MODE", "0") == "1"

# Outside DEV_MODE, the one address allowed to adopt data logged before accounts existed.
ADOPT_EXISTING_DATA_FOR = os.getenv("ADOPT_EXISTING_DATA_FOR", "").strip().lower()
