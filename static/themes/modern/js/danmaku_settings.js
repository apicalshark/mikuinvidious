/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  "use strict";

  window.helpers = window.helpers || {};

  window.helpers.danmakuSettings = (function () {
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
    var FONT_STYLES = ["modern", "classic", "soft", "stroke", "bold"];
    var DEFAULT_SIZE_KEY = "0.8";
    var DEFAULT_FONT_STYLE = "modern";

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
      var fontStyle = FONT_STYLES.includes(obj.fontStyle) ? obj.fontStyle : DEFAULT_FONT_STYLE;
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
        fontStyle: fontStyle,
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
      FONT_STYLES: FONT_STYLES,
      DEFAULT_SIZE_KEY: DEFAULT_SIZE_KEY,
      DEFAULT_FONT_STYLE: DEFAULT_FONT_STYLE,
      normalizeKeywordLists: normalizeKeywordLists,
      normalize: normalize,
      load: load,
      save: save,
      isStorageKey: isStorageKey,
    };
  })();
})();

/* @license-end */
