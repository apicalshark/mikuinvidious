/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  "use strict";

  if (typeof window !== "undefined" && window.MikuWatchHistory) {
    return;
  }

  const t = (msg, params) =>
    typeof I18n !== "undefined" && I18n && typeof I18n.t === "function" ? I18n.t(msg, params) : msg;

  const DB_NAME = "miku_watch_history";
  const DB_VERSION = 1;
  const STORE_NAME = "history";

  const PREF_ENABLED_KEY = "miku_watch_history_enabled";
  const PREF_AUTO_RESUME_KEY = "miku_watch_history_auto_resume";
  const PREF_RETENTION_KEY = "miku_watch_history_retention";

  const MIN_RESUME_SECONDS = 5;
  const COMPLETION_THRESHOLD = 0.9;

  const RETENTION_MS = {
    "1h": 3600 * 1000,
    "6h": 6 * 3600 * 1000,
    "12h": 12 * 3600 * 1000,
    "24h": 24 * 3600 * 1000,
    "3d": 3 * 24 * 3600 * 1000,
    "7d": 7 * 24 * 3600 * 1000,
    "14d": 14 * 24 * 3600 * 1000,
    "30d": 30 * 24 * 3600 * 1000,
    "60d": 60 * 24 * 3600 * 1000,
    never: null,
  };

  const VALID_VID_RE = /^(BV[a-zA-Z0-9]{10}|av\d+|au\d+|am\d+|ep\d+)$/;
  const ALLOWED_RETENTION_VALUES = Object.keys(RETENTION_MS);

  let dbPromise = null;

  function lsGet(key) {
    try {
      if (typeof window === "undefined" || !window.localStorage) return null;
      return window.localStorage.getItem(key);
    } catch {
      return null;
    }
  }

  function lsSet(key, value) {
    try {
      if (typeof window === "undefined" || !window.localStorage) return false;
      window.localStorage.setItem(key, String(value));
      return true;
    } catch {
      return false;
    }
  }

  function isEnabled() {
    return lsGet(PREF_ENABLED_KEY) !== "0";
  }

  function setEnabled(enabled) {
    return lsSet(PREF_ENABLED_KEY, enabled ? "1" : "0");
  }

  function isAutoResumeEnabled() {
    return lsGet(PREF_AUTO_RESUME_KEY) !== "0";
  }

  function setAutoResumeEnabled(enabled) {
    return lsSet(PREF_AUTO_RESUME_KEY, enabled ? "1" : "0");
  }

  function getRetention() {
    const val = (lsGet(PREF_RETENTION_KEY) || "").toLowerCase();
    return ALLOWED_RETENTION_VALUES.includes(val) ? val : "never";
  }

  function setRetention(value) {
    const normalized = String(value || "").toLowerCase();
    const valid = ALLOWED_RETENTION_VALUES.includes(normalized) ? normalized : "never";
    return lsSet(PREF_RETENTION_KEY, valid);
  }

  function getRetentionMs(value) {
    const key = value != null ? String(value).toLowerCase() : getRetention();
    return Object.prototype.hasOwnProperty.call(RETENTION_MS, key) ? RETENTION_MS[key] : null;
  }

  function makeKey(vid, idx) {
    const safeIdx = Number.isFinite(Number(idx)) && Number(idx) >= 0 ? Math.floor(Number(idx)) : 0;
    return `${String(vid || "").trim()}:${safeIdx}`;
  }

  function sanitizeLocalPath(rawPath, allowedPrefixes) {
    if (typeof rawPath !== "string") return "";
    const trimmed = rawPath.trim();
    if (!trimmed) return "";
    if (trimmed.startsWith("//") || trimmed.includes("\\") || /[\r\n\0]/.test(trimmed)) {
      return "";
    }
    if (/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(trimmed)) {
      return "";
    }
    for (const prefix of allowedPrefixes) {
      if (trimmed.startsWith(prefix)) {
        return trimmed;
      }
    }
    return "";
  }

  function buildVideoUrl(vid, idx) {
    const safeVid = String(vid || "").trim();
    if (!VALID_VID_RE.test(safeVid)) return "";
    const safeIdx = Number.isFinite(Number(idx)) && Number(idx) >= 0 ? Math.floor(Number(idx)) : 0;
    if (safeVid.startsWith("au")) {
      return `/audio/${safeVid}`;
    }
    if (safeVid.startsWith("am")) {
      return safeIdx > 0 ? `/audio_list/${safeVid}:${safeIdx}` : `/audio_list/${safeVid}`;
    }
    if (safeVid.startsWith("ep")) {
      return `/bangumi/play/${safeVid}`;
    }
    return safeIdx > 0 ? `/video/${safeVid}:${safeIdx}` : `/video/${safeVid}`;
  }

  function computeProgress(position, duration, forceCompleted) {
    const pos = Number.isFinite(Number(position)) && Number(position) > 0 ? Number(position) : 0;
    const dur = Number.isFinite(Number(duration)) && Number(duration) > 0 ? Number(duration) : 0;
    if (forceCompleted) {
      return { progress: 100, completed: true };
    }
    if (dur <= 0) {
      return { progress: 0, completed: false };
    }
    const ratio = Math.min(1, Math.max(0, pos / dur));
    const pct = Math.min(100, Math.max(0, Math.round(ratio * 100)));
    return {
      progress: pct,
      completed: ratio >= COMPLETION_THRESHOLD,
    };
  }

  function shouldResume(entry, knownDuration) {
    if (!entry || typeof entry !== "object") return false;
    if (entry.completed) return false;
    const pos = Number(entry.position);
    if (!Number.isFinite(pos) || pos < MIN_RESUME_SECONDS) return false;
    const dur =
      Number.isFinite(Number(knownDuration)) && Number(knownDuration) > 0
        ? Number(knownDuration)
        : Number(entry.duration);
    if (Number.isFinite(dur) && dur > 0) {
      if (pos / dur >= COMPLETION_THRESHOLD) return false;
    }
    return true;
  }

  function hasExplicitTimestamp(urlLike) {
    try {
      const target =
        typeof urlLike === "string"
          ? new URL(urlLike, "http://localhost")
          : typeof window !== "undefined" && window.location
            ? new URL(window.location.href)
            : null;
      if (!target) return false;
      for (const param of ["t", "start", "time", "start_progress"]) {
        const v = target.searchParams.get(param);
        if (v !== null && v.trim() !== "") return true;
      }
      if (target.hash && /^#t=\d+/i.test(target.hash.trim())) {
        return true;
      }
      return false;
    } catch {
      return false;
    }
  }

  function isIndexedDbSupported() {
    try {
      return typeof indexedDB !== "undefined" && indexedDB !== null;
    } catch {
      return false;
    }
  }

  function openDb() {
    if (!isIndexedDbSupported()) {
      return Promise.resolve(null);
    }
    if (dbPromise) return dbPromise;
    dbPromise = new Promise((resolve) => {
      try {
        const req = indexedDB.open(DB_NAME, DB_VERSION);
        req.onupgradeneeded = (event) => {
          const db = event.target.result;
          if (!db.objectStoreNames.contains(STORE_NAME)) {
            const store = db.createObjectStore(STORE_NAME, { keyPath: "key" });
            store.createIndex("watchedAt", "watchedAt", { unique: false });
          }
        };
        req.onsuccess = () => {
          const db = req.result;
          db.onclose = () => {
            dbPromise = null;
          };
          db.onversionchange = () => {
            try {
              db.close();
            } catch {
              /* ignore */
            }
            dbPromise = null;
          };
          resolve(db);
        };
        req.onerror = () => {
          dbPromise = null;
          resolve(null);
        };
        req.onblocked = () => {
          dbPromise = null;
          resolve(null);
        };
      } catch {
        dbPromise = null;
        resolve(null);
      }
    });
    return dbPromise;
  }

  function runTx(mode, executor) {
    return openDb().then((db) => {
      if (!db) return null;
      return new Promise((resolve) => {
        try {
          const tx = db.transaction(STORE_NAME, mode);
          const store = tx.objectStore(STORE_NAME);
          let result = null;
          const req = executor(store, tx);
          if (req && typeof req === "object" && "onsuccess" in req) {
            req.onsuccess = () => {
              result = req.result;
            };
          }
          tx.oncomplete = () => resolve(result);
          tx.onerror = () => resolve(null);
          tx.onabort = () => resolve(null);
        } catch {
          resolve(null);
        }
      });
    });
  }

  function normalizeRecord(raw) {
    if (!raw || typeof raw !== "object") return null;
    const vid = typeof raw.vid === "string" ? raw.vid.trim() : "";
    if (!VALID_VID_RE.test(vid)) return null;
    const rawIdx = raw.idx != null ? Number(raw.idx) : 0;
    if (!Number.isFinite(rawIdx) || rawIdx < 0 || !Number.isInteger(rawIdx)) return null;

    const title = typeof raw.title === "string" ? raw.title.trim().slice(0, 300) : "";
    if (!title) return null;

    const duration = Number(raw.duration);
    const position = Number(raw.position);
    if (!Number.isFinite(duration) || duration < 0) return null;
    if (!Number.isFinite(position) || position < 0) return null;

    const clampedPos = duration > 0 ? Math.min(position, duration) : position;
    const watchedAt =
      Number.isFinite(Number(raw.watchedAt)) && Number(raw.watchedAt) > 0
        ? Math.floor(Number(raw.watchedAt))
        : Date.now();

    const forceCompleted = Boolean(raw.completed) || (duration > 0 && clampedPos >= duration);
    const { progress, completed } = computeProgress(clampedPos, duration, forceCompleted);

    const author = typeof raw.author === "string" ? raw.author.trim().slice(0, 120) : "";
    const authorId =
      raw.authorId != null && /^\d+$/.test(String(raw.authorId).trim())
        ? String(raw.authorId).trim()
        : "";
    const partTitle = typeof raw.partTitle === "string" ? raw.partTitle.trim().slice(0, 200) : "";

    return {
      key: makeKey(vid, rawIdx),
      vid,
      idx: rawIdx,
      partTitle,
      title,
      author,
      authorId,
      duration: Math.round(duration * 100) / 100,
      position: Math.round(clampedPos * 100) / 100,
      progress,
      completed,
      watchedAt,
      url: buildVideoUrl(vid, rawIdx),
    };
  }

  async function saveProgress(payload) {
    if (!isEnabled()) return null;
    if (!payload || payload.isLive) return null;
    const record = normalizeRecord({
      ...payload,
      watchedAt: payload.watchedAt || Date.now(),
    });
    if (!record) return null;
    await runTx("readwrite", (store) => store.put(record));
    return record;
  }

  async function getEntry(vid, idx) {
    const key = makeKey(vid, idx);
    const entry = await runTx("readonly", (store) => store.get(key));
    return entry ? normalizeRecord(entry) : null;
  }

  async function getEntriesByVids(vids) {
    const result = new Map();
    if (!Array.isArray(vids) || vids.length === 0) return result;
    const uniqueVids = [];
    const seen = new Set();
    for (const raw of vids) {
      const vid = typeof raw === "string" ? raw.trim() : "";
      if (!vid || seen.has(vid) || !VALID_VID_RE.test(vid)) continue;
      seen.add(vid);
      uniqueVids.push(vid);
    }
    if (uniqueVids.length === 0) return result;
    const db = await openDb();
    if (!db) return result;
    return new Promise((resolve) => {
      try {
        const tx = db.transaction(STORE_NAME, "readonly");
        const store = tx.objectStore(STORE_NAME);
        for (const vid of uniqueVids) {
          const req = store.get(makeKey(vid, 0));
          req.onsuccess = () => {
            if (req.result) {
              const normalized = normalizeRecord(req.result);
              if (normalized) {
                result.set(vid, normalized);
              }
            }
          };
        }
        tx.oncomplete = () => resolve(result);
        tx.onerror = () => resolve(result);
        tx.onabort = () => resolve(result);
      } catch {
        resolve(result);
      }
    });
  }

  async function listEntries() {
    const all = await runTx("readonly", (store) => store.getAll());
    if (!Array.isArray(all)) return [];
    return all
      .map((entry) => normalizeRecord(entry))
      .filter(Boolean)
      .sort((a, b) => (b.watchedAt || 0) - (a.watchedAt || 0));
  }

  async function removeEntry(key) {
    if (!key) return false;
    await runTx("readwrite", (store) => store.delete(String(key)));
    return true;
  }

  async function clearAll() {
    await runTx("readwrite", (store) => store.clear());
    return true;
  }

  async function purgeExpired(nowMs) {
    const maxAgeMs = getRetentionMs();
    if (maxAgeMs === null) return 0;
    const cutoff = (typeof nowMs === "number" ? nowMs : Date.now()) - maxAgeMs;
    const db = await openDb();
    if (!db) return 0;
    return new Promise((resolve) => {
      try {
        const tx = db.transaction(STORE_NAME, "readwrite");
        const store = tx.objectStore(STORE_NAME);
        let deleted = 0;
        let usedIndex = false;

        if (
          typeof store.index === "function" &&
          typeof IDBKeyRange !== "undefined" &&
          IDBKeyRange &&
          typeof IDBKeyRange.upperBound === "function"
        ) {
          try {
            const idx = store.index("watchedAt");
            const openCursorFn =
              idx && typeof idx.openKeyCursor === "function"
                ? idx.openKeyCursor.bind(idx)
                : idx && typeof idx.openCursor === "function"
                  ? idx.openCursor.bind(idx)
                  : null;
            if (openCursorFn) {
              usedIndex = true;
              const range = IDBKeyRange.upperBound(cutoff, true);
              const cursorReq = openCursorFn(range);
              cursorReq.onsuccess = (event) => {
                const cursor = (event && event.target && event.target.result) || cursorReq.result;
                if (!cursor) return;
                deleted += 1;
                store.delete(cursor.primaryKey);
                cursor.continue();
              };
            }
          } catch {
            usedIndex = false;
          }
        }

        if (!usedIndex) {
          const req = store.getAll();
          req.onsuccess = () => {
            const rows = Array.isArray(req.result) ? req.result : [];
            for (const entry of rows) {
              if (!entry || typeof entry !== "object") continue;
              const watchedAt = Number(entry.watchedAt);
              if (!Number.isFinite(watchedAt) || watchedAt < cutoff) {
                if (entry.key != null) {
                  store.delete(entry.key);
                  deleted += 1;
                }
              }
            }
          };
        }

        tx.oncomplete = () => resolve(deleted);
        tx.onerror = () => resolve(0);
        tx.onabort = () => resolve(0);
      } catch {
        resolve(0);
      }
    });
  }

  async function exportJson() {
    const entries = await listEntries();
    return JSON.stringify(
      {
        version: 1,
        exportedAt: new Date().toISOString(),
        entries,
      },
      null,
      2
    );
  }

  function validateImportPayload(rawText) {
    if (typeof rawText !== "string" || !rawText.trim()) {
      return { ok: false, error: t("Empty file") };
    }
    let parsed;
    try {
      parsed = JSON.parse(rawText);
    } catch {
      return { ok: false, error: t("Invalid JSON syntax") };
    }
    let items;
    if (Array.isArray(parsed)) {
      items = parsed;
    } else if (parsed && typeof parsed === "object" && Array.isArray(parsed.entries)) {
      items = parsed.entries;
    } else {
      return { ok: false, error: t("Missing entries array") };
    }
    const valid = [];
    let skipped = 0;
    for (const item of items) {
      if (!item || typeof item !== "object") {
        skipped += 1;
        continue;
      }
      if (item.url != null && typeof item.url === "string" && item.url.trim() !== "") {
        const sanitizedUrl = sanitizeLocalPath(item.url, [
          "/video/",
          "/audio/",
          "/audio_list/",
          "/bangumi/play/",
        ]);
        if (!sanitizedUrl) {
          skipped += 1;
          continue;
        }
      }
      const normalized = normalizeRecord(item);
      if (!normalized) {
        skipped += 1;
        continue;
      }
      valid.push(normalized);
    }
    if (items.length > 0 && valid.length === 0) {
      return { ok: false, error: t("No valid watch history entries found") };
    }
    return { ok: true, entries: valid, skipped };
  }

  async function importJson(rawText) {
    const validation = validateImportPayload(rawText);
    if (!validation.ok) {
      return validation;
    }
    const db = await openDb();
    if (!db) {
      return { ok: false, error: t("Browser storage is unavailable") };
    }
    await runTx("readwrite", (store) => {
      validation.entries.forEach((entry) => store.put(entry));
    });
    return {
      ok: true,
      imported: validation.entries.length,
      skipped: validation.skipped,
    };
  }

  function formatDuration(seconds) {
    if (!Number.isFinite(seconds) || seconds < 0) return "0:00";
    const total = Math.floor(seconds);
    const hrs = Math.floor(total / 3600);
    const mins = Math.floor((total % 3600) / 60);
    const secs = total % 60;
    const paddedSecs = secs < 10 ? "0" + secs : String(secs);
    if (hrs > 0) {
      const paddedMins = mins < 10 ? "0" + mins : String(mins);
      return `${hrs}:${paddedMins}:${paddedSecs}`;
    }
    return `${mins}:${paddedSecs}`;
  }

  function _resetForTests() {
    dbPromise = null;
  }

  window.MikuWatchHistory = {
    DB_NAME,
    STORE_NAME,
    PREF_ENABLED_KEY,
    PREF_AUTO_RESUME_KEY,
    PREF_RETENTION_KEY,
    MIN_RESUME_SECONDS,
    COMPLETION_THRESHOLD,
    ALLOWED_RETENTION_VALUES,
    isEnabled,
    setEnabled,
    isAutoResumeEnabled,
    setAutoResumeEnabled,
    getRetention,
    setRetention,
    getRetentionMs,
    makeKey,
    buildVideoUrl,
    computeProgress,
    shouldResume,
    hasExplicitTimestamp,
    isIndexedDbSupported,
    openDb,
    saveProgress,
    getEntry,
    getEntriesByVids,
    listEntries,
    removeEntry,
    clearAll,
    purgeExpired,
    exportJson,
    validateImportPayload,
    importJson,
    formatDuration,
    _resetForTests,
  };
})();

/* @license-end */
