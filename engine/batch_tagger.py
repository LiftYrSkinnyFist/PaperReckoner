#!/usr/bin/env python3
"""Batch-tag CAIE 9702 Paper 1 questions using DeepSeek multimodal + prefix caching."""

from __future__ import annotations

import argparse
import base64
import json
import math
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
import yaml
import fitz  # PyMuPDF

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DOMAIN = "caie_9702_p1"
DOMAIN_DIR = PROJECT_ROOT / "domains" / DOMAIN
SCHEMA_PATH = DOMAIN_DIR / "schema.json"
SYLLABUS_PATH = DOMAIN_DIR / "_cache" / "syllabus_tree.json"
ASSETS_DIR = DOMAIN_DIR / "assets"
BANK_DIR = DOMAIN_DIR / "bank"


def configure_domain(domain: str) -> None:
    """Configure module-level paths for the requested domain."""
    global DOMAIN, DOMAIN_DIR, SCHEMA_PATH, SYLLABUS_PATH, ASSETS_DIR, BANK_DIR
    DOMAIN = domain.strip()
    DOMAIN_DIR = PROJECT_ROOT / "domains" / DOMAIN
    SCHEMA_PATH = DOMAIN_DIR / "schema.json"
    SYLLABUS_PATH = DOMAIN_DIR / "_cache" / "syllabus_tree.json"
    ASSETS_DIR = DOMAIN_DIR / "assets"
    BANK_DIR = DOMAIN_DIR / "bank"

CHAT_ENDPOINT = "https://api.deepseek.com/v1/chat/completions"
MODEL_NAME = "deepseek-flash"

_thread_local = threading.local()


def get_session() -> requests.Session:
    if not hasattr(_thread_local, "session"):
        sess = requests.Session()
        sess.trust_env = False
        _thread_local.session = sess
    return _thread_local.session


