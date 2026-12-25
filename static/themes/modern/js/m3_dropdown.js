/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  "use strict";

  window.helpers = window.helpers || {};

  Object.assign(window.helpers, {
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
      menu.style.overflowY = "";
      menu.style.overscrollBehavior = "";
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
        if (typeof document !== "undefined" && typeof document.querySelector === "function") {
          var stickyHeader =
            document.querySelector("header.sticky") || document.querySelector("header");
          if (stickyHeader && typeof stickyHeader.getBoundingClientRect === "function") {
            var isHeaderSticky = Boolean(
              stickyHeader.classList &&
              typeof stickyHeader.classList.contains === "function" &&
              stickyHeader.classList.contains("sticky")
            );
            if (!isHeaderSticky && typeof window.getComputedStyle === "function") {
              var headerStyle = window.getComputedStyle(stickyHeader);
              var headerPos = headerStyle ? headerStyle.position || "" : "";
              isHeaderSticky = headerPos === "sticky" || headerPos === "fixed";
            }
            var triggerInHeader =
              typeof stickyHeader.contains === "function" && stickyHeader.contains(trigger);
            if (isHeaderSticky && !triggerInHeader) {
              var headerRect = stickyHeader.getBoundingClientRect();
              if (headerRect && headerRect.height > 0 && headerRect.bottom > 0) {
                boundTop = Math.max(boundTop, headerRect.bottom);
              }
            }
          }
        }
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
            menu.style.overflowY = "auto";
            menu.style.overscrollBehavior = "contain";
          }
        } else if (rect.height > spaceBelow && spaceBelow > 0) {
          menu.style.maxHeight = Math.floor(spaceBelow) + "px";
          menu.style.overflowY = "auto";
          menu.style.overscrollBehavior = "contain";
        }
      }
    },

    resetM3DropdownMenuPosition: function (menu) {
      if (!menu) return;
      menu.style.left = "";
      menu.style.right = "";
      menu.style.transform = "";
      menu.style.maxHeight = "";
      menu.style.overflowY = "";
      menu.style.overscrollBehavior = "";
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
        if (
          hiddenInput &&
          (!hadSelection || prev !== currentValue) &&
          typeof Event === "function"
        ) {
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
      if (typeof window.helpers.initPlaylistToolbars === "function") {
        window.helpers.initPlaylistToolbars(scope);
      }
    },
  });

  function autoInit() {
    window.helpers.initAutoM3Dropdowns();
  }

  if (typeof document !== "undefined") {
    if (document.readyState === "loading" && typeof document.addEventListener === "function") {
      document.addEventListener("DOMContentLoaded", autoInit, { once: true });
    } else {
      autoInit();
    }
  }
})();

/* @license-end */
