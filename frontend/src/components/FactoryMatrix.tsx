import { useEffect, useState, useRef } from "react";
import ModelSelection from "./ModelSelection";
import { api } from "../api";
import { askConfirm } from "./Dialogs";
import type { Position, Overview, DraftBuffer, Preview } from "./TechnicalFlow";
import "./tech-work.css";

type Cell = {
  flagged?: boolean;
  conflict: boolean;
  value: string;
  file: string;
  evidence: string;
  state: string;
  label: string;
  previous?: { value: string; file: string };
  round: number;
};
type Bid = {
  delta?: { cost?: number; time?: number; unit?: string; matched?: number; incomparable?: boolean };
  id: string;
  name: string;
  model: string;
  reserve: boolean;
  rounds: number;
  site: Partial<Card>;
  duration: string;
  price?: { amount: number; currency: string; basis: string };
  stats: Record<string, number>;
  cells: Record<string, Cell>;
};
type Check = Preview;
const signed = (n: number) => n.toLocaleString("ru-RU", { signDisplay: "exceptZero", maximumFractionDigits: 2 });
type Card = { maker: string; brand: string; country: string; site: string };
const labels = {
  maker: "Изготовитель",
  brand: "Торговая марка",
  country: "Страна производства",
  site: "Производственная площадка",
};
type Props = {
  base: string;
  desk: Overview;
  p: Position;
  blocked: boolean;
  buffers: Map<string, DraftBuffer>;
  markDraft: (value: boolean) => void;
  refresh: () => Promise<void>;
  run: (task: () => Promise<unknown>, message?: string) => void;
  inspect: (name: string) => void;
};

