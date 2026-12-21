#!/usr/bin/env python3
"""Download CAIE Paper 1 QP, MS, and ER PDFs into domains/<domain>/raw/."""

from __future__ import annotations

import argparse
import json
import random
import re
import ssl
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

try:
    import requests
    import urllib3
    HAS_REQUESTS = True
except ImportError:
    import urllib.error
    import urllib.request
    HAS_REQUESTS = False

YEARS = ("22", "23", "24", "25", "26")
SEASONS = {
    "m": ("12",),
    "s": ("11", "12", "13", "14"),
    "w": ("11", "12", "13", "14"),
}

MIN_BYTES_BY_KIND = {
    "qp": 20 * 1024,        # 20 KB
    "ms": 20 * 1024,        # 20 KB
    "er": 20 * 1024,        # 20 KB
    "syllabus": 100 * 1024, # 100 KB
}
PDF_MAGIC = b"%PDF-"
REQUEST_TIMEOUT_SEC = 25
MAX_RETRIES = 2
DELAY_RANGE_SEC = (0.6, 1.0)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = PROJECT_ROOT / "domains" / "caie_9702_p1" / "raw"
REPORT_PATH = RAW_DIR / "download_report.json"

SYLLABUS_FILENAME = "9702_2025_2027_syllabus.pdf"
SYLLABUS_URL = "https://www.cambridgeinternational.org/Images/664565-2025-2027-syllabus.pdf"


@dataclass(frozen=True)
class TargetFile:
    kind: str  # "qp", "ms", "er", or "syllabus"
    filename: str
    dest: Path


@dataclass(frozen=True)
class MirrorSpec:
    name: str
    url_builder: Callable[[TargetFile], str | None]
    allow_insecure_ssl: bool = False


class TransientDownloadError(Exception):
    """Raised on network, 429, or 5xx errors eligible for retry."""


def build_paper_mirrors() -> list[MirrorSpec]:
    """Return ordered list of mirror resolvers for CAIE paper PDFs."""
    return [
        MirrorSpec(
            name="cie_fraft",
            url_builder=lambda t: f"https://cie.fraft.cn/obj/Common/Fetch/redir/{t.filename}",
        ),
        MirrorSpec(
            name="mirror_60_205",
            url_builder=lambda t: (
                f"https://60.205.107.240/api/files/"
                f"caie-{t.filename.removesuffix('.pdf').replace('_', '-')}/content"
            ),
            allow_insecure_ssl=True,
        ),
    ]


def build_syllabus_mirrors() -> list[MirrorSpec]:
    """Return ordered list of mirror resolvers for the 2025-2027 Syllabus PDF."""
    return [
        MirrorSpec(
            name="cambridge_official",
            url_builder=lambda _t: SYLLABUS_URL,
        ),
    ]


def build_file_matrix(subject: str, raw_dir: Path, years: tuple[str, ...] | list[str] = YEARS) -> list[TargetFile]:
    """Generate the exact list of QP, MS, ER (and 9702 Syllabus) targets."""
    targets: list[TargetFile] = []
    for yy in years:
        for season, variants in SEASONS.items():
            for variant in variants:
                qp_name = f"{subject}_{season}{yy}_qp_{variant}.pdf"
                ms_name = f"{subject}_{season}{yy}_ms_{variant}.pdf"
                targets.append(TargetFile("qp", qp_name, raw_dir / "qp" / qp_name))
                targets.append(TargetFile("ms", ms_name, raw_dir / "ms" / ms_name))
            er_name = f"{subject}_{season}{yy}_er.pdf"
            targets.append(TargetFile("er", er_name, raw_dir / "er" / er_name))
    if subject == "9702":
        targets.append(
            TargetFile("syllabus", SYLLABUS_FILENAME, raw_dir / "syllabus" / SYLLABUS_FILENAME)
        )
    return targets


def is_valid_local_pdf(path: Path, min_bytes: int) -> bool:
    """Return True if path exists, exceeds min_bytes, and starts with %PDF-."""
    if not path.is_file():
        return False
    if path.stat().st_size <= min_bytes:
        return False
    with path.open("rb") as f:
        header = f.read(len(PDF_MAGIC))
    return header == PDF_MAGIC


def is_valid_pdf_bytes(data: bytes, min_bytes: int) -> bool:
    """Return True if downloaded bytes start with %PDF- and exceed min_bytes."""
    return len(data) > min_bytes and data.startswith(PDF_MAGIC)


