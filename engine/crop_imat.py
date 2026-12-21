"""
Crop and ingest IMAT 2011-2022 Chemistry, Physics, and Mathematics MCQs
from domains/_esat_raw/imat/ into esat_chemistry, esat_physics, and esat_math.
"""

import difflib
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pymupdf
import yaml

ROOT_DIR = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT_DIR / "domains"
IMAT_DIR = DOMAINS_DIR / "_esat_raw" / "imat"

sys.path.insert(0, str(ROOT_DIR / "engine"))
import batch_tagger as bt
import matrix_engine as me

DPI = 250
ZOOM = DPI / 72.0

FOOTER_MARKERS = (
    "© UCLES",
    "© Cambridge",
    "IMAT ",
    "[Turn over",
    "BLANK PAGE",
    "END OF TEST",
    "END OF SECTION",
    "thisislocomotive",
)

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
    "nuclear", "nucleus", "ohm", "oscillation", "pendulum", "period",
    "photon", "pivot", "potential", "power", "pressure", "projectile",
    "proton", "pulley", "radiation", "radioactive", "ray", "refraction",
    "refractive", "resistance", "resistor", "rocket", "satellite",
    "series", "parallel", "sound", "specific heat", "speed", "spring",
    "temperature", "tension", "terminal", "thermal", "thermometer",
    "thrust", "torque", "transformer", "transverse", "ultraviolet",
    "upthrust", "vacuum", "velocity", "vertical", "volt", "voltage",
    "voltmeter", "ammeter", "watt", "wave", "wavelength", "weight", "work done",
}

PHYSICS_UNIT_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s*(?:kg|g|mg|N|kN|J|kJ|MJ|W|kW|MW|V|mV|kV|A|mA|Hz|kHz|MHz|Pa|kPa|MPa|°C|K|Ω|m\s*s[-–−]?[12]|m/s|m/s2|km/h|eV|MeV|Bq)\b"
)

CLASSIFY_SYSTEM = (
    "You are an expert IMAT/ESAT curriculum classifier.\n"
    "Classify each question from the IMAT 'Physics and Mathematics' section strictly into "
    "'esat_physics' or 'esat_math'.\n"
    "Return STRICT JSON ONLY: {\"domain\": \"esat_physics\" | \"esat_math\"}."
)


def parse_imat_ak(year: int, qp_doc: pymupdf.Document) -> dict[int, str]:
    if year == 2022:
        txt = "\n".join(p.get_text("text") or "" for p in qp_doc[-2:])
        nums = [int(n) for n in re.findall(r"(?m)^(\d{1,2})\.\s*$", txt)]
        lets = re.findall(r"(?m)^([A-E])\s*$", txt)
        assert len(nums) == 60 and len(lets) == 60, f"2022 AK parse mismatch: {len(nums)} vs {len(lets)}"
        ans_map = dict(zip(nums, lets))
    else:
        ak_path = IMAT_DIR / f"IMAT_{year}_AK.pdf"
        doc = pymupdf.open(ak_path)
        txt = "\n".join(p.get_text("text") or "" for p in doc)
        doc.close()
        pairs = re.findall(r"(?:^|\n|\s)Q?(\d{1,2})[.):\s]+([A-E])\b", txt)
        ans_map = {}
        for q, a in pairs:
            qi = int(q)
            if 1 <= qi <= 80 and qi not in ans_map:
                ans_map[qi] = a
    cnt = Counter(ans_map.values())
    tot = len(ans_map)
    assert tot in (60, 80), f"IMAT {year}: expected 60 or 80 answers, got {tot}"
    assert cnt.get("A", 0) / tot <= 0.50, f"IMAT {year}: failed anti-trap (>50% A)"
    return ans_map


