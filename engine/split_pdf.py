#!/usr/bin/env python3
"""Split CAIE 9702 Paper 1 PDFs into denoised pages, DeepSeek OCR text, 300 DPI PNGs, and Markdown files."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import pymupdf
import requests
import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DOMAIN = "caie_9702_p1"
SUBJECT = "9702"
DOMAIN_DIR = PROJECT_ROOT / "domains" / DOMAIN
RAW_DIR = DOMAIN_DIR / "raw"
CACHE_DIR = DOMAIN_DIR / "_cache"
DENOISED_DIR = CACHE_DIR / "denoised"
OCR_RAW_DIR = CACHE_DIR / "ocr_raw"
LAYOUT_PROFILE_PATH = CACHE_DIR / "layout_profile.json"
SPLIT_LINT_REPORT_PATH = CACHE_DIR / "split_lint_report.json"
ASSETS_DIR = DOMAIN_DIR / "assets"
BANK_DIR = DOMAIN_DIR / "bank"


def configure_domain(domain: str, subject: str) -> None:
    """Configure module-level paths and subject code for the target domain."""
    global DOMAIN, SUBJECT, DOMAIN_DIR, RAW_DIR, CACHE_DIR, DENOISED_DIR, OCR_RAW_DIR
    global LAYOUT_PROFILE_PATH, SPLIT_LINT_REPORT_PATH, ASSETS_DIR, BANK_DIR
    DOMAIN = domain.strip()
    SUBJECT = subject.strip()
    DOMAIN_DIR = PROJECT_ROOT / "domains" / DOMAIN
    RAW_DIR = DOMAIN_DIR / "raw"
    CACHE_DIR = DOMAIN_DIR / "_cache"
    DENOISED_DIR = CACHE_DIR / "denoised"
    OCR_RAW_DIR = CACHE_DIR / "ocr_raw"
    LAYOUT_PROFILE_PATH = CACHE_DIR / "layout_profile.json"
    SPLIT_LINT_REPORT_PATH = CACHE_DIR / "split_lint_report.json"
    ASSETS_DIR = DOMAIN_DIR / "assets"
    BANK_DIR = DOMAIN_DIR / "bank"

OCR_ENDPOINT = "https://api.deepseek.com/v1/tools/ocr"
CROP_TOP_Y = 52.0
CROP_BOTTOM_Y = 740.0
DPI = 300
FIGURE_PAD_PT = 8.0
MERGE_GAP_X_PT = 30.0
MERGE_GAP_Y_PT = 18.0
LABEL_ABSORB_PT = 20.0

REF_BOX_RE = re.compile(
    r"<｜ref｜>(?P<ref>[^<]+)<｜/ref｜><｜box｜>\[\[(?P<box>[^\]]+)\]\]<｜/box｜>"
)


@dataclass
class OcrBlock:
    page_idx: int
    ref: str
    box: tuple[float, float, float, float]
    text: str


@dataclass
class QuestionBand:
    qnum: int
    page_idx: int
    y_start: float
    y_end: float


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


def decode_if_shifted(txt: str) -> str:
    """Decode CAIE PDFs whose ToUnicode map is shifted by -29 (for a single span or line)."""
    if any(1 <= ord(c) <= 31 for c in txt):
        return "".join(chr(ord(c) + 29) if 1 <= ord(c) <= 97 else c for c in txt)
    return txt


def extract_decoded_lines(page: pymupdf.Page) -> list[tuple[float, float, str]]:
    """Return [(x0, y0, decoded_text)] for all non-empty lines, decoding each span individually."""
    out: list[tuple[float, float, str]] = []
    for b in page.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        for line in b["lines"]:
            txt = "".join(decode_if_shifted(s["text"]) for s in line["spans"]).strip()
            if txt:
                out.append((float(line["bbox"][0]), float(line["bbox"][1]), txt))
    return out


def is_skip_page(page: pymupdf.Page, page_idx: int) -> bool:
    """Return True if page is Cover, Data/Formulae/Values/Periodic Table, or BLANK PAGE."""
    if page_idx == 0:
        return True
    raw_txt = page.get_text("text")
    dec_lines = extract_decoded_lines(page)
    lines = [t for _, _, t in dec_lines]
    joined = "\n".join(lines)
    head_txt = "\n".join(lines[:8])

    if "BLANK PAGE" in raw_txt or "BLANK PAGE" in joined:
        return True
    if (
        "Important values, constants and standards" in raw_txt
        or "Important values, constants and standards" in joined
    ):
        return True
    if "The Periodic Table of Elements" in raw_txt or "The Periodic Table of Elements" in joined:
        return True

    has_q1 = False
    has_qnum = False
    for x0, y0, dec_line in dec_lines:
        if CROP_TOP_Y <= y0 <= CROP_BOTTOM_Y and x0 < 88:
            m = re.match(r"^(\d{1,2})(?:\s+.*)?$", dec_line)
            if m and 1 <= int(m.group(1)) <= 40:
                has_qnum = True
                if m.group(1) == "1":
                    has_q1 = True

    if (
        "Permission to reproduce items" in raw_txt or "Permission to reproduce items" in joined
    ) and not has_qnum:
        return True
    if has_qnum:
        return False

    if page_idx in (1, 2) and not has_q1 and any(k in head_txt for k in ("Data", "Formulae", "Constants")):
        return True
    if page_idx >= 14 and len(page.get_drawings()) == 0 and len(lines) <= 8:
        return True
    return False


def build_denoised_pdf(qp_path: Path, out_path: Path) -> list[int]:
    """Strip cover, data/formulae, blank pages, and crop header/footer; return kept 0-based page indices."""
    src = pymupdf.open(qp_path)
    out = pymupdf.open()
    kept_indices: list[int] = []
    for idx, page in enumerate(src):
        if is_skip_page(page, idx):
            continue
        out.insert_pdf(src, from_page=idx, to_page=idx)
        dst_page = out[-1]
        dst_page.set_cropbox(pymupdf.Rect(0, CROP_TOP_Y, dst_page.rect.width, CROP_BOTTOM_Y))
        kept_indices.append(idx)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out.save(out_path)
    out.close()
    src.close()
    return kept_indices


def extract_layout_profile(qp_path: Path, out_path: Path) -> None:
    """Extract physical layout metrics from a QP PDF into layout_profile.json."""
    doc = pymupdf.open(qp_path)
    sample_page = doc[3] if len(doc) > 3 else doc[0]
    width, height = float(sample_page.rect.width), float(sample_page.rect.height)

    fonts: Counter[tuple[str, float]] = Counter()
    body_x_positions: list[float] = []
    qnum_x_positions: list[float] = []
    max_x1 = 0.0

    for idx in range(2, min(len(doc), 10)):
        page = doc[idx]
        if is_skip_page(page, idx):
            continue
        for b in page.get_text("dict")["blocks"]:
            if b["type"] != 0:
                continue
            for line in b["lines"]:
                y0, y1 = line["bbox"][1], line["bbox"][3]
                if y0 < CROP_TOP_Y or y1 > CROP_BOTTOM_Y:
                    continue
                x0, x1 = line["bbox"][0], line["bbox"][2]
                max_x1 = max(max_x1, x1)
                txt = "".join(s["text"] for s in line["spans"]).strip()
                for s in line["spans"]:
                    if s["text"].strip():
                        fonts[(s["font"], round(float(s["size"]), 1))] += len(s["text"].strip())
                if x0 < 88 and len(txt) <= 3:
                    qnum_x_positions.append(round(x0, 1))
                elif 88 <= x0 <= 110:
                    body_x_positions.append(round(x0, 1))

    primary_font, primary_size = fonts.most_common(1)[0][0] if fonts else ("Arial", 10.3)
    q_indent = round(min(qnum_x_positions), 1) if qnum_x_positions else 72.8
    b_indent = round(min(body_x_positions), 1) if body_x_positions else 92.8
    right_margin = round(width - max_x1, 1) if max_x1 > 0 else 70.0

    profile = {
        "source_paper": qp_path.name,
        "page_width_pt": width,
        "page_height_pt": height,
        "crop_top_y_pt": CROP_TOP_Y,
        "crop_bottom_y_pt": CROP_BOTTOM_Y,
        "margins_pt": {
            "left": q_indent,
            "right": right_margin,
            "top": CROP_TOP_Y,
            "bottom": round(height - CROP_BOTTOM_Y, 1),
        },
        "primary_body_font": primary_font,
        "primary_body_font_size_pt": primary_size,
        "question_number_x_indent_pt": q_indent,
        "body_x_indent_pt": b_indent,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    doc.close()


def _post_ocr_bytes(pdf_bytes: bytes, filename: str, api_key: str) -> dict:
    """POST PDF bytes to DeepSeek OCR API with retries."""
    import time

    sess = requests.Session()
    sess.trust_env = False
    last_err = ""
    for attempt in range(3):
        try:
            resp = sess.post(
                OCR_ENDPOINT,
                headers={"Authorization": f"Bearer {api_key}"},
                data={"purpose": "rich_layout_recognition"},
                files={"file": (filename, pdf_bytes, "application/pdf")},
                timeout=180,
            )
            if resp.status_code == 200:
                return resp.json()
            last_err = f"HTTP {resp.status_code}: {resp.text[:300]}"
            if resp.status_code not in (429, 500, 502, 503, 504):
                break
        except requests.RequestException as exc:
            last_err = str(exc)
        if attempt < 2:
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"DeepSeek OCR failed for {filename}: {last_err}")


def call_deepseek_ocr(
    denoised_pdf: Path, cache_json: Path, api_key: str, *, cache_only: bool = False
) -> dict:
    """Call DeepSeek OCR API (or load from cache) and backfill any empty OCR pages."""
    if cache_json.is_file():
        data = json.loads(cache_json.read_text(encoding="utf-8"))
    elif cache_only:
        raise FileNotFoundError(f"OCR cache missing in --re-crop mode: {cache_json}")
    else:
        data = _post_ocr_bytes(denoised_pdf.read_bytes(), denoised_pdf.name, api_key)
        cache_json.parent.mkdir(parents=True, exist_ok=True)
        cache_json.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    if not cache_only:
        pages = data.get("pages", [])
        empty_indices = [
            i
            for i, p in enumerate(pages)
            if not p.get("text", "").strip() or p.get("finish_reason") != "stop"
        ]
        if empty_indices:
            src_doc = pymupdf.open(denoised_pdf)
            updated = False
            for idx in empty_indices:
                if idx >= len(src_doc):
                    continue
                single = pymupdf.open()
                single.insert_pdf(src_doc, from_page=idx, to_page=idx)
                single_bytes = single.tobytes()
                single.close()
                for _ in range(2):
                    sub = _post_ocr_bytes(single_bytes, f"{denoised_pdf.stem}_p{idx}.pdf", api_key)
                    sub_pages = sub.get("pages", [])
                    if sub_pages and sub_pages[0].get("text", "").strip():
                        pages[idx]["text"] = sub_pages[0]["text"]
                        extra_toks = int(sub.get("usage", {}).get("total_tokens", 0))
                        data.setdefault("usage", {})["total_tokens"] = (
                            int(data.get("usage", {}).get("total_tokens", 0)) + extra_toks
                        )
                        updated = True
                        break
            src_doc.close()
            if updated:
                cache_json.write_text(
                    json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
                )
    return data


def parse_ocr_blocks(ocr_data: dict) -> list[OcrBlock]:
    """Parse DeepSeek OCR pages[].text into ordered OcrBlock items."""
    blocks: list[OcrBlock] = []
    for page_obj in ocr_data.get("pages", []):
        p_idx = int(page_obj.get("index", 0))
        raw_text = page_obj.get("text", "")
        matches = list(REF_BOX_RE.finditer(raw_text))
        for i, m in enumerate(matches):
            start = m.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(raw_text)
            coords = [float(x.strip()) for x in m.group("box").split(",")]
            if len(coords) != 4:
                continue
            content = raw_text[start:end].strip()
            blocks.append(
                OcrBlock(
                    page_idx=p_idx,
                    ref=m.group("ref").strip().lower(),
                    box=(coords[0], coords[1], coords[2], coords[3]),
                    text=content,
                )
            )
    return blocks


def group_blocks_by_question(blocks: list[OcrBlock], q_count: int = 40) -> dict[int, list[OcrBlock]]:
    """Group OCR blocks sequentially into questions 1..q_count, tolerating a skipped OCR number."""
    questions: dict[int, list[OcrBlock]] = {}
    expected_q = 1
    current_q: int | None = None

    for blk in blocks:
        if blk.ref != "image" and expected_q <= q_count and blk.box[0] < 160:
            m = re.match(r"^(?:#+\s*)?(\d{1,2})\b[\s.:)]*(.*)$", blk.text, re.DOTALL)
            if m:
                qnum = int(m.group(1))
                if qnum == expected_q or (
                    expected_q < qnum <= min(q_count, expected_q + 2) and blk.box[0] < 160
                ):
                    current_q = qnum
                    expected_q = qnum + 1
                    questions.setdefault(current_q, [])
                    cleaned_text = m.group(2).strip()
                    if cleaned_text:
                        questions[current_q].append(
                            OcrBlock(blk.page_idx, blk.ref, blk.box, cleaned_text)
                        )
                    continue

        if current_q is not None:
            questions[current_q].append(blk)

    return questions


def group_blocks_by_bands(
    blocks: list[OcrBlock],
    q_bands: dict[int, QuestionBand],
    kept_indices: list[int],
    q_count: int = 40,
) -> dict[int, list[OcrBlock]]:
    """Fallback grouper mapping OCR blocks to PyMuPDF QuestionBands via normalized y-coordinates."""
    by_page: dict[int, list[QuestionBand]] = {}
    for band in q_bands.values():
        by_page.setdefault(band.page_idx, []).append(band)
    for page_bands in by_page.values():
        page_bands.sort(key=lambda b: b.y_start)

    questions: dict[int, list[OcrBlock]] = {q: [] for q in range(1, q_count + 1)}
    for blk in blocks:
        if not (0 <= blk.page_idx < len(kept_indices)):
            continue
        orig_page = kept_indices[blk.page_idx]
        page_bands = by_page.get(orig_page)
        if not page_bands:
            continue
        y_mid_pdf = CROP_TOP_Y + ((blk.box[1] + blk.box[3]) / 2000.0) * (CROP_BOTTOM_Y - CROP_TOP_Y)
        chosen = None
        for b in page_bands:
            if b.y_start - 8.0 <= y_mid_pdf <= b.y_end + 8.0:
                chosen = b
                break
        if chosen is None:
            chosen = min(
                page_bands,
                key=lambda b: min(abs(y_mid_pdf - b.y_start), abs(y_mid_pdf - b.y_end)),
            )

        qnum = chosen.qnum
        if blk.ref != "image" and not questions[qnum] and blk.box[0] < 160:
            m = re.match(rf"^(?:#+\s*)?{qnum}\b[\s.:)]*(.*)$", blk.text, re.DOTALL)
            if m:
                cleaned = m.group(1).strip()
                if cleaned:
                    questions[qnum].append(OcrBlock(blk.page_idx, blk.ref, blk.box, cleaned))
                continue
        questions[qnum].append(blk)

    return questions


def has_text_options(q_blocks: list[OcrBlock]) -> bool:
    """Return True if the question already has text-based A/B/C/D options."""
    joined = "\n".join(b.text for b in q_blocks if b.ref != "image")
    if "\\chemfig" in joined:
        return False
    if "<table" in joined.lower() or re.search(r"\|[-:]+\|", joined):
        return True
    found = sum(
        1 for opt in ("A", "B", "C", "D") if re.search(rf"(?m)(?:^|\s){opt}(?:\s+\S|$)", joined)
    )
    return found >= 3


def question_has_markdown_table(q_blocks: list[OcrBlock]) -> bool:
    """Return True if OCR blocks for this question already contain an HTML or pipe table."""
    for b in q_blocks:
        if b.ref == "image":
            continue
        if "<table" in b.text.lower() or re.search(r"\|[-:]+\|", b.text):
            return True
    return False


def question_has_math_fraction(q_blocks: list[OcrBlock]) -> bool:
    """Return True if OCR blocks for this question contain LaTeX fractions or display math."""
    for b in q_blocks:
        if b.ref != "image" and ("\\frac" in b.text or "$$" in b.text):
            return True
    return False


def find_question_bands(doc: pymupdf.Document, q_count: int = 40) -> dict[int, QuestionBand]:
    """Locate exact [y_start, y_end] bands for questions 1..q_count on original QP PDF pages."""
    bands: dict[int, QuestionBand] = {}
    seen: set[int] = set()

    for page_idx, page in enumerate(doc):
        if is_skip_page(page, page_idx):
            continue
        starts: list[tuple[int, float]] = []
        for x0, y0, dec in extract_decoded_lines(page):
            if not (60.0 <= x0 <= 86.0 and CROP_TOP_Y < y0 < CROP_BOTTOM_Y):
                continue
            m = re.match(r"^(\d{1,2})(?:\s+.*)?$", dec)
            if m:
                qnum = int(m.group(1))
                if 1 <= qnum <= q_count and qnum not in seen:
                    seen.add(qnum)
                    starts.append((qnum, y0))

        starts.sort(key=lambda t: t[1])
        for i, (qnum, y_start) in enumerate(starts):
            y_end = starts[i + 1][1] - 4.0 if i + 1 < len(starts) else CROP_BOTTOM_Y
            bands[qnum] = QuestionBand(
                qnum=qnum,
                page_idx=page_idx,
                y_start=max(CROP_TOP_Y, y_start),
                y_end=min(CROP_BOTTOM_Y, y_end),
            )

    if len(bands) != q_count:
        raise RuntimeError(f"Expected {q_count} question bands, found {len(bands)}: {sorted(bands)}")
    return bands


def union_rects(a: pymupdf.Rect, b: pymupdf.Rect) -> pymupdf.Rect:
    """Manual union that never drops 0-width vertical or 0-height horizontal lines."""
    return pymupdf.Rect(
        min(a.x0, b.x0),
        min(a.y0, b.y0),
        max(a.x1, b.x1),
        max(a.y1, b.y1),
    )


def drawing_has_non_grid_geometry(drawing: dict) -> bool:
    """Return True if drawing has curves, quads, or diagonal lines (not pure axis-aligned grid)."""
    for item in drawing.get("items", []):
        op = item[0]
        if op == "re":
            continue
        if op == "l":
            p1, p2 = item[1], item[2]
            if abs(p1.x - p2.x) < 0.8 or abs(p1.y - p2.y) < 0.8:
                continue
        return True
    return False


def drawing_has_vertical_or_diagonal(drawing: dict) -> bool:
    """Return True if drawing has any curve, quad, diagonal, or vertical stroke > 3 pt."""
    for item in drawing.get("items", []):
        op = item[0]
        if op == "re":
            r = pymupdf.Rect(item[1])
            if r.height > 3.0:
                return True
            continue
        if op == "l":
            p1, p2 = item[1], item[2]
            if abs(p1.y - p2.y) > 3.0:
                return True
            continue
        return True
    return False


def is_prose_line(x0: float, x1: float, text: str) -> bool:
    """Return True if a PDF text line is stem/option prose rather than a diagram label."""
    width = x1 - x0
    if x0 < 95.0 and (
        width > 120.0
        or len(text.split()) >= 4
        or text.endswith((".", ":", "?"))
    ):
        return True
    if x0 < 115.0 and (width > 140.0 or text.endswith("?") or len(text.split()) >= 4):
        return True
    if re.match(r"^\d{1,2}\s+\S", text) and x0 < 90.0:
        return True
    if re.match(r"^[A-D]\s+\S", text) and width > 55.0 and x0 < 120.0:
        return True
    return False


def rects_close(
    a: pymupdf.Rect, b: pymupdf.Rect, gap_x: float, gap_y: float, *, same_row_gap_x: float = 0.0
) -> bool:
    """Return True if two rects overlap, lie within (gap_x, gap_y), or share a horizontal row."""
    y_overlap = a.y1 + 8.0 >= b.y0 and b.y1 + 8.0 >= a.y0
    eff_gap_x = max(gap_x, same_row_gap_x) if (same_row_gap_x > 0 and y_overlap) else gap_x
    return (
        a.x1 + eff_gap_x >= b.x0
        and b.x1 + eff_gap_x >= a.x0
        and a.y1 + gap_y >= b.y0
        and b.y1 + gap_y >= a.y0
    )


def extract_question_figures(
    page: pymupdf.Page,
    band: QuestionBand,
    *,
    has_table: bool,
    has_math_frac: bool,
) -> list[pymupdf.Rect]:
    """Cluster vector drawings & raster images within band, exclude fraction bars/tables, and clamp to prose."""
    large_items: list[tuple[pymupdf.Rect, dict | None, bool]] = []
    tiny_items: list[tuple[pymupdf.Rect, dict]] = []

    for d in page.get_drawings():
        r = pymupdf.Rect(d["rect"])
        if r.width > 550 or r.height > 650:
            continue
        if r.width < 0.5 and r.height < 0.5:
            continue
        if r.y0 >= band.y_start - 2.0 and r.y1 <= band.y_end + 2.0:
            if r.width < 14.0 and r.height < 14.0:
                tiny_items.append((r, d))
            else:
                large_items.append((r, d, False))

    for img in page.get_images(full=True):
        xref = img[0]
        for r in page.get_image_rects(xref):
            if r.y0 >= band.y_start - 2.0 and r.y1 <= band.y_end + 2.0:
                large_items.append((r, None, True))

    # Cluster tiny strokes with a tight 3pt touch gap; keep only if connected to >=30pt geometry or >=25pt span
    raw_items: list[tuple[pymupdf.Rect, dict | None, bool]] = list(large_items)
    if tiny_items:
        tiny_clusters: list[tuple[pymupdf.Rect, list[dict]]] = [(r, [d]) for r, d in tiny_items]
        t_merged = True
        while t_merged:
            t_merged = False
            next_tc: list[tuple[pymupdf.Rect, list[dict]]] = []
            while tiny_clusters:
                cr, cds = tiny_clusters.pop(0)
                idx_t = 0
                while idx_t < len(tiny_clusters):
                    tr, tds = tiny_clusters[idx_t]
                    if rects_close(cr, tr, 3.0, 3.0):
                        cr = union_rects(cr, tr)
                        cds.extend(tds)
                        tiny_clusters.pop(idx_t)
                        t_merged = True
                    else:
                        idx_t += 1
                next_tc.append((cr, cds))
            tiny_clusters = next_tc

        anchor_geoms = [r for r, _, _ in large_items if r.width >= 30.0 or r.height >= 30.0]
        for t_rect, t_ds in tiny_clusters:
            if t_rect.width >= 25.0 or t_rect.height >= 25.0 or any(
                rects_close(t_rect, ag, 18.0, 18.0) for ag in anchor_geoms
            ):
                for td in t_ds:
                    raw_items.append((pymupdf.Rect(td["rect"]), td, False))

    if not raw_items:
        return []

    # Cluster items using manual union_rects so 0-width/0-height strokes are never dropped
    clusters: list[tuple[pymupdf.Rect, list[dict], int]] = [
        (r, [d] if d is not None else [], 1 if is_img else 0)
        for r, d, is_img in raw_items
    ]
    merged = True
    while merged:
        merged = False
        next_clusters: list[tuple[pymupdf.Rect, list[dict], int]] = []
        while clusters:
            cur_r, cur_ds, cur_imgs = clusters.pop(0)
            i = 0
            while i < len(clusters):
                cand_r, cand_ds, cand_imgs = clusters[i]
                if rects_close(
                    cur_r, cand_r, MERGE_GAP_X_PT, MERGE_GAP_Y_PT, same_row_gap_x=250.0
                ):
                    cur_r = union_rects(cur_r, cand_r)
                    cur_ds.extend(cand_ds)
                    cur_imgs += cand_imgs
                    clusters.pop(i)
                    merged = True
                else:
                    i += 1
            next_clusters.append((cur_r, cur_ds, cur_imgs))
        clusters = next_clusters

    # Filter out isolated horizontal fraction bars, tiny glyph-only clusters, and pure table/text boxes
    filtered_rects: list[pymupdf.Rect] = []
    for c_rect, c_ds, c_imgs in clusters:
        if c_rect.width < 12.0 and c_rect.height < 12.0:
            continue
        if c_imgs == 0:
            if c_rect.width < 25.0 and c_rect.height < 25.0:
                continue
            # Rule 1: isolated horizontal stroke (fraction bar / underline)
            if c_rect.height < 8.0 and not any(
                drawing_has_vertical_or_diagonal(d) for d in c_ds
            ):
                continue
            # Rule 2: pure axis-aligned rectangular grid when OCR already has a table or framed text box
            if not any(drawing_has_non_grid_geometry(d) for d in c_ds):
                if has_table:
                    continue
                # Check if this rectangle is just a framed text box (>=2 prose lines inside, no diagram)
                prose_inside = 0
                for b in page.get_text("dict")["blocks"]:
                    if b["type"] != 0:
                        continue
                    for line in b["lines"]:
                        lr = pymupdf.Rect(line["bbox"])
                        if c_rect.contains(lr) or rects_close(c_rect, lr, -2.0, -2.0):
                            dec = decode_if_shifted("".join(s["text"] for s in line["spans"])).strip()
                            if dec and is_prose_line(lr.x0, lr.x1, dec):
                                prose_inside += 1
                if prose_inside >= 2:
                    continue
        filtered_rects.append(c_rect)

    if not filtered_rects:
        return []

    # Collect prose lines vs candidate label lines inside [y_start, y_end]
    prose_rects: list[pymupdf.Rect] = []
    label_rects: list[pymupdf.Rect] = []
    for b in page.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        for line in b["lines"]:
            lx0, ly0, lx1, ly1 = line["bbox"]
            if ly0 < band.y_start - 2.0 or ly1 > band.y_end + 2.0:
                continue
            dec = decode_if_shifted("".join(s["text"] for s in line["spans"])).strip()
            if not dec:
                continue
            lr = pymupdf.Rect(lx0, ly0, lx1, ly1)
            if is_prose_line(lx0, lx1, dec):
                prose_rects.append(lr)
            else:
                label_rects.append(lr)

    # Rule 1 extra: discard cluster if it is just a horizontal bar + 1-2 short labels and OCR has \frac/$$
    kept_after_frac_check: list[pymupdf.Rect] = []
    for c in filtered_rects:
        if has_math_frac and c.height < 16.0:
            nearby_labels = [lr for lr in label_rects if rects_close(c, lr, 12.0, 16.0)]
            if len(nearby_labels) <= 3:
                continue
        kept_after_frac_check.append(c)

    if not kept_after_frac_check:
        return []

    # Smart label absorption (one pass + second pass for axis titles, bounded by prose)
    for _ in range(2):
        for c_idx, c in enumerate(kept_after_frac_check):
            for lr in label_rects:
                if rects_close(c, lr, LABEL_ABSORB_PT, LABEL_ABSORB_PT):
                    c = union_rects(c, lr)
            kept_after_frac_check[c_idx] = c

    # Pad and clamp strictly inside [y_start, y_end] and between nearest prose lines
    final_rects: list[pymupdf.Rect] = []
    max_x = page.rect.width - 40.0
    for c in kept_after_frac_check:
        min_y = band.y_start
        max_y = band.y_end
        c_mid_y = 0.5 * (c.y0 + c.y1)
        for pr in prose_rects:
            if pr.y1 <= c_mid_y:
                min_y = max(min_y, pr.y1 + 2.0)
            elif pr.y0 >= c_mid_y:
                max_y = min(max_y, pr.y0 - 2.0)

        clamped = pymupdf.Rect(
            max(40.0, c.x0 - FIGURE_PAD_PT),
            max(min_y, c.y0 - FIGURE_PAD_PT),
            min(max_x, c.x1 + FIGURE_PAD_PT),
            min(max_y, c.y1 + FIGURE_PAD_PT),
        )
        if clamped.width > 12.0 and clamped.height > 12.0:
            final_rects.append(clamped)

    final_rects.sort(key=lambda r: (round(r.y0, 1), round(r.x0, 1)))
    return final_rects


def recover_options_from_pdf(page: pymupdf.Page, band: QuestionBand) -> list[str] | None:
    """Recover A-D options from readable PyMuPDF text/fraction bars when OCR drops them."""
    page_txt = page.get_text("text")
    if "\x03" in page_txt and "the" not in page_txt.lower() and "is" not in page_txt.lower():
        return None  # Shifted-font PDF; do not overwrite valid OCR options with garbled spans

    opt_markers: dict[str, tuple[float, float, float]] = {}  # letter -> (x0, y0, y1)
    spans_in_band: list[tuple[float, float, float, float, str]] = []

    for b in page.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        for line in b["lines"]:
            lx0, ly0, lx1, ly1 = line["bbox"]
            if ly0 < band.y_start or ly1 > band.y_end:
                continue
            txt = "".join(s["text"] for s in line["spans"]).strip()
            if not txt:
                continue
            spans_in_band.append((lx0, ly0, lx1, ly1, txt))
            if txt in {"A", "B", "C", "D"} and lx0 > 85.0:
                opt_markers[txt] = (lx0, ly0, ly1)

    if len(opt_markers) != 4:
        return None

    # Check if A, B, C, D lie on roughly the same horizontal row
    ys = [v[1] for v in opt_markers.values()]
    if max(ys) - min(ys) > 25.0:
        return None

    row_y_min = min(v[1] for v in opt_markers.values()) - 18.0
    row_y_max = max(v[2] for v in opt_markers.values()) + 22.0
    ordered = sorted(opt_markers.items(), key=lambda kv: kv[1][0])

    # Collect horizontal fraction bars in the option row
    bars: list[tuple[float, float, float]] = []  # (x0, x1, y)
    for d in page.get_drawings():
        r = pymupdf.Rect(d["rect"])
        if row_y_min <= r.y0 <= row_y_max and r.height < 3.0 and r.width >= 4.0:
            bars.append((r.x0, r.x1, 0.5 * (r.y0 + r.y1)))

    recovered: list[str] = []
    for idx, (letter, (ox0, _, _)) in enumerate(ordered):
        x_lo = ox0 + 8.0
        x_hi = ordered[idx + 1][1][0] - 4.0 if idx + 1 < len(ordered) else page.rect.width - 40.0

        cell_spans = [
            (sx0, sy0, sx1, sy1, stxt)
            for sx0, sy0, sx1, sy1, stxt in spans_in_band
            if sx0 >= x_lo and sx1 <= x_hi and row_y_min <= sy0 <= row_y_max and stxt != letter
        ]
        if not cell_spans:
            return None

        cell_bars = [by for bx0, bx1, by in bars if bx0 >= x_lo - 4.0 and bx1 <= x_hi + 4.0]
        if cell_bars:
            bar_y = cell_bars[0]
            num_spans = sorted(
                [s for s in cell_spans if 0.5 * (s[1] + s[3]) < bar_y], key=lambda s: s[0]
            )
            den_spans = sorted(
                [s for s in cell_spans if 0.5 * (s[1] + s[3]) > bar_y], key=lambda s: s[0]
            )
            num_str = "".join(s[4] for s in num_spans).strip()
            den_str = "".join(s[4] for s in den_spans).strip()
            num_str = re.sub(r"^([A-Za-z])0$", r"\1_0", num_str)
            expr = f"$\\frac{{{num_str}}}{{{den_str}}}$"
        else:
            expr = " ".join(s[4] for s in sorted(cell_spans, key=lambda s: s[0])).strip()

        recovered.append(f"{letter} {expr}")
    return recovered


def normalize_options_and_math(
    text_parts: list[str],
    page: pymupdf.Page,
    band: QuestionBand,
) -> list[str]:
    """Convert display math in options to inline math and recover dropped fraction options."""
    # Check if OCR produced any empty option (e.g. A, B, C, or D with no content)
    joined = "\n".join(text_parts)
    if any(re.search(rf"(?m)^{opt}\s*$", joined) for opt in ("A", "B", "C", "D")):
        recovered = recover_options_from_pdf(page, band)
        if recovered:
            kept_stem = [
                p
                for p in text_parts
                if p.strip() not in {"A", "B", "C", "D", "E", "D E"}
                and not re.match(r"^[A-E]\s+\S{0,25}$", p.strip())
            ]
            return kept_stem + recovered

    # Split inline multi-option lines (e.g. "A ... B ... C ... D ...") into 4 lines
    split_parts: list[str] = []
    for part in text_parts:
        s = part.strip()
        if re.match(r"^A\s+.+\s+B\s+.+\s+C\s+.+\s+D\s+.+$", s):
            chunks = re.split(r"\s+(?=[B-D]\s+)", s)
            if len(chunks) == 4:
                split_parts.extend(c.strip() for c in chunks)
                continue
        split_parts.append(s)

    # Merge standalone "A" / "B" / "C" / "D" blocks with the following expression block
    merged: list[str] = []
    i = 0
    while i < len(split_parts):
        cur = split_parts[i]
        if cur in {"A", "B", "C", "D"} and i + 1 < len(split_parts):
            nxt = split_parts[i + 1]
            # Merge if nxt is a value (not another empty option letter), or if nxt == cur (e.g. "A" + "A" ampere)
            if not re.match(r"^[A-D]\s+\S", nxt) and (nxt not in {"A", "B", "C", "D"} or nxt == cur):
                merged.append(f"{cur} {nxt}")
                i += 2
                continue
        merged.append(cur)
        i += 1

    # Convert $$...$$ inside any option line A/B/C/D (including $$B\ expr$$ and $$\text{A}\quad expr$$) to inline $...$
    opt_inside_math_re = re.compile(
        r"^\s*\$\$\s*(?:\\text\s*\{\s*([A-D])\s*\}|([A-D]))(?:\s+|\\quad|\\qquad|\\[,; ])+(.*?)\s*\$\$\s*$",
        re.DOTALL,
    )
    normalized: list[str] = []
    seen_abcd = set()
    for part in merged:
        m_inside = opt_inside_math_re.match(part)
        if m_inside:
            letter = m_inside.group(1) or m_inside.group(2)
            expr = m_inside.group(3).strip()
            seen_abcd.add(letter)
            normalized.append(f"{letter} ${expr}$")
            continue

        m_opt = re.match(r"^\s*([A-E])\b(.*)$", part, re.DOTALL)
        if m_opt:
            letter = m_opt.group(1)
            rest = m_opt.group(2).strip()
            if letter == "E" and seen_abcd >= {"A", "B", "C", "D"}:
                continue
            seen_abcd.add(letter)
            rest = re.sub(r"\$\$\s*(.*?)\s*\$\$", r"$\1$", rest, flags=re.DOTALL)
            normalized.append(f"{letter} {rest}".strip())
        else:
            normalized.append(part)

    return normalized


def options_are_incomplete(text_parts: list[str]) -> bool:
    """Return True if text_parts lacks a table and does not have 4 non-empty A-D options."""
    if any("<table" in p.lower() or re.search(r"\|[-:]+\|", p) for p in text_parts):
        return False
    nonempty: set[str] = set()
    for p in text_parts:
        s = p.strip()
        if s in {"A", "B", "C", "D", "E"}:
            return True
        m = re.match(r"^([A-D])\s+(\S.*)$", s, re.DOTALL)
        if m and len(s.split()) < 80:
            nonempty.add(m.group(1))
    return len(nonempty) < 4


def crop_option_band_png(
    page: pymupdf.Page, band: QuestionBand, out_png: Path
) -> pymupdf.Rect | None:
    """Crop the A-D option region inside [y_start, y_end] directly from the original PDF."""
    lines_in_band: list[tuple[pymupdf.Rect, str]] = []
    for b in page.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        for line in b["lines"]:
            lx0, ly0, lx1, ly1 = line["bbox"]
            if ly0 < band.y_start - 2.0 or ly1 > band.y_end + 2.0:
                continue
            dec = decode_if_shifted("".join(s["text"] for s in line["spans"])).strip()
            if dec:
                lines_in_band.append((pymupdf.Rect(lx0, ly0, lx1, ly1), dec))

    if not lines_in_band:
        return None

    # Locate option A marker (prefer the last short line starting with 'A' at x0 > 85)
    opt_y_min: float | None = None
    for lr, dec in lines_in_band:
        if lr.x0 > 85.0 and (dec == "A" or (re.match(r"^A\s+\S", dec) and len(dec.split()) <= 15)):
            opt_y_min = lr.y0

    # Fallback: start right below the last question line ending with '?' or ':'
    if opt_y_min is None:
        for lr, dec in lines_in_band:
            if lr.x0 < 115.0 and dec.endswith(("?", ":")):
                opt_y_min = lr.y1 + 2.0
    else:
        opt_y_min = max(band.y_start, opt_y_min - 14.0)

    if opt_y_min is None:
        return None

    # Expand opt_y_min upward if a graph/diagram in the band extends above opt_y_min
    band_drawings = []
    for d in page.get_drawings():
        dr = pymupdf.Rect(d["rect"])
        if dr.width > 550 or dr.height > 650:
            continue
        if dr.y0 >= band.y_start - 2.0 and dr.y1 <= band.y_end + 2.0 and dr.x0 >= 80.0:
            band_drawings.append(dr)
            if dr.y1 >= opt_y_min - 15.0 and dr.y0 < opt_y_min:
                opt_y_min = max(band.y_start, dr.y0 - 25.0)

    # Never crop pure plain-text options as _opts.png when no drawings/images exist in the option band
    has_drawings = any(
        (dr.width >= 10.0 or dr.height >= 10.0) and dr.y0 >= opt_y_min - 2.0
        for dr in band_drawings
    )
    has_images = any(
        pymupdf.Rect(ir).y0 >= opt_y_min - 2.0 and pymupdf.Rect(ir).y1 <= band.y_end + 2.0
        for img in page.get_images(full=True)
        for ir in page.get_image_rects(img[0])
    )
    if not has_drawings and not has_images:
        return None

    # Collect all text & drawing rects in [opt_y_min, band.y_end] at x0 >= 80
    opt_rect: pymupdf.Rect | None = None
    for lr, _ in lines_in_band:
        if lr.y0 >= opt_y_min - 2.0 and lr.x0 >= 80.0:
            opt_rect = lr if opt_rect is None else union_rects(opt_rect, lr)
    for dr in band_drawings:
        if dr.y0 >= opt_y_min - 2.0:
            opt_rect = dr if opt_rect is None else union_rects(opt_rect, dr)

    if opt_rect is None:
        return None

    clip = pymupdf.Rect(
        max(80.0, opt_rect.x0 - FIGURE_PAD_PT),
        max(band.y_start, opt_rect.y0 - FIGURE_PAD_PT),
        min(page.rect.width - 40.0, opt_rect.x1 + FIGURE_PAD_PT),
        min(band.y_end, opt_rect.y1 + FIGURE_PAD_PT),
    )
    if clip.width < 12.0 or clip.height < 12.0:
        return None

    out_png.parent.mkdir(parents=True, exist_ok=True)
    page.get_pixmap(clip=clip, dpi=DPI, alpha=False).save(out_png)
    return clip


def strip_partial_option_lines(text_parts: list[str]) -> list[str]:
    """Remove broken/partial A-E option lines when replaced by an _opts.png crop."""
    for i, p in enumerate(text_parts):
        s = p.strip()
        if s in {"A", "B", "C", "D", "E"}:
            return text_parts[:i]
        if (
            i >= max(0, len(text_parts) - 5)
            and re.match(r"^[A-D]\s+\S", s)
            and len(s.split()) < 40
            and not s.endswith((".", "?"))
        ):
            if i + 1 < len(text_parts) and re.match(r"^[B-E](?:\s|$)", text_parts[i + 1].strip()):
                return text_parts[:i]
    return text_parts


def parse_mark_scheme(ms_path: Path) -> tuple[dict[int, str], int]:
    """Deterministically extract 1..q_count -> A/B/C/D (or REMOVED) from a CAIE MS PDF."""
    doc = pymupdf.open(ms_path)
    full_text = "\n".join(page.get_text("text") for page in doc)
    doc.close()

    m_max = re.search(r"Maximum Mark:\s*(\d+)", full_text)
    tokens = full_text.split()
    answers: dict[int, str] = {}
    for m_rem in re.finditer(r"Due to an issue with question\s+(\d+)", full_text, re.IGNORECASE):
        qnum = int(m_rem.group(1))
        answers[qnum] = "REMOVED"

    upper_limit = int(m_max.group(1)) if m_max else 40
    i = 0
    while i < len(tokens) - 1:
        tok = tokens[i]
        nxt = tokens[i + 1]
        if tok.isdigit() and 1 <= int(tok) <= upper_limit and nxt in {"A", "B", "C", "D"}:
            qnum = int(tok)
            if qnum not in answers:
                answers[qnum] = nxt
            i += 2
            continue
        i += 1

    if m_max:
        q_count = int(m_max.group(1))
    else:
        max_q = max(answers) if answers else 40
        q_count = 30 if max_q <= 30 else 40

    if len(answers) != q_count or any(q not in answers for q in range(1, q_count + 1)):
        raise ValueError(
            f"MS {ms_path.name} parsed {len(answers)}/{q_count} answers: {sorted(answers)}"
        )
    return answers, q_count


def extract_er_comments(er_path: Path, variant: str, q_count: int = 40) -> dict[int, str]:
    """Extract per-question examiner comments for Paper {SUBJECT}/{variant} as {qnum: text}."""
    if not er_path.is_file():
        return {}
    doc = pymupdf.open(er_path)
    section_lines: list[str] = []
    in_section = False
    target_header = f"Paper {SUBJECT}/{variant}"

    for page in doc:
        txt = page.get_text("text")
        lines = txt.splitlines()
        for ln in lines:
            stripped = ln.strip()
            if re.match(rf"^Paper\s+{re.escape(SUBJECT)}/\d{{2}}\b", stripped):
                if stripped.startswith(target_header):
                    in_section = True
                    continue
                if in_section:
                    in_section = False
                    break
            if in_section:
                if (
                    stripped.startswith("Cambridge International")
                    or stripped.startswith("Principal Examiner Report")
                    or re.match(rf"^{re.escape(SUBJECT)}\s+\w+", stripped)
                    or stripped.startswith("© ")
                ):
                    continue
                section_lines.append(ln)
        if not in_section and section_lines:
            break
    doc.close()

    if not section_lines:
        return {}

    section_text = "\n".join(section_lines)
    q_heading_re = re.compile(r"(?m)^Questions?\s+([0-9,\sand]+)\s*$")
    matches = list(q_heading_re.finditer(section_text))
    comments: dict[int, str] = {}

    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(section_text)
        body = section_text[start:end].strip()
        if not body:
            continue
        # Clean excessive blank lines while preserving verbatim wording
        cleaned_body = re.sub(r"\n{3,}", "\n\n", body).strip()
        nums = [int(n) for n in re.findall(r"\d+", m.group(1)) if 1 <= int(n) <= q_count]
        for qnum in nums:
            comments[qnum] = cleaned_body

    # Paragraph fallback for prose ER formats (e.g. 9708 Economics)
    if not comments:
        after_comments = re.split(r"(?im)^Comments on specific questions\s*$", section_text, maxsplit=1)
        prose_src = after_comments[1] if len(after_comments) > 1 else section_text
        for para in re.split(r"\n\s*\n", prose_src):
            clean_p = re.sub(r"\s+", " ", para).strip()
            if not clean_p or len(clean_p) < 25:
                continue
            q_refs = re.findall(r"\bQuestions?\s+([0-9,\sand]+)", clean_p)
            for grp in q_refs:
                for n_str in re.findall(r"\d+", grp):
                    qnum = int(n_str)
                    if 1 <= qnum <= q_count:
                        prev = comments.get(qnum, "")
                        comments[qnum] = f"{prev}\n\n{clean_p}".strip() if prev else clean_p
    return comments


_SUB_MAP = str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")
_SUP_MAP = str.maketrans("0123456789+-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻")


def _to_unicode_chem_or_unit(expr: str) -> str | None:
    """Convert simple inline chemical formula, ion, or unit to upright Unicode; return None for math."""
    s = expr.strip()
    if not s or any(
        k in s
        for k in ("\\frac", "\\sqrt", "\\sum", "\\int", "\\xrightarrow", "\\rightleftharpoons", "\\times", "\\cdot", "=")
    ):
        return None
    s = re.sub(r"\\(?:text|mathrm)\s*\{([^{}]*)\}", r"\1", s)
    s = s.replace("\\,", " ").replace("\\ ", " ")
    # Must look like a chemical formula/ion, standalone element symbol, or simple unit/power of 10
    is_chem_or_unit = bool(
        re.match(
            r"^(?:\^\{?\d+\}?[A-Za-z]|[A-Za-z]{1,4}(?:_|\^|\d)|10\^\{?-?\d+\}?|(?:cm|dm|mm|km|nm|mol|kg|g|s|K|J|V|A|Hz|Pa)\^)",
            s,
        )
        or re.match(r"^[A-Z][a-z]?$", s)
        or re.match(r"^(?:[A-Z][a-z]?(?:_\{?\d+\}?|\d+)?|\([A-Za-z0-9_^{}]+\)(?:_\{?\d+\}?|\d+)?)+(?:\^\{?[0-9]*[+-]\}?)?(?:\((?:s|l|g|aq)\))?$", s)
    )
    if not is_chem_or_unit:
        return None
    s = re.sub(r"\^\{([0-9+-]+)\}", lambda m: m.group(1).translate(_SUP_MAP), s)
    s = re.sub(r"\^([0-9+-])", lambda m: m.group(1).translate(_SUP_MAP), s)
    s = re.sub(r"_\{([0-9]+)\}", lambda m: m.group(1).translate(_SUB_MAP), s)
    s = re.sub(r"_([0-9])", lambda m: m.group(1).translate(_SUB_MAP), s)
    if any(c in s for c in ("\\", "{", "}", "^", "_")):
        return None
    return re.sub(r"\s+", " ", s).strip()


def normalize_chem_unicode(text: str) -> str:
    """Convert inline $...$ chemical formulas and simple units to upright Unicode."""
    def _repl(m: re.Match[str]) -> str:
        conv = _to_unicode_chem_or_unit(m.group(1))
        return conv if conv is not None else m.group(0)

    return re.sub(r"(?<!\$)\$([^$\n]+?)\$(?!\$)", _repl, text)


def clean_text_block(text: str) -> str:
    """Normalize whitespace, strip unsupported \\chemfig lines, unify chem/units, and escape currency $."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and "\\chemfig" not in ln]
    if not lines:
        return ""
    joined = " ".join(lines)
    joined = re.sub(r"\*\*([^*]+)\*-", r"**\1**", joined)
    joined = re.sub(
        r"(?<!\*)\*([A-Za-z0-9ΔθΩμρλ]+)-(?=\s|$|[.,;:?)])",
        r"*\1*",
        joined,
    )
    joined = normalize_chem_unicode(joined)
    # Escape literal currency $ (e.g. $100, US$477 428, $bn) when block has no LaTeX math
    if not any(sym in joined for sym in ("\\", "^", "_", "{", "}")):
        joined = re.sub(
            r"(?i)(?<!\\)(?<!\$)(?:US|HK|NZ|AU|SG|CA)?\$(?=\s*(?:\d|bn\b|m\b|k\b|million\b|billion\b|thousand\b|<\/td>))",
            lambda m: m.group(0)[:-1] + "\\$",
            joined,
        )
        joined = re.sub(
            r"(?<!\\)(?<!\$)\$(?=\d)",
            r"\\$",
            joined,
        )
    return joined


