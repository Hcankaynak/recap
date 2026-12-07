"""Configuration.

Loaded from a YAML file (``RECAP_CONFIG``, default ``config/config.yaml``), then
overridden by environment variables of the form ``RECAP__SECTION__KEY=value``.
Example: ``RECAP__LLM__MODEL=deepseek-flash-4.1`` or
``RECAP__CONFLUENCE__TOKEN=...``. Values are parsed as YAML, so
``RECAP__STT__CONCURRENCY=4`` becomes an int and ``RECAP__CONFLUENCE__DEFAULT_LABELS=[a, b]`` a list.
"""

from __future__ import annotations

import logging
import os
import ssl
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent.parent


class ServerConfig(BaseModel):
    host: str = "0.0.0.0"
    port: int = 8080
    # Optional HTTP basic auth for the web UI / API. Leave empty to disable.
    username: str = ""
    password: str = ""
    max_upload_mb: int = 4096


class StorageConfig(BaseModel):
    data_dir: str = "/data"
    # Keep the uploaded recording so the UI can play it back at timestamps.
    keep_media: bool = True


class SttConfig(BaseModel):
    """Speech-to-text: any OpenAI-compatible /v1/audio/transcriptions endpoint (vLLM Whisper)."""

    base_url: str = "http://localhost:8001/v1"
    api_key: str = "EMPTY"
    model: str = "whisper-large-v3"
    language: str = "auto"  # "auto", "tr", "en", ...
    chunk_seconds: int = 30  # Whisper's native window is 30s
    response_format: str = "verbose_json"  # falls back to "json" if unsupported
    temperature: float = 0.0
    prompt: str = ""  # domain vocabulary hint (product names, people)
    timeout: float = 600
    concurrency: int = 2
    retries: int = 3
    verify_ssl: bool | str = True  # True / False / path to a CA bundle
    # Whisper hallucinates these on silence; segments that equal one of them are dropped.
    hallucination_filters: list[str] = Field(
        default_factory=lambda: [
            "Altyazı M.K.",
            "Altyazı M.K",
            "İzlediğiniz için teşekkürler.",
            "Abone olmayı unutmayın.",
            "Thank you for watching.",
            "Thanks for watching!",
        ]
    )


class LlmConfig(BaseModel):
    """LLM: any OpenAI-compatible /v1/chat/completions endpoint (vLLM)."""

    base_url: str = "http://localhost:8000/v1"
    api_key: str = "EMPTY"
    model: str = "deepseek-flash-4.1"
    temperature: float = 0.3
    max_tokens: int = 4096
    # Transcript is split into pieces of about this many characters for analysis.
    chunk_chars: int = 12000
    # Ask the server for JSON output (response_format=json_object); retried without on 400.
    json_mode: bool = True
    timeout: float = 900
    retries: int = 3
    verify_ssl: bool | str = True
    # Extra fields merged into every chat request, e.g.
    # {"chat_template_kwargs": {"thinking": false}} or {"top_p": 0.9}
    extra_body: dict[str, Any] = Field(default_factory=dict)


class BlogConfig(BaseModel):
    default_language: str = "tr"  # "tr", "en" or "tr+en"
    default_template: str = "product_launch"
    tone: str = (
        "Clear, friendly and professional internal-company tone. Short paragraphs, "
        "concrete facts first, no marketing fluff."
    )


class ConfluenceConfig(BaseModel):
    enabled: bool = True
    # Data Center/Server: https://confluence.example.local
    # Cloud:              https://yourcompany.atlassian.net/wiki
    base_url: str = ""
    # "bearer" = Personal Access Token (Data Center/Server 7.9+)
    # "basic"  = username + password/API token (Cloud uses email + API token)
    auth: str = "bearer"
    username: str = ""
    token: str = ""
    default_space: str = ""
    default_labels: list[str] = Field(default_factory=lambda: ["recap"])
    verify_ssl: bool | str = True
    timeout: float = 60
    # If true, new jobs publish without waiting for a human review.
    auto_publish: bool = False


class ExportConfig(BaseModel):
    """Automatically write each recap's results to a folder as plain files."""

    enabled: bool = True
    # One sub-folder per recap: <dir>/<YYYY-MM-DD>_<title>_<id>/
    dir: str = "/data/exports"
    files: list[str] = Field(
        default_factory=lambda: ["summary.md", "blog.md", "analysis.json", "transcript.txt", "transcript.srt"]
    )


