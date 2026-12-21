(function () {
  function escapeHtmlText(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function renderSavedNoteMarkdown(rawText) {
    const raw = rawText == null ? "" : String(rawText);
    if (!raw.trim()) return "";

    if (typeof marked === "undefined" || typeof DOMPurify === "undefined") {
      return `<span class="md-note-fallback">${escapeHtmlText(raw)}</span>`;
    }

    const mathStore = [];
    const saveMath = (expr) => {
      const idx = mathStore.length;
      mathStore.push(expr);
      return `@@PR_MATH_${idx}@@`;
    };

    let protectedText = raw.replace(/\$\$([\s\S]+?)\$\$/g, (m) => saveMath(m));
    protectedText = protectedText.replace(
      /(^|[^\\])\$(?!\s)([^\n$]+?)(?<!\s)\$/g,
      (m, pre, body) => pre + saveMath(`$${body}$`)
    );

    let parsed = marked.parse(protectedText, { gfm: true, breaks: true });
    parsed = parsed.replace(/@@PR_MATH_(\d+)@@/g, (_, idxStr) => {
      const orig = mathStore[Number(idxStr)] || "";
      return orig.replace(/</g, "&lt;").replace(/>/g, "&gt;");
    });

    const cleanHtml = DOMPurify.sanitize(parsed, { USE_PROFILES: { html: true } });
    const tmp = document.createElement("div");
    tmp.innerHTML = cleanHtml;
    tmp.querySelectorAll("a").forEach((a) => {
      a.setAttribute("target", "_blank");
      a.setAttribute("rel", "noopener noreferrer");
    });
    if (typeof renderMathInElement === "function") {
      renderMathInElement(tmp, {
        delimiters: [
          { left: "$$", right: "$$", display: true },
          { left: "$", right: "$", display: false },
        ],
        throwOnError: false,
      });
    }
    return tmp.innerHTML;
  }

  /**
   * Losslessly split Markdown into blocks [{ text, sep }] such that
   * blocks.map(b => b.text + b.sep).join("") === rawText.
   */
  function splitMarkdownBlocks(rawText) {
    const raw = rawText == null ? "" : String(rawText);
    if (!raw) return [{ text: "", sep: "" }];

    const lines = raw.split("\n");
    const blocks = [];
    let i = 0;

    function pushBlock(startIdx, endIdxExclusive) {
      let sepStart = endIdxExclusive;
      while (sepStart < lines.length && lines[sepStart].trim() === "") {
        sepStart++;
      }
      const text = lines.slice(startIdx, endIdxExclusive).join("\n");
      let sep = "";
      if (sepStart > endIdxExclusive) {
        sep = "\n" + lines.slice(endIdxExclusive, sepStart).join("\n") + (sepStart < lines.length ? "\n" : "");
      } else if (endIdxExclusive < lines.length) {
        sep = "\n";
      }
      blocks.push({ text, sep });
      return sepStart;
    }

    const isFenceStart = (ln) => /^\s*(```|~~~)/.exec(ln);
    const isListLine = (ln) => /^\s*(?:[-*+]|\d+\.)\s+/.test(ln);
    const isQuoteLine = (ln) => /^\s*>/.test(ln);
    const isHeadingLine = (ln) => /^\s*#{1,6}\s+/.test(ln);

    while (i < lines.length) {
      if (lines[i].trim() === "") {
        let j = i;
        while (j < lines.length && lines[j].trim() === "") j++;
        if (blocks.length > 0) {
          blocks[blocks.length - 1].sep += lines.slice(i, j).join("\n") + (j < lines.length ? "\n" : "");
        } else {
          blocks.push({ text: "", sep: lines.slice(i, j).join("\n") + (j < lines.length ? "\n" : "") });
        }
        i = j;
        continue;
      }

      const ln = lines[i];

      // 1. Fenced code block
      const fm = isFenceStart(ln);
      if (fm) {
        const fence = fm[1];
        let j = i + 1;
        while (j < lines.length) {
          if (new RegExp("^\\s*" + fence).test(lines[j])) {
            j++;
            break;
          }
          j++;
        }
        i = pushBlock(i, j);
        continue;
      }

      // 2. Display math block $$...$$
      const trimmed = ln.trim();
      if (trimmed.startsWith("$$")) {
        if (trimmed.length > 2 && trimmed.endsWith("$$")) {
          i = pushBlock(i, i + 1);
          continue;
        }
        let j = i + 1;
        while (j < lines.length) {
          if (lines[j].trim().endsWith("$$")) {
            j++;
            break;
          }
          j++;
        }
        i = pushBlock(i, j);
        continue;
      }

      // 3. ATX Heading
      if (isHeadingLine(ln)) {
        i = pushBlock(i, i + 1);
        continue;
      }

      // 4. Blockquote
      if (isQuoteLine(ln)) {
        let j = i + 1;
        while (j < lines.length && lines[j].trim() !== "" && isQuoteLine(lines[j])) j++;
        i = pushBlock(i, j);
        continue;
      }

      // 5. List group (including indented continuations)
      if (isListLine(ln)) {
        let j = i + 1;
        while (
          j < lines.length &&
          lines[j].trim() !== "" &&
          (isListLine(lines[j]) || /^\s{2,}\S/.test(lines[j]))
        ) {
          j++;
        }
        i = pushBlock(i, j);
        continue;
      }

      // 6. Regular paragraph / table until blank line or block boundary
      let j = i + 1;
      while (j < lines.length && lines[j].trim() !== "") {
        const nxt = lines[j];
        if (isFenceStart(nxt) || nxt.trim().startsWith("$$") || isHeadingLine(nxt) || isListLine(nxt) || isQuoteLine(nxt)) {
          break;
        }
        j++;
      }
      i = pushBlock(i, j);
    }

    return blocks.length ? blocks : [{ text: "", sep: "" }];
  }

  function reconstructMarkdown(blocks) {
    return blocks.map((b) => b.text + b.sep).join("");
  }

  let focusModalCtx = null;
  let focusPrevTimer = null;
  let modalBound = false;
  let liveBlocks = [{ text: "", sep: "" }];
  let liveActiveIdx = -1;
  let liveComposing = false;

  function ensureModalDom() {
    let modal = document.getElementById("note-focus-modal");
    if (!modal) {
      modal = document.createElement("div");
      modal.id = "note-focus-modal";
      modal.className = "modal-backdrop hidden no-print";
      document.body.appendChild(modal);
    }
    if (!document.getElementById("note-focus-live")) {
      modal.innerHTML = `
        <div class="modal-dialog note-focus-dialog">
          <div class="note-focus-top">
            <div class="note-focus-info">
              <img id="note-focus-thumb" class="note-focus-thumb" src="" alt="">
              <div>
                <div><strong id="note-focus-qid"></strong> <span id="note-focus-meta" class="muted"></span></div>
                <div id="note-focus-tags" class="saved-chip-row"></div>
              </div>
            </div>
            <div class="note-focus-controls">
              <span class="note-mode-group" id="note-focus-modes">
                <button type="button" class="btn sm note-mode-btn" data-focus-mode="live">Live</button>
                <button type="button" class="btn sm note-mode-btn" data-focus-mode="split">Split</button>
                <button type="button" class="btn sm note-mode-btn" data-focus-mode="raw">Raw</button>
              </span>
            </div>
          </div>
          <div id="note-focus-panes" class="note-focus-panes" data-mode="live">
            <div id="note-focus-live" class="note-focus-live md-note"></div>
            <textarea id="note-focus-ta" class="note-focus-ta" placeholder="Write Markdown + $LaTeX$..."></textarea>
            <div id="note-focus-preview" class="md-note note-focus-preview"></div>
          </div>
          <div class="note-focus-footer">
            <span id="note-focus-counts" class="muted">0 words · 0 chars</span>
            <div class="btn-row">
              <button id="btn-note-focus-close" class="btn sm" type="button">Close</button>
              <button id="btn-note-focus-save" class="btn sm primary" type="button">Save (Ctrl+Enter)</button>
            </div>
          </div>
        </div>
      `;
    }

    if (!modalBound) {
      modalBound = true;
      document.querySelectorAll("#note-focus-modes .note-mode-btn").forEach((b) => {
        b.addEventListener("click", () => applyNoteFocusMode(b.dataset.focusMode));
      });
      document.getElementById("note-focus-ta")?.addEventListener("input", () => {
        updateNoteFocusCounts();
        const mode = document.getElementById("note-focus-panes")?.dataset.mode;
        if (mode === "split") {
          clearTimeout(focusPrevTimer);
          focusPrevTimer = setTimeout(syncNoteFocusPreview, 100);
        }
      });
      document.getElementById("note-focus-ta")?.addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && !e.isComposing) {
          e.preventDefault();
          saveNoteFocusModal();
        }
      });
      document.getElementById("note-focus-live")?.addEventListener("click", (e) => {
        if (e.target.id === "note-focus-live") {
          const lastIdx = liveBlocks.length - 1;
          if (lastIdx >= 0 && liveBlocks[lastIdx].text.trim() === "") {
            activateLiveBlock(lastIdx, "end");
          } else {
            if (lastIdx >= 0 && !liveBlocks[lastIdx].sep) liveBlocks[lastIdx].sep = "\n\n";
            liveBlocks.push({ text: "", sep: "" });
            syncRawFromLiveBlocks();
            activateLiveBlock(liveBlocks.length - 1, "start");
          }
        }
      });
      document.getElementById("btn-note-focus-close")?.addEventListener("click", () => closeNoteFocusModal(false));
      document.getElementById("btn-note-focus-save")?.addEventListener("click", saveNoteFocusModal);
      modal.addEventListener("click", (e) => {
        if (e.target.id === "note-focus-modal") closeNoteFocusModal(false);
      });
      document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
          const m = document.getElementById("note-focus-modal");
          if (m && !m.classList.contains("hidden")) {
            if (e.isComposing || liveComposing) {
              e.stopImmediatePropagation();
              return;
            }
            if (
              document.getElementById("note-focus-panes")?.dataset.mode === "live" &&
              liveActiveIdx >= 0
            ) {
              e.stopPropagation();
              liveActiveIdx = -1;
              renderLiveBlocks();
              return;
            }
            e.stopPropagation();
            closeNoteFocusModal(false);
          }
        }
      });
    }
    return modal;
  }

  function syncRawFromLiveBlocks() {
    const ta = document.getElementById("note-focus-ta");
    if (!ta) return;
    ta.value = reconstructMarkdown(liveBlocks);
    updateNoteFocusCounts();
  }

  function autoGrowBlockTa(el) {
    el.style.height = "auto";
    el.style.height = Math.max(36, el.scrollHeight) + "px";
  }

  function activateLiveBlock(idx, cursorPos = "end") {
    liveActiveIdx = Math.max(0, Math.min(liveBlocks.length - 1, idx));
    renderLiveBlocks(cursorPos);
  }

  function renderLiveBlocks(cursorPos = "end") {
    const liveEl = document.getElementById("note-focus-live");
    if (!liveEl) return;
    liveEl.innerHTML = "";

    liveBlocks.forEach((blk, idx) => {
      if (idx === liveActiveIdx) {
        const wrap = document.createElement("div");
        wrap.className = "lp-block lp-active";

        const bTa = document.createElement("textarea");
        bTa.className = "lp-ta";
        bTa.rows = 1;
        bTa.value = blk.text;
        bTa.placeholder = "Write Markdown or $LaTeX$...";

        const mathStrip = document.createElement("div");
        mathStrip.className = "lp-math-strip md-note hidden";
        let mathTimer = null;

        function syncMathStrip() {
          if (bTa.value.includes("$")) {
            const html = renderSavedNoteMarkdown(bTa.value);
            if (html) {
              mathStrip.innerHTML = html;
              mathStrip.classList.remove("hidden");
              return;
            }
          }
          mathStrip.classList.add("hidden");
          mathStrip.innerHTML = "";
        }

        bTa.addEventListener("compositionstart", () => { liveComposing = true; });
        bTa.addEventListener("compositionend", () => {
          liveComposing = false;
          blk.text = bTa.value;
          syncRawFromLiveBlocks();
          autoGrowBlockTa(bTa);
        });

        bTa.addEventListener("input", () => {
          blk.text = bTa.value;
          syncRawFromLiveBlocks();
          autoGrowBlockTa(bTa);
          clearTimeout(mathTimer);
          mathTimer = setTimeout(syncMathStrip, 80);
        });

        bTa.addEventListener("keydown", (e) => {
          if (e.isComposing || liveComposing) return;
          if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
            e.preventDefault();
            saveNoteFocusModal();
            return;
          }
          if (e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            liveActiveIdx = -1;
            renderLiveBlocks();
            return;
          }
          if (e.key === "ArrowUp" && bTa.selectionStart === 0 && bTa.selectionEnd === 0 && idx > 0) {
            e.preventDefault();
            activateLiveBlock(idx - 1, "end");
          } else if (
            e.key === "ArrowDown" &&
            bTa.selectionStart === bTa.value.length &&
            bTa.selectionEnd === bTa.value.length &&
            idx + 1 < liveBlocks.length
          ) {
            e.preventDefault();
            activateLiveBlock(idx + 1, "start");
          }
        });

        bTa.addEventListener("blur", () => {
          setTimeout(() => {
            if (!document.activeElement || !wrap.contains(document.activeElement)) {
              if (liveActiveIdx === idx) {
                liveActiveIdx = -1;
                renderLiveBlocks();
              }
            }
          }, 0);
        });

        wrap.append(bTa, mathStrip);
        liveEl.appendChild(wrap);
        autoGrowBlockTa(bTa);
        syncMathStrip();
        bTa.focus();
        const pos = cursorPos === "start" ? 0 : bTa.value.length;
        bTa.setSelectionRange(pos, pos);
      } else {
        const div = document.createElement("div");
        div.className = "lp-block";
        div.dataset.idx = String(idx);
        const rendered = renderSavedNoteMarkdown(blk.text);
        div.innerHTML = rendered || '<span class="muted">Click to edit...</span>';
        div.addEventListener("click", (e) => {
          if (e.target && e.target.closest && e.target.closest("a")) return;
          const sel = window.getSelection();
          if (sel && sel.toString().length > 0) return;
          activateLiveBlock(idx, "end");
        });
        liveEl.appendChild(div);
      }
    });
  }

  function syncNoteFocusPreview() {
    const ta = document.getElementById("note-focus-ta");
    const pv = document.getElementById("note-focus-preview");
    if (!ta || !pv) return;
    const html = renderSavedNoteMarkdown(ta.value);
    pv.innerHTML = html || '<span class="muted">Preview appears here...</span>';
  }

  function updateNoteFocusCounts() {
    const ta = document.getElementById("note-focus-ta");
    const el = document.getElementById("note-focus-counts");
    if (!ta || !el) return;
    const txt = ta.value;
    const words = txt.trim() ? txt.trim().split(/\s+/).length : 0;
    el.textContent = `${words} words · ${txt.length} chars`;
  }

  function applyNoteFocusMode(mode) {
    const panes = document.getElementById("note-focus-panes");
    const ta = document.getElementById("note-focus-ta");
    if (!panes || !ta) return;
    const m = ["live", "split", "raw"].includes(mode) ? mode : "live";
    localStorage.setItem("pr_note_focus_mode", m);
    panes.dataset.mode = m;
    document.querySelectorAll("#note-focus-modes .note-mode-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.focusMode === m);
    });
    if (m === "live") {
      liveBlocks = splitMarkdownBlocks(ta.value);
      liveActiveIdx = -1;
      renderLiveBlocks();
    } else if (m === "split") {
      syncNoteFocusPreview();
      ta.focus();
    } else {
      ta.focus();
    }
  }

  function openNoteFocusModal(itemInfo, draftText, onDone) {
    const modal = ensureModalDom();
    const ta = document.getElementById("note-focus-ta");
    if (!modal || !ta) return;

    focusModalCtx = {
      domain: itemInfo.domain,
      qid: itemInfo.qid,
      initialText: itemInfo.note ?? draftText ?? "",
      onDone,
      afterSave: itemInfo.afterSave || null,
    };

    document.getElementById("note-focus-qid").textContent = itemInfo.qid;
    document.getElementById("note-focus-meta").textContent =
      [itemInfo.domain, itemInfo.syllabus_primary].filter(Boolean).join(" · ");
    const thumb = document.getElementById("note-focus-thumb");
    if (thumb) {
      thumb.src = itemInfo.img_url || `/assets/${itemInfo.domain}/q_crops/${itemInfo.qid}.png`;
      thumb.onclick = () => {
        if (typeof itemInfo.onThumbClick === "function") {
          itemInfo.onThumbClick(itemInfo.qid, itemInfo.domain);
        } else {
          window.open(thumb.src, "_blank", "noopener,noreferrer");
        }
      };
    }
    const tagsEl = document.getElementById("note-focus-tags");
    if (tagsEl) {
      tagsEl.innerHTML = (itemInfo.tags || [])
        .map((t) => `<span class="tag-chip">${escapeHtmlText(t.name)}</span>`)
        .join("");
    }

    ta.value = draftText ?? "";
    updateNoteFocusCounts();
    modal.classList.remove("hidden");
    const stored = localStorage.getItem("pr_note_focus_mode") || "live";
    applyNoteFocusMode(stored);
  }

  function closeNoteFocusModal(force = false) {
    const modal = document.getElementById("note-focus-modal");
    const ta = document.getElementById("note-focus-ta");
    if (!modal || modal.classList.contains("hidden")) return false;
    if (!force && focusModalCtx && ta && ta.value !== focusModalCtx.initialText) {
      if (!confirm("Discard unsaved note changes?")) return true;
    }
    clearTimeout(focusPrevTimer);
    liveActiveIdx = -1;
    modal.classList.add("hidden");
    if (focusModalCtx && typeof focusModalCtx.onDone === "function" && ta) {
      focusModalCtx.onDone(ta.value, false);
    }
    focusModalCtx = null;
    return true;
  }

  async function saveNoteFocusModal() {
    const ta = document.getElementById("note-focus-ta");
    if (!focusModalCtx || !ta) return;
    const { domain, qid, onDone, afterSave } = focusModalCtx;
    const nextVal = ta.value;
    const r = await fetch(`/api/bookmarks/note?domain=${encodeURIComponent(domain)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ domain, qid, note: nextVal }),
    });
    if (!r.ok) return;
    const cb = onDone;
    const postCb = afterSave;
    focusModalCtx = null;
    liveActiveIdx = -1;
    document.getElementById("note-focus-modal")?.classList.add("hidden");
    if (typeof cb === "function") cb(nextVal, true);
    if (typeof postCb === "function") await postCb(nextVal, domain, qid);
  }

  window.PRNoteFocus = {
    escapeHtmlText,
    renderSavedNoteMarkdown,
    splitMarkdownBlocks,
    reconstructMarkdown,
    openNoteFocusModal,
    closeNoteFocusModal,
    EXPAND_SVG:
      '<svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6">' +
      '<path d="M10 2h4v4M14 2l-5 5M6 14H2v-4M2 14l5-5"/></svg>',
  };
})();