def recover_stem_from_pdf(page: pymupdf.Page, band: QuestionBand) -> list[str]:
    """Recover missing question stem paragraphs from PyMuPDF text (supporting shifted fonts)."""
    raw_lines: list[tuple[float, float, str]] = []
    for b in page.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        for line in b["lines"]:
            lx0, ly0, lx1, ly1 = line["bbox"]
            if ly0 < band.y_start - 2.0 or ly1 > band.y_end + 2.0:
                continue
            dec = "".join(decode_if_shifted(s["text"]) for s in line["spans"]).strip()
            if dec:
                raw_lines.append((ly0, lx0, ly1, dec))

    raw_lines.sort(key=lambda t: (t[0], t[1]))
    prose_lines: list[tuple[float, float, str]] = []
    for ly0, lx0, ly1, dec in raw_lines:
        if dec.startswith("Permission to reproduce items") or dec.startswith("To avoid the issue"):
            break
        if lx0 > 85.0 and ly0 > band.y_start + 15.0 and (
            dec in {"A", "B", "C", "D", "$", "%", "&", "'"}
            or (re.match(r"^[A-D]\s+\S", dec) and len(dec.split()) <= 5 and not dec.endswith((".", ",", "?")))
        ):
            break
        if lx0 < 115.0:
            if re.fullmatch(r"\d{1,2}", dec) and lx0 < 88.0:
                continue
            dec = re.sub(rf"^{band.qnum}\s+", "", dec).strip()
            dec = dec.replace("±1", "⁻¹").replace("±2", "⁻²")
            dec = re.sub(r"(\d)q\b", r"\1°", dec)
            if dec:
                prose_lines.append((ly0, ly1, dec))

    if not prose_lines:
        return []

    prose_lines.sort(key=lambda t: t[0])
    paras: list[str] = []
    cur_lines: list[str] = []
    prev_y1: float | None = None
    for y0, y1, txt in prose_lines:
        if prev_y1 is not None and (y0 - prev_y1) > 15.0 and cur_lines:
            paras.append(" ".join(cur_lines))
            cur_lines = [txt]
        else:
            cur_lines.append(txt)
        prev_y1 = y1
    if cur_lines:
        paras.append(" ".join(cur_lines))
    return paras


