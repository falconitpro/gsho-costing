import { useEffect, useState } from "react";
import { api } from "../api";
import { askConfirm } from "./Dialogs";

/** D-346: тип карточки поставщика — ГШО, запасные части или прочий контрагент. ГШО и запчасти сохраняются вместе с карточкой;
 *  перевод в прочие создаёт карточку в «Прочих контрагентах», карточка поставщика уходит в архив. */
export default function SupplierToOther({ id, name, supplies, saved, onSupplies, onSave, onSaved }: { id: string; name: string; supplies: string[]; saved?: string[]; onSupplies: (x: string[]) => void; onSave: () => Promise<void>; onSaved: (msg: string) => void }) {
  const [other, setOther] = useState(false);
  const [group, setGroup] = useState("other");
  const [groups, setGroups] = useState<{ key: string; title: string }[]>([]);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (other && !groups.length) api.get<{ items: typeof groups }>("/api/refs/counterparties/groups").then((r) => setGroups(r.items)).catch((e) => setErr((e as Error).message)); }, [other]);
  const save = async () => {
    if (!(await askConfirm(`Перевести «${name}» в прочие контрагенты? Реквизиты, договоры и операции перейдут в новую карточку, карточка поставщика уйдёт в архив.`))) return;
    setBusy(true); setErr("");
    try { const r = await api.post<{ name: string }>(`/api/refs/counterparties/from-factory/${id}`, { group }); onSaved(`${r.name}: сохранено, карточка теперь в «Прочих контрагентах»`); }
    catch (e) { setErr((e as Error).message); setBusy(false); }
  };
  const changed = saved && [...supplies].sort().join() !== [...saved].sort().join();
  const val = other ? "other" : supplies.includes("gsho") && supplies.includes("parts") ? "both" : supplies[0] || "";
  return (
    <div className="oc-kind">
      <div className="row oc-type">
        <label>Тип карточки <select value={val} onChange={(e) => { const v = e.target.value; setErr(""); setOther(v === "other"); if (v !== "other") onSupplies(v === "both" ? ["gsho", "parts"] : [v]); }}>
          {!val && <option value="">— выберите —</option>}
          <option value="gsho">поставщик ГШО</option><option value="parts">поставщик запасных частей</option><option value="both">поставщик ГШО и запасных частей</option><option value="other">прочий контрагент</option></select></label>
        {other && <><label>Группа <select value={group} onChange={(e) => setGroup(e.target.value)}>{(groups.length ? groups : [{ key: "other", title: "Прочие" }]).map((g) => <option key={g.key} value={g.key}>{g.title}</option>)}</select></label>
          <button className="btn primary" disabled={busy} onClick={save}>Сохранить тип</button></>}
        {!other && changed && <button className="btn primary" disabled={busy} onClick={async () => { setBusy(true); try { await onSave(); } finally { setBusy(false); } }}>Сохранить тип</button>}
      </div>
      {err && <div className="alert error">{err}</div>}
    </div>);
}
