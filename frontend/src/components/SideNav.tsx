import { useEffect, useState, type ReactElement } from "react";
import { NavLink, useLocation } from "react-router-dom";
import { api } from "../api";
import type { Me } from "../types";
import { isActive, navItems, type NavItem } from "./RoleNav";

/** D-159 «Новый вид»: боковая панель — ВСЕ разделы роли (те же права, что у верхнего меню, источник один — navItems),
 *  иконки, счётчики «Мои задачи» и «Поручения» (мне, открытые), сворачивание до иконок, возврат к прежнему виду. */

/** D-223: иконки панели — двухцветный стиль (согласовано 29.11): закрытая форма с лёгкой заливкой (.ico-f) + линии (.ico-l). */
const F = (d: string) => <path className="ico-f" d={d} />;
const L = (d: string) => <path className="ico-l" d={d} />;
const R = (x: number, y: number, w: number, h: number, r = 2.5) => <rect className="ico-f" x={x} y={y} width={w} height={h} rx={r} />;
const P: Record<string, ReactElement> = {   // 24×24, цвет — currentColor
  work: F("M3.5 10.5 12 3.5l8.5 7V19a1.5 1.5 0 0 1-1.5 1.5h-4.5v-6h-5v6H5A1.5 1.5 0 0 1 3.5 19z"),
  deals: <>{R(3, 7, 18, 13)}{L("M8.5 7V5.5A1.5 1.5 0 0 1 10 4h4a1.5 1.5 0 0 1 1.5 1.5V7M3 12.5h18")}</>,
  tasks: <>{R(4, 4, 16, 16)}{L("M8.5 12l2.5 2.5 4.5-5")}</>,
  service: F("M14.5 6.5a4 4 0 0 0-5.3 5.3L4 17v3h3l5.2-5.2a4 4 0 0 0 5.3-5.3l-2.5 2.5-2.3-.7-.7-2.3z"),
  clients: <>{F("M4.5 20.5V5.5A1.5 1.5 0 0 1 6 4h7a1.5 1.5 0 0 1 1.5 1.5v15z")}{L("M14.5 9.5h3.5a1.5 1.5 0 0 1 1.5 1.5v9.5M8 8h3M8 11.5h3M8 15h3M2.5 20.5h19")}</>,
  more: L("M6 12h.01M12 12h.01M18 12h.01"),
  hr: <>{F("M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM2.5 20c.6-3.6 3.2-6 6.5-6s5.9 2.4 6.5 6z")}{L("M16 4.3a3.5 3.5 0 0 1 0 6.4M18 14.4c2 .8 3.2 2.8 3.5 5.6")}</>,
  assignments: <>{R(4.5, 4.5, 15, 16.5)}{L("M9 4.5V3h6v1.5M8.5 11h7M8.5 15h5")}</>,
  board: <>{R(3.5, 4, 4.5, 15, 1.5)}{R(9.75, 4, 4.5, 10, 1.5)}{R(16, 4, 4.5, 7, 1.5)}</>,
  summary: <>{L("M4 20.5h16")}{R(5, 11, 3.5, 7, 1)}{R(10.25, 6, 3.5, 12, 1)}{R(15.5, 9, 3.5, 9, 1)}</>,
  finance: <>{R(3, 6, 18, 14, 3)}{L("M3 10h18M15.5 15h2.5")}</>,
  plan: <>{F("M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z")}{L("M12 7.5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9zM12 12h.01M12 12l6-6")}</>,   // D-284: цель
  legal: <>{F("M4 14c0 1.2 1.3 2 3 2s3-.8 3-2zM14 14c0 1.2 1.3 2 3 2s3-.8 3-2z")}{L("M12 3v18M6 21h12M4 7h16M7 7l-3 7M7 7l3 7M17 7l-3 7M17 7l3 7")}</>,
  office: <>{R(3, 5, 18, 14)}{L("M3.5 6.5 12 13l8.5-6.5")}</>,
  catalog: <>{F("M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z")}{L("M5 17a3 3 0 0 1 3-3h11")}</>,
  supply: <>{F("M3 7.5 12 3l9 4.5v9L12 21l-9-4.5z")}{L("M3 7.5l9 4.5 9-4.5M12 12v9")}</>,
  settings: <>{F("M19.4 13a7.5 7.5 0 0 0 0-2l2-1.6-2-3.4-2.4 1a7.6 7.6 0 0 0-1.7-1L15 3.5h-4l-.3 2.5a7.6 7.6 0 0 0-1.7 1l-2.4-1-2 3.4L6.6 11a7.5 7.5 0 0 0 0 2l-2 1.6 2 3.4 2.4-1a7.6 7.6 0 0 0 1.7 1l.3 2.5h4l.3-2.5a7.6 7.6 0 0 0 1.7-1l2.4 1 2-3.4z")}{L("M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z")}</>,
  china: <>{F("M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z")}{L("M3 12h18M12 3c2.5 2.5 3.8 5.5 3.8 9s-1.3 6.5-3.8 9M12 3c-2.5 2.5-3.8 5.5-3.8 9s1.3 6.5 3.8 9")}</>,   // D-251: направление — глобус
  quality: <>{F("M12 3 19.5 6v5.5c0 4.5-3.2 8.2-7.5 9.5-4.3-1.3-7.5-5-7.5-9.5V6z")}{L("M8.5 12l2.5 2.5 4.5-5")}</>,   // D-249: щит с галочкой
  fleet: <>{F("M3 15h13l3-4h2v4h-1")}{L("M3 15V9h8l2 3")}<circle cx="7" cy="17" r="2" fill="none" stroke="currentColor" strokeWidth="1.8" /><circle cx="16" cy="17" r="2" fill="none" stroke="currentColor" strokeWidth="1.8" /></>,   // D-257: парк — машина
  collapse: L("M15 6l-6 6 6 6"),
  expand: L("M9 6l6 6-6 6"),
  hide: L("M12 6l-6 6 6 6M18 6l-6 6 6 6"),   // D-277: скрыть панель целиком
  back: L("M10 6 4 12l6 6M4 12h16"),
};

