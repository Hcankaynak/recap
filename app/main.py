"""HTTP API and web UI."""

from __future__ import annotations

import base64
import logging
import re
import secrets
import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__
from .config import find_certs, get_config, httpx_verify
from .confluence import Confluence
from .db import JobStore
from .formatting import link_timestamps, markdown_to_html, to_srt, to_txt
from .pipeline import STAGES, Pipeline

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("recap")

cfg = get_config()
DATA = Path(cfg.storage.data_dir)
store = JobStore(DATA / "recap.db")
pipeline = Pipeline(cfg, store)
STATIC = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    (DATA / "jobs").mkdir(parents=True, exist_ok=True)
    if cfg.export.enabled:
        try:
            exp = Path(cfg.export.dir)
            exp.mkdir(parents=True, exist_ok=True)
            probe = exp / ".write-test"
            probe.write_text("ok")
            probe.unlink()
            log.info("Exporting results to %s", exp)
        except OSError as e:
            log.warning(
                "Export folder %s is not writable (%s). Recaps will run, but files will not be "
                "exported. Fix: mkdir -p exports && set RECAP_UID=$(id -u) in .env (or chown the folder).",
                cfg.export.dir, e,
            )
    certs = find_certs(cfg.tls.ca_dir)
    if certs:
        httpx_verify(True)  # builds the SSL context once and logs which certificates are trusted
    else:
        log.info("No extra certificates in %s; using system CAs only", cfg.tls.ca_dir)
    pipeline.start()
    log.info("Recap %s up. STT=%s (%s)  LLM=%s (%s)", __version__, cfg.stt.base_url, cfg.stt.model,
             cfg.llm.base_url, cfg.llm.model)
    yield


app = FastAPI(title="Recap", version=__version__, lifespan=lifespan)


@app.middleware("http")
async def basic_auth(request: Request, call_next):
    if cfg.server.username and request.url.path != "/healthz":
        header = request.headers.get("authorization", "")
        ok = False
        if header.lower().startswith("basic "):
            try:
                user, _, pw = base64.b64decode(header[6:]).decode().partition(":")
                ok = secrets.compare_digest(user, cfg.server.username) and secrets.compare_digest(
                    pw, cfg.server.password
                )
            except Exception:  # noqa: BLE001
                ok = False
        if not ok:
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Recap"'})
    return await call_next(request)