def find_section_pages(doc: pymupdf.Document, year: int) -> tuple[int, int, int]:
    """Return (chem_start_page, pm_start_page, end_page_excl)."""
    if year == 2022:
        return 23, 32, 37  # p.24..p.31 Chem (Q36-50), p.33..p.37 PM (Q51-60), p.38-39 AK
    chem_p, pm_p = None, None
    for i, p in enumerate(doc):
        t = p.get_text("text") or ""
        for line in t.splitlines():
            s = line.strip()
            if chem_p is None and re.fullmatch(r"Chemistry", s, re.I):
                chem_p = i
            elif pm_p is None and re.fullmatch(r"Physics\s+and\s+Mathematics", s, re.I):
                pm_p = i
    assert chem_p is not None and pm_p is not None, f"Missing sections in {year}: chem={chem_p}, pm={pm_p}"
    return chem_p, pm_p, len(doc)


def find_section_anchors(
    doc: pymupdf.Document, start_p: int, end_p: int, total_qs: int
) -> tuple[dict[int, tuple[int, pymupdf.Rect]], dict[int, str]]:
    """Find all question anchors from start_p..end_p-1 in ascending order."""
    # First detect starting question number on start_p..start_p+2
    first_q = None
    for p_idx in range(start_p, min(end_p, start_p + 3)):
        cands = []
        for w in doc[p_idx].get_text("words"):
            x0, y0, x1, y1, txt = w[:5]
            m = re.match(r"^(\d{1,2})(?:$|[A-Za-z])", txt)
            if 18 <= x0 <= 70 and 25 <= y0 <= 780 and m:
                qn = int(m.group(1))
                if 30 <= qn <= total_qs:
                    cands.append((y0, x0, qn))
        cands.sort()
        if cands:
            first_q = cands[0][2]
            break
    assert first_q is not None, f"Could not find first_q from page {start_p}"

    anchors: dict[int, tuple[int, pymupdf.Rect]] = {}
    next_q = first_q
    for p_idx in range(start_p, end_p):
        page = doc[p_idx]
        t = (page.get_text("text") or "").strip()
        if "BLANK PAGE" in t.upper():
            continue
        cands = []
        for w in page.get_text("words"):
            x0, y0, x1, y1, txt = w[:5]
            m = re.match(r"^(\d{1,2})(?:$|[A-Za-z])", txt)
            if 18 <= x0 <= 70 and 25 <= y0 <= 780 and m:
                qn = int(m.group(1))
                q_rect = pymupdf.Rect(x0, y0, x1 if txt.isdigit() else x0 + 13.5, y1)
                cands.append((y0, x0, qn, q_rect))
        cands.sort(key=lambda item: (item[0], item[1]))
        for y0, x0, qn, rect in cands:
            if qn == next_q and qn <= total_qs:
                anchors[qn] = (p_idx, rect)
                next_q += 1
                if next_q > total_qs:
                    break
        if next_q > total_qs:
            break

    assert next_q == total_qs + 1, f"Missing anchors from Q{next_q} (expected up to Q{total_qs})"
    return anchors, {}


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
    scan_rect = pymupdf.Rect(18.0, y_top, 565.0, y_bottom)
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
        if r.x0 >= 18.0 and (content_x0 is None or r.x0 < content_x0):
            content_x0 = r.x0

    if content_x0 is None:
        content_x0 = anchor_x1 + 10.0

    x_left = round(max(18.0, min(content_x0, q_rect.x0) - 2.0), 2)
    if content_x0 >= anchor_x1 + 4.0:
        x_left = round(max(anchor_x1 + 4.0, content_x0 - 2.0), 2)
    hide_rect = pymupdf.Rect(
        round(q_rect.x0 - 2.0, 2),
        round(q_rect.y0 - 2.0, 2),
        round(q_rect.x1 + 2.0, 2),
        round(q_rect.y1 + 2.0, 2),
    )
    return x_left, hide_rect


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


