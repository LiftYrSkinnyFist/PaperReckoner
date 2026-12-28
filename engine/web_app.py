#!/usr/bin/env python3
"""Local FastAPI web application and Playwright PDF exporter for PaperReckoner."""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import random
import re
import struct
import sys
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import markdown as md_lib
import uvicorn
import yaml
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

ENGINE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = ENGINE_DIR.parent
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

import matrix_engine as me  # noqa: E402

DEFAULT_DOMAIN = "caie_9702_p1"
STATIC_DIR = ENGINE_DIR / "static"
KATEX_DIR = STATIC_DIR / "katex"
IMAGE_PROTOCOL = 2
APP_BUILD = "20261225-img2"


def _get_template_anchor_lines(dom_profile: dict | None) -> list[str]:
    """Return closing word-count lines from declarative prompt_templates so untokened figures land above them."""
    if not isinstance(dom_profile, dict):
        return []
    pt = dom_profile.get("prompt_templates")
    variants = pt.get("variants") if isinstance(pt, dict) else None
    if not isinstance(variants, dict):
        return []
    anchors: list[str] = []
    for v in variants.values():
        if isinstance(v, dict):
            wc = str(v.get("word_count") or "").strip()
            if wc and wc not in anchors:
                anchors.append(wc)
    return anchors


def _finalize_md_images(
    text: str,
    token_map: dict[str, str],
    fallback_refs: list[str],
    anchor_lines: list[str],
) -> tuple[str, list[str]]:
    """Resolve pending:<tok> placeholders, place untokened fallback images above anchor_lines, and strip any unresolved pending: links."""
    out = str(text or "")
    for tok, rel_ref in (token_map or {}).items():
        if tok:
            out = out.replace(f"pending:{tok}", rel_ref)

    anchor_set = {str(a).strip() for a in (anchor_lines or []) if str(a).strip()}
    for rel_ref in (fallback_refs or []):
        if not rel_ref or rel_ref in out:
            continue
        img_md = f"![Question figure]({rel_ref})"
        if not out.strip():
            out = img_md
            continue
        lines = out.split("\n")
        insert_idx: int | None = None
        if anchor_set:
            for i, ln in enumerate(lines):
                if ln.strip() in anchor_set:
                    insert_idx = i
                    break
        if insert_idx is not None:
            before = "\n".join(lines[:insert_idx]).rstrip("\n")
            after = "\n".join(lines[insert_idx:]).lstrip("\n")
            out = f"{before}\n\n{img_md}\n\n{after}" if before else f"{img_md}\n\n{after}"
        else:
            out = f"{out.rstrip()}\n\n{img_md}"

    unresolved: list[str] = []

    def _strip_pending(match: re.Match[str]) -> str:
        tok_raw = match.group(1).strip()
        if tok_raw:
            unresolved.append(tok_raw)
        return ""

    out = re.sub(r"!\[[^\]]*\]\(pending:([^)]*)\)", _strip_pending, out)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    return out, unresolved


def list_available_domains() -> list[str]:
    """Discover valid domains under domains/ via domain_inspector (backward-compatible with all existing domains)."""
    import domain_inspector as di

    dirs, _ = di.discover_domain_dirs(PROJECT_ROOT / "domains")
    found: list[str] = []
    for p in dirs:
        if (p / "_cache" / "index.json").is_file() or (p / "DOMAIN.md").is_file() or (p / "schema.json").is_file():
            found.append(p.name)
    return found


def resolve_domain(domain: str | None = None) -> tuple[str, dict[str, Path]]:
    """Resolve and validate domain name and return (domain, domain_paths)."""
    avail = list_available_domains()
    if domain and domain.strip():
        dom = domain.strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]+", dom):
            raise HTTPException(status_code=400, detail=f"Invalid domain name: {dom}")
        dom_dir = PROJECT_ROOT / "domains" / dom
        if not (dom_dir / "bank").is_dir():
            raise HTTPException(status_code=404, detail=f"Unknown domain: {dom}")
    else:
        dom = DEFAULT_DOMAIN if DEFAULT_DOMAIN in avail else (avail[0] if avail else DEFAULT_DOMAIN)

    paths = me.get_domain_paths(dom)
    dom_dir = paths["domain"]
    paths["sets"] = dom_dir / "sets"
    paths["css"] = dom_dir / "exam_style.css"
    paths["syllabus"] = paths["cache"] / "syllabus_tree.json"
    paths["uploads"] = paths["cache"] / "uploads"
    return dom, paths


# === Markdown & Math Rendering ===

_UNI_SUB_MAP = str.maketrans("₀₁₂₃₄₅₆₇₈₉₊₋", "0123456789+-")
_UNI_SUP_MAP = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻", "0123456789+-")


def _unicode_sub_sup_to_html(html_str: str) -> str:
    """Convert Unicode sub/superscript runs outside HTML tags to <sub>/<sup>."""
    def _conv_text(seg: str) -> str:
        seg = re.sub(r"[₀₁₂₃₄₅₆₇₈₉₊₋]+", lambda m: f"<sub>{m.group(0).translate(_UNI_SUB_MAP)}</sub>", seg)
        seg = re.sub(r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]+", lambda m: f"<sup>{m.group(0).translate(_UNI_SUP_MAP)}</sup>", seg)
        return seg

    parts = re.split(r"(<[^>]+>)", html_str)
    return "".join(p if p.startswith("<") else _conv_text(p) for p in parts)


def _render_markdown_with_math(text: str) -> str:
    """Protect $...$, $$...$$, and escaped currency \\$, convert Markdown+tables, and restore safely."""
    stripped = text.strip()
    if stripped.startswith("<table") and stripped.endswith("</table>"):
        return _unicode_sub_sup_to_html(stripped.replace("\\$", "<span>&#36;</span>"))

    protected = stripped.replace("\\$", "@@ESC_DOLLAR@@")
    math_tokens: list[str] = []

    def _stash(match: re.Match[str]) -> str:
        idx = len(math_tokens)
        math_tokens.append(match.group(0))
        return f"@@MATH{idx}@@"

    protected = re.sub(r"\$\$.*?\$\$", _stash, protected, flags=re.DOTALL)
    protected = re.sub(r"\$[^$\n]+?\$", _stash, protected)

    rendered = _unicode_sub_sup_to_html(md_lib.markdown(protected, extensions=["tables"]))
    for idx, raw_math in enumerate(math_tokens):
        rendered = rendered.replace(f"@@MATH{idx}@@", html.escape(raw_math, quote=False))
    rendered = rendered.replace("@@ESC_DOLLAR@@", "<span>&#36;</span>")
    return rendered


def parse_question_full(qid: str, domain: str = DEFAULT_DOMAIN) -> tuple[dict, str, str]:
    """Return (yaml_meta, question_body, er_body) for a question ID."""
    _, paths = resolve_domain(domain)
    md_path = paths["bank"] / f"{qid}.md"
    if not md_path.is_file():
        raise KeyError(f"Question not found: {qid}")
    raw = md_path.read_text(encoding="utf-8")
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", raw, re.DOTALL)
    if not m:
        raise ValueError(f"Invalid YAML frontmatter in {qid}.md")
    meta = yaml.safe_load(m.group(1)) or {}
    parts = re.split(r"(?m)^##\s+Examiner's Report\s*$", m.group(2), maxsplit=1)
    q_body = parts[0].strip()
    er_body = parts[1].strip() if len(parts) > 1 else ""
    return meta, q_body, er_body


def _get_png_width_px(img_path: Path) -> int | None:
    """Read PNG pixel width from IHDR header without decoding the full image."""
    try:
        with img_path.open("rb") as f:
            hdr = f.read(24)
        if len(hdr) >= 24 and hdr[:8] == b"\x89PNG\r\n\x1a\n":
            w, _h = struct.unpack(">II", hdr[16:24])
            return int(w)
    except OSError:
        pass
    return None


def render_question(
    qid: str,
    number: int | str,
    img_prefix: str = "/assets/",
    *,
    domain: str = DEFAULT_DOMAIN,
    include_er: bool = False,
) -> dict:
    """Render a question to exam-grade HTML (ER strictly omitted unless include_er=True)."""
    _, paths = resolve_domain(domain)
    assets_dir = paths["assets"]
    meta, q_body, er_body = parse_question_full(qid, domain)
    # Normalize CRLF/double-CR and merge contiguous blockquote lines so > ... \n>\n> ... stays ONE box
    q_body = q_body.replace("\r\r\n", "\n").replace("\r\n", "\n").replace("\r", "\n")
    q_body = re.sub(r"\n{3,}", "\n\n", q_body)
    q_body = re.sub(r"(?m)(^>.*)(?:\n\s*\n)+(?=>)", r"\1\n", q_body)
    raw_paragraphs = [p.strip() for p in re.split(r"\n\s*\n", q_body) if p.strip()]
    paragraphs: list[str] = []
    for rp in raw_paragraphs:
        lines = [ln.strip() for ln in rp.splitlines() if ln.strip()]
        if len(lines) > 1 and all(re.match(r"^!\[[^\]]*\]\(\.\./assets/[^)]+\)$", ln) for ln in lines):
            paragraphs.extend(lines)
        else:
            paragraphs.append(rp)

    # Only treat A..D as options when they form a contiguous A, B, C, D block
    option_indices: set[int] = set()
    for i in range(len(paragraphs) - 3):
        if (
            re.match(r"^A\s+.+$", paragraphs[i], re.DOTALL)
            and re.match(r"^B\s+.+$", paragraphs[i + 1], re.DOTALL)
            and re.match(r"^C\s+.+$", paragraphs[i + 2], re.DOTALL)
            and re.match(r"^D\s+.+$", paragraphs[i + 3], re.DOTALL)
            and all(len(paragraphs[i + k].split()) < 80 for k in range(4))
        ):
            option_indices = {i, i + 1, i + 2, i + 3}
            break

    html_chunks: list[str] = []
    collected_opts: list[tuple[str, str]] = []

    def _flush_opts() -> None:
        if not collected_opts:
            return
        is_grid = len(collected_opts) == 4 and all(len(opt_txt) <= 25 for _, opt_txt in collected_opts)
        cls = "opts grid" if is_grid else "opts list"
        items_html = []
        for letter, opt_txt in collected_opts:
            opt_rendered = _render_markdown_with_math(opt_txt)
            opt_inner = re.sub(r"^<p>(.*)</p>$", r"\1", opt_rendered.strip(), flags=re.DOTALL)
            items_html.append(
                f'<li class="opt-item">'
                f'<span class="opt-letter">{html.escape(letter)}</span>'
                f'<span class="opt-content">{opt_inner}</span>'
                f"</li>"
            )
        html_chunks.append(f'<ol class="{cls}">{"".join(items_html)}</ol>')
        collected_opts.clear()

    for idx, p in enumerate(paragraphs):
        m_img = re.match(r"^!\[([^\]]*)\]\(\.\./assets/([^)]+)\)$", p)
        if m_img:
            _flush_opts()
            img_raw_name = m_img.group(2).replace("\\", "/").lstrip("/")
            img_name = html.escape(img_raw_name, quote=True)
            w_px = _get_png_width_px(assets_dir / img_raw_name)
            style_attr = f' style="max-width: min(100%, {round(w_px * 96 / 300)}px);"' if w_px else ""
            sub_lbl = ""
            if meta.get("format_type") == "structured":
                if img_raw_name.endswith("_stem.png"):
                    sub_lbl = '<div class="subpart-lbl">Shared Stem</div>'
                elif meta.get("part"):
                    sub_lbl = f'<div class="subpart-lbl">Part ({html.escape(str(meta.get("part")))})</div>'
            html_chunks.append(
                f'{sub_lbl}<figure><img src="{img_prefix}{img_name}" alt="{img_name}"{style_attr}></figure>'
            )
            continue

        if idx in option_indices:
            m_opt = re.match(r"^([A-D])\s+(.+)$", p, re.DOTALL)
            if m_opt:
                collected_opts.append((m_opt.group(1), m_opt.group(2).strip()))
                continue

        _flush_opts()
        m_stmt = re.match(r"^(\d+)\.\s+(.+)$", p, re.DOTALL)
        if m_stmt:
            stmt_inner = _render_markdown_with_math(m_stmt.group(2).strip())
            stmt_inner = re.sub(r"^<p>(.*)</p>$", r"\1", stmt_inner.strip(), flags=re.DOTALL)
            html_chunks.append(f'<p class="stmt-item"><strong>{m_stmt.group(1)}.</strong> {stmt_inner}</p>')
        else:
            html_chunks.append(_render_markdown_with_math(p))

    _flush_opts()
    body_html = "".join(html_chunks)
    body_html = re.sub(
        r'src="\.\./assets/([^"]+)"',
        lambda m: f'src="{img_prefix}{m.group(1).replace(chr(92), "/").lstrip("/")}"',
        body_html,
    )
    body_html = re.sub(
        r'src="assets/([^"]+)"',
        lambda m: f'src="{img_prefix}{m.group(1).replace(chr(92), "/").lstrip("/")}"',
        body_html,
    )
    body_html = re.sub(r'<img\b[^>]*\bsrc="pending:[^"]*"[^>]*>', "", body_html, flags=re.IGNORECASE)
    body_html = re.sub(
        r"(<tr[^>]*>\s*)<td>(\s*[A-D]\s*)</td>",
        r'\1<td class="opt-cell">\2</td>',
        body_html,
    )

    q_html = (
        f'<div class="question" data-qid="{html.escape(qid)}">'
        f'<div class="qnum">{html.escape(str(number))}</div>'
        f'<div class="qbody">{body_html}'
        f'<div class="qsrc">{html.escape(qid)}</div>'
        f"</div></div>"
    )

    er_html = ""
    if include_er and er_body:
        er_paras = [p.strip() for p in re.split(r"\r?\n\s*\r?\n", er_body) if p.strip()]
        er_html = "".join(_render_markdown_with_math(ep) for ep in er_paras)

    return {"meta": meta, "html": q_html, "er_html": er_html}


def build_print_html(
    ids: list[str],
    include_appendix: bool,
    css_text: str | None = None,
    domain: str = DEFAULT_DOMAIN,
) -> str:
    """Build standalone printable A4 HTML document (for sets/ archive + Playwright PDF)."""
    dom, paths = resolve_domain(domain)
    css_path = paths["css"] if paths["css"].is_file() else (PROJECT_ROOT / "domains" / DEFAULT_DOMAIN / "exam_style.css")
    style_css = css_text if css_text and css_text.strip() else css_path.read_text(encoding="utf-8")

    dom_title = dom.upper()
    if paths["syllabus"].is_file():
        try:
            syl_meta = json.loads(paths["syllabus"].read_text(encoding="utf-8"))
            dom_title = str(syl_meta.get("syllabus") or dom_title)
        except Exception:
            pass

    katex_css_path = KATEX_DIR / "katex.min.css"
    katex_js_path = KATEX_DIR / "katex.min.js"
    katex_auto_path = KATEX_DIR / "auto-render.min.js"

    if katex_css_path.is_file() and katex_js_path.is_file() and katex_auto_path.is_file():
        katex_head = (
            f'<link rel="stylesheet" href="{katex_css_path.as_uri()}">\n'
            f'<script src="{katex_js_path.as_uri()}"></script>\n'
            f'<script src="{katex_auto_path.as_uri()}"></script>'
        )
    else:
        katex_head = (
            '<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css">\n'
            '<script src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js"></script>\n'
            '<script src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js"></script>'
        )

    rendered_items: list[tuple[int, str, dict]] = []
    questions_html: list[str] = []
    for idx, qid in enumerate(ids, start=1):
        res = render_question(qid, idx, img_prefix="../assets/", domain=dom, include_er=include_appendix)
        questions_html.append(res["html"])
        rendered_items.append((idx, qid, res))

    appendix_html = ""
    if include_appendix:
        key_rows: list[str] = []
        er_entries: list[str] = []
        for idx, qid, res in rendered_items:
            meta = res["meta"]
            ans = html.escape(str(meta.get("answer") or "-"))
            key_rows.append(
                f"<tr><td>{idx}</td><td><code>{html.escape(qid)}</code></td>"
                f"<td><strong>{ans}</strong></td></tr>"
            )
            if res["er_html"]:
                er_entries.append(
                    f'<div class="er-entry"><h3>Question {idx} ({html.escape(qid)})</h3>'
                    f'{res["er_html"]}</div>'
                )

        er_block = f"<h2>Examiner's Report Notes</h2>{''.join(er_entries)}" if er_entries else ""
        appendix_html = (
            '<section class="appendix">'
            "<h2>Answer Key and Examiner Notes</h2>"
            '<table class="key-table">'
            "<thead><tr><th>No.</th><th>Question ID</th><th>Answer</th></tr></thead>"
            f'<tbody>{"".join(key_rows)}</tbody></table>'
            f"{er_block}"
            "</section>"
        )

    date_label = dt.date.today().isoformat()
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
        f"<title>{html.escape(dom_title)} — Practice Set ({len(ids)} Questions)</title>\n"
        f"{katex_head}\n"
        f"<style>\n{style_css}\n</style>\n"
        "</head>\n<body>\n"
        '<div class="paper-header">'
        f"<h1>{html.escape(dom_title)} — Targeted Practice Set</h1>"
        f'<span class="paper-meta">{len(ids)} Questions | {date_label}</span>'
        "</div>\n"
        f'<main>{"".join(questions_html)}</main>\n'
        f"{appendix_html}\n"
        "<script>\n"
        "document.addEventListener('DOMContentLoaded', function() {\n"
        "  if (typeof renderMathInElement === 'function') {\n"
        "    renderMathInElement(document.body, {\n"
        "      delimiters: [\n"
        "        {left: '$$', right: '$$', display: true},\n"
        "        {left: '$', right: '$', display: false}\n"
        "      ],\n"
        "      throwOnError: false\n"
        "    });\n"
        "  }\n"
        "  document.body.dataset.ready = '1';\n"
        "});\n"
        "</script>\n</body>\n</html>\n"
    )


# === FastAPI App & Models ===

@asynccontextmanager
async def lifespan(_app: FastAPI):
    import threading

    for dom in list_available_domains() or [DEFAULT_DOMAIN]:
        if (PROJECT_ROOT / "domains" / dom / "bank").is_dir():
            if not me.get_domain_paths(dom)["index"].is_file():
                me.rebuild_index(dom)
            me.init_user_state(dom).close()
    me.init_saved_tags_db().close()
    threading.Thread(target=me._get_rapidocr, daemon=True).start()
    yield


app = FastAPI(title="PaperReckoner", lifespan=lifespan)
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class QueryRequest(BaseModel):
    domain: str | None = None
    mode: str = "mode1"
    seed: str | None = None
    syllabus: str | None = None
    paper_id: str | None = None
    paper: str | None = None
    q_num: int | None = None
    primary_only: bool = False
    bookmarked_only: bool = False
    attempt_filter: str = "unseen_first"
    include_tmua: str | None = None
    overlays: list[str] | None = None
    sort: str = "default"
    count: int = 10
    format: str | None = None
    year: str | None = None
    series: str | list[str] | None = None
    facets: dict[str, str | list[str]] | None = None


