from __future__ import annotations

import io
import re
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import fitz
from openpyxl import load_workbook
from PIL import Image
from pptx import Presentation

from app.config import (
    LLM_DIGEST_CHARS,
    MAX_CHARS_PER_FILE,
    MAX_OCR_PAGES,
    MAX_PDF_PAGES_FULL,
    REFERENCE_DIGEST_CHARS,
    REFERENCE_MANUAL_MIN_PAGES,
    REFERENCE_MANUAL_PAGES,
    TINY_FILE_CHARS,
)
from app.logutil import get_logger

SKIP_NAMES = {".ds_store", "thumbs.db"}
SKIP_PREFIXES = ("__macosx/",)
logger = get_logger("campaignengine.extract")

NATLOG_HINTS = ("nat log", "natlog", "nl full manual")
MANUAL_HINTS = ("full manual", "user manual", "operations manual", "operating manual")


@dataclass
class ExtractedFile:
    path: str
    kind: str
    text: str
    notes: list[str] = field(default_factory=list)
    char_count: int = 0
    truncated: bool = False
    role: str = "process"
    analysis: str = "llm"
    page_count: int = 0

    def digest(self, limit: int | None = None) -> str:
        header = f"FILE: {self.path}\nTYPE: {self.kind}\nROLE: {self.role}\nCHARS: {self.char_count}"
        if self.page_count:
            header += f"\nPAGES: {self.page_count}"
        if self.truncated:
            header += " (truncated for model context)"
        if self.notes:
            header += "\nNOTES: " + "; ".join(self.notes)
        body = self.text.strip() or "[No extractable text]"
        if limit is not None and len(body) > limit:
            body = body[:limit] + "\n[... digest truncated ...]"
        return f"{header}\n\n{body}"


def is_natlog_source(path: str) -> bool:
    lowered = path.lower().replace("\\", "/")
    return any(hint in lowered for hint in NATLOG_HINTS) or "/nat log/" in f"/{lowered}/"


def is_reference_manual(path: str, kind: str, page_count: int = 0, char_count: int = 0) -> bool:
    lowered = path.lower()
    if is_natlog_source(path) and kind == "pdf":
        return True
    if kind == "pdf" and page_count >= REFERENCE_MANUAL_MIN_PAGES:
        return True
    if any(hint in lowered for hint in MANUAL_HINTS) and (page_count >= 20 or char_count >= 20000):
        return True
    return False


def classify_extracted(item: ExtractedFile) -> ExtractedFile:
    if is_natlog_source(item.path):
        item.role = "natlog_tracking"
        if item.kind == "pdf" or is_reference_manual(item.path, item.kind, item.page_count, item.char_count):
            item.analysis = "digest"
            note = (
                "NatLog operational manual treated as current-state tracking/logging context; "
                "full manual was not analysed"
            )
            if note not in item.notes:
                item.notes.append(note)
        elif len(item.text.strip()) <= TINY_FILE_CHARS:
            item.analysis = "passthrough"
        else:
            item.analysis = "llm"
        return item

    if is_reference_manual(item.path, item.kind, item.page_count, item.char_count):
        item.role = "reference_manual"
        item.analysis = "digest"
        note = "Reference manual digested for headings and opening pages only"
        if note not in item.notes:
            item.notes.append(note)
        return item

    if len(item.text.strip()) <= TINY_FILE_CHARS:
        item.analysis = "passthrough"
        return item

    item.role = "process"
    item.analysis = "llm"
    return item


