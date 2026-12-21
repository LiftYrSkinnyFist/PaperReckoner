"""
Crop and ingest all 2016-2023 + early-specimen TMUA Paper 1 & Paper 2
Question Papers, Worked Answers, and Answer Keys from domains/tmua/raw/
into domains/tmua/bank/ and domains/tmua/assets/{q_crops,er_crops}/.
"""

import argparse
import re
from pathlib import Path

import pymupdf
import yaml
from PIL import Image

ROOT_DIR = Path(__file__).resolve().parent.parent
DOMAIN_DIR = ROOT_DIR / "domains" / "tmua"
RAW_DIR = DOMAIN_DIR / "raw"
PAPERS_DIR = RAW_DIR / "papers"
BANK_DIR = DOMAIN_DIR / "bank"
QCROPS_DIR = DOMAIN_DIR / "assets" / "q_crops"
ERCROPS_DIR = DOMAIN_DIR / "assets" / "er_crops"

DPI = 250
ZOOM = DPI / 72.0

FOOTER_MARKERS = (
    "© UCLES",
    "© Cambridge",
    "© UAT-UK",
    "[Turn over",
    "END OF TEST",
    "BLANK PAGE",
)


def parse_answer_keys(ak_path: Path) -> tuple[dict[int, str], dict[int, str]]:
    """
    Parse a TMUA answer-keys PDF into (p1_map, p2_map), each mapping 1..20 -> 'A'..'H'.
    Supports both side-by-side 2-column tables (2016, 2017, specimen) and
    top-to-bottom sequential tables (2018-2023).
    """
    doc = pymupdf.open(ak_path)
    page = doc[0]
    pw = float(page.rect.width)
    words = page.get_text("words")
    doc.close()

    # Check if side-by-side: look for '1'..'20' on both left half and right half
    left_nums = [w for w in words if w[0] < pw * 0.5 and re.fullmatch(r"\d{1,2}", w[4]) and 1 <= int(w[4]) <= 20]
    right_nums = [w for w in words if w[0] >= pw * 0.5 and re.fullmatch(r"\d{1,2}", w[4]) and 1 <= int(w[4]) <= 20]

    p1: dict[int, str] = {}
    p2: dict[int, str] = {}

    if len(left_nums) >= 18 and len(right_nums) >= 18:
        # Side-by-side columns: pair each qnum word with the nearest [A-H] word on same y row & same half
        for half_words, target in (
            ([w for w in words if w[0] < pw * 0.5], p1),
            ([w for w in words if w[0] >= pw * 0.5], p2),
        ):
            nums = [w for w in half_words if re.fullmatch(r"\d{1,2}", w[4]) and 1 <= int(w[4]) <= 20]
            lets = [w for w in half_words if re.fullmatch(r"[A-H]", w[4])]
            for nw in nums:
                qn = int(nw[4])
                ny = 0.5 * (nw[1] + nw[3])
                # Find letter on same row (|dy| < 8) to the right of nw
                cands = [lw for lw in lets if lw[0] > nw[0] and abs(0.5 * (lw[1] + lw[3]) - ny) < 8.0]
                if cands:
                    cands.sort(key=lambda lw: lw[0])
                    target[qn] = cands[0][4]
    else:
        # Sequential: sort all words top-to-bottom, left-to-right, and extract (qnum, letter) pairs
        sorted_w = sorted(words, key=lambda w: (round(w[1] / 4.0), w[0]))
        pairs: list[tuple[int, str]] = []
        i = 0
        while i < len(sorted_w):
            w = sorted_w[i]
            if re.fullmatch(r"\d{1,2}", w[4]) and 1 <= int(w[4]) <= 20:
                qn = int(w[4])
                ny = 0.5 * (w[1] + w[3])
                # Look ahead a few words on the same row
                for j in range(i + 1, min(i + 5, len(sorted_w))):
                    lw = sorted_w[j]
                    if re.fullmatch(r"[A-H]", lw[4]) and abs(0.5 * (lw[1] + lw[3]) - ny) < 8.0:
                        pairs.append((qn, lw[4]))
                        break
            i += 1
        # Split into first 20 (Paper 1) and second 20 (Paper 2)
        for qn, ans in pairs:
            if qn not in p1 and len(p1) < 20:
                p1[qn] = ans
            elif qn not in p2:
                p2[qn] = ans

    assert len(p1) == 20 and len(p2) == 20, (
        f"{ak_path.name}: expected 20+20 keys, got p1={len(p1)} p2={len(p2)}"
    )
    return p1, p2


