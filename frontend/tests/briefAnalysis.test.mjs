// Run from frontend: node --test tests/briefAnalysis.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";
const text = readFileSync(new URL("../src/components/briefAnalysis.ts", import.meta.url), "utf8");
const { outputText } = ts.transpileModule(text, {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 },
});
const { diagnosis, analyze } = await import(
  "data:text/javascript;base64," + Buffer.from(outputText).toString("base64")
);
const row = { key: "common.width", unit: "мм", requirement: "", name: "Ширина" };
const item = { file: "ТЗ", key: row.key, value: "2300 мм", quote: "Ширина 2300 мм", method: "exact" };
test("Границы и единицы", () => {
  assert.equal(diagnosis(["не менее 2,5 м", "до 2300 мм"], "мм"), "Несовместимые значения");
  assert.equal(diagnosis(["> 14 т", "≤ 14000 кг"], "т"), "Несовместимые значения");
  assert.equal(diagnosis(["от 14 т", "≤ 14000 кг"], "т"), "Совместимые границы");
  assert.equal(diagnosis(["2.5 м", "2500"], "мм"), "Равные границы");
  assert.match(diagnosis(["2300 кг", "2.3 м"], "мм"), /Разные/);
  assert.match(diagnosis(["от 2 до 4", "3"], "мм"), /Разные/);
});
test("Ссылки и цитаты двух источников, без автоматической записи", () => {
  const second = { ...item, file: "Приложение", quote: "Транспортная ширина: 2300 мм", method: "dictionary" };
  const merged = analyze([item, second], [row]).issues[0].merge;
  assert.equal(merged.file, "ТЗ; Приложение");
  assert.equal(merged.quote, item.quote + "\n" + second.quote);
  assert.equal(merged.chosen, false);
  assert.equal(analyze([item, { ...second, fromScan: true }], [row]).issues[0].merge, undefined);
  assert.equal(analyze([item, { ...second, unit: "м" }], [row]).questions.length, 1);
});
test("Вопросы не содержат внутренних данных и пропущенных строк", () => {
  const result = analyze(
    [
      item,
      { ...item, value: "2500 мм" },
      { ...item, internal: true, value: "дилер" },
      { ...item, skip: true, value: "9000 мм" },
    ],
    [row],
  );
  assert.equal(result.questions.length, 1);
  assert.doesNotMatch(result.questions[0], /9000|дилер/);
  assert.match(result.questions[0], /2300.*2500/);
  assert.equal(result.issues[0].merge, undefined);
  assert.equal(analyze([item], [{ ...row, requirement: "≤ 2100 мм" }]).questions.length, 1);
});