def load_deepseek_api_key() -> str:
    """Load DEEPSEEK_API_KEY from environment, .env, or api_key.env without printing it."""
    if os.environ.get("DEEPSEEK_API_KEY"):
        return os.environ["DEEPSEEK_API_KEY"].strip()
    for env_name in (".env", "api_key.env"):
        env_path = PROJECT_ROOT / env_name
        if not env_path.is_file():
            continue
        lines = [
            ln.strip()
            for ln in env_path.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        for line in lines:
            if "=" in line:
                k, v = line.split("=", 1)
                if "DEEPSEEK" in k.upper() or "API_KEY" in k.upper():
                    return v.strip().strip('"').strip("'")
            elif ":" in line:
                k, v = line.split(":", 1)
                if "DEEPSEEK" in k.upper() or "API_KEY" in k.upper():
                    return v.strip().strip('"').strip("'")
        if len(lines) == 1 and "=" not in lines[0] and ":" not in lines[0]:
            return lines[0].strip().strip('"').strip("'")
    raise RuntimeError("DEEPSEEK_API_KEY not found in environment, .env, or api_key.env")


def build_valid_syllabus_codes(syllabus_tree: dict) -> tuple[set[str], str]:
    """Return valid syllabus codes set and a compact formatted reference string."""
    valid: set[str] = set()
    lines: list[str] = []
    for topic in syllabus_tree.get("topics", []):
        tid = str(topic["id"])
        valid.add(tid)
        lines.append(f"{tid}. {topic['title']}")
        for sub in topic.get("subtopics", []):
            sid = str(sub["id"])
            valid.add(sid)
            lines.append(f"  {sid} {sub['title']}")
            for out in sub.get("outcomes", []):
                oid = str(out["id"])
                valid.add(oid)
                lines.append(f"    - {oid}: {out['text']}")
    return valid, "\n".join(lines)


def build_static_system_prompt(schema: dict, syllabus_ref: str, syllabus_name: str = "") -> str:
    """Build deterministic byte-for-byte identical system prompt for prefix caching."""
    dims = list(schema["dimensions"].keys())
    fmt_vocab = ", ".join(schema["format_vocab"])
    dims_csv = ", ".join(dims)
    subject_label = syllabus_name or schema.get("domain", "CAIE Paper 1")

    if schema.get("taxonomy_source") == "induced_archetypes":
        vec_example = ", ".join(f'"{d}": 0' for d in dims)
        dim_rubrics = {
            "depth": "multi-step derivation / algebraic or physical reasoning steps beyond single-formula plug-in (0=direct recall/1-step, 3=2-3 coupled steps, 5=4+ step Olympiad chain)",
            "trap": "conceptual misconception, hidden assumption, sign/frame pitfall, or plausible distractor trick (0=no trick, 3=standard sign/frame/unit trap, 5=deep counterintuition)",
            "estimation": "order-of-magnitude / Fermi approximation / physical intuition without exact given numbers (0=exact given numbers, 3=1-2 everyday estimates, 5=full Fermi chain)",
            "scaling": "proportional reasoning, dimensional analysis, power-law ratios, or limiting-case checks (0=numeric plug-in, 3=single-variable ratio/dimensions, 5=multi-variable power-law/limiting-case)",
            "geometry": "spatial/vector decomposition, diagram/graph reading, trigonometry, or geometric constraints (0=scalar 1D, 3=2D components/graph read-off/ray geometry, 5=oblique 2D/3D constraint)",
            "graph": "reading, transforming, or sketching physical graphs, slopes, areas, and phase/circuit plots (0=no graph or decorative figure, 3=read values/slopes/areas from a standard plot, 5=multi-curve synthesis or non-linear graphical inference)",
            "vector": "2D/3D spatial geometry, vector resolution, ray diagrams, and torque/equilibrium constraints (0=scalar 1D only, 3=orthogonal resolution/similar triangles/basic ray or moment arm, 5=oblique 2D/3D geometry or vector polygons)",
            "system": "multi-body coupling, conservation across coupled subsystems, or non-trivial boundary/circuit network interactions (0=single isolated body, 3=2-body/basic network, 5=coupled multi-element system)",
        }
        dim_lines = [f"- {d}: {dim_rubrics.get(d, schema['dimensions'][d]['description'])}" for d in dims]
        return (
            f"You are an expert Physics Olympiad ({subject_label}) curriculum and psychometrics tagger.\n"
            "For each question, return STRICT JSON ONLY (no markdown fences, no commentary) with this exact schema:\n"
            '{"archetypes": ["<code1>"], "format": ["<fmt1>"], '
            f'"vec": {{{vec_example}}}}}\n\n'
            "Rules:\n"
            "1. archetypes: Choose 1 primary archetype code (and optionally 1 secondary code, max 2) STRICTLY from the 12 closed-set codes below (e.g. \"04\" or [\"04\", \"05\"]). Never invent codes outside 01-12.\n"
            f"2. format: 1 to 3 tags from [{fmt_vocab}].\n"
            f"3. vec: Integer scores 0 to 5 for each of the 6 orthogonal axes ({dims_csv}). Keep axes strictly orthogonal: score 0 when an axis is not involved, and do NOT conflate depth with system or trap (e.g., a deep single-body derivation has depth=4, system=0; a simple 2-body/2-resistor setup has system=3, depth=1; a conceptual misconception has trap=4, depth=0).\n\n"
            "=== FORMAT VOCAB ===\n"
            f"{fmt_vocab}\n\n"
            "=== 6 ORTHOGONAL DIMENSIONS (INTEGER 0-5) ===\n"
            + "\n".join(dim_lines)
            + f"\n\n=== 12 CLOSED-SET OLYMPIAD ARCHETYPES ===\n"
            + syllabus_ref
        )

    if schema.get("taxonomy_source") == "official_syllabus" and not schema.get("anchors"):
        vec_example = ", ".join(f'"{d}": 0' for d in dims)
        dim_lines = []
        for d in dims:
            info = schema["dimensions"][d]
            r = info["rubric"]
            anchor_parts = [f"{k}={r[k]}" for k in ("0", "1", "3", "5") if k in r]
            if "0" not in r:
                anchor_parts.insert(0, "0=not involved")
            dim_lines.append(
                f"- {d} ({info['name']}): {info['description']}\n"
                f"  " + " | ".join(anchor_parts)
            )
        dom_name = str(schema.get("domain", ""))
        fmt_type = str(schema.get("format_type", "mcq"))
        if dom_name in ("caie_9708_p3", "caie_9708_p4"):
            exam_tag = "CAIE A Level Economics 9708"
        elif dom_name == "caie_9708_p2":
            exam_tag = "CAIE AS Level Economics 9708"
        elif dom_name == "caie_9701_p2":
            exam_tag = "CAIE AS Level Chemistry 9701"
        elif dom_name == "caie_9701_p3":
            exam_tag = "CAIE AS Level Chemistry 9701 Paper 3"
        elif dom_name == "caie_9701_p4":
            exam_tag = "CAIE A Level Chemistry 9701"
        elif dom_name == "caie_9701_p5":
            exam_tag = "CAIE A Level Chemistry 9701 Paper 5"
        elif dom_name == "caie_9702_p2":
            exam_tag = "CAIE AS Level Physics 9702"
        elif dom_name == "caie_9702_p3":
            exam_tag = "CAIE AS Level Physics 9702 Paper 3"
        elif dom_name == "caie_9702_p4":
            exam_tag = "CAIE A Level Physics 9702"
        elif dom_name == "caie_9702_p5":
            exam_tag = "CAIE A Level Physics 9702 Paper 5"
        elif dom_name.startswith("caie_"):
            exam_tag = "CAIE IGCSE"
        elif dom_name == "tmua":
            exam_tag = "UAT-UK TMUA"
        else:
            exam_tag = "UAT-UK ESAT"
        is_p5 = dom_name in ("caie_9701_p5", "caie_9702_p5")
        is_p3 = dom_name in ("caie_9701_p3", "caie_9702_p3")
        kind_note = (
            " This is a practical exam question (Planning, Analysis & Evaluation) with no A/B/C/D options. Assign the primary experiment archetype code first (plus any secondary relevant code) and accurate skill format tags."
            if is_p5
            else (
                " This is an AS practical exam question (Advanced Practical Skills — whole experiment / investigation) with no A/B/C/D options. Assign the primary experiment archetype code first (plus any secondary relevant code) and accurate practical skill format tags."
                if is_p3
                else (
                    " This is a structured exam question (no A/B/C/D options). Focus on the economic concepts and analytical scope required by the prompt."
                    if (fmt_type == "structured" and "9708" in dom_name)
                    else (
                        " This is a structured exam question (no A/B/C/D options). Focus on the core scientific concepts, equations, and analytical steps required by the prompt."
                        if fmt_type == "structured"
                        else ""
                    )
                )
            )
        )
        syl_rule = (
            "1. syllabus: Choose 1 to 3 valid experiment archetype codes STRICTLY from the tree below (primary experiment archetype code first, plus any secondary relevant code). Never invent codes outside the tree."
            if (is_p5 or is_p3)
            else (
                "1. syllabus: Choose 1 to 3 valid codes STRICTLY from the official syllabus tree below (most specific primary outcome first). Never invent codes outside the tree."
                + (
                    " (Paper 1 questions use Section 1 MM1-MM8 / M1-M7; Paper 2 questions use Section 2 Arg/Prf/Err and/or Section 1 MM/M as applicable.)"
                    if schema.get("domain") == "tmua"
                    else ""
                )
            )
        )
        tree_hdr = (
            f"=== EXPERIMENT ARCHETYPE TREE ({subject_label}) ==="
            if (is_p5 or is_p3)
            else f"=== OFFICIAL SYLLABUS TREE ({subject_label}) ==="
        )
        return (
            f"You are an expert {exam_tag} ({subject_label}) curriculum and psychometrics tagger.{kind_note}\n"
            "For each question, return STRICT JSON ONLY (no markdown fences, no commentary) with this exact schema:\n"
            '{"syllabus": ["<code1>", ...], "format": ["<fmt1>", ...], '
            f'"vec": {{{vec_example}}}}}\n\n'
            "Rules:\n"
            f"{syl_rule}\n"
            f"2. format: 1 to 3 tags from [{fmt_vocab}].\n"
            f"3. vec: Integer scores 0 to 5 for each of the {len(dims)} orthogonal axes ({dims_csv}). Keep axes strictly orthogonal: score 0 when an axis is not involved, and do NOT conflate depth with trap or domain-specific axes.\n\n"
            "=== FORMAT VOCAB ===\n"
            f"{fmt_vocab}\n\n"
            f"=== {len(dims)} ORTHOGONAL DIMENSIONS (INTEGER 0-5) ===\n"
            + "\n".join(dim_lines)
            + f"\n\n{tree_hdr}\n"
            + syllabus_ref
        )

    dim_lines = []
    for d in dims:
        info = schema["dimensions"][d]
        r = info["rubric"]
        dim_lines.append(
            f"- {d} ({info['name']}): {info['description']}\n"
            f"  1={r['1']} | 3={r['3']} | 5={r['5']}"
        )

    anchor_lines: list[str] = []
    for aid, a in schema["anchors"].items():
        vec_str = ", ".join(f"{k}:{a['vec'][k]}" for k in dims)
        anchor_lines.append(f"- {aid} ({a['source_q']}): {a['summary']} [{vec_str}]")

    offset_example = ", ".join(f'"{d}": 0' for d in dims)
    return (
        f"You are an expert {subject_label} (Paper 1 MCQ) curriculum and psychometrics tagger.\n"
        "For each question, return STRICT JSON ONLY (no markdown fences, no commentary) with this exact schema:\n"
        '{"syllabus": ["<code1>", ...], "format": ["<fmt1>", ...], '
        f'"anchors": {{"A01": 0.6, ...}}, "offset": {{{offset_example}}}}}\n\n'
        "Rules:\n"
        "1. syllabus: 1 to 3 valid AS-Level codes from the syllabus tree below (most specific primary outcome first).\n"
        f"2. format: 1 to 3 tags from [{fmt_vocab}].\n"
        "3. anchors: Choose 1 to 3 benchmark anchors from A01-A08 whose cognitive/structural profile best matches the question; weights must be positive and sum to 1.0.\n"
        f"4. offset: Integer adjustments in [-2, 2] for each axis ({dims_csv}) relative to the weighted anchor vector. Keep dimensions orthogonal (do not inflate unrelated axes).\n\n"
        "=== FORMAT VOCAB ===\n"
        f"{fmt_vocab}\n\n"
        "=== 6 ORTHOGONAL DIMENSIONS (1.0-5.0) ===\n"
        + "\n".join(dim_lines)
        + "\n\n=== 8 BENCHMARK ANCHORS ===\n"
        + "\n".join(anchor_lines)
        + f"\n\n=== AS-LEVEL SYLLABUS TREE ({subject_label}) ===\n"
        + syllabus_ref
    )


def parse_md_file(md_path: Path) -> tuple[dict, str]:
    """Split a bank/*.md file into (frontmatter_dict, body_text)."""
    raw = md_path.read_text(encoding="utf-8")
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", raw, re.DOTALL)
    if not m:
        raise ValueError(f"Invalid YAML frontmatter in {md_path.name}")
    meta = yaml.safe_load(m.group(1)) or {}
    body = m.group(2).lstrip("\r\n")
    return meta, body


def write_md_file(md_path: Path, meta: dict, body: str) -> None:
    """Write updated YAML frontmatter while preserving body untouched."""
    yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, default_flow_style=False).strip()
    md_path.write_text(f"---\n{yaml_str}\n---\n\n{body}", encoding="utf-8")


