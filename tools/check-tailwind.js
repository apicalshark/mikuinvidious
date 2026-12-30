#!/usr/bin/env node
const fs = require("fs");
const path = require("path");

const ROOT = path.resolve(__dirname, "..");
const ENTRY_CSS = path.join(ROOT, "static/themes/modern/css/tailwind-input.css");

function walkFiles(dir, predicate, out = []) {
  if (!fs.existsSync(dir)) return out;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      walkFiles(full, predicate, out);
    } else if (predicate(full)) {
      out.push(full);
    }
  }
  return out;
}

function getDefaultFiles() {
  return [
    ...walkFiles(path.join(ROOT, "templates"), (p) => p.endsWith(".html")),
    ...walkFiles(path.join(ROOT, "static/themes/modern/js"), (p) => p.endsWith(".js")),
    ...walkFiles(path.join(ROOT, "static/themes/modern/css"), (p) => p.endsWith("-input.css")),
  ].sort();
}

function lineNumberAt(text, index) {
  let line = 1;
  for (let i = 0; i < index; i += 1) {
    if (text.charCodeAt(i) === 10) line += 1;
  }
  return line;
}

function isCandidateToken(token) {
  if (!token || token.length < 2) return false;
  if (/[{}$"'<>`;\\]/.test(token)) return false;
  if (!/[a-zA-Z]/.test(token)) return false;
  return true;
}

function collectTokensFromSegment(text, baseOffset, segStart, segEnd, out) {
  let i = segStart;
  while (i < segEnd) {
    while (i < segEnd && /\s/.test(text[i])) i += 1;
    const tokStart = i;
    while (i < segEnd && !/\s/.test(text[i])) i += 1;
    if (i > tokStart) {
      const token = text.slice(tokStart, i);
      if (isCandidateToken(token)) {
        out.push({ start: baseOffset + tokStart, end: baseOffset + i, token });
      }
    }
  }
}

function collectTokensFromHtmlClassValue(val, baseOffset, out) {
  let i = 0;
  while (i < val.length) {
    const jOpen = val.indexOf("{{", i);
    const bOpen = val.indexOf("{%", i);
    let nextTag = -1;
    let closeSeq = "";
    if (jOpen !== -1 && (bOpen === -1 || jOpen < bOpen)) {
      nextTag = jOpen;
      closeSeq = "}}";
    } else if (bOpen !== -1) {
      nextTag = bOpen;
      closeSeq = "%}";
    }

    if (nextTag === -1) {
      collectTokensFromSegment(val, baseOffset, i, val.length, out);
      break;
    }

    if (nextTag > i) {
      collectTokensFromSegment(val, baseOffset, i, nextTag, out);
    }

    const closeIdx = val.indexOf(closeSeq, nextTag + 2);
    if (closeIdx === -1) break;

    if (closeSeq === "}}") {
      const exprStart = nextTag + 2;
      const expr = val.slice(exprStart, closeIdx);
      const strRe = /'([^'\\]*)'|"([^"\\]*)"/g;
      let m;
      while ((m = strRe.exec(expr)) !== null) {
        const inner = m[1] !== undefined ? m[1] : m[2];
        const innerStart = exprStart + m.index + 1;
        collectTokensFromSegment(val, baseOffset, innerStart, innerStart + inner.length, out);
      }
    }

    i = closeIdx + 2;
  }
}

function extractHtmlTokens(content) {
  const out = [];
  const attrRe = /\b(?:class|[a-zA-Z0-9_]+_class)\s*=\s*(?:"([^"]*)"|'([^']*)')/g;
  let m;
  while ((m = attrRe.exec(content)) !== null) {
    const val = m[1] !== undefined ? m[1] : m[2];
    const quoteIdx = content.indexOf(m[1] !== undefined ? '"' : "'", m.index);
    collectTokensFromHtmlClassValue(val, quoteIdx + 1, out);
  }
  const iconRe = /\b_player_icon\(([^)]*)\)/g;
  while ((m = iconRe.exec(content)) !== null) {
    const argsStart = m.index + m[0].indexOf("(") + 1;
    const argsStr = m[1];
    const strRe = /'([^'\\]*)'|"([^"\\]*)"/g;
    let sm;
    while ((sm = strRe.exec(argsStr)) !== null) {
      const inner = sm[1] !== undefined ? sm[1] : sm[2];
      const innerStart = argsStart + sm.index + 1;
      collectTokensFromSegment(content, 0, innerStart, innerStart + inner.length, out);
    }
  }
  const dedup = new Map();
  for (const item of out) {
    const key = `${item.start}:${item.end}`;
    if (!dedup.has(key)) dedup.set(key, item);
  }
  return Array.from(dedup.values()).sort((a, b) => a.start - b.start);
}

