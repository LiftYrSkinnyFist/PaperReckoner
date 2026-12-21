"""
Crop and ingest all 2016-2023 NSAA & ENGAA Question Papers and Answer Keys
from domains/_esat_raw/ into esat_math, esat_physics, and esat_chemistry.
"""

import difflib
import re
from pathlib import Path

import pymupdf
import yaml

ROOT_DIR = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT_DIR / "domains"
RAW_DIR = DOMAINS_DIR / "_esat_raw"

DPI = 250
ZOOM = DPI / 72.0

PHYSICS_KEYWORDS = {
    "acceleration", "ampere", "amplitude", "battery", "capacitor", "charge",
    "circuit", "coil", "collision", "conduction", "conductor", "convection",
    "coulomb", "current", "decay", "density", "diffraction", "diode",
    "displacement", "efficiency", "elastic", "electric", "electrical",
    "electromagnetic", "electron", "emf", "energy", "equilibrium", "filament",
    "force", "frequency", "friction", "fulcrum", "fuse", "gamma", "gas",
    "gravitational", "gravity", "half-life", "heat", "hertz", "horizontal",
    "impulse", "inelastic", "inertia", "infrared", "insulator", "intensity",
    "interference", "internal resistance", "ionising", "isotope", "joule",
    "kelvin", "kinetic", "latent", "lens", "lever", "light", "liquid",
    "load", "longitudinal", "magnet", "magnetic", "mass", "mechanical",
    "melting", "momentum", "moment", "motor", "neutron", "newton",
    "nuclear", "nucleus", "ohm", "oscillation", "parachutist", "pendulum",
    "period", "photon", "pivot", "potential", "power", "pressure",
    "projectile", "proton", "pulley", "radiation", "radioactive", "ray",
    "refraction", "refractive", "resistance", "resistor", "rocket",
    "satellite", "series", "parallel", "sound", "specific heat", "speed",
    "spring", "stationary wave", "stress", "strain", "temperature", "tension",
    "terminal", "thermal", "thermometer", "thrust", "torque", "transformer",
    "transverse", "ultraviolet", "upthrust", "uranium", "vacuum", "velocity",
    "vertical", "volt", "voltage", "voltmeter", "ammeter", "watt", "wave",
    "wavelength", "weight", "work done",
}

PHYSICS_UNIT_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:kg|g|mg|N|kN|J|kJ|MJ|W|kW|MW|V|mV|kV|A|mA|Hz|kHz|MHz|Pa|kPa|MPa|°C|K|Ω|m\s*s[-–−]?[12]|m/s|m/s2|km/h|eV|MeV|Bq)\b"
)


def parse_answer_key(ak_path: Path) -> dict[int, str]:
    doc = pymupdf.open(ak_path)
    txt = "\n".join(p.get_text("text") or "" for p in doc)
    doc.close()
    pairs = re.findall(r"(?:^|\n)\s*Q?(\d{1,3})\s+([A-H])\b", txt)
    ans_map = {int(q): a for q, a in pairs}
    assert ans_map, f"Failed to parse answer key: {ak_path}"
    expected_n = max(ans_map)
    missing = [i for i in range(1, expected_n + 1) if i not in ans_map]
    assert not missing, f"Missing answers in {ak_path.name}: {missing}"
    return ans_map


def detect_page_parts(doc: pymupdf.Document) -> dict[int, str]:
    """Map 0-based page index -> Part letter ('A', 'B', 'C', 'D', 'E')."""
    page_part: dict[int, str] = {}
    current_part = "A"
    for idx, page in enumerate(doc):
        if idx == 0:
            continue
        txt = page.get_text("text") or ""
        lines = [l.strip() for l in txt.splitlines() if l.strip()]
        # Check top lines for PART X header (exclude Table of Contents on p.2/p.3 with dots '....')
        for l in lines[:4]:
            if "..." in l:
                continue
            m = re.match(r"^PART\s+([A-E])\b", l, re.I)
            if m:
                current_part = m.group(1).upper()
                break
        page_part[idx] = current_part
    return page_part


