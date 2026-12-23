#!/usr/bin/env node
const fs = require("fs");
const os = require("os");
const path = require("path");
const {
  SOURCE_DIR,
  DIST_DIR,
  LICENSE_HEADER_RE,
  LICENSE_FOOTER,
  normalizeLineEndings,
  listSourceFiles,
  outputFilenameFor,
  buildJs,
} = require("./build-js");

const COMMITTED_DIST_REL = "static/themes/modern/dist/js";

async function main() {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "miku-check-js-"));

  try {
    const manifest = await buildJs({ sourceDir: SOURCE_DIR, outDir: tmpDir, quiet: true });
    const errors = [];

    if (!fs.existsSync(DIST_DIR)) {
      console.error(
        `${COMMITTED_DIST_REL} is missing. Run "npm run build:js" and commit ${COMMITTED_DIST_REL}/.`
      );
      return 1;
    }

    const expectedNames = new Set(listSourceFiles(SOURCE_DIR).map(outputFilenameFor));

    for (const entry of fs.readdirSync(DIST_DIR, { withFileTypes: true })) {
      if (!expectedNames.has(entry.name)) {
        errors.push(`unexpected file ${COMMITTED_DIST_REL}/${entry.name}`);
      }
    }

    for (const { sourceFilename, outFilename, sourceBytes, minifiedBytes } of manifest) {
      const generatedPath = path.join(tmpDir, outFilename);
      const committedPath = path.join(DIST_DIR, outFilename);
      const generated = normalizeLineEndings(fs.readFileSync(generatedPath, "utf8"));

      if (minifiedBytes >= sourceBytes) {
        errors.push(
          `${outFilename} (${minifiedBytes} B) is not smaller than ${sourceFilename} (${sourceBytes} B)`
        );
      }

      if (!LICENSE_HEADER_RE.test(generated)) {
        errors.push(`${outFilename} is missing its leading AGPL-3.0 @license magnet: header`);
      }

      if (!generated.trimEnd().endsWith(LICENSE_FOOTER)) {
        errors.push(`${outFilename} is missing its trailing ${LICENSE_FOOTER} footer`);
      }

      if (!fs.existsSync(committedPath)) {
        errors.push(`missing ${COMMITTED_DIST_REL}/${outFilename}`);
        continue;
      }

      const committed = normalizeLineEndings(fs.readFileSync(committedPath, "utf8"));
      if (committed !== generated) {
        errors.push(`stale ${COMMITTED_DIST_REL}/${outFilename}`);
      }
    }

    if (errors.length > 0) {
      for (const err of errors) {
        console.error(err);
      }
      console.error(
        `${COMMITTED_DIST_REL} is out of date. Run "npm run build:js" and commit ${COMMITTED_DIST_REL}/.`
      );
      return 1;
    }

    console.log(`${COMMITTED_DIST_REL} (${manifest.length} files) is up to date.`);
    return 0;
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
}

main()
  .then((code) => process.exit(code))
  .catch((err) => {
    console.error(err instanceof Error ? err.message : String(err));
    process.exit(1);
  });
