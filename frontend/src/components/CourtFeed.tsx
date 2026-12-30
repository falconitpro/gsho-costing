import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, fmtDate } from "../api";
import { askConfirm, askPrompt } from "./Dialogs";

type D = Record<string, any>;
const root = "/api/legal/court-feed/";
const dt = (v: string) =>
  v
    ? new Date(v).toLocaleString("ru-RU", { timeZone: "Europe/Moscow" })
    : "нет";
const external = (url: string, name: string) => (
  <a href={url} target="_blank" rel="noreferrer">
    {name} ↗
  </a>
);
const options = (o: D) =>
  Object.keys(o).map((k) => (
    <option key={k} value={k}>
      {o[k]}
    </option>
  ));
const strings = (items: string[]) =>
  items.map((k) => <option key={k}>{k}</option>);

function useData(path: string) {
  const [info, set] = useState<D>(),
    [err, fail] = useState(""),
    [busy, wait] = useState(false);
  async function reload() {
    set(await api.get<D>(path));
  }
  async function run(fn: () => Promise<unknown>) {
    if (busy) return;
    fail("");
    wait(true);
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
    info,
    reload,
    run,
    busy,
    msg: err ? (
      <div role="alert" className="alert error">
        {err}
      </div>
    ) : busy ? (
      <div role="status">Проверяем данные…</div>
    ) : null,
  };
}

export function CourtInbox() {
  const { info: list, msg } = useData(root + "inbox/all");
  return (
    <>
      <h2>На сверке {list?.length || ""}</h2>
      {msg}
      {list && !list.length && (
        <p>Нет нерассмотренных сведений и ошибок подписок.</p>
      )}
      {list?.map((x: D) => (
        <div key={x.id} className="sd-line">
          <Link to={"/legal?tab=courts&case=" + x.cid + "&monitor=1"}>
            {x.number || "Открыть дело"}
          </Link>{" "}
          · {dt(x.checked || x.at)} МСК · {x.error || x.title}
        </div>
      ))}
    </>
  );
}

