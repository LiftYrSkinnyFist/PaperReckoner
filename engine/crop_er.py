"""Deterministic Examiner's Report PDF coordinate extractor and 250 DPI PNG cropper."""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import fitz  # PyMuPDF
import yaml
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT / "domains"
DEFAULT_DOMAINS = ["caie_9701_p1", "caie_9702_p1", "caie_9708_p1"]


def _trim_vertical_whitespace(
    page: fitz.Page, x0: float, y0: float, x1: float, y1: float, pad_pt: float = 4.0
) -> tuple[float, float] | None:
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


def _render_er_png(doc: fitz.Document, segments: list[dict], out_png: Path, dpi: int = 250) -> None:
    pixmaps = [doc[seg["page"]].get_pixmap(clip=fitz.Rect(seg["rect"]), dpi=dpi, alpha=False) for seg in segments]
    out_png.parent.mkdir(parents=True, exist_ok=True)
    if len(pixmaps) == 1:
        pixmaps[0].save(out_png)
        return
    imgs = [Image.frombytes("RGB", [pm.width, pm.height], pm.samples) for pm in pixmaps]
    gap = 10
    total_w = max(im.width for im in imgs)
    total_h = sum(im.height for im in imgs) + gap * (len(imgs) - 1)
    canvas = Image.new("RGB", (total_w, total_h), (255, 255, 255))
    y = 0
    for im in imgs:
        canvas.paste(im, (0, y))
        y += im.height + gap
    canvas.save(out_png, format="PNG")


def _find_footer_y(page: fitz.Page) -> float:
    h = float(page.rect.height)
    limit = h - 48.0
    for b in page.get_text("dict")["blocks"]:
        if b["type"] != 0:
            continue
        for ln in b["lines"]:
            ly0 = float(ln["bbox"][1])
            if ly0 < h - 85.0:
                continue
            ltxt = "".join(s["text"] for s in ln["spans"]).strip()
            if "© UCLES" in ltxt or "Principal Examiner" in ltxt:
                limit = min(limit, ly0 - 6.0)
    return limit


def _parse_er_pdf(
    er_path: Path, subject: str, allowed_vars: set[str] | None = None
) -> dict[tuple[str, int], list[dict]]:
    """Return {(variant, qnum): [{file, page, rect}, ...]} for matching paper variants in an ER PDF."""
    doc = fitz.open(er_path)
    er_filename = er_path.name
    # Collect all headings across pages: Paper <subj>/<var> and Question <N>
    events: list[tuple[int, float, str, str]] = []  # (page_idx, y0, kind, value)
    for p_idx in range(len(doc)):
        page = doc[p_idx]
        for b in page.get_text("dict")["blocks"]:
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
                    is_sec_text = (
                        low in {"physics", "chemistry", "economics"}
                        or low.startswith(("key messages", "general comments"))
                    )
                    is_big_bold = any(
                        float(s.get("size", 0)) >= 15.0
                        and ((s.get("flags", 0) & 16) != 0 or "Bold" in s.get("font", ""))
                        for s in ln["spans"]
                    )
                    if is_sec_text or is_big_bold:
                        events.append((p_idx, ly0 - 2.0, "section", ltxt))

    # Filter to Paper 1 variants (11–14), plus Paper 2 variants (21–24) for IGCSE 0625/0620,
    # unless caller specifies allowed_vars explicitly (e.g. Paper 3: 31–34).
    if allowed_vars is None:
        allowed_vars = (
            {"11", "12", "13", "14", "21", "22", "23", "24"}
            if subject in {"0625", "0620"}
            else {"11", "12", "13", "14"}
        )
    result: dict[tuple[str, int], list[dict]] = {}
    cur_var: str | None = None
    q_events: list[tuple[str, int, int, float, int, float]] = []  # (var, qnum, p_start, y_start, p_end, y_end)

    for idx, (p_idx, y0, kind, val) in enumerate(events):
        if kind == "paper":
            cur_var = val if val in allowed_vars else None
            continue
        if kind == "question" and cur_var is not None:
            qnum = int(val)
            if idx + 1 < len(events):
                np_idx, ny0, _, _ = events[idx + 1]
            else:
                np_idx, ny0 = p_idx, _find_footer_y(doc[p_idx])
            q_events.append((cur_var, qnum, p_idx, y0, np_idx, ny0))

    pw = float(doc[0].rect.width) if len(doc) else 595.28
    x0, x1 = 42.0, round(pw - 42.0, 2)

    for var, qnum, p_s, y_s, p_e, y_e in q_events:
        segs: list[dict] = []
        if p_s == p_e:
            y_bot = min(_find_footer_y(doc[p_s]), y_e - 6.0)
            tr = _trim_vertical_whitespace(doc[p_s], x0, max(50.0, y_s - 4.0), x1, y_bot)
            if tr:
                segs.append({"file": er_filename, "page": p_s, "rect": [x0, tr[0], x1, tr[1]]})
        else:
            tr1 = _trim_vertical_whitespace(doc[p_s], x0, max(50.0, y_s - 4.0), x1, _find_footer_y(doc[p_s]))
            if tr1:
                segs.append({"file": er_filename, "page": p_s, "rect": [x0, tr1[0], x1, tr1[1]]})
            if y_e - 6.0 > 60.0:
                tr2 = _trim_vertical_whitespace(doc[p_e], x0, 52.0, x1, min(_find_footer_y(doc[p_e]), y_e - 6.0))
                if tr2:
                    segs.append({"file": er_filename, "page": p_e, "rect": [x0, tr2[0], x1, tr2[1]]})
        if segs:
            result[(var, qnum)] = segs

    doc.close()
    return result


