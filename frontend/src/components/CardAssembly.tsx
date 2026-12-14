import { useRef, useState } from "react";
import { api } from "../api";
import { useUnsaved } from "../unsaved";
import "./card-assembly.css";

type Field = "requirement" | "hint" | "name" | "unit";
type Edit = { key: string; field: Field; value: string };
type Change = Omit<Edit, "value"> & { name: string; before: string; after: string; numbers: number[] };
type Row = {
  key: string;
  name: string;
  unit: string;
  section: string;
  numbers: number[];
  requirement: string;
  hint: string;
  editable: boolean;
  canHint: boolean;
  canName: boolean;
  canUnit: boolean;
  nameProposal: string;
  unitProposal: string;
  reason: string;
  source: string;
  suggestion: string;
  route: "internal" | "blocked" | "request";
};
export type RecordOfChanges = {
  changes: Change[];
  omitted: { name: string; no: number; value: string; replacement: string; reason: string }[];
};
type Plan = RecordOfChanges & {
  rows: Row[];
  token: string;
  profile: string;
  recipient: string;
  lostAnswers: number;
  lostDecisions: number;
  sourceCount: number;
  warnings: number;
};
const routes = { request: "В запрос", internal: "Внутри БХ", blocked: "Конфликт профиля" };
const fields = { requirement: "Требование", hint: "Подсказка", name: "Название", unit: "Единица измерения" };
export function Changes({ plan }: { plan: RecordOfChanges }) {
  return (
    <div className="baChanges">
      {plan.changes.map((c) => (
        <article key={c.key + c.field}>
          <div>
            <b>{c.name}</b>
            <small>
              {fields[c.field]} {c.numbers?.length ? " · № " + c.numbers.join(", ") : ""}
            </small>
          </div>
          <div>
            <small>Было</small>
            {c.before || "Не указано"}
          </div>
          <div>
            <small>Стало</small>
            <strong>{c.after}</strong>
          </div>
        </article>
      ))}
      {!!plan.omitted.length && (
        <details open>
          <summary>Не перенесены как подсказки · {plan.omitted.length}</summary>
          {plan.omitted.map((r, i) => (
            <article key={i}>
              <div>
                <b>
                  № {r.no} · {r.name}
                </b>
                <small>{r.reason}</small>
              </div>
              <div>
                <small>Было</small>
                {r.value}
              </div>
              <div>
                <small>Стало</small>
                <b>{r.replacement || "Не включено"}</b>
              </div>
            </article>
          ))}
        </details>
      )}
    </div>
  );
}