function extractCssApplyTokens(content) {
  const out = [];
  const applyRe = /@apply\s+([^;{}]+);/g;
  let m;
  while ((m = applyRe.exec(content)) !== null) {
    const body = m[1];
    const bodyStart = m.index + m[0].indexOf(body);
    collectTokensFromSegment(content, 0, bodyStart, bodyStart + body.length, out);
  }
  return out;
}

function collectJsStringLiteralsInRange(content, rangeStart, rangeEnd, out) {
  let i = rangeStart;
  while (i < rangeEnd) {
    const ch = content[i];
    if (ch === '"' || ch === "'" || ch === "`") {
      const quote = ch;
      const strStart = i + 1;
      i += 1;
      let segStart = strStart;
      while (i < rangeEnd) {
        if (content[i] === "\\") {
          i += 2;
          continue;
        }
        if (quote === "`" && content[i] === "$" && content[i + 1] === "{") {
          collectTokensFromSegment(content, 0, segStart, i, out);
          i += 2;
          let depth = 1;
          while (i < rangeEnd && depth > 0) {
            if (content[i] === "{") depth += 1;
            else if (content[i] === "}") depth -= 1;
            i += 1;
          }
          segStart = i;
          continue;
        }
        if (content[i] === quote) {
          collectTokensFromSegment(content, 0, segStart, i, out);
          i += 1;
          break;
        }
        i += 1;
      }
      continue;
    }
    i += 1;
  }
}

function findStatementEnd(content, start) {
  let i = start;
  let paren = 0;
  let bracket = 0;
  let brace = 0;
  while (i < content.length) {
    const ch = content[i];
    if (ch === '"' || ch === "'" || ch === "`") {
      const q = ch;
      i += 1;
      while (i < content.length) {
        if (content[i] === "\\") {
          i += 2;
          continue;
        }
        if (content[i] === q) {
          i += 1;
          break;
        }
        i += 1;
      }
      continue;
    }
    if (ch === "(") paren += 1;
    else if (ch === ")") {
      if (paren === 0) return i;
      paren -= 1;
    } else if (ch === "[") bracket += 1;
    else if (ch === "]") {
      if (bracket === 0) return i;
      bracket -= 1;
    } else if (ch === "{") brace += 1;
    else if (ch === "}") {
      if (brace === 0) return i;
      brace -= 1;
    } else if ((ch === ";" || ch === ",") && paren === 0 && bracket === 0 && brace === 0) {
      return i;
    }
    i += 1;
  }
  return content.length;
}

