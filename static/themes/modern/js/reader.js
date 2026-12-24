/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  "use strict";

  var FONT_SIZE_KEY = "miku_reader_font_size";
  var LINE_WIDTH_KEY = "miku_reader_line_width";

  var FONT_SIZE_CLASSES = {
    sm: "prose-sm",
    base: "prose-base",
    lg: "prose-lg",
    xl: "prose-xl",
  };

  var LINE_WIDTH_CLASSES = {
    narrow: "max-w-xl",
    comfortable: "max-w-2xl",
    wide: "max-w-4xl",
  };

  function safeStorageGet(key) {
    try {
      return window.localStorage.getItem(key);
    } catch {
      return null;
    }
  }

  function safeStorageSet(key, value) {
    try {
      window.localStorage.setItem(key, value);
    } catch {
      // Ignore storage quota / privacy mode errors.
    }
  }

  function announce(msg, politeness) {
    if (window.helpers && typeof window.helpers.announce === "function") {
      window.helpers.announce(msg, politeness || "polite");
    }
  }

  function initCoverGallery(openLightbox) {
    var gallery = document.querySelector("[data-reader-gallery]");
    if (!gallery) return;

    var stageImg = gallery.querySelector("[data-gallery-stage-img]");
    var stageBtn = gallery.querySelector("[data-gallery-stage-btn]");
    var prevBtn = gallery.querySelector("[data-gallery-prev]");
    var nextBtn = gallery.querySelector("[data-gallery-next]");
    var counter = gallery.querySelector("[data-gallery-counter]");
    var thumbs = Array.prototype.slice.call(gallery.querySelectorAll("[data-gallery-thumb]"));
    if (!stageImg || !thumbs.length) return;

    var currentIndex = 0;

    function showCover(idx) {
      currentIndex = (idx + thumbs.length) % thumbs.length;
      var activeThumb = thumbs[currentIndex];
      var src = activeThumb.dataset.fullSrc || "";
      if (src) {
        stageImg.src = src;
        if (stageBtn) {
          stageBtn.dataset.fullSrc = src;
          stageBtn.dataset.readerCover = String(currentIndex);
        }
      }
      if (counter) {
        counter.textContent = currentIndex + 1 + " / " + thumbs.length;
      }
      thumbs.forEach(function (btn, i) {
        var isActive = i === currentIndex;
        btn.setAttribute("aria-pressed", isActive ? "true" : "false");
        btn.classList.toggle("border-primary", isActive);
        btn.classList.toggle("ring-2", isActive);
        btn.classList.toggle("ring-primary/30", isActive);
        btn.classList.toggle("border-transparent", !isActive);
        btn.classList.toggle("opacity-70", !isActive);
      });
    }

    if (prevBtn) {
      prevBtn.addEventListener("click", function () {
        showCover(currentIndex - 1);
      });
    }
    if (nextBtn) {
      nextBtn.addEventListener("click", function () {
        showCover(currentIndex + 1);
      });
    }
    thumbs.forEach(function (btn, i) {
      btn.addEventListener("click", function () {
        showCover(i);
      });
    });
    if (stageBtn) {
      stageBtn.addEventListener("click", function () {
        openLightbox(stageBtn.dataset.fullSrc || stageImg.src, stageBtn);
      });
    }
  }

  function createReaderLightbox() {
    var article = document.getElementById("main-article");
    var items = [];
    var seen = new Set();

    function addItem(src, alt) {
      if (!src || seen.has(src)) return;
      seen.add(src);
      items.push({ src: src, alt: alt || "" });
    }

    var galleryThumbs = document.querySelectorAll("[data-gallery-thumb]");
    if (galleryThumbs.length) {
      galleryThumbs.forEach(function (btn) {
        addItem(btn.dataset.fullSrc || "", btn.getAttribute("aria-label") || "");
      });
    } else {
      document.querySelectorAll("[data-reader-cover]").forEach(function (btn) {
        var img = btn.querySelector("img");
        addItem(btn.dataset.fullSrc || (img ? img.src : ""), img ? img.alt : "");
      });
    }

    var inlineImages = [];
    if (article) {
      article.querySelectorAll("img").forEach(function (img) {
        if (!img.classList.contains("rounded-xl")) return;
        var src =
          img.getAttribute("data-full-src") || img.currentSrc || img.getAttribute("src") || "";
        if (!src) return;
        addItem(src, img.getAttribute("alt") || "");
        inlineImages.push({ el: img, src: src });
      });
    }

    var overlay = null;
    var stage = null;
    var imgEl = null;
    var closeBtn = null;
    var prevBtn = null;
    var nextBtn = null;
    var counterEl = null;
    var zoomBtns = [];
    var currentIdx = 0;
    var zoomMode = "fit";
    var panX = 0;
    var panY = 0;
    var dragging = false;
    var dragStartX = 0;
    var dragStartY = 0;
    var touchStartX = 0;
    var touchStartY = 0;
    var previousFocus = null;
    var inertEls = [];

    function applyZoomTransform() {
      if (!imgEl) return;
      if (zoomMode === "fit") {
        panX = 0;
        panY = 0;
        imgEl.className =
          "max-h-[85vh] max-w-[92vw] rounded-lg object-contain shadow-2xl select-none transition-transform duration-150";
        imgEl.style.transform = "";
        imgEl.style.cursor = "zoom-in";
      } else {
        var scale = Number(zoomMode) || 1;
        if (scale <= 1) {
          panX = 0;
          panY = 0;
        }
        imgEl.className =
          "max-h-[85vh] max-w-[92vw] rounded-lg object-contain shadow-2xl select-none";
        imgEl.style.transform = "translate(" + panX + "px, " + panY + "px) scale(" + scale + ")";
        imgEl.style.cursor = scale > 1 ? (dragging ? "grabbing" : "grab") : "zoom-in";
      }
      zoomBtns.forEach(function (btn) {
        var active = btn.dataset.zoomMode === zoomMode;
        btn.setAttribute("aria-pressed", active ? "true" : "false");
        btn.classList.toggle("bg-primary", active);
        btn.classList.toggle("text-on-primary", active);
        btn.classList.toggle("bg-black/60", !active);
        btn.classList.toggle("text-white", !active);
      });
    }

    function setZoom(mode) {
      zoomMode = mode;
      panX = 0;
      panY = 0;
      applyZoomTransform();
    }

    function showIndex(idx) {
      if (!items.length || !imgEl) return;
      currentIdx = (idx + items.length) % items.length;
      var item = items[currentIdx];
      imgEl.src = item.src;
      imgEl.alt = item.alt || I18n.t("Image");
      setZoom("fit");
      var multi = items.length > 1;
      prevBtn.classList.toggle("hidden", !multi);
      nextBtn.classList.toggle("hidden", !multi);
      counterEl.classList.toggle("hidden", !multi);
      if (multi) {
        counterEl.textContent = currentIdx + 1 + " / " + items.length;
      }
    }

    function ensureOverlay() {
      if (overlay) return;
      overlay = document.createElement("div");
      overlay.id = "reader-lightbox";
      overlay.setAttribute("role", "dialog");
      overlay.setAttribute("aria-modal", "true");
      overlay.setAttribute("aria-label", I18n.t("Image viewer"));
      overlay.className =
        "fixed inset-0 z-50 hidden flex-col items-center justify-center bg-black/90 p-4 backdrop-blur-xs";

      closeBtn = document.createElement("button");
      closeBtn.type = "button";
      closeBtn.setAttribute("aria-label", I18n.t("Close"));
      closeBtn.className =
        "absolute top-4 right-4 z-20 inline-flex h-10 w-10 items-center justify-center rounded-full bg-black/60 text-white hover:bg-black/80 transition-colors cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-primary";
      closeBtn.innerHTML = '<i class="icon ion-ios-close text-2xl" aria-hidden="true"></i>';

      prevBtn = document.createElement("button");
      prevBtn.type = "button";
      prevBtn.setAttribute("aria-label", I18n.t("Previous image"));
      prevBtn.className =
        "hidden absolute left-4 top-1/2 -translate-y-1/2 z-20 inline-flex h-10 w-10 items-center justify-center rounded-full bg-black/60 text-white hover:bg-black/80 transition-colors cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-primary";
      prevBtn.innerHTML = '<i class="icon ion-ios-arrow-back text-xl" aria-hidden="true"></i>';

      nextBtn = document.createElement("button");
      nextBtn.type = "button";
      nextBtn.setAttribute("aria-label", I18n.t("Next image"));
      nextBtn.className =
        "hidden absolute right-4 top-1/2 -translate-y-1/2 z-20 inline-flex h-10 w-10 items-center justify-center rounded-full bg-black/60 text-white hover:bg-black/80 transition-colors cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-primary";
      nextBtn.innerHTML = '<i class="icon ion-ios-arrow-forward text-xl" aria-hidden="true"></i>';

      stage = document.createElement("div");
      stage.className = "relative flex items-center justify-center overflow-hidden w-full h-full";

      imgEl = document.createElement("img");
      imgEl.alt = "";
      imgEl.draggable = false;
      stage.appendChild(imgEl);

      var controlsBar = document.createElement("div");
      controlsBar.className =
        "absolute bottom-4 left-1/2 -translate-x-1/2 z-20 flex items-center gap-2";

      counterEl = document.createElement("span");
      counterEl.setAttribute("aria-live", "polite");
      counterEl.className =
        "hidden rounded-full bg-black/65 px-3 py-1 text-xs font-medium text-white tabular-nums select-none";
      controlsBar.appendChild(counterEl);

      var zoomGroup = document.createElement("div");
      zoomGroup.className = "flex items-center gap-1 rounded-full bg-black/65 p-1";
      [
        { mode: "fit", label: I18n.t("Fit") },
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

      overlay.append(closeBtn, prevBtn, stage, nextBtn, controlsBar);
      document.body.appendChild(overlay);

      closeBtn.addEventListener("click", close);
      prevBtn.addEventListener("click", function () {
        showIndex(currentIdx - 1);
      });
      nextBtn.addEventListener("click", function () {
        showIndex(currentIdx + 1);
      });
      overlay.addEventListener("click", function (ev) {
        if (ev.target === overlay || ev.target === stage) close();
      });

      imgEl.addEventListener("pointerdown", function (ev) {
        var scale = zoomMode === "fit" ? 1 : Number(zoomMode) || 1;
        if (scale <= 1) return;
        dragging = true;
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
        if (!dragging) return;
        panX = ev.clientX - dragStartX;
        panY = ev.clientY - dragStartY;
        applyZoomTransform();
      });
      imgEl.addEventListener("pointerup", function () {
        if (!dragging) return;
        dragging = false;
        applyZoomTransform();
      });
      imgEl.addEventListener("pointercancel", function () {
        dragging = false;
        applyZoomTransform();
      });

      stage.addEventListener(
        "touchstart",
        function (ev) {
          if (ev.touches.length !== 1) return;
          touchStartX = ev.touches[0].clientX;
          touchStartY = ev.touches[0].clientY;
        },
        { passive: true }
      );
      stage.addEventListener(
        "touchend",
        function (ev) {
          if (zoomMode !== "fit" && Number(zoomMode) > 1) return;
          if (!ev.changedTouches || !ev.changedTouches.length) return;
          var dx = ev.changedTouches[0].clientX - touchStartX;
          var dy = ev.changedTouches[0].clientY - touchStartY;
          if (Math.abs(dx) > 48 && Math.abs(dx) > Math.abs(dy) * 1.4 && items.length > 1) {
            showIndex(dx < 0 ? currentIdx + 1 : currentIdx - 1);
          }
        },
        { passive: true }
      );

      document.addEventListener("keydown", function (ev) {
        if (!overlay || overlay.classList.contains("hidden")) return;
        if (ev.key === "Escape") {
          ev.preventDefault();
          close();
        } else if (ev.key === "ArrowLeft" && items.length > 1) {
          ev.preventDefault();
          showIndex(currentIdx - 1);
        } else if (ev.key === "ArrowRight" && items.length > 1) {
          ev.preventDefault();
          showIndex(currentIdx + 1);
        } else if (ev.key === "Tab") {
          ev.preventDefault();
          var focusables = [closeBtn];
          if (items.length > 1) {
            focusables.push(prevBtn, nextBtn);
          }
          zoomBtns.forEach(function (b) {
            focusables.push(b);
          });
          var idx = focusables.indexOf(document.activeElement);
          var nextIdx =
            idx === -1
              ? ev.shiftKey
                ? focusables.length - 1
                : 0
              : (idx + (ev.shiftKey ? -1 : 1) + focusables.length) % focusables.length;
          focusables[nextIdx].focus();
        }
      });
    }

    function openBySrc(src, trigger) {
      if (!items.length) return;
      ensureOverlay();
      previousFocus = trigger || document.activeElement;
      inertEls = [];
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

      var startIdx = 0;
      for (var i = 0; i < items.length; i++) {
        if (items[i].src === src) {
          startIdx = i;
          break;
        }
      }
      overlay.classList.remove("hidden");
      overlay.classList.add("flex");
      showIndex(startIdx);
      closeBtn.focus();
    }

    function close() {
      if (!overlay) return;
      overlay.classList.add("hidden");
      overlay.classList.remove("flex");
      if (imgEl) imgEl.removeAttribute("src");
      inertEls.forEach(function (el) {
        el.inert = false;
      });
      inertEls = [];
      if (previousFocus && typeof previousFocus.focus === "function") {
        previousFocus.focus();
      }
      previousFocus = null;
    }

    // Wire single cover button if not using multi-cover gallery.
    if (!document.querySelector("[data-reader-gallery]")) {
      document.querySelectorAll("[data-reader-cover]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          var img = btn.querySelector("img");
          openBySrc(btn.dataset.fullSrc || (img ? img.src : ""), btn);
        });
      });
    }

    // Wire inline article images (with rounded-xl class).
    inlineImages.forEach(function (entry) {
      entry.el.classList.add("cursor-zoom-in");
      entry.el.setAttribute("tabindex", "0");
      entry.el.setAttribute("role", "button");
      entry.el.addEventListener("click", function () {
        openBySrc(entry.src, entry.el);
      });
      entry.el.addEventListener("keydown", function (ev) {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          openBySrc(entry.src, entry.el);
        }
      });
    });

    return { openBySrc: openBySrc, close: close };
  }

  function initReaderToolbar() {
    var article = document.getElementById("main-article");
    if (!article) return;

    var fontDropdown = document.getElementById("reader-font-size");
    var widthDropdown = document.getElementById("reader-line-width");
    var progressBar = document.getElementById("reader-scroll-progress");

    function applyFontSize(size) {
      var resolved = FONT_SIZE_CLASSES[size] ? size : "lg";
      Object.keys(FONT_SIZE_CLASSES).forEach(function (k) {
        article.classList.toggle(FONT_SIZE_CLASSES[k], k === resolved);
      });
      safeStorageSet(FONT_SIZE_KEY, resolved);
    }

    function applyLineWidth(width) {
      var resolved = LINE_WIDTH_CLASSES[width] ? width : "comfortable";
      Object.keys(LINE_WIDTH_CLASSES).forEach(function (k) {
        article.classList.toggle(LINE_WIDTH_CLASSES[k], k === resolved);
      });
      safeStorageSet(LINE_WIDTH_KEY, resolved);
    }

    var savedFont = safeStorageGet(FONT_SIZE_KEY);
    var initialFont = savedFont && FONT_SIZE_CLASSES[savedFont] ? savedFont : "lg";
    applyFontSize(initialFont);

    var savedWidth = safeStorageGet(LINE_WIDTH_KEY);
    var initialWidth = savedWidth && LINE_WIDTH_CLASSES[savedWidth] ? savedWidth : "comfortable";
    applyLineWidth(initialWidth);

    if (fontDropdown && window.helpers && typeof window.helpers.initM3Dropdown === "function") {
      var fontCtrl = window.helpers.initM3Dropdown({
        dropdown: fontDropdown,
        onChange: applyFontSize,
      });
      if (fontCtrl && typeof fontCtrl.setValue === "function") {
        fontCtrl.setValue(initialFont);
      }
    }

    if (widthDropdown && window.helpers && typeof window.helpers.initM3Dropdown === "function") {
      var widthCtrl = window.helpers.initM3Dropdown({
        dropdown: widthDropdown,
        onChange: applyLineWidth,
      });
      if (widthCtrl && typeof widthCtrl.setValue === "function") {
        widthCtrl.setValue(initialWidth);
      }
    }

    if (progressBar) {
      var rafPending = false;
      var updateProgress = function () {
        rafPending = false;
        var rect = article.getBoundingClientRect();
        var total = Math.max(1, article.offsetHeight - window.innerHeight * 0.6);
        var scrolled = Math.min(total, Math.max(0, -rect.top));
        var pct = Math.round((scrolled / total) * 100);
        progressBar.style.width = pct + "%";
      };
      var scheduleProgress = function () {
        if (rafPending) return;
        rafPending = true;
        window.requestAnimationFrame(updateProgress);
      };
      window.addEventListener("scroll", scheduleProgress, { passive: true });
      window.addEventListener("resize", scheduleProgress, { passive: true });
      updateProgress();
    }

    // Dynamic section jump dropdown for h2-h6 headings.
    var jumpWrap = document.getElementById("reader-section-jump-wrap");
    var jumpDropdown = document.getElementById("reader-section-jump");
    var jumpMenu = document.getElementById("reader-section-jump_menu");
    if (jumpWrap && jumpDropdown && jumpMenu) {
      var headings = Array.prototype.slice
        .call(article.querySelectorAll("h2, h3, h4, h5, h6"))
        .filter(function (h) {
          return String(h.textContent || "").trim().length > 0;
        });

      if (headings.length > 0) {
        jumpMenu.replaceChildren();
        headings.forEach(function (h, idx) {
          if (!h.id) {
            h.id = "reader-sec-" + (idx + 1);
          }
          var level = Number(h.tagName.slice(1)) || 2;
          var indentClass = level >= 4 ? "pl-6" : level === 3 ? "pl-4" : "pl-3";
          var opt = document.createElement("button");
          opt.type = "button";
          opt.id = "reader-section-jump_menu-opt-" + idx;
          opt.setAttribute("role", "option");
          opt.setAttribute("tabindex", "-1");
          opt.setAttribute("aria-selected", "false");
          opt.setAttribute("data-value", h.id);
          opt.setAttribute("data-m3-option-value", h.id);
          opt.className =
            "w-full flex items-center justify-between gap-2 rounded-xl " +
            indentClass +
            " pr-3 py-2 text-left text-xs font-medium text-on-surface hover:bg-surface-container-highest transition-colors cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-primary";
          var labelSpan = document.createElement("span");
          labelSpan.setAttribute("data-m3-option-label", "");
          labelSpan.className = "truncate";
          labelSpan.textContent = String(h.textContent || "").trim();
          var checkIcon = document.createElement("i");
          checkIcon.setAttribute("aria-hidden", "true");
          checkIcon.className = "icon ion-md-checkmark text-primary shrink-0 hidden";
          opt.append(labelSpan, checkIcon);
          jumpMenu.appendChild(opt);
        });
        jumpWrap.classList.remove("hidden");

        if (window.helpers && typeof window.helpers.initM3Dropdown === "function") {
          window.helpers.initM3Dropdown({
            dropdown: jumpDropdown,
            onChange: function (targetId) {
              var target = document.getElementById(targetId);
              if (target) {
                target.scrollIntoView({ behavior: "smooth", block: "start" });
              }
            },
          });
        }
      }
    }
  }

  function initCodeBlockCopy() {
    var article = document.getElementById("main-article");
    if (!article) return;

    var copyLabelText = I18n.t("Copy");
    var copiedLabelText = I18n.t("Copied");

    article.querySelectorAll("pre").forEach(function (pre) {
      if (pre.dataset.readerCodeEnhanced === "1") return;
      var code = pre.querySelector("code");
      if (!code) return;
      pre.dataset.readerCodeEnhanced = "1";

      var lang = "";
      var classes = String(code.className || "").split(/\s+/);
      for (var i = 0; i < classes.length; i++) {
        if (classes[i].indexOf("language-") === 0) {
          lang = classes[i].slice(9);
          break;
        }
      }

      var wrapper = document.createElement("div");
      wrapper.className =
        "not-prose my-4 rounded-2xl overflow-hidden border border-outline-variant/20 bg-surface-container";

      var header = document.createElement("div");
      header.className =
        "flex items-center justify-between gap-2 px-3 py-1.5 bg-surface-container-high border-b border-outline-variant/20";

      var langSpan = document.createElement("span");
      langSpan.className = "text-xs font-mono uppercase tracking-wide text-on-surface-variant";
      langSpan.textContent = lang;

      var copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.dataset.readerCodeCopy = "1";
      copyBtn.className = "md3-button md3-button-tonal md3-button-compact text-xs";
      var copyIcon = document.createElement("i");
      copyIcon.className = "icon ion-md-copy";
      copyIcon.setAttribute("aria-hidden", "true");
      var copySpan = document.createElement("span");
      copySpan.textContent = copyLabelText;
      copyBtn.append(copyIcon, copySpan);

      var resetTimer = null;
      copyBtn.addEventListener("click", function () {
        var text = code.textContent || "";
        var finish = function () {
          var span = copyBtn.querySelector("span");
          if (span) span.textContent = copiedLabelText;
          announce(copiedLabelText, "polite");
          if (resetTimer) window.clearTimeout(resetTimer);
          resetTimer = window.setTimeout(function () {
            if (span) span.textContent = copyLabelText;
          }, 2000);
        };
        if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
          navigator.clipboard
            .writeText(text)
            .then(finish)
            .catch(function () {
              finish();
            });
        } else {
          var ta = document.createElement("textarea");
          ta.value = text;
          ta.className = "sr-only";
          document.body.appendChild(ta);
          ta.select();
          try {
            document.execCommand("copy");
          } catch {
            // Ignore fallback copy failure.
          }
          ta.remove();
          finish();
        }
      });

      header.append(langSpan, copyBtn);
      pre.parentNode.insertBefore(wrapper, pre);
      pre.classList.add("m-0", "rounded-none", "overflow-x-auto", "p-4", "text-sm");
      wrapper.append(header, pre);
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    var lb = createReaderLightbox();
    initCoverGallery(lb.openBySrc);
    initReaderToolbar();
    initCodeBlockCopy();
  });
})();

/* @license-end */
