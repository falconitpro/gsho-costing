import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import type { Row, Full, Registry, Catalog, Tab } from "./ContractsBlock";
import "./RegistryDesk.css";

type Filters = { q: string; status: string; direction: string; kind: string; flag: string };
type Props = {
  userId: string; reg: Registry; cat: Catalog; f: Filters; setF: (value: Filters) => void;
  flags: Record<string,string>; busy: boolean; msg: string; retry: () => void;
  create: () => void; open: (id: string, tab: Tab) => void;
};
const empty = { q: "", status: "", direction: "", kind: "", flag: "" };
const modes = ["Реестр", "Просмотр", "Контроль"];
const columns = ["Договор", "Контрагент", "Сумма", "Статус", "Контроль", "Куратор", "Компания", "Подписан", "До", "Оплата", "Сделка"];
const widths = [124,204,135,138,178,155,180,118,118,250,124];
const date = (v: string | null) => v ? v.slice(0,10).split("-").reverse().join(".") : "—";
const sum = (r: Row) => r.amount == null ? "—" : r.amount.toLocaleString("ru-RU", {maximumFractionDigits:2}) + " " + r.currency;
const expiring = (r: Row) => r.status === "active" && r.days_to_expiry != null && r.days_to_expiry <= 30;
const missingScan = (r: Row) => ["active","closed","terminated"].includes(r.status) && !r.has_scan;
const missingTerms = (r: Row) => ["income","expense"].includes(r.direction) && !r.terms_text;
function tasks(r: Row) {
  const out: string[] = [];
  if (r.exec?.overdue) out.push("Просрочено обязательств: " + r.exec.overdue);
  if (expiring(r)) out.push((r.days_to_expiry! < 0 ? "Срок истёк " : "Продление до ") + date(r.valid_to));
  if (r.unconfirmed) out.push("Подтвердить договор");
  if (r.pending?.length) out.push("Ждём: " + r.pending.join(", "));
  else if (r.status === "signing") out.push("Проверить подписание");
  else if (["approval","legal_review"].includes(r.status)) out.push("Проверить согласование");
  if (missingScan(r)) out.push("Запросить скан");
  if (missingTerms(r)) out.push("Уточнить оплату");
  return out;
}
type Prefs = { density: number; visible: number[]; sizes: number[]; saved: {name:string; value:Filters}[] };
const defaults: Prefs = { density: 1, visible: [0,1,2,3,4], sizes: widths, saved: [] };
function readPrefs(key:string): Prefs {
  try {
    const p = JSON.parse(localStorage.getItem(key) || "null");
    if (p && [0,1,2].includes(p.density) && Array.isArray(p.sizes) && p.sizes.length === widths.length && p.sizes.every((x: unknown)=>typeof x==="number"&&x>=108&&x<=520) && Array.isArray(p.visible) && [0,1,2].every(i=>p.visible.includes(i)) && Array.isArray(p.saved)) return p;
  } catch { /* настройка в памяти */ }
  return defaults;
}

