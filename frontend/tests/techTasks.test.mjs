// Run with node --test tests/techTasks.test.mjs; no network, credentials or user data.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

const src = readFileSync(
  new URL("../src/components/techTasks.ts", import.meta.url),
  "utf8",
);
const js = ts.transpile(src, {
  module: ts.ModuleKind.ESNext,
  target: ts.ScriptTarget.ES2020,
});
const { tasks, origin, participation, reviewDecisions, coverage, machineStats, rowStatus, sharedReason } = await import(
  "data:text/javascript;base64," + Buffer.from(js).toString("base64")
);
test("охват не смешивает классификацию и двойную проверку", () => {
  const a={state:"done",permitted:true,items:Array(393),ai:0,failed:true,
    semanticStats:{accepted:114,contested:1,skipped:32},page:{waiting:7}};
  assert.equal(coverage(a,true),"ИИ 0/393 · Дважды 115/147");
  assert.equal(coverage(a),"ИИ: 0 из 393 строк · Дважды: 115 из 147 · Разные подсказки: 1 · На следующий запуск: 7 гр.");
  assert.equal(coverage({...a,state:"pending"}),"");
  assert.equal(coverage({...a,validation:{outcome:"local"}}),"");
  assert.match(participation({...a,validation:{stages:{second:{finalReasons:{STAGE_CAP:7}}}}}),/следующая часть/);
});
const row = (key, extra = {}) => ({
  key,
  name: "Одинаковое имя",
  answer: { value: "10" },
  ...extra,
});
const issue = (members, kind = "diff") => ({
  members,
  kind,
  title: "Параметр",
  resolved: false,
});
test("связи не дублируют очередь и не переносят допуск",()=>{
 const rows=["a","b","c","d","e","f"].map(k=>row(k,{offer:k==="f",answer:k==="b"?null:{value:"8"}}));
 const items=rows.map(r=>({key:r.key,category:"Сверка",owner:"Завод"}));
 const a={reviewDesk:{items},linkedReview:[{members:["a","b"],kind:"duplicate"},{members:["c","d"],kind:"choice"}],
  decisions:[issue(["e","f"]),issue(["e","f"],"conflict")]};
 const t=tasks(rows,a);
 assert.deepEqual(t.queue.map(i=>i.members.map(r=>r.key)),[["e"],["c","d"],["a","b"]]);
 assert.equal(t.lane(rows[1]),3);
 assert.equal(rows[1].answer,null);
});
test("Разные вопросы не создают второй задачи и не разрешают массовое принятие",()=>{
 const rows=["a","b","c","d"].map(k=>row(k,{batch_match:true,answer:{value:"5",confirmed:true},offer:k==="d"}));
 const items=rows.map(r=>({key:r.key,disputed:true,category:"Режим",owner:"Завод"}));
 const t=tasks(rows,{reviewDesk:{items},decisions:[issue(["a","b"])]});
 assert.deepEqual(t.queue.map(i=>i.members.map(r=>r.key)),[["a","b"],["c"]]);
 assert.equal(t.lane(rows[2]),2);
 assert.equal(t.lane(rows[3]),6);
});

test("Общая ячейка группирует вопросы, но не выдаёт допуск",()=>{
 const rows=["a","b","c"].map(k=>row(k));
 const items=rows.map(r=>({key:r.key,origin:r.key==="c"?"other":"cell",category:"Состав",owner:"Завод"}));
 const t=tasks(rows,{reviewDesk:{items}});
 assert.deepEqual(t.queue.map(i=>i.members.map(r=>r.key)),[["a","b"],["c"]]);
 assert.ok(rows.every(r=>t.lane(r)===2));
});

test("Связанные параметры разных АКБ остаются одним выбором, не совпадением", () => {
  const members = ["a", "b", "c", "d"];
  const a = { choice: { members, options: [] }, items: [], decisions: [] };
  const rows = members.map((k) => row(k));
  const t = tasks(rows, a);
  assert.equal(t.queue.length, 1);
  assert.equal(t.queue[0].choice, a.choice);
  assert.ok(rows.every((r) => t.lane(r) === 7));
  assert.equal(tasks(rows.slice(1), a).queue.length, 0);
  assert.match(
    participation({
      aiTrace: { codes: { attempts: 2, replies: 1, blocked: 1, errors: 0 } },
    }),
    /ответов шлюза 1 из 2, заблокировано 1/,
  );
});

