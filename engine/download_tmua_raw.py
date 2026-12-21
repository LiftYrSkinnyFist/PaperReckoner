"""
Download official UAT-UK TMUA specification, logic/proof & mathematics notes,
and 2016-2023 + early specimen Paper 1 & Paper 2 past papers (QPs, Answer Keys,
and Worked Answers) into domains/tmua/raw/.
"""

import os
import re
from pathlib import Path
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

PAGES = [
    "https://esat-tmua.ac.uk/prepare/",
    "https://esat-tmua.ac.uk/tmua-preparation-materials/",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

ROOT_DIR = Path(__file__).resolve().parent.parent / "domains" / "tmua" / "raw"
SPEC_DIR = ROOT_DIR / "spec"
PAPERS_DIR = ROOT_DIR / "papers"

YEARS_RE = re.compile(r"20(1[6-9]|2[0-3])")


def classify_link(text: str, url: str) -> Path | None:
    """Return destination directory for a relevant TMUA PDF link, or None to skip."""
    filename = os.path.basename(urlparse(url).path)
    low_name = filename.lower()
    low_text = text.lower()

    if not low_name.endswith(".pdf"):
        return None

    # 1. Spec & Notes (skip ESAT-only and TARA)
    if any(
        k in low_name
        for k in (
            "tmua_content_specification",
            "notes_on_logic_and_proof",
            "notes_on_mathematics_-for_tmua",
        )
    ):
        return SPEC_DIR

    if low_text in {
        "tmua specification",
        "notes on mathematics",
    } or "notes on logic and proof" in low_text:
        return SPEC_DIR

    # 2. TMUA Past Papers 2016-2023 and Early Specimen (QPs, Worked Answers, Answer Keys)
    if "tmua" in low_name and (YEARS_RE.search(low_name) or "specimen" in low_name):
        return PAPERS_DIR

    return None


def scrape_pdf_links(session: requests.Session) -> dict[str, Path]:
    """Scrape all relevant TMUA PDF URLs mapped to their target folder."""
    targets: dict[str, Path] = {}
    for page_url in PAGES:
        resp = session.get(page_url, headers=HEADERS, timeout=30)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if ".pdf" not in href.lower():
                continue
            text = a.get_text(" ", strip=True)
            dest_dir = classify_link(text, href)
            if dest_dir is not None:
                targets[href] = dest_dir
    return targets


def download_all() -> None:
    for d in (SPEC_DIR, PAPERS_DIR):
        d.mkdir(parents=True, exist_ok=True)

    session = requests.Session()
    targets = scrape_pdf_links(session)
    print(f"Discovered {len(targets)} relevant TMUA PDFs.")

    downloaded = 0
    skipped = 0
    failed: list[tuple[str, str]] = []

    for url, dest_dir in sorted(targets.items(), key=lambda x: (str(x[1]), x[0])):
        filename = os.path.basename(urlparse(url).path)
        dest_path = dest_dir / filename

        if dest_path.exists() and dest_path.stat().st_size > 0:
            skipped += 1
            print(f"[SKIP] {dest_dir.name}/{filename} ({dest_path.stat().st_size} bytes)")
            continue

        try:
            resp = session.get(url, headers=HEADERS, timeout=60, stream=True)
            resp.raise_for_status()
            tmp_path = dest_path.with_suffix(".pdf.tmp")
            with open(tmp_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
            tmp_path.replace(dest_path)
            size = dest_path.stat().st_size
            downloaded += 1
            print(f"[OK]   {dest_dir.name}/{filename} ({size} bytes)")
        except Exception as exc:
            failed.append((url, str(exc)))
            print(f"[FAIL] {url} -> {exc}")

    print(f"\nSummary: downloaded={downloaded}, skipped={skipped}, failed={len(failed)}")
    if failed:
        print("Failed URLs:")
        for url, err in failed:
            print(f"  - {url}: {err}")


if __name__ == "__main__":
    download_all()
