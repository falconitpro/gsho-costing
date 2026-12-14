import { useState } from "react";
import { api } from "../api";

type Field = {
  code: string;
  en: string;
  revision: string;
  units: string[];
  name: string;
  zh: string;
  unit: string;
  aliases: string[];
  section: string;
  profiles: string[];
  rule: string;
};
const norm = (s: string) => s.toLowerCase().replace(/ё/g, "е").trim();
export default function EngineeringHandbook({
  base,
  profiles,
  initial,
}: {
  base: string;
  profiles: Record<string, string>;
  initial: string;
}) {
  const [rows, set] = useState<Field[]>();
  const [query, find] = useState("");
  const [profile, choose] = useState(initial);
  const [error, fail] = useState("");
  const filtered = (rows || []).filter(
    (r) =>
      (!profile || r.profiles.includes(profile)) &&
      norm([r.code, r.section, r.name, r.zh, r.en, ...r.aliases, r.unit, ...r.units].join(" ")).includes(norm(query)),
  );
  const [limit, more] = useState(10);
  return (
    <details
      onToggle={(e) => {
        if (e.currentTarget.open && !rows) {
          fail("");
          api
            .get<Field[]>(base + "/handbook")
            .then(set)
            .catch((e) => fail(e.message));
        }
      }}
    >
      <summary>Инженерный справочник</summary>
      <div className="bhline">
        <input
          type="search"
          aria-label="Поиск в справочнике"
          placeholder="Параметр или синоним"
          value={query}
          onChange={(e) => {
            find(e.target.value);
            more(10);
          }}
        />
        <select
          aria-label="Исполнение для справочника"
          value={profile}
          onChange={(e) => {
            choose(e.target.value);
            more(10);
          }}
        >
          <option value="">Все исполнения</option>
          {Object.entries(profiles).map(([key, name]) => (
            <option key={key} value={key}>
              {name}
            </option>
          ))}
        </select>
        <span>{error || (!rows ? "Загрузка…" : "Найдено: " + filtered.length)}</span>
      </div>
      {filtered.slice(0, limit).map((r, i) => (
        <div key={i} className="bhengrow">
          <span>
            <small>{r.section}</small>
            <b>{r.name}</b> {r.unit}
            <small>{r.code} · {r.revision}</small>
            {!!r.units.length && <small>Пересчёт: {r.units.join(", ")}</small>}
          </span>
          <span>
            {r.zh}
            <small>{r.en}</small>
            <small>{r.aliases.join(" · ")}</small>
          </span>
          <span>
            {r.rule}
            <small>{r.profiles.map((p) => profiles[p]).join(" · ")}</small>
          </span>
        </div>
      ))}
      {limit < filtered.length && <button onClick={() => more(limit + 10)}>Показать ещё</button>}
    </details>
  );
}
