/** D-313: выбор вида техники при вводе заявки — только виды классификатора (по разделам). Прежнее значение позиции,
 *  которого нет в классификаторе, показывается отдельной строкой и не теряется. Нового вида нет в списке — NewMachineType (заявка ЗГД, D-352). */
export type MType = { id: string; name: string; status?: string; archived?: boolean; section_id?: string | null; section_name?: string; code?: string; name_zh?: string };

export const inCatalog = (t: MType) => !!t.section_id && !t.archived;   // D-353, D-355: архивный тип и типы архивного раздела не предлагаются

/** Название вида из классификатора по тексту без учёта регистра (ИИ-разбор письма, старые позиции). */
export function matchType(types: MType[], name: string): MType | undefined {
  const n = name.trim().toLowerCase();
  return n ? types.find((t) => inCatalog(t) && t.name.toLowerCase() === n) : undefined;
}

export default function MachineTypeSelect({ types, value, onChange, placeholder = "— выберите вид техники —", id }:
  { types: MType[]; value: string; onChange: (name: string) => void; placeholder?: string; id?: string }) {
  const cat = types.filter(inCatalog);
  const cur = matchType(types, value);
  const groups: { name: string; items: MType[] }[] = [];
  for (const t of cat) {
    const g = groups.find((x) => x.name === (t.section_name || ""));
    if (g) g.items.push(t); else groups.push({ name: t.section_name || "", items: [t] });
  }
  return (
    <select id={id} value={cur ? cur.name : value ? "__other" : ""} onChange={(e) => { if (e.target.value !== "__other") onChange(e.target.value); }}>
      <option value="">{placeholder}</option>
      {value && !cur && <option value="__other">{value} ({types.some((t) => t.archived && t.name === value) ? "в архиве" : "нет в классификаторе"})</option>}
      {groups.map((g) => (
        <optgroup key={g.name} label={g.name}>
          {g.items.map((t) => <option key={t.id} value={t.name}>{t.name}{t.name_zh ? ` · ${t.name_zh}` : ""}{t.status === "pending" ? " — на утверждении" : ""}</option>)}
        </optgroup>))}
    </select>);
}