def is_blank_or_cover(page: pymupdf.Page, p_idx: int) -> bool:
    if p_idx == 0:
        return True
    txt = (page.get_text("text") or "").strip()
    if len(txt) < 30:
        return True
    if "BLANK PAGE" in txt.upper():
        return True
    return False


def _decode_shifted_qnum(txt: str) -> int | None:
    """Decode shifted CambriaMath digits (0x0372 + d) at the start of a span."""
    s = txt.lstrip("\x03 \t\r\n")
    if not s:
        return None
    digits = []
    for ch in s:
        code = ord(ch)
        if 0x0372 <= code <= 0x037B:
            digits.append(str(code - 0x0372))
        elif ch.isdigit():
            digits.append(ch)
        else:
            break
    if digits:
        val = int("".join(digits))
        if 1 <= val <= 20:
            return val
    return None


def find_qp_anchors(
    doc: pymupdf.Document,
    is_shifted: bool,
    is_specimen: bool,
) -> dict[int, tuple[int, pymupdf.Rect]]:
    """Find exact (page_idx, rect) for questions 1..20 in ascending order."""
    anchors: dict[int, tuple[int, pymupdf.Rect]] = {}
    next_q = 1

    for p_idx, page in enumerate(doc):
        if is_blank_or_cover(page, p_idx):
            continue

        cands: list[tuple[float, float, int | None, pymupdf.Rect]] = []
        if is_shifted:
            d = page.get_text("dict")
            for b in d.get("blocks", []):
                if b.get("type") != 0:
                    continue
                for ln in b.get("lines", []):
                    for sp in ln.get("spans", []):
                        x0, y0, x1, y1 = sp["bbox"]
                        t = sp["text"].strip()
                        if not t:
                            continue
                        font = sp.get("font", "")
                        size = sp.get("size", 0.0)
                        if font.startswith("CambriaMath") and 49.0 <= x0 <= 54.0 and size >= 10.5 and 30.0 <= y0 <= 740.0:
                            q_dec = _decode_shifted_qnum(t)
                            if q_dec is not None:
                                # Cap x1 at 68.0 in case span merged question number + space + stem letter
                                num_rect = pymupdf.Rect(x0, y0, min(x1, 68.0), y1)
                                cands.append((y0, x0, q_dec, num_rect))
        elif is_specimen:
            for w in page.get_text("words"):
                x0, y0, x1, y1, txt = w[:5]
                m = re.fullmatch(r"(\d{1,2})\.", txt)
                if m and 65.0 <= x0 <= 80.0 and 45.0 <= y0 <= 740.0:
                    qnum = int(m.group(1))
                    if 1 <= qnum <= 20:
                        cands.append((y0, x0, qnum, pymupdf.Rect(x0, y0, x1, y1)))
        else:
            for w in page.get_text("words"):
                x0, y0, x1, y1, txt = w[:5]
                if 45.0 <= x0 <= 65.0 and 45.0 <= y0 <= 740.0 and re.fullmatch(r"\d{1,2}", txt):
                    qnum = int(txt)
                    if 1 <= qnum <= 20:
                        cands.append((y0, x0, qnum, pymupdf.Rect(x0, y0, x1, y1)))

        cands.sort(key=lambda item: (item[0], item[1]))
        for y0, x0, qnum, rect in cands:
            if qnum == next_q:
                anchors[next_q] = (p_idx, rect)
                next_q += 1
            if next_q > 20:
                break
        if next_q > 20:
            break

    assert len(anchors) == 20, (
        f"Expected 20 question anchors, found {len(anchors)} (missing from Q{next_q})"
    )
    return anchors


