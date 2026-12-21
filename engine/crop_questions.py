"""Deterministic whole-question PDF coordinate extractor and 250 DPI PNG cropper."""
from __future__ import annotations

import argparse
import re
import shutil
from pathlib import Path

import fitz  # PyMuPDF
import yaml
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT / "domains"
DEFAULT_DOMAINS = ["caie_9701_p1", "caie_9702_p1", "caie_9708_p1"]

SKIP_PAGE_MARKERS = (
    "BLANK PAGE",
    "The Periodic Table of Elements",
    "Important values, constants",
    "Data Booklet",
    "Additional Page",
)

FOOTER_MARKERS = (
    "© ucles",
    "ucles",
    "[turn over]",
    "permission to reproduce items",
    "permission to reproduce",
    "to avoid the issue of disclosure",
    "copyright acknowledgements booklet",
    "cambridge university press & assessment",
    "cambridge university press",
    "cambridge assessment",
    "cambridge international education",
)


def _is_skip_page(page: fitz.Page, page_idx: int) -> bool:
    if page_idx == 0:
        return True
    txt = page.get_text("text")
    return any(m in txt for m in SKIP_PAGE_MARKERS)


def _find_footer_y(page: fitz.Page) -> float:
    h = float(page.rect.height)
    limit = h - 52.0
    for b in page.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        for ln in b["lines"]:
            ly0 = float(ln["bbox"][1])
            if ly0 < h - 300.0:
                continue
            ltxt = re.sub(
                r"\s+", " ", _decode_if_shifted("".join(s["text"] for s in ln["spans"]))
            ).strip()
            low = ltxt.lower()
            if any(m in low for m in FOOTER_MARKERS) or re.match(r"^970[128]/\d{2}/", ltxt):
                limit = min(limit, ly0 - 14.0)
    for d in page.get_drawings():
        dr = fitz.Rect(d["rect"])
        if dr.height < 3.0 and dr.width > 200.0 and (limit - 12.0) <= dr.y0 <= (limit + 16.0):
            limit = min(limit, float(dr.y0) - 4.0)
    return limit


def _decode_if_shifted(txt: str) -> str:
    """Decode CAIE PDFs whose ToUnicode map is shifted by -29."""
    if any(1 <= ord(c) <= 31 for c in txt):
        return "".join(chr(ord(c) + 29) if 1 <= ord(c) <= 97 else c for c in txt)
    return txt


def _find_question_anchors(page: fitz.Page, next_expected: int) -> list[tuple[int, float, float, float, float]]:
    """Return list of (qnum, x0, x1, y0, y1) for monotonic left-margin question numbers."""
    h = float(page.rect.height)
    candidates: list[tuple[int, float, float, float, float]] = []
    for b in page.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        for ln in b["lines"]:
            lx0, ly0, lx1, ly1 = ln["bbox"]
            if lx0 >= 85.0 or ly0 < 56.0 or ly0 > h - 52.0:
                continue
            txt = "".join(_decode_if_shifted(s["text"]) for s in ln["spans"]).strip()
            m_q = re.match(r"^(\d{1,2})(?:\s|$)", txt)
            if not m_q:
                continue
            sx1 = float(ln["spans"][0]["bbox"][2]) if ln["spans"] else float(lx1)
            sy1 = float(ln["spans"][0]["bbox"][3]) if ln["spans"] else float(ly1)
            candidates.append((int(m_q.group(1)), float(lx0), sx1, float(ly0), sy1))

    candidates.sort(key=lambda c: c[3])
    anchors: list[tuple[int, float, float, float, float]] = []
    expected = next_expected
    for qnum, x0, x1, y0, y1 in candidates:
        if qnum == expected:
            anchors.append((qnum, x0, x1, y0, y1))
            expected += 1
    return anchors


def _trim_vertical_whitespace(
    page: fitz.Page, x0: float, y0: float, x1: float, y1: float, pad_pt: float = 4.0
) -> tuple[float, float] | None:
    """Trim pure-white top/bottom margins inside [y0, y1] using a 100 DPI grayscale scan."""
    if y1 - y0 < 8.0:
        return None
    clip = fitz.Rect(x0, y0, x1, y1)
    pix = page.get_pixmap(clip=clip, dpi=100, colorspace=fitz.csGRAY, alpha=False)
    w, h = pix.width, pix.height
    if w <= 0 or h <= 0:
        return None
    samples = pix.samples
    top_row = None
    bot_row = None
    for r in range(h):
        row = samples[r * w : (r + 1) * w]
        if min(row) < 248:
            top_row = r
            break
    if top_row is None:
        return None
    for r in range(h - 1, top_row - 1, -1):
        row = samples[r * w : (r + 1) * w]
        if min(row) < 248:
            bot_row = r
            break
    assert bot_row is not None
    scale = (y1 - y0) / float(h)
    new_y0 = max(y0, y0 + top_row * scale - pad_pt)
    new_y1 = min(y1, y0 + (bot_row + 1) * scale + pad_pt)
    if new_y1 - new_y0 < 8.0:
        return None
    return round(new_y0, 2), round(new_y1, 2)