def is_divider_or_blank_page(page: pymupdf.Page) -> bool:
    txt = (page.get_text("text") or "").strip()
    if len(txt) < 30:
        return True
    if "BLANK PAGE" in txt.upper():
        return True
    # Part divider page (has PART X and instructions/NOTE, no question options)
    lines = [l.strip() for l in txt.splitlines() if l.strip()]
    has_part = any(re.match(r"^PART\s+[A-E]\b", l, re.I) and "..." not in l for l in lines[:5])
    if has_part and ("THIS PAGE" in txt.upper() or "MINUTES" in txt.upper() or "NOTE:" in txt.upper() or len(lines) < 12):
        # Verify no question options A..E on page
        if not re.search(r"(?m)^[A-H](?:\s+|$)", txt):
            return True
    return False


def find_question_anchors(doc: pymupdf.Document, total_qs: int) -> dict[int, tuple[int, pymupdf.Rect]]:
    """
    Find exact (page_idx, word_rect) for questions 1..total_qs in ascending order.
    """
    anchors: dict[int, tuple[int, pymupdf.Rect]] = {}
    next_q = 1
    for p_idx, page in enumerate(doc):
        if p_idx == 0 or is_divider_or_blank_page(page):
            continue
        # Skip TOC page if present (only in first 3 pages)
        ptxt = page.get_text("text") or ""
        if p_idx <= 2 and ("CONTENTS" in ptxt.upper() or "...." in ptxt):
            continue

        words = page.get_text("words")
        # Sort top-to-bottom, left-to-right
        candidates = []
        for w in words:
            x0, y0, x1, y1, txt = w[:5]
            if 35 <= x0 <= 85 and 58 <= y0 <= 780 and re.fullmatch(r"\d{1,2}", txt):
                candidates.append((y0, x0, int(txt), pymupdf.Rect(x0, y0, x1, y1)))
        candidates.sort(key=lambda item: (item[0], item[1]))

        for y0, x0, qnum, rect in candidates:
            if qnum == next_q:
                anchors[qnum] = (p_idx, rect)
                next_q += 1
                if next_q > total_qs:
                    break
        if next_q > total_qs:
            break

    assert len(anchors) == total_qs, (
        f"Expected {total_qs} question anchors, found {len(anchors)}. "
        f"Missing from Q{next_q}"
    )
    return anchors


def page_content_bottom(page: pymupdf.Page, min_y: float) -> float:
    """Find bottom y of actual question content above footer (y < 780)."""
    max_y = min_y + 40.0
    for b in page.get_text("blocks"):
        x0, y0, x1, y1, txt, _, btype = b
        if y0 >= 780 or y1 <= min_y:
            continue
        s = (txt or "").strip() if btype == 0 else ""
        if s and any(f in s for f in ("© UCLES", "© Cambridge", "[Turn over", "END OF TEST")):
            continue
        if y1 > max_y and y1 < 785:
            max_y = y1
    for d in page.get_drawings():
        r = d.get("rect")
        if r and r.y0 > min_y and r.y1 < 780 and r.height < 600:
            if r.y1 > max_y:
                max_y = r.y1
    return min(780.0, max_y + 8.0)


def check_cross_out(page: pymupdf.Page, q_rect: pymupdf.Rect) -> bool:
    """Detect UAT-UK vector cross-out drawing intersecting the question-number bbox."""
    padded = pymupdf.Rect(q_rect.x0 - 4, q_rect.y0 - 4, q_rect.x1 + 4, q_rect.y1 + 4)
    for d in page.get_drawings():
        r = d.get("rect")
        if not r:
            continue
        # Cross-out is a small localized mark (not a full-page border or diagram frame)
        if 4 <= r.width <= 35 and 4 <= r.height <= 35:
            if padded.intersects(r):
                return True
    return False


