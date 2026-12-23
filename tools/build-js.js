#!/usr/bin/env node
const fs = require("fs");
const path = require("path");
const { minify } = require("terser");

const ROOT = path.resolve(__dirname, "..");
const SOURCE_DIR = path.join(ROOT, "static/themes/modern/js");
const DIST_DIR = path.join(ROOT, "static/themes/modern/dist/js");
const LICENSE_HEADER_RE = /^(\/\*\s*@license\s+magnet:[^\n]*AGPL-3\.0\s*\*\/)/;
const LICENSE_FOOTER = "/* @license-end */";
const LICENSE_FOOTER_RE = /\/\*\s*@license-end\s*\*\/\s*$/;

function normalizeLineEndings(text) {
  return text.replace(/\r\n/g, "\n");
}

function listSourceFiles(sourceDir = SOURCE_DIR) {
  return fs
    .readdirSync(sourceDir, { withFileTypes: true })
    .filter((entry) => entry.isFile() && entry.name.endsWith(".js"))
    .map((entry) => entry.name)
    .sort();
}

function outputFilenameFor(sourceFilename) {
  return `${sourceFilename.slice(0, -3)}.min.js`;
}

function extractLibreJsMarkers(source, filename) {
  const normalized = normalizeLineEndings(source);
  const headerMatch = normalized.match(LICENSE_HEADER_RE);
  if (!headerMatch) {
    throw new Error(`${filename} is missing a leading AGPL-3.0 @license magnet: header.`);
  }
  if (!LICENSE_FOOTER_RE.test(normalized)) {
    throw new Error(`${filename} is missing a trailing /* @license-end */ footer.`);
  }
  return {
    header: headerMatch[1],
    footer: LICENSE_FOOTER,
  };
}

async function minifyFile(sourcePath) {
  const filename = path.basename(sourcePath);
  const source = normalizeLineEndings(fs.readFileSync(sourcePath, "utf8"));
  const { header, footer } = extractLibreJsMarkers(source, filename);

  const result = await minify(source, {
    module: false,
    toplevel: false,
    compress: {
      passes: 2,
    },
    mangle: {
      toplevel: false,
    },
    format: {
      comments: false,
    },
    sourceMap: false,
  });

  if (typeof result.code !== "string") {
    throw new Error(`Terser produced no output for ${filename}.`);
  }

  return `${header}\n${result.code}\n${footer}\n`;
}

async function buildJs({ sourceDir = SOURCE_DIR, outDir = DIST_DIR, quiet = false } = {}) {
  const sourceFiles = listSourceFiles(sourceDir);
  if (sourceFiles.length === 0) {
    throw new Error(`No source JS files found in ${sourceDir}`);
  }

  fs.mkdirSync(outDir, { recursive: true });
  const expectedOutputs = new Set();
  const manifest = [];

  for (const sourceFilename of sourceFiles) {
    const sourcePath = path.join(sourceDir, sourceFilename);
    const outFilename = outputFilenameFor(sourceFilename);
    const outPath = path.join(outDir, outFilename);
    const minified = await minifyFile(sourcePath);

    fs.writeFileSync(outPath, minified, "utf8");
    expectedOutputs.add(outFilename);

    const sourceBytes = Buffer.byteLength(fs.readFileSync(sourcePath, "utf8"), "utf8");
    const minifiedBytes = Buffer.byteLength(minified, "utf8");
    manifest.push({ sourceFilename, outFilename, sourceBytes, minifiedBytes });

    if (!quiet) {
      const pct = (((sourceBytes - minifiedBytes) / sourceBytes) * 100).toFixed(1);
      console.log(
        `minified ${sourceFilename} -> ${outFilename} (${sourceBytes} -> ${minifiedBytes} B, -${pct}%)`
      );
    }
  }

  for (const entry of fs.readdirSync(outDir, { withFileTypes: true })) {
    if (!expectedOutputs.has(entry.name)) {
      fs.rmSync(path.join(outDir, entry.name), { recursive: true, force: true });
    }
  }

  return manifest;
}

function parseOutDir(argv) {
  const idx = argv.indexOf("--out-dir");
  if (idx !== -1 && argv[idx + 1]) {
    return path.resolve(ROOT, argv[idx + 1]);
  }
  return DIST_DIR;
}

if (require.main === module) {
  const outDir = parseOutDir(process.argv.slice(2));
  buildJs({ outDir })
    .then((manifest) => {
      const totalSrc = manifest.reduce((acc, item) => acc + item.sourceBytes, 0);
      const totalMin = manifest.reduce((acc, item) => acc + item.minifiedBytes, 0);
      const pct = (((totalSrc - totalMin) / totalSrc) * 100).toFixed(1);
      console.log(
        `Built ${manifest.length} minified JS files (${totalSrc} -> ${totalMin} B, -${pct}%).`
      );
    })
    .catch((err) => {
      console.error(err instanceof Error ? err.message : String(err));
      process.exit(1);
    });
}

module.exports = {
  ROOT,
  SOURCE_DIR,
  DIST_DIR,
  LICENSE_HEADER_RE,
  LICENSE_FOOTER,
  normalizeLineEndings,
  listSourceFiles,
  outputFilenameFor,
  buildJs,
};
