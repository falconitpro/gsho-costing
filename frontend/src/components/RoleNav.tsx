import { useEffect, useRef, useState } from "react";
import { NavLink, useLocation } from "react-router-dom";
import type { Me } from "../types";
import { isNewUi } from "../uiMode";

/** Меню по роли (D-097): 4–5 главных пунктов роли в строке, остальные доступные — в «Ещё».
 *  Права не меняются: в «Ещё» те же разделы, что были в меню; у нескольких ролей главные пункты объединяются. */

export type NavItem = { key: string; to: string; label: string; end?: boolean };
type Item = NavItem;
const ITEMS: Item[] = [
  { key: "work", to: "/", label: "Рабочее место", end: true },
  { key: "deals", to: "/deals", label: "Сделки" },
  { key: "clients", to: "/clients", label: "Клиенты" },   // D-212: первым уровнем, а не внутри «Юридический блок → Контрагенты»
  { key: "tasks", to: "/tasks", label: "Задачи" },
  { key: "assignments", to: "/assignments", label: "Поручения" },
  { key: "board", to: "/board", label: "Доска" },
  { key: "summary", to: "/summary", label: "Сводка" },
  { key: "china", to: "/china", label: "Китай" },   // D-251
  { key: "fleet", to: "/fleet", label: "Парк" },     // D-257
  { key: "finance", to: "/finance", label: "Финансы" },
  { key: "plan", to: "/plan", label: "План и бюджет" },   // D-284
  { key: "legal", to: "/legal", label: "Юридический блок" },
  { key: "office", to: "/office", label: "Документооборот" },
  { key: "service", to: "/service", label: "Сервис" },
  { key: "hr", to: "/hr", label: "Персонал" },
  { key: "catalog", to: "/catalog", label: "Каталог" },
  { key: "supply", to: "/supply", label: "Снабжение и склад" },
  { key: "quality", to: "/data-quality", label: "Качество данных" },   // D-249
  { key: "settings", to: "/settings", label: "Настройки" },
];
// D-212: главные разделы роли (не больше 6–7); остальные доступные — в «Ещё» (в боковой панели — раскрывающийся список)
const PRIMARY: Record<string, string[]> = {
  manager: ["work", "deals", "clients", "tasks", "catalog"],
  logistician: ["work", "deals", "tasks", "supply", "summary"],
  service_head: ["work", "service", "fleet", "clients", "deals", "tasks", "supply"],   // D-257: «Парк» — главный пункт сервиса
  purchasing: ["work", "supply", "catalog", "tasks"],
  cd: ["work", "deals", "clients", "tasks", "board", "summary"],
  fd: ["work", "finance", "deals", "board", "tasks", "hr"],
  gd: ["work", "deals", "clients", "board", "summary", "finance", "tasks"],   // D-300: поручения — вкладка раздела «Задачи»
  lawyer: ["work", "legal", "clients", "deals", "tasks"],
  admin: ["work", "settings", "quality", "deals"],
  observer: ["work", "deals", "board"],
  clerk: ["work", "office", "legal", "tasks"],   // 10.12.2026: офис-менеджер ведёт реквизиты и сканы компаний группы
  engineer: ["work", "service", "fleet", "tasks", "catalog"],   // D-181: сделок и юр. блока инженер не видит
  payroll: ["work", "hr", "finance", "office", "tasks"],   // D-205: бухгалтер по зарплате — «Персонал»; D-263: и выписки в «Финансах»
  accountant: ["work", "finance", "legal", "tasks"],   // D-263: бухгалтер — выписки, операции, договоры из выписок
  intl_cn: ["work", "china", "deals", "finance", "legal", "tasks"],
  warranty: ["work", "fleet", "service", "supply", "tasks"],   // D-257: специалист по гарантии — парк, сервис, претензии заводу (в «Снабжении»)   // D-246: международные проекты (Китай) — сделки, деньги и договоры направления
};