def compute_x_left(page: pymupdf.Page, q_rect: pymupdf.Rect, y_top: float, y_bottom: float) -> float:
    """
    Compute trimmed left x-coordinate strictly to the right of the question-number
    anchor (and any cross-out strokes over it), while preserving left-protruding
    diagrams, images, and option letters.
    """
    anchor_x1 = q_rect.x1
    ay0, ay1 = q_rect.y0 - 3.0, q_rect.y1 + 3.0
    scan_rect = pymupdf.Rect(35.0, y_top, 555.0, y_bottom)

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

    # Check images & non-anchor drawings inside [y_top, y_bottom]
    for b in page.get_text("blocks", clip=scan_rect):
        bx0, by0, bx1, by1, _, _, btype = b
        if btype == 1:  # image block
            if content_x0 is None or bx0 < content_x0:
                content_x0 = bx0

    for d in page.get_drawings():
        r = d.get("rect")
        if not r or r.y1 <= y_top or r.y0 >= y_bottom or r.x1 <= 35.0 or r.x0 >= 555.0:
            continue
        if r.height > 600:
            continue
        if r.x1 <= anchor_x1 + 3.0 and r.y1 >= ay0 and r.y0 <= ay1:
            continue
        if r.x0 >= 35.0:
            if content_x0 is None or r.x0 < content_x0:
                content_x0 = r.x0

    if stem_x0 is None:
        stem_x0 = anchor_x1 + 12.0
    if content_x0 is None:
        content_x0 = stem_x0

    return round(max(anchor_x1 + 4.0, min(stem_x0, content_x0) - 2.0), 2)


def detect_choices_count(doc: pymupdf.Document, crop_segs: list[tuple[int, pymupdf.Rect]], answer: str) -> int:
    max_ord = ord(answer) - ord("A") + 1
    for p_idx, rect in crop_segs:
        page = doc[p_idx]
        for w in page.get_text("words", clip=rect):
            x0, y0, x1, y1, txt = w[:5]
            if re.fullmatch(r"[A-H]", txt):
                # Option letters sit at left margin (x0 < 95) or in multi-column option tables
                if x0 < 95 or y0 > rect.y0 + 30:
                    # Check if followed on same line by space/text or table cell
                    max_ord = max(max_ord, ord(txt) - ord("A") + 1)
    return max(4, min(8, max_ord))


def extract_stem_norm(doc: pymupdf.Document, crop_segs: list[tuple[int, pymupdf.Rect]]) -> str:
    txt_parts = []
    for p_idx, rect in crop_segs:
        txt_parts.append(doc[p_idx].get_text("text", clip=rect) or "")
    full = "\n".join(txt_parts)
    # Strip leading question number
    full = re.sub(r"^\s*\d{1,2}\s+", "", full)
    # Take text before option A
    before_a = re.split(r"(?m)^A(?:\s+|$)", full, maxsplit=1)[0]
    return re.sub(r"[^a-z]+", " ", before_a.lower()).strip()[:260]


def classify_mixed_math_physics(doc: pymupdf.Document, crop_segs: list[tuple[int, pymupdf.Rect]]) -> str:
    full = "\n".join((doc[p_idx].get_text("text", clip=rect) or "") for p_idx, rect in crop_segs)
    low = full.lower()
    score = 0
    for kw in PHYSICS_KEYWORDS:
        if re.search(rf"\b{re.escape(kw)}\b", low):
            score += 1
    if PHYSICS_UNIT_RE.search(full):
        score += 2
    return "esat_physics" if score >= 2 else "esat_math"


def render_stitched_png(doc: pymupdf.Document, crop_segs: list[tuple[int, pymupdf.Rect]], out_png: Path) -> None:
    pixes = [doc[p_idx].get_pixmap(matrix=pymupdf.Matrix(ZOOM, ZOOM), clip=rect, alpha=False) for p_idx, rect in crop_segs]
    if len(pixes) == 1:
        pixes[0].save(str(out_png))
        return
    width = max(px.width for px in pixes)
    height = sum(px.height for px in pixes)
    out = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), False)
    out.set_rect(out.irect, (255, 255, 255))
    y_off = 0
    for px in pixes:
        px_rect = pymupdf.IRect(0, y_off, px.width, y_off + px.height)
        out.copy(px, px_rect)
        y_off += px.height
    out.save(str(out_png))


