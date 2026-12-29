import { useEffect, useRef, useState, type ReactNode } from "react";
import { api } from "../../api";
import { FILTER_KEYS, periodText, shift, span, VIEW_KEYS, type Category, type Go, type Period, type View } from "./opsModel";

type Acc = { id: string; title: string; currency: string; bank_name: string; account_masked: string };
const CP: Record<string, string> = { client: "Клиенты", factory: "Поставщики", other: "Прочие контрагенты", own: "Компании группы", person: "Физлица", none: "Без карточки" };
const ST: Record<string, string> = { posted: "Проведена", draft: "Черновик", needs_reconciliation: "Требует сверки", reversed: "Сторнирована" };
const OR: Record<string, string> = { manual: "Введены вручную", legacy: "Старые отметки оплаты", reversal: "Сторно" };
const PER = [["month", "Месяц"], ["quarter", "Квартал"], ["year", "Год"], ["all", "Всё"], ["range", "Период"]] as const;

/** Раскрывающееся меню: закрывается щелчком мимо и Esc. */
function Menu({ label, on, children, right }: { label: string; on?: boolean; children: (close: () => void) => ReactNode; right?: boolean }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const out = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", out); document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("mousedown", out); document.removeEventListener("keydown", esc); };
  }, [open]);
  return <div className="ops-menu" ref={box}><button className={`ops-drop${on ? " on" : ""}`} aria-expanded={open} onClick={() => setOpen(!open)}>{label} ▾</button>{open && <div className={`ops-pop${right ? " right" : ""}`}>{children(() => setOpen(false))}</div>}</div>;
}