def _split_yaml_and_er(md_text: str) -> tuple[dict, str]:
    """Return (yaml_dict, er_section_verbatim_or_empty)."""
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", md_text, flags=re.DOTALL)
    if not m:
        raise ValueError("Missing YAML frontmatter")
    meta = yaml.safe_load(m.group(1)) or {}
    body = m.group(2)
    er_match = re.search(r"(^## Examiner's Report\b.*)", body, flags=re.MULTILINE | re.DOTALL)
    er_sec = er_match.group(1).strip() if er_match else ""
    return meta, er_sec


def _render_question_png(doc: fitz.Document, segments: list[dict], out_png: Path, dpi: int = 250) -> int:
    """Render 1 or 2 segments at 250 DPI and save lossless PNG; return pixel height."""
    imgs: list[Image.Image] = []
    scale = dpi / 72.0
    for seg in segments:
        clip_r = fitz.Rect(seg["rect"])
        pm = doc[seg["page"]].get_pixmap(clip=clip_r, dpi=dpi, alpha=False)
        im = Image.frombytes("RGB", [pm.width, pm.height], pm.samples)
        if seg.get("hide_rect"):
            hx0, hy0, hx1, hy1 = seg["hide_rect"]
            px0 = max(0, int((hx0 - clip_r.x0) * scale))
            py0 = max(0, int((hy0 - clip_r.y0) * scale))
            px1 = min(im.width, int((hx1 - clip_r.x0) * scale) + 1)
            py1 = min(im.height, int((hy1 - clip_r.y0) * scale) + 1)
            if px1 > px0 and py1 > py0:
                ImageDraw.Draw(im).rectangle([px0, py0, px1, py1], fill=(255, 255, 255))
        imgs.append(im)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if len(imgs) == 1:
        imgs[0].save(out_png, format="PNG")
        return int(imgs[0].height)
    gap = 10
    total_w = max(im.width for im in imgs)
    total_h = sum(im.height for im in imgs) + gap * (len(imgs) - 1)
    canvas = Image.new("RGB", (total_w, total_h), (255, 255, 255))
    y = 0
    for im in imgs:
        canvas.paste(im, (0, y))
        y += im.height + gap
    canvas.save(out_png, format="PNG")
    return total_h


