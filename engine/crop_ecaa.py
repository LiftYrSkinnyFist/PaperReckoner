"""
Crop and ingest ECAA Section 1 Mathematics MCQs (2016-2020 + Specimen) from
domains/_esat_raw/ecaa/ into domains/esat_math/.
- 2016-2019: Skip Part A (Problem Solving), crop ONLY Part B (Advanced Mathematics).
- 2020 & Specimen: Crop BOTH Part A (Mathematics) and Part B (Advanced Mathematics).
"""

import difflib
import re
import sys
from collections import Counter
from pathlib import Path

import pymupdf
import yaml

ROOT_DIR = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT_DIR / "domains"
ECAA_DIR = DOMAINS_DIR / "_esat_raw" / "ecaa"
MATH_DIR = DOMAINS_DIR / "esat_math"

sys.path.insert(0, str(ROOT_DIR / "engine"))
import matrix_engine as me

DPI = 250
ZOOM = DPI / 72.0

FOOTER_MARKERS = (
    "© UCLES",
    "© Cambridge",
    "[Turn over",
    "BLANK PAGE",
    "END OF TEST",
)


def parse_ecaa_ak(ak_path: Path) -> dict[int, str]:
    doc = pymupdf.open(ak_path)
    txt = "\n".join(p.get_text("text") or "" for p in doc)
    doc.close()
    pairs = re.findall(r"(?:^|\n|\s)Q?(\d{1,2})\s+([A-H])\b", txt)
    ans_map: dict[int, str] = {}
    for q, a in pairs:
        qi = int(q)
        if 1 <= qi <= 60 and qi not in ans_map:
            ans_map[qi] = a
    assert ans_map, f"Failed to parse AK: {ak_path.name}"
    missing = [i for i in range(1, max(ans_map) + 1) if i not in ans_map]
    assert not missing, f"Missing answers in {ak_path.name}: {missing}"
    return ans_map


def detect_page_parts(doc: pymupdf.Document) -> dict[int, str]:
    page_part: dict[int, str] = {}
    cur = "A"
    for idx, page in enumerate(doc):
        if idx == 0:
            continue
        t = page.get_text("text") or ""
        non_empty = [l.strip() for l in t.splitlines() if l.strip()]
        for s in non_empty[:6]:
            if "..." in s:
                continue
            m = re.match(r"^PART\s+([AB])\b", s, re.I)
            if m:
                cur = m.group(1).upper()
                break
        page_part[idx] = cur
    return page_part


def is_divider_or_blank(page: pymupdf.Page, p_idx: int) -> bool:
    if p_idx == 0:
        return True
    txt = (page.get_text("text") or "").strip()
    if len(txt) < 30 or "BLANK PAGE" in txt.upper():
        return True
    lines = [l.strip() for l in txt.splitlines() if l.strip()]
    has_part = any(re.match(r"^PART\s+[AB]\b", l, re.I) and "..." not in l for l in lines[:5])
    if has_part and not re.search(r"(?m)^[A-H](?:\s+|$)", txt):
        if "MINUTES" in txt.upper() or "THIS PAGE" in txt.upper() or len(lines) < 14:
            return True
    return False


def find_question_anchors(doc: pymupdf.Document, total_qs: int) -> dict[int, tuple[int, pymupdf.Rect]]:
    anchors: dict[int, tuple[int, pymupdf.Rect]] = {}
    next_q = 1
    for p_idx, page in enumerate(doc):
        if is_divider_or_blank(page, p_idx):
            continue
        ptxt = page.get_text("text") or ""
        if p_idx <= 2 and ("CONTENTS" in ptxt.upper() or "...." in ptxt):
            continue
        cands = []
        for w in page.get_text("words"):
            x0, y0, x1, y1, txt = w[:5]
            if 35 <= x0 <= 85 and 45 <= y0 <= 780 and re.fullmatch(r"\d{1,2}", txt):
                cands.append((y0, x0, int(txt), pymupdf.Rect(x0, y0, x1, y1)))
        cands.sort(key=lambda t: (t[0], t[1]))
        for y0, x0, qnum, rect in cands:
            if qnum == next_q and qnum <= total_qs:
                anchors[qnum] = (p_idx, rect)
                next_q += 1
                if next_q > total_qs:
                    break
        if next_q > total_qs:
            break
    assert len(anchors) == total_qs, f"Expected {total_qs} anchors, found {len(anchors)} (stopped at Q{next_q})"
    return anchors


