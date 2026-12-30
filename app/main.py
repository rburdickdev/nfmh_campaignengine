"""Campaign Engine Specification Builder — Streamlit UI."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import LOG_LEVEL, OLLAMA_BASE_URL, OLLAMA_MODEL, OUTPUT_DIR
from app.jobs import job_running, read_status, result_docx_path, start_job
from app.logutil import configure_logging, get_logger
from app.ollama_client import list_models, ping

configure_logging()
logger = get_logger("campaignengine.ui")

st.set_page_config(
    page_title="Campaign Engine Specification Builder",
    page_icon="📄",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
<style>
    .stApp {
        background: radial-gradient(1200px 600px at 10% -10%, #1a2332 0%, #0b0f14 45%, #07090c 100%);
        color: #f3f5f7;
    }
    h1, h2, h3 { color: #f7f9fb !important; letter-spacing: -0.02em; }
    .block-container { padding-top: 1.5rem; padding-bottom: 3rem; max-width: 1100px; }
    .muted { color: #9aa3af; }
    .status-ok {
        display: inline-block;
        background: #143528;
        color: #3dd68c;
        border: 1px solid #1f5a3d;
        border-radius: 999px;
        padding: 0.25rem 0.85rem;
        font-size: 0.85rem;
        font-weight: 600;
    }
    .status-warn {
        display: inline-block;
        background: #3a2a12;
        color: #f0c36a;
        border: 1px solid #6a4e1d;
        border-radius: 999px;
        padding: 0.25rem 0.85rem;
        font-size: 0.85rem;
        font-weight: 600;
    }
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.upload-sec-prompt) {
        background: rgba(70, 120, 170, 0.14);
        border: 1px solid rgba(110, 160, 210, 0.32) !important;
        border-radius: 14px;
        padding: 0.35rem 0.35rem 0.15rem;
        margin-bottom: 0.85rem;
    }
    div[data-testid="stVerticalBlockBorderWrapper"]:has(.upload-sec-zip) {
        background: rgba(70, 145, 115, 0.13);
        border: 1px solid rgba(105, 175, 145, 0.30) !important;
        border-radius: 14px;
        padding: 0.35rem 0.35rem 0.15rem;
        margin-bottom: 0.85rem;
    }
</style>
""",
    unsafe_allow_html=True,
)


def _read_upload(upload) -> tuple[bytes | None, str | None]:
    if upload is None:
        return None, None
    return upload.getvalue(), upload.name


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


def _format_elapsed(seconds: float) -> str:
    total = max(int(seconds), 0)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    return f"{minutes}m {secs:02d}s"


def _elapsed_seconds(status: dict, *, end: datetime | None = None) -> float | None:
    if status.get("elapsed_seconds") is not None and end is None and status.get("state") != "running":
        try:
            return float(status["elapsed_seconds"])
        except (TypeError, ValueError):
            pass
    started = _parse_time(status.get("started_at"))
    if started is None:
        return None
    finished = end or _parse_time(status.get("finished_at")) or datetime.now(timezone.utc)
    return max((finished - started).total_seconds(), 0.0)


@st.fragment(run_every=2)
def _render_generation_progress() -> None:
    status = read_status()
    if job_running() and status:
        fraction = float(status.get("fraction") or 0.0)
        message = str(status.get("message") or "Working…")
        st.progress(min(max(fraction, 0.0), 1.0), text=message)
        return
    st.rerun()


@st.fragment(run_every=2)
def _render_generation_message() -> None:
    status = read_status()
    if job_running() and status:
        st.write(str(status.get("message") or "Working…"))


def _render_live_elapsed_timer(started_at: object) -> None:
    started = _parse_time(started_at)
    if started is None:
        st.caption("Elapsed time: unavailable")
        return
    started_ms = int(started.timestamp() * 1000)
    components.html(
        f"""
        <div id="elapsed-timer" style="
            font-family: 'Source Sans Pro', sans-serif;
            color: #9aa3af;
            font-size: 0.9rem;
            line-height: 1.4;
            margin: 0;
            padding: 0;
        ">Elapsed time: 0m 00s</div>
        <script>
          const started = {started_ms};
          function formatElapsed(totalSeconds) {{
            totalSeconds = Math.max(0, Math.floor(totalSeconds));
            const hours = Math.floor(totalSeconds / 3600);
            const minutes = Math.floor((totalSeconds % 3600) / 60);
            const seconds = totalSeconds % 60;
            const mm = String(minutes).padStart(2, "0");
            const ss = String(seconds).padStart(2, "0");
            if (hours > 0) {{
              return hours + "h " + mm + "m " + ss + "s";
            }}
            return minutes + "m " + ss + "s";
          }}
          function tick() {{
            const node = document.getElementById("elapsed-timer");
            if (!node) return;
            node.textContent = "Elapsed time: " + formatElapsed((Date.now() - started) / 1000);
          }}
          tick();
          setInterval(tick, 250);
        </script>
        """,
        height=28,
    )


st.title("Campaign Engine Specification Builder")
st.markdown(
    '<p class="muted">Upload a PDF prompt specification and a ZIP of process documents. '
    "The app reads the prompt, studies the process pack with your local Ollama model, "
    "and produces the Word document requested by the prompt. "
    "NatLog is treated as the existing system that tracks aired campaign spots; "
    "long NatLog manuals are used as current-state context rather than rebuilt feature-by-feature.</p>",
    unsafe_allow_html=True,
)

