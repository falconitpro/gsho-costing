import ChangeMachineType from "../components/ChangeMachineType";
import MachineTypeRequests from "../components/MachineTypeRequests";
import { confirmLeave } from "../unsaved";
import { useEffect, useMemo, useRef, useState } from "react";
import KpDeadline from "../components/KpDeadline";
import DealSeller from "../components/DealSeller";
import { useAutoTableCards } from "../components/useTableLabels";
import { notifySaved, toast } from "../toast";
import MachineArt, { machineKind } from "../components/MachineArt";
import { ActionMenu, Crumbs, EntryGrid, type Entry } from "../components/Levels";
import { toneOf } from "../colors";
import ChecksPanel from "../components/ChecksPanel";
import { NowLine, POST_WIN_STATUSES, SaleSummary, StageStrip, dealPhase } from "../components/DealHeader";
import { DealFeed, SectionFeed } from "../components/DealFeed";
import { DealWorkTasks } from "../components/WorkTasks";

// D-127: вкладка сделки → раздел обсуждения (внизу вкладки — свёрнутое обсуждение раздела)
const FEED_SECTION: Partial<Record<string, string>> = { main: "sale", request: "sale", technique: "sale", positions: "sale", offers: "sale", logistics: "logistics", service: "service",
  pricing: "pricing", documents: "legal", legal: "legal", execution: "execution", delivery: "logistics", acceptance: "execution", planfact: "finance" };
const FEED_TITLE: Record<string, string> = { sale: "Продажа", logistics: "Логистика", service: "Сервис", pricing: "Расчёт и утверждение",
  legal: "Договор и юр.", execution: "Исполнение", finance: "Финансы" };
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import TechDesk from "../components/TechDesk";
import DealParticipants from "../components/DealParticipants";
import { api, ApiError, fmtDate, fmtRub, designation } from "../api";
import { DELIVERY_START, PRODUCTION_START, STATUS_TITLES, TERM_UNITS, can, dealMe, managesDeal, type Deal, type Me, type Position } from "../types";
import ApprovalScreen from "./ApprovalScreen";
import LogisticsBlock from "./LogisticsBlock";
import { DirectorFields } from "../components/DealInput";
import ServiceBlock from "./ServiceBlock";
import PositionForm from "./PositionForm";
import Questionnaire from "../components/Questionnaire";
import TechParamsTable from "../components/TechParamsTable";
import KpActions from "../components/KpActions";
import KpRevisions from "../components/KpRevisions";
import PlanFactTab from "../components/PlanFactTab";
import OutcomePanel from "../components/OutcomePanel";
import WaitingPanel from "../components/WaitingPanel";
import ExecutionTab from "../components/ExecutionTab";
import DocumentsTab, { REVIEW_BADGE } from "../components/DocumentsTab";
import LegalDocsTab from "../components/LegalDocsTab";
import { ImagesBlock, LocalOptionsBlock, OffersBlock, RelatedDeals } from "../components/ImagesLocalOptions";
import { ModelDocsBlock, ZipBlock } from "../components/PositionExtras";
import AcceptanceTab from "../components/AcceptanceTab";
import DeliveryTab from "../components/DeliveryTab";
import CurrentOfferPanel from "../components/CurrentOfferPanel";
import { payText } from "../components/PaymentTermsEditor";
import { askConfirm, askPrompt } from "../components/Dialogs";
import { Loading } from "../components/States";
import ClientRequestTab from "../components/ClientRequestTab";
import WaitingSummary from "../components/WaitingSummary";
import DeviationsPanel from "../components/DeviationsPanel";

type Tab = "overview" | "acceptance" | "main" | "request" | "technique" | "positions" | "offers" | "logistics" | "service" | "pricing" | "execution" | "delivery" | "planfact" | "documents" | "legal" | "catalog" | "feed" | "versions";
const POST_WIN = ["contract", "execution", "closed"];
type Phase = "sale" | "contract";
const SALE_TABS: Tab[] = ["main", "request", "technique", "positions", "offers", "logistics", "service", "pricing", "catalog"];
const CONTRACT_TABS: Tab[] = ["execution", "delivery", "acceptance", "planfact", "documents", "legal"];
// D-165 (ТЗ пакет B, B-03; решение владельца 25.11): «Новый вид» — разделы сделки сгруппированы по смыслу поверх фаз.
// Набор вкладок, условия показа, права и адреса ?tab=… — прежние; группы только упорядочивают навигацию.
const TAB_GROUPS: [string, string, Tab[]][] = [
  ["commerce", "Коммерция", ["main", "request", "technique", "positions", "offers", "pricing", "catalog"]],
  ["exec", "Исполнение", ["logistics", "service", "execution", "delivery", "acceptance"]],
  ["fin", "Финансы", ["planfact"]],
  ["docs", "Документы", ["documents", "legal", "versions"]],
  ["talk", "Обсуждения", ["feed"]],
];
const TAB_TITLES: Record<Tab, string> = { main: "Шапка и условия", request: "Запрос клиента", technique: "Техника", positions: "Состав и цены", offers: "Условия заводов", logistics: "Логистика и таможня",
  service: "Сервис", pricing: "Расчёт и утверждение", catalog: "В каталог", execution: "Контракт, этапы и даты", delivery: "Поставка", acceptance: "Приёмка машин",
  planfact: "Платежи и план/факт", documents: "Документы", legal: "Юридические документы", feed: "Лента и обсуждения", versions: "Версии и файлы", overview: "Обзор" };
// что внутри раздела — видно на обзоре сразу, не во всплывающей подсказке
const TAB_HINTS: Partial<Record<Tab, string>> = { main: "клиент, контакт, валюта, сервис, альтернативы, условия оплаты", technique: "Сверка по всем машинам, запрос заводу и очередь проверки", request: "ТЗ клиента → список машин с источниками, версии ТЗ, подтверждение позиций", positions: "техника, количество, сроки производства, технические характеристики, фото, опции, ЗИП",
  offers: "ответы заводов, цены, выбор предложения", logistics: "маршрут, перевозка, таможня, утилизационный сбор", service: "расчёт сервиса до наработки",
  pricing: "себестоимость, цена, условия оплаты, визы, КП и торги", catalog: "перенос моделей и характеристик сделки в каталог", execution: "реквизиты контрактов, сканы, этапы, ключевые сроки",
  delivery: "рейсы: вехи с файлами, документы, машины и места, счета",
  acceptance: "готовность, предварительная и окончательная приёмка", planfact: "график платежей, поступления, отклонения", documents: "файлы клиента, проверка юриста, пакеты документов",
  legal: "договоры, спецификации, доверенности по сделке", feed: "обсуждения по разделам, вопросы и ответы, письма, события", versions: "версии расчёта, Excel, КП" };

