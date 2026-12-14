import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { can, type Me } from "../types";
import { api } from "../api";
import { dayLabel, type DispatchEntry } from "../components/DispatchLog";
import "./technical-control.css";
import TechnicalFollowup from "./TechnicalFollowup";

type Item = {
  id: string;
  number: string;
  client: string;
  manager: string;
  stage: string;
  kp: string | null;
  time: string;
  late: boolean;
  soon: boolean;
  model: string;
  pid: string;
  index: number;
  qty: number;
  target: string;
  card: "stale" | "missing" | "active";
  dispatch: DispatchEntry | null;
  prepared: boolean;
  replyLate: boolean;
  changed: boolean;
  site: boolean;
  lines: number;
  confirmed: number;
  offer: number;
  contract: number;
  mine: number;
  factory: number;
  approval: number;
  options: number;
  overdue: number;
  deviations: number;
  compared: number;
  review: number;
  causes:Record<string,number>;
  released?: string;
};
type Board = { at: string; items: Item[] };
const tabs = ["Портфель", "Сроки", "Заводы", "Решения и документы","Исполнение","Динамика"];
const waiting = (r: Item) => r.dispatch?.action === "sent";
const urgent = (r: Item) => r.late || r.replyLate || !!r.overdue;
const target = (r: Item) => r.dispatch?.factory || r.target;
const managerAction = (r: Item) =>
  r.changed
    ? "Сверить адресата и редакцию"
    : r.site
      ? "Подтвердить площадку"
      : r.replyLate
        ? "Запросить ответ"
        : r.overdue
          ? "Проверить обязательства"
          : r.card === "stale"
            ? "Обновить карту"
            : !r.pid
              ? "Добавить позиции"
              : r.approval
                ? "Рассмотреть отклонения"
                : r.mine
                  ? "Разобрать вопросы"
                  : r.card === "missing"
                    ? "Собрать карту"
                    : r.factory
                      ? waiting(r)
                        ? "Ждём ответ"
                        : "Проверить запрос"
                      : r.contract < r.lines
                        ? "Сверить условия договора"
                        : "Проверить комплект";
const filters: [string, (r: Item) => boolean][] = [
  ["Все позиции", () => true],
  ["Нарушен срок", urgent],
  ["КП в течение 2 дней", (r) => r.soon],
  ["Ждём ответ", waiting],
  ["Решение КД / ЗГД", (r) => !!r.approval || r.site],
  ["Нет актуальной карты", (r) => r.card !== "active"],
  ["Опции без допуска", (r) => !!r.options],
  ["Только КП", (r) => r.offer > r.contract],
  ["Отклонения", (r) => !!r.deviations],
  ["Ответ просрочен", (r) => r.replyLate],
  ["Нет отметки отправки", (r) => !r.dispatch && r.card === "active"],
  ["Просроченные обязательства", (r) => !!r.overdue],
  ["Площадки на проверке ЗГД", (r) => r.site],
];
const unique = (a: string[]) =>
  Array.from(new Set(a)).sort((x, y) => x.localeCompare(y, "ru"));
const link = (r: Item) =>
  "/deals/" + r.id + "?tab=technique" + (r.pid ? "&machine=" + r.pid : "");