function extractJsTokens(content) {
  const out = [];
  const seenRanges = [];
  const addRange = (start, end) => {
    for (const [s, e] of seenRanges) {
      if (start >= s && end <= e) return;
    }
    seenRanges.push([start, end]);
    collectJsStringLiteralsInRange(content, start, end, out);
  };

  const classNameRe = /\.className\s*(?:\+?=)\s*/g;
  let m;
  while ((m = classNameRe.exec(content)) !== null) {
    const start = m.index + m[0].length;
    addRange(start, findStatementEnd(content, start));
  }

  const classListRe = /\.classList\.(?:add|remove|toggle|replace|contains)\s*\(/g;
  while ((m = classListRe.exec(content)) !== null) {
    const start = m.index + m[0].length;
    addRange(start, findStatementEnd(content, start));
  }

  const setAttrRe = /\.setAttribute\(\s*["']class["']\s*,/g;
  while ((m = setAttrRe.exec(content)) !== null) {
    const start = m.index + m[0].length;
    addRange(start, findStatementEnd(content, start));
  }

  const htmlClassRe = /\bclass="([^"\\]*)"/g;
  while ((m = htmlClassRe.exec(content)) !== null) {
    const valStart = m.index + 'class="'.length;
    collectTokensFromSegment(content, 0, valStart, valStart + m[1].length, out);
  }

  const dedup = new Map();
  for (const item of out) {
    const key = `${item.start}:${item.end}`;
    if (!dedup.has(key)) dedup.set(key, item);
  }
  return Array.from(dedup.values()).sort((a, b) => a.start - b.start);
}

async function loadDesignSystem() {
  const tw = await import("tailwindcss");
  const css = fs.readFileSync(ENTRY_CSS, "utf8");
  return tw.__unstable__loadDesignSystem(css, {
    base: path.dirname(ENTRY_CSS),
    loadStylesheet: async (id, base) => {
      if (id === "tailwindcss") {
        const p = path.resolve(ROOT, "node_modules/tailwindcss/index.css");
        return { path: p, base: path.dirname(p), content: fs.readFileSync(p, "utf8") };
      }
      const p = path.resolve(base, id);
      return { path: p, base: path.dirname(p), content: fs.readFileSync(p, "utf8") };
    },
    loadModule: async (id, base) => {
      const p = require.resolve(id, { paths: [base, ROOT] });
      const mod = require(p);
      return { path: p, base: path.dirname(p), module: mod.default ?? mod };
    },
  });
}

function collectStaticHtmlGroups(content) {
  const groups = [];
  const attrRe = /\bclass\s*=\s*(?:"([^"]*)"|'([^']*)')/g;
  let m;
  while ((m = attrRe.exec(content)) !== null) {
    const val = m[1] !== undefined ? m[1] : m[2];
    const quoteIdx = content.indexOf(m[1] !== undefined ? '"' : "'", m.index);
    const baseOffset = quoteIdx + 1;
    const staticTokens = [];
    let i = 0;
    let blockDepth = 0;
    while (i < val.length) {
      const jOpen = val.indexOf("{{", i);
      const bOpen = val.indexOf("{%", i);
      let nextTag = -1;
      let closeSeq = "";
      if (jOpen !== -1 && (bOpen === -1 || jOpen < bOpen)) {
        nextTag = jOpen;
        closeSeq = "}}";
      } else if (bOpen !== -1) {
        nextTag = bOpen;
        closeSeq = "%}";
      }
      if (nextTag === -1) {
        if (blockDepth === 0) {
          collectTokensFromSegment(val, baseOffset, i, val.length, staticTokens);
        }
        break;
      }
      if (nextTag > i && blockDepth === 0) {
        collectTokensFromSegment(val, baseOffset, i, nextTag, staticTokens);
      }
      const closeIdx = val.indexOf(closeSeq, nextTag + 2);
      if (closeIdx === -1) break;
      if (closeSeq === "%}") {
        const tag = val.slice(nextTag + 2, closeIdx).trim();
        if (/^if\b|^for\b/.test(tag)) blockDepth += 1;
        else if (/^endif\b|^endfor\b/.test(tag)) blockDepth = Math.max(0, blockDepth - 1);
      } else if (closeSeq === "}}") {
        const exprStart = nextTag + 2;
        const expr = val.slice(exprStart, closeIdx);
        const strRe = /'([^'\\]*)'|"([^"\\]*)"/g;
        let sm;
        while ((sm = strRe.exec(expr)) !== null) {
          const inner = sm[1] !== undefined ? sm[1] : sm[2];
          const innerStart = exprStart + sm.index + 1;
          const branchTokens = [];
          collectTokensFromSegment(
            val,
            baseOffset,
            innerStart,
            innerStart + inner.length,
            branchTokens
          );
          if (branchTokens.length > 1) groups.push(branchTokens);
        }
      }
      i = closeIdx + 2;
    }
    if (staticTokens.length > 1) {
      groups.push(staticTokens);
    }
  }
  return groups;
}

