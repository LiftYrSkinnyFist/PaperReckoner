"""
Download IMAT 2011-2022 Past Papers and Answer Keys into domains/_esat_raw/imat/
and verify A-E answer distribution (rejecting unrandomized all-A master PDFs).
"""

import re
from collections import Counter
from pathlib import Path

import pymupdf
import requests
from bs4 import BeautifulSoup

LOCOMOTIVE_URL = "https://thisislocomotive.com/imat-past-papers/"
ENTERMED_URL = "https://entermedschool.com/imat-papers"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

DEST_DIR = Path(__file__).resolve().parent.parent / "domains" / "_esat_raw" / "imat"
YEARS = list(range(2011, 2023))


def scrape_locomotive(sess: requests.Session) -> dict[int, dict[str, str]]:
    resp = sess.get(LOCOMOTIVE_URL, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")
    by_year: dict[int, dict[str, str]] = {y: {} for y in YEARS}

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href.lower().endswith(".pdf"):
            continue
        m_y = re.search(r"(201[1-9]|202[0-2])", href)
        if not m_y:
            continue
        yr = int(m_y.group(1))
        low = href.lower()
        if "key" in low:
            by_year[yr]["ak"] = href
        elif "imat-" in low:
            by_year[yr]["qp"] = href
    return by_year


def download_file(sess: requests.Session, url: str, dest: Path) -> None:
    if dest.exists() and dest.stat().st_size > 0:
        print(f"[SKIP] {dest.name} ({dest.stat().st_size} bytes)")
        return
    r = sess.get(url, headers=HEADERS, timeout=60, stream=True)
    r.raise_for_status()
    tmp = dest.with_suffix(".pdf.tmp")
    with open(tmp, "wb") as f:
        for chunk in r.iter_content(chunk_size=65536):
            if chunk:
                f.write(chunk)
    tmp.replace(dest)
    print(f"[OK]   {dest.name} ({dest.stat().st_size} bytes)")


def check_ak_distribution(ak_path: Path, year: int) -> dict[str, int]:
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
    total = sum(cnt.values())
    a_ratio = (cnt.get("A", 0) / total) if total else 1.0
    print(f"  AK {year}: parsed={total}, dist={dict(sorted(cnt.items()))}, A_ratio={a_ratio:.1%}")
    assert total >= 50, f"Too few answers parsed in {ak_path.name}: {total}"
    assert a_ratio <= 0.50, f"ANTI-TRAP FAIL: {ak_path.name} has {a_ratio:.1%} 'A' answers!"
    return dict(cnt)


def main() -> None:
    DEST_DIR.mkdir(parents=True, exist_ok=True)
    sess = requests.Session()
    by_year = scrape_locomotive(sess)

    for yr in YEARS:
        urls = by_year.get(yr, {})
        if "qp" not in urls:
            print(f"[WARN] No QP URL for {yr}")
            continue
        qp_dest = DEST_DIR / f"IMAT_{yr}_QP.pdf"
        download_file(sess, urls["qp"], qp_dest)
        if "ak" in urls:
            ak_dest = DEST_DIR / f"IMAT_{yr}_AK.pdf"
            download_file(sess, urls["ak"], ak_dest)
            check_ak_distribution(ak_dest, yr)
        else:
            # Check if QP itself has an answer key at the end (e.g., 2022 Final)
            doc = pymupdf.open(qp_dest)
            last_txt = "\n".join(p.get_text("text") or "" for p in doc[-2:])
            pages = len(doc)
            doc.close()
            print(f"  [INFO] {yr} has no separate AK URL (QP pages={pages}); last-page snippet: {last_txt[:120]!r}")


if __name__ == "__main__":
    main()
