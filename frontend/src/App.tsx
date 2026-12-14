import type React from "react";
import FilePreviewHost from "./components/FilePreview";
import AssistantDrawer from "./components/AssistantDrawer";
import { SupportAdmin, SupportList, SupportTicketRoute } from "./pages/SupportPage";
import { HelpMenu, UserMenu } from "./components/HeaderMenus";
import WhatsNewPage from "./pages/WhatsNewPage";
import ErrorBoundary from "./components/ErrorBoundary";
import { useEffect, useState } from "react";
import BrandLogo, { BrandImg } from "./components/BrandLogo";
import FloatingScrollbar from "./components/FloatingScrollbar";
import NotificationBell from "./components/NotificationBell";
import Toaster from "./components/Toaster";
import GlobalSearch from "./components/GlobalSearch";
import InfoBar from "./components/InfoBar";
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate, useParams } from "react-router-dom";
import { api, setDevUser } from "./api";
import type { Me } from "./types";
import DealsList from "./pages/DealsList";
import TechnicalControl from "./pages/TechnicalControl";
import WorkplacePage from "./pages/WorkplacePage";
import DealCard from "./pages/DealCard";
import NegotiationPage from "./pages/NegotiationPage";
import TasksPage from "./pages/TasksPage";
import DataQualityPage from "./pages/DataQualityPage";
import ChinaPage from "./pages/ChinaPage";
import FleetPage from "./pages/FleetPage";
import MachinePassport from "./pages/MachinePassport";
import WarrantyCasePage from "./pages/WarrantyCasePage";
import SummaryPage from "./pages/SummaryPage";
import FinanceQuestionPage from "./pages/FinanceQuestionPage";
import FinancePage from "./pages/FinancePage";
import BoardPage from "./pages/BoardPage";
import SettingsHub from "./pages/SettingsHub";
import SecuritySettingsPage from "./pages/SecuritySettingsPage";
import StepUpDialog from "./components/StepUpDialog";
import SessionExpiryWarning from "./components/SessionExpiryWarning";
import CounterpartiesRedirect from "./pages/CounterpartiesPage";
import LegalPage from "./pages/LegalPage";
import CatalogHub from "./pages/CatalogHub";
import SupplyPage from "./pages/PartsSetupPage";
import OfficePage from "./pages/OfficePage";
import ServicePage from "./pages/ServicePage";
import HrPage from "./pages/HrPage";
import ClientsPage from "./pages/ClientsPage";
import ContactsMigrationPage from "./pages/ContactsMigrationPage";
import FinancePlanPage from "./pages/FinancePlanPage";
import AssignmentsPage from "./pages/AssignmentsPage";
import DirectionPage from "./pages/DirectionPage";
import SideNav, { useSection } from "./components/SideNav";
import { useNewUi, useSideCollapsed, useSideHidden } from "./uiMode";
import { PartsRequestView } from "./components/PartsRequests";
import LoginPage from "./pages/LoginPage";

export const MeContext = { current: null as Me | null };

function PartsRequestRoute({ me }: { me: Me }) {
  const { id } = useParams();
  return <PartsRequestView me={me} id={id || ""} />;
}

/** Неавторизованный пользователь → страница входа с запомненным адресом; после входа — возврат на него. */
function RequireLogin() {
  const loc = useLocation();
  const next = loc.pathname + loc.search;
  return <Navigate to={`/login${next && next !== "/" ? `?next=${encodeURIComponent(next)}` : ""}`} replace />;
}
function AfterLogin() {
  const loc = useLocation();
  const next = new URLSearchParams(loc.search).get("next") || "/";
  return <Navigate to={next.startsWith("/") && !next.startsWith("//") ? next : "/"} replace />;
}
function LoginRoute({ onLoggedIn }: { onLoggedIn: () => Promise<void> }) {
  const nav = useNavigate();
  const loc = useLocation();
  const next = new URLSearchParams(loc.search).get("next") || "/";
  return <LoginPage onLoggedIn={async () => { setDevUser(""); await onLoggedIn(); nav(next.startsWith("/") && !next.startsWith("//") ? next : "/", { replace: true }); }} />;
}

/** D-283: раздел страницы — для плотности таблиц (финансы и запчасти компактнее, решение владельца 05.12). */
function SectionMark() {
  const loc = useLocation();
  useEffect(() => { document.body.dataset.section = loc.pathname.split("/")[1] || "home"; }, [loc.pathname]);
  return null;
}

/** D-117: ошибка одного экрана не роняет шапку и меню; при переходе на другой адрес экран открывается заново. */
function RouteBoundary({ children }: { children: React.ReactNode }) {
  const loc = useLocation();
  return <ErrorBoundary key={loc.pathname}>{children}</ErrorBoundary>;
}