function collectStaticJsClassGroups(content) {
  const groups = [];
  const assignRe = /\.className\s*=\s*(?:"([^"\\]*)"|'([^'\\]*)')/g;
  let m;
  while ((m = assignRe.exec(content)) !== null) {
    const val = m[1] !== undefined ? m[1] : m[2];
    const quoteIdx = content.indexOf(m[1] !== undefined ? '"' : "'", m.index + m[0].indexOf("="));
    const tokens = [];
    collectTokensFromSegment(val, quoteIdx + 1, 0, val.length, tokens);
    if (tokens.length > 1) groups.push(tokens);
  }
  const htmlClassRe = /\bclass="([^"\\$]*)"/g;
  while ((m = htmlClassRe.exec(content)) !== null) {
    const valStart = m.index + 'class="'.length;
    const tokens = [];
    collectTokensFromSegment(content, 0, valStart, valStart + m[1].length, tokens);
    if (tokens.length > 1) groups.push(tokens);
  }
  return groups;
}

function getVariantPrefix(token) {
  let depth = 0;
  let lastColon = -1;
  for (let i = 0; i < token.length; i += 1) {
    const ch = token[i];
    if (ch === "[" || ch === "(") depth += 1;
    else if (ch === "]" || ch === ")") depth = Math.max(0, depth - 1);
    else if (ch === ":" && depth === 0) lastColon = i;
  }
  return lastColon === -1 ? "" : token.slice(0, lastColon + 1);
}

