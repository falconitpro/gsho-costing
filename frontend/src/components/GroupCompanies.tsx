/** Юридический блок → «Компании группы»: у каждого юрлица — свои реквизиты, сканы, доверенности, договоры и настройки.
 * Продавец по умолчанию для новых сделок задаёт ЗГД; продавцов клиентам может быть несколько (второе юрлицо в РФ). */
import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api";
import LegalProfileBlock from "./LegalProfileBlock";
import PoaBlock from "./PoaBlock";
import ContractsBlock from "./ContractsBlock";
import { askConfirm } from "./Dialogs";

export type Own = { id: string; code: string; name: string; country: string; currency: string; sells_to_clients: boolean; is_active: boolean; is_default_seller?: boolean;
  warehouse?: string; is_employer?: boolean; doc_prefix?: string; notes?: string; channels?: Record<string, string>;
  stats?: { docs: number; no_scan: number; expired: number; expiring: number; contracts: number; deals: number };
  profiles: { id: string; summary: string; check_status_title: string; banks: { status: string; verified: boolean; currency: string }[] }[] };
export type OwnList = { items: Own[]; can_edit: boolean; can_manage?: boolean; can_set_default?: boolean; can_change_filled?: boolean; can_poa?: boolean; can_contracts?: boolean };
type Sec = "req" | "poa" | "contracts" | "settings";
const SECS: [Sec, string][] = [["req", "Реквизиты, счета и документы"], ["poa", "Доверенности"], ["contracts", "Договоры"], ["settings", "Настройки"]];
type Meta = { warehouse_kinds: Record<string, string>; currencies: string[] };
const EMPTY = { code: "", name: "", country: "RU", currency: "RUB", warehouse: "none", sells_to_clients: false, is_active: true, notes: "" };

