"""An optional model that picks a template and fills its fields from one sentence.

The model never writes a rule. It names one of the known templates and gives plain values
for its fields; every value passes the same checks as a `--set` flag, and anything else is
refused. Only the sentence is sent. Rules, traces and arguments never leave the machine.
"""

from __future__ import annotations

import json
import os
from typing import Protocol
from urllib.parse import urlparse

import httpx

from veto.assist.templates import TEMPLATES, DraftError, _check

__all__ = ["LlmClient", "OpenAICompatible", "fill_with_llm"]

TIMEOUT_SECONDS = 20.0
MAX_ANSWER_CHARS = 4000


class LlmClient(Protocol):
    def complete(self, system: str, user: str) -> str: ...


def _unusable(reason: str) -> DraftError:
    return DraftError(f"the model's answer could not be used ({reason})")


class OpenAICompatible:
    """A chat endpoint that speaks the common `/chat/completions` format."""

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._model = model
        self._key = api_key
        self._transport = transport

    @classmethod
    def from_env(cls) -> OpenAICompatible:
        names = ("VETO_ASSIST_LLM_URL", "VETO_ASSIST_LLM_MODEL", "VETO_ASSIST_LLM_KEY")
        missing = [n for n in names if not os.environ.get(n)]
        if missing:
            raise DraftError(f"--llm needs these environment variables: {', '.join(missing)}")
        url = os.environ["VETO_ASSIST_LLM_URL"]
        if urlparse(url).scheme not in ("http", "https"):
            raise DraftError("VETO_ASSIST_LLM_URL must start with http:// or https://")
        return cls(url, os.environ["VETO_ASSIST_LLM_MODEL"], os.environ["VETO_ASSIST_LLM_KEY"])

    def complete(self, system: str, user: str) -> str:
        payload = {
            "model": self._model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        try:
            with httpx.Client(
                timeout=TIMEOUT_SECONDS, transport=self._transport, follow_redirects=False
            ) as http:
                response = http.post(
                    self._url, json=payload, headers={"Authorization": f"Bearer {self._key}"}
                )
            if response.status_code != 200:
                raise _unusable(f"the endpoint answered {response.status_code}")
            content = response.json()["choices"][0]["message"]["content"]
        except DraftError:
            raise
        except httpx.HTTPError as exc:
            raise _unusable(f"the request failed: {type(exc).__name__}") from None
        except (ValueError, KeyError, IndexError, TypeError):
            raise _unusable("the reply was not a chat answer") from None
        if not isinstance(content, str):
            raise _unusable("the reply was not text")
        return content


def _system_prompt() -> str:
    lines = [
        "Choose one template for the user's sentence and give values for its fields.",
        'Reply with only one JSON object: {"template": NAME, "values": {FIELD: VALUE}}.',
        "Values are plain strings. Leave a field out when the sentence does not say it.",
        "Templates and their fields:",
    ]
    for t in TEMPLATES:
        lines.append(f"- {t.name}: {', '.join(f.name for f in t.fields)}")
    return "\n".join(lines)


def fill_with_llm(client: LlmClient, sentence: str) -> tuple[str, dict[str, str]]:
    """Ask the model for a template name and field values. Raises DraftError if unusable."""
    answer = client.complete(_system_prompt(), sentence)
    if not isinstance(answer, str) or len(answer) > MAX_ANSWER_CHARS:
        raise _unusable("too long or not text")
    try:
        obj = json.loads(answer)
    except ValueError:
        raise _unusable("not JSON") from None
    if not isinstance(obj, dict) or set(obj) != {"template", "values"}:
        raise _unusable("not the expected object")
    template = next((t for t in TEMPLATES if t.name == obj["template"]), None)
    values = obj["values"]
    if template is None or not isinstance(values, dict):
        raise _unusable("unknown template or no values")
    known = {f.name for f in template.fields}
    checked: dict[str, str] = {}
    for key, raw in values.items():
        if key not in known:
            raise _unusable("an unknown field")
        if isinstance(raw, bool) or not isinstance(raw, str | int):
            raise _unusable(f"{key} is not a string or a whole number")
        try:
            checked[key] = _check(template, key, str(raw))
        except DraftError:
            raise _unusable(f"{key} is not an acceptable value") from None
    return template.name, checked