def fetch_url_requests(
    url: str,
    session: requests.Session,
    *,
    allow_insecure_ssl: bool = False,
) -> tuple[int, bytes]:
    """Fetch URL using requests, following redirects."""
    try:
        resp = session.get(url, timeout=REQUEST_TIMEOUT_SEC, allow_redirects=True, verify=True)
    except requests.exceptions.SSLError as exc:
        if not allow_insecure_ssl:
            raise TransientDownloadError(str(exc)) from exc
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        try:
            resp = session.get(url, timeout=REQUEST_TIMEOUT_SEC, allow_redirects=True, verify=False)
        except (
            requests.Timeout,
            requests.ConnectionError,
            requests.exceptions.ChunkedEncodingError,
        ) as inner_exc:
            raise TransientDownloadError(str(inner_exc)) from inner_exc
        except requests.RequestException as inner_exc:
            raise RuntimeError(str(inner_exc)) from inner_exc
    except (
        requests.Timeout,
        requests.ConnectionError,
        requests.exceptions.ChunkedEncodingError,
    ) as exc:
        raise TransientDownloadError(str(exc)) from exc
    except requests.RequestException as exc:
        raise RuntimeError(str(exc)) from exc

    if resp.status_code == 429 or 500 <= resp.status_code < 600:
        retry_after = resp.headers.get("Retry-After")
        raise TransientDownloadError(
            f"HTTP {resp.status_code}"
            + (f" (Retry-After={retry_after})" if retry_after else "")
        )
    return resp.status_code, resp.content