def build_question_markdown(
    qid: str,
    answer: str,
    q_blocks: list[OcrBlock],
    img_filenames: list[str],
    page: pymupdf.Page,
    band: QuestionBand,
    *,
    fig_rects: list[pymupdf.Rect] | None = None,
    er_comment: str = "",
    existing_meta: dict | None = None,
) -> tuple[str, int]:
    """Assemble Layer-1 Markdown; embed optional ## Examiner's Report and preserve existing tags."""
    # Suppress OCR text blocks that fall inside or within 15pt of a kept figure bbox (e.g. axis labels)
    # and suppress reaction-scheme PNGs if OCR already captured linear \xrightarrow / \rightleftharpoons text
    if fig_rects:
        pw = float(page.rect.width) or 595.0
        ch = (CROP_BOTTOM_Y - CROP_TOP_Y) or 688.0
        norm_figs = [
            (
                (r.x0 / pw) * 1000.0,
                ((r.y0 - CROP_TOP_Y) / ch) * 1000.0,
                (r.x1 / pw) * 1000.0,
                ((r.y1 - CROP_TOP_Y) / ch) * 1000.0,
            )
            for r in fig_rects
        ]
        # Drop linear reaction-scheme PNGs when OCR already has \xrightarrow or \rightleftharpoons
        kept_imgs_rxn: list[str] = []
        kept_rects_rxn: list[pymupdf.Rect] = []
        kept_norm_rxn: list[tuple[float, float, float, float]] = []
        for fn, f_rect, nf in zip(img_filenames, fig_rects, norm_figs):
            is_rxn_overlap = (
                f_rect.height < 65.0
                and any(
                    ("\\xrightarrow" in b.text or "\\rightleftharpoons" in b.text)
                    and b.box[3] >= nf[1] - 25.0
                    and b.box[1] <= nf[3] + 25.0
                    for b in q_blocks
                    if b.ref != "image"
                )
            )
            if is_rxn_overlap:
                (ASSETS_DIR / fn).unlink(missing_ok=True)
            else:
                kept_imgs_rxn.append(fn)
                kept_rects_rxn.append(f_rect)
                kept_norm_rxn.append(nf)
        img_filenames = kept_imgs_rxn
        fig_rects = kept_rects_rxn
        norm_figs = kept_norm_rxn

        filtered_blocks: list[OcrBlock] = []
        for b in q_blocks:
            if b.ref == "image" or "<table" in b.text.lower() or re.match(r"^[A-D](?:\s|$)", b.text.strip()):
                filtered_blocks.append(b)
                continue
            bx0, by0, bx1, by1 = b.box
            inside_fig = any(
                bx0 >= nf[0] - 20.0 and bx1 <= nf[2] + 20.0 and by0 >= nf[1] - 20.0 and by1 <= nf[3] + 20.0
                for nf in norm_figs
            )
            if not inside_fig:
                filtered_blocks.append(b)
        q_blocks = filtered_blocks

    text_parts = [clean_text_block(b.text) for b in q_blocks if b.ref != "image"]
    text_parts = [t for t in text_parts if t]
    text_parts = normalize_options_and_math(text_parts, page, band)
    text_parts = [re.sub(r"^([A-D])\s*\.\s+", r"\1 ", p) for p in text_parts]

    # Strip stray single-letter margin artifacts (e.g. "F") and trailing next-question bleed after options
    cleaned_parts: list[str] = []
    seen_opt_d = False
    for p in text_parts:
        s = p.strip()
        if re.match(r"^D(?:\s|$)", s):
            seen_opt_d = True
        if seen_opt_d and not re.match(r"^[A-D](?:\s|$)", s) and (
            re.fullmatch(r"\d{1,2}", s) or re.match(r"^\d{1,2}\s+[A-Z]", s)
        ):
            break
        if re.fullmatch(r"[E-Z]", s):
            continue
        cleaned_parts.append(p)
    text_parts = cleaned_parts

    # Recover missing/truncated stem directly from PDF if OCR stem is < 15 chars
    stem_only = [
        p
        for p in text_parts
        if p.strip() not in {"A", "B", "C", "D", "E"}
        and not (
            re.match(r"^[A-D]\s+\S", p.strip())
            and len(p.strip().split()) < 80
            and not p.strip().endswith(("?", "."))
        )
        and "<table" not in p.lower()
        and not re.search(r"\|[-:]+\|", p)
    ]
    if sum(len(p) for p in stem_only) < 15:
        recovered_stem = recover_stem_from_pdf(page, band)
        if recovered_stem:
            non_stem = [p for p in text_parts if p not in stem_only]
            text_parts = recovered_stem + non_stem

    extra_pngs = 0
    has_opts_png = any(fn.endswith("_opts.png") for fn in img_filenames)
    if not has_opts_png and options_are_incomplete(text_parts):
        opts_name = f"{qid}_opts.png"
        opt_clip = crop_option_band_png(page, band, ASSETS_DIR / opts_name)
        if opt_clip is not None:
            text_parts = strip_partial_option_lines(text_parts)
            # Drop any fig*.png whose vertical range overlaps >40% with the cropped option band
            if fig_rects and len(fig_rects) == len(img_filenames):
                kept_imgs: list[str] = []
                kept_rects: list[pymupdf.Rect] = []
                for fn, f_rect in zip(img_filenames, fig_rects):
                    ov_y = max(0.0, min(f_rect.y1, opt_clip.y1) - max(f_rect.y0, opt_clip.y0))
                    min_h = max(1.0, min(f_rect.height, opt_clip.height))
                    if (ov_y / min_h) > 0.40:
                        (ASSETS_DIR / fn).unlink(missing_ok=True)
                        extra_pngs -= 1
                    else:
                        kept_imgs.append(fn)
                        kept_rects.append(f_rect)
                img_filenames = kept_imgs
                fig_rects = kept_rects
            img_filenames = list(img_filenames) + [opts_name]
            if fig_rects is not None:
                fig_rects = list(fig_rects) + [opt_clip]
            extra_pngs += 1

    # Map PDF text lines in [y_start, y_end] for true y-position ordering and table-PNG deduplication
    pdf_lines_y: list[tuple[float, float, str]] = []
    for blk in page.get_text("dict")["blocks"]:
        if blk["type"] != 0:
            continue
        for ln in blk["lines"]:
            ly0, ly1 = ln["bbox"][1], ln["bbox"][3]
            if ly0 >= band.y_start - 2.0 and ly1 <= band.y_end + 2.0:
                ltxt = decode_if_shifted("".join(s["text"] for s in ln["spans"])).strip()
                if ltxt:
                    pdf_lines_y.append((ly0, ly1, re.sub(r"\s+", " ", ltxt)))

    def _estimate_part_y(part: str, fallback_y: float) -> tuple[float, float]:
        plain = re.sub(r"<[^>]+>|[*$`\\]", " ", part)
        plain = re.sub(r"\s+", " ", plain).strip()
        words = [w for w in plain.split() if len(w) >= 2][:4]
        if words:
            for ly0, ly1, ltxt in pdf_lines_y:
                if all(w in ltxt for w in words[:2]):
                    return ly0, ly1
            for ly0, ly1, ltxt in pdf_lines_y:
                if words[0] in ltxt:
                    return ly0, ly1
        return fallback_y, fallback_y + 12.0

    # Bug 4: Delete any OCR Markdown/HTML table whose y-range overlaps a kept figure PNG
    if fig_rects:
        deduped_parts: list[str] = []
        for idx, p in enumerate(text_parts):
            is_tbl = "<table" in p.lower() or bool(re.search(r"\|[-:]+\|", p))
            if is_tbl:
                py0, py1 = _estimate_part_y(p, band.y_start + idx * 10.0)
                if any(min(py1, fr.y1) - max(py0, fr.y0) > 5.0 for fr in fig_rects):
                    continue
            deduped_parts.append(p)
        text_parts = deduped_parts

    body_parts: list[str] = []
    if fig_rects and len(fig_rects) == len(img_filenames):
        positioned: list[tuple[float, int, str]] = []
        cur_y = band.y_start
        for idx, p in enumerate(text_parts):
            py0, py1 = _estimate_part_y(p, cur_y + 1.0)
            cur_y = max(cur_y, py0)
            positioned.append((py0, idx, p))
        for j, (fn, fr) in enumerate(zip(img_filenames, fig_rects)):
            positioned.append((fr.y0, len(text_parts) + j, f"![{fn}](../assets/{fn})"))
        positioned.sort(key=lambda x: (x[0], x[1]))
        body_parts = [item[2] for item in positioned]
    else:
        body_parts.extend(text_parts)
        for fn in img_filenames:
            body_parts.append(f"![{fn}](../assets/{fn})")

    meta: dict = {
        "id": qid,
        "domain": DOMAIN,
        "answer": answer,
    }
    if existing_meta:
        for k in ("syllabus", "format", "anchors", "offset", "vec", "vec_ver", "locked"):
            if k in existing_meta:
                meta[k] = existing_meta[k]

    yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, default_flow_style=False).strip()
    body_str = "\n\n".join(body_parts)
    if er_comment:
        body_str += f"\n\n## Examiner's Report\n\n{er_comment}"
    md = f"---\n{yaml_str}\n---\n\n{body_str}\n"
    return md, extra_pngs


