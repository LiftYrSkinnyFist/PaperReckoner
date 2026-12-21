"""Segment, crop, render 250 DPI PNGs, and extract answers for domains/bpho_mcq."""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import fitz  # PyMuPDF
import yaml

ROOT = Path(__file__).resolve().parent.parent
DOMAIN_DIR = ROOT / "domains" / "bpho_mcq"
RAW_DIR = DOMAIN_DIR / "raw"
BANK_DIR = DOMAIN_DIR / "bank"
ASSETS_DIR = DOMAIN_DIR / "assets" / "q_crops"

DPI = 250
ZOOM = DPI / 72.0

HEADER_FOOTER_PATTERNS = [
    re.compile(r"^Copyright\s+1996\b", re.IGNORECASE),
    re.compile(r"^https?://bpho\.org\.uk", re.IGNORECASE),
    re.compile(r"^BRITISH PHYSICS OLYMPIAD Registered Charity", re.IGNORECASE),
    re.compile(r"^Part\s+\d+\s+of\s+\d+$", re.IGNORECASE),
    re.compile(r"^Paper\s+[12]$", re.IGNORECASE),
]

SECTION_COVER_RE = re.compile(
    r"^\s*(?:IPC\s+Online|SPC\s+Online|Senior\s+Physics\s+Challenge|Section\s+2|"
    r"Paper\s+2|Duration:|Total\s+marks:|There\s+are\s+20\s+questions|Mark\s+Scheme)\b",
    re.IGNORECASE,
)

EXAM_END_RE = re.compile(
    r"^\s*(?:END|End\s+of\s+paper|End\s+of\s+questions|END\s+OF\s+TEST|End\s+of\s+Round\s+0)\s*$",
    re.IGNORECASE,
)


@dataclass
class QSegment:
    rel_file: str
    page_idx: int
    rect: list[float]  # [x0, y0, x1, y1]
    text: str


@dataclass
class QuestionItem:
    qid: str
    series: str
    year: int
    q_num: int
    segments: list[QSegment] = field(default_factory=list)
    answer: str = ""
    choices_count: int = 5
    depends_on: list[str] = field(default_factory=list)


def _is_bold_span(span: dict[str, Any]) -> bool:
    return bool((span.get("flags", 0) & 16) or ("bold" in span.get("font", "").lower()))


def _is_header_footer_line(text: str, bbox: tuple[float, float, float, float], page_h: float, is_r0: bool) -> bool:
    t = text.strip()
    if not t:
        return True
    for pat in HEADER_FOOTER_PATTERNS:
        if pat.match(t):
            return True
    if is_r0 and bbox[1] > page_h - 32.0 and re.match(r"^\d{1,2}_?$", t):
        return True
    if not is_r0 and (bbox[3] < 55.0 or bbox[1] > page_h - 65.0):
        if "bpho" in t.lower() or "copyright" in t.lower() or "charity" in t.lower():
            return True
    return False


def _get_page_lines(page: fitz.Page) -> list[dict[str, Any]]:
    d = page.get_text("dict")
    lines = []
    for block in d.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            text = "".join(s.get("text", "") for s in spans)
            if not text.strip():
                continue
            first_ne = next((s for s in spans if s.get("text", "").strip()), None)
            prefix_bold = _is_bold_span(first_ne) if first_ne else False
            any_bold = any(_is_bold_span(s) and s.get("text", "").strip() for s in spans)
            lines.append({
                "text": text,
                "bbox": line.get("bbox"),
                "prefix_bold": prefix_bold,
                "any_bold": any_bold,
                "spans": spans,
            })
    lines.sort(key=lambda x: (round(x["bbox"][1], 1), round(x["bbox"][0], 1)))
    return lines


