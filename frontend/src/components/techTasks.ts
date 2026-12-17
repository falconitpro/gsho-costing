import type { GridRow as Row } from "./TechnicalFlow";
import type { Analysis, Brief, Choice } from "./TechnicalPilot";

export const filters = [
  "Все",
  "Отклонения",
  "Проверить по одной",
  "Нет ответа",
  "Внутренние",
  "Подтвердить",
  "В КП",
  "Решить",
  "Уточнить",
  "Совпадения",
];

export function reviewDecisions(a?: Analysis) {
  const checks = a?.checks || [];
  return (a?.decisions || []).filter(
    (d) =>
      d.kind !== "conflict" ||
      !checks.some(
        (c) =>
          c.members.length === d.members.length &&
          d.members.every((k) => c.members.includes(k)),
      ),
  );
}

export function origin(x: {
  ai?: boolean;
  aiOrigin?: string;
  semanticOrigin?: string;
  semantic?: string;
}) {
  const base =
    x.aiOrigin === "cache"
      ? "ИИ: ранее полученный результат"
      : x.aiOrigin === "model"
        ? "ИИ: новый ответ"
        : x.ai
          ? "ИИ: результат сохранён"
          : "Локальные правила";
  return (
    base +
    (x.semanticOrigin === "cache"
      ? " · словарь из кэша"
      : x.semanticOrigin === "model"
        ? " · новая двойная проверка"
        : x.semantic
          ? " · сохранённая оценка по словарю"
          : "")
  );
}

export function coverage(a?: Analysis, compact = false) {
  if (a?.state !== "done" || a.validation?.outcome === "local") return "";
  const count = a.items?.length || 0;
  const stats = a.semanticStats;
  if (!count || (!a.permitted && !a.ai && !stats)) return "";
  if (compact) {
    const checked = stats ? stats.accepted + stats.contested : 0;
    const total = checked + (stats?.skipped || 0);
    return `ИИ ${a.ai || 0}/${count}` + (total ? ` · Дважды ${checked}/${total}` : "");
  }
  const parts = [`ИИ: ${a.ai || 0} из ${count} строк`];
  if (stats) {
    const checked = stats.accepted + stats.contested;
    if (checked + stats.skipped) parts.push(`Дважды: ${checked} из ${checked + stats.skipped}`);
    if (stats.contested) parts.push(`Разные подсказки: ${stats.contested}`);
  }
  if (a.page?.waiting) parts.push(`На следующий запуск: ${a.page.waiting} гр.`);
  return parts.join(" · ");
}

export function participation(a: Analysis) {
  const parts = [
    a.ai
      ? "ИИ: " + a.ai + " строк" + (a.model ? " · " + a.model : "")
      : "Локальные правила: нет строк с классификацией ИИ",
  ];
  if (a.runMode && !a.permitted)
    parts.push(
      ["semantic", "ai"].includes(a.runMode)
        ? "нет разрешения на ИИ для этого задания"
        : "локальный запуск",
    );
  if (a.newGroups !== undefined)
    parts.push(
      "групп: новых " +
        a.newGroups +
        ", из кэша " +
        (a.reused || 0) +
        ", без результата " +
        (a.pendingGroups || 0),
    );
  else parts.push("история вызовов не сохранена");
  if (a.semanticGroups)
    parts.push(
      "словарь: новых групп " +
        a.semanticGroups.fresh +
        ", из кэша " +
        a.semanticGroups.reused +
        ", без результата " +
        a.semanticGroups.missing,
    );
  if (a.semanticStats)
    parts.push(
      "двойная оценка строк: совпали " +
        a.semanticStats.accepted +
        ", разошлись " +
        a.semanticStats.contested +
        ", пропущено " +
        a.semanticStats.skipped,
    );
  if (a.failed) parts.push("часть обработки не завершена, проверьте вручную");
  if (a.aiTrace) {
    const labels: Record<string, string> = {
      codes: "Коды",
      terms: "Словарь",
      second: "Перепроверка",
    };
    const entries = Object.entries(a.aiTrace);
    if (!entries.length) parts.push("Обращений к шлюзу не было");
    for (const [stage, t] of entries)
      parts.push(
        (labels[stage] || stage) +
          ": ответов шлюза " +
          t.replies +
          " из " +
          t.attempts +
          (t.blocked ? ", заблокировано " + t.blocked : "") +
          (t.errors ? ", ошибок " + t.errors : ""),
      );
  } else if (a.newGroups !== undefined)
    parts.push("Журнал шлюза для запуска не сохранён");
  if (a.page?.resumed) parts.push("Продолжено со второй оценки: " + a.page.resumed + " гр.");
  if (a.page?.awaitingSecond) parts.push("Ожидают второй оценки: " + a.page.awaitingSecond + " гр.");
  const reasons:Record<string,string>={
    PROVIDER_BLOCKED:"запрет или лимит шлюза", TRANSPORT_ERROR:"нет связи с моделью",
    DEADLINE:"истекло время", LIMIT_REACHED:"лимит восстановления", STAGE_CAP:"следующая часть",
    RETRY_EXHAUSTED:"исчерпаны попытки", INDEX_MISSING:"пропуск метки", INDEX_DUPLICATE:"дубль метки",
    ALIGNMENT_UNSAFE:"не удалось сопоставить", JSON_INVALID:"ошибка формата",
    QUESTION_FORBIDDEN:"недопустимый вопрос", CHOICE_RANGE:"код вне словаря"
  };
  for (const [stage,s] of Object.entries(a.validation?.stages||{})){
    const title=stage==="codes"?"Коды":stage==="terms"?"Словарь":"Перепроверка";
    if (s.extraCalls) parts.push(`${title}: повторов ${s.extraCalls}, восстановлено групп ${s.recovered||0}`);
    if (s.reserveCalls) parts.push(`${title}: резерв ${a.reserveModel||""} · вызовов ${s.reserveCalls}`);
    for(const [code,n] of Object.entries(s.finalReasons||{}))
      parts.push(`${title}: ${reasons[code]||"ошибка структуры ответа"} · ${n} гр.`);
  }
  return parts.join(" · ");
}