export default function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [checked, setChecked] = useState(false);          // сессия проверена: до этого ничего не показываем, чтобы рабочее место не мелькало
  useNewUi();                                               // D-234: только новый вид (класс body.ui-new)
  const [sideCollapsed, setSideCollapsed] = useSideCollapsed();
  const [sideHidden, setSideHidden] = useSideHidden();      // D-277: панель скрыта целиком (компьютер)
  const [drawer, setDrawer] = useState(false);              // «Новый вид» на планшете и телефоне: панель разделов выезжает
  const [aiOpen, setAiOpen] = useState(false);            // помощник CRM: открыт ли (черновик сохраняется, пока вкладка открыта)
  const [devUsers, setDevUsers] = useState<{ email: string; display_name: string; roles: string[] }[]>([]);

  async function load() {
    try {
      const m = await api.get<Me>("/api/auth/me");
      setMe(m);
      MeContext.current = m;
      api.get<typeof devUsers>("/api/auth/dev-users").then(setDevUsers).catch(() => setDevUsers([]));   // тестовый стенд: переключатель учётных записей в шапке
    } catch (e) {
      setMe(null);
      MeContext.current = null;
      void e;
    } finally {
      setChecked(true);
    }
  }
  async function logout() {
    try { await api.post("/api/auth/logout"); } catch { /* сессии уже нет */ }
    setDevUser("");
    setMe(null);
    MeContext.current = null;
  }
  useEffect(() => {
    setDevUser("");          // заголовок X-Dev-User нужен только на один запрос переключения — дальше работает cookie сессии
    load();
    const onUnauth = () => { setDevUser(""); setMe(null); MeContext.current = null; };
    const onGate = () => { load(); };          // смена пароля / настройка TOTP / требование сервера — перечитать профиль
    window.addEventListener("gsho:unauthorized", onUnauth);
    window.addEventListener("gsho:security-gate", onGate);
    return () => { window.removeEventListener("gsho:unauthorized", onUnauth); window.removeEventListener("gsho:security-gate", onGate); };
  }, []);
  if (!checked) return null;
  if (!me || window.location.pathname === "/set-password") {   // ссылка «Задать пароль» открывается и при выполненном входе (D-132)
    return (
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<LoginRoute onLoggedIn={load} />} />
          <Route path="/set-password" element={<LoginRoute onLoggedIn={load} />} />
          <Route path="*" element={<RequireLogin />} />
        </Routes>
      </BrowserRouter>);
  }

  // временный пароль или обязательный TOTP: пока не выполнено — только этот экран и «Выйти» (сервер закрывает остальное сам)
  const gate = me.security?.password_must_change ? "password" : me.security?.mfa_setup_required ? "mfa" : null;
  if (gate) {
    return (
      <BrowserRouter>
        <header className="top"><div className="top-row">
          <span className="brand brand-gate"><BrandImg variant="full-light" /></span>
          <div className="account"><span className="muted">{me.display_name}</span><button className="btn ghost" style={{ padding: "4px 10px" }} onClick={logout}>Выйти</button></div>
        </div></header>
        <main><SecuritySettingsPage me={me} focus={gate} onChanged={load} /></main>
      </BrowserRouter>);
  }

  const has = (...roles: string[]) => !!me && me.roles.some((r) => roles.includes(r.code));
  const perm = (g: string, level = 1) => !!me && (me.perms?.[g] ?? 0) >= level;

  const accountBlock = (
          <div className="account">
            {me && has("cd", "fd", "gd") && <InfoBar />}
            {devUsers.length > 0 && (
              <label className="dev-switch" title="тестовый стенд: посмотреть систему под другой учётной записью">
                <span>Войти как</span>
                <select value={me.email} onChange={async (e) => { setDevUser(e.target.value); await load(); setDevUser(""); }}>
                  {devUsers.map((u) => (
                    <option key={u.email} value={u.email}>{u.display_name}</option>
                  ))}
                </select>
              </label>
            )}
            {me && <NotificationBell />}
            {me && <HelpMenu userId={me.id} canAssistant={perm("assistant_use")} onAssistant={() => setAiOpen(true)} />}
            {me && <UserMenu me={me} onLogout={logout} />}
          </div>
  );
  const routes = (<>
        {me && (
          <RouteBoundary>
          <Routes>
            <Route path="/login" element={<AfterLogin />} />
            <Route path="/" element={<WorkplacePage me={me} />} />
            <Route path="/deals" element={<DealsList me={me} />} />
            <Route path="/technical-control" element={<TechnicalControl me={me} />} />
            <Route path="/deals/parts/:id" element={<PartsRequestRoute me={me} />} />
            <Route path="/deals/:id" element={<DealCard me={me} />} />
            <Route path="/deals/:id/negotiation" element={<NegotiationPage me={me} />} />
            <Route path="/tasks" element={<TasksPage />} />
            <Route path="/finance/questions/:id" element={<FinanceQuestionPage />} />
            <Route path="/board" element={<BoardPage />} />
            <Route path="/summary" element={<SummaryPage me={me} />} />
            <Route path="/finance" element={<FinancePage me={me} />} />
            <Route path="/plan" element={<FinancePlanPage me={me} />} />
            <Route path="/counterparties" element={<CounterpartiesRedirect />} />
            <Route path="/legal" element={<LegalPage me={me} />} />
            <Route path="/clients" element={<ClientsPage me={me} />} />

            <Route path="/team" element={<Navigate to="/settings?s=team" replace />} />
            <Route path="/settings" element={<SettingsHub me={me} />} />
            <Route path="/support" element={<SupportList />} />
            <Route path="/data-quality" element={<DataQualityPage />} />
            <Route path="/china" element={<ChinaPage />} />
            <Route path="/fleet" element={<FleetPage me={me} />} />
            <Route path="/fleet/:id" element={<MachinePassport me={me} />} />
            <Route path="/fleet/:id/cases/:cid" element={<WarrantyCasePage />} />
            <Route path="/whats-new" element={<WhatsNewPage me={me} />} />
            <Route path="/support/admin" element={<SupportAdmin />} />
            <Route path="/support/:id" element={<SupportTicketRoute />} />
            <Route path="/catalog" element={<CatalogHub me={me} />} />
            <Route path="/factories" element={<CounterpartiesRedirect type="suppliers" />} />
            <Route path="/supply" element={<SupplyPage me={me} />} />
            <Route path="/office" element={<OfficePage me={me} />} />
            <Route path="/service" element={<ServicePage me={me} />} />
            <Route path="/hr" element={<HrPage me={me} />} />
            <Route path="/contacts-migration" element={<ContactsMigrationPage me={me} />} />
            <Route path="/assignments" element={<AssignmentsPage me={me} />} />
            <Route path="/directions/:key" element={<DirectionPage me={me} />} />
            <Route path="/parts/setup" element={<Navigate to="/supply" replace />} />
            <Route path="/access" element={<Navigate to="/settings?s=access" replace />} />
            <Route path="/admin" element={<Navigate to="/settings?s=admin" replace />} />
          </Routes>
          </RouteBoundary>
        )}
  </>);
  const hosts = (<>
      <FloatingScrollbar />
      <StepUpDialog />
      {me && <FilePreviewHost me={me} />}
      {me && perm("assistant_use") && <AssistantDrawer open={aiOpen} onClose={() => setAiOpen(false)} />}
      <SessionExpiryWarning />
  </>);

  // D-159 «Новый вид» (с D-234 — единственный): тёмная боковая панель со всеми разделами роли + светлая рабочая область
  return (
    <BrowserRouter>
      <SectionMark />
      <div className={`app-shell${sideCollapsed ? " collapsed" : ""}${sideHidden ? " side-hidden" : ""}${drawer ? " drawer-open" : ""}`}>
        <aside className="app-sidebar" aria-label="Основная навигация">
          <div className="app-brand"><BrandLogo variant="full-dark" extra="mark" placement="sidebar" /></div>
          <SideNav me={me} collapsed={sideCollapsed} onCollapse={setSideCollapsed} onNavigate={() => setDrawer(false)} onHide={() => setSideHidden(true)} />
        </aside>
        <button type="button" className="app-scrim" aria-label="Закрыть меню" tabIndex={drawer ? 0 : -1} onClick={() => setDrawer(false)} />
        <div className="app-main-column">
          <header className="top app-topbar">
            <div className="top-row">
              <button type="button" className="app-burger" aria-label="Меню разделов" aria-expanded={drawer} onClick={() => setDrawer(true)}>☰</button>
              <button type="button" className="app-side-toggle" aria-label={sideHidden ? "Показать левую панель" : "Скрыть левую панель"} aria-pressed={!sideHidden}
                title={sideHidden ? "Показать левую панель" : "Скрыть левую панель — страница во всю ширину"} onClick={() => setSideHidden(!sideHidden)}>☰</button>
              <BrandLogo variant="full-light" placement="topbar" />
              <SectionTitle me={me} />
              {me && <GlobalSearch />}
              {accountBlock}
            </div>
          </header>
          {hosts}
          <main>
            {routes}
          </main>
        </div>
        <Toaster />
      </div>
    </BrowserRouter>);
}

function SectionTitle({ me }: { me: Me }) {
  const t = useSection(me);
  return <div className="app-topbar-title" aria-live="polite">{t}</div>;
}
