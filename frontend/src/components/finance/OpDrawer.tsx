import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { api, fmtDate, fmtMoney } from "../../api";
import { Loading } from "../States";
import { cur, loadOps, ru, setCategory, type Category, type Go, type Op } from "./opsModel";

/** Статьи для выбора: подходящие направлению; null — направления разные, только общие; auto — «определять автоматически». */
export function CategorySelect({ catalog, direction, value, onChange, empty, auto, disabled }: { catalog: Category[]; direction?: "in" | "out" | null; value: string; onChange: (code: string) => void; empty?: string; auto?: boolean; disabled?: boolean }) {
  const list = catalog.filter((c) => c.code !== "none" && (direction === undefined || c.direction === "any" || c.direction === direction));
  const part = (t: string, xs: Category[]) => xs.length > 0 && <optgroup label={t}>{xs.map((c) => <option key={c.code} value={c.code}>{c.title}</option>)}</optgroup>;
  return (
    <select className="ops-sel" aria-label="Статья" value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
      {empty && <option value="">{empty}</option>}
      {part("Поступления", list.filter((c) => c.direction === "in"))}
      {part("Платежи", list.filter((c) => c.direction === "out" && !c.budget))}
      {part("Расходы компании", list.filter((c) => c.direction === "out" && c.budget))}
      {part("Внутри группы и компании", list.filter((c) => c.direction === "any"))}
      {auto && <option value="auto">Определять автоматически</option>}
    </select>
  );
}

const HOW = { auto: "определена автоматически", rule: "по правилу для контрагента", manual: "указана вручную" };