def extract_pdf_bytes(data: bytes, source_name: str = "document.pdf") -> ExtractedFile:
    started = time.perf_counter()
    notes: list[str] = []
    doc = fitz.open(stream=data, filetype="pdf")
    try:
        page_count = doc.page_count
        toc = doc.get_toc() or []
        toc_lines = [f"{'  ' * max(level - 1, 0)}{title}" for level, title, _page in toc[:80]]
        natlog_manual = is_natlog_source(source_name)
        reference_manual = natlog_manual or page_count >= REFERENCE_MANUAL_MIN_PAGES
        pages_to_read = list(range(page_count))
        truncated_pages = False
        ocr_budget = MAX_OCR_PAGES

        if reference_manual:
            head = min(REFERENCE_MANUAL_PAGES, page_count)
            pages_to_read = list(range(head))
            truncated_pages = page_count > head
            ocr_budget = min(2, MAX_OCR_PAGES)
            notes.append(
                f"{page_count} pages; digest kept table of contents and first {head} page(s) only"
            )
            if natlog_manual:
                notes.append("NatLog manual: current-state airtime tracking/logging context")
        elif page_count > MAX_PDF_PAGES_FULL:
            head = list(range(min(20, page_count)))
            tail = list(range(max(page_count - 5, 0), page_count))
            step = max(page_count // 20, 1)
            mid = list(range(20, max(page_count - 5, 20), step))
            pages_to_read = sorted(set(head + mid + tail))
            truncated_pages = True
            notes.append(
                f"{page_count} pages; extracted {len(pages_to_read)} representative pages plus the table of contents"
            )
        else:
            notes.append(f"{page_count} pages")

        chunks: list[str] = []
        if toc_lines:
            chunks.append("TABLE OF CONTENTS\n" + "\n".join(toc_lines))

        empty_pages = 0
        ocr_used = 0
        for index in pages_to_read:
            page = doc.load_page(index)
            text = (page.get_text("text") or "").strip()
            if not text and ocr_used < ocr_budget:
                ocr_text = _ocr_pdf_page(page)
                if ocr_text:
                    text = ocr_text
                    ocr_used += 1
            if not text:
                empty_pages += 1
                continue
            chunks.append(f"--- Page {index + 1} ---\n{text}")

        if ocr_used:
            notes.append(f"OCR used on {ocr_used} page(s)")
        if empty_pages:
            notes.append(f"{empty_pages} sampled page(s) had no extractable text")

        raw = "\n\n".join(chunks).strip()
        cap = REFERENCE_DIGEST_CHARS if reference_manual else MAX_CHARS_PER_FILE
        text, truncated_chars = _cap(raw, cap)
        item = ExtractedFile(
            path=source_name,
            kind="pdf",
            text=text,
            notes=notes,
            char_count=len(raw),
            truncated=truncated_pages or truncated_chars,
            page_count=page_count,
        )
        classify_extracted(item)
        logger.info(
            "Extracted PDF %s pages=%s chars=%s truncated=%s role=%s analysis=%s duration=%.2fs",
            source_name,
            page_count,
            item.char_count,
            item.truncated,
            item.role,
            item.analysis,
            time.perf_counter() - started,
        )
        return item
    finally:
        doc.close()


def extract_prompt_pdf(data: bytes, source_name: str) -> str:
    extracted = extract_pdf_bytes(data, source_name)
    if not extracted.text.strip():
        raise ValueError(f"Could not extract text from prompt PDF '{source_name}'.")
    logger.info("Prompt PDF %s extracted (%s chars)", source_name, len(extracted.text))
    return extracted.text.strip()


def unpack_zip(zip_bytes: bytes, dest: Path) -> list[Path]:
    dest.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            lowered = name.lower()
            if info.is_dir() or lowered.endswith("/"):
                continue
            if any(lowered.startswith(prefix) for prefix in SKIP_PREFIXES):
                continue
            if Path(name).name.lower() in SKIP_NAMES:
                continue
            target = (dest / name).resolve()
            if not str(target).startswith(str(dest.resolve())):
                raise ValueError(f"Unsafe path in ZIP: {name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, target.open("wb") as out:
                out.write(src.read())
            extracted.append(target)
    extracted.sort(key=lambda p: str(p).lower())
    logger.info("Unpacked ZIP into %s files", len(extracted))
    return extracted


def extract_file(path: Path, root: Path) -> ExtractedFile:
    relative = str(path.relative_to(root)).replace("\\", "/")
    suffix = path.suffix.lower()
    started = time.perf_counter()
    size = path.stat().st_size if path.exists() else 0
    logger.info("Extracting %s type=%s size=%s bytes", relative, suffix.lstrip(".") or "unknown", size)
    try:
        if suffix == ".pdf":
            item = extract_pdf_bytes(path.read_bytes(), relative)
        elif suffix == ".docx":
            item = _extract_docx(path, relative)
        elif suffix in {".xlsx", ".xlsm"}:
            item = _extract_xlsx(path, relative)
        elif suffix == ".pptx":
            item = _extract_pptx(path, relative)
        elif suffix in {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"}:
            item = _extract_image(path, relative)
        elif suffix in {".txt", ".md", ".csv", ".json"}:
            raw = path.read_text(encoding="utf-8", errors="replace")
            text, truncated = _cap(raw)
            item = ExtractedFile(relative, suffix.lstrip("."), text, char_count=len(raw), truncated=truncated)
        else:
            item = ExtractedFile(
                relative,
                suffix.lstrip(".") or "unknown",
                "",
                notes=[f"Unsupported file type '{suffix or 'none'}'; skipped content extraction"],
            )
        classify_extracted(item)
        logger.info(
            "Extracted %s type=%s chars=%s truncated=%s role=%s analysis=%s duration=%.2fs notes=%s",
            item.path,
            item.kind,
            item.char_count,
            item.truncated,
            item.role,
            item.analysis,
            time.perf_counter() - started,
            "; ".join(item.notes) if item.notes else "-",
        )
        return item
    except Exception as exc:  # noqa: BLE001 - keep going so one bad file does not stop the run
        logger.warning("Extraction failed for %s after %.2fs: %s", relative, time.perf_counter() - started, exc)
        return ExtractedFile(relative, suffix.lstrip(".") or "unknown", "", notes=[f"Extraction failed: {exc}"])


def extract_corpus(files: list[Path], root: Path) -> list[ExtractedFile]:
    extracted: list[ExtractedFile] = []
    total = len(files)
    for index, path in enumerate(files, start=1):
        logger.info("Extraction progress %s/%s", index, total)
        extracted.append(extract_file(path, root))
    return extracted


def inventory_markdown(extracted: list[ExtractedFile]) -> str:
    lines = ["Source inventory:"]
    for item in extracted:
        flag = "truncated" if item.truncated else "full"
        note = f" — {'; '.join(item.notes)}" if item.notes else ""
        lines.append(
            f"- {item.path} [{item.kind}, {item.char_count} chars, {flag}, role={item.role}, analysis={item.analysis}]{note}"
        )
    return "\n".join(lines)


def llm_digest(item: ExtractedFile) -> str:
    if item.analysis == "digest":
        return item.digest(limit=REFERENCE_DIGEST_CHARS)
    return item.digest(limit=LLM_DIGEST_CHARS)


def _extract_docx(path: Path, relative: str) -> ExtractedFile:
    from docx import Document

    document = Document(str(path))
    parts: list[str] = []
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if text:
            parts.append(text)
    for table_index, table in enumerate(document.tables, start=1):
        rows = []
        for row in table.rows:
            cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
            if any(cells):
                rows.append(" | ".join(cells))
        if rows:
            parts.append(f"[Table {table_index}]\n" + "\n".join(rows))
    raw = "\n".join(parts).strip()
    cap = REFERENCE_DIGEST_CHARS if is_natlog_source(relative) and len(raw) > REFERENCE_DIGEST_CHARS * 2 else MAX_CHARS_PER_FILE
    text, truncated = _cap(raw, cap)
    notes = ["Word document"]
    if is_natlog_source(relative):
        notes.append("NatLog booking/traffic material: current-state tracking and integration evidence")
    return ExtractedFile(relative, "docx", text, notes=notes, char_count=len(raw), truncated=truncated)


def _extract_xlsx(path: Path, relative: str) -> ExtractedFile:
    workbook = load_workbook(path, data_only=True, read_only=True)
    parts: list[str] = [f"WORKBOOK SHEETS: {', '.join(workbook.sheetnames)}"]
    notes = [f"{len(workbook.sheetnames)} sheet(s)"]
    try:
        for sheet_name in workbook.sheetnames:
            if sheet_name.startswith("microsoft.com:") or sheet_name.startswith("_xlnm"):
                continue
            sheet = workbook[sheet_name]
            rows_out: list[str] = []
            row_count = 0
            for row in sheet.iter_rows(max_row=80, max_col=18, values_only=True):
                values = [_cell(value) for value in row]
                if any(values):
                    rows_out.append(" | ".join(values))
                    row_count += 1
            parts.append(f"--- Sheet: {sheet_name} ({row_count} non-empty sampled rows) ---")
            parts.extend(rows_out or ["[empty sheet]"])
    finally:
        workbook.close()
    raw = "\n".join(parts).strip()
    text, truncated = _cap(raw)
    return ExtractedFile(relative, "xlsx", text, notes=notes, char_count=len(raw), truncated=truncated)


def _extract_pptx(path: Path, relative: str) -> ExtractedFile:
    presentation = Presentation(str(path))
    parts: list[str] = []
    for index, slide in enumerate(presentation.slides, start=1):
        texts: list[str] = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False):
                value = shape.text_frame.text.strip()
                if value:
                    texts.append(value)
            if getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    cells = [cell.text.strip().replace("\n", " ") for cell in row.cells]
                    if any(cells):
                        texts.append(" | ".join(cells))
        notes_slide = ""
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes_slide = slide.notes_slide.notes_text_frame.text.strip()
        block = f"--- Slide {index} ---\n" + "\n".join(texts)
        if notes_slide:
            block += f"\nNotes: {notes_slide}"
        parts.append(block)
    raw = "\n\n".join(parts).strip()
    text, truncated = _cap(raw)
    return ExtractedFile(
        relative,
        "pptx",
        text,
        notes=[f"{len(presentation.slides)} slide(s)"],
        char_count=len(raw),
        truncated=truncated,
    )


def _extract_image(path: Path, relative: str) -> ExtractedFile:
    notes = ["Image file"]
    text = ""
    try:
        with Image.open(path) as image:
            notes.append(f"{image.size[0]}x{image.size[1]} {image.mode}")
            text = _ocr_image(image)
    except Exception as exc:  # noqa: BLE001
        notes.append(f"Image open failed: {exc}")
    if text:
        notes.append("OCR text extracted")
    else:
        notes.append("No OCR text recovered; filename retained as evidence")
        text = f"[Image: {path.name}. No OCR text was recovered.]"
    capped, truncated = _cap(text)
    return ExtractedFile(relative, "image", capped, notes=notes, char_count=len(text), truncated=truncated)


def _ocr_pdf_page(page: fitz.Page) -> str:
    try:
        pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
        image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        return _ocr_image(image)
    except Exception:
        return ""


def _ocr_image(image: Image.Image) -> str:
    try:
        import pytesseract

        return (pytesseract.image_to_string(image) or "").strip()
    except Exception:
        return ""


def _cell(value: object) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def _cap(text: str, limit: int | None = None) -> tuple[str, bool]:
    budget = MAX_CHARS_PER_FILE if limit is None else limit
    if len(text) <= budget:
        return text, False
    head = max(budget - 400, budget // 2)
    tail = 300 if budget > 800 else 0
    clipped = text[:head] + "\n\n[... truncated for model context ...]"
    if tail:
        clipped += "\n\n" + text[-tail:]
    return clipped, True
