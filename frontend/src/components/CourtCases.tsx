import { useState, useEffect } from "react";
import { Link, useSearchParams, useNavigate } from "react-router-dom";
import { api, fmtMoney } from "../api";
import "./court.css";
import { askAlert } from "./Dialogs";
import { Workspace, Portfolio, sections } from "./CourtWorkspace";
import { CourtFeed, CourtInbox } from "./CourtFeed";
function Dossier({
  reg,
  item,
  refresh,
}: {
  reg: Registry;
  item: Data;
  refresh: () => Promise<void>;
}) {
  const [params] = useSearchParams();
  const [tab, go] = useState(params.get("monitor")==="1"?"Мониторинг":"Обзор"),
    [editing, edit] = useState(false);
  const { busy, run, message } = useAction();
  const path = base + "/" + item.id,
    c = item.card,
    rows: Data[] = item.entries || [];
  const docs = rows.filter((x) => x.kind === "Документ"),
    events = rows.filter((x) => !["Документ", "ИИ"].includes(x.kind));
  const deadlines = events
    .filter((x) => x.due)
    .sort(
      (a, b) =>
        Number(a.closed) - Number(b.closed) ||
        Date.parse(a.due) - Date.parse(b.due),
    );
  const [file, choose] = useState<File>(),
    [previous, version] = useState(""),
    [priv, lock] = useState(false),
    [name, title] = useState("");
  const [selected, pick] = useState<string[]>([]),
    [mode, setMode] = useState("Юрист"),
    [question, ask] = useState(""),
    [ok, agree] = useState(false),
    [answer, show] = useState<Data>();
  const docOptions = docs.map((x) => (
    <option key={x.id} value={x.id}>
      {x.title} · v{x.version}
    </option>
  ));
  const [event, setEvent] = useState<Data>({});
  const update = (v: Data) => setEvent((old) => ({ ...old, ...v }));
  const kind = event.kind || "Событие";
  const timed = ["Заседание", "Срок", "Поручение"].includes(kind);
  const [calc, calculated] = useState("");
  if (editing)
    return (
      <Editor
        reg={reg}
        item={item}
        close={() => {
          edit(false);
          void run(refresh);
        }}
      />
    );
  return (
    <>
      <div className="sd-bar">
        <h2>{label(item)}</h2>
        {c && (
          <button className="btn ghost" onClick={() => edit(true)}>
            Изменить карточку
          </button>
        )}
      </div>
      <div>
        {item.subject} · {item.side} · {item.stage} · Риск: {item.risk}
      </div>
      <p className="muted">
        {[item.number, item.court, item.category].filter(Boolean).join(" · ")}
      </p>
      {!c ? (
        <><p>Материалы и задачи дела закрыты.</p>
        {item.financial && <Workspace section="Финансы" item={item} reg={reg} refresh={refresh}/>}</>
      ) : (
        <>
          <div className="sd-tabs">
            {[
              "Обзор",
              "Хронология",
              "Участники",
              "Инстанции",
              "Документы",
              "Сроки и заседания",
              "Мониторинг",
              "Судебная практика",
              ...sections,
              "ИИ-помощник",
              "История",
            ].map((t) => (
              <button
                key={t}
                aria-pressed={tab === t}
                onClick={() => {
                  go(t);
                  setEvent({
                    kind:
                      (
                        {
                          Участники: "Участник",
                          Инстанции: "Инстанция",
                          "Сроки и заседания": "Срок",
                        } as Data
                      )[t] || "Событие",
                  });
                  calculated("");
                }}
              >
                {t}
              </button>
            ))}
          </div>
          {message}
          {["Мониторинг","Судебная практика"].includes(tab) && <CourtFeed key={tab} item={item} refresh={refresh} monitor={tab==="Мониторинг"}/>}
          {sections.includes(tab) && <Workspace key={tab} section={tab} item={item} reg={reg} refresh={refresh}
            assign={(title:string)=>{setEvent({kind:"Поручение",title,person:c.owner,basis:"Матрица доказательств"});go("Сроки и заседания")}}/>}
          {tab === "Обзор" && (
            <>
              <div className="sd-grid">
                {[
                  [
                    "Компания",
                    reg.entities.find((x) => x.id === c.entity)?.name,
                  ],
                  ["Ответственный", who(reg, c.owner)],
                  ["Руководитель", who(reg, c.lead)],
                  ["Судья", c.judge],
                  ["Заявлено", fmtMoney(c.amount, c.currency)],
                  ["Доступ", c.privacy],
                  ["Следующее действие", c.next_action],
                  [
                    "Ближайший контроль",
                    deadlines.find((x) => !x.closed) &&
                      dt(deadlines[0].due) + " МСК · " + deadlines[0].title,
                  ],
                ].map(([k, v]) => (
                  <div key={k}>
                    <span className="muted">{k}</span>
                    <br />
                    {v || "Не указано"}
                  </div>
                ))}
              </div>
              <p className="sd-note">
                {c.summary || "Суть и позиция пока не заполнены."}
              </p>
              <div className="sd-bar">
                {c.contract && (
                  <Link to={"/legal?tab=contracts&open=" + c.contract}>
                    Договор
                  </Link>
                )}
                {c.claim && (
                  <Link to={"/legal?tab=claims&open=" + c.claim}>
                    Претензия
                  </Link>
                )}
                {c.parent && <Link to={url(c.parent)}>Головное дело</Link>}
              </div>
            </>
          )}
          {tab === "Документы" && (
            <>
              <div className="sd-grid">
                <label>
                  Файл до 25 МБ
                  <input
                    type="file"
                    key={docs.length}
                    onChange={(e) => choose(e.target.files?.[0])}
                  />
                </label>
                <label>
                  Наименование
                  <input
                    value={name}
                    placeholder="По умолчанию имя файла"
                    onChange={(e) => title(e.target.value)}
                  />
                </label>
                <label>
                  Версия
                  <select
                    value={previous}
                    onChange={(e) => version(e.target.value)}
                  >
                    <option value="">Новый документ</option>
                    {docOptions}
                  </select>
                </label>
              </div>
              {!previous && (
                <label>
                  <input
                    type="checkbox"
                    checked={priv}
                    onChange={(e) => lock(e.target.checked)}
                  />
                  Только автор, ответственный и руководитель. Без ИИ.
                </label>
              )}
              <button
                className="btn"
                disabled={!file || busy}
                onClick={() =>
                  run(async () => {
                    await api.upload(path + "/files", file!, {
                      title: name,
                      private: String(priv),
                      previous,
                    });
                    choose(undefined);
                    title("");
                    version("");
                    lock(false);
                    await refresh();
                  })
                }
              >
                Загрузить
              </button>
              {docs
                .slice()
                .reverse()
                .map((d) => (
                  <div className="sd-line" key={d.id}>
                    <button
                      className="btn ghost"
                      onClick={() =>
                        run(() => api.download(path + "/files/" + d.id, d.name))
                      }
                    >
                      {d.title} · v{d.version}
                    </button>{" "}
                    {d.private ? "Закрытый · " : ""}
                    {d.name} · {who(reg, d.author)} · {dt(d.at)} МСК
                  </div>
                ))}
            </>
          )}
          {[
            "Хронология",
            "Участники",
            "Инстанции",
            "Сроки и заседания",
          ].includes(tab) && (
            <>
              <details key={tab} className="sd-note" open={event.kind==="Поручение" || undefined}>
                <summary>Добавить запись</summary>
                <div className="sd-grid">
                  <label>
                    Тип
                    <select
                      value={kind}
                      onChange={(e) => {
                        setEvent({ kind: e.target.value });
                        calculated("");
                      }}
                    >
                      {strings([
                        "Участник",
                        "Инстанция",
                        "Событие",
                        "Заседание",
                        "Срок",
                        "Поручение",
                      ])}
                    </select>
                  </label>
                  <label>
                    {kind === "Участник"
                      ? "Наименование и роль"
                      : kind === "Инстанция"
                        ? "Суд, номер и инстанция"
                        : "Действие или событие"}
                    <input
                      value={event.title || ""}
                      onChange={(e) => update({ title: e.target.value })}
                    />
                  </label>
                  <label>
                    Дата
                    <input
                      type="date"
                      value={event.day || ""}
                      onChange={(e) =>
                        update({
                          day: e.target.value || null,
                          confirmed: false,
                        })
                      }
                    />
                  </label>
                  <label>
                    Связанный документ
                    <select
                      value={event.document || ""}
                      onChange={(e) => update({ document: e.target.value })}
                    >
                      <option value="">Не выбран</option>
                      {docOptions}
                    </select>
                  </label>
                  {kind !== "Инстанция" && (
                    <label>
                      Инстанция
                      <select
                        value={event.instance || ""}
                        onChange={(e) => update({ instance: e.target.value })}
                      >
                        <option value="">Без привязки</option>
                        {events
                          .filter((x) => x.kind === "Инстанция")
                          .map((x) => (
                            <option key={x.id} value={x.id}>
                              {x.title}
                            </option>
                          ))}
                      </select>
                    </label>
                  )}
                  {timed && (
                    <>
                      <label>
                        Время
                        <input
                          type="time"
                          value={event.hour ?? "17:00"}
                          onChange={(e) =>
                            update({ hour: e.target.value, confirmed: false })
                          }
                        />
                      </label>
                      <label>
                        Часовой пояс
                        <select
                          value={event.zone || "Europe/Moscow"}
                          onChange={(e) =>
                            update({ zone: e.target.value, confirmed: false })
                          }
                        >
                          {strings([
                            "Europe/Moscow",
                            "Europe/Kaliningrad",
                            "Europe/Samara",
                            "Asia/Yekaterinburg",
                            "Asia/Omsk",
                            "Asia/Novosibirsk",
                            "Asia/Krasnoyarsk",
                            "Asia/Irkutsk",
                            "Asia/Yakutsk",
                            "Asia/Vladivostok",
                            "Asia/Magadan",
                            "Asia/Kamchatka",
                            "Asia/Shanghai",
                            "Asia/Bishkek",
                            "UTC",
                          ])}
                        </select>
                      </label>
                      <label>
                        Контролирует
                        <select
                          value={event.person || c.owner}
                          onChange={(e) => update({ person: e.target.value })}
                        >
                          {options(
                            reg.people.filter((p) =>
                              [c.owner, c.lead, ...c.team].includes(p.id),
                            ),
                          )}
                        </select>
                      </label>
                      <label>
                        Основание срока
                        <input
                          value={event.basis || ""}
                          onChange={(e) =>
                            update({ basis: e.target.value, confirmed: false })
                          }
                        />
                      </label>
                      {kind === "Поручение" && (
                        <>
                          <label>
                            Исполнитель общей задачи
                            <select
                              value={event.delegate || ""}
                              onChange={(e) =>
                                update({ delegate: e.target.value })
                              }
                            >
                              <option value="">Выбрать</option>
                              {options(reg.people)}
                            </select>
                          </label>
                          <label>
                            Текст в «Задачах» без закрытых данных
                            <input
                              value={event.instruction || ""}
                              onChange={(e) =>
                                update({ instruction: e.target.value })
                              }
                            />
                          </label>
                        </>
                      )}
                    </>
                  )}
                </div>
                <label>
                  {kind === "Заседание"
                    ? "Зал, ссылка, план выступления"
                    : "Подробности и контакты"}
                  <textarea
                    value={event.note || ""}
                    onChange={(e) => update({ note: e.target.value })}
                  />
                </label>
                {timed && (
                  <>
                    <details>
                      <summary>Рассчитать от исходной даты</summary>
                      <div className="sd-grid">
                        <label>
                          Исходная дата
                          <input
                            type="date"
                            value={event.start || ""}
                            onChange={(e) => {
                              update({
                                start: e.target.value || null,
                                confirmed: false,
                              });
                              calculated("");
                            }}
                          />
                        </label>
                        <label>
                          Дней
                          <input
                            type="number"
                            min={0}
                            max={3650}
                            value={event.days || 0}
                            onChange={(e) => {
                              update({
                                days: Number(e.target.value),
                                confirmed: false,
                              });
                              calculated("");
                            }}
                          />
                        </label>
                        <label>
                          Календарь
                          <select
                            value={event.calendar || "calendar"}
                            onChange={(e) => {
                              update({
                                calendar: e.target.value,
                                confirmed: false,
                              });
                              calculated("");
                            }}
                          >
                            <option value="calendar">Календарные</option>
                            <option value="working">
                              Рабочие по календарю CRM
                            </option>
                          </select>
                        </label>
                      </div>
                      <button
                        className="btn ghost"
                        disabled={busy || !event.start}
                        onClick={() =>
                          run(async () => {
                            const r = await api.get<Data>(
                              base +
                                "/dates/preview?" +
                                new URLSearchParams({
                                  start: event.start,
                                  days: String(event.days || 0),
                                  calendar: event.calendar || "calendar",
                                }),
                            );
                            update({ day: r.day, confirmed: false });
                            calculated(r.day);
                          })
                        }
                      >
                        Подставить дату
                      </button>{" "}
                      {calc && "Расчёт: " + calc}
                    </details>
                    <label>
                      <input
                        type="checkbox"
                        checked={!!event.confirmed}
                        onChange={(e) =>
                          update({ confirmed: e.target.checked })
                        }
                      />
                      Сверены основание, дата, правила переноса и время.
                      Подтверждаю срок.
                    </label>
                  </>
                )}
                <button
                  className="btn"
                  disabled={
                    busy ||
                    !event.title?.trim() ||
                    (timed && (!event.confirmed || !event.basis || !event.day))
                  }
                  onClick={() =>
                    run(async () => {
                      await api.post(path + "/entries", {
                        ...event,
                        kind,
                        person: event.person || c.owner,
                      });
                      setEvent({ kind });
                      calculated("");
                      await refresh();
                    })
                  }
                >
                  Добавить
                </button>
              </details>
              {(tab === "Сроки и заседания"
                ? deadlines
                : events
                    .filter(
                      (x) =>
                        tab === "Хронология" ||
                        x.kind ===
                          (tab === "Участники" ? "Участник" : "Инстанция"),
                    )
                    .sort((a, b) =>
                      (b.day || b.at).localeCompare(a.day || a.at),
                    )
              ).map((e) => (
                <div className="sd-line" key={e.id}>
                  <strong
                    className={
                      !e.closed && e.due && Date.parse(e.due) < Date.now()
                        ? "sd-red"
                        : ""
                    }
                  >
                    {e.due
                      ? dt(e.due, e.zone) + " " + e.zone
                      : e.day || dt(e.at)}{" "}
                    · {e.kind} · {e.title}
                  </strong>
                  <div>
                    {e.note}{" "}
                    {e.instance &&
                      events.find((x) => x.id === e.instance)?.title}{" "}
                    {e.document && docs.find((x) => x.id === e.document)?.title}
                  </div>
                  {e.due && (
                    <div>
                      {who(reg, e.person)} · {e.basis} ·{" "}
                      {e.status || "На контроле"} {e.closed ? "· Закрыто" : ""}{" "}
                      {e.proof} {e.calculated && " · Расчёт: " + e.calculated}
                    </div>
                  )}
                  {e.task && (
                    <Link to={"/tasks?t=" + e.task}>
                      Задача №{e.seq} ·{" "}
                      {(
                        {
                          new: "новая",
                          in_progress: "в работе",
                          waiting: "ожидание",
                          done: "готово",
                          cancelled: "отменена",
                        } as Data
                      )[e.task_status] || e.task_status}
                    </Link>
                  )}
                  {e.due && !e.closed && (
                    <details>
                      <summary>Перенести или сменить контролёра</summary>
                      <form
                        className="sd-bar"
                        onSubmit={(ev) => {
                          ev.preventDefault();
                          const f = ev.currentTarget;
                          const data = Object.fromEntries(new FormData(f));
                          void run(async () => {
                            await api.post(
                              path + "/entries/" + e.id + "/revise",
                              { ...data, confirmed: true, previous: e.due },
                            );
                            await refresh();
                            f.closest("details")?.removeAttribute("open");
                          });
                        }}
                      >
                        <input
                          required
                          name="day"
                          type="date"
                          defaultValue={e.day}
                          aria-label="Новая дата"
                        />
                        <input
                          required
                          name="hour"
                          type="time"
                          defaultValue={e.hour}
                          aria-label="Новое время"
                        />
                        <select
                          name="person"
                          defaultValue={e.person}
                          aria-label="Контролёр"
                        >
                          {options(
                            reg.people.filter((p) =>
                              [c.owner, c.lead, ...c.team].includes(p.id),
                            ),
                          )}
                        </select>
                        <input
                          required
                          name="reason"
                          placeholder="Основание изменения"
                          aria-label="Основание изменения"
                        />
                        <label>
                          <input required type="checkbox" />
                          Подтверждаю срок ({e.zone}). Общая задача не
                          изменится.
                        </label>
                        <button disabled={busy} className="btn ghost">
                          Изменить контроль
                        </button>
                      </form>
                    </details>
                  )}
                  {e.due && !e.closed && (
                    <form
                      className="sd-bar"
                      onSubmit={(ev) => {
                        ev.preventDefault();
                        const f = ev.currentTarget;
                        const data = Object.fromEntries(new FormData(f));
                        void run(async () => {
                          await api.post(path + "/entries/" + e.id, data);
                          f.reset();
                          await refresh();
                        });
                      }}
                    >
                      <select name="status" aria-label="Статус">
                        {strings([
                          "Подготовлен",
                          "Подписан",
                          "Отправлен",
                          "Доставлен",
                          "Получен судом",
                          "Принят судом",
                          "Исполнено",
                          "Отменено",
                        ])}
                      </select>
                      <input
                        required
                        name="proof"
                        aria-label="Подтверждение"
                        placeholder="Результат, номер квитанции"
                      />
                      <select
                        aria-label="Подтверждающий документ"
                        name="document"
                      >
                        <option value="">Документ</option>
                        {docOptions}
                      </select>
                      <button className="btn ghost" disabled={busy}>
                        Записать
                      </button>
                    </form>
                  )}
                </div>
              ))}
            </>
          )}
          {tab === "ИИ-помощник" &&
            (c.privacy !== "Обычный" || c.category === "Трудовой спор" ? (
              <p>
                Внешний ИИ выключен для этого уровня доступа или вида спора.
              </p>
            ) : (
              <>
                <p>
                  ИИ получит сведения из карточки, последние 20 событий и только
                  выбранные файлы (до 8). В режиме вопросов учитываются три
                  последних обмена с тем же набором файлов. Ответ не меняет
                  сроки и статус дела.
                </p>
                {docs
                  .filter((d) => !d.private)
                  .map((d) => (
                    <label key={d.id}>
                      <input
                        type="checkbox"
                        checked={selected.includes(d.id)}
                        onChange={(e) => {
                          pick(
                            e.target.checked
                              ? [...selected, d.id]
                              : selected.filter((x) => x !== d.id),
                          );
                          agree(false);
                        }}
                      />
                      {selected.includes(d.id)
                        ? "Д" + (selected.indexOf(d.id) + 1) + " · "
                        : ""}
                      {d.title} v{d.version}
                    </label>
                  ))}
                <div className="sd-bar">
                  <select
                    aria-label="Режим ИИ"
                    value={mode}
                    onChange={(e) => setMode(e.target.value)}
                  >
                    {["Юрист", "ФД", "ЗГД", "Вопрос", "Реквизиты"].map((x) => (
                      <option key={x} value={x}>
                        {["Юрист", "ФД", "ЗГД"].includes(x)
                          ? "Резюме · " + x
                          : x}
                      </option>
                    ))}
                  </select>
                </div>
                {mode === "Вопрос" && (
                  <textarea
                    placeholder="Вопрос по материалам дела"
                    value={question}
                    onChange={(e) => ask(e.target.value)}
                  />
                )}
                <label>
                  <input
                    type="checkbox"
                    checked={ok}
                    onChange={(e) => agree(e.target.checked)}
                  />
                  {consent}
                </label>
                <button
                  className="btn"
                  disabled={!ok || busy || selected.length > 8}
                  onClick={() =>
                    run(async () => {
                      const a = await api.post<Data>(path + "/ai", {
                        mode,
                        question: mode === "Вопрос" ? question : "",
                        files: selected,
                        consent: ok,
                      });
                      show(a);
                      agree(false);
                      await refresh();
                    })
                  }
                >
                  Получить ответ
                </button>
                {answer && <Answer result={answer} />}
                <h3>Мои запросы</h3>
                {rows
                  .filter((x) => x.kind === "ИИ")
                  .reverse()
                  .map((x) => (
                    <details key={x.id}>
                      <summary>
                        {dt(x.at)} · {x.title}
                      </summary>
                      {x.result ? (
                        <Answer result={x.result} />
                      ) : (
                        <p>{x.note}</p>
                      )}
                      {x.sources.map((s: string, i: number) => (
                        <div key={s}>
                          Д{i + 1} · {docs.find((d) => d.id === s)?.name}
                        </div>
                      ))}
                    </details>
                  ))}
              </>
            ))}
          {tab === "История" &&
            item.history
              .slice()
              .reverse()
              .map((x: Data, i: number) => (
                <div className="sd-line" key={i}>
                  {dt(x.at)} МСК · {who(reg, x.actor)} · {x.action} ·{" "}
                  {rows.find((r) => r.id === x.entry)?.title} {x.proof}{" "}
                  {x.previous && (
                    <details>
                      <summary>До изменения</summary>
                      {[
                        x.previous.subject,
                        x.previous.number,
                        x.previous.stage,
                        x.previous.risk,
                        x.previous.amount,
                        x.previous.summary,
                        x.previous.next_action,
                        who(reg, x.previous.owner),
                      ].join(" · ")}
                    </details>
                  )}
                </div>
              ))}
        </>
      )}
    </>
  );
}