def fetch_url_urllib(url: str, *, allow_insecure_ssl: bool = False) -> tuple[int, bytes]:
    """Fallback fetch using urllib.request, following redirects."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SEC) as resp:
            return resp.getcode(), resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 429 or 500 <= exc.code < 600:
            raise TransientDownloadError(f"HTTP {exc.code}") from exc
        return exc.code, exc.read()
    except (urllib.error.URLError, ssl.SSLError) as exc:
        reason = getattr(exc, "reason", exc)
        if allow_insecure_ssl and isinstance(reason, ssl.SSLError):
            ctx = ssl._create_unverified_context()
            try:
                with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_SEC, context=ctx) as resp:
                    return resp.getcode(), resp.read()
            except urllib.error.HTTPError as inner_exc:
                if inner_exc.code == 429 or 500 <= inner_exc.code < 600:
                    raise TransientDownloadError(f"HTTP {inner_exc.code}") from inner_exc
                return inner_exc.code, inner_exc.read()
            except (urllib.error.URLError, TimeoutError, OSError) as inner_exc:
                raise TransientDownloadError(str(inner_exc)) from inner_exc
        raise TransientDownloadError(str(exc)) from exc
    except (TimeoutError, OSError) as exc:
        raise TransientDownloadError(str(exc)) from exc


def download_from_mirror(
    url: str,
    session: object | None,
    *,
    min_bytes: int,
    allow_insecure_ssl: bool = False,
) -> tuple[str, bytes | None, str]:
    """Download from a single mirror with retries on transient errors.

    Returns (status, data, detail) where status is 'ok', 'missing', or 'failed'.
    """
    last_err = ""
    for attempt in range(MAX_RETRIES + 1):
        try:
            if HAS_REQUESTS:
                status_code, content = fetch_url_requests(
                    url,
                    session,  # type: ignore[arg-type]
                    allow_insecure_ssl=allow_insecure_ssl,
                )
            else:
                status_code, content = fetch_url_urllib(
                    url,
                    allow_insecure_ssl=allow_insecure_ssl,
                )

            if status_code in (403, 404, 410):
                return "missing", None, f"HTTP {status_code}"
            if status_code >= 400:
                return "failed", None, f"HTTP {status_code}"

            if is_valid_pdf_bytes(content, min_bytes):
                return "ok", content, f"{len(content) / 1024:.1f} KB"
            return "missing", None, f"non-PDF or <={min_bytes // 1024}KB ({len(content)} B)"
        except TransientDownloadError as exc:
            last_err = str(exc)
            if attempt < MAX_RETRIES:
                backoff = 5.0 * (attempt + 1) if "429" in last_err else 1.5 * (attempt + 1)
                time.sleep(backoff)
                continue
            return "failed", None, f"{last_err} (after {MAX_RETRIES} retries)"
        except RuntimeError as exc:
            return "failed", None, str(exc)

    return "failed", None, last_err


def print_summary_table(summary: dict[str, dict[str, int]]) -> None:
    """Print a clean final summary table to stdout."""
    print("\nSummary:")
    header = f"{'Type':<10} {'Downloaded':>10} {'Skipped':>10} {'Missing':>10} {'Failed':>10}"
    print(header)
    print("-" * len(header))
    for key in ("qp", "ms", "er", "syllabus", "total"):
        row = summary[key]
        print(
            f"{key.upper():<10} "
            f"{row['downloaded']:>10} "
            f"{row['skipped']:>10} "
            f"{row['missing']:>10} "
            f"{row['failed']:>10}"
        )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download CAIE Paper 1 QP, MS, and ER PDFs (2022-2026)."
    )
    parser.add_argument(
        "--subject",
        default="9702",
        help="CAIE subject code (default: 9702).",
    )
    parser.add_argument(
        "--domain",
        default="caie_9702_p1",
        help="Target domain directory under domains/ (default: caie_9702_p1).",
    )
    parser.add_argument(
        "--years",
        nargs="+",
        default=list(YEARS),
        help="Two-digit years to fetch (default: 22 23 24 25 26).",
    )
    parser.add_argument(
        "--backfill",
        action="store_true",
        help="Only query mirrors for files currently missing locally.",
    )
    parser.add_argument(
        "--fallback-only",
        action="store_true",
        help="Skip Mirror 1 (cie.fraft.cn) and start cascade from Mirror 2.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    subject = args.subject.strip()
    domain = args.domain.strip()
    raw_dir = PROJECT_ROOT / "domains" / domain / "raw"
    report_path = raw_dir / "download_report.json"

    years = [y.strip() for y in args.years if y.strip()]
    targets = build_file_matrix(subject, raw_dir, years)
    paper_mirrors = build_paper_mirrors()
    if args.fallback_only:
        paper_mirrors = paper_mirrors[1:]
    syllabus_mirrors = build_syllabus_mirrors()
    total_count = len(targets)

    categories = ("downloaded", "skipped", "missing", "failed")
    lists: dict[str, list[str]] = {c: [] for c in categories}
    downloaded_sources: dict[str, str] = {}
    summary: dict[str, dict[str, int]] = {
        kind: {c: 0 for c in categories} for kind in ("qp", "ms", "er", "syllabus", "total")
    }

    session = None
    if HAS_REQUESTS:
        session = requests.Session()
        session.headers.update({"User-Agent": USER_AGENT})

    made_request = False
    syllabus_status = "missing"
    for idx, target in enumerate(targets, start=1):
        prefix = f"[{idx:>2}/{total_count}] {target.filename}"
        min_bytes = MIN_BYTES_BY_KIND[target.kind]

        if is_valid_local_pdf(target.dest, min_bytes):
            status = "skipped"
            detail = "already exists"
        else:
            mirrors = syllabus_mirrors if target.kind == "syllabus" else paper_mirrors
            status = "missing"
            detail = "not found on any mirror"
            had_transient_failure = False
            last_failure_detail = ""

            for mirror in mirrors:
                url = mirror.url_builder(target)
                if not url:
                    continue
                if made_request:
                    time.sleep(random.uniform(*DELAY_RANGE_SEC))
                m_status, m_data, m_detail = download_from_mirror(
                    url,
                    session,
                    min_bytes=min_bytes,
                    allow_insecure_ssl=mirror.allow_insecure_ssl,
                )
                made_request = True

                if m_status == "ok" and m_data is not None:
                    target.dest.parent.mkdir(parents=True, exist_ok=True)
                    target.dest.write_bytes(m_data)
                    status = "downloaded"
                    downloaded_sources[target.filename] = mirror.name
                    detail = f"{m_detail} [{mirror.name}]"
                    break
                if m_status == "failed":
                    had_transient_failure = True
                    last_failure_detail = f"{mirror.name}: {m_detail}"
            else:
                if had_transient_failure:
                    status = "failed"
                    detail = last_failure_detail

        if target.kind == "syllabus":
            syllabus_status = status

        lists[status].append(target.filename)
        summary[target.kind][status] += 1
        summary["total"][status] += 1
        print(f"{prefix:<30} -> {status.upper():<10} ({detail})", flush=True)

    report: dict[str, object] = {
        "subject": subject,
        "domain": domain,
        "summary": summary,
        "downloaded": sorted(lists["downloaded"]),
        "downloaded_sources": dict(sorted(downloaded_sources.items())),
        "skipped": sorted(lists["skipped"]),
        "missing": sorted(lists["missing"]),
        "failed": sorted(lists["failed"]),
    }

    if subject == "9702":
        syllabus_path = raw_dir / "syllabus" / SYLLABUS_FILENAME
        report["syllabus"] = {
            "filename": SYLLABUS_FILENAME,
            "status": syllabus_status,
            "path": str(syllabus_path.relative_to(PROJECT_ROOT)).replace("\\", "/"),
            "size_bytes": syllabus_path.stat().st_size if syllabus_path.is_file() else 0,
        }

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print_summary_table(summary)
    print(f"\nReport saved to {report_path.relative_to(PROJECT_ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
