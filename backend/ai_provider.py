"""The one place the app talks to Anthropic's Claude (Messages API, https://platform.claude.com/docs/en/api/messages).

Nothing here is reachable unless the operator switched the AI features on (settings.py) and the
person opted in (ai_access.py). The API key, what is sent and what comes back are never logged:
log lines carry the kind of failure and nothing else.
"""

import logging

import httpx

import settings

logger = logging.getLogger(__name__)

MESSAGES_URL = "https://api.anthropic.com/v1/messages"
API_VERSION = "2026-10-21"
# A short answer at low effort takes seconds; a call still waiting after this is not coming.
TIMEOUT_SECONDS = 30
# Hard cap on what one answer can cost. It also covers the model's own thinking, so it is well above
# the few sentences an answer needs; an answer cut off at the cap is treated as a failure.
MAX_OUTPUT_TOKENS = 2000
# Short practical answers do not need deep reasoning, and lower effort is faster and cheaper.
EFFORT = "low"
FINISHED = "end_turn"
OTHER_STOP_REASONS = frozenset(
    {"max_tokens", "stop_sequence", "tool_use", "pause_turn", "refusal", "model_context_window_exceeded"}
)


class AIProviderError(Exception):
    """Any way the call can fail. Carries no text from the provider."""


def ask_claude(system: str, content: str | list[dict]) -> str:
    """One question, one answer: the text of Claude's reply to `content` under `system`.

    `content` is the user message: a string, or content blocks (which is how a photo is sent, see food_photo.py).
    Raises AIProviderError on any failure, including an answer that was refused or cut off.
    """
    body = {
        "model": settings.AI_MODEL,
        "max_tokens": MAX_OUTPUT_TOKENS,
        "system": [{"type": "text", "text": system}],
        "messages": [{"role": "user", "content": content}],
        "output_config": {"effort": EFFORT},
    }
    headers = {
        "x-api-key": settings.ANTHROPIC_API_KEY,
        "anthropic-version": API_VERSION,
        "content-type": "application/json",
    }
    try:
        resp = httpx.post(MESSAGES_URL, json=body, headers=headers, timeout=TIMEOUT_SECONDS)
        resp.raise_for_status()
        message = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        logger.warning("Claude request failed: %s, status %s", type(exc).__name__, status)
        # "from None": the original error holds the response, and must not travel with this one.
        raise AIProviderError("request failed") from None
    return _text_of(message)


def _text_of(message: object) -> str:
    stop_reason = message.get("stop_reason") if isinstance(message, dict) else None
    blocks = message.get("content") if isinstance(message, dict) else None
    if stop_reason != FINISHED or not isinstance(blocks, list):
        # Only a value from the documented list is written out, never anything else the reply held.
        logger.warning("Claude gave no usable answer: %s", stop_reason if stop_reason in OTHER_STOP_REASONS else "unexpected reply")
        raise AIProviderError("no usable answer")
    # Thinking blocks and anything else that is not text are skipped.
    return "".join(
        block["text"] for block in blocks
        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str)
    )


def get_ai_provider():
    """FastAPI dependency so tests can swap in a fake provider."""
    return ask_claude
