import { useState } from "react";
import type { Overview, Position } from "./TechnicalFlow";
import type { Finding } from "./TechQuality";

const labels = {
  clarify: "Уточнить у завода",
  diff: "Отклонение",
  review: "Проверить",
  missing: "Нет значения",
  similar: "Совпадает по записи",
  fact: "Без заданного предела",
  empty: "Не заполнено",
  internal: "Внутри БХ",
};
export type SourceRow = {
  category?: string;
  evidence?: string;
  question?: import("./DealQuestions").Question;
  quality?: Finding[];
  no: number;
  section: string;
  name: string;
  unit: string;
  requirement: string;
  value: string;
  source: string;
  origin: string;
  state: keyof typeof labels;
  reason?: string;
};
const origin: Record<string, string> = {
  manual: "Ручной ввод",
  client_import: "Импорт ТЗ",
  factory_answer: "Прежний ответ",
  catalog: "Каталог",
  rfq: "Опросник",
};
const clean = (x: string) => x.toLowerCase().replace(/ё/g, "е");

export default function SourceReview({
  initialNo,
  desk,
  positions,
  prepare,
  align,
  blocked,
  mixed,
}: {
  desk: Overview;
  initialNo?: number;
  positions: Position[];
  prepare: (p: Position) => void;
  align: (p: Position) => void;
  blocked: boolean;
  mixed: boolean;
}) {
  const [query, search] = useState(initialNo===undefined?"":"№"+initialNo);
  const [state, filter] = useState("");
  const [category, group] = useState("");
  const [fold, collapse] = useState(false);
  const [page, turn] = useState(0);
  const rows = positions.flatMap((p) =>
    (p.preliminary || []).map((r) => ({ p, r, n: desk.positions.indexOf(p) + 1 })),
  );
  const count = (s: string) => rows.filter(({ r }) => r.state === s).length;
  const needle = clean(query.trim());
  const filtered = rows.filter(
    ({ p, r }) =>
      (!state || r.state === state) && (!category || r.category===category) &&
      (/^№\s*\d+$/.test(needle) ? r.no===Number(needle.slice(1)) : !needle ||
        clean(
          [r.no, p.model, r.name, r.section, r.unit, r.requirement, r.value, r.source, r.reason].join(" "),
        ).includes(needle)),
  );
  const batches = new Map<string, typeof rows>();
  const keyOf = (r:SourceRow) => JSON.stringify([r.state,r.category,r.section,r.name,r.unit,r.requirement,r.value,r.reason,r.origin]);
  for(const item of filtered) {
    const key=keyOf(item.r);
    const list=batches.get(key);
    if(list) list.push(item); else batches.set(key,[item]);
  }
  const visible=fold ? [...batches.values()].map(g=>g[0]) : filtered;
  const size = 25,
    last = Math.max(0, Math.ceil(visible.length / size) - 1),
    current = Math.min(last, page);
  const multi = desk.positions.length > 1;
  const body = (
    <>
      <div className="bhline">
        <b>Требований заводу: {rows.filter(({ r }) => !!r.requirement && r.state!=="internal").length}</b>
        <span>Внутри БХ: {rows.filter(({r})=>!!r.requirement && r.state==="internal").length}</span>
        <span>Значений из таблицы: {rows.filter(({ r }) => !!r.value).length}</span>
        <span>Без записи в сделку</span>
      </div>
      <p>
        Сравниваем ТЗ с прежней таблицей. Это не подтверждение завода. Строки не попадают в КП или договор из
        этого просмотра.
      </p>
      {desk.restriction && <p>{desk.restriction}</p>}
      {count("review")>0 && <div className="bhline">
        <b>Сначала проверьте спорные строки</b>
        <button className="bhmain" onClick={()=>{search("");filter("review");group("");turn(0);collapse(true)}}>
          Разобрать по группам · {count("review")}
        </button>
        <small>Группировка только для чтения. Завод подтверждает каждую строку отдельно.</small>
      </div>}
      {positions.map((p) => (
        <div className="bhorigin" key={p.id}>
          <div>
            <b>
              {multi && "№ " + (desk.positions.indexOf(p) + 1) + " · "}
              {p.model} × {p.qty}
            </b>
            <small>
              {p.stale ? "Исходные данные изменились. Прежняя карта осталась в истории. " : ""}
              {p.intake?.count || 0} требований всего, включая внутренние
              {p.intake?.profile && " · " + desk.profiles[p.intake.profile]}
              {desk.factories.find((f) => f.id === p.factory)?.name &&
                " · " + desk.factories.find((f) => f.id === p.factory)?.name}
            </small>
            {p.intake?.draft && <AutoDraft position={p}/>}
          </div>
          {desk.editable && (
            <div className="bhline">
              {p.align && desk.director && (
                <button
                  disabled={blocked}
                  title={blocked ? "Завершите текущий разбор" : undefined}
                  onClick={() => align(p)}
                >
                  Связать с расчётом без сброса ответов
                </button>
              )}
              <button className="bhmain" onClick={() => prepare(p)}>
                {p.stale ? "Проверить редакцию" : p.factory ? "Подготовить запрос" : "Выбрать завод"}
              </button>
            </div>
          )}
        </div>
      ))}
      {desk.editable && (
        <small>
          Для ответов завода и выпуска документов откройте настройку запроса, проверьте исполнение и адресата,
          затем откройте «Предпросмотр карты» → «Было → Стало». Сохранение только после проверки. Письмо не
          отправляется.
        </small>
      )}
      {rows.length === 0 ? (
        <p>В таблице пока нет строк. Откройте «Запрос клиента» и проверьте состав позиций и ТЗ.</p>
      ) : (
        <>
          <div className="bhline">
            <input
              type="search"
              placeholder="№, параметр или значение"
              aria-label="Поиск по исходным строкам"
              autoFocus={initialNo!==undefined}
              value={query}
              onChange={(e) => {
                search(e.target.value);
                turn(0);
              }}
            />
            {["", ...Object.keys(labels)].map((k) =>
              !k || count(k) > 0 ? (
                <button
                  key={k}
                  aria-pressed={state === k}
                  onClick={() => {
                    filter(k);
                    group("");
                    turn(0);
                  }}
                >
                  {k ? labels[k as keyof typeof labels] : "Все"} ·{" "}
                  <span className={k === "diff" && state !== k ? "bhdiff" : ""}>
                    {k ? count(k) : rows.length}
                  </span>
                </button>
              ) : null,
            )}
          </div>
          {rows.some(({r})=>r.category) && <div className="bhline">
            <label>Причина проверки <select value={category} onChange={e=>{group(e.target.value);filter("");turn(0)}}>
              <option value="">Все причины</option>
              {[...new Set(rows.map(({r})=>r.category).filter(Boolean))].map(c=><option key={c} value={c}>{c} · {rows.filter(({r})=>r.category===c).length}</option>)}
            </select></label>
            {category && <small>Поиск применяется внутри выбранной причины</small>}
          </div>}
          {(fold || filtered.length>batches.size) && <label>
            <input type="checkbox" checked={fold} onChange={e=>{collapse(e.target.checked);turn(0)}}/>
            Свернуть повторы · {filtered.length} строк в {batches.size} группах
          </label>}
          <div className="bhline" aria-live="polite">
            <b>
              {visible.length
                ? (fold?"Группы ":"Строки ") +
                  (current * size + 1) +
                  "–" +
                  Math.min((current + 1) * size, visible.length) +
                  " из " +
                  visible.length
                : "Совпадений нет"}
            </b>
            {current > 0 && <button onClick={() => turn(current - 1)}>Назад</button>}
            {current < last && <button onClick={() => turn(current + 1)}>Далее</button>}
            {(query || state || category || fold) && (
              <button
                onClick={() => {
                  search("");
                  collapse(false);
                  group("");
                  filter("");
                  turn(0);
                }}
              >
                Сбросить фильтры
              </button>
            )}
          </div>
          <div className="bhraw head">
            <b>Параметр</b>
            <b>Требование клиента</b>
            <b>Значение в таблице</b>
            <b>Предварительно</b>
          </div>
          {visible.slice(current * size, (current + 1) * size).map(({ p, r, n }, i) => (
            <article key={p.id + ":" + i} className="bhraw">
              <div>
                <small>
                  {multi && "Позиция " + n + " · "}
                  {r.section}
                </small>
                <b>
                  № {r.no} · {r.name}
                </b>{" "}
                {r.unit}
                {fold && (batches.get(keyOf(r))?.length||0)>1 && <details>
                  <summary>Все источники · {batches.get(keyOf(r))?.length}</summary>
                  {batches.get(keyOf(r))?.map((item,index)=><p key={index}>
                    Позиция {item.n} · {item.p.model} · № {item.r.no} · {item.r.source||"Прежняя таблица"}
                  </p>)}
                </details>}
              </div>
              <div>
                <small className="mobileLabel">Требование клиента</small>
                {r.requirement || "Не задано"}
                {r.source && <small>{r.source}</small>}
              </div>
              <div>
                <small className="mobileLabel">Значение в таблице</small>
                {r.value || "Нет значения"}
                {r.value && <small>{origin[r.origin] || "Прежняя таблица"}</small>}
              </div>
              <div>
                <b className={r.state === "diff" ? "bhdiff" : ""}>{labels[r.state]}</b>
                {r.category && <small>{r.category}</small>}
                {r.evidence && <small>{r.evidence}</small>}
                {r.reason && <small>{r.reason}</small>}
              </div>
            </article>
          ))}
        </>
      )}
    </>
  );
  return mixed ? (
    <details className="bhsource">
      <summary>Предварительная сверка · без актуальной карты: {positions.length}</summary>
      {body}
    </details>
  ) : (
    <section className="bhsource">
      <h3>Предварительная сверка</h3>
      {body}
    </section>
  );
}