def page_content_bottom(page: pymupdf.Page, min_y: float) -> float:
    max_y = min_y + 45.0
    for b in page.get_text("blocks"):
        x0, y0, x1, y1, txt, _, btype = b
        if y0 >= 780 or y1 <= min_y:
            continue
        s = (txt or "").strip() if btype == 0 else ""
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
) -> tuple[float, pymupdf.Rect]:
    anchor_x1 = q_rect.x1
    ay0, ay1 = q_rect.y0 - 3.0, q_rect.y1 + 3.0
    scan_rect = pymupdf.Rect(35.0, y_top, 555.0, y_bottom)
    content_x0: float | None = None

    for w in page.get_text("words", clip=scan_rect):
        wx0, wy0, wx1, wy1 = w[:4]
        if wx1 <= anchor_x1 + 3.0 and wy1 >= ay0 and wy0 <= ay1:
            continue
        if wx0 <= anchor_x1 + 3.0 and re.fullmatch(r"\d{1,2}", w[4]):
            continue
        if content_x0 is None or wx0 < content_x0:
            content_x0 = wx0

    for b in page.get_text("blocks", clip=scan_rect):
        if b[6] == 1 and (content_x0 is None or b[0] < content_x0):
            content_x0 = b[0]

    for d in page.get_drawings():
        r = d.get("rect")
        if not r or r.y1 <= y_top or r.y0 >= y_bottom or r.height > 600:
            continue
        if r.x1 <= anchor_x1 + 3.0 and r.y1 >= ay0 and r.y0 <= ay1:
            continue
        if r.x0 >= 35.0 and (content_x0 is None or r.x0 < content_x0):
            content_x0 = r.x0

    if content_x0 is None:
        content_x0 = anchor_x1 + 12.0

    if content_x0 >= anchor_x1 + 4.0:
        x_left = round(max(anchor_x1 + 4.0, content_x0 - 2.0), 2)
    else:
        x_left = round(max(35.0, content_x0 - 2.0), 2)

    hide_rect = pymupdf.Rect(
        round(q_rect.x0 - 2.0, 2),
        round(q_rect.y0 - 2.0, 2),
        round(q_rect.x1 + 2.0, 2),
        round(q_rect.y1 + 2.0, 2),
    )
    return x_left, hide_rect


def detect_choices_count(doc: pymupdf.Document, crop_segs: list[tuple[int, pymupdf.Rect]], answer: str) -> int:
    max_ord = ord(answer) - ord("A") + 1
    for p_idx, rect in crop_segs:
        for w in doc[p_idx].get_text("words", clip=rect):
            if re.fullmatch(r"[A-H]", w[4]):
                if w[0] < 105 or w[1] > rect.y0 + 25:
                    max_ord = max(max_ord, ord(w[4]) - ord("A") + 1)
    return max(4, min(8, max_ord))


def render_stitched_png(
    doc: pymupdf.Document,
    crop_segs: list[tuple[int, pymupdf.Rect]],
    out_png: Path,
    hide_rect: pymupdf.Rect,
) -> None:
    pixes = []
    for idx, (p_idx, rect) in enumerate(crop_segs):
        px = doc[p_idx].get_pixmap(matrix=pymupdf.Matrix(ZOOM, ZOOM), clip=rect, alpha=False)
        px.set_origin(0, 0)
        if idx == 0 and hide_rect.intersects(rect):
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