def _is_span_shifted(span_txt: str) -> bool:
    """Return True if a single span uses CAIE's -29 shifted ToUnicode CMap."""
    if "8&/(6" in span_txt:
        return True
    has_ctrl = any(1 <= ord(c) <= 31 and c not in "\t\n\r\f\v" for c in span_txt)
    if not has_ctrl:
        return False
    has_normal_lower = any(98 <= ord(c) <= 122 for c in span_txt)
    return not has_normal_lower


def _decode_if_shifted(txt: str) -> str:
    """Decode CAIE span whose ToUnicode map is shifted by -29."""
    if _is_span_shifted(txt):
        return "".join(chr(ord(c) + 29) if 3 <= ord(c) <= 97 and c not in "\t\n\r\f\v" else c for c in txt)
    return txt.replace("\x03", " ")


_ocr_lock = threading.Lock()
_ocr_engine = None


def _rapidocr_fallback(png_path: Path) -> str:
    """Run RapidOCR on a PNG crop if available; never crash on failure."""
    global _ocr_engine
    if not png_path.is_file():
        return ""
    try:
        from rapidocr_onnxruntime import RapidOCR

        with _ocr_lock:
            if _ocr_engine is None:
                _ocr_engine = RapidOCR()
            res, _ = _ocr_engine(str(png_path))
        if not res:
            return ""
        return " ".join(str(item[1]).strip() for item in res if len(item) >= 2 and str(item[1]).strip())
    except Exception:
        return ""