ok, status_text = ping()
models, models_note, live_list = list_models()
default_model = OLLAMA_MODEL if OLLAMA_MODEL in models else (models[0] if models else OLLAMA_MODEL)

with st.sidebar:
    st.header("Ollama")
    st.caption(f"Endpoint: `{OLLAMA_BASE_URL}`")
    if ok:
        st.markdown('<span class="status-ok">Ollama connected</span>', unsafe_allow_html=True)
    else:
        st.markdown('<span class="status-warn">Ollama offline</span>', unsafe_allow_html=True)
    st.caption(status_text)
    st.caption(models_note)
    if live_list:
        st.caption("Model list comes from the host Ollama instance (`/api/tags`, same inventory as `ollama list`).")
    else:
        st.caption("Using fallback `models.json` until Ollama is reachable.")
    selected_model = st.selectbox("Model", options=models, index=models.index(default_model) if default_model in models else 0)
    refresh = st.button("Refresh model list")
    if refresh:
        st.rerun()
    st.divider()
    st.markdown("**Watch progress**")
    st.caption(f"Log level: `{LOG_LEVEL}`")
    st.code("docker logs -f nfmh_campaignengine-campaign-engine-1", language="bash")
    st.divider()
    st.markdown("**How to run Ollama**")
    st.code("ollama serve\nollama list", language="bash")

with st.container(border=True):
    st.markdown('<div class="upload-sec-prompt"></div>', unsafe_allow_html=True)
    st.markdown("### Prompt specification")
    st.caption("PDF that describes the Word document to produce.")
    prompt_upload = st.file_uploader(
        "Choose prompt PDF",
        type=["pdf"],
        accept_multiple_files=False,
        label_visibility="collapsed",
        key="prompt_pdf",
    )

with st.container(border=True):
    st.markdown('<div class="upload-sec-zip"></div>', unsafe_allow_html=True)
    st.markdown("### Process documents")
    st.caption("ZIP containing the current-state process files (PDF, Word, Excel, PowerPoint, images).")
    zip_upload = st.file_uploader(
        "Choose process ZIP",
        type=["zip"],
        accept_multiple_files=False,
        label_visibility="collapsed",
        key="process_zip",
    )

prompt_bytes, prompt_name = _read_upload(prompt_upload)
zip_bytes, zip_name = _read_upload(zip_upload)

job_status = read_status()
running = job_running()
ready = bool(prompt_bytes and zip_bytes and selected_model) and not running
generate = st.button("Generate Word specification", type="primary", disabled=not ready)

if running:
    st.info("Generation is running in the background. You can leave this page open or refresh it; the job will keep going.")
elif not prompt_bytes or not zip_bytes:
    st.info("Provide both the prompt PDF and the process ZIP, then choose an Ollama model.")

if generate and prompt_bytes and zip_bytes and prompt_name and zip_name:
    if not ok:
        st.error("Ollama is not reachable from this app. Start `ollama serve` on the host and refresh.")
    else:
        started = start_job(prompt_bytes, prompt_name, zip_bytes, zip_name, selected_model)
        if started:
            logger.info("UI started background generation")
            st.rerun()
        else:
            st.warning("A generation job is already running.")

job_status = read_status()
running = job_running()
if running and job_status:
    _render_generation_progress()
    _render_live_elapsed_timer(job_status.get("started_at"))
    _render_generation_message()

if job_status and job_status.get("state") == "failed":
    st.error(f"Generation failed: {job_status.get('message')}")
    if job_status.get("error"):
        with st.expander("Failure details", expanded=False):
            st.code(str(job_status.get("error")))

docx_path = result_docx_path(job_status)
if job_status and job_status.get("state") == "complete" and docx_path is not None:
    st.success(f"Created **{job_status.get('title') or docx_path.name}**")
    elapsed = _elapsed_seconds(job_status)
    if elapsed is not None:
        st.caption(f"Total elapsed time: {_format_elapsed(elapsed)}")
    st.download_button(
        "Download Word document",
        data=docx_path.read_bytes(),
        file_name=docx_path.name,
        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        type="primary",
    )
    st.caption(f"Also saved on disk at `output/{docx_path.name}`")
    if job_status.get("warnings"):
        with st.expander("Generation notes", expanded=False):
            for warning in job_status["warnings"]:
                st.write(f"- {warning}")
    if job_status.get("prompt_text"):
        with st.expander("Prompt text extracted from the PDF", expanded=False):
            st.text(str(job_status.get("prompt_text")))
    if job_status.get("inventory"):
        with st.expander("Process document inventory", expanded=True):
            st.dataframe(job_status["inventory"], use_container_width=True, hide_index=True)
    st.caption(f"{job_status.get('section_count') or 0} specification sections written.")
elif not running:
    previous = sorted(
        (
            path
            for path in OUTPUT_DIR.glob("*.docx")
            if path.name != "smoke_test_specification.docx"
        ),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    if previous:
        latest = previous[0]
        st.caption(f"Latest saved specification: `output/{latest.name}`")
        st.download_button(
            "Download latest saved Word document",
            data=latest.read_bytes(),
            file_name=latest.name,
            mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
