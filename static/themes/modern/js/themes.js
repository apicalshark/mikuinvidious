/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

"use strict";

function getCookie(name) {
  let value = "; " + document.cookie;
  let parts = value.split("; " + name + "=");
  if (parts.length === 2) return parts.pop().split(";").shift();
}

var toggle_theme = document.getElementById("toggle_theme");
var toggle_theme_mobile = document.getElementById("toggle_theme_mobile");

var STORAGE_KEY_THEME = "dark_mode";
var THEME_DARK = "dark";
var THEME_LIGHT = "light";

function decodeStoredTheme(raw) {
  if (typeof raw !== "string" || !raw) return null;
  let val = raw.trim();
  try {
    val = decodeURIComponent(val);
    const parsed = JSON.parse(val);
    if (typeof parsed === "string") val = parsed;
  } catch {
    /* ignore */
  }
  if (val.length > 1 && val.charAt(0) === '"' && val.charAt(val.length - 1) === '"') {
    val = val.slice(1, -1);
  }
  return val === THEME_DARK || val === THEME_LIGHT ? val : null;
}

function expireLegacyThemeCookie() {
  try {
    const secureFlag =
      typeof location !== "undefined" && location.protocol === "https:" ? "; Secure" : "";
    document.cookie = STORAGE_KEY_THEME + "=; path=/; max-age=0; SameSite=Lax" + secureFlag;
  } catch {
    /* ignore */
  }
}

function resolveSystemTheme() {
  try {
    if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
      return window.matchMedia("(prefers-color-scheme: dark)").matches ? THEME_DARK : THEME_LIGHT;
    }
  } catch {
    /* ignore */
  }
  return THEME_LIGHT;
}

function readThemePreference() {
  let stored = null;
  try {
    stored = decodeStoredTheme(localStorage.getItem(STORAGE_KEY_THEME));
  } catch {
    /* ignore */
  }
  const legacyRaw = getCookie(STORAGE_KEY_THEME);
  if (stored) {
    if (legacyRaw !== undefined) {
      expireLegacyThemeCookie();
    }
    return stored;
  }
  const legacyTheme = decodeStoredTheme(legacyRaw);
  if (legacyTheme) {
    try {
      localStorage.setItem(STORAGE_KEY_THEME, legacyTheme);
    } catch {
      /* ignore */
    }
    expireLegacyThemeCookie();
    return legacyTheme;
  }
  if (legacyRaw !== undefined) {
    expireLegacyThemeCookie();
  }
  return null;
}

function writeThemePreference(theme) {
  if (theme !== THEME_DARK && theme !== THEME_LIGHT) return;
  try {
    localStorage.setItem(STORAGE_KEY_THEME, theme);
  } catch {
    /* ignore */
  }
  if (getCookie(STORAGE_KEY_THEME) !== undefined) {
    expireLegacyThemeCookie();
  }
}

function clearThemePreference() {
  try {
    localStorage.removeItem(STORAGE_KEY_THEME);
  } catch {
    /* ignore */
  }
  expireLegacyThemeCookie();
}

var syncThemeModeRadios = function () {};

function handleThemeToggle(e) {
  if (e) e.preventDefault();
  const isDarkTheme = document.documentElement.classList.contains("dark");
  const newTheme = isDarkTheme ? THEME_LIGHT : THEME_DARK;
  setTheme(newTheme);
  writeThemePreference(newTheme);
  syncThemeModeRadios();
}

if (toggle_theme) toggle_theme.addEventListener("click", handleThemeToggle);
if (toggle_theme_mobile) toggle_theme_mobile.addEventListener("click", handleThemeToggle);

// Mobile search toggle
var mobile_search_btn = document.getElementById("mobile_search_btn");
var search_container = document.getElementById("search_container");
var searchbox = document.getElementById("searchbox");

if (mobile_search_btn && search_container) {
  mobile_search_btn.addEventListener("click", function () {
    search_container.classList.toggle("hidden");
    const isExpanded = !search_container.classList.contains("hidden");
    mobile_search_btn.setAttribute("aria-expanded", isExpanded ? "true" : "false");
    if (isExpanded) {
      searchbox.focus();
    }
  });
}

document.addEventListener("keydown", function (e) {
  if (e.key !== "Escape") return;
  const active = document.activeElement;
  if (!active || active.tagName !== "INPUT") return;
  if (active.type === "search" || active.id === "searchbox") {
    e.preventDefault();
    active.blur();
    if (
      active.id === "searchbox" &&
      search_container &&
      !search_container.classList.contains("hidden") &&
      window.innerWidth < 768 &&
      !active.value.trim()
    ) {
      search_container.classList.add("hidden");
      if (mobile_search_btn) mobile_search_btn.setAttribute("aria-expanded", "false");
    }
  }
});

