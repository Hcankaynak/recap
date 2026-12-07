"""Chat completions through an OpenAI-compatible endpoint (vLLM)."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

import httpx

from .config import LlmConfig, httpx_verify
from .http import UpstreamError, with_retries

log = logging.getLogger("recap.llm")

_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE = re.compile(r"^```[a-zA-Z0-9_-]*\s*\n(.*?)\n```\s*$", re.S)


def clean_output(text: str) -> str:
    """Remove reasoning blocks and wrapping code fences that reasoning models emit."""
    text = _THINK.sub("", text or "")
    if "</think>" in text:  # opening tag was in the prompt template
        text = text.split("</think>", 1)[1]
    text = text.strip()
    m = _FENCE.match(text)
    if m:
        text = m.group(1).strip()
    return text


def parse_json(text: str) -> Any:
    text = clean_output(text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        return json.loads(text[start : end + 1])
    raise ValueError(f"Model did not return JSON. Output began with: {text[:300]!r}")


class LLM:
    def __init__(self, cfg: LlmConfig):
        self.cfg = cfg
        self.client = httpx.Client(
            base_url=cfg.base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {cfg.api_key}"},
            timeout=cfg.timeout,
            verify=httpx_verify(cfg.verify_ssl),
        )
        self._json_mode = cfg.json_mode

    def chat(self, system: str, user: str, json_mode: bool = False, max_tokens: int | None = None) -> str:
        body: dict[str, Any] = {
            "model": self.cfg.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": self.cfg.temperature,
            "max_tokens": max_tokens or self.cfg.max_tokens,
            **self.cfg.extra_body,
        }
        use_json = json_mode and self._json_mode
        if use_json:
            body["response_format"] = {"type": "json_object"}
        try:
            resp = with_retries(
                lambda: self.client.post("/chat/completions", json=body), self.cfg.retries, "LLM"
            )
        except UpstreamError as e:
            if use_json and e.status in (400, 422):
                log.warning("Server rejected response_format=json_object; continuing without it")
                self._json_mode = False
                body.pop("response_format", None)
                resp = with_retries(
                    lambda: self.client.post("/chat/completions", json=body), self.cfg.retries, "LLM"
                )
            else:
                raise
        data = resp.json()
        choice = data["choices"][0]
        if choice.get("finish_reason") == "length":
            log.warning("LLM output hit max_tokens; consider raising llm.max_tokens")
        return clean_output(choice["message"].get("content") or "")

    def chat_json(self, system: str, user: str) -> Any:
        out = self.chat(system, user, json_mode=True)
        try:
            return parse_json(out)
        except (ValueError, json.JSONDecodeError):
            # One repair attempt.
            fixed = self.chat(
                "You fix malformed JSON. Return only valid JSON, nothing else.",
                f"Fix this so it is valid JSON with the same content:\n\n{out}",
                json_mode=True,
            )
            return parse_json(fixed)

    def list_models(self) -> list[str]:
        resp = self.client.get("/models", timeout=10)
        resp.raise_for_status()
        return [m["id"] for m in resp.json().get("data", [])]

    def close(self) -> None:
        self.client.close()
