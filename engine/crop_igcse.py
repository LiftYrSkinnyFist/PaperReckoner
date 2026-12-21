#!/usr/bin/env python3
"""Deterministic IGCSE 0625 & 0620 QP/MS parser, 250 DPI PNG cropper, and P1-P2 deduplicator."""
from __future__ import annotations

import argparse
import difflib
import re
from pathlib import Path

import fitz  # PyMuPDF
import yaml
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT / "domains"
DEFAULT_DOMAINS = ["caie_0625_mcq", "caie_0620_mcq"]

SKIP_PAGE_MARKERS = (
    "BLANK PAGE",
    "The Periodic Table of Elements",
    "Periodic Table of Elements",
    "Important values, constants",
    "Data Booklet",
    "Additional Page",
)

FOOTER_MARKERS = (
    "© ucles",
    "ucles",
    "[turn over]",
    "permission to reproduce items",
    "permission to reproduce",
    "to avoid the issue of disclosure",
    "copyright acknowledgements booklet",
    "cambridge university press & assessment",
    "cambridge university press",
    "cambridge assessment",
    "cambridge international education",
)


def _is_span_shifted(span_txt: str) -> bool:
    """Return True if a single span uses CAIE's -29 shifted ToUnicode CMap.

    In -29 shifted text, printable ASCII 32..126 maps to 3..97, so normal
    lowercase 'b'..'z' (98..122) never appear, while control chars (e.g. \\x03
    for space, \\x13..\\x1c for digits 0..9, \\x11 for '.') do appear.
    """
    if "8&/(6" in span_txt:
        return True
    has_ctrl = any(1 <= ord(c) <= 31 and c not in "\t\n\r\f\v" for c in span_txt)
    if not has_ctrl:
        return False
    has_normal_lower = any(98 <= ord(c) <= 122 for c in span_txt)
    return not has_normal_lower


def _decode_if_shifted(txt: str, force_shift: bool | None = None) -> str:
    """Decode CAIE span/text whose ToUnicode map is shifted by -29."""
    if force_shift is None:
        force_shift = _is_span_shifted(txt)
    if force_shift:
        return "".join(chr(ord(c) + 29) if 3 <= ord(c) <= 97 and c not in "\t\n\r\f\v" else c for c in txt)
    return txt.replace("\x03", " ")


def _is_skip_page(page: fitz.Page, page_idx: int) -> bool:
    if page_idx == 0:
        return True
    txt = "".join(
        _decode_if_shifted(sp["text"])
        for b in page.get_text("dict")["blocks"]
        if b["type"] == 0
        for ln in b["lines"]
        for sp in ln["spans"]
    )
    return any(m in txt for m in SKIP_PAGE_MARKERS)


def _find_footer_y(page: fitz.Page) -> float:
    h = float(page.rect.height)
    limit = h - 52.0
    for b in page.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        for ln in b["lines"]:
            ly0 = float(ln["bbox"][1])
            if ly0 < h - 300.0:
                continue
            ltxt = re.sub(
                r"\s+", " ", "".join(_decode_if_shifted(s["text"]) for s in ln["spans"])
            ).strip()
            low = ltxt.lower()
            if any(m in low for m in FOOTER_MARKERS) or re.match(r"^062[05]/\d{2}/", ltxt):
                limit = min(limit, ly0 - 14.0)
    for d in page.get_drawings():
        dr = fitz.Rect(d["rect"])
        if dr.height < 3.0 and dr.width > 200.0 and (limit - 12.0) <= dr.y0 <= (limit + 16.0):
            limit = min(limit, float(dr.y0) - 4.0)
    return limit


def _find_question_anchors(page: fitz.Page, next_expected: int) -> list[tuple[int, float, float, float, float]]:
    """Return list of (qnum, x0, x1, y0, y1) for monotonic left-margin question numbers."""
    h = float(page.rect.height)
    candidates: list[tuple[int, float, float, float, float]] = []
    for b in page.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        for ln in b["lines"]:
            lx0, ly0, lx1, ly1 = ln["bbox"]
            if lx0 >= 85.0 or ly0 < 50.0 or ly0 > h - 52.0:
                continue
            txt = "".join(_decode_if_shifted(s["text"]) for s in ln["spans"]).strip()
            m_q = re.match(r"^(\d{1,2})(?:\s|$)", txt)
            if not m_q:
                continue
            sx1 = float(ln["spans"][0]["bbox"][2]) if ln["spans"] else float(lx1)
            sy1 = float(ln["spans"][0]["bbox"][3]) if ln["spans"] else float(ly1)
            candidates.append((int(m_q.group(1)), float(lx0), sx1, float(ly0), sy1))

    candidates.sort(key=lambda c: c[3])
    anchors: list[tuple[int, float, float, float, float]] = []
    expected = next_expected
    for qnum, x0, x1, y0, y1 in candidates:
        if qnum == expected and 1 <= qnum <= 40:
            anchors.append((qnum, x0, x1, y0, y1))
            expected += 1
    return anchors


