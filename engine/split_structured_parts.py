"""Deterministic (a)/(b)/(c) sub-part splitter for CAIE structured domains (P2 & P4)."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path

import fitz  # PyMuPDF
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import crop_structured as cs

ROOT = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT / "domains"
STRUCTURED_DOMAINS = ["caie_9702_p2", "caie_9702_p4", "caie_9702_p5", "caie_9701_p2", "caie_9701_p4", "caie_9701_p5"]

PILOT_PAPERS = {
    "caie_9702_p2": "9702_s24_qp_22",
    "caie_9702_p4": "9702_s24_qp_42",
    "caie_9702_p5": "9702_s24_qp_52",
    "caie_9701_p2": "9701_s24_qp_22",
    "caie_9701_p4": "9701_s24_qp_42",
    "caie_9701_p5": "9701_s24_qp_52",
}


def _normalize_ocr_part_token(txt: str, expected_ord: int | None = None) -> str | None:
    """Safely extract a top-level part letter a..h from a narrow left-margin OCR token."""
    t = str(txt or "").strip()
    if not t:
        return None
    m = re.match(r"^[\(\[]?([a-h])[\)\]]?(?:\s|$|\()", t)
    if m and re.match(r"^[\(\[][a-h][\)\]]|^[a-h]\)", t):
        return m.group(1)
    m_conf = re.match(r"^[\(\[](6|8|0|G|B|C|E|D|A)[\)\]]?(?:\s|$|\()", t)
    if m_conf:
        tok = m_conf.group(1)
        cmap = {"6": "b", "B": "b", "8": "b", "0": "c", "C": "c", "E": "e", "G": "c", "D": "d", "A": "a"}
        mapped = cmap.get(tok)
        if mapped and (expected_ord is None or ord(mapped) >= expected_ord):
            return mapped
    return None


def _find_qp_part_anchors(doc: fitz.Document, crops: list[list[float]]) -> list[tuple[str, int, float]]:
    """Return [(letter, slice_idx, y0), ...] for top-level (a), (b), (c)... in QP crops."""
    raw_cands: list[tuple[str, int, float, float, bool]] = []  # (letter, slice_idx, x0, y0, is_ocr)
    for s_idx, (p_idx, x0, y0, x1, y1) in enumerate(crops):
        pg = doc[int(p_idx)]
        if cs._page_has_allandnone(pg):
            # High-DPI OCR on widened left-margin strip where (a)/(b)/(c) sit
            strip_x0 = max(float(x0), 62.0)
            strip_x1 = min(float(x1), 135.0)
            if strip_x1 - strip_x0 < 20.0 or y1 - y0 < 10.0:
                continue
            clip = fitz.Rect(strip_x0, y0, strip_x1, y1)
            pm = pg.get_pixmap(clip=clip, dpi=210, alpha=False)
            from PIL import Image
            import numpy as np

            im = Image.frombytes("RGB", [pm.width, pm.height], pm.samples)
            ocr = cs._get_ocr()
            res, _ = ocr(np.array(im))
            scale_x = (strip_x1 - strip_x0) / float(max(1, pm.width))
            scale_y = (y1 - y0) / float(max(1, pm.height))
            for item in (res or []):
                box, txt, _score = item
                ch = _normalize_ocr_part_token(txt)
                if ch:
                    box_top = min(pt[1] for pt in box)
                    box_left = min(pt[0] for pt in box)
                    pdf_x0 = strip_x0 + box_left * scale_x
                    pdf_y0 = float(y0) + box_top * scale_y
                    if pdf_x0 <= 108.0:
                        raw_cands.append((ch, s_idx, pdf_x0, pdf_y0, True))
        else:
            rm = pg.rotation_matrix
            for b in pg.get_text("dict")["blocks"]:
                if b["type"] != 0:
                    continue
                for ln in b["lines"]:
                    lr = fitz.Rect(ln["bbox"]) * rm
                    if lr.x0 < 60.0 or lr.x0 > 108.0 or lr.y0 < y0 - 2.0 or lr.y0 > y1 - 4.0:
                        continue
                    t = cs._decode_if_shifted("".join(s["text"] for s in ln["spans"])).strip()
                    m = re.match(r"^\(([a-h])\)(?:\s|$|\()", t)
                    if m:
                        sp0 = ln["spans"][0] if ln["spans"] else {}
                        is_bold = bool(sp0.get("flags", 0) & 16) or ("bold" in str(sp0.get("font", "")).lower())
                        if not is_bold and re.match(r"^\([a-h]\)\s+(?:and|or|is|are|was|were|shows?|gives?|to|of|in|from)\b", t, re.I):
                            continue
                        raw_cands.append((m.group(1), s_idx, float(lr.x0), float(lr.y0), False))

    raw_cands.sort(key=lambda c: (c[1], c[3], c[2]))
    # Non-halting lookahead: if a letter is missed, still match subsequent ordered letters (a)..(h)
    anchors: list[tuple[str, int, float]] = []
    expected_ord = ord("a")
    seen_letters: set[str] = set()
    for letter, s_idx, lx0, ly0, _is_ocr in raw_cands:
        if lx0 > 108.0 or letter in seen_letters:
            continue
        if ord(letter) == expected_ord:
            anchors.append((letter, s_idx, ly0))
            seen_letters.add(letter)
            expected_ord += 1
        elif expected_ord < ord(letter) <= ord("h") and (ord(letter) - expected_ord) <= 3:
            anchors.append((letter, s_idx, ly0))
            seen_letters.add(letter)
            expected_ord = ord(letter) + 1
    return anchors


def _find_ms_part_anchors(
    doc: fitz.Document, ms_crops: list[list[float]], expected_letters: list[str]
) -> dict[str, tuple[int, float]]:
    """Return {letter: (slice_idx, y0)} if all expected letters are found monotonically in MS."""
    if not ms_crops or not expected_letters:
        return {}
    raw_cands: list[tuple[str, int, float]] = []
    for s_idx, (p_idx, x0, y0, x1, y1) in enumerate(ms_crops):
        pg = doc[int(p_idx)]
        if cs._page_has_allandnone(pg):
            return {}
        rm = pg.rotation_matrix
        for b in pg.get_text("dict")["blocks"]:
            if b["type"] != 0:
                continue
            for ln in b["lines"]:
                lr = fitz.Rect(ln["bbox"]) * rm
                if lr.x0 < 50.0 or lr.x0 > 145.0 or lr.y0 < y0 - 2.0 or lr.y0 > y1 - 4.0:
                    continue
                t = cs._decode_if_shifted("".join(s["text"] for s in ln["spans"])).strip()
                m = re.match(r"^(?:\d{1,2})?\(([a-z])\)(?:\s|$|\()", t)
                if m:
                    raw_cands.append((m.group(1), s_idx, float(lr.y0)))

    raw_cands.sort(key=lambda c: (c[1], c[2]))
    found: dict[str, tuple[int, float]] = {}
    idx_exp = 0
    for letter, s_idx, ly0 in raw_cands:
        if idx_exp < len(expected_letters) and letter == expected_letters[idx_exp]:
            found[letter] = (s_idx, ly0)
            idx_exp += 1
    if len(found) != len(expected_letters):
        return {}
    return found


def _slice_crops_range(
    doc: fitz.Document,
    crops: list[list[float]],
    s_start: int,
    y_start: float,
    s_end: int,
    y_end: float,
) -> list[list[float]]:
    """Slice multi-page crop segments from (s_start, y_start) to (s_end, y_end) with whitespace trim."""
    out: list[list[float]] = []
    for s_idx in range(s_start, s_end + 1):
        p_idx, x0, cy0, x1, cy1 = crops[s_idx]
        yy0 = max(float(cy0), y_start) if s_idx == s_start else float(cy0)
        yy1 = min(float(cy1), y_end) if s_idx == s_end else float(cy1)
        if yy1 - yy0 < 8.0:
            continue
        tr = cs._trim_vertical_whitespace(doc[int(p_idx)], float(x0), yy0, float(x1), yy1)
        if tr:
            out.append([int(p_idx), float(x0), tr[0], float(x1), tr[1]])
    return out


def _backup_bank(dom_dir: Path) -> Path:
    archive_dir = dom_dir / "_archive" / "bank_pre_subpart"
    if not archive_dir.is_dir():
        archive_dir.mkdir(parents=True, exist_ok=True)
        for p in sorted((dom_dir / "bank").glob("*.md")):
            shutil.copy2(p, archive_dir / p.name)
    return archive_dir


def process_domain(domain: str, *, pilot_only: bool = False, apply: bool = False, papers: list[str] | None = None) -> dict:
    dom_dir = DOMAINS_DIR / domain
    bank_dir = dom_dir / "bank"
    qp_dir = dom_dir / "raw" / "qp"
    ms_dir = dom_dir / "raw" / "ms"
    assets_dir = dom_dir / "assets"

    if papers:
        src_dir = bank_dir
        paper_prefixes = tuple(p + "_" for p in papers)
        md_files = [p for p in sorted(bank_dir.glob("*.md")) if p.name.startswith(paper_prefixes)]
    else:
        if apply:
            src_dir = _backup_bank(dom_dir)
        else:
            archive_dir = dom_dir / "_archive" / "bank_pre_subpart"
            src_dir = archive_dir if archive_dir.is_dir() else bank_dir
        md_files = sorted(src_dir.glob("*.md"))
        if pilot_only:
            pid = PILOT_PAPERS[domain]
            md_files = [p for p in md_files if p.name.startswith(pid + "_")]

    qp_docs: dict[str, fitz.Document] = {}
    ms_docs: dict[str, fitz.Document] = {}

    stats = {
        "domain": domain,
        "parent_questions": len(md_files),
        "subparts_produced": 0,
        "indivisible_questions": 0,
        "with_shared_stem": 0,
        "ms_part_sliced": 0,
        "ms_parent_fallback": 0,
        "weird_cases": [],
        "pilot_paper": PILOT_PAPERS[domain] if pilot_only else None,
    }

    written_files: list[tuple[Path, str]] = []
    try:
        for md_path in md_files:
            raw = md_path.read_text(encoding="utf-8")
            m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", raw, re.DOTALL)
            if not m:
                stats["weird_cases"].append(f"{md_path.name}: invalid YAML")
                continue
            meta = yaml.safe_load(m.group(1)) or {}
            parent_qid = str(meta.get("id") or md_path.stem)
            crops = meta.get("crops") or []
            ms_crops = meta.get("ms_crops") or []
            er_crops = meta.get("er_crops") or []

            m_qp = re.match(r"^(\d{4}_[msw]\d{2})_qp_(\d{2})_q\d+$", parent_qid)
            if not m_qp or not crops:
                stats["weird_cases"].append(f"{parent_qid}: missing crops or bad id")
                continue
            prefix, paper_var = m_qp.group(1), m_qp.group(2)
            qp_fn = f"{prefix}_qp_{paper_var}.pdf"
            ms_fn = f"{prefix}_ms_{paper_var}.pdf"

            if qp_fn not in qp_docs and (qp_dir / qp_fn).is_file():
                qp_docs[qp_fn] = fitz.open(qp_dir / qp_fn)
            qp_doc = qp_docs.get(qp_fn)
            if qp_doc is None:
                stats["weird_cases"].append(f"{parent_qid}: missing {qp_fn}")
                continue

            part_anchors = _find_qp_part_anchors(qp_doc, crops)
            if not part_anchors:
                # Indivisible single question
                stats["indivisible_questions"] += 1
                stats["subparts_produced"] += 1
                if ms_crops:
                    stats["ms_parent_fallback"] += 1
                new_meta = {
                    "id": parent_qid,
                    "qid": parent_qid,
                    "parent_qid": parent_qid,
                    "part": "",
                    "domain": domain,
                    "year": meta.get("year"),
                    "series": meta.get("series"),
                    "paper": meta.get("paper"),
                    "q_num": meta.get("q_num"),
                    "format": "structured",
                    "format_type": "structured",
                    "primary_syllabus": "",
                    "secondary_syllabus": [],
                    "syllabus": [],
                    "stem_crops": [],
                    "part_crops": crops,
                    "crops": crops,
                    "ms_crops": ms_crops,
                    "ms_scope": "parent_fallback" if ms_crops else "none",
                    "er_crops": er_crops,
                }
                if apply:
                    cs._render_stitched_png(qp_doc, crops, assets_dir / "q_crops" / f"{parent_qid}.png")
                    yaml_str = yaml.safe_dump(new_meta, sort_keys=False, allow_unicode=True, default_flow_style=False).strip()
                    written_files.append((bank_dir / f"{parent_qid}.md", f"---\n{yaml_str}\n---\n\n![{parent_qid}.png](../assets/q_crops/{parent_qid}.png)\n"))
                continue

            # Shared parent stem above (a)
            a_s_idx, a_y0 = part_anchors[0][1], part_anchors[0][2]
            stem_crops = _slice_crops_range(qp_doc, crops, 0, float(crops[0][2]), a_s_idx, a_y0 - 4.0)
            if stem_crops:
                stats["with_shared_stem"] += 1
                if apply:
                    cs._render_stitched_png(qp_doc, stem_crops, assets_dir / "q_crops" / f"{parent_qid}_stem.png")

            # Mark Scheme part anchors
            ms_doc = None
            if ms_crops and (ms_dir / ms_fn).is_file():
                if ms_fn not in ms_docs:
                    ms_docs[ms_fn] = fitz.open(ms_dir / ms_fn)
                ms_doc = ms_docs.get(ms_fn)
            letters = [p[0] for p in part_anchors]
            ms_anchors = _find_ms_part_anchors(ms_doc, ms_crops, letters) if ms_doc else {}

            for k, (letter, s_idx, y_s) in enumerate(part_anchors):
                sub_qid = f"{parent_qid}_{letter}"
                if k + 1 < len(part_anchors):
                    next_s, next_y = part_anchors[k + 1][1], part_anchors[k + 1][2] - 4.0
                else:
                    next_s = len(crops) - 1
                    next_y = float(crops[next_s][4])
                p_crops = _slice_crops_range(qp_doc, crops, s_idx, y_s - 3.0, next_s, next_y)
                if not p_crops:
                    stats["weird_cases"].append(f"{sub_qid}: empty part_crops")
                    continue

                if ms_anchors and ms_doc is not None:
                    ms_s, ms_y = ms_anchors[letter]
                    if k + 1 < len(letters):
                        ms_ns, ms_ny = ms_anchors[letters[k + 1]][0], ms_anchors[letters[k + 1]][1] - 3.0
                    else:
                        ms_ns = len(ms_crops) - 1
                        ms_ny = float(ms_crops[ms_ns][4])
                    p_ms = _slice_crops_range(ms_doc, ms_crops, ms_s, ms_y - 3.0, ms_ns, ms_ny)
                    if p_ms:
                        ms_scope = "part"
                        stats["ms_part_sliced"] += 1
                    else:
                        p_ms = ms_crops
                        ms_scope = "parent_fallback"
                        stats["ms_parent_fallback"] += 1
                else:
                    p_ms = ms_crops
                    ms_scope = "parent_fallback" if ms_crops else "none"
                    if ms_crops:
                        stats["ms_parent_fallback"] += 1

                stats["subparts_produced"] += 1
                if apply:
                    cs._render_stitched_png(qp_doc, p_crops, assets_dir / "q_crops" / f"{sub_qid}.png")
                    if ms_scope == "part" and ms_doc is not None:
                        cs._render_stitched_png(ms_doc, p_ms, assets_dir / "ms_crops" / f"{sub_qid}.png")

                    new_meta = {
                        "id": sub_qid,
                        "qid": sub_qid,
                        "parent_qid": parent_qid,
                        "part": letter,
                        "domain": domain,
                        "year": meta.get("year"),
                        "series": meta.get("series"),
                        "paper": meta.get("paper"),
                        "q_num": meta.get("q_num"),
                        "format": "structured",
                        "format_type": "structured",
                        "primary_syllabus": "",
                        "secondary_syllabus": [],
                        "syllabus": [],
                        "stem_crops": stem_crops,
                        "part_crops": p_crops,
                        "crops": stem_crops + p_crops,
                        "ms_crops": p_ms,
                        "ms_scope": ms_scope,
                        "er_crops": er_crops,
                    }
                    yaml_str = yaml.safe_dump(new_meta, sort_keys=False, allow_unicode=True, default_flow_style=False).strip()
                    img_lines = []
                    if stem_crops:
                        img_lines.append(f"![{parent_qid}_stem.png](../assets/q_crops/{parent_qid}_stem.png)")
                    img_lines.append(f"![{sub_qid}.png](../assets/q_crops/{sub_qid}.png)")
                    written_files.append((bank_dir / f"{sub_qid}.md", f"---\n{yaml_str}\n---\n\n" + "\n\n".join(img_lines) + "\n"))

        if apply and papers:
            # Incremental mode: replace ONLY the targeted whole-question .md files
            written_names = {out_p.name for out_p, _ in written_files}
            for old_p in md_files:
                if old_p.name not in written_names and old_p.is_file():
                    old_p.unlink()
            for out_p, content in written_files:
                tmp_p = out_p.with_suffix(".md.tmp")
                tmp_p.write_text(content, encoding="utf-8")
                os.replace(tmp_p, out_p)
        elif apply and not pilot_only:
            # Replace bank/*.md with newly generated sub-part .md files atomically
            for old_p in bank_dir.glob("*.md"):
                old_p.unlink()
            for out_p, content in written_files:
                tmp_p = out_p.with_suffix(".md.tmp")
                tmp_p.write_text(content, encoding="utf-8")
                os.replace(tmp_p, out_p)
        elif apply and pilot_only:
            for out_p, content in written_files:
                tmp_p = out_p.with_suffix(".md.tmp")
                tmp_p.write_text(content, encoding="utf-8")
                os.replace(tmp_p, out_p)
    finally:
        for d in qp_docs.values():
            d.close()
        for d in ms_docs.values():
            d.close()

    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Split CAIE P2/P4 structured questions into (a)/(b)/(c) sub-parts.")
    parser.add_argument("--domain", default="all", help="Structured domain or 'all'")
    parser.add_argument("--pilot", action="store_true", help="Run only 1 pilot paper per domain")
    parser.add_argument("--papers", nargs="*", help="Optional paper IDs for incremental split (preserves all other bank/*.md)")
    parser.add_argument("--apply", action="store_true", help="Write sub-part .md and PNG files (default: dry-run)")
    args = parser.parse_args(argv)

    targets = STRUCTURED_DOMAINS if args.domain == "all" else [args.domain]
    for dom in targets:
        st = process_domain(dom, pilot_only=args.pilot, apply=args.apply, papers=args.papers)
        print(json.dumps(st, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
