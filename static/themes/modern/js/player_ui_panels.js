/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  const SEARCH_DEBOUNCE_MS = 130;
  const DANMAKU_ROW_HEIGHT = 32;
  const DANMAKU_ROW_GAP = 4;
  const DANMAKU_ROW_STRIDE = DANMAKU_ROW_HEIGHT + DANMAKU_ROW_GAP;
  const TRANSCRIPT_ROW_HEIGHT = 40;
  const TRANSCRIPT_ROW_GAP = 4;
  const TRANSCRIPT_OVERSCAN = 8;

  function readTogglePressed(btn, fallback = true) {
    if (!btn || typeof btn.getAttribute !== "function") return fallback;
    const attr = btn.getAttribute("aria-pressed");
    if (attr === null || attr === undefined) return fallback;
    return attr === "true";
  }

  function syncToggleButtonState(btn, active) {
    if (!btn) return;
    btn.setAttribute("aria-pressed", active ? "true" : "false");
    btn.classList.toggle("bg-primary/15", active);
    btn.classList.toggle("text-primary", active);
    btn.classList.toggle("bg-surface-container-high", !active);
    btn.classList.toggle("text-on-surface-variant", !active);
  }

  function createTranscriptController(ctx) {
    const {
      video,
      signal,
      subtitleEntries,
      getPrimaryCaptionTrack,
      getOriginalCueTiming,
      stripCueFormatting,
      canSeek,
      updateScrubberVisual,
      isMobileSheetOpen,
      getMobileSheetMode,
      closeMobileSheet,
      isFullscreen,
      openDrawer,
      isDrawerTranscriptActive,
      mobileTranscriptSection,
      mobileTranscriptPanel,
    } = ctx;

    let cachedEls = null;
    let transcriptSelectedTrack = getPrimaryCaptionTrack() || subtitleEntries[0]?.track || null;
    let transcriptCuesCache = [];
    let transcriptActiveCueIndex = -1;
    let lastCueArrayIdx = -1;
    let transcriptExpanded = false;
    let transcriptAutoscrollActive = true;
    let desktopDirty = true;
    let mobileDirty = true;
    let desktopSearchTimer = null;
    let mobileSearchTimer = null;
    let mobileDomReady = false;
    let mobileListEl = null;
    let mobileSearchEl = null;
    let initialized = false;
    const delegatedLists = new WeakSet();
    const scrollBoundLists = new WeakSet();
    const boundMobileSearchInputs = new WeakSet();

    function createViewState(isDesktop) {
      return {
        isDesktop,
        container: null,
        spacer: null,
        itemsEl: null,
        filtered: [],
        heights: new Float64Array(0),
        offsets: new Float64Array(1),
        datasetVersion: 0,
        lastRenderedVersion: -1,
        lastRenderedStart: -1,
        lastRenderedEnd: -1,
        lastSpacerHeight: -1,
        lastContainerWidth: 0,
        rafId: null,
        btnMap: new Map(),
        activeBtn: null,
        rowResizeObserver: null,
        containerResizeObserver: null,
        observedBtns: new Set(),
      };
    }

    const desktopState = createViewState(true);
    const mobileState = createViewState(false);

    function cancelPendingViewRender(state) {
      if (state.rafId !== null) {
        if (typeof cancelAnimationFrame === "function") {
          cancelAnimationFrame(state.rafId);
        }
        state.rafId = null;
      }
    }

    function initViewHeights(state, count) {
      const heights = new Float64Array(count);
      const offsets = new Float64Array(count + 1);
      let acc = 0;
      for (let i = 0; i < count; i++) {
        heights[i] = TRANSCRIPT_ROW_HEIGHT;
        acc += TRANSCRIPT_ROW_HEIGHT;
        offsets[i + 1] = acc;
      }
      state.heights = heights;
      state.offsets = offsets;
      state.lastSpacerHeight = -1;
    }

    function recomputeOffsetsFrom(state, fromIdx) {
      const total = state.heights.length;
      let acc = fromIdx > 0 ? state.offsets[fromIdx] : 0;
      for (let i = fromIdx; i < total; i++) {
        acc += state.heights[i];
        state.offsets[i + 1] = acc;
      }
    }

    function findOffsetIndex(offsets, total, y) {
      if (total <= 0 || y <= 0) return 0;
      if (y >= offsets[total]) return total;
      let lo = 0;
      let hi = total - 1;
      while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (offsets[mid + 1] > y) {
          hi = mid;
        } else {
          lo = mid + 1;
        }
      }
      return lo;
    }

    function disconnectViewObservers(state) {
      if (state.rowResizeObserver) {
        state.rowResizeObserver.disconnect();
        state.rowResizeObserver = null;
      }
      if (state.containerResizeObserver) {
        state.containerResizeObserver.disconnect();
        state.containerResizeObserver = null;
      }
      state.observedBtns.clear();
    }

    function invalidateViewHeights(state) {
      if (!state.filtered.length) return;
      initViewHeights(state, state.filtered.length);
      state.lastContainerWidth = state.container?.clientWidth || 0;
      state.lastRenderedStart = -1;
      state.lastRenderedEnd = -1;
    }

    function applyMeasuredHeights(state, updates) {
      const total = state.heights.length;
      if (!total || !updates.length) return false;
      const curScrollTop = state.container ? state.container.scrollTop || 0 : 0;
      const anchorIdx = curScrollTop > 0 ? findOffsetIndex(state.offsets, total, curScrollTop) : 0;
      let minChanged = total;
      let scrollDelta = 0;

      for (let i = 0; i < updates.length; i++) {
        const pos = updates[i][0];
        const measuredH = updates[i][1];
        if (pos < 0 || pos >= total || !(measuredH > 0)) continue;
        const nextH = measuredH + (pos < total - 1 ? TRANSCRIPT_ROW_GAP : 0);
        const prevH = state.heights[pos];
        if (Math.abs(nextH - prevH) < 0.5) continue;
        state.heights[pos] = nextH;
        if (pos < minChanged) minChanged = pos;
        if (curScrollTop > 0 && pos < anchorIdx) {
          scrollDelta += nextH - prevH;
        }
      }

      if (minChanged >= total) return false;
      recomputeOffsetsFrom(state, minChanged);
      const totalH = state.offsets[total];
      if (state.spacer && totalH !== state.lastSpacerHeight) {
        state.spacer.style.height = totalH + "px";
        state.lastSpacerHeight = totalH;
      }
      if (state.itemsEl && state.lastRenderedStart >= 0 && state.lastRenderedStart <= total) {
        state.itemsEl.style.transform = `translateY(${state.offsets[state.lastRenderedStart]}px)`;
      }
      if (scrollDelta !== 0 && state.container) {
        state.container.scrollTop = Math.max(0, curScrollTop + scrollDelta);
      }
      return true;
    }

    function ensureResizeObservers(state) {
      if (typeof ResizeObserver !== "function") return;
      if (!state.rowResizeObserver) {
        state.rowResizeObserver = new ResizeObserver((entries) => {
          if (!state.container || !state.filtered.length) return;
          const updates = [];
          for (let i = 0; i < entries.length; i++) {
            const entry = entries[i];
            const el = entry.target;
            const pos = Number(el?.dataset?.filteredPos);
            if (!Number.isInteger(pos) || pos < 0 || pos >= state.filtered.length) continue;
            const h =
              (entry.borderBoxSize && entry.borderBoxSize[0]?.blockSize) ||
              el.offsetHeight ||
              entry.contentRect?.height ||
              0;
            if (h > 0) updates.push([pos, h]);
          }
          if (updates.length && applyMeasuredHeights(state, updates)) {
            scheduleVirtualRender(state);
          }
        });
      }
      if (!state.containerResizeObserver && state.container) {
        state.containerResizeObserver = new ResizeObserver(() => {
          if (!state.container || !state.filtered.length) return;
          const nextW = state.container.clientWidth || 0;
          if (nextW > 0 && state.lastContainerWidth > 0 && nextW !== state.lastContainerWidth) {
            invalidateViewHeights(state);
            scheduleVirtualRender(state);
          } else if (nextW > 0) {
            state.lastContainerWidth = nextW;
          }
        });
        state.containerResizeObserver.observe(state.container);
      }
    }

    function getElements() {
      if (cachedEls && cachedEls.card) return cachedEls;
      const card = document.getElementById("transcript-card");
      if (!card) return null;
      cachedEls = {
        card,
        toggle: document.getElementById("transcript-toggle"),
        chevron: document.getElementById("transcript-chevron"),
        body: document.getElementById("transcript-body"),
        langDropdown: document.getElementById("transcript-lang-dropdown"),
        search: document.getElementById("transcript-search"),
        matchCount: document.getElementById("transcript-match-count"),
        autoscroll: document.getElementById("transcript-autoscroll"),
        list: document.getElementById("transcript-list"),
      };
      return cachedEls;
    }

    function isDesktopVisible() {
      const els = getElements();
      if (!els || !els.list) return false;
      if (transcriptExpanded) return true;
      if (typeof isDrawerTranscriptActive === "function" && isDrawerTranscriptActive()) return true;
      return false;
    }

    function isMobileVisible() {
      if (!mobileListEl || !mobileTranscriptPanel) return false;
      if (!isMobileSheetOpen() || getMobileSheetMode() !== "captions") return false;
      return !mobileTranscriptPanel.classList.contains("hidden");
    }

    function buildCueItems(track) {
      if (!track || !track.cues) return [];
      const cues = Array.from(track.cues);
      const formatDuration =
        window.helpers && typeof window.helpers.formatDuration === "function"
          ? window.helpers.formatDuration
          : null;
      const items = [];
      for (let i = 0; i < cues.length; i++) {
        const cue = cues[i];
        const orig = getOriginalCueTiming(cue);
        const text = stripCueFormatting(cue.text);
        if (!text) continue;
        items.push({
          index: i,
          startTime: orig.startTime,
          endTime: orig.endTime,
          formattedTime: formatDuration ? formatDuration(orig.startTime) : "",
          text,
          lower: text.toLowerCase(),
        });
      }
      return items;
    }

    function bindListDelegation(listEl) {
      if (!listEl || delegatedLists.has(listEl)) return;
      delegatedLists.add(listEl);
      listEl.addEventListener(
        "click",
        (e) => {
          const target = e.target;
          const btn =
            target && typeof target.closest === "function"
              ? target.closest("button[data-transcript-cue]")
              : null;
          if (!btn) return;
          e.stopPropagation();
          const startTime = Number(btn.dataset.cueStart);
          if (canSeek() && Number.isFinite(startTime)) {
            video.currentTime = startTime;
            updateScrubberVisual(startTime, video.duration);
          }
          if (isMobileSheetOpen()) closeMobileSheet();
        },
        { signal }
      );
    }

    function bindListScroll(container, state) {
      if (!container || scrollBoundLists.has(container)) return;
      scrollBoundLists.add(container);
      container.addEventListener(
        "scroll",
        () => {
          scheduleVirtualRender(state);
        },
        { passive: true, signal }
      );
    }

    function bindMobileSearchInput(searchInput, listWrap) {
      if (!searchInput || !listWrap || boundMobileSearchInputs.has(searchInput)) return;
      boundMobileSearchInputs.add(searchInput);
      searchInput.addEventListener(
        "input",
        () => {
          if (mobileSearchTimer) clearTimeout(mobileSearchTimer);
          mobileSearchTimer = setTimeout(() => {
            mobileSearchTimer = null;
            if (isMobileVisible()) {
              renderListInto(listWrap, mobileState, transcriptCuesCache, searchInput.value, null);
            } else {
              mobileDirty = true;
            }
          }, SEARCH_DEBOUNCE_MS);
        },
        { signal }
      );
    }

    function setBtnActive(btn, active) {
      if (!btn) return;
      btn.classList.toggle("bg-primary/12", active);
      btn.classList.toggle("font-semibold", active);
      btn.setAttribute("aria-current", active ? "true" : "false");
    }

    function createTranscriptCueButton(item, filteredPos) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.dataset.transcriptCue = String(item.index);
      btn.dataset.cueStart = String(item.startTime);
      btn.dataset.filteredPos = String(filteredPos);
      btn.className =
        "w-full flex items-start gap-2.5 rounded-xl px-2.5 py-1.5 text-left text-xs transition-colors hover:bg-surface-container-high cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-primary/50";
      const ts = document.createElement("span");
      ts.className = "shrink-0 font-mono text-[11px] font-medium text-primary tabular-nums pt-0.5";
      ts.textContent = item.formattedTime;
      const txt = document.createElement("span");
      txt.className = "min-w-0 flex-1 text-on-surface leading-relaxed break-words";
      txt.textContent = item.text;
      btn.appendChild(ts);
      btn.appendChild(txt);
      return btn;
    }

    function ensureVirtualShell(state, container) {
      if (
        state.container === container &&
        state.spacer &&
        state.itemsEl &&
        state.spacer.parentNode === container
      ) {
        ensureResizeObservers(state);
        return;
      }
      disconnectViewObservers(state);
      state.btnMap.clear();
      state.activeBtn = null;
      container.innerHTML = "";
      const spacer = document.createElement("div");
      spacer.dataset.transcriptSpacer = "1";
      spacer.className = "relative w-full shrink-0";
      const itemsEl = document.createElement("div");
      itemsEl.dataset.transcriptItems = "1";
      itemsEl.className = "absolute inset-x-0 top-0 flex flex-col gap-1";
      spacer.appendChild(itemsEl);
      container.appendChild(spacer);
      state.container = container;
      state.spacer = spacer;
      state.itemsEl = itemsEl;
      state.lastSpacerHeight = -1;
      state.lastRenderedVersion = -1;
      state.lastRenderedStart = -1;
      state.lastRenderedEnd = -1;
      state.lastContainerWidth = container.clientWidth || 0;
      ensureResizeObservers(state);
    }

    function renderVirtualWindow(state, overrideScrollTop) {
      const container = state.container;
      if (!container || !state.filtered.length) return;
      ensureVirtualShell(state, container);

      const total = state.filtered.length;
      if (state.heights.length !== total || state.offsets.length !== total + 1) {
        initViewHeights(state, total);
      }

      const curW = container.clientWidth || 0;
      if (curW > 0 && state.lastContainerWidth > 0 && curW !== state.lastContainerWidth) {
        initViewHeights(state, total);
        state.lastRenderedStart = -1;
        state.lastRenderedEnd = -1;
      }
      if (curW > 0) {
        state.lastContainerWidth = curW;
      }

      const scrollTop =
        typeof overrideScrollTop === "number" && Number.isFinite(overrideScrollTop)
          ? Math.max(0, overrideScrollTop)
          : container.scrollTop || 0;
      const viewH = container.clientHeight || (state.isDesktop ? 320 : 208);
      const firstVisible = findOffsetIndex(state.offsets, total, scrollTop);
      const start = Math.max(0, firstVisible - TRANSCRIPT_OVERSCAN);
      let endVisible = findOffsetIndex(state.offsets, total, scrollTop + viewH);
      if (endVisible < total && state.offsets[endVisible] < scrollTop + viewH) {
        endVisible += 1;
      }
      const end = Math.min(total, endVisible + TRANSCRIPT_OVERSCAN);

      const totalH = state.offsets[total];
      if (totalH !== state.lastSpacerHeight) {
        state.spacer.style.height = totalH + "px";
        state.lastSpacerHeight = totalH;
      }

      const datasetChanged = state.datasetVersion !== state.lastRenderedVersion;
      if (!datasetChanged && start === state.lastRenderedStart && end === state.lastRenderedEnd) {
        return;
      }

      state.lastRenderedVersion = state.datasetVersion;
      state.lastRenderedStart = start;
      state.lastRenderedEnd = end;

      state.itemsEl.style.transform = `translateY(${state.offsets[start]}px)`;

      if (datasetChanged) {
        for (const existingBtn of state.btnMap.values()) {
          if (state.rowResizeObserver && state.observedBtns.has(existingBtn)) {
            state.rowResizeObserver.unobserve(existingBtn);
            state.observedBtns.delete(existingBtn);
          }
          if (existingBtn.parentNode === state.itemsEl) {
            state.itemsEl.removeChild(existingBtn);
          }
        }
        state.btnMap.clear();
        state.activeBtn = null;
      } else {
        const keepKeys = new Set();
        for (let i = start; i < end; i++) {
          keepKeys.add(state.filtered[i].index);
        }
        for (const [key, existingBtn] of state.btnMap.entries()) {
          if (!keepKeys.has(key)) {
            if (state.rowResizeObserver && state.observedBtns.has(existingBtn)) {
              state.rowResizeObserver.unobserve(existingBtn);
              state.observedBtns.delete(existingBtn);
            }
            if (existingBtn.parentNode === state.itemsEl) {
              state.itemsEl.removeChild(existingBtn);
            }
            state.btnMap.delete(key);
            if (state.activeBtn === existingBtn) {
              state.activeBtn = null;
            }
          }
        }
      }
      if (state.itemsEl.children && state.itemsEl.children.length > state.btnMap.size) {
        const keepNodes = new Set(state.btnMap.values());
        for (let c = state.itemsEl.children.length - 1; c >= 0; c--) {
          const child = state.itemsEl.children[c];
          if (!keepNodes.has(child)) {
            state.itemsEl.removeChild(child);
          }
        }
      }

      const measuredUpdates = [];
      for (let i = start; i < end; i++) {
        const item = state.filtered[i];
        let btn = state.btnMap.get(item.index);
        if (!btn) {
          btn = createTranscriptCueButton(item, i);
          state.btnMap.set(item.index, btn);
        } else {
          btn.dataset.filteredPos = String(i);
        }
        const isActive = item.index === transcriptActiveCueIndex;
        setBtnActive(btn, isActive);
        if (isActive) {
          state.activeBtn = btn;
        } else if (state.activeBtn === btn) {
          state.activeBtn = null;
        }

        const pos = i - start;
        const currentAtPos = state.itemsEl.children ? state.itemsEl.children[pos] || null : null;
        if (currentAtPos !== btn) {
          if (currentAtPos && typeof state.itemsEl.insertBefore === "function") {
            state.itemsEl.insertBefore(btn, currentAtPos);
          } else {
            state.itemsEl.appendChild(btn);
          }
        }
        if (state.rowResizeObserver && !state.observedBtns.has(btn)) {
          state.rowResizeObserver.observe(btn);
          state.observedBtns.add(btn);
        }
        const h = btn.offsetHeight || 0;
        if (h > 0) {
          measuredUpdates.push([i, h]);
        }
      }

      if (measuredUpdates.length) {
        applyMeasuredHeights(state, measuredUpdates);
      }
    }

    function scheduleVirtualRender(state) {
      if (state.rafId !== null) return;
      if (typeof requestAnimationFrame === "function") {
        state.rafId = requestAnimationFrame(() => {
          state.rafId = null;
          renderVirtualWindow(state);
        });
      } else {
        renderVirtualWindow(state);
      }
    }

    function findFilteredPosByCueIndex(filtered, cueIndex) {
      let lo = 0;
      let hi = filtered.length - 1;
      while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        const idx = filtered[mid].index;
        if (idx === cueIndex) return mid;
        if (idx < cueIndex) lo = mid + 1;
        else hi = mid - 1;
      }
      return -1;
    }

    function renderListInto(container, state, items, query, matchCountEl) {
      if (!container) return;
      bindListDelegation(container);
      bindListScroll(container, state);
      const q = String(query || "")
        .trim()
        .toLowerCase();
      const filtered = q ? items.filter((item) => item.lower.includes(q)) : items;
      if (matchCountEl) {
        if (q) {
          matchCountEl.textContent = I18n.t("%(count)s matches", { count: filtered.length });
          matchCountEl.classList.remove("hidden");
        } else {
          matchCountEl.textContent = "";
          matchCountEl.classList.add("hidden");
        }
      }
      cancelPendingViewRender(state);
      state.container = container;
      state.filtered = filtered;
      initViewHeights(state, filtered.length);
      state.datasetVersion += 1;
      if (state.isDesktop) {
        desktopDirty = false;
      } else {
        mobileDirty = false;
      }
      if (filtered.length === 0) {
        disconnectViewObservers(state);
        state.spacer = null;
        state.itemsEl = null;
        state.lastSpacerHeight = -1;
        state.lastRenderedVersion = -1;
        state.lastRenderedStart = -1;
        state.lastRenderedEnd = -1;
        state.btnMap.clear();
        state.activeBtn = null;
        container.innerHTML = "";
        const empty = document.createElement("div");
        empty.className = "px-3 py-4 text-center text-xs text-on-surface-variant";
        empty.textContent = q ? I18n.t("No matching lines") : I18n.t("Loading transcript...");
        container.appendChild(empty);
        return;
      }
      container.scrollTop = 0;
      renderVirtualWindow(state);
      transcriptActiveCueIndex = -1;
      lastCueArrayIdx = -1;
      syncActiveCue(video.currentTime);
    }

    function findActiveCueArrayIndex(curSec) {
      const len = transcriptCuesCache.length;
      if (len === 0) return -1;

      if (lastCueArrayIdx >= 0 && lastCueArrayIdx < len) {
        const cur = transcriptCuesCache[lastCueArrayIdx];
        if (curSec >= cur.startTime && curSec <= cur.endTime) {
          return lastCueArrayIdx;
        }
        const nextIdx = lastCueArrayIdx + 1;
        if (nextIdx < len) {
          const next = transcriptCuesCache[nextIdx];
          if (curSec >= next.startTime && curSec <= next.endTime) {
            return nextIdx;
          }
        }
      }

      let lo = 0;
      let hi = len - 1;
      let candidate = -1;
      while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        if (transcriptCuesCache[mid].startTime <= curSec) {
          candidate = mid;
          lo = mid + 1;
        } else {
          hi = mid - 1;
        }
      }
      if (candidate >= 0) {
        for (let i = candidate; i >= 0; i--) {
          const item = transcriptCuesCache[i];
          if (curSec >= item.startTime && curSec <= item.endTime) {
            return i;
          }
          if (i < candidate && item.endTime < curSec) break;
        }
      }
      return -1;
    }

    function getTranscriptScrollBehavior() {
      if (
        typeof window !== "undefined" &&
        typeof window.matchMedia === "function" &&
        window.matchMedia("(prefers-reduced-motion: reduce)").matches
      ) {
        return "auto";
      }
      return "smooth";
    }

    function applyContainerScrollTop(container, targetTop, behavior) {
      if (!container) return;
      if (typeof container.scrollTo === "function") {
        try {
          container.scrollTo({ top: targetTop, behavior });
          return;
        } catch {}
      }
      container.scrollTop = targetTop;
    }

    function scrollContainerToCue(container, nextBtn) {
      if (!container || !nextBtn) return;
      const listH = container.clientHeight || 0;
      if (listH <= 0) return;
      if (
        typeof container.getBoundingClientRect !== "function" ||
        typeof nextBtn.getBoundingClientRect !== "function"
      ) {
        return;
      }
      const listRect = container.getBoundingClientRect();
      const btnRect = nextBtn.getBoundingClientRect();
      if (btnRect.top >= listRect.top && btnRect.bottom <= listRect.bottom) {
        return;
      }
      const curTop = container.scrollTop || 0;
      const rawTop =
        btnRect.top < listRect.top
          ? curTop + (btnRect.top - listRect.top)
          : curTop + (btnRect.bottom - listRect.bottom);
      const maxScroll = Math.max(0, (container.scrollHeight || 0) - listH);
      const targetTop = Math.max(0, Math.min(maxScroll, rawTop));
      applyContainerScrollTop(container, targetTop, getTranscriptScrollBehavior());
    }

    function syncViewActiveCue(state, activeIdx, shouldAutoScroll) {
      let nextBtn = activeIdx >= 0 ? state.btnMap.get(activeIdx) || null : null;
      let jumpedContainer = false;
      if (state.activeBtn && state.activeBtn !== nextBtn) {
        setBtnActive(state.activeBtn, false);
      }
      if (
        !nextBtn &&
        activeIdx >= 0 &&
        shouldAutoScroll &&
        state.container &&
        state.filtered.length > 0
      ) {
        const rawH = state.container.clientHeight;
        const listH = rawH === 0 ? 0 : rawH || (state.isDesktop ? 320 : 208);
        if (listH > 0) {
          const filteredPos = findFilteredPosByCueIndex(state.filtered, activeIdx);
          if (filteredPos >= 0) {
            const total = state.filtered.length;
            if (state.heights.length !== total || state.offsets.length !== total + 1) {
              initViewHeights(state, total);
            }
            const totalH = Math.max(state.container.scrollHeight || 0, state.offsets[total] || 0);
            const maxScroll = Math.max(0, totalH - listH);
            const targetTop = Math.max(
              0,
              Math.min(maxScroll, state.offsets[filteredPos] - Math.floor(listH / 3))
            );
            applyContainerScrollTop(state.container, targetTop, "auto");
            cancelPendingViewRender(state);
            renderVirtualWindow(state, targetTop);
            nextBtn = state.btnMap.get(activeIdx) || null;
            jumpedContainer = true;
          }
        }
      }
      if (nextBtn) {
        setBtnActive(nextBtn, true);
        if (shouldAutoScroll && !jumpedContainer && state.container) {
          scrollContainerToCue(state.container, nextBtn);
        }
      }
      state.activeBtn = nextBtn;
    }

    function syncActiveCue(currentTime) {
      const desktopVis = isDesktopVisible();
      const mobileVis = isMobileVisible();
      if (!desktopVis && !mobileVis) return;
      if (!transcriptCuesCache.length) return;

      const curSec = Number(currentTime) || 0;
      const arrIdx = findActiveCueArrayIndex(curSec);
      lastCueArrayIdx = arrIdx;
      const activeIdx = arrIdx >= 0 ? transcriptCuesCache[arrIdx].index : -1;
      if (activeIdx === transcriptActiveCueIndex) return;
      transcriptActiveCueIndex = activeIdx;

      if (desktopVis) {
        syncViewActiveCue(desktopState, activeIdx, transcriptAutoscrollActive);
      }

      if (mobileVis) {
        syncViewActiveCue(mobileState, activeIdx, transcriptAutoscrollActive);
      }
    }

    function renderDesktopIfVisible() {
      const els = getElements();
      if (!els?.list || !isDesktopVisible()) return;
      renderListInto(
        els.list,
        desktopState,
        transcriptCuesCache,
        els.search?.value || "",
        els.matchCount
      );
    }

    function renderMobileIfVisible() {
      if (!mobileListEl || !isMobileVisible()) return;
      renderListInto(
        mobileListEl,
        mobileState,
        transcriptCuesCache,
        mobileSearchEl?.value || "",
        null
      );
    }

    function ensureMobileDom() {
      if (!mobileTranscriptSection || !mobileTranscriptPanel) return;
      mobileTranscriptSection.classList.remove("hidden");
      if (mobileDomReady && mobileListEl) return;
      mobileDomReady = true;
      const existingSearch = mobileTranscriptPanel.querySelector("[data-mobile-transcript-search]");
      const existingList = mobileTranscriptPanel.querySelector("[data-mobile-transcript-list]");
      if (existingSearch && existingList) {
        mobileSearchEl = existingSearch;
        mobileListEl = existingList;
        bindMobileSearchInput(mobileSearchEl, mobileListEl);
        bindListDelegation(mobileListEl);
        bindListScroll(mobileListEl, mobileState);
        return;
      }
      const searchInput = document.createElement("input");
      searchInput.type = "search";
      searchInput.dataset.mobileTranscriptSearch = "1";
      searchInput.placeholder = I18n.t("Search transcript...");
      searchInput.className =
        "w-full rounded-lg border border-white/15 bg-black/45 px-2.5 py-1.5 text-xs text-white placeholder:text-white/45 outline-none focus:border-white/45 mb-2";
      const listWrap = document.createElement("div");
      listWrap.dataset.mobileTranscriptList = "1";
      listWrap.className = "max-h-52 overflow-y-auto flex flex-col gap-1";
      bindMobileSearchInput(searchInput, listWrap);
      bindListDelegation(listWrap);
      bindListScroll(listWrap, mobileState);
      mobileTranscriptPanel.appendChild(searchInput);
      mobileTranscriptPanel.appendChild(listWrap);
      mobileSearchEl = searchInput;
      mobileListEl = listWrap;
    }

    function refreshForTrack(track) {
      if (!track) return;
      transcriptSelectedTrack = track;
      if (track.mode === "disabled") {
        track.mode = "hidden";
      }
      transcriptCuesCache = buildCueItems(track);
      transcriptActiveCueIndex = -1;
      lastCueArrayIdx = -1;
      desktopDirty = true;
      mobileDirty = true;
      renderDesktopIfVisible();
      renderMobileIfVisible();
    }

    function init() {
      if (initialized || subtitleEntries.length === 0) return;
      initialized = true;
      const els = getElements();
      const initialTrack =
        transcriptSelectedTrack || getPrimaryCaptionTrack() || subtitleEntries[0]?.track || null;
      transcriptSelectedTrack = initialTrack;

      if (els) {
        els.card.classList.remove("hidden");
        if (els.langDropdown) {
          const menu = els.langDropdown.querySelector("[data-m3-dropdown-menu]");
          const labelEl = els.langDropdown.querySelector("[data-m3-dropdown-label]");
          if (menu) {
            menu.innerHTML = "";
            subtitleEntries.forEach((entry, idx) => {
              const opt = document.createElement("button");
              opt.type = "button";
              opt.setAttribute("role", "option");
              opt.dataset.m3Option = "";
              opt.dataset.m3OptionValue = String(idx);
              opt.className =
                "w-full flex items-center justify-between gap-2 px-3 py-1.5 text-left text-xs text-on-surface hover:bg-surface-container-high cursor-pointer";
              const optLabel = document.createElement("span");
              optLabel.dataset.m3OptionLabel = "";
              optLabel.textContent = entry.label || entry.srclang;
              opt.appendChild(optLabel);
              if (entry.track === initialTrack) {
                opt.setAttribute("aria-selected", "true");
                if (labelEl) labelEl.textContent = entry.label || entry.srclang;
              } else {
                opt.setAttribute("aria-selected", "false");
              }
              menu.appendChild(opt);
            });
            if (typeof window.helpers?.initM3Dropdown === "function") {
              window.helpers.initM3Dropdown({
                dropdown: els.langDropdown,
                onChange: (val) => {
                  if (val === "" || val === null || val === undefined) return;
                  const idx = Number(val);
                  if (!Number.isInteger(idx) || idx < 0 || idx >= subtitleEntries.length) return;
                  const entry = subtitleEntries[idx];
                  if (entry) {
                    refreshForTrack(entry.track);
                  }
                },
              });
            }
          }
        }
        if (els.autoscroll) {
          transcriptAutoscrollActive = readTogglePressed(els.autoscroll, true);
          syncToggleButtonState(els.autoscroll, transcriptAutoscrollActive);
          els.autoscroll.addEventListener(
            "click",
            () => {
              transcriptAutoscrollActive = !transcriptAutoscrollActive;
              syncToggleButtonState(els.autoscroll, transcriptAutoscrollActive);
              if (transcriptAutoscrollActive) {
                transcriptActiveCueIndex = -1;
                lastCueArrayIdx = -1;
                syncActiveCue(video.currentTime);
              }
            },
            { signal }
          );
        }
        if (els.search) {
          els.search.addEventListener(
            "input",
            () => {
              if (desktopSearchTimer) clearTimeout(desktopSearchTimer);
              desktopSearchTimer = setTimeout(() => {
                desktopSearchTimer = null;
                if (isDesktopVisible()) {
                  renderListInto(
                    els.list,
                    desktopState,
                    transcriptCuesCache,
                    els.search.value,
                    els.matchCount
                  );
                } else {
                  desktopDirty = true;
                }
              }, SEARCH_DEBOUNCE_MS);
            },
            { signal }
          );
        }
        bindListDelegation(els.list);
        bindListScroll(els.list, desktopState);
        if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
          window.addEventListener(
            "resize",
            () => {
              if (isDesktopVisible()) {
                invalidateViewHeights(desktopState);
                scheduleVirtualRender(desktopState);
              }
              if (isMobileVisible()) {
                invalidateViewHeights(mobileState);
                scheduleVirtualRender(mobileState);
              }
            },
            { passive: true, signal }
          );
        }
      }
    }

    function toggleDesktop() {
      init();
      const els = getElements();
      if (!els || !els.toggle || !els.body) return;
      transcriptExpanded = !transcriptExpanded;
      els.body.classList.toggle("hidden", !transcriptExpanded);
      els.toggle.setAttribute("aria-expanded", transcriptExpanded ? "true" : "false");
      if (els.chevron) els.chevron.classList.toggle("rotate-180", transcriptExpanded);
      if (transcriptExpanded) {
        if (transcriptSelectedTrack && (!transcriptCuesCache.length || desktopDirty)) {
          refreshForTrack(transcriptSelectedTrack);
        } else if (desktopDirty) {
          renderDesktopIfVisible();
        } else {
          syncActiveCue(video.currentTime);
        }
      }
    }

    function onMobileExpand() {
      init();
      ensureMobileDom();
      if (transcriptSelectedTrack && (!transcriptCuesCache.length || mobileDirty)) {
        refreshForTrack(transcriptSelectedTrack);
      } else if (mobileDirty) {
        renderMobileIfVisible();
      } else {
        syncActiveCue(video.currentTime);
      }
    }

    function openPanel() {
      init();
      if (subtitleEntries.length === 0) return;
      if (isFullscreen()) {
        openDrawer("transcript");
        return;
      }
      const els = getElements();
      if (!els) return;
      els.card.classList.remove("hidden");
      if (!transcriptExpanded) {
        toggleDesktop();
      }
      if (typeof els.card.scrollIntoView === "function") {
        try {
          els.card.scrollIntoView({ block: "nearest", behavior: "smooth" });
        } catch {}
      }
    }

    function activateInDrawer() {
      init();
      const els = getElements();
      if (els?.body) els.body.classList.remove("hidden");
      transcriptExpanded = true;
      invalidateViewHeights(desktopState);
      if (transcriptSelectedTrack) {
        refreshForTrack(transcriptSelectedTrack);
      } else if (desktopDirty) {
        renderDesktopIfVisible();
      }
    }

    function onTrackLoad(track) {
      if (track === transcriptSelectedTrack) {
        refreshForTrack(track);
      }
    }

    function destroy() {
      if (desktopSearchTimer) {
        clearTimeout(desktopSearchTimer);
        desktopSearchTimer = null;
      }
      if (mobileSearchTimer) {
        clearTimeout(mobileSearchTimer);
        mobileSearchTimer = null;
      }
      cancelPendingViewRender(desktopState);
      cancelPendingViewRender(mobileState);
      disconnectViewObservers(desktopState);
      disconnectViewObservers(mobileState);
      desktopState.btnMap.clear();
      mobileState.btnMap.clear();
      desktopState.activeBtn = null;
      mobileState.activeBtn = null;
      desktopState.container = null;
      desktopState.spacer = null;
      desktopState.itemsEl = null;
      mobileState.container = null;
      mobileState.spacer = null;
      mobileState.itemsEl = null;
      cachedEls = null;
      mobileListEl = null;
      mobileSearchEl = null;
    }

    function restoreExpandedState(restoredExpanded) {
      transcriptExpanded = Boolean(restoredExpanded);
      const els = getElements();
      if (els?.toggle) {
        els.toggle.setAttribute("aria-expanded", transcriptExpanded ? "true" : "false");
      }
      if (els?.chevron) {
        els.chevron.classList.toggle("rotate-180", transcriptExpanded);
      }
    }

    function refreshWindow() {
      if (isDesktopVisible() && desktopState.container && desktopState.filtered.length > 0) {
        cancelPendingViewRender(desktopState);
        renderVirtualWindow(desktopState);
      }
    }

    return {
      init,
      toggleDesktop,
      ensureMobileDom,
      onMobileExpand,
      openPanel,
      activateInDrawer,
      refreshForTrack,
      refreshWindow,
      onTrackLoad,
      syncActiveCue,
      isExpanded: () => transcriptExpanded,
      getSelectedTrack: () => transcriptSelectedTrack,
      restoreExpandedState,
      destroy,
    };
  }

  function createDanmakuListController(ctx) {
    const {
      video,
      signal,
      isLive,
      isAudio,
      canSeek,
      updateScrubberVisual,
      getDanmakuSettings,
      normalizeDanmakuKeywords,
      updateDanmakuSettings,
      showHud,
    } = ctx;

    let cachedEls = null;
    let expanded = false;
    let followActive = true;
    let initialized = false;
    let allComments = [];
    let lowerTexts = [];
    let filtered = [];
    let lastCommentsRef = null;
    let datasetVersion = 0;
    let lastRenderedVersion = -1;
    let lastRenderedStart = -1;
    let lastRenderedEnd = -1;
    let lastSpacerTotal = -1;
    let renderRafId = null;
    let searchTimer = null;
    const rowMap = new Map();
    let emptyEl = null;

    function getElements() {
      if (cachedEls && cachedEls.card) return cachedEls;
      const card = document.getElementById("danmaku-list-card");
      if (!card) return null;
      cachedEls = {
        card,
        toggle: document.getElementById("danmaku-list-toggle"),
        chevron: document.getElementById("danmaku-list-chevron"),
        body: document.getElementById("danmaku-list-body"),
        count: document.getElementById("danmaku-list-count"),
        search: document.getElementById("danmaku-list-search"),
        follow: document.getElementById("danmaku-list-follow"),
        viewport: document.getElementById("danmaku-list-viewport"),
        spacer: document.getElementById("danmaku-list-spacer"),
        items: document.getElementById("danmaku-list-items"),
      };
      return cachedEls;
    }

    function cancelPendingRender() {
      if (renderRafId !== null) {
        if (typeof cancelAnimationFrame === "function") {
          cancelAnimationFrame(renderRafId);
        }
        renderRafId = null;
      }
    }

    function createDanmakuRow(c, i) {
      const row = document.createElement("div");
      row.dataset.danmakuRow = String(i);
      row.className =
        "group flex items-center gap-2 h-8 px-2 rounded-lg hover:bg-surface-container-high text-xs";

      const seekBtn = document.createElement("button");
      seekBtn.type = "button";
      seekBtn.dataset.danmakuAction = "seek";
      seekBtn.className =
        "flex min-w-0 flex-1 items-center gap-2 text-left cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-primary/50 rounded";
      const ts = document.createElement("span");
      ts.className = "shrink-0 font-mono text-[11px] text-primary tabular-nums";
      ts.textContent = window.helpers.formatDuration(Number(c.time) || 0);
      const txt = document.createElement("span");
      txt.className = "min-w-0 flex-1 truncate text-on-surface";
      txt.textContent = String(c.text || "");
      seekBtn.appendChild(ts);
      seekBtn.appendChild(txt);
      row.appendChild(seekBtn);

      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.dataset.danmakuAction = "copy";
      copyBtn.setAttribute("aria-label", I18n.t("Copy danmaku"));
      copyBtn.className =
        "shrink-0 opacity-0 group-hover:opacity-100 focus:opacity-100 rounded px-1.5 py-0.5 text-[10px] font-medium text-on-surface-variant hover:text-primary cursor-pointer";
      copyBtn.textContent = I18n.t("Copy");
      row.appendChild(copyBtn);

      const blockBtn = document.createElement("button");
      blockBtn.type = "button";
      blockBtn.dataset.danmakuAction = "block";
      blockBtn.setAttribute("aria-label", I18n.t("Block danmaku"));
      blockBtn.className =
        "shrink-0 opacity-0 group-hover:opacity-100 focus:opacity-100 rounded px-1.5 py-0.5 text-[10px] font-medium text-on-surface-variant hover:text-error cursor-pointer";
      blockBtn.textContent = I18n.t("Block");
      row.appendChild(blockBtn);

      return row;
    }

    function renderWindow() {
      const els = getElements();
      if (!els || !els.viewport || !els.spacer || !els.items) return;
      const total = filtered.length;
      const spacerHeight = total > 0 ? total * DANMAKU_ROW_STRIDE - DANMAKU_ROW_GAP : 0;

      if (total !== lastSpacerTotal) {
        els.spacer.style.height = total > 0 ? spacerHeight + "px" : "auto";
        lastSpacerTotal = total;
      }

      const datasetChanged = datasetVersion !== lastRenderedVersion;
      if (total === 0) {
        els.viewport.scrollTop = 0;
        els.items.style.transform = "translateY(0px)";
        if (
          !datasetChanged &&
          lastRenderedStart === 0 &&
          lastRenderedEnd === 0 &&
          emptyEl?.parentNode === els.items
        ) {
          return;
        }
        lastRenderedVersion = datasetVersion;
        lastRenderedStart = 0;
        lastRenderedEnd = 0;
        for (const row of rowMap.values()) {
          if (row.parentNode === els.items) {
            els.items.removeChild(row);
          }
        }
        rowMap.clear();
        if (!emptyEl) {
          emptyEl = document.createElement("div");
          emptyEl.className = "px-3 py-4 text-center text-xs text-on-surface-variant";
          emptyEl.textContent = I18n.t("No matching danmaku");
        }
        if (emptyEl.parentNode !== els.items) {
          els.items.appendChild(emptyEl);
        }
        if (els.items.children && els.items.children.length > 1) {
          for (let c = els.items.children.length - 1; c >= 0; c--) {
            const child = els.items.children[c];
            if (child !== emptyEl) {
              els.items.removeChild(child);
            }
          }
        }
        return;
      }

      const viewH = els.viewport.clientHeight || 288;
      const maxScrollTop = Math.max(0, spacerHeight - viewH);
      const rawScrollTop = els.viewport.scrollTop || 0;
      const scrollTop = Math.min(Math.max(0, rawScrollTop), maxScrollTop);
      if (rawScrollTop > maxScrollTop) {
        els.viewport.scrollTop = scrollTop;
      }
      const overscan = 6;
      const start = Math.max(0, Math.floor(scrollTop / DANMAKU_ROW_STRIDE) - overscan);
      const end = Math.min(total, Math.ceil((scrollTop + viewH) / DANMAKU_ROW_STRIDE) + overscan);

      if (!datasetChanged && start === lastRenderedStart && end === lastRenderedEnd) {
        return;
      }

      lastRenderedVersion = datasetVersion;
      lastRenderedStart = start;
      lastRenderedEnd = end;

      els.items.style.transform = `translateY(${start * DANMAKU_ROW_STRIDE}px)`;

      if (emptyEl && emptyEl.parentNode === els.items) {
        els.items.removeChild(emptyEl);
      }

      if (datasetChanged) {
        for (const row of rowMap.values()) {
          if (row.parentNode === els.items) {
            els.items.removeChild(row);
          }
        }
        rowMap.clear();
      } else {
        for (const [idx, row] of rowMap.entries()) {
          if (idx < start || idx >= end) {
            if (row.parentNode === els.items) {
              els.items.removeChild(row);
            }
            rowMap.delete(idx);
          }
        }
      }
      if (els.items.children && els.items.children.length > rowMap.size) {
        const keepNodes = new Set(rowMap.values());
        for (let c = els.items.children.length - 1; c >= 0; c--) {
          const child = els.items.children[c];
          if (!keepNodes.has(child)) {
            els.items.removeChild(child);
          }
        }
      }

      for (let i = start; i < end; i++) {
        let row = rowMap.get(i);
        if (!row) {
          row = createDanmakuRow(filtered[i], i);
          rowMap.set(i, row);
        }
        const pos = i - start;
        const currentAtPos = els.items.children ? els.items.children[pos] || null : null;
        if (currentAtPos !== row) {
          if (currentAtPos && typeof els.items.insertBefore === "function") {
            els.items.insertBefore(row, currentAtPos);
          } else {
            els.items.appendChild(row);
          }
        }
      }
    }

    function scheduleRender() {
      if (renderRafId !== null) return;
      if (typeof requestAnimationFrame === "function") {
        renderRafId = requestAnimationFrame(() => {
          renderRafId = null;
          renderWindow();
        });
      } else {
        renderWindow();
      }
    }

    function refreshFilter() {
      const els = getElements();
      const q = String(els?.search?.value || "")
        .trim()
        .toLowerCase();
      if (q) {
        const next = [];
        for (let i = 0; i < allComments.length; i++) {
          if (lowerTexts[i].includes(q)) {
            next.push(allComments[i]);
          }
        }
        filtered = next;
      } else {
        filtered = allComments;
      }
      datasetVersion += 1;
      if (els?.viewport) {
        els.viewport.scrollTop = 0;
      }
      if (els?.count) {
        els.count.textContent = String(filtered.length);
      }
      if (expanded) {
        cancelPendingRender();
        renderWindow();
      }
    }

    function syncFollow(currentTime) {
      if (!expanded || !followActive || !filtered.length) return;
      const els = getElements();
      if (!els || !els.viewport) return;
      const curSec = Number(currentTime) || 0;
      let lo = 0;
      let hi = filtered.length - 1;
      let idx = 0;
      while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        if ((Number(filtered[mid].time) || 0) <= curSec) {
          idx = mid;
          lo = mid + 1;
        } else {
          hi = mid - 1;
        }
      }
      const targetTop = Math.max(0, idx * DANMAKU_ROW_STRIDE - DANMAKU_ROW_STRIDE * 2);
      if (Math.abs(els.viewport.scrollTop - targetTop) > DANMAKU_ROW_STRIDE) {
        els.viewport.scrollTop = targetTop;
        scheduleRender();
      }
    }

    function init() {
      if (initialized || isLive || isAudio) return;
      const els = getElements();
      if (!els) return;
      initialized = true;

      if (els.items) {
        els.items.addEventListener(
          "click",
          (e) => {
            const target = e.target;
            const actionBtn =
              target && typeof target.closest === "function"
                ? target.closest("button[data-danmaku-action]")
                : null;
            if (!actionBtn) return;
            const row = actionBtn.closest("[data-danmaku-row]");
            if (!row) return;
            const rowIdx = Number(row.dataset.danmakuRow);
            const c = filtered[rowIdx];
            if (!c) return;
            e.stopPropagation();
            const action = actionBtn.dataset.danmakuAction;
            if (action === "seek") {
              if (canSeek()) {
                const targetTime = Number(c.time) || 0;
                video.currentTime = targetTime;
                updateScrubberVisual(targetTime, video.duration);
              }
            } else if (action === "copy") {
              window.helpers?.copyToClipboard?.(String(c.text || ""));
              showHud("copy", I18n.t("Copied"));
            } else if (action === "block") {
              const val = String(c.text || "").trim();
              if (!val) return;
              const cur = getDanmakuSettings();
              const nextKeywords = normalizeDanmakuKeywords([...cur.keywords, val]);
              updateDanmakuSettings({ keywords: nextKeywords }, "filter");
              showHud("danmaku", I18n.t("Blocked keyword"));
            }
          },
          { signal }
        );
      }

      if (els.search) {
        els.search.addEventListener(
          "input",
          () => {
            if (searchTimer) clearTimeout(searchTimer);
            searchTimer = setTimeout(() => {
              searchTimer = null;
              refreshFilter();
            }, SEARCH_DEBOUNCE_MS);
          },
          { signal }
        );
      }

      if (els.follow) {
        followActive = readTogglePressed(els.follow, true);
        syncToggleButtonState(els.follow, followActive);
        els.follow.addEventListener(
          "click",
          () => {
            followActive = !followActive;
            syncToggleButtonState(els.follow, followActive);
            if (followActive) syncFollow(video.currentTime);
          },
          { signal }
        );
      }

      if (els.viewport) {
        els.viewport.addEventListener("scroll", () => scheduleRender(), {
          passive: true,
          signal,
        });
      }
      if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
        window.addEventListener(
          "resize",
          () => {
            if (expanded) scheduleRender();
          },
          { passive: true, signal }
        );
      }
    }

    function setComments(comments) {
      const nextList = Array.isArray(comments) ? comments : [];
      if (nextList === lastCommentsRef) return;
      lastCommentsRef = nextList;
      allComments = nextList;
      lowerTexts = new Array(allComments.length);
      for (let i = 0; i < allComments.length; i++) {
        lowerTexts[i] = String(allComments[i]?.text || "").toLowerCase();
      }
      const els = getElements();
      if (els && !isLive && !isAudio) {
        els.card.classList.toggle("hidden", allComments.length === 0);
        refreshFilter();
      }
    }

    function toggleDesktop() {
      init();
      const els = getElements();
      if (!els || !els.toggle || !els.body) return;
      expanded = !expanded;
      els.body.classList.toggle("hidden", !expanded);
      els.toggle.setAttribute("aria-expanded", expanded ? "true" : "false");
      if (els.chevron) els.chevron.classList.toggle("rotate-180", expanded);
      if (expanded) {
        cancelPendingRender();
        renderWindow();
        syncFollow(video.currentTime);
      }
    }

    function activateInDrawer() {
      init();
      const els = getElements();
      if (els?.body) els.body.classList.remove("hidden");
      expanded = true;
      cancelPendingRender();
      renderWindow();
    }

    function destroy() {
      cancelPendingRender();
      if (searchTimer) {
        clearTimeout(searchTimer);
        searchTimer = null;
      }
      rowMap.clear();
      emptyEl = null;
      cachedEls = null;
    }

    function restoreExpandedState(restoredExpanded) {
      expanded = Boolean(restoredExpanded);
      const els = getElements();
      if (els?.toggle) {
        els.toggle.setAttribute("aria-expanded", expanded ? "true" : "false");
      }
      if (els?.chevron) {
        els.chevron.classList.toggle("rotate-180", expanded);
      }
    }

    return {
      init,
      setComments,
      toggleDesktop,
      activateInDrawer,
      syncFollow,
      renderWindow,
      restoreExpandedState,
      destroy,
    };
  }

  function createFullscreenDrawerController(ctx) {
    const {
      drawer,
      drawerBody,
      drawerTabs,
      drawerToggleBtn,
      drawerCloseBtn,
      isLive,
      isFullscreen,
      subtitleEntries,
      getDanmakuCommentsLength,
      getTranscriptCtrl,
      getDanmakuListCtrl,
      isSettingsOpen,
      closeSettings,
      isCaptionsOpen,
      closeCaptions,
      isChaptersOpen,
      closeChapters,
      isShortcutsOpen,
      closeShortcuts,
      closeContextMenu,
      showControls,
      scheduleIdle,
      onDrawerStateChange,
    } = ctx;

    let reparentedEl = null;
    let activeDrawerPanelKey = null;
    let reparentedPanels = [];
    let drawerOpen = false;
    const drawerTitle = drawer?.querySelector?.("[data-player-drawer-title]") || null;

    function findDrawerSources() {
      if (typeof document.querySelector !== "function") return [];
      const list = [];
      if (isLive) {
        const el =
          typeof document.getElementById === "function"
            ? document.getElementById("live-chat-container")
            : null;
        const home = document.querySelector("[data-live-chat-home]");
        if (el && home) {
          list.push({ key: "chat", label: I18n.t("Live chat"), el, home });
        }
        return list;
      }
      const addSource = (key, label, el, home) => {
        if (!el || !home) return;
        if (el === home || (typeof el.contains === "function" && el.contains(home))) return;
        list.push({ key, label, el, home });
      };
      const plEl = document.querySelector("[data-playlist-content]");
      const plHome = document.querySelector("[data-playlist-home]");
      addSource("playlist", I18n.t("Playlist"), plEl, plHome);
      const trEl = document.querySelector("[data-transcript-content]");
      const trHome = document.querySelector("[data-transcript-home]");
      if (subtitleEntries.length > 0) {
        addSource("transcript", I18n.t("Transcript"), trEl, trHome);
      }
      const dmEl = document.querySelector("[data-danmaku-list-content]");
      const dmHome = document.querySelector("[data-danmaku-list-home]");
      if (getDanmakuCommentsLength() > 0) {
        addSource("danmaku", I18n.t("Danmaku"), dmEl, dmHome);
      }
      return list;
    }

    function scheduleActivePanelRefresh() {
      const refresh = () => {
        if (!drawerOpen) return;
        if (activeDrawerPanelKey === "transcript") {
          getTranscriptCtrl()?.refreshWindow?.();
        } else if (activeDrawerPanelKey === "danmaku") {
          getDanmakuListCtrl()?.renderWindow?.();
        }
      };
      if (typeof requestAnimationFrame === "function") {
        requestAnimationFrame(refresh);
      } else {
        refresh();
      }
    }

    function activatePanel(key) {
      if (!reparentedPanels.length) return;
      const target = reparentedPanels.find((p) => p.key === key) || reparentedPanels[0];
      activeDrawerPanelKey = target.key;
      if (drawerTitle) {
        drawerTitle.textContent = target.label;
      }
      if (drawer && typeof drawer.setAttribute === "function") {
        drawer.setAttribute("aria-label", target.label);
      }
      reparentedPanels.forEach((p) => {
        const isOn = p.key === activeDrawerPanelKey;
        p.el.classList.toggle("hidden", !isOn);
        if (isOn && p.key === "playlist") {
          window.helpers?.scrollActivePlaylistItem?.(p.el);
        } else if (isOn && p.key === "transcript") {
          const body = document.getElementById("transcript-body");
          if (body) body.classList.remove("hidden");
          getTranscriptCtrl()?.activateInDrawer();
        } else if (isOn && p.key === "danmaku") {
          const body = document.getElementById("danmaku-list-body");
          if (body) body.classList.remove("hidden");
          getDanmakuListCtrl()?.activateInDrawer();
        }
      });
      if (drawerTabs) {
        drawerTabs.querySelectorAll("button[data-drawer-tab]").forEach((btn) => {
          const isOn = btn.dataset.drawerTab === activeDrawerPanelKey;
          btn.setAttribute("aria-selected", isOn ? "true" : "false");
          btn.classList.toggle("bg-white/15", isOn);
          btn.classList.toggle("text-white", isOn);
          btn.classList.toggle("text-white/65", !isOn);
        });
      }
      if (drawerOpen) {
        scheduleActivePanelRefresh();
      }
    }

    function rebuildDrawerTabs() {
      if (!drawerTabs) return;
      drawerTabs.innerHTML = "";
      if (reparentedPanels.length > 1) {
        reparentedPanels.forEach((p) => {
          const tab = document.createElement("button");
          tab.type = "button";
          tab.setAttribute("role", "tab");
          tab.dataset.drawerTab = p.key;
          tab.className =
            "rounded-full px-2.5 py-1 text-[11px] font-medium transition-colors cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-white/70";
          tab.textContent = p.label;
          tab.addEventListener("click", (e) => {
            e.stopPropagation();
            activatePanel(p.key);
          });
          drawerTabs.appendChild(tab);
        });
        drawerTabs.classList.remove("hidden");
        drawerTabs.classList.add("flex");
      } else {
        drawerTabs.classList.add("hidden");
        drawerTabs.classList.remove("flex");
      }
    }

    function mountContent(preferredKey) {
      if (!drawerBody || (typeof isFullscreen === "function" && !isFullscreen())) return;
      const sources = findDrawerSources();
      const mountedKeys = new Set(reparentedPanels.map((p) => p.key));
      const newSources = sources.filter((src) => !mountedKeys.has(src.key));
      if (newSources.length > 0) {
        newSources.forEach((src) => {
          const panel = {
            ...src,
            wasHidden: src.el.classList.contains("hidden"),
          };
          reparentedPanels.push(panel);
          panel.el.setAttribute("data-in-drawer", "1");
          drawerBody.appendChild(panel.el);
        });
        if (!reparentedEl && reparentedPanels.length > 0) {
          reparentedEl = reparentedPanels[0].el;
        }
        rebuildDrawerTabs();
      }
      if (!reparentedPanels.length) return;
      activatePanel(preferredKey || activeDrawerPanelKey || reparentedPanels[0].key);
      if (isLive && reparentedEl) {
        reparentedEl.scrollTop = reparentedEl.scrollHeight;
      }
    }

    function restoreContent() {
      if (reparentedPanels.length === 0) return;
      const panelsToRestore = reparentedPanels;
      reparentedPanels = [];
      reparentedEl = null;
      activeDrawerPanelKey = null;
      if (drawerTabs) {
        drawerTabs.innerHTML = "";
        drawerTabs.classList.add("hidden");
        drawerTabs.classList.remove("flex");
      }
      panelsToRestore.forEach((p) => {
        p.el.removeAttribute("data-in-drawer");
        p.el.classList.toggle("hidden", p.wasHidden);
        if (
          p.home &&
          p.el &&
          p.el !== p.home &&
          !(typeof p.el.contains === "function" && p.el.contains(p.home))
        ) {
          try {
            p.home.appendChild(p.el);
          } catch {}
        }
        const restoredExpanded = !p.wasHidden;
        if (p.key === "playlist") {
          window.helpers?.scrollActivePlaylistItem?.(p.el);
        } else if (p.key === "transcript") {
          getTranscriptCtrl()?.restoreExpandedState(restoredExpanded);
        } else if (p.key === "danmaku") {
          getDanmakuListCtrl()?.restoreExpandedState(restoredExpanded);
        }
      });
    }

    function getFocusables() {
      if (!drawer) return [];
      return Array.from(
        drawer.querySelectorAll(
          'a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])'
        )
      ).filter((el) => !el.hidden && !el.closest(".hidden"));
    }

    function open(panelKey) {
      if (!drawer || !drawerToggleBtn || (typeof isFullscreen === "function" && !isFullscreen())) {
        return;
      }
      if (isSettingsOpen?.()) closeSettings?.();
      if (isCaptionsOpen?.()) closeCaptions?.();
      if (isChaptersOpen?.()) closeChapters?.(false);
      if (isShortcutsOpen?.()) closeShortcuts?.(false);
      closeContextMenu?.(false);
      mountContent(panelKey);
      drawer.classList.remove("hidden");
      drawer.classList.add("flex");
      drawer.inert = false;
      drawer.setAttribute("aria-hidden", "false");
      drawerToggleBtn.setAttribute("aria-expanded", "true");
      drawerToggleBtn.setAttribute("aria-pressed", "true");
      drawerOpen = true;
      onDrawerStateChange(true);
      showControls(false);
      scheduleActivePanelRefresh();
      if (isLive && reparentedEl) {
        reparentedEl.scrollTop = reparentedEl.scrollHeight;
      }
      const focusables = getFocusables();
      const target = drawerCloseBtn || focusables[0];
      target?.focus?.();
    }

    function close(restoreFocus) {
      if (!drawer) return;
      drawer.classList.add("hidden");
      drawer.classList.remove("flex");
      drawer.inert = true;
      drawer.setAttribute("aria-hidden", "true");
      if (drawerToggleBtn) {
        drawerToggleBtn.setAttribute("aria-expanded", "false");
        drawerToggleBtn.setAttribute("aria-pressed", "false");
      }
      drawerOpen = false;
      onDrawerStateChange(false);
      if (restoreFocus && drawerToggleBtn) {
        drawerToggleBtn.focus?.();
      }
      scheduleIdle();
    }

    return {
      open,
      close,
      mountContent,
      restoreContent,
      getFocusables,
      hasReparented: () => Boolean(reparentedEl),
      getActivePanelKey: () => activeDrawerPanelKey,
      isOpen: () => drawerOpen,
    };
  }

  window.MikuPlayerUIPanels = {
    createTranscriptController,
    createDanmakuListController,
    createFullscreenDrawerController,
  };
})();

/* @license-end */
