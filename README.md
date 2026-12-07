# Recap — Lansman → Confluence Blog

## Quick start

Recap is a web app. You upload a recording; it transcribes it with Whisper, pulls out the critical points with an LLM, writes a blog draft, and publishes it to Confluence after a person reviews it. Recap does not run the models itself. It only sends requests to the Whisper and LLM servers you already serve with **vLLM**, through vLLM's OpenAI-compatible API. Nothing calls the internet at runtime, so it runs on an air-gapped network.

```bash
cp .env.example .env      # vLLM URLs + served model names, Confluence token
mkdir -p exports certs    # copy your internal CA / server certificates into ./certs
docker compose up -d
```

Open `http://<host>:8080`. The dots at the top right show whether STT, the LLM and Confluence are reachable, and whether the configured model names are actually served.

### Files written automatically
When a recap finishes, Recap writes its results to a folder. With docker compose this folder is `./exports` on the host, or whatever `EXPORT_DIR` points to, such as a network share:

```
exports/2026-12-07_nova-lansmani_6c487a7b34b1/
  summary.md        TL;DR, summary and critical points (dates, prices, decisions, action items, risks, quotes)
  blog.md           the blog post (updated whenever you save edits in the UI)
  analysis.json     the same critical points as JSON, for other tools
  transcript.txt    [mm:ss] timestamped transcript
  transcript.srt    subtitles
```

The transcript is written as soon as transcription finishes, so it is kept even if the LLM step fails. Files are updated after edits and after publishing, when `summary.md` also gets the Confluence link. Deleting a recap in the UI leaves its export folder in place. To own the files as your host user, add `RECAP_UID=$(id -u)` to `.env` and create the folder first: `mkdir -p exports`. Choose which files to write with `export.files`, or turn exporting off with `RECAP__EXPORT__ENABLED=false`.

### Trusting certificates (internal CA / self-signed)
Put the certificates into `./certs`, or into the folder `CA_DIR` in `.env` points to. Recap trusts every file in it for all HTTPS requests to the Whisper vLLM, the LLM vLLM and Confluence:

- Accepted formats: `.pem`, `.crt`, `.cer` (PEM or DER), `.der`, `.ca-bundle`. Bundles with several certificates are fine, and subfolders are read too.
- Add the root CA, plus the intermediate CA if your servers don't send it. A self-signed server certificate also works on its own.
- Restart the app after adding a certificate (`docker compose restart`). At startup the log lists which files it trusts, and it warns about any file it could not read.
- The system CA list stays in use as well. Set `tls.use_system_ca: false` to trust only your folder.
- `verify_ssl: false` on a service turns off verification for that service. Use it only for debugging.

If a certificate is wrong, the STT / LLM / Confluence dots in the UI turn red, and hovering shows the TLS error.

### Changing models
Models are configured in `config/config.yaml` or `.env`. You never need to rebuild the image:

| Setting | Env override | Notes |
|---|---|---|
| `stt.base_url`, `stt.model` | `RECAP__STT__BASE_URL`, `RECAP__STT__MODEL` | `model` must equal vLLM's `--served-model-name` |
| `llm.base_url`, `llm.model` | `RECAP__LLM__BASE_URL`, `RECAP__LLM__MODEL` | same |
| `llm.extra_body` | — | sent with every chat request, e.g. `chat_template_kwargs: {thinking: false}` |
| `llm.chunk_chars` | `RECAP__LLM__CHUNK_CHARS` | lower this for models with a small context window |
| `stt.language` | `RECAP__STT__LANGUAGE` | `auto`, `tr`, `en`… |

Any config key can be overridden as `RECAP__SECTION__KEY`. Prompts live in `prompts/`, which is mounted into the container, so you can edit them and the change applies to the next job. Event types are in `prompts/templates.yaml`.

### Moving it to the air-gapped network
1. On a connected machine, run `./scripts/make-bundle.sh`. It builds the image for **linux/amd64** (even on an ARM Mac) and writes `dist/recap-bundle-<version>-amd64.tar.gz`. The bundle holds the image, a deploy compose file with no build step, `.env.example`, `config/`, `prompts/`, `certs/` and the setup guide `KURULUM.md`. For ARM servers, run it as `PLATFORM=linux/arm64 ./scripts/make-bundle.sh`.
2. On the target server: `tar xzf recap-bundle-*.tar.gz && cd recap-bundle-*`, then follow `KURULUM.md`, which comes down to `docker load -i recap-image.tar`, filling in `.env`, and `docker compose up -d`.

To build inside the closed network instead, set `PIP_INDEX_URL`, `PIP_TRUSTED_HOST` and `APT_MIRROR` to your internal mirrors, and pass `--build-arg PYTHON_IMAGE=<internal registry>/python:3.12-slim-bookworm`.