export default function CardAssembly({
  sourceNo,
  targetKey,
  url,
  revision,
  config,
  disabled,
  refresh,
  model,
}: {
  sourceNo?: number;
  targetKey?: string;
  url: string;
  revision: number;
  config?: object;
  disabled: string;
  refresh: () => Promise<void>;
  model: string;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const scroll = useRef<HTMLDivElement>(null);
  const [draft, set] = useState<Plan>();
  const [final, review] = useState<Plan>();
  const [edits, edit] = useState<Edit[]>([]);
  const [busy, wait] = useState(false);
  const [error, fail] = useState("");
  const [q, search] = useState("");
  const [filter, choose] = useState("");
  const [page, turn] = useState(0);
  const [discard, ask] = useState(false);
  const [ack, setAcknowledged] = useState(false);
  const fresh = !!config;
  const targeted = (r: Row) => (sourceNo !== undefined ? r.numbers.includes(sourceNo) : r.key === targetKey);
  useUnsaved(edits.length, "исправления технической карты");
  const body = { ...config, revision, mode: fresh ? "setup" : "correct" };
  const send = (changes: Edit[]) => api.post<Plan>(url + "/assembly", { ...body, edits: changes });
  const scrollTop = () => scroll.current?.scrollTo(0, 0);
  const reset = () => {
    choose("");
    search("");
    turn(0);
    scrollTop();
  };
  const close = () => {
    dialog.current?.close();
    edit([]);
    review(undefined);
    set(undefined);
    ask(false);
    fail("");
    setAcknowledged(false);
    reset();
  };
  const leave = () => {
    if (busy) return;
    if (edits.length) ask(true);
    else close();
  };
  async function request(stage: "open" | "review" | "save") {
    if (busy || disabled) return;
    wait(true);
    fail("");
    ask(false);
    setAcknowledged(false);
    try {
      if (stage === "open") {
        dialog.current?.showModal();
        const plan = await send([]);
        set(plan);
        choose(
          plan.rows.some(targeted)
            ? "target"
            : plan.rows.some((r) => r.reason || r.suggestion || r.unitProposal)
              ? "review"
              : "",
        );
      } else if (stage === "review") {
        const result = await send(edits);
        review(result);
        scrollTop();
      } else if (final && ack) {
        await api.post(url + "/assembly", { ...body, edits, terms: true, token: final.token });
        close();
        await refresh();
      }
    } catch (e) {
      fail((e as Error).message || "Не удалось подготовить карту");
    } finally {
      wait(false);
    }
  }
  const plan = final || draft;
  const rows = draft?.rows || [];
  const selected = (r: Row, field: Field) => edits.find((e) => e.key === r.key && e.field === field);
  const update = (r: Row, field: Field, value: string) => {
    const other = edits.filter((e) => e.key !== r.key || e.field !== field);
    edit(value === r[field] ? other : [...other, { key: r.key, field, value }]);
    fail("");
    ask(false);
  };
  const filters: [string, string, (r: Row) => boolean][] = [
    ["", "Все", () => true],
    ["review", "Проверить", (r) => !!r.reason || !!r.suggestion || !!r.unitProposal],
    ["source", "Из таблицы", (r) => !!r.numbers.length],
    ["internal", "Внутри БХ", (r) => r.route === "internal"],
    ["blocked", "Конфликты", (r) => r.route === "blocked"],
    ["selected", "С правками", (r) => edits.some((e) => e.key === r.key)],
  ];
  if (rows.some(targeted)) filters.unshift(["target", "Из очереди", targeted]);
  const visible = rows
    .filter(filters.find((x) => x[0] === filter)![2])
    .filter((r) =>
      [r.name, r.section, r.numbers.join(" "), r.unit, r.requirement, r.hint, r.source]
        .join(" ")
        .toLowerCase()
        .includes(q.trim().toLowerCase()),
    );
  const proposals = visible.filter((r) => r.editable && r.suggestion && !selected(r, "requirement"));
  const last = Math.max(0, Math.ceil(visible.length / 12) - 1),
    current = Math.min(page, last);
  const invalid =
    edits.some((e) => !e.value.trim() || e.value.trim() === rows.find((r) => r.key === e.key)?.[e.field]) ||
    edits.length > 500;
  const counts = plan?.rows || [];
  const changePage = (n: number) => {
    turn(n);
    scrollTop();
  };
  return (
    <>
      <button
        className={fresh ? "bhmain" : ""}
        title={disabled || undefined}
        disabled={!!disabled || busy}
        onClick={() => request("open")}
      >
        {fresh ? "Предпросмотр карты" : "Исправления · Было → Стало"}
      </button>
      <dialog
        className="baDialog"
        aria-label="Предпросмотр технической карты"
        ref={dialog}
        onCancel={(e) => {
          e.preventDefault();
          leave();
        }}
      >
        <div className="baLayout">
          <div className="baTop">
            <div>
              <h3>{final ? "Было → Стало" : fresh ? "Предпросмотр карты" : "Исправления карты"}</h3>
              <small>
                {[...new Set([model, plan?.profile, plan?.recipient].filter(Boolean))].join(" · ")}
              </small>
            </div>
            <button disabled={busy} onClick={leave}>
              Закрыть
            </button>
          </div>
          <div className="baScroll" ref={scroll}>
            <fieldset disabled={busy}>
              {plan && (
                <>
                  <div className="baStats">
                    <b>В запрос: {counts.filter((r) => r.route === "request").length}</b>
                    <span>Требований: {counts.filter((r) => r.requirement).length}</span>
                    <span>
                      Подсказок заводу: {counts.filter((r) => r.hint && r.route === "request").length}
                    </span>
                    <span>Внутри БХ: {counts.filter((r) => r.route === "internal").length}</span>
                  </div>
                  <p>
                    {fresh
                      ? "Подсказки не считаются ответами. Заводу нужно подтвердить все характеристики."
                      : "Правки действуют для всех заводов. Ответы по изменённым строкам потребуется получить заново."}{" "}
                    Исходная таблица не изменится. Письмо не отправляется.
                  </p>
                  {counts.some((r) => r.route === "blocked") && (
                    <p className="bhmsg">
                      Есть конфликт профиля. До его разрешения выгрузка запроса недоступна.
                    </p>
                  )}
                  {final ? (
                    <>
                      {fresh && revision > 0 && (
                        <p className="bhmsg">
                          Карта будет пересобрана из исходной таблицы. Прежние правки, сравнения заводов и
                          согласования останутся только в истории.
                        </p>
                      )}
                      {(final.lostAnswers > 0 || final.lostDecisions > 0) && (
                        <p className="bhmsg">
                          Только в истории останутся: ответов · {final.lostAnswers}, решений ·{" "}
                          {final.lostDecisions}.
                        </p>
                      )}
                      {final.warnings > 0 && (
                        <p>До выгрузки проверьте спорные требования: {final.warnings}.</p>
                      )}
                      <h4>Выбрано исправлений: {final.changes.length}</h4>
                      <Changes plan={final} />
                      {final.changes.some((c) => c.field === "unit") && (
                        <p className="bhmsg">
                          Единица поля изменена. Числа в требованиях и подсказках не пересчитываются
                          автоматически. Сверьте их с оригиналом.
                        </p>
                      )}
                      {final.rows
                        .filter((r) => r.reason && final.changes.some((c) => c.key === r.key))
                        .map((r) => (
                          <p key={r.key} className="bhmsg">
                            Проверьте после правки: {r.name} · {r.reason}
                          </p>
                        ))}
                      <details open={!edits.length}>
                        <summary>Итоговый состав карты · {counts.length}</summary>
                        {counts.map((r) => (
                          <p key={r.key}>
                            <b>{r.name}</b> {r.unit} · {r.requirement || "Без требования"}{" "}
                            {r.hint && " · Подсказка: " + r.hint} · {routes[r.route]}{" "}
                            {r.reason && " · " + r.reason}
                          </p>
                        ))}
                      </details>
                    </>
                  ) : (
                    <>
                      <div className="bhline">
                        {filters.map(([id, label, test]) => (
                          <button
                            key={id}
                            aria-pressed={filter === id}
                            onClick={() => {
                              choose(id);
                              turn(0);
                            }}
                          >
                            {label} · {rows.filter(test).length}
                          </button>
                        ))}
                      </div>
                      <div className="bhline">
                        <input
                          type="search"
                          aria-label="Поиск в составе карты"
                          placeholder="№, параметр или значение"
                          value={q}
                          onChange={(e) => {
                            search(e.target.value);
                            turn(0);
                          }}
                        />
                        {(filter || q) && <button onClick={reset}>Все строки</button>}
                        {!!proposals.length && (
                          <button
                            onClick={() =>
                              edit([
                                ...edits,
                                ...proposals.map((r) => ({
                                  key: r.key,
                                  field: "requirement" as const,
                                  value: r.suggestion,
                                })),
                              ])
                            }
                          >
                            Выбрать пересчёты по фильтру · {proposals.length}
                          </button>
                        )}
                      </div>
                      <small>
                        Введите проверенное значение, чтобы включить его в пакет. Пустая единица или название
                        не заполняются по догадке.
                      </small>
                      {!!plan.omitted.length && <Changes plan={plan} />}
                      {!visible.length && <p>Нет строк по этому фильтру.</p>}
                      {visible.slice(current * 12, current * 12 + 12).map((r) => (
                        <section key={r.key} className="baLine">
                          <div>
                            <small>
                              {r.numbers.length ? "№ " + r.numbers.join(", ") : "Профиль"} · {r.section}
                            </small>
                            <b>
                              {r.name} {r.unit}
                            </b>
                            <small>
                              {routes[r.route]} {r.source}
                            </small>
                            {r.reason && <p>{r.reason}</p>}
                          </div>
                          <div>
                            {(["name", "unit", "requirement", "hint"] as Field[])
                              .filter((field) =>
                                field === "name" ? r.canName : field === "unit" ? r.canUnit : !!r[field],
                              )
                              .map((field) => {
                                const patch = selected(r, field);
                                const proposal =
                                  field === "requirement"
                                    ? r.suggestion
                                    : field === "name"
                                      ? r.nameProposal
                                      : field === "unit"
                                        ? r.unitProposal
                                        : "";
                                return (
                                  <div key={field} className="baPair">
                                    <div>
                                      <small>{fields[field]} · Было</small>
                                      {r[field] || "Не указано"}
                                    </div>
                                    {(field === "requirement"
                                      ? r.editable
                                      : field === "hint"
                                        ? r.canHint
                                        : true) && (
                                      <div>
                                        <small>Стало</small>
                                        <textarea
                                          aria-label={fields[field] + ": " + r.name}
                                          rows={field === "unit" ? 1 : 2}
                                          maxLength={field === "name" ? 512 : field === "unit" ? 64 : 4000}
                                          value={patch?.value ?? r[field]}
                                          onChange={(e) => update(r, field, e.target.value)}
                                        />
                                        {patch ? (
                                          <button onClick={() => update(r, field, r[field])}>
                                            Отменить правку
                                          </button>
                                        ) : (
                                          proposal && (
                                            <button onClick={() => update(r, field, proposal)}>
                                              {field === "name"
                                                ? "По коду шаблона"
                                                : field === "unit"
                                                  ? "Из текста ТЗ"
                                                  : "Применить"}
                                              : {proposal}
                                            </button>
                                          )
                                        )}
                                      </div>
                                    )}
                                  </div>
                                );
                              })}
                            {!r.requirement && !r.hint && <small>Запросить у завода</small>}
                          </div>
                        </section>
                      ))}
                      {last > 0 && (
                        <div className="bhline">
                          <button disabled={!current} onClick={() => changePage(current - 1)}>
                            Назад
                          </button>
                          {current + 1} из {last + 1}
                          <button disabled={current === last} onClick={() => changePage(current + 1)}>
                            Далее
                          </button>
                        </div>
                      )}
                    </>
                  )}
                </>
              )}
            </fieldset>
          </div>
          <div className="baBottom">
            {error && <p role="alert">{error}</p>}
            {busy ? (
              <span role="status">Проверяем карту…</span>
            ) : discard ? (
              <div className="bhline">
                Отменить несохранённые правки?<button onClick={() => ask(false)}>Продолжить</button>
                <button onClick={close}>Отменить и закрыть</button>
              </div>
            ) : final ? (
              <div className="bhline">
                <button
                  onClick={() => {
                    review(undefined);
                    setAcknowledged(false);
                    fail("");
                    scrollTop();
                  }}
                >
                  Вернуться к правкам
                </button>
                <label>
                  <input type="checkbox" checked={ack} onChange={(e) => setAcknowledged(e.target.checked)} />{" "}
                  Проверил состав и последствия
                </label>
                <button className="bhmain" disabled={!ack} onClick={() => request("save")}>
                  {fresh ? "Собрать карту" : "Сохранить редакцию"}
                </button>
              </div>
            ) : draft ? (
              <div className="bhline">
                <b>Правок: {edits.length}</b>
                {invalid && <span>Заполните значения. До 500 правок за раз.</span>}
                <button
                  className="bhmain"
                  disabled={invalid || (!fresh && !edits.length)}
                  onClick={() => request("review")}
                >
                  Было → Стало
                </button>
              </div>
            ) : null}
          </div>
        </div>
      </dialog>
    </>
  );
}
