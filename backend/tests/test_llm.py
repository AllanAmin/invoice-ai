import json

import httpx
import pytest

from app import llm
from app.llm import BadAnswer, LLMUnavailable, ask_json


def answer(value, reason="STOP"):
    return httpx.Response(200, json={"candidates": [{"finishReason": reason, "content": {"parts": [{"text": value}]}}]})


@pytest.fixture
def gemini(monkeypatch):
    """Plays a list of answers. Returns the requests that were made."""

    def use(*answers):
        requests, waits, queue = [], [], list(answers)

        def handle(request):
            requests.append(request)
            item = queue.pop(0) if len(queue) > 1 else queue[0]
            if isinstance(item, Exception):
                raise item
            return item

        monkeypatch.setattr(llm, "client", httpx.Client(transport=httpx.MockTransport(handle)))
        monkeypatch.setattr(llm.settings, "gemini_api_key", "secret-key")
        monkeypatch.setattr(llm.time, "sleep", waits.append)
        return requests, waits

    return use


def test_answer_and_key_not_in_url(gemini):
    requests, _ = gemini(answer('{"a": 1}'))
    assert ask_json("system", "user", {}) == {"a": 1}
    assert "secret-key" not in str(requests[0].url)
    assert json.loads(requests[0].content)["generationConfig"]["temperature"] == 0


def test_busy_service_is_tried_again(gemini):
    limit = httpx.Response(429, text='{"retryDelay": "12s"}')
    requests, waits = gemini(httpx.ConnectError("down"), limit, httpx.Response(503), answer("{}"))
    assert ask_json("s", "u", {}) == {}
    models = [str(r.url).split("/")[-1].split(":")[0] for r in requests]
    main, backup = llm.settings.gemini_model, llm.settings.gemini_backup_model
    assert models == [main, backup, main, backup]
    assert len(waits) == 1  # the backup is asked without waiting
    assert 12 <= waits[0] < 13.1  # waits as long as Google asks


def test_daily_limit_stops_at_once(gemini):
    requests, waits = gemini(httpx.Response(429, text='{"retryDelay": "40000s"}'))
    with pytest.raises(LLMUnavailable, match="limit"):
        ask_json("s", "u", {})
    assert len(requests) == 2 and waits == []


def test_wrong_key_is_not_tried_again(gemini):
    requests, _ = gemini(httpx.Response(400, text="API_KEY_INVALID"))
    with pytest.raises(LLMUnavailable, match="key"):
        ask_json("s", "u", {})
    assert len(requests) == 1


def test_missing_key(monkeypatch):
    monkeypatch.setattr(llm.settings, "gemini_api_key", "")
    with pytest.raises(LLMUnavailable, match="not set"):
        ask_json("s", "u", {})


@pytest.mark.parametrize("bad", [answer('{"a": ', "MAX_TOKENS"), answer("no json"), httpx.Response(200, json={})])
def test_unusable_answer(gemini, bad):
    gemini(bad)
    with pytest.raises(BadAnswer):
        ask_json("s", "u", {})