def _compute_segment_bbox(
    page: fitz.Page,
    lines: list[dict[str, Any]],
    y_min: float,
    y_max: float,
    is_r0: bool,
) -> tuple[list[float] | None, str]:
    """Compute tight bounding box [x0, y0, x1, y1] covering text, images, and drawings in [y_min, y_max)."""
    pw, ph = float(page.rect.width), float(page.rect.height)
    content_lines = []
    for ln in lines:
        bx = ln["bbox"]
        cy = 0.5 * (bx[1] + bx[3])
        if cy < y_min or cy >= y_max:
            continue
        if _is_header_footer_line(ln["text"], bx, ph, is_r0):
            continue
        content_lines.append(ln)

    # Check images in band
    img_boxes = []
    for img in page.get_image_info():
        ib = img["bbox"]
        icy = 0.5 * (ib[1] + ib[3])
        # Exclude full-page background images if any, or headers/footers
        if ib[2] - ib[0] > pw * 0.98 and ib[3] - ib[1] > ph * 0.98:
            continue
        if y_min - 4.0 <= icy < y_max:
            img_boxes.append(ib)

    # Check vector drawings in band
    draw_boxes = []
    for drw in page.get_drawings():
        db = drw.get("rect")
        if db is None:
            continue
        # Ignore full-page borders or tiny hairlines outside band
        if db.width > pw * 0.95 and db.height > ph * 0.95:
            continue
        dcy = 0.5 * (db.y0 + db.y1)
        if y_min - 4.0 <= dcy < y_max and (db.y1 < ph - 55.0 or is_r0):
            if db.y0 > 50.0 or is_r0:
                draw_boxes.append((db.x0, db.y0, db.x1, db.y1))

    all_boxes = [ln["bbox"] for ln in content_lines] + img_boxes + draw_boxes
    if not all_boxes or (not content_lines and not img_boxes):
        return None, ""

    pad = 4.0
    x0 = max(12.0, min(b[0] for b in all_boxes) - pad)
    y0 = max(y_min, min(b[1] for b in all_boxes) - pad)
    x1 = min(pw - 8.0, max(b[2] for b in all_boxes) + pad)
    y1 = min(ph - 4.0, max(b[3] for b in all_boxes) + pad)

    # Ensure sensible width for alignment
    if is_r0:
        x0 = min(x0, 36.0)
        x1 = max(x1, pw - 36.0)
    else:
        x0 = min(x0, 64.0)
        x1 = max(x1, pw - 48.0)

    if x1 <= x0 + 10 or y1 <= y0 + 10:
        return None, ""

    text = "\n".join(ln["text"].strip() for ln in content_lines)
    return [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)], text