def load_existing_dedup_data() -> tuple[dict[str, list[tuple[str, str, Path]]], dict[str, dict[str, int]]]:
    stems: dict[str, list[tuple[str, str, Path]]] = {
        "esat_math": [],
        "esat_physics": [],
        "esat_chemistry": [],
    }
    dhashes: dict[str, dict[str, int]] = {d: {} for d in stems}
    open_docs: dict[Path, pymupdf.Document] = {}
    try:
        for dom in stems:
            dom_dir = DOMAINS_DIR / dom
            for md in sorted((dom_dir / "bank").glob("*.md")):
                if md.stem.startswith("imat_"):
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
                        parts.append(me._decode_if_shifted(t))
                before_a = re.split(r"(?m)^A(?:\s+|$)", "\n".join(parts), maxsplit=1)[0]
                norm = re.sub(r"[^a-z]+", " ", before_a.lower()).strip()[:260]
                if len(norm) >= 25:
                    stems[dom].append((meta["id"], norm, md))
                png = dom_dir / "assets" / "q_crops" / f"{md.stem}.png"
                if png.is_file():
                    dhashes[dom][meta["id"]] = me.compute_dhash(png)
    finally:
        for d in open_docs.values():
            d.close()
    return stems, dhashes


def write_bank_md(md_path: Path, meta: dict, body: str) -> None:
    yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True).strip()
    md_path.write_text(f"---\n{yaml_str}\n---\n\n{body.strip()}\n", encoding="utf-8")


