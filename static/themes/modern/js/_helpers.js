/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

"use strict";
// Contains only auxiliary methods
// May be included and executed unlimited number of times without any consequences

// Monstrous global variable for handy code
// Includes: storage.{get,set,remove}
window.helpers = window.helpers || {
  /**
   * @typedef {Object} invidiousStorage
   * @property {(key:String) => Object} get
   * @property {(key:String, value:Object)} set
   * @property {(key:String)} remove
   */

  /**
   * Universal storage, stores and returns JS objects. Uses inside localStorage or cookies
   * @type {invidiousStorage}
   */
  storage: (function () {
    const cookieStorage = {
      get: function (key) {
        let rawCookie;
        try {
          rawCookie = document.cookie || "";
        } catch {
          return;
        }
        const cookiePrefix = key + "=";
        function findCallback(cookie) {
          return cookie.startsWith(cookiePrefix);
        }
        const matchedCookie = rawCookie.split("; ").find(findCallback);
        if (matchedCookie) {
          const cookieBody = matchedCookie.slice(cookiePrefix.length);
          if (cookieBody.length === 0) return;
          try {
            return JSON.parse(decodeURIComponent(cookieBody));
          } catch {
            cookieStorage.remove(key);
          }
        }
      },
      set: function (key, value) {
        try {
          const cookie_data = encodeURIComponent(JSON.stringify(value));
          const date = new Date();
          date.setDate(date.getDate() + 30);
          const secureFlag = location.protocol === "https:" ? "; Secure" : "";

          document.cookie =
            key +
            "=" +
            cookie_data +
            "; expires=" +
            date.toUTCString() +
            "; path=/; SameSite=Lax" +
            secureFlag;
        } catch {}
      },
      remove: function (key) {
        try {
          const secureFlag = location.protocol === "https:" ? "; Secure" : "";
          document.cookie = key + "=; Max-Age=0; path=/; SameSite=Lax" + secureFlag;
        } catch {}
      },
    };

    let localStorageIsUsable = false;
    try {
      const probeKey = "__miku_storage_probe__";
      localStorage.setItem(probeKey, "1");
      localStorage.removeItem(probeKey);
      localStorageIsUsable = true;
    } catch {}

    if (localStorageIsUsable) {
      return {
        get: function (key) {
          let raw;
          try {
            raw = localStorage.getItem(key);
          } catch {
            return cookieStorage.get(key);
          }
          if (!raw) return cookieStorage.get(key);
          try {
            return JSON.parse(decodeURIComponent(raw));
          } catch {
            try {
              localStorage.removeItem(key);
            } catch {}
          }
        },
        set: function (key, value) {
          try {
            localStorage.setItem(key, encodeURIComponent(JSON.stringify(value)));
          } catch {
            cookieStorage.set(key, value);
          }
        },
        remove: function (key) {
          try {
            localStorage.removeItem(key);
          } catch {}
          cookieStorage.remove(key);
        },
      };
    }

    console.info("Storage: localStorage is disabled or unaccessible. Cookies used as fallback");
    return cookieStorage;
  })(),

  readClientBoolPref: function (key, defaultEnabled) {
    function parseBool(raw) {
      if (raw === "0" || raw === 0 || raw === false) return false;
      if (raw === "1" || raw === 1 || raw === true) return true;
      if (typeof raw === "string" && raw.length > 0) {
        try {
          const parsed = JSON.parse(decodeURIComponent(raw));
          if (parsed === "0" || parsed === 0 || parsed === false) return false;
          if (parsed === "1" || parsed === 1 || parsed === true) return true;
        } catch {}
      }
      return null;
    }

    function readLegacyCookie(cookieKey) {
      let rawCookie;
      try {
        rawCookie = document.cookie || "";
      } catch {
        return null;
      }
      if (!rawCookie) return null;
      const prefix = cookieKey + "=";
      const parts = rawCookie.split(";");
      for (let i = 0; i < parts.length; i++) {
        const part = parts[i].trim();
        if (part.startsWith(prefix)) {
          return part.slice(prefix.length);
        }
      }
      return null;
    }

    function expireLegacyCookie(cookieKey) {
      try {
        const secureFlag =
          typeof location !== "undefined" && location && location.protocol === "https:"
            ? "; Secure"
            : "";
        document.cookie = cookieKey + "=; max-age=0; path=/; SameSite=Lax" + secureFlag;
      } catch {}
    }

    let lsVal = null;
    try {
      const rawLs = localStorage.getItem(key);
      if (rawLs !== null && rawLs !== undefined) {
        lsVal = parseBool(rawLs);
      }
    } catch {}

    const legacyRaw = readLegacyCookie(key);
    if (legacyRaw !== null) {
      const legacyVal = parseBool(legacyRaw);
      let migrated = lsVal !== null;
      if (lsVal === null && legacyVal !== null) {
        try {
          localStorage.setItem(key, legacyVal ? "1" : "0");
          migrated = true;
        } catch {}
      }
      if (migrated) {
        expireLegacyCookie(key);
      }
      if (lsVal !== null) return lsVal;
      if (legacyVal !== null) return legacyVal;
      return Boolean(defaultEnabled);
    }

    return lsVal !== null ? lsVal : Boolean(defaultEnabled);
  },

  writeClientBoolPref: function (key, enabled) {
    const val = enabled ? "1" : "0";
    try {
      localStorage.setItem(key, val);
    } catch {}
    try {
      const rawCookie = document.cookie || "";
      const prefix = key + "=";
      const hasLegacy = rawCookie.split(";").some((part) => part.trim().startsWith(prefix));
      if (hasLegacy) {
        const secureFlag =
          typeof location !== "undefined" && location && location.protocol === "https:"
            ? "; Secure"
            : "";
        document.cookie = key + "=; max-age=0; path=/; SameSite=Lax" + secureFlag;
      }
    } catch {}
  },

  cleanQualityLabel: function (text) {
    if (!text) return "";
    return String(text)
      .replace(
        /\s*(?:超高清|超清|高清|清晰|流畅|流暢|标清|標清|极速|極速|高码率|高碼率|高帧率|高幀率)/g,
        ""
      )
      .replace(/(\d+)P\b/g, "$1p")
      .trim();
  },

  getPreferredCodec: function () {
    try {
      const m = (document.cookie || "").match(/(?:^|;\s*)preferred_codec=([^;]+)/);
      const cv = m ? String(m[1]).toLowerCase() : "";
      if (cv === "av1" || cv === "hevc" || cv === "avc" || cv === "auto") return cv;
    } catch (e) {
      void e;
    }
    try {
      if (window.helpers && window.helpers.storage) {
        const v = String(window.helpers.storage.get("preferred_codec") || "").toLowerCase();
        if (v === "av1" || v === "hevc" || v === "avc" || v === "auto") return v;
      }
    } catch (e) {
      void e;
    }
    return "auto";
  },

  codecPriorityOrder: function (pref) {
    if (pref === "hevc") return ["HEVC", "AVC", "AV1"];
    if (pref === "avc") return ["AVC", "HEVC", "AV1"];
    return ["AV1", "HEVC", "AVC"];
  },

  videoCodecRank: function (codecLabel, pref) {
    const order = window.helpers.codecPriorityOrder(pref);
    const idx = order.indexOf(String(codecLabel || "").toUpperCase());
    return idx >= 0 ? order.length - idx : 0;
  },

  formatResolutionTier: function (height) {
    if (height >= 4320) return "8K";
    if (height >= 2160) return "4K";
    if (height > 0) return height + "p";
    return "";
  },

  _announceTimers: {},
  _announceLastTimes: {},
  announce: function (message, politeness, options) {
    if (message === null || message === undefined) return;
    var text = String(message).trim();
    if (!text) return;

    var level = politeness === "assertive" ? "assertive" : "polite";
    var throttleMs = 0;
    var throttleKey = level;
    if (typeof options === "number") {
      throttleMs = options;
    } else if (options && typeof options === "object") {
      if (typeof options.throttleMs === "number") throttleMs = options.throttleMs;
      if (options.key) throttleKey = String(options.key);
    }

    if (throttleMs > 0) {
      var now = Date.now();
      var last = this._announceLastTimes[throttleKey] || 0;
      if (now - last < throttleMs) return;
      this._announceLastTimes[throttleKey] = now;
    }

    var regionId = level === "assertive" ? "live-announcer-assertive" : "live-announcer-polite";
    var region = document.getElementById(regionId);
    if (!region) {
      if (!document.body) return;
      region = document.createElement("div");
      region.id = regionId;
      region.className = "sr-only";
      region.setAttribute("role", level === "assertive" ? "alert" : "status");
      region.setAttribute("aria-live", level);
      region.setAttribute("aria-atomic", "true");
      document.body.appendChild(region);
    }

    if (this._announceTimers[regionId]) {
      clearTimeout(this._announceTimers[regionId]);
      this._announceTimers[regionId] = null;
    }

    region.textContent = "";
    var self = this;
    this._announceTimers[regionId] = setTimeout(function () {
      region.textContent = text;
      self._announceTimers[regionId] = null;
    }, 50);
  },

  _snackbarTimer: null,
  _snackbarOnExpire: null,

  hideSnackbar: function (invokeExpire) {
    if (this._snackbarTimer) {
      clearTimeout(this._snackbarTimer);
      this._snackbarTimer = null;
    }
    var onExpire = this._snackbarOnExpire;
    this._snackbarOnExpire = null;
    var el =
      typeof document !== "undefined" && typeof document.getElementById === "function"
        ? document.getElementById("m3-snackbar")
        : null;
    if (el) {
      el.classList.add("hidden");
      el.classList.remove("flex");
      el.textContent = "";
    }
    if (invokeExpire && typeof onExpire === "function") {
      try {
        onExpire();
      } catch {}
    }
  },

  showSnackbar: function (message, options) {
    if (message === null || message === undefined) return null;
    var text = String(message).trim();
    if (!text) return null;

    var opts = options && typeof options === "object" ? options : {};
    var tone = opts.tone === "error" ? "error" : "default";
    var actionLabel =
      typeof opts.actionLabel === "string" && opts.actionLabel.trim()
        ? opts.actionLabel.trim()
        : "";
    var onAction = typeof opts.onAction === "function" ? opts.onAction : null;
    var onExpire = typeof opts.onExpire === "function" ? opts.onExpire : null;
    var duration =
      typeof opts.duration === "number" && Number.isFinite(opts.duration)
        ? opts.duration
        : actionLabel
          ? 6000
          : 4000;
    var politeness =
      opts.politeness === "assertive" || opts.politeness === "polite"
        ? opts.politeness
        : tone === "error"
          ? "assertive"
          : "polite";

    this.hideSnackbar(true);

    if (opts.announce !== false && typeof this.announce === "function") {
      this.announce(text, politeness);
    }

    if (
      typeof document === "undefined" ||
      typeof document.createElement !== "function" ||
      !document.body
    ) {
      return null;
    }

    var el =
      typeof document.getElementById === "function" ? document.getElementById("m3-snackbar") : null;
    if (!el) {
      el = document.createElement("div");
      el.id = "m3-snackbar";
      document.body.appendChild(el);
    }

    var baseClass =
      "fixed bottom-6 left-1/2 -translate-x-1/2 z-[110] w-max max-w-[calc(100vw-2rem)] rounded-full px-5 py-3 shadow-2xl ring-1 flex items-center gap-4 sm:gap-6 transition-all duration-200";
    var toneClass =
      tone === "error"
        ? "bg-error-container text-on-error-container ring-error/40"
        : "bg-inverse-surface text-inverse-on-surface ring-outline-variant/30";
    el.className = baseClass + " " + toneClass;
    if (el.classList && typeof el.classList.remove === "function") {
      el.classList.remove("hidden");
    }
    el.setAttribute("role", tone === "error" ? "alert" : "status");
    el.setAttribute("data-tone", tone);
    el.textContent = "";

    var contentWrap = document.createElement("div");
    contentWrap.className = "flex items-center gap-2.5 min-w-0";

    if (tone === "error") {
      var icon = document.createElement("i");
      icon.className = "icon ion-md-alert text-error text-base shrink-0";
      icon.setAttribute("aria-hidden", "true");
      contentWrap.appendChild(icon);
    }

    var msgEl = document.createElement("span");
    msgEl.className = "text-sm font-medium leading-snug";
    msgEl.setAttribute("data-snackbar-message", "1");
    msgEl.textContent = text;
    contentWrap.appendChild(msgEl);
    el.appendChild(contentWrap);

    var self = this;
    this._snackbarOnExpire = onExpire;

    if (actionLabel) {
      var actionBtn = document.createElement("button");
      actionBtn.type = "button";
      actionBtn.setAttribute("data-snackbar-action", "1");
      actionBtn.className =
        tone === "error"
          ? "text-sm font-semibold text-on-error-container hover:underline whitespace-nowrap shrink-0 cursor-pointer"
          : "text-sm font-semibold text-inverse-primary hover:underline whitespace-nowrap shrink-0 cursor-pointer";
      actionBtn.textContent = actionLabel;
      actionBtn.addEventListener("click", function () {
        self.hideSnackbar(false);
        if (onAction) {
          onAction();
        }
      });
      el.appendChild(actionBtn);
    }

    if (duration > 0) {
      this._snackbarTimer = setTimeout(function () {
        self.hideSnackbar(true);
      }, duration);
    }

    return {
      element: el,
      dismiss: function () {
        self.hideSnackbar(true);
      },
    };
  },

  _m3DropdownClosers: [],

  closeAllM3Dropdowns: function (exceptCloser) {
    this._m3DropdownClosers.forEach(function (closeFn) {
      if (closeFn !== exceptCloser) closeFn();
    });
  },

  positionM3DropdownMenu: function (trigger, menu) {
    if (!trigger || !menu) return;
    if (typeof menu.getBoundingClientRect !== "function") return;
    if (typeof window === "undefined" || !window.innerWidth) return;

    menu.style.left = "";
    menu.style.right = "";
    menu.style.transform = "";
    menu.style.maxHeight = "";
    menu.classList.remove("bottom-full", "mb-2");
    menu.classList.add("top-full", "mt-2");

    var vw = window.innerWidth;
    var vh = window.innerHeight || 0;
    var pad = 8;
    var rect = menu.getBoundingClientRect();

    if (rect.right > vw - pad) {
      var shiftLeft = rect.right - (vw - pad);
      menu.style.transform = "translateX(" + -Math.round(shiftLeft) + "px)";
      rect = menu.getBoundingClientRect();
    }
    if (rect.left < pad) {
      var shiftRight = pad - rect.left;
      var currentShift = menu.style.transform
        ? parseFloat(menu.style.transform.replace(/[^-\d.]/g, "")) || 0
        : 0;
      menu.style.transform = "translateX(" + Math.round(currentShift + shiftRight) + "px)";
    }

    if (vh > 0 && typeof trigger.getBoundingClientRect === "function") {
      var triggerRect = trigger.getBoundingClientRect();
      var boundTop = 0;
      var boundBottom = vh;
      if (typeof window.getComputedStyle === "function") {
        var ancestor = trigger.parentElement;
        while (ancestor && ancestor !== document.body && ancestor !== document.documentElement) {
          var cs = window.getComputedStyle(ancestor);
          var oy = cs ? cs.overflowY || cs.overflow || "" : "";
          if (/^(auto|scroll|hidden|clip)$/.test(oy)) {
            if (typeof ancestor.getBoundingClientRect === "function") {
              var ancRect = ancestor.getBoundingClientRect();
              if (ancRect && ancRect.height > 0) {
                boundTop = Math.max(boundTop, ancRect.top);
                boundBottom = Math.min(boundBottom, ancRect.bottom);
              }
            }
            break;
          }
          ancestor = ancestor.parentElement;
        }
      }
      var spaceBelow = Math.max(0, boundBottom - triggerRect.bottom - pad);
      var spaceAbove = Math.max(0, triggerRect.top - boundTop - pad);
      if (rect.height > spaceBelow && spaceAbove > spaceBelow) {
        menu.classList.remove("top-full", "mt-2");
        menu.classList.add("bottom-full", "mb-2");
        if (rect.height > spaceAbove && spaceAbove > 0) {
          menu.style.maxHeight = Math.floor(spaceAbove) + "px";
        }
      } else if (rect.height > spaceBelow && spaceBelow > 0) {
        menu.style.maxHeight = Math.floor(spaceBelow) + "px";
      }
    }
  },

  resetM3DropdownMenuPosition: function (menu) {
    if (!menu) return;
    menu.style.left = "";
    menu.style.right = "";
    menu.style.transform = "";
    menu.style.maxHeight = "";
    menu.classList.remove("bottom-full", "mb-2");
    menu.classList.add("top-full", "mt-2");
  },

  initM3Dropdown: function (config) {
    if (!config) return null;
    var dropdown =
      typeof config.dropdown === "object" && config.dropdown
        ? config.dropdown
        : config.dropdownId
          ? document.getElementById(config.dropdownId)
          : null;
    if (!dropdown) return null;
    if (dropdown._m3DropdownController) return dropdown._m3DropdownController;

    var btn =
      config.btn ||
      (config.btnId ? document.getElementById(config.btnId) : null) ||
      dropdown.querySelector("[data-m3-dropdown-trigger]");
    var label =
      config.label ||
      (config.labelId ? document.getElementById(config.labelId) : null) ||
      dropdown.querySelector("[data-m3-dropdown-label]");
    var chevron =
      config.chevron ||
      (config.chevronId ? document.getElementById(config.chevronId) : null) ||
      dropdown.querySelector("[data-m3-dropdown-chevron]");
    var menu =
      config.menu ||
      (config.menuId ? document.getElementById(config.menuId) : null) ||
      dropdown.querySelector("[data-m3-dropdown-menu]");
    var hiddenInput =
      config.hiddenInput || dropdown.querySelector("[data-m3-dropdown-input]") || null;

    if (!btn || !menu) return null;

    var optionAttr =
      config.optionAttr ||
      (dropdown.dataset && dropdown.dataset.m3OptionAttr) ||
      "data-m3-option-value";
    var allowedValues = Array.isArray(config.allowedValues) ? config.allowedValues : null;
    var caseInsensitive = Boolean(config.caseInsensitive);
    var allowPlaceholder = Boolean(
      config.allowPlaceholder || (dropdown.dataset && dropdown.dataset.m3AllowPlaceholder === "1")
    );
    var fireOnReselect = Boolean(config.fireOnReselect);
    var onChange = typeof config.onChange === "function" ? config.onChange : null;

    function getOptions() {
      return Array.from(menu.querySelectorAll('[role="option"]'));
    }

    function readOptionValue(opt) {
      if (!opt) return "";
      var val = opt.getAttribute("data-m3-option-value");
      if (val === null || val === undefined) {
        val = opt.getAttribute(optionAttr);
      }
      return val === null || val === undefined ? "" : String(val);
    }

    function normalizeValue(val) {
      var s = val === null || val === undefined ? "" : String(val);
      return caseInsensitive ? s.toLowerCase() : s;
    }

    function resolveValidValue(val) {
      var norm = normalizeValue(val);
      if (allowedValues) {
        if (allowedValues.includes(norm)) return norm;
        if (config.defaultValue !== undefined) return normalizeValue(config.defaultValue);
        return allowedValues.length ? allowedValues[0] : "";
      }
      return norm;
    }

    function findSelectedIndex(options) {
      for (var i = 0; i < options.length; i++) {
        if (options[i].getAttribute("aria-selected") === "true") return i;
      }
      return -1;
    }

    function getSelectedIndex(options) {
      var found = findSelectedIndex(options);
      return found >= 0 ? found : 0;
    }

    var currentValue = "";
    var hasSelection = false;
    var activeIndex = 0;

    function setActiveFocus(idx, shouldFocus) {
      var options = getOptions();
      if (!options.length) return;
      activeIndex = Math.max(0, Math.min(idx, options.length - 1));
      var target = options[activeIndex];
      if (target && target.id) {
        menu.setAttribute("aria-activedescendant", target.id);
      }
      if (shouldFocus && target && typeof target.focus === "function") {
        try {
          target.focus({ preventScroll: true });
        } catch {
          target.focus();
        }
      }
      if (target && typeof target.scrollIntoView === "function") {
        try {
          target.scrollIntoView({ block: "nearest" });
        } catch {}
      }
    }

    function syncValue(val) {
      var options = getOptions();
      var isEmpty = val === "" || val === null || val === undefined;
      var resolved = isEmpty && allowPlaceholder ? "" : resolveValidValue(val);
      var matched = null;
      var matchedIdx = -1;
      if (!(isEmpty && allowPlaceholder)) {
        for (var i = 0; i < options.length; i++) {
          if (normalizeValue(readOptionValue(options[i])) === resolved) {
            matched = options[i];
            matchedIdx = i;
            break;
          }
        }
      }
      if (!matched && options.length && !allowPlaceholder) {
        matched = options[0];
        matchedIdx = 0;
        resolved = normalizeValue(readOptionValue(matched));
      }

      if (!matched && allowPlaceholder) {
        currentValue = "";
        hasSelection = false;
        activeIndex = 0;
        options.forEach(function (opt) {
          opt.setAttribute("aria-selected", "false");
          opt.classList.remove("bg-primary/15", "text-primary");
          opt.classList.add("text-on-surface", "hover:bg-surface-container-highest");
          var icon = opt.querySelector(".ion-md-checkmark");
          if (icon) icon.classList.add("hidden");
        });
        if (hiddenInput) {
          hiddenInput.value = "";
        }
        return;
      }

      currentValue = resolved;
      hasSelection = matchedIdx >= 0;
      activeIndex = matchedIdx >= 0 ? matchedIdx : 0;

      options.forEach(function (opt, idx) {
        var active = idx === matchedIdx;
        opt.setAttribute("aria-selected", active ? "true" : "false");
        opt.classList.toggle("bg-primary/15", active);
        opt.classList.toggle("text-primary", active);
        opt.classList.toggle("text-on-surface", !active);
        opt.classList.toggle("hover:bg-surface-container-highest", !active);
        var icon = opt.querySelector(".ion-md-checkmark");
        if (icon) icon.classList.toggle("hidden", !active);
        if (active && label) {
          var txt = opt.querySelector("[data-m3-option-label]") || opt.querySelector("span");
          if (txt) label.textContent = txt.textContent;
        }
      });

      if (hiddenInput) {
        var rawMatchedVal = matched ? readOptionValue(matched) : resolved;
        hiddenInput.value = rawMatchedVal;
      }
    }

    function isOpen() {
      return !menu.classList.contains("hidden");
    }

    function closeMenu(returnFocus) {
      if (!isOpen()) return;
      menu.classList.add("hidden");
      menu.removeAttribute("aria-activedescendant");
      btn.setAttribute("aria-expanded", "false");
      if (chevron) chevron.classList.remove("rotate-180");
      window.helpers.resetM3DropdownMenuPosition(menu);
      if (returnFocus && typeof btn.focus === "function") {
        btn.focus();
      }
    }

    function openMenu(focusIndex) {
      window.helpers.closeAllM3Dropdowns(closeWithoutFocus);
      menu.classList.remove("hidden");
      btn.setAttribute("aria-expanded", "true");
      if (chevron) chevron.classList.add("rotate-180");
      window.helpers.positionM3DropdownMenu(btn, menu);
      var options = getOptions();
      var idx = typeof focusIndex === "number" ? focusIndex : getSelectedIndex(options);
      setActiveFocus(idx, true);
    }

    function closeWithoutFocus() {
      closeMenu(false);
    }

    function selectOption(opt, returnFocus) {
      if (!opt) return;
      var raw = readOptionValue(opt);
      var prev = currentValue;
      var hadSelection = hasSelection;
      syncValue(raw);
      closeMenu(Boolean(returnFocus));
      if (hiddenInput && (!hadSelection || prev !== currentValue) && typeof Event === "function") {
        try {
          hiddenInput.dispatchEvent(new Event("change", { bubbles: true }));
        } catch {}
      }
      if (onChange && (fireOnReselect || !hadSelection || prev !== currentValue)) {
        onChange(currentValue, raw, opt);
      }
    }

    window.helpers._m3DropdownClosers.push(closeWithoutFocus);

    var initialValue =
      config.initialValue !== undefined
        ? config.initialValue
        : hiddenInput
          ? hiddenInput.value
          : undefined;
    if (allowPlaceholder) {
      if (initialValue !== undefined && initialValue !== "") {
        syncValue(initialValue);
      } else {
        var placeholderOpts = getOptions();
        var preselectedIdx = findSelectedIndex(placeholderOpts);
        if (preselectedIdx >= 0) {
          syncValue(readOptionValue(placeholderOpts[preselectedIdx]));
        } else {
          syncValue("");
        }
      }
    } else if (initialValue !== undefined) {
      syncValue(initialValue);
    } else {
      var opts = getOptions();
      var selectedIdx = getSelectedIndex(opts);
      syncValue(opts[selectedIdx] ? readOptionValue(opts[selectedIdx]) : "");
    }

    btn.addEventListener("click", function (e) {
      e.stopPropagation();
      if (isOpen()) {
        closeMenu(false);
      } else {
        openMenu();
      }
    });

    btn.addEventListener("keydown", function (e) {
      var options = getOptions();
      if (!options.length) return;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        openMenu(getSelectedIndex(options));
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        openMenu(getSelectedIndex(options));
      } else if (e.key === "Home") {
        e.preventDefault();
        openMenu(0);
      } else if (e.key === "End") {
        e.preventDefault();
        openMenu(options.length - 1);
      } else if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        if (isOpen()) {
          closeMenu(true);
        } else {
          openMenu(getSelectedIndex(options));
        }
      } else if (e.key === "Escape" && isOpen()) {
        e.preventDefault();
        e.stopPropagation();
        closeMenu(true);
      }
    });

    menu.addEventListener("click", function (e) {
      var opt = e.target && e.target.closest ? e.target.closest('[role="option"]') : null;
      if (!opt || !menu.contains(opt)) return;
      e.stopPropagation();
      selectOption(opt, true);
    });

    menu.addEventListener("keydown", function (e) {
      var options = getOptions();
      if (!options.length) return;
      var focusedIdx = options.indexOf(document.activeElement);
      if (focusedIdx < 0) focusedIdx = activeIndex;

      if (e.key === "ArrowDown") {
        e.preventDefault();
        setActiveFocus(Math.min(focusedIdx + 1, options.length - 1), true);
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setActiveFocus(Math.max(focusedIdx - 1, 0), true);
      } else if (e.key === "Home") {
        e.preventDefault();
        setActiveFocus(0, true);
      } else if (e.key === "End") {
        e.preventDefault();
        setActiveFocus(options.length - 1, true);
      } else if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        selectOption(options[focusedIdx], true);
      } else if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        closeMenu(true);
      } else if (e.key === "Tab") {
        closeMenu(false);
      }
    });

    document.addEventListener("click", function (e) {
      if (isOpen() && !dropdown.contains(e.target)) {
        closeMenu(false);
      }
    });

    var controller = {
      getValue: function () {
        return currentValue;
      },
      setValue: function (val) {
        syncValue(val);
      },
      open: function () {
        openMenu();
      },
      close: function (returnFocus) {
        closeMenu(Boolean(returnFocus));
      },
      isOpen: isOpen,
    };
    dropdown._m3DropdownController = controller;
    return controller;
  },

  initAutoM3Dropdowns: function (root) {
    var scope = root || document;
    if (!scope || typeof scope.querySelectorAll !== "function") return;
    scope.querySelectorAll('[data-m3-dropdown-auto="1"]').forEach(function (el) {
      var opts = { dropdown: el };
      if (el.dataset && el.dataset.m3DropdownNav === "1") {
        opts.onChange = function (val) {
          var target = typeof val === "string" ? val.trim() : "";
          if (target.startsWith("/") && !target.startsWith("//")) {
            window.location.assign(target);
          }
        };
      }
      window.helpers.initM3Dropdown(opts);
    });
    scope.querySelectorAll("[data-collapse-toggle]").forEach(function (btn) {
      if (btn._mikuCollapseBound) return;
      btn._mikuCollapseBound = true;
      btn.addEventListener("click", function () {
        var targetId =
          btn.getAttribute("data-collapse-toggle") || btn.getAttribute("aria-controls");
        if (!targetId) return;
        var target = document.getElementById(targetId);
        if (!target) return;
        var willOpen = target.classList.contains("hidden");
        target.classList.toggle("hidden", !willOpen);
        btn.setAttribute("aria-expanded", willOpen ? "true" : "false");
      });
    });
    window.helpers.initPlaylistToolbars(scope);
  },

  scrollActivePlaylistItem: function (container) {
    if (!container || typeof container.querySelectorAll !== "function") return false;
    var panels = Array.prototype.slice.call(container.querySelectorAll("[data-playlist-panel]"));
    var activePanel = panels.find(function (p) {
      return !p.hidden && !p.classList.contains("hidden");
    });
    var searchScope = activePanel || container;
    var activeItem = searchScope.querySelector('[data-playlist-item][aria-current="page"]');
    if (!activeItem || activeItem.classList.contains("hidden")) return false;
    var list =
      typeof activeItem.closest === "function" ? activeItem.closest("[data-playlist-list]") : null;
    if (list && typeof list.scrollTop === "number" && typeof activeItem.offsetTop === "number") {
      var targetTop =
        activeItem.offsetTop - Math.max(0, (list.clientHeight - activeItem.offsetHeight) / 2);
      list.scrollTop = Math.max(0, targetTop);
      return true;
    }
    if (typeof activeItem.scrollIntoView === "function") {
      try {
        activeItem.scrollIntoView({ block: "nearest" });
      } catch {
        activeItem.scrollIntoView();
      }
      return true;
    }
    return false;
  },

  initPlaylistToolbars: function (root) {
    var scope = root || document;
    if (!scope || typeof scope.querySelectorAll !== "function") return;
    scope.querySelectorAll("[data-playlist-content]").forEach(function (pl) {
      if (pl._mikuPlaylistBound) return;
      pl._mikuPlaylistBound = true;

      var searchInput = pl.querySelector("[data-playlist-search]");
      var clearBtn = pl.querySelector("[data-playlist-search-clear]");
      var reverseBtn = pl.querySelector("[data-playlist-reverse]");
      var jumpBtn = pl.querySelector("[data-playlist-jump]");
      var emptyMsg = pl.querySelector("[data-playlist-empty]");

      function getActivePanel() {
        var panels = Array.prototype.slice.call(pl.querySelectorAll("[data-playlist-panel]"));
        return (
          panels.find(function (p) {
            return !p.hidden && !p.classList.contains("hidden");
          }) ||
          panels[0] ||
          pl
        );
      }

      function applyFilter() {
        var query = searchInput
          ? String(searchInput.value || "")
              .trim()
              .toLowerCase()
          : "";
        if (clearBtn) {
          clearBtn.classList.toggle("hidden", !query);
        }
        var panel = getActivePanel();
        var items = Array.prototype.slice.call(panel.querySelectorAll("[data-playlist-item]"));
        var visible = 0;
        items.forEach(function (item) {
          var hay = (item.dataset.playlistSearchText || item.textContent || "").toLowerCase();
          var ok = !query || hay.indexOf(query) !== -1;
          item.classList.toggle("hidden", !ok);
          if (ok) visible += 1;
        });
        panel.querySelectorAll("[data-playlist-section]").forEach(function (sec) {
          var anyVis = Array.prototype.some.call(
            sec.querySelectorAll("[data-playlist-item]"),
            function (it) {
              return !it.classList.contains("hidden");
            }
          );
          sec.classList.toggle("hidden", !anyVis);
        });
        if (emptyMsg) {
          emptyMsg.classList.toggle("hidden", visible > 0 || items.length === 0);
        }
      }

      if (searchInput) {
        searchInput.addEventListener("input", applyFilter);
      }
      if (clearBtn && searchInput) {
        clearBtn.addEventListener("click", function () {
          searchInput.value = "";
          applyFilter();
          searchInput.focus();
        });
      }
      if (reverseBtn) {
        reverseBtn.addEventListener("click", function () {
          var reversed = reverseBtn.getAttribute("aria-pressed") !== "true";
          reverseBtn.setAttribute("aria-pressed", reversed ? "true" : "false");
          reverseBtn.classList.toggle("bg-primary/15", reversed);
          reverseBtn.classList.toggle("text-primary", reversed);
          pl.querySelectorAll("[data-playlist-list]").forEach(function (list) {
            var directChildren = Array.prototype.slice.call(list.children || []);
            var sections = directChildren.filter(function (c) {
              return c.hasAttribute && c.hasAttribute("data-playlist-section");
            });
            if (sections.length) {
              sections.reverse().forEach(function (sec) {
                var secChildren = Array.prototype.slice.call(sec.children || []);
                var heading = secChildren.find(function (c) {
                  return c.hasAttribute && c.hasAttribute("data-playlist-section-heading");
                });
                var secItems = secChildren.filter(function (c) {
                  return c.hasAttribute && c.hasAttribute("data-playlist-item");
                });
                secItems.reverse();
                if (heading) sec.appendChild(heading);
                secItems.forEach(function (it) {
                  sec.appendChild(it);
                });
                list.appendChild(sec);
              });
            } else {
              var listItems = directChildren.filter(function (c) {
                return c.hasAttribute && c.hasAttribute("data-playlist-item");
              });
              listItems.reverse().forEach(function (it) {
                list.appendChild(it);
              });
            }
          });
        });
      }
      if (jumpBtn) {
        jumpBtn.addEventListener("click", function () {
          if (searchInput && searchInput.value) {
            searchInput.value = "";
            applyFilter();
          }
          window.helpers.scrollActivePlaylistItem(pl);
        });
      }

      pl.addEventListener("miku:playlist-tab-change", applyFilter);
      window.helpers.scrollActivePlaylistItem(pl);
    });
  },

  getFocusableElements: function (container) {
    if (!container || typeof container.querySelectorAll !== "function") return [];
    var nodes = container.querySelectorAll(
      "a[href], button:not([disabled]), input:not([disabled]), " +
        'select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
    );
    return Array.prototype.filter.call(nodes, function (el) {
      if (el.hidden || el.offsetParent === null) return false;
      if (typeof el.closest === "function" && el.closest(".hidden")) return false;
      if (typeof el.getAttribute === "function" && el.getAttribute("role") === "option") {
        return false;
      }
      return true;
    });
  },

  _activeOverlays: new Map(),
  _scrollLockCount: 0,

  registerOverlay: function (owner, options) {
    if (!owner) return;
    if (this._activeOverlays.has(owner)) return;
    var lockScroll = !(options && options.lockScroll === false);
    this._activeOverlays.set(owner, { lockScroll: lockScroll });
    if (lockScroll) {
      this._scrollLockCount += 1;
      if (
        this._scrollLockCount === 1 &&
        typeof document !== "undefined" &&
        document.documentElement
      ) {
        document.documentElement.setAttribute("data-miku-scroll-locked", "true");
      }
    }
  },

  unregisterOverlay: function (owner) {
    if (!owner || !this._activeOverlays.has(owner)) return;
    var entry = this._activeOverlays.get(owner);
    this._activeOverlays.delete(owner);
    if (entry && entry.lockScroll) {
      this._scrollLockCount = Math.max(0, this._scrollLockCount - 1);
      if (
        this._scrollLockCount === 0 &&
        typeof document !== "undefined" &&
        document.documentElement
      ) {
        document.documentElement.removeAttribute("data-miku-scroll-locked");
      }
    }
  },

  hasActiveOverlay: function () {
    if (this._activeOverlays.size === 0) return false;
    var stale = [];
    this._activeOverlays.forEach(function (_entry, owner) {
      if (owner && typeof owner === "object" && owner.isConnected === false) {
        stale.push(owner);
      }
    });
    for (var i = 0; i < stale.length; i++) {
      this.unregisterOverlay(stale[i]);
    }
    return this._activeOverlays.size > 0;
  },

  getScrollLockCount: function () {
    return this._scrollLockCount;
  },

  bindModalDialog: function (config) {
    if (!config || !config.backdrop || !config.dialog) return null;
    var backdrop = config.backdrop;
    var dialog = config.dialog;
    var isOpen =
      typeof config.isOpen === "function"
        ? config.isOpen
        : function () {
            return !backdrop.classList.contains("hidden");
          };
    var onClose = typeof config.onClose === "function" ? config.onClose : function () {};
    var onBeforeEscape = typeof config.onBeforeEscape === "function" ? config.onBeforeEscape : null;
    var stopKeydownPropagation = config.stopKeydownPropagation !== false;
    var lockScroll = config.lockScroll !== false;

    function notifyOpen() {
      window.helpers.registerOverlay(backdrop, { lockScroll: lockScroll });
    }

    function notifyClose() {
      window.helpers.unregisterOverlay(backdrop);
    }

    function handleBackdropClick(event) {
      if (event.target === backdrop) {
        onClose();
      }
    }

    function handleKeydown(event) {
      if (!isOpen()) return;
      if (event.key === "Escape") {
        if (onBeforeEscape && onBeforeEscape(event) === true) {
          event.preventDefault();
          return;
        }
        event.preventDefault();
        onClose();
        return;
      }
      if (event.key !== "Tab") return;

      var controls = window.helpers.getFocusableElements(dialog);
      if (!controls.length) {
        event.preventDefault();
        if (typeof dialog.focus === "function") {
          dialog.focus();
        }
        return;
      }
      var first = controls[0];
      var last = controls[controls.length - 1];
      if (!dialog.contains(document.activeElement)) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      } else if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }

    function handleDialogKeydown(event) {
      if (!isOpen()) return;
      if (typeof event.stopPropagation === "function") {
        event.stopPropagation();
      }
      handleKeydown(event);
    }

    backdrop.addEventListener("click", handleBackdropClick);
    if (stopKeydownPropagation) {
      dialog.addEventListener("keydown", handleDialogKeydown);
    }
    document.addEventListener("keydown", handleKeydown);

    return {
      notifyOpen: notifyOpen,
      notifyClose: notifyClose,
      destroy: function () {
        notifyClose();
        backdrop.removeEventListener("click", handleBackdropClick);
        if (stopKeydownPropagation) {
          dialog.removeEventListener("keydown", handleDialogKeydown);
        }
        document.removeEventListener("keydown", handleKeydown);
      },
    };
  },

  formatDuration: function (value, options) {
    var opts = options || {};
    var padHours = Boolean(opts.padHours);
    var padMinutes = Boolean(opts.padMinutes);
    var invalidFallback =
      typeof opts.invalidFallback === "string"
        ? opts.invalidFallback
        : padMinutes
          ? "00:00"
          : "0:00";
    if (value === null || value === undefined || value === "" || typeof value === "boolean") {
      return invalidFallback;
    }
    if (typeof value === "string" && value.indexOf(":") !== -1) {
      return value;
    }
    var num = typeof value === "number" ? value : Number(value);
    if (!Number.isFinite(num) || num < 0 || (opts.allowZero === false && num === 0)) {
      return invalidFallback;
    }
    var total = Math.floor(num);
    var hrs = Math.floor(total / 3600);
    var mins = Math.floor((total % 3600) / 60);
    var secs = total % 60;
    var paddedSecs = secs < 10 ? "0" + secs : String(secs);
    if (hrs > 0) {
      var hrsStr = padHours && hrs < 10 ? "0" + hrs : String(hrs);
      var minsStr = mins < 10 ? "0" + mins : String(mins);
      return hrsStr + ":" + minsStr + ":" + paddedSecs;
    }
    var minOut = padMinutes && mins < 10 ? "0" + mins : String(mins);
    return minOut + ":" + paddedSecs;
  },

  formatRelativeTime: function (input, options) {
    var opts = options || {};
    var ms = 0;
    if (input instanceof Date) {
      ms = input.getTime();
    } else if (typeof input === "number") {
      if (Number.isFinite(input) && input > 0) {
        if (opts.unit === "seconds") {
          ms = input * 1000;
        } else if (opts.unit === "ms") {
          ms = input;
        } else {
          ms = input < 1e11 ? input * 1000 : input;
        }
      }
    } else if (typeof input === "string" && input.trim()) {
      var parsed = Date.parse(input);
      if (Number.isFinite(parsed) && parsed > 0) {
        ms = parsed;
      }
    }
    if (!Number.isFinite(ms) || ms <= 0) return "";
    var now = typeof opts.now === "number" && Number.isFinite(opts.now) ? opts.now : Date.now();
    var diffSec = Math.max(0, Math.floor((now - ms) / 1000));
    if (diffSec < 60) return window.I18n.t("Just now");
    var diffMin = Math.floor(diffSec / 60);
    if (diffMin < 60) return window.I18n.t("%(count)s min ago", { count: diffMin });
    var diffHr = Math.floor(diffMin / 60);
    if (diffHr < 24) return window.I18n.t("%(count)s hr ago", { count: diffHr });
    var diffDay = Math.floor(diffHr / 24);
    if (diffDay === 1) return window.I18n.t("Yesterday");
    if (diffDay < 30) return window.I18n.t("%(count)s days ago", { count: diffDay });
    try {
      return new Date(ms).toLocaleDateString();
    } catch {
      return "";
    }
  },

  getInitial: function (label) {
    var trimmed = String(label || "").trim();
    if (!trimmed) return "?";
    var first = Array.from(trimmed)[0] || "?";
    return first.toUpperCase();
  },

  copyToClipboard: function (text) {
    function fallbackCopy(value) {
      var ta = null;
      try {
        ta = document.createElement("textarea");
        ta.value = value;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.top = "-9999px";
        ta.style.left = "-9999px";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.focus();
        ta.select();
        var ok = typeof document.execCommand === "function" && document.execCommand("copy");
        return Boolean(ok);
      } catch {
        return false;
      } finally {
        if (ta && ta.parentNode) {
          ta.parentNode.removeChild(ta);
        }
      }
    }

    if (
      typeof navigator !== "undefined" &&
      navigator.clipboard &&
      typeof navigator.clipboard.writeText === "function" &&
      (typeof window === "undefined" || window.isSecureContext !== false)
    ) {
      return navigator.clipboard.writeText(text).then(
        function () {
          return true;
        },
        function () {
          return fallbackCopy(text);
        }
      );
    }
    return Promise.resolve(fallbackCopy(text));
  },

  triggerBlobDownload: function (filename, content, mimeType) {
    var blob = new Blob([content], { type: mimeType || "application/octet-stream" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () {
      URL.revokeObjectURL(url);
    }, 1000);
  },

  createScrollPaginator: function (config) {
    var cfg = config && typeof config === "object" ? config : {};
    var grid = cfg.grid || null;
    var paginationContainer = cfg.paginationContainer || null;
    var scrollSentinel = cfg.scrollSentinel || null;
    var loadMoreBtn = cfg.loadMoreBtn || null;
    var renderItem = typeof cfg.renderItem === "function" ? cfg.renderItem : null;
    var getKey = typeof cfg.getKey === "function" ? cfg.getKey : null;
    var onRender = typeof cfg.onRender === "function" ? cfg.onRender : null;
    var pageSize =
      typeof cfg.pageSize === "number" && cfg.pageSize > 0 ? Math.floor(cfg.pageSize) : 40;
    var rootMargin =
      typeof cfg.rootMargin === "string" && cfg.rootMargin ? cfg.rootMargin : "200px 0px";

    var items = [];
    var renderedCount = 0;
    var renderedKeys = [];
    var nodeByKey = new Map();
    var observer = null;

    function disconnect() {
      if (observer) {
        observer.disconnect();
        observer = null;
      }
    }

    function updateControls() {
      var hasMore = renderedCount < items.length;
      if (paginationContainer) {
        paginationContainer.classList.toggle("hidden", !hasMore);
        paginationContainer.classList.toggle("flex", hasMore);
      }
      if (loadMoreBtn) {
        loadMoreBtn.hidden = !hasMore;
      }
      if (!hasMore) {
        disconnect();
      }
    }

    function appendNextPage(count) {
      if (!grid || !renderItem || renderedCount >= items.length) {
        updateControls();
        return 0;
      }
      var batchSize = count && count > 0 ? count : pageSize;
      var nextEnd = Math.min(renderedCount + batchSize, items.length);
      var container =
        typeof document !== "undefined" && typeof document.createDocumentFragment === "function"
          ? document.createDocumentFragment()
          : grid;
      for (var i = renderedCount; i < nextEnd; i += 1) {
        var node = renderItem(items[i], i);
        if (getKey) {
          var key = getKey(items[i], i);
          renderedKeys.push(key);
          nodeByKey.set(key, node);
        }
        container.appendChild(node);
      }
      if (container !== grid) {
        grid.appendChild(container);
      }
      var appended = nextEnd - renderedCount;
      renderedCount = nextEnd;
      updateControls();
      if (onRender && appended > 0) onRender();
      return appended;
    }

    function setupObserver() {
      disconnect();
      if (renderedCount >= items.length) return;
      if (!scrollSentinel || typeof IntersectionObserver !== "function") return;
      observer = new IntersectionObserver(
        function (entries) {
          if (
            entries.some(function (entry) {
              return entry.isIntersecting;
            })
          ) {
            appendNextPage();
          }
        },
        { rootMargin: rootMargin }
      );
      observer.observe(scrollSentinel);
    }

    function reset(nextItems, initialCount) {
      items = Array.isArray(nextItems) ? nextItems : [];
      renderedCount = 0;
      renderedKeys = [];
      nodeByKey.clear();
      disconnect();
      if (grid) {
        grid.innerHTML = "";
      }
      if (!items.length) {
        updateControls();
        return 0;
      }
      var initialBatch = initialCount && initialCount > pageSize ? initialCount : pageSize;
      var appended = appendNextPage(initialBatch);
      setupObserver();
      return appended;
    }

    function update(nextItems, preserveCount) {
      if (!getKey || !grid || !renderItem) {
        return reset(nextItems, preserveCount);
      }
      items = Array.isArray(nextItems) ? nextItems : [];
      if (!items.length) {
        if (renderedKeys.length > 0 || (grid.children && grid.children.length > 0)) {
          grid.innerHTML = "";
        }
        renderedKeys = [];
        nodeByKey.clear();
        renderedCount = 0;
        disconnect();
        updateControls();
        return 0;
      }
      var desiredCount = preserveCount && preserveCount > pageSize ? preserveCount : pageSize;
      var targetCount = Math.min(items.length, desiredCount);
      var nextKeys = new Array(targetCount);
      for (var i = 0; i < targetCount; i += 1) {
        nextKeys[i] = getKey(items[i], i);
      }

      var unchanged = nextKeys.length === renderedKeys.length;
      if (unchanged) {
        for (var j = 0; j < nextKeys.length; j += 1) {
          if (nextKeys[j] !== renderedKeys[j]) {
            unchanged = false;
            break;
          }
        }
      }
      if (unchanged) {
        renderedCount = targetCount;
        updateControls();
        if (renderedCount < items.length && !observer) {
          setupObserver();
        }
        return renderedCount;
      }

      var nextKeySet = new Set(nextKeys);
      nodeByKey.forEach(function (node, key) {
        if (!nextKeySet.has(key)) {
          if (node && node.parentNode === grid && typeof grid.removeChild === "function") {
            grid.removeChild(node);
          }
          nodeByKey.delete(key);
        }
      });

      var keptNodes = new Set(nodeByKey.values());
      if (grid.children && typeof grid.removeChild === "function") {
        for (var c = grid.children.length - 1; c >= 0; c -= 1) {
          var child = grid.children[c];
          if (!keptNodes.has(child)) {
            grid.removeChild(child);
          }
        }
      }

      for (var idx = 0; idx < targetCount; idx += 1) {
        var itemKey = nextKeys[idx];
        var itemNode = nodeByKey.get(itemKey);
        if (!itemNode) {
          itemNode = renderItem(items[idx], idx);
          nodeByKey.set(itemKey, itemNode);
        }
        var refNode = grid.children ? grid.children[idx] || null : null;
        if (refNode !== itemNode) {
          if (typeof grid.insertBefore === "function") {
            grid.insertBefore(itemNode, refNode);
          } else {
            grid.appendChild(itemNode);
          }
        }
      }

      renderedKeys = nextKeys;
      renderedCount = targetCount;
      updateControls();
      setupObserver();
      if (onRender) onRender();
      return renderedCount;
    }

    if (loadMoreBtn && typeof loadMoreBtn.addEventListener === "function") {
      loadMoreBtn.addEventListener("click", function () {
        appendNextPage();
      });
    }

    return {
      reset: reset,
      update: update,
      appendNextPage: appendNextPage,
      disconnect: disconnect,
      updateControls: updateControls,
      getRenderedCount: function () {
        return renderedCount;
      },
    };
  },

  normalizeMediaId: function (raw) {
    var s = String(raw || "").trim();
    if (!s) return "";
    if (/^BV[0-9A-Za-z]{10}$/i.test(s)) {
      return "BV" + s.slice(2);
    }
    if (/^(?:av|au|am|ep|ss)\d{1,20}$/i.test(s)) {
      return s.slice(0, 2).toLowerCase() + s.slice(2);
    }
    return "";
  },

  buildWatchUrl: function (id, opts) {
    var options = opts && typeof opts === "object" ? opts : {};
    var fallback = typeof options.invalidFallback === "string" ? options.invalidFallback : "";
    var normalized = window.helpers.normalizeMediaId(id);
    if (!normalized) return fallback;
    var safeIdx =
      Number.isFinite(Number(options.idx)) && Number(options.idx) > 0
        ? Math.floor(Number(options.idx))
        : 0;
    var isAudio = Boolean(options.isAudio);
    var ato = Boolean(options.ato);
    if (normalized.startsWith("ss")) {
      return "/bangumi/play/" + encodeURIComponent(normalized);
    }
    var params = [];
    if (isAudio) params.push("listen=1");
    if (ato) params.push("ato=1");
    var query = params.length ? "?" + params.join("&") : "";
    if (normalized.startsWith("ep")) {
      return "/bangumi/play/" + encodeURIComponent(normalized) + query;
    }
    if (normalized.startsWith("au")) {
      return "/audio/" + encodeURIComponent(normalized) + (ato ? "?ato=1" : "");
    }
    if (normalized.startsWith("am")) {
      return (
        "/audio_list/" +
        encodeURIComponent(normalized) +
        (safeIdx > 0 ? ":" + safeIdx : "") +
        (ato ? "?ato=1" : "")
      );
    }
    return "/video/" + encodeURIComponent(normalized) + (safeIdx > 0 ? ":" + safeIdx : "") + query;
  },

  danmakuSettings: (function () {
    var KEYS = {
      SETTINGS: "miku_danmaku_settings",
      PREFS: "miku_danmaku_prefs",
      LEGACY_SIZE: "miku_danmaku_size",
    };
    var SIZES = [
      { key: "0.8", scale: 0.8 },
      { key: "1", scale: 1 },
      { key: "1.25", scale: 1.25 },
    ];
    var AREAS = [25, 50, 75, 100];
    var SPEEDS = {
      slow: 96,
      normal: 144,
      fast: 216,
    };
    var DEFAULT_SIZE_KEY = "0.8";

    function storageGet(key) {
      try {
        return typeof localStorage !== "undefined" ? localStorage.getItem(key) : null;
      } catch {
        return null;
      }
    }

    function storageSet(key, value) {
      try {
        if (typeof localStorage !== "undefined") {
          localStorage.setItem(key, value);
        }
      } catch {}
    }

    function normalizeKeywordLists(list) {
      if (!Array.isArray(list)) return { keywords: [], keywordsLower: [] };
      var seen = new Set();
      var out = [];
      var lowerOut = [];
      for (var i = 0; i < list.length; i += 1) {
        if (typeof list[i] !== "string") continue;
        var trimmed = list[i].trim();
        if (!trimmed) continue;
        var lower = trimmed.toLowerCase();
        if (seen.has(lower)) continue;
        seen.add(lower);
        out.push(trimmed);
        lowerOut.push(lower);
      }
      return { keywords: out, keywordsLower: lowerOut };
    }

    function normalize(raw, legacySize) {
      var obj = raw && typeof raw === "object" ? raw : {};
      var rawSize = typeof obj.size === "string" ? obj.size : legacySize;
      var validSize = SIZES.some(function (entry) {
        return entry.key === rawSize;
      })
        ? rawSize
        : DEFAULT_SIZE_KEY;
      var rawOpacity = Number(obj.opacity);
      var opacity = Number.isFinite(rawOpacity)
        ? Math.min(100, Math.max(10, Math.round(rawOpacity)))
        : 100;
      var rawArea = Number(obj.area);
      var area = AREAS.includes(rawArea) ? rawArea : 100;
      var speed = Object.prototype.hasOwnProperty.call(SPEEDS, obj.speed) ? obj.speed : "normal";
      var rawTypes = obj.types && typeof obj.types === "object" ? obj.types : {};
      var scrollEnabled =
        rawTypes.scrolling !== undefined ? rawTypes.scrolling !== false : rawTypes.scroll !== false;
      var kwLists = normalizeKeywordLists(
        Array.isArray(obj.keywords)
          ? obj.keywords
          : Array.isArray(obj.blockedKeywords)
            ? obj.blockedKeywords
            : []
      );
      var normalized = {
        version: 1,
        enabled: obj.enabled !== false,
        showHeatmap: obj.showHeatmap !== false,
        opacity: opacity,
        area: area,
        speed: speed,
        size: validSize,
        types: {
          scrolling: scrollEnabled,
          scroll: scrollEnabled,
          top: rawTypes.top !== false,
          bottom: rawTypes.bottom !== false,
          colored: rawTypes.colored !== false,
        },
        keywords: kwLists.keywords,
        blockedKeywords: kwLists.keywords.slice(),
      };
      Object.defineProperty(normalized, "keywordsLower", {
        value: kwLists.keywordsLower,
        enumerable: false,
        configurable: true,
      });
      return normalized;
    }

    function save(settings) {
      var normalized = normalize(settings, null);
      var serialized = JSON.stringify(normalized);
      storageSet(KEYS.SETTINGS, serialized);
      storageSet(KEYS.PREFS, serialized);
      return normalized;
    }

    function load() {
      var rawStr = storageGet(KEYS.SETTINGS) || storageGet(KEYS.PREFS);
      var legacySize = storageGet(KEYS.LEGACY_SIZE);
      var parsed = null;
      if (rawStr) {
        try {
          parsed = JSON.parse(rawStr);
        } catch {
          parsed = null;
        }
      }
      var normalized = normalize(parsed, legacySize);
      if (
        !parsed &&
        legacySize &&
        SIZES.some(function (entry) {
          return entry.key === legacySize;
        })
      ) {
        var serialized = JSON.stringify(normalized);
        storageSet(KEYS.SETTINGS, serialized);
        storageSet(KEYS.PREFS, serialized);
      }
      return normalized;
    }

    function isStorageKey(key) {
      return key === KEYS.SETTINGS || key === KEYS.PREFS;
    }

    return {
      KEYS: KEYS,
      SIZES: SIZES,
      AREAS: AREAS,
      SPEEDS: SPEEDS,
      DEFAULT_SIZE_KEY: DEFAULT_SIZE_KEY,
      normalizeKeywordLists: normalizeKeywordLists,
      normalize: normalize,
      load: load,
      save: save,
      isStorageKey: isStorageKey,
    };
  })(),

  _scriptPromises: new Map(),

  getAssetVersion: function () {
    if (typeof window !== "undefined" && window.asset_version) {
      return String(window.asset_version);
    }
    if (typeof document !== "undefined" && typeof document.querySelector === "function") {
      var meta = document.querySelector('meta[name="asset-version"]');
      var content =
        meta && typeof meta.getAttribute === "function" ? meta.getAttribute("content") : "";
      if (content) return String(content);
      var script = document.querySelector('script[src*="themes.js"], script[src*="?v="]');
      if (script && script.src) {
        var match = String(script.src).match(/[?&]v=([^&#]+)/);
        if (match) {
          try {
            return decodeURIComponent(match[1]);
          } catch {
            return match[1];
          }
        }
      }
    }
    return "";
  },

  getCspNonce: function () {
    if (typeof document === "undefined" || typeof document.querySelector !== "function") {
      return "";
    }
    var meta = document.querySelector('meta[name="csp-nonce"]');
    return (
      (meta && typeof meta.getAttribute === "function" ? meta.getAttribute("content") : "") || ""
    );
  },

  versionedUrl: function (basePath) {
    if (!basePath) return "";
    var version = window.helpers.getAssetVersion();
    if (!version) return basePath;
    var sep = basePath.indexOf("?") >= 0 ? "&" : "?";
    return basePath + sep + "v=" + encodeURIComponent(version);
  },

  isDanmakuEnabled: function () {
    var savedLegacy = null;
    try {
      savedLegacy = localStorage.getItem("miku_player_danmaku");
    } catch {}
    if (savedLegacy === "0") return false;
    if (savedLegacy === "1") return true;
    if (
      window.helpers &&
      window.helpers.danmakuSettings &&
      typeof window.helpers.danmakuSettings.load === "function"
    ) {
      return window.helpers.danmakuSettings.load().enabled !== false;
    }
    return true;
  },

  loadScript: function (key, src, options) {
    var opts = options && typeof options === "object" ? options : {};
    var isReady = typeof opts.isReady === "function" ? opts.isReady : null;
    var getResult = typeof opts.getResult === "function" ? opts.getResult : null;
    if (isReady && isReady()) {
      return Promise.resolve(getResult ? getResult() : undefined);
    }
    var cacheKey = String(key || src || "");
    var promises = window.helpers._scriptPromises;
    var existing = promises.get(cacheKey);
    if (existing) {
      return existing;
    }
    if (!src || typeof document === "undefined" || typeof document.createElement !== "function") {
      return Promise.reject(
        new Error(opts.loadErrorMessage || "Cannot load script: " + (cacheKey || "unknown"))
      );
    }
    var target = document.head || document.body || document.documentElement;
    if (!target || typeof target.appendChild !== "function") {
      return Promise.reject(new Error("No DOM container to load " + src));
    }
    var script = document.createElement("script");
    script.src = src;
    if (opts.async) script.async = true;
    if (opts.defer) script.defer = true;
    var nonce = window.helpers.getCspNonce();
    if (nonce) script.nonce = nonce;

    var handleErrorRef = null;
    var promise = new Promise(function (resolve, reject) {
      var settled = false;
      function cleanup() {
        script.onload = null;
        script.onerror = null;
        if (typeof script.removeEventListener === "function") {
          script.removeEventListener("load", handleLoad);
          script.removeEventListener("error", handleError);
        }
      }
      function handleLoad() {
        if (settled) return;
        settled = true;
        cleanup();
        if (isReady && !isReady()) {
          if (promises.get(cacheKey) === promise) promises.delete(cacheKey);
          if (typeof script.remove === "function") script.remove();
          reject(
            new Error(opts.notReadyMessage || "Script " + cacheKey + " loaded without readiness")
          );
          return;
        }
        resolve(getResult ? getResult() : undefined);
      }
      function handleError(err) {
        if (settled) return;
        settled = true;
        cleanup();
        if (promises.get(cacheKey) === promise) promises.delete(cacheKey);
        if (typeof script.remove === "function") script.remove();
        reject(
          err instanceof Error ? err : new Error(opts.loadErrorMessage || "Failed to load " + src)
        );
      }
      handleErrorRef = handleError;
      script.onload = handleLoad;
      script.onerror = handleError;
      if (typeof script.addEventListener === "function") {
        script.addEventListener("load", handleLoad);
        script.addEventListener("error", handleError);
      }
    });
    promises.set(cacheKey, promise);
    try {
      target.appendChild(script);
    } catch (err) {
      if (handleErrorRef) handleErrorRef(err);
    }
    return promise;
  },

  createRafScheduler: function (callback, options) {
    const signal = options && options.signal ? options.signal : null;
    let rafId = null;

    function getRaf() {
      if (typeof requestAnimationFrame === "function") return requestAnimationFrame;
      if (typeof window !== "undefined" && typeof window.requestAnimationFrame === "function") {
        return window.requestAnimationFrame.bind(window);
      }
      if (
        typeof globalThis !== "undefined" &&
        typeof globalThis.requestAnimationFrame === "function"
      ) {
        return globalThis.requestAnimationFrame.bind(globalThis);
      }
      return null;
    }

    function getCancelRaf() {
      if (typeof cancelAnimationFrame === "function") return cancelAnimationFrame;
      if (typeof window !== "undefined" && typeof window.cancelAnimationFrame === "function") {
        return window.cancelAnimationFrame.bind(window);
      }
      if (
        typeof globalThis !== "undefined" &&
        typeof globalThis.cancelAnimationFrame === "function"
      ) {
        return globalThis.cancelAnimationFrame.bind(globalThis);
      }
      return null;
    }

    function cancel() {
      if (rafId !== null) {
        const cancelRaf = getCancelRaf();
        if (cancelRaf) cancelRaf(rafId);
        rafId = null;
      }
    }

    if (signal && typeof signal.addEventListener === "function") {
      signal.addEventListener("abort", cancel, { once: true });
    }

    function schedule() {
      if (signal && signal.aborted) return;
      const raf = getRaf();
      if (!raf) {
        callback();
        return;
      }
      if (rafId !== null) return;
      let ranSync = false;
      const id = raf(function () {
        ranSync = true;
        rafId = null;
        if (signal && signal.aborted) return;
        callback();
      });
      rafId = ranSync ? null : (id ?? null);
    }

    schedule.cancel = cancel;
    return schedule;
  },

  sanitizeText: function (value, maxLen) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/\p{Cc}/gu, "")
      .trim()
      .slice(0, maxLen || 120);
  },
};

// Minimal gettext-style lookup against the server-injected catalog
// (templates/themes/modern/base.html: window.I18N = {locale, msgs} from PO
// via tools/po2json.py; plain {msgid: msgstr} strings, plural entries as
// form arrays under the singular msgid, plus a __plural metadata entry).
// Reads window.I18N lazily at call time, so script order (this file loads
// BEFORE the injection) does not matter. Empty/missing msgstr falls back
// to the English msgid. No external deps. NOTE: window.I18n (helper) and
// window.I18N (catalog) are intentionally different globals — do not
// merge them.
window.I18n = window.I18n || {
  _catalog: function () {
    return (window.I18N && window.I18N.msgs) || {};
  },
  _fill: function (s, vars) {
    if (vars) {
      Object.keys(vars).forEach(function (k) {
        var v = String(vars[k]);
        s = s
          .split("%(" + k + ")s")
          .join(v)
          .split("{" + k + "}")
          .join(v);
      });
    }
    return s;
  },
  /**
   * @param {String} msgid - English source string (must match PO msgid)
   * @param {Object} [vars] - {name: value} for %(name)s / {name} placeholders
   * @returns {String} translated + substituted string, or msgid fallback
   */
  t: function (msgid, vars) {
    var catalog = this._catalog();
    var s = Object.prototype.hasOwnProperty.call(catalog, msgid) ? catalog[msgid] : msgid;
    if (Array.isArray(s)) s = s[0];
    if (typeof s !== "string" || s === "") s = msgid;
    return this._fill(s, vars);
  },
  /**
   * Plural-aware lookup (replaces inline count===1 ternaries).
   * @param {String} singular - singular English msgid (plural forms live under it)
   * @param {String} plural - plural English msgid (legacy-catalog fallback only)
   * @param {Number} n - count selecting the form
   * @param {Object} [vars] - placeholder substitutions
   * @returns {String} translated + substituted string
   */
  n: function (singular, plural, n, vars) {
    var catalog = this._catalog();
    var num = Number(n);
    var val = Object.prototype.hasOwnProperty.call(catalog, singular) ? catalog[singular] : null;
    var s;
    if (Array.isArray(val) && val.length) {
      var order = (catalog.__plural && catalog.__plural.order) || ["one", "other"];
      var tag = num === 1 ? "one" : "other";
      try {
        tag = new Intl.PluralRules((window.I18N && window.I18N.locale) || "en").select(num);
      } catch {
        /* keep English-style fallback tag */
      }
      var idx = order.indexOf(tag);
      if (idx < 0) idx = num === 1 ? 0 : val.length - 1;
      idx = Math.max(0, Math.min(idx, val.length - 1));
      s = val[idx] || val[0];
    } else {
      s = num === 1 ? (typeof val === "string" && val ? val : singular) : this.t(plural);
    }
    if (typeof s !== "string" || s === "") s = num === 1 ? singular : plural;
    return this._fill(s, vars);
  },
};

/* @license-end */
