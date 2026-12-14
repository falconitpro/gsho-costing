import { useState } from "react";
import type { Overview, Position } from "./TechnicalFlow";
import type { Finding } from "./TechQuality";

const labels = {
  diff: "Отклонение",
  review: "Проверить",
  missing: "Нет значения",
  similar: "Совпадает по записи",
  fact: "Без заданного предела",
  empty: "Не заполнено",
  internal: "Внутри БХ",
};
export type SourceRow = {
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
  const [page, turn] = useState(0);
  const rows = positions.flatMap((p) =>
    (p.preliminary || []).map((r) => ({ p, r, n: desk.positions.indexOf(p) + 1 })),
  );
  const count = (s: string) => rows.filter(({ r }) => r.state === s).length;
  const needle = clean(query.trim());
  const visible = rows.filter(
    ({ p, r }) =>
      (!state || r.state === state) &&
      (/^№\s*\d+$/.test(needle) ? r.no===Number(needle.slice(1)) : !needle ||
        clean(
          [r.no, p.model, r.name, r.section, r.unit, r.requirement, r.value, r.source, r.reason].join(" "),
        ).includes(needle)),
  );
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
          <div className="bhline" aria-live="polite">
            <b>
              {visible.length
                ? "Строки " +
                  (current * size + 1) +
                  "–" +
                  Math.min((current + 1) * size, visible.length) +
                  " из " +
                  visible.length
                : "Совпадений нет"}
            </b>
            {current > 0 && <button onClick={() => turn(current - 1)}>Назад</button>}
            {current < last && <button onClick={() => turn(current + 1)}>Далее</button>}
            {(query || state) && (
              <button
                onClick={() => {
                  search("");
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