export function CourtFeed({
  monitor,
  item,
  refresh,
}: {
  monitor: boolean;
  item: D;
  refresh: () => Promise<void>;
}) {
  const path = root + item.id;
  const { info: w, reload, run, busy, msg } = useData(path);
  const [url, setURL] = useState(""),
    [all, showAll] = useState(false);
  const [s, search] = useState<D>({
      group: "arbitral",
      q: "",
      topic: "po-dogovoru-postavki",
      page: 1,
    }),
    [results, showResults] = useState<D>(),
    [list, showList] = useState<D>();
  const [act, setAct] = useState<D>(),
    [view, expand] = useState<D>(),
    [mode, choose] = useState("Сопоставить"),
    [q, ask] = useState(""),
    [ids, pick] = useState<string[]>([]),
    [answer, show] = useState<D>();
  if (!w) return msg;
  const rows: D[] = w.rows;
  const subscriptions = rows.filter((r) => r.kind === "watch");
  const signals = rows.filter(
    (r) => r.kind === "signal" && (all || r.state === "На сверке"),
  );
  const acts = rows.filter(
    (r) => r.kind === "act" && (all || r.state !== "Скрыто"),
  );
  async function update() {
    await Promise.all([reload(), refresh()]);
  }
  function sub(action: string, id = "", target = "") {
    void run(async () => {
      if (
        action === "start" &&
        !(await askConfirm(
          target
            ? "Проверять эту открытую страницу каждые шесть часов? Источник получит запрос по указанной ссылке."
            : "Сопоставлять номер дела с уведомлениями домена arbitr.ru в подключённой почте CRM? Текст писем и вложения в дело не попадут.",
        ))
      )
        return;
      if (
        action === "stop" &&
        !(await askConfirm("Отключить регулярную проверку этого источника?"))
      )
        return;
      await api.post(path + "/watch", {
        action,
        id,
        url: target,
        consent: true,
      });
      setURL("");
      await update();
    });
  }
  function preview(link: string) {
    void run(async () => {
      if (
        !(await askConfirm(
          "Запросить опубликованный текст решения у СудАкт? Материалы дела не передаются.",
        ))
      )
        return;
      const result = await api.post<D>(path + "/preview", {
        url: link,
        consent: true,
      });
      setAct(result);
      showList(undefined);
    });
  }
  if (monitor)
    return (
      <>
        <div className="sd-bar">
          <h2>Мониторинг</h2>
          {external("https://kad.arbitr.ru/", "КАД")}
          {external("https://guard.arbitr.ru/", "Электронный страж")}
          {external("https://sudrf.ru/", "ГАС «Правосудие»")}
          {external("https://bankrot.fedresurs.ru/", "ЕФРСБ")}
          {external("https://fssp.gov.ru/iss/ip/", "ФССП")}
        </div>
        {w.external ? (
          <details
            className="sd-note"
            open={!subscriptions.length || undefined}
          >
            <summary>
              Подключить источник ·{" "}
              {item.number || "сначала укажите номер дела"}
            </summary>
            <p>
              Только открытые страницы. КАД и сайты судов могут требовать
              браузер. Для СудАкт проверяется конкретный акт, не всё дело.
            </p>
            <div className="sd-bar">
              <input
                type="search"
                aria-label="Ссылка на источник"
                placeholder="Карточка КАД, sudrf.ru или акт СудАкт"
                value={url}
                onChange={(e) => setURL(e.target.value)}
              />
              <button
                className="btn"
                disabled={busy || !url.trim() || !item.number}
                onClick={() => sub("start", "", url.trim())}
              >
                Подключить страницу
              </button>
            </div>
            <p>
              Для арбитража оформите подписку в «Электронном страже» на
              подключённый к CRM ящик. Каждые 15 минут проверяются новые
              уведомления по номеру дела. Подписка на сайте суда автоматически
              не создаётся.
            </p>
            <button
              disabled={busy || !item.number}
              className="btn ghost"
              onClick={() => sub("start")}
            >
              Проверять входящие уведомления
            </button>
          </details>
        ) : (
          <p>Мониторинг доступен для обычных активных дел, кроме трудовых.</p>
        )}
        {msg}
        {subscriptions.map((x) => (
          <div className="sd-line" key={x.id}>
            <b>{x.url ? external(x.url, x.title) : x.title}</b> · {x.number} ·{" "}
            {x.state}
            <div>
              Последняя успешная проверка: {dt(x.success)} · следующая:{" "}
              {dt(x.next)} МСК
            </div>
            {x.error && <div className="sd-red">{x.error}</div>}
            {x.state === "Включено" && (
              <div className="sd-bar">
                <button
                  disabled={busy}
                  className="btn ghost"
                  onClick={() => sub("check", x.id)}
                >
                  Проверить сейчас
                </button>
                <button
                  disabled={busy}
                  className="btn ghost"
                  onClick={() => sub("stop", x.id)}
                >
                  Остановить
                </button>
              </div>
            )}
          </div>
        ))}
        <div className="sd-bar">
          <h3>Сведения из источников · {signals.length}</h3>
          <label>
            <input
              type="checkbox"
              checked={all}
              onChange={(e) => showAll(e.target.checked)}
            />
            Включая рассмотренные
          </label>
        </div>
        {signals.map((x) => (
          <div className="sd-line" key={x.id}>
            <b>{x.state}</b> · {x.initial ? "Первая сверка" : "Изменение"} ·{" "}
            {dt(x.at)} МСК ·{" "}
            {x.url
              ? external(x.url, "Оригинал")
              : external("https://kad.arbitr.ru/", "Проверить в КАД")}
            <p>{x.title}</p>
            {x.state === "На сверке" ? (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const v = Object.fromEntries(new FormData(e.currentTarget));
                  void run(async () => {
                    const rejected = v.action === "Отклонить";
                    if (!rejected && !v.day)
                      throw new Error("Укажите проверенную дату");
                    if (
                      !(await askConfirm(
                        rejected
                          ? "Отклонить находку?"
                          : "Данные проверены по первоисточнику? Добавить событие в дело?",
                      ))
                    )
                      return;
                    await api.post(path + "/signals/" + x.id, {
                      ...v,
                      day: v.day || null,
                      confirmed: true,
                    });
                    await update();
                  });
                }}
              >
                <div className="sd-grid">
                  <label>
                    Действие
                    <select name="action">
                      {strings(["Событие", "Заседание", "Срок", "Отклонить"])}
                    </select>
                  </label>
                  <label>
                    Проверенная дата
                    <input type="date" name="day" />
                  </label>
                  <label>
                    Время контроля, МСК
                    <input
                      type="time"
                      name="hour"
                      required
                      defaultValue="17:00"
                    />
                  </label>
                </div>
                <div className="sd-bar">
                  <input
                    required
                    name="note"
                    type="search"
                    placeholder="Суть и основание решения"
                    aria-label="Суть и основание решения"
                  />
                  <button className="btn ghost" disabled={busy}>
                    Подтвердить
                  </button>
                </div>
              </form>
            ) : (
              <p>
                {x.action} · {x.review}
              </p>
            )}
          </div>
        ))}
      </>
    );
  const change = (data: D) => search({ ...s, ...data });
  const patch = (data: D) => setAct({ ...act, ...data });
  function mark(r: D, hide = false) {
    void run(async () => {
      const note = await askPrompt(
        hide ? "Основание исключения" : "Вывод для позиции по делу",
        r.note,
      );
      if (note === null) return;
      await api.post(path + "/acts/" + r.id, {
        revision: r.revision,
        note,
        rating: hide ? "Скрыто" : r.rating || "Не оценено",
      });
      pick(ids.filter((x) => x !== r.id));
      await update();
    });
  }
  return (
    <>
      <div className="sd-bar">
        <h2>Судебная практика</h2>
        <button
          className="btn ghost"
          onClick={() =>
            setAct({ url: "", text: "", title: "", partial: true })
          }
        >
          Добавить акт
        </button>
      </div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () =>
            showResults(await api.post<D>(path + "/search", s)),
          );
        }}
      >
        <div className="sd-bar">
          <input
            type="search"
            placeholder="Тема, номер, норма или слова из текста"
            aria-label="Поиск практики"
            value={s.q}
            onChange={(e) => change({ q: e.target.value })}
          />
          <button disabled={busy} className="btn">
            Найти аналоги
          </button>
        </div>
        <details>
          <summary>Фильтры по датам, оценке и суду</summary>
          <div className="sd-grid">
            <label>
              С даты
              <input
                type="date"
                onChange={(e) => change({ start: e.target.value || null })}
              />
            </label>
            <label>
              По дату
              <input
                type="date"
                onChange={(e) => change({ end: e.target.value || null })}
              />
            </label>
            <label>
              Наша оценка
              <select onChange={(e) => change({ rating: e.target.value })}>
                <option value="">Все</option>
                {strings(w.ratings)}
              </select>
            </label>
            <label>
              Раздел СудАкт
              <select
                value={s.group}
                onChange={(e) => change({ group: e.target.value })}
              >
                {options(w.groups)}
              </select>
            </label>
          </div>
        </details>
      </form>
      {results && (
        <div className="sd-note">
          В доступных делах: {results.items.length}. Сначала больше совпадений
          по словам.{" "}
          {results.url && external(results.url, "Искать этот запрос на СудАкт")}
          {results.items.map((r: D) => (
            <div key={r.id} className="sd-line">
              {external(r.url, r.title)} · {r.state} · совпадений: {r.score}{" "}
              {r.cid === item.id ? (
                "В подборке"
              ) : (
                <button
                  className="btn ghost"
                  onClick={() =>
                    run(async () => {
                      const v = await api.get<D>(
                        root + r.cid + "/acts/" + r.id,
                      );
                      setAct({
                        ...v,
                        note: "",
                        rating: "Не оценено",
                        confirmed: false,
                      });
                    })
                  }
                >
                  Взять текст на сверку
                </button>
              )}
            </div>
          ))}
        </div>
      )}
      {w.external ? (
        <details>
          <summary>Подборки СудАкт и загрузка решения</summary>
          <div className="sd-bar">
            <select
              aria-label="Тема практики"
              value={s.topic}
              onChange={(e) => change({ topic: e.target.value, page: 1 })}
            >
              {options(w.topics)}
            </select>
            <label>
              Страница
              <input
                type="number"
                min={1}
                max={50}
                value={s.page}
                onChange={(e) => change({ page: Number(e.target.value) })}
              />
            </label>
            <button
              className="btn ghost"
              disabled={busy}
              onClick={() =>
                run(async () =>
                  showList(
                    await api.post<D>(path + "/search", {
                      topic: s.topic,
                      page: s.page,
                      external: true,
                      consent: true,
                    }),
                  ),
                )
              }
            >
              Загрузить подборку с СудАкт
            </button>
          </div>
          {list && (
            <>
              {external(list.url, "Страница подборки")}
              {list.items.map((r: D) => (
                <div className="sd-line" key={r.url}>
                  {external(r.url, r.title)} · {r.group}
                  <details>
                    <summary>Фрагмент</summary>
                    <p>{r.excerpt}</p>
                  </details>
                  <button
                    className="btn ghost"
                    disabled={busy}
                    onClick={() => preview(r.url)}
                  >
                    Загрузить текст
                  </button>
                </div>
              ))}
            </>
          )}
          <div className="sd-bar">
            <input
              type="search"
              placeholder="Ссылка на опубликованный акт СудАкт"
              value={url}
              onChange={(e) => setURL(e.target.value)}
            />
            <button
              className="btn ghost"
              disabled={!url || busy}
              onClick={() => preview(url)}
            >
              По ссылке
            </button>
          </div>
        </details>
      ) : (
        <p>Внешний поиск и ИИ отключены для этого дела.</p>
      )}
      {msg}
      {act && (
        <form
          className="sd-note"
          onSubmit={(e) => {
            e.preventDefault();
            void run(async () => {
              if (
                !(await askConfirm(
                  "Ссылка, реквизиты и фрагмент проверены? Сохранить в подборке этого дела?",
                ))
              )
                return;
              await api.post(path + "/acts", {
                ...act,
                day: act.day || null,
                confirmed: true,
              });
              setAct(undefined);
              await update();
            });
          }}
        >
          <h3>Сверка с первоисточником</h3>
          <div className="sd-grid">
            {[
              ["title", "Наименование акта"],
              ["court", "Суд"],
              ["number", "Номер дела"],
              ["day", "Дата акта"],
              ["url", "Ссылка на СудАкт, КАД или sudrf.ru"],
              ["tags", "Нормы и темы"],
            ].map(([k, t]) => (
              <label key={k}>
                {t}
                <input
                  type={k === "day" ? "date" : k === "url" ? "url" : "text"}
                  required={["title", "url"].includes(k)}
                  value={act[k] || ""}
                  onChange={(e) => patch({ [k]: e.target.value })}
                />
              </label>
            ))}
            <label>
              Оценка
              <select
                value={act.rating || w.ratings[0]}
                onChange={(e) => patch({ rating: e.target.value })}
              >
                {strings(w.ratings)}
              </select>
            </label>
          </div>
          <label>
            Текст или точный фрагмент
            <textarea
              rows={8}
              required
              value={act.text}
              onChange={(e) => patch({ text: e.target.value, partial: true })}
            />
          </label>
          <label>
            <input
              type="checkbox"
              checked={!!act.partial}
              onChange={(e) => patch({ partial: e.target.checked })}
            />
            Неполный текст
          </label>
          <label>
            Применимость и отличия
            <textarea
              value={act.note || ""}
              onChange={(e) => patch({ note: e.target.value })}
            />
          </label>
          <div className="sd-bar">
            <button className="btn" disabled={busy}>
              Сохранить акт
            </button>
            <button
              type="button"
              className="btn ghost"
              onClick={() => setAct(undefined)}
            >
              Отмена
            </button>
          </div>
        </form>
      )}
      <div className="sd-bar">
        <h3>Подборка дела · {acts.length}</h3>
        <label>
          <input
            type="checkbox"
            checked={all}
            onChange={(e) => showAll(e.target.checked)}
          />
          Включая скрытые
        </label>
      </div>
      {acts.map((r) => (
        <div className="sd-line" key={r.id}>
          {w.external && r.state !== "Скрыто" && (
            <input
              type="checkbox"
              aria-label={"В сравнение: " + r.title}
              checked={ids.includes(r.id)}
              disabled={ids.length >= 5 && !ids.includes(r.id)}
              onChange={(e) =>
                pick(
                  e.target.checked
                    ? [...ids, r.id]
                    : ids.filter((x) => x !== r.id),
                )
              }
            />
          )}
          {external(r.url, r.title)} · {r.state}{" "}
          {r.partial ? " · фрагмент" : ""} {r.day && fmtDate(r.day)} {r.court}{" "}
          {r.tags}
          {r.note && <p>{r.note}</p>}
          <div className="sd-bar">
            <button
              className="btn ghost"
              onClick={() =>
                run(async () =>
                  expand(
                    view?.id === r.id
                      ? undefined
                      : await api.get<D>(path + "/acts/" + r.id),
                  ),
                )
              }
            >
              Текст
            </button>
            <form
              className="sd-bar"
              onSubmit={(e) => {
                e.preventDefault();
                mark({
                  ...r,
                  rating: new FormData(e.currentTarget).get("rating"),
                });
              }}
            >
              <select
                aria-label="Новая оценка"
                name="rating"
                defaultValue={r.state}
              >
                {strings(w.ratings)}
              </select>
              <button disabled={busy} className="btn ghost">
                {r.state === "Скрыто" ? "Вернуть" : "Оценить"}
              </button>
            </form>
            {r.state !== "Скрыто" && (
              <button
                className="btn ghost"
                disabled={busy}
                onClick={() => mark(r, true)}
              >
                Скрыть
              </button>
            )}
          </div>
          {view?.id === r.id && <p>{view?.text}</p>}
        </div>
      ))}
      {w.external && !!acts.length && (
        <div className="sd-note">
          <h3>Сравнение с ИИ · выбрано {ids.length} из 5</h3>
          <label>
            Задача
            <select value={mode} onChange={(e) => choose(e.target.value)}>
              {strings(w.modes)}
            </select>
          </label>
          <label>
            Обезличенная позиция и вопрос
            <textarea value={q} onChange={(e) => ask(e.target.value)} />
          </label>
          <button
            className="btn"
            disabled={busy || !ids.length || q.trim().length < 3}
            onClick={() =>
              run(async () => {
                if (
                  await askConfirm(
                    "В выбранных текстах и вопросе нет персональных и закрытых данных? Передать их настроенной модели?",
                  )
                )
                  show(
                    await api.post<D>(path + "/compare", {
                      ids,
                      question: q,
                      mode,
                      consent: true,
                    }),
                  );
              })
            }
          >
            Сравнить позиции
          </button>
          {answer && (
            <>
              <p>
                Черновик. Сверьте последующие инстанции и актуальность норм.{" "}
                {answer.partial && "Использованы фрагменты."}
              </p>
              <p>{answer.answer}</p>
              {answer.acts.map((a: D, i: number) => (
                <p key={a.id}>
                  [А{i + 1}] {external(a.url, a.title)}
                </p>
              ))}
              {answer.quotes.map((v: D, i: number) => (
                <p key={i}>
                  [{v.source}] «{v.quote}»
                </p>
              ))}
              {!answer.quotes.length && (
                <b>Дословные цитаты не подтверждены.</b>
              )}
            </>
          )}
        </div>
      )}
    </>
  );
}
