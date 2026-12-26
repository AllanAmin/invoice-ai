"""Sends one question to Google Gemini and returns its JSON answer."""
import json
import logging
import random
import re
import ssl
import time

import httpx

from app.config import settings

log = logging.getLogger(__name__)
URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
TRIES = 6
MAX_WAIT = 65  # the per-minute limit of the free plan resets within this time

# One shared client reuses connections. The system certificates include those from certs/.
client = httpx.Client(timeout=httpx.Timeout(90, connect=15), verify=ssl.create_default_context())


class LLMUnavailable(Exception):
    """No answer now (limit, network, wrong key). The message is shown to the user."""


class BadAnswer(Exception):
    """The AI answered, but the answer cannot be used."""


def wait_time(response: httpx.Response | None, attempt: int) -> float:
    if response is not None:
        asked = re.search(r'"retryDelay":\s*"([\d.]+)s"', response.text)
        if asked:
            return float(asked.group(1)) + random.random()
    return 2**attempt + random.random()


def ask_json(system: str, user: str, schema: dict) -> dict:
    if not settings.gemini_api_key:
        raise LLMUnavailable("The AI key is not set. Add GEMINI_API_KEY to .env.")
    body = {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {
            "temperature": 0,  # same document, same answer
            "responseMimeType": "application/json",
            "responseSchema": schema,
        },
    }
    for attempt in range(1, TRIES + 1):
        # Take turns: if the main model is busy, ask the backup model at once, and only then wait
        use_backup = attempt % 2 == 0
        response = None
        try:
            response = client.post(
                URL.format(model=settings.gemini_backup_model if use_backup else settings.gemini_model),
                json=body,
                headers={"x-goog-api-key": settings.gemini_api_key},  # not in the URL: URLs end up in logs
            )
        except httpx.TransportError as error:
            log.warning("AI connection problem: %s", type(error).__name__)
        if response is not None:
            if response.status_code == 200:
                return parse_answer(response.json())
            log.warning("AI answered with status %s", response.status_code)
            if response.status_code in (401, 403) or "API_KEY_INVALID" in response.text:
                raise LLMUnavailable("The AI key was not accepted. Check GEMINI_API_KEY in .env.")
            # 429 = limit reached, 404 = Google retired this model
            if response.status_code not in (404, 429) and response.status_code < 500:
                raise LLMUnavailable(f"The AI service refused the request (status {response.status_code}).")
        if not use_backup:
            continue
        wait = wait_time(response, attempt // 2)
        if attempt == TRIES or wait > MAX_WAIT:
            break
        time.sleep(wait)
    if response is not None and response.status_code == 429:
        raise LLMUnavailable("The AI usage limit is reached. Try again later.")
    raise LLMUnavailable("The AI service is not reachable. Try again later.")


def parse_answer(data: dict) -> dict:
    try:
        candidate = data["candidates"][0]
        if candidate.get("finishReason") != "STOP":  # for example MAX_TOKENS: the JSON is cut off
            raise BadAnswer(f"stopped early: {candidate.get('finishReason')}")
        text = "".join(p.get("text", "") for p in candidate["content"]["parts"] if not p.get("thought"))
        return json.loads(text)
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise BadAnswer("no usable JSON") from error