def _segment_pdf_questions(
    rel_files: list[str],
    anchor_mode: str,
) -> list[list[QSegment]]:
    """
    Segment a list of PDF files (ordered sequentially) into logical questions.
    anchor_mode:
      - 'question_n': matches '^Question\\s+(\\d+)\\b' (IPC/SPC)
      - 'r0_bold_num': matches '^(\\d{1,2})\\.\\s*' with prefix_bold and x0 < 100 (Round 0)
    Returns list of question segment-lists in sequential order.
    """
    q_pat = re.compile(r"^\s*Question\s+(\d+)\b", re.IGNORECASE)
    r0_pat = re.compile(r"^\s*(\d{1,2})\.\s*")

    questions: list[list[QSegment]] = []
    current_segs: list[QSegment] = []

    for rel_file in rel_files:
        # Never allow a question to span across a file boundary (e.g. sec_1 -> sec_2)
        if current_segs:
            questions.append(current_segs)
            current_segs = []
        doc = fitz.open(RAW_DIR / rel_file)
        try:
            for p_idx, page in enumerate(doc):
                ph = float(page.rect.height)
                lines = _get_page_lines(page)
                is_r0 = anchor_mode == "r0_bold_num"

                # Skip cover / formula / blank / standalone Section 2 cover pages
                full_txt = page.get_text("text") or ""
                if len(full_txt.strip()) < 30:
                    continue
                if is_r0 and p_idx in (0, 1) and ("BPhO Round 0" in full_txt or "Physical Constants" in full_txt):
                    continue
                if not is_r0 and ("Time allowed:" in full_txt or "Formulas That May Be Used" in full_txt):
                    continue

                anchors: list[tuple[int, float, float]] = []  # (q_num, y_anchor_top, y_content_start)
                for ln in lines:
                    bx = ln["bbox"]
                    txt = ln["text"]
                    if anchor_mode == "question_n":
                        m = q_pat.match(txt)
                        if m:
                            anchors.append((int(m.group(1)), bx[1], bx[3] + 1.0))
                    else:
                        m = r0_pat.match(txt)
                        if m and ln["prefix_bold"] and bx[0] < 100.0:
                            anchors.append((int(m.group(1)), bx[1], bx[1]))

                y_footer = ph - 62.0 if not is_r0 else ph - 32.0

                def _clamp_y_end(y_start_band: float, y_end_band: float) -> float:
                    clamped = y_end_band
                    for ln in lines:
                        ly = ln["bbox"][1]
                        if ly < y_start_band or ly >= clamped:
                            continue
                        t = ln["text"].strip()
                        if (not is_r0 and SECTION_COVER_RE.match(t)) or (is_r0 and EXAM_END_RE.match(t)):
                            clamped = min(clamped, ly - 2.0)
                    return clamped

                if not anchors:
                    # Skip standalone Section 2 / Paper 2 cover pages
                    if not is_r0 and any(SECTION_COVER_RE.match(ln["text"].strip()) for ln in lines):
                        continue
                    # Continuation page for the current question
                    if current_segs:
                        y_start = 52.0 if not is_r0 else 28.0
                        y_end = _clamp_y_end(y_start, y_footer)
                        if y_end > y_start + 8.0:
                            rect, seg_txt = _compute_segment_bbox(page, lines, y_start, y_end, is_r0)
                            if rect and seg_txt.strip():
                                current_segs.append(QSegment(rel_file, p_idx, rect, seg_txt))
                    continue

                # If there's content BEFORE the first anchor on this page, it belongs to previous question
                first_y_top = anchors[0][1]
                if current_segs and first_y_top > 85.0:
                    y_start = 52.0 if not is_r0 else 28.0
                    y_end = _clamp_y_end(y_start, first_y_top - 2.0)
                    if y_end > y_start + 8.0:
                        rect, seg_txt = _compute_segment_bbox(page, lines, y_start, y_end, is_r0)
                        if rect and seg_txt.strip():
                            current_segs.append(QSegment(rel_file, p_idx, rect, seg_txt))

                # Each anchor starts a new question (or multi-part question if it has >1 option sets)
                for idx, (q_num, _y_top, y_cstart) in enumerate(anchors):
                    if current_segs:
                        questions.append(current_segs)
                        current_segs = []
                    y_end = anchors[idx + 1][1] - 2.0 if idx + 1 < len(anchors) else y_footer
                    y_end = _clamp_y_end(y_cstart, y_end)
                    # Check for multiple option-sets ("a) ...") inside this anchor's band
                    a_opt_ys = [
                        ln["bbox"][1]
                        for ln in lines
                        if y_cstart <= 0.5 * (ln["bbox"][1] + ln["bbox"][3]) < y_end
                        and re.match(r"^\s*a\)\s*", ln["text"])
                    ]
                    if not is_r0 and len(a_opt_ys) > 1:
                        # Find "Part k of m" markers in this band
                        part_ys = [
                            ln["bbox"][1]
                            for ln in lines
                            if y_cstart <= 0.5 * (ln["bbox"][1] + ln["bbox"][3]) < y_end
                            and re.match(r"^\s*Part\s+\d+\s+of\s+\d+\b", ln["text"], re.IGNORECASE)
                        ]
                        # Case A: Part 1 = shared stem, Part 2 = Q_a, Part 3 = Q_b (len(part_ys) >= 3)
                        if len(part_ys) >= 3:
                            stem_y0, stem_y1 = y_cstart, part_ys[1] - 2.0
                            q1_y0, q1_y1 = y_cstart, part_ys[2] - 2.0
                            q2_y0, q2_y1 = part_ys[2], y_end
                            r1, t1 = _compute_segment_bbox(page, lines, q1_y0, q1_y1, is_r0)
                            rs, ts = _compute_segment_bbox(page, lines, stem_y0, stem_y1, is_r0)
                            r2, t2 = _compute_segment_bbox(page, lines, q2_y0, q2_y1, is_r0)
                            if r1:
                                questions.append([QSegment(rel_file, p_idx, r1, t1)])
                            if r2:
                                segs2 = []
                                if rs:
                                    segs2.append(QSegment(rel_file, p_idx, rs, ts))
                                segs2.append(QSegment(rel_file, p_idx, r2, t2))
                                current_segs = segs2
                        # Case B: Part 1 = Q_a (stem + options), Part 2 = Q_b (len(part_ys) == 2)
                        elif len(part_ys) == 2:
                            q1_y0, q1_y1 = y_cstart, part_ys[1] - 2.0
                            q2_y0, q2_y1 = part_ys[1], y_end
                            r1, t1 = _compute_segment_bbox(page, lines, q1_y0, q1_y1, is_r0)
                            r2, t2 = _compute_segment_bbox(page, lines, q2_y0, q2_y1, is_r0)
                            if r1:
                                questions.append([QSegment(rel_file, p_idx, r1, t1)])
                            if r2:
                                current_segs = [QSegment(rel_file, p_idx, r2, t2)]
                        else:
                            rect, seg_txt = _compute_segment_bbox(page, lines, y_cstart, y_end, is_r0)
                            if rect:
                                current_segs.append(QSegment(rel_file, p_idx, rect, seg_txt))
                    else:
                        rect, seg_txt = _compute_segment_bbox(page, lines, y_cstart, y_end, is_r0)
                        if rect:
                            current_segs.append(QSegment(rel_file, p_idx, rect, seg_txt))
        finally:
            doc.close()

    if current_segs:
        questions.append(current_segs)

    return questions


