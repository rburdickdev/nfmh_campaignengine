from __future__ import annotations

import json
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from app.config import OUTPUT_DIR, SUMMARY_TARGET_CHARS, SYNTHESIS_CONTEXT_CHARS
from app.docx_writer import build_docx, spec_from_markdown
from app.extract import (
    ExtractedFile,
    extract_corpus,
    extract_prompt_pdf,
    inventory_markdown,
    llm_digest,
    unpack_zip,
)
from app.logutil import get_logger
from app.ollama_client import OllamaError, chat, parse_json_object
from app.prompts import (
    SYSTEM_ANALYST,
    SYSTEM_SPEC_WRITER,
    document_summary_prompt,
    synthesis_prompt,
)

ProgressFn = Callable[[str, float], None]
logger = get_logger("campaignengine.pipeline")


@dataclass
class PipelineResult:
    prompt_text: str
    extracted: list[ExtractedFile]
    summaries: list[dict]
    spec: dict
    docx_bytes: bytes
    filename: str
    warnings: list[str] = field(default_factory=list)


def run_pipeline(
    prompt_bytes: bytes,
    prompt_name: str,
    zip_bytes: bytes,
    zip_name: str,
    model: str,
    progress: ProgressFn | None = None,
) -> PipelineResult:
    started = time.perf_counter()

    def report(message: str, fraction: float) -> None:
        logger.info("Progress %.0f%% — %s", fraction * 100, message)
        if progress:
            try:
                progress(message, fraction)
            except Exception as exc:  # noqa: BLE001 - UI disconnects must not abort generation
                logger.warning("Progress callback failed: %s", exc)

    warnings: list[str] = []
    logger.info(
        "Run start model=%s prompt=%s (%s bytes) zip=%s (%s bytes)",
        model,
        prompt_name,
        len(prompt_bytes),
        zip_name,
        len(zip_bytes),
    )
    report("Reading the prompt specification PDF…", 0.04)
    prompt_text = extract_prompt_pdf(prompt_bytes, prompt_name)
    logger.info("Prompt text ready chars=%s", len(prompt_text))

    report("Unpacking the process-document ZIP…", 0.08)
    with tempfile.TemporaryDirectory(prefix="campaignengine_") as tmp:
        root = Path(tmp)
        files = unpack_zip(zip_bytes, root)
        if not files:
            raise ValueError("The ZIP file did not contain any process documents.")

        report(f"Extracting text from {len(files)} process documents…", 0.12)
        extracted = extract_corpus(files, root)

    usable = [item for item in extracted if item.text.strip()]
    if not usable:
        raise ValueError("No extractable text was found in the process documents.")

    digest_count = sum(1 for item in extracted if item.analysis == "digest")
    passthrough_count = sum(1 for item in extracted if item.analysis == "passthrough")
    llm_count = sum(1 for item in extracted if item.analysis == "llm")
    logger.info(
        "Extraction complete files=%s llm=%s digest_only=%s passthrough=%s",
        len(extracted),
        llm_count,
        digest_count,
        passthrough_count,
    )

    summaries: list[dict] = []
    total = len(extracted)
    for index, item in enumerate(extracted, start=1):
        fraction = 0.15 + (0.55 * index / max(total, 1))
        report(
            f"Analysing {item.path} ({index}/{total}, {item.analysis})…",
            fraction,
        )
        summaries.append(_summarise_document(prompt_text, item, model, warnings, index, total))

    report("Synthesising the specification from the prompt and source analyses…", 0.78)
    logger.info("Synthesis start model=%s summaries=%s", model, len(summaries))
    inventory = inventory_markdown(extracted)
    spec, fallback_markdown = _synthesise_spec(prompt_text, inventory, summaries, model, warnings)
    logger.info(
        "Synthesis end title=%s sections=%s fallback=%s",
        spec.get("title"),
        len(spec.get("sections") or []),
        bool(fallback_markdown),
    )

    report("Writing the Word document…", 0.92)
    inventory_lines = [
        f"{item.path} ({item.kind}, {item.char_count} characters, {item.role}/{item.analysis})"
        + (f" — {'; '.join(item.notes)}" if item.notes else "")
        for item in extracted
    ]
    docx_bytes = build_docx(
        spec,
        prompt_name=prompt_name,
        zip_name=zip_name,
        model=model,
        inventory_lines=inventory_lines,
        fallback_markdown=fallback_markdown,
    )

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    filename = _output_filename(spec)
    output_path = OUTPUT_DIR / filename
    output_path.write_bytes(docx_bytes)
    logger.info("Word document written path=%s bytes=%s", output_path, len(docx_bytes))
    for warning in warnings:
        logger.warning("Run warning: %s", warning)
    report("Specification ready.", 1.0)
    logger.info(
        "Run complete filename=%s duration=%.1fs warnings=%s",
        filename,
        time.perf_counter() - started,
        len(warnings),
    )
    return PipelineResult(
        prompt_text=prompt_text,
        extracted=extracted,
        summaries=summaries,
        spec=spec,
        docx_bytes=docx_bytes,
        filename=filename,
        warnings=warnings,
    )