def _is_garbled_text(txt: str) -> bool:
    """Return True if extracted text has shifted ToUnicode CMap / low ASCII ratio."""
    non_ws = re.sub(r"\s+", "", txt or "")
    if len(non_ws) < 10:
        return False
    if any(1 <= ord(c) <= 8 or 0x0372 <= ord(c) <= 0x037B for c in non_ws):
        return True
    ascii_ok = sum(1 for c in non_ws if c.isascii() and (c.isalnum() or c in ".,;:+-=()[]/%"))
    return (ascii_ok / len(non_ws)) < 0.45


def _extract_segs_text(segs: list, paper_id: str) -> str:
    raw_dir = DOMAIN_DIR / "raw"
    qp_dir = raw_dir / "qp"
    out: list[str] = []
    open_docs: dict[str, fitz.Document] = {}
    try:
        for seg in segs:
            seg_file = seg.get("file")
            key = seg_file or paper_id
            if key not in open_docs:
                if seg_file:
                    p1 = (raw_dir / seg_file).resolve()
                    p1_dom = (DOMAIN_DIR / seg_file).resolve()
                    p2 = qp_dir / seg_file
                    cand = p1 if p1.is_file() else (p1_dom if p1_dom.is_file() else (p2 if p2.is_file() else None))
                else:
                    p0 = qp_dir / f"{paper_id}.pdf"
                    cand = p0 if p0.is_file() else None
                if cand is not None:
                    open_docs[key] = fitz.open(cand)
            doc = open_docs.get(key)
            if doc is not None:
                p_idx = int(seg["page"])
                rect = fitz.Rect(seg["rect"])
                spans_out: list[str] = []
                for b in doc[p_idx].get_text("dict", clip=rect)["blocks"]:
                    if b["type"] != 0:
                        continue
                    for ln in b["lines"]:
                        ln_txt = "".join(_decode_if_shifted(sp["text"]) for sp in ln["spans"]).strip()
                        if ln_txt:
                            spans_out.append(ln_txt)
                txt = "\n".join(spans_out)
                if txt.strip():
                    out.append(txt.strip())
    finally:
        for d in open_docs.values():
            d.close()
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def _to_seg_dicts(raw_list: list | None) -> list[dict]:
    out: list[dict] = []
    for s in raw_list or []:
        if isinstance(s, dict) and "page" in s and "rect" in s:
            out.append(s)
        elif isinstance(s, (list, tuple)) and len(s) >= 5:
            out.append({"page": int(s[0]), "rect": [float(s[1]), float(s[2]), float(s[3]), float(s[4])]})
    return out


