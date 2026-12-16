import { useState } from "react";
import type { Brief, Choice } from "./TechnicalPilot";
import type { GridRow } from "./TechnicalFlow";

export function EditionPicker({
  choice,
  rows,
  disabled,
  save,
}: {
  choice: Choice;
  rows: GridRow[];
  disabled: boolean;
  save: (edits: Choice["options"][number]["edits"]) => void;
}) {
  const [battery, select] = useState("");
  const chosen = choice.options.find((o) => o.battery === battery);
  const existing = rows.some((r) => r.proposal_draft);
  const kg = (n: number) => n.toLocaleString("ru-RU") + " кг";
  return (
    <div className="wxTip">
      <p>
        Сверьте примечания в оригинале. Запросите у завода подтверждение
        комплектации, массы, нагрузки и автономности.
      </p>
      <div className="bhline">
        {choice.options.map((o) => (
          <button
            key={o.battery}
            aria-pressed={o === chosen}
            onClick={() => select(o.battery)}
          >
            АКБ {o.battery} кВт·ч
            <small>
              Нагрузка {kg(o.payload)} · масса {kg(o.mass)}
            </small>
            <small className={o.delta !== null && o.delta < 0 ? "wxDiff" : ""}>
              {o.delta === null
                ? "Сверьте минимум ТЗ"
                : o.delta < 0
                  ? "Ниже ТЗ на " + kg(-o.delta)
                  : "Не ниже минимума по нагрузке"}
            </small>
          </button>
        ))}
      </div>
      {chosen && (
        <>
          <p>Полная масса по сумме: {kg(chosen.total)}. Предпросмотр КП:</p>
          {chosen.edits.map((e) => (
            <small key={e.key}>
              {rows.find((r) => r.key === e.key)?.name}: {e.proposal}
            </small>
          ))}
          {existing ? (
            <p>
              Есть черновики КП. Сверьте их в карте, автоматическая замена
              отключена.
            </p>
          ) : (
            <button disabled={disabled} onClick={() => save(chosen.edits)}>
              Сохранить в черновик КП · {chosen.edits.length} строки
            </button>
          )}
          <small>Без изменения расчёта, ответов завода и допусков.</small>
        </>
      )}
    </div>
  );
}

export function DecisionBrief({ brief: b }: { brief: Brief }) {
  const [message, set] = useState("");
  async function copy(value: string, label: string) {
    try {
      await navigator.clipboard.writeText(value);
      set(label + " скопирован");
    } catch {
      set("Выделите текст и скопируйте вручную");
    }
  }
  return (
    <div className="wxTip">
      <b>
        {b.level}
        {b.delta ? " · " + b.delta.replace(/\./g, ",") : ""}
      </b>
      <p>{b.recommendation}</p>
      {b.review && <small>Подсказка по результату ИИ: {b.review}</small>}
      <details>
        <summary>Варианты текста · КП и запрос заводу</summary>
        {!b.confirmed && (
          <small>
            Не все характеристики подтверждены заводом. Это проект, не допуск в
            КП.
          </small>
        )}
        {b.offer ? (
          <>
            <p>{b.offer}</p>
            <button onClick={() => void copy(b.offer, "Комментарий")}>
              Копировать комментарий для КП
            </button>
          </>
        ) : (
          <p>Для комментария в КП сначала сверьте требование и ответ.</p>
        )}
        <p>{b.request}</p>
        <button onClick={() => void copy(b.request, "Запрос")}>
          Копировать запрос заводу
        </button>
        <small role="status">{message}</small>
      </details>
    </div>
  );
}
