"""Deterministic Section B & C essay cropper for CAIE 9708 Paper 2 (AS Economics).

Splits every 8-mark (a) and 12-mark (b) sub-part across Q2/Q3 (Section B) and
Q4/Q5 (Section C) into standalone bank/<qid>.md files with 250 DPI QP, MS, and
ER crop PNGs and explicit `section` and `marks` YAML metadata.

Zero LLM/API calls. Deterministic PyMuPDF only.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import pymupdf
import yaml
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT / "domains"
DEFAULT_DOMAIN = "caie_9708_p2"

FOOTER_MARKERS = (
    "© ucles",
    "ucles",
    "[turn over]",
    "permission to reproduce",
    "to avoid the issue of disclosure",
    "copyright acknowledgements booklet",
    "cambridge university press",
    "cambridge assessment",
    "cambridge international education",
    "© cambridge",
)

SERIES_MAP = {"m": "FM", "s": "MJ", "w": "ON"}


def _trim_vertical_whitespace(
    page: pymupdf.Page,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    pad_pt: float = 4.0,
) -> tuple[float, float] | None:
    if y1 - y0 < 8.0 or x1 - x0 < 8.0:
        return None
    clip = pymupdf.Rect(x0, y0, x1, y1)
    pix = page.get_pixmap(clip=clip, dpi=100, colorspace=pymupdf.csGRAY, alpha=False)
    w, h = pix.width, pix.height
    if w <= 0 or h <= 0:
        return None
    samples = pix.samples
    top_row = None
    bot_row = None
    for r in range(h):
        if min(samples[r * w : (r + 1) * w]) < 245:
            top_row = r
            break
    if top_row is None:
        return None
    for r in range(h - 1, top_row - 1, -1):
        if min(samples[r * w : (r + 1) * w]) < 245:
            bot_row = r
            break
    if bot_row is None:
        return None
    scale = (y1 - y0) / float(h)
    new_y0 = max(y0, y0 + top_row * scale - pad_pt)
    new_y1 = min(y1, y0 + (bot_row + 1) * scale + pad_pt)
    if new_y1 - new_y0 < 8.0:
        return None
    return round(new_y0, 2), round(new_y1, 2)


def _find_footer_y(page: pymupdf.Page, default_bottom: float = 48.0) -> float:
    h = float(page.rect.height)
    limit = h - default_bottom
    for b in page.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        for ln in b["lines"]:
            ly0 = float(ln["bbox"][1])
            if ly0 < h - 240.0:
                continue
            ltxt = re.sub(r"\s+", " ", "".join(s["text"] for s in ln["spans"])).strip()
            low = ltxt.lower()
            if any(m in low for m in FOOTER_MARKERS) or re.match(r"^9708/\d{2}/", ltxt):
                limit = min(limit, ly0 - 10.0)
    return limit


def _render_stitched_png(
    doc: pymupdf.Document,
    segments: list[list[float]],
    out_png: Path,
    dpi: int = 250,
    gap: int = 12,
) -> tuple[int, int]:
    """Render [[page, x0, y0, x1, y1], ...] upright at `dpi` and stitch vertically."""
    imgs: list[Image.Image] = []
    for seg in segments:
        p_idx, x0, y0, x1, y1 = int(seg[0]), float(seg[1]), float(seg[2]), float(seg[3]), float(seg[4])
        pg = doc[p_idx]
        # Handle any rotated pages cleanly by rendering full page clip in visual coords
        clip = pymupdf.Rect(x0, y0, x1, y1) & pg.rect
        if clip.is_empty:
            continue
        pm = pg.get_pixmap(clip=clip, dpi=dpi, alpha=False)
        imgs.append(Image.frombytes("RGB", [pm.width, pm.height], pm.samples))

    if not imgs:
        return 0, 0
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if len(imgs) == 1:
        imgs[0].save(out_png, format="PNG")
        return int(imgs[0].width), int(imgs[0].height)

    total_w = max(im.width for im in imgs)
    total_h = sum(im.height for im in imgs) + gap * (len(imgs) - 1)
    canvas = Image.new("RGB", (total_w, total_h), (255, 255, 255))
    y = 0
    for im in imgs:
        canvas.paste(im, (0, y))
        y += im.height + gap
    canvas.save(out_png, format="PNG")
    return total_w, total_h


def _collect_visual_lines(page: pymupdf.Page) -> list[dict]:
    """Return text lines sorted by (y0, x0) in visual coordinates."""
    lines: list[dict] = []
    rm = page.rotation_matrix
    for b in page.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        for ln in b["lines"]:
            txt = "".join(s["text"] for s in ln["spans"]).strip()
            if not txt:
                continue
            r = pymupdf.Rect(ln["bbox"]) * rm if page.rotation else pymupdf.Rect(ln["bbox"])
            lines.append({"x0": float(r.x0), "y0": float(r.y0), "x1": float(r.x1), "y1": float(r.y1), "text": txt})
    lines.sort(key=lambda d: (round(d["y0"], 1), d["x0"]))
    return lines


def _extract_qp_essay_parts(qp_path: Path) -> tuple[list[dict], list[str]]:
    """Locate Section B (Q2/Q3) and Section C (Q4/Q5) parts (a)/(b) in a 9708 P2 QP PDF."""
    doc = pymupdf.open(qp_path)
    warnings: list[str] = []
    parts: list[dict] = []

    try:
        # Build flat list of (page_idx, line_dict) starting at page >= 1
        stream: list[tuple[int, dict]] = []
        for p_idx in range(1, len(doc)):
            footer_y = _find_footer_y(doc[p_idx])
            for ln in _collect_visual_lines(doc[p_idx]):
                if ln["y0"] < 48.0 or ln["y1"] > footer_y + 4.0:
                    continue
                stream.append((p_idx, ln))

        # Locate Section B start
        start_idx = None
        for idx, (_, ln) in enumerate(stream):
            if re.match(r"^Section\s+B\b", ln["text"], re.IGNORECASE):
                start_idx = idx
                break
        if start_idx is None:
            warnings.append(f"{qp_path.name}: Section B heading not found")
            return [], warnings

        cur_section: str | None = None
        cur_qnum: int | None = None
        cur_part: dict | None = None

        def _flush_part() -> None:
            nonlocal cur_part
            if cur_part is None:
                return
            marks = None
            joined = " ".join(ln["text"] for _, ln in cur_part["lines"])
            m_marks = re.findall(r"\[(\d{1,2})\]", joined)
            if m_marks:
                marks = int(m_marks[-1])
            cur_part["marks"] = marks
            parts.append(cur_part)
            cur_part = None

        for p_idx, ln in stream[start_idx:]:
            txt = ln["text"].strip()
            x0 = ln["x0"]

            m_sec = re.match(r"^Section\s+([BC])\s*$", txt, re.IGNORECASE)
            if m_sec:
                _flush_part()
                cur_section = m_sec.group(1).upper()
                cur_qnum = None
                continue

            if cur_section not in ("B", "C"):
                continue

            # Ignore Section instruction lines and EITHER / OR dividers
            if re.match(r"^Answer\s+one\s+question", txt, re.IGNORECASE):
                _flush_part()
                continue
            if re.match(r"^(?:EITHER|OR)\s*$", txt, re.IGNORECASE):
                _flush_part()
                continue

            # Parent question number in left margin (x0 < 88): "2", "3", "4", "5"
            m_q = re.match(r"^([2345])\s*$", txt)
            if m_q and x0 < 88.0:
                _flush_part()
                cur_qnum = int(m_q.group(1))
                continue

            # Sometimes parent number + "(a)" appear on same line at x0 < 88
            m_qa = re.match(r"^([2345])\s+\(([ab])\)\b", txt)
            if m_qa and x0 < 88.0:
                _flush_part()
                cur_qnum = int(m_qa.group(1))
                cur_part = {
                    "section": cur_section,
                    "q_num": cur_qnum,
                    "part": m_qa.group(2),
                    "lines": [(p_idx, ln)],
                }
                continue

            # Sub-part start "(a)" or "(b)" at x0 ~ 88..112
            m_p = re.match(r"^\(([ab])\)\s*(.*)", txt)
            if m_p and 85.0 <= x0 <= 112.0 and cur_qnum in (2, 3, 4, 5):
                _flush_part()
                cur_part = {
                    "section": cur_section,
                    "q_num": cur_qnum,
                    "part": m_p.group(1),
                    "lines": [(p_idx, ln)],
                }
                continue

            if cur_part is not None:
                cur_part["lines"].append((p_idx, ln))

        _flush_part()

        # Build trimmed segment bboxes per part (x_left=88 strips parent qnum while keeping (a)/(b))
        result: list[dict] = []
        for p in parts:
            by_page: dict[int, list[dict]] = {}
            for p_idx, ln in p["lines"]:
                by_page.setdefault(p_idx, []).append(ln)
            segs: list[list[float]] = []
            for p_idx in sorted(by_page):
                pg = doc[p_idx]
                pw = float(pg.rect.width)
                p_lines = by_page[p_idx]
                # Start strictly past leading parent qnum (which sits at x0~72); keep (a)/(b) at x0~93
                x_left = 88.0
                # If a mark tag [8]/[12] or line extends right, keep right margin safe
                max_x1 = max(ln["x1"] for ln in p_lines)
                x_right = round(min(pw - 32.0, max(555.0, max_x1 + 8.0)), 2)
                y0 = max(48.0, min(ln["y0"] for ln in p_lines) - 4.0)
                y1 = min(_find_footer_y(pg) + 2.0, max(ln["y1"] for ln in p_lines) + 4.0)
                tr = _trim_vertical_whitespace(pg, x_left, y0, x_right, y1, pad_pt=3.0)
                if tr:
                    segs.append([p_idx, x_left, tr[0], x_right, tr[1]])
            if not segs:
                warnings.append(f"{qp_path.name}: empty crop for Q{p['q_num']}({p['part']})")
                continue
            expected_marks = 8 if p["part"] == "a" else 12
            if p["marks"] != expected_marks:
                warnings.append(
                    f"{qp_path.name}: Q{p['q_num']}({p['part']}) mark mismatch "
                    f"(found={p['marks']}, expected={expected_marks})"
                )
            result.append(
                {
                    "section": p["section"],
                    "q_num": p["q_num"],
                    "part": p["part"],
                    "marks": p["marks"],
                    "segs": segs,
                }
            )

        if len(result) != 8:
            warnings.append(f"{qp_path.name}: expected 8 essay parts, found {len(result)}")

        return result, warnings
    finally:
        doc.close()


def _extract_ms_segments(ms_path: Path) -> dict[tuple[int, str], list[list[float]]]:
    """Slice MS rows for 2(a), 2(b), ..., 5(b), stitching multi-page continuations."""
    doc = pymupdf.open(ms_path)
    try:
        # Collect anchors across all pages: (p_idx, y0, qnum, part)
        # Strict match: left-column label at x0 < 125 matching "^([2-5])\(([ab])\)$"
        anchors: list[tuple[int, float, int, str]] = []
        for p_idx in range(len(doc)):
            pg = doc[p_idx]
            for ln in _collect_visual_lines(pg):
                if ln["x0"] >= 125.0:
                    continue
                m = re.match(r"^([2345])\(([ab])\)$", ln["text"].strip())
                if m:
                    anchors.append((p_idx, ln["y0"], int(m.group(1)), m.group(2)))

        if not anchors:
            return {}

        # Group consecutive anchors with the same (qnum, part) into a single span
        raw_segs: dict[tuple[int, str], list[list[float]]] = {}
        for i, (p_s, y_s, qnum, part) in enumerate(anchors):
            key = (qnum, part)
            if i + 1 < len(anchors):
                p_e, y_e, _, _ = anchors[i + 1]
            else:
                p_e, y_e = p_s, _find_footer_y(doc[p_s])

            # Check if a page ends with a trailing "Question | Answer | Marks" / "OR" / "EITHER" row
            # belonging to the NEXT anchor.
            for p_idx in range(p_s, p_e + 1):
                pg = doc[p_idx]
                pw = float(pg.rect.width)
                footer_y = _find_footer_y(pg)
                # Top bound: step up slightly above row border, keeping clean margin
                y_top = max(48.0, y_s - 10.0) if p_idx == p_s else 48.0
                if p_idx == p_s and y_s < 115.0:
                    y_top = 48.0

                if p_idx == p_e and i + 1 < len(anchors):
                    # Stop strictly above any "Question / EITHER / OR" header immediately before next anchor
                    y_bot = min(footer_y, max(y_top, y_e - 10.0))
                    for ln in _collect_visual_lines(pg):
                        if y_top + 12.0 < ln["y0"] < y_e - 4.0 and ln["y0"] >= y_e - 65.0:
                            t = ln["text"].strip()
                            if t in ("Question", "Answer", "Marks", "OR", "EITHER", "Either", "Or"):
                                y_bot = min(y_bot, ln["y0"] - 6.0)
                else:
                    y_bot = footer_y

                if y_bot - y_top < 12.0:
                    continue
                x_left, x_right = 42.0, round(pw - 42.0, 2)
                tr = _trim_vertical_whitespace(pg, x_left, y_top, x_right, y_bot, pad_pt=3.0)
                if tr:
                    raw_segs.setdefault(key, []).append([p_idx, x_left, tr[0], x_right, tr[1]])

        return raw_segs
    finally:
        doc.close()


def _extract_er_segments(er_path: Path, subject: str, variant: str) -> dict[tuple[int, str], list[list[float]]]:
    """Slice Paper 9708/2x ER sections for Q2..Q5 parts (a)/(b)."""
    if not er_path.is_file():
        return {}
    doc = pymupdf.open(er_path)
    try:
        # Find Paper 9708/<variant> page range
        in_var = False
        events: list[tuple[int, float, str, str]] = []  # (p_idx, y0, kind, val)
        for p_idx in range(len(doc)):
            pg = doc[p_idx]
            for ln in _collect_visual_lines(pg):
                txt = ln["text"].strip()
                y0 = ln["y0"]
                m_pap = re.match(rf"^Paper\s+{re.escape(subject)}/(\d{{2}})\b", txt)
                if m_pap:
                    if m_pap.group(1) == variant:
                        in_var = True
                    elif in_var:
                        # Reached next paper variant section -> stop
                        events.append((p_idx, y0, "stop", ""))
                        in_var = False
                        break
                    continue
                if not in_var or y0 < 45.0:
                    continue
                if re.match(r"^Section\s+[ABC]\s*$", txt, re.IGNORECASE):
                    events.append((p_idx, y0, "section", txt))
                    continue
                m_q = re.match(r"^Question\s+([1-5])\s*$", txt, re.IGNORECASE)
                if m_q:
                    events.append((p_idx, y0, "question", m_q.group(1)))
                    continue
                m_p = re.match(r"^\(([ab])\)\s*$", txt)
                if m_p:
                    events.append((p_idx, y0, "part", m_p.group(1)))
                    continue
            if not in_var and any(e[2] == "stop" for e in events):
                break

        # Walk events to capture (qnum in 2..5, part in a/b)
        cur_q: int | None = None
        part_events: list[tuple[int, str, int, float, int, float]] = []
        for idx, (p_idx, y0, kind, val) in enumerate(events):
            if kind == "question":
                cur_q = int(val)
                continue
            if kind == "section" or kind == "stop":
                cur_q = None
                continue
            if kind == "part" and cur_q in (2, 3, 4, 5):
                if idx + 1 < len(events):
                    np_idx, ny0, _, _ = events[idx + 1]
                else:
                    np_idx, ny0 = p_idx, _find_footer_y(doc[p_idx])
                part_events.append((cur_q, val, p_idx, y0, np_idx, ny0))

        result: dict[tuple[int, str], list[list[float]]] = {}
        for qnum, part, p_s, y_s, p_e, y_e in part_events:
            segs: list[list[float]] = []
            for p_idx in range(p_s, p_e + 1):
                pg = doc[p_idx]
                pw = float(pg.rect.width)
                footer_y = _find_footer_y(pg)
                y_top = max(48.0, y_s - 4.0) if p_idx == p_s else 48.0
                y_bot = min(footer_y, y_e - 6.0) if p_idx == p_e else footer_y
                if y_bot - y_top < 10.0:
                    continue
                x_left, x_right = 42.0, round(pw - 42.0, 2)
                tr = _trim_vertical_whitespace(pg, x_left, y_top, x_right, y_bot, pad_pt=3.0)
                if tr:
                    segs.append([p_idx, x_left, tr[0], x_right, tr[1]])
            if segs:
                result[(qnum, part)] = segs
        return result
    finally:
        doc.close()


def process_domain(domain: str = DEFAULT_DOMAIN) -> dict:
    dom_dir = DOMAINS_DIR / domain
    qp_dir = dom_dir / "raw" / "qp"
    ms_dir = dom_dir / "raw" / "ms"
    er_dir = dom_dir / "raw" / "er"
    bank_dir = dom_dir / "bank"
    q_crops_dir = dom_dir / "assets" / "q_crops"
    ms_crops_dir = dom_dir / "assets" / "ms_crops"
    er_crops_dir = dom_dir / "assets" / "er_crops"

    for d in (bank_dir, q_crops_dir, ms_crops_dir, er_crops_dir):
        d.mkdir(parents=True, exist_ok=True)

    qp_files = sorted(qp_dir.glob("9708_*_qp_2*.pdf"))
    all_warnings: list[str] = []
    total_parts = 0
    sec_counts = {"B": 0, "C": 0}
    mark_counts: dict[int, int] = {}
    ms_hits = 0
    er_hits = 0
    per_paper_summary: list[dict] = []

    for qp_path in qp_files:
        paper_id = qp_path.stem  # e.g. 9708_s25_qp_22
        m = re.match(r"^(\d{4})_([msw])(\d{2})_qp_(\d{2})$", paper_id)
        if not m:
            all_warnings.append(f"Unexpected QP filename: {qp_path.name}")
            continue
        subject, sess, yy, variant = m.groups()
        year = 2000 + int(yy)
        series = f"{SERIES_MAP[sess]}{year}"

        ms_path = ms_dir / f"{subject}_{sess}{yy}_ms_{variant}.pdf"
        er_path = er_dir / f"{subject}_{sess}{yy}_er.pdf"

        parts, warns = _extract_qp_essay_parts(qp_path)
        all_warnings.extend(warns)

        ms_map = _extract_ms_segments(ms_path) if ms_path.is_file() else {}
        if not ms_path.is_file():
            all_warnings.append(f"{paper_id}: MS file missing ({ms_path.name})")

        er_map = _extract_er_segments(er_path, subject, variant) if er_path.is_file() else {}

        qp_doc = pymupdf.open(qp_path)
        ms_doc = pymupdf.open(ms_path) if ms_path.is_file() else None
        er_doc = pymupdf.open(er_path) if er_path.is_file() else None

        p_ms = 0
        p_er = 0
        try:
            for p in parts:
                q_num = p["q_num"]
                part = p["part"]
                section = p["section"]
                marks = p["marks"]
                parent_qid = f"{paper_id}_q{q_num:02d}"
                qid = f"{parent_qid}_{part}"

                # Render QP crop
                q_png = q_crops_dir / f"{qid}.png"
                _render_stitched_png(qp_doc, p["segs"], q_png, dpi=250)

                # Render MS crop if available
                ms_segs = ms_map.get((q_num, part), [])
                if ms_doc and ms_segs:
                    ms_png = ms_crops_dir / f"{qid}.png"
                    _render_stitched_png(ms_doc, ms_segs, ms_png, dpi=250)
                    ms_hits += 1
                    p_ms += 1
                else:
                    all_warnings.append(f"{qid}: MS slice not found")

                # Render ER crop if available
                er_segs = er_map.get((q_num, part), [])
                if er_doc and er_segs:
                    er_png = er_crops_dir / f"{qid}.png"
                    _render_stitched_png(er_doc, er_segs, er_png, dpi=250)
                    er_hits += 1
                    p_er += 1

                # Emit Zero-Bloat bank markdown
                meta = {
                    "id": qid,
                    "qid": qid,
                    "parent_qid": parent_qid,
                    "q_num": q_num,
                    "part": part,
                    "domain": domain,
                    "year": year,
                    "series": series,
                    "paper": variant,
                    "format_type": "structured",
                    "section": section,
                    "marks": marks,
                    "primary_syllabus": "",
                    "secondary_syllabus": [],
                    "syllabus": [],
                    "format": [],
                    "vec": {},
                    "vec_ver": 1,
                    "q_crops": p["segs"],
                    "part_crops": p["segs"],
                    "ms_crops": ms_segs,
                    "er_crops": er_segs,
                }
                yaml_str = yaml.safe_dump(
                    meta, sort_keys=False, allow_unicode=True, default_flow_style=False
                ).strip()
                body = f"![{qid}.png](../assets/q_crops/{qid}.png)"
                (bank_dir / f"{qid}.md").write_text(f"---\n{yaml_str}\n---\n\n{body}\n", encoding="utf-8")

                total_parts += 1
                if section in sec_counts:
                    sec_counts[section] += 1
                if marks is not None:
                    mark_counts[marks] = mark_counts.get(marks, 0) + 1
        finally:
            qp_doc.close()
            if ms_doc:
                ms_doc.close()
            if er_doc:
                er_doc.close()

        per_paper_summary.append(
            {
                "paper": paper_id,
                "parts": len(parts),
                "ms": p_ms,
                "er": p_er,
                "has_er_pdf": er_path.is_file(),
            }
        )

    return {
        "domain": domain,
        "papers": len(qp_files),
        "total_parts": total_parts,
        "sections": sec_counts,
        "marks": dict(sorted(mark_counts.items())),
        "ms_hits": ms_hits,
        "er_hits": er_hits,
        "warnings": all_warnings,
        "per_paper": per_paper_summary,
    }


def _extract_qp_p4_essays(qp_path: Path) -> tuple[list[dict], list[str]]:
    """Locate Section B (Q2/Q3) and Section C (Q4/Q5) whole 20-mark essays in a 9708 P4 QP PDF."""
    doc = pymupdf.open(qp_path)
    warnings: list[str] = []
    essays: list[dict] = []

    try:
        stream: list[tuple[int, dict]] = []
        for p_idx in range(1, len(doc)):
            footer_y = _find_footer_y(doc[p_idx])
            for ln in _collect_visual_lines(doc[p_idx]):
                if ln["y0"] < 48.0 or ln["y1"] > footer_y + 4.0:
                    continue
                stream.append((p_idx, ln))

        start_idx = None
        for idx, (_, ln) in enumerate(stream):
            if re.match(r"^Section\s+B\b", ln["text"], re.IGNORECASE):
                start_idx = idx
                break
        if start_idx is None:
            warnings.append(f"{qp_path.name}: Section B heading not found")
            return [], warnings

        cur_section: str | None = None
        cur_essay: dict | None = None

        def _flush_essay() -> None:
            nonlocal cur_essay
            if cur_essay is None:
                return
            joined = " ".join(ln["text"] for _, ln in cur_essay["lines"])
            m_marks = re.findall(r"\[(\d{1,2})\]", joined)
            cur_essay["marks"] = int(m_marks[-1]) if m_marks else None
            essays.append(cur_essay)
            cur_essay = None

        for p_idx, ln in stream[start_idx:]:
            txt = ln["text"].strip()
            x0 = ln["x0"]

            m_sec = re.match(r"^Section\s+([BC])\s*$", txt, re.IGNORECASE)
            if m_sec:
                _flush_essay()
                cur_section = m_sec.group(1).upper()
                continue
            if cur_section not in ("B", "C"):
                continue

            if re.match(r"^Answer\s+one\s+question", txt, re.IGNORECASE):
                _flush_essay()
                continue
            if re.match(r"^(?:EITHER|OR)\s*$", txt, re.IGNORECASE):
                _flush_essay()
                continue
            if re.match(r"^BLANK\s+PAGE\b", txt, re.IGNORECASE):
                _flush_essay()
                continue

            m_q = re.match(r"^([2345])\s*$", txt)
            if m_q and x0 < 88.0:
                _flush_essay()
                cur_essay = {
                    "section": cur_section,
                    "q_num": int(m_q.group(1)),
                    "lines": [(p_idx, ln)],
                }
                continue

            m_q_inline = re.match(r"^([2345])\s+(.+)", txt)
            if m_q_inline and x0 < 88.0:
                _flush_essay()
                cur_essay = {
                    "section": cur_section,
                    "q_num": int(m_q_inline.group(1)),
                    "lines": [(p_idx, ln)],
                }
                continue

            if cur_essay is not None:
                cur_essay["lines"].append((p_idx, ln))

        _flush_essay()

        result: list[dict] = []
        for e in essays:
            by_page: dict[int, list[dict]] = {}
            for p_idx, ln in e["lines"]:
                by_page.setdefault(p_idx, []).append(ln)
            segs: list[list[float]] = []
            for p_idx in sorted(by_page):
                pg = doc[p_idx]
                pw = float(pg.rect.width)
                p_lines = by_page[p_idx]
                # Start strictly past leading parent number (x0~72.4); keep essay prompt (x0~93.7) intact
                x_left = 88.0
                max_x1 = max(ln["x1"] for ln in p_lines)
                x_right = round(min(pw - 32.0, max(555.0, max_x1 + 8.0)), 2)
                y0 = max(48.0, min(ln["y0"] for ln in p_lines) - 4.0)
                y1 = min(_find_footer_y(pg) + 2.0, max(ln["y1"] for ln in p_lines) + 4.0)
                tr = _trim_vertical_whitespace(pg, x_left, y0, x_right, y1, pad_pt=3.0)
                if tr:
                    segs.append([p_idx, x_left, tr[0], x_right, tr[1]])
            if not segs:
                warnings.append(f"{qp_path.name}: empty crop for Q{e['q_num']}")
                continue
            if e["marks"] != 20:
                warnings.append(f"{qp_path.name}: Q{e['q_num']} mark mismatch (found={e['marks']}, expected=20)")
            result.append(
                {
                    "section": e["section"],
                    "q_num": e["q_num"],
                    "marks": e["marks"] if e["marks"] is not None else 20,
                    "segs": segs,
                }
            )

        if len(result) != 4:
            warnings.append(f"{qp_path.name}: expected 4 essays, found {len(result)}")

        return result, warnings
    finally:
        doc.close()


def _extract_ms_p4_segments(ms_path: Path) -> dict[int, list[list[float]]]:
    """Slice Paper 4 MS rows for Q2..Q5 monotonically, stitching multi-page continuations."""
    doc = pymupdf.open(ms_path)
    try:
        # Find first page of the Question/Answer/Marks table (skips Table A/B generic rubrics)
        table_start = None
        for p_idx in range(len(doc)):
            for ln in _collect_visual_lines(doc[p_idx]):
                if ln["x0"] < 125.0 and ln["y0"] < 125.0 and ln["text"].strip() == "Question":
                    table_start = p_idx
                    break
            if table_start is not None:
                break
        if table_start is None:
            return {}

        # Collect monotonic anchors in {2, 3, 4, 5}, allowing repeats for multi-page continuations
        anchors: list[tuple[int, float, int]] = []
        last_q = 1
        for p_idx in range(table_start, len(doc)):
            pg = doc[p_idx]
            for ln in _collect_visual_lines(pg):
                if ln["x0"] >= 125.0 or ln["y0"] < 65.0:
                    continue
                m = re.match(r"^([2345])$", ln["text"].strip())
                if not m:
                    continue
                qn = int(m.group(1))
                # Only allow same qnum on a NEW page (continuation) or strictly next qnum (last_q + 1)
                if qn == last_q + 1:
                    anchors.append((p_idx, ln["y0"], qn))
                    last_q = qn
                elif qn == last_q and last_q >= 2 and anchors and p_idx > anchors[-1][0]:
                    anchors.append((p_idx, ln["y0"], qn))

        if not anchors:
            # Fallback for papers where Cambridge omitted left-column Q numbers (e.g. 9708_w23_ms_42):
            # sequence of EITHER/OR rows in the Question table maps deterministically to Q2, Q3, Q4, Q5.
            eo_seq = [("EITHER", 2), ("OR", 3), ("EITHER", 4), ("OR", 5)]
            eo_idx = 0
            for p_idx in range(table_start, len(doc)):
                pg = doc[p_idx]
                for ln in _collect_visual_lines(pg):
                    if eo_idx >= len(eo_seq):
                        break
                    if ln["x0"] >= 125.0 or ln["y0"] < 65.0:
                        continue
                    t = ln["text"].strip().upper()
                    if t == eo_seq[eo_idx][0]:
                        anchors.append((p_idx, ln["y0"], eo_seq[eo_idx][1]))
                        eo_idx += 1
            if not anchors:
                return {}

        raw_segs: dict[int, list[list[float]]] = {}
        for i, (p_s, y_s, qn) in enumerate(anchors):
            if i + 1 < len(anchors):
                p_e, y_e, _ = anchors[i + 1]
            else:
                p_e, y_e = p_s, _find_footer_y(doc[p_s])

            for p_idx in range(p_s, p_e + 1):
                pg = doc[p_idx]
                pw = float(pg.rect.width)
                footer_y = _find_footer_y(pg)
                y_top = max(48.0, y_s - 10.0) if p_idx == p_s else 48.0
                if p_idx == p_s and y_s < 120.0:
                    y_top = 48.0

                if p_idx == p_e and i + 1 < len(anchors):
                    y_bot = min(footer_y, max(y_top, y_e - 10.0))
                    for ln in _collect_visual_lines(pg):
                        if y_top + 12.0 < ln["y0"] < y_e - 4.0 and ln["y0"] >= y_e - 65.0:
                            t = ln["text"].strip()
                            if t in ("Question", "Answer", "Marks", "OR", "EITHER", "Either", "Or"):
                                y_bot = min(y_bot, ln["y0"] - 6.0)
                else:
                    y_bot = footer_y

                if y_bot - y_top < 12.0:
                    continue
                x_left, x_right = 42.0, round(pw - 42.0, 2)
                tr = _trim_vertical_whitespace(pg, x_left, y_top, x_right, y_bot, pad_pt=3.0)
                if tr:
                    raw_segs.setdefault(qn, []).append([p_idx, x_left, tr[0], x_right, tr[1]])
        return raw_segs
    finally:
        doc.close()


def _extract_er_p4_segments(er_path: Path, subject: str, variant: str) -> dict[int, list[list[float]]]:
    """Slice Paper 9708/4x ER sections for whole Q2..Q5 essays."""
    if not er_path.is_file():
        return {}
    doc = pymupdf.open(er_path)
    try:
        in_var = False
        events: list[tuple[int, float, str, str]] = []
        for p_idx in range(len(doc)):
            pg = doc[p_idx]
            for ln in _collect_visual_lines(pg):
                txt = ln["text"].strip()
                y0 = ln["y0"]
                m_pap = re.match(rf"^Paper\s+{re.escape(subject)}/(\d{{2}})\b", txt)
                if m_pap:
                    if m_pap.group(1) == variant:
                        in_var = True
                    elif in_var:
                        events.append((p_idx, y0, "stop", ""))
                        in_var = False
                        break
                    continue
                if not in_var or y0 < 45.0:
                    continue
                if re.match(r"^Section\s+[ABC]\s*$", txt, re.IGNORECASE):
                    events.append((p_idx, y0, "section", txt))
                    continue
                m_q = re.match(r"^Question\s+([1-5])\s*$", txt, re.IGNORECASE)
                if m_q:
                    events.append((p_idx, y0, "question", m_q.group(1)))
                    continue
            if not in_var and any(e[2] == "stop" for e in events):
                break

        result: dict[int, list[list[float]]] = {}
        for idx, (p_s, y_s, kind, val) in enumerate(events):
            if kind != "question" or val not in ("2", "3", "4", "5"):
                continue
            qn = int(val)
            if idx + 1 < len(events):
                p_e, y_e, _, _ = events[idx + 1]
            else:
                p_e, y_e = p_s, _find_footer_y(doc[p_s])
            segs: list[list[float]] = []
            for p_idx in range(p_s, p_e + 1):
                pg = doc[p_idx]
                pw = float(pg.rect.width)
                footer_y = _find_footer_y(pg)
                y_top = max(48.0, y_s - 4.0) if p_idx == p_s else 48.0
                y_bot = min(footer_y, y_e - 6.0) if p_idx == p_e else footer_y
                if y_bot - y_top < 10.0:
                    continue
                x_left, x_right = 42.0, round(pw - 42.0, 2)
                tr = _trim_vertical_whitespace(pg, x_left, y_top, x_right, y_bot, pad_pt=3.0)
                if tr:
                    segs.append([p_idx, x_left, tr[0], x_right, tr[1]])
            if segs:
                result[qn] = segs
        return result
    finally:
        doc.close()


def process_domain_p4(domain: str = "caie_9708_p4") -> dict:
    dom_dir = DOMAINS_DIR / domain
    qp_dir = dom_dir / "raw" / "qp"
    ms_dir = dom_dir / "raw" / "ms"
    er_dir = dom_dir / "raw" / "er"
    bank_dir = dom_dir / "bank"
    q_crops_dir = dom_dir / "assets" / "q_crops"
    ms_crops_dir = dom_dir / "assets" / "ms_crops"
    er_crops_dir = dom_dir / "assets" / "er_crops"

    for d in (bank_dir, q_crops_dir, ms_crops_dir, er_crops_dir):
        d.mkdir(parents=True, exist_ok=True)

    qp_files = sorted(qp_dir.glob("9708_*_qp_4*.pdf"))
    all_warnings: list[str] = []
    total_essays = 0
    sec_counts = {"B": 0, "C": 0}
    ms_hits = 0
    er_hits = 0

    for qp_path in qp_files:
        paper_id = qp_path.stem
        m = re.match(r"^(\d{4})_([msw])(\d{2})_qp_(\d{2})$", paper_id)
        if not m:
            all_warnings.append(f"Unexpected QP filename: {qp_path.name}")
            continue
        subject, sess, yy, variant = m.groups()
        year = 2000 + int(yy)
        series = f"{SERIES_MAP[sess]}{year}"

        ms_path = ms_dir / f"{subject}_{sess}{yy}_ms_{variant}.pdf"
        er_path = er_dir / f"{subject}_{sess}{yy}_er.pdf"

        essays, warns = _extract_qp_p4_essays(qp_path)
        all_warnings.extend(warns)

        ms_map = _extract_ms_p4_segments(ms_path) if ms_path.is_file() else {}
        if not ms_path.is_file():
            all_warnings.append(f"{paper_id}: MS file missing ({ms_path.name})")
        er_map = _extract_er_p4_segments(er_path, subject, variant) if er_path.is_file() else {}

        qp_doc = pymupdf.open(qp_path)
        ms_doc = pymupdf.open(ms_path) if ms_path.is_file() else None
        er_doc = pymupdf.open(er_path) if er_path.is_file() else None
        try:
            for e in essays:
                q_num = e["q_num"]
                section = e["section"]
                marks = e["marks"]
                qid = f"{paper_id}_q{q_num:02d}"

                _render_stitched_png(qp_doc, e["segs"], q_crops_dir / f"{qid}.png", dpi=250)

                ms_segs = ms_map.get(q_num, [])
                if ms_doc and ms_segs:
                    _render_stitched_png(ms_doc, ms_segs, ms_crops_dir / f"{qid}.png", dpi=250)
                    ms_hits += 1
                else:
                    all_warnings.append(f"{qid}: MS slice not found")

                er_segs = er_map.get(q_num, [])
                if er_doc and er_segs:
                    _render_stitched_png(er_doc, er_segs, er_crops_dir / f"{qid}.png", dpi=250)
                    er_hits += 1

                meta = {
                    "id": qid,
                    "qid": qid,
                    "q_num": q_num,
                    "domain": domain,
                    "year": year,
                    "series": series,
                    "paper": variant,
                    "format_type": "structured",
                    "section": section,
                    "marks": marks,
                    "primary_syllabus": "",
                    "secondary_syllabus": [],
                    "syllabus": [],
                    "format": [],
                    "vec": {},
                    "vec_ver": 1,
                    "q_crops": e["segs"],
                    "ms_crops": ms_segs,
                    "er_crops": er_segs,
                }
                yaml_str = yaml.safe_dump(
                    meta, sort_keys=False, allow_unicode=True, default_flow_style=False
                ).strip()
                body = f"![{qid}.png](../assets/q_crops/{qid}.png)"
                (bank_dir / f"{qid}.md").write_text(f"---\n{yaml_str}\n---\n\n{body}\n", encoding="utf-8")

                total_essays += 1
                if section in sec_counts:
                    sec_counts[section] += 1
        finally:
            qp_doc.close()
            if ms_doc:
                ms_doc.close()
            if er_doc:
                er_doc.close()

    return {
        "domain": domain,
        "papers": len(qp_files),
        "total_parts": total_essays,
        "sections": sec_counts,
        "marks": {20: total_essays} if total_essays else {},
        "ms_hits": ms_hits,
        "er_hits": er_hits,
        "warnings": all_warnings,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Crop CAIE 9708 P2/P4 Section B & C essays.")
    parser.add_argument("--domain", default=DEFAULT_DOMAIN)
    parser.add_argument("--paper", type=int, choices=[2, 4], default=None)
    args = parser.parse_args()
    paper = args.paper if args.paper is not None else (4 if args.domain.endswith("_p4") else 2)
    res = process_domain_p4(args.domain) if paper == 4 else process_domain(args.domain)
    print(
        f"[CROP_9708_ESSAYS] {res['domain']}: papers={res['papers']} total={res['total_parts']} "
        f"sections={res['sections']} marks={res['marks']} "
        f"ms={res['ms_hits']}/{res['total_parts']} er={res['er_hits']}/{res['total_parts']} "
        f"warnings={len(res['warnings'])}"
    )
    for w in res["warnings"][:30]:
        print("  WARN:", w)
    if len(res["warnings"]) > 30:
        print(f"  ... ({len(res['warnings']) - 30} more warnings)")


if __name__ == "__main__":
    main()
