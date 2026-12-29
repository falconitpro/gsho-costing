import { useEffect, useState } from "react";
import { api } from "../api";
import { askConfirm, askPrompt } from "./Dialogs";
import type { MType } from "./MachineTypeSelect";

type Section = { id: string; code: string; name: string; name_zh: string; sort: number; types: number };
type T = MType & { name_zh: string; no: number | null; ref_images: { file: string; title: string }[] };

/** D-313: классификатор техники — разделы и виды. Только эти виды выбираются при вводе заявок, модели заводов — внутри вида.
 *  КД / ЗГД ведут разделы, новые виды утверждает только ЗГД (D-352), правят китайское название, переносят вид в другой раздел, привязывают
 *  прежние виды без раздела. Менеджер предлагает новый вид в разделе — он уходит на утверждение (вкладка «На подтверждение»). */
export default function MachineClassifier({ editor, gd, onChanged }: { editor: boolean; gd: boolean; onChanged?: () => void }) {
  const [secs, setSecs] = useState<Section[]>([]);
  const [types, setTypes] = useState<T[]>([]);
  const [q, setQ] = useState("");
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [newSec, setNewSec] = useState({ code: "", name: "", name_zh: "" });
  const [newType, setNewType] = useState<{ section_id: string; name: string; name_zh: string } | null>(null);
  const load = () => {
    api.get<Section[]>("/api/refs/machine-sections").then(setSecs).catch(() => setSecs([]));
    api.get<T[]>("/api/refs/machine-types").then(setTypes).catch(() => setTypes([]));
  };
  useEffect(load, []);
  const run = (p: Promise<unknown>, ok: string) => p.then(() => { setMsg({ ok: true, text: ok }); load(); onChanged?.(); }).catch((e) => setMsg({ ok: false, text: (e as Error).message }));
  const ql = q.trim().toLowerCase();
  const hit = (t: T) => !ql || [t.code, t.name, t.name_zh].join(" ").toLowerCase().includes(ql);
  const legacy = types.filter((t) => !t.section_id && t.status !== "archived" && hit(t));
  const archived = types.filter((t) => t.status === "archived" && hit(t));
  const editText = async (t: T, field: "name_zh", title: string) => {
    const v = await askPrompt(`${title} — «${t.name}»:`, t[field] || "");
    if (v !== null) run(api.patch(`/api/refs/machine-types/${t.id}`, { [field]: v }), "Сохранено");
  };
  const renameSec = async (s: Section) => {
    const v = await askPrompt(`Название раздела ${s.code}:`, s.name);
    if (v !== null && v.trim() && v !== s.name) run(api.patch(`/api/refs/machine-sections/${s.id}`, { name: v }), "Раздел переименован");
  };
  const moveTo = (t: T, section_id: string) => section_id && run(api.patch(`/api/refs/machine-types/${t.id}`, { section_id }), `«${t.name}» — в разделе`);
  const addType = () => newType && run(api.post("/api/refs/machine-types", newType).then((t) => { setNewType(null); return t; }),
    gd ? `Вид «${newType.name.trim()}» добавлен` : `Вид «${newType.name.trim()}» отправлен на утверждение ЗГД`);
  const secSelect = (t: T) => editor && (gd || t.section_id) && (
    <select className="mc-move" value="" aria-label="Перенести в раздел" onChange={(e) => moveTo(t, e.target.value)}>
      <option value="">{t.section_id ? "перенести…" : "в раздел…"}</option>
      {secs.filter((s) => s.id !== t.section_id).map((s) => <option key={s.id} value={s.id}>{s.code} · {s.name}</option>)}
    </select>);
  const toArchive = async (t: T) => {
    if (await askConfirm(`Убрать «${t.name}» в архив? Тип не будет предлагаться в новых заявках. Сделки и модели с ним не изменятся.`)) run(api.post(`/api/refs/machine-types/${t.id}/archive`, {}), `«${t.name}» — в архиве`);
  };
  const row = (t: T) => (
    <tr key={t.id}>
      <td className="mc-code">{t.code || "—"}</td>
      <td>{t.name}{t.status === "pending" && <span className="badge warn">на утверждении</span>}</td>
      <td>{editor ? <button type="button" className={"link-btn" + (t.name_zh ? "" : " empty")} onClick={() => editText(t, "name_zh", "Китайское название")}>{t.name_zh || "добавить"}</button> : t.name_zh}</td>
      <td className="muted">{t.ref_images?.length ? `${t.ref_images.length} изобр.` : ""}</td>
      <td><div className="mc-act">{secSelect(t)}{gd && t.status === "approved" && <button type="button" className="link-btn" onClick={() => toArchive(t)}>в архив</button>}
        {gd && t.status === "archived" && <button type="button" className="link-btn" onClick={() => run(api.post(`/api/refs/machine-types/${t.id}/restore`, {}), `«${t.name}» — снова в каталоге`)}>вернуть</button>}</div></td>
    </tr>);
  return (
    <div className="mc">
      <div className="card">
        <p className="muted mc-lead">Разделы и виды техники. При вводе заявки выбирается только вид из этого списка, модели заводов заводятся внутри вида.
          {gd ? " Новый вид или раздел можно добавить здесь." : " Нужного вида нет — предложите его в разделе, утвердит ЗГД."}</p>
        <div className="row mc-tools">
          <input placeholder="поиск: код, название RU / CN" value={q} onChange={(e) => setQ(e.target.value)} />
          <span className="muted">{secs.length} разделов · {types.filter((t) => t.section_id && t.status !== "archived").length} видов</span>
        </div>
        {msg && <div className={"alert " + (msg.ok ? "ok" : "error")}>{msg.text}</div>}
      </div>
      {secs.map((s) => {
        const list = types.filter((t) => t.section_id === s.id && t.status !== "archived" && hit(t));
        if (ql && !list.length) return null;
        return (
          <div key={s.id} className="card mc-sec">
            <div className="row mc-sec-h">
              <h3><span className="badge">{s.code}</span> {s.name}{s.name_zh && <span className="muted"> · {s.name_zh}</span>}</h3>
              {editor && <button type="button" className="btn ghost" onClick={() => renameSec(s)}>переименовать</button>}
              {gd && !types.some((t) => t.section_id === s.id) && <button type="button" className="btn ghost" onClick={async () => { if (await askConfirm(`Удалить пустой раздел «${s.name}»?`)) run(api.del(`/api/refs/machine-sections/${s.id}`), `Раздел «${s.name}» удалён`); }}>удалить</button>}
              <button type="button" className="btn ghost" onClick={() => setNewType({ section_id: s.id, name: "", name_zh: "" })}>{gd ? "+ вид" : "+ предложить вид"}</button>
            </div>
            {newType?.section_id === s.id && (
              <div className="row mc-add">
                <input autoFocus placeholder="наименование RU" value={newType.name} onChange={(e) => setNewType({ ...newType, name: e.target.value })}
                  onKeyDown={(e) => { if (e.key === "Enter") addType(); if (e.key === "Escape") setNewType(null); }} />
                <input placeholder="наименование CN" value={newType.name_zh} onChange={(e) => setNewType({ ...newType, name_zh: e.target.value })} />
                <button type="button" className="btn" disabled={!newType.name.trim()} onClick={addType}>Добавить</button>
                <button type="button" className="btn ghost" onClick={() => setNewType(null)}>отмена</button>
              </div>)}
            <table className="mc-table"><thead><tr><th>Код</th><th>Наименование</th><th>CN</th><th /><th /></tr></thead>
              <tbody>{list.map(row)}{!list.length && <tr><td colSpan={5} className="muted">видов пока нет</td></tr>}</tbody></table>
          </div>);
      })}
      {editor && (
        <div className="card">
          <h3>Новый раздел</h3>
          <div className="row mc-add">
            <input className="mc-code-in" placeholder="код (БУР)" value={newSec.code} onChange={(e) => setNewSec({ ...newSec, code: e.target.value.toUpperCase() })} />
            <input placeholder="название раздела" value={newSec.name} onChange={(e) => setNewSec({ ...newSec, name: e.target.value })} />
            <input placeholder="название CN" value={newSec.name_zh} onChange={(e) => setNewSec({ ...newSec, name_zh: e.target.value })} />
            <button type="button" className="btn" disabled={!newSec.code.trim() || !newSec.name.trim()}
              onClick={() => run(api.post("/api/refs/machine-sections", newSec).then(() => setNewSec({ code: "", name: "", name_zh: "" })), `Раздел «${newSec.name.trim()}» добавлен`)}>Добавить раздел</button>
          </div>
        </div>)}
      {legacy.length > 0 && (
        <div className="card mc-sec">
          <h3>Прежние виды без раздела</h3>
          <p className="muted mc-lead">Заведены до классификатора. Остаются у моделей и сделок, но в новых заявках не предлагаются. {gd ? "Если вид нужен — отнесите его к разделу." : ""}</p>
          <table className="mc-table"><thead><tr><th>Код</th><th>Наименование</th><th>CN</th><th /><th /></tr></thead>
            <tbody>{legacy.map(row)}</tbody></table>
        </div>)}
      {archived.length > 0 && (
        <details className="card mc-sec" open={!!ql}>
          <summary>Архив: {archived.length}</summary>
          <p className="muted mc-lead">В новых заявках не предлагаются. Прежние сделки и модели с этими типами не изменены.</p>
          <table className="mc-table"><thead><tr><th>Код</th><th>Наименование</th><th>CN</th><th /><th /></tr></thead>
            <tbody>{archived.map(row)}</tbody></table>
        </details>)}
    </div>);
}