def process_domain(domain: str) -> dict:
    dom_dir = DOMAINS_DIR / domain
    qp_dir = dom_dir / "raw" / "qp"
    bank_dir = dom_dir / "bank"
    q_crops_dir = dom_dir / "assets" / "q_crops"
    q_crops_dir.mkdir(parents=True, exist_ok=True)

    existing_qids = {p.stem for p in bank_dir.glob("*.md")}
    cropped_count = 0
    multipage_count = 0
    errors: list[str] = []

    for qp_path in sorted(qp_dir.glob("*.pdf")):
        paper_id = qp_path.stem
        doc = fitz.open(qp_path)
        valid_pages = [i for i in range(len(doc)) if not _is_skip_page(doc[i], i)]

        page_anchors: list[tuple[int, list[tuple[int, float, float, float]], float]] = []
        next_q = 1
        max_anchor_x1 = 0.0
        stem_x0_candidates: list[float] = []
        for p_idx in valid_pages:
            page = doc[p_idx]
            anchors = _find_question_anchors(page, next_q)
            if anchors:
                next_q = anchors[-1][0] + 1
                max_anchor_x1 = max(max_anchor_x1, max(a[2] for a in anchors))
                anchor_ys = {round(a[3], 1) for a in anchors}
                for b in page.get_text("dict")["blocks"]:
                    if b["type"] != 0:
                        continue
                    for ln in b["lines"]:
                        lx0, ly0 = float(ln["bbox"][0]), float(ln["bbox"][1])
                        if 78.0 <= lx0 <= 105.0 and 56.0 <= ly0 <= float(page.rect.height) - 52.0:
                            if round(ly0, 1) not in anchor_ys:
                                stem_x0_candidates.append(lx0)
            footer_y = _find_footer_y(page)
            page_anchors.append((p_idx, anchors, footer_y))

        stem_x0 = min(stem_x0_candidates) if stem_x0_candidates else (max_anchor_x1 + 6.0)
        pw = float(doc[valid_pages[0]].rect.width) if valid_pages else 595.28
        x_right = round(pw - 36.0, 2)

        # Build flat ordered list of anchors with their position in page_anchors
        flat: list[tuple[int, int, float, float, float, float]] = []  # (qnum, list_idx, x0, x1, y0, y1)
        for list_idx, (_, anchors, _) in enumerate(page_anchors):
            for qnum, ax0, ax1, y0, y1 in anchors:
                flat.append((qnum, list_idx, ax0, ax1, y0, y1))

        prev_list_idx = -1
        prev_y_bot = 50.0
        for idx, (qnum, list_idx, ax0, ax1, y0, ay1) in enumerate(flat):
            qid = f"{paper_id}_q{qnum:02d}"
            if list_idx != prev_list_idx:
                prev_y_bot = 50.0
                prev_list_idx = list_idx

            p_idx, _, footer_y = page_anchors[list_idx]
            page = doc[p_idx]

            # Determine preliminary y_bot for this page
            if idx + 1 < len(flat) and flat[idx + 1][1] == list_idx:
                y_bot_prelim = min(footer_y, flat[idx + 1][4] - 6.0)
            else:
                y_bot_prelim = footer_y

            anchor_rect = fitz.Rect(ax0 - 2.0, y0 - 2.0, ax1 + 2.0, ay1 + 2.0)

            # Top-edge check: capture tall numerators/superscripts on line 1 (e.g. A/2)
            y_top = max(52.0, y0 - 5.0)
            min_top_y = y0
            for b in page.get_text("dict")["blocks"]:
                if b["type"] != 0:
                    continue
                for ln in b["lines"]:
                    for sp in ln["spans"]:
                        sx0, sy0, sx1, sy1 = sp["bbox"]
                        sp_r = fitz.Rect(sx0, sy0, sx1, sy1)
                        if sp_r.intersects(anchor_rect) and sx1 <= ax1 + 4.0:
                            continue
                        if sx0 >= ax1 + 1.0 and sy0 >= y0 - 12.0 and sy1 <= y0 + 18.0:
                            min_top_y = min(min_top_y, float(sy0))
            for d in page.get_drawings():
                dr = fitz.Rect(d["rect"])
                if dr.width > 550 or dr.height > 650:
                    continue
                if dr.x0 >= ax1 + 1.0 and dr.y0 >= y0 - 12.0 and dr.y1 <= y0 + 18.0:
                    min_top_y = min(min_top_y, float(dr.y0))
            y_top = min(y_top, min_top_y - 3.0)
            y_top = max(52.0, prev_y_bot + 2.0, y_top)

            # Left-edge check: include wide diagrams below line 1 while excluding only anchor_rect
            min_content_x0 = stem_x0
            for b in page.get_text("dict")["blocks"]:
                if b["type"] != 0:
                    continue
                for ln in b["lines"]:
                    for sp in ln["spans"]:
                        sx0, sy0, sx1, sy1 = sp["bbox"]
                        if sy1 < y_top or sy0 > y_bot_prelim or sx0 < 12.0:
                            continue
                        sp_r = fitz.Rect(sx0, sy0, sx1, sy1)
                        if sp_r.intersects(anchor_rect) and sx1 <= ax1 + 4.0:
                            continue
                        if sp["text"].strip():
                            min_content_x0 = min(min_content_x0, float(sx0))
            for d in page.get_drawings():
                dr = fitz.Rect(d["rect"])
                if dr.width > 550 or dr.height > 650 or dr.x0 < 12.0:
                    continue
                if dr.y1 < y_top or dr.y0 > y_bot_prelim:
                    continue
                if dr.intersects(anchor_rect) and dr.x1 <= ax1 + 4.0:
                    continue
                min_content_x0 = min(min_content_x0, float(dr.x0))
            for img_info in page.get_images(full=True):
                for ir in page.get_image_rects(img_info[0]):
                    if ir.width > 550 or ir.height > 650 or ir.x0 < 12.0:
                        continue
                    if ir.y1 < y_top or ir.y0 > y_bot_prelim:
                        continue
                    min_content_x0 = min(min_content_x0, float(ir.x0))

            x_left = round(max(12.0, min(stem_x0, min_content_x0) - 4.0), 2)
            hide_rect = (
                [round(ax0 - 2.0, 2), round(y0 - 2.0, 2), round(ax1 + 2.0, 2), round(ay1 + 2.0, 2)]
                if x_left < ax1 + 2.5
                else None
            )

            prev_y_bot = y_bot_prelim
            if qid not in existing_qids:
                continue

            segments: list[dict] = []

            if idx + 1 < len(flat):
                _, next_list_idx, _, _, next_y0, _ = flat[idx + 1]
                if next_list_idx == list_idx:
                    y_bot = min(footer_y, next_y0 - 6.0)
                    trimmed = _trim_vertical_whitespace(doc[p_idx], x_left, y_top, x_right, y_bot)
                    if trimmed:
                        seg = {"page": p_idx, "rect": [x_left, trimmed[0], x_right, trimmed[1]]}
                        if hide_rect:
                            seg["hide_rect"] = hide_rect
                        segments.append(seg)
                else:
                    trimmed1 = _trim_vertical_whitespace(doc[p_idx], x_left, y_top, x_right, footer_y)
                    if trimmed1:
                        seg = {"page": p_idx, "rect": [x_left, trimmed1[0], x_right, trimmed1[1]]}
                        if hide_rect:
                            seg["hide_rect"] = hide_rect
                        segments.append(seg)
                    # Check continuation on next valid content page
                    next_p_idx, _, _ = page_anchors[next_list_idx]
                    if next_y0 - 6.0 > 64.0:
                        trimmed2 = _trim_vertical_whitespace(doc[next_p_idx], x_left, 56.0, x_right, next_y0 - 6.0)
                        if trimmed2:
                            segments.append({"page": next_p_idx, "rect": [x_left, trimmed2[0], x_right, trimmed2[1]]})
            else:
                trimmed = _trim_vertical_whitespace(doc[p_idx], x_left, y_top, x_right, footer_y)
                if trimmed:
                    seg = {"page": p_idx, "rect": [x_left, trimmed[0], x_right, trimmed[1]]}
                    if hide_rect:
                        seg["hide_rect"] = hide_rect
                    segments.append(seg)

            if not segments:
                errors.append(f"{qid}: empty segments")
                continue

            if len(segments) > 1:
                multipage_count += 1

            md_path = bank_dir / f"{qid}.md"
            meta, er_sec = _split_yaml_and_er(md_path.read_text(encoding="utf-8"))
            out_png = q_crops_dir / f"{qid}.png"
            if meta.get("crop") == segments and out_png.is_file():
                cropped_count += 1
                continue

            px_h = _render_question_png(doc, segments, out_png, dpi=250)
            if not (50 <= px_h <= 3500):
                errors.append(f"{qid}: invalid PNG height {px_h}px")

            meta["crop"] = segments
            yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, default_flow_style=False).strip()
            body = f"![{qid}.png](../assets/q_crops/{qid}.png)"
            if er_sec:
                body += f"\n\n{er_sec}"
            md_path.write_text(f"---\n{yaml_str}\n---\n\n{body}\n", encoding="utf-8")
            cropped_count += 1

        doc.close()

    # Sanity gate
    missing = 0
    for md_path in sorted(bank_dir.glob("*.md")):
        meta, _ = _split_yaml_and_er(md_path.read_text(encoding="utf-8"))
        crop = meta.get("crop")
        png_path = q_crops_dir / f"{md_path.stem}.png"
        if not crop or not png_path.exists():
            missing += 1
            errors.append(f"{md_path.stem}: missing crop or PNG")

    if not errors and missing == 0:
        old_assets_dir = dom_dir / "_backup_pre_vector_refactor" / "old_assets"
        old_assets_dir.mkdir(parents=True, exist_ok=True)
        for old_png in (dom_dir / "assets").glob("*.png"):
            shutil.move(str(old_png), str(old_assets_dir / old_png.name))

    return {
        "domain": domain,
        "total_bank": len(existing_qids),
        "cropped": cropped_count,
        "multipage": multipage_count,
        "missing": missing,
        "errors": errors[:10],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Whole-question PDF coordinate extractor and 250 DPI PNG cropper.")
    parser.add_argument("--domain", default="all", help="Domain name or 'all'")
    args = parser.parse_args()
    domains = DEFAULT_DOMAINS if args.domain == "all" else [args.domain]
    for dom in domains:
        res = process_domain(dom)
        print(
            f"[CROP] {res['domain']}: total={res['total_bank']} cropped={res['cropped']} "
            f"multipage={res['multipage']} missing={res['missing']} errors={len(res['errors'])}"
        )
        for e in res["errors"]:
            print("  ERR:", e)


if __name__ == "__main__":
    main()
