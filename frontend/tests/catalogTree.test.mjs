import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";
const { outputText } = ts.transpileModule(readFileSync(new URL("../src/catalogTree.ts", import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { catalogTreePath, catalogModels, catalogTreeCounts } = await import("data:text/javascript;base64," + Buffer.from(outputText).toString("base64"));
const model = (id, status, executions) => ({ id, model: id, status, executions });
const factory = (id, models) => ({ factory_id: id, factory: `Synthetic ${id}`, types: [{ machine_type: "Test type", models }] });
const publicTree = [factory("F1", [model("approved", "approved", [{ id: "E1" }])])];
const editorTree = [factory("F1", [model("approved", "approved", [{ id: "E1" }, { id: "E2", status: "pending" }])]),
  factory("F2", [model("pending", "pending", [{ id: "E3", status: "pending" }])])];

test("same catalog endpoint for overview and browser with role-dependent pending visibility", () => {
  assert.equal(catalogTreePath(false), "/api/catalog/tree?include_pending=false");
  assert.equal(catalogTreePath(true), "/api/catalog/tree?include_pending=true");
});
test("visible overview counts match the equipment browser, including pending models for editors", () => {
  assert.deepEqual(catalogTreeCounts(publicTree), { models: 1, execs: 1 });
  assert.deepEqual(catalogTreeCounts(editorTree), { models: 2, execs: 3 });
  assert.equal(catalogTreeCounts(editorTree).models, catalogModels(editorTree).length);
  assert.deepEqual(catalogTreeCounts([]), { models: 0, execs: 0 });
});
