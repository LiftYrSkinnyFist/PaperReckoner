"""Deterministic multi-page QP, MS, and ER cropper for CAIE structured papers (P2 & P4)."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import fitz  # PyMuPDF
import yaml
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT / "domains"
STRUCTURED_DOMAINS = ["caie_9702_p2", "caie_9702_p4", "caie_9702_p5", "caie_9701_p2", "caie_9701_p4", "caie_9701_p5"]

SKIP_QP_MARKERS = (
    "BLANK PAGE",
    "Additional Page",
    "The Periodic Table of Elements",
    "Important values, constants",
    "Data Booklet",
)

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
)


def _decode_if_shifted(txt: str) -> str:
    if any(1 <= ord(c) <= 31 for c in txt):
        return "".join(chr(ord(c) + 29) if 1 <= ord(c) <= 97 else c for c in txt)
    return txt


def _ensure_schema(dom_dir: Path, domain: str) -> None:
    sch_path = dom_dir / "schema.json"
    if sch_path.is_file():
        return
    payload = {
        "domain": domain,
        "format_type": "structured",
        "skip_syllabus": True,
        "vec_ver": 1,
        "axes": [],
    }
    sch_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


_OCR_SINGLETON = None


def _get_ocr():
    global _OCR_SINGLETON
    if _OCR_SINGLETON is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR_SINGLETON = RapidOCR()
    return _OCR_SINGLETON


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
    if tot_chars == 0:
        return False
    return (alln_chars / tot_chars) >= 0.25


def _is_skip_qp_page(page: fitz.Page, page_idx: int) -> bool:
    if page_idx == 0:
        return True
    if _page_has_allandnone(page):
        # Skip blank pages (no content between y=110 and h-70)
        h = float(page.rect.height)
        rm = page.rotation_matrix
        has_body = False
        for b in page.get_text("dict")["blocks"]:
            if b["type"] != 0:
                continue
            for ln in b["lines"]:
                lr = fitz.Rect(ln["bbox"]) * rm
                if 110.0 <= lr.y0 <= h - 70.0 and "".join(s["text"] for s in ln["spans"]).strip():
                    has_body = True
                    break
            if has_body:
                break
        if not has_body and not page.get_drawings() and not page.get_images():
            return True
        return False
    txt = _decode_if_shifted(page.get_text("text"))
    if any(m in txt for m in SKIP_QP_MARKERS):
        return True
    if ("Data" in txt and "Formulae" in txt and "Question" not in txt and page_idx <= 2):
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
    dpi: int = 200,
    hide_rect: list[float] | None = None,
) -> None:
    """Render 1+ [page, x0, y0, x1, y1] slices at 200 DPI and stitch vertically with 1px divider."""
    imgs: list[Image.Image] = []
    for p_idx, x0, y0, x1, y1 in rects:
        pm = doc[int(p_idx)].get_pixmap(clip=fitz.Rect(x0, y0, x1, y1), dpi=dpi, alpha=False)
        im = Image.frombytes("RGB", [pm.width, pm.height], pm.samples)
        if hide_rect and len(hide_rect) >= 5 and int(hide_rect[0]) == int(p_idx):
            _, hx0, hy0, hx1, hy1 = [float(v) for v in hide_rect[:5]]
            sx = pm.width / max(1e-6, (x1 - x0))
            sy = pm.height / max(1e-6, (y1 - y0))
            px0 = max(0, int((hx0 - x0) * sx))
            py0 = max(0, int((hy0 - y0) * sy))
            px1 = min(pm.width, int((hx1 - x0) * sx) + 1)
            py1 = min(pm.height, int((hy1 - y0) * sy) + 1)
            if px1 > px0 and py1 > py0:
                ImageDraw.Draw(im).rectangle([px0, py0, px1, py1], fill=(255, 255, 255))
        imgs.append(im)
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


def _extract_qp_crops(qp_path: Path, max_q: int = 99) -> dict[int, list[list[float]]]:
    """Return {q_num: [[page, x0, y0, x1, y1], ...]} for a structured QP PDF."""
    doc = fitz.open(qp_path)
    valid_pages = [i for i in range(len(doc)) if not _is_skip_qp_page(doc[i], i)]
    if not valid_pages:
        doc.close()
        return {}

    pw = float(doc[valid_pages[0]].rect.width)
    x_left, x_right = 48.0, round(pw - 48.0, 2)

    anchors: list[tuple[int, int, float]] = []  # (qnum, valid_pos, y0)
    expected = 1
    is_scrambled = any(_page_has_allandnone(doc[p_idx]) for p_idx in valid_pages[:3])
    for pos, p_idx in enumerate(valid_pages):
        pg = doc[p_idx]
        h = float(pg.rect.height)
        rm = pg.rotation_matrix
        cands: list[tuple[int, float]] = []
        if len(pg.get_text("text").strip()) == 0 and len(pg.get_images()) > 0:
            # Image-only page (e.g. scanned/rasterized Q1 or Q2 start page)
            if expected == 1 and pos == 0:
                anchors.append((1, pos, 58.0))
                expected = 2
            elif expected == 2 and pos >= 2 and expected <= max_q:
                if max_q == 2 and p_idx == 4:
                    anchors.append((2, pos, 58.0))
                    expected = 3
                else:
                    clip = fitz.Rect(48.0, 45.0, min(pw - 48.0, 260.0), 120.0)
                    pm = pg.get_pixmap(clip=clip, dpi=150, alpha=False)
                    from PIL import Image
                    import numpy as np
                    ocr = _get_ocr()
                    res, _ = ocr(np.array(Image.frombytes("RGB", [pm.width, pm.height], pm.samples)))
                    top_txt = " ".join(str(item[1]) for item in (res or []))
                    if re.search(r"(?:^|\s)2\s|A\s+student\s+investigates|A\s+student\s+plans", top_txt, re.I):
                        anchors.append((2, pos, 58.0))
                        expected = 3
        elif is_scrambled or _page_has_allandnone(pg):
            # AllAndNone PDFs preserve exact bbox of left-margin question numbers (x0 ~ 72.4, width 4.5..22pt)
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
            for qn, y0 in cands:
                anchors.append((qn, pos, y0))
        else:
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
                    is_bold = any((s.get("flags", 0) & 16) != 0 or "Bold" in s.get("font", "") for s in ln["spans"])
                    if is_bold:
                        cands.append((int(m_q.group(1)), float(lr.y0)))
            cands.sort(key=lambda c: c[1])
            for qn, y0 in cands:
                if expected <= qn <= min(max_q, expected + 2):
                    anchors.append((qn, pos, y0))
                    expected = qn + 1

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
    return q_map


def _extract_ms_crops(ms_path: Path) -> dict[int, list[list[float]]]:
    """Return {q_num: [[page, x0, y0, x1, y1], ...]} for a CAIE Mark Scheme PDF."""
    if not ms_path.is_file():
        return {}
    doc = fitz.open(ms_path)

    # Locate first page of the Question/Answer marking table
    table_pages: list[tuple[int, float]] = []  # (page_idx, table_y_top)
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

    anchors: list[tuple[int, int, float]] = []  # (qnum, table_pos, y0)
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
            if expected <= qn <= expected + 2:
                anchors.append((qn, pos, y0))
                expected = qn + 1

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


def _extract_er_crops(er_path: Path, subject: str, paper_digit: str) -> dict[tuple[str, int], list[list[float]]]:
    """Return {(variant, qnum): [[page, x0, y0, x1, y1], ...]} for Paper 2 or Paper 4 variants."""
    if not er_path.is_file():
        return {}
    doc = fitz.open(er_path)
    valid_vars = {f"{paper_digit}1", f"{paper_digit}2", f"{paper_digit}3", f"{paper_digit}4"}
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


def process_domain(domain: str, *, pilot_papers: list[str] | None = None) -> dict:
    dom_dir = DOMAINS_DIR / domain
    _ensure_schema(dom_dir, domain)
    parts = domain.split("_")
    subject = parts[1]
    paper_digit = parts[2][1]  # '2' or '4'

    qp_dir = dom_dir / "raw" / "qp"
    ms_dir = dom_dir / "raw" / "ms"
    er_dir = dom_dir / "raw" / "er"
    bank_dir = dom_dir / "bank"
    q_crops_dir = dom_dir / "assets" / "q_crops"
    ms_crops_dir = dom_dir / "assets" / "ms_crops"
    er_crops_dir = dom_dir / "assets" / "er_crops"

    er_cache: dict[str, dict[tuple[str, int], list[list[float]]]] = {}
    qp_files = sorted(qp_dir.glob("*.pdf"))
    if pilot_papers:
        qp_files = [p for p in qp_files if p.stem in pilot_papers]

    total_q = 0
    ms_matched = 0
    er_matched = 0
    skipped_papers: list[str] = []

    for qp_path in qp_files:
        paper_id = qp_path.stem
        m_id = re.match(rf"^{re.escape(subject)}_([msw])(\d{{2}})_qp_(\d{{2}})$", paper_id)
        if not m_id:
            continue
        series, yy, variant = m_id.group(1), m_id.group(2), m_id.group(3)
        year = 2000 + int(yy)

        max_q = 2 if paper_digit == "5" else 99
        q_map = _extract_qp_crops(qp_path, max_q=max_q)
        if not q_map:
            skipped_papers.append(paper_id)
            continue

        ms_path = ms_dir / f"{subject}_{series}{yy}_ms_{variant}.pdf"
        ms_map = _extract_ms_crops(ms_path)

        er_fn = f"{subject}_{series}{yy}_er.pdf"
        if er_fn not in er_cache:
            er_cache[er_fn] = _extract_er_crops(er_dir / er_fn, subject, paper_digit)
        er_map = er_cache[er_fn]

        qp_doc = fitz.open(qp_path)
        ms_doc = fitz.open(ms_path) if ms_path.is_file() else None
        er_doc = fitz.open(er_dir / er_fn) if (er_dir / er_fn).is_file() else None

        try:
            for qn, q_segs in sorted(q_map.items()):
                qid = f"{paper_id}_q{qn:02d}"
                total_q += 1
                _render_stitched_png(qp_doc, q_segs, q_crops_dir / f"{qid}.png", dpi=200)

                ms_segs = ms_map.get(qn)
                if ms_segs and ms_doc is not None:
                    ms_matched += 1
                    _render_stitched_png(ms_doc, ms_segs, ms_crops_dir / f"{qid}.png", dpi=200)

                er_segs = er_map.get((variant, qn))
                if er_segs and er_doc is not None:
                    er_matched += 1
                    _render_stitched_png(er_doc, er_segs, er_crops_dir / f"{qid}.png", dpi=200)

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
        "ms_matched": ms_matched,
        "er_matched": er_matched,
        "skipped": skipped_papers,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Multi-page structured QP/MS/ER cropper.")
    parser.add_argument("--domain", default="all", help="Domain name or 'all'")
    parser.add_argument("--papers", nargs="*", help="Optional paper IDs for pilot run")
    args = parser.parse_args()
    targets = STRUCTURED_DOMAINS if args.domain == "all" else [args.domain]
    for dom in targets:
        res = process_domain(dom, pilot_papers=args.papers)
        print(
            f"[STRUCT] {res['domain']}: papers={res['papers']} questions={res['total_q']} "
            f"ms_matched={res['ms_matched']} er_matched={res['er_matched']} skipped={res['skipped']}"
        )


if __name__ == "__main__":
    main()