export default function DealCard({ me: meIn }: { me: Me }) {
  const { id } = useParams();
  const nav = useNavigate();
  // D-176 (B-04, B-08): в новом виде таблицы всех вкладок карточки — единый стиль; на телефоне — карточками с подписями полей
  const bodyRef = useRef<HTMLDivElement>(null);
  const wantTab = new URLSearchParams(useLocation().search).get("tab") as Tab | null;   // /deals/:id?tab=execution — из задач и уведомлений
  const [deal, setDeal] = useState<Deal | null>(null);
  // D-342: участник сделки — права внутри этой сделки (полный доступ: как менеджер; просмотр: только чтение)
  const me = useMemo(() => dealMe(meIn, deal), [meIn, deal?.my_access, deal?.my_perms]);
  const [tab, setTabState] = useState<Tab>("main");
  useAutoTableCards(bodyRef, true, deal ? `${deal.id}|${tab}` : "", "table.acc-matrix, table.adm-roles, table.no-cards");
  // на телефоне группы и вкладки — строкой с прокруткой: выбранная всегда в поле зрения
  useEffect(() => {
    if (!deal) return;
    document.querySelectorAll<HTMLElement>(".dc-groups button.on, .dc-tabs button.active").forEach((b) => {
      const p = b.parentElement;   // только по горизонтали: страница не прокручивается
      if (p && p.scrollWidth > p.clientWidth) p.scrollLeft = b.offsetLeft - p.offsetLeft - (p.clientWidth - b.offsetWidth) / 2;
    });
  }, [tab, deal ? deal.id : ""]);   // eslint-disable-line react-hooks/exhaustive-deps
  const [phase, setPhaseState] = useState<Phase>("sale");
  // вкладка задаёт фазу: «Продажа» (до выигрыша) или «Контракт и исполнение» (после)
  const setTab = (t: Tab) => { setTabState(t); if (SALE_TABS.includes(t)) setPhaseState("sale"); else if (CONTRACT_TABS.includes(t)) setPhaseState("contract"); };
  const [err, setErr] = useState("");
  const [rfqPreview, setRfqPreview] = useState<Record<string, unknown> | null>(null);
  const [rfqFile, setRfqFile] = useState<File | null>(null);
  const [priceComment, setPriceComment] = useState("");
  const [variantName, setVariantName] = useState("");
  // D-071: из формы новой сделки — сразу заявка по выбранному типу техники
  const startPos = (() => { const q = new URLSearchParams(window.location.search); return q.get("newpos") === "1" ? { type: q.get("type") || "", qty: q.get("qty") || "1", aitz: q.get("aitz") === "1" } : null; })();
  const [posForm, setPosForm] = useState<"new" | Position | null>(startPos ? "new" : null);
  const [typePos, setTypePos] = useState<Position | null>(null);
  // несколько позиций: наименование в перечне открывает таблицу технических характеристик этой позиции ниже
  const [activePos, setActivePos] = useState<string>("");
  const openPos = (id: string) => { setActivePos(id); setTimeout(() => document.getElementById("pos-" + id)?.scrollIntoView({ behavior: "smooth", block: "start" }), 50); };
  const [factories, setFactories] = useState<Record<string, string>>({});
  const [wishes, setWishes] = useState("");
  const [altChoice, setAltChoice] = useState<{ id: string; name: string; price_rub: number | null; positions: number }[] | null>(null);
  const [altKeep, setAltKeep] = useState("");
  useEffect(() => { api.get<{ id: string; name: string }[]>("/api/refs/factories").then((fs) => setFactories(Object.fromEntries(fs.map((f) => [f.id, f.name])))); }, [posForm]);
  const [versions, setVersions] = useState<{ id: string; version_no: number; reason: string; created_at: string; excel_path?: string; excel_manager_path: string; kp_path: string; kp_meta?: Record<string, unknown> }[]>([]);
  const [cand, setCand] = useState<{ position_id: string; model: string; model_exists: boolean; execution_exists: boolean; pending_execution_id: string | null; params_filled: number; params_total: number }[]>([]);
  const [candSel, setCandSel] = useState<Record<string, boolean>>({});
  const has = (...r: string[]) => me.roles.some((x) => r.includes(x.code));
  const isMgmt = has("cd", "fd", "gd");
  const [legacyDeal, setLegacyDeal] = useState("");
  const legacyTech = has("gd") && !!id && legacyDeal===id;
  // «Матрёшка»: открытая вкладка — в адресе (?tab=…). «Назад» браузера возвращает прежнюю вкладку, обновление — остаётся на ней.
  const [sp, setSp] = useSearchParams();
  const urlTab = sp.get("tab") as Tab | null;
  const tabOk = (t: string | null): t is Tab => !!t && ([...SALE_TABS, ...CONTRACT_TABS, "feed", "versions"] as string[]).includes(t) && (t !== "technique" || can(me, "tech_params")) && (t !== "pricing" || isMgmt);
  // «Новый вид»: /deals/:id без ?tab= — обзор сделки (крупные входы в рабочие разделы); «прежний вид» — сразу вкладка по статусу
  useEffect(() => {     // адрес → вкладка (назад / вперёд / ссылка на ту же сделку)
    if (!deal) return;
    if (tabOk(urlTab)) { if (urlTab !== tab) { if (urlTab === "feed" || urlTab === "versions") setTabState(urlTab); else setTab(urlTab); } return; }
    if (!urlTab && tab !== "overview") setTabState("overview");     // «Назад» из раздела — к обзору
  }, [urlTab]);
  useEffect(() => {     // вкладка → адрес; первый выбор по статусу не плодит лишнюю запись в истории
    if (!deal) return;
    const n = new URLSearchParams(sp);
    if (tab === "overview") { if (sp.has("tab")) { n.delete("tab"); setSp(n, { replace: !tabOk(urlTab) }); } return; }
    if (urlTab === tab) return;
    n.set("tab", tab);
    setSp(n, { replace: false });
  }, [tab, !!deal]);

  const load = () => api.get<Deal>(`/api/deals/${id}`).then((d) => {
    setDeal(d); setWishes(d.client_payment_wishes || "");
    if (!deal) {   // первое открытие — фаза по статусу; ?tab=… из ссылок («Финансы», задачи, уведомления) открывает нужную вкладку
      const p = dealPhase(d); setPhaseState(p); setTabState("overview");
      if (tabOk(wantTab)) setTab(wantTab);
    }
  }).catch((e) => setErr(e.message));
  useEffect(() => { setDeal(null); setVersions([]); load(); }, [id, me.id]);
  useEffect(() => {
    if (tab === "versions") api.get<typeof versions>(`/api/deals/${id}/versions`).then(setVersions);
    if (tab === "catalog") api.get<typeof cand>(`/api/deals/${id}/catalog/candidates`).then(setCand);
  }, [tab, id, me.id]);

  if (!deal) return !err ? <Loading /> : (
    <div className="card" style={{ maxWidth: 640, margin: "40px auto" }}>
      <h2 style={{ marginTop: 0 }}>Сделка недоступна</h2>
      <p>Сделки с таким адресом нет, она удалена или закрыта для вашей роли. Менеджер видит свои сделки; логист и сервис — сделки, переданные им на расчёт.</p>
      <p className="muted" style={{ fontSize: 13 }}>Если сделка нужна для работы — попросите КД или ЗГД выдать вам доступ к ней (сделка → «Основное» → «Участники сделки»). Ответ сервера: {err}</p>
      <div className="row" style={{ gap: 8 }}><button className="btn" onClick={() => nav("/deals")}>К списку сделок</button><button className="btn ghost" onClick={() => nav("/")}>На рабочее место</button></div>
    </div>);
  const isOwner = has("gd") || (has("manager", "cd") && managesDeal(me, deal));
  const directorInput = !deal.archived_at && has("cd", "gd") && ["draft", "rework", "logistics_calc", "service_calc", "calc_ready"].includes(deal.status);
  const editable = directorInput || (!deal.archived_at && isOwner && ["draft", "rework", "approved", "kp_sent"].includes(deal.status));
  const canType = !deal.archived_at && (isOwner || has("cd", "gd"));   // D-352
  const canTech = (isOwner || has("cd")) && can(me, "tech_params", 2) && !POST_WIN.includes(deal.status);

  async function preview() {
    if (!rfqFile) return;
    try { setRfqPreview(await api.upload(`/api/deals/${deal!.id}/rfq/preview`, rfqFile)); setErr(""); } catch (e) { setErr((e as Error).message); }
  }
  async function importRfq() {
    if (!rfqFile) return;
    try {
      const r = await api.upload<{ catalog_diff: Record<string, unknown>; warnings: unknown[] }>(`/api/deals/${deal!.id}/rfq/import`, rfqFile, { price_comment: priceComment });
      setRfqPreview(null); setRfqFile(null); setErr(Object.keys(r.catalog_diff).length ? "Есть различия с каталогом — см. позицию" : ""); load();
    } catch (e) {
      const d = (e as ApiError).detail as { message?: string; errors?: { message: string }[]; price_reference?: { deviation_pct: number } };
      setErr(d?.message + (d?.errors ? ": " + d.errors.map((x) => x.message).join("; ") : "") + (d?.price_reference ? ` (отклонение ${d.price_reference.deviation_pct} %)` : ""));
    }
  }
  async function addVariant() {
    await api.post(`/api/deals/${deal!.id}/variants`, { name: variantName, position_ids: (deal!.positions || []).map((p) => p.id) });
    setVariantName(""); load();
  }
  async function send() {
    const checks = deal!.checks || [];
    let body: { force?: boolean; comment?: string } = {};
    if (checks.length) {   // КД / ЗГД — отправка без полностью заполненных обязательных данных
      const items = deal!.check_items || [];
      const list = items.length ? items.map((x) => `• ${x.group}: ${[...x.fields, ...x.tech].join(", ")}`).join("\n") : `• ${checks.join("\n• ")}`;
      const c = (await askPrompt(`Не заполнено:\n${list}\n\nОтправить на расчёт всё равно? Логист и сервис увидят пометку в ленте. Комментарий (необязательно):`, ""));
      if (c === null) return;
      body = { force: true, comment: c };
    }
    try { await api.post(`/api/deals/${deal!.id}/send-to-calc`, body); setErr(""); load(); }
    catch (e) { const d = (e as ApiError).detail as { errors?: string[] }; setErr(d?.errors ? d.errors.join(" ") : (e as Error).message); }
  }
  async function purgeDeal() {
    if (!deal?.can_purge) return;
    try {
      const path = `/api/deals/${deal.id}/purge`;
      const p = await api.post<{number:string; token:string; counts:Record<string,number>; blockers:string[]; files:number; files_retained?:number; financial_impact:Record<string,{in:string;out:string}>}>(path + "-preview", {});
      if (p.blockers.length) { setErr("Удаление заблокировано. Проверьте связи — " + p.blockers.join(", ")); return; }
      const n = Object.values(p.counts).reduce((a,b) => a+b, 0);
      const impact = Object.entries(p.financial_impact || {}).map(([c,v]) => `${c}: поступления ${v.in}, расходы ${v.out}`).join("; ");
      const number = await askPrompt(`Безвозвратно удалить ${p.number}? Записей в базе — ${n}, из них прогнозов — ${p.counts.finance_obligations || 0}, задач — ${p.counts.tasks || 0}. Активные прогнозы: ${impact || "нет"}. Журнал и резервные копии сохранятся. Файлов в хранилище для фоновой очистки — ${p.files}.${p.files_retained ? ` Файлов вне папки сделки — ${p.files_retained}: они останутся в хранилище, будут удалены только ссылки этой сделки.` : ""} Введите номер сделки.`);
      if (number === null) return;
      if (number.trim() !== p.number) { setErr("Номер не совпадает. Сделка сохранена."); return; }
      const r = await api.post<{deleted:boolean; files_pending:number; files_retained?:number; purge_id:string}>(path, {number:p.number, token:p.token});
      toast((r.files_pending ? `Сделка удалена из базы. Файлов в очереди очистки: ${r.files_pending}. Операция: ${r.purge_id}` : "Сделка удалена из базы") + (r.files_retained ? `. Вне папки сделки сохранено файлов: ${r.files_retained}` : ""));
      nav("/deals", {replace:true});
    } catch (e) { setErr((e as Error).message); }
  }
  async function removeOrArchive() {
    const draft = deal!.status === "draft";
    const reason = (await askPrompt(draft ? `Удалить черновик ${deal!.number}? Сделка пропадёт из списков и задач. Укажите причину:` : `Перенести сделку ${deal!.number} в архив? Её можно будет открыть и вернуть из архива. Укажите причину:`));
    if (reason === null) return;
    if (!reason.trim()) { setErr("Укажите причину"); return; }
    try {
      await api.post(`/api/deals/${deal!.id}/delete`, { reason });
      if (draft) nav("/deals");
      else if (has("cd", "gd")) { const id = deal!.id; toast("Сделка перенесена в архив", { undo: () => api.post(`/api/deals/${id}/unarchive`).then(load) }); load(); }   // D-225: отмена = «Вернуть из архива»
      else { setErr("Сделка перенесена в архив"); load(); }
    } catch (e) { setErr((e as Error).message); }
  }
  async function unarchive() {
    try { await api.post(`/api/deals/${deal!.id}/unarchive`); notifySaved(setErr, "Сделка возвращена из архива"); load(); } catch (e) { setErr((e as Error).message); }
  }
  async function duplicate() {
    const comment = (await askPrompt("Дублировать заявку (новая заявка того же клиента: требования, технические характеристики, изображения, расчёты логиста и сервиса с пометкой «проверить»). Комментарий:")) ?? null;
    if (comment === null) return;
    try { const d = await api.post<Deal>(`/api/deals/${deal!.id}/duplicate`, { copy_calcs: true, comment }); nav(`/deals/${d.id}`); } catch (e) { setErr((e as Error).message); }
  }
  const posTerm = (p: Position) => {
    const t = p.production_term || {};
    if (t.unit !== "date" && !t.value) return "из ответа завода";
    const prod = t.unit === "date" ? `до ${fmtDate(t.fixed_date)}` : `${t.value} ${TERM_UNITS[t.unit || "calendar_days"]}`;
    return `${prod} ${PRODUCTION_START[t.start_event || "factory_contract"]}${t.fixed ? " · зафиксирован КД / ЗГД" : ""}`;
  };

  const phaseStart: Tab = phase === "sale" ? "main" : "execution";
  // доступные разделы сделки — один список и для строки вкладок, и для обзора (условия показа прежние)
  const saleTabs = ([["main", true], ["request", true], ["technique", can(me, "tech_params")], ["positions", true], ["offers", true], ["logistics", has("logistician", "cd", "fd", "gd")], ["service", has("cd", "gd") || ((!!deal.service_flag || deal.positions.some(p => p.local_options?.length)) && has("service_head", "fd"))],
    ["pricing", isMgmt], ["catalog", ["kp_sent", ...POST_WIN_STATUSES, "lost"].includes(deal.status) && (isOwner || has("cd"))]] as [Tab, boolean][]).filter((x) => x[1]).map((x) => x[0]);
  const contractTabs = ([["execution", true], ["delivery", has("logistician", "cd", "gd", "manager", "fd")], ["acceptance", ["contract", "execution", "closed"].includes(deal.status) && has("manager", "service_head", "cd", "gd", "fd", "logistician")],
    ["planfact", true], ["documents", can(me, "legal_docs")], ["legal", can(me, "legal_docs")]] as [Tab, boolean][]).filter((x) => x[1]).map((x) => x[0]);
  const historyTabs = ([["feed", true], ["versions", true], ["documents", !POST_WIN_STATUSES.includes(deal.status) && can(me, "legal_docs")]] as [Tab, boolean][]).filter((x) => x[1]).map((x) => x[0]);
  const nvAvail: Tab[] = [...new Set<Tab>(POST_WIN_STATUSES.includes(deal.status) ? [...saleTabs, ...contractTabs, "feed", "versions"] : [...saleTabs, ...historyTabs])];
  const nvGroups = TAB_GROUPS.map(([k, t, list]) => [k, t, list.filter((x) => nvAvail.includes(x))] as [string, string, Tab[]]).filter(([, , l]) => l.length > 0);
  const nvGroup = nvGroups.find(([, , l]) => l.includes(tab));
  // смена вкладки карточки — кнопка, а не ссылка: несохранённые правки (D-215) проверяем здесь, иначе вкладка размонтируется молча
  const nvPick = (t: Tab) => {
    void confirmLeave().then((ok) => {
      if (!ok) return;
      if (t === "feed" || t === "versions" || (t === "documents" && !POST_WIN_STATUSES.includes(deal.status))) setTabState(t);
      else setTab(t);
    });
  };
  const missing = (t: Tab) => (["draft", "rework"].includes(deal.status) ? (deal.check_items || []).filter((x) => x.tab === t) : []);
  const entryOf = (t: Tab): Entry => {
    const miss = missing(t);
    const stats: NonNullable<Entry["stats"]> = [];
    if (t === "positions") stats.push({ value: (deal.positions || []).length, label: "позиций" }, { value: (deal.positions || []).reduce((a, p) => a + (Number(p.qty) || 0), 0), label: "машин" });
    if (t === "offers" && deal.has_alternatives) stats.push({ value: (deal.variants || []).length, label: "предложений в КП" });
    if (t === "pricing") stats.push({ value: deal.current_version_no, label: "версия расчёта" });
    if (t === "execution" && deal.contract_number) stats.push({ value: deal.contract_number, label: "контракт с клиентом" });
    if (t === "execution" && deal.factory_contract_number) stats.push({ value: deal.factory_contract_number, label: "контракт с заводом" });
    // D-116: обзор показывает состояние, а не только описание раздела — где сейчас работа по сделке и чей ход
    const nt = deal.now?.task, nb = nt?.block || "";
    const nowTab: Tab | null = !nt ? null : nb.startsWith("pfdev:") ? "planfact" : nb.startsWith("stage:") || nb === "contract" ? "execution" : nb === "logistics" ? "logistics" : nb === "service" ? "service" : ["pricing", "visa", "gd", "kp"].includes(nb) ? "pricing" : "main";
    const here = nowTab === t && nt ? { label: <b>Сейчас: {nt.title}</b>, sub: `${nt.who} · срок ${fmtDate(nt.due)}${nt.overdue_days > 0 ? ` · просрочено ${nt.overdue_days} дн.` : ""}`, to: `/deals/${deal.id}?tab=${t}`, tone: nt.overdue_days > 0 ? "bad" : "info" } : null;
    return { key: t, title: TAB_TITLES[t], to: `/deals/${deal.id}?tab=${t}`, hint: here ? undefined : TAB_HINTS[t], stats, top: here,
      attention: miss.length ? `не заполнено: ${miss.reduce((a, x) => a + x.fields.length + x.tech.length, 0)}` : undefined };
  };
  return (
    <>
      <Crumbs items={tab === "overview" ? [{ label: "Рабочее место", to: "/" }, { label: "Сделки", to: "/deals" }, { label: deal.number }]
        : [{ label: "Рабочее место", to: "/" }, { label: "Сделки", to: "/deals" }, { label: deal.number, to: `/deals/${deal.id}` },
          ...(POST_WIN_STATUSES.includes(deal.status) && tab !== "feed" && tab !== "versions" ? [{ label: phase === "sale" ? "Продажа" : "Контракт и исполнение", to: `/deals/${deal.id}?tab=${phaseStart}` }] : []),
          { label: TAB_TITLES[tab] }]} />
      <div className="row dc-head" style={{ justifyContent: "space-between", alignItems: "flex-start" }}>
        <div className="dc-title">
          <div className="row" style={{ gap: 10, alignItems: "baseline", flexWrap: "wrap" }}>
            <h1 style={{ margin: 0 }}>{deal.number}</h1>
            <span style={{ fontSize: 15 }}>{deal.client_name}{deal.site && <span className="muted"> · {deal.site}</span>}</span>
            <span className="badge" style={{ background: toneOf(deal.status)[0], color: toneOf(deal.status)[1], fontWeight: 600 }}>{deal.status_detail || STATUS_TITLES[deal.status]}</span>
            {deal.parent_deal_id && <span className="badge">дубликат</span>}
            {deal.legal_review?.status && <span className={"badge " + (REVIEW_BADGE[deal.legal_review.status] || "")} title={deal.legal_review.comment || ""}>юрист: {{ in_review: "на проверке", ok: "замечаний нет", remarks: "есть замечания" }[deal.legal_review.status] || deal.legal_review.status}</span>}
          </div>
          <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
            {(deal.positions || []).slice(0, 3).map((p) => `${p.qty} × ${designation(p)}`).join(" · ")}{(deal.positions || []).length > 3 && ` · ещё ${deal.positions.length - 3}`}
            {!POST_WIN_STATUSES.includes(deal.status) && !["lost", "cancelled"].includes(deal.status) && <KpDeadline deal={deal} canEdit={isOwner || has("cd")} onSaved={load} />} · версия {deal.current_version_no}
            <DealSeller dealId={deal.id} seller={deal.seller} onSaved={load} />{deal.contract_number && ` · контракт ${deal.contract_number}`}{deal.factory_contract_number && ` · с заводом ${deal.factory_contract_number}`}
          </div>
        </div>
        <div className="row dc-acts" style={{ flexWrap: "wrap", justifyContent: "flex-end" }}>
          {!deal.archived_at && (editable || has("cd", "gd")) && ["draft", "rework"].includes(deal.status) && (
            <button className="btn" onClick={send} disabled={(deal.checks || []).length > 0 && !has("cd", "gd")} title={(deal.checks || []).join("\n")}>
              Отправить на расчёт{(deal.checks || []).length > 0 && has("cd", "gd") ? " (не всё заполнено)" : ""}</button>
          )}
          {/* D-250: вторичные действия и ссылки — одним меню «Ещё», чтобы шапка не занимала два-три ряда */}
          <div className="row dc-links" style={{ gap: 8, alignItems: "center" }}>
            <ActionMenu label="Ещё" onPick={(u) => nav(u)} items={[
              ...(deal.can_purge ? [{ title: "Удалить сделку навсегда…", url: "#purge", onClick: purgeDeal }] : []),
              ...((isOwner || has("cd")) ? [{ title: "Дублировать заявку", url: "#duplicate", onClick: duplicate }] : []),
              ...(has("cd", "gd") && !deal.archived_at && (has("gd") || !["contract", "execution", "closed"].includes(deal.status))
                ? [{ title: deal.status === "draft" ? "Убрать черновик…" : "В архив…", url: "#archive", onClick: removeOrArchive }] : []),
              ...(deal.client_id ? [{ title: `Клиент ${deal.client_name}`, url: `/legal?tab=counterparties&type=clients&client=${deal.client_id}`, sep: isOwner || has("cd", "gd") }] : []),
              ...(can(me, "finance_section") ? [{ title: "Финансы по сделке", url: `/finance?tab=calendar&deal_id=${deal.id}` }] : []),
              ...(can(me, "legal_docs") ? [POST_WIN_STATUSES.includes(deal.status) ? { title: "Договоры и юридические документы", url: `/deals/${deal.id}?tab=legal` } : { title: "Документы клиента и юридические", url: `/deals/${deal.id}?tab=documents` }] : []),
              { title: "Реестр договоров", url: "/legal?tab=contracts" }, { title: "Задачи", url: "/tasks" }]} />
          </div>
        </div>
      </div>
      <div className="dh-box">
        <StageStrip deal={deal} now={deal.now} />
        <NowLine now={deal.now} onGo={(block) => {
          if (block.startsWith("local_option_install_est:") && saleTabs.includes("service")) {
            const option=block.split(":")[1];
            if (!deal.positions.some(p=>p.local_options?.some(o=>o.id===option))) {
              setErr("Опция не найдена в составе сделки. Проверьте привязку задачи."); return;
            }
            setSp({tab:"service",option});
            setTab("service"); return;
          }
          if (block.startsWith("tech_reply:") && can(me,"tech_params")) {
            setSp({tab:"technique",machine:block.split(":")[1]});setTab("technique");return;
          }
          if (block.startsWith("pfdev:")) setTab("planfact");
          else if (block.startsWith("stage:")) setTab("execution");
          else if (block === "logistics") setTab("logistics"); else if (block === "service") setTab("service");
          else if (["pricing", "visa", "gd"].includes(block)) setTab("pricing"); else if (block === "kp") setTab("pricing");
          else if (block === "contract") setTab("execution"); else setTab("main"); }} />
      </div>
      {deal.archived_at && (
        <div className="alert warn row" style={{ justifyContent: "space-between" }}>
          <span>Сделка в архиве с {fmtDate(deal.archived_at)}{deal.archive_reason ? `: ${deal.archive_reason}` : ""}</span>
          {has("cd", "gd") && <button className="btn ghost" onClick={unarchive}>Вернуть из архива</button>}
        </div>)}
      {err && <div className={"alert " + (err.startsWith("Сделка выиграна") || err.startsWith("Результат") || err.startsWith("Сделка возвращена") || err.startsWith("Сделка перенесена") || err.startsWith("Статус уточнён") ? "info" : "error")}>{err}</div>}
      {phase === "sale" && <WaitingPanel deal={deal} me={me} onDone={(m) => { setErr(m); load(); }} />}
      <OutcomePanel deal={deal} me={me} onDone={(m) => { setErr(m); load(); if (m.startsWith("Сделка выиграна")) setTab("execution"); }} />
      {phase === "sale" && <div className="dc-kp"><KpActions dealId={deal.id} status={deal.status} canAct={!deal.archived_at && (isOwner || has("cd", "gd", "admin"))} canMark={!deal.archived_at && (isOwner || has("gd"))} onDone={() => { load(); }} /></div>}
      {!deal.archived_at && (editable || has("cd", "gd")) && ["draft", "rework"].includes(deal.status) && (deal.check_items || []).length > 0 &&
        <ChecksPanel items={deal.check_items!} onTech={tab!=="technique"&&can(me,"tech_params")?(machine)=>{setSp({tab:"technique",machine});setTab("technique")}:undefined} onGo={(it) => { void confirmLeave().then((ok) => { if (!ok) return; setTab(it.tab as Tab); if (it.position_id) openPos(it.position_id); }); }} />}
      <RelatedDeals dealId={deal.id} me={me} />

      {POST_WIN_STATUSES.includes(deal.status) && <div className="dc-sale-sum"><SaleSummary now={deal.now} />
        {SALE_TABS.includes(tab) && <span className="badge">продажа закрыта — раздел только для чтения</span>}</div>}
      
      {<nav className="dc-nav" aria-label="Разделы сделки">
        <div className="dc-groups">
          <button type="button" className={tab === "overview" ? "on" : ""} aria-current={tab === "overview" ? "page" : undefined} onClick={() => { void confirmLeave().then((ok) => { if (ok) setTabState("overview"); }); }}>Обзор</button>
          {nvGroups.map(([k, t, l]) => <button key={k} type="button" className={nvGroup?.[0] === k ? "on" : ""} aria-current={nvGroup?.[0] === k && l.length === 1 ? "page" : undefined}
            onClick={() => { if (nvGroup?.[0] !== k) nvPick(l[0]); }}>{t}{l.length > 1 && <span className="dc-gn">{l.length}</span>}</button>)}
        </div>
        {nvGroup && nvGroup[2].length > 1 && <div className="tabs dc-tabs">
          {nvGroup[2].map((t) => <button key={t} className={tab === t ? "active" : ""} aria-current={tab === t ? "page" : undefined} onClick={() => nvPick(t)}>{TAB_TITLES[t]}</button>)}
        </div>}
      </nav>}
      <div className="dc-body" ref={bodyRef}>
      {tab === "overview" && (
        <>
          {/* D-250: история КП — в «Обзоре» (и полностью — в «КП и история»), а не над вкладками на каждом экране сделки */}
          {["approved", "kp_sent"].includes(deal.status) && <KpRevisions dealId={deal.id} status={deal.status} onDone={() => { load(); }} readonly collapsible />}
          {POST_WIN_STATUSES.includes(deal.status) && <h2 style={{ margin: "4px 0 8px" }}>Контракт и исполнение</h2>}
          {POST_WIN_STATUSES.includes(deal.status) && <EntryGrid entries={contractTabs.map(entryOf)} />}
          {can(me, "price") && <CurrentOfferPanel dealId={deal.id} onOpen={saleTabs.includes("pricing") ? () => setTab("pricing") : undefined} />}
          <h2 style={{ margin: "4px 0 8px" }}>Продажа{POST_WIN_STATUSES.includes(deal.status) && <span className="muted" style={{ fontSize: 13, fontWeight: 400 }}> · фаза закрыта, данные только для чтения</span>}</h2>
          <EntryGrid entries={saleTabs.map(entryOf)} />
          <h2 style={{ margin: "4px 0 8px" }}>История и файлы</h2>
          <EntryGrid entries={historyTabs.map(entryOf)} />
          <WaitingSummary dealId={deal.id} stamp={deal} onOpen={(t) => { if (!nvAvail.includes(t as Tab)) return false; nvPick(t as Tab); return true; }} />
          <DealWorkTasks deal={deal} />
        </>)}

      {tab === "main" && (
        <div className="grid cols-2">
          <div className="card">
            <h2 style={{ marginTop: 0 }}>Шапка</h2>
            {directorInput && <DirectorFields key={JSON.stringify([deal.contact, deal.site, deal.region, deal.service_flag, deal.target_hours])} deal={deal} reload={load} />}
            <table><tbody>
              <tr><td>Клиент</td><td>{deal.client_name}</td></tr><tr><td>Контактное лицо</td><td>{deal.contact}</td></tr>
              <tr><td>Дата запроса</td><td>{fmtDate(deal.requested_at)}</td></tr>
              <tr><td>Базовая валюта</td><td>{deal.base_currency}</td></tr>
              <tr><td>Сервис до наработки</td><td>{deal.service_flag ? `да, ${deal.target_hours} м·ч` : "нет"}</td></tr>
              <tr><td>Альтернативные предложения в КП</td><td><label className="row"><input type="checkbox" checked={!!deal.has_alternatives} disabled={!editable} onChange={(e) => {
                  setErr("");
                  api.patch(`/api/deals/${deal.id}`, { has_alternatives: e.target.checked }).then(() => { setAltChoice(null); load(); }).catch((er) => {
                    const d = (er as ApiError).detail as { choose_variant?: { id: string; name: string; price_rub: number | null; positions: number }[] };
                    if (d?.choose_variant) { setAltChoice(d.choose_variant); setAltKeep(d.choose_variant[0]?.id || ""); } else setErr((er as Error).message);
                  });
                }} />
                {deal.has_alternatives ? "да — несколько предложений (А/Б) в одном КП" : "нет — одна сделка, одно КП"}</label>
                {altChoice && (   // задача 5: выключение альтернатив — выбор, какое предложение остаётся основным
                  <div className="alert warn" style={{ marginTop: 6 }}>
                    Останется одно предложение, остальные будут удалены вместе с их ценой и условиями. Какое оставить основным?
                    {altChoice.map((v) => (
                      <label key={v.id} className="row" style={{ marginTop: 4 }}><input type="radio" name="alt-keep" checked={altKeep === v.id} onChange={() => setAltKeep(v.id)} />
                        {v.name} <span className="muted">· позиций {v.positions}{v.price_rub != null && can(me, "price") ? ` · ${fmtRub(v.price_rub)} RUB` : ""}</span></label>))}
                    <div className="row" style={{ marginTop: 6 }}>
                      <button className="btn" disabled={!altKeep} onClick={() => api.patch(`/api/deals/${deal.id}`, { has_alternatives: false, keep_variant_id: altKeep }).then(() => { setAltChoice(null); load(); }).catch((er) => setErr((er as Error).message))}>Выключить альтернативы</button>
                      <button className="btn ghost" onClick={() => setAltChoice(null)}>отмена</button>
                    </div>
                  </div>
                )}</td></tr>
              {deal.kp_brand && <tr><td>Подача КП</td><td>{deal.kp_brand === "company" ? "под брендом компании" : "под маркой завода"}</td></tr>}
            </tbody></table>
          </div>
          <div className="card">
            <h2 style={{ marginTop: 0 }}>Условия оплаты клиента</h2>
            <p className="muted">Условия задаёт коммерческий директор (экран «Расчёт и утверждение»). Пока они не заданы, расчёт идёт по типовой схеме: 30 % после подписания, 70 % аккредитивом после пересечения границы. Менеджер может передать пожелания клиента.</p>
            <label className="f">Пожелания клиента по оплате
              <textarea rows={2} value={wishes} disabled={!editable} onChange={(e) => setWishes(e.target.value)} onBlur={() => wishes !== (deal.client_payment_wishes || "") && api.patch(`/api/deals/${deal.id}`, { client_payment_wishes: wishes }).then(load)} /></label>
            <div style={{ marginTop: 8 }}>{deal.payment_terms_set ? <span className="badge ok">условия заданы КД</span> : <span className="badge warn">типовая схема (КД не задал)</span>}</div>
            {(deal.client_payments || []).length > 0 && <table style={{ marginTop: 6 }}><tbody>{deal.client_payments.map((l) => <tr key={l.no}><td>{l.no}</td><td>{payText(l)}</td></tr>)}</tbody></table>}
            {deal.has_alternatives && deal.variants.filter((v) => v.client_payments?.length).map((v) => <div key={v.id} className="muted"><b>{v.name}:</b> {v.client_payments.map(payText).join("; ")}</div>)}
          </div>
          <DealParticipants dealId={deal.id} onChanged={load} />
        </div>
      )}

      {tab === "positions" && (() => { const multi = (deal.positions || []).length > 1;
        const shownPos = (deal.positions || []).find((x) => x.id === activePos) || (deal.positions || [])[0];
        return (
        <>
          <div className="card">
            <div className="section-head">
              <h2>Позиции</h2>
              {editable && <button className="btn add" onClick={() => setPosForm("new")}>Добавить вручную / из каталога</button>}
            </div>
            <table>
              <thead><tr><th>Завод</th><th>Тип машины</th><th>Марка и модель</th><th className="num">Кол-во</th><th className="num">Цена за ед.</th><th>Валюта</th><th className="num">Опции</th><th>Базис</th><th>Срок производства</th><th>Срок клиенту</th><th>Справка по цене</th><th>Источник</th>{editable && <th />}</tr></thead>
              <tbody>{(deal.positions || []).map((p) => {
                const pr = (p.price_reference || {}) as { last_price?: number; deviation_pct?: number; comment?: string };
                const dt = p.delivery_term || {};
                return (<tr key={p.id} style={multi && shownPos?.id === p.id ? { background: "var(--accent-soft)" } : undefined}><td>{p.factory_id ? factories[p.factory_id] || p.factory_id.slice(0, 8) : <span className="muted">не выбран</span>}</td><td>{machineKind(p.machine_type) ? <span className="pos-type"><MachineArt type={p.machine_type} width={48} />{p.machine_type}</span> : p.machine_type}
                    {p.type_block && <div className="badge warn">{p.type_block.replace(/^тип «.*» /, "")}</div>}
                    {canType && <div><button type="button" className="link-btn" onClick={() => setTypePos(p)}>{p.machine_type ? "сменить тип" : "выбрать тип"}</button></div>}</td><td>{multi ? <a href={"#pos-" + p.id} title="открыть технические характеристики позиции" onClick={(e) => { e.preventDefault(); openPos(p.id); }}
                    style={{ fontWeight: shownPos?.id === p.id ? 700 : 400 }}><b>{designation(p) || "модель — из ответа завода"}</b></a> : designation(p) ? <b>{designation(p)}</b> : <span className="muted">из ответа завода</span>}{p.execution_id && <span className="badge" title="из каталога"> каталог</span>}</td><td className="num">{p.qty}</td>
                  <td className="num">{p.unit_price ? fmtRub(p.unit_price) : <span className="muted">—</span>}</td><td>{p.currency}</td><td className="num">{fmtRub(p.options_price)}</td><td>{p.basis}</td><td>{posTerm(p)}</td>
                  <td className="muted">{TERM_UNITS[dt.unit || "calendar_days"]} {DELIVERY_START[dt.start_event || "client_contract"]} (+10 %, до недели)</td>
                  <td>{pr.last_price ? <>посл. {fmtRub(pr.last_price)} ({pr.deviation_pct} %) {pr.comment && <span className="muted">— {pr.comment}</span>}</> : <span className="muted">нет истории</span>}</td>
                  <td>{p.rfq_import_id ? <span className="badge accent">RFQ</span> : p.offer_id ? <span className="badge">ответ завода</span> : <span className="badge">вручную</span>}</td>
                  {editable && <td className="row"><button className="btn ghost" onClick={() => setPosForm(p)}>изменить</button>
                    <button className="btn ghost" onClick={async () => { if ((await askConfirm(`Удалить позицию ${designation(p)}?`))) api.del(`/api/deals/${deal.id}/positions/${p.id}`).then(load); }}>удалить</button></td>}</tr>);
              })}</tbody>
            </table>
            {deal.start_type && <p className="muted">Тип при заведении сделки: <b>{deal.start_type.name}</b>{deal.start_type.pending ? " — ждёт решения ЗГД" : deal.start_type.archived ? " — в архиве, выберите другой" : ""}. Он подставится в первую позицию.</p>}
          </div>
          <MachineTypeRequests dealId={deal.id} stamp={deal} onChanged={load} />
          {typePos && <ChangeMachineType key={typePos.id} dealId={deal.id} position={typePos} onDone={() => { setTypePos(null); load(); }} onCancel={() => setTypePos(null)} />}
          {editable && posForm && (
            <PositionForm dealId={deal.id} position={posForm === "new" ? undefined : posForm} initial={posForm !== "new" ? undefined : startPos || (deal.start_type && !deal.start_type.archived ? { type: deal.start_type.name, qty: "1" } : undefined)}
              onDone={() => { setPosForm(null); if (startPos) window.history.replaceState(null, "", window.location.pathname); load(); }} onCancel={() => setPosForm(null)} />
          )}
          {editable && (
            <div className="card">
              {can(me,"tech_params") && <div className="row">
                <button className="btn secondary" onClick={()=>nvPick("technique")}>Требования и ответы → Техника</button>
                {has("gd") && <label><input type="checkbox" checked={legacyTech} onChange={e=>setLegacyDeal(e.target.checked ? deal.id : "")}/> Резервный ввод · ЗГД · до перезагрузки</label>}
              </div>}
              {legacyTech && <>
              <h2 style={{ marginTop: 0 }}>Импорт RFQ (двуязычный шаблон RU-CN)</h2>
              <p className="muted">Позицию можно завести тремя способами: выбрать исполнение из каталога, загрузить заполненный заводом файл RFQ или ввести поля вручную. Технические характеристики затем правятся в таблице ниже, а запрос заводу формируется из неё.</p>
              <div className="row">
                <input type="file" accept=".xlsx" onChange={(e) => setRfqFile(e.target.files?.[0] || null)} />
                <button className="btn secondary" onClick={preview} disabled={!rfqFile}>Предпросмотр</button>
                <input placeholder="комментарий к отклонению цены (если > порога)" value={priceComment} onChange={(e) => setPriceComment(e.target.value)} style={{ width: 300 }} />
                <button className="btn" onClick={importRfq} disabled={!rfqFile}>Импортировать</button>
              </div>
              {rfqPreview && <RfqPreview data={rfqPreview} />}
              </> }
            </div>
          )}
          {(deal.positions || []).filter((p) => !multi || p.id === shownPos?.id).map((p) => (
            <div className="card" key={"q" + p.id} id={"pos-" + p.id} style={{ scrollMarginTop: 80 }}>
              <div className="row" style={{ justifyContent: "space-between" }}>
                <h2 style={{ marginTop: 0 }} className={"pos-title"}>{<MachineArt type={p.machine_type} width={80} />}<span>{p.machine_type} {designation(p)} × {p.qty}</span></h2>
                {multi && <div className="row">
                  <span className="muted">позиция {(deal.positions || []).findIndex((x) => x.id === p.id) + 1} из {(deal.positions || []).length}:</span>
                  <select value={p.id} onChange={(e) => openPos(e.target.value)}>
                    {(deal.positions || []).map((x, i) => <option key={x.id} value={x.id}>{i + 1}. {x.machine_type} {designation(x)}</option>)}</select>
                </div>}
              </div>
              {legacyTech && can(me, "tech_params") && <TechParamsTable key={p.id} dealId={deal.id} position={p} canEdit={canTech} canDelete={has("admin", "cd", "gd")} onChanged={load} />}
              <div style={{ marginTop: 14 }}>{can(me, "images") && <ImagesBlock dealId={deal.id} position={p} me={me} onChanged={load} />}</div>
              <div style={{ marginTop: 14 }}>{can(me, "local_options") && <LocalOptionsBlock dealId={deal.id} position={p} me={me} onChanged={load} />}</div>
              <div style={{ marginTop: 14 }}><ZipBlock dealId={deal.id} positionId={p.id} canEdit={has("manager", "service_head", "cd", "gd")} /></div>
              <div style={{ marginTop: 14 }}><ModelDocsBlock dealId={deal.id} positionId={p.id} canUpload={!me.roles.every((r) => r.code === "observer")} canRemove={has("cd", "gd")} /></div>
              <details style={{ marginTop: 10 }}><summary className="muted" style={{ cursor: "pointer" }}>Опросник RFQ по кодам (как импортировано)</summary><Questionnaire position={p} /></details>
              {Array.isArray(p.options) && p.options.length > 0 && <div className="muted" style={{ marginTop: 6 }}>Опции завода (на 1 машину): {p.options.map((o: { name?: string; value?: number | null }) => `${o.name}${o.value != null ? ` — ${fmtRub(o.value)} ${p.currency}` : " (цена не указана)"}`).join("; ")}</div>}
            </div>
          ))}
          {deal.has_alternatives && (
            <div className="card">
              <h2 style={{ marginTop: 0 }}>Альтернативные предложения в КП</h2>
              <ul>{(deal.variants || []).map((v) => <li key={v.id}>{v.name} <span className="muted">({v.position_ids.length} поз.)</span>{v.price_rub != null && <> — цена {fmtRub(v.price_rub)} RUB</>}{deal.won_variant_id === v.id && <span className="badge ok"> выбрал клиент</span>}
                {editable && <button className="btn ghost" style={{ padding: "0 6px", marginLeft: 6 }} onClick={() => api.del(`/api/deals/${deal.id}/variants/${v.id}`).then(load)}>×</button>}</li>)}</ul>
              {editable && <div className="row"><input placeholder="Название предложения (А / Б)" value={variantName} onChange={(e) => setVariantName(e.target.value)} /><button className="btn secondary" onClick={addVariant} disabled={!variantName}>Добавить предложение (все позиции)</button></div>}
              <p className="muted">Минимум два предложения; состав позиций каждого можно изменить через API/КД. Условия оплаты и цену по каждому предложению задаёт КД.</p>
            </div>
          )}
        </>); })()}

      {tab === "offers" && (
        <>
          {(deal.positions || []).length > 0 && <DeviationsPanel key={me.id} dealId={deal.id} factories={factories} />}
          {(deal.positions || []).map((p) => <div className="card" key={"o" + p.id}><h2 style={{ marginTop: 0 }}>{designation(p)} × {p.qty}</h2><OffersBlock dealId={deal.id} position={p} me={me} onChanged={load} /></div>)}
          {(deal.positions || []).length === 0 && <div className="card muted">Сначала добавьте позицию</div>}
        </>
      )}

      {tab === "technique" && can(me, "tech_params") && <TechDesk key={deal.id+":"+sp.get("machine")} number={deal.number} id={deal.id} go={nvPick} open={openPos} reload={load} />}
      {tab === "request" && <ClientRequestTab key={me.id} deal={deal} reload={load} />}
      {tab === "logistics" && <LogisticsBlock key={me.id} deal={deal} me={me} reload={load} />}
      {tab === "service" && <ServiceBlock key={me.id+":"+sp.get("option")} deal={deal} me={me} reload={load} />}
      {tab === "pricing" && <ApprovalScreen key={me.id} deal={deal} me={me} reload={load} />}
      {tab === "execution" && <ExecutionTab key={me.id} deal={deal} me={me} reload={load} />}
      {tab === "delivery" && <DeliveryTab dealId={deal.id} />}
      {tab === "acceptance" && <AcceptanceTab dealId={deal.id} />}
      {tab === "planfact" && <PlanFactTab key={me.id} deal={deal} />}
      {tab === "documents" && <DocumentsTab deal={deal} me={me} onChanged={load} />}
      {tab === "legal" && <LegalDocsTab deal={deal} me={me} reload={load} />}

      {tab === "catalog" && (
        <div className="card">
          <h2 style={{ marginTop: 0 }}>Занесение оборудования в каталог</h2>
          <p className="muted">Отметьте, что занести: новую модель и/или новое исполнение (набор технических характеристик). После подтверждения менеджера запись уходит КД/ЗГД на проверку; до подтверждения в подборе не участвует. История цен пишется автоматически.</p>
          <table><thead><tr><th /><th>Модель</th><th>Модель в каталоге</th><th>Исполнение</th><th>Параметров заполнено</th><th>Название исполнения</th></tr></thead>
            <tbody>{cand.map((c) => (
              <tr key={c.position_id}><td><input type="checkbox" checked={!!candSel[c.position_id]} disabled={c.execution_exists || !!c.pending_execution_id} onChange={(e) => setCandSel({ ...candSel, [c.position_id]: e.target.checked })} /></td>
                <td>{c.model}</td><td>{c.model_exists ? "есть" : <span className="badge warn">новая</span>}</td>
                <td>{c.execution_exists ? <span className="badge ok">уже есть (история дополнена)</span> : c.pending_execution_id ? <span className="badge warn">на проверке у КД</span> : <span className="badge">новое</span>}</td>
                <td>{c.params_filled} / {c.params_total}</td>
                <td><input placeholder={`${c.model} — ${deal.number}`} id={`nm-${c.position_id}`} /></td></tr>))}</tbody></table>
          <div className="row" style={{ marginTop: 8 }}>
            <button className="btn" disabled={!Object.values(candSel).some(Boolean)} onClick={() => {
              const ids = Object.keys(candSel).filter((k) => candSel[k]);
              const names = Object.fromEntries(ids.map((k) => [k, (document.getElementById(`nm-${k}`) as HTMLInputElement | null)?.value || ""]));
              api.post(`/api/deals/${deal.id}/catalog/propose`, { position_ids: ids, names }).then(() => { setErr(""); api.get<typeof cand>(`/api/deals/${deal.id}/catalog/candidates`).then(setCand); }).catch((e) => setErr(e.message));
            }}>Подтвердить и отправить КД</button>
          </div>
        </div>
      )}

      {tab === "feed" && <div className="card"><DealFeed dealId={deal.id} full /></div>}
      {FEED_SECTION[tab] !== undefined && <SectionFeed key={deal.id + tab} dealId={deal.id} section={FEED_SECTION[tab]!} title={FEED_TITLE[FEED_SECTION[tab]!]} />}
      {tab === "versions" && (
        <div className="card">
          <table><thead><tr><th>Версия</th><th>Причина</th><th>Дата</th><th>Excel-расчёт</th><th>КП</th></tr></thead>
            <tbody>{versions.map((v) => (
              <tr key={v.id}><td>v{v.version_no}</td><td>{v.reason}</td><td>{new Date(v.created_at).toLocaleString("ru-RU")}</td>
                <td>{v.excel_path && <><a href={`/api/files/${v.excel_path}`}>полный</a> · </>}{v.excel_manager_path && <a href={`/api/files/${v.excel_manager_path}`}>версия менеджера</a>}</td>
                <td>{v.kp_path && <a href={`/api/files/${v.kp_path}`}>КП.docx</a>}{!!v.kp_meta?.kp_brand && <span className="muted"> · {v.kp_meta.kp_brand === "company" ? "бренд компании" : "марка завода"}{Number(v.kp_meta.images_in_document) > 0 && `, изображений ${String(v.kp_meta.images_in_document)}`}</span>}</td></tr>))}</tbody></table>
        </div>
      )}
      </div>
    </>
  );
}

function RfqPreview({ data }: { data: Record<string, unknown> }) {
  const fields = data.fields as Record<string, { label_ru: string; value: unknown; unit: string; is_l: boolean }>;
  const missing = (data.missing_required as string[]) || [];
  const errors = (data.errors as { code: string; message: string; severity: string }[]) || [];
  return (
    <div style={{ marginTop: 10 }}>
      <div className="muted">Версия шаблона: {String(data.template_version)} · ЗИП: {(data.spare_parts as unknown[]).length} строк</div>
      {errors.map((e, i) => <div key={i} className={"alert " + (e.severity === "error" ? "error" : "warn")}>{e.message}</div>)}
      <table><thead><tr><th>Код</th><th>Параметр</th><th>Значение</th><th>Ед.</th><th>Для логиста</th></tr></thead>
        <tbody>{Object.entries(fields).map(([code, f]) => (
          <tr key={code} style={{ background: missing.includes(code) ? "#ffe3e3" : undefined }}><td>{code}</td><td>{f.label_ru}</td><td>{f.value == null ? <span className="badge bad">пусто</span> : String(f.value)}</td><td>{f.unit}</td><td>{f.is_l ? "да" : ""}</td></tr>))}</tbody></table>
    </div>
  );
}