class PaperQuestionsRequest(BaseModel):
    domain: str | None = None
    paper_id: str


class BookmarkToggleRequest(BaseModel):
    domain: str | None = None
    qid: str


class BookmarkNoteRequest(BaseModel):
    domain: str | None = None
    qid: str
    note: str = ""


class SavedTagCreateRequest(BaseModel):
    name: str


class SavedTagPatchRequest(BaseModel):
    name: str | None = None
    pinned: bool | None = None


class SavedItemTagRequest(BaseModel):
    domain: str
    qid: str
    tag_id: int | None = None
    tag_name: str | None = None
    action: str = "add"


class SavedBatchRequest(BaseModel):
    action: str
    targets: list[dict]
    tag_id: int | None = None
    tag_name: str | None = None


class QuestionMetaPatchRequest(BaseModel):
    domain: str
    qid: str
    primary_syllabus: str | None = None
    secondary_syllabus: list[str] | None = None
    answer: str | None = None
    out_of_spec: bool | None = None
    source: str | None = None
    topic: str | None = None
    body_md: str | None = None
    ms_md: str | None = None
    er_md: str | None = None


class ExportPdfRequest(BaseModel):
    domain: str | None = None
    ids: list[str] = []
    items: list[dict] | None = None
    include_appendix: bool = True
    include_notes: bool = False
    custom_css: str | None = None


class GradeRequest(BaseModel):
    domain: str | None = None
    answers: dict[str, str]
    item_domains: dict[str, str] | None = None
    duration_sec: int = 0
    session_id: str = ""


class PracticeSessionRequest(BaseModel):
    domain: str | None = None
    qids: list[str] = []
    items: list[dict] | None = None
    choicesMap: dict[str, int] = {}
    extMap: dict[str, bool] = {}
    time_limit_min: int = 0
    auto_submit: bool = True


class PresentCheckRequest(BaseModel):
    domain: str | None = None
    qid: str
    choice: str | None = None


class MarkRequest(BaseModel):
    domain: str | None = None
    qid: str
    passed: bool


class SyncRequest(BaseModel):
    domain: str | None = None
    wrong: list[str] = []
    correct: list[str] = []


@app.get("/")
def serve_index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/practice")
def serve_practice():
    return FileResponse(STATIC_DIR / "practice.html")


@app.get("/present")
def serve_present():
    return FileResponse(STATIC_DIR / "present.html")


SERIES_DISPLAY_LABELS = {
    "nsaa_s1": "NSAA",
    "engaa_s1": "ENGAA",
    "bmat_s2": "BMAT",
    "imat": "IMAT",
    "ecaa": "ECAA",
    "ipc_online": "IPC",
    "spc_online": "SPC",
    "bpho_r0": "Round 0",
}


def _build_series_options(series_values: list[str], questions: list[dict]) -> list[dict]:
    opts: list[dict] = []
    for sv in series_values:
        label = SERIES_DISPLAY_LABELS.get(sv, sv.upper().replace("_", " "))
        cnt = sum(1 for q in questions if me._matches_series(q, sv))
        opts.append({"key": sv, "label": label, "count": cnt})
    return opts


def _derive_domain_category_and_short_label(dom: str, raw_label: str, profile: dict | None) -> tuple[str, str]:
    """Derive a clean category name and concise short_label without hardcoded domain lists."""
    import re

    p = profile or {}
    has_proto = bool(p.get("has_protocol_file"))
    proto_cat = str(p.get("category") or "").strip()
    proto_disp = str(p.get("display_name") or "").strip()

    # 1. Category
    low_dom = dom.lower()
    low_cat = proto_cat.lower()
    if low_cat in ("admissions", "admissions_mcq") or low_dom.startswith("esat_") or low_dom == "tmua":
        category = "Admissions"
    elif low_dom.startswith("caie_06"):
        category = "CAIE IGCSE"
    elif low_dom.startswith("caie_97"):
        category = "CAIE A-Level"
    elif low_dom.startswith("bpho") or "olympiad" in low_dom or low_dom == "physics_bowl":
        category = "Olympiad"
    elif has_proto and proto_cat and low_cat not in ("mcq", "structured", "mixed", "demo_mcq", "demo"):
        category = proto_cat.replace("_", " ")
    elif low_cat in ("demo_mcq", "demo"):
        category = "Custom"
    else:
        category = "Custom"

    # 2. Short label
    def _clean_parens(txt: str) -> str:
        t = re.sub(r"\s*\(\s*\d{4}\s*[-–]\s*\d{4}\s*\)", "", txt).strip()
        t = re.sub(r"\s*\(\s*\d{4}\s*\)$", "", t).strip()
        t = re.sub(r"\s+", " ", t).strip()
        return t

    def _humanize_slug(slug: str) -> str:
        acronyms = {"caie": "CAIE", "igcse": "IGCSE", "esat": "ESAT", "tmua": "TMUA", "bpho": "BPhO", "mcq": "MCQ", "ielts": "IELTS"}
        out = []
        for tok in slug.split("_"):
            tl = tok.lower()
            if tl in acronyms:
                out.append(acronyms[tl])
            elif re.fullmatch(r"p\d+", tl):
                out.append(tl.upper())
            else:
                out.append(tok.capitalize())
        return " ".join(out)

    short_label = ""
    if has_proto and proto_disp and proto_disp != dom:
        short_label = _clean_parens(proto_disp)
    else:
        m = re.match(rf"^{re.escape(dom)}\s*\((.*)\)\s*$", str(raw_label or "").strip())
        inner = m.group(1).strip() if m else ""
        if inner and not re.fullmatch(r"\d{4}", inner) and inner.lower() != dom.lower():
            cleaned = _clean_parens(inner)
            cleaned = re.sub(r"\bOlympiad Archetypes\b", "", cleaned, flags=re.I)
            cleaned = re.sub(r"\bContent Specification\b", "", cleaned, flags=re.I)
            cleaned = re.sub(r"\bPaper\s+(\d+)\b", r"P\1", cleaned, flags=re.I)
            cleaned = re.sub(r"\bMathematics\s+1\s*&\s*2\b", "Mathematics", cleaned, flags=re.I)
            cleaned = re.sub(r"^(?:CAIE|IGCSE)\s+(?:IGCSE\s+)?", "", cleaned, flags=re.I)
            cleaned = re.sub(r"\s+", " ", cleaned).strip()
            # Ensure CAIE/paper token clarity
            pm = re.search(r"_p(\d+)$", low_dom)
            if pm and not re.search(rf"\bP{pm.group(1)}\b", cleaned, flags=re.I):
                cleaned = f"{cleaned} P{pm.group(1)}"
            if cleaned:
                short_label = cleaned
        if not short_label:
            short_label = _humanize_slug(dom)

    return category, short_label


def _get_domain_info_obj(dom: str) -> dict:
    _, paths = resolve_domain(dom)
    label = dom
    series_values: list[str] = []
    format_type = "mcq"
    skip_syllabus = False
    if paths["syllabus"].is_file():
        try:
            syl = json.loads(paths["syllabus"].read_text(encoding="utf-8"))
            if syl.get("syllabus"):
                label = f"{dom} ({syl['syllabus']})"
        except Exception:
            pass
    if paths["schema"].is_file():
        try:
            sch = json.loads(paths["schema"].read_text(encoding="utf-8"))
            series_values = sch.get("series_values") or []
            format_type = sch.get("format_type") or "mcq"
            skip_syllabus = bool(sch.get("skip_syllabus"))
        except Exception:
            pass
    years: list[str] = []
    papers: list[str] = []
    series_found: list[str] = []
    if format_type == "structured" and paths["index"].is_file():
        idx = me.load_index(dom)
        years = sorted({str(q["year"]) for q in idx.get("questions", []) if q.get("year")}, reverse=True)
        papers = sorted({str(q["paper"]) for q in idx.get("questions", []) if q.get("paper")})
        series_found = sorted({str(q["series"]) for q in idx.get("questions", []) if q.get("series")})
    series_vals = series_values or series_found
    series_options: list[dict] = []
    if series_vals and paths["index"].is_file():
        idx_qs = me.load_index(dom).get("questions", [])
        series_options = _build_series_options(series_vals, idx_qs)
    import domain_inspector as di

    profile = di.load_cached_profile(dom, domains_root=PROJECT_ROOT / "domains")
    cur_fp = di.compute_domain_fingerprint(paths["domain"])
    if profile is None or profile.get("fingerprint") != cur_fp:
        try:
            profile = di.inspect_domain(dom, domains_root=PROJECT_ROOT / "domains", write_cache=True)
        except Exception:
            profile = None
    profile_summary = None
    if profile is not None:
        profile_summary = {
            "domain_id": profile.get("domain_id", dom),
            "display_name": profile.get("display_name", label),
            "category": profile.get("category", format_type),
            "grading_mode": profile.get("grading_mode", format_type),
            "effective_render_mode": profile.get("effective_render_mode", "vector_pdf"),
            "source_field": profile.get("source_field", "series"),
            "question_count": profile.get("question_count", 0),
            "capabilities": profile.get("capabilities", {}),
            "facets": profile.get("facets", []),
            "sorted_sources": profile.get("sorted_sources", []),
            "overlays": profile.get("overlays", []),
            "controls": profile.get("controls", {}),
            "presets": profile.get("presets", []),
            "prompt_templates": profile.get("prompt_templates"),
            "syllabus_map": profile.get("syllabus_map"),
            "source_filter": profile.get("source_filter"),
            "has_protocol_file": bool(profile.get("has_protocol_file")),
            "has_schema_file": bool(profile.get("has_schema_file")),
        }

    category, short_label = _derive_domain_category_and_short_label(dom, label, profile_summary)
    question_count = int((profile_summary or {}).get("question_count") or 0)

    return {
        "id": dom,
        "label": label,
        "short_label": short_label,
        "category": category,
        "question_count": question_count,
        "format_type": format_type,
        "skip_syllabus": skip_syllabus,
        "series_values": series_vals,
        "series_options": series_options,
        "years": years,
        "papers": papers,
        "profile": profile_summary,
    }


DOMAIN_PREFS_PATH = PROJECT_ROOT / "user_data" / "domain_prefs.json"


def _normalize_domain_prefs(raw: dict | None) -> dict:
    data = raw if isinstance(raw, dict) else {}
    groups_out: list[str] = []
    seen_groups: set[str] = set()
    for g in data.get("groups") or []:
        name = str(g or "").strip()
        if not name or name.lower() == "uncategorized":
            continue
        if name not in seen_groups:
            seen_groups.add(name)
            groups_out.append(name)
    domains_out: dict[str, dict[str, str]] = {}
    raw_doms = data.get("domains") if isinstance(data.get("domains"), dict) else {}
    for dom_id, entry in raw_doms.items():
        dk = str(dom_id or "").strip()
        if not dk or not isinstance(entry, dict):
            continue
        grp = str(entry.get("group") or "").strip()
        if grp and grp not in seen_groups:
            grp = ""
        alias = str(entry.get("alias") or "").strip()
        if grp or alias:
            domains_out[dk] = {"group": grp, "alias": alias}
    return {"groups": groups_out, "domains": domains_out}


def _load_domain_prefs() -> dict:
    if not DOMAIN_PREFS_PATH.is_file():
        return {"groups": [], "domains": {}}
    try:
        raw = json.loads(DOMAIN_PREFS_PATH.read_text(encoding="utf-8"))
        return _normalize_domain_prefs(raw)
    except Exception:
        return {"groups": [], "domains": {}}


