// Run from frontend: node --test tests/financeInput.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";
const load = (f) => import("data:text/javascript;base64," + Buffer.from(ts.transpileModule(readFileSync(new URL(`../src/${f}`, import.meta.url), "utf8"), {
  compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText).toString("base64"));
const { numInput } = await load("numberInput.ts");
const { errorMessage } = await load("apiError.ts");
const { byConfidence, decimal, previewTotals } = await load("financeReview.ts");

const payment = (code, confidence, currency, direction, amount) =>
  ({ proposal: { code, title: code, confidence }, currency, direction, amount });
const batch = [
  payment("bank", "high", "RUB", "out", "0.10"),
  payment("bank", "high", "RUB", "out", "0.20"),
  payment("bank", "medium", "CNY", "out", "5"),
  payment("own", "low", "RUB", "in", "10.01"),
  payment("own", "high", "RUB", "out", "8.5"),
];
test("В предпросмотр и подтверждение попадают только видимые строки", () => {
  const subset = byConfidence(batch, "high");
  assert.deepEqual(subset, [batch[0], batch[1], batch[4]]);
  const result = previewTotals(subset);
  assert.equal(result.articles.length, 2);
  assert.equal(decimal(result.articles[0].outgoing), "0.30");
  assert.equal(result.totals.length, 1);
  assert.equal(result.totals[0].count, subset.length);
  assert.equal(decimal(result.totals[0].outgoing), "8.80");
  assert.equal(byConfidence(batch, "").length, 5);
  assert.equal(byConfidence([{proposal:null}, ...batch], "low").length, 1);
});
test("Итоги раздельно по статьям, валютам и направлениям без взаимозачёта", () => {
  const { articles, totals } = previewTotals(batch);
  assert.equal(articles.length, 3);
  assert.deepEqual(totals.map(r => [r.currency, r.count, decimal(r.incoming), decimal(r.outgoing)]),
    [["CNY", 1, "0.00", "5.00"], ["RUB", 4, "10.01", "8.80"]]);
  assert.equal(decimal(previewTotals([payment("bank", "high", "RUB", "out", "9007199254740993.01")]).totals[0].outgoing), "9007199254740993.01");
});
test("Группировка по счёту и статье не меняет итоги, одинаковые названия не объединяют разные счета", () => {
  const rows = batch.map((row, i) => ({ ...row, account_id: i === 0 ? "A" : "B", account_title: "Банк …1234" }));
  const articles = previewTotals(rows, "article");
  const accounts = previewTotals(rows, "account");
  const both = previewTotals(rows, "both");
  assert.equal(articles.articles.length, 3);
  assert.equal(accounts.articles.length, 3);
  assert.equal(both.articles.length, 4);
  assert.deepEqual(articles.totals, accounts.totals);
  assert.deepEqual(articles.totals, both.totals);
  assert.equal(accounts.articles.find(r => r.count === 3).outgoing, 870n);
  assert.equal(previewTotals(byConfidence(rows, "high"), "both").articles.length, 3);
  assert.equal(previewTotals(batch, "account").articles[0].title, "Счёт не указан");
});
test("Некорректная строка блокирует итоги, а не превращается в ноль", () => {
  for (const amount of [null, "", "-1", "1.234", "NaN"]) assert.equal(previewTotals([{...batch[0], amount}]), null);
  assert.equal(previewTotals([{...batch[0], direction: ""}]), null);
  assert.equal(previewTotals([{...batch[0], currency: ""}]), null);
});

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
