"""Deterministically locate and mask ONLY the leading parent question number glyph
in structured CAIE domains (caie_9702_p2, caie_9702_p4, caie_9701_p2, caie_9701_p4).

Stores `stem_hide_rect: [page, x0, y0, x1, y1]` in bank/*.md frontmatter (so pdf_exporter.py
redacts it cleanly in vector PDF exports) and re-renders `*_stem.png` (or indivisible
`<parent_qid>.png`) with ONLY that tight glyph bbox masked in pure white (#FFFFFF).
Leaves `(a)`, `(b)`, `(c)`, `(i)`, `(ii)` labels strictly intact.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import fitz
import yaml

ENGINE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = ENGINE_DIR.parent
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

import crop_structured as cs  # noqa: E402

DOMAINS = ["caie_9702_p2", "caie_9702_p4", "caie_9701_p2", "caie_9701_p4"]


def _detect_qnum_bbox(
    page: fitz.Page, first_seg: list[float], q_num: int
) -> list[float] | None:
    """Return [page, hx0, hy0, hx1, hy1] strictly enclosing the left-margin parent q_num."""
    p_idx, sx0, sy0, sx1, sy1 = [float(v) for v in first_seg[:5]]
    target_str = str(int(q_num))
    candidates: list[tuple[float, float, list[float]]] = []

    if not cs._page_has_allandnone(page):
        for blk in page.get_text("dict").get("blocks", []):
            if blk.get("type") != 0:
                continue
            for ln in blk.get("lines", []):
                for sp in ln.get("spans", []):
                    raw_txt = sp.get("text") or ""
                    txt = cs._decode_if_shifted(raw_txt).strip()
                    if not txt:
                        continue
                    bx0, by0, bx1, by1 = sp["bbox"]
                    if bx0 < 88.0 and bx1 < 92.0 and (sy0 - 4.0) <= by0 <= (sy0 + 26.0):
                        if txt == target_str or (re.fullmatch(r"\d{1,2}", txt) and by0 <= sy0 + 16.0):
                            is_exact = 0.0 if txt == target_str else 1.0
                            candidates.append((is_exact, by0, [int(p_idx), round(bx0 - 2.0, 2), round(by0 - 2.0, 2), round(bx1 + 2.5, 2), round(by1 + 2.0, 2)]))
        if candidates:
            candidates.sort(key=lambda t: (t[0], t[1]))
            return candidates[0][2]

    # Fallback for AllAndNone / scrambled / image-only pages: detect tight ink bbox in [sx0..88, sy0..sy0+24]
    probe_x1 = min(sx1, 90.0)
    probe_y1 = min(sy1, sy0 + 24.0)
    if probe_x1 <= sx0 + 2.0 or probe_y1 <= sy0 + 4.0:
        return None
    pm = page.get_pixmap(clip=fitz.Rect(sx0, sy0, probe_x1, probe_y1), colorspace=fitz.csGRAY, dpi=200, alpha=False)
    w, h = pm.width, pm.height
    if w <= 0 or h <= 0:
        return None
    samples = pm.samples
    # Check there is a clean white gap near x in [85..90 pt] so we never clip stem text
    gap_start = max(0, int((85.0 - sx0) * w / max(1e-6, probe_x1 - sx0)))
    gap_end = min(w, int((89.5 - sx0) * w / max(1e-6, probe_x1 - sx0)))
    if gap_end > gap_start:
        gap_dark = sum(
            1 for r in range(h) for c in range(gap_start, gap_end) if samples[r * w + c] < 200
        )
        if gap_dark > 2:
            return None
    min_c, max_c, min_r, max_r = w, -1, h, -1
    search_w = gap_start if gap_start > 10 else w
    for r in range(h):
        row = samples[r * w : r * w + search_w]
        for c, val in enumerate(row):
            if val < 200:
                if c < min_c:
                    min_c = c
                if c > max_c:
                    max_c = c
                if r < min_r:
                    min_r = r
                if r > max_r:
                    max_r = r
    if max_c < min_c or max_r < min_r:
        return None
    sx = (probe_x1 - sx0) / float(w)
    sy = (probe_y1 - sy0) / float(h)
    hx0 = sx0 + min_c * sx - 2.0
    hy0 = sy0 + min_r * sy - 2.0
    hx1 = sx0 + (max_c + 1) * sx + 2.5
    hy1 = sy0 + (max_r + 1) * sy + 2.0
    # Sanity: qnum width should be compact (<= 26 pt) and height <= 20 pt
    if (hx1 - hx0) > 28.0 or (hy1 - hy0) > 22.0:
        return None
    return [int(p_idx), round(max(sx0, hx0), 2), round(max(sy0, hy0), 2), round(min(90.0, hx1), 2), round(min(sy1, hy1), 2)]


def process_domain(domain: str) -> dict:
    dom_dir = PROJECT_ROOT / "domains" / domain
    bank_dir = dom_dir / "bank"
    assets_dir = dom_dir / "assets"
    qp_dir = dom_dir / "raw" / "qp"

    docs: dict[str, fitz.Document] = {}
    parent_groups: dict[str, list[tuple[Path, dict, str]]] = {}

    for md_p in sorted(bank_dir.glob("*.md")):
        raw = md_p.read_text(encoding="utf-8")
        m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", raw, re.DOTALL)
        if not m:
            continue
        meta = yaml.safe_load(m.group(1)) or {}
        body = m.group(2)
        pqid = str(meta.get("parent_qid") or meta.get("id") or md_p.stem)
        parent_groups.setdefault(pqid, []).append((md_p, meta, body))

    masked_stems = 0
    masked_indiv = 0
    unmasked = 0
    updated_mds = 0

    try:
        for pqid, members in sorted(parent_groups.items()):
            # Use first member's metadata to locate stem / indivisible crop
            _, m0, _ = members[0]
            q_num = int(m0.get("q_num") or 0)
            stem_crops = m0.get("stem_crops") or []
            part_crops = m0.get("part_crops") or []
            is_shared_stem = bool(stem_crops)
            target_segs = stem_crops if is_shared_stem else (part_crops or m0.get("crops") or [])
            if not target_segs:
                unmasked += 1
                continue
            paper_id = pqid.rsplit("_q", 1)[0]
            qp_path = qp_dir / f"{paper_id}.pdf"
            if not qp_path.is_file():
                unmasked += 1
                continue
            if paper_id not in docs:
                docs[paper_id] = fitz.open(qp_path)
            doc = docs[paper_id]
            first_seg = target_segs[0]
            p_idx = int(first_seg[0])
            if p_idx < 0 or p_idx >= len(doc):
                unmasked += 1
                continue
            h_rect = _detect_qnum_bbox(doc[p_idx], first_seg, q_num)
            if not h_rect:
                unmasked += 1
                continue

            if is_shared_stem:
                out_png = assets_dir / "q_crops" / f"{pqid}_stem.png"
                cs._render_stitched_png(doc, stem_crops, out_png, dpi=200, hide_rect=h_rect)
                masked_stems += 1
            else:
                first_id = str(m0.get("id") or pqid)
                out_png = assets_dir / "q_crops" / f"{first_id}.png"
                cs._render_stitched_png(doc, target_segs, out_png, dpi=200, hide_rect=h_rect)
                masked_indiv += 1

            target_members = members if is_shared_stem else [members[0]]
            for md_p, meta, body in target_members:
                if meta.get("stem_hide_rect") != h_rect:
                    meta["stem_hide_rect"] = h_rect
                    yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, default_flow_style=False).strip()
                    tmp = md_p.with_suffix(".md.tmp")
                    tmp.write_text(f"---\n{yaml_str}\n---\n{body}", encoding="utf-8")
                    os.replace(tmp, md_p)
                    updated_mds += 1
    finally:
        for d in docs.values():
            d.close()

    return {
        "domain": domain,
        "parents": len(parent_groups),
        "masked_stems": masked_stems,
        "masked_indivisible": masked_indiv,
        "unmasked_or_no_stem": unmasked,
        "updated_mds": updated_mds,
    }


if __name__ == "__main__":
    import json
    for dom in DOMAINS:
        print(json.dumps(process_domain(dom)))