/** @param {THEME_DARK|THEME_LIGHT} theme */
function setTheme(theme) {
  const isDark = theme === THEME_DARK;
  const iconClass = isDark ? "icon ion-ios-sunny" : "icon ion-ios-moon";
  if (toggle_theme) {
    toggle_theme.children[0].className = iconClass;
    toggle_theme.setAttribute("aria-pressed", isDark ? "true" : "false");
  }
  if (toggle_theme_mobile) {
    toggle_theme_mobile.children[0].className = iconClass;
    toggle_theme_mobile.setAttribute("aria-pressed", isDark ? "true" : "false");
  }

  if (isDark) {
    document.documentElement.classList.add("dark");
    document.documentElement.classList.remove("light");
  } else {
    document.documentElement.classList.remove("dark");
    document.documentElement.classList.add("light");
  }
  const themeColorMeta = document.querySelector('meta[name="theme-color"]');
  if (themeColorMeta) {
    themeColorMeta.setAttribute("content", isDark ? "#000000" : "#ffffff");
  }
  if (window.M3Theme) {
    window.M3Theme.applyTokens(null, isDark);
  }
}

try {
  if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
    const colorSchemeQuery = window.matchMedia("(prefers-color-scheme: dark)");
    const onColorSchemeChange = function (e) {
      if (readThemePreference() === null) {
        setTheme(e && e.matches ? THEME_DARK : THEME_LIGHT);
        syncThemeModeRadios();
      }
    };
    if (colorSchemeQuery && typeof colorSchemeQuery.addEventListener === "function") {
      colorSchemeQuery.addEventListener("change", onColorSchemeChange);
    } else if (colorSchemeQuery && typeof colorSchemeQuery.addListener === "function") {
      colorSchemeQuery.addListener(onColorSchemeChange);
    }
  }
} catch {
  /* ignore */
}

// Handles theme change event caused by other tab
addEventListener("storage", function (e) {
  if (e.key === STORAGE_KEY_THEME) {
    setTheme(readThemePreference() || resolveSystemTheme());
    syncThemeModeRadios();
  }
});

function ensureOpenCC() {
  return window.helpers.loadScript(
    "opencc",
    window.helpers.versionedUrl("/static/opencc-js/opencc.js"),
    {
      defer: true,
      isReady: function () {
        return Boolean(window.OpenCC);
      },
      getResult: function () {
        return window.OpenCC;
      },
      notReadyMessage: "OpenCC unavailable after script load",
      loadErrorMessage: "Failed to load OpenCC script",
    }
  );
}

