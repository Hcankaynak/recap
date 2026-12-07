"""Timestamps, transcript exports and Markdown -> Confluence storage format."""

from __future__ import annotations

import re

import markdown as md

_TS = re.compile(r"\[(\d{1,2}:\d{2}(?::\d{2})?)\](?!\()")
_H1 = re.compile(r"^\s*#\s+(.+?)\s*#*\s*$")


def fmt_ts(seconds: float) -> str:
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m:02d}:{sec:02d}"


def parse_ts(ts: str) -> int:
    total = 0
    for part in ts.split(":"):
        total = total * 60 + int(part)
    return total


def transcript_lines(segments: list[dict]) -> list[str]:
    return [f"[{fmt_ts(s['start'])}] {s['text']}" for s in segments]


def to_txt(segments: list[dict]) -> str:
    return "\n".join(transcript_lines(segments)) + "\n"


def _srt_ts(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def to_srt(segments: list[dict]) -> str:
    blocks = []
    for i, s in enumerate(segments, 1):
        blocks.append(f"{i}\n{_srt_ts(s['start'])} --> {_srt_ts(s['end'])}\n{s['text']}\n")
    return "\n".join(blocks)


def split_title(markdown_text: str) -> tuple[str, str]:
    """Pull the first H1 out as the title; return (title, body)."""
    lines = markdown_text.strip().splitlines()
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        m = _H1.match(line)
        if m:
            return m.group(1).strip(), "\n".join(lines[i + 1 :]).strip() + "\n"
        break
    return "", markdown_text.strip() + "\n"


def timestamp_url(recording_url: str, seconds: int) -> str:
    if "{t}" in recording_url:
        return recording_url.replace("{t}", str(seconds))
    return f"{recording_url}#t={seconds}"


def link_timestamps(markdown_text: str, recording_url: str) -> str:
    if not recording_url:
        return markdown_text
    return _TS.sub(
        lambda m: f"[[{m.group(1)}]]({timestamp_url(recording_url, parse_ts(m.group(1)))})",
        markdown_text,
    )


def markdown_to_html(markdown_text: str) -> str:
    # Neutralise raw HTML from the model: it could break Confluence's strict XHTML
    # (and would be an XSS vector in the preview). Markdown syntax never needs "<".
    safe = markdown_text.replace("<", "&lt;")
    return md.markdown(
        safe,
        extensions=["tables", "fenced_code", "sane_lists"],
        output_format="xhtml",
    )


def to_confluence_storage(markdown_text: str, recording_url: str = "") -> str:
    """Confluence storage format is XHTML, which python-markdown emits directly."""
    return markdown_to_html(link_timestamps(markdown_text, recording_url))
