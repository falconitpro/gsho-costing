import type { Meta, Step } from "../pages/OfficePage";

/** Список согласующих: сотрудник или роль и что проверяет. */
export function StepsEditor({ meta, steps, onChange }: { meta: Meta; steps: Step[]; onChange: (s: Step[]) => void }) {
  return (
    <div className="office-steps-ed">
      {steps.map((s, i) => (
        <div key={i} className="row">
          <span>{i + 1}.</span>
          <select value={s.user_id ? `u:${s.user_id}` : s.role ? `r:${s.role}` : ""} onChange={(e) => { const v = e.target.value; const n = [...steps];
            n[i] = { ...s, user_id: v.startsWith("u:") ? v.slice(2) : null, role: v.startsWith("r:") ? v.slice(2) : null }; onChange(n); }}>
            <option value="">кто согласует…</option>
            <optgroup label="Любой сотрудник с ролью">{Object.entries(meta.roles).filter(([k]) => !["admin", "observer"].includes(k)).map(([k, v]) => <option key={k} value={`r:${k}`}>{v}</option>)}</optgroup>
            <optgroup label="Сотрудник">{meta.users.map((u) => <option key={u.id} value={`u:${u.id}`}>{u.name}</option>)}</optgroup>
          </select>
          <input value={s.title || ""} placeholder="что проверяет (необязательно)" onChange={(e) => { const n = [...steps]; n[i] = { ...s, title: e.target.value }; onChange(n); }} />
          <a href="#" onClick={(e) => { e.preventDefault(); onChange(steps.filter((_, j) => j !== i)); }}>Убрать</a>
        </div>
      ))}
      <a href="#" onClick={(e) => { e.preventDefault(); onChange([...steps, {}]); }}>+ согласующий</a>
    </div>
  );
}