// Group only by a verified link from this revision. Names and values are not identities.
export function deviationGroups(rows: Row[], analysis?: Analysis) {
  const items = new Map(analysis?.items?.map((x) => [x.key, x]));
  const external = new Map(
    rows.filter((r) => !r.internal).map((r) => [r.key, r]),
  );
  const keys = new Set<string>();
  const groups: {
    name: string;
    members: Row[];
    impact?: string;
    brief?: Brief;
    resolved: boolean;
  }[] = [];
  for (const d of analysis?.decisions || []) {
    if (d.kind !== "diff") continue;
    const members = [...new Set(d.members)].flatMap(
      (k) => external.get(k) || [],
    );
    if (!members.some((r) => !keys.has(r.key))) continue;
    members.forEach((r) => keys.add(r.key));
    groups.push({
      name: d.title,
      members,
      impact: d.impact,
      brief: d.brief,
      resolved: d.resolved,
    });
  }
  for (const r of external.values()) {
    if (keys.has(r.key)) continue;
    if (
      items.get(r.key)?.kind === "diff" ||
      differs(r)
    ) {
      keys.add(r.key);
      groups.push({ name: r.name, members: [r], resolved: !!r.offer });
    }
  }
  return { keys, groups };
}

type Issue = {
  brief?: Brief;
  choice?: Choice;
  name: string;
  members: Row[];
  impact?: string;
  action: string;
  priority: number;
};
export function tasks(rows: Row[], a?: Analysis) {
  const deviations = deviationGroups(rows, a);
  const byKey = new Map(a?.items?.map((x) => [x.key, x]));
  const reviews = new Map(a?.reviewDesk?.items.map((x)=>[x.key,x]));
  const index = new Map(rows.filter((r) => !r.internal).map((r) => [r.key, r]));
  const queue: Issue[] = [];
  const assigned = new Set<string>();
  const checks = new Map<string, string>();
  const conflicts = new Set<string>();
  function add(x: Issue) {
    x.members = x.members.filter(r=>!assigned.has(r.key) && !r.offer && !r.blocked);
    if (!x.members.length) return;
    queue.push(x);
    x.members.forEach((r) => assigned.add(r.key));
  }
  for (const d of deviations.groups) {
    if (!d.resolved) add({ ...d, action: "Оценить отклонение", priority: 0 });
  }
  const choice = a?.choice;
  const linked = new Set<string>();
  if (choice) {
    const members = choice.members.flatMap((k) => index.get(k) || []);
    if (
      members.length === choice.members.length &&
      members.every(
        (r) =>
          !assigned.has(r.key) &&
          !r.blocked &&
          !r.decision &&
          !r.dependency_review,
      )
    ) {
      members.forEach((r) => linked.add(r.key));
      add({
        choice,
        members,
        name: "АКБ, масса и грузоподъёмность",
        action: "Выбрать исполнение",
        priority: 1,
      });
    }
  }
  for (const d of reviewDecisions(a)) {
    if (d.kind !== "conflict" || d.resolved) continue;
    const members = d.members.flatMap((k) => index.get(k) || []);
    members.forEach((r) => conflicts.add(r.key));
    add({
      members,
      name: d.title,
      action: "Сверить противоречие",
      priority: 1,
      impact: d.impact,
    });
  }
  for (const c of a?.checks || []) {
    const members = c.members.flatMap((k) => index.get(k) || []);
    if (
      members.length !== 2 ||
      members.some(
        (r) =>
          assigned.has(r.key) ||
          r.dependency_review ||
          r.answer?.confirmation === "Нет / 否",
      )
    )
      continue;
    members.forEach((r) => checks.set(r.key, c.reason));
    add({
      members,
      name: members[0].name,
      action: "Уточнить у завода",
      priority: 4,
      impact: c.reason,
    });
  }
  for (const group of a?.linkedReview || []) {
    const members = group.members.flatMap(k=>index.get(k)||[]).filter(r=>
      !assigned.has(r.key) && !r.offer && !r.blocked && !r.decision &&
      !r.dependency_review && !reviews.get(r.key)?.approved);
    if (members.length<2) continue;
    const variant=group.kind==="choice";
    const risk=members.some(r=>reviews.get(r.key)?.category==="Риск");
    add({members,name:group.title,impact:group.reason,
      action:variant?"Сравнить варианты":group.conflict?"Сверить источники":"Сверить повтор ТЗ",
      priority:risk?0:variant||group.conflict?1:3});
  }
  const bundles = new Map<string, Issue>();
  for (const v of reviews.values()) {
    const r=index.get(v.key);
    if (!r || r.blocked || r.offer || v.approved || assigned.has(v.key)) continue;
    const group=v.origin&&v.origin!==v.key ? JSON.stringify([v.origin,v.category,v.owner]) : "";
    const existing=group?bundles.get(group):undefined;
    if (existing) {
      existing.members.push(r);
      assigned.add(r.key);
      continue;
    }
    const task={name:r.name,members:[r],action:v.category+" · "+v.owner,
      priority:v.category==="Риск"?0:v.category==="Вариант"?1:3};
    if(group) bundles.set(group,task);
    add(task);
  }
  function lane(r: Row) {
    if (r.internal) return 4;
    if (deviations.keys.has(r.key)) return 1;
    if (linked.has(r.key)) return 7;
    if (checks.has(r.key)) return 8;
    const info = byKey.get(r.key);
    if (
      r.blocked ||
      conflicts.has(r.key) ||
      info?.kind === "conflict" ||
      r.cross ||
      r.warning ||
      r.dependency_review ||
      r.clientCheck ||
      r.quality?.some((x) => x.field !== "hint")
    )
      return 2;
    if (
      r.answer?.confirmation === "Нет / 否" ||
      r.follow_call ||
      r.missingParts ||
      r.decision?.kind === "alternative"
    )
      return 8;
    if (
      r.proposal_draft ||
      r.state === "review" ||
      r.axes?.compliance.result === "variants" ||
      r.preliminary?.result === "variants"
    )
      return 7;
    if (r.offer) return 6;
    if (!r.answer?.value?.trim()) return 3;
    if (reviews.has(r.key)) return 2;
    if (
      r.batch_match &&
      r.answer.confirmed &&
      !r.decision &&
      !r.insight &&
      info?.kind !== "partial" &&
      !info?.semantic?.includes("различаются")
    )
      return 9;
    if (
      r.insight ||
      info?.kind === "word" ||
      info?.semantic?.includes("различаются")
    )
      return 2;
    if (info?.kind === "partial") return 8;
    if (!r.answer.confirmed) return 5;
    return r.worklist === "resolve" ? 7 : 2;
  }
  for (const r of index.values()) {
    if (
      assigned.has(r.key) ||
      r.blocked ||
      r.offer ||
      r.batch_match ||
      r.follow_call
    )
      continue;
    const n = lane(r);
    if (n === 7)
      add({ name: r.name, members: [r], action: "Решить по КП", priority: 2 });
    else if (
      n === 2 &&
      (r.cross ||
        r.warning ||
        r.clientCheck ||
        r.dependency_review ||
        byKey.get(r.key)?.kind === "conflict")
    )
      add({
        name: r.name,
        members: [r],
        action: "Сверить источник",
        priority: 3,
      });
    else if (
      n === 8 &&
      (r.answer?.confirmation === "Нет / 否" || r.missingParts)
    )
      add({
        name: r.name,
        members: [r],
        action: "Уточнить у завода",
        priority: 4,
      });
  }
  queue.sort((x, y) => x.priority - y.priority);
  const lanes = new Map(rows.map((r) => [r.key, lane(r)]));
  return {
    queue,
    reviews,
    checks,
    byKey,
    deviations,
    lane: (r: Row) => lanes.get(r.key) ?? 0,
  };
}