def process_paper(
    paper_id: str,
    api_key: str,
    *,
    write_layout: bool = False,
    re_crop: bool = False,
) -> tuple[int, int, int]:
    """Process a single paper; returns (md_count, png_count, er_count)."""
    qp_path = RAW_DIR / "qp" / f"{paper_id}.pdf"
    ms_name = paper_id.replace("_qp_", "_ms_")
    ms_path = RAW_DIR / "ms" / f"{ms_name}.pdf"
    parts = paper_id.split("_")
    season_yy = parts[1]
    variant = parts[3]
    er_path = RAW_DIR / "er" / f"{SUBJECT}_{season_yy}_er.pdf"

    if not qp_path.is_file():
        raise FileNotFoundError(f"Missing QP: {qp_path}")
    if not ms_path.is_file():
        raise FileNotFoundError(f"Missing MS: {ms_path}")

    if write_layout and not LAYOUT_PROFILE_PATH.is_file():
        extract_layout_profile(qp_path, LAYOUT_PROFILE_PATH)

    denoised_pdf = DENOISED_DIR / f"{paper_id}_denoised.pdf"
    qp_doc = pymupdf.open(qp_path)
    if not re_crop or not denoised_pdf.is_file():
        kept_indices = build_denoised_pdf(qp_path, denoised_pdf)
    else:
        kept_indices = [idx for idx, page in enumerate(qp_doc) if not is_skip_page(page, idx)]

    ocr_cache = OCR_RAW_DIR / f"{paper_id}_ocr.json"
    ocr_data = call_deepseek_ocr(denoised_pdf, ocr_cache, api_key, cache_only=re_crop)

    answers, q_count = parse_mark_scheme(ms_path)
    er_comments = extract_er_comments(er_path, variant, q_count)
    er_count = len(er_comments)

    q_bands = find_question_bands(qp_doc, q_count)
    blocks = parse_ocr_blocks(ocr_data)
    q_groups = group_blocks_by_question(blocks, q_count)
    if len(q_groups) < q_count:
        q_groups = group_blocks_by_bands(blocks, q_bands, kept_indices, q_count)
    for qnum in range(1, q_count + 1):
        q_groups.setdefault(qnum, [])

    BANK_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    md_written = 0
    png_count = 0
    for qnum in range(1, q_count + 1):
        if answers[qnum] == "REMOVED":
            continue
        qid = f"{paper_id}_q{qnum:02d}"
        q_blocks = q_groups[qnum]
        band = q_bands[qnum]
        page = qp_doc[band.page_idx]

        fig_rects = extract_question_figures(
            page,
            band,
            has_table=question_has_markdown_table(q_blocks),
            has_math_frac=question_has_math_fraction(q_blocks),
        )
        text_opts = has_text_options(q_blocks)

        img_filenames: list[str] = []
        fig_num = 0
        for idx, rect in enumerate(fig_rects):
            fig_num += 1
            img_name = f"{qid}_fig{fig_num}.png"
            pix = page.get_pixmap(clip=rect, dpi=DPI, alpha=False)
            pix.save(ASSETS_DIR / img_name)
            img_filenames.append(img_name)
            png_count += 1

        md_path = BANK_DIR / f"{qid}.md"
        existing_meta: dict | None = None
        if md_path.is_file():
            raw_old = md_path.read_text(encoding="utf-8")
            m_fm = re.match(r"^---\r?\n(.*?)\r?\n---", raw_old, re.DOTALL)
            if m_fm:
                existing_meta = yaml.safe_load(m_fm.group(1)) or {}

        md_content, extra_pngs = build_question_markdown(
            qid,
            answers[qnum],
            q_blocks,
            img_filenames,
            page,
            band,
            fig_rects=fig_rects,
            er_comment=er_comments.get(qnum, ""),
            existing_meta=existing_meta,
        )
        png_count += extra_pngs
        md_path.write_text(md_content, encoding="utf-8")
        md_written += 1

    qp_doc.close()
    usage_tokens = int(ocr_data.get("usage", {}).get("total_tokens", 0))
    return md_written, png_count, er_count, usage_tokens


