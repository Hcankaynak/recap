"""The processing pipeline and its background worker."""

from __future__ import annotations

import json
import logging
import queue
import threading
import traceback
from pathlib import Path
from typing import Any

import yaml

from .audio import probe_duration, split_audio
from .config import Config
from .confluence import Confluence
from .db import JobStore
from .exporter import Exporter
from .formatting import split_title, to_confluence_storage, transcript_lines
from .llm import LLM
from .stt import Transcriber

log = logging.getLogger("recap.pipeline")

LANGUAGES = {"tr": "Turkish", "en": "English", "tr+en": "Turkish"}
LIST_KEYS = ["announcements", "decisions", "dates", "prices", "action_items", "risks", "quotes"]
STAGES = ["transcribe", "analyze", "write"]


class Prompts:
    def __init__(self, directory: str):
        self.dir = Path(directory)

    def text(self, name: str) -> str:
        return (self.dir / name).read_text(encoding="utf-8")

    def templates(self) -> dict[str, dict]:
        return yaml.safe_load(self.text("templates.yaml")) or {}

    @staticmethod
    def render(template: str, **values: Any) -> str:
        for k, v in values.items():
            template = template.replace("{{" + k + "}}", str(v))
        return template


def chunk_lines(lines: list[str], max_chars: int) -> list[str]:
    chunks, cur, size = [], [], 0
    for line in lines:
        if cur and size + len(line) + 1 > max_chars:
            chunks.append("\n".join(cur))
            cur, size = [], 0
        cur.append(line)
        size += len(line) + 1
    if cur:
        chunks.append("\n".join(cur))
    return chunks