def _save_domain_prefs(raw: dict) -> dict:
    import os
    import tempfile

    norm = _normalize_domain_prefs(raw)
    DOMAIN_PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix="domain_prefs_", suffix=".tmp", dir=str(DOMAIN_PREFS_PATH.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(norm, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, DOMAIN_PREFS_PATH)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    return norm


@app.get("/api/domains/prefs")
def api_get_domain_prefs():
    return _load_domain_prefs()


@app.put("/api/domains/prefs")
async def api_put_domain_prefs(request: Request):
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON: {exc}")
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Payload must be a JSON object")
    saved = _save_domain_prefs(body)
    return saved


@app.get("/api/build")
def api_build():
    """Return running backend build marker so stale server processes are detected by the UI."""
    return {"build": APP_BUILD, "image_protocol": IMAGE_PROTOCOL}


@app.get("/api/domains")
def api_domains():
    domains = list_available_domains()
    default_dom = DEFAULT_DOMAIN if DEFAULT_DOMAIN in domains else (domains[0] if domains else "")
    items = [_get_domain_info_obj(dom) for dom in domains]
    return {"default": default_dom, "domains": domains, "items": items, "prefs": _load_domain_prefs()}


def _read_er_md_text(domain_dir: Path, meta: dict) -> str:
    """Safely read optional relative er_md file inside domain_dir."""
    ref = str(meta.get("er_md") or "").strip()
    if not ref:
        return ""
    rel = ref[3:] if ref.startswith("../assets/") else ref
    try:
        import domain_inspector as di

        target = di.safe_resolve_domain_path(domain_dir, rel)
        if target.is_file():
            return target.read_text(encoding="utf-8", errors="ignore").strip()
    except Exception:
        pass
    return ""


def _read_ms_md_text(domain_dir: Path, meta: dict) -> str:
    """Safely read optional relative ms_md file inside domain_dir."""
    ref = str(meta.get("ms_md") or "").strip()
    if not ref:
        return ""
    rel = ref[3:] if ref.startswith("../assets/") else ref
    try:
        import domain_inspector as di

        target = di.safe_resolve_domain_path(domain_dir, rel)
        if target.is_file():
            return target.read_text(encoding="utf-8", errors="ignore").strip()
    except Exception:
        pass
    return ""


@app.post("/api/domains/{domain}/questions")
async def api_create_domain_question(
    domain: str,
    request: Request,
):
    """Create a new question item in a markdown-mode domain (with optional er_md text & image uploads)."""
    import domain_inspector as di
    import yaml as _yaml

    if not di.is_valid_domain_slug(domain):
        raise HTTPException(status_code=400, detail=f"Invalid domain slug: {domain!r}")
    domains_root = PROJECT_ROOT / "domains"
    dom_dir = di.safe_resolve_domain_path(domains_root, domain)
    if not dom_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Domain not found: {domain}")
    profile = di.load_cached_profile(domain) or di.inspect_domain(domain, write_cache=False)
    is_md_mode = (
        str(profile.get("effective_render_mode") or "").lower() == "markdown"
        or bool(profile.get("has_protocol_file"))
    )
    if not is_md_mode:
        raise HTTPException(status_code=400, detail="Quick add is only available for markdown-mode domains.")

    ctype = (request.headers.get("content-type") or "").lower()
    raw_id = ""
    source = ""
    primary_syllabus = ""
    body_md = ""
    er_text = ""
    overwrite = False
    facets_in: dict[str, Any] = {}
    q_images: list[tuple[str, bytes]] = []
    er_images: list[tuple[str, bytes]] = []

    if "multipart/form-data" in ctype:
        form = await request.form()
        raw_id = str(form.get("id") or "").strip()
        source = str(form.get("source") or "").strip().lower()
        primary_syllabus = str(form.get("primary_syllabus") or "").strip()
        body_md = str(form.get("body_md") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        er_text = str(form.get("er_text") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        overwrite = str(form.get("overwrite") or "").lower() in {"1", "true", "yes"}
        facets_raw = str(form.get("facets_json") or "").strip()
        if facets_raw:
            try:
                parsed_f = json.loads(facets_raw)
                if isinstance(parsed_f, dict):
                    facets_in = parsed_f
            except Exception:
                pass
        for field_name, bucket in (("q_image", q_images), ("q_images", q_images), ("er_image", er_images), ("er_images", er_images)):
            for up in form.getlist(field_name):
                if hasattr(up, "read") and getattr(up, "filename", ""):
                    data = await up.read()
                    if data:
                        bucket.append((str(up.filename), data))
    else:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON body.")
        raw_id = str(payload.get("id") or "").strip()
        source = str(payload.get("source") or "").strip().lower()
        primary_syllabus = str(payload.get("primary_syllabus") or "").strip()
        body_md = str(payload.get("body_md") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        er_text = str(payload.get("er_text") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        overwrite = bool(payload.get("overwrite", False))
        if isinstance(payload.get("facets"), dict):
            facets_in = payload["facets"]

    if not body_md and not q_images:
        raise HTTPException(status_code=400, detail="Question prompt or chart image is required.")

    bank_dir = di.safe_resolve_domain_path(dom_dir, "bank")
    bank_dir.mkdir(parents=True, exist_ok=True)

    if raw_id:
        qid = re.sub(r"[^a-zA-Z0-9_-]+", "_", raw_id).strip("_").lower()
        if not qid:
            raise HTTPException(status_code=400, detail="Invalid question id.")
    else:
        prefix_parts = []
        t_val = str(facets_in.get("task") or "").strip().lower()
        if t_val == "task 1":
            prefix_parts.append("t1")
        elif t_val == "task 2":
            prefix_parts.append("t2")
        else:
            prefix_parts.append("q")
        slug_src = str(facets_in.get("question_type") or facets_in.get("topic") or "item").lower()
        slug = re.sub(r"[^a-z0-9]+", "_", slug_src).strip("_")[:20] or "item"
        prefix_parts.append(slug)
        base_id = "_".join(prefix_parts)
        n = 1
        while (bank_dir / f"{base_id}_{n:03d}.md").exists():
            n += 1
        qid = f"{base_id}_{n:03d}"

    md_path = di.safe_resolve_domain_path(dom_dir, f"bank/{qid}.md")
    if md_path.exists() and not overwrite:
        raise HTTPException(status_code=409, detail=f"Question ID already exists: {qid}")

    allowed_exts = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"}
    saved_q_imgs: list[str] = []
    q_token_map: dict[str, str] = {}
    q_tokens_in: list[str] = []
    if "multipart/form-data" in ctype:
        try:
            q_tokens_in = json.loads(str(form.get("q_image_tokens_json") or "[]"))
        except Exception:
            q_tokens_in = []
    if q_images:
        qc_dir = di.safe_resolve_domain_path(dom_dir, "assets/figures")
        qc_dir.mkdir(parents=True, exist_ok=True)
        for idx, (fname, data) in enumerate(q_images, start=1):
            ext = Path(fname).suffix.lower()
            if ext not in allowed_exts:
                ext = ".png"
            out_name = _next_unique_asset_name(qc_dir, qid, ext)
            out_file = di.safe_resolve_domain_path(dom_dir, f"assets/figures/{out_name}")
            out_file.write_bytes(data)
            rel_ref = f"../assets/figures/{out_name}"
            saved_q_imgs.append(rel_ref)
            if idx - 1 < len(q_tokens_in) and q_tokens_in[idx - 1]:
                q_token_map[str(q_tokens_in[idx - 1])] = rel_ref

    saved_er_imgs: list[str] = []
    er_token_map: dict[str, str] = {}
    er_tokens_in: list[str] = []
    if "multipart/form-data" in ctype:
        try:
            er_tokens_in = json.loads(str(form.get("er_image_tokens_json") or "[]"))
        except Exception:
            er_tokens_in = []
    saved_er_imgs_inline_refs: dict[str, str] = {}
    if er_images:
        ec_dir = di.safe_resolve_domain_path(dom_dir, "assets/er_crops")
        ec_dir.mkdir(parents=True, exist_ok=True)
        for idx, (fname, data) in enumerate(er_images, start=1):
            ext = Path(fname).suffix.lower()
            if ext not in allowed_exts:
                ext = ".png"
            out_name = _next_unique_asset_name(ec_dir, qid, ext)
            out_file = di.safe_resolve_domain_path(dom_dir, f"assets/er_crops/{out_name}")
            out_file.write_bytes(data)
            er_rel_meta = f"assets/er_crops/{out_name}"
            er_rel_md = f"../assets/er_crops/{out_name}"
            saved_er_imgs.append(er_rel_meta)
            saved_er_imgs_inline_refs[er_rel_meta] = er_rel_md
            if idx - 1 < len(er_tokens_in) and er_tokens_in[idx - 1]:
                er_token_map[str(er_tokens_in[idx - 1])] = er_rel_md

    meta_out: dict[str, Any] = {"id": qid}
    if source:
        meta_out["source"] = source
    for fk, fv in facets_in.items():
        k = str(fk).strip()
        if not k or k in {"id", "er_md", "er_crops", "primary_syllabus", "syllabus"}:
            continue
        if isinstance(fv, str):
            val = fv.strip()
            if val:
                meta_out[k] = val
        elif fv is not None:
            meta_out[k] = fv
    if primary_syllabus:
        meta_out["primary_syllabus"] = primary_syllabus
        meta_out["syllabus"] = [primary_syllabus]

    final_er_text, unresolved_er = _finalize_md_images(er_text, er_token_map, [], [])
    if final_er_text:
        er_md_dir = di.safe_resolve_domain_path(dom_dir, "assets/er_md")
        er_md_dir.mkdir(parents=True, exist_ok=True)
        er_md_rel = f"assets/er_md/{qid}.md"
        er_md_path = di.safe_resolve_domain_path(dom_dir, er_md_rel)
        er_md_path.write_text(final_er_text.strip() + "\n", encoding="utf-8", newline="\n")
        meta_out["er_md"] = er_md_rel

    non_inline_er_imgs = [
        rel_meta
        for rel_meta in saved_er_imgs
        if saved_er_imgs_inline_refs.get(rel_meta, "") not in final_er_text
    ]
    if non_inline_er_imgs:
        meta_out["er_crops"] = non_inline_er_imgs

    anchor_lines = _get_template_anchor_lines(profile)
    fallback_q_imgs = [
        rel_img
        for rel_img in saved_q_imgs
        if not any(mapped == rel_img and f"pending:{tok}" in body_md for tok, mapped in q_token_map.items())
    ]
    final_body, unresolved_body = _finalize_md_images(body_md, q_token_map, fallback_q_imgs, anchor_lines)
    unresolved_tokens = unresolved_body + unresolved_er

    fm_yaml = _yaml.safe_dump(meta_out, sort_keys=False, allow_unicode=True).strip()
    md_path.write_text(f"---\n{fm_yaml}\n---\n\n{final_body}\n", encoding="utf-8", newline="\n")

    # Immediately rebuild index & cached profile so the new question is live
    new_profile = di.ensure_domain_ready(domain, force_rebuild=True)
    return {
        "ok": True,
        "image_protocol": IMAGE_PROTOCOL,
        "unresolved_tokens": unresolved_tokens,
        "domain": domain,
        "id": qid,
        "path": f"bank/{qid}.md",
        "has_er": bool(final_er_text or non_inline_er_imgs),
        "er_md": meta_out.get("er_md"),
        "er_crops": meta_out.get("er_crops") or [],
        "q_images": saved_q_imgs,
        "question_count": new_profile.get("question_count"),
    }


@app.post("/api/domains/rescan")
def api_domains_rescan():
    """Scan domains/ for newly added or stale folders, refresh caches/indexes, and return updated domain list."""
    import domain_inspector as di

    domains_root = PROJECT_ROOT / "domains"
    dirs, warnings = di.discover_domain_dirs(domains_root)
    refreshed: list[str] = []
    valid_domains: list[str] = []
    for p in dirs:
        dom = p.name
        try:
            cached = di.load_cached_profile(dom, domains_root=domains_root)
            cur_fp = di.compute_domain_fingerprint(p)
            needs_refresh = (
                cached is None
                or cached.get("fingerprint") != cur_fp
                or not (p / "_cache" / "index.json").is_file()
                or not (p / "_cache" / "locate.sqlite").is_file()
            )
            di.ensure_domain_ready(dom, domains_root=domains_root)
            if needs_refresh:
                refreshed.append(dom)
            valid_domains.append(dom)
        except Exception as exc:
            warnings.append(f"{dom}: {exc}")
    default_dom = DEFAULT_DOMAIN if DEFAULT_DOMAIN in valid_domains else (valid_domains[0] if valid_domains else "")
    items = [_get_domain_info_obj(dom) for dom in valid_domains]
    return {
        "default": default_dom,
        "domains": valid_domains,
        "items": items,
        "prefs": _load_domain_prefs(),
        "refreshed": refreshed,
        "warnings": warnings,
    }


@app.get("/api/domain_info")
def api_domain_info(domain: str | None = None):
    dom, _ = resolve_domain(domain)
    return _get_domain_info_obj(dom)


@app.get("/exam_style.css")
def serve_exam_css(domain: str | None = None):
    _, paths = resolve_domain(domain)
    fallback_css = PROJECT_ROOT / "domains" / DEFAULT_DOMAIN / "exam_style.css"
    if paths["css"].is_file():
        return FileResponse(paths["css"], media_type="text/css")
    if fallback_css.is_file():
        return FileResponse(fallback_css, media_type="text/css")
    return Response(content="", media_type="text/css")


NOTE_ASSETS_ROOT = PROJECT_ROOT / "user_data" / "note_assets"
NOTE_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg"}
NOTE_IMAGE_MAX_BYTES = 10 * 1024 * 1024  # 10 MB


def _sanitize_svg_bytes(raw: bytes) -> bytes:
    """Validate XML root <svg> and strip script/foreignObject/on*/javascript: constructs."""
    import xml.etree.ElementTree as ET

    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid SVG XML: {exc}") from exc

    def _local_tag(tag: str) -> str:
        return tag.rsplit("}", 1)[-1].lower() if "}" in tag else tag.lower()

    if _local_tag(root.tag) != "svg":
        raise ValueError("SVG root element must be <svg>.")

    blocked_tags = {"script", "foreignobject"}

    def _clean(elem: ET.Element) -> None:
        # Remove disallowed child elements
        for child in list(elem):
            if _local_tag(child.tag) in blocked_tags:
                elem.remove(child)
            else:
                _clean(child)
        # Strip event handlers and javascript: URIs
        for attr in list(elem.attrib.keys()):
            attr_local = _local_tag(attr)
            val = elem.attrib.get(attr) or ""
            if attr_local.startswith("on"):
                del elem.attrib[attr]
            elif "javascript:" in val.lower().replace(" ", "").replace("\t", "").replace("\n", ""):
                del elem.attrib[attr]

    _clean(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


@app.post("/api/notes/assets/upload")
async def api_upload_note_asset(domain: str = Form(...), file: UploadFile = File(...)):
    import hashlib
    import io
    import domain_inspector as di
    from PIL import Image

    dom = domain.strip()
    if not di.is_valid_domain_slug(dom):
        raise HTTPException(status_code=400, detail="Invalid domain slug.")

    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty file.")
    if len(raw) > NOTE_IMAGE_MAX_BYTES:
        raise HTTPException(status_code=413, detail="Image exceeds 10 MB limit.")

    orig_name = file.filename or "image.png"
    ext = Path(orig_name).suffix.lower()
    if ext not in NOTE_IMAGE_EXTS:
        # Infer from content-type if missing
        ct = (file.content_type or "").lower()
        ct_map = {
            "image/png": ".png",
            "image/jpeg": ".jpg",
            "image/webp": ".webp",
            "image/gif": ".gif",
            "image/svg+xml": ".svg",
        }
        ext = ct_map.get(ct, "")
    if ext not in NOTE_IMAGE_EXTS:
        raise HTTPException(status_code=400, detail=f"Unsupported image format: {ext or file.content_type}")

    if ext == ".svg":
        try:
            payload = _sanitize_svg_bytes(raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    else:
        try:
            with Image.open(io.BytesIO(raw)) as img:
                img.verify()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Corrupt or invalid raster image.") from exc
        payload = raw

    sha16 = hashlib.sha256(payload).hexdigest()[:16]
    fname = f"{sha16}{ext}"
    target_dir = NOTE_ASSETS_ROOT / dom
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = di.safe_resolve_domain_path(target_dir, fname)
    if not target_path.is_file():
        target_path.write_bytes(payload)

    url = f"/api/notes/assets/{dom}/{fname}"
    return {"filename": fname, "url": url, "markdown": f"![{fname}]({url})"}


@app.get("/api/notes/assets/{domain}/{filename}")
def serve_note_asset(domain: str, filename: str):
    import domain_inspector as di
    import mimetypes

    if not di.is_valid_domain_slug(domain):
        raise HTTPException(status_code=400, detail="Invalid domain slug.")
    target_dir = NOTE_ASSETS_ROOT / domain
    try:
        f = di.safe_resolve_domain_path(target_dir, filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid filename.") from exc
    if not f.is_file():
        raise HTTPException(status_code=404, detail="Note asset not found.")
    ext = f.suffix.lower()
    headers = {"Cache-Control": "public, max-age=31536000, immutable"}
    if ext == ".svg":
        headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'"
        return FileResponse(f, media_type="image/svg+xml", headers=headers)
    media_type = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
    return FileResponse(f, media_type=media_type, headers=headers)


@app.get("/assets/{domain}/{filename:path}")
def serve_domain_asset(domain: str, filename: str):
    import domain_inspector as di

    _, paths = resolve_domain(domain)
    try:
        f = di.safe_resolve_domain_path(paths["assets"], filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid filename.") from exc
    if not f.is_file():
        raise HTTPException(status_code=404, detail="Asset not found.")
    return FileResponse(f)


@app.get("/assets/{filename:path}")
def serve_legacy_asset(filename: str, domain: str | None = None):
    return serve_domain_asset(resolve_domain(domain)[0], filename)


@app.get("/sets/{domain}/{filename}")
def serve_domain_set(domain: str, filename: str):
    _, paths = resolve_domain(domain)
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="Invalid filename.")
    f = paths["sets"] / filename
    if not f.is_file():
        raise HTTPException(status_code=404, detail="Set file not found.")
    return FileResponse(f)


@app.get("/sets/{filename}")
def serve_legacy_set(filename: str, domain: str | None = None):
    return serve_domain_set(resolve_domain(domain)[0], filename)


def _normalize_include_tmua(val: str | None) -> set[str]:
    v = (val or "").strip().lower()
    if v == "p1":
        return {"paper_1"}
    if v == "p2":
        return {"paper_2"}
    if v in ("both", "p1,p2", "p2,p1"):
        return {"paper_1", "paper_2"}
    return set()


def _tmua_virtual_matches_syl(q: dict, syl: str | None, primary_only: bool) -> tuple[bool, int]:
    if not syl:
        return True, 0
    if syl == "TMUA":
        return True, 0
    if syl == "TMUA.P1":
        return q.get("series") == "paper_1", 0
    if syl == "TMUA.P2":
        return q.get("series") == "paper_2", 0
    q_syl = q.get("syllabus") or []
    m_idx = next((i for i, c in enumerate(q_syl) if c == syl or c.startswith(syl + ".")), None)
    if m_idx is None or (primary_only and m_idx != 0):
        return False, 1
    return True, (0 if m_idx == 0 else 1)


def _resolve_active_overlays(dom: str, overlays_param: str | list[str] | None = None, include_tmua: str | None = None) -> list[dict]:
    """Resolve active declarative cross-domain overlays from profile.overlays."""
    import domain_inspector as di

    prof = di.load_cached_profile(dom, domains_root=PROJECT_ROOT / "domains") or {}
    declared = [ov for ov in (prof.get("overlays") or []) if isinstance(ov, dict) and ov.get("available")]
    if not declared:
        return []
    selected_ids: set[str] = set()
    if isinstance(overlays_param, list):
        selected_ids.update(str(x).strip() for x in overlays_param if str(x).strip())
    elif isinstance(overlays_param, str) and overlays_param.strip():
        selected_ids.update(x.strip() for x in overlays_param.split(",") if x.strip())
    if include_tmua:
        compat = _normalize_include_tmua(include_tmua)
        if "paper_1" in compat:
            selected_ids.add("tmua_p1")
        if "paper_2" in compat:
            selected_ids.add("tmua_p2")
    if not selected_ids:
        return []
    return [ov for ov in declared if str(ov.get("id")) in selected_ids]


def _item_matches_overlay_filter(q: dict, ov_filter: dict) -> bool:
    for fk, fv in (ov_filter or {}).items():
        if fk == "series":
            if not me._matches_series(q, fv):
                return False
            continue
        raw_v = q.get(fk)
        if raw_v is None:
            return False
        targets = [str(x).strip().lower() for x in fv] if isinstance(fv, list) else [str(fv).strip().lower()]
        cands = {str(x).strip().lower() for x in raw_v} if isinstance(raw_v, list) else {str(raw_v).strip().lower()}
        if not (cands & set(targets)):
            return False
    return True


@app.get("/api/syllabus")
def api_syllabus(domain: str | None = None, include_tmua: str | None = None, overlays: str | None = None):
    dom, paths = resolve_domain(domain)
    if not paths["syllabus"].is_file():
        return {"topics": []}
    tree = json.loads(paths["syllabus"].read_text(encoding="utf-8"))
    active_ovs = _resolve_active_overlays(dom, overlays_param=overlays, include_tmua=include_tmua)
    if active_ovs:
        groups: dict[str, dict] = {}
        for ov in active_ovs:
            tid = str(ov.get("topic_id") or ov["id"])
            gtitle = str(ov.get("group_title") or "Virtual Overlay")
            gid = tid.split(".", 1)[0] if "." in tid else "OVERLAY"
            grp = groups.setdefault(gid, {"id": gid, "title": gtitle, "subtopics": []})
            grp["subtopics"].append(
                {
                    "id": tid,
                    "title": str(ov.get("label") or tid),
                    "description": f"Virtual overlay from {ov['domain']}",
                }
            )
        tree["topics"] = list(tree.get("topics") or []) + list(groups.values())
    return tree


def _get_domain_syllabus_items(dom: str) -> tuple[set[str], list[dict]]:
    _, paths = resolve_domain(dom)
    valid: set[str] = set()
    items: list[dict] = []
    if not paths["syllabus"].is_file():
        return valid, items
    tree = json.loads(paths["syllabus"].read_text(encoding="utf-8"))
    for t in tree.get("topics", []):
        tid = str(t.get("id") or "").strip()
        if tid:
            valid.add(tid)
            items.append({"code": tid, "title": str(t.get("title") or "").strip(), "level": 1})
        for sub in t.get("subtopics", []):
            sid = str(sub.get("id") or "").strip()
            if sid:
                valid.add(sid)
                items.append({"code": sid, "title": str(sub.get("title") or "").strip(), "level": 2})
            for out in sub.get("outcomes", []):
                oid = str(out.get("id") or "").strip()
                if oid:
                    valid.add(oid)
                    items.append({"code": oid, "title": str(out.get("text") or "").strip(), "level": 3})
    return valid, items


@app.get("/api/domain_schema")
def api_domain_schema(domain: str | None = None):
    dom, _ = resolve_domain(domain)
    sch = me.load_schema(dom)
    _, syl_items = _get_domain_syllabus_items(dom)
    fmt_type = str(sch.get("format_type") or "mcq")
    raw_ch = sch.get("choices")
    if isinstance(raw_ch, int):
        choices_count = raw_ch
    elif isinstance(raw_ch, (list, tuple)):
        choices_count = len(raw_ch)
    else:
        choices_count = 5 if (dom.startswith("esat_") or dom == "physics_bowl") else (8 if dom == "tmua" else 4)
    return {
        "domain": dom,
        "format_type": fmt_type,
        "skip_syllabus": bool(sch.get("skip_syllabus")),
        "choices_count": choices_count,
        "supports_out_of_spec": dom.startswith("esat_"),
        "syllabus_items": syl_items,
    }


def _cleanup_unreferenced_asset(dom_dir: Path, rel_ref: str) -> bool:
    """Delete an asset file under dom_dir/assets/ ONLY if no bank/*.md in that domain references it."""
    import domain_inspector as di

    raw = str(rel_ref or "").strip().replace("\\", "/")
    if not raw:
        return False
    rel = raw[3:] if raw.startswith("../assets/") else raw
    if not rel.startswith("assets/"):
        return False
    try:
        target = di.safe_resolve_domain_path(dom_dir, rel)
    except ValueError:
        return False
    if not target.is_file():
        return False
    fname = target.name
    bank_dir = dom_dir / "bank"
    if bank_dir.is_dir():
        for md in bank_dir.glob("*.md"):
            try:
                txt = md.read_text(encoding="utf-8", errors="ignore")
                if fname in txt:
                    return False
            except Exception:
                return False
    try:
        target.unlink()
        return True
    except OSError:
        return False


def _next_unique_asset_name(target_dir: Path, qid: str, ext: str) -> str:
    cand = f"{qid}{ext}"
    if not (target_dir / cand).exists():
        return cand
    n = 2
    while (target_dir / f"{qid}_{n}{ext}").exists():
        n += 1
    return f"{qid}_{n}{ext}"


@app.patch("/api/question_meta")
async def api_patch_question_meta(request: Request):
    import os
    import domain_inspector as di

    ctype = (request.headers.get("content-type") or "").lower()
    raw_dom = ""
    raw_qid = ""
    primary_syllabus: str | None = None
    secondary_syllabus: list[str] | None = None
    answer: str | None = None
    out_of_spec: bool | None = None
    source: str | None = None
    topic: str | None = None
    body_md: str | None = None
    ms_md: str | None = None
    er_md: str | None = None
    removed_q_images: list[str] = []
    removed_er_images: list[str] = []
    q_images_in: list[tuple[str, bytes]] = []
    er_images_in: list[tuple[str, bytes]] = []

    if "multipart/form-data" in ctype:
        form = await request.form()
        raw_dom = str(form.get("domain") or "").strip()
        raw_qid = str(form.get("qid") or "").strip()
        if "primary_syllabus" in form:
            primary_syllabus = str(form.get("primary_syllabus") or "")
        if "secondary_syllabus_json" in form:
            try:
                parsed_sec = json.loads(str(form.get("secondary_syllabus_json") or "[]"))
                if isinstance(parsed_sec, list):
                    secondary_syllabus = [str(x) for x in parsed_sec]
            except Exception:
                pass
        if "answer" in form:
            answer = str(form.get("answer") or "")
        if "out_of_spec" in form:
            out_of_spec = str(form.get("out_of_spec") or "").lower() in {"1", "true", "yes"}
        if "source" in form:
            source = str(form.get("source") or "")
        if "topic" in form:
            topic = str(form.get("topic") or "")
        if "body_md" in form:
            body_md = str(form.get("body_md") or "")
        if "ms_md" in form:
            ms_md = str(form.get("ms_md") or "")
        if "er_md" in form:
            er_md = str(form.get("er_md") or "")
        if "removed_q_images_json" in form:
            try:
                rq = json.loads(str(form.get("removed_q_images_json") or "[]"))
                if isinstance(rq, list):
                    removed_q_images = [str(x).strip() for x in rq if str(x).strip()]
            except Exception:
                pass
        if "removed_er_images_json" in form:
            try:
                re_l = json.loads(str(form.get("removed_er_images_json") or "[]"))
                if isinstance(re_l, list):
                    removed_er_images = [str(x).strip() for x in re_l if str(x).strip()]
            except Exception:
                pass
        for field_name, bucket in (("q_image", q_images_in), ("q_images", q_images_in), ("er_image", er_images_in), ("er_images", er_images_in)):
            for up in form.getlist(field_name):
                if hasattr(up, "read") and getattr(up, "filename", ""):
                    data = await up.read()
                    if data:
                        bucket.append((str(up.filename), data))
    else:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON body.")
        req = QuestionMetaPatchRequest(**payload)
        raw_dom = req.domain
        raw_qid = req.qid
        primary_syllabus = req.primary_syllabus
        secondary_syllabus = req.secondary_syllabus
        answer = req.answer
        out_of_spec = req.out_of_spec
        source = req.source
        topic = req.topic
        body_md = req.body_md
        ms_md = req.ms_md
        er_md = req.er_md

    dom, paths = resolve_domain(raw_dom)
    dom_dir = paths["domain"]
    md_path = di.safe_resolve_domain_path(dom_dir, f"bank/{raw_qid}.md")
    if not md_path.is_file():
        raise HTTPException(status_code=404, detail=f"Question not found: {raw_qid}")

    sch = me.load_schema(dom)
    fmt_type = str(sch.get("format_type") or "mcq")
    skip_syl = bool(sch.get("skip_syllabus"))

    raw = md_path.read_text(encoding="utf-8")
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", raw, re.DOTALL)
    if not m:
        raise HTTPException(status_code=500, detail=f"Invalid YAML frontmatter in {raw_qid}.md")
    meta = yaml.safe_load(m.group(1)) or {}
    body = m.group(2)

    has_locked_crop = any(bool(meta.get(k)) for k in ("crop", "crops", "q_crop", "q_crops", "part_crops", "stem_crops"))

    if not skip_syl and (primary_syllabus is not None or secondary_syllabus is not None):
        valid_codes, _ = _get_domain_syllabus_items(dom)
        prim = (primary_syllabus if primary_syllabus is not None else str(meta.get("primary_syllabus") or "")).strip()
        if not prim or prim not in valid_codes:
            raise HTTPException(status_code=400, detail=f"Invalid primary_syllabus '{prim}' for domain {dom}.")
        sec_src = secondary_syllabus if secondary_syllabus is not None else (meta.get("secondary_syllabus") or [])
        sec_list: list[str] = []
        for s in sec_src:
            cs = str(s).strip()
            if not cs or cs == prim:
                continue
            if cs not in valid_codes:
                raise HTTPException(status_code=400, detail=f"Invalid secondary_syllabus '{cs}' for domain {dom}.")
            if cs not in sec_list:
                sec_list.append(cs)
        meta["syllabus"] = [prim] + sec_list
        meta["primary_syllabus"] = prim
        meta["secondary_syllabus"] = sec_list

    if answer is not None and fmt_type != "structured":
        ans = answer.strip().upper()
        if ans:
            parts = [p.strip() for p in ans.split("/") if p.strip()]
            dom_prof = _get_domain_info_obj(dom).get("profile") or {}
            dom_opts = dom_prof.get("options")
            allowed = {str(x).strip().upper() for x in dom_opts if str(x).strip()} if isinstance(dom_opts, list) and dom_opts else set("ABCDEFGH")
            if not parts or any(p not in allowed for p in parts):
                raise HTTPException(status_code=400, detail=f"Invalid answer key '{answer}' for {dom}.")
            meta["answer"] = "/".join(parts)
        else:
            meta.pop("answer", None)

    if out_of_spec is not None:
        meta["out_of_spec"] = bool(out_of_spec)

    if source is not None:
        sv = source.strip().lower()
        if sv:
            meta["source"] = sv
        else:
            meta.pop("source", None)

    if topic is not None:
        tv = topic.strip()
        if tv:
            meta["topic"] = tv
        else:
            meta.pop("topic", None)

    def _norm_nl(s: str) -> str:
        return s.replace("\r\r\n", "\n").replace("\r\n", "\n").replace("\r", "\n")

    if body_md is not None and not has_locked_crop:
        clean_body = _norm_nl(body_md).strip()
        body = f"\n{clean_body}\n" if clean_body else "\n"

    # Handle prompt image removals & additions (pure-Markdown items only)
    allowed_exts = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"}
    to_cleanup_after_save: list[str] = []
    unresolved_tokens: list[str] = []
    if not has_locked_crop and (removed_q_images or q_images_in or (body_md is not None and "pending:" in body_md)):
        cur_body = _norm_nl(body).strip()
        for rem in removed_q_images:
            rem_norm = rem.replace("\\", "/")
            rem_name = Path(rem_norm).name
            cur_body = re.sub(
                rf"(?m)^[ \t]*!\[[^\]]*\]\([^)]*{re.escape(rem_name)}\)[ \t]*\n?",
                "",
                cur_body,
            )
            to_cleanup_after_save.append(rem_norm)
        cur_body = re.sub(r"\n{3,}", "\n\n", cur_body).strip()
        q_token_map_patch: dict[str, str] = {}
        fallback_q_patch: list[str] = []
        if q_images_in:
            qc_dir = di.safe_resolve_domain_path(dom_dir, "assets/figures")
            qc_dir.mkdir(parents=True, exist_ok=True)
            q_tokens_in: list[str] = []
            if "multipart/form-data" in ctype:
                try:
                    q_tokens_in = json.loads(str(form.get("q_image_tokens_json") or "[]"))
                except Exception:
                    q_tokens_in = []
            for idx, (fname, data) in enumerate(q_images_in):
                ext = Path(fname).suffix.lower()
                if ext not in allowed_exts:
                    ext = ".png"
                out_name = _next_unique_asset_name(qc_dir, raw_qid, ext)
                out_file = di.safe_resolve_domain_path(dom_dir, f"assets/figures/{out_name}")
                out_file.write_bytes(data)
                rel_ref = f"../assets/figures/{out_name}"
                tok = str(q_tokens_in[idx]) if idx < len(q_tokens_in) else ""
                if tok and f"pending:{tok}" in cur_body:
                    q_token_map_patch[tok] = rel_ref
                else:
                    fallback_q_patch.append(rel_ref)
        anchor_lines_patch = _get_template_anchor_lines(di.load_cached_profile(dom, domains_root=PROJECT_ROOT / "domains"))
        cur_body, unres_body = _finalize_md_images(cur_body, q_token_map_patch, fallback_q_patch, anchor_lines_patch)
        unresolved_tokens.extend(unres_body)
        body = f"\n{cur_body}\n" if cur_body else "\n"

    # Handle ER screenshot removals & additions (and resolve inline ER image tokens)
    er_token_map_patch: dict[str, str] = {}
    if removed_er_images or er_images_in:
        cur_er_list = [str(x).strip() for x in (meta.get("er_crops") or []) if isinstance(x, str) and str(x).strip()]
        if removed_er_images:
            rem_names = {Path(r.replace("\\", "/")).name for r in removed_er_images}
            new_er_list = []
            for entry in cur_er_list:
                if Path(entry.replace("\\", "/")).name in rem_names:
                    to_cleanup_after_save.append(entry)
                else:
                    new_er_list.append(entry)
            cur_er_list = new_er_list
            for r in removed_er_images:
                to_cleanup_after_save.append(r)
        if er_images_in:
            er_tokens_in_patch: list[str] = []
            if "multipart/form-data" in ctype:
                try:
                    er_tokens_in_patch = json.loads(str(form.get("er_image_tokens_json") or "[]"))
                except Exception:
                    er_tokens_in_patch = []
            ec_dir = di.safe_resolve_domain_path(dom_dir, "assets/er_crops")
            ec_dir.mkdir(parents=True, exist_ok=True)
            for idx, (fname, data) in enumerate(er_images_in):
                ext = Path(fname).suffix.lower()
                if ext not in allowed_exts:
                    ext = ".png"
                out_name = _next_unique_asset_name(ec_dir, raw_qid, ext)
                out_file = di.safe_resolve_domain_path(dom_dir, f"assets/er_crops/{out_name}")
                out_file.write_bytes(data)
                er_rel_meta = f"assets/er_crops/{out_name}"
                er_rel_md = f"../assets/er_crops/{out_name}"
                tok = str(er_tokens_in_patch[idx]) if idx < len(er_tokens_in_patch) else ""
                placed_inline = bool(tok and er_md is not None and f"pending:{tok}" in _norm_nl(er_md))
                if placed_inline:
                    er_token_map_patch[tok] = er_rel_md
                else:
                    cur_er_list.append(er_rel_meta)
        if cur_er_list:
            meta["er_crops"] = cur_er_list
        else:
            meta.pop("er_crops", None)

    if er_md is not None:
        clean_er = _norm_nl(er_md).strip()
        if clean_er:
            clean_er, unres_er = _finalize_md_images(clean_er, er_token_map_patch, [], [])
            unresolved_tokens.extend(unres_er)
        if clean_er:
            er_rel = str(meta.get("er_md") or f"assets/er_md/{raw_qid}.md").strip()
            er_rel = er_rel[3:] if er_rel.startswith("../assets/") else er_rel
            er_target = di.safe_resolve_domain_path(dom_dir, er_rel)
            er_target.parent.mkdir(parents=True, exist_ok=True)
            er_target.write_text(clean_er + "\n", encoding="utf-8", newline="\n")
            meta["er_md"] = er_rel
        else:
            meta.pop("er_md", None)

    if ms_md is not None:
        clean_ms = _norm_nl(ms_md).strip()
        if clean_ms:
            ms_rel = str(meta.get("ms_md") or f"assets/ms_md/{raw_qid}.md").strip()
            ms_rel = ms_rel[3:] if ms_rel.startswith("../assets/") else ms_rel
            ms_target = di.safe_resolve_domain_path(dom_dir, ms_rel)
            ms_target.parent.mkdir(parents=True, exist_ok=True)
            ms_target.write_text(clean_ms + "\n", encoding="utf-8", newline="\n")
            meta["ms_md"] = ms_rel
        else:
            meta.pop("ms_md", None)

    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    meta["manual_verified"] = True
    meta["manual_verified_at"] = now_iso

    yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, default_flow_style=False).strip()
    tmp_path = md_path.with_suffix(".md.tmp")
    tmp_path.write_text(f"---\n{yaml_str}\n---{body if body.startswith(chr(10)) else chr(10) + body}", encoding="utf-8", newline="\n")
    os.replace(tmp_path, md_path)

    # Clean up unreferenced deleted asset files strictly after bank/<qid>.md is updated
    for rel_cand in dict.fromkeys(to_cleanup_after_save):
        _cleanup_unreferenced_asset(dom_dir, rel_cand)

    me.update_question_in_index(dom, raw_qid, meta)
    try:
        di.inspect_domain(dom, domains_root=PROJECT_ROOT / "domains", write_cache=True)
    except Exception:
        pass
    has_er_now = bool(meta.get("er_md") or meta.get("er_crops") or (paths["assets"] / "er_crops" / f"{raw_qid}.png").is_file())
    has_ms_now = bool(meta.get("ms_md") or (paths["assets"] / "ms_crops" / f"{raw_qid}.png").is_file())
    return {
        "ok": True,
        "image_protocol": IMAGE_PROTOCOL,
        "unresolved_tokens": unresolved_tokens,
        "domain": dom,
        "qid": raw_qid,
        "syllabus": meta.get("syllabus") or [],
        "answer": str(meta.get("answer") or ""),
        "source": str(meta.get("source") or ""),
        "topic": str(meta.get("topic") or ""),
        "has_er": has_er_now,
        "has_ms": has_ms_now,
        "er_md": meta.get("er_md"),
        "er_crops": meta.get("er_crops") or [],
        "ms_md": meta.get("ms_md"),
        "out_of_spec": bool(meta.get("out_of_spec")),
        "manual_verified": True,
        "manual_verified_at": now_iso,
    }


def _get_domain_name(dom: str) -> str:
    _, paths = resolve_domain(dom)
    if paths["syllabus"].is_file():
        try:
            syl = json.loads(paths["syllabus"].read_text(encoding="utf-8"))
            if syl.get("syllabus"):
                return str(syl["syllabus"])
        except Exception:
            pass
    return dom


@app.get("/api/search_qids")
def api_search_qids(q: str = "", limit: int = 12):
    query = q.strip().lower()
    if not query:
        return {"results": []}
    cap = max(1, min(50, limit))
    matches: list[tuple[int, str, dict]] = []
    for dom in list_available_domains():
        dom_name = _get_domain_name(dom)
        index = me.load_index(dom)
        for item in index.get("questions", []):
            qid = str(item.get("id") or "")
            q_low = qid.lower()
            also_in = [str(a) for a in (item.get("also_in") or []) if a]
            matched_alias = None
            rank = None
            if q_low == query:
                rank = 0
            elif q_low.startswith(query):
                rank = 1
            else:
                for al in also_in:
                    al_low = al.lower()
                    if query in al_low:
                        rank = 2
                        matched_alias = al
                        break
                if rank is None and query in q_low:
                    rank = 3
            if rank is not None:
                syl = item.get("syllabus") or []
                matches.append(
                    (
                        rank,
                        qid,
                        {
                            "domain": dom,
                            "domain_name": dom_name,
                            "qid": qid,
                            "matched_alias": matched_alias,
                            "syllabus_primary": str(syl[0]) if syl else "",
                            "choices_count": int(item.get("choices_count") or 4),
                            "out_of_spec": bool(item.get("out_of_spec")),
                        },
                    )
                )
    matches.sort(key=lambda t: (t[0], t[1]))
    return {"results": [m[2] for m in matches[:cap]]}


@app.get("/api/papers")
def api_papers(domain: str | None = None):
    dom, _ = resolve_domain(domain)
    papers = me.list_domain_papers(dom)
    stats_map = _get_attempt_stats_map(dom)
    out = []
    for p in papers:
        pid = p["paper_id"]
        unseen = sum(1 for qid in p["qids"] if stats_map.get(qid, {}).get("total_attempts", 0) == 0)
        yr = ""
        ser = ""
        m_caie = re.match(r"^\d{4}_([msw])(\d{2})_qp_(\d{2})$", pid)
        if m_caie:
            ser = m_caie.group(1)
            yr = f"20{m_caie.group(2)}"
        else:
            m_yr = re.search(r"_(\d{4})(?:_|$)", pid)
            if m_yr:
                yr = m_yr.group(1)
            if "_" in pid:
                ser = pid.split("_")[0]
        out.append(
            {
                "paper_id": pid,
                "label": p["label"],
                "year": yr,
                "series": ser,
                "count": p["count"],
                "unseen_count": unseen,
            }
        )
    return {"domain": dom, "papers": out}


@app.post("/api/paper_questions")
def api_paper_questions(req: PaperQuestionsRequest, domain: str | None = None):
    dom, _ = resolve_domain(req.domain or domain)
    papers_map = me.get_domain_papers(dom)
    pid = req.paper_id.strip()
    if pid not in papers_map:
        raise HTTPException(status_code=404, detail=f"Paper not found: {pid}")
    results = papers_map[pid]
    return {"results": _enrich_query_results(results, dom)}


@app.get("/api/topic_counts")
def api_topic_counts(
    domain: str | None = None,
    series: str | None = None,
    include_tmua: str | None = None,
    overlays: str | None = None,
    primary_only: bool = False,
    facets: str | None = None,
):
    dom, paths = resolve_domain(domain)
    active_facets: dict[str, list[str]] = {}
    if facets:
        try:
            parsed_f = json.loads(facets)
            if isinstance(parsed_f, dict):
                for k, v in parsed_f.items():
                    ks = str(k).strip()
                    if not re.match(r"^[a-zA-Z0-9_]+$", ks) or v is None:
                        continue
                    vals = [str(x).strip() for x in v if str(x).strip()] if isinstance(v, list) else ([str(v).strip()] if str(v).strip() else [])
                    if vals:
                        active_facets[ks] = vals
        except Exception:
            active_facets = {}
    res = me.get_topic_counts(dom, series=series, primary_only=primary_only, facets=active_facets or None)
    stats_map = _get_attempt_stats_map(dom)
    index = me.load_index(dom)
    all_questions = index.get("questions", [])
    questions = [q for q in all_questions if me._matches_series(q, series)] if series else all_questions
    if active_facets:
        sg = me.get_source_filter_groups(dom) if "source" in active_facets else None
        questions = [q for q in questions if me._matches_facets(q, active_facets, source_groups=sg)]
    unseen_qs = [q for q in questions if stats_map.get(q["id"], {}).get("total_attempts", 0) == 0]
    counts = res.get("counts", {})
    unseen_counts: dict[str, int] = {}
    for code in counts:
        unseen_counts[code] = sum(
            1 for q in unseen_qs if me._question_matches_topic(q, code, primary_only=primary_only)
        )
    res["total_unseen"] = len(unseen_qs)
    res["unseen_counts"] = unseen_counts
    res["unseen_unclassified"] = sum(1 for q in unseen_qs if not me._get_question_primary_tag(q))
    res["primary_only"] = bool(primary_only)

    active_ovs = _resolve_active_overlays(dom, overlays_param=overlays, include_tmua=include_tmua)
    if active_ovs:
        ov_idx_cache: dict[str, list[dict]] = {}
        ov_stats_cache: dict[str, dict] = {}
        grp_counts: dict[str, list[dict]] = {}
        grp_unseen: dict[str, list[dict]] = {}
        seen_all_ov: set[tuple[str, str]] = set()
        for ov in active_ovs:
            t_dom = str(ov["domain"])
            if t_dom not in ov_idx_cache:
                t_idx_p = PROJECT_ROOT / "domains" / t_dom / "_cache" / "index.json"
                ov_idx_cache[t_dom] = me.load_index(t_dom).get("questions", []) if t_idx_p.is_file() else []
                ov_stats_cache[t_dom] = _get_attempt_stats_map(t_dom)
            t_stats = ov_stats_cache[t_dom]
            matched_qs = [q for q in ov_idx_cache[t_dom] if _item_matches_overlay_filter(q, ov.get("filter") or {})]
            matched_u = [q for q in matched_qs if t_stats.get(q["id"], {}).get("total_attempts", 0) == 0]
            tid = str(ov.get("topic_id") or ov["id"])
            gid = tid.split(".", 1)[0] if "." in tid else "OVERLAY"
            counts[tid] = len(matched_qs)
            unseen_counts[tid] = len(matched_u)
            grp_counts.setdefault(gid, []).extend(matched_qs)
            grp_unseen.setdefault(gid, []).extend(matched_u)
            for q in matched_qs:
                key_pair = (t_dom, q["id"])
                if key_pair in seen_all_ov:
                    continue
                seen_all_ov.add(key_pair)
                res["total"] = int(res.get("total", 0)) + 1
                if q.get("syllabus"):
                    res["tagged"] = int(res.get("tagged", 0)) + 1
                is_u = t_stats.get(q["id"], {}).get("total_attempts", 0) == 0
                if is_u:
                    res["total_unseen"] = int(res.get("total_unseen", 0)) + 1
                for code in list(counts.keys()):
                    if code == tid or code == gid:
                        continue
                    if me._question_matches_topic(q, code, primary_only=primary_only):
                        counts[code] += 1
                        if is_u:
                            unseen_counts[code] += 1
        for gid, gqs in grp_counts.items():
            counts[gid] = len({q["id"] for q in gqs})
            unseen_counts[gid] = len({q["id"] for q in grp_unseen.get(gid, [])})

    if paths["schema"].is_file():
        try:
            sch = json.loads(paths["schema"].read_text(encoding="utf-8"))
            svs = sch.get("series_values") or []
            if svs:
                res["series_options"] = _build_series_options(svs, all_questions)
        except Exception:
            pass
    return res


@app.get("/api/question/{qid}")
def api_question(qid: str, domain: str | None = None):
    dom, _ = resolve_domain(domain)
    try:
        rendered = render_question(qid, 1, img_prefix=f"/assets/{dom}/", domain=dom, include_er=False)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    meta = rendered["meta"]
    return {
        "id": qid,
        "section": meta.get("section"),
        "marks": meta.get("marks"),
        "syllabus": meta.get("syllabus", []),
        "format": meta.get("format", []),
        "vec": meta.get("vec"),
        "choices_count": int(meta.get("choices_count") or 4),
        "out_of_spec": bool(meta.get("out_of_spec")),
        "html": rendered["html"],
    }


def _get_attempt_stats_map(domain: str) -> dict[str, dict]:
    """Read per-qid attempt stats from user_state.sqlite."""
    conn = me.init_user_state(domain)
    try:
        rows = conn.execute(
            "SELECT qid, attempts, last_result, last_date, attempt_history FROM question_state"
        ).fetchall()
    finally:
        conn.close()
    stats: dict[str, dict] = {}
    for qid, attempts, last_result, last_date, history_raw in rows:
        total = int(attempts or 0)
        last_correct = (last_result == "pass") if last_result in ("pass", "fail") else None
        wrong = 0
        try:
            hist = json.loads(history_raw or "[]")
            if isinstance(hist, list):
                wrong = sum(1 for h in hist if isinstance(h, dict) and h.get("result") == "fail")
        except Exception:
            wrong = 1 if last_result == "fail" else 0
        if wrong == 0 and last_result == "fail":
            wrong = 1
        stats[str(qid)] = {
            "total_attempts": total,
            "wrong_attempts": wrong,
            "last_correct": last_correct,
            "last_attempted_at": last_date,
        }
    return stats


def _dedupe_by_also_in(
    candidates: list[dict],
    index_by_dom: dict[str, dict[str, dict]],
    default_dom: str = "",
    series_values: set[str] | None = None,
) -> list[dict]:
    """Deduplicate candidates within a single paper by id and also_in question-ID aliases."""
    seen_ids: set[str] = set()
    skip_series = series_values or set()
    out: list[dict] = []
    for q in candidates:
        qid = str(q["id"])
        q_dom = str(q.get("domain") or default_dom)
        meta = index_by_dom.get(q_dom, {}).get(qid, q)
        aliases = [
            str(a)
            for a in (meta.get("also_in") or q.get("also_in") or [])
            if str(a) and str(a) not in skip_series
        ]
        if qid in seen_ids or any(a in seen_ids for a in aliases):
            continue
        seen_ids.add(qid)
        seen_ids.update(aliases)
        out.append(q)
    return out


def _apply_attempt_filter(
    candidates: list[dict],
    attempt_filter: str,
    stats_map: dict[str, dict],
    stats_by_dom: dict[str, dict[str, dict]] | None = None,
    default_dom: str = "",
    randomize: bool = False,
) -> list[dict]:
    af = (attempt_filter or "unseen_first").strip().lower()
    if af == "all":
        out = list(candidates)
        if randomize:
            random.shuffle(out)
        return out

    def _get_st(q: dict) -> dict:
        if stats_by_dom is not None:
            q_dom = str(q.get("domain") or default_dom)
            return stats_by_dom.get(q_dom, {}).get(q["id"], {})
        return stats_map.get(q["id"], {})

    if af == "unseen_only":
        out = [q for q in candidates if _get_st(q).get("total_attempts", 0) == 0]
        if randomize:
            random.shuffle(out)
        return out
    if af == "wrong_only":
        out = []
        for q in candidates:
            st = _get_st(q)
            if st.get("total_attempts", 0) > 0 and (
                st.get("last_correct") is False
                or (st.get("last_correct") is None and st.get("wrong_attempts", 0) > 0)
            ):
                out.append(q)
        if randomize:
            random.shuffle(out)
        return out
    # Default: "unseen_first" -> unseen, then seen_wrong, then seen_correct
    unseen, seen_wrong, seen_correct = [], [], []
    for q in candidates:
        st = _get_st(q)
        if st.get("total_attempts", 0) == 0:
            unseen.append(q)
        elif st.get("last_correct") is False:
            seen_wrong.append(q)
        else:
            seen_correct.append(q)
    if randomize:
        random.shuffle(unseen)
        random.shuffle(seen_wrong)
        random.shuffle(seen_correct)
    return unseen + seen_wrong + seen_correct


def _enrich_query_results(
    items: list[dict],
    domain: str,
    stats_map: dict[str, dict] | None = None,
    stats_by_dom: dict[str, dict[str, dict]] | None = None,
) -> list[dict]:
    dom_ctx: dict[str, dict] = {}

    def _ctx(d: str) -> dict:
        if d not in dom_ctx:
            _, p = resolve_domain(d)
            sch = me.load_schema(d)
            sm = (
                stats_by_dom[d]
                if (stats_by_dom is not None and d in stats_by_dom)
                else (stats_map if (stats_map is not None and d == domain) else _get_attempt_stats_map(d))
            )
            import domain_inspector as di
            dom_ctx[d] = {
                "paths": p,
                "fmt_type": str(sch.get("format_type") or "mcq"),
                "render_mode": str(di.ensure_domain_ready(d).get("effective_render_mode") or "vector_pdf"),
                "er_lbl": _get_er_label(d),
                "bm_map": me.get_bookmark_map(d),
                "saved_ids": me.get_saved_id_set(d),
                "stats_map": sm,
            }
        return dom_ctx[d]

    enriched: list[dict] = []
    for idx, item in enumerate(items, start=1):
        qid = item["id"]
        item_dom = str(item.get("domain") or domain)
        c = _ctx(item_dom)
        try:
            rendered = render_question(qid, len(enriched) + 1, img_prefix=f"/assets/{item_dom}/", domain=item_dom, include_er=False)
        except KeyError:
            # Skip stale index entries whose bank/<qid>.md was removed or moved before rescan
            continue
        meta = rendered["meta"]
        st = c["stats_map"].get(qid, {})
        parent_qid = str(meta.get("parent_qid") or item.get("parent_qid") or qid)
        part_lbl = str(meta.get("part") or item.get("part") or "")
        stem_crops = meta.get("stem_crops") or item.get("stem_crops") or []
        stem_file = c["paths"]["assets"] / "q_crops" / f"{parent_qid}_stem.png"
        has_stem = bool(stem_crops) and stem_file.is_file()
        ms_scope = str(meta.get("ms_scope") or item.get("ms_scope") or "")
        ms_qid = parent_qid if ms_scope == "parent_fallback" else qid
        ms_file = c["paths"]["assets"] / "ms_crops" / f"{ms_qid}.png"
        er_qid = qid if (c["paths"]["assets"] / "er_crops" / f"{qid}.png").is_file() else parent_qid
        er_file = c["paths"]["assets"] / "er_crops" / f"{er_qid}.png"
        has_ms = ms_file.is_file()
        has_er = er_file.is_file()
        has_locked_crop = any(bool(meta.get(k) or item.get(k)) for k in ("crop", "crops", "q_crop", "q_crops", "part_crops", "stem_crops"))
        has_q_crop = (c["render_mode"] != "markdown" or has_locked_crop) and (c["paths"]["assets"] / "q_crops" / f"{qid}.png").is_file()
        rec = {
            "id": qid,
            "parent_qid": parent_qid,
            "part": part_lbl,
            "domain": item_dom,
            "format_type": c["fmt_type"],
            "effective_render_mode": c["render_mode"],
            "has_q_crop": has_q_crop,
            "syllabus": item.get("syllabus", []),
            "format": item.get("format", []),
            "year": item.get("year"),
            "series": item.get("series"),
            "paper": item.get("paper"),
            "q_num": item.get("q_num"),
            "section": item.get("section") or meta.get("section"),
            "marks": item.get("marks") if item.get("marks") is not None else meta.get("marks"),
            "vec": item.get("vec"),
            "distance": item.get("distance"),
            "match_tier": item.get("match_tier"),
            "choices_count": int(meta.get("choices_count") or 4),
            "out_of_spec": bool(meta.get("out_of_spec")),
            "has_stem": has_stem,
            "stem_img_url": f"/assets/{item_dom}/q_crops/{parent_qid}_stem.png" if has_stem else None,
            "q_img_url": f"/assets/{item_dom}/q_crops/{qid}.png" if has_q_crop else None,
            "has_ms": has_ms,
            "ms_scope": ms_scope,
            "ms_img_url": f"/assets/{item_dom}/ms_crops/{ms_qid}.png" if has_ms else None,
            "has_er": has_er,
            "er_img_url": f"/assets/{item_dom}/er_crops/{er_qid}.png" if has_er else None,
            "er_label": c["er_lbl"] if has_er else None,
            "bookmarked": qid in c["saved_ids"],
            "note": c["bm_map"].get(qid, ""),
            "attempts": st.get("total_attempts", 0),
            "last_correct": st.get("last_correct"),
            "html": rendered["html"],
        }
        if item.get("virtual_source"):
            rec["virtual_source"] = item["virtual_source"]
        enriched.append(rec)
    return enriched


def _resolve_saved_thumb_info(dom: str, qid: str) -> tuple[bool, str | None, str]:
    """Return (has_img, img_url_or_None, plain_prompt_snippet) without emitting broken crop URLs."""
    dom_dir = PROJECT_ROOT / "domains" / dom
    try:
        import domain_inspector as di
        render_mode = str(di.ensure_domain_ready(dom).get("effective_render_mode") or "vector_pdf")
    except Exception:
        render_mode = "vector_pdf"
    md_path = dom_dir / "bank" / f"{qid}.md"
    meta: dict = {}
    raw_body = ""
    if md_path.is_file():
        try:
            meta, raw_body = me.parse_question_md(md_path)
        except Exception:
            meta, raw_body = {}, ""
    has_locked_crop = any(bool(meta.get(k)) for k in ("crop", "crops", "q_crop", "q_crops", "part_crops", "stem_crops"))
    crop_file = dom_dir / "assets" / "q_crops" / f"{qid}.png"
    if (render_mode != "markdown" or has_locked_crop) and crop_file.is_file():
        return True, f"/assets/{dom}/q_crops/{qid}.png", ""

    if not raw_body:
        return False, None, ""

    body = raw_body.replace("\r\r\n", "\n").replace("\r\n", "\n").replace("\r", "\n")
    # Check if body embeds a real image under ../assets/
    img_url: str | None = None
    for m_img in re.finditer(r"!\[[^\]]*\]\(\.\./assets/([^)]+)\)", body):
        rel_sub = m_img.group(1).strip().replace("\\", "/").lstrip("/")
        cand = (dom_dir / "assets" / rel_sub).resolve()
        if cand.is_relative_to((dom_dir / "assets").resolve()) and cand.is_file():
            img_url = f"/assets/{dom}/{rel_sub}"
            break

    # Build clean snippet stripping boilerplate lines & markdown syntax
    cleaned_lines: list[str] = []
    for ln in body.split("\n"):
        t = re.sub(r"^>+\s*", "", ln).strip()
        if not t:
            continue
        if re.match(r"^!\[[^\]]*\]\([^)]+\)$", t):
            continue
        if re.match(r"^you should spend about\s+\d+\s+minutes? on this task\.?$", t, re.I):
            continue
        if re.match(r"^write about the following topic[:.]?$", t, re.I):
            continue
        if re.match(r"^give reasons for your answer and include any relevant examples", t, re.I):
            continue
        if re.match(r"^write at least\s+\d+\s+words\.?$", t, re.I):
            continue
        t = re.sub(r"\*{1,3}([^*]+)\*{1,3}", r"\1", t)
        t = re.sub(r"`([^`]+)`", r"\1", t)
        t = re.sub(r"^#+\s*", "", t)
        cleaned_lines.append(t)
    snippet = re.sub(r"\s+", " ", " ".join(cleaned_lines)).strip()
    if len(snippet) > 180:
        snippet = snippet[:177].rstrip() + "..."
    return bool(img_url), img_url, snippet


@app.get("/api/bookmarks")
def api_get_bookmarks(domain: str | None = None, scope: str = "saved"):
    raw_dom = (domain or "").strip()
    scope_norm = (scope or "saved").strip().lower()
    if scope_norm not in ("saved", "notes", "tagged", "all"):
        scope_norm = "saved"
    target_domains = list_available_domains() if (not raw_dom or raw_dom.lower() == "all") else [resolve_domain(raw_dom)[0]]
    target_dom_set = set(target_domains)
    q_tags_map = me.get_question_tags_map()
    all_items: list[dict] = []
    saved_total = 0
    for dom in target_domains:
        dom_name = _get_domain_name(dom)
        index = me.load_index(dom)
        by_id = {q["id"]: q for q in index.get("questions", [])}
        bm_rows = me.get_bookmarks(dom, include_unsaved=True)
        seen_qids: set[str] = set()
        for bm in bm_rows:
            qid = bm["qid"]
            seen_qids.add(qid)
            is_saved = bool(bm.get("is_saved", True))
            if is_saved:
                saved_total += 1
            note_txt = str(bm.get("note") or "")
            has_note = bool(note_txt.strip())
            tags = q_tags_map.get((dom, qid), [])
            has_tags = len(tags) > 0
            if scope_norm == "saved" and not is_saved:
                continue
            if scope_norm == "notes" and not has_note:
                continue
            if scope_norm == "tagged" and not has_tags:
                continue
            if scope_norm == "all" and not (is_saved or has_note or has_tags):
                continue
            q_meta = by_id.get(qid, {})
            syl = [str(s) for s in (q_meta.get("syllabus") or [])]
            parent_qid = str(q_meta.get("parent_qid") or qid)
            has_stem = bool(q_meta.get("stem_crops")) and (PROJECT_ROOT / "domains" / dom / "assets" / "q_crops" / f"{parent_qid}_stem.png").is_file()
            has_img, thumb_url, snippet_txt = _resolve_saved_thumb_info(dom, qid)
            all_items.append(
                {
                    **bm,
                    "updated_at": bm.get("updated_at") or bm.get("created_at") or "",
                    "is_saved": is_saved,
                    "domain": dom,
                    "domain_name": dom_name,
                    "parent_qid": parent_qid,
                    "part": str(q_meta.get("part") or ""),
                    "section": q_meta.get("section"),
                    "marks": q_meta.get("marks"),
                    "syllabus": syl,
                    "syllabus_primary": syl[0] if syl else "",
                    "out_of_spec": bool(q_meta.get("out_of_spec")),
                    "choices_count": int(q_meta.get("choices_count") or 4),
                    "has_stem": has_stem,
                    "has_q_crop": has_img,
                    "stem_img_url": f"/assets/{dom}/q_crops/{parent_qid}_stem.png" if has_stem else None,
                    "img_url": thumb_url,
                    "snippet": snippet_txt,
                    "tags": tags,
                }
            )
        # Include tagged-only questions that have no row in bookmarks yet (for tagged/all scopes)
        if scope_norm in ("tagged", "all"):
            for (t_dom, t_qid), tags in q_tags_map.items():
                if t_dom != dom or t_qid in seen_qids or not tags:
                    continue
                if t_dom not in target_dom_set:
                    continue
                q_meta = by_id.get(t_qid, {})
                syl = [str(s) for s in (q_meta.get("syllabus") or [])]
                parent_qid = str(q_meta.get("parent_qid") or t_qid)
                has_stem = bool(q_meta.get("stem_crops")) and (PROJECT_ROOT / "domains" / dom / "assets" / "q_crops" / f"{parent_qid}_stem.png").is_file()
                has_img, thumb_url, snippet_txt = _resolve_saved_thumb_info(dom, t_qid)
                all_items.append(
                    {
                        "qid": t_qid,
                        "note": "",
                        "created_at": "",
                        "updated_at": "",
                        "is_saved": False,
                        "domain": dom,
                        "domain_name": dom_name,
                        "parent_qid": parent_qid,
                        "part": str(q_meta.get("part") or ""),
                        "section": q_meta.get("section"),
                        "marks": q_meta.get("marks"),
                        "syllabus": syl,
                        "syllabus_primary": syl[0] if syl else "",
                        "out_of_spec": bool(q_meta.get("out_of_spec")),
                        "choices_count": int(q_meta.get("choices_count") or 4),
                        "has_stem": has_stem,
                        "has_q_crop": has_img,
                        "stem_img_url": f"/assets/{dom}/q_crops/{parent_qid}_stem.png" if has_stem else None,
                        "img_url": thumb_url,
                        "snippet": snippet_txt,
                        "tags": tags,
                    }
                )
    all_items.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    resp_dom = "all" if (not raw_dom or raw_dom.lower() == "all") else target_domains[0]
    return {
        "domain": resp_dom,
        "scope": scope_norm,
        "count": saved_total,
        "saved_count": saved_total,
        "filtered_count": len(all_items),
        "bookmarked_ids": [it["qid"] for it in all_items if it.get("is_saved")],
        "items": all_items,
    }


@app.post("/api/bookmarks/toggle")
def api_toggle_bookmark(req: BookmarkToggleRequest, domain: str | None = None):
    dom, paths = resolve_domain(req.domain or domain)
    if not (paths["bank"] / f"{req.qid}.md").is_file():
        raise HTTPException(status_code=404, detail=f"Question not found: {req.qid}")
    return me.toggle_bookmark(req.qid, domain=dom)


@app.post("/api/bookmarks/note")
def api_set_bookmark_note(req: BookmarkNoteRequest, domain: str | None = None):
    dom, paths = resolve_domain(req.domain or domain)
    if not (paths["bank"] / f"{req.qid}.md").is_file():
        raise HTTPException(status_code=404, detail=f"Question not found: {req.qid}")
    return me.set_bookmark_note(req.qid, req.note, domain=dom)


def _all_bookmarked_pairs() -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for dom in list_available_domains():
        for bm in me.get_bookmarks(dom, include_unsaved=True):
            pairs.add((dom, bm["qid"]))
    for (t_dom, t_qid), tags in me.get_question_tags_map().items():
        if tags:
            pairs.add((t_dom, t_qid))
    return pairs


@app.get("/api/saved/tags")
def api_list_saved_tags():
    return {"tags": me.list_saved_tags(valid_pairs=_all_bookmarked_pairs())}


@app.post("/api/saved/tags")
def api_create_saved_tag(req: SavedTagCreateRequest):
    try:
        return {"tag": me.create_saved_tag(req.name)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.patch("/api/saved/tags/{tag_id}")
def api_patch_saved_tag(tag_id: int, req: SavedTagPatchRequest):
    try:
        return {"tag": me.update_saved_tag(tag_id, name=req.name, pinned=req.pinned)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/saved/tags/{tag_id}")
def api_delete_saved_tag(tag_id: int):
    try:
        return me.delete_saved_tag(tag_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/saved/item_tags")
def api_saved_item_tags(req: SavedItemTagRequest):
    dom, paths = resolve_domain(req.domain)
    if not (paths["bank"] / f"{req.qid}.md").is_file():
        raise HTTPException(status_code=404, detail=f"Question not found: {req.qid}")
    act = req.action.strip().lower()
    if act not in ("add", "remove"):
        raise HTTPException(status_code=400, detail=f"Unsupported action: {req.action}")
    try:
        tags = me.set_question_tag(
            dom,
            req.qid,
            tag_id=req.tag_id,
            tag_name=req.tag_name,
            add=(act == "add"),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"domain": dom, "qid": req.qid, "tags": tags}


@app.post("/api/saved/batch")
def api_saved_batch(req: SavedBatchRequest):
    targets: list[tuple[str, str]] = []
    for t in req.targets:
        dom_raw = str(t.get("domain") or "").strip()
        qid = str(t.get("qid") or "").strip()
        if dom_raw and qid:
            targets.append((resolve_domain(dom_raw)[0], qid))
    if not targets:
        raise HTTPException(status_code=400, detail="No valid targets specified.")
    try:
        res = me.batch_saved_action(
            req.action,
            targets,
            tag_id=req.tag_id,
            tag_name=req.tag_name,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return res


@app.post("/api/query")
def api_query(req: QueryRequest, domain: str | None = None):
    dom, _ = resolve_domain(req.domain or domain)
    count = max(1, req.count)
    mode = req.mode.strip().lower()
    seed = req.seed.strip() if req.seed else None
    syl = req.syllabus.strip() if req.syllabus else None
    fmt_filter = req.format.strip().lower() if req.format else None
    yr_filter = req.year.strip() if req.year else None
    if isinstance(req.series, list):
        series_filter: str | list[str] | None = [str(s).strip() for s in req.series if str(s).strip()] or None
    else:
        series_filter = req.series.strip() if req.series else None
    paper_filter = req.paper.strip() if req.paper else None
    q_num_filter = int(req.q_num) if req.q_num is not None else None
    sch = me.load_schema(dom)
    if str(sch.get("format_type") or "mcq") == "structured" and mode == "mode1":
        mode = "filter"

    allowed_ids: set[str] | None = None
    tmua_papers = _normalize_include_tmua(req.include_tmua) if dom == "esat_math" else set()
    tmua_bm_ids: set[str] | None = None
    if req.bookmarked_only:
        allowed_ids = me.get_saved_id_set(dom)
        if tmua_papers:
            tmua_bm_ids = me.get_saved_id_set("tmua")
        if not allowed_ids and not tmua_bm_ids:
            return {"results": []}

    stats_map = _get_attempt_stats_map(dom)
    stats_by_dom: dict[str, dict[str, dict]] = {dom: stats_map}
    if tmua_papers:
        stats_by_dom["tmua"] = _get_attempt_stats_map("tmua")
    try:
        index = me.load_index(dom)
        pool_k = max(count, len(index.get("questions", [])))
        if mode == "mode1":
            if seed:
                results = me.retrieve_mode1(
                    seed,
                    syl,
                    primary_only=req.primary_only,
                    top_k=pool_k,
                    allowed_ids=allowed_ids,
                    series=series_filter,
                    domain=dom,
                )
            else:
                matched = []
                for q in index["questions"]:
                    if allowed_ids is not None and q["id"] not in allowed_ids:
                        continue
                    if not q.get("vec"):
                        continue
                    if not me._matches_series(q, series_filter):
                        continue
                    q_syl = q.get("syllabus") or []
                    if syl == "__unclassified__":
                        if me._get_question_primary_tag(q):
                            continue
                        tier = "primary"
                    elif syl:
                        if not me._question_matches_topic(q, syl, primary_only=req.primary_only):
                            continue
                        tier = "primary" if me._tag_matches_prefix(me._get_question_primary_tag(q), syl) else "secondary"
                    else:
                        tier = "primary"
                    matched.append((0 if tier == "primary" else 1, float(q["vec"].get("depth", 1.0)), q, tier))
                matched.sort(key=lambda t: (t[0], t[1]))
                results = [
                    {
                        "id": q["id"],
                        "match_tier": tier,
                        "syllabus": q["syllabus"],
                        "format": q["format"],
                        "vec": q["vec"],
                    }
                    for _, _, q, tier in matched
                ]
        elif mode == "mode2":
            if not seed:
                raise HTTPException(status_code=400, detail="Mode 2 requires a Seed Question ID.")
            results = me.retrieve_mode2(
                seed,
                primitives_only=False,
                top_k=pool_k,
                allowed_ids=allowed_ids,
                series=series_filter,
                domain=dom,
            )
        elif mode == "pain":
            results = me.pain_field_auto_select(
                top_k=pool_k, allowed_ids=allowed_ids, series=series_filter, domain=dom
            )
            if not results:
                conn = me.init_user_state(dom)
                try:
                    rows = conn.execute(
                        "SELECT qid, pain_weight FROM question_state WHERE pain_weight > 0 ORDER BY pain_weight DESC"
                    ).fetchall()
                finally:
                    conn.close()
                by_id = {q["id"]: q for q in index["questions"]}
                results = [
                    by_id[qid]
                    for qid, _ in rows
                    if qid in by_id and (allowed_ids is None or qid in allowed_ids) and me._matches_series(by_id[qid], series_filter)
                ]
        elif mode == "filter":
            filtered = []
            for q in index["questions"]:
                if allowed_ids is not None and q["id"] not in allowed_ids:
                    continue
                if not me._matches_series(q, series_filter):
                    continue
                q_syl = q.get("syllabus") or []
                if syl == "__unclassified__":
                    if me._get_question_primary_tag(q):
                        continue
                elif syl:
                    if not me._question_matches_topic(q, syl, primary_only=req.primary_only):
                        continue
                if fmt_filter and fmt_filter not in [f.lower() for f in (q.get("format") or [])]:
                    continue
                if yr_filter:
                    m_yr = re.search(r"_[msw](\d{2})_", q["id"])
                    q_yr = f"20{m_yr.group(1)}" if m_yr else str(q.get("year") or "")
                    if q_yr != yr_filter and (not m_yr or m_yr.group(1) != yr_filter):
                        continue
                if paper_filter and str(q.get("paper") or "") != paper_filter:
                    continue
                if q_num_filter is not None and int(q.get("q_num") or 0) != q_num_filter:
                    continue
                filtered.append(q)
            results = filtered
        elif mode == "paper":
            pid = (req.paper_id or "").strip()
            if not pid:
                raise HTTPException(status_code=400, detail="Full Paper mode requires a paper_id.")
            papers_map = me.get_domain_papers(dom)
            if pid not in papers_map:
                raise HTTPException(status_code=404, detail=f"Paper not found: {pid}")
            results = papers_map[pid]
            return {"results": _enrich_query_results(results, dom, stats_map=stats_map)}
        else:
            raise HTTPException(status_code=400, detail=f"Unsupported mode: {req.mode}")

        is_random = (req.sort or "default").strip().lower() == "random"
        index_by_dom: dict[str, dict[str, dict]] = {
            dom: {q["id"]: q for q in index.get("questions", [])}
        }
        # Generic dynamic facet filtering (works for any valid YAML facet key)
        if isinstance(req.facets, dict) and req.facets:
            active_facets = {
                str(k).strip(): ([str(x).strip() for x in v if str(x).strip()] if isinstance(v, list) else [str(v).strip()])
                for k, v in req.facets.items()
                if re.match(r"^[a-zA-Z0-9_]+$", str(k).strip()) and v is not None and str(v).strip()
            }
            active_facets = {k: vals for k, vals in active_facets.items() if vals}
            if active_facets:
                sg_map = me.get_source_filter_groups(dom) if "source" in active_facets else None
                md_meta_cache: dict[str, dict] = {}
                filtered_results = []
                for r in results:
                    qid_r = r.get("id")
                    idx_rec = index_by_dom[dom].get(qid_r, {})
                    ok_all = True
                    for fk, fvals in active_facets.items():
                        fvals_lower = {x.lower() for x in fvals}
                        raw_v = idx_rec.get(fk)
                        if raw_v is None and qid_r:
                            if qid_r not in md_meta_cache:
                                md_p = me.get_domain_paths(dom)["bank"] / f"{qid_r}.md"
                                if md_p.is_file():
                                    try:
                                        md_meta_cache[qid_r], _ = me.parse_question_md(md_p)
                                    except Exception:
                                        md_meta_cache[qid_r] = {}
                                else:
                                    md_meta_cache[qid_r] = {}
                            raw_v = md_meta_cache[qid_r].get(fk)
                        if raw_v is None:
                            ok_all = False
                            break
                        if isinstance(raw_v, list):
                            cand_set = {str(x).strip().lower() for x in raw_v}
                        elif isinstance(raw_v, bool):
                            cand_set = {"true" if raw_v else "false"}
                        else:
                            cand_set = {str(raw_v).strip().lower()}
                        if not (cand_set & fvals_lower):
                            grp_hit = False
                            if fk == "source" and sg_map:
                                for w in fvals_lower:
                                    pat = sg_map.get(w)
                                    if pat and any(pat.match(cv) for cv in cand_set):
                                        grp_hit = True
                                        break
                            if not grp_hit:
                                ok_all = False
                                break
                    if ok_all:
                        filtered_results.append(r)
                results = filtered_results

        results = _apply_attempt_filter(
            results, req.attempt_filter, stats_map, stats_by_dom=stats_by_dom, default_dom=dom, randomize=is_random
        )
        if tmua_papers and mode in ("mode1", "mode2", "pain", "filter") and (PROJECT_ROOT / "domains" / "tmua" / "_cache" / "index.json").is_file():
            t_idx = me.load_index("tmua")
            index_by_dom["tmua"] = {q["id"]: q for q in t_idx.get("questions", [])}
            t_cands: list[dict] = []
            for q in t_idx.get("questions", []):
                if q.get("series") not in tmua_papers:
                    continue
                if tmua_bm_ids is not None and q["id"] not in tmua_bm_ids:
                    continue
                ok_syl, _ = _tmua_virtual_matches_syl(q, syl, req.primary_only)
                if not ok_syl:
                    continue
                if fmt_filter and fmt_filter not in [f.lower() for f in (q.get("format") or [])]:
                    continue
                if yr_filter and str(q.get("year") or "") != yr_filter:
                    continue
                t_item = dict(q)
                t_item["domain"] = "tmua"
                t_item["virtual_source"] = "tmua_p1" if q.get("series") == "paper_1" else "tmua_p2"
                t_cands.append(t_item)
            t_cands = _apply_attempt_filter(
                t_cands, req.attempt_filter, stats_map, stats_by_dom=stats_by_dom, default_dom="tmua", randomize=is_random
            )
            # Tag primary domain items explicitly before merging
            for r in results:
                r.setdefault("domain", dom)
            if syl in ("TMUA", "TMUA.P1", "TMUA.P2"):
                results = t_cands
            elif t_cands:
                if is_random:
                    results = _apply_attempt_filter(
                        results + t_cands,
                        req.attempt_filter,
                        stats_map,
                        stats_by_dom=stats_by_dom,
                        default_dom=dom,
                        randomize=True,
                    )
                else:
                    merged: list[dict] = []
                    i, j = 0, 0
                    while i < len(results) or j < len(t_cands):
                        if i < len(results):
                            merged.append(results[i])
                            i += 1
                        if j < len(t_cands):
                            merged.append(t_cands[j])
                            j += 1
                    results = merged

        series_vals = {str(s) for s in (sch.get("series_values") or [])}
        results = _dedupe_by_also_in(results, index_by_dom, default_dom=dom, series_values=series_vals)[:count]
        esat_only = [r for r in results if (r.get("domain") or dom) == dom]
        if len(esat_only) == len(results):
            results = me.expand_depends_on(results, index)
    except (ValueError, KeyError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {"results": _enrich_query_results(results, dom, stats_map=stats_map, stats_by_dom=stats_by_dom)}


PRACTICE_SESSIONS: dict[str, dict] = {}


@app.post("/api/practice/session")
def api_create_practice_session(req: PracticeSessionRequest, domain: str | None = None):
    dom, _ = resolve_domain(req.domain or domain)
    sid = f"pr_{uuid.uuid4().hex[:10]}"
    raw_items = req.items or [
        {
            "domain": dom,
            "qid": qid,
            "choices_count": int(req.choicesMap.get(qid, 4)),
            "out_of_spec": bool(req.extMap.get(qid, False)),
        }
        for qid in req.qids
    ]
    items: list[dict] = []
    idx_cache: dict[str, dict[str, dict]] = {}
    dom_meta_cache: dict[str, tuple[dict[str, Path], str, dict, str]] = {}
    for it in raw_items:
        it_dom = resolve_domain(str(it.get("domain") or dom))[0]
        if it_dom not in dom_meta_cache:
            _, p_obj = resolve_domain(it_dom)
            sch_obj = me.load_schema(it_dom)
            fmt_s = str(sch_obj.get("format_type") or "mcq")
            prof_obj = _get_domain_info_obj(it_dom).get("profile") or {}
            er_lbl_s = _get_er_label(it_dom)
            dom_meta_cache[it_dom] = (p_obj, fmt_s, prof_obj, er_lbl_s)
        it_paths, it_fmt, it_profile, it_er_lbl = dom_meta_cache[it_dom]
        if it_dom not in idx_cache:
            idx_cache[it_dom] = {q["id"]: q for q in me.load_index(it_dom).get("questions", [])}
        qid = str(it["qid"])
        q_meta = idx_cache[it_dom].get(qid, {})
        parent_qid = str(q_meta.get("parent_qid") or qid)
        part_lbl = str(q_meta.get("part") or "")
        stem_file = it_paths["assets"] / "q_crops" / f"{parent_qid}_stem.png"
        has_stem = bool(q_meta.get("stem_crops")) and stem_file.is_file()
        ms_scope = str(q_meta.get("ms_scope") or "")
        ms_qid = parent_qid if ms_scope == "parent_fallback" else qid
        ms_file = it_paths["assets"] / "ms_crops" / f"{ms_qid}.png"
        er_qid = qid if (it_paths["assets"] / "er_crops" / f"{qid}.png").is_file() else parent_qid
        er_file = it_paths["assets"] / "er_crops" / f"{er_qid}.png"
        has_er_img = er_file.is_file()
        it_er_text = _read_er_md_text(it_paths["domain"], q_meta)
        has_ms = ms_file.is_file()
        has_er = has_er_img or bool(it_er_text)
        it_render_mode = str(it_profile.get("effective_render_mode") or "vector_pdf")
        it_has_locked_crop = any(bool(q_meta.get(k)) for k in ("crop", "crops", "q_crop", "q_crops", "part_crops", "stem_crops"))
        has_q_crop = (it_render_mode != "markdown" or it_has_locked_crop) and (it_paths["assets"] / "q_crops" / f"{qid}.png").is_file()
        it_body_md: str | None = None
        it_ans = str(q_meta.get("answer") or "").strip().upper()
        raw_it_opts = it_profile.get("options")
        it_options: list[str] | None = (
            [str(x).strip() for x in raw_it_opts if str(x).strip()]
            if isinstance(raw_it_opts, list) and raw_it_opts
            else None
        )
        valid_opt_set = {x.upper() for x in it_options} if it_options else set("ABCDEFGH")
        it_has_mcq = bool(it_ans) and all(p.strip() in valid_opt_set for p in it_ans.split("/") if p.strip())
        if not it_has_mcq and not it_ans and it_fmt == "mcq" and str(it_profile.get("grading_mode") or "").lower() == "mcq":
            it_has_mcq = True
        if it_render_mode == "markdown" or not has_q_crop:
            md_p = it_paths["bank"] / f"{qid}.md"
            if md_p.is_file():
                try:
                    _, raw_body = me.parse_question_md(md_p)
                    if raw_body.strip():
                        it_body_md = raw_body
                except Exception:
                    pass
        items.append(
            {
                **it,
                "domain": it_dom,
                "qid": qid,
                "parent_qid": parent_qid,
                "part": part_lbl,
                "format_type": it_fmt,
                "effective_render_mode": it_render_mode,
                "has_mcq_answer": it_has_mcq,
                "options": it_options if it_has_mcq else None,
                "answer": it_ans if it_has_mcq else None,
                "has_q_crop": has_q_crop,
                "body_md": it_body_md,
                "has_stem": has_stem,
                "stem_img_url": f"/assets/{it_dom}/q_crops/{parent_qid}_stem.png" if has_stem else None,
                "q_img_url": f"/assets/{it_dom}/q_crops/{qid}.png" if has_q_crop else None,
                "has_ms": has_ms,
                "ms_scope": ms_scope,
                "ms_img_url": f"/assets/{it_dom}/ms_crops/{ms_qid}.png" if has_ms else None,
                "has_er": has_er,
                "er_img_url": f"/assets/{it_dom}/er_crops/{er_qid}.png" if has_er_img else None,
                "er_text": it_er_text or None,
                "er_label": _get_er_label(it_dom) if has_er else None,
            }
        )
    qids = [str(it["qid"]) for it in items]
    dom_info_obj = _get_domain_info_obj(dom)
    dom_label = (dom_info_obj.get("profile") or {}).get("display_name") or dom_info_obj.get("label") or dom.upper()
    session_obj = {
        "sid": sid,
        "domain": dom,
        "domain_label": dom_label,
        "qids": qids,
        "items": items,
        "choicesMap": {str(it["qid"]): int(it.get("choices_count") or 4) for it in items},
        "extMap": {str(it["qid"]): True for it in items if it.get("out_of_spec")},
        "time_limit_min": max(0, int(req.time_limit_min or 0)),
        "auto_submit": bool(req.auto_submit),
        "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    PRACTICE_SESSIONS[sid] = session_obj
    return session_obj


@app.get("/api/practice/session/{sid}")
def api_get_practice_session(sid: str):
    if sid not in PRACTICE_SESSIONS:
        raise HTTPException(status_code=404, detail="Practice session not found.")
    return PRACTICE_SESSIONS[sid]


def _prune_sets_dir(sets_dir: Path, keep_path: Path | None = None, max_age_hours: float = 24.0, keep_latest: int = 3) -> int:
    """Remove exported PDFs older than max_age_hours or beyond the latest keep_latest files."""
    if not sets_dir.is_dir():
        return 0
    now_ts = dt.datetime.now().timestamp()
    max_age_sec = max_age_hours * 3600.0
    keep_resolved = keep_path.resolve() if keep_path is not None else None
    others = []
    for f in sets_dir.glob("*.pdf"):
        if not f.is_file():
            continue
        if keep_resolved is not None and f.resolve() == keep_resolved:
            continue
        try:
            others.append((f.stat().st_mtime, f))
        except OSError:
            continue
    others.sort(key=lambda pair: pair[0], reverse=True)
    max_others = max(0, keep_latest - (1 if keep_resolved is not None else 0))
    removed = 0
    for idx, (mtime, f) in enumerate(others):
        if idx >= max_others or (now_ts - mtime) > max_age_sec:
            try:
                f.unlink()
                removed += 1
            except OSError:
                pass
    return removed


@app.post("/api/export_pdf")
def api_export_pdf(req: ExportPdfRequest, domain: str | None = None):
    dom, paths = resolve_domain(req.domain or domain)
    resolved_items = (
        [{"domain": resolve_domain(str(it.get("domain") or dom))[0], "qid": str(it["qid"])} for it in req.items]
        if req.items
        else [{"domain": dom, "qid": qid} for qid in req.ids]
    )
    if not resolved_items:
        raise HTTPException(status_code=400, detail="Cart is empty.")
    for it in resolved_items:
        _, it_paths = resolve_domain(it["domain"])
        if not (it_paths["bank"] / f"{it['qid']}.md").is_file():
            raise HTTPException(status_code=404, detail=f"Question not found: {it['domain']}/{it['qid']}")

    paths["sets"].mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    base_name = f"set_{stamp}_{len(resolved_items)}q"
    pdf_path = paths["sets"] / f"{base_name}.pdf"

    notes_items: list[dict] | None = None
    if req.include_notes:
        bm_cache: dict[str, dict[str, str]] = {}
        collected_notes: list[dict] = []
        for seq_idx, it in enumerate(resolved_items, start=1):
            it_dom = it["domain"]
            if it_dom not in bm_cache:
                bm_cache[it_dom] = me.get_bookmark_map(it_dom)
            note_txt = (bm_cache[it_dom].get(it["qid"]) or "").strip()
            if note_txt:
                collected_notes.append(
                    {
                        "seq": seq_idx,
                        "qid": it["qid"],
                        "domain": it_dom,
                        "note": note_txt,
                    }
                )
        notes_items = collected_notes or None

    import pdf_exporter

    distinct_export_doms = list(dict.fromkeys(it["domain"] for it in resolved_items))
    all_md_mode = True
    for ed in distinct_export_doms:
        ed_profile = _get_domain_info_obj(ed).get("profile") or {}
        ed_mode = str(ed_profile.get("effective_render_mode") or "vector_pdf")
        if ed_mode != "markdown" or (ed_profile.get("capabilities") or {}).get("has_vector_pdf"):
            all_md_mode = False
            break
    if all_md_mode:
        pdf_exporter.export_markdown_pdf(
            dom,
            [it["qid"] for it in resolved_items],
            pdf_path,
            items=resolved_items,
            title_summary="Practice Set",
            include_key=req.include_appendix,
            include_er=req.include_appendix,
            notes_items=notes_items,
        )
    else:
        pdf_exporter.export_vector_pdf(
            dom,
            [it["qid"] for it in resolved_items],
            pdf_path,
            items=resolved_items,
            title_summary="Practice Set",
            include_key=req.include_appendix,
            include_er=req.include_appendix,
            notes_items=notes_items,
        )
    _prune_sets_dir(paths["sets"], keep_path=pdf_path, max_age_hours=24.0, keep_latest=3)

    return FileResponse(
        path=str(pdf_path),
        media_type="application/pdf",
        filename=pdf_path.name,
    )


@app.post("/api/grade")
def api_grade(req: GradeRequest, domain: str | None = None):
    dom, _ = resolve_domain(req.domain or domain)
    if not req.answers:
        raise HTTPException(status_code=400, detail="No answers submitted.")
    item_domains = req.item_domains or {}
    graded: dict[str, dict] = {}
    per_dom_counts: dict[str, list[int]] = {}
    score = 0
    for qid, chosen in req.answers.items():
        item_dom = resolve_domain(item_domains.get(qid) or dom)[0]
        try:
            rendered = render_question(qid, 1, img_prefix=f"/assets/{item_dom}/", domain=item_dom, include_er=True)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        meta = rendered["meta"]
        _, item_paths = resolve_domain(item_dom)
        item_sch = me.load_schema(item_dom)
        item_fmt = str(item_sch.get("format_type") or "mcq")
        correct_ans = str(meta.get("answer") or "").strip().upper()
        chosen_norm = chosen.strip().upper()
        if item_fmt == "structured" or chosen_norm in ("CORRECT", "PASS", "WRONG", "FAIL"):
            is_correct = chosen_norm in ("CORRECT", "PASS")
        else:
            valid_answers = [a.strip() for a in correct_ans.split("/") if a.strip()]
            is_correct = bool(chosen_norm) and (chosen_norm in valid_answers)
        if is_correct:
            score += 1
        counts_pair = per_dom_counts.setdefault(item_dom, [0, 0])
        counts_pair[1] += 1
        if is_correct:
            counts_pair[0] += 1
        state = me.record_attempt(qid, is_correct, domain=item_dom)
        parent_qid = str(meta.get("parent_qid") or qid)
        ms_scope = str(meta.get("ms_scope") or "")
        ms_qid = parent_qid if ms_scope == "parent_fallback" else qid
        ms_file = item_paths["assets"] / "ms_crops" / f"{ms_qid}.png"
        er_qid = qid if (item_paths["assets"] / "er_crops" / f"{qid}.png").is_file() else parent_qid
        er_file = item_paths["assets"] / "er_crops" / f"{er_qid}.png"
        graded[qid] = {
            "domain": item_dom,
            "format_type": item_fmt,
            "correct": is_correct,
            "chosen": chosen_norm,
            "answer": correct_ans,
            "er_html": rendered["er_html"],
            "has_ms": ms_file.is_file(),
            "ms_img_url": f"/assets/{item_dom}/ms_crops/{ms_qid}.png" if ms_file.is_file() else None,
            "has_er": er_file.is_file(),
            "er_img_url": f"/assets/{item_dom}/er_crops/{er_qid}.png" if er_file.is_file() else None,
            "er_label": _get_er_label(item_dom) if er_file.is_file() else None,
            "pain_weight": state["pain_weight"],
        }

    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    dur = max(0, int(req.duration_sec or 0))
    sess_id = str(req.session_id or "")
    for run_dom, (c_cnt, t_cnt) in per_dom_counts.items():
        acc = round((c_cnt / t_cnt) * 100.0, 1) if t_cnt > 0 else 0.0
        rconn = me.init_user_state(run_dom)
        try:
            rconn.execute(
                "INSERT INTO practice_runs (domain, session_id, correct, total, accuracy, duration_sec, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (run_dom, sess_id, c_cnt, t_cnt, acc, dur, now_iso),
            )
            rconn.commit()
        finally:
            rconn.close()

    return {"score": score, "total": len(req.answers), "items": graded}


@app.post("/api/present/check")
def api_present_check(req: PresentCheckRequest, domain: str | None = None):
    """Strictly read-only check/reveal for Presentation Mode (never writes to user_state.sqlite)."""
    dom, paths = resolve_domain(req.domain or domain)
    try:
        rendered = render_question(req.qid, 1, img_prefix=f"/assets/{dom}/", domain=dom, include_er=True)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    meta = rendered["meta"]
    correct_answer = str(meta.get("answer") or "").strip().upper()
    chosen_norm = req.choice.strip().upper() if req.choice and req.choice.strip() else None
    if chosen_norm is not None:
        valid_answers = [a.strip() for a in correct_answer.split("/") if a.strip()]
        is_correct: bool | None = chosen_norm in valid_answers
    else:
        is_correct = None

    er_crop_file = paths["assets"] / "er_crops" / f"{req.qid}.png"
    er_url = f"/assets/{dom}/er_crops/{req.qid}.png" if er_crop_file.is_file() else None
    er_text = rendered.get("er_html") or _read_er_md_text(paths["domain"], meta)
    has_er = bool(er_url or er_text)
    er_lbl = _get_er_label(dom) or ("Examiner's Report" if has_er else None)
    has_mcq = bool(re.match(r"^[A-H]$", correct_answer))
    return {
        "qid": req.qid,
        "choice": chosen_norm,
        "correct_answer": correct_answer,
        "has_mcq_answer": has_mcq,
        "is_correct": is_correct,
        "has_er": has_er,
        "er_url": er_url,
        "er_text": er_text,
        "er_label": er_lbl,
    }


def _get_er_label(dom: str) -> str | None:
    if dom.startswith("caie_"):
        return "Examiner's Report"
    if dom in ("physics_bowl", "tmua"):
        return "Official Solution"
    return None


def _enrich_locate_item(
    dom: str,
    qid: str,
    extra: dict,
    bm_map: dict[str, str],
    q_meta: dict,
    idx: int = 1,
) -> dict:
    _, paths = resolve_domain(dom)
    sch = me.load_schema(dom)
    fmt_type = str(sch.get("format_type") or "mcq")
    import domain_inspector as di
    loc_render_mode = str(di.ensure_domain_ready(dom).get("effective_render_mode") or "vector_pdf")
    rendered = render_question(qid, idx, img_prefix=f"/assets/{dom}/", domain=dom, include_er=False)
    meta = rendered["meta"]
    loc_has_locked_crop = any(bool(meta.get(k) or q_meta.get(k)) for k in ("crop", "crops", "q_crop", "q_crops", "part_crops", "stem_crops"))
    loc_has_q_crop = (loc_render_mode != "markdown" or loc_has_locked_crop) and (paths["assets"] / "q_crops" / f"{qid}.png").is_file()
    loc_body_md: str | None = None
    if not loc_has_q_crop:
        md_p = paths["bank"] / f"{qid}.md"
        if md_p.is_file():
            try:
                _, raw_b = me.parse_question_md(md_p)
                if raw_b.strip():
                    loc_body_md = raw_b
            except Exception:
                pass
    ms_file = paths["assets"] / "ms_crops" / f"{qid}.png"
    has_ms = ms_file.is_file()
    ms_img_url = f"/assets/{dom}/ms_crops/{qid}.png" if has_ms else None
    er_file = paths["assets"] / "er_crops" / f"{qid}.png"
    has_er = er_file.is_file()
    er_label = _get_er_label(dom) if has_er else None
    er_img_url = f"/assets/{dom}/er_crops/{qid}.png" if has_er else None

    m_yr = re.search(r"_(?:[msw])?(\d{2,4})(?:_|$)", qid)
    yr = q_meta.get("year") or (
        (f"20{m_yr.group(1)}" if len(m_yr.group(1)) == 2 else m_yr.group(1)) if m_yr else ""
    )
    return {
        **extra,
        "id": qid,
        "qid": qid,
        "domain": dom,
        "format_type": fmt_type,
        "effective_render_mode": loc_render_mode,
        "has_q_crop": loc_has_q_crop,
        "body_md": loc_body_md,
        "syllabus": q_meta.get("syllabus", []),
        "format": q_meta.get("format", []),
        "year": str(yr),
        "series": q_meta.get("series") or "",
        "paper": q_meta.get("paper") or "",
        "q_num": q_meta.get("q_num"),
        "answer": str(meta.get("answer") or q_meta.get("answer") or ""),
        "source": str(meta.get("source") or q_meta.get("source") or ""),
        "topic": str(meta.get("topic") or q_meta.get("topic") or ""),
        "choices_count": int(meta.get("choices_count") or q_meta.get("choices_count") or 4),
        "vec": q_meta.get("vec"),
        "out_of_spec": bool(q_meta.get("out_of_spec")),
        "q_img_url": f"/assets/{dom}/q_crops/{qid}.png" if loc_has_q_crop else None,
        "has_ms": has_ms,
        "ms_img_url": ms_img_url,
        "has_er": has_er,
        "er_img_url": er_img_url,
        "er_label": er_label,
        "bookmarked": qid in me.get_saved_id_set(dom),
        "note": bm_map.get(qid, ""),
        "html": rendered["html"],
    }


def _match_shorthand_token(tok: str, candidate_low: str) -> bool:
    m_q = re.fullmatch(r"q(\d{1,2})", tok)
    if m_q:
        num = int(m_q.group(1))
        return bool(re.search(rf"_q0?{num}(?:_|$)", candidate_low))
    if re.fullmatch(r"\d{1,2}", tok):
        num = int(tok)
        return (
            f"_{tok}_" in candidate_low
            or f"_{tok}." in candidate_low
            or f"_qp_{tok}_" in candidate_low
            or f"_p{num}_" in candidate_low
            or bool(re.search(rf"_q0?{num}(?:_|$)", candidate_low))
        )
    return tok in candidate_low


@app.get("/api/locate/qid")
def api_locate_qid(q: str = "", domain: str | None = None, limit: int = 10):
    import time

    t0 = time.perf_counter()
    raw_q = q.strip().lower()
    if not raw_q:
        return {"elapsed_ms": 0.0, "matches": []}

    raw_dom = (domain or "").strip()
    target_domains = (
        list_available_domains()
        if (not raw_dom or raw_dom.lower() == "all")
        else [resolve_domain(raw_dom)[0]]
    )
    cap = max(1, min(30, limit))
    tokens = [t for t in re.split(r"[\s/]+", raw_q) if t]

    hits: list[tuple[int, str, str, dict, str]] = []  # (rank, qid, dom, q_meta, match_type)
    for dom in target_domains:
        index = me.load_index(dom)
        for q_obj in index.get("questions", []):
            qid = str(q_obj.get("id") or "")
            qid_low = qid.lower()
            also_in = [str(a).lower() for a in (q_obj.get("also_in") or []) if a]
            all_cands = [qid_low] + also_in

            rank = None
            m_type = "qid_token"
            if qid_low == raw_q:
                rank, m_type = 0, "exact"
            elif qid_low.startswith(raw_q):
                rank, m_type = 1, "prefix"
            elif raw_q in qid_low:
                rank, m_type = 2, "substring"
            elif all(_match_shorthand_token(tok, qid_low) for tok in tokens):
                rank, m_type = 3, "shorthand"
            elif any(all(_match_shorthand_token(tok, al) for tok in tokens) for al in also_in):
                rank, m_type = 4, "alias"

            if rank is not None:
                hits.append((rank, qid, dom, q_obj, m_type))

    hits.sort(key=lambda t: (t[0], t[1]))
    top_hits = hits[:cap]

    bm_cache: dict[str, dict[str, str]] = {}
    enriched: list[dict] = []
    for idx, (rank, qid, dom, q_meta, m_type) in enumerate(top_hits, start=1):
        if dom not in bm_cache:
            bm_cache[dom] = me.get_bookmark_map(dom)
        score = round(1.0 - rank * 0.1, 2)
        enriched.append(
            _enrich_locate_item(
                dom,
                qid,
                {"score": score, "match_type": m_type},
                bm_cache[dom],
                q_meta,
                idx=idx,
            )
        )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    return {"elapsed_ms": elapsed_ms, "matches": enriched}


@app.get("/api/question_detail")
def api_question_detail(qid: str, domain: str | None = None):
    target_qid = qid.strip()
    if not target_qid:
        raise HTTPException(status_code=400, detail="qid is required.")

    raw_dom = (domain or "").strip()
    search_domains = (
        list_available_domains()
        if (not raw_dom or raw_dom.lower() == "all")
        else [resolve_domain(raw_dom)[0]]
    )

    found_dom = None
    found_paths = None
    found_index = None
    q_meta: dict = {}
    for cand_dom in search_domains:
        _, cand_paths = resolve_domain(cand_dom)
        cand_idx = me.load_index(cand_dom)
        by_id = {q["id"]: q for q in cand_idx.get("questions", [])}
        if target_qid in by_id or (cand_paths["bank"] / f"{target_qid}.md").is_file():
            found_dom = cand_dom
            found_paths = cand_paths
            found_index = cand_idx
            q_meta = by_id.get(target_qid, {})
            break

    if found_dom is None or found_paths is None or found_index is None:
        raise HTTPException(status_code=404, detail=f"Question not found: {target_qid}")

    sch = me.load_schema(found_dom)
    fmt_type = str(sch.get("format_type") or "mcq")
    rendered = render_question(target_qid, 1, img_prefix=f"/assets/{found_dom}/", domain=found_dom, include_er=False)
    meta = rendered["meta"]

    parent_qid = str(meta.get("parent_qid") or q_meta.get("parent_qid") or target_qid)
    part_lbl = str(meta.get("part") or q_meta.get("part") or "")
    stem_crops = meta.get("stem_crops") or q_meta.get("stem_crops") or []
    stem_file = found_paths["assets"] / "q_crops" / f"{parent_qid}_stem.png"
    has_stem = bool(stem_crops) and stem_file.is_file()
    ms_scope = str(meta.get("ms_scope") or q_meta.get("ms_scope") or "")
    ms_qid = parent_qid if ms_scope == "parent_fallback" else target_qid
    ms_file = found_paths["assets"] / "ms_crops" / f"{ms_qid}.png"
    er_qid = target_qid if (found_paths["assets"] / "er_crops" / f"{target_qid}.png").is_file() else parent_qid
    er_file = found_paths["assets"] / "er_crops" / f"{er_qid}.png"
    has_er_img = er_file.is_file()
    detail_er_text = _read_er_md_text(found_paths["domain"], {**q_meta, **meta})
    detail_ms_text = _read_ms_md_text(found_paths["domain"], {**q_meta, **meta})
    has_ms_img = ms_file.is_file()
    has_ms = has_ms_img or bool(detail_ms_text)
    has_er = has_er_img or bool(detail_er_text)
    has_locked_crop = any(bool(meta.get(k) or q_meta.get(k)) for k in ("crop", "crops", "q_crop", "q_crops", "part_crops", "stem_crops"))
    dom_render_mode = str(((_get_domain_info_obj(found_dom).get("profile") or {}).get("effective_render_mode") or "vector_pdf")).lower()
    has_q_crop = (dom_render_mode != "markdown" or has_locked_crop) and (found_paths["assets"] / "q_crops" / f"{target_qid}.png").is_file()
    detail_body_md: str | None = None
    if not has_locked_crop:
        raw_md_body = str(rendered.get("body_md") or "").strip()
        if not raw_md_body:
            md_file_p = found_paths["bank"] / f"{target_qid}.md"
            if md_file_p.is_file():
                try:
                    _, raw_md_body = me.parse_question_md(md_file_p)
                except Exception:
                    raw_md_body = ""
        if raw_md_body.strip():
            detail_body_md = raw_md_body.strip()

    m_yr = re.search(r"_(?:[msw])?(\d{2,4})(?:_|$)", target_qid)
    yr_str = str(
        q_meta.get("year")
        or ((f"20{m_yr.group(1)}" if len(m_yr.group(1)) == 2 else m_yr.group(1)) if m_yr else "")
    )
    series_str = str(q_meta.get("series") or meta.get("series") or "")
    paper_str = str(q_meta.get("paper") or meta.get("paper") or "")

    bm_map = me.get_bookmark_map(found_dom)
    saved_ids = me.get_saved_id_set(found_dom)
    stats_map = _get_attempt_stats_map(found_dom)
    st = stats_map.get(target_qid, {})
    conn = me.init_user_state(found_dom)
    pain_val = 0.0
    try:
        row = conn.execute(
            "SELECT pain_weight FROM question_state WHERE qid = ?", (target_qid,)
        ).fetchone()
        if row:
            pain_val = round(float(row[0] or 0.0), 2)
    finally:
        conn.close()

    attempts = int(st.get("total_attempts") or 0)
    wrong_count = int(st.get("wrong_attempts") or 0)
    correct_count = max(0, attempts - wrong_count)
    last_correct = st.get("last_correct")
    status_str = "unseen" if attempts == 0 else ("pass" if last_correct is True else "fail")
    last_result_str = "Unseen" if attempts == 0 else ("Pass" if last_correct is True else "Fail")
    last_attempted_at = st.get("last_attempted_at") or "Unseen"

    def _status_for(cid: str) -> str:
        cst = stats_map.get(cid, {})
        att = int(cst.get("total_attempts") or 0)
        if att == 0:
            return "unseen"
        return "pass" if cst.get("last_correct") is True else "fail"

    related_raw: list[dict] = []
    seen_rel = {target_qid}
    if fmt_type != "structured" and q_meta.get("vec"):
        try:
            sim_cands = me.retrieve_mode2(
                target_qid, primitives_only=False, top_k=25, domain=found_dom
            )
        except Exception:
            sim_cands = []
        unseen_cands = [c for c in sim_cands if c["id"] not in seen_rel and _status_for(c["id"]) == "unseen"]
        seen_cands = [c for c in sim_cands if c["id"] not in seen_rel and _status_for(c["id"]) != "unseen"]
        for c in unseen_cands + seen_cands:
            if c["id"] not in seen_rel:
                seen_rel.add(c["id"])
                related_raw.append(c)
            if len(related_raw) >= 5:
                break

    if len(related_raw) < 5:
        try:
            t_yr = int(yr_str) if yr_str.isdigit() else 0
        except Exception:
            t_yr = 0
        try:
            t_qn = int(q_meta.get("q_num") or 0)
        except Exception:
            t_qn = 0
        t_syl = set(q_meta.get("syllabus") or [])
        fallback_cands: list[tuple[int, int, int, int, str, dict]] = []
        for q in found_index.get("questions", []):
            cid = str(q.get("id") or "")
            if cid in seen_rel:
                continue
            c_unseen = 0 if _status_for(cid) == "unseen" else 1
            c_syl_match = 0 if (t_syl and t_syl.intersection(q.get("syllabus") or [])) else 1
            c_same_paper = 0 if (paper_str and str(q.get("paper") or "") == paper_str) else 1
            try:
                c_yr = int(str(q.get("year") or "0"))
            except Exception:
                c_yr = 0
            try:
                c_qn = int(q.get("q_num") or 0)
            except Exception:
                c_qn = 0
            fallback_cands.append((c_unseen, c_syl_match, c_same_paper, abs(c_yr - t_yr) * 100 + abs(c_qn - t_qn), cid, q))
        fallback_cands.sort(key=lambda x: (x[0], x[1], x[2], x[3], x[4]))
        for _, _, _, _, cid, q in fallback_cands:
            seen_rel.add(cid)
            related_raw.append(q)
            if len(related_raw) >= 5:
                break

    by_id_all = {q["id"]: q for q in found_index.get("questions", [])}
    related: list[dict] = []
    for r in related_raw[:5]:
        rid = str(r.get("id") or "")
        rmeta = by_id_all.get(rid, r)
        rm_yr = re.search(r"_(?:[msw])?(\d{2,4})(?:_|$)", rid)
        ryr = str(
            rmeta.get("year")
            or ((f"20{rm_yr.group(1)}" if len(rm_yr.group(1)) == 2 else rm_yr.group(1)) if rm_yr else "")
        )
        related.append(
            {
                "qid": rid,
                "domain": found_dom,
                "syllabus": rmeta.get("syllabus") or [],
                "year": ryr,
                "series": str(rmeta.get("series") or ""),
                "paper": str(rmeta.get("paper") or ""),
                "answer": str(rmeta.get("answer") or ""),
                "user_status": _status_for(rid),
            }
        )

    has_locked_crop = any(bool(meta.get(k) or q_meta.get(k)) for k in ("crop", "crops", "q_crop", "q_crops", "part_crops", "stem_crops"))
    detail_q_images: list[dict[str, str]] = []
    if not has_locked_crop:
        raw_md_for_imgs = detail_body_md or ""
        if not raw_md_for_imgs:
            md_fp = found_paths["bank"] / f"{target_qid}.md"
            if md_fp.is_file():
                try:
                    _, raw_md_for_imgs = me.parse_question_md(md_fp)
                except Exception:
                    raw_md_for_imgs = ""
        for m_qi in re.finditer(r"!\[[^\]]*\]\((\.\./assets/([^)]+))\)", raw_md_for_imgs):
            raw_ref = m_qi.group(1).strip()
            rel_sub = m_qi.group(2).strip().replace("\\", "/").lstrip("/")
            cand_qi = (found_paths["assets"] / rel_sub).resolve()
            if cand_qi.is_relative_to(found_paths["assets"].resolve()) and cand_qi.is_file():
                detail_q_images.append({"ref": raw_ref, "url": f"/assets/{found_dom}/{rel_sub}", "name": cand_qi.name})

    detail_er_crops: list[dict[str, str]] = []
    raw_er_list = meta.get("er_crops") or q_meta.get("er_crops") or []
    if isinstance(raw_er_list, list):
        for seg in raw_er_list:
            if isinstance(seg, str) and seg.strip():
                rel = seg.strip().replace("\\", "/")
                rel_no_dot = rel[3:] if rel.startswith("../assets/") else rel
                rel_sub = rel_no_dot[7:] if rel_no_dot.startswith("assets/") else rel_no_dot
                cand_ec = (found_paths["assets"] / rel_sub).resolve()
                if cand_ec.is_relative_to(found_paths["assets"].resolve()) and cand_ec.is_file():
                    detail_er_crops.append({"ref": rel_no_dot, "url": f"/assets/{found_dom}/{rel_sub}", "name": cand_ec.name})
    if not detail_er_crops and has_er_img:
        detail_er_crops.append({"ref": f"assets/er_crops/{er_qid}.png", "url": f"/assets/{found_dom}/er_crops/{er_qid}.png", "name": f"{er_qid}.png"})

    return {
        "qid": target_qid,
        "domain": found_dom,
        "domain_name": _get_domain_name(found_dom),
        "format_type": fmt_type,
        "syllabus": q_meta.get("syllabus") or [],
        "year": yr_str,
        "series": series_str,
        "paper": paper_str,
        "q_num": q_meta.get("q_num"),
        "format": q_meta.get("format") or [],
        "answer": str(meta.get("answer") or q_meta.get("answer") or ""),
        "source": str(meta.get("source") or q_meta.get("source") or ""),
        "topic": str(meta.get("topic") or q_meta.get("topic") or ""),
        "choices_count": int(meta.get("choices_count") or q_meta.get("choices_count") or 4),
        "out_of_spec": bool(meta.get("out_of_spec") or q_meta.get("out_of_spec")),
        "also_in": q_meta.get("also_in") or meta.get("also_in") or [],
        "manual_verified": bool(meta.get("manual_verified") or q_meta.get("manual_verified")),
        "manual_verified_at": meta.get("manual_verified_at") or q_meta.get("manual_verified_at"),
        "parent_qid": parent_qid,
        "part": part_lbl,
        "section": meta.get("section") or q_meta.get("section"),
        "marks": meta.get("marks") if meta.get("marks") is not None else q_meta.get("marks"),
        "has_stem": has_stem,
        "stem_img_url": f"/assets/{found_dom}/q_crops/{parent_qid}_stem.png" if has_stem else None,
        "has_q_crop": has_q_crop,
        "has_locked_crop": has_locked_crop,
        "q_img_url": f"/assets/{found_dom}/q_crops/{target_qid}.png" if has_q_crop else None,
        "q_images": detail_q_images,
        "body_md": detail_body_md,
        "has_ms": has_ms,
        "ms_scope": ms_scope,
        "ms_img_url": f"/assets/{found_dom}/ms_crops/{ms_qid}.png" if has_ms_img else None,
        "ms_md": detail_ms_text or "",
        "ms_text": detail_ms_text or None,
        "has_er": has_er,
        "er_img_url": f"/assets/{found_dom}/er_crops/{er_qid}.png" if has_er_img else None,
        "er_crops": detail_er_crops,
        "er_text": detail_er_text or None,
        "er_md": detail_er_text or "",
        "er_label": _get_er_label(found_dom) if has_er else None,
        "user_state": {
            "status": status_str,
            "last_result": last_result_str,
            "attempts": attempts,
            "correct_count": correct_count,
            "wrong_count": wrong_count,
            "pain": pain_val,
            "last_attempted_at": last_attempted_at,
            "bookmarked": target_qid in saved_ids,
            "is_saved": target_qid in saved_ids,
            "note": bm_map.get(target_qid, ""),
        },
        "related": related,
    }


@app.post("/api/locate")
def api_locate(file: UploadFile = File(...), domain: str | None = None):
    raw_dom = (domain or "").strip()
    is_all = raw_dom.lower() == "all"
    dom_for_upload = resolve_domain(None if is_all else raw_dom)[0]
    _, paths = resolve_domain(dom_for_upload)
    suffix = Path(file.filename or "paste.png").suffix or ".png"
    paths["uploads"].mkdir(parents=True, exist_ok=True)
    tmp_img = paths["uploads"] / f"loc_{uuid.uuid4().hex[:10]}{suffix}"
    tmp_img.write_bytes(file.file.read())

    target_domains = list_available_domains() if is_all else [dom_for_upload]
    res = me.locate_from_image(
        tmp_img,
        domain=dom_for_upload,
        domains=target_domains,
        top_k=5,
    )

    idx_cache: dict[str, dict[str, dict]] = {}
    bm_cache: dict[str, dict[str, str]] = {}
    enriched_matches: list[dict] = []
    for idx, m in enumerate(res.get("matches", []), start=1):
        m_dom = m.get("domain") or dom_for_upload
        qid = m["id"]
        if m_dom not in idx_cache:
            idx_cache[m_dom] = {q["id"]: q for q in me.load_index(m_dom).get("questions", [])}
            bm_cache[m_dom] = me.get_bookmark_map(m_dom)
        q_meta = idx_cache[m_dom].get(qid, {})
        enriched_matches.append(
            _enrich_locate_item(m_dom, qid, m, bm_cache[m_dom], q_meta, idx=idx)
        )
    res["matches"] = enriched_matches
    return res


@app.post("/api/mark")
def api_mark(req: MarkRequest, domain: str | None = None):
    dom, paths = resolve_domain(req.domain or domain)
    if not (paths["bank"] / f"{req.qid}.md").is_file():
        raise HTTPException(status_code=404, detail=f"Question not found: {req.qid}")
    return me.record_attempt(req.qid, req.passed, domain=dom)


@app.get("/api/pain")
def api_pain(domain: str | None = None):
    dom, paths = resolve_domain(domain)
    sch = me.load_schema(dom)
    topics = me.aggregate_topic_pain(dom)

    # Build human-readable syllabus code -> title map from syllabus_tree.json
    topic_titles: dict[str, str] = {}
    syl_path = paths["cache"] / "syllabus_tree.json"
    if syl_path.is_file():
        try:
            tree = json.loads(syl_path.read_text(encoding="utf-8"))
            for t in tree.get("topics", []):
                tid = str(t.get("id") or "").strip()
                if tid and t.get("title"):
                    topic_titles[tid] = str(t["title"]).strip()
                for sub in t.get("subtopics", []):
                    sid = str(sub.get("id") or "").strip()
                    if sid and sub.get("title"):
                        topic_titles[sid] = str(sub["title"]).strip()
                    for out in sub.get("outcomes", []):
                        oid = str(out.get("id") or "").strip()
                        if oid and out.get("text"):
                            topic_titles[oid] = str(out["text"]).strip()
        except Exception:
            pass

    index = me.load_index(dom)
    by_id = {q["id"]: q for q in index.get("questions", [])}

    conn = me.init_user_state(dom)
    try:
        rows = conn.execute(
            "SELECT qid, attempts, last_result, last_date, pain_weight "
            "FROM question_state ORDER BY pain_weight DESC, last_date DESC LIMIT 100"
        ).fetchall()
        active_rows = conn.execute(
            "SELECT qid FROM question_state WHERE pain_weight > 0"
        ).fetchall()
        run_rows = conn.execute(
            "SELECT id, correct, total, accuracy, duration_sec, created_at "
            "FROM practice_runs WHERE domain = ? ORDER BY id DESC LIMIT 50",
            (dom,),
        ).fetchall()
        agg_row = conn.execute(
            "SELECT COUNT(*), AVG(accuracy) FROM practice_runs WHERE domain = ?",
            (dom,),
        ).fetchone()
    finally:
        conn.close()

    topic_q_counts: dict[str, int] = {}
    for (aqid,) in active_rows:
        q_obj = by_id.get(aqid)
        if not q_obj:
            continue
        for code in (q_obj.get("syllabus") or []):
            c_str = str(code)
            topic_q_counts[c_str] = topic_q_counts.get(c_str, 0) + 1

    questions = [
        {
            "qid": r[0],
            "syllabus": (by_id.get(r[0]) or {}).get("syllabus") or [],
            "attempts": r[1],
            "last_result": r[2],
            "last_date": r[3],
            "pain_weight": r[4],
        }
        for r in rows
    ]
    accuracy_history = [
        {
            "id": r[0],
            "correct": r[1],
            "total": r[2],
            "accuracy": r[3],
            "duration_sec": r[4],
            "created_at": r[5],
        }
        for r in reversed(run_rows)
    ]
    runs_count = int(agg_row[0] or 0) if agg_row else 0
    latest_acc = accuracy_history[-1]["accuracy"] if accuracy_history else None
    avg_acc = round(float(agg_row[1]), 1) if agg_row and agg_row[1] is not None else None
    hottest_topic = None
    if topics:
        top_code, top_w = next(iter(topics.items()))
        hottest_topic = {
            "code": top_code,
            "title": topic_titles.get(top_code, ""),
            "pain_weight": top_w,
        }
    return {
        "format_type": str(sch.get("format_type") or "mcq"),
        "skip_syllabus": bool(sch.get("skip_syllabus")),
        "topics": topics,
        "topic_titles": topic_titles,
        "topic_q_counts": topic_q_counts,
        "hottest_topic": hottest_topic,
        "questions": questions,
        "accuracy_history": accuracy_history,
        "accuracy_summary": {
            "runs_count": runs_count,
            "latest_accuracy": latest_acc,
            "avg_accuracy": avg_acc,
        },
    }


@app.get("/api/records")
def api_records(domain: str | None = None):
    dom, _ = resolve_domain(domain)
    return {"records": me.get_attempt_records(dom)}


@app.post("/api/reset_records")
def api_reset_records(domain: str | None = None):
    dom, _ = resolve_domain(domain)
    return me.clear_all_records(dom)


@app.post("/api/sync")
def api_sync(req: SyncRequest, domain: str | None = None):
    dom, paths = resolve_domain(req.domain or domain)
    updated: list[dict] = []
    missing: list[str] = []
    for qid in [x.strip() for x in req.wrong if x.strip()]:
        if not (paths["bank"] / f"{qid}.md").is_file():
            missing.append(qid)
            continue
        updated.append(me.record_attempt(qid, False, domain=dom))
    for qid in [x.strip() for x in req.correct if x.strip()]:
        if not (paths["bank"] / f"{qid}.md").is_file():
            missing.append(qid)
            continue
        updated.append(me.record_attempt(qid, True, domain=dom))
    if missing:
        raise HTTPException(status_code=400, detail=f"Unknown question IDs: {missing}")
    return {"updated_count": len(updated), "updated": updated}


@app.post("/api/rebuild_index")
def api_rebuild_index(domain: str | None = None):
    dom, _ = resolve_domain(domain)
    return me.rebuild_index(dom)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run PaperReckoner local Web UI.")
    parser.add_argument("--port", type=int, default=8702)
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse_args()
    uvicorn.run(app, host="127.0.0.1", port=args.port)