def _extract_answers_ipc_2022(rel_file: str) -> list[str]:
    doc = fitz.open(RAW_DIR / rel_file)
    try:
        txt = doc[16].get_text("text")  # p17 (0-indexed 16)
        pairs = re.findall(r"(\d{1,2})\.\s*([A-E](?:/[A-E])*)", txt)
        ans_map = {int(n): a for n, a in pairs}
        return [ans_map[i] for i in range(1, 41)]
    finally:
        doc.close()


def _extract_answers_spc_2022(rel_files: list[str]) -> list[str]:
    """Segment spc_online_2022_ms by Question N and match yellow highlight rects to option spans."""
    q_pat = re.compile(r"^\s*Question\s+(\d+)\b", re.IGNORECASE)
    opt_span_pat = re.compile(r"^\s*([A-E])(?:\.|\b)")
    q_blocks: list[list[tuple[str, int, fitz.Rect, str]]] = []
    cur_opts: list[tuple[str, int, fitz.Rect, str]] = []
    yellow_by_page: dict[tuple[str, int], list[fitz.Rect]] = {}
    seen_q = False

    for rel_file in rel_files:
        doc = fitz.open(RAW_DIR / rel_file)
        try:
            for p_idx, page in enumerate(doc):
                y_rects: list[fitz.Rect] = []
                for drw in page.get_drawings():
                    f = drw.get("fill")
                    if f and len(f) >= 3 and f[0] > 0.7 and f[1] > 0.7 and f[2] < 0.4:
                        r = drw.get("rect")
                        if r:
                            y_rects.append(r)
                for annot in page.annots() or []:
                    col = annot.colors.get("fill") or annot.colors.get("stroke")
                    if col and len(col) >= 3 and col[0] > 0.7 and col[1] > 0.7 and col[2] < 0.4:
                        y_rects.append(annot.rect)
                yellow_by_page[(rel_file, p_idx)] = y_rects

                for ln in _get_page_lines(page):
                    if q_pat.match(ln["text"]):
                        if seen_q:
                            q_blocks.append(cur_opts)
                        cur_opts = []
                        seen_q = True
                    elif seen_q:
                        for sp in ln["spans"]:
                            st = sp.get("text", "").strip()
                            m = opt_span_pat.match(st)
                            if m and (st == m.group(1) or st.startswith(f"{m.group(1)}.")):
                                # Use span y-bounds (avoids superscript line inflation) + line x-bounds (catches value highlights)
                                opt_rect = fitz.Rect(ln["bbox"][0], sp["bbox"][1], ln["bbox"][2], sp["bbox"][3])
                                cur_opts.append((m.group(1), p_idx, opt_rect, rel_file))
        finally:
            doc.close()
    if seen_q:
        q_blocks.append(cur_opts)

    answers: list[str] = []
    for opts in q_blocks:
        best_letter = "?"
        best_score = 0.0
        for letter, p_idx, sb, rel_file in opts:
            for yr in yellow_by_page.get((rel_file, p_idx), []):
                iv_y = max(0.0, min(yr.y1 + 2.0, sb.y1 + 2.0) - max(yr.y0 - 2.0, sb.y0 - 2.0))
                iv_x = max(0.0, min(yr.x1 + 4.0, sb.x1 + 4.0) - max(yr.x0 - 4.0, sb.x0 - 4.0))
                if iv_y > 2.0 and iv_x > 2.0:
                    ov = iv_y * iv_x
                    if ov > best_score:
                        best_score = ov
                        best_letter = letter
        answers.append(best_letter)
    return answers


