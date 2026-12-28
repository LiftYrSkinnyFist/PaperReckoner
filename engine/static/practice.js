(async () => {
  const params = new URLSearchParams(window.location.search);
  const sid = params.get("sid");
  let data = null;
  if (sid) {
    try {
      const sres = await fetch(`/api/practice/session/${encodeURIComponent(sid)}`);
      if (sres.ok) data = await sres.json();
    } catch (_) {}
  }
  if (!data) {
    const raw = (sid ? localStorage.getItem("paper_reckoner_session_" + sid) || localStorage.getItem("pr_practice_" + sid) : null) || localStorage.getItem("pr_practice_set");
    data = raw ? JSON.parse(raw) : null;
  }
  if (!data) {
    document.getElementById("p-subtitle").textContent = "No practice set found. Open from the Paper Builder.";
    return;
  }
  const domain = data.domain || "";
  const itemsList = data.items || (data.qids || data.ids || []).map((qid) => ({ domain, qid }));
  const ids = itemsList.map((it) => it.qid);
  const itemDomains = {};
  itemsList.forEach((it) => { itemDomains[it.qid] = it.domain || domain; });
  const isMixed = new Set(Object.values(itemDomains)).size > 1;
  const timeLimitMin = Math.max(0, Math.floor(Number(params.get("t") ?? data.time_limit_min ?? 0)));
  const autoSubmit = params.has("auto")
    ? params.get("auto") !== "0"
    : (data.auto_submit !== undefined ? Boolean(data.auto_submit) : true);
  const isTimed = timeLimitMin > 0;
  const totalLimitSec = timeLimitMin * 60;
  const ssKey = "pr_timer_state_" + (sid || "default");

  const answers = {};
  let submitted = false;
  let paused = false;

  const ICON_BOOKMARK_OUTLINE =
    '<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 4h12v17l-6-4-6 4V4z"/></svg>';
  const ICON_BOOKMARK_FILLED =
    '<svg viewBox="0 0 24 24" width="14" height="14" fill="currentColor" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 4h12v17l-6-4-6 4V4z"/></svg>';

  function setBookmarkIconBtn(btn, isSaved) {
    if (!btn) return;
    const saved = Boolean(isSaved);
    btn.classList.toggle("saved", saved);
    btn.innerHTML = saved ? ICON_BOOKMARK_FILLED : ICON_BOOKMARK_OUTLINE;
    btn.title = saved ? "Saved" : "Save";
    btn.setAttribute("aria-label", saved ? "Saved" : "Save");
    btn.setAttribute("aria-pressed", saved ? "true" : "false");
  }
  let seconds = 0; // elapsed seconds
  let remainingSec = isTimed ? totalLimitSec : 0;
  let overtimeSec = 0;
  let savedSet = new Set();

  try {
    const savedStateRaw = sessionStorage.getItem(ssKey);
    if (savedStateRaw) {
      const st = JSON.parse(savedStateRaw);
      if (st && typeof st === "object") {
        Object.assign(answers, st.answers || {});
        paused = Boolean(st.paused);
        const dtSec = (!paused && st.lastTickMs)
          ? Math.max(0, Math.floor((Date.now() - Number(st.lastTickMs)) / 1000))
          : 0;
        seconds = Math.max(0, Number(st.elapsedSec || 0) + dtSec);
        if (isTimed) {
          const prevRem = Number(st.remainingSec ?? totalLimitSec);
          if (prevRem > 0) {
            const nextRem = prevRem - dtSec;
            if (nextRem >= 0) {
              remainingSec = nextRem;
            } else {
              remainingSec = 0;
              overtimeSec = Math.abs(nextRem);
            }
          } else {
            remainingSec = 0;
            overtimeSec = Number(st.overtimeSec || 0) + dtSec;
          }
        }
      }
    }
  } catch (_) {}

  function persistSessionState() {
    if (submitted) return;
    try {
      sessionStorage.setItem(
        ssKey,
        JSON.stringify({
          answers,
          elapsedSec: seconds,
          remainingSec,
          overtimeSec,
          paused,
          lastTickMs: Date.now(),
        })
      );
    } catch (_) {}
  }

  function renderSavedNoteMarkdown(rawText, dom) {
    if (window.PRNoteFocus && typeof window.PRNoteFocus.renderSavedNoteMarkdown === "function") {
      return window.PRNoteFocus.renderSavedNoteMarkdown(rawText, dom);
    }
    return String(rawText || "");
  }

  // Pre-submit: only sync bookmark status (never fetch/store/display note text before submit)
  fetch(`/api/bookmarks?domain=${encodeURIComponent(isMixed ? "all" : domain)}`)
    .then((r) => (r.ok ? r.json() : null))
    .then((bmData) => {
      if (!bmData) return;
      savedSet = new Set((bmData.items || []).map((it) => it.qid));
      ids.forEach((qid) => {
        const isSaved = savedSet.has(qid);
        const navBtn = document.getElementById(`nav-${qid}`);
        const bmBtn = document.getElementById(`bm-${qid}`);
        if (navBtn) navBtn.classList.toggle("bookmarked", isSaved);
        if (bmBtn) setBookmarkIconBtn(bmBtn, isSaved);
      });
    })
    .catch(() => {});

  document.getElementById("p-domain").textContent = data.domain_label || domain.toUpperCase();
  document.getElementById("p-subtitle").textContent = `${data.title || "Practice Set"} (${ids.length} questions)`;

  const progressEl = document.getElementById("p-progress");
  const timerEl = document.getElementById("p-timer");
  const mainEl = document.getElementById("p-questions");
  const navEl = document.getElementById("p-nav-grid");

  function formatSec(sec) {
    const sAbs = Math.max(0, Math.floor(sec));
    const m = String(Math.floor(sAbs / 60)).padStart(2, "0");
    const s = String(sAbs % 60).padStart(2, "0");
    return `${m}:${s}`;
  }

  function renderPauseBtn() {
    const pauseBtn = document.getElementById("btn-pause");
    if (!pauseBtn) return;
    const svg = paused
      ? '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="7 4 19 12 7 20 7 4"/></svg>'
      : '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="9" y1="5" x2="9" y2="19"/><line x1="15" y1="5" x2="15" y2="19"/></svg>';
    const label = paused ? "Resume" : "Pause";
    pauseBtn.innerHTML = svg;
    pauseBtn.title = label;
    pauseBtn.setAttribute("aria-label", label);
    pauseBtn.setAttribute("aria-pressed", paused ? "true" : "false");
  }

  function updateTimerUI() {
    if (!isTimed) {
      timerEl.textContent = formatSec(seconds);
      timerEl.classList.remove("timer-amber", "timer-red");
      return;
    }
    if (remainingSec > 0) {
      timerEl.textContent = formatSec(remainingSec);
      timerEl.classList.toggle("timer-amber", remainingSec <= 300 && remainingSec > 60);
      timerEl.classList.toggle("timer-red", remainingSec <= 60);
    } else {
      timerEl.textContent = overtimeSec > 0 ? `+${formatSec(overtimeSec)}` : "00:00";
      timerEl.classList.remove("timer-amber");
      timerEl.classList.add("timer-red");
    }
  }

  function updateProgress() {
    progressEl.textContent = `${Object.keys(answers).length} / ${ids.length}`;
  }

  renderPauseBtn();
  updateTimerUI();

  const timerHandle = setInterval(() => {
    if (paused || submitted) return;
    seconds += 1;
    if (isTimed) {
      if (remainingSec > 0) {
        remainingSec -= 1;
        updateTimerUI();
        persistSessionState();
        if (remainingSec === 0 && autoSubmit) {
          submitAndGrade("auto");
        }
      } else {
        overtimeSec += 1;
        updateTimerUI();
        persistSessionState();
      }
    } else {
      updateTimerUI();
      persistSessionState();
    }
  }, 1000);

  document.getElementById("btn-pause").addEventListener("click", () => {
    if (submitted) return;
    paused = !paused;
    renderPauseBtn();
    persistSessionState();
  });

  const itemMetaMap = {};
  (data.items || []).forEach((it) => {
    if (it && it.qid) itemMetaMap[it.qid] = it;
  });

  let prevDomParent = null;
  ids.forEach((qid, idx) => {
    const num = idx + 1;
    const navBtn = document.createElement("button");
    navBtn.className = "nav-cell";
    navBtn.id = `nav-${qid}`;
    navBtn.textContent = num;
    navBtn.addEventListener("click", () => {
      document.getElementById(`card-${qid}`).scrollIntoView({ behavior: "smooth", block: "start" });
    });
    navEl.appendChild(navBtn);

    const itemInfo = itemMetaMap[qid] || {};
    const itemDom = itemDomains[qid] || domain;
    const isStructured = itemInfo.has_mcq_answer === false
      || (itemInfo.has_mcq_answer === undefined && (itemInfo.format_type === "structured" || /_qp_[24]\d_/.test(qid)));
    const parentQid = itemInfo.parent_qid || "";
    const hasStem = Boolean(itemInfo.has_stem && itemInfo.stem_img_url);
    const samePrevParent = Boolean(
      idx > 0 &&
      parentQid &&
      prevDomParent &&
      prevDomParent.dom === itemDom &&
      prevDomParent.parent === parentQid
    );
    const showStem = hasStem && !samePrevParent;
    prevDomParent = { dom: itemDom, parent: parentQid };
    const isSaved = savedSet.has(qid);
    const card = document.createElement("div");
    card.className = "p-card" + (samePrevParent && hasStem ? " p-card-sibling" : "");
    card.id = `card-${qid}`;
    const optsHtml = isStructured
      ? `${(itemInfo.has_ms || itemInfo.has_er) ? `<button type="button" class="btn-sec btn-reveal-ms" id="rev-${qid}">Show Mark Scheme &amp; Examiner's Report</button>` : ""}
         <button type="button" class="opt-btn" data-opt="CORRECT">Mark Correct</button>
         <button type="button" class="opt-btn" data-opt="WRONG">Mark Wrong</button>`
      : (Array.isArray(itemInfo.options) && itemInfo.options.length > 0
          ? itemInfo.options.map((ch) => String(ch))
          : ["A", "B", "C", "D", "E", "F", "G", "H"]
              .slice(0, Math.min(8, Math.max(4, (data.choicesMap && Number(data.choicesMap[qid])) || 4))))
          .map((ch) => `<button type="button" class="opt-btn" data-opt="${ch}">${ch}</button>`)
          .join("");
    const msHtml = (isStructured && (itemInfo.has_ms || itemInfo.has_er))
      ? `<div class="p-er-box hidden" id="ms-${qid}">
           ${itemInfo.has_ms ? `<div class="p-er-title">Official Mark Scheme</div>
           <img class="p-er-img" src="${itemInfo.ms_img_url || `/assets/${itemDom}/ms_crops/${qid}.png`}" alt="Official Mark Scheme">` : ""}
           ${itemInfo.has_er ? `<div class="p-er-title" style="margin-top:10px;">${itemInfo.er_label || "Examiner's Report"}</div>
           ${itemInfo.er_img_url ? `<img class="p-er-img" src="${itemInfo.er_img_url}" alt="Examiner's Report">` : ""}
           ${itemInfo.er_text ? `<div class="md-note md-er p-er-md" id="ms-er-md-${qid}"></div>` : ""}` : ""}
         </div>`
      : "";
    const useMarkdownBody = Boolean(
      (itemInfo.effective_render_mode === "markdown" && itemInfo.body_md) ||
      (!itemInfo.q_img_url && itemInfo.body_md)
    );
    const qBodyHtml = useMarkdownBody
      ? `<div class="md-note md-stem p-qmd" id="qmd-${qid}"></div>`
      : `<img class="p-qimg" src="${itemInfo.q_img_url || `/assets/${itemDom}/q_crops/${qid}.png`}" alt="${qid}">`;
    card.innerHTML = `
      <div class="p-card-hdr">
        <span class="p-qnum">Question ${num}</span>
        <div class="p-hdr-right">
          ${isMixed ? `<span class="ext-badge">${itemDom}</span>` : ""}
          <span class="p-qid">${qid}</span>${(data.extMap && data.extMap[qid]) ? '<span class="ext-badge">EXT</span>' : ''}
          <button type="button" class="btn-bookmark${isSaved ? " saved" : ""}" id="bm-${qid}" title="${isSaved ? "Saved" : "Save"}" aria-label="${isSaved ? "Saved" : "Save"}" aria-pressed="${isSaved ? "true" : "false"}">${isSaved ? ICON_BOOKMARK_FILLED : ICON_BOOKMARK_OUTLINE}</button>
        </div>
      </div>
      ${showStem ? `<div class="subpart-lbl">Shared Stem</div><img class="p-qimg" src="${itemInfo.stem_img_url}" alt="${parentQid || qid}_stem" style="margin-bottom:8px;">` : (hasStem && samePrevParent ? `<div class="subpart-lbl subpart-cont">Continues from Q${idx}</div>` : "")}
      ${itemInfo.part ? `<div class="subpart-lbl">Part (${itemInfo.part})</div>` : ""}
      ${qBodyHtml}
      <div class="p-opts" id="opts-${qid}">
        ${optsHtml}
      </div>
      ${msHtml}
      <div class="p-er-box hidden" id="er-${qid}"></div>
      <div class="p-note-box hidden" id="review-note-${qid}"></div>
    `;
    if (useMarkdownBody) {
      const qmdEl = card.querySelector(`#qmd-${qid}`);
      if (qmdEl) {
        const mdFn = (window.PRNoteFocus && window.PRNoteFocus.renderSavedNoteMarkdown) || window.renderSavedNoteMarkdown;
        if (typeof mdFn === "function") {
          qmdEl.innerHTML = mdFn(itemInfo.body_md, itemDom);
        } else {
          qmdEl.textContent = itemInfo.body_md;
        }
      }
    }
    if (isStructured && itemInfo.er_text) {
      const erMdEl = card.querySelector(`#ms-er-md-${qid}`);
      if (erMdEl) {
        const mdFn = (window.PRNoteFocus && window.PRNoteFocus.renderSavedNoteMarkdown) || window.renderSavedNoteMarkdown;
        if (typeof mdFn === "function") {
          erMdEl.innerHTML = mdFn(itemInfo.er_text, itemDom);
        } else {
          erMdEl.textContent = itemInfo.er_text;
        }
      }
    }
    const revBtn = card.querySelector(`#rev-${qid}`);
    const msBox = card.querySelector(`#ms-${qid}`);
    if (revBtn && msBox) {
      revBtn.addEventListener("click", () => {
        const nowHidden = msBox.classList.toggle("hidden");
        revBtn.textContent = nowHidden ? "Show Mark Scheme & Examiner's Report" : "Hide Mark Scheme & Examiner's Report";
      });
    }
    const bmBtn = card.querySelector(`#bm-${qid}`);

    bmBtn.addEventListener("click", async () => {
      const res = await fetch(`/api/bookmarks/toggle?domain=${encodeURIComponent(itemDom)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ domain: itemDom, qid }),
      });
      if (!res.ok) return;
      const resData = await res.json();
      if (resData.bookmarked) {
        savedSet.add(qid);
        setBookmarkIconBtn(bmBtn, true);
        navBtn.classList.add("bookmarked");
      } else {
        savedSet.delete(qid);
        setBookmarkIconBtn(bmBtn, false);
        navBtn.classList.remove("bookmarked");
      }
    });
    card.querySelectorAll(".opt-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (submitted) return;
        answers[qid] = btn.dataset.opt;
        card.querySelectorAll(".opt-btn").forEach((b) => b.classList.remove("selected"));
        btn.classList.add("selected");
        navBtn.classList.add("answered");
        updateProgress();
        persistSessionState();
      });
    });
    if (answers[qid]) {
      const selBtn = card.querySelector(`.opt-btn[data-opt="${answers[qid]}"]`);
      if (selBtn) selBtn.classList.add("selected");
      navBtn.classList.add("answered");
    }
    mainEl.appendChild(card);
  });
  updateProgress();
  if (isTimed && remainingSec === 0 && autoSubmit && !submitted) {
    setTimeout(() => submitAndGrade("auto"), 50);
  }

  async function submitAndGrade(triggerMode = "manual") {
    if (submitted || !ids.length) return;
    submitted = true;
    clearInterval(timerHandle);
    try {
      sessionStorage.removeItem(ssKey);
    } catch (_) {}
    const submitBtn = document.getElementById("btn-submit");
    const pauseBtn = document.getElementById("btn-pause");
    submitBtn.disabled = true;
    submitBtn.title = "Submitting...";
    submitBtn.setAttribute("aria-label", "Submitting...");
    document.querySelectorAll(".opt-btn").forEach((b) => { b.disabled = true; });

    const fullAnswers = {};
    ids.forEach((qid) => {
      fullAnswers[qid] = answers[qid] || "";
    });

    try {
      const res = await fetch(`/api/grade?domain=${encodeURIComponent(domain)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ domain, answers: fullAnswers, item_domains: itemDomains, duration_sec: seconds, session_id: sid || "" }),
      });
      if (!res.ok) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || `HTTP ${res.status}`);
      }
      const graded = await res.json();
      const score = Number(graded.score ?? 0);
      const total = Number(graded.total ?? ids.length);
      const pct = total > 0 ? Math.round((score / total) * 100) : 0;

      if (pauseBtn) pauseBtn.disabled = true;
      submitBtn.title = "Submitted";
      submitBtn.setAttribute("aria-label", "Submitted");
      const banner = document.getElementById("p-score-banner");
      const elapsedStr = formatSec(seconds);
      if (isTimed) {
        const limitStr = formatSec(totalLimitSec);
        const prefix = triggerMode === "auto" ? "Time up — submitted automatically | " : "";
        banner.textContent = `${prefix}Score: ${score} / ${total} (${pct}%) — Completed in ${elapsedStr} / ${limitStr}`;
      } else {
        banner.textContent = `Score: ${score} / ${total} (${pct}%) — Time: ${elapsedStr}`;
      }
      banner.classList.remove("hidden");

      const items = graded.items || {};
      Object.entries(items).forEach(([qid, info]) => {
        const isCorrect = Boolean(info.correct);
        const chosen = String(info.chosen || "").trim().toUpperCase();
        const validAnswers = String(info.answer || "")
          .split("/")
          .map((s) => s.trim().toUpperCase())
          .filter(Boolean);

        const navBtn = document.getElementById(`nav-${qid}`);
        const optsEl = document.getElementById(`opts-${qid}`);
        if (navBtn) {
          navBtn.classList.remove("answered");
          navBtn.classList.add(isCorrect ? "correct" : "wrong");
        }
        if (optsEl) {
          optsEl.querySelectorAll(".opt-btn").forEach((b) => {
            b.classList.remove("selected");
            b.disabled = true;
            const optVal = (b.dataset.opt || "").toUpperCase();
            if (info.format_type === "structured" || optVal === "CORRECT" || optVal === "WRONG") {
              if (optVal === "CORRECT" && isCorrect) b.classList.add("correct");
              else if (optVal === "WRONG" && !isCorrect) b.classList.add("wrong");
            } else {
              if (validAnswers.includes(optVal)) b.classList.add("correct");
              else if (optVal === chosen && !isCorrect) b.classList.add("wrong");
            }
          });
        }
        const erBox = document.getElementById(`er-${qid}`);
        if (erBox) {
          const itemDom = info.domain || itemDomains[qid] || domain;
          const erLabel = info.er_label || "Examiner's Report / Solution";
          const sessionItem = (data.items || []).find((x) => x.qid === qid) || {};
          const erText = info.er_text || sessionItem.er_text || "";
          const erImgUrl = info.er_img_url || sessionItem.er_img_url || null;
          if (!erLabel || (!erText && !erImgUrl && !info.er_html)) {
            erBox.classList.add("hidden");
            erBox.innerHTML = "";
          } else if (erText || (info.has_er && !erImgUrl)) {
            const mdFn = (window.PRNoteFocus && window.PRNoteFocus.renderSavedNoteMarkdown) || window.renderSavedNoteMarkdown;
            const erMdHtml = erText
              ? (typeof mdFn === "function" ? mdFn(erText, itemDom) : erText.replace(/</g, "&lt;"))
              : "";
            erBox.innerHTML = `<div class="p-er-title">${erLabel}</div>` +
              (erImgUrl ? `<img class="p-er-img" src="${erImgUrl}" alt="${erLabel}">` : "") +
              (erMdHtml ? `<div class="md-note md-er p-er-md">${erMdHtml}</div>` : "");
            erBox.classList.remove("hidden");
          } else {
            erBox.innerHTML = `<div class="p-er-title">${erLabel}</div>
              <img class="p-er-img" src="${erImgUrl || `/assets/${itemDom}/er_crops/${qid}.png`}" alt="${erLabel}">`;
            const erImg = erBox.querySelector("img");
            erImg.addEventListener("load", () => {
              erBox.classList.remove("hidden");
            });
            erImg.addEventListener("error", () => {
              if (info.er_html) {
                erBox.innerHTML = `<div class="p-er-title">${erLabel}</div>${info.er_html}`;
                erBox.classList.remove("hidden");
              } else {
                erBox.classList.add("hidden");
                erBox.innerHTML = "";
              }
            });
          }
        }
      });
      // Reveal saved & unsaved notes ONLY after submission
      try {
        const bmRes = await fetch(`/api/bookmarks?domain=${encodeURIComponent(isMixed ? "all" : domain)}&scope=notes`);
        if (bmRes.ok) {
          const bmData = await bmRes.json();
          const noteByKey = {};
          (bmData.items || []).forEach((it) => {
            noteByKey[`${it.domain}::${it.qid}`] = it.note || "";
          });
          const renderReviewNoteBox = (qid, itemDom, noteVal) => {
            const box = document.getElementById(`review-note-${qid}`);
            if (!box) return;
            const expSvg = (window.PRNoteFocus && window.PRNoteFocus.EXPAND_SVG) || "+";
            const openFocus = (draftVal) => {
              if (!window.PRNoteFocus) return;
              window.PRNoteFocus.openNoteFocusModal(
                {
                  domain: itemDom,
                  qid,
                  img_url: itemInfo.q_img_url || null,
                  snippet: itemInfo.body_md || "",
                  note: noteVal,
                  afterSave: async (savedTxt) => {
                    renderReviewNoteBox(qid, itemDom, savedTxt);
                  },
                },
                draftVal
              );
            };

            const openInlineInput = (initialVal) => {
              box.innerHTML =
                `<div class="p-note-input-wrap">` +
                `<textarea class="bookmark-note" rows="2" placeholder="Add note (Enter for newline; Ctrl+Enter or blur to save)..."></textarea>` +
                `<button type="button" class="btn-expand-note-inline" title="Expand editor" aria-label="Expand note editor">${expSvg}</button>` +
                `</div>`;
              const inp = box.querySelector("textarea.bookmark-note");
              const expBtn = box.querySelector(".btn-expand-note-inline");
              const autoResize = () => {
                inp.style.height = "auto";
                inp.style.height = Math.min(260, Math.max(54, inp.scrollHeight)) + "px";
              };
              const normNl = (s) => String(s || "").replace(/\r\n?/g, "\n");
              inp.value = normNl(initialVal);
              autoResize();
              inp.focus();
              inp.setSelectionRange(inp.value.length, inp.value.length);

              let expanding = false;
              expBtn.addEventListener("mousedown", (ev) => {
                ev.preventDefault();
                expanding = true;
              });
              expBtn.addEventListener("click", (ev) => {
                ev.stopPropagation();
                openFocus(normNl(inp.value));
              });

              inp.addEventListener("input", autoResize);
              inp.addEventListener("paste", () => {
                setTimeout(autoResize, 0);
              });

              const commit = async () => {
                if (expanding) return;
                const val = normNl(inp.value);
                if (val === normNl(noteVal)) {
                  renderReviewNoteBox(qid, itemDom, noteVal);
                  return;
                }
                const r = await fetch(`/api/bookmarks/note?domain=${encodeURIComponent(itemDom)}`, {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ domain: itemDom, qid, note: val }),
                });
                if (r.ok) {
                  renderReviewNoteBox(qid, itemDom, val);
                }
              };
              inp.addEventListener("blur", commit);
              inp.addEventListener("keydown", (ev) => {
                if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter" && !ev.isComposing) {
                  ev.preventDefault();
                  inp.blur();
                } else if (ev.key === "Escape") {
                  ev.preventDefault();
                  expanding = true;
                  renderReviewNoteBox(qid, itemDom, noteVal);
                }
              });
            };

            if ((noteVal || "").trim()) {
              box.innerHTML =
                `<div class="p-er-title">Your Note</div>` +
                `<div class="p-note-view-row">` +
                `<div class="md-note">${renderSavedNoteMarkdown(noteVal, itemDom)}</div>` +
                `<button type="button" class="btn-expand-note-inline" title="Expand editor" aria-label="Expand note editor">${expSvg}</button>` +
                `</div>`;
              box.classList.remove("hidden");
              box.querySelector(".btn-expand-note-inline").addEventListener("click", (ev) => {
                ev.stopPropagation();
                openFocus(noteVal);
              });
              box.querySelector(".p-note-view-row").addEventListener("click", (ev) => {
                if (ev.target && ev.target.closest && ev.target.closest("a")) return;
                const sel = window.getSelection();
                if (sel && sel.toString().length > 0) return;
                openInlineInput(noteVal);
              });
            } else {
              box.innerHTML =
                `<div class="p-note-input-wrap" style="justify-content:space-between;align-items:center;">` +
                `<span class="p-note-add-strip">Add note...</span>` +
                `<button type="button" class="btn-expand-note-inline" title="Expand editor" aria-label="Expand note editor">${expSvg}</button>` +
                `</div>`;
              box.classList.remove("hidden");
              box.querySelector(".p-note-add-strip").addEventListener("click", () => openInlineInput(""));
              box.querySelector(".btn-expand-note-inline").addEventListener("click", (ev) => {
                ev.stopPropagation();
                openFocus("");
              });
            }
          };

          ids.forEach((qid) => {
            const itemDom = itemDomains[qid] || domain;
            const key = `${itemDom}::${qid}`;
            const noteTxt = noteByKey[key] || "";
            renderReviewNoteBox(qid, itemDom, noteTxt);
          });
        }
      } catch (_) {}
    } catch (err) {
      submitted = false;
      submitBtn.disabled = false;
      document.querySelectorAll(".opt-btn").forEach((b) => { b.disabled = false; });
      alert(`Grading failed: ${err.message || err}`);
    }
  }

  document.getElementById("btn-submit").addEventListener("click", () => submitAndGrade("manual"));
})();
