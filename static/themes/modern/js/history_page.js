/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  "use strict";

  function t(key, vars) {
    if (window.I18n && typeof window.I18n.t === "function") {
      return window.I18n.t(key, vars);
    }
    return key;
  }

  function retentionLabel(code) {
    const labels = {
      "1h": t("1 hour"),
      "6h": t("6 hours"),
      "12h": t("12 hours"),
      "24h": t("24 hours"),
      "3d": t("3 days"),
      "7d": t("7 days"),
      "14d": t("14 days"),
      "30d": t("30 days"),
      "60d": t("2 months"),
      never: t("Never"),
    };
    return labels[code] || labels.never;
  }

  function formatRelativeTime(timestampMs) {
    if (!Number.isFinite(timestampMs) || timestampMs <= 0) return "";
    const diffSec = Math.max(0, Math.floor((Date.now() - timestampMs) / 1000));
    if (diffSec < 60) return t("Just now");
    const diffMin = Math.floor(diffSec / 60);
    if (diffMin < 60) return t("%(count)s min ago", { count: diffMin });
    const diffHr = Math.floor(diffMin / 60);
    if (diffHr < 24) return t("%(count)s hr ago", { count: diffHr });
    const diffDay = Math.floor(diffHr / 24);
    if (diffDay === 1) return t("Yesterday");
    if (diffDay < 30) return t("%(count)s days ago", { count: diffDay });
    try {
      return new Date(timestampMs).toLocaleDateString();
    } catch {
      return "";
    }
  }

  document.addEventListener("DOMContentLoaded", async () => {
    const libraryPage = document.getElementById("library-page");
    const tabList = document.getElementById("library-tablist");
    const tabHistory = document.getElementById("tab-history");
    const tabSubs = document.getElementById("tab-subscriptions");
    const panelHistory = document.getElementById("panel-history");
    const panelSubs = document.getElementById("panel-subscriptions");
    const pageHeading = document.getElementById("library-page-heading");
    const historySubtitle = document.getElementById("history-subtitle");
    const subsSubtitle = document.getElementById("subs-subtitle");
    const historyTabCount = document.getElementById("history-tab-count");

    if (tabList && tabHistory && tabSubs && panelHistory && panelSubs) {
      const tabs = [tabHistory, tabSubs];
      const setActiveTab = (tabName, updateUrl) => {
        const isSubs = tabName === "subscriptions";
        tabHistory.setAttribute("aria-selected", isSubs ? "false" : "true");
        tabHistory.tabIndex = isSubs ? -1 : 0;
        tabSubs.setAttribute("aria-selected", isSubs ? "true" : "false");
        tabSubs.tabIndex = isSubs ? 0 : -1;

        [
          [tabHistory, !isSubs],
          [tabSubs, isSubs],
        ].forEach(([btn, active]) => {
          btn.classList.toggle("bg-secondary-container", active);
          btn.classList.toggle("text-on-secondary-container", active);
          btn.classList.toggle("shadow-xs", active);
          btn.classList.toggle("text-on-surface-variant", !active);
          btn.classList.toggle("hover:text-on-surface", !active);
        });

        panelHistory.hidden = isSubs;
        panelSubs.hidden = !isSubs;
        if (historySubtitle) historySubtitle.classList.toggle("hidden", isSubs);
        if (subsSubtitle) subsSubtitle.classList.toggle("hidden", !isSubs);
        if (pageHeading) {
          pageHeading.textContent = isSubs ? t("Subscriptions") : t("Watch History");
        }
        document.title = `${isSubs ? t("Subscriptions") : t("Watch History")} - MikuInvidious`;

        if (updateUrl && window.history && typeof window.history.replaceState === "function") {
          const nextUrl = isSubs ? "/history?tab=subscriptions" : "/history";
          if (window.location.pathname + window.location.search !== nextUrl) {
            window.history.replaceState(null, "", nextUrl);
          }
        }
        if (isSubs) {
          document.dispatchEvent(new CustomEvent("miku:subscriptions-tab-shown"));
        }
      };

      const params = new URLSearchParams(window.location.search);
      const initialTab =
        params.get("tab") === "subscriptions" ||
        window.location.hash === "#subscriptions" ||
        libraryPage?.dataset.initialTab === "subscriptions"
          ? "subscriptions"
          : "history";
      setActiveTab(initialTab, false);

      tabs.forEach((tabBtn, idx) => {
        tabBtn.addEventListener("click", () => {
          setActiveTab(tabBtn.dataset.libraryTab || "history", true);
        });
        tabBtn.addEventListener("keydown", (e) => {
          let nextIdx = -1;
          if (e.key === "ArrowRight") nextIdx = (idx + 1) % tabs.length;
          else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + tabs.length) % tabs.length;
          else if (e.key === "Home") nextIdx = 0;
          else if (e.key === "End") nextIdx = tabs.length - 1;
          if (nextIdx >= 0) {
            e.preventDefault();
            tabs[nextIdx].focus();
            setActiveTab(tabs[nextIdx].dataset.libraryTab || "history", true);
          }
        });
      });

      window.addEventListener("hashchange", () => {
        if (window.location.hash === "#subscriptions") {
          setActiveTab("subscriptions", false);
        } else if (window.location.hash === "#history") {
          setActiveTab("history", false);
        }
      });
    }

    const H = window.MikuWatchHistory;
    if (!H) return;

    const grid = document.getElementById("history-grid");
    const emptyState = document.getElementById("history-empty-state");
    const emptyTitle = document.getElementById("history-empty-title");
    const emptyDesc = document.getElementById("history-empty-desc");
    const filterInput = document.getElementById("history-filter-input");
    const unfinishedToggle = document.getElementById("history-unfinished-toggle");
    const sortSelect = document.getElementById("history-sort-select");
    const exportBtn = document.getElementById("history-export-btn");
    const importBtn = document.getElementById("history-import-btn");
    const importInput = document.getElementById("history-import-input");
    const clearBtn = document.getElementById("history-clear-btn");
    const clearDialog = document.getElementById("history-clear-dialog");
    const clearCancel = document.getElementById("history-clear-cancel");
    const clearConfirm = document.getElementById("history-clear-confirm");
    const retentionNotice = document.getElementById("history-retention-notice");
    const statusBanner = document.getElementById("history-status-banner");
    const statusText = document.getElementById("history-status-text");
    const statusClose = document.getElementById("history-status-close");

    if (!grid || !emptyState) return;

    let allEntries = [];
    let sortMode = "recent";
    let showUnfinishedOnly = false;
    let statusTimer = null;

    function showStatus(message, isError) {
      if (!statusBanner || !statusText) return;
      if (statusTimer) clearTimeout(statusTimer);
      statusText.textContent = message;
      statusBanner.classList.remove(
        "hidden",
        "bg-surface-container",
        "bg-red-500/15",
        "text-red-500",
        "dark:text-red-400"
      );
      if (isError) {
        statusBanner.classList.add("bg-red-500/15", "text-red-500", "dark:text-red-400");
      } else {
        statusBanner.classList.add("bg-surface-container");
      }
      statusTimer = setTimeout(() => {
        statusBanner.classList.add("hidden");
      }, 6000);
    }

    if (statusClose) {
      statusClose.addEventListener("click", () => {
        statusBanner?.classList.add("hidden");
      });
    }

    function updateRetentionNotice() {
      if (!retentionNotice) return;
      const retention = H.getRetention();
      const baseText = t("Stored locally in this browser only");
      const retentionPart =
        retention === "never"
          ? t("Auto-delete: Never")
          : t("Auto-delete: %(window)s", { window: retentionLabel(retention) });
      const pausedLabel = t("Tracking paused");
      const trackingSuffix = H.isEnabled() ? "" : ` · ${pausedLabel}`;
      retentionNotice.textContent = `${baseText} · ${retentionPart}${trackingSuffix}`;
    }

    function sortEntries(entries) {
      const copy = entries.slice();
      if (sortMode === "oldest") {
        copy.sort((a, b) => (a.watchedAt || 0) - (b.watchedAt || 0));
      } else if (sortMode === "title") {
        copy.sort((a, b) => String(a.title || "").localeCompare(String(b.title || "")));
      } else if (sortMode === "progress") {
        copy.sort((a, b) => (b.progress || 0) - (a.progress || 0));
      } else {
        copy.sort((a, b) => (b.watchedAt || 0) - (a.watchedAt || 0));
      }
      return copy;
    }

    function buildCard(entry) {
      const article = document.createElement("article");
      article.className =
        "history-card bg-surface-container-low hover:bg-surface-container-high rounded-2xl p-3 transition-all duration-200 group flex flex-col";
      article.dataset.key = entry.key;
      article.dataset.progress = String(entry.progress || 0);

      const targetUrl = H.buildVideoUrl(entry.vid, entry.idx) || "/";

      const thumbWrap = document.createElement("div");
      thumbWrap.className =
        "relative aspect-video rounded-xl overflow-hidden mb-3 bg-surface-container-lowest";

      const thumbLink = document.createElement("a");
      thumbLink.href = targetUrl;
      thumbLink.setAttribute("aria-label", entry.title || entry.vid);
      thumbLink.className = "block w-full h-full";

      const safeThumb = H.sanitizeThumbnailUrl(entry.thumbnail);
      if (safeThumb) {
        const img = document.createElement("img");
        img.loading = "lazy";
        img.src = safeThumb;
        img.alt = "";
        img.className =
          "w-full h-full object-cover group-hover:scale-105 transition-transform duration-300";
        thumbLink.appendChild(img);
      } else {
        const placeholder = document.createElement("div");
        placeholder.className =
          "w-full h-full flex items-center justify-center text-on-surface-variant/40";
        const icon = document.createElement("i");
        icon.className = "icon ion-ios-film text-4xl";
        icon.setAttribute("aria-hidden", "true");
        placeholder.appendChild(icon);
        thumbLink.appendChild(placeholder);
      }
      thumbWrap.appendChild(thumbLink);

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className =
        "remove-card-btn absolute top-2 right-2 w-7 h-7 rounded-full bg-black/75 text-white hover:bg-black flex items-center justify-center opacity-100 sm:opacity-0 sm:group-hover:opacity-100 focus-visible:opacity-100 transition-opacity duration-200 cursor-pointer";
      removeBtn.setAttribute("aria-label", t("Remove from history"));
      removeBtn.title = t("Remove from history");
      removeBtn.dataset.removeKey = entry.key;
      const closeIcon = document.createElement("i");
      closeIcon.className = "icon ion-md-close text-sm";
      closeIcon.setAttribute("aria-hidden", "true");
      removeBtn.appendChild(closeIcon);
      thumbWrap.appendChild(removeBtn);

      if (entry.duration > 0) {
        const durBadge = document.createElement("span");
        durBadge.className =
          "absolute bottom-2.5 right-2 bg-black/80 text-white text-[11px] font-medium px-2 py-0.5 rounded-md tabular-nums pointer-events-none";
        durBadge.textContent = H.formatDuration(entry.duration);
        thumbWrap.appendChild(durBadge);
      }

      const progressTrack = document.createElement("div");
      progressTrack.className = "absolute bottom-0 left-0 w-full h-1 bg-white/20";
      const progressFill = document.createElement("div");
      progressFill.className = "h-full bg-primary";
      const pct = entry.completed ? 100 : Math.min(100, Math.max(0, Number(entry.progress) || 0));
      progressFill.style.width = `${pct}%`;
      progressTrack.appendChild(progressFill);
      thumbWrap.appendChild(progressTrack);

      article.appendChild(thumbWrap);

      const titleLink = document.createElement("a");
      titleLink.href = targetUrl;
      titleLink.className = "block mb-2";
      const titleEl = document.createElement("h2");
      titleEl.dir = "auto";
      titleEl.className =
        "text-sm md:text-base font-semibold text-on-surface line-clamp-2 leading-snug group-hover:text-primary transition-colors";
      titleEl.textContent = entry.title || entry.vid;
      titleLink.appendChild(titleEl);
      article.appendChild(titleLink);

      if (entry.partTitle) {
        const partEl = document.createElement("p");
        partEl.className = "text-xs text-primary font-medium truncate mb-1.5";
        partEl.textContent = entry.partTitle;
        article.appendChild(partEl);
      }

      const metaWrap = document.createElement("div");
      metaWrap.className = "mt-auto pt-1";

      if (entry.author) {
        const authorRow = document.createElement(entry.authorId ? "a" : "div");
        if (entry.authorId) {
          authorRow.href = `/space/${entry.authorId}`;
        }
        authorRow.className =
          "flex items-center gap-2 mb-1 text-on-surface-variant hover:text-primary transition-colors";

        const safeAvatar = H.sanitizeThumbnailUrl(entry.authorAvatar);
        if (safeAvatar) {
          const avImg = document.createElement("img");
          avImg.loading = "lazy";
          avImg.src = safeAvatar;
          avImg.alt = "";
          avImg.className = "w-5 h-5 rounded-full object-cover shrink-0";
          authorRow.appendChild(avImg);
        } else {
          const avFallback = document.createElement("div");
          avFallback.className =
            "w-5 h-5 rounded-full bg-surface-container-high flex items-center justify-center shrink-0";
          const personIcon = document.createElement("i");
          personIcon.className = "icon ion-ios-person text-xs";
          personIcon.setAttribute("aria-hidden", "true");
          avFallback.appendChild(personIcon);
          authorRow.appendChild(avFallback);
        }

        const authorName = document.createElement("span");
        authorName.dir = "auto";
        authorName.className = "text-xs truncate";
        authorName.textContent = entry.author;
        authorRow.appendChild(authorName);
        metaWrap.appendChild(authorRow);
      }

      const statusLine = document.createElement("p");
      statusLine.className = "text-xs text-on-surface-variant/75 tabular-nums";
      const relTime = formatRelativeTime(entry.watchedAt);
      let leftText;
      if (entry.completed) {
        leftText = t("Watched");
      } else if (entry.position >= H.MIN_RESUME_SECONDS) {
        leftText = t("Resume at %(time)s", { time: H.formatDuration(entry.position) });
      } else {
        leftText = t("Started");
      }
      statusLine.textContent = relTime ? `${leftText} · ${relTime}` : leftText;
      metaWrap.appendChild(statusLine);

      article.appendChild(metaWrap);
      return article;
    }

    function render() {
      if (historyTabCount) {
        if (allEntries.length > 0) {
          historyTabCount.textContent = String(allEntries.length);
          historyTabCount.classList.remove("hidden");
        } else {
          historyTabCount.textContent = "";
          historyTabCount.classList.add("hidden");
        }
      }
      const query = (filterInput?.value || "").trim().toLowerCase();
      const filtered = sortEntries(allEntries).filter((entry) => {
        if (showUnfinishedOnly && entry.completed) return false;
        if (!query) return true;
        const hay =
          `${entry.title || ""} ${entry.author || ""} ${entry.partTitle || ""}`.toLowerCase();
        return hay.includes(query);
      });

      grid.innerHTML = "";
      if (filtered.length === 0) {
        grid.classList.add("hidden");
        emptyState.classList.remove("hidden");
        emptyState.classList.add("flex");
        if (allEntries.length > 0) {
          if (emptyTitle) emptyTitle.textContent = t("No matching videos");
          if (emptyDesc) {
            emptyDesc.textContent = t(
              "Try adjusting your search filter or turning off Unfinished only."
            );
          }
        } else {
          if (emptyTitle) emptyTitle.textContent = t("No watch history");
          if (emptyDesc) {
            emptyDesc.textContent = t(
              "Videos you watch will appear here, stored privately in your browser."
            );
          }
        }
        return;
      }

      grid.classList.remove("hidden");
      emptyState.classList.add("hidden");
      emptyState.classList.remove("flex");

      const frag = document.createDocumentFragment();
      filtered.forEach((entry) => frag.appendChild(buildCard(entry)));
      grid.appendChild(frag);
    }

    async function loadEntries() {
      updateRetentionNotice();
      const db = await H.openDb();
      if (!db) {
        allEntries = [];
        render();
        showStatus(
          t("Browser IndexedDB storage is unavailable (for example, in private browsing mode)."),
          true
        );
        return;
      }
      await H.purgeExpired();
      allEntries = await H.listEntries();
      render();
    }

    if (filterInput) {
      filterInput.addEventListener("input", render);
    }

    if (unfinishedToggle) {
      unfinishedToggle.addEventListener("click", () => {
        showUnfinishedOnly = !showUnfinishedOnly;
        unfinishedToggle.setAttribute("aria-pressed", String(showUnfinishedOnly));
        unfinishedToggle.classList.toggle("bg-secondary-container", showUnfinishedOnly);
        unfinishedToggle.classList.toggle("text-on-secondary-container", showUnfinishedOnly);
        unfinishedToggle.classList.toggle("bg-surface-container-low", !showUnfinishedOnly);
        unfinishedToggle.classList.toggle("text-on-surface-variant", !showUnfinishedOnly);
        render();
      });
    }

    if (sortSelect) {
      sortSelect.value = sortMode;
      sortSelect.addEventListener("change", () => {
        sortMode = sortSelect.value || "recent";
        render();
      });
    }

    grid.addEventListener("click", async (e) => {
      const removeBtn = e.target.closest("[data-remove-key]");
      if (!removeBtn) return;
      e.preventDefault();
      e.stopPropagation();
      const key = removeBtn.dataset.removeKey;
      await H.removeEntry(key);
      allEntries = allEntries.filter((item) => item.key !== key);
      render();
    });

    if (clearBtn && clearDialog) {
      clearBtn.addEventListener("click", () => {
        if (allEntries.length === 0) return;
        if (typeof clearDialog.showModal === "function") {
          clearDialog.showModal();
        } else if (window.confirm(t("Clear all locally saved watch history?"))) {
          H.clearAll().then(() => {
            allEntries = [];
            render();
            showStatus(t("Watch history cleared."), false);
          });
        }
      });

      clearCancel?.addEventListener("click", () => clearDialog.close());
      clearConfirm?.addEventListener("click", async () => {
        await H.clearAll();
        allEntries = [];
        clearDialog.close();
        render();
        showStatus(t("Watch history cleared."), false);
      });
    }

    if (exportBtn) {
      exportBtn.addEventListener("click", async () => {
        const json = await H.exportJson();
        const blob = new Blob([json], { type: "application/json" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        const dateStamp = new Date().toISOString().slice(0, 10);
        a.href = url;
        a.download = `mikuinvidious-watch-history-${dateStamp}.json`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        showStatus(
          t("Exported %(count)s watch history entries.", { count: allEntries.length }),
          false
        );
      });
    }

    if (importBtn && importInput) {
      importBtn.addEventListener("click", () => {
        importInput.value = "";
        importInput.click();
      });

      importInput.addEventListener("change", async () => {
        const file = importInput.files && importInput.files[0];
        if (!file) return;
        try {
          const text = await file.text();
          const result = await H.importJson(text);
          if (!result.ok) {
            showStatus(t("Import failed: %(reason)s", { reason: result.error }), true);
            return;
          }
          await loadEntries();
          showStatus(t("Imported %(count)s entries.", { count: result.imported }), false);
        } catch {
          showStatus(t("Import failed: could not read file."), true);
        }
      });
    }

    await loadEntries();
  });
})();

/* @license-end */
