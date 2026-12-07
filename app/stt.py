"""Speech-to-text through an OpenAI-compatible transcription endpoint (vLLM serving Whisper)."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import httpx

from .config import SttConfig, httpx_verify
from .http import UpstreamError, with_retries

log = logging.getLogger("recap.stt")


class Transcriber:
    def __init__(self, cfg: SttConfig):
        self.cfg = cfg
        self.client = httpx.Client(
            base_url=cfg.base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {cfg.api_key}"},
            timeout=cfg.timeout,
            verify=httpx_verify(cfg.verify_ssl),
        )
        self._format = cfg.response_format
        self._filters = {f.strip().lower() for f in cfg.hallucination_filters}

    def _request(self, path: Path, fmt: str) -> httpx.Response:
        data = {
            "model": self.cfg.model,
            "response_format": fmt,
            "temperature": str(self.cfg.temperature),
        }
        if fmt == "verbose_json":
            data["timestamp_granularities[]"] = "segment"
        if self.cfg.language and self.cfg.language != "auto":
            data["language"] = self.cfg.language
        if self.cfg.prompt:
            data["prompt"] = self.cfg.prompt

        def call() -> httpx.Response:
            with path.open("rb") as f:
                return self.client.post(
                    "/audio/transcriptions", data=data, files={"file": (path.name, f, "audio/wav")}
                )

        return with_retries(call, self.cfg.retries, f"STT {path.name}")

    def transcribe_chunk(self, path: Path, offset: float, length: float) -> list[dict]:
        try:
            resp = self._request(path, self._format)
        except UpstreamError as e:
            # Older vLLM builds only support "json"/"text": remember and fall back.
            if self._format == "verbose_json" and e.status in (400, 422):
                log.warning("verbose_json not supported by STT server, falling back to json")
                self._format = "json"
                resp = self._request(path, "json")
            else:
                raise
        body = resp.json()
        segs = body.get("segments") if isinstance(body, dict) else None
        out: list[dict] = []
        if segs:
            for s in segs:
                text = (s.get("text") or "").strip()
                if text and text.lower() not in self._filters:
                    out.append(
                        {
                            "start": round(offset + float(s.get("start", 0)), 2),
                            "end": round(offset + float(s.get("end", length)), 2),
                            "text": text,
                        }
                    )
        else:
            text = (body.get("text") if isinstance(body, dict) else str(body)) or ""
            text = text.strip()
            if text and text.lower() not in self._filters:
                out.append({"start": offset, "end": round(offset + length, 2), "text": text})
        return out

    def transcribe(
        self,
        chunks: list[tuple[Path, float]],
        total_duration: float,
        on_progress: Callable[[int, int], None] | None = None,
    ) -> list[dict]:
        n = len(chunks)
        results: list[list[dict] | None] = [None] * n
        done = 0

        def work(i: int) -> tuple[int, list[dict]]:
            path, offset = chunks[i]
            nxt = chunks[i + 1][1] if i + 1 < n else total_duration
            return i, self.transcribe_chunk(path, offset, max(0.0, nxt - offset))

        # Probe the first chunk alone so a response_format fallback happens only once.
        i, segs = work(0)
        results[i] = segs
        done = 1
        if on_progress:
            on_progress(done, n)
        with ThreadPoolExecutor(max_workers=max(1, self.cfg.concurrency)) as pool:
            for i, segs in pool.map(work, range(1, n)):
                results[i] = segs
                done += 1
                if on_progress:
                    on_progress(done, n)
        return [s for chunk in results for s in (chunk or [])]

    def close(self) -> None:
        self.client.close()
