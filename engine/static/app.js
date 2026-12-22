(() => {
  const state = {
    domain: "",
    domainMeta: {},
    cart: [], // [{id, syllabus, format, vec, choices_count, html}]
    practiceMode: false,
    customCssText: null,
    activeTab: "builder",
    topicCounts: {},
    totalQuestions: 0,
    bookmarks: {},
    bookmarkCount: 0,
    records: [],
    recordsFilter: "all",
  };

  function updateBookmarkCountUI() {
    const el = document.getElementById("bookmark-count");
    if (el) el.textContent = String(state.bookmarkCount);
  }

  async function loadBookmarks() {
    const res = await fetch(apiUrl("/api/bookmarks"));
    if (!res.ok) return;
    const data = await res.json();
    const map = {};
    (data.items || []).forEach((it) => { map[it.qid] = it.note || ""; });
    state.bookmarks = map;
    state.bookmarkCount = Number(data.count || 0);
    updateBookmarkCountUI();
  }

  function escapeHtmlText(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  const ICON_DETAIL =
    '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/></svg>';
  const ICON_BOOKMARK_OUTLINE =
    '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 4h12v17l-6-4-6 4V4z"/></svg>';
  const ICON_BOOKMARK_FILLED =
    '<svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 4h12v17l-6-4-6 4V4z"/></svg>';
  const ICON_REMOVE =
    '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>';
  const ICON_EDIT =
    '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4 12.5-12.5z"/></svg>';
  const ICON_CART_ADD =
    '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 2L3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4z"/><line x1="3" y1="6" x2="21" y2="6"/><line x1="12" y1="10" x2="12" y2="18"/><line x1="8" y1="14" x2="16" y2="14"/></svg>';
  const ICON_CART_ADDED =
    '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 2L3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4z"/><line x1="3" y1="6" x2="21" y2="6"/><polyline points="9 14 11 16 15 12"/></svg>';

  function isItemInCart(dom, qid) {
    const targetDom = dom || state.domain;
    return state.cart.some((x) => (x.domain || state.domain) === targetDom && x.id === qid);
  }

  function setCartIconBtn(btn, inCart) {
    if (!btn) return;
    const added = Boolean(inCart);
    btn.classList.toggle("in-cart", added);
    btn.innerHTML = added ? ICON_CART_ADDED : ICON_CART_ADD;
    btn.title = added ? "In Cart" : "Add to Cart";
    btn.setAttribute("aria-label", added ? "In Cart" : "Add to Cart");
    btn.setAttribute("aria-pressed", added ? "true" : "false");
  }

  function setBookmarkIconBtn(btn, isSaved) {
    if (!btn) return;
    const saved = Boolean(isSaved);
    btn.classList.toggle("saved", saved);
    btn.innerHTML = saved ? ICON_BOOKMARK_FILLED : ICON_BOOKMARK_OUTLINE;
    btn.title = saved ? "Saved" : "Save";
    btn.setAttribute("aria-label", saved ? "Saved" : "Save");
    btn.setAttribute("aria-pressed", saved ? "true" : "false");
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
    protectedText = protectedText.replace(/(^|[^\\])\$(?!\s)([^\n$]+?)(?<!\s)\$/g, (m, pre, body) => {
      return pre + saveMath(`$${body}$`);
    });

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
    renderMath(tmp);
    return tmp.innerHTML;
  }

  function createSavedNoteWidget(dom, qid, initialNote, onSaved, opts = {}) {
    let currentNote = initialNote || "";
    let editorMode = localStorage.getItem("pr_note_editor_mode") || "split";
    if (!["edit", "split", "preview"].includes(editorMode)) editorMode = "split";
    let prevTimer = null;
    const isCompact = Boolean(opts.compact);

    const wrap = document.createElement("div");
    wrap.className = "saved-note-box";

    const expandSvg =
      '<svg width="12" height="12" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6">' +
      '<path d="M10 2h4v4M14 2l-5 5M6 14H2v-4M2 14l5-5"/></svg>';

    const viewBox = document.createElement("div");
    viewBox.className = "saved-note-view";
    viewBox.title = "Click to edit note";
    const mdView = document.createElement("div");
    mdView.className = "md-note" + (isCompact ? " md-note-clamped" : "");
    viewBox.appendChild(mdView);

    if (isCompact) {
      const viewExpBtn = document.createElement("button");
      viewExpBtn.type = "button";
      viewExpBtn.className = "btn-expand-note-inline";
      viewExpBtn.title = "Expand editor";
      viewExpBtn.setAttribute("aria-label", "Expand note editor");
      viewExpBtn.innerHTML = expandSvg;
      viewExpBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        openNoteFocusModal(
          {
            domain: dom,
            qid,
            syllabus_primary: opts.syllabus_primary || "",
            img_url: opts.img_url || `/assets/${dom}/q_crops/${qid}.png`,
            tags: opts.getTags ? opts.getTags() : [],
            note: currentNote,
          },
          currentNote,
          (newText, didSave) => {
            ta.value = newText;
            if (didSave) {
              currentNote = newText;
              if (typeof onSaved === "function") onSaved(newText);
              setOpen(false);
            } else {
              syncView();
            }
          }
        );
      });
      viewBox.appendChild(viewExpBtn);
    }

    const editBox = document.createElement("div");
    editBox.className = (isCompact ? "saved-inline-edit" : "saved-note-edit") + " hidden";

    let ta;
    let prevBox = null;
    let panes = null;
    const modeBtns = {};

    let saveErrEl = null;
    let saveBtnRef = null;
    if (isCompact) {
      const taWrap = document.createElement("div");
      taWrap.className = "saved-inline-ta-wrap";
      ta = document.createElement("textarea");
      ta.className = "saved-inline-ta";
      ta.rows = 2;
      ta.placeholder = "Add note (Markdown + $LaTeX$)...";
      ta.value = currentNote;

      const expBtn = document.createElement("button");
      expBtn.type = "button";
      expBtn.className = "btn-expand-note";
      expBtn.title = "Expand editor";
      expBtn.setAttribute("aria-label", "Expand note editor");
      expBtn.innerHTML = expandSvg;
      expBtn.addEventListener("click", () => {
        openNoteFocusModal(
          {
            domain: dom,
            qid,
            syllabus_primary: opts.syllabus_primary || "",
            img_url: opts.img_url || `/assets/${dom}/q_crops/${qid}.png`,
            tags: opts.getTags ? opts.getTags() : [],
            note: ta.value,
          },
          ta.value,
          (newText, didSave) => {
            ta.value = newText;
            if (didSave) {
              currentNote = newText;
              if (typeof onSaved === "function") onSaved(newText);
              setOpen(false);
            } else {
              autoGrow();
            }
          }
        );
      });
      taWrap.append(ta, expBtn);

      const toolbar = document.createElement("div");
      toolbar.className = "saved-note-toolbar";
      const hint = document.createElement("span");
      hint.className = "muted";
      hint.style.fontSize = "11px";
      hint.textContent = "Markdown + $LaTeX$ · Ctrl+Enter to save";

      const rightBtns = document.createElement("span");
      rightBtns.className = "btn-row";
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn sm";
      cancelBtn.textContent = "Cancel";
      const saveBtn = document.createElement("button");
      saveBtn.type = "button";
      saveBtn.className = "btn sm primary";
      saveBtn.textContent = "Save";
      saveBtnRef = saveBtn;
      saveErrEl = document.createElement("span");
      saveErrEl.className = "note-save-error hidden";
      saveErrEl.style.cssText = "color:#b91c1c;font-size:11px;margin-right:6px;";
      rightBtns.append(saveErrEl, cancelBtn, saveBtn);
      toolbar.append(hint, rightBtns);
      editBox.append(taWrap, toolbar);

      cancelBtn.addEventListener("click", () => setOpen(false));
      saveBtn.addEventListener("click", commitSave);
    } else {
      panes = document.createElement("div");
      panes.className = "saved-note-panes";
      panes.dataset.mode = editorMode;

      ta = document.createElement("textarea");
      ta.className = "saved-note-textarea";
      ta.rows = 6;
      ta.placeholder = "Add note (Markdown + $LaTeX$)...";
      ta.value = currentNote;

      prevBox = document.createElement("div");
      prevBox.className = "md-note saved-note-preview";
      panes.append(ta, prevBox);

      const toolbar = document.createElement("div");
      toolbar.className = "saved-note-toolbar";
      const modeGroup = document.createElement("span");
      modeGroup.className = "note-mode-group";
      [
        ["edit", "Edit"],
        ["split", "Split"],
        ["preview", "Preview"],
      ].forEach(([mKey, mLabel]) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "btn sm note-mode-btn";
        b.dataset.noteMode = mKey;
        b.textContent = mLabel;
        b.addEventListener("click", () => applyEditorMode(mKey));
        modeBtns[mKey] = b;
        modeGroup.appendChild(b);
      });

      const rightBtns = document.createElement("span");
      rightBtns.className = "btn-row";
      const cancelBtn = document.createElement("button");
      cancelBtn.type = "button";
      cancelBtn.className = "btn sm";
      cancelBtn.textContent = "Cancel";
      const saveBtn = document.createElement("button");
      saveBtn.type = "button";
      saveBtn.className = "btn sm primary";
      saveBtn.textContent = "Save";
      saveBtnRef = saveBtn;
      saveErrEl = document.createElement("span");
      saveErrEl.className = "note-save-error hidden";
      saveErrEl.style.cssText = "color:#b91c1c;font-size:11px;margin-right:6px;";
      rightBtns.append(saveErrEl, cancelBtn, saveBtn);
      toolbar.append(modeGroup, rightBtns);
      editBox.append(panes, toolbar);

      cancelBtn.addEventListener("click", () => setOpen(false));
      saveBtn.addEventListener("click", commitSave);
    }

    function autoGrow() {
      if (!isCompact) return;
      ta.style.height = "auto";
      ta.style.height = Math.min(260, Math.max(54, ta.scrollHeight)) + "px";
    }

    function syncView() {
      const rendered = renderSavedNoteMarkdown(currentNote);
      mdView.innerHTML = rendered || '<span class="muted">No note</span>';
    }

    function syncPreview() {
      if (!prevBox) return;
      const html = renderSavedNoteMarkdown(ta.value);
      prevBox.innerHTML = html || '<span class="muted">Preview appears here...</span>';
    }

    function applyEditorMode(mode) {
      if (isCompact) return;
      editorMode = ["edit", "split", "preview"].includes(mode) ? mode : "split";
      localStorage.setItem("pr_note_editor_mode", editorMode);
      panes.dataset.mode = editorMode;
      Object.entries(modeBtns).forEach(([k, b]) => {
        b.classList.toggle("active", k === editorMode);
      });
      if (editorMode === "split" || editorMode === "preview") {
        syncPreview();
      }
      if (editorMode === "edit" || editorMode === "split") {
        ta.focus();
      }
    }

    function setOpen(editing) {
      viewBox.classList.toggle("hidden", editing);
      editBox.classList.toggle("hidden", !editing);
      if (editing) {
        ta.value = currentNote;
        if (isCompact) {
          autoGrow();
          ta.focus();
          ta.setSelectionRange(ta.value.length, ta.value.length);
        } else {
          const stored = localStorage.getItem("pr_note_editor_mode") || editorMode;
          applyEditorMode(stored);
          ta.setSelectionRange(ta.value.length, ta.value.length);
        }
      } else {
        clearTimeout(prevTimer);
        syncView();
      }
    }

    viewBox.addEventListener("click", (e) => {
      if (e.target && e.target.closest && e.target.closest("a")) return;
      const sel = window.getSelection();
      if (sel && sel.toString().length > 0) return;
      setOpen(true);
    });
    ta.addEventListener("input", () => {
      autoGrow();
      if (!isCompact && (editorMode === "split" || editorMode === "preview")) {
        clearTimeout(prevTimer);
        prevTimer = setTimeout(syncPreview, 100);
      }
    });

    async function commitSave() {
      const nextVal = String(ta.value || "").replace(/\r\n?/g, "\n");
      if (saveErrEl) {
        saveErrEl.textContent = "";
        saveErrEl.classList.add("hidden");
      }
      if (nextVal !== currentNote) {
        if (saveBtnRef) {
          saveBtnRef.disabled = true;
          saveBtnRef.textContent = "Saving...";
        }
        try {
          const r = await fetch(`/api/bookmarks/note?domain=${encodeURIComponent(dom)}`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ domain: dom, qid, note: nextVal }),
          });
          if (!r.ok) {
            const errData = await r.json().catch(() => ({}));
            throw new Error(errData.detail || `Save failed (HTTP ${r.status})`);
          }
          currentNote = nextVal;
          if (dom === state.domain) {
            state.bookmarks[qid] = nextVal;
          }
          if (typeof onSaved === "function") onSaved(nextVal);
        } catch (err) {
          if (saveErrEl) {
            saveErrEl.textContent = err && err.message ? err.message : "Save failed";
            saveErrEl.classList.remove("hidden");
          }
          return;
        } finally {
          if (saveBtnRef) {
            saveBtnRef.disabled = false;
            saveBtnRef.textContent = "Save";
          }
        }
      }
      setOpen(false);
    }

    ta.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
        e.preventDefault();
        commitSave();
      } else if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        setOpen(false);
      }
    });

    syncView();
    wrap.append(viewBox, editBox);
    return wrap;
  }

  function createBookmarkBar(qid, initialBookmarked = null, initialNote = null) {
    const isSaved = Object.prototype.hasOwnProperty.call(state.bookmarks, qid)
      ? true
      : Boolean(initialBookmarked);
    const noteVal = Object.prototype.hasOwnProperty.call(state.bookmarks, qid)
      ? state.bookmarks[qid]
      : (initialNote || "");

    const bar = document.createElement("div");
    bar.className = "bookmark-bar no-print";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn-bookmark btn-icon";
    setBookmarkIconBtn(btn, isSaved);

    const noteInp = document.createElement("input");
    noteInp.type = "text";
    noteInp.className = "bookmark-note" + (isSaved ? "" : " hidden");
    noteInp.placeholder = "Add note (Enter or blur to save)...";
    noteInp.value = noteVal;
    let lastSavedNote = noteVal;

    btn.addEventListener("click", async () => {
      const res = await fetch(apiUrl("/api/bookmarks/toggle"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ domain: state.domain, qid }),
      });
      if (!res.ok) return;
      const data = await res.json();
      state.bookmarkCount = Number(data.count || 0);
      if (data.bookmarked) {
        state.bookmarks[qid] = state.bookmarks[qid] || "";
        setBookmarkIconBtn(btn, true);
        noteInp.classList.remove("hidden");
      } else {
        delete state.bookmarks[qid];
        setBookmarkIconBtn(btn, false);
        noteInp.value = "";
        lastSavedNote = "";
        noteInp.classList.add("hidden");
      }
      updateBookmarkCountUI();
    });

    async function saveNote() {
      const val = noteInp.value;
      if (val === lastSavedNote) return;
      const res = await fetch(apiUrl("/api/bookmarks/note"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ domain: state.domain, qid, note: val }),
      });
      if (res.ok) {
        lastSavedNote = val;
        state.bookmarks[qid] = val;
      }
    }

    noteInp.addEventListener("blur", saveNote);
    noteInp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        saveNote();
        noteInp.blur();
      }
    });

    bar.append(btn, noteInp);
    return bar;
  }

  function apiUrl(path) {
    const sep = path.includes("?") ? "&" : "?";
    return `${path}${sep}domain=${encodeURIComponent(state.domain)}`;
  }

  let syncSeriesDropdown = () => {};
  let syncDomainControls = () => {};

  async function initDomains() {
    const res = await fetch("/api/domains");
    if (!res.ok) {
      await loadSyllabus();
      return;
    }
    const data = await res.json();
    const sel = document.getElementById("domain-select");
    sel.innerHTML = "";
    (data.items || []).forEach((it) => {
      state.domainMeta[it.id] = it;
      const opt = document.createElement("option");
      opt.value = it.id;
      opt.textContent = it.label || it.id;
      sel.appendChild(opt);
    });
    if (data.default) {
      state.domain = data.default;
      sel.value = state.domain;
    }
    function getSelectedSeriesList() {
      const listEl = document.getElementById("q-sources-list");
      if (!listEl) return null;
      const boxes = Array.from(listEl.querySelectorAll('input[type="checkbox"]'));
      if (!boxes.length) return null;
      const checked = boxes.filter((b) => b.checked).map((b) => b.value);
      if (checked.length === boxes.length) return null;
      return checked.length ? checked : ["__none__"];
    }
    function parseYearTokenSeriesOption(opt) {
      const text = String(opt?.label || opt?.key || "").trim();
      const m = text.match(/^(FM|MJ|ON)\s*(\d{4})$/i) || String(opt?.key || "").trim().match(/^(FM|MJ|ON)_?(\d{4})$/i);
      if (!m) return null;
      const code = m[1].toUpperCase();
      const year = Number(m[2]);
      const rank = code === "ON" ? 3 : code === "MJ" ? 2 : 1;
      return { year, code, rank };
    }
    function updateSourcesSummary() {
      const sumEl = document.getElementById("q-sources-summary");
      const listEl = document.getElementById("q-sources-list");
      if (!sumEl || !listEl) return;
      const boxes = Array.from(listEl.querySelectorAll('input[type="checkbox"]'));
      const total = boxes.length;
      if (!total) {
        sumEl.textContent = "Sources: None (0)";
        return;
      }
      const checked = boxes.filter((b) => b.checked);
      if (checked.length === total) {
        sumEl.textContent = `Sources: All (${total})`;
      } else if (checked.length === 0) {
        sumEl.textContent = "Sources: None (0)";
      } else if (checked.length <= 2) {
        const labels = checked.map((b) => b.dataset.label || b.value);
        sumEl.textContent = `Sources: ${labels.join(", ")}`;
      } else {
        sumEl.textContent = `Sources: ${checked.length} / ${total}`;
      }
    }
    function bindSourcesToolbar() {
      const allLink = document.getElementById("q-sources-all");
      const noneLink = document.getElementById("q-sources-none");
      if (allLink && !allLink.dataset.bound) {
        allLink.dataset.bound = "1";
        allLink.addEventListener("click", (e) => {
          e.preventDefault();
          const listEl = document.getElementById("q-sources-list");
          if (!listEl) return;
          listEl.querySelectorAll('input[type="checkbox"]').forEach((cb) => { cb.checked = true; });
          updateSourcesSummary();
          loadSyllabus();
        });
      }
      if (noneLink && !noneLink.dataset.bound) {
        noneLink.dataset.bound = "1";
        noneLink.addEventListener("click", (e) => {
          e.preventDefault();
          const listEl = document.getElementById("q-sources-list");
          if (!listEl) return;
          listEl.querySelectorAll('input[type="checkbox"]').forEach((cb) => { cb.checked = false; });
          updateSourcesSummary();
          loadSyllabus();
        });
      }
    }
    syncSeriesDropdown = function () {
      const wrap = document.getElementById("q-sources-wrap");
      const listEl = document.getElementById("q-sources-list");
      if (!wrap || !listEl) return;
      bindSourcesToolbar();
      const meta = state.domainMeta[state.domain] || {};
      const opts = meta.series_options && meta.series_options.length
        ? meta.series_options
        : (meta.series_values || []).map((v) => ({ key: v, label: v, count: null }));
      listEl.innerHTML = "";
      listEl.classList.remove("sources-list-grouped", "sources-list-grid");
      wrap.open = false;
      if (opts.length) {
        const makeChip = (opt) => {
          const lbl = document.createElement("label");
          lbl.className = "source-chip";
          const cb = document.createElement("input");
          cb.type = "checkbox";
          cb.value = opt.key;
          cb.dataset.label = opt.label;
          cb.checked = true;
          cb.addEventListener("change", () => {
            updateSourcesSummary();
            loadSyllabus();
          });
          const sp = document.createElement("span");
          sp.textContent = opt.count !== null && opt.count !== undefined ? `${opt.label} (${opt.count})` : opt.label;
          lbl.append(cb, sp);
          return lbl;
        };

        const parsed = opts.map((opt) => ({ opt, info: parseYearTokenSeriesOption(opt) }));
        const hasYearTokenCodes = parsed.length > 0 && parsed.every((x) => x.info !== null);
        if (hasYearTokenCodes) {
          listEl.classList.add("sources-list-grouped");
          parsed.sort((a, b) => (b.info.year - a.info.year) || (b.info.rank - a.info.rank));
          const byYear = new Map();
          parsed.forEach((x) => {
            if (!byYear.has(x.info.year)) byYear.set(x.info.year, []);
            byYear.get(x.info.year).push(x.opt);
          });
          byYear.forEach((yearOpts, year) => {
            const row = document.createElement("div");
            row.className = "sources-year-row";
            const yLbl = document.createElement("span");
            yLbl.className = "sources-year-label";
            yLbl.textContent = `${year}:`;
            const chips = document.createElement("div");
            chips.className = "sources-year-chips";
            yearOpts.forEach((opt) => chips.appendChild(makeChip(opt)));
            row.append(yLbl, chips);
            listEl.appendChild(row);
          });
        } else {
          listEl.classList.add("sources-list-grid");
          opts.forEach((opt) => listEl.appendChild(makeChip(opt)));
        }
        updateSourcesSummary();
        wrap.classList.remove("hidden");
      } else {
        updateSourcesSummary();
        wrap.classList.add("hidden");
      }
    }
    function syncDynamicFacets() {
      const primaryWrap = document.getElementById("primary-facets-wrap");
      const moreWrap = document.getElementById("dynamic-facets-wrap");
      if (primaryWrap) primaryWrap.innerHTML = "";
      if (moreWrap) moreWrap.innerHTML = "";
      const meta = state.domainMeta[state.domain] || {};
      const profile = meta.profile || {};
      const facets = Array.isArray(profile.facets) ? profile.facets : [];
      const skipKeys = new Set(["year", "format", "series", "source"]);
      facets.forEach((f) => {
        if (!f || !f.key || skipKeys.has(f.key)) return;
        const vals = Array.isArray(f.values) ? f.values : [];
        if (vals.length < 2) return;
        const target = f.placement === "primary" ? (primaryWrap || moreWrap) : moreWrap;
        if (!target) return;
        const lbl = document.createElement("label");
        lbl.textContent = f.label || f.key;
        const sel = document.createElement("select");
        sel.className = "dynamic-facet-select";
        sel.dataset.facetKey = f.key;
        sel.dataset.placement = f.placement === "primary" ? "primary" : "more";
        const anyOpt = document.createElement("option");
        anyOpt.value = "";
        anyOpt.textContent = "Any";
        sel.appendChild(anyOpt);
        vals.forEach((v) => {
          const o = document.createElement("option");
          o.value = String(v);
          const cnt = f.counts && f.counts[v] !== undefined ? ` (${f.counts[v]})` : "";
          o.textContent = `${v}${cnt}`;
          sel.appendChild(o);
        });
        sel.addEventListener("change", updateMoreFiltersSummary);
        lbl.appendChild(sel);
        target.appendChild(lbl);
      });
      updateMoreFiltersSummary();
    }
    function syncDomainOverlays() {
      const wrap = document.getElementById("q-overlays-wrap");
      const listEl = document.getElementById("q-overlays-list");
      if (!wrap || !listEl) return;
      listEl.innerHTML = "";
      const meta = state.domainMeta[state.domain] || {};
      const profile = meta.profile || {};
      const overlays = (Array.isArray(profile.overlays) ? profile.overlays : []).filter((ov) => ov && ov.available);
      if (!overlays.length) {
        wrap.classList.add("hidden");
        return;
      }
      overlays.forEach((ov) => {
        const lbl = document.createElement("label");
        lbl.className = "overlay-pill";
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.className = "overlay-cb";
        cb.value = ov.id;
        cb.addEventListener("change", () => {
          lbl.classList.toggle("active", cb.checked);
          loadSyllabus();
        });
        const sp = document.createElement("span");
        sp.textContent = `+ ${ov.label || ov.id}`;
        lbl.append(cb, sp);
        listEl.appendChild(lbl);
      });
      wrap.classList.remove("hidden");
    }
    function syncDomainPresets() {
      const wrap = document.getElementById("domain-presets-wrap");
      const meta = state.domainMeta[state.domain] || {};
      const profile = meta.profile || {};
      const presets = Array.isArray(profile.presets) ? profile.presets : [];
      if (wrap) {
        wrap.innerHTML = "";
        presets.forEach((pr) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "btn sm";
          btn.textContent = pr.label || `${pr.count || 10}Q`;
          if (pr.time_limit_min) btn.title = `${pr.count || 10} questions · ${pr.time_limit_min} min`;
          btn.addEventListener("click", () => {
            const cntEl = document.getElementById("q-count");
            if (cntEl && pr.count) cntEl.value = String(pr.count);
            const rndEl = document.getElementById("q-random");
            if (rndEl && pr.random !== undefined) rndEl.checked = Boolean(pr.random);
            const tlEl = document.getElementById("opt-time-limit");
            if (tlEl && pr.time_limit_min) tlEl.value = String(pr.time_limit_min);
            const autoEl = document.getElementById("opt-auto-submit");
            if (autoEl && pr.time_limit_min) autoEl.checked = true;
            runQuery(true);
          });
          wrap.appendChild(btn);
        });
      }
    }
    function syncExportCapabilities() {
      const meta = state.domainMeta[state.domain] || {};
      const profile = meta.profile || {};
      const caps = profile.capabilities || null;
      const appWrap = document.getElementById("opt-appendix-wrap");
      const appLbl = document.getElementById("opt-appendix-label");
      if (!appWrap || !appLbl) return;
      if (!caps) {
        appWrap.classList.remove("hidden");
        appLbl.textContent = "Key & ER";
        return;
      }
      const parts = [];
      if (caps.has_mcq_answer) parts.push("Key");
      if (caps.has_ms) parts.push("MS");
      if (caps.has_er) parts.push("ER");
      if (!parts.length) {
        appWrap.classList.add("hidden");
      } else {
        appWrap.classList.remove("hidden");
        appLbl.textContent = parts.join(" & ");
      }
    }
    syncDomainControls = function () {
      const meta = state.domainMeta[state.domain] || {};
      const profile = meta.profile || {};
      const controls = profile.controls || {};
      const isStructured = (meta.format_type || "mcq") === "structured";
      const skipSyl = Boolean(meta.skip_syllabus);

      document.getElementById("q-syllabus-wrap")?.classList.toggle("hidden", skipSyl);
      document.getElementById("structured-filters-wrap")?.classList.toggle("hidden", !(isStructured || controls.show_question_number));
      document.getElementById("q-primary-wrap")?.classList.toggle("hidden", isStructured);
      document.getElementById("q-format-wrap")?.classList.toggle("hidden", isStructured);
      syncDomainOverlays();
      syncDomainPresets();
      syncExportCapabilities();
      syncDynamicFacets();
      const addBtn = document.getElementById("btn-add-question");
      if (addBtn) {
        addBtn.classList.toggle("hidden", String(profile.effective_render_mode || "").toLowerCase() !== "markdown");
      }
      const tlInput = document.getElementById("opt-time-limit");
      if (tlInput) {
        tlInput.value = controls.default_time_limit_min != null ? String(controls.default_time_limit_min) : "";
      }

      const pSel = document.getElementById("q-paper");
      if (pSel) {
        pSel.innerHTML = '<option value="">All Papers</option>';
        (meta.papers || []).forEach((p) => {
          const o = document.createElement("option");
          o.value = p;
          o.textContent = `Paper ${p}`;
          pSel.appendChild(o);
        });
      }
      const qNumEl = document.getElementById("q-num");
      if (qNumEl && !isStructured) qNumEl.value = "";

      const modeSel = document.getElementById("q-mode");
      const modeWrap = document.getElementById("q-mode-wrap");
      if (modeSel) {
        const m1 = modeSel.querySelector('option[value="mode1"]');
        const m2 = modeSel.querySelector('option[value="mode2"]');
        const mPain = modeSel.querySelector('option[value="pain"]');
        const mPaper = modeSel.querySelector('option[value="paper"]');
        const isMarkdownOnly = String(profile.effective_render_mode || "").toLowerCase() === "markdown";
        if (m1) {
          m1.hidden = isStructured;
          m1.disabled = isStructured;
        }
        if (m2) {
          m2.hidden = isStructured;
          m2.disabled = isStructured;
        }
        if (mPain) {
          mPain.hidden = isStructured && skipSyl;
          mPain.disabled = isStructured && skipSyl;
        }
        if (mPaper) {
          mPaper.hidden = isMarkdownOnly && !(meta.papers && meta.papers.length);
          mPaper.disabled = isMarkdownOnly && !(meta.papers && meta.papers.length);
        }
        if (isStructured && (modeSel.value === "mode1" || modeSel.value === "mode2")) {
          modeSel.value = "filter";
        } else if (!isStructured && modeSel.value === "filter") {
          modeSel.value = "mode1";
        }
        const enabledModes = Array.from(modeSel.options).filter((o) => !o.disabled && !o.hidden);
        if (modeWrap) modeWrap.classList.toggle("hidden", enabledModes.length <= 1);
      }
      syncSeriesDropdown();
      syncModeControls();
      updateMoreFiltersSummary();
    }
    syncDomainControls();
    const cssLink = document.getElementById("exam-style-link");
    if (cssLink) cssLink.href = apiUrl("/exam_style.css");

    sel.addEventListener("change", async () => {
      state.domain = sel.value;
      state.practiceMode = false;
      syncDomainControls();
      document.getElementById("practice-banner").classList.add("hidden");
      document.getElementById("grade-summary").classList.add("hidden");
      document.getElementById("locate-results").innerHTML = "";
      document.getElementById("query-status").textContent = "";
      if (cssLink) cssLink.href = apiUrl("/exam_style.css");
      await loadSyllabus();
      await loadBookmarks();
      if (document.getElementById("q-mode")?.value === "paper") {
        await loadPapers();
      }
      if (state.activeTab === "pain") {
        loadPainField();
      }
    });
    await loadSyllabus();
    await loadBookmarks();
    refreshSavedBankCount();
  }

  function renderMath(el) {
    if (typeof renderMathInElement === "function") {
      renderMathInElement(el, {
        delimiters: [
          { left: "$$", right: "$$", display: true },
          { left: "$", right: "$", display: false },
        ],
        throwOnError: false,
      });
    }
  }

  // === Tabs ===
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      switchTab(btn.dataset.tab);
    });
  });

  function switchTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabName}`);
    });
    if (tabName === "pain") {
      loadPainField();
    } else if (tabName === "saved") {
      loadSavedBank();
    }
  }

  // === Load Syllabus Dropdown ===
  function updateSyllabusCountLabel() {
    const sel = document.getElementById("q-syllabus");
    const status = document.getElementById("syllabus-count-status");
    if (!sel || !status) return;
    const val = sel.value;
    const cnt = val === "__unclassified__"
      ? (state.unclassifiedCount ?? 0)
      : (val ? (state.topicCounts[val] ?? 0) : state.totalQuestions);
    const unseen = val === "__unclassified__"
      ? (state.unseenUnclassified ?? cnt)
      : (val ? (state.unseenCounts?.[val] ?? cnt) : (state.totalUnseen ?? cnt));
    status.textContent = `${cnt} avail · ${unseen} unseen`;
  }

  let sylEventsBound = false;
  function getSelectedOverlayIds() {
    const boxes = Array.from(document.querySelectorAll("#q-overlays-list input.overlay-cb:checked"));
    return boxes.length ? boxes.map((b) => b.value) : null;
  }

  let syllabusReqSeq = 0;
  async function loadSyllabus() {
    const reqSeq = ++syllabusReqSeq;
    const reqDomain = state.domain;
    const sel = document.getElementById("q-syllabus");
    const prevVal = sel ? sel.value : "";
    const serList = (() => {
      const listEl = document.getElementById("q-sources-list");
      if (!listEl) return null;
      const boxes = Array.from(listEl.querySelectorAll('input[type="checkbox"]'));
      if (!boxes.length) return null;
      const checked = boxes.filter((b) => b.checked).map((b) => b.value);
      if (checked.length === boxes.length) return null;
      return checked.length ? checked.join(",") : "__none__";
    })();
    const ovIds = getSelectedOverlayIds();
    const ovParam = ovIds ? ovIds.join(",") : null;
    const sylBase = ovParam
      ? apiUrl(`/api/syllabus?overlays=${encodeURIComponent(ovParam)}`)
      : apiUrl("/api/syllabus");
    const cntQuery = [];
    if (serList) cntQuery.push(`series=${encodeURIComponent(serList)}`);
    if (ovParam) cntQuery.push(`overlays=${encodeURIComponent(ovParam)}`);
    const cntUrl = cntQuery.length
      ? apiUrl(`/api/topic_counts?${cntQuery.join("&")}`)
      : apiUrl("/api/topic_counts");
    const [sylRes, cntRes] = await Promise.all([
      fetch(sylBase),
      fetch(cntUrl),
    ]);
    if (reqSeq !== syllabusReqSeq || reqDomain !== state.domain) return;
    if (!sylRes.ok) return;
    const data = await sylRes.json();
    if (reqSeq !== syllabusReqSeq || reqDomain !== state.domain) return;
    if (cntRes.ok) {
      const cntData = await cntRes.json();
      state.topicCounts = cntData.counts || {};
      state.unseenCounts = cntData.unseen_counts || {};
      state.totalQuestions = cntData.total || 0;
      state.totalUnseen = cntData.total_unseen ?? state.totalQuestions;
      state.unclassifiedCount = cntData.unclassified ?? 0;
      state.unseenUnclassified = cntData.unseen_unclassified ?? state.unclassifiedCount;
    }
    sel.innerHTML = "";
    const allOpt = document.createElement("option");
    allOpt.value = "";
    allOpt.title = `${state.totalQuestions} questions available`;
    allOpt.textContent = `All Topics (${state.totalQuestions})`;
    sel.appendChild(allOpt);
    if ((state.unclassifiedCount ?? 0) > 0) {
      const uncOpt = document.createElement("option");
      uncOpt.value = "__unclassified__";
      uncOpt.title = `${state.unclassifiedCount} unclassified questions`;
      uncOpt.textContent = `Unclassified (${state.unclassifiedCount})`;
      sel.appendChild(uncOpt);
    }
    (data.topics || []).forEach((t) => {
      const cntT = state.topicCounts[t.id] ?? 0;
      const optT = document.createElement("option");
      optT.value = t.id;
      optT.title = `${cntT} questions available`;
      optT.textContent = `${t.id}. ${t.title} (${cntT})`;
      sel.appendChild(optT);
      (t.subtopics || []).forEach((s) => {
        const cntS = state.topicCounts[s.id] ?? 0;
        const optS = document.createElement("option");
        optS.value = s.id;
        optS.title = s.description ? `${cntS} questions — ${s.description}` : `${cntS} questions available`;
        optS.textContent = `  ${s.id} ${s.title} (${cntS})`;
        sel.appendChild(optS);
      });
    });
      if (prevVal) sel.value = prevVal;
      updateSyllabusCountLabel();
    if (!sylEventsBound) {
      sel.addEventListener("change", updateSyllabusCountLabel);
      window.addEventListener("focus", () => {
        loadSyllabus();
        if (state.activeTab === "pain") loadPainField();
      });
      sel.addEventListener("mouseover", updateSyllabusCountLabel);
      sel.addEventListener("focus", updateSyllabusCountLabel);
      sylEventsBound = true;
    }
    updateSyllabusCountLabel();
  }

  // === Cart & Preview ===
  function renderCart() {
    document.getElementById("cart-count").textContent = String(state.cart.length);
    const ul = document.getElementById("cart-list");
    ul.innerHTML = "";
    state.cart.forEach((item, idx) => {
      const li = document.createElement("li");
      li.className = "cart-item";
      const label = document.createElement("span");
      label.textContent = `${idx + 1}. ${item.id}`;
      if (item.domain) {
        const dtag = document.createElement("span");
        dtag.className = "dom-tag";
        dtag.textContent = item.domain;
        label.appendChild(dtag);
      }
      if (item.out_of_spec) {
        const ext = document.createElement("span");
        ext.className = "ext-badge";
        ext.textContent = "EXT";
        label.appendChild(ext);
      }
      const actions = document.createElement("div");
      actions.className = "cart-actions";

      const up = document.createElement("button");
      up.className = "btn sm";
      up.textContent = "Up";
      up.onclick = () => moveCart(idx, -1);

      const dn = document.createElement("button");
      dn.className = "btn sm";
      dn.textContent = "Dn";
      dn.onclick = () => moveCart(idx, 1);

      const rm = document.createElement("button");
      rm.className = "btn sm";
      rm.textContent = "X";
      rm.onclick = () => {
        state.cart.splice(idx, 1);
        renderCart();
      };

      actions.append(up, dn, rm);
      li.append(label, actions);
      ul.appendChild(li);
    });

    const preview = document.getElementById("cart-preview");
    if (!state.cart.length) {
      preview.innerHTML =
        '<p class="empty-hint">Query questions or load from Screenshot Locate to populate the paper cart.</p>';
      return;
    }

    preview.innerHTML = "";
    state.cart.forEach((item, idx) => {
      const card = document.createElement("div");
      card.className = "question-card";
      card.innerHTML = item.html;
      const qnum = card.querySelector(".qnum");
      if (qnum) qnum.textContent = String(idx + 1);
      const itemDom = item.domain || state.domain;
      const isSaved = Object.prototype.hasOwnProperty.call(state.bookmarks, item.id)
        ? true
        : Boolean(item.bookmarked);

      const headBar = document.createElement("div");
      headBar.className = "preview-card-head no-print";
      const metaLeft = document.createElement("div");
      metaLeft.className = "preview-card-meta";
      metaLeft.innerHTML = `<code>${item.id}</code><span class="dom-tag">${itemDom}</span>`;
      if (item.attempts > 0) {
        const tag = document.createElement("span");
        tag.className = "attempt-tag" + (item.last_correct === false ? " wrong" : "");
        tag.textContent = item.last_correct === false ? "Wrong" : "Done";
        metaLeft.appendChild(tag);
      }
      if (item.out_of_spec) {
        const ext = document.createElement("span");
        ext.className = "ext-badge";
        ext.textContent = "EXT";
        metaLeft.appendChild(ext);
      }

      const actBar = document.createElement("div");
      actBar.className = "preview-card-actions";

      const detBtn = document.createElement("button");
      detBtn.type = "button";
      detBtn.className = "btn sm btn-icon";
      detBtn.innerHTML = ICON_DETAIL;
      detBtn.title = "Detail";
      detBtn.setAttribute("aria-label", "Detail");
      detBtn.onclick = () => openQuestionDetail(item.id, itemDom);

      const saveBtn = document.createElement("button");
      saveBtn.type = "button";
      saveBtn.className = "btn-bookmark btn-icon";
      setBookmarkIconBtn(saveBtn, isSaved);
      saveBtn.onclick = async () => {
        const res = await fetch(`/api/bookmarks/toggle?domain=${encodeURIComponent(itemDom)}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ domain: itemDom, qid: item.id }),
        });
        if (!res.ok) return;
        const d = await res.json();
        item.bookmarked = Boolean(d.bookmarked);
        if (itemDom === state.domain) {
          state.bookmarkCount = Number(d.count || 0);
          if (d.bookmarked) state.bookmarks[item.id] = state.bookmarks[item.id] || "";
          else delete state.bookmarks[item.id];
          updateBookmarkCountUI();
        }
        setBookmarkIconBtn(saveBtn, item.bookmarked);
        refreshSavedBankCount();
      };

      const rmCardBtn = document.createElement("button");
      rmCardBtn.type = "button";
      rmCardBtn.className = "btn sm btn-icon btn-rm-icon";
      rmCardBtn.innerHTML = ICON_REMOVE;
      rmCardBtn.title = "Remove";
      rmCardBtn.setAttribute("aria-label", "Remove");
      rmCardBtn.onclick = () => {
        state.cart.splice(idx, 1);
        renderCart();
      };

      actBar.append(detBtn, saveBtn, rmCardBtn);
      headBar.append(metaLeft, actBar);
      card.prepend(headBar);

      if (state.practiceMode) {
        const bar = document.createElement("div");
        bar.className = "practice-bar no-print";
        const nChoices = Math.min(8, Math.max(4, Number(item.choices_count) || 4));
        const opts = ["A", "B", "C", "D", "E", "F", "G", "H"].slice(0, nChoices);
        bar.innerHTML = `<strong>Your answer:</strong>` + opts
          .map(
            (L) =>
              `<label><input type="radio" name="ans_${item.id}" value="${L}"> ${L}</label>`
          )
          .join("");
        card.appendChild(bar);

        const gradeSlot = document.createElement("div");
        gradeSlot.id = `grade_${item.id}`;
        card.appendChild(gradeSlot);
      }

      preview.appendChild(card);
    });
    renderMath(preview);
  }

  function moveCart(idx, delta) {
    const nxt = idx + delta;
    if (nxt < 0 || nxt >= state.cart.length) return;
    const tmp = state.cart[idx];
    state.cart[idx] = state.cart[nxt];
    state.cart[nxt] = tmp;
    renderCart();
  }

  function addQuestionsToCart(items) {
    const existing = new Set(state.cart.map((x) => x.id));
    let added = 0;
    items.forEach((it) => {
      if (!existing.has(it.id)) {
        existing.add(it.id);
        state.cart.push(it);
        added += 1;
      }
    });
    renderCart();
    return added;
  }

  let domainPapersList = [];
  let selectedPaperId = "";
  let selectedPaperYear = "all";

  function renderPaperYearPills() {
    const pillsEl = document.getElementById("paper-year-pills");
    if (!pillsEl) return;
    pillsEl.innerHTML = "";
    const years = Array.from(new Set(domainPapersList.map((p) => p.year).filter(Boolean)));
    const allYears = ["all", ...years];
    allYears.forEach((yr) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "paper-pill" + (selectedPaperYear === yr ? " active" : "");
      btn.textContent = yr === "all" ? "All" : yr;
      btn.addEventListener("click", () => {
        selectedPaperYear = yr;
        renderPaperYearPills();
        renderPaperList();
      });
      pillsEl.appendChild(btn);
    });
  }

  function renderPaperList() {
    const listEl = document.getElementById("paper-list");
    const filt = (document.getElementById("paper-search")?.value || "").trim().toLowerCase();
    if (!listEl) return;
    listEl.innerHTML = "";
    const filtered = domainPapersList.filter((p) => {
      if (selectedPaperYear !== "all" && p.year !== selectedPaperYear) return false;
      if (filt && !p.paper_id.toLowerCase().includes(filt)) return false;
      return true;
    });
    if (!filtered.length) {
      selectedPaperId = "";
      listEl.innerHTML = '<div class="paper-empty">No matching papers.</div>';
      return;
    }
    if (!filtered.some((p) => p.paper_id === selectedPaperId)) {
      selectedPaperId = filtered[0].paper_id;
    }
    filtered.forEach((p) => {
      const row = document.createElement("div");
      row.className = "paper-row" + (p.paper_id === selectedPaperId ? " active" : "");
      const left = document.createElement("span");
      left.textContent = p.paper_id;
      const right = document.createElement("span");
      right.className = "paper-meta";
      right.textContent = `${p.count} Qs (${p.unseen_count} unseen)`;
      row.append(left, right);
      row.addEventListener("click", () => {
        selectedPaperId = p.paper_id;
        renderPaperList();
      });
      row.addEventListener("dblclick", () => {
        selectedPaperId = p.paper_id;
        renderPaperList();
        runQuery(true);
      });
      listEl.appendChild(row);
    });
  }

  async function loadPapers() {
    const listEl = document.getElementById("paper-list");
    if (listEl) listEl.innerHTML = '<div class="paper-empty">Loading papers...</div>';
    try {
      const res = await fetch(apiUrl("/api/papers"));
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        if (listEl) listEl.innerHTML = `<div class="paper-empty">Error: ${err.detail || res.status}</div>`;
        return;
      }
      const d = await res.json();
      domainPapersList = d.papers || [];
      selectedPaperYear = "all";
      selectedPaperId = domainPapersList.length ? domainPapersList[0].paper_id : "";
      renderPaperYearPills();
      renderPaperList();
    } catch (e) {
      if (listEl) listEl.innerHTML = `<div class="paper-empty">Failed to load papers: ${e.message || e}</div>`;
    }
  }

  function syncModeControls() {
    const modeVal = document.getElementById("q-mode")?.value || "mode1";
    const isPaper = modeVal === "paper";
    document.getElementById("paper-mode-controls")?.classList.toggle("hidden", !isPaper);
    document.getElementById("standard-query-controls")?.classList.toggle("hidden", isPaper);
    document.getElementById("q-seed-wrap")?.classList.toggle("hidden", modeVal !== "mode2");
    const btn = document.getElementById("btn-query");
    if (btn) btn.textContent = isPaper ? "Load Paper to Cart" : "Query & Add to Cart";
    if (isPaper) loadPapers();
  }

  function updateMoreFiltersSummary() {
    const sum = document.getElementById("more-filters-summary");
    if (!sum) return;
    let active = 0;
    if (document.getElementById("q-paper")?.value) active++;
    if (document.getElementById("q-num")?.value.trim()) active++;
    if (document.getElementById("q-primary-only")?.checked) active++;
    if (document.getElementById("q-bookmarked-only")?.checked) active++;
    if (document.getElementById("q-year")?.value.trim()) active++;
    if (document.getElementById("q-format")?.value) active++;
    document.querySelectorAll('.dynamic-facet-select[data-placement="more"]').forEach((sel) => {
      if (sel.value) active++;
    });
    sum.textContent = active > 0 ? `Filters (${active})` : "Filters";
  }

  document.getElementById("btn-rescan-domains")?.addEventListener("click", async () => {
    const btn = document.getElementById("btn-rescan-domains");
    const stEl = document.getElementById("rescan-status");
    if (btn) {
      btn.disabled = true;
      btn.classList.add("is-spinning");
    }
    if (stEl) stEl.textContent = "Scanning...";
    try {
      const res = await fetch("/api/domains/rescan", { method: "POST" });
      const data = await res.json();
      if (!res.ok) {
        if (stEl) stEl.textContent = `Err ${res.status}`;
        return;
      }
      const sel = document.getElementById("domain-select");
      const prev = state.domain;
      state.domainMeta = {};
      if (sel) sel.innerHTML = "";
      (data.items || []).forEach((it) => {
        state.domainMeta[it.id] = it;
        if (sel) {
          const o = document.createElement("option");
          o.value = it.id;
          o.textContent = (it.profile && it.profile.display_name && it.profile.display_name !== it.id)
            ? `${it.id} — ${it.profile.display_name}`
            : (it.label || it.id);
          sel.appendChild(o);
        }
      });
      if (sel && state.domainMeta[prev]) {
        sel.value = prev;
      } else if (sel && data.default) {
        state.domain = data.default;
        sel.value = data.default;
      }
      syncSeriesDropdown();
      syncDomainControls();
      const refCnt = (data.refreshed || []).length;
      const totCnt = (data.domains || []).length;
      if (stEl) {
        stEl.textContent = refCnt > 0 ? `${totCnt} ready (+${refCnt})` : `${totCnt} domains ready`;
        setTimeout(() => { if (stEl.textContent.includes("ready")) stEl.textContent = ""; }, 4000);
      }
    } catch (err) {
      console.error("Rescan domains failed:", err);
      if (stEl) {
        const msg = err && err.message ? err.message : String(err);
        stEl.textContent = `Rescan failed: ${msg}`;
      }
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.classList.remove("is-spinning");
      }
    }
  });

  ["q-paper", "q-num", "q-primary-only", "q-bookmarked-only", "q-year", "q-format"].forEach((fid) => {
    const el = document.getElementById(fid);
    if (el) {
      el.addEventListener("change", updateMoreFiltersSummary);
      el.addEventListener("input", updateMoreFiltersSummary);
    }
  });

  document.getElementById("q-mode")?.addEventListener("change", syncModeControls);
  document.getElementById("paper-search")?.addEventListener("input", renderPaperList);

  function getSelectedDynamicFacets() {
    const out = {};
    document.querySelectorAll(".dynamic-facet-select").forEach((sel) => {
      const k = sel.dataset.facetKey;
      const v = sel.value;
      if (k && v) out[k] = v;
    });
    return Object.keys(out).length ? out : null;
  }

  // === Query ===
  async function runQuery(replaceCart = false) {
    const status = document.getElementById("query-status");
    status.textContent = "Querying...";
    try {
      const modeVal = document.getElementById("q-mode").value;
      const payload = {
        domain: state.domain,
        mode: modeVal,
        paper_id: modeVal === "paper" ? (selectedPaperId || null) : null,
        seed: document.getElementById("q-seed").value.trim() || null,
        syllabus: document.getElementById("q-syllabus").value || null,
        primary_only: document.getElementById("q-primary-only").checked,
        bookmarked_only: document.getElementById("q-bookmarked-only").checked,
        attempt_filter: document.getElementById("q-attempt-filter")?.value || "unseen_first",
        overlays: getSelectedOverlayIds(),
        sort: document.getElementById("q-random")?.checked ? "random" : "default",
        count: Number(document.getElementById("q-count").value) || 10,
        format: document.getElementById("q-format").value || null,
        year: document.getElementById("q-year").value.trim() || null,
        series: (() => {
          const listEl = document.getElementById("q-sources-list");
          if (!listEl) return null;
          const boxes = Array.from(listEl.querySelectorAll('input[type="checkbox"]'));
          if (!boxes.length) return null;
          const checked = boxes.filter((b) => b.checked).map((b) => b.value);
          if (checked.length === boxes.length) return null;
          return checked.length ? checked : ["__none__"];
        })(),
        paper: document.getElementById("q-paper")?.value || null,
        q_num: document.getElementById("q-num")?.value ? Number(document.getElementById("q-num").value) : null,
        facets: getSelectedDynamicFacets(),
      };

      const res = await fetch(apiUrl("/api/query"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) {
        status.textContent = `Error: ${data.detail || res.status}`;
        return;
      }
      if (replaceCart || modeVal === "paper") state.cart = [];
      const added = addQuestionsToCart(data.results || []);
      status.textContent = `Returned ${(data.results || []).length}, added ${added} to cart.`;
    } catch (err) {
      status.textContent = `Error: ${err && err.message ? err.message : String(err)}`;
    }
  }

  document.getElementById("btn-query").addEventListener("click", () => runQuery(false));
  document.getElementById("btn-clear-cart").addEventListener("click", () => {
    state.cart = [];
    document.getElementById("grade-summary").classList.add("hidden");
    renderCart();
  });

  function openPlaceholderWindow(title, msg, asPopup = false) {
    const features = asPopup
      ? "popup=yes,width=1280,height=860,menubar=no,toolbar=no,location=yes,resizable=yes,scrollbars=yes"
      : "";
    const win = asPopup
      ? window.open("about:blank", "_blank", features)
      : window.open("about:blank", "_blank");
    if (win) {
      try {
        win.document.open();
        win.document.write(
          `<!DOCTYPE html><html><head><meta charset="utf-8"><title>${escapeHtmlText(title)}</title>` +
          `<style>body{font-family:Arial,sans-serif;padding:32px;color:#333;background:#fafafa;}</style>` +
          `</head><body><p>${escapeHtmlText(msg)}</p></body></html>`
        );
        win.document.close();
      } catch (_) {}
    }
    return win;
  }

  function closePlaceholderWindow(win) {
    try {
      if (win && !win.closed) win.close();
    } catch (_) {}
  }

  function renderFallbackLink(statusEl, label, url, downloadName = null) {
    if (!statusEl) return;
    statusEl.innerHTML = "";
    const a = document.createElement("a");
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener";
    if (downloadName) a.download = downloadName;
    a.textContent = label;
    a.style.textDecoration = "underline";
    statusEl.appendChild(a);
  }

  // === Export PDF ===
  document.getElementById("btn-export-pdf").addEventListener("click", async () => {
    const status = document.getElementById("export-status");
    if (!state.cart.length) {
      status.textContent = "Cart is empty.";
      return;
    }
    const win = openPlaceholderWindow("Exporting PDF...", "Preparing your PDF export...");
    status.textContent = "Rendering A4 PDF via Playwright...";
    try {
      const res = await fetch(apiUrl("/api/export_pdf"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          domain: state.domain,
          ids: state.cart.map((x) => x.id),
          items: state.cart.map((x) => ({ domain: x.domain || state.domain, qid: x.id })),
          include_appendix: document.getElementById("opt-appendix").checked,
          include_notes: Boolean(document.getElementById("opt-notes-appendix")?.checked),
          custom_css: state.customCssText,
        }),
      });

      if (res.status === 503) {
        const fb = await res.json();
        status.textContent = "Playwright unavailable; opening printable HTML fallback.";
        if (win && !win.closed) {
          win.location.href = fb.html_url;
        } else {
          renderFallbackLink(status, "Open PDF Fallback", fb.html_url);
        }
        return;
      }
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        closePlaceholderWindow(win);
        status.textContent = `Export failed: ${err.detail || res.status}`;
        return;
      }

      const blob = await res.blob();
      const cd = res.headers.get("Content-Disposition") || "";
      const m = cd.match(/filename="?([^"]+)"?/);
      const fname = m ? m[1] : "paperreckoner_set.pdf";
      const url = URL.createObjectURL(blob);
      if (win && !win.closed) {
        win.location.href = url;
        status.textContent = `Exported ${fname} (${Math.round(blob.size / 1024)} KB).`;
      } else {
        renderFallbackLink(status, `Open PDF (${fname})`, url, fname);
      }
    } catch (err) {
      closePlaceholderWindow(win);
      status.textContent = `Export failed: ${err && err.message ? err.message : String(err)}`;
    }
  });

  // === Practice Online ===
  async function launchCartWindow(routePath, windowPrefix) {
    const status = document.getElementById("export-status");
    const cart = state.cart || [];
    if (!cart.length) {
      if (status) status.textContent = "Query or build a question set first.";
      return;
    }
    const isPresent = routePath === "/present";
    const fallbackLabel = isPresent ? "Open Presentation" : "Open Practice";
    const win = openPlaceholderWindow(
      isPresent ? "Presentation Mode" : "Practice Mode",
      "Preparing your set...",
      true
    );
    const dom = state.domain || document.getElementById("domain-select")?.value || "";
    const items = cart.map((q) => ({
      domain: q.domain || dom,
      qid: q.id,
      choices_count: Number(q.choices_count) || 4,
      out_of_spec: Boolean(q.out_of_spec),
    }));
    const qids = items.map((x) => x.qid);
    const choicesMap = {};
    const extMap = {};
    items.forEach((it) => {
      choicesMap[it.qid] = it.choices_count;
      if (it.out_of_spec) extMap[it.qid] = true;
    });
    const timeLimitMin = Math.max(0, Math.floor(Number(document.getElementById("opt-time-limit")?.value || 0)));
    const autoSubmit = Boolean(document.getElementById("opt-auto-submit")?.checked);
    let sid = "pr_" + Date.now();
    let sessionItems = items;
    let sessionChoicesMap = choicesMap;
    let sessionExtMap = extMap;
    try {
      const sres = await fetch("/api/practice/session", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ domain: dom, qids, items, choicesMap, extMap, time_limit_min: timeLimitMin, auto_submit: autoSubmit }),
      });
      if (!sres.ok) {
        const errData = await sres.json().catch(() => ({}));
        closePlaceholderWindow(win);
        if (status) status.textContent = `Launch failed: ${errData.detail || sres.status}`;
        return;
      }
      const sdata = await sres.json();
      sid = sdata.sid || sid;
      if (Array.isArray(sdata.items) && sdata.items.length) {
        sessionItems = sdata.items;
      }
      if (sdata.choicesMap) sessionChoicesMap = sdata.choicesMap;
      if (sdata.extMap) sessionExtMap = sdata.extMap;
    } catch (err) {
      closePlaceholderWindow(win);
      if (status) status.textContent = `Launch failed: ${err && err.message ? err.message : String(err)}`;
      return;
    }
    const payload = JSON.stringify({
      domain: dom, qids, items: sessionItems, choicesMap: sessionChoicesMap, extMap: sessionExtMap,
      time_limit_min: timeLimitMin, auto_submit: autoSubmit,
      created_at: new Date().toISOString(),
    });
    localStorage.setItem("paper_reckoner_session_" + sid, payload);
    const extraQ = routePath === "/practice" && timeLimitMin > 0
      ? `&t=${timeLimitMin}&auto=${autoSubmit ? 1 : 0}`
      : "";
    const url = `${routePath}?sid=${encodeURIComponent(sid)}${extraQ}`;
    if (win && !win.closed) {
      try { win.name = windowPrefix + sid; } catch (_) {}
      win.location.href = url;
    } else {
      renderFallbackLink(status, fallbackLabel, url);
    }
  }

  document.getElementById("btn-toggle-practice").addEventListener("click", () => {
    launchCartWindow("/practice", "PaperReckonerPractice_");
  });

  document.getElementById("btn-present-mode")?.addEventListener("click", () => {
    launchCartWindow("/present", "PaperReckonerPresent_");
  });

  document.getElementById("btn-submit-practice").addEventListener("click", async () => {
    if (!state.cart.length) return;
    const answers = {};
    const item_domains = {};
    state.cart.forEach((item) => {
      const checked = document.querySelector(`input[name="ans_${item.id}"]:checked`);
      answers[item.id] = checked ? checked.value : "";
      item_domains[item.id] = item.domain || state.domain;
    });
    const res = await fetch(apiUrl("/api/grade"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ domain: state.domain, answers, item_domains }),
    });
    const data = await res.json();
    const summary = document.getElementById("grade-summary");
    summary.classList.remove("hidden");
    summary.innerHTML = `<strong>Score: ${data.score} / ${data.total}</strong><span>Attempt results saved to user_state.sqlite.</span>`;

    Object.entries(data.items || {}).forEach(([qid, info]) => {
      const slot = document.getElementById(`grade_${qid}`);
      if (!slot) return;
      slot.className = `grade-box no-print ${info.correct ? "" : "wrong"}`;
      slot.innerHTML =
        `<div><strong>${info.correct ? "Correct" : "Incorrect"}</strong> | ` +
        `Chosen: ${info.chosen || "-"} | Key: <strong>${info.answer}</strong> | ` +
        `Pain: ${info.pain_weight}</div>` +
        (info.er_html ? `<div class="mt-lg"><strong>Examiner's Report</strong>${info.er_html}</div>` : "");
      renderMath(slot);
    });
  });

  // === Tab 2: Screenshot Locate ===
  function getLocateDomainParam() {
    const scope = document.getElementById("locate-scope")?.value || "current";
    return scope === "all" ? "all" : state.domain;
  }

  function renderLocateResults(data, headerPrefix) {
    const status = document.getElementById("locate-status");
    const box = document.getElementById("locate-results");
    const matches = data.matches || [];
    const ms = data.elapsed_ms != null ? `${Math.round(data.elapsed_ms)} ms` : "";
    status.textContent = `Found ${matches.length} match${matches.length === 1 ? "" : "es"}${ms ? ` in ${ms}` : ""}${headerPrefix ? ` (${headerPrefix})` : ""}`;
    box.innerHTML = "";
    if (!matches.length) {
      box.innerHTML = '<p class="empty-hint">No matching questions found.</p>';
      return;
    }

    matches.forEach((m, idx) => {
      const mDom = m.domain || state.domain;
      const confText = m.score != null ? `score ${m.score}` : (m.match_type || "match");
      const sylText = (m.syllabus || []).join(", ");
      const isSaved = Object.prototype.hasOwnProperty.call(state.bookmarks, m.id)
        ? true
        : Boolean(m.bookmarked);
      const card = document.createElement("div");
      card.className = "locate-card";
      card.innerHTML =
        `<div class="locate-meta">` +
        `<span><strong>#${idx + 1} ${m.id}</strong> <span class="dom-tag">${mDom}</span>` +
        `${m.out_of_spec ? '<span class="ext-badge">EXT</span>' : ""}` +
        `${m.answer ? `<span class="ans-badge">Answer: ${m.answer}</span>` : ""}` +
        ` <span class="muted">(${m.match_type || data.method || ""}, ${confText}${sylText ? ` | ${sylText}` : ""})</span></span>` +
        `<div class="locate-card-actions">` +
        `<button class="btn sm btn-icon btn-detail" type="button" title="Detail" aria-label="Detail">${ICON_DETAIL}</button>` +
        `<button class="btn-bookmark btn-icon${isSaved ? " saved" : ""} btn-loc-save" type="button" title="${isSaved ? "Saved" : "Save"}" aria-label="${isSaved ? "Saved" : "Save"}" aria-pressed="${isSaved ? "true" : "false"}">${isSaved ? ICON_BOOKMARK_FILLED : ICON_BOOKMARK_OUTLINE}</button>` +
        `<button class="btn sm btn-icon btn-cart-icon${isItemInCart(mDom, m.id) ? " in-cart" : ""} btn-add-cart" type="button" title="${isItemInCart(mDom, m.id) ? "In Cart" : "Add to Cart"}" aria-label="${isItemInCart(mDom, m.id) ? "In Cart" : "Add to Cart"}">${isItemInCart(mDom, m.id) ? ICON_CART_ADDED : ICON_CART_ADD}</button>` +
        `<button class="btn sm btn-mark-wrong" type="button">Mark Wrong (+Pain)</button>` +
        `</div></div>` +
        `<div class="locate-preview"><img src="${m.q_img_url || `/assets/${mDom}/q_crops/${m.id}.png`}" alt="${m.id}" style="width:100%;max-width:900px;height:auto;display:block;"></div>`;

      if (m.has_ms && m.ms_img_url) {
        const msWrap = document.createElement("div");
        msWrap.className = "locate-er-box";
        msWrap.innerHTML =
          `<div class="locate-er-head"><span>Official Mark Scheme</span>` +
          `<button type="button" class="btn sm btn-er-toggle">Collapse</button></div>` +
          `<img class="locate-er-img" src="${m.ms_img_url}" alt="Official Mark Scheme">`;
        const msTog = msWrap.querySelector(".btn-er-toggle");
        const msImg = msWrap.querySelector(".locate-er-img");
        msTog.addEventListener("click", () => {
          const isHidden = msImg.classList.toggle("hidden");
          msTog.textContent = isHidden ? "Expand" : "Collapse";
        });
        card.appendChild(msWrap);
      }

      if (m.has_er && m.er_img_url) {
        const erWrap = document.createElement("div");
        erWrap.className = "locate-er-box";
        erWrap.innerHTML =
          `<div class="locate-er-head"><span>${m.er_label || "Examiner's Report"}</span>` +
          `<button type="button" class="btn sm btn-er-toggle">Collapse</button></div>` +
          `<img class="locate-er-img" src="${m.er_img_url}" alt="${m.er_label || "ER"}">`;
        const togBtn = erWrap.querySelector(".btn-er-toggle");
        const erImg = erWrap.querySelector(".locate-er-img");
        togBtn.addEventListener("click", () => {
          const isHidden = erImg.classList.toggle("hidden");
          togBtn.textContent = isHidden ? "Expand" : "Collapse";
        });
        card.appendChild(erWrap);
      }

      card.querySelector(".btn-detail").onclick = () => openQuestionDetail(m.id, mDom);
      const locSaveBtn = card.querySelector(".btn-loc-save");
      locSaveBtn.onclick = async () => {
        const r = await fetch(`/api/bookmarks/toggle?domain=${encodeURIComponent(mDom)}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ domain: mDom, qid: m.id }),
        });
        if (!r.ok) return;
        const bmRes = await r.json();
        m.bookmarked = Boolean(bmRes.bookmarked);
        if (mDom === state.domain) {
          state.bookmarkCount = Number(bmRes.count || 0);
          if (bmRes.bookmarked) state.bookmarks[m.id] = state.bookmarks[m.id] || "";
          else delete state.bookmarks[m.id];
          updateBookmarkCountUI();
        }
        setBookmarkIconBtn(locSaveBtn, m.bookmarked);
        refreshSavedBankCount();
      };
      const locCartBtn = card.querySelector(".btn-add-cart");
      locCartBtn.onclick = async () => {
        await addQuestionToCartByDomain(mDom, m.id);
        setCartIconBtn(locCartBtn, isItemInCart(mDom, m.id));
      };
      card.querySelector(".btn-mark-wrong").onclick = async () => {
        const r = await fetch(`/api/mark?domain=${encodeURIComponent(mDom)}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ domain: mDom, qid: m.id, passed: false }),
        });
        const st = await r.json();
        status.textContent = `Marked ${m.id} wrong (pain_weight=${st.pain_weight}).`;
      };

      box.appendChild(card);
    });
  }

  async function locateByQid() {
    const inp = document.getElementById("locate-qid-input");
    const status = document.getElementById("locate-status");
    const q = (inp?.value || "").trim();
    if (!q) return;
    status.textContent = "Searching QIDs...";
    const domParam = getLocateDomainParam();
    const res = await fetch(`/api/locate/qid?q=${encodeURIComponent(q)}&domain=${encodeURIComponent(domParam)}&limit=10`);
    const data = await res.json();
    if (!res.ok) {
      status.textContent = `Search error: ${data.detail || res.status}`;
      return;
    }
    renderLocateResults(data, "QID search");
  }

  async function locateImageFile(file) {
    const status = document.getElementById("locate-status");
    status.textContent = "Running local RapidOCR + hybrid rerank...";
    const fd = new FormData();
    fd.append("file", file);
    const domParam = getLocateDomainParam();
    const res = await fetch(`/api/locate?domain=${encodeURIComponent(domParam)}`, { method: "POST", body: fd });
    const data = await res.json();
    if (!res.ok) {
      status.textContent = `Locate error: ${data.detail || res.status}`;
      return;
    }
    renderLocateResults(data, `${data.method} | ${data.ocr_tokens} tokens`);
  }

  document.getElementById("btn-locate-qid")?.addEventListener("click", locateByQid);
  document.getElementById("locate-qid-input")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      locateByQid();
    }
  });

  document.getElementById("locate-file").addEventListener("change", (e) => {
    if (e.target.files[0]) locateImageFile(e.target.files[0]);
  });

  document.addEventListener("paste", (e) => {
    if (state.activeTab !== "locate") return;
    const items = (e.clipboardData || {}).items || [];
    for (const it of items) {
      if (it.type && it.type.startsWith("image/")) {
        const file = it.getAsFile();
        if (file) {
          locateImageFile(file);
          break;
        }
      }
    }
  });

  const painState = {
    data: null,
    accMode: "test",
    viewMode: localStorage.getItem("pr_pain_view_mode") || "treemap",
    selectedTopic: null,
    accChart: null,
    painChart: null,
    accRo: null,
    painRo: null,
  };
  if (!["treemap", "matrix"].includes(painState.viewMode)) painState.viewMode = "treemap";

  const YL_OR_RD = [
    [255, 255, 178], // #ffffb2
    [254, 217, 118], // #fed976
    [254, 178, 76],  // #feb24c
    [253, 141, 60],  // #fd8d3c
    [240, 59, 32],   // #f03b20
    [128, 0, 38],    // #800026
  ];

  function ylOrRdRgb(val, maxVal) {
    if (!maxVal || val <= 0) return [243, 244, 246];
    const t = Math.max(0, Math.min(1, Math.sqrt(val / maxVal)));
    const scaled = t * (YL_OR_RD.length - 1);
    const i0 = Math.floor(scaled);
    const i1 = Math.min(YL_OR_RD.length - 1, i0 + 1);
    const f = scaled - i0;
    const c0 = YL_OR_RD[i0];
    const c1 = YL_OR_RD[i1];
    return [
      Math.round(c0[0] + (c1[0] - c0[0]) * f),
      Math.round(c0[1] + (c1[1] - c0[1]) * f),
      Math.round(c0[2] + (c1[2] - c0[2]) * f),
    ];
  }

  function rgbHex(rgb) {
    return "#" + rgb.map((v) => v.toString(16).padStart(2, "0")).join("");
  }

  function contrastColor(rgb) {
    const lum = (0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]) / 255;
    return lum > 0.56 ? "#111827" : "#ffffff";
  }

  function renderPainKPIs(data) {
    const sum = data?.accuracy_summary || {};
    const runsCnt = Number(sum.runs_count || 0);
    const latest = sum.latest_accuracy;
    const avg = sum.avg_accuracy;

    const tEl = document.getElementById("kpi-tests");
    const lEl = document.getElementById("kpi-latest");
    const ldEl = document.getElementById("kpi-latest-delta");
    const aEl = document.getElementById("kpi-avg");
    const hEl = document.getElementById("kpi-hottest");
    const hsEl = document.getElementById("kpi-hottest-sub");

    if (tEl) tEl.textContent = String(runsCnt);
    if (lEl) lEl.textContent = latest != null ? `${latest}%` : "—";
    if (ldEl) {
      if (latest != null && avg != null) {
        const diff = (Number(latest) - Number(avg)).toFixed(1);
        const sign = Number(diff) > 0 ? "+" : "";
        ldEl.textContent = `${sign}${diff}% vs avg`;
      } else {
        ldEl.textContent = "vs avg";
      }
    }
    if (aEl) aEl.textContent = avg != null ? `${avg}%` : "—";
    const hot = data?.hottest_topic;
    if (hEl && hsEl) {
      if (hot && hot.code) {
        hEl.textContent = `${hot.code} (${Number(hot.pain_weight).toFixed(2)})`;
        hsEl.textContent = hot.title || "Active pain";
        hsEl.title = hot.title || "";
      } else {
        hEl.textContent = "—";
        hsEl.textContent = data?.skip_syllabus ? "N/A (structured)" : "No active pain";
      }
    }
  }

  function renderAccuracyChart(history, summary) {
    const domLbl = document.getElementById("acc-domain-label");
    const wrap = document.getElementById("acc-chart-wrap");
    if (!wrap) return;
    if (domLbl) domLbl.textContent = state.domain || "";

    document.querySelectorAll("#acc-mode-toggle .note-mode-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.accMode === painState.accMode);
    });

    if (!history || !history.length || typeof echarts === "undefined") {
      if (painState.accChart) {
        painState.accChart.dispose();
        painState.accChart = null;
      }
      wrap.innerHTML = '<p class="acc-empty">No completed online tests yet for this domain.</p>';
      return;
    }

    let points = [];
    if (painState.accMode === "day") {
      const byDay = new Map();
      history.forEach((r) => {
        const day = String(r.created_at || "").slice(0, 10) || "Unknown";
        if (!byDay.has(day)) byDay.set(day, { sumAcc: 0, cnt: 0, corr: 0, tot: 0 });
        const d = byDay.get(day);
        d.sumAcc += Number(r.accuracy || 0);
        d.cnt += 1;
        d.corr += Number(r.correct || 0);
        d.tot += Number(r.total || 0);
      });
      points = Array.from(byDay.entries()).map(([day, d]) => ({
        xLabel: day.slice(5) || day,
        fullLabel: `${day} (${d.cnt} test${d.cnt === 1 ? "" : "s"})`,
        timestamp: day,
        accuracy: Math.round((d.sumAcc / d.cnt) * 10) / 10,
        detail: `${d.corr}/${d.tot} across ${d.cnt} run${d.cnt === 1 ? "" : "s"}`,
      }));
    } else {
      points = history.map((r, i) => {
        const dtStr = String(r.created_at || "");
        const md = dtStr.slice(5, 10);
        return {
          xLabel: md ? `#${i + 1} · ${md}` : `#${i + 1}`,
          fullLabel: `Test #${i + 1}`,
          timestamp: dtStr.slice(0, 16).replace("T", " "),
          accuracy: Number(r.accuracy || 0),
          detail: `${r.correct}/${r.total}`,
        };
      });
    }

    const ma3 = points.map((_, idx) => {
      if (points.length < 3) return null;
      const start = Math.max(0, idx - 2);
      const slice = points.slice(start, idx + 1);
      const avg = slice.reduce((acc, p) => acc + p.accuracy, 0) / slice.length;
      return Math.round(avg * 10) / 10;
    });

    if (!painState.accChart) {
      wrap.innerHTML = "";
      painState.accChart = echarts.init(wrap);
      if (!painState.accRo && typeof ResizeObserver !== "undefined") {
        painState.accRo = new ResizeObserver(() => {
          painState.accChart?.resize();
        });
        painState.accRo.observe(wrap);
      }
    }

    const series = [
      {
        name: "Accuracy",
        type: "line",
        smooth: 0.25,
        symbol: "circle",
        symbolSize: 7,
        itemStyle: { color: "#111827", borderColor: "#ffffff", borderWidth: 1.5 },
        lineStyle: { color: "#111827", width: 2.2 },
        areaStyle: {
          color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
            { offset: 0, color: "rgba(17, 24, 39, 0.22)" },
            { offset: 1, color: "rgba(17, 24, 39, 0.01)" },
          ]),
        },
        data: points.map((p) => p.accuracy),
      },
    ];
    if (points.length >= 3) {
      series.push({
        name: "3-Pt Moving Avg",
        type: "line",
        smooth: 0.25,
        symbol: "none",
        lineStyle: { color: "#6b7280", width: 1.5, type: "dashed" },
        data: ma3,
      });
    }

    painState.accChart.setOption(
      {
        animationDuration: 450,
        grid: { left: 46, right: 20, top: 20, bottom: 32 },
        tooltip: {
          trigger: "axis",
          backgroundColor: "#ffffff",
          borderColor: "#d1d5db",
          borderWidth: 1,
          textStyle: { color: "#111827", fontSize: 12 },
          formatter: (params) => {
            if (!params || !params.length) return "";
            const idx = params[0].dataIndex;
            const pt = points[idx];
            const maVal = ma3[idx];
            return (
              `<strong>${escapeHtmlText(pt.fullLabel)}</strong>` +
              (pt.timestamp ? `<br><span style="color:#6b7280;">${escapeHtmlText(pt.timestamp)}</span>` : "") +
              `<br>Accuracy: <strong>${pt.accuracy}%</strong> (${escapeHtmlText(pt.detail)})` +
              (maVal != null ? `<br>3-Pt Avg: <strong>${maVal}%</strong>` : "")
            );
          },
        },
        xAxis: {
          type: "category",
          boundaryGap: false,
          data: points.map((p) => p.xLabel),
          axisLine: { lineStyle: { color: "#d1d5db" } },
          axisLabel: { color: "#4b5563", fontSize: 11 },
        },
        yAxis: {
          type: "value",
          min: 0,
          max: 100,
          interval: 25,
          axisLabel: { formatter: "{value}%", color: "#4b5563", fontSize: 11 },
          splitLine: { lineStyle: { color: "#e5e7eb", type: "dashed" } },
        },
        series,
      },
      true
    );
  }

  function renderTopicPainChart(data) {
    const wrap = document.getElementById("pain-chart-wrap");
    if (!wrap) return;

    document.querySelectorAll("#pain-view-toggle .note-mode-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.painView === painState.viewMode);
    });

    const topics = data?.topics || {};
    const titles = data?.topic_titles || {};
    const qCounts = data?.topic_q_counts || {};
    const entries = Object.entries(topics).filter(([, w]) => Number(w) > 0);

    if (!entries.length || typeof echarts === "undefined") {
      if (painState.painChart) {
        painState.painChart.dispose();
        painState.painChart = null;
      }
      wrap.innerHTML = data?.skip_syllabus
        ? '<p class="acc-empty">Not applicable for structured domains.</p>'
        : '<p class="acc-empty">No active pain recorded yet.</p>';
      return;
    }

    const totalPain = entries.reduce((acc, [, w]) => acc + Number(w), 0) || 1;
    const maxVal = Math.max(...entries.map(([, w]) => Number(w)));

    if (!painState.painChart) {
      wrap.innerHTML = "";
      painState.painChart = echarts.init(wrap);
      painState.painChart.on("click", (params) => {
        const code = params?.data?.code;
        if (!code) return;
        painState.selectedTopic = painState.selectedTopic === code ? null : code;
        renderPainQuestions();
      });
      if (!painState.painRo && typeof ResizeObserver !== "undefined") {
        painState.painRo = new ResizeObserver(() => {
          painState.painChart?.resize();
        });
        painState.painRo.observe(wrap);
      }
    }

    const makeTooltip = (code, w) => {
      const title = titles[code] || "";
      const share = ((Number(w) / totalPain) * 100).toFixed(1);
      const qCnt = qCounts[code] ?? 0;
      return (
        `<strong>${escapeHtmlText(code)}</strong>` +
        (title ? ` — ${escapeHtmlText(title)}` : "") +
        `<br>Pain Weight: <strong>${Number(w).toFixed(2)}</strong> (${share}% of total)` +
        `<br>Active Questions: <strong>${qCnt}</strong>` +
        `<br><span style="color:#6b7280;font-size:11px;">Click to filter table below</span>`
      );
    };

    if (painState.viewMode === "matrix") {
      const byChap = new Map();
      entries.forEach(([code, w]) => {
        const ch = String(code).split(".")[0];
        if (!byChap.has(ch)) byChap.set(ch, []);
        byChap.get(ch).push([code, Number(w)]);
      });
      const chapters = Array.from(byChap.keys()).sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
      let maxCols = 1;
      chapters.forEach((ch) => {
        byChap.get(ch).sort((a, b) => a[0].localeCompare(b[0], undefined, { numeric: true }));
        maxCols = Math.max(maxCols, byChap.get(ch).length);
      });

      const heatData = [];
      chapters.forEach((ch, yIdx) => {
        const rowItems = byChap.get(ch);
        for (let xIdx = 0; xIdx < maxCols; xIdx++) {
          if (xIdx < rowItems.length) {
            const [code, w] = rowItems[xIdx];
            const rgb = ylOrRdRgb(w, maxVal);
            heatData.push({
              value: [xIdx, yIdx, w],
              code,
              pain: w,
              itemStyle: { color: rgbHex(rgb), borderColor: "#ffffff", borderWidth: 2, borderRadius: 3 },
              label: {
                show: true,
                formatter: `${code}\n${w.toFixed(1)}`,
                color: contrastColor(rgb),
                fontSize: 11,
                fontWeight: "bold",
                lineHeight: 14,
              },
            });
          } else {
            heatData.push({
              value: [xIdx, yIdx, null],
              code: null,
              itemStyle: { color: "#f3f4f6", borderColor: "#ffffff", borderWidth: 2, borderRadius: 3 },
              label: { show: false },
            });
          }
        }
      });

      painState.painChart.setOption(
        {
          animationDuration: 350,
          grid: { left: 56, right: 16, top: 14, bottom: 18 },
          tooltip: {
            backgroundColor: "#ffffff",
            borderColor: "#d1d5db",
            borderWidth: 1,
            textStyle: { color: "#111827", fontSize: 12 },
            formatter: (p) => (p?.data?.code ? makeTooltip(p.data.code, p.data.pain) : ""),
          },
          xAxis: {
            type: "category",
            data: Array.from({ length: maxCols }, (_, i) => String(i + 1)),
            show: false,
          },
          yAxis: {
            type: "category",
            inverse: true,
            data: chapters.map((c) => `Ch ${c}`),
            axisLine: { show: false },
            axisTick: { show: false },
            axisLabel: { color: "#374151", fontWeight: "bold", fontSize: 11.5 },
          },
          series: [
            {
              type: "heatmap",
              data: heatData,
              emphasis: { itemStyle: { shadowBlur: 6, shadowColor: "rgba(0,0,0,0.22)" } },
            },
          ],
        },
        true
      );
    } else {
      const treeData = entries.map(([code, w]) => {
        const val = Number(w);
        const rgb = ylOrRdRgb(val, maxVal);
        return {
          name: code,
          code,
          value: val,
          itemStyle: {
            color: rgbHex(rgb),
            borderColor: "#ffffff",
            borderWidth: 2,
            borderRadius: 4,
          },
          label: {
            show: true,
            formatter: `${code}\n${val.toFixed(1)}`,
            color: contrastColor(rgb),
            fontSize: 11.5,
            fontWeight: "bold",
            lineHeight: 15,
          },
        };
      });

      painState.painChart.setOption(
        {
          animationDuration: 400,
          tooltip: {
            backgroundColor: "#ffffff",
            borderColor: "#d1d5db",
            borderWidth: 1,
            textStyle: { color: "#111827", fontSize: 12 },
            formatter: (p) => (p?.data?.code ? makeTooltip(p.data.code, p.data.value) : ""),
          },
          series: [
            {
              type: "treemap",
              left: 4,
              right: 4,
              top: 4,
              bottom: 4,
              roam: false,
              nodeClick: false,
              breadcrumb: { show: false },
              labelLayout: { hideOverlap: true },
              data: treeData,
            },
          ],
        },
        true
      );
    }
  }

  function renderPainQuestions() {
    const qbody = document.getElementById("pain-q-body");
    const chip = document.getElementById("pain-topic-chip");
    const chipTxt = document.getElementById("pain-topic-chip-text");
    const addTopicBtn = document.getElementById("btn-add-topic-pain");
    if (!qbody) return;

    const data = painState.data || {};
    const titles = data.topic_titles || {};
    const sel = painState.selectedTopic;

    if (chip && chipTxt && addTopicBtn) {
      if (sel) {
        const t = titles[sel] ? ` — ${titles[sel]}` : "";
        chipTxt.textContent = `Topic: ${sel}${t}`;
        chip.classList.remove("hidden");
        addTopicBtn.classList.remove("hidden");
      } else {
        chip.classList.add("hidden");
        addTopicBtn.classList.add("hidden");
      }
    }

    const allQs = data.questions || [];
    const filtered = sel
      ? allQs.filter((q) =>
          (q.syllabus || []).some((c) => c === sel || String(c).startsWith(sel + "."))
        )
      : allQs;

    qbody.innerHTML = "";
    if (!filtered.length) {
      qbody.innerHTML = sel
        ? `<tr><td colspan="6">No active pain questions for topic ${escapeHtmlText(sel)}.</td></tr>`
        : '<tr><td colspan="6">No attempts recorded yet.</td></tr>';
      return;
    }

    filtered.forEach((q) => {
      const tr = document.createElement("tr");
      const sylArr = q.syllabus || [];
      const sylHtml = sylArr.length
        ? sylArr
            .slice(0, 2)
            .map((c) => {
              const t = titles[c] ? ` <span class="muted">${escapeHtmlText(titles[c].slice(0, 36))}</span>` : "";
              return `<code>${escapeHtmlText(c)}</code>${t}`;
            })
            .join("<br>")
        : '<span class="muted">-</span>';
      const lastRes = q.last_result || "-";
      const lastCls = lastRes === "pass" ? "pass" : (lastRes === "fail" ? "fail" : "");
      const lastHtml = lastCls ? `<span class="last-pill ${lastCls}">${lastRes}</span>` : "-";
      const isSaved = Object.prototype.hasOwnProperty.call(state.bookmarks, q.qid);

      tr.innerHTML =
        `<td><code>${escapeHtmlText(q.qid)}</code></td>` +
        `<td>${sylHtml}</td>` +
        `<td>${q.attempts}</td>` +
        `<td>${lastHtml}</td>` +
        `<td><strong>${q.pain_weight}</strong></td>` +
        `<td class="btn-row">` +
        `<button type="button" class="btn sm btn-icon btn-pq-det" title="Detail" aria-label="Detail">${ICON_DETAIL}</button>` +
        `<button type="button" class="btn sm btn-icon btn-cart-icon${isItemInCart(state.domain, q.qid) ? " in-cart" : ""} btn-pq-cart" title="${isItemInCart(state.domain, q.qid) ? "In Cart" : "Add to Cart"}" aria-label="${isItemInCart(state.domain, q.qid) ? "In Cart" : "Add to Cart"}">${isItemInCart(state.domain, q.qid) ? ICON_CART_ADDED : ICON_CART_ADD}</button>` +
        `<button type="button" class="btn-bookmark btn-icon${isSaved ? " saved" : ""} btn-pq-save" title="${isSaved ? "Saved" : "Save"}" aria-label="${isSaved ? "Saved" : "Save"}" aria-pressed="${isSaved ? "true" : "false"}">${isSaved ? ICON_BOOKMARK_FILLED : ICON_BOOKMARK_OUTLINE}</button>` +
        `</td>`;

      tr.querySelector(".btn-pq-det").onclick = () => openQuestionDetail(q.qid, state.domain);
      const pqCartBtn = tr.querySelector(".btn-pq-cart");
      pqCartBtn.onclick = async () => {
        await addQuestionToCartByDomain(state.domain, q.qid);
        setCartIconBtn(pqCartBtn, isItemInCart(state.domain, q.qid));
      };
      const sBtn = tr.querySelector(".btn-pq-save");
      sBtn.onclick = async () => {
        const r = await fetch(`/api/bookmarks/toggle?domain=${encodeURIComponent(state.domain)}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ domain: state.domain, qid: q.qid }),
        });
        if (!r.ok) return;
        const bm = await r.json();
        state.bookmarkCount = Number(bm.count || 0);
        if (bm.bookmarked) state.bookmarks[q.qid] = state.bookmarks[q.qid] || "";
        else delete state.bookmarks[q.qid];
        updateBookmarkCountUI();
        setBookmarkIconBtn(sBtn, Boolean(bm.bookmarked));
        refreshSavedBankCount();
      };

      qbody.appendChild(tr);
    });
  }

  // === Tab 3: Pain Field & Sync ===
  async function loadPainField() {
    const res = await fetch(apiUrl("/api/pain"));
    if (!res.ok) return;
    const data = await res.json();
    painState.data = data;
    painState.selectedTopic = null;
    renderPainKPIs(data);
    renderAccuracyChart(data.accuracy_history || [], data.accuracy_summary || {});
    document.getElementById("pain-structured-note")?.classList.toggle("hidden", !data.skip_syllabus);
    renderTopicPainChart(data);
    renderPainQuestions();
    loadAttemptRecords();
  }

  function renderAttemptRecords() {
    const tbody = document.getElementById("records-body");
    const countEl = document.getElementById("records-count");
    if (!tbody || !countEl) return;
    const filtered = state.recordsFilter === "fail"
      ? state.records.filter((r) => r.last_result === "fail")
      : state.records;
    countEl.textContent = String(filtered.length);
    tbody.innerHTML = "";
    if (!filtered.length) {
      tbody.innerHTML = '<tr><td colspan="6">No matching attempt records.</td></tr>';
      return;
    }
    filtered.forEach((r) => {
      const tr = document.createElement("tr");
      const syl = (r.syllabus || []).join(", ") || "-";
      tr.innerHTML =
        `<td><code>${r.id}</code></td>` +
        `<td><code>${syl}</code></td>` +
        `<td>${r.attempts}</td>` +
        `<td>${r.last_result || "-"}</td>` +
        `<td>${r.last_date || "-"}</td>` +
        `<td>${r.pain_weight}</td>`;
      tbody.appendChild(tr);
    });
  }

  async function loadAttemptRecords() {
    const res = await fetch(apiUrl("/api/records"));
    if (!res.ok) return;
    const data = await res.json();
    state.records = data.records || [];
    renderAttemptRecords();
  }

  document.getElementById("btn-filter-all").addEventListener("click", () => {
    state.recordsFilter = "all";
    document.getElementById("btn-filter-all").classList.add("primary");
    document.getElementById("btn-filter-fail").classList.remove("primary");
    renderAttemptRecords();
  });

  document.getElementById("btn-filter-fail").addEventListener("click", () => {
    state.recordsFilter = "fail";
    document.getElementById("btn-filter-fail").classList.add("primary");
    document.getElementById("btn-filter-all").classList.remove("primary");
    renderAttemptRecords();
  });

  document.getElementById("btn-reset-records").addEventListener("click", async () => {
    if (!window.confirm("Clear all attempt records and pain history? Question bank files will not be affected.")) {
      return;
    }
    const res = await fetch(apiUrl("/api/reset_records"), { method: "POST" });
    if (res.ok) {
      loadPainField();
    }
  });

  document.querySelectorAll("#acc-mode-toggle .note-mode-btn").forEach((b) => {
    b.addEventListener("click", () => {
      painState.accMode = b.dataset.accMode || "test";
      if (painState.data) {
        renderAccuracyChart(painState.data.accuracy_history || [], painState.data.accuracy_summary || {});
      }
    });
  });

  document.querySelectorAll("#pain-view-toggle .note-mode-btn").forEach((b) => {
    b.addEventListener("click", () => {
      painState.viewMode = b.dataset.painView || "treemap";
      localStorage.setItem("pr_pain_view_mode", painState.viewMode);
      if (painState.data) renderTopicPainChart(painState.data);
    });
  });

  document.getElementById("btn-clear-pain-topic")?.addEventListener("click", () => {
    painState.selectedTopic = null;
    renderPainQuestions();
  });

  document.getElementById("btn-add-topic-pain")?.addEventListener("click", async () => {
    const sel = painState.selectedTopic;
    if (!sel || !painState.data) return;
    const matches = (painState.data.questions || []).filter(
      (q) =>
        Number(q.pain_weight || 0) > 0 &&
        (q.syllabus || []).some((c) => c === sel || String(c).startsWith(sel + "."))
    );
    for (const q of matches) {
      await addQuestionToCartByDomain(state.domain, q.qid);
    }
  });

  document.getElementById("btn-open-sync")?.addEventListener("click", () => {
    document.getElementById("sync-status").textContent = "";
    document.getElementById("offline-sync-modal")?.classList.remove("hidden");
  });
  document.getElementById("btn-sync-close")?.addEventListener("click", () => {
    document.getElementById("offline-sync-modal")?.classList.add("hidden");
  });
  document.getElementById("offline-sync-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "offline-sync-modal") {
      e.target.classList.add("hidden");
    }
  });

  document.getElementById("btn-refresh-pain").addEventListener("click", loadPainField);

  document.getElementById("btn-sync").addEventListener("click", async () => {
    const parseIds = (txt) =>
      txt
        .split(/[\s,]+/)
        .map((s) => s.trim())
        .filter(Boolean);
    const wrong = parseIds(document.getElementById("sync-wrong").value);
    const correct = parseIds(document.getElementById("sync-correct").value);
    const status = document.getElementById("sync-status");
    const res = await fetch(apiUrl("/api/sync"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ domain: state.domain, wrong, correct }),
    });
    const data = await res.json();
    if (!res.ok) {
      status.textContent = `Sync error: ${data.detail || res.status}`;
      return;
    }
    status.textContent = `Synced ${data.updated_count} attempts.`;
    document.getElementById("sync-wrong").value = "";
    document.getElementById("sync-correct").value = "";
    document.getElementById("offline-sync-modal")?.classList.add("hidden");
    loadPainField();
  });

  // === Quick-Add QID Autocomplete & Saved Bank Modal ===
  async function addQuestionToCartByDomain(dom, qid) {
    if (state.cart.some((x) => x.id === qid && (x.domain || state.domain) === dom)) return;
    const res = await fetch(`/api/question/${encodeURIComponent(qid)}?domain=${encodeURIComponent(dom)}`);
    if (!res.ok) return;
    const qdata = await res.json();
    state.cart.push({
      id: qid,
      domain: dom,
      syllabus: qdata.syllabus || [],
      format: qdata.format || [],
      choices_count: Number(qdata.choices_count) || 4,
      out_of_spec: Boolean(qdata.out_of_spec),
      bookmarked: Boolean(qdata.bookmarked),
      note: qdata.note || "",
      html: qdata.html || "",
    });
    renderCart();
  }

  const quickInp = document.getElementById("quick-qid-input");
  const quickDrop = document.getElementById("quick-qid-dropdown");
  let quickTimer = null;
  let quickItems = [];
  let quickActive = -1;

  function renderQuickDropdown() {
    if (!quickDrop) return;
    if (!quickItems.length) {
      quickDrop.classList.add("hidden");
      quickDrop.innerHTML = "";
      return;
    }
    quickDrop.innerHTML = "";
    quickItems.forEach((it, idx) => {
      const row = document.createElement("div");
      row.className = "qid-opt" + (idx === quickActive ? " active" : "");
      const left = document.createElement("span");
      left.textContent = it.matched_alias ? `${it.qid} (via ${it.matched_alias})` : it.qid;
      const right = document.createElement("span");
      right.innerHTML = `<span class="dom-tag">${it.domain}</span> ${it.syllabus_primary || ""}`;
      row.append(left, right);
      row.addEventListener("mousedown", async (e) => {
        e.preventDefault();
        await addQuestionToCartByDomain(it.domain, it.qid);
        quickInp.value = "";
        quickItems = [];
        renderQuickDropdown();
      });
      quickDrop.appendChild(row);
    });
    quickDrop.classList.remove("hidden");
  }

  if (quickInp) {
    quickInp.addEventListener("input", () => {
      clearTimeout(quickTimer);
      const q = quickInp.value.trim();
      if (!q) {
        quickItems = [];
        renderQuickDropdown();
        return;
      }
      quickTimer = setTimeout(async () => {
        const res = await fetch(`/api/search_qids?q=${encodeURIComponent(q)}&limit=12`);
        if (!res.ok) return;
        const d = await res.json();
        quickItems = d.results || [];
        quickActive = quickItems.length ? 0 : -1;
        renderQuickDropdown();
      }, 120);
    });
    quickInp.addEventListener("keydown", async (e) => {
      if (!quickItems.length) return;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        quickActive = (quickActive + 1) % quickItems.length;
        renderQuickDropdown();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        quickActive = (quickActive - 1 + quickItems.length) % quickItems.length;
        renderQuickDropdown();
      } else if (e.key === "Enter" && quickActive >= 0) {
        e.preventDefault();
        const chosen = quickItems[quickActive];
        await addQuestionToCartByDomain(chosen.domain, chosen.qid);
        quickInp.value = "";
        quickItems = [];
        renderQuickDropdown();
      } else if (e.key === "Escape") {
        quickItems = [];
        renderQuickDropdown();
      }
    });
    quickInp.addEventListener("blur", () => setTimeout(() => { quickItems = []; renderQuickDropdown(); }, 150));
  }

  let savedAllItems = [];
  const savedState = {
    tags: [],
    smartFilter: "all", // all | has_note | no_note | untagged
    domainFilter: null,
    sylPrefix: null,
    tagId: null,
    search: "",
    sort: "newest",
    selected: new Set(),
    collapsedDomains: new Set(),
  };

  function itemKey(dom, qid) {
    return `${dom}::${qid}`;
  }

  async function refreshSavedBankCount() {
    try {
      const res = await fetch(`/api/bookmarks?domain=all&scope=${encodeURIComponent(savedScope)}`);
      if (!res.ok) return;
      const d = await res.json();
      savedAllItems = d.items || [];
      const cnt = String(d.saved_count ?? d.count ?? 0);
      const el1 = document.getElementById("saved-bank-count");
      if (el1) el1.textContent = cnt;
      if (state.activeTab === "saved") {
        renderSavedTab();
      }
    } catch (_) {}
  }

  let savedScope = "saved";
  async function loadSavedBank() {
    try {
      const [bmRes, tagRes] = await Promise.all([
        fetch(`/api/bookmarks?domain=all&scope=${encodeURIComponent(savedScope)}`),
        fetch("/api/saved/tags"),
      ]);
      if (bmRes.ok) {
        const d = await bmRes.json();
        savedAllItems = d.items || [];
        const el1 = document.getElementById("saved-bank-count");
        if (el1) el1.textContent = String(d.saved_count ?? d.count ?? 0);
      }
      if (tagRes.ok) {
        const td = await tagRes.json();
        savedState.tags = td.tags || [];
      }
      const validKeys = new Set(savedAllItems.map((it) => itemKey(it.domain, it.qid)));
      Array.from(savedState.selected).forEach((k) => {
        if (!validKeys.has(k)) savedState.selected.delete(k);
      });
      renderSavedTab();
    } catch (err) {
      console.error("loadSavedBank error:", err);
    }
  }

  function getFilteredSavedItems() {
    const q = (savedState.search || "").trim().toLowerCase();
    const list = savedAllItems.filter((it) => {
      if (savedState.smartFilter === "has_note" && !(it.note || "").trim()) return false;
      if (savedState.smartFilter === "no_note" && (it.note || "").trim()) return false;
      if (savedState.smartFilter === "untagged" && (it.tags || []).length > 0) return false;
      if (savedState.domainFilter && it.domain !== savedState.domainFilter) return false;
      if (savedState.sylPrefix) {
        const pfx = savedState.sylPrefix;
        const syls = it.syllabus && it.syllabus.length ? it.syllabus : (it.syllabus_primary ? [it.syllabus_primary] : []);
        const topSet = syls.map((s) => String(s).split(".")[0]);
        if (pfx === "General") {
          if (syls.length > 0) return false;
        } else if (!topSet.includes(pfx)) {
          return false;
        }
      }
      if (savedState.tagId !== null) {
        if (!(it.tags || []).some((t) => t.id === savedState.tagId)) return false;
      }
      if (q) {
        const inQid = it.qid.toLowerCase().includes(q);
        const inNote = (it.note || "").toLowerCase().includes(q);
        const inSyl = (it.syllabus_primary || "").toLowerCase().includes(q) || (it.syllabus || []).some((s) => String(s).toLowerCase().includes(q));
        if (!inQid && !inNote && !inSyl) return false;
      }
      return true;
    });

    if (savedState.sort === "qid") {
      list.sort((a, b) => a.qid.localeCompare(b.qid));
    } else if (savedState.sort === "syllabus") {
      list.sort((a, b) => (a.syllabus_primary || "zzz").localeCompare(b.syllabus_primary || "zzz", undefined, { numeric: true }) || a.qid.localeCompare(b.qid));
    } else if (savedState.sort === "has_note") {
      list.sort((a, b) => ((b.note || "").trim() ? 1 : 0) - ((a.note || "").trim() ? 1 : 0) || String(b.created_at || "").localeCompare(String(a.created_at || "")));
    } else {
      list.sort((a, b) => String(b.created_at || "").localeCompare(String(a.created_at || "")));
    }
    return list;
  }

  function renderSavedSidebar() {
    // 1. Smart filters
    const smartEl = document.getElementById("saved-smart-filters");
    if (smartEl) {
      const hasNoteCnt = savedAllItems.filter((x) => (x.note || "").trim()).length;
      const noNoteCnt = savedAllItems.length - hasNoteCnt;
      const untaggedCnt = savedAllItems.filter((x) => !(x.tags || []).length).length;
      const defs = [
        ["all", "All Saved", savedAllItems.length],
        ["has_note", "Has Note", hasNoteCnt],
        ["no_note", "No Note", noNoteCnt],
        ["untagged", "Untagged", untaggedCnt],
      ];
      smartEl.innerHTML = "";
      defs.forEach(([key, label, cnt]) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "saved-side-btn" + (savedState.smartFilter === key && !savedState.domainFilter && savedState.tagId === null ? " active" : "");
        b.innerHTML = `<span>${label}</span><span class="saved-side-cnt">${cnt}</span>`;
        b.onclick = () => {
          savedState.smartFilter = key;
          savedState.domainFilter = null;
          savedState.sylPrefix = null;
          savedState.tagId = null;
          renderSavedTab();
        };
        smartEl.appendChild(b);
      });
    }

    // 2. Auto Syllabus Tree
    const treeEl = document.getElementById("saved-tree-list");
    if (treeEl) {
      const byDom = new Map();
      savedAllItems.forEach((it) => {
        if (!byDom.has(it.domain)) byDom.set(it.domain, { count: 0, prefixes: new Map() });
        const dObj = byDom.get(it.domain);
        dObj.count += 1;
        const pfx = it.syllabus_primary ? String(it.syllabus_primary).split(".")[0] : "General";
        dObj.prefixes.set(pfx, (dObj.prefixes.get(pfx) || 0) + 1);
      });
      treeEl.innerHTML = "";
      if (!byDom.size) {
        treeEl.innerHTML = '<span class="muted" style="font-size:11.5px;">No saved items yet.</span>';
      } else {
        Array.from(byDom.keys()).sort().forEach((dom) => {
          const dObj = byDom.get(dom);
          const grp = document.createElement("div");
          grp.className = "saved-tree-group";

          const domRow = document.createElement("div");
          domRow.className = "saved-tree-dom";
          const isCollapsed = savedState.collapsedDomains.has(dom);
          const tog = document.createElement("button");
          tog.type = "button";
          tog.className = "saved-tree-toggle";
          tog.textContent = isCollapsed ? "+" : "-";
          tog.onclick = () => {
            if (savedState.collapsedDomains.has(dom)) savedState.collapsedDomains.delete(dom);
            else savedState.collapsedDomains.add(dom);
            renderSavedSidebar();
          };

          const domBtn = document.createElement("button");
          domBtn.type = "button";
          domBtn.className = "saved-side-btn" + (savedState.domainFilter === dom && !savedState.sylPrefix ? " active" : "");
          domBtn.innerHTML = `<span>${dom}</span><span class="saved-side-cnt">${dObj.count}</span>`;
          domBtn.onclick = () => {
            savedState.domainFilter = dom;
            savedState.sylPrefix = null;
            renderSavedTab();
          };
          domRow.append(tog, domBtn);
          grp.appendChild(domRow);

          if (!isCollapsed) {
            const kids = document.createElement("div");
            kids.className = "saved-tree-children";
            Array.from(dObj.prefixes.keys())
              .sort((a, b) => a.localeCompare(b, undefined, { numeric: true }))
              .forEach((pfx) => {
                const pb = document.createElement("button");
                pb.type = "button";
                pb.className = "saved-side-btn" + (savedState.domainFilter === dom && savedState.sylPrefix === pfx ? " active" : "");
                pb.innerHTML = `<span>Topic ${pfx}</span><span class="saved-side-cnt">${dObj.prefixes.get(pfx)}</span>`;
                pb.onclick = () => {
                  savedState.domainFilter = dom;
                  savedState.sylPrefix = pfx;
                  renderSavedTab();
                };
                kids.appendChild(pb);
              });
            grp.appendChild(kids);
          }
          treeEl.appendChild(grp);
        });
      }
    }

    // 3. User Tags
    const tagsEl = document.getElementById("saved-tags-list");
    const batchSel = document.getElementById("batch-tag-select");
    if (batchSel) {
      const prev = batchSel.value;
      batchSel.innerHTML = '<option value="">Choose tag...</option>';
      savedState.tags.forEach((t) => {
        const o = document.createElement("option");
        o.value = String(t.id);
        o.textContent = t.name;
        batchSel.appendChild(o);
      });
      if (savedState.tags.some((t) => String(t.id) === prev)) batchSel.value = prev;
    }
    if (tagsEl) {
      tagsEl.innerHTML = "";
      if (!savedState.tags.length) {
        tagsEl.innerHTML = '<span class="muted" style="font-size:11.5px;">No tags yet.</span>';
      } else {
        const pinSvg = '<svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M9.5 2.5l4 4-3 3v3l-2-2-4 4-1-1 4-4-2-2h3l3-3z"/></svg>';
        const editSvg = '<svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M11 2l3 3-8 8H3v-3l8-8z"/></svg>';
        const delSvg = '<svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M4 4l8 8M12 4l-8 8"/></svg>';

        savedState.tags.forEach((t) => {
          const row = document.createElement("div");
          row.className = "saved-tag-row";
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "saved-side-btn" + (savedState.tagId === t.id ? " active" : "");
          btn.innerHTML = `<span>${t.pinned ? "* " : ""}${escapeHtmlText(t.name)}</span><span class="saved-side-cnt">${t.count}</span>`;
          btn.onclick = () => {
            savedState.tagId = savedState.tagId === t.id ? null : t.id;
            renderSavedTab();
          };

          const acts = document.createElement("span");
          acts.className = "saved-tag-actions" + (t.pinned ? " pinned" : "");

          const pinBtn = document.createElement("button");
          pinBtn.type = "button";
          pinBtn.className = "icon-btn" + (t.pinned ? " active" : "");
          pinBtn.title = t.pinned ? "Unpin" : "Pin";
          pinBtn.innerHTML = pinSvg;
          pinBtn.onclick = async () => {
            const r = await fetch(`/api/saved/tags/${t.id}`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ pinned: !t.pinned }),
            });
            if (r.ok) await loadSavedBank();
          };

          const renBtn = document.createElement("button");
          renBtn.type = "button";
          renBtn.className = "icon-btn";
          renBtn.title = "Rename";
          renBtn.innerHTML = editSvg;
          renBtn.onclick = async () => {
            const nextName = prompt("Rename tag:", t.name);
            if (!nextName || !nextName.trim() || nextName.trim() === t.name) return;
            const r = await fetch(`/api/saved/tags/${t.id}`, {
              method: "PATCH",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ name: nextName.trim() }),
            });
            if (r.ok) await loadSavedBank();
          };

          const delBtn = document.createElement("button");
          delBtn.type = "button";
          delBtn.className = "icon-btn";
          delBtn.title = "Delete tag";
          delBtn.innerHTML = delSvg;
          delBtn.onclick = async () => {
            if (!confirm(`Delete tag "${t.name}"? Saved questions will be kept.`)) return;
            const r = await fetch(`/api/saved/tags/${t.id}`, { method: "DELETE" });
            if (r.ok) {
              if (savedState.tagId === t.id) savedState.tagId = null;
              await loadSavedBank();
            }
          };

          acts.append(pinBtn, renBtn, delBtn);
          row.append(btn, acts);
          tagsEl.appendChild(row);
        });
      }
    }
  }

  function renderSavedActiveChips() {
    const el = document.getElementById("saved-active-chips");
    if (!el) return;
    const chips = [];
    if (savedState.smartFilter !== "all") {
      chips.push([`Filter: ${savedState.smartFilter}`, () => { savedState.smartFilter = "all"; }]);
    }
    if (savedState.domainFilter) {
      chips.push([`Domain: ${savedState.domainFilter}`, () => { savedState.domainFilter = null; savedState.sylPrefix = null; }]);
    }
    if (savedState.sylPrefix) {
      chips.push([`Topic: ${savedState.sylPrefix}`, () => { savedState.sylPrefix = null; }]);
    }
    if (savedState.tagId !== null) {
      const t = savedState.tags.find((x) => x.id === savedState.tagId);
      chips.push([`Tag: ${t ? t.name : savedState.tagId}`, () => { savedState.tagId = null; }]);
    }
    if (!chips.length) {
      el.classList.add("hidden");
      el.innerHTML = "";
      return;
    }
    el.innerHTML = "";
    chips.forEach(([txt, clearFn]) => {
      const c = document.createElement("span");
      c.className = "filter-chip";
      c.innerHTML = `<span>${escapeHtmlText(txt)}</span>`;
      const x = document.createElement("button");
      x.type = "button";
      x.textContent = "x";
      x.onclick = () => { clearFn(); renderSavedTab(); };
      c.appendChild(x);
      el.appendChild(c);
    });
    const clrAll = document.createElement("button");
    clrAll.type = "button";
    clrAll.className = "btn sm";
    clrAll.textContent = "Clear";
    clrAll.onclick = () => {
      savedState.smartFilter = "all";
      savedState.domainFilter = null;
      savedState.sylPrefix = null;
      savedState.tagId = null;
      renderSavedTab();
    };
    el.appendChild(clrAll);
    el.classList.remove("hidden");
  }

  function renderSavedBatchBar() {
    const bar = document.getElementById("saved-batch-bar");
    const cntEl = document.getElementById("saved-batch-count");
    if (!bar || !cntEl) return;
    const n = savedState.selected.size;
    if (n === 0) {
      bar.classList.add("hidden");
      return;
    }
    cntEl.textContent = `${n} selected`;
    bar.classList.remove("hidden");
  }

  function openInlineTagPopover(anchorBtn, it) {
    document.querySelectorAll(".tag-popover").forEach((p) => p.remove());
    const pop = document.createElement("div");
    pop.className = "tag-popover";
    const inp = document.createElement("input");
    inp.type = "text";
    inp.placeholder = "Filter or create tag...";
    const list = document.createElement("div");
    list.className = "tag-popover-list";

    async function applyTag(tagId, tagName) {
      const r = await fetch("/api/saved/item_tags", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ domain: it.domain, qid: it.qid, tag_id: tagId, tag_name: tagName, action: "add" }),
      });
      pop.remove();
      if (r.ok) await loadSavedBank();
    }

    function renderOpts() {
      const q = inp.value.trim().toLowerCase();
      const existingIds = new Set((it.tags || []).map((t) => t.id));
      list.innerHTML = "";
      const cands = savedState.tags.filter((t) => !existingIds.has(t.id) && (!q || t.name.toLowerCase().includes(q)));
      cands.forEach((t) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "tag-popover-opt";
        b.textContent = t.name;
        b.onclick = () => applyTag(t.id, null);
        list.appendChild(b);
      });
      if (q && !savedState.tags.some((t) => t.name.toLowerCase() === q)) {
        const cb = document.createElement("button");
        cb.type = "button";
        cb.className = "tag-popover-opt";
        cb.innerHTML = `<strong>+ Create "${escapeHtmlText(inp.value.trim())}"</strong>`;
        cb.onclick = () => applyTag(null, inp.value.trim());
        list.appendChild(cb);
      }
    }

    inp.addEventListener("input", renderOpts);
    inp.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && inp.value.trim()) {
        e.preventDefault();
        applyTag(null, inp.value.trim());
      } else if (e.key === "Escape") {
        pop.remove();
      }
    });

    pop.append(inp, list);
    anchorBtn.parentElement.appendChild(pop);
    renderOpts();
    inp.focus();

    setTimeout(() => {
      function onDocClick(ev) {
        if (!pop.contains(ev.target) && ev.target !== anchorBtn) {
          pop.remove();
          document.removeEventListener("click", onDocClick);
        }
      }
      document.addEventListener("click", onDocClick);
    }, 0);
  }

  function renderSavedCards() {
    const listEl = document.getElementById("saved-bank-list");
    if (!listEl) return;
    const filtered = getFilteredSavedItems();
    listEl.innerHTML = "";
    if (!filtered.length) {
      listEl.innerHTML = '<p class="empty-hint">No saved questions match the current filter.</p>';
      return;
    }
    filtered.forEach((it) => {
      const k = itemKey(it.domain, it.qid);
      const row = document.createElement("div");
      row.className = "saved-item";

      const chk = document.createElement("input");
      chk.type = "checkbox";
      chk.className = "saved-item-chk";
      chk.checked = savedState.selected.has(k);
      chk.onchange = () => {
        if (chk.checked) savedState.selected.add(k);
        else savedState.selected.delete(k);
        renderSavedBatchBar();
      };

      const thumbWrap = document.createElement("div");
      thumbWrap.className = "saved-thumb-wrap";
      if (it.has_stem && it.stem_img_url) {
        const stemImg = document.createElement("img");
        stemImg.className = "saved-thumb";
        stemImg.src = it.stem_img_url;
        stemImg.alt = `${it.parent_qid || it.qid}_stem`;
        stemImg.style.marginBottom = "4px";
        stemImg.onclick = () => openQuestionDetail(it.qid, it.domain);
        thumbWrap.appendChild(stemImg);
      }
      const img = document.createElement("img");
      img.className = "saved-thumb";
      img.src = it.img_url;
      img.alt = it.qid;
      img.onclick = () => openQuestionDetail(it.qid, it.domain);
      thumbWrap.appendChild(img);

      const meta = document.createElement("div");
      meta.className = "saved-meta";
      const topLine = document.createElement("div");
      topLine.className = "saved-meta-top";
      topLine.innerHTML = `<strong>${it.qid}</strong> <span class="dom-tag">${it.domain}</span> <span class="muted">${it.syllabus_primary || ""}</span>`;
      meta.appendChild(topLine);

      const chipRow = document.createElement("div");
      chipRow.className = "saved-chip-row";
      (it.tags || []).forEach((t) => {
        const chip = document.createElement("span");
        chip.className = "tag-chip";
        chip.innerHTML = `<span>${escapeHtmlText(t.name)}</span>`;
        const rm = document.createElement("button");
        rm.type = "button";
        rm.className = "tag-chip-rm";
        rm.textContent = "x";
        rm.onclick = async () => {
          const r = await fetch("/api/saved/item_tags", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ domain: it.domain, qid: it.qid, tag_id: t.id, action: "remove" }),
          });
          if (r.ok) await loadSavedBank();
        };
        chip.appendChild(rm);
        chipRow.appendChild(chip);
      });
      const addTagBtn = document.createElement("button");
      addTagBtn.type = "button";
      addTagBtn.className = "tag-add-btn";
      addTagBtn.textContent = "+ tag";
      addTagBtn.onclick = () => openInlineTagPopover(addTagBtn, it);
      chipRow.appendChild(addTagBtn);
      meta.appendChild(chipRow);

      meta.appendChild(
        createSavedNoteWidget(
          it.domain,
          it.qid,
          it.note || "",
          (newVal) => {
            it.note = newVal;
            renderSavedSidebar();
          },
          {
            compact: true,
            syllabus_primary: it.syllabus_primary || "",
            img_url: it.img_url,
            getTags: () => it.tags || [],
          }
        )
      );

      const btns = document.createElement("div");
      btns.className = "saved-btns";
      const detBtn = document.createElement("button");
      detBtn.className = "btn sm btn-icon";
      detBtn.type = "button";
      detBtn.innerHTML = ICON_DETAIL;
      detBtn.title = "Detail";
      detBtn.setAttribute("aria-label", "Detail");
      detBtn.onclick = () => openQuestionDetail(it.qid, it.domain);

      const addBtn = document.createElement("button");
      addBtn.className = "btn sm btn-icon btn-cart-icon";
      addBtn.type = "button";
      setCartIconBtn(addBtn, isItemInCart(it.domain, it.qid));
      addBtn.onclick = async () => {
        await addQuestionToCartByDomain(it.domain, it.qid);
        setCartIconBtn(addBtn, isItemInCart(it.domain, it.qid));
      };

      const rmBtn = document.createElement("button");
      rmBtn.className = "btn sm btn-icon btn-rm-icon";
      rmBtn.type = "button";
      rmBtn.innerHTML = ICON_REMOVE;
      rmBtn.title = "Remove";
      rmBtn.setAttribute("aria-label", "Remove");
      rmBtn.onclick = async () => {
        const r = await fetch(`/api/bookmarks/toggle?domain=${encodeURIComponent(it.domain)}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ domain: it.domain, qid: it.qid }),
        });
        if (r.ok) await loadSavedBank();
      };
      btns.append(detBtn, addBtn, rmBtn);
      row.append(chk, thumbWrap, meta, btns);
      listEl.appendChild(row);
    });
  }

  function renderSavedTab() {
    renderSavedSidebar();
    renderSavedActiveChips();
    renderSavedBatchBar();
    renderSavedCards();
  }

  // === Note Expanded Focus Modal (delegated to shared PRNoteFocus) ===
  function openNoteFocusModal(itemInfo, draftText, onDone) {
    if (!window.PRNoteFocus) return;
    window.PRNoteFocus.openNoteFocusModal(
      {
        ...itemInfo,
        onThumbClick: (q, d) => openQuestionDetail(q, d),
        afterSave: async (nextVal, dom, qid) => {
          if (dom === state.domain) state.bookmarks[qid] = nextVal;
          if (state.activeTab === "saved") await loadSavedBank();
          else refreshSavedBankCount();
        },
      },
      draftText,
      onDone
    );
  }

  function closeNoteFocusModal(force = false) {
    if (window.PRNoteFocus) return window.PRNoteFocus.closeNoteFocusModal(force);
    return false;
  }

  // Saved Bank toolbar & batch bindings
  document.getElementById("btn-saved-sidebar-toggle")?.addEventListener("click", () => {
    document.getElementById("saved-sidebar")?.classList.toggle("collapsed-mobile");
  });
  document.getElementById("saved-search-input")?.addEventListener("input", (e) => {
    savedState.search = e.target.value;
    renderSavedCards();
  });
  document.getElementById("saved-sort-select")?.addEventListener("change", (e) => {
    savedState.sort = e.target.value;
    renderSavedCards();
  });
  document.getElementById("btn-saved-select-all")?.addEventListener("click", () => {
    getFilteredSavedItems().forEach((it) => savedState.selected.add(itemKey(it.domain, it.qid)));
    renderSavedBatchBar();
    renderSavedCards();
  });
  document.getElementById("btn-saved-add-all")?.addEventListener("click", async () => {
    for (const it of getFilteredSavedItems()) {
      await addQuestionToCartByDomain(it.domain, it.qid);
    }
  });
  async function createTagFromSidebar() {
    const inp = document.getElementById("saved-new-tag-input");
    const name = (inp?.value || "").trim();
    if (!name) return;
    const r = await fetch("/api/saved/tags", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    if (r.ok) {
      inp.value = "";
      await loadSavedBank();
    } else {
      const err = await r.json().catch(() => ({}));
      alert(err.detail || "Could not create tag.");
    }
  }
  document.getElementById("btn-saved-new-tag")?.addEventListener("click", createTagFromSidebar);
  document.getElementById("saved-new-tag-input")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      createTagFromSidebar();
    }
  });

  function getSelectedTargets() {
    return Array.from(savedState.selected).map((k) => {
      const [domain, qid] = k.split("::");
      return { domain, qid };
    });
  }
  document.getElementById("btn-batch-clear")?.addEventListener("click", () => {
    savedState.selected.clear();
    renderSavedBatchBar();
    renderSavedCards();
  });
  document.getElementById("btn-batch-cart")?.addEventListener("click", async () => {
    for (const t of getSelectedTargets()) {
      await addQuestionToCartByDomain(t.domain, t.qid);
    }
  });
  document.getElementById("btn-batch-add-tag")?.addEventListener("click", async () => {
    const selVal = document.getElementById("batch-tag-select")?.value;
    const newVal = (document.getElementById("batch-tag-new")?.value || "").trim();
    const targets = getSelectedTargets();
    if (!targets.length || (!selVal && !newVal)) return;
    const r = await fetch("/api/saved/batch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        action: "add_tag",
        targets,
        tag_id: newVal ? null : Number(selVal),
        tag_name: newVal || null,
      }),
    });
    if (r.ok) {
      if (document.getElementById("batch-tag-new")) document.getElementById("batch-tag-new").value = "";
      await loadSavedBank();
    }
  });
  document.getElementById("btn-batch-rm-tag")?.addEventListener("click", async () => {
    const selVal = document.getElementById("batch-tag-select")?.value;
    const targets = getSelectedTargets();
    if (!targets.length || !selVal) return;
    const r = await fetch("/api/saved/batch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "remove_tag", targets, tag_id: Number(selVal) }),
    });
    if (r.ok) await loadSavedBank();
  });
  document.getElementById("btn-batch-remove")?.addEventListener("click", async () => {
    const targets = getSelectedTargets();
    if (!targets.length) return;
    if (!confirm(`Remove ${targets.length} saved question(s) from Saved Bank?`)) return;
    const r = await fetch("/api/saved/batch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action: "remove_saved", targets }),
    });
    if (r.ok) {
      savedState.selected.clear();
      await loadSavedBank();
    }
  });

  // === Shared Question Detail Modal ===
  const domainSchemaCache = {};
  async function getDomainSchemaCached(dom) {
    if (!domainSchemaCache[dom]) {
      const r = await fetch(`/api/domain_schema?domain=${encodeURIComponent(dom)}`);
      if (r.ok) domainSchemaCache[dom] = await r.json();
    }
    return domainSchemaCache[dom] || null;
  }

  async function openQuestionDetail(qid, dom) {
    const modal = document.getElementById("question-detail-modal");
    const hdrMeta = document.getElementById("detail-header-meta");
    const bodyEl = document.getElementById("detail-body");
    const editMetaBtn = document.getElementById("btn-detail-edit-meta");
    const metaEditor = document.getElementById("detail-meta-editor");
    const saveBtn = document.getElementById("btn-detail-save");
    const cartBtn = document.getElementById("btn-detail-cart");
    if (!modal || !hdrMeta || !bodyEl) return;

    if (metaEditor) {
      metaEditor.classList.add("hidden");
      metaEditor.innerHTML = "";
    }
    if (editMetaBtn) editMetaBtn.classList.add("hidden");

    hdrMeta.innerHTML = `<strong>${qid}</strong> <span class="muted">Loading...</span>`;
    bodyEl.innerHTML = '<p class="muted">Fetching question detail...</p>';
    modal.classList.remove("hidden");

    const res = await fetch(
      `/api/question_detail?qid=${encodeURIComponent(qid)}&domain=${encodeURIComponent(dom || "")}`
    );
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      bodyEl.innerHTML = `<p class="empty-hint">Error: ${err.detail || res.status}</p>`;
      return;
    }
    const d = await res.json();
    const sylStr = (d.syllabus || []).join(", ");
    const paperStr = d.paper ? `Paper ${d.paper}` : "";
    const metaTag = [d.year, d.series, paperStr, sylStr].filter(Boolean).join(" | ");

    hdrMeta.innerHTML =
      `<strong>${d.qid}</strong> <span class="dom-tag">${d.domain}</span>` +
      `${d.manual_verified ? '<span class="verified-pill">Verified</span>' : ""}` +
      `${d.out_of_spec ? '<span class="ext-badge">EXT</span>' : ""}` +
      `${metaTag ? `<span class="muted">${metaTag}</span>` : ""}`;

    if (editMetaBtn && metaEditor) {
      editMetaBtn.classList.remove("hidden");
      editMetaBtn.onclick = async () => {
        if (!metaEditor.classList.contains("hidden")) {
          metaEditor.classList.add("hidden");
          return;
        }
        const sch = await getDomainSchemaCached(d.domain);
        if (!sch) return;
        const sylItems = sch.syllabus_items || [];
        const titleMap = {};
        sylItems.forEach((it) => { titleMap[it.code] = it.title; });
        const curSyl = (d.syllabus || []).slice();
        let primVal = curSyl[0] || "";
        let secVals = curSyl.slice(1);

        const roAlso = (d.also_in && d.also_in.length) ? `Also in: ${d.also_in.join(", ")}` : "";
        metaEditor.innerHTML =
          `<div class="detail-meta-ro"><span>QID: <strong>${d.qid}</strong></span><span>Domain: <strong>${d.domain}</strong></span>${roAlso ? `<span>${escapeHtmlText(roAlso)}</span>` : ""}</div>` +
          `<div class="detail-meta-grid">` +
          (!sch.skip_syllabus
            ? `<div><label>Primary Syllabus<input id="meta-edit-prim" list="meta-edit-syl-list" value="${escapeHtmlText(primVal ? (titleMap[primVal] ? `${primVal} - ${titleMap[primVal]}` : primVal) : "")}" placeholder="Search code or title..."></label><datalist id="meta-edit-syl-list">${sylItems.map((it) => `<option value="${escapeHtmlText(it.code)} - ${escapeHtmlText(it.title)}"></option>`).join("")}</datalist></div>` +
              `<div><label>Secondary Syllabus<div id="meta-edit-sec-chips" class="saved-chip-row" style="margin:4px 0;"></div><select id="meta-edit-sec-add"><option value="">+ Add secondary...</option>${sylItems.map((it) => `<option value="${escapeHtmlText(it.code)}">${escapeHtmlText(it.code)} - ${escapeHtmlText(it.title.slice(0, 60))}</option>`).join("")}</select></label></div>`
            : "") +
          (sch.format_type !== "structured"
            ? `<div><label>Answer Key<input id="meta-edit-ans" type="text" value="${escapeHtmlText(d.answer || "")}" placeholder="e.g. B or B/C"></label></div>`
            : "") +
          (sch.supports_out_of_spec
            ? `<div style="padding-top:18px;"><label class="inline-check"><input id="meta-edit-oos" type="checkbox" ${d.out_of_spec ? "checked" : ""}><span>Out of Spec (EXT)</span></label></div>`
            : "") +
          `</div>` +
          `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">` +
          `<span id="meta-edit-status" class="status-msg"></span>` +
          `<span class="btn-row"><button id="btn-meta-cancel" class="btn sm" type="button">Cancel</button><button id="btn-meta-save" class="btn sm primary" type="button">Save</button></span>` +
          `</div>`;

        function parsePrimCode(rawStr) {
          const s = String(rawStr || "").trim();
          if (titleMap[s]) return s;
          const m = s.match(/^([^\s]+)\s+-\s+/);
          return m ? m[1].trim() : s;
        }

        function renderSecChips() {
          const box = document.getElementById("meta-edit-sec-chips");
          if (!box) return;
          box.innerHTML = "";
          secVals.forEach((code) => {
            const ch = document.createElement("span");
            ch.className = "tag-chip";
            ch.innerHTML = `<span>${escapeHtmlText(code)}</span>`;
            const rm = document.createElement("button");
            rm.type = "button";
            rm.className = "tag-chip-rm";
            rm.textContent = "x";
            rm.onclick = () => {
              secVals = secVals.filter((x) => x !== code);
              renderSecChips();
            };
            ch.appendChild(rm);
            box.appendChild(ch);
          });
        }
        renderSecChips();

        document.getElementById("meta-edit-sec-add")?.addEventListener("change", (e) => {
          const val = e.target.value;
          const curPrim = parsePrimCode(document.getElementById("meta-edit-prim")?.value);
          if (val && val !== curPrim && !secVals.includes(val)) {
            secVals.push(val);
            renderSecChips();
          }
          e.target.value = "";
        });

        document.getElementById("btn-meta-cancel")?.addEventListener("click", () => {
          metaEditor.classList.add("hidden");
        });

        document.getElementById("btn-meta-save")?.addEventListener("click", async () => {
          const stEl = document.getElementById("meta-edit-status");
          const payload = { domain: d.domain, qid: d.qid };
          if (!sch.skip_syllabus) {
            const pCode = parsePrimCode(document.getElementById("meta-edit-prim")?.value);
            payload.primary_syllabus = pCode;
            payload.secondary_syllabus = secVals.filter((x) => x !== pCode);
          }
          if (sch.format_type !== "structured") {
            payload.answer = document.getElementById("meta-edit-ans")?.value || "";
          }
          if (sch.supports_out_of_spec) {
            payload.out_of_spec = Boolean(document.getElementById("meta-edit-oos")?.checked);
          }

          if (stEl) stEl.textContent = "Saving...";
          const pr = await fetch("/api/question_meta", {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
          const pdata = await pr.json().catch(() => ({}));
          if (!pr.ok) {
            if (stEl) stEl.textContent = `Error: ${pdata.detail || pr.status}`;
            return;
          }

          state.cart.forEach((c) => {
            if (c.id === d.qid && (c.domain || state.domain) === d.domain) {
              c.syllabus = pdata.syllabus || c.syllabus;
              c.out_of_spec = Boolean(pdata.out_of_spec);
            }
          });
          if (d.domain === state.domain) loadSyllabus();
          if (state.activeTab === "saved") loadSavedBank();
          else if (state.activeTab === "pain") loadPainField();

          await openQuestionDetail(d.qid, d.domain);
        });

        metaEditor.classList.remove("hidden");
      };
    }

    let isBookmarked = Boolean(d.user_state?.bookmarked);
    function syncDetailSaveBtn() {
      if (!saveBtn) return;
      saveBtn.className = "btn-bookmark btn-icon";
      setBookmarkIconBtn(saveBtn, isBookmarked);
    }
    syncDetailSaveBtn();

    if (saveBtn) {
      saveBtn.onclick = async () => {
        const r = await fetch(`/api/bookmarks/toggle?domain=${encodeURIComponent(d.domain)}`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ domain: d.domain, qid: d.qid }),
        });
        if (!r.ok) return;
        const bm = await r.json();
        isBookmarked = Boolean(bm.bookmarked);
        if (d.domain === state.domain) {
          state.bookmarkCount = Number(bm.count || 0);
          if (isBookmarked) state.bookmarks[d.qid] = state.bookmarks[d.qid] || "";
          else delete state.bookmarks[d.qid];
          updateBookmarkCountUI();
        }
        syncDetailSaveBtn();
        refreshSavedBankCount();
      };
    }
    if (cartBtn) {
      setCartIconBtn(cartBtn, isItemInCart(d.domain, d.qid));
      cartBtn.onclick = async () => {
        await addQuestionToCartByDomain(d.domain, d.qid);
        setCartIconBtn(cartBtn, isItemInCart(d.domain, d.qid));
      };
    }

    const st = d.user_state || {};
    const statusCls = st.status === "pass" ? "pass" : (st.status === "fail" ? "fail" : "unseen");
    let ansHtml = "";
    const erSectionInner =
      (d.has_er && d.er_img_url
        ? `<div class="detail-section-title" style="margin-top:10px;">${d.er_label || "Examiner's Report"}</div><img class="detail-img" src="${d.er_img_url}" alt="Examiner Report">`
        : "") +
      (d.has_er && d.er_text
        ? `<div class="detail-section-title" style="margin-top:10px;">${d.er_img_url ? "Examiner's Report (Text)" : (d.er_label || "Examiner's Report")}</div><div class="md-note er-md-body" id="detail-er-md-slot"></div>`
        : "");
    if (d.format_type === "structured") {
      ansHtml =
        `<div class="detail-section"><div class="detail-section-title">Official Mark Scheme &amp; Examiner's Report</div>` +
        (d.has_ms && d.ms_img_url
          ? `<div style="margin-bottom:10px;"><img class="detail-img" src="${d.ms_img_url}" alt="Mark Scheme"></div>`
          : `<p class="muted">No Mark Scheme image available.</p>`) +
        erSectionInner +
        `</div>`;
    } else {
      ansHtml =
        `<div class="detail-section"><div class="detail-section-title">Answer &amp; Examiner's Report</div>` +
        `${d.answer ? `<span class="ans-badge" style="margin-left:0;">Answer: ${d.answer}</span>` : `<span class="muted">No answer key</span>`}` +
        erSectionInner +
        `</div>`;
    }

    const relList = d.related || [];
    const relRowsHtml = relList.length
      ? relList
          .map((r) => {
            const rsyl = (r.syllabus || []).join(", ") || (r.paper ? `Paper ${r.paper}` : "");
            const rmeta = [r.year, r.series, rsyl].filter(Boolean).join(" | ");
            const rcls = r.user_status === "pass" ? "pass" : (r.user_status === "fail" ? "fail" : "unseen");
            return (
              `<div class="detail-related-row">` +
              `<span><strong>${r.qid}</strong> <span class="status-badge ${rcls}">${r.user_status}</span> <span class="muted">${rmeta}</span></span>` +
              `<span class="btn-row">` +
              `<button type="button" class="btn sm btn-icon btn-rel-detail" data-qid="${r.qid}" data-dom="${r.domain}" title="Detail" aria-label="Detail">${ICON_DETAIL}</button>` +
              `<button type="button" class="btn sm btn-icon btn-cart-icon${isItemInCart(r.domain, r.qid) ? " in-cart" : ""} btn-rel-cart" data-qid="${r.qid}" data-dom="${r.domain}" title="${isItemInCart(r.domain, r.qid) ? "In Cart" : "Add to Cart"}" aria-label="${isItemInCart(r.domain, r.qid) ? "In Cart" : "Add to Cart"}">${isItemInCart(r.domain, r.qid) ? ICON_CART_ADDED : ICON_CART_ADD}</button>` +
              `</span></div>`
            );
          })
          .join("")
      : `<p class="muted">No related questions found.</p>`;

    const qImgsHtml =
      (d.has_stem && d.stem_img_url
        ? `<div class="subpart-lbl">Shared Stem</div><img class="detail-img" src="${d.stem_img_url}" alt="${d.parent_qid || d.qid}_stem" style="margin-bottom:8px;">`
        : "") +
      (d.part ? `<div class="subpart-lbl">Part (${escapeHtmlText(d.part)})</div>` : "") +
      (!d.has_q_crop && d.body_md
        ? `<div class="md-note detail-qmd" id="detail-qmd-slot"></div>`
        : `<img class="detail-img" src="${d.q_img_url}" alt="${d.qid}">`);

    bodyEl.innerHTML =
      `<div class="detail-section"><div class="detail-section-title">Question</div>` +
      qImgsHtml +
      `</div>` +
      ansHtml +
      `<div class="detail-section"><div class="detail-section-title">User History &amp; Status</div>` +
      `<div class="detail-stats-grid">` +
      `<div class="detail-stat-cell"><div class="detail-stat-label">Status</div><div class="detail-stat-val"><span class="status-badge ${statusCls}">${st.last_result || "Unseen"}</span></div></div>` +
      `<div class="detail-stat-cell"><div class="detail-stat-label">Attempts</div><div class="detail-stat-val">${st.attempts ?? 0} (${st.wrong_count ?? 0} wrong)</div></div>` +
      `<div class="detail-stat-cell"><div class="detail-stat-label">Pain Weight</div><div class="detail-stat-val">${st.pain ?? 0}</div></div>` +
      `<div class="detail-stat-cell"><div class="detail-stat-label">Last Attempt</div><div class="detail-stat-val">${st.last_attempted_at || "Unseen"}</div></div>` +
      `</div>` +
      `<div id="detail-note-slot" style="margin-top:8px;"></div></div>` +
      `<div class="detail-section"><div class="detail-section-title">Related / Recommended Questions</div>` +
      `<div class="detail-related-list">${relRowsHtml}</div></div>`;

    const detailMdFn = (window.PRNoteFocus && window.PRNoteFocus.renderSavedNoteMarkdown) || renderSavedNoteMarkdown;
    const qmdSlot = document.getElementById("detail-qmd-slot");
    if (qmdSlot && d.body_md) {
      qmdSlot.innerHTML = detailMdFn(d.body_md, d.domain);
    }
    const erMdSlot = document.getElementById("detail-er-md-slot");
    if (erMdSlot && d.er_text) {
      erMdSlot.innerHTML = detailMdFn(d.er_text, d.domain);
    }
    const noteSlot = document.getElementById("detail-note-slot");
    if (noteSlot) {
      noteSlot.appendChild(
        createSavedNoteWidget(d.domain, d.qid, st.note || "", () => {
          refreshSavedBankCount();
          if (document.getElementById("tab-saved")?.classList.contains("active")) {
            loadSavedBank();
          }
        })
      );
    }

    bodyEl.querySelectorAll(".btn-rel-detail").forEach((b) => {
      b.addEventListener("click", () => openQuestionDetail(b.dataset.qid, b.dataset.dom));
    });
    bodyEl.querySelectorAll(".btn-rel-cart").forEach((b) => {
      b.addEventListener("click", async () => {
        await addQuestionToCartByDomain(b.dataset.dom, b.dataset.qid);
        setCartIconBtn(b, isItemInCart(b.dataset.dom, b.dataset.qid));
      });
    });
  }

  document.getElementById("btn-detail-close")?.addEventListener("click", () => {
    document.getElementById("question-detail-modal")?.classList.add("hidden");
  });

  // === Minimal + Add Question Modal (markdown-mode domains) ===
  let addQFiles = [];
  let addQErFiles = [];

  function _updateAddQFileStatus() {
    const qs = document.getElementById("add-q-img-status");
    const es = document.getElementById("add-q-er-img-status");
    if (qs) qs.textContent = addQFiles.length ? `${addQFiles.length} image(s): ${addQFiles.map((f) => f.name || "pasted.png").join(", ")}` : "";
    if (es) es.textContent = addQErFiles.length ? `${addQErFiles.length} ER image(s): ${addQErFiles.map((f) => f.name || "er.png").join(", ")}` : "";
  }

  function _openAddQuestionModal() {
    const modal = document.getElementById("add-question-modal");
    if (!modal) return;
    const meta = state.domainMeta[state.domain] || {};
    const profile = meta.profile || {};
    const titleEl = document.getElementById("add-q-title");
    if (titleEl) titleEl.textContent = `Add Question — ${profile.display_name || state.domain}`;

    // Reset inputs
    addQFiles = [];
    addQErFiles = [];
    _updateAddQFileStatus();
    const bodyEl = document.getElementById("add-q-body");
    const erEl = document.getElementById("add-q-er");
    const srcEl = document.getElementById("add-q-source");
    const statusEl = document.getElementById("add-q-status");
    if (bodyEl) bodyEl.value = "";
    if (erEl) erEl.value = "";
    if (srcEl) srcEl.value = "";
    if (statusEl) statusEl.textContent = "";

    // Source datalist
    const dl = document.getElementById("add-q-source-list");
    if (dl) {
      dl.innerHTML = "";
      (profile.sorted_sources || []).forEach((s) => {
        const opt = document.createElement("option");
        opt.value = s;
        dl.appendChild(opt);
      });
    }

    // Syllabus dropdown from state.syllabus or tree
    const sylSel = document.getElementById("add-q-syllabus");
    if (sylSel) {
      sylSel.innerHTML = '<option value="">(None)</option>';
      const treeTopics = (state.syllabus && Array.isArray(state.syllabus.topics)) ? state.syllabus.topics : [];
      treeTopics.forEach((t) => {
        const subs = Array.isArray(t.subtopics) ? t.subtopics : [];
        if (subs.length) {
          subs.forEach((sub) => {
            const o = document.createElement("option");
            o.value = String(sub.id);
            o.textContent = `${sub.id} — ${sub.title || sub.id}`;
            sylSel.appendChild(o);
          });
        } else if (t.id) {
          const o = document.createElement("option");
          o.value = String(t.id);
          o.textContent = `${t.id} — ${t.title || t.id}`;
          sylSel.appendChild(o);
        }
      });
    }

    // Dynamic facet inputs
    const fWrap = document.getElementById("add-q-facets");
    if (fWrap) {
      fWrap.innerHTML = "";
      const facets = Array.isArray(profile.facets) ? profile.facets : [];
      facets.forEach((f) => {
        const lbl = document.createElement("label");
        lbl.textContent = f.label || f.key;
        const explicitOrder = (f.sort && typeof f.sort === "object" && Array.isArray(f.sort.order)) ? f.sort.order : [];
        const options = Array.from(new Set([...explicitOrder, ...(Array.isArray(f.values) ? f.values : [])]));
        if (options.length && f.placement === "primary") {
          const sel = document.createElement("select");
          sel.dataset.facetKey = f.key;
          options.forEach((val) => {
            const o = document.createElement("option");
            o.value = val;
            o.textContent = val;
            sel.appendChild(o);
          });
          lbl.appendChild(sel);
        } else {
          const inp = document.createElement("input");
          inp.type = "text";
          inp.dataset.facetKey = f.key;
          inp.placeholder = options.slice(0, 3).join(", ") || f.label || f.key;
          if (options.length) {
            const fdlId = `add-q-flist-${f.key}`;
            const fdl = document.createElement("datalist");
            fdl.id = fdlId;
            options.forEach((val) => {
              const o = document.createElement("option");
              o.value = val;
              fdl.appendChild(o);
            });
            inp.setAttribute("list", fdlId);
            lbl.appendChild(fdl);
          }
          lbl.appendChild(inp);
        }
        fWrap.appendChild(lbl);
      });
    }
    modal.classList.remove("hidden");
  }

  function _closeAddQuestionModal() {
    document.getElementById("add-question-modal")?.classList.add("hidden");
  }

  document.getElementById("btn-add-question")?.addEventListener("click", _openAddQuestionModal);
  document.getElementById("btn-add-q-close")?.addEventListener("click", _closeAddQuestionModal);
  document.getElementById("btn-add-q-cancel")?.addEventListener("click", _closeAddQuestionModal);
  document.getElementById("add-question-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "add-question-modal") _closeAddQuestionModal();
  });
  document.getElementById("add-q-img-input")?.addEventListener("change", (e) => {
    addQFiles = addQFiles.concat(Array.from(e.target.files || []));
    e.target.value = "";
    _updateAddQFileStatus();
  });
  document.getElementById("add-q-er-img-input")?.addEventListener("change", (e) => {
    addQErFiles = addQErFiles.concat(Array.from(e.target.files || []));
    e.target.value = "";
    _updateAddQFileStatus();
  });
  document.getElementById("add-q-body")?.addEventListener("paste", (e) => {
    const items = (e.clipboardData && e.clipboardData.items) || [];
    let added = 0;
    for (const it of items) {
      if (it.kind === "file" && it.type.startsWith("image/")) {
        const blob = it.getAsFile();
        if (blob) {
          const ext = (blob.type.split("/")[1] || "png").replace("jpeg", "jpg");
          const named = new File([blob], `pasted_${Date.now()}_${added + 1}.${ext}`, { type: blob.type });
          addQFiles.push(named);
          added += 1;
        }
      }
    }
    if (added) _updateAddQFileStatus();
  });
  document.getElementById("add-q-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const statusEl = document.getElementById("add-q-status");
    const saveBtn = document.getElementById("btn-add-q-save");
    const bodyVal = (document.getElementById("add-q-body")?.value || "").trim();
    const erVal = (document.getElementById("add-q-er")?.value || "").trim();
    if (!bodyVal && !addQFiles.length) {
      if (statusEl) statusEl.textContent = "Enter a prompt or attach a chart image.";
      return;
    }
    const facetsObj = {};
    document.querySelectorAll("#add-q-facets [data-facet-key]").forEach((el) => {
      const val = (el.value || "").trim();
      if (val) facetsObj[el.dataset.facetKey] = val;
    });
    const fd = new FormData();
    fd.append("source", (document.getElementById("add-q-source")?.value || "").trim());
    fd.append("primary_syllabus", (document.getElementById("add-q-syllabus")?.value || "").trim());
    fd.append("body_md", bodyVal);
    fd.append("er_text", erVal);
    fd.append("facets_json", JSON.stringify(facetsObj));
    addQFiles.forEach((f) => fd.append("q_images", f));
    addQErFiles.forEach((f) => fd.append("er_images", f));

    if (saveBtn) saveBtn.disabled = true;
    if (statusEl) statusEl.textContent = "Saving...";
    try {
      const res = await fetch(`/api/domains/${encodeURIComponent(state.domain)}/questions`, {
        method: "POST",
        body: fd,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        if (statusEl) statusEl.textContent = data.detail || `Error (${res.status})`;
        return;
      }
      if (statusEl) statusEl.textContent = `Saved ${data.id}`;
      await loadDomains();
      await loadSyllabus();
      if (typeof runQuery === "function") await runQuery();
      setTimeout(() => _closeAddQuestionModal(), 350);
    } catch (err) {
      if (statusEl) statusEl.textContent = `Failed: ${err.message || err}`;
    } finally {
      if (saveBtn) saveBtn.disabled = false;
    }
  });
  document.getElementById("question-detail-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "question-detail-modal") {
      e.target.classList.add("hidden");
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      const focusModal = document.getElementById("note-focus-modal");
      if (focusModal && !focusModal.classList.contains("hidden")) {
        return;
      }
      document.getElementById("offline-sync-modal")?.classList.add("hidden");
      document.getElementById("question-detail-modal")?.classList.add("hidden");
    }
  });

  document.querySelectorAll("#saved-scope-bar [data-saved-scope]").forEach((btn) => {
    btn.addEventListener("click", () => {
      savedScope = btn.dataset.savedScope || "saved";
      document.querySelectorAll("#saved-scope-bar [data-saved-scope]").forEach((b) => {
        b.classList.toggle("active", b.dataset.savedScope === savedScope);
      });
      loadSavedBank();
    });
  });

  initDomains();
})();
