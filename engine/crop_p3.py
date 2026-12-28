"""Whole-question QP, MS, and ER cropper for CAIE 9701 & 9702 Paper 3."""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import numpy as np
import pymupdf as fitz
import yaml
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT / "domains"

FOOTER_MARKERS = (
    "© ucles",
    "ucles",
    "[turn over]",
    "permission to reproduce",
    "to avoid the issue of disclosure",
    "copyright acknowledgements",
    "cambridge university press",
    "cambridge assessment",
    "cambridge international education",
)

CHEM_TRAILING_CUTOFF_MARKERS = (
    "qualitative analysis notes",
    "reactions of aqueous cations",
    "reactions of cations",
    "the periodic table of elements",
    "important values, constants",
    "to avoid the issue of disclosure",
    "permission to reproduce",
    "copyright acknowledgements",
)

SKIP_GENERIC_MARKERS = (
    "blank page",
    "additional page",
    "data booklet",
    "to avoid the issue of disclosure",
    "permission to reproduce",
    "copyright acknowledgements",
)

_OCR_SINGLETON = None


def _get_ocr():
    global _OCR_SINGLETON
    if _OCR_SINGLETON is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR_SINGLETON = RapidOCR()
    return _OCR_SINGLETON


def _decode_if_shifted(txt: str) -> str:
    if any(1 <= ord(c) <= 31 and c not in "\t\n\r" for c in txt):
        return "".join(
            chr(ord(c) + 29) if (1 <= ord(c) <= 97 and c not in "\t\n\r") else c
            for c in txt
        )
    return txt


def _compact(txt: str) -> str:
    return re.sub(r"\s+", "", txt).lower()


def _page_text_lower(page: fitz.Page) -> str:
    return _decode_if_shifted(page.get_text("text")).lower()


def _is_chem_cutoff_page(page: fitz.Page) -> bool:
    """Return True if a page is a trailing boilerplate reference page (QA Notes / Periodic Table / etc.)."""
    rm = page.rotation_matrix
    for b in page.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        for ln in b["lines"]:
            lr = fitz.Rect(ln["bbox"]) * rm
            if lr.y0 > 200.0:
                continue
            t = re.sub(r"\s+", " ", _decode_if_shifted("".join(s["text"] for s in ln["spans"]))).strip().lower()
            if not t:
                continue
            if re.match(r"^(?:qualitative analysis notes|reactions of (?:aqueous )?cations|the periodic table of elements|important values,\s*constants|to avoid the issue of disclosure|permission to reproduce|copyright acknowledgements)", t):
                return True
    return False


def _page_has_allandnone(pg: fitz.Page) -> bool:
    tot_chars = 0
    alln_chars = 0
    for b in pg.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        for ln in b["lines"]:
            for s in ln["spans"]:
                t = s["text"].strip()
                if not t:
                    continue
                tot_chars += len(t)
                if "AllAndNone" in (s.get("font") or ""):
                    alln_chars += len(t)
    return tot_chars > 0 and (alln_chars / tot_chars) >= 0.25


def _is_image_only_page(pg: fitz.Page) -> bool:
    return len(pg.get_text("text").strip()) == 0 and len(pg.get_images()) > 0


def _ocr_strip_text(pg: fitz.Page, y0: float, y1: float, x0: float = 40.0, x1: float | None = None, dpi: int = 120) -> str:
    pw = float(pg.rect.width)
    rx1 = pw - 40.0 if x1 is None else x1
    clip = fitz.Rect(x0, y0, rx1, y1)
    pm = pg.get_pixmap(clip=clip, dpi=dpi, alpha=False)
    arr = np.array(Image.frombytes("RGB", [pm.width, pm.height], pm.samples))
    res, _ = _get_ocr()(arr)
    return " ".join(str(item[1]) for item in (res or []))


def _ocr_page_lines(pg: fitz.Page, dpi: int = 120) -> list[tuple[float, float, str]]:
    """Return [(x0_pt, y0_pt, text), ...] from OCR of a whole page."""
    pm = pg.get_pixmap(dpi=dpi, alpha=False)
    sx = float(pg.rect.width) / max(1, pm.width)
    sy = float(pg.rect.height) / max(1, pm.height)
    arr = np.array(Image.frombytes("RGB", [pm.width, pm.height], pm.samples))
    res, _ = _get_ocr()(arr)
    out: list[tuple[float, float, str]] = []
    for item in (res or []):
        box, txt = item[0], str(item[1])
        x0 = min(pt[0] for pt in box) * sx
        y0 = min(pt[1] for pt in box) * sy
        out.append((x0, y0, txt))
    return out


