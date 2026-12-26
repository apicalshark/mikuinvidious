/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  "use strict";

  window.helpers = window.helpers || {};

  Object.assign(window.helpers, {
    scrollActivePlaylistItem: function (container) {
      if (!container || typeof container.querySelectorAll !== "function") return false;
      var panels = Array.prototype.slice.call(container.querySelectorAll("[data-playlist-panel]"));
      var activePanel = panels.find(function (p) {
        return !p.hidden && !p.classList.contains("hidden");
      });
      var searchScope = activePanel || container;
      var activeItem = searchScope.querySelector('[data-playlist-item][aria-current="page"]');
      if (!activeItem || activeItem.classList.contains("hidden")) return false;
      var list =
        typeof activeItem.closest === "function"
          ? activeItem.closest("[data-playlist-list]")
          : null;
      if (list && typeof list.scrollTop === "number" && typeof activeItem.offsetTop === "number") {
        var itemTop;
        if (
          typeof activeItem.getBoundingClientRect === "function" &&
          typeof list.getBoundingClientRect === "function"
        ) {
          var listRect = list.getBoundingClientRect();
          var itemRect = activeItem.getBoundingClientRect();
          if (listRect && itemRect && listRect.height > 0 && itemRect.height > 0) {
            itemTop = itemRect.top - listRect.top + list.scrollTop;
          }
        }
        if (typeof itemTop !== "number") {
          itemTop =
            activeItem.offsetParent &&
            activeItem.offsetParent !== list &&
            typeof list.offsetTop === "number"
              ? activeItem.offsetTop - list.offsetTop
              : activeItem.offsetTop;
        }
        var targetTop = itemTop - Math.max(0, (list.clientHeight - activeItem.offsetHeight) / 2);
        list.scrollTop = Math.max(0, targetTop);
        return true;
      }
      if (typeof activeItem.scrollIntoView === "function") {
        try {
          activeItem.scrollIntoView({ block: "nearest" });
        } catch {
          activeItem.scrollIntoView();
        }
        return true;
      }
      return false;
    },

    initPlaylistToolbars: function (root) {
      var scope = root || document;
      if (!scope || typeof scope.querySelectorAll !== "function") return;
      scope.querySelectorAll("[data-playlist-content]").forEach(function (pl) {
        if (pl._mikuPlaylistBound) return;
        pl._mikuPlaylistBound = true;

        var searchInput = pl.querySelector("[data-playlist-search]");
        var clearBtn = pl.querySelector("[data-playlist-search-clear]");
        var reverseBtn = pl.querySelector("[data-playlist-reverse]");
        var jumpBtn = pl.querySelector("[data-playlist-jump]");
        var emptyMsg = pl.querySelector("[data-playlist-empty]");

        function getActivePanel() {
          var panels = Array.prototype.slice.call(pl.querySelectorAll("[data-playlist-panel]"));
          return (
            panels.find(function (p) {
              return !p.hidden && !p.classList.contains("hidden");
            }) ||
            panels[0] ||
            pl
          );
        }

        function applyFilter() {
          var query = searchInput
            ? String(searchInput.value || "")
                .trim()
                .toLowerCase()
            : "";
          if (clearBtn) {
            clearBtn.hidden = !query;
          }
          var panel = getActivePanel();
          var items = Array.prototype.slice.call(panel.querySelectorAll("[data-playlist-item]"));
          var visible = 0;
          items.forEach(function (item) {
            var hay = (item.dataset.playlistSearchText || item.textContent || "").toLowerCase();
            var ok = !query || hay.indexOf(query) !== -1;
            item.classList.toggle("hidden", !ok);
            if (ok) visible += 1;
          });
          panel.querySelectorAll("[data-playlist-section]").forEach(function (sec) {
            var anyVis = Array.prototype.some.call(
              sec.querySelectorAll("[data-playlist-item]"),
              function (it) {
                return !it.classList.contains("hidden");
              }
            );
            sec.classList.toggle("hidden", !anyVis);
          });
          if (emptyMsg) {
            emptyMsg.classList.toggle("hidden", visible > 0 || items.length === 0);
          }
        }

        if (searchInput) {
          searchInput.addEventListener("input", applyFilter);
        }
        if (clearBtn && searchInput) {
          clearBtn.addEventListener("click", function () {
            searchInput.value = "";
            applyFilter();
            searchInput.focus();
          });
        }
        if (reverseBtn) {
          reverseBtn.addEventListener("click", function () {
            var reversed = reverseBtn.getAttribute("aria-pressed") !== "true";
            reverseBtn.setAttribute("aria-pressed", reversed ? "true" : "false");
            reverseBtn.classList.toggle("bg-primary/15", reversed);
            reverseBtn.classList.toggle("text-primary", reversed);
            pl.querySelectorAll("[data-playlist-list]").forEach(function (list) {
              var directChildren = Array.prototype.slice.call(list.children || []);
              var sections = directChildren.filter(function (c) {
                return c.hasAttribute && c.hasAttribute("data-playlist-section");
              });
              if (sections.length) {
                sections.reverse().forEach(function (sec) {
                  var secChildren = Array.prototype.slice.call(sec.children || []);
                  var heading = secChildren.find(function (c) {
                    return c.hasAttribute && c.hasAttribute("data-playlist-section-heading");
                  });
                  var secItems = secChildren.filter(function (c) {
                    return c.hasAttribute && c.hasAttribute("data-playlist-item");
                  });
                  secItems.reverse();
                  if (heading) sec.appendChild(heading);
                  secItems.forEach(function (it) {
                    sec.appendChild(it);
                  });
                  list.appendChild(sec);
                });
              } else {
                var listItems = directChildren.filter(function (c) {
                  return c.hasAttribute && c.hasAttribute("data-playlist-item");
                });
                listItems.reverse().forEach(function (it) {
                  list.appendChild(it);
                });
              }
            });
          });
        }
        if (jumpBtn) {
          jumpBtn.addEventListener("click", function () {
            if (searchInput && searchInput.value) {
              searchInput.value = "";
              applyFilter();
            }
            window.helpers.scrollActivePlaylistItem(pl);
          });
        }

        pl.addEventListener("miku:playlist-tab-change", applyFilter);
        window.helpers.scrollActivePlaylistItem(pl);
        if (typeof requestAnimationFrame === "function") {
          requestAnimationFrame(function () {
            window.helpers.scrollActivePlaylistItem(pl);
          });
        }
      });
    },
  });

  function autoInit() {
    window.helpers.initPlaylistToolbars();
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