/** Разделы роли: все доступные и «главные» (D-097). Один источник для верхнего меню и боковой панели «Нового вида» (D-159). */
export function navItems(me: Me): { items: NavItem[]; primary: Set<string> } {
  const codes = me.roles.map((r) => r.code);
  const has = (...r: string[]) => codes.some((c) => r.includes(c));
  const perm = (g: string) => (me.perms?.[g] ?? 0) >= 1;
  const onlyEngineer = codes.length > 0 && codes.every((c) => c === "engineer" || c === "payroll" || c === "warranty" || c === "accountant");   // D-263: и бухгалтер — без реестра сделок   // D-257: и специалист по гарантии — без реестра сделок   // D-205: и бухгалтер по зарплате — без сделок и юр. блока
  const allowed: Record<string, boolean> = {
    work: true, deals: !onlyEngineer, clients: !onlyEngineer, tasks: true, assignments: false, legal: !onlyEngineer || has("accountant", "payroll"),   // D-263: договоры из выписок
    catalog: !(codes.length > 0 && codes.every((c) => c === "payroll")), settings: true,
    board: has("cd", "fd", "gd", "observer"),
    china: has("intl_cn", "gd", "cd", "fd"),   // D-251: сводка китайского направления
    fleet: (me.perms?.client_fleet ?? 0) >= 1,   // D-257: по группе доступа «Клиенты: парк техники»
    quality: has("gd", "admin", "fd", "cd", "lawyer", "purchasing"),   // D-249: каждый видит свой участок проверок
    summary: has("cd", "fd", "gd", "logistician", "service_head", "purchasing", "manager"),
    finance: perm("finance_section"),
    plan: perm("fin_plan") || (perm("finance_section") && has("accountant", "payroll")),   // D-284: финансовое планирование; D-287: бухгалтер — статьи расходов
    supply: has("cd", "fd", "gd", "admin", "logistician", "manager", "purchasing", "service_head", "warranty"),   // D-257: специалисту по гарантии — вкладка «Гарантия»
    office: perm("office") || perm("office_hr") || perm("work_create"),
    hr: perm("hr_core") && isNewUi(),   // D-205: «Персонал» — только в новом виде
    service: perm("service_orders") && isNewUi(),   // D-192: раздел «Сервис» — только в новом виде   // D-128: исполнитель без права видит свои документы через «Что сделать»
  };
  const primary = new Set(codes.flatMap((c) => PRIMARY[c] || []));
  if (primary.size === 0) ["work", "deals", "tasks"].forEach((k) => primary.add(k));
  return { items: ITEMS.filter((i) => allowed[i.key]), primary };
}

export function isActive(i: NavItem, pathname: string): boolean {
  if (i.key === "tasks" && pathname.startsWith("/assignments")) return true;   // D-300: поручения — вкладка «Задач»
  return i.end ? pathname === i.to : pathname === i.to || pathname.startsWith(i.to + "/");
}

export default function RoleNav({ me }: { me: Me }) {
  const { items, primary } = navItems(me);
  const main = items.filter((i) => primary.has(i.key));
  const more = items.filter((i) => !primary.has(i.key));

  const loc = useLocation();
  const active = more.find((i) => (i.end ? loc.pathname === i.to : loc.pathname === i.to || loc.pathname.startsWith(i.to + "/")));
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const [phoneOpen, setPhoneOpen] = useState(false);
  const phoneRef = useRef<HTMLDivElement>(null);
  useEffect(() => { setOpen(false); setPhoneOpen(false); }, [loc.pathname, loc.search]);
  useEffect(() => {
    if (!phoneOpen) return;
    const onDown = (e: MouseEvent) => { if (phoneRef.current && !phoneRef.current.contains(e.target as Node)) setPhoneOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setPhoneOpen(false); };
    document.addEventListener("mousedown", onDown); document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); document.removeEventListener("keydown", onKey); };
  }, [phoneOpen]);
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onDown); document.addEventListener("keydown", onKey);
    return () => { document.removeEventListener("mousedown", onDown); document.removeEventListener("keydown", onKey); };
  }, [open]);

  const cur = items.find((i) => (i.end ? loc.pathname === i.to : loc.pathname === i.to || loc.pathname.startsWith(i.to + "/")));
  return (
    <nav>
      {/* D-118: на телефоне — одна кнопка «☰ <текущий раздел>» со всеми разделами роли */}
      <div className="nav-phone" ref={phoneRef}>
        <button type="button" aria-haspopup="menu" aria-expanded={phoneOpen} onClick={() => setPhoneOpen(!phoneOpen)}>☰ {cur ? cur.label : "Меню"}</button>
        {phoneOpen && <div className="hm-menu nav-more-menu" role="menu">{[...main, ...more].map((i) => (
          <NavLink key={i.key} to={i.to} end={i.end} role="menuitem">{i.label}</NavLink>))}</div>}
      </div>
      {main.map((i) => <NavLink key={i.key} to={i.to} end={i.end} className="nav-wide">{i.label}</NavLink>)}
      {more.length > 0 && (
        <div className="nav-more nav-wide" ref={ref}>
          <button type="button" className={active ? "active" : ""} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}>
            {active ? active.label : "Ещё"} <span aria-hidden>▾</span></button>
          {open && <div className="hm-menu nav-more-menu" role="menu">{more.map((i) => (
            <NavLink key={i.key} to={i.to} end={i.end} role="menuitem">{i.label}</NavLink>))}</div>}
        </div>)}
    </nav>
  );
}
