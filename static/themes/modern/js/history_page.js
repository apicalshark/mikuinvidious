/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  "use strict";

  function retentionLabel(code) {
    const labels = {
      "1h": I18n.t("1 hour"),
      "6h": I18n.t("6 hours"),
      "12h": I18n.t("12 hours"),
      "24h": I18n.t("24 hours"),
      "3d": I18n.t("3 days"),
      "7d": I18n.t("7 days"),
      "14d": I18n.t("14 days"),
      "30d": I18n.t("30 days"),
      "60d": I18n.t("2 months"),
      never: I18n.t("Never"),
    };
    return labels[code] || labels.never;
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

    let initialTab = "history";
    let historyLoaded = false;
    let onHistoryTabActivated = null;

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
        const pageTitle = isSubs ? I18n.t("Subscriptions") : I18n.t("Watch History");
        if (pageHeading) {
          pageHeading.textContent = pageTitle;
        }
        document.title = `${pageTitle} - MikuInvidious`;

        if (updateUrl && window.history && typeof window.history.replaceState === "function") {
          const nextUrl = isSubs ? "/history?tab=subscriptions" : "/history";
          if (window.location.pathname + window.location.search !== nextUrl) {
            window.history.replaceState(null, "", nextUrl);
          }
        }
        if (isSubs) {
          document.dispatchEvent(new CustomEvent("miku:subscriptions-tab-shown"));
        } else if (typeof onHistoryTabActivated === "function") {
          onHistoryTabActivated();
        }
      };

      const params = new URLSearchParams(window.location.search);
      initialTab =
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
    const paginationContainer = document.getElementById("history-pagination");
    const scrollSentinel = document.getElementById("history-scroll-sentinel");
    const loadMoreBtn = document.getElementById("history-load-more-btn");
    const emptyState = document.getElementById("history-empty-state");
    const emptyTitle = document.getElementById("history-empty-title");
    const emptyDesc = document.getElementById("history-empty-desc");
    const enableBtn = document.getElementById("history-enable-btn");
    const filterInput = document.getElementById("history-filter-input");
    const unfinishedToggle = document.getElementById("history-unfinished-toggle");
    const sortDropdown = document.getElementById("history-sort-dropdown");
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

    const PAGE_SIZE = 40;
    const FILTER_DEBOUNCE_MS = 135;

    let allEntries = [];
    let sortedEntries = [];
    let sortedCacheValid = false;
    let cachedSortMode = null;
    const searchTextCache = new WeakMap();
    let filterDebounceTimer = null;
    let lastRenderedQuery = "";
    let sortMode = "recent";
    let showUnfinishedOnly = false;
    let statusTimer = null;
    let pendingRemoval = null;

    function finalizePendingRemoval() {
      if (!pendingRemoval || pendingRemoval.finalized) return Promise.resolve();
      const pending = pendingRemoval;
      pending.finalized = true;
      pendingRemoval = null;
      return Promise.resolve(H.removeEntry(pending.key));
    }

    function buildSearchText(entry) {
      return `${entry.title || ""} ${entry.author || ""} ${entry.partTitle || ""}`.toLowerCase();
    }

    function setAllEntries(entries) {
      allEntries = Array.isArray(entries) ? entries : [];
      for (const entry of allEntries) {
        if (entry && typeof entry === "object") {
          searchTextCache.set(entry, buildSearchText(entry));
        }
      }
      sortedEntries = [];
      sortedCacheValid = false;
      cachedSortMode = null;
    }

    function getSortedEntries() {
      if (!sortedCacheValid || cachedSortMode !== sortMode) {
        sortedEntries = sortEntries(allEntries);
        cachedSortMode = sortMode;
        sortedCacheValid = true;
      }
      return sortedEntries;
    }

    function cancelFilterDebounce() {
      if (filterDebounceTimer !== null) {
        clearTimeout(filterDebounceTimer);
        filterDebounceTimer = null;
      }
    }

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
      const baseText = I18n.t("Stored locally in this browser only");
      const retentionPart =
        retention === "never"
          ? I18n.t("Auto-delete: Never")
          : I18n.t("Auto-delete: %(window)s", { window: retentionLabel(retention) });
      const pausedLabel = I18n.t("Tracking paused");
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
        "history-card bg-surface-container-low hover:bg-surface-container-high border border-outline-variant/20 rounded-2xl p-4 transition-all duration-200 group flex flex-col gap-3";
      article.dataset.key = entry.key;
      article.dataset.progress = String(entry.progress || 0);

      const targetUrl = H.buildVideoUrl(entry.vid, entry.idx) || "/";

      const topRow = document.createElement("div");
      topRow.className = "flex items-start justify-between gap-3";

      const titleCol = document.createElement("div");
      titleCol.className = "min-w-0 flex-1 space-y-1";

      const titleLink = document.createElement("a");
      titleLink.href = targetUrl;
      titleLink.className = "block";
      const titleEl = document.createElement("h2");
      titleEl.dir = "auto";
      titleEl.className =
        "text-sm md:text-base font-semibold text-on-surface line-clamp-2 leading-snug group-hover:text-primary transition-colors";
      titleEl.textContent = entry.title || entry.vid;
      titleLink.appendChild(titleEl);
      titleCol.appendChild(titleLink);

      if (entry.partTitle) {
        const partEl = document.createElement("p");
        partEl.dir = "auto";
        partEl.className = "text-xs text-primary font-medium truncate";
        partEl.textContent = entry.partTitle;
        titleCol.appendChild(partEl);
      }

      topRow.appendChild(titleCol);

      const actionsCol = document.createElement("div");
      actionsCol.className = "flex items-center gap-1.5 shrink-0";

      const durText = entry.duration > 0 ? H.formatDuration(entry.duration) : "";
      if (durText) {
        const durBadge = document.createElement("span");
        durBadge.className =
          "px-2 py-0.5 rounded-md bg-surface-container-highest text-on-surface-variant text-xs font-medium tabular-nums";
        durBadge.textContent = durText;
        actionsCol.appendChild(durBadge);
      }

      if (entry.vid) {
        const queueBtn = document.createElement("button");
        queueBtn.type = "button";
        queueBtn.dataset.queueAdd = "1";
        queueBtn.dataset.bvid = entry.vid;
        queueBtn.dataset.title = entry.title || entry.vid;
        queueBtn.dataset.author = entry.author || "";
        queueBtn.dataset.duration = durText;
        queueBtn.dataset.pic = "";
        queueBtn.setAttribute("aria-pressed", "false");
        const addQueueLabel = I18n.t("Add to queue");
        queueBtn.setAttribute("aria-label", addQueueLabel);
        queueBtn.title = addQueueLabel;
        queueBtn.className =
          "w-7 h-7 rounded-full text-on-surface-variant hover:text-primary hover:bg-primary/10 inline-flex items-center justify-center transition-colors cursor-pointer";
        const addIcon = document.createElement("i");
        addIcon.className = "icon ion-md-add text-base";
        addIcon.dataset.queueIconAdd = "1";
        addIcon.setAttribute("aria-hidden", "true");
        queueBtn.appendChild(addIcon);
        const addedIcon = document.createElement("i");
        addedIcon.className = "icon ion-md-checkmark text-base hidden";
        addedIcon.dataset.queueIconAdded = "1";
        addedIcon.setAttribute("aria-hidden", "true");
        queueBtn.appendChild(addedIcon);
        actionsCol.appendChild(queueBtn);
      }

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.className =
        "remove-card-btn w-7 h-7 rounded-full text-on-surface-variant hover:text-red-500 hover:bg-red-500/10 inline-flex items-center justify-center transition-colors cursor-pointer";
      removeBtn.setAttribute("aria-label", I18n.t("Remove from history"));
      removeBtn.title = I18n.t("Remove from history");
      removeBtn.dataset.removeKey = entry.key;
      const closeIcon = document.createElement("i");
      closeIcon.className = "icon ion-md-close text-base";
      closeIcon.setAttribute("aria-hidden", "true");
      removeBtn.appendChild(closeIcon);
      actionsCol.appendChild(removeBtn);

      topRow.appendChild(actionsCol);
      article.appendChild(topRow);

      const metaWrap = document.createElement("div");
      metaWrap.className = "mt-auto space-y-2.5";

      const metaRow = document.createElement("div");
      metaRow.className =
        "flex items-center justify-between gap-3 flex-wrap text-xs text-on-surface-variant";

      if (entry.author) {
        const authorRow = document.createElement(entry.authorId ? "a" : "div");
        if (entry.authorId) {
          authorRow.href = `/space/${entry.authorId}`;
        }
        authorRow.className =
          "inline-flex items-center gap-2 min-w-0 text-on-surface-variant hover:text-primary transition-colors";

        const monogram = document.createElement("span");
        monogram.setAttribute("aria-hidden", "true");
        monogram.className =
          "w-5 h-5 rounded-full bg-secondary-container text-on-secondary-container text-[11px] font-semibold inline-flex items-center justify-center shrink-0";
        monogram.textContent = window.helpers.getInitial(entry.author);
        authorRow.appendChild(monogram);

        const authorName = document.createElement("span");
        authorName.dir = "auto";
        authorName.className = "font-medium truncate max-w-44";
        authorName.textContent = entry.author;
        authorRow.appendChild(authorName);
        metaRow.appendChild(authorRow);
      }

      const statusLine = document.createElement("p");
      statusLine.className = "text-xs text-on-surface-variant/80 tabular-nums ml-auto";
      const relTime = window.helpers.formatRelativeTime(entry.watchedAt);
      let leftText;
      if (entry.completed) {
        leftText = I18n.t("Watched");
      } else if (entry.position >= H.MIN_RESUME_SECONDS) {
        leftText = I18n.t("Resume at %(time)s", { time: H.formatDuration(entry.position) });
      } else {
        leftText = I18n.t("Started");
      }
      statusLine.textContent = relTime ? `${leftText} · ${relTime}` : leftText;
      metaRow.appendChild(statusLine);
      metaWrap.appendChild(metaRow);

      const pct = entry.completed ? 100 : Math.min(100, Math.max(0, Number(entry.progress) || 0));
      const progressTrack = document.createElement("div");
      progressTrack.setAttribute("role", "progressbar");
      progressTrack.setAttribute("aria-valuemin", "0");
      progressTrack.setAttribute("aria-valuemax", "100");
      progressTrack.setAttribute("aria-valuenow", String(pct));
      progressTrack.setAttribute("aria-label", leftText);
      progressTrack.className =
        "w-full h-1.5 rounded-full bg-surface-container-highest overflow-hidden";
      const progressFill = document.createElement("div");
      progressFill.className = "h-full rounded-full bg-primary transition-all duration-300";
      progressFill.style.width = `${pct}%`;
      progressTrack.appendChild(progressFill);
      metaWrap.appendChild(progressTrack);

      article.appendChild(metaWrap);
      return article;
    }

    const paginator = window.helpers.createScrollPaginator({
      grid,
      paginationContainer,
      scrollSentinel,
      loadMoreBtn,
      renderItem: buildCard,
      pageSize: PAGE_SIZE,
      onRender: () => {
        window.MikuWatchQueue?.syncButtons?.();
      },
    });

    function render() {
      cancelFilterDebounce();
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
      lastRenderedQuery = query;
      const ordered = getSortedEntries();
      const filtered = ordered.filter((entry) => {
        if (showUnfinishedOnly && entry.completed) return false;
        if (!query) return true;
        const hay = searchTextCache.get(entry) ?? buildSearchText(entry);
        return hay.includes(query);
      });

      if (filtered.length === 0) {
        paginator.reset([]);
        grid.classList.add("hidden");
        emptyState.classList.remove("hidden");
        emptyState.classList.add("flex");
        if (allEntries.length > 0) {
          if (emptyTitle) emptyTitle.textContent = I18n.t("No matching videos");
          if (emptyDesc) {
            emptyDesc.textContent = I18n.t(
              "Try adjusting your search filter or turning off Unfinished only."
            );
          }
          if (enableBtn) enableBtn.classList.add("hidden");
        } else if (!H.isEnabled()) {
          if (emptyTitle) emptyTitle.textContent = I18n.t("Watch history is off");
          if (emptyDesc) {
            emptyDesc.textContent = I18n.t(
              "Watch history is disabled by default for privacy. Enable it to save watched videos locally in this browser."
            );
          }
          if (enableBtn) enableBtn.classList.remove("hidden");
        } else {
          if (emptyTitle) emptyTitle.textContent = I18n.t("No watch history");
          if (emptyDesc) {
            emptyDesc.textContent = I18n.t(
              "Videos you watch will appear here, stored privately in your browser."
            );
          }
          if (enableBtn) enableBtn.classList.add("hidden");
        }
        return;
      }

      if (enableBtn) enableBtn.classList.add("hidden");

      grid.classList.remove("hidden");
      emptyState.classList.add("hidden");
      emptyState.classList.remove("flex");

      paginator.reset(filtered);
    }

    async function loadEntries(options) {
      await finalizePendingRemoval();
      const force = Boolean(options && options.force);
      updateRetentionNotice();
      if (!force && !H.isEnabled()) {
        const hasDb = typeof H.hasExistingDb === "function" ? await H.hasExistingDb() : false;
        if (!hasDb) {
          historyLoaded = true;
          setAllEntries([]);
          render();
          return;
        }
      }
      const db = await H.openDb();
      historyLoaded = true;
      if (!db) {
        setAllEntries([]);
        render();
        showStatus(
          I18n.t("Local browser storage is unavailable (for example, in private browsing mode)."),
          true
        );
        return;
      }
      await H.purgeExpired();
      setAllEntries(await H.listEntries());
      render();
    }

    onHistoryTabActivated = () => {
      if (!historyLoaded) {
        loadEntries();
      }
    };

    if (enableBtn) {
      enableBtn.addEventListener("click", async () => {
        H.setEnabled(true);
        await loadEntries();
        showStatus(I18n.t("Watch history enabled locally in this browser."));
      });
    }

    if (filterInput) {
      const flushFilterSearch = () => {
        const hadPending = filterDebounceTimer !== null;
        cancelFilterDebounce();
        const query = (filterInput.value || "").trim().toLowerCase();
        if (hadPending || query !== lastRenderedQuery) {
          render();
        }
      };

      filterInput.addEventListener("input", () => {
        cancelFilterDebounce();
        const query = (filterInput.value || "").trim().toLowerCase();
        if (query === "") {
          if (lastRenderedQuery !== "") {
            render();
          }
          return;
        }
        filterDebounceTimer = setTimeout(() => {
          filterDebounceTimer = null;
          render();
        }, FILTER_DEBOUNCE_MS);
      });

      filterInput.addEventListener("search", flushFilterSearch);
      filterInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          flushFilterSearch();
        }
      });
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

    if (sortDropdown && window.helpers && typeof window.helpers.initM3Dropdown === "function") {
      window.helpers.initM3Dropdown({
        dropdown: sortDropdown,
        btn: sortSelect,
        allowedValues: ["recent", "oldest", "title", "progress"],
        defaultValue: "recent",
        initialValue: sortMode,
        onChange: (val) => {
          sortMode = val || "recent";
          render();
        },
      });
    } else if (sortSelect) {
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
      finalizePendingRemoval();
      const originalIdx = allEntries.findIndex((item) => item.key === key);
      if (originalIdx < 0) return;
      const removedEntry = allEntries[originalIdx];
      allEntries = allEntries.filter((item) => item.key !== key);
      if (sortedCacheValid && cachedSortMode === sortMode) {
        sortedEntries = sortedEntries.filter((item) => item.key !== key);
      } else {
        sortedCacheValid = false;
      }
      render();

      if (window.helpers && typeof window.helpers.showSnackbar === "function") {
        const pending = {
          key,
          entry: removedEntry,
          index: originalIdx,
          finalized: false,
        };
        pendingRemoval = pending;
        const removedMsg = I18n.t("Removed from watch history");
        const undoLabel = I18n.t("Undo");
        const snackbarHandle = window.helpers.showSnackbar(removedMsg, {
          actionLabel: undoLabel,
          duration: 6000,
          onAction: () => {
            if (pending.finalized) return;
            pending.finalized = true;
            if (pendingRemoval === pending) pendingRemoval = null;
            const restored = allEntries.slice();
            const insertAt = Math.min(pending.index, restored.length);
            restored.splice(insertAt, 0, pending.entry);
            setAllEntries(restored);
            render();
          },
          onExpire: () => {
            if (pending.finalized) return;
            pending.finalized = true;
            if (pendingRemoval === pending) pendingRemoval = null;
            H.removeEntry(pending.key);
          },
        });
        if (!snackbarHandle) {
          pending.finalized = true;
          if (pendingRemoval === pending) pendingRemoval = null;
          await H.removeEntry(key);
        }
      } else {
        await H.removeEntry(key);
      }
    });

    window.addEventListener("pagehide", finalizePendingRemoval);
    window.addEventListener("beforeunload", finalizePendingRemoval);

    if (clearBtn && clearDialog) {
      clearBtn.addEventListener("click", () => {
        if (allEntries.length === 0) return;
        if (typeof clearDialog.showModal === "function") {
          clearDialog.showModal();
          window.helpers?.registerOverlay?.(clearDialog);
        } else if (window.confirm(I18n.t("Clear all locally saved watch history?"))) {
          finalizePendingRemoval();
          H.clearAll().then(() => {
            setAllEntries([]);
            render();
            showStatus(I18n.t("Watch history cleared."), false);
          });
        }
      });

      clearDialog.addEventListener("close", () => {
        window.helpers?.unregisterOverlay?.(clearDialog);
      });

      clearDialog.addEventListener("click", (e) => {
        if (!e || (e.clientX === 0 && e.clientY === 0)) return;
        if (typeof clearDialog.getBoundingClientRect !== "function") return;
        const rect = clearDialog.getBoundingClientRect();
        if (
          e.clientX < rect.left ||
          e.clientX > rect.right ||
          e.clientY < rect.top ||
          e.clientY > rect.bottom
        ) {
          clearDialog.close();
        }
      });

      clearCancel?.addEventListener("click", () => clearDialog.close());
      clearConfirm?.addEventListener("click", async () => {
        await finalizePendingRemoval();
        await H.clearAll();
        setAllEntries([]);
        clearDialog.close();
        render();
        showStatus(I18n.t("Watch history cleared."), false);
      });
    }

    if (exportBtn) {
      exportBtn.addEventListener("click", async () => {
        await finalizePendingRemoval();
        const json = await H.exportJson();
        const dateStamp = new Date().toISOString().slice(0, 10);
        window.helpers.triggerBlobDownload(
          `mikuinvidious-watch-history-${dateStamp}.json`,
          json,
          "application/json"
        );
        showStatus(
          I18n.t("Exported %(count)s watch history entries.", { count: allEntries.length }),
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
          await finalizePendingRemoval();
          const text = await file.text();
          const result = await H.importJson(text);
          if (!result.ok) {
            showStatus(I18n.t("Import failed: %(reason)s", { reason: result.error }), true);
            return;
          }
          await loadEntries({ force: true });
          showStatus(I18n.t("Imported %(count)s entries.", { count: result.imported }), false);
        } catch {
          showStatus(I18n.t("Import failed: could not read file."), true);
        }
      });
    }

    if (initialTab === "subscriptions") {
      updateRetentionNotice();
    } else {
      await loadEntries();
    }
  });
})();

/* @license-end */