def _job_or_404(job_id: str) -> dict[str, Any]:
    job = store.get(job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    return job


# ---- UI & meta ---------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True}


@app.get("/api/settings")
def settings() -> dict:
    templates = pipeline.prompts.templates()
    return {
        "version": __version__,
        "templates": [{"id": k, "label": v.get("label", k)} for k, v in templates.items()],
        "default_template": cfg.blog.default_template,
        "languages": [
            {"id": "tr", "label": "Türkçe"},
            {"id": "en", "label": "English"},
            {"id": "tr+en", "label": "Türkçe + English"},
        ],
        "default_language": cfg.blog.default_language,
        "confluence_enabled": cfg.confluence.enabled and bool(cfg.confluence.base_url),
        "default_space": cfg.confluence.default_space,
        "default_labels": cfg.confluence.default_labels,
        "auto_publish": cfg.confluence.auto_publish,
        "stt_model": cfg.stt.model,
        "llm_model": cfg.llm.model,
        "max_upload_mb": cfg.server.max_upload_mb,
        "export_enabled": cfg.export.enabled,
        "export_dir": cfg.export.dir,
    }


def _check_models(base_url: str, api_key: str, model: str, verify: Any) -> dict:
    try:
        r = httpx.get(
            base_url.rstrip("/") + "/models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=5,
            verify=httpx_verify(verify),
        )
        r.raise_for_status()
        served = [m["id"] for m in r.json().get("data", [])]
        if model in served:
            return {"ok": True, "detail": f"serving {model}"}
        return {"ok": False, "detail": f"'{model}' not served; server has: {', '.join(served) or 'none'}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "detail": f"unreachable: {e}"}


@app.get("/api/health")
async def health() -> dict:
    stt = await run_in_threadpool(_check_models, cfg.stt.base_url, cfg.stt.api_key, cfg.stt.model, cfg.stt.verify_ssl)
    llm = await run_in_threadpool(_check_models, cfg.llm.base_url, cfg.llm.api_key, cfg.llm.model, cfg.llm.verify_ssl)
    conf: dict[str, Any] = {"ok": False, "detail": "not configured"}
    if cfg.confluence.enabled and cfg.confluence.base_url:
        def check() -> dict:
            try:
                c = Confluence(cfg.confluence)
                try:
                    return {"ok": True, "detail": c.check()}
                finally:
                    c.close()
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "detail": str(e)[:300]}
        conf = await run_in_threadpool(check)
    return {"stt": stt, "llm": llm, "confluence": conf}


# ---- jobs --------------------------------------------------------------------
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


@app.post("/api/jobs")
async def create_job(
    file: UploadFile = File(...),
    title: str = Form(""),
    template: str = Form(""),
    language: str = Form(""),
    space: str = Form(""),
    labels: str = Form(""),
    recording_url: str = Form(""),
    auto_publish: bool = Form(False),
) -> dict:
    filename = file.filename or "recording"
    params = {
        "title": title.strip() or Path(filename).stem,
        "template": template or cfg.blog.default_template,
        "language": language or cfg.blog.default_language,
        "space": space.strip() or cfg.confluence.default_space,
        "labels": [l.strip() for l in labels.split(",") if l.strip()] or cfg.confluence.default_labels,
        "recording_url": recording_url.strip(),
        "auto_publish": auto_publish or cfg.confluence.auto_publish,
    }
    job = store.create(filename=filename, params=params, stage="uploading", message="Uploading")
    jdir = pipeline.job_dir(job["id"])
    jdir.mkdir(parents=True, exist_ok=True)
    dest = jdir / ("source_" + (_SAFE.sub("_", filename)[-120:] or "media"))
    limit = cfg.server.max_upload_mb * 1024 * 1024
    written = 0
    with dest.open("wb") as out:
        while chunk := await file.read(1024 * 1024):
            written += len(chunk)
            if written > limit:
                out.close()
                shutil.rmtree(jdir, ignore_errors=True)
                store.delete(job["id"])
                raise HTTPException(413, f"File exceeds {cfg.server.max_upload_mb} MB")
            out.write(chunk)
    store.update(job["id"], media_path=str(dest))
    pipeline.enqueue(job["id"], "transcribe")
    return store.get(job["id"])  # type: ignore[return-value]


@app.get("/api/jobs")
def list_jobs() -> list[dict]:
    return store.list()


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    job = _job_or_404(job_id)
    job["has_media"] = bool(job.get("media_path")) and Path(job["media_path"]).exists()
    folder = pipeline.exporter.folder(job) if cfg.export.enabled else None
    job["export_dir"] = str(folder) if folder and folder.is_dir() else ""
    job.pop("media_path", None)
    return job


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str) -> dict:
    job = _job_or_404(job_id)
    if job["status"] == "running":
        raise HTTPException(409, "Job is running; wait for it to finish")
    shutil.rmtree(pipeline.job_dir(job_id), ignore_errors=True)
    store.delete(job_id)
    return {"ok": True}


class BlogUpdate(BaseModel):
    title: str
    markdown: str


@app.put("/api/jobs/{job_id}/blog")
def update_blog(job_id: str, body: BlogUpdate) -> dict:
    _job_or_404(job_id)
    store.update(job_id, blog_title=body.title.strip(), blog_markdown=body.markdown)
    pipeline.export(job_id)  # keep exported blog.md in sync with edits
    return {"ok": True}


class Regenerate(BaseModel):
    stage: str = "analyze"  # "transcribe" | "analyze" | "write"
    template: str | None = None
    language: str | None = None
    title: str | None = None