test("две машины, общие имена, сгруппированные отклонения", () => {
  for (const sets of [
    [["1"], ["2", "3"]],
    [["1"], ["2", "3"], ["4", "5"]],
  ]) {
    const rows = sets
      .flat()
      .map((k) =>
        row(k, { batch_match: true, answer: { value: "10", confirmed: true } }),
      );
    const a = { decisions: sets.map((k) => issue(k)) };
    const t = tasks(rows, a);
    assert.equal(t.deviations.groups.length, sets.length);
    assert.equal(t.deviations.keys.size, rows.length);
    assert.equal(t.queue.length, sets.length);
    assert.ok(rows.every((r) => t.lane(r) === 1));
    assert.equal(tasks(rows).deviations.keys.size, 0);
    a.decisions[0].resolved = true;
    assert.equal(tasks(rows, a).queue.length, sets.length - 1);
    assert.equal(tasks(rows, a).deviations.groups.length, sets.length);
  }
});
test("дубли, пропуски в отчёте, внутренние строки и новые несовпадения", () => {
  const rows = [
    row("a"),
    row("b", { state: "diff" }),
    row("c", { internal: true, state: "diff" }),
  ];
  const t = tasks(rows, {
    decisions: [issue(["a", "a", "missing", "c"]), issue(["a"])],
  });
  assert.deepEqual([...t.deviations.keys], ["a", "b"]);
  assert.deepEqual(
    t.queue.map((x) => x.members.length),
    [1, 1],
  );
  assert.equal(t.lane(rows[2]), 4);
});
test("проверка не является решением, неподтверждённое совпадение не принимается", () => {
  const rows = [
    row("a", { batch_match: true }),
    row("b", { answer: null }),
    row("c", { insight: {} }),
    row("d", { worklist: "resolve" }),
    row("e", { batch_match: true, answer: { value: "10", confirmed: true } }),
    row("f", { proposal_draft: { value: "8" } }),
    row("g", { answer: { value: "10", confirmation: "Нет / 否" } }),
  ];
  const t = tasks(rows);
  assert.deepEqual(rows.map(t.lane), [5, 3, 2, 5, 9, 7, 8]);
  assert.deepEqual(
    t.queue.map((x) => x.action),
    ["Решить по КП", "Уточнить у завода"],
  );
});
test("пара для уточнения не снимает другое противоречие", () => {
  const rows = ["a", "b", "c", "d"].map((k) => row(k));
  const a = {
    decisions: [issue(["a", "b"], "conflict"), issue(["c", "d"], "conflict")],
    checks: [{ members: ["b", "a"], reason: "Сверить единицы" }],
  };
  assert.equal(reviewDecisions(a).length, 1);
  const t = tasks(rows, a);
  assert.deepEqual(
    t.queue.map((x) => x.action),
    ["Сверить противоречие", "Уточнить у завода"],
  );
  assert.deepEqual(rows.map(t.lane), [8, 8, 2, 2]);
});
test("настройка модели не доказывает участие, кэш не равен новому вызову", () => {
  assert.match(
    participation({ mode: "semantic", ai: 0 }),
    /история вызовов не сохранена/,
  );
  assert.match(
    participation({ runMode: "semantic", permitted: false, ai: 0 }),
    /нет разрешения/,
  );
  assert.match(origin({ aiOrigin: "cache" }), /ранее/);
  assert.match(origin({ aiOrigin: "model" }), /новый/);
});

test("сводка машины считает только внешние строки и возвращает ключи для перехода", () => {
  const rows=[
    {key:"a",internal:false,answer:{value:"10",confirmed:true},offer:true,contract:true},
    {key:"b",internal:false,answer:{value:" ",confirmed:false}},
    {key:"c",internal:false,answer:{value:"7",confirmed:false},state:"diff"},
    {key:"d",internal:false,answer:{value:"8",confirmed:true},axes:{compliance:{result:"mismatch"}}},
    {key:"e",internal:true,answer:{value:"1",confirmed:true},offer:true},
  ];
  const s=machineStats(rows);
  assert.equal(s.rows,4);
  assert.deepEqual(s.unanswered,["b"]);
  assert.deepEqual(s.unconfirmed,["c"]);
  assert.deepEqual(s.confirmed,["a","d"]);
  assert.deepEqual(s.deviations,["c","d"]);
  assert.deepEqual(s.offer,["a"]);
  assert.deepEqual(s.contract,["a"]);
  const stale=machineStats(rows,true);
  assert.equal(stale.rows,0);
  assert.deepEqual(stale.unanswered,[]);
});
test("статус называет действие: предварительное значение не равно ответу завода", () => {
  const r={key:"a",requirement:"6 м³"};
  assert.equal(rowStatus(r,3,true),"Найдено · подтвердить");
  assert.equal(rowStatus(r,3,false),"Запросить у завода");
  assert.equal(rowStatus(r,3,true,true),"После записи");
  assert.equal(rowStatus({...r,axes:{compliance:{result:"mismatch",preliminary:true}}},1),"Возможное отклонение");
  assert.equal(rowStatus(r,1),"Отклонение");
  assert.equal(rowStatus({...r,offer:true,contract:true},6),"КП и договор");
  assert.equal(rowStatus({...r,offer:true},3,true),"Только КП");
  assert.equal(rowStatus(r,5),"Ждём завод");
  assert.equal(rowStatus(r,9),"Совпадает");
  assert.equal(rowStatus(r,0),"Сверить");
  assert.equal(rowStatus({key:"b"},0),"Без ТЗ");
});
test("общее пояснение группы показывается один раз", () => {
  const reviews=new Map([["a",{reason:"Одно основание"}],["b",{reason:" Одно основание "}],["c",{reason:"Другое"}]]);
  assert.equal(sharedReason([{key:"a"},{key:"b"}],reviews),"Одно основание");
  assert.equal(sharedReason([{key:"a"},{key:"c"}],reviews),"");
  assert.equal(sharedReason([{key:"a"}],reviews),"");
  assert.equal(sharedReason([{key:"a"},{key:"x"}],reviews),"");
});