def load_domain_dedup(dom_dir: Path, exclude_prefix: str = "ecaa_") -> tuple[list[tuple[str, str, Path]], dict[str, int]]:
    stems: list[tuple[str, str, Path]] = []
    dhashes: dict[str, int] = {}
    open_docs: dict[Path, pymupdf.Document] = {}
    try:
        for md in sorted((dom_dir / "bank").glob("*.md")):
            if md.stem.startswith(exclude_prefix):
                continue
            m = re.match(r"^---\r?\n(.*?)\r?\n---", md.read_text(encoding="utf-8"), re.DOTALL)
            if not m:
                continue
            meta = yaml.safe_load(m.group(1)) or {}
            parts = []
            for seg in meta.get("crop") or []:
                pdf_p = (dom_dir / seg["file"]).resolve()
                if not pdf_p.is_file():
                    pdf_p = (dom_dir / "raw" / seg["file"]).resolve()
                if pdf_p not in open_docs and pdf_p.is_file():
                    open_docs[pdf_p] = pymupdf.open(pdf_p)
                if pdf_p in open_docs:
                    t = open_docs[pdf_p][int(seg["page"])].get_text("text", clip=pymupdf.Rect(seg["rect"])) or ""
                    parts.append(me._decode_if_shifted(t))
            before_a = re.split(r"(?m)^A(?:\s+|$)", "\n".join(parts), maxsplit=1)[0]
            norm = re.sub(r"[^a-z]+", " ", before_a.lower()).strip()[:260]
            if len(norm) >= 25:
                stems.append((meta["id"], norm, md))
            png = dom_dir / "assets" / "q_crops" / f"{md.stem}.png"
            if png.is_file():
                dhashes[meta["id"]] = me.compute_dhash(png)
    finally:
        for d in open_docs.values():
            d.close()
    return stems, dhashes


def write_bank_md(md_path: Path, meta: dict, body: str) -> None:
    yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    md_path.write_text(f"---\n{yaml_str}\n---\n\n{body.strip()}\n", encoding="utf-8")