@app.post("/api/jobs/{job_id}/regenerate")
def regenerate(job_id: str, body: Regenerate) -> dict:
    job = _job_or_404(job_id)
    if body.stage not in STAGES:
        raise HTTPException(400, f"stage must be one of {STAGES}")
    if job["status"] in ("queued", "running"):
        raise HTTPException(409, "Job is already in progress")
    if body.stage == "transcribe" and not (job.get("media_path") and Path(job["media_path"]).exists()):
        raise HTTPException(400, "Original recording was not kept (storage.keep_media=false)")
    if body.stage != "transcribe" and not job.get("segments"):
        raise HTTPException(400, "No transcript yet; regenerate from 'transcribe'")
    if body.stage == "write" and not job.get("analysis"):
        raise HTTPException(400, "No analysis yet; regenerate from 'analyze'")
    params = dict(job["params"])
    for k in ("template", "language", "title"):
        v = getattr(body, k)
        if v:
            params[k] = v
    params["auto_publish"] = False
    store.update(job_id, params=params)
    pipeline.enqueue(job_id, body.stage)
    return {"ok": True}


class Preview(BaseModel):
    markdown: str


@app.post("/api/jobs/{job_id}/preview", response_class=HTMLResponse)
def preview(job_id: str, body: Preview) -> str:
    job = _job_or_404(job_id)
    return markdown_to_html(link_timestamps(body.markdown, job["params"].get("recording_url", "")))


class Publish(BaseModel):
    space: str = ""
    labels: list[str] | None = None


@app.post("/api/jobs/{job_id}/publish")
async def publish(job_id: str, body: Publish) -> dict:
    job = _job_or_404(job_id)
    if not job.get("blog_markdown"):
        raise HTTPException(400, "No blog post to publish yet")
    if not (cfg.confluence.enabled and cfg.confluence.base_url):
        raise HTTPException(400, "Confluence is not configured")
    try:
        return await run_in_threadpool(pipeline.publish, job_id, body.space, body.labels)
    except Exception as e:  # noqa: BLE001
        store.update(job_id, error=f"Publish failed: {e}")
        raise HTTPException(502, str(e)) from e


# ---- downloads -----------------------------------------------------------------
def _download(content: str, name: str, media_type: str) -> PlainTextResponse:
    return PlainTextResponse(
        content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{name}"'}
    )


@app.get("/api/jobs/{job_id}/transcript.txt")
def transcript_txt(job_id: str) -> PlainTextResponse:
    job = _job_or_404(job_id)
    return _download(to_txt(job.get("segments") or []), f"{job_id}-transcript.txt", "text/plain; charset=utf-8")


@app.get("/api/jobs/{job_id}/transcript.srt")
def transcript_srt(job_id: str) -> PlainTextResponse:
    job = _job_or_404(job_id)
    return _download(to_srt(job.get("segments") or []), f"{job_id}.srt", "application/x-subrip; charset=utf-8")


@app.get("/api/jobs/{job_id}/blog.md")
def blog_md(job_id: str) -> PlainTextResponse:
    job = _job_or_404(job_id)
    text = f"# {job['blog_title']}\n\n{job['blog_markdown']}"
    return _download(text, f"{job_id}-blog.md", "text/markdown; charset=utf-8")


@app.get("/api/jobs/{job_id}/analysis.json")
def analysis_json(job_id: str) -> JSONResponse:
    job = _job_or_404(job_id)
    return JSONResponse(
        job.get("analysis") or {},
        headers={"Content-Disposition": f'attachment; filename="{job_id}-analysis.json"'},
    )


@app.get("/api/jobs/{job_id}/media")
def media(job_id: str) -> FileResponse:
    job = _job_or_404(job_id)
    path = job.get("media_path")
    if not path or not Path(path).exists():
        raise HTTPException(404, "Recording not stored")
    return FileResponse(path)


def run() -> None:
    import uvicorn

    uvicorn.run("app.main:app", host=cfg.server.host, port=cfg.server.port, proxy_headers=True)


if __name__ == "__main__":
    run()