def _trim_vertical_whitespace(
    page: fitz.Page, x0: float, y0: float, x1: float, y1: float, pad_pt: float = 4.0
) -> tuple[float, float] | None:
    if y1 - y0 < 8.0:
        return None
    clip = fitz.Rect(x0, y0, x1, y1)
    pix = page.get_pixmap(clip=clip, dpi=100, colorspace=fitz.csGRAY, alpha=False)
    w, h = pix.width, pix.height
    if w <= 0 or h <= 0:
        return None
    samples = pix.samples
    top_row = None
    bot_row = None
    for r in range(h):
        if min(samples[r * w : (r + 1) * w]) < 248:
            top_row = r
            break
    if top_row is None:
        return None
    for r in range(h - 1, top_row - 1, -1):
        if min(samples[r * w : (r + 1) * w]) < 248:
            bot_row = r
            break
    assert bot_row is not None
    scale = (y1 - y0) / float(h)
    new_y0 = max(y0, y0 + top_row * scale - pad_pt)
    new_y1 = min(y1, y0 + (bot_row + 1) * scale + pad_pt)
    if new_y1 - new_y0 < 8.0:
        return None
    return round(new_y0, 2), round(new_y1, 2)


def _render_question_png(doc: fitz.Document, segments: list[dict], out_png: Path, dpi: int = 250) -> int:
    imgs: list[Image.Image] = []
    scale = dpi / 72.0
    for seg in segments:
        clip_r = fitz.Rect(seg["rect"])
        pm = doc[seg["page"]].get_pixmap(clip=clip_r, dpi=dpi, alpha=False)
        im = Image.frombytes("RGB", [pm.width, pm.height], pm.samples)
        if seg.get("hide_rect"):
            hx0, hy0, hx1, hy1 = seg["hide_rect"]
            px0 = max(0, int((hx0 - clip_r.x0) * scale))
            py0 = max(0, int((hy0 - clip_r.y0) * scale))
            px1 = min(im.width, int((hx1 - clip_r.x0) * scale) + 1)
            py1 = min(im.height, int((hy1 - clip_r.y0) * scale) + 1)
            if px1 > px0 and py1 > py0:
                ImageDraw.Draw(im).rectangle([px0, py0, px1, py1], fill=(255, 255, 255))
        imgs.append(im)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if len(imgs) == 1:
        imgs[0].save(out_png, format="PNG")
        return int(imgs[0].height)
    gap = 10
    total_w = max(im.width for im in imgs)
    total_h = sum(im.height for im in imgs) + gap * (len(imgs) - 1)
    canvas = Image.new("RGB", (total_w, total_h), (255, 255, 255))
    y = 0
    for im in imgs:
        canvas.paste(im, (0, y))
        y += im.height + gap
    canvas.save(out_png, format="PNG")
    return total_h


def _extract_segment_text(doc: fitz.Document, segments: list[dict]) -> str:
    """Extract normalized, CMap-decoded text inside the cropped question segments."""
    parts: list[str] = []
    for seg in segments:
        page = doc[seg["page"]]
        clip = fitz.Rect(seg["rect"])
        hide = fitz.Rect(seg["hide_rect"]) if seg.get("hide_rect") else None
        spans: list[tuple[float, float, str]] = []
        for b in page.get_text("dict")["blocks"]:
            if b["type"] != 0:
                continue
            for ln in b["lines"]:
                for sp in ln["spans"]:
                    r = fitz.Rect(sp["bbox"])
                    if not r.intersects(clip):
                        continue
                    if hide and r.intersects(hide) and r.x1 <= hide.x1 + 2.0:
                        continue
                    txt = _decode_if_shifted(sp["text"]).strip()
                    if txt:
                        spans.append((r.y0, r.x0, txt))
        spans.sort(key=lambda t: (round(t[0], 1), t[1]))
        parts.append(" ".join(t[2] for t in spans))
    norm = re.sub(r"\s+", " ", " ".join(parts)).strip()
    return norm


