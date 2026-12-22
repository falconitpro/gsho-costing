import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";
const { outputText } = ts.transpileModule(readFileSync(new URL("../src/moduleRecovery.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { isModuleLoadError, retryRouteModule } = await import("data:text/javascript;base64," + Buffer.from(outputText).toString("base64"));
const fail = () => new TypeError("Importing a module script failed.");
test("only chunk-specific browser errors are classified", () => {
  for (const msg of ["Importing a module script failed.", "Failed to fetch dynamically imported module: /assets/a.js", "Error loading dynamically imported module", "Loading chunk 124 failed", "Unable to preload CSS"]) assert.equal(isModuleLoadError(new Error(msg)), true);
  for (const msg of ["Failed to fetch", "Load failed", "Cannot read properties of undefined", "network timeout"]) assert.equal(isModuleLoadError(new Error(msg)), false);
});
test("transient module failure retries once and preserves value", async () => {
  let attempts = 0, waits = 0;
  const value = await retryRouteModule(async () => { if (++attempts === 1) throw fail(); return 42; }, async () => { waits++; });
  assert.equal(value, 42); assert.equal(attempts, 2); assert.equal(waits, 1);
});
test("persistent module failure does not loop; unrelated errors never retry", async () => {
  let attempts = 0;
  await assert.rejects(retryRouteModule(async () => { attempts++; throw fail(); }, async () => {}), /Importing a module/);
  assert.equal(attempts, 2);
  attempts = 0;
  await assert.rejects(retryRouteModule(async () => { attempts++; throw new TypeError("Failed to fetch"); }, async () => {}), /Failed to fetch/);
  assert.equal(attempts, 1);
});