def _extract_answers_bold_ms(rel_files: list[str]) -> list[tuple[str, str]]:
    """Segment MS by Question N (and sub-parts if >1 Choose ONE) and extract (answer, stem_text)."""
    q_pat = re.compile(r"^\s*Question\s+(\d+)\b", re.IGNORECASE)
    opt_pat = re.compile(r"^\s*([a-eA-E])\)\s*(.*)")
    choose_pat = re.compile(r"Choose\s+ONE\s*[（(]\s*([A-E])\s*[）)]", re.IGNORECASE)
    choose_hdr_pat = re.compile(r"^\s*Choose\s+ONE\b", re.IGNORECASE)
    part_pat = re.compile(r"^\s*Part\s+\d+\s+of\s+\d+\b", re.IGNORECASE)

    results: list[tuple[str, str]] = []
    cur_lines: list[dict[str, Any]] = []
    seen_first_q = False

    def _extract_from_chunk(chunk: list[dict[str, Any]]) -> tuple[str, str]:
        bold_letters = []
        all_txt_lines = []
        for ln in chunk:
            t = ln["text"].strip()
            all_txt_lines.append(t)
            m = opt_pat.match(t)
            if m and ln["any_bold"]:
                l = m.group(1).upper()
                if l not in bold_letters:
                    bold_letters.append(l)
        joined = "\n".join(all_txt_lines)
        if len(bold_letters) == 1:
            ans = bold_letters[0]
        else:
            cm = choose_pat.search(joined)
            if cm:
                ans = cm.group(1).upper()
            elif bold_letters:
                ans = "/".join(bold_letters)
            else:
                ans = "?"
        return ans, joined

    def _flush():
        if not seen_first_q or not cur_lines:
            return
        a_idxs = [i for i, ln in enumerate(cur_lines) if re.match(r"^\s*a\)\s*", ln["text"])]
        if len(a_idxs) > 1:
            part_idxs = [i for i, ln in enumerate(cur_lines) if part_pat.match(ln["text"])]
            # Split at the Part marker right before the 2nd option set
            split_i = next((pi for pi in part_idxs if pi > a_idxs[0] and pi < a_idxs[1]), a_idxs[0] + 1)
            results.append(_extract_from_chunk(cur_lines[:split_i]))
            results.append(_extract_from_chunk(cur_lines[split_i:]))
        else:
            results.append(_extract_from_chunk(cur_lines))

    for rel_file in rel_files:
        doc = fitz.open(RAW_DIR / rel_file)
        try:
            for page in doc:
                full_txt = page.get_text("text") or ""
                if len(full_txt.strip()) < 30:
                    continue
                if "Time allowed:" in full_txt or "Formulas That May Be Used" in full_txt:
                    continue
                lines = _get_page_lines(page)
                for ln in lines:
                    if q_pat.match(ln["text"]):
                        _flush()
                        cur_lines = []
                        seen_first_q = True
                    elif seen_first_q:
                        cur_lines.append(ln)
        finally:
            doc.close()
    _flush()
    return results