### Notes
- **Confluence:** On Data Center, use a Personal Access Token (`auth: bearer`). On Cloud, use `auth: basic` with your email and an API token, and set `base_url` to end in `/wiki`. For an internal CA, see *Trusting certificates* above.
- **Timestamp links:** If you give a recording URL, `[12:34]` in the post links to `URL#t=754`. Use `{t}` in the URL for other players, for example `https://stream.local/v/42?start={t}`.
- **Review flow:** The draft is editable in the UI. Publish creates the blog post; publishing again updates the same post.
- **vLLM Whisper** needs vLLM's audio extras on the vLLM side. If transcription fails because `librosa` is missing, install `vllm[audio]` there.
- Whisper has no speaker labels, so the transcript has none.
- **Local test without GPUs:** run `python tests/mock_server.py` and point the `RECAP__*__BASE_URL` settings at `http://127.0.0.1:9000/...`.

> **Name:** Recap (chosen 2026-12-07). To check: domain availability and the name's availability on the Atlassian Marketplace, since "Recap" is a common word.

> Idea (your words): **"listen lansman record and create summary and critical parts write a blog about it on confluence"**
> Captured: 2026-12-07

## Concept
Give the app a recording of a lansman (a product launch or presentation event). It transcribes the recording, writes a summary, pulls out the critical parts, and publishes a blog post about it on Confluence automatically.

## Flow
1. **Input:** an audio/video recording (file upload, a meeting link, or a live stream)
2. **Transcribe:** speech to text, with speaker labels if possible (Turkish + English)
3. **Analyze with an LLM:**
   - short summary (TL;DR)
   - critical parts: announcements, dates, prices, decisions, action items, risks
   - key quotes with timestamps
4. **Write the blog:** a readable post in the company's tone
5. **Publish:** create the page as a Confluence blog post in the chosen space, with tags

## Who it's for
- Teams that miss launch events or internal presentations
- Product, marketing or communications teams that must write recaps after every launch
- Companies that want a searchable record of their launches in Confluence

## Possible features (draft, still to decide)
- Clickable timestamps that jump to that moment in the recording
- Embed slides and screenshots taken from the video
- Draft mode: a person reviews and approves the post before it is published
- Templates per event type (product launch, all-hands, demo day)
- Language choice: post in Turkish, English, or both
- Also share the summary to Slack or Teams

## Technical approach
Two stages: **speech-to-text**, then **LLM** to extract the summary and critical points.

```
video/ses ──ffmpeg──► ses ──Whisper (STT)──► transkript (+ zaman damgaları)
                                                   │
                                          LLM (özet, kritik noktalar)
                                                   │
                                        Confluence API ──► yayınla
```

- **STT:** Whisper, Türkçe'de iyi. Zaman damgalarını tut → blogda `[12:34]` tıklanınca videoya link.
- **LLM:** düz "özetle" yerine JSON iste — `{özet, kararlar[], tarihler[], aksiyon_maddeleri[], alıntılar[{metin, zaman}]}`. Uzun transkripti gerekirse parçala (chunk), parça özetlerini birleştir.

### Air-gapped (kapalı ağ) sürümü
Lansman içeriği gizliyse her şey kapalı ağda, internetsiz çalışmalı. **İki model de açık ağırlıklı ve local olmalı:**
- **Whisper açık mı? Evet** — MIT lisanslı, ağırlıkları indirilip tamamen offline çalışır. Pratikte **faster-whisper** / **whisper.cpp** (`large-v3`). "Whisper API" ile aynı model, farklı dağıtım; air-gapped'de API değil ağırlıkları kullan.
- **LLM de açık olmalı** — Claude/GPT API kullanılamaz. **Llama / Qwen / Mistral / Gemma** indir, **Ollama** veya **vLLM** ile local çalıştır. Türkçe'de Qwen / Llama büyük sürümleri iyi.
- Her iki modelin ağırlıkları bir kez indirilip kapalı ağa taşınır. Confluence zaten iç ağda.
- **Maliyet:** GPU'lu sunucu. Whisper large orta GPU'da döner; LLM için 7B–14B orta GPU'da, daha kaliteli istiyorsan 24GB+ VRAM. Küçük modelle başla.

## Open questions
- Where do recordings come from: uploaded files, Zoom/Teams/Meet recordings, or YouTube?
- Which speech-to-text service handles Turkish well (Whisper, others)?
- Confluence Cloud or Data Center? Auth via API token or OAuth app?
- Publish automatically, or always require human approval first?
- Internal tool for one company, or a product sold to many companies (Atlassian Marketplace app)?
- Privacy: launch content may be confidential before release, so where can data be processed?

## Notes
_(add thoughts here as the idea evolves)_
