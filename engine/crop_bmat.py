"""
Crop and ingest BMAT Section 2 (2009-2022 + Specimen) from domains/_esat_raw/bmat/
into esat_math, esat_physics, and esat_chemistry (skipping Biology).
"""

import difflib
import re
from pathlib import Path

import pymupdf
import yaml

ROOT_DIR = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT_DIR / "domains"
BMAT_DIR = DOMAINS_DIR / "_esat_raw" / "bmat"

DPI = 250
ZOOM = DPI / 72.0

SUBJECT_BY_MOD = {
    0: None,             # Biology -> SKIP
    1: "esat_chemistry", # Q2, 6, 10, 14, 18, 22, 26
    2: "esat_physics",   # Q3, 7, 11, 15, 19, 23, 27
    3: "esat_math",      # Q4, 8, 12, 16, 20, 24
}

FOOTER_MARKERS = (
    "© UCLES",
    "© Cambridge",
    "[Turn over",
    "BLANK PAGE",
    "END OF SECTION 2",
    "END OF TEST",
    "BMAT Section 2",
)


def _decode_if_shifted(txt: str) -> str:
    if any(1 <= ord(c) <= 31 for c in txt) and txt.count(" ") < max(2, len(txt) * 0.05):
        return "".join(chr(ord(c) + 29) if 1 <= ord(c) <= 97 else c for c in txt)
    return txt


def parse_answer_key(ak_path: Path) -> dict[int, str]:
    doc = pymupdf.open(ak_path)
    txt = "\n".join(p.get_text("text") or "" for p in doc)
    doc.close()
    # Strictly match [A-H] so BMAT_2021 score-conversion numbers (e.g. 27 9) are ignored
    pairs = re.findall(r"(?:^|\n)\s*Q?(\d{1,2})\s+([A-H])\b", txt)
    ans_map: dict[int, str] = {}
    for q, a in pairs:
        qi = int(q)
        if 1 <= qi <= 27 and qi not in ans_map:
            ans_map[qi] = a
    assert len(ans_map) == 27, f"Expected 27 answers in {ak_path.name}, got {len(ans_map)}"
    return ans_map


def is_blank_or_cover(page: pymupdf.Page, p_idx: int) -> bool:
    if p_idx == 0:
        return True
    txt = _decode_if_shifted(page.get_text("text") or "").strip()
    if len(txt) < 30 or "BLANK PAGE" in txt.upper():
        return True
    return False


def find_question_anchors(doc: pymupdf.Document) -> dict[int, tuple[int, pymupdf.Rect]]:
    anchors: dict[int, tuple[int, pymupdf.Rect]] = {}
    next_q = 1
    for p_idx, page in enumerate(doc):
        if is_blank_or_cover(page, p_idx):
            continue
        cands = []
        for blk in page.get_text("dict").get("blocks", []):
            if blk.get("type") != 0:
                continue
            for ln in blk.get("lines", []):
                for sp in ln.get("spans", []):
                    st = sp.get("text", "").strip()
                    x0, y0, x1, y1 = sp["bbox"]
                    if 35 <= x0 <= 78 and 30 <= y0 <= 785 and "Bold" in sp.get("font", "") and re.fullmatch(r"\d{1,2}", st):
                        cands.append((y0, x0, int(st), pymupdf.Rect(x0, y0, x1, y1)))
        cands.sort(key=lambda t: (t[0], t[1]))
        for y0, x0, qnum, rect in cands:
            if qnum == next_q and qnum <= 27:
                anchors[qnum] = (p_idx, rect)
                next_q += 1
                if next_q > 27:
                    break
        if next_q > 27:
            break
    assert len(anchors) == 27, f"Expected 27 anchors, found {len(anchors)} (stopped at Q{next_q})"
    return anchors


def page_content_bottom(page: pymupdf.Page, min_y: float) -> float:
    max_y = min_y + 45.0
    for b in page.get_text("blocks"):
        x0, y0, x1, y1, txt, _, btype = b
        if y0 >= 780 or y1 <= min_y:
            continue
        s = _decode_if_shifted(txt or "").strip() if btype == 0 else ""
        if s and any(m.lower() in s.lower() for m in FOOTER_MARKERS):
            continue
        if y1 > max_y and y1 < 785:
            max_y = y1
    for d in page.get_drawings():
        r = d.get("rect")
        if r and r.y0 > min_y and r.y1 < 780 and r.height < 600:
            if r.y1 > max_y:
                max_y = r.y1
    return min(780.0, max_y + 8.0)


