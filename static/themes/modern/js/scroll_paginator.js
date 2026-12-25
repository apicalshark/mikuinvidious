/* @license magnet:?xt=urn:btih:0b31508aeb0634b347b8270c7bee4d411b5d4109&dn=agpl-3.0.txt AGPL-3.0 */

(function () {
  "use strict";

  window.helpers = window.helpers || {};

  Object.assign(window.helpers, {
    createScrollPaginator: function (config) {
      var cfg = config && typeof config === "object" ? config : {};
      var grid = cfg.grid || null;
      var paginationContainer = cfg.paginationContainer || null;
      var scrollSentinel = cfg.scrollSentinel || null;
      var loadMoreBtn = cfg.loadMoreBtn || null;
      var renderItem = typeof cfg.renderItem === "function" ? cfg.renderItem : null;
      var getKey = typeof cfg.getKey === "function" ? cfg.getKey : null;
      var onRender = typeof cfg.onRender === "function" ? cfg.onRender : null;
      var pageSize =
        typeof cfg.pageSize === "number" && cfg.pageSize > 0 ? Math.floor(cfg.pageSize) : 40;
      var rootMargin =
        typeof cfg.rootMargin === "string" && cfg.rootMargin ? cfg.rootMargin : "200px 0px";

      var items = [];
      var renderedCount = 0;
      var renderedKeys = [];
      var nodeByKey = new Map();
      var observer = null;

      function disconnect() {
        if (observer) {
          observer.disconnect();
          observer = null;
        }
      }

      function updateControls() {
        var hasMore = renderedCount < items.length;
        if (paginationContainer) {
          paginationContainer.classList.toggle("hidden", !hasMore);
          paginationContainer.classList.toggle("flex", hasMore);
        }
        if (loadMoreBtn) {
          loadMoreBtn.hidden = !hasMore;
        }
        if (!hasMore) {
          disconnect();
        }
      }

      function appendNextPage(count) {
        if (!grid || !renderItem || renderedCount >= items.length) {
          updateControls();
          return 0;
        }
        var batchSize = count && count > 0 ? count : pageSize;
        var nextEnd = Math.min(renderedCount + batchSize, items.length);
        var container =
          typeof document !== "undefined" && typeof document.createDocumentFragment === "function"
            ? document.createDocumentFragment()
            : grid;
        for (var i = renderedCount; i < nextEnd; i += 1) {
          var node = renderItem(items[i], i);
          if (getKey) {
            var key = getKey(items[i], i);
            renderedKeys.push(key);
            nodeByKey.set(key, node);
          }
          container.appendChild(node);
        }
        if (container !== grid) {
          grid.appendChild(container);
        }
        var appended = nextEnd - renderedCount;
        renderedCount = nextEnd;
        updateControls();
        if (onRender && appended > 0) onRender();
        return appended;
      }

      function setupObserver() {
        disconnect();
        if (renderedCount >= items.length) return;
        if (!scrollSentinel || typeof IntersectionObserver !== "function") return;
        observer = new IntersectionObserver(
          function (entries) {
            if (
              entries.some(function (entry) {
                return entry.isIntersecting;
              })
            ) {
              appendNextPage();
            }
          },
          { rootMargin: rootMargin }
        );
        observer.observe(scrollSentinel);
      }

      function reset(nextItems, initialCount) {
        items = Array.isArray(nextItems) ? nextItems : [];
        renderedCount = 0;
        renderedKeys = [];
        nodeByKey.clear();
        disconnect();
        if (grid) {
          grid.innerHTML = "";
        }
        if (!items.length) {
          updateControls();
          return 0;
        }
        var initialBatch = initialCount && initialCount > pageSize ? initialCount : pageSize;
        var appended = appendNextPage(initialBatch);
        setupObserver();
        return appended;
      }

      function update(nextItems, preserveCount) {
        if (!getKey || !grid || !renderItem) {
          return reset(nextItems, preserveCount);
        }
        items = Array.isArray(nextItems) ? nextItems : [];
        if (!items.length) {
          if (renderedKeys.length > 0 || (grid.children && grid.children.length > 0)) {
            grid.innerHTML = "";
          }
          renderedKeys = [];
          nodeByKey.clear();
          renderedCount = 0;
          disconnect();
          updateControls();
          return 0;
        }
        var desiredCount = preserveCount && preserveCount > pageSize ? preserveCount : pageSize;
        var targetCount = Math.min(items.length, desiredCount);
        var nextKeys = new Array(targetCount);
        for (var i = 0; i < targetCount; i += 1) {
          nextKeys[i] = getKey(items[i], i);
        }

        var unchanged = nextKeys.length === renderedKeys.length;
        if (unchanged) {
          for (var j = 0; j < nextKeys.length; j += 1) {
            if (nextKeys[j] !== renderedKeys[j]) {
              unchanged = false;
              break;
            }
          }
        }
        if (unchanged) {
          renderedCount = targetCount;
          updateControls();
          if (renderedCount < items.length && !observer) {
            setupObserver();
          }
          return renderedCount;
        }

        var nextKeySet = new Set(nextKeys);
        nodeByKey.forEach(function (node, key) {
          if (!nextKeySet.has(key)) {
            if (node && node.parentNode === grid && typeof grid.removeChild === "function") {
              grid.removeChild(node);
            }
            nodeByKey.delete(key);
          }
        });

        var keptNodes = new Set(nodeByKey.values());
        if (grid.children && typeof grid.removeChild === "function") {
          for (var c = grid.children.length - 1; c >= 0; c -= 1) {
            var child = grid.children[c];
            if (!keptNodes.has(child)) {
              grid.removeChild(child);
            }
          }
        }

        for (var idx = 0; idx < targetCount; idx += 1) {
          var itemKey = nextKeys[idx];
          var itemNode = nodeByKey.get(itemKey);
          if (!itemNode) {
            itemNode = renderItem(items[idx], idx);
            nodeByKey.set(itemKey, itemNode);
          }
          var refNode = grid.children ? grid.children[idx] || null : null;
          if (refNode !== itemNode) {
            if (typeof grid.insertBefore === "function") {
              grid.insertBefore(itemNode, refNode);
            } else {
              grid.appendChild(itemNode);
            }
          }
        }

        renderedKeys = nextKeys;
        renderedCount = targetCount;
        updateControls();
        setupObserver();
        if (onRender) onRender();
        return renderedCount;
      }

      if (loadMoreBtn && typeof loadMoreBtn.addEventListener === "function") {
        loadMoreBtn.addEventListener("click", function () {
          appendNextPage();
        });
      }

      return {
        reset: reset,
        update: update,
        appendNextPage: appendNextPage,
        disconnect: disconnect,
        updateControls: updateControls,
        getRenderedCount: function () {
          return renderedCount;
        },
      };
    },
  });
})();

/* @license-end */