def main() -> None:
    math_stems, math_hashes = load_domain_dedup(MATH_DIR)
    tmua_dir = DOMAINS_DIR / "tmua"
    tmua_stems, tmua_hashes = load_domain_dedup(tmua_dir, exclude_prefix="__none__") if tmua_dir.is_dir() else ([], {})

    papers: list[tuple[str | int, Path, Path, set[str]]] = [
        (2016, ECAA_DIR / "ECAA_2016_Section_1.pdf", ECAA_DIR / "ECAA_2016_Section_1_Answer_Key.pdf", {"B"}),
        (2017, ECAA_DIR / "ECAA_2017_Section_1.pdf", ECAA_DIR / "ECAA_2017_Section_1_Answer_Key.pdf", {"B"}),
        (2018, ECAA_DIR / "ECAA_2018_Section_1.pdf", ECAA_DIR / "ECAA_2018_Section_1_Answer_Key.pdf", {"B"}),
        (2019, ECAA_DIR / "ECAA_2019_Section_1.pdf", ECAA_DIR / "ECAA_2019_Section_1_Answer_Key.pdf", {"B"}),
        (2020, ECAA_DIR / "ECAA_2020_Section_1.pdf", ECAA_DIR / "ECAA_2020_Section_1_Answer_Key.pdf", {"A", "B"}),
        ("specimen", ECAA_DIR / "ECAA_Specimen_Section_1.pdf", ECAA_DIR / "ECAA_Specimen_Section_1_Answer_Key.pdf", {"A", "B"}),
    ]

    ans_dist: Counter[str] = Counter()
    tmua_overlap = 0
    total_added = 0
    total_dedup = 0

    for year_val, qp_path, ak_path, keep_parts in papers:
        ans_map = parse_ecaa_ak(ak_path)
        total_qs = len(ans_map)
        doc = pymupdf.open(qp_path)
        page_parts = detect_page_parts(doc)
        anchors = find_question_anchors(doc, total_qs)
        rel_pdf = f"../_esat_raw/ecaa/{qp_path.name}"
        y_tag = str(year_val)

        yr_added = 0
        yr_dedup = 0
        yr_skipped_ps = 0

        for qnum in range(1, total_qs + 1):
            p_idx, q_rect = anchors[qnum]
            part = page_parts.get(p_idx, "A")
            if part not in keep_parts:
                yr_skipped_ps += 1
                continue

            x1 = 555.0
            y0 = max(45.0, q_rect.y0 - 4.0)
            crop_segs: list[tuple[int, pymupdf.Rect]] = []
            if qnum < total_qs:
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
                if qnum < total_qs and np_idx > p_idx and nq_rect is not None and nq_rect.y0 > 90.0:
                    if not is_divider_or_blank(doc[np_idx], np_idx):
                        top_txt = (doc[np_idx].get_text("text", clip=pymupdf.Rect(x_left, 45.0, x1, nq_rect.y0 - 6.0)) or "").strip()
                        if len(top_txt) > 10:
                            crop_segs.append((np_idx, pymupdf.Rect(x_left, 45.0, x1, nq_rect.y0 - 6.0)))

            ans = ans_map[qnum]
            choices_count = detect_choices_count(doc, crop_segs, ans)
            full_txt = "\n".join(doc[p].get_text("text", clip=r) or "" for p, r in crop_segs)
            before_a = re.split(r"(?m)^A(?:\s+|$)", full_txt, maxsplit=1)[0]
            stem_norm = re.sub(r"[^a-z]+", " ", before_a.lower()).strip()[:260]
            qid = f"ecaa_{y_tag}_q{qnum:02d}"

            out_png = MATH_DIR / "assets" / "q_crops" / f"{qid}.png"
            render_stitched_png(doc, crop_segs, out_png, hide_rect)
            new_hash = me.compute_dhash(out_png)

            # Awareness check against tmua
            is_tmua_dup = False
            if len(stem_norm) >= 25:
                is_tmua_dup = any(difflib.SequenceMatcher(None, stem_norm, ts).ratio() >= 0.88 for _, ts, _ in tmua_stems)
            if not is_tmua_dup:
                is_tmua_dup = any((int(new_hash, 16) ^ int(th, 16)).bit_count() <= 6 for th in tmua_hashes.values())
            if is_tmua_dup:
                tmua_overlap += 1

            # Dedup against existing esat_math
            dup_md = None
            if len(stem_norm) >= 25:
                for _, cs, cmd in math_stems:
                    if difflib.SequenceMatcher(None, stem_norm, cs).ratio() >= 0.88:
                        dup_md = cmd
                        break
            if dup_md is None:
                for cqid, ch in math_hashes.items():
                    if (int(new_hash, 16) ^ int(ch, 16)).bit_count() <= 6:
                        cp = MATH_DIR / "bank" / f"{cqid}.md"
                        if cp.is_file():
                            dup_md = cp
                            break

            if dup_md is not None:
                out_png.unlink(missing_ok=True)
                raw_md = dup_md.read_text(encoding="utf-8")
                m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", raw_md, re.DOTALL)
                if m:
                    c_meta = yaml.safe_load(m.group(1))
                    also = c_meta.get("also_in") or []
                    if qid not in also:
                        also.append(qid)
                    c_meta["also_in"] = also
                    write_bank_md(dup_md, c_meta, m.group(2))
                yr_dedup += 1
                continue

            meta = {
                "id": qid,
                "domain": "esat_math",
                "series": "ecaa",
                "year": year_val,
                "format": "mcq",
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
                "hide_rect": [round(hide_rect.x0, 2), round(hide_rect.y0, 2), round(hide_rect.x1, 2), round(hide_rect.y1, 2)],
            }
            write_bank_md(MATH_DIR / "bank" / f"{qid}.md", meta, f"![{qid}.png](../assets/q_crops/{qid}.png)")
            yr_added += 1
            ans_dist[ans] += 1

        doc.close()
        total_added += yr_added
        total_dedup += yr_dedup
        print(f"[OK] ECAA {y_tag:<8}: added={yr_added:>2}, dedup_in_esat_math={yr_dedup:>2}, skipped_partA_PS={yr_skipped_ps:>2}")

    print(f"\n=== CROP_ECAA SUMMARY ===")
    print(f"Total added: {total_added} | Deduped into esat_math: {total_dedup} | TMUA awareness overlaps: {tmua_overlap}")
    print(f"Answer distribution: {dict(sorted(ans_dist.items()))}")


if __name__ == "__main__":
    main()
