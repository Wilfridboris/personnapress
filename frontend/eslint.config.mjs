import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

// Matches arbitrary-value colour classes such as bg-[#F0F0ED].
const RAW_HEX = String.raw`/\[#[0-9A-Fa-f]{6}\]/`;

// className, or any prop or key ending in ClassName (inputClassName, wrapperClassName).
const CLASS_KEY = String.raw`/^(className|\w+ClassName)$/`;

const RAW_HEX_MESSAGE =
  "Raw hex colour in className. Use a token class instead: paper, paper-deep, white, ink, graphite, border, highlighter, danger, danger-muted, success (for example bg-paper-deep, text-graphite, border-ink).";

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  // Stop new raw hex colour classes. Existing uses are baselined in eslint-suppressions.json.
  {
    files: ["**/*.{ts,tsx,js,jsx}"],
    rules: {
      // Class string sites: className and *ClassName JSX props, and className / *ClassName
      // object keys (status maps). Strings and template parts anywhere inside them.
      "no-restricted-syntax": [
        "error",
        ...[
          `JSXAttribute[name.name=${CLASS_KEY}]`,
          `Property[key.name=${CLASS_KEY}]`,
          `Property[key.value=${CLASS_KEY}]`,
        ].flatMap((site) => [
          { selector: `${site} Literal[value=${RAW_HEX}]`, message: RAW_HEX_MESSAGE },
          { selector: `${site} TemplateElement[value.raw=${RAW_HEX}]`, message: RAW_HEX_MESSAGE },
        ]),
      ],
    },
  },
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    "out/**",
    "build/**",
    "next-env.d.ts",
  ]),
]);

export default eslintConfig;