function extractCssProperties(cssText) {
  if (!cssText) return [];
  const stripped = cssText.replace(/@property\s+[^{]+\{[^}]*\}/g, "");
  if (/::placeholder\b|>\s*:not\(/.test(stripped)) return [];
  const props = [];
  const declRe = /(?:^|[{;\n])\s*([a-z][a-z0-9-]*)\s*:\s*([^;}\n]+)/gi;
  let m;
  while ((m = declRe.exec(stripped)) !== null) {
    const prop = m[1].toLowerCase();
    const val = m[2].trim();
    if (prop === "from" || prop === "to") continue;
    if (val.startsWith("var(--tw-")) continue;
    if (!props.includes(prop)) props.push(prop);
  }
  return props;
}

function findCssConflicts(groups, propCache, ds) {
  const conflicts = [];
  for (const group of groups) {
    const seenByVariantAndProp = new Map();
    for (const item of group) {
      if (!propCache.has(item.token)) {
        const [css] = ds.candidatesToCss([item.token]);
        propCache.set(item.token, extractCssProperties(css));
      }
      const props = propCache.get(item.token);
      if (props.length === 0) continue;
      const variant = getVariantPrefix(item.token);
      for (const prop of props) {
        const key = `${variant}|${prop}`;
        const prev = seenByVariantAndProp.get(key);
        if (prev && prev.token !== item.token) {
          conflicts.push({
            start: item.start,
            first: prev.token,
            second: item.token,
            prop,
          });
        } else if (!prev) {
          seenByVariantAndProp.set(key, item);
        }
      }
    }
  }
  return conflicts;
}

async function main() {
  const args = process.argv.slice(2);
  const writeMode = args.includes("--write");
  const explicitFiles = args
    .filter((a) => !a.startsWith("--"))
    .map((f) => path.resolve(ROOT, f))
    .filter((f) => fs.existsSync(f));

  const files = explicitFiles.length > 0 ? explicitFiles : getDefaultFiles();
  const ds = await loadDesignSystem();

  const fileEntries = [];
  const uniqueTokens = new Set();

  for (const filePath of files) {
    const content = fs.readFileSync(filePath, "utf8");
    let tokens = [];
    let groups = [];
    if (filePath.endsWith(".html")) {
      tokens = extractHtmlTokens(content);
      groups = collectStaticHtmlGroups(content);
    } else if (filePath.endsWith(".js")) {
      tokens = extractJsTokens(content);
      groups = collectStaticJsClassGroups(content);
    } else if (filePath.endsWith(".css")) {
      tokens = extractCssApplyTokens(content);
    }
    if (tokens.length === 0 && groups.length === 0) continue;
    for (const t of tokens) uniqueTokens.add(t.token);
    fileEntries.push({ filePath, content, tokens, groups });
  }

  const canonicalMap = new Map();
  for (const tok of uniqueTokens) {
    const [canonical] = ds.canonicalizeCandidates([tok]);
    if (canonical && canonical !== tok) {
      canonicalMap.set(tok, canonical);
    }
  }

  const propCache = new Map();
  let totalIssues = 0;
  let totalConflicts = 0;
  let filesChanged = 0;

  for (const entry of fileEntries) {
    const issues = entry.tokens
      .filter((t) => canonicalMap.has(t.token))
      .map((t) => ({ ...t, replacement: canonicalMap.get(t.token) }));

    const rel = path.relative(ROOT, entry.filePath);

    if (issues.length > 0) {
      totalIssues += issues.length;
      if (writeMode) {
        let next = entry.content;
        for (let i = issues.length - 1; i >= 0; i -= 1) {
          const it = issues[i];
          next = next.slice(0, it.start) + it.replacement + next.slice(it.end);
        }
        fs.writeFileSync(entry.filePath, next, "utf8");
        filesChanged += 1;
        console.log(`fixed ${issues.length} in ${rel}`);
      } else {
        for (const it of issues) {
          const line = lineNumberAt(entry.content, it.start);
          console.error(`${rel}:${line}: "${it.token}" -> "${it.replacement}"`);
        }
      }
    }

    if (entry.groups.length > 0) {
      const conflicts = findCssConflicts(entry.groups, propCache, ds);
      if (writeMode) {
        const autoFixes = [];
        for (const c of conflicts) {
          if (c.prop === "display" && c.first === "hidden" && !getVariantPrefix(c.second)) {
            autoFixes.push({
              start: c.start,
              end: c.start + c.second.length,
              replacement: `not-[.hidden]:${c.second}`,
            });
          } else if (c.prop === "display" && c.second === "hidden" && !getVariantPrefix(c.first)) {
            const firstItem = entry.groups
              .flat()
              .find((item) => item.token === c.first && item.start < c.start);
            if (firstItem) {
              autoFixes.push({
                start: firstItem.start,
                end: firstItem.end,
                replacement: `not-[.hidden]:${c.first}`,
              });
            }
          }
        }
        if (autoFixes.length > 0) {
          autoFixes.sort((a, b) => b.start - a.start);
          let next = fs.readFileSync(entry.filePath, "utf8");
          if (issues.length === 0) {
            for (const fix of autoFixes) {
              next = next.slice(0, fix.start) + fix.replacement + next.slice(fix.end);
            }
            fs.writeFileSync(entry.filePath, next, "utf8");
            filesChanged += 1;
            totalIssues += autoFixes.length;
            console.log(`fixed ${autoFixes.length} cssConflict(s) in ${rel}`);
          }
        }
      } else {
        for (const c of conflicts) {
          totalConflicts += 1;
          const line = lineNumberAt(entry.content, c.start);
          console.error(
            `${rel}:${line}: cssConflict "${c.first}" and "${c.second}" both set "${c.prop}"`
          );
        }
      }
    }
  }

  if (totalIssues === 0 && totalConflicts === 0) {
    console.log(`Tailwind check passed (${files.length} files).`);
    return 0;
  }

  if (writeMode) {
    console.log(
      `Fixed ${totalIssues} Tailwind canonical class(es) across ${filesChanged} file(s).`
    );
    return 0;
  }

  if (totalIssues > 0) {
    console.error(
      `Found ${totalIssues} non-canonical Tailwind class(es). Run "npm run format:tailwind" to fix.`
    );
  }
  if (totalConflicts > 0) {
    console.error(`Found ${totalConflicts} Tailwind CSS conflict(s).`);
  }
  return 1;
}

main()
  .then((code) => process.exit(code))
  .catch((err) => {
    console.error(err);
    process.exit(1);
  });
