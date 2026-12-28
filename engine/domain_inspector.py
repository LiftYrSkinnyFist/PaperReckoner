#!/usr/bin/env python3
"""Deterministic, read-only domain introspection and DOMAIN.md protocol resolver for PaperReckoner."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DOMAINS_ROOT = PROJECT_ROOT / "domains"

DOMAIN_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
INSPECTOR_SCHEMA_VERSION = 3
SINGLE_LETTER_ANS_RE = re.compile(r"^[A-Ha-h]$")
YEAR_4D_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
NAT_SPLIT_RE = re.compile(r"(\d+)")

EXCLUDED_FACET_KEYS = frozenset(
    {
        "id",
        "qid",
        "answer",
        "crop",
        "crops",
        "q_crop",
        "q_crops",
        "part_crops",
        "stem_crops",
        "ms_crop",
        "ms_crops",
        "er_crop",
        "er_crops",
        "primary_syllabus",
        "secondary_syllabus",
        "syllabus",
        "source",
        "manual_verified",
        "parent_id",
        "parent_qid",
        "bbox",
        "pdf_page",
        "vec",
        "vec_ver",
        "domain",
        "also_in",
        "depends_on",
        "needs_domain_verify",
        "format_type",
        "ms_scope",
        "q_num",
        "part",
        "choices_count",
    }
)

CAIE_QID_SERIES_RE = re.compile(r"^\d{4}_([msw])(\d{2})_qp_", re.IGNORECASE)
_CAIE_SERIES_CODE = {"m": "FM", "s": "MJ", "w": "ON"}


def _derive_canonical_source(item: dict[str, Any]) -> tuple[str | None, str | None]:
    """Return (canonical_source_value, source_field_name) for an item dict."""
    src = item.get("source")
    if src is not None and str(src).strip():
        return str(src).strip(), "source"
    ser = item.get("series")
    if ser is not None and str(ser).strip():
        sv = str(ser).strip()
        # Normalize bare CAIE single-letter m/s/w using year if available
        yr = item.get("year")
        if sv.lower() in _CAIE_SERIES_CODE and yr is not None and re.match(r"^\d{4}$", str(yr).strip()):
            return f"{_CAIE_SERIES_CODE[sv.lower()]}{str(yr).strip()}", "series"
        return sv, "series"
    qid = str(item.get("id") or item.get("qid") or "").strip()
    m = CAIE_QID_SERIES_RE.match(qid)
    if m:
        return f"{_CAIE_SERIES_CODE[m.group(1).lower()]}20{m.group(2)}", "derived"
    return None, None


def is_valid_domain_slug(domain_id: str) -> bool:
    """Validate domain folder slug and reject hidden/underscore internal folders."""
    if not isinstance(domain_id, str):
        return False
    if domain_id.startswith((".", "_")):
        return False
    return bool(DOMAIN_SLUG_RE.match(domain_id))


def safe_resolve_domain_path(domain_dir: Path | str, rel_path: str | Path) -> Path:
    """Resolve rel_path strictly inside domain_dir; raise ValueError on traversal or absolute paths."""
    root = Path(domain_dir).resolve()
    raw = str(rel_path)
    if not raw or "\x00" in raw:
        raise ValueError(f"Invalid relative path: {rel_path!r}")
    rel = Path(raw)
    if rel.is_absolute() or re.match(r"^[A-Za-z]:", raw):
        raise ValueError(f"Absolute path forbidden outside domain jail: {rel_path!r}")
    # Normalize slashes for cross-platform safety
    norm_parts = raw.replace("\\", "/").split("/")
    if any(part == ".." for part in norm_parts):
        raise ValueError(f"Path traversal forbidden: {rel_path!r}")
    resolved = (root / rel).resolve()
    if not resolved.is_relative_to(root):
        raise ValueError(f"Path escapes domain directory: {rel_path!r}")
    return resolved


def discover_domain_dirs(domains_root: Path | None = None) -> tuple[list[Path], list[str]]:
    """Return (valid_domain_dirs, warnings) under domains_root."""
    root = Path(domains_root) if domains_root is not None else DOMAINS_ROOT
    if not root.is_dir():
        return [], [f"Domains root not found: {root}"]
    found: list[Path] = []
    warnings: list[str] = []
    for p in sorted(root.iterdir(), key=lambda x: x.name.lower()):
        if not p.is_dir():
            continue
        if p.name.startswith((".", "_")):
            continue
        if not is_valid_domain_slug(p.name):
            warnings.append(f"Skipped invalid domain slug folder: {p.name}")
            continue
        if not (p / "bank").is_dir():
            warnings.append(f"Skipped folder without bank/: {p.name}")
            continue
        found.append(p)
    return found, warnings


def parse_domain_md(domain_dir: Path) -> tuple[dict[str, Any], str, bool]:
    """Parse optional DOMAIN.md YAML frontmatter and Markdown body."""
    md_path = domain_dir / "DOMAIN.md"
    if not md_path.is_file():
        return {}, "", False
    raw = md_path.read_text(encoding="utf-8", errors="ignore")
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", raw, re.DOTALL)
    if not m:
        return {}, raw.strip(), True
    try:
        meta = yaml.safe_load(m.group(1)) or {}
        if not isinstance(meta, dict):
            meta = {}
    except yaml.YAMLError:
        meta = {}
    body = m.group(2).strip()
    return meta, body, True


def _parse_item_md(md_path: Path) -> tuple[dict[str, Any], str]:
    raw = md_path.read_text(encoding="utf-8", errors="ignore")
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", raw, re.DOTALL)
    if not m:
        return {}, raw.strip()
    try:
        meta = yaml.safe_load(m.group(1)) or {}
        if not isinstance(meta, dict):
            meta = {}
    except yaml.YAMLError:
        meta = {}
    body = re.split(r"(?m)^##\s+Examiner's Report\s*$", m.group(2), maxsplit=1)[0].strip()
    return meta, body


def _natural_key(val: Any) -> list[tuple[int, Any]]:
    s = str(val)
    parts = NAT_SPLIT_RE.split(s.lower())
    out: list[tuple[int, Any]] = []
    for part in parts:
        if not part:
            continue
        if part.isdigit():
            out.append((0, int(part)))
        else:
            out.append((1, part))
    return out


def _as_number(val: Any) -> float | None:
    try:
        if isinstance(val, bool):
            return None
        return float(str(val).strip())
    except (ValueError, TypeError):
        return None


def _extract_year(val: Any) -> int | None:
    m = YEAR_4D_RE.search(str(val))
    return int(m.group(1)) if m else None


def sort_values(values: list[Any], rule: dict[str, Any] | str | None = "auto") -> list[Any]:
    """Generic declarative sorter (no eval, no domain-name hardcoding)."""
    items = list(values)
    if len(items) <= 1:
        return items

    if isinstance(rule, str):
        cfg: dict[str, Any] = {"strategy": rule}
    elif isinstance(rule, dict):
        cfg = dict(rule)
    else:
        cfg = {"strategy": "auto"}

    strategy = str(cfg.get("strategy") or "auto").strip().lower()

    if strategy == "explicit":
        order_list = [str(x) for x in (cfg.get("order") or [])]
        rank_map = {k: i for i, k in enumerate(order_list)}
        rank_map_lower = {k.lower(): i for i, k in enumerate(order_list)}

        def _exp_key(v: Any):
            sv = str(v)
            if sv in rank_map:
                return (0, rank_map[sv], _natural_key(v))
            if sv.lower() in rank_map_lower:
                return (0, rank_map_lower[sv.lower()], _natural_key(v))
            return (1, len(order_list), _natural_key(v))

        return sorted(items, key=_exp_key)

    if strategy == "year_token":
        year_dir = str(cfg.get("year_direction") or "desc").strip().lower()
        token_order = [str(t).lower() for t in (cfg.get("token_order") or [])]

        def _token_rank(sv: str) -> int:
            sl = sv.lower()
            for idx, tok in enumerate(token_order):
                if tok and tok in sl:
                    return idx
            return len(token_order)

        def _yt_key(v: Any):
            sv = str(v)
            yr = _extract_year(sv)
            if yr is None:
                return (1, 0, len(token_order), _natural_key(sv))
            yr_k = -yr if year_dir == "desc" else yr
            return (0, yr_k, _token_rank(sv), _natural_key(sv))

        return sorted(items, key=_yt_key)

    if strategy == "numeric_asc":
        return sorted(
            items,
            key=lambda v: (0, _as_number(v), "") if _as_number(v) is not None else (1, 0.0, str(v).lower()),
        )

    if strategy == "numeric_desc":
        return sorted(
            items,
            key=lambda v: (0, -(_as_number(v)), "") if _as_number(v) is not None else (1, 0.0, str(v).lower()),
        )

    if strategy == "natural_desc":
        return sorted(items, key=_natural_key, reverse=True)

    if strategy == "natural_asc":
        return sorted(items, key=_natural_key)

    # Default: "auto"
    yr_hits = sum(1 for v in items if _extract_year(v) is not None)
    if yr_hits >= len(items) * 0.5:
        def _auto_yr_key(v: Any):
            yr = _extract_year(v)
            if yr is None:
                return (1, 0, _natural_key(v))
            return (0, -yr, _natural_key(v))
        # Natural desc tie-break inside each year
        items_nat_desc = sorted(items, key=_natural_key, reverse=True)
        return sorted(items_nat_desc, key=lambda v: (0, -_extract_year(v)) if _extract_year(v) is not None else (1, 0))

    if all(_as_number(v) is not None for v in items):
        return sorted(items, key=lambda v: _as_number(v))  # type: ignore[arg-type, return-value]

    return sorted(items, key=_natural_key)


def compute_domain_fingerprint(domain_dir: Path) -> dict[str, Any]:
    """Compute lightweight change-detection fingerprint for bank/, DOMAIN.md, schema.json."""
    bank_dir = domain_dir / "bank"
    bank_count = 0
    bank_max_mtime_ns = 0
    if bank_dir.is_dir():
        for f in bank_dir.iterdir():
            if f.is_file() and f.suffix.lower() == ".md":
                bank_count += 1
                try:
                    mt = f.stat().st_mtime_ns
                    if mt > bank_max_mtime_ns:
                        bank_max_mtime_ns = mt
                except OSError:
                    pass
    dm = domain_dir / "DOMAIN.md"
    sc = domain_dir / "schema.json"
    return {
        "schema_version": INSPECTOR_SCHEMA_VERSION,
        "bank_count": bank_count,
        "bank_max_mtime_ns": bank_max_mtime_ns,
        "domain_md_mtime_ns": dm.stat().st_mtime_ns if dm.is_file() else 0,
        "schema_mtime_ns": sc.stat().st_mtime_ns if sc.is_file() else 0,
    }


def _synthesize_virtual_syllabus_tree(metas: list[dict[str, Any]]) -> dict[str, Any]:
    """Build a lightweight virtual syllabus tree from dot-separated prefixes."""
    tokens: set[str] = set()
    for m in metas:
        for key in ("primary_syllabus", "syllabus", "tags"):
            val = m.get(key)
            if isinstance(val, str) and val.strip():
                tokens.add(val.strip())
            elif isinstance(val, list):
                for item in val:
                    if isinstance(item, str) and item.strip():
                        tokens.add(item.strip())

    tree_map: dict[str, Any] = {}
    for tok in sorted(tokens, key=_natural_key):
        parts = [p.strip() for p in tok.split(".") if p.strip()]
        if not parts:
            continue
        cur = tree_map
        prefix = ""
        for p in parts:
            prefix = f"{prefix}.{p}" if prefix else p
            if prefix not in cur:
                cur[prefix] = {"id": prefix, "label": p, "children": {}}
            cur = cur[prefix]["children"]

    def _flatten(node_map: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for _, node in sorted(node_map.items(), key=lambda kv: _natural_key(kv[0])):
            children = _flatten(node["children"])
            entry: dict[str, Any] = {"id": node["id"], "label": node["label"]}
            if children:
                entry["children"] = children
            out.append(entry)
        return out

    return {"virtual": True, "nodes": _flatten(tree_map)}


def _has_bbox_anchor(meta: dict[str, Any]) -> bool:
    for k in ("crop", "crops", "q_crop", "q_crops", "part_crops", "bbox", "pdf_page"):
        v = meta.get(k)
        if v is not None and v != [] and v != {}:
            return True
    return False


def _is_nonempty_markdown_body(body: str) -> bool:
    if not body:
        return False
    stripped = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", body)
    stripped = re.sub(r"\s+", " ", stripped).strip()
    return bool(stripped)


def _normalize_facet_values(val: Any) -> list[str]:
    if val is None or isinstance(val, dict):
        return []
    if isinstance(val, bool):
        return ["true" if val else "false"]
    if isinstance(val, list):
        out: list[str] = []
        for item in val:
            if item is not None and not isinstance(item, (dict, list)):
                s = str(item).strip()
                if s:
                    out.append(s)
        return out
    s = str(val).strip()
    return [s] if s else []


def inspect_domain(domain_id: str, *, domains_root: Path | None = None, write_cache: bool = True) -> dict[str, Any]:
    """Run deterministic introspection for one domain and optionally cache _cache/domain_profile.json."""
    root = Path(domains_root) if domains_root is not None else DOMAINS_ROOT
    if not is_valid_domain_slug(domain_id):
        raise ValueError(f"Invalid domain id: {domain_id!r}")
    domain_dir = safe_resolve_domain_path(root, domain_id)
    if not domain_dir.is_dir():
        raise FileNotFoundError(f"Domain directory not found: {domain_dir}")

    proto_meta, readme_md, has_protocol = parse_domain_md(domain_dir)
    schema_path = domain_dir / "schema.json"
    schema_data: dict[str, Any] = {}
    if schema_path.is_file():
        try:
            loaded = json.loads(schema_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                schema_data = loaded
        except Exception:
            schema_data = {}

    bank_dir = domain_dir / "bank"
    md_files = sorted(bank_dir.glob("*.md")) if bank_dir.is_dir() else []
    metas: list[dict[str, Any]] = []
    has_markdown_body = False
    for md_path in md_files:
        m, body = _parse_item_md(md_path)
        metas.append(m)
        if not has_markdown_body and _is_nonempty_markdown_body(body):
            has_markdown_body = True

    total_items = len(metas)
    raw_opts = proto_meta.get("options")
    declared_options: list[str] = []
    if isinstance(raw_opts, list):
        declared_options = [str(x).strip() for x in raw_opts if str(x).strip()]
    elif isinstance(schema_data.get("choices"), list):
        declared_options = [str(x).strip() for x in schema_data["choices"] if str(x).strip()]
    _opt_upper_set = {x.upper() for x in declared_options}
    def _is_mcq_ans(val: Any) -> bool:
        s = str(val or "").strip().upper()
        if not s:
            return False
        if _opt_upper_set:
            return all(p.strip() in _opt_upper_set for p in s.split("/") if p.strip())
        return bool(SINGLE_LETTER_ANS_RE.match(s))

    mcq_count = sum(1 for m in metas if _is_mcq_ans(m.get("answer")))
    has_mcq_answer = mcq_count >= 1
    has_ms = any(bool(m.get("ms_crop") or m.get("ms_crops") or m.get("ms_md")) for m in metas)
    has_er = any(bool(m.get("er_crop") or m.get("er_crops") or m.get("er_md")) for m in metas)
    has_shared_stem = any(bool(m.get("parent_id") or m.get("parent_qid") or m.get("stem_crops")) for m in metas)
    raw_dir = domain_dir / "raw"
    raw_has_pdfs = raw_dir.is_dir() and any(f.suffix.lower() == ".pdf" for f in raw_dir.rglob("*.pdf"))
    has_anchor = any(_has_bbox_anchor(m) for m in metas)
    has_vector_pdf = bool(raw_has_pdfs and has_anchor)
    has_image_crops = any(
        bool(m.get("q_crop") or m.get("q_crops") or m.get("part_crops") or m.get("crop") or m.get("crops"))
        for m in metas
    )

    capabilities = {
        "has_mcq_answer": has_mcq_answer,
        "has_ms": has_ms,
        "has_er": has_er,
        "has_shared_stem": has_shared_stem,
        "has_vector_pdf": has_vector_pdf,
        "has_image_crops": has_image_crops,
        "has_markdown_body": has_markdown_body,
    }

    # Grading mode
    declared_gm = str(proto_meta.get("grading_mode") or "").strip().lower()
    if declared_gm in {"mcq", "structured", "mixed"}:
        grading_mode = declared_gm
    elif total_items == 0:
        grading_mode = str(schema_data.get("format_type") or "structured").strip().lower()
    else:
        ratio = mcq_count / total_items
        if ratio > 0.80:
            grading_mode = "mcq"
        elif mcq_count == 0:
            grading_mode = "structured"
        else:
            grading_mode = "mixed"

    # Canonical source normalization (prefer _cache/index.json, fallback to YAML / derived CAIE token)
    idx_path = domain_dir / "_cache" / "index.json"
    idx_questions: list[dict[str, Any]] = []
    if idx_path.is_file():
        try:
            idx_obj = json.loads(idx_path.read_text(encoding="utf-8"))
            if isinstance(idx_obj, dict) and isinstance(idx_obj.get("questions"), list):
                idx_questions = idx_obj["questions"]
        except Exception:
            idx_questions = []

    source_items = idx_questions if idx_questions else metas
    source_counts: dict[str, int] = {}
    source_field_counts: dict[str, int] = {}
    for item in source_items:
        sk, sf = _derive_canonical_source(item)
        if sk:
            source_counts[sk] = source_counts.get(sk, 0) + 1
        if sf:
            source_field_counts[sf] = source_field_counts.get(sf, 0) + 1

    primary_source_field = (
        max(source_field_counts.items(), key=lambda kv: kv[1])[0]
        if source_field_counts
        else "series"
    )
    schema_series_vals = list(schema_data.get("series_values") or [])
    if source_counts:
        raw_source_keys = list(source_counts.keys())
        # Keep schema order only when schema keys actually match canonical source values
        if schema_series_vals and all(str(k) in source_counts for k in schema_series_vals):
            raw_source_keys = [str(k) for k in schema_series_vals]
    else:
        raw_source_keys = [str(k) for k in schema_series_vals]

    source_sort_rule = proto_meta.get("source_sort") or "auto"
    sorted_sources = sort_values(list(dict.fromkeys(str(k) for k in raw_source_keys)), source_sort_rule)

    # Effective render mode
    export_cfg = proto_meta.get("export") if isinstance(proto_meta.get("export"), dict) else {}
    declared_rm = str(export_cfg.get("render_mode") or "").strip().lower()
    if declared_rm in {"vector_pdf", "image_crop", "markdown"}:
        effective_render_mode = declared_rm
    elif has_vector_pdf:
        effective_render_mode = "vector_pdf"
    elif has_image_crops:
        effective_render_mode = "image_crop"
    elif has_markdown_body:
        effective_render_mode = "markdown"
    else:
        effective_render_mode = "markdown"

    # Dynamic facets
    def _collect_key_stats(key: str) -> tuple[int, dict[str, int]]:
        present = 0
        counts: dict[str, int] = {}
        for m in metas:
            vals = _normalize_facet_values(m.get(key))
            if vals:
                present += 1
                for v in vals:
                    counts[v] = counts.get(v, 0) + 1
        return present, counts

    declared_facets = proto_meta.get("facets")
    facets_out: list[dict[str, Any]] = []
    if isinstance(declared_facets, list) and declared_facets:
        for fdef in declared_facets:
            if isinstance(fdef, str):
                fk = fdef.strip()
                frule: Any = "auto"
                flabel = fk.replace("_", " ").title()
                fgroup = None
                fplacement = "more"
            elif isinstance(fdef, dict) and fdef.get("key"):
                fk = str(fdef["key"]).strip()
                frule = fdef.get("sort") or "auto"
                flabel = str(fdef.get("label") or fk.replace("_", " ").title())
                fgroup = fdef.get("group_by")
                raw_pl = str(fdef.get("placement") or "more").strip().lower()
                fplacement = raw_pl if raw_pl in {"primary", "more"} else "more"
            else:
                continue
            present, counts = _collect_key_stats(fk)
            sorted_vals = sort_values(list(counts.keys()), frule)
            entry: dict[str, Any] = {
                "key": fk,
                "label": flabel,
                "placement": fplacement,
                "coverage": round(present / total_items, 3) if total_items else 0.0,
                "values": sorted_vals,
                "counts": counts,
                "sort": frule,
                "declared": True,
            }
            if fgroup:
                entry["group_by"] = fgroup
            if isinstance(fdef, dict):
                if fdef.get("default_label"):
                    entry["default_label"] = str(fdef["default_label"]).strip()
                if isinstance(fdef.get("value_labels"), dict) and fdef["value_labels"]:
                    entry["value_labels"] = {
                        str(k).strip(): str(v).strip() for k, v in fdef["value_labels"].items()
                    }
            facets_out.append(entry)
    elif total_items > 0:
        active_exclusions = set(EXCLUDED_FACET_KEYS)
        if primary_source_field in {"series", "source"}:
            active_exclusions.add(primary_source_field)
        candidate_keys: set[str] = set()
        for m in metas:
            for k in m.keys():
                ks = str(k)
                if ks not in active_exclusions and not ks.startswith("_"):
                    candidate_keys.add(ks)
        for fk in sorted(candidate_keys):
            present, counts = _collect_key_stats(fk)
            coverage = present / total_items
            distinct = len(counts)
            if 2 <= distinct <= 30 and coverage >= 0.50:
                sorted_vals = sort_values(list(counts.keys()), "auto")
                facets_out.append(
                    {
                        "key": fk,
                        "label": fk.replace("_", " ").title(),
                        "placement": "more",
                        "coverage": round(coverage, 3),
                        "values": sorted_vals,
                        "counts": counts,
                        "sort": "auto",
                        "declared": False,
                    }
                )

    # Virtual syllabus tree fallback if schema.json is absent/empty
    has_schema = bool(schema_data)
    virtual_syllabus_tree = None
    syl_tree_path = domain_dir / "_cache" / "syllabus_tree.json"
    if not has_schema and not syl_tree_path.is_file():
        virtual_syllabus_tree = _synthesize_virtual_syllabus_tree(metas)

    # Declarative cross-domain overlays
    raw_overlays = proto_meta.get("overlays") if isinstance(proto_meta.get("overlays"), list) else []
    overlays_out: list[dict[str, Any]] = []
    for ov in raw_overlays:
        if not isinstance(ov, dict) or not ov.get("id") or not ov.get("domain"):
            continue
        target_dom = str(ov["domain"]).strip()
        if not is_valid_domain_slug(target_dom):
            continue
        target_idx = root / target_dom / "_cache" / "index.json"
        ov_entry: dict[str, Any] = {
            "id": str(ov["id"]).strip(),
            "label": str(ov.get("label") or ov["id"]).strip(),
            "domain": target_dom,
            "filter": ov.get("filter") if isinstance(ov.get("filter"), dict) else {},
            "available": target_idx.is_file(),
        }
        if ov.get("topic_id"):
            ov_entry["topic_id"] = str(ov["topic_id"]).strip()
        if ov.get("group_title"):
            ov_entry["group_title"] = str(ov["group_title"]).strip()
        overlays_out.append(ov_entry)

    # Declarative UI controls
    raw_controls = proto_meta.get("controls") if isinstance(proto_meta.get("controls"), dict) else {}
    has_qnum = any(m.get("q_num") is not None for m in metas)
    show_qnum = (
        bool(raw_controls["show_question_number"])
        if "show_question_number" in raw_controls
        else bool(has_qnum and grading_mode == "structured")
    )
    controls_out: dict[str, Any] = {
        "show_question_number": show_qnum,
    }
    for _bool_key in ("show_paper_variant", "show_year_filter", "show_primary_only"):
        if _bool_key in raw_controls:
            controls_out[_bool_key] = bool(raw_controls[_bool_key])
    if raw_controls.get("default_time_limit_min") is not None:
        try:
            controls_out["default_time_limit_min"] = int(raw_controls["default_time_limit_min"])
        except (ValueError, TypeError):
            pass
    if raw_controls.get("er_label"):
        controls_out["er_label"] = str(raw_controls["er_label"]).strip()

    presets = proto_meta.get("presets") if isinstance(proto_meta.get("presets"), list) else []
    raw_disp = str(proto_meta.get("display_name") or "").strip()
    if raw_disp:
        display_name = raw_disp
    else:
        _acronyms = {"caie": "CAIE", "igcse": "IGCSE", "esat": "ESAT", "tmua": "TMUA", "bpho": "BPhO", "mcq": "MCQ", "ielts": "IELTS"}
        display_name = " ".join(
            _acronyms.get(tok.lower(), tok.upper() if re.fullmatch(r"p\d+", tok.lower()) else tok.capitalize())
            for tok in domain_id.split("_")
            if tok
        ) or domain_id
    raw_cat = str(proto_meta.get("category") or "").strip()
    category = raw_cat if raw_cat and raw_cat.lower() not in ("mcq", "structured", "mixed") else "Uncategorized"
    fingerprint = compute_domain_fingerprint(domain_dir)

    profile: dict[str, Any] = {
        "domain_id": domain_id,
        "display_name": display_name,
        "category": category,
        "grading_mode": grading_mode,
        "effective_render_mode": effective_render_mode,
        "question_count": total_items,
        "capabilities": capabilities,
        "facets": facets_out,
        "source_field": primary_source_field,
        "sorted_sources": sorted_sources,
        "source_sort": source_sort_rule,
        "source_counts": source_counts,
        "overlays": overlays_out,
        "controls": controls_out,
        "presets": presets,
        "has_protocol_file": has_protocol,
        "has_schema_file": has_schema,
        "readme_md": readme_md,
        "fingerprint": fingerprint,
    }
    if declared_options:
        profile["options"] = declared_options
    if isinstance(proto_meta.get("prompt_templates"), dict):
        profile["prompt_templates"] = proto_meta["prompt_templates"]
    if isinstance(proto_meta.get("syllabus_map"), dict):
        profile["syllabus_map"] = proto_meta["syllabus_map"]
    raw_sf = proto_meta.get("source_filter")
    if isinstance(raw_sf, dict) and raw_sf.get("enabled", True):
        raw_opts = raw_sf.get("options") if isinstance(raw_sf.get("options"), list) else []
        raw_groups = raw_sf.get("groups") if isinstance(raw_sf.get("groups"), list) else []
        hide_empty_books = bool(raw_sf.get("hide_empty_books", False))
        lower_counts: dict[str, int] = {}
        for sk, sc in source_counts.items():
            kl = str(sk).strip().lower()
            if kl:
                lower_counts[kl] = lower_counts.get(kl, 0) + int(sc)
        canonical_vals: set[str] = set()
        all_options: list[dict[str, Any]] = []
        display_options: list[dict[str, Any]] = []
        for g in raw_groups:
            if not isinstance(g, dict) or not g.get("value"):
                continue
            gval = str(g["value"]).strip().lower()
            glabel = str(g.get("label") or gval)
            greg = str(g.get("prefix_regex") or "").strip()
            gcount = 0
            if greg:
                try:
                    pat = re.compile(greg, re.IGNORECASE)
                    gcount = sum(cnt for k, cnt in lower_counts.items() if pat.match(k))
                except re.error:
                    gcount = 0
            display_options.append({
                "value": gval,
                "label": glabel,
                "count": gcount,
                "is_group": True,
                "prefix_regex": greg,
            })
        for opt in raw_opts:
            if not isinstance(opt, dict) or not opt.get("value"):
                continue
            oval = str(opt["value"]).strip().lower()
            olabel = str(opt.get("label") or oval)
            is_book = bool(opt.get("book", False))
            ocount = lower_counts.get(oval, 0)
            canonical_vals.add(oval)
            all_options.append({"value": oval, "label": olabel, "book": is_book, "count": ocount})
            if hide_empty_books and is_book and ocount == 0:
                continue
            display_options.append({"value": oval, "label": olabel, "book": is_book, "count": ocount})
        # Append any non-empty custom/extra source values present on disk not already listed
        for k in sorted(lower_counts.keys()):
            if k not in canonical_vals and lower_counts[k] > 0:
                display_options.append({"value": k, "label": k.capitalize(), "count": lower_counts[k], "is_extra": True})
        profile["source_filter"] = {
            "enabled": True,
            "label": str(raw_sf.get("label") or "Source"),
            "placement": str(raw_sf.get("placement") or "more"),
            "hide_empty_books": hide_empty_books,
            "groups": [
                {
                    "value": str(g["value"]).strip().lower(),
                    "label": str(g.get("label") or g["value"]),
                    "prefix_regex": str(g.get("prefix_regex") or "").strip(),
                }
                for g in raw_groups
                if isinstance(g, dict) and g.get("value")
            ],
            "all_options": all_options,
            "display_options": display_options,
            "infer_from_qid": raw_sf.get("infer_from_qid") if isinstance(raw_sf.get("infer_from_qid"), list) else [],
        }
    if virtual_syllabus_tree is not None:
        profile["virtual_syllabus_tree"] = virtual_syllabus_tree

    if write_cache:
        cache_dir = domain_dir / "_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        prof_path = cache_dir / "domain_profile.json"
        prof_path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")

    return profile


def load_cached_profile(domain_id: str, *, domains_root: Path | None = None) -> dict[str, Any] | None:
    root = Path(domains_root) if domains_root is not None else DOMAINS_ROOT
    prof_path = root / domain_id / "_cache" / "domain_profile.json"
    if not prof_path.is_file():
        return None
    try:
        data = json.loads(prof_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def ensure_domain_ready(
    domain_id: str,
    *,
    domains_root: Path | None = None,
    force_rebuild: bool = False,
) -> dict[str, Any]:
    """Ensure _cache/index.json, _cache/locate.sqlite, and _cache/domain_profile.json exist and are fresh."""
    root = Path(domains_root) if domains_root is not None else DOMAINS_ROOT
    if not is_valid_domain_slug(domain_id):
        raise ValueError(f"Invalid domain id: {domain_id!r}")
    domain_dir = safe_resolve_domain_path(root, domain_id)
    if not domain_dir.is_dir():
        raise FileNotFoundError(f"Domain directory not found: {domain_dir}")

    cache_dir = domain_dir / "_cache"
    index_path = cache_dir / "index.json"
    locate_path = cache_dir / "locate.sqlite"
    cur_fp = compute_domain_fingerprint(domain_dir)
    cached = load_cached_profile(domain_id, domains_root=root)

    stale = (
        force_rebuild
        or cached is None
        or cached.get("fingerprint") != cur_fp
        or not index_path.is_file()
        or not locate_path.is_file()
    )
    if not stale and cached is not None:
        return cached

    if force_rebuild or not index_path.is_file() or not locate_path.is_file() or (
        cached is not None and (
            cached.get("fingerprint", {}).get("bank_count") != cur_fp["bank_count"]
            or cached.get("fingerprint", {}).get("bank_max_mtime_ns") != cur_fp["bank_max_mtime_ns"]
        )
    ):
        if root.resolve() == DOMAINS_ROOT.resolve():
            import matrix_engine as me

            me.rebuild_index(domain_id)

    return inspect_domain(domain_id, domains_root=root, write_cache=True)
