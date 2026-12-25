/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

/**
 * Shared comment loading, sub-comment expand/fold, and VOD component bootstrap
 * for video.html.
 */
(function () {
  "use strict";

  function updateDownloadDropdown() {
    const btn = document.getElementById("download-btn");
    const hasOptions = Boolean(
      window.download_options &&
      ((window.download_options.videos && window.download_options.videos.length > 0) ||
        (window.download_options.audios && window.download_options.audios.length > 0) ||
        (window.download_options.progressive && window.download_options.progressive.length > 0))
    );
    if (window.MikuDownload && typeof window.MikuDownload.setOptions === "function")
      window.MikuDownload.setOptions(window.download_options || null);
    if (btn) {
      const form = btn.closest("form");
      btn.removeAttribute("aria-busy");
      btn.removeAttribute("title");
      btn.disabled = !(hasOptions || Boolean(form && form.dataset && form.dataset.directUrl));
    }
  }

  window.updateDownloadDropdown = updateDownloadDropdown;

  document.addEventListener("DOMContentLoaded", function () {
    const MSG_FOLD = I18n.t("Fold");
    const MSG_SHOW_MORE = I18n.t("Show more");
    const MSG_MORE_REPLIES = I18n.t("Load more replies");
    const MSG_LOADING_DOTS = I18n.t("Loading...");
    const MSG_LOAD_FAILED = I18n.t("Load failed");
    const MSG_LOAD_MORE_COMMENTS = I18n.t("Load more comments");

    function focusTarget(el) {
      if (!el) return;
      if (!el.hasAttribute("tabindex") && !el.matches("a[href], button, input, select, textarea")) {
        el.setAttribute("tabindex", "-1");
      }
      el.focus();
    }

    function applyCommentClamping(root) {
      if (!root) return;
      root.querySelectorAll(".comment-text:not([data-clamp-init])").forEach((el) => {
        el.dataset.clampInit = "1";
        el.classList.add("line-clamp-5");
        if (el.scrollHeight > el.clientHeight + 2) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className =
            "comment-expand-btn inline-flex items-center min-h-6 py-1 text-xs font-medium text-primary hover:underline cursor-pointer mt-0.5";
          btn.dataset.expanded = "0";
          btn.setAttribute("aria-expanded", "false");
          btn.textContent = MSG_SHOW_MORE;
          el.insertAdjacentElement("afterend", btn);
        } else {
          el.classList.remove("line-clamp-5");
        }
      });
    }

    function repliesLabel(btn) {
      const c = Number(btn.dataset.count);
      if (typeof I18n.n === "function") {
        return I18n.n("%(count)s reply", "%(count)s replies", c, { count: c });
      }
      return c === 1
        ? I18n.t("%(count)s reply", { count: c })
        : I18n.t("%(count)s replies", { count: c });
    }

    function paintSubToggle(btn, slot, expanded) {
      btn.dataset.expanded = expanded ? "1" : "0";
      btn.setAttribute("aria-expanded", expanded ? "true" : "false");
      const label = btn.querySelector("span");
      if (!label) return;
      if (expanded) {
        if (!slot.dataset.foldLabel) slot.dataset.foldLabel = label.textContent;
        label.textContent = MSG_FOLD;
      } else if (slot.dataset.foldLabel) {
        label.textContent = slot.dataset.foldLabel;
      }
    }

    function hasMediaPlayerContext() {
      return Boolean(
        document.getElementById("player") ||
        document.getElementById("player-wrapper") ||
        document.querySelector("video, audio")
      );
    }

    function stripOrphanTimestamps(root) {
      if (!root || hasMediaPlayerContext()) return;
      root.querySelectorAll(".comment-timestamp").forEach((el) => {
        if (el.tagName !== "BUTTON") return;
        const span = document.createElement("span");
        span.textContent = el.textContent;
        el.replaceWith(span);
      });
    }

    const MAX_CONCURRENT_COMMENT_PICS = 4;
    const COMMENT_PIC_ROOT_MARGIN = "200px 0px";
    let commentPicObserver = null;
    const picQueue = [];
    const picQueueSet = new Set();
    const picInFlight = new Map();

    function canDeferCommentPics() {
      if (
        typeof IntersectionObserver !== "function" ||
        typeof document.createElement !== "function"
      ) {
        return false;
      }
      const probe = document.createElement("template");
      return Boolean(
        probe && probe.content && typeof probe.content.querySelectorAll === "function"
      );
    }

    function prepareCommentFragment(html) {
      const tpl = document.createElement("template");
      tpl.innerHTML = html;
      tpl.content.querySelectorAll(".comment-pic-link img[src]").forEach((img) => {
        const src = img.getAttribute("src");
        if (!src) return;
        img.dataset.lazySrc = src;
        img.removeAttribute("src");
      });
      return tpl.content;
    }

    function removeFromPicQueue(img) {
      if (!picQueueSet.has(img)) return;
      picQueueSet.delete(img);
      const idx = picQueue.indexOf(img);
      if (idx !== -1) picQueue.splice(idx, 1);
    }

    function releaseInFlightPic(img, { restoreLazySrc = false } = {}) {
      const entry = picInFlight.get(img);
      if (!entry) return;
      entry.release(restoreLazySrc);
    }

    function prunePicInFlight() {
      for (const img of Array.from(picInFlight.keys())) {
        if (!img || img.isConnected === false || img.complete) {
          releaseInFlightPic(img);
        }
      }
    }

    function releaseContainerPics(container) {
      if (!container) return;
      const isOwned = (img) =>
        !img ||
        img.isConnected === false ||
        (typeof container.contains === "function" && container.contains(img));
      for (const img of Array.from(picQueueSet)) {
        if (isOwned(img)) removeFromPicQueue(img);
      }
      for (const img of Array.from(picInFlight.keys())) {
        if (isOwned(img)) releaseInFlightPic(img);
      }
      if (typeof container.querySelectorAll === "function") {
        container.querySelectorAll(".comment-pic-link img").forEach((img) => {
          removeFromPicQueue(img);
          releaseInFlightPic(img);
          if (commentPicObserver) commentPicObserver.unobserve(img);
        });
      }
    }

    function pumpCommentPicQueue() {
      prunePicInFlight();
      while (picInFlight.size < MAX_CONCURRENT_COMMENT_PICS && picQueue.length > 0) {
        const img = picQueue.shift();
        picQueueSet.delete(img);
        if (!img || !img.dataset || !img.dataset.lazySrc || img.isConnected === false) continue;
        const targetSrc = img.dataset.lazySrc;
        delete img.dataset.lazySrc;
        delete img.dataset.picObserved;
        if (commentPicObserver) commentPicObserver.unobserve(img);
        let settled = false;
        const cleanupListeners = () => {
          if (typeof img.removeEventListener === "function") {
            img.removeEventListener("load", finish);
            img.removeEventListener("error", finish);
          }
        };
        const finish = () => {
          if (settled) return;
          settled = true;
          cleanupListeners();
          picInFlight.delete(img);
          pumpCommentPicQueue();
        };
        const release = (restoreLazySrc) => {
          if (settled) return;
          settled = true;
          cleanupListeners();
          picInFlight.delete(img);
          if (restoreLazySrc && !img.complete && img.isConnected !== false) {
            img.dataset.lazySrc = targetSrc;
            if (typeof img.removeAttribute === "function") {
              img.removeAttribute("src");
            }
          }
        };
        picInFlight.set(img, { targetSrc, release });
        if (typeof img.addEventListener === "function") {
          img.addEventListener("load", finish, { once: true });
          img.addEventListener("error", finish, { once: true });
        }
        img.setAttribute("src", targetSrc);
        if (img.complete) finish();
      }
    }

    function ensureCommentPicObserver() {
      if (commentPicObserver || typeof IntersectionObserver !== "function")
        return commentPicObserver;
      commentPicObserver = new IntersectionObserver(
        (entries) => {
          for (const entry of entries) {
            const img = entry.target;
            if (!img || !img.dataset || !img.dataset.lazySrc) {
              if (commentPicObserver && img) commentPicObserver.unobserve(img);
              continue;
            }
            if (entry.isIntersecting) {
              if (!picInFlight.has(img) && !picQueueSet.has(img)) {
                picQueueSet.add(img);
                picQueue.push(img);
              }
            } else {
              removeFromPicQueue(img);
            }
          }
          pumpCommentPicQueue();
        },
        { rootMargin: COMMENT_PIC_ROOT_MARGIN }
      );
      return commentPicObserver;
    }

    function observeCommentPictures(root) {
      if (!root || typeof root.querySelectorAll !== "function") return;
      const observer = ensureCommentPicObserver();
      if (!observer) return;
      root.querySelectorAll(".comment-pic-link img[data-lazy-src]").forEach((img) => {
        if (img.dataset.picObserved === "1") return;
        img.dataset.picObserved = "1";
        observer.observe(img);
      });
    }

    function pauseCommentPicQueue() {
      picQueue.length = 0;
      picQueueSet.clear();
      for (const img of Array.from(picInFlight.keys())) {
        releaseInFlightPic(img, { restoreLazySrc: true });
      }
      if (commentPicObserver) {
        commentPicObserver.disconnect();
        commentPicObserver = null;
      }
      if (typeof document.querySelectorAll === "function") {
        document.querySelectorAll(".comment-pic-link img[data-pic-observed]").forEach((img) => {
          delete img.dataset.picObserved;
        });
      }
    }

    function hydrateHtmlInto(container, html) {
      releaseContainerPics(container);
      if (canDeferCommentPics()) {
        container.innerHTML = "";
        container.appendChild(prepareCommentFragment(html));
        observeCommentPictures(container);
      } else {
        container.innerHTML = html;
      }
    }

    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("pagehide", () => {
        pauseCommentPicQueue();
      });
      window.addEventListener("pageshow", (event) => {
        if (event && event.persisted) {
          observeCommentPictures(document);
        }
      });
    }

    let downloadScriptAttached = false;

    function loadDownloadScript(src) {
      return window.helpers.loadScript("download", src, {
        isReady: () => Boolean(window.MikuDownload),
        getResult: () => window.MikuDownload,
        notReadyMessage: "MikuDownload unavailable after script load",
        loadErrorMessage: "Failed to load download script",
      });
    }

    const dlForm = document.getElementById("download-form");
    if (dlForm) {
      if (window.MikuDownload) {
        window.MikuDownload.attach(dlForm);
        downloadScriptAttached = true;
      } else if (dlForm.dataset && dlForm.dataset.downloadScript) {
        dlForm.addEventListener("submit", function onLazyDownloadSubmit(e) {
          if (downloadScriptAttached) return;
          e.preventDefault();
          const src = dlForm.dataset.downloadScript;
          if (!src) return;
          loadDownloadScript(src)
            .then((dl) => {
              if (!downloadScriptAttached) {
                if (typeof dl.setOptions === "function") {
                  dl.setOptions(window.download_options || null);
                }
                if (typeof dl.attach === "function") {
                  dl.attach(dlForm);
                }
                downloadScriptAttached = true;
                dlForm.removeEventListener("submit", onLazyDownloadSubmit);
              }
              if (typeof dlForm.requestSubmit === "function") {
                dlForm.requestSubmit();
              } else {
                dlForm.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
              }
            })
            .catch((err) => {
              console.error("[download] failed to load script:", err);
            });
        });
      }
    }

    if (window.is_live) return;

    const cspNonce = window.helpers?.getCspNonce?.() || "";
    const headers = cspNonce ? { "X-CSP-Nonce": cspNonce } : {};

    const playerWrapper = document.getElementById("player-placeholder-wrapper");
    if (playerWrapper && window.current_vid && !window.is_progressive_audio) {
      const initialPlaceholderHtml = playerWrapper.innerHTML;
      const ep = encodeURIComponent(window.ep_id || "");
      const audioParam = window.is_audio ? "&audio_only=1" : "";
      const atoParam = window.ato ? "&ato=1" : "";
      const hasMse =
        typeof window.ManagedMediaSource !== "undefined" ||
        typeof window.WebKitMediaSource !== "undefined" ||
        typeof window.MediaSource !== "undefined";
      const progressiveParam = hasMse ? "" : "&progressive=1";
      const playerUrl = `/api/component/player/${window.current_vid}/${window.idx}?ep_id=${ep}${audioParam}${atoParam}${progressiveParam}`;

      function renderPlayerLoadError() {
        playerWrapper.innerHTML = "";
        const frame = document.createElement("div");
        frame.id = "player-wrapper";
        frame.className =
          "relative w-full bg-black md:rounded-xl rounded-none overflow-hidden shadow-2xl aspect-video";
        frame.style.maxHeight = "85vh";

        const overlay = document.createElement("div");
        overlay.dataset.playerLoadError = "1";
        overlay.className =
          "absolute inset-0 z-50 flex flex-col items-center justify-center gap-4 bg-black/90 px-6 text-center";

        const iconWrap = document.createElement("div");
        iconWrap.className =
          "w-14 h-14 rounded-full bg-red-900/30 text-red-400 flex items-center justify-center";
        const warnIcon = document.createElement("i");
        warnIcon.className = "icon ion-ios-warning text-2xl";
        warnIcon.setAttribute("aria-hidden", "true");
        iconWrap.appendChild(warnIcon);

        const title = document.createElement("p");
        title.className = "text-base font-semibold text-white";
        title.textContent = MSG_LOAD_FAILED;

        const actions = document.createElement("div");
        actions.className = "flex flex-wrap items-center justify-center gap-3";

        const retryBtn = document.createElement("button");
        retryBtn.type = "button";
        retryBtn.className = "md3-button md3-button-filled";
        const retryIcon = document.createElement("i");
        retryIcon.className = "icon ion-md-refresh";
        retryIcon.setAttribute("aria-hidden", "true");
        const retryLabel = document.createElement("span");
        retryLabel.textContent = I18n.t("Retry");
        retryBtn.append(retryIcon, retryLabel);
        retryBtn.addEventListener("click", () => {
          playerWrapper.innerHTML = initialPlaceholderHtml;
          loadPlayer();
        });

        const originLink = document.createElement("a");
        originLink.href = `https://www.bilibili.com/video/${encodeURIComponent(window.current_vid)}`;
        originLink.target = "_blank";
        originLink.rel = "noopener noreferrer";
        originLink.className = "md3-button md3-button-tonal";
        const originIcon = document.createElement("i");
        originIcon.className = "icon ion-md-open";
        originIcon.setAttribute("aria-hidden", "true");
        const originLabel = document.createElement("span");
        originLabel.textContent = I18n.t("Watch on Bilibili");
        originLink.append(originIcon, originLabel);

        actions.append(retryBtn, originLink);
        overlay.append(iconWrap, title, actions);
        frame.appendChild(overlay);
        playerWrapper.appendChild(frame);
      }

      let playerFetchController = null;
      let isPageHidden = false;

      function getWatchPrefetchRegistry() {
        if (
          !window._mikuWatchPrefetch ||
          !(window._mikuWatchPrefetch.timeline instanceof Map) ||
          !(window._mikuWatchPrefetch.danmaku instanceof Map)
        ) {
          window._mikuWatchPrefetch = {
            timeline: new Map(),
            danmaku: new Map(),
          };
        }
        return window._mikuWatchPrefetch;
      }

      function makePrefetchKey(vid, idx, url) {
        return `${String(vid)}:${Number(idx) || 0}:${url}`;
      }

      function abortAndClearWatchPrefetches() {
        const reg = window._mikuWatchPrefetch;
        if (!reg) return;
        for (const kind of ["timeline", "danmaku"]) {
          const map = reg[kind];
          if (!(map instanceof Map)) continue;
          for (const entry of map.values()) {
            if (entry && entry.controller) {
              try {
                entry.controller.abort();
              } catch {
                /* ignore */
              }
            }
          }
          map.clear();
        }
      }

      function startWatchPrefetches() {
        if (typeof fetch !== "function") return;
        abortAndClearWatchPrefetches();
        const reg = getWatchPrefetchRegistry();
        const vid = window.current_vid;
        const idx = window.idx || 0;

        const timelineAudioParam = window.is_audio ? "?audio_only=1" : "";
        const timelineUrl = `/api/component/timeline/${encodeURIComponent(vid)}/${idx}${timelineAudioParam}`;
        const timelineCtrl = typeof AbortController !== "undefined" ? new AbortController() : null;
        const timelineOpts = timelineCtrl ? { signal: timelineCtrl.signal } : undefined;
        const timelinePromise = fetch(timelineUrl, timelineOpts).then((r) =>
          r.ok ? r.json() : null
        );
        timelinePromise.catch(() => {});
        reg.timeline.set(makePrefetchKey(vid, idx, timelineUrl), {
          vid: String(vid),
          idx: Number(idx) || 0,
          url: timelineUrl,
          controller: timelineCtrl,
          promise: timelinePromise,
        });

        const hasMse =
          typeof MediaSource !== "undefined" || typeof window.ManagedMediaSource !== "undefined";
        if (hasMse && !window.is_live && !window.is_progressive_audio) {
          if (typeof window.loadStreamingScript === "function") {
            window.loadStreamingScript("dash").catch(() => {});
          } else if (
            window.helpers &&
            typeof window.helpers.loadScript === "function" &&
            typeof window.helpers.versionedUrl === "function"
          ) {
            const dashUrl = window.helpers.versionedUrl("/static/vjs/dash.min.js");
            window.helpers
              .loadScript("dash", dashUrl, {
                async: true,
                isReady: () => typeof window.dashjs !== "undefined",
                notReadyMessage: "Streaming library dash loaded without registering global",
                loadErrorMessage: `Failed to load ${dashUrl}`,
              })
              .catch(() => {});
          }
        }

        const danmakuEnabled =
          window.helpers && typeof window.helpers.isDanmakuEnabled === "function"
            ? window.helpers.isDanmakuEnabled()
            : true;
        if (!window.is_audio && window.danmaku_url && danmakuEnabled) {
          const danmakuUrl = String(window.danmaku_url);
          const danmakuCtrl = typeof AbortController !== "undefined" ? new AbortController() : null;
          const danmakuOpts = danmakuCtrl ? { signal: danmakuCtrl.signal } : undefined;
          const danmakuPromise = fetch(danmakuUrl, danmakuOpts).then((r) => {
            if (!r.ok) throw new Error("Danmaku HTTP " + r.status);
            return r.json();
          });
          danmakuPromise.catch(() => {});
          reg.danmaku.set(makePrefetchKey(vid, idx, danmakuUrl), {
            vid: String(vid),
            idx: Number(idx) || 0,
            url: danmakuUrl,
            controller: danmakuCtrl,
            promise: danmakuPromise,
          });
        }
      }

      function loadPlayer() {
        if (playerFetchController) {
          try {
            playerFetchController.abort();
          } catch {
            /* ignore */
          }
          playerFetchController = null;
        }
        const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
        playerFetchController = ctrl;
        const fetchOpts = ctrl ? { headers, signal: ctrl.signal } : { headers };
        fetch(playerUrl, fetchOpts)
          .then((r) => {
            if (!r.ok) throw new Error(`HTTP ${r.status}`);
            return r.text();
          })
          .then((html) => {
            if (playerFetchController === ctrl) playerFetchController = null;
            if (isPageHidden || ctrl?.signal?.aborted) return;
            playerWrapper.innerHTML = "";
            const range = document.createRange();
            playerWrapper.appendChild(range.createContextualFragment(html));
            setTimeout(updateDownloadDropdown, 100);
          })
          .catch((err) => {
            if (playerFetchController === ctrl) playerFetchController = null;
            if (isPageHidden || ctrl?.signal?.aborted || err?.name === "AbortError") return;
            abortAndClearWatchPrefetches();
            console.error("[player] refresh failed:", err);
            renderPlayerLoadError();
          });
      }

      if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
        window.addEventListener("pagehide", () => {
          isPageHidden = true;
          abortAndClearWatchPrefetches();
          if (playerFetchController) {
            try {
              playerFetchController.abort();
            } catch {
              /* ignore */
            }
            playerFetchController = null;
          }
        });
        window.addEventListener("pageshow", (event) => {
          isPageHidden = false;
          if (!event || !event.persisted) return;
          if (
            !document.getElementById("player") ||
            playerWrapper.querySelector("[data-player-load-error]")
          ) {
            playerWrapper.innerHTML = initialPlaceholderHtml;
            loadPlayer();
          }
        });
      }

      startWatchPrefetches();
      loadPlayer();
    }

    const commentsContainer = document.getElementById("comments-loader-container");
    if (commentsContainer && window.current_vid && !window.is_progressive_audio) {
      const initialCommentsHtml = commentsContainer.innerHTML;
      const commentsUrl = `/api/component/meta/${window.current_vid}/${window.idx}`;
      let commentsFetchController = null;
      let commentsInitialLoading = false;
      let commentsLoaded = false;
      let isCommentsPageHidden = false;

      function renderCommentsLoadError() {
        const commentsTitle = I18n.t("Comments");
        const commentsFailed = I18n.t("Failed to load comments, please try again later");
        const retryText = I18n.t("Retry");

        commentsContainer.innerHTML = "";
        const card = document.createElement("div");
        card.dataset.commentsLoadError = "1";
        card.className =
          "bg-surface-container-low text-on-surface rounded-3xl p-5 md:p-6 shadow-xs mb-6";

        const heading = document.createElement("h2");
        heading.className = "text-lg font-bold mb-4 text-on-surface flex items-center gap-2";
        const chatIcon = document.createElement("i");
        chatIcon.className = "icon ion-ios-chatbubbles";
        chatIcon.setAttribute("aria-hidden", "true");
        const headingText = document.createElement("span");
        headingText.textContent = commentsTitle;
        heading.append(chatIcon, headingText);

        const body = document.createElement("div");
        body.className = "flex flex-col items-center justify-center text-center py-10 px-4 gap-4";

        const iconWrap = document.createElement("div");
        iconWrap.className =
          "w-12 h-12 rounded-full bg-surface-container-high flex items-center justify-center text-on-surface-variant";
        const alertIcon = document.createElement("i");
        alertIcon.className = "icon ion-md-alert text-2xl";
        alertIcon.setAttribute("aria-hidden", "true");
        iconWrap.appendChild(alertIcon);

        const message = document.createElement("p");
        message.setAttribute("role", "alert");
        message.setAttribute("aria-live", "off");
        message.className = "text-sm text-on-surface-variant max-w-md";
        message.textContent = commentsFailed;

        const retryBtn = document.createElement("button");
        retryBtn.type = "button";
        retryBtn.dataset.commentsRetry = "1";
        retryBtn.className = "md3-button md3-button-tonal";
        const retryIcon = document.createElement("i");
        retryIcon.className = "icon ion-md-refresh";
        retryIcon.setAttribute("aria-hidden", "true");
        const retryLabel = document.createElement("span");
        retryLabel.textContent = retryText;
        retryBtn.append(retryIcon, retryLabel);
        retryBtn.addEventListener("click", () => {
          if (commentsInitialLoading || commentsFetchController) return;
          commentsContainer.innerHTML = initialCommentsHtml;
          loadComments();
        });

        body.append(iconWrap, message, retryBtn);
        card.append(heading, body);
        commentsContainer.appendChild(card);
        window.helpers?.announce?.(commentsFailed, "assertive");
      }

      function loadComments() {
        if (commentsInitialLoading || commentsFetchController) return;
        commentsInitialLoading = true;
        const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
        commentsFetchController = ctrl;
        const fetchOpts = ctrl ? { headers, signal: ctrl.signal } : { headers };
        fetch(commentsUrl, fetchOpts)
          .then((r) => {
            if (!r.ok) throw new Error(`HTTP ${r.status}`);
            return r.text();
          })
          .then((html) => {
            if (commentsFetchController === ctrl) {
              commentsFetchController = null;
              commentsInitialLoading = false;
            }
            if (isCommentsPageHidden || ctrl?.signal?.aborted) return;
            hydrateHtmlInto(commentsContainer, html);
            commentsLoaded = true;
            stripOrphanTimestamps(commentsContainer);
            applyCommentClamping(commentsContainer);
          })
          .catch((err) => {
            if (commentsFetchController === ctrl) {
              commentsFetchController = null;
              commentsInitialLoading = false;
            }
            if (isCommentsPageHidden || ctrl?.signal?.aborted || err?.name === "AbortError") return;
            console.error("[comments] fetch failed:", err);
            renderCommentsLoadError();
          });
      }

      if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
        window.addEventListener("pagehide", () => {
          isCommentsPageHidden = true;
          if (commentsFetchController) {
            try {
              commentsFetchController.abort();
            } catch {
              /* ignore */
            }
            commentsFetchController = null;
          }
          commentsInitialLoading = false;
        });
        window.addEventListener("pageshow", (event) => {
          isCommentsPageHidden = false;
          if (event && event.persisted) {
            if (commentsLoaded) {
              observeCommentPictures(commentsContainer);
            } else if (!commentsInitialLoading && !commentsFetchController) {
              commentsContainer.innerHTML = initialCommentsHtml;
              loadComments();
            }
          }
        });
      }

      loadComments();
    }

    function getPageUpperMid(el) {
      return (
        el?.dataset.upperMid || document.getElementById("comments-sort-bar")?.dataset.upperMid || ""
      );
    }

    function fetchSubPage(vid, root, page, commentType, upperMid) {
      const typeParam = commentType ? `&type=${encodeURIComponent(commentType)}` : "";
      const resolvedUpperMid = upperMid || getPageUpperMid();
      const upperParam = resolvedUpperMid
        ? `&upper_mid=${encodeURIComponent(resolvedUpperMid)}`
        : "";
      return fetch(
        `/api/component/comments/${vid}/${root}?page=${encodeURIComponent(page)}${typeParam}${upperParam}`,
        {
          headers,
        }
      )
        .then((r) => {
          if (!r.ok) throw new Error(`HTTP ${r.status}`);
          return r.text();
        })
        .then((html) => {
          let pageEl;
          if (canDeferCommentPics()) {
            const frag = prepareCommentFragment(html);
            pageEl = frag.querySelector(".sub-comments-page");
          } else {
            const tmp = document.createElement("div");
            tmp.innerHTML = html;
            pageEl = tmp.querySelector(".sub-comments-page");
          }
          if (!pageEl) throw new Error("Invalid sub-comment response");
          return pageEl;
        });
    }

    function appendSubPage(slot, pageEl) {
      const existing = new Set(
        Array.from(slot.querySelectorAll("[data-rpid]"), (el) => el.dataset.rpid)
      );
      let firstNewEl = null;
      let addedCount = 0;
      pageEl.querySelectorAll("[data-rpid]").forEach((el) => {
        if (existing.has(el.dataset.rpid)) {
          el.remove();
        } else {
          existing.add(el.dataset.rpid);
          if (!firstNewEl) firstNewEl = el;
          addedCount += 1;
        }
      });
      const more = slot.querySelector(".sub-more-btn");
      slot.insertBefore(pageEl, more || null);
      observeCommentPictures(pageEl);
      stripOrphanTimestamps(pageEl);
      if (!slot.classList.contains("hidden")) {
        applyCommentClamping(pageEl);
      }
      return {
        isEnd: pageEl.dataset.isEnd === "true",
        page: Number(pageEl.dataset.page),
        firstNewEl,
        addedCount,
      };
    }

    const MSG_LOAD_FAILED_RETRY = I18n.t("Load failed. Tap to retry");
    const MSG_NO_COMMENTS_YET = I18n.t("No comments yet");
    const MSG_SORT_FAILED_NEWEST = I18n.t("Couldn't switch to Newest comments");
    const MSG_SORT_FAILED_HOT = I18n.t("Couldn't switch to Hot comments");
    const MSG_RETRY = I18n.t("Retry");

    const LOAD_MORE_ERROR_CLASSES = [
      "bg-error-container/70",
      "hover:bg-error-container",
      "text-on-error-container",
      "dark:bg-error-container/40",
      "dark:hover:bg-error-container/60",
      "dark:text-error",
    ];

    function setLoadMoreErrorState(moreBtn, isError) {
      if (!moreBtn) return;
      const icon = moreBtn.querySelector("i.icon");
      moreBtn.classList.toggle("md3-button-tonal", !isError);
      LOAD_MORE_ERROR_CLASSES.forEach((cls) => {
        moreBtn.classList.toggle(cls, isError);
      });
      if (isError) {
        moreBtn.dataset.error = "1";
      } else {
        delete moreBtn.dataset.error;
      }
      if (icon) {
        icon.classList.toggle("ion-ios-arrow-down", !isError);
        icon.classList.toggle("ion-md-refresh", isError);
      }
    }

    function setSubErrorState(btn, isError, defaultClasses) {
      if (!btn) return;
      btn.classList.toggle("text-error", isError);
      btn.classList.toggle("font-medium", isError);
      (defaultClasses || []).forEach((cls) => {
        btn.classList.toggle(cls, !isError);
      });
      if (isError) {
        btn.dataset.error = "1";
      } else {
        delete btn.dataset.error;
      }
    }

    function setSortErrorBanner(message, retryMode) {
      const banner = document.getElementById("comments-sort-error");
      if (!banner) return;
      if (!message) {
        banner.classList.add("hidden");
        banner.classList.remove("flex");
        return;
      }
      const msgEl = banner.querySelector("[data-comments-sort-error-msg]");
      if (msgEl) msgEl.textContent = message;
      const retryBtn = banner.querySelector("[data-comments-sort-retry]");
      if (retryBtn) {
        retryBtn.dataset.sortMode = String(retryMode || "3");
      }
      banner.classList.remove("hidden");
      banner.classList.add("flex");
    }

    function setSortLoadingState(list, isLoading) {
      document.querySelectorAll(".comment-sort-btn").forEach((btn) => {
        btn.disabled = isLoading;
      });
      const spinner = document.getElementById("comments-sort-spinner");
      if (spinner) {
        spinner.classList.toggle("hidden", !isLoading);
        spinner.classList.toggle("inline-flex", isLoading);
      }
      if (list) {
        if (isLoading) {
          list.setAttribute("aria-busy", "true");
          list.classList.add("opacity-50", "pointer-events-none");
        } else {
          list.removeAttribute("aria-busy");
          list.classList.remove("opacity-50", "pointer-events-none");
        }
      }
    }

    function ensureSubMoreBtn(slot, btn) {
      if (slot.dataset.loaded === "1" || slot.querySelector(".sub-more-btn")) return;
      const more = document.createElement("button");
      more.type = "button";
      more.className =
        "sub-more-btn mt-2 flex items-center gap-1 min-h-6 py-1 text-xs text-on-surface-variant/70 hover:text-primary transition-colors cursor-pointer";
      more.dataset.next = "2";
      const label = document.createElement("span");
      label.textContent = MSG_MORE_REPLIES;
      more.appendChild(label);
      more.addEventListener("click", () => {
        if (more.dataset.loading === "1") return;
        more.dataset.loading = "1";
        setSubErrorState(more, false, ["text-on-surface-variant/70"]);
        label.textContent = MSG_LOADING_DOTS;
        fetchSubPage(
          btn.dataset.vid,
          btn.dataset.root,
          more.dataset.next,
          btn.dataset.commentType,
          btn.dataset.upperMid
        )
          .then((pageEl) => {
            const st = appendSubPage(slot, pageEl);
            more.dataset.next = String(st.page + 1);
            if (st.addedCount > 0) {
              window.helpers?.announce?.(
                I18n.t("Loaded %(count)s more replies", { count: st.addedCount }),
                "polite"
              );
            }
            if (st.isEnd) {
              const hadFocus =
                document.activeElement === more || more.contains(document.activeElement);
              slot.dataset.loaded = "1";
              more.remove();
              slot.dataset.foldLabel = repliesLabel(btn);
              if (hadFocus) {
                focusTarget(st.firstNewEl || btn);
              }
            } else {
              label.textContent = MSG_MORE_REPLIES;
            }
          })
          .catch(() => {
            setSubErrorState(more, true, ["text-on-surface-variant/70"]);
            label.textContent = MSG_LOAD_FAILED_RETRY;
            window.helpers?.announce?.(MSG_LOAD_FAILED_RETRY, "assertive");
          })
          .finally(() => {
            delete more.dataset.loading;
          });
      });
      slot.appendChild(more);
    }

    let commentsLoading = false;
    window.loadMoreComments = async function (vid, idx) {
      if (commentsLoading) return;
      const cursorEl = document.getElementById("comments-cursor");
      const moreContainer = document.getElementById("comments-load-more-container");
      const moreBtn = document.getElementById("comments-load-more-btn");
      const label = moreBtn ? moreBtn.querySelector("span") : null;
      if (!cursorEl) return;
      const next = cursorEl.dataset.nextOffset;
      if (!next || cursorEl.dataset.isEnd === "true") {
        if (moreContainer) moreContainer.classList.add("hidden");
        return;
      }

      const previousNext = next;
      commentsLoading = true;
      setLoadMoreErrorState(moreBtn, false);
      if (moreBtn) moreBtn.disabled = true;
      if (label) label.textContent = MSG_LOADING_DOTS;

      try {
        const commentType = moreBtn?.dataset.commentType || "";
        const typeParam = commentType ? `&type=${encodeURIComponent(commentType)}` : "";
        const mode = cursorEl.dataset.mode || "";
        const modeParam = mode ? `&mode=${encodeURIComponent(mode)}` : "";
        const upperMid = getPageUpperMid(moreBtn);
        const upperParam = upperMid ? `&upper_mid=${encodeURIComponent(upperMid)}` : "";
        const r = await fetch(
          `/api/component/comments/${vid}/${idx}/more?next=${encodeURIComponent(next)}${typeParam}${modeParam}${upperParam}`,
          { headers }
        );
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const html = await r.text();
        const list = document.getElementById("comments-list");
        let firstNewEl = null;
        let addedCount = 0;
        if (list && cursorEl) {
          let parsedRoot;
          if (canDeferCommentPics()) {
            parsedRoot = prepareCommentFragment(html);
          } else {
            parsedRoot = document.createElement("div");
            parsedRoot.innerHTML = html;
          }
          const newCursor = parsedRoot.querySelector("#comments-cursor");
          const items = parsedRoot.querySelectorAll("[data-rpid]");
          const existing = new Set(
            Array.from(list.querySelectorAll("[data-rpid]"), (el) => el.dataset.rpid)
          );
          items.forEach((el) => {
            if (!existing.has(el.dataset.rpid)) {
              existing.add(el.dataset.rpid);
              if (!firstNewEl) firstNewEl = el;
              addedCount += 1;
              list.appendChild(el);
            }
          });
          if (newCursor) {
            cursorEl.dataset.nextOffset = newCursor.dataset.nextOffset;
            cursorEl.dataset.isEnd = newCursor.dataset.isEnd;
            if (newCursor.dataset.mode) cursorEl.dataset.mode = newCursor.dataset.mode;
          }
          observeCommentPictures(list);
          stripOrphanTimestamps(list);
          applyCommentClamping(list);
        }
        if (addedCount > 0) {
          window.helpers?.announce?.(
            I18n.t("Loaded %(count)s more comments", { count: addedCount }),
            "polite"
          );
        }
        const cursorRepeated = cursorEl && cursorEl.dataset.nextOffset === previousNext;
        const isEnd =
          !cursorEl ||
          cursorEl.dataset.isEnd === "true" ||
          !cursorEl.dataset.nextOffset ||
          cursorRepeated;
        if (isEnd) {
          const hadFocus =
            moreContainer &&
            (document.activeElement === moreBtn || moreContainer.contains(document.activeElement));
          if (moreContainer) moreContainer.classList.add("hidden");
          if (hadFocus) {
            focusTarget(firstNewEl || (list && list.lastElementChild) || list);
          }
        } else {
          if (label) label.textContent = MSG_LOAD_MORE_COMMENTS;
          if (moreBtn) moreBtn.disabled = false;
        }
      } catch (err) {
        console.error("[comments] load more failed:", err);
        setLoadMoreErrorState(moreBtn, true);
        if (label) label.textContent = MSG_LOAD_FAILED_RETRY;
        if (moreBtn) moreBtn.disabled = false;
        window.helpers?.announce?.(MSG_LOAD_FAILED_RETRY, "assertive");
      } finally {
        commentsLoading = false;
      }
    };

    function paintSortButtons(activeMode) {
      document.querySelectorAll(".comment-sort-btn").forEach((btn) => {
        const isActive = String(btn.dataset.sort) === String(activeMode);
        btn.setAttribute("aria-pressed", isActive ? "true" : "false");
        btn.classList.toggle("text-primary", isActive);
        btn.classList.toggle("font-bold", isActive);
        btn.classList.toggle("text-on-surface-variant", !isActive);
        btn.classList.toggle("hover:text-primary", !isActive);
      });
    }

    function ensureLightbox() {
      return {
        open(items, idx, trigger) {
          if (window.MikuLightbox && typeof window.MikuLightbox.open === "function") {
            const label = I18n.t("Comment images");
            const multi = items.length > 1;
            const mapped = items.map((src, i) => ({
              src,
              alt: multi
                ? I18n.t("Comment image %(current)s of %(total)s", {
                    current: i + 1,
                    total: items.length,
                  })
                : I18n.t("Comment image"),
            }));
            window.MikuLightbox.open(mapped, idx, trigger, { label });
          }
        },
        close() {
          if (window.MikuLightbox && typeof window.MikuLightbox.close === "function") {
            window.MikuLightbox.close();
          }
        },
      };
    }

    stripOrphanTimestamps(document);
    applyCommentClamping(document);

    function getActiveSortMode() {
      return (
        document.getElementById("comments-cursor")?.dataset.mode ||
        document.querySelector(".comment-sort-btn.text-primary")?.dataset.sort ||
        "3"
      );
    }

    function reloadCommentsList({
      vid,
      idx,
      commentType = "",
      targetMode,
      onBeforeFetch,
      onError,
    }) {
      if (commentsLoading) return;
      const list = document.getElementById("comments-list");
      const moreContainer = document.getElementById("comments-load-more-container");
      const moreBtn = document.getElementById("comments-load-more-btn");
      const moreLabel = moreBtn ? moreBtn.querySelector("span") : null;
      if (!vid || !list) return;

      const resolvedTargetMode = String(targetMode || "3");
      const typeParam = commentType ? `&type=${encodeURIComponent(commentType)}` : "";
      const upperMid = getPageUpperMid();
      const upperParam = upperMid ? `&upper_mid=${encodeURIComponent(upperMid)}` : "";

      commentsLoading = true;
      if (typeof onBeforeFetch === "function") onBeforeFetch(resolvedTargetMode);
      setSortLoadingState(list, true);
      fetch(
        `/api/component/comments/${vid}/${idx}/more?mode=${encodeURIComponent(resolvedTargetMode)}${typeParam}${upperParam}`,
        { headers }
      )
        .then((r) => {
          if (!r.ok) throw new Error(`HTTP ${r.status}`);
          return r.text();
        })
        .then((html) => {
          hydrateHtmlInto(list, html);
          if (!list.querySelector("[data-rpid]")) {
            const emptyP = document.createElement("p");
            emptyP.className = "text-center text-on-surface-variant py-8";
            emptyP.textContent = MSG_NO_COMMENTS_YET;
            list.appendChild(emptyP);
          }
          stripOrphanTimestamps(list);
          applyCommentClamping(list);
          const cursorEl = document.getElementById("comments-cursor");
          const activeMode = cursorEl?.dataset.mode || resolvedTargetMode;
          paintSortButtons(activeMode);
          setSortErrorBanner("", activeMode);
          const hasMore =
            cursorEl && cursorEl.dataset.isEnd !== "true" && Boolean(cursorEl.dataset.nextOffset);
          if (moreContainer) moreContainer.classList.toggle("hidden", !hasMore);
          setLoadMoreErrorState(moreBtn, false);
          if (moreBtn) moreBtn.disabled = false;
          if (moreLabel) moreLabel.textContent = MSG_LOAD_MORE_COMMENTS;
        })
        .catch((err) => {
          if (typeof onError === "function") onError(err, resolvedTargetMode);
        })
        .finally(() => {
          commentsLoading = false;
          setSortLoadingState(list, false);
        });
    }

    function switchCommentSort(sortMode, barEl) {
      const bar = barEl || document.getElementById("comments-sort-bar");
      const vid = bar?.dataset.vid || window.current_vid;
      const idx = bar?.dataset.idx !== undefined ? bar.dataset.idx : window.idx || 0;
      const commentType = bar?.dataset.commentType || "";
      const targetMode = String(sortMode || "3");
      const prevMode = getActiveSortMode();

      reloadCommentsList({
        vid,
        idx,
        commentType,
        targetMode,
        onBeforeFetch: (mode) => {
          setSortErrorBanner("", mode);
          paintSortButtons(mode);
        },
        onError: (err, mode) => {
          console.error("[comments] sort switch failed:", err);
          paintSortButtons(prevMode);
          const errorMsg = mode === "2" ? MSG_SORT_FAILED_NEWEST : MSG_SORT_FAILED_HOT;
          setSortErrorBanner(errorMsg, mode);
          window.helpers?.announce?.(errorMsg, "assertive");
        },
      });
    }

    document.addEventListener("click", function (e) {
      const tsBtn = e.target.closest(".comment-timestamp");
      if (tsBtn) {
        const seekSec = Number(tsBtn.dataset.seek);
        const media = document.getElementById("player") || document.querySelector("video, audio");
        if (media && Number.isFinite(seekSec)) {
          media.currentTime = seekSec;
          media.play?.().catch(() => {});
          if (media.getBoundingClientRect().top < 0) {
            media.scrollIntoView({ behavior: "smooth", block: "center" });
          }
        }
        return;
      }

      const expandBtn = e.target.closest(".comment-expand-btn");
      if (expandBtn) {
        const p = expandBtn.previousElementSibling;
        if (p && p.classList.contains("comment-text")) {
          const expanded = expandBtn.dataset.expanded === "1";
          const nextExpanded = !expanded;
          p.classList.toggle("line-clamp-5", expanded);
          expandBtn.dataset.expanded = nextExpanded ? "1" : "0";
          expandBtn.setAttribute("aria-expanded", nextExpanded ? "true" : "false");
          expandBtn.textContent = expanded ? MSG_SHOW_MORE : MSG_FOLD;
        }
        return;
      }

      const picLink = e.target.closest(".comment-pic-link");
      if (picLink && e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
        const container = picLink.closest(".comment-pictures");
        const links = container
          ? Array.from(container.querySelectorAll(".comment-pic-link"))
          : [picLink];
        const items = links
          .map((el) => el.dataset.fullSrc || el.getAttribute("href") || "")
          .filter(Boolean);
        if (items.length) {
          e.preventDefault();
          const idx = Math.max(0, links.indexOf(picLink));
          ensureLightbox().open(items, idx, picLink);
          return;
        }
      }

      const sortBtn = e.target.closest(".comment-sort-btn");
      if (sortBtn) {
        switchCommentSort(sortBtn.dataset.sort || "3", sortBtn.closest("#comments-sort-bar"));
        return;
      }

      const sortRetryBtn = e.target.closest("[data-comments-sort-retry]");
      if (sortRetryBtn) {
        switchCommentSort(
          sortRetryBtn.dataset.sortMode || "3",
          document.getElementById("comments-sort-bar")
        );
        return;
      }

      const inlineRetryBtn = e.target.closest("[data-comments-inline-retry]");
      if (inlineRetryBtn) {
        const bar = document.getElementById("comments-sort-bar");
        const vid = inlineRetryBtn.dataset.vid || bar?.dataset.vid || window.current_vid;
        const idx =
          inlineRetryBtn.dataset.idx !== undefined
            ? inlineRetryBtn.dataset.idx
            : bar?.dataset.idx !== undefined
              ? bar.dataset.idx
              : window.idx || 0;
        const commentType = inlineRetryBtn.dataset.commentType || bar?.dataset.commentType || "";
        const retryLabel = inlineRetryBtn.querySelector("span");

        reloadCommentsList({
          vid,
          idx,
          commentType,
          targetMode: getActiveSortMode(),
          onBeforeFetch: () => {
            inlineRetryBtn.disabled = true;
            if (retryLabel) retryLabel.textContent = MSG_LOADING_DOTS;
          },
          onError: (err) => {
            console.error("[comments] inline retry failed:", err);
            inlineRetryBtn.disabled = false;
            if (retryLabel) retryLabel.textContent = MSG_RETRY;
            window.helpers?.announce?.(MSG_LOAD_FAILED, "assertive");
          },
        });
        return;
      }

      const moreBtn = e.target.closest("#comments-load-more-btn");
      if (moreBtn) {
        const vid = moreBtn.dataset.vid || window.current_vid;
        const idx = moreBtn.dataset.idx !== undefined ? moreBtn.dataset.idx : window.idx || 0;
        window.loadMoreComments(vid, idx);
        return;
      }

      const btn = e.target.closest(".sub-comment-toggle");
      if (!btn) return;
      const vid = btn.dataset.vid;
      const root = btn.dataset.root;
      const slot = btn.closest(".grow")?.querySelector(".sub-comment-slot");
      if (!slot || slot.dataset.loading === "1") return;
      if (slot.dataset.page1) {
        slot.classList.toggle("hidden");
        paintSubToggle(btn, slot, !slot.classList.contains("hidden"));
        return;
      }
      const span = btn.querySelector("span");
      setSubErrorState(btn, false, ["text-primary"]);
      if (span) span.textContent = MSG_LOADING_DOTS;
      slot.dataset.loading = "1";
      fetchSubPage(vid, root, "1", btn.dataset.commentType, btn.dataset.upperMid)
        .then((pageEl) => {
          const st = appendSubPage(slot, pageEl);
          slot.dataset.page1 = "1";
          if (st.isEnd) slot.dataset.loaded = "1";
          else ensureSubMoreBtn(slot, btn);
          slot.dataset.foldLabel = repliesLabel(btn);
          paintSubToggle(btn, slot, true);
        })
        .catch(() => {
          setSubErrorState(btn, true, ["text-primary"]);
          if (span) span.textContent = MSG_LOAD_FAILED_RETRY;
          window.helpers?.announce?.(MSG_LOAD_FAILED_RETRY, "assertive");
        })
        .finally(() => {
          delete slot.dataset.loading;
        });
    });
  });
})();

/* @license-end */
