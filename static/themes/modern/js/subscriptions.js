/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

"use strict";

(function () {
  const STORAGE_KEY = "miku_subscriptions_v1";
  const SESSION_CACHE_KEY = "miku_subscriptions_feed_cache_v1";
  const SESSION_CACHE_TTL_MS = 2 * 60 * 1000;
  const MAX_CONCURRENT_FETCHES = 2;
  const PAGE_SIZE = 40;
  const PROGRESSIVE_FLUSH_MS = 150;
  const MAX_IMPORT_BYTES = 5 * 1024 * 1024;
  const MAX_CHANNELS = 500;
  const MID_RE = /^[1-9]\d{0,19}$/;

  function isValidMid(mid) {
    return typeof mid === "string" && MID_RE.test(mid.trim());
  }

  function sanitizeText(value, maxLen) {
    return window.helpers.sanitizeText(value, maxLen || 120);
  }

  function formatCreatorId(mid) {
    return I18n.t("Creator ID: %(id)s", { id: mid });
  }

  function isPlaceholderName(name, mid) {
    return name === "UID " + mid || name === formatCreatorId(mid);
  }

  function normalizeChannel(raw) {
    if (!raw || typeof raw !== "object") return null;
    const mid = String(raw.mid !== undefined ? raw.mid : "").trim();
    if (!isValidMid(mid)) return null;
    const fallbackName = formatCreatorId(mid);
    const name = sanitizeText(raw.name || raw.title || fallbackName, 100) || fallbackName;
    const group = sanitizeText(raw.group || "", 60);
    const addedAt =
      typeof raw.addedAt === "number" && Number.isFinite(raw.addedAt) && raw.addedAt > 0
        ? raw.addedAt
        : Date.now();
    return {
      mid: mid,
      name: name,
      group: group,
      addedAt: addedAt,
    };
  }

  function dedupeChannels(list) {
    const map = new Map();
    if (!Array.isArray(list)) return [];
    for (let i = 0; i < list.length && map.size < MAX_CHANNELS; i++) {
      const ch = normalizeChannel(list[i]);
      if (!ch) continue;
      if (!map.has(ch.mid)) {
        map.set(ch.mid, ch);
      } else {
        const existing = map.get(ch.mid);
        if (isPlaceholderName(existing.name, existing.mid) && !isPlaceholderName(ch.name, ch.mid)) {
          existing.name = ch.name;
        }
        if (!existing.group && ch.group) existing.group = ch.group;
      }
    }
    return Array.from(map.values());
  }

  function loadSubscriptions() {
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) return dedupeChannels(parsed);
      if (parsed && Array.isArray(parsed.channels)) return dedupeChannels(parsed.channels);
    } catch {}
    return [];
  }

  function saveSubscriptions(channels) {
    const clean = dedupeChannels(channels);
    try {
      window.localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          version: 1,
          channels: clean,
        })
      );
    } catch {}
    return clean;
  }

  function isSubscribed(mid) {
    const m = String(mid || "").trim();
    if (!isValidMid(m)) return false;
    return loadSubscriptions().some(function (ch) {
      return ch.mid === m;
    });
  }

  function addSubscription(raw) {
    const ch = normalizeChannel(raw);
    if (!ch) return loadSubscriptions();
    const list = loadSubscriptions();
    const idx = list.findIndex(function (item) {
      return item.mid === ch.mid;
    });
    if (idx >= 0) {
      list[idx] = {
        mid: ch.mid,
        name: ch.name || list[idx].name,
        group: ch.group || list[idx].group,
        addedAt: list[idx].addedAt,
      };
    } else {
      list.push(ch);
    }
    return saveSubscriptions(list);
  }

  function removeSubscription(mid) {
    const m = String(mid || "").trim();
    const list = loadSubscriptions().filter(function (item) {
      return item.mid !== m;
    });
    return saveSubscriptions(list);
  }

  function setSubscriptionGroup(mid, group) {
    const m = String(mid || "").trim();
    if (!isValidMid(m)) return loadSubscriptions();
    const cleanGroup = sanitizeText(group || "", 60);
    const list = loadSubscriptions().map(function (item) {
      if (item.mid !== m) return item;
      return {
        mid: item.mid,
        name: item.name,
        group: cleanGroup,
        addedAt: item.addedAt,
      };
    });
    return saveSubscriptions(list);
  }

  function toggleSubscription(raw) {
    const ch = normalizeChannel(raw);
    if (!ch) return false;
    if (isSubscribed(ch.mid)) {
      removeSubscription(ch.mid);
      return false;
    }
    addSubscription(ch);
    return true;
  }

  function exportJSON(channels, origin) {
    const base = (origin || window.location.origin).replace(/\/+$/, "");
    const clean = dedupeChannels(channels || loadSubscriptions());
    const payload = {
      version: 1,
      exportedAt: new Date().toISOString(),
      subscriptions: clean.map(function (ch) {
        return {
          mid: ch.mid,
          name: ch.name,
          group: ch.group || "",
          htmlUrl: base + "/space/" + ch.mid,
        };
      }),
    };
    return JSON.stringify(payload, null, 2) + "\n";
  }

  function extractMidFromUrl(url) {
    if (typeof url !== "string") return "";
    const trimmed = url.trim();
    if (!trimmed) return "";
    const spaceMatch = trimmed.match(/\/space\/([1-9]\d{0,19})(?:\/json)?(?:[/?#]|$)/i);
    if (spaceMatch) return spaceMatch[1];
    const biliMatch = trimmed.match(/space\.bilibili\.com\/([1-9]\d{0,19})(?:[/?#]|$)/i);
    if (biliMatch) return biliMatch[1];
    return "";
  }

  function parseJSONImport(text) {
    let data;
    try {
      data = JSON.parse(text);
    } catch {
      return { channels: [], error: I18n.t("Invalid JSON file.") };
    }
    let rawList;
    if (Array.isArray(data)) {
      rawList = data;
    } else if (data && Array.isArray(data.subscriptions)) {
      rawList = data.subscriptions;
    } else if (data && Array.isArray(data.channels)) {
      rawList = data.channels;
    } else {
      return { channels: [], error: I18n.t("No subscriptions found in JSON file.") };
    }

    const found = [];
    rawList.forEach(function (entry) {
      if (!entry || typeof entry !== "object") return;
      let mid;
      if (entry.mid !== undefined && isValidMid(String(entry.mid).trim())) {
        mid = String(entry.mid).trim();
      } else {
        mid = extractMidFromUrl(entry.htmlUrl || "") || extractMidFromUrl(entry.url || "");
      }
      if (!isValidMid(mid)) return;
      found.push({
        mid: mid,
        name: sanitizeText(entry.name || entry.title || formatCreatorId(mid), 100),
        group: sanitizeText(entry.group || "", 60),
      });
    });
    return { channels: dedupeChannels(found), error: null };
  }

  function parseImportText(text) {
    const trimmed = String(text || "").trim();
    if (!trimmed) {
      return { channels: [], error: I18n.t("The selected file is empty.") };
    }
    return parseJSONImport(trimmed);
  }

  function importChannels(imported) {
    const existing = loadSubscriptions();
    const mergedByMid = new Map();
    for (let i = 0; i < existing.length; i++) {
      mergedByMid.set(existing[i].mid, existing[i]);
    }
    let added = 0;
    let updated = 0;
    dedupeChannels(imported).forEach(function (ch) {
      const current = mergedByMid.get(ch.mid);
      if (current) {
        if (ch.name && !isPlaceholderName(ch.name, ch.mid)) current.name = ch.name;
        if (ch.group) current.group = ch.group;
        updated++;
      } else {
        mergedByMid.set(ch.mid, ch);
        added++;
      }
    });
    const saved = saveSubscriptions(Array.from(mergedByMid.values()));
    return { added: added, updated: updated, total: saved.length };
  }

  function getSubscribedMidSet() {
    const subs = loadSubscriptions();
    const mids = new Set();
    for (let i = 0; i < subs.length; i++) {
      mids.add(subs[i].mid);
    }
    return mids;
  }

  function updateSubscribeButton(btn, subscribedMids) {
    const mid = (btn.getAttribute("data-mid") || "").trim();
    const subscribed =
      subscribedMids instanceof Set
        ? isValidMid(mid) && subscribedMids.has(mid)
        : isSubscribed(mid);
    btn.setAttribute("aria-pressed", subscribed ? "true" : "false");
    btn.dataset.subscribed = subscribed ? "1" : "0";

    const iconEl = btn.querySelector("[data-sub-icon]");
    const labelEl = btn.querySelector("[data-sub-label]");

    if (subscribed) {
      btn.classList.remove("md3-button-filled");
      btn.classList.add("md3-button-tonal");
      if (iconEl) iconEl.className = "icon ion-ios-checkmark-circle";
      if (labelEl) labelEl.textContent = I18n.t("Subscribed");
    } else {
      btn.classList.remove("md3-button-tonal");
      btn.classList.add("md3-button-filled");
      if (iconEl) iconEl.className = "icon ion-ios-notifications";
      if (labelEl) labelEl.textContent = I18n.t("Subscribe");
    }
  }

  function syncAllSubscribeButtons() {
    const buttons = document.querySelectorAll("[data-subscribe-btn]");
    if (!buttons.length) return;
    const subscribedMids = getSubscribedMidSet();
    buttons.forEach(function (btn) {
      updateSubscribeButton(btn, subscribedMids);
    });
  }

  function initSubscribeButtons() {
    const buttons = document.querySelectorAll("[data-subscribe-btn]");
    if (!buttons.length) return 0;
    const subscribedMids = getSubscribedMidSet();
    buttons.forEach(function (btn) {
      updateSubscribeButton(btn, subscribedMids);
      btn.addEventListener("click", function () {
        const mid = btn.getAttribute("data-mid") || "";
        const name = btn.getAttribute("data-name") || "";
        toggleSubscription({ mid: mid, name: name });
        syncAllSubscribeButtons();
      });
    });
    return buttons.length;
  }

  function bindImportExportControls(onChanged) {
    const statusEl = document.querySelector("[data-sub-io-status]");
    function setStatus(msg, isError) {
      if (statusEl) {
        statusEl.textContent = msg;
        statusEl.classList.remove("hidden", "text-red-600", "dark:text-red-400");
        if (isError) {
          statusEl.classList.add("text-red-600", "dark:text-red-400");
        }
      }
      if (window.helpers && typeof window.helpers.showSnackbar === "function") {
        window.helpers.showSnackbar(msg, {
          tone: isError ? "error" : "default",
          duration: 2600,
        });
      }
    }

    document.querySelectorAll("[data-sub-export-json]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const channels = loadSubscriptions();
        if (!channels.length) {
          setStatus(I18n.t("No subscriptions to export."), true);
          return;
        }
        window.helpers.triggerBlobDownload(
          "mikuinvidious-subscriptions.json",
          exportJSON(channels),
          "application/json;charset=utf-8"
        );
        setStatus(I18n.t("Exported JSON subscriptions."), false);
      });
    });

    const boundInputs = new WeakSet();
    document.querySelectorAll("[data-sub-import-trigger]").forEach(function (btn) {
      const targetId = btn.getAttribute("data-sub-import-trigger");
      const input = targetId ? document.getElementById(targetId) : null;
      if (!input) return;
      btn.addEventListener("click", function () {
        input.value = "";
        input.click();
      });
      if (boundInputs.has(input)) return;
      boundInputs.add(input);
      input.addEventListener("change", function () {
        const file = input.files && input.files[0];
        if (!file) return;
        if (file.size > MAX_IMPORT_BYTES) {
          setStatus(I18n.t("Import file is too large (max 5 MB)."), true);
          return;
        }
        const reader = new FileReader();
        reader.onload = function () {
          const parsed = parseImportText(String(reader.result || ""), file.name);
          if (parsed.error) {
            setStatus(parsed.error, true);
            return;
          }
          if (!parsed.channels.length) {
            setStatus(I18n.t("No valid Bilibili creator subscriptions found in file."), true);
            return;
          }
          const result = importChannels(parsed.channels);
          clearSessionFeedCache();
          setStatus(
            I18n.t("Imported %(added)s new creator(s) (%(total)s total).", {
              added: result.added,
              total: result.total,
            }),
            false
          );
          if (typeof onChanged === "function") onChanged(true);
        };
        reader.onerror = function () {
          setStatus(I18n.t("Failed to read import file."), true);
        };
        reader.readAsText(file);
      });
    });
  }

  function readSessionFeedCache() {
    try {
      const raw = window.sessionStorage.getItem(SESSION_CACHE_KEY);
      if (!raw) return {};
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch {
      return {};
    }
  }

  function writeSessionFeedCache(cacheObj) {
    try {
      window.sessionStorage.setItem(SESSION_CACHE_KEY, JSON.stringify(cacheObj));
    } catch {}
  }

  function clearSessionFeedCache() {
    try {
      window.sessionStorage.removeItem(SESSION_CACHE_KEY);
    } catch {}
  }

  function formatViews(views) {
    const n = Number(views) || 0;
    if (n <= 0) return "";
    if (n >= 1000000) return (n / 1000000).toFixed(1).replace(/\.0$/, "") + "M";
    if (n >= 1000) return (n / 1000).toFixed(1).replace(/\.0$/, "") + "K";
    return String(n);
  }

  function mergeSortedVideos(existingSorted, newItems) {
    if (!newItems || !newItems.length) return existingSorted;
    const sortedNew = newItems.slice().sort(function (a, b) {
      return b.sortTs - a.sortTs;
    });
    if (!existingSorted || !existingSorted.length) return sortedNew;
    const merged = new Array(existingSorted.length + sortedNew.length);
    let i = 0;
    let j = 0;
    let k = 0;
    while (i < existingSorted.length && j < sortedNew.length) {
      if (existingSorted[i].sortTs >= sortedNew[j].sortTs) {
        merged[k++] = existingSorted[i++];
      } else {
        merged[k++] = sortedNew[j++];
      }
    }
    while (i < existingSorted.length) merged[k++] = existingSorted[i++];
    while (j < sortedNew.length) merged[k++] = sortedNew[j++];
    return merged;
  }

  function initSubscriptionsPage() {
    const pageRoot = document.getElementById("subscriptions-page");
    if (!pageRoot) return;

    const countEl = document.getElementById("subs-creator-count");
    const tabCountEl = document.getElementById("subs-tab-count");
    const groupStripEl = document.getElementById("subs-group-strip");
    const stripEl = document.getElementById("subs-creator-strip");
    const groupEditorEl = document.getElementById("subs-group-editor");
    const degradedEl = document.getElementById("subs-degraded-banner");
    const degradedTextEl = document.getElementById("subs-degraded-text");
    const loadingEl = document.getElementById("subs-loading");
    const emptyEl = document.getElementById("subs-empty-state");
    const gridEl = document.getElementById("subs-video-grid");
    const paginationEl = document.getElementById("subs-pagination");
    const scrollSentinelEl = document.getElementById("subs-scroll-sentinel");
    const loadMoreBtn = document.getElementById("subs-load-more-btn");
    const refreshBtn = document.getElementById("subs-refresh-btn");
    const subsPanel = document.getElementById("panel-subscriptions");
    const filterInput = document.getElementById("subs-filter-input");
    const sortDropdown = document.getElementById("subs-sort-dropdown");
    const sortSelect = document.getElementById("subs-sort-select");
    const unwatchedToggle = document.getElementById("subs-unwatched-toggle");

    const FILTER_DEBOUNCE_MS = 135;

    const UNGROUPED_KEY = "__ungrouped__";
    let selectedGroup = "all";
    let editingGroupMid = null;
    let selectedCreator = "all";
    let sortMode = "newest";
    let unwatchedOnly = false;
    let filterQuery = "";
    let filterDebounceTimer = null;
    let watchedBvids = new Set();
    let watchedLookupSeq = 0;
    let pendingUnsubscribe = null;
    let currentChannels = [];
    let allVideos = [];
    let visibleVideos = [];
    let degradedCreators = [];
    let loadGeneration = 0;
    let feedsLoadedOnce = false;
    let isLoadingFeeds = false;
    let activeFlushTimer = null;
    let allCreatorsBtn = null;
    const creatorChipMap = new Map();

    function cancelPendingFlush() {
      if (activeFlushTimer !== null) {
        clearTimeout(activeFlushTimer);
        activeFlushTimer = null;
      }
    }

    function cancelFilterDebounce() {
      if (filterDebounceTimer !== null) {
        clearTimeout(filterDebounceTimer);
        filterDebounceTimer = null;
      }
    }

    function finalizePendingUnsubscribe() {
      if (!pendingUnsubscribe || pendingUnsubscribe.finalized) return;
      const pending = pendingUnsubscribe;
      pending.finalized = true;
      pendingUnsubscribe = null;
      removeSubscription(pending.ch.mid);
    }

    function syncUnwatchedToggleUI() {
      if (!unwatchedToggle) return;
      unwatchedToggle.setAttribute("aria-pressed", String(unwatchedOnly));
      unwatchedToggle.classList.toggle("bg-secondary-container", unwatchedOnly);
      unwatchedToggle.classList.toggle("text-on-secondary-container", unwatchedOnly);
      unwatchedToggle.classList.toggle("bg-surface-container-low", !unwatchedOnly);
      unwatchedToggle.classList.toggle("text-on-surface-variant", !unwatchedOnly);
    }

    async function refreshWatchedBvids() {
      const seq = ++watchedLookupSeq;
      const H = window.MikuWatchHistory;
      if (!H || typeof H.isEnabled !== "function" || !H.isEnabled()) {
        watchedBvids = new Set();
        return;
      }
      const bvids = allVideos.map(function (v) {
        return v.bvid;
      });
      if (!bvids.length) {
        watchedBvids = new Set();
        return;
      }
      try {
        const nextSet = new Set();
        if (typeof H.getEntriesByVids === "function") {
          const map = await H.getEntriesByVids(bvids);
          if (seq !== watchedLookupSeq) return;
          if (map && typeof map.forEach === "function") {
            map.forEach(function (entry, vid) {
              if (entry) nextSet.add(vid);
            });
          }
        } else if (typeof H.listEntries === "function") {
          const entries = await H.listEntries();
          if (seq !== watchedLookupSeq) return;
          if (Array.isArray(entries)) {
            entries.forEach(function (entry) {
              if (entry && entry.vid) nextSet.add(entry.vid);
            });
          }
        }
        watchedBvids = nextSet;
      } catch {
        if (seq !== watchedLookupSeq) return;
        watchedBvids = new Set();
      }
    }

    function resetFilters() {
      cancelFilterDebounce();
      filterQuery = "";
      if (filterInput) filterInput.value = "";
      const groupChanged = selectedGroup !== "all";
      selectedGroup = "all";
      if (selectedCreator !== "all") {
        applyChipSelection(selectedCreator, false);
        selectedCreator = "all";
        applyChipSelection("all", true);
      }
      if (unwatchedOnly) {
        unwatchedOnly = false;
        syncUnwatchedToggleUI();
      }
      if (groupChanged) {
        renderGroupStrip(currentChannels);
        renderCreatorStrip(currentChannels);
      }
      renderVideoGrid();
    }

    function getDistinctGroups(channels) {
      const groupSet = new Set();
      let hasUngrouped = false;
      for (let i = 0; i < channels.length; i++) {
        const g = sanitizeText(channels[i].group || "", 60);
        if (g) groupSet.add(g);
        else hasUngrouped = true;
      }
      const groups = Array.from(groupSet).sort(function (a, b) {
        return a.localeCompare(b);
      });
      return { groups: groups, hasUngrouped: hasUngrouped };
    }

    function channelMatchesGroup(ch) {
      if (selectedGroup === "all") return true;
      const g = sanitizeText(ch.group || "", 60);
      if (selectedGroup === UNGROUPED_KEY) return !g;
      return g === selectedGroup;
    }

    function closeGroupEditor(restoreFocus) {
      const prevMid = editingGroupMid;
      editingGroupMid = null;
      if (groupEditorEl) {
        groupEditorEl.textContent = "";
        groupEditorEl.classList.add("hidden");
      }
      creatorChipMap.forEach(function (entry) {
        if (entry.groupBtn) entry.groupBtn.setAttribute("aria-expanded", "false");
      });
      if (restoreFocus && prevMid) {
        const entry = creatorChipMap.get(prevMid);
        if (entry && entry.groupBtn && typeof entry.groupBtn.focus === "function") {
          entry.groupBtn.focus();
        }
      }
    }

    function reconcileFilterState(channels) {
      const prevGroup = selectedGroup;
      const info = getDistinctGroups(channels);
      if (!info.groups.length) {
        selectedGroup = "all";
      } else if (selectedGroup === UNGROUPED_KEY && !info.hasUngrouped) {
        selectedGroup = "all";
      } else if (
        selectedGroup !== "all" &&
        selectedGroup !== UNGROUPED_KEY &&
        !info.groups.includes(selectedGroup)
      ) {
        selectedGroup = "all";
      }
      if (
        selectedCreator !== "all" &&
        !channels.some(function (c) {
          return c.mid === selectedCreator && channelMatchesGroup(c);
        })
      ) {
        selectedCreator = "all";
      }
      if (
        editingGroupMid &&
        !channels.some(function (c) {
          return c.mid === editingGroupMid && channelMatchesGroup(c);
        })
      ) {
        closeGroupEditor(false);
      }
      return selectedGroup !== prevGroup;
    }

    function applyCreatorGroup(mid, nextGroup) {
      const clean = sanitizeText(nextGroup || "", 60);
      setSubscriptionGroup(mid, clean);
      currentChannels = currentChannels.map(function (item) {
        if (item.mid !== mid) return item;
        return Object.assign({}, item, { group: clean });
      });
      closeGroupEditor(false);
      reconcileFilterState(currentChannels);
      renderGroupStrip(currentChannels);
      renderCreatorStrip(currentChannels);
      renderVideoGrid();
    }

    function openGroupEditor(ch) {
      if (!groupEditorEl) return;
      if (editingGroupMid === ch.mid && !groupEditorEl.classList.contains("hidden")) {
        closeGroupEditor(true);
        return;
      }
      editingGroupMid = ch.mid;
      creatorChipMap.forEach(function (entry, mid) {
        if (entry.groupBtn) {
          entry.groupBtn.setAttribute("aria-expanded", mid === ch.mid ? "true" : "false");
        }
      });

      const displayName = isPlaceholderName(ch.name, ch.mid) ? formatCreatorId(ch.mid) : ch.name;
      const info = getDistinctGroups(currentChannels);
      const currentGroup = sanitizeText(ch.group || "", 60);

      groupEditorEl.textContent = "";
      groupEditorEl.dataset.editingMid = ch.mid;

      const header = document.createElement("div");
      header.className = "flex items-center justify-between gap-2";
      const title = document.createElement("p");
      title.className = "text-xs font-semibold text-on-surface";
      title.textContent = I18n.t("Assign group for %(name)s", { name: displayName });
      header.appendChild(title);

      const closeBtn = document.createElement("button");
      closeBtn.type = "button";
      closeBtn.dataset.subGroupClose = "1";
      closeBtn.setAttribute("aria-label", I18n.t("Close"));
      closeBtn.className =
        "w-7 h-7 rounded-full inline-flex items-center justify-center text-on-surface-variant hover:bg-surface-container-high cursor-pointer";
      const closeIcon = document.createElement("i");
      closeIcon.className = "icon ion-md-close text-base";
      closeIcon.setAttribute("aria-hidden", "true");
      closeBtn.appendChild(closeIcon);
      closeBtn.addEventListener("click", function () {
        closeGroupEditor(true);
      });
      header.appendChild(closeBtn);
      groupEditorEl.appendChild(header);

      if (info.groups.length > 0) {
        const quickRow = document.createElement("div");
        quickRow.className = "flex flex-wrap items-center gap-1.5";
        info.groups.forEach(function (g) {
          const isCurrent = g === currentGroup;
          const optBtn = document.createElement("button");
          optBtn.type = "button";
          optBtn.dataset.subGroupOption = g;
          optBtn.setAttribute("aria-pressed", isCurrent ? "true" : "false");
          optBtn.className = isCurrent
            ? "px-3 py-1 rounded-full text-xs font-medium bg-primary text-on-primary cursor-pointer transition-colors"
            : "px-3 py-1 rounded-full text-xs font-medium bg-surface-container-high hover:bg-secondary-container text-on-surface cursor-pointer transition-colors";
          optBtn.textContent = g;
          optBtn.addEventListener("click", function () {
            applyCreatorGroup(ch.mid, g);
          });
          quickRow.appendChild(optBtn);
        });
        groupEditorEl.appendChild(quickRow);
      }

      const form = document.createElement("form");
      form.className = "flex flex-wrap items-center gap-2";
      const input = document.createElement("input");
      input.type = "text";
      input.maxLength = 60;
      input.value = currentGroup;
      input.dataset.subGroupInput = "1";
      const groupPlaceholder = I18n.t("New group name...");
      input.placeholder = groupPlaceholder;
      input.setAttribute("aria-label", I18n.t("Group name"));
      input.className =
        "flex-1 min-w-44 bg-surface-container text-on-surface placeholder-on-surface-variant/75 text-xs rounded-full px-3.5 py-2 border border-outline-variant/30 focus:outline-none focus:ring-1 focus:ring-primary";
      form.appendChild(input);

      const saveBtn = document.createElement("button");
      saveBtn.type = "submit";
      saveBtn.dataset.subGroupSave = "1";
      saveBtn.className = "md3-button md3-button-filled text-xs! py-1.5! px-3.5!";
      saveBtn.textContent = I18n.t("Save");
      form.appendChild(saveBtn);

      if (currentGroup) {
        const clearBtn = document.createElement("button");
        clearBtn.type = "button";
        clearBtn.dataset.subGroupClear = "1";
        clearBtn.className = "md3-button md3-button-tonal text-xs! py-1.5! px-3.5!";
        clearBtn.textContent = I18n.t("Clear group");
        clearBtn.addEventListener("click", function () {
          applyCreatorGroup(ch.mid, "");
        });
        form.appendChild(clearBtn);
      }

      form.addEventListener("submit", function (e) {
        e.preventDefault();
        applyCreatorGroup(ch.mid, input.value);
      });

      groupEditorEl.appendChild(form);
      groupEditorEl.classList.remove("hidden");
      if (typeof input.focus === "function") input.focus();
    }

    function renderGroupStrip(channels) {
      if (!groupStripEl) return;
      groupStripEl.textContent = "";
      const info = getDistinctGroups(channels);
      if (!info.groups.length) {
        selectedGroup = "all";
        groupStripEl.classList.add("hidden");
        return;
      }
      if (selectedGroup === UNGROUPED_KEY && !info.hasUngrouped) {
        selectedGroup = "all";
      } else if (
        selectedGroup !== "all" &&
        selectedGroup !== UNGROUPED_KEY &&
        !info.groups.includes(selectedGroup)
      ) {
        selectedGroup = "all";
      }

      groupStripEl.classList.remove("hidden");
      const frag =
        typeof document.createDocumentFragment === "function"
          ? document.createDocumentFragment()
          : groupStripEl;

      function makeGroupChip(value, label) {
        const active = selectedGroup === value;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.dataset.groupFilter = value;
        btn.setAttribute("aria-pressed", active ? "true" : "false");
        btn.className = active
          ? "shrink-0 inline-flex items-center px-3.5 py-1.5 rounded-full bg-secondary-container text-on-secondary-container text-xs font-medium transition-colors cursor-pointer"
          : "shrink-0 inline-flex items-center px-3.5 py-1.5 rounded-full bg-surface-container-low hover:bg-surface-container text-on-surface-variant text-xs font-medium transition-colors cursor-pointer";
        btn.textContent = label;
        btn.addEventListener("click", function () {
          if (selectedGroup === value) return;
          selectedGroup = value;
          reconcileFilterState(currentChannels);
          renderGroupStrip(currentChannels);
          renderCreatorStrip(currentChannels);
          renderVideoGrid();
        });
        return btn;
      }

      frag.appendChild(makeGroupChip("all", I18n.t("All groups")));
      info.groups.forEach(function (g) {
        frag.appendChild(makeGroupChip(g, g));
      });
      if (info.hasUngrouped) {
        frag.appendChild(makeGroupChip(UNGROUPED_KEY, I18n.t("Ungrouped")));
      }

      if (frag !== groupStripEl) {
        groupStripEl.appendChild(frag);
      }
    }

    function updateCreatorCount(channels) {
      const n = channels.length;
      if (countEl) {
        countEl.textContent =
          n === 1 ? I18n.t("1 creator") : I18n.t("%(count)s creators", { count: n });
      }
      if (tabCountEl) {
        if (n > 0) {
          tabCountEl.textContent = String(n);
          tabCountEl.classList.remove("hidden");
        } else {
          tabCountEl.textContent = "";
          tabCountEl.classList.add("hidden");
        }
      }
    }

    function renderDegradedBanner() {
      if (!degradedEl || !degradedTextEl) return;
      if (!degradedCreators.length) {
        degradedEl.classList.add("hidden");
        return;
      }
      const count = degradedCreators.length;
      const names = degradedCreators
        .slice(0, 3)
        .map(function (entry) {
          return typeof entry === "string" ? entry : entry.name;
        })
        .join(", ");
      const msg =
        count === 1
          ? I18n.t(
              "1 creator temporarily rate-limited by Bilibili; showing cached uploads (%(names)s).",
              {
                names: names,
              }
            )
          : I18n.t(
              "%(count)s creators temporarily rate-limited by Bilibili; showing cached uploads (%(names)s).",
              { count: count, names: names }
            );
      degradedTextEl.textContent = msg;
      degradedEl.classList.remove("hidden");
    }

    function applyChipSelection(mid, isSelected) {
      if (mid === "all") {
        if (!allCreatorsBtn) return;
        allCreatorsBtn.setAttribute("aria-pressed", isSelected ? "true" : "false");
        allCreatorsBtn.classList.toggle("bg-primary", isSelected);
        allCreatorsBtn.classList.toggle("text-on-primary", isSelected);
        allCreatorsBtn.classList.toggle("bg-surface-container-low", !isSelected);
        allCreatorsBtn.classList.toggle("hover:bg-surface-container", !isSelected);
        allCreatorsBtn.classList.toggle("text-on-surface", !isSelected);
        return;
      }
      const entry = creatorChipMap.get(mid);
      if (!entry) return;
      entry.chip.classList.toggle("ring-2", isSelected);
      entry.chip.classList.toggle("ring-primary", isSelected);
      entry.chip.classList.toggle("bg-secondary-container/40", isSelected);
      entry.filterBtn.setAttribute("aria-pressed", isSelected ? "true" : "false");
    }

    function selectCreator(nextCreator) {
      const prevCreator = selectedCreator;
      selectedCreator = nextCreator;
      if (prevCreator !== nextCreator) {
        applyChipSelection(prevCreator, false);
      }
      applyChipSelection(nextCreator, true);
      renderVideoGrid();
    }

    function renderCreatorStrip(channels) {
      if (!stripEl) return;
      stripEl.textContent = "";
      allCreatorsBtn = null;
      creatorChipMap.clear();
      const visibleChannels = channels.filter(channelMatchesGroup);
      if (!channels.length) {
        closeGroupEditor(false);
        stripEl.classList.add("hidden");
        return;
      }
      stripEl.classList.remove("hidden");

      const container =
        typeof document.createDocumentFragment === "function"
          ? document.createDocumentFragment()
          : stripEl;

      const allBtn = document.createElement("button");
      allBtn.type = "button";
      allBtn.dataset.creator = "all";
      allBtn.setAttribute("aria-pressed", selectedCreator === "all" ? "true" : "false");
      allBtn.className =
        selectedCreator === "all"
          ? "shrink-0 inline-flex items-center px-4 py-2 rounded-full bg-primary text-on-primary text-xs font-medium transition-all duration-200 active:scale-95"
          : "shrink-0 inline-flex items-center px-4 py-2 rounded-full bg-surface-container-low hover:bg-surface-container text-on-surface text-xs font-medium transition-all duration-200 active:scale-95";
      allBtn.textContent = I18n.t("All creators");
      allBtn.addEventListener("click", function () {
        selectCreator("all");
      });
      allCreatorsBtn = allBtn;
      container.appendChild(allBtn);

      visibleChannels.forEach(function (ch) {
        const chip = document.createElement("div");
        const isSelected = selectedCreator === ch.mid;
        chip.dataset.creatorChip = ch.mid;
        chip.className =
          "shrink-0 inline-flex items-center rounded-full bg-surface-container-low hover:bg-surface-container border border-outline-variant/20 transition-colors duration-200 p-1 pr-2 gap-1.5" +
          (isSelected ? " ring-2 ring-primary bg-secondary-container/40" : "");

        const filterBtn = document.createElement("button");
        filterBtn.type = "button";
        filterBtn.setAttribute("aria-pressed", isSelected ? "true" : "false");
        filterBtn.className =
          "inline-flex items-center gap-2 rounded-full pl-0.5 pr-1 py-0.5 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary cursor-pointer";

        const displayName = isPlaceholderName(ch.name, ch.mid) ? formatCreatorId(ch.mid) : ch.name;

        const monogram = document.createElement("span");
        monogram.setAttribute("aria-hidden", "true");
        monogram.className =
          "w-6 h-6 rounded-full bg-secondary-container text-on-secondary-container text-xs font-semibold inline-flex items-center justify-center shrink-0";
        monogram.textContent = window.helpers.getInitial(displayName);
        filterBtn.appendChild(monogram);

        const nameSpan = document.createElement("span");
        nameSpan.dir = "auto";
        nameSpan.className = "text-xs font-medium text-on-surface max-w-36 truncate";
        nameSpan.textContent = displayName;
        filterBtn.appendChild(nameSpan);

        if (!isPlaceholderName(ch.name, ch.mid)) {
          const uidBadge = document.createElement("span");
          uidBadge.className = "text-[11px] text-on-surface-variant/75 tabular-nums";
          uidBadge.textContent = formatCreatorId(ch.mid);
          filterBtn.appendChild(uidBadge);
        }

        filterBtn.addEventListener("click", function () {
          selectCreator(selectedCreator === ch.mid ? "all" : ch.mid);
        });
        chip.appendChild(filterBtn);

        const groupBtn = document.createElement("button");
        groupBtn.type = "button";
        groupBtn.dataset.subGroupBtn = ch.mid;
        groupBtn.setAttribute("aria-expanded", editingGroupMid === ch.mid ? "true" : "false");
        const currentGroup = sanitizeText(ch.group || "", 60);
        const groupAria = currentGroup
          ? I18n.t("Group: %(group)s", { group: currentGroup })
          : I18n.t("Assign group");
        groupBtn.setAttribute("aria-label", groupAria);
        groupBtn.title = groupAria;
        if (currentGroup) {
          groupBtn.className =
            "inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-secondary-container/70 hover:bg-secondary-container text-on-secondary-container text-[11px] font-medium max-w-24 truncate transition-colors cursor-pointer";
          groupBtn.textContent = currentGroup;
        } else {
          groupBtn.className =
            "w-6 h-6 rounded-full inline-flex items-center justify-center text-on-surface-variant/60 hover:text-primary hover:bg-primary/10 transition-colors cursor-pointer";
          const tagIcon = document.createElement("i");
          tagIcon.className = "icon ion-ios-pricetag text-xs";
          tagIcon.setAttribute("aria-hidden", "true");
          groupBtn.appendChild(tagIcon);
        }
        groupBtn.addEventListener("click", function (e) {
          e.stopPropagation();
          openGroupEditor(ch);
        });
        chip.appendChild(groupBtn);

        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.className =
          "w-6 h-6 rounded-full inline-flex items-center justify-center text-on-surface-variant/60 hover:text-red-500 hover:bg-red-500/10 transition-colors cursor-pointer";
        removeBtn.title = I18n.t("Unsubscribe");
        removeBtn.setAttribute("aria-label", I18n.t("Unsubscribe"));
        const closeIcon = document.createElement("i");
        closeIcon.className = "icon ion-ios-close text-base";
        closeIcon.setAttribute("aria-hidden", "true");
        removeBtn.appendChild(closeIcon);
        removeBtn.addEventListener("click", function (e) {
          e.stopPropagation();
          finalizePendingUnsubscribe();
          const originalIdx = currentChannels.findIndex(function (item) {
            return item.mid === ch.mid;
          });
          const remaining = currentChannels.filter(function (item) {
            return item.mid !== ch.mid;
          });
          currentChannels = remaining;
          const wasSelected = selectedCreator === ch.mid;
          if (wasSelected) selectedCreator = "all";
          const removedVideos = [];
          const keptVideos = [];
          for (let i = 0; i < allVideos.length; i++) {
            if (allVideos[i].mid === ch.mid) {
              removedVideos.push(allVideos[i]);
            } else {
              keptVideos.push(allVideos[i]);
            }
          }
          allVideos = keptVideos;
          const removedDegraded = [];
          const keptDegraded = [];
          for (let i = 0; i < degradedCreators.length; i++) {
            const entry = degradedCreators[i];
            if (typeof entry !== "string" && entry.mid === ch.mid) {
              removedDegraded.push(entry);
            } else {
              keptDegraded.push(entry);
            }
          }
          degradedCreators = keptDegraded;
          const wasLoadingFeeds = isLoadingFeeds;
          if (!remaining.length) {
            loadGeneration++;
            cancelPendingFlush();
            isLoadingFeeds = false;
            if (loadingEl) loadingEl.classList.add("hidden");
            if (refreshBtn) refreshBtn.disabled = false;
          }
          updateCreatorCount(remaining);
          const groupChanged = reconcileFilterState(remaining);
          renderGroupStrip(remaining);
          if (!remaining.length) {
            closeGroupEditor(false);
            stripEl.textContent = "";
            stripEl.classList.add("hidden");
            allCreatorsBtn = null;
            creatorChipMap.clear();
          } else if (groupChanged) {
            renderCreatorStrip(remaining);
          } else {
            chip.remove();
            creatorChipMap.delete(ch.mid);
            if (wasSelected) {
              applyChipSelection("all", true);
            }
          }
          renderDegradedBanner();
          renderVideoGrid();
          if (!remaining.length && emptyEl) {
            emptyEl.classList.remove("hidden");
            if (degradedEl) degradedEl.classList.add("hidden");
          }

          if (window.helpers && typeof window.helpers.showSnackbar === "function") {
            const pending = {
              ch: ch,
              index: originalIdx >= 0 ? originalIdx : remaining.length,
              removedVideos: removedVideos,
              removedDegraded: removedDegraded,
              wasSelected: wasSelected,
              wasLoadingFeeds: wasLoadingFeeds,
              finalized: false,
            };
            pendingUnsubscribe = pending;
            const snackbarHandle = window.helpers.showSnackbar(
              I18n.t("Unsubscribed from %(name)s", { name: displayName }),
              {
                actionLabel: I18n.t("Undo"),
                duration: 6000,
                onAction: function () {
                  if (pending.finalized) return;
                  pending.finalized = true;
                  if (pendingUnsubscribe === pending) {
                    pendingUnsubscribe = null;
                  }
                  const stored = loadSubscriptions();
                  if (
                    !stored.some(function (c) {
                      return c.mid === pending.ch.mid;
                    })
                  ) {
                    const storedInsertAt = Math.min(pending.index, stored.length);
                    stored.splice(storedInsertAt, 0, pending.ch);
                    saveSubscriptions(stored);
                  }
                  const restored = currentChannels.slice();
                  const insertAt = Math.min(pending.index, restored.length);
                  restored.splice(insertAt, 0, pending.ch);
                  currentChannels = restored;
                  if (pending.wasSelected) {
                    selectedCreator = pending.ch.mid;
                  }
                  if (pending.wasLoadingFeeds) {
                    loadFeeds(false);
                    return;
                  }
                  if (pending.removedVideos.length) {
                    allVideos = mergeSortedVideos(allVideos, pending.removedVideos);
                  }
                  if (pending.removedDegraded.length) {
                    degradedCreators = degradedCreators.concat(pending.removedDegraded);
                  }
                  if (emptyEl) emptyEl.classList.add("hidden");
                  updateCreatorCount(currentChannels);
                  reconcileFilterState(currentChannels);
                  renderGroupStrip(currentChannels);
                  renderCreatorStrip(currentChannels);
                  renderDegradedBanner();
                  renderVideoGrid();
                },
                onExpire: function () {
                  if (pending.finalized) return;
                  pending.finalized = true;
                  if (pendingUnsubscribe === pending) {
                    pendingUnsubscribe = null;
                  }
                  removeSubscription(pending.ch.mid);
                },
              }
            );
            if (!snackbarHandle) {
              pending.finalized = true;
              if (pendingUnsubscribe === pending) {
                pendingUnsubscribe = null;
              }
              removeSubscription(ch.mid);
            }
          } else {
            removeSubscription(ch.mid);
          }
        });
        chip.appendChild(removeBtn);

        creatorChipMap.set(ch.mid, { chip: chip, filterBtn: filterBtn, groupBtn: groupBtn });
        container.appendChild(chip);
      });

      if (container !== stripEl) {
        stripEl.appendChild(container);
      }
    }

    function buildVideoCard(v) {
      const card = document.createElement("article");
      card.className =
        "group rounded-2xl bg-surface-container-low hover:bg-surface-container-high border border-outline-variant/20 transition-all duration-200 p-4 flex flex-col gap-3";
      card.dataset.creatorMid = v.mid;

      const videoUrl = "/video/" + encodeURIComponent(v.bvid);

      const topRow = document.createElement("div");
      topRow.className = "flex items-start justify-between gap-3";

      const titleLink = document.createElement("a");
      titleLink.href = videoUrl;
      titleLink.className = "min-w-0 flex-1 block";
      const titleEl = document.createElement("h2");
      titleEl.dir = "auto";
      titleEl.className =
        "font-semibold text-sm md:text-base text-on-surface line-clamp-2 leading-snug group-hover:text-primary transition-colors";
      titleEl.textContent = v.title;
      titleLink.appendChild(titleEl);
      topRow.appendChild(titleLink);

      const rightControls = document.createElement("div");
      rightControls.className = "flex items-center gap-1.5 shrink-0";

      const durText = window.helpers.formatDuration(v.duration, {
        padMinutes: true,
        invalidFallback: "",
        allowZero: false,
      });
      if (durText) {
        const durBadge = document.createElement("span");
        durBadge.className =
          "px-2 py-0.5 rounded-md bg-surface-container-highest text-on-surface-variant text-xs font-medium tabular-nums";
        durBadge.textContent = durText;
        rightControls.appendChild(durBadge);
      }

      const queueBtn = document.createElement("button");
      queueBtn.type = "button";
      queueBtn.dataset.queueAdd = "1";
      queueBtn.dataset.bvid = v.bvid;
      queueBtn.dataset.title = v.title || v.bvid;
      queueBtn.dataset.author = v.creatorName || "";
      queueBtn.dataset.duration = durText || "";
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
      rightControls.appendChild(queueBtn);

      const watchLink = document.createElement("a");
      watchLink.href = videoUrl;
      watchLink.setAttribute("aria-label", v.title);
      watchLink.className =
        "w-7 h-7 rounded-full bg-surface-container-high group-hover:bg-primary group-hover:text-on-primary text-primary inline-flex items-center justify-center transition-colors";
      const playIcon = document.createElement("i");
      playIcon.className = "icon ion-md-play text-sm";
      playIcon.setAttribute("aria-hidden", "true");
      watchLink.appendChild(playIcon);
      rightControls.appendChild(watchLink);

      topRow.appendChild(rightControls);
      card.appendChild(topRow);

      const bottomRow = document.createElement("div");
      bottomRow.className =
        "mt-auto flex items-center justify-between gap-3 flex-wrap text-xs text-on-surface-variant";

      const authorRow = document.createElement("a");
      authorRow.href = "/space/" + encodeURIComponent(v.mid);
      authorRow.className =
        "inline-flex items-center gap-2 min-w-0 text-on-surface-variant hover:text-primary transition-colors";

      const monogram = document.createElement("span");
      monogram.setAttribute("aria-hidden", "true");
      monogram.className =
        "w-5 h-5 rounded-full bg-secondary-container text-on-secondary-container text-[11px] font-semibold inline-flex items-center justify-center shrink-0";
      monogram.textContent = window.helpers.getInitial(v.creatorName);
      authorRow.appendChild(monogram);

      const authorName = document.createElement("span");
      authorName.dir = "auto";
      authorName.className = "font-medium truncate max-w-44";
      authorName.textContent = v.creatorName;
      authorRow.appendChild(authorName);
      bottomRow.appendChild(authorRow);

      const metaParts = [];
      const viewsStr = formatViews(v.views);
      if (viewsStr) metaParts.push(viewsStr + " " + I18n.t("views"));
      const dateStr = window.helpers.formatRelativeTime(
        v.created > 0 ? v.created : v.datePublished
      );
      if (dateStr) metaParts.push(dateStr);

      if (metaParts.length) {
        const metaEl = document.createElement("p");
        metaEl.className = "text-xs text-on-surface-variant/80 tabular-nums ml-auto";
        metaEl.textContent = metaParts.join(" · ");
        bottomRow.appendChild(metaEl);
      }

      card.appendChild(bottomRow);
      return card;
    }

    const paginator = window.helpers.createScrollPaginator({
      grid: gridEl,
      paginationContainer: paginationEl,
      scrollSentinel: scrollSentinelEl,
      loadMoreBtn: loadMoreBtn,
      renderItem: buildVideoCard,
      getKey: function (v) {
        return v.bvid;
      },
      pageSize: PAGE_SIZE,
      onRender: function () {
        if (window.MikuWatchQueue && typeof window.MikuWatchQueue.syncButtons === "function") {
          window.MikuWatchQueue.syncButtons();
        }
      },
    });

    function sortVideoList(list) {
      if (sortMode === "newest") return list;
      const copy = list.slice();
      if (sortMode === "oldest") {
        copy.sort(function (a, b) {
          return a.sortTs - b.sortTs;
        });
      } else if (sortMode === "views") {
        copy.sort(function (a, b) {
          return (b.views || 0) - (a.views || 0) || b.sortTs - a.sortTs;
        });
      } else if (sortMode === "title") {
        copy.sort(function (a, b) {
          return String(a.title || "").localeCompare(String(b.title || ""));
        });
      }
      return copy;
    }

    function renderVideoGrid(preserveCount) {
      if (!gridEl) return;
      const q = filterQuery;
      let groupMids = null;
      if (selectedGroup !== "all") {
        groupMids = new Set();
        for (let i = 0; i < currentChannels.length; i++) {
          if (channelMatchesGroup(currentChannels[i])) {
            groupMids.add(currentChannels[i].mid);
          }
        }
      }
      const filtered = allVideos.filter(function (v) {
        if (groupMids && !groupMids.has(v.mid)) return false;
        if (selectedCreator !== "all" && v.mid !== selectedCreator) return false;
        if (unwatchedOnly && watchedBvids.has(v.bvid)) return false;
        if (q) {
          const hay = (String(v.title || "") + " " + String(v.creatorName || "")).toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });
      visibleVideos = sortVideoList(filtered);
      paginator.update(visibleVideos, preserveCount);

      if (!visibleVideos.length) {
        if (
          currentChannels.length > 0 &&
          !isLoadingFeeds &&
          loadingEl &&
          loadingEl.classList.contains("hidden")
        ) {
          const hasActiveFilter =
            selectedGroup !== "all" || selectedCreator !== "all" || Boolean(q) || unwatchedOnly;
          if (allVideos.length > 0 && hasActiveFilter) {
            const box = document.createElement("div");
            box.className =
              "col-span-full flex flex-col items-center justify-center py-12 text-center gap-3";
            const msg = document.createElement("p");
            msg.className = "text-sm text-on-surface-variant opacity-80";
            msg.textContent = I18n.t("No subscribed videos match your current filters.");
            box.appendChild(msg);
            const resetBtn = document.createElement("button");
            resetBtn.type = "button";
            resetBtn.setAttribute("data-subs-reset-filters", "1");
            resetBtn.className = "md3-button md3-button-tonal";
            resetBtn.textContent = I18n.t("Reset filters");
            resetBtn.addEventListener("click", resetFilters);
            box.appendChild(resetBtn);
            gridEl.appendChild(box);
          } else {
            const msg = document.createElement("p");
            msg.className =
              "col-span-full text-center text-sm text-on-surface-variant opacity-75 py-12";
            msg.textContent = I18n.t("No recent uploads available for the selected creator.");
            gridEl.appendChild(msg);
          }
        }
      }
    }

    function sanitizeFeedItems(rawItems) {
      if (!Array.isArray(rawItems)) return [];
      return rawItems
        .filter(function (item) {
          return item && typeof item === "object";
        })
        .map(function (item) {
          return {
            id: sanitizeText(item.id, 32),
            title: sanitizeText(item.title || item.id, 200),
            _duration: item._duration || "",
            _views: Number(item._views) || 0,
            _created: Number(item._created) || 0,
            date_published: typeof item.date_published === "string" ? item.date_published : "",
          };
        })
        .filter(function (item) {
          return Boolean(item.id);
        });
    }

    async function fetchChannelFeed(ch, forceRefresh, sessionCache) {
      const now = Date.now();
      if (
        !forceRefresh &&
        sessionCache[ch.mid] &&
        now - sessionCache[ch.mid].fetchedAt < SESSION_CACHE_TTL_MS
      ) {
        const cached = sessionCache[ch.mid].payload || {};
        return {
          ok: Boolean(cached.ok),
          degraded: Boolean(cached.degraded),
          title: sanitizeText(cached.title || ch.name, 100) || ch.name,
          items: sanitizeFeedItems(cached.items),
        };
      }
      const resp = await fetch("/space/" + encodeURIComponent(ch.mid) + "/json", {
        headers: { Accept: "application/feed+json, application/json" },
      });
      const xDegraded = resp.headers.get("X-Degraded");
      if (!resp.ok) {
        return {
          ok: false,
          degraded: true,
          title: ch.name,
          items: [],
        };
      }
      const data = await resp.json();
      const degraded = Boolean(xDegraded || (data && data._degraded));
      const payload = {
        ok: true,
        degraded: degraded,
        title: sanitizeText((data && data.title) || ch.name, 100) || ch.name,
        items: sanitizeFeedItems(data && data.items),
      };
      if (!degraded) {
        sessionCache[ch.mid] = { fetchedAt: now, payload: payload };
      }
      return payload;
    }

    async function loadFeeds(forceRefresh) {
      finalizePendingUnsubscribe();
      const gen = ++loadGeneration;
      cancelPendingFlush();
      const channels = loadSubscriptions();
      currentChannels = channels;
      if (
        selectedCreator !== "all" &&
        !channels.some(function (c) {
          return c.mid === selectedCreator;
        })
      ) {
        selectedCreator = "all";
      }
      updateCreatorCount(channels);
      renderGroupStrip(channels);
      renderCreatorStrip(channels);

      if (!channels.length) {
        isLoadingFeeds = false;
        allVideos = [];
        degradedCreators = [];
        if (loadingEl) loadingEl.classList.add("hidden");
        if (degradedEl) degradedEl.classList.add("hidden");
        if (emptyEl) emptyEl.classList.remove("hidden");
        renderVideoGrid();
        return;
      }

      isLoadingFeeds = true;
      if (emptyEl) emptyEl.classList.add("hidden");
      if (loadingEl) loadingEl.classList.remove("hidden");
      if (refreshBtn) refreshBtn.disabled = true;

      const sessionCache = forceRefresh ? {} : readSessionFeedCache();
      const seenBvids = new Set();
      let sortedVideos = [];
      let pendingNewVideos = [];
      const degradedList = [];
      const workerCount = Math.min(MAX_CONCURRENT_FETCHES, channels.length);
      let metadataUpdated = false;
      let cursor = 0;
      let completedCount = 0;
      let hasPaintedFirstBatch = false;
      let pendingMids = new Set();

      function getActiveMidSet() {
        const mids = new Set();
        for (let i = 0; i < currentChannels.length; i++) {
          mids.add(currentChannels[i].mid);
        }
        return mids;
      }

      function flushProgress() {
        cancelPendingFlush();
        if (gen !== loadGeneration) return;
        const flushedMids = pendingMids;
        pendingMids = new Set();
        const activeMids = getActiveMidSet();

        if (pendingNewVideos.length > 0) {
          sortedVideos = mergeSortedVideos(sortedVideos, pendingNewVideos);
          pendingNewVideos = [];
        }
        sortedVideos = sortedVideos.filter(function (v) {
          return activeMids.has(v.mid);
        });
        for (let i = degradedList.length - 1; i >= 0; i--) {
          if (!activeMids.has(degradedList[i].mid)) {
            degradedList.splice(i, 1);
          }
        }
        allVideos = sortedVideos;
        degradedCreators = degradedList.slice();
        renderDegradedBanner();

        if (allVideos.length > 0) {
          hasPaintedFirstBatch = true;
          if (loadingEl) loadingEl.classList.add("hidden");
        }

        if (selectedCreator === "all" || flushedMids.has(selectedCreator)) {
          const currentRendered = paginator.getRenderedCount();
          renderVideoGrid(currentRendered > PAGE_SIZE ? currentRendered : 0);
        }
      }

      function scheduleProgressiveFlush() {
        if (gen !== loadGeneration) return;
        if (!hasPaintedFirstBatch && seenBvids.size > 0 && completedCount >= workerCount) {
          flushProgress();
          return;
        }
        if (activeFlushTimer === null) {
          activeFlushTimer = setTimeout(function () {
            activeFlushTimer = null;
            flushProgress();
          }, PROGRESSIVE_FLUSH_MS);
        }
      }

      async function worker() {
        while (cursor < channels.length) {
          if (gen !== loadGeneration) return;
          const idx = cursor++;
          const ch = channels[idx];
          if (!getActiveMidSet().has(ch.mid)) {
            delete sessionCache[ch.mid];
            continue;
          }
          try {
            const res = await fetchChannelFeed(ch, forceRefresh, sessionCache);
            if (gen !== loadGeneration) return;
            if (!getActiveMidSet().has(ch.mid)) {
              delete sessionCache[ch.mid];
              continue;
            }
            if (res.degraded) {
              degradedList.push({ mid: ch.mid, name: res.title || ch.name });
            }
            if (res.title && res.title !== ch.name && isPlaceholderName(ch.name, ch.mid)) {
              ch.name = res.title;
              metadataUpdated = true;
            }
            let addedForChannel = false;
            res.items.forEach(function (item) {
              const bvid = sanitizeText(item && item.id, 32);
              if (!bvid || seenBvids.has(bvid)) return;
              const created = Number(item._created) || 0;
              const parsedTs =
                created > 0
                  ? created * 1000
                  : item.date_published
                    ? Date.parse(item.date_published) || 0
                    : 0;
              seenBvids.add(bvid);
              pendingNewVideos.push({
                bvid: bvid,
                title: sanitizeText(item.title || bvid, 200),
                duration: item._duration || "",
                views: Number(item._views) || 0,
                created: created,
                datePublished: item.date_published || "",
                sortTs: parsedTs,
                mid: ch.mid,
                creatorName: res.title || ch.name,
              });
              addedForChannel = true;
            });
            completedCount++;
            if (addedForChannel) {
              pendingMids.add(ch.mid);
            }
            if (addedForChannel || res.degraded) {
              scheduleProgressiveFlush();
            }
          } catch {
            if (gen !== loadGeneration) return;
            if (!getActiveMidSet().has(ch.mid)) {
              delete sessionCache[ch.mid];
              continue;
            }
            degradedList.push({ mid: ch.mid, name: ch.name });
            completedCount++;
            scheduleProgressiveFlush();
          }
        }
      }

      const workers = [];
      for (let i = 0; i < workerCount; i++) {
        workers.push(worker());
      }
      await Promise.all(workers);

      if (gen !== loadGeneration) return;
      cancelPendingFlush();
      isLoadingFeeds = false;
      const pendingMid =
        pendingUnsubscribe && !pendingUnsubscribe.finalized ? pendingUnsubscribe.ch.mid : null;
      const storedSubs = loadSubscriptions();
      const currentSubs = storedSubs.filter(function (c) {
        return !pendingMid || c.mid !== pendingMid;
      });
      currentChannels = currentSubs;
      const activeMids = new Set(
        currentSubs.map(function (c) {
          return c.mid;
        })
      );
      Object.keys(sessionCache).forEach(function (mid) {
        if (!activeMids.has(mid)) {
          delete sessionCache[mid];
        }
      });
      writeSessionFeedCache(sessionCache);
      let subsChanged = false;
      let finalSubs = currentSubs;
      if (metadataUpdated) {
        const updatedNames = new Map(
          channels.map(function (c) {
            return [c.mid, c.name];
          })
        );
        const mergedStoredSubs = storedSubs.map(function (c) {
          const nextName = updatedNames.get(c.mid);
          if (nextName && nextName !== c.name && isPlaceholderName(c.name, c.mid)) {
            subsChanged = true;
            return Object.assign({}, c, { name: nextName });
          }
          return c;
        });
        if (subsChanged) {
          const savedSubs = saveSubscriptions(mergedStoredSubs);
          finalSubs = savedSubs.filter(function (c) {
            return !pendingMid || c.mid !== pendingMid;
          });
          currentChannels = finalSubs;
        }
      }

      if (pendingNewVideos.length > 0) {
        sortedVideos = mergeSortedVideos(sortedVideos, pendingNewVideos);
        pendingNewVideos = [];
      }
      sortedVideos = sortedVideos.filter(function (v) {
        return activeMids.has(v.mid);
      });
      allVideos = sortedVideos;
      degradedCreators = degradedList.filter(function (entry) {
        return activeMids.has(entry.mid);
      });

      if (loadingEl) loadingEl.classList.add("hidden");
      if (refreshBtn) refreshBtn.disabled = false;
      if (subsChanged) {
        renderGroupStrip(finalSubs);
        renderCreatorStrip(finalSubs);
      }
      renderDegradedBanner();
      if (unwatchedOnly) {
        await refreshWatchedBvids();
        if (gen !== loadGeneration) return;
      }
      const currentRendered = paginator.getRenderedCount();
      renderVideoGrid(currentRendered > PAGE_SIZE ? currentRendered : 0);
    }

    if (filterInput) {
      const flushFilterSearch = function () {
        const hadPending = filterDebounceTimer !== null;
        cancelFilterDebounce();
        const nextQuery = (filterInput.value || "").trim().toLowerCase();
        if (hadPending || nextQuery !== filterQuery) {
          filterQuery = nextQuery;
          renderVideoGrid();
        }
      };

      filterInput.addEventListener("input", function () {
        cancelFilterDebounce();
        const nextQuery = (filterInput.value || "").trim().toLowerCase();
        if (nextQuery === "") {
          if (filterQuery !== "") {
            filterQuery = "";
            renderVideoGrid();
          }
          return;
        }
        filterDebounceTimer = setTimeout(function () {
          filterDebounceTimer = null;
          filterQuery = (filterInput.value || "").trim().toLowerCase();
          renderVideoGrid();
        }, FILTER_DEBOUNCE_MS);
      });

      filterInput.addEventListener("search", flushFilterSearch);
      filterInput.addEventListener("keydown", function (e) {
        if (e.key === "Enter") {
          flushFilterSearch();
        }
      });
    }

    if (sortDropdown && window.helpers && typeof window.helpers.initM3Dropdown === "function") {
      window.helpers.initM3Dropdown({
        dropdown: sortDropdown,
        btn: sortSelect,
        allowedValues: ["newest", "oldest", "views", "title"],
        defaultValue: "newest",
        initialValue: sortMode,
        onChange: function (val) {
          sortMode = val || "newest";
          renderVideoGrid();
        },
      });
    }

    if (unwatchedToggle) {
      unwatchedToggle.addEventListener("click", async function () {
        unwatchedOnly = !unwatchedOnly;
        syncUnwatchedToggleUI();
        if (unwatchedOnly) {
          await refreshWatchedBvids();
        }
        renderVideoGrid();
      });
    }

    window.addEventListener("pagehide", finalizePendingUnsubscribe);

    if (groupEditorEl) {
      groupEditorEl.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && !groupEditorEl.classList.contains("hidden")) {
          e.preventDefault();
          closeGroupEditor(true);
        }
      });
    }

    if (refreshBtn) {
      refreshBtn.addEventListener("click", function () {
        clearSessionFeedCache();
        loadFeeds(true);
      });
    }

    bindImportExportControls(function () {
      loadFeeds(true);
    });

    window.addEventListener("storage", function (e) {
      if (e.key === STORAGE_KEY) {
        loadFeeds(false);
      }
    });

    updateCreatorCount(loadSubscriptions());
    if (!subsPanel || !subsPanel.hidden) {
      feedsLoadedOnce = true;
      loadFeeds(false);
    }

    document.addEventListener("miku:subscriptions-tab-shown", function () {
      if (!feedsLoadedOnce) {
        feedsLoadedOnce = true;
        loadFeeds(false);
      } else {
        updateCreatorCount(loadSubscriptions());
      }
    });
  }

  window.MikuSubscriptions = {
    STORAGE_KEY: STORAGE_KEY,
    MAX_CONCURRENT_FETCHES: MAX_CONCURRENT_FETCHES,
    isValidMid: isValidMid,
    load: loadSubscriptions,
    save: saveSubscriptions,
    isSubscribed: isSubscribed,
    add: addSubscription,
    remove: removeSubscription,
    setGroup: setSubscriptionGroup,
    toggle: toggleSubscription,
    exportJSON: exportJSON,
    parseImportText: parseImportText,
    importChannels: importChannels,
    mergeSortedVideos: mergeSortedVideos,
  };

  function boot() {
    const hasSubscribeButtons = initSubscribeButtons() > 0;
    if (document.getElementById("subscriptions-page")) {
      initSubscriptionsPage();
    } else {
      bindImportExportControls();
    }
    if (hasSubscribeButtons) {
      window.addEventListener("storage", function (e) {
        if (e.key === STORAGE_KEY) {
          syncAllSubscribeButtons();
        }
      });
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();

/* @license-end */