def page_content_bottom(page: pymupdf.Page, min_y: float) -> float:
    """Find bottom y of actual question content above footer."""
    ph = float(page.rect.height)
    footer_y = ph - 62.0  # ~780 on A4
    max_y = min_y + 36.0
    for b in page.get_text("blocks"):
        x0, y0, x1, y1, txt, _, btype = b
        if y0 >= footer_y or y1 <= min_y:
            continue
        s = (txt or "").replace("\x03", "").strip() if btype == 0 else ""
        if btype == 0 and not s:
            continue
        if s and any(m in s for m in FOOTER_MARKERS):
            continue
        if y1 > max_y and y1 < footer_y + 5.0:
            max_y = y1
    for dr in page.get_drawings():
        r = dr["rect"]
        if r.y0 < footer_y and r.y1 > min_y and r.y1 < footer_y and r.height < ph * 0.7:
            if r.y1 > max_y:
                max_y = r.y1
    return min(footer_y, max_y + 8.0)


def compute_x_left_and_hide(
    page: pymupdf.Page,
    q_rect: pymupdf.Rect,
    y0: float,
    y1: float,
) -> tuple[float, list[float] | None]:
    """
    Strip the left-margin question number cleanly.
    If any diagram/text/table protrudes left of q_rect.x1 + 2 below line 1,
    keep wider x_left=36.0 and return hide_rect over q_rect.
    """
    strip_x = q_rect.x1 + 2.0
    protrudes = False

    # Check text blocks below q_rect.y1 + 2
    for b in page.get_text("blocks"):
        bx0, by0, bx1, by1, txt, _, btype = b
        if by1 <= q_rect.y1 + 2.0 or by0 >= y1:
            continue
        s = (txt or "").replace("\x03", "").strip() if btype == 0 else ""
        if btype == 0 and not s:
            continue
        if s and any(m in s for m in FOOTER_MARKERS):
            continue
        if bx0 < strip_x - 1.0:
            protrudes = True
            break

    # Check vector drawings
    if not protrudes:
        for dr in page.get_drawings():
            r = dr["rect"]
            if r.y1 <= q_rect.y1 + 2.0 or r.y0 >= y1:
                continue
            if r.x0 < strip_x - 1.0 and r.width > 4.0 and r.height > 4.0:
                protrudes = True
                break

    if protrudes:
        hide_rect = [
            round(q_rect.x0 - 2.0, 2),
            round(q_rect.y0 - 2.0, 2),
            round(q_rect.x1 + 3.0, 2),
            round(q_rect.y1 + 2.0, 2),
        ]
        return 36.0, hide_rect

    return round(max(45.0, strip_x), 2), None


def detect_choices_count(
    doc: pymupdf.Document,
    crop_segs: list[tuple[int, pymupdf.Rect]],
    ans: str,
    is_shifted: bool,
    wa_doc: pymupdf.Document | None = None,
    wa_segs: list[tuple[int, pymupdf.Rect]] | None = None,
) -> int:
    """Detect option count (4..8), always >= ord(ans) - ord('A') + 1."""
    min_req = max(4, ord(ans) - ord("A") + 1)
    found_letters: set[str] = set()

    if not is_shifted:
        for p_idx, r in crop_segs:
            for w in doc[p_idx].get_text("words", clip=r):
                if re.fullmatch(r"[A-H]", w[4]) and w[0] <= r.x0 + 65.0:
                    found_letters.add(w[4])
    elif wa_doc is not None and wa_segs:
        # Cross-check worked answers for option mentions like "correct answer is E" or "(A)-(H)"
        for p_idx, r in wa_segs:
            txt = wa_doc[p_idx].get_text("text", clip=r) or ""
            for m in re.finditer(r"(?:option|answer(?:\s+is)?|choice)\s+([A-H])\b", txt, re.I):
                found_letters.add(m.group(1).upper())
            for m in re.finditer(r"(?m)^\s*([A-H])\s*[:\.\)]\s", txt):
                found_letters.add(m.group(1))

    if found_letters:
        max_seen = max(ord(c) - ord("A") + 1 for c in found_letters)
        return min(8, max(min_req, max_seen))
    return min(8, max(5, min_req))


