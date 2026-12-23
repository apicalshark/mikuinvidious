const js = require("@eslint/js");
const globals = require("globals");

module.exports = [
  {
    ignores: [
      "node_modules/**",
      ".venv/**",
      "static/vjs/**",
      "static/danmakujs/**",
      "static/opencc-js/**",
      "static/themes/modern/dist/**",
    ],
  },
  {
    files: ["static/themes/modern/js/*.js"],
    ...js.configs.recommended,
    languageOptions: {
      ecmaVersion: "latest",
      sourceType: "script",
      globals: {
        ...globals.browser,
        helpers: "readonly",
        I18n: "readonly",
        dashjs: "readonly",
        Hls: "readonly",
        mpegts: "readonly",
        Danmaku: "readonly",
        OpenCC: "readonly",
      },
    },
    rules: {
      ...js.configs.recommended.rules,
      "no-empty": ["error", { allowEmptyCatch: true }],
    },
  },
  {
    files: ["tools/*.js", "tests/js/*.js", "eslint.config.js"],
    ...js.configs.recommended,
    languageOptions: {
      ecmaVersion: "latest",
      sourceType: "commonjs",
      globals: {
        ...globals.node,
      },
    },
  },
];
