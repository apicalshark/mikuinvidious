const { EventTarget, Event } = globalThis;

function dataAttrToProp(attrName) {
  return attrName.slice(5).replace(/-([a-z])/g, (_, ch) => ch.toUpperCase());
}

function createStyleObject() {
  return {
    _props: new Map(),
    setProperty(k, v) {
      this._props.set(k, v);
      this[k] = v;
    },
    getPropertyValue(k) {
      return this._props.has(k) ? String(this._props.get(k)) : "";
    },
    removeProperty(k) {
      this._props.delete(k);
      delete this[k];
    },
  };
}

class MockClassList {
  constructor(initial = [], onWrite = null) {
    const items =
      typeof initial === "string"
        ? initial.split(/\s+/).filter(Boolean)
        : Array.isArray(initial)
          ? initial
          : [];
    this._set = new Set(items);
    this._onWrite = typeof onWrite === "function" ? onWrite : null;
  }

  add(...classes) {
    if (this._onWrite) this._onWrite();
    for (const c of classes) {
      if (c) this._set.add(c);
    }
  }

  remove(...classes) {
    if (this._onWrite) this._onWrite();
    for (const c of classes) {
      this._set.delete(c);
    }
  }

  toggle(c, force) {
    if (this._onWrite) this._onWrite();
    if (force === undefined) {
      if (this._set.has(c)) {
        this._set.delete(c);
        return false;
      }
      this._set.add(c);
      return true;
    }
    if (force) {
      this._set.add(c);
      return true;
    }
    this._set.delete(c);
    return false;
  }

  contains(c) {
    return this._set.has(c);
  }
}

function matchSingleSelector(el, rawSelector) {
  let sel = rawSelector.trim();
  if (!sel) return false;

  const notMatches = [];
  sel = sel.replace(/:not\(([^)]+)\)/g, (_, inner) => {
    notMatches.push(inner.trim());
    return "";
  });

  for (const negated of notMatches) {
    if (matchSingleSelector(el, negated)) return false;
  }

  const attrMatches = [];
  sel = sel.replace(
    /\[\s*([a-zA-Z0-9_-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\]]*)))?\s*\]/g,
    (_, name, dq, sq, bare) => {
      const hasVal = dq !== undefined || sq !== undefined || bare !== undefined;
      const val = dq ?? sq ?? (bare !== undefined ? bare.trim() : undefined);
      attrMatches.push({ name, hasVal, val });
      return "";
    }
  );

  const pseudoMatches = [];
  sel = sel.replace(/:([a-zA-Z0-9_-]+)/g, (_, pseudo) => {
    pseudoMatches.push(pseudo);
    return "";
  });
  for (const pseudo of pseudoMatches) {
    if (pseudo === "disabled") {
      if (!el.disabled && !el.hasAttribute("disabled")) return false;
    } else if (pseudo === "popover-open") {
      if (!el._popoverOpen) return false;
    }
  }

  for (const { name, hasVal, val } of attrMatches) {
    if (name === "disabled" && !hasVal) {
      if (!el.disabled && !el.hasAttribute("disabled")) return false;
      continue;
    }
    if (name === "hidden" && !hasVal) {
      if (!el.hidden && !el.hasAttribute("hidden")) return false;
      continue;
    }
    if (name === "href" && !hasVal) {
      if (!el.href && !el.hasAttribute("href")) return false;
      continue;
    }
    const attrVal = el.getAttribute(name);
    if (!hasVal) {
      if (attrVal === null) return false;
    } else if (attrVal !== val) {
      return false;
    }
  }

  const idMatches = [];
  sel = sel.replace(/#([a-zA-Z0-9_-]+)/g, (_, id) => {
    idMatches.push(id);
    return "";
  });
  for (const id of idMatches) {
    if (el.id !== id) return false;
  }

  const classMatches = [];
  sel = sel.replace(/\.([a-zA-Z0-9_-]+)/g, (_, cls) => {
    classMatches.push(cls);
    return "";
  });
  for (const cls of classMatches) {
    if (!el.classList || !el.classList.contains(cls)) return false;
  }

  const tag = sel.trim();
  if (tag && tag !== "*") {
    if ((el.tagName || "").toUpperCase() !== tag.toUpperCase()) return false;
  }

  return true;
}

function matchesSelector(el, selector) {
  if (!el || typeof selector !== "string") return false;
  const parts = selector.split(",");
  for (const part of parts) {
    if (matchSingleSelector(el, part)) return true;
  }
  return false;
}

