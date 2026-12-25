/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

"use strict";

(function () {
  const STORAGE_KEY = "miku_watch_queue_v1";
  const MAX_ITEMS = 50;
  const SVG_NS = "http://www.w3.org/2000/svg";
  const listeners = new Set();
  const UNDO_SNACKBAR_MS = 6000;
  let clearedSnapshot = null;
  let cachedItems = null;
  let cachedIds = null;
  let globalPopoverOpen = false;

  function t(msgid, vars) {
    if (window.I18n && typeof window.I18n.t === "function") {
      return window.I18n.t(msgid, vars);
    }
    let out = String(msgid);
    if (vars) {
      Object.keys(vars).forEach(function (k) {
        out = out
          .split("%(" + k + ")s")
          .join(String(vars[k]))
          .split("{" + k + "}")
          .join(String(vars[k]));
      });
    }
    return out;
  }

  function showSnackbar(msg, opts) {
    if (window.helpers && typeof window.helpers.showSnackbar === "function") {
      return window.helpers.showSnackbar(msg, opts);
    }
    const level = opts && opts.tone === "error" ? "assertive" : "polite";
    window.helpers?.announce?.(msg, level);
    return null;
  }

  function formatClearedMessage(count) {
    if (window.I18n && typeof window.I18n.n === "function") {
      return window.I18n.n(
        "Cleared %(count)s video from queue",
        "Cleared %(count)s videos from queue",
        count,
        { count: count }
      );
    }
    return count === 1
      ? t("Cleared %(count)s video from queue", { count: count })
      : t("Cleared %(count)s videos from queue", { count: count });
  }

  function sanitizeText(value, maxLen) {
    return window.helpers.sanitizeText(value, maxLen || 200);
  }

  function sanitizePic(raw) {
    const s = sanitizeText(raw, 500);
    return s.startsWith("/proxy/pic/") ? s : "";
  }

  function normalizeBvid(raw) {
    return window.helpers.normalizeMediaId(raw);
  }

  function normalizeItem(raw) {
    if (!raw || typeof raw !== "object") return null;
    const bvid = normalizeBvid(raw.bvid);
    if (!bvid) return null;
    return {
      bvid: bvid,
      title: sanitizeText(raw.title || bvid, 200) || bvid,
      author: sanitizeText(raw.author || "", 100),
      duration: sanitizeText(raw.duration || "", 24),
      pic: sanitizePic(raw.pic),
    };
  }

  function dedupeItems(list) {
    if (!Array.isArray(list)) return [];
    const seen = new Set();
    const out = [];
    for (let i = 0; i < list.length && out.length < MAX_ITEMS; i++) {
      const item = normalizeItem(list[i]);
      if (!item || seen.has(item.bvid)) continue;
      seen.add(item.bvid);
      out.push(item);
    }
    return out;
  }

  function setCache(items) {
    cachedItems = items;
    cachedIds = new Set(items.map((item) => item.bvid));
  }

  function invalidateCache() {
    cachedItems = null;
    cachedIds = null;
  }

  function readCache() {
    if (cachedItems !== null) return cachedItems;
    let items = [];
    try {
      const raw = window.localStorage.getItem(STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) items = dedupeItems(parsed);
        else if (parsed && Array.isArray(parsed.items)) items = dedupeItems(parsed.items);
      }
    } catch {}
    setCache(items);
    return cachedItems;
  }

  function load() {
    return readCache().slice();
  }

  function notify(items) {
    listeners.forEach(function (fn) {
      try {
        fn(items);
      } catch {}
    });
  }

  function save(items) {
    const clean = dedupeItems(items);
    setCache(clean);
    try {
      window.localStorage.setItem(
        STORAGE_KEY,
        JSON.stringify({
          version: 1,
          items: clean,
        })
      );
    } catch {}
    syncButtons(clean);
    renderSidebar(clean);
    notify(clean);
    return clean.slice();
  }

  function has(bvid) {
    const id = normalizeBvid(bvid);
    if (!id) return false;
    readCache();
    return cachedIds.has(id);
  }

  function add(raw) {
    const item = normalizeItem(raw);
    const list = readCache();
    if (!item) return { added: false, reason: "invalid", items: list.slice() };
    if (cachedIds.has(item.bvid)) {
      return { added: false, reason: "duplicate", items: list.slice() };
    }
    if (list.length >= MAX_ITEMS) {
      return { added: false, reason: "full", items: list.slice() };
    }
    clearedSnapshot = null;
    return { added: true, reason: "ok", items: save(list.concat([item])) };
  }

  function remove(bvid) {
    const id = normalizeBvid(bvid);
    if (!id) return load();
    const list = readCache().filter(function (item) {
      return item.bvid !== id;
    });
    return save(list);
  }

  function move(bvid, delta) {
    const id = normalizeBvid(bvid);
    if (!id || !Number.isInteger(delta) || delta === 0) return load();
    const list = readCache();
    const idx = list.findIndex((item) => item.bvid === id);
    if (idx < 0) return list.slice();
    const nextIdx = idx + delta;
    if (nextIdx < 0 || nextIdx >= list.length) return list.slice();
    const next = list.slice();
    const moved = next.splice(idx, 1)[0];
    next.splice(nextIdx, 0, moved);
    return save(next);
  }

  function clear() {
    return save([]);
  }

  function peekNext(excludeBvid) {
    const exclude = normalizeBvid(excludeBvid);
    const list = readCache();
    for (let i = 0; i < list.length; i++) {
      if (!exclude || list[i].bvid !== exclude) return list[i];
    }
    return null;
  }

  function consume(bvid) {
    return remove(bvid);
  }

  function resolveWatchUrl(bvid, opts) {
    return window.helpers.buildWatchUrl(bvid, {
      isAudio: Boolean(opts && opts.isAudio),
      ato: Boolean(opts && opts.ato),
      invalidFallback: "/",
    });
  }

  function createSvgIcon(pathD, sizeClass) {
    const svg = document.createElementNS(SVG_NS, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", sizeClass || "size-4");
    pathD.forEach(function (d) {
      const p = document.createElementNS(SVG_NS, "path");
      p.setAttribute("d", d);
      svg.appendChild(p);
    });
    return svg;
  }

  function syncButtons(items) {
    if (typeof document === "undefined" || typeof document.querySelectorAll !== "function") return;
    const list = Array.isArray(items) ? items : load();
    const queued = new Set(list.map((x) => x.bvid));
    const addLabel = t("Add to queue");
    const removeLabel = t("Remove from queue");

    document.querySelectorAll("[data-queue-add]").forEach(function (btn) {
      const bvid = normalizeBvid(btn.dataset.bvid);
      const inQueue = Boolean(bvid && queued.has(bvid));
      btn.setAttribute("aria-pressed", inQueue ? "true" : "false");
      btn.setAttribute("aria-label", inQueue ? removeLabel : addLabel);
      btn.setAttribute("title", inQueue ? removeLabel : addLabel);
      btn.classList.toggle("text-primary", inQueue);
      btn.classList.toggle("bg-primary/10", inQueue);
      const iconAdd = btn.querySelector("[data-queue-icon-add]");
      const iconAdded = btn.querySelector("[data-queue-icon-added]");
      if (iconAdd) iconAdd.classList.toggle("hidden", inQueue);
      if (iconAdded) iconAdded.classList.toggle("hidden", !inQueue);
    });
  }

  function renderQueueList(listEl, list, emptyPaddingClass) {
    if (!listEl) return;
    listEl.textContent = "";
    if (list.length === 0) {
      const empty = document.createElement("p");
      empty.className =
        "text-xs text-on-surface-variant/80 " + (emptyPaddingClass || "py-3") + " text-center";
      empty.textContent = t("Queue is empty");
      listEl.appendChild(empty);
      return;
    }

    const isAudio = Boolean(window.is_audio && !window.is_progressive_audio);
    const nextLabel = t("Next");
    const moveUpLabel = t("Move up");
    const moveDownLabel = t("Move down");
    const removeLabel = t("Remove from queue");

    const frag = document.createDocumentFragment();
    list.forEach(function (item, idx) {
      const row = document.createElement("div");
      row.dataset.queueItem = item.bvid;
      row.className =
        idx === 0
          ? "flex items-center gap-2.5 p-2 rounded-2xl bg-surface-container-low border border-primary/40 transition-colors"
          : "flex items-center gap-2.5 p-2 rounded-2xl bg-surface-container-low/70 hover:bg-surface-container-high border border-transparent transition-colors";

      const link = document.createElement("a");
      link.href = resolveWatchUrl(item.bvid, { isAudio: isAudio, ato: true });
      link.dataset.queuePlayLink = item.bvid;
      link.className = "flex items-center gap-2.5 flex-1 min-w-0 group";

      const thumbWrap = document.createElement("div");
      thumbWrap.className =
        "relative w-24 aspect-video rounded-lg overflow-hidden shrink-0 bg-surface-container-high";
      if (item.pic) {
        const img = document.createElement("img");
        img.loading = "lazy";
        img.src = item.pic;
        img.alt = "";
        img.className = "w-full h-full object-cover";
        thumbWrap.appendChild(img);
      }
      if (item.duration) {
        const dur = document.createElement("span");
        dur.className =
          "absolute bottom-1 right-1 px-1 py-0.5 rounded bg-black/80 text-white text-[10px] font-medium leading-none";
        dur.textContent = item.duration;
        thumbWrap.appendChild(dur);
      }
      link.appendChild(thumbWrap);

      const meta = document.createElement("div");
      meta.className = "flex-1 min-w-0 flex flex-col gap-0.5";
      if (idx === 0) {
        const badge = document.createElement("span");
        badge.className = "text-[11px] font-semibold text-primary leading-tight";
        badge.textContent = nextLabel;
        meta.appendChild(badge);
      }
      const titleEl = document.createElement("p");
      titleEl.className =
        "text-xs font-semibold text-on-surface line-clamp-2 leading-snug group-hover:text-primary transition-colors";
      titleEl.title = item.title;
      titleEl.textContent = item.title;
      meta.appendChild(titleEl);
      if (item.author) {
        const authorEl = document.createElement("span");
        authorEl.className = "text-[11px] text-on-surface-variant truncate";
        authorEl.textContent = item.author;
        meta.appendChild(authorEl);
      }
      link.appendChild(meta);
      row.appendChild(link);

      const reorderCol = document.createElement("div");
      reorderCol.className = "flex flex-col items-center gap-0.5 shrink-0";

      const upBtn = document.createElement("button");
      upBtn.type = "button";
      upBtn.dataset.queueMoveUp = item.bvid;
      upBtn.setAttribute("aria-label", moveUpLabel);
      upBtn.title = moveUpLabel;
      upBtn.disabled = idx === 0;
      upBtn.className =
        "p-1 rounded-full text-on-surface-variant hover:text-primary hover:bg-surface-container-high disabled:opacity-30 disabled:cursor-not-allowed transition-colors";
      upBtn.appendChild(createSvgIcon(["M18 15l-6-6-6 6"], "size-3.5"));

      const downBtn = document.createElement("button");
      downBtn.type = "button";
      downBtn.dataset.queueMoveDown = item.bvid;
      downBtn.setAttribute("aria-label", moveDownLabel);
      downBtn.title = moveDownLabel;
      downBtn.disabled = idx === list.length - 1;
      downBtn.className =
        "p-1 rounded-full text-on-surface-variant hover:text-primary hover:bg-surface-container-high disabled:opacity-30 disabled:cursor-not-allowed transition-colors";
      downBtn.appendChild(createSvgIcon(["M6 9l6 6 6-6"], "size-3.5"));

      reorderCol.appendChild(upBtn);
      reorderCol.appendChild(downBtn);
      row.appendChild(reorderCol);

      const removeBtn = document.createElement("button");
      removeBtn.type = "button";
      removeBtn.dataset.queueRemove = item.bvid;
      removeBtn.setAttribute("aria-label", removeLabel);
      removeBtn.title = removeLabel;
      removeBtn.className =
        "p-1.5 rounded-full text-on-surface-variant hover:text-red-500 hover:bg-surface-container-high shrink-0 transition-colors";
      removeBtn.appendChild(createSvgIcon(["M18 6L6 18", "M6 6l12 12"], "size-3.5"));
      row.appendChild(removeBtn);

      frag.appendChild(row);
    });

    listEl.appendChild(frag);
  }

  function syncBadges(items) {
    if (typeof document === "undefined") return;
    const list = Array.isArray(items) ? items : load();
    const count = list.length;
    const label = count > 0 ? t("Watch Queue (%(count)s)", { count: count }) : t("Watch Queue");

    if (typeof document.querySelectorAll === "function") {
      document.querySelectorAll("[data-queue-badge]").forEach(function (badge) {
        badge.textContent = String(count);
        if (badge.classList) badge.classList.toggle("hidden", count === 0);
      });
    }

    const desktopBtn = document.getElementById("desktop-queue-btn");
    if (desktopBtn) {
      desktopBtn.setAttribute("aria-label", label);
      desktopBtn.setAttribute("title", label);
      if (desktopBtn.classList) {
        desktopBtn.classList.toggle("text-primary", count > 0);
        desktopBtn.classList.toggle("bg-secondary-container/50", count > 0);
      }
    }

    const mobileBtn = document.getElementById("mobile-queue-btn");
    if (mobileBtn) {
      mobileBtn.setAttribute("aria-label", label);
    }
  }

  function isGlobalPopoverOpen() {
    if (globalPopoverOpen) return true;
    const popover =
      typeof document !== "undefined" && typeof document.getElementById === "function"
        ? document.getElementById("global-queue-popover")
        : null;
    if (popover && typeof popover.matches === "function") {
      try {
        return popover.matches(":popover-open");
      } catch {
        return false;
      }
    }
    return false;
  }

  function renderSidebar(items) {
    if (typeof document === "undefined") return;
    const list = Array.isArray(items) ? items : load();
    const hasItems = list.length > 0;
    const isFull = list.length >= MAX_ITEMS;
    const countText = isFull ? list.length + " / " + MAX_ITEMS : String(list.length);

    syncBadges(list);

    const cardEl = document.getElementById("watch-queue-card");
    const listEl = document.getElementById("watch-queue-list");
    const countEl = document.getElementById("watch-queue-count");
    const clearBtn = document.getElementById("watch-queue-clear");

    if (cardEl && cardEl.classList) {
      cardEl.classList.toggle("hidden", !hasItems);
    }
    if (countEl) {
      countEl.textContent = countText;
      if (countEl.classList && typeof countEl.classList.toggle === "function") {
        countEl.classList.toggle("text-error", isFull);
      }
    }
    if (clearBtn) {
      if (clearBtn.classList) clearBtn.classList.toggle("hidden", !hasItems);
      clearBtn.disabled = !hasItems;
    }
    if (listEl) {
      renderQueueList(listEl, list, "py-3");
    }

    const globalListEl = document.getElementById("global-queue-list");
    const globalCountEl = document.getElementById("global-queue-count");
    const globalClearBtn = document.getElementById("global-queue-clear");
    const globalPlayBtn = document.getElementById("global-queue-play");

    if (globalCountEl) {
      globalCountEl.textContent = countText;
      if (globalCountEl.classList && typeof globalCountEl.classList.toggle === "function") {
        globalCountEl.classList.toggle("text-error", isFull);
      }
    }
    if (globalClearBtn) {
      if (globalClearBtn.classList) globalClearBtn.classList.toggle("hidden", !hasItems);
      globalClearBtn.disabled = !hasItems;
    }
    if (globalPlayBtn) {
      if (globalPlayBtn.classList) globalPlayBtn.classList.toggle("hidden", !hasItems);
      globalPlayBtn.disabled = !hasItems;
    }
    if (globalListEl && isGlobalPopoverOpen()) {
      renderQueueList(globalListEl, list, "py-6");
    }
  }

  function restoreReorderFocus(container, bvid, direction) {
    if (!container || typeof container.querySelector !== "function") return;
    const primaryAttr = direction < 0 ? "data-queue-move-up" : "data-queue-move-down";
    const fallbackAttr = direction < 0 ? "data-queue-move-down" : "data-queue-move-up";
    const primary = container.querySelector("[" + primaryAttr + '="' + bvid + '"]');
    if (primary && !primary.disabled && typeof primary.focus === "function") {
      primary.focus();
      return;
    }
    const fallback = container.querySelector("[" + fallbackAttr + '="' + bvid + '"]');
    if (fallback && !fallback.disabled && typeof fallback.focus === "function") {
      fallback.focus();
    }
  }

  function handleDocumentClick(e) {
    const target = e.target;
    if (!target || typeof target.closest !== "function") return;

    const addBtn = target.closest("[data-queue-add]");
    if (addBtn) {
      e.preventDefault();
      e.stopPropagation();
      const bvid = normalizeBvid(addBtn.dataset.bvid);
      if (!bvid) return;
      if (has(bvid)) {
        remove(bvid);
        window.helpers?.announce?.(t("Removed from queue"), "polite");
      } else {
        const res = add({
          bvid: bvid,
          title: addBtn.dataset.title || bvid,
          author: addBtn.dataset.author || "",
          duration: addBtn.dataset.duration || "",
          pic: addBtn.dataset.pic || "",
        });
        if (res.added) {
          window.helpers?.announce?.(t("Added to queue"), "polite");
        } else if (res.reason === "full") {
          const fullMsg = t("Watch queue is full (%(max)s/%(max)s)", { max: MAX_ITEMS });
          showSnackbar(fullMsg, { tone: "error", duration: 4000 });
        }
      }
      return;
    }

    const upBtn = target.closest("[data-queue-move-up]");
    if (upBtn) {
      e.preventDefault();
      const bvid = upBtn.dataset.queueMoveUp;
      const container = upBtn.closest("#watch-queue-list, #global-queue-list");
      move(bvid, -1);
      window.helpers?.announce?.(t("Moved up in queue"), "polite");
      restoreReorderFocus(container, bvid, -1);
      return;
    }

    const downBtn = target.closest("[data-queue-move-down]");
    if (downBtn) {
      e.preventDefault();
      const bvid = downBtn.dataset.queueMoveDown;
      const container = downBtn.closest("#watch-queue-list, #global-queue-list");
      move(bvid, 1);
      window.helpers?.announce?.(t("Moved down in queue"), "polite");
      restoreReorderFocus(container, bvid, 1);
      return;
    }

    const removeBtn = target.closest("[data-queue-remove]");
    if (removeBtn) {
      e.preventDefault();
      remove(removeBtn.dataset.queueRemove);
      window.helpers?.announce?.(t("Removed from queue"), "polite");
      return;
    }

    const clearBtn = target.closest("#watch-queue-clear, #global-queue-clear");
    if (clearBtn) {
      e.preventDefault();
      const previousItems = load();
      if (!previousItems.length) return;
      clearedSnapshot = previousItems.slice();
      clear();
      const clearedMsg = formatClearedMessage(previousItems.length);
      const undoLabel = t("Undo");
      const restoredMsg = t("Queue restored");
      showSnackbar(clearedMsg, {
        duration: UNDO_SNACKBAR_MS,
        actionLabel: undoLabel,
        onAction: function () {
          if (!clearedSnapshot || !clearedSnapshot.length) return;
          const itemsToRestore = clearedSnapshot.slice();
          clearedSnapshot = null;
          save(itemsToRestore);
          window.helpers?.announce?.(restoredMsg, "polite");
        },
        onExpire: function () {
          clearedSnapshot = null;
        },
      });
      return;
    }

    const playBtn = target.closest("#global-queue-play");
    if (playBtn) {
      e.preventDefault();
      const first = peekNext();
      if (!first) return;
      const isAudio = Boolean(window.is_audio && !window.is_progressive_audio);
      const url = resolveWatchUrl(first.bvid, { isAudio: isAudio, ato: true });
      consume(first.bvid);
      window.helpers?.announce?.(t("Playing queue"), "polite");
      const popover = document.getElementById("global-queue-popover");
      if (popover && typeof popover.hidePopover === "function") {
        try {
          popover.hidePopover();
        } catch {}
      }
      if (window.location) {
        if (typeof window.location.assign === "function") {
          window.location.assign(url);
        } else {
          window.location.href = url;
        }
      }
      return;
    }

    const playLink = target.closest("[data-queue-play-link]");
    if (playLink) {
      consume(playLink.dataset.queuePlayLink);
    }
  }

  function init() {
    const popover = document.getElementById("global-queue-popover");
    if (popover && typeof popover.addEventListener === "function") {
      popover.addEventListener("toggle", function (e) {
        const isOpen = Boolean(e && e.newState === "open");
        globalPopoverOpen = isOpen;
        if (isOpen) {
          const latest = load();
          renderSidebar(latest);
          if (latest.length > 0) {
            window.helpers?.announce?.(
              t("Watch Queue (%(count)s)", { count: latest.length }),
              "polite"
            );
          } else {
            window.helpers?.announce?.(t("Queue is empty"), "polite");
          }
        }
      });
    }
    const items = load();
    if (
      items.length === 0 &&
      (typeof document.querySelector !== "function" || !document.querySelector("[data-queue-add]"))
    ) {
      return;
    }
    syncButtons(items);
    renderSidebar(items);
  }

  window.MikuWatchQueue = {
    STORAGE_KEY: STORAGE_KEY,
    MAX_ITEMS: MAX_ITEMS,
    load: load,
    save: save,
    has: has,
    add: add,
    remove: remove,
    move: move,
    clear: clear,
    peekNext: peekNext,
    consume: consume,
    buildWatchUrl: resolveWatchUrl,
    syncButtons: syncButtons,
    renderSidebar: renderSidebar,
    subscribe: function (fn) {
      if (typeof fn !== "function") return function () {};
      listeners.add(fn);
      return function () {
        listeners.delete(fn);
      };
    },
  };

  if (typeof document !== "undefined") {
    document.addEventListener("click", handleDocumentClick);
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", init);
    } else {
      init();
    }
  }

  if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
    window.addEventListener("storage", function (e) {
      if (e && e.storageArea && e.storageArea !== window.localStorage) {
        return;
      }
      if (!e || e.key === null || e.key === STORAGE_KEY) {
        clearedSnapshot = null;
        invalidateCache();
        const items = load();
        syncButtons(items);
        renderSidebar(items);
        notify(items);
      }
    });
  }
})();

/* @license-end */
