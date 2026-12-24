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
          var epTorrents = (data && data.ep_torrents) || {};
          if (!data || (!data.sidebar_html && !Object.keys(epTorrents).length)) {
            showError();
            return;
          }
          sidebarContainer.innerHTML = data.sidebar_html;
          Object.keys(epTorrents).forEach(function (epNum) {
            var drawer = document.getElementById("ep-torrents-" + epNum);
            var countBadge = document.getElementById("ep-nyaa-" + epNum);
            var contentPlaceholder = drawer ? drawer.querySelector(".ep-torrents-content") : null;
            var torrents = epTorrents[epNum];
            if (!drawer || !contentPlaceholder || !torrents.length) return;

            drawer.classList.remove("hidden");
            var epTargetId = "ep-torrents-" + epNum;
            var escapedEpTarget =
              typeof CSS !== "undefined" && typeof CSS.escape === "function"
                ? CSS.escape(epTargetId)
                : epTargetId.replace(/["\\]/g, "\\$&");
            var toggleBtn = document.querySelector(
              '[data-ep-drawer-toggle][aria-controls="' + escapedEpTarget + '"]'
            );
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
    var activeSectionId = tabs[0].dataset.sectionTab;
    var activeSort = "asc";
    var activeQuery = "";
    var activeRange = 0;

    function getActivePanel() {
      for (var i = 0; i < panels.length; i++) {
        if (panels[i].dataset.sectionPanel === activeSectionId) return panels[i];
      }
      return panels[0];
    }

    function paintTabs() {
      tabs.forEach(function (tab) {
        var isActive = tab.dataset.sectionTab === activeSectionId;
        tab.setAttribute("aria-selected", isActive ? "true" : "false");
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

    function renderRangePills(totalCount) {
      if (!rangeContainer) return;
      if (activeQuery || totalCount <= RANGE_SIZE) {
        rangeContainer.classList.add("hidden");
        rangeContainer.classList.remove("flex");
        rangeContainer.replaceChildren();
        return;
      }
      var rangeCount = Math.ceil(totalCount / RANGE_SIZE);
      if (activeRange >= rangeCount) activeRange = 0;
      rangeContainer.replaceChildren();
      for (var r = 0; r < rangeCount; r++) {
        (function (rangeIdx) {
          var start = rangeIdx * RANGE_SIZE + 1;
          var end = Math.min((rangeIdx + 1) * RANGE_SIZE, totalCount);
          var btn = document.createElement("button");
          btn.type = "button";
          btn.dataset.epRange = String(rangeIdx);
          var selected = rangeIdx === activeRange;
          btn.setAttribute("aria-pressed", selected ? "true" : "false");
          btn.className =
            "px-3 py-1 rounded-full text-xs font-medium tabular-nums transition-colors cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-primary " +
            (selected
              ? "bg-secondary-container text-on-secondary-container font-semibold"
              : "bg-surface-container-high text-on-surface-variant hover:bg-surface-container-highest");
          btn.textContent = start + "\u2013" + end;
          btn.addEventListener("click", function () {
            activeRange = rangeIdx;
            applyView();
          });
          rangeContainer.appendChild(btn);
        })(r);
      }
      rangeContainer.classList.remove("hidden");
      rangeContainer.classList.add("flex");
    }

    function applyView() {
      paintTabs();
      var panel = getActivePanel();
      if (!panel) return;
      var grid = panel.querySelector("[data-section-grid]");
      if (!grid) return;

      var cards = Array.prototype.slice.call(grid.querySelectorAll("[data-ep-card]"));
      cards.sort(function (a, b) {
        var ia = Number(a.dataset.epIndex || 0);
        var ib = Number(b.dataset.epIndex || 0);
        return activeSort === "desc" ? ib - ia : ia - ib;
      });
      cards.forEach(function (card) {
        grid.appendChild(card);
      });

      var matched = [];
      cards.forEach(function (card) {
        var haystack = card.dataset.epSearchText || "";
        var ok = !activeQuery || haystack.indexOf(activeQuery) !== -1;
        if (ok) matched.push(card);
        else card.classList.add("hidden");
      });

      renderRangePills(matched.length);
      var useRange = !activeQuery && matched.length > RANGE_SIZE;
      var rangeStart = activeRange * RANGE_SIZE;
      var rangeEnd = rangeStart + RANGE_SIZE;
      var visibleCount = 0;

      matched.forEach(function (card, idx) {
        var inRange = !useRange || (idx >= rangeStart && idx < rangeEnd);
        card.classList.toggle("hidden", !inRange);
        if (inRange) visibleCount += 1;
      });

      if (emptyState) {
        emptyState.classList.toggle("hidden", visibleCount > 0);
      }
    }

    tabs.forEach(function (tab) {
      tab.addEventListener("click", function () {
        if (tab.dataset.sectionTab === activeSectionId) return;
        activeSectionId = tab.dataset.sectionTab;
        activeRange = 0;
        applyView();
      });
    });

    if (searchInput) {
      searchInput.addEventListener("input", function () {
        activeQuery = String(searchInput.value || "")
          .trim()
          .toLowerCase();
        activeRange = 0;
        applyView();
      });
    }

    if (sortDropdown && window.helpers && typeof window.helpers.initM3Dropdown === "function") {
      window.helpers.initM3Dropdown({
        dropdown: sortDropdown,
        onChange: function (val) {
          activeSort = val === "desc" ? "desc" : "asc";
          activeRange = 0;
          applyView();
        },
      });
    }

    applyView();
  }

  document.addEventListener("DOMContentLoaded", function () {
    initBangumiHub();
    initEpisodeDrawers();
    initBangumiNyaa();
  });
})();

/* @license-end */
