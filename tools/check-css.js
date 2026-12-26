#!/usr/bin/env node
const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawnSync } = require("child_process");

const ROOT = path.resolve(__dirname, "..");
const CSS_BUNDLES = [
  {
    input: "static/themes/modern/css/tailwind-input.css",
    output: "static/themes/modern/css/main.css",
    tmpName: "main.css",
  },
  {
    input: "static/themes/modern/css/prose-input.css",
    output: "static/themes/modern/css/prose.css",
    tmpName: "prose.css",
  },
  {
    input: "static/themes/modern/css/player-input.css",
    output: "static/themes/modern/css/player.css",
    tmpName: "player.css",
  },
];

function resolveTailwindCommand() {
  try {
    const pkgPath = require.resolve("@tailwindcss/cli/package.json", { paths: [ROOT] });
    const pkg = JSON.parse(fs.readFileSync(pkgPath, "utf8"));
    const relBin = typeof pkg.bin === "string" ? pkg.bin : pkg.bin && pkg.bin.tailwindcss;
    if (relBin) {
      const cliEntry = path.resolve(path.dirname(pkgPath), relBin);
      if (fs.existsSync(cliEntry)) {
        return { cmd: process.execPath, args: [cliEntry] };
      }
    }
  } catch {
    return { cmd: "tailwindcss", args: [] };
  }
  return { cmd: "tailwindcss", args: [] };
}

function normalizeLineEndings(text) {
  return text.replace(/\r\n/g, "\n");
}

const INLINE_DISPLAY_CLASSES = new Set(["inline", "inline-block", "inline-flex"]);
const JINJA_TERNARY_RE =
  /\{\{\s*(?:'([^']*)'|"([^"]*)")\s+if\b[^}]*\belse\s+(?:'([^']*)'|"([^"]*)")\s*\}\}/;

function expandClassCandidates(rawValue) {
  const results = [rawValue];
  for (let i = 0; i < 4; i++) {
    let changed = false;
    const next = [];
    for (const candidate of results) {
      const m = JINJA_TERNARY_RE.exec(candidate);
      if (!m) {
        next.push(candidate);
        continue;
      }
      changed = true;
      const left = m[1] !== undefined ? m[1] : m[2];
      const right = m[3] !== undefined ? m[3] : m[4];
      const prefix = candidate.slice(0, m.index);
      const suffix = candidate.slice(m.index + m[0].length);
      next.push(`${prefix}${left}${suffix}`, `${prefix}${right}${suffix}`);
    }
    results.length = 0;
    results.push(...next);
    if (!changed) break;
  }
  return results;
}

function findHiddenInlineConflicts(content, relPath) {
  const conflicts = [];
  const patterns = relPath.endsWith(".js")
    ? [
        /className\s*=\s*(?:"([^"\\]*(?:\\.[^"\\]*)*)"|'([^'\\]*(?:\\.[^'\\]*)*)')/g,
        /setAttribute\(\s*["']class["']\s*,\s*(?:"([^"\\]*(?:\\.[^"\\]*)*)"|'([^'\\]*(?:\\.[^'\\]*)*)')/g,
      ]
    : [/\bclass\s*=\s*"([^"]*)"/g];

  for (const re of patterns) {
    let match;
    while ((match = re.exec(content)) !== null) {
      const rawClass = match[1] !== undefined ? match[1] : match[2] || "";
      const candidates = expandClassCandidates(rawClass);
      for (const candidate of candidates) {
        const cleaned = candidate.replace(/\{\{[^}]*\}\}|\{%[^%]*%\}/g, " ");
        const tokens = cleaned.split(/\s+/).filter(Boolean);
        if (tokens.includes("hidden")) {
          const conflicting = tokens.find((t) => INLINE_DISPLAY_CLASSES.has(t));
          if (conflicting) {
            const line = content.slice(0, match.index).split("\n").length;
            conflicts.push({
              file: relPath,
              line,
              conflicting,
              rawClass: rawClass.trim(),
            });
            break;
          }
        }
      }
    }
  }
  return conflicts;
}

function listFilesRecursive(dirPath, ext) {
  const out = [];
  if (!fs.existsSync(dirPath)) return out;
  for (const entry of fs.readdirSync(dirPath, { withFileTypes: true })) {
    const full = path.join(dirPath, entry.name);
    if (entry.isDirectory()) {
      out.push(...listFilesRecursive(full, ext));
    } else if (entry.name.endsWith(ext)) {
      out.push(full);
    }
  }
  return out;
}

function checkHiddenInlineConflicts(rootDir = ROOT) {
  const files = [
    ...listFilesRecursive(path.join(rootDir, "templates"), ".html"),
    ...listFilesRecursive(path.join(rootDir, "static/themes/modern/js"), ".js"),
  ].sort();
  const allConflicts = [];
  for (const fullPath of files) {
    const relPath = path.relative(rootDir, fullPath).replace(/\\/g, "/");
    const content = fs.readFileSync(fullPath, "utf8");
    allConflicts.push(...findHiddenInlineConflicts(content, relPath));
  }
  return allConflicts;
}

function main() {
  const conflicts = checkHiddenInlineConflicts(ROOT);
  if (conflicts.length > 0) {
    for (const c of conflicts) {
      console.error(
        `${c.file}:${c.line}: unprefixed "hidden" paired with "${c.conflicting}" (use native HTML hidden attribute / element.hidden instead).`
      );
    }
    return 1;
  }

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "miku-check-css-"));

  try {
    const tailwind = resolveTailwindCommand();
    for (const bundle of CSS_BUNDLES) {
      const tmpOutputPath = path.join(tmpDir, bundle.tmpName);
      const committedPath = path.join(ROOT, bundle.output);
      const result = spawnSync(
        tailwind.cmd,
        [...tailwind.args, "-i", bundle.input, "-o", tmpOutputPath, "--minify"],
        {
          cwd: ROOT,
          stdio: "inherit",
        }
      );

      if (result.error) {
        console.error(`Failed to run tailwindcss: ${result.error.message}`);
        return 1;
      }

      if (result.status !== 0) {
        return result.status || 1;
      }

      const generated = normalizeLineEndings(fs.readFileSync(tmpOutputPath, "utf8"));
      const committed = fs.existsSync(committedPath)
        ? normalizeLineEndings(fs.readFileSync(committedPath, "utf8"))
        : null;

      if (committed === null || committed !== generated) {
        console.error(
          `${bundle.output} is out of date. Run "npm run build:css" and commit ${bundle.output}.`
        );
        return 1;
      }

      console.log(`${bundle.output} is up to date.`);
    }
    return 0;
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
}

if (require.main === module) {
  process.exit(main());
}

module.exports = {
  expandClassCandidates,
  findHiddenInlineConflicts,
  checkHiddenInlineConflicts,
};
