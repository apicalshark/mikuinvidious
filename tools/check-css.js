#!/usr/bin/env node
const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawnSync } = require("child_process");

const ROOT = path.resolve(__dirname, "..");
const INPUT_CSS = "static/themes/modern/css/tailwind-input.css";
const COMMITTED_CSS = "static/themes/modern/css/main.css";
const COMMITTED_CSS_PATH = path.join(ROOT, COMMITTED_CSS);

function resolveTailwindBin() {
  const binName = process.platform === "win32" ? "tailwindcss.cmd" : "tailwindcss";
  const localBin = path.join(ROOT, "node_modules", ".bin", binName);
  return fs.existsSync(localBin) ? localBin : binName;
}

function main() {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "miku-check-css-"));
  const tmpOutputPath = path.join(tmpDir, "main.css");

  try {
    const result = spawnSync(
      resolveTailwindBin(),
      ["-i", INPUT_CSS, "-o", tmpOutputPath, "--minify"],
      {
        cwd: ROOT,
        stdio: "inherit",
        shell: process.platform === "win32",
      }
    );

    if (result.error) {
      console.error(`Failed to run tailwindcss: ${result.error.message}`);
      return 1;
    }

    if (result.status !== 0) {
      return result.status || 1;
    }

    const generated = fs.readFileSync(tmpOutputPath);
    const committed = fs.existsSync(COMMITTED_CSS_PATH)
      ? fs.readFileSync(COMMITTED_CSS_PATH)
      : null;

    if (!committed || !committed.equals(generated)) {
      console.error(
        `${COMMITTED_CSS} is out of date. Run "npm run build:css" and commit ${COMMITTED_CSS}.`
      );
      return 1;
    }

    console.log(`${COMMITTED_CSS} is up to date.`);
    return 0;
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
}

process.exit(main());
