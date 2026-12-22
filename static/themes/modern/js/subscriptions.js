/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

"use strict";

(function () {
  const STORAGE_KEY = "miku_subscriptions_v1";
  const SESSION_CACHE_KEY = "miku_subscriptions_feed_cache_v1";
  const SESSION_CACHE_TTL_MS = 2 * 60 * 1000;
  const MAX_CONCURRENT_FETCHES = 2;
  const MAX_IMPORT_BYTES = 5 * 1024 * 1024;
  const MAX_CHANNELS = 500;
  const MID_RE = /^[1-9]\d{0,19}$/;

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

  function isValidMid(mid) {
    return typeof mid === "string" && MID_RE.test(mid.trim());
  }

  function sanitizeText(value, maxLen) {
    if (value === null || value === undefined) return "";
    return String(value)
      .replace(/[\x00-\x1f\x7f]/g, "")
      .trim()
      .slice(0, maxLen || 120);
  }

  function sanitizeAvatar(url) {
    if (typeof url !== "string") return "";
    const trimmed = url.trim();
    if (trimmed.startsWith("/proxy/pic/")) {
      return trimmed.slice(0, 512);
    }
    return "";
  }

  function normalizeChannel(raw) {
    if (!raw || typeof raw !== "object") return null;
    const mid = String(raw.mid !== undefined ? raw.mid : "").trim();
    if (!isValidMid(mid)) return null;
    const name = sanitizeText(raw.name || raw.title || "UID " + mid, 100) || "UID " + mid;
    const avatar = sanitizeAvatar(raw.avatar || raw.faviconProxy || "");
    const group = sanitizeText(raw.group || "", 60);
    const addedAt =
      typeof raw.addedAt === "number" && Number.isFinite(raw.addedAt) && raw.addedAt > 0
        ? raw.addedAt
        : Date.now();
    return {
      mid: mid,
      name: name,
      avatar: avatar,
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
        if (!existing.avatar && ch.avatar) existing.avatar = ch.avatar;
        if (existing.name === "UID " + existing.mid && ch.name !== "UID " + ch.mid) {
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
    } catch (e) {}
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
    } catch (e) {}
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
        avatar: ch.avatar || list[idx].avatar,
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

  function escapeXmlAttr(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&apos;");
  }

  function exportOPML(channels, origin) {
    const base = (origin || window.location.origin).replace(/\/+$/, "");
    const clean = dedupeChannels(channels || loadSubscriptions());
    const dateStr = new Date().toUTCString();
    const ungrouped = [];
    const grouped = new Map();

    clean.forEach(function (ch) {
      if (ch.group) {
        if (!grouped.has(ch.group)) grouped.set(ch.group, []);
        grouped.get(ch.group).push(ch);
      } else {
        ungrouped.push(ch);
      }
    });

    function outlineLine(ch, indent) {
      const name = escapeXmlAttr(ch.name);
      const xmlUrl = escapeXmlAttr(base + "/space/" + ch.mid + "/atom");
      const htmlUrl = escapeXmlAttr(base + "/space/" + ch.mid);
      return (
        indent +
        '<outline text="' +
        name +
        '" title="' +
        name +
        '" type="rss" xmlUrl="' +
        xmlUrl +
        '" htmlUrl="' +
        htmlUrl +
        '"/>'
      );
    }

    const lines = [
      '<?xml version="1.0" encoding="UTF-8"?>',
      '<opml version="2.0">',
      "  <head>",
      "    <title>MikuInvidious Subscriptions</title>",
      "    <dateCreated>" + escapeXmlAttr(dateStr) + "</dateCreated>",
      "  </head>",
      "  <body>",
    ];

    ungrouped.forEach(function (ch) {
      lines.push(outlineLine(ch, "    "));
    });

    grouped.forEach(function (items, groupName) {
      const g = escapeXmlAttr(groupName);
      lines.push('    <outline text="' + g + '" title="' + g + '">');
      items.forEach(function (ch) {
        lines.push(outlineLine(ch, "      "));
      });
      lines.push("    </outline>");
    });

    lines.push("  </body>", "</opml>");
    return lines.join("\n") + "\n";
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
          atomUrl: base + "/space/" + ch.mid + "/atom",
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
    const spaceMatch = trimmed.match(/\/space\/([1-9]\d{0,19})(?:\/(?:atom|json))?(?:[/?#]|$)/i);
    if (spaceMatch) return spaceMatch[1];
    const biliMatch = trimmed.match(/space\.bilibili\.com\/([1-9]\d{0,19})(?:[/?#]|$)/i);
    if (biliMatch) return biliMatch[1];
    return "";
  }

  function parseOPML(text) {
    const parser = new DOMParser();
    const doc = parser.parseFromString(text, "application/xml");
    if (doc.querySelector("parsererror")) {
      return { channels: [], error: t("Invalid OPML/XML file.") };
    }
    const found = [];
    const outlines = doc.querySelectorAll("outline");
    outlines.forEach(function (node) {
      const xmlUrl = node.getAttribute("xmlUrl") || node.getAttribute("xmlurl") || "";
      const htmlUrl = node.getAttribute("htmlUrl") || node.getAttribute("htmlurl") || "";
      const mid = extractMidFromUrl(xmlUrl) || extractMidFromUrl(htmlUrl);
      if (!isValidMid(mid)) return;
      const name = sanitizeText(
        node.getAttribute("title") || node.getAttribute("text") || "UID " + mid,
        100
      );
      let group = "";
      if (node.parentElement && node.parentElement.tagName.toLowerCase() === "outline") {
        group = sanitizeText(
          node.parentElement.getAttribute("title") || node.parentElement.getAttribute("text") || "",
          60
        );
      }
      found.push({
        mid: mid,
        name: name,
        avatar: "",
        group: group,
      });
    });
    return { channels: dedupeChannels(found), error: null };
  }

  function parseJSONImport(text) {
    let data;
    try {
      data = JSON.parse(text);
    } catch (e) {
      return { channels: [], error: t("Invalid JSON file.") };
    }
    let rawList = [];
    if (Array.isArray(data)) {
      rawList = data;
    } else if (data && Array.isArray(data.subscriptions)) {
      rawList = data.subscriptions;
    } else if (data && Array.isArray(data.channels)) {
      rawList = data.channels;
    } else {
      return { channels: [], error: t("No subscriptions found in JSON file.") };
    }

    const found = [];
    rawList.forEach(function (entry) {
      if (!entry || typeof entry !== "object") return;
      let mid = "";
      if (entry.mid !== undefined && isValidMid(String(entry.mid).trim())) {
        mid = String(entry.mid).trim();
      } else {
        mid =
          extractMidFromUrl(entry.atomUrl || "") ||
          extractMidFromUrl(entry.htmlUrl || "") ||
          extractMidFromUrl(entry.url || "") ||
          extractMidFromUrl(entry.xmlUrl || "");
      }
      if (!isValidMid(mid)) return;
      found.push({
        mid: mid,
        name: sanitizeText(entry.name || entry.title || "UID " + mid, 100),
        avatar: sanitizeAvatar(entry.avatar || ""),
        group: sanitizeText(entry.group || "", 60),
      });
    });
    return { channels: dedupeChannels(found), error: null };
  }

  function parseImportText(text, filename) {
    const trimmed = String(text || "").trim();
    if (!trimmed) {
      return { channels: [], error: t("The selected file is empty.") };
    }
    const lowerName = String(filename || "").toLowerCase();
    if (lowerName.endsWith(".json") || trimmed.startsWith("{") || trimmed.startsWith("[")) {
      return parseJSONImport(trimmed);
    }
    return parseOPML(trimmed);
  }

  function importChannels(imported) {
    const existing = loadSubscriptions();
    const existingMids = new Set(
      existing.map(function (ch) {
        return ch.mid;
      })
    );
    let added = 0;
    let updated = 0;
    const merged = existing.slice();
    dedupeChannels(imported).forEach(function (ch) {
      if (existingMids.has(ch.mid)) {
        const idx = merged.findIndex(function (item) {
          return item.mid === ch.mid;
        });
        if (idx >= 0) {
          if (ch.name && ch.name !== "UID " + ch.mid) merged[idx].name = ch.name;
          if (ch.group) merged[idx].group = ch.group;
          if (ch.avatar) merged[idx].avatar = ch.avatar;
          updated++;
        }
      } else {
        merged.push(ch);
        existingMids.add(ch.mid);
        added++;
      }
    });
    const saved = saveSubscriptions(merged);
    return { added: added, updated: updated, total: saved.length };
  }

  function triggerDownload(filename, content, mimeType) {
    const blob = new Blob([content], { type: mimeType });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () {
      URL.revokeObjectURL(url);
    }, 1000);
  }

  let toastTimer = null;
  function showToast(message) {
    const toast = document.getElementById("subs-toast");
    const toastText = document.getElementById("subs-toast-text");
    if (!toast || !toastText) return;
    toastText.textContent = message;
    toast.classList.remove("opacity-0", "pointer-events-none");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      toast.classList.add("opacity-0", "pointer-events-none");
    }, 2600);
  }

  function updateSubscribeButton(btn) {
    const mid = btn.getAttribute("data-mid") || "";
    const subscribed = isSubscribed(mid);
    const compact = btn.getAttribute("data-compact") === "1";
    btn.setAttribute("aria-pressed", subscribed ? "true" : "false");
    btn.dataset.subscribed = subscribed ? "1" : "0";

    const iconEl = btn.querySelector("[data-sub-icon]");
    const labelEl = btn.querySelector("[data-sub-label]");

    if (subscribed) {
      btn.classList.remove("bg-primary", "text-on-primary", "md3-button-filled");
      btn.classList.add("bg-secondary-container", "text-on-secondary-container");
      if (compact) btn.classList.add("md3-button-tonal");
      if (iconEl) iconEl.className = "icon ion-ios-checkmark-circle";
      if (labelEl) labelEl.textContent = t("Subscribed");
    } else {
      btn.classList.remove(
        "bg-secondary-container",
        "text-on-secondary-container",
        "md3-button-tonal"
      );
      btn.classList.add("bg-primary", "text-on-primary");
      if (compact) btn.classList.add("md3-button-filled");
      if (iconEl) iconEl.className = "icon ion-ios-notifications";
      if (labelEl) labelEl.textContent = t("Subscribe");
    }
  }

  function syncAllSubscribeButtons() {
    document.querySelectorAll("[data-subscribe-btn]").forEach(updateSubscribeButton);
  }

  function initSubscribeButtons() {
    const buttons = document.querySelectorAll("[data-subscribe-btn]");
    if (!buttons.length) return;
    buttons.forEach(function (btn) {
      updateSubscribeButton(btn);
      btn.addEventListener("click", function () {
        const mid = btn.getAttribute("data-mid") || "";
        const name = btn.getAttribute("data-name") || "";
        const avatar = btn.getAttribute("data-avatar") || "";
        toggleSubscription({ mid: mid, name: name, avatar: avatar });
        syncAllSubscribeButtons();
      });
    });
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
      showToast(msg);
    }

    document.querySelectorAll("[data-sub-export-opml]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const channels = loadSubscriptions();
        if (!channels.length) {
          setStatus(t("No subscriptions to export."), true);
          return;
        }
        triggerDownload(
          "mikuinvidious-subscriptions.opml",
          exportOPML(channels),
          "text/x-opml+xml;charset=utf-8"
        );
        setStatus(t("Exported OPML 2.0 subscriptions."), false);
      });
    });

    document.querySelectorAll("[data-sub-export-json]").forEach(function (btn) {
      btn.addEventListener("click", function () {
        const channels = loadSubscriptions();
        if (!channels.length) {
          setStatus(t("No subscriptions to export."), true);
          return;
        }
        triggerDownload(
          "mikuinvidious-subscriptions.json",
          exportJSON(channels),
          "application/json;charset=utf-8"
        );
        setStatus(t("Exported JSON subscriptions."), false);
      });
    });

    document.querySelectorAll("[data-sub-import-trigger]").forEach(function (btn) {
      const targetId = btn.getAttribute("data-sub-import-trigger");
      const input = targetId ? document.getElementById(targetId) : null;
      if (!input) return;
      btn.addEventListener("click", function () {
        input.value = "";
        input.click();
      });
      input.addEventListener("change", function () {
        const file = input.files && input.files[0];
        if (!file) return;
        if (file.size > MAX_IMPORT_BYTES) {
          setStatus(t("Import file is too large (max 5 MB)."), true);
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
            setStatus(t("No valid Bilibili creator subscriptions found in file."), true);
            return;
          }
          const result = importChannels(parsed.channels);
          clearSessionFeedCache();
          setStatus(
            t("Imported %(added)s new creator(s) (%(total)s total).", {
              added: result.added,
              total: result.total,
            }),
            false
          );
          if (typeof onChanged === "function") onChanged(true);
        };
        reader.onerror = function () {
          setStatus(t("Failed to read import file."), true);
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
    } catch (e) {
      return {};
    }
  }

  function writeSessionFeedCache(cacheObj) {
    try {
      window.sessionStorage.setItem(SESSION_CACHE_KEY, JSON.stringify(cacheObj));
    } catch (e) {}
  }

  function clearSessionFeedCache() {
    try {
      window.sessionStorage.removeItem(SESSION_CACHE_KEY);
    } catch (e) {}
  }

  function formatViews(views) {
    const n = Number(views) || 0;
    if (n <= 0) return "";
    if (n >= 1000000) return (n / 1000000).toFixed(1).replace(/\.0$/, "") + "M";
    if (n >= 1000) return (n / 1000).toFixed(1).replace(/\.0$/, "") + "K";
    return String(n);
  }

  function formatDuration(dur) {
    if (dur === null || dur === undefined || dur === "") return "";
    if (typeof dur === "string" && dur.includes(":")) return dur;
    const secs = Number(dur);
    if (!Number.isFinite(secs) || secs <= 0) return "";
    const h = Math.floor(secs / 3600);
    const m = Math.floor((secs % 3600) / 60);
    const s = Math.floor(secs % 60);
    const pad = function (v) {
      return v < 10 ? "0" + v : String(v);
    };
    return h > 0 ? h + ":" + pad(m) + ":" + pad(s) : pad(m) + ":" + pad(s);
  }

  function formatRelativeDate(tsSeconds, isoString) {
    let ms = 0;
    if (tsSeconds && Number(tsSeconds) > 0) {
      ms = Number(tsSeconds) * 1000;
    } else if (isoString) {
      const parsed = Date.parse(isoString);
      if (Number.isFinite(parsed)) ms = parsed;
    }
    if (!ms) return "";
    const diffSec = Math.max(0, Math.floor((Date.now() - ms) / 1000));
    if (diffSec < 3600) {
      const mins = Math.max(1, Math.floor(diffSec / 60));
      return t("%(n)s min ago", { n: mins });
    }
    if (diffSec < 86400) {
      const hrs = Math.floor(diffSec / 3600);
      return t("%(n)s hr ago", { n: hrs });
    }
    if (diffSec < 86400 * 30) {
      const days = Math.floor(diffSec / 86400);
      return t("%(n)s d ago", { n: days });
    }
    const d = new Date(ms);
    return (
      d.getFullYear() +
      "-" +
      String(d.getMonth() + 1).padStart(2, "0") +
      "-" +
      String(d.getDate()).padStart(2, "0")
    );
  }

  function initSubscriptionsPage() {
    const pageRoot = document.getElementById("subscriptions-page");
    if (!pageRoot) return;

    const countEl = document.getElementById("subs-creator-count");
    const stripEl = document.getElementById("subs-creator-strip");
    const degradedEl = document.getElementById("subs-degraded-banner");
    const degradedTextEl = document.getElementById("subs-degraded-text");
    const loadingEl = document.getElementById("subs-loading");
    const emptyEl = document.getElementById("subs-empty-state");
    const gridEl = document.getElementById("subs-video-grid");
    const refreshBtn = document.getElementById("subs-refresh-btn");

    let selectedCreator = "all";
    let allVideos = [];
    let degradedCreators = [];
    let loadGeneration = 0;

    function updateCreatorCount(channels) {
      if (!countEl) return;
      const n = channels.length;
      countEl.textContent = n === 1 ? t("1 creator") : t("%(count)s creators", { count: n });
    }

    function renderDegradedBanner() {
      if (!degradedEl || !degradedTextEl) return;
      if (!degradedCreators.length) {
        degradedEl.classList.add("hidden");
        return;
      }
      const count = degradedCreators.length;
      const names = degradedCreators.slice(0, 3).join(", ");
      const msg =
        count === 1
          ? t(
              "1 creator temporarily rate-limited by Bilibili; showing cached uploads (%(names)s).",
              {
                names: names,
              }
            )
          : t(
              "%(count)s creators temporarily rate-limited by Bilibili; showing cached uploads (%(names)s).",
              { count: count, names: names }
            );
      degradedTextEl.textContent = msg;
      degradedEl.classList.remove("hidden");
    }

    function renderCreatorStrip(channels) {
      if (!stripEl) return;
      stripEl.textContent = "";
      if (!channels.length) {
        stripEl.classList.add("hidden");
        return;
      }
      stripEl.classList.remove("hidden");

      const allBtn = document.createElement("button");
      allBtn.type = "button";
      allBtn.dataset.creator = "all";
      allBtn.className =
        selectedCreator === "all"
          ? "shrink-0 inline-flex items-center px-4 py-2 rounded-full bg-primary text-on-primary text-xs font-medium transition-all duration-200 active:scale-95"
          : "shrink-0 inline-flex items-center px-4 py-2 rounded-full bg-surface-container-low hover:bg-surface-container text-on-surface text-xs font-medium transition-all duration-200 active:scale-95";
      allBtn.textContent = t("All creators");
      allBtn.addEventListener("click", function () {
        selectedCreator = "all";
        renderCreatorStrip(loadSubscriptions());
        renderVideoGrid();
      });
      stripEl.appendChild(allBtn);

      channels.forEach(function (ch) {
        const chip = document.createElement("div");
        const isSelected = selectedCreator === ch.mid;
        chip.className =
          "shrink-0 inline-flex items-center rounded-full bg-surface-container-low hover:bg-surface-container transition-colors duration-200 p-1 pr-2 gap-1.5" +
          (isSelected ? " ring-2 ring-primary" : "");

        const filterBtn = document.createElement("button");
        filterBtn.type = "button";
        filterBtn.className = "inline-flex items-center gap-2 rounded-full focus:outline-none";

        if (ch.avatar) {
          const img = document.createElement("img");
          img.src = ch.avatar;
          img.alt = "";
          img.loading = "lazy";
          img.className = "w-7 h-7 rounded-full object-cover bg-surface-container-high";
          filterBtn.appendChild(img);
        } else {
          const placeholder = document.createElement("span");
          placeholder.className =
            "w-7 h-7 rounded-full bg-surface-container-high text-on-surface-variant inline-flex items-center justify-center";
          const personIcon = document.createElement("i");
          personIcon.className = "icon ion-ios-person text-sm";
          placeholder.appendChild(personIcon);
          filterBtn.appendChild(placeholder);
        }

        const nameSpan = document.createElement("span");
        nameSpan.className = "text-xs font-medium text-on-surface max-w-36 truncate";
        nameSpan.textContent = ch.name;
        filterBtn.appendChild(nameSpan);

        filterBtn.addEventListener("click", function () {
          selectedCreator = selectedCreator === ch.mid ? "all" : ch.mid;
          renderCreatorStrip(loadSubscriptions());
          renderVideoGrid();
        });
        chip.appendChild(filterBtn);

        const rssBtn = document.createElement("button");
        rssBtn.type = "button";
        rssBtn.className =
          "w-6 h-6 rounded-full inline-flex items-center justify-center text-amber-600 dark:text-amber-400 hover:bg-amber-500/15 transition-colors";
        rssBtn.title = t("Copy Atom feed URL");
        rssBtn.setAttribute("aria-label", t("Copy Atom feed URL"));
        const rssIcon = document.createElement("i");
        rssIcon.className = "icon ion-logo-rss text-sm";
        rssBtn.appendChild(rssIcon);
        rssBtn.addEventListener("click", function (e) {
          e.stopPropagation();
          const atomUrl = window.location.origin + "/space/" + ch.mid + "/atom";
          if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
            navigator.clipboard.writeText(atomUrl).then(
              function () {
                showToast(t("Copied %(name)s Atom feed URL", { name: ch.name }));
              },
              function () {
                window.open(atomUrl, "_blank", "noopener");
              }
            );
          } else {
            window.open(atomUrl, "_blank", "noopener");
          }
        });
        chip.appendChild(rssBtn);

        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.className =
          "w-6 h-6 rounded-full inline-flex items-center justify-center text-on-surface-variant/60 hover:text-red-500 hover:bg-red-500/10 transition-colors";
        removeBtn.title = t("Unsubscribe");
        removeBtn.setAttribute("aria-label", t("Unsubscribe"));
        const closeIcon = document.createElement("i");
        closeIcon.className = "icon ion-ios-close text-base";
        removeBtn.appendChild(closeIcon);
        removeBtn.addEventListener("click", function (e) {
          e.stopPropagation();
          removeSubscription(ch.mid);
          if (selectedCreator === ch.mid) selectedCreator = "all";
          allVideos = allVideos.filter(function (v) {
            return v.mid !== ch.mid;
          });
          const remaining = loadSubscriptions();
          updateCreatorCount(remaining);
          renderCreatorStrip(remaining);
          renderVideoGrid();
          if (!remaining.length && emptyEl) {
            emptyEl.classList.remove("hidden");
            if (degradedEl) degradedEl.classList.add("hidden");
          }
        });
        chip.appendChild(removeBtn);

        stripEl.appendChild(chip);
      });
    }

    function renderVideoGrid() {
      if (!gridEl) return;
      gridEl.textContent = "";
      const visible =
        selectedCreator === "all"
          ? allVideos
          : allVideos.filter(function (v) {
              return v.mid === selectedCreator;
            });

      if (!visible.length) {
        if (loadSubscriptions().length > 0 && loadingEl && loadingEl.classList.contains("hidden")) {
          const msg = document.createElement("p");
          msg.className =
            "col-span-full text-center text-sm text-on-surface-variant opacity-75 py-12";
          msg.textContent = t("No recent uploads available for the selected creator.");
          gridEl.appendChild(msg);
        }
        return;
      }

      const frag = document.createDocumentFragment();
      visible.forEach(function (v) {
        const card = document.createElement("article");
        card.className =
          "group rounded-2xl bg-surface-container-low hover:bg-surface-container transition-all duration-200 p-3 flex flex-col gap-3 hover:-translate-y-0.5 hover:shadow-md";
        card.dataset.creatorMid = v.mid;

        const thumbLink = document.createElement("a");
        thumbLink.href = "/video/" + encodeURIComponent(v.bvid);
        thumbLink.className =
          "relative block aspect-video w-full rounded-xl overflow-hidden bg-surface-container-high";
        thumbLink.setAttribute("aria-label", v.title);

        if (v.picProxy) {
          const thumbImg = document.createElement("img");
          thumbImg.src = v.picProxy;
          thumbImg.alt = "";
          thumbImg.loading = "lazy";
          thumbImg.className =
            "w-full h-full object-cover group-hover:scale-[1.03] transition-transform duration-300";
          thumbLink.appendChild(thumbImg);
        }

        const durText = formatDuration(v.duration);
        if (durText) {
          const durBadge = document.createElement("span");
          durBadge.className =
            "absolute bottom-2 right-2 px-2 py-0.5 rounded-md bg-black/75 backdrop-blur-md text-white text-xs font-medium";
          durBadge.textContent = durText;
          thumbLink.appendChild(durBadge);
        }
        card.appendChild(thumbLink);

        const body = document.createElement("div");
        body.className = "flex flex-col gap-2 px-0.5 grow";

        const titleLink = document.createElement("a");
        titleLink.href = "/video/" + encodeURIComponent(v.bvid);
        titleLink.className = "block";
        const titleEl = document.createElement("h2");
        titleEl.dir = "auto";
        titleEl.className =
          "font-bold text-sm md:text-base text-on-surface line-clamp-2 leading-snug group-hover:text-primary transition-colors";
        titleEl.textContent = v.title;
        titleLink.appendChild(titleEl);
        body.appendChild(titleLink);

        const authorRow = document.createElement("a");
        authorRow.href = "/space/" + encodeURIComponent(v.mid);
        authorRow.className =
          "flex items-center gap-2 text-xs text-on-surface-variant hover:text-primary transition-colors mt-auto";

        if (v.creatorAvatar) {
          const avImg = document.createElement("img");
          avImg.src = v.creatorAvatar;
          avImg.alt = "";
          avImg.loading = "lazy";
          avImg.className = "w-6 h-6 rounded-full object-cover shrink-0 bg-surface-container-high";
          authorRow.appendChild(avImg);
        } else {
          const avFallback = document.createElement("span");
          avFallback.className =
            "w-6 h-6 rounded-full bg-surface-container-high inline-flex items-center justify-center shrink-0";
          const icon = document.createElement("i");
          icon.className = "icon ion-ios-person text-xs";
          avFallback.appendChild(icon);
          authorRow.appendChild(avFallback);
        }

        const authorName = document.createElement("span");
        authorName.dir = "auto";
        authorName.className = "font-medium truncate";
        authorName.textContent = v.creatorName;
        authorRow.appendChild(authorName);
        body.appendChild(authorRow);

        const metaParts = [];
        const viewsStr = formatViews(v.views);
        if (viewsStr) metaParts.push(viewsStr + " " + t("views"));
        const dateStr = formatRelativeDate(v.created, v.datePublished);
        if (dateStr) metaParts.push(dateStr);

        if (metaParts.length) {
          const metaEl = document.createElement("p");
          metaEl.className = "text-xs text-on-surface-variant/80";
          metaEl.textContent = metaParts.join(" · ");
          body.appendChild(metaEl);
        }

        card.appendChild(body);
        frag.appendChild(card);
      });
      gridEl.appendChild(frag);
    }

    async function fetchChannelFeed(ch, forceRefresh, sessionCache) {
      const now = Date.now();
      if (
        !forceRefresh &&
        sessionCache[ch.mid] &&
        now - sessionCache[ch.mid].fetchedAt < SESSION_CACHE_TTL_MS
      ) {
        return sessionCache[ch.mid].payload;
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
          faviconProxy: ch.avatar,
          items: [],
        };
      }
      const data = await resp.json();
      const degraded = Boolean(xDegraded || (data && data._degraded));
      const payload = {
        ok: true,
        degraded: degraded,
        title: (data && data.title) || ch.name,
        faviconProxy: sanitizeAvatar((data && data._favicon_proxy) || "") || ch.avatar,
        items: Array.isArray(data && data.items) ? data.items : [],
      };
      if (!degraded) {
        sessionCache[ch.mid] = { fetchedAt: now, payload: payload };
      }
      return payload;
    }

    async function loadFeeds(forceRefresh) {
      const gen = ++loadGeneration;
      const channels = loadSubscriptions();
      updateCreatorCount(channels);
      renderCreatorStrip(channels);

      if (!channels.length) {
        allVideos = [];
        degradedCreators = [];
        if (loadingEl) loadingEl.classList.add("hidden");
        if (degradedEl) degradedEl.classList.add("hidden");
        if (emptyEl) emptyEl.classList.remove("hidden");
        renderVideoGrid();
        return;
      }

      if (emptyEl) emptyEl.classList.add("hidden");
      if (loadingEl) loadingEl.classList.remove("hidden");
      if (refreshBtn) refreshBtn.disabled = true;

      const sessionCache = forceRefresh ? {} : readSessionFeedCache();
      const mergedMap = new Map();
      const degradedList = [];
      let metadataUpdated = false;
      let cursor = 0;

      async function worker() {
        while (cursor < channels.length) {
          const idx = cursor++;
          const ch = channels[idx];
          try {
            const res = await fetchChannelFeed(ch, forceRefresh, sessionCache);
            if (gen !== loadGeneration) return;
            if (res.degraded) {
              degradedList.push(res.title || ch.name);
            }
            if (res.title && res.title !== ch.name && ch.name === "UID " + ch.mid) {
              ch.name = res.title;
              metadataUpdated = true;
            }
            if (res.faviconProxy && res.faviconProxy !== ch.avatar) {
              ch.avatar = res.faviconProxy;
              metadataUpdated = true;
            }
            res.items.forEach(function (item) {
              const bvid = sanitizeText(item && item.id, 32);
              if (!bvid || mergedMap.has(bvid)) return;
              const created = Number(item._created) || 0;
              const parsedTs =
                created > 0
                  ? created * 1000
                  : item.date_published
                    ? Date.parse(item.date_published) || 0
                    : 0;
              mergedMap.set(bvid, {
                bvid: bvid,
                title: sanitizeText(item.title || bvid, 200),
                picProxy: sanitizeAvatar(item._pic_proxy || ""),
                duration: item._duration || "",
                views: Number(item._views) || 0,
                created: created,
                datePublished: item.date_published || "",
                sortTs: parsedTs,
                mid: ch.mid,
                creatorName: res.title || ch.name,
                creatorAvatar: res.faviconProxy || ch.avatar,
              });
            });
          } catch (e) {
            if (gen !== loadGeneration) return;
            degradedList.push(ch.name);
          }
        }
      }

      const workerCount = Math.min(MAX_CONCURRENT_FETCHES, channels.length);
      const workers = [];
      for (let i = 0; i < workerCount; i++) {
        workers.push(worker());
      }
      await Promise.all(workers);

      if (gen !== loadGeneration) return;
      writeSessionFeedCache(sessionCache);
      if (metadataUpdated) {
        saveSubscriptions(channels);
      }

      allVideos = Array.from(mergedMap.values()).sort(function (a, b) {
        return b.sortTs - a.sortTs;
      });
      degradedCreators = degradedList;

      if (loadingEl) loadingEl.classList.add("hidden");
      if (refreshBtn) refreshBtn.disabled = false;
      renderCreatorStrip(loadSubscriptions());
      renderDegradedBanner();
      renderVideoGrid();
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

    loadFeeds(false);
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
    toggle: toggleSubscription,
    exportOPML: exportOPML,
    exportJSON: exportJSON,
    parseImportText: parseImportText,
    importChannels: importChannels,
  };

  function boot() {
    initSubscribeButtons();
    if (document.getElementById("subscriptions-page")) {
      initSubscriptionsPage();
    } else {
      bindImportExportControls();
    }
    window.addEventListener("storage", function (e) {
      if (e.key === STORAGE_KEY) {
        syncAllSubscribeButtons();
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();

/* @license-end */