type RiskBrief = { id: string; status: string; created_at: string; count: number };
type RiskReport = RiskBrief & {result?: {findings?: {severity:string}[]}};
const reviewStatus: Record<string,string> = {complete:"Завершён",partial:"Частичный",running:"В работе",interrupted:"Прерван",failed:"Ошибка"};
function Preview({row:r,open,close}:{row:Row;open:Props["open"];close:()=>void}) {
  const [detail,setDetail] = useState<Full>();
  const [failed,setFailed] = useState(false);
  const [risk,setRisk] = useState<RiskReport|null>();
  const [riskError,setRiskError] = useState(false);
  useEffect(()=>{
    let live = true;
    setDetail(undefined);setFailed(false);setRisk(undefined);setRiskError(false);
    const url = "/api/legal/contracts/"+r.id;
    api.get<Full>(url).then(async x=>{
      if(!live)return;
      setDetail(x);
      if(!x.can_risk_review)return;
      try {
        const data = await api.get<{reviews:RiskBrief[]}>(url+"/risk-reviews");
        if(!live)return;
        const latest=data.reviews[0];
        if(!latest){setRisk(null);return;}
        setRisk(latest);
        if(["complete","partial"].includes(latest.status)){
          const report=await api.get<RiskReport>(url+"/risk-reviews/"+latest.id);
          if(live)setRisk(report);
        }
      } catch { if(live)setRiskError(true); }
    }).catch(()=>{if(live)setFailed(true);});
    return ()=>{live=false;};
  },[r]);
  const actions = tasks(r);
  return <aside aria-label="Просмотр договора">
    <div className="rd-bar"><strong>{r.number || "Без номера"}</strong><button className="btn ghost" onClick={close}>Закрыть</button></div>
    <h3>{r.cp_name || "Контрагент не указан"}</h3>
    <div>{r.subject || r.title}</div>
    <p>{r.kind_title} · {r.direction_title} · {r.status_title}</p>
    <b>{sum(r)}</b>
    <small>Контроль</small>
    {actions.length ? actions.map(t=><div key={t}>{t}</div>) : "Нет отметок"}
    <small>Куратор</small>{r.curator_name || "Не назначен"}
    <small>Компания группы</small>{r.own_entity_name || "—"}
    {r.cp_number && <div>№ контрагента {r.cp_number}</div>}
    <small>Подписание · окончание</small>{date(r.signed_on)} {r.sign_method==="edo" && "ЭДО"} · {date(r.valid_to)}
    <small>Условия оплаты</small>{r.terms_text || (r.direction === "none" ? "Без оплаты" : "Не заданы")}
    {r.package && <p>Пакет v{r.package.version_no} · {r.package.status_title}</p>}
    {detail?.can_risk_review && <div className="rd-risk"><small>Последний AI-анализ</small>
      {riskError ? "Не удалось загрузить результат" : risk===undefined ? "Загрузка…" : risk===null ? "Проверок пока нет" : <>
        <div>{reviewStatus[risk.status]||risk.status} · {date(risk.created_at)} · замечаний: {risk.count}</div>
        {risk.result?.findings && <div className="rd-bad">Критических: {risk.result.findings.filter(x=>x.severity==="critical").length} · Высоких: {risk.result.findings.filter(x=>x.severity==="high").length}</div>}
        {risk.status==="partial" && <div>Проверка неполная</div>}
      </>}
    </div>}
    <div className="rd-links">
      <button className="btn" onClick={()=>open(r.id,"main")}>Открыть договор</button>
      {r.deal_id && <Link to={"/deals/"+r.deal_id+"?tab=legal"}>Сделка {r.deal_number}</Link>}
      <button className="btn ghost" onClick={()=>open(r.id,"files")}>Документы и переписка</button>
      <button className="btn ghost" onClick={()=>open(r.id,"pay")}>График платежей</button>
      {detail?.finance_url && <Link to={detail.finance_url}>Оплаты в финансах</Link>}
      {detail?.obligations && <button className="btn ghost" onClick={()=>open(r.id,"exec")}>Исполнение и претензии</button>}
      {detail?.can_risk_review && <button className="btn ghost" onClick={()=>open(r.id,"risk")}>AI · Риски и результаты</button>}
    </div>
    {failed && <div role="alert">Связанные данные недоступны</div>}
  </aside>;
}