def _extract_answers_r0(rel_file: str) -> list[str]:
    doc = fitz.open(RAW_DIR / rel_file)
    try:
        txt = "\n".join(p.get_text("text") or "" for p in doc)
        # Format 1: inline "1. B" / "1) B"
        inline = re.findall(r"(?m)^\s*(\d{1,2})[.):\s]+([A-E])\b", txt)
        if len(inline) >= 25:
            amap = {int(n): a for n, a in inline}
            return [amap[i] for i in range(1, 26)]
        # Format 2: r0_25_ms block table (Q1..Q10 followed by 10 letters, etc.)
        tokens = [t.strip() for t in txt.splitlines() if t.strip()]
        ans_letters = [t for t in tokens if re.fullmatch(r"[A-E]", t)]
        if len(ans_letters) == 25:
            return ans_letters
        raise RuntimeError(f"Could not parse 25 answers from {rel_file}")
    finally:
        doc.close()


def _overlap_score(a: str, b: str) -> float:
    wa = set(re.findall(r"[a-zA-Z]{3,}", a.lower()))
    wb = set(re.findall(r"[a-zA-Z]{3,}", b.lower()))
    if not wa or not wb:
        return 1.0
    return len(wa & wb) / min(len(wa), len(wb))


def _detect_choices_count(text: str) -> int:
    for line in text.splitlines():
        s = line.strip()
        if re.match(r"^(?:e\)|E\.|E\s+\S)", s):
            return 5
    return 4


def _render_stitched_png(segments: list[QSegment], out_png: Path) -> None:
    pixmaps = []
    open_docs: dict[str, fitz.Document] = {}
    try:
        for seg in segments:
            if seg.rel_file not in open_docs:
                open_docs[seg.rel_file] = fitz.open(RAW_DIR / seg.rel_file)
            doc = open_docs[seg.rel_file]
            page = doc[seg.page_idx]
            clip = fitz.Rect(seg.rect)
            pix = page.get_pixmap(matrix=fitz.Matrix(ZOOM, ZOOM), clip=clip, alpha=False)
            pixmaps.append(pix)
    finally:
        for d in open_docs.values():
            d.close()

    if len(pixmaps) == 1:
        pixmaps[0].save(str(out_png))
        return

    gap = 12
    total_w = max(p.width for p in pixmaps)
    total_h = sum(p.height for p in pixmaps) + gap * (len(pixmaps) - 1)
    canvas = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, total_w, total_h), False)
    canvas.set_rect(canvas.irect, (255, 255, 255))
    y_off = 0
    for p in pixmaps:
        p.set_origin(0, y_off)
        canvas.copy(p, p.irect)
        y_off += p.height + gap
    canvas.save(str(out_png))