def compute_x_left_and_hide(
    page: pymupdf.Page, q_rect: pymupdf.Rect, y_top: float, y_bottom: float
) -> tuple[float, pymupdf.Rect | None]:
    """
    Exclude question-number anchor from crop. If wide diagrams/options protrude
    left of anchor_x1 + 4, keep content_x0 and return q_rect to whiteout.
    """
    anchor_x1 = q_rect.x1
    ay0, ay1 = q_rect.y0 - 3.0, q_rect.y1 + 3.0
    scan_rect = pymupdf.Rect(30.0, y_top, 560.0, y_bottom)

    stem_x0: float | None = None
    content_x0: float | None = None

    for w in page.get_text("words", clip=scan_rect):
        wx0, wy0, wx1, wy1 = w[:4]
        if wx1 <= anchor_x1 + 3.0 and wy1 >= ay0 and wy0 <= ay1:
            continue
        if wx0 <= anchor_x1 + 3.0 and re.fullmatch(r"\d{1,2}", w[4]):
            continue
        if wy1 >= ay0 and wy0 <= ay1 and wx0 > anchor_x1 + 1.0:
            if stem_x0 is None or wx0 < stem_x0:
                stem_x0 = wx0
        if content_x0 is None or wx0 < content_x0:
            content_x0 = wx0

    for b in page.get_text("blocks", clip=scan_rect):
        if b[6] == 1:
            if content_x0 is None or b[0] < content_x0:
                content_x0 = b[0]

    for d in page.get_drawings():
        r = d.get("rect")
        if not r or r.y1 <= y_top or r.y0 >= y_bottom or r.x1 <= 30.0 or r.x0 >= 560.0:
            continue
        if r.height > 600:
            continue
        if r.x1 <= anchor_x1 + 3.0 and r.y1 >= ay0 and r.y0 <= ay1:
            continue
        if r.x0 >= 30.0:
            if content_x0 is None or r.x0 < content_x0:
                content_x0 = r.x0

    if stem_x0 is None:
        stem_x0 = anchor_x1 + 12.0
    if content_x0 is None:
        content_x0 = stem_x0

    if content_x0 >= anchor_x1 + 4.0:
        x_left = round(max(anchor_x1 + 4.0, min(stem_x0, content_x0) - 2.0), 2)
        return x_left, None

    x_left = round(max(30.0, content_x0 - 2.0), 2)
    hide_rect = pymupdf.Rect(q_rect.x0 - 2.0, q_rect.y0 - 2.0, q_rect.x1 + 2.0, q_rect.y1 + 2.0)
    return x_left, hide_rect


def detect_choices_count(doc: pymupdf.Document, crop_segs: list[tuple[int, pymupdf.Rect]], answer: str) -> int:
    max_ord = ord(answer) - ord("A") + 1
    for p_idx, rect in crop_segs:
        for w in doc[p_idx].get_text("words", clip=rect):
            txt = _decode_if_shifted(w[4])
            if re.fullmatch(r"[A-H]", txt):
                if w[0] < 105 or w[1] > rect.y0 + 25:
                    max_ord = max(max_ord, ord(txt) - ord("A") + 1)
    return max(4, min(8, max_ord))


def extract_stem_norm(doc: pymupdf.Document, crop_segs: list[tuple[int, pymupdf.Rect]]) -> str:
    parts = [_decode_if_shifted(doc[p].get_text("text", clip=r) or "") for p, r in crop_segs]
    full = re.sub(r"^\s*\d{1,2}\s+", "", "\n".join(parts))
    before_a = re.split(r"(?m)^A(?:\s+|$)", full, maxsplit=1)[0]
    return re.sub(r"[^a-z]+", " ", before_a.lower()).strip()[:260]


