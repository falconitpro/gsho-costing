import { useState } from "react";
import type { Position } from "./TechnicalFlow";

export default function SharedRequirements({
  positions,
  disabled,
  submit,
}: {
  positions: Position[];
  disabled: boolean;
  submit: (body: object, n: number) => void;
}) {
  const cards = positions.filter((p) => p.data && !p.stale);
  const [id, setId] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [machines, setMachines] = useState<string[]>([]);
  const [review, show] = useState(false);
  const source = cards.find((p) => p.id === id) || cards[0];
  if (!source || cards.length < 2) return null;
  const fields = source.data!.rows.filter(
    (r) =>
      r.requirement &&
      !r.blocked &&
      !r.internal &&
      !/^(position|custom|id)\./.test(r.key) &&
      r.key !== "common.model",
  );
  const targets = cards.filter((p) => p.id !== source.id && p.data!.profile === source.data!.profile);
  function label(p: Position) {
    return positions.indexOf(p) + 1 + " · " + p.model + " · " + p.data!.recipient_name;
  }
  function toggle(list: string[], value: string) {
    return list.includes(value) ? list.filter((x) => x !== value) : [...list, value];
  }
  const plan = targets
    .filter((p) => machines.includes(p.id))
    .map((p) => {
      const entries = fields
        .filter((f) => selected.includes(f.key))
        .map((f) => {
          const r = p.data!.rows.find((v) => v.key === f.key);
          const reason =
            !r || r.blocked || r.internal || r.unit !== f.unit
              ? "Поле недоступно"
              : r.answer || r.decision
                ? "Есть ответ или решение"
                : r.requirement
                  ? "Уже задано: " + r.requirement
                  : "";
          return { f, reason };
        });
      return { p, entries, keys: entries.filter((e) => !e.reason).map((e) => e.f.key) };
    });
  const groups = plan
    .filter((a) => a.keys.length)
    .map(({ p, keys }) => ({ pid: p.id, revision: p.revision, keys }));
  const n = groups.reduce((s, g) => s + g.keys.length, 0);
  return (
    <details className="bhsection bhcommon">
      <summary>Общие требования для нескольких машин</summary>
      <p>
        Только поля одного исполнения. Ответы, решения и реквизиты не копируются. Заполненные поля остаются без
        изменений.
      </p>
      {disabled ? (
        <p>Сначала завершите открытые разборы по позициям.</p>
      ) : (
        <>
          <label>
            Взять требования из{" "}
            <select
              aria-label="Исходная машина"
              disabled={review}
              value={source.id}
              onChange={(e) => {
                setId(e.target.value);
                setSelected([]);
                setMachines([]);
              }}
            >
              {cards.map((p) => (
                <option key={p.id} value={p.id}>
                  {label(p)}
                </option>
              ))}
            </select>
          </label>
          {!targets.length ? (
            <p>Нет других актуальных карт такого же исполнения.</p>
          ) : !fields.length ? (
            <p>Нет заполненных общих полей профиля. Выберите другую машину.</p>
          ) : !review ? (
            <>
              <h4>Что перенести</h4>
              <div className="bhchoices">
                {fields.map((r) => (
                  <label key={r.key}>
                    <input
                      type="checkbox"
                      checked={selected.includes(r.key)}
                      onChange={() => setSelected(toggle(selected, r.key))}
                    />{" "}
                    {r.name}: {r.requirement} {r.unit && " · поле в " + r.unit}
                  </label>
                ))}
              </div>
              <h4>В какие машины</h4>
              {targets.map((p) => (
                <label key={p.id}>
                  <input
                    type="checkbox"
                    checked={machines.includes(p.id)}
                    onChange={() => setMachines(toggle(machines, p.id))}
                  />{" "}
                  {label(p)}
                </label>
              ))}
              {(!selected.length || !machines.length) && (
                <small>Выберите хотя бы одно требование и машину для переноса.</small>
              )}
              <button disabled={!selected.length || !machines.length} onClick={() => show(true)}>
                Проверить перенос
              </button>
            </>
          ) : (
            <>
              {plan.map(({ p, entries }) => (
                <div key={p.id}>
                  <h4>{label(p)}</h4>
                  {entries.map(({ f, reason }) => (
                    <p key={f.key}>
                      {f.name} · {reason ? "Пропуск: " + reason : "Добавить: " + f.requirement}
                    </p>
                  ))}
                </div>
              ))}
              <p>Изменённые карты получат новую редакцию. Потребуется новая выгрузка для завода.</p>
              <div className="bhline">
                <button onClick={() => show(false)}>Назад к выбору</button>
                <button
                  className="bhmain"
                  disabled={!n}
                  title={!n ? "Нет пустых совместимых полей. Измените выбор требований или машин." : undefined}
                  onClick={() =>
                    submit(
                      {
                        source: {
                          pid: source.id,
                          revision: source.revision,
                          keys: [...new Set(groups.flatMap((g) => g.keys))],
                        },
                        targets: groups,
                      },
                      n,
                    )
                  }
                >
                  Перенести в пустые поля · {n}
                </button>
              </div>
            </>
          )}
        </>
      )}
    </details>
  );
}