export function OpDrawer({ id, stamp, canEdit, catalog, go, onChanged, children }: { id: string; stamp: number; canEdit: boolean; catalog: Category[]; go: Go; onChanged: () => void; children: ReactNode }) {
  const [t, setT] = useState<Op | null>(null);
  const [other, setOther] = useState<{ total: number; items: Op[] } | null>(null);
  const [canCat, setCanCat] = useState(false);
  const [canTurn, setCanTurn] = useState(false);
  const [remember, setRemember] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const box = useRef<HTMLDivElement>(null);
  const goRef = useRef(go);
  goRef.current = go;
  useEffect(() => {
    box.current?.focus({ preventScroll: true });
    const h = (e: KeyboardEvent) => { if (e.key === "Escape" && !(e.target as HTMLElement).closest?.("dialog, [aria-modal]")) goRef.current({ tx: null }); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);
  useEffect(() => {
    let live = true;
    api.get<Op>(`/api/finance/transactions/${id}`).then(async (x) => {
      if (!live) return;
      setT(x);
      const r = await loadOps(new URLSearchParams({ cp_key: x.cp_key, internal: "show" }), 0, 7);
      if (live) { setOther({ total: r.total, items: r.items.filter((o) => o.id !== x.id).slice(0, 6) }); setCanCat(r.can_categorize); setCanTurn(r.can_turnover); }
    }).catch((e) => { if (live) setErr((e as Error).message); });
    return () => { live = false; };
  }, [id, stamp]);
  const save = async (code: string) => {
    if (!code) return;
    setBusy(true); setErr("");
    try { await setCategory(new URLSearchParams({ internal: "show" }), { ids: [id], code: code === "auto" ? "" : code, remember: remember && code !== "auto" }); onChanged(); }
    catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  const none = t?.category.code === "none";
  return (
    <div className="ops-drawer" role="dialog" aria-label="Банковская операция" tabIndex={-1} ref={box}>
      <div className="ops-dr-head"><span className="muted">{t ? `${t.direction === "in" ? "Поступление" : "Списание"} ${ru(t.on)}` : "Операция"}</span><button className="btn secondary" onClick={() => go({ tx: null })}>Закрыть</button></div>
      {err && <div className="alert error">{err}</div>}
      {!t ? !err && <Loading text="Загружаю…" /> : <>
        <div className={`ops-dr-sum ${t.direction}`}>{t.direction === "out" ? "−" : "+"}{fmtMoney(t.amount)} {cur(t.currency)}</div>
        <dl className="ops-dl">
          <dt>Контрагент</dt><dd>{t.counterparty?.url ? <Link to={t.counterparty.url}><b>{t.party}</b></Link> : <b>{t.party || "не указан"}</b>}{t.party_inn && <span className="muted"> ИНН {t.party_inn}</span>}{canTurn && <> · <Link to={`/finance?tab=turnover&per=all&who=${encodeURIComponent(t.cp_key)}${t.internal ? "&own=1" : ""}`}>Обороты</Link></>}</dd>
          <dt>Счёт</dt><dd>{t.account_title || "не указан"}</dd>
          {t.external_ref && <><dt>Документ</dt><dd>{t.external_ref}</dd></>}
          <dt>Назначение</dt><dd>{t.purpose || "—"}</dd>
          <dt>Статья</dt><dd>{canCat ? <><CategorySelect catalog={catalog} direction={t.direction} disabled={busy} value={none ? "" : t.category.code} empty={none ? "Без статьи" : undefined} auto={t.category.how === "manual"} onChange={save} />
            {t.can_remember && <label className="ops-chk"><input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} /> применять ко всем операциям контрагента</label>}</> : t.category.title}
            {!none && <div className="muted ops-how">{HOW[t.category.how]}</div>}</dd>
          <dt>Договор</dt><dd><ContractPick t={t} canEdit={canEdit} onChanged={onChanged} /></dd>
        </dl>
        <div className="ops-dr-card">{children}</div>
        {other && other.items.length > 0 && <section className="ops-dr-sec"><h3>Другие операции контрагента</h3>
          {other.items.map((o) => <button key={o.id} className="ops-oth" onClick={() => go({ tx: o.id })}><span>{ru(o.on)}</span><span className="p">{o.purpose || o.category.title}</span><b className={o.direction}>{o.direction === "out" ? "−" : "+"}{fmtMoney(o.amount)} {cur(o.currency)}</b></button>)}
          <button className="ops-link" onClick={() => go({ cpk: t.cp_key, tx: null, per: "all", since: null, till: null, by: null, own: t.internal ? "1" : null })}>Показать все: {other.total}</button></section>}
      </>}
    </div>
  );
}

type CO = { id: string; number: string; cp_number: string; cp_name: string; signed_on: string | null; mine: boolean };

function ContractPick({ t, canEdit, onChanged }: { t: Op; canEdit: boolean; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [list, setList] = useState<CO[] | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    if (!open) return;
    const h = setTimeout(() => { api.get<CO[]>(`/api/finance/transactions/${t.id}/contract-options?search=${encodeURIComponent(q.trim())}`).then(setList).catch((e) => setErr((e as Error).message)); }, 250);
    return () => clearTimeout(h);
  }, [open, q, t.id]);
  const save = (contract_id: string) => { setErr(""); api.post(`/api/finance/transactions/${t.id}/contract`, { contract_id }).then(() => { setOpen(false); onChanged(); }).catch((e) => setErr((e as Error).message)); };
  return <>
    {t.contract ? <><Link to={t.contract.url}>{t.contract.cp_number ? `№ ${t.contract.cp_number}` : t.contract.number}</Link>{t.contract.unconfirmed && <span className="muted"> не подтверждён</span>}</> : <span className="muted">не привязан</span>}
    {canEdit && <> <button className="ops-link" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? "Отмена" : t.contract ? "Изменить" : "Выбрать"}</button>{t.contract && !open && <> <button className="ops-link" onClick={() => save("")}>Отвязать</button></>}</>}
    {open && <div className="ops-cpick"><input autoFocus placeholder="Номер договора или контрагент" aria-label="Найти договор" value={q} onChange={(e) => setQ(e.target.value)} />
      {!list ? <div className="muted">Ищу…</div> : list.length === 0 ? <div className="muted">{q.trim() ? "Договоров не найдено" : "Договоров этого контрагента в реестре нет — найдите по номеру"}</div>
        : list.map((c) => <button key={c.id} onClick={() => save(c.id)}><b>{c.cp_number ? `№ ${c.cp_number}` : c.number}</b> {c.signed_on && `от ${fmtDate(c.signed_on)}`} <span className="muted">{c.cp_name}</span></button>)}</div>}
    {err && <div className="fi-err">{err}</div>}
  </>;
}
