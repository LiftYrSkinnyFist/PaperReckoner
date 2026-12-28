(async () => {
  const params = new URLSearchParams(window.location.search);
  const sid = params.get("sid");
  let raw =
    (sid ? localStorage.getItem("paper_reckoner_session_" + sid) || localStorage.getItem("pr_practice_" + sid) : null) ||
    localStorage.getItem("pr_practice_set");
  let data = raw ? JSON.parse(raw) : null;
  if (!data && sid) {
    try {
      const sres = await fetch(`/api/practice/session/${encodeURIComponent(sid)}`);
      if (sres.ok) data = await sres.json();
    } catch (_) {}
  }

  if (!data) {
    document.getElementById("pr-slide-counter").textContent = "No set loaded";
    document.getElementById("pr-slide").innerHTML = "<p>No presentation set found. Open from the Paper Builder.</p>";
    return;
  }

  const domain = data.domain || "caie_9702_p1";
  const itemsList = data.items || (data.qids || data.ids || []).map((qid) => ({ domain, qid }));
  const itemMap = {};
  const itemDomains = {};
  itemsList.forEach((it) => {
    itemMap[it.qid] = it;
    itemDomains[it.qid] = it.domain || domain;
  });
  const ids = itemsList.map((it) => it.qid);
  const isMixed = new Set(Object.values(itemDomains)).size > 1;
  const choicesMap = data.choicesMap || {};
  const extMap = data.extMap || {};

  function isStructuredItem(qid) {
    const info = itemMap[qid] || {};
    if (info.has_mcq_answer === false) return true;
    if (info.format_type === "structured" || info.grading_mode === "structured") return true;
    if (data.grading_mode === "structured" || data.format_type === "structured") return true;
    return false;
  }

  function renderMdSafe(rawText, dom) {
    const fn = window.PRNoteFocus && window.PRNoteFocus.renderSavedNoteMarkdown;
    if (typeof fn === "function") return fn(rawText, dom);
    return String(rawText || "").replace(/</g, "&lt;").replace(/\n/g, "<br>");
  }

  const DOMAIN_LABELS = {
    caie_9701_p1: "CAIE 9701 Chemistry",
    caie_9702_p1: "CAIE 9702 Physics",
    caie_9708_p1: "CAIE 9708 Economics",
    bpho_mcq: "BPhO MCQ",
    esat_physics: "ESAT Physics",
    tmua: "TMUA",
  };
  document.getElementById("pr-domain").textContent = isMixed ? "MIXED SET" : (DOMAIN_LABELS[domain] || domain.toUpperCase());

  let curIdx = 0;
  const slideStates = {}; // qid -> { choice, result }

  const jumpSel = document.getElementById("pr-jump");
  ids.forEach((qid, idx) => {
    const opt = document.createElement("option");
    opt.value = String(idx);
    opt.textContent = `${idx + 1}. ${qid}`;
    jumpSel.appendChild(opt);
  });

  function getChoiceLetters(qid) {
    const cnt = Math.min(8, Math.max(4, Number(choicesMap[qid]) || 4));
    return ["A", "B", "C", "D", "E", "F", "G", "H"].slice(0, cnt);
  }

  function renderFeedback(qid) {
    const st = slideStates[qid];
    const optsEl = document.getElementById("pr-opts");
    const fbEl = document.getElementById("pr-feedback");
    const erBox = document.getElementById("pr-er-box");

    optsEl.querySelectorAll(".opt-btn").forEach((b) => {
      b.classList.remove("selected", "correct", "wrong");
    });

    if (!st || !st.result) {
      fbEl.classList.add("hidden");
      fbEl.classList.remove("is-correct", "is-wrong");
      erBox.classList.add("hidden");
      erBox.innerHTML = "";
      return;
    }

    const res = st.result;
    const validAnswers = String(res.correct_answer || "")
      .split("/")
      .map((s) => s.trim().toUpperCase())
      .filter(Boolean);

    optsEl.querySelectorAll(".opt-btn").forEach((b) => {
      const letter = (b.dataset.opt || "").toUpperCase();
      if (validAnswers.includes(letter)) {
        b.classList.add("correct");
      } else if (res.choice && letter === res.choice.toUpperCase() && res.is_correct === false) {
        b.classList.add("wrong");
      }
    });

    const hasAns = Boolean(res.correct_answer && String(res.correct_answer).trim());
    if (hasAns) {
      fbEl.classList.remove("hidden", "is-correct", "is-wrong");
      if (res.is_correct === true) {
        fbEl.classList.add("is-correct");
        fbEl.textContent = `Correct — Official Answer: ${res.correct_answer}`;
      } else if (res.is_correct === false) {
        fbEl.classList.add("is-wrong");
        fbEl.textContent = `Incorrect (Selected ${res.choice}) — Official Answer: ${res.correct_answer}`;
      } else {
        fbEl.textContent = `Official Answer: ${res.correct_answer}`;
      }
    } else {
      fbEl.classList.add("hidden");
      fbEl.classList.remove("is-correct", "is-wrong");
      fbEl.textContent = "";
    }

    const itemDom = itemDomains[qid] || domain;
    const info = itemMap[qid] || {};
    const erLabel = res.er_label || info.er_label || (res.has_er ? "Examiner's Report" : "");
    const erText = res.er_text || info.er_text || "";
    const erUrl = res.er_url || info.er_img_url || null;
    if ((res.has_er || erText || erUrl) && erLabel) {
      let inner = `<div class="pr-er-title">${erLabel}</div>`;
      if (erUrl) {
        inner += `<img class="pr-er-img" src="${erUrl}" alt="${erLabel}">`;
      }
      if (erText) {
        const isHtml = /^\s*</.test(erText) && /<\/[a-z]+>/i.test(erText);
        inner += `<div class="md-note md-er pr-er-md">${isHtml ? erText : renderMdSafe(erText, itemDom)}</div>`;
      }
      erBox.innerHTML = inner;
      erBox.classList.remove("hidden");
    } else {
      erBox.classList.add("hidden");
      erBox.innerHTML = "";
    }
  }

  async function checkOrReveal(choice) {
    if (!ids.length) return;
    const qid = ids[curIdx];
    const itemDom = itemDomains[qid] || domain;
    try {
      const resp = await fetch(`/api/present/check?domain=${encodeURIComponent(itemDom)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ domain: itemDom, qid, choice }),
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        throw new Error(err.detail || `HTTP ${resp.status}`);
      }
      const dataRes = await resp.json();
      slideStates[qid] = { choice, result: dataRes };
      renderFeedback(qid);
    } catch (err) {
      const fbEl = document.getElementById("pr-feedback");
      fbEl.classList.remove("hidden", "is-correct");
      fbEl.classList.add("is-wrong");
      fbEl.textContent = `Check failed: ${err.message || err}`;
    }
  }

  function renderSlide() {
    if (!ids.length) return;
    const qid = ids[curIdx];
    const itemDom = itemDomains[qid] || domain;
    const itemInfo = itemMap[qid] || {};
    document.getElementById("pr-slide-counter").textContent = `Slide ${curIdx + 1} / ${ids.length}`;
    document.getElementById("pr-qnum").textContent = `Question ${curIdx + 1}`;
    document.getElementById("pr-qid").textContent = isMixed ? `${itemDom} · ${qid}` : qid;
    document.getElementById("pr-ext-badge").classList.toggle("hidden", !extMap[qid]);

    const qimgEl = document.getElementById("pr-qimg");
    const qmdEl = document.getElementById("pr-qmd");
    const useMarkdownBody = Boolean(
      (itemInfo.effective_render_mode === "markdown" && itemInfo.body_md) ||
      (!itemInfo.q_img_url && itemInfo.body_md)
    );
    if (useMarkdownBody) {
      if (qimgEl) {
        qimgEl.classList.add("hidden");
        qimgEl.removeAttribute("src");
        qimgEl.alt = "";
      }
      if (qmdEl) {
        qmdEl.innerHTML = renderMdSafe(itemInfo.body_md, itemDom);
        qmdEl.classList.remove("hidden");
      }
    } else {
      if (qmdEl) {
        qmdEl.classList.add("hidden");
        qmdEl.innerHTML = "";
      }
      if (qimgEl) {
        qimgEl.classList.remove("hidden");
        qimgEl.src = itemInfo.q_img_url || `/assets/${itemDom}/q_crops/${qid}.png`;
        qimgEl.alt = qid;
      }
    }

    jumpSel.value = String(curIdx);
    document.getElementById("btn-prev").disabled = curIdx === 0;
    document.getElementById("btn-next").disabled = curIdx === ids.length - 1;

    const optsEl = document.getElementById("pr-opts");
    optsEl.innerHTML = "";
    const structured = isStructuredItem(qid);
    optsEl.classList.toggle("hidden", structured);
    if (!structured) {
      getChoiceLetters(qid).forEach((ch) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "opt-btn";
        btn.dataset.opt = ch;
        btn.textContent = ch;
        btn.addEventListener("click", () => checkOrReveal(ch));
        optsEl.appendChild(btn);
      });
    }
    const revBtn = document.getElementById("btn-reveal");
    if (revBtn) {
      revBtn.textContent = structured ? "Reveal Examiner's Report" : "Reveal Answer";
    }

    renderFeedback(qid);
  }

  function resetCurrentSlide() {
    if (!ids.length) return;
    delete slideStates[ids[curIdx]];
    renderFeedback(ids[curIdx]);
  }

  const ICON_FS_ENTER =
    '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/></svg>';
  const ICON_FS_EXIT =
    '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="4 14 10 14 10 20"/><polyline points="20 10 14 10 14 4"/><line x1="14" y1="10" x2="21" y2="3"/><line x1="3" y1="21" x2="10" y2="14"/></svg>';

  function renderFullscreenBtn() {
    const fsBtn = document.getElementById("btn-fullscreen");
    if (!fsBtn) return;
    const isFs = Boolean(document.fullscreenElement);
    fsBtn.innerHTML = isFs ? ICON_FS_EXIT : ICON_FS_ENTER;
    const label = isFs ? "Exit Fullscreen" : "Fullscreen";
    fsBtn.title = label;
    fsBtn.setAttribute("aria-label", label);
    fsBtn.setAttribute("aria-pressed", isFs ? "true" : "false");
  }

  function toggleFullscreen() {
    if (!document.fullscreenElement) {
      document.documentElement.requestFullscreen?.().catch(() => {});
    } else {
      document.exitFullscreen?.().catch(() => {});
    }
  }
  document.addEventListener("fullscreenchange", renderFullscreenBtn);
  renderFullscreenBtn();

  document.getElementById("btn-prev").addEventListener("click", () => {
    if (curIdx > 0) {
      curIdx -= 1;
      renderSlide();
    }
  });
  document.getElementById("btn-next").addEventListener("click", () => {
    if (curIdx < ids.length - 1) {
      curIdx += 1;
      renderSlide();
    }
  });
  jumpSel.addEventListener("change", () => {
    curIdx = Number(jumpSel.value) || 0;
    renderSlide();
  });
  document.getElementById("btn-reveal").addEventListener("click", () => checkOrReveal(null));
  document.getElementById("btn-reset").addEventListener("click", resetCurrentSlide);
  document.getElementById("btn-fullscreen").addEventListener("click", toggleFullscreen);

  document.addEventListener("keydown", (e) => {
    if (e.target && ["INPUT", "TEXTAREA", "SELECT"].includes(e.target.tagName)) return;
    if (e.key === "ArrowLeft" || e.key === "PageUp") {
      e.preventDefault();
      if (curIdx > 0) { curIdx -= 1; renderSlide(); }
    } else if (e.key === "ArrowRight" || e.key === "PageDown") {
      e.preventDefault();
      if (curIdx < ids.length - 1) { curIdx += 1; renderSlide(); }
    } else if (e.key === " ") {
      e.preventDefault();
      checkOrReveal(null);
    } else if (e.key.toUpperCase() === "R") {
      e.preventDefault();
      resetCurrentSlide();
    } else if (e.key.toUpperCase() === "F") {
      e.preventDefault();
      toggleFullscreen();
    } else {
      const k = e.key.toUpperCase();
      if (/^[A-H]$/.test(k) && ids.length && !isStructuredItem(ids[curIdx])) {
        const valid = getChoiceLetters(ids[curIdx]);
        if (valid.includes(k)) {
          e.preventDefault();
          checkOrReveal(k);
        }
      }
    }
  });

  renderSlide();
})();