const base = "/api/legal/courts",
  home = "/legal?tab=courts";
const url = (id: string) => home + "&case=" + id;
type Data = Record<string, any>;
type Option = { id: string; name: string; legal?: boolean };
type Registry = {
  items: Data[];
  calendar: Data[];
  people: Option[];
  entities: Option[];
  edit: boolean;
  me: string;
};
const categories = [
  "Взыскание задолженности",
  "Договорный спор",
  "Неустойка",
  "Качество оборудования",
  "Гарантия",
  "Лизинг",
  "Банковская гарантия",
  "Банкротство",
  "Субсидиарная ответственность",
  "Корпоративный спор",
  "Трудовой спор",
  "Налоговый спор",
  "Таможенный спор",
  "Административное дело",
  "Страхование",
  "Перевозка",
  "Международный спор",
  "Третейское разбирательство",
  "Исполнение",
  "Иное",
];
const stages = [
  "Подготовка",
  "Первая инстанция",
  "Апелляция",
  "Кассация",
  "Надзор",
  "Приостановлено",
  "Банкротство",
  "Исполнение",
  "Урегулирование",
  "Архив",
];
const sides = [
  "Истец",
  "Ответчик",
  "Третье лицо",
  "Заявитель",
  "Заинтересованное лицо",
  "Кредитор",
  "Должник",
  "Взыскатель",
  "Иное",
];
const dt = (s: string, zone = "Europe/Moscow") =>
  new Date(s).toLocaleString("ru-RU", {
    timeZone: zone,
    dateStyle: "short",
    timeStyle: "short",
  });
