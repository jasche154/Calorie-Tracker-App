import httpx
import pytest

import ai_provider
import settings
from ai_provider import AIProviderError, ask_claude

KEY = "sk-ant-test-0123456789"
SYSTEM = "RULES-AND-CONTEXT-MARKER"
QUESTION = "QUESTION-MARKER how much protein"
ANSWER = "ANSWER-MARKER about 150 g"
REPLY = {
    "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-fable-5-2",
    "content": [{"type": "thinking", "thinking": "", "signature": "x"}, {"type": "text", "text": ANSWER}],
    "stop_reason": "end_turn", "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 5},
}


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", KEY)
    monkeypatch.setattr(settings, "AI_MODEL", "claude-fable-5-2")


def fake_post(payload=None, status=200, exc=None, text=None, sent=None):
    def _post(url, **kwargs):
        if sent is not None:
            sent.append({"url": url, **kwargs})
        if exc:
            raise exc
        request = httpx.Request("POST", url)
        if text is not None:
            return httpx.Response(status, text=text, request=request)
        return httpx.Response(status, json=payload, request=request)
    return _post


def test_sends_the_documented_request_and_returns_the_text(monkeypatch):
    sent = []
    monkeypatch.setattr(ai_provider.httpx, "post", fake_post(REPLY, sent=sent))

    assert ask_claude(SYSTEM, QUESTION) == ANSWER

    [call] = sent
    assert call["url"] == "https://api.anthropic.com/v1/messages"
    assert call["headers"] == {
        "x-api-key": KEY, "anthropic-version": "2026-10-21", "content-type": "application/json",
    }
    assert call["json"] == {
        "model": "claude-fable-5-2",
        "max_tokens": ai_provider.MAX_OUTPUT_TOKENS,
        "system": [{"type": "text", "text": SYSTEM}],
        # The rules travel as the system prompt; the person's words only ever as the user message.
        "messages": [{"role": "user", "content": QUESTION}],
        "output_config": {"effort": "low"},
    }
    assert call["timeout"] == ai_provider.TIMEOUT_SECONDS
    assert KEY not in call["url"]


def test_output_is_capped_and_the_model_comes_from_the_settings(monkeypatch):
    sent = []
    monkeypatch.setattr(settings, "AI_MODEL", "claude-haiku-5-5")
    monkeypatch.setattr(ai_provider.httpx, "post", fake_post(REPLY, sent=sent))
    ask_claude(SYSTEM, QUESTION)
    assert sent[0]["json"]["model"] == "claude-haiku-5-5"
    assert 0 < sent[0]["json"]["max_tokens"] <= 4000


def test_several_text_blocks_are_joined(monkeypatch):
    reply = {**REPLY, "content": [{"type": "text", "text": "One. "}, {"type": "text", "text": "Two."}]}
    monkeypatch.setattr(ai_provider.httpx, "post", fake_post(reply))
    assert ask_claude(SYSTEM, QUESTION) == "One. Two."


PROVIDER_ERROR = {"type": "error", "error": {"type": "overloaded_error", "message": "PROVIDER-TEXT-MARKER"}}


@pytest.mark.parametrize("post", [
    fake_post(exc=httpx.ConnectError("refused")),
    fake_post(exc=httpx.ReadTimeout("slow")),
    fake_post(PROVIDER_ERROR, status=529),
    fake_post(PROVIDER_ERROR, status=401),
    fake_post(PROVIDER_ERROR, status=400),
    fake_post(text="<html>not json</html>"),
    fake_post(["not", "an", "object"]),
    fake_post({**REPLY, "stop_reason": "max_tokens"}),  # cut off mid-answer
    fake_post({**REPLY, "stop_reason": "refusal", "content": []}),
    fake_post({**REPLY, "stop_reason": "something-new PROVIDER-TEXT-MARKER"}),
    fake_post({**REPLY, "content": "PROVIDER-TEXT-MARKER"}),
    fake_post({"type": "message"}),
], ids=[
    "no-connection", "timeout", "overloaded", "bad-key", "bad-request", "not-json", "not-an-object",
    "cut-off", "refused", "unknown-stop-reason", "content-not-a-list", "nothing-in-it",
])
def test_every_failure_is_the_one_error_and_leaks_nothing(monkeypatch, caplog, post):
    monkeypatch.setattr(ai_provider.httpx, "post", post)
    with caplog.at_level("DEBUG"), pytest.raises(AIProviderError) as raised:
        ask_claude(SYSTEM, QUESTION)

    # Not in the error, not in what it was raised from, and not in the log.
    told = f"{raised.value} {raised.value.__cause__} {caplog.text}"
    for secret in (KEY, SYSTEM, QUESTION, ANSWER, "PROVIDER-TEXT-MARKER"):
        assert secret not in told
    # A traceback of this error never shows the httpx error (and the response) behind it.
    assert raised.value.__context__ is None or raised.value.__suppress_context__
    assert caplog.text  # the operator still learns that it failed


def test_blocks_that_are_not_text_are_skipped(monkeypatch):
    reply = {**REPLY, "content": [{"type": "thinking", "thinking": "hidden"}, "junk", {"type": "text", "text": 5}]}
    monkeypatch.setattr(ai_provider.httpx, "post", fake_post(reply))
    assert ask_claude(SYSTEM, QUESTION) == ""


def test_success_logs_nothing(monkeypatch, caplog):
    monkeypatch.setattr(ai_provider.httpx, "post", fake_post(REPLY))
    with caplog.at_level("DEBUG", logger="ai_provider"):
        ask_claude(SYSTEM, QUESTION)
    assert caplog.text == ""


def test_dependency_hands_out_the_real_function():
    assert ai_provider.get_ai_provider() is ask_claude