def render_stitched_png(
    doc: pymupdf.Document,
    crop_segs: list[tuple[int, pymupdf.Rect]],
    out_png: Path,
    hide_rect: pymupdf.Rect | None = None,
) -> None:
    pixes = []
    for idx, (p_idx, rect) in enumerate(crop_segs):
        px = doc[p_idx].get_pixmap(matrix=pymupdf.Matrix(ZOOM, ZOOM), clip=rect, alpha=False)
        px.set_origin(0, 0)
        if idx == 0 and hide_rect is not None:
            ix0 = max(0, int((hide_rect.x0 - rect.x0) * ZOOM))
            iy0 = max(0, int((hide_rect.y0 - rect.y0) * ZOOM))
            ix1 = min(px.width, int((hide_rect.x1 - rect.x0) * ZOOM) + 1)
            iy1 = min(px.height, int((hide_rect.y1 - rect.y0) * ZOOM) + 1)
            if ix1 > ix0 and iy1 > iy0:
                px.set_rect(pymupdf.IRect(ix0, iy0, ix1, iy1), (255, 255, 255))
        pixes.append(px)

    if len(pixes) == 1:
        pixes[0].save(str(out_png))
        return

    width = max(px.width for px in pixes)
    height = sum(px.height for px in pixes)
    out = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), False)
    out.set_rect(out.irect, (255, 255, 255))
    y_off = 0
    for px in pixes:
        out.copy(px, pymupdf.IRect(0, y_off, px.width, y_off + px.height))
        y_off += px.height
    out.save(str(out_png))


def load_existing_stems() -> dict[str, list[tuple[str, str, Path]]]:
    """Load normalized stems of existing non-BMAT questions per domain for dedup."""
    stems: dict[str, list[tuple[str, str, Path]]] = {
        "esat_math": [],
        "esat_physics": [],
        "esat_chemistry": [],
    }
    open_docs: dict[Path, pymupdf.Document] = {}
    try:
        for dom in stems:
            dom_dir = DOMAINS_DIR / dom
            for md in sorted((dom_dir / "bank").glob("*.md")):
                if md.stem.startswith("bmat_"):
                    continue
                m = re.match(r"^---\r?\n(.*?)\r?\n---", md.read_text(encoding="utf-8"), re.DOTALL)
                if not m:
                    continue
                meta = yaml.safe_load(m.group(1)) or {}
                parts = []
                for seg in meta.get("crop") or []:
                    pdf_p = (dom_dir / seg["file"]).resolve()
                    if pdf_p not in open_docs and pdf_p.is_file():
                        open_docs[pdf_p] = pymupdf.open(pdf_p)
                    if pdf_p in open_docs:
                        t = open_docs[pdf_p][int(seg["page"])].get_text("text", clip=pymupdf.Rect(seg["rect"])) or ""
                        parts.append(_decode_if_shifted(t))
                full = "\n".join(parts)
                before_a = re.split(r"(?m)^A(?:\s+|$)", full, maxsplit=1)[0]
                norm = re.sub(r"[^a-z]+", " ", before_a.lower()).strip()[:260]
                if len(norm) >= 25:
                    stems[dom].append((meta["id"], norm, md))
    finally:
        for d in open_docs.values():
            d.close()
    return stems


def write_bank_md(md_path: Path, meta: dict, body: str) -> None:
    yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    md_path.write_text(f"---\n{yaml_str}\n---\n\n{body.strip()}\n", encoding="utf-8")


