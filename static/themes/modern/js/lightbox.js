/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  "use strict";

  var t = function (key, params) {
    if (window.I18n && typeof window.I18n.t === "function") {
      return window.I18n.t(key, params);
    }
    return key;
  };

  function prefersReducedMotion() {
    return Boolean(
      window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches
    );
  }

  function normalizeItems(rawItems) {
    if (!Array.isArray(rawItems)) return [];
    var out = [];
    for (var i = 0; i < rawItems.length; i++) {
      var entry = rawItems[i];
      if (typeof entry === "string" && entry) {
        out.push({ src: entry, alt: "" });
      } else if (entry && typeof entry === "object" && entry.src) {
        out.push({ src: String(entry.src), alt: String(entry.alt || "") });
      }
    }
    return out;
  }

  function touchDistance(t1, t2) {
    var dx = t2.clientX - t1.clientX;
    var dy = t2.clientY - t1.clientY;
    return Math.hypot(dx, dy);
  }

  var overlay = null;
  var stage = null;
  var imgEl = null;
  var spinnerEl = null;
  var errorEl = null;
  var retryBtn = null;
  var errorOpenLink = null;
  var counterEl = null;
  var openOriginalLink = null;
  var closeBtn = null;
  var prevBtn = null;
  var nextBtn = null;
  var zoomBtns = [];

  var items = [];
  var currentIdx = 0;
  var zoomMode = "fit";
  var customScale = 1;
  var panX = 0;
  var panY = 0;
  var dragging = false;
  var activePointerId = null;
  var dragStartX = 0;
  var dragStartY = 0;
  var touchStartX = 0;
  var touchStartY = 0;
  var touchSwipeDismissing = false;
  var pinchActive = false;
  var pinchStartDist = 0;
  var pinchStartScale = 1;
  var lastTapTime = 0;
  var lastTouchZoomTime = 0;
  var loadSeq = 0;
  var previousFocus = null;
  var inertEls = [];
  var cachedGeom = null;
  var gestureRafId = 0;
  var lastAppliedZoomMode = null;
  var lastAppliedOneToOne = null;
  var lastAppliedFit = null;
  var lastAppliedCursor = "";
  var handledKeydownEvents = typeof WeakSet === "function" ? new WeakSet() : null;

  function getScale() {
    if (zoomMode === "fit" || zoomMode === "1") return 1;
    if (zoomMode === "custom") return customScale;
    return Number(zoomMode) || 1;
  }

  function invalidateGeometry() {
    cachedGeom = null;
  }

  function measureGeometry() {
    if (!stage || !imgEl) {
      cachedGeom = null;
      return null;
    }
    var stageRect =
      typeof stage.getBoundingClientRect === "function"
        ? stage.getBoundingClientRect()
        : { width: stage.clientWidth || 0, height: stage.clientHeight || 0 };
    cachedGeom = {
      stageW: stageRect.width || stage.clientWidth || 0,
      stageH: stageRect.height || stage.clientHeight || 0,
      clientW: imgEl.clientWidth || 0,
      clientH: imgEl.clientHeight || 0,
      naturalW: imgEl.naturalWidth || 0,
      naturalH: imgEl.naturalHeight || 0,
    };
    return cachedGeom;
  }

  function getMaxPan() {
    if (!stage || !imgEl) return { maxX: 0, maxY: 0 };
    var geom = cachedGeom || measureGeometry();
    if (!geom) return { maxX: 0, maxY: 0 };
    var stageW = geom.stageW;
    var stageH = geom.stageH;
    var scale = getScale();
    var baseW =
      zoomMode === "1" ? geom.naturalW || geom.clientW || 0 : geom.clientW || geom.naturalW || 0;
    var baseH =
      zoomMode === "1" ? geom.naturalH || geom.clientH || 0 : geom.clientH || geom.naturalH || 0;
    var contentW = baseW * scale;
    var contentH = baseH * scale;
    return {
      maxX: Math.max(0, (contentW - stageW) / 2),
      maxY: Math.max(0, (contentH - stageH) / 2),
    };
  }

  function clampPan() {
    var bounds = getMaxPan();
    panX = Math.max(-bounds.maxX, Math.min(bounds.maxX, panX));
    panY = Math.max(-bounds.maxY, Math.min(bounds.maxY, panY));
  }

  function canPan() {
    if (zoomMode === "fit") return false;
    if (zoomMode === "1") {
      var bounds = getMaxPan();
      return bounds.maxX > 0 || bounds.maxY > 0;
    }
    return getScale() > 1;
  }

  function cancelGestureFrame() {
    if (gestureRafId) {
      if (typeof window.cancelAnimationFrame === "function") {
        window.cancelAnimationFrame(gestureRafId);
      }
      gestureRafId = 0;
    }
  }

  function scheduleGestureTransform() {
    if (typeof window.requestAnimationFrame === "function") {
      if (!gestureRafId) {
        gestureRafId = window.requestAnimationFrame(function () {
          gestureRafId = 0;
          applyZoomTransform();
        });
      }
      return;
    }
    applyZoomTransform();
  }

  function flushGestureTransform() {
    if (gestureRafId) {
      cancelGestureFrame();
    }
    applyZoomTransform();
  }

  function applyZoomTransform() {
    if (!imgEl) return;
    var scale = getScale();
    var isFit = zoomMode === "fit";
    var isOneToOne = zoomMode === "1";

    if (isOneToOne !== lastAppliedOneToOne) {
      imgEl.classList.toggle("max-h-[82vh]", !isOneToOne);
      imgEl.classList.toggle("max-w-[92vw]", !isOneToOne);
      imgEl.classList.toggle("object-contain", !isOneToOne);
      imgEl.classList.toggle("max-h-none", isOneToOne);
      imgEl.classList.toggle("max-w-none", isOneToOne);
      imgEl.classList.toggle("shrink-0", isOneToOne);
      lastAppliedOneToOne = isOneToOne;
      measureGeometry();
    }
    if (isFit !== lastAppliedFit) {
      imgEl.classList.toggle("transition-transform", isFit);
      imgEl.classList.toggle("duration-150", isFit);
      lastAppliedFit = isFit;
    }

    var nextCursor;
    if (isFit) {
      panX = 0;
      panY = 0;
      imgEl.style.transform = "";
      nextCursor = "zoom-in";
    } else if (isOneToOne) {
      clampPan();
      imgEl.style.transform = panX || panY ? "translate(" + panX + "px, " + panY + "px)" : "";
      nextCursor = canPan() ? (dragging ? "grabbing" : "grab") : "zoom-in";
    } else if (scale > 1) {
      clampPan();
      imgEl.style.transform =
        "translate(" + panX + "px, " + panY + "px) scale(" + scale.toFixed(3) + ")";
      nextCursor = dragging ? "grabbing" : "grab";
    } else {
      panX = 0;
      panY = 0;
      imgEl.style.transform = "";
      nextCursor = "zoom-in";
    }

    if (nextCursor !== lastAppliedCursor) {
      imgEl.style.cursor = nextCursor;
      lastAppliedCursor = nextCursor;
    }

    if (zoomMode !== lastAppliedZoomMode) {
      lastAppliedZoomMode = zoomMode;
      zoomBtns.forEach(function (btn) {
        var active = btn.dataset.zoomMode === zoomMode;
        btn.setAttribute("aria-pressed", active ? "true" : "false");
        btn.classList.toggle("bg-primary", active);
        btn.classList.toggle("text-on-primary", active);
        btn.classList.toggle("bg-black/60", !active);
        btn.classList.toggle("text-white", !active);
      });
    }
  }

  function setZoom(mode, scaleVal, deferTransform) {
    var modeChanged = mode !== zoomMode;
    zoomMode = mode;
    if (mode === "custom") {
      customScale = Math.max(1, Math.min(3, scaleVal || 1));
    } else {
      customScale = mode === "fit" ? 1 : Number(mode) || 1;
    }
    if (mode === "fit") {
      panX = 0;
      panY = 0;
    }
    if (modeChanged && !deferTransform) {
      measureGeometry();
    }
    if (deferTransform) {
      scheduleGestureTransform();
    } else {
      cancelGestureFrame();
      applyZoomTransform();
    }
  }

  function toggleDoubleTapZoom() {
    if (zoomMode !== "fit") {
      setZoom("fit");
    } else {
      setZoom("2");
    }
  }

  function setLoadingState(loading, hasError) {
    if (spinnerEl) {
      spinnerEl.classList.toggle("hidden", !loading);
      spinnerEl.classList.toggle("flex", loading);
    }
    if (errorEl) {
      errorEl.classList.toggle("hidden", !hasError);
      errorEl.classList.toggle("flex", hasError);
    }
    if (imgEl) {
      imgEl.classList.toggle("opacity-0", loading || hasError);
      imgEl.classList.toggle("hidden", hasError);
    }
  }

  function loadCurrentImage() {
    if (!items.length || !imgEl) return;
    var item = items[currentIdx];
    var seq = ++loadSeq;
    setLoadingState(true, false);

    if (openOriginalLink) {
      openOriginalLink.setAttribute("href", item.src);
    }
    if (errorOpenLink) {
      errorOpenLink.setAttribute("href", item.src);
    }

    var multi = items.length > 1;
    imgEl.alt =
      item.alt ||
      (multi
        ? t("Image %(current)s of %(total)s", {
            current: currentIdx + 1,
            total: items.length,
          })
        : t("Image"));

    imgEl.onload = function () {
      if (seq !== loadSeq) return;
      setLoadingState(false, false);
      measureGeometry();
    };
    imgEl.onerror = function () {
      if (seq !== loadSeq) return;
      setLoadingState(false, true);
      invalidateGeometry();
    };
    imgEl.src = item.src;
    if (imgEl.complete && imgEl.naturalWidth > 0) {
      if (seq === loadSeq) {
        setLoadingState(false, false);
        measureGeometry();
      }
    }
  }

  function cancelActiveDrag(releaseCapture) {
    if (releaseCapture && activePointerId !== null && imgEl && imgEl.releasePointerCapture) {
      try {
        imgEl.releasePointerCapture(activePointerId);
      } catch {
        // Ignore capture release errors.
      }
    }
    dragging = false;
    activePointerId = null;
    cancelGestureFrame();
  }

  function showIndex(idx) {
    if (!items.length || !imgEl) return;
    cancelActiveDrag(true);
    pinchActive = false;
    touchSwipeDismissing = false;
    lastTapTime = 0;
    lastTouchZoomTime = 0;
    invalidateGeometry();
    currentIdx = ((idx % items.length) + items.length) % items.length;
    setZoom("fit");
    if (stage) {
      stage.style.transform = "";
      stage.style.opacity = "";
    }
    var multi = items.length > 1;
    if (prevBtn) prevBtn.classList.toggle("hidden", !multi);
    if (nextBtn) nextBtn.classList.toggle("hidden", !multi);
    if (counterEl) {
      counterEl.classList.toggle("hidden", !multi);
      if (multi) {
        counterEl.textContent = currentIdx + 1 + " / " + items.length;
        window.helpers?.announce?.(
          t("Image %(current)s of %(total)s", {
            current: currentIdx + 1,
            total: items.length,
          }),
          "polite"
        );
      }
    }
    loadCurrentImage();
  }

  function getFocusableControls() {
    var list = [];
    if (openOriginalLink && !openOriginalLink.classList.contains("hidden")) {
      list.push(openOriginalLink);
    }
    if (closeBtn) list.push(closeBtn);
    if (items.length > 1) {
      if (prevBtn) list.push(prevBtn);
      if (nextBtn) list.push(nextBtn);
    }
    if (errorEl && !errorEl.classList.contains("hidden")) {
      if (retryBtn) list.push(retryBtn);
      if (errorOpenLink) list.push(errorOpenLink);
    }
    for (var i = 0; i < zoomBtns.length; i++) {
      list.push(zoomBtns[i]);
    }
    return list;
  }

  function handleLightboxKeydown(ev) {
    if (!overlay || overlay.classList.contains("hidden")) return;
    if (handledKeydownEvents) {
      if (handledKeydownEvents.has(ev)) return;
      handledKeydownEvents.add(ev);
    } else if (ev._mikuLightboxHandled) {
      return;
    } else {
      ev._mikuLightboxHandled = true;
    }
    if (ev.key === "Escape") {
      ev.preventDefault();
      if (typeof ev.stopPropagation === "function") ev.stopPropagation();
      close();
    } else if (ev.key === "ArrowLeft" && items.length > 1) {
      ev.preventDefault();
      if (typeof ev.stopPropagation === "function") ev.stopPropagation();
      showIndex(currentIdx - 1);
    } else if (ev.key === "ArrowRight" && items.length > 1) {
      ev.preventDefault();
      if (typeof ev.stopPropagation === "function") ev.stopPropagation();
      showIndex(currentIdx + 1);
    } else if (ev.key === "+" || ev.key === "=") {
      ev.preventDefault();
      if (typeof ev.stopPropagation === "function") ev.stopPropagation();
      var s = getScale();
      setZoom(s < 1.5 ? "1.5" : "2");
    } else if (ev.key === "-") {
      ev.preventDefault();
      if (typeof ev.stopPropagation === "function") ev.stopPropagation();
      var cur = getScale();
      setZoom(cur > 1.5 ? "1.5" : "fit");
    } else if (ev.key === "0") {
      ev.preventDefault();
      if (typeof ev.stopPropagation === "function") ev.stopPropagation();
      setZoom("fit");
    } else if (ev.key === "Tab") {
      ev.preventDefault();
      if (typeof ev.stopPropagation === "function") ev.stopPropagation();
      var focusables = getFocusableControls();
      if (!focusables.length) return;
      var idx = focusables.indexOf(document.activeElement);
      var nextIdx =
        idx === -1
          ? ev.shiftKey
            ? focusables.length - 1
            : 0
          : (idx + (ev.shiftKey ? -1 : 1) + focusables.length) % focusables.length;
      focusables[nextIdx].focus();
    }
  }

  function ensureOverlay() {
    if (overlay) return;
    overlay = document.createElement("div");
    overlay.id = "miku-lightbox";
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.setAttribute("tabindex", "-1");
    overlay.setAttribute("aria-label", t("Image viewer"));
    overlay.className =
      "fixed inset-0 z-50 hidden flex-col items-center justify-center bg-black/92 p-4";

    var topBar = document.createElement("div");
    topBar.className =
      "absolute top-0 inset-x-0 z-20 flex items-center justify-between gap-3 px-4 py-3 bg-linear-to-b from-black/70 to-transparent";

    counterEl = document.createElement("span");
    counterEl.setAttribute("data-lightbox-counter", "1");
    counterEl.setAttribute("aria-live", "polite");
    counterEl.setAttribute("aria-atomic", "true");
    counterEl.className =
      "hidden rounded-full bg-black/65 px-3 py-1 text-xs font-semibold text-white tabular-nums select-none";

    var topActions = document.createElement("div");
    topActions.className = "ml-auto flex items-center gap-2";

    openOriginalLink = document.createElement("a");
    openOriginalLink.setAttribute("data-lightbox-open-original", "1");
    openOriginalLink.setAttribute("target", "_blank");
    openOriginalLink.setAttribute("rel", "noopener noreferrer");
    openOriginalLink.setAttribute("aria-label", t("Open original"));
    openOriginalLink.setAttribute("title", t("Open original"));
    openOriginalLink.className =
      "inline-flex h-10 items-center gap-1.5 rounded-full bg-black/60 px-3.5 text-xs font-medium text-white hover:bg-black/80 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-primary";
    openOriginalLink.innerHTML =
      '<i class="icon ion-md-open text-base" aria-hidden="true"></i><span></span>';
    var openSpan = openOriginalLink.querySelector("span");
    if (openSpan) openSpan.textContent = t("Open original");

    closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.setAttribute("data-lightbox-close", "1");
    closeBtn.setAttribute("aria-label", t("Close"));
    closeBtn.className =
      "inline-flex h-10 w-10 items-center justify-center rounded-full bg-black/60 text-white hover:bg-black/80 transition-colors cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-primary";
    closeBtn.innerHTML = '<i class="icon ion-ios-close text-2xl" aria-hidden="true"></i>';

    topActions.append(openOriginalLink, closeBtn);
    topBar.append(counterEl, topActions);

    prevBtn = document.createElement("button");
    prevBtn.type = "button";
    prevBtn.setAttribute("data-lightbox-prev", "1");
    prevBtn.setAttribute("aria-label", t("Previous image"));
    prevBtn.className =
      "hidden absolute left-4 top-1/2 -translate-y-1/2 z-20 not-[.hidden]:inline-flex h-10 w-10 items-center justify-center rounded-full bg-black/60 text-white hover:bg-black/80 transition-colors cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-primary";
    prevBtn.innerHTML = '<i class="icon ion-ios-arrow-back text-xl" aria-hidden="true"></i>';

    nextBtn = document.createElement("button");
    nextBtn.type = "button";
    nextBtn.setAttribute("data-lightbox-next", "1");
    nextBtn.setAttribute("aria-label", t("Next image"));
    nextBtn.className =
      "hidden absolute right-4 top-1/2 -translate-y-1/2 z-20 not-[.hidden]:inline-flex h-10 w-10 items-center justify-center rounded-full bg-black/60 text-white hover:bg-black/80 transition-colors cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-primary";
    nextBtn.innerHTML = '<i class="icon ion-ios-arrow-forward text-xl" aria-hidden="true"></i>';

    stage = document.createElement("div");
    stage.setAttribute("data-lightbox-stage", "1");
    stage.className =
      "relative flex items-center justify-center overflow-hidden w-full h-full touch-none";

    spinnerEl = document.createElement("div");
    spinnerEl.setAttribute("data-lightbox-spinner", "1");
    spinnerEl.setAttribute("role", "status");
    spinnerEl.setAttribute("aria-label", t("Loading"));
    spinnerEl.className = "hidden absolute inset-0 items-center justify-center pointer-events-none";
    spinnerEl.innerHTML =
      '<span class="inline-block h-8 w-8 rounded-full border-2 border-white/30 border-t-white animate-spin" aria-hidden="true"></span>';

    errorEl = document.createElement("div");
    errorEl.setAttribute("data-lightbox-error", "1");
    errorEl.setAttribute("role", "alert");
    errorEl.className =
      "hidden flex-col items-center gap-3 rounded-2xl bg-surface-container-high/95 px-6 py-5 text-center text-on-surface shadow-xl max-w-sm";
    var errText = document.createElement("p");
    errText.className = "text-sm font-medium";
    errText.textContent = t("Failed to load image");
    var errBtns = document.createElement("div");
    errBtns.className = "flex flex-wrap items-center justify-center gap-2";
    retryBtn = document.createElement("button");
    retryBtn.type = "button";
    retryBtn.setAttribute("data-lightbox-retry", "1");
    retryBtn.className = "md3-button md3-button-filled py-1.5! text-xs!";
    retryBtn.textContent = t("Retry");
    errorOpenLink = document.createElement("a");
    errorOpenLink.setAttribute("target", "_blank");
    errorOpenLink.setAttribute("rel", "noopener noreferrer");
    errorOpenLink.className = "md3-button md3-button-tonal py-1.5! text-xs!";
    errorOpenLink.textContent = t("Open original");
    errBtns.append(retryBtn, errorOpenLink);
    errorEl.append(errText, errBtns);

    imgEl = document.createElement("img");
    imgEl.alt = "";
    imgEl.draggable = false;
    imgEl.className =
      "rounded-lg shadow-2xl select-none max-h-[82vh] max-w-[92vw] object-contain transition-transform duration-150";
    stage.append(spinnerEl, errorEl, imgEl);

    var controlsBar = document.createElement("div");
    controlsBar.className =
      "absolute bottom-4 left-1/2 -translate-x-1/2 z-20 flex items-center gap-2";

    var zoomGroup = document.createElement("div");
    zoomGroup.className = "flex items-center gap-1 rounded-full bg-black/65 p-1";
    [
      { mode: "fit", label: t("Fit") },
      { mode: "1", label: "1x" },
      { mode: "1.5", label: "1.5x" },
      { mode: "2", label: "2x" },
    ].forEach(function (z) {
      var zBtn = document.createElement("button");
      zBtn.type = "button";
      zBtn.dataset.zoomMode = z.mode;
      zBtn.setAttribute("aria-pressed", z.mode === "fit" ? "true" : "false");
      zBtn.className =
        "px-2.5 py-1 rounded-full text-xs font-medium transition-colors cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-primary";
      zBtn.textContent = z.label;
      zBtn.addEventListener("click", function () {
        setZoom(z.mode);
      });
      zoomBtns.push(zBtn);
      zoomGroup.appendChild(zBtn);
    });
    controlsBar.appendChild(zoomGroup);

    overlay.append(topBar, prevBtn, stage, nextBtn, controlsBar);
    document.body.appendChild(overlay);

    closeBtn.addEventListener("click", close);
    prevBtn.addEventListener("click", function () {
      showIndex(currentIdx - 1);
    });
    nextBtn.addEventListener("click", function () {
      showIndex(currentIdx + 1);
    });
    retryBtn.addEventListener("click", function () {
      loadCurrentImage();
    });
    overlay.addEventListener("click", function (ev) {
      if (ev.target === overlay || ev.target === stage) {
        close();
      } else if (
        typeof overlay.focus === "function" &&
        (ev.target === imgEl ||
          (typeof overlay.contains === "function" && !overlay.contains(document.activeElement)))
      ) {
        try {
          overlay.focus({ preventScroll: true });
        } catch {
          overlay.focus();
        }
      }
    });
    overlay.addEventListener("keydown", function (ev) {
      if (!overlay || overlay.classList.contains("hidden")) return;
      handleLightboxKeydown(ev);
      if (typeof ev.stopPropagation === "function") {
        ev.stopPropagation();
      }
    });

    imgEl.addEventListener("dblclick", function (ev) {
      ev.preventDefault();
      if (Date.now() - lastTouchZoomTime < 500) return;
      toggleDoubleTapZoom();
    });

    imgEl.addEventListener("pointerdown", function (ev) {
      if (pinchActive || activePointerId !== null) return;
      measureGeometry();
      if (!canPan()) return;
      dragging = true;
      activePointerId = ev.pointerId;
      dragStartX = ev.clientX - panX;
      dragStartY = ev.clientY - panY;
      if (imgEl.setPointerCapture) {
        try {
          imgEl.setPointerCapture(ev.pointerId);
        } catch {
          // Ignore capture errors.
        }
      }
      applyZoomTransform();
    });
    imgEl.addEventListener("pointermove", function (ev) {
      if (!dragging || pinchActive) return;
      if (activePointerId !== null && ev.pointerId !== activePointerId) return;
      panX = ev.clientX - dragStartX;
      panY = ev.clientY - dragStartY;
      scheduleGestureTransform();
    });
    imgEl.addEventListener("pointerup", function (ev) {
      if (activePointerId !== null && ev.pointerId !== activePointerId) return;
      activePointerId = null;
      if (!dragging) return;
      dragging = false;
      flushGestureTransform();
    });
    imgEl.addEventListener("pointercancel", function (ev) {
      if (activePointerId !== null && ev.pointerId !== activePointerId) return;
      activePointerId = null;
      dragging = false;
      flushGestureTransform();
    });

    stage.addEventListener(
      "touchstart",
      function (ev) {
        if (ev.touches.length === 2) {
          pinchActive = true;
          touchSwipeDismissing = false;
          cancelActiveDrag(true);
          pinchStartDist = touchDistance(ev.touches[0], ev.touches[1]);
          pinchStartScale = getScale();
          measureGeometry();
          return;
        }
        if (ev.touches.length !== 1) return;
        pinchActive = false;
        touchSwipeDismissing = false;
        touchStartX = ev.touches[0].clientX;
        touchStartY = ev.touches[0].clientY;
      },
      { passive: true }
    );
    stage.addEventListener(
      "touchmove",
      function (ev) {
        if (pinchActive && ev.touches.length === 2 && pinchStartDist > 0) {
          var dist = touchDistance(ev.touches[0], ev.touches[1]);
          var nextScale = pinchStartScale * (dist / pinchStartDist);
          if (nextScale <= 1.02) {
            setZoom("fit", undefined, true);
          } else {
            setZoom("custom", nextScale, true);
          }
          return;
        }
        if (ev.touches.length !== 1 || zoomMode !== "fit") return;
        var dx = ev.touches[0].clientX - touchStartX;
        var dy = ev.touches[0].clientY - touchStartY;
        if (Math.abs(dy) > 16 && Math.abs(dy) > Math.abs(dx) * 1.4) {
          touchSwipeDismissing = true;
          if (!prefersReducedMotion()) {
            stage.style.transform = "translateY(" + dy + "px)";
            stage.style.opacity = String(Math.max(0.25, 1 - Math.abs(dy) / 300));
          }
        }
      },
      { passive: true }
    );
    stage.addEventListener(
      "touchend",
      function (ev) {
        if (pinchActive) {
          if (!ev.touches || ev.touches.length < 2) {
            pinchActive = false;
            flushGestureTransform();
          }
          return;
        }
        if (!ev.changedTouches || !ev.changedTouches.length) return;
        var dx = ev.changedTouches[0].clientX - touchStartX;
        var dy = ev.changedTouches[0].clientY - touchStartY;

        if (touchSwipeDismissing) {
          touchSwipeDismissing = false;
          stage.style.transform = "";
          stage.style.opacity = "";
          if (Math.abs(dy) > 84 && zoomMode === "fit") {
            close();
            return;
          }
        }

        if (Math.abs(dx) < 12 && Math.abs(dy) < 12) {
          var now = Date.now();
          if (now - lastTapTime < 300) {
            lastTapTime = 0;
            lastTouchZoomTime = now;
            toggleDoubleTapZoom();
            return;
          }
          lastTapTime = now;
        }

        if (zoomMode !== "fit") return;
        if (Math.abs(dx) > 48 && Math.abs(dx) > Math.abs(dy) * 1.4 && items.length > 1) {
          showIndex(dx < 0 ? currentIdx + 1 : currentIdx - 1);
        }
      },
      { passive: true }
    );
    stage.addEventListener(
      "touchcancel",
      function () {
        pinchActive = false;
        pinchStartDist = 0;
        touchSwipeDismissing = false;
        lastTapTime = 0;
        cancelActiveDrag(true);
        if (stage) {
          stage.style.transform = "";
          stage.style.opacity = "";
        }
        applyZoomTransform();
      },
      { passive: true }
    );

    document.addEventListener("keydown", handleLightboxKeydown);

    window.addEventListener("resize", function () {
      if (!isOpen()) return;
      measureGeometry();
      if (zoomMode !== "fit") {
        applyZoomTransform();
      }
    });
  }

  function open(rawItems, startIndex, invoker, opts) {
    var normalized = normalizeItems(rawItems);
    if (!normalized.length) return;
    var wasOpen = isOpen();
    ensureOverlay();
    items = normalized;
    if (opts && opts.label) {
      overlay.setAttribute("aria-label", opts.label);
    } else {
      overlay.setAttribute("aria-label", t("Image viewer"));
    }

    if (!wasOpen) {
      previousFocus = invoker || document.activeElement;
      if (previousFocus === document.body && invoker) previousFocus = invoker;
      inertEls = [];
    } else if (
      invoker &&
      (!overlay || typeof overlay.contains !== "function" || !overlay.contains(invoker))
    ) {
      previousFocus = invoker;
    }

    Array.prototype.forEach.call(document.body.children, function (el) {
      if (
        el === overlay ||
        el.tagName === "SCRIPT" ||
        el.tagName === "STYLE" ||
        el.id === "live-announcer-polite" ||
        el.id === "live-announcer-assertive" ||
        el.inert
      ) {
        return;
      }
      el.inert = true;
      inertEls.push(el);
    });

    overlay.classList.remove("hidden");
    overlay.classList.add("flex");
    if (!wasOpen) {
      window.helpers?.registerOverlay?.(overlay);
    }
    showIndex(Number(startIndex) || 0);
    if (closeBtn) closeBtn.focus();
  }

  function close() {
    if (!overlay || overlay.classList.contains("hidden")) return;
    cancelActiveDrag(true);
    invalidateGeometry();
    pinchActive = false;
    touchSwipeDismissing = false;
    lastTapTime = 0;
    lastTouchZoomTime = 0;
    loadSeq++;
    overlay.classList.add("hidden");
    overlay.classList.remove("flex");
    window.helpers?.unregisterOverlay?.(overlay);
    if (stage) {
      stage.style.transform = "";
      stage.style.opacity = "";
    }
    if (imgEl) {
      imgEl.onload = null;
      imgEl.onerror = null;
      imgEl.removeAttribute("src");
    }
    items = [];
    inertEls.forEach(function (el) {
      el.inert = false;
    });
    inertEls = [];
    if (previousFocus && typeof previousFocus.focus === "function") {
      previousFocus.focus();
    }
    previousFocus = null;
  }

  function isOpen() {
    return Boolean(overlay && !overlay.classList.contains("hidden"));
  }

  window.MikuLightbox = {
    open: open,
    close: close,
    isOpen: isOpen,
  };
})();

/* @license-end */