def segment_worked_answers(wa_doc: pymupdf.Document) -> dict[int, list[tuple[int, pymupdf.Rect]]]:
    """
    Segment a *-worked-answers.pdf by 'Question 1' .. 'Question 20' headers.
    Skips summary/TOC pages that list >= 5 Question headers on a single page.
    Returns qnum -> list of (page_idx, rect).
    """
    headers: list[tuple[int, int, float]] = []  # (qnum, p_idx, y0)
    seen_q: set[int] = set()
    for p_idx, page in enumerate(wa_doc):
        blocks = sorted(page.get_text("blocks"), key=lambda b: (b[1], b[0]))
        page_hits: list[tuple[int, int, float]] = []
        for b in blocks:
            if b[6] != 0:
                continue
            for ln in b[4].splitlines():
                m = re.match(r"^Question\s+(\d{1,2})\b", ln.strip(), re.I)
                if m:
                    qn = int(m.group(1))
                    if 1 <= qn <= 20:
                        page_hits.append((qn, p_idx, float(b[1])))
                    break
        if len(page_hits) >= 5:
            # Summary / Table of Contents page
            continue
        for qn, pi, y0 in page_hits:
            if qn not in seen_q:
                seen_q.add(qn)
                headers.append((qn, pi, y0))

    assert len(headers) == 20, f"Expected 20 worked-answer headers, found {len(headers)}"
    headers.sort(key=lambda item: (item[1], item[2]))

    result: dict[int, list[tuple[int, pymupdf.Rect]]] = {}
    for idx, (qn, start_p, start_y) in enumerate(headers):
        if idx + 1 < len(headers):
            _, end_p, end_y = headers[idx + 1]
        else:
            end_p, end_y = len(wa_doc) - 1, float(wa_doc[-1].rect.height) - 42.0

        segs: list[tuple[int, pymupdf.Rect]] = []
        for p in range(start_p, end_p + 1):
            page = wa_doc[p]
            pw = float(page.rect.width)
            ph = float(page.rect.height)
            y_top = max(36.0, start_y - 4.0) if p == start_p else 44.0
            y_bot = max(y_top + 20.0, end_y - 6.0) if p == end_p else page_content_bottom(page, y_top)
            if p == end_p and end_y < 52.0:
                # Next question starts at very top of end_p; nothing belongs to previous question on end_p
                continue
            if y_bot - y_top < 15.0:
                continue
            txt_chk = (page.get_text("text", clip=pymupdf.Rect(36.0, y_top, pw - 36.0, y_bot)) or "").strip()
            if len(txt_chk) < 5:
                continue
            segs.append((p, pymupdf.Rect(36.0, round(y_top, 2), round(pw - 36.0, 2), round(y_bot, 2))))
        result[qn] = segs
    return result


def render_stitched_png(
    doc: pymupdf.Document,
    segs: list[tuple[int, pymupdf.Rect]],
    out_path: Path,
    hide_rects: list[list[float] | None] | None = None,
) -> None:
    """Render 1+ PDF clip rects at 250 DPI and stitch vertically into a single lossless PNG."""
    mat = pymupdf.Matrix(ZOOM, ZOOM)
    pixmaps: list[pymupdf.Pixmap] = []
    for i, (p_idx, rect) in enumerate(segs):
        page = doc[p_idx]
        pix = page.get_pixmap(matrix=mat, clip=rect, alpha=False)
        hr = hide_rects[i] if hide_rects and i < len(hide_rects) else None
        if hr:
            # Paint white over hide_rect inside pixmap
            pix.set_origin(0, 0)
            hx0 = max(0, int((hr[0] - rect.x0) * ZOOM))
            hy0 = max(0, int((hr[1] - rect.y0) * ZOOM))
            hx1 = min(pix.width, int((hr[2] - rect.x0) * ZOOM))
            hy1 = min(pix.height, int((hr[3] - rect.y0) * ZOOM))
            if hx1 > hx0 and hy1 > hy0:
                pix.set_rect(pymupdf.IRect(hx0, hy0, hx1, hy1), (255, 255, 255))
        pixmaps.append(pix)

    if len(pixmaps) == 1:
        pixmaps[0].save(str(out_path))
        return

    total_w = max(p.width for p in pixmaps)
    total_h = sum(p.height for p in pixmaps)
    canvas = Image.new("RGB", (total_w, total_h), (255, 255, 255))
    cur_y = 0
    for p in pixmaps:
        im = Image.frombytes("RGB", (p.width, p.height), p.samples)
        canvas.paste(im, (0, cur_y))
        cur_y += p.height
    canvas.save(str(out_path))


