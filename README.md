# Campaign Engine Specification Builder

Dockerized Streamlit app that reads a PDF prompt specification and a ZIP of process documents, then uses your **standalone host Ollama** instance to produce the Word document requested by the prompt.

This follows the same pattern as the other local apps:

- Single Docker service and Streamlit UI, like `fund-analyzer`
- Ollama stays on the Mac host (Metal), reached at `http://host.docker.internal:11434`, like `nfmh_workflow`

## What it does

1. Upload a prompt PDF (or load the bundled sample).
2. Upload a ZIP of process documents (PDF, Word, Excel, PowerPoint, images).
3. Choose an Ollama model from a dropdown.
4. The app extracts text from every file, analyses the pack against the prompt, and writes a downloadable `.docx`.

The bundled sample prompt asks for a Campaign Engine product requirements document detailed enough for a human or AI coding tool to build the product.

NatLog is the existing system used to track and log that campaign spots aired. The app treats NatLog materials as current-state tracking and reporting context. It does not send the long NatLog manual through per-chunk model analysis, and the generated specification should describe integration with NatLog rather than a NatLog rebuild, unless the uploaded prompt explicitly asks to replace NatLog.

## Ollama model list

Yes. The model dropdown is filled at runtime from the host Ollama HTTP API:

```bash
curl http://localhost:11434/api/tags
```

That is the same inventory as `ollama list`. The container cannot run the host `ollama` CLI, so it queries the API instead.

If Ollama is offline, the UI falls back to `models.json`.

## Requirements

- Docker Desktop (Mac)
- Ollama installed and running on the host (`ollama serve`)
- At least one local model, for example `qwen3.5:9b`

## Run

```bash
cd /Users/robertburdick/nfmh_campaignengine
cp .env.example .env
docker compose up --build
```

Open **http://localhost:8502**

Watch operator logs in another terminal:

```bash
docker logs -f nfmh_campaignengine-campaign-engine-1
```

In the UI you can upload your own files or check:

- **Load bundled Specification Prompt.pdf**
- **Load bundled process_docs.zip**

Each new upload writes a timestamped Word file under `output/`, so later runs do not overwrite earlier specs.

Generation runs in the background. You can leave the page open, or refresh it; the job keeps going and the download appears when the Word file is ready. If the browser disconnects, check `output/` and `docker logs`.

Stop with `Ctrl+C` or `docker compose down`.

## Environment

| Variable | Default | Purpose |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://host.docker.internal:11434` | Host Ollama API |
| `OLLAMA_MODEL` | `qwen3.5:9b` | Default dropdown selection when present |
| `OLLAMA_TIMEOUT_SECONDS` | `600` | Per-request timeout |
| `OLLAMA_NUM_CTX` | `8192` | Context window requested from the model |
| `LOG_LEVEL` | `INFO` | stdout log level (`DEBUG`, `INFO`, `WARNING`) |

## Processing notes

- Large operational manuals, including the NatLog manual, are reduced to a short digest: filename, role, table of contents, and opening pages.
- Tiny files skip the model and pass extracted text straight through.
- Other process files get one analysis call on a capped digest, rather than many chunk summaries.
- Spreadsheets are read sheet by sheet.
- Images and scanned PDF pages are OCR'd with Tesseract inside the container.
- Generation time depends on the model and the size of the ZIP. Skipping full NatLog-manual analysis is the main speed win.

## Local Python (optional, without Docker)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
# Tesseract must be installed on the host for image OCR
export OLLAMA_BASE_URL=http://127.0.0.1:11434
streamlit run app/main.py
```

## Smoke test

```bash
python3 scripts/smoke_test.py
```

The smoke test checks PDF/ZIP extraction and Word rendering. Model listing succeeds when Ollama is running.