// Статусы независимы. Приоритет очереди не должен скрывать допуск или отсутствие ответа.
export const readyForOffer = (r: Row) => !r.internal && (r.release_ready ?? r.offer);
export const noFactoryValue = (r: Row) => !r.internal && !r.answer?.value?.trim();
export function remainingWork(rows:Row[],lane:(r:Row)=>number,deviations:Set<string>){
  const groups = new Map<string,string[]>();
  for(const r of rows){
    if(r.internal||readyForOffer(r))continue;
    const action = r.blocked || r.dependency_review || r.cross || r.clientCheck || r.warning || r.proposal_draft || r.quality?.some(x=>x.field!=="hint")
      ? "Проверить ограничение"
      : r.decision?.kind==="local" ? "Сверить опцию БХ"
      : r.decision?.kind==="alternative" || r.answer?.confirmation==="Нет / 否" || r.follow_call
        ? "Дозапросить у завода"
      : deviations.has(r.key) ? "Оценить расхождение"
      : r.batch_fact ? "Подтверждено без ограничения ТЗ"
      : r.source_group ? "Сверить по документу"
      : r.linked_draft ? "Есть связанный источник"
      : r.nearby?.length ? "Сопоставить похожие строки"
      : lane(r)===9 ? "Готовы к массовому приёму"
      : lane(r)===7 ? "Выбрать исполнение или решение"
      : r.decision || r.answer?.confirmed ? "Принять решение"
      : noFactoryValue(r) ? (r.requirement?.trim()?"Без ответа по ТЗ":"Без ответа по профилю")
      : r.preliminary?.result==="match" ? "Сверить совпадение с оригиналом"
      : "Сверить ответ завода";
    if(!groups.has(action))groups.set(action,[]);
    groups.get(action)!.push(r.key);
  }
  return [...groups.entries()].sort((a,b)=>a[0].localeCompare(b[0],"ru"));
}
export const differs = (r: Row) => !r.internal && (
  (r.axes?.compliance.result || r.preliminary?.result) === "mismatch" ||
  r.state === "diff" || ["offer","agreed"].includes(r.decision?.kind || "") || !!r.decision?.deviation
);

