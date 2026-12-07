"""Write each recap's results to a folder as plain files (summary, blog, analysis, transcript)."""

from __future__ import annotations

import json
import logging
import os
import re
import time
import unicodedata
from pathlib import Path
from typing import Any

from .config import ExportConfig
from .formatting import to_srt, to_txt

log = logging.getLogger("recap.export")

_TR = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


def slugify(text: str, max_len: int = 60) -> str:
    text = unicodedata.normalize("NFKD", text.translate(_TR)).encode("ascii", "ignore").decode()
    text = re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()
    return text[:max_len].rstrip("-") or "recap"


def _t(item: dict) -> str:
    return f" [{item['time']}]" if item.get("time") else ""


def summary_markdown(job: dict[str, Any]) -> str:
    """A human-readable summary + critical points file (the 'özet')."""
    a = job.get("analysis") or {}
    p = job.get("params") or {}
    title = job.get("blog_title") or p.get("title") or job.get("filename", "")
    out = [f"# {title}", ""]
    meta = [
        f"- Kayıt / Recording: {job.get('filename', '')}",
        f"- Tarih / Date: {time.strftime('%Y-%m-%d %H:%M', time.localtime(job['created_at']))}",
    ]
    if p.get("recording_url"):
        meta.append(f"- Video: {p['recording_url']}")
    if job.get("confluence_url"):
        meta.append(f"- Confluence: {job['confluence_url']}")
    out += meta + [""]
    if a.get("tldr"):
        out += ["## TL;DR", "", a["tldr"], ""]
    if a.get("summary"):
        out += ["## Özet / Summary", "", a["summary"], ""]

    def section(heading: str, items: list[dict], fmt) -> None:
        if items:
            out.extend([f"## {heading}", ""] + [f"- {fmt(i)}{_t(i)}" for i in items] + [""])

    section("Duyurular / Announcements", a.get("announcements", []), lambda i: i.get("text", ""))
    section("Kararlar / Decisions", a.get("decisions", []), lambda i: i.get("text", ""))
    section("Tarihler / Dates", a.get("dates", []), lambda i: f"**{i.get('when', '')}** – {i.get('what', '')}")
    section("Fiyatlar / Prices", a.get("prices", []), lambda i: f"{i.get('item', '')}: **{i.get('price', '')}**")
    section(
        "Aksiyon maddeleri / Action items",
        a.get("action_items", []),
        lambda i: i.get("task", "")
        + (f" ({i['owner']})" if i.get("owner") else "")
        + (f" – {i['due']}" if i.get("due") else ""),
    )
    section("Riskler ve açık sorular / Risks", a.get("risks", []), lambda i: i.get("text", ""))
    section(
        "Alıntılar / Quotes",
        a.get("quotes", []),
        lambda i: f"“{i.get('text', '')}”" + (f" — {i['speaker']}" if i.get("speaker") else ""),
    )
    return "\n".join(out).rstrip() + "\n"


class Exporter:
    def __init__(self, cfg: ExportConfig):
        self.cfg = cfg
        self.root = Path(cfg.dir)

    def folder(self, job: dict[str, Any]) -> Path:
        # Reuse an existing folder for this job even if the title changed since.
        if self.root.is_dir():
            for d in self.root.glob(f"*_{job['id']}"):
                if d.is_dir():
                    return d
        date = time.strftime("%Y-%m-%d", time.localtime(job["created_at"]))
        title = (job.get("params") or {}).get("title") or job.get("filename", "")
        return self.root / f"{date}_{slugify(title)}_{job['id']}"

    @staticmethod
    def _write(path: Path, content: str) -> None:
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, path)  # atomic: readers never see half-written files

    def export(self, job: dict[str, Any]) -> Path | None:
        """Write all available outputs. Never raises: a failed export must not fail the job."""
        if not self.cfg.enabled:
            return None
        try:
            d = self.folder(job)
            d.mkdir(parents=True, exist_ok=True)
            files = set(self.cfg.files)
            if "summary.md" in files and job.get("analysis"):
                self._write(d / "summary.md", summary_markdown(job))
            if "blog.md" in files and job.get("blog_markdown"):
                self._write(d / "blog.md", f"# {job.get('blog_title', '')}\n\n{job['blog_markdown']}")
            if "analysis.json" in files and job.get("analysis"):
                self._write(d / "analysis.json", json.dumps(job["analysis"], ensure_ascii=False, indent=2))
            if job.get("segments"):
                if "transcript.txt" in files:
                    self._write(d / "transcript.txt", to_txt(job["segments"]))
                if "transcript.srt" in files:
                    self._write(d / "transcript.srt", to_srt(job["segments"]))
            log.info("Exported job %s to %s", job["id"], d)
            return d
        except Exception as e:  # noqa: BLE001
            log.error("Export of job %s failed: %s", job.get("id"), e)
            return None
