import cloudflare from "@cloudflare/oxlint-config";
import { defineConfig } from "oxlint";

// Baseline from the migrate-oxlint-config skill. Rules that fail on the
// existing code are off for now; turn each one back on with its fixes.
export default defineConfig({
  extends: [cloudflare],
  env: cloudflare.env,
  ignorePatterns: cloudflare.ignorePatterns,
  rules: {
    "eslint/curly": "off",
    "eslint/eqeqeq": "off",
    "eslint/no-unsafe-finally": "off",
    "eslint/no-useless-assignment": "off",
    "import/consistent-type-specifier-style": "off",
    "import/no-namespace": "off",
    "quality/no-chained-type-assertions": "off",
    "quality/no-conditional-empty-object-spread": "off",
    "quality/no-unsafe-dictionary-type": "off",
    "react/no-unescaped-entities": "off",
    "react/set-state-in-effect": "off",
    "typescript/array-type": "off",
    "typescript/no-non-null-assertion": "off",
    // Type-aware rules that need assertion clean-up across old pages.
    "typescript/no-misused-promises": "off",
    "typescript/no-unnecessary-type-assertion": "off",
    "typescript/no-unsafe-type-assertion": "off",
    "unicorn/catch-error-name": "off",
    "unicorn/consistent-function-scoping": "off",
    "unicorn/numeric-separators-style": "off",
    "unicorn/prefer-at": "off",
    "unicorn/prefer-dom-node-append": "off",
    "unicorn/prefer-string-replace-all": "off",
  },
});
