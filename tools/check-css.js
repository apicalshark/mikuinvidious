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

function main() {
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

process.exit(main());
