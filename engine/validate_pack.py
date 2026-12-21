#!/usr/bin/env python3
"""Standalone CLI validator for shareable PaperReckoner domain packs."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import yaml

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import domain_inspector as di


def _collect_schema_codes(schema_data: dict) -> set[str]:
    codes: set[str] = set()
    for key in ("syllabus", "topics", "syllabus_codes"):
        val = schema_data.get(key)
        if isinstance(val, dict):
            for k in val.keys():
                codes.add(str(k).strip())
        elif isinstance(val, list):
            for item in val:
                if isinstance(item, str):
                    codes.add(item.strip())
                elif isinstance(item, dict) and item.get("code"):
                    codes.add(str(item["code"]).strip())
    return {c for c in codes if c}


def _check_asset_path(domain_dir: Path, bank_dir: Path, raw_ref: str, errors: list[str], label: str) -> None:
    ref = str(raw_ref).strip()
    if not ref:
        return
    # Skip URLs
    if ref.startswith(("http://", "https://", "data:")):
        return
    # Markdown links like ../assets/foo.png are relative to bank/
    if ref.startswith("../_"):
        # Shared cross-domain raw directory (e.g. ../_esat_raw/...)
        resolved = (domain_dir / ref).resolve()
        if not resolved.is_file():
            errors.append(f"{label}: missing shared raw file {ref!r}")
        return
    if ref.startswith("../assets/"):
        rel_in_domain = ref[3:]
        try:
            resolved = di.safe_resolve_domain_path(domain_dir, rel_in_domain)
        except ValueError as exc:
            errors.append(f"{label}: invalid asset path {ref!r} ({exc})")
            return
        if not resolved.is_file():
            errors.append(f"{label}: missing asset {ref!r}")
        return
    # Any other traversal outside domain_dir is rejected
    norm_parts = ref.replace("\\", "/").split("/")
    if any(p == ".." for p in norm_parts):
        errors.append(f"{label}: path traversal violation {ref!r}")
        return
    if ref.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", ref):
        errors.append(f"{label}: absolute path violation {ref!r}")
        return
    try:
        resolved = di.safe_resolve_domain_path(domain_dir, ref)
    except ValueError as exc:
        errors.append(f"{label}: invalid path {ref!r} ({exc})")
        return
    # Check directly under domain_dir or domain_dir/raw/
    if not resolved.is_file() and not (domain_dir / "raw" / ref).is_file():
        errors.append(f"{label}: missing referenced file {ref!r}")


def validate_pack(pack_path: Path) -> tuple[int, list[str], list[str], dict | None]:
    errors: list[str] = []
    warnings: list[str] = []
    domain_dir = pack_path.resolve()

    if not domain_dir.is_dir():
        return 1, [f"Domain directory does not exist: {domain_dir}"], warnings, None

    domain_id = domain_dir.name
    if not di.is_valid_domain_slug(domain_id):
        errors.append(f"Invalid domain_id slug: {domain_id!r} (must match ^[a-z0-9][a-z0-9_-]{{1,63}}$)")

    # Warn about local artifacts before sharing
    if (domain_dir / "user_state.sqlite").is_file():
        warnings.append("user_state.sqlite is present inside the domain folder (strip before sharing).")
    if (domain_dir / "_cache").is_dir():
        warnings.append("_cache/ is present inside the domain folder (strip before sharing).")

    # Validate DOMAIN.md YAML frontmatter if present
    dm_path = domain_dir / "DOMAIN.md"
    if dm_path.is_file():
        raw_dm = dm_path.read_text(encoding="utf-8", errors="ignore")
        m_dm = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?", raw_dm, re.DOTALL)
        if m_dm:
            try:
                parsed = yaml.safe_load(m_dm.group(1))
                if parsed is not None and not isinstance(parsed, dict):
                    errors.append("DOMAIN.md YAML frontmatter must be a mapping.")
            except yaml.YAMLError as exc:
                errors.append(f"DOMAIN.md invalid YAML frontmatter: {exc}")

    # Load schema.json if present
    schema_codes: set[str] = set()
    schema_path = domain_dir / "schema.json"
    if schema_path.is_file():
        try:
            sch = json.loads(schema_path.read_text(encoding="utf-8"))
            if isinstance(sch, dict):
                schema_codes = _collect_schema_codes(sch)
        except Exception as exc:
            errors.append(f"schema.json invalid JSON: {exc}")

    bank_dir = domain_dir / "bank"
    if not bank_dir.is_dir():
        errors.append("Missing required bank/ directory.")
        return 1, errors, warnings, None

    md_files = sorted(bank_dir.glob("*.md"))
    if not md_files:
        errors.append("bank/ contains 0 .md files.")

    missing_syllabus_codes: set[str] = set()
    items_with_syllabus = 0

    for md in md_files:
        raw = md.read_text(encoding="utf-8", errors="ignore")
        m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", raw, re.DOTALL)
        if not m:
            errors.append(f"bank/{md.name}: missing or malformed YAML frontmatter.")
            continue
        try:
            meta = yaml.safe_load(m.group(1))
            if meta is None:
                meta = {}
            if not isinstance(meta, dict):
                errors.append(f"bank/{md.name}: YAML frontmatter must be a mapping.")
                continue
        except yaml.YAMLError as exc:
            errors.append(f"bank/{md.name}: invalid YAML ({exc})")
            continue

        body = m.group(2)
        for img_ref in re.findall(r"!\[[^\]]*\]\(([^)]+)\)", body):
            _check_asset_path(domain_dir, bank_dir, img_ref, errors, f"bank/{md.name}")

        # Check explicit file paths inside crop/ms_crop/er_crop dicts
        for ck in ("crop", "ms_crop", "er_crop"):
            cval = meta.get(ck)
            if isinstance(cval, list):
                for seg in cval:
                    if isinstance(seg, dict) and seg.get("file"):
                        _check_asset_path(domain_dir, bank_dir, str(seg["file"]), errors, f"bank/{md.name}:{ck}")

        ps = meta.get("primary_syllabus")
        syl = meta.get("syllabus")
        if ps or syl:
            items_with_syllabus += 1
        if schema_codes and ps and str(ps).strip():
            psc = str(ps).strip()
            if psc not in schema_codes and not any(psc.startswith(sc + ".") for sc in schema_codes):
                missing_syllabus_codes.add(psc)

    if missing_syllabus_codes:
        sample = ", ".join(sorted(missing_syllabus_codes)[:8])
        warnings.append(
            f"{len(missing_syllabus_codes)} primary_syllabus code(s) not listed in schema.json (sample: {sample})."
        )

    profile = None
    if di.is_valid_domain_slug(domain_id):
        try:
            profile = di.inspect_domain(domain_id, domains_root=domain_dir.parent, write_cache=False)
            profile["syllabus_coverage"] = round(items_with_syllabus / len(md_files), 3) if md_files else 0.0
        except Exception as exc:
            warnings.append(f"Introspection warning: {exc}")

    return (1 if errors else 0), errors, warnings, profile


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 1:
        print("Usage: python engine/validate_pack.py <path_to_domain_folder>")
        return 2
    target = Path(args[0])
    code, errors, warnings, profile = validate_pack(target)

    print(f"=== Pack Validation: {target} ===")
    if profile:
        caps = ", ".join(k for k, v in profile["capabilities"].items() if v) or "(none)"
        facets = ", ".join(f"{f['key']}({len(f['values'])})" for f in profile["facets"]) or "(none)"
        print(f"  domain_id:             {profile['domain_id']}")
        print(f"  items:                 {profile['question_count']}")
        print(f"  grading_mode:          {profile['grading_mode']}")
        print(f"  effective_render_mode: {profile['effective_render_mode']}")
        print(f"  capabilities:          {caps}")
        print(f"  facets:                {facets}")
        print(f"  sources ({len(profile['sorted_sources'])}):           {', '.join(profile['sorted_sources'][:8]) or '(none)'}")
        print(f"  syllabus_coverage:     {profile.get('syllabus_coverage', 0.0) * 100:.1f}%")

    if warnings:
        print(f"\nWARNINGS ({len(warnings)}):")
        for w in warnings:
            print(f"  [WARN] {w}")
    if errors:
        print(f"\nERRORS ({len(errors)}):")
        for e in errors[:25]:
            print(f"  [ERR]  {e}")
        if len(errors) > 25:
            print(f"  ... ({len(errors) - 25} more errors)")
        print("\nRESULT: FAIL")
        return 1

    print("\nRESULT: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