def count_pdf_band_words(page: pymupdf.Page, band: QuestionBand) -> int:
    """Count raw PDF words inside [band.y_start, band.y_end] excluding trailing copyright footer."""
    words = sorted(page.get_text("words"), key=lambda w: (w[1], w[0]))
    cutoff_y = min(CROP_BOTTOM_Y, band.y_end)
    for x0, y0, _, _, text, *_ in words:
        if y0 >= max(CROP_TOP_Y, band.y_start) and text in {"Permission", "ACKNOWLEDGEMENTS"}:
            cutoff_y = min(cutoff_y, y0 - 1.0)
            break
    count = 0
    for x0, y0, x1, y1, text, *_ in words:
        if y0 < max(CROP_TOP_Y, band.y_start) or y1 > cutoff_y:
            continue
        if text.strip():
            count += 1
    return count


def lint_question_markdown(md_path: Path, *, pdf_word_count: int | None = None) -> list[str]:
    """Run all content & structural invariants on a single question Markdown file."""
    issues: list[str] = []
    txt = md_path.read_text(encoding="utf-8")
    parts = txt.split("---", 2)
    if len(parts) < 3:
        return ["missing_yaml_frontmatter"]

    frontmatter, body = parts[1], parts[2]
    # Strip optional ## Examiner's Report section before linting question stems/options
    body = re.split(r"(?m)^##\s+Examiner's Report\b", body, maxsplit=1)[0]
    m_ans = re.search(r"(?m)^answer:\s*([A-D])\s*$", frontmatter)
    if not m_ans:
        issues.append("invalid_or_missing_answer")

    paragraphs = [p.strip() for p in body.split("\n\n") if p.strip()]
    has_table = any("<table" in p.lower() or re.search(r"\|[-:]+\|", p) for p in paragraphs)
    linked_imgs: list[str] = []
    nonempty_opts: set[str] = set()
    empty_opts: list[str] = []

    for idx, p in enumerate(paragraphs):
        m_img = re.match(r"^!\[[^\]]*\]\(\.\./assets/([^)]+)\)$", p)
        if m_img:
            linked_imgs.append(m_img.group(1))
            continue

        # Invariant: balanced $ delimiters (excluding $$ and escaped \$ currency)
        no_dbl = p.replace("\\$", "").replace("$$", "")
        if no_dbl.count("$") % 2 != 0:
            issues.append(f"unbalanced_dollar_p{idx}")

        # Invariant: no $$ in option lines A-D
        if re.match(r"^[A-D]\b", p) and "$$" in p:
            issues.append(f"option_contains_dbl_dollar_p{idx}")

        # Invariant: no unpaired * outside math & **bold**
        no_math = re.sub(r"\$\$.*?\$\$|\$[^$]*\$", "", p, flags=re.S)
        no_bold = no_math.replace("**", "")
        if no_bold.count("*") % 2 != 0:
            issues.append(f"unpaired_star_p{idx}")

        # Track A-D options (non-empty vs empty)
        m_opt = re.match(r"^([A-D])(?:\s+(.*))?$", p, re.DOTALL)
        if m_opt:
            letter = m_opt.group(1)
            rest = (m_opt.group(2) or "").strip()
            if rest and len(p.split()) < 80:
                nonempty_opts.add(letter)
            elif not rest:
                empty_opts.append(letter)

        if p == "E":
            issues.append(f"spurious_option_E_p{idx}")

    if empty_opts and not any(img.endswith("_opts.png") for img in linked_imgs):
        issues.append(f"empty_options:{','.join(sorted(set(empty_opts)))}")

    if not has_table and len(nonempty_opts) < 4 and not linked_imgs:
        issues.append("missing_options_and_no_linked_png")

    # Invariant: stem completeness (>= 15 chars of non-image, non-option stem text)
    stem_chars = sum(
        len(p)
        for p in paragraphs
        if not re.match(r"^!\[[^\]]*\]\(\.\./assets/[^)]+\)$", p)
        and p not in {"A", "B", "C", "D", "E"}
        and not (
            re.match(r"^[A-D]\s+\S", p)
            and len(p.split()) < 80
            and not p.endswith(("?", "."))
        )
        and "<table" not in p.lower()
        and not re.search(r"\|[-:]+\|", p)
    )
    if stem_chars < 15:
        issues.append(f"missing_or_short_stem({stem_chars})")

    # Invariant: PDF-vs-MD word-count cross-audit (skip if _opts.png fallback was used)
    has_opts_png = any(img.endswith("_opts.png") for img in linked_imgs)
    if pdf_word_count is not None and pdf_word_count >= 10 and not has_opts_png:
        body_no_imgs = re.sub(r"!\[[^\]]*\]\(\.\./assets/[^)]+\)", " ", body)
        body_no_html = re.sub(r"<[^>]+>", " ", body_no_imgs)
        md_words = len(body_no_html.split())
        ratio = md_words / pdf_word_count
        if ratio < 0.55:
            issues.append(f"pdf_md_word_mismatch(md={md_words},pdf={pdf_word_count},ratio={ratio:.2f})")

    # Verify linked PNGs exist, are >= 25x25 px, and check for >2 PNGs or \chemfig
    if "\\chemfig" in body:
        issues.append("unsupported_chemfig")
    if len(linked_imgs) > 2:
        issues.append(f"too_many_pngs({len(linked_imgs)})")
    for img_name in linked_imgs:
        img_path = ASSETS_DIR / img_name
        if not img_path.is_file():
            issues.append(f"missing_png:{img_name}")
            continue
        pix = pymupdf.Pixmap(img_path)
        if pix.width < 25 or pix.height < 25:
            issues.append(f"tiny_or_1d_png:{img_name}({pix.width}x{pix.height})")

    return issues