def main() -> None:
    existing_stems = load_existing_stems()
    papers: list[tuple[str | int, Path, Path]] = []
    for y in range(2009, 2023):
        qp = BMAT_DIR / f"BMAT_{y}_Section_2_Question_Paper.pdf"
        ak = BMAT_DIR / (
            "BMAT_2022_Section_2_Question_Key.pdf" if y == 2022 else f"BMAT_{y}_Section_2_Answer_Key.pdf"
        )
        papers.append((y, qp, ak))
    papers.append((
        "specimen",
        BMAT_DIR / "BMAT_Specimen_Section_2_Question_Paper.pdf",
        BMAT_DIR / "BMAT_Specimen_Section_2_Answer_Key.pdf",
    ))

    stats = {
        "esat_math": {"added": 0, "dedup": 0, "choices": {}},
        "esat_physics": {"added": 0, "dedup": 0, "choices": {}},
        "esat_chemistry": {"added": 0, "dedup": 0, "choices": {}},
        "skipped_bio": 0,
    }

    for year_val, qp_path, ak_path in papers:
        ans_map = parse_answer_key(ak_path)
        doc = pymupdf.open(qp_path)
        anchors = find_question_anchors(doc)
        rel_pdf = f"../_esat_raw/bmat/{qp_path.name}"
        y_tag = str(year_val)

        for qnum in range(1, 28):
            dom = SUBJECT_BY_MOD[(qnum - 1) % 4]
            if dom is None:
                stats["skipped_bio"] += 1
                continue

            p_idx, q_rect = anchors[qnum]
            x1 = 560.0
            y0 = max(28.0, q_rect.y0 - 4.0)

            crop_segs: list[tuple[int, pymupdf.Rect]] = []
            if qnum < 27:
                np_idx, nq_rect = anchors[qnum + 1]
            else:
                np_idx, nq_rect = p_idx + 1, None

            if np_idx == p_idx and nq_rect is not None:
                y1 = max(y0 + 30.0, nq_rect.y0 - 6.0)
                x_left, hide_rect = compute_x_left_and_hide(doc[p_idx], q_rect, y0, y1)
                crop_segs.append((p_idx, pymupdf.Rect(x_left, y0, x1, y1)))
            else:
                y1 = page_content_bottom(doc[p_idx], y0)
                x_left, hide_rect = compute_x_left_and_hide(doc[p_idx], q_rect, y0, y1)
                crop_segs.append((p_idx, pymupdf.Rect(x_left, y0, x1, y1)))
                if qnum < 27 and np_idx > p_idx and nq_rect is not None and nq_rect.y0 > 85.0:
                    if not is_blank_or_cover(doc[np_idx], np_idx):
                        top_txt = _decode_if_shifted(
                            doc[np_idx].get_text("text", clip=pymupdf.Rect(x_left, 35.0, x1, nq_rect.y0 - 6.0)) or ""
                        ).strip()
                        if len(top_txt) > 10:
                            crop_segs.append((np_idx, pymupdf.Rect(x_left, 35.0, x1, nq_rect.y0 - 6.0)))

            ans = ans_map[qnum]
            choices_count = detect_choices_count(doc, crop_segs, ans)
            stem_norm = extract_stem_norm(doc, crop_segs)
            qid = f"bmat_{y_tag}_q{qnum:02d}"

            # Check dedup against existing NSAA/ENGAA questions in this domain
            dup_match = None
            if len(stem_norm) >= 25:
                best_r = 0.0
                for cand_qid, cand_stem, cand_md in existing_stems[dom]:
                    r = difflib.SequenceMatcher(None, stem_norm, cand_stem).ratio()
                    if r > best_r:
                        best_r = r
                        dup_match = (cand_qid, cand_md, best_r)
            if dup_match and dup_match[2] >= 0.88:
                cand_qid, cand_md, _ = dup_match
                raw_md = cand_md.read_text(encoding="utf-8")
                m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", raw_md, re.DOTALL)
                if m:
                    c_meta = yaml.safe_load(m.group(1))
                    also = c_meta.get("also_in") or []
                    if qid not in also:
                        also.append(qid)
                    c_meta["also_in"] = also
                    write_bank_md(cand_md, c_meta, m.group(2))
                    stats[dom]["dedup"] += 1
                    continue

            dom_dir = DOMAINS_DIR / dom
            out_png = dom_dir / "assets" / "q_crops" / f"{qid}.png"
            out_md = dom_dir / "bank" / f"{qid}.md"
            render_stitched_png(doc, crop_segs, out_png, hide_rect=hide_rect)

            meta = {
                "id": qid,
                "domain": dom,
                "series": "bmat_s2",
                "year": year_val,
                "choices_count": choices_count,
                "answer": ans,
                "out_of_spec": False,
                "syllabus": [],
                "crop": [
                    {
                        "file": rel_pdf,
                        "page": seg_p,
                        "rect": [round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2)],
                    }
                    for seg_p, r in crop_segs
                ],
            }
            write_bank_md(out_md, meta, f"![{qid}.png](../assets/q_crops/{qid}.png)")
            stats[dom]["added"] += 1
            stats[dom]["choices"][choices_count] = stats[dom]["choices"].get(choices_count, 0) + 1

        doc.close()
        print(f"[OK] BMAT {y_tag}")

    print("\n=== CROP_BMAT SUMMARY ===")
    print(f"Skipped Biology: {stats['skipped_bio']}")
    for dom in ("esat_math", "esat_physics", "esat_chemistry"):
        s = stats[dom]
        print(f"{dom}: added={s['added']}, deduplicated={s['dedup']}, choices={dict(sorted(s['choices'].items()))}")


if __name__ == "__main__":
    main()
