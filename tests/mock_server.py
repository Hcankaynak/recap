"""Fake vLLM (Whisper + chat) and Confluence server for local testing without GPUs.

    python tests/mock_server.py            # listens on :9000
    RECAP__STT__BASE_URL=http://127.0.0.1:9000/v1 \
    RECAP__LLM__BASE_URL=http://127.0.0.1:9000/v1 \
    RECAP__CONFLUENCE__BASE_URL=http://127.0.0.1:9000/confluence ...
"""

from __future__ import annotations

import json
import sys

from fastapi import FastAPI, Form, Request, UploadFile

app = FastAPI()
PAGES: dict[str, dict] = {}
STT_MODEL = "whisper-large-v3"
LLM_MODEL = "deepseek-flash-4.1"


@app.get("/v1/models")
def models():
    return {"data": [{"id": STT_MODEL}, {"id": LLM_MODEL}]}


@app.post("/v1/audio/transcriptions")
async def transcribe(file: UploadFile, model: str = Form(...), response_format: str = Form("json")):
    await file.read()
    text = "Yeni ürünümüz Nova'yı 15 Mart'ta 499 TL fiyatla satışa sunuyoruz."
    if response_format == "verbose_json":
        return {"text": text, "segments": [{"start": 1.0, "end": 6.5, "text": text},
                                           {"start": 7.0, "end": 9.0, "text": "Altyazı M.K."}]}
    return {"text": text}


@app.post("/v1/chat/completions")
async def chat(req: Request):
    body = await req.json()
    prompt = body["messages"][-1]["content"]
    if "Return ONLY a JSON" in prompt or "Return ONLY JSON" in prompt:
        content = "<think>planning</think>```json\n" + json.dumps({
            "tldr": "Nova 15 Mart'ta 499 TL'ye çıkıyor.",
            "summary": "Şirket yeni ürünü Nova'yı duyurdu.",
            "announcements": [{"text": "Nova duyuruldu", "time": "00:01"}],
            "decisions": [], "dates": [{"what": "Satış başlangıcı", "when": "15 Mart", "time": "00:01"}],
            "prices": [{"item": "Nova", "price": "499 TL", "time": "00:01"}],
            "action_items": [{"task": "Satış ekibini eğit", "owner": "Satış", "due": "", "time": "00:31"}],
            "risks": [], "quotes": [{"text": "Nova her şeyi değiştirecek", "speaker": "", "time": "00:01"}],
        }, ensure_ascii=False) + "\n```"
    else:
        content = ("# Nova satışa çıkıyor\n\nNova 15 Mart'ta çıkıyor [00:01].\n\n## Fiyatlar\n\n"
                   "| Ürün | Fiyat |\n|---|---|\n| Nova | 499 TL [00:01] |\n\n> Nova her şeyi değiştirecek\n\n"
                   "<script>alert(1)</script>")
    return {"choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}]}


@app.get("/confluence/rest/api/space")
def spaces(req: Request):
    assert req.headers.get("authorization", "").startswith("Bearer"), "missing auth"
    return {"results": [{"key": "TEST"}], "size": 1}


@app.post("/confluence/rest/api/content")
async def create(req: Request):
    body = await req.json()
    cid = str(1000 + len(PAGES))
    PAGES[cid] = {**body, "version": {"number": 1}}
    print("CONFLUENCE CREATE", json.dumps(body, ensure_ascii=False)[:2000], file=sys.stderr)
    return {"id": cid, "_links": {"webui": f"/spaces/{body['space']['key']}/blog/{cid}"}}


@app.get("/confluence/rest/api/content/{cid}")
def get(cid: str):
    return {"id": cid, **PAGES[cid]}


@app.put("/confluence/rest/api/content/{cid}")
async def update(cid: str, req: Request):
    body = await req.json()
    PAGES[cid] = body
    return {"id": cid, "_links": {"webui": f"/spaces/{body['space']['key']}/blog/{cid}"}}


@app.post("/confluence/rest/api/content/{cid}/label")
async def label(cid: str, req: Request):
    print("CONFLUENCE LABELS", await req.json(), file=sys.stderr)
    return {"results": []}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=9000)