export function Icon({ k }: { k: string }) {
  return <svg className="ico" viewBox="0 0 24 24" aria-hidden="true">{P[k] || P.work}</svg>;
}

export function useSection(me: Me): string {
  const loc = useLocation();
  const cur = navItems(me).items.find((i) => isActive(i, loc.pathname));
  if (loc.pathname.startsWith("/directions/")) return "Направление";
  if (loc.pathname.startsWith("/support")) return "Поддержка";
  if (loc.pathname.startsWith("/whats-new")) return "Что нового";
  return cur ? cur.label : "";
}

export default function SideNav({ me, collapsed, onCollapse, onNavigate, onHide }: { me: Me; collapsed: boolean; onCollapse: (v: boolean) => void; onNavigate: () => void; onHide?: () => void }) {
  const { items, primary } = navItems(me);
  const loc = useLocation();
  // D-212: главные разделы роли — сразу, остальные — в «Ещё» (раскрыто, если открыт раздел оттуда или сотрудник оставил раскрытым)
  const main = items.filter((i) => primary.has(i.key));
  const rest = items.filter((i) => !primary.has(i.key));
  const inRest = rest.some((i) => isActive(i, loc.pathname));
  const [moreOpen, setMoreOpen] = useState(() => { try { return localStorage.getItem("gsho.navMore") === "1"; } catch { return false; } });
  const toggleMore = () => { const v = !moreOpen; setMoreOpen(v); try { localStorage.setItem("gsho.navMore", v ? "1" : "0"); } catch { /* — */ } };
  const link = (i: NavItem) => (
    <NavLink key={i.key} to={i.to} end={i.end} title={collapsed ? i.label : undefined} className={({ isActive: a }) => (a || isActive(i, loc.pathname) ? "active" : "")}>
      <Icon k={i.key} />
      <span className="app-nav-label">{i.label}</span>
      {badge(i.key)}
    </NavLink>);
  // D-306: число в меню — что требует действия сейчас. Есть просрочка — красное число просроченных; нет — спокойное число
  // «на сегодня» (как вкладка «Сегодня» во «Все мои», D-304/D-305); нет и этого — счётчика нет. Всего открытых — в подсказке.
  const [cnt, setCnt] = useState<Record<string, { open: number; late: number; today: number }>>({});
  const badge = (key: string) => {
    const c = cnt[key];
    if (!c || (!c.late && !c.today)) return null;
    const n = c.late || c.today;
    const label = c.late ? `Просрочено: ${c.late}` : `На сегодня: ${c.today}`;
    const hint = [`Открыто ${c.open}`, `на сегодня ${c.today}`, `просрочено ${c.late}`].join(", ");
    return <span className={`app-count${c.late ? " late" : " calm"}`} aria-label={`${label}. ${hint}`} title={hint}>{n > 99 ? "99+" : n}</span>;
  };
  useEffect(() => { onNavigate(); }, [loc.pathname, loc.search]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {      // счётчики: те же списки, что во «Все мои» — шаги сделок, поручения мне, мои и свои задачи
    let alive = true;
    const daysTo = (iso?: string | null) => { if (!iso) return null; const t = new Date(); t.setHours(0, 0, 0, 0); return Math.round((new Date(`${iso.slice(0, 10)}T00:00:00`).getTime() - t.getTime()) / 86400000); };
    Promise.all([
      api.bg<{ overdue?: boolean; days_left?: number | null; due?: string | null }[]>("/api/tasks/my")
        .then((r) => (Array.isArray(r) ? [r.length, r.filter((x) => x.overdue).length, r.filter((x) => !x.overdue && (x.days_left ?? daysTo(x.due)) === 0).length] : [0, 0, 0])).catch(() => [0, 0, 0]),
      api.bg<{ items: { overdue?: boolean; due_on?: string | null }[] }>("/api/management/assignments?scope=mine&status=open")
        .then((r) => [r.items.length, r.items.filter((x) => x.overdue).length, r.items.filter((x) => !x.overdue && daysTo(x.due_on) === 0).length]).catch(() => [0, 0, 0]),
      api.bg<{ open: number; overdue: number; today?: number }>("/api/work-tasks/count").then((r) => [r.open || 0, r.overdue || 0, r.today || 0]).catch(() => [0, 0, 0]),   // D-298: и задачи раздела «Задачи»
    ]).then(([t, a, w]) => { if (alive) setCnt({ tasks: { open: t[0] + w[0] + a[0], late: t[1] + w[1] + a[1], today: t[2] + w[2] + a[2] } }); });   // D-300: поручения мне — в общем счётчике
    return () => { alive = false; };
  }, [loc.pathname]);
  return (
    <>
      <nav className="app-nav" aria-label="Разделы">
        {main.map(link)}
        {rest.length > 0 && <>
          <button type="button" className={`app-nav-more${inRest && !moreOpen ? " active" : ""}`} aria-expanded={moreOpen || inRest} onClick={toggleMore}
            title={collapsed ? "Ещё разделы" : undefined}>
            <Icon k="more" /><span className="app-nav-label">Ещё{!(moreOpen || inRest) ? ` (${rest.length})` : ""}</span></button>
          {(moreOpen || inRest) && <div className="app-nav-rest">{rest.map(link)}</div>}
        </>}
      </nav>
      <div className="app-side-foot">
        <button type="button" className="app-side-btn app-collapse" onClick={() => onCollapse(!collapsed)} aria-pressed={collapsed} title={collapsed ? "Закрепить панель открытой (сейчас раскрывается при наведении)" : "Свернуть панель: раскрывается при наведении мыши"}>
          <Icon k={collapsed ? "expand" : "collapse"} /><span className="app-nav-label">{collapsed ? "Закрепить панель" : "Свернуть панель"}</span></button>
        {onHide && <button type="button" className="app-side-btn app-hide" onClick={onHide} title="Скрыть панель целиком — страница во всю ширину. Вернуть: ☰ в шапке">
          <Icon k="hide" /><span className="app-nav-label">Скрыть панель</span></button>}
      </div>
    </>);
}
