#!/usr/bin/env python3
"""Local deterministic retrieval, pain-field state, and screenshot locator for PaperReckoner."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import re
import sqlite3
import sys
from pathlib import Path

import yaml
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DOMAIN = "caie_9702_p1"
PRIMITIVE_AXES = ("graph", "vector", "scaling", "system")

_ocr_engine = None


def get_user_state_db_path(domain: str = DEFAULT_DOMAIN) -> Path:
    """Return user_state.sqlite path: legacy domains/<id>/user_state.sqlite if present, else user_data/<id>/user_state.sqlite."""
    legacy = PROJECT_ROOT / "domains" / domain / "user_state.sqlite"
    if legacy.is_file():
        return legacy
    return PROJECT_ROOT / "user_data" / domain / "user_state.sqlite"


def get_domain_paths(domain: str = DEFAULT_DOMAIN) -> dict[str, Path]:
    dom = PROJECT_ROOT / "domains" / domain
    cache = dom / "_cache"
    return {
        "domain": dom,
        "schema": dom / "schema.json",
        "bank": dom / "bank",
        "assets": dom / "assets",
        "cache": cache,
        "index": cache / "index.json",
        "locate_db": cache / "locate.sqlite",
        "user_db": get_user_state_db_path(domain),
    }


def compute_dhash(img_path: Path, hash_size: int = 8, *, trim_white: bool = False) -> str:
    """Compute a 64-bit difference hash (16 hex chars) for an image."""
    from PIL import ImageOps

    with Image.open(img_path) as img:
        gray = img.convert("L")
        if trim_white:
            inv = ImageOps.invert(gray)
            mask = inv.point(lambda p: 255 if p > 10 else 0)
            bbox = mask.getbbox()
            if bbox:
                gray = gray.crop(bbox)
        gray = gray.resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
        pixels = list(gray.get_flattened_data()) if hasattr(gray, "get_flattened_data") else list(gray.getdata())
    bits = 0
    for row in range(hash_size):
        row_start = row * (hash_size + 1)
        for col in range(hash_size):
            bits = (bits << 1) | (1 if pixels[row_start + col] > pixels[row_start + col + 1] else 0)
    return f"{bits:016x}"


def hamming_distance_hex(h1: str, h2: str) -> int:
    return (int(h1, 16) ^ int(h2, 16)).bit_count()


def parse_question_md(md_path: Path) -> tuple[dict, str]:
    """Parse YAML frontmatter and strip ## Examiner's Report from body for indexing."""
    raw = md_path.read_text(encoding="utf-8")
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", raw, re.DOTALL)
    if not m:
        raise ValueError(f"Invalid YAML frontmatter in {md_path.name}")
    meta = yaml.safe_load(m.group(1)) or {}
    body = re.split(r"(?m)^##\s+Examiner's Report\s*$", m.group(2), maxsplit=1)[0].strip()
    return meta, body


def clean_body_for_fts(body: str) -> str:
    """Strip image markdown links and LaTeX formatting noise for clean FTS5 indexing."""
    txt = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", body)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = txt.replace("\\text", " ").replace("\\frac", " ").replace("\\times", " ")
    txt = re.sub(r"[^A-Za-z0-9_.\s-]", " ", txt)
    return re.sub(r"\s+", " ", txt).strip()


def _decode_if_shifted(txt: str) -> str:
    # CAIE shifted-CMap PDFs shift space (32) -> 0x03, so they contain almost no normal spaces.
    if any(1 <= ord(c) <= 31 for c in txt) and txt.count(" ") < max(2, len(txt) * 0.05):
        return "".join(chr(ord(c) + 29) if 1 <= ord(c) <= 97 else c for c in txt)
    return txt


def _is_garbled_text(txt: str) -> bool:
    """Return True if extracted text has shifted ToUnicode CMap / low ASCII ratio."""
    non_ws = re.sub(r"\s+", "", txt or "")
    if len(non_ws) < 10:
        return False
    if any(1 <= ord(c) <= 8 or 0x0372 <= ord(c) <= 0x037B for c in non_ws):
        return True
    ascii_ok = sum(1 for c in non_ws if c.isascii() and (c.isalnum() or c in ".,;:+-=()[]/%"))
    return (ascii_ok / len(non_ws)) < 0.45


def _extract_segs_text(
    segs: list,
    paper_id: str,
    pdf_docs: dict,
    paths: dict,
    qp_dir: Path,
    decode_shifted: bool = True,
) -> str:
    import pymupdf as fitz
    segs_txt = []
    for seg in segs:
        seg_file = seg.get("file")
        doc_key = seg_file or paper_id
        if doc_key not in pdf_docs:
            if seg_file:
                p1 = (paths["domain"] / "raw" / seg_file).resolve()
                p1_dom = (paths["domain"] / seg_file).resolve()
                p2 = qp_dir / seg_file
                cand = p1 if p1.is_file() else (p1_dom if p1_dom.is_file() else (p2 if p2.is_file() else None))
            else:
                p0 = qp_dir / f"{paper_id}.pdf"
                cand = p0 if p0.is_file() else None
            if cand is not None:
                pdf_docs[doc_key] = fitz.open(cand)
        doc = pdf_docs.get(doc_key)
        if doc is not None:
            p_idx = int(seg["page"])
            rect = fitz.Rect(seg["rect"])
            raw_t = doc[p_idx].get_text("text", clip=rect)
            segs_txt.append(_decode_if_shifted(raw_t) if decode_shifted else (raw_t or ""))
    return re.sub(r"\s+", " ", " ".join(segs_txt)).strip()