export default function GroupCompanies({ own, reload, canFinance }: { own: OwnList; reload: () => void; canFinance: boolean }) {
  const loc = useLocation();
  const nav = useNavigate();
  const qs = new URLSearchParams(loc.search);
  const byCode = own.items.find((x) => x.code === qs.get("entity") || x.id === qs.get("entity"));
  const cur = byCode || own.items.find((x) => x.is_default_seller) || own.items.find((x) => x.sells_to_clients) || own.items[0];
  const sec = (SECS.some(([k]) => k === qs.get("sec")) ? qs.get("sec") : "req") as Sec;
  const go = (code: string, s: Sec = sec) => { const n = new URLSearchParams(loc.search); n.set("tab", "group"); n.set("entity", code); n.set("sec", s); nav(`/legal?${n}`, { replace: true }); };
  const [adding, setAdding] = useState(false);
  const sellers = own.items.filter((x) => x.sells_to_clients && x.is_active);
  return (
    <div className="gc-layout">
      <aside className="gc-list" aria-label="Компании группы">
        {own.items.map((e) => {
          const s = e.stats;
          const banks = e.profiles[0]?.banks.filter((b) => b.status === "active") || [];
          return <button key={e.id} type="button" className={"gc-item" + (cur?.id === e.id ? " on" : "") + (e.is_active ? "" : " off")} aria-current={cur?.id === e.id} onClick={() => go(e.code)}>
            <span className="gc-name">{e.name}</span>
            <span className="gc-tags"><span className="badge">{e.code.toUpperCase()}</span>{e.is_default_seller && <span className="badge ok" title="продавец по умолчанию для новых сделок">продавец по умолчанию</span>}
              {e.sells_to_clients && !e.is_default_seller && <span className="badge">продаёт клиентам</span>}{e.is_employer && <span className="badge">работодатель</span>}{!e.is_active && <span className="badge">не действует</span>}</span>
            <span className="gc-sub">{e.country} · {e.currency} · {e.profiles[0] ? e.profiles[0].check_status_title : "профиля нет"} · счетов: {banks.length}</span>
            {s && <span className="gc-sub">документов {s.docs}{s.no_scan ? <> · <span className="gc-warn">без скана {s.no_scan}</span></> : null}{s.expired ? <> · <span className="gc-bad">истекли {s.expired}</span></> : null}
              {s.expiring ? <> · <span className="gc-warn">истекают {s.expiring}</span></> : null} · договоров {s.contracts}{e.sells_to_clients ? ` · сделок ${s.deals}` : ""}</span>}
          </button>;
        })}
        {own.can_manage && <button type="button" className="btn add" onClick={() => setAdding(!adding)}>+ компания группы</button>}
        {sellers.length > 1 && <p className="muted gc-note">Продают клиентам: {sellers.length}. Новая сделка получает продавца по умолчанию; в сделке продавца меняют ФД, ЗГД или КД.</p>}
      </aside>
      <section className="gc-main">
        {adding && <EntityForm title="Новая компания группы" init={EMPTY} onDone={(code) => { setAdding(false); reload(); if (code) go(code, "req"); }} />}
        {cur && <>
          <div className="gc-head">
            <h2>{cur.name}</h2>
            {canFinance && <Link className="btn ghost" to={`/finance?tab=liquidity&bankEntity=${encodeURIComponent(cur.id)}`}>Счета и выписки</Link>}
            {cur.is_default_seller ? <span className="badge ok">продавец по умолчанию</span>
              : cur.sells_to_clients && cur.is_active && own.can_set_default && <button type="button" className="btn ghost" onClick={async () => {
                if (!(await askConfirm(`Сделать «${cur.name}» продавцом по умолчанию для новых сделок? Уже заведённые сделки не изменятся.`))) return;
                await api.post(`/api/legal/own/${cur.id}/default-seller`); reload();
              }}>Сделать продавцом по умолчанию</button>}
          </div>
          <div className="tabs gc-tabs" role="tablist">
            {SECS.filter(([k]) => (k !== "settings" || own.can_manage) && (k !== "poa" || own.can_poa !== false) && (k !== "contracts" || own.can_contracts !== false)).map(([k, t]) => <button key={k} role="tab" aria-selected={sec === k} className={sec === k ? "active" : ""} onClick={() => go(cur.code, k)}>{t}</button>)}
          </div>
          {sec === "req" && <LegalProfileBlock key={cur.id} ownerKind="own" ownerId={cur.id} title={`Юридический профиль — ${cur.name}`} />}
          {sec === "poa" && own.can_poa !== false && <PoaBlock key={cur.id} entityId={cur.id} compact />}
          {sec === "contracts" && own.can_contracts !== false && <ContractsBlock key={cur.id} entityId={cur.id} compact />}
          {sec === "settings" && own.can_manage && <EntityForm key={cur.id} title="Настройки компании" id={cur.id} default_seller={!!cur.is_default_seller} canChange={own.can_change_filled !== false}
            init={{ code: cur.code, name: cur.name, country: cur.country, currency: cur.currency, warehouse: cur.warehouse || "none", sells_to_clients: cur.sells_to_clients, is_active: cur.is_active, notes: cur.notes || "" }}
            channels={cur.channels} onDone={(code) => { reload(); if (code && code !== cur.code) go(code, "settings"); }} />}
        </>}
      </section>
    </div>
  );
}