class MockEl extends EventTarget {
  constructor(tag = "div", options = {}) {
    super();
    this.tagName = String(tag).toUpperCase();
    this.id = options.id || "";
    this.attrs = new Map();
    this.dataset = {};
    this._onWrite = typeof options.onWrite === "function" ? options.onWrite : null;
    this._onFocus = typeof options.onFocus === "function" ? options.onFocus : null;
    this.style = options.style || createStyleObject();
    this.classList = new MockClassList(options.classes || [], this._onWrite);
    this.children = [];
    this.parentNode = null;
    this.parentElement = null;
    this._textContent = options.textContent !== undefined ? String(options.textContent) : "";
    this._innerHTML = options.innerHTML !== undefined ? String(options.innerHTML) : "";
    this._innerHtmlClears = 0;
    this.value = options.value !== undefined ? String(options.value) : "";
    this.checked = Boolean(options.checked);
    this.readOnly = Boolean(options.readOnly);
    this.disabled = Boolean(options.disabled);
    this.hidden = Boolean(options.hidden);
    this.inert = Boolean(options.inert);
    this.isContentEditable = Boolean(options.isContentEditable);
    this.selected = Boolean(options.selected);
    this.tabIndex = options.tabIndex !== undefined ? options.tabIndex : 0;
    this.files = options.files || [];
    this.offsetParent = options.offsetParent !== undefined ? options.offsetParent : {};
    this.offsetWidth = options.offsetWidth !== undefined ? options.offsetWidth : 100;
    this.offsetHeight = options.offsetHeight !== undefined ? options.offsetHeight : 100;
    this.scrollHeight = options.scrollHeight !== undefined ? options.scrollHeight : 0;
    this.scrollTop = options.scrollTop !== undefined ? options.scrollTop : 0;
    this._focusOptions = null;
    this._rect = options.rect
      ? { ...options.rect }
      : { left: 0, right: 200, top: 0, bottom: 20, width: 200, height: 20 };

    if (options.attrs) {
      const entries =
        options.attrs instanceof Map ? options.attrs.entries() : Object.entries(options.attrs);
      for (const [k, v] of entries) {
        this.setAttribute(k, v);
      }
    }
    if (options.dataset) {
      Object.assign(this.dataset, options.dataset);
    }
    if (typeof options.getBoundingClientRect === "function") {
      this.getBoundingClientRect = options.getBoundingClientRect.bind(this);
    }
    if (typeof options.closest === "function") {
      this.closest = options.closest.bind(this);
    }
    if (typeof options.querySelector === "function") {
      this.querySelector = options.querySelector.bind(this);
    }
    if (typeof options.querySelectorAll === "function") {
      this.querySelectorAll = options.querySelectorAll.bind(this);
    }
  }

  get className() {
    return Array.from(this.classList._set).join(" ");
  }

  set className(val) {
    this.classList._set = new Set(
      String(val || "")
        .split(/\s+/)
        .filter(Boolean)
    );
  }

  get textContent() {
    return this._textContent;
  }

  set textContent(v) {
    if (this._onWrite) this._onWrite();
    this._textContent = String(v);
    if (this._textContent === "") {
      this.children = [];
    }
  }

  get innerHTML() {
    return this._innerHTML;
  }

  set innerHTML(v) {
    this._innerHTML = String(v);
    if (this._innerHTML === "") {
      this._innerHtmlClears += 1;
      this.children = [];
    }
  }

  setAttribute(k, v) {
    if (this._onWrite) this._onWrite();
    const strVal = String(v);
    this.attrs.set(k, strVal);
    if (k === "id") {
      this.id = strVal;
    } else if (k === "class") {
      this.className = strVal;
    } else if (k.startsWith("data-")) {
      this.dataset[dataAttrToProp(k)] = strVal;
    }
  }

  getAttribute(k) {
    if (this.attrs.has(k)) return this.attrs.get(k);
    if (k.startsWith("data-")) {
      const prop = dataAttrToProp(k);
      if (
        Object.prototype.hasOwnProperty.call(this.dataset, prop) &&
        this.dataset[prop] !== undefined
      ) {
        return String(this.dataset[prop]);
      }
    }
    return null;
  }

  removeAttribute(k) {
    if (this._onWrite) this._onWrite();
    this.attrs.delete(k);
    if (k.startsWith("data-")) {
      delete this.dataset[dataAttrToProp(k)];
    }
  }

  hasAttribute(k) {
    if (this.attrs.has(k)) return true;
    if (k.startsWith("data-")) {
      const prop = dataAttrToProp(k);
      return (
        Object.prototype.hasOwnProperty.call(this.dataset, prop) && this.dataset[prop] !== undefined
      );
    }
    return false;
  }