export default function OpsFilters({ sp, go, today, period, accounts, catalog, party, actions, turnover }: { sp: URLSearchParams; go: Go; today: string; period: Period; accounts: Acc[]; catalog: Category[]; party: string; actions: ReactNode; turnover?: boolean }) {
  const g = (k: string) => sp.get(k) || "";
  const [more, setMore] = useState(false);
  const inUrl = g("find");
  const [find, setFind] = useState(inUrl);
  const goRef = useRef(go);
  goRef.current = go;
  const typed = useRef(inUrl);
  useEffect(() => { if (inUrl !== typed.current) { typed.current = inUrl; setFind(inUrl); } }, [inUrl]);   // «назад», сброс, сохранённый вид
  useEffect(() => {
    if (find.trim() === typed.current) return;
    const h = setTimeout(() => { typed.current = find.trim(); goRef.current({ find: find.trim() }); }, 400);
    return () => clearTimeout(h);
  }, [find]);
  const accs = g("account").split(",").filter(Boolean);
  const extra = ["article", "cpt", "withc", "doc", "smin", "smax", "tx_status", "origin", "unallocated", "withdrawn"].filter((k) => g(k));
  const chips: [string, string][] = [];
  const chip = (k: string, t: string) => { if (g(k)) chips.push([k, t]); };
  chip("cpk", `Контрагент: ${party || "выбран"}`);
  chip("article", `Статья: ${g("article").split(",").map((c) => catalog.find((x) => x.code === c)?.title || c).join(", ")}`);
  chip("cpt", CP[g("cpt")]);
  chip("withc", g("withc") === "no" ? "Без договора" : "С договором");
  chip("doc", `Договор: ${g("docn") || "выбран"}`);
  chip("smin", `От ${g("smin")}`);
  chip("smax", `До ${g("smax")}`);
  chip("tx_status", ST[g("tx_status")]);
  chip("origin", OR[g("origin")]);
  chip("unallocated", "Не разнесены");
  chip("withdrawn", "С отозванными");
  const ccys = [...new Set(accounts.map((a) => a.currency))];
  const setPer = (k: (typeof PER)[number][0]) => {
    if (k === "all") return go({ per: "all", since: null, till: null });
    if (k === "range") return go({ per: "range", since: period.from, till: period.to });
    const at = !period.from || (period.from <= today && (!period.to || today <= period.to)) ? today : period.from;
    go({ per: k, since: span(k, at).from, till: null });
  };
  const step = (n: number) => go({ per: period.kind, since: shift(period, n).from, till: null });
  return (
    <>
      <div className="ops-line">
        <div className="seg" role="group" aria-label="Период">{PER.map(([k, t]) => <button key={k} className={period.kind === k ? "on" : ""} aria-pressed={period.kind === k} onClick={() => setPer(k)}>{t}</button>)}</div>
        {period.kind === "range" ? <div className="ops-range"><input type="date" aria-label="С даты" value={period.from} max={period.to || undefined} onChange={(e) => go({ per: "range", since: e.target.value })} /><span>–</span>
          <input type="date" aria-label="По дату" value={period.to} min={period.from || undefined} onChange={(e) => go({ per: "range", till: e.target.value })} /></div>
          : period.kind !== "all" && <div className="ops-step"><button aria-label="Предыдущий период" onClick={() => step(-1)}>‹</button><b>{periodText(period)}</b><button aria-label="Следующий период" disabled={period.to >= today} onClick={() => step(1)}>›</button></div>}
        <div className="ops-acts">{!turnover && <Views sp={sp} go={go} />}{actions}</div>
      </div>
      <div className="ops-line">
        <div className="seg" role="group" aria-label="Направление">{[["", "Все"], ["in", "Приход"], ["out", "Расход"]].map(([k, t]) => <button key={k} className={g("flow") === k ? "on" : ""} aria-pressed={g("flow") === k} onClick={() => go({ flow: k })}>{t}</button>)}</div>
        <Menu label={accs.length === 0 ? "Все счета" : accs.length === 1 ? accounts.find((a) => a.id === accs[0])?.title || "Счёт" : `Счета: ${accs.length}`} on={accs.length > 0}>{() => <>
          {accounts.map((a) => <label key={a.id} className="ops-opt"><input type="checkbox" checked={accs.includes(a.id)} onChange={(e) => go({ account: (e.target.checked ? [...accs, a.id] : accs.filter((x) => x !== a.id)).join(",") })} />
            <span>{a.title}<small>{[a.bank_name, a.account_masked].filter(Boolean).join(" ")}</small></span><b>{a.currency}</b></label>)}
          {accounts.length === 0 && <div className="muted">Счетов нет</div>}
          {accs.length > 0 && <button className="ops-link" onClick={() => go({ account: null })}>Все счета</button>}</>}</Menu>
        {ccys.length > 1 && <select className="ops-sel" aria-label="Валюта" value={g("ccy")} onChange={(e) => go({ ccy: e.target.value })}><option value="">Все валюты</option>{ccys.map((c) => <option key={c}>{c}</option>)}</select>}
        <input className="ops-find" type="search" placeholder={turnover ? "Назначение, номер или сумма" : "Контрагент, ИНН, назначение или сумма"} aria-label="Поиск по операциям" value={find} onChange={(e) => setFind(e.target.value)} />
        <button className={`ops-drop${extra.length ? " on" : ""}`} aria-expanded={more} onClick={() => setMore(!more)}>Ещё фильтры{extra.length ? `: ${extra.length}` : ""}</button>
      </div>
      {more && <div className="ops-extra">
        <label>Статья<select value={g("article")} onChange={(e) => go({ article: e.target.value })}><option value="">Любая</option>{catalog.map((c) => <option key={c.code} value={c.code}>{c.title}</option>)}</select></label>
        <label>Тип контрагента<select value={g("cpt")} onChange={(e) => go({ cpt: e.target.value })}><option value="">Любой</option>{Object.entries(CP).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
        <label>Договор<select value={g("withc")} onChange={(e) => go({ withc: e.target.value })}><option value="">Не важно</option><option value="yes">Привязан</option><option value="no">Не привязан</option></select></label>
        <Num label="Сумма от" value={g("smin")} set={(v) => go({ smin: v })} /><Num label="Сумма до" value={g("smax")} set={(v) => go({ smax: v })} />
        {!turnover && <><label>Состояние<select value={g("tx_status")} onChange={(e) => go({ tx_status: e.target.value })}><option value="">Любое</option>{Object.entries(ST).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
        <label>Источник<select value={g("origin")} onChange={(e) => go({ origin: e.target.value })}><option value="">Любой</option>{Object.entries(OR).map(([k, t]) => <option key={k} value={k}>{t}</option>)}</select></label>
        <label className="ops-chk"><input type="checkbox" checked={g("unallocated") === "1"} onChange={(e) => go({ unallocated: e.target.checked ? "1" : null })} /> Не разнесены</label>
        <label className="ops-chk"><input type="checkbox" checked={g("withdrawn") === "1"} onChange={(e) => go({ withdrawn: e.target.checked ? "1" : null })} /> Показать отозванные</label></>}
      </div>}
      {FILTER_KEYS.some((k) => g(k)) && <div className="ops-chips">{chips.map(([k, t]) => <button key={k} className="ops-chip" aria-label={`Убрать фильтр: ${t}`} onClick={() => go({ [k]: null })}>{t} ×</button>)}
        <button className="ops-link" onClick={() => go(Object.fromEntries(FILTER_KEYS.map((k) => [k, null])))}>Сбросить фильтры</button></div>}
    </>
  );
}

/** Сумма применяется по Enter и при уходе из поля — не на каждую цифру. */
function Num({ label, value, set }: { label: string; value: string; set: (v: string) => void }) {
  const [v, setV] = useState(value);
  useEffect(() => setV(value), [value]);
  const done = () => { const x = v.replace(/[^\d.,]/g, "").replace(",", "."); if (x !== value) set(x); };
  return <label>{label}<input inputMode="decimal" value={v} onChange={(e) => setV(e.target.value)} onBlur={done} onKeyDown={(e) => { if (e.key === "Enter") done(); }} /></label>;
}

/** Личные сохранённые виды: фильтры, период и группировка. */
const VIEWS = "/api/finance/transactions/views";
function Views({ sp, go }: { sp: URLSearchParams; go: Go }) {
  const [list, setList] = useState<View[]>([]);
  const [title, setTitle] = useState("");
  const [err, setErr] = useState("");
  const load = () => api.get<View[]>(VIEWS).then(setList).catch((e) => setErr((e as Error).message));
  useEffect(() => { load(); }, []);
  const apply = (v: View) => { const p = new URLSearchParams(v.query); go({ ...Object.fromEntries(VIEW_KEYS.map((k) => [k, p.get(k)])), tx: null }); };
  const save = () => {
    const p = new URLSearchParams();
    VIEW_KEYS.forEach((k) => { const x = sp.get(k); if (x) p.set(k, x); });
    setErr("");
    api.post(VIEWS, { title: title.trim(), query: p.toString() }).then(() => { setTitle(""); load(); }).catch((e) => setErr((e as Error).message));
  };
  return <Menu label="Мои виды" right>{(close) => <>
    {list.length === 0 && <div className="muted ops-hint">Настройте фильтры и сохраните их, например «Налоги за квартал».</div>}
    {list.map((v) => <div key={v.id} className="ops-view"><button onClick={() => { apply(v); close(); }}>{v.title}</button><button className="x" aria-label={`Удалить вид «${v.title}»`} onClick={() => api.del(`${VIEWS}/${v.id}`).then(load).catch((e) => setErr((e as Error).message))}>×</button></div>)}
    <form className="ops-save" onSubmit={(e) => { e.preventDefault(); if (title.trim()) save(); }}><input maxLength={80} placeholder="Название вида" aria-label="Название вида" value={title} onChange={(e) => setTitle(e.target.value)} /><button className="btn secondary" disabled={!title.trim()}>Сохранить</button></form>
    {err && <div className="fi-err">{err}</div>}</>}</Menu>;
}