function EntityForm({ title, id, init, channels, default_seller, canChange = true, onDone }: { title: string; id?: string; init: typeof EMPTY; channels?: Record<string, string>; default_seller?: boolean; canChange?: boolean; onDone: (code?: string) => void }) {
  const [v, setV] = useState(init);
  // существующая компания: заполненные поля открываются кнопкой «Изменить» (ЗГД, ФД, юрист, КД)
  const [open, setOpen] = useState(!id);
  const lk = (orig: unknown) => !open && !(orig == null || orig === "");
  const [ch, setCh] = useState<Record<string, string>>(channels || {});
  const [meta, setMeta] = useState<Meta | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.get<Meta>("/api/parts/meta").then(setMeta).catch(() => setMeta(null)); }, []);
  const save = async () => {
    setBusy(true); setErr("");
    try {
      const body = { ...v, channels: { mail_profile: ch.mail_profile || "", mail_from: ch.mail_from || "", wecom_profile: ch.wecom_profile || "" } };
      const r = id ? await api.put<{ code: string }>(`/api/parts/entities/${id}`, body) : await api.post<{ code: string }>("/api/parts/entities", body);
      onDone(r.code);
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  return <div className="card gc-form">
    <b>{title}</b>
    <div className="grid cols-3">
      <label className="f">Название<input value={v.name} disabled={lk(init.name)} onChange={(e) => setV({ ...v, name: e.target.value })} placeholder="ООО «…»" /></label>
      <label className="f">Код (латиница)<input value={v.code} disabled={lk(init.code)} maxLength={16} onChange={(e) => setV({ ...v, code: e.target.value })} placeholder="ru2" /></label>
      <label className="f">Страна<input value={v.country} disabled={lk(init.country)} onChange={(e) => setV({ ...v, country: e.target.value })} placeholder="RU" /></label>
      <label className="f">Валюта учёта<select value={v.currency} disabled={!open} onChange={(e) => setV({ ...v, currency: e.target.value })}>{(meta?.currencies || [v.currency]).map((c) => <option key={c}>{c}</option>)}</select></label>
      <label className="f">Склад<select value={v.warehouse} disabled={!open} onChange={(e) => setV({ ...v, warehouse: e.target.value })}>
        {Object.entries(meta?.warehouse_kinds || { none: "нет склада" }).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
      <label className="f">Почтовый профиль<input value={ch.mail_profile || ""} disabled={lk((channels || {}).mail_profile)} onChange={(e) => setCh({ ...ch, mail_profile: e.target.value })} /></label>
      <label className="f">Адрес отправителя<input value={ch.mail_from || ""} disabled={lk((channels || {}).mail_from)} onChange={(e) => setCh({ ...ch, mail_from: e.target.value })} /></label>
      <label className="f">Профиль WeCom<input value={ch.wecom_profile || ""} disabled={lk((channels || {}).wecom_profile)} onChange={(e) => setCh({ ...ch, wecom_profile: e.target.value })} /></label>
      <label className="f">Примечание<input value={v.notes} disabled={lk(init.notes)} onChange={(e) => setV({ ...v, notes: e.target.value })} /></label>
    </div>
    <div className="row gc-checks">
      <label title={default_seller ? "продавец по умолчанию — сначала назначьте другого" : ""}><input type="checkbox" checked={v.sells_to_clients} disabled={default_seller || !open} onChange={(e) => setV({ ...v, sells_to_clients: e.target.checked })} /> продаёт клиентам</label>
      <label><input type="checkbox" checked={v.is_active} disabled={default_seller || !open} onChange={(e) => setV({ ...v, is_active: e.target.checked })} /> действует</label>
    </div>
    <p className="muted gc-note">Пароли и ключи почты и WeCom хранятся только в настройках сервера.</p>
    {err && <div className="alert error">{err}</div>}
    {!open && <div className="lp-lock">Заполненные поля защищены от правки.{canChange ? <button type="button" className="btn ghost" onClick={() => setOpen(true)}>Изменить</button>
      : <span className="muted">Изменить могут ЗГД, ФД, юрист или КД.</span>}</div>}
    <div className="row gc-acts">{open && <button type="button" className="btn primary" disabled={busy || !v.name.trim() || !v.code.trim()} onClick={save}>Сохранить</button>}
      {id && open && <button type="button" className="btn ghost" onClick={() => { setV(init); setCh(channels || {}); setOpen(false); }}>Отмена</button>}
      {!id && <button type="button" className="btn ghost" onClick={() => onDone()}>Отмена</button>}</div>
  </div>;
}