class TlsConfig(BaseModel):
    """Extra certificates to trust for every outgoing HTTPS request (STT, LLM, Confluence)."""

    # Every certificate file in this folder (.pem .crt .cer .der, PEM bundles included) is trusted:
    # internal root/intermediate CAs or self-signed server certificates.
    # A missing or empty folder is fine: then only the system CAs are used.
    ca_dir: str = "/certs"
    # Also trust the image's built-in public CA list. Set false to trust ONLY ca_dir.
    use_system_ca: bool = True
    # Strict RFC 5280 checks (Python 3.13+ default) reject many internal CAs that lack a
    # keyUsage extension. Off by default; chain and hostname are verified either way.
    strict: bool = False


class WorkerConfig(BaseModel):
    # Jobs processed in parallel. Keep low: the GPU is the bottleneck.
    concurrency: int = 1


class Config(BaseModel):
    server: ServerConfig = Field(default_factory=ServerConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    stt: SttConfig = Field(default_factory=SttConfig)
    llm: LlmConfig = Field(default_factory=LlmConfig)
    blog: BlogConfig = Field(default_factory=BlogConfig)
    confluence: ConfluenceConfig = Field(default_factory=ConfluenceConfig)
    export: ExportConfig = Field(default_factory=ExportConfig)
    tls: TlsConfig = Field(default_factory=TlsConfig)
    worker: WorkerConfig = Field(default_factory=WorkerConfig)
    prompts_dir: str = str(ROOT / "prompts")


def _apply_env_overrides(data: dict[str, Any]) -> dict[str, Any]:
    prefix = "RECAP__"
    for key, raw in os.environ.items():
        if not key.startswith(prefix):
            continue
        path = [p.lower() for p in key[len(prefix):].split("__") if p]
        if not path:
            continue
        try:
            value = yaml.safe_load(raw) if raw != "" else ""
        except yaml.YAMLError:
            value = raw
        # Secrets / model names must stay strings even if they look like numbers.
        if path[-1] in {"token", "password", "api_key", "username", "model", "base_url"} and value is not None:
            value = raw
        node = data
        for part in path[:-1]:
            node = node.setdefault(part, {})
        node[path[-1]] = value
    return data


def load_config(path: str | None = None) -> Config:
    path = path or os.environ.get("RECAP_CONFIG")
    candidates = [Path(path)] if path else [ROOT / "config" / "config.yaml"]
    data: dict[str, Any] = {}
    for p in candidates:
        if p.is_file():
            data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            break
    else:
        if path:
            raise FileNotFoundError(f"Config file not found: {path}")
    return Config.model_validate(_apply_env_overrides(data))


@lru_cache(maxsize=1)
def get_config() -> Config:
    return load_config()


CERT_SUFFIXES = {".pem", ".crt", ".cer", ".der", ".ca-bundle"}
log = logging.getLogger("recap.tls")


def find_certs(ca_dir: str) -> list[Path]:
    d = Path(ca_dir) if ca_dir else None
    if not d or not d.is_dir():
        return []
    return sorted(p for p in d.rglob("*") if p.is_file() and p.suffix.lower() in CERT_SUFFIXES)


def _load_cert(ctx: ssl.SSLContext, path: Path) -> None:
    data = path.read_bytes()
    if b"-----BEGIN" in data:
        ctx.load_verify_locations(cadata=data.decode("ascii", "ignore"))  # one cert or a bundle
    else:
        ctx.load_verify_locations(cadata=data)  # DER (binary)


@lru_cache(maxsize=16)
def build_ssl_context(ca_dir: str, use_system_ca: bool, extra_cafile: str = "", strict: bool = False) -> ssl.SSLContext:
    ctx = ssl.create_default_context() if use_system_ca else ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    if not use_system_ca:
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED
    if not strict and hasattr(ssl, "VERIFY_X509_STRICT"):
        ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
    loaded = []
    for path in find_certs(ca_dir) + ([Path(extra_cafile)] if extra_cafile else []):
        try:
            _load_cert(ctx, path)
            loaded.append(path.name)
        except (ssl.SSLError, OSError, ValueError) as e:
            log.warning("Skipping certificate %s: %s", path, e)
    if loaded:
        log.info("Trusting %d extra certificate file(s) from %s: %s", len(loaded), ca_dir, ", ".join(loaded))
    return ctx


def httpx_verify(value: bool | str) -> bool | ssl.SSLContext:
    """Turn a per-service verify_ssl setting into something httpx accepts.

    true      -> system CAs + every certificate in tls.ca_dir
    false     -> no verification (avoid; use tls.ca_dir instead)
    "<path>"  -> as true, plus that one CA file
    """
    if isinstance(value, str) and value.lower() in {"true", "false"}:
        value = value.lower() == "true"
    if value is False:
        return False
    tls = get_config().tls
    return build_ssl_context(tls.ca_dir, tls.use_system_ca, value if isinstance(value, str) else "", tls.strict)