def _summarise_document(
    prompt_text: str,
    item: ExtractedFile,
    model: str,
    warnings: list[str],
    index: int,
    total: int,
) -> dict:
    if item.analysis == "digest":
        logger.info(
            "Skipping LLM analysis for %s (%s/%s); using short %s digest chars=%s",
            item.path,
            index,
            total,
            item.role,
            len(item.text),
        )
        return _digest_summary(item)

    if item.analysis == "passthrough":
        logger.info(
            "Skipping LLM analysis for tiny file %s (%s/%s); using extracted text chars=%s",
            item.path,
            index,
            total,
            len(item.text),
        )
        return _passthrough_summary(item)

    digest = llm_digest(item)
    logger.info(
        "LLM document analysis %s/%s file=%s digest_chars=%s",
        index,
        total,
        item.path,
        len(digest),
    )
    try:
        raw = chat(
            document_summary_prompt(prompt_text, digest),
            model,
            system=SYSTEM_ANALYST,
            format_json=True,
            purpose=f"analyse:{item.path}",
        )
        parsed = parse_json_object(raw)
        parsed.setdefault("file", item.path)
        parsed.setdefault("role", item.role)
        return parsed
    except (OllamaError, ValueError, json.JSONDecodeError) as exc:
        warning = f"{item.path}: model summary failed ({exc}); using extracted text excerpt."
        warnings.append(warning)
        logger.warning(warning)
        excerpt = item.text[:SUMMARY_TARGET_CHARS]
        return {
            "file": item.path,
            "role": item.role,
            "role_in_process": item.notes[0] if item.notes else item.kind,
            "phase": "booking" if item.role == "natlog_tracking" else "other",
            "actors": [],
            "systems": ["NatLog"] if item.role == "natlog_tracking" else [],
            "artifacts": [item.path],
            "process_steps": [],
            "business_rules": [],
            "data_fields": [],
            "pain_points": [],
            "requirements_implications": [excerpt],
            "open_questions": item.notes,
        }


def _digest_summary(item: ExtractedFile) -> dict:
    natlog = item.role == "natlog_tracking"
    implication = (
        "Treat NatLog as the existing system that logs whether campaign spots aired. "
        "The Campaign Engine specification should describe integration, airtime tracking, "
        "and reporting against NatLog. Do not rebuild NatLog or recreate the full manual."
        if natlog
        else "Use this reference manual only as current-state operating context, not as a product to rebuild."
    )
    return {
        "file": item.path,
        "role": item.role,
        "analysis_mode": "digest_only",
        "role_in_process": (
            "Current-state NatLog tracking/logging context for aired campaign spots"
            if natlog
            else "Reference operating manual"
        ),
        "phase": "booking" if natlog else "overview",
        "actors": [],
        "systems": ["NatLog"] if natlog else [],
        "artifacts": [item.path],
        "process_steps": [
            "Campaign spots are booked and later confirmed as aired using NatLog tracking."
        ]
        if natlog
        else [],
        "business_rules": [],
        "data_fields": [],
        "pain_points": [],
        "requirements_implications": [implication],
        "open_questions": item.notes,
        "digest": item.digest(),
    }