def normalize_analysis(a: Any) -> dict:
    if not isinstance(a, dict):
        a = {}
    out = {"tldr": str(a.get("tldr") or ""), "summary": str(a.get("summary") or "")}
    for k in LIST_KEYS:
        v = a.get(k) or []
        out[k] = [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []
    return out


class Pipeline:
    def __init__(self, cfg: Config, store: JobStore):
        self.cfg = cfg
        self.store = store
        self.prompts = Prompts(cfg.prompts_dir)
        self.exporter = Exporter(cfg.export)
        self.data_dir = Path(cfg.storage.data_dir)
        self._queue: queue.Queue[tuple[str, str]] = queue.Queue()
        self._threads: list[threading.Thread] = []

    # ---- worker -------------------------------------------------------------
    def start(self) -> None:
        for job in self.store.unfinished():
            start = (job.get("params") or {}).get("_start_stage", "transcribe")
            log.info("Re-queueing unfinished job %s from %s", job["id"], start)
            self.enqueue(job["id"], start)
        for i in range(max(1, self.cfg.worker.concurrency)):
            t = threading.Thread(target=self._loop, name=f"recap-worker-{i}", daemon=True)
            t.start()
            self._threads.append(t)

    def enqueue(self, job_id: str, start_stage: str = "transcribe") -> None:
        job = self.store.get(job_id)
        if job:
            params = {**(job.get("params") or {}), "_start_stage": start_stage}
            self.store.update(job_id, status="queued", stage="queued", error="", message="Waiting", params=params)
        self._queue.put((job_id, start_stage))

    def _loop(self) -> None:
        while True:
            job_id, stage = self._queue.get()
            try:
                self.run(job_id, stage)
            except Exception as e:  # noqa: BLE001
                log.error("Job %s failed: %s\n%s", job_id, e, traceback.format_exc())
                self.store.update(job_id, status="failed", error=str(e), message="Failed")
            finally:
                self._queue.task_done()

    # ---- stages -------------------------------------------------------------
    def export(self, job_id: str) -> Path | None:
        job = self.store.get(job_id)
        return self.exporter.export(job) if job else None

    def job_dir(self, job_id: str) -> Path:
        return self.data_dir / "jobs" / job_id

    def _progress(self, job_id: str, stage: str, progress: float, message: str) -> None:
        self.store.update(job_id, status="running", stage=stage, progress=round(progress, 3), message=message)

    def run(self, job_id: str, start_stage: str) -> None:
        job = self.store.get(job_id)
        if not job:
            return
        stages = STAGES[STAGES.index(start_stage):]
        if "transcribe" in stages:
            self.transcribe(job_id)
        if "analyze" in stages:
            self.analyze(job_id)
        if "write" in stages:
            self.write(job_id)
        job = self.store.get(job_id)
        params = job["params"]
        self.store.update(job_id, status="draft", stage="draft", progress=1, message="Draft ready for review")
        self.export(job_id)
        if params.get("auto_publish"):
            try:
                self.publish(job_id)
            except Exception as e:  # noqa: BLE001 - keep the draft, surface the error
                log.error("Auto-publish of %s failed: %s", job_id, e)
                self.store.update(job_id, error=f"Auto-publish failed: {e}", message="Draft ready; publish failed")

    def transcribe(self, job_id: str) -> None:
        job = self.store.get(job_id)
        media = Path(job["media_path"])
        self._progress(job_id, "extract", 0.02, "Extracting audio")
        duration = probe_duration(media)
        chunks = split_audio(media, self.job_dir(job_id) / "chunks", self.cfg.stt.chunk_seconds)
        self.store.update(job_id, duration=duration)

        stt = Transcriber(self.cfg.stt)
        try:
            def cb(done: int, total: int) -> None:
                self._progress(job_id, "transcribe", 0.05 + 0.6 * done / total, f"Transcribing {done}/{total}")

            segments = stt.transcribe(chunks, duration, cb)
        finally:
            stt.close()
            for p, _ in chunks:
                p.unlink(missing_ok=True)
        if not segments:
            raise RuntimeError("Transcription returned no speech. Check the recording and stt.language.")
        self.store.update(job_id, segments=segments)
        self.export(job_id)  # keep the transcript on disk even if the LLM step fails later
        if not self.cfg.storage.keep_media:
            media.unlink(missing_ok=True)
            self.store.update(job_id, media_path="")

    def _context(self, params: dict) -> dict:
        templates = self.prompts.templates()
        tpl = templates.get(params.get("template") or "") or templates.get("general") or {}
        lang = params.get("language") or self.cfg.blog.default_language
        return {
            "title": params.get("title") or "Untitled event",
            "focus": tpl.get("focus", "").strip(),
            "language": LANGUAGES.get(lang, lang),
            "lang_code": lang,
        }

    def analyze(self, job_id: str) -> None:
        job = self.store.get(job_id)
        ctx = self._context(job["params"])
        lines = transcript_lines(job["segments"])
        parts = chunk_lines(lines, self.cfg.llm.chunk_chars)
        llm = LLM(self.cfg.llm)
        system = "You are a precise analyst. You output only valid JSON."
        try:
            partials = []
            for i, part in enumerate(parts, 1):
                self._progress(job_id, "analyze", 0.65 + 0.2 * (i - 1) / len(parts), f"Analyzing part {i}/{len(parts)}")
                prompt = Prompts.render(
                    self.prompts.text("extract.md"),
                    part=i, parts=len(parts), transcript=part,
                    title=ctx["title"], focus=ctx["focus"], language=ctx["language"],
                )
                partials.append(normalize_analysis(llm.chat_json(system, prompt)))
            self._progress(job_id, "analyze", 0.86, "Merging critical points")
            prompt = Prompts.render(
                self.prompts.text("merge.md"),
                analyses=json.dumps(partials, ensure_ascii=False, indent=1),
                title=ctx["title"], focus=ctx["focus"], language=ctx["language"],
            )
            analysis = normalize_analysis(llm.chat_json(system, prompt))
        finally:
            llm.close()
        self.store.update(job_id, analysis=analysis)

    def write(self, job_id: str) -> None:
        job = self.store.get(job_id)
        ctx = self._context(job["params"])
        self._progress(job_id, "write", 0.9, "Writing blog post")
        language = ctx["language"]
        if ctx["lang_code"] == "tr+en":
            language = (
                "Turkish. After the Turkish post, add a horizontal rule (---) and a complete "
                "English version of the same post starting with the heading '## English version'"
            )
        prompt = Prompts.render(
            self.prompts.text("blog.md"),
            analysis=json.dumps(job["analysis"], ensure_ascii=False, indent=1),
            title=ctx["title"], focus=ctx["focus"], language=language, tone=self.cfg.blog.tone,
        )
        llm = LLM(self.cfg.llm)
        try:
            text = llm.chat(
                "You are an excellent internal communications writer. Output Markdown only.",
                prompt,
                max_tokens=max(self.cfg.llm.max_tokens, 4096),
            )
        finally:
            llm.close()
        title, body = split_title(text)
        user_title = (job["params"].get("blog_title") or "").strip()
        self.store.update(job_id, blog_title=user_title or title or ctx["title"], blog_markdown=body)

    def publish(self, job_id: str, space: str = "", labels: list[str] | None = None) -> dict:
        job = self.store.get(job_id)
        params = job["params"]
        space = space or params.get("space") or self.cfg.confluence.default_space
        if not space:
            raise RuntimeError("No Confluence space key given and confluence.default_space is empty")
        if labels is None:
            labels = params.get("labels") or self.cfg.confluence.default_labels
        storage = to_confluence_storage(job["blog_markdown"], params.get("recording_url", ""))
        client = Confluence(self.cfg.confluence)
        try:
            cid, url = client.publish_blog(
                job["blog_title"], storage, space, labels, existing_id=job.get("confluence_id") or ""
            )
        finally:
            client.close()
        self.store.update(
            job_id, status="published", stage="published", confluence_id=cid, confluence_url=url,
            message="Published to Confluence", error="",
        )
        self.export(job_id)  # summary.md now includes the Confluence link
        return {"id": cid, "url": url}
