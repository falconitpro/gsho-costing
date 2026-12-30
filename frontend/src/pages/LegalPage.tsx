import { useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { api } from "../api";
import { can as hasPermission, type Me } from "../types";
import GroupCompanies, { type OwnList } from "../components/GroupCompanies";
import LegalTemplates from "../components/LegalTemplates";
import LegalRules from "../components/LegalRules";
import PoaBlock from "../components/PoaBlock";
import ContractsBlock from "../components/ContractsBlock";
import ClaimsBlock from "../components/ClaimsBlock";
import CourtCases from "../components/CourtCases";
import { CounterpartiesBlock } from "./CounterpartiesPage";
import LegalCompetitors from "../components/LegalCompetitors";
import { Crumbs, EntryGrid, useFetched, type Entry } from "../components/Levels";

// Юридический блок: договоры, претензии, контрагенты (клиенты и поставщики) с закреплёнными реквизитами БЕРГ-ХАУС
// (компании группы с юридическими и банковскими профилями — D-067), доверенности, шаблоны и правила.

type Tab = "courts" | "contracts" | "claims" | "counterparties" | "competitors" | "group" | "poa" | "templates" | "rules";
const TABS: [Tab, string, boolean][] = [["contracts", "Договоры", true], ["claims", "Претензии", true], ["courts", "Судебные дела", true], ["counterparties", "Контрагенты", true], ["competitors", "Конкуренты", true], ["group", "Компании группы", true], ["poa", "Доверенности", true], ["templates", "Шаблоны и примеры", true], ["rules", "Правила и ИИ", true]];

export default function LegalPage({ me }: { me: Me }) {
  const full = me.roles.some((r) => ["cd", "fd", "gd", "lawyer", "admin", "manager"].includes(r.code));   // остальные сотрудники видят только договоры
  const observer = me.roles.every((r) => r.code === "observer");
  // остальные сотрудники — договоры, претензии и контрагенты; наблюдатель — только контрагенты (как раньше)
  const clerk = me.roles.some((r) => r.code === "clerk");   // офис-менеджер: реквизиты, сканы и документы компаний группы
  const tabs = full ? TABS : TABS.filter(([k]) => k === "courts" || k === "counterparties" || (!observer && (k === "contracts" || k === "claims")) || (clerk && k === "group"));
  const loc = useLocation();
  const nav = useNavigate();
  const raw = new URLSearchParams(loc.search).get("tab");
  const asked = (raw === "own" ? "group" : raw) as Tab;   // старая ссылка «Карточка БЕРГ-ХАУС» — вкладка «Компании группы»
  // «Новый вид»: /legal без ?tab= — обзор: основные юридические статусы и входы в подразделы; «прежний вид» — сразу первая вкладка
  const overview = !raw;
  const tab: Tab | "" = overview ? "" : tabs.some(([k]) => k === asked) ? asked : tabs[0][0];
  const can = (k: Tab) => tabs.some(([x]) => x === k);
  const ov = useFetched({ courts: "/api/legal/courts", contracts: can("contracts") ? "/api/legal/contracts" : null, claims: can("claims") ? "/api/legal/claims" : null, poa: can("poa") ? "/api/legal/poa?entity_id=&status=&q=" : null }, overview);
  const sum = (k: string) => ((ov[k] as { summary?: Record<string, number> } | undefined)?.summary) || null;
  const HINTS: Record<Tab, string> = { courts: "споры, материалы, заседания и контроль исполнения", contracts: "реестр договоров, согласование, подписание, обязательства и неустойки", claims: "входящие и исходящие претензии, сроки ответа",
    counterparties: "клиенты и поставщики", competitors: "компании-конкуренты: ИНН, реквизиты, участие в торгах, победы", group: "наши юрлица: реквизиты, сканы, доверенности, договоры; продавец по умолчанию", poa: "доверенности компаний группы, сроки и сканы", templates: "шаблоны договоров и примеры документов", rules: "правила проверки и настройки ИИ" };
  const entryOf = ([k, t]: [Tab, string, boolean]): Entry => {
    const c = sum("contracts"), cl = sum("claims"), p = sum("poa");
    const stats: NonNullable<Entry["stats"]> = [];
    if (k === "courts" && ov.courts) { const data = ov.courts as {items: {stage:string}[];calendar:{late:boolean}[]}; const late=data.calendar.filter(x=>x.late).length; stats.push({value:data.items.filter(x=>x.stage!=="Архив").length,label:"в работе"},{value:late,label:"просрочено",tone:late?"bad":""}); }
    if (k === "contracts" && c) stats.push({ value: c.active ?? 0, label: "действующих" }, { value: c.overdue ?? 0, label: "с просрочкой", tone: c.overdue ? "bad" : "" }, { value: c.no_scan ?? 0, label: "без скана", tone: c.no_scan ? "warn" : "" }, { value: c.expiring ?? 0, label: "истекают", tone: c.expiring ? "warn" : "" });
    if (k === "claims" && cl) stats.push({ value: cl.open ?? 0, label: "в работе" }, { value: cl.signing ?? 0, label: "на подписи", tone: cl.signing ? "warn" : "" }, { value: cl.answer_overdue ?? 0, label: "истёк срок ответа", tone: cl.answer_overdue ? "bad" : "" });
    if (k === "poa" && p) stats.push({ value: p.active ?? 0, label: "действующих" }, { value: p.expiring ?? 0, label: "истекают", tone: p.expiring ? "warn" : "" });
    if (k === "group" && own) {
      const t = own.items.reduce((a, e) => ({ exp: a.exp + (e.stats?.expired || 0), soon: a.soon + (e.stats?.expiring || 0), noscan: a.noscan + (e.stats?.no_scan || 0) }), { exp: 0, soon: 0, noscan: 0 });
      stats.push({ value: own.items.length, label: "компаний" }, { value: t.soon, label: "документов истекают", tone: t.soon ? "warn" : "" }, { value: t.exp, label: "истекли", tone: t.exp ? "bad" : "" }, { value: t.noscan, label: "без скана", tone: t.noscan ? "warn" : "" });
    }
    const att = k === "contracts" && c?.overdue ? `${c.overdue} с просрочкой` : k === "claims" && cl?.answer_overdue ? `${cl.answer_overdue}: истёк срок ответа` : undefined;
    return { key: k, title: t, to: `/legal?tab=${k}`, hint: HINTS[k], stats, attention: att,
      links: k === "counterparties" ? [{ label: "Клиенты", to: "/legal?tab=counterparties&type=clients" }, { label: "Поставщики", to: "/legal?tab=counterparties&type=suppliers" }] : k === "group" && own ? own.items.map((e) => ({ label: e.name, to: `/legal?tab=group&entity=${e.code}` })) : undefined };
  };
  const [own, setOwn] = useState<OwnList | null>(null);
  const [msg, setMsg] = useState("");
  const loadOwn = () => { if (full || clerk) api.get<OwnList>("/api/legal/own").then(setOwn).catch((e) => setMsg((e as Error).message)); };
  useEffect(loadOwn, []);   // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <>
      <Crumbs items={overview ? [{ label: "Рабочее место", to: "/" }, { label: "Юридический блок" }] : [{ label: "Рабочее место", to: "/" }, { label: "Юридический блок", to: "/legal" }, { label: tabs.find(([k]) => k === tab)?.[1] }]} />
      <div className="row" style={{ alignItems: "baseline", gap: 16, flexWrap: "wrap", marginBottom: 10 }}>
        <h1 style={{ margin: 0 }}>Юридический блок</h1>
        <div className="row lg-tabs" style={{ gap: 2, borderBottom: "1px solid var(--line)" }}>
          {<button onClick={() => nav("/legal")} style={{ border: 0, background: "transparent", cursor: "pointer", padding: "8px 14px", fontSize: 15, fontFamily: "inherit",
            fontWeight: overview ? 700 : 500, color: overview ? "var(--ink)" : "var(--muted)", borderBottom: overview ? "3px solid var(--accent)" : "3px solid transparent", marginBottom: -1 }}>Обзор</button>}
          {tabs.map(([k, t, ready]) => (
            <button key={k} disabled={!ready} title={ready ? "" : "появится на следующих этапах"} onClick={() => nav(`/legal?tab=${k}`)} style={{ border: 0, background: "transparent", cursor: ready ? "pointer" : "default", padding: "8px 14px", fontSize: 15, fontFamily: "inherit",
              fontWeight: tab === k ? 700 : 500, color: !ready ? "#b9c0c9" : tab === k ? "var(--ink)" : "var(--muted)", borderBottom: tab === k ? "3px solid var(--accent)" : "3px solid transparent", marginBottom: -1 }}>{t}</button>))}
        </div>
      </div>
      {msg && <div className="alert error">{msg}</div>}
      {overview && <EntryGrid entries={tabs.map(entryOf)} />}
      {tab === "contracts" && <ContractsBlock userId={String(me.id)} />}
      {tab === "claims" && <ClaimsBlock />}
      {tab === "courts" && <CourtCases key={loc.search + me.id} />}
      {tab === "poa" && <PoaBlock />}
      {tab === "templates" && <LegalTemplates />}
      {tab === "rules" && <LegalRules />}
      {tab === "competitors" && <LegalCompetitors />}
      {tab === "group" && (own ? <GroupCompanies own={own} reload={loadOwn} canFinance={hasPermission(me, "finance_section")} /> : <div className="muted">Загрузка…</div>)}
      {tab === "counterparties" && (
        <>
          <h2 style={{ margin: "4px 0 8px" }}>Контрагенты</h2>
          <CounterpartiesBlock me={me} />
        </>)}
    </>
  );
}
