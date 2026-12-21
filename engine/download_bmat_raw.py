"""
Download BMAT Section 2 Question Papers and Answer Keys (2009-2022 + Specimen)
from Physics & Maths Tutor into domains/_esat_raw/bmat/.
"""

import os
import re
from pathlib import Path
from urllib.parse import unquote, urlparse

import requests
from bs4 import BeautifulSoup

PAGE_URL = "https://www.physicsandmathstutor.com/admissions/bmat/papers/"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

DEST_DIR = Path(__file__).resolve().parent.parent / "domains" / "_esat_raw" / "bmat"
YEARS_RE = re.compile(r"\b20(09|1[0-9]|2[0-2])\b")


def classify_bmat_url(url: str) -> str | None:
    """Return target filename if URL is a relevant BMAT Section 2 PDF, else None."""
    decoded = unquote(url)
    low = decoded.lower()
    if not low.endswith(".pdf"):
        return None
    if "pmt-mock" in low or "section-1" in low or "section-3" in low:
        return None
    if "answer sheet" in low or "question sheet" in low:
        return None

    base = os.path.basename(urlparse(decoded).path)
    if "/specimen/" in low and "section 2" in low:
        if any(k in low for k in ("question paper", "answer key", "explained answers")):
            return "BMAT_Specimen_" + base.replace("BMAT ", "").replace(" ", "_")

    if "/section-2/" in low and YEARS_RE.search(base):
        if any(k in low for k in ("question paper", "answer key", "question key")):
            return base.replace(" ", "_")

    return None


def main() -> None:
    DEST_DIR.mkdir(parents=True, exist_ok=True)
    sess = requests.Session()
    resp = sess.get(PAGE_URL, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    targets: dict[str, str] = {}  # filename -> url
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        fname = classify_bmat_url(href)
        if fname:
            targets[fname] = href

    print(f"Discovered {len(targets)} relevant BMAT Section 2 PDFs.")
    downloaded = 0
    skipped = 0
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
    if failed:
        print("Failed URLs:")
        for url, err in failed:
            print(f"  - {url}: {err}")


if __name__ == "__main__":
    main()