// Сводка по машине для экрана сделки. Считает только сохранённые данные карты.
export function machineStats(rows: Row[], stale = false) {
  const external = stale ? [] : rows.filter((r) => !r.internal);
  const keys = (test: (r: Row) => unknown) =>
    external.filter(test).map((r) => r.key);
  return {
    rows: external.length,
    unanswered: keys(noFactoryValue),
    unconfirmed: keys((r) => r.answer?.value?.trim() && !r.answer.confirmed),
    confirmed: keys((r) => r.answer?.confirmed),
    deviations: keys(differs),
    offer: keys(readyForOffer),
    contract: keys((r) => readyForOffer(r) && r.contract),
  };
}

// Статус называет следующее действие. Предварительное значение не считается ответом завода.
export function rowStatus(r: Row, n: number, found = false, dirty = false) {
  if (dirty) return "После записи";
  const v = r.axes?.compliance.result || r.preliminary?.result;
  if (n === 1)
    return r.axes?.compliance.preliminary ? "Возможное отклонение" : "Отклонение";
  if (readyForOffer(r)) return r.contract ? "КП и договор" : "Только КП";
  if (r.offer) return "Проверить допуск";
  if (n === 9) return "Совпадает";
  if (n === 5) return "Ждём завод";
  if (n === 6) return "Только КП";
  if (n === 3) return found ? "Найдено · подтвердить" : "Запросить у завода";
  if (n !== 0) return filters[n];
  if (r.decision) return r.label || "Решено";
  if (r.batch_match || v === "match" || r.state === "match") return "Совпадает";
  return r.worklist === "resolve" ? "Решить" : r.requirement ? "Сверить" : "Без ТЗ";
}

// Одно пояснение на группу: общее основание показывается один раз над связанными строками.
export function sharedReason(
  members: { key: string }[],
  reviews: Map<string, { reason?: string }>,
) {
  if (members.length < 2) return "";
  const first = reviews.get(members[0].key)?.reason?.trim() || "";
  return first && members.every((r) => reviews.get(r.key)?.reason?.trim() === first)
    ? first
    : "";
}