def _has_body_text(pg: fitz.Page) -> bool:
    h = float(pg.rect.height)
    rm = pg.rotation_matrix
    for b in pg.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        for ln in b["lines"]:
            lr = fitz.Rect(ln["bbox"]) * rm
            if 58.0 <= lr.y0 <= h - 62.0:
                t = _decode_if_shifted("".join(s["text"] for s in ln["spans"])).strip()
                if not t:
                    continue
                low = t.lower()
                if low in ("[turn over]", "turn over") or re.match(r"^\d{1,2}$", t):
                    continue
                return True
    return False


def _is_physics_blank_graph_page(pg: fitz.Page) -> bool:
    """Return True if a 9702 P3 page is a pure blank 2mm graph-paper page."""
    if _is_image_only_page(pg):
        # Quick pixel check: graph paper has mostly uniform light grid lines & no heavy dark text blocks
        txt = _ocr_strip_text(pg, 65.0, float(pg.rect.height) - 70.0, dpi=80).strip()
        return len(re.sub(r"\W+", "", txt)) < 12
    if _has_body_text(pg):
        return False
    # No body text; if it has lots of drawings (grid lines), it's a blank graph page
    return len(pg.get_drawings()) >= 40


def _is_blank_page(pg: fitz.Page) -> bool:
    if _is_image_only_page(pg):
        txt = _ocr_strip_text(pg, 80.0, float(pg.rect.height) - 80.0, dpi=70).strip().lower()
        return "blank page" in txt or len(re.sub(r"\W+", "", txt)) < 6
    low = _page_text_lower(pg)
    if "blank page" in low:
        return True
    if not _has_body_text(pg) and not pg.get_drawings() and not pg.get_images():
        return True
    return False


def _find_footer_y(page: fitz.Page, default_bottom: float = 52.0) -> float:
    h = float(page.rect.height)
    limit = h - default_bottom
    rm = page.rotation_matrix
    for b in page.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        for ln in b["lines"]:
            lr = fitz.Rect(ln["bbox"]) * rm
            if lr.y0 < h - 260.0:
                continue
            ltxt = re.sub(
                r"\s+", " ", _decode_if_shifted("".join(s["text"] for s in ln["spans"]))
            ).strip()
            low = ltxt.lower()
            if any(m in low for m in FOOTER_MARKERS) or re.match(r"^970[12]/\d{2}/", ltxt):
                limit = min(limit, lr.y0 - 10.0)
    return limit


def _trim_vertical_whitespace(
    page: fitz.Page, x0: float, y0: float, x1: float, y1: float, pad_pt: float = 4.0
) -> tuple[float, float] | None:
    if y1 - y0 < 8.0 or x1 - x0 < 20.0:
        return None
    clip = fitz.Rect(x0, y0, x1, y1)
    pix = page.get_pixmap(clip=clip, dpi=90, colorspace=fitz.csGRAY, alpha=False)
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


