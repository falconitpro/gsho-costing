import { useEffect, useState } from "react";
import type { Position } from "./TechnicalFlow";
import { useUnsaved } from "../unsaved";

export type Register = { people: Record<string,string>; me: string; canReport: boolean; leads: Record<string,string | null>; categories: Record<string, string>; teams: string[]; stages: Record<string, string> };
export type Obligation = {
  assignedTeam: boolean;
  category: string;
  team: string;
  assignee: string;
  assignee_id: string;
  due: string;
  stage: string;
  note: string;
  by: string;
  at: string;
  reason: string;
  suggested: string;
  review: boolean;
  late: boolean;
};
type Props = {
  editing: (value: boolean) => void;
  positions: Position[];
  catalog: Register;
  editable: boolean;
  blocked: boolean;
  download: () => void;
  submit: (body: object, n: number, done: () => void) => void;
  inspect: (p: Position, key: string) => void;
};
const filters = {
  all: "Все",
  mine: "Мои открытые",
  noTask: "Без задачи",
  review: "Проверить категорию",
  late: "Просрочено",
  unassigned: "Без исполнителя",
  internal: "Внутри БХ",
  diff: "Отклонения",
  open: "Не исполнено",
};
function options(names: Record<string, string>) {
  return Object.entries(names).map(([key, label]) => (
    <option key={key} value={key}>
      {label}
    </option>
  ));
}
export default function Obligations({
  positions,
  catalog,
  editable,
  blocked,
  download,
  submit,
  inspect,
  editing,
}: Props) {
  const [mode, filter] = useState<keyof typeof filters>(() => new URLSearchParams(window.location.search).get("register") === "mine" ? "mine" : "all");
  const [term, search] = useState("");
  const [topic, category] = useState("");
  const [team, department] = useState("");
  const [stage, status] = useState("");
  const [pid, machine] = useState("");
  const [page, turn] = useState(0);
  const [selected, pick] = useState<string[]>([]);
  const [patch, change] = useState<Record<string, string>>({});
  const [preview, review] = useState(false);
  const [auto, route] = useState(false);
  const dirty = auto || !!Object.keys(patch).length;
  useUnsaved(dirty, "реестр обязательств");
  useEffect(() => {
    editing(dirty);
    return () => editing(false);
  }, [dirty, editing]);
  const entries = positions.flatMap((p, i) =>
    !p.data || p.stale
      ? []
      : p.data.rows.flatMap((r) =>
          r.obligation ? [{ p, r, o: r.obligation, id: p.id + ":" + r.key, model: i + 1 + " · " + p.model }] : [],
        ),
  );
  const incomplete = positions.some((p) => !p.data || p.stale);
  const matched = entries.filter(
    ({ p, r, o, model }) =>
      (!topic || o.category === topic) &&
      (!team || o.team === team) &&
      (!stage || o.stage === stage) &&
      (!pid || pid === p.id) &&
      [model, r.name, r.requirement, r.source?.file, r.source?.quote, o.assignee, o.note]
        .join(" ")
        .toLowerCase()
        .includes(term.toLowerCase().trim()),
  );
  const sets = {
    all: matched,
    mine: matched.filter((x) => x.o.assignee_id === catalog.me && x.o.stage !== "done"),
    noTask: matched.filter((x) => x.o.stage !== "done" && !x.o.assignee_id),
    review: matched.filter((x) => x.o.review),
    late: matched.filter((x) => x.o.late),
    unassigned: matched.filter((x) => !x.o.assignee),
    internal: matched.filter((x) => x.r.internal),
    diff: matched.filter((x) => x.r.state === "diff"),
    open: matched.filter((x) => x.o.stage !== "done"),
  };
  const results = sets[mode];
  const last = Math.max(0, Math.ceil(results.length / 10) - 1);
  const current = Math.min(page, last);
  const visible = results.slice(current * 10, current * 10 + 10);
  const marked = entries.filter((x) => selected.includes(x.id));
  const canEdit = !blocked && (editable || (mode === "mine" && catalog.canReport));
  const teamNames = new Set(marked.map(({o}) => patch.team || o.team));
  const lead = teamNames.size === 1 && !patch.category ? catalog.leads[[...teamNames][0]] : null;
  const routing = Object.fromEntries(Object.entries(catalog.leads).filter(([, uid]) => uid && catalog.people[uid])) as Record<string, string>;
  const routable = results.filter(({ o }) => !o.assignee && !o.due && !o.review && o.stage !== "done" && routing[o.team]);
  const missingDate = auto ? !patch.due : marked.some(({o}) => (patch.assignee_id ?? o.assignee_id) && !(patch.due ?? o.due));
  function clear() {
    pick([]);
    route(false);
    change({});
    review(false);
  }
  function reset() {
    turn(0);
    clear();
  }
  function edit(key: string, value: string) {
    const next = { ...patch };
    if ((!value && ["category", "team", "stage"].includes(key)) || (key === "assignee_id" && value === "same")) delete next[key];
    else next[key] = value;
    change(next);
  }
  function save() {
    const groups = positions
      .map((p) => ({
        pid: p.id,
        revision: p.revision,
        keys: marked.filter((x) => x.p.id === p.id).map((x) => x.r.key),
      }))
      .filter((g) => g.keys.length);
    submit({ groups, ...patch, ...(auto ? { routing: Object.fromEntries(marked.map(({o}) => [o.team, routing[o.team]])) } : {}) }, marked.length, clear);
  }
  const teams = Object.fromEntries(catalog.teams.map((t) => [t, t]));
  return (
    <section className="bhregistry">
      <div className="bhline">
        <h3>Обязательства по сделке</h3>
        <button disabled={incomplete} onClick={download}>
          Внутренний Excel · вся сделка
        </button>
      </div>
      <p>
        Только сохранённые условия актуальных карт. Категория и отдел предложены автоматически, пока их не изменили.
        Исполнение не заменяет сверку с заводом или согласование.
      </p>
      {incomplete && (
        <p className="bhmsg">
          Есть отсутствующие или устаревшие карты. Они не включены в список. Для выгрузки обновите их.
        </p>
      )}
      {blocked && <p className="bhmsg">Для изменения обязательств завершите разбор черновиков.</p>}
      <fieldset disabled={dirty || preview}>
        <div className="bhline">
          <input
            type="search"
            aria-label="Поиск обязательств"
            placeholder="Условие, источник, исполнитель"
            value={term}
            onChange={(e) => {
              reset();
              search(e.target.value);
            }}
          />
          <select
            aria-label="Фильтр категорий"
            value={topic}
            onChange={(e) => {
              reset();
              category(e.target.value);
            }}
          >
            <option value="">Все категории</option>
            {options(catalog.categories)}
          </select>
          <select
            aria-label="Фильтр отделов"
            value={team}
            onChange={(e) => {
              reset();
              department(e.target.value);
            }}
          >
            <option value="">Все отделы</option>
            {options(teams)}
          </select>
          <select
            aria-label="Фильтр исполнения"
            value={stage}
            onChange={(e) => {
              reset();
              status(e.target.value);
            }}
          >
            <option value="">Все статусы</option>
            {options(catalog.stages)}
          </select>
          <select
            aria-label="Фильтр машин"
            value={pid}
            onChange={(e) => {
              reset();
              machine(e.target.value);
            }}
          >
            <option value="">Все машины</option>
            {positions.map((p, i) => (
              <option key={p.id} value={p.id}>
                {i + 1} · {p.model}
              </option>
            ))}
          </select>
          <button
            onClick={() => {
              reset();
              machine("");
              search("");
              category("");
              department("");
              status("");
              filter("all");
            }}
          >
            Сбросить
          </button>
        </div>
        <div className="bhline">
          {(Object.keys(filters) as (keyof typeof filters)[]).map((key) => (
            <button
              key={key}
              aria-pressed={key === mode}
              onClick={() => {
                reset();
                filter(key);
              }}
            >
              {filters[key]} · {sets[key].length}
            </button>
          ))}
        </div>
      </fieldset>
      {canEdit && !!visible.length && !preview && (
        <div className="bhline">
          {editable && !marked.length && !!routable.length && <button className="bhmain" onClick={() => {
            pick(routable.slice(0, 500).map((x) => x.id));
            route(true);
          }}>Распределить по отделам · {Math.min(500, routable.length)}</button>}
          <button disabled={dirty} onClick={() => pick([...new Set([...selected, ...visible.map((x) => x.id)])])}>
            Выбрать страницу
          </button>
          {results.length > 10 && results.length <= 500 && <button disabled={dirty} onClick={() => pick(results.map((x) => x.id))}>Выбрать все по фильтру · {results.length}</button>}
          <span>Выбрано: {marked.length}</span>
          {!!marked.length && <button onClick={clear}>Снять выбор и правки</button>}
        </div>
      )}
      {canEdit && !!marked.length && (
        <div className="bhsection">
          <b>
            {preview ? "Проверка изменений" : "Изменить выбранные"} · {marked.length}
          </b>
          {auto && <>
            <p>Только однозначные строки без исполнителя и срока. Остальные останутся без изменений: {results.length - marked.length}.</p>
            {Object.entries(routing).map(([name, uid]) => {
              const count = marked.filter(({o}) => o.team === name).length;
              return count ? <p key={name}>{name} · {catalog.people[uid]} · строк: {count}</p> : null;
            })}
          </>}
          {auto && !preview ? <div className="bhline">
            <label>Общий срок (МСК)<input type="date" value={patch.due || ""} onChange={(e) => edit("due", e.target.value)} /></label>
            <button className="bhmain" disabled={missingDate} onClick={() => review(true)}>Проверить изменения</button>
          </div> : !preview ? (
            <>
              <p>
                {editable ? "Выберите сотрудника и срок. Все его открытые строки по сделке соберутся в одну задачу в CRM. Письмо не отправляется." : "Можно изменить статус и комментарий своих обязательств. Решения по отклонениям не изменятся."}
              </p>
              <div className="bhgrid">
                {editable && <><label>
                  Категория
                  <select
                    aria-label="Категория"
                    value={patch.category || ""}
                    onChange={(e) => edit("category", e.target.value)}
                  >
                    <option value="">Не менять</option>
                    {options(catalog.categories)}
                  </select>
                </label>
                <label>
                  Отдел
                  <select aria-label="Отдел" value={patch.team || ""} onChange={(e) => edit("team", e.target.value)}>
                    <option value="">По категории или назначению</option>
                    {options(teams)}
                  </select>
                </label></>}
                <label>
                  Исполнение
                  <select
                    aria-label="Исполнение"
                    value={patch.stage || ""}
                    onChange={(e) => edit("stage", e.target.value)}
                  >
                    <option value="">Не менять</option>
                    {options(catalog.stages)}
                  </select>
                </label>
                {editable && <><label>
                  Исполнитель
                  <select aria-label="Исполнитель" value={patch.assignee_id ?? "same"} onChange={(e) => edit("assignee_id", e.target.value)}>
                    <option value="same">Не менять</option>
                    {options(catalog.people)}
                    <option value="">Снять назначение</option>
                  </select>
                </label>
                <label>
                  Срок (МСК)
                  <input type="date" value={patch.due || ""} onChange={(e) => edit("due", e.target.value)} />
                </label></>}
                <label>
                  Комментарий
                  <input
                    maxLength={1000}
                    placeholder="Не менять"
                    value={patch.note || ""}
                    onChange={(e) => edit("note", e.target.value)}
                  />
                </label>
              </div>
              <div className="bhline">
                {[
                  ["assignee_id", "исполнителя"],
                  ["due", "срок"],
                  ["note", "комментарий"],
                ].filter(([k]) => editable || k === "note").map(([k, label]) => (
                  <button key={k} aria-pressed={patch[k] === ""} onClick={() => edit(k, "")}>
                    Очистить {label}
                  </button>
                ))}
                {editable && lead && catalog.people[lead] && patch.assignee_id !== lead &&
                  <button onClick={() => edit("assignee_id", lead)}>Назначить по отделу: {catalog.people[lead]}</button>}
                {missingDate && <span role="status">Укажите срок для всех назначенных строк.</span>}
                <button className="bhmain" disabled={!dirty || missingDate || marked.length > 500} onClick={() => review(true)}>
                  Проверить изменения
                </button>
              </div>
            </>
          ) : (
            <>
              {Object.entries(patch).map(([k, v]) => (
                <p key={k}>
                  {
                    {
                      category: "Категория",
                      team: "Отдел",
                      stage: "Исполнение",
                      assignee_id: "Исполнитель",
                      due: "Срок",
                      note: "Комментарий",
                    }[k]
                  }
                  :{" "}
                  {(k === "category" ? catalog.categories[v] : k === "stage" ? catalog.stages[v] : k === "assignee_id" ? catalog.people[v] : v.trim()) ||
                    "Очистить"}
                </p>
              ))}
              <div className="bhchoices">
                {marked.map(({ model, r, id, o }) => (
                  <p key={id}>
                    {auto && <b>{catalog.people[routing[o.team]]} · </b>}{model} · {r.name}: {r.requirement} · сейчас: {catalog.categories[o.category]}, {o.team},{" "}
                    {o.assignee || "без исполнителя"}, {o.due || "без срока"}, {catalog.stages[o.stage]} {o.note}
                  </p>
                ))}
              </div>
              <div className="bhline">
                <button onClick={() => review(false)}>Назад к правкам</button>
                <button className="bhmain" onClick={save}>
                  Сохранить обязательства · {marked.length}
                </button>
              </div>
            </>
          )}
        </div>
      )}
      {!preview &&
        visible.map(({ p, r, o, id, model }) => (
          <article key={id} className="bhobligation">
            <div>
              <small>
                {model} · {r.section}
              </small>
              <label>
                {canEdit && (
                  <input
                    type="checkbox"
                    aria-label={"Выбрать: " + r.name}
                    disabled={dirty}
                    checked={selected.includes(id)}
                    onChange={() => pick(selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id])}
                  />
                )}{" "}
                <b>{r.name}</b>
              </label>
              <div>{r.requirement}</div>
              {r.unit && <small>Единица карты: {r.unit}</small>}
              <details>
                <summary>Источник и последняя правка</summary>
                <p>
                  {[r.source?.file, r.source?.sheet, r.source?.page].filter(Boolean).join(" · ") || "Карта позиции"} ·
                  версия {p.revision}
                </p>
                {r.source?.position && (
                  <p>
                    Перенос: {positions.find((x) => x.id === r.source?.position)?.model || "исходная машина"} · версия{" "}
                    {r.source.revision}
                  </p>
                )}
                <p>{r.source?.quote || r.original || "Цитата не сохранена"}</p>
                <p>
                  Подсказка: {catalog.categories[o.suggested]} · {o.reason || "нет однозначного признака"}
                </p>
                {o.by && (
                  <p>
                    {o.by} · {new Date(o.at).toLocaleString("ru-RU", { timeZone: "Europe/Moscow" })} МСК
                  </p>
                )}
              </details>
            </div>
            <div>
              <b>{catalog.categories[o.category]}</b>
              {o.review && <small>Проверить категорию</small>}
              <div>
                {o.assignedTeam ? "Назначено: " : "Предложено: "}
                {o.team} · {o.assignee || "Без исполнителя"}
                {o.assignee && !o.assignee_id && <small>Текстовая отметка, без задачи</small>}
                {o.assignee_id && editable && !catalog.people[o.assignee_id] && <strong>Нужно переназначить</strong>}
              </div>
              <div>
                {catalog.stages[o.stage]} · {o.due || "Без срока"} {o.late && <strong>Просрочено</strong>}
              </div>
              {o.note && <div>{o.note}</div>}
            </div>
            <div>
              <b className={r.state === "diff" ? "bhdiff" : ""}>
                {r.internal
                  ? "Внутри БХ"
                  : r.blocked
                    ? "Блокировка"
                    : r.state === "diff"
                      ? "Отклонение · " + r.label
                      : "Завод · " + r.label}
              </b>
              {!r.internal && (
                <small>
                  КП: {r.offer ? "готово" : "нет"} · Договор: {r.contract ? "готово" : "нет"}
                </small>
              )}
              <button disabled={dirty} onClick={() => inspect(p, r.key)}>
                Открыть в карте
              </button>
            </div>
          </article>
        ))}
      {!results.length && <p>Нет условий по этому фильтру.</p>}
      {!preview && last > 0 && (
        <div className="bhline">
          <button disabled={!current || dirty} onClick={() => turn(current - 1)}>
            Назад
          </button>
          Страница {current + 1} из {last + 1}
          <button disabled={current === last || dirty} onClick={() => turn(current + 1)}>
            Далее
          </button>
        </div>
      )}
    </section>
  );
}