def _build_exam_specs() -> list[dict[str, Any]]:
    specs = []
    # IPC Online 2022-2026
    specs.append({
        "series": "ipc_online", "prefix": "ipc", "year": 2022, "expected_n": 40,
        "qp_files": ["ipc_online/ipc_online_2022_qp.pdf"],
        "ms_mode": "ipc_2022", "ms_files": ["ipc_online/ipc_online_2022_ms.pdf"],
        "anchor_mode": "question_n",
    })
    specs.append({
        "series": "ipc_online", "prefix": "ipc", "year": 2023, "expected_n": 40,
        "qp_files": ["ipc_online/ipc_online_2023_qp.pdf"],
        "ms_mode": "bold_ms", "ms_files": ["ipc_online/ipc_online_2023_ms.pdf"],
        "anchor_mode": "question_n",
    })
    specs.append({
        "series": "ipc_online", "prefix": "ipc", "year": 2024, "expected_n": 40,
        "qp_files": ["ipc_online/ipc_online_2024_qp_sec_1.pdf", "ipc_online/ipc_online_2024_qp_sec_2.pdf"],
        "ms_mode": "bold_ms", "ms_files": ["ipc_online/ipc_online_2024_ms_sec_1.pdf", "ipc_online/ipc_online_2024_ms_sec_2.pdf"],
        "anchor_mode": "question_n",
    })
    specs.append({
        "series": "ipc_online", "prefix": "ipc", "year": 2025, "expected_n": 40,
        "qp_files": ["ipc_online/ipc_online_2025_qp.pdf"],
        "ms_mode": "bold_ms", "ms_files": ["ipc_online/ipc_online_2025_ms.pdf"],
        "anchor_mode": "question_n",
    })
    specs.append({
        "series": "ipc_online", "prefix": "ipc", "year": 2026, "expected_n": 40,
        "qp_files": ["ipc_online/ipc_online_2026_qp.pdf"],
        "ms_mode": "bold_ms", "ms_files": ["ipc_online/ipc_online_2026_ms_sec_1.pdf", "ipc_online/ipc_online_2026_ms_sec_2.pdf"],
        "anchor_mode": "question_n",
    })

    # SPC Online 2022-2026
    specs.append({
        "series": "spc_online", "prefix": "spc", "year": 2022, "expected_n": 40,
        "qp_files": ["spc_online/spc_online_2022_qp_sec_1.pdf", "spc_online/spc_online_2022_qp_sec_2.pdf"],
        "ms_mode": "spc_2022", "ms_files": ["spc_online/spc_online_2022_ms_sec_1.pdf", "spc_online/spc_online_2022_ms_sec_2.pdf"],
        "anchor_mode": "question_n",
    })
    for yr in (2023, 2024, 2025):
        specs.append({
            "series": "spc_online", "prefix": "spc", "year": yr, "expected_n": 40,
            "qp_files": [f"spc_online/spc_online_{yr}_qp_sec_1.pdf", f"spc_online/spc_online_{yr}_qp_sec_2.pdf"],
            "ms_mode": "bold_ms", "ms_files": [f"spc_online/spc_online_{yr}_ms_sec_1.pdf", f"spc_online/spc_online_{yr}_ms_sec_2.pdf"],
            "anchor_mode": "question_n",
        })
    specs.append({
        "series": "spc_online", "prefix": "spc", "year": 2026, "expected_n": 40,
        "qp_files": ["spc_online/spc_online_2026_qp.pdf"],
        "ms_mode": "bold_ms", "ms_files": ["spc_online/spc_online_2026_ms_sec_1.pdf", "spc_online/spc_online_2026_ms_sec_2.pdf"],
        "anchor_mode": "question_n",
    })

    # Round 0 2025-2026
    specs.append({
        "series": "bpho_r0", "prefix": "r0", "year": 2025, "expected_n": 25,
        "qp_files": ["Round 0/r0_25_qp.pdf"],
        "ms_mode": "r0", "ms_files": ["Round 0/r0_25_ms.pdf"],
        "anchor_mode": "r0_bold_num",
    })
    specs.append({
        "series": "bpho_r0", "prefix": "r0", "year": 2026, "expected_n": 25,
        "qp_files": ["Round 0/r0_26_qp.pdf"],
        "ms_mode": "r0", "ms_files": ["Round 0/r0_26_ms.pdf"],
        "anchor_mode": "r0_bold_num",
    })
    return specs