def _render_stitched_png(
    doc: fitz.Document,
    rects: list[list[float]],
    out_png: Path,
    dpi: int = 180,
) -> None:
    imgs: list[Image.Image] = []
    for p_idx, x0, y0, x1, y1 in rects:
        pm = doc[int(p_idx)].get_pixmap(clip=fitz.Rect(x0, y0, x1, y1), dpi=dpi, alpha=False)
        imgs.append(Image.frombytes("RGB", [pm.width, pm.height], pm.samples))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if len(imgs) == 1:
        imgs[0].save(out_png, format="PNG")
        return
    gap = 6
    total_w = max(im.width for im in imgs)
    total_h = sum(im.height for im in imgs) + gap * (len(imgs) - 1)
    canvas = Image.new("RGB", (total_w, total_h), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    y = 0
    for idx, im in enumerate(imgs):
        canvas.paste(im, (0, y))
        y += im.height
        if idx < len(imgs) - 1:
            div_y = y + gap // 2
            draw.line([(0, div_y), (total_w, div_y)], fill=(204, 204, 204), width=1)
            y += gap
    canvas.save(out_png, format="PNG")


def _extract_9701_qp_crops(qp_path: Path) -> tuple[dict[int, list[list[float]]], list[str]]:
    """Slice 9701 P3 QP into whole questions (Q1, Q2, optional Q3), excluding trailing QA Notes."""
    doc = fitz.open(qp_path)
    notes: list[str] = []
    pw = float(doc[0].rect.width) if len(doc) else 595.28
    x_left, x_right = 48.0, round(pw - 48.0, 2)

    is_all_img = len(doc) > 1 and all(_is_image_only_page(doc[i]) for i in range(1, min(4, len(doc))))
    has_alln = any(_page_has_allandnone(doc[i]) for i in range(1, min(4, len(doc))))

    # Step 1: determine valid content pages (stop at Qualitative Analysis Notes / Periodic Table)
    compact_cutoff = (
        "qualitativeanalysisnotes",
        "periodictable",
        "importantvalues",
        "reactionsofaqueouscations",
        "reactionsofcations",
        "disclosureofanswer",
    )
    valid_pages: list[int] = []
    for i in range(1, len(doc)):
        pg = doc[i]
        if is_all_img:
            if i >= 6:
                hdr_c = _compact(_ocr_strip_text(pg, 45.0, 130.0, dpi=90))
                if any(m in hdr_c for m in compact_cutoff):
                    break
                if "blankpage" in hdr_c:
                    continue
            valid_pages.append(i)
            continue
        if has_alln or _page_has_allandnone(pg):
            if i >= 6:
                hdr_c = _compact(_ocr_strip_text(pg, 45.0, 130.0, dpi=90))
                if any(m in hdr_c for m in compact_cutoff):
                    break
                if "blankpage" in hdr_c:
                    continue
            if _is_blank_page(pg):
                continue
            valid_pages.append(i)
            continue

        if _is_chem_cutoff_page(pg):
            break
        low = _page_text_lower(pg)
        if any(m in low for m in SKIP_GENERIC_MARKERS) or _is_blank_page(pg):
            continue
        valid_pages.append(i)

    if not valid_pages:
        doc.close()
        return {}, ["no_valid_pages"]

    # Step 2: find question anchors (q_num, valid_pos, y_start)
    anchors: list[tuple[int, int, float]] = []
    expected = 1
    max_q = 3

    for pos, p_idx in enumerate(valid_pages):
        pg = doc[p_idx]
        h = float(pg.rect.height)
        rm = pg.rotation_matrix

        if is_all_img:
            if expected == 1 and pos == 0:
                anchors.append((1, pos, 54.0))
                expected = 2
            elif expected <= max_q:
                hdr_c = _compact(_ocr_strip_text(pg, 45.0, 180.0, dpi=90))
                if "qualitativeanalysis" in hdr_c and "notes" not in hdr_c and expected in (2, 3):
                    # Qualitative section start
                    anchors.append((expected, pos, 54.0))
                    expected += 1
                else:
                    # Check narrow left margin strip for standalone bold question number
                    margin_txt = _ocr_strip_text(pg, 50.0, float(pg.rect.height) - 80.0, x0=55.0, x1=95.0, dpi=90)
                    m_q = re.search(rf"(?:^|\s)({expected})(?:\s|$)", margin_txt)
                    if m_q and pos >= 1:
                        anchors.append((expected, pos, 54.0))
                        expected += 1
            continue

        if has_alln or _page_has_allandnone(pg):
            cands: list[tuple[int, float]] = []
            for b in pg.get_text("dict")["blocks"]:
                if b["type"] != 0:
                    continue
                for ln in b["lines"]:
                    lr = fitz.Rect(ln["bbox"]) * rm
                    if 68.0 <= lr.x0 <= 78.0 and 54.0 <= lr.y0 <= h - 56.0 and 4.5 <= lr.width <= 22.0 and lr.height < 20.0:
                        raw_t = "".join(s["text"] for s in ln["spans"])
                        if raw_t.strip("\x05 \t\r\n") and expected <= max_q:
                            cands.append((expected, float(lr.y0)))
                            expected += 1
            # For AllAndNone pages, also verify Qualitative analysis heading isn't skipped if right above anchor
            if cands and cands[0][1] > 140.0 and pos > 0:
                hdr_c = _compact(_ocr_strip_text(pg, 50.0, 120.0, dpi=90))
                if "qualitativeanalysis" in hdr_c and "notes" not in hdr_c:
                    cands[0] = (cands[0][0], 54.0)
            for qn, y0 in cands:
                anchors.append((qn, pos, y0))
            continue

        # Standard native-text PDF
        qual_hdr_y = None
        cands = []
        for b in pg.get_text("dict")["blocks"]:
            if b["type"] != 0:
                continue
            for ln in b["lines"]:
                lr = fitz.Rect(ln["bbox"]) * rm
                if lr.y0 < 50.0 or lr.y0 > h - 52.0:
                    continue
                txt = _decode_if_shifted("".join(s["text"] for s in ln["spans"])).strip()
                if txt.lower() == "qualitative analysis" and lr.y0 < h * 0.75:
                    qual_hdr_y = min(qual_hdr_y or float(lr.y0), float(lr.y0))
                if lr.x0 < 48.0 or lr.x0 > 85.0:
                    continue
                m_q = re.match(r"^(\d{1,2})(?:\s|$)", txt)
                if not m_q:
                    continue
                is_bold = any(
                    (s.get("flags", 0) & 16) != 0 or "Bold" in (s.get("font") or "")
                    for s in ln["spans"]
                    if s["text"].strip() and s["text"].strip()[0].isdigit()
                )
                if is_bold:
                    cands.append((int(m_q.group(1)), float(lr.y0)))
        cands.sort(key=lambda c: c[1])
        for qn, y0 in cands:
            if qn == expected and qn <= max_q:
                start_y = qual_hdr_y if (qual_hdr_y is not None and qual_hdr_y < y0 and qn >= 2) else y0
                if qn == 1:
                    start_y = 54.0  # include Quantitative Analysis heading on page 2
                anchors.append((qn, pos, start_y))
                expected += 1

    # Fallback: if anchor 1 wasn't matched on pos 0, force start of Q1 at top of first valid page
    if not anchors and valid_pages:
        anchors.append((1, 0, 54.0))
        notes.append("forced_q1_start")

    # Step 3: build segments per question, excluding standalone "Qualitative Analysis" intro pages from previous Q
    qual_intro_pages: set[int] = set()
    if not is_all_img and not has_alln:
        for p_idx in valid_pages:
            low = _page_text_lower(doc[p_idx])
            if "qualitative analysis" in low and "notes" not in low:
                # Does this page have a question anchor?
                has_anchor = any(valid_pages[pos] == p_idx for _, pos, _ in anchors)
                if not has_anchor and len(low) < 1200:
                    qual_intro_pages.add(p_idx)

    q_map: dict[int, list[list[float]]] = {}
    for idx, (qn, pos_s, y_s) in enumerate(anchors):
        if idx + 1 < len(anchors):
            _, pos_e, y_e = anchors[idx + 1]
        else:
            pos_e = len(valid_pages) - 1
            y_e = _find_footer_y(doc[valid_pages[pos_e]]) + 6.0

        segs: list[list[float]] = []
        # If the immediately preceding page was a standalone Qualitative Analysis intro page, prepend it
        if pos_s > 0 and valid_pages[pos_s - 1] in qual_intro_pages:
            pre_idx = valid_pages[pos_s - 1]
            tr = _trim_vertical_whitespace(doc[pre_idx], x_left, 54.0, x_right, _find_footer_y(doc[pre_idx]))
            if tr:
                segs.append([pre_idx, x_left, tr[0], x_right, tr[1]])

        if pos_s == pos_e:
            p_idx = valid_pages[pos_s]
            y_bot = min(_find_footer_y(doc[p_idx]), y_e - 6.0)
            tr = _trim_vertical_whitespace(doc[p_idx], x_left, max(54.0, y_s - 4.0), x_right, y_bot)
            if tr:
                segs.append([p_idx, x_left, tr[0], x_right, tr[1]])
        else:
            for pos in range(pos_s, pos_e + 1):
                p_idx = valid_pages[pos]
                if p_idx in qual_intro_pages:
                    continue
                y_top = max(54.0, y_s - 4.0) if pos == pos_s else 54.0
                y_bot = min(_find_footer_y(doc[p_idx]), y_e - 6.0) if pos == pos_e else _find_footer_y(doc[p_idx])
                if pos == pos_e and y_bot <= 64.0:
                    continue
                tr = _trim_vertical_whitespace(doc[p_idx], x_left, y_top, x_right, y_bot)
                if tr:
                    segs.append([p_idx, x_left, tr[0], x_right, tr[1]])
        if segs:
            q_map[qn] = segs

    doc.close()
    return q_map, notes


def _extract_9702_qp_crops(qp_path: Path) -> tuple[dict[int, list[list[float]]], list[str]]:
    """Slice 9702 P3 QP into Q1 and Q2, excluding pure blank 2mm graph-paper pages."""
    doc = fitz.open(qp_path)
    notes: list[str] = []
    pw = float(doc[0].rect.width) if len(doc) else 595.28
    x_left, x_right = 48.0, round(pw - 48.0, 2)

    is_all_img = len(doc) > 1 and all(_is_image_only_page(doc[i]) for i in range(1, min(4, len(doc))))
    has_alln = any(_page_has_allandnone(doc[i]) for i in range(1, min(4, len(doc))))

    valid_pages: list[int] = []
    graph_pages_dropped = 0
    for i in range(1, len(doc)):
        pg = doc[i]
        if is_all_img:
            if _is_blank_page(pg):
                continue
            if _is_physics_blank_graph_page(pg):
                graph_pages_dropped += 1
                continue
            if i >= len(doc) - 1:
                hdr_c = _compact(_ocr_strip_text(pg, 45.0, 180.0, dpi=80))
                if any(m in hdr_c for m in ("permissiontoreproduce", "disclosureofanswer", "copyrightacknowledgements", "blankpage")):
                    continue
            valid_pages.append(i)
            continue

        if has_alln or _page_has_allandnone(pg):
            if _is_physics_blank_graph_page(pg):
                graph_pages_dropped += 1
                continue
            if _is_blank_page(pg):
                continue
            if i >= len(doc) - 1:
                hdr_c = _compact(_ocr_strip_text(pg, 45.0, 180.0, dpi=80))
                if any(m in hdr_c for m in ("permissiontoreproduce", "disclosureofanswer", "copyrightacknowledgements", "blankpage")):
                    continue
            valid_pages.append(i)
            continue

        low = _page_text_lower(pg)
        if any(m in low for m in SKIP_GENERIC_MARKERS):
            continue
        if _is_physics_blank_graph_page(pg):
            graph_pages_dropped += 1
            continue
        if _is_blank_page(pg):
            continue
        valid_pages.append(i)

    if graph_pages_dropped:
        notes.append(f"dropped_graph_pages={graph_pages_dropped}")
    if not valid_pages:
        doc.close()
        return {}, ["no_valid_pages"]

    anchors: list[tuple[int, int, float]] = []
    expected = 1
    max_q = 2

    for pos, p_idx in enumerate(valid_pages):
        pg = doc[p_idx]
        h = float(pg.rect.height)
        rm = pg.rotation_matrix

        if is_all_img:
            if expected == 1 and pos == 0:
                anchors.append((1, pos, 54.0))
                expected = 2
            elif expected == 2 and pos >= 2:
                hdr_c = _compact(_ocr_strip_text(pg, 45.0, 160.0, dpi=90))
                if "inthisexperiment" in hdr_c or "youmaynotneed" in hdr_c:
                    anchors.append((2, pos, 54.0))
                    expected = 3
            continue

        if has_alln or _page_has_allandnone(pg):
            if _is_image_only_page(pg):
                if expected == 1 and pos == 0:
                    anchors.append((1, pos, 54.0))
                    expected = 2
                elif expected == 2 and pos >= 2:
                    hdr_c = _compact(_ocr_strip_text(pg, 45.0, 180.0, dpi=90))
                    if "inthisexperiment" in hdr_c or "youmaynotneed" in hdr_c:
                        anchors.append((2, pos, 54.0))
                        expected = 3
                continue
            for b in pg.get_text("dict")["blocks"]:
                if b["type"] != 0:
                    continue
                for ln in b["lines"]:
                    lr = fitz.Rect(ln["bbox"]) * rm
                    if 68.0 <= lr.x0 <= 78.0 and 54.0 <= lr.y0 <= h - 56.0 and 4.5 <= lr.width <= 22.0 and lr.height < 20.0:
                        raw_t = "".join(s["text"] for s in ln["spans"])
                        if raw_t.strip("\x05 \t\r\n") and expected <= max_q:
                            anchors.append((expected, pos, float(lr.y0)))
                            expected += 1
            continue

        cands: list[tuple[int, float]] = []
        for b in pg.get_text("dict")["blocks"]:
            if b["type"] != 0:
                continue
            for ln in b["lines"]:
                lr = fitz.Rect(ln["bbox"]) * rm
                if lr.x0 < 48.0 or lr.x0 > 85.0 or lr.y0 < 54.0 or lr.y0 > h - 52.0:
                    continue
                txt = _decode_if_shifted("".join(s["text"] for s in ln["spans"])).strip()
                m_q = re.match(r"^(\d{1,2})(?:\s|$)", txt)
                if not m_q:
                    continue
                is_bold = any(
                    (s.get("flags", 0) & 16) != 0 or "Bold" in (s.get("font") or "")
                    for s in ln["spans"]
                    if s["text"].strip() and s["text"].strip()[0].isdigit()
                )
                if is_bold:
                    cands.append((int(m_q.group(1)), float(lr.y0)))
        cands.sort(key=lambda c: c[1])
        for qn, y0 in cands:
            if qn == expected and qn <= max_q:
                anchors.append((qn, pos, max(54.0, y0 - 20.0) if qn == 1 else max(54.0, y0 - 16.0)))
                expected += 1

    if not anchors and valid_pages:
        anchors.append((1, 0, 54.0))
        notes.append("forced_q1_start")

    q_map: dict[int, list[list[float]]] = {}
    for idx, (qn, pos_s, y_s) in enumerate(anchors):
        if idx + 1 < len(anchors):
            _, pos_e, y_e = anchors[idx + 1]
        else:
            pos_e = len(valid_pages) - 1
            y_e = _find_footer_y(doc[valid_pages[pos_e]]) + 6.0

        segs: list[list[float]] = []
        if pos_s == pos_e:
            p_idx = valid_pages[pos_s]
            y_bot = min(_find_footer_y(doc[p_idx]), y_e - 6.0)
            tr = _trim_vertical_whitespace(doc[p_idx], x_left, max(54.0, y_s - 4.0), x_right, y_bot)
            if tr:
                segs.append([p_idx, x_left, tr[0], x_right, tr[1]])
        else:
            for pos in range(pos_s, pos_e + 1):
                p_idx = valid_pages[pos]
                y_top = max(54.0, y_s - 4.0) if pos == pos_s else 54.0
                y_bot = min(_find_footer_y(doc[p_idx]), y_e - 6.0) if pos == pos_e else _find_footer_y(doc[p_idx])
                if pos == pos_e and y_bot <= 64.0:
                    continue
                tr = _trim_vertical_whitespace(doc[p_idx], x_left, y_top, x_right, y_bot)
                if tr:
                    segs.append([p_idx, x_left, tr[0], x_right, tr[1]])
        if segs:
            q_map[qn] = segs

    doc.close()
    return q_map, notes


def _extract_ms_crops(ms_path: Path, max_q: int = 3) -> dict[int, list[list[float]]]:
    """Return {q_num: [[page, x0, y0, x1, y1], ...]} for a CAIE P3 Mark Scheme PDF."""
    if not ms_path.is_file():
        return {}
    doc = fitz.open(ms_path)
    table_pages: list[tuple[int, float]] = []
    for p_idx in range(len(doc)):
        pg = doc[p_idx]
        rm = pg.rotation_matrix
        q_hdr_y = None
        has_ans_hdr = False
        for b in pg.get_text("dict")["blocks"]:
            if b["type"] != 0:
                continue
            for ln in b["lines"]:
                lr = fitz.Rect(ln["bbox"]) * rm
                if lr.y0 > 130.0:
                    continue
                t = _decode_if_shifted("".join(s["text"] for s in ln["spans"])).strip()
                if t == "Question":
                    q_hdr_y = max(q_hdr_y or 0.0, float(lr.y1) + 2.0)
                elif t == "Answer":
                    has_ans_hdr = True
        if q_hdr_y is not None and has_ans_hdr:
            table_pages.append((p_idx, q_hdr_y))

    if not table_pages:
        doc.close()
        return {}

    pw = float(doc[table_pages[0][0]].rect.width)
    x_left, x_right = 40.0, round(pw - 40.0, 2)
    anchors: list[tuple[int, int, float]] = []
    expected = 1
    for pos, (p_idx, y_hdr) in enumerate(table_pages):
        pg = doc[p_idx]
        h = float(pg.rect.height)
        rm = pg.rotation_matrix
        cands: list[tuple[int, float]] = []
        for b in pg.get_text("dict")["blocks"]:
            if b["type"] != 0:
                continue
            for ln in b["lines"]:
                lr = fitz.Rect(ln["bbox"]) * rm
                if lr.x0 < 50.0 or lr.x0 > 125.0 or lr.y0 < y_hdr - 2.0 or lr.y0 > h - 46.0:
                    continue
                t = _decode_if_shifted("".join(s["text"] for s in ln["spans"])).strip()
                m_q = re.match(r"^(\d{1,2})(?:\([a-z]+\)|$|\s)", t)
                if m_q:
                    cands.append((int(m_q.group(1)), float(lr.y0)))
        cands.sort(key=lambda c: c[1])
        for qn, y0 in cands:
            if qn == expected and qn <= max_q:
                anchors.append((qn, pos, y0))
                expected += 1

    ms_map: dict[int, list[list[float]]] = {}
    for idx, (qn, pos_s, y_s) in enumerate(anchors):
        if idx + 1 < len(anchors):
            _, pos_e, y_e = anchors[idx + 1]
        else:
            pos_e = len(table_pages) - 1
            y_e = _find_footer_y(doc[table_pages[pos_e][0]], default_bottom=46.0) + 4.0

        segs: list[list[float]] = []
        if pos_s == pos_e:
            p_idx, y_hdr = table_pages[pos_s]
            y_bot = min(_find_footer_y(doc[p_idx], default_bottom=46.0), y_e - 4.0)
            tr = _trim_vertical_whitespace(doc[p_idx], x_left, max(y_hdr, y_s - 4.0), x_right, y_bot)
            if tr:
                segs.append([p_idx, x_left, tr[0], x_right, tr[1]])
        else:
            for pos in range(pos_s, pos_e + 1):
                p_idx, y_hdr = table_pages[pos]
                y_top = max(y_hdr, y_s - 4.0) if pos == pos_s else y_hdr
                y_bot = (
                    min(_find_footer_y(doc[p_idx], default_bottom=46.0), y_e - 4.0)
                    if pos == pos_e
                    else _find_footer_y(doc[p_idx], default_bottom=46.0)
                )
                if pos == pos_e and y_bot <= y_hdr + 6.0:
                    continue
                tr = _trim_vertical_whitespace(doc[p_idx], x_left, y_top, x_right, y_bot)
                if tr:
                    segs.append([p_idx, x_left, tr[0], x_right, tr[1]])
        if segs:
            ms_map[qn] = segs

    doc.close()
    return ms_map


def _extract_er_crops(er_path: Path, subject: str) -> dict[tuple[str, int], list[list[float]]]:
    """Return {(variant, qnum): [[page, x0, y0, x1, y1], ...]} for Paper 3 variants (31-36)."""
    if not er_path.is_file():
        return {}
    doc = fitz.open(er_path)
    valid_vars = {"31", "32", "33", "34", "35", "36"}
    events: list[tuple[int, float, str, str]] = []
    for p_idx in range(len(doc)):
        pg = doc[p_idx]
        for b in pg.get_text("dict")["blocks"]:
            if b["type"] != 0:
                continue
            for ln in b["lines"]:
                ly0 = float(ln["bbox"][1])
                ltxt = "".join(s["text"] for s in ln["spans"]).strip()
                m_pap = re.match(rf"^Paper\s+{re.escape(subject)}/(\d{{2}})\b", ltxt)
                if m_pap:
                    events.append((p_idx, ly0, "paper", m_pap.group(1)))
                    continue
                m_q = re.match(r"^Questi?on\s+(\d{1,2})\b", ltxt, re.IGNORECASE)
                if m_q and ly0 >= 45.0:
                    events.append((p_idx, ly0, "question", m_q.group(1)))
                    continue
                if ly0 >= 45.0:
                    low = ltxt.lower()
                    if low in {"physics", "chemistry"} or low.startswith(("key messages", "general comments")):
                        events.append((p_idx, ly0 - 2.0, "section", ltxt))

    pw = float(doc[0].rect.width) if len(doc) else 595.28
    x0, x1 = 42.0, round(pw - 42.0, 2)
    cur_var: str | None = None
    out: dict[tuple[str, int], list[list[float]]] = {}

    for idx, (p_idx, y0, kind, val) in enumerate(events):
        if kind == "paper":
            cur_var = val if val in valid_vars else None
            continue
        if kind == "question" and cur_var is not None:
            qn = int(val)
            if idx + 1 < len(events):
                np_idx, ny0, _, _ = events[idx + 1]
            else:
                np_idx, ny0 = p_idx, _find_footer_y(doc[p_idx], default_bottom=48.0)
            segs: list[list[float]] = []
            if p_idx == np_idx:
                y_bot = min(_find_footer_y(doc[p_idx], default_bottom=48.0), ny0 - 6.0)
                tr = _trim_vertical_whitespace(doc[p_idx], x0, max(50.0, y0 - 4.0), x1, y_bot)
                if tr:
                    segs.append([p_idx, x0, tr[0], x1, tr[1]])
            else:
                for p in range(p_idx, np_idx + 1):
                    yt = max(50.0, y0 - 4.0) if p == p_idx else 52.0
                    yb = (
                        min(_find_footer_y(doc[p], default_bottom=48.0), ny0 - 6.0)
                        if p == np_idx
                        else _find_footer_y(doc[p], default_bottom=48.0)
                    )
                    if p == np_idx and yb <= 60.0:
                        continue
                    tr = _trim_vertical_whitespace(doc[p], x0, yt, x1, yb)
                    if tr:
                        segs.append([p, x0, tr[0], x1, tr[1]])
            if segs:
                out[(cur_var, qn)] = segs

    doc.close()
    return out


def process_domain(domain: str, *, pilot_papers: list[str] | None = None, clean: bool = False) -> dict:
    dom_dir = DOMAINS_DIR / domain
    subject = domain.split("_")[1]
    max_q = 3 if subject == "9701" else 2

    qp_dir = dom_dir / "raw" / "qp"
    ms_dir = dom_dir / "raw" / "ms"
    er_dir = dom_dir / "raw" / "er"
    bank_dir = dom_dir / "bank"
    q_crops_dir = dom_dir / "assets" / "q_crops"
    ms_crops_dir = dom_dir / "assets" / "ms_crops"
    er_crops_dir = dom_dir / "assets" / "er_crops"

    if clean:
        for d in (bank_dir, q_crops_dir, ms_crops_dir, er_crops_dir):
            if d.is_dir():
                for f in d.glob("*"):
                    if f.is_file():
                        f.unlink()

    er_cache: dict[str, dict[tuple[str, int], list[list[float]]]] = {}
    qp_files = sorted(qp_dir.glob("*.pdf"))
    if pilot_papers:
        qp_files = [p for p in qp_files if p.stem in pilot_papers]

    q_counts: dict[int, int] = {}
    total_q = 0
    ms_matched = 0
    er_matched = 0
    skipped: list[str] = []
    flagged: list[str] = []

    for qp_idx, qp_path in enumerate(qp_files, 1):
        paper_id = qp_path.stem
        m_id = re.match(rf"^{re.escape(subject)}_([msw])(\d{{2}})_qp_(\d{{2}})$", paper_id)
        if not m_id:
            continue
        series, yy, variant = m_id.group(1), m_id.group(2), m_id.group(3)
        year = 2000 + int(yy)

        if subject == "9701":
            q_map, notes = _extract_9701_qp_crops(qp_path)
        else:
            q_map, notes = _extract_9702_qp_crops(qp_path)

        if qp_idx % 10 == 0 or qp_idx == len(qp_files):
            print(f"  [{domain}] {qp_idx}/{len(qp_files)} papers sliced (total_q={total_q})", flush=True)

        if not q_map:
            skipped.append(f"{paper_id} ({','.join(notes) or 'empty'})")
            continue
        if len(q_map) < 2:
            flagged.append(f"{paper_id}: only {sorted(q_map.keys())} ({','.join(notes)})")
        elif "forced_q1_start" in notes:
            flagged.append(f"{paper_id}: {','.join(notes)}")

        ms_path = ms_dir / f"{subject}_{series}{yy}_ms_{variant}.pdf"
        ms_map = _extract_ms_crops(ms_path, max_q=max_q)

        er_fn = f"{subject}_{series}{yy}_er.pdf"
        if er_fn not in er_cache:
            er_cache[er_fn] = _extract_er_crops(er_dir / er_fn, subject)
        er_map = er_cache[er_fn]

        qp_doc = fitz.open(qp_path)
        ms_doc = fitz.open(ms_path) if ms_path.is_file() else None
        er_doc = fitz.open(er_dir / er_fn) if (er_dir / er_fn).is_file() else None

        try:
            for qn, q_segs in sorted(q_map.items()):
                qid = f"{paper_id}_q{qn:02d}"
                total_q += 1
                q_counts[qn] = q_counts.get(qn, 0) + 1
                _render_stitched_png(qp_doc, q_segs, q_crops_dir / f"{qid}.png", dpi=180)

                ms_segs = ms_map.get(qn)
                if ms_segs and ms_doc is not None:
                    ms_matched += 1
                    _render_stitched_png(ms_doc, ms_segs, ms_crops_dir / f"{qid}.png", dpi=180)

                er_segs = er_map.get((variant, qn))
                if er_segs and er_doc is not None:
                    er_matched += 1
                    _render_stitched_png(er_doc, er_segs, er_crops_dir / f"{qid}.png", dpi=180)

                meta = {
                    "id": qid,
                    "domain": domain,
                    "year": year,
                    "series": series,
                    "paper": int(variant),
                    "q_num": qn,
                    "format": "structured",
                    "crops": q_segs,
                }
                if ms_segs:
                    meta["ms_crops"] = ms_segs
                if er_segs:
                    meta["er_crops"] = er_segs

                yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, default_flow_style=None).strip()
                body = f"![{qid}.png](../assets/q_crops/{qid}.png)"
                (bank_dir / f"{qid}.md").write_text(f"---\n{yaml_str}\n---\n\n{body}\n", encoding="utf-8")
        finally:
            qp_doc.close()
            if ms_doc is not None:
                ms_doc.close()
            if er_doc is not None:
                er_doc.close()

    return {
        "domain": domain,
        "papers": len(qp_files),
        "total_q": total_q,
        "q_counts": q_counts,
        "ms_matched": ms_matched,
        "er_matched": er_matched,
        "skipped": skipped,
        "flagged": flagged,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Whole-question Paper 3 QP/MS/ER cropper.")
    parser.add_argument("--domain", default="all", help="caie_9701_p3, caie_9702_p3, or all")
    parser.add_argument("--papers", nargs="*", help="Optional paper IDs for pilot run")
    parser.add_argument("--clean", action="store_true", help="Clean bank/ and assets/*_crops before slicing")
    args = parser.parse_args()
    targets = ["caie_9701_p3", "caie_9702_p3"] if args.domain == "all" else [args.domain]
    for dom in targets:
        res = process_domain(dom, pilot_papers=args.papers, clean=args.clean)
        print(
            f"[P3] {res['domain']}: papers={res['papers']} total_q={res['total_q']} "
            f"breakdown={dict(sorted(res['q_counts'].items()))} "
            f"ms_matched={res['ms_matched']} er_matched={res['er_matched']} "
            f"skipped={res['skipped']} flagged={res['flagged']}",
            flush=True,
        )


if __name__ == "__main__":
    main()