def write_bank_md(md_path: Path, meta: dict, qid: str) -> None:
    yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    content = f"---\n{yaml_str}\n---\n\n![{qid}](../assets/q_crops/{qid}.png)\n"
    md_path.write_text(content, encoding="utf-8")


def process_sitting(
    tag: str,
    year: int | str,
    ak_path: Path,
    stats: dict,
    *,
    q_crops_only: bool = False,
) -> None:
    p1_ans, p2_ans = parse_answer_keys(ak_path)
    is_specimen = tag == "early-specimen"

    for paper_num, ans_map in ((1, p1_ans), (2, p2_ans)):
        series = f"paper_{paper_num}"
        if is_specimen:
            qp_name = f"TMUA-early-specimen-paper-{paper_num}.pdf"
            wa_name = f"TMUA-early-specimen-paper-{paper_num}-worked-answers.pdf"
            qid_prefix = f"tmua_specimen_p{paper_num}"
        else:
            qp_name = f"TMUA-{tag}-paper-{paper_num}.pdf"
            wa_name = f"TMUA-{tag}-paper-{paper_num}-worked-answers.pdf"
            qid_prefix = f"tmua_{tag}_p{paper_num}"

        qp_path = PAPERS_DIR / qp_name
        wa_path = PAPERS_DIR / wa_name
        is_shifted = (tag == "2016") or (tag == "2017" and paper_num == 1)

        qp_doc = pymupdf.open(qp_path)
        wa_doc = None if q_crops_only else pymupdf.open(wa_path)

        anchors = find_qp_anchors(qp_doc, is_shifted=is_shifted, is_specimen=is_specimen)
        wa_map = {} if q_crops_only else segment_worked_answers(wa_doc)

        for qnum in range(1, 21):
            p_idx, q_rect = anchors[qnum]
            page = qp_doc[p_idx]
            pw = float(page.rect.width)
            y0 = max(30.0, q_rect.y0 - 4.0)
            x1 = round(pw - 36.0, 2)

            if qnum < 20:
                np_idx, nq_rect = anchors[qnum + 1]
            else:
                np_idx, nq_rect = -1, None

            if np_idx == p_idx and nq_rect is not None:
                y1 = max(y0 + 30.0, nq_rect.y0 - 8.0)
            else:
                y1 = page_content_bottom(page, y0)

            x_left, hide_rect = compute_x_left_and_hide(page, q_rect, y0, y1)
            crop_segs: list[tuple[int, pymupdf.Rect]] = [
                (p_idx, pymupdf.Rect(x_left, round(y0, 2), x1, round(y1, 2)))
            ]
            hide_rects: list[list[float] | None] = [hide_rect]

            # Check if question spills onto next page before next_q
            if qnum < 20 and np_idx > p_idx and nq_rect is not None:
                if nq_rect.y0 > 95.0 and not is_blank_or_cover(qp_doc[np_idx], np_idx):
                    top_clip = pymupdf.Rect(x_left, 48.0, x1, round(nq_rect.y0 - 8.0, 2))
                    top_txt = (qp_doc[np_idx].get_text("text", clip=top_clip) or "").strip()
                    if len(top_txt) > 10:
                        crop_segs.append((np_idx, top_clip))
                        hide_rects.append(None)

            qid = f"{qid_prefix}_q{qnum:02d}"
            q_png = QCROPS_DIR / f"{qid}.png"
            er_png = ERCROPS_DIR / f"{qid}.png"
            md_path = BANK_DIR / f"{qid}.md"

            render_stitched_png(qp_doc, crop_segs, q_png, hide_rects=hide_rects)

            crop_entries = []
            for idx_seg, (sp_idx, sr) in enumerate(crop_segs):
                entry: dict = {
                    "file": f"papers/{qp_name}",
                    "page": sp_idx,
                    "rect": [round(sr.x0, 2), round(sr.y0, 2), round(sr.x1, 2), round(sr.y1, 2)],
                }
                if hide_rects[idx_seg]:
                    entry["hide_rect"] = hide_rects[idx_seg]
                crop_entries.append(entry)

            if q_crops_only and md_path.is_file():
                # Strictly preserve all existing DeepSeek tags & metadata; update ONLY crop
                raw_md = md_path.read_text(encoding="utf-8")
                m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", raw_md, re.DOTALL)
                if not m:
                    raise ValueError(f"Invalid YAML in {md_path}")
                existing_meta = yaml.safe_load(m.group(1)) or {}
                existing_meta["crop"] = crop_entries
                body_rest = m.group(2).lstrip("\r\n")
                yaml_str = yaml.safe_dump(existing_meta, sort_keys=False, allow_unicode=True).strip()
                md_path.write_text(f"---\n{yaml_str}\n---\n\n{body_rest}", encoding="utf-8")
                choices_count = int(existing_meta.get("choices_count", 5))
            else:
                wa_segs = wa_map[qnum]
                ans = ans_map[qnum]
                choices_count = detect_choices_count(
                    qp_doc, crop_segs, ans, is_shifted=is_shifted, wa_doc=wa_doc, wa_segs=wa_segs
                )
                render_stitched_png(wa_doc, wa_segs, er_png)
                er_entries = [
                    {
                        "file": f"papers/{wa_name}",
                        "page": wp_idx,
                        "rect": [round(wr.x0, 2), round(wr.y0, 2), round(wr.x1, 2), round(wr.y1, 2)],
                    }
                    for wp_idx, wr in wa_segs
                ]
                meta = {
                    "id": qid,
                    "domain": "tmua",
                    "series": series,
                    "year": year,
                    "choices_count": choices_count,
                    "answer": ans,
                    "syllabus": [],
                    "crop": crop_entries,
                    "er_crop": er_entries,
                }
                write_bank_md(md_path, meta, qid)

            stats["total"] += 1
            stats["choices"][choices_count] = stats["choices"].get(choices_count, 0) + 1

        qp_doc.close()
        if wa_doc is not None:
            wa_doc.close()
        print(f"[OK] {tag} Paper {paper_num}: 20/20 questions cropped")


