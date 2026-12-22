import { createContext, useContext, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import type { Me } from "../types";
import { navItems } from "./RoleNav";
import { Icon } from "./SideNav";

// D-234 остаётся базовым интерфейсом для обеих тем. Этот выбор не участвует в расчёте прав.
export const WorkspaceView = createContext<{ enabled: boolean; openAssistant?: () => void }>({ enabled: false });
export const useWorkspaceView = () => useContext(WorkspaceView);

export function useWorkspacePreference(id?: string) {
  const key = id ? "berghaus.workspace.2." + id : "";
  const [choice, setChoice] = useState<{ key: string; enabled: boolean } | null>(null);
  function read() {
    try { return !!key && localStorage.getItem(key) === "1"; } catch { return false; }
  }
  const enabled = choice?.key === key ? choice.enabled : read();
  useEffect(() => {
    const sync = (e: StorageEvent) => {
      if (e.key === key || e.key === null) setChoice({ key, enabled: e.newValue === "1" });
    };
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, [key]);
  function toggle() {
    setChoice({ key, enabled: !enabled });
    try { localStorage.setItem(key, enabled ? "0" : "1"); } catch { /* Выбор действует до закрытия страницы. */ }
  }
  return { enabled, toggle };
}

export function WorkspaceSwitch({ enabled, toggle }: { enabled: boolean; toggle: () => void }) {
  return <button type="button" className="bh-switch" role="switch" aria-checked={enabled} onClick={toggle}
    title={enabled ? "Вернуться к привычному интерфейсу" : "Включить новый интерфейс"}>
    <span aria-hidden="true" />Новый вид
  </button>;
}

const shortNames: Record<string, string> = { work: "Главная", supply: "Склад", legal: "Право", office: "Письма", settings: "Профиль", board: "Доска", quality: "Проверки", hr: "Кадры" };
export function WorkspaceDock({ me, menu }: { me: Me; menu: () => void }) {
  const { items, primary } = navItems(me);
  const links = [...primary].map(key => items.find(i => i.key === key)).filter(i => i !== undefined);
  const pinned = [...new Set([links.find(i => i.key === "work"), links.find(i => i.key === "tasks"), ...links])].filter(i => i !== undefined).slice(0, 4);
  return <nav className="bh-dock" aria-label="Быстрые переходы">
    {pinned.map(i => <Link key={i.key} to={i.to} aria-label={i.label} aria-current={i.key === "work" ? "page" : undefined}>
      <Icon k={i.key} />{shortNames[i.key] || i.label}
    </Link>)}
    <button type="button" onClick={menu}><Icon k="more" />Ещё</button>
  </nav>;
}
