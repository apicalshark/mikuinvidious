/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  const IDLE_MS = 2500;
  const STALL_DELAY_MS = 400;
  const HUD_DURATION_MS = 650;
  const RESUME_TOAST_DURATION_MS = 6000;
  const PROGRESS_SAVE_INTERVAL_MS = 5000;
  const RAPID_SEEK_WINDOW_MS = 1000;
  const MOUSE_CLICK_DELAY_MS = 220;
  const TOUCH_DOUBLE_TAP_MS = 280;
  const LONG_PRESS_DELAY_MS = 350;
  const TOUCH_MOVE_THRESHOLD_PX = 10;
  const SWIPE_LOCK_THRESHOLD_PX = 12;
  const SHEET_DISMISS_THRESHOLD_PX = 60;
  const MIN_BRIGHTNESS = 0.2;
  const MAX_BRIGHTNESS = 1.0;
  const VOLUME_STORAGE_KEY = "miku_player_volume";
  const MUTED_STORAGE_KEY = "miku_player_muted";
  const SPEED_STORAGE_KEY = "miku_player_speed";
  const THEATER_STORAGE_KEY = "miku_player_theater";
  const THEATER_MEDIA_QUERY = "(min-width: 1024px)";
  const TIME_REMAINING_STORAGE_KEY = "miku_player_time_remaining";
  const CAPTION_LANG_STORAGE_KEY = "miku_player_caption_lang";
  const DANMAKU_STORAGE_KEY = "miku_player_danmaku";
  const LOOP_STORAGE_KEY = "miku_player_loop";

  const PLAYBACK_SPEEDS = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 1.75, 2, 2.5, 3];
  const FRAME_STEP_SEC = 1 / 30;

  const CAPTIONS_ENABLED_STORAGE_KEY = "miku_player_captions_enabled";
  const CAPTIONS_LANG_STORAGE_KEY = "miku_player_captions_lang";
  const CAPTIONS_SECONDARY_LANG_STORAGE_KEY = "miku_player_captions_secondary_lang";
  const CAPTIONS_STYLE_STORAGE_KEY = "miku_player_captions_style";
  const SLEEP_TIMER_PRESETS = [15, 30, 45, 60];
  const VOLUME_BOOST_LEVELS = [1, 1.5, 2, 3];
  const CAPTION_OFFSET_STEP = 0.5;

  const CAPTION_FONT_SIZES = ["75%", "100%", "125%", "150%"];
  const CAPTION_BG_OPACITIES = [
    { key: "0%", bg: "rgb(0 0 0 / 0)" },
    { key: "50%", bg: "rgb(0 0 0 / 0.5)" },
    { key: "75%", bg: "rgb(0 0 0 / 0.75)" },
    { key: "100%", bg: "rgb(0 0 0 / 1)" },
  ];
  const CAPTION_POSITIONS = [
    { key: "default", offset: "0rem" },
    { key: "raised", offset: "-2.5rem" },
    { key: "high", offset: "-5rem" },
  ];
  const DEFAULT_CAPTION_STYLE = {
    fontSize: "100%",
    bgOpacity: "75%",
    position: "default",
  };

  function getCaptionPositionLabel(key) {
    if (key === "raised") return I18n.t("Raised");
    if (key === "high") return I18n.t("High");
    return I18n.t("Default");
  }

  function loadCaptionStyle() {
    const raw = storageGet(CAPTIONS_STYLE_STORAGE_KEY);
    if (!raw) return { ...DEFAULT_CAPTION_STYLE };
    try {
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed !== "object") return { ...DEFAULT_CAPTION_STYLE };
      return {
        fontSize: CAPTION_FONT_SIZES.includes(parsed.fontSize)
          ? parsed.fontSize
          : DEFAULT_CAPTION_STYLE.fontSize,
        bgOpacity: CAPTION_BG_OPACITIES.some((item) => item.key === parsed.bgOpacity)
          ? parsed.bgOpacity
          : DEFAULT_CAPTION_STYLE.bgOpacity,
        position: CAPTION_POSITIONS.some((item) => item.key === parsed.position)
          ? parsed.position
          : DEFAULT_CAPTION_STYLE.position,
      };
    } catch {
      return { ...DEFAULT_CAPTION_STYLE };
    }
  }

  const dmSettingsApi = window.helpers.danmakuSettings;
  const DANMAKU_SIZES = dmSettingsApi.SIZES;
  const DANMAKU_SPEEDS = dmSettingsApi.SPEEDS;
  const DEFAULT_DANMAKU_SIZE_KEY = dmSettingsApi.DEFAULT_SIZE_KEY;
  const danmakuFontBaselines = new WeakMap();
  const danmakuListeners = new Set();
  let cachedDanmakuSettings = null;

  function getDanmakuSizeLabel(key) {
    if (key === "0.8") return I18n.t("Small");
    if (key === "1.25") return I18n.t("Large");
    return I18n.t("Medium");
  }

  const HUD_ICONS = {
    play: '<svg class="size-5 fill-current" viewBox="0 0 24 24" aria-hidden="true"><path d="M8 5.14v14l11-7-11-7z"/></svg>',
    pause:
      '<svg class="size-5 fill-current" viewBox="0 0 24 24" aria-hidden="true"><path d="M6 5h4v14H6zm8 0h4v14h-4z"/></svg>',
    seekBack:
      '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/></svg>',
    seekForward:
      '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a9 9 0 1 1-3-6.7L21 8"/><path d="M21 3v5h-5"/></svg>',
    volume:
      '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>',
    muted:
      '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><line x1="22" y1="9" x2="16" y2="15"/><line x1="16" y1="9" x2="22" y2="15"/></svg>',
    captions:
      '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="M7 15h4M15 15h2M7 11h2M13 11h4"/></svg>',
    danmaku:
      '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/><line x1="7" y1="9" x2="17" y2="9"/><line x1="7" y1="13" x2="13" y2="13"/></svg>',
    speed:
      '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m12 14 4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/></svg>',
    repeat:
      '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/></svg>',
    loop: '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/></svg>',
    brightness:
      '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>',
    lock: '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/></svg>',
    unlock:
      '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="11" width="18" height="11" rx="2" ry="2"/><path d="M7 11V7a5 5 0 0 1 9.9-1"/></svg>',
    chapterPrev:
      '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="19 20 9 12 19 4 19 20" fill="currentColor" stroke="none"/><line x1="5" y1="5" x2="5" y2="19"/></svg>',
    chapterNext:
      '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="5 4 15 12 5 20 5 4" fill="currentColor" stroke="none"/><line x1="19" y1="5" x2="19" y2="19"/></svg>',
    sleep:
      '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>',
    boost:
      '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>',
    copy: '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>',
  };

  const PART_NAV_ICONS = {
    prev: '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="19 20 9 12 19 4 19 20" fill="currentColor" stroke="none"/><line x1="5" y1="5" x2="5" y2="19"/></svg>',
    next: '<svg class="size-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="5 4 15 12 5 20 5 4" fill="currentColor" stroke="none"/><line x1="19" y1="5" x2="19" y2="19"/></svg>',
  };

  const MENU_ICONS = {
    resolution:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/></svg>',
    audio:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2 10v3"/><path d="M6 6v11"/><path d="M10 3v18"/><path d="M14 8v7"/><path d="M18 5v13"/><path d="M22 10v3"/></svg>',
    speed:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m12 14 4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/></svg>',
    danmaku:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/><line x1="7" y1="9" x2="17" y2="9"/><line x1="7" y1="13" x2="13" y2="13"/></svg>',
    captionsSettings:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l-.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.01a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.01a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>',
    loop: '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/></svg>',
    stats:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>',
    sleep:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>',
    boost:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>',
    transcript:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>',
    copy: '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>',
    image:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2" ry="2"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/></svg>',
    download:
      '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>',
    pip: '<svg class="size-4 shrink-0 text-white/75" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2" y="3" width="20" height="14" rx="2"/><rect x="12" y="9" width="8" height="6" rx="1" fill="currentColor" stroke="none"/></svg>',
    chevronRight:
      '<svg class="size-4 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg>',
    chevronLeft:
      '<svg class="size-4 shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m15 18-6-6 6-6"/></svg>',
    check:
      '<svg class="size-4 shrink-0 opacity-0 transition-opacity group-[.active]:opacity-100" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 6 9 17l-5-5"/></svg>',
  };

  function clamp(value, min, max) {
    return Math.min(max, Math.max(min, value));
  }

  function storageGet(key) {
    try {
      return localStorage.getItem(key);
    } catch {
      return null;
    }
  }

  function storageSet(key, value) {
    try {
      localStorage.setItem(key, value);
    } catch {}
  }

  function normalizeDanmakuKeywords(list) {
    return dmSettingsApi.normalizeKeywordLists(list).keywords;
  }

  function normalizeDanmakuSettings(raw, legacySize) {
    return dmSettingsApi.normalize(raw, legacySize);
  }

  function loadDanmakuSettings() {
    const normalized = dmSettingsApi.load();
    cachedDanmakuSettings = normalized;
    return normalized;
  }

  function getDanmakuSettings() {
    if (!cachedDanmakuSettings) return loadDanmakuSettings();
    return cachedDanmakuSettings;
  }

  function getDanmakuPrefs() {
    return getDanmakuSettings();
  }

  function persistDanmakuSettings(next) {
    const saved = dmSettingsApi.save(next);
    cachedDanmakuSettings = saved;
    const sizeEntry =
      DANMAKU_SIZES.find((entry) => entry.key === saved.size) ||
      DANMAKU_SIZES.find((entry) => entry.key === DEFAULT_DANMAKU_SIZE_KEY) ||
      DANMAKU_SIZES[0];
    window.dm_scale = sizeEntry.scale;
  }

  function notifyDanmakuListeners(reason) {
    const current = getDanmakuSettings();
    danmakuListeners.forEach((fn) => {
      try {
        fn(current, reason);
      } catch {}
    });
  }

  function applyDanmakuContainerStyle(cfg, containerEl, options) {
    const el = containerEl || document.getElementById("danmaku-container");
    if (!el || !el.style) return;
    const nextOpacity = String(cfg.opacity / 100);
    if (el.style.opacity !== nextOpacity) {
      el.style.opacity = nextOpacity;
    }
    if (!options?.opacityOnly) {
      const nextHeight = cfg.area + "%";
      if (el.style.height !== nextHeight) {
        el.style.height = nextHeight;
      }
    }
  }

  function updateDanmakuSettings(patch, reason, options) {
    const cur = getDanmakuSettings();
    const nextPatch = patch && typeof patch === "object" ? { ...patch } : {};
    if (Array.isArray(nextPatch.blockedKeywords) && !Array.isArray(nextPatch.keywords)) {
      nextPatch.keywords = nextPatch.blockedKeywords;
    }
    const patchTypes =
      nextPatch.types && typeof nextPatch.types === "object" ? { ...nextPatch.types } : {};
    if (patchTypes.scroll !== undefined && patchTypes.scrolling === undefined) {
      patchTypes.scrolling = patchTypes.scroll;
    } else if (patchTypes.scrolling !== undefined && patchTypes.scroll === undefined) {
      patchTypes.scroll = patchTypes.scrolling;
    }
    const merged = {
      ...cur,
      ...nextPatch,
      types: {
        ...cur.types,
        ...patchTypes,
      },
    };
    const normalized = normalizeDanmakuSettings(merged, cur.size);
    const effectiveReason = reason || "update";
    if (options?.persist !== false) {
      persistDanmakuSettings(normalized);
    } else {
      cachedDanmakuSettings = normalized;
    }
    if (effectiveReason === "opacity") {
      applyDanmakuContainerStyle(normalized, undefined, { opacityOnly: true });
      if (activeInstance) {
        activeInstance.syncDanmakuOpacityControls?.(normalized);
      }
      notifyDanmakuListeners("opacity");
      return normalized;
    }
    applyDanmakuContainerStyle(normalized);
    if (window.dm) {
      applyDanmakuPreferencesToInstance(window.dm, normalized, effectiveReason, {
        skipContainerStyle: true,
      });
    }
    if (activeInstance) {
      activeInstance.syncDanmakuControls?.({ skipContainerStyle: true });
    }
    notifyDanmakuListeners(effectiveReason);
    return normalized;
  }

  function getDanmakuSpeedPx(speedKey) {
    const key = speedKey || getDanmakuSettings().speed;
    return DANMAKU_SPEEDS[key] || DANMAKU_SPEEDS.normal;
  }

  function isWhiteDanmakuColor(color) {
    if (!color || typeof color !== "string") return true;
    const normalized = color.trim().toLowerCase().replace(/\s+/g, "");
    return (
      normalized === "" ||
      normalized === "#fff" ||
      normalized === "#ffffff" ||
      normalized === "white" ||
      normalized === "rgb(255,255,255)"
    );
  }

  function shouldShowDanmakuComment(comment, settings) {
    if (!comment || typeof comment !== "object") return false;
    const cfg = settings || getDanmakuSettings();
    const types = cfg.types || {};
    const rawMode = typeof comment.mode === "string" ? comment.mode : "rtl";
    const mode = /^(ltr|top|bottom)$/i.test(rawMode) ? rawMode.toLowerCase() : "rtl";
    if ((mode === "rtl" || mode === "ltr") && types.scrolling === false) return false;
    if (mode === "top" && types.top === false) return false;
    if (mode === "bottom" && types.bottom === false) return false;
    if (types.colored === false) {
      const style = comment.style && typeof comment.style === "object" ? comment.style : null;
      const color = (style && (style.color || style.fillStyle)) || "#ffffff";
      if (!isWhiteDanmakuColor(color)) return false;
    }
    const keywordsLower = Array.isArray(cfg.keywordsLower) ? cfg.keywordsLower : null;
    if (keywordsLower) {
      if (keywordsLower.length > 0) {
        const textLower = String(comment.text || "").toLowerCase();
        for (let i = 0; i < keywordsLower.length; i++) {
          const kw = keywordsLower[i];
          if (kw && textLower.includes(kw)) return false;
        }
      }
    } else {
      const keywords = Array.isArray(cfg.keywords) ? cfg.keywords : [];
      if (keywords.length > 0) {
        const textLower = String(comment.text || "").toLowerCase();
        for (let i = 0; i < keywords.length; i++) {
          const kw = keywords[i];
          if (kw && textLower.includes(kw.toLowerCase())) return false;
        }
      }
    }
    return true;
  }

  function getStoredDanmakuSizeEntry() {
    const sizeKey = getDanmakuSettings().size;
    return (
      DANMAKU_SIZES.find((entry) => entry.key === sizeKey) ||
      DANMAKU_SIZES.find((entry) => entry.key === DEFAULT_DANMAKU_SIZE_KEY) ||
      DANMAKU_SIZES[0]
    );
  }

  function getDanmakuScale() {
    if (
      typeof window.dm_scale === "number" &&
      Number.isFinite(window.dm_scale) &&
      window.dm_scale > 0
    ) {
      return window.dm_scale;
    }
    const entry = getStoredDanmakuSizeEntry();
    window.dm_scale = entry.scale;
    return entry.scale;
  }

  function scaleDanmakuComment(c, scale, isRunning) {
    const style = c?.style;
    if (!style || typeof style !== "object") return false;
    let baseline = danmakuFontBaselines.get(style);
    if (!baseline) {
      if (scale === 1) return false;
      const parsed = parseFloat(style.fontSize);
      baseline = {
        size: Number.isFinite(parsed) && parsed > 0 ? parsed : 25,
        fontSize: style.fontSize,
        font: style.font,
      };
      danmakuFontBaselines.set(style, baseline);
    }
    if (scale === 1) {
      if (baseline.fontSize === undefined) delete style.fontSize;
      else style.fontSize = baseline.fontSize;
      if (baseline.font === undefined) delete style.font;
      else style.font = baseline.font;
    } else {
      const px = Math.max(12, Math.round(baseline.size * scale)) + "px";
      style.fontSize = px;
      style.font =
        typeof baseline.font === "string" && baseline.font
          ? baseline.font.replace(/\d+(?:\.\d+)?px/, px)
          : px + " sans-serif";
    }
    if (c.node && c.node.style) {
      if (c.style.font) c.node.style.font = c.style.font;
      if (c.style.fontSize) c.node.style.fontSize = c.style.fontSize;
    }
    if (isRunning) {
      return Boolean(c.node);
    }
    delete c.width;
    delete c.height;
    return false;
  }

  function applyDanmakuScaleToInstance(dm) {
    const target = dm || window.dm;
    const scale = getDanmakuScale();
    if (!target) return scale;
    const runningList = Array.isArray(target._?.runningList) ? target._.runningList : [];
    const runningSet = new Set(runningList);
    const runningToMeasure = [];
    if (Array.isArray(target.comments)) {
      for (let i = 0; i < target.comments.length; i++) {
        const c = target.comments[i];
        if (scaleDanmakuComment(c, scale, runningSet.has(c))) {
          runningToMeasure.push(c);
        }
      }
    }
    for (let i = 0; i < runningToMeasure.length; i++) {
      const c = runningToMeasure[i];
      const nextW = c.node.offsetWidth;
      const nextH = c.node.offsetHeight;
      if (nextW > 0) c.width = nextW;
      if (nextH > 0) c.height = nextH;
    }
    if (!target._mikuEmitWrapped && typeof target.emit === "function") {
      const origEmit = target.emit;
      target.emit = function (obj) {
        if (obj && typeof obj === "object") {
          if (!shouldShowDanmakuComment(obj, getDanmakuSettings())) {
            return this;
          }
          scaleDanmakuComment(obj, getDanmakuScale(), false);
        }
        return origEmit.call(this, obj);
      };
      target._mikuEmitWrapped = true;
    }
    return scale;
  }

  function applyDanmakuPreferencesToInstance(dm, settings, reason, options) {
    const target = dm || window.dm;
    const cfg = settings || getDanmakuSettings();
    if (!options?.skipContainerStyle) {
      applyDanmakuContainerStyle(cfg, target && target._ && target._.container);
    }
    if (!target) return cfg;

    if (typeof target.speed === "number" || target._) {
      target.speed = getDanmakuSpeedPx(cfg.speed);
    }

    const shouldRefilter =
      !reason || reason === "filter" || reason === "reset" || reason === "storage";
    const shouldScale =
      reason !== "opacity" && reason !== "speed" && reason !== "area" && reason !== "enabled";
    const shouldResize =
      reason !== "mount" && reason !== "opacity" && reason !== "speed" && reason !== "enabled";

    if (shouldRefilter && Array.isArray(target.comments)) {
      if (!Array.isArray(target._mikuAllComments)) {
        target._mikuAllComments = target.comments.slice();
      }
      const filtered = target._mikuAllComments.filter((c) => shouldShowDanmakuComment(c, cfg));
      target.comments.length = 0;
      for (let i = 0; i < filtered.length; i++) {
        target.comments.push(filtered[i]);
      }
      const media = target.media || (target._ && target._.media);
      if (target._ && media && typeof media.currentTime === "number") {
        const now = media.currentTime;
        let lo = 0;
        let hi = target.comments.length;
        while (lo < hi) {
          const mid = (lo + hi) >> 1;
          const tVal =
            typeof target.comments[mid]?.time === "number" ? target.comments[mid].time : 0;
          if (tVal < now) lo = mid + 1;
          else hi = mid;
        }
        target._.position = lo;
      }
    }

    if (shouldRefilter && target._ && Array.isArray(target._.runningList)) {
      for (let i = target._.runningList.length - 1; i >= 0; i--) {
        const c = target._.runningList[i];
        if (!shouldShowDanmakuComment(c, cfg)) {
          if (c.node && c.node.parentNode) {
            c.node.parentNode.removeChild(c.node);
          }
          target._.runningList.splice(i, 1);
        }
      }
    }

    if (shouldScale) {
      applyDanmakuScaleToInstance(target);
    }
    if (shouldResize && typeof target.resize === "function") {
      try {
        target.resize();
      } catch {}
    }
    return cfg;
  }

  function blocksPlayerShortcut(event) {
    if (event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return true;
    const target = event.target;
    if (target instanceof Element) {
      if (
        target.isContentEditable ||
        target.closest("input, textarea, select, [contenteditable=''], [contenteditable='true']")
      ) {
        return true;
      }
      if (
        target.closest(
          "[role='menu'], [role='menuitem'], [role='dialog'], [role='listbox'], [role='option'], [data-volume-slider], [data-player-drawer]"
        )
      ) {
        return true;
      }
      const interactive = target.closest("a, button, [role='button'], [role='slider'], summary");
      if (interactive && (event.key === " " || event.key === "Enter")) {
        return true;
      }
    }
    return false;
  }

  let activeInstance = null;
  let statsProvider = null;

  function createController(root, video, opts) {
    const isLive = Boolean(opts && opts.isLive);
    const isAudio = Boolean(
      (opts && opts.isAudio) ||
      (typeof root.closest === "function" &&
        root.closest("[data-audio-mode='true'], .miku-audio-card"))
    );
    const ac = new AbortController();
    const signal = ac.signal;

    const gestureLayer = root.querySelector("[data-player-gesture-layer]");
    const spinner = root.querySelector("[data-player-spinner]");
    const hudPill = root.querySelector("[data-player-hud-pill]");
    const hudIcon = root.querySelector("[data-player-hud-icon]");
    const hudText = root.querySelector("[data-player-hud-text]");
    const bottomBar = root.querySelector("[data-skin-bottom]");
    const transportPill = root.querySelector("[data-transport-pill]");
    const playBtn = root.querySelector("[data-play-btn]");
    const iconPlay = root.querySelector("[data-icon-play]");
    const iconPause = root.querySelector("[data-icon-pause]");
    const iconReplay = root.querySelector("[data-icon-replay]");
    const volumeGroup = root.querySelector("[data-volume-group]");
    const muteBtn = root.querySelector("[data-mute-btn]");
    const iconVolHigh = root.querySelector("[data-icon-vol-high]");
    const iconVolLow = root.querySelector("[data-icon-vol-low]");
    const iconVolMuted = root.querySelector("[data-icon-vol-muted]");
    const volumeSlider = root.querySelector("[data-volume-slider]");
    const volumeFill = root.querySelector("[data-volume-fill]");
    const volumeThumb = root.querySelector("[data-volume-thumb]");
    const liveBtn = root.querySelector("[data-live-btn]");
    const timeCurrent = root.querySelector("[data-time-current]");
    const timeDuration = root.querySelector("[data-time-duration]");
    const timeCurrentCompact = root.querySelector("[data-time-current-compact]");
    const timeDurationCompact = root.querySelector("[data-time-duration-compact]");
    const timeToggleBtns = root.querySelectorAll("[data-time-toggle]");
    const scrubber = root.querySelector("[data-scrubber]");
    const scrubberBuffer = root.querySelector("[data-scrubber-buffer]");
    const scrubberFill = root.querySelector("[data-scrubber-fill]");
    const scrubberChapters = root.querySelector("[data-scrubber-chapters]");
    const scrubberHeatmap = root.querySelector("[data-scrubber-heatmap]");
    const scrubberThumb = root.querySelector("[data-scrubber-thumb]");
    const scrubberTooltip = root.querySelector("[data-scrubber-tooltip]");
    const scrubberPreview = root.querySelector("[data-scrubber-preview]");
    const scrubberChapter = root.querySelector("[data-scrubber-chapter]");
    const scrubberDensity = root.querySelector("[data-scrubber-density]");
    const scrubberTime = root.querySelector("[data-scrubber-time]");
    const captionStage = root.querySelector("#miku-caption-stage");
    const contextMenuEl = root.querySelector("#miku-player-context-menu");
    const loopBtn = root.querySelector("[data-loop-btn]");
    const chaptersBtn =
      root.querySelector("#chapters-btn") || root.querySelector("[data-chapter-pill]");
    const chaptersBtnLabel = chaptersBtn?.querySelector("[data-chapter-pill-label]") || null;
    const chaptersMenu = root.querySelector("#chapters-menu");
    const chaptersHeading = chaptersMenu?.querySelector("[data-chapters-heading]") || null;
    const chaptersCloseBtn = chaptersMenu?.querySelector("[data-chapters-close]") || null;
    const chaptersList = root.querySelector("#chapters-list");
    const danmakuBtn = root.querySelector("#danmaku-toggle");
    const captionsBtn = root.querySelector("#captions-btn");
    const captionsMenu = root.querySelector("#captions-menu");
    const captionsList = root.querySelector("#captions-list");
    const repeatBtn = root.querySelector("[data-repeat-btn]");
    const speedBtn = root.querySelector("[data-speed-btn]");
    const danmakuContainer =
      root.querySelector("#danmaku-container") || document.getElementById("danmaku-container");
    const captionsSelect = root.querySelector("[data-captions-select]");
    const subtitleEntries =
      (captionsBtn || captionsSelect) && typeof video.querySelectorAll === "function"
        ? Array.from(
            video.querySelectorAll("track[kind='subtitles'], track[kind='captions']"),
            (el) => {
              const track = el.track;
              if (!track) return null;
              const srclang =
                el.srclang ||
                (typeof el.getAttribute === "function" ? el.getAttribute("srclang") : "") ||
                track.language ||
                "";
              const label =
                el.label ||
                (typeof el.getAttribute === "function" ? el.getAttribute("label") : "") ||
                track.label ||
                srclang;
              return { el, track, srclang, label };
            }
          ).filter(Boolean)
        : [];
    const renderedSubtitles = subtitleEntries.length
      ? subtitleEntries.map((entry) => entry.track)
      : captionsSelect
        ? Array.from(video.textTracks || []).filter(
            (track) => track && (track.kind === "subtitles" || track.kind === "captions")
          )
        : [];
    const settingsBtn = root.querySelector("#quality-btn");
    const settingsMenu = root.querySelector("#quality-menu");
    const settingsList = root.querySelector("#quality-list");
    const shortcutsModal = root.querySelector("[data-shortcuts-modal]");
    const shortcutsPanel = root.querySelector("[data-shortcuts-panel]");
    const shortcutsCloseBtn = root.querySelector("[data-shortcuts-close]");
    const drawerToggleBtn = root.querySelector("[data-drawer-toggle]");
    const drawer = root.querySelector("[data-player-drawer]");
    const drawerCloseBtn = root.querySelector("[data-drawer-close]");
    const drawerTabs = root.querySelector("[data-player-drawer-tabs]");
    const drawerBody = root.querySelector("[data-player-drawer-body]");
    const pipBtn = root.querySelector("[data-pip-btn]");
    const theaterBtn = root.querySelector("[data-theater-btn]");
    const iconTheaterEnter = root.querySelector("[data-icon-theater-enter]");
    const iconTheaterExit = root.querySelector("[data-icon-theater-exit]");
    const fullscreenBtn = root.querySelector("[data-fullscreen-btn]");
    const iconFsEnter = root.querySelector("[data-icon-fs-enter]");
    const iconFsExit = root.querySelector("[data-icon-fs-exit]");
    const lockBtn = root.querySelector("[data-lock-btn]");
    const iconLocked = root.querySelector("[data-icon-locked]");
    const iconUnlocked = root.querySelector("[data-icon-unlocked]");
    const mobileSheet = root.querySelector("[data-mobile-sheet]");
    const mobileSheetBackdrop = root.querySelector("[data-mobile-sheet-backdrop]");
    const mobileSheetPanel = root.querySelector("[data-mobile-sheet-panel]");
    const mobileSheetHandle = root.querySelector("[data-mobile-sheet-handle]");
    const mobileSheetTitle = root.querySelector("[data-mobile-sheet-title]");
    const mobileSheetClose = root.querySelector("[data-mobile-sheet-close]");
    const mobileSheetSettings = root.querySelector("[data-mobile-sheet-settings]");
    const mobileSheetCaptions = root.querySelector("[data-mobile-sheet-captions]");
    const mobileOptionsCard = root.querySelector("[data-mobile-options-card]");
    const mobileMuteBtn = root.querySelector("[data-mobile-mute-btn]");
    const mobileIconVolHigh = root.querySelector("[data-mobile-icon-vol-high]");
    const mobileIconVolMuted = root.querySelector("[data-mobile-icon-vol-muted]");
    const mobileVolumeSlider = root.querySelector("[data-mobile-volume-slider]");
    const mobileVolumeFill = root.querySelector("[data-mobile-volume-fill]");
    const mobileVolumeThumb = root.querySelector("[data-mobile-volume-thumb]");
    const mobileVolumeReadout = root.querySelector("[data-mobile-volume-readout]");
    const mobileBoostPills = root.querySelectorAll("[data-mobile-boost-level]");
    const mobileSleepRow = root.querySelector("[data-mobile-sleep-row]");
    const mobileSleepValue = root.querySelector("[data-mobile-sleep-value]");
    const mobileSleepChevron = root.querySelector("[data-mobile-sleep-chevron]");
    const mobileSleepOptions = root.querySelector("[data-mobile-sleep-options]");
    const mobileSecondaryCaptionSection = root.querySelector(
      "[data-mobile-secondary-caption-section]"
    );
    const mobileSecondaryCaptionRow = root.querySelector("[data-mobile-secondary-caption-row]");
    const mobileSecondaryCaptionValue = root.querySelector("[data-mobile-secondary-caption-value]");
    const mobileSecondaryCaptionChevron = root.querySelector(
      "[data-mobile-secondary-caption-chevron]"
    );
    const mobileSecondaryCaptionTracks = root.querySelector(
      "[data-mobile-secondary-caption-options]"
    );
    const mobileTranscriptSection = root.querySelector("[data-mobile-transcript-section]");
    const mobileTranscriptRow = root.querySelector("[data-mobile-transcript-row]");
    const mobileTranscriptChevron = root.querySelector("[data-mobile-transcript-chevron]");
    const mobileTranscriptPanel = root.querySelector("[data-mobile-transcript-panel]");
    const mobileSpeedPills = root.querySelectorAll("[data-mobile-speed-rate]");
    const mobileQualitySection = root.querySelector("[data-mobile-quality-section]");
    const mobileQualityRow = root.querySelector("[data-mobile-quality-row]");
    const mobileQualityValue = root.querySelector("[data-mobile-quality-value]");
    const mobileQualityChevron = root.querySelector("[data-mobile-quality-chevron]");
    const mobileQualityOptions = root.querySelector("[data-mobile-quality-options]");
    const mobileCodecSection = root.querySelector("[data-mobile-codec-section]");
    const mobileCodecRow = root.querySelector("[data-mobile-codec-row]");
    const mobileCodecValue = root.querySelector("[data-mobile-codec-value]");
    const mobileCodecChevron = root.querySelector("[data-mobile-codec-chevron]");
    const mobileCodecOptions = root.querySelector("[data-mobile-codec-options]");
    const mobileAudioSection = root.querySelector("[data-mobile-audio-section]");
    const mobileAudioRow = root.querySelector("[data-mobile-audio-row]");
    const mobileAudioValue = root.querySelector("[data-mobile-audio-value]");
    const mobileAudioChevron = root.querySelector("[data-mobile-audio-chevron]");
    const mobileAudioOptions = root.querySelector("[data-mobile-audio-options]");
    const mobileDanmakuSwitch = root.querySelector("[data-mobile-danmaku-switch]");
    const mobileDanmakuKnob = root.querySelector("[data-mobile-danmaku-knob]");
    const mobileDanmakuCheck = root.querySelector("[data-mobile-danmaku-check]");
    const mobileLoopSwitch = root.querySelector("[data-mobile-loop-switch]");
    const mobileLoopKnob = root.querySelector("[data-mobile-loop-knob]");
    const mobileLoopCheck = root.querySelector("[data-mobile-loop-check]");
    const mobileDanmakuSettingsRow = root.querySelector("[data-mobile-danmaku-settings-row]");
    const mobileDanmakuSettingsChevron = root.querySelector(
      "[data-mobile-danmaku-settings-chevron]"
    );
    const mobileDanmakuSettingsPanel = root.querySelector("[data-mobile-danmaku-settings-panel]");
    const mobileStatsSwitch = root.querySelector("[data-mobile-stats-switch]");
    const mobileStatsKnob = root.querySelector("[data-mobile-stats-knob]");
    const mobileStatsCheck = root.querySelector("[data-mobile-stats-check]");
    const statsOverlay = root.querySelector("[data-stats-overlay]");
    const statsCopyBtn = root.querySelector("[data-stats-copy]");
    const statsCloseBtn = root.querySelector("[data-stats-close]");
    const statsEngineEl = root.querySelector("[data-stats-engine]");
    const statsVideoCodecEl = root.querySelector("[data-stats-video-codec]");
    const statsAudioCodecEl = root.querySelector("[data-stats-audio-codec]");
    const statsResolutionEl = root.querySelector("[data-stats-resolution]");
    const statsViewportEl = root.querySelector("[data-stats-viewport]");
    const statsDroppedFramesEl = root.querySelector("[data-stats-dropped-frames]");
    const statsBufferAheadEl = root.querySelector("[data-stats-buffer-ahead]");
    const statsReconnectsEl = root.querySelector("[data-stats-reconnects]");

    let statsOpen = false;
    let statsTimer = null;
    let statsCopyTimer = null;
    const mobileCaptionsTracks = root.querySelector("[data-mobile-captions-tracks]");
    const mobileCaptionSettingsRow = root.querySelector("[data-mobile-caption-settings-row]");
    const mobileCaptionSettingsChevron = root.querySelector(
      "[data-mobile-caption-settings-chevron]"
    );
    const mobileCaptionSettingsPanel = root.querySelector("[data-mobile-caption-settings-panel]");
    const mobileChaptersSection = root.querySelector("[data-mobile-chapters-section]");
    const mobileChaptersRow = root.querySelector("[data-mobile-chapters-row]");
    const mobileChaptersValue = root.querySelector("[data-mobile-chapters-value]");
    const mobileChaptersChevron = root.querySelector("[data-mobile-chapters-chevron]");
    const mobileChaptersList = root.querySelector("[data-mobile-chapters-list]");

    const upNextOverlay = root.querySelector("[data-up-next-overlay]");
    const upNextLabel = upNextOverlay ? upNextOverlay.querySelector("[data-up-next-label]") : null;
    const upNextBar = upNextOverlay ? upNextOverlay.querySelector("[data-up-next-bar]") : null;
    const upNextThumb = upNextOverlay ? upNextOverlay.querySelector("[data-up-next-thumb]") : null;
    const upNextDuration = upNextOverlay
      ? upNextOverlay.querySelector("[data-up-next-duration]")
      : null;
    const upNextTitle = upNextOverlay ? upNextOverlay.querySelector("[data-up-next-title]") : null;
    const upNextAuthor = upNextOverlay
      ? upNextOverlay.querySelector("[data-up-next-author]")
      : null;
    const upNextPlayBtn = upNextOverlay ? upNextOverlay.querySelector("[data-up-next-play]") : null;
    const upNextCancelBtn = upNextOverlay
      ? upNextOverlay.querySelector("[data-up-next-cancel]")
      : null;
    const upNextReplayBtn = upNextOverlay
      ? upNextOverlay.querySelector("[data-up-next-replay]")
      : null;

    let idleTimer = null;
    let stallTimer = null;
    let hudTimer = null;
    let resumeToastTimer = null;
    let resumeToastEl = null;
    let upNextOpen = false;
    let upNextTimer = null;
    let upNextCallbacks = null;
    let lastProgressSaveAt = 0;
    let clickTimer = null;
    let lockHideTimer = null;
    let lastTapAt = 0;
    let lastTapRegion = null;
    let pointerInBar = false;
    let scrubPointerId = null;
    let pendingSeekTime = null;
    let scrubRafId = null;
    let pendingPointerClientX = null;
    let cachedScrubberRect = null;
    let cachedTooltipWidth = 0;
    let tooltipWidthDirty = true;
    let lastTooltipRich = null;
    let lastTooltipChapterTitle = null;
    let lastPreviewFrame = null;
    let scrubberResizeObserver = null;
    let volumePointerId = null;
    let mobileVolumePointerId = null;
    let hasPlayedOnce = false;
    let settingsOpen = false;
    let drawerOpen = false;
    let reparentedEl = null;
    let activeDrawerPanelKey = null;
    let reparentedPanels = [];
    let timelineData = { storyboard: null, chapters: [] };
    let danmakuData = { comments: [], histogram: [] };
    let activeChapterIdx = -1;
    let chaptersOpen = false;
    let contextMenuOpen = false;
    let contextMenuInvoker = null;
    let sleepMode = "off";
    let sleepDeadline = null;
    let sleepIntervalId = null;
    let boostLevel = 1;
    let boostAudioCtx = null;
    let boostGainNode = null;
    let primaryCaptionTrack = null;
    let secondaryCaptionTrack = null;
    let captionOffsetSec = 0;
    const captionCueOriginals = new WeakMap();
    let inPipCaptionHandoff = false;
    let mobileSheetOpen = false;
    let mobileSheetMode = "settings";
    let menuInvoker = null;
    let helpDialog = null;
    let shortcutsOpen = false;
    let shortcutsInvoker = null;
    let captionsOpen = false;
    let captionsMenuInvoker = null;
    let lastActiveTrack = null;
    let userChangedCaptions = false;
    let captionStyle = loadCaptionStyle();
    let lastSeekAt = 0;
    let seekAccum = 0;
    let savedVolume = 1;
    let showRemainingTime = storageGet(TIME_REMAINING_STORAGE_KEY) === "1";
    let loopEnabled = !isLive && storageGet(LOOP_STORAGE_KEY) === "1";
    let cssFullscreen = false;
    let screenLocked = false;
    let brightness = 1;
    let touchPointerId = null;
    let touchStartX = 0;
    let touchStartY = 0;
    let touchMoved = false;
    let longPressTimer = null;
    let longPressActive = false;
    let preLongPressRate = 1;
    let swipeMode = null;
    let swipeStartTime = 0;
    let swipeStartVol = 1;
    let swipeStartBrightness = 1;
    let pendingSwipeSeekTime = null;
    let sheetDragPointerId = null;
    let sheetDragStartY = 0;
    let sheetDragDeltaY = 0;
    let lastScrubberPct = null;
    let lastScrubberCurSec = null;
    let lastScrubberDurSec = null;
    let lastScrubberCurStr = null;
    let lastScrubberTotalStr = null;
    let lastScrubberRightStr = null;
    let lastScrubberAriaValueText = null;
    let lastScrubberShowRemaining = null;
    let lastBufferLeft = null;
    let lastBufferWidth = null;
    let lastBufferedStart = -1;
    let lastBufferedEnd = -1;

    getDanmakuScale();
    if (!isLive) {
      video.loop = loopEnabled;
    }

    function hydratePartNav() {
      if (isLive || !transportPill || !window.player_nav) return;
      const nav = window.player_nav;
      const linkClass = isAudio
        ? "miku-audio-ctrl-btn relative inline-flex size-10 @max-md:size-9 shrink-0 cursor-pointer touch-manipulation items-center justify-center rounded-full text-on-surface dark:text-white outline-none transition-transform duration-150 ease-out motion-reduce:transition-none active:scale-95 focus-visible:ring-2 focus-visible:ring-[var(--md-sys-color-primary,#a85383)] dark:focus-visible:ring-white"
        : "relative inline-flex size-10 shrink-0 cursor-pointer touch-manipulation items-center justify-center rounded-full text-white outline-none transition-transform duration-150 ease-out motion-reduce:transition-none before:pointer-events-none before:absolute before:inset-1 before:rounded-full before:transition-colors before:duration-150 hover:before:bg-white/15 active:scale-95 focus-visible:ring-2 focus-visible:ring-white";
      if (nav.prevUrl && !root.querySelector("[data-prev-part]")) {
        const a = document.createElement("a");
        a.href = nav.prevUrl;
        a.setAttribute("data-prev-part", "");
        a.setAttribute("aria-label", I18n.t("Previous part"));
        a.setAttribute("title", I18n.t("Previous part"));
        a.className = linkClass;
        a.innerHTML = PART_NAV_ICONS.prev;
        if (playBtn && playBtn.parentNode === transportPill) {
          transportPill.insertBefore(a, playBtn);
        } else {
          transportPill.appendChild(a);
        }
      }
      if (nav.nextUrl && !root.querySelector("[data-next-part]")) {
        const a = document.createElement("a");
        a.href = nav.nextUrl;
        a.setAttribute("data-next-part", "");
        a.setAttribute("aria-label", I18n.t("Next part"));
        a.setAttribute("title", I18n.t("Next part"));
        a.className = linkClass;
        a.innerHTML = PART_NAV_ICONS.next;
        transportPill.appendChild(a);
      }
    }

    hydratePartNav();

    const storedVol = parseFloat(storageGet(VOLUME_STORAGE_KEY));
    if (Number.isFinite(storedVol) && storedVol >= 0 && storedVol <= 1) {
      video.volume = storedVol;
      if (storedVol > 0) savedVolume = storedVol;
    }
    const storedMuted = storageGet(MUTED_STORAGE_KEY);
    if (storedMuted === "1") {
      video.muted = true;
    }
    if (!isLive) {
      const storedSpeed = parseFloat(storageGet(SPEED_STORAGE_KEY));
      video.playbackRate = PLAYBACK_SPEEDS.includes(storedSpeed) ? storedSpeed : 1;
    }

    function isMobileViewport() {
      return Boolean(
        typeof window.matchMedia === "function" &&
        window.matchMedia("(max-width: 767.98px)").matches
      );
    }

    function isFullscreen() {
      return Boolean(
        document.fullscreenElement === root ||
        document.webkitFullscreenElement === root ||
        cssFullscreen
      );
    }

    function setBtnLabel(btn, text) {
      if (!btn) return;
      btn.setAttribute("aria-label", text);
      btn.setAttribute("title", text);
    }

    let lastHudIconName = null;
    let volumeStorageDirty = false;
    const dragCancelCallbacks = [];

    function syncHudIcon(iconName) {
      if (iconName === lastHudIconName) return;
      lastHudIconName = iconName;
      hudIcon.innerHTML = HUD_ICONS[iconName] || "";
      hudIcon.classList.toggle("hidden", !HUD_ICONS[iconName]);
    }

    function showHud(iconName, text) {
      if (!hudPill || !hudIcon || !hudText) return;
      if (hudTimer) clearTimeout(hudTimer);
      hudPill.removeAttribute("data-hud-persistent");
      syncHudIcon(iconName);
      hudText.textContent = text || "";
      hudText.classList.toggle("hidden", !text);
      hudPill.removeAttribute("data-hud-active");
      void hudPill.offsetWidth;
      hudPill.setAttribute("data-hud-active", "");
      hudTimer = setTimeout(() => {
        hudPill.removeAttribute("data-hud-active");
        hudTimer = null;
      }, HUD_DURATION_MS);
    }

    function showPersistentHud(iconName, text) {
      if (!hudPill || !hudIcon || !hudText) return;
      if (hudTimer) {
        clearTimeout(hudTimer);
        hudTimer = null;
      }
      hudPill.removeAttribute("data-hud-active");
      syncHudIcon(iconName);
      hudText.textContent = text || "";
      hudText.classList.toggle("hidden", !text);
      hudPill.setAttribute("data-hud-persistent", "");
    }

    function hidePersistentHud() {
      if (!hudPill) return;
      hudPill.removeAttribute("data-hud-persistent");
    }

    function setBrightness(next) {
      brightness = clamp(next, MIN_BRIGHTNESS, MAX_BRIGHTNESS);
      const pct = Math.round(brightness * 100);
      if (root.style && typeof root.style.setProperty === "function") {
        if (pct === 100) {
          root.style.removeProperty?.("--player-brightness");
        } else {
          root.style.setProperty("--player-brightness", brightness.toFixed(2));
        }
      }
      if (pct === 100) {
        root.removeAttribute?.("data-brightness-active");
      } else {
        root.setAttribute?.("data-brightness-active", "true");
      }
      if (root.dataset) {
        root.dataset.brightness = String(pct);
      }
      return pct;
    }

    function syncLockBtnVisibility(visible) {
      if (!lockBtn) return;
      const show = isFullscreen() && visible;
      lockBtn.classList.toggle("hidden", !show);
      lockBtn.classList.toggle("inline-flex", show);
    }

    function showLockButtonBriefly() {
      if (!lockBtn || !isFullscreen()) return;
      syncLockBtnVisibility(true);
      if (lockHideTimer) clearTimeout(lockHideTimer);
      lockHideTimer = setTimeout(() => {
        lockHideTimer = null;
        if (screenLocked) syncLockBtnVisibility(false);
      }, IDLE_MS);
    }

    function syncLockState() {
      if (screenLocked) {
        root.setAttribute("data-screen-locked", "true");
      } else {
        root.removeAttribute("data-screen-locked");
      }
      if (lockBtn) {
        lockBtn.setAttribute("aria-pressed", screenLocked ? "true" : "false");
        setBtnLabel(lockBtn, screenLocked ? I18n.t("Unlock screen") : I18n.t("Lock screen"));
      }
      if (iconLocked) iconLocked.classList.toggle("hidden", !screenLocked);
      if (iconUnlocked) iconUnlocked.classList.toggle("hidden", screenLocked);
    }

    function toggleScreenLock() {
      if (!isFullscreen()) return;
      screenLocked = !screenLocked;
      syncLockState();
      if (screenLocked) {
        closeSettings();
        if (bottomBar) bottomBar.removeAttribute("data-visible");
        showLockButtonBriefly();
        showHud("lock", I18n.t("Screen locked"));
      } else {
        if (lockHideTimer) {
          clearTimeout(lockHideTimer);
          lockHideTimer = null;
        }
        showControls(true);
        showHud("unlock", I18n.t("Screen unlocked"));
      }
    }

    function setSpinnerVisible(visible) {
      if (!spinner) return;
      spinner.classList.toggle("hidden", !visible);
      spinner.classList.toggle("flex", visible);
    }

    function clearStallTimer() {
      if (stallTimer) {
        clearTimeout(stallTimer);
        stallTimer = null;
      }
    }

    function areControlsVisible() {
      return Boolean(
        isAudio ||
        !bottomBar ||
        bottomBar.hasAttribute("data-visible") ||
        (typeof bottomBar.contains === "function" && bottomBar.contains(document.activeElement))
      );
    }

    function showControls(resetTimer) {
      if (!bottomBar) return;
      if (screenLocked) {
        showLockButtonBriefly();
        return;
      }
      const wasVisible = bottomBar.hasAttribute("data-visible");
      bottomBar.setAttribute("data-visible", "");
      root.removeAttribute("data-idle");
      syncLockBtnVisibility(true);
      if (!wasVisible && !isLive) {
        if (scrubPointerId === null) {
          updateScrubberVisual(video.currentTime, video.duration);
        }
        syncBufferBar();
      }
      if (!isAudio && resetTimer !== false) scheduleIdle();
    }

    function hideControls() {
      if (!bottomBar || isAudio) return;
      if (screenLocked) {
        bottomBar.removeAttribute("data-visible");
        return;
      }
      if (typeof root.matches === "function" && root.matches(":focus-visible")) {
        showControls(false);
        return;
      }
      if (
        video.paused ||
        video.ended ||
        settingsOpen ||
        shortcutsOpen ||
        captionsOpen ||
        chaptersOpen ||
        drawerOpen ||
        mobileSheetOpen ||
        scrubPointerId !== null ||
        volumePointerId !== null ||
        mobileVolumePointerId !== null ||
        swipeMode !== null ||
        pointerInBar ||
        upNextOpen
      ) {
        return;
      }
      bottomBar.removeAttribute("data-visible");
      syncLockBtnVisibility(false);
      root.setAttribute("data-idle", "");
    }

    function scheduleIdle() {
      if (idleTimer) {
        clearTimeout(idleTimer);
        idleTimer = null;
      }
      if (
        isAudio ||
        screenLocked ||
        video.paused ||
        video.ended ||
        settingsOpen ||
        shortcutsOpen ||
        captionsOpen ||
        chaptersOpen ||
        drawerOpen ||
        mobileSheetOpen ||
        upNextOpen ||
        scrubPointerId !== null ||
        volumePointerId !== null ||
        mobileVolumePointerId !== null ||
        swipeMode !== null ||
        pointerInBar
      ) {
        return;
      }
      idleTimer = setTimeout(() => {
        idleTimer = null;
        hideControls();
      }, IDLE_MS);
    }

    function hideUpNext() {
      if (upNextTimer) {
        clearInterval(upNextTimer);
        upNextTimer = null;
      }
      upNextOpen = false;
      upNextCallbacks = null;
      if (upNextOverlay) {
        upNextOverlay.classList.add("hidden");
      }
    }

    function showUpNext(target, callbacks) {
      if (!upNextOverlay || !target || !target.url) return false;
      hideUpNext();
      const totalSeconds = 5;
      let remaining = totalSeconds;
      const updateCountdown = (secs) => {
        if (upNextLabel) {
          upNextLabel.textContent = I18n.t("Up Next in %(seconds)ss", { seconds: secs });
        }
        if (upNextBar) {
          upNextBar.style.width = Math.round((secs / totalSeconds) * 100) + "%";
        }
      };
      if (upNextThumb) {
        const safePic =
          typeof target.pic === "string" && target.pic.startsWith("/proxy/pic/") ? target.pic : "";
        if (safePic) {
          upNextThumb.setAttribute("src", safePic);
          upNextThumb.classList.remove("hidden");
        } else {
          upNextThumb.removeAttribute("src");
          upNextThumb.classList.add("hidden");
        }
      }
      if (upNextDuration) {
        const durText = target.duration ? String(target.duration) : "";
        upNextDuration.textContent = durText;
        upNextDuration.classList.toggle("hidden", !durText);
      }
      if (upNextTitle) {
        upNextTitle.textContent = target.title ? String(target.title) : "";
      }
      if (upNextAuthor) {
        const authorText = target.author ? String(target.author) : "";
        upNextAuthor.textContent = authorText;
        upNextAuthor.classList.toggle("hidden", !authorText);
      }
      updateCountdown(remaining);
      upNextCallbacks = callbacks || {};
      upNextOpen = true;
      upNextOverlay.classList.remove("hidden");
      showControls(false);
      if (window.helpers && typeof window.helpers.announce === "function") {
        const upNextMsg = I18n.t("Up Next: %(title)s", { title: target.title || "" });
        window.helpers.announce(upNextMsg, "polite");
      }
      upNextTimer = setInterval(() => {
        remaining -= 1;
        if (remaining <= 0) {
          const cb = upNextCallbacks;
          hideUpNext();
          if (cb && typeof cb.onPlayNow === "function") cb.onPlayNow();
        } else {
          updateCountdown(remaining);
        }
      }, 1000);
      return true;
    }

    if (upNextPlayBtn) {
      upNextPlayBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          const cb = upNextCallbacks;
          hideUpNext();
          if (cb && typeof cb.onPlayNow === "function") cb.onPlayNow();
        },
        { signal }
      );
    }

    if (upNextCancelBtn) {
      upNextCancelBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          const cb = upNextCallbacks;
          hideUpNext();
          if (window.helpers && typeof window.helpers.announce === "function") {
            window.helpers.announce(I18n.t("Autoplay canceled"), "polite");
          }
          if (cb && typeof cb.onCancel === "function") cb.onCancel();
        },
        { signal }
      );
    }

    if (upNextReplayBtn) {
      upNextReplayBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          const cb = upNextCallbacks;
          hideUpNext();
          if (cb && typeof cb.onReplay === "function") {
            cb.onReplay();
          } else {
            video.currentTime = 0;
            const p = video.play();
            if (p && typeof p.catch === "function") p.catch(() => {});
          }
        },
        { signal }
      );
    }

    function syncPlayState() {
      const ended = Boolean(
        video.ended || (!isLive && video.duration > 1 && video.currentTime >= video.duration)
      );
      const paused = Boolean(video.paused);
      if (!ended && !paused && upNextOpen) {
        hideUpNext();
      }
      if (iconPlay) iconPlay.classList.toggle("hidden", ended || !paused);
      if (iconPause) iconPause.classList.toggle("hidden", ended || paused);
      if (iconReplay) iconReplay.classList.toggle("hidden", !ended);
      setBtnLabel(playBtn, ended ? I18n.t("Replay") : paused ? I18n.t("Play") : I18n.t("Pause"));
      if (paused || ended) {
        showControls(false);
      } else {
        scheduleIdle();
      }
    }

    function togglePlay(withHud) {
      if (video.paused || video.ended) {
        const p = video.play();
        if (p && typeof p.catch === "function") p.catch(() => {});
        if (withHud) showHud("play", "");
      } else {
        video.pause();
        if (withHud) showHud("pause", "");
      }
    }

    function syncVolumeState() {
      const effective = video.muted ? 0 : clamp(video.volume, 0, 1);
      const pct = Math.round(effective * 100);
      if (iconVolMuted) iconVolMuted.classList.toggle("hidden", effective > 0);
      if (iconVolLow) iconVolLow.classList.toggle("hidden", effective === 0 || effective >= 0.5);
      if (iconVolHigh) iconVolHigh.classList.toggle("hidden", effective < 0.5);
      setBtnLabel(muteBtn, effective === 0 ? I18n.t("Unmute") : I18n.t("Mute"));
      if (volumeFill) volumeFill.style.width = pct + "%";
      if (volumeThumb) volumeThumb.style.left = pct + "%";
      if (volumeSlider) {
        volumeSlider.setAttribute("aria-valuenow", String(pct));
        volumeSlider.setAttribute("aria-valuetext", pct + "%");
      }
      if (mobileIconVolMuted) mobileIconVolMuted.classList.toggle("hidden", effective > 0);
      if (mobileIconVolHigh) mobileIconVolHigh.classList.toggle("hidden", effective === 0);
      setBtnLabel(mobileMuteBtn, effective === 0 ? I18n.t("Unmute") : I18n.t("Mute"));
      if (mobileVolumeFill) mobileVolumeFill.style.width = pct + "%";
      if (mobileVolumeThumb) mobileVolumeThumb.style.left = pct + "%";
      if (mobileVolumeReadout) mobileVolumeReadout.textContent = pct + "%";
      if (mobileVolumeSlider) {
        mobileVolumeSlider.setAttribute("aria-valuenow", String(pct));
        mobileVolumeSlider.setAttribute("aria-valuetext", pct + "%");
      }
    }

    function persistVolumeState() {
      volumeStorageDirty = false;
      storageSet(VOLUME_STORAGE_KEY, String(video.volume));
      storageSet(MUTED_STORAGE_KEY, video.muted ? "1" : "0");
    }

    function setVolume(next, withHud, { persist = true } = {}) {
      const clamped = clamp(next, 0, 1);
      video.volume = clamped;
      if (clamped > 0) {
        savedVolume = clamped;
        video.muted = false;
      } else {
        video.muted = true;
      }
      if (persist) {
        persistVolumeState();
      } else {
        volumeStorageDirty = true;
      }
      syncVolumeState();
      if (withHud) {
        const pct = Math.round((video.muted ? 0 : clamped) * 100);
        showHud(pct === 0 ? "muted" : "volume", pct + "%");
      }
    }

    function toggleMute(withHud) {
      if (video.muted || video.volume === 0) {
        video.muted = false;
        if (video.volume === 0) {
          video.volume = savedVolume > 0 ? savedVolume : 0.5;
        }
      } else {
        savedVolume = video.volume;
        video.muted = true;
      }
      persistVolumeState();
      syncVolumeState();
      if (withHud) {
        const pct = Math.round((video.muted ? 0 : video.volume) * 100);
        showHud(pct === 0 ? "muted" : "volume", pct + "%");
      }
    }

    function updateScrubberVisual(time, duration) {
      const safeDur = Number.isFinite(duration) && duration > 0 ? duration : 0;
      const safeTime = safeDur > 0 ? clamp(time, 0, safeDur) : 0;
      const rawPct = safeDur > 0 ? (safeTime / safeDur) * 100 : 0;
      const roundedPct = Math.round(rawPct * 100) / 100;
      if (roundedPct !== lastScrubberPct) {
        lastScrubberPct = roundedPct;
        const pctStr = roundedPct + "%";
        if (scrubberFill) scrubberFill.style.width = pctStr;
        if (scrubberThumb) scrubberThumb.style.left = pctStr;
      }

      const curSec = Math.floor(safeTime);
      const durSec = Math.floor(safeDur);
      const curChanged = curSec !== lastScrubberCurSec;
      const durChanged = durSec !== lastScrubberDurSec;
      const modeChanged = showRemainingTime !== lastScrubberShowRemaining;

      if (curChanged) {
        lastScrubberCurSec = curSec;
        lastScrubberCurStr = window.helpers.formatDuration(curSec);
        if (timeCurrent) timeCurrent.textContent = lastScrubberCurStr;
        if (timeCurrentCompact) timeCurrentCompact.textContent = lastScrubberCurStr;
        if (scrubber) scrubber.setAttribute("aria-valuenow", String(curSec));
      }

      if (durChanged) {
        lastScrubberDurSec = durSec;
        lastScrubberTotalStr = window.helpers.formatDuration(durSec);
        if (scrubber) scrubber.setAttribute("aria-valuemax", String(durSec));
      }

      if (curChanged || durChanged || modeChanged) {
        lastScrubberShowRemaining = showRemainingTime;
        const rightStr = showRemainingTime
          ? "-" + window.helpers.formatDuration(Math.max(0, durSec - curSec))
          : lastScrubberTotalStr;
        if (rightStr !== lastScrubberRightStr) {
          lastScrubberRightStr = rightStr;
          if (timeDuration) timeDuration.textContent = rightStr;
          if (timeDurationCompact) timeDurationCompact.textContent = rightStr;
        }
        if (scrubber) {
          const valueText = lastScrubberCurStr + " / " + lastScrubberTotalStr;
          if (valueText !== lastScrubberAriaValueText) {
            lastScrubberAriaValueText = valueText;
            scrubber.setAttribute("aria-valuetext", valueText);
          }
        }
      }
    }

    function toggleTimeDisplayMode() {
      showRemainingTime = !showRemainingTime;
      storageSet(TIME_REMAINING_STORAGE_KEY, showRemainingTime ? "1" : "0");
      const cur =
        scrubPointerId !== null && pendingSeekTime !== null ? pendingSeekTime : video.currentTime;
      updateScrubberVisual(cur, video.duration);
    }

    function syncBufferBar() {
      if (!scrubberBuffer || isLive) return;
      const dur = video.duration;
      const cur = video.currentTime;
      const ranges = video.buffered;
      if (Number.isFinite(dur) && dur > 0 && ranges) {
        for (let i = 0; i < ranges.length; i++) {
          const start = ranges.start(i);
          const end = ranges.end(i);
          if (cur >= start && cur <= end) {
            lastBufferedStart = start;
            lastBufferedEnd = end;
            const left = Math.round(clamp((start / dur) * 100, 0, 100) * 100) / 100;
            const right = Math.round(clamp((end / dur) * 100, left, 100) * 100) / 100;
            const width = Math.round((right - left) * 100) / 100;
            const leftStr = left + "%";
            const widthStr = width + "%";
            if (leftStr !== lastBufferLeft) {
              lastBufferLeft = leftStr;
              scrubberBuffer.style.left = leftStr;
            }
            if (widthStr !== lastBufferWidth) {
              lastBufferWidth = widthStr;
              scrubberBuffer.style.width = widthStr;
            }
            return;
          }
        }
      }
      lastBufferedStart = -1;
      lastBufferedEnd = -1;
      if (lastBufferWidth !== "0%") {
        lastBufferWidth = "0%";
        scrubberBuffer.style.width = "0%";
      }
    }

    function getRaf() {
      if (typeof requestAnimationFrame === "function") return requestAnimationFrame;
      if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
        return window.requestAnimationFrame;
      }
      return null;
    }

    function getCancelRaf() {
      if (typeof cancelAnimationFrame === "function") return cancelAnimationFrame;
      if (typeof window !== "undefined" && typeof window.cancelAnimationFrame === "function") {
        return window.cancelAnimationFrame;
      }
      return null;
    }

    function cancelScrubberMoveFrame() {
      if (scrubRafId !== null) {
        const cancelRaf = getCancelRaf();
        if (cancelRaf) cancelRaf(scrubRafId);
        scrubRafId = null;
      }
      pendingPointerClientX = null;
    }

    function invalidateScrubberGeometry() {
      cachedScrubberRect = null;
      tooltipWidthDirty = true;
    }

    function refreshScrubberRect() {
      if (!scrubber) return null;
      const rect = scrubber.getBoundingClientRect();
      cachedScrubberRect = rect && rect.width > 0 ? rect : null;
      return rect;
    }

    function getScrubberRect() {
      if (cachedScrubberRect && cachedScrubberRect.width > 0) {
        return cachedScrubberRect;
      }
      return refreshScrubberRect();
    }

    function ratioFromRect(rect, clientX) {
      if (!rect || !rect.width) return 0;
      return clamp((clientX - rect.left) / rect.width, 0, 1);
    }

    function ratioFromPointer(el, clientX) {
      return ratioFromRect(el.getBoundingClientRect(), clientX);
    }

    function findChapterIndexAt(time) {
      const chapters = timelineData.chapters;
      if (!Array.isArray(chapters) || !chapters.length || !Number.isFinite(time)) return -1;
      let lo = 0;
      let hi = chapters.length - 1;
      let idx = -1;
      while (lo <= hi) {
        const mid = (lo + hi) >>> 1;
        if (chapters[mid].from <= time) {
          idx = mid;
          lo = mid + 1;
        } else {
          hi = mid - 1;
        }
      }
      if (idx === -1) return -1;
      const ch = chapters[idx];
      if (time >= ch.from && (time < ch.to || (idx === chapters.length - 1 && time <= ch.to))) {
        return idx;
      }
      return -1;
    }

    function findChapterAt(time) {
      const idx = findChapterIndexAt(time);
      return idx >= 0 ? timelineData.chapters[idx] : null;
    }

    function findStoryboardFrame(time) {
      const sb = timelineData.storyboard;
      if (!sb || !Array.isArray(sb.images) || !sb.images.length) return null;
      const index = Array.isArray(sb.index) ? sb.index : [];
      if (!index.length) return null;
      let lo = 0;
      let hi = index.length - 1;
      let frameIdx = 0;
      while (lo <= hi) {
        const mid = (lo + hi) >>> 1;
        if (index[mid] <= time) {
          frameIdx = mid;
          lo = mid + 1;
        } else {
          hi = mid - 1;
        }
      }
      const xLen = Number(sb.img_x_len) > 0 ? Number(sb.img_x_len) : 10;
      const yLen = Number(sb.img_y_len) > 0 ? Number(sb.img_y_len) : 10;
      const perSheet = xLen * yLen;
      const sheetIdx = Math.floor(frameIdx / perSheet);
      if (sheetIdx < 0 || sheetIdx >= sb.images.length) return null;
      const localIdx = frameIdx % perSheet;
      const col = localIdx % xLen;
      const row = Math.floor(localIdx / xLen);
      const rawW = Number(sb.img_x_size) > 0 ? Number(sb.img_x_size) : 160;
      const rawH = Number(sb.img_y_size) > 0 ? Number(sb.img_y_size) : 90;
      const displayW = 160;
      const displayH = Math.max(45, Math.round((displayW * rawH) / rawW));
      return {
        url: sb.images[sheetIdx],
        col,
        row,
        xLen,
        yLen,
        displayW,
        displayH,
      };
    }

    function renderChapterMarkers() {
      if (!scrubberChapters) return;
      scrubberChapters.innerHTML = "";
      const dur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 0;
      const chapters = timelineData.chapters;
      if (!dur || !Array.isArray(chapters) || !chapters.length) return;
      for (let i = 0; i < chapters.length; i++) {
        const start = Number(chapters[i].from);
        if (!Number.isFinite(start) || start <= 0 || start >= dur) continue;
        const marker = document.createElement("div");
        marker.className = "miku-chapter-divider";
        marker.style.left = (start / dur) * 100 + "%";
        scrubberChapters.appendChild(marker);
      }
    }

    function makeChapterRowButton(chapter, index, variant) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.dataset.chapterIndex = String(index);
      btn.setAttribute("role", variant === "desktop" ? "menuitemradio" : "button");
      btn.setAttribute("aria-checked", "false");
      btn.className =
        variant === "desktop"
          ? "miku-chapter-row w-full min-w-0 flex items-center gap-3 rounded-xl px-2.5 py-2 text-left text-white/80 hover:bg-white/10 hover:text-white transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70 cursor-pointer"
          : "miku-chapter-row w-full min-w-0 flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-white/80 hover:bg-white/10 hover:text-white transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70 cursor-pointer";
      const timeSpan = document.createElement("span");
      timeSpan.setAttribute("data-chapter-row-time", "");
      timeSpan.className = "tabular-nums text-xs text-white/50 w-12 shrink-0";
      timeSpan.textContent = window.helpers.formatDuration(Number(chapter.from));
      const titleSpan = document.createElement("span");
      titleSpan.className = "text-xs truncate min-w-0 flex-1";
      titleSpan.textContent = String(chapter.title ?? "");
      btn.appendChild(timeSpan);
      btn.appendChild(titleSpan);
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        seekToChapter(index, {
          closeDesktop: variant === "desktop",
          closeMobile: variant === "mobile",
          withHud: false,
        });
      });
      return btn;
    }

    function applyActiveChapterUI(idx) {
      const chapters = timelineData.chapters;
      const hasChapters = Array.isArray(chapters) && chapters.length > 0;
      const activeChapter = hasChapters && idx >= 0 && idx < chapters.length ? chapters[idx] : null;
      const fallbackLabel = I18n.t("Chapters");
      const labelText = activeChapter ? String(activeChapter.title ?? "") : fallbackLabel;
      if (chaptersBtnLabel) {
        chaptersBtnLabel.textContent = labelText;
      }
      if (chaptersBtn && hasChapters) {
        chaptersBtn.setAttribute("title", labelText);
      }
      if (mobileChaptersValue) {
        mobileChaptersValue.textContent = labelText;
      }
      const updateContainer = (container) => {
        if (!container) return;
        const rows = container.querySelectorAll("button[data-chapter-index]");
        rows.forEach((row) => {
          const rowIdx = Number(row.dataset.chapterIndex);
          const isCurrent = rowIdx === idx;
          row.classList.toggle("active", isCurrent);
          row.setAttribute("aria-checked", isCurrent ? "true" : "false");
          if (isCurrent) {
            row.setAttribute("aria-current", "true");
          } else {
            row.removeAttribute("aria-current");
          }
        });
      };
      updateContainer(chaptersList);
      updateContainer(mobileChaptersList);
    }

    function syncActiveChapter(timeOverride, force) {
      const chapters = timelineData.chapters;
      if (!Array.isArray(chapters) || !chapters.length) {
        if (activeChapterIdx !== -1) {
          activeChapterIdx = -1;
        }
        return;
      }
      const time =
        typeof timeOverride === "number" && Number.isFinite(timeOverride)
          ? timeOverride
          : Number(video.currentTime) || 0;
      const nextIdx = findChapterIndexAt(time);
      if (!force && nextIdx === activeChapterIdx) return;
      activeChapterIdx = nextIdx;
      applyActiveChapterUI(activeChapterIdx);
    }

    function renderChapterLists() {
      const chapters = timelineData.chapters;
      const hasChapters = !isLive && Array.isArray(chapters) && chapters.length > 0;
      if (!hasChapters && chaptersOpen) {
        closeChapters(false);
      }
      if (chaptersBtn) {
        chaptersBtn.classList.toggle("hidden", !hasChapters);
        chaptersBtn.classList.toggle("inline-flex", hasChapters);
      }
      if (mobileChaptersSection) {
        mobileChaptersSection.classList.toggle("hidden", !hasChapters);
        mobileChaptersSection.classList.toggle("flex", hasChapters);
      }
      if (chaptersHeading) {
        const chaptersTitle = I18n.t("Chapters");
        chaptersHeading.textContent = hasChapters
          ? `${chaptersTitle} (${chapters.length})`
          : chaptersTitle;
      }
      if (chaptersList) {
        chaptersList.innerHTML = "";
        if (hasChapters) {
          chapters.forEach((chapter, idx) => {
            chaptersList.appendChild(makeChapterRowButton(chapter, idx, "desktop"));
          });
        }
      }
      if (mobileChaptersList) {
        mobileChaptersList.innerHTML = "";
        if (hasChapters) {
          chapters.forEach((chapter, idx) => {
            mobileChaptersList.appendChild(makeChapterRowButton(chapter, idx, "mobile"));
          });
        }
      }
      activeChapterIdx = -1;
      if (hasChapters) {
        syncActiveChapter(video.currentTime, true);
      }
    }

    function seekToChapter(index, options) {
      const chapters = timelineData.chapters;
      if (!Array.isArray(chapters) || index < 0 || index >= chapters.length) return false;
      const chapter = chapters[index];
      const rawTarget = Number(chapter.from);
      if (!Number.isFinite(rawTarget)) return false;
      const dur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 0;
      const target = dur > 0 ? clamp(rawTarget, 0, dur) : Math.max(0, rawTarget);
      video.currentTime = target;
      if (dur > 0) {
        updateScrubberVisual(target, dur);
      }
      activeChapterIdx = index;
      applyActiveChapterUI(activeChapterIdx);
      if (options?.closeDesktop && chaptersOpen) {
        closeChapters(true);
      }
      if (options?.closeMobile && mobileSheetOpen) {
        closeMobileSheet();
      }
      if (options?.withHud) {
        showHud(options.hudIcon || "chapterNext", String(chapter.title ?? ""));
      }
      showControls(true);
      return true;
    }

    function jumpChapter(delta) {
      const chapters = timelineData.chapters;
      if (!canSeek() || !Array.isArray(chapters) || !chapters.length) return false;
      const curTime = Number(video.currentTime) || 0;
      const curIdx = findChapterIndexAt(curTime);
      let targetIdx = -1;
      if (delta > 0) {
        if (curIdx >= 0) {
          targetIdx = curIdx + 1;
        } else {
          targetIdx = chapters.findIndex((ch) => Number(ch.from) > curTime);
        }
        if (targetIdx < 0 || targetIdx >= chapters.length) return false;
        return seekToChapter(targetIdx, { withHud: true, hudIcon: "chapterNext" });
      }
      if (curIdx >= 0) {
        const elapsed = curTime - Number(chapters[curIdx].from);
        if (elapsed > 3) {
          targetIdx = curIdx;
        } else {
          targetIdx = curIdx > 0 ? curIdx - 1 : 0;
        }
      } else {
        for (let i = chapters.length - 1; i >= 0; i--) {
          if (Number(chapters[i].from) < curTime) {
            targetIdx = i;
            break;
          }
        }
        if (targetIdx < 0) targetIdx = 0;
      }
      return seekToChapter(targetIdx, { withHud: true, hudIcon: "chapterPrev" });
    }

    function setTimelineData(data) {
      timelineData = {
        storyboard: data && typeof data.storyboard === "object" ? data.storyboard : null,
        chapters: Array.isArray(data?.chapters) ? data.chapters : [],
      };
      lastPreviewFrame = null;
      tooltipWidthDirty = true;
      renderChapterMarkers();
      renderChapterLists();
    }

    function renderScrubberHeatmap() {
      if (!scrubberHeatmap) return;
      const cfg = getDanmakuSettings();
      const hist = Array.isArray(danmakuData.histogram) ? danmakuData.histogram : [];
      if (isLive || isAudio || cfg.showHeatmap === false || hist.length < 2) {
        scrubberHeatmap.innerHTML = "";
        scrubberHeatmap.classList.add("hidden");
        return;
      }
      let maxVal = 0;
      for (let i = 0; i < hist.length; i++) {
        if (hist[i] > maxVal) maxVal = hist[i];
      }
      if (maxVal <= 0) {
        scrubberHeatmap.innerHTML = "";
        scrubberHeatmap.classList.add("hidden");
        return;
      }
      const w = 100;
      const h = 22;
      const step = w / (hist.length - 1);
      const pts = [];
      for (let i = 0; i < hist.length; i++) {
        const x = +(i * step).toFixed(2);
        const y = +(h - (hist[i] / maxVal) * (h - 2) - 1).toFixed(2);
        pts.push(`${x},${y}`);
      }
      const pathD = `M 0,${h} L ${pts.join(" L ")} L ${w},${h} Z`;
      const svgNS = "http://www.w3.org/2000/svg";
      const svg = document.createElementNS(svgNS, "svg");
      svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
      svg.setAttribute("preserveAspectRatio", "none");
      svg.setAttribute("aria-hidden", "true");
      svg.className = "w-full h-full block";
      const path = document.createElementNS(svgNS, "path");
      path.setAttribute("d", pathD);
      path.setAttribute("fill", "var(--player-primary, #ff97b5)");
      path.setAttribute("fill-opacity", "0.42");
      svg.appendChild(path);
      scrubberHeatmap.innerHTML = "";
      scrubberHeatmap.appendChild(svg);
      scrubberHeatmap.classList.remove("hidden");
    }

    let danmakuListExpanded = false;
    let danmakuListFiltered = [];
    let danmakuListFollowActive = true;
    const DANMAKU_ROW_HEIGHT = 32;

    function getDanmakuListElements() {
      const card = document.getElementById("danmaku-list-card");
      if (!card) return null;
      return {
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
    }

    function renderDanmakuListWindow() {
      const els = getDanmakuListElements();
      if (!els || !els.viewport || !els.spacer || !els.items) return;
      const total = danmakuListFiltered.length;
      const totalH = total * DANMAKU_ROW_HEIGHT;
      els.spacer.style.height = totalH + "px";
      const scrollTop = els.viewport.scrollTop || 0;
      const viewH = els.viewport.clientHeight || 288;
      const overscan = 6;
      const start = Math.max(0, Math.floor(scrollTop / DANMAKU_ROW_HEIGHT) - overscan);
      const end = Math.min(total, Math.ceil((scrollTop + viewH) / DANMAKU_ROW_HEIGHT) + overscan);
      els.items.style.transform = `translateY(${start * DANMAKU_ROW_HEIGHT}px)`;
      els.items.innerHTML = "";
      if (total === 0) {
        const empty = document.createElement("div");
        empty.className = "px-3 py-4 text-center text-xs text-on-surface-variant";
        empty.textContent = I18n.t("No matching danmaku");
        els.items.appendChild(empty);
        return;
      }
      const frag = document.createDocumentFragment();
      for (let i = start; i < end; i++) {
        const c = danmakuListFiltered[i];
        const row = document.createElement("div");
        row.dataset.danmakuRow = String(i);
        row.className =
          "group flex items-center gap-2 h-8 px-2 rounded-lg hover:bg-surface-container-high text-xs";
        const seekBtn = document.createElement("button");
        seekBtn.type = "button";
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
        seekBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          if (canSeek()) {
            const target = Number(c.time) || 0;
            video.currentTime = target;
            updateScrubberVisual(target, video.duration);
          }
        });
        row.appendChild(seekBtn);

        const copyBtn = document.createElement("button");
        copyBtn.type = "button";
        copyBtn.setAttribute("aria-label", I18n.t("Copy danmaku"));
        copyBtn.className =
          "shrink-0 opacity-0 group-hover:opacity-100 focus:opacity-100 rounded px-1.5 py-0.5 text-[10px] font-medium text-on-surface-variant hover:text-primary cursor-pointer";
        copyBtn.textContent = I18n.t("Copy");
        copyBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          window.helpers?.copyToClipboard?.(String(c.text || ""));
          showHud("copy", I18n.t("Copied"));
        });
        row.appendChild(copyBtn);

        const blockBtn = document.createElement("button");
        blockBtn.type = "button";
        blockBtn.setAttribute("aria-label", I18n.t("Block danmaku"));
        blockBtn.className =
          "shrink-0 opacity-0 group-hover:opacity-100 focus:opacity-100 rounded px-1.5 py-0.5 text-[10px] font-medium text-on-surface-variant hover:text-error cursor-pointer";
        blockBtn.textContent = I18n.t("Block");
        blockBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          const val = String(c.text || "").trim();
          if (!val) return;
          const cur = getDanmakuSettings();
          const nextKeywords = normalizeDanmakuKeywords([...cur.keywords, val]);
          updateDanmakuSettings({ keywords: nextKeywords }, "filter");
          showHud("danmaku", I18n.t("Blocked keyword"));
        });
        row.appendChild(blockBtn);
        frag.appendChild(row);
      }
      els.items.appendChild(frag);
    }

    function refreshDanmakuListFilter() {
      const els = getDanmakuListElements();
      const q = String(els?.search?.value || "")
        .trim()
        .toLowerCase();
      const all = Array.isArray(danmakuData.comments) ? danmakuData.comments : [];
      danmakuListFiltered = q
        ? all.filter((c) =>
            String(c.text || "")
              .toLowerCase()
              .includes(q)
          )
        : all;
      if (els?.count) {
        els.count.textContent = String(danmakuListFiltered.length);
      }
      if (danmakuListExpanded) {
        renderDanmakuListWindow();
      }
    }

    function syncDanmakuListFollow(currentTime) {
      if (!danmakuListExpanded || !danmakuListFollowActive || !danmakuListFiltered.length) return;
      const els = getDanmakuListElements();
      if (!els || !els.viewport) return;
      const curSec = Number(currentTime) || 0;
      let lo = 0;
      let hi = danmakuListFiltered.length - 1;
      let idx = 0;
      while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        if ((Number(danmakuListFiltered[mid].time) || 0) <= curSec) {
          idx = mid;
          lo = mid + 1;
        } else {
          hi = mid - 1;
        }
      }
      const targetTop = Math.max(0, idx * DANMAKU_ROW_HEIGHT - DANMAKU_ROW_HEIGHT * 2);
      if (Math.abs(els.viewport.scrollTop - targetTop) > DANMAKU_ROW_HEIGHT) {
        els.viewport.scrollTop = targetTop;
        renderDanmakuListWindow();
      }
    }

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

    function initDanmakuListUI() {
      const els = getDanmakuListElements();
      if (!els || isLive || isAudio) return;
      if (els.toggle && els.body) {
        els.toggle.addEventListener(
          "click",
          () => {
            danmakuListExpanded = !danmakuListExpanded;
            els.body.classList.toggle("hidden", !danmakuListExpanded);
            els.toggle.setAttribute("aria-expanded", danmakuListExpanded ? "true" : "false");
            if (els.chevron) els.chevron.classList.toggle("rotate-180", danmakuListExpanded);
            if (danmakuListExpanded) {
              renderDanmakuListWindow();
              syncDanmakuListFollow(video.currentTime);
            }
          },
          { signal }
        );
      }
      if (els.search) {
        els.search.addEventListener("input", () => refreshDanmakuListFilter(), { signal });
      }
      if (els.follow) {
        danmakuListFollowActive = readTogglePressed(els.follow, true);
        syncToggleButtonState(els.follow, danmakuListFollowActive);
        els.follow.addEventListener(
          "click",
          () => {
            danmakuListFollowActive = !danmakuListFollowActive;
            syncToggleButtonState(els.follow, danmakuListFollowActive);
            if (danmakuListFollowActive) syncDanmakuListFollow(video.currentTime);
          },
          { signal }
        );
      }
      if (els.viewport) {
        els.viewport.addEventListener("scroll", () => renderDanmakuListWindow(), {
          passive: true,
          signal,
        });
      }
    }

    function setDanmakuData(comments, histogram) {
      danmakuData = {
        comments: Array.isArray(comments) ? comments : [],
        histogram: Array.isArray(histogram) ? histogram : [],
      };
      renderScrubberHeatmap();
      const els = getDanmakuListElements();
      if (els && !isLive && !isAudio) {
        els.card.classList.toggle("hidden", danmakuData.comments.length === 0);
        refreshDanmakuListFilter();
      }
      syncFullscreenState();
    }

    function updateScrubberTooltip(ratio, trackWidthOverride) {
      if (!scrubberTooltip || !scrubber) return;
      const dur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 0;
      const targetTime = ratio * dur;
      const formatted = window.helpers.formatDuration(targetTime);
      const frame = findStoryboardFrame(targetTime);
      const chapter = findChapterAt(targetTime);
      const isRich = Boolean(frame || chapter);
      const chapterTitle = chapter ? String(chapter.title ?? "") : null;

      let trackWidth =
        typeof trackWidthOverride === "number" && trackWidthOverride > 0 ? trackWidthOverride : 0;
      if (!trackWidth) {
        const rect = getScrubberRect();
        trackWidth = rect ? rect.width : 0;
      }
      if (isRich !== lastTooltipRich || chapterTitle !== lastTooltipChapterTitle) {
        tooltipWidthDirty = true;
      }
      if (tooltipWidthDirty || !cachedTooltipWidth) {
        const measured = scrubberTooltip.offsetWidth;
        if (measured > 0) {
          cachedTooltipWidth = measured;
          tooltipWidthDirty = false;
        } else {
          cachedTooltipWidth = 0;
        }
      }
      const tipWidth = cachedTooltipWidth || (frame ? 176 : 40);
      const half = tipWidth / 2;
      const px = clamp(ratio * trackWidth, half, Math.max(half, trackWidth - half));

      if (scrubberTime) {
        scrubberTime.textContent = formatted;
      } else {
        scrubberTooltip.textContent = formatted;
      }
      if (scrubberPreview) {
        if (frame) {
          const sameFrame =
            lastPreviewFrame !== null &&
            lastPreviewFrame.url === frame.url &&
            lastPreviewFrame.col === frame.col &&
            lastPreviewFrame.row === frame.row &&
            lastPreviewFrame.xLen === frame.xLen &&
            lastPreviewFrame.yLen === frame.yLen &&
            lastPreviewFrame.displayW === frame.displayW &&
            lastPreviewFrame.displayH === frame.displayH;
          if (!sameFrame) {
            scrubberPreview.classList.remove("hidden");
            scrubberPreview.style.width = frame.displayW + "px";
            scrubberPreview.style.height = frame.displayH + "px";
            scrubberPreview.style.backgroundImage =
              'url("' + String(frame.url).replace(/[\\"]/g, "\\$&") + '")';
            scrubberPreview.style.backgroundSize =
              frame.xLen * frame.displayW + "px " + frame.yLen * frame.displayH + "px";
            scrubberPreview.style.backgroundPosition =
              -frame.col * frame.displayW + "px " + -frame.row * frame.displayH + "px";
            scrubberPreview.style.backgroundRepeat = "no-repeat";
            lastPreviewFrame = frame;
          }
        } else if (lastPreviewFrame !== null || !scrubberPreview.classList.contains("hidden")) {
          scrubberPreview.classList.add("hidden");
          lastPreviewFrame = null;
        }
      }
      if (scrubberChapter && chapterTitle !== lastTooltipChapterTitle) {
        if (chapter) {
          scrubberChapter.textContent = chapter.title;
          scrubberChapter.classList.remove("hidden");
        } else {
          scrubberChapter.textContent = "";
          scrubberChapter.classList.add("hidden");
        }
      }
      if (scrubberDensity) {
        const hist = Array.isArray(danmakuData.histogram) ? danmakuData.histogram : [];
        const showHeat = getDanmakuSettings().showHeatmap !== false;
        if (!isLive && !isAudio && showHeat && hist.length > 0) {
          const bIdx = clamp(Math.floor(ratio * hist.length), 0, hist.length - 1);
          const cnt = hist[bIdx] || 0;
          if (cnt > 0) {
            scrubberDensity.textContent = I18n.t("%(count)s danmaku", { count: cnt });
            scrubberDensity.classList.remove("hidden");
          } else {
            scrubberDensity.textContent = "";
            scrubberDensity.classList.add("hidden");
          }
        } else {
          scrubberDensity.textContent = "";
          scrubberDensity.classList.add("hidden");
        }
      }
      if (isRich !== lastTooltipRich) {
        if (isRich) {
          scrubberTooltip.setAttribute("data-rich", "1");
        } else {
          scrubberTooltip.removeAttribute("data-rich");
        }
      }
      lastTooltipRich = isRich;
      lastTooltipChapterTitle = chapterTitle;
      scrubberTooltip.style.left = px + "px";
    }

    function canSeek() {
      return !isLive && Number.isFinite(video.duration) && video.duration > 0;
    }

    function seekBy(delta, withHud) {
      if (!canSeek()) return;
      const now = performance.now();
      if (now - lastSeekAt < RAPID_SEEK_WINDOW_MS && Math.sign(delta) === Math.sign(seekAccum)) {
        seekAccum += delta;
      } else {
        seekAccum = delta;
      }
      lastSeekAt = now;
      const target = clamp(video.currentTime + delta, 0, video.duration);
      video.currentTime = target;
      updateScrubberVisual(target, video.duration);
      if (withHud) {
        const sign = seekAccum > 0 ? "+" : "";
        showHud(seekAccum < 0 ? "seekBack" : "seekForward", sign + seekAccum + "s");
      }
    }

    function stepPlaybackSpeed(delta) {
      if (isLive) return false;
      const cur =
        Number.isFinite(video.playbackRate) && video.playbackRate > 0 ? video.playbackRate : 1;
      let nextRate = cur;
      if (delta > 0) {
        nextRate =
          PLAYBACK_SPEEDS.find((r) => r > cur) ?? PLAYBACK_SPEEDS[PLAYBACK_SPEEDS.length - 1];
      } else {
        for (let i = PLAYBACK_SPEEDS.length - 1; i >= 0; i--) {
          if (PLAYBACK_SPEEDS[i] < cur) {
            nextRate = PLAYBACK_SPEEDS[i];
            break;
          }
          if (i === 0) nextRate = PLAYBACK_SPEEDS[0];
        }
      }
      setPlaybackRate(nextRate, true);
      return true;
    }

    function stepFrame(delta) {
      if (isLive || !canSeek() || !video.paused) return false;
      const target = clamp(video.currentTime + delta * FRAME_STEP_SEC, 0, video.duration);
      video.currentTime = target;
      updateScrubberVisual(target, video.duration);
      showHud(delta < 0 ? "seekBack" : "seekForward", delta < 0 ? "-1f" : "+1f");
      showControls(true);
      return true;
    }

    function navigatePlaylist(delta) {
      if (isLive || typeof document.querySelectorAll !== "function") return false;
      const panels = Array.from(document.querySelectorAll("[data-playlist-panel]"));
      const activePanel = panels.find(
        (panel) => !panel.hidden && !panel.classList?.contains("hidden")
      );
      if (!activePanel || typeof activePanel.querySelectorAll !== "function") return false;
      let items = Array.from(activePanel.querySelectorAll("[data-playlist-item]"));
      if (!items.length) {
        items = Array.from(activePanel.querySelectorAll("a"));
      }
      const currentIdx = items.findIndex(
        (el) =>
          el.getAttribute("aria-current") === "page" ||
          el.getAttribute("aria-current") === "true" ||
          el.classList?.contains("bg-primary/10")
      );
      if (currentIdx === -1) return false;
      const targetItem = items[currentIdx + delta];
      if (!targetItem) return false;
      const href = targetItem.getAttribute("href") || targetItem.href;
      if (!href) return false;
      const autoplayBtn = document.getElementById("watch-queue-autoplay");
      let dest = href;
      if (autoplayBtn?.getAttribute("aria-checked") === "true") {
        try {
          const origin =
            window.location?.origin && window.location.origin !== "null"
              ? window.location.origin
              : "http://localhost";
          const url = new URL(href, origin);
          url.searchParams.set("ato", "1");
          dest = url.pathname + url.search + url.hash;
        } catch {
          dest = href + (href.includes("?") ? "&ato=1" : "?ato=1");
        }
      }
      if (window.location && typeof window.location.assign === "function") {
        window.location.assign(dest);
      } else if (window.location) {
        window.location.href = dest;
      }
      return true;
    }

    function applyCaptionStyle(style) {
      const bgEntry =
        CAPTION_BG_OPACITIES.find((item) => item.key === style.bgOpacity) ||
        CAPTION_BG_OPACITIES[2];
      const posEntry =
        CAPTION_POSITIONS.find((item) => item.key === style.position) || CAPTION_POSITIONS[0];
      if (root.style && typeof root.style.setProperty === "function") {
        root.style.setProperty("--miku-cue-font-size", style.fontSize);
        root.style.setProperty("--miku-cue-bg", bgEntry.bg);
        root.style.setProperty("--miku-cue-offset", posEntry.offset);
      } else if (root.style) {
        root.style["--miku-cue-font-size"] = style.fontSize;
        root.style["--miku-cue-bg"] = bgEntry.bg;
        root.style["--miku-cue-offset"] = posEntry.offset;
      }
    }

    function syncCaptionStyleUI() {
      const containers = [captionsList, mobileCaptionSettingsPanel].filter(Boolean);
      containers.forEach((container) => {
        container.querySelectorAll("button[data-caption-font-size]").forEach((btn) => {
          const active = btn.dataset.captionFontSize === captionStyle.fontSize;
          btn.classList.toggle("active", active);
          btn.setAttribute("aria-checked", active ? "true" : "false");
        });
        container.querySelectorAll("button[data-caption-bg-opacity]").forEach((btn) => {
          const active = btn.dataset.captionBgOpacity === captionStyle.bgOpacity;
          btn.classList.toggle("active", active);
          btn.setAttribute("aria-checked", active ? "true" : "false");
        });
        container.querySelectorAll("button[data-caption-position]").forEach((btn) => {
          const active = btn.dataset.captionPosition === captionStyle.position;
          btn.classList.toggle("active", active);
          btn.setAttribute("aria-checked", active ? "true" : "false");
        });
      });
    }

    function updateCaptionStyle(patch) {
      captionStyle = { ...captionStyle, ...patch };
      applyCaptionStyle(captionStyle);
      storageSet(CAPTIONS_STYLE_STORAGE_KEY, JSON.stringify(captionStyle));
      syncCaptionStyleUI();
    }

    function resetCaptionStyle() {
      captionStyle = { ...DEFAULT_CAPTION_STYLE };
      applyCaptionStyle(captionStyle);
      storageSet(CAPTIONS_STYLE_STORAGE_KEY, JSON.stringify(captionStyle));
      applyCaptionOffset(0);
      syncCaptionStyleUI();
    }

    function normalizeLangCode(lang) {
      return String(lang || "")
        .trim()
        .toLowerCase()
        .replace(/_/g, "-");
    }

    function getChineseScriptGroup(code) {
      if (
        code === "zh-cn" ||
        code === "zh-sg" ||
        code === "zh-hans" ||
        code.startsWith("zh-hans-")
      ) {
        return "hans";
      }
      if (
        code === "zh-tw" ||
        code === "zh-hk" ||
        code === "zh-mo" ||
        code === "zh-hant" ||
        code.startsWith("zh-hant-")
      ) {
        return "hant";
      }
      return null;
    }

    function findTrackByLang(lang) {
      if (!lang) return null;
      const target = normalizeLangCode(lang);
      if (!target) return null;
      const candidates = subtitleEntries.length
        ? subtitleEntries.map((item) => ({
            track: item.track,
            code: normalizeLangCode(item.srclang || item.track?.language),
          }))
        : renderedSubtitles
            .filter(Boolean)
            .map((track) => ({ track, code: normalizeLangCode(track.language) }));

      const exact = candidates.find((c) => c.code === target);
      if (exact) return exact.track;

      const targetZh = getChineseScriptGroup(target);
      if (targetZh) {
        const zhMatch = candidates.find((c) => getChineseScriptGroup(c.code) === targetZh);
        if (zhMatch) return zhMatch.track;
      }

      const targetPrimary = target.split("-")[0];
      if (targetPrimary) {
        const prefixMatch = candidates.find(
          (c) => c.code && c.code.split("-")[0] === targetPrimary
        );
        if (prefixMatch) return prefixMatch.track;
      }
      return null;
    }

    function getTrackLang(track) {
      if (!track) return "";
      const entry = subtitleEntries.find((item) => item.track === track);
      return entry ? entry.srclang : track.language || "";
    }

    function formatCaptionOffset(sec) {
      const rounded = Math.round(sec * 10) / 10;
      if (Math.abs(rounded) < 0.05) return "0.0s";
      return (rounded > 0 ? "+" : "") + rounded.toFixed(1) + "s";
    }

    function stripCueFormatting(rawText) {
      return String(rawText || "")
        .replace(/<[^>]+>/g, "")
        .replace(/\r?\n/g, " ")
        .trim();
    }

    function appendSanitizedCueText(container, rawText) {
      const str = String(rawText || "").replace(/\r\n?/g, "\n");
      const tokenRe = /<(\/?)(b|i|u|br)\b[^>]*>|<[^>]+>|\n/gi;
      const stack = [container];
      let lastIndex = 0;
      let match;
      while ((match = tokenRe.exec(str)) !== null) {
        if (match.index > lastIndex) {
          stack[stack.length - 1].appendChild(
            document.createTextNode(str.slice(lastIndex, match.index))
          );
        }
        const full = match[0];
        if (full === "\n") {
          stack[stack.length - 1].appendChild(document.createElement("br"));
        } else if (match[2]) {
          const isClosing = match[1] === "/";
          const tag = match[2].toLowerCase();
          if (tag === "br") {
            if (!isClosing) {
              stack[stack.length - 1].appendChild(document.createElement("br"));
            }
          } else if (!isClosing) {
            const el = document.createElement(tag);
            stack[stack.length - 1].appendChild(el);
            stack.push(el);
          } else {
            for (let i = stack.length - 1; i >= 1; i--) {
              if (stack[i].tagName && stack[i].tagName.toLowerCase() === tag) {
                stack.length = i;
                break;
              }
            }
          }
        }
        lastIndex = tokenRe.lastIndex;
      }
      if (lastIndex < str.length) {
        stack[stack.length - 1].appendChild(document.createTextNode(str.slice(lastIndex)));
      }
    }

    function getOriginalCueTiming(cue) {
      if (!cue) return { startTime: 0, endTime: 0 };
      let orig = captionCueOriginals.get(cue);
      if (!orig) {
        orig = { startTime: Number(cue.startTime) || 0, endTime: Number(cue.endTime) || 0 };
        captionCueOriginals.set(cue, orig);
      }
      return orig;
    }

    function applyOffsetToTrackCues(track) {
      if (!track || !track.cues) return;
      const cues = Array.from(track.cues);
      for (let i = 0; i < cues.length; i++) {
        const cue = cues[i];
        const orig = getOriginalCueTiming(cue);
        const shiftedStart = Math.max(0, orig.startTime + captionOffsetSec);
        const origDur = Math.max(0.05, orig.endTime - orig.startTime);
        const shiftedEnd = Math.max(shiftedStart + origDur, orig.endTime + captionOffsetSec);
        try {
          if (cue.endTime < shiftedStart) {
            cue.endTime = shiftedEnd;
            cue.startTime = shiftedStart;
          } else {
            cue.startTime = shiftedStart;
            cue.endTime = shiftedEnd;
          }
        } catch {}
      }
    }

    function syncCaptionOffsetUI() {
      const formatted = formatCaptionOffset(captionOffsetSec);
      const containers = [captionsList, mobileCaptionSettingsPanel].filter(Boolean);
      containers.forEach((container) => {
        container.querySelectorAll("[data-caption-offset-value]").forEach((el) => {
          el.textContent = formatted;
        });
      });
    }

    function applyCaptionOffset(nextOffset) {
      const clamped = clamp(Math.round((Number(nextOffset) || 0) * 10) / 10, -60, 60);
      captionOffsetSec = clamped;
      renderedSubtitles.forEach((track) => applyOffsetToTrackCues(track));
      syncCaptionOffsetUI();
      renderCaptionStage();
    }

    function renderCaptionStage() {
      if (!captionStage) return;
      if (inPipCaptionHandoff || (!primaryCaptionTrack && !secondaryCaptionTrack)) {
        captionStage.innerHTML = "";
        captionStage.classList.add("hidden");
        return;
      }
      const frag = document.createDocumentFragment();
      let count = 0;
      const appendActiveCues = (track, extraClass) => {
        if (!track || !track.activeCues) return;
        const active = Array.from(track.activeCues);
        for (let i = 0; i < active.length; i++) {
          const cue = active[i];
          if (!cue || typeof cue.text !== "string" || !cue.text.trim()) continue;
          const cueEl = document.createElement("div");
          cueEl.className = extraClass ? `miku-caption-cue ${extraClass}` : "miku-caption-cue";
          appendSanitizedCueText(cueEl, cue.text);
          frag.appendChild(cueEl);
          count++;
        }
      };
      appendActiveCues(primaryCaptionTrack, "");
      if (secondaryCaptionTrack && secondaryCaptionTrack !== primaryCaptionTrack) {
        appendActiveCues(secondaryCaptionTrack, "miku-caption-secondary");
      }
      captionStage.innerHTML = "";
      if (count > 0) {
        captionStage.appendChild(frag);
        captionStage.classList.remove("hidden");
      } else {
        captionStage.classList.add("hidden");
      }
    }

    function applySubtitleTracks(primary, secondary) {
      primaryCaptionTrack = primary || null;
      secondaryCaptionTrack = secondary && secondary !== primaryCaptionTrack ? secondary : null;
      const tracks = Array.from(video.textTracks || []).filter(
        (track) => track.kind === "subtitles" || track.kind === "captions"
      );
      const useCustomStage = Boolean(captionStage) && !inPipCaptionHandoff;
      tracks.forEach((track) => {
        let desired = "disabled";
        if (track === primaryCaptionTrack) {
          desired = useCustomStage ? "hidden" : "showing";
        } else if (track === secondaryCaptionTrack) {
          desired = "hidden";
        } else if (
          transcriptExpanded &&
          transcriptSelectedTrack &&
          track === transcriptSelectedTrack
        ) {
          desired = "hidden";
        }
        if (track.mode !== desired) {
          track.mode = desired;
        }
      });
      if (captionOffsetSec !== 0) {
        if (primaryCaptionTrack) applyOffsetToTrackCues(primaryCaptionTrack);
        if (secondaryCaptionTrack) applyOffsetToTrackCues(secondaryCaptionTrack);
      }
      syncCaptionsState();
      renderCaptionStage();
    }

    function selectSubtitleTrack(track, persist) {
      if (track) lastActiveTrack = track;
      if (persist) {
        userChangedCaptions = true;
        storageSet(CAPTIONS_ENABLED_STORAGE_KEY, track ? "1" : "0");
        const lang = getTrackLang(track);
        if (track && lang) {
          storageSet(CAPTIONS_LANG_STORAGE_KEY, lang);
          storageSet(CAPTION_LANG_STORAGE_KEY, lang);
        } else if (!track) {
          storageSet(CAPTION_LANG_STORAGE_KEY, "off");
        }
      }
      const nextSecondary = track ? secondaryCaptionTrack : null;
      applySubtitleTracks(track, nextSecondary);
    }

    function selectSecondarySubtitleTrack(track, persist) {
      const nextSecondary = track && track !== primaryCaptionTrack ? track : null;
      if (persist) {
        const lang = getTrackLang(nextSecondary);
        storageSet(CAPTIONS_SECONDARY_LANG_STORAGE_KEY, nextSecondary && lang ? lang : "off");
      }
      applySubtitleTracks(primaryCaptionTrack, nextSecondary);
    }

    function restoreSavedCaptions() {
      if (userChangedCaptions || renderedSubtitles.length === 0) return false;
      const savedSecondaryLang = storageGet(CAPTIONS_SECONDARY_LANG_STORAGE_KEY);
      const restoredSecondary =
        savedSecondaryLang && savedSecondaryLang !== "off"
          ? findTrackByLang(savedSecondaryLang)
          : null;
      const enabled = storageGet(CAPTIONS_ENABLED_STORAGE_KEY);
      if (enabled === "1") {
        const savedTrack = findTrackByLang(
          storageGet(CAPTIONS_LANG_STORAGE_KEY) || storageGet(CAPTION_LANG_STORAGE_KEY)
        );
        if (savedTrack) {
          lastActiveTrack = savedTrack;
          applySubtitleTracks(savedTrack, restoredSecondary);
          return true;
        }
      } else if (enabled === "0") {
        applySubtitleTracks(null, null);
        return true;
      } else {
        const legacyLang = storageGet(CAPTION_LANG_STORAGE_KEY);
        if (legacyLang === "off") {
          applySubtitleTracks(null, null);
          return true;
        }
        if (legacyLang) {
          const savedTrack = findTrackByLang(legacyLang);
          if (savedTrack) {
            lastActiveTrack = savedTrack;
            applySubtitleTracks(savedTrack, restoredSecondary);
            return true;
          }
        }
      }
      return false;
    }

    function enforceSingleSubtitle(preferredTrack) {
      if (preferredTrack !== undefined) {
        applySubtitleTracks(preferredTrack, preferredTrack ? secondaryCaptionTrack : null);
        return;
      }
      const tracks = Array.from(video.textTracks || []).filter(
        (track) => track.kind === "subtitles" || track.kind === "captions"
      );
      const nativeShowing = tracks.find((track) => track.mode === "showing");
      if (!inPipCaptionHandoff && nativeShowing) {
        primaryCaptionTrack = nativeShowing;
      }
      applySubtitleTracks(primaryCaptionTrack, secondaryCaptionTrack);
    }

    function syncCaptionsState() {
      const activeIndex = primaryCaptionTrack ? renderedSubtitles.indexOf(primaryCaptionTrack) : -1;
      const activeTrack = activeIndex >= 0 ? renderedSubtitles[activeIndex] : null;
      const secIndex = secondaryCaptionTrack
        ? renderedSubtitles.indexOf(secondaryCaptionTrack)
        : -1;
      const secEntry = secIndex >= 0 ? subtitleEntries[secIndex] : null;
      if (activeTrack) lastActiveTrack = activeTrack;
      if (captionsBtn) {
        captionsBtn.setAttribute("aria-pressed", activeTrack ? "true" : "false");
      }
      if (captionsSelect) {
        captionsSelect.selectedIndex = activeIndex >= 0 ? activeIndex + 1 : 0;
      }
      [captionsList, mobileCaptionsTracks].filter(Boolean).forEach((container) => {
        container.querySelectorAll("button[data-caption-track]").forEach((btn) => {
          const isOff = btn.dataset.captionTrack === "off";
          const active = isOff ? !activeTrack : Number(btn.dataset.captionTrack) === activeIndex;
          btn.classList.toggle("active", active);
          btn.setAttribute("aria-checked", active ? "true" : "false");
        });
      });
      const secLabel = secEntry ? secEntry.label || secEntry.srclang : I18n.t("Off");
      if (captionsList) {
        const secVal = captionsList.querySelector("[data-caption-secondary-value]");
        if (secVal) secVal.textContent = secLabel;
      }
      if (mobileSecondaryCaptionValue) {
        mobileSecondaryCaptionValue.textContent = secLabel;
      }
      [captionsList, mobileSecondaryCaptionTracks].filter(Boolean).forEach((container) => {
        container.querySelectorAll("button[data-secondary-caption-track]").forEach((btn) => {
          const isOff = btn.dataset.secondaryCaptionTrack === "off";
          const active = isOff
            ? !secondaryCaptionTrack
            : Number(btn.dataset.secondaryCaptionTrack) === secIndex;
          btn.classList.toggle("active", active);
          btn.setAttribute("aria-checked", active ? "true" : "false");
        });
      });
    }

    function toggleCaptions() {
      if (renderedSubtitles.length === 0) return;
      const showing = Boolean(primaryCaptionTrack);
      let preferredTrack = null;
      if (!showing) {
        preferredTrack =
          (lastActiveTrack && renderedSubtitles.includes(lastActiveTrack) && lastActiveTrack) ||
          findTrackByLang(
            storageGet(CAPTIONS_LANG_STORAGE_KEY) || storageGet(CAPTION_LANG_STORAGE_KEY)
          ) ||
          renderedSubtitles[0];
      }
      selectSubtitleTrack(preferredTrack, true);
      const entry = subtitleEntries.find((item) => item.track === preferredTrack);
      showHud(
        "captions",
        preferredTrack ? entry?.label || preferredTrack.label || I18n.t("On") : I18n.t("Off")
      );
    }

    let transcriptSelectedTrack = null;
    let transcriptCuesCache = [];
    let transcriptActiveCueIndex = -1;
    let transcriptExpanded = false;
    let transcriptAutoscrollActive = true;

    function getTranscriptElements() {
      const card = document.getElementById("transcript-card");
      if (!card) return null;
      return {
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
    }

    function buildTranscriptCueItems(track) {
      if (!track || !track.cues) return [];
      const cues = Array.from(track.cues);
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
          text,
          lower: text.toLowerCase(),
        });
      }
      return items;
    }

    function renderTranscriptListInto(container, items, query, matchCountEl) {
      if (!container) return;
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
      container.innerHTML = "";
      if (filtered.length === 0) {
        const empty = document.createElement("div");
        empty.className = "px-3 py-4 text-center text-xs text-on-surface-variant";
        empty.textContent = q ? I18n.t("No matching lines") : I18n.t("Loading transcript...");
        container.appendChild(empty);
        return;
      }
      const frag = document.createDocumentFragment();
      for (let i = 0; i < filtered.length; i++) {
        const item = filtered[i];
        const btn = document.createElement("button");
        btn.type = "button";
        btn.dataset.transcriptCue = String(item.index);
        btn.dataset.cueStart = String(item.startTime);
        btn.className =
          "w-full flex items-start gap-2.5 rounded-xl px-2.5 py-1.5 text-left text-xs transition-colors hover:bg-surface-container-high cursor-pointer outline-none focus-visible:ring-2 focus-visible:ring-primary/50";
        const ts = document.createElement("span");
        ts.className =
          "shrink-0 font-mono text-[11px] font-medium text-primary tabular-nums pt-0.5";
        ts.textContent = window.helpers.formatDuration(item.startTime);
        const txt = document.createElement("span");
        txt.className = "min-w-0 flex-1 text-on-surface leading-relaxed break-words";
        txt.textContent = item.text;
        btn.appendChild(ts);
        btn.appendChild(txt);
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          if (canSeek()) {
            video.currentTime = item.startTime;
            updateScrubberVisual(item.startTime, video.duration);
          }
          if (mobileSheetOpen) closeMobileSheet();
        });
        frag.appendChild(btn);
      }
      container.appendChild(frag);
      transcriptActiveCueIndex = -1;
      syncActiveTranscriptCue(video.currentTime);
    }

    function syncActiveTranscriptCue(currentTime) {
      if (!transcriptCuesCache.length) return;
      const curSec = Number(currentTime) || 0;
      let activeIdx = -1;
      for (let i = 0; i < transcriptCuesCache.length; i++) {
        const item = transcriptCuesCache[i];
        if (curSec >= item.startTime && curSec <= item.endTime) {
          activeIdx = item.index;
          break;
        }
      }
      if (activeIdx === transcriptActiveCueIndex) return;
      transcriptActiveCueIndex = activeIdx;
      const els = getTranscriptElements();
      const lists = [
        els?.list,
        mobileTranscriptPanel?.querySelector("[data-mobile-transcript-list]"),
      ].filter(Boolean);
      lists.forEach((listEl) => {
        let activeBtn = null;
        listEl.querySelectorAll("button[data-transcript-cue]").forEach((btn) => {
          const isAct = Number(btn.dataset.transcriptCue) === activeIdx;
          btn.classList.toggle("bg-primary/12", isAct);
          btn.classList.toggle("font-semibold", isAct);
          btn.setAttribute("aria-current", isAct ? "true" : "false");
          if (isAct) activeBtn = btn;
        });
        if (
          activeBtn &&
          els?.list === listEl &&
          transcriptAutoscrollActive &&
          typeof activeBtn.scrollIntoView === "function"
        ) {
          try {
            activeBtn.scrollIntoView({ block: "nearest", behavior: "smooth" });
          } catch {}
        }
      });
    }

    function refreshTranscriptForTrack(track) {
      if (!track) return;
      transcriptSelectedTrack = track;
      if (track.mode === "disabled") {
        track.mode = "hidden";
      }
      transcriptCuesCache = buildTranscriptCueItems(track);
      const els = getTranscriptElements();
      if (els?.list) {
        renderTranscriptListInto(
          els.list,
          transcriptCuesCache,
          els.search?.value || "",
          els.matchCount
        );
      }
      const mobileList = mobileTranscriptPanel?.querySelector("[data-mobile-transcript-list]");
      const mobileSearch = mobileTranscriptPanel?.querySelector("[data-mobile-transcript-search]");
      if (mobileList) {
        renderTranscriptListInto(mobileList, transcriptCuesCache, mobileSearch?.value || "", null);
      }
    }

    function openTranscriptPanel() {
      if (subtitleEntries.length === 0) return;
      if (isFullscreen()) {
        openDrawer("transcript");
        return;
      }
      const els = getTranscriptElements();
      if (!els) return;
      els.card.classList.remove("hidden");
      if (!transcriptExpanded && els.toggle) {
        els.toggle.click();
      }
      if (typeof els.card.scrollIntoView === "function") {
        try {
          els.card.scrollIntoView({ block: "nearest", behavior: "smooth" });
        } catch {}
      }
    }

    function initTranscriptUI() {
      if (subtitleEntries.length === 0) return;
      const els = getTranscriptElements();
      const initialTrack = primaryCaptionTrack || subtitleEntries[0]?.track || null;
      transcriptSelectedTrack = initialTrack;

      subtitleEntries.forEach((entry) => {
        if (entry.el && typeof entry.el.addEventListener === "function") {
          entry.el.addEventListener(
            "load",
            () => {
              if (captionOffsetSec !== 0) applyOffsetToTrackCues(entry.track);
              if (entry.track === transcriptSelectedTrack) {
                refreshTranscriptForTrack(entry.track);
              }
            },
            { signal }
          );
        }
      });

      if (els) {
        els.card.classList.remove("hidden");
        if (els.toggle && els.body) {
          els.toggle.addEventListener(
            "click",
            () => {
              transcriptExpanded = !transcriptExpanded;
              els.body.classList.toggle("hidden", !transcriptExpanded);
              els.toggle.setAttribute("aria-expanded", transcriptExpanded ? "true" : "false");
              if (els.chevron) els.chevron.classList.toggle("rotate-180", transcriptExpanded);
              if (transcriptExpanded && transcriptSelectedTrack) {
                refreshTranscriptForTrack(transcriptSelectedTrack);
              }
            },
            { signal }
          );
        }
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
                    refreshTranscriptForTrack(entry.track);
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
                syncActiveTranscriptCue(video.currentTime);
              }
            },
            { signal }
          );
        }
        if (els.search) {
          els.search.addEventListener(
            "input",
            () => {
              renderTranscriptListInto(
                els.list,
                transcriptCuesCache,
                els.search.value,
                els.matchCount
              );
            },
            { signal }
          );
        }
      }

      if (mobileTranscriptSection && mobileTranscriptPanel) {
        mobileTranscriptSection.classList.remove("hidden");
        if (mobileTranscriptPanel.children.length === 0) {
          const searchInput = document.createElement("input");
          searchInput.type = "search";
          searchInput.dataset.mobileTranscriptSearch = "1";
          searchInput.placeholder = I18n.t("Search transcript...");
          searchInput.className =
            "w-full rounded-lg border border-white/15 bg-black/45 px-2.5 py-1.5 text-xs text-white placeholder:text-white/45 outline-none focus:border-white/45 mb-2";
          const listWrap = document.createElement("div");
          listWrap.dataset.mobileTranscriptList = "1";
          listWrap.className = "max-h-52 overflow-y-auto flex flex-col gap-1";
          searchInput.addEventListener(
            "input",
            () => {
              renderTranscriptListInto(listWrap, transcriptCuesCache, searchInput.value, null);
            },
            { signal }
          );
          mobileTranscriptPanel.appendChild(searchInput);
          mobileTranscriptPanel.appendChild(listWrap);
        }
      }
    }

    function visibleMenuItemsIn(listEl) {
      const view = listEl?.querySelector("[data-menu-view]:not([hidden])");
      return view
        ? Array.from(view.querySelectorAll("button:not(:disabled)")).filter(
            (b) => !b.closest(".hidden")
          )
        : [];
    }

    function switchMenuViewIn(listEl, name, dir, isOpen, getInvoker, clearInvoker) {
      if (!listEl) return;
      const reduce =
        window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      const prevW = listEl.offsetWidth;
      const prevH = listEl.offsetHeight;
      listEl.querySelectorAll("[data-menu-view]").forEach((v) => {
        const on = v.dataset.menuView === name;
        v.hidden = !on;
        if (on) v.dataset.menuDir = dir || "forward";
      });
      listEl.scrollTop = 0;
      if (!reduce && typeof listEl.animate === "function") {
        const nextW = listEl.offsetWidth;
        const nextH = listEl.offsetHeight;
        if ((prevW > 0 || prevH > 0) && (nextW !== prevW || nextH !== prevH)) {
          listEl.animate(
            [
              { width: prevW + "px", height: prevH + "px" },
              { width: nextW + "px", height: nextH + "px" },
            ],
            { duration: 180, easing: "cubic-bezier(0.2, 0, 0, 1)" }
          );
        }
      }
      if (isOpen) {
        const items = visibleMenuItemsIn(listEl);
        const invoker = getInvoker();
        const next = dir === "back" && items.includes(invoker) ? invoker : items[0];
        if (dir === "back") clearInvoker();
        try {
          next?.focus({ preventScroll: true });
        } catch {
          next?.focus();
        }
      }
    }

    function visibleMenuItems() {
      return visibleMenuItemsIn(settingsList);
    }

    function positionFloatingMenu(menu, btn, list, opts) {
      if (!menu || !btn) return;
      const {
        align = "right",
        minWidth = 224,
        measureActiveView = false,
        audioMaxHeight = 320,
        maxCap = 320,
        minHeight = 0,
        verticalBuffer = null,
        requirePositiveHeight = true,
      } = opts || {};
      const brect = btn.getBoundingClientRect();
      const crect = root.getBoundingClientRect();
      const cs =
        measureActiveView || verticalBuffer === null ? window.getComputedStyle(menu) : null;
      let contentWidth = 0;
      if (measureActiveView) {
        const padX = (parseFloat(cs.paddingLeft) || 0) + (parseFloat(cs.paddingRight) || 0);
        const activeView = list?.querySelector("[data-menu-view]:not([hidden])");
        contentWidth = (activeView?.scrollWidth || 0) + padX;
      }
      const menuWidth = Math.max(menu.offsetWidth || 0, contentWidth, minWidth);
      const containerWidth = crect.width || crect.right || 0;
      const maxOffset = Math.max(8, containerWidth - menuWidth - 8);
      if (align === "left") {
        menu.style.left = clamp(brect.left - crect.left, 8, maxOffset) + "px";
        menu.style.right = "auto";
      } else {
        menu.style.right = clamp(crect.right - brect.right, 8, maxOffset) + "px";
      }
      if (isAudio) {
        menu.style.bottom = "auto";
        menu.style.top = Math.max(48, brect.bottom - crect.top + 8) + "px";
        if (list) {
          list.style.maxHeight = audioMaxHeight + "px";
        }
        return;
      }
      menu.style.top = "";
      const bottom = Math.max(48, crect.bottom - brect.top + 10);
      menu.style.bottom = bottom + "px";
      if (list && (!requirePositiveHeight || crect.height > 0)) {
        const extra =
          verticalBuffer !== null
            ? verticalBuffer
            : (parseFloat(cs.paddingTop) || 0) + (parseFloat(cs.paddingBottom) || 0) + 8;
        const available = crect.height - bottom - extra;
        list.style.maxHeight = Math.max(minHeight, Math.min(available, maxCap)) + "px";
      }
    }

    function positionSettingsMenu(viewName) {
      const isDanmakuView = viewName === "danmaku-settings";
      positionFloatingMenu(settingsMenu, settingsBtn, settingsList, {
        minWidth: isDanmakuView ? 288 : 224,
        measureActiveView: true,
        maxCap: isDanmakuView ? 420 : 320,
      });
    }

    function switchMenuView(name, dir) {
      if (settingsMenu) {
        const isDanmakuView = name === "danmaku-settings";
        settingsMenu.classList.toggle("w-72", isDanmakuView);
        if (settingsList && !isAudio) {
          positionSettingsMenu(name);
        }
      }
      switchMenuViewIn(
        settingsList,
        name,
        dir,
        settingsOpen,
        () => menuInvoker,
        () => {
          menuInvoker = null;
        }
      );
    }

    function switchCaptionsView(name, dir) {
      switchMenuViewIn(
        captionsList,
        name,
        dir,
        captionsOpen,
        () => captionsMenuInvoker,
        () => {
          captionsMenuInvoker = null;
        }
      );
      positionCaptionsMenu();
    }

    function createMenuRowShell(iconKey, labelText, valueAttr) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className =
        "w-full flex items-center justify-between gap-4 rounded-xl px-3 py-2.5 text-xs font-medium text-white/90 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
      const left = document.createElement("span");
      left.className = "flex items-center gap-2.5";
      const iconWrap = document.createElement("span");
      iconWrap.className = "inline-flex items-center justify-center";
      iconWrap.innerHTML = MENU_ICONS[iconKey] || "";
      left.appendChild(iconWrap);
      const labelSpan = document.createElement("span");
      labelSpan.textContent = labelText;
      left.appendChild(labelSpan);
      btn.appendChild(left);

      const right = document.createElement("span");
      right.className = "ml-auto flex items-center gap-1 text-white/55";
      const valSpan = document.createElement("span");
      valSpan.className = "max-w-28 truncate";
      valSpan.setAttribute(valueAttr, "1");
      right.appendChild(valSpan);
      btn.appendChild(right);
      return { btn, right };
    }

    function handleRovingMenuKeydown(e, items, options) {
      if (!items || !items.length) return false;
      const index = items.indexOf(document.activeElement);
      let next;
      if (e.key === "ArrowDown") next = (index + 1) % items.length;
      else if (e.key === "ArrowUp") next = (index <= 0 ? items.length : index) - 1;
      else if (e.key === "Home") next = 0;
      else if (e.key === "End") next = items.length - 1;
      else return false;
      e.preventDefault();
      items[next].focus?.();
      if (options?.scrollIntoView) {
        items[next].scrollIntoView?.({ block: "nearest" });
      }
      return true;
    }

    function makeMenuNavRow(iconKey, labelText, valueAttr, targetView, onBeforeOpen) {
      const { btn, right } = createMenuRowShell(iconKey, labelText, valueAttr);
      btn.setAttribute("role", "menuitem");
      btn.setAttribute("aria-haspopup", "menu");
      const chevWrap = document.createElement("span");
      chevWrap.className = "inline-flex items-center justify-center";
      chevWrap.innerHTML = MENU_ICONS.chevronRight;
      right.appendChild(chevWrap);

      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        if (typeof onBeforeOpen === "function") onBeforeOpen();
        menuInvoker = btn;
        switchMenuView(targetView, "forward");
      });
      return btn;
    }

    function makeSubmenuHeader(titleText, targetView) {
      const frag = document.createDocumentFragment();
      const btn = document.createElement("button");
      btn.type = "button";
      btn.dataset.menuBack = "1";
      btn.setAttribute("role", "menuitem");
      const backLabel = I18n.t("Back");
      btn.setAttribute("aria-label", `${backLabel}: ${titleText}`);
      btn.className =
        "w-full flex items-center gap-2 rounded-xl px-3 py-2 text-xs font-semibold text-white/80 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
      const chev = document.createElement("span");
      chev.className = "inline-flex items-center justify-center";
      chev.innerHTML = MENU_ICONS.chevronLeft;
      btn.appendChild(chev);
      const txt = document.createElement("span");
      txt.textContent = titleText;
      btn.appendChild(txt);
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        switchMenuView(targetView || "main", "back");
      });
      frag.appendChild(btn);
      const sep = document.createElement("div");
      sep.setAttribute("role", "separator");
      sep.className = "my-1 h-px bg-white/10";
      frag.appendChild(sep);
      return frag;
    }

    function makeOptionButton(labelText, datasetMap, onClick) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.setAttribute("role", "menuitemradio");
      btn.className =
        "group w-full flex items-center justify-between gap-4 rounded-xl px-3 py-2 text-xs font-medium text-white/85 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
      if (datasetMap) {
        Object.keys(datasetMap).forEach((k) => {
          btn.dataset[k] = String(datasetMap[k]);
        });
      }
      const span = document.createElement("span");
      span.className = "truncate";
      span.textContent = labelText;
      btn.appendChild(span);
      const checkWrap = document.createElement("span");
      checkWrap.className = "inline-flex items-center justify-center";
      checkWrap.innerHTML = MENU_ICONS.check;
      btn.appendChild(checkWrap);
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        onClick(btn);
      });
      return btn;
    }

    function makeMenuToggleRow(iconKey, labelText, toggleAttr, valueAttr, onClick) {
      const { btn } = createMenuRowShell(iconKey, labelText, valueAttr);
      btn.setAttribute("role", "menuitemcheckbox");
      btn.setAttribute("aria-checked", "false");
      if (toggleAttr) btn.setAttribute(toggleAttr, "1");

      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        onClick(btn);
      });
      return btn;
    }

    function syncLoopState() {
      const active = !isLive && Boolean(video.loop);
      loopEnabled = active;
      if (loopBtn) {
        loopBtn.setAttribute("aria-pressed", active ? "true" : "false");
        setBtnLabel(loopBtn, active ? I18n.t("Loop: On") : I18n.t("Loop"));
      }
      if (repeatBtn && repeatBtn !== loopBtn) {
        repeatBtn.setAttribute("aria-pressed", active ? "true" : "false");
      }
      if (settingsList) {
        const row =
          settingsList.querySelector("[data-loop-menu-row]") ||
          settingsList.querySelector("[data-loop-toggle]");
        if (row) {
          row.setAttribute("aria-checked", active ? "true" : "false");
          row.classList.toggle("active", active);
        }
        const lv = settingsList.querySelector("[data-loop-value]");
        if (lv) {
          lv.textContent = active ? I18n.t("On") : I18n.t("Off");
          lv.style.color = active ? "var(--player-primary, var(--theme-primary, #ff97b5))" : "";
        }
      }
      if (mobileLoopSwitch) {
        mobileLoopSwitch.setAttribute("aria-checked", active ? "true" : "false");
        mobileLoopSwitch.classList.toggle("bg-[var(--player-primary,#ff97b5)]", active);
        mobileLoopSwitch.classList.toggle("justify-end", active);
        mobileLoopSwitch.classList.toggle("bg-white/20", !active);
        mobileLoopSwitch.classList.toggle("justify-start", !active);
      }
      if (mobileLoopKnob) {
        mobileLoopKnob.classList.toggle("bg-[var(--player-on-primary,#000)]", active);
        mobileLoopKnob.classList.toggle("bg-white/70", !active);
      }
      if (mobileLoopCheck) {
        mobileLoopCheck.classList.toggle("hidden", !active);
      }
    }

    function setLoop(enabled, withHud) {
      if (isLive) return;
      loopEnabled = Boolean(enabled);
      video.loop = loopEnabled;
      storageSet(LOOP_STORAGE_KEY, loopEnabled ? "1" : "0");
      syncLoopState();
      if (withHud) {
        showHud("loop", loopEnabled ? I18n.t("On") : I18n.t("Off"));
      }
    }

    function toggleLoop(withHud) {
      setLoop(!video.loop, withHud);
    }

    function sanitizeStatsValue(value, fallback) {
      if (value == null) return fallback;
      const text = String(value).trim();
      if (!text) return fallback;
      if (/\b(?:https?|blob|data):\/\//i.test(text) || /^blob:/i.test(text)) {
        return fallback;
      }
      return text;
    }

    function computeBufferAheadSeconds() {
      try {
        const buffered = video.buffered;
        const currentTime = Number(video.currentTime);
        if (!buffered || buffered.length === 0 || !Number.isFinite(currentTime)) {
          return 0;
        }
        for (let i = 0; i < buffered.length; i++) {
          const start = buffered.start(i);
          const end = buffered.end(i);
          if (start <= currentTime + 0.5 && end >= currentTime) {
            return Math.max(0, end - currentTime);
          }
        }
        return 0;
      } catch {
        return null;
      }
    }

    function formatDroppedFrames(naLabel) {
      if (typeof video.getVideoPlaybackQuality !== "function") {
        return naLabel;
      }
      try {
        const quality = video.getVideoPlaybackQuality();
        if (!quality) return naLabel;
        const dropped = Number(quality.droppedVideoFrames);
        const total = Number(quality.totalVideoFrames);
        if (!Number.isFinite(dropped) || !Number.isFinite(total) || dropped < 0 || total < 0) {
          return naLabel;
        }
        const pct = total > 0 ? ((dropped / total) * 100).toFixed(2) : "0.00";
        return `${dropped.toLocaleString()} / ${total.toLocaleString()} (${pct}%)`;
      } catch {
        return naLabel;
      }
    }

    function formatViewportSize(naLabel) {
      try {
        const rect =
          typeof video.getBoundingClientRect === "function" ? video.getBoundingClientRect() : null;
        const width = Math.round(rect?.width || video.clientWidth || 0);
        const height = Math.round(rect?.height || video.clientHeight || 0);
        if (width > 0 && height > 0) {
          return `${width}x${height}`;
        }
      } catch {}
      return naLabel;
    }

    function getStatsSnapshot() {
      const naLabel = I18n.t("N/A");
      let raw = null;
      if (typeof statsProvider === "function") {
        try {
          raw = statsProvider();
        } catch {
          raw = null;
        }
      }
      const engine = sanitizeStatsValue(raw?.engine, naLabel);
      const videoCodec = sanitizeStatsValue(raw?.videoCodec, naLabel);
      const audioCodec = sanitizeStatsValue(raw?.audioCodec, naLabel);

      let resolution = sanitizeStatsValue(raw?.resolution, "");
      if (!resolution) {
        const vw = Number(video.videoWidth || raw?.width || 0);
        const vh = Number(video.videoHeight || raw?.height || 0);
        if (vw > 0 && vh > 0) {
          const fps = Number(raw?.fps || 0);
          resolution =
            Number.isFinite(fps) && fps > 0 ? `${vw}x${vh} @ ${Math.round(fps)}fps` : `${vw}x${vh}`;
        } else {
          resolution = naLabel;
        }
      }

      const viewport = formatViewportSize(naLabel);
      const droppedFrames = formatDroppedFrames(naLabel);
      const bufferAheadSec = computeBufferAheadSeconds();
      const bufferAhead =
        bufferAheadSec != null && Number.isFinite(bufferAheadSec)
          ? `${bufferAheadSec.toFixed(1)} s`
          : naLabel;
      const reconnectNum = Number(raw?.reconnects);
      const reconnects =
        Number.isFinite(reconnectNum) && reconnectNum >= 0 ? String(Math.floor(reconnectNum)) : "0";

      return {
        engine,
        videoCodec,
        audioCodec,
        resolution,
        viewport,
        droppedFrames,
        bufferAhead,
        reconnects,
      };
    }

    function refreshStats() {
      if (!statsOverlay) return;
      const snap = getStatsSnapshot();
      if (statsEngineEl) statsEngineEl.textContent = snap.engine;
      if (statsVideoCodecEl) statsVideoCodecEl.textContent = snap.videoCodec;
      if (statsAudioCodecEl) statsAudioCodecEl.textContent = snap.audioCodec;
      if (statsResolutionEl) statsResolutionEl.textContent = snap.resolution;
      if (statsViewportEl) statsViewportEl.textContent = snap.viewport;
      if (statsDroppedFramesEl) statsDroppedFramesEl.textContent = snap.droppedFrames;
      if (statsBufferAheadEl) statsBufferAheadEl.textContent = snap.bufferAhead;
      if (statsReconnectsEl) statsReconnectsEl.textContent = snap.reconnects;
    }

    function formatStatsForClipboard() {
      const snap = getStatsSnapshot();
      const engineLabel = I18n.t("Engine");
      const videoCodecLabel = I18n.t("Video codec");
      const audioCodecLabel = I18n.t("Audio codec");
      const resolutionLabel = I18n.t("Resolution");
      const viewportLabel = I18n.t("Viewport");
      const droppedFramesLabel = I18n.t("Dropped frames");
      const bufferAheadLabel = I18n.t("Buffer ahead");
      const reconnectsLabel = I18n.t("Reconnects");
      return [
        `${engineLabel}: ${snap.engine}`,
        `${videoCodecLabel}: ${snap.videoCodec}`,
        `${audioCodecLabel}: ${snap.audioCodec}`,
        `${resolutionLabel}: ${snap.resolution}`,
        `${viewportLabel}: ${snap.viewport}`,
        `${droppedFramesLabel}: ${snap.droppedFrames}`,
        `${bufferAheadLabel}: ${snap.bufferAhead}`,
        `${reconnectsLabel}: ${snap.reconnects}`,
      ].join("\n");
    }

    function syncStatsToggleState() {
      const active = Boolean(statsOpen);
      if (settingsList) {
        const row = settingsList.querySelector("[data-stats-toggle]");
        if (row) {
          row.setAttribute("aria-checked", active ? "true" : "false");
          row.classList.toggle("active", active);
        }
        const track = settingsList.querySelector("[data-stats-switch-track]");
        if (track) {
          track.classList.toggle("bg-[var(--player-primary,#ff97b5)]", active);
          track.classList.toggle("justify-end", active);
          track.classList.toggle("bg-white/20", !active);
          track.classList.toggle("justify-start", !active);
        }
        const knob = settingsList.querySelector("[data-stats-switch-knob]");
        if (knob) {
          knob.classList.toggle("bg-[var(--player-on-primary,#000)]", active);
          knob.classList.toggle("bg-white/80", !active);
        }
      }
      if (mobileStatsSwitch) {
        mobileStatsSwitch.setAttribute("aria-checked", active ? "true" : "false");
        mobileStatsSwitch.classList.toggle("bg-[var(--player-primary,#ff97b5)]", active);
        mobileStatsSwitch.classList.toggle("justify-end", active);
        mobileStatsSwitch.classList.toggle("bg-white/20", !active);
        mobileStatsSwitch.classList.toggle("justify-start", !active);
      }
      if (mobileStatsKnob) {
        mobileStatsKnob.classList.toggle("bg-[var(--player-on-primary,#000)]", active);
        mobileStatsKnob.classList.toggle("bg-white/70", !active);
      }
      if (mobileStatsCheck) {
        mobileStatsCheck.classList.toggle("hidden", !active);
      }
    }

    function openStats() {
      if (!statsOverlay) return;
      statsOpen = true;
      statsOverlay.hidden = false;
      statsOverlay.inert = false;
      statsOverlay.removeAttribute("aria-hidden");
      statsOverlay.classList.remove("hidden");
      refreshStats();
      if (statsTimer) clearInterval(statsTimer);
      statsTimer = setInterval(refreshStats, 1000);
      syncStatsToggleState();
    }

    function closeStats() {
      statsOpen = false;
      if (statsTimer) {
        clearInterval(statsTimer);
        statsTimer = null;
      }
      if (statsCopyTimer) {
        clearTimeout(statsCopyTimer);
        statsCopyTimer = null;
      }
      if (statsCopyBtn) {
        statsCopyBtn.textContent = I18n.t("Copy");
      }
      if (statsOverlay) {
        statsOverlay.hidden = true;
        statsOverlay.inert = true;
        statsOverlay.setAttribute("aria-hidden", "true");
        statsOverlay.classList.add("hidden");
      }
      syncStatsToggleState();
    }

    function toggleStats() {
      if (statsOpen) closeStats();
      else openStats();
    }

    function copyStats() {
      if (!statsCopyBtn) return;
      const text = formatStatsForClipboard();
      const showCopied = () => {
        if (statsCopyTimer) clearTimeout(statsCopyTimer);
        statsCopyBtn.textContent = I18n.t("Copied");
        statsCopyTimer = setTimeout(() => {
          statsCopyTimer = null;
          if (statsCopyBtn) statsCopyBtn.textContent = I18n.t("Copy");
        }, 1500);
      };
      const fallbackCopy = () => {
        try {
          const ta = document.createElement("textarea");
          ta.value = text;
          ta.setAttribute("readonly", "");
          ta.style.position = "fixed";
          ta.style.opacity = "0";
          document.body.appendChild(ta);
          ta.select();
          document.execCommand("copy");
          ta.remove();
          showCopied();
        } catch {}
      };
      if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        navigator.clipboard.writeText(text).then(showCopied, fallbackCopy);
      } else {
        fallbackCopy();
      }
    }

    function setStatsProvider(fn) {
      statsProvider = typeof fn === "function" ? fn : null;
      if (statsOpen) {
        refreshStats();
      }
    }

    function appendStatsMenuItem(container) {
      if (!container || !statsOverlay) return;
      const sep = document.createElement("div");
      sep.setAttribute("role", "separator");
      sep.className = "my-1 h-px bg-white/10";
      container.appendChild(sep);

      const btn = document.createElement("button");
      btn.type = "button";
      btn.setAttribute("role", "menuitemcheckbox");
      btn.setAttribute("aria-checked", statsOpen ? "true" : "false");
      btn.setAttribute("data-stats-toggle", "1");
      btn.className =
        "w-full flex items-center justify-between gap-4 rounded-xl px-3 py-2.5 text-xs font-medium text-white/90 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
      const left = document.createElement("span");
      left.className = "flex items-center gap-2.5 min-w-0";
      const iconWrap = document.createElement("span");
      iconWrap.className = "inline-flex items-center justify-center";
      iconWrap.innerHTML = MENU_ICONS.stats;
      left.appendChild(iconWrap);
      const labelSpan = document.createElement("span");
      labelSpan.className = "truncate";
      labelSpan.textContent = I18n.t("Stats for nerds");
      left.appendChild(labelSpan);
      btn.appendChild(left);

      const track = document.createElement("span");
      track.setAttribute("data-stats-switch-track", "1");
      track.setAttribute("aria-hidden", "true");
      track.className =
        "flex h-5 w-9 shrink-0 items-center justify-start rounded-full bg-white/20 p-0.5 transition-colors duration-200";
      const knob = document.createElement("span");
      knob.setAttribute("data-stats-switch-knob", "1");
      knob.className = "block size-4 rounded-full bg-white/80 shadow-sm transition-transform";
      track.appendChild(knob);
      btn.appendChild(track);

      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        toggleStats();
      });
      container.appendChild(btn);
    }
    function syncSpeedMenu() {
      const cur = video.playbackRate || 1;
      if (speedBtn) {
        speedBtn.textContent = (Number.isInteger(cur) ? cur.toFixed(1) : cur) + "x";
      }
      if (settingsList) {
        settingsList.querySelectorAll("button[data-speed-rate]").forEach((b) => {
          const active = Number(b.dataset.speedRate) === cur;
          b.classList.toggle("active", active);
          b.setAttribute("aria-checked", active ? "true" : "false");
        });
        const sv = settingsList.querySelector("[data-speed-value]");
        if (sv) sv.textContent = cur + "x";
      }
      if (mobileSpeedPills && mobileSpeedPills.length) {
        mobileSpeedPills.forEach((pill) => {
          const active = Number(pill.dataset.mobileSpeedRate) === cur;
          pill.setAttribute("aria-pressed", active ? "true" : "false");
          pill.classList.toggle("bg-[var(--player-primary,#ff97b5)]", active);
          pill.classList.toggle("text-[var(--player-on-primary,#000)]", active);
          pill.classList.toggle("font-semibold", active);
          pill.classList.toggle("shadow-xs", active);
          pill.classList.toggle("bg-transparent", !active);
          pill.classList.toggle("text-white/80", !active);
        });
      }
    }

    function setPlaybackRate(rate, withHud) {
      const nextRate = PLAYBACK_SPEEDS.includes(rate) ? rate : 1;
      video.playbackRate = nextRate;
      storageSet(SPEED_STORAGE_KEY, String(nextRate));
      syncSpeedMenu();
      if (withHud) {
        showHud("speed", nextRate + "x");
      }
    }

    function buildSpeedSubView() {
      const view = document.createElement("div");
      view.dataset.menuView = "speed";
      view.className = "flex flex-col gap-0.5";
      view.hidden = true;
      view.appendChild(makeSubmenuHeader(I18n.t("Playback speed"), "main"));
      for (const rate of [...PLAYBACK_SPEEDS].reverse()) {
        const btn = makeOptionButton(rate + "x", { speedRate: rate }, () => {
          setPlaybackRate(rate, false);
          closeSettings();
        });
        view.appendChild(btn);
      }
      return view;
    }

    function syncDanmakuSizeMenu() {
      if (!settingsList) return;
      const scale = getDanmakuScale();
      const key =
        DANMAKU_SIZES.find((entry) => entry.scale === scale)?.key ?? DEFAULT_DANMAKU_SIZE_KEY;
      settingsList.querySelectorAll("button[data-danmaku-size]").forEach((b) => {
        const active = b.dataset.danmakuSize === key;
        b.classList.toggle("active", active);
        b.setAttribute("aria-checked", active ? "true" : "false");
      });
      const dv = settingsList.querySelector("[data-danmaku-size-value]");
      if (dv) dv.textContent = getDanmakuSizeLabel(key);
    }

    function getDanmakuSettingsPanels() {
      const panels = [];
      if (settingsList) {
        const p = settingsList.querySelector("[data-danmaku-settings-body]");
        if (p) panels.push(p);
      }
      if (mobileDanmakuSettingsPanel) {
        const p = mobileDanmakuSettingsPanel.querySelector("[data-danmaku-settings-body]");
        if (p) panels.push(p);
      }
      return panels;
    }

    function queryDanmakuButtons(panel, attrA, attrB) {
      if (!panel) return [];
      const seen = new Set();
      const out = [];
      [attrA, attrB].forEach((sel) => {
        if (!sel) return;
        panel.querySelectorAll(sel).forEach((el) => {
          if (!seen.has(el)) {
            seen.add(el);
            out.push(el);
          }
        });
      });
      return out;
    }

    function renderDanmakuKeywordChips(container, cfg) {
      if (!container) return;
      container.innerHTML = "";
      const list = Array.isArray(cfg.keywords) ? cfg.keywords : [];
      const removeLabel = I18n.t("Remove");
      list.forEach((kw) => {
        const chip = document.createElement("span");
        chip.className =
          "inline-flex items-center gap-1 rounded-full border border-white/15 bg-white/10 px-2 py-0.5 text-[11px] text-white/90";
        const label = document.createElement("span");
        label.textContent = kw;
        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.setAttribute("data-danmaku-keyword-remove", kw);
        removeBtn.setAttribute("aria-label", `${removeLabel} ${kw}`);
        removeBtn.className =
          "inline-flex items-center justify-center rounded-full px-1 text-white/70 hover:text-white";
        removeBtn.textContent = "×";
        removeBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          const cur = getDanmakuSettings();
          const nextKeywords = cur.keywords.filter(
            (item) => item.toLowerCase() !== kw.toLowerCase()
          );
          updateDanmakuSettings({ keywords: nextKeywords }, "filter");
        });
        chip.appendChild(label);
        chip.appendChild(removeBtn);
        container.appendChild(chip);
      });
    }

    function syncDanmakuOpacityControls(cfgArg) {
      const cfg = cfgArg || getDanmakuSettings();
      const summaryVal = settingsList?.querySelector("[data-danmaku-settings-value]");
      if (summaryVal) {
        summaryVal.textContent = cfg.enabled === false ? I18n.t("Off") : cfg.opacity + "%";
      }
      const opacityText = cfg.opacity + "%";
      const opacityStr = String(cfg.opacity);
      getDanmakuSettingsPanels().forEach((panel) => {
        const opacitySlider = panel.querySelector("[data-danmaku-opacity-slider]");
        if (opacitySlider && opacitySlider.value !== opacityStr) {
          opacitySlider.value = opacityStr;
        }
        const opacityValue = panel.querySelector("[data-danmaku-opacity-value]");
        if (opacityValue) opacityValue.textContent = opacityText;
      });
    }

    function syncDanmakuSettingsPanels(options) {
      const cfg = getDanmakuSettings();
      if (!options?.skipContainerStyle) {
        applyDanmakuContainerStyle(cfg, danmakuContainer);
      }
      syncDanmakuOpacityControls(cfg);
      getDanmakuSettingsPanels().forEach((panel) => {
        const enabledSwitch = panel.querySelector("[data-danmaku-enabled-switch]");
        if (enabledSwitch) {
          enabledSwitch.setAttribute("aria-checked", cfg.enabled !== false ? "true" : "false");
        }
        const heatmapSwitch = panel.querySelector("[data-danmaku-heatmap-switch]");
        if (heatmapSwitch) {
          heatmapSwitch.setAttribute("aria-checked", cfg.showHeatmap !== false ? "true" : "false");
        }
        queryDanmakuButtons(panel, "button[data-dm-area]", "button[data-danmaku-area]").forEach(
          (btn) => {
            const val = Number(btn.dataset.dmArea ?? btn.dataset.danmakuArea);
            btn.setAttribute("aria-pressed", val === cfg.area ? "true" : "false");
          }
        );
        queryDanmakuButtons(panel, "button[data-dm-speed]", "button[data-danmaku-speed]").forEach(
          (btn) => {
            const val = btn.dataset.dmSpeed ?? btn.dataset.danmakuSpeed;
            btn.setAttribute("aria-pressed", val === cfg.speed ? "true" : "false");
          }
        );
        queryDanmakuButtons(panel, "button[data-dm-size]", "button[data-danmaku-size]").forEach(
          (btn) => {
            const val = btn.dataset.dmSize ?? btn.dataset.danmakuSize;
            btn.setAttribute("aria-pressed", val === cfg.size ? "true" : "false");
          }
        );
        queryDanmakuButtons(panel, "button[data-dm-type]", "button[data-danmaku-type]").forEach(
          (btn) => {
            const rawKey = btn.dataset.dmType ?? btn.dataset.danmakuType;
            const key = rawKey === "scroll" ? "scrolling" : rawKey;
            const active = Boolean(cfg.types && cfg.types[key] !== false);
            btn.setAttribute("aria-pressed", active ? "true" : "false");
          }
        );
        const chipsEl = panel.querySelector("[data-danmaku-keyword-chips]");
        renderDanmakuKeywordChips(chipsEl, cfg);
      });
    }

    function setDanmakuEnabled(enabled, applyToEngine) {
      const next = Boolean(enabled);
      window.dm_status = next;
      storageSet(DANMAKU_STORAGE_KEY, next ? "1" : "0");
      updateDanmakuSettings({ enabled: next }, "enabled");
      if (applyToEngine !== false && window.dm) {
        if (next) window.dm.show?.();
        else window.dm.hide?.();
      }
      setDanmakuActive(next);
    }

    function syncDanmakuControls(options) {
      syncDanmakuSizeMenu();
      syncDanmakuSettingsPanels(options);
    }

    function setDanmakuSizeByKey(sizeKey) {
      const entry =
        DANMAKU_SIZES.find((item) => item.key === sizeKey) ||
        DANMAKU_SIZES.find((item) => item.key === DEFAULT_DANMAKU_SIZE_KEY) ||
        DANMAKU_SIZES[0];
      updateDanmakuSettings({ size: entry.key }, "size");
    }

    function buildDanmakuSettingsBody(idPrefix) {
      const body = document.createElement("div");
      body.dataset.danmakuSettingsBody = "1";
      const isPrimary = !idPrefix;
      const isMobile = idPrefix === "mobile";
      body.className = isMobile
        ? "flex min-w-0 flex-col gap-2 px-3 pt-1 pb-2.5 text-xs text-white"
        : "flex min-w-0 flex-col gap-3 px-2 py-1.5 text-xs text-white";
      const opacityId = isPrimary ? "danmaku-opacity-slider" : `${idPrefix}-danmaku-opacity-slider`;
      const opacityValId = isPrimary
        ? "danmaku-opacity-value"
        : `${idPrefix}-danmaku-opacity-value`;
      const kwInputId = isPrimary
        ? "danmaku-settings-keyword-input"
        : `${idPrefix}-danmaku-keyword-input`;

      if (isPrimary) {
        const enableRow = document.createElement("div");
        enableRow.className = "flex items-center justify-between gap-3 py-0.5";
        const enableMeta = document.createElement("div");
        enableMeta.className = "flex flex-col";
        const enableLabel = document.createElement("span");
        enableLabel.className = "text-xs font-medium text-white";
        enableLabel.textContent = I18n.t("Show danmaku");
        const enableHint = document.createElement("span");
        enableHint.className = "text-[11px] text-white/55";
        enableHint.textContent = I18n.t("Preference saved");
        enableMeta.appendChild(enableLabel);
        enableMeta.appendChild(enableHint);
        const enableSwitch = document.createElement("button");
        enableSwitch.type = "button";
        enableSwitch.setAttribute("role", "switch");
        enableSwitch.setAttribute("aria-checked", "true");
        enableSwitch.setAttribute("aria-label", I18n.t("Show danmaku"));
        enableSwitch.setAttribute("data-danmaku-enabled-switch", "");
        enableSwitch.className =
          "miku-dm-switch relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full bg-white/20 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
        const knob = document.createElement("span");
        knob.className =
          "miku-dm-switch-knob inline-block size-4 translate-x-1 rounded-full bg-white transition-transform";
        enableSwitch.appendChild(knob);
        enableSwitch.addEventListener("click", (e) => {
          e.stopPropagation();
          const next = getDanmakuSettings().enabled === false;
          setDanmakuEnabled(next, true);
        });
        enableRow.appendChild(enableMeta);
        enableRow.appendChild(enableSwitch);
        body.appendChild(enableRow);
      }

      if (!isLive && !isAudio) {
        const heatRow = document.createElement("div");
        heatRow.className = "flex items-center justify-between gap-3 py-0.5";
        const heatLabel = document.createElement("span");
        heatLabel.className = "text-xs font-medium text-white/85";
        heatLabel.textContent = I18n.t("Show density heatmap");
        const heatSwitch = document.createElement("button");
        heatSwitch.type = "button";
        heatSwitch.setAttribute("role", "switch");
        heatSwitch.setAttribute(
          "aria-checked",
          getDanmakuSettings().showHeatmap !== false ? "true" : "false"
        );
        heatSwitch.setAttribute("aria-label", I18n.t("Show density heatmap"));
        heatSwitch.setAttribute("data-danmaku-heatmap-switch", "");
        heatSwitch.className =
          "miku-dm-switch relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full bg-white/20 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
        const heatKnob = document.createElement("span");
        heatKnob.className =
          "miku-dm-switch-knob inline-block size-4 translate-x-1 rounded-full bg-white transition-transform";
        heatSwitch.appendChild(heatKnob);
        heatSwitch.addEventListener("click", (e) => {
          e.stopPropagation();
          const next = getDanmakuSettings().showHeatmap === false;
          updateDanmakuSettings({ showHeatmap: next }, "heatmap");
          renderScrubberHeatmap();
        });
        heatRow.appendChild(heatLabel);
        heatRow.appendChild(heatSwitch);
        body.appendChild(heatRow);
      }

      const opacityWrap = document.createElement("div");
      opacityWrap.className = "flex flex-col gap-1.5";
      const opacityHeader = document.createElement("div");
      opacityHeader.className = "flex items-center justify-between text-xs";
      const opacityLabel = document.createElement("label");
      opacityLabel.setAttribute("for", opacityId);
      opacityLabel.className = "font-medium text-white/75";
      opacityLabel.textContent = I18n.t("Opacity");
      const opacityVal = document.createElement("span");
      opacityVal.id = opacityValId;
      opacityVal.setAttribute("data-danmaku-opacity-value", "");
      opacityVal.className = "font-medium text-white tabular-nums";
      opacityVal.textContent = "100%";
      opacityHeader.appendChild(opacityLabel);
      opacityHeader.appendChild(opacityVal);
      const opacitySlider = document.createElement("input");
      opacitySlider.id = opacityId;
      opacitySlider.setAttribute("data-danmaku-opacity-slider", "");
      opacitySlider.type = "range";
      opacitySlider.min = "10";
      opacitySlider.max = "100";
      opacitySlider.step = "1";
      opacitySlider.value = "100";
      opacitySlider.setAttribute("aria-label", I18n.t("Opacity"));
      opacitySlider.className =
        "danmaku-range miku-dm-slider w-full outline-none focus-visible:ring-2 focus-visible:ring-white/70";
      let opacityDirty = false;
      opacitySlider.addEventListener("input", (e) => {
        const val = clamp(Math.round(Number(e.target.value)), 10, 100);
        opacityDirty = true;
        updateDanmakuSettings({ opacity: val }, "opacity", { persist: false });
      });
      opacitySlider.addEventListener("change", (e) => {
        const val = clamp(Math.round(Number(e.target.value)), 10, 100);
        opacityDirty = false;
        updateDanmakuSettings({ opacity: val }, "opacity", { persist: true });
      });
      opacitySlider.addEventListener("blur", () => {
        if (!opacityDirty) return;
        opacityDirty = false;
        const val = clamp(Math.round(Number(opacitySlider.value)), 10, 100);
        const cur = getDanmakuSettings();
        const normalized = normalizeDanmakuSettings({ ...cur, opacity: val }, cur.size);
        persistDanmakuSettings(normalized);
      });
      opacityWrap.appendChild(opacityHeader);
      opacityWrap.appendChild(opacitySlider);
      body.appendChild(opacityWrap);

      const makeSegGroup = (labelText, colsClass, items, onPick) => {
        const wrap = document.createElement("div");
        wrap.className = "flex min-w-0 flex-col gap-1.5";
        const heading = document.createElement("span");
        heading.className = "text-xs font-medium text-white/75";
        heading.textContent = labelText;
        const grid = document.createElement("div");
        grid.className = `grid ${colsClass} min-w-0 gap-1 rounded-full bg-black/45 dark:bg-white/[0.06] p-1 ring-1 ring-white/10`;
        grid.setAttribute("role", "group");
        grid.setAttribute("aria-label", labelText);
        items.forEach((item) => {
          const btn = document.createElement("button");
          btn.type = "button";
          Object.entries(item.attrs).forEach(([k, v]) => btn.setAttribute(k, v));
          btn.setAttribute("aria-pressed", "false");
          btn.className =
            "danmaku-seg-btn miku-dm-seg min-w-0 truncate cursor-pointer rounded-full px-1.5 py-1 text-[11px] font-medium text-white/75 hover:text-white transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
          btn.textContent = item.label;
          btn.addEventListener("click", (e) => {
            e.stopPropagation();
            onPick(item.value);
          });
          grid.appendChild(btn);
        });
        wrap.appendChild(heading);
        wrap.appendChild(grid);
        return wrap;
      };

      body.appendChild(
        makeSegGroup(
          I18n.t("Display area"),
          "grid-cols-4",
          [25, 50, 75, 100].map((v) => ({
            label: `${v}%`,
            value: v,
            attrs: { "data-dm-area": String(v), "data-danmaku-area": String(v) },
          })),
          (val) => updateDanmakuSettings({ area: val }, "area")
        )
      );

      body.appendChild(
        makeSegGroup(
          I18n.t("Font size"),
          "grid-cols-3",
          [
            { label: I18n.t("Small"), value: "0.8" },
            { label: I18n.t("Medium"), value: "1" },
            { label: I18n.t("Large"), value: "1.25" },
          ].map((item) => ({
            label: item.label,
            value: item.value,
            attrs: { "data-dm-size": item.value, "data-danmaku-size": item.value },
          })),
          (val) => setDanmakuSizeByKey(val)
        )
      );

      body.appendChild(
        makeSegGroup(
          I18n.t("Scroll speed"),
          "grid-cols-3",
          [
            { label: I18n.t("Slow"), value: "slow" },
            { label: I18n.t("Normal"), value: "normal" },
            { label: I18n.t("Fast"), value: "fast" },
          ].map((item) => ({
            label: item.label,
            value: item.value,
            attrs: { "data-dm-speed": item.value, "data-danmaku-speed": item.value },
          })),
          (val) => updateDanmakuSettings({ speed: val }, "speed")
        )
      );

      const sep = document.createElement("div");
      sep.className = "border-t border-white/10";
      body.appendChild(sep);

      const typesWrap = document.createElement("div");
      typesWrap.className = "flex flex-col gap-1.5";
      const typesHeading = document.createElement("span");
      typesHeading.className = "text-xs font-medium text-white/75";
      typesHeading.textContent = I18n.t("Filter types");
      const typesGroup = document.createElement("div");
      typesGroup.className = "flex flex-wrap items-center gap-1.5";
      typesGroup.setAttribute("role", "group");
      typesGroup.setAttribute("aria-label", I18n.t("Filter types"));
      [
        { key: "scrolling", legacy: "scroll", label: I18n.t("Scrolling") },
        { key: "top", legacy: "top", label: I18n.t("Top") },
        { key: "bottom", legacy: "bottom", label: I18n.t("Bottom") },
        { key: "colored", legacy: "colored", label: I18n.t("Colored") },
      ].forEach((item) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.setAttribute("data-dm-type", item.key);
        btn.setAttribute("data-danmaku-type", item.legacy);
        btn.setAttribute("aria-pressed", "true");
        btn.className =
          "danmaku-chip-btn miku-dm-pill cursor-pointer rounded-full border px-2.5 py-1 text-[11px] font-medium transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
        btn.textContent = item.label;
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          const cur = getDanmakuSettings();
          const nextVal = !(cur.types && cur.types[item.key] !== false);
          updateDanmakuSettings({ types: { [item.key]: nextVal } }, "filter");
        });
        typesGroup.appendChild(btn);
      });
      typesWrap.appendChild(typesHeading);
      typesWrap.appendChild(typesGroup);
      body.appendChild(typesWrap);

      const kwWrap = document.createElement("div");
      kwWrap.className = "flex min-w-0 flex-col gap-2 pt-2 border-t border-white/10";
      const kwHeader = document.createElement("div");
      kwHeader.className = "flex min-w-0 flex-wrap items-center justify-between gap-x-2 gap-y-1";
      const kwLabel = document.createElement("label");
      kwLabel.setAttribute("for", kwInputId);
      kwLabel.className = "min-w-0 text-xs font-medium text-white/75";
      kwLabel.textContent = I18n.t("Keyword blocklist");
      const kwLink = document.createElement("a");
      kwLink.href = "/preferences#danmaku-blocklist";
      kwLink.className =
        "danmaku-pref-link shrink-0 text-[11px] font-medium hover:underline outline-none focus-visible:ring-2 focus-visible:ring-white/70 rounded";
      kwLink.textContent = I18n.t("Manage on Preferences →");
      kwHeader.appendChild(kwLabel);
      kwHeader.appendChild(kwLink);

      const kwInputRow = document.createElement("div");
      kwInputRow.className = "flex min-w-0 items-center gap-1.5";
      const kwInput = document.createElement("input");
      kwInput.id = kwInputId;
      kwInput.setAttribute("data-danmaku-keyword-input", "");
      kwInput.type = "text";
      kwInput.autocomplete = "off";
      kwInput.placeholder = I18n.t("Add keyword...");
      kwInput.className =
        "min-w-0 flex-1 rounded-lg border border-white/15 bg-black/45 dark:bg-white/[0.06] px-2.5 py-1.5 text-xs text-white placeholder:text-white/45 outline-none focus:border-white/45 focus:ring-1 focus:ring-white/45";
      const kwAddBtn = document.createElement("button");
      kwAddBtn.type = "button";
      kwAddBtn.setAttribute("data-danmaku-keyword-add", "");
      kwAddBtn.className =
        "shrink-0 cursor-pointer rounded-lg border border-white/15 bg-white/12 px-3 py-1.5 text-xs font-medium text-white hover:bg-white/20 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
      kwAddBtn.textContent = I18n.t("Add");
      const addKeyword = () => {
        const val = String(kwInput.value || "").trim();
        if (!val) return;
        const cur = getDanmakuSettings();
        const nextKeywords = normalizeDanmakuKeywords([...cur.keywords, val]);
        kwInput.value = "";
        updateDanmakuSettings({ keywords: nextKeywords }, "filter");
      };
      kwAddBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        addKeyword();
      });
      kwInput.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          e.stopPropagation();
          addKeyword();
        }
      });
      kwInputRow.appendChild(kwInput);
      kwInputRow.appendChild(kwAddBtn);

      const kwChips = document.createElement("div");
      kwChips.setAttribute("data-danmaku-keyword-chips", "");
      kwChips.className = "flex flex-wrap items-center gap-1.5";

      kwWrap.appendChild(kwHeader);
      kwWrap.appendChild(kwInputRow);
      kwWrap.appendChild(kwChips);
      body.appendChild(kwWrap);

      const resetRow = document.createElement("div");
      resetRow.className = "flex justify-end pt-1 border-t border-white/10";
      const resetBtn = document.createElement("button");
      resetBtn.type = "button";
      resetBtn.setAttribute("data-danmaku-reset", "");
      resetBtn.className =
        "cursor-pointer rounded px-2 py-1 text-xs font-medium text-white/65 hover:text-white transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
      resetBtn.textContent = I18n.t("Reset defaults");
      resetBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        const defaults = normalizeDanmakuSettings({}, DEFAULT_DANMAKU_SIZE_KEY);
        updateDanmakuSettings(defaults, "reset");
        setDanmakuEnabled(true, true);
      });
      resetRow.appendChild(resetBtn);
      body.appendChild(resetRow);

      return body;
    }

    function buildDanmakuSettingsSubView() {
      const view = document.createElement("div");
      view.dataset.menuView = "danmaku-settings";
      view.className = "flex flex-col gap-1";
      view.hidden = true;
      view.appendChild(makeSubmenuHeader(I18n.t("Danmaku settings"), "main"));
      view.appendChild(buildDanmakuSettingsBody(""));
      return view;
    }

    function ensureDefaultSettingsMenu() {
      if (!settingsList || isAudio || settingsList.children.length > 0) return;
      const main = document.createElement("div");
      main.dataset.menuView = "main";
      main.className = "flex flex-col gap-0.5";
      main.appendChild(
        makeMenuNavRow(
          "danmaku",
          I18n.t("Danmaku settings"),
          "data-danmaku-settings-value",
          "danmaku-settings",
          syncDanmakuSettingsPanels
        )
      );
      appendStatsMenuItem(main);
      settingsList.appendChild(main);
      settingsList.appendChild(buildDanmakuSettingsSubView());
      syncStatsToggleState();
    }

    function clearSleepTimer() {
      if (sleepIntervalId) {
        clearInterval(sleepIntervalId);
        sleepIntervalId = null;
      }
      sleepMode = "off";
      sleepDeadline = null;
    }

    function getSleepTimerDisplayText() {
      if (sleepMode === "off") return I18n.t("Off");
      if (sleepMode === "end") return I18n.t("End of video");
      if (sleepDeadline) {
        const remSec = Math.max(0, Math.ceil((sleepDeadline - Date.now()) / 1000));
        return window.helpers.formatDuration(remSec);
      }
      return I18n.t("%(min)s min", { min: sleepMode });
    }

    function syncSleepUI() {
      const label = getSleepTimerDisplayText();
      if (settingsList) {
        const valEl = settingsList.querySelector("[data-sleep-value]");
        if (valEl) valEl.textContent = label;
        settingsList.querySelectorAll("button[data-sleep-preset]").forEach((btn) => {
          const active = btn.dataset.sleepPreset === sleepMode;
          btn.classList.toggle("active", active);
          btn.setAttribute("aria-checked", active ? "true" : "false");
        });
      }
      if (mobileSleepValue) {
        mobileSleepValue.textContent = label;
      }
      if (mobileSleepOptions) {
        mobileSleepOptions.querySelectorAll("button[data-mobile-sleep-preset]").forEach((btn) => {
          const active = btn.dataset.mobileSleepPreset === sleepMode;
          btn.setAttribute("aria-pressed", active ? "true" : "false");
          btn.classList.toggle("bg-white", active);
          btn.classList.toggle("text-black", active);
          btn.classList.toggle("bg-white/10", !active);
          btn.classList.toggle("text-white/85", !active);
        });
      }
    }

    function setSleepTimer(mode, withHud) {
      clearSleepTimer();
      if (!mode || mode === "off") {
        syncSleepUI();
        if (withHud) showHud("sleep", I18n.t("Sleep timer off"));
        return;
      }
      if (mode === "end" && !isLive) {
        sleepMode = "end";
        syncSleepUI();
        if (withHud) showHud("sleep", I18n.t("Sleep timer: End of video"));
        return;
      }
      const mins = Number(mode);
      if (!Number.isFinite(mins) || mins <= 0) {
        syncSleepUI();
        return;
      }
      sleepMode = String(mins);
      sleepDeadline = Date.now() + mins * 60 * 1000;
      sleepIntervalId = setInterval(() => {
        if (!sleepDeadline) {
          clearSleepTimer();
          syncSleepUI();
          return;
        }
        if (Date.now() >= sleepDeadline) {
          clearSleepTimer();
          syncSleepUI();
          try {
            video.pause();
          } catch {}
          showHud("sleep", I18n.t("Sleep timer ended"));
          return;
        }
        syncSleepUI();
      }, 1000);
      syncSleepUI();
      if (withHud) {
        showHud("sleep", I18n.t("Sleep timer: %(min)s min", { min: mins }));
      }
    }

    function consumeSleepTimerEnd() {
      if (sleepMode === "end") {
        clearSleepTimer();
        syncSleepUI();
        try {
          video.pause();
        } catch {}
        showHud("sleep", I18n.t("Sleep timer ended"));
        return true;
      }
      return false;
    }

    function getBoostLabel(level) {
      if (level <= 1) return I18n.t("Off");
      return Math.round(level * 100) + "%";
    }

    function syncBoostUI() {
      const label = getBoostLabel(boostLevel);
      if (settingsList) {
        const valEl = settingsList.querySelector("[data-boost-value]");
        if (valEl) valEl.textContent = label;
        settingsList.querySelectorAll("button[data-boost-level]").forEach((btn) => {
          const active = Number(btn.dataset.boostLevel) === boostLevel;
          btn.classList.toggle("active", active);
          btn.setAttribute("aria-checked", active ? "true" : "false");
        });
      }
      if (mobileBoostPills && mobileBoostPills.length > 0) {
        mobileBoostPills.forEach((btn) => {
          const active = Number(btn.dataset.mobileBoostLevel) === boostLevel;
          btn.setAttribute("aria-pressed", active ? "true" : "false");
          btn.classList.toggle("bg-white", active);
          btn.classList.toggle("text-black", active);
          btn.classList.toggle("bg-white/10", !active);
          btn.classList.toggle("text-white/85", !active);
        });
      }
    }

    function ensureBoostGraph() {
      if (boostAudioCtx && boostGainNode) return true;
      const AudioCtx =
        typeof window !== "undefined" && (window.AudioContext || window.webkitAudioContext);
      if (!AudioCtx) return false;
      try {
        const ctx = new AudioCtx();
        const src = ctx.createMediaElementSource(video);
        const gain = ctx.createGain();
        const comp = ctx.createDynamicsCompressor();
        comp.threshold.value = -2;
        comp.knee.value = 6;
        comp.ratio.value = 12;
        comp.attack.value = 0.003;
        comp.release.value = 0.15;
        src.connect(gain);
        gain.connect(comp);
        comp.connect(ctx.destination);
        boostAudioCtx = ctx;
        boostGainNode = gain;
        return true;
      } catch {
        return false;
      }
    }

    function setVolumeBoost(level, withHud) {
      const next = VOLUME_BOOST_LEVELS.includes(Number(level)) ? Number(level) : 1;
      if (next > 1) {
        if (!ensureBoostGraph()) {
          boostLevel = 1;
          syncBoostUI();
          showHud("boost", I18n.t("Volume boost unavailable"));
          return false;
        }
        if (boostAudioCtx && boostAudioCtx.state === "suspended") {
          boostAudioCtx.resume?.().catch?.(() => {});
        }
      }
      boostLevel = next;
      if (boostGainNode) {
        boostGainNode.gain.value = next;
      }
      syncBoostUI();
      if (withHud) {
        showHud(
          "boost",
          next === 1
            ? I18n.t("Volume boost off")
            : I18n.t("Volume boost %(pct)s%", { pct: Math.round(next * 100) })
        );
      }
      return true;
    }

    function buildSleepSubView() {
      const view = document.createElement("div");
      view.dataset.menuView = "sleep";
      view.className = "flex flex-col gap-0.5";
      view.hidden = true;
      view.appendChild(makeSubmenuHeader(I18n.t("Sleep timer"), "main"));
      const presets = [
        { key: "off", label: I18n.t("Off") },
        ...SLEEP_TIMER_PRESETS.map((m) => ({
          key: String(m),
          label: I18n.t("%(min)s min", { min: m }),
        })),
      ];
      if (!isLive) {
        presets.push({ key: "end", label: I18n.t("End of video") });
      }
      presets.forEach((p) => {
        const btn = makeOptionButton(p.label, { sleepPreset: p.key }, () => {
          setSleepTimer(p.key, true);
          closeSettings();
        });
        view.appendChild(btn);
      });
      return view;
    }

    function buildBoostSubView() {
      const view = document.createElement("div");
      view.dataset.menuView = "boost";
      view.className = "flex flex-col gap-0.5";
      view.hidden = true;
      view.appendChild(makeSubmenuHeader(I18n.t("Volume boost"), "main"));
      VOLUME_BOOST_LEVELS.forEach((lvl) => {
        const label = lvl === 1 ? I18n.t("Off (100%)") : Math.round(lvl * 100) + "%";
        const btn = makeOptionButton(label, { boostLevel: lvl }, () => {
          setVolumeBoost(lvl, true);
          closeSettings();
        });
        view.appendChild(btn);
      });
      return view;
    }

    function buildMobileSleepOptions() {
      if (!mobileSleepOptions) return;
      mobileSleepOptions.innerHTML = "";
      const presets = [
        { key: "off", label: I18n.t("Off") },
        ...SLEEP_TIMER_PRESETS.map((m) => ({
          key: String(m),
          label: I18n.t("%(min)s min", { min: m }),
        })),
      ];
      if (!isLive) {
        presets.push({ key: "end", label: I18n.t("End of video") });
      }
      presets.forEach((p) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.dataset.mobileSleepPreset = p.key;
        btn.setAttribute("aria-pressed", p.key === sleepMode ? "true" : "false");
        btn.className =
          "rounded-full px-3 py-1.5 text-xs font-medium transition-colors cursor-pointer bg-white/10 text-white/85";
        btn.textContent = p.label;
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          setSleepTimer(p.key, true);
        });
        mobileSleepOptions.appendChild(btn);
      });
      syncSleepUI();
    }

    function buildShareableVideoUrl(withTime) {
      const curTime = withTime ? Math.floor(Number(video.currentTime) || 0) : 0;
      if (window.MikuShare && typeof window.MikuShare.buildShareUrl === "function") {
        const shareBtn = document.querySelector("[data-share-trigger]");
        const vid = shareBtn?.dataset?.shareVid || window.current_vid || "";
        const epId = shareBtn?.dataset?.shareEpId || "";
        if (vid || epId) {
          return window.MikuShare.buildShareUrl({
            destination: "miku",
            origin: window.location?.origin || "",
            pathname: window.location?.pathname || "",
            vid,
            epId,
            includeStart: Boolean(withTime && curTime > 0),
            startSeconds: curTime,
          });
        }
      }
      try {
        const url = new URL(window.location.href);
        if (withTime && curTime > 0) {
          url.searchParams.set("t", String(curTime));
        } else {
          url.searchParams.delete("t");
        }
        return url.toString();
      } catch {
        return window.location.href;
      }
    }

    async function copyVideoUrlFromMenu(withTime) {
      const url = buildShareableVideoUrl(withTime);
      const copied =
        typeof window.helpers?.copyToClipboard === "function"
          ? await window.helpers.copyToClipboard(url)
          : false;
      showHud(
        "copy",
        copied
          ? withTime
            ? I18n.t("Copied URL at current time")
            : I18n.t("Copied video URL")
          : I18n.t("Failed to copy")
      );
    }

    function captureVideoFrameBlob() {
      return new Promise((resolve, reject) => {
        if (!video || video.readyState < 2 || !video.videoWidth || !video.videoHeight) {
          reject(new Error("frame_unavailable"));
          return;
        }
        try {
          const canvas = document.createElement("canvas");
          canvas.width = video.videoWidth;
          canvas.height = video.videoHeight;
          const ctx = canvas.getContext("2d");
          if (!ctx) {
            reject(new Error("canvas_unavailable"));
            return;
          }
          ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
          canvas.toBlob((blob) => {
            if (blob) resolve(blob);
            else reject(new Error("blob_failed"));
          }, "image/png");
        } catch (err) {
          reject(err);
        }
      });
    }

    async function copyVideoFrameFromMenu() {
      if (
        !navigator.clipboard ||
        typeof navigator.clipboard.write !== "function" ||
        typeof ClipboardItem === "undefined"
      ) {
        showHud("copy", I18n.t("Clipboard image copy not supported"));
        return;
      }
      try {
        const blob = await captureVideoFrameBlob();
        await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
        showHud("copy", I18n.t("Frame copied"));
      } catch {
        showHud("copy", I18n.t("Unable to copy video frame"));
      }
    }

    async function saveVideoFrameFromMenu() {
      try {
        const blob = await captureVideoFrameBlob();
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        const vid = String(window.current_vid || "video").replace(/[^a-zA-Z0-9_-]/g, "");
        const ts = Math.floor(Number(video.currentTime) || 0);
        a.href = url;
        a.download = `${vid}_${ts}s.png`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        showHud("copy", I18n.t("Frame saved"));
      } catch {
        showHud("copy", I18n.t("Unable to save video frame"));
      }
    }

    function closeContextMenu(restoreFocus) {
      if (!contextMenuEl || !contextMenuOpen) return;
      contextMenuOpen = false;
      contextMenuEl.hidden = true;
      contextMenuEl.inert = true;
      contextMenuEl.classList.add("hidden");
      if (restoreFocus && contextMenuInvoker && typeof contextMenuInvoker.focus === "function") {
        contextMenuInvoker.focus();
      }
      contextMenuInvoker = null;
    }

    function openContextMenu(clientX, clientY, invoker) {
      if (!contextMenuEl || !root) return;
      if (settingsOpen) closeSettings();
      if (captionsOpen) closeCaptions();
      if (chaptersOpen) closeChapters(false);
      contextMenuInvoker = invoker || null;
      contextMenuEl.innerHTML = "";

      const addItem = (opts) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.setAttribute("role", opts.role || "menuitem");
        if (opts.role === "menuitemcheckbox") {
          btn.setAttribute("aria-checked", opts.checked ? "true" : "false");
          if (opts.checked) btn.classList.add("active");
        }
        if (opts.action) btn.dataset.contextAction = opts.action;
        btn.className =
          "group w-full flex items-center justify-between gap-3 rounded-xl px-3 py-2 text-left text-xs font-medium text-white/90 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70 cursor-pointer";
        const left = document.createElement("span");
        left.className = "flex items-center gap-2.5 min-w-0";
        if (opts.icon) {
          const ic = document.createElement("span");
          ic.className = "inline-flex items-center justify-center shrink-0";
          ic.innerHTML = opts.icon;
          left.appendChild(ic);
        }
        const txt = document.createElement("span");
        txt.className = "truncate";
        txt.textContent = opts.label;
        left.appendChild(txt);
        btn.appendChild(left);
        if (opts.role === "menuitemcheckbox") {
          const chk = document.createElement("span");
          chk.className = "inline-flex shrink-0 items-center justify-center";
          chk.innerHTML = MENU_ICONS.check;
          btn.appendChild(chk);
        }
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          closeContextMenu(false);
          opts.onSelect();
        });
        contextMenuEl.appendChild(btn);
      };

      if (!isLive) {
        addItem({
          action: "loop",
          role: "menuitemcheckbox",
          checked: Boolean(video.loop),
          icon: MENU_ICONS.loop,
          label: I18n.t("Loop"),
          onSelect: () => toggleLoop(true),
        });
      }
      addItem({
        action: "copy-url",
        icon: MENU_ICONS.copy,
        label: I18n.t("Copy video URL"),
        onSelect: () => copyVideoUrlFromMenu(false),
      });
      if (!isLive) {
        addItem({
          action: "copy-url-time",
          icon: MENU_ICONS.copy,
          label: I18n.t("Copy video URL at current time"),
          onSelect: () => copyVideoUrlFromMenu(true),
        });
      }
      if (!isAudio) {
        addItem({
          action: "copy-frame",
          icon: MENU_ICONS.image,
          label: I18n.t("Copy video frame"),
          onSelect: () => copyVideoFrameFromMenu(),
        });
        addItem({
          action: "save-frame",
          icon: MENU_ICONS.download,
          label: I18n.t("Save video frame"),
          onSelect: () => saveVideoFrameFromMenu(),
        });
        const pipSupported =
          typeof document !== "undefined" &&
          document.pictureInPictureEnabled &&
          !video.disablePictureInPicture &&
          typeof video.requestPictureInPicture === "function";
        if (pipSupported) {
          addItem({
            action: "pip",
            icon: MENU_ICONS.pip,
            label: I18n.t("Picture-in-Picture"),
            onSelect: () => togglePip(),
          });
        }
      }
      addItem({
        action: "stats",
        icon: MENU_ICONS.stats,
        label: I18n.t("Stats for nerds"),
        onSelect: () => toggleStats(),
      });

      contextMenuEl.hidden = false;
      contextMenuEl.inert = false;
      contextMenuEl.classList.remove("hidden");
      contextMenuOpen = true;

      const rootRect = root.getBoundingClientRect();
      const menuW = contextMenuEl.offsetWidth || 224;
      const menuH = contextMenuEl.offsetHeight || 220;
      const relX = clientX - rootRect.left;
      const relY = clientY - rootRect.top;
      const maxX = Math.max(8, (rootRect.width || 320) - menuW - 8);
      const maxY = Math.max(8, (rootRect.height || 240) - menuH - 8);
      const clampedX = clamp(relX, 8, maxX);
      const clampedY = clamp(relY, 8, maxY);
      contextMenuEl.style.left = clampedX + "px";
      contextMenuEl.style.top = clampedY + "px";

      const firstItem = contextMenuEl.querySelector("button");
      firstItem?.focus?.();
    }

    function setupVodMenu(options) {
      if (!settingsList) return;
      const sources = Array.isArray(options?.sources)
        ? options.sources
        : window.supported_src || [];
      const isDash = Boolean(options?.isDash ?? window.is_dash);
      const audioOnly = Boolean(options?.isAudio ?? isAudio);
      const onSelectVideo = options?.onSelectVideo;
      const sorted = [...sources].sort((a, b) => b.quality - a.quality);
      const currentQn =
        !isDash && video.src
          ? new URL(video.src, document.baseURI).pathname.match(/_(\d+)(?:\.[^./]+)?$/)?.[1]
          : null;

      settingsList.innerHTML = "";
      const main = document.createElement("div");
      main.dataset.menuView = "main";
      main.className = "flex flex-col gap-0.5";
      if (!audioOnly) {
        main.appendChild(
          makeMenuNavRow("resolution", I18n.t("Resolution"), "data-resolution-value", "video")
        );
      }
      if (isDash) {
        main.appendChild(makeMenuNavRow("audio", I18n.t("Audio"), "data-audio-value", "audio"));
      }
      main.appendChild(
        makeMenuNavRow(
          "speed",
          I18n.t("Playback speed"),
          "data-speed-value",
          "speed",
          syncSpeedMenu
        )
      );
      if (!audioOnly) {
        main.appendChild(
          makeMenuNavRow(
            "danmaku",
            I18n.t("Danmaku settings"),
            "data-danmaku-settings-value",
            "danmaku-settings",
            syncDanmakuSettingsPanels
          )
        );
      }
      const loopRow = makeMenuToggleRow(
        "loop",
        I18n.t("Loop"),
        "data-loop-toggle",
        "data-loop-value",
        () => {
          toggleLoop(false);
        }
      );
      loopRow.setAttribute("data-loop-menu-row", "1");
      main.appendChild(loopRow);
      main.appendChild(
        makeMenuNavRow("sleep", I18n.t("Sleep timer"), "data-sleep-value", "sleep", syncSleepUI)
      );
      main.appendChild(
        makeMenuNavRow("boost", I18n.t("Volume boost"), "data-boost-value", "boost", syncBoostUI)
      );
      appendStatsMenuItem(main);
      settingsList.appendChild(main);

      if (!audioOnly) {
        const videoView = document.createElement("div");
        videoView.dataset.menuView = "video";
        videoView.className = "flex flex-col gap-0.5";
        videoView.hidden = true;
        videoView.appendChild(makeSubmenuHeader(I18n.t("Resolution"), "main"));
        const codecRowWrap = document.createElement("div");
        codecRowWrap.dataset.videoCodecRow = "1";
        codecRowWrap.className = "hidden";
        codecRowWrap.appendChild(
          makeMenuNavRow("resolution", I18n.t("Codec"), "data-codec-value", "video-codec")
        );
        const codecSep = document.createElement("div");
        codecSep.setAttribute("role", "separator");
        codecSep.className = "my-1 h-px bg-white/10";
        codecRowWrap.appendChild(codecSep);
        videoView.appendChild(codecRowWrap);
        const videoOpts = document.createElement("div");
        videoOpts.dataset.videoOptions = "1";
        videoOpts.className = "flex flex-col gap-0.5";
        sorted.forEach((src, idx) => {
          const cleanLabel =
            window.helpers?.cleanQualityLabel?.(src.new_description) || src.new_description;
          const btn = makeOptionButton(
            cleanLabel,
            { videoQn: src.quality, qn: src.quality },
            (clickedBtn) => {
              if (typeof onSelectVideo === "function") {
                onSelectVideo(src);
              }
              const rv = settingsList.querySelector("[data-resolution-value]");
              if (rv) rv.textContent = cleanLabel;
              settingsList.querySelectorAll("button[data-video-qn]").forEach((b) => {
                b.classList.remove("active");
                b.setAttribute("aria-checked", "false");
              });
              clickedBtn.classList.add("active");
              clickedBtn.setAttribute("aria-checked", "true");
              closeSettings();
            }
          );
          const matchesCurrent = isDash ? idx === 0 : currentQn === String(src.quality);
          if (matchesCurrent) {
            btn.classList.add("active");
            btn.setAttribute("aria-checked", "true");
          }
          videoOpts.appendChild(btn);
        });
        videoView.appendChild(videoOpts);
        settingsList.appendChild(videoView);

        if (isDash) {
          const videoCodecView = document.createElement("div");
          videoCodecView.dataset.menuView = "video-codec";
          videoCodecView.className = "flex flex-col gap-0.5";
          videoCodecView.hidden = true;
          videoCodecView.appendChild(makeSubmenuHeader(I18n.t("Codec"), "video"));
          const codecOpts = document.createElement("div");
          codecOpts.dataset.videoCodecOptions = "1";
          codecOpts.className = "flex flex-col gap-0.5";
          videoCodecView.appendChild(codecOpts);
          settingsList.appendChild(videoCodecView);
        }
      }

      if (isDash) {
        const audioView = document.createElement("div");
        audioView.dataset.menuView = "audio";
        audioView.className = "flex flex-col gap-0.5";
        audioView.hidden = true;
        audioView.appendChild(makeSubmenuHeader(I18n.t("Audio"), "main"));
        const audioOpts = document.createElement("div");
        audioOpts.dataset.audioOptions = "1";
        audioOpts.className = "flex flex-col gap-0.5";
        audioView.appendChild(audioOpts);
        settingsList.appendChild(audioView);
      }

      settingsList.appendChild(buildSpeedSubView());
      if (!audioOnly) {
        settingsList.appendChild(buildDanmakuSettingsSubView());
        syncDanmakuSettingsPanels();
      }
      settingsList.appendChild(buildSleepSubView());
      settingsList.appendChild(buildBoostSubView());
      syncSleepUI();
      syncBoostUI();
      syncSpeedMenu();
      syncLoopState();
      syncStatsToggleState();

      if (!audioOnly) {
        const activeVideoBtn =
          settingsList.querySelector("button[data-video-qn].active") ||
          settingsList.querySelector("button[data-video-qn]");
        if (activeVideoBtn) {
          activeVideoBtn.classList.add("active");
          activeVideoBtn.setAttribute("aria-checked", "true");
          const rv = settingsList.querySelector("[data-resolution-value]");
          const span = activeVideoBtn.querySelector("span");
          if (rv && span) rv.textContent = span.textContent;
        }
      }
      syncMobileQualityOptions();
    }

    const AUDIO_TRACK_MENU_CFG = {
      optionsSelector: "[data-audio-options]",
      dataAttr: "data-audio-qn",
      dataKey: "audioQn",
      valueSelector: "[data-audio-value]",
    };
    const VIDEO_CODEC_MENU_CFG = {
      optionsSelector: "[data-video-codec-options]",
      rowWrapSelector: "[data-video-codec-row]",
      dataAttr: "data-video-codec-id",
      dataKey: "videoCodecId",
      valueSelector: "[data-codec-value]",
    };

    function syncTrackMenuOption(currentId, cfg) {
      if (!settingsList) return;
      settingsList.querySelectorAll(`button[${cfg.dataAttr}]`).forEach((b) => {
        const active = currentId != null && String(b.dataset[cfg.dataKey]) === String(currentId);
        b.classList.toggle("active", active);
        b.setAttribute("aria-checked", active ? "true" : "false");
      });
      if (currentId != null) {
        const activeBtn = settingsList.querySelector(`button[${cfg.dataAttr}="${currentId}"]`);
        const valEl = settingsList.querySelector(cfg.valueSelector);
        if (activeBtn && valEl) {
          const span = activeBtn.querySelector("span");
          if (span) valEl.textContent = span.textContent;
        }
      }
      syncMobileQualityOptions();
    }

    function setTrackMenuOptions(items, currentId, onSelect, cfg) {
      if (!settingsList) return;
      const optsContainer = settingsList.querySelector(cfg.optionsSelector);
      const rowWrap = cfg.rowWrapSelector ? settingsList.querySelector(cfg.rowWrapSelector) : null;
      if (!optsContainer || (cfg.rowWrapSelector && !rowWrap)) return;
      const list = Array.isArray(items) ? items : [];
      if (rowWrap) {
        rowWrap.classList.toggle("hidden", list.length <= 1);
      }
      optsContainer.innerHTML = "";
      for (const item of list) {
        const btn = makeOptionButton(item.label, { [cfg.dataKey]: item.id }, () => {
          if (typeof onSelect === "function") onSelect(item.id);
          syncTrackMenuOption(item.id, cfg);
          closeSettings();
        });
        optsContainer.appendChild(btn);
      }
      syncTrackMenuOption(currentId, cfg);
    }

    function setAudioTracks(tracks, currentId, onSelectAudio) {
      setTrackMenuOptions(tracks, currentId, onSelectAudio, AUDIO_TRACK_MENU_CFG);
    }

    function syncAudioTrack(currentId) {
      syncTrackMenuOption(currentId, AUDIO_TRACK_MENU_CFG);
    }

    function setVideoCodecs(codecs, currentId, onSelectCodec) {
      setTrackMenuOptions(codecs, currentId, onSelectCodec, VIDEO_CODEC_MENU_CFG);
    }

    function syncVideoCodec(currentId) {
      syncTrackMenuOption(currentId, VIDEO_CODEC_MENU_CFG);
    }

    function setVideoTracks(tracks, currentId, onSelectVideo) {
      if (!settingsList) return;
      const optsContainer = settingsList.querySelector("[data-video-options]");
      if (!optsContainer) return;
      optsContainer.innerHTML = "";
      const list = Array.isArray(tracks) ? [...tracks] : [];
      if (list.length > 0 && !list.some((t) => String(t.id) === "auto")) {
        list.unshift({ id: "auto", qn: "auto", label: I18n.t("Auto") });
      }
      let activeTrk = null;
      for (const trk of list) {
        if (currentId != null && String(trk.id) === String(currentId)) activeTrk = trk;
        const btn = makeOptionButton(
          trk.label,
          { videoQn: trk.qn, qn: trk.qn, videoRepId: trk.id },
          () => {
            syncVideoQuality(trk.qn, trk.label, trk.id);
            if (typeof onSelectVideo === "function") onSelectVideo(trk);
            closeSettings();
          }
        );
        optsContainer.appendChild(btn);
      }
      if (!activeTrk && list.length) activeTrk = list[0];
      if (activeTrk) {
        syncVideoQuality(activeTrk.qn, activeTrk.label, activeTrk.id);
      }
    }

    function syncVideoQuality(qn, labelText, repId) {
      if (!settingsList || (!qn && !repId)) return;
      const btn =
        (repId != null && settingsList.querySelector(`button[data-video-rep-id="${repId}"]`)) ||
        settingsList.querySelector(`button[data-qn="${qn}"]`);
      if (btn) {
        settingsList.querySelectorAll("button[data-video-qn]").forEach((b) => {
          b.classList.remove("active");
          b.setAttribute("aria-checked", "false");
        });
        btn.classList.add("active");
        btn.setAttribute("aria-checked", "true");
      }
      const rv = settingsList.querySelector("[data-resolution-value]");
      if (rv) {
        const text = labelText || btn?.querySelector("span")?.textContent || "";
        if (text) rv.textContent = text;
      }
      syncMobileQualityOptions();
    }

    function setupLiveMenu(options) {
      if (!settingsList) return;
      const items = Array.isArray(options?.items) ? options.items : [];
      const onSelect = options?.onSelect;

      if (settingsBtn) settingsBtn.classList.remove("hidden");

      settingsList.innerHTML = "";
      const main = document.createElement("div");
      main.dataset.menuView = "main";
      main.className = "flex flex-col gap-0.5";
      if (items.length > 0) {
        main.appendChild(
          makeMenuNavRow("resolution", I18n.t("Resolution"), "data-resolution-value", "video")
        );
      }
      if (!isAudio) {
        main.appendChild(
          makeMenuNavRow(
            "danmaku",
            I18n.t("Danmaku settings"),
            "data-danmaku-settings-value",
            "danmaku-settings",
            syncDanmakuSettingsPanels
          )
        );
      }
      main.appendChild(
        makeMenuNavRow("sleep", I18n.t("Sleep timer"), "data-sleep-value", "sleep", syncSleepUI)
      );
      main.appendChild(
        makeMenuNavRow("boost", I18n.t("Volume boost"), "data-boost-value", "boost", syncBoostUI)
      );
      appendStatsMenuItem(main);
      settingsList.appendChild(main);

      if (items.length > 0) {
        const videoView = document.createElement("div");
        videoView.dataset.menuView = "video";
        videoView.className = "flex flex-col gap-0.5";
        videoView.hidden = true;
        videoView.appendChild(makeSubmenuHeader(I18n.t("Resolution"), "main"));

        items.forEach((item) => {
          const btn = makeOptionButton(item.label, { liveQn: item.value }, (clickedBtn) => {
            if (typeof onSelect === "function") onSelect(item);
            const rv = settingsList.querySelector("[data-resolution-value]");
            if (rv) rv.textContent = item.label;
            settingsList.querySelectorAll("button[data-live-qn]").forEach((b) => {
              b.classList.remove("active");
              b.setAttribute("aria-checked", "false");
            });
            clickedBtn.classList.add("active");
            clickedBtn.setAttribute("aria-checked", "true");
            closeSettings();
          });
          if (item.active) {
            btn.classList.add("active");
            btn.setAttribute("aria-checked", "true");
          }
          videoView.appendChild(btn);
        });
        settingsList.appendChild(videoView);
      }
      if (!isAudio) {
        settingsList.appendChild(buildDanmakuSettingsSubView());
        syncDanmakuSettingsPanels();
      }
      settingsList.appendChild(buildSleepSubView());
      settingsList.appendChild(buildBoostSubView());
      syncSleepUI();
      syncBoostUI();

      const activeBtn =
        settingsList.querySelector("button[data-live-qn].active") ||
        settingsList.querySelector("button[data-live-qn]");
      if (activeBtn) {
        activeBtn.classList.add("active");
        activeBtn.setAttribute("aria-checked", "true");
        const rv = settingsList.querySelector("[data-resolution-value]");
        const span = activeBtn.querySelector("span");
        if (rv && span) rv.textContent = span.textContent;
      }
      syncMobileQualityOptions();
      syncStatsToggleState();
    }

    function syncLiveQuality(labelText) {
      if (!settingsList || !labelText) return;
      const rv = settingsList.querySelector("[data-resolution-value]");
      if (rv) rv.textContent = labelText;
      syncMobileQualityOptions();
    }

    function syncMobilePillAccordion(config) {
      const {
        section,
        row,
        valueEl,
        optionsEl,
        chevronEl,
        valueSelector,
        buttonSelector,
        minCount,
        forceHide,
      } = config;
      if (!row || !optionsEl) return false;
      const sourceButtons =
        !forceHide && settingsList ? Array.from(settingsList.querySelectorAll(buttonSelector)) : [];
      const visible = sourceButtons.length >= (minCount || 1);
      const valNode = valueSelector ? settingsList?.querySelector(valueSelector) : null;
      if (valueEl && valNode && valNode.textContent) {
        valueEl.textContent = valNode.textContent;
      } else if (valueEl && visible) {
        const activeBtn =
          sourceButtons.find((b) => b.classList.contains("active")) || sourceButtons[0];
        const fallbackLabel =
          activeBtn?.querySelector("span")?.textContent || activeBtn?.textContent || "";
        if (fallbackLabel) valueEl.textContent = fallbackLabel;
      }
      row.classList.toggle("hidden", !visible);
      const sectionEl =
        section ||
        (row.parentElement?.hasAttribute?.("data-mobile-quality-section")
          ? row.parentElement
          : null);
      if (sectionEl) {
        sectionEl.classList.toggle("hidden", !visible);
        sectionEl.classList.toggle("flex", visible);
      }
      if (!visible) {
        row.setAttribute("aria-expanded", "false");
        optionsEl.classList.add("hidden");
        optionsEl.classList.remove("flex");
        if (chevronEl) chevronEl.classList.remove("rotate-90");
        optionsEl.innerHTML = "";
        return false;
      }
      optionsEl.innerHTML = "";
      sourceButtons.forEach((srcBtn) => {
        const label = srcBtn.querySelector("span")?.textContent || srcBtn.textContent || "";
        const active = srcBtn.classList.contains("active");
        const pill = document.createElement("button");
        pill.type = "button";
        pill.setAttribute("aria-pressed", active ? "true" : "false");
        pill.className = active
          ? "h-7 rounded-full bg-[var(--player-primary,#ff97b5)] px-2.5 text-xs font-semibold text-[var(--player-on-primary,#000)] transition-colors"
          : "h-7 rounded-full bg-white/10 px-2.5 text-xs font-medium text-white/85 hover:bg-white/20 transition-colors";
        pill.textContent = label;
        pill.addEventListener("click", (e) => {
          e.stopPropagation();
          srcBtn.click?.();
          syncMobileQualityOptions();
          closeMobileSheet();
        });
        optionsEl.appendChild(pill);
      });
      return true;
    }

    function syncMobileQualityOptions() {
      const hasQuality = syncMobilePillAccordion({
        section: mobileQualitySection,
        row: mobileQualityRow,
        valueEl: mobileQualityValue,
        optionsEl: mobileQualityOptions,
        chevronEl: mobileQualityChevron,
        valueSelector: "[data-resolution-value]",
        buttonSelector: "button[data-video-qn], button[data-live-qn]",
        minCount: 1,
        forceHide: isAudio,
      });
      const hasCodec = syncMobilePillAccordion({
        section: mobileCodecSection,
        row: mobileCodecRow,
        valueEl: mobileCodecValue,
        optionsEl: mobileCodecOptions,
        chevronEl: mobileCodecChevron,
        valueSelector: "[data-codec-value]",
        buttonSelector: "button[data-video-codec-id]",
        minCount: 2,
        forceHide: isAudio,
      });
      const hasAudio = syncMobilePillAccordion({
        section: mobileAudioSection,
        row: mobileAudioRow,
        valueEl: mobileAudioValue,
        optionsEl: mobileAudioOptions,
        chevronEl: mobileAudioChevron,
        valueSelector: "[data-audio-value]",
        buttonSelector: "button[data-audio-qn]",
        minCount: 1,
        forceHide: false,
      });
      if (mobileOptionsCard) {
        const showCard = !isAudio || hasQuality || hasCodec || hasAudio;
        mobileOptionsCard.classList.toggle("hidden", !showCard);
        mobileOptionsCard.classList.toggle("flex", showCard);
      }
    }

    let lastMobileSheetHeight = null;

    function clearMobileSheetHeight() {
      if (!mobileSheetPanel || !mobileSheetPanel.style) return;
      if (lastMobileSheetHeight !== "") {
        mobileSheetPanel.style.height = "";
        mobileSheetPanel.style.maxHeight = "";
        lastMobileSheetHeight = "";
      }
    }

    function syncMobileSheetHeight() {
      if (!mobileSheetPanel || !mobileSheetPanel.style) return;
      const vh = typeof window !== "undefined" ? Number(window.innerHeight) : 0;
      if (isFullscreen() || isAudio || !Number.isFinite(vh) || vh <= 0) {
        clearMobileSheetHeight();
        return;
      }
      const detailsCol =
        typeof document.getElementById === "function"
          ? document.getElementById("video-details-col")
          : null;
      const playerWrapper =
        typeof document.getElementById === "function"
          ? document.getElementById("player-wrapper")
          : null;
      let anchorTop = null;
      if (detailsCol && typeof detailsCol.getBoundingClientRect === "function") {
        const rect = detailsCol.getBoundingClientRect();
        if (rect && Number.isFinite(rect.top)) {
          anchorTop = rect.top;
        }
      } else if (playerWrapper && typeof playerWrapper.getBoundingClientRect === "function") {
        const rect = playerWrapper.getBoundingClientRect();
        if (rect && Number.isFinite(rect.bottom)) {
          anchorTop = rect.bottom;
        }
      }
      if (anchorTop === null) {
        clearMobileSheetHeight();
        return;
      }
      if (anchorTop > 0 && anchorTop < vh) {
        const targetHeight = Math.round(vh - anchorTop);
        const clampedHeight = Math.min(Math.round(vh * 0.92), Math.max(240, targetHeight));
        const nextHeight = `${clampedHeight}px`;
        if (nextHeight !== lastMobileSheetHeight) {
          mobileSheetPanel.style.height = nextHeight;
          mobileSheetPanel.style.maxHeight = nextHeight;
          lastMobileSheetHeight = nextHeight;
        }
      } else if (anchorTop <= 0) {
        if (lastMobileSheetHeight !== "85dvh") {
          mobileSheetPanel.style.height = "85dvh";
          mobileSheetPanel.style.maxHeight = "85dvh";
          lastMobileSheetHeight = "85dvh";
        }
      } else {
        clearMobileSheetHeight();
      }
    }

    function collapseMobileAccordion(row, panel, chevron) {
      if (row) row.setAttribute("aria-expanded", "false");
      if (panel) {
        panel.classList.add("hidden");
        panel.classList.remove("flex");
      }
      if (chevron) chevron.classList.remove("rotate-90");
    }

    function setMobileChaptersExpanded(expanded) {
      if (!mobileChaptersRow || !mobileChaptersList) return;
      const next = Boolean(expanded);
      mobileChaptersRow.setAttribute("aria-expanded", next ? "true" : "false");
      mobileChaptersList.classList.toggle("hidden", !next);
      mobileChaptersList.classList.toggle("flex", next);
      if (mobileChaptersChevron) {
        mobileChaptersChevron.classList.toggle("rotate-90", next);
      }
      if (next) {
        const activeRow = mobileChaptersList.querySelector("button.active");
        activeRow?.scrollIntoView?.({ block: "nearest" });
      }
    }

    function openMobileSheet(modeOrOpts) {
      if (!mobileSheet) return;
      const sheetOpts = modeOrOpts && typeof modeOrOpts === "object" ? modeOrOpts : null;
      const mode = typeof modeOrOpts === "string" ? modeOrOpts : sheetOpts?.mode;
      const nextMode = mode === "captions" ? "captions" : "settings";
      if (shortcutsOpen) closeShortcuts(false);
      if (chaptersOpen) closeChapters(false);
      if (nextMode === "settings" && captionsOpen && !mobileSheetOpen) closeCaptions();
      if (nextMode === "captions" && settingsOpen && !mobileSheetOpen) closeSettings();
      mobileSheetMode = nextMode;
      showControls(false);
      if (mobileSheetTitle) {
        mobileSheetTitle.textContent =
          nextMode === "captions" ? I18n.t("Captions") : I18n.t("Player Controls");
      }
      mobileSheet.setAttribute(
        "aria-label",
        nextMode === "captions" ? I18n.t("Captions") : I18n.t("Player Controls")
      );
      if (mobileSheetSettings) {
        mobileSheetSettings.classList.toggle("hidden", nextMode === "captions");
        mobileSheetSettings.classList.toggle("flex", nextMode !== "captions");
      }
      if (mobileSheetCaptions) {
        mobileSheetCaptions.classList.toggle("hidden", nextMode !== "captions");
        mobileSheetCaptions.classList.toggle("flex", nextMode === "captions");
      }
      if (nextMode === "captions") {
        buildMobileCaptionsContent();
        syncCaptionsState();
        syncCaptionStyleUI();
        captionsOpen = true;
        settingsOpen = false;
        if (captionsBtn) captionsBtn.setAttribute("aria-expanded", "true");
        if (settingsBtn) settingsBtn.setAttribute("aria-expanded", "false");
      } else {
        syncVolumeState();
        syncSpeedMenu();
        syncLoopState();
        syncMobileQualityOptions();
        syncDanmakuSettingsPanels();
        setDanmakuActive(window.dm_status !== false);
        syncActiveChapter(video.currentTime, false);
        if (sheetOpts?.expandChapters && timelineData.chapters.length > 0) {
          setMobileChaptersExpanded(true);
        }
        settingsOpen = true;
        captionsOpen = false;
        if (settingsBtn) settingsBtn.setAttribute("aria-expanded", "true");
        if (captionsBtn) captionsBtn.setAttribute("aria-expanded", "false");
      }
      if (mobileSheetPanel) mobileSheetPanel.style.transform = "";
      syncMobileSheetHeight();
      mobileSheet.classList.remove("hidden");
      mobileSheet.classList.add("flex");
      mobileSheet.inert = false;
      mobileSheetOpen = true;
    }

    function closeMobileSheet() {
      if (!mobileSheet) return;
      if (mobileSheetPanel) mobileSheetPanel.style.transform = "";
      clearMobileSheetHeight();
      mobileSheet.classList.add("hidden");
      mobileSheet.classList.remove("flex");
      mobileSheet.inert = true;
      mobileSheetOpen = false;
      mobileSheetMode = "settings";
      settingsOpen = false;
      captionsOpen = false;
      setMobileChaptersExpanded(false);
      collapseMobileAccordion(mobileQualityRow, mobileQualityOptions, mobileQualityChevron);
      collapseMobileAccordion(mobileCodecRow, mobileCodecOptions, mobileCodecChevron);
      collapseMobileAccordion(mobileAudioRow, mobileAudioOptions, mobileAudioChevron);
      collapseMobileAccordion(
        mobileDanmakuSettingsRow,
        mobileDanmakuSettingsPanel,
        mobileDanmakuSettingsChevron
      );
      collapseMobileAccordion(
        mobileCaptionSettingsRow,
        mobileCaptionSettingsPanel,
        mobileCaptionSettingsChevron
      );
      if (settingsBtn) settingsBtn.setAttribute("aria-expanded", "false");
      if (captionsBtn) captionsBtn.setAttribute("aria-expanded", "false");
      scheduleIdle();
    }

    function buildCaptionStyleControls(bodyClass) {
      const wrap = document.createDocumentFragment();
      const body = document.createElement("div");
      body.className = bodyClass || "px-2.5 py-2 space-y-3";

      function makeStyleSection(titleText, groupName, gridCls, optionsList, onPick) {
        const section = document.createElement("div");
        const heading = document.createElement("div");
        heading.className = "text-[11px] font-medium text-white/65 mb-1.5";
        heading.textContent = titleText;
        section.appendChild(heading);

        const group = document.createElement("div");
        group.dataset.captionStyleGroup = groupName;
        group.className = gridCls;
        optionsList.forEach(({ label, dataset }) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.setAttribute("role", "menuitemradio");
          btn.className =
            "text-xs font-medium transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70";
          Object.keys(dataset).forEach((k) => {
            btn.dataset[k] = String(dataset[k]);
          });
          btn.textContent = label;
          btn.addEventListener("click", (e) => {
            e.stopPropagation();
            onPick(btn);
          });
          group.appendChild(btn);
        });
        section.appendChild(group);
        return section;
      }

      body.appendChild(
        makeStyleSection(
          I18n.t("Font size"),
          "font-size",
          "grid grid-cols-4 gap-1.5",
          CAPTION_FONT_SIZES.map((size) => ({
            label: size,
            dataset: { captionFontSize: size },
          })),
          (btn) => updateCaptionStyle({ fontSize: btn.dataset.captionFontSize })
        )
      );

      body.appendChild(
        makeStyleSection(
          I18n.t("Background opacity"),
          "bg-opacity",
          "grid grid-cols-4 gap-1.5",
          CAPTION_BG_OPACITIES.map((item) => ({
            label: item.key,
            dataset: { captionBgOpacity: item.key },
          })),
          (btn) => updateCaptionStyle({ bgOpacity: btn.dataset.captionBgOpacity })
        )
      );

      body.appendChild(
        makeStyleSection(
          I18n.t("Position"),
          "position",
          "grid grid-cols-3 gap-1.5",
          CAPTION_POSITIONS.map((item) => ({
            label: getCaptionPositionLabel(item.key),
            dataset: { captionPosition: item.key },
          })),
          (btn) => updateCaptionStyle({ position: btn.dataset.captionPosition })
        )
      );

      const offsetSection = document.createElement("div");
      const offsetHeading = document.createElement("div");
      offsetHeading.className = "text-[11px] font-medium text-white/65 mb-1.5";
      offsetHeading.textContent = I18n.t("Timing offset");
      offsetSection.appendChild(offsetHeading);
      const offsetControls = document.createElement("div");
      offsetControls.className = "flex items-center gap-1.5";
      const makeOffsetBtn = (labelText, delta, extraAttr) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.setAttribute("role", "menuitem");
        if (delta !== null) {
          btn.dataset.captionOffsetStep = String(delta);
        } else if (extraAttr) {
          btn.dataset[extraAttr] = "1";
        }
        btn.className =
          "rounded-lg border border-white/15 bg-white/8 px-2 py-1 text-xs font-medium text-white/90 hover:bg-white/16 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-white/70";
        btn.textContent = labelText;
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          applyCaptionOffset(delta === null ? 0 : captionOffsetSec + delta);
        });
        return btn;
      };
      const offsetVal = document.createElement("span");
      offsetVal.dataset.captionOffsetValue = "1";
      offsetVal.className = "flex-1 text-center text-xs font-medium text-white tabular-nums";
      offsetVal.textContent = formatCaptionOffset(captionOffsetSec);
      offsetControls.appendChild(makeOffsetBtn("-0.5s", -CAPTION_OFFSET_STEP));
      offsetControls.appendChild(offsetVal);
      offsetControls.appendChild(makeOffsetBtn("+0.5s", CAPTION_OFFSET_STEP));
      offsetControls.appendChild(makeOffsetBtn(I18n.t("Reset"), null, "captionOffsetReset"));
      offsetSection.appendChild(offsetControls);
      body.appendChild(offsetSection);

      wrap.appendChild(body);

      const footerSep = document.createElement("div");
      footerSep.className = "my-1 h-px bg-white/10";
      wrap.appendChild(footerSep);

      const resetBtn = document.createElement("button");
      resetBtn.type = "button";
      resetBtn.setAttribute("role", "menuitem");
      resetBtn.dataset.captionReset = "1";
      resetBtn.className =
        "w-full rounded-xl px-3 py-2 text-xs transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70";
      resetBtn.textContent = I18n.t("Reset to defaults");
      resetBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        resetCaptionStyle();
      });
      wrap.appendChild(resetBtn);

      return wrap;
    }

    function buildMobileCaptionsContent() {
      if (mobileCaptionsTracks) {
        mobileCaptionsTracks.innerHTML = "";
        const makeTrackRow = (labelText, datasetMap, onPick) => {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.setAttribute("role", "menuitemradio");
          btn.setAttribute("aria-checked", "false");
          btn.className =
            "group flex min-h-10 w-full min-w-0 items-center justify-between gap-2 px-3 py-2 text-left text-[13px] font-medium text-white/90 transition-colors hover:bg-white/[0.06]";
          Object.keys(datasetMap).forEach((k) => {
            btn.dataset[k] = String(datasetMap[k]);
          });
          const labelSpan = document.createElement("span");
          labelSpan.className = "min-w-0 truncate";
          labelSpan.textContent = labelText;
          btn.appendChild(labelSpan);
          const checkWrap = document.createElement("span");
          checkWrap.className = "inline-flex shrink-0 items-center justify-center";
          checkWrap.innerHTML = MENU_ICONS.check;
          btn.appendChild(checkWrap);
          btn.addEventListener("click", (e) => {
            e.stopPropagation();
            onPick();
          });
          return btn;
        };

        mobileCaptionsTracks.appendChild(
          makeTrackRow(I18n.t("Off"), { captionTrack: "off" }, () => {
            selectSubtitleTrack(null, true);
            closeMobileSheet();
          })
        );

        subtitleEntries.forEach((entry, idx) => {
          mobileCaptionsTracks.appendChild(
            makeTrackRow(
              entry.label || entry.srclang,
              { captionTrack: idx, captionLang: entry.srclang },
              () => {
                selectSubtitleTrack(entry.track, true);
                closeMobileSheet();
              }
            )
          );
        });

        if (mobileSecondaryCaptionSection && mobileSecondaryCaptionTracks) {
          if (subtitleEntries.length > 1) {
            mobileSecondaryCaptionSection.classList.remove("hidden");
            mobileSecondaryCaptionTracks.innerHTML = "";
            mobileSecondaryCaptionTracks.appendChild(
              makeTrackRow(I18n.t("Off"), { secondaryCaptionTrack: "off" }, () => {
                selectSecondarySubtitleTrack(null, true);
              })
            );
            subtitleEntries.forEach((entry, idx) => {
              mobileSecondaryCaptionTracks.appendChild(
                makeTrackRow(
                  entry.label || entry.srclang,
                  { secondaryCaptionTrack: idx, captionLang: entry.srclang },
                  () => {
                    selectSecondarySubtitleTrack(entry.track, true);
                  }
                )
              );
            });
          } else {
            mobileSecondaryCaptionSection.classList.add("hidden");
          }
        }
      }

      if (mobileCaptionSettingsPanel && mobileCaptionSettingsPanel.children.length === 0) {
        mobileCaptionSettingsPanel.appendChild(
          buildCaptionStyleControls("px-3 pt-1 pb-2.5 space-y-3")
        );
      }
    }

    function buildCaptionsMenu() {
      if (!captionsList || subtitleEntries.length === 0) return;
      captionsList.innerHTML = "";

      const main = document.createElement("div");
      main.dataset.menuView = "main";
      main.className = "flex flex-col gap-0.5";

      const offBtn = makeOptionButton(I18n.t("Off"), { captionTrack: "off" }, () => {
        selectSubtitleTrack(null, true);
        closeCaptions();
      });
      main.appendChild(offBtn);

      subtitleEntries.forEach((entry, idx) => {
        const trackBtn = makeOptionButton(
          entry.label || entry.srclang,
          { captionTrack: idx, captionLang: entry.srclang },
          () => {
            selectSubtitleTrack(entry.track, true);
            closeCaptions();
          }
        );
        main.appendChild(trackBtn);
      });

      const sep = document.createElement("div");
      sep.className = "my-1 h-px bg-white/10";
      main.appendChild(sep);

      if (subtitleEntries.length > 1) {
        const secNav = document.createElement("button");
        secNav.type = "button";
        secNav.setAttribute("role", "menuitem");
        secNav.dataset.captionSecondaryNav = "1";
        secNav.className =
          "w-full flex items-center justify-between gap-4 rounded-xl px-3 py-2.5 text-xs font-medium text-white/90 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70";
        const secLeft = document.createElement("span");
        secLeft.className = "flex items-center gap-2.5";
        const secLabel = document.createElement("span");
        secLabel.textContent = I18n.t("Secondary track");
        secLeft.appendChild(secLabel);
        secNav.appendChild(secLeft);
        const secRight = document.createElement("span");
        secRight.className = "ml-auto inline-flex items-center gap-1 text-white/55";
        const secVal = document.createElement("span");
        secVal.dataset.captionSecondaryValue = "1";
        secVal.className = "text-[11px] max-w-20 truncate";
        secVal.textContent = I18n.t("Off");
        const secChev = document.createElement("span");
        secChev.className = "inline-flex items-center justify-center";
        secChev.innerHTML = MENU_ICONS.chevronRight;
        secRight.appendChild(secVal);
        secRight.appendChild(secChev);
        secNav.appendChild(secRight);
        secNav.addEventListener("click", (e) => {
          e.stopPropagation();
          syncCaptionsState();
          captionsMenuInvoker = secNav;
          switchCaptionsView("secondary", "forward");
        });
        main.appendChild(secNav);
      }

      if (document.getElementById("transcript-card")) {
        const transcriptNav = document.createElement("button");
        transcriptNav.type = "button";
        transcriptNav.setAttribute("role", "menuitem");
        transcriptNav.dataset.captionTranscriptNav = "1";
        transcriptNav.className =
          "w-full flex items-center justify-between gap-4 rounded-xl px-3 py-2.5 text-xs font-medium text-white/90 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70";
        const trLeft = document.createElement("span");
        trLeft.className = "flex items-center gap-2.5";
        const trIcon = document.createElement("span");
        trIcon.className = "inline-flex items-center justify-center";
        trIcon.innerHTML = MENU_ICONS.transcript;
        trLeft.appendChild(trIcon);
        const trLabel = document.createElement("span");
        trLabel.textContent = I18n.t("Transcript");
        trLeft.appendChild(trLabel);
        transcriptNav.appendChild(trLeft);
        transcriptNav.addEventListener("click", (e) => {
          e.stopPropagation();
          closeCaptions();
          openTranscriptPanel();
        });
        main.appendChild(transcriptNav);
      }

      const settingsNav = document.createElement("button");
      settingsNav.type = "button";
      settingsNav.setAttribute("role", "menuitem");
      settingsNav.dataset.captionSettingsNav = "1";
      settingsNav.className =
        "w-full flex items-center justify-between gap-4 rounded-xl px-3 py-2.5 text-xs font-medium text-white/90 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70";
      const navLeft = document.createElement("span");
      navLeft.className = "flex items-center gap-2.5";
      const navIcon = document.createElement("span");
      navIcon.className = "inline-flex items-center justify-center";
      navIcon.innerHTML = MENU_ICONS.captionsSettings;
      navLeft.appendChild(navIcon);
      const navLabel = document.createElement("span");
      navLabel.textContent = I18n.t("Caption settings");
      navLeft.appendChild(navLabel);
      settingsNav.appendChild(navLeft);
      const navChev = document.createElement("span");
      navChev.className = "ml-auto inline-flex items-center justify-center text-white/55";
      navChev.innerHTML = MENU_ICONS.chevronRight;
      settingsNav.appendChild(navChev);
      settingsNav.addEventListener("click", (e) => {
        e.stopPropagation();
        syncCaptionStyleUI();
        captionsMenuInvoker = settingsNav;
        switchCaptionsView("settings", "forward");
      });
      main.appendChild(settingsNav);
      captionsList.appendChild(main);

      const settingsView = document.createElement("div");
      settingsView.dataset.menuView = "settings";
      settingsView.className = "flex flex-col gap-0.5 w-64";
      settingsView.hidden = true;

      const backBtn = document.createElement("button");
      backBtn.type = "button";
      backBtn.setAttribute("role", "menuitem");
      backBtn.className =
        "w-full flex items-center gap-2 rounded-xl px-3 py-2 text-xs font-semibold text-white/80 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70";
      const backChev = document.createElement("span");
      backChev.className = "inline-flex items-center justify-center";
      backChev.innerHTML = MENU_ICONS.chevronLeft;
      backBtn.appendChild(backChev);
      const backTxt = document.createElement("span");
      backTxt.textContent = I18n.t("Caption settings");
      backBtn.appendChild(backTxt);
      backBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        switchCaptionsView("main", "back");
      });
      settingsView.appendChild(backBtn);

      const headerSep = document.createElement("div");
      headerSep.className = "my-1 h-px bg-white/10";
      settingsView.appendChild(headerSep);

      settingsView.appendChild(buildCaptionStyleControls("px-2.5 py-2 space-y-3"));

      captionsList.appendChild(settingsView);

      if (subtitleEntries.length > 1) {
        const secondaryView = document.createElement("div");
        secondaryView.dataset.menuView = "secondary";
        secondaryView.className = "flex flex-col gap-0.5";
        secondaryView.hidden = true;
        const secBackBtn = document.createElement("button");
        secBackBtn.type = "button";
        secBackBtn.setAttribute("role", "menuitem");
        secBackBtn.className =
          "w-full flex items-center gap-2 rounded-xl px-3 py-2 text-xs font-semibold text-white/80 hover:bg-white/12 transition-colors outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-white/70";
        const secBackChev = document.createElement("span");
        secBackChev.className = "inline-flex items-center justify-center";
        secBackChev.innerHTML = MENU_ICONS.chevronLeft;
        secBackBtn.appendChild(secBackChev);
        const secBackTxt = document.createElement("span");
        secBackTxt.textContent = I18n.t("Secondary track");
        secBackBtn.appendChild(secBackTxt);
        secBackBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          switchCaptionsView("main", "back");
        });
        secondaryView.appendChild(secBackBtn);
        const secSep = document.createElement("div");
        secSep.className = "my-1 h-px bg-white/10";
        secondaryView.appendChild(secSep);
        secondaryView.appendChild(
          makeOptionButton(I18n.t("Off"), { secondaryCaptionTrack: "off" }, () => {
            selectSecondarySubtitleTrack(null, true);
            closeCaptions();
          })
        );
        subtitleEntries.forEach((entry, idx) => {
          secondaryView.appendChild(
            makeOptionButton(
              entry.label || entry.srclang,
              { secondaryCaptionTrack: idx, captionLang: entry.srclang },
              () => {
                selectSecondarySubtitleTrack(entry.track, true);
                closeCaptions();
              }
            )
          );
        });
        captionsList.appendChild(secondaryView);
      }

      buildMobileCaptionsContent();
      syncCaptionStyleUI();
      syncCaptionOffsetUI();
    }

    function positionCaptionsMenu() {
      positionFloatingMenu(captionsMenu, captionsBtn, captionsList, {
        measureActiveView: true,
        requirePositiveHeight: false,
      });
    }

    function positionChaptersMenu() {
      positionFloatingMenu(chaptersMenu, chaptersBtn, chaptersList, {
        align: "left",
        minWidth: 320,
        audioMaxHeight: 260,
        maxCap: 260,
        minHeight: 80,
        verticalBuffer: 56,
      });
    }

    function openChapters() {
      if (!timelineData.chapters.length) return;
      if (isMobileViewport() && mobileSheet) {
        openMobileSheet({ expandChapters: true });
        return;
      }
      if (!chaptersMenu || !chaptersBtn) return;
      if (settingsOpen) closeSettings();
      if (captionsOpen) closeCaptions();
      if (shortcutsOpen) closeShortcuts(false);
      showControls(false);
      syncActiveChapter(video.currentTime, false);
      chaptersMenu.classList.remove("hidden");
      chaptersMenu.inert = false;
      chaptersBtn.setAttribute("aria-expanded", "true");
      chaptersOpen = true;
      positionChaptersMenu();
      const targetRow =
        chaptersList?.querySelector("button.active") ||
        chaptersList?.querySelector("button[data-chapter-index]");
      targetRow?.scrollIntoView?.({ block: "nearest" });
      targetRow?.focus?.();
    }

    function closeChapters(restoreFocus) {
      if (!chaptersMenu || !chaptersBtn) return;
      const shouldRestore =
        restoreFocus ||
        (typeof chaptersMenu.contains === "function" &&
          chaptersMenu.contains(document.activeElement));
      chaptersMenu.classList.add("hidden");
      chaptersMenu.inert = true;
      chaptersBtn.setAttribute("aria-expanded", "false");
      chaptersOpen = false;
      if (shouldRestore) {
        chaptersBtn.focus?.();
      }
      scheduleIdle();
    }

    function toggleChaptersMenu() {
      if (chaptersOpen) closeChapters(true);
      else openChapters();
    }

    function openCaptions() {
      if (isMobileViewport() && mobileSheet) {
        openMobileSheet("captions");
        return;
      }
      if (!captionsMenu || !captionsBtn) return;
      if (settingsOpen) closeSettings();
      if (chaptersOpen) closeChapters(false);
      captionsMenuInvoker = null;
      showControls(false);
      syncCaptionsState();
      syncCaptionStyleUI();
      captionsMenu.classList.remove("opacity-0", "pointer-events-none", "scale-95");
      captionsMenu.classList.add("opacity-100", "scale-100", "pointer-events-auto");
      captionsMenu.inert = false;
      captionsBtn.setAttribute("aria-expanded", "true");
      captionsOpen = true;
      switchCaptionsView("main");
    }

    function closeCaptions() {
      if (mobileSheetOpen && mobileSheetMode === "captions") {
        closeMobileSheet();
        return;
      }
      if (!captionsMenu || !captionsBtn) return;
      captionsMenu.classList.add("opacity-0", "pointer-events-none", "scale-95");
      captionsMenu.classList.remove("opacity-100", "scale-100", "pointer-events-auto");
      if (
        typeof captionsMenu.contains === "function" &&
        captionsMenu.contains(document.activeElement)
      ) {
        captionsBtn.focus?.();
      }
      captionsMenu.inert = true;
      captionsBtn.setAttribute("aria-expanded", "false");
      captionsOpen = false;
      scheduleIdle();
    }

    function toggleCaptionsMenu() {
      if (captionsOpen) closeCaptions();
      else openCaptions();
    }

    function openSettings() {
      if (isMobileViewport() && mobileSheet) {
        openMobileSheet("settings");
        return;
      }
      if (!settingsMenu || !settingsBtn) return;
      if (shortcutsOpen) closeShortcuts(false);
      if (captionsOpen) closeCaptions();
      if (chaptersOpen) closeChapters(false);
      ensureDefaultSettingsMenu();
      menuInvoker = null;
      showControls(false);
      syncSpeedMenu();
      syncDanmakuControls();
      syncLoopState();
      positionSettingsMenu("main");
      settingsMenu.classList.remove("opacity-0", "pointer-events-none", "scale-95");
      settingsMenu.classList.add("opacity-100", "scale-100", "pointer-events-auto");
      settingsMenu.inert = false;
      settingsBtn.setAttribute("aria-expanded", "true");
      settingsOpen = true;
      switchMenuView("main");
    }

    function closeSettings() {
      if (mobileSheetOpen) {
        closeMobileSheet();
      }
      if (!settingsMenu || !settingsBtn) return;
      settingsMenu.classList.add("opacity-0", "pointer-events-none", "scale-95");
      settingsMenu.classList.remove("opacity-100", "scale-100", "pointer-events-auto");
      if (
        typeof settingsMenu.contains === "function" &&
        settingsMenu.contains(document.activeElement)
      ) {
        settingsBtn.focus?.();
      }
      settingsMenu.inert = true;
      settingsBtn.setAttribute("aria-expanded", "false");
      settingsOpen = false;
      scheduleIdle();
    }

    function toggleSettings() {
      if (mobileSheetOpen && mobileSheetMode === "captions") {
        openSettings();
      } else if (settingsOpen || mobileSheetOpen) {
        closeSettings();
      } else {
        openSettings();
      }
    }

    function openShortcuts() {
      if (shortcutsOpen) return;
      shortcutsOpen = true;
      if (settingsOpen) closeSettings();
      if (chaptersOpen) closeChapters(false);
      shortcutsInvoker = document.activeElement instanceof Element ? document.activeElement : null;
      showControls(false);
      scheduleIdle();
      if (shortcutsModal) {
        shortcutsModal.classList.remove("hidden", "opacity-0", "pointer-events-none");
        shortcutsModal.classList.add("flex", "opacity-100", "pointer-events-auto");
        shortcutsPanel?.classList.add("backdrop-blur-md");
        shortcutsModal.inert = false;
        shortcutsCloseBtn?.focus?.();
      } else {
        if (!helpDialog) {
          helpDialog = createHelpDialog();
          root.appendChild(helpDialog);
        }
        helpDialog.hidden = false;
        helpDialog.classList.remove("hidden");
      }
    }

    function closeShortcuts(restoreFocus = true) {
      if (!shortcutsOpen) return;
      if (shortcutsModal) {
        shortcutsModal.classList.add("hidden", "opacity-0", "pointer-events-none");
        shortcutsModal.classList.remove("flex", "opacity-100", "pointer-events-auto");
        shortcutsPanel?.classList.remove("backdrop-blur-md");
        shortcutsModal.inert = true;
      } else if (helpDialog) {
        helpDialog.hidden = true;
        helpDialog.classList.add("hidden");
      }
      shortcutsOpen = false;
      const invoker = shortcutsInvoker;
      shortcutsInvoker = null;
      if (restoreFocus && shortcutsModal) {
        if (invoker && typeof invoker.focus === "function" && invoker !== shortcutsModal) {
          invoker.focus();
        } else {
          root.focus?.();
        }
      }
      scheduleIdle();
    }

    function toggleShortcuts() {
      if (shortcutsOpen) closeShortcuts(true);
      else openShortcuts();
    }

    function setDanmakuActive(enabled) {
      if (danmakuBtn) {
        danmakuBtn.setAttribute("aria-pressed", enabled ? "true" : "false");
        danmakuBtn.style.opacity = enabled ? "1" : "0.5";
      }
      if (mobileDanmakuSwitch) {
        mobileDanmakuSwitch.setAttribute("aria-checked", enabled ? "true" : "false");
        mobileDanmakuSwitch.classList.toggle("bg-[var(--player-primary,#ff97b5)]", enabled);
        mobileDanmakuSwitch.classList.toggle("justify-end", enabled);
        mobileDanmakuSwitch.classList.toggle("bg-white/20", !enabled);
        mobileDanmakuSwitch.classList.toggle("justify-start", !enabled);
      }
      if (mobileDanmakuKnob) {
        mobileDanmakuKnob.classList.toggle("bg-[var(--player-on-primary,#000)]", enabled);
        mobileDanmakuKnob.classList.toggle("bg-white/70", !enabled);
      }
      if (mobileDanmakuCheck) {
        mobileDanmakuCheck.classList.toggle("hidden", !enabled);
      }
    }

    function enterCssFullscreen() {
      cssFullscreen = true;
      root.setAttribute("data-css-fullscreen", "true");
      if (document.documentElement) {
        document.documentElement.setAttribute("data-miku-css-fullscreen", "true");
      }
      syncFullscreenState();
    }

    function exitCssFullscreen() {
      cssFullscreen = false;
      root.removeAttribute("data-css-fullscreen");
      if (document.documentElement) {
        document.documentElement.removeAttribute("data-miku-css-fullscreen");
      }
      syncFullscreenState();
    }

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
          list.push({ key: "chat", label: I18n.t("Chat"), el, home });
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
      if (danmakuData.comments.length > 0) {
        addSource("danmaku", I18n.t("Danmaku"), dmEl, dmHome);
      }
      return list;
    }

    function findDrawerSource() {
      return findDrawerSources()[0] || null;
    }

    function activateDrawerPanel(key) {
      if (!reparentedPanels.length) return;
      const target = reparentedPanels.find((p) => p.key === key) || reparentedPanels[0];
      activeDrawerPanelKey = target.key;
      reparentedPanels.forEach((p) => {
        const isOn = p.key === activeDrawerPanelKey;
        p.el.classList.toggle("hidden", !isOn);
        if (isOn && p.key === "transcript") {
          const body = document.getElementById("transcript-body");
          if (body) body.classList.remove("hidden");
          transcriptExpanded = true;
          if (transcriptSelectedTrack) refreshTranscriptForTrack(transcriptSelectedTrack);
        } else if (isOn && p.key === "danmaku") {
          const body = document.getElementById("danmaku-list-body");
          if (body) body.classList.remove("hidden");
          danmakuListExpanded = true;
          renderDanmakuListWindow();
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
    }

    function mountDrawerContent(preferredKey) {
      if (!drawerBody) return;
      if (reparentedPanels.length === 0) {
        const sources = findDrawerSources();
        if (!sources.length) return;
        reparentedPanels = sources.map((src) => ({
          ...src,
          wasHidden: src.el.classList.contains("hidden"),
        }));
        reparentedEl = reparentedPanels[0].el;
        reparentedPanels.forEach((p) => {
          p.el.setAttribute("data-in-drawer", "1");
          drawerBody.appendChild(p.el);
        });
        if (drawerTabs) {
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
                activateDrawerPanel(p.key);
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
      }
      activateDrawerPanel(preferredKey || activeDrawerPanelKey || reparentedPanels[0].key);
      if (isLive && reparentedEl) {
        reparentedEl.scrollTop = reparentedEl.scrollHeight;
      }
    }

    function restoreDrawerContent() {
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
        if (p.key === "transcript") {
          transcriptExpanded = restoredExpanded;
          const trEls = getTranscriptElements();
          if (trEls?.toggle) {
            trEls.toggle.setAttribute("aria-expanded", restoredExpanded ? "true" : "false");
          }
          if (trEls?.chevron) {
            trEls.chevron.classList.toggle("rotate-180", restoredExpanded);
          }
        } else if (p.key === "danmaku") {
          danmakuListExpanded = restoredExpanded;
          const dmEls = getDanmakuListElements();
          if (dmEls?.toggle) {
            dmEls.toggle.setAttribute("aria-expanded", restoredExpanded ? "true" : "false");
          }
          if (dmEls?.chevron) {
            dmEls.chevron.classList.toggle("rotate-180", restoredExpanded);
          }
        }
      });
    }

    function getDrawerFocusables() {
      if (!drawer) return [];
      return Array.from(
        drawer.querySelectorAll(
          'a[href], button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])'
        )
      ).filter((el) => !el.hidden && !el.closest(".hidden"));
    }

    function openDrawer(panelKey) {
      if (!drawer || !drawerToggleBtn) return;
      if (settingsOpen) closeSettings();
      if (chaptersOpen) closeChapters(false);
      mountDrawerContent(panelKey);
      drawer.classList.remove("hidden");
      drawer.classList.add("flex");
      drawer.inert = false;
      drawer.setAttribute("aria-hidden", "false");
      drawerToggleBtn.setAttribute("aria-expanded", "true");
      drawerToggleBtn.setAttribute("aria-pressed", "true");
      drawerOpen = true;
      showControls(false);
      if (isLive && reparentedEl) {
        reparentedEl.scrollTop = reparentedEl.scrollHeight;
      }
      const focusables = getDrawerFocusables();
      const target = drawerCloseBtn || focusables[0];
      target?.focus?.();
    }

    function closeDrawer(restoreFocus) {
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
      if (restoreFocus && drawerToggleBtn) {
        drawerToggleBtn.focus?.();
      }
      scheduleIdle();
    }

    function toggleDrawer() {
      if (drawerOpen) closeDrawer(true);
      else openDrawer();
    }

    function syncFullscreenState() {
      invalidateScrubberGeometry();
      closeContextMenu(false);
      const isFs = isFullscreen();
      if (!isFs && screenLocked) {
        screenLocked = false;
        syncLockState();
      }
      if (iconFsEnter) iconFsEnter.classList.toggle("hidden", isFs);
      if (iconFsExit) iconFsExit.classList.toggle("hidden", !isFs);
      setBtnLabel(fullscreenBtn, isFs ? I18n.t("Exit fullscreen") : I18n.t("Fullscreen"));
      const hasDrawerContent = Boolean(reparentedEl || findDrawerSource());
      if (drawerToggleBtn) {
        drawerToggleBtn.classList.toggle("hidden", !(isFs && hasDrawerContent));
      }
      if (isFs && hasDrawerContent) {
        mountDrawerContent();
      } else if (!isFs) {
        if (drawerOpen) closeDrawer(false);
        restoreDrawerContent();
      }
      syncLockBtnVisibility(isFs && Boolean(bottomBar && bottomBar.hasAttribute("data-visible")));
      if (window.dm && typeof window.dm.resize === "function") {
        setTimeout(() => window.dm && window.dm.resize(), 120);
      }
    }

    function toggleFullscreen() {
      if (cssFullscreen) {
        exitCssFullscreen();
        return;
      }
      if (document.fullscreenElement === root || document.webkitFullscreenElement === root) {
        const exit = document.exitFullscreen || document.webkitExitFullscreen;
        if (exit) Promise.resolve(exit.call(document)).catch(() => {});
        return;
      }
      if (typeof root.requestFullscreen === "function") {
        root.requestFullscreen().catch(() => {
          enterCssFullscreen();
        });
      } else if (typeof root.webkitRequestFullscreen === "function") {
        root.webkitRequestFullscreen();
      } else {
        enterCssFullscreen();
      }
    }

    function syncPipState() {
      if (!pipBtn) return;
      const supported = Boolean(document.pictureInPictureEnabled && !video.disablePictureInPicture);
      pipBtn.classList.toggle("hidden", !supported);
      const active = document.pictureInPictureElement === video;
      setBtnLabel(pipBtn, I18n.t("Picture-in-Picture"));
      pipBtn.setAttribute("aria-pressed", active ? "true" : "false");
    }

    function togglePip() {
      if (!document.pictureInPictureEnabled) return;
      if (document.pictureInPictureElement === video) {
        document.exitPictureInPicture().catch(() => {});
      } else if (typeof video.requestPictureInPicture === "function") {
        video.requestPictureInPicture().catch(() => {});
      }
    }

    const theaterMql =
      typeof window.matchMedia === "function" ? window.matchMedia(THEATER_MEDIA_QUERY) : null;
    let desiredTheater = !isAudio && storageGet(THEATER_STORAGE_KEY) === "1";

    function isTheaterViewport() {
      if (theaterMql) return theaterMql.matches;
      return typeof window.innerWidth === "number" ? window.innerWidth >= 1024 : true;
    }

    function setTheater(enabled, persist) {
      const layout = document.getElementById("video-layout");
      if (!layout || isAudio) return;
      const allowed = isTheaterViewport();
      if (persist && !allowed) return;
      const active = Boolean(enabled && allowed);
      const prevActive = layout.getAttribute("data-theater") === "true";
      if (active && document.pictureInPictureElement === video) {
        document.exitPictureInPicture().catch(() => {});
      }
      if (active) {
        layout.setAttribute("data-theater", "true");
      } else {
        layout.removeAttribute("data-theater");
      }
      if (theaterBtn) {
        theaterBtn.setAttribute("aria-pressed", active ? "true" : "false");
        setBtnLabel(theaterBtn, active ? I18n.t("Exit theater mode") : I18n.t("Theater mode"));
      }
      if (iconTheaterEnter) iconTheaterEnter.classList.toggle("hidden", active);
      if (iconTheaterExit) iconTheaterExit.classList.toggle("hidden", !active);
      if (persist) {
        desiredTheater = active;
        storageSet(THEATER_STORAGE_KEY, active ? "1" : "0");
      }
      if (prevActive !== active && window.dm && typeof window.dm.resize === "function") {
        setTimeout(() => window.dm && window.dm.resize(), 120);
      }
    }

    function toggleTheater() {
      if (isAudio || !isTheaterViewport()) return;
      const layout = document.getElementById("video-layout");
      if (!layout) return;
      const current = layout.getAttribute("data-theater") === "true";
      setTheater(!current, true);
    }

    function syncTheaterViewport() {
      if (isAudio) return;
      const stored = storageGet(THEATER_STORAGE_KEY);
      if (stored === "1") desiredTheater = true;
      else if (stored === "0") desiredTheater = false;
      setTheater(desiredTheater && isTheaterViewport(), false);
    }

    syncTheaterViewport();
    if (theaterMql) {
      if (typeof theaterMql.addEventListener === "function") {
        theaterMql.addEventListener("change", syncTheaterViewport, { signal });
      } else if (typeof theaterMql.addListener === "function") {
        theaterMql.addListener(syncTheaterViewport);
        signal.addEventListener("abort", () => theaterMql.removeListener(syncTheaterViewport), {
          once: true,
        });
      }
    }

    if (playBtn) {
      playBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          togglePlay(false);
        },
        { signal }
      );
    }

    if (muteBtn) {
      muteBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          if (isMobileViewport() && mobileSheet) {
            openMobileSheet();
          } else {
            toggleMute(false);
          }
        },
        { signal }
      );
    }

    if (lockBtn) {
      lockBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          toggleScreenLock();
        },
        { signal }
      );
    }

    function bindVolumeSlider(
      slider,
      { getPointerId, setPointerId, onDragStart, onDragEnd, keyHud }
    ) {
      if (!slider) return;
      let cachedSliderRect = null;
      let pendingClientX = null;
      const applyVolClientX = (clientX, persist = false) => {
        const ratio = cachedSliderRect
          ? ratioFromRect(cachedSliderRect, clientX)
          : ratioFromPointer(slider, clientX);
        setVolume(ratio, false, { persist });
      };
      const scheduleVolMove = window.helpers.createRafScheduler(
        () => {
          if (pendingClientX === null) return;
          const nextX = pendingClientX;
          pendingClientX = null;
          applyVolClientX(nextX, false);
        },
        { signal }
      );
      dragCancelCallbacks.push(() => {
        scheduleVolMove.cancel();
        pendingClientX = null;
        cachedSliderRect = null;
      });
      slider.addEventListener(
        "pointerdown",
        (e) => {
          e.stopPropagation();
          if (getPointerId() !== null) return;
          setPointerId(e.pointerId);
          if (typeof slider.setPointerCapture === "function") {
            slider.setPointerCapture(e.pointerId);
          }
          scheduleVolMove.cancel();
          pendingClientX = null;
          cachedSliderRect = slider.getBoundingClientRect();
          applyVolClientX(e.clientX, false);
          if (onDragStart) onDragStart();
        },
        { signal }
      );
      slider.addEventListener(
        "pointermove",
        (e) => {
          if (getPointerId() !== e.pointerId) return;
          pendingClientX = e.clientX;
          scheduleVolMove();
        },
        { signal }
      );
      const endVolDrag = (e) => {
        if (getPointerId() !== e.pointerId) return;
        setPointerId(null);
        scheduleVolMove.cancel();
        if (pendingClientX !== null) {
          const finalX = pendingClientX;
          pendingClientX = null;
          applyVolClientX(finalX, false);
        }
        cachedSliderRect = null;
        if (volumeStorageDirty) {
          persistVolumeState();
        }
        if (
          typeof slider.releasePointerCapture === "function" &&
          slider.hasPointerCapture?.(e.pointerId)
        ) {
          slider.releasePointerCapture(e.pointerId);
        }
        if (onDragEnd) onDragEnd();
      };
      slider.addEventListener("pointerup", endVolDrag, { signal });
      slider.addEventListener("pointercancel", endVolDrag, { signal });
      slider.addEventListener(
        "keydown",
        (e) => {
          if (e.key === "ArrowUp" || e.key === "ArrowRight") {
            e.preventDefault();
            setVolume((video.muted ? 0 : video.volume) + 0.05, keyHud);
          } else if (e.key === "ArrowDown" || e.key === "ArrowLeft") {
            e.preventDefault();
            setVolume((video.muted ? 0 : video.volume) - 0.05, keyHud);
          }
        },
        { signal }
      );
    }

    if (mobileSheet) {
      if (mobileSheetBackdrop) {
        mobileSheetBackdrop.addEventListener(
          "click",
          (e) => {
            e.stopPropagation();
            closeMobileSheet();
          },
          { signal }
        );
      }
      if (mobileSheetClose) {
        mobileSheetClose.addEventListener(
          "click",
          (e) => {
            e.stopPropagation();
            closeMobileSheet();
          },
          { signal }
        );
      }
      if (mobileMuteBtn) {
        mobileMuteBtn.addEventListener(
          "click",
          (e) => {
            e.stopPropagation();
            toggleMute(false);
          },
          { signal }
        );
      }
      bindVolumeSlider(mobileVolumeSlider, {
        getPointerId: () => mobileVolumePointerId,
        setPointerId: (id) => {
          mobileVolumePointerId = id;
        },
        keyHud: false,
      });
      if (mobileSpeedPills && mobileSpeedPills.length) {
        mobileSpeedPills.forEach((pill) => {
          pill.addEventListener(
            "click",
            (e) => {
              e.stopPropagation();
              const rate = Number(pill.dataset.mobileSpeedRate);
              if (Number.isFinite(rate) && rate > 0) {
                setPlaybackRate(rate, false);
              }
            },
            { signal }
          );
        });
      }
      if (mobileChaptersRow && mobileChaptersList) {
        mobileChaptersRow.addEventListener(
          "click",
          (e) => {
            e.stopPropagation();
            const expanded = mobileChaptersRow.getAttribute("aria-expanded") === "true";
            setMobileChaptersExpanded(!expanded);
          },
          { signal }
        );
      }
      const bindMobileAccordion = (row, panel, chevron, onExpand) => {
        if (!row || !panel) return;
        row.addEventListener(
          "click",
          (e) => {
            e.stopPropagation();
            const expanded = row.getAttribute("aria-expanded") === "true";
            const next = !expanded;
            row.setAttribute("aria-expanded", next ? "true" : "false");
            panel.classList.toggle("hidden", !next);
            panel.classList.toggle("flex", next);
            if (chevron) chevron.classList.toggle("rotate-90", next);
            if (next && typeof onExpand === "function") onExpand();
          },
          { signal }
        );
      };
      bindMobileAccordion(mobileQualityRow, mobileQualityOptions, mobileQualityChevron);
      bindMobileAccordion(mobileCodecRow, mobileCodecOptions, mobileCodecChevron);
      bindMobileAccordion(mobileAudioRow, mobileAudioOptions, mobileAudioChevron);
      if (mobileLoopSwitch) {
        mobileLoopSwitch.addEventListener(
          "click",
          (e) => {
            e.stopPropagation();
            toggleLoop(false);
          },
          { signal }
        );
      }
      if (mobileDanmakuSwitch) {
        mobileDanmakuSwitch.addEventListener(
          "click",
          (e) => {
            e.stopPropagation();
            if (typeof window.toggleDanmaku === "function") {
              window.toggleDanmaku();
            } else {
              const next = mobileDanmakuSwitch.getAttribute("aria-checked") !== "true";
              setDanmakuEnabled(next, true);
            }
          },
          { signal }
        );
      }
      if (mobileDanmakuSettingsRow && mobileDanmakuSettingsPanel) {
        mobileDanmakuSettingsPanel.innerHTML = "";
        mobileDanmakuSettingsPanel.appendChild(buildDanmakuSettingsBody("mobile"));
        bindMobileAccordion(
          mobileDanmakuSettingsRow,
          mobileDanmakuSettingsPanel,
          mobileDanmakuSettingsChevron,
          syncDanmakuSettingsPanels
        );
      }
      if (mobileBoostPills && mobileBoostPills.length > 0) {
        mobileBoostPills.forEach((btn) => {
          btn.addEventListener(
            "click",
            (e) => {
              e.stopPropagation();
              setVolumeBoost(Number(btn.dataset.mobileBoostLevel), true);
            },
            { signal }
          );
        });
        syncBoostUI();
      }
      if (mobileSleepRow && mobileSleepOptions) {
        buildMobileSleepOptions();
        bindMobileAccordion(mobileSleepRow, mobileSleepOptions, mobileSleepChevron, syncSleepUI);
      }
      if (mobileStatsSwitch) {
        mobileStatsSwitch.addEventListener(
          "click",
          (e) => {
            e.stopPropagation();
            toggleStats();
          },
          { signal }
        );
      }
      if (statsOverlay) {
        statsOverlay.addEventListener("click", (e) => e.stopPropagation(), { signal });
        statsOverlay.addEventListener("dblclick", (e) => e.stopPropagation(), { signal });
        statsOverlay.addEventListener("pointerdown", (e) => e.stopPropagation(), { signal });
      }
      if (statsCloseBtn) {
        statsCloseBtn.addEventListener(
          "click",
          (e) => {
            e.stopPropagation();
            closeStats();
          },
          { signal }
        );
      }
      if (statsCopyBtn) {
        statsCopyBtn.addEventListener(
          "click",
          (e) => {
            e.stopPropagation();
            copyStats();
          },
          { signal }
        );
      }
      bindMobileAccordion(
        mobileCaptionSettingsRow,
        mobileCaptionSettingsPanel,
        mobileCaptionSettingsChevron,
        syncCaptionStyleUI
      );
      bindMobileAccordion(
        mobileSecondaryCaptionRow,
        mobileSecondaryCaptionTracks,
        mobileSecondaryCaptionChevron,
        syncCaptionsState
      );
      bindMobileAccordion(
        mobileTranscriptRow,
        mobileTranscriptPanel,
        mobileTranscriptChevron,
        () => {
          if (transcriptSelectedTrack) {
            refreshTranscriptForTrack(transcriptSelectedTrack);
          }
        }
      );
      if (mobileSheetPanel) {
        let sheetDragOnHandle = false;
        const startSheetDrag = (e) => {
          if (
            e.target &&
            e.target.closest &&
            e.target.closest(
              'input, select, textarea, [role="slider"], [data-mobile-volume-slider]'
            )
          ) {
            return;
          }
          const onHandle = Boolean(
            mobileSheetHandle &&
            (e.target === mobileSheetHandle || mobileSheetHandle.contains?.(e.target))
          );
          if (!onHandle && mobileSheetPanel.scrollTop > 0) return;
          sheetDragOnHandle = onHandle;
          sheetDragPointerId = e.pointerId;
          sheetDragStartY = e.clientY;
          sheetDragDeltaY = 0;
        };
        const moveSheetDrag = (e) => {
          if (sheetDragPointerId !== e.pointerId) return;
          if (!sheetDragOnHandle && mobileSheetPanel.scrollTop > 0) {
            sheetDragPointerId = null;
            sheetDragDeltaY = 0;
            mobileSheetPanel.style.transform = "";
            return;
          }
          const dy = e.clientY - sheetDragStartY;
          if (dy > 0) {
            sheetDragDeltaY = dy;
            mobileSheetPanel.style.transform = `translateY(${dy}px)`;
          } else if (!sheetDragOnHandle && dy < -8) {
            sheetDragPointerId = null;
            sheetDragDeltaY = 0;
            mobileSheetPanel.style.transform = "";
          }
        };
        const endSheetDrag = (e) => {
          if (sheetDragPointerId !== e.pointerId) return;
          sheetDragPointerId = null;
          sheetDragOnHandle = false;
          if (sheetDragDeltaY >= SHEET_DISMISS_THRESHOLD_PX) {
            closeMobileSheet();
          } else {
            mobileSheetPanel.style.transform = "";
          }
          sheetDragDeltaY = 0;
        };
        mobileSheetPanel.addEventListener("pointerdown", startSheetDrag, { signal });
        mobileSheetPanel.addEventListener("pointermove", moveSheetDrag, { signal });
        mobileSheetPanel.addEventListener("pointerup", endSheetDrag, { signal });
        mobileSheetPanel.addEventListener("pointercancel", endSheetDrag, { signal });
      }
    }

    const handleViewportResize = () => {
      if (settingsOpen && !mobileSheetOpen) {
        const activeView = settingsList?.querySelector("[data-menu-view]:not([hidden])");
        positionSettingsMenu(activeView?.dataset?.menuView || "main");
      }
      if (mobileSheetOpen) {
        if (!isMobileViewport()) {
          closeMobileSheet();
        } else {
          syncMobileSheetHeight();
        }
      }
      if (captionsOpen && !mobileSheetOpen) {
        positionCaptionsMenu();
      }
      if (chaptersOpen) {
        if (isMobileViewport()) {
          closeChapters(false);
        } else {
          positionChaptersMenu();
        }
      }
      invalidateScrubberGeometry();
    };
    const handleViewportScroll = () => {
      if (mobileSheetOpen) {
        syncMobileSheetHeight();
      }
    };
    const scheduleViewportResize = window.helpers.createRafScheduler(handleViewportResize, {
      signal,
    });
    const runViewportScroll = window.helpers.createRafScheduler(handleViewportScroll, { signal });
    const scheduleViewportScroll = () => {
      if (!mobileSheetOpen) return;
      runViewportScroll();
    };
    if (typeof window.addEventListener === "function") {
      window.addEventListener("resize", scheduleViewportResize, { signal });
      window.addEventListener("orientationchange", scheduleViewportResize, { signal });
      window.addEventListener("scroll", scheduleViewportScroll, { passive: true, signal });
    }

    if (timeToggleBtns && timeToggleBtns.length > 0 && !isLive) {
      timeToggleBtns.forEach((btn) => {
        btn.addEventListener(
          "click",
          (e) => {
            e.stopPropagation();
            toggleTimeDisplayMode();
          },
          { signal }
        );
      });
    }

    function applyWheelVolume(e) {
      e.preventDefault();
      const step = Math.min(0.05, (Math.abs(e.deltaY) / 100) * 0.05) || 0.05;
      const delta = e.deltaY < 0 ? step : -step;
      const base = video.muted ? 0 : video.volume;
      setVolume(base + delta, true);
    }

    if (volumeGroup) {
      volumeGroup.addEventListener("wheel", applyWheelVolume, { passive: false, signal });
    }

    if (root) {
      root.addEventListener(
        "wheel",
        (e) => {
          if (!isFullscreen()) return;
          if (e.ctrlKey || e.deltaY === 0) return;
          if (Math.abs(e.deltaX) > Math.abs(e.deltaY)) return;
          if (e.target instanceof Element) {
            if (volumeGroup && volumeGroup.contains(e.target)) return;
            if (
              e.target.closest(
                "#quality-menu, #captions-menu, #chapters-menu, [data-player-drawer], [data-mobile-sheet], [data-shortcuts-modal], [data-player-context-menu]"
              )
            ) {
              return;
            }
          }
          applyWheelVolume(e);
        },
        { passive: false, signal }
      );
    }

    bindVolumeSlider(volumeSlider, {
      getPointerId: () => volumePointerId,
      setPointerId: (id) => {
        volumePointerId = id;
      },
      onDragStart: () => showControls(false),
      onDragEnd: () => scheduleIdle(),
      keyHud: true,
    });

    if (scrubber && !isLive) {
      const ResizeObserverCtor =
        typeof ResizeObserver === "function"
          ? ResizeObserver
          : typeof window !== "undefined" && typeof window.ResizeObserver === "function"
            ? window.ResizeObserver
            : null;
      if (ResizeObserverCtor) {
        scrubberResizeObserver = new ResizeObserverCtor((entries) => {
          for (let i = 0; i < entries.length; i++) {
            const entry = entries[i];
            if (entry.target === scrubber) {
              cachedScrubberRect = null;
            } else if (entry.target === scrubberTooltip) {
              const boxWidth =
                entry.borderBoxSize &&
                entry.borderBoxSize.length > 0 &&
                entry.borderBoxSize[0].inlineSize > 0
                  ? entry.borderBoxSize[0].inlineSize
                  : entry.contentRect && entry.contentRect.width > 0
                    ? entry.contentRect.width
                    : 0;
              if (boxWidth > 0) {
                cachedTooltipWidth = boxWidth;
                tooltipWidthDirty = false;
              } else {
                cachedTooltipWidth = 0;
                tooltipWidthDirty = true;
              }
            }
          }
        });
        scrubberResizeObserver.observe(scrubber);
        if (scrubberTooltip) {
          scrubberResizeObserver.observe(scrubberTooltip);
        }
      }

      const applyScrubberPointerMove = (clientX) => {
        const rect = getScrubberRect();
        const ratio = ratioFromRect(rect, clientX);
        updateScrubberTooltip(ratio, rect ? rect.width : 0);
        if (scrubPointerId === null) return;
        const dur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 0;
        pendingSeekTime = ratio * dur;
        updateScrubberVisual(pendingSeekTime, dur);
      };

      const scheduleScrubberPointerMove = (clientX) => {
        pendingPointerClientX = clientX;
        const raf = getRaf();
        if (!raf) {
          const x = pendingPointerClientX;
          pendingPointerClientX = null;
          applyScrubberPointerMove(x);
          return;
        }
        if (scrubRafId !== null) return;
        scrubRafId = raf(() => {
          scrubRafId = null;
          if (pendingPointerClientX === null) return;
          const x = pendingPointerClientX;
          pendingPointerClientX = null;
          applyScrubberPointerMove(x);
        });
      };

      scrubber.addEventListener(
        "pointerenter",
        (e) => {
          if (e.pointerType !== "mouse") return;
          const rect = refreshScrubberRect();
          const ratio = ratioFromRect(rect, e.clientX);
          updateScrubberTooltip(ratio, rect ? rect.width : 0);
          scrubber.setAttribute("data-pointing", "");
        },
        { signal }
      );

      scrubber.addEventListener(
        "pointerleave",
        () => {
          if (scrubPointerId === null) {
            cancelScrubberMoveFrame();
            scrubber.removeAttribute("data-pointing");
          }
        },
        { signal }
      );

      scrubber.addEventListener(
        "pointerdown",
        (e) => {
          e.stopPropagation();
          if (scrubPointerId !== null) return;
          cancelScrubberMoveFrame();
          const rect = refreshScrubberRect();
          const ratio = ratioFromRect(rect, e.clientX);
          const dur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 0;
          scrubPointerId = e.pointerId;
          pendingSeekTime = ratio * dur;
          updateScrubberTooltip(ratio, rect ? rect.width : 0);
          scrubber.setAttribute("data-dragging", "");
          scrubber.setAttribute("data-pointing", "");
          if (typeof scrubber.setPointerCapture === "function") {
            scrubber.setPointerCapture(e.pointerId);
          }
          updateScrubberVisual(pendingSeekTime, dur);
          showControls(false);
        },
        { signal }
      );

      scrubber.addEventListener(
        "pointermove",
        (e) => {
          if (scrubPointerId !== null && scrubPointerId !== e.pointerId) return;
          scheduleScrubberPointerMove(e.clientX);
        },
        { signal }
      );

      const finishScrub = (e, commit) => {
        if (scrubPointerId !== e.pointerId) return;
        const pendingX = pendingPointerClientX;
        cancelScrubberMoveFrame();
        if (commit && pendingX !== null) {
          applyScrubberPointerMove(pendingX);
        }
        scrubPointerId = null;
        scrubber.removeAttribute("data-dragging");
        if (e.pointerType !== "mouse") {
          scrubber.removeAttribute("data-pointing");
        }
        if (
          typeof scrubber.releasePointerCapture === "function" &&
          scrubber.hasPointerCapture?.(e.pointerId)
        ) {
          scrubber.releasePointerCapture(e.pointerId);
        }
        if (commit && pendingSeekTime !== null && Number.isFinite(pendingSeekTime)) {
          const target = pendingSeekTime;
          pendingSeekTime = null;
          video.currentTime = target;
        } else {
          pendingSeekTime = null;
          updateScrubberVisual(video.currentTime, video.duration);
        }
        scheduleIdle();
      };

      scrubber.addEventListener("pointerup", (e) => finishScrub(e, true), { signal });
      scrubber.addEventListener("pointercancel", (e) => finishScrub(e, false), { signal });
      scrubber.addEventListener(
        "keydown",
        (e) => {
          if (!canSeek()) return;
          if (e.key === "ArrowLeft") {
            e.preventDefault();
            seekBy(-5, true);
          } else if (e.key === "ArrowRight") {
            e.preventDefault();
            seekBy(5, true);
          }
        },
        { signal }
      );
    }

    if (liveBtn && isLive) {
      liveBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          if (video.buffered && video.buffered.length > 0) {
            const edge = video.buffered.end(video.buffered.length - 1);
            if (Number.isFinite(edge) && edge > 0) {
              video.currentTime = Math.max(0, edge - 0.5);
            }
          }
          if (video.paused) {
            video.play().catch(() => {});
          }
        },
        { signal }
      );
    }

    if (repeatBtn && repeatBtn !== loopBtn && !isLive) {
      repeatBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          toggleLoop(false);
        },
        { signal }
      );
    }

    if (speedBtn && !isLive) {
      const SPEED_CYCLE = [1, 1.25, 1.5, 2, 0.5, 0.75];
      speedBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          const cur = video.playbackRate || 1;
          const idx = SPEED_CYCLE.indexOf(cur);
          const next = SPEED_CYCLE[(idx + 1) % SPEED_CYCLE.length];
          setPlaybackRate(next, false);
        },
        { signal }
      );
    }

    if (captionsSelect) {
      captionsSelect.addEventListener(
        "change",
        () => {
          const selected = renderedSubtitles[captionsSelect.selectedIndex - 1] || null;
          selectSubtitleTrack(selected, true);
        },
        { signal }
      );
    }

    if (chaptersBtn && chaptersMenu) {
      chaptersBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          toggleChaptersMenu();
        },
        { signal }
      );
      if (chaptersCloseBtn) {
        chaptersCloseBtn.addEventListener(
          "click",
          (e) => {
            e.stopPropagation();
            closeChapters(true);
          },
          { signal }
        );
      }
      chaptersMenu.addEventListener(
        "keydown",
        (e) => {
          if (!chaptersOpen || e.altKey || e.ctrlKey || e.metaKey) return;
          if (e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            closeChapters(true);
            return;
          }
          const items = chaptersList
            ? Array.from(chaptersList.querySelectorAll("button[data-chapter-index]"))
            : [];
          handleRovingMenuKeydown(e, items, { scrollIntoView: true });
        },
        { signal }
      );
      document.addEventListener(
        "click",
        (e) => {
          if (!chaptersOpen) return;
          if (!chaptersBtn.contains(e.target) && !chaptersMenu.contains(e.target)) {
            closeChapters(false);
          }
        },
        { signal }
      );
    }

    if (captionsBtn && captionsMenu) {
      captionsBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          toggleCaptionsMenu();
        },
        { signal }
      );
      captionsMenu.addEventListener(
        "keydown",
        (e) => {
          if (!captionsOpen || e.altKey || e.ctrlKey || e.metaKey) return;
          handleRovingMenuKeydown(e, visibleMenuItemsIn(captionsList));
        },
        { signal }
      );
      document.addEventListener(
        "click",
        (e) => {
          if (!captionsOpen || mobileSheetOpen) return;
          if (!captionsBtn.contains(e.target) && !captionsMenu.contains(e.target)) {
            closeCaptions();
          }
        },
        { signal }
      );
    }

    if (typeof window.addEventListener === "function") {
      window.addEventListener(
        "storage",
        (e) => {
          if (dmSettingsApi.isStorageKey(e.key)) {
            const nextCfg = loadDanmakuSettings();
            syncDanmakuControls();
            if (window.dm) applyDanmakuPreferencesToInstance(window.dm, nextCfg, "storage");
            notifyDanmakuListeners("storage");
          }
        },
        { signal }
      );
    }

    if (settingsBtn && settingsMenu) {
      settingsBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          toggleSettings();
        },
        { signal }
      );
      settingsMenu.addEventListener(
        "keydown",
        (e) => {
          if (!settingsOpen || e.altKey || e.ctrlKey || e.metaKey) return;
          const activeView = settingsList?.querySelector("[data-menu-view]:not([hidden])");
          const isDanmakuView = activeView?.dataset?.menuView === "danmaku-settings";
          if (e.key === "Tab") {
            if (!isDanmakuView) closeSettings();
            return;
          }
          const targetTag = e.target?.tagName;
          const activeTag = document.activeElement?.tagName;
          if (
            isDanmakuView ||
            targetTag === "INPUT" ||
            targetTag === "TEXTAREA" ||
            targetTag === "SELECT" ||
            activeTag === "INPUT" ||
            activeTag === "TEXTAREA" ||
            activeTag === "SELECT"
          ) {
            return;
          }
          handleRovingMenuKeydown(e, visibleMenuItems());
        },
        { signal }
      );
      document.addEventListener(
        "click",
        (e) => {
          if (!settingsOpen || mobileSheetOpen) return;
          if (
            !settingsBtn.contains(e.target) &&
            !settingsMenu.contains(e.target) &&
            !(
              mobileSheet &&
              typeof mobileSheet.contains === "function" &&
              mobileSheet.contains(e.target)
            )
          ) {
            closeSettings();
          }
        },
        { signal }
      );
    }

    if (loopBtn && !isLive) {
      loopBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          toggleLoop(false);
        },
        { signal }
      );
    }

    if (drawerToggleBtn && drawer) {
      drawerToggleBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          toggleDrawer();
        },
        { signal }
      );
    }

    if (drawerCloseBtn && drawer) {
      drawerCloseBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          closeDrawer(true);
        },
        { signal }
      );
    }

    if (pipBtn) {
      pipBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          togglePip();
        },
        { signal }
      );
    }

    if (theaterBtn) {
      theaterBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          toggleTheater();
        },
        { signal }
      );
    }

    if (fullscreenBtn) {
      fullscreenBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          toggleFullscreen();
        },
        { signal }
      );
    }

    if (bottomBar) {
      bottomBar.addEventListener(
        "pointerenter",
        (e) => {
          if (e.pointerType !== "mouse") return;
          pointerInBar = true;
          showControls(false);
        },
        { signal }
      );
      bottomBar.addEventListener(
        "pointerleave",
        (e) => {
          if (e.pointerType !== "mouse") return;
          pointerInBar = false;
          scheduleIdle();
        },
        { signal }
      );
    }

    root.addEventListener(
      "focus",
      () => {
        if (typeof root.matches === "function" && root.matches(":focus-visible")) {
          showControls(false);
        }
      },
      { signal }
    );
    root.addEventListener(
      "focusout",
      (e) => {
        if (e.target === root) scheduleIdle();
      },
      { signal }
    );

    root.addEventListener(
      "pointermove",
      (e) => {
        if (e.pointerType !== "mouse") return;
        showControls(true);
      },
      { signal }
    );

    root.addEventListener(
      "pointerleave",
      (e) => {
        if (e.pointerType !== "mouse") return;
        pointerInBar = false;
        hideControls();
      },
      { signal }
    );

    if (shortcutsModal) {
      shortcutsModal.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          if (e.target === shortcutsModal) {
            closeShortcuts(true);
          }
        },
        { signal }
      );
    }

    if (shortcutsCloseBtn) {
      shortcutsCloseBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          closeShortcuts(true);
        },
        { signal }
      );
    }

    if (gestureLayer) {
      let cachedGestureRect = null;
      let pendingTouchX = null;
      let pendingTouchY = null;

      const hasOpenOverlay = () =>
        shortcutsOpen || settingsOpen || mobileSheetOpen || captionsOpen || chaptersOpen;

      const clearLongPress = () => {
        if (longPressTimer) {
          clearTimeout(longPressTimer);
          longPressTimer = null;
        }
      };

      const endLongPress = () => {
        clearLongPress();
        if (longPressActive) {
          longPressActive = false;
          video.playbackRate = preLongPressRate || 1;
          syncSpeedMenu();
          hidePersistentHud();
        }
      };

      const applyPendingTouchMove = () => {
        if (pendingTouchX === null || pendingTouchY === null || touchPointerId === null) return;
        const clientX = pendingTouchX;
        const clientY = pendingTouchY;
        pendingTouchX = null;
        pendingTouchY = null;

        if (screenLocked || longPressActive || !isFullscreen()) return;

        const dx = clientX - touchStartX;
        const dy = clientY - touchStartY;
        const dist = Math.hypot(dx, dy);
        const rect = cachedGestureRect || gestureLayer.getBoundingClientRect();

        if (!swipeMode && dist >= SWIPE_LOCK_THRESHOLD_PX) {
          if (Math.abs(dx) > Math.abs(dy) * 1.2) {
            if (canSeek()) {
              swipeMode = "seek";
              swipeStartTime = video.currentTime || 0;
              pendingSwipeSeekTime = swipeStartTime;
            }
          } else {
            const relX = rect.width ? (touchStartX - rect.left) / rect.width : 0.5;
            if (relX < 0.5) {
              swipeMode = "brightness";
              swipeStartBrightness = brightness;
            } else {
              swipeMode = "volume";
              swipeStartVol = video.muted ? 0 : clamp(video.volume, 0, 1);
            }
          }
        }

        if (swipeMode === "seek" && canSeek()) {
          const dur = video.duration;
          const span = Math.min(180, Math.max(30, dur * 0.5));
          const deltaSec = rect.width ? (dx / rect.width) * span : 0;
          pendingSwipeSeekTime = clamp(swipeStartTime + deltaSec, 0, dur);
          updateScrubberVisual(pendingSwipeSeekTime, dur);
          const diff = Math.round(pendingSwipeSeekTime - swipeStartTime);
          const sign = diff >= 0 ? "+" : "";
          showPersistentHud(
            diff < 0 ? "seekBack" : "seekForward",
            `${window.helpers.formatDuration(pendingSwipeSeekTime)} / ${window.helpers.formatDuration(dur)} (${sign}${diff}s)`
          );
        } else if (swipeMode === "brightness") {
          const height = rect.height || 300;
          const delta = (-dy / (height * 0.65)) * (MAX_BRIGHTNESS - MIN_BRIGHTNESS);
          const pct = setBrightness(swipeStartBrightness + delta);
          showPersistentHud("brightness", pct + "%");
        } else if (swipeMode === "volume") {
          const height = rect.height || 300;
          const delta = -dy / (height * 0.65);
          const nextVol = clamp(swipeStartVol + delta, 0, 1);
          setVolume(nextVol, false, { persist: false });
          const pct = Math.round((video.muted ? 0 : nextVol) * 100);
          showPersistentHud(pct === 0 ? "muted" : "volume", pct + "%");
        }
      };

      const scheduleTouchMove = window.helpers.createRafScheduler(applyPendingTouchMove, {
        signal,
      });
      dragCancelCallbacks.push(() => {
        scheduleTouchMove.cancel();
        pendingTouchX = null;
        pendingTouchY = null;
        cachedGestureRect = null;
      });

      const resetTouchGesture = (commitSeek) => {
        scheduleTouchMove.cancel();
        if (commitSeek && pendingTouchX !== null && pendingTouchY !== null) {
          applyPendingTouchMove();
        }
        pendingTouchX = null;
        pendingTouchY = null;
        cachedGestureRect = null;
        clearLongPress();
        if (longPressActive) {
          endLongPress();
        }
        if (swipeMode === "seek") {
          if (
            commitSeek &&
            pendingSwipeSeekTime !== null &&
            Number.isFinite(pendingSwipeSeekTime)
          ) {
            video.currentTime = pendingSwipeSeekTime;
            updateScrubberVisual(pendingSwipeSeekTime, video.duration);
          } else {
            updateScrubberVisual(video.currentTime, video.duration);
          }
          pendingSwipeSeekTime = null;
          hidePersistentHud();
        } else if (swipeMode === "brightness" || swipeMode === "volume") {
          if (swipeMode === "volume" && volumeStorageDirty) {
            persistVolumeState();
          }
          hidePersistentHud();
        }
        swipeMode = null;
        touchPointerId = null;
        touchMoved = false;
      };

      gestureLayer.addEventListener(
        "contextmenu",
        (e) => {
          if (touchPointerId !== null || longPressActive) {
            e.preventDefault();
            return;
          }
          if (!e.shiftKey && contextMenuEl) {
            e.preventDefault();
            e.stopPropagation();
            openContextMenu(e.clientX, e.clientY, null);
          }
        },
        { signal }
      );

      if (contextMenuEl) {
        contextMenuEl.addEventListener("click", (e) => e.stopPropagation(), { signal });
        contextMenuEl.addEventListener("pointerdown", (e) => e.stopPropagation(), { signal });
        contextMenuEl.addEventListener(
          "keydown",
          (e) => {
            if (!contextMenuOpen) return;
            const items = Array.from(contextMenuEl.querySelectorAll("button:not(:disabled)"));
            if (!items.length) return;
            const idx = items.indexOf(document.activeElement);
            if (e.key === "ArrowDown") {
              e.preventDefault();
              items[(idx + 1) % items.length].focus();
            } else if (e.key === "ArrowUp") {
              e.preventDefault();
              items[(idx - 1 + items.length) % items.length].focus();
            } else if (e.key === "Home") {
              e.preventDefault();
              items[0].focus();
            } else if (e.key === "End") {
              e.preventDefault();
              items[items.length - 1].focus();
            } else if (e.key === "Escape") {
              e.preventDefault();
              closeContextMenu(true);
            }
          },
          { signal }
        );
        document.addEventListener(
          "pointerdown",
          (e) => {
            if (contextMenuOpen && !contextMenuEl.contains(e.target)) {
              closeContextMenu(false);
            }
          },
          { signal }
        );
        window.addEventListener("blur", () => closeContextMenu(false), { signal });
        window.addEventListener("scroll", () => closeContextMenu(false), {
          passive: true,
          signal,
        });
      }

      gestureLayer.addEventListener(
        "pointerdown",
        (e) => {
          if (e.pointerType !== "touch") return;
          if (touchPointerId !== null) return;
          touchPointerId = e.pointerId;
          touchStartX = e.clientX;
          touchStartY = e.clientY;
          touchMoved = false;
          swipeMode = null;
          pendingSwipeSeekTime = null;
          scheduleTouchMove.cancel();
          pendingTouchX = null;
          pendingTouchY = null;
          cachedGestureRect = gestureLayer.getBoundingClientRect();

          if (screenLocked || hasOpenOverlay()) return;

          if (!isLive) {
            clearLongPress();
            longPressTimer = setTimeout(() => {
              longPressTimer = null;
              if (
                touchPointerId === null ||
                touchMoved ||
                swipeMode !== null ||
                screenLocked ||
                hasOpenOverlay()
              ) {
                return;
              }
              preLongPressRate = video.playbackRate || 1;
              longPressActive = true;
              video.playbackRate = 2;
              syncSpeedMenu();
              showPersistentHud("speed", "2x");
            }, LONG_PRESS_DELAY_MS);
          }
        },
        { signal }
      );

      gestureLayer.addEventListener(
        "pointermove",
        (e) => {
          if (e.pointerType !== "touch" || touchPointerId !== e.pointerId) return;
          const dx = e.clientX - touchStartX;
          const dy = e.clientY - touchStartY;
          const dist = Math.hypot(dx, dy);

          if (dist > TOUCH_MOVE_THRESHOLD_PX) {
            touchMoved = true;
            clearLongPress();
          }

          if (screenLocked || longPressActive || !isFullscreen()) return;

          pendingTouchX = e.clientX;
          pendingTouchY = e.clientY;
          scheduleTouchMove();
        },
        { signal }
      );

      gestureLayer.addEventListener(
        "pointercancel",
        (e) => {
          if (e.pointerType !== "touch" || touchPointerId !== e.pointerId) return;
          resetTouchGesture(false);
        },
        { signal }
      );

      gestureLayer.addEventListener(
        "pointerup",
        (e) => {
          if (shortcutsOpen) {
            if (e.pointerType === "touch") resetTouchGesture(false);
            closeShortcuts(true);
            return;
          }
          if (settingsOpen || mobileSheetOpen) {
            if (e.pointerType === "touch") resetTouchGesture(false);
            closeSettings();
            return;
          }
          if (captionsOpen) {
            if (e.pointerType === "touch") resetTouchGesture(false);
            closeCaptions();
            return;
          }
          if (chaptersOpen) {
            if (e.pointerType === "touch") resetTouchGesture(false);
            closeChapters(false);
            return;
          }
          if (e.pointerType === "touch") {
            const wasLongPress = longPressActive;
            const wasSwipe = swipeMode !== null;
            const hadMoved = touchMoved;
            resetTouchGesture(true);
            if (wasLongPress || wasSwipe || hadMoved) {
              return;
            }
            if (screenLocked) {
              showLockButtonBriefly();
              return;
            }
            const rect = gestureLayer.getBoundingClientRect();
            const relX = rect.width ? (e.clientX - rect.left) / rect.width : 0.5;
            const region = relX < 0.3 ? "left" : relX > 0.7 ? "right" : "center";
            const now = performance.now();
            if (now - lastTapAt <= TOUCH_DOUBLE_TAP_MS && lastTapRegion === region) {
              if (clickTimer) {
                clearTimeout(clickTimer);
                clickTimer = null;
              }
              lastTapAt = 0;
              lastTapRegion = null;
              if (region === "left" && !isLive) {
                seekBy(-10, true);
              } else if (region === "right" && !isLive) {
                seekBy(10, true);
              } else {
                togglePlay(true);
              }
              return;
            }
            lastTapAt = now;
            lastTapRegion = region;
            if (clickTimer) clearTimeout(clickTimer);
            clickTimer = setTimeout(() => {
              clickTimer = null;
              const visible = bottomBar && bottomBar.hasAttribute("data-visible");
              if (visible && !video.paused && !video.ended) {
                hideControls();
              } else {
                showControls(true);
              }
            }, TOUCH_DOUBLE_TAP_MS);
            return;
          }
          if (e.button !== 0) return;
          if (screenLocked) {
            showLockButtonBriefly();
            return;
          }
          if (clickTimer) {
            clearTimeout(clickTimer);
            clickTimer = null;
            if (!isAudio) toggleFullscreen();
            else togglePlay(false);
          } else {
            clickTimer = setTimeout(() => {
              clickTimer = null;
              togglePlay(false);
            }, MOUSE_CLICK_DELAY_MS);
          }
        },
        { signal }
      );
    }

    function createHelpDialog() {
      const overlay = document.createElement("div");
      overlay.setAttribute("data-shortcuts-dialog", "");
      overlay.setAttribute("role", "dialog");
      overlay.setAttribute("aria-modal", "true");
      overlay.setAttribute("aria-label", I18n.t("Keyboard shortcuts"));
      overlay.className = "absolute inset-0 z-40 flex items-center justify-center p-4";
      overlay.style.background = "rgba(0, 0, 0, 0.65)";

      const card = document.createElement("div");
      card.className =
        "w-full max-w-lg max-h-full overflow-y-auto rounded-2xl p-4 text-xs text-white shadow-2xl custom-scrollbar";
      card.style.background = "rgba(24, 24, 24, 0.96)";
      card.style.border = "1px solid rgba(255, 255, 255, 0.14)";

      const header = document.createElement("div");
      header.className = "flex items-center justify-between gap-2 pb-3 mb-3";
      header.style.borderBottom = "1px solid rgba(255, 255, 255, 0.12)";
      const title = document.createElement("span");
      title.className = "text-sm font-semibold text-white";
      title.textContent = I18n.t("Keyboard shortcuts");
      header.appendChild(title);

      const closeBtn = document.createElement("button");
      closeBtn.type = "button";
      closeBtn.setAttribute("data-shortcuts-close", "");
      closeBtn.setAttribute("aria-label", I18n.t("Close"));
      closeBtn.className =
        "inline-flex size-7 items-center justify-center rounded-lg text-white/75 hover:bg-white/12 hover:text-white transition-colors";
      closeBtn.textContent = "×";
      closeBtn.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          closeShortcuts(true);
        },
        { signal }
      );
      header.appendChild(closeBtn);
      card.appendChild(header);

      const shortcuts = [
        ["Space / K", I18n.t("Play / Pause")],
        ["← / →", I18n.t("Seek ±5s")],
        ["J / L", I18n.t("Seek ±10s")],
        ["Shift+L", I18n.t("Loop")],
        [", / .", I18n.t("Frame step (paused)")],
        ["Home / End", I18n.t("Start / End")],
        ["0 – 9", I18n.t("Jump to 0% – 90%")],
        ["< / >", I18n.t("Playback speed")],
        ["↑ / ↓", I18n.t("Volume (focused)")],
        ["M", I18n.t("Mute / Unmute")],
        ["F / T / I", I18n.t("Fullscreen / Theater / PiP")],
        ["C / D", I18n.t("Captions / Danmaku")],
        ["Shift+N / P", I18n.t("Next / Previous")],
        ["?", I18n.t("Toggle shortcuts")],
      ];

      const list = document.createElement("div");
      list.className = "grid grid-cols-1 sm:grid-cols-2";
      list.style.columnGap = "1.5rem";
      list.style.rowGap = "0.5rem";
      for (const [keys, label] of shortcuts) {
        const row = document.createElement("div");
        row.className = "flex items-center justify-between gap-3";
        const desc = document.createElement("span");
        desc.className = "text-white/75 truncate";
        desc.textContent = label;
        const kbd = document.createElement("kbd");
        kbd.className =
          "shrink-0 rounded px-1.5 py-0.5 font-mono text-[11px] font-medium text-white";
        kbd.style.background = "rgba(255, 255, 255, 0.14)";
        kbd.textContent = keys;
        row.appendChild(desc);
        row.appendChild(kbd);
        list.appendChild(row);
      }
      card.appendChild(list);
      overlay.appendChild(card);

      overlay.addEventListener(
        "click",
        (e) => {
          e.stopPropagation();
          if (e.target === overlay) closeShortcuts(true);
        },
        { signal }
      );
      overlay.addEventListener(
        "pointerup",
        (e) => {
          e.stopPropagation();
        },
        { signal }
      );

      return overlay;
    }

    document.addEventListener(
      "keydown",
      (e) => {
        if (upNextOpen && e.key === "Escape") {
          e.preventDefault();
          const cb = upNextCallbacks;
          hideUpNext();
          if (window.helpers && typeof window.helpers.announce === "function") {
            window.helpers.announce(I18n.t("Autoplay canceled"), "polite");
          }
          if (cb && typeof cb.onCancel === "function") cb.onCancel();
          return;
        }
        if (shortcutsOpen) {
          if (e.key === "Escape" || (e.key === "?" && !e.altKey && !e.ctrlKey && !e.metaKey)) {
            e.preventDefault();
            closeShortcuts(true);
          }
          return;
        }
        if (drawerOpen) {
          if (e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            closeDrawer(true);
            return;
          }
          if (e.key === "Tab") {
            const focusables = getDrawerFocusables();
            if (focusables.length > 0) {
              const first = focusables[0];
              const last = focusables[focusables.length - 1];
              const active = document.activeElement;
              if (e.shiftKey) {
                if (active === first || !drawer.contains(active)) {
                  e.preventDefault();
                  last.focus();
                }
              } else if (active === last || !drawer.contains(active)) {
                e.preventDefault();
                first.focus();
              }
            }
            return;
          }
        }
        if (e.key === "Escape" && !e.defaultPrevented && contextMenuOpen) {
          e.preventDefault();
          closeContextMenu(true);
          return;
        }
        if (e.key === "Escape" && !e.defaultPrevented && (settingsOpen || mobileSheetOpen)) {
          e.preventDefault();
          closeSettings();
          return;
        }
        if (e.key === "Escape" && !e.defaultPrevented && captionsOpen) {
          e.preventDefault();
          closeCaptions();
          return;
        }
        if (e.key === "Escape" && !e.defaultPrevented && chaptersOpen) {
          e.preventDefault();
          closeChapters(true);
          return;
        }
        if (e.key === "Escape" && !e.defaultPrevented && cssFullscreen) {
          e.preventDefault();
          exitCssFullscreen();
          return;
        }
        if (
          e.key === "?" &&
          !e.defaultPrevented &&
          !e.altKey &&
          !e.ctrlKey &&
          !e.metaKey &&
          !(
            e.target instanceof Element &&
            e.target.closest(
              "input, textarea, select, [contenteditable=''], [contenteditable='true']"
            )
          )
        ) {
          e.preventDefault();
          toggleShortcuts();
          return;
        }
        if (e.key === "Tab" && e.target === root) showControls(false);
        if (blocksPlayerShortcut(e)) return;
        const key = e.key;
        const inPlayerOrFullscreen =
          (e.target instanceof Element && root.contains(e.target)) || isFullscreen();
        if (key === " " || key === "k" || key === "K") {
          e.preventDefault();
          togglePlay(true);
        } else if (key === "<" || (e.shiftKey && key === ",")) {
          if (stepPlaybackSpeed(-1)) e.preventDefault();
        } else if (key === ">" || (e.shiftKey && key === ".")) {
          if (stepPlaybackSpeed(1)) e.preventDefault();
        } else if (key === "," && !e.shiftKey) {
          if (stepFrame(-1)) e.preventDefault();
        } else if (key === "." && !e.shiftKey) {
          if (stepFrame(1)) e.preventDefault();
        } else if (key === "[" || (e.shiftKey && (key === "P" || key === "p"))) {
          if (navigatePlaylist(-1)) e.preventDefault();
        } else if (key === "]" || (e.shiftKey && (key === "N" || key === "n"))) {
          if (navigatePlaylist(1)) e.preventDefault();
        } else if (e.shiftKey && key === "ArrowLeft") {
          if (jumpChapter(-1)) e.preventDefault();
        } else if (e.shiftKey && key === "ArrowRight") {
          if (jumpChapter(1)) e.preventDefault();
        } else if (key === "ArrowLeft") {
          if (!canSeek()) return;
          e.preventDefault();
          seekBy(-5, true);
        } else if (key === "ArrowRight") {
          if (!canSeek()) return;
          e.preventDefault();
          seekBy(5, true);
        } else if (key === "j" || key === "J") {
          if (!canSeek()) return;
          e.preventDefault();
          seekBy(-10, true);
        } else if ((key === "l" || key === "L") && e.shiftKey) {
          if (isLive) return;
          e.preventDefault();
          toggleLoop(true);
        } else if (key === "l" || key === "L") {
          if (!canSeek()) return;
          e.preventDefault();
          seekBy(10, true);
        } else if (key === "ArrowUp") {
          if (!inPlayerOrFullscreen) return;
          e.preventDefault();
          setVolume((video.muted ? 0 : video.volume) + 0.05, true);
        } else if (key === "ArrowDown") {
          if (!inPlayerOrFullscreen) return;
          e.preventDefault();
          setVolume((video.muted ? 0 : video.volume) - 0.05, true);
        } else if (key === "m" || key === "M") {
          e.preventDefault();
          toggleMute(true);
        } else if (key === "Home") {
          if (!inPlayerOrFullscreen || !canSeek()) return;
          e.preventDefault();
          video.currentTime = 0;
          updateScrubberVisual(0, video.duration);
          showControls(true);
        } else if (key === "End") {
          if (!inPlayerOrFullscreen || !canSeek()) return;
          e.preventDefault();
          const target = clamp(video.duration, 0, video.duration);
          video.currentTime = target;
          updateScrubberVisual(target, video.duration);
          showControls(true);
        } else if ((key === "f" || key === "F") && !isAudio) {
          const fullscreen =
            document.fullscreenElement === root || document.webkitFullscreenElement === root;
          if (
            fullscreen
              ? !(document.exitFullscreen || document.webkitExitFullscreen)
              : !(
                  root.requestFullscreen ||
                  root.webkitRequestFullscreen ||
                  video.webkitEnterFullscreen
                )
          )
            return;
          e.preventDefault();
          toggleFullscreen();
        } else if ((key === "t" || key === "T") && !isAudio) {
          if (!document.getElementById("video-layout") || !isTheaterViewport()) return;
          e.preventDefault();
          toggleTheater();
        } else if ((key === "i" || key === "I") && !isAudio) {
          if (
            !document.pictureInPictureEnabled ||
            (document.pictureInPictureElement === video
              ? typeof document.exitPictureInPicture !== "function"
              : video.disablePictureInPicture ||
                typeof video.requestPictureInPicture !== "function")
          )
            return;
          e.preventDefault();
          togglePip();
        } else if (key === "c" || key === "C") {
          if (!isLive && renderedSubtitles.length) {
            e.preventDefault();
            toggleCaptions();
          }
        } else if ((key === "d" || key === "D") && !isAudio) {
          if (typeof window.toggleDanmaku === "function") {
            e.preventDefault();
            window.toggleDanmaku();
            showHud("danmaku", window.dm_status ? I18n.t("On") : I18n.t("Off"));
          }
        } else if (key >= "0" && key <= "9") {
          if (canSeek()) {
            e.preventDefault();
            const target = (Number(key) / 10) * video.duration;
            video.currentTime = target;
            updateScrubberVisual(target, video.duration);
            showControls(true);
          }
        }
      },
      { signal }
    );

    function reportProgress(force, completed) {
      if (isLive || typeof opts?.onSaveProgress !== "function") return;
      const now = Date.now();
      if (!force && now - lastProgressSaveAt < PROGRESS_SAVE_INTERVAL_MS) return;
      lastProgressSaveAt = now;
      opts.onSaveProgress(Boolean(completed));
    }

    function hideResumeToast() {
      if (resumeToastTimer) {
        clearTimeout(resumeToastTimer);
        resumeToastTimer = null;
      }
      if (resumeToastEl) {
        resumeToastEl.remove();
        resumeToastEl = null;
      }
    }

    function showResumeToast(positionSeconds, onRestart) {
      if (isLive || !root || !Number.isFinite(positionSeconds) || positionSeconds <= 0) return;
      hideResumeToast();
      const toast = document.createElement("div");
      toast.setAttribute("data-resume-toast", "1");
      toast.setAttribute("role", "status");
      toast.setAttribute("aria-live", "polite");
      toast.className =
        "absolute left-3 bottom-16 z-35 inline-flex items-center gap-2.5 rounded-full bg-black/80 backdrop-blur-md px-3.5 py-2 text-xs font-medium text-white shadow-lg border border-white/10";
      const labelSpan = document.createElement("span");
      labelSpan.className = "tabular-nums";
      labelSpan.textContent = I18n.t("Resumed at %(time)s", {
        time: window.helpers.formatDuration(positionSeconds),
      });
      toast.appendChild(labelSpan);

      if (typeof onRestart === "function") {
        const restartBtn = document.createElement("button");
        restartBtn.type = "button";
        restartBtn.setAttribute("data-resume-restart", "1");
        restartBtn.className =
          "text-[var(--player-primary,#ff97b5)] hover:underline font-semibold cursor-pointer";
        restartBtn.textContent = I18n.t("Start over");
        restartBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          hideResumeToast();
          onRestart();
        });
        toast.appendChild(restartBtn);
      }

      root.appendChild(toast);
      resumeToastEl = toast;
      resumeToastTimer = setTimeout(hideResumeToast, RESUME_TOAST_DURATION_MS);
    }

    video.addEventListener("play", syncPlayState, { signal });
    video.addEventListener(
      "pause",
      () => {
        clearStallTimer();
        setSpinnerVisible(false);
        syncPlayState();
        reportProgress(true, false);
      },
      { signal }
    );
    video.addEventListener(
      "ended",
      () => {
        syncPlayState();
        reportProgress(true, true);
      },
      { signal }
    );
    video.addEventListener("volumechange", syncVolumeState, { signal });
    video.addEventListener("ratechange", syncSpeedMenu, { signal });
    video.addEventListener(
      "loadedmetadata",
      () => {
        updateScrubberVisual(video.currentTime, video.duration);
        syncBufferBar();
        if (!restoreSavedCaptions()) {
          enforceSingleSubtitle();
        }
        renderChapterMarkers();
        syncActiveChapter(video.currentTime, false);
      },
      { signal }
    );
    video.addEventListener(
      "durationchange",
      () => {
        if (scrubPointerId === null) updateScrubberVisual(video.currentTime, video.duration);
        syncBufferBar();
        renderChapterMarkers();
        syncActiveChapter(video.currentTime, false);
      },
      { signal }
    );
    video.addEventListener(
      "timeupdate",
      () => {
        const cur = video.currentTime;
        if (areControlsVisible()) {
          if (scrubPointerId === null) {
            updateScrubberVisual(cur, video.duration);
          }
          if (lastBufferedEnd < 0 || cur < lastBufferedStart || cur > lastBufferedEnd) {
            syncBufferBar();
          }
        }
        syncActiveChapter(cur, false);
        syncActiveTranscriptCue(cur);
        syncDanmakuListFollow(cur);
        reportProgress(false, false);
      },
      { signal }
    );
    video.addEventListener(
      "seeked",
      () => {
        syncActiveChapter(video.currentTime, false);
        syncActiveTranscriptCue(video.currentTime);
        if (areControlsVisible()) {
          syncBufferBar();
        }
      },
      { signal }
    );
    video.addEventListener(
      "progress",
      () => {
        if (areControlsVisible()) {
          syncBufferBar();
        }
      },
      { signal }
    );
    video.addEventListener(
      "loadstart",
      () => {
        clearStallTimer();
        if (!hasPlayedOnce) setSpinnerVisible(true);
      },
      { signal }
    );
    video.addEventListener(
      "waiting",
      () => {
        clearStallTimer();
        if (video.paused) return;
        if (!hasPlayedOnce) {
          setSpinnerVisible(true);
        } else {
          stallTimer = setTimeout(() => {
            stallTimer = null;
            setSpinnerVisible(true);
          }, STALL_DELAY_MS);
        }
      },
      { signal }
    );
    const clearLoading = () => {
      hasPlayedOnce = true;
      clearStallTimer();
      setSpinnerVisible(false);
    };
    video.addEventListener("playing", clearLoading, { signal });
    video.addEventListener(
      "canplay",
      () => {
        clearStallTimer();
        setSpinnerVisible(false);
      },
      { signal }
    );
    video.addEventListener(
      "error",
      () => {
        clearStallTimer();
        setSpinnerVisible(false);
      },
      { signal }
    );

    if (video.textTracks && typeof video.textTracks.addEventListener === "function") {
      video.textTracks.addEventListener("change", () => enforceSingleSubtitle(), { signal });
      video.textTracks.addEventListener("addtrack", () => enforceSingleSubtitle(), { signal });
    }
    renderedSubtitles.forEach((track) => {
      if (track && typeof track.addEventListener === "function") {
        track.addEventListener("cuechange", renderCaptionStage, { signal });
      }
    });

    document.addEventListener("fullscreenchange", syncFullscreenState, { signal });
    document.addEventListener("webkitfullscreenchange", syncFullscreenState, { signal });
    video.addEventListener(
      "enterpictureinpicture",
      () => {
        inPipCaptionHandoff = true;
        applySubtitleTracks(primaryCaptionTrack, secondaryCaptionTrack);
        syncPipState();
      },
      { signal }
    );
    video.addEventListener(
      "leavepictureinpicture",
      () => {
        inPipCaptionHandoff = false;
        applySubtitleTracks(primaryCaptionTrack, secondaryCaptionTrack);
        syncPipState();
      },
      { signal }
    );

    applyCaptionStyle(captionStyle);
    buildCaptionsMenu();
    initTranscriptUI();
    initDanmakuListUI();
    syncPlayState();
    syncVolumeState();
    syncLoopState();
    syncFullscreenState();
    syncPipState();
    if (!restoreSavedCaptions()) {
      syncCaptionsState();
    }
    syncSpeedMenu();
    syncLoopState();
    ensureDefaultSettingsMenu();
    syncDanmakuSettingsPanels();
    setDanmakuActive(
      typeof window.dm_status === "boolean"
        ? window.dm_status
        : storageGet(DANMAKU_STORAGE_KEY) === "0"
          ? false
          : getDanmakuSettings().enabled
    );
    if (!isLive) {
      updateScrubberVisual(video.currentTime, video.duration);
      syncBufferBar();
    }

    return {
      destroy() {
        cancelScrubberMoveFrame();
        for (let i = 0; i < dragCancelCallbacks.length; i++) {
          dragCancelCallbacks[i]();
        }
        if (volumeStorageDirty) {
          persistVolumeState();
        }
        lastHudIconName = null;
        if (scrubberResizeObserver) {
          scrubberResizeObserver.disconnect();
          scrubberResizeObserver = null;
        }
        cachedScrubberRect = null;
        cachedTooltipWidth = 0;
        tooltipWidthDirty = true;
        lastTooltipRich = null;
        lastTooltipChapterTitle = null;
        lastPreviewFrame = null;
        lastScrubberPct = null;
        lastScrubberCurSec = null;
        lastScrubberDurSec = null;
        lastScrubberCurStr = null;
        lastScrubberTotalStr = null;
        lastScrubberRightStr = null;
        lastScrubberAriaValueText = null;
        lastScrubberShowRemaining = null;
        lastBufferLeft = null;
        lastBufferWidth = null;
        lastBufferedStart = -1;
        lastBufferedEnd = -1;
        if (drawerOpen) closeDrawer(false);
        restoreDrawerContent();
        ac.abort();
        if (idleTimer) clearTimeout(idleTimer);
        if (stallTimer) clearTimeout(stallTimer);
        if (hudTimer) clearTimeout(hudTimer);
        if (clickTimer) clearTimeout(clickTimer);
        hideResumeToast();
        hideUpNext();
        if (helpDialog) {
          if (typeof helpDialog.remove === "function") {
            helpDialog.remove();
          } else if (
            helpDialog.parentNode &&
            typeof helpDialog.parentNode.removeChild === "function"
          ) {
            helpDialog.parentNode.removeChild(helpDialog);
          }
          helpDialog = null;
        }
        if (shortcutsOpen) closeShortcuts(false);
        shortcutsOpen = false;
        closeStats();
        closeContextMenu(false);
        clearSleepTimer();
        if (boostGainNode) {
          boostGainNode.gain.value = 1;
        }
        if (boostAudioCtx && typeof boostAudioCtx.suspend === "function") {
          boostAudioCtx.suspend().catch?.(() => {});
        }
        if (chaptersOpen) closeChapters(false);
        chaptersOpen = false;
        if (lockHideTimer) clearTimeout(lockHideTimer);
        if (longPressTimer) clearTimeout(longPressTimer);
        if (longPressActive) {
          longPressActive = false;
          video.playbackRate = preLongPressRate || 1;
        }
        if (cssFullscreen) {
          exitCssFullscreen();
        }
        idleTimer = null;
        stallTimer = null;
        hudTimer = null;
        clickTimer = null;
        lockHideTimer = null;
        longPressTimer = null;
      },
      openSettings,
      closeSettings,
      openChapters,
      closeChapters,
      toggleChaptersMenu,
      syncDanmakuControls,
      syncDanmakuOpacityControls,
      setLoop,
      setTimelineData,
      setDanmakuData,
      setDanmakuActive,
      setDanmakuEnabled,
      showResumeToast,
      showUpNext,
      setupVodMenu,
      setVideoCodecs,
      syncVideoCodec,
      setVideoTracks,
      setAudioTracks,
      syncAudioTrack,
      syncVideoQuality,
      setupLiveMenu,
      syncLiveQuality,
      setStatsProvider,
      consumeSleepTimerEnd,
      setSleepTimer,
      setVolumeBoost,
      applyCaptionOffset,
      selectSecondarySubtitleTrack,
    };
  }

  window.MikuPlayerUI = {
    mount(rootEl, videoEl, opts) {
      if (activeInstance) {
        activeInstance.destroy();
        activeInstance = null;
      }
      if (!rootEl || !videoEl) return null;
      activeInstance = createController(rootEl, videoEl, opts);
      return activeInstance;
    },
    destroy() {
      if (activeInstance) {
        activeInstance.destroy();
        activeInstance = null;
      }
    },
    openSettings() {
      activeInstance?.openSettings();
    },
    closeSettings() {
      activeInstance?.closeSettings();
    },
    setTimelineData(data) {
      activeInstance?.setTimelineData(data);
    },
    setDanmakuData(comments, histogram) {
      activeInstance?.setDanmakuData?.(comments, histogram);
    },
    getDanmakuSettings,
    getDanmakuPrefs,
    updateDanmakuSettings,
    getDanmakuSpeedPx,
    shouldShowDanmakuComment,
    shouldShowDanmaku(comment) {
      return shouldShowDanmakuComment(comment, getDanmakuSettings());
    },
    applyDanmakuPreferences(dm, settings, reason) {
      return applyDanmakuPreferencesToInstance(dm, settings, reason);
    },
    onDanmakuSettingsChange(fn) {
      if (typeof fn !== "function") return () => {};
      danmakuListeners.add(fn);
      return () => danmakuListeners.delete(fn);
    },
    setDanmakuActive(enabled) {
      activeInstance?.setDanmakuActive(enabled);
    },
    setDanmakuEnabled(enabled, applyToEngine) {
      if (activeInstance) {
        activeInstance.setDanmakuEnabled(enabled, applyToEngine);
      } else {
        const next = Boolean(enabled);
        window.dm_status = next;
        storageSet(DANMAKU_STORAGE_KEY, next ? "1" : "0");
        updateDanmakuSettings({ enabled: next }, "enabled");
      }
    },
    setLoop(enabled, withHud) {
      activeInstance?.setLoop(enabled, withHud);
    },
    showResumeToast(positionSeconds, onRestart) {
      activeInstance?.showResumeToast(positionSeconds, onRestart);
    },
    showUpNext(target, callbacks) {
      return Boolean(activeInstance?.showUpNext(target, callbacks));
    },
    setupVodMenu(options) {
      activeInstance?.setupVodMenu(options);
    },
    setVideoCodecs(codecs, currentId, onSelectCodec) {
      activeInstance?.setVideoCodecs(codecs, currentId, onSelectCodec);
    },
    syncVideoCodec(currentId) {
      activeInstance?.syncVideoCodec(currentId);
    },
    setVideoTracks(tracks, currentId, onSelectVideo) {
      activeInstance?.setVideoTracks(tracks, currentId, onSelectVideo);
    },
    setAudioTracks(tracks, currentId, onSelectAudio) {
      activeInstance?.setAudioTracks(tracks, currentId, onSelectAudio);
    },
    syncAudioTrack(currentId) {
      activeInstance?.syncAudioTrack(currentId);
    },
    syncVideoQuality(qn, labelText, repId) {
      activeInstance?.syncVideoQuality(qn, labelText, repId);
    },
    setupLiveMenu(options) {
      activeInstance?.setupLiveMenu(options);
    },
    syncLiveQuality(labelText) {
      activeInstance?.syncLiveQuality(labelText);
    },
    setStatsProvider(fn) {
      statsProvider = typeof fn === "function" ? fn : null;
      activeInstance?.setStatsProvider(statsProvider);
    },
    applyDanmakuScale(dm) {
      return applyDanmakuScaleToInstance(dm);
    },
    consumeSleepTimerEnd() {
      return Boolean(activeInstance?.consumeSleepTimerEnd?.());
    },
    setSleepTimer(mode, withHud) {
      activeInstance?.setSleepTimer?.(mode, withHud);
    },
    setVolumeBoost(level, withHud) {
      return Boolean(activeInstance?.setVolumeBoost?.(level, withHud));
    },
  };

  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-playlist-tabs]").forEach((root) => {
      const tabs = Array.from(root.querySelectorAll("[data-playlist-tab]"));
      const panels = Array.from(root.querySelectorAll("[data-playlist-panel]"));
      const activeClasses = ["bg-surface", "text-primary", "shadow-xs"];
      const inactiveClasses = ["text-on-surface-variant", "hover:text-primary"];

      const activate = (target) => {
        tabs.forEach((btn) => {
          const isActive = btn.dataset.playlistTab === target;
          btn.setAttribute("aria-selected", isActive ? "true" : "false");
          btn.tabIndex = isActive ? 0 : -1;
          activeClasses.forEach((cls) => btn.classList.toggle(cls, isActive));
          inactiveClasses.forEach((cls) => btn.classList.toggle(cls, !isActive));
        });
        panels.forEach((panel) => {
          panel.classList.toggle("hidden", panel.dataset.playlistPanel !== target);
        });
      };

      tabs.forEach((btn, idx) => {
        btn.addEventListener("click", () => activate(btn.dataset.playlistTab));
        btn.addEventListener("keydown", (e) => {
          if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
          e.preventDefault();
          const step = e.key === "ArrowRight" ? 1 : -1;
          const next = tabs[(idx + step + tabs.length) % tabs.length];
          if (!next) return;
          next.focus();
          activate(next.dataset.playlistTab);
        });
      });
    });

    document.querySelectorAll("[data-description-toggle]").forEach((btn) => {
      const targetId = btn.getAttribute("aria-controls");
      const desc = targetId ? document.getElementById(targetId) : null;
      if (!desc) return;

      const labelEl = btn.querySelector(
        "[data-description-toggle-label], [data-desc-toggle-label]"
      );
      const iconEl = btn.querySelector("[data-description-toggle-icon], [data-desc-chevron]");
      let expanded = btn.getAttribute("aria-expanded") === "true";

      let lastShouldShow = null;

      const syncVisibility = () => {
        const shouldShow = expanded || desc.scrollHeight > desc.clientHeight + 1;
        if (shouldShow === lastShouldShow) return;
        lastShouldShow = shouldShow;
        btn.classList.toggle("hidden", !shouldShow);
        btn.classList.toggle("inline-flex", shouldShow);
      };

      const applyState = () => {
        desc.classList.toggle("max-h-40", !expanded);
        desc.classList.toggle("max-h-36", !expanded);
        desc.classList.toggle("overflow-hidden", !expanded);
        desc.classList.toggle("max-h-[50vh]", expanded);
        desc.classList.toggle("overflow-y-auto", expanded);
        btn.setAttribute("aria-expanded", expanded ? "true" : "false");
        if (labelEl) {
          labelEl.textContent = expanded
            ? btn.dataset.labelLess || I18n.t("Show less")
            : btn.dataset.labelMore || I18n.t("Show more");
        }
        if (iconEl) {
          iconEl.classList.toggle("rotate-180", expanded);
        }
        syncVisibility();
      };

      btn.addEventListener("click", () => {
        expanded = !expanded;
        applyState();
      });

      applyState();
      if (typeof ResizeObserver === "function") {
        const descRo = new ResizeObserver(syncVisibility);
        descRo.observe(desc);
      } else {
        window.addEventListener("resize", window.helpers.createRafScheduler(syncVisibility));
      }
      window.addEventListener("load", syncVisibility);
    });

    document.querySelectorAll("[data-desc-toggle]").forEach((btn) => {
      if (typeof btn.hasAttribute === "function" && btn.hasAttribute("data-description-toggle")) {
        return;
      }
      btn.addEventListener("click", () => {
        const targetId = btn.getAttribute("aria-controls");
        const content = targetId ? document.getElementById(targetId) : null;
        if (!content) return;
        const expanded = btn.getAttribute("aria-expanded") === "true";
        const next = !expanded;
        btn.setAttribute("aria-expanded", next ? "true" : "false");
        content.classList.toggle("max-h-36", !next);
        content.classList.toggle("overflow-hidden", !next);
        content.classList.toggle("max-h-[50vh]", next);
        content.classList.toggle("overflow-y-auto", next);
        const labelEl = btn.querySelector("[data-desc-toggle-label]");
        if (labelEl) {
          labelEl.textContent = next
            ? btn.dataset.labelLess || I18n.t("Show less")
            : btn.dataset.labelMore || I18n.t("Show more");
        }
        const chevron = btn.querySelector("[data-desc-chevron]");
        if (chevron) chevron.classList.toggle("rotate-180", next);
      });
    });

    const shareBtn = document.getElementById("share-btn");
    if (shareBtn && shareBtn.dataset.shareScriptSrc) {
      let shareLoadPromise = null;
      shareBtn.addEventListener("click", () => {
        if (shareBtn.dataset.shareInit === "1") return;
        const src = shareBtn.dataset.shareScriptSrc;
        if (!src || !window.helpers || typeof window.helpers.loadScript !== "function") return;
        if (shareLoadPromise) return;
        shareLoadPromise = window.helpers
          .loadScript("miku-share", src, {
            defer: true,
            isReady: () =>
              Boolean(window.MikuShare && typeof window.MikuShare.initShareModal === "function"),
            getResult: () => window.MikuShare,
          })
          .then((shareApi) => {
            shareLoadPromise = null;
            if (!shareApi || typeof shareApi.initShareModal !== "function") return;
            const modal = shareApi.initShareModal();
            if (modal && typeof modal.open === "function") {
              modal.open(shareBtn);
            }
          })
          .catch(() => {
            shareLoadPromise = null;
          });
      });
    }
  });
})();

/* @license-end */