def rebuild_index(domain: str = DEFAULT_DOMAIN) -> dict:
    """Build _cache/index.json and _cache/locate.sqlite (FTS5 from native PDF + dHash) from bank/ and assets/."""
    import pymupdf as fitz

    paths = get_domain_paths(domain)
    paths["cache"].mkdir(parents=True, exist_ok=True)
    md_files = sorted(paths["bank"].glob("*.md"))
    qp_dir = paths["bank"].parent / "raw" / "qp"
    pdf_docs: dict[str, fitz.Document] = {}

    records: list[dict] = []
    fts_rows: list[tuple[str, str]] = []
    hash_rows: list[tuple[str, str, str]] = []

    try:
        for md_path in md_files:
            meta, body = parse_question_md(md_path)
            qid = str(meta.get("id") or md_path.stem)
            images = re.findall(r"!\[[^\]]*\]\(\.\./assets/([^)]+)\)", body)
            syllabus = meta.get("syllabus") or []
            if isinstance(syllabus, str):
                syllabus = [syllabus]
            fmt = meta.get("format") or []
            if isinstance(fmt, str):
                fmt = [fmt]
            crop = meta.get("crop")
            crops_arr = meta.get("crops")
            if not crop and isinstance(crops_arr, list):
                crop_for_fts = [
                    {"page": int(s[0]), "rect": [float(s[1]), float(s[2]), float(s[3]), float(s[4])]}
                    for s in crops_arr
                    if isinstance(s, (list, tuple)) and len(s) >= 5
                ]
            else:
                crop_for_fts = crop

            rec = {
                "id": qid,
                "syllabus": [str(s) for s in syllabus],
                "format": [str(f) for f in fmt],
                "answer": meta.get("answer"),
                "vec": meta.get("vec"),
                "vec_ver": meta.get("vec_ver"),
                "images": images,
                "crop": crop,
            }
            for opt_k in ("series", "source", "year", "paper", "q_num", "parent_qid", "part", "section", "marks", "stem_crops", "part_crops", "ms_scope", "crops", "ms_crops", "er_crops", "er_md", "ms_md", "choices_count", "depends_on", "out_of_spec", "also_in", "needs_domain_verify"):
                if meta.get(opt_k) is not None:
                    rec[opt_k] = str(meta[opt_k]).strip().lower() if opt_k == "source" else meta[opt_k]
            records.append(rec)

            fts_text = ""
            paper_id = qid.rsplit("_q", 1)[0]
            if crop_for_fts and isinstance(crop_for_fts, list):
                fts_text = _extract_segs_text(crop_for_fts, paper_id, pdf_docs, paths, qp_dir, decode_shifted=True)
            er_for_fts = meta.get("er_crop")
            if not er_for_fts and isinstance(meta.get("er_crops"), list):
                m_er = re.match(r"^(\d{4}_[msw]\d{2})_qp_", paper_id)
                if m_er:
                    er_for_fts = [
                        {"file": f"er/{m_er.group(1)}_er.pdf", "page": int(s[0]), "rect": [float(s[1]), float(s[2]), float(s[3]), float(s[4])]}
                        for s in meta["er_crops"]
                        if isinstance(s, (list, tuple)) and len(s) >= 5
                    ]
            if (not fts_text or _is_garbled_text(fts_text)) and isinstance(er_for_fts, list):
                er_txt = _extract_segs_text(er_for_fts, paper_id, pdf_docs, paths, qp_dir, decode_shifted=False)
                if er_txt and not _is_garbled_text(er_txt):
                    fts_text = er_txt
            if not fts_text:
                fts_text = clean_body_for_fts(body)
            fts_rows.append((qid, fts_text))

            q_crop_png = paths["assets"] / "q_crops" / f"{qid}.png"
            if q_crop_png.is_file():
                hash_rows.append((qid, f"q_crops/{qid}.png", compute_dhash(q_crop_png)))
            else:
                for img_name in images:
                    img_path = paths["assets"] / img_name
                    if img_path.is_file():
                        hash_rows.append((qid, img_name, compute_dhash(img_path)))
    finally:
        for doc in pdf_docs.values():
            doc.close()

    index_payload = {
        "domain": domain,
        "total_questions": len(records),
        "tagged_questions": sum(1 for r in records if r.get("vec")),
        "total_images_hashed": len(hash_rows),
        "questions": records,
    }
    paths["index"].write_text(
        json.dumps(index_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    if paths["locate_db"].is_file():
        paths["locate_db"].unlink()
    conn = sqlite3.connect(paths["locate_db"])
    try:
        conn.execute("CREATE VIRTUAL TABLE questions_fts USING fts5(id UNINDEXED, body)")
        conn.execute("CREATE TABLE image_hashes (qid TEXT, img_name TEXT, dhash TEXT)")
        conn.execute("CREATE INDEX idx_image_hashes_qid ON image_hashes(qid)")
        conn.executemany("INSERT INTO questions_fts (id, body) VALUES (?, ?)", fts_rows)
        conn.executemany("INSERT INTO image_hashes (qid, img_name, dhash) VALUES (?, ?, ?)", hash_rows)
        conn.commit()
    finally:
        conn.close()

    return index_payload


_INDEX_BANK_DIR_CACHE: dict[str, tuple[int, int]] = {}  # domain -> (bank_mtime_ns, bank_md_count)


def load_index(domain: str = DEFAULT_DOMAIN) -> dict:
    import os

    paths = get_domain_paths(domain)
    idx_path = paths["index"]
    bank_dir = paths["bank"]
    if not idx_path.is_file():
        data = rebuild_index(domain)
        if bank_dir.is_dir():
            try:
                _INDEX_BANK_DIR_CACHE[domain] = (bank_dir.stat().st_mtime_ns, len(data.get("questions", [])))
            except OSError:
                pass
        return data

    data = json.loads(idx_path.read_text(encoding="utf-8"))
    if bank_dir.is_dir():
        try:
            cur_mtime = bank_dir.stat().st_mtime_ns
            cached = _INDEX_BANK_DIR_CACHE.get(domain)
            questions = data.get("questions", [])
            if cached is None or cached[0] != cur_mtime or cached[1] != len(questions):
                disk_qids = {
                    e.name[:-3]
                    for e in os.scandir(bank_dir)
                    if e.is_file() and e.name.lower().endswith(".md")
                }
                idx_qids = {str(q.get("id") or "") for q in questions}
                if disk_qids != idx_qids:
                    data = rebuild_index(domain)
                    try:
                        import domain_inspector as di
                        di.inspect_domain(domain, domains_root=PROJECT_ROOT / "domains", write_cache=True)
                    except Exception:
                        pass
                _INDEX_BANK_DIR_CACHE[domain] = (cur_mtime, len(data.get("questions", [])))
        except OSError:
            pass
    return data


def update_question_in_index(domain: str, qid: str, updated_meta: dict) -> bool:
    """Atomically update one question's metadata inside _cache/index.json without full rebuild."""
    import os

    paths = get_domain_paths(domain)
    if not paths["index"].is_file():
        rebuild_index(domain)
        return True
    index_data = json.loads(paths["index"].read_text(encoding="utf-8"))
    found = False
    for q in index_data.get("questions", []):
        if q.get("id") == qid:
            if "syllabus" in updated_meta:
                q["syllabus"] = [str(s) for s in (updated_meta.get("syllabus") or [])]
            if "answer" in updated_meta:
                q["answer"] = str(updated_meta.get("answer") or "")
            if "out_of_spec" in updated_meta:
                q["out_of_spec"] = bool(updated_meta.get("out_of_spec"))
            if "manual_verified" in updated_meta:
                q["manual_verified"] = bool(updated_meta.get("manual_verified"))
            if "manual_verified_at" in updated_meta:
                q["manual_verified_at"] = updated_meta.get("manual_verified_at")
            for opt_k in ("er_md", "ms_md", "source", "topic"):
                if updated_meta.get(opt_k):
                    q[opt_k] = updated_meta[opt_k]
                else:
                    q.pop(opt_k, None)
            found = True
            break
    if found:
        tmp_path = paths["index"].with_suffix(".json.tmp")
        tmp_path.write_text(
            json.dumps(index_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        os.replace(tmp_path, paths["index"])
    return found


def load_schema(domain: str = DEFAULT_DOMAIN) -> dict:
    p = get_domain_paths(domain)["schema"]
    if not p.is_file():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


# === Layer 3: User Pain Field (user_state.sqlite) ===

def init_user_state(domain: str = DEFAULT_DOMAIN) -> sqlite3.Connection:
    db_path = get_domain_paths(domain)["user_db"]
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS question_state (
            qid TEXT PRIMARY KEY,
            attempts INTEGER NOT NULL DEFAULT 0,
            last_result TEXT,
            last_date TEXT,
            pain_weight REAL NOT NULL DEFAULT 0.0,
            attempt_history TEXT NOT NULL DEFAULT '[]'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS bookmarks (
            domain TEXT NOT NULL,
            qid TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            is_saved INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (domain, qid)
        )
        """
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(bookmarks)").fetchall()}
    if "is_saved" not in cols:
        conn.execute("ALTER TABLE bookmarks ADD COLUMN is_saved INTEGER NOT NULL DEFAULT 1")
    if "updated_at" not in cols:
        conn.execute("ALTER TABLE bookmarks ADD COLUMN updated_at TEXT")
    conn.execute("UPDATE bookmarks SET updated_at = created_at WHERE updated_at IS NULL OR updated_at = ''")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS practice_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            domain TEXT NOT NULL,
            session_id TEXT NOT NULL DEFAULT '',
            correct INTEGER NOT NULL,
            total INTEGER NOT NULL,
            accuracy REAL NOT NULL,
            duration_sec INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def backfill_practice_runs(domain: str = DEFAULT_DOMAIN) -> int:
    """Idempotently reconstruct historical practice_runs from question_state attempt_history."""
    conn = init_user_state(domain)
    inserted = 0
    try:
        rows = conn.execute("SELECT qid, attempt_history FROM question_state").fetchall()
        by_date: dict[str, list[int]] = {}
        for _, hist_raw in rows:
            for h in json.loads(hist_raw or "[]"):
                d = str(h.get("date") or "").strip()
                res = str(h.get("result") or "").strip().lower()
                if not d or res not in ("pass", "fail"):
                    continue
                pair = by_date.setdefault(d, [0, 0])
                pair[1] += 1
                if res == "pass":
                    pair[0] += 1

        existing_sids = {
            r[0]
            for r in conn.execute("SELECT session_id FROM practice_runs WHERE domain = ?", (domain,)).fetchall()
        }
        for d in sorted(by_date.keys()):
            c_cnt, t_cnt = by_date[d]
            if t_cnt < 2:
                continue
            sid = f"backfill_{d}"
            if sid in existing_sids:
                continue
            acc = round((c_cnt / t_cnt) * 100.0, 1)
            conn.execute(
                "INSERT INTO practice_runs (domain, session_id, correct, total, accuracy, duration_sec, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (domain, sid, c_cnt, t_cnt, acc, 0, f"{d}T12:00:00+00:00"),
            )
            inserted += 1
        conn.commit()
    finally:
        conn.close()
    return inserted


def _count_tag_links(domain: str, qid: str) -> int:
    tconn = init_saved_tags_db()
    try:
        return int(
            tconn.execute(
                "SELECT COUNT(*) FROM saved_question_tags WHERE domain = ? AND qid = ?",
                (domain, qid),
            ).fetchone()[0]
        )
    finally:
        tconn.close()


def get_bookmarks(domain: str = DEFAULT_DOMAIN, *, include_unsaved: bool = False) -> list[dict]:
    """Return bookmarks for a domain ordered by created_at DESC."""
    conn = init_user_state(domain)
    try:
        if include_unsaved:
            rows = conn.execute(
                "SELECT qid, note, created_at, is_saved, updated_at FROM bookmarks WHERE domain = ? ORDER BY created_at DESC, qid ASC",
                (domain,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT qid, note, created_at, is_saved, updated_at FROM bookmarks WHERE domain = ? AND is_saved = 1 ORDER BY created_at DESC, qid ASC",
                (domain,),
            ).fetchall()
    finally:
        conn.close()
    return [
        {"qid": r[0], "note": r[1], "created_at": r[2], "is_saved": bool(r[3]), "updated_at": r[4] or r[2]}
        for r in rows
    ]


def get_saved_id_set(domain: str = DEFAULT_DOMAIN) -> set[str]:
    """Return set of QIDs with is_saved = 1 for a domain."""
    conn = init_user_state(domain)
    try:
        rows = conn.execute(
            "SELECT qid FROM bookmarks WHERE domain = ? AND is_saved = 1",
            (domain,),
        ).fetchall()
    finally:
        conn.close()
    return {r[0] for r in rows}


def get_bookmark_map(domain: str = DEFAULT_DOMAIN, *, saved_only: bool = False) -> dict[str, str]:
    """Return {qid: note} for a domain (all rows by default so notes persist when unsaved)."""
    conn = init_user_state(domain)
    try:
        if saved_only:
            rows = conn.execute(
                "SELECT qid, note FROM bookmarks WHERE domain = ? AND is_saved = 1",
                (domain,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT qid, note FROM bookmarks WHERE domain = ?",
                (domain,),
            ).fetchall()
    finally:
        conn.close()
    return {r[0]: r[1] for r in rows}


def toggle_bookmark(qid: str, domain: str = DEFAULT_DOMAIN) -> dict:
    """Toggle is_saved for (domain, qid); never delete non-empty note or tagged rows."""
    conn = init_user_state(domain)
    try:
        row = conn.execute(
            "SELECT is_saved, note FROM bookmarks WHERE domain = ? AND qid = ?",
            (domain, qid),
        ).fetchone()
        if row is not None and int(row[0]) == 1:
            note_txt = str(row[1] or "")
            has_note = bool(note_txt.strip())
            has_tags = _count_tag_links(domain, qid) > 0
            if has_note or has_tags:
                conn.execute(
                    "UPDATE bookmarks SET is_saved = 0 WHERE domain = ? AND qid = ?",
                    (domain, qid),
                )
            else:
                conn.execute(
                    "DELETE FROM bookmarks WHERE domain = ? AND qid = ?",
                    (domain, qid),
                )
            is_saved = False
        elif row is not None:
            now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
            conn.execute(
                "UPDATE bookmarks SET is_saved = 1, updated_at = ? WHERE domain = ? AND qid = ?",
                (now_iso, domain, qid),
            )
            is_saved = True
        else:
            now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
            conn.execute(
                "INSERT INTO bookmarks (domain, qid, note, created_at, updated_at, is_saved) VALUES (?, ?, '', ?, ?, 1)",
                (domain, qid, now_iso, now_iso),
            )
            is_saved = True
        conn.commit()
        count = conn.execute(
            "SELECT COUNT(*) FROM bookmarks WHERE domain = ? AND is_saved = 1",
            (domain,),
        ).fetchone()[0]
    finally:
        conn.close()
    return {"domain": domain, "qid": qid, "bookmarked": is_saved, "is_saved": is_saved, "count": int(count)}


def set_bookmark_note(qid: str, note: str, domain: str = DEFAULT_DOMAIN) -> dict:
    """Save note text without forcing is_saved = 1; clean up empty unsaved untagged rows."""
    conn = init_user_state(domain)
    try:
        row = conn.execute(
            "SELECT is_saved FROM bookmarks WHERE domain = ? AND qid = ?",
            (domain, qid),
        ).fetchone()
        note_clean = str(note or "")
        is_empty = not note_clean.strip()
        if row is None:
            if is_empty and _count_tag_links(domain, qid) == 0:
                is_saved = False
            else:
                now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
                conn.execute(
                    "INSERT INTO bookmarks (domain, qid, note, created_at, updated_at, is_saved) VALUES (?, ?, ?, ?, ?, 0)",
                    (domain, qid, note_clean, now_iso, now_iso),
                )
                is_saved = False
        else:
            cur_saved = int(row[0])
            if is_empty and cur_saved == 0 and _count_tag_links(domain, qid) == 0:
                conn.execute(
                    "DELETE FROM bookmarks WHERE domain = ? AND qid = ?",
                    (domain, qid),
                )
                is_saved = False
            else:
                now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
                conn.execute(
                    "UPDATE bookmarks SET note = ?, updated_at = ? WHERE domain = ? AND qid = ?",
                    (note_clean, now_iso, domain, qid),
                )
                is_saved = bool(cur_saved)
        conn.commit()
        count = conn.execute(
            "SELECT COUNT(*) FROM bookmarks WHERE domain = ? AND is_saved = 1",
            (domain,),
        ).fetchone()[0]
    finally:
        conn.close()
    return {"domain": domain, "qid": qid, "bookmarked": is_saved, "is_saved": is_saved, "note": note_clean, "count": int(count)}


def init_saved_tags_db() -> sqlite3.Connection:
    """Idempotently initialize cross-domain saved_tags and saved_question_tags tables."""
    db_path = PROJECT_ROOT / "domains" / "user_state.sqlite"
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS saved_tags (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL COLLATE NOCASE,
            pinned INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS saved_question_tags (
            domain TEXT NOT NULL,
            qid TEXT NOT NULL,
            tag_id INTEGER NOT NULL,
            PRIMARY KEY (domain, qid, tag_id),
            FOREIGN KEY (tag_id) REFERENCES saved_tags(id) ON DELETE CASCADE
        )
        """
    )
    conn.commit()
    return conn


def list_saved_tags(valid_pairs: set[tuple[str, str]] | None = None) -> list[dict]:
    """Return all saved_tags with pinned flag and usage count."""
    conn = init_saved_tags_db()
    try:
        tag_rows = conn.execute(
            "SELECT id, name, pinned, created_at FROM saved_tags ORDER BY pinned DESC, name COLLATE NOCASE ASC"
        ).fetchall()
        link_rows = conn.execute("SELECT tag_id, domain, qid FROM saved_question_tags").fetchall()
    finally:
        conn.close()

    counts: dict[int, int] = {}
    for tid, dom, qid in link_rows:
        if valid_pairs is not None and (dom, qid) not in valid_pairs:
            continue
        counts[int(tid)] = counts.get(int(tid), 0) + 1

    return [
        {
            "id": int(r[0]),
            "name": str(r[1]),
            "pinned": bool(r[2]),
            "count": counts.get(int(r[0]), 0),
            "created_at": str(r[3]),
        }
        for r in tag_rows
    ]


def create_saved_tag(name: str) -> dict:
    clean = name.strip()
    if not clean:
        raise ValueError("Tag name cannot be empty.")
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    conn = init_saved_tags_db()
    try:
        existing = conn.execute(
            "SELECT id, name, pinned, created_at FROM saved_tags WHERE name = ? COLLATE NOCASE",
            (clean,),
        ).fetchone()
        if existing:
            raise ValueError(f"Tag already exists: {existing[1]}")
        cur = conn.execute(
            "INSERT INTO saved_tags (name, pinned, created_at) VALUES (?, 0, ?)",
            (clean, now_iso),
        )
        conn.commit()
        tid = int(cur.lastrowid)
    finally:
        conn.close()
    return {"id": tid, "name": clean, "pinned": False, "count": 0, "created_at": now_iso}


def update_saved_tag(tag_id: int, name: str | None = None, pinned: bool | None = None) -> dict:
    conn = init_saved_tags_db()
    try:
        row = conn.execute(
            "SELECT id, name, pinned, created_at FROM saved_tags WHERE id = ?",
            (tag_id,),
        ).fetchone()
        if not row:
            raise KeyError(f"Tag not found: {tag_id}")
        new_name = str(row[1])
        new_pinned = int(row[2])
        if name is not None:
            clean = name.strip()
            if not clean:
                raise ValueError("Tag name cannot be empty.")
            dup = conn.execute(
                "SELECT id FROM saved_tags WHERE name = ? COLLATE NOCASE AND id != ?",
                (clean, tag_id),
            ).fetchone()
            if dup:
                raise ValueError(f"Tag already exists: {clean}")
            new_name = clean
        if pinned is not None:
            new_pinned = 1 if pinned else 0
        conn.execute(
            "UPDATE saved_tags SET name = ?, pinned = ? WHERE id = ?",
            (new_name, new_pinned, tag_id),
        )
        conn.commit()
        cnt = conn.execute(
            "SELECT COUNT(*) FROM saved_question_tags WHERE tag_id = ?",
            (tag_id,),
        ).fetchone()[0]
    finally:
        conn.close()
    return {
        "id": int(tag_id),
        "name": new_name,
        "pinned": bool(new_pinned),
        "count": int(cnt),
        "created_at": str(row[3]),
    }


def delete_saved_tag(tag_id: int) -> dict:
    conn = init_saved_tags_db()
    try:
        cur = conn.execute("DELETE FROM saved_tags WHERE id = ?", (tag_id,))
        conn.commit()
        if cur.rowcount == 0:
            raise KeyError(f"Tag not found: {tag_id}")
    finally:
        conn.close()
    return {"deleted": int(tag_id)}


def get_question_tags_map() -> dict[tuple[str, str], list[dict]]:
    conn = init_saved_tags_db()
    try:
        rows = conn.execute(
            """
            SELECT sqt.domain, sqt.qid, st.id, st.name, st.pinned
            FROM saved_question_tags sqt
            JOIN saved_tags st ON st.id = sqt.tag_id
            ORDER BY st.pinned DESC, st.name COLLATE NOCASE ASC
            """
        ).fetchall()
    finally:
        conn.close()
    out: dict[tuple[str, str], list[dict]] = {}
    for dom, qid, tid, name, pinned in rows:
        out.setdefault((str(dom), str(qid)), []).append(
            {"id": int(tid), "name": str(name), "pinned": bool(pinned)}
        )
    return out


def _resolve_or_create_tag(conn: sqlite3.Connection, tag_id: int | None, tag_name: str | None, create_if_missing: bool) -> int | None:
    if tag_id is not None:
        row = conn.execute("SELECT id FROM saved_tags WHERE id = ?", (int(tag_id),)).fetchone()
        if not row:
            raise KeyError(f"Tag not found: {tag_id}")
        return int(row[0])
    clean = (tag_name or "").strip()
    if not clean:
        raise ValueError("tag_id or tag_name is required.")
    row = conn.execute(
        "SELECT id FROM saved_tags WHERE name = ? COLLATE NOCASE",
        (clean,),
    ).fetchone()
    if row:
        return int(row[0])
    if not create_if_missing:
        return None
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    cur = conn.execute(
        "INSERT INTO saved_tags (name, pinned, created_at) VALUES (?, 0, ?)",
        (clean, now_iso),
    )
    return int(cur.lastrowid)


def set_question_tag(
    domain: str,
    qid: str,
    *,
    tag_id: int | None = None,
    tag_name: str | None = None,
    add: bool = True,
) -> list[dict]:
    conn = init_saved_tags_db()
    try:
        tid = _resolve_or_create_tag(conn, tag_id, tag_name, create_if_missing=add)
        if tid is not None:
            if add:
                conn.execute(
                    "INSERT OR IGNORE INTO saved_question_tags (domain, qid, tag_id) VALUES (?, ?, ?)",
                    (domain, qid, tid),
                )
            else:
                conn.execute(
                    "DELETE FROM saved_question_tags WHERE domain = ? AND qid = ? AND tag_id = ?",
                    (domain, qid, tid),
                )
            conn.commit()
        rows = conn.execute(
            """
            SELECT st.id, st.name, st.pinned
            FROM saved_question_tags sqt
            JOIN saved_tags st ON st.id = sqt.tag_id
            WHERE sqt.domain = ? AND sqt.qid = ?
            ORDER BY st.pinned DESC, st.name COLLATE NOCASE ASC
            """,
            (domain, qid),
        ).fetchall()
    finally:
        conn.close()
    return [{"id": int(r[0]), "name": str(r[1]), "pinned": bool(r[2])} for r in rows]


def batch_saved_action(
    action: str,
    targets: list[tuple[str, str]],
    *,
    tag_id: int | None = None,
    tag_name: str | None = None,
) -> dict:
    act = action.strip().lower()
    if act not in ("add_tag", "remove_tag", "remove_saved"):
        raise ValueError(f"Unsupported batch action: {action}")
    affected = 0
    if act in ("add_tag", "remove_tag"):
        conn = init_saved_tags_db()
        try:
            tid = _resolve_or_create_tag(conn, tag_id, tag_name, create_if_missing=(act == "add_tag"))
            if tid is not None:
                for dom, qid in targets:
                    if act == "add_tag":
                        cur = conn.execute(
                            "INSERT OR IGNORE INTO saved_question_tags (domain, qid, tag_id) VALUES (?, ?, ?)",
                            (dom, qid, tid),
                        )
                    else:
                        cur = conn.execute(
                            "DELETE FROM saved_question_tags WHERE domain = ? AND qid = ? AND tag_id = ?",
                            (dom, qid, tid),
                        )
                    affected += cur.rowcount
                conn.commit()
        finally:
            conn.close()
        return {"action": act, "affected": affected, "tag_id": tid}

    # remove_saved
    by_dom: dict[str, list[str]] = {}
    for dom, qid in targets:
        by_dom.setdefault(dom, []).append(qid)
    for dom, qids in by_dom.items():
        dconn = init_user_state(dom)
        try:
            for qid in qids:
                cur = dconn.execute("DELETE FROM bookmarks WHERE domain = ? AND qid = ?", (dom, qid))
                affected += cur.rowcount
            dconn.commit()
        finally:
            dconn.close()
    tconn = init_saved_tags_db()
    try:
        for dom, qid in targets:
            tconn.execute("DELETE FROM saved_question_tags WHERE domain = ? AND qid = ?", (dom, qid))
        tconn.commit()
    finally:
        tconn.close()
    return {"action": act, "affected": affected}


def record_attempt(
    qid: str, passed: bool, *, date_str: str | None = None, domain: str = DEFAULT_DOMAIN
) -> dict:
    """Update question_state on pass (max(0, pain - 1)) or fail (+1.0)."""
    conn = init_user_state(domain)
    try:
        cur = conn.execute(
            "SELECT attempts, pain_weight, attempt_history FROM question_state WHERE qid = ?",
            (qid,),
        ).fetchone()
        attempts, pain, hist_raw = cur if cur else (0, 0.0, "[]")
        history = json.loads(hist_raw)
        result_str = "pass" if passed else "fail"
        when = date_str or dt.date.today().isoformat()
        new_pain = round(max(0.0, pain - 1.0), 4) if passed else round(pain + 1.0, 4)
        history.append({"date": when, "result": result_str})

        conn.execute(
            """
            INSERT INTO question_state (qid, attempts, last_result, last_date, pain_weight, attempt_history)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(qid) DO UPDATE SET
                attempts = excluded.attempts,
                last_result = excluded.last_result,
                last_date = excluded.last_date,
                pain_weight = excluded.pain_weight,
                attempt_history = excluded.attempt_history
            """,
            (qid, attempts + 1, result_str, when, new_pain, json.dumps(history)),
        )
        conn.commit()
        return {"qid": qid, "attempts": attempts + 1, "last_result": result_str, "pain_weight": new_pain}
    finally:
        conn.close()


def aggregate_topic_pain(domain: str = DEFAULT_DOMAIN) -> dict[str, float]:
    """Aggregate pain_weight across syllabus codes: 1.0 for primary, 0.5 for each secondary."""
    index = load_index(domain)
    by_id = {q["id"]: q for q in index["questions"]}
    conn = init_user_state(domain)
    try:
        rows = conn.execute("SELECT qid, pain_weight FROM question_state WHERE pain_weight > 0").fetchall()
    finally:
        conn.close()

    topic_pain: dict[str, float] = {}
    for qid, pain in rows:
        q = by_id.get(qid)
        if not q or not q.get("syllabus"):
            continue
        for idx, code in enumerate(q["syllabus"]):
            weight = 1.0 if idx == 0 else 0.5
            topic_pain[code] = round(topic_pain.get(code, 0.0) + pain * weight, 4)
    return dict(sorted(topic_pain.items(), key=lambda kv: -kv[1]))


def _get_question_primary_tag(q: dict) -> str:
    """Return a question's primary syllabus tag: primary_syllabus if set, else syllabus[0]."""
    prim = str(q.get("primary_syllabus") or "").strip()
    if prim:
        return prim
    syl = q.get("syllabus") or []
    if isinstance(syl, list) and syl:
        return str(syl[0]).strip()
    if isinstance(syl, str) and syl.strip():
        return syl.strip()
    return ""


def _tag_matches_prefix(tag: str, code: str) -> bool:
    """Boundary-safe prefix match: '10.2' matches '10.2' and '10.2.1', not '10.20'."""
    t = str(tag or "").strip()
    c = str(code or "").strip()
    if not t or not c:
        return False
    return t == c or t.startswith(c + ".")


def _question_matches_topic(q: dict, code: str, primary_only: bool = False) -> bool:
    """Return True if question q matches syllabus prefix code under primary_only semantics."""
    if primary_only:
        return _tag_matches_prefix(_get_question_primary_tag(q), code)
    prim = str(q.get("primary_syllabus") or "").strip()
    if prim and _tag_matches_prefix(prim, code):
        return True
    syl = q.get("syllabus") or []
    if isinstance(syl, str):
        return _tag_matches_prefix(syl, code)
    return any(_tag_matches_prefix(str(s), code) for s in syl)


def get_source_filter_groups(domain: str) -> dict[str, re.Pattern[str]]:
    """Return {group_value_lower: compiled_regex} from domain_profile.json source_filter.groups."""
    try:
        prof_path = get_domain_paths(domain)["cache"] / "domain_profile.json"
        if not prof_path.is_file():
            return {}
        prof = json.loads(prof_path.read_text(encoding="utf-8"))
        sf = prof.get("source_filter") if isinstance(prof, dict) else None
        if not isinstance(sf, dict):
            return {}
        out: dict[str, re.Pattern[str]] = {}
        for g in sf.get("groups") or []:
            if isinstance(g, dict) and g.get("value") and g.get("prefix_regex"):
                try:
                    out[str(g["value"]).strip().lower()] = re.compile(str(g["prefix_regex"]).strip(), re.IGNORECASE)
                except re.error:
                    pass
        return out
    except Exception:
        return {}


def _matches_facets(
    q: dict,
    facets: dict[str, list[str]] | None,
    source_groups: dict[str, re.Pattern[str]] | None = None,
) -> bool:
    if not facets:
        return True
    for fk, fvals in facets.items():
        if not fvals:
            continue
        raw_v = q.get(fk)
        if raw_v is None:
            return False
        wanted = {str(x).strip().lower() for x in fvals if str(x).strip()}
        cands = (
            [str(x).strip().lower() for x in raw_v]
            if isinstance(raw_v, list)
            else [str(raw_v).strip().lower()]
        )
        matched = False
        for cv in cands:
            if cv in wanted:
                matched = True
                break
            if fk == "source" and source_groups:
                for w in wanted:
                    pat = source_groups.get(w)
                    if pat and pat.match(cv):
                        matched = True
                        break
            if matched:
                break
        if not matched:
            return False
    return True


def get_topic_counts(
    domain: str = DEFAULT_DOMAIN,
    series: str | list[str] | None = None,
    primary_only: bool = False,
    facets: dict[str, list[str]] | None = None,
) -> dict:
    """Count available questions per syllabus prefix from _cache/index.json."""
    index = load_index(domain)
    all_questions = index.get("questions", [])
    questions = [q for q in all_questions if _matches_series(q, series)] if series else all_questions
    if facets:
        sg = get_source_filter_groups(domain) if "source" in facets else None
        questions = [q for q in questions if _matches_facets(q, facets, source_groups=sg)]
    paths = get_domain_paths(domain)
    syl_path = paths["cache"] / "syllabus_tree.json"

    codes: set[str] = set()
    if syl_path.is_file():
        tree = json.loads(syl_path.read_text(encoding="utf-8"))
        for topic in tree.get("topics", []):
            tid = str(topic.get("id", "")).strip()
            if tid:
                codes.add(tid)
            for sub in topic.get("subtopics", []):
                sid = str(sub.get("id", "")).strip()
                if sid:
                    codes.add(sid)
                for out in sub.get("outcomes", []):
                    oid = str(out.get("id", "")).strip() if isinstance(out, dict) else ""
                    if oid:
                        codes.add(oid)

    for q in questions:
        for code in q.get("syllabus") or []:
            c = str(code).strip()
            if c:
                codes.add(c)
                parts = c.split(".")
                for i in range(1, len(parts)):
                    codes.add(".".join(parts[:i]))

    counts: dict[str, int] = {}
    for code in sorted(codes):
        counts[code] = sum(
            1 for q in questions if _question_matches_topic(q, code, primary_only=primary_only)
        )

    tagged = sum(1 for q in questions if _get_question_primary_tag(q))
    unclassified = len(questions) - tagged
    return {"total": len(questions), "tagged": tagged, "unclassified": unclassified, "counts": counts}


def get_attempt_records(domain: str = DEFAULT_DOMAIN) -> list[dict]:
    """Return all attempted questions from user_state.sqlite joined with syllabus."""
    index = load_index(domain)
    by_id = {q["id"]: q for q in index.get("questions", [])}
    conn = init_user_state(domain)
    try:
        rows = conn.execute(
            "SELECT qid, attempts, last_result, last_date, pain_weight "
            "FROM question_state ORDER BY last_date DESC, attempts DESC, qid ASC"
        ).fetchall()
    finally:
        conn.close()

    return [
        {
            "id": qid,
            "syllabus": by_id.get(qid, {}).get("syllabus") or [],
            "attempts": attempts,
            "last_result": last_result,
            "last_date": last_date,
            "pain_weight": pain_weight,
        }
        for qid, attempts, last_result, last_date, pain_weight in rows
    ]


def clear_all_records(domain: str = DEFAULT_DOMAIN) -> dict:
    """Clear all attempt records from user_state.sqlite without touching bank/."""
    conn = init_user_state(domain)
    try:
        count = conn.execute("SELECT COUNT(*) FROM question_state").fetchone()[0]
        conn.execute("DELETE FROM question_state")
        conn.commit()
        return {"cleared": int(count)}
    finally:
        conn.close()


# === Dual-Mode Retrieval ===

def _vec_distance(v1: dict, v2: dict, axes: list[str], alphas: dict[str, float] | None = None) -> float:
    total = 0.0
    for ax in axes:
        w = float(alphas.get(ax, 1.0)) if alphas else 1.0
        diff = float(v1.get(ax, 1.0)) - float(v2.get(ax, 1.0))
        total += w * (diff * diff)
    return math.sqrt(total)


def _paper_sort_key(domain: str, paper_id: str) -> tuple:
    if domain.startswith("caie_"):
        m = re.match(r"^\d{4}_([msw])(\d{2})_qp_(\d{2})$", paper_id)
        if m:
            sess_ord = {"w": 3, "s": 2, "m": 1}.get(m.group(1), 0)
            return (2000 + int(m.group(2)), sess_ord, paper_id)
    if domain == "physics_bowl":
        m = re.match(r"^pb_(\d{4})_div([12])$", paper_id)
        if m:
            return (int(m.group(1)), -int(m.group(2)), paper_id)
    m_yr = re.search(r"_(\d{4})(?:_|$)", paper_id)
    yr = int(m_yr.group(1)) if m_yr else 0
    return (yr, 0, paper_id)


def get_domain_papers(domain: str = DEFAULT_DOMAIN) -> dict[str, list[dict]]:
    """Group all questions in a domain by original paper_id (matching qid and also_in), sorted by qnum."""
    index = load_index(domain)
    grouped: dict[str, dict[str, tuple[int, dict]]] = {}

    def _add(pid: str, qnum: int, q_obj: dict, part: str = "") -> None:
        bucket = grouped.setdefault(pid, {})
        qid = q_obj["id"]
        if qid not in bucket or (qnum, part) < (bucket[qid][0], bucket[qid][1]):
            bucket[qid] = (qnum, part, q_obj)

    for q in index.get("questions", []):
        candidates = [str(q.get("id") or "")] + [str(a) for a in (q.get("also_in") or []) if a]
        if domain == "physics_bowl":
            m_pb = re.match(r"^pb_(\d{4})_q(\d{1,2})$", str(q.get("id") or ""))
            if m_pb:
                yr, qnum = m_pb.group(1), int(m_pb.group(2))
                if 1 <= qnum <= 40:
                    _add(f"pb_{yr}_div1", qnum, q)
                if 11 <= qnum <= 50:
                    _add(f"pb_{yr}_div2", qnum, q)
            continue

        for cand in candidates:
            if domain.startswith("caie_"):
                m = re.match(r"^(\d{4}_[msw]\d{2}_qp_\d{2})_q(\d{1,2})(?:_([a-z]))?$", cand)
                if m:
                    _add(m.group(1), int(m.group(2)), q, m.group(3) or "")
            elif domain == "tmua":
                m = re.match(r"^(tmua_(?:\d{4}|specimen)_p[12])_q(\d{1,2})$", cand)
                if m:
                    _add(m.group(1), int(m.group(2)), q)
            elif domain == "bpho_mcq":
                m = re.match(r"^((?:ipc|spc|r0)_\d{4})_q(\d{1,2})$", cand)
                if m:
                    _add(m.group(1), int(m.group(2)), q)
            elif domain.startswith("esat_"):
                m = re.match(r"^((?:nsaa|engaa|bmat)_\d{4})_q(\d{1,2})$", cand)
                if m:
                    _add(m.group(1), int(m.group(2)), q)

    out: dict[str, list[dict]] = {}
    for pid, bucket in grouped.items():
        sorted_items = [q_obj for _, _, q_obj in sorted(bucket.values(), key=lambda t: (t[0], t[1], t[2]["id"]))]
        out[pid] = sorted_items
    return out


def list_domain_papers(domain: str = DEFAULT_DOMAIN) -> list[dict]:
    """Return newest-first metadata list of full papers in a domain."""
    papers_map = get_domain_papers(domain)
    ordered_pids = sorted(papers_map.keys(), key=lambda pid: _paper_sort_key(domain, pid), reverse=True)
    return [
        {
            "paper_id": pid,
            "label": pid,
            "count": len(papers_map[pid]),
            "qids": [q["id"] for q in papers_map[pid]],
        }
        for pid in ordered_pids
    ]


def _resolve_target_vec(target: str | dict, index: dict) -> tuple[dict, str | None]:
    if isinstance(target, dict):
        return target, None
    for q in index["questions"]:
        if q["id"] == target:
            if not q.get("vec"):
                raise ValueError(f"Question {target} has no vec tagged yet.")
            return q["vec"], target
    raise KeyError(f"Question ID not found in index: {target}")


def expand_depends_on(items: list[dict], index: dict) -> list[dict]:
    """Ensure any depends_on parent question is placed right before its child if missing."""
    by_id = {q["id"]: q for q in index.get("questions", [])}
    seen: set[str] = set()
    out: list[dict] = []
    for it in items:
        qid = it["id"]
        q_meta = by_id.get(qid, {})
        for dep_id in q_meta.get("depends_on") or []:
            if dep_id not in seen and dep_id in by_id:
                seen.add(dep_id)
                parent = dict(by_id[dep_id])
                parent["auto_dependency"] = True
                out.append(parent)
        if qid not in seen:
            seen.add(qid)
            out.append(it)
    return out


def _matches_series(q: dict, series: str | list[str] | tuple[str, ...] | set[str] | None) -> bool:
    """Return True if q matches any series in `series` directly or via deduplicated also_in."""
    if not series:
        return True
    if isinstance(series, str):
        tokens = [t.strip() for t in series.split(",") if t.strip()]
    else:
        tokens = [str(t).strip() for t in series if str(t).strip()]
    if not tokens:
        return True

    q_ser = str(q.get("series") or "")
    also_in = [str(a) for a in (q.get("also_in") or [])]

    for tok in tokens:
        if q_ser == tok or q_ser.startswith(tok + "_"):
            return True
        if tok in also_in:
            return True
        base = tok.split("_")[0]
        if base and any(aid.startswith(base + "_") for aid in also_in):
            return True
        if tok == "paper_1_core" and any(re.search(r"_qp_1[123]_q\d+$", aid) for aid in also_in):
            return True
        if tok == "paper_2_extended" and any(re.search(r"_qp_2[123]_q\d+$", aid) for aid in also_in):
            return True
    return False


def retrieve_mode1(
    target: str | dict,
    syllabus_prefix: str | None = None,
    *,
    primary_only: bool = False,
    step_up: bool = False,
    top_k: int = 5,
    exclude_ids: set[str] | None = None,
    allowed_ids: set[str] | None = None,
    series: str | None = None,
    domain: str = DEFAULT_DOMAIN,
) -> list[dict]:
    """Mode 1 (Topic Drilldown): filter by syllabus prefix, rank primary before secondary, then by 6D distance."""
    index = load_index(domain)
    schema = load_schema(domain)
    axes = list(schema["dimensions"].keys())
    alphas = {k: float(v.get("alpha", 1.0)) for k, v in schema["dimensions"].items()}
    target_vec, self_id = _resolve_target_vec(target, index)
    excluded = set(exclude_ids or set())
    if self_id:
        excluded.add(self_id)

    if syllabus_prefix is None and self_id:
        for q in index["questions"]:
            if q["id"] == self_id and q.get("syllabus"):
                syllabus_prefix = q["syllabus"][0]
                break

    candidates: list[tuple[int, float, dict]] = []
    for q in index["questions"]:
        if q["id"] in excluded or not q.get("vec"):
            continue
        if allowed_ids is not None and q["id"] not in allowed_ids:
            continue
        if not _matches_series(q, series):
            continue
        syl = q.get("syllabus") or []
        if not syl:
            continue
        if syllabus_prefix:
            match_idx = next(
                (i for i, code in enumerate(syl) if code == syllabus_prefix or code.startswith(syllabus_prefix + ".")),
                None,
            )
            if match_idx is None:
                continue
            if primary_only and match_idx != 0:
                continue
            tier = 0 if match_idx == 0 else 1
        else:
            tier = 0

        if step_up:
            if float(q["vec"].get("depth", 1.0)) < float(target_vec.get("depth", 1.0)):
                continue
            if float(q["vec"].get("trap", 1.0)) < float(target_vec.get("trap", 1.0)):
                continue

        dist = _vec_distance(target_vec, q["vec"], axes, alphas)
        candidates.append((tier, round(dist, 4), q))

    candidates.sort(key=lambda t: (t[0], t[1]))
    return [
        {
            "id": q["id"],
            "match_tier": "primary" if tier == 0 else "secondary",
            "distance": dist,
            "syllabus": q["syllabus"],
            "format": q["format"],
            "vec": q["vec"],
        }
        for tier, dist, q in candidates[:top_k]
    ]


def retrieve_mode2(
    target: str | dict,
    *,
    primitives_only: bool = False,
    top_k: int = 5,
    exclude_ids: set[str] | None = None,
    allowed_ids: set[str] | None = None,
    series: str | None = None,
    domain: str = DEFAULT_DOMAIN,
) -> list[dict]:
    """Mode 2 (Cross-Topic Cognitive Muscle): ignore syllabus, rank across whole bank by 6D or primitive distance."""
    index = load_index(domain)
    schema = load_schema(domain)
    all_axes = list(schema["dimensions"].keys())
    axes = [ax for ax in PRIMITIVE_AXES if ax in all_axes] if primitives_only else all_axes
    alphas = {k: float(v.get("alpha", 1.0)) for k, v in schema["dimensions"].items()}
    target_vec, self_id = _resolve_target_vec(target, index)
    excluded = set(exclude_ids or set())
    if self_id:
        excluded.add(self_id)

    candidates: list[tuple[float, dict]] = []
    for q in index["questions"]:
        if q["id"] in excluded or not q.get("vec"):
            continue
        if allowed_ids is not None and q["id"] not in allowed_ids:
            continue
        if not _matches_series(q, series):
            continue
        dist = _vec_distance(target_vec, q["vec"], axes, alphas)
        candidates.append((round(dist, 4), q))

    candidates.sort(key=lambda t: t[0])
    return [
        {
            "id": q["id"],
            "distance": dist,
            "syllabus": q["syllabus"],
            "format": q["format"],
            "vec": q["vec"],
        }
        for dist, q in candidates[:top_k]
    ]


def pain_field_auto_select(
    *,
    top_k: int = 10,
    cooldown_days: int = 7,
    allowed_ids: set[str] | None = None,
    series: str | None = None,
    domain: str = DEFAULT_DOMAIN,
) -> list[dict]:
    """Pull nearest neighbors around highest pain_weight questions, excluding recent cooldown questions."""
    index = load_index(domain)
    conn = init_user_state(domain)
    try:
        rows = conn.execute(
            "SELECT qid, pain_weight, last_date FROM question_state ORDER BY pain_weight DESC"
        ).fetchall()
    finally:
        conn.close()

    cutoff = (dt.date.today() - dt.timedelta(days=cooldown_days)).isoformat()
    cooldown_ids = {qid for qid, _p, ld in rows if ld and ld >= cutoff}
    pain_seeds = [(qid, p) for qid, p, _ld in rows if p > 0]

    selected: list[dict] = []
    seen = set(cooldown_ids)
    for seed_id, pain in pain_seeds:
        if len(selected) >= top_k:
            break
        try:
            nbs = retrieve_mode2(
                seed_id, top_k=3, exclude_ids=seen, allowed_ids=allowed_ids, series=series, domain=domain
            )
        except (KeyError, ValueError):
            continue
        for nb in nbs:
            if nb["id"] not in seen:
                seen.add(nb["id"])
                nb["seed_qid"] = seed_id
                nb["seed_pain"] = pain
                selected.append(nb)
                if len(selected) >= top_k:
                    break
    return selected


# === Screenshot Locator ===

_LOCATE_STOPWORDS = frozenset({
    "which", "statement", "following", "diagram", "shows", "correct", "value",
    "graph", "table", "figure", "shown", "answer", "question", "what", "the",
    "and", "for", "with", "that", "from", "are", "into", "when", "not", "one",
    "two", "three", "four", "only", "most", "best", "row", "each", "both",
})

_DHASH_CACHE: dict[str, list[tuple[str, str, int]]] = {}


def _get_rapidocr():
    global _ocr_engine
    if _ocr_engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _ocr_engine = RapidOCR()
    return _ocr_engine


def _get_dhash_cache(domain: str) -> list[tuple[str, str, int]]:
    if domain not in _DHASH_CACHE:
        paths = get_domain_paths(domain)
        if not paths["locate_db"].is_file():
            rebuild_index(domain)
        conn = sqlite3.connect(paths["locate_db"])
        try:
            rows = conn.execute("SELECT qid, img_name, dhash FROM image_hashes").fetchall()
        finally:
            conn.close()
        _DHASH_CACHE[domain] = [(qid, img_name, int(dh, 16)) for qid, img_name, dh in rows if dh]
    return _DHASH_CACHE[domain]


def _char_4grams(text: str) -> set[str]:
    s = re.sub(r"[^a-z0-9]", "", text.lower())
    if len(s) < 4:
        return {s} if s else set()
    return {s[i : i + 4] for i in range(len(s) - 3)}


def _dice_4gram(g1: set[str], g2: set[str]) -> float:
    if not g1 or not g2:
        return 0.0
    return (2.0 * len(g1 & g2)) / (len(g1) + len(g2))


def locate_from_image(
    image_path: Path | str,
    *,
    domain: str = DEFAULT_DOMAIN,
    domains: list[str] | None = None,
    top_k: int = 5,
) -> dict:
    """Two-stage local screenshot locator: RapidOCR + FTS5 recall -> BM25 + 4-gram Dice + trimmed dHash rerank."""
    import time

    t0 = time.perf_counter()
    img_path = Path(image_path)
    if not img_path.is_file():
        raise FileNotFoundError(f"Image not found: {img_path}")

    target_domains = domains if domains else [domain]

    ocr = _get_rapidocr()
    with Image.open(img_path) as im:
        im_rgb = im.convert("RGB")
        w, h = im_rgb.size
        if max(w, h) > 1280:
            scale = 1280.0 / max(w, h)
            im_rgb = im_rgb.resize(
                (max(1, round(w * scale)), max(1, round(h * scale))),
                Image.Resampling.LANCZOS,
            )
        import numpy as np
        result, _ = ocr(np.asarray(im_rgb))
    raw_text = " ".join(item[1] for item in (result or []) if len(item) >= 2)

    all_tokens = re.findall(r"[a-z0-9]{3,}", raw_text.lower())
    clean_tokens = [t for t in all_tokens if t not in _LOCATE_STOPWORDS]
    distinct_tokens = sorted(dict.fromkeys(clean_tokens), key=len, reverse=True)[:18]
    q_4grams = _char_4grams(" ".join(clean_tokens) if clean_tokens else raw_text)
    q_hash_int = int(compute_dhash(img_path, trim_white=True), 16)

    candidates: list[dict] = []
    for dom in target_domains:
        paths = get_domain_paths(dom)
        if not paths["locate_db"].is_file():
            rebuild_index(dom)

        dhash_rows = _get_dhash_cache(dom)
        best_dhash: dict[str, int] = {}
        for qid, _, h_int in dhash_rows:
            dist = (q_hash_int ^ h_int).bit_count()
            if qid not in best_dhash or dist < best_dhash[qid]:
                best_dhash[qid] = dist

        fts_hits: dict[str, tuple[float, str]] = {}
        conn = sqlite3.connect(paths["locate_db"])
        try:
            if distinct_tokens:
                fts_query = " OR ".join(f'"{t}"' for t in distinct_tokens)
                rows = conn.execute(
                    "SELECT id, bm25(questions_fts), body FROM questions_fts "
                    "WHERE questions_fts MATCH ? ORDER BY bm25(questions_fts) LIMIT 40",
                    (fts_query,),
                ).fetchall()
                for qid, rank, body in rows:
                    fts_hits[qid] = (-float(rank), str(body or ""))

            if len(fts_hits) < 5 and best_dhash:
                top_vis = sorted(best_dhash.items(), key=lambda kv: kv[1])[:15]
                missing_ids = [qid for qid, _ in top_vis if qid not in fts_hits]
                if missing_ids:
                    placeholders = ",".join("?" for _ in missing_ids)
                    b_rows = conn.execute(
                        f"SELECT id, body FROM questions_fts WHERE id IN ({placeholders})",
                        missing_ids,
                    ).fetchall()
                    for qid, body in b_rows:
                        fts_hits[qid] = (0.0, str(body or ""))
        finally:
            conn.close()

        for qid, (bm25_pos, body) in fts_hits.items():
            candidates.append(
                {
                    "id": qid,
                    "domain": dom,
                    "bm25_raw": bm25_pos,
                    "body": body,
                    "hamming": best_dhash.get(qid, 32),
                }
            )

    max_bm25 = max((c["bm25_raw"] for c in candidates), default=1.0) or 1.0
    has_ocr = len(clean_tokens) >= 4
    scored: list[dict] = []
    for c in candidates:
        bm25_norm = c["bm25_raw"] / max_bm25 if max_bm25 > 0 else 0.0
        dice = _dice_4gram(q_4grams, _char_4grams(c["body"]))
        dhash_sim = max(0.0, 1.0 - (c["hamming"] / 64.0))
        if has_ocr:
            final_score = 0.35 * bm25_norm + 0.45 * dice + 0.20 * dhash_sim
            m_type = "hybrid_ocr"
        else:
            final_score = 0.30 * dice + 0.70 * dhash_sim
            m_type = "dhash"
        scored.append(
            {
                "id": c["id"],
                "domain": c["domain"],
                "score": round(final_score, 4),
                "match_type": m_type,
                "bm25_score": round(c["bm25_raw"], 3),
                "dice_4gram": round(dice, 3),
                "hamming_distance": c["hamming"],
            }
        )

    scored.sort(key=lambda x: x["score"], reverse=True)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    return {
        "method": "hybrid_ocr" if has_ocr else "dhash",
        "elapsed_ms": elapsed_ms,
        "ocr_tokens": len(clean_tokens),
        "sample_text": raw_text[:160],
        "matches": scored[:top_k],
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="PaperReckoner local retrieval & locator engine.")
    parser.add_argument("--domain", default=DEFAULT_DOMAIN)
    parser.add_argument("--rebuild-index", action="store_true")
    parser.add_argument("--mode1", metavar="QID", help="Mode 1 Topic Drilldown around QID")
    parser.add_argument("--syllabus", help="Optional syllabus prefix for --mode1")
    parser.add_argument("--primary-only", action="store_true")
    parser.add_argument("--mode2", metavar="QID", help="Mode 2 Cross-Topic Cognitive Muscle around QID")
    parser.add_argument("--primitives-only", action="store_true")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--locate", metavar="IMAGE_PATH", help="Locate question from screenshot")
    parser.add_argument("--pain-select", action="store_true", help="Run pain-field auto-select")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.rebuild_index:
        summary = rebuild_index(args.domain)
        print(
            f"[INDEX] domain={summary['domain']} | total={summary['total_questions']} | "
            f"tagged={summary['tagged_questions']} | hashed_pngs={summary['total_images_hashed']}"
        )
    if args.mode1:
        res = retrieve_mode1(
            args.mode1,
            args.syllabus,
            primary_only=args.primary_only,
            top_k=args.top_k,
            domain=args.domain,
        )
        print(f"\n[MODE 1] anchor={args.mode1} syllabus={args.syllabus}")
        print(json.dumps(res, indent=2))
    if args.mode2:
        res = retrieve_mode2(
            args.mode2,
            primitives_only=args.primitives_only,
            top_k=args.top_k,
            domain=args.domain,
        )
        print(f"\n[MODE 2] anchor={args.mode2} primitives_only={args.primitives_only}")
        print(json.dumps(res, indent=2))
    if args.locate:
        res = locate_from_image(args.locate, domain=args.domain)
        print(f"\n[LOCATE] image={args.locate}")
        print(json.dumps(res, indent=2))
    if args.pain_select:
        res = pain_field_auto_select(top_k=args.top_k, domain=args.domain)
        print(f"\n[PAIN SELECT]")
        print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
