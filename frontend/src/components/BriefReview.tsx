import { useState } from "react";
import { analyze, type Field } from "./briefAnalysis";
import type { Item } from "./TechnicalFlow";

export default function BriefReview({
  items,
  rows,
  draft,
  model,
}: {
  items: Item[];
  rows: Field[];
  draft: (items: Item[]) => void;
  model: string;
}) {
  const { issues, questions } = analyze(items, rows);
  const [undo, setUndo] = useState<{ before: Item[]; after: Item[] }>();
  const [letter, write] = useState("");
  const [initial, remember] = useState("");
  const [status, tell] = useState("");
  const [limit, more] = useState(6);
  const message =
    "Добрый день!\n\nДля подготовки технического предложения по позиции «" +
    model +
    "» просим уточнить следующие условия:\n\n" +
    questions.map((q, i) => i + 1 + ". " + q).join("\n") +
    "\n\nЕсли требования относятся к разным исполнениям, укажите, пожалуйста, к каким именно.";
  const count = issues.filter((x) => x.merge).length;
  if (!issues.length && !questions.length && !letter && undo?.after !== items) return null;
  function merge() {
    const next = items.slice();
    for (const g of issues)
      if (g.merge) {
        next[g.indices[0]] = g.merge;
        for (const i of g.indices.slice(1)) next[i] = { ...items[i], skip: true, chosen: false };
      }
    setUndo({ before: items, after: next });
    draft(next);
  }
  return (
    <section className="bhbrief">
      <div className="bhline">
        <strong>Сверка источников · {issues.length}</strong>
        {!!count && <button onClick={merge}>Объединить повторы · {count}</button>}
        {undo?.after === items && (
          <button
            onClick={() => {
              draft(undo.before);
              setUndo(undefined);
            }}
          >
            Отменить объединение
          </button>
        )}
        {!!questions.length && !letter && (
          <button
            onClick={() => {
              write(message);
              remember(message);
              tell("");
            }}
          >
            Вопросы клиенту · {questions.length}
          </button>
        )}
      </div>
      {!!count && (
        <small>
          Только одинаковые значения одного поля. Все ссылки и цитаты сохранятся, повторные строки перейдут в
          «Пропущено». Проверьте исполнение перед объединением.
        </small>
      )}
      {issues.slice(0, limit).map((g) => (
        <details key={g.indices[0]}>
          <summary>
            {g.label} · <span className={g.reason === "Несовместимые значения" ? "bhdiff" : ""}>{g.reason}</span>
          </summary>
          {g.previous && (
            <div className="bhline">
              <span>В карте: {g.previous}</span>
              <button
                onClick={() =>
                  draft(items.map((x, j) => (g.indices.includes(j) ? { ...x, skip: true, chosen: false } : x)))
                }
              >
                Сохранить прежнее значение
              </button>
            </div>
          )}
          {g.indices.map((i) => (
            <div key={i} className="bhline">
              <span>
                {items[i].file || "Строка " + (i + 1)} · <b>{items[i].value}</b>
              </span>
              {g.indices.length > 1 && !g.merge && (
                <button
                  onClick={() =>
                    draft(
                      items.map((x, j) => (g.indices.includes(j) ? { ...x, skip: j !== i, chosen: false } : x)),
                    )
                  }
                >
                  Оставить этот вариант
                </button>
              )}
            </div>
          ))}
          <small>
            Выбор действует только в разборе. Для разных исполнений разделите строки. Изменение карты потребует
            отдельного подтверждения.
          </small>
        </details>
      ))}
      {issues.length > limit && <button onClick={() => more(limit + 12)}>Показать ещё</button>}
      {!!letter && (
        <>
          <p>
            Черновик для проверки. Не отправляется и не сохраняется при выходе. Уберите служебные сведения перед
            копированием.
          </p>
          {initial !== message && (
            <p role="alert">Состав вопросов изменился. Закройте черновик и сформируйте заново.</p>
          )}
          <textarea
            aria-label="Вопросы клиенту"
            className="bhfull"
            rows={7}
            value={letter}
            onChange={(e) => {
              write(e.target.value);
              tell("");
            }}
          />
          <div className="bhline">
            <button
              disabled={initial !== message}
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(letter);
                  tell("Скопировано");
                } catch {
                  tell("Выделите текст и скопируйте вручную");
                }
              }}
            >
              Скопировать текст
            </button>
            <button onClick={() => write("")}>Закрыть черновик</button>
            <small role="status">{status}</small>
          </div>
        </>
      )}
    </section>
  );
}