def write_bank_md(md_path: Path, meta: dict, qid: str) -> None:
    yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    content = f"---\n{yaml_str}\n---\n\n![{qid}.png](../assets/q_crops/{qid}.png)\n"
    md_path.write_text(content, encoding="utf-8")


def process_paper(
    exam: str,
    year: int,
    qp_path: Path,
    ak_path: Path,
    ingested_stems: list[tuple[str, str, str, Path]],
    stats: dict,
):
    ans_map = parse_answer_key(ak_path)
    total_qs = len(ans_map)
    doc = pymupdf.open(qp_path)
    page_parts = detect_page_parts(doc)
    anchors = find_question_anchors(doc, total_qs)

    rel_pdf = f"../_esat_raw/{exam}/{qp_path.name}"
    series = f"{exam}_s1"

    for qnum in range(1, total_qs + 1):
        p_idx, q_rect = anchors[qnum]
        part = page_parts.get(p_idx, "A")

        # Skip NSAA Part D (Biology)
        if exam == "nsaa" and part == "D":
            stats["skipped_bio"] += 1
            continue

        # Determine crop segment(s)
        x1 = 555.0
        y0 = max(56.0, q_rect.y0 - 4.0)

        if qnum < total_qs:
            np_idx, nq_rect = anchors[qnum + 1]
        else:
            np_idx, nq_rect = p_idx + 1, None

        crop_segs: list[tuple[int, pymupdf.Rect]] = []
        if np_idx == p_idx and nq_rect is not None:
            y1 = max(y0 + 30.0, nq_rect.y0 - 6.0)
            x_left = compute_x_left(doc[p_idx], q_rect, y0, y1)
            crop_segs.append((p_idx, pymupdf.Rect(x_left, y0, x1, y1)))
        else:
            y1 = page_content_bottom(doc[p_idx], y0)
            x_left = compute_x_left(doc[p_idx], q_rect, y0, y1)
            crop_segs.append((p_idx, pymupdf.Rect(x_left, y0, x1, y1)))
            # Check if question spills onto next page before next_q
            if qnum < total_qs and np_idx > p_idx and nq_rect is not None:
                if nq_rect.y0 > 95.0 and not is_divider_or_blank_page(doc[np_idx]):
                    # Check if there is non-header text above nq_rect
                    top_txt = (doc[np_idx].get_text("text", clip=pymupdf.Rect(x_left, 58.0, x1, nq_rect.y0 - 6.0)) or "").strip()
                    if len(top_txt) > 10:
                        crop_segs.append((np_idx, pymupdf.Rect(x_left, 58.0, x1, nq_rect.y0 - 6.0)))

        ans = ans_map[qnum]
        out_of_spec = False
        if (exam == "engaa" and part == "B") or (exam == "nsaa" and part == "E"):
            out_of_spec = check_cross_out(doc[p_idx], q_rect)

        choices_count = detect_choices_count(doc, crop_segs, ans)
        stem_norm = extract_stem_norm(doc, crop_segs)
        qid = f"{exam}_{year}_q{qnum:02d}"

        # Deduplicate ENGAA against already-ingested NSAA questions
        if exam == "engaa" and len(stem_norm) >= 25:
            best_r = 0.0
            best_match = None
            for cand_qid, cand_dom, cand_stem, cand_md in ingested_stems:
                if f"_{year}_" not in cand_qid:
                    continue
                r = difflib.SequenceMatcher(None, stem_norm, cand_stem).ratio()
                if r > best_r:
                    best_r = r
                    best_match = (cand_qid, cand_dom, cand_md)
            if best_r >= 0.88 and best_match is not None:
                cand_qid, cand_dom, cand_md = best_match
                raw_md = cand_md.read_text(encoding="utf-8")
                m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", raw_md, re.DOTALL)
                if m:
                    c_meta = yaml.safe_load(m.group(1))
                    also = c_meta.get("also_in") or []
                    if qid not in also:
                        also.append(qid)
                    c_meta["also_in"] = also
                    write_bank_md(cand_md, c_meta, cand_qid)
                    stats[cand_dom]["dedup"] += 1
                    continue

        # Route to target domain
        needs_verify = False
        if exam == "nsaa":
            if part == "A":
                domain = "esat_math"
            elif part == "B":
                domain = "esat_physics"
            elif part == "C":
                domain = "esat_chemistry"
            elif part == "E":
                domain = classify_mixed_math_physics(doc, crop_segs)
                needs_verify = True
            else:
                continue
        else:
            domain = classify_mixed_math_physics(doc, crop_segs)
            needs_verify = True

        dom_dir = DOMAINS_DIR / domain
        png_path = dom_dir / "assets" / "q_crops" / f"{qid}.png"
        md_path = dom_dir / "bank" / f"{qid}.md"

        render_stitched_png(doc, crop_segs, png_path)

        meta = {
            "id": qid,
            "domain": domain,
            "series": series,
            "year": year,
            "choices_count": choices_count,
            "answer": ans,
            "out_of_spec": out_of_spec,
        }
        if needs_verify:
            meta["needs_domain_verify"] = True
        meta["syllabus"] = []
        meta["crop"] = [
            {
                "file": rel_pdf,
                "page": seg_p,
                "rect": [round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2)],
            }
            for seg_p, r in crop_segs
        ]

        write_bank_md(md_path, meta, qid)
        ingested_stems.append((qid, domain, stem_norm, md_path))

        dstats = stats[domain]
        dstats["total"] += 1
        if out_of_spec:
            dstats["oos"] += 1
        if needs_verify:
            dstats["verify"] += 1
        dstats["choices"][choices_count] = dstats["choices"].get(choices_count, 0) + 1

    doc.close()


