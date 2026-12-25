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

function setThemeModeSync(fn) {
  syncThemeModeRadios = typeof fn === "function" ? fn : function () {};
}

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

let openccObserver = null;
let openccConverter = null;
let openccEnabled = false;
let initialHtmlLang = "";
let searchOpenccReady = null;
let s2sConverter = null;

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

window.MikuThemes = {
  getCookie,
  readThemePreference,
  writeThemePreference,
  clearThemePreference,
  resolveSystemTheme,
  setTheme,
  setThemeModeSync,
  enableOpencc,
  disableOpencc,
  preloadSearchOpenCC,
};

// Set preferences on page load
function initPreferences() {
  // Client-side theme: localStorage wins (migrating any legacy cookie). When
  // nothing is stored yet, adopt the pre-paint default from <head> (OS
  // preference) without eagerly writing to storage until the user toggles.
  const storedTheme = readThemePreference();
  const effectiveTheme =
    storedTheme || (document.documentElement.classList.contains("dark") ? THEME_DARK : THEME_LIGHT);
  setTheme(effectiveTheme);

  initialHtmlLang = document.documentElement.lang || "";
  if (readClientBoolPref("opencc", false)) {
    enableOpencc();
  }

  if (window.helpers && typeof window.helpers.initAutoM3Dropdowns === "function") {
    window.helpers.initAutoM3Dropdowns();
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
