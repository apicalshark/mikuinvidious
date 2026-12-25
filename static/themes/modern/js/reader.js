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

    function openBySrc(src, trigger) {
      if (!items.length) return;
      if (!window.MikuLightbox || typeof window.MikuLightbox.open !== "function") return;
      var startIdx = 0;
      for (var i = 0; i < items.length; i++) {
        if (items[i].src === src) {
          startIdx = i;
          break;
        }
      }
      window.MikuLightbox.open(items, startIdx, trigger);
    }

    function close() {
      if (window.MikuLightbox && typeof window.MikuLightbox.close === "function") {
        window.MikuLightbox.close();
      }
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

    function applyFontSize(size, persist) {
      var resolved = FONT_SIZE_CLASSES[size] ? size : "lg";
      Object.keys(FONT_SIZE_CLASSES).forEach(function (k) {
        article.classList.toggle(FONT_SIZE_CLASSES[k], k === resolved);
      });
      if (persist) {
        safeStorageSet(FONT_SIZE_KEY, resolved);
      }
    }

    function applyLineWidth(width, persist) {
      var resolved = LINE_WIDTH_CLASSES[width] ? width : "comfortable";
      Object.keys(LINE_WIDTH_CLASSES).forEach(function (k) {
        article.classList.toggle(LINE_WIDTH_CLASSES[k], k === resolved);
      });
      if (persist) {
        safeStorageSet(LINE_WIDTH_KEY, resolved);
      }
    }

    var savedFont = safeStorageGet(FONT_SIZE_KEY);
    var initialFont = savedFont && FONT_SIZE_CLASSES[savedFont] ? savedFont : "lg";
    applyFontSize(initialFont, false);

    var savedWidth = safeStorageGet(LINE_WIDTH_KEY);
    var initialWidth = savedWidth && LINE_WIDTH_CLASSES[savedWidth] ? savedWidth : "comfortable";
    applyLineWidth(initialWidth, false);

    if (fontDropdown && window.helpers && typeof window.helpers.initM3Dropdown === "function") {
      var fontCtrl = window.helpers.initM3Dropdown({
        dropdown: fontDropdown,
        onChange: function (size) {
          applyFontSize(size, true);
        },
      });
      if (fontCtrl && typeof fontCtrl.setValue === "function") {
        fontCtrl.setValue(initialFont);
      }
    }

    if (widthDropdown && window.helpers && typeof window.helpers.initM3Dropdown === "function") {
      var widthCtrl = window.helpers.initM3Dropdown({
        dropdown: widthDropdown,
        onChange: function (width) {
          applyLineWidth(width, true);
        },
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
            allowPlaceholder: true,
            fireOnReselect: true,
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
          window.helpers?.announce?.(copiedLabelText, "polite");
          if (resetTimer) window.clearTimeout(resetTimer);
          resetTimer = window.setTimeout(function () {
            if (span) span.textContent = copyLabelText;
          }, 2000);
        };
        var fail = function () {
          window.helpers?.announce?.(I18n.t("Failed to copy"), "assertive");
        };
        if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
          navigator.clipboard.writeText(text).then(finish).catch(fail);
        } else {
          var ta = document.createElement("textarea");
          ta.value = text;
          ta.className = "sr-only";
          document.body.appendChild(ta);
          ta.select();
          var copied;
          try {
            copied = Boolean(document.execCommand("copy"));
          } catch {
            copied = false;
          }
          ta.remove();
          if (copied) {
            finish();
          } else {
            fail();
          }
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
