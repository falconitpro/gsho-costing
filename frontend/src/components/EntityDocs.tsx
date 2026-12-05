import { useEffect, useMemo, useState } from "react";
import { api } from "../api";
import { askConfirm } from "./Dialogs";
import { ErrorState, Loading } from "./States";
import { toast } from "../toast";

/** D-293: документы компании группы — учредительные, регистрационные, лицензии, дилерские сертификаты, свидетельства — с историей редакций.
 *  Права и сроки — на сервере (api/entity_docs.py). */

type Doc = { id: string; kind: string; kind_title: string; title: string; number: string; issuer: string; issued_on: string | null; valid_until: string | null;
  status: "current" | "replaced" | "removed"; status_title: string; prev_id: string | null; file_name: string; size: number; comment: string; uploaded_by: string;
  uploaded_at: string | null; expiry: "expired" | "soon" | null; url: string };
type Resp = { items: Doc[]; kinds: Record<string, string>; can_edit: boolean };

const d = (v: string | null) => (v ? new Date(v).toLocaleDateString("ru-RU") : "");
const EMPTY = { kind: "charter", title: "", number: "", issuer: "", issued_on: "", valid_until: "", comment: "" };

export default function EntityDocs({ entityId, name }: { entityId: string; name: string }) {
  const [r, setR] = useState<Resp | null>(null);
  const [err, setErr] = useState("");
  const [form, setForm] = useState<typeof EMPTY | null>(null);
  const [replaces, setReplaces] = useState<Doc | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [history, setHistory] = useState(false);
  const load = () => api.get<Resp>(`/api/entities/${entityId}/documents`).then(setR).catch((e) => setErr((e as Error).message));
  useEffect(() => { setR(null); setForm(null); load(); }, [entityId]);
  const groups = useMemo(() => {
    if (!r) return [] as [string, Doc[]][];
    const by: Record<string, Doc[]> = {};
    r.items.filter((x) => history || x.status === "current").forEach((x) => { (by[x.kind] ||= []).push(x); });
    return Object.keys(r.kinds).filter((k) => by[k]).map((k) => [k, by[k]] as [string, Doc[]]);
  }, [r, history]);
  if (err && !r) return <div className="card ed-card"><ErrorState hint={err} /></div>;
  if (!r) return <div className="card ed-card"><Loading /></div>;
  async function upload() {
    if (!form || !file) return;
    setErr(""); setBusy(true);
    try {
      await api.upload(`/api/entities/${entityId}/documents`, file, { ...form, replaces_id: replaces?.id || "" });
      toast(replaces ? "Новая редакция загружена, прежняя — в истории" : "Документ загружен"); setForm(null); setReplaces(null); setFile(null); load();
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  }
  async function remove(x: Doc) {
    if (!(await askConfirm(`Убрать «${x.title}»? Файл останется в хранилище и в истории${x.prev_id ? ", прежняя редакция снова станет действующей" : ""}.`))) return;
    try { await api.del(`/api/entities/documents/${x.id}`); load(); } catch (e) { setErr((e as Error).message); }
  }
  const startReplace = (x: Doc) => { setReplaces(x); setForm({ kind: x.kind, title: x.title, number: "", issuer: x.issuer, issued_on: "", valid_until: "", comment: "" }); };
  const total = r.items.filter((x) => x.status === "current").length;
  return (
    <div className="card ed-card">
      <div className="section-head"><h2>Документы: {name}</h2>
        <label className="fp-check"><input type="checkbox" checked={history} onChange={(e) => setHistory(e.target.checked)} /> показать историю (прежние редакции)</label>
        {r.can_edit && !form && <button className="btn" onClick={() => { setReplaces(null); setForm({ ...EMPTY }); }}>Загрузить документ</button>}</div>
      {err && <div className="alert error">{err}</div>}
      {form && <div className="ed-form">
        {replaces && <div className="alert info">Новая редакция для «{replaces.title}» — прежняя останется в истории.</div>}
        <div className="fp-form-row">
          <label>Вид<select value={form.kind} disabled={!!replaces} onChange={(e) => setForm({ ...form, kind: e.target.value })}>{Object.entries(r.kinds).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
          <label>Название<input value={form.title} placeholder={r.kinds[form.kind]} onChange={(e) => setForm({ ...form, title: e.target.value })} /></label>
          <label>Номер<input value={form.number} onChange={(e) => setForm({ ...form, number: e.target.value })} /></label>
          <label>Кем выдан<input value={form.issuer} onChange={(e) => setForm({ ...form, issuer: e.target.value })} /></label>
          <label>Дата выдачи<input type="date" value={form.issued_on} onChange={(e) => setForm({ ...form, issued_on: e.target.value })} /></label>
          <label>Действует до<input type="date" value={form.valid_until} onChange={(e) => setForm({ ...form, valid_until: e.target.value })} /></label>
        </div>
        <label className="ed-wide">Комментарий<input value={form.comment} onChange={(e) => setForm({ ...form, comment: e.target.value })} /></label>
        <label className="ed-wide">Файл (скан PDF, JPG, PNG, Word; до 25 МБ)<input type="file" onChange={(e) => setFile(e.target.files?.[0] || null)} /></label>
        <div className="asg-actions"><button className="btn" disabled={busy || !file} onClick={upload}>{replaces ? "Загрузить новую редакцию" : "Загрузить"}</button>
          <button className="linkbtn" onClick={() => { setForm(null); setReplaces(null); setFile(null); }}>Отмена</button></div>
      </div>}
      {total === 0 && !history && <p className="muted">Документов пока нет. Загрузите устав, свидетельства о регистрации и налоговом учёте, дилерские сертификаты.</p>}
      {groups.map(([k, docs]) => (
        <section key={k} className="fp-sec"><h3>{r.kinds[k]}</h3>
          <ul className="ed-list">{docs.map((x) => (
            <li key={x.id} className={x.status !== "current" ? "ed-old" : ""}>
              <button type="button" className="linkbtn ed-title" onClick={() => api.download(x.url, x.file_name).catch((e) => setErr((e as Error).message))}>{x.title}</button>
              <span className="muted">{[x.number && `№ ${x.number}`, x.issuer, x.issued_on && `от ${d(x.issued_on)}`, x.valid_until && `до ${d(x.valid_until)}`].filter(Boolean).join(" · ")}</span>
              {x.expiry === "expired" && <span className="badge bad">срок истёк</span>}
              {x.expiry === "soon" && <span className="badge warn">истекает {d(x.valid_until)}</span>}
              {x.status !== "current" && <span className="badge">{x.status_title}</span>}
              <span className="muted">{x.file_name} · загрузил {x.uploaded_by} {d(x.uploaded_at)}{x.comment ? ` · ${x.comment}` : ""}</span>
              {r.can_edit && x.status === "current" && <span className="ed-act"><button className="linkbtn" onClick={() => startReplace(x)}>новая редакция</button>
                <button className="linkbtn" onClick={() => remove(x)}>убрать</button></span>}
            </li>))}</ul>
        </section>))}
    </div>
  );
}
