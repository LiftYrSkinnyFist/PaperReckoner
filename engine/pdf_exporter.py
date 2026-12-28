"""Pure PyMuPDF native vector A4 PDF exporter for PaperReckoner."""
from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import re
import tempfile

import pymupdf as fitz  # PyMuPDF
import yaml

ROOT = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT / "domains"

A4_W = 595.28
A4_H = 841.89
MARGIN_L = 36.0
MARGIN_R = 36.0
MARGIN_T = 36.0
MARGIN_B = 42.0
GUTTER_X = 36.0
Q_X0 = 60.0
Q_X1 = A4_W - MARGIN_R  # 559.28
Q_W = Q_X1 - Q_X0       # 499.28

ARIAL_REG = Path("C:/Windows/Fonts/arial.ttf")
ARIAL_BOLD = Path("C:/Windows/Fonts/arialbd.ttf")


def _get_fonts() -> tuple[str, str, str | None, str | None]:
    if ARIAL_REG.is_file() and ARIAL_BOLD.is_file():
        return "arial", "arialbd", str(ARIAL_REG), str(ARIAL_BOLD)
    return "helv", "hebo", None, None


def _sanitize_unicode(txt: str) -> str:
    return (
        txt.replace("\u00a0", " ")
        .replace("\u2009", " ")
        .replace("\u202f", " ")
        .replace("\u200b", "")
    )


def _wrap_text(text: str, font_obj: fitz.Font, fontsize: float, max_w: float) -> list[str]:
    lines: list[str] = []
    for para in text.splitlines():
        para = para.strip()
        if not para:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        words = para.split()
        cur = ""
        for w in words:
            cand = f"{cur} {w}".strip() if cur else w
            if font_obj.text_length(cand, fontsize=fontsize) <= max_w:
                cur = cand
            else:
                if cur:
                    lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
    return lines


_MATH_FONT_SUBSTRS = ("cambria", "cmsy", "cmmi", "mtex", "equation")


def _clip_has_math_font(src_page: fitz.Page, clip_rect: fitz.Rect) -> bool:
    d = src_page.get_text("dict", clip=clip_rect)
    for block in d.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                if not span.get("text", "").strip():
                    continue
                fname = (span.get("font") or "").lower()
                if any(sub in fname for sub in _MATH_FONT_SUBSTRS):
                    return True
    return False


def _draw_hide_rect(dest_page: fitz.Page, target_rect: fitz.Rect, clip_rect: fitz.Rect, hide_rect: list[float]) -> None:
    hr = fitz.Rect(hide_rect)
    sx = target_rect.width / max(1.0, clip_rect.width)
    sy = target_rect.height / max(1.0, clip_rect.height)
    mapped = fitz.Rect(
        target_rect.x0 + (hr.x0 - clip_rect.x0) * sx,
        target_rect.y0 + (hr.y0 - clip_rect.y0) * sy,
        target_rect.x0 + (hr.x1 - clip_rect.x0) * sx,
        target_rect.y0 + (hr.y1 - clip_rect.y0) * sy,
    )
    dest_page.draw_rect(mapped, color=None, fill=(1, 1, 1), width=0)


def _normalize_hide_rects(seg: dict) -> list[list[float]]:
    """Normalize singular hide_rect and plural hide_rects into a list of [x0, y0, x1, y1]."""
    out: list[list[float]] = []
    single = seg.get("hide_rect")
    if isinstance(single, (list, tuple)) and len(single) == 4:
        out.append([float(x) for x in single])
    plural = seg.get("hide_rects")
    if isinstance(plural, list):
        for r in plural:
            if isinstance(r, (list, tuple)) and len(r) == 4:
                out.append([float(x) for x in r])
    return out


def _show_clean_clip(
    dest_page: fitz.Page,
    target_rect: fitz.Rect,
    src_doc: fitz.Document,
    p_idx: int,
    clip_rect: fitz.Rect,
    hide_rect: list[float] | list[list[float]] | None = None,
) -> None:
    """Copy a single page, normalize rotation, redact all exterior text outside clip_rect (and hide_rect(s)), and place vector clip."""
    rects_to_hide: list[list[float]] = []
    if hide_rect:
        if isinstance(hide_rect[0], (list, tuple)):
            rects_to_hide = [[float(x) for x in r] for r in hide_rect if isinstance(r, (list, tuple)) and len(r) == 4]
        elif len(hide_rect) == 4:
            rects_to_hide = [[float(x) for x in hide_rect]]

    src_page = src_doc[p_idx]
    has_rot = int(src_page.rotation or 0) != 0

    tmp_doc = fitz.open()
    try:
        tmp_doc.insert_pdf(src_doc, from_page=p_idx, to_page=p_idx)
        tmp_page = tmp_doc[0]
        if has_rot:
            tmp_page.remove_rotation()

        before_txt = tmp_page.get_text("text", clip=clip_rect) or ""
        before_ufffd = before_txt.count("\ufffd")
        before_norm = re.sub(r"\s+", "", before_txt)

        # Keep an un-redacted normalized copy only if rotation was baked and redaction fallback triggers
        unredacted_doc = None
        if has_rot:
            unredacted_doc = fitz.open()
            unredacted_doc.insert_pdf(tmp_doc, from_page=0, to_page=0)
        try:
            pw, ph = float(tmp_page.rect.width), float(tmp_page.rect.height)
            pad = 0.8
            x0 = max(0.0, float(clip_rect.x0) - pad)
            y0 = max(0.0, float(clip_rect.y0) - pad)
            x1 = min(pw, float(clip_rect.x1) + pad)
            y1 = min(ph, float(clip_rect.y1) + pad)
            strips = [
                fitz.Rect(0, 0, pw, y0),
                fitz.Rect(0, y1, pw, ph),
                fitz.Rect(0, y0, x0, y1),
                fitz.Rect(x1, y0, pw, y1),
            ]
            for sr in strips:
                if sr.width > 0.5 and sr.height > 0.5:
                    tmp_page.add_redact_annot(sr, fill=False)
            for hr in rects_to_hide:
                tmp_page.add_redact_annot(fitz.Rect(hr), fill=(1, 1, 1))
            tmp_page.apply_redactions(
                images=fitz.PDF_REDACT_IMAGE_NONE,
                graphics=fitz.PDF_REDACT_LINE_ART_NONE,
            )
            after_txt = tmp_page.get_text("text", clip=clip_rect) or ""
            after_ufffd = after_txt.count("\ufffd")
            after_norm = re.sub(r"\s+", "", after_txt)
            lost_too_much = len(before_norm) > 10 and (len(after_norm) < 0.70 * len(before_norm))
            if after_ufffd > before_ufffd or lost_too_much:
                if unredacted_doc is not None:
                    dest_page.show_pdf_page(target_rect, unredacted_doc, 0, clip=clip_rect)
                else:
                    dest_page.show_pdf_page(target_rect, src_doc, p_idx, clip=clip_rect)
            else:
                dest_page.show_pdf_page(target_rect, tmp_doc, 0, clip=clip_rect)
            for hr in rects_to_hide:
                _draw_hide_rect(dest_page, target_rect, clip_rect, hr)
        finally:
            if unredacted_doc is not None:
                unredacted_doc.close()
    finally:
        tmp_doc.close()


def _load_q_meta_and_er(md_path: Path) -> tuple[dict, str]:
    txt = md_path.read_text(encoding="utf-8")
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n(.*)$", txt, flags=re.DOTALL)
    if not m:
        return {}, ""
    meta = yaml.safe_load(m.group(1)) or {}
    body = m.group(2)
    er_m = re.search(r"^## Examiner's Report\s*\r?\n+(.*)$", body, flags=re.MULTILINE | re.DOTALL)
    er_txt = _sanitize_unicode(er_m.group(1).strip()) if er_m else ""
    return meta, er_txt


def _file_to_data_uri(target: Path) -> str | None:
    """Read a validated local image file and return an inline base64 data URI."""
    import base64
    import mimetypes

    try:
        mime, _ = mimetypes.guess_type(target.name)
        if not mime or not mime.startswith("image/"):
            ext = target.suffix.lower().lstrip(".")
            mime = {
                "png": "image/png",
                "jpg": "image/jpeg",
                "jpeg": "image/jpeg",
                "webp": "image/webp",
                "gif": "image/gif",
                "svg": "image/svg+xml",
            }.get(ext, "image/png")
        b64 = base64.b64encode(target.read_bytes()).decode("ascii")
        return f"data:{mime};base64,{b64}"
    except Exception:
        return None


def _rewrite_note_images_for_pdf(note_text: str, domain: str) -> str:
    """Rewrite /api/notes/assets/<dom>/<file> and ![[file|width]] to jailed inline base64 data URIs for offline PDF export."""
    note_assets_root = ROOT / "user_data" / "note_assets"

    def _resolve_local_uri(dom: str, fname: str) -> str | None:
        if not re.match(r"^[a-z0-9][a-z0-9_-]{1,63}$", dom or ""):
            return None
        if not fname or "/" in fname or "\\" in fname or ".." in fname:
            return None
        base = (note_assets_root / dom).resolve()
        cand = (base / fname).resolve()
        if not cand.is_relative_to(base) or not cand.is_file():
            return None
        return _file_to_data_uri(cand)

    # 1. Obsidian wiki-embed: ![[filename.ext]] or ![[filename.ext|360]]
    def _repl_wiki(m: re.Match) -> str:
        fname = m.group(1).strip()
        width_s = (m.group(2) or "").strip()
        uri = _resolve_local_uri(domain, fname)
        if not uri:
            return f"*[Missing image: {fname}]*"
        if width_s and width_s.isdigit():
            return f'<img src="{uri}" alt="{fname}" style="width:{width_s}px;max-width:100%;height:auto;">'
        return f"![{fname}]({uri})"

    out = re.sub(r"!\[\[([^\]|]+?)(?:\|(\d+))?\]\]", _repl_wiki, note_text)

    # 2. Standard Markdown: ![alt](/api/notes/assets/<dom>/<file>)
    def _repl_md(m: re.Match) -> str:
        alt = m.group(1)
        dom = m.group(2)
        fname = m.group(3)
        uri = _resolve_local_uri(dom, fname)
        if not uri:
            return f"*[Missing image: {fname}]*"
        return f"![{alt}]({uri})"

    out = re.sub(r"!\[([^\]]*)\]\(/api/notes/assets/([^/\s)]+)/([^/\s)]+)\)", _repl_md, out)
    return out