def main() -> None:
    parser = argparse.ArgumentParser(description="Crop TMUA question papers and worked answers.")
    parser.add_argument("--sittings", nargs="+", help="Optional sittings to process (e.g. 2016 2017 early-specimen)")
    parser.add_argument("--q-crops-only", action="store_true", help="Only update q_crops PNGs and YAML crop field, preserving all existing tags.")
    args = parser.parse_args()

    BANK_DIR.mkdir(parents=True, exist_ok=True)
    QCROPS_DIR.mkdir(parents=True, exist_ok=True)
    ERCROPS_DIR.mkdir(parents=True, exist_ok=True)

    if not args.q_crops_only and not args.sittings:
        for f in BANK_DIR.glob("*.md"):
            f.unlink()
        for f in QCROPS_DIR.glob("*.png"):
            f.unlink()
        for f in ERCROPS_DIR.glob("*.png"):
            f.unlink()

    stats = {"total": 0, "choices": {}}
    target_sittings = set(args.sittings) if args.sittings else None

    for yr in range(2016, 2024):
        if target_sittings and str(yr) not in target_sittings:
            continue
        ak_path = PAPERS_DIR / f"TMUA-{yr}-answer-keys.pdf"
        process_sitting(str(yr), yr, ak_path, stats, q_crops_only=args.q_crops_only)

    if not target_sittings or "early-specimen" in target_sittings:
        spec_ak = PAPERS_DIR / "TMUA-early-specimen-paper-answer-keys.pdf"
        process_sitting("early-specimen", "specimen", spec_ak, stats, q_crops_only=args.q_crops_only)

    print(f"\n=== CROP_TMUA SUMMARY ===")
    print(f"Total questions: {stats['total']}")
    print(f"choices_count distribution: {dict(sorted(stats['choices'].items()))}")


if __name__ == "__main__":
    main()
