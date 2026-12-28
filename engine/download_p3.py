"""Download CAIE 9701 & 9702 Paper 3 (2018-2025) QP, MS, and ER PDFs (skipping CI)."""
from __future__ import annotations

import argparse
import random
import shutil
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

ROOT = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT / "domains"
YEARS = ("18", "19", "20", "21", "22", "23", "24", "25")

DOMAIN_SPECS = {
    "caie_9701_p3": {"subject": "9701", "p1_dom": "caie_9701_p1"},
    "caie_9702_p3": {"subject": "9702", "p1_dom": "caie_9702_p1"},
}

SERIES_VARIANTS = [
    ("m", ("33", "32", "31")),
    ("s", ("31", "32", "33", "34", "35", "36")),
    ("w", ("31", "32", "33", "34", "35", "36")),
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}


def _is_valid_pdf(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size <= 20_480:
        return False
    with open(path, "rb") as f:
        return f.read(5) == b"%PDF-"


def _download_pdf(filename: str, dest: Path) -> str:
    # Explicitly skip Confidential Instructions PDFs
    if "_ci_" in filename.lower():
        return "skipped_ci"
    if _is_valid_pdf(dest):
        return "skipped"

    slug = filename[:-4].replace("_", "-")
    mirrors = [
        ("cie_fraft", f"https://cie.fraft.cn/obj/Common/Fetch/redir/{filename}", True),
        ("ip_mirror", f"https://60.205.107.240/api/files/caie-{slug}/content", False),
    ]

    dest.parent.mkdir(parents=True, exist_ok=True)
    for _, url, verify_ssl in mirrors:
        for attempt in range(2):
            try:
                r = requests.get(
                    url,
                    headers=HEADERS,
                    timeout=20,
                    verify=verify_ssl,
                    allow_redirects=True,
                )
                if r.status_code == 429:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                if r.status_code == 404:
                    break
                if r.status_code == 200 and len(r.content) > 20_480 and r.content[:5] == b"%PDF-":
                    dest.write_bytes(r.content)
                    time.sleep(random.uniform(0.1, 0.25))
                    return "downloaded"
                break
            except requests.exceptions.SSLError:
                if verify_ssl:
                    verify_ssl = False
                    continue
                break
            except requests.RequestException:
                time.sleep(0.6)
        time.sleep(random.uniform(0.1, 0.2))
    return "missing"


def process_domain(domain: str, workers: int = 6) -> dict:
    spec = DOMAIN_SPECS[domain]
    subj, p1_dom = spec["subject"], spec["p1_dom"]
    dom_dir = DOMAINS_DIR / domain
    for sub in (
        "raw/qp",
        "raw/ms",
        "raw/er",
        "bank",
        "assets/q_crops",
        "assets/ms_crops",
        "assets/er_crops",
        "_cache",
    ):
        (dom_dir / sub).mkdir(parents=True, exist_ok=True)

    p1_er_dir = DOMAINS_DIR / p1_dom / "raw" / "er"
    counts = {
        "qp_dl": 0,
        "qp_skip": 0,
        "qp_miss": 0,
        "ms_dl": 0,
        "ms_skip": 0,
        "ms_miss": 0,
        "er_reused": 0,
        "er_dl": 0,
        "er_miss": 0,
    }

    tasks: list[tuple[str, str, Path]] = []

    for yy in YEARS:
        for sess, variants in SERIES_VARIANTS:
            er_fn = f"{subj}_{sess}{yy}_er.pdf"
            er_dest = dom_dir / "raw" / "er" / er_fn
            er_src = p1_er_dir / er_fn
            if _is_valid_pdf(er_dest):
                counts["er_reused"] += 1
            elif _is_valid_pdf(er_src):
                shutil.copy2(er_src, er_dest)
                counts["er_reused"] += 1
            else:
                tasks.append(("er", er_fn, er_dest))

            for var in variants:
                qp_fn = f"{subj}_{sess}{yy}_qp_{var}.pdf"
                ms_fn = f"{subj}_{sess}{yy}_ms_{var}.pdf"
                tasks.append(("qp", qp_fn, dom_dir / "raw" / "qp" / qp_fn))
                tasks.append(("ms", ms_fn, dom_dir / "raw" / "ms" / ms_fn))

    print(f"[DL] {domain}: submitting {len(tasks)} download tasks ({workers} workers)...", flush=True)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        fut_map = {ex.submit(_download_pdf, fn, dest): (kind, fn) for kind, fn, dest in tasks}
        for i, fut in enumerate(as_completed(fut_map), 1):
            kind, _fn = fut_map[fut]
            res = fut.result()
            if kind == "qp":
                if res == "downloaded":
                    counts["qp_dl"] += 1
                elif res == "skipped":
                    counts["qp_skip"] += 1
                else:
                    counts["qp_miss"] += 1
            elif kind == "ms":
                if res == "downloaded":
                    counts["ms_dl"] += 1
                elif res == "skipped":
                    counts["ms_skip"] += 1
                else:
                    counts["ms_miss"] += 1
            elif kind == "er":
                if res == "downloaded":
                    counts["er_dl"] += 1
                elif res == "skipped":
                    counts["er_reused"] += 1
                else:
                    counts["er_miss"] += 1
            if i % 40 == 0 or i == len(tasks):
                print(f"  [{domain}] {i}/{len(tasks)} done -> {counts}", flush=True)

    return {"domain": domain, **counts}


def main() -> None:
    parser = argparse.ArgumentParser(description="Download CAIE 9701/9702 Paper 3 QP/MS/ER PDFs (skip CI).")
    parser.add_argument("--domain", default="all", help="Domain name or 'all'")
    parser.add_argument("--workers", type=int, default=6, help="Concurrent download threads")
    args = parser.parse_args()
    targets = list(DOMAIN_SPECS.keys()) if args.domain == "all" else [args.domain]
    for dom in targets:
        res = process_domain(dom, workers=args.workers)
        print(
            f"[DONE] {res['domain']}: "
            f"qp(dl={res['qp_dl']}, skip={res['qp_skip']}, miss={res['qp_miss']}) "
            f"ms(dl={res['ms_dl']}, skip={res['ms_skip']}, miss={res['ms_miss']}) "
            f"er(reused={res['er_reused']}, dl={res['er_dl']}, miss={res['er_miss']})",
            flush=True,
        )


if __name__ == "__main__":
    main()