def main() -> None:
    api_key = bt.load_deepseek_api_key()
    existing_stems, existing_dhashes = load_existing_dedup_data()

    pm_to_classify: list[tuple[str, str]] = []  # (qid, text)
    pending_items: list[dict] = []

    for year in range(2011, 2022):
        qp_path = IMAT_DIR / f"IMAT_{year}_QP.pdf"
        doc = pymupdf.open(qp_path)
        ans_map = parse_imat_ak(year, doc)
        total_qs = len(ans_map)
        chem_p, pm_p, end_p = find_section_pages(doc, year)
        anchors, _ = find_section_anchors(doc, chem_p, end_p, total_qs)
        rel_pdf = f"../_esat_raw/imat/{qp_path.name}"

        for qnum in sorted(anchors):
            p_idx, q_rect = anchors[qnum]
            is_chem = p_idx < pm_p
            x1 = 565.0
            y0 = max(25.0, q_rect.y0 - 4.0)

            crop_segs: list[tuple[int, pymupdf.Rect]] = []
            if qnum < total_qs and (qnum + 1) in anchors:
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
                if np_idx > p_idx and nq_rect is not None and nq_rect.y0 > 85.0:
                    top_txt = (doc[np_idx].get_text("text", clip=pymupdf.Rect(x_left, 35.0, x1, nq_rect.y0 - 6.0)) or "").strip()
                    if len(top_txt) > 10:
                        crop_segs.append((np_idx, pymupdf.Rect(x_left, 35.0, x1, nq_rect.y0 - 6.0)))

            full_txt = "\n".join(doc[p].get_text("text", clip=r) or "" for p, r in crop_segs).strip()
            before_a = re.split(r"(?m)^A(?:\s+|$)", full_txt, maxsplit=1)[0]
            stem_norm = re.sub(r"[^a-z]+", " ", before_a.lower()).strip()[:260]
            qid = f"imat_{year}_q{qnum:02d}"

            item = {
                "qid": qid,
                "year": year,
                "ans": ans_map[qnum],
                "is_chem": is_chem,
                "rel_pdf": rel_pdf,
                "crop_segs": crop_segs,
                "hide_rect": hide_rect,
                "stem_norm": stem_norm,
                "full_txt": full_txt,
                "qp_path": qp_path,
            }
            pending_items.append(item)
            if not is_chem:
                pm_to_classify.append((qid, full_txt))
        doc.close()

    # Classify all Physics & Math items via DeepSeek Flash
    pm_domain_map: dict[str, str] = {}
    def classify_worker(pair):
        qid, txt = pair
        parsed, _ = bt.call_deepseek_tagger(
            CLASSIFY_SYSTEM, [{"type": "text", "text": f"Question ID: {qid}\n\n{txt}"}], api_key
        )
        pred = str(parsed.get("domain", "")).strip()
        if pred not in ("esat_physics", "esat_math"):
            low = txt.lower()
            sc = sum(1 for kw in PHYSICS_KEYWORDS if re.search(rf"\b{re.escape(kw)}\b", low))
            if PHYSICS_UNIT_RE.search(txt):
                sc += 2
            pred = "esat_physics" if sc >= 2 else "esat_math"
        return qid, pred

    with ThreadPoolExecutor(max_workers=12) as ex:
        for qid, pred in ex.map(classify_worker, pm_to_classify):
            pm_domain_map[qid] = pred

    # Write PNGs, dedup, and write YAML
    per_year = {y: {"esat_chemistry": 0, "esat_physics": 0, "esat_math": 0, "dedup": 0} for y in range(2011, 2023)}
    open_docs: dict[Path, pymupdf.Document] = {}
    try:
        for it in pending_items:
            qid = it["qid"]
            dom = "esat_chemistry" if it["is_chem"] else pm_domain_map[qid]
            qp_path = it["qp_path"]
            if qp_path not in open_docs:
                open_docs[qp_path] = pymupdf.open(qp_path)
            doc = open_docs[qp_path]

            dom_dir = DOMAINS_DIR / dom
            out_png = dom_dir / "assets" / "q_crops" / f"{qid}.png"
            render_stitched_png(doc, it["crop_segs"], out_png, it["hide_rect"])
            new_hash = me.compute_dhash(out_png)

            # Dedup by stem similarity >= 0.88 OR dHash Hamming <= 6
            dup_md = None
            if len(it["stem_norm"]) >= 25:
                for cand_qid, cand_stem, cand_md in existing_stems[dom]:
                    if difflib.SequenceMatcher(None, it["stem_norm"], cand_stem).ratio() >= 0.88:
                        dup_md = cand_md
                        break
            if dup_md is None:
                for cand_qid, cand_h in existing_dhashes[dom].items():
                    if (int(new_hash, 16) ^ int(cand_h, 16)).bit_count() <= 6:
                        cand_p = dom_dir / "bank" / f"{cand_qid}.md"
                        if cand_p.is_file():
                            dup_md = cand_p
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
                per_year[it["year"]]["dedup"] += 1
                continue

            hr = it["hide_rect"]
            meta = {
                "id": qid,
                "domain": dom,
                "series": "imat",
                "year": it["year"],
                "format": "mcq",
                "choices_count": 5,
                "answer": it["ans"],
                "out_of_spec": False,
                "syllabus": [],
                "crop": [
                    {
                        "file": it["rel_pdf"],
                        "page": seg_p,
                        "rect": [round(r.x0, 2), round(r.y0, 2), round(r.x1, 2), round(r.y1, 2)],
                    }
                    for seg_p, r in it["crop_segs"]
                ],
                "hide_rect": [round(hr.x0, 2), round(hr.y0, 2), round(hr.x1, 2), round(hr.y1, 2)],
            }
            out_md = dom_dir / "bank" / f"{qid}.md"
            write_bank_md(out_md, meta, f"![{qid}.png](../assets/q_crops/{qid}.png)")
            per_year[it["year"]][dom] += 1
    finally:
        for d in open_docs.values():
            d.close()

    print("\n=== CROP_IMAT PER-YEAR SUMMARY ===")
    tot_c = tot_p = tot_m = tot_d = 0
    for y in range(2011, 2022):
        s = per_year[y]
        tot_c += s["esat_chemistry"]
        tot_p += s["esat_physics"]
        tot_m += s["esat_math"]
        tot_d += s["dedup"]
        print(f"  {y}: chem={s['esat_chemistry']:>2}, phys={s['esat_physics']:>2}, math={s['esat_math']:>2}, dedup={s['dedup']}")
    print(f"TOTAL ADDED: chem={tot_c}, phys={tot_p}, math={tot_m} (dedup={tot_d})")


if __name__ == "__main__":
    main()