def parse_ms_pdf(ms_path: Path) -> dict[int, str]:
    """Parse all 40 MCQ answers (A-D or Question Discounted) from a CAIE IGCSE Mark Scheme PDF."""
    doc = fitz.open(ms_path)
    answers: dict[int, str] = {}
    for page in doc:
        txt = _decode_if_shifted(page.get_text("text"))
        for m in re.finditer(r"(?:^|\n)\s*(\d{1,2})\s+([ABCD]|Question Discounted)\s+1\b", txt):
            qnum = int(m.group(1))
            if 1 <= qnum <= 40:
                answers[qnum] = m.group(2)
    doc.close()
    if len(answers) != 40 or any(q not in answers for q in range(1, 41)):
        missing = [q for q in range(1, 41) if q not in answers]
        raise ValueError(f"{ms_path.name}: expected 40 answers, got {len(answers)} (missing {missing})")
    return answers


def _extract_qp_questions(qp_path: Path) -> tuple[fitz.Document, dict[int, tuple[list[dict], str]]]:
    """Return (doc, {qnum: (segments, normalized_text)}) for all 40 questions."""
    doc = fitz.open(qp_path)
    valid_pages = [i for i in range(len(doc)) if not _is_skip_page(doc[i], i)]

    page_anchors: list[tuple[int, list[tuple[int, float, float, float, float]], float]] = []
    next_q = 1
    max_anchor_x1 = 0.0
    stem_x0_candidates: list[float] = []
    for p_idx in valid_pages:
        page = doc[p_idx]
        anchors = _find_question_anchors(page, next_q)
        if not anchors and not page.get_text("text").strip() and page.get_images() and next_q <= 40:
            # Single-question rasterized page (e.g. 0625_w24_qp_11 p.12 Q31):
            # Place synthetic anchor at left margin (x=72..84, y=56..70) so x_left=88 excludes number & margin icon.
            anchors = [(next_q, 72.0, 84.0, 56.0, 70.0)]
        if anchors:
            next_q = anchors[-1][0] + 1
            max_anchor_x1 = max(max_anchor_x1, max(a[2] for a in anchors))
            anchor_ys = {round(a[3], 1) for a in anchors}
            for b in page.get_text("dict")["blocks"]:
                if b["type"] != 0:
                    continue
                for ln in b["lines"]:
                    lx0, ly0 = float(ln["bbox"][0]), float(ln["bbox"][1])
                    if 78.0 <= lx0 <= 105.0 and 50.0 <= ly0 <= float(page.rect.height) - 52.0:
                        if round(ly0, 1) not in anchor_ys:
                            stem_x0_candidates.append(lx0)
        footer_y = _find_footer_y(page)
        page_anchors.append((p_idx, anchors, footer_y))

    stem_x0 = min(stem_x0_candidates) if stem_x0_candidates else (max_anchor_x1 + 6.0)
    pw = float(doc[valid_pages[0]].rect.width) if valid_pages else 595.28
    x_right = round(pw - 36.0, 2)

    flat: list[tuple[int, int, float, float, float, float]] = []
    for list_idx, (_, anchors, _) in enumerate(page_anchors):
        for qnum, ax0, ax1, y0, y1 in anchors:
            flat.append((qnum, list_idx, ax0, ax1, y0, y1))

    if len(flat) != 40:
        raise ValueError(f"{qp_path.name}: expected 40 anchors, found {len(flat)}")

    results: dict[int, tuple[list[dict], str]] = {}
    prev_list_idx = -1
    prev_y_bot = 50.0
    rel_file = f"qp/{qp_path.name}"

    for idx, (qnum, list_idx, ax0, ax1, y0, ay1) in enumerate(flat):
        if list_idx != prev_list_idx:
            prev_y_bot = 50.0
            prev_list_idx = list_idx

        p_idx, _, footer_y = page_anchors[list_idx]
        page = doc[p_idx]

        if idx + 1 < len(flat) and flat[idx + 1][1] == list_idx:
            y_bot_prelim = min(footer_y, flat[idx + 1][4] - 6.0)
        else:
            y_bot_prelim = footer_y

        anchor_rect = fitz.Rect(ax0 - 2.0, y0 - 2.0, ax1 + 2.0, ay1 + 2.0)

        y_top = max(50.0, y0 - 5.0)
        min_top_y = y0
        for b in page.get_text("dict")["blocks"]:
            if b["type"] != 0:
                continue
            for ln in b["lines"]:
                for sp in ln["spans"]:
                    sx0, sy0, sx1, sy1 = sp["bbox"]
                    sp_r = fitz.Rect(sx0, sy0, sx1, sy1)
                    if sp_r.intersects(anchor_rect) and sx1 <= ax1 + 4.0:
                        continue
                    if sx0 >= ax1 + 1.0 and sy0 >= y0 - 12.0 and sy1 <= y0 + 18.0:
                        min_top_y = min(min_top_y, float(sy0))
        for d in page.get_drawings():
            dr = fitz.Rect(d["rect"])
            if dr.width > 550 or dr.height > 650:
                continue
            if dr.x0 >= ax1 + 1.0 and dr.y0 >= y0 - 12.0 and dr.y1 <= y0 + 18.0:
                min_top_y = min(min_top_y, float(dr.y0))
        y_top = min(y_top, min_top_y - 3.0)
        y_top = max(50.0, prev_y_bot + 2.0, y_top)

        min_content_x0 = stem_x0
        for b in page.get_text("dict")["blocks"]:
            if b["type"] != 0:
                continue
            for ln in b["lines"]:
                for sp in ln["spans"]:
                    sx0, sy0, sx1, sy1 = sp["bbox"]
                    if sy1 < y_top or sy0 > y_bot_prelim or sx0 < 12.0:
                        continue
                    sp_r = fitz.Rect(sx0, sy0, sx1, sy1)
                    if sp_r.intersects(anchor_rect) and sx1 <= ax1 + 4.0:
                        continue
                    if sp["text"].strip():
                        min_content_x0 = min(min_content_x0, float(sx0))
        for d in page.get_drawings():
            dr = fitz.Rect(d["rect"])
            if dr.width > 550 or dr.height > 650 or dr.x0 < 12.0:
                continue
            if dr.y1 < y_top or dr.y0 > y_bot_prelim:
                continue
            if dr.intersects(anchor_rect) and dr.x1 <= ax1 + 4.0:
                continue
            min_content_x0 = min(min_content_x0, float(dr.x0))
        for img_info in page.get_images(full=True):
            for ir in page.get_image_rects(img_info[0]):
                if ir.width > 550 or ir.height > 650 or ir.x0 < 12.0:
                    continue
                if ir.y1 < y_top or ir.y0 > y_bot_prelim:
                    continue
                min_content_x0 = min(min_content_x0, float(ir.x0))

        x_left = round(max(12.0, min(stem_x0, min_content_x0) - 4.0), 2)
        hide_rect = (
            [round(ax0 - 2.0, 2), round(y0 - 2.0, 2), round(ax1 + 2.0, 2), round(ay1 + 2.0, 2)]
            if x_left < ax1 + 2.5
            else None
        )

        prev_y_bot = y_bot_prelim
        segments: list[dict] = []

        if idx + 1 < len(flat):
            _, next_list_idx, _, _, next_y0, _ = flat[idx + 1]
            if next_list_idx == list_idx:
                y_bot = min(footer_y, next_y0 - 6.0)
                trimmed = _trim_vertical_whitespace(doc[p_idx], x_left, y_top, x_right, y_bot)
                if trimmed:
                    seg: dict = {"file": rel_file, "page": p_idx, "rect": [x_left, trimmed[0], x_right, trimmed[1]]}
                    if hide_rect:
                        seg["hide_rect"] = hide_rect
                    segments.append(seg)
            else:
                trimmed1 = _trim_vertical_whitespace(doc[p_idx], x_left, y_top, x_right, footer_y)
                if trimmed1:
                    seg = {"file": rel_file, "page": p_idx, "rect": [x_left, trimmed1[0], x_right, trimmed1[1]]}
                    if hide_rect:
                        seg["hide_rect"] = hide_rect
                    segments.append(seg)
                next_p_idx, _, _ = page_anchors[next_list_idx]
                if next_y0 - 6.0 > 64.0:
                    trimmed2 = _trim_vertical_whitespace(doc[next_p_idx], x_left, 50.0, x_right, next_y0 - 6.0)
                    if trimmed2:
                        segments.append(
                            {"file": rel_file, "page": next_p_idx, "rect": [x_left, trimmed2[0], x_right, trimmed2[1]]}
                        )
        else:
            trimmed = _trim_vertical_whitespace(doc[p_idx], x_left, y_top, x_right, footer_y)
            if trimmed:
                seg = {"file": rel_file, "page": p_idx, "rect": [x_left, trimmed[0], x_right, trimmed[1]]}
                if hide_rect:
                    seg["hide_rect"] = hide_rect
                segments.append(seg)

        if not segments:
            raise ValueError(f"{qp_path.name} q{qnum:02d}: empty segments")

        norm_txt = _extract_segment_text(doc, segments)
        results[qnum] = (segments, norm_txt)

    return doc, results


