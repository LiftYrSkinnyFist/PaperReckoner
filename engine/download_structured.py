"""Download CAIE 9702 & 9701 Paper 2 & Paper 4 QP/MS/ER PDFs (reusing P1 ERs)."""
from __future__ import annotations

import argparse
import os
import random
import shutil
import time
from pathlib import Path

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

ROOT = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT / "domains"
YEARS = ("22", "23", "24", "25", "26")

DOMAIN_SPECS = {
    "caie_9702_p2": {"subject": "9702", "paper": "2", "p1_dom": "caie_9702_p1"},
    "caie_9702_p4": {"subject": "9702", "paper": "4", "p1_dom": "caie_9702_p1"},
    "caie_9702_p5": {"subject": "9702", "paper": "5", "p1_dom": "caie_9702_p1"},
    "caie_9701_p2": {"subject": "9701", "paper": "2", "p1_dom": "caie_9701_p1"},
    "caie_9701_p4": {"subject": "9701", "paper": "4", "p1_dom": "caie_9701_p1"},
    "caie_9701_p5": {"subject": "9701", "paper": "5", "p1_dom": "caie_9701_p1"},
}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}


def _is_valid_pdf(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size <= 20_480:
        return False
    with open(path, "rb") as f:
        return f.read(5) == b"%PDF-"


def _download_pdf(filename: str, dest: Path) -> str:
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
                r = requests.get(url, headers=HEADERS, timeout=25, verify=verify_ssl, allow_redirects=True)
                if r.status_code == 429:
                    time.sleep(2.0 * (attempt + 1))
                    continue
                if r.status_code == 200 and len(r.content) > 20_480 and r.content[:5] == b"%PDF-":
                    dest.write_bytes(r.content)
                    time.sleep(random.uniform(0.3, 0.6))
                    return "downloaded"
                break
            except requests.exceptions.SSLError:
                if verify_ssl:
                    verify_ssl = False
                    continue
                break
            except requests.RequestException:
                time.sleep(1.0)
        time.sleep(random.uniform(0.2, 0.4))
    return "missing"


def process_domain(domain: str) -> dict:
    spec = DOMAIN_SPECS[domain]
    subj, pap, p1_dom = spec["subject"], spec["paper"], spec["p1_dom"]
    dom_dir = DOMAINS_DIR / domain
    for sub in ("raw/qp", "raw/ms", "raw/er", "bank", "assets/q_crops", "assets/ms_crops", "assets/er_crops", "_cache"):
        (dom_dir / sub).mkdir(parents=True, exist_ok=True)

    p1_er_dir = DOMAINS_DIR / p1_dom / "raw" / "er"
    counts = {"qp_dl": 0, "qp_skip": 0, "qp_miss": 0, "ms_dl": 0, "ms_skip": 0, "ms_miss": 0, "er_reused": 0, "er_dl": 0}

    for yy in YEARS:
        series_vars = [
            ("m", (f"{pap}2",)),
            ("s", (f"{pap}1", f"{pap}2", f"{pap}3", f"{pap}4")),
            ("w", (f"{pap}1", f"{pap}2", f"{pap}3", f"{pap}4")),
        ]
        for sess, variants in series_vars:
            er_fn = f"{subj}_{sess}{yy}_er.pdf"
            er_dest = dom_dir / "raw" / "er" / er_fn
            er_src = p1_er_dir / er_fn
            if _is_valid_pdf(er_dest):
                counts["er_reused"] += 1
            elif _is_valid_pdf(er_src):
                try:
                    os.link(er_src, er_dest)
                except OSError:
                    shutil.copy2(er_src, er_dest)
                counts["er_reused"] += 1
            else:
                if _download_pdf(er_fn, er_dest) == "downloaded":
                    counts["er_dl"] += 1

            for var in variants:
                qp_fn = f"{subj}_{sess}{yy}_qp_{var}.pdf"
                ms_fn = f"{subj}_{sess}{yy}_ms_{var}.pdf"
                r_qp = _download_pdf(qp_fn, dom_dir / "raw" / "qp" / qp_fn)
                if r_qp == "downloaded":
                    counts["qp_dl"] += 1
                elif r_qp == "skipped":
                    counts["qp_skip"] += 1
                else:
                    counts["qp_miss"] += 1

                r_ms = _download_pdf(ms_fn, dom_dir / "raw" / "ms" / ms_fn)
                if r_ms == "downloaded":
                    counts["ms_dl"] += 1
                elif r_ms == "skipped":
                    counts["ms_skip"] += 1
                else:
                    counts["ms_miss"] += 1

    return {"domain": domain, **counts}


def main() -> None:
    parser = argparse.ArgumentParser(description="Download CAIE 9702/9701 P2 & P4 QP/MS/ER PDFs.")
    parser.add_argument("--domain", default="all", help="Domain name or 'all'")
    args = parser.parse_args()
    targets = list(DOMAIN_SPECS.keys()) if args.domain == "all" else [args.domain]
    for dom in targets:
        res = process_domain(dom)
        print(
            f"[DL] {res['domain']}: qp(dl={res['qp_dl']}, skip={res['qp_skip']}, miss={res['qp_miss']}) "
            f"ms(dl={res['ms_dl']}, skip={res['ms_skip']}, miss={res['ms_miss']}) "
            f"er(reused={res['er_reused']}, dl={res['er_dl']})"
        )


if __name__ == "__main__":
    main()
