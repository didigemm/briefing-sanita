(() => {
  "use strict";

  const CATEGORIES = [
    "Tutte",
    "Governance",
    "Finanziamento & Manovra",
    "Personale & Contratti",
    "Territorio & DM 77",
    "Digitale, IA & HTA",
    "Farmaceutica",
    "Approfondimento",
  ];

  const state = {
    briefing: null,
    archiveDays: [],
    activeDate: null,
    latestDate: null,
    selectedCategory: "Tutte",
    selectedSource: "Tutte",
    query: "",
  };

  const els = {
    headerMeta: document.getElementById("header-meta"),
    themeToggle: document.getElementById("theme-toggle"),
    archiveBanner: document.getElementById("archive-banner"),
    archiveBannerText: document.getElementById("archive-banner-text"),
    btnBackToday: document.getElementById("btn-back-today"),

    podcastTitle: document.getElementById("podcast-title"),
    podcastUpdated: document.getElementById("podcast-updated"),
    podcastDurationText: document.getElementById("podcast-duration-text"),
    audio: document.getElementById("audio-el"),
    btnPlay: document.getElementById("btn-play"),
    iconPlay: document.getElementById("icon-play"),
    iconPause: document.getElementById("icon-pause"),
    btnBack15: document.getElementById("btn-back15"),
    btnFwd15: document.getElementById("btn-fwd15"),
    seekBar: document.getElementById("seek-bar"),
    timeCurrent: document.getElementById("time-current"),
    timeTotal: document.getElementById("time-total"),
    btnDownload: document.getElementById("btn-download-mp3"),
    transcriptBody: document.getElementById("transcript-body"),
    transcriptMeta: document.getElementById("transcript-meta"),

    dayNotice: document.getElementById("day-notice"),
    searchInput: document.getElementById("search-input"),
    searchClear: document.getElementById("search-clear"),
    categoryChips: document.getElementById("category-chips"),
    sourceChips: document.getElementById("source-chips"),

    top3Section: document.getElementById("top3-section"),
    top3Count: document.getElementById("top3-count"),
    top3List: document.getElementById("top3-list"),
    feedCount: document.getElementById("feed-count"),
    feedList: document.getElementById("feed-list"),

    archiveCount: document.getElementById("archive-count"),
    archiveList: document.getElementById("archive-list"),

    diagDot: document.getElementById("diag-dot"),
    diagSummary: document.getElementById("diag-summary"),
    diagList: document.getElementById("diag-list"),
  };

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatDateIt(isoDate) {
    if (!isoDate) return "";
    const parts = isoDate.split("-").map(Number);
    if (parts.length !== 3) return isoDate;
    const d = new Date(parts[0], parts[1] - 1, parts[2]);
    return d.toLocaleDateString("it-IT", {
      weekday: "short",
      day: "numeric",
      month: "short",
      year: "numeric",
    });
  }

  function formatShortDate(isoDate) {
    if (!isoDate) return "";
    const parts = isoDate.split("-").map(Number);
    if (parts.length !== 3) return isoDate;
    const d = new Date(parts[0], parts[1] - 1, parts[2]);
    return d.toLocaleDateString("it-IT", { day: "numeric", month: "short" });
  }

  function fmtTime(sec) {
    if (!Number.isFinite(sec) || sec < 0) return "0:00";
    const total = Math.floor(sec);
    const m = Math.floor(total / 60);
    const s = total % 60;
    return `${m}:${String(s).padStart(2, "0")}`;
  }

  // ---------- Theme Toggle ----------
  function initTheme() {
    const saved = localStorage.getItem("briefing_theme");
    if (saved === "light" || saved === "dark") {
      document.documentElement.setAttribute("data-theme", saved);
    }
    els.themeToggle.addEventListener("click", () => {
      const currentAttr = document.documentElement.getAttribute("data-theme");
      const prefersDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
      const isCurrentlyDark = currentAttr ? currentAttr === "dark" : prefersDark;
      const next = isCurrentlyDark ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      localStorage.setItem("briefing_theme", next);
    });
  }

  // ---------- Audio Player ----------
  function initAudioPlayer() {
    const audio = els.audio;
    let isSeeking = false;

    function syncPlayState() {
      const playing = !audio.paused && !audio.ended;
      els.iconPlay.classList.toggle("hidden", playing);
      els.iconPause.classList.toggle("hidden", !playing);
      els.btnPlay.setAttribute("aria-label", playing ? "Metti in pausa" : "Riproduci briefing");
    }

    els.btnPlay.addEventListener("click", () => {
      if (audio.paused) {
        audio.play().catch(() => {});
      } else {
        audio.pause();
      }
    });

    els.btnBack15.addEventListener("click", () => {
      audio.currentTime = Math.max(0, (audio.currentTime || 0) - 15);
    });

    els.btnFwd15.addEventListener("click", () => {
      const maxT = Number.isFinite(audio.duration) ? audio.duration : (audio.currentTime + 15);
      audio.currentTime = Math.min(maxT, (audio.currentTime || 0) + 15);
    });

    audio.addEventListener("play", syncPlayState);
    audio.addEventListener("pause", syncPlayState);
    audio.addEventListener("ended", syncPlayState);

    audio.addEventListener("loadedmetadata", () => {
      if (Number.isFinite(audio.duration) && audio.duration > 0) {
        els.seekBar.max = String(audio.duration);
        els.timeTotal.textContent = fmtTime(audio.duration);
        els.podcastDurationText.textContent = fmtTime(audio.duration);
      }
    });

    audio.addEventListener("timeupdate", () => {
      if (!isSeeking && Number.isFinite(audio.duration) && audio.duration > 0) {
        els.seekBar.value = String(audio.currentTime);
        els.timeCurrent.textContent = fmtTime(audio.currentTime);
      }
    });

    els.seekBar.addEventListener("input", () => {
      isSeeking = true;
      els.timeCurrent.textContent = fmtTime(Number(els.seekBar.value));
    });

    els.seekBar.addEventListener("change", () => {
      audio.currentTime = Number(els.seekBar.value);
      isSeeking = false;
    });

    document.querySelectorAll(".speed-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const rate = Number(btn.dataset.rate || 1);
        audio.playbackRate = rate;
        document.querySelectorAll(".speed-btn").forEach((b) => b.classList.toggle("active", b === btn));
      });
    });
  }

  function renderPodcast(briefing, isArchive) {
    const pod = briefing.podcast;
    els.podcastUpdated.textContent = `Aggiornato alle ${briefing.aggiornato_alle} • ${formatDateIt(briefing.data_briefing)}`;

    if (!pod) {
      els.podcastTitle.textContent = "Podcast non disponibile per questa edizione";
      els.podcastDurationText.textContent = "--:--";
      els.transcriptBody.innerHTML = "<p>Audio non ancora generato.</p>";
      return;
    }

    els.podcastTitle.textContent = pod.titolo || "Briefing vocale giornaliero";
    els.podcastDurationText.textContent = pod.durata_formattata || "--:--";
    els.timeTotal.textContent = pod.durata_formattata || "--:--";
    els.timeCurrent.textContent = "0:00";
    els.seekBar.value = "0";
    if (pod.durata_secondi) {
      els.seekBar.max = String(pod.durata_secondi);
    }

    const audioSrc = (isArchive && pod.audio_archivio) ? pod.audio_archivio : pod.audio_url;
    const cacheBust = `?v=${encodeURIComponent(briefing.generato_il_iso || briefing.data_briefing)}`;
    els.audio.pause();
    els.audio.src = audioSrc + cacheBust;
    els.audio.load();
    els.btnDownload.href = audioSrc;
    els.btnDownload.setAttribute("download", `briefing_sanita_${briefing.data_briefing}.mp3`);

    const paragraphs = (pod.trascrizione || "")
      .split(/\n{2,}/)
      .map((p) => p.trim())
      .filter(Boolean);

    els.transcriptBody.innerHTML = paragraphs.length
      ? paragraphs.map((p) => `<p>${escapeHtml(p)}</p>`).join("")
      : "<p>Trascrizione non disponibile.</p>";

    els.transcriptMeta.textContent = `${pod.parole_trascrizione || 0} parole • ${pod.durata_formattata || "--:--"} • Motore: ${pod.motore_tts || "TTS"} (${pod.voce || ""})`;
  }

  // ---------- Filters ----------
  function renderFilters(notizie) {
    const catCounts = new Map();
    const srcCounts = new Map();
    notizie.forEach((n) => {
      catCounts.set(n.categoria, (catCounts.get(n.categoria) || 0) + 1);
      srcCounts.set(n.fonte, (srcCounts.get(n.fonte) || 0) + 1);
    });

    els.categoryChips.innerHTML = CATEGORIES.map((cat) => {
      const count = cat === "Tutte" ? notizie.length : (catCounts.get(cat) || 0);
      if (cat !== "Tutte" && count === 0) return "";
      const active = state.selectedCategory === cat ? " active" : "";
      return `<button type="button" class="chip${active}" data-cat="${escapeHtml(cat)}">${escapeHtml(cat)} (${count})</button>`;
    }).join("");

    const sources = ["Tutte", ...Array.from(srcCounts.keys()).sort((a, b) => a.localeCompare(b, "it"))];
    els.sourceChips.innerHTML = sources.map((src) => {
      const count = src === "Tutte" ? notizie.length : (srcCounts.get(src) || 0);
      const active = state.selectedSource === src ? " active" : "";
      const label = src === "Tutte" ? "Tutte le fonti" : src;
      return `<button type="button" class="chip${active}" data-src="${escapeHtml(src)}">${escapeHtml(label)} (${count})</button>`;
    }).join("");

    els.categoryChips.querySelectorAll(".chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedCategory = btn.dataset.cat;
        renderAllLists();
      });
    });

    els.sourceChips.querySelectorAll(".chip").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedSource = btn.dataset.src;
        renderAllLists();
      });
    });
  }

  function renderCard(art, topRank) {
    const prioClass =
      art.priorita === "Alta" ? "badge-prio-alta" :
      art.priorita === "Media" ? "badge-prio-media" : "badge-prio-bassa";

    const rankBadge = topRank ? `<span class="top-rank">0${topRank}</span>` : "";
    const deepBadge = art.approfondimento_recente
      ? `<span class="badge badge-deep">Approfondimento recente</span>`
      : "";
    const paywallNote = art.paywall_parziale
      ? `<div class="card-footnote">Accesso riservato sulla testata: mostrati solo titolo, data e sintesi pubblica.</div>`
      : "";
    const alsoNote = art.altre_fonti && art.altre_fonti.length
      ? `<div class="card-footnote">Ripresa anche da: ${escapeHtml(art.altre_fonti.join(", "))}</div>`
      : "";

    return `
      <article class="news-card${topRank ? " is-top" : ""}">
        <div class="card-badges">
          ${rankBadge}
          <span class="badge badge-cat">${escapeHtml(art.categoria)}</span>
          <span class="badge ${prioClass}">Priorità ${escapeHtml(art.priorita)}</span>
          ${deepBadge}
        </div>
        <div class="card-meta">
          <span class="card-source">${escapeHtml(art.fonte)}</span>
          <span>•</span>
          <time datetime="${escapeHtml(art.data_pubblicazione)}">${escapeHtml(formatShortDate(art.data_pubblicazione))}</time>
        </div>
        <h3 class="card-headline">
          <a href="${escapeHtml(art.url_originale)}" target="_blank" rel="noopener noreferrer">${escapeHtml(art.titolo)}</a>
        </h3>
        <p class="card-summary">${escapeHtml(art.sintesi_executiva)}</p>
        <div class="card-impact">
          <strong>Impatto gestionale:</strong>${escapeHtml(art.impatto_gestionale)}
        </div>
        ${paywallNote}
        ${alsoNote}
      </article>
    `;
  }

  function matchesFilter(art) {
    if (state.selectedCategory !== "Tutte" && art.categoria !== state.selectedCategory) {
      return false;
    }
    if (state.selectedSource !== "Tutte" && art.fonte !== state.selectedSource) {
      return false;
    }
    if (state.query) {
      const q = state.query.toLowerCase();
      const hay = `${art.titolo} ${art.fonte} ${art.categoria} ${art.sintesi_executiva} ${art.impatto_gestionale}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  }

  function renderAllLists() {
    const b = state.briefing;
    if (!b) return;
    const all = b.notizie || [];
    renderFilters(all);

    const hasActiveFilter = state.selectedCategory !== "Tutte" || state.selectedSource !== "Tutte" || state.query.length > 0;
    const topIds = new Set(b.top3_ids || []);

    if (!hasActiveFilter && topIds.size > 0) {
      const topArticles = (b.top3_ids || [])
        .map((id) => all.find((a) => a.id === id))
        .filter(Boolean);
      els.top3Section.classList.remove("hidden");
      els.top3Count.textContent = `${topArticles.length} selezioni`;
      els.top3List.innerHTML = topArticles.map((art, i) => renderCard(art, i + 1)).join("");

      const rest = all.filter((a) => !topIds.has(a.id));
      els.feedCount.textContent = `${rest.length} notizie`;
      els.feedList.innerHTML = rest.length
        ? rest.map((art) => renderCard(art, 0)).join("")
        : `<div class="empty-state">Tutte le notizie odierne sono già evidenziate nelle Top 3.</div>`;
    } else {
      els.top3Section.classList.add("hidden");
      const filtered = all.filter(matchesFilter);
      els.feedCount.textContent = `${filtered.length} risultat${filtered.length === 1 ? "o" : "i"}`;
      els.feedList.innerHTML = filtered.length
        ? filtered.map((art) => renderCard(art, 0)).join("")
        : `<div class="empty-state">Nessuna notizia corrisponde ai filtri selezionati.</div>`;
    }
  }

  function renderDiagnostics(briefing) {
    const d = briefing.diagnostica_fonti;
    if (!d) return;
    els.diagSummary.textContent = d.riepilogo || "Diagnostica fonti";
    els.diagDot.className = "status-dot " + (d.degradate > 0 ? "dot-warn" : "dot-ok");

    els.diagList.innerHTML = (d.dettaglio || []).map((s) => {
      const dotCls = s.stato === "OK" ? "dot-ok" : s.stato === "Senza novità" ? "dot-warn" : "dot-err";
      return `
        <div class="diag-row">
          <div class="diag-left">
            <div class="diag-name">
              <span class="status-dot ${dotCls}"></span>
              <a href="${escapeHtml(s.url_fonte)}" target="_blank" rel="noopener noreferrer">${escapeHtml(s.fonte)}</a>
            </div>
            <div class="diag-note">${escapeHtml(s.note || "")}</div>
          </div>
          <div class="diag-right">
            <div><strong>${escapeHtml(s.stato)}</strong> (${escapeHtml(s.metodo)})</div>
            <div>${s.articoli_estratti} estratti</div>
          </div>
        </div>
      `;
    }).join("");
  }

  function renderArchiveList() {
    const days = state.archiveDays || [];
    els.archiveCount.textContent = `${days.length} giorn${days.length === 1 ? "o" : "i"}`;
    if (!days.length) {
      els.archiveList.innerHTML = `<div class="empty-state">Archivio storico disponibile dal secondo giorno di esecuzione.</div>`;
      return;
    }
    els.archiveList.innerHTML = days.map((row) => {
      const isActive = row.data === state.activeDate;
      const isToday = row.data === state.latestDate;
      return `
        <button type="button" class="archive-item${isActive ? " active" : ""}" data-file="${escapeHtml(row.file)}" data-date="${escapeHtml(row.data)}">
          <div>
            <div class="archive-date">${escapeHtml(formatDateIt(row.data))}${isToday ? " (Oggi)" : ""}</div>
            <div class="archive-sub">${row.totale_notizie} notizie • Aggiornato ${escapeHtml(row.aggiornato_alle || "")}</div>
          </div>
          <span class="duration-pill">${escapeHtml(row.durata_formattata || "--:--")}</span>
        </button>
      `;
    }).join("");

    els.archiveList.querySelectorAll(".archive-item").forEach((btn) => {
      btn.addEventListener("click", () => {
        const date = btn.dataset.date;
        if (date === state.latestDate) {
          loadBriefing("data/briefing_latest.json", false);
        } else {
          loadBriefing(btn.dataset.file, true);
        }
        window.scrollTo({ top: 0, behavior: "smooth" });
      });
    });
  }

  async function loadBriefing(url, isArchive) {
    try {
      const resp = await fetch(`${url}?t=${Date.now()}`, { cache: "no-store" });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();

      state.briefing = data;
      state.activeDate = data.data_briefing;
      if (!isArchive) state.latestDate = data.data_briefing;
      state.selectedCategory = "Tutte";
      state.selectedSource = "Tutte";

      els.headerMeta.textContent = `${formatDateIt(data.data_briefing)} • Aggiornato alle ${data.aggiornato_alle} • ${data.totale_notizie} notizie`;
      els.archiveBanner.classList.toggle("hidden", !isArchive);
      if (isArchive) {
        els.archiveBannerText.textContent = `Archivio del ${formatDateIt(data.data_briefing)}`;
      }

      if (data.nota_giornata) {
        els.dayNotice.textContent = data.nota_giornata;
        els.dayNotice.classList.remove("hidden");
      } else {
        els.dayNotice.classList.add("hidden");
      }

      renderPodcast(data, isArchive);
      renderAllLists();
      renderDiagnostics(data);
      renderArchiveList();
    } catch (err) {
      els.headerMeta.textContent = "Errore nel caricamento del briefing.";
      els.feedList.innerHTML = `<div class="empty-state">Impossibile caricare i dati (${escapeHtml(err.message)}). Riprova tra qualche istante.</div>`;
    }
  }

  async function loadArchiveIndex() {
    try {
      const resp = await fetch(`data/archive_index.json?t=${Date.now()}`, { cache: "no-store" });
      if (!resp.ok) return;
      const idx = await resp.json();
      state.archiveDays = idx.giorni || [];
      renderArchiveList();
    } catch (_) {
      // Silenzioso se non ancora presente
    }
  }

  function initSearch() {
    els.searchInput.addEventListener("input", () => {
      state.query = els.searchInput.value.trim();
      els.searchClear.classList.toggle("hidden", !state.query);
      renderAllLists();
    });

    els.searchClear.addEventListener("click", () => {
      els.searchInput.value = "";
      state.query = "";
      els.searchClear.classList.add("hidden");
      els.searchInput.focus();
      renderAllLists();
    });

    els.btnBackToday.addEventListener("click", () => {
      loadBriefing("data/briefing_latest.json", false);
    });
  }

  function registerSW() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("./sw.js").catch(() => {});
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    initTheme();
    initAudioPlayer();
    initSearch();
    registerSW();
    loadBriefing("data/briefing_latest.json", false).then(loadArchiveIndex);
  });
})();
