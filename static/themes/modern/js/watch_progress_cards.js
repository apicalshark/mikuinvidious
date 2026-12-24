/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  "use strict";

  const t = (msg, params) =>
    typeof I18n !== "undefined" && I18n && typeof I18n.t === "function" ? I18n.t(msg, params) : msg;

  function applyCardProgress(container, entry, historyApi) {
    if (!container || !entry || container.querySelector("[data-watch-progress]")) {
      return;
    }

    const isCompleted = Boolean(entry.completed);
    const position = Number(entry.position) || 0;
    if (!isCompleted && position < historyApi.MIN_RESUME_SECONDS) {
      return;
    }

    const isCompact = container.getAttribute("data-watch-compact") === "1";
    const pct = isCompleted ? 100 : Math.min(100, Math.max(0, Number(entry.progress) || 0));
    const watchedLabel = t("Watched");
    const resumeLabel = t("Resume at %(time)s", {
      time: historyApi.formatDuration(position),
    });
    const ariaLabel = isCompleted ? watchedLabel : resumeLabel;

    if (isCompleted) {
      const dimOverlay = document.createElement("div");
      dimOverlay.setAttribute("data-watch-dim", "1");
      dimOverlay.setAttribute("aria-hidden", "true");
      dimOverlay.className =
        "absolute inset-0 bg-black/30 group-hover:bg-black/15 transition-colors duration-300 pointer-events-none";

      const thumbImg = container.querySelector("img");
      if (
        thumbImg &&
        thumbImg.parentNode === container &&
        typeof container.insertBefore === "function"
      ) {
        container.insertBefore(dimOverlay, thumbImg.nextSibling);
      } else {
        container.appendChild(dimOverlay);
      }

      const badge = document.createElement("span");
      badge.setAttribute("data-watch-badge", "1");
      badge.setAttribute("aria-hidden", "true");
      badge.className = isCompact
        ? "absolute top-1.5 left-1.5 z-10 inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-full bg-black/80 text-white text-[10px] font-semibold leading-tight shadow-xs pointer-events-none"
        : "absolute top-2 left-2 z-10 inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-black/80 text-white text-[11px] font-semibold leading-tight shadow-xs pointer-events-none";

      const checkIcon = document.createElement("i");
      checkIcon.className = isCompact
        ? "icon ion-md-checkmark text-[10px] text-[var(--player-primary,var(--md-sys-color-primary,#ff97b5))]"
        : "icon ion-md-checkmark text-xs text-[var(--player-primary,var(--md-sys-color-primary,#ff97b5))]";
      checkIcon.setAttribute("aria-hidden", "true");

      const badgeText = document.createElement("span");
      badgeText.textContent = watchedLabel;

      badge.appendChild(checkIcon);
      badge.appendChild(badgeText);
      container.appendChild(badge);
    }

    const track = document.createElement("div");
    track.setAttribute("data-watch-progress", "1");
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", "100");
    track.setAttribute("aria-valuenow", String(pct));
    track.setAttribute("aria-label", ariaLabel);
    track.className = isCompact
      ? "absolute bottom-0 left-0 right-0 z-10 h-[3px] bg-black/60 pointer-events-none"
      : "absolute bottom-0 left-0 right-0 z-10 h-1 bg-black/60 pointer-events-none";

    const fill = document.createElement("div");
    fill.setAttribute("data-watch-progress-fill", "1");
    fill.className =
      "h-full min-w-[2px] bg-[var(--player-primary,var(--md-sys-color-primary,#ff97b5))]";
    fill.style.width = `${pct}%`;

    track.appendChild(fill);
    container.appendChild(track);
  }

  async function hydrateWatchProgressCards(root) {
    const H = typeof window !== "undefined" ? window.MikuWatchHistory : null;
    if (!H || typeof H.isEnabled !== "function" || !H.isEnabled()) {
      return 0;
    }
    const hasKeyApi = typeof H.getEntriesByKeys === "function" && typeof H.makeKey === "function";
    if (!hasKeyApi && typeof H.getEntriesByVids !== "function") {
      return 0;
    }

    const scope = root || (typeof document !== "undefined" ? document : null);
    if (!scope || typeof scope.querySelectorAll !== "function") {
      return 0;
    }

    const containers = Array.from(scope.querySelectorAll("[data-watch-vid]"));
    if (containers.length === 0) {
      return 0;
    }

    const useKeyLookup =
      hasKeyApi && containers.some((el) => el.getAttribute("data-watch-idx") !== null);

    let entriesMap;
    if (useKeyLookup) {
      const pairs = [];
      for (const el of containers) {
        const vid = (el.getAttribute("data-watch-vid") || "").trim();
        if (!vid) continue;
        const rawIdx = el.getAttribute("data-watch-idx");
        const idx = rawIdx !== null && rawIdx !== "" ? Number(rawIdx) || 0 : 0;
        pairs.push({ vid, idx });
      }
      if (pairs.length === 0) return 0;
      try {
        entriesMap = await H.getEntriesByKeys(pairs);
      } catch {
        return 0;
      }
    } else {
      const vids = [];
      for (const el of containers) {
        const vid = (el.getAttribute("data-watch-vid") || "").trim();
        if (vid) {
          vids.push(vid);
        }
      }
      if (vids.length === 0) {
        return 0;
      }
      try {
        entriesMap = await H.getEntriesByVids(vids);
      } catch {
        return 0;
      }
    }
    if (!entriesMap || typeof entriesMap.get !== "function" || entriesMap.size === 0) {
      return 0;
    }

    let hydrated = 0;
    for (const el of containers) {
      const vid = (el.getAttribute("data-watch-vid") || "").trim();
      if (!vid) continue;
      let entry;
      if (useKeyLookup) {
        const rawIdx = el.getAttribute("data-watch-idx");
        const idx = rawIdx !== null && rawIdx !== "" ? Number(rawIdx) || 0 : 0;
        entry = entriesMap.get(H.makeKey(vid, idx));
      } else {
        entry = entriesMap.get(vid);
      }
      if (!entry) continue;
      if (!el.querySelector("[data-watch-progress]")) {
        applyCardProgress(el, entry, H);
        if (el.querySelector("[data-watch-progress]")) {
          hydrated += 1;
        }
      }
    }
    return hydrated;
  }

  if (typeof window !== "undefined") {
    window.MikuWatchProgressCards = {
      hydrate: hydrateWatchProgressCards,
    };
  }

  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", () => {
        hydrateWatchProgressCards();
      });
    } else {
      hydrateWatchProgressCards();
    }
  }
})();

/* @license-end */