// Set preferences on page load
function initPreferences() {
  // Client-side theme: localStorage wins (migrating any legacy cookie). When
  // nothing is stored yet, adopt the pre-paint default from <head> (OS
  // preference) without eagerly writing to storage until the user toggles.
  const storedTheme = readThemePreference();
  const effectiveTheme =
    storedTheme || (document.documentElement.classList.contains("dark") ? THEME_DARK : THEME_LIGHT);
  setTheme(effectiveTheme);

  function readClientBoolPref(storageKey, defaultEnabled) {
    if (typeof helpers !== "undefined" && typeof helpers.readClientBoolPref === "function") {
      return helpers.readClientBoolPref(storageKey, defaultEnabled);
    }
    try {
      const raw = localStorage.getItem(storageKey);
      if (raw === "0") return false;
      if (raw === "1") return true;
    } catch {}
    return Boolean(defaultEnabled);
  }

  function writeClientBoolPref(storageKey, enabled) {
    if (typeof helpers !== "undefined" && typeof helpers.writeClientBoolPref === "function") {
      helpers.writeClientBoolPref(storageKey, enabled);
      return;
    }
    try {
      localStorage.setItem(storageKey, enabled ? "1" : "0");
    } catch {}
  }

  const openccPref = readClientBoolPref("opencc", false);
  let openccObserver = null;
  let openccConverter = null;
  let openccEnabled = false;
  const initialHtmlLang = document.documentElement.lang || "";

  function convertNode(node, converter) {
    if (node.nodeType === Node.TEXT_NODE) {
      if (node.nodeValue.trim().length > 0) {
        if (node.originalString === undefined) node.originalString = node.nodeValue;
        node.nodeValue = converter(node.originalString);
      }
    } else if (node.nodeType === Node.ELEMENT_NODE) {
      if (
        (node.classList && node.classList.contains("ignore-opencc")) ||
        node.tagName === "SCRIPT" ||
        node.tagName === "STYLE"
      )
        return;

      if (node.tagName === "INPUT" && (node.type === "button" || node.type === "submit")) {
        if (node.originalValue === undefined) node.originalValue = node.value;
        node.value = converter(node.originalValue);
      }

      if (node.placeholder) {
        if (node.originalPlaceholder === undefined) node.originalPlaceholder = node.placeholder;
        node.placeholder = converter(node.originalPlaceholder);
      }

      if (node.title) {
        if (node.originalTitle === undefined) node.originalTitle = node.title;
        node.title = converter(node.originalTitle);
      }

      for (let child of node.childNodes) {
        convertNode(child, converter);
      }
    }
  }

  function revertNode(node) {
    if (node.nodeType === Node.TEXT_NODE) {
      if (node.originalString !== undefined) {
        node.nodeValue = node.originalString;
      }
    } else if (node.nodeType === Node.ELEMENT_NODE) {
      if (
        (node.classList && node.classList.contains("ignore-opencc")) ||
        node.tagName === "SCRIPT" ||
        node.tagName === "STYLE"
      )
        return;

      if (node.tagName === "INPUT" && (node.type === "button" || node.type === "submit")) {
        if (node.originalValue !== undefined) {
          node.value = node.originalValue;
        }
      }

      if (node.originalPlaceholder !== undefined) {
        node.placeholder = node.originalPlaceholder;
      }

      if (node.originalTitle !== undefined) {
        node.title = node.originalTitle;
      }

      for (let child of node.childNodes) {
        revertNode(child);
      }
    }
  }

  function initOpenccConvert() {
    if (!openccEnabled || !window.OpenCC || !document.body) return;
    if (!openccConverter) {
      openccConverter = window.OpenCC.Converter({ from: "cn", to: "twp" });
    }
    convertNode(document.body, openccConverter);
    const currentLang = (
      document.documentElement.lang ||
      (window.I18N && window.I18N.locale) ||
      ""
    ).trim();
    if (/^zh(?:-|$)/i.test(currentLang)) {
      document.documentElement.lang = "zh-Hant";
    }
    if (!openccObserver && typeof MutationObserver === "function") {
      openccObserver = new MutationObserver(function (mutations) {
        if (!openccEnabled || !openccConverter) return;
        for (let mutation of mutations) {
          for (let node of mutation.addedNodes) {
            convertNode(node, openccConverter);
          }
        }
      });
      openccObserver.observe(document.body, { childList: true, subtree: true });
    }
  }

  function enableOpencc() {
    openccEnabled = true;
    ensureOpenCC()
      .then(function () {
        initOpenccConvert();
      })
      .catch(function () {});
  }

  function disableOpencc() {
    openccEnabled = false;
    if (openccObserver) {
      openccObserver.disconnect();
      openccObserver = null;
    }
    if (document.body) {
      revertNode(document.body);
    }
    if (document.documentElement.lang === "zh-Hant" && initialHtmlLang !== "zh-Hant") {
      document.documentElement.lang = initialHtmlLang;
    }
  }

  if (openccPref) {
    enableOpencc();
  }

  let searchOpenccReady = null;
  let s2sConverter = null;

  function preloadSearchOpenCC() {
    if (!searchOpenccReady) {
      searchOpenccReady = ensureOpenCC()
        .then(function (OC) {
          if (OC) s2sConverter = OC.Converter({ from: "tw", to: "cn" });
          return OC;
        })
        .catch(function () {
          searchOpenccReady = null;
          return null;
        });
    }
    return searchOpenccReady;
  }

  function initCookieToggle(elementId, storageKey, defaultEnabled, onChange) {
    const el = document.getElementById(elementId);
    if (!el) return;
    const renderBtn = (enabled) => {
      el.classList.toggle("is-on", enabled);
      el.setAttribute("aria-checked", enabled ? "true" : "false");
      el.innerText = enabled ? I18n.t("On") : I18n.t("Off");
    };
    renderBtn(readClientBoolPref(storageKey, defaultEnabled));
    el.addEventListener("click", () => {
      const next = !readClientBoolPref(storageKey, defaultEnabled);
      writeClientBoolPref(storageKey, next);
      renderBtn(next);
      if (typeof onChange === "function") {
        onChange(next);
      }
    });
  }

  initCookieToggle("toggle_opencc", "opencc", false, function (enabled) {
    if (enabled) {
      enableOpencc();
    } else {
      disableOpencc();
    }
  });
  initCookieToggle("toggle_search_opencc", "search_opencc", false, function (enabled) {
    if (enabled) preloadSearchOpenCC();
  });
  initCookieToggle("toggle_best_audio", "best_audio", true);
  initCookieToggle("toggle_lock_video", "lock_video", false);

  function initPrefDropdown({
    dropdownId,
    btnId,
    labelId,
    chevronId,
    menuId,
    optionAttr,
    storageKey,
    allowedValues,
    defaultValue,
    localOnly = false,
  }) {
    if (!window.helpers || typeof window.helpers.initM3Dropdown !== "function") return;

    function readRawLocal(key) {
      try {
        return localStorage.getItem(key) || "";
      } catch {
        return "";
      }
    }

    function writeRawLocal(key, val) {
      try {
        localStorage.setItem(key, val);
      } catch {
        /* ignore */
      }
    }

    function writePreferenceCookie(val) {
      const secureFlag = location.protocol === "https:" ? "; Secure" : "";
      document.cookie =
        storageKey +
        "=" +
        val +
        "; path=/; max-age=" +
        3600 * 24 * 30 +
        "; SameSite=Lax" +
        secureFlag;
    }

    let currentValue;
    if (localOnly) {
      const rawLocalVal = readRawLocal(storageKey).toLowerCase();
      currentValue = allowedValues.includes(rawLocalVal) ? rawLocalVal : defaultValue;
    } else {
      const cookieVal = (getCookie(storageKey) || "").toLowerCase();
      const storageVal = (helpers.storage.get(storageKey) || "").toLowerCase();
      const hasValidCookie = allowedValues.includes(cookieVal);
      const hasValidStorage = allowedValues.includes(storageVal);
      currentValue = hasValidCookie ? cookieVal : hasValidStorage ? storageVal : defaultValue;

      if (!hasValidCookie && hasValidStorage) {
        writePreferenceCookie(currentValue);
      }
    }

    window.helpers.initM3Dropdown({
      dropdownId,
      btnId,
      labelId,
      chevronId,
      menuId,
      optionAttr,
      allowedValues,
      defaultValue,
      initialValue: currentValue,
      caseInsensitive: true,
      onChange: function (val) {
        if (localOnly) {
          writeRawLocal(storageKey, val);
        } else {
          helpers.storage.set(storageKey, val);
          writePreferenceCookie(val);
        }
      },
    });
  }

  initPrefDropdown({
    dropdownId: "preferred_codec_dropdown",
    btnId: "select_preferred_codec_btn",
    labelId: "select_preferred_codec_label",
    chevronId: "select_preferred_codec_chevron",
    menuId: "select_preferred_codec_menu",
    optionAttr: "data-codec-value",
    storageKey: "preferred_codec",
    allowedValues: ["auto", "av1", "hevc", "avc"],
    defaultValue: "auto",
  });

  initPrefDropdown({
    dropdownId: "live_backend_dropdown",
    btnId: "select_live_backend_btn",
    labelId: "select_live_backend_label",
    chevronId: "select_live_backend_chevron",
    menuId: "select_live_backend_menu",
    optionAttr: "data-live-backend-value",
    storageKey: "live_backend",
    allowedValues: ["auto", "mpegts", "hls"],
    defaultValue: "auto",
  });

  const biliLocaleDropdown = document.getElementById("bili_locale_dropdown");
  const biliLocaleAllowed = [
    "off",
    "zh-hans",
    "zh-hant",
    "en",
    "ja",
    "th",
    "ar",
    "pt",
    "es",
    "id",
    "ms",
    "ru",
    "tr",
    "vi",
  ];
  const rawDefaultBiliLocale = (
    biliLocaleDropdown?.dataset.defaultBiliLocale || "off"
  ).toLowerCase();
  const defaultBiliLocale = biliLocaleAllowed.includes(rawDefaultBiliLocale)
    ? rawDefaultBiliLocale
    : "off";

  initPrefDropdown({
    dropdownId: "bili_locale_dropdown",
    btnId: "select_bili_locale_btn",
    labelId: "select_bili_locale_label",
    chevronId: "select_bili_locale_chevron",
    menuId: "select_bili_locale_menu",
    optionAttr: "data-bili-locale-value",
    storageKey: "bili_locale",
    allowedValues: biliLocaleAllowed,
    defaultValue: defaultBiliLocale,
  });

  function initLocalToggle(elementId, storageKey, defaultEnabled) {
    const el = document.getElementById(elementId);
    if (!el) return;
    const readEnabled = () => {
      try {
        const val = localStorage.getItem(storageKey);
        if (val === "0") return false;
        if (val === "1") return true;
      } catch {
        /* ignore */
      }
      return defaultEnabled;
    };
    const renderBtn = (enabled) => {
      el.classList.toggle("is-on", enabled);
      el.setAttribute("aria-checked", enabled ? "true" : "false");
      el.innerText = enabled ? I18n.t("On") : I18n.t("Off");
    };
    renderBtn(readEnabled());
    el.addEventListener("click", () => {
      const next = !readEnabled();
      try {
        localStorage.setItem(storageKey, next ? "1" : "0");
      } catch {
        /* ignore */
      }
      renderBtn(next);
    });
  }

  initLocalToggle("toggle_watch_history", "miku_watch_history_enabled", false);
  initLocalToggle("toggle_auto_resume", "miku_watch_history_auto_resume", true);

  initPrefDropdown({
    dropdownId: "history_retention_dropdown",
    btnId: "select_history_retention_btn",
    labelId: "select_history_retention_label",
    chevronId: "select_history_retention_chevron",
    menuId: "select_history_retention_menu",
    optionAttr: "data-history-retention-value",
    storageKey: "miku_watch_history_retention",
    allowedValues: ["1h", "6h", "12h", "24h", "3d", "7d", "14d", "30d", "60d", "never"],
    defaultValue: "30d",
    localOnly: true,
  });

  if (window.helpers && typeof window.helpers.initAutoM3Dropdowns === "function") {
    window.helpers.initAutoM3Dropdowns();
  }

  const themeModeGroup = document.getElementById("m3-theme-mode-group");
  if (themeModeGroup) {
    const modeRadios = Array.from(
      themeModeGroup.querySelectorAll('[role="radio"][data-theme-mode]')
    );
    const updateThemeModeRadios = function () {
      const currentMode = readThemePreference() || "system";
      let activeIdx = -1;
      modeRadios.forEach((btn, idx) => {
        const isActive = btn.dataset.themeMode === currentMode;
        if (isActive) activeIdx = idx;
        btn.setAttribute("aria-checked", isActive ? "true" : "false");
        btn.classList.toggle("bg-secondary-container", isActive);
        btn.classList.toggle("text-on-secondary-container", isActive);
        btn.classList.toggle("font-semibold", isActive);
        btn.classList.toggle("text-on-surface-variant", !isActive);
        btn.classList.toggle("hover:bg-surface-container-high", !isActive);
        btn.classList.toggle("hover:text-on-surface", !isActive);
        const check = btn.querySelector("[data-theme-mode-check]");
        if (check) check.classList.toggle("hidden", !isActive);
      });
      const focusIdx = activeIdx >= 0 ? activeIdx : 0;
      modeRadios.forEach((btn, idx) => {
        btn.tabIndex = idx === focusIdx ? 0 : -1;
      });
    };
    const selectThemeMode = function (btn, moveFocus) {
      if (!btn) return;
      const mode = btn.dataset.themeMode;
      if (mode === "system") {
        clearThemePreference();
        setTheme(resolveSystemTheme());
      } else if (mode === THEME_LIGHT || mode === THEME_DARK) {
        writeThemePreference(mode);
        setTheme(mode);
      }
      updateThemeModeRadios();
      if (moveFocus) btn.focus();
    };
    syncThemeModeRadios = updateThemeModeRadios;
    updateThemeModeRadios();
    modeRadios.forEach((btn, index) => {
      btn.addEventListener("click", () => {
        selectThemeMode(btn, false);
      });
      btn.addEventListener("keydown", (e) => {
        if (!modeRadios.length) return;
        let nextIndex = -1;
        if (e.key === "ArrowRight" || e.key === "ArrowDown") {
          nextIndex = (index + 1) % modeRadios.length;
        } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
          nextIndex = (index - 1 + modeRadios.length) % modeRadios.length;
        } else if (e.key === "Home") {
          nextIndex = 0;
        } else if (e.key === "End") {
          nextIndex = modeRadios.length - 1;
        }
        if (nextIndex >= 0) {
          e.preventDefault();
          selectThemeMode(modeRadios[nextIndex], true);
        }
      });
    });
  }

  // Material You Palette Picker
  const seedPicker = document.getElementById("m3-seed-picker");
  if (seedPicker && window.M3Theme) {
    const currentSeed = window.M3Theme.getStoredSeed();
    const radioSwatches = Array.from(seedPicker.querySelectorAll('.m3-seed-swatch[role="radio"]'));
    const resetSeedBtn = document.getElementById("m3-reset-seed");
    const customColorInput = document.getElementById("m3-custom-color");

    function updateActiveSwatch(seed) {
      const isDef = !seed || (window.M3Theme && window.M3Theme.isDefault(seed));
      let activeIndex = -1;
      radioSwatches.forEach((sw, index) => {
        const swSeed = sw.dataset.seed;
        const checkmark = sw.querySelector(".ion-md-checkmark");
        if (checkmark && swSeed && window.M3Theme.getContrastingInk && window.M3Theme.hexToRgb) {
          checkmark.style.color = window.M3Theme.getContrastingInk(
            window.M3Theme.hexToRgb(swSeed),
            3
          );
        }
        const match = isDef
          ? window.M3Theme && window.M3Theme.isDefault(swSeed)
          : swSeed.toLowerCase() === seed.toLowerCase();
        if (match) {
          activeIndex = index;
          sw.classList.add("active", "ring-2", "ring-offset-2", "ring-primary");
          sw.setAttribute("aria-checked", "true");
        } else {
          sw.classList.remove("active", "ring-2", "ring-offset-2", "ring-primary");
          sw.setAttribute("aria-checked", "false");
        }
      });
      const focusableIndex = activeIndex >= 0 ? activeIndex : 0;
      radioSwatches.forEach((sw, index) => {
        sw.tabIndex = index === focusableIndex ? 0 : -1;
      });
      if (customColorInput && !isDef) {
        customColorInput.value = seed;
      }
    }

    function selectSwatch(sw, moveFocus) {
      if (!sw) return;
      const seed = sw.dataset.seed;
      window.M3Theme.setSeedColor(seed);
      updateActiveSwatch(seed);
      if (moveFocus) sw.focus();
    }

    updateActiveSwatch(currentSeed);

    radioSwatches.forEach((sw, index) => {
      sw.addEventListener("click", () => {
        selectSwatch(sw, false);
      });
      sw.addEventListener("keydown", (e) => {
        if (!radioSwatches.length) return;
        let nextIndex = -1;
        if (e.key === "ArrowRight" || e.key === "ArrowDown") {
          nextIndex = (index + 1) % radioSwatches.length;
        } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
          nextIndex = (index - 1 + radioSwatches.length) % radioSwatches.length;
        } else if (e.key === "Home") {
          nextIndex = 0;
        } else if (e.key === "End") {
          nextIndex = radioSwatches.length - 1;
        }
        if (nextIndex >= 0) {
          e.preventDefault();
          selectSwatch(radioSwatches[nextIndex], true);
        }
      });
    });

    if (resetSeedBtn) {
      resetSeedBtn.addEventListener("click", () => {
        const seed = resetSeedBtn.dataset.seed;
        window.M3Theme.setSeedColor(seed);
        updateActiveSwatch(seed);
      });
    }

    if (customColorInput) {
      customColorInput.addEventListener("input", (e) => {
        const seed = e.target.value;
        window.M3Theme.setSeedColor(seed);
        updateActiveSwatch(seed);
      });
    }
  }

  const dmBlocklistForm = document.getElementById("danmaku-keyword-form");
  const dmBlocklistInput = document.getElementById("danmaku-keyword-input");
  const dmBlocklistList = document.getElementById("danmaku-keyword-list");
  const dmBlocklistEmpty = document.getElementById("danmaku-keyword-empty");
  const dmBlocklistError = document.getElementById("danmaku-keyword-error");
  const dmBlocklistClear = document.getElementById("danmaku-keyword-clear");

  if (dmBlocklistForm && dmBlocklistInput && dmBlocklistList) {
    const dmApi = window.helpers.danmakuSettings;
    let dmSettings = dmApi.load();

    function showKeywordError(msg) {
      if (!dmBlocklistError) return;
      if (msg) {
        dmBlocklistError.textContent = msg;
        dmBlocklistError.classList.remove("hidden");
      } else {
        dmBlocklistError.textContent = "";
        dmBlocklistError.classList.add("hidden");
      }
    }

    function renderKeywords() {
      dmBlocklistList.innerHTML = "";
      const keywords = dmSettings.keywords;
      if (dmBlocklistEmpty) dmBlocklistEmpty.classList.toggle("hidden", keywords.length > 0);
      if (dmBlocklistClear) dmBlocklistClear.classList.toggle("hidden", keywords.length === 0);

      keywords.forEach((kw) => {
        const chip = document.createElement("span");
        chip.className =
          "inline-flex items-center gap-1.5 pl-3 pr-1.5 py-1 rounded-full bg-secondary-container text-on-secondary-container text-xs font-medium max-w-full";
        const label = document.createElement("span");
        label.className = "truncate max-w-48";
        label.textContent = kw;
        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.className =
          "inline-flex items-center justify-center size-6 rounded-full hover:bg-on-secondary-container/15 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary";
        removeBtn.setAttribute("aria-label", I18n.t("Remove %(keyword)s", { keyword: kw }));
        removeBtn.setAttribute("data-remove-keyword", kw);
        const icon = document.createElement("i");
        icon.className = "icon ion-md-close text-xs";
        icon.setAttribute("aria-hidden", "true");
        removeBtn.appendChild(icon);
        removeBtn.addEventListener("click", () => {
          dmSettings = dmApi.save({
            ...dmSettings,
            keywords: dmSettings.keywords.filter((item) => item.toLowerCase() !== kw.toLowerCase()),
          });
          showKeywordError("");
          renderKeywords();
        });
        chip.appendChild(label);
        chip.appendChild(removeBtn);
        dmBlocklistList.appendChild(chip);
      });
    }

    dmBlocklistForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const raw = dmBlocklistInput.value.trim();
      if (!raw) {
        showKeywordError(I18n.t("Enter a keyword to block."));
        dmBlocklistInput.focus();
        return;
      }
      const lower = raw.toLowerCase();
      if (dmSettings.keywords.some((item) => item.toLowerCase() === lower)) {
        showKeywordError(I18n.t("That keyword is already blocked."));
        dmBlocklistInput.focus();
        return;
      }
      dmSettings = dmApi.save({
        ...dmSettings,
        keywords: [...dmSettings.keywords, raw],
      });
      dmBlocklistInput.value = "";
      showKeywordError("");
      renderKeywords();
      dmBlocklistInput.focus();
    });

    dmBlocklistInput.addEventListener("input", () => {
      showKeywordError("");
    });

    if (dmBlocklistClear) {
      dmBlocklistClear.addEventListener("click", () => {
        dmSettings = dmApi.save({
          ...dmSettings,
          keywords: [],
        });
        showKeywordError("");
        renderKeywords();
        dmBlocklistInput.focus();
      });
    }

    addEventListener("storage", (e) => {
      if (dmApi.isStorageKey(e.key)) {
        dmSettings = dmApi.load();
        renderKeywords();
      }
    });

    renderKeywords();
  }

  const searchForm = document.querySelector('form[action="/search"]');
  if (searchForm) {
    if (readClientBoolPref("search_opencc", false)) {
      preloadSearchOpenCC();
    }
    let resubmitting = false;
    let submitHeld = false;
    searchForm.addEventListener("submit", function (e) {
      if (resubmitting) return;
      if (!readClientBoolPref("search_opencc", false)) return;
      if (s2sConverter) {
        const sb = document.getElementById("searchbox");
        if (sb) sb.value = s2sConverter(sb.value);
        return;
      }
      e.preventDefault();
      if (submitHeld) return;
      submitHeld = true;
      preloadSearchOpenCC().then(function () {
        resubmitting = true;
        try {
          if (readClientBoolPref("search_opencc", false) && s2sConverter) {
            const sb2 = document.getElementById("searchbox");
            if (sb2) sb2.value = s2sConverter(sb2.value);
          }
          if (typeof searchForm.requestSubmit === "function") {
            searchForm.requestSubmit();
          } else {
            searchForm.submit();
          }
        } finally {
          resubmitting = false;
          submitHeld = false;
        }
      });
    });
  }
}

