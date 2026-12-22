#!/usr/bin/env node
const fs = require("fs");
const os = require("os");
const path = require("path");
const { spawnSync } = require("child_process");

const ROOT = path.resolve(__dirname, "..");
const INPUT_CSS = "static/themes/modern/css/tailwind-input.css";
const COMMITTED_CSS = "static/themes/modern/css/main.css";
const COMMITTED_CSS_PATH = path.join(ROOT, COMMITTED_CSS);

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

function main() {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "miku-check-css-"));
  const tmpOutputPath = path.join(tmpDir, "main.css");

  try {
    const tailwind = resolveTailwindCommand();
    const result = spawnSync(
      tailwind.cmd,
      [...tailwind.args, "-i", INPUT_CSS, "-o", tmpOutputPath, "--minify"],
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
    const committed = fs.existsSync(COMMITTED_CSS_PATH)
      ? normalizeLineEndings(fs.readFileSync(COMMITTED_CSS_PATH, "utf8"))
      : null;

    if (committed === null || committed !== generated) {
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