function meter(n: number, total: number) {
  return total ? (
    <div className="tcMeter">
      <progress value={n} max={total} />
      <span>
        {n} / {total}
      </span>
    </div>
  ) : (
    "Нет данных"
  );
}
function dispatch(r: Item) {
  const e = r.dispatch;
  if (!e)
    return r.prepared
      ? "Была подготовка · отправка не отмечена"
      : "Нет отметки";
  if (e.action === "cancel") return "Ожидание отменено";
  if (e.action === "received") return "Получен " + dayLabel(e.end);
  return (r.replyLate ? "Срок прошёл · " : "До ") + dayLabel(e.due);
}
export default function TechnicalControl({ me }: { me: Me }) {
  const [params, change] = useSearchParams();
  const [data, set] = useState<Board>(),
    [error, fail] = useState(""),
    [version, refresh] = useState(0);
  const [busy, wait] = useState(true);
  const extra=["4","5"].includes(params.get("tab")||"");
  const allowed =
    can(me, "tech_params") &&
    me.roles.some((r) => ["cd", "gd"].includes(r.code));
  useEffect(() => {
    if (!allowed || extra) return;
    let active = true;
    wait(true);
    fail("");
    api
      .get<Board>("/api/technical-control")
      .then((d) => {
        if (active) set(d);
      })
      .catch((e) => {
        if (active) {
          fail(e.message);
          set(undefined);
        }
      })
      .finally(() => {
        if (active) wait(false);
      });
    return () => {
      active = false;
    };
  }, [allowed, version, extra]);
  if (!allowed)
    return <p>Панели доступны КД и ЗГД с правом просмотра техники.</p>;
  const get = (key: string) => params.get(key) || "";
  const tab = /^[0-5]$/.test(get("tab")) ? Number(get("tab")) : 0;
  const f = filters[Number(get("f"))] ? Number(get("f")) : 0;
  const manager = get("owner"),
    plant = get("plant"),
    q = get("q").trim().toLowerCase();
  function patch(values: Record<string, string>) {
    const next = new URLSearchParams(params);
    next.delete("page");
    Object.entries(values).forEach(([k, v]) =>
      v ? next.set(k, v) : next.delete(k),
    );
    change(next, { replace: true });
  }
  const all = data?.items || [];
  const base = all.filter(
    (r) =>
      (!manager || r.manager === manager) &&
      (!plant || target(r) === plant) &&
      [r.client, r.model, r.number, r.manager, r.target, target(r), r.stage]
        .join(" ")
        .toLowerCase()
        .includes(q),
  );
  const cause=get("cause");
  const subset=base.filter(filters[f][1]);
  const pool = subset.filter(r=>!cause||!!r.causes?.[cause]);
  const reasons=new Map<string,number>();
  for(const row of subset)for(const [key,n] of Object.entries(row.causes||{}))reasons.set(key,(reasons.get(key)||0)+n);
  const models = pool.filter((r) => r.pid);
  const sum = (
    key:
      | "mine"
      | "lines"
      | "factory"
      | "approval"
      | "overdue"
      | "options"
      | "deviations"
      | "confirmed"
      | "offer"
      | "contract"
      | "review"
      | "compared",
  ) => pool.reduce((n, r) => n + r[key], 0);
  const deals = (list: Item[]) => new Set(list.map((r) => r.id)).size;
  const groups = new Map<string, Item[]>();
  for (const r of models) {
    const k = tab === 2 ? target(r) : r.manager;
    const a = groups.get(k) || [];
    a.push(r);
    groups.set(k, a);
  }
  const rank = (r: Item) =>
    urgent(r) ? 0 : r.soon ? 1 : r.approval || r.site ? 2 : r.changed ? 3 : 4;
  const rows = [...pool].sort(
    (a, b) =>
      rank(a) - rank(b) || (a.kp || "9999").localeCompare(b.kp || "9999"),
  );
  const pages = Math.max(1, Math.ceil(rows.length / 20));
  const page = Math.min(
    pages,
    Math.max(1, Math.floor(Number(get("page"))) || 1),
  );
  const criteria = [0, 1, 2, 3, 4, 5];
  const stats =
    tab === 0
      ? [
          ["Вопросы менеджеру", sum("mine")],
          ["Ждут подтверждения", sum("factory")],
          ["Согласование", sum("approval")],
        ]
      : tab === 1
        ? [
            ["КП просрочено · сделок", deals(pool.filter((r) => r.late))],
            [
              "Ответ просрочен · позиций",
              pool.filter((r) => r.replyLate).length,
            ],
            ["Обязательства просрочены", sum("overdue")],
          ]
        : tab === 2
          ? [
              ["Отмечена отправка · ждём", models.filter(waiting).length],
              [
                "Ответ получен",
                models.filter((r) => r.dispatch?.action === "received").length,
              ],
              ["Нет отметки", models.filter((r) => !r.dispatch).length],
            ]
          : [
              ["Отклонения", sum("deviations")],
              ["Только КП · строк", sum("offer") - sum("contract")],
              ["Дооснащение без допуска", sum("options")],
            ];
  return (
    <div className="tcBoard">
      <header>
        <div>
          <Link to="/deals">Сделки</Link>
          <h1>Контроль техники</h1>
        </div>
        <div>
          {!extra && data && (
            <small>
              На{" "}
              {new Date(data.at).toLocaleString("ru-RU", {
                timeZone: "Europe/Moscow",
              })}{" "}
              МСК
            </small>
          )}
          <button disabled={!extra && busy} onClick={() => refresh(version + 1)}>
            {!extra && busy ? "Обновляем…" : "Обновить"}
          </button>
        </div>
      </header>
      <nav aria-label="Панели техники">
        {tabs.map((t, i) => (
          <button
            key={t}
            aria-pressed={i === tab}
            onClick={() => patch({ tab: String(i),cause:"" })}
          >
            {t}
          </button>
        ))}
      </nav>
      {extra && <TechnicalFollowup trends={tab===5} version={version}/>}
      {!extra && error && <p role="alert">{error}</p>}
      {!extra && busy && (
        <p role="status">Сверяем действующие карты, сроки и журнал запросов…</p>
      )}
      {!extra && data && (
        <>
          <div className="tcFilters">
            <input
              type="search"
              aria-label="Поиск по сделкам"
              value={get("q")}
              placeholder="Клиент, модель или № сделки"
              onChange={(e) => patch({ q: e.target.value })}
            />
            <select
              aria-label="Менеджер"
              value={manager}
              onChange={(e) => patch({ owner: e.target.value })}
            >
              <option value="">Все менеджеры</option>
              {unique(all.map((r) => r.manager)).map((m) => (
                <option key={m}>{m}</option>
              ))}
            </select>
            <select
              aria-label="Завод"
              value={plant}
              onChange={(e) => patch({ plant: e.target.value })}
            >
              <option value="">Все адресаты</option>
              {unique(all.map(target)).map((m) => (
                <option key={m}>{m}</option>
              ))}
            </select>
            <select
              aria-label="Показатель"
              value={f}
              onChange={(e) => patch({ f: e.target.value })}
            >
              {filters.map(([label], i) => (
                <option key={label} value={i}>
                  {label}
                </option>
              ))}
            </select>
            <button
              onClick={() => change({ tab: String(tab) }, { replace: true })}
            >
              Сбросить
            </button>
          </div>
          <div className="tcKPIs">
            {criteria.map((i) => (
              <button
                key={i}
                aria-pressed={i === f}
                onClick={() => patch({ f: i === f ? "" : String(i) })}
              >
                {i === 0 ? "Сделки" : filters[i][0]}
                <strong>{deals(base.filter(filters[i][1]))}</strong>
              </button>
            ))}
          </div>
          <small>
            Счётчики показывают сделки до отбора по показателю. Сроки по Москве.
            Без архива, закрытых сделок и исполнения.
          </small>
          <section className="tcSummary">
            <div>
              <b>
                {deals(pool)} сделок · {models.length} позиций
              </b>
              <small>В выбранной группе</small>
            </div>
            {stats.map(([name, n]) => (
              <div key={name}>
                <b>{n}</b>
                <small>{name}</small>
              </div>
            ))}
          </section>
          {tab === 0 && (
            <p>
              Сопоставлено числовых и текстовых условий: {sum("compared")} ·
              требуют проверки: {sum("review")} · площадок на проверке:{" "}
              {models.filter((r) => r.site).length}. Совпадение не означает
              подтверждение завода.
            </p>
          )}
          {tab===0 && (!!reasons.size||cause) && <details open={!!cause}><summary>Причины проверки и уточнения по прежним таблицам</summary>
            <small>Количество строк по причинам. Выбор показывает позиции целиком, включая остальные вопросы.</small>
            <div className="tcGroups">
              {Array.from(reasons).sort((a,b)=>b[1]-a[1]).map(([c,n])=><button key={c} aria-pressed={c===cause} onClick={()=>patch({cause:c===cause?"":c})}>{c} · {n}</button>)}
              {cause&&<button onClick={()=>patch({cause:""})}>Снять отбор: {cause}</button>}
            </div></details>}
          {tab === 2 && (
            <p>
              Основной адресат последнего отмеченного запроса либо адресат
              карты. Время ответа рассчитано в календарных днях по последним
              завершённым отметкам на позициях.
            </p>
          )}
          {tab === 3 && (
            <p>
              Допуск указан по строкам действующих карт. История выпуска не
              подтверждает актуальность комплекта. Итоговая проверка в
              «Документах».
            </p>
          )}
          {(tab === 2 || tab === 0) && groups.size > 0 && (
            <details open={tab === 2} key={tab}>
              <summary>
                {tab === 2 ? "Адресаты запросов" : "Нагрузка менеджеров"} ·{" "}
                {groups.size}
              </summary>
              <div className="tcGroups">
                {[...groups]
                  .sort((a, b) => b[1].length - a[1].length)
                  .map(([name, rs]) => {
                    const spans = rs.flatMap((r) =>
                      r.dispatch?.action === "received" && r.dispatch.end
                        ? [
                            (Date.parse(r.dispatch.end) -
                              Date.parse(r.dispatch.sent)) /
                              86400000,
                          ]
                        : [],
                    );
                    return (
                      <button
                        key={name}
                        onClick={() =>
                          patch(tab === 2 ? { plant: name } : { owner: name })
                        }
                      >
                        <b>{name}</b>
                        <small>
                          {deals(rs)} сделок · {rs.length} позиций
                        </small>
                        {tab === 2 ? (
                          <>
                            <span>
                              Ждём {rs.filter(waiting).length} · просрочено{" "}
                              {rs.filter((r) => r.replyLate).length}
                            </span>
                            <small>
                              {spans.length
                                ? "В среднем " +
                                  (
                                    spans.reduce((a, b) => a + b, 0) /
                                    spans.length
                                  ).toFixed(1) +
                                  " дн. · ответов " +
                                  spans.length
                                : "Нет дат ответа"}
                            </small>
                          </>
                        ) : (
                          <span>
                            Вопросов {rs.reduce((n, r) => n + r.mine, 0)} ·
                            нарушен срок по {deals(rs.filter(urgent))} сделкам
                          </span>
                        )}
                      </button>
                    );
                  })}
              </div>
            </details>
          )}
          <section className="tcList">
            <header>
              <h2>
                {
                  [
                    "Работа по позициям",
                    "Календарь обязательств",
                    "Запросы и ответы",
                    "Проверка перед выпуском",
                  ][tab]
                }
              </h2>
              <div>
                <button
                  disabled={page <= 1}
                  onClick={() => patch({ page: String(page - 1) })}
                >
                  Назад
                </button>{" "}
                {page} / {pages}{" "}
                <button
                  disabled={page >= pages}
                  onClick={() => patch({ page: String(page + 1) })}
                >
                  Далее
                </button>
              </div>
            </header>
            {!rows.length && (
              <p>По выбранным условиям ничего не найдено. Измените фильтры.</p>
            )}
            {rows.slice((page - 1) * 20, page * 20).map((r) => (
              <article key={r.id + r.pid}>
                <div>
                  <Link to={link(r)}>
                    {r.number} · {r.client}
                  </Link>
                  <b>
                    {r.pid
                      ? "№ " + r.index + " · " + r.model + " × " + r.qty
                      : r.model}
                  </b>
                  <small>
                    {r.manager} · {r.stage}
                  </small>
                </div>
                <div>
                  {tab === 0 ? (
                    <>
                      <b>
                        {r.card === "active"
                          ? "Актуальная карта"
                          : r.card === "stale"
                            ? "ТЗ изменилось"
                            : "Нет карты"}
                      </b>
                      <small>
                        Менеджер {r.mine} · завод {r.factory} · согласование{" "}
                        {r.approval}
                      </small>
                    </>
                  ) : tab === 1 ? (
                    <>
                      <b>
                        {r.late
                          ? "Срок КП прошёл"
                          : r.soon
                            ? "Скоро подача КП"
                            : "Срок КП"}
                      </b>
                      <span>
                        {r.kp
                          ? dayLabel(r.kp) + " " + r.time
                          : "Нет активного срока"}
                      </span>
                      <small>Просрочено обязательств: {r.overdue}</small>
                    </>
                  ) : tab === 2 ? (
                    <>
                      <b>{target(r)}</b>
                      <small>
                        Отправка:{" "}
                        {r.dispatch ? dayLabel(r.dispatch.sent) : "нет отметки"}
                      </small>
                      <span>{dispatch(r)}</span>
                    </>
                  ) : (
                    <>
                      <b className={r.deviations ? "tcDiff" : ""}>
                        Отклонений: {r.deviations}
                      </b>
                      <small>
                        Согласование {r.approval} · опции без допуска{" "}
                        {r.options}
                      </small>
                      {r.site && <span>Площадка на проверке ЗГД</span>}
                    </>
                  )}
                </div>
                <div>
                  {tab === 3 ? (
                    <>
                      {r.card === "active" ? (
                        <>
                          КП {meter(r.offer, r.lines)}Договор{" "}
                          {meter(r.contract, r.lines)}
                        </>
                      ) : (
                        "Нет актуальной карты"
                      )}
                      <small>
                        Выпуск по сделке:{" "}
                        {r.released ? dayLabel(r.released) : "не отмечен"}
                      </small>
                    </>
                  ) : tab === 1 ? (
                    <>
                      <b>{target(r)}</b>
                      <span>{dispatch(r)}</span>
                    </>
                  ) : tab === 2 && r.changed ? (
                    <small>Прежний запрос. Сейчас: {r.target}</small>
                  ) : (
                    <>
                      Подтверждено заводом
                      {r.card === "active" ? (
                        meter(r.confirmed, r.lines)
                      ) : (
                        <small>Требуется карта</small>
                      )}
                    </>
                  )}
                </div>
                <div>
                  {urgent(r) && <small>Нарушен срок</small>}
                  <Link to={link(r)}>{managerAction(r)} →</Link>
                </div>
              </article>
            ))}
          </section>
        </>
      )}
    </div>
  );
}