def _build_notes_appendix_html(note_entries: list[dict]) -> str:
    """Build 100% offline self-contained HTML for Personal Notes appendix."""
    static_dir = ROOT / "engine" / "static"
    katex_css = (static_dir / "katex" / "katex.min.css").resolve().as_uri()
    katex_js = (static_dir / "katex" / "katex.min.js").resolve().as_uri()
    auto_render_js = (static_dir / "katex" / "auto-render.min.js").resolve().as_uri()
    marked_js = (static_dir / "vendor" / "marked.min.js").resolve().as_uri()
    purify_js = (static_dir / "vendor" / "purify.min.js").resolve().as_uri()

    prepared_entries = [
        {
            **it,
            "note": _rewrite_note_images_for_pdf(str(it.get("note") or ""), str(it.get("domain") or "")),
        }
        for it in note_entries
    ]

    data_json = (
        json.dumps(prepared_entries, ensure_ascii=False)
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Personal Notes</title>
  <link rel="stylesheet" href="{katex_css}">
  <style>
    @page {{
      size: A4;
      margin: 13mm 12.7mm 15mm 12.7mm;
    }}
    * {{
      box-sizing: border-box;
    }}
    html, body {{
      margin: 0;
      padding: 0;
      background: #fff;
      color: #141414;
      font-family: Arial, "Microsoft YaHei", "Noto Sans SC", "PingFang SC", "SimHei", sans-serif;
      font-size: 9.5pt;
      line-height: 1.5;
      -webkit-print-color-adjust: exact;
      print-color-adjust: exact;
    }}
    .notes-header {{
      border-bottom: 1.2pt solid #141414;
      padding-bottom: 6pt;
      margin-bottom: 12pt;
    }}
    .notes-header h1 {{
      margin: 0;
      font-size: 13.5pt;
      font-weight: 700;
      letter-spacing: 0.01em;
      color: #141414;
    }}
    .notes-header .notes-sub {{
      margin-top: 2pt;
      font-size: 8.2pt;
      color: #555;
    }}
    .note-card {{
      break-inside: avoid;
      page-break-inside: avoid;
      border-left: 1.8pt solid #b8b8b8;
      padding: 2pt 0 3pt 10pt;
      margin: 0 0 11pt 0;
    }}
    .note-card-head {{
      font-size: 9.2pt;
      font-weight: 700;
      color: #141414;
      margin: 0 0 3.5pt 0;
    }}
    .note-card-meta {{
      font-weight: 400;
      color: #555;
    }}
    .md-note {{
      color: #222;
      font-size: 9.1pt;
      line-height: 1.5;
      word-break: break-word;
      overflow-wrap: anywhere;
    }}
    .md-note > *:first-child {{
      margin-top: 0;
    }}
    .md-note > *:last-child {{
      margin-bottom: 0;
    }}
    .md-note p {{
      margin: 0 0 4pt 0;
    }}
    .md-note ul, .md-note ol {{
      margin: 2pt 0 4.5pt 0;
      padding-left: 17pt;
    }}
    .md-note li {{
      margin: 1.2pt 0;
    }}
    .md-note h1, .md-note h2, .md-note h3, .md-note h4 {{
      margin: 5pt 0 2.5pt 0;
      font-size: 9.5pt;
      font-weight: 700;
      color: #141414;
    }}
    .md-note blockquote {{
      margin: 3pt 0 4.5pt 0;
      padding: 2pt 8pt;
      border-left: 2pt solid #d0d0d0;
      color: #444;
      background: #fafafa;
    }}
    .md-note code {{
      font-family: Consolas, "Courier New", monospace;
      font-size: 8.3pt;
      background: #f3f3f3;
      padding: 0.5pt 2.5pt;
      border-radius: 2pt;
    }}
    .md-note mark {{
      background: rgba(250, 204, 21, 0.35);
      color: inherit;
      padding: 0 1.5pt;
      border-radius: 1.5pt;
    }}
    .md-note pre {{
      margin: 3pt 0 4.5pt 0;
      padding: 5pt 7pt;
      background: #f6f6f6;
      border: 0.6pt solid #ddd;
      overflow-x: auto;
      white-space: pre-wrap;
    }}
    .md-note pre code {{
      background: transparent;
      padding: 0;
    }}
    .md-note table {{
      border-collapse: collapse;
      margin: 4pt 0;
      font-size: 8.6pt;
    }}
    .md-note th, .md-note td {{
      border: 0.6pt solid #ccc;
      padding: 2.5pt 6pt;
      text-align: left;
    }}
    .md-note th {{
      background: #f4f4f4;
      font-weight: 700;
    }}
    .q-body img {{
      display: block;
      max-width: 100%;
      height: auto;
      margin: 6pt 0;
    }}
    .er-section {{ break-before: page; page-break-before: always; }}
    .er-section h2 {{ margin: 0 0 10pt 0; font-size: 12.5pt; border-bottom: 1pt solid #222; padding-bottom: 4pt; }}
    .er-item {{ margin: 0 0 14pt 0; }}
    .er-item + .er-item {{ break-before: page; page-break-before: always; }}
    .er-item-hdr {{ font-size: 9pt; font-weight: 700; color: #222; margin: 0 0 4pt 0; }}
    .er-img {{ display: block; max-width: 100%; max-height: 220mm; width: auto; height: auto; margin: 10px auto; border: 0.5pt solid #e5e7eb; }}
    .er-text {{ font-size: 9.4pt; line-height: 1.55; color: #111111; width: 100%; box-sizing: border-box; }}
    .md-er {{ width: 100%; max-width: none; box-sizing: border-box; }}
    .md-er h3, .md-er h4 {{
      font-size: 10.4pt; font-weight: 700; color: #111111;
      margin: 12pt 0 6pt 0; line-height: 1.35;
    }}
    .md-er > h3:first-child, .md-er > h4:first-child, .md-er > *:first-child {{
      margin-top: 0;
    }}
    .er-band-badge {{
      display: inline-block;
      border: 1px solid #111111;
      background: transparent;
      color: #111111;
      padding: 1px 7px;
      font-size: 11px;
      font-weight: 700;
      margin-left: 8px;
      vertical-align: middle;
      border-radius: 0;
    }}
    .md-er blockquote {{
      border: 1px solid #111111;
      background: transparent;
      color: #111111;
      padding: 12px 16px;
      margin: 8px 0 16px 0;
      width: 100%;
      box-sizing: border-box;
      border-radius: 0;
      font-style: normal;
      font-weight: 400;
      line-height: 1.55;
      break-inside: auto;
      page-break-inside: auto;
    }}
    .md-er blockquote p {{ margin: 0 0 7pt 0; }}
    .md-er blockquote p:last-child {{ margin-bottom: 0; }}
    .md-er p {{ margin: 0 0 7pt 0; line-height: 1.55; }}
    .md-note img {{
      display: block;
      max-width: 100%;
      max-height: 220mm;
      width: auto;
      height: auto;
      margin: 10px auto;
      border: 0.6pt solid #ddd;
      background: #fff;
    }}
    .katex-display {{
      margin: 4pt 0 !important;
      overflow-x: visible;
    }}
    .katex {{
      font-size: 1.02em;
    }}
  </style>
  <script src="{katex_js}"></script>
  <script src="{auto_render_js}"></script>
  <script src="{marked_js}"></script>
  <script src="{purify_js}"></script>
</head>
<body>
  <div class="notes-header">
    <h1>Personal Notes</h1>
    <div class="notes-sub" id="notes-sub"></div>
  </div>
  <div id="notes-root"></div>
  <script>
    (function () {{
      const entries = {data_json};
      const sub = document.getElementById("notes-sub");
      sub.textContent = entries.length + (entries.length === 1 ? " annotated question" : " annotated questions");

      function escapeHtml(str) {{
        return String(str)
          .replace(/&/g, "&amp;")
          .replace(/</g, "&lt;")
          .replace(/>/g, "&gt;")
          .replace(/"/g, "&quot;")
          .replace(/'/g, "&#39;");
      }}

      function renderMarkdown(rawText) {{
        const raw = rawText == null ? "" : String(rawText);
        if (!raw.trim()) return "";
        if (typeof marked === "undefined" || typeof DOMPurify === "undefined") {{
          return "<span>" + escapeHtml(raw).replace(/\\n/g, "<br>") + "</span>";
        }}
        const mathStore = [];
        const saveMath = (expr) => {{
          const idx = mathStore.length;
          mathStore.push(expr);
          return "@@PR_MATH_" + idx + "@@";
        }};
        let protectedText = raw.replace(/\\$\\$([\\s\\S]+?)\\$\\$/g, (m) => saveMath(m));
        protectedText = protectedText.replace(/\\\\\\[([\\s\\S]+?)\\\\\\]/g, (m) => saveMath(m));
        protectedText = protectedText.replace(/\\\\\\(([\\s\\S]+?)\\\\\\)/g, (m) => saveMath(m));
        protectedText = protectedText.replace(
          /(^|[^\\\\])\\$(?!\\s)([^\\n$]+?)(?<!\\s)\\$/g,
          (m, pre, body) => pre + saveMath("$" + body + "$")
        );
        const codeStore = [];
        const saveCode = (seg) => {{
          const idx = codeStore.length;
          codeStore.push(seg);
          return "@@PR_CODE_" + idx + "@@";
        }};
        protectedText = protectedText.replace(/```[\\s\\S]*?```|~~~[\\s\\S]*?~~~/g, saveCode);
        protectedText = protectedText.replace(/`[^`\\n]+`/g, saveCode);
        protectedText = protectedText.replace(
          /(^|[^\\w=\\\\])==([^\\s=](?:[^\\n]*?[^\\s=])?)==(?![=])/g,
          "$1<mark>$2</mark>"
        );
        protectedText = protectedText.replace(/@@PR_CODE_(\\d+)@@/g, (_, idxStr) => codeStore[Number(idxStr)] || "");
        let parsed = marked.parse(protectedText, {{ gfm: true, breaks: true }});
        parsed = parsed.replace(/@@PR_MATH_(\\d+)@@/g, (_, idxStr) => {{
          const orig = mathStore[Number(idxStr)] || "";
          return orig.replace(/</g, "&lt;").replace(/>/g, "&gt;");
        }});
        const cleanHtml = DOMPurify.sanitize(parsed, {{
          USE_PROFILES: {{ html: true }},
          ALLOWED_URI_REGEXP: /^(?:file:\\/\\/\\/|data:image\\/)/i,
        }});
        const tmp = document.createElement("div");
        tmp.innerHTML = cleanHtml;
        tmp.querySelectorAll("img").forEach((img) => {{
          const s = (img.getAttribute("src") || "").trim();
          if (!/^(?:data:image\\/|https?:|file:)/i.test(s)) img.remove();
        }});
        if (typeof renderMathInElement === "function") {{
          renderMathInElement(tmp, {{
            delimiters: [
              {{ left: "$$", right: "$$", display: true }},
              {{ left: "$", right: "$", display: false }},
            ],
            throwOnError: false,
          }});
        }}
        return tmp.innerHTML;
      }}

      const root = document.getElementById("notes-root");
      entries.forEach((it) => {{
        const card = document.createElement("section");
        card.className = "note-card";
        const head = document.createElement("div");
        head.className = "note-card-head";
        head.innerHTML =
          "Q" + escapeHtml(it.seq) +
          '  <span class="note-card-meta">(' +
          escapeHtml(it.qid) + " · " + escapeHtml(it.domain) +
          ")</span>";
        const body = document.createElement("div");
        body.className = "md-note";
        body.innerHTML = renderMarkdown(it.note);
        card.appendChild(head);
        card.appendChild(body);
        root.appendChild(card);
      }});
      window.__PR_NOTES_DONE = true;
    }})();
  </script>
</body>
</html>
"""


def _render_notes_appendix_fallback_pymupdf(note_entries: list[dict]) -> bytes:
    """Fallback A4 PyMuPDF renderer if Playwright is unavailable at runtime."""
    doc = fitz.Document()
    f_reg, f_bold, f_reg_path, f_bold_path = _get_fonts()
    cjk_font = Path("C:/Windows/Fonts/msyh.ttc")
    has_cjk = cjk_font.is_file()

    def _reg_fonts(pg: fitz.Page) -> tuple[str, str]:
        if has_cjk:
            pg.insert_font(fontname="msyh", fontfile=str(cjk_font))
            if f_bold_path:
                pg.insert_font(fontname=f_bold, fontfile=f_bold_path)
            return "msyh", f_bold
        if f_reg_path and f_bold_path:
            pg.insert_font(fontname=f_reg, fontfile=f_reg_path)
            pg.insert_font(fontname=f_bold, fontfile=f_bold_path)
        return f_reg, f_bold

    measure_font = fitz.Font(fontfile=str(cjk_font)) if has_cjk else fitz.Font(fontname=f_reg)
    page = doc.new_page(width=A4_W, height=A4_H)
    use_reg, use_bold = _reg_fonts(page)
    y = MARGIN_T
    page.insert_text(fitz.Point(MARGIN_L, y + 12.0), "Personal Notes", fontsize=13.5, fontname=use_bold, color=(0.08, 0.08, 0.08))
    y += 18.0
    page.draw_line(fitz.Point(MARGIN_L, y), fitz.Point(Q_X1, y), color=(0.15, 0.15, 0.15), width=1.0)
    y += 14.0

    text_x = MARGIN_L + 10.0
    max_w = Q_X1 - text_x
    fontsize = 9.0
    line_h = 12.5

    for it in note_entries:
        wrapped = _wrap_text(str(it["note"]), measure_font, fontsize, max_w)
        block_h = 15.0 + max(1, len(wrapped)) * line_h + 6.0
        if y + block_h > A4_H - MARGIN_B and y > MARGIN_T + 32.0:
            page = doc.new_page(width=A4_W, height=A4_H)
            use_reg, use_bold = _reg_fonts(page)
            y = MARGIN_T
        top_y = y
        header = f"Q{it['seq']}  ({it['qid']} · {it['domain']})"
        page.insert_text(fitz.Point(text_x, y + 10.0), header, fontsize=9.2, fontname=use_bold, color=(0.08, 0.08, 0.08))
        y += 15.0
        for ln in wrapped:
            if ln:
                page.insert_text(fitz.Point(text_x, y + 9.0), ln, fontsize=fontsize, fontname=use_reg, color=(0.18, 0.18, 0.18))
            y += line_h
        page.draw_line(fitz.Point(MARGIN_L + 2.0, top_y + 1.0), fitz.Point(MARGIN_L + 2.0, y - 2.0), color=(0.72, 0.72, 0.72), width=1.5)
        y += 10.0

    try:
        return doc.tobytes(deflate=True, garbage=3)
    finally:
        doc.close()


def _render_notes_appendix_pdf(note_entries: list[dict]) -> tuple[bytes | None, str]:
    """Render standalone Personal Notes A4 vector PDF bytes; returns (bytes, renderer_name)."""
    if not note_entries:
        return None, "skipped"

    html_content = _build_notes_appendix_html(note_entries)
    try:
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory(prefix="pr_notes_") as tmp_dir:
            html_path = Path(tmp_dir) / "personal_notes.html"
            html_path.write_text(html_content, encoding="utf-8")
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    page = browser.new_page()
                    page.goto(html_path.resolve().as_uri(), wait_until="load")
                    page.wait_for_function("window.__PR_NOTES_DONE === true", timeout=15000)
                    page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")
                    pdf_bytes = page.pdf(
                        format="A4",
                        print_background=True,
                        prefer_css_page_size=True,
                    )
                    return pdf_bytes, "playwright"
                finally:
                    browser.close()
    except Exception:
        return _render_notes_appendix_fallback_pymupdf(note_entries), "pymupdf_fallback"


def _rewrite_domain_md_images(md_text: str, dom_dir: Path) -> str:
    """Rewrite relative ../assets/..., assets/..., /assets/<dom>/..., and /api/notes/assets/<dom>/... links to jailed inline base64 data URIs."""
    root = dom_dir.resolve()
    repo_root = root.parent.parent if root.parent.name == "domains" else None

    def _repl(match: re.Match[str]) -> str:
        alt = match.group(1)
        ref = match.group(2).strip()
        if ref.startswith(("http://", "https://", "data:", "file://")):
            return match.group(0)
        try:
            if ref.startswith("/assets/"):
                parts = ref.split("/", 3)
                if len(parts) == 4 and repo_root is not None:
                    dom_part = parts[2]
                    rel_part = parts[3].lstrip("/")
                    dom_target = (repo_root / "domains" / dom_part).resolve()
                    target = (dom_target / "assets" / rel_part).resolve()
                    if target.is_relative_to(dom_target) and target.is_file():
                        data_uri = _file_to_data_uri(target)
                        if data_uri:
                            return f"![{alt}]({data_uri})"
                return match.group(0)
            if ref.startswith("/api/notes/assets/"):
                parts = ref.split("/", 5)
                if len(parts) == 6 and repo_root is not None:
                    dom_part = parts[4]
                    fname = parts[5].split("?", 1)[0]
                    note_root = (repo_root / "user_data" / "note_assets" / dom_part).resolve()
                    target = (note_root / fname).resolve()
                    if target.is_relative_to(note_root) and target.is_file():
                        data_uri = _file_to_data_uri(target)
                        if data_uri:
                            return f"![{alt}]({data_uri})"
                return match.group(0)
            rel = ref[3:] if ref.startswith("../assets/") else ref
            if not rel.startswith("assets/"):
                return match.group(0)
            target = (root / rel).resolve()
            if not target.is_relative_to(root) or not target.is_file():
                return match.group(0)
            data_uri = _file_to_data_uri(target)
            return f"![{alt}]({data_uri})" if data_uri else match.group(0)
        except Exception:
            return match.group(0)

    return re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", _repl, md_text or "")


def _resolve_markdown_er_uris(dom_dir: Path, qid: str, meta: dict) -> list[str]:
    """Return jailed base64 data URIs for ER images declared in er_crops/er_crop or fallback assets/er_crops/<qid>.png."""
    root = dom_dir.resolve()
    candidates: list[str] = []
    if isinstance(meta.get("er_crops"), list):
        for seg in meta["er_crops"]:
            if isinstance(seg, str) and seg.strip():
                candidates.append(seg.strip())
            elif isinstance(seg, dict) and seg.get("file"):
                candidates.append(str(seg["file"]).strip())
    if isinstance(meta.get("er_crop"), list):
        for seg in meta["er_crop"]:
            if isinstance(seg, dict) and seg.get("file"):
                candidates.append(str(seg["file"]).strip())
            elif isinstance(seg, str) and seg.strip():
                candidates.append(seg.strip())
    if not candidates:
        candidates.append(f"assets/er_crops/{qid}.png")

    uris: list[str] = []
    seen: set[str] = set()
    for raw in candidates:
        rel = raw[3:] if raw.startswith("../assets/") else raw
        try:
            target = (root / rel).resolve()
            if target.is_relative_to(root) and target.is_file():
                key = str(target)
                if key not in seen:
                    seen.add(key)
                    data_uri = _file_to_data_uri(target)
                    if data_uri:
                        uris.append(data_uri)
        except Exception:
            continue
    return uris


def _build_markdown_paper_html(
    entries: list[dict],
    title_summary: str,
    header_label: str,
    include_key: bool,
    include_er: bool = False,
) -> str:
    """Build 100% offline self-contained HTML for pure-Markdown co-created domain PDF export."""
    static_dir = ROOT / "engine" / "static"
    katex_css = (static_dir / "katex" / "katex.min.css").resolve().as_uri()
    katex_js = (static_dir / "katex" / "katex.min.js").resolve().as_uri()
    auto_render_js = (static_dir / "katex" / "auto-render.min.js").resolve().as_uri()
    marked_js = (static_dir / "vendor" / "marked.min.js").resolve().as_uri()
    purify_js = (static_dir / "vendor" / "purify.min.js").resolve().as_uri()

    data_json = (
        json.dumps(entries, ensure_ascii=False)
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    meta_json = (
        json.dumps(
            {
                "header": header_label,
                "title": title_summary,
                "include_key": bool(include_key),
                "include_er": bool(include_er),
                "date": datetime.now().strftime("%Y-%m-%d"),
            },
            ensure_ascii=False,
        )
        .replace("</", "<\\/")
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{header_label}</title>
  <link rel="stylesheet" href="{katex_css}">
  <style>
    @page {{
      size: A4;
      margin: 13mm 12.7mm 15mm 12.7mm;
    }}
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0; padding: 0; background: #fff; color: #141414;
      font-family: Arial, "Microsoft YaHei", "Noto Sans SC", "PingFang SC", sans-serif;
      font-size: 9.8pt; line-height: 1.52;
      -webkit-print-color-adjust: exact; print-color-adjust: exact;
    }}
    .paper-hdr {{
      border-bottom: 1.3pt solid #141414;
      padding-bottom: 6pt; margin-bottom: 14pt;
    }}
    .paper-hdr h1 {{ margin: 0; font-size: 14pt; font-weight: 700; }}
    .paper-hdr .sub {{ margin-top: 2pt; font-size: 8.4pt; color: #555; }}
    .q-block {{
      break-inside: avoid; page-break-inside: avoid;
      display: flex; gap: 10pt; margin: 0 0 14pt 0;
    }}
    .q-num {{
      min-width: 24pt; font-weight: 700; font-size: 10pt; color: #141414; padding-top: 1pt;
    }}
    .q-content {{ flex: 1; min-width: 0; }}
    .q-meta {{ font-size: 7.8pt; color: #666; margin-bottom: 3pt; }}
    .q-body > *:first-child {{ margin-top: 0; }}
    .q-body > *:last-child {{ margin-bottom: 0; }}
    .q-body p {{ margin: 0 0 5pt 0; }}
    .q-body ul, .q-body ol {{ margin: 2pt 0 5pt 0; padding-left: 17pt; }}
    .q-body pre {{ background: #f6f6f6; border: 0.6pt solid #ddd; padding: 5pt 7pt; white-space: pre-wrap; }}
    .q-body code {{ font-family: Consolas, monospace; font-size: 8.6pt; background: #f3f3f3; padding: 0.5pt 2.5pt; }}
    .key-section {{ break-before: page; page-break-before: always; }}
    .key-section h2 {{ margin: 0 0 8pt 0; font-size: 12.5pt; border-bottom: 1pt solid #222; padding-bottom: 4pt; }}
    .key-table {{ border-collapse: collapse; width: 100%; font-size: 9pt; }}
    .key-table th, .key-table td {{ border: 0.6pt solid #ccc; padding: 4pt 7pt; text-align: left; }}
    .key-table th {{ background: #f4f4f4; font-weight: 700; }}
    .q-body img, .er-img, .md-er img, .md-note img {{
      display: block;
      margin: 10px auto;
      max-width: 100%;
      max-height: 220mm;
      width: auto;
      height: auto;
    }}
    .q-body blockquote {{
      border: 1px solid #111111;
      background: transparent;
      color: #111111;
      padding: 16px 24px;
      margin: 14px 0;
      border-radius: 0;
    }}
    .q-body blockquote p {{
      margin: 0 0 12px 0;
    }}
    .q-body blockquote p:last-child {{
      margin-bottom: 0;
    }}
    .er-section {{ break-before: page; page-break-before: always; }}
    .er-section h2 {{ margin: 0 0 10pt 0; font-size: 12.5pt; border-bottom: 1pt solid #222; padding-bottom: 4pt; }}
    .er-item {{ margin: 0 0 14pt 0; }}
    .er-item + .er-item {{ break-before: page; page-break-before: always; }}
    .er-item-hdr {{ font-size: 9pt; font-weight: 700; color: #222; margin: 0 0 4pt 0; }}
    .er-img {{ display: block; max-width: 100%; max-height: 220mm; width: auto; height: auto; margin: 10px auto; border: 0.5pt solid #e5e7eb; }}
    .er-text {{ font-size: 9.4pt; line-height: 1.55; color: #111111; width: 100%; box-sizing: border-box; }}
    .md-er {{ width: 100%; max-width: none; box-sizing: border-box; }}
    .md-er h3, .md-er h4 {{
      font-size: 10.4pt; font-weight: 700; color: #111111;
      margin: 12pt 0 6pt 0; line-height: 1.35;
    }}
    .md-er > h3:first-child, .md-er > h4:first-child, .md-er > *:first-child {{
      margin-top: 0;
    }}
    .er-band-badge {{
      display: inline-block;
      border: 1px solid #111111;
      background: transparent;
      color: #111111;
      padding: 1px 7px;
      font-size: 11px;
      font-weight: 700;
      margin-left: 8px;
      vertical-align: middle;
      border-radius: 0;
    }}
    .md-er blockquote {{
      border: 1px solid #111111;
      background: transparent;
      color: #111111;
      padding: 12px 16px;
      margin: 8px 0 16px 0;
      width: 100%;
      box-sizing: border-box;
      border-radius: 0;
      font-style: normal;
      font-weight: 400;
      line-height: 1.55;
      break-inside: auto;
      page-break-inside: auto;
    }}
    .md-er blockquote p {{ margin: 0 0 7pt 0; }}
    .md-er blockquote p:last-child {{ margin-bottom: 0; }}
    .md-er p {{ margin: 0 0 7pt 0; line-height: 1.55; }}
    .md-note img {{
      display: block;
      max-width: 100%;
      height: auto;
      margin: 4pt 0;
      border: 0.6pt solid #ddd;
      background: #fff;
    }}
    .katex-display {{ margin: 5pt 0 !important; overflow-x: visible; }}
  </style>
  <script src="{katex_js}"></script>
  <script src="{auto_render_js}"></script>
  <script src="{marked_js}"></script>
  <script src="{purify_js}"></script>
</head>
<body>
  <div class="paper-hdr">
    <h1 id="hdr-title"></h1>
    <div class="sub" id="hdr-sub"></div>
  </div>
  <div id="q-root"></div>
  <div id="key-root"></div>
  <div id="er-root"></div>
  <script>
    (function () {{
      const entries = {data_json};
      const meta = {meta_json};
      document.getElementById("hdr-title").textContent = meta.header + " — " + meta.title;
      document.getElementById("hdr-sub").textContent = entries.length + " question" + (entries.length === 1 ? "" : "s") + " · " + meta.date;

      function esc(s) {{
        return String(s == null ? "" : s)
          .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
          .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
      }}
      function renderMd(raw) {{
        const src = String(raw == null ? "" : raw);
        if (!src.trim()) return "";
        if (typeof marked === "undefined" || typeof DOMPurify === "undefined") {{
          return "<span>" + esc(src).replace(/\\n/g, "<br>") + "</span>";
        }}
        const store = [];
        const save = (e) => {{ const i = store.length; store.push(e); return "@@PR_M_" + i + "@@"; }};
        let t = src.replace(/\\$\\$([\\s\\S]+?)\\$\\$/g, (m) => save(m));
        t = t.replace(/(^|[^\\\\])\\$(?!\\s)([^\\n$]+?)(?<!\\s)\\$/g, (m, pre, b) => pre + save("$" + b + "$"));
        let html = marked.parse(t, {{ gfm: true, breaks: true }});
        html = html.replace(/@@PR_M_(\\d+)@@/g, (_, i) => (store[Number(i)] || "").replace(/</g, "&lt;").replace(/>/g, "&gt;"));
        const clean = DOMPurify.sanitize(html, {{
          USE_PROFILES: {{ html: true }},
          ALLOWED_URI_REGEXP: /^(?:file:\\/\\/\\/|data:image\\/|https?:)/i,
        }});
        const div = document.createElement("div");
        div.innerHTML = clean;
        div.querySelectorAll("img").forEach((img) => {{
          const s = (img.getAttribute("src") || "").trim();
          if (!/^(?:data:image\\/|https?:|file:)/i.test(s)) img.remove();
        }});
        if (typeof renderMathInElement === "function") {{
          renderMathInElement(div, {{
            delimiters: [
              {{ left: "$$", right: "$$", display: true }},
              {{ left: "$", right: "$", display: false }},
            ],
            throwOnError: false,
          }});
        }}
        div.querySelectorAll("h3, h4").forEach((h) => {{
          const m = h.textContent.match(/^(.*?)(?:\\s*[\\u2014\\u2013\\-:]\\s*|\\s+)(Band\\s+\\d+(?:\\.\\d+)?)\\s*$/i);
          if (m) {{
            const prefix = m[1].trim();
            const badge = m[2].replace(/\\s+/g, " ").trim();
            h.textContent = prefix ? prefix + " " : "";
            const sp = document.createElement("span");
            sp.className = "er-band-badge";
            sp.textContent = badge;
            h.appendChild(sp);
          }}
        }});
        return div.innerHTML;
      }}

      const root = document.getElementById("q-root");
      entries.forEach((it) => {{
        const blk = document.createElement("section");
        blk.className = "q-block";
        blk.innerHTML =
          '<div class="q-num">Q' + esc(it.seq) + '</div>' +
          '<div class="q-content">' +
            '<div class="q-meta">' + esc(it.qid) + (it.domain ? " · " + esc(it.domain) : "") + '</div>' +
            '<div class="q-body">' + renderMd(it.body) + '</div>' +
          '</div>';
        root.appendChild(blk);
      }});

      const keyItems = entries.filter((it) => it.answer && String(it.answer).trim());
      if (meta.include_key && keyItems.length) {{
        const kr = document.getElementById("key-root");
        const sec = document.createElement("section");
        sec.className = "key-section";
        sec.innerHTML = '<h2>Answer Key</h2>';
        const tbl = document.createElement("table");
        tbl.className = "key-table";
        tbl.innerHTML = '<thead><tr><th>#</th><th>Question ID</th><th>Answer</th></tr></thead><tbody></tbody>';
        const tb = tbl.querySelector("tbody");
        keyItems.forEach((it) => {{
          const tr = document.createElement("tr");
          tr.innerHTML = '<td>Q' + esc(it.seq) + '</td><td>' + esc(it.qid) + '</td><td><strong>' + esc(it.answer) + '</strong></td>';
          tb.appendChild(tr);
        }});
        sec.appendChild(tbl);
        kr.appendChild(sec);
      }}
      const erItems = entries.filter((it) => (Array.isArray(it.er_uris) && it.er_uris.length) || (it.er_text && String(it.er_text).trim()));
      if (meta.include_er && erItems.length) {{
        const err = document.getElementById("er-root");
        const sec = document.createElement("section");
        sec.className = "er-section";
        sec.innerHTML = "<h2>Examiner's Report</h2>";
        erItems.forEach((it) => {{
          const wrap = document.createElement("div");
          wrap.className = "er-item";
          wrap.innerHTML = '<div class="er-item-hdr">Q' + esc(it.seq) + ' · ' + esc(it.qid) + (it.domain ? " (" + esc(it.domain) + ")" : "") + '</div>';
          if (Array.isArray(it.er_uris)) {{
            it.er_uris.forEach((uri) => {{
              const img = document.createElement("img");
              img.className = "er-img";
              img.src = uri;
              img.alt = "Examiner's Report " + it.qid;
              wrap.appendChild(img);
            }});
          }}
          if (it.er_text && String(it.er_text).trim()) {{
            const txt = document.createElement("div");
            txt.className = "er-text md-er";
            txt.innerHTML = renderMd(it.er_text);
            wrap.appendChild(txt);
          }}
          sec.appendChild(wrap);
        }});
        err.appendChild(sec);
      }}
      window.__PR_MD_DONE = true;
    }})();
  </script>
</body>
</html>
"""


def export_markdown_pdf(
    domain: str,
    qids: list[str],
    out_path: Path,
    *,
    items: list[dict] | None = None,
    title_summary: str = "Practice Set",
    include_key: bool = True,
    include_er: bool = False,
    notes_items: list[dict] | None = None,
) -> Path:
    """Export pure-Markdown co-created question packs to A4 vector PDF via offline Playwright."""
    resolved_items = (
        [{"domain": str(it.get("domain") or domain), "qid": str(it["qid"])} for it in items]
        if items
        else [{"domain": domain, "qid": qid} for qid in qids]
    )
    distinct_domains = list(dict.fromkeys(it["domain"] for it in resolved_items))
    header_label = "MIXED SET" if len(distinct_domains) > 1 else (distinct_domains[0].upper() if distinct_domains else domain.upper())

    entries: list[dict] = []
    for seq_idx, it in enumerate(resolved_items, start=1):
        dom_dir = DOMAINS_DIR / it["domain"]
        md_path = dom_dir / "bank" / f"{it['qid']}.md"
        if not md_path.is_file():
            continue
        raw = md_path.read_text(encoding="utf-8", errors="ignore")
        m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", raw, re.DOTALL)
        meta: dict = {}
        body = raw.strip()
        er_text = ""
        if m:
            try:
                loaded = yaml.safe_load(m.group(1))
                if isinstance(loaded, dict):
                    meta = loaded
            except yaml.YAMLError:
                meta = {}
            parts = re.split(r"(?m)^##\s+Examiner's Report\s*$", m.group(2), maxsplit=1)
            body = parts[0].replace("\r\r\n", "\n").replace("\r\n", "\n").replace("\r", "\n")
            body = re.sub(r"\n{3,}", "\n\n", body)
            body = re.sub(r"(?m)(^>.*)(?:\n\s*\n)+(?=>)", r"\1\n", body).strip()
            if len(parts) > 1:
                er_text = parts[1].strip()
        body = _rewrite_domain_md_images(body, dom_dir)
        er_uris = _resolve_markdown_er_uris(dom_dir, it["qid"], meta) if include_er else []
        if include_er and not er_text:
            er_md_ref = str(meta.get("er_md") or "").strip()
            if er_md_ref:
                rel = er_md_ref[3:] if er_md_ref.startswith("../assets/") else er_md_ref
                try:
                    import domain_inspector as di
                    er_md_path = di.safe_resolve_domain_path(dom_dir, rel)
                    if er_md_path.is_file():
                        er_raw = er_md_path.read_text(encoding="utf-8", errors="ignore")
                        er_raw = er_raw.replace("\r\r\n", "\n").replace("\r\n", "\n").replace("\r", "\n")
                        er_raw = re.sub(r"\n{3,}", "\n\n", er_raw)
                        er_raw = re.sub(r"(?m)(^>.*)(?:\n\s*\n)+(?=>)", r"\1\n", er_raw).strip()
                        er_text = _rewrite_domain_md_images(er_raw, dom_dir)
                except Exception:
                    pass
        entries.append(
            {
                "seq": seq_idx,
                "qid": it["qid"],
                "domain": it["domain"],
                "body": body,
                "answer": str(meta.get("answer") or "").strip(),
                "er_uris": er_uris,
                "er_text": er_text if include_er else "",
            }
        )

    html_content = _build_markdown_paper_html(entries, title_summary, header_label, include_key, include_er=include_er)
    pdf_bytes: bytes | None = None
    global LAST_MD_RENDER_DIAGNOSTICS
    diag: dict = {"broken_images": 0, "failed_requests": [], "console_errors": []}
    try:
        from playwright.sync_api import sync_playwright

        with tempfile.TemporaryDirectory(prefix="pr_md_") as tmp_dir:
            html_path = Path(tmp_dir) / "paper.html"
            html_path.write_text(html_content, encoding="utf-8")
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    page = browser.new_page()
                    page.on("requestfailed", lambda req: diag["failed_requests"].append(f"{req.url}: {req.failure}"))
                    page.on("console", lambda msg: diag["console_errors"].append(msg.text) if msg.type == "error" else None)
                    page.goto(html_path.resolve().as_uri(), wait_until="load")
                    page.wait_for_function("window.__PR_MD_DONE === true", timeout=15000)
                    try:
                        page.wait_for_function("Array.from(document.images).every(i => i.complete)", timeout=10000)
                    except Exception:
                        pass
                    page.evaluate("() => document.fonts ? document.fonts.ready : Promise.resolve()")
                    diag["broken_images"] = int(
                        page.evaluate("() => Array.from(document.images).filter(i => !i.complete || i.naturalWidth === 0).length")
                    )
                    pdf_bytes = page.pdf(format="A4", print_background=True, prefer_css_page_size=True)
                finally:
                    browser.close()
    except Exception as exc:
        diag["console_errors"].append(str(exc))
        pdf_bytes = None
    LAST_MD_RENDER_DIAGNOSTICS = diag

    if pdf_bytes is None:
        # PyMuPDF text fallback
        fb_doc = fitz.Document()
        pg = fb_doc.new_page(width=A4_W, height=A4_H)
        f_reg, f_bold, f_reg_path, f_bold_path = _get_fonts()
        if f_reg_path and f_bold_path:
            pg.insert_font(fontname=f_reg, fontfile=f_reg_path)
            pg.insert_font(fontname=f_bold, fontfile=f_bold_path)
        measure_font = fitz.Font(fontname=f_reg)
        y = MARGIN_T
        pg.insert_text(fitz.Point(MARGIN_L, y + 12.0), f"{header_label} - {title_summary}", fontsize=13.0, fontname=f_bold)
        y += 26.0
        for it in entries:
            wrapped = _wrap_text(f"Q{it['seq']} ({it['qid']}): {it['body']}", measure_font, 9.5, Q_X1 - MARGIN_L)
            for ln in wrapped:
                if y + 14.0 > A4_H - MARGIN_B:
                    pg = fb_doc.new_page(width=A4_W, height=A4_H)
                    y = MARGIN_T
                if ln:
                    pg.insert_text(fitz.Point(MARGIN_L, y + 9.0), ln, fontsize=9.5, fontname=f_reg)
                y += 13.0
            y += 8.0
        pdf_bytes = fb_doc.tobytes(deflate=True, garbage=3)
        fb_doc.close()

    out_doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        clean_notes = [
            {
                "seq": int(it["seq"]),
                "qid": str(it["qid"]),
                "domain": str(it["domain"]),
                "note": str(it["note"]).strip(),
            }
            for it in (notes_items or [])
            if str(it.get("note") or "").strip()
        ]
        if clean_notes:
            notes_pdf_bytes, _ = _render_notes_appendix_pdf(clean_notes)
            if notes_pdf_bytes:
                notes_doc = fitz.open(stream=notes_pdf_bytes, filetype="pdf")
                try:
                    out_doc.insert_pdf(notes_doc)
                finally:
                    notes_doc.close()

        f_reg, f_bold, f_reg_path, f_bold_path = _get_fonts()
        total_pages = len(out_doc)
        for p_i in range(total_pages):
            pg = out_doc[p_i]
            if f_reg_path:
                pg.insert_font(fontname=f_reg, fontfile=f_reg_path)
            pg.insert_text(
                fitz.Point(A4_W / 2.0 - 14.0, A4_H - 18.0),
                f"{p_i + 1} / {total_pages}",
                fontsize=8.5,
                fontname=f_reg,
                color=(0.45, 0.45, 0.45),
            )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_doc.save(out_path, deflate=True, garbage=3)
        return out_path
    finally:
        out_doc.close()


LAST_MD_RENDER_DIAGNOSTICS: dict = {"broken_images": 0, "failed_requests": [], "console_errors": []}


def export_vector_pdf(
    domain: str,
    qids: list[str],
    out_path: Path,
    *,
    items: list[dict] | None = None,
    title_summary: str = "Practice Set",
    include_key: bool = True,
    include_er: bool = False,
    notes_items: list[dict] | None = None,
) -> Path:
    """Assemble a 100% native vector A4 PDF from raw QP PDFs using YAML crop coordinates."""
    resolved_items = (
        [{"domain": str(it.get("domain") or domain), "qid": str(it["qid"])} for it in items]
        if items
        else [{"domain": domain, "qid": qid} for qid in qids]
    )
    distinct_domains = list(dict.fromkeys(it["domain"] for it in resolved_items))
    is_mixed = len(distinct_domains) > 1
    header_label = "MIXED SET" if is_mixed else (distinct_domains[0].upper() if distinct_domains else domain.upper())

    f_reg, f_bold, f_reg_path, f_bold_path = _get_fonts()
    measure_font = fitz.Font(fontfile=f_reg_path) if f_reg_path else fitz.Font("helv")

    out_doc = fitz.open()
    src_docs: dict[tuple[str, str], fitz.Document] = {}
    key_rows: list[tuple[int, str, str, str, str, list]] = []
    dom_render_modes: dict[str, str] = {}

    def _get_dom_render_mode(d_id: str) -> str:
        if d_id not in dom_render_modes:
            mode = "vector_pdf"
            prof_p = DOMAINS_DIR / d_id / "_cache" / "domain_profile.json"
            if prof_p.is_file():
                try:
                    prof = json.loads(prof_p.read_text(encoding="utf-8"))
                    if isinstance(prof, dict):
                        mode = str(prof.get("effective_render_mode") or "vector_pdf").lower()
                except Exception:
                    pass
            dom_render_modes[d_id] = mode
        return dom_render_modes[d_id]

    def _register_page_fonts(pg: fitz.Page) -> None:
        if f_reg_path and f_bold_path:
            pg.insert_font(fontname=f_reg, fontfile=f_reg_path)
            pg.insert_font(fontname=f_bold, fontfile=f_bold_path)

    try:
        page = out_doc.new_page(width=A4_W, height=A4_H)
        _register_page_fonts(page)
        y = MARGIN_T

        # Page 1 academic title header
        page.insert_text(
            fitz.Point(MARGIN_L, y + 14),
            f"PaperReckoner — {header_label}",
            fontsize=14,
            fontname=f_bold,
            color=(0.07, 0.07, 0.07),
        )
        date_str = datetime.now().strftime("%Y-%m-%d")
        page.insert_text(
            fitz.Point(MARGIN_L, y + 29),
            f"{title_summary}  |  {len(resolved_items)} questions  |  {date_str}",
            fontsize=9.5,
            fontname=f_reg,
            color=(0.35, 0.35, 0.35),
        )
        page.draw_line(
            fitz.Point(MARGIN_L, y + 36),
            fitz.Point(A4_W - MARGIN_R, y + 36),
            color=(0.2, 0.2, 0.2),
            width=0.8,
        )
        y += 48.0

        prev_dom_parent: tuple[str, str] | None = None
        for seq_idx, it in enumerate(resolved_items, 1):
            item_dom = it["domain"]
            qid = it["qid"]
            dom_dir = DOMAINS_DIR / item_dom
            bank_dir = dom_dir / "bank"
            qp_dir = dom_dir / "raw" / "qp"

            md_path = bank_dir / f"{qid}.md"
            if not md_path.is_file():
                continue
            meta, er_txt = _load_q_meta_and_er(md_path)
            is_struct = (
                str(meta.get("format_type") or "").strip().lower() == "structured"
                or meta.get("format") == "structured"
                or bool(meta.get("crops") or meta.get("q_crops") or meta.get("part_crops") or meta.get("ms_crops"))
            )
            ans = str(meta.get("answer") or "?")
            er_crop = meta.get("er_crop") or []
            if not er_crop and isinstance(meta.get("er_crops"), list):
                m_er = re.match(r"^(\d{4}_[msw]\d{2})_qp_", qid)
                if m_er:
                    er_crop = [
                        {"file": f"er/{m_er.group(1)}_er.pdf", "page": int(s[0]), "rect": [float(s[1]), float(s[2]), float(s[3]), float(s[4])]}
                        for s in meta["er_crops"]
                        if isinstance(s, (list, tuple)) and len(s) >= 5
                    ]
            ms_crops = meta.get("ms_crops") or []
            key_rows.append((seq_idx, item_dom, qid, ans, er_txt, er_crop, is_struct, ms_crops))

            has_any_crop_key = any(bool(meta.get(k)) for k in ("crop", "crops", "q_crops", "part_crops", "stem_crops"))
            if _get_dom_render_mode(item_dom) == "markdown" and not has_any_crop_key:
                with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
                    tmp_md_pdf = Path(tf.name)
                try:
                    export_markdown_pdf(item_dom, [qid], tmp_md_pdf, include_key=False, include_er=False)
                    md_doc = fitz.open(str(tmp_md_pdf))
                    try:
                        out_doc.insert_pdf(md_doc)
                    finally:
                        md_doc.close()
                finally:
                    tmp_md_pdf.unlink(missing_ok=True)
                page = out_doc.new_page(width=A4_W, height=A4_H)
                _register_page_fonts(page)
                y = MARGIN_T
                continue

            crop = meta.get("crop") or []
            stem_segs_raw = meta.get("stem_crops") or []
            part_segs_raw = meta.get("part_crops") or []
            stem_hide_raw = meta.get("stem_hide_rect")
            parent_qid = str(meta.get("parent_qid") or "")
            show_stem = bool(stem_segs_raw) and (
                prev_dom_parent is None
                or not parent_qid
                or prev_dom_parent != (item_dom, parent_qid)
            )
            prev_dom_parent = (item_dom, parent_qid)
            part_lbl = str(meta.get("part") or "")
            if not crop and is_struct and stem_segs_raw and part_segs_raw:
                stem_part = [
                    {"page": int(s[0]), "rect": [float(s[1]), float(s[2]), float(s[3]), float(s[4])], "_lbl": "Shared Stem" if idx_s == 0 else None}
                    for idx_s, s in enumerate(stem_segs_raw)
                    if isinstance(s, (list, tuple)) and len(s) >= 5
                ] if show_stem else []
                crop = stem_part + [
                    {"page": int(s[0]), "rect": [float(s[1]), float(s[2]), float(s[3]), float(s[4])], "_lbl": f"Part ({part_lbl})" if (idx_p == 0 and part_lbl) else None}
                    for idx_p, s in enumerate(part_segs_raw)
                    if isinstance(s, (list, tuple)) and len(s) >= 5
                ]
            elif not crop and isinstance(meta.get("crops"), list):
                crop = [
                    {"page": int(s[0]), "rect": [float(s[1]), float(s[2]), float(s[3]), float(s[4])]}
                    for s in meta["crops"]
                    if isinstance(s, (list, tuple)) and len(s) >= 5
                ]
            elif not crop and isinstance(meta.get("q_crops"), list):
                crop = [
                    {"page": int(s[0]), "rect": [float(s[1]), float(s[2]), float(s[3]), float(s[4])]}
                    for s in meta["q_crops"]
                    if isinstance(s, (list, tuple)) and len(s) >= 5
                ]
            elif not crop and isinstance(meta.get("part_crops"), list):
                crop = [
                    {"page": int(s[0]), "rect": [float(s[1]), float(s[2]), float(s[3]), float(s[4])]}
                    for s in meta["part_crops"]
                    if isinstance(s, (list, tuple)) and len(s) >= 5
                ]
            if is_struct and crop and isinstance(stem_hide_raw, (list, tuple)) and len(stem_hide_raw) >= 5 and (show_stem or not stem_segs_raw):
                hp = int(stem_hide_raw[0])
                if int(crop[0]["page"]) == hp:
                    crop[0]["hide_rect"] = [float(v) for v in stem_hide_raw[1:5]]

            # PNG fallback when no vector crop anchors exist for this question
            fallback_png = None
            if not crop:
                for cand_rel in (f"q_crops/{qid}.png", f"{qid}.png"):
                    cand_p = dom_dir / "assets" / cand_rel
                    if cand_p.is_file():
                        fallback_png = cand_p
                        break
                if fallback_png is None:
                    continue

            paper_id = qid.rsplit("_q", 1)[0]
            raw_dir = dom_dir / "raw"

            if fallback_png is not None:
                pix = fitz.Pixmap(str(fallback_png))
                iw, ih = float(pix.width), float(pix.height)
                max_page_h = A4_H - MARGIN_T - MARGIN_B - 18.0
                scale = min(1.0, Q_W / max(1.0, iw))
                if ih * scale > max_page_h:
                    scale = min(scale, max_page_h / max(1.0, ih))
                sw, sh = iw * scale, ih * scale
                if y + sh + 18.0 > A4_H - MARGIN_B and y > MARGIN_T + 20.0:
                    page = out_doc.new_page(width=A4_W, height=A4_H)
                    _register_page_fonts(page)
                    y = MARGIN_T
                page.insert_text(fitz.Point(GUTTER_X, y + 10.5), f"{seq_idx}", fontsize=10.5, fontname=f_bold, color=(0.05, 0.05, 0.05))
                page.insert_image(fitz.Rect(Q_X0, y, Q_X0 + sw, y + sh), filename=str(fallback_png))
                y += sh + 4.0
                page.insert_text(fitz.Point(Q_X0, y + 6.0), qid, fontsize=7.5, fontname=f_reg, color=(0.55, 0.55, 0.55))
                y += 18.0
                continue

            def _get_src_doc(seg_file: str | None) -> fitz.Document | None:
                key = (item_dom, seg_file or paper_id)
                if key not in src_docs:
                    cand = None
                    if seg_file:
                        p1 = (raw_dir / seg_file).resolve()
                        p1_dom = (dom_dir / seg_file).resolve()
                        p2 = qp_dir / seg_file
                        cand = p1 if p1.is_file() else (p1_dom if p1_dom.is_file() else (p2 if p2.is_file() else None))
                    else:
                        p0 = qp_dir / f"{paper_id}.pdf"
                        cand = p0 if p0.is_file() else None
                    if cand is not None:
                        src_docs[key] = fitz.open(cand)
                return src_docs.get(key)

            seg_dims: list[tuple[fitz.Document, int, fitz.Rect, float, float, list[list[float]], str | None]] = []
            total_h = 0.0
            max_page_h = A4_H - MARGIN_T - MARGIN_B
            for seg in crop:
                sdoc = _get_src_doc(seg.get("file"))
                if sdoc is None:
                    continue
                r = fitz.Rect(seg["rect"])
                scale = min(1.0, Q_W / max(1.0, r.width))
                if r.height * scale > max_page_h:
                    scale = min(scale, max_page_h / max(1.0, r.height))
                sw = r.width * scale
                sh = r.height * scale
                seg_lbl = seg.get("_lbl")
                seg_dims.append((sdoc, int(seg["page"]), r, sw, sh, _normalize_hide_rects(seg), seg_lbl))
                total_h += sh + (10.0 if seg_lbl else 0.0)
            if not seg_dims:
                cand_png = dom_dir / "assets" / "q_crops" / f"{qid}.png"
                if cand_png.is_file():
                    pix = fitz.Pixmap(str(cand_png))
                    iw, ih = float(pix.width), float(pix.height)
                    scale = min(1.0, Q_W / max(1.0, iw))
                    if ih * scale > (max_page_h - 18.0):
                        scale = min(scale, (max_page_h - 18.0) / max(1.0, ih))
                    sw, sh = iw * scale, ih * scale
                    if y + sh + 18.0 > A4_H - MARGIN_B and y > MARGIN_T + 20.0:
                        page = out_doc.new_page(width=A4_W, height=A4_H)
                        _register_page_fonts(page)
                        y = MARGIN_T
                    page.insert_text(fitz.Point(GUTTER_X, y + 10.5), f"{seq_idx}", fontsize=10.5, fontname=f_bold, color=(0.05, 0.05, 0.05))
                    page.insert_image(fitz.Rect(Q_X0, y, Q_X0 + sw, y + sh), filename=str(cand_png))
                    y += sh + 4.0
                    page.insert_text(fitz.Point(Q_X0, y + 6.0), qid, fontsize=7.5, fontname=f_reg, color=(0.55, 0.55, 0.55))
                    y += 18.0
                continue
            if len(seg_dims) > 1:
                total_h += 4.0 * (len(seg_dims) - 1)
            needed_h = total_h + 14.0

            first_h = seg_dims[0][4] + 18.0
            check_h = first_h if (is_struct and len(seg_dims) > 1) else needed_h
            if y + check_h > A4_H - MARGIN_B and y > MARGIN_T + 20.0:
                page = out_doc.new_page(width=A4_W, height=A4_H)
                _register_page_fonts(page)
                y = MARGIN_T

            page.insert_text(
                fitz.Point(GUTTER_X, y + 10.5),
                f"{seq_idx}",
                fontsize=10.5,
                fontname=f_bold,
                color=(0.05, 0.05, 0.05),
            )

            for sdoc, p_idx, clip_rect, sw, sh, h_rect, seg_lbl in seg_dims:
                extra_lbl_h = 11.0 if seg_lbl else 0.0
                if y + sh + extra_lbl_h > A4_H - MARGIN_B and y > MARGIN_T + 20.0:
                    page = out_doc.new_page(width=A4_W, height=A4_H)
                    _register_page_fonts(page)
                    y = MARGIN_T
                if seg_lbl:
                    page.insert_text(
                        fitz.Point(Q_X0, y + 7.5),
                        seg_lbl,
                        fontsize=7.5,
                        fontname=f_bold,
                        color=(0.35, 0.35, 0.35),
                    )
                    y += 10.5
                target_rect = fitz.Rect(Q_X0, y, Q_X0 + sw, y + sh)
                _show_clean_clip(page, target_rect, sdoc, p_idx, clip_rect, hide_rect=h_rect)
                y += sh + 4.0

            page.insert_text(
                fitz.Point(Q_X0, y + 6.0),
                qid,
                fontsize=7.5,
                fontname=f_reg,
                color=(0.55, 0.55, 0.55),
            )
            y += 18.0

        # Compact 3-Column Answer Key Table (MCQ) + Official Mark Scheme (Structured) + ER
        if include_key and key_rows:
            mcq_rows = [r for r in key_rows if not r[6]]
            struct_rows = [r for r in key_rows if r[6]]

            if mcq_rows:
                page = out_doc.new_page(width=A4_W, height=A4_H)
                _register_page_fonts(page)
                y = MARGIN_T
                page.insert_text(
                    fitz.Point(MARGIN_L, y + 14),
                    f"Answer Key — {header_label}",
                    fontsize=13,
                    fontname=f_bold,
                    color=(0.07, 0.07, 0.07),
                )
                y += 26.0

                cols = 3
                col_gap = 9.0
                total_w = A4_W - MARGIN_L - MARGIN_R
                col_w = (total_w - col_gap * (cols - 1)) / cols
                row_h = 15.0
                rows_per_col = (len(mcq_rows) + cols - 1) // cols

                for c in range(cols):
                    cx = MARGIN_L + c * (col_w + col_gap)
                    hdr_rect = fitz.Rect(cx, y, cx + col_w, y + row_h)
                    page.draw_rect(hdr_rect, color=(0.75, 0.75, 0.75), fill=(0.92, 0.92, 0.92), width=0.5)
                    page.insert_text(fitz.Point(cx + 4, y + 11), "No.", fontsize=8.2, fontname=f_bold)
                    page.insert_text(fitz.Point(cx + 28, y + 11), "Source ID", fontsize=8.2, fontname=f_bold)
                    page.insert_text(fitz.Point(cx + col_w - 22, y + 11), "Ans", fontsize=8.2, fontname=f_bold)
                y += row_h

                for r_idx in range(rows_per_col):
                    if y + row_h > A4_H - MARGIN_B:
                        page = out_doc.new_page(width=A4_W, height=A4_H)
                        _register_page_fonts(page)
                        y = MARGIN_T
                        for c in range(cols):
                            cx = MARGIN_L + c * (col_w + col_gap)
                            hdr_rect = fitz.Rect(cx, y, cx + col_w, y + row_h)
                            page.draw_rect(hdr_rect, color=(0.75, 0.75, 0.75), fill=(0.92, 0.92, 0.92), width=0.5)
                            page.insert_text(fitz.Point(cx + 4, y + 11), "No.", fontsize=8.2, fontname=f_bold)
                            page.insert_text(fitz.Point(cx + 28, y + 11), "Source ID", fontsize=8.2, fontname=f_bold)
                            page.insert_text(fitz.Point(cx + col_w - 22, y + 11), "Ans", fontsize=8.2, fontname=f_bold)
                        y += row_h

                    for c in range(cols):
                        item_idx = c * rows_per_col + r_idx
                        if item_idx >= len(mcq_rows):
                            continue
                        seq_idx, item_dom, qid, ans, _, _, _, _ = mcq_rows[item_idx]
                        cx = MARGIN_L + c * (col_w + col_gap)
                        cell_rect = fitz.Rect(cx, y, cx + col_w, y + row_h)
                        fill_col = (0.975, 0.975, 0.975) if (r_idx % 2 == 1) else None
                        page.draw_rect(cell_rect, color=(0.82, 0.82, 0.82), fill=fill_col, width=0.4)
                        page.insert_text(fitz.Point(cx + 4, y + 11), f"{seq_idx}", fontsize=8.2, fontname=f_bold)
                        page.insert_text(fitz.Point(cx + 28, y + 11), qid, fontsize=7.8, fontname=f_reg, color=(0.25, 0.25, 0.25))
                        page.insert_text(fitz.Point(cx + col_w - 19, y + 11), ans, fontsize=8.5, fontname=f_bold)
                    y += row_h

            # Official Mark Scheme (Structured questions)
            ms_renderable = [(r[0], r[1], r[2], r[7]) for r in struct_rows if r[7]]
            if ms_renderable:
                ms_docs: dict[tuple[str, str], fitz.Document] = {}
                try:
                    page = out_doc.new_page(width=A4_W, height=A4_H)
                    _register_page_fonts(page)
                    y = MARGIN_T
                    page.insert_text(
                        fitz.Point(MARGIN_L, y + 14),
                        f"Official Mark Scheme — {header_label}",
                        fontsize=13,
                        fontname=f_bold,
                        color=(0.07, 0.07, 0.07),
                    )
                    y += 28.0
                    ms_max_w = A4_W - MARGIN_L - MARGIN_R
                    ms_max_h = A4_H - MARGIN_T - MARGIN_B
                    for seq_idx, item_dom, qid, ms_segs in ms_renderable:
                        m_ms = re.match(r"^(\d{4}_[msw]\d{2})_qp_(\d{2})_q", qid)
                        if not m_ms:
                            continue
                        ms_fn = f"{m_ms.group(1)}_ms_{m_ms.group(2)}.pdf"
                        mkey = (item_dom, ms_fn)
                        if mkey not in ms_docs:
                            mp = DOMAINS_DIR / item_dom / "raw" / "ms" / ms_fn
                            if mp.is_file():
                                ms_docs[mkey] = fitz.open(mp)
                        mdoc = ms_docs.get(mkey)
                        if mdoc is None:
                            continue
                        ms_dims: list[tuple[int, fitz.Rect, float, float]] = []
                        for seg in ms_segs:
                            if not (isinstance(seg, (list, tuple)) and len(seg) >= 5):
                                continue
                            r = fitz.Rect(float(seg[1]), float(seg[2]), float(seg[3]), float(seg[4]))
                            sc = min(1.0, ms_max_w / max(1.0, r.width))
                            if r.height * sc > ms_max_h:
                                sc = min(sc, ms_max_h / max(1.0, r.height))
                            ms_dims.append((int(seg[0]), r, r.width * sc, r.height * sc))
                        if not ms_dims:
                            continue
                        if y + 16.0 + ms_dims[0][3] > A4_H - MARGIN_B and y > MARGIN_T + 20.0:
                            page = out_doc.new_page(width=A4_W, height=A4_H)
                            _register_page_fonts(page)
                            y = MARGIN_T
                        page.insert_text(
                            fitz.Point(MARGIN_L, y + 10.0),
                            f"Q{seq_idx}  ({qid})",
                            fontsize=9.5,
                            fontname=f_bold,
                            color=(0.08, 0.08, 0.08),
                        )
                        y += 15.0
                        for mp_idx, mr, msw, msh in ms_dims:
                            if y + msh > A4_H - MARGIN_B and y > MARGIN_T + 20.0:
                                page = out_doc.new_page(width=A4_W, height=A4_H)
                                _register_page_fonts(page)
                                y = MARGIN_T
                            _show_clean_clip(page, fitz.Rect(MARGIN_L, y, MARGIN_L + msw, y + msh), mdoc, mp_idx, mr)
                            y += msh + 4.0
                        y += 10.0
                finally:
                    for md in ms_docs.values():
                        md.close()

            # Domain-aware Appendix: Examiner's Report Notes / Official Solutions
            if is_mixed:
                has_sol_dom = any(d.startswith("caie_") or d in ("physics_bowl", "tmua") for d in distinct_domains)
                appendix_heading = "Examiner's Report Notes / Official Solutions" if has_sol_dom else ""
            else:
                appendix_heading = (
                    "Official Solutions"
                    if header_label.lower() in ("physics_bowl", "tmua")
                    else ("Examiner's Report Notes" if (distinct_domains and distinct_domains[0].startswith("caie_")) else "")
                )
            if include_er and appendix_heading:
                er_docs: dict[tuple[str, str], fitz.Document] = {}

                def _resolve_er_path(item_dom: str, efn: str) -> Path | None:
                    d_dir = DOMAINS_DIR / item_dom
                    r_dir = d_dir / "raw"
                    e_dir = r_dir / "er"
                    for cand in (r_dir / efn, e_dir / efn, d_dir / efn):
                        if cand.is_file():
                            return cand
                    return None

                renderable_er: list[tuple[int, str, str, list[tuple[fitz.Document, int, fitz.Rect, float, float]]]] = []
                text_max_w = (A4_W - MARGIN_R) - (MARGIN_L + 10.0)
                max_er_h = A4_H - MARGIN_T - MARGIN_B
                try:
                    for seq_idx, item_dom, qid, _, er_txt, er_crop, _, _ in key_rows:
                        if not (item_dom.startswith("caie_") or item_dom in ("physics_bowl", "tmua")):
                            continue
                        seg_dims_er: list[tuple[fitz.Document, int, fitz.Rect, float, float]] = []
                        if er_crop:
                            for seg in er_crop:
                                efn = seg["file"]
                                ekey = (item_dom, efn)
                                if ekey not in er_docs:
                                    ep = _resolve_er_path(item_dom, efn)
                                    if ep is not None:
                                        er_docs[ekey] = fitz.open(ep)
                                edoc = er_docs.get(ekey)
                                if edoc is None:
                                    continue
                                r = fitz.Rect(seg["rect"])
                                scale_er = min(1.0, text_max_w / max(1.0, r.width))
                                if r.height * scale_er > max_er_h:
                                    scale_er = min(scale_er, max_er_h / max(1.0, r.height))
                                sw = r.width * scale_er
                                sh = r.height * scale_er
                                seg_dims_er.append((edoc, int(seg["page"]), r, sw, sh))
                        if seg_dims_er or er_txt:
                            renderable_er.append((seq_idx, qid, er_txt, seg_dims_er))

                    if renderable_er:
                        page = out_doc.new_page(width=A4_W, height=A4_H)
                        _register_page_fonts(page)
                        y = MARGIN_T
                        page.insert_text(
                            fitz.Point(MARGIN_L, y + 14),
                            appendix_heading,
                            fontsize=13,
                            fontname=f_bold,
                            color=(0.07, 0.07, 0.07),
                        )
                        y += 28.0

                        er_fontsize = 9.0
                        line_h = 12.2
                        text_x = MARGIN_L + 10.0

                        for seq_idx, qid, er_txt, seg_dims_er in renderable_er:
                            if seg_dims_er:
                                total_er_h = 15.0 + sum(sh + 4.0 for _, _, _, _, sh in seg_dims_er)
                                if y + total_er_h > A4_H - MARGIN_B and y > MARGIN_T + 20.0:
                                    page = out_doc.new_page(width=A4_W, height=A4_H)
                                    _register_page_fonts(page)
                                    y = MARGIN_T
                                top_y = y
                                page.insert_text(
                                    fitz.Point(text_x, y + 10.0),
                                    f"Q{seq_idx}  ({qid})",
                                    fontsize=9.5,
                                    fontname=f_bold,
                                    color=(0.08, 0.08, 0.08),
                                )
                                y += 15.0
                                for edoc, ep_idx, er_rect, sw, sh in seg_dims_er:
                                    if y + sh > A4_H - MARGIN_B and y > MARGIN_T + 20.0:
                                        page = out_doc.new_page(width=A4_W, height=A4_H)
                                        _register_page_fonts(page)
                                        y = MARGIN_T
                                    _show_clean_clip(page, fitz.Rect(text_x, y, text_x + sw, y + sh), edoc, ep_idx, er_rect)
                                    y += sh + 4.0
                                page.draw_line(
                                    fitz.Point(MARGIN_L + 2.0, top_y + 1.0),
                                    fitz.Point(MARGIN_L + 2.0, y - 2.0),
                                    color=(0.72, 0.72, 0.72),
                                    width=1.5,
                                )
                                y += 10.0
                                continue

                            wrapped = _wrap_text(er_txt, measure_font, er_fontsize, text_max_w)
                            block_h = 15.0 + len(wrapped) * line_h + 6.0
                            if y + block_h > A4_H - MARGIN_B and y > MARGIN_T + 20.0:
                                page = out_doc.new_page(width=A4_W, height=A4_H)
                                _register_page_fonts(page)
                                y = MARGIN_T

                            top_y = y
                            page.insert_text(
                                fitz.Point(text_x, y + 10.0),
                                f"Q{seq_idx}  ({qid})",
                                fontsize=9.5,
                                fontname=f_bold,
                                color=(0.08, 0.08, 0.08),
                            )
                            y += 15.0
                            for ln in wrapped:
                                if ln:
                                    page.insert_text(
                                        fitz.Point(text_x, y + 9.0),
                                        ln,
                                        fontsize=er_fontsize,
                                        fontname=f_reg,
                                        color=(0.18, 0.18, 0.18),
                                    )
                                y += line_h
                            page.draw_line(
                                fitz.Point(MARGIN_L + 2.0, top_y + 1.0),
                                fitz.Point(MARGIN_L + 2.0, y - 2.0),
                                color=(0.72, 0.72, 0.72),
                                width=1.5,
                            )
                            y += 10.0
                finally:
                    for ed in er_docs.values():
                        ed.close()

        # Optional standalone Personal Notes Appendix (merged cleanly via insert_pdf)
        clean_notes = [
            {
                "seq": int(it["seq"]),
                "qid": str(it["qid"]),
                "domain": str(it["domain"]),
                "note": str(it["note"]).strip(),
            }
            for it in (notes_items or [])
            if str(it.get("note") or "").strip()
        ]
        if clean_notes:
            notes_pdf_bytes, _renderer = _render_notes_appendix_pdf(clean_notes)
            if notes_pdf_bytes:
                notes_doc = fitz.open(stream=notes_pdf_bytes, filetype="pdf")
                try:
                    out_doc.insert_pdf(notes_doc)
                finally:
                    notes_doc.close()

        # Subtle page numbers at bottom center
        total_pages = len(out_doc)
        for p_i in range(total_pages):
            pg = out_doc[p_i]
            _register_page_fonts(pg)
            pg.insert_text(
                fitz.Point(A4_W / 2.0 - 14.0, A4_H - 18.0),
                f"{p_i + 1} / {total_pages}",
                fontsize=8.5,
                fontname=f_reg,
                color=(0.45, 0.45, 0.45),
            )

        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_doc.save(out_path, deflate=True, garbage=3)
        return out_path
    finally:
        out_doc.close()
        for doc in src_docs.values():
            doc.close()