export default function RegistryDesk({userId,reg,cat,f,setF,flags,busy,msg,retry,create,open}:Props) {
  const key = "bh.registry.v1."+userId;
  const [p,setP] = useState(()=>readPrefs(key));
  const [mode,setMode] = useState(0);
  const [selected,select] = useState("");
  const [settings,configure] = useState(false);
  const [error,setError] = useState("");
  const [exporting,setExporting] = useState(false);
  const [name,setName] = useState("");
  const [sort,order] = useState({col:-1,sign:1});
  const update = (patch:Partial<Prefs>)=>{
    const next = {...p,...patch};
    setP(next);
    try { localStorage.setItem(key,JSON.stringify(next)); }
    catch { setError("Настройки доступны только до закрытия страницы"); }
  };
  const resize = (i:number,w:number)=>update({sizes:p.sizes.map((v,j)=>i===j?Math.max(108,Math.min(520,w)):v)});
  const s = reg.summary;
  const rows = [...reg.items];
  const value = (r:Row)=>[r.number,r.cp_name,r.amount,r.status_title,r.exec?.overdue || 0,r.curator_name,r.own_entity_name,r.signed_on,r.valid_to,r.terms_text,r.deal_number][sort.col];
  if(sort.col>=0) rows.sort((a,b)=>{
    const x=value(a),y=value(b);
    if(x==null || y==null) return Number(x==null)-Number(y==null);
    if(sort.col===2 && a.currency!==b.currency) return sort.sign*a.currency.localeCompare(b.currency);
    return sort.sign*(typeof x==="number" && typeof y==="number" ? x-y : String(x).localeCompare(String(y),"ru",{numeric:true}));
  });
  const active = rows.find(r=>r.id===selected) || (mode===1 ? rows[0] : undefined);
  const close=()=>{select(""); if(mode===1)setMode(0);};
  const cols=columns.map((_,i)=>i).filter(i=>p.visible.includes(i));
  const brief=(r:Row)=><button type="button" className="rd-brief" key={r.id} aria-pressed={active?.id===r.id} onClick={()=>select(r.id)}>
    <b>{r.cp_name || "Без контрагента"}</b><small>{r.number || "Без номера"} · {sum(r)}</small>
    <span>{r.status_title}</span><small className={r.exec?.overdue?"rd-bad":""}>{tasks(r)[0] || r.subject}</small>
  </button>;
  const groups = [
    {title:"Сроки и исполнение",items:rows.filter(r=>r.exec?.overdue || expiring(r))},
    {title:"Согласование и подпись",items:rows.filter(r=>r.pending?.length || r.unconfirmed || ["approval","legal_review","signing"].includes(r.status))},
    {title:"Скан и условия",items:rows.filter(r=>missingScan(r)||missingTerms(r))}
  ];
  const excel=async()=>{
    setExporting(true); setError("");
    try { await api.download("/api/legal/contracts/export.xlsx?"+new URLSearchParams(f),"contracts.xlsx"); }
    catch(e){setError((e as Error).message);}
    finally{setExporting(false);}
  };
  return <section className={"rd rd-density"+p.density} onKeyDown={e=>{if(e.key==="Escape" && active)close();}}>
    <div className="rd-bar">
      <h2>Реестр договоров</h2>
      <div className="rd-modes">{modes.map((m,i)=><button key={m} aria-pressed={i===mode} onClick={()=>{setMode(i);select("");}}>{m}</button>)}</div>
      <button className="btn add" onClick={create}>Договор</button>
    </div>
    <div className="rd-tools">
      <input type="search" aria-label="Поиск по договорам" placeholder="Номер, контрагент, предмет…" value={f.q} onChange={e=>setF({...f,q:e.target.value})}/>
      <select aria-label="Направление" value={f.direction} onChange={e=>setF({...f,direction:e.target.value})}><option value="">Все направления</option>{Object.entries(cat.directions).map(([v,t])=><option key={v} value={v}>{t}</option>)}</select>
      <select aria-label="Вид" value={f.kind} onChange={e=>setF({...f,kind:e.target.value})}><option value="">Все виды</option>{Object.entries(cat.kinds).map(([v,t])=><option key={v} value={v}>{t.title}</option>)}</select>
      <select aria-label="Статус" value={f.status} onChange={e=>setF({...f,status:e.target.value})}><option value="">Все статусы</option>{Object.entries(cat.statuses).map(([v,t])=><option key={v} value={v}>{t}</option>)}</select>
      <button className="btn ghost" onClick={()=>setF(empty)}>Сбросить</button>
    </div>
    <div className="rd-tools rd-flags">
      {Object.entries({"":"Все",...flags}).map(([v,t])=><button key={v} aria-pressed={f.flag===v} onClick={()=>setF({...f,flag:f.flag===v?"":v})}>{t} <b className={v==="overdue" && s[v]?"rd-bad":""}>{s[v||"total"]||0}</b></button>)}
    </div>
    <div className="rd-tools">
      <span className="rd-info" aria-live="polite">{busy?"Обновление…":"Найдено: "+rows.length} · Действуют: {s.active || 0} · Проекты: {s.draft || 0}</span>
      <button className="btn ghost" aria-expanded={settings} onClick={()=>configure(!settings)}>Настроить вид</button>
      <button className="btn ghost" disabled={busy||!!msg||exporting||!rows.length} onClick={excel}>{exporting?"Выгрузка…":"Excel ↓"}</button>
    </div>
    {!!(s.penalties_in_rub||s.penalties_out_rub) && <div className="rd-info">Неустойки по всем отметкам · к получению {(s.penalties_in_rub||0).toLocaleString("ru-RU")} ₽ · к уплате {(s.penalties_out_rub||0).toLocaleString("ru-RU")} ₽</div>}
    {settings && <div className="rd-settings">
      <div className="rd-tools">{columns.map((t,i)=><label key={t}><input type="checkbox" disabled={i<3} checked={cols.includes(i)} onChange={()=>update({visible:cols.includes(i)?cols.filter(x=>x!==i):[...cols,i]})}/>{t}</label>)}</div>
      <div className="rd-tools"><select aria-label="Плотность" value={p.density} onChange={e=>update({density:Number(e.target.value)})}>{["Компактная","Стандартная","Комфортная"].map((t,i)=><option key={t} value={i}>{t}</option>)}</select>
      <button className="btn ghost" onClick={()=>update({...defaults,saved:p.saved})}>Сбросить вид</button></div>
      <div className="rd-tools"><input placeholder="Название фильтра" aria-label="Название фильтра" value={name} maxLength={40} onChange={e=>setName(e.target.value)}/>
      <button className="btn" disabled={!name.trim()||p.saved.some(x=>x.name===name.trim())} onClick={()=>{update({saved:[...p.saved,{name:name.trim(),value:f}]});setName("");}}>Сохранить фильтр</button></div>
    </div>}
    {!!p.saved.length && <div className="rd-tools">{p.saved.map(x=><span key={x.name}><button className="btn ghost" onClick={()=>setF(x.value)}>{x.name}</button>{settings && <button className="btn ghost" aria-label={"Удалить фильтр "+x.name} onClick={()=>update({saved:p.saved.filter(a=>a!==x)})}>×</button>}</span>)}</div>}
    {error && <div role="alert">{error}</div>}
    {msg ? <div role="alert">{msg} <button className="btn" onClick={retry}>Повторить</button></div> :
    !rows.length ? <p>{busy?"Загрузка…":"Договоров не найдено"}</p> :
    <div className={"rd-work"+(active?" rd-split":"")+(mode===1?" rd-reader":"")} aria-busy={busy}>
      <div className="rd-body">
        {mode===2 ? <div className="rd-board">{groups.map(g=><div key={g.title}><strong>{g.title} · {g.items.length}</strong>{g.items.map(brief)}</div>)}</div> :
        mode===1 ? rows.map(brief) : <>
          <div className="rd-mobile">{rows.map(brief)}</div>
          <table style={{minWidth:cols.reduce((a,i)=>a+p.sizes[i],0)}}>
            <colgroup>{cols.map(i=><col key={i} style={{width:p.sizes[i]}}/>)}</colgroup>
            <thead><tr>{cols.map(i=><th key={i} aria-sort={sort.col!==i?"none":sort.sign===1?"ascending":"descending"}>
              <button onClick={()=>order({col:i,sign:sort.col===i?-sort.sign:1})} title={i===2?"Сортировка по валюте и сумме":undefined}>{columns[i]}{sort.col===i?(sort.sign===1?" ↑":" ↓"):""}</button>
              <span className="rd-grip" role="separator" aria-label={"Ширина: "+columns[i]} aria-orientation="vertical" aria-valuenow={p.sizes[i]} aria-valuemin={108} aria-valuemax={520} tabIndex={0}
                onKeyDown={e=>{if(["ArrowLeft","ArrowRight"].includes(e.key)){e.preventDefault();resize(i,p.sizes[i]+(e.key==="ArrowLeft"?-12:12));}}}
                onPointerDown={e=>{e.currentTarget.setPointerCapture(e.pointerId);e.currentTarget.dataset.origin=String(e.clientX-p.sizes[i]);}}
                onPointerMove={e=>{if(e.currentTarget.hasPointerCapture(e.pointerId))resize(i,e.clientX-Number(e.currentTarget.dataset.origin));}}/>
            </th>)}</tr></thead>
            <tbody>{rows.map(r=>{
              const a=tasks(r);
              const cells=[
                <><button className="rd-number" onClick={e=>{e.stopPropagation();open(r.id,"main");}}>{r.number||"Без номера"}</button><small>{r.kind_title}</small></>,
                <><button className="rd-name" aria-expanded={active?.id===r.id}>{r.cp_name||"Без контрагента"}</button><small>{r.subject||r.title}</small></>,
                <><b>{sum(r)}</b><small>{r.direction_title}</small></>,
                <><span className={"rd-state rd-"+r.status}>{r.status_title}</span><small>{r.curator_name}</small></>,
                <><span className={r.exec?.overdue?"rd-bad":""}>{a[0]||"—"}</span>{a.length>1 && <small>Ещё отметок: {a.length-1}</small>}</>,
                r.curator_name,r.own_entity_name,date(r.signed_on),date(r.valid_to),<small>{r.terms_text||"—"}</small>,r.deal_number];
              return <tr key={r.id} className={active?.id===r.id?"rd-selected":""} onClick={()=>select(active?.id===r.id?"":r.id)}>
                {cols.map(i=><td key={i} className={i===2?"rd-amount":""}>{cells[i]||"—"}</td>)}
              </tr>;
            })}</tbody>
          </table>
        </>}
      </div>
      {active && <Preview key={active.id} row={active} open={open} close={close}/>}
    </div>}
  </section>;
}

