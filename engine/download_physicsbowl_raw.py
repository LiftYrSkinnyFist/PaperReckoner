"""
Download official AAPT PhysicsBowl Exam and Solutions PDFs (2007-2026, skipping
cancelled 2020) from https://www.aapt.org/Programs/PhysicsBowl/printexams.cfm
into domains/physics_bowl/raw/{qp,sol}/.
"""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

PAGE_URL = "https://www.aapt.org/Programs/PhysicsBowl/printexams.cfm"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}

ROOT_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT_DIR / "domains" / "physics_bowl" / "raw"
QP_DIR = RAW_DIR / "qp"
SOL_DIR = RAW_DIR / "sol"

YEAR_4_RE = re.compile(r"\b(20(?:0[7-9]|1[0-9]|2[0-6]))\b")
YEAR_4_LOOSE_RE = re.compile(r"(20(?:0[7-9]|1[0-9]|2[0-6]))")
YEAR_2_PB_RE = re.compile(r"(?:PB-Exam-|PB)(\d{2})(?:-|\b)", re.IGNORECASE)


def is_valid_pdf(path: Path) -> bool:
    """Return True if path exists, is > 10 KB, and starts with %PDF-."""
    if not path.is_file() or path.stat().st_size <= 10 * 1024:
        return False
    try:
        with path.open("rb") as f:
            return f.read(5) == b"%PDF-"
    except OSError:
        return False


def extract_year(href: str, context_text: str, last_qp_year: int | None) -> int | None:
    """Extract 4-digit exam year (2007-2026) from href, context text, or paired QP year."""
    m = YEAR_4_LOOSE_RE.search(href)
    if m:
        return int(m.group(1))
    m2 = YEAR_2_PB_RE.search(href)
    if m2:
        yr = 2000 + int(m2.group(1))
        if 2007 <= yr <= 2026:
            return yr
    m_ctx = YEAR_4_RE.search(context_text)
    if m_ctx:
        return int(m_ctx.group(1))
    if last_qp_year is not None:
        return last_qp_year
    return None


def discover_pdfs(html: str) -> list[tuple[int, str, str]]:
    """Return sorted list of (year, kind ['qp'|'sol'], absolute_url)."""
    soup = BeautifulSoup(html, "html.parser")
    results: dict[tuple[int, str], str] = {}
    last_qp_year: int | None = None

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        low_href = href.lower()
        if "/programs/physicsbowl/upload/" not in low_href or not low_href.endswith(".pdf"):
            continue

        link_text = a.get_text(" ", strip=True).lower()
        if "solution" in link_text or "solution" in low_href or "answers" in low_href:
            kind = "sol"
        elif "exam" in link_text or "physicsbowl" in low_href or "pb-exam" in low_href:
            kind = "qp"
        else:
            continue

        parent_text = a.parent.get_text(" ", strip=True) if a.parent else ""
        year = extract_year(href, parent_text, last_qp_year if kind == "sol" else None)
        if year is None or year == 2020 or not (2007 <= year <= 2026):
            continue

        if kind == "qp":
            last_qp_year = year

        abs_url = urljoin(PAGE_URL, href)
        results[(year, kind)] = abs_url

    return [(yr, kind, url) for (yr, kind), url in sorted(results.items())]


def main() -> None:
    QP_DIR.mkdir(parents=True, exist_ok=True)
    SOL_DIR.mkdir(parents=True, exist_ok=True)

    sess = requests.Session()
    resp = sess.get(PAGE_URL, headers=HEADERS, timeout=30)
    resp.raise_for_status()

    items = discover_pdfs(resp.text)
    print(f"Discovered {len(items)} PhysicsBowl PDFs from AAPT.")

    downloaded = 0
    skipped = 0
    failed: list[tuple[int, str, str, str]] = []

    for year, kind, url in items:
        dest_dir = QP_DIR if kind == "qp" else SOL_DIR
        dest = dest_dir / f"pb_{year}_{kind}.pdf"

        if is_valid_pdf(dest):
            skipped += 1
            print(f"[SKIP] {dest.name} ({dest.stat().st_size:,} bytes)")
            continue

        try:
            r = sess.get(url, headers=HEADERS, timeout=60, stream=True)
            r.raise_for_status()
            tmp = dest.with_suffix(".pdf.tmp")
            with tmp.open("wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
            if not is_valid_pdf(tmp):
                size = tmp.stat().st_size if tmp.exists() else 0
                tmp.unlink(missing_ok=True)
                raise ValueError(f"Invalid PDF payload ({size} bytes)")
            tmp.replace(dest)
            downloaded += 1
            print(f"[OK]   {dest.name} ({dest.stat().st_size:,} bytes)")
        except Exception as exc:
            failed.append((year, kind, url, str(exc)))
            print(f"[FAIL] {dest.name} <- {url}: {exc}")

    print(f"\nSummary: {downloaded} downloaded, {skipped} skipped, {len(failed)} failed.")
    if failed:
        print("Failed URLs:")
        for year, kind, url, err in failed:
            print(f"  - {year} {kind}: {url} ({err})")


if __name__ == "__main__":
    main()