function AutoDraft({position:p}:{position:Position}){
  const [open,show]=useState(false);
  const draft=p.intake?.draft;
  if(!draft)return null;
  return <details onToggle={e=>show(e.currentTarget.open)}>
    <summary>Черновик карты · Было → Стало</summary>
    {open && <>
      <p>Было: {draft.source} исходных строк, значений в таблице: {draft.hints}. Подтверждения не переносятся.</p>
      {!p.intake?.profile?<><p>Исполнение неоднозначно. Выберите профиль в настройке запроса. Система не подставляет тип привода по догадке.</p>
        <details><summary>Основа без профиля · {draft.external} строк</summary>
          {draft.fields.map((r,i)=><p key={i}>{r.section} · {r.name} {r.unit} · {r.requirement||"Запросить значение"}</p>)}
        </details></>:<>
        <p>Стало до объединения: из позиции {draft.external}, базовых полей профиля {draft.parameters}, вне запроса {draft.excluded.length}.</p>
        {draft.conditions?.map(c=><p key={c.label}><b>{c.label}: {c.values.join(" / ")}</b> → {c.question}{c.values.length>1 && " · уточните участок"}</p>)}
        <details><summary>Состав до проверки изготовителя</summary>
          {draft.fields.map((r,i)=><p key={i}>{r.section} · {r.name} {r.unit} · {r.requirement||"Запросить значение"}</p>)}
        </details>
        {draft.excluded.map((x,i)=><p key={i}>{x.name}: {x.reason}</p>)}
      </>}
      {p.stale && <p>При пересборке только в истории останутся ответы: {draft.priorAnswers}, решения: {draft.priorDecisions}.</p>}
      <small>Без записи. Итоговый состав с реквизитами и дополнительными полями проверьте в «Предпросмотре карты».</small>
    </>}
  </details>
}