def run_invariant_gate(paper_ids: list[str] | None = None) -> dict:
    """Validate all generated .md files (or those for paper_ids) and assets/*.png."""
    if paper_ids is not None:
        md_files = sorted(
            p for pid in paper_ids for p in BANK_DIR.glob(f"{pid}_q*.md")
        )
    else:
        md_files = sorted(BANK_DIR.glob("*.md"))

    pdf_word_counts: dict[str, int] = {}
    qp_cache: dict[str, tuple[pymupdf.Document, dict[int, QuestionBand]]] = {}
    try:
        flagged: list[dict] = []
        for md_path in md_files:
            qid = md_path.stem
            m_qid = re.match(r"^(.+)_q(\d{2})$", qid)
            pwc: int | None = None
            if m_qid:
                pid, qnum = m_qid.group(1), int(m_qid.group(2))
                if pid not in qp_cache:
                    qp_path = RAW_DIR / "qp" / f"{pid}.pdf"
                    if qp_path.is_file():
                        doc = pymupdf.open(qp_path)
                        ms_path = RAW_DIR / "ms" / f"{pid.replace('_qp_', '_ms_')}.pdf"
                        if ms_path.is_file():
                            _, q_cnt = parse_mark_scheme(ms_path)
                        else:
                            q_cnt = 30 if SUBJECT == "9708" else 40
                        qp_cache[pid] = (doc, find_question_bands(doc, q_cnt))
                if pid in qp_cache:
                    doc, bands = qp_cache[pid]
                    if qnum in bands:
                        b = bands[qnum]
                        pwc = count_pdf_band_words(doc[b.page_idx], b)
                        pdf_word_counts[qid] = pwc

            q_issues = lint_question_markdown(md_path, pdf_word_count=pwc)
            if q_issues:
                flagged.append({"id": qid, "issues": q_issues})
    finally:
        for doc, _ in qp_cache.values():
            doc.close()

    # Also check all PNGs in assets/ for tiny/1D artifacts
    tiny_pngs: list[dict] = []
    asset_files = sorted(ASSETS_DIR.glob("*.png"))
    for png_path in asset_files:
        if paper_ids is not None and not any(png_path.name.startswith(pid) for pid in paper_ids):
            continue
        pix = pymupdf.Pixmap(png_path)
        if pix.width < 25 or pix.height < 25:
            tiny_pngs.append({"file": png_path.name, "width": pix.width, "height": pix.height})

    report = {
        "checked_md_count": len(md_files),
        "checked_png_count": len(asset_files) if paper_ids is None else sum(
            1 for p in asset_files if any(p.name.startswith(pid) for pid in paper_ids)
        ),
        "flagged_question_count": len(flagged),
        "tiny_png_count": len(tiny_pngs),
        "flagged_questions": flagged,
        "tiny_pngs": tiny_pngs,
    }
    SPLIT_LINT_REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    SPLIT_LINT_REPORT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Split CAIE Paper 1 PDFs into Markdown + PNGs.")
    parser.add_argument("--domain", default="caie_9702_p1", help="Target domain under domains/ (default: caie_9702_p1)")
    parser.add_argument("--subject", default="9702", help="CAIE subject code (default: 9702)")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--papers", nargs="+", help="Paper IDs (e.g. 9702_s23_qp_12 9702_w23_qp_12)")
    group.add_argument("--all", action="store_true", help="Process all QP PDFs in raw/qp/")
    group.add_argument("--lint", action="store_true", help="Run Invariant Gate only on bank/ and assets/")
    parser.add_argument(
        "--re-crop",
        action="store_true",
        help="Reuse cached OCR JSON and ER snippets; only re-run PyMuPDF cropping and Markdown assembly.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    configure_domain(args.domain, args.subject)
    if args.lint:
        report = run_invariant_gate()
        print(
            f"[LINT] {report['checked_md_count']} .md files, {report['checked_png_count']} PNGs | "
            f"flagged={report['flagged_question_count']}, tiny_pngs={report['tiny_png_count']}"
        )
        print(f"Lint report saved to {SPLIT_LINT_REPORT_PATH.relative_to(PROJECT_ROOT)}")
        return 1 if (report["flagged_question_count"] or report["tiny_png_count"]) else 0

    api_key = "" if args.re_crop else load_deepseek_api_key()

    if args.all:
        paper_ids = sorted(p.stem for p in (RAW_DIR / "qp").glob(f"{SUBJECT}_*_qp_*.pdf"))
    else:
        paper_ids = [p.removesuffix(".pdf") for p in args.papers]

    total_md = 0
    total_png = 0
    total_er = 0
    total_tokens = 0
    failures: list[str] = []

    for i, pid in enumerate(paper_ids):
        try:
            md_cnt, png_cnt, er_cnt, tok_cnt = process_paper(
                pid, api_key, write_layout=(i == 0), re_crop=args.re_crop
            )
            total_md += md_cnt
            total_png += png_cnt
            total_er += er_cnt
            total_tokens += tok_cnt
            print(
                f"[OK] {pid}: {md_cnt} questions, {png_cnt} PNGs, {er_cnt} ER snippets",
                flush=True,
            )
        except Exception as exc:
            failures.append(f"{pid}: {exc}")
            print(f"[ERR] {pid}: {exc}", flush=True)

    print(
        f"\nTotal: {total_md} .md files, {total_png} PNGs, {total_er} ER snippets, "
        f"{total_tokens:,} OCR tokens"
    )
    if failures:
        print(f"Paper failures ({len(failures)}): {failures}")

    lint_report = run_invariant_gate(None if args.all else paper_ids)
    print(
        f"[LINT] {lint_report['checked_md_count']} .md files, "
        f"{lint_report['checked_png_count']} PNGs | "
        f"flagged={lint_report['flagged_question_count']}, "
        f"tiny_pngs={lint_report['tiny_png_count']}"
    )
    print(f"Lint report saved to {SPLIT_LINT_REPORT_PATH.relative_to(PROJECT_ROOT)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
