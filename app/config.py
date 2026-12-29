from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DIR = ROOT / "sample"
OUTPUT_DIR = ROOT / "output"
MODELS_JSON = ROOT / "models.json"

SAMPLE_PROMPT = SAMPLE_DIR / "Specification Prompt.pdf"
SAMPLE_ZIP = SAMPLE_DIR / "process_docs.zip"

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://host.docker.internal:11434").rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3.5:9b")
OLLAMA_TIMEOUT_SECONDS = int(os.getenv("OLLAMA_TIMEOUT_SECONDS", "600"))
OLLAMA_NUM_CTX = int(os.getenv("OLLAMA_NUM_CTX", "8192"))
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

# Extraction / context budgets. Local models cannot ingest a 580-page manual in one pass.
MAX_CHARS_PER_FILE = int(os.getenv("MAX_CHARS_PER_FILE", "24000"))
MAX_PDF_PAGES_FULL = int(os.getenv("MAX_PDF_PAGES_FULL", "40"))
MAX_OCR_PAGES = int(os.getenv("MAX_OCR_PAGES", "8"))
CHUNK_CHARS = int(os.getenv("CHUNK_CHARS", "7000"))
SUMMARY_TARGET_CHARS = int(os.getenv("SUMMARY_TARGET_CHARS", "1800"))
SYNTHESIS_CONTEXT_CHARS = int(os.getenv("SYNTHESIS_CONTEXT_CHARS", "18000"))

# NatLog / operational manuals: keep a short current-state digest only.
REFERENCE_DIGEST_CHARS = int(os.getenv("REFERENCE_DIGEST_CHARS", "3500"))
REFERENCE_MANUAL_PAGES = int(os.getenv("REFERENCE_MANUAL_PAGES", "6"))
REFERENCE_MANUAL_MIN_PAGES = int(os.getenv("REFERENCE_MANUAL_MIN_PAGES", "40"))
TINY_FILE_CHARS = int(os.getenv("TINY_FILE_CHARS", "1200"))
LLM_DIGEST_CHARS = int(os.getenv("LLM_DIGEST_CHARS", "6500"))


def fallback_models() -> list[str]:
    if not MODELS_JSON.exists():
        return [OLLAMA_MODEL]
    try:
        payload = json.loads(MODELS_JSON.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return [OLLAMA_MODEL]
    models = payload.get("models") if isinstance(payload, dict) else payload
    if not isinstance(models, list):
        return [OLLAMA_MODEL]
    cleaned = [str(item).strip() for item in models if str(item).strip()]
    return cleaned or [OLLAMA_MODEL]
