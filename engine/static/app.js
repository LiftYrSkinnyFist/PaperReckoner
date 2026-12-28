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

    const normalizeBareSuperscripts = (tex) =>
      String(tex || "").replace(
        /(^|\$+|\\[ ,;:!]|\\(?:quad|qquad|enspace)|[,;])[ \t]*\^(?=\{|[A-Za-z0-9])/g,
        (m, pre) => `${pre}{}^`
      );

    const mathStore = [];
    const saveMath = (expr) => {
      const idx = mathStore.length;
      mathStore.push(normalizeBareSuperscripts(expr));
      return `@@PR_MATH_${idx}@@`;
    };

    let protectedText = raw.replace(/\$\$([\s\S]+?)\$\$/g, (m) => saveMath(m));
    protectedText = protectedText.replace(/\\\[([\s\S]+?)\\\]/g, (m) => saveMath(m));
    protectedText = protectedText.replace(/\\\(([\s\S]+?)\\\)/g, (m) => saveMath(m));
    protectedText = protectedText.replace(/(^|[^\\])\$(?!\s)([^\n$]+?)(?<!\s)\$/g, (m, pre, body) => {
      return pre + saveMath(`$${body}$`);
    });

    const codeStore = [];
    const saveCode = (seg) => {
      const idx = codeStore.length;
      codeStore.push(seg);
      return `@@PR_CODE_${idx}@@`;
    };
    protectedText = protectedText.replace(/```[\s\S]*?```|~~~[\s\S]*?~~~/g, saveCode);
    protectedText = protectedText.replace(/`[^`\n]+`/g, saveCode);
    protectedText = protectedText.replace(
      /(^|[^\w=\\])==([^\s=](?:[^\n]*?[^\s=])?)==(?![=])/g,
      "$1<mark>$2</mark>"
    );
    protectedText = protectedText.replace(/@@PR_CODE_(\d+)@@/g, (_, idxStr) => codeStore[Number(idxStr)] || "");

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

  function _extractPromptSnippet(rawMd) {
    if (!rawMd) return "";
    const lines = String(rawMd)
      .replace(/\r\r\n/g, "\n")
      .replace(/\r\n/g, "\n")
      .split("\n")
      .map((ln) => ln.replace(/^>+\s*/, "").trim())
      .filter((t) => {
        if (!t) return false;
        if (/^!\[[^\]]*\]\([^)]+\)$/.test(t)) return false;
        if (/^you should spend about\s+\d+\s+minutes? on this task\.?$/i.test(t)) return false;
        if (/^write about the following topic[:.]?$/i.test(t)) return false;
        if (/^give reasons for your answer and include any relevant examples/i.test(t)) return false;
        if (/^write at least\s+\d+\s+words\.?$/i.test(t)) return false;
        return true;
      })
      .map((t) => t.replace(/\*{1,3}([^*]+)\*{1,3}/g, "$1").replace(/`([^`]+)`/g, "$1").replace(/^#+\s*/, ""));
    const s = lines.join(" ").replace(/\s+/g, " ").trim();
    return s.length > 180 ? s.slice(0, 177).trimEnd() + "..." : s;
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
            img_url: opts.img_url || null,
            snippet: opts.snippet || "",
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
            img_url: opts.img_url || null,
            snippet: opts.snippet || "",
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
          const resData = await r.json().catch(() => ({}));
          currentNote = nextVal;
          if (dom === state.domain) {
            if (resData.is_saved) {
              state.bookmarks[qid] = nextVal;
            } else {
              delete state.bookmarks[qid];
            }
            if (typeof resData.count === "number") {
              state.bookmarkCount = Number(resData.count);
              updateBookmarkCountUI();
            }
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
        const resData = await res.json().catch(() => ({}));
        lastSavedNote = val;
        if (resData.is_saved) {
          state.bookmarks[qid] = val;
        } else {
          delete state.bookmarks[qid];
        }
        if (typeof resData.count === "number") {
          state.bookmarkCount = Number(resData.count);
          updateBookmarkCountUI();
        }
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

  const RECENT_DOMAINS_KEY = "pr_recent_domains_v1";
  let dpFocusIdx = -1;
  let dpOrderedIds = [];
  let dpOrganizeMode = false;
  let dpPrefs = { groups: [], domains: {} };
  let dpDraftPrefs = null;

  function clonePrefs(p) {
    return {
      groups: Array.isArray(p?.groups) ? [...p.groups] : [],
      domains: Object.fromEntries(
        Object.entries(p?.domains || {}).map(([k, v]) => [k, { group: String(v?.group || ""), alias: String(v?.alias || "") }])
      ),
    };
  }

  function getDefaultDomainShortLabel(domId) {
    const it = state.domainMeta[domId];
    if (!it) return domId || "";
    return it.short_label || it.profile?.display_name || it.label || domId;
  }

  function getDomainShortLabel(domId) {
    const alias = String(dpPrefs?.domains?.[domId]?.alias || "").trim();
    return alias || getDefaultDomainShortLabel(domId);
  }

  function getDomainCategory(domId) {
    const userGrp = String(dpPrefs?.domains?.[domId]?.group || "").trim();
    if (userGrp && Array.isArray(dpPrefs.groups) && dpPrefs.groups.includes(userGrp)) {
      return userGrp;
    }
    if (Array.isArray(dpPrefs.groups) && dpPrefs.groups.length > 0) {
      return "Uncategorized";
    }
    const it = state.domainMeta[domId];
    const cat = String((it && (it.category || it.profile?.category)) || "").trim();
    if (!cat || ["mcq", "structured", "mixed"].includes(cat.toLowerCase())) return "Uncategorized";
    return cat;
  }

  function getDomainQuestionCount(domId) {
    const it = state.domainMeta[domId];
    if (!it) return 0;
    return Number(it.question_count ?? it.profile?.question_count ?? 0);
  }

  function loadRecentDomains() {
    try {
      const raw = localStorage.getItem(RECENT_DOMAINS_KEY);
      const arr = raw ? JSON.parse(raw) : [];
      return Array.isArray(arr) ? arr.filter((d) => typeof d === "string" && state.domainMeta[d]).slice(0, 4) : [];
    } catch (_) {
      return [];
    }
  }

  function recordRecentDomain(domId) {
    if (!domId) return;
    const prev = loadRecentDomains().filter((d) => d !== domId);
    const next = [domId, ...prev].slice(0, 4);
    try { localStorage.setItem(RECENT_DOMAINS_KEY, JSON.stringify(next)); } catch (_) {}
  }

  function updateDomainPickerTrigger() {
    const lbl = document.getElementById("domain-picker-label");
    const btn = document.getElementById("domain-picker-btn");
    if (!lbl) return;
    const txt = getDomainShortLabel(state.domain);
    lbl.textContent = txt || state.domain || "Select domain";
    if (btn) btn.title = `${state.domain} — ${txt}`;
  }

  function closeDomainPicker() {
    const pop = document.getElementById("domain-picker-popover");
    const btn = document.getElementById("domain-picker-btn");
    const orgBtn = document.getElementById("btn-dp-organize");
    if (pop) pop.classList.add("hidden");
    if (btn) btn.setAttribute("aria-expanded", "false");
    dpOrganizeMode = false;
    if (orgBtn) {
      orgBtn.classList.remove("active");
      orgBtn.setAttribute("aria-pressed", "false");
    }
    document.getElementById("domain-picker-organize")?.classList.add("hidden");
    document.getElementById("domain-picker-grid")?.classList.remove("hidden");
    dpFocusIdx = -1;
  }

  function selectDomainById(domId) {
    const sel = document.getElementById("domain-select");
    if (!sel || !state.domainMeta[domId]) return;
    recordRecentDomain(domId);
    closeDomainPicker();
    if (sel.value !== domId) {
      sel.value = domId;
      sel.dispatchEvent(new Event("change", { bubbles: true }));
    } else {
      updateDomainPickerTrigger();
    }
  }

  function renderDomainPickerList(filterText = "") {
    const grid = document.getElementById("domain-picker-grid");
    const recentEl = document.getElementById("domain-picker-recent");
    if (!grid) return;

    const q = String(filterText || "").trim().toLowerCase();
    const allIds = Object.keys(state.domainMeta);

    // Recent strip (only when not searching)
    if (recentEl) {
      const recents = q ? [] : loadRecentDomains();
      if (recents.length) {
        recentEl.innerHTML = '<span class="dp-recent-title">Recent</span>';
        recents.forEach((domId) => {
          const pill = document.createElement("button");
          pill.type = "button";
          pill.className = "dp-recent-pill" + (domId === state.domain ? " active" : "");
          pill.textContent = getDomainShortLabel(domId);
          pill.title = domId;
          pill.addEventListener("click", () => selectDomainById(domId));
          recentEl.appendChild(pill);
        });
        recentEl.classList.remove("hidden");
      } else {
        recentEl.innerHTML = "";
        recentEl.classList.add("hidden");
      }
    }

    const filtered = allIds.filter((domId) => {
      if (!q) return true;
      const lbl = getDomainShortLabel(domId).toLowerCase();
      const cat = getDomainCategory(domId).toLowerCase();
      return domId.toLowerCase().includes(q) || lbl.includes(q) || cat.includes(q);
    });

    grid.innerHTML = "";
    dpOrderedIds = [];
    if (!filtered.length) {
      grid.innerHTML = '<div class="dp-empty">No matching domains.</div>';
      dpFocusIdx = -1;
      return;
    }

    const userGroups = Array.isArray(dpPrefs.groups) ? dpPrefs.groups : [];
    const catOrder = userGroups.length
      ? [...userGroups, "Uncategorized"]
      : ["CAIE A-Level", "CAIE IGCSE", "Admissions", "Olympiad", "IELTS", "Custom", "Uncategorized"];
    const groups = new Map();
    filtered.forEach((domId) => {
      const cat = getDomainCategory(domId);
      if (!groups.has(cat)) groups.set(cat, []);
      groups.get(cat).push(domId);
    });

    const sortedCats = Array.from(groups.keys()).sort((a, b) => {
      if (a === "Uncategorized" && b !== "Uncategorized") return 1;
      if (b === "Uncategorized" && a !== "Uncategorized") return -1;
      const ia = catOrder.indexOf(a);
      const ib = catOrder.indexOf(b);
      if (ia !== -1 && ib !== -1) return ia - ib;
      if (ia !== -1) return -1;
      if (ib !== -1) return 1;
      return a.localeCompare(b);
    });

    sortedCats.forEach((cat) => {
      const sec = document.createElement("div");
      const title = document.createElement("div");
      title.className = "dp-cat-title";
      title.textContent = cat;
      const itemsWrap = document.createElement("div");
      itemsWrap.className = "dp-cat-items";

      groups.get(cat).sort((a, b) => a.localeCompare(b)).forEach((domId) => {
        const idx = dpOrderedIds.length;
        dpOrderedIds.push(domId);
        const btn = document.createElement("button");
        btn.type = "button";
        btn.role = "option";
        btn.dataset.domId = domId;
        btn.dataset.dpIdx = String(idx);
        btn.className = "dp-item" + (domId === state.domain ? " active" : "");
        btn.title = `${domId} — ${getDomainShortLabel(domId)}`;
        const nameSpan = document.createElement("span");
        nameSpan.className = "dp-item-label";
        nameSpan.textContent = getDomainShortLabel(domId);
        const cntSpan = document.createElement("span");
        cntSpan.className = "dp-item-count";
        cntSpan.textContent = String(getDomainQuestionCount(domId));
        btn.append(nameSpan, cntSpan);
        btn.addEventListener("click", () => selectDomainById(domId));
        itemsWrap.appendChild(btn);
      });

      sec.append(title, itemsWrap);
      grid.appendChild(sec);
    });

    if (dpFocusIdx >= dpOrderedIds.length) dpFocusIdx = dpOrderedIds.length - 1;
    syncDomainPickerFocus();
  }

  function syncDomainPickerFocus() {
    document.querySelectorAll("#domain-picker-grid .dp-item").forEach((el) => {
      const isF = Number(el.dataset.dpIdx) === dpFocusIdx;
      el.classList.toggle("focused", isF);
      if (isF) el.scrollIntoView({ block: "nearest" });
    });
  }

  function renderDomainOrganizeView() {
    const orgEl = document.getElementById("domain-picker-organize");
    if (!orgEl) return;
    if (!dpDraftPrefs) dpDraftPrefs = clonePrefs(dpPrefs);
    const draft = dpDraftPrefs;
    orgEl.innerHTML = "";

    // Groups section
    const gSec = document.createElement("div");
    const gTitle = document.createElement("div");
    gTitle.className = "dp-org-sec-title";
    gTitle.textContent = "Custom Groups";
    gSec.appendChild(gTitle);

    const newRow = document.createElement("div");
    newRow.className = "dp-org-new-grp-row";
    const newInp = document.createElement("input");
    newInp.type = "text";
    newInp.id = "dp-org-new-group-input";
    newInp.placeholder = "+ New group...";
    const addBtn = document.createElement("button");
    addBtn.type = "button";
    addBtn.id = "dp-org-add-group-btn";
    addBtn.className = "dp-org-icon-btn dp-org-add-btn";
    addBtn.title = "Add Group";
    addBtn.setAttribute("aria-label", "Add Group");
    addBtn.innerHTML = '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/></svg>';
    const doAddGroup = () => {
      const name = newInp.value.trim();
      if (!name || name.toLowerCase() === "uncategorized" || draft.groups.includes(name)) return;
      draft.groups.push(name);
      renderDomainOrganizeView();
    };
    addBtn.addEventListener("click", doAddGroup);
    newInp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        doAddGroup();
      }
    });
    newRow.append(newInp, addBtn);
    gSec.appendChild(newRow);

    if (draft.groups.length) {
      const gList = document.createElement("div");
      gList.className = "dp-org-groups-list";
      draft.groups.forEach((gName, gi) => {
        const row = document.createElement("div");
        row.className = "dp-org-grp-row";
        const nameEl = document.createElement("span");
        nameEl.className = "dp-org-grp-name";
        nameEl.textContent = gName;

        const upBtn = document.createElement("button");
        upBtn.type = "button";
        upBtn.className = "dp-org-icon-btn";
        upBtn.title = "Move Up";
        upBtn.textContent = "↑";
        upBtn.disabled = gi === 0;
        upBtn.addEventListener("click", () => {
          if (gi <= 0) return;
          const tmp = draft.groups[gi - 1];
          draft.groups[gi - 1] = draft.groups[gi];
          draft.groups[gi] = tmp;
          renderDomainOrganizeView();
        });

        const dnBtn = document.createElement("button");
        dnBtn.type = "button";
        dnBtn.className = "dp-org-icon-btn";
        dnBtn.title = "Move Down";
        dnBtn.textContent = "↓";
        dnBtn.disabled = gi === draft.groups.length - 1;
        dnBtn.addEventListener("click", () => {
          if (gi >= draft.groups.length - 1) return;
          const tmp = draft.groups[gi + 1];
          draft.groups[gi + 1] = draft.groups[gi];
          draft.groups[gi] = tmp;
          renderDomainOrganizeView();
        });

        const renBtn = document.createElement("button");
        renBtn.type = "button";
        renBtn.className = "dp-org-icon-btn";
        renBtn.title = "Rename Group";
        renBtn.innerHTML = ICON_EDIT;
        renBtn.addEventListener("click", () => {
          const next = window.prompt("Rename group:", gName);
          const trimmed = String(next || "").trim();
          if (!trimmed || trimmed === gName || trimmed.toLowerCase() === "uncategorized" || draft.groups.includes(trimmed)) return;
          draft.groups[gi] = trimmed;
          Object.keys(draft.domains).forEach((dk) => {
            if (draft.domains[dk].group === gName) draft.domains[dk].group = trimmed;
          });
          renderDomainOrganizeView();
        });

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "dp-org-icon-btn del";
        delBtn.title = "Delete Group";
        delBtn.innerHTML = ICON_REMOVE;
        delBtn.addEventListener("click", () => {
          draft.groups.splice(gi, 1);
          Object.keys(draft.domains).forEach((dk) => {
            if (draft.domains[dk].group === gName) draft.domains[dk].group = "";
          });
          renderDomainOrganizeView();
        });

        row.append(nameEl, upBtn, dnBtn, renBtn, delBtn);
        gList.appendChild(row);
      });
      gSec.appendChild(gList);
    }
    orgEl.appendChild(gSec);

    // Domains assignment section
    const dSec = document.createElement("div");
    const dTitle = document.createElement("div");
    dTitle.className = "dp-org-sec-title";
    dTitle.textContent = "Domains (Alias & Group)";
    dSec.appendChild(dTitle);

    const dList = document.createElement("div");
    dList.className = "dp-org-dom-list";
    Object.keys(state.domainMeta).sort((a, b) => a.localeCompare(b)).forEach((domId) => {
      const entry = draft.domains[domId] || { group: "", alias: "" };
      const row = document.createElement("div");
      row.className = "dp-org-dom-row";
      row.dataset.domId = domId;

      const idEl = document.createElement("span");
      idEl.className = "dp-org-dom-id";
      idEl.textContent = domId;
      idEl.title = domId;

      const aliasInp = document.createElement("input");
      aliasInp.type = "text";
      aliasInp.className = "dp-org-alias-input";
      aliasInp.placeholder = getDefaultDomainShortLabel(domId);
      aliasInp.value = entry.alias || "";
      aliasInp.addEventListener("input", () => {
        if (!draft.domains[domId]) draft.domains[domId] = { group: "", alias: "" };
        draft.domains[domId].alias = aliasInp.value;
      });

      const grpSel = document.createElement("select");
      grpSel.className = "dp-org-grp-select";
      const uncOpt = document.createElement("option");
      uncOpt.value = "";
      uncOpt.textContent = "Uncategorized";
      grpSel.appendChild(uncOpt);
      draft.groups.forEach((gn) => {
        const o = document.createElement("option");
        o.value = gn;
        o.textContent = gn;
        grpSel.appendChild(o);
      });
      grpSel.value = draft.groups.includes(entry.group) ? entry.group : "";
      grpSel.addEventListener("change", () => {
        if (!draft.domains[domId]) draft.domains[domId] = { group: "", alias: "" };
        draft.domains[domId].group = grpSel.value;
      });

      row.append(idEl, aliasInp, grpSel);
      dList.appendChild(row);
    });
    dSec.appendChild(dList);
    orgEl.appendChild(dSec);

    // Footer
    const footer = document.createElement("div");
    footer.className = "dp-org-footer";
    const statusEl = document.createElement("span");
    statusEl.className = "dp-org-status";
    statusEl.textContent = "Saved locally in user_data/domain_prefs.json";
    const doneBtn = document.createElement("button");
    doneBtn.type = "button";
    doneBtn.id = "dp-org-done-btn";
    doneBtn.className = "btn sm primary";
    doneBtn.textContent = "Done";
    doneBtn.addEventListener("click", async () => {
      doneBtn.disabled = true;
      statusEl.textContent = "Saving...";
      try {
        const res = await fetch("/api/domains/prefs", {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(draft),
        });
        if (!res.ok) {
          statusEl.textContent = `Save failed (${res.status})`;
          doneBtn.disabled = false;
          return;
        }
        dpPrefs = await res.json();
        dpDraftPrefs = null;
        setDomainOrganizeMode(false);
        updateDomainPickerTrigger();
        renderDomainPickerList(document.getElementById("domain-picker-search")?.value || "");
      } catch (err) {
        statusEl.textContent = `Save failed: ${err && err.message ? err.message : err}`;
        doneBtn.disabled = false;
      }
    });
    footer.append(statusEl, doneBtn);
    orgEl.appendChild(footer);
  }

  function setDomainOrganizeMode(enabled) {
    dpOrganizeMode = Boolean(enabled);
    const orgBtn = document.getElementById("btn-dp-organize");
    const orgEl = document.getElementById("domain-picker-organize");
    const gridEl = document.getElementById("domain-picker-grid");
    const recEl = document.getElementById("domain-picker-recent");
    if (orgBtn) {
      orgBtn.classList.toggle("active", dpOrganizeMode);
      orgBtn.setAttribute("aria-pressed", dpOrganizeMode ? "true" : "false");
    }
    if (dpOrganizeMode) {
      dpDraftPrefs = clonePrefs(dpPrefs);
      if (gridEl) gridEl.classList.add("hidden");
      if (recEl) recEl.classList.add("hidden");
      if (orgEl) orgEl.classList.remove("hidden");
      renderDomainOrganizeView();
    } else {
      dpDraftPrefs = null;
      if (orgEl) orgEl.classList.add("hidden");
      if (gridEl) gridEl.classList.remove("hidden");
      renderDomainPickerList(document.getElementById("domain-picker-search")?.value || "");
    }
  }

  function openDomainPicker() {
    const pop = document.getElementById("domain-picker-popover");
    const btn = document.getElementById("domain-picker-btn");
    const inp = document.getElementById("domain-picker-search");
    if (!pop || !btn) return;
    dpFocusIdx = -1;
    if (inp) inp.value = "";
    setDomainOrganizeMode(false);
    pop.classList.remove("hidden");
    btn.setAttribute("aria-expanded", "true");
    if (inp) setTimeout(() => inp.focus(), 0);
  }

  let domainPickerBound = false;
  function bindDomainPickerEvents() {
    if (domainPickerBound) return;
    domainPickerBound = true;
    const btn = document.getElementById("domain-picker-btn");
    const pop = document.getElementById("domain-picker-popover");
    const inp = document.getElementById("domain-picker-search");
    const orgBtn = document.getElementById("btn-dp-organize");
    if (btn && pop) {
      pop.addEventListener("click", (e) => e.stopPropagation());
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        if (pop.classList.contains("hidden")) openDomainPicker();
        else closeDomainPicker();
      });
    }
    if (orgBtn) {
      orgBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        setDomainOrganizeMode(!dpOrganizeMode);
      });
    }
    if (inp) {
      inp.addEventListener("input", () => {
        dpFocusIdx = 0;
        renderDomainPickerList(inp.value);
      });
      inp.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
          e.preventDefault();
          closeDomainPicker();
          btn?.focus();
        } else if (e.key === "ArrowDown") {
          e.preventDefault();
          if (dpOrderedIds.length) {
            dpFocusIdx = dpFocusIdx < dpOrderedIds.length - 1 ? dpFocusIdx + 1 : 0;
            syncDomainPickerFocus();
          }
        } else if (e.key === "ArrowUp") {
          e.preventDefault();
          if (dpOrderedIds.length) {
            dpFocusIdx = dpFocusIdx > 0 ? dpFocusIdx - 1 : dpOrderedIds.length - 1;
            syncDomainPickerFocus();
          }
        } else if (e.key === "Enter") {
          e.preventDefault();
          const targetId = dpOrderedIds[dpFocusIdx >= 0 ? dpFocusIdx : 0];
          if (targetId) selectDomainById(targetId);
        }
      });
    }
    document.addEventListener("click", (e) => {
      const root = document.getElementById("domain-picker");
      if (root && !root.contains(e.target)) closeDomainPicker();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") closeDomainPicker();
    });
  }

  async function initDomains() {
    try {
      const bRes = await fetch("/api/build");
      if (!bRes.ok) {
        state.serverOutdated = true;
      } else {
        const bData = await bRes.json().catch(() => ({}));
        state.serverOutdated = Number(bData.image_protocol || 0) < 2;
      }
      if (state.serverOutdated) {
        const stEl = document.getElementById("rescan-status");
        if (stEl) stEl.textContent = "Server outdated - restart PaperReckoner";
      }
    } catch (_) {
      state.serverOutdated = true;
    }
    const res = await fetch("/api/domains");
    if (!res.ok) {
      await loadSyllabus();
      return;
    }
    const data = await res.json();
    if (data.prefs && typeof data.prefs === "object") {
      dpPrefs = clonePrefs(data.prefs);
    }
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
    bindDomainPickerEvents();
    updateDomainPickerTrigger();
    renderDomainPickerList("");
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
      const sf = profile.source_filter;
      if (sf && sf.enabled && Array.isArray(sf.display_options) && sf.display_options.length && moreWrap) {
        const lbl = document.createElement("label");
        lbl.textContent = sf.label || "Source";
        const sel = document.createElement("select");
        sel.id = "q-source-filter";
        sel.className = "dynamic-facet-select";
        sel.dataset.facetKey = "source";
        sel.dataset.placement = "more";
        const anyOpt = document.createElement("option");
        anyOpt.value = "";
        anyOpt.textContent = "Any";
        sel.appendChild(anyOpt);
        sf.display_options.forEach((opt) => {
          const o = document.createElement("option");
          o.value = String(opt.value || "");
          const cnt = opt.count !== undefined ? ` (${opt.count})` : "";
          o.textContent = `${opt.label || opt.value}${cnt}`;
          sel.appendChild(o);
        });
        sel.addEventListener("change", () => {
          updateMoreFiltersSummary();
          loadSyllabus();
        });
        lbl.appendChild(sel);
        moreWrap.appendChild(lbl);
      }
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
        anyOpt.textContent = f.default_label || "Any";
        sel.appendChild(anyOpt);
        const vLabels = f.value_labels && typeof f.value_labels === "object" ? f.value_labels : {};
        vals.forEach((v) => {
          const o = document.createElement("option");
          o.value = String(v);
          const disp = vLabels[String(v)] || String(v);
          const cnt = f.counts && f.counts[v] !== undefined ? ` (${f.counts[v]})` : "";
          o.textContent = `${disp}${cnt}`;
          sel.appendChild(o);
        });
        sel.addEventListener("change", () => {
          updateMoreFiltersSummary();
          if (f.placement === "primary") {
            loadSyllabus();
          }
        });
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

      const showPaperVariant = controls.show_paper_variant !== undefined ? Boolean(controls.show_paper_variant) : isStructured;
      const showQNum = controls.show_question_number !== undefined ? Boolean(controls.show_question_number) : isStructured;
      const showPrimaryOnly = controls.show_primary_only !== undefined ? Boolean(controls.show_primary_only) : !skipSyl;
      const showYearFilter = controls.show_year_filter !== undefined ? Boolean(controls.show_year_filter) : true;

      document.getElementById("q-syllabus-wrap")?.classList.toggle("hidden", skipSyl);
      document.getElementById("structured-filters-wrap")?.classList.toggle("hidden", !(showPaperVariant || showQNum));
      document.getElementById("q-primary-wrap")?.classList.toggle("hidden", !showPrimaryOnly);
      document.getElementById("q-year-wrap")?.classList.toggle("hidden", !showYearFilter);
      document.getElementById("q-format-wrap")?.classList.toggle("hidden", isStructured);
      if (!showPrimaryOnly) {
        const pChk = document.getElementById("q-primary-only");
        if (pChk) pChk.checked = false;
      }
      if (!showYearFilter) {
        const yInp = document.getElementById("q-year");
        if (yInp) yInp.value = "";
      }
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
      recordRecentDomain(state.domain);
      updateDomainPickerTrigger();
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
    if (document.getElementById("q-primary-only")?.checked) cntQuery.push("primary_only=true");
    const activeFacets = getSelectedDynamicFacets() || {};
    if (Object.keys(activeFacets).length) {
      cntQuery.push(`facets=${encodeURIComponent(JSON.stringify(activeFacets))}`);
    }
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
      // Normalize any split/empty consecutive blockquotes in .qbody into one continuous box
      const qbodyEl = card.querySelector(".qbody");
      if (qbodyEl) {
        qbodyEl.classList.add("md-stem");
        const children = Array.from(qbodyEl.children);
        let activeBq = null;
        for (const el of children) {
          if (el.tagName === "BLOCKQUOTE") {
            const hasContent = Boolean(el.textContent && el.textContent.trim()) || Boolean(el.querySelector("img, table, ul, ol"));
            if (!activeBq) {
              if (hasContent) {
                activeBq = el;
              } else {
                el.remove();
              }
            } else {
              if (hasContent) {
                while (el.firstChild) activeBq.appendChild(el.firstChild);
              }
              el.remove();
            }
          } else {
            activeBq = null;
          }
        }
      }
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
      if (data.prefs && typeof data.prefs === "object") {
        dpPrefs = clonePrefs(data.prefs);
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
      updateDomainPickerTrigger();
      renderDomainPickerList(document.getElementById("domain-picker-search")?.value || "");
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
  document.getElementById("q-primary-only")?.addEventListener("change", () => {
    loadSyllabus();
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
      const rawText = await res.text();
      let data = null;
      if (rawText) {
        try {
          data = JSON.parse(rawText);
        } catch (_) {
          data = null;
        }
      }
      if (!res.ok) {
        const msg = (data && data.detail)
          ? data.detail
          : (rawText ? rawText.replace(/\s+/g, " ").trim().slice(0, 160) : res.statusText || "Request failed");
        status.textContent = `Error (${res.status}): ${msg}`;
        return;
      }
      if (!data) {
        status.textContent = `Error (${res.status}): Invalid JSON response`;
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
        ((!m.has_q_crop && m.body_md)
          ? `<div class="locate-preview md-note md-stem"></div>`
          : `<div class="locate-preview"><img src="${m.q_img_url || `/assets/${mDom}/q_crops/${m.id}.png`}" alt="${m.id}" style="width:100%;max-width:900px;height:auto;display:block;"></div>`);
      if (!m.has_q_crop && m.body_md) {
        const locPrev = card.querySelector(".locate-preview");
        const locMdFn = (window.PRNoteFocus && window.PRNoteFocus.renderSavedNoteMarkdown) || renderSavedNoteMarkdown;
        if (locPrev && typeof locMdFn === "function") {
          locPrev.innerHTML = locMdFn(m.body_md, mDom);
        }
      }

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
      const isDark = document.documentElement.getAttribute("data-theme") === "dark";
      const cellBorder = isDark ? "#191919" : "#ffffff";
      const emptyFill = isDark ? "#222222" : "#f3f4f6";
      const axisText = isDark ? "#cfcfcf" : "#374151";
      const tipBg = isDark ? "#202020" : "#ffffff";
      const tipBorder = isDark ? "#383838" : "#d1d5db";
      const tipText = isDark ? "#eaeaea" : "#111827";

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

      const targetH = Math.max(220, chapters.length * 56 + 32);
      wrap.style.height = `${targetH}px`;
      painState.painChart.resize();

      const heatData = [];
      chapters.forEach((ch, yIdx) => {
        const rowItems = byChap.get(ch);
        for (let xIdx = 0; xIdx < maxCols; xIdx++) {
          if (xIdx < rowItems.length) {
            const [code, w] = rowItems[xIdx];
            const rgb = ylOrRdRgb(w, maxVal);
            const txtColor = contrastColor(rgb);
            heatData.push({
              value: [xIdx, yIdx, w],
              code,
              pain: w,
              itemStyle: { color: rgbHex(rgb), borderColor: cellBorder, borderWidth: 6, borderRadius: 4 },
              label: {
                show: true,
                formatter: `{code|${code}}\n{score|${w.toFixed(1)}}`,
                rich: {
                  code: { color: txtColor, fontSize: 11.5, fontWeight: 600, lineHeight: 15, align: "center" },
                  score: { color: txtColor, fontSize: 11, fontWeight: 500, lineHeight: 14, align: "center" },
                },
              },
            });
          } else {
            heatData.push({
              value: [xIdx, yIdx, null],
              code: null,
              itemStyle: { color: emptyFill, borderColor: cellBorder, borderWidth: 6, borderRadius: 4 },
              label: { show: false },
            });
          }
        }
      });

      painState.painChart.setOption(
        {
          animationDuration: 350,
          grid: { left: 66, right: 16, top: 16, bottom: 16 },
          tooltip: {
            backgroundColor: tipBg,
            borderColor: tipBorder,
            borderWidth: 1,
            textStyle: { color: tipText, fontSize: 12 },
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
            axisLabel: { color: axisText, fontWeight: "bold", fontSize: 11.5, margin: 12 },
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
      wrap.style.height = "";
      painState.painChart.resize();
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

  if (typeof MutationObserver !== "undefined") {
    new MutationObserver(() => {
      if (painState.viewMode === "matrix" && painState.data) {
        renderTopicPainChart(painState.data);
      }
    }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  }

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
    } else if (savedState.sort === "updated") {
      list.sort((a, b) => String(b.updated_at || b.created_at || "").localeCompare(String(a.updated_at || a.created_at || "")) || a.qid.localeCompare(b.qid));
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

      const meta = document.createElement("div");
      meta.className = "saved-meta";
      const topLine = document.createElement("div");
      topLine.className = "saved-meta-top";
      topLine.innerHTML = `<strong class="saved-qid-link" title="Open details">${it.qid}</strong> <span class="dom-tag">${it.domain}</span> <span class="muted">${it.syllabus_primary || ""}</span>`;
      const qidLink = topLine.querySelector(".saved-qid-link");
      if (qidLink) qidLink.onclick = () => openQuestionDetail(it.qid, it.domain);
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
            img_url: it.img_url || null,
            snippet: it.snippet || "",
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
      row.append(chk, meta, btns);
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
      metaEditor.innerHTML = "";
    }
    document.getElementById("edit-question-modal")?.classList.add("hidden");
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
      const editModal = document.getElementById("edit-question-modal");
      const editTitle = document.getElementById("edit-q-title");
      const editBadge = document.getElementById("edit-q-domain-badge");
      const footerStatus = document.getElementById("meta-edit-status");
      editMetaBtn.classList.remove("hidden");
      editMetaBtn.onclick = async () => {
        const sch = await getDomainSchemaCached(d.domain);
        if (!sch) return;
        const sylItems = sch.syllabus_items || [];
        const titleMap = {};
        sylItems.forEach((it) => { titleMap[it.code] = it.title; });
        const curSyl = (d.syllabus || []).slice();
        let primVal = curSyl[0] || "";
        let secVals = curSyl.slice(1);

        const domProfile = (state.domainMeta[d.domain] || {}).profile || {};
        const isPureMarkdown = d.has_locked_crop === false && String(domProfile.effective_render_mode || "").toLowerCase() === "markdown";
        const hasDomTemplates = Boolean(domProfile.prompt_templates && domProfile.prompt_templates.variants);
        const roAlso = (d.also_in && d.also_in.length) ? `Also in: ${d.also_in.join(", ")}` : "";
        if (editTitle) editTitle.textContent = `Edit Question — ${d.qid}`;
        if (editBadge) editBadge.textContent = d.domain;
        if (footerStatus) footerStatus.textContent = "";

        metaEditor.innerHTML =
          `<div class="edit-q-section">` +
          (roAlso ? `<div class="detail-meta-ro"><span>${escapeHtmlText(roAlso)}</span></div>` : "") +
          `<div class="detail-meta-grid">` +
          (!sch.skip_syllabus
            ? `<div><label>Primary Syllabus<input id="meta-edit-prim" list="meta-edit-syl-list" value="${escapeHtmlText(primVal ? (titleMap[primVal] ? `${primVal} - ${titleMap[primVal]}` : primVal) : "")}" placeholder="Search code or title..."></label><datalist id="meta-edit-syl-list">${sylItems.map((it) => `<option value="${escapeHtmlText(it.code)} - ${escapeHtmlText(it.title)}"></option>`).join("")}</datalist></div>` +
              `<div><label>Secondary Syllabus<div id="meta-edit-sec-chips" class="saved-chip-row" style="margin:2px 0;"></div><select id="meta-edit-sec-add"><option value="">+ Add secondary...</option>${sylItems.map((it) => `<option value="${escapeHtmlText(it.code)}">${escapeHtmlText(it.code)} - ${escapeHtmlText(it.title.slice(0, 60))}</option>`).join("")}</select></label></div>`
            : "") +
          (isPureMarkdown
            ? `<div><label>Source<input id="meta-edit-source" type="text" list="meta-edit-source-list" value="${escapeHtmlText(d.source || "")}" placeholder="e.g. c21 / specimen / recall / custom"></label><datalist id="meta-edit-source-list"></datalist></div>` +
              `<div><label>Topic<input id="meta-edit-topic" type="text" value="${escapeHtmlText(d.topic || "")}" placeholder="Optional topic..."></label></div>`
            : "") +
          (sch.format_type !== "structured"
            ? `<div><label>Answer Key<input id="meta-edit-ans" type="text" value="${escapeHtmlText(d.answer || "")}" placeholder="e.g. B or B/C"></label></div>`
            : "") +
          (sch.supports_out_of_spec
            ? `<div style="padding-top:18px;"><label class="inline-check"><input id="meta-edit-oos" type="checkbox" ${d.out_of_spec ? "checked" : ""}><span>Out of Spec (EXT)</span></label></div>`
            : "") +
          `</div></div>` +
          (isPureMarkdown
            ? `<div class="edit-q-section">` +
              `<div class="add-q-toolbar">` +
              `<span class="add-q-lbl-title">Question Prompt (<code>body_md</code>)</span>` +
              `<div class="add-q-toolbar-right">` +
              (hasDomTemplates ? `<label class="add-q-toggle-lbl"><input id="meta-edit-use-tpl" type="checkbox" checked><span>Use Exam Box Template</span></label>` : "") +
              `<div class="add-q-mode-tabs"><button id="meta-body-tab-edit" type="button" class="btn sm active">Edit</button><button id="meta-body-tab-preview" type="button" class="btn sm">Preview</button></div>` +
              `</div></div>` +
              `<textarea id="meta-edit-body" rows="8">${escapeHtmlText(d.body_md || "")}</textarea>` +
              `<div id="meta-edit-body-preview" class="md-note md-stem detail-qmd add-q-preview hidden"></div>` +
              `<div class="add-q-attach-row"><label class="btn sm add-q-file-lbl">Attach Chart / Figure Image<input id="meta-q-img-input" type="file" accept="image/*" multiple hidden></label></div>` +
              `<div id="meta-q-img-strip" class="img-attach-strip"></div>` +
              `</div>` +
              `<div class="edit-q-section">` +
              `<div class="add-q-toolbar">` +
              `<span class="add-q-lbl-title">Mark Scheme / Answer (<code>ms_md</code>, optional)</span>` +
              `<div class="add-q-toolbar-right"><div class="add-q-mode-tabs"><button id="meta-ms-tab-edit" type="button" class="btn sm active">Edit</button><button id="meta-ms-tab-preview" type="button" class="btn sm">Preview</button></div></div>` +
              `</div>` +
              `<textarea id="meta-edit-ms" rows="4" placeholder="Optional plain Markdown mark scheme / answer...">${escapeHtmlText(d.ms_md || "")}</textarea>` +
              `<div id="meta-edit-ms-preview" class="md-note add-q-preview hidden"></div>` +
              `</div>`
            : "") +
          `<div class="edit-q-section">` +
          `<div class="add-q-toolbar">` +
          `<span class="add-q-lbl-title">Examiner's Report (<code>er_md</code>, optional)</span>` +
          `<div class="add-q-toolbar-right"><div class="add-q-mode-tabs"><button id="meta-er-tab-edit" type="button" class="btn sm active">Edit</button><button id="meta-er-tab-preview" type="button" class="btn sm">Preview</button></div></div>` +
          `</div>` +
          `<textarea id="meta-edit-er" rows="8" placeholder="Optional plain Markdown Examiner's Report...">${escapeHtmlText(d.er_md || d.er_text || "")}</textarea>` +
          `<div id="meta-edit-er-preview" class="md-note md-er add-q-preview hidden"></div>` +
          (isPureMarkdown
            ? `<div class="add-q-attach-row"><label class="btn sm add-q-file-lbl">Attach / Replace ER Screenshot (optional)<input id="meta-er-img-input" type="file" accept="image/*" multiple hidden></label></div>` +
              `<div id="meta-er-img-strip" class="img-attach-strip"></div>`
            : "") +
          `</div>`;

        const detailRenderFn = (window.PRNoteFocus && window.PRNoteFocus.renderSavedNoteMarkdown) || renderSavedNoteMarkdown;
        function _formatMetaBodyIfNeeded(rawStr) {
          const text = String(rawStr || "").replace(/\r\r\n/g, "\n").replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
          const useTpl = Boolean(document.getElementById("meta-edit-use-tpl")?.checked);
          if (!useTpl || !hasDomTemplates || !text) return text;
          const pt = domProfile.prompt_templates;
          const vKeys = Object.keys(pt.variants || {});
          let vKey = "";
          if (pt.facet_key && _isSyllabusPrimaryMode(domProfile)) {
            const pCode = parsePrimCode(document.getElementById("meta-edit-prim")?.value);
            const drv = _deriveFacetsFromSyllabus(pCode, domProfile);
            vKey = String(drv[pt.facet_key] || "").trim();
          }
          if (!vKey || !pt.variants[vKey]) {
            vKey = (pt.default_variant && pt.variants[pt.default_variant]) ? pt.default_variant : (vKeys.find((k) => pt.variants[k]?.intro) || vKeys[0] || "");
          }
          const variant = vKey ? pt.variants[vKey] : null;
          if (!variant) return text;
          return _applyPromptTemplateToText(text, variant);
        }

        function _bindMetaToggle(taId, pvId, editBtnId, pvBtnId, formatterFn, emptyMsg, getPendingFn) {
          const ta = document.getElementById(taId);
          const pv = document.getElementById(pvId);
          const bEdit = document.getElementById(editBtnId);
          const bPrev = document.getElementById(pvBtnId);
          if (!ta || !pv || !bEdit || !bPrev) return () => {};
          const setMode = (isPv) => {
            if (isPv) {
              const rawTxt = formatterFn ? formatterFn(ta.value) : ta.value;
              const pendingList = typeof getPendingFn === "function" ? getPendingFn() : [];
              const resolvedTxt = _resolvePendingImagesInText(rawTxt, pendingList);
              const orphans = _getOrphanPendingImages(rawTxt, pendingList);
              let html = resolvedTxt && resolvedTxt.trim() ? detailRenderFn(resolvedTxt, d.domain) : "";
              if (orphans.length) {
                html += orphans
                  .map((e) => `<img class="md-inline-img" src="${e.url}" alt="${escapeHtmlText(e.file?.name || "image")}">`)
                  .join("");
              }
              pv.innerHTML = html || `<span class="muted">${emptyMsg}</span>`;
              ta.classList.add("hidden");
              pv.classList.remove("hidden");
              bEdit.classList.remove("active");
              bPrev.classList.add("active");
            } else {
              ta.classList.remove("hidden");
              pv.classList.add("hidden");
              bEdit.classList.add("active");
              bPrev.classList.remove("active");
            }
          };
          bEdit.addEventListener("click", () => setMode(false));
          bPrev.addEventListener("click", () => setMode(true));
          return setMode;
        }

        const metaQExisting = isPureMarkdown ? (d.q_images || []).map((x) => ({ ...x })) : [];
        const metaQRemoved = [];
        const metaQPending = []; // { file, url, token }
        const metaErExisting = isPureMarkdown ? (d.er_crops || []).map((x) => ({ ...x })) : [];
        const metaErRemoved = [];
        const metaErPending = []; // { file, url, token }

        const setMetaBodyMode = _bindMetaToggle("meta-edit-body", "meta-edit-body-preview", "meta-body-tab-edit", "meta-body-tab-preview", _formatMetaBodyIfNeeded, "No prompt content yet.", () => metaQPending);
        const setMetaMsMode = _bindMetaToggle("meta-edit-ms", "meta-edit-ms-preview", "meta-ms-tab-edit", "meta-ms-tab-preview", null, "No Mark Scheme / Answer to preview yet.");
        const setMetaErMode = _bindMetaToggle("meta-edit-er", "meta-edit-er-preview", "meta-er-tab-edit", "meta-er-tab-preview", _formatErWithTemplate, "No Examiner's Report to preview yet.", () => metaErPending);
        document.getElementById("meta-edit-use-tpl")?.addEventListener("change", () => {
          if (!document.getElementById("meta-edit-body-preview")?.classList.contains("hidden")) setMetaBodyMode(true);
        });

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

        function _revokeMetaPending() {
          metaQPending.forEach((e) => { try { URL.revokeObjectURL(e.url); } catch (_) {} });
          metaErPending.forEach((e) => { try { URL.revokeObjectURL(e.url); } catch (_) {} });
          metaQPending.length = 0;
          metaErPending.length = 0;
        }
        function _syncMetaStrips() {
          _renderAttachStrip(
            document.getElementById("meta-q-img-strip"),
            metaQExisting,
            metaQPending,
            (idx) => {
              const [rem] = metaQExisting.splice(idx, 1);
              if (rem && rem.ref) {
                metaQRemoved.push(rem.ref);
                _removeImageTokenFromText(document.getElementById("meta-edit-body"), rem.ref);
              }
              _syncMetaStrips();
            },
            (idx) => {
              const [rem] = metaQPending.splice(idx, 1);
              if (rem) {
                if (rem.token) _removeImageTokenFromText(document.getElementById("meta-edit-body"), `pending:${rem.token}`);
                if (rem.url) { try { URL.revokeObjectURL(rem.url); } catch (_) {} }
              }
              _syncMetaStrips();
            }
          );
          _renderAttachStrip(
            document.getElementById("meta-er-img-strip"),
            metaErExisting,
            metaErPending,
            (idx) => {
              const [rem] = metaErExisting.splice(idx, 1);
              if (rem && rem.ref) {
                metaErRemoved.push(rem.ref);
                _removeImageTokenFromText(document.getElementById("meta-edit-er"), rem.ref);
              }
              _syncMetaStrips();
            },
            (idx) => {
              const [rem] = metaErPending.splice(idx, 1);
              if (rem) {
                if (rem.token) _removeImageTokenFromText(document.getElementById("meta-edit-er"), `pending:${rem.token}`);
                if (rem.url) { try { URL.revokeObjectURL(rem.url); } catch (_) {} }
              }
              _syncMetaStrips();
            }
          );
          if (!document.getElementById("meta-edit-body-preview")?.classList.contains("hidden")) setMetaBodyMode(true);
          if (!document.getElementById("meta-edit-er-preview")?.classList.contains("hidden")) setMetaErMode(true);
        }
        if (isPureMarkdown) {
          _buildSourceDatalist(document.getElementById("meta-edit-source-list"), domProfile);
          _syncMetaStrips();
          document.getElementById("meta-q-img-input")?.addEventListener("change", (ev) => {
            const ta = document.getElementById("meta-edit-body");
            Array.from(ev.target.files || []).forEach((file) => {
              const token = _makePendingToken();
              metaQPending.push({ file, url: URL.createObjectURL(file), token });
              _insertAtCursor(ta, `![image](pending:${token})`);
            });
            ev.target.value = "";
            _syncMetaStrips();
          });
          document.getElementById("meta-er-img-input")?.addEventListener("change", (ev) => {
            const ta = document.getElementById("meta-edit-er");
            Array.from(ev.target.files || []).forEach((file) => {
              const token = _makePendingToken();
              metaErPending.push({ file, url: URL.createObjectURL(file), token });
              _insertAtCursor(ta, `![image](pending:${token})`);
            });
            ev.target.value = "";
            _syncMetaStrips();
          });
          document.getElementById("meta-edit-body")?.addEventListener("paste", (ev) => {
            const pasted = _extractPastedImageFiles(ev);
            if (pasted.length) {
              ev.preventDefault();
              const ta = document.getElementById("meta-edit-body");
              pasted.forEach((file) => {
                const token = _makePendingToken();
                metaQPending.push({ file, url: URL.createObjectURL(file), token });
                _insertAtCursor(ta, `![image](pending:${token})`);
              });
              _syncMetaStrips();
            }
          });
          document.getElementById("meta-edit-er")?.addEventListener("paste", (ev) => {
            const pasted = _extractPastedImageFiles(ev);
            if (pasted.length) {
              ev.preventDefault();
              const ta = document.getElementById("meta-edit-er");
              pasted.forEach((file) => {
                const token = _makePendingToken();
                metaErPending.push({ file, url: URL.createObjectURL(file), token });
                _insertAtCursor(ta, `![image](pending:${token})`);
              });
              _syncMetaStrips();
            }
          });
        }

        const closeEditModal = () => {
          _revokeMetaPending();
          setMetaBodyMode(false);
          setMetaMsMode(false);
          setMetaErMode(false);
          if (editModal) editModal.classList.add("hidden");
        };
        const closeBtnEl = document.getElementById("btn-edit-q-close");
        if (closeBtnEl) closeBtnEl.onclick = closeEditModal;
        const cancelBtnEl = document.getElementById("btn-meta-cancel");
        if (cancelBtnEl) cancelBtnEl.onclick = closeEditModal;
        if (editModal) {
          editModal.onclick = (ev) => {
            if (ev.target === editModal) closeEditModal();
          };
        }

        const saveMetaBtn = document.getElementById("btn-meta-save");
        if (saveMetaBtn) saveMetaBtn.onclick = async () => {
          const stEl = document.getElementById("meta-edit-status");
          if (state.serverOutdated) {
            if (stEl) stEl.textContent = "Server outdated - restart PaperReckoner before saving.";
            return;
          }
          const fd = new FormData();
          fd.append("domain", d.domain);
          fd.append("qid", d.qid);
          if (!sch.skip_syllabus) {
            const pCode = parsePrimCode(document.getElementById("meta-edit-prim")?.value);
            fd.append("primary_syllabus", pCode);
            fd.append("secondary_syllabus_json", JSON.stringify(secVals.filter((x) => x !== pCode)));
          }
          if (sch.format_type !== "structured") {
            fd.append("answer", document.getElementById("meta-edit-ans")?.value || "");
          }
          if (sch.supports_out_of_spec) {
            fd.append("out_of_spec", document.getElementById("meta-edit-oos")?.checked ? "true" : "false");
          }
          if (isPureMarkdown) {
            const srcInput = document.getElementById("meta-edit-source");
            const topInput = document.getElementById("meta-edit-topic");
            const bodyInput = document.getElementById("meta-edit-body");
            const msInput = document.getElementById("meta-edit-ms");
            if (srcInput) fd.append("source", srcInput.value);
            if (topInput) fd.append("topic", topInput.value);
            if (bodyInput) fd.append("body_md", _formatMetaBodyIfNeeded(bodyInput.value));
            if (msInput) fd.append("ms_md", msInput.value);
            fd.append("removed_q_images_json", JSON.stringify(metaQRemoved));
            fd.append("removed_er_images_json", JSON.stringify(metaErRemoved));
            fd.append("q_image_tokens_json", JSON.stringify(metaQPending.map((e) => e.token || "")));
            fd.append("er_image_tokens_json", JSON.stringify(metaErPending.map((e) => e.token || "")));
            metaQPending.forEach((entry) => fd.append("q_images", entry.file));
            metaErPending.forEach((entry) => fd.append("er_images", entry.file));
          }
          const erInput = document.getElementById("meta-edit-er");
          if (erInput) {
            const rawEr = erInput.value;
            fd.append("er_md", rawEr.trim() ? _formatErWithTemplate(rawEr) : "");
          }

          if (stEl) stEl.textContent = "Saving...";
          const pr = await fetch("/api/question_meta", {
            method: "PATCH",
            body: fd,
          });
          const pdata = await pr.json().catch(() => ({}));
          if (!pr.ok) {
            if (stEl) stEl.textContent = `Error: ${pdata.detail || pr.status}`;
            return;
          }
          if (!pdata.image_protocol || Number(pdata.image_protocol) < 2) {
            state.serverOutdated = true;
            const rsEl = document.getElementById("rescan-status");
            if (rsEl) rsEl.textContent = "Server outdated - restart PaperReckoner";
          } else if (Array.isArray(pdata.unresolved_tokens) && pdata.unresolved_tokens.length) {
            const rsEl = document.getElementById("rescan-status");
            if (rsEl) rsEl.textContent = `${pdata.unresolved_tokens.length} image placeholder(s) could not be resolved and were removed`;
          }
          _revokeMetaPending();

          state.cart.forEach((c) => {
            if (c.id === d.qid && (c.domain || state.domain) === d.domain) {
              c.syllabus = pdata.syllabus || c.syllabus;
              c.out_of_spec = Boolean(pdata.out_of_spec);
            }
          });
          if (d.domain === state.domain) loadSyllabus();
          if (state.activeTab === "saved") loadSavedBank();
          else if (state.activeTab === "pain") loadPainField();

          if (editModal) editModal.classList.add("hidden");
          await openQuestionDetail(d.qid, d.domain);
        };

        if (editModal) editModal.classList.remove("hidden");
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
        ? `<div class="detail-section-title" style="margin-top:10px;">${d.er_img_url ? "Examiner's Report (Text)" : (d.er_label || "Examiner's Report")}</div><div class="md-note md-er er-md-body" id="detail-er-md-slot"></div>`
        : "");
    if (d.format_type === "structured") {
      ansHtml =
        `<div class="detail-section"><div class="detail-section-title">Official Mark Scheme &amp; Examiner's Report</div>` +
        (d.has_ms && d.ms_img_url
          ? `<div style="margin-bottom:10px;"><img class="detail-img" src="${d.ms_img_url}" alt="Mark Scheme"></div>`
          : (d.ms_text
              ? `<div class="md-note detail-ms-md" id="detail-ms-md-slot"></div>`
              : `<p class="muted">No Mark Scheme available.</p>`)) +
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
        ? `<div class="md-note md-stem detail-qmd" id="detail-qmd-slot"></div>`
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
    const msMdSlot = document.getElementById("detail-ms-md-slot");
    if (msMdSlot && d.ms_text) {
      msMdSlot.innerHTML = detailMdFn(d.ms_text, d.domain);
    }
    const noteSlot = document.getElementById("detail-note-slot");
    if (noteSlot) {
      noteSlot.appendChild(
        createSavedNoteWidget(d.domain, d.qid, st.note || "", () => {
          refreshSavedBankCount();
          if (document.getElementById("tab-saved")?.classList.contains("active")) {
            loadSavedBank();
          }
        }, {
          img_url: d.has_q_crop ? d.q_img_url : null,
          snippet: !d.has_q_crop && d.body_md ? _extractPromptSnippet(d.body_md) : "",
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
    const editModal = document.getElementById("edit-question-modal");
    if (editModal) editModal.classList.add("hidden");
    const ed = document.getElementById("detail-meta-editor");
    if (ed) ed.innerHTML = "";
    document.getElementById("question-detail-modal")?.classList.add("hidden");
  });

  // === Minimal + Add Question Modal (markdown-mode domains) ===
  let addQFiles = [];   // [{ file, url, token }]
  let addQErFiles = []; // [{ file, url, token }]

  function _makePendingToken() {
    return `img_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 7)}`;
  }

  function _insertAtCursor(ta, snippet) {
    if (!ta || !snippet) return;
    const val = String(ta.value || "");
    const start = Number.isInteger(ta.selectionStart) ? ta.selectionStart : val.length;
    const end = Number.isInteger(ta.selectionEnd) ? ta.selectionEnd : start;
    const before = val.slice(0, start);
    const after = val.slice(end);
    const pre = before.length && !before.endsWith("\n") ? "\n\n" : (before.length && !before.endsWith("\n\n") ? "\n" : "");
    const post = after.length && !after.startsWith("\n") ? "\n\n" : "";
    const inserted = `${pre}${snippet}${post}`;
    ta.value = before + inserted + after;
    const pos = before.length + inserted.length;
    try { ta.setSelectionRange(pos, pos); } catch (_) {}
  }

  function _removeImageTokenFromText(ta, targetRef) {
    if (!ta || !targetRef) return;
    const escaped = String(targetRef).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    const re = new RegExp(`!\\[[^\\]]*\\]\\(${escaped}\\)\\s*`, "g");
    ta.value = String(ta.value || "")
      .replace(re, "")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
  }

  function _resolvePendingImagesInText(rawText, pendingList) {
    let out = String(rawText || "");
    (pendingList || []).forEach((entry) => {
      if (!entry || !entry.token || !entry.url) return;
      const escaped = `pending:${entry.token}`.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
      out = out.replace(new RegExp(`(!\\[[^\\]]*\\]\\()${escaped}(\\))`, "g"), `$1${entry.url}$2`);
    });
    return out;
  }

  function _getOrphanPendingImages(rawText, pendingList) {
    const s = String(rawText || "");
    return (pendingList || []).filter((entry) => entry && entry.token && !s.includes(`pending:${entry.token}`));
  }

  function _applyPromptTemplateToText(rawText, variant) {
    const text = String(rawText || "").replace(/\r\r\n/g, "\n").replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
    if (!text || !variant) return text;
    // Already formatted with a markdown blockquote box + timing header: leave untouched
    if (/^\s*>/m.test(text) && (!variant.header || text.includes(variant.header))) {
      return text.replace(/\n{3,}/g, "\n\n").replace(/(^>.*)(?:\n[ \t]*\n)+(?=>)/gm, "$1\n");
    }

    // Tokenize line-by-line preserving exact relative order of text and Markdown image links.
    const imgRe = /!\[[^\]]*\]\([^)]+\)/g;
    const tokens = []; // { type: "img"|"blank"|"header"|"intro"|"footer"|"word_count"|"prompt", text }
    for (const rawLn of text.split("\n")) {
      if (!rawLn.trim()) {
        tokens.push({ type: "blank", text: "" });
        continue;
      }
      let lastIdx = 0;
      let m;
      imgRe.lastIndex = 0;
      let hasImg = false;
      while ((m = imgRe.exec(rawLn)) !== null) {
        hasImg = true;
        const pre = rawLn.slice(lastIdx, m.index).trim();
        if (pre) tokens.push({ type: "raw", text: pre });
        tokens.push({ type: "img", text: m[0].trim() });
        lastIdx = m.index + m[0].length;
      }
      const post = rawLn.slice(lastIdx).trim();
      if (post) tokens.push({ type: "raw", text: post });
      else if (!hasImg) tokens.push({ type: "blank", text: "" });
    }

    // Classify raw text tokens
    for (const tok of tokens) {
      if (tok.type !== "raw") continue;
      const t = tok.text.trim();
      if (/^question[:.]?$/i.test(t)) {
        tok.type = "strip";
      } else if (/^you should spend about\s+\d+\s+minutes? on this task\.?$/i.test(t)) {
        tok.type = "header";
      } else if (/^write about the following topic[:.]?$/i.test(t)) {
        tok.type = "intro";
      } else if (/^give reasons for your answer and include any relevant examples from (your own|your) knowledge or experience\.?$/i.test(t)) {
        tok.type = "footer";
      } else if (/^write at least\s+\d+\s+words\.?$/i.test(t)) {
        tok.type = "word_count";
      } else {
        tok.type = "prompt";
      }
    }

    const activeTokens = tokens.filter((t) => t.type !== "strip");
    const firstPromptIdx = activeTokens.findIndex((t) => t.type === "prompt");
    let lastPromptIdx = -1;
    for (let i = activeTokens.length - 1; i >= 0; i--) {
      if (activeTokens[i].type === "prompt") {
        lastPromptIdx = i;
        break;
      }
    }

    if (firstPromptIdx === -1) {
      const imgs = activeTokens.filter((t) => t.type === "img").map((t) => t.text);
      return imgs.length ? imgs.join("\n\n") : text;
    }

    const firstHeaderOrIntro = activeTokens.findIndex((t) => t.type === "header" || t.type === "intro");
    let lastFooterOrWc = -1;
    for (let i = activeTokens.length - 1; i >= 0; i--) {
      if (activeTokens[i].type === "footer" || activeTokens[i].type === "word_count") {
        lastFooterOrWc = i;
        break;
      }
    }

    const beforeAll = [];
    const betweenHeaderAndBox = [];
    const betweenBoxAndFooter = [];
    const afterAll = [];

    for (let i = 0; i < activeTokens.length; i++) {
      const tok = activeTokens[i];
      if (tok.type !== "img") continue;
      if (i < firstPromptIdx) {
        if (firstHeaderOrIntro !== -1 && i > firstHeaderOrIntro) {
          betweenHeaderAndBox.push(tok.text);
        } else {
          beforeAll.push(tok.text);
        }
      } else if (i > lastPromptIdx) {
        if (lastFooterOrWc !== -1 && i > lastFooterOrWc) {
          afterAll.push(tok.text);
        } else {
          betweenBoxAndFooter.push(tok.text);
        }
      }
    }

    // Build prompt chunks strictly between firstPromptIdx..lastPromptIdx, keeping any inline images outside blockquote syntax.
    const promptSegments = []; // { kind: "box", paras: string[] } | { kind: "img", text: string }
    let curParas = [];
    let curLines = [];
    const flushLines = () => {
      if (curLines.length) {
        curParas.push(curLines.join(" ").trim());
        curLines = [];
      }
    };
    const flushBox = () => {
      flushLines();
      if (curParas.length) {
        promptSegments.push({ kind: "box", paras: curParas.slice() });
        curParas = [];
      }
    };
    for (let i = firstPromptIdx; i <= lastPromptIdx; i++) {
      const tok = activeTokens[i];
      if (tok.type === "prompt") {
        curLines.push(tok.text);
      } else if (tok.type === "blank") {
        flushLines();
      } else if (tok.type === "img") {
        flushBox();
        promptSegments.push({ kind: "img", text: tok.text });
      }
    }
    flushBox();

    const blocks = [];
    if (beforeAll.length) blocks.push(beforeAll.join("\n\n"));
    if (variant.header) blocks.push(String(variant.header).trim());
    if (variant.intro) blocks.push(String(variant.intro).trim());
    if (betweenHeaderAndBox.length) blocks.push(betweenHeaderAndBox.join("\n\n"));

    for (const seg of promptSegments) {
      if (seg.kind === "img") {
        blocks.push(seg.text);
      } else {
        const core = variant.box_prompt
          ? seg.paras
              .map((p) => {
                const inner = p.replace(/^\*{3}([\s\S]*?)\*{3}$/, "$1").trim();
                return `> ***${inner}***`;
              })
              .join("\n>\n")
          : seg.paras.join("\n\n");
        blocks.push(core);
      }
    }

    if (betweenBoxAndFooter.length) blocks.push(betweenBoxAndFooter.join("\n\n"));
    if (variant.footer) blocks.push(String(variant.footer).trim());
    if (variant.word_count) blocks.push(String(variant.word_count).trim());
    if (afterAll.length) blocks.push(afterAll.join("\n\n"));
    return blocks.join("\n\n");
  }

  function _extractPastedImageFiles(pasteEvent) {
    const out = [];
    const items = (pasteEvent && pasteEvent.clipboardData && pasteEvent.clipboardData.items) || [];
    for (const it of items) {
      if (it.kind === "file" && it.type.startsWith("image/")) {
        const blob = it.getAsFile();
        if (blob) {
          const ext = (blob.type.split("/")[1] || "png").replace("jpeg", "jpg");
          out.push(new File([blob], `pasted_${Date.now()}_${out.length + 1}.${ext}`, { type: blob.type }));
        }
      }
    }
    return out;
  }

  function _renderAttachStrip(stripEl, existingItems, pendingItems, onRemoveExisting, onRemovePending) {
    if (!stripEl) return;
    stripEl.innerHTML = "";
    (existingItems || []).forEach((it, idx) => {
      const card = document.createElement("div");
      card.className = "img-attach-card";
      const img = document.createElement("img");
      img.className = "img-attach-thumb";
      img.src = it.url;
      img.alt = it.name || "image";
      const nm = document.createElement("div");
      nm.className = "img-attach-name";
      nm.textContent = it.name || "image";
      nm.title = it.name || "";
      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "img-attach-rm";
      rm.textContent = "x";
      rm.title = "Remove image";
      rm.setAttribute("aria-label", "Remove image");
      rm.onclick = () => onRemoveExisting(idx);
      card.append(img, nm, rm);
      stripEl.appendChild(card);
    });
    (pendingItems || []).forEach((entry, idx) => {
      const card = document.createElement("div");
      card.className = "img-attach-card";
      const img = document.createElement("img");
      img.className = "img-attach-thumb";
      img.src = entry.url;
      img.alt = entry.file?.name || "image";
      const nm = document.createElement("div");
      nm.className = "img-attach-name";
      nm.textContent = entry.file?.name || "pasted.png";
      nm.title = entry.file?.name || "pasted.png";
      const rm = document.createElement("button");
      rm.type = "button";
      rm.className = "img-attach-rm";
      rm.textContent = "x";
      rm.title = "Remove image";
      rm.setAttribute("aria-label", "Remove image");
      rm.onclick = () => onRemovePending(idx);
      card.append(img, nm, rm);
      stripEl.appendChild(card);
    });
  }

  function _clearAddQFiles() {
    addQFiles.forEach((e) => { try { URL.revokeObjectURL(e.url); } catch (_) {} });
    addQErFiles.forEach((e) => { try { URL.revokeObjectURL(e.url); } catch (_) {} });
    addQFiles = [];
    addQErFiles = [];
    _updateAddQFileStatus();
  }

  function _buildSourceDatalist(dlEl, profile) {
    if (!dlEl) return;
    dlEl.innerHTML = "";
    const sf = profile && profile.source_filter;
    const seen = new Set();
    if (sf && Array.isArray(sf.all_options) && sf.all_options.length) {
      sf.all_options.forEach((opt) => {
        const val = String(opt.value || "").trim();
        if (!val || seen.has(val)) return;
        seen.add(val);
        const o = document.createElement("option");
        o.value = val;
        if (opt.label && opt.label !== val) o.label = opt.label;
        dlEl.appendChild(o);
      });
    }
    ((profile && profile.sorted_sources) || []).forEach((s) => {
      const val = String(s || "").trim();
      if (!val || seen.has(val)) return;
      seen.add(val);
      const opt = document.createElement("option");
      opt.value = val;
      dlEl.appendChild(opt);
    });
  }

  function _inferSourceFromQid(qid, profile) {
    const s = String(qid || "").trim().toLowerCase();
    const rules = profile && profile.source_filter && Array.isArray(profile.source_filter.infer_from_qid)
      ? profile.source_filter.infer_from_qid
      : [];
    if (!s || !rules.length) return "";
    for (const r of rules) {
      if (!r || !r.regex) continue;
      try {
        const m = s.match(new RegExp(r.regex, "i"));
        if (m) {
          if (r.template) {
            return String(r.template).replace(/\{(\d+)\}/g, (_, idx) => m[Number(idx)] || "").toLowerCase();
          }
          if (r.value) return String(r.value).toLowerCase();
        }
      } catch (_) {}
    }
    return "";
  }

  function _updateAddQFileStatus() {
    _renderAttachStrip(
      document.getElementById("add-q-img-strip"),
      [],
      addQFiles,
      () => {},
      (idx) => {
        const [rem] = addQFiles.splice(idx, 1);
        if (rem) {
          if (rem.token) _removeImageTokenFromText(document.getElementById("add-q-body"), `pending:${rem.token}`);
          if (rem.url) { try { URL.revokeObjectURL(rem.url); } catch (_) {} }
        }
        _updateAddQFileStatus();
      }
    );
    _renderAttachStrip(
      document.getElementById("add-q-er-img-strip"),
      [],
      addQErFiles,
      () => {},
      (idx) => {
        const [rem] = addQErFiles.splice(idx, 1);
        if (rem) {
          if (rem.token) _removeImageTokenFromText(document.getElementById("add-q-er"), `pending:${rem.token}`);
          if (rem.url) { try { URL.revokeObjectURL(rem.url); } catch (_) {} }
        }
        _updateAddQFileStatus();
      }
    );
    if (!document.getElementById("add-q-preview")?.classList.contains("hidden")) _setAddQPreviewMode(true);
    if (!document.getElementById("add-q-er-preview")?.classList.contains("hidden")) _setAddQErPreviewMode(true);
  }

  function _inferSyllabusFromFacets(facetsObj) {
    const profile = (state.domainMeta[state.domain] || {}).profile || {};
    const sylSel = document.getElementById("add-q-syllabus");
    if (!sylSel) return "";

    // 1. Explicit declarative mapping from DOMAIN.md
    const sm = profile.syllabus_map;
    if (sm && typeof sm === "object" && sm.map && typeof sm.map === "object") {
      const fk = String(sm.facet_key || "question_type").trim();
      const val = String((facetsObj && facetsObj[fk]) || "").trim();
      if (val) {
        const direct = sm.map[val];
        if (direct && Array.from(sylSel.options).some((o) => o.value === String(direct))) {
          return String(direct);
        }
        const lowerVal = val.toLowerCase();
        const foundKey = Object.keys(sm.map).find((k) => k.toLowerCase() === lowerVal);
        if (foundKey && Array.from(sylSel.options).some((o) => o.value === String(sm.map[foundKey]))) {
          return String(sm.map[foundKey]);
        }
      }
    }

    // 2. Generic label-based fallback against syllabus options
    const candidateVals = Object.values(facetsObj || {})
      .map((v) => String(v || "").trim().toLowerCase())
      .filter(Boolean);
    const opts = Array.from(sylSel.options).filter((o) => o.value);
    for (const cv of candidateVals) {
      const tokens = cv.split(/[\/\s_-]+/).filter((t) => t.length >= 3);
      if (!tokens.length) continue;
      const matches = opts.filter((o) => {
        const lbl = o.textContent.toLowerCase();
        return tokens.every((tok) => lbl.includes(tok));
      });
      if (matches.length === 1) return matches[0].value;
    }
    return "";
  }

  function _syncAddQSyllabusFromFacets(force = true) {
    const sylSel = document.getElementById("add-q-syllabus");
    if (!sylSel) return;
    if (!force && sylSel.value) return;
    const facetsObj = {};
    document.querySelectorAll("#add-q-facets [data-facet-key]").forEach((el) => {
      const v = (el.value || "").trim();
      if (v) facetsObj[el.dataset.facetKey] = v;
    });
    const matched = _inferSyllabusFromFacets(facetsObj);
    if (matched) sylSel.value = matched;
  }

  function _isSyllabusPrimaryMode(profile) {
    const sm = profile && profile.syllabus_map;
    return Boolean(
      sm &&
      sm.mode === "syllabus_primary" &&
      sm.reverse_facets &&
      typeof sm.reverse_facets === "object" &&
      Object.keys(sm.reverse_facets).length
    );
  }

  function _deriveFacetsFromSyllabus(code, profile) {
    if (!code || !_isSyllabusPrimaryMode(profile)) return {};
    const entry = profile.syllabus_map.reverse_facets[String(code).trim()];
    return entry && typeof entry === "object" ? { ...entry } : {};
  }

  function _getActivePromptTemplate() {
    const profile = (state.domainMeta[state.domain] || {}).profile || {};
    const pt = profile.prompt_templates;
    if (!pt || typeof pt !== "object" || !pt.variants || typeof pt.variants !== "object") return null;
    const fKey = String(pt.facet_key || "").trim();
    const sylVal = String(document.getElementById("add-q-syllabus")?.value || "").trim();
    let variantKey = "";
    if (_isSyllabusPrimaryMode(profile) && sylVal) {
      const derived = _deriveFacetsFromSyllabus(sylVal, profile);
      variantKey = fKey ? String(derived[fKey] || "").trim() : "";
    }
    if (!variantKey && fKey) {
      const fEl = document.querySelector(`#add-q-facets [data-facet-key="${CSS.escape(fKey)}"]`);
      variantKey = fEl ? String(fEl.value || "").trim() : "";
    }
    // Generic fallback when Syllabus Code is "(None)" or doesn't map directly to a variant key
    if (!variantKey || !pt.variants[variantKey]) {
      const vKeys = Object.keys(pt.variants);
      if (sylVal && vKeys.length) {
        const major = sylVal.split(".")[0];
        const byMajor = vKeys.find((k) => k.endsWith(` ${major}`) || k === major);
        if (byMajor) variantKey = byMajor;
      }
      if ((!variantKey || !pt.variants[variantKey]) && pt.default_variant && pt.variants[pt.default_variant]) {
        variantKey = pt.default_variant;
      }
      if ((!variantKey || !pt.variants[variantKey]) && vKeys.length) {
        // Prefer a variant with an intro (e.g. essay/Task 2) or the last variant, otherwise first
        variantKey = vKeys.find((k) => pt.variants[k] && pt.variants[k].intro) || vKeys[0];
      }
    }
    const variant = (variantKey && pt.variants[variantKey]) || null;
    return variant ? { pt, variantKey, variant } : null;
  }

  function _formatPromptWithTemplate(rawText) {
    const text = String(rawText || "").replace(/\r\r\n/g, "\n").replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
    if (!text) return "";
    const tplToggle = document.getElementById("add-q-use-template");
    if (!tplToggle || !tplToggle.checked) return text;
    const active = _getActivePromptTemplate();
    if (!active) return text;
    return _applyPromptTemplateToText(text, active.variant);
  }

  function _formatErWithTemplate(rawText) {
    const text = String(rawText || "").replace(/\r\r\n/g, "\n").replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
    if (!text) return "";
    const tplToggle = document.getElementById("add-q-use-template");
    const profile = (state.domainMeta[state.domain] || {}).profile || {};
    const hasTplCfg = Boolean(profile.prompt_templates && profile.prompt_templates.variants);
    if (!hasTplCfg && (!tplToggle || !tplToggle.checked)) return text;
    if (tplToggle && !tplToggle.checked) return text;
    // Already structured Markdown: leave untouched (no double-wrapping)
    if (/^\s*#{3,4}\s+/m.test(text) || /^\s*>/m.test(text)) {
      return text;
    }

    const blocks = text.split(/\n\s*\n+/).map((b) => b.trim()).filter(Boolean);
    const out = [];
    let stateMode = "idle"; // "essay" | "comment" | "idle"
    let essayParas = [];

    const flushEssay = () => {
      if (essayParas.length) {
        out.push(essayParas.map((p) => `> ${p.replace(/\n+/g, " ").trim()}`).join("\n>\n"));
        essayParas = [];
      }
    };

    for (const blk of blocks) {
      const bandRe = /^(?:this is an answer written by a candidate who achieved a\s+(band\s+\d+(?:\.\d+)?)\s+score\.?|(band\s+\d+(?:\.\d+)?)|model answer[:.]?)$/i;
      const commentRe = /^(?:here is the examiner['\u2019]s comment:?|examiner['\u2019]?s?\s+comment:?)\s*([\s\S]*)$/i;
      const mBand = blk.match(bandRe);
      if (mBand) {
        flushEssay();
        const score = (mBand[1] || mBand[2] || "").replace(/\s+/g, " ").trim();
        const scoreTitle = score ? score.replace(/^band/i, "Band") : "";
        out.push(scoreTitle ? `#### Candidate Response — ${scoreTitle}` : "#### Candidate Response");
        stateMode = "essay";
        continue;
      }
      const mCom = blk.match(commentRe);
      if (mCom) {
        flushEssay();
        out.push("#### Examiner Comment");
        stateMode = "comment";
        const rest = (mCom[1] || "").trim();
        if (rest) {
          rest.split(/\n\s*\n+/).map((p) => p.replace(/\n+/g, " ").trim()).filter(Boolean).forEach((p) => out.push(p));
        }
        continue;
      }
      // Single-line embedded comment divider inside a multi-line block
      const lines = blk.split("\n");
      const firstLine = lines[0].trim();
      if (/^(?:here is the examiner['\u2019]s comment:?|examiner['\u2019]?s?\s+comment:?)$/i.test(firstLine)) {
        flushEssay();
        out.push("#### Examiner Comment");
        stateMode = "comment";
        const rest = lines.slice(1).join(" ").trim();
        if (rest) out.push(rest);
        continue;
      }
      if (stateMode === "essay") {
        essayParas.push(blk);
      } else {
        out.push(blk.replace(/\n+/g, " ").trim());
      }
    }
    flushEssay();
    return out.length ? out.join("\n\n") : text;
  }

  function _setAddQErPreviewMode(isPreview) {
    const erEl = document.getElementById("add-q-er");
    const prevEl = document.getElementById("add-q-er-preview");
    const tabEdit = document.getElementById("add-q-er-tab-edit");
    const tabPrev = document.getElementById("add-q-er-tab-preview");
    if (!erEl || !prevEl) return;
    if (isPreview) {
      const formatted = _formatErWithTemplate(erEl.value);
      const resolved = _resolvePendingImagesInText(formatted, addQErFiles);
      const orphans = _getOrphanPendingImages(formatted, addQErFiles);
      const mdFn = (window.PRNoteFocus && window.PRNoteFocus.renderSavedNoteMarkdown) || renderSavedNoteMarkdown;
      let html = resolved
        ? mdFn(resolved, state.domain)
        : (orphans.length ? "" : '<span class="muted">No Examiner\'s Report / Comment to preview yet.</span>');
      if (orphans.length) {
        html += orphans
          .map((e) => `<img class="detail-img" src="${e.url}" alt="${escapeHtmlText(e.file?.name || "er")}" style="margin-top:8px;">`)
          .join("");
      }
      prevEl.innerHTML = html;
      erEl.classList.add("hidden");
      prevEl.classList.remove("hidden");
      tabEdit?.classList.remove("active");
      tabPrev?.classList.add("active");
    } else {
      erEl.classList.remove("hidden");
      prevEl.classList.add("hidden");
      tabEdit?.classList.add("active");
      tabPrev?.classList.remove("active");
    }
  }

  function _setAddQPreviewMode(isPreview) {
    const bodyEl = document.getElementById("add-q-body");
    const prevEl = document.getElementById("add-q-preview");
    const tabEdit = document.getElementById("add-q-tab-edit");
    const tabPrev = document.getElementById("add-q-tab-preview");
    if (!bodyEl || !prevEl) return;
    if (isPreview) {
      const formatted = _formatPromptWithTemplate(bodyEl.value);
      const resolved = _resolvePendingImagesInText(formatted, addQFiles);
      const orphans = _getOrphanPendingImages(formatted, addQFiles);
      const mdFn = (window.PRNoteFocus && window.PRNoteFocus.renderSavedNoteMarkdown) || renderSavedNoteMarkdown;
      let html = resolved
        ? mdFn(resolved, state.domain)
        : (orphans.length ? "" : '<span class="muted">Nothing to preview yet.</span>');
      if (orphans.length) {
        html += orphans
          .map((e) => `<img class="md-inline-img" src="${e.url}" alt="${escapeHtmlText(e.file?.name || "figure")}">`)
          .join("");
      }
      prevEl.innerHTML = html;
      bodyEl.classList.add("hidden");
      prevEl.classList.remove("hidden");
      tabEdit?.classList.remove("active");
      tabPrev?.classList.add("active");
    } else {
      bodyEl.classList.remove("hidden");
      prevEl.classList.add("hidden");
      tabEdit?.classList.add("active");
      tabPrev?.classList.remove("active");
    }
  }

  async function _refreshDomainsKeepActive() {
    const res = await fetch("/api/domains");
    if (!res.ok) return;
    const data = await res.json();
    const sel = document.getElementById("domain-select");
    const activeDom = state.domain;
    if (sel) sel.innerHTML = "";
    (data.items || []).forEach((it) => {
      state.domainMeta[it.id] = it;
      if (sel) {
        const opt = document.createElement("option");
        opt.value = it.id;
        opt.textContent = it.label || it.id;
        sel.appendChild(opt);
      }
    });
    if (sel && activeDom && state.domainMeta[activeDom]) {
      sel.value = activeDom;
    }
    try { updateDomainPickerTrigger(); } catch (_) {}
    try { renderDomainPickerList(""); } catch (_) {}
    try { syncDomainControls(); } catch (_) {}
  }

  function _openAddQuestionModal() {
    const modal = document.getElementById("add-question-modal");
    if (!modal) return;
    const meta = state.domainMeta[state.domain] || {};
    const profile = meta.profile || {};
    const titleEl = document.getElementById("add-q-title");
    if (titleEl) titleEl.textContent = `Add Question — ${profile.display_name || state.domain}`;

    // Reset inputs
    _clearAddQFiles();
    const idEl = document.getElementById("add-q-id");
    const bodyEl = document.getElementById("add-q-body");
    const erEl = document.getElementById("add-q-er");
    const srcEl = document.getElementById("add-q-source");
    const statusEl = document.getElementById("add-q-status");
    const tplWrap = document.getElementById("add-q-tpl-wrap");
    const tplChk = document.getElementById("add-q-use-template");
    if (idEl) idEl.value = "";
    if (bodyEl) bodyEl.value = "";
    if (erEl) erEl.value = "";
    if (srcEl) {
      srcEl.value = "";
      srcEl.dataset.autoSource = "1";
    }
    if (statusEl) statusEl.textContent = "";
    const hasTemplates = Boolean(profile.prompt_templates && profile.prompt_templates.variants);
    if (tplWrap) tplWrap.classList.toggle("hidden", !hasTemplates);
    if (tplChk) tplChk.checked = hasTemplates ? profile.prompt_templates.default_enabled !== false : false;
    _setAddQPreviewMode(false);
    _setAddQErPreviewMode(false);

    // Source datalist
    _buildSourceDatalist(document.getElementById("add-q-source-list"), profile);

    // Syllabus dropdown cloned cleanly from #q-syllabus (or state.syllabus fallback)
    const sylPrimary = _isSyllabusPrimaryMode(profile);
    const sylLblEl = document.getElementById("add-q-syllabus-lbl");
    if (sylLblEl) {
      sylLblEl.textContent = sylPrimary
        ? String((profile.syllabus_map && profile.syllabus_map.label) || "Syllabus / Type")
        : "Syllabus Code";
    }
    const reverseKeys = sylPrimary
      ? new Set(Object.keys(profile.syllabus_map.reverse_facets))
      : null;
    const sylSel = document.getElementById("add-q-syllabus");
    if (sylSel) {
      sylSel.innerHTML = sylPrimary ? "" : '<option value="">(None)</option>';
      const mainSyl = document.getElementById("q-syllabus");
      if (mainSyl && mainSyl.options.length > 1) {
        Array.from(mainSyl.options).forEach((srcOpt) => {
          const v = String(srcOpt.value || "").trim();
          if (!v || v === "__unclassified__" || v.startsWith("__")) return;
          if (reverseKeys && !reverseKeys.has(v)) return;
          const o = document.createElement("option");
          o.value = v;
          o.textContent = String(srcOpt.textContent || v).replace(/\s*\(\d+\)\s*$/, "").trim();
          sylSel.appendChild(o);
        });
      } else {
        const treeTopics = (state.syllabus && Array.isArray(state.syllabus.topics)) ? state.syllabus.topics : [];
        treeTopics.forEach((t) => {
          const subs = Array.isArray(t.subtopics) ? t.subtopics : [];
          if (subs.length) {
            subs.forEach((sub) => {
              const sv = String(sub.id);
              if (reverseKeys && !reverseKeys.has(sv)) return;
              const o = document.createElement("option");
              o.value = sv;
              o.textContent = `${sv} — ${sub.title || sv}`;
              sylSel.appendChild(o);
            });
          } else if (t.id) {
            const tv = String(t.id);
            if (reverseKeys && !reverseKeys.has(tv)) return;
            const o = document.createElement("option");
            o.value = tv;
            o.textContent = `${tv} — ${t.title || tv}`;
            sylSel.appendChild(o);
          }
        });
      }
      if (sylPrimary && sylSel.options.length === 0 && reverseKeys) {
        Array.from(reverseKeys).forEach((code) => {
          const o = document.createElement("option");
          o.value = code;
          const rf = profile.syllabus_map.reverse_facets[code] || {};
          o.textContent = `${code} ${rf.question_type || ""}`.trim();
          sylSel.appendChild(o);
        });
      }
    }

    // Dynamic facet inputs (hide any facet keys derived automatically in syllabus_primary mode)
    const derivedFacetKeys = new Set();
    if (sylPrimary) {
      Object.values(profile.syllabus_map.reverse_facets).forEach((obj) => {
        if (obj && typeof obj === "object") {
          Object.keys(obj).forEach((k) => derivedFacetKeys.add(k));
        }
      });
    }
    const fWrap = document.getElementById("add-q-facets");
    if (fWrap) {
      fWrap.innerHTML = "";
      const facets = Array.isArray(profile.facets) ? profile.facets : [];
      facets.forEach((f) => {
        if (sylPrimary && derivedFacetKeys.has(f.key)) return;
        const lbl = document.createElement("label");
        lbl.textContent = sylPrimary && f.placement === "more"
          ? `${f.label || f.key} (optional)`
          : (f.label || f.key);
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
    const hasSylMap = Boolean(
      profile.syllabus_map &&
      profile.syllabus_map.map &&
      typeof profile.syllabus_map.map === "object" &&
      Object.keys(profile.syllabus_map.map).length
    );
    document.getElementById("add-q-syllabus-wrap")?.classList.toggle("hidden", !sylPrimary && hasSylMap);
    if (!sylPrimary) {
      _syncAddQSyllabusFromFacets(true);
    }
    modal.classList.remove("hidden");
  }

  function _closeAddQuestionModal() {
    _clearAddQFiles();
    _setAddQPreviewMode(false);
    _setAddQErPreviewMode(false);
    document.getElementById("add-question-modal")?.classList.add("hidden");
  }

  document.getElementById("btn-add-question")?.addEventListener("click", _openAddQuestionModal);
  document.getElementById("btn-add-q-close")?.addEventListener("click", _closeAddQuestionModal);
  document.getElementById("btn-add-q-cancel")?.addEventListener("click", _closeAddQuestionModal);
  document.getElementById("add-q-source")?.addEventListener("input", (e) => {
    const el = e.target;
    if (el) el.dataset.autoSource = el.value.trim() ? "0" : "1";
  });
  document.getElementById("add-q-id")?.addEventListener("input", (e) => {
    const srcEl = document.getElementById("add-q-source");
    if (!srcEl) return;
    if (srcEl.value.trim() && srcEl.dataset.autoSource !== "1") return;
    const prof = (state.domainMeta[state.domain] || {}).profile || {};
    const inferred = _inferSourceFromQid(e.target?.value || "", prof);
    if (inferred) {
      srcEl.value = inferred;
      srcEl.dataset.autoSource = "1";
    }
  });
  document.getElementById("add-q-tab-edit")?.addEventListener("click", () => _setAddQPreviewMode(false));
  document.getElementById("add-q-tab-preview")?.addEventListener("click", () => _setAddQPreviewMode(true));
  document.getElementById("add-q-er-tab-edit")?.addEventListener("click", () => _setAddQErPreviewMode(false));
  document.getElementById("add-q-er-tab-preview")?.addEventListener("click", () => _setAddQErPreviewMode(true));
  document.getElementById("add-q-use-template")?.addEventListener("change", () => {
    if (!document.getElementById("add-q-preview")?.classList.contains("hidden")) _setAddQPreviewMode(true);
    if (!document.getElementById("add-q-er-preview")?.classList.contains("hidden")) _setAddQErPreviewMode(true);
  });
  document.getElementById("add-q-syllabus")?.addEventListener("change", () => {
    if (!document.getElementById("add-q-preview")?.classList.contains("hidden")) _setAddQPreviewMode(true);
  });
  document.getElementById("add-q-facets")?.addEventListener("change", (e) => {
    const target = e.target;
    if (target && target.dataset && target.dataset.facetKey) {
      _syncAddQSyllabusFromFacets(true);
    }
    if (!document.getElementById("add-q-preview")?.classList.contains("hidden")) _setAddQPreviewMode(true);
  });
  document.getElementById("add-question-modal")?.addEventListener("click", (e) => {
    if (e.target.id === "add-question-modal") _closeAddQuestionModal();
  });
  document.getElementById("add-q-img-input")?.addEventListener("change", (e) => {
    const ta = document.getElementById("add-q-body");
    Array.from(e.target.files || []).forEach((file) => {
      const token = _makePendingToken();
      addQFiles.push({ file, url: URL.createObjectURL(file), token });
      _insertAtCursor(ta, `![image](pending:${token})`);
    });
    e.target.value = "";
    _updateAddQFileStatus();
  });
  document.getElementById("add-q-er-img-input")?.addEventListener("change", (e) => {
    const ta = document.getElementById("add-q-er");
    Array.from(e.target.files || []).forEach((file) => {
      const token = _makePendingToken();
      addQErFiles.push({ file, url: URL.createObjectURL(file), token });
      _insertAtCursor(ta, `![image](pending:${token})`);
    });
    e.target.value = "";
    _updateAddQFileStatus();
  });
  document.getElementById("add-q-body")?.addEventListener("paste", (e) => {
    const pasted = _extractPastedImageFiles(e);
    if (pasted.length) {
      e.preventDefault();
      const ta = document.getElementById("add-q-body");
      pasted.forEach((file) => {
        const token = _makePendingToken();
        addQFiles.push({ file, url: URL.createObjectURL(file), token });
        _insertAtCursor(ta, `![image](pending:${token})`);
      });
      _updateAddQFileStatus();
    }
  });
  document.getElementById("add-q-er")?.addEventListener("paste", (e) => {
    const pasted = _extractPastedImageFiles(e);
    if (pasted.length) {
      e.preventDefault();
      const ta = document.getElementById("add-q-er");
      pasted.forEach((file) => {
        const token = _makePendingToken();
        addQErFiles.push({ file, url: URL.createObjectURL(file), token });
        _insertAtCursor(ta, `![image](pending:${token})`);
      });
      _updateAddQFileStatus();
    }
  });
  document.getElementById("add-q-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const statusEl = document.getElementById("add-q-status");
    const saveBtn = document.getElementById("btn-add-q-save");
    if (state.serverOutdated) {
      if (statusEl) statusEl.textContent = "Server outdated - restart PaperReckoner before saving.";
      return;
    }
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
    const customId = (document.getElementById("add-q-id")?.value || "").trim();
    if (customId) fd.append("id", customId);
    const formattedBody = _formatPromptWithTemplate(bodyVal);
    const formattedEr = _formatErWithTemplate(erVal);
    const profile = (state.domainMeta[state.domain] || {}).profile || {};
    const sylPrimary = _isSyllabusPrimaryMode(profile);
    const hasSylMap = Boolean(
      profile.syllabus_map &&
      profile.syllabus_map.map &&
      typeof profile.syllabus_map.map === "object" &&
      Object.keys(profile.syllabus_map.map).length
    );
    let sylVal = "";
    if (sylPrimary) {
      sylVal = (document.getElementById("add-q-syllabus")?.value || "").trim();
      Object.assign(facetsObj, _deriveFacetsFromSyllabus(sylVal, profile));
    } else {
      sylVal = hasSylMap ? _inferSyllabusFromFacets(facetsObj) : (document.getElementById("add-q-syllabus")?.value || "").trim();
      if (!sylVal) {
        sylVal = _inferSyllabusFromFacets(facetsObj);
      }
    }
    fd.append("source", (document.getElementById("add-q-source")?.value || "").trim());
    fd.append("primary_syllabus", sylVal);
    fd.append("body_md", formattedBody);
    fd.append("er_text", formattedEr);
    fd.append("facets_json", JSON.stringify(facetsObj));
    fd.append("q_image_tokens_json", JSON.stringify(addQFiles.map((e) => e.token || "")));
    fd.append("er_image_tokens_json", JSON.stringify(addQErFiles.map((e) => e.token || "")));
    addQFiles.forEach((entry) => fd.append("q_images", entry.file));
    addQErFiles.forEach((entry) => fd.append("er_images", entry.file));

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
      if (!data.image_protocol || Number(data.image_protocol) < 2) {
        state.serverOutdated = true;
        if (statusEl) statusEl.textContent = "Server outdated - restart PaperReckoner";
        const rsEl = document.getElementById("rescan-status");
        if (rsEl) rsEl.textContent = "Server outdated - restart PaperReckoner";
      } else if (Array.isArray(data.unresolved_tokens) && data.unresolved_tokens.length) {
        if (statusEl) statusEl.textContent = `Saved ${data.id} (${data.unresolved_tokens.length} image placeholder(s) could not be resolved and were removed)`;
      } else {
        if (statusEl) statusEl.textContent = `Saved ${data.id}`;
      }
      try { await _refreshDomainsKeepActive(); } catch (_) {}
      try { await loadSyllabus(); } catch (_) {}
      try {
        if (typeof runQuery === "function") await runQuery();
      } catch (_) {}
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
      const editModal = document.getElementById("edit-question-modal");
      if (editModal && !editModal.classList.contains("hidden")) {
        document.getElementById("btn-edit-q-close")?.click();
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