def extract_crop_text(qid: str, meta: dict) -> str:
    """Extract native PDF text from YAML crop/stem_crops+part_crops/crops/q_crops, with RapidOCR and ER fallbacks."""
    paper_id = re.sub(r"_q\d{2}(?:_[a-z])?$", "", qid)
    segs: list[dict] = []
    if isinstance(meta.get("crop"), list) and meta["crop"]:
        segs = _to_seg_dicts(meta["crop"])
    else:
        combined: list[dict] = []
        if isinstance(meta.get("stem_crops"), list) and meta["stem_crops"]:
            combined.extend(_to_seg_dicts(meta["stem_crops"]))
        if isinstance(meta.get("part_crops"), list) and meta["part_crops"]:
            combined.extend(_to_seg_dicts(meta["part_crops"]))
        elif isinstance(meta.get("crops"), list) and meta["crops"]:
            combined.extend(_to_seg_dicts(meta["crops"]))
        elif isinstance(meta.get("q_crops"), list) and meta["q_crops"]:
            combined.extend(_to_seg_dicts(meta["q_crops"]))
        seen_keys: set[tuple] = set()
        for seg in combined:
            rk = (int(seg["page"]), tuple(round(float(v), 1) for v in seg["rect"]))
            if rk not in seen_keys:
                seen_keys.add(rk)
                segs.append(seg)

    txt = _extract_segs_text(segs, paper_id) if segs else ""
    if len(txt.strip()) < 15:
        ocr_parts: list[str] = []
        pqid = str(meta.get("parent_qid") or "")
        if pqid and isinstance(meta.get("stem_crops"), list) and meta["stem_crops"]:
            st_ocr = _rapidocr_fallback(ASSETS_DIR / "q_crops" / f"{pqid}_stem.png")
            if st_ocr:
                ocr_parts.append(st_ocr)
        p_ocr = _rapidocr_fallback(ASSETS_DIR / "q_crops" / f"{qid}.png")
        if p_ocr:
            ocr_parts.append(p_ocr)
        if ocr_parts:
            txt = "\n".join(ocr_parts)
    if not txt or _is_garbled_text(txt):
        er_raw = meta.get("er_crop")
        if not er_raw and isinstance(meta.get("er_crops"), list) and meta["er_crops"]:
            m_er = re.match(r"^(\d{4}_[msw]\d{2})_qp_", paper_id)
            if m_er:
                er_raw = [
                    {"file": f"er/{m_er.group(1)}_er.pdf", "page": int(s[0]), "rect": [float(s[1]), float(s[2]), float(s[3]), float(s[4])]}
                    for s in meta["er_crops"]
                    if isinstance(s, (list, tuple)) and len(s) >= 5
                ]
        if isinstance(er_raw, list) and er_raw:
            er_txt = _extract_segs_text(er_raw, paper_id)
            if er_txt and not _is_garbled_text(er_txt):
                return er_txt
    return txt


def build_user_content(qid: str, body: str, meta: dict | None = None) -> list[dict]:
    """Build multimodal OpenAI-compatible user content list from question body, PDF crop text, and images."""
    parts = re.split(r"(?m)^##\s+Examiner's Report\s*$", body, maxsplit=1)
    q_body = parts[0].strip()
    er_text = parts[1].strip() if len(parts) > 1 else ""

    # Check if body has real stem text beyond image markdown links
    stripped_body = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", q_body).strip()
    prompt_text = f"Question ID: {qid}"
    if meta and meta.get("series"):
        prompt_text += f" | Series: {meta['series']}"
    if stripped_body:
        prompt_text += f"\n\n=== QUESTION MARKDOWN ===\n{q_body}"
    elif meta:
        crop_txt = extract_crop_text(qid, meta)
        if crop_txt:
            prompt_text += f"\n\n=== QUESTION TEXT (FROM PDF CROP) ===\n{crop_txt}"
    if er_text:
        prompt_text += f"\n\n=== EXAMINER REPORT SNIPPET ===\n{er_text}"

    content: list[dict] = [{"type": "text", "text": prompt_text}]

    for img_name in re.findall(r"!\[[^\]]*\]\(\.\./assets/([^)]+)\)", q_body):
        img_path = ASSETS_DIR / img_name
        if img_path.is_file():
            raw_bytes = img_path.read_bytes()
            try:
                from io import BytesIO
                from PIL import Image

                with Image.open(BytesIO(raw_bytes)) as im:
                    if max(im.width, im.height) > 4000:
                        scale = 4000.0 / float(max(im.width, im.height))
                        nw = max(1, int(im.width * scale))
                        nh = max(1, int(im.height * scale))
                        buf = BytesIO()
                        im.resize((nw, nh), Image.LANCZOS).save(buf, format="PNG")
                        raw_bytes = buf.getvalue()
            except Exception:
                pass
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{b64}"},
                }
            )
    return content


def call_deepseek_tagger(
    system_prompt: str,
    user_content: list[dict],
    api_key: str,
) -> tuple[dict, dict]:
    """Call DeepSeek chat completions with retries; return (parsed_json, usage_dict)."""
    sess = get_session()
    payload = {
        "model": MODEL_NAME,
        "temperature": 0.0,
        "thinking": {"type": "disabled"},
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    last_err = ""
    for attempt in range(3):
        try:
            resp = sess.post(CHAT_ENDPOINT, headers=headers, json=payload, timeout=90)
            if resp.status_code == 200:
                res = resp.json()
                raw_msg = res["choices"][0]["message"]["content"].strip()
                raw_msg = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_msg, flags=re.DOTALL).strip()
                parsed = json.loads(raw_msg)
                return parsed, res.get("usage", {})
            last_err = f"HTTP {resp.status_code}: {resp.text[:300]}"
            if resp.status_code not in (429, 500, 502, 503, 504):
                break
        except (requests.RequestException, json.JSONDecodeError, KeyError) as exc:
            last_err = str(exc)
        if attempt < 2:
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Tagging API failed: {last_err}")


def validate_syllabus_list(raw_codes: list, valid_codes: set[str]) -> list[str]:
    """Validate syllabus codes against syllabus_tree.json with parent fallback."""
    out: list[str] = []
    for c in raw_codes if isinstance(raw_codes, list) else []:
        code = str(c).strip()
        if code in valid_codes:
            if code not in out:
                out.append(code)
            continue
        # Fallback to subtopic (X.Y) or topic (X)
        parts = code.split(".")
        if len(parts) >= 2 and f"{parts[0]}.{parts[1]}" in valid_codes:
            fb = f"{parts[0]}.{parts[1]}"
            if fb not in out:
                out.append(fb)
        elif parts and parts[0] in valid_codes:
            fb = parts[0]
            if fb not in out:
                out.append(fb)
    return out[:3] if out else ["1"]


