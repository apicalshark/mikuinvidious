/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  function initBangumiNyaa() {
    var sidebarContainer = document.getElementById("nyaa-sidebar-container");
    if (!sidebarContainer || !sidebarContainer.dataset.nyaaSsid) return;

    var ssid = sidebarContainer.dataset.nyaaSsid;
    var searchBtn = document.getElementById("nyaa-search-btn");
    var loadingTemplate = document.getElementById("nyaa-loading-state");
    var loadingNode = loadingTemplate ? loadingTemplate.cloneNode(true) : null;
    if (loadingNode) {
      loadingNode.removeAttribute("id");
      loadingNode.classList.remove("hidden");
      loadingNode.classList.add("flex");
    }
    var inFlight = false;

    function showLoading(triggerBtn) {
      if (triggerBtn) triggerBtn.disabled = true;
      if (loadingNode) {
        sidebarContainer.replaceChildren(loadingNode.cloneNode(true));
        return;
      }
      var loading = document.createElement("div");
      loading.className = "flex flex-col items-center justify-center py-12 opacity-60";
      var text = document.createElement("p");
      text.className = "text-sm";
      text.textContent = I18n.t("Searching Nyaa...");
      loading.appendChild(text);
      sidebarContainer.replaceChildren(loading);
    }

    function showError() {
      var wrapper = document.createElement("div");
      wrapper.setAttribute("role", "alert");
      wrapper.setAttribute("aria-live", "off");
      wrapper.className =
        "bg-surface-container-low rounded-2xl p-6 text-center space-y-3 border border-outline-variant/20";

      var msg = document.createElement("p");
      msg.className = "text-sm text-on-surface-variant italic";
      msg.textContent = I18n.t("Failed to load Nyaa resources");
      wrapper.appendChild(msg);

      var retryBtn = document.createElement("button");
      retryBtn.type = "button";
      retryBtn.className = "md3-button md3-button-tonal";
      retryBtn.setAttribute("data-nyaa-retry", "1");
      retryBtn.textContent = I18n.t("Retry");
      retryBtn.addEventListener("click", function () {
        loadNyaa(retryBtn);
      });
      wrapper.appendChild(retryBtn);

      sidebarContainer.replaceChildren(wrapper);
      if (window.helpers && typeof window.helpers.announce === "function") {
        window.helpers.announce(msg.textContent, "assertive");
      }
    }

    function loadNyaa(triggerBtn) {
      if (inFlight) return;
      inFlight = true;
      showLoading(triggerBtn);

      fetch("/bangumi/api/nyaa/" + encodeURIComponent(ssid))
        .then(function (response) {
          if (!response.ok) {
            throw new Error("HTTP " + response.status);
          }
          return response.json();
        })
        .then(function (data) {
          var epTorrents =
            data &&
            data.ep_torrents &&
            typeof data.ep_torrents === "object" &&
            !Array.isArray(data.ep_torrents)
              ? data.ep_torrents
              : {};
          var hasSidebarHtml =
            Boolean(data) && typeof data.sidebar_html === "string" && data.sidebar_html.length > 0;
          var validEpTorrents = {};
          var hasValidEpTorrents = false;
          Object.keys(epTorrents).forEach(function (epNum) {
            var rawTorrents = epTorrents[epNum];
            if (!Array.isArray(rawTorrents)) return;
            var filtered = rawTorrents.filter(function (item) {
              return item !== null && typeof item === "object" && !Array.isArray(item);
            });
            if (filtered.length > 0) {
              validEpTorrents[epNum] = filtered;
              hasValidEpTorrents = true;
            }
          });
          if (!data || (!hasSidebarHtml && !hasValidEpTorrents)) {
            showError();
            return;
          }
          if (hasSidebarHtml) {
            sidebarContainer.innerHTML = data.sidebar_html;
          } else {
            sidebarContainer.replaceChildren();
          }
          Object.keys(validEpTorrents).forEach(function (epNum) {
            var epEsc =
              typeof CSS !== "undefined" && typeof CSS.escape === "function"
                ? CSS.escape(epNum)
                : epNum.replace(/["\\]/g, "\\$&");
            var card =
              document.querySelector(
                '[data-ep-card][data-ep-is-main="1"][data-ep-title="' + epEsc + '"]'
              ) || document.querySelector('[data-ep-card][data-ep-title="' + epEsc + '"]');
            var drawer = card
              ? card.querySelector("[data-ep-drawer-panel]")
              : document.getElementById("ep-torrents-" + epNum);
            var countBadge = card
              ? card.querySelector(".ep-nyaa-container")
              : document.getElementById("ep-nyaa-" + epNum);
            var contentPlaceholder = drawer ? drawer.querySelector(".ep-torrents-content") : null;
            var torrents = validEpTorrents[epNum];
            if (!drawer || !contentPlaceholder || !torrents.length) return;

            drawer.classList.remove("hidden");
            var toggleBtn = card
              ? card.querySelector("[data-ep-drawer-toggle]")
              : document.querySelector('[data-ep-drawer-toggle][aria-controls="' + epEsc + '"]');
            if (toggleBtn) {
              toggleBtn.classList.remove("hidden");
            }
            if (countBadge) {
              countBadge.textContent = String(torrents.length);
              countBadge.classList.remove("hidden");
            }

            var grid = document.createElement("div");
            grid.className = "grid grid-cols-1 gap-1.5 pt-1";

            torrents.forEach(function (t) {
              var a = document.createElement("a");
              a.className =
                "w-full p-2 bg-black/5 dark:bg-white/5 hover:bg-primary/10 text-on-surface rounded-lg text-[11px] transition-all flex items-center justify-between group/torrent text-left";
              var magnet =
                typeof t.magnet === "string" && t.magnet.startsWith("magnet:?") ? t.magnet : "#";
              a.setAttribute("href", magnet);
              a.setAttribute("title", String(t.title || ""));

              var titleSpan = document.createElement("span");
              titleSpan.className = "truncate pr-4 grow opacity-80 group-hover/torrent:opacity-100";

              var magnetIcon = document.createElement("i");
              magnetIcon.className = "icon ion-md-magnet text-primary mr-1 opacity-70";
              titleSpan.appendChild(magnetIcon);
              titleSpan.appendChild(document.createTextNode(String(t.title || "")));
              a.appendChild(titleSpan);

              var statsWrapper = document.createElement("div");
              statsWrapper.className = "shrink-0 flex items-center gap-3";

              var peersDiv = document.createElement("div");
              peersDiv.className = "flex gap-2 text-[9px] font-mono";

              var seedersSpan = document.createElement("span");
              seedersSpan.className =
                "flex items-center gap-0.5 text-green-600/80 dark:text-green-400/80";
              var upIcon = document.createElement("i");
              upIcon.className = "icon ion-md-arrow-up";
              seedersSpan.appendChild(upIcon);
              seedersSpan.appendChild(document.createTextNode(String(t.seeders || "0")));

              var leechersSpan = document.createElement("span");
              leechersSpan.className =
                "flex items-center gap-0.5 text-red-600/80 dark:text-red-400/80";
              var downIcon = document.createElement("i");
              downIcon.className = "icon ion-md-arrow-down";
              leechersSpan.appendChild(downIcon);
              leechersSpan.appendChild(document.createTextNode(String(t.leechers || "0")));

              peersDiv.appendChild(seedersSpan);
              peersDiv.appendChild(leechersSpan);

              var sizeSpan = document.createElement("span");
              sizeSpan.className =
                "shrink-0 font-mono text-[10px] opacity-40 group-hover/torrent:opacity-100";
              sizeSpan.textContent = String(t.size || "");

              statsWrapper.appendChild(peersDiv);
              statsWrapper.appendChild(sizeSpan);
              a.appendChild(statsWrapper);

              grid.appendChild(a);
            });

            contentPlaceholder.replaceChildren(grid);
          });
        })
        .catch(function (err) {
          console.error("Nyaa Load Error:", err);
          showError();
        })
        .finally(function () {
          inFlight = false;
        });
    }

    if (searchBtn) {
      searchBtn.addEventListener("click", function () {
        loadNyaa(searchBtn);
      });
    }
  }

  function initEpisodeDrawers() {
    document.querySelectorAll("[data-ep-drawer-toggle]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        var targetId = btn.getAttribute("aria-controls");
        var panel = targetId ? document.getElementById(targetId) : null;
        if (!panel) return;
        var expanded = btn.getAttribute("aria-expanded") === "true";
        var next = !expanded;
        btn.setAttribute("aria-expanded", next ? "true" : "false");
        panel.classList.toggle("grid-rows-[1fr]", next);
        panel.classList.toggle("grid-rows-[0fr]", !next);
        var chevron = btn.querySelector("[data-ep-drawer-chevron]");
        if (chevron) chevron.classList.toggle("rotate-180", next);
      });
    });
  }

  function initBangumiHub() {
    var hub = document.getElementById("bangumi-hub");
    if (!hub) return;

    var tabs = Array.prototype.slice.call(hub.querySelectorAll("[data-section-tab]"));
    var panels = Array.prototype.slice.call(hub.querySelectorAll("[data-section-panel]"));
    var searchInput = document.getElementById("bangumi-ep-search");
    var sortDropdown = document.getElementById("bangumi-ep-sort");
    var rangeContainer = hub.querySelector("[data-bangumi-range-pills]");
    var emptyState = document.getElementById("bangumi-ep-empty");
    if (!tabs.length || !panels.length) return;

    var RANGE_SIZE = 50;
    var SEARCH_DEBOUNCE_MS = 100;
    var activeSectionId = tabs[0].dataset.sectionTab;
    var activeSort = "asc";
    var activeQuery = "";
    var activeRange = 0;
    var lastPaintedSectionId = null;
    var searchTimer = null;
    var lastPillTotalCount = -1;
    var lastPillSort = null;
    var pillButtons = [];
    var pillsVisible = false;

    var selectedPillClass =
      "px-3 py-1 rounded-full text-xs font-medium tabular-nums transition-colors cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-primary bg-secondary-container text-on-secondary-container font-semibold";
    var unselectedPillClass =
      "px-3 py-1 rounded-full text-xs font-medium tabular-nums transition-colors cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-primary bg-surface-container-high text-on-surface-variant hover:bg-surface-container-highest";

    var panelStates = Object.create(null);
    panels.forEach(function (panel) {
      var sectionId = panel.dataset.sectionPanel;
      var grid = panel.querySelector("[data-section-grid]");
      var rawCards = grid
        ? Array.prototype.slice.call(grid.querySelectorAll("[data-ep-card]"))
        : [];
      var isAsc = true;
      var prevIdx = -Infinity;
      var entries = rawCards.map(function (card) {
        var epIndex = Number(card.dataset.epIndex || 0);
        if (epIndex < prevIdx) isAsc = false;
        prevIdx = epIndex;
        return {
          card: card,
          epIndex: epIndex,
          searchText: card.dataset.epSearchText || "",
        };
      });
      panelStates[sectionId] = {
        panel: panel,
        grid: grid,
        entries: entries,
        appliedSort: isAsc ? "asc" : null,
      };
    });

    function flushPendingSearch() {
      if (searchTimer !== null) {
        clearTimeout(searchTimer);
        searchTimer = null;
        if (searchInput) {
          activeQuery = String(searchInput.value || "")
            .trim()
            .toLowerCase();
        }
      }
    }

    function paintTabs() {
      if (lastPaintedSectionId === activeSectionId) return;
      lastPaintedSectionId = activeSectionId;
      tabs.forEach(function (tab) {
        var isActive = tab.dataset.sectionTab === activeSectionId;
        tab.setAttribute("aria-selected", isActive ? "true" : "false");
        tab.tabIndex = isActive ? 0 : -1;
        tab.classList.toggle("bg-primary", isActive);
        tab.classList.toggle("text-on-primary", isActive);
        tab.classList.toggle("bg-surface-container-high", !isActive);
        tab.classList.toggle("text-on-surface-variant", !isActive);
        var badge = tab.querySelector("[data-tab-count]");
        if (badge) {
          badge.classList.toggle("bg-on-primary/20", isActive);
          badge.classList.toggle("text-on-primary", isActive);
          badge.classList.toggle("bg-surface-container", !isActive);
          badge.classList.toggle("text-on-surface-variant", !isActive);
        }
      });
      panels.forEach(function (panel) {
        panel.classList.toggle("hidden", panel.dataset.sectionPanel !== activeSectionId);
      });
    }

    function syncRangePillSelection() {
      for (var i = 0; i < pillButtons.length; i++) {
        var btn = pillButtons[i];
        var selected = i === activeRange;
        btn.setAttribute("aria-pressed", selected ? "true" : "false");
        btn.className = selected ? selectedPillClass : unselectedPillClass;
      }
    }

    function formatRangePillLabel(rangeIdx, totalCount, sort) {
      var start;
      var end;
      if (sort === "desc") {
        start = totalCount - rangeIdx * RANGE_SIZE;
        end = Math.max(1, totalCount - (rangeIdx + 1) * RANGE_SIZE + 1);
      } else {
        start = rangeIdx * RANGE_SIZE + 1;
        end = Math.min((rangeIdx + 1) * RANGE_SIZE, totalCount);
      }
      return start === end ? String(start) : start + "\u2013" + end;
    }

    function syncRangePillLabels(totalCount) {
      for (var i = 0; i < pillButtons.length; i++) {
        pillButtons[i].textContent = formatRangePillLabel(i, totalCount, activeSort);
      }
      lastPillSort = activeSort;
    }

    function renderRangePills(totalCount) {
      if (!rangeContainer) return;
      if (activeQuery || totalCount <= RANGE_SIZE) {
        if (
          pillsVisible ||
          pillButtons.length > 0 ||
          !rangeContainer.classList.contains("hidden")
        ) {
          rangeContainer.classList.add("hidden");
          rangeContainer.classList.remove("flex");
          if (
            pillButtons.length > 0 ||
            (rangeContainer.children && rangeContainer.children.length > 0)
          ) {
            rangeContainer.replaceChildren();
          }
          pillButtons = [];
          lastPillTotalCount = -1;
          lastPillSort = null;
          pillsVisible = false;
        }
        return;
      }
      var rangeCount = Math.ceil(totalCount / RANGE_SIZE);
      if (activeRange >= rangeCount) activeRange = 0;
      if (totalCount === lastPillTotalCount && pillButtons.length === rangeCount) {
        if (lastPillSort !== activeSort) {
          syncRangePillLabels(totalCount);
        }
        syncRangePillSelection();
        if (!pillsVisible) {
          rangeContainer.classList.remove("hidden");
          rangeContainer.classList.add("flex");
          pillsVisible = true;
        }
        return;
      }
      lastPillTotalCount = totalCount;
      lastPillSort = activeSort;
      pillButtons = [];
      var frag = document.createDocumentFragment();
      for (var r = 0; r < rangeCount; r++) {
        (function (rangeIdx) {
          var btn = document.createElement("button");
          btn.type = "button";
          btn.dataset.epRange = String(rangeIdx);
          btn.textContent = formatRangePillLabel(rangeIdx, totalCount, activeSort);
          btn.addEventListener("click", function () {
            flushPendingSearch();
            activeRange = rangeIdx;
            applyView();
          });
          pillButtons.push(btn);
          frag.appendChild(btn);
        })(r);
      }
      syncRangePillSelection();
      rangeContainer.replaceChildren();
      rangeContainer.appendChild(frag);
      rangeContainer.classList.remove("hidden");
      rangeContainer.classList.add("flex");
      pillsVisible = true;
    }

    function applyView() {
      paintTabs();
      var state = panelStates[activeSectionId] || panelStates[panels[0].dataset.sectionPanel];
      if (!state || !state.grid) return;

      var entries = state.entries;
      if (state.appliedSort !== activeSort) {
        entries.sort(function (a, b) {
          return activeSort === "desc" ? b.epIndex - a.epIndex : a.epIndex - b.epIndex;
        });
        var frag = document.createDocumentFragment();
        for (var i = 0; i < entries.length; i++) {
          frag.appendChild(entries[i].card);
        }
        state.grid.appendChild(frag);
        state.appliedSort = activeSort;
      }

      var matched = [];
      for (var j = 0; j < entries.length; j++) {
        var entry = entries[j];
        var ok = !activeQuery || entry.searchText.indexOf(activeQuery) !== -1;
        if (ok) matched.push(entry.card);
        else entry.card.classList.add("hidden");
      }

      renderRangePills(matched.length);
      var useRange = !activeQuery && matched.length > RANGE_SIZE;
      var rangeStart = activeRange * RANGE_SIZE;
      var rangeEnd = rangeStart + RANGE_SIZE;
      var visibleCount = 0;

      for (var k = 0; k < matched.length; k++) {
        var inRange = !useRange || (k >= rangeStart && k < rangeEnd);
        matched[k].classList.toggle("hidden", !inRange);
        if (inRange) visibleCount += 1;
      }

      if (emptyState) {
        emptyState.classList.toggle("hidden", visibleCount > 0);
      }
    }

    tabs.forEach(function (tab, index) {
      tab.addEventListener("click", function () {
        if (tab.dataset.sectionTab === activeSectionId) return;
        flushPendingSearch();
        activeSectionId = tab.dataset.sectionTab;
        activeRange = 0;
        applyView();
      });
      tab.addEventListener("keydown", function (ev) {
        if (!tabs.length) return;
        var nextIndex = -1;
        if (ev.key === "ArrowRight") {
          nextIndex = (index + 1) % tabs.length;
        } else if (ev.key === "ArrowLeft") {
          nextIndex = (index - 1 + tabs.length) % tabs.length;
        } else if (ev.key === "Home") {
          nextIndex = 0;
        } else if (ev.key === "End") {
          nextIndex = tabs.length - 1;
        }
        if (nextIndex >= 0) {
          ev.preventDefault();
          var nextTab = tabs[nextIndex];
          if (nextTab.dataset.sectionTab !== activeSectionId) {
            flushPendingSearch();
            activeSectionId = nextTab.dataset.sectionTab;
            activeRange = 0;
            applyView();
          }
          nextTab.focus();
        }
      });
    });

    if (searchInput) {
      searchInput.addEventListener("input", function () {
        var nextQuery = String(searchInput.value || "")
          .trim()
          .toLowerCase();
        if (searchTimer !== null) {
          clearTimeout(searchTimer);
          searchTimer = null;
        }
        if (!nextQuery) {
          activeQuery = "";
          activeRange = 0;
          applyView();
          return;
        }
        searchTimer = setTimeout(function () {
          searchTimer = null;
          activeQuery = nextQuery;
          activeRange = 0;
          applyView();
        }, SEARCH_DEBOUNCE_MS);
      });
    }

    if (sortDropdown && window.helpers && typeof window.helpers.initM3Dropdown === "function") {
      window.helpers.initM3Dropdown({
        dropdown: sortDropdown,
        onChange: function (val) {
          flushPendingSearch();
          activeSort = val === "desc" ? "desc" : "asc";
          activeRange = 0;
          applyView();
        },
      });
    }

    applyView();
  }

  async function hydrateBangumiWatchProgress() {
    var H = typeof window !== "undefined" ? window.MikuWatchHistory : null;
    if (!H || typeof H.isEnabled !== "function" || !H.isEnabled()) return 0;
    if (typeof H.getEntriesByVids !== "function") return 0;

    var cards = Array.prototype.slice.call(document.querySelectorAll("[data-ep-card]"));
    if (!cards.length) return 0;

    var lookupVids = [];
    cards.forEach(function (card) {
      var bvid = (card.dataset.bvid || "").trim();
      var epId = (card.dataset.epId || "").trim();
      if (bvid) lookupVids.push(bvid);
      if (epId) lookupVids.push("ep" + epId);
    });
    if (!lookupVids.length) return 0;

    var entriesMap;
    try {
      entriesMap = await H.getEntriesByVids(lookupVids);
    } catch {
      return 0;
    }
    if (!entriesMap || typeof entriesMap.get !== "function" || entriesMap.size === 0) {
      return 0;
    }

    var t = function (msg, params) {
      return typeof I18n !== "undefined" && I18n && typeof I18n.t === "function"
        ? I18n.t(msg, params)
        : msg;
    };

    var mainCount = 0;
    for (var m = 0; m < cards.length; m++) {
      if (cards[m].dataset.epIsMain === "1") mainCount += 1;
    }
    var hasMainCards = mainCount > 0;
    var summaryTotal = hasMainCards ? mainCount : cards.length;

    var watchedCount = 0;
    var hydrated = 0;
    var latestMainCard = null;
    var latestMainEntry = null;
    var latestAnyCard = null;
    var latestAnyEntry = null;
    var cardEntries = new Map();

    cards.forEach(function (card) {
      var bvid = (card.dataset.bvid || "").trim();
      var epId = (card.dataset.epId || "").trim();
      var entry = (bvid && entriesMap.get(bvid)) || (epId && entriesMap.get("ep" + epId)) || null;
      if (!entry) return;
      cardEntries.set(card, entry);

      var isCompleted = Boolean(entry.completed);
      var position = Number(entry.position) || 0;
      if (!isCompleted && position < (H.MIN_RESUME_SECONDS || 10)) return;

      var watchedAt = Number(entry.watchedAt) || 0;
      if (!latestAnyEntry || watchedAt > (Number(latestAnyEntry.watchedAt) || 0)) {
        latestAnyEntry = entry;
        latestAnyCard = card;
      }
      if (
        card.dataset.epIsMain === "1" &&
        (!latestMainEntry || watchedAt > (Number(latestMainEntry.watchedAt) || 0))
      ) {
        latestMainEntry = entry;
        latestMainCard = card;
      }

      if (isCompleted && (!hasMainCards || card.dataset.epIsMain === "1")) {
        watchedCount += 1;
      }

      var meta = card.querySelector("[data-ep-meta]");
      if (!meta || meta.querySelector("[data-bangumi-ep-progress-row]")) return;

      var row = document.createElement("div");
      row.setAttribute("data-bangumi-ep-progress-row", "1");
      row.className = "mt-1 flex items-center gap-2";

      if (isCompleted) {
        var badge = document.createElement("span");
        badge.setAttribute("data-bangumi-ep-watched", "1");
        badge.className = "inline-flex items-center gap-1 text-[11px] font-semibold text-primary";
        var icon = document.createElement("i");
        icon.className = "icon ion-md-checkmark text-xs";
        icon.setAttribute("aria-hidden", "true");
        var lbl = document.createElement("span");
        lbl.textContent = t("Watched");
        badge.append(icon, lbl);
        row.appendChild(badge);
      } else {
        var pct = Math.min(100, Math.max(0, Number(entry.progress) || 0));
        var track = document.createElement("div");
        track.setAttribute("data-bangumi-ep-progress", "1");
        track.setAttribute("role", "progressbar");
        track.setAttribute("aria-valuemin", "0");
        track.setAttribute("aria-valuemax", "100");
        track.setAttribute("aria-valuenow", String(pct));
        track.className =
          "h-1.5 flex-1 max-w-28 rounded-full bg-surface-variant/50 overflow-hidden";
        var fill = document.createElement("div");
        fill.className = "h-full min-w-[2px] bg-primary rounded-full";
        fill.style.width = pct + "%";
        track.appendChild(fill);

        var timeSpan = document.createElement("span");
        timeSpan.setAttribute("data-bangumi-ep-resume", "1");
        timeSpan.className = "text-[11px] font-mono text-on-surface-variant tabular-nums";
        timeSpan.textContent =
          typeof H.formatDuration === "function" ? H.formatDuration(position) : "";
        row.append(track, timeSpan);
      }

      meta.appendChild(row);
      hydrated += 1;
    });

    var summaryEl = document.querySelector("[data-bangumi-progress-summary]");
    if (summaryEl && watchedCount > 0 && summaryTotal > 0) {
      summaryEl.textContent = t("%(watched)s / %(total)s watched", {
        watched: watchedCount,
        total: summaryTotal,
      });
      summaryEl.classList.remove("hidden");
    }

    var latestCard = latestMainCard || latestAnyCard;
    var latestEntry = latestMainEntry || latestAnyEntry;
    var ctaEl = document.querySelector("[data-bangumi-hero-cta]");
    var ctaLabelEl = ctaEl ? ctaEl.querySelector("[data-bangumi-hero-cta-label]") : null;
    if (ctaEl && ctaLabelEl && latestCard && latestEntry) {
      var targetCard = latestCard;
      var targetEntry = latestEntry;
      var isRewatch = false;
      if (latestEntry.completed) {
        var latestPanel =
          typeof latestCard.closest === "function"
            ? latestCard.closest("[data-section-panel]")
            : null;
        var sectionCards = latestPanel
          ? Array.prototype.slice.call(latestPanel.querySelectorAll("[data-ep-card]"))
          : cards.filter(function (c) {
              return c.dataset.epIsMain === latestCard.dataset.epIsMain;
            });
        var latestIdx = sectionCards.indexOf(latestCard);
        var nextUnwatched = null;
        if (latestIdx >= 0) {
          for (var i = latestIdx + 1; i < sectionCards.length; i++) {
            var candEntry = cardEntries.get(sectionCards[i]);
            if (!candEntry || !candEntry.completed) {
              nextUnwatched = sectionCards[i];
              break;
            }
          }
        }
        if (nextUnwatched) {
          targetCard = nextUnwatched;
          targetEntry = cardEntries.get(nextUnwatched) || null;
        } else if (sectionCards.length > 0) {
          var allCompleted = sectionCards.every(function (c) {
            var e = cardEntries.get(c);
            return Boolean(e && e.completed);
          });
          if (allCompleted) {
            targetCard = sectionCards[0];
            targetEntry = cardEntries.get(targetCard) || null;
            isRewatch = true;
          }
        }
      }
      var targetEpId = (targetCard.dataset.epId || "").trim();
      var targetEpTitle = (targetCard.dataset.epTitle || "").trim();
      if (targetEpId && targetEpTitle) {
        ctaEl.setAttribute("href", "/bangumi/play/ep" + targetEpId);
        if (isRewatch) {
          ctaLabelEl.textContent = t("Rewatch Ep %(ep)s", { ep: targetEpTitle });
        } else {
          var baseLabel = t("Continue Ep %(ep)s", { ep: targetEpTitle });
          var pos = targetEntry && !targetEntry.completed ? Number(targetEntry.position) || 0 : 0;
          if (pos >= (H.MIN_RESUME_SECONDS || 10) && typeof H.formatDuration === "function") {
            ctaLabelEl.textContent = baseLabel + " \u00b7 " + H.formatDuration(pos);
          } else {
            ctaLabelEl.textContent = baseLabel;
          }
        }
      }
    }

    return hydrated;
  }

  function initSynopsisToggle() {
    if (typeof document.querySelector !== "function") return;
    var toggleBtn = document.querySelector("[data-bangumi-synopsis-toggle]");
    var synopsisEl = document.querySelector("[data-bangumi-synopsis-text]");
    if (!toggleBtn || !synopsisEl) return;

    function syncVisibility() {
      if (toggleBtn.getAttribute("aria-expanded") === "true") {
        toggleBtn.classList.remove("hidden");
        return;
      }
      var ch = Number(synopsisEl.clientHeight);
      var sh = Number(synopsisEl.scrollHeight);
      if (Number.isFinite(ch) && Number.isFinite(sh) && (ch > 0 || sh > 0)) {
        toggleBtn.classList.toggle("hidden", sh <= ch + 1);
      }
    }

    toggleBtn.addEventListener("click", function () {
      var expanded = toggleBtn.getAttribute("aria-expanded") === "true";
      var next = !expanded;
      toggleBtn.setAttribute("aria-expanded", next ? "true" : "false");
      synopsisEl.classList.toggle("line-clamp-3", !next);
      toggleBtn.textContent = next
        ? toggleBtn.dataset.labelLess || I18n.t("Show less")
        : toggleBtn.dataset.labelMore || I18n.t("Show more");
      syncVisibility();
    });

    syncVisibility();
    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("resize", syncVisibility, { passive: true });
    }
  }

  window.MikuBangumi = {
    hydrateWatchProgress: hydrateBangumiWatchProgress,
  };

  document.addEventListener("DOMContentLoaded", function () {
    initSynopsisToggle();
    initBangumiHub();
    initEpisodeDrawers();
    initBangumiNyaa();
    hydrateBangumiWatchProgress();
  });
})();

/* @license-end */
