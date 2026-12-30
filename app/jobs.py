"""Background generation jobs so Streamlit reruns cannot abort a long Ollama run."""

from __future__ import annotations

import json
import threading
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import OUTPUT_DIR
from app.logutil import get_logger
from app.pipeline import run_pipeline

logger = get_logger("campaignengine.jobs")

STATUS_PATH = OUTPUT_DIR / "_job_status.json"
STALE_RUNNING_SECONDS = 900
_lock = threading.Lock()
_thread: threading.Thread | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _elapsed_between(started_at: object, finished_at: object) -> float:
    started = _parse_time(started_at)
    finished = _parse_time(finished_at)
    if started is None or finished is None:
        return 0.0
    return max((finished - started).total_seconds(), 0.0)


def read_status() -> dict[str, Any] | None:
    if not STATUS_PATH.exists():
        return None
    try:
        payload = json.loads(STATUS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def write_status(payload: dict[str, Any]) -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = dict(payload)
    payload["updated_at"] = _now()
    tmp = STATUS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATUS_PATH)


def _parse_time(value: object) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def job_running() -> bool:
    if _thread is not None and _thread.is_alive():
        return True
    status = read_status()
    if not status or status.get("state") != "running":
        return False
    stamp = _parse_time(status.get("updated_at") or status.get("started_at"))
    if stamp is None:
        return False
    age = (datetime.now(timezone.utc) - stamp).total_seconds()
    if age <= STALE_RUNNING_SECONDS:
        return True
    logger.warning("Marking stale generation job as failed after %.0fs without progress", age)
    status.update(
        {
            "state": "failed",
            "message": "Generation stopped without finishing. Start a new run.",
        }
    )
    write_status(status)
    return False


def start_job(
    prompt_bytes: bytes,
    prompt_name: str,
    zip_bytes: bytes,
    zip_name: str,
    model: str,
) -> bool:
    """Start a generation job if one is not already running. Returns True if started."""
    global _thread
    with _lock:
        if job_running():
            logger.warning("Generation already running; ignoring new start request")
            return False
        write_status(
            {
                "state": "running",
                "message": "Starting…",
                "fraction": 0.0,
                "model": model,
                "prompt_name": prompt_name,
                "zip_name": zip_name,
                "started_at": _now(),
            }
        )
        _thread = threading.Thread(
            target=_run_job,
            args=(prompt_bytes, prompt_name, zip_bytes, zip_name, model),
            name="campaignengine-generate",
            daemon=True,
        )
        _thread.start()
        logger.info("Background generation job started model=%s", model)
        return True


def _run_job(
    prompt_bytes: bytes,
    prompt_name: str,
    zip_bytes: bytes,
    zip_name: str,
    model: str,
) -> None:
    def on_progress(message: str, fraction: float) -> None:
        current = read_status() or {}
        current.update(
            {
                "state": "running",
                "message": message,
                "fraction": fraction,
                "model": model,
                "prompt_name": prompt_name,
                "zip_name": zip_name,
            }
        )
        write_status(current)

    try:
        started_at = (read_status() or {}).get("started_at") or _now()
        result = run_pipeline(
            prompt_bytes,
            prompt_name,
            zip_bytes,
            zip_name,
            model,
            progress=on_progress,
        )
        finished_at = _now()
        elapsed_seconds = _elapsed_between(started_at, finished_at)
        write_status(
            {
                "state": "complete",
                "message": "Specification ready.",
                "fraction": 1.0,
                "model": model,
                "prompt_name": prompt_name,
                "zip_name": zip_name,
                "started_at": started_at,
                "finished_at": finished_at,
                "elapsed_seconds": elapsed_seconds,
                "filename": result.filename,
                "title": result.spec.get("title"),
                "section_count": len(result.spec.get("sections") or []),
                "warnings": result.warnings,
                "prompt_text": result.prompt_text,
                "inventory": [
                    {
                        "path": item.path,
                        "kind": item.kind,
                        "chars": item.char_count,
                        "truncated": item.truncated,
                        "role": item.role,
                        "analysis": item.analysis,
                        "notes": "; ".join(item.notes),
                    }
                    for item in result.extracted
                ],
            }
        )
        logger.info("Background generation job complete filename=%s", result.filename)
    except Exception as exc:  # noqa: BLE001 - persist failure for the UI
        logger.exception("Background generation job failed: %s", exc)
        started_at = (read_status() or {}).get("started_at") or _now()
        finished_at = _now()
        write_status(
            {
                "state": "failed",
                "message": str(exc),
                "fraction": 0.0,
                "model": model,
                "prompt_name": prompt_name,
                "zip_name": zip_name,
                "started_at": started_at,
                "finished_at": finished_at,
                "elapsed_seconds": _elapsed_between(started_at, finished_at),
                "error": "".join(traceback.format_exception(exc)),
            }
        )


def result_docx_path(status: dict[str, Any] | None = None) -> Path | None:
    payload = status if status is not None else read_status()
    if not payload or payload.get("state") != "complete":
        return None
    filename = str(payload.get("filename") or "").strip()
    if not filename:
        return None
    path = OUTPUT_DIR / filename
    return path if path.exists() else None