def validate_archetypes_list(raw_codes: list, valid_codes: set[str]) -> tuple[list[str], list[str]]:
    """Validate closed-set archetype codes (01-12); return (valid_list, invalid_raw_list)."""
    out: list[str] = []
    invalid: list[str] = []
    for c in raw_codes if isinstance(raw_codes, list) else [raw_codes]:
        s = str(c).strip()
        if not s:
            continue
        m = re.match(r"^(\d{1,2})(?:\b|[.\s:-])", s)
        code = m.group(1).zfill(2) if m else s
        if code in valid_codes:
            if code not in out:
                out.append(code)
        else:
            invalid.append(s)
    return out[:2], invalid


def synthesize_metadata(
    meta: dict,
    tag_json: dict,
    schema: dict,
    valid_codes: set[str],
    *,
    has_er: bool,
) -> dict:
    """Validate LLM JSON, compute weighted vec, and merge into existing YAML without dropping fields."""
    dims = list(schema["dimensions"].keys())
    fmt_vocab = set(schema["format_vocab"])
    raw_fmt = tag_json.get("format", [])
    fmt = [str(f).strip() for f in (raw_fmt if isinstance(raw_fmt, list) else []) if str(f).strip() in fmt_vocab]
    if not fmt:
        fmt = ["text"]

    if schema.get("taxonomy_source") == "induced_archetypes":
        raw_arch = tag_json.get("archetypes") or tag_json.get("syllabus") or []
        archetypes, invalid = validate_archetypes_list(raw_arch, valid_codes)
        if not archetypes or invalid:
            raise ValueError(f"Out-of-set archetypes: raw={raw_arch!r}, invalid={invalid!r}")
        raw_vec = tag_json.get("vec", {})
        vec: dict[str, int] = {}
        for d in dims:
            try:
                val = int(round(float(raw_vec.get(d, 0)))) if isinstance(raw_vec, dict) else 0
            except (TypeError, ValueError):
                val = 0
            vec[d] = max(0, min(5, val))

        updated = dict(meta)
        updated["syllabus"] = archetypes
        updated["format"] = fmt
        updated["vec"] = vec
        updated["vec_ver"] = 1
        return updated

    if schema.get("taxonomy_source") == "official_syllabus" and not schema.get("anchors"):
        raw_syl = tag_json.get("syllabus", [])
        syllabus = validate_syllabus_list(raw_syl, valid_codes)
        # Ensure we didn't fall back to invalid "1" when valid_codes doesn't contain "1"
        if not syllabus or any(c not in valid_codes for c in syllabus):
            raise ValueError(f"Out-of-set syllabus codes: raw={raw_syl!r}")
        raw_vec = tag_json.get("vec", {})
        vec_esat: dict[str, int] = {}
        for d in dims:
            try:
                val = int(round(float(raw_vec.get(d, 0)))) if isinstance(raw_vec, dict) else 0
            except (TypeError, ValueError):
                val = 0
            vec_esat[d] = max(0, min(5, val))

        updated = dict(meta)
        updated["syllabus"] = syllabus
        if "primary_syllabus" in meta:
            updated["primary_syllabus"] = syllabus[0]
        if "secondary_syllabus" in meta:
            updated["secondary_syllabus"] = syllabus[1:]
        updated["format"] = fmt
        updated["vec"] = vec_esat
        updated["vec_ver"] = 1
        return updated

    syllabus = validate_syllabus_list(tag_json.get("syllabus", []), valid_codes)

    # Normalize anchor weights to sum to 1.0
    anchors_schema = schema["anchors"]
    raw_anchors = tag_json.get("anchors", {})
    clean_anchors: dict[str, float] = {}
    if isinstance(raw_anchors, dict):
        for k, v in raw_anchors.items():
            if k in anchors_schema:
                try:
                    w = float(v)
                    if w > 0:
                        clean_anchors[k] = w
                except (TypeError, ValueError):
                    pass
    if not clean_anchors:
        print(
            f"[WARN] {meta.get('id')}: anchor mismatch/empty (raw_anchors={raw_anchors!r}); "
            "falling back to A01=1.0",
            flush=True,
        )
        clean_anchors = {"A01": 1.0}
    top_anchors = dict(sorted(clean_anchors.items(), key=lambda kv: -kv[1])[:3])
    total_w = sum(top_anchors.values())
    norm_anchors = {k: round(v / total_w, 4) for k, v in top_anchors.items()}
    keys_list = list(norm_anchors.keys())
    if len(keys_list) > 1:
        norm_anchors[keys_list[-1]] = round(1.0 - sum(norm_anchors[k] for k in keys_list[:-1]), 4)

    raw_offset = tag_json.get("offset", {})
    offset: dict[str, int] = {}
    for d in dims:
        try:
            val = int(round(float(raw_offset.get(d, 0)))) if isinstance(raw_offset, dict) else 0
        except (TypeError, ValueError):
            val = 0
        offset[d] = max(-2, min(2, val))

    vec_caie: dict[str, float] = {}
    for d in dims:
        base = sum(norm_anchors[aid] * float(anchors_schema[aid]["vec"][d]) for aid in norm_anchors)
        vec_caie[d] = round(min(5.0, max(1.0, base + offset[d])), 2)

    updated = dict(meta)
    updated["id"] = meta.get("id")
    updated["domain"] = meta.get("domain", schema["domain"])
    if "answer" in meta:
        updated["answer"] = meta.get("answer")
    updated["syllabus"] = syllabus
    if "primary_syllabus" in meta:
        updated["primary_syllabus"] = syllabus[0]
    if "secondary_syllabus" in meta:
        updated["secondary_syllabus"] = syllabus[1:]
    updated["format"] = fmt
    updated["anchors"] = norm_anchors
    updated["offset"] = offset
    updated["vec"] = vec_caie
    updated["vec_ver"] = int(schema.get("vec_ver", 1))
    return updated