def main():
    for dom in ("esat_math", "esat_physics", "esat_chemistry"):
        for f in (DOMAINS_DIR / dom / "bank").glob("*.md"):
            f.unlink()
        for f in (DOMAINS_DIR / dom / "assets" / "q_crops").glob("*.png"):
            f.unlink()

    stats = {
        "esat_math": {"total": 0, "dedup": 0, "oos": 0, "verify": 0, "choices": {}},
        "esat_physics": {"total": 0, "dedup": 0, "oos": 0, "verify": 0, "choices": {}},
        "esat_chemistry": {"total": 0, "dedup": 0, "oos": 0, "verify": 0, "choices": {}},
        "skipped_bio": 0,
    }
    ingested_stems: list[tuple[str, str, str, Path]] = []

    for exam in ("nsaa", "engaa"):
        for year in range(2016, 2024):
            tag = exam.upper()
            qp = RAW_DIR / exam / f"{tag}_{year}_S1_QuestionPaper.pdf"
            ak = RAW_DIR / exam / f"{tag}_{year}_S1_AnswerKey.pdf"
            process_paper(exam, year, qp, ak, ingested_stems, stats)
            print(f"[OK] {tag} {year}")

    print("\n=== CROP_ESAT SUMMARY ===")
    print(f"Skipped NSAA Biology (Part D): {stats['skipped_bio']}")
    for dom in ("esat_math", "esat_physics", "esat_chemistry"):
        s = stats[dom]
        print(
            f"{dom}: unique={s['total']}, deduplicated={s['dedup']}, "
            f"out_of_spec={s['oos']}, needs_domain_verify={s['verify']}, "
            f"choices={dict(sorted(s['choices'].items()))}"
        )


if __name__ == "__main__":
    main()