def _passthrough_summary(item: ExtractedFile) -> dict:
    return {
        "file": item.path,
        "role": item.role,
        "analysis_mode": "passthrough",
        "role_in_process": item.notes[0] if item.notes else item.kind,
        "phase": "booking" if item.role == "natlog_tracking" else "other",
        "actors": [],
        "systems": ["NatLog"] if item.role == "natlog_tracking" else [],
        "artifacts": [item.path],
        "process_steps": [],
        "business_rules": [],
        "data_fields": [],
        "pain_points": [],
        "requirements_implications": [item.text[:SUMMARY_TARGET_CHARS]],
        "open_questions": item.notes,
        "extracted_text": item.text,
    }


def _synthesise_spec(
    prompt_text: str,
    inventory: str,
    summaries: list[dict],
    model: str,
    warnings: list[str],
) -> tuple[dict, str | None]:
    packed = _pack_summaries(summaries)
    prompt = synthesis_prompt(prompt_text, inventory, packed)
    logger.info("Synthesis prompt chars=%s packed_summaries_chars=%s", len(prompt), len(packed))
    try:
        raw = chat(
            prompt,
            model,
            system=SYSTEM_SPEC_WRITER,
            format_json=True,
            temperature=0.15,
            purpose="synthesise_spec",
        )
        spec = parse_json_object(raw)
        if not spec.get("sections"):
            raise ValueError("JSON specification contained no sections")
        spec.setdefault("title", "Campaign Engine Product Requirements Document")
        return spec, None
    except (OllamaError, ValueError, json.JSONDecodeError) as exc:
        warning = f"Structured synthesis failed ({exc}); retrying as narrative text."
        warnings.append(warning)
        logger.warning(warning)
        narrative = chat(
            prompt
            + "\n\nIf you cannot return JSON, write the full specification as markdown with headings.",
            model,
            system=SYSTEM_SPEC_WRITER,
            format_json=False,
            purpose="synthesise_spec_narrative",
        )
        try:
            spec = parse_json_object(narrative)
            if spec.get("sections"):
                return spec, None
        except ValueError:
            pass
        spec = spec_from_markdown(narrative, title="Campaign Engine Product Requirements Document")
        return spec, narrative


def _pack_summaries(summaries: list[dict]) -> str:
    blocks = [json.dumps(item, ensure_ascii=False, indent=2) for item in summaries]
    packed = "\n\n".join(blocks)
    if len(packed) <= SYNTHESIS_CONTEXT_CHARS:
        return packed
    compact = []
    for item in summaries:
        compact.append(
            json.dumps(
                {
                    "file": item.get("file"),
                    "role": item.get("role"),
                    "phase": item.get("phase"),
                    "role_in_process": item.get("role_in_process"),
                    "systems": item.get("systems"),
                    "process_steps": item.get("process_steps"),
                    "business_rules": item.get("business_rules"),
                    "requirements_implications": item.get("requirements_implications"),
                    "pain_points": item.get("pain_points"),
                    "open_questions": item.get("open_questions"),
                    "digest": (item.get("digest") or item.get("extracted_text") or "")[:800],
                },
                ensure_ascii=False,
            )
        )
    packed = "\n".join(compact)
    logger.info("Packed summaries compacted from %s to %s chars", len("\n\n".join(blocks)), min(len(packed), SYNTHESIS_CONTEXT_CHARS))
    return packed[:SYNTHESIS_CONTEXT_CHARS]


def _output_filename(spec: dict) -> str:
    title = str(spec.get("title") or "Campaign_Engine_Specification")
    safe = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in title).strip("_")
    safe = "_".join(part for part in safe.split("_") if part)[:80] or "Campaign_Engine_Specification"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"{safe}_{stamp}.docx"