if (document.readyState === "loading") {
  addEventListener("DOMContentLoaded", initPreferences);
} else {
  initPreferences();
}

// Navbar language switcher: picking a language POSTs to /set_lang (CSRF-protected)
// and reloads. Works with native HTML Popover API.
async function setLanguage(lang) {
  const secureFlag = location.protocol === "https:" ? "; Secure" : "";
  document.cookie =
    "lang=" +
    encodeURIComponent(lang) +
    "; path=/; max-age=" +
    3600 * 24 * 30 +
    "; SameSite=Lax" +
    secureFlag;

  const cleanUrl = () => {
    try {
      const url = new URL(window.location.href);
      url.searchParams.delete("lang");
      return url.toString();
    } catch {
      return window.location.href;
    }
  };

  const reloadClean = () => {
    const target = cleanUrl();
    if (target !== window.location.href) {
      window.location.replace(target);
    } else {
      window.location.reload();
    }
  };

  // Send POST /set_lang to keep server cookies in sync
  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), 10000);
  try {
    await fetch("/set_lang", {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded",
      },
      body: "lang=" + encodeURIComponent(lang),
      signal: controller.signal,
    });
  } catch {
  } finally {
    clearTimeout(timeoutId);
    reloadClean();
  }
}

document.querySelectorAll(".lang-option").forEach((opt) => {
  opt.addEventListener("click", (e) => {
    e.stopPropagation();
    const menu = opt.closest("[popover]");
    if (menu && menu.hidePopover) {
      try {
        menu.hidePopover();
      } catch {}
    }
    setLanguage(opt.dataset.lang);
  });
});

