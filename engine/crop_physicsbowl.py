"""
Segment, crop, render 250 DPI PNGs, and extract official answers + er_crop
worked solutions for domains/physics_bowl (2007-2026, skipping 2020).
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF
import yaml
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
DOMAIN_DIR = ROOT / "domains" / "physics_bowl"
RAW_DIR = DOMAIN_DIR / "raw"
QP_DIR = RAW_DIR / "qp"
SOL_DIR = RAW_DIR / "sol"
BANK_DIR = DOMAIN_DIR / "bank"
Q_ASSETS_DIR = DOMAIN_DIR / "assets" / "q_crops"
ER_ASSETS_DIR = DOMAIN_DIR / "assets" / "er_crops"

DPI = 250
ZOOM = DPI / 72.0

YEARS = [y for y in range(2007, 2027) if y != 2020]
SOL_1COL_YEARS = {2007, 2010, 2018, 2026}

STOP_BANNER_RE = re.compile(
    r"(?:"
    r"ATTENTION\s*:|"
    r"All\s+Division\b|"
    r"Division\s+(?:I|II|1|2)\s+students|"
    r"START\s+HERE|"
    r"STOP\s+HERE|"
    r"Do\s+not\s+answer|"
    r"END\s+OF\s+(?:EXAM|TEST|QUESTIONS)"
    r")",
    re.IGNORECASE,
)

# Running headers/footers and division separator banners to ignore/strip
BANNER_RE = re.compile(
    r"^(?:"
    r"Divisions?\s*[12I]\s*(?:&|and)?\s*(?:2|II)?\s*(?:only)?|"
    r"DIVISION\s*[12]|"
    r"ATTENTION\s*:.*|"
    r"All\s+Division\s+(?:I|II|1|2)\s+students.*|"
    r"Division\s+(?:I|II|1|2)\s+only|"
    r"Copyright\s+©?\s*\d{4}.*|AAPT.*|"
    r"PhysicsBowl\s+\d{4}.*|"
    r"\d{4}\s+PhysicsBowl.*|"
    r"END(?:\s+OF\s+(?:EXAM|TEST|QUESTIONS))?|"
    r"Page\s+\d+(?:\s+of\s+\d+)?"
    r")$",
    re.IGNORECASE,
)

# Shared-stem header detector (excluding Division I/II 1-40 / 11-50 / 41-50 instructions)
SHARED_STEM_RE = re.compile(
    r"(?:Questions?\s+(\d{1,2})\s*(?:and|&|-|–|—|to|through)\s*(\d{1,2})|"
    r"Use\s+the\s+following\s+information\s+for\s+Questions?\s+(\d{1,2})\s*(?:and|&|-|–|—|to|through)\s*(\d{1,2}))",
    re.IGNORECASE,
)

Q_ANCHOR_RE = re.compile(r"^\s*(\d{1,2})\.\s+(.+)$")
SOL_ANCHOR_RE = re.compile(r"^\s*(\d{1,2})\.\s*([A-Ea-e])(?:\b|[….\s])")


@dataclass
class Segment:
    rel_file: str
    page_idx: int
    rect: list[float]  # [x0, y0, x1, y1]
    text: str
    hide_rects: list[list[float]] = field(default_factory=list)


@dataclass
class MergedLine:
    page_idx: int
    col_idx: int
    bbox: list[float]  # [x0, y0, x1, y1]
    text: str
    spans: list[dict[str, Any]] = field(default_factory=list)


def _is_banner_line(text: str, bbox: list[float], page_h: float) -> bool:
    t = text.strip()
    if not t:
        return True
    # Top/bottom running margins
    if bbox[3] < 60.0 or bbox[1] > page_h - 62.0:
        if re.match(r"^\d{1,2}$", t) or BANNER_RE.match(t) or "physicsbowl" in t.lower() or "division" in t.lower() or "aapt" in t.lower():
            return True
    if BANNER_RE.match(t):
        return True
    # Catch multi-line "ATTENTION: ..." fragments
    if "turn page and continue" in t.lower() or "stop here" in t.lower() or "do not continue" in t.lower():
        return True
    return False


def _extract_column_lines(page: fitz.Page, page_idx: int, num_cols: int) -> list[MergedLine]:
    """Extract spans, assign to columns, and merge same-line adjacent spans (within 3 pt y)."""
    pw = float(page.rect.width)
    ph = float(page.rect.height)
    mid_x = pw / 2.0

    raw_spans: list[dict[str, Any]] = []
    d = page.get_text("dict")
    for block in d.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for sp in line.get("spans", []):
                txt = sp.get("text", "")
                if not txt.strip():
                    continue
                bx = list(sp["bbox"])
                col_idx = 0 if (num_cols == 1 or bx[0] < mid_x - 10.0) else 1
                raw_spans.append({"text": txt, "bbox": bx, "col_idx": col_idx})

    # Group by (col_idx) and merge spans within 3.0 pt vertical center
    merged: list[MergedLine] = []
    for col_idx in range(num_cols):
        col_spans = [s for s in raw_spans if s["col_idx"] == col_idx]
        col_spans.sort(key=lambda s: (0.5 * (s["bbox"][1] + s["bbox"][3]), s["bbox"][0]))

        rows: list[list[dict[str, Any]]] = []
        for sp in col_spans:
            cy = 0.5 * (sp["bbox"][1] + sp["bbox"][3])
            if rows:
                prev_cy = sum(0.5 * (x["bbox"][1] + x["bbox"][3]) for x in rows[-1]) / len(rows[-1])
                if abs(cy - prev_cy) <= 3.0:
                    rows[-1].append(sp)
                    continue
            rows.append([sp])

        for row in rows:
            row.sort(key=lambda s: s["bbox"][0])
            parts: list[str] = []
            for idx, sp in enumerate(row):
                t = sp["text"]
                if idx > 0:
                    gap = sp["bbox"][0] - row[idx - 1]["bbox"][2]
                    if gap >= 2.0 and not parts[-1].endswith(" ") and not t.startswith(" "):
                        parts.append(" ")
                parts.append(t)
            full_t = "".join(parts).strip()
            bbox = [
                min(s["bbox"][0] for s in row),
                min(s["bbox"][1] for s in row),
                max(s["bbox"][2] for s in row),
                max(s["bbox"][3] for s in row),
            ]
            if STOP_BANNER_RE.search(full_t):
                merged.append(MergedLine(page_idx=page_idx, col_idx=col_idx, bbox=bbox, text=full_t, spans=row))
                continue
            if _is_banner_line(full_t, bbox, ph):
                continue
            merged.append(MergedLine(page_idx=page_idx, col_idx=col_idx, bbox=bbox, text=full_t, spans=row))

    return merged


def _compute_col_band_bbox(
    page: fitz.Page,
    lines: list[MergedLine],
    col_idx: int,
    num_cols: int,
    y_min: float,
    y_max: float,
    normalize_width: bool = False,
    min_y0: float = 0.0,
) -> tuple[list[float] | None, str]:
    """Compute tight bounding box in a column band [y_min, y_max) covering text, images, and drawings."""
    pw, ph = float(page.rect.width), float(page.rect.height)
    mid_x = pw / 2.0
    col_x_min = 0.0 if col_idx == 0 else mid_x - 8.0
    col_x_max = (mid_x + 8.0) if (num_cols == 2 and col_idx == 0) else pw

    # Hard-stop bottom truncation strictly above any Division transition / stop banner
    effective_y_max = y_max
    for ln in lines:
        if ln.col_idx == col_idx and (y_min - 1.0) <= ln.bbox[1] < effective_y_max:
            if STOP_BANNER_RE.search(ln.text):
                effective_y_max = min(effective_y_max, ln.bbox[1] - 2.0)
            elif ln.text.strip() in ("A", "TTENTION") and ln.bbox[1] > ph * 0.65:
                # Handle split "A" / "TTENTION" banner blocks in 2007
                effective_y_max = min(effective_y_max, ln.bbox[1] - 2.0)

    band_lines = [
        ln for ln in lines
        if ln.col_idx == col_idx and (y_min - 1.0) <= ln.bbox[1] < effective_y_max and not STOP_BANNER_RE.search(ln.text)
    ]

    boxes: list[list[float]] = [ln.bbox for ln in band_lines]

    for img in page.get_image_info():
        ib = list(img["bbox"])
        if ib[2] - ib[0] > pw * 0.95 and ib[3] - ib[1] > ph * 0.95:
            continue
        icx = 0.5 * (ib[0] + ib[2])
        icy = 0.5 * (ib[1] + ib[3])
        if col_x_min <= icx <= col_x_max and (y_min - 4.0) <= icy < effective_y_max:
            boxes.append(ib)

    for drw in page.get_drawings():
        db = drw.get("rect")
        if db is None:
            continue
        bx = [float(db.x0), float(db.y0), float(db.x1), float(db.y1)]
        w, h = bx[2] - bx[0], bx[3] - bx[1]
        if w > pw * 0.90 and h > ph * 0.90:
            continue
        if w < 1.0 and h < 1.0:
            continue
        # Ignore thin page header/footer divider rules
        if bx[3] < 60.0 or bx[1] > ph - 62.0:
            continue
        dcx = 0.5 * (bx[0] + bx[2])
        dcy = 0.5 * (bx[1] + bx[3])
        if col_x_min <= dcx <= col_x_max and (y_min - 4.0) <= dcy < effective_y_max:
            boxes.append(bx)

    if not boxes:
        return None, ""

    x0 = max(12.0 if col_idx == 0 else mid_x - 4.0, min(b[0] for b in boxes) - 4.0)
    y0_pad = 2.0 if min_y0 > 0.0 else 4.0
    y0 = max(30.0, min_y0, min(b[1] for b in boxes) - y0_pad)
    raw_x1 = max(b[2] for b in boxes) + 6.0
    if normalize_width and num_cols == 1:
        raw_x1 = max(raw_x1, pw - 54.0)
    x1 = min((mid_x - 2.0) if (num_cols == 2 and col_idx == 0) else (pw - 12.0), raw_x1)
    y1 = min(effective_y_max - 0.5, ph - 30.0, max(b[3] for b in boxes) + 4.0)

    if x1 <= x0 + 5.0 or y1 <= y0 + 5.0:
        return None, ""

    txt = "\n".join(ln.text for ln in band_lines)
    return [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)], txt


def _find_prefix_hide_rect(page: fitz.Page, ln: MergedLine, q_num: int) -> list[float] | None:
    """Find exact bounding box covering 'N.' while clamping strictly <= stem_x0 - 2.0."""
    target = f"{q_num}."
    clip = fitz.Rect(ln.bbox[0] - 2.0, ln.bbox[1] - 2.0, ln.bbox[2] + 2.0, ln.bbox[3] + 2.0)
    rd = page.get_text("rawdict", clip=clip)
    chars: list[tuple[str, list[float]]] = []
    for b in rd.get("blocks", []):
        if b.get("type") != 0:
            continue
        for line in b.get("lines", []):
            for sp in line.get("spans", []):
                for ch in sp.get("chars", []):
                    c = ch.get("c", "")
                    if c and not c.isspace():
                        chars.append((c, list(ch["bbox"])))
    chars.sort(key=lambda item: item[1][0])
    joined = "".join(c for c, _ in chars)
    if joined.startswith(target) and len(chars) > len(target):
        prefix_boxes = [bx for _, bx in chars[: len(target)]]
        stem_x0 = chars[len(target)][1][0]
        hx0 = min(b[0] for b in prefix_boxes) - 1.0
        hy0 = min(b[1] for b in prefix_boxes) - 1.0
        hx1 = min(max(b[2] for b in prefix_boxes) + 1.0, stem_x0 - 2.0)
        hy1 = max(b[3] for b in prefix_boxes) + 1.0
        if hx1 > hx0:
            return [round(hx0, 2), round(hy0, 2), round(hx1, 2), round(hy1, 2)]
    return None


def _detect_shared_stem_groups(
    stream: list[tuple[int, int, list[MergedLine]]],
    anchors: list[tuple[int, int, MergedLine]],
) -> tuple[dict[int, MergedLine], dict[int, list[str]], int]:
    """
    Detect shared-stem headers (e.g. 'Questions 13-14') before question anchors.
    Returns:
      - stem_start_line: {first_q_num: MergedLine where shared stem begins}
      - depends_map: {child_q_num: [parent_qid_placeholder]} (filled by caller with year)
    """
    # Map (page_idx, col_idx) -> list[MergedLine]
    lines_by_slot: dict[tuple[int, int], list[MergedLine]] = {
        (p, c): lns for p, c, lns in stream
    }
    stem_start_line: dict[int, MergedLine] = {}
    depends_ranges: list[tuple[int, int]] = []

    # Build quick lookup of anchor line index in its slot
    for q_idx, (q_num, slot_idx, anc_ln) in enumerate(anchors):
        p_idx, c_idx, slot_lines = stream[slot_idx]
        anc_pos = slot_lines.index(anc_ln)
        # Look backward in same slot (up to previous anchor in same slot, or previous slot if anc_pos is near top)
        prev_anc_pos = -1
        for pq_num, pslot_idx, panc_ln in anchors[:q_idx]:
            if pslot_idx == slot_idx:
                prev_anc_pos = slot_lines.index(panc_ln)

        candidates = slot_lines[prev_anc_pos + 1 : anc_pos]
        for ln in candidates:
            m = SHARED_STEM_RE.search(ln.text)
            if not m:
                continue
            g1 = int(m.group(1) or m.group(3))
            g2 = int(m.group(2) or m.group(4))
            # Ignore Division I/II header ranges
            if (g1, g2) in ((1, 40), (11, 50), (41, 50)):
                continue
            if g1 == q_num and g1 < g2 <= 50 and (g2 - g1) <= 4:
                stem_start_line[q_num] = ln
                depends_ranges.append((g1, g2))
                break

    return stem_start_line, depends_ranges


def _segment_qp(qp_path: Path, year: int) -> tuple[list[list[Segment]], dict[int, list[str]]]:
    """Segment a PhysicsBowl QP into 50 question segment lists + depends_on map."""
    doc = fitz.open(qp_path)
    rel_file = f"qp/{qp_path.name}"
    try:
        # Find first question page (where '1. ' appears)
        first_q_page = 0
        for p_idx in range(len(doc)):
            lines = _extract_column_lines(doc[p_idx], p_idx, 1)
            if any(re.match(r"^\s*1\.\s+", ln.text) for ln in lines):
                first_q_page = p_idx
                break

        # Build reading-order stream of (page_idx, col_idx, lines)
        stream: list[tuple[int, int, list[MergedLine]]] = []
        for p_idx in range(first_q_page, len(doc)):
            col_lines = _extract_column_lines(doc[p_idx], p_idx, 1)
            if col_lines:
                stream.append((p_idx, 0, col_lines))

        # Locate anchors 1..50 strictly in sequence
        anchors: list[tuple[int, int, MergedLine]] = []
        expected_q = 1
        for slot_idx, (p_idx, col_idx, col_lines) in enumerate(stream):
            if expected_q > 50:
                break
            col_min_x = min(ln.bbox[0] for ln in col_lines)
            for ln in col_lines:
                m = Q_ANCHOR_RE.match(ln.text)
                if not m:
                    continue
                n = int(m.group(1))
                # Question numbers sit near left margin of the column
                if n == expected_q and ln.bbox[0] <= col_min_x + 30.0:
                    anchors.append((n, slot_idx, ln))
                    expected_q += 1
                    if expected_q > 50:
                        break

        if len(anchors) != 50:
            found = [a[0] for a in anchors]
            missing = [n for n in range(1, 51) if n not in found]
            raise RuntimeError(f"QP {year}: expected 50 anchors, found {len(anchors)} (missing={missing})")

        stem_start_line, depends_ranges = _detect_shared_stem_groups(stream, anchors)
        depends_map: dict[int, list[str]] = {}
        for g1, g2 in depends_ranges:
            parent_qid = f"pb_{year}_q{g1:02d}"
            for child_q in range(g1 + 1, g2 + 1):
                depends_map[child_q] = [parent_qid]

        # Build segments for each question 1..50
        all_q_segs: list[list[Segment]] = []
        for idx, (q_num, slot_idx, anc_ln) in enumerate(anchors):
            start_ln = stem_start_line.get(q_num, anc_ln)
            start_y = start_ln.bbox[1] - 2.0

            if idx + 1 < len(anchors):
                next_q_num, next_slot_idx, next_anc_ln = anchors[idx + 1]
                next_start_ln = stem_start_line.get(next_q_num, next_anc_ln)
                end_slot_idx = next_slot_idx
                end_y = next_start_ln.bbox[1] - 2.0
            else:
                # Q50 ends at end of its column (ignore trailing constants pages)
                end_slot_idx = slot_idx
                end_y = float(doc[stream[slot_idx][0]].rect.height) - 62.0

            q_segs: list[Segment] = []
            for s_i in range(slot_idx, end_slot_idx + 1):
                p_idx, col_idx, col_lines = stream[s_i]
                page = doc[p_idx]
                ph = float(page.rect.height)
                y0 = start_y if s_i == slot_idx else 58.0
                y1 = end_y if s_i == end_slot_idx else (ph - 62.0)
                if y1 <= y0 + 1.0:
                    continue
                bbox, txt = _compute_col_band_bbox(page, col_lines, col_idx, 1, y0, y1, normalize_width=True)
                if bbox is None:
                    continue
                hide_rects: list[list[float]] = []
                if s_i == slot_idx:
                    hr = _find_prefix_hide_rect(page, anc_ln, q_num)
                    if hr is not None:
                        hide_rects.append(hr)
                q_segs.append(Segment(rel_file=rel_file, page_idx=p_idx, rect=bbox, text=txt, hide_rects=hide_rects))

            if not q_segs:
                raise RuntimeError(f"QP {year} Q{q_num}: produced 0 segments")
            all_q_segs.append(q_segs)

        return all_q_segs, depends_map
    finally:
        doc.close()


def _parse_solutions_and_er_crops(sol_path: Path, year: int) -> tuple[dict[int, str], list[list[Segment]]]:
    """Parse official A-E answers and segment worked solutions into 50 er_crop segment lists."""
    doc = fitz.open(sol_path)
    rel_file = f"sol/{sol_path.name}"
    try:
        # 1. Extract official answers 1..50
        answers: dict[int, str] = {}
        full_text = "\n".join(p.get_text("text") for p in doc)
        for m in re.finditer(r"(?m)^\s*(\d{1,2})\.\s*([A-Ea-e])\b", full_text):
            n = int(m.group(1))
            ans = m.group(2).upper()
            if 1 <= n <= 50:
                answers[n] = ans

        if len(answers) != 50:
            missing = [n for n in range(1, 51) if n not in answers]
            raise RuntimeError(f"Sol {year}: expected 50 answers, found {len(answers)} (missing={missing})")

        # 2. Segment worked solutions (all 19 years have 1-column worked solutions)
        num_cols = 1
        start_page = 1 if year == 2007 else 0  # 2007 p1 is dedicated Answer Key table

        stream: list[tuple[int, int, list[MergedLine]]] = []
        for p_idx in range(start_page, len(doc)):
            all_lines = _extract_column_lines(doc[p_idx], p_idx, num_cols)
            for col_idx in range(num_cols):
                col_lines = [ln for ln in all_lines if ln.col_idx == col_idx]
                if col_lines:
                    stream.append((p_idx, col_idx, col_lines))

        anchors: list[tuple[int, int, MergedLine]] = []
        expected_q = 1
        for slot_idx, (p_idx, col_idx, col_lines) in enumerate(stream):
            if expected_q > 50:
                break
            col_min_x = min(ln.bbox[0] for ln in col_lines)
            for ln in col_lines:
                m = SOL_ANCHOR_RE.match(ln.text)
                if not m:
                    continue
                n = int(m.group(1))
                if n == expected_q and ln.bbox[0] <= col_min_x + 35.0:
                    anchors.append((n, slot_idx, ln))
                    expected_q += 1
                    if expected_q > 50:
                        break

        if len(anchors) != 50:
            found = [a[0] for a in anchors]
            missing = [n for n in range(1, 51) if n not in found]
            raise RuntimeError(f"Sol {year}: expected 50 er_crop anchors, found {len(anchors)} (missing={missing})")

        all_er_segs: list[list[Segment]] = []
        for idx, (q_num, slot_idx, anc_ln) in enumerate(anchors):
            anc_page = doc[stream[slot_idx][0]]
            anc_y0 = anc_ln.bbox[1]
            pw_s, ph_s = float(anc_page.rect.width), float(anc_page.rect.height)
            prev_bottom_y1 = 0.0
            for b in anc_page.get_text("dict").get("blocks", []):
                if b.get("type") != 0:
                    continue
                for line in b.get("lines", []):
                    for sp in line.get("spans", []):
                        if not sp.get("text", "").strip():
                            continue
                        sb = sp["bbox"]
                        if 0.5 * (sb[1] + sb[3]) < anc_y0 - 0.5 and sb[3] <= anc_y0 + 1.0:
                            prev_bottom_y1 = max(prev_bottom_y1, float(sb[3]))
            for drw in anc_page.get_drawings():
                db = drw.get("rect")
                if db is None:
                    continue
                dw, dh = float(db.x1 - db.x0), float(db.y1 - db.y0)
                if (dw > pw_s * 0.90 and dh > ph_s * 0.90) or (dw < 1.0 and dh < 1.0):
                    continue
                if 0.5 * (db.y0 + db.y1) < anc_y0 - 0.5 and db.y1 <= anc_y0 + 1.0:
                    prev_bottom_y1 = max(prev_bottom_y1, float(db.y1))

            min_start_y0 = min(anc_y0, prev_bottom_y1 + 1.0) if prev_bottom_y1 > 0.0 else 0.0
            start_y = max(min_start_y0, anc_y0 - 2.0)
            if idx + 1 < len(anchors):
                _, next_slot_idx, next_anc_ln = anchors[idx + 1]
                end_slot_idx = next_slot_idx
                end_y = next_anc_ln.bbox[1] - 2.0
            else:
                end_slot_idx = len(stream) - 1
                end_y = float(doc[stream[end_slot_idx][0]].rect.height) - 62.0

            er_segs: list[Segment] = []
            for s_i in range(slot_idx, end_slot_idx + 1):
                p_idx, col_idx, col_lines = stream[s_i]
                page = doc[p_idx]
                ph = float(page.rect.height)
                y0 = start_y if s_i == slot_idx else 58.0
                y1 = end_y if s_i == end_slot_idx else (ph - 62.0)
                if y1 <= y0 + 1.0:
                    continue
                bbox, txt = _compute_col_band_bbox(
                    page, col_lines, col_idx, num_cols, y0, y1,
                    min_y0=(min_start_y0 if s_i == slot_idx else 0.0),
                )
                if bbox is None:
                    continue
                er_segs.append(Segment(rel_file=rel_file, page_idx=p_idx, rect=bbox, text=txt))

            if not er_segs:
                raise RuntimeError(f"Sol {year} Q{q_num}: produced 0 er_crop segments")
            all_er_segs.append(er_segs)

        return answers, all_er_segs
    finally:
        doc.close()


def _render_stitched_png(segments: list[Segment], out_png: Path) -> None:
    """Render segments at 250 DPI, white-out hide_rects, and stitch vertically with Pillow."""
    pil_imgs: list[Image.Image] = []
    open_docs: dict[str, fitz.Document] = {}
    try:
        for seg in segments:
            if seg.rel_file not in open_docs:
                open_docs[seg.rel_file] = fitz.open(RAW_DIR / seg.rel_file)
            doc = open_docs[seg.rel_file]
            page = doc[seg.page_idx]
            clip = fitz.Rect(seg.rect)
            pix = page.get_pixmap(matrix=fitz.Matrix(ZOOM, ZOOM), clip=clip, alpha=False)
            pix.set_origin(0, 0)
            img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            if seg.hide_rects:
                draw = ImageDraw.Draw(img)
                for hr in seg.hide_rects:
                    hx0 = max(0, int((hr[0] - clip.x0) * ZOOM))
                    hy0 = max(0, int((hr[1] - clip.y0) * ZOOM))
                    hx1 = min(pix.width, int((hr[2] - clip.x0) * ZOOM) + 1)
                    hy1 = min(pix.height, int((hr[3] - clip.y0) * ZOOM) + 1)
                    if hx1 > hx0 and hy1 > hy0:
                        draw.rectangle([hx0, hy0, hx1, hy1], fill=(255, 255, 255))
            pil_imgs.append(img)
    finally:
        for doc in open_docs.values():
            doc.close()

    if len(pil_imgs) == 1:
        pil_imgs[0].save(out_png)
        return

    gap = 12
    max_w = max(im.width for im in pil_imgs)
    total_h = sum(im.height for im in pil_imgs) + gap * (len(pil_imgs) - 1)
    canvas = Image.new("RGB", (max_w, total_h), (255, 255, 255))
    y_off = 0
    for im in pil_imgs:
        canvas.paste(im, (0, y_off))
        y_off += im.height + gap
    canvas.save(out_png)


def _series_for_q(q_num: int) -> tuple[str, list[str] | None]:
    if q_num <= 10:
        return "division_1", None
    if q_num <= 40:
        return "division_1", ["division_2"]
    return "division_2", None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Crop PhysicsBowl QPs and Solutions.")
    parser.add_argument(
        "--q-crops-only",
        action="store_true",
        help="Re-crop QP PNGs and update crop rects only, preserving all existing tags and er_crop.",
    )
    parser.add_argument(
        "--er-crops-only",
        action="store_true",
        help="Re-crop Solutions er_crops PNGs and update er_crop rects only, preserving all existing tags and crop.",
    )
    args = parser.parse_args(argv)

    BANK_DIR.mkdir(parents=True, exist_ok=True)
    Q_ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    ER_ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    total_qs = 0
    missing_ans = 0
    multi_q = 0
    multi_er = 0
    depends_count = 0

    for year in YEARS:
        qp_path = QP_DIR / f"pb_{year}_qp.pdf"
        sol_path = SOL_DIR / f"pb_{year}_sol.pdf"

        if not args.er_crops_only:
            q_segs_list, depends_map = _segment_qp(qp_path, year)
        else:
            q_segs_list, depends_map = [], {}
        if not args.q_crops_only:
            answers, er_segs_list = _parse_solutions_and_er_crops(sol_path, year)
        else:
            answers, er_segs_list = {}, []

        for idx in range(50):
            q_num = idx + 1
            qid = f"pb_{year}_q{q_num:02d}"

            md_path = BANK_DIR / f"{qid}.md"
            existing_meta: dict[str, Any] = {}
            if md_path.is_file():
                raw_md = md_path.read_text(encoding="utf-8")
                m_fm = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", raw_md, re.DOTALL)
                if m_fm:
                    existing_meta = yaml.safe_load(m_fm.group(1)) or {}

            if args.er_crops_only and existing_meta:
                er_segs = er_segs_list[idx]
                if len(er_segs) > 1:
                    multi_er += 1
                _render_stitched_png(er_segs, ER_ASSETS_DIR / f"{qid}.png")
                meta = dict(existing_meta)
                meta["er_crop"] = [
                    {"file": s.rel_file, "page": s.page_idx, "rect": s.rect}
                    for s in er_segs
                ]
                if meta.get("answer") not in ("A", "B", "C", "D", "E"):
                    missing_ans += 1
                if meta.get("depends_on"):
                    depends_count += 1
            elif args.q_crops_only and existing_meta:
                q_segs = q_segs_list[idx]
                if len(q_segs) > 1:
                    multi_q += 1
                _render_stitched_png(q_segs, Q_ASSETS_DIR / f"{qid}.png")
                meta = dict(existing_meta)
                meta["crop"] = [
                    {
                        "file": s.rel_file,
                        "page": s.page_idx,
                        "rect": s.rect,
                        **({"hide_rects": s.hide_rects} if s.hide_rects else {}),
                    }
                    for s in q_segs
                ]
                if meta.get("answer") not in ("A", "B", "C", "D", "E"):
                    missing_ans += 1
                if meta.get("depends_on"):
                    depends_count += 1
            else:
                q_segs = q_segs_list[idx]
                if len(q_segs) > 1:
                    multi_q += 1
                _render_stitched_png(q_segs, Q_ASSETS_DIR / f"{qid}.png")
                er_segs = er_segs_list[idx]
                ans = answers.get(q_num, "")
                if ans not in ("A", "B", "C", "D", "E"):
                    missing_ans += 1
                if len(er_segs) > 1:
                    multi_er += 1
                _render_stitched_png(er_segs, ER_ASSETS_DIR / f"{qid}.png")

                series, also_in = _series_for_q(q_num)
                deps = depends_map.get(q_num)
                if deps:
                    depends_count += 1

                meta = {
                    "id": qid,
                    "domain": "physics_bowl",
                    "series": series,
                    "year": year,
                    "choices_count": 5,
                    "answer": ans,
                }
                if also_in:
                    meta["also_in"] = also_in
                if deps:
                    meta["depends_on"] = deps
                for preserve_k in ("syllabus", "anchors", "format", "offset", "vec", "vec_ver", "locked"):
                    if preserve_k in existing_meta:
                        meta[preserve_k] = existing_meta[preserve_k]
                if "syllabus" not in meta:
                    meta["syllabus"] = []

                meta["crop"] = [
                    {
                        "file": s.rel_file,
                        "page": s.page_idx,
                        "rect": s.rect,
                        **({"hide_rects": s.hide_rects} if s.hide_rects else {}),
                    }
                    for s in q_segs
                ]
                meta["er_crop"] = [
                    {"file": s.rel_file, "page": s.page_idx, "rect": s.rect}
                    for s in er_segs
                ]

            yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True)
            md_content = f"---\n{yaml_str}---\n\n![{qid}.png](../assets/q_crops/{qid}.png)\n"
            md_path.write_text(md_content, encoding="utf-8")
            total_qs += 1

        print(f"OK {year}: QP=50, depends={len(depends_map)}")

    print("\n=== SUMMARY ===")
    print(f"Total questions written : {total_qs}")
    print(f"Missing/unknown answers : {missing_ans}")
    print(f"Multi-seg QP crops      : {multi_q}")
    print(f"Multi-seg ER crops      : {multi_er}")
    print(f"Questions w/ depends_on : {depends_count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