  appendChild(child) {
    if (!child) return child;
    if (child.isFragment || child._isFragment) {
      const fragmentChildren = [...child.children];
      child.children = [];
      for (const c of fragmentChildren) {
        this.appendChild(c);
      }
      return child;
    }
    if (child.parentNode && Array.isArray(child.parentNode.children)) {
      child.parentNode.children = child.parentNode.children.filter((c) => c !== child);
    }
    child.parentNode = this;
    child.parentElement = this;
    this.children.push(child);
    return child;
  }

  append(...children) {
    for (const c of children) {
      this.appendChild(c);
    }
  }

  insertBefore(child, ref) {
    if (!child) return child;
    if (child.parentNode && Array.isArray(child.parentNode.children)) {
      child.parentNode.children = child.parentNode.children.filter((c) => c !== child);
    }
    const idx = this.children.indexOf(ref);
    if (idx === -1) return this.appendChild(child);
    child.parentNode = this;
    child.parentElement = this;
    this.children.splice(idx, 0, child);
    return child;
  }

  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx >= 0) this.children.splice(idx, 1);
    if (child) {
      child.parentNode = null;
      child.parentElement = null;
    }
    return child;
  }

  remove() {
    if (this.parentNode && typeof this.parentNode.removeChild === "function") {
      this.parentNode.removeChild(this);
    }
  }

  _all() {
    const out = [];
    const walk = (node) => {
      for (const ch of node.children || []) {
        out.push(ch);
        walk(ch);
      }
    };
    walk(this);
    return out;
  }

  contains(node) {
    if (!node) return false;
    if (node === this) return true;
    let cur = node.parentNode || node.parentElement;
    while (cur) {
      if (cur === this) return true;
      cur = cur.parentNode || cur.parentElement;
    }
    return this._all().includes(node);
  }

  matches(selector) {
    return matchesSelector(this, selector);
  }

  closest(selector) {
    let cur = this;
    while (cur) {
      if (typeof cur.matches === "function" && cur.matches(selector)) return cur;
      cur = cur.parentElement || cur.parentNode || null;
    }
    return null;
  }

  querySelectorAll(selector) {
    return this._all().filter((el) => typeof el.matches === "function" && el.matches(selector));
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }

  getBoundingClientRect() {
    const transform = (this.style && this.style.transform) || "";
    const match = String(transform).match(/translateX\((-?\d+(?:\.\d+)?)px\)/);
    const dx = match ? parseFloat(match[1]) : 0;
    return {
      left: this._rect.left + dx,
      right: this._rect.right + dx,
      top: this._rect.top,
      bottom: this._rect.bottom,
      width: this._rect.width,
      height: this._rect.height,
    };
  }

  setPointerCapture() {}

  releasePointerCapture() {}

  hasPointerCapture() {
    return false;
  }

  focus(opts) {
    this._focusOptions = opts || null;
    if (this._onFocus) {
      this._onFocus(this, opts);
    } else if (globalThis.document) {
      globalThis.document.activeElement = this;
    }
  }

  select() {
    this.selected = true;
  }

  click() {
    this.dispatchEvent(new Event("click", { bubbles: true, cancelable: true }));
  }

  dispatchEvent(evt) {
    if (evt instanceof Event) {
      return super.dispatchEvent(evt);
    }
    if (evt && typeof evt.type === "string") {
      const wrapped = new Event(evt.type, {
        bubbles: Boolean(evt.bubbles),
        cancelable: Boolean(evt.cancelable),
      });
      for (const [k, v] of Object.entries(evt)) {
        if (k === "type" || k === "bubbles" || k === "cancelable") continue;
        Object.defineProperty(wrapped, k, { value: v, configurable: true, writable: true });
      }
      return super.dispatchEvent(wrapped);
    }
    return super.dispatchEvent(evt);
  }

  close() {}
}

function createMockElement(tag = "div", options = {}) {
  return new MockEl(tag, options);
}

function createMockFragment() {
  const frag = new MockEl("fragment");
  frag.isFragment = true;
  frag._isFragment = true;
  return frag;
}

function createMockStorage(initial = {}) {
  const map = initial instanceof Map ? new Map(initial) : new Map(Object.entries(initial || {}));
  return {
    _map: map,
    getItem(k) {
      return map.has(k) ? map.get(k) : null;
    },
    setItem(k, v) {
      map.set(k, String(v));
    },
    removeItem(k) {
      map.delete(k);
    },
    clear() {
      map.clear();
    },
  };
}

module.exports = {
  MockClassList,
  MockEl,
  createMockElement,
  createMockFragment,
  createMockStorage,
  matchesSelector,
};