def _write_q_md(md_path: Path, meta: dict, qid: str) -> None:
    yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, default_flow_style=False).strip()
    md_path.write_text(f"---\n{yaml_str}\n---\n\n![{qid}](../assets/q_crops/{qid}.png)\n", encoding="utf-8")


def process_domain(domain: str) -> dict:
    dom_dir = DOMAINS_DIR / domain
    qp_dir = dom_dir / "raw" / "qp"
    ms_dir = dom_dir / "raw" / "ms"
    bank_dir = dom_dir / "bank"
    q_crops_dir = dom_dir / "assets" / "q_crops"
    bank_dir.mkdir(parents=True, exist_ok=True)
    q_crops_dir.mkdir(parents=True, exist_ok=True)

    # Sort QPs so Paper 2 (21/22/23) is processed BEFORE Paper 1 (11/12/13)
    def _sort_key(p: Path) -> tuple[int, str]:
        m = re.match(r"^\d{4}_([msw]\d{2})_qp_(\d{2})\.pdf$", p.name)
        if not m:
            return (9, p.name)
        var = m.group(2)
        paper_order = 0 if var.startswith("2") else 1
        return (paper_order, p.name)

    qp_files = sorted(qp_dir.glob("*.pdf"), key=_sort_key)

    # Index canonical P2 questions by (session, zone) -> list of (qid, norm_text, meta, md_path)
    p2_index: dict[tuple[str, str], list[tuple[str, str, dict, Path]]] = {}

    p2_count = 0
    p1_count = 0
    dedup_count = 0

    for qp_path in qp_files:
        m = re.match(r"^(\d{4})_([msw]\d{2})_qp_(\d{2})\.pdf$", qp_path.name)
        if not m:
            continue
        code, sess, var = m.group(1), m.group(2), m.group(3)
        year = 2000 + int(sess[1:])
        zone = var[1]  # '1', '2', or '3'
        series = "paper_2_extended" if var.startswith("2") else "paper_1_core"

        ms_path = ms_dir / f"{code}_{sess}_ms_{var}.pdf"
        answers = parse_ms_pdf(ms_path)
        doc, q_map = _extract_qp_questions(qp_path)

        for qnum in range(1, 41):
            qid = f"{code}_{sess}_qp_{var}_q{qnum:02d}"
            segments, norm_txt = q_map[qnum]

            if series == "paper_1_core":
                candidates = p2_index.get((sess, zone), [])
                matched_p2 = None
                if len(norm_txt) >= 15:
                    for p2_qid, p2_txt, p2_meta, p2_md in candidates:
                        if difflib.SequenceMatcher(None, norm_txt, p2_txt).ratio() >= 0.90:
                            matched_p2 = (p2_qid, p2_meta, p2_md)
                            break
                if matched_p2 is not None:
                    _, p2_meta, p2_md = matched_p2
                    also_in = list(p2_meta.get("also_in") or [])
                    if qid not in also_in:
                        also_in.append(qid)
                        p2_meta["also_in"] = also_in
                        _write_q_md(p2_md, p2_meta, p2_meta["id"])
                    dedup_count += 1
                    continue

            out_png = q_crops_dir / f"{qid}.png"
            _render_question_png(doc, segments, out_png, dpi=250)

            meta = {
                "id": qid,
                "domain": domain,
                "series": series,
                "year": year,
                "answer": answers[qnum],
                "crop": segments,
            }
            md_path = bank_dir / f"{qid}.md"
            _write_q_md(md_path, meta, qid)

            if series == "paper_2_extended":
                p2_index.setdefault((sess, zone), []).append((qid, norm_txt, meta, md_path))
                p2_count += 1
            else:
                p1_count += 1

        doc.close()

    return {
        "domain": domain,
        "p2_unique": p2_count,
        "p1_unique": p1_count,
        "total_unique": p2_count + p1_count,
        "dedup_also_in": dedup_count,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Crop CAIE IGCSE 0625/0620 QPs & MSs with P1-P2 dedup.")
    parser.add_argument("--domain", default="all", help="Domain name or 'all'")
    args = parser.parse_args()
    domains = DEFAULT_DOMAINS if args.domain == "all" else [args.domain]
    for dom in domains:
        res = process_domain(dom)
        print(
            f"[CROP_IGCSE] {res['domain']}: total_unique={res['total_unique']} "
            f"(P2={res['p2_unique']}, P1={res['p1_unique']}), dedup_also_in={res['dedup_also_in']}"
        )


if __name__ == "__main__":
    main()
