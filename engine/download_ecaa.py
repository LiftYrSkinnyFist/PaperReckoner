"""
Download ECAA Section 1 Question Papers and Answer Keys (2016-2021 + Specimen)
from Physics & Maths Tutor into domains/_esat_raw/ecaa/.
Skips Section 2 (Essays) and Answer Sheets.
"""

import os
import re
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests
from bs4 import BeautifulSoup

PAGE_URL = "https://www.physicsandmathstutor.com/admissions/ecaa/"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

DEST_DIR = Path(__file__).resolve().parent.parent / "domains" / "_esat_raw" / "ecaa"


def classify_ecaa_url(url: str) -> str | None:
    decoded = unquote(url)
    low = decoded.lower()
    if not low.endswith(".pdf"):
        return None
    if "section 2" in low or "answer sheet" in low or "specification" in low or "solutions" in low:
        return None
    if "section 1" not in low:
        return None
    base = os.path.basename(urlparse(decoded).path)
    return base.replace(" ", "_")


def main() -> None:
    DEST_DIR.mkdir(parents=True, exist_ok=True)
    sess = requests.Session()
    resp = sess.get(PAGE_URL, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    targets: dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        fname = classify_ecaa_url(href)
        if fname:
            targets[fname] = href

    # Also probe PMT for 2021 Answer Key directly in case it exists in Answer-Keys/
    ak_2021_cand = "https://pmt.physicsandmathstutor.com/download/Admissions/ECAA/Answer-Keys/ECAA 2021 Section 1 Answer Key.pdf"
    if "ECAA_2021_Section_1_Answer_Key.pdf" not in targets:
        try:
            r_probe = sess.head(ak_2021_cand, headers=HEADERS, timeout=15)
            if r_probe.status_code == 200:
                targets["ECAA_2021_Section_1_Answer_Key.pdf"] = ak_2021_cand
        except Exception:
            pass

    print(f"Discovered {len(targets)} ECAA Section 1 PDFs.")
    downloaded = skipped = 0
    failed: list[tuple[str, str]] = []
    for fname, url in sorted(targets.items()):
        dest = DEST_DIR / fname
        if dest.exists() and dest.stat().st_size > 0:
            skipped += 1
            print(f"[SKIP] {fname} ({dest.stat().st_size} bytes)")
            continue
        try:
            r = sess.get(url, headers=HEADERS, timeout=60, stream=True)
            r.raise_for_status()
            tmp = dest.with_suffix(".pdf.tmp")
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
            tmp.replace(dest)
            downloaded += 1
            print(f"[OK]   {fname} ({dest.stat().st_size} bytes)")
        except Exception as exc:
            failed.append((url, str(exc)))
            print(f"[FAIL] {url} -> {exc}")

    print(f"\nSummary: downloaded={downloaded}, skipped={skipped}, failed={len(failed)}")


if __name__ == "__main__":
    main()