def process_one_question(
    md_path: Path,
    schema: dict,
    valid_codes: set[str],
    system_prompt: str,
    api_key: str,
    skip_tagged: bool,
    force_overwrite_manual: bool = False,
) -> tuple[str, str, dict]:
    """Process one question .md file; returns (qid, status, usage)."""
    meta, body = parse_md_file(md_path)
    qid = str(meta.get("id") or md_path.stem)

    target_vec_ver = 1 if (schema.get("taxonomy_source") == "induced_archetypes" or not schema.get("anchors")) else int(schema.get("vec_ver", 1))
    if meta.get("locked") is True:
        return qid, "locked", {}
    if meta.get("manual_verified") is True and not force_overwrite_manual and skip_tagged:
        return qid, "skipped", {}
    if skip_tagged and "vec" in meta and meta.get("syllabus") and meta.get("vec_ver") == target_vec_ver:
        return qid, "skipped", {}

    has_er = bool(re.search(r"(?m)^##\s+Examiner's Report\s*$", body))
    user_content = build_user_content(qid, body, meta)
    total_usage: dict[str, int] = {}
    last_exc: Exception | None = None
    for attempt in range(2):
        tag_json, usage = call_deepseek_tagger(system_prompt, user_content, api_key)
        for k, v in usage.items():
            if isinstance(v, (int, float)):
                total_usage[k] = total_usage.get(k, 0) + int(v)
        try:
            updated_meta = synthesize_metadata(meta, tag_json, schema, valid_codes, has_er=has_er)
            if meta.get("manual_verified") is True and not force_overwrite_manual:
                if "syllabus" in meta:
                    updated_meta["syllabus"] = meta["syllabus"]
                if "out_of_spec" in meta:
                    updated_meta["out_of_spec"] = meta["out_of_spec"]
                if "answer" in meta:
                    updated_meta["answer"] = meta["answer"]
                updated_meta["manual_verified"] = True
                if "manual_verified_at" in meta:
                    updated_meta["manual_verified_at"] = meta["manual_verified_at"]
            write_md_file(md_path, updated_meta, body)
            return qid, "tagged", total_usage
        except ValueError as exc:
            last_exc = exc
            if attempt == 0:
                user_content = list(user_content) + [
                    {"type": "text", "text": f"Previous output invalid ({exc}). Return ONLY valid closed-set codes from the provided list."}
                ]
    raise RuntimeError(f"Metadata synthesis failed for {qid}: {last_exc}")


def pearson_corr(xs: list[float], ys: list[float]) -> float:
    n = len(xs)
    if n < 2:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    dy = math.sqrt(sum((y - my) ** 2 for y in ys))
    return num / (dx * dy) if dx > 0 and dy > 0 else 0.0


