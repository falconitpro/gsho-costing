import { useState } from "react";
import { api } from "../api";
import type { Position } from "./TechnicalFlow";

export const causes: Record<string,string> = {
  factory: "Ждали завод", client: "Ждали клиента", scope: "Изменение ТЗ",
  internal: "Внутреннее согласование", other: "Другая причина",
};
export type DispatchEntry = {
  cause?: string;
  id: number;
  action: "sent" | "received" | "cancel";
  factory: string;
  recipient: string;
  sent: string;
  due: string;
  end?: string;
  author: string;
  edition: number;
  revision: number;
};
export const dayLabel = (v?: string) =>
  v ? v.split("-").reverse().join(".") : "не задан";
export default function DispatchLog({
  p,
  base,
  editable,
  blocked,
  reload,
}: {
  p: Position;
  base: string;
  editable: boolean;
  blocked: boolean;
  reload: () => Promise<void>;
}) {
  const old = p.dispatch,
    pending = old?.action === "sent";
  const today = new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Europe/Moscow",
  }).format(new Date());
  const [day, setDay] = useState(today),
    [due, setDue] = useState("");
  const [action, setAction] = useState(pending ? "received" : "sent");
  const [cause, setCause] = useState("");
  const explain = pending && (action === "cancel" || day > old.due);
  const [ok, setConfirmed] = useState(false),
    [busy, wait] = useState(false),
    [message, tell] = useState("");
  const title = pending
    ? "Ожидаем ответ до " + dayLabel(old.due)
    : old?.action === "received"
      ? "Получение отмечено " + dayLabel(old.end)
      : old
        ? "Ожидание отменено"
        : "Отправка не отмечена";
  async function save() {
    wait(true);
    tell("");
    try {
      await api.post(base + "/" + p.id + "/dispatch", {
        revision: p.revision,
        previous: old?.id || 0,
        confirmed: ok,
        cause: explain ? cause : "",
        action,
        day,
        due: pending ? null : due,
      });
      await reload();
    } catch (e) {
      tell((e as Error).message);
    } finally {
      wait(false);
    }
  }
  return (
    <details className="bhdeltas">
      <summary>
        Контроль запроса · {title}
        {pending && old.due < today ? " · срок прошёл" : ""}
      </summary>
      {old && (
        <p>
          {old.factory} · ТЗ R{old.edition} · отправка {dayLabel(old.sent)} ·
          отметка: {old.author}
          {old.cause && " · " + causes[old.cause]}
        </p>
      )}
      {old &&
        (p.stale ||
          p.data?.recipient !== old.recipient ||
          p.data?.edition !== old.edition) && (
          <p>
            Изменилась карта или адресат.{" "}
            {pending
              ? "Закройте прежнее ожидание отдельно."
              : "Отметка относится к прежнему запросу."}
          </p>
        )}
      <p>
        Журнал не отправляет письма. Получение не означает проверку файла и не
        подтверждает строки.
      </p>
      {editable && (pending || (!p.stale && p.data)) && (
        <fieldset disabled={busy || blocked}>
          <div className="bhline">
            {pending ? (
              <select
                aria-label="Событие запроса"
                value={action}
                onChange={(e) => {
                  setAction(e.target.value);
                  setCause("");
                  setConfirmed(false);
                }}
              >
                <option value="received">Получен ответ</option>
                <option value="cancel">Отменить ожидание</option>
              </select>
            ) : (
              <b>
                Отправлено вне CRM · {p.data?.recipient_name} · v{p.revision}
              </b>
            )}
            <label>
              Дата события{" "}
              <input
                type="date"
                max={today}
                min={pending ? old.sent : undefined}
                value={day}
                onChange={(e) => {
                  setDay(e.target.value);
                  setCause("");
                  setConfirmed(false);
                }}
              />
            </label>
            {!pending && (
              <label>
                Ответ до{" "}
                <input
                  type="date"
                  min={day}
                  value={due}
                  onChange={(e) => {
                    setDue(e.target.value);
                    setConfirmed(false);
                  }}
                />
              </label>
            )}
            {explain && <label>Причина задержки или отмены
              <select value={cause} onChange={e=>{setCause(e.target.value);setConfirmed(false)}}>
                <option value="">Не указана (необязательно)</option>
                {Object.entries(causes).map(([k,v])=><option key={k} value={k}>{v}</option>)}
              </select>
            </label>}
          </div>
          <label>
            <input
              type="checkbox"
              checked={ok}
              onChange={(e) => setConfirmed(e.target.checked)}
            />
            {pending
              ? action === "cancel"
                ? "Подтверждаю отмену ожидания"
                : "Ответ действительно получен"
              : "Письмо с этой редакцией уже отправлено"}
          </label>
          <button
            disabled={
              !ok ||
              !day ||
              day > today ||
              (pending ? day < old.sent : due < day)
            }
            onClick={save}
          >
            {pending
              ? "Записать и закрыть задачу"
              : "Записать и поставить задачу менеджеру"}
          </button>
        </fieldset>
      )}
      {message && <p role="alert">{message}</p>}
    </details>
  );
}
