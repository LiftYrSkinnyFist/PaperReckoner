"""
Group out_of_spec: true questions in ESAT domains into dedicated <MAJOR>.EXT
subtopics in _cache/syllabus_tree.json and remap their primary syllabus tag.
Idempotent; leaves all out_of_spec: false questions untouched.
"""

import json
import re
from collections import Counter
from pathlib import Path

import yaml

ROOT_DIR = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT_DIR / "domains"
ESAT_DOMAINS = ("esat_math", "esat_physics", "esat_chemistry")


def parse_md(md_path: Path) -> tuple[dict, str]:
    raw = md_path.read_text(encoding="utf-8")
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", raw, re.DOTALL)
    if not m:
        raise ValueError(f"Invalid YAML frontmatter: {md_path}")
    return yaml.safe_load(m.group(1)) or {}, m.group(2).lstrip("\r\n")


def write_md(md_path: Path, meta: dict, body: str) -> None:
    yaml_str = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, default_flow_style=False).strip()
    md_path.write_text(f"---\n{yaml_str}\n---\n\n{body}", encoding="utf-8")


def main() -> None:
    for dom in ESAT_DOMAINS:
        dom_dir = DOMAINS_DIR / dom
        bank_dir = dom_dir / "bank"
        tree_path = dom_dir / "_cache" / "syllabus_tree.json"

        oos_files: list[tuple[Path, dict, str, str]] = []
        majors_with_oos: set[str] = set()

        for md_path in sorted(bank_dir.glob("*.md")):
            meta, body = parse_md(md_path)
            if meta.get("out_of_spec") is not True:
                continue
            syl = list(meta.get("syllabus") or [])
            if not syl:
                continue
            major = str(syl[0]).split(".")[0].strip()
            majors_with_oos.add(major)
            oos_files.append((md_path, meta, body, major))

        if not oos_files:
            print(f"{dom}: 0 out_of_spec questions (untouched)")
            continue

        # Update _cache/syllabus_tree.json
        tree = json.loads(tree_path.read_text(encoding="utf-8"))
        added_subs = 0
        for topic in tree.get("topics", []):
            tid = str(topic.get("id", "")).strip()
            if tid in majors_with_oos or dom == "esat_physics":
                ext_id = f"{tid}.EXT"
                existing_ids = {str(s.get("id", "")) for s in topic.get("subtopics", [])}
                if ext_id not in existing_ids:
                    topic.setdefault("subtopics", []).append(
                        {
                            "id": ext_id,
                            "title": "Beyond ESAT Spec (Extension)",
                            "outcomes": [
                                {"id": ext_id, "text": "Beyond ESAT Spec (Extension)"}
                            ],
                        }
                    )
                    added_subs += 1

        # Recompute tree counts
        sub_cnt = sum(len(t.get("subtopics", [])) for t in tree.get("topics", []))
        out_cnt = sum(
            len(s.get("outcomes", []))
            for t in tree.get("topics", [])
            for s in t.get("subtopics", [])
        )
        tree["subtopic_count"] = sub_cnt
        tree["outcome_count"] = out_cnt
        tree["total_nodes"] = len(tree.get("topics", [])) + sub_cnt + out_cnt
        tree_path.write_text(json.dumps(tree, indent=2, ensure_ascii=False), encoding="utf-8")

        # Remap out_of_spec: true questions
        ext_counts: Counter[str] = Counter()
        for md_path, meta, body, major in oos_files:
            ext_code = f"{major}.EXT"
            old_syl = [str(c).strip() for c in (meta.get("syllabus") or []) if str(c).strip()]
            new_syl = [ext_code]
            for c in old_syl:
                if c != ext_code and c not in new_syl:
                    new_syl.append(c)
            meta["syllabus"] = new_syl[:3]
            write_md(md_path, meta, body)
            ext_counts[ext_code] += 1

        print(
            f"{dom}: remapped={len(oos_files)}, added_tree_subtopics={added_subs}, "
            f"counts={dict(sorted(ext_counts.items()))}"
        )


if __name__ == "__main__":
    main()
