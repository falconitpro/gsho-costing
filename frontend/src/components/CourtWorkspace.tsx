import { useState, useEffect } from "react";
import { Link } from "react-router-dom";
import { api, fmtMoney, fmtDate } from "../api";
import { askConfirm, askPrompt } from "./Dialogs";
import "./court.css";
type D = Record<string, any>;
const root = "/api/legal/court-work/";
const link = (id: string) => "/legal?tab=courts&case=" + id;
const modes: D = {
  Доказательства: ["Наш юрист", "Юрист оппонента", "Судья", "Руководитель"],
  "Процессуальные документы": ["Подготовить документ", "Критическая проверка"],
  Финансы: ["Руководитель"],
  Исполнение: ["Бездействие пристава", "Наш юрист"],
  Банкротство: ["Компания", "Руководители", "Связанные лица"],
  Опыт: ["Уроки дела"],
};
export const sections = Object.keys(modes);
function useLoad(path: string) {
  const [data, set] = useState<D>(),
    [busy, wait] = useState(false),
    [error, fail] = useState("");
  async function reload() {
    set(await api.get<D>(path));
  }
  async function run(fn: () => Promise<unknown>) {
    if (busy) return;
    wait(true);
    fail("");
    try {
      await fn();
    } catch (e) {
      fail((e as Error).message);
    } finally {
      wait(false);
    }
  }
  useEffect(() => {
    void run(reload);
  }, [path]);
  return {
    data,
    reload,
    run,
    busy,
    msg: error ? (
      <div className="alert error" role="alert">
        {error}
      </div>
    ) : busy ? (
      <p role="status">Загрузка…</p>
    ) : null,
  };
}
function Totals({ values }: { values: D }) {
  return (
    <div className="sd-scroll">
      <table>
        <thead>
          <tr>
            {[
              "Направление",
              "Заявлено",
              "Расходы",
              "Присуждено",
              "Оплачено",
              "Остаток по актам",
              "Сверх актов",
              "Не учтено",
            ].map((x) => (
              <th key={x}>{x}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {Object.keys(values).map((k) => (
            <tr key={k}>
              <td>{k}</td>
              {[
                "claim",
                "cost",
                "award",
                "paid",
                "balance",
                "excess",
                "pending",
              ].map((n) => (
                <td key={n}>{fmtMoney(values[k][n])}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
function Answer({ a }: { a: D }) {
  return (
    <div className="sd-note">
      <b>Проект ИИ. Требуется проверка юристом.</b>
      {a.partial && <p>Текст ограничен или распознан со скана.</p>}
      <p>{a.answer}</p>
      {a.materials?.map((m: D, i: number) => (
        <div key={i}>
          {m.title} · v{m.version}
        </div>
      ))}
      {a.quotes?.length ? (
        a.quotes.map((q: D, i: number) => (
          <p key={i}>
            [{q.source}] «{q.quote}»
          </p>
        ))
      ) : (
        <p>Дословных подтверждений нет.</p>
      )}
    </div>
  );
}
export function Portfolio({ reg }: { reg: D }) {
  const { data: w, msg, run, busy } = useLoad(root + "report/portfolio");
  const [a, set] = useState<D>(),
    [filter, search] = useState("");
  if (!w) return msg;
  return (
    <>
      <h2>Сводка по доступным делам</h2>
      <div className="sd-grid">
        {Object.keys(w.stats).map((x) => (
          <div className="sd-note" key={x}>
            {x} · <b>{w.stats[x]}</b>
          </div>
        ))}
      </div>
      <button
        disabled={busy}
        className="btn ghost"
        onClick={() =>
          run(async () => {
            if (
              await askConfirm(
                "Передать ИИ только счётчики, причины и нагрузку без имён, сумм и материалов дел?",
              )
            )
              set(
                await api.post<D>(root + "portfolio/analysis", {
                  mode: "Недельная сводка",
                  consent: true,
                }),
              );
          })
        }
      >
        Недельный доклад ИИ
      </button>
      {msg}
      {a && <Answer a={a} />}
      <div className="sd-grid">
        {[
          ["load", "Нагрузка по открытым делам"],
          ["opponents", "Повторные оппоненты"],
          ["causes", "Причины споров"],
        ].map(([k, t]) => (
          <div key={k}>
            <h3>{t}</h3>
            {Object.keys(w[k]).map((x) => (
              <div key={x}>
                {k === "load"
                  ? reg.people.find((p: D) => p.id === x)?.name || "Сотрудник"
                  : x}{" "}
                · {w[k][x]}
              </div>
            ))}
            {!Object.keys(w[k]).length && "Нет данных"}
          </div>
        ))}
      </div>
      <h3>Сигналы · {w.signals.length}</h3>
      {w.signals.map((s: D, i: number) => (
        <div className="sd-line" key={i}>
          {s.id ? <Link to={link(s.id)}>{s.text}</Link> : s.text}
        </div>
      ))}
      <h3>Результаты за всё время, без связанных дел</h3>
      <Totals values={w.figures} />
      <h3>База опыта</h3>
      <input
        type="search"
        placeholder="Причина, вывод или предложение"
        value={filter}
        onChange={(e) => search(e.target.value)}
      />
      {w.lessons
        .filter((l: D) =>
          Object.values(l)
            .join(" ")
            .toLowerCase()
            .includes(filter.toLowerCase()),
        )
        .map((l: D, i: number) => (
          <div className="sd-line" key={i}>
            <Link to={link(l.id)}>
              {l.cause} · {l.title}
            </Link>
            <p>{l.outcome}</p>Предложение: {l.prevent}
          </div>
        ))}
    </>
  );
}
export function CourtCalendar({ deal = "" }: { deal?: string }) {
  const { data: w, msg } = useLoad(
    root + "report/calendar?deal=" + encodeURIComponent(deal),
  );
  if (!w) return msg;
  if (!w.length) return null;
  return (
    <details className="sd card">
      <summary>
        Судебные прогнозы ФД · {w.length} ·{" "}
        {deal
          ? "по договорам сделки, вне расчёта прибыли"
          : "вне итогов календаря"}
      </summary>
      <p>
        Альтернативные сценарии, не суммируются. Сумма с учётом вероятностей, до
        расходов.
      </p>
      {w.map((x: D, i: number) => (
        <div className="sd-line" key={i}>
          <Link to={link(x.cid)}>
            {fmtDate(x.day)} · {x.number || "Дело"} · {x.title}
          </Link>{" "}
          · {x.direction} · {fmtMoney(x.expected, x.currency)}
        </div>
      ))}
    </details>
  );
}
function Checks({
  list,
  value = [],
  change,
}: {
  list: D[];
  value?: string[];
  change: (x: string[]) => void;
}) {
  return (
    <>
      {list.map((x) => (
        <label key={x.id}>
          <input
            type="checkbox"
            checked={value.includes(x.id)}
            onChange={(e) =>
              change(
                e.target.checked
                  ? [...value, x.id]
                  : value.filter((v) => v !== x.id),
              )
            }
          />
          {x.title} · v{x.version}
        </label>
      ))}
      {!list.length && <span className="muted">Нет доступных записей</span>}
    </>
  );
}
export function Workspace({
  section,
  item,
  reg,
  refresh,
  assign,
}: {
  section: string;
  item: D;
  reg: D;
  refresh: () => Promise<void>;
  assign?: (x: string) => void;
}) {
  const path = root + item.id;
  const { data: w, msg, reload, run, busy } = useLoad(path);
  const [draft, edit] = useState<D>(),
    [d, set] = useState<D>({}),
    [q, search] = useState(""),
    [arch, archive] = useState(false);
  const [mode, choose] = useState(modes[section][0]),
    [selected, pick] = useState<string[]>([]),
    [files, attach] = useState<string[]>([]),
    [question, ask] = useState(""),
    [a, show] = useState<D>();
  if (!w) return msg;
  const docs = (item.entries || []).filter(
    (e: D) => e.kind === "Документ" && !e.private,
  );
  const active = w.rows.filter((r: D) => r.state !== "Отменено");
  const group = w.rows.filter((r: D) => w.forms[r.kind].section === section);
  const due = d.due || (draft?.kind === "meeting" && d.day);
  const kinds = Object.keys(w.forms).filter(
    (k) => w.forms[k].section === section && (w.legal || k === "payment"),
  );
  const options = (f: D): D[] =>
    f.type === "select"
      ? f.choices.map((name: string) => ({ id: name, name }))
      : f.type === "transaction"
        ? w.transactions
        : f.type === "poa"
          ? w.powers
          : f.type === "case"
            ? reg.items
                .filter((x: D) => x.id !== item.id)
                .map((x: D) => ({ id: x.id, name: x.code + " · " + x.subject }))
            : active
                .filter((r: D) => r.kind === f.type)
                .map((r: D) => ({
                  id: r.id,
                  name: r.data.title + " · " + (r.data.amount || r.state),
                }));
  function field(f: D) {
    const k = f.key,
      t = f.type,
      v = d[k],
      change = (x: unknown) => set({ ...d, [k]: x });
    if (t === "files")
      return (
        <details key={k}>
          <summary>
            {f.label} · {v?.length || 0}
          </summary>
          <Checks list={docs} value={v} change={change} />
        </details>
      );
    if (t === "check")
      return (
        <label key={k}>
          <input
            type="checkbox"
            checked={!!v}
            onChange={(e) => change(e.target.checked)}
          />
          {f.label}
        </label>
      );
    if (t === "transaction" && !w?.finance) return null;
    if (!w?.legal && ["amount", "day", "note"].includes(k)) return null;
    const props = {
      value: v || "",
      required: f.required,
      onChange: (e: { target: { value: string } }) => change(e.target.value),
    };
    return (
      <label key={k}>
        {f.label}
        {f.required ? " *" : ""}
        {t === "area" ? (
          <textarea rows={5} {...props} />
        ) : ["date", "text", "money", "percent", "rate", "order"].includes(
            t,
          ) ? (
          <input type={t === "date" ? "date" : "text"} {...props} />
        ) : (
          <select {...props}>
            <option value="">Выбрать</option>
            {options(f).map((x) => (
              <option key={x.id} value={x.id}>
                {x.name}
              </option>
            ))}
          </select>
        )}
        {t === "poa" && w?.powers.find((p: D) => p.id === v)?.scope}
      </label>
    );
  }
  function begin(kind: string, row?: D) {
    edit(
      row || {
        kind,
        id:
          crypto.randomUUID?.() ??
          Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) =>
            b.toString(16).padStart(2, "0"),
          ).join(""),
      },
    );
    set(row ? { ...row.data } : {});
  }
  async function update() {
    edit(undefined);
    await Promise.all([reload(), refresh()]);
  }
  function step(r: D, action: string, title: string) {
    return (
      <button
        key={action}
        className="btn ghost"
        disabled={busy}
        onClick={() =>
          run(async () => {
            let reason = "";
            if (
              ["approve", "reject", "cancel", "return", "confirm"].includes(
                action,
              )
            ) {
              reason =
                (await askPrompt(title + ". Основание решения"))?.trim() || "";
              if (!reason) return;
            } else if (
              !(await askConfirm(
                action === "office"
                  ? "Создать конфиденциальный исходящий черновик с текстом и описью? Файлы не копируются, письмо не отправляется."
                  : title + "?",
              ))
            )
              return;
            await api.post(path + "/" + r.id + "/step", {
              action,
              reason,
              version: r.version,
              confirm: true,
            });
            await update();
          })
        }
      >
        {title}
      </button>
    );
  }
  function display(f: D, v: any) {
    if (f.type === "files")
      return v.map((id: string) => {
        const doc = docs.find((x: D) => x.id === id);
        return doc ? (
          <button
            className="btn ghost"
            key={id}
            onClick={() =>
              run(() =>
                api.download(
                  "/api/legal/courts/" + item.id + "/files/" + id,
                  doc.name,
                ),
              )
            }
          >
            {doc.title} · v{doc.version}
          </button>
        ) : null;
      });
    if (f.type === "date") return fmtDate(v);
    if (f.type === "money") return fmtMoney(v, w?.currency);
    if (f.type === "check") return "Да";
    if (f.type === "case")
      return reg.items.some((x: D) => x.id === v) ? (
        <Link to={link(v)}>Открыть дело</Link>
      ) : (
        "Нет доступа"
      );
    if (["poa", "transaction", "payment", "procedure", "writ"].includes(f.type))
      return options(f).find((x) => x.id === v)?.name || "Проверьте связь";
    return v;
  }
  return (
    <>
      <div className="sd-bar">
        <h2>{section}</h2>
        {!draft &&
          kinds.map((k) => (
            <button className="btn ghost" key={k} onClick={() => begin(k)}>
              + {w.forms[k].label}
            </button>
          ))}
      </div>
      {section === "Финансы" && (
        <>
          <p>
            {w.currency} · Факты не создают платежей. Прогнозы не меняют
            обязательства. При частичной оплате разделите начисления на периоды
            с разной базой.
          </p>
          <Totals values={w.totals} />
          {!!w.obligations.length && (
            <details>
              <summary>
                Обязательства и сделки по договору · без повторного учёта
              </summary>
              {w.obligations.map((o: D, i: number) => (
                <div key={i}>
                  {o.title} · {fmtDate(o.day)} ·{" "}
                  {fmtMoney(o.amount, o.currency)} · оплачено{" "}
                  {fmtMoney(o.confirmed, o.currency)}{" "}
                  {o.deal && <Link to={"/deals/" + o.deal}>Сделка</Link>}
                </div>
              ))}
            </details>
          )}
        </>
      )}
      {section === "Банкротство" &&
        w.distribution.map((p: D, i: number) => (
          <div className="sd-note" key={i}>
            <b>{p.title}</b> · свободная масса {fmtMoney(p.pool, w.currency)} ·
            нам ориентировочно {fmtMoney(p.our, w.currency)} · голоса{" "}
            {p.our_votes} из {p.votes}
            <p>
              Пропорционально остаткам внутри очереди. Особый режим исключён:{" "}
              {p.excluded}. Не является расчётом управляющего.
            </p>
            {p.queues.map((x: D) => (
              <div key={x.rank}>
                Очередь {x.rank} · остаток {fmtMoney(x.due)} · нам{" "}
                {fmtMoney(x.our)}
              </div>
            ))}
          </div>
        ))}
      {w.alerts.length > 0 && (
        <details>
          <summary>Требуют внимания · {w.alerts.length}</summary>
          {w.alerts.map((x: string, i: number) => (
            <p key={i}>{x}</p>
          ))}
        </details>
      )}
      {w.ai && (
        <details className="sd-note">
          <summary>ИИ · {modes[section].join(" / ")}</summary>
          <label>
            Режим
            <select value={mode} onChange={(e) => choose(e.target.value)}>
              {modes[section].map((m: string) => (
                <option key={m}>{m}</option>
              ))}
            </select>
          </label>
          <div className="sd-grid">
            <div>
              Записи дела
              <Checks
                list={active.map((r: D) => ({
                  id: r.id,
                  title: w.forms[r.kind].label + ": " + r.data.title,
                  version: r.version,
                }))}
                value={selected}
                change={pick}
              />
            </div>
            <div>
              Файлы
              <Checks list={docs} value={files} change={attach} />
            </div>
          </div>
          <label>
            Задача или ответ на вопрос судьи
            <textarea value={question} onChange={(e) => ask(e.target.value)} />
          </label>
          <button
            className="btn"
            disabled={busy}
            onClick={() =>
              run(async () => {
                if (
                  await askConfirm(
                    "Передать модели задание и выбранные материалы? Подтвердите, что в них нет персональных и закрытых данных.",
                  )
                ) {
                  show(
                    await api.post<D>(path + "/analysis", {
                      mode,
                      selected,
                      files,
                      question,
                      consent: true,
                    }),
                  );
                  await refresh();
                }
              })
            }
          >
            Запросить разбор
          </button>
          {a && (
            <>
              <Answer a={a} />
              {section === "Процессуальные документы" && (
                <button
                  className="btn ghost"
                  onClick={() => {
                    begin("paper");
                    set({ facts: a.answer });
                  }}
                >
                  В новый проект для редактирования
                </button>
              )}
            </>
          )}
        </details>
      )}
      {draft && (
        <form
          className="sd-note"
          onSubmit={(e) => {
            e.preventDefault();
            void run(async () => {
              if (
                due &&
                !(await askConfirm(
                  "Подтвердить контроль " +
                    fmtDate(due) +
                    "? Новые сроки назначаются ответственному на 17:00 МСК.",
                ))
              )
                return;
              await api.post(path + "/save", {
                kind: draft.kind,
                id: draft.id,
                version: draft.version || 0,
                data: d,
                confirmed: !!due,
              });
              await update();
            });
          }}
        >
          <h3>{w.forms[draft.kind].label}</h3>
          <div className="sd-grid">
            {w.forms[draft.kind].fields
              .filter((f: D) => f.type !== "area")
              .map(field)}
          </div>
          {w.forms[draft.kind].fields
            .filter((f: D) => f.type === "area")
            .map(field)}
          <div className="sd-bar">
            <button className="btn" disabled={busy}>
              Сохранить
            </button>
            <button
              className="btn ghost"
              type="button"
              onClick={() => edit(undefined)}
            >
              Отмена
            </button>
          </div>
        </form>
      )}
      {msg}
      {!!group.length && (
        <div className="sd-bar">
          <input
            type="search"
            placeholder="Поиск по записям"
            value={q}
            onChange={(e) => search(e.target.value)}
          />
          <label>
            <input
              type="checkbox"
              checked={arch}
              onChange={(e) => archive(e.target.checked)}
            />
            Включая отменённые
          </label>
        </div>
      )}
      {!group.length && !draft && (
        <p className="muted">
          Записей пока нет. Выберите тип записи для добавления.
        </p>
      )}
      {group
        .filter(
          (r: D) =>
            (arch || r.state !== "Отменено") &&
            JSON.stringify(r.data).toLowerCase().includes(q.toLowerCase()),
        )
        .map((r: D) => {
          const x = r.data,
            paper = r.kind === "paper",
            live = r.state !== "Отменено",
            form = w.forms[r.kind];
          return (
            <div key={r.id} className="sd-line">
              <b>{x.title}</b> · {form.label} · {r.state} · v{r.version}{" "}
              {x.strength || x.state || x.variant || x.direction}{" "}
              {(x.total || x.amount) &&
                fmtMoney(x.total || x.amount, w.currency)}{" "}
              {r.current_due &&
                " · " +
                  fmtDate(r.current_due) +
                  (r.done ? " · закрыто" : " · на контроле")}
              {r.progress && " · " + r.progress}
              {paper && !r.current_due && (
                <p className="muted">
                  Для контроля подачи и принятия судом укажите дату контроля в
                  проекте.
                </p>
              )}
              {paper &&
                r.state === "На согласовании" &&
                (x.submitted === reg.me || w.gd) &&
                step(r, "withdraw", "Отозвать с согласования")}
              {r.estimate && (
                <p>
                  С учётом вероятностей {fmtMoney(r.estimate.expected)} ·
                  результат суда с дисконтом и расходами{" "}
                  {fmtMoney(r.estimate.net)}{" "}
                  {r.estimate.settlement &&
                    " · мировое " +
                      fmtMoney(r.estimate.settlement) +
                      " · разница " +
                      fmtMoney(r.estimate.difference)}
                </p>
              )}
              {x.formula && <p>{x.formula}</p>}
              {r.kind === "payment" && !r.counted && (
                <p>Не включено в погашение</p>
              )}
              {r.kind === "installment" && (
                <p>
                  {r.paid ? "Оплата подтверждена" : "Нет подтверждённой оплаты"}
                </p>
              )}
              {r.issues?.map((s: string) => (
                <div key={s} className="sd-red">
                  {s}
                </div>
              ))}
              {r.office && (
                <p>
                  <Link to={"/office?t=out&doc=" + r.office.id}>
                    {r.office.number || "Исходящее"} · {r.office.status}
                  </Link>{" "}
                  · отправлено {fmtDate(r.office.sent)} · доставлено{" "}
                  {fmtDate(r.office.delivered)} · {r.office.tracking}. Доставка
                  не означает принятие судом.
                </p>
              )}
              <details>
                <summary>Подробности и история</summary>
                {form.fields
                  .filter(
                    (f: D) =>
                      f.key !== "title" &&
                      x[f.key] &&
                      (!Array.isArray(x[f.key]) || x[f.key].length),
                  )
                  .map((f: D) => (
                    <p key={f.key}>
                      {f.label}: {display(f, x[f.key])}
                    </p>
                  ))}
                {r.journal?.map((j: D, i: number) => (
                  <div key={i}>
                    {new Date(j.at).toLocaleString("ru-RU")} ·{" "}
                    {reg.people.find((u: D) => u.id === j.by)?.name ||
                      "Сотрудник"}{" "}
                    · {j.action} {j.reason}
                    {j.before && (
                      <details>
                        <summary>Предыдущая редакция</summary>
                        {form.fields
                          .filter((f: D) => j.before[f.key])
                          .map((f: D) => (
                            <p key={f.key}>
                              {f.label}: {display(f, j.before[f.key])}
                            </p>
                          ))}
                      </details>
                    )}
                  </div>
                ))}
              </details>
              {live && (
                <div className="sd-bar">
                  {w.legal &&
                    [
                      "Действует",
                      "Проект",
                      "Доработка",
                      "На проверке",
                    ].includes(r.state) && (
                      <button
                        className="btn ghost"
                        onClick={() => begin(r.kind, r)}
                      >
                        Изменить
                      </button>
                    )}
                  {paper && (
                    <button
                      className="btn ghost"
                      onClick={() =>
                        run(() =>
                          api.download(
                            path + "/" + r.id + "/word",
                            x.title + " v" + r.version + ".docx",
                          ),
                        )
                      }
                    >
                      Word
                    </button>
                  )}
                  {paper &&
                    ["Проект", "Доработка"].includes(r.state) &&
                    !r.issues.length &&
                    step(r, "submit", "На согласование")}
                  {paper &&
                    r.state === "На согласовании" &&
                    x.reviewers.includes(reg.me) && (
                      <>
                        {step(r, "approve", "Согласовать")}
                        {step(r, "reject", "На доработку")}
                      </>
                    )}
                  {r.state === "Согласовано" &&
                    w.handoff &&
                    step(r, "office", "В документооборот")}
                  {r.state === "На проверке" && w.fd && (
                    <>
                      {step(r, "confirm", "Подтвердить ФД")}
                      {step(r, "return", "На доработку")}
                    </>
                  )}
                  {r.kind === "proof" &&
                    assign &&
                    !["Особый", "Конфиденциальный"].includes(
                      item.card.privacy,
                    ) && (
                      <button
                        className="btn ghost"
                        onClick={() => assign(x.title)}
                      >
                        Поручить
                      </button>
                    )}
                  {!["На согласовании", "В документообороте"].includes(
                    r.state,
                  ) &&
                    (w.legal || ["scenario", "payment"].includes(r.kind)) &&
                    (r.state !== "Подтверждено" || w.finance) &&
                    step(r, "cancel", "Отменить запись")}
                </div>
              )}
            </div>
          );
        })}
    </>
  );
}
