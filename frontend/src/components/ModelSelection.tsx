import { useState } from "react";
import { api } from "../api";
type Evidence = { name: string; value: string; requirement: string; unit: string };
type Candidate = {
  id: string;
  name: string;
  manufacturer: string;
  maker: string;
  model: string;
  number: string;
  date: string;
  critical: number;
  uncertain: number;
  matches: Evidence[];
  deviations: Evidence[];
  unknown: number;
};
type Result = { required: number; candidates: Candidate[] };

export default function ModelSelection({
  url,
  existing,
  apply,
}: {
  url: string;
  existing: string[];
  apply: (item: Candidate) => void;
}) {
  const [result, set] = useState<Result>();
  const [busy, loading] = useState(false);
  const [error, fail] = useState("");
  async function load() {
    loading(true);
    fail("");
    try {
      set(await api.get<Result>(url));
    } catch (e) {
      fail(e instanceof Error ? e.message : "Не удалось получить паспорта");
    } finally {
      loading(false);
    }
  }
  return (
    <details
      className="bhbrief"
      onToggle={(e) => {
        if (e.currentTarget.open && !result && !busy) void load();
      }}
    >
      <summary>Подобрать модели и заводы по ТЗ</summary>
      <small>
        До 6 вариантов из последних 100 карт этого профиля по другим сделкам. Учитываются только доступные паспорта
        с подтверждением модели и изготовителя. Приоритет: критичные ограничения, затем число совпадений. Один
        паспорт на вариант.
      </small>
      {busy && <p role="status">Сопоставляем характеристики…</p>}
      {error && <p role="alert">{error}</p>}
      {result && !result.candidates.length && (
        <p>
          {result.required
            ? "Нет паспортов с сопоставимыми ответами. Добавьте завод вручную."
            : "Сначала внесите требования клиента."}
        </p>
      )}
      {result?.candidates.map((c, i) => (
        <section className="bhbrief" key={i}>
          <div className="bhline">
            <b>
              {c.model} · {c.name}
            </b>
            <span>
              {!i && !c.critical && !c.uncertain && c.matches.length
                ? "Проверить первым"
                : c.critical
                  ? "Есть критичное отклонение"
                  : c.uncertain
                    ? "Уточнить критичные условия"
                    : "Для сравнения"}
            </span>
          </div>
          <small>
            Изготовитель: {c.manufacturer} · {c.number} · {new Date(c.date).toLocaleDateString("ru")}
          </small>
          <p>
            Совпало: {c.matches.length} из {result.required} · отклонения: {c.deviations.length} · без оценки:{" "}
            {c.unknown}
          </p>
          <details>
            <summary>Почему этот вариант</summary>
            {[...c.deviations, ...c.matches].map((v, j) => (
              <p key={j}>
                <b>{v.name}</b> · ТЗ: {v.requirement} · паспорт: {v.value} {v.unit && " (поле: " + v.unit + ")"} ·{" "}
                {j < c.deviations.length ? "отклонение" : "совпадает"}
              </p>
            ))}
          </details>
          {existing.includes(c.id) ? (
            <small>Адресат уже в сравнении</small>
          ) : (
            <button onClick={() => apply(c)}>Подставить в форму запроса</button>
          )}
        </section>
      ))}
      <small>
        Подбор не подтверждает применимость. Запросите заново все характеристики, в том числе по условиям объекта.
      </small>
    </details>
  );
}