def process_domain(domain: str) -> dict:
    dom_dir = DOMAINS_DIR / domain
    subject = domain.split("_")[1]
    er_dir = dom_dir / "raw" / "er"
    bank_dir = dom_dir / "bank"
    er_crops_dir = dom_dir / "assets" / "er_crops"
    er_crops_dir.mkdir(parents=True, exist_ok=True)

    # Map any deduplicated also_in qids -> canonical bank .md path
    alias_to_md: dict[str, Path] = {}
    for md_p in bank_dir.glob("*.md"):
        txt = md_p.read_text(encoding="utf-8")
        m_hdr = re.match(r"^---\r?\n(.*?)\r?\n---", txt, flags=re.DOTALL)
        if m_hdr:
            meta = yaml.safe_load(m_hdr.group(1)) or {}
            for aid in meta.get("also_in") or []:
                alias_to_md[str(aid)] = md_p

    m_pap_dom = re.search(r"_p(\d+)$", domain)
    allowed_vars: set[str] | None = None
    if m_pap_dom and m_pap_dom.group(1) != "1":
        pnum = m_pap_dom.group(1)
        allowed_vars = {f"{pnum}1", f"{pnum}2", f"{pnum}3", f"{pnum}4"}

    cropped = 0
    for er_path in sorted(er_dir.glob("*.pdf")):
        # e.g. 9702_m23_er.pdf -> season_yy = m23
        m_name = re.match(rf"^{re.escape(subject)}_([msw]\d{{2}})_er\.pdf$", er_path.name)
        if not m_name:
            continue
        season_yy = m_name.group(1)
        er_map = _parse_er_pdf(er_path, subject, allowed_vars=allowed_vars)
        if not er_map:
            continue

        doc = fitz.open(er_path)
        for (var, qnum), segs in er_map.items():
            qid = f"{subject}_{season_yy}_qp_{var}_q{qnum:02d}"
            md_path = bank_dir / f"{qid}.md"
            is_alias = False
            if not md_path.is_file():
                if qid in alias_to_md:
                    md_path = alias_to_md[qid]
                    is_alias = True
                else:
                    continue

            txt = md_path.read_text(encoding="utf-8")
            m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", txt, flags=re.DOTALL)
            if not m:
                continue
            meta = yaml.safe_load(m.group(1)) or {}
            if is_alias and meta.get("er_crop"):
                # Canonical P2 question already has its own ER crop
                continue
            canonical_qid = meta.get("id") or md_path.stem
            out_png = er_crops_dir / f"{canonical_qid}.png"
            _render_er_png(doc, segs, out_png, dpi=250)

            meta["er_crop"] = segs
            yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, default_flow_style=False).strip()
            md_path.write_text(f"---\n{yaml_str}\n---\n{m.group(2)}", encoding="utf-8")
            cropped += 1
        doc.close()

    return {"domain": domain, "er_cropped": cropped}


def main() -> None:
    parser = argparse.ArgumentParser(description="Examiner's Report PDF coordinate extractor and 250 DPI PNG cropper.")
    parser.add_argument("--domain", default="all", help="Domain name or 'all'")
    args = parser.parse_args()
    domains = DEFAULT_DOMAINS if args.domain == "all" else [args.domain]
    for dom in domains:
        res = process_domain(dom)
        print(f"[ER_CROP] {res['domain']}: er_cropped={res['er_cropped']}")


if __name__ == "__main__":
    main()
