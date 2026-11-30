import js from "@eslint/js";
import functional from "eslint-plugin-functional";
import unicorn from "eslint-plugin-unicorn";
import { defineConfig } from "eslint/config";
import tseslint from "typescript-eslint";

const arrowRules = [
  { selector: "FunctionDeclaration[generator=false]", message: "Use an arrow function." },
  { selector: "FunctionExpression[generator=false]", message: "Use an arrow function." },
];

const loopRule = {
  selector: "ForStatement, ForInStatement, WhileStatement, DoWhileStatement",
  message: "Use map, filter or reduce, or for…of for effects that must run in order.",
};

const shapeRules = [...arrowRules, loopRule];

const exportRule = { selector: "ExportDefaultDeclaration", message: "Use a named export." };

// Speed rules: see AGENTS.md.
const intlRule = {
  selector: "NewExpression[callee.object.name='Intl'][callee.property.name='DateTimeFormat']",
  message: "Use dateFormat from #date-format.ts: making a formatter costs ~50 µs, and day helpers run in loops.",
};

const queryInLoopRule = {
  selector:
    "CallExpression[callee.property.name=/^(map|flatMap|filter|forEach|some|every|find|reduce)$/] > ArrowFunctionExpression CallExpression[callee.property.name='prepare']",
  message: "A query per item: read the set in one query (JOIN or IN), or at least prepare the statement once outside.",
};

const eagerSchemaRule = {
  selector:
    "CallExpression[callee.property.name=/^(compile|getSchema)$/][arguments.length>0]:not(CallExpression[callee.name='lazily'] *)",
  message:
    "Compile a schema where it's first checked, with lazily from #lazy-validator.ts: compiling all at start took 0.3 s.",
};

const pageReadRule = {
  selector: "CallExpression[callee.name='parsePage'] CallExpression[callee.property.name='read']",
  message: "Read a page with thread.page(file), which keeps it parsed until the file or HEAD changes.",
};

const speedRules = [intlRule, queryInLoopRule, pageReadRule];

// Memory search keeps every chunk's vector in memory, in step with MemoryStore's writes: no other code touches them.
const chunksRule = {
  selector: "Literal[value=/memory_chunks/], TemplateElement[value.raw=/memory_chunks/]",
  message: "Reach memory_chunks through MemoryStore (src/store/memory.ts), which keeps search's vectors in step.",
};

export default defineConfig(
  { ignores: ["node_modules/", "voice/", "protocol/types.ts", "src/engine/codex/bindings/"] },
  js.configs.recommended,
  {
    files: ["**/*.ts"],
    extends: [tseslint.configs.strictTypeChecked, tseslint.configs.stylisticTypeChecked, unicorn.configs.recommended],
    plugins: { functional },
    languageOptions: { parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname } },
    rules: {
      "@typescript-eslint/consistent-type-definitions": ["error", "type"],
      "@typescript-eslint/restrict-template-expressions": ["error", { allowNumber: true }],
      "@typescript-eslint/switch-exhaustiveness-check": ["error", { considerDefaultExhaustiveForUnions: false }],
      "functional/no-let": "error",
      "functional/no-classes": "error",
      "functional/no-class-inheritance": "error",
      "functional/immutable-data": ["error", { ignoreAccessorPattern: ["process.exitCode"] }],
      "prefer-arrow-callback": "error",
      "no-restricted-syntax": ["error", ...shapeRules, exportRule, ...speedRules],
      "no-restricted-imports": ["error", { patterns: [{ group: ["../*"], message: "Import through a # subpath." }] }],
      "unicorn/no-array-reduce": "off",
      "unicorn/no-array-callback-reference": "off",
      "unicorn/no-nested-ternary": "off",
      "unicorn/no-null": "off",
      "unicorn/consistent-boolean-name": "off",
      "unicorn/prefer-smaller-scope": "off",
    },
  },
  {
    files: ["src/**/*.ts"],
    rules: { "no-restricted-syntax": ["error", ...shapeRules, exportRule, ...speedRules, eagerSchemaRule, chunksRule] },
  },
  {
    files: ["src/store/memory.ts", "src/store/migrations.ts"],
    rules: { "no-restricted-syntax": ["error", ...shapeRules, exportRule, ...speedRules, eagerSchemaRule] },
  },
  // Tools' schemas are compiled at their first check already, and kept.
  {
    files: ["src/tools/input.ts"],
    rules: { "no-restricted-syntax": ["error", ...shapeRules, exportRule, ...speedRules, chunksRule] },
  },
  { files: ["src/cell.ts", "src/http/stream.ts"], rules: { "functional/immutable-data": "off" } },
  // The one formatter cache, and the one hot numeric loop (memory search's vectors, kept in typed arrays and scored
  // against every query).
  { files: ["src/date-format.ts"], rules: { "no-restricted-syntax": ["error", ...shapeRules, exportRule] } },
  {
    files: ["src/memory/vectors.ts"],
    rules: {
      "functional/no-let": "off",
      "functional/immutable-data": "off",
      "no-restricted-syntax": ["error", ...arrowRules, exportRule],
    },
  },
  { files: ["capabilities/sdk/runtime.ts"], rules: { "unicorn/no-process-exit": "off" } },
  {
    files: ["test/support/capabilities/*.ts", "test/support/voice/*.ts"],
    rules: { "functional/immutable-data": "off", "unicorn/no-process-exit": "off" },
  },
  { files: ["*.config.ts"], rules: { "no-restricted-syntax": ["error", ...shapeRules] } },
);
