/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

"use strict";

(function () {
  var THEME_DARK = "dark";
  var THEME_LIGHT = "light";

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

  function initPreferencesPage() {
    const themes = window.MikuThemes;
    if (!themes) return;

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
        themes.enableOpencc();
      } else {
        themes.disableOpencc();
      }
    });
    initCookieToggle("toggle_search_opencc", "search_opencc", false, function (enabled) {
      if (enabled) themes.preloadSearchOpenCC();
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
      clearCookieOnDefault = false,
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

      function clearPreferenceCookie() {
        const secureFlag = location.protocol === "https:" ? "; Secure" : "";
        document.cookie = storageKey + "=; path=/; max-age=0; SameSite=Lax" + secureFlag;
      }

      let currentValue;
      if (localOnly) {
        const rawLocalVal = readRawLocal(storageKey).toLowerCase();
        currentValue = allowedValues.includes(rawLocalVal) ? rawLocalVal : defaultValue;
      } else {
        const cookieVal = (themes.getCookie(storageKey) || "").toLowerCase();
        currentValue = allowedValues.includes(cookieVal) ? cookieVal : defaultValue;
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
          } else if (clearCookieOnDefault && val === defaultValue) {
            helpers.storage.remove(storageKey);
            clearPreferenceCookie();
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
      clearCookieOnDefault: true,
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
      clearCookieOnDefault: true,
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
      clearCookieOnDefault: defaultBiliLocale === "off",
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

    const themeModeGroup = document.getElementById("m3-theme-mode-group");
    if (themeModeGroup) {
      const modeRadios = Array.from(
        themeModeGroup.querySelectorAll('[role="radio"][data-theme-mode]')
      );
      const updateThemeModeRadios = function () {
        const currentMode = themes.readThemePreference() || "system";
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
          themes.clearThemePreference();
          themes.setTheme(themes.resolveSystemTheme());
        } else if (mode === THEME_LIGHT || mode === THEME_DARK) {
          themes.writeThemePreference(mode);
          themes.setTheme(mode);
        }
        updateThemeModeRadios();
        if (moveFocus) btn.focus();
      };
      themes.setThemeModeSync(updateThemeModeRadios);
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

    const seedPicker = document.getElementById("m3-seed-picker");
    if (seedPicker && window.M3Theme) {
      const currentSeed = window.M3Theme.getStoredSeed();
      const radioSwatches = Array.from(
        seedPicker.querySelectorAll('.m3-seed-swatch[role="radio"]')
      );
      const resetSeedBtn = document.getElementById("m3-reset-seed");
      const customColorInput = document.getElementById("m3-custom-color");
      let previewRafId = 0;
      let pendingPreviewSeed = null;
      let lastFocusableIndex = -1;
      const swatchActiveStates = new Array(radioSwatches.length);

      function cancelPendingPreview() {
        if (previewRafId) {
          if (typeof window.cancelAnimationFrame === "function") {
            window.cancelAnimationFrame(previewRafId);
          }
          previewRafId = 0;
        }
        pendingPreviewSeed = null;
      }

      if (window.M3Theme.getContrastingInk && window.M3Theme.hexToRgb) {
        radioSwatches.forEach((sw) => {
          const swSeed = sw.dataset.seed;
          const checkmark = sw.querySelector(".ion-md-checkmark");
          if (checkmark && swSeed) {
            checkmark.style.color = window.M3Theme.getContrastingInk(
              window.M3Theme.hexToRgb(swSeed),
              3
            );
          }
        });
      }

      function updateActiveSwatch(seed, syncCustomInput = true) {
        const isDef = !seed || (window.M3Theme && window.M3Theme.isDefault(seed));
        const normalizedSeed = typeof seed === "string" ? seed.toLowerCase() : "";
        let activeIndex = -1;
        radioSwatches.forEach((sw, index) => {
          const swSeed = sw.dataset.seed || "";
          const match = isDef
            ? Boolean(window.M3Theme && window.M3Theme.isDefault(swSeed))
            : swSeed.toLowerCase() === normalizedSeed;
          if (match) activeIndex = index;
          if (swatchActiveStates[index] !== match) {
            swatchActiveStates[index] = match;
            if (match) {
              sw.classList.add(
                "active",
                "ring-2",
                "ring-offset-2",
                "ring-offset-surface-container",
                "ring-primary"
              );
              sw.setAttribute("aria-checked", "true");
            } else {
              sw.classList.remove(
                "active",
                "ring-2",
                "ring-offset-2",
                "ring-offset-surface-container",
                "ring-primary"
              );
              sw.setAttribute("aria-checked", "false");
            }
          }
        });
        const focusableIndex = activeIndex >= 0 ? activeIndex : 0;
        if (focusableIndex !== lastFocusableIndex) {
          lastFocusableIndex = focusableIndex;
          radioSwatches.forEach((sw, index) => {
            const nextTabIndex = index === focusableIndex ? 0 : -1;
            if (sw.tabIndex !== nextTabIndex) {
              sw.tabIndex = nextTabIndex;
            }
          });
        }
        if (syncCustomInput && customColorInput && !isDef) {
          if ((customColorInput.value || "").toLowerCase() !== normalizedSeed) {
            customColorInput.value = seed;
          }
        }
      }

      function selectSwatch(sw, moveFocus) {
        if (!sw) return;
        cancelPendingPreview();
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
          cancelPendingPreview();
          const seed = resetSeedBtn.dataset.seed;
          window.M3Theme.setSeedColor(seed);
          updateActiveSwatch(seed);
        });
      }

      if (customColorInput) {
        const applyPreview = (seed) => {
          if (typeof window.M3Theme.applyTokens === "function") {
            window.M3Theme.applyTokens(seed);
          }
          updateActiveSwatch(seed, false);
        };
        customColorInput.addEventListener("input", (e) => {
          pendingPreviewSeed = e.target.value;
          if (typeof window.requestAnimationFrame === "function") {
            if (!previewRafId) {
              previewRafId = window.requestAnimationFrame(() => {
                previewRafId = 0;
                const seed = pendingPreviewSeed;
                pendingPreviewSeed = null;
                if (seed) applyPreview(seed);
              });
            }
          } else {
            const seed = pendingPreviewSeed;
            pendingPreviewSeed = null;
            if (seed) applyPreview(seed);
          }
        });
        customColorInput.addEventListener("change", (e) => {
          cancelPendingPreview();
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
              keywords: dmSettings.keywords.filter(
                (item) => item.toLowerCase() !== kw.toLowerCase()
              ),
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
  }

  if (document.readyState === "loading") {
    addEventListener("DOMContentLoaded", initPreferencesPage);
  } else {
    initPreferencesPage();
  }
})();

/* @license-end */
