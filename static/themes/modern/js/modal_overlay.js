/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  "use strict";

  window.helpers = window.helpers || {};

  Object.assign(window.helpers, {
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
      var onBeforeEscape =
        typeof config.onBeforeEscape === "function" ? config.onBeforeEscape : null;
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
  });
})();

/* @license-end */