export default function FactoryMatrix({
  base,
  desk,
  p,
  blocked,
  refresh,
  run,
  inspect,
  buffers,
  markDraft,
}: Props) {
  const url = base + "/" + p.id;
  const [bids, set] = useState<Bid[]>([]);
  const [error, fail] = useState("");
  const [mode, filter] = useState("Все");
  const [query, find] = useState("");
  const [fid, choose] = useState("");
  const [maker, plant] = useState("");
  const [model, name] = useState("");
  const [card, fill] = useState<Card>();
  const invite = useRef<HTMLDetailsElement>(null);
  const cacheKey = p.id + ":" + p.revision + ":6";
  const [target, select] = useState(() => buffers.get(cacheKey)?.target || "");
  const [follow, repeat] = useState(() => buffers.get(cacheKey)?.follow || false);
  const [file, pick] = useState<File | undefined>(() => buffers.get(cacheKey)?.answerFile);
  const [check, preview] = useState<Check | undefined>(() => buffers.get(cacheKey)?.preview);
  useEffect(() => {
    if (file && target)
      buffers.set(cacheKey, {
        answerFile: file,
        target,
        follow,
        preview: check,
        text: "",
        items: [],
        scans: [],
        files: [],
        report: "",
      });
    else buffers.delete(cacheKey);
    markDraft(buffers.size > 0);
  }, [cacheKey, file, target, follow, check, buffers, markDraft]);
  const [confirm, ask] = useState("");
  const edit = desk.editable && !blocked && !file;
  const lead = edit && desk.director;
  useEffect(() => {
    let live = true;
    api
      .get<Bid[]>(url + "/comparison?revision=" + p.revision)
      .then((b) => {
        if (live) set(b);
      })
      .catch((e) => {
        if (live) fail(e.message);
      });
    return () => {
      live = false;
    };
  }, [url, p.revision]);
  useEffect(() => {
    let live = true;
    fill(undefined);
    if (maker)
      api
        .get<Card>(base + "/factory/" + maker)
        .then((c) => {
          if (live) fill(c);
        })
        .catch((e) => {
          if (live) fail(e.message);
        });
    return () => {
      live = false;
    };
  }, [base, maker]);
  if (error) return <p role="alert">{error}</p>;
  if (!bids.length) return <p role="status">Сопоставляем ответы…</p>;
  const command = (action: string, recipient: string, extra: object = {}) =>
    run(async () => {
      await api.post(url, { revision: p.revision, action, recipient, ...extra });
      await refresh();
    }, "Сравнение обновлено. Коммерческий расчёт не изменён.");
  const upload = (token = "") =>
    run(
      async () => {
        if (!file) return;
        const data = await api.upload<Check>(url + "/answer", file, {
          factory: target,
          revision: String(p.revision),
          follow: String(follow),
          detect: String(!token),
          apply: token,
        });
        if (token) {
          buffers.delete(cacheKey);
          markDraft(buffers.size > 0);
          await refresh();
        } else {
          repeat(!!data.follow);
          preview(data);
        }
      },
      token ? "Ответ сохранён для выбранного завода." : "",
    );
  const options = desk.factories.map((f) => (
    <option key={f.id} value={f.id}>
      {f.name}
    </option>
  ));
  const visible = (p.data?.rows || []).filter((r) => {
    if (r.internal) return false;
    const cells = bids.map((b) => b.cells[r.key]);
    return (
      [r.name, r.requirement, r.section, ...cells.map((c) => c.value)]
        .join(" ")
        .toLowerCase()
        .includes(query.trim().toLowerCase()) &&
      (mode === "Все" ||
        (mode === "Критичные" && r.critical) ||
        cells.some((c) =>
          mode === "Отклонения"
            ? c.state === "diff"
            : mode === "Без подтверждения"
              ? ["missing", "verify"].includes(c.state)
              : mode === "Изменилось"
                ? !!c.previous
                : mode === "Противоречия"
                  ? c.conflict || c.flagged
                  : ["blocked", "review"].includes(c.state),
        ))
    );
  });
  return (
    <section className="tw">
      <div className="bhline">
        <b>Сравнение заводов · {p.model}</b>
        <span>В сверку и документы входит только основной завод. Выбор не меняет закупочную цену.</span>
      </div>
      {blocked && <p className="bhmsg">Завершите разбор или отмените несохранённые изменения.</p>}
      {p.data?.rows.some((r) => r.warning) && (
        <p className="bhmsg">Перед выгрузкой проверьте спорные требования в разделе «Запрос заводу».</p>
      )}
      {edit && (
        <ModelSelection
          url={url + "/shortlist?revision=" + p.revision}
          existing={bids.map((b) => b.id)}
          apply={(c) => {
            choose(c.id);
            if (maker !== c.maker) fill(undefined);
            plant(c.maker);
            name(c.model);
            if (invite.current) {
              invite.current.open = true;
              invite.current.scrollIntoView({ block: "center" });
            }
          }}
        />
      )}
      {edit && (
        <details className="bhsection" ref={invite}>
          <summary>Добавить завод к этому ТЗ</summary>
          <div className="twform">
            <label>
              Адресат
              <select
                value={fid}
                onChange={(e) => {
                  choose(e.target.value);
                  plant(e.target.value);
                }}
              >
                <option value="">Выберите завод</option>
                {desk.factories
                  .filter((f) => !bids.some((b) => b.id === f.id))
                  .map((f) => (
                    <option key={f.id} value={f.id}>
                      {f.name}
                    </option>
                  ))}
              </select>
            </label>
            <label>
              Карточка изготовителя
              <select value={maker} onChange={(e) => plant(e.target.value)}>
                <option value="">По адресату</option>
                {options}
              </select>
            </label>
            <label>
              Модель завода
              <input placeholder="Если известна" value={model} onChange={(e) => name(e.target.value)} />
            </label>
            {card &&
              (Object.keys(labels) as (keyof Card)[]).map((k) => (
                <label key={k}>
                  {labels[k]}
                  <input value={card[k] || ""} onChange={(e) => fill({ ...card, [k]: e.target.value })} />
                </label>
              ))}
          </div>
          <button
            className="bhmain"
            disabled={!fid || !card}
            title={
              !fid
                ? "Выберите адресата"
                : !card
                  ? "Выберите изготовителя и дождитесь загрузки карточки"
                  : undefined
            }
            onClick={() =>
              command("invite", fid, {
                manufacturer: maker,
                final: model,
                details: card && { maker: card.maker, brand: card.brand, site: card.site, country: card.country },
              })
            }
          >
            Добавить без переноса ответов
          </button>
        </details>
      )}
      {bids.length > 1 && (
        <small>
          Разницы указаны относительно основного завода. Закупка за {p.qty} шт. без опций и логистики сравнивается
          только при одинаковых валюте и базисе. Сроки сравниваются в одинаковых единицах. Решение остаётся за КД
          или ЗГД.
        </small>
      )}
      <div className="twstrip">
        {bids.map((b, i) => {
          const n = b.stats;
          return (
            <article key={b.id} className={i ? "" : "twprimary"}>
              <small>
                {!i ? "Основной" : b.reserve ? "Резерв" : "Вариант"} · раунд {b.rounds}
              </small>
              <h3>{b.name}</h3>
              <b>{b.model}</b>
              <div>Изготовление: {b.duration || "срок не указан"}</div>
              {b.price && (
                <div>
                  Закупка за шт. · {b.price.amount.toLocaleString("ru-RU")} {b.price.currency} {b.price.basis}
                </div>
              )}
              <p>
                Соответствие{" "}
                <strong>{n.requirements ? Math.round((n.matched * 100) / n.requirements) + "%" : "нет ТЗ"}</strong>{" "}
                · {n.matched} из {n.requirements}
              </p>
              <progress value={n.confirmed} max={n.total} />
              Подтверждено {n.confirmed} из {n.total}
              <div className={n.critical + n.other ? "twdiff" : ""}>
                Отклонения: {n.critical} крит. · {n.other} проч.
              </div>
              {n.empty > 0 && <div>Нет ответа: {n.empty}</div>}
              {!!n.unresolved && <div>Критичные без оценки: {n.unresolved}</div>}
              {!!n.conflicts && <div>Сверить противоречия: {n.conflicts}</div>}
              {i > 0 && b.delta && (
                <div className="bhbrief">
                  <b>К основному варианту</b>
                  <div>Совпадения: {signed(b.delta.matched || 0)}</div>
                  {b.delta.cost !== undefined ? (
                    <div>
                      Закупка: {signed(b.delta.cost)} {b.price?.currency}
                    </div>
                  ) : b.delta.incomparable ? (
                    <div>Цены несопоставимы</div>
                  ) : b.price ? (
                    <div>Нет пары цен</div>
                  ) : null}
                  <div>
                    {b.delta.time !== undefined
                      ? "Срок: " + signed(b.delta.time) + " " + b.delta.unit
                      : "Нет сопоставимых сроков"}
                  </div>
                </div>
              )}
              <p>
                {b.site.site
                  ? "Площадка на проверке ЗГД"
                  : n.critical || n.unresolved || n.conflicts
                    ? "Сначала проверьте технические риски"
                    : n.pending
                      ? "Не готово к КП: " + n.pending
                      : "Технические данные готовы"}
              </p>
              {b.site.site && desk.gd && edit && (
                <details>
                  <summary>Реквизиты изготовителя</summary>
                  {b.site.maker} · {b.site.country} · {b.site.site}
                  <button onClick={() => command("site", b.id, { kind: "approve" })}>
                    Подтвердить в карточке
                  </button>
                </details>
              )}
              {!blocked && (
                <div className="bhline">
                  {(b.rounds || Object.values(b.cells).some((c) => c.value) ? [false, true] : [false]).map((f) => (
                    <button
                      key={String(f)}
                      disabled={!!p.data?.rows.some((r) => r.warning || r.translation) || (f && !n.clarify)}
                      title={
                        p.data?.rows.some((r) => r.warning || r.translation)
                          ? "Проверьте требования и перевод в разделе «Запрос заводу»"
                          : f && !n.clarify
                            ? "Нет строк для уточнения"
                            : undefined
                      }
                      onClick={async () =>
                        (!p.data?.untranslated ||
                          (await askConfirm(
                            "В полном запросе есть строки без перевода: " + p.data.untranslated + ". Продолжить?",
                            { title: "Перевод не завершён", ok: "Скачать с пропусками", cancel: "Не скачивать" },
                          ))) &&
                        run(() =>
                          api.download(url + "/rfq?factory=" + b.id + "&revision=" + p.revision + "&follow=" + f),
                        )
                      }
                    >
                      {f ? "Дозапрос · " + n.clarify : "Запрос"}
                    </button>
                  ))}
                  {edit && (
                    <button
                      className="bhmain"
                      onClick={() => {
                        select(b.id);
                        repeat(false);
                        pick(undefined);
                        preview(undefined);
                        ask("");
                      }}
                    >
                      Загрузить ответ
                    </button>
                  )}
                </div>
              )}
              {lead && i > 0 && (
                <div className="bhline">
                  <button
                    onClick={() => {
                      ask(b.id);
                      select("");
                    }}
                    disabled={!n.confirmed}
                    title={!n.confirmed ? "Сначала загрузите подтверждённый ответ этого завода" : undefined}
                  >
                    Сделать основным
                  </button>
                  <button aria-pressed={b.reserve} onClick={() => command("reserve", b.reserve ? "" : b.id)}>
                    {b.reserve ? "Снять резерв" : "В резерв"}
                  </button>
                </div>
              )}
            </article>
          );
        })}
      </div>
      {confirm && !file && (
        <div className="bhsection">
          <b>Переключить сверку на {bids.find((b) => b.id === confirm)?.name}?</b> Ответы прежнего завода останутся
          в сравнении. Визы между заводами не переносятся.
          <div className="bhline">
            <button className="bhmain" onClick={() => command("primary", confirm, { terms: true })}>
              Подтвердить выбор
            </button>
            <button onClick={() => ask("")}>Отмена</button>
          </div>
        </div>
      )}
      {target && (
        <div className="bhsection">
          <b>Ответ · {bids.find((b) => b.id === target)?.name}</b>
          <div className="bhline">
            <input
              key={target}
              type="file"
              aria-label="Ответ выбранного завода"
              accept=".xlsx"
              onChange={(e) => {
                pick(e.target.files?.[0]);
                preview(undefined);
              }}
            />
            {check && <span>{check.follow ? "Дозапрос" : "Основной запрос"}</span>}
            <button
              disabled={!file}
              title={!file ? "Выберите файл ответа завода" : undefined}
              onClick={() => upload()}
            >
              Проверить файл
            </button>
            {file && <span>{file.name}</span>}
            <button
              onClick={() => {
                select("");
                pick(undefined);
                preview(undefined);
              }}
            >
              Отмена
            </button>
          </div>
          {check && (
            <>
              <div className="bhchoices">
                {check.changes.map((c) => (
                  <p key={c.key}>
                    {c.name}: {c.previous || "—"} → {c.answer.value || "—"} ·{" "}
                    {c.answer.confirmed ? "подтверждено" : "уточнить"}
                  </p>
                ))}
              </div>
              <button className="bhmain" onClick={() => upload(check.token)}>
                Применить изменения · {check.changes.length}
              </button>
            </>
          )}
        </div>
      )}
      <div className="bhline">
        <input
          type="search"
          placeholder="Поиск по матрице"
          aria-label="Поиск в сравнении"
          value={query}
          onChange={(e) => find(e.target.value)}
        />
        {["Все", "Отклонения", "Критичные", "Без подтверждения", "Сверить", "Изменилось", "Противоречия"].map(
          (x) => (
            <button key={x} aria-pressed={mode === x} onClick={() => filter(x)}>
              {x}
            </button>
          ),
        )}
        <span>Строк: {visible.length}</span>
      </div>
      <div className="twscroll">
        <table>
          <thead>
            <tr>
              <th>Требование клиента</th>
              {bids.map((b) => (
                <th key={b.id}>{b.name}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {visible.map((r) => (
              <tr key={r.key}>
                <th>
                  <button className="twlink" onClick={() => inspect(r.name)}>
                    {r.name}
                  </button>
                  <div>
                    {r.requirement || "Не задано"} {r.unit}
                  </div>
                  {lead && r.requirement ? (
                    <label>
                      <input
                        type="checkbox"
                        checked={!!r.critical}
                        onChange={(e) => command("critical", "", { keys: [r.key], terms: e.target.checked })}
                      />
                      Критично
                    </label>
                  ) : r.critical ? (
                    "Критично"
                  ) : null}
                </th>
                {bids.map((b) => {
                  const c = b.cells[r.key];
                  return (
                    <td key={b.id} data-state={c.state}>
                      <b>{c.value || "—"}</b>
                      <div>{c.label}</div>
                      {c.conflict && <div>Проверить: изменено подтверждённое значение</div>}
                      {c.flagged && <div>Сверьте ТЗ, единицы и связанные параметры</div>}
                      {c.previous && (
                        <small>
                          Было: {c.previous.value || "—"} · {c.previous.file}
                        </small>
                      )}
                      {c.file && (
                        <details>
                          <summary>Источник · {c.round || "вручную"}</summary>
                          {c.file} · {c.evidence}
                        </details>
                      )}
                      {edit && ["review", "diff"].includes(c.state) && (
                        <details>
                          <summary>Уточнить у завода</summary>
                          <form
                            onSubmit={(e) => {
                              e.preventDefault();
                              command("decision", b.id, {
                                keys: [r.key],
                                kind: "alternative",
                                note: new FormData(e.currentTarget).get("question"),
                              });
                            }}
                          >
                            <textarea required name="question" aria-label="Вопрос заводу" maxLength={2000} />
                            <button>В дозапрос</button>
                          </form>
                        </details>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!visible.length && <p>Строк с такими условиями нет.</p>}
    </section>
  );
}