const who = (reg: Registry, id: string) =>
  reg.people.find((x) => x.id === id)?.name || "Не указан";
const options = (items: Option[]) =>
  items.map((x) => (
    <option key={x.id} value={x.id}>
      {x.name}
    </option>
  ));
const strings = (items: string[]) =>
  items.map((x) => <option key={x}>{x}</option>);
const label = (x: Data) => x.code + " · " + x.opponent;
const consent =
  "Подтверждаю: нет кадровых, личных и закрытых данных. Разрешаю передать материалы настроенному провайдеру ИИ.";
function Answer({ result }: { result: Data }) {
  return (
    <div className="sd-note">
      <strong>Черновик ИИ. Сверьте с оригиналом</strong>
      {result.partial && (
        <p>Содержимое ограничено или распознано со скана. Проверьте полноту.</p>
      )}
      <p>{result.answer}</p>
      {result.acts?.map((a:Data,i:number)=><p key={a.id}>[А{i+1}] <a href={a.url} target="_blank" rel="noreferrer">{a.title}</a></p>)}
      {result.dates && <p>Даты для проверки: {result.dates}</p>}
      {result.quotes?.length ? (
        result.quotes.map((x: Data, i: number) => (
          <p key={i}>
            [{x.source}] «{x.quote}»
          </p>
        ))
      ) : (
        <b>Дословных подтверждений не найдено.</b>
      )}
      {result.duplicates?.map((id: string) => (
        <Link key={id} to={url(id)}>
          Возможный дубль: открыть дело
        </Link>
      ))}
    </div>
  );
}
function useAction() {
  const [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const run = async (fn: () => Promise<unknown>) => {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return {
    busy,
    run,
    message: error ? (
      <div role="alert" className="alert error">
        {error}
      </div>
    ) : busy ? (
      <div role="status">Выполняется…</div>
    ) : null,
  };
}
export default function CourtCases() {
  const [params] = useSearchParams(),
    id = params.get("case") || "",
    claim = params.get("claim") || "",
    contract = params.get("contract") || "";
  const [reg, setReg] = useState<Registry>(),
    [item, setItem] = useState<Data>(),
    [q, setQ] = useState(""),
    [view, setView] = useState("В работе"),
    [stage, setStage] = useState(""),
    [owner, setOwner] = useState("");
  const { run, message } = useAction();
  const refresh = async () => {
    const [data, detail] = await Promise.all([
      api.get<Registry>(base),
      id && id !== "new" ? api.get<Data>(base + "/" + id) : undefined,
    ]);
    setReg(data);
    setItem(detail);
  };
  useEffect(() => {
    void run(refresh);
  }, []);
  if (!reg) return message || <p>Загрузка реестра…</p>;
  const rows = reg.items.filter(
    (x) =>
      (!claim || x.claim === claim) &&
      (!contract || x.contract === contract) &&
      (!stage || x.stage === stage) &&
      (!owner || x.owner === owner) &&
      [x.code, x.opponent, x.number, x.subject, x.court, x.category]
        .join(" ")
        .toLowerCase()
        .includes(q.toLowerCase()),
  );
  const active = rows.filter((x) => x.stage !== "Архив");
  const cal = reg.calendar.filter((x) => rows.some((y) => y.id === x.cid));
  const late = cal.filter((x) => x.late);
  const filtered =
    view === "Архив"
      ? rows.filter((x) => x.stage === "Архив")
      : view === "Мои дела"
        ? active.filter(
            (x) =>
              x.owner === reg.me ||
              cal.some((e) => e.cid === x.id && e.person === reg.me),
          )
        : view === "Высокий риск"
          ? active.filter((x) => x.risk === "Высокий")
          : active;
  const totals = new Map<string, bigint>();
  for (const r of active)
    if (!r.linked && r.amount && ["Истец", "Ответчик"].includes(r.side)) {
      const k = r.side + " · " + r.currency;
      const [n, f = ""] = String(r.amount).split(".");
      totals.set(k, (totals.get(k) || 0n) + BigInt(n + f.padEnd(2, "0")));
    }
  return (
    <section className="sd card">
      {message}
      {reg.edit && params.get("inbox")==="1" ? <><Link to={home}>К реестру</Link><CourtInbox/></> : reg.edit && params.get("report")==="1" ? <><Link to={home}>К реестру</Link><Portfolio reg={reg}/></> : id ? (
        <>
          <Link to={home}>К реестру</Link>
          {id === "new" && reg.edit ? (
            <Editor reg={reg} claim={claim} contract={contract} />
          ) : item ? (
            <Dossier item={item} reg={reg} refresh={refresh} />
          ) : (
            <p>Нет полномочий на регистрацию</p>
          )}
        </>
      ) : (
        <>
          <div className="sd-bar">
            <h2>Судебные дела</h2>
            {reg.edit && <Link className="btn ghost" to={home+"&inbox=1"}>На сверке</Link>}
            {reg.edit && <Link className="btn ghost" to={home+"&report=1"}>Аналитика и опыт</Link>}
            {reg.edit && (
              <Link
                className="btn"
                to={
                  url("new") +
                  (claim
                    ? "&claim=" + encodeURIComponent(claim)
                    : contract
                      ? "&contract=" + encodeURIComponent(contract)
                      : "")
                }
              >
                Новое дело
              </Link>
            )}
          </div>
          {(claim || contract) && (
            <p>
              Фильтр по {claim ? "претензии" : "договору"} ·{" "}
              <Link to={home}>Показать все дела</Link>
            </p>
          )}
          <div className="sd-tabs">
            {[
              "В работе",
              "Мои дела",
              "Высокий риск",
              "Календарь",
              "Просрочено",
              "Архив",
            ].map((v) => (
              <button
                key={v}
                aria-pressed={view === v}
                onClick={() => setView(v)}
              >
                {v}{" "}
                {v === "В работе"
                  ? active.length
                  : v === "Просрочено"
                    ? late.length
                    : v === "Календарь"
                      ? cal.length
                      : ""}
              </button>
            ))}
          </div>
          <div className="sd-bar">
            <input
              type="search"
              aria-label="Поиск по делам"
              placeholder="Номер, суд, сторона, предмет"
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
            <select
              aria-label="Стадия"
              value={stage}
              onChange={(e) => setStage(e.target.value)}
            >
              <option value="">Все стадии</option>
              {strings(stages.slice(0, -1))}
            </select>
            {reg.edit && (
              <select
                aria-label="Ответственный"
                value={owner}
                onChange={(e) => setOwner(e.target.value)}
              >
                <option value="">Все ответственные</option>
                {options(reg.people.filter((x) => x.legal))}
              </select>
            )}
          </div>
          {view === "В работе" && totals.size > 0 && (
            <p className="muted">
              Заявлено по делам, без сверки пересекающихся требований:{" "}
              {[...totals]
                .map(
                  ([k, n]) =>
                    k +
                    " " +
                    fmtMoney(
                      String(n / 100n) +
                        "." +
                        String(n % 100n).padStart(2, "0"),
                    ),
                )
                .join(" / ")}
            </p>
          )}
          {["Календарь", "Просрочено"].includes(view) ? (
            <>
              {(view === "Просрочено" ? late : cal).map((x) => (
                <div className="sd-line" key={x.id}>
                  <strong className={x.late ? "sd-red" : ""}>
                    {dt(x.due, x.zone)} · {x.zone}
                  </strong>{" "}
                  · {x.kind} · {x.title} · {who(reg, x.person)}
                  <br />
                  <Link to={url(x.cid)}>
                    {label(rows.find((r) => r.id === x.cid)!)}
                  </Link>
                </div>
              ))}
              {!(view === "Просрочено" ? late : cal).length && (
                <p>Нет событий по выбранным условиям.</p>
              )}
            </>
          ) : (
            <div className="sd-scroll">
              <table className="table">
                <thead>
                  <tr>
                    {[
                      "Дело и оппонент",
                      "Наша роль",
                      "Сумма",
                      "Стадия и риск",
                      "Ближайшее действие",
                    ].map((h) => (
                      <th key={h}>{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((x) => {
                    const next = cal.find((e) => e.cid === x.id);
                    return (
                      <tr key={x.id}>
                        <td>
                          <Link to={url(x.id)}>{label(x)}</Link>
                          <br />
                          {x.number || x.subject}
                        </td>
                        <td>{x.side}</td>
                        <td>{fmtMoney(x.amount, x.currency)}</td>
                        <td>
                          {x.stage}
                          <br />
                          <span
                            className={
                              x.risk === "Высокий" ? "sd-red" : "muted"
                            }
                          >
                            {x.risk}
                          </span>
                        </td>
                        <td>
                          {next ? (
                            <span className={next.late ? "sd-red" : ""}>
                              {dt(next.due)} МСК · {next.title}
                            </span>
                          ) : (
                            x.next_action || "Нет данных"
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {!filtered.length && <p>По этим условиям доступных дел нет.</p>}
            </div>
          )}
        </>
      )}
    </section>
  );
}
function Editor({
  reg,
  claim = "",
  contract = "",
  item,
  close,
}: {
  reg: Registry;
  claim?: string;
  contract?: string;
  item?: Data;
  close?: () => void;
}) {
  const [form, set] = useState<Data>(
    item?.card || {
      owner: reg.me,
      privacy: "Ограниченный",
      category: categories[0],
      stage: stages[0],
      side: sides[0],
      risk: "Не оценён",
      currency: "RUB",
      team: [],
      readers: [],
    },
  );
  const [src, sources] = useState<{ contracts: Data[]; claims: Data[] }>({
    contracts: [],
    claims: [],
  });
  const [file, choose] = useState<File>(),
    [answer, show] = useState<Data>(),
    [ok, allow] = useState(false);
  const { busy, run, message } = useAction(),
    nav = useNavigate();
  const change = (values: Data) => set((old) => ({ ...old, ...values }));
  const connect = (s: typeof src, k: string, p = "") => {
    const c = s.contracts.find((x) => x.id === k),
      cl = s.claims.find((x) => x.id === p);
    change({
      contract: k,
      claim: p,
      ...(c
        ? {
            entity: c.entity,
            opponent: c.opponent,
            subject: cl?.subject || c.subject,
            currency: c.currency,
          }
        : {}),
      ...(cl ? { side: cl.side, amount: cl.amount } : {}),
    });
  };
  useEffect(() => {
    void run(async () => {
      const s = await api.get<typeof src>(base + "/sources");
      sources(s);
      const c = s.claims.find((x) => x.id === claim);
      if (c) connect(s, c.contract, c.id);
      else if (contract) connect(s, contract);
    });
  }, []);
  const input = (k: string, name: string, choices?: string[]) => (
    <label>
      {name}
      {choices ? (
        <select
          value={form[k] || ""}
          onChange={(e) => change({ [k]: e.target.value })}
        >
          {strings(
            choices.includes(form[k]) || !form[k]
              ? choices
              : [form[k], ...choices],
          )}
        </select>
      ) : (
        <input
          value={form[k] || ""}
          onChange={(e) => change({ [k]: e.target.value })}
        />
      )}
    </label>
  );
  const lawyers = reg.people.filter((x) => x.legal);
  const save = () =>
    run(async () => {
      const r = await api.post<{ id: string }>(
        base + (item ? "?cid=" + item.id : ""),
        {
          ...form,
          amount: (form.amount || "").replace(/\s/g, "").replace(",", "."),
        },
      );
      if (item) {
        close?.();
        return;
      }
      if (file) {
        try {
          await api.upload(base + "/" + r.id + "/files", file);
        } catch {
          await askAlert(
            "Дело создано, но файл не загружен. Добавьте его во вкладке «Документы».",
          );
        }
      }
      nav(url(r.id));
    });
  return (
    <>
      <h2>{item ? "Изменить карточку" : "Регистрация дела"}</h2>
      {!item && (
        <details className="sd-note">
          <summary>Заполнить по документу с ИИ</summary>
          <p>
            Только для открытых материалов. Исходный файл будет приложен при
            регистрации.
          </p>
          <input
            type="file"
            onChange={(e) => {
              choose(e.target.files?.[0]);
              show(undefined);
              allow(false);
            }}
          />
          <label>
            <input
              type="checkbox"
              checked={ok}
              onChange={(e) => allow(e.target.checked)}
            />
            {consent}
          </label>
          <button
            className="btn ghost"
            disabled={busy || !file || !ok || form.category === "Трудовой спор"}
            onClick={() =>
              run(async () => {
                const a = await api.upload<Data>(base + "/ai/prefill", file!, {
                  consent: "true",
                });
                show(a);
                change({ ...a.fields, summary: a.answer });
              })
            }
          >
            Распознать и заполнить черновик
          </button>
          {answer && <Answer result={answer} />}
        </details>
      )}
      <div className="sd-grid">
        <label>
          Договор
          <select
            value={form.contract || ""}
            onChange={(e) => connect(src, e.target.value)}
          >
            <option value="">Без договора</option>
            {src.contracts.map((c) => (
              <option key={c.id} value={c.id}>
                {c.number} · {c.opponent}
              </option>
            ))}
          </select>
        </label>
        <label>
          Претензия
          <select
            value={form.claim || ""}
            onChange={(e) => {
              const p = src.claims.find((x) => x.id === e.target.value);
              connect(src, p?.contract || form.contract || "", p?.id);
            }}
          >
            <option value="">Без претензии</option>
            {src.claims
              .filter((x) => !form.contract || x.contract === form.contract)
              .map((x) => (
                <option value={x.id} key={x.id}>
                  {x.number} · {x.subject}
                </option>
              ))}
          </select>
        </label>
        <label>
          Компания группы
          <select
            value={form.entity || ""}
            onChange={(e) => change({ entity: e.target.value })}
          >
            <option value="">Не выбрана</option>
            {options(reg.entities)}
          </select>
        </label>
        <label>
          Головное дело
          <select
            value={form.parent || ""}
            onChange={(e) => change({ parent: e.target.value })}
          >
            <option value="">Самостоятельное</option>
            {reg.items
              .filter((x) => x.id !== item?.id)
              .map((x) => (
                <option key={x.id} value={x.id}>
                  {label(x)}
                </option>
              ))}
          </select>
        </label>
        {input("subject", "Предмет *")}
        {input("opponent", "Оппонент *")}
        {input("category", "Категория", categories)}
        {input("side", "Наша роль", sides)}
        {input("number", "Номер в суде")}
        {input("court", "Суд")}
        {input("judge", "Судья")}
        {input("stage", "Стадия", stages)}
        {input("amount", "Сумма требований")}
        {input("currency", "Валюта", ["RUB", "CNY", "USD", "EUR", "KGS"])}
        {input("risk", "Риск", ["Не оценён", "Низкий", "Средний", "Высокий"])}
        {input("next_action", "Следующее действие")}
        {["owner", "lead"].map((k, i) => (
          <label key={k}>
            {i ? "Руководитель для эскалации" : "Ответственный"}
            <select
              value={form[k] || ""}
              onChange={(e) => change({ [k]: e.target.value })}
            >
              {i === 1 && <option value="">Ответственный</option>}
              {options(lawyers)}
            </select>
          </label>
        ))}
        {input("privacy", "Доступ", [
          "Обычный",
          "Ограниченный",
          "Конфиденциальный",
          "Особый",
        ])}
      </div>
      <p className="muted">
        {
          {
            Обычный:
              "Все юристы и ЗГД; ФД и КД видят обзор и сумму. Возможен ИИ.",
            Ограниченный: "Только команда и ЗГД, обзор по списку. ИИ выключен.",
            Конфиденциальный:
              "Только команда и ЗГД. Без обзора, внешнего ИИ и общих задач.",
            Особый:
              "Только перечисленные юристы и руководители. ЗГД без назначения не получает доступ и эскалацию.",
          }[String(form.privacy)]
        }
      </p>
      {["team", "readers"].map((k) => (
        <details key={k}>
          <summary>
            {k === "team"
              ? "Дополнительные юристы"
              : "Обзор без документов и сумм"}{" "}
            ({form[k].length})
          </summary>
          <div className="sd-grid">
            {(k === "team" ? lawyers : reg.people).map((p) => (
              <label key={p.id}>
                <input
                  type="checkbox"
                  checked={form[k].includes(p.id)}
                  onChange={(e) =>
                    change({
                      [k]: e.target.checked
                        ? [...form[k], p.id]
                        : form[k].filter((x: string) => x !== p.id),
                    })
                  }
                />
                {p.name}
              </label>
            ))}
          </div>
        </details>
      ))}
      <label>
        Суть и позиция
        <textarea
          rows={4}
          value={form.summary || ""}
          onChange={(e) => change({ summary: e.target.value })}
        />
      </label>
      {message}
      <div className="sd-bar">
        <button
          className="btn"
          disabled={busy || !form.subject?.trim() || !form.opponent?.trim()}
          onClick={save}
        >
          {item ? "Сохранить" : "Подтвердить и зарегистрировать"}
        </button>
        <button
          className="btn ghost"
          onClick={() => (close ? close() : nav(home))}
        >
          Отмена
        </button>
      </div>
    </>
  );
}
