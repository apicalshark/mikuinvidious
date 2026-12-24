/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  "use strict";

  if (typeof window !== "undefined" && window.MikuWatchHistory) {
    return;
  }
  const DB_NAME = "miku_watch_history";
  const DB_VERSION = 1;
  const STORE_NAME = "history";

  const PREF_ENABLED_KEY = "miku_watch_history_enabled";
  const PREF_AUTO_RESUME_KEY = "miku_watch_history_auto_resume";
  const PREF_RETENTION_KEY = "miku_watch_history_retention";
  const DB_EXISTS_MARKER_KEY = "miku_watch_history_has_db";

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

  function lsRemove(key) {
    try {
      if (typeof window === "undefined" || !window.localStorage) return false;
      window.localStorage.removeItem(key);
      return true;
    } catch {
      return false;
    }
  }

  const DEFAULT_RETENTION = "30d";

  function isEnabled() {
    return lsGet(PREF_ENABLED_KEY) === "1";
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
    return ALLOWED_RETENTION_VALUES.includes(val) ? val : DEFAULT_RETENTION;
  }

  function setRetention(value) {
    const normalized = String(value || "").toLowerCase();
    const valid = ALLOWED_RETENTION_VALUES.includes(normalized) ? normalized : DEFAULT_RETENTION;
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

  async function hasExistingDb() {
    if (!isIndexedDbSupported()) {
      return false;
    }
    if (typeof indexedDB.databases === "function") {
      try {
        const dbs = await indexedDB.databases();
        if (Array.isArray(dbs)) {
          return dbs.some((db) => db && db.name === DB_NAME);
        }
      } catch {
        /* fall back to localStorage marker */
      }
    }
    return lsGet(DB_EXISTS_MARKER_KEY) === "1";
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
    const vid = window.helpers.normalizeMediaId(raw.vid);
    if (!vid) return null;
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
      url: window.helpers.buildWatchUrl(vid, { idx: rawIdx }),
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
    lsSet(DB_EXISTS_MARKER_KEY, "1");
    return record;
  }

  async function canReadExistingDb() {
    if (dbPromise || lsGet(DB_EXISTS_MARKER_KEY) === "1") {
      return true;
    }
    return hasExistingDb();
  }

  async function getEntry(vid, idx) {
    if (!isEnabled()) return null;
    if (!(await canReadExistingDb())) return null;
    const key = makeKey(vid, idx);
    const entry = await runTx("readonly", (store) => store.get(key));
    return entry ? normalizeRecord(entry) : null;
  }

  async function getEntriesByVids(vids) {
    const result = new Map();
    if (!isEnabled()) return result;
    if (!Array.isArray(vids) || vids.length === 0) return result;
    const uniqueVids = [];
    const seen = new Set();
    for (const raw of vids) {
      const vid = window.helpers.normalizeMediaId(raw);
      if (!vid || seen.has(vid)) continue;
      seen.add(vid);
      uniqueVids.push(vid);
    }
    if (uniqueVids.length === 0) return result;
    if (!(await canReadExistingDb())) return result;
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

  async function getEntriesByKeys(items) {
    const result = new Map();
    if (!isEnabled()) return result;
    if (!Array.isArray(items) || items.length === 0) return result;
    const uniqueKeys = [];
    const seen = new Set();
    for (const raw of items) {
      let key = "";
      if (typeof raw === "string") {
        key = raw.trim();
      } else if (raw && typeof raw === "object") {
        const vid = window.helpers.normalizeMediaId(raw.vid);
        if (vid) {
          key = makeKey(vid, raw.idx);
        }
      }
      if (!key || seen.has(key)) continue;
      seen.add(key);
      uniqueKeys.push(key);
    }
    if (uniqueKeys.length === 0) return result;
    if (!(await canReadExistingDb())) return result;
    const db = await openDb();
    if (!db) return result;
    return new Promise((resolve) => {
      try {
        const tx = db.transaction(STORE_NAME, "readonly");
        const store = tx.objectStore(STORE_NAME);
        for (const key of uniqueKeys) {
          const req = store.get(key);
          req.onsuccess = () => {
            if (req.result) {
              const normalized = normalizeRecord(req.result);
              if (normalized) {
                result.set(key, normalized);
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
    if (await canReadExistingDb()) {
      await runTx("readwrite", (store) => store.clear());
    }
    lsRemove(DB_EXISTS_MARKER_KEY);
    const activePromise = dbPromise;
    dbPromise = null;
    if (activePromise) {
      try {
        const db = await activePromise;
        if (db && typeof db.close === "function") {
          db.close();
        }
      } catch {
        /* ignore */
      }
    }
    if (isIndexedDbSupported() && typeof indexedDB.deleteDatabase === "function") {
      await new Promise((resolve) => {
        try {
          const req = indexedDB.deleteDatabase(DB_NAME);
          if (!req || typeof req !== "object") {
            resolve();
            return;
          }
          req.onsuccess = () => resolve();
          req.onerror = () => resolve();
          req.onblocked = () => resolve();
        } catch {
          resolve();
        }
      });
    }
    return true;
  }

  async function purgeExpired(nowMs) {
    if (lsGet(PREF_RETENTION_KEY) === null && !isEnabled()) return 0;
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
      return { ok: false, error: I18n.t("Empty file") };
    }
    let parsed;
    try {
      parsed = JSON.parse(rawText);
    } catch {
      return { ok: false, error: I18n.t("Invalid JSON syntax") };
    }
    let items;
    if (Array.isArray(parsed)) {
      items = parsed;
    } else if (parsed && typeof parsed === "object" && Array.isArray(parsed.entries)) {
      items = parsed.entries;
    } else {
      return { ok: false, error: I18n.t("Missing entries array") };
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
      return { ok: false, error: I18n.t("No valid watch history entries found") };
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
      return { ok: false, error: I18n.t("Browser storage is unavailable") };
    }
    await runTx("readwrite", (store) => {
      validation.entries.forEach((entry) => store.put(entry));
    });
    if (validation.entries.length > 0) {
      lsSet(DB_EXISTS_MARKER_KEY, "1");
    }
    return {
      ok: true,
      imported: validation.entries.length,
      skipped: validation.skipped,
    };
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
    DB_EXISTS_MARKER_KEY,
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
    buildVideoUrl: (vid, idx) => window.helpers.buildWatchUrl(vid, { idx }),
    computeProgress,
    shouldResume,
    hasExplicitTimestamp,
    isIndexedDbSupported,
    hasExistingDb,
    openDb,
    saveProgress,
    getEntry,
    getEntriesByVids,
    getEntriesByKeys,
    listEntries,
    removeEntry,
    clearAll,
    purgeExpired,
    exportJson,
    validateImportPayload,
    importJson,
    formatDuration: (seconds) => window.helpers.formatDuration(seconds),
    _resetForTests,
  };
})();

/* @license-end */