def run_orthogonality_gate(md_files: list[Path], schema: dict) -> bool:
    """Compute 6x6 Pearson correlation matrix and Top-3 nearest neighbors; return True if |r| <= 0.65."""
    dims = list(schema["dimensions"].keys())
    target_ver = 1 if (schema.get("taxonomy_source") == "induced_archetypes" or not schema.get("anchors")) else int(schema.get("vec_ver", 1))
    records: list[dict] = []
    for p in md_files:
        meta, _ = parse_md_file(p)
        if "vec" in meta and meta.get("vec_ver") == target_ver:
            records.append(meta)

    if not records:
        print("\n[ORTHO] No tagged vectors found for current vec_ver.")
        return False

    print(f"\n=== 6x6 Pearson Correlation Matrix (N={len(records)}, vec_ver={target_ver}) ===")
    header = "        " + " ".join(f"{d:>7}" for d in dims)
    print(header)
    high_corr: list[tuple[str, str, float]] = []
    all_pairs: list[tuple[str, str, float]] = []
    for i, d1 in enumerate(dims):
        xs = [float(r["vec"][d1]) for r in records]
        row_vals = []
        for j, d2 in enumerate(dims):
            ys = [float(r["vec"][d2]) for r in records]
            corr = pearson_corr(xs, ys)
            row_vals.append(f"{corr:>7.3f}")
            if i < j:
                all_pairs.append((d1, d2, corr))
                if abs(corr) > 0.65:
                    high_corr.append((d1, d2, corr))
        print(f"{d1:<7} " + " ".join(row_vals))

    all_pairs.sort(key=lambda t: -abs(t[2]))
    if all_pairs:
        print(f"Max |r| = {abs(all_pairs[0][2]):.3f} | Top 3 pairs: {[(a, b, round(c, 3)) for a, b, c in all_pairs[:3]]}")

    if high_corr:
        print(f"\n[FAIL] Off-diagonal pairs with |r| > 0.65: {high_corr}")
    else:
        print("\n[PASS] All off-diagonal |r| <= 0.65 (6 dimensions are orthogonal).")

    by_id = {r["id"]: r for r in records}
    probes = [a["source_q"] for a in list(schema.get("anchors", {}).values())[:3] if a.get("source_q") in by_id]
    if not probes:
        probes = [r["id"] for r in records[:3]]
    print("\n=== Top-3 Nearest Neighbors (Euclidean Distance) ===")
    for pid in probes:
        if pid not in by_id:
            continue
        target = by_id[pid]
        tv = target["vec"]
        dists = []
        for other in records:
            if other["id"] == pid:
                continue
            ov = other["vec"]
            dist = math.sqrt(sum((float(tv[d]) - float(ov[d])) ** 2 for d in dims))
            dists.append((dist, other))
        dists.sort(key=lambda t: t[0])
        print(f"\nProbe {pid} | syllabus={target.get('syllabus')} | vec={tv}")
        for rank, (dist, nb) in enumerate(dists[:3], start=1):
            print(f"  #{rank} {nb['id']} (dist={dist:.3f}) | syllabus={nb.get('syllabus')} | vec={nb['vec']}")

    return not high_corr


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Batch-tag CAIE Paper 1 questions via DeepSeek.")
    parser.add_argument("--domain", default="caie_9702_p1", help="Target domain under domains/ (default: caie_9702_p1).")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--papers", nargs="+", help="Paper IDs (e.g. 9702_s23_qp_12 9702_w23_qp_12)")
    group.add_argument("--qids", nargs="+", help="Explicit question IDs (e.g. ipc_2022_q01 spc_2024_q05)")
    group.add_argument("--all", action="store_true", help="Tag all .md files in bank/")
    parser.add_argument("--skip-tagged", action="store_true", help="Skip questions that already have vec.")
    parser.add_argument("--force-overwrite-manual", action="store_true", help="Allow overwriting manual_verified syllabus/answer/out_of_spec.")
    parser.add_argument("--validate-orthogonality", action="store_true", help="Run 6x6 correlation & NN check.")
    parser.add_argument("--workers", type=int, default=8, help="Concurrent ThreadPoolExecutor workers.")
    parser.add_argument("--limit", type=int, default=0, help="Process at most N files (0 = all).")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    configure_domain(args.domain)
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    syllabus_tree = json.loads(SYLLABUS_PATH.read_text(encoding="utf-8"))
    valid_codes, syllabus_ref = build_valid_syllabus_codes(syllabus_tree)
    system_prompt = build_static_system_prompt(schema, syllabus_ref, str(syllabus_tree.get("syllabus", args.domain)))

    if args.all:
        md_files = sorted(BANK_DIR.glob("*.md"))
    elif args.qids:
        md_files = sorted(BANK_DIR / f"{q.removesuffix('.md')}.md" for q in args.qids if (BANK_DIR / f"{q.removesuffix('.md')}.md").is_file())
    else:
        paper_ids = [p.removesuffix(".pdf") for p in args.papers]
        md_files = sorted(p for pid in paper_ids for p in BANK_DIR.glob(f"{pid}_q*.md"))

    if not md_files:
        print("No matching .md files found.")
        return 1

    if args.limit > 0:
        md_files = md_files[: args.limit]

    api_key = load_deepseek_api_key()
    counts = {"tagged": 0, "skipped": 0, "locked": 0, "error": 0}
    usage_totals = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "prompt_cache_hit_tokens": 0,
        "prompt_cache_miss_tokens": 0,
    }
    errors: list[str] = []

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = {
            pool.submit(
                process_one_question,
                md_path,
                schema,
                valid_codes,
                system_prompt,
                api_key,
                args.skip_tagged,
                args.force_overwrite_manual,
            ): md_path
            for md_path in md_files
        }
        for idx, fut in enumerate(as_completed(futures), start=1):
            md_path = futures[fut]
            try:
                qid, status, usage = fut.result()
                counts[status] += 1
                for k in usage_totals:
                    usage_totals[k] += int(usage.get(k, 0))
                if idx % 20 == 0 or idx == len(md_files):
                    print(f"[{idx}/{len(md_files)}] {qid} -> {status}", flush=True)
            except Exception as exc:
                counts["error"] += 1
                err_msg = f"{md_path.name}: {exc}"
                errors.append(err_msg)
                print(f"[ERR] {err_msg}", flush=True)

    print(
        f"\nTagging complete: tagged={counts['tagged']}, skipped={counts['skipped']}, "
        f"locked={counts['locked']}, errors={counts['error']}"
    )
    print(f"Token usage: {json.dumps(usage_totals)}")
    if errors:
        print(f"Errors ({len(errors)}): {errors[:10]}")

    ortho_ok = True
    if args.validate_orthogonality:
        ortho_ok = run_orthogonality_gate(md_files, schema)

    return 1 if (errors or not ortho_ok) else 0


if __name__ == "__main__":
    sys.exit(main())