def main() -> int:
    BANK_DIR.mkdir(parents=True, exist_ok=True)
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    specs = _build_exam_specs()
    total_qs = 0
    missing_ans = 0
    multipage_qs = 0
    depends_count = 0
    overlap_warnings: list[str] = []

    for spec in specs:
        series = spec["series"]
        prefix = spec["prefix"]
        year = spec["year"]
        expected_n = spec["expected_n"]

        q_segs_list = _segment_pdf_questions(spec["qp_files"], spec["anchor_mode"])
        if spec["ms_mode"] == "ipc_2022":
            ms_ans = [(a, "") for a in _extract_answers_ipc_2022(spec["ms_files"][0])]
        elif spec["ms_mode"] == "spc_2022":
            ms_ans = [(a, "") for a in _extract_answers_spc_2022(spec["ms_files"])]
        elif spec["ms_mode"] == "bold_ms":
            ms_ans = _extract_answers_bold_ms(spec["ms_files"])
        else:
            ms_ans = [(a, "") for a in _extract_answers_r0(spec["ms_files"][0])]

        if len(q_segs_list) != expected_n or len(ms_ans) != expected_n:
            print(
                f"[ERROR] {series} {year}: QP={len(q_segs_list)} vs MS={len(ms_ans)} (expected {expected_n})",
                file=sys.stderr,
            )

        n_pair = min(len(q_segs_list), len(ms_ans))
        for idx in range(n_pair):
            q_num = idx + 1
            qid = f"{prefix}_{year}_q{q_num:02d}"
            segs = q_segs_list[idx]
            ans, ms_txt = ms_ans[idx]
            qp_txt = "\n".join(s.text for s in segs)

            if ms_txt:
                ov = _overlap_score(qp_txt, ms_txt)
                if ov < 0.40:
                    overlap_warnings.append(f"{qid}: overlap={ov:.2f}")

            if not ans or ans == "?":
                missing_ans += 1
            if len(segs) > 1:
                multipage_qs += 1

            choices_count = _detect_choices_count(qp_txt)
            # Detect depends_on
            deps: list[str] = []
            for m in re.finditer(r"\bquestion\s+(\d{1,2})\b", qp_txt, re.IGNORECASE):
                ref_n = int(m.group(1))
                if 1 <= ref_n < q_num:
                    dep_qid = f"{prefix}_{year}_q{ref_n:02d}"
                    if dep_qid not in deps:
                        deps.append(dep_qid)
            if deps:
                depends_count += 1

            # Render 250 DPI PNG
            out_png = ASSETS_DIR / f"{qid}.png"
            _render_stitched_png(segs, out_png)

            # Write bank/<qid>.md, preserving existing DeepSeek tags verbatim
            md_path = BANK_DIR / f"{qid}.md"
            existing_meta: dict[str, Any] = {}
            if md_path.is_file():
                raw_md = md_path.read_text(encoding="utf-8")
                m_fm = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", raw_md, re.DOTALL)
                if m_fm:
                    existing_meta = yaml.safe_load(m_fm.group(1)) or {}

            meta: dict[str, Any] = {
                "id": qid,
                "domain": "bpho_mcq",
                "series": series,
                "year": year,
                "choices_count": choices_count,
                "answer": ans,
            }
            if deps:
                meta["depends_on"] = deps
            for preserve_k in ("syllabus", "anchors", "format", "offset", "vec", "vec_ver", "locked"):
                if preserve_k in existing_meta:
                    meta[preserve_k] = existing_meta[preserve_k]
            if "syllabus" not in meta:
                meta["syllabus"] = []
            meta["crop"] = [
                {"file": s.rel_file, "page": s.page_idx, "rect": s.rect}
                for s in segs
            ]
            yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True)
            md_content = f"---\n{yaml_str}---\n\n![{qid}.png](../assets/q_crops/{qid}.png)\n"
            md_path.write_text(md_content, encoding="utf-8")
            total_qs += 1

        print(f"OK {series:<12} {year}: QP={len(q_segs_list):>2}, MS={len(ms_ans):>2}, written={n_pair:>2}")

    print("\n=== SUMMARY ===")
    print(f"Total questions written : {total_qs}")
    print(f"Missing/unknown answers : {missing_ans}")
    print(f"Multi-segment questions : {multipage_qs}")
    print(f"Questions w/ depends_on : {depends_count}")
    print(f"Stem overlap warnings   : {len(overlap_warnings)}")
    for w in overlap_warnings:
        print(f"  WARN: {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
