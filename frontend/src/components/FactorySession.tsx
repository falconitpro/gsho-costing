import { useRef, useState } from "react";
import type { Position, GridRow } from "./TechnicalFlow";

export type Session = {
  id: string;
  pid: string;
  contact: string;
  started: string;
};
type Props = {
  position?: Position;
  visible: GridRow[];
  section: string;
  call?: Session;
  setCall: (s?: Session) => void;
  filter: (key: string) => void;
  disabled: boolean;
  channel: string;
  submit: (rows: GridRow[], document: string) => void;
};
const sources: Record<string, string> = {
  phone: "Телефон",
  message: "Переписка",
  document: "Документ",
  meeting: "Встреча",
};
export default function FactorySession({
  position: p,
  visible,
  section,
  call,
  setCall,
  disabled,
  filter,
  channel,
  submit,
}: Props) {
  const [contact, setContact] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const [scope, setScope] = useState("");
  const [selected, pick] = useState<Set<string>>(new Set());
  const [prior, finish] = useState<Session>();
  const [report, freeze] = useState("");
  const [snapshot, setSnapshot] = useState("");
  const [query, find] = useState("");
  if (!p?.data || p.stale)
    return (
      <small>Для разговора и подтверждения группы выберите одну машину.</small>
    );
  const rows = p.data.rows.filter((r) => !r.internal && !r.blocked);
  const byDocument=channel==="document";
  const docs = Array.from(
    new Set(rows.filter(r=>!byDocument||r.source_group).map((r) => r.document).filter((d): d is string => !!d)),
  );
  const document = scope.startsWith("doc:") ? scope.slice(4) : "";
  const list = document
    ? rows.filter((r) => r.document === document)
    : scope === "section" && section
      ? rows.filter((r) => r.section === section)
      : visible.filter((r) => !r.internal && !r.blocked);
  const valid = list.filter((r) => r.bulk_reason === "" && (!byDocument || (document && r.source_group)));
  const matches = valid.filter((r) => selected.has(r.key));
  const shown = valid.filter((r) =>
    [r.name, r.section, r.answer?.value]
      .join(" ")
      .toLowerCase()
      .includes(query.toLowerCase().trim()),
  );
  const skipped = new Map<string, number>();
  for (const r of list)
    if (r.bulk_reason)
      skipped.set(r.bulk_reason, 1 + (skipped.get(r.bulk_reason) || 0));
  const token = JSON.stringify([
    p.id,
    p.revision,
    channel,
    scope,
    list.map((r) => r.key),
  ]);
  const active = call || (prior?.pid === p.id ? prior : undefined);
  const changes = active
    ? rows.filter((r) => r.answer?.call === active.id)
    : [];
  const later = active
    ? rows.filter((r) => r.follow_call?.call === active.id)
    : [];
  const confirmed = changes.filter((r) => r.answer?.confirmed);
  const deviations = changes.filter(
    (r) => r.axes?.compliance.result === "mismatch",
  );
  const sessionText = active
    ? [
        p.model +
          " · " +
          active.started +
          " · " +
          (active.contact || "Телефон"),
        `Подтверждено: ${confirmed.length} · без подтверждения: ${changes.length - confirmed.length} · отложено: ${later.length} · отклонений: ${deviations.length}`,
        ...changes.map(
          (r) =>
            (r.answer?.confirmed ? "Подтверждено" : "Записано") +
            ": " +
            r.name +
            " — " +
            r.answer?.value +
            (r.axes?.compliance.result === "mismatch" ? " (отклонение)" : ""),
        ),
        ...later.map((r) => "Уточнить: " + r.name),
      ].join("\n")
    : "";
  return (
    <section className="tgSession" aria-label="Разговор и групповая сверка">
      <div className="bhline">
        {!call ? (
          <>
            <input
              type="text"
              maxLength={120}
              aria-label="Собеседник на заводе"
              value={contact}
              onChange={(e) => setContact(e.target.value)}
              placeholder="Собеседник (необязательно)"
            />
            <button
              type="button"
              disabled={disabled}
              onClick={() => {
                setCall({
                  id: crypto.randomUUID(),
                  pid: p.id,
                  started: new Date().toLocaleString("ru-RU"),
                  contact: contact.trim(),
                });
                finish(undefined);
                setScope("");
                filter("openCall");
              }}
            >
              Начать разговор
            </button>
          </>
        ) : (
          <>
            <b>
              Телефон · {p.model} · {call.contact || "Завод"}
            </b>
            <button
              type="button"
              disabled={disabled}
              onClick={() => {
                freeze(sessionText);
                finish(call);
                setCall();
                filter("");
                setContact("");
                setScope("");
              }}
            >
              Завершить разговор
            </button>
            <small>
              Alt + Enter в ответе подтверждает значение. Пробел на кнопке
              подтверждения делает то же самое.
            </small>
          </>
        )}
        <select
          aria-label="Объём подтверждения"
          value={scope}
          onChange={(e) => setScope(e.target.value)}
        >
          <option value="">{byDocument?"Выберите загрузку":"По фильтру · все страницы"}</option>
          {!byDocument&&section && <option value="section">Весь раздел: {section}</option>}
          {docs.map((d) => (
            <option key={d} value={"doc:" + d}>
              Документ: {d}
            </option>
          ))}
        </select>
        <button
          type="button"
          disabled={disabled || !list.length || (byDocument&&!valid.length)}
          onClick={() => {
            pick(new Set(valid.map((r) => r.key)));
            find("");
            setSnapshot(token);
            dialog.current?.showModal();
          }}
        >
          Завод подтвердил группу · {valid.length} из {list.length}
        </button>
      </div>
      {active && (
        <details open={!call} className="tgProtocol">
          <summary>
            {call
              ? `Ход разговора · подтверждено ${confirmed.length} · без подтверждения ${changes.length - confirmed.length} · отложено ${later.length} · отклонений ${deviations.length}`
              : "Итог разговора · " + active.started}
          </summary>
          <textarea
            readOnly
            aria-label="Итог разговора"
            value={call ? sessionText : report}
            rows={5}
          />
          <small>
            Выделите текст для копирования до выхода из таблицы. Ничего не
            отправлено.
          </small>
        </details>
      )}
      <dialog
        className="baDialog"
        ref={dialog}
        aria-label="Подтверждение завода для группы"
      >
        <div className="baLayout">
          <div className="baTop">
            <h3>
              {p.model} · {sources[channel]}
            </h3>
            <button type="button" onClick={() => dialog.current?.close()}>
              Закрыть
            </button>
          </div>
          <div className="baScroll">
            <b>
              {document ||
                (scope === "section" && section
                  ? "Раздел: " + section
                  : "Весь текущий фильтр")}
            </b>
            <p>
              Подтвердите только то, что сообщил завод. Это не принятие в КП и
              не согласование отклонений.
            </p>
            {[...skipped].map(([why, n]) => (
              <small key={why}>
                {why} · {n}
              </small>
            ))}
            <div className="bhline">
              <input
                type="search"
                aria-label="Найти в группе"
                placeholder="Поиск внутри списка"
                value={query}
                onChange={(e) => find(e.target.value)}
              />
              <button
                type="button"
                onClick={() => pick(new Set(shown.map((r) => r.key)))}
              >
                Только найденные
              </button>
              <button type="button" onClick={() => pick(new Set())}>
                Снять выделение
              </button>
            </div>
            {shown.map((r) => (
              <label className="tgChoice" key={r.key}>
                <input
                  type="checkbox"
                  checked={selected.has(r.key)}
                  onChange={(e) => {
                    const next = new Set(selected);
                    if (e.target.checked) next.add(r.key);
                    else next.delete(r.key);
                    pick(next);
                  }}
                />
                <span>
                  {r.section} · {r.name} {r.unit}
                  <small>{r.document}</small>
                </span>
                <b>
                  {r.answer?.value}
                  {r.axes?.compliance.result === "mismatch" && (
                    <small className="bhdiff">
                      Отклонение {r.axes.compliance.reason}
                    </small>
                  )}
                </b>
              </label>
            ))}
          </div>
          <div className="baBottom">
            <span>
              Выбрано {matches.length} · вне поиска{" "}
              {matches.filter((r) => !shown.includes(r)).length}
            </span>
            <button
              type="button"
              className="bhmain"
              disabled={
                disabled ||
                !matches.length ||
                (byDocument && matches.some(r=>r.source_group!==matches[0].source_group)) ||
                snapshot !== token ||
                matches.some((r) => !shown.includes(r))
              }
              onClick={() => {
                dialog.current?.close();
                submit(matches, document);
              }}
            >
              Завод подтвердил · {matches.length}
            </button>
          </div>
        </div>
      </dialog>
    </section>
  );
}
