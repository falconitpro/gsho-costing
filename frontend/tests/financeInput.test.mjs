// Run from frontend: node --test tests/financeInput.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";
const load = (f) => import("data:text/javascript;base64," + Buffer.from(ts.transpileModule(readFileSync(new URL(`../src/${f}`, import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText).toString("base64"));
const { numInput } = await load("numberInput.ts");
const { errorMessage } = await load("apiError.ts");

test("Сумма с пробелами и запятой", () => {
  for (const v of ["562 197.66", "562 197,66", "562\u00a0197,66", "562\u202f197,66", " 562197.66 "]) assert.equal(numInput(v), "562197.66");
  assert.equal(numInput(""), "");
});
test("Ошибка проверки полей — понятный текст вместо HTTP 422", () => {
  assert.match(errorMessage(422, [{ loc: ["body", "amount"], type: "decimal_parsing" }]), /^Сумма: введите число/);
  assert.equal(errorMessage(422, [{ loc: ["body", "items", 0, "amount_tx"], type: "missing" }]), "Сумма из операции: не заполнено");
  assert.equal(errorMessage(422, [{ loc: ["body", "x"], type: "other" }]), "Поле «x»: неверное значение");
  assert.equal(errorMessage(422, "Остаток нельзя подтвердить на будущую дату"), "Остаток нельзя подтвердить на будущую дату");
  assert.equal(errorMessage(409, { message: "Конфликт" }), "Конфликт");
  assert.equal(errorMessage(500, null), "HTTP 500");
  assert.equal(errorMessage(422, []), "HTTP 422");
});