// Popover positioning fallback for browsers without CSS Anchor Positioning
function positionPopover(popover, trigger) {
  const rect = trigger.getBoundingClientRect();
  popover.style.margin = "0";
  popover.style.position = "fixed";
  popover.style.top = `${rect.bottom + 8}px`;

  // Align right edge of popover with right edge of trigger button
  const rightOffset = Math.max(8, window.innerWidth - rect.right);
  popover.style.right = `${rightOffset}px`;
  popover.style.left = "auto";

  requestAnimationFrame(() => {
    const popRect = popover.getBoundingClientRect();
    if (popRect.bottom > window.innerHeight - 8) {
      popover.style.top = `${Math.max(8, rect.top - popRect.height - 8)}px`;
    }
    if (popRect.left < 8) {
      popover.style.left = "8px";
      popover.style.right = "auto";
    } else if (popRect.right > window.innerWidth - 8) {
      popover.style.right = "8px";
      popover.style.left = "auto";
    }
  });
}

const useAnchorFallback =
  typeof CSS === "undefined" ||
  typeof CSS.supports !== "function" ||
  !CSS.supports("anchor-name", "--lang-btn");

document.querySelectorAll("[popover]").forEach((popover) => {
  const id = popover.id;
  if (!id) return;

  const updatePos = () => {
    if (!useAnchorFallback) return;
    const triggers = document.querySelectorAll(`[popovertarget="${id}"]`);
    let trigger = null;
    for (const t of triggers) {
      if (t.offsetParent !== null || t.offsetWidth > 0 || t.offsetHeight > 0) {
        const rect = t.getBoundingClientRect();
        if (rect.width > 0 || rect.height > 0) {
          trigger = t;
          break;
        }
      }
    }
    if (!trigger && (id === "lang_menu" || id === "global-queue-popover")) {
      const mobileMoreBtn = document.getElementById("mobile_nav_more_btn");
      if (mobileMoreBtn && (mobileMoreBtn.offsetWidth > 0 || mobileMoreBtn.offsetHeight > 0)) {
        trigger = mobileMoreBtn;
      }
    }
    if (!trigger) trigger = triggers[0];
    if (trigger) positionPopover(popover, trigger);
  };

  if (useAnchorFallback) {
    popover.addEventListener("beforetoggle", (e) => {
      if (e.newState === "open") updatePos();
    });
  }
  popover.addEventListener("toggle", (e) => {
    const isOpen = e.newState === "open";
    document.querySelectorAll(`[popovertarget="${id}"]`).forEach((t) => {
      t.setAttribute("aria-expanded", isOpen ? "true" : "false");
    });
    if (isOpen && useAnchorFallback) updatePos();
  });
});

const mobileNavMenu = document.getElementById("mobile_nav_menu");
if (mobileNavMenu) {
  window.addEventListener("resize", () => {
    if (window.innerWidth >= 768) {
      try {
        if (mobileNavMenu.matches(":popover-open")) {
          mobileNavMenu.hidePopover();
        }
      } catch {}
    }
  });
}

document.querySelectorAll("[data-error-action]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const action = btn.dataset.errorAction;
    if (action === "retry") {
      window.location.reload();
    } else if (action === "back") {
      if (window.history.length > 1) {
        window.history.back();
      } else {
        window.location.href = "/";
      }
    }
  });
});

/* @license-end */
