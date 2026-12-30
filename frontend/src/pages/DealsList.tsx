import { Crumbs } from "../components/Levels";
import { useEffect, useMemo, useRef, useState } from "react";
import { changedSince, readSeen, writeSeen } from "../seen";
import { useTableLabels } from "../components/useTableLabels";
import { Loading } from "../components/States";
import { toneOf } from "../colors";
import { useNavigate, useSearchParams } from "react-router-dom";
import { api, fmtRub } from "../api";
import { can, STATUS_TITLES, type Deal, type Me } from "../types";
import { COLUMNS, ColumnPicker, Timeline, daysTo, onDay, PRIO_ORDER, STAGE_TITLES, useColumns, type Block, type Row, type SortKey, type Stage } from "../components/DealsTable";
import ColleaguesDeals from "../components/ColleaguesDeals";
import PartsCreateForm from "../components/PartsRequestCreate";
import { askAlert, askPrompt } from "../components/Dialogs";
import NewMachineType from "../components/NewMachineType";
import TenderInbox from "../components/TenderInbox";
import MachineTypeSelect, { matchType, type MType } from "../components/MachineTypeSelect";

// Заявка на запчасти в списке сделок (единый раздел «Сделки»: ГШО и запчасти)
type PartsRow = { id: string; number: string; client_id: string; client_name: string; machine: string; urgent: boolean; created_at: string; manager_id: string | null; manager_name: string;
  warranty: boolean; lines: number; status_text: string; closed: string; stage: Stage; stage_title: string; block: Exclude<Block, "archive">; price_rub: number };
// Общие этапы для ГШО и запчастей: ими считают воронку, доску и рабочее место
const STAGE_OF_STATUS: Record<string, Stage> = { draft: "request", logistics_calc: "request", service_calc: "request", calc_ready: "calc", cd_approval: "calc", fd_visa: "calc", gd_visa: "calc", rework: "calc",
  approved: "kp", kp_sent: "kp", won: "execution", contract: "execution", execution: "execution", closed: "closed", lost: "closed", cancelled: "closed" };
const stageOf = (d: Row): Stage => d.stage || STAGE_OF_STATUS[d.status] || "request";
const toRow = (r: PartsRow): Row => ({ ...(r as unknown as Row), kind: "parts", status: `parts:${r.stage}`, status_detail: r.status_text, priority: r.urgent ? "urgent" : "normal", equipment: r.machine,
  machines: r.lines, equipment_lines: [], requested_at: r.created_at, kp_due: null, current_version_no: 0 });
type DealType = "" | "gsho" | "parts";

// Блоки экрана: в обработке (до результата), выигранные (контракт, исполнение, закрытые), проигранные и отменённые
const BLOCK_STATUSES: Record<Exclude<Block, "archive">, string[]> = {
  work: ["draft", "logistics_calc", "service_calc", "calc_ready", "cd_approval", "fd_visa", "gd_visa", "rework", "approved", "kp_sent"],
  won: ["won", "contract", "execution", "closed"],
  lost: ["lost", "cancelled"],
};
const blockOfStatus = (st: string): Exclude<Block, "archive"> => (BLOCK_STATUSES.won.includes(st) ? "won" : BLOCK_STATUSES.lost.includes(st) ? "lost" : "work");
const blockOf = (d: Row): Exclude<Block, "archive"> => d.block || blockOfStatus(d.status);
// цвет статуса по этапу воронки
// фирменная палитра: красный акцент, чёрный, серые — без зелёного и синего. Чем дальше по воронке, тем темнее; после выигрыша — красный.
const dealDate = (d: Row) => (d.requested_at || d.created_at || "") as string;
const kpOverdue = (d: Row) => d.kind !== "parts" && BLOCK_STATUSES.work.slice(0, 9).includes(d.status) && (daysTo(d.kp_due) ?? 1) < 0;

const taskDue = (d: Row) => (d.my_tasks || []).map((t) => t.due || "9999").sort()[0] || (d.my_tasks?.length ? "9998" : "99999");
const sortVal = (d: Row, k: SortKey): string | number => {
  switch (k) {
    case "number": return d.number; case "date": return dealDate(d); case "client": return d.client_name || "";
    case "status": return d.kind === "parts" ? ["request", "calc", "kp", "execution", "closed"].indexOf(stageOf(d)) * 10 + 5 : BLOCK_STATUSES.work.concat(BLOCK_STATUSES.won, BLOCK_STATUSES.lost).indexOf(d.status);
    case "kp_due": return d.kp_due || "9999"; case "priority": return PRIO_ORDER[d.priority] ?? 1; case "manager": return d.manager_name || "";
    case "price": return d.price_rub ?? -1; case "machines": return d.machines ?? 0; case "next": return d.exec?.next?.on || "9999"; case "progress": return d.exec ? d.exec.done / Math.max(d.exec.total, 1) : -1;
    // мои задачи по сделке (D-073): ближайший срок; «приоритет + срок» — сначала важнее, внутри — раньше срок
    case "task": return taskDue(d);
    case "prio_task": return `${9 - (PRIO_ORDER[d.priority] ?? 1)}|${taskDue(d)}`;
    case "stage_days": return d.stage_days ?? -1; case "decision": return d.decision_expected_on || "9999";
    case "delivery": return d.delivery?.done_on ? "9999" : d.delivery?.contract_on || d.delivery?.forecast_on || "9998";
    case "payments": return d.payments ? d.payments.pct : -1; case "margin": return d.margin_pct ?? -999;
    case "factories": return d.factories ? d.factories.answered / Math.max(d.factories.requested, 1) : 2; case "waiting": return d.waiting?.[0]?.due || "9999";
  }
};

/** Задача 9: связанные заявки (исходная и её дубли) идут подряд — дубли сразу под исходной, с отступом. */
function grouped(deals: Row[]): Row[] {
  const byGroup = new Map<string, Row[]>();
  for (const d of deals) { const g = d.group || d.id; if (!byGroup.has(g)) byGroup.set(g, []); byGroup.get(g)!.push(d); }
  const out: Row[] = [], seen = new Set<string>();
  for (const d of deals) {
    const g = d.group || d.id;
    if (seen.has(g)) continue;
    seen.add(g);
    const members = byGroup.get(g)!;
    out.push(...members.filter((m) => !m.parent_number), ...members.filter((m) => m.parent_number).sort((a, b) => a.number.localeCompare(b.number, "ru", { numeric: true })));
  }
  return out;
}

const PARTS_TONE_STATUS: Record<Stage, string> = { request: "draft", calc: "cd_approval", kp: "kp_sent", execution: "execution", closed: "closed" };
// сохранённые виды: готовые и свои (localStorage), вид = блок + фильтры + порядок + плитка
type View = { id: string; title: string; block: Block; f?: Partial<Filters>; sort?: { key: SortKey; dir: 1 | -1 }; tile?: string; own?: boolean };
const PRESETS: View[] = [
  { id: "hot", title: "Мои горящие", block: "work", f: { flag: "mine" }, tile: "kp3", sort: { key: "kp_due", dir: 1 } },
  { id: "kpweek", title: "Приём КП на неделе", block: "work", tile: "kp7", sort: { key: "kp_due", dir: 1 } },
  { id: "client", title: "Ждут клиента", block: "work", f: { statuses: ["kp_sent"] }, sort: { key: "decision", dir: 1 } },
  { id: "visa", title: "На визах", block: "work", tile: "visa", sort: { key: "stage_days", dir: -1 } },
  { id: "late", title: "Исполнение с просрочкой", block: "won", f: { flag: "overdue" }, sort: { key: "next", dir: 1 } },
];
type Filters = { q: string; manager: string; client: string; priority: string; statuses: string[]; flag: "" | "overdue" | "mine"; type: DealType };
const EMPTY_F: Filters = { q: "", manager: "", client: "", priority: "", statuses: [], flag: "", type: "" };
const load = <T,>(k: string, d: T): T => { try { const v = JSON.parse(localStorage.getItem(k) || ""); return v ?? d; } catch { return d; } };
const save = (k: string, v: unknown) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* хранилище недоступно */ } };

export default function DealsList({ me }: { me: Me }) {
  const [deals, setDeals] = useState<Row[]>([]);
  const [since] = useState(() => readSeen<string>("deals"));   // D-225: прошлый визит — для отметки «изменено»
  const [loaded, setLoaded] = useState(false);       // новый вид: «загрузка» отдельно от «сделок нет»
  const [fOpen, setFOpen] = useState(false);         // новый вид, телефон: фильтры свёрнуты
  const tblRef = useRef<HTMLTableElement>(null);
  const [clients, setClients] = useState<{ id: string; name: string; sites: { name: string }[] }[]>([]);
  const [showNew, setShowNew] = useState(new URLSearchParams(window.location.search).get("new") === "1");   // с рабочего места: сразу открыть форму
  const [newKind, setNewKind] = useState<"gsho" | "parts">((new URLSearchParams(window.location.search).get("new_type") as "parts") === "parts" ? "parts" : "gsho");
  const partsReader = me.roles.some((r) => ["manager", "cd", "fd", "gd", "purchasing", "service_head", "logistician", "admin", "observer"].includes(r.code));
  const partsCreator = me.roles.some((r) => ["manager", "cd", "gd", "purchasing"].includes(r.code));
  const [partsMeta, setPartsMeta] = useState<{ channels: Record<string, string>; line_status: Record<string, string>; close_kinds: Record<string, string>; can_create: boolean } | null>(null);
  useEffect(() => { if (partsCreator) api.get<typeof partsMeta>("/api/parts/requests/meta").then(setPartsMeta).catch(() => setPartsMeta(null)); }, [partsCreator]);
  const [form, setForm] = useState({ client_id: "", contact: "", kp_due: "", kp_due_time: "", tender_platform: "", tender_number: "", priority: "normal", service_flag: false, target_hours: "", site: "", region: "" });
  // D-071: тип техники при заведении сделки — после создания сразу открывается заявка по шаблону этого типа
  const [mtypes, setMtypes] = useState<MType[]>([]);
  const [eq, setEq] = useState({ type: "", qty: "1" });
  const [err, setErr] = useState("");
  const nav = useNavigate();
  const isManager = me.roles.some((r) => ["manager", "cd", "gd"].includes(r.code));
  const canAssign = me.roles.some((r) => ["cd", "gd"].includes(r.code));
  const [managers, setManagers] = useState<{ id: string; display_name: string }[]>([]);
  const [managerId, setManagerId] = useState("");
  useEffect(() => {
    if (canAssign) api.get<{ users: { id: string; display_name: string; roles: string[] }[] }>("/api/team").then((r) => setManagers(r.users.filter((u) => u.roles.includes("manager") && u.id !== me.id))).catch(() => setManagers([]));
  }, [canAssign, me.id]);

  // блок реестра — в адресе (?block=work|won|lost|archive): «Назад» возвращает прежний блок; без параметра — запомненный выбор
  const [sp, setSp] = useSearchParams();
  const urlBlock = sp.get("block") as Block | null;   // с рабочего места: ?block=won|work|archive
  const [storedBlock] = useState<Block>(() => load<Block>("gsho.dealsBlock", "work"));
  const block: Block = urlBlock && ["work", "won", "lost", "archive"].includes(urlBlock) ? urlBlock : storedBlock;
  const setBlock = (b: Block) => { save("gsho.dealsBlock", b); setF({ ...f, statuses: [] }); setTile(""); setDay(""); const n = new URLSearchParams(sp); n.set("block", b); setSp(n); };
  const urlType = new URLSearchParams(window.location.search).get("type") as DealType | null;
  const urlFlag = new URLSearchParams(window.location.search).get("flag");   // D-150: «Хвосты» ЗГД → ?block=won&flag=overdue
  const [f, setFState] = useState<Filters>(() => ({ ...EMPTY_F, type: "gsho", ...load<Partial<Filters>>("gsho.dealsFilters", {}), ...(urlType === "gsho" || urlType === "parts" ? { type: urlType } : {}),
    ...(urlFlag === "overdue" ? { flag: "overdue", type: "gsho", q: "", manager: "", client: "", statuses: [] } : {}) }));
  const setF = (x: Filters) => { setFState(x); save("gsho.dealsFilters", x); };
  const [tile, setTile] = useState("");   // плитка-показатель как быстрый отбор
  const [day, setDay] = useState("");     // день на ленте сроков
  const [dense, setDense] = useState<boolean>(() => load<boolean>("gsho.dealsDense", true));
  const [views, setViews] = useState<View[]>(() => load<View[]>("gsho.dealsViews", []));
  const [viewId, setViewId] = useState("");
  const urlSort = new URLSearchParams(window.location.search).get("sort") as SortKey | null;
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>(() => (urlSort ? { key: urlSort, dir: 1 as 1 | -1 } : load("gsho.dealsSort2", { key: "date" as SortKey, dir: -1 as 1 | -1 })));
  const toggleSort = (key: SortKey) => {
    const next = { key, dir: (sort.key === key ? -sort.dir : ["date", "priority", "price", "progress"].includes(key) ? -1 : 1) as 1 | -1 };
    setSort(next); save("gsho.dealsSort2", next);
  };
  const [archive, setArchive] = useState<Row[]>([]);
  const [parts, setParts] = useState<Row[]>([]);
  useEffect(() => { api.get<Row[]>("/api/deals").then((rows) => { setDeals(rows.map((d) => ({ ...d, kind: "gsho" as const }))); writeSeen("deals", new Date().toISOString()); }).finally(() => setLoaded(true)); }, []);
  useEffect(() => { if (partsReader) api.get<PartsRow[]>("/api/parts/requests?open_only=false").then((rows) => setParts(rows.map(toRow))).catch(() => setParts([])); }, [partsReader]);
  const all = useMemo(() => [...deals, ...parts], [deals, parts]);
  useEffect(() => { if (block === "archive") api.get<Row[]>("/api/deals?archived=true").then((rows) => setArchive(rows.map((d) => ({ ...d, kind: "gsho" as const })))); }, [block]);
  const byType = (d: Row) => !f.type || (d.kind || "gsho") === f.type;
  const counts = useMemo(() => ({ work: all.filter((d) => byType(d) && blockOf(d) === "work").length, won: all.filter((d) => byType(d) && blockOf(d) === "won").length,
    lost: all.filter((d) => byType(d) && blockOf(d) === "lost").length }), [all, f.type]);
  const typeCounts = useMemo(() => ({ gsho: deals.length, parts: parts.length }), [deals, parts]);
  const inBlock = (block === "archive" ? archive : all.filter((d) => blockOf(d) === block)).filter(byType);
  const q = f.q.trim().toLowerCase();
  const shown = inBlock.filter((d) => (!q || [d.number, d.client_name, d.site, d.equipment, d.contract_number, d.factory_contract_number, d.manager_name].some((x) => (x || "").toLowerCase().includes(q)))
    && (!f.manager || d.manager_id === f.manager) && (!f.client || d.client_id === f.client) && (!f.priority || String(PRIO_ORDER[d.priority] ?? 1) === f.priority)
    && (!f.statuses.length || f.statuses.includes(d.kind === "parts" ? `stage:${stageOf(d)}` : d.status))
    && (f.flag !== "overdue" || kpOverdue(d) || (d.exec?.overdue || 0) > 0) && (f.flag !== "mine" || d.manager_id === me.id));
  const visa = (d: Row) => ["calc_ready", "cd_approval", "fd_visa", "gd_visa"].includes(d.status);
  const kpIn = (d: Row, n: number) => d.kind !== "parts" && BLOCK_STATUSES.work.slice(0, 9).includes(d.status) && (daysTo(d.kp_due) ?? 99) <= n;
  const TILES: Record<string, (d: Row) => boolean> = {
    kp_late: kpOverdue, kp3: (d) => kpIn(d, 3) && !kpOverdue(d), kp7: (d) => kpIn(d, 7), visa, rework: (d) => d.status === "rework",
    kp_sent: (d) => d.status === "kp_sent" || (d.kind === "parts" && stageOf(d) === "kp"), stand: (d) => d.kind === "parts" && !!d.urgent,
    contract: (d) => ["won", "contract"].includes(d.status), execution: (d) => d.status === "execution", exec_late: (d) => (d.exec?.overdue || 0) > 0,
    pay_late: (d) => (d.payments?.overdue || 0) > 0, deliv_late: (d) => !!d.delivery?.contract_on && !d.delivery.done_on && (daysTo(d.delivery.contract_on) ?? 1) < 0 };
  const base = shown;
  const picked = base.filter((d) => (!tile || !TILES[tile] || TILES[tile](d)) && onDay(d, day));
  // D-248: реестр показывается порциями по 50 строк; смена блока, фильтров или порядка — снова с начала
  const [lim, setLim] = useState(50);
  const limKey = JSON.stringify([block, f, sort, tile, day]);
  useEffect(() => { setLim(50); }, [limKey]);
  const sorted = [...picked].sort((a, b) => {
    const x = sortVal(a, sort.key), y = sortVal(b, sort.key);
    const c = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), "ru", { numeric: true });
    return c * sort.dir || a.number.localeCompare(b.number, "ru", { numeric: true }) * -1;
  });
  const statusChips: (readonly [string, number])[] = block === "archive" ? [] : f.type === "parts"
    ? (Object.keys(STAGE_TITLES) as Stage[]).map((st) => [`stage:${st}`, inBlock.filter((d) => stageOf(d) === st).length] as const).filter(([, n]) => n > 0)
    : [...BLOCK_STATUSES[block].map((st) => [st, inBlock.filter((d) => d.kind !== "parts" && d.status === st).length] as const),
       ...(Object.keys(STAGE_TITLES) as Stage[]).map((st) => [`stage:${st}`, inBlock.filter((d) => d.kind === "parts" && stageOf(d) === st).length] as const)].filter(([, n]) => n > 0);
  const chipTitle = (st: string) => (st.startsWith("stage:") ? `ЗЧ · ${STAGE_TITLES[st.slice(6) as Stage]}` : STATUS_TITLES[st]);
  const chipTone = (st: string) => toneOf(st.startsWith("stage:") ? PARTS_TONE_STATUS[st.slice(6) as Stage] : st);
  const mgrs = [...new Map(inBlock.filter((d) => d.manager_id).map((d) => [d.manager_id, d.manager_name || "—"])).entries()].sort((a, b) => a[1].localeCompare(b[1], "ru"));
  const cls = [...new Map(inBlock.filter((d) => d.client_id).map((d) => [d.client_id, d.client_name || "—"])).entries()].sort((a, b) => a[1].localeCompare(b[1], "ru"));
  const anyFilter = JSON.stringify({ ...f, q: f.q.trim(), type: "" }) !== JSON.stringify(EMPTY_F);
  const fin = can(me, "finance_analytics");   // суммы и портфель — только ФД, КД, ЗГД
  const sumOf = (rows: Row[]) => (fin && rows.some((d) => d.price_rub != null) ? `${fmtRub(rows.reduce((s_, d) => s_ + (d.price_rub || 0), 0))} RUB` : "");
  const tl = (key: string, title: string, tone = "", hint = ""): [string, string, number, string, string, string] => { const rows = base.filter(TILES[key]); return [key, title, rows.length, tone, sumOf(rows), hint]; };
  const kpis: [string, string, number, string, string, string][] = block === "work" ? [
    ["", "В обработке", base.length, "", sumOf(base), "все сделки блока"], tl("kp_late", "Приём КП просрочен", "bad"), tl("kp3", "Приём КП ≤ 3 дн.", "warn"),
    tl("visa", "На утверждении и визах"), tl("rework", "На доработке", "warn"), tl("kp_sent", "КП у клиента", "ok"),
    ...(base.some((d) => d.kind === "parts") ? [tl("stand", "Машина стоит", "bad")] : [])]
    : block === "won" ? [
    ["", "Сделок", base.length, "", sumOf(base), `машин / позиций: ${base.reduce((s_, d) => s_ + (d.machines || 0), 0)}`], tl("contract", "Заключение контракта"),
    tl("execution", "Исполнение"), tl("exec_late", "Этапы с просрочкой", "bad"), tl("deliv_late", "Поставка просрочена", "bad"), ...(fin ? [tl("pay_late", "Оплаты просрочены", "bad")] : [])]
    : [["", "Сделок", base.length, "", sumOf(base), ""]];
  const cols = useColumns(block, fin, can(me, "cost"));
  const applyView = (v: View) => {
    if (v.id === viewId) { setViewId(""); setTile(""); setDay(""); return; }
    setViewId(v.id); save("gsho.dealsBlock", v.block);
    const n = new URLSearchParams(sp); n.set("block", v.block); setSp(n);
    setF({ ...EMPTY_F, type: f.type, ...(v.f || {}) }); setTile(v.tile || ""); setDay("");
    if (v.sort) { setSort(v.sort); save("gsho.dealsSort2", v.sort); }
  };
  const saveView = async () => {
    const title = (await askPrompt("Название вида (текущие блок, отборы и порядок):", ""))?.trim();
    if (!title) return;
    const v: View = { id: `own-${Date.now()}`, title, block, f: { ...f, type: f.type }, sort, tile, own: true };
    const next = [...views, v]; setViews(next); save("gsho.dealsViews", next); setViewId(v.id);
  };
  const dropView = (id: string) => { const next = views.filter((v) => v.id !== id); setViews(next); save("gsho.dealsViews", next); if (viewId === id) setViewId(""); };
  useTableLabels(tblRef, true);
  const nFilters = [f.q.trim(), f.manager, f.client, f.priority, f.flag, tile, day].filter(Boolean).length + f.statuses.length;
  const SORTS: [SortKey, string][] = [["date", "по дате заявки"], ["task", "по сроку моих задач"], ["prio_task", "по приоритету и сроку"], ["kp_due", "по сроку КП"], ["number", "по номеру"],
    ["client", "по клиенту"], ["status", "по статусу"], ["priority", "по приоритету"], ["manager", "по менеджеру"], ["next", "по ближайшему этапу"], ["progress", "по исполнению"],
    ["machines", "по количеству"], ...(fin ? [["price", "по сумме"] as [SortKey, string]] : []),
    ["stage_days", "по дням на этапе"], ["decision", "по сроку решения клиента"], ["delivery", "по сроку поставки"]];
  const chips: [string, () => void][] = [
    ...(f.q.trim() ? [[`«${f.q.trim()}»`, () => setF({ ...f, q: "" })] as [string, () => void]] : []),
    ...(f.manager ? [[`менеджер: ${mgrs.find(([id]) => id === f.manager)?.[1] || "выбран"}`, () => setF({ ...f, manager: "" })] as [string, () => void]] : []),
    ...(f.client ? [[`клиент: ${cls.find(([id]) => id === f.client)?.[1] || "выбран"}`, () => setF({ ...f, client: "" })] as [string, () => void]] : []),
    ...(f.priority ? [[`приоритет: ${{ "3": "срочный", "2": "высокий", "1": "обычный", "0": "низкий" }[f.priority] || f.priority}`, () => setF({ ...f, priority: "" })] as [string, () => void]] : []),
    ...(f.flag ? [[f.flag === "mine" ? "мои" : "с просрочкой", () => setF({ ...f, flag: "" })] as [string, () => void]] : []),
    ...(tile ? [[`показатель: ${kpis.find(([k]) => k === tile)?.[1] || ({ kp7: "приём КП на неделе" } as Record<string, string>)[tile] || tile}`, () => setTile("")] as [string, () => void]] : []),
    ...(day ? [[day === "late" ? "сроки: просрочено" : `сроки: ${day.slice(8, 10)}.${day.slice(5, 7)}`, () => setDay("")] as [string, () => void]] : []),
    ...f.statuses.map((st) => [chipTitle(st), () => setF({ ...f, statuses: f.statuses.filter((x) => x !== st) })] as [string, () => void])];
  const th = (c: (typeof COLUMNS)[number]) => (
    <th key={c.key} className={c.cls} onClick={c.sort ? () => toggleSort(c.sort!) : undefined} title={c.hint || (c.sort ? "сортировать по столбцу" : undefined)}
      aria-sort={c.sort && sort.key === c.sort ? (sort.dir === 1 ? "ascending" : "descending") : undefined}>
      {c.title}{c.sort && <span className={"dl-sort-mark" + (sort.key === c.sort ? " on" : "")}>{sort.key === c.sort ? (sort.dir === 1 ? "▲" : "▼") : "↕"}</span>}</th>);
  useEffect(() => { api.get<typeof clients>("/api/refs/clients").then(setClients); api.get<typeof mtypes>("/api/refs/machine-types").then(setMtypes).catch(() => setMtypes([])); }, []);

  const [docs, setDocs] = useState<{ file: File; category: string }[]>([]);   // файлы от клиента — хранятся в сделке
  // D-239: ИИ читает ТЗ клиента и предлагает тип техники, количество, объект, регион, срок КП — заполняются только пустые поля
  const [pre, setPre] = useState<{ busy: boolean; msg: string; filled: string[]; summary: string }>({ busy: false, msg: "", filled: [], summary: "" });
  const SPEC = /\.(pdf|docx?|xlsx|xls|csv|jpe?g|png|tiff?)$/i;
  const recognize = async (file: File) => {
    setPre({ busy: true, msg: "", filled: [], summary: "" });
    try {
      const r = await api.upload<{ machine_type: string; machine_type_text: string; qty: number | null; site: string; region: string; kp_due: string; summary: string; recognized_pages: number }>("/api/deal-spec/prefill", file, {});
      const filled: string[] = [];
      const mt = r.machine_type ? matchType(mtypes, r.machine_type) : undefined;   // D-313: только вид из классификатора
      if (mt && !eq.type) { setEq((s) => ({ ...s, type: mt.name })); filled.push("тип техники"); }
      if (r.qty && (eq.qty === "1" || !eq.qty) && r.qty !== 1) { setEq((s) => ({ ...s, qty: String(r.qty) })); filled.push("количество"); }
      const patch: Record<string, string> = {};
      if (r.site && !form.site) { patch.site = r.site; filled.push("объект"); }
      if (r.region && !form.region) { patch.region = r.region; filled.push("регион"); }
      if (r.kp_due && !form.kp_due) { patch.kp_due = r.kp_due; filled.push("срок КП"); }
      if (Object.keys(patch).length) setForm((s) => ({ ...s, ...patch }));
      const miss = !r.machine_type && r.machine_type_text ? ` Тип «${r.machine_type_text}» нет в каталоге: выберите тип или предложите новый.` : "";
      setPre({ busy: false, filled, summary: r.summary, msg: (filled.length ? `ИИ заполнил: ${filled.join(", ")}${r.recognized_pages ? ` (скан, ${r.recognized_pages} стр.)` : ""} — проверьте.` : "ИИ не нашёл в файле новых данных для заявки.") + miss });
    } catch (e) { setPre({ busy: false, filled: [], summary: "", msg: `ИИ: ${(e as Error).message}` }); }
  };
  const addDocs = (list: File[]) => {
    const add = list.map((file) => ({ file, category: /догов|contract/i.test(file.name) ? "contract_form" : /тендер|tender|документац/i.test(file.name) ? "tender" : /тз|техническ|spec/i.test(file.name) ? "client_spec" : "client_other" }));
    setDocs([...docs, ...add]);
    const first = add.find((x) => x.category === "client_spec") || (docs.length === 0 && add.length === 1 && add[0].category !== "contract_form" ? add[0] : undefined);
    if (first && SPEC.test(first.file.name) && !/\.doc$/i.test(first.file.name) && newKind === "gsho") void recognize(first.file);
  };
  const [newType, setNewType] = useState(false);
  const aiMark = (k: string) => (pre.filled.includes(k) ? " office-ai-filled" : "");
  const machine = matchType(mtypes, eq.type);   // D-355: сделка ГШО — только с типом каталога (или с типом, который ждёт решения ЗГД)
  const [creating, setCreating] = useState(false);
  async function create() {
    if (!machine || creating) return;
    setCreating(true); setErr("");
    try {
      const d = await api.post<Deal & { warning?: string }>("/api/deals", { ...form, machine_type_id: machine.id, manager_id: managerId || undefined, kp_due: form.kp_due || null, kp_due_time: form.kp_due ? form.kp_due_time : "", target_hours: form.target_hours ? Number(form.target_hours) : null });
      if (d.warning) void askAlert(d.warning);
      for (const x of docs) await api.upload(`/api/deals/${d.id}/documents`, x.file, { category: x.category, comment: "загружено при заведении сделки" });
      const hasSpec = docs.some((x) => x.category === "client_spec" || x.category === "tender") && pre.msg && !pre.msg.startsWith("ИИ:");   // ИИ подключён и ТЗ есть
      nav(`/deals/${d.id}?tab=positions&newpos=1&type=${encodeURIComponent(machine.name)}&qty=${Number(eq.qty) || 1}${hasSpec ? "&aitz=1" : ""}`);
    } catch (e) { setErr((e as Error).message); } finally { setCreating(false); }
  }

  if (isManager && sp.has("inbox")) return <TenderInbox me={me} clients={clients} managers={managers} types={mtypes} boss={canAssign} />;
  return (
    <>
      <Crumbs items={[{ label: "Рабочее место", to: "/" }, { label: "Сделки" }]} />
      <div className="page-head">
        <h1>Сделки</h1>
        {canAssign && can(me,"tech_params") && <button className="btn secondary" onClick={()=>nav("/technical-control")}>Контроль техники</button>}
        <div className="tabs" style={{ margin: 0 }}>
          {([["work", "В обработке", counts.work], ["won", "Выигранные и исполнение", counts.won], ["lost", "Проигранные и отменённые", counts.lost], ["archive", "Архив", null]] as const).map(([k, t, n]) => (
            <button key={k} className={block === k ? "active" : ""} onClick={() => setBlock(k)}>{t}{n != null && <span className="badge" style={{ marginLeft: 6 }}>{n}</span>}</button>))}
        </div>
        <div className="push row" style={{ gap: 8 }}>
          {f.type === "parts" ? (partsCreator && <button className="btn add" onClick={() => { setNewKind("parts"); setShowNew(!(showNew && newKind === "parts")); }}>Новая заявка на запчасти</button>)
            : f.type === "gsho" ? (isManager && <button className="btn add primary" onClick={() => { setNewKind("gsho"); setShowNew(!(showNew && newKind === "gsho")); }}>Новая сделка ГШО</button>)
            : (isManager || partsCreator) && <button className="btn add" onClick={() => setShowNew(!showNew)}>Новая сделка</button>}
        </div>
      </div>
      <div className="deals-layout">
      {partsReader && <nav className="deals-kinds" aria-label="Вид сделок">
        {isManager && <button className="deals-kind" onClick={() => setSp({inbox:"tenders"})}>
          <span className="deals-kind-title">Торговые площадки</span><span className="deals-kind-sub">Входящие запросы</span></button>}
        {([["gsho", "ГШО", "оборудование", typeCounts.gsho], ["parts", "Запасные части", "заявки клиентов", typeCounts.parts]] as const).map(([k, t, sub, n]) => (
          <button key={k} className={"deals-kind" + (f.type === k ? " active" : "")} onClick={() => { setF({ ...f, type: k, statuses: [] }); setNewKind(k); }}>
            <span className="deals-kind-title">{t}</span><span className="deals-kind-sub">{sub}</span><span className="deals-kind-count">{n}</span></button>))}
        <button className={"deals-kind small" + (f.type === "" ? " active" : "")} onClick={() => setF({ ...f, type: "", statuses: [] })}>все сделки вместе</button>
      </nav>}
      <div className="deals-main">
      {showNew && (isManager || partsCreator) && !f.type && (
        <div className="row" style={{ gap: 8, marginBottom: 8 }}>
          <span className="muted" style={{ fontSize: 13 }}>Тип сделки:</span>
          <div className="tabs" style={{ margin: 0 }}>
            {isManager && <button className={newKind === "gsho" ? "active" : ""} onClick={() => setNewKind("gsho")}>Оборудование ГШО</button>}
            {partsCreator && <button className={newKind === "parts" ? "active" : ""} onClick={() => setNewKind("parts")}>Запасные части</button>}
          </div>
        </div>)}
      {showNew && newKind === "parts" && partsMeta && (
        <PartsCreateForm meta={partsMeta} clients={clients} onCreated={(r) => nav(`/deals/parts/${r.id}`)} onCancel={() => setShowNew(false)} />)}
      {showNew && newKind === "gsho" && isManager && (
        <div className="card">
          <div className="nd-files">
            <b>Файлы от клиента</b> <span className="muted">(начните с них: ИИ прочитает ТЗ и заполнит поля заявки ниже; если есть: тендерная документация, типовая форма договора, ТЗ — сохраняются в сделке; тендер и форму договора проверит юрист)</span>
            <div className="row" style={{ marginTop: 4 }}><input type="file" multiple onChange={(e) => { addDocs(Array.from(e.target.files || []) as File[]); e.target.value = ""; }} />
              {pre.busy ? <span className="muted">ИИ читает файл…</span> : pre.msg && <span className="muted">{pre.msg}</span>}</div>
            {pre.summary && <div className="muted">Что нужно клиенту (по файлу): {pre.summary}</div>}
            {docs.map((x, i) => (
              <div key={i} className="row" style={{ marginTop: 4 }}>
                <span>{x.file.name}</span>
                <select value={x.category} onChange={(e) => setDocs(docs.map((y, j) => (j === i ? { ...y, category: e.target.value } : y)))}>
                  <option value="tender">Тендерная документация</option><option value="contract_form">Типовая форма договора клиента</option>
                  <option value="client_spec">Техническое задание клиента</option><option value="client_other">Прочие файлы клиента</option>
                </select>
                {SPEC.test(x.file.name) && x.category !== "contract_form" && <button type="button" className="btn ghost" disabled={pre.busy} onClick={() => recognize(x.file)}>Распознать (ИИ)</button>}
                <button className="btn ghost" style={{ padding: "0 6px" }} onClick={() => setDocs(docs.filter((_, j) => j !== i))}>×</button>
              </div>))}
          </div>
          <div className="grid cols-3">
            <label className="f">Клиент
              <select value={form.client_id} onChange={(e) => setForm({ ...form, client_id: e.target.value })}>
                <option value="">—</option>
                {clients.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            </label>
            {canAssign && (
              <label className="f">Ответственный менеджер
                <select value={managerId} onChange={(e) => setManagerId(e.target.value)}>
                  <option value="">я ({me.display_name})</option>
                  {managers.map((m) => <option key={m.id} value={m.id}>{m.display_name}</option>)}
                </select></label>)}
            <label className="f">Контактное лицо<input value={form.contact} onChange={(e) => setForm({ ...form, contact: e.target.value })} /></label>
            <label className={"f" + aiMark("объект")}>Объект / месторождение<input value={form.site} onChange={(e) => setForm({ ...form, site: e.target.value })} /></label>
            <label className={"f" + aiMark("регион")}>Регион<input value={form.region} onChange={(e) => setForm({ ...form, region: e.target.value })} /></label>
            <label className={"f" + aiMark("срок КП")}>Приём КП до (дата)<input type="date" value={form.kp_due} onChange={(e) => setForm({ ...form, kp_due: e.target.value })} /></label>
            <label className="f">Время окончания приёма, МСК<input type="time" value={form.kp_due_time} disabled={!form.kp_due} onChange={(e) => setForm({ ...form, kp_due_time: e.target.value })} /></label>
            <label className="f">Площадка закупки<input value={form.tender_platform} placeholder="например, B2B-Center" onChange={(e) => setForm({ ...form, tender_platform: e.target.value })} /></label>
            <label className="f">№ закупки<input value={form.tender_number} onChange={(e) => setForm({ ...form, tender_number: e.target.value })} /></label>
            <label className={"f" + aiMark("тип техники")}>Тип техники
              <MachineTypeSelect types={mtypes} value={eq.type} onChange={(n) => setEq({ ...eq, type: n })} placeholder="— выберите (откроется заявка по шаблону вида) —" />
              <button type="button" className="link-btn" onClick={() => setNewType(true)}>Предложить новый тип</button>
            </label>
            <label className={"f" + aiMark("количество")}>Количество, шт.<input type="number" min="1" value={eq.qty} onChange={(e) => setEq({ ...eq, qty: e.target.value })} /></label>
            <label className="f">Приоритет
              <select value={form.priority} onChange={(e) => setForm({ ...form, priority: e.target.value })}>
                <option value="low">низкий</option><option value="normal">обычный</option><option value="high">высокий</option>
              </select>
            </label>
            <label className="f">Сервис до наработки, м·ч
              <div className="row"><input type="checkbox" checked={form.service_flag} onChange={(e) => setForm({ ...form, service_flag: e.target.checked })} />
                <input type="number" value={form.target_hours} placeholder="10000" disabled={!form.service_flag} onChange={(e) => setForm({ ...form, target_hours: e.target.value })} /></div>
            </label>
          </div>
          {newType && <NewMachineType onCancel={() => setNewType(false)} onPick={(n) => { setEq({ ...eq, type: n }); setNewType(false); }}
            onDone={(r) => { setNewType(false); api.get<typeof mtypes>("/api/refs/machine-types").then((t) => { setMtypes(t); setEq((s) => ({ ...s, type: r.name })); }).catch((e) => setErr((e as Error).message)); }} />}
          {err && <div className="alert error">{err}</div>}
          <div className="row" style={{ marginTop: 10 }}><button className="btn" onClick={create} disabled={!form.client_id || !machine || creating}>Создать</button>
            {!machine ? <span className="muted">Выберите тип техники из каталога или предложите новый</span> : machine.status === "pending" && <span className="muted">Тип ждёт решения ЗГД: сделку можно завести, отправить на расчёт — после утверждения</span>}</div>
        </div>
      )}
      <div className="card" style={{ padding: "10px 12px" }}>
        <div className="row" style={{ flexWrap: "wrap", gap: 8 }}>
          <input placeholder="🔍 номер, клиент, объект, оборудование, контракт…" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} style={{ flex: "1 1 260px", minWidth: 0 }} />
          {<button type="button" className="btn ghost dl-ftoggle" aria-expanded={fOpen} onClick={() => setFOpen(!fOpen)}>Фильтры{nFilters ? ` · ${nFilters}` : ""} {fOpen ? "▴" : "▾"}</button>}
          {<div className={"dl-fsel" + (fOpen ? " open" : "")}>
          <select aria-label="Менеджер" value={f.manager} onChange={(e) => setF({ ...f, manager: e.target.value })}><option value="">все менеджеры</option>{mgrs.map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select>
          <select aria-label="Клиент" className="dl-client" value={f.client} onChange={(e) => setF({ ...f, client: e.target.value })}><option value="">все клиенты</option>{cls.map(([id, n]) => <option key={id} value={id}>{n}</option>)}</select>
          <select aria-label="Приоритет" value={f.priority} onChange={(e) => setF({ ...f, priority: e.target.value })}><option value="">любой приоритет</option>
            <option value="3">срочный</option><option value="2">высокий</option><option value="1">обычный</option><option value="0">низкий</option></select>
          {SORTS.length > 0 && <select className="dl-sort" aria-label="Порядок" value={`${sort.key}:${sort.dir}`} onChange={(e) => { const [k, d] = e.target.value.split(":"); const n = { key: k as SortKey, dir: Number(d) as 1 | -1 }; setSort(n); save("gsho.dealsSort2", n); }}>
            {SORTS.flatMap(([k, t]) => [<option key={k + "1"} value={`${k}:1`}>{t} ↑</option>, <option key={k + "-1"} value={`${k}:-1`}>{t} ↓</option>])}</select>}
          </div>}
          <div className="tabs" style={{ margin: 0 }}>
            <button className={f.flag === "" ? "active" : ""} onClick={() => setF({ ...f, flag: "" })}>все</button>
            <button className={f.flag === "mine" ? "active" : ""} onClick={() => setF({ ...f, flag: "mine" })}>мои</button>
            <button className={f.flag === "overdue" ? "active" : ""} onClick={() => setF({ ...f, flag: "overdue" })}>с просрочкой</button></div>
          {(anyFilter || tile || day) && <button className="btn ghost" onClick={() => { setF({ ...EMPTY_F, type: f.type }); setTile(""); setDay(""); setViewId(""); }}>сбросить фильтры</button>}
        </div>
        {(chips.length > 0 || loaded) && <div className="dl-active" aria-live="polite">
          <span>Найдено: <b>{loaded ? sorted.length : "…"}</b></span>
          {chips.map(([t, off]) => <button key={t} type="button" className="dl-chip" onClick={off} aria-label={`Убрать отбор ${t}`}>{t} <span aria-hidden>×</span></button>)}
          {chips.length > 1 && <button type="button" className="dl-chip-all" onClick={() => { setF({ ...EMPTY_F, type: f.type }); setTile(""); setDay(""); setViewId(""); }}>сбросить все</button>}
        </div>}
        {statusChips.length > 1 && <div className={"row" + (" dl-stages" + (fOpen ? " open" : ""))} style={{ flexWrap: "wrap", gap: 6, marginTop: 8 }}>
          <span className="muted" style={{ fontSize: 12 }}>Этап:</span>
          {statusChips.map(([st, n]) => { const on = f.statuses.includes(st); const [bg, fg] = chipTone(st);
            return <button key={st} onClick={() => setF({ ...f, statuses: on ? f.statuses.filter((x) => x !== st) : [...f.statuses, st] })}
              style={{ border: `1px solid ${on ? fg : "transparent"}`, background: bg, color: fg, borderRadius: 14, padding: "3px 10px", cursor: "pointer", fontSize: 12, fontWeight: on ? 700 : 500 }}>
              {chipTitle(st)} · {n}</button>; })}
        </div>}
        <div className="dl-kpis">
          {kpis.map(([k, t, n, c, sum, hint]) => (
            <button key={t} type="button" className={"dl-kpi" + (c && n > 0 ? " " + c : "") + (tile === k && k ? " on" : "")} aria-pressed={!!k && tile === k} disabled={!k && !tile}
              title={hint || (k ? "показать только эти сделки" : undefined)} onClick={() => setTile(k && tile !== k ? k : "")}>
              <span className="dl-kpi-n">{n}</span><span className="dl-kpi-t">{t}</span>{sum && <span className="dl-kpi-s">{sum}</span>}</button>))}
        </div>
        {block !== "lost" && block !== "archive" && <Timeline rows={base} day={day} setDay={setDay} />}
      </div>
      <div className="dl-order">
        <div className="dl-views" role="group" aria-label="Виды">
          {[...PRESETS.filter((v) => v.block === block || (block === "work" && v.block === "work")), ...views].map((v) => (
            <span key={v.id} className={"dl-view" + (viewId === v.id ? " on" : "")}>
              <button type="button" aria-pressed={viewId === v.id} onClick={() => applyView(v)}>{v.title}</button>
              {v.own && <button type="button" className="dl-view-x" aria-label={`Удалить вид ${v.title}`} onClick={() => dropView(v.id)}>×</button>}</span>))}
          <button type="button" className="btn ghost dl-view-add" onClick={saveView}>+ сохранить вид</button>
        </div>
        <div className="dl-tools">
          <div className="seg" role="group" aria-label="Плотность">
            <button type="button" className={dense ? "on" : ""} aria-pressed={dense} onClick={() => { setDense(true); save("gsho.dealsDense", true); }}>компактно</button>
            <button type="button" className={!dense ? "on" : ""} aria-pressed={!dense} onClick={() => { setDense(false); save("gsho.dealsDense", false); }}>просторно</button>
          </div>
          <ColumnPicker avail={cols.avail} on={cols.on} set={cols.set} reset={cols.reset} />
        </div>
      </div>
      {!loaded && block !== "archive" ? <Loading card /> :
      <div className="card dl-wrap">
        <div className="dl-scroll">
        <table ref={tblRef} className={"dl-table dl-v2" + (dense ? " dense" : "")}>
          <thead><tr>{cols.shown.map(th)}</tr></thead>
          <tbody>
            {grouped(sorted).slice(0, lim).map((d) => {
              const late = kpOverdue(d) || (d.exec?.overdue || 0) > 0;
              const fresh = d.kind === "gsho" && changedSince(d.updated_at, since);
              return <tr key={d.id} className={[fresh && "dl-fresh", late && "dl-row-late", d.parent_number && "dl-row-dup"].filter(Boolean).join(" ") || undefined}
                title={fresh ? "изменилась с вашего прошлого визита" : undefined}>
                {cols.shown.map((c) => <td key={c.key} className={c.cls}>{c.cell(d)}</td>)}</tr>;
            })}
            {sorted.length === 0 && <tr><td colSpan={cols.shown.length} className="muted dl-empty">{inBlock.length ? "Нет сделок по выбранным фильтрам" : block === "archive" ? "В архиве сделок нет" : f.type === "parts" ? "Заявок на запчасти нет — нажмите «Новая заявка на запчасти»" : "Сделок нет"}</td></tr>}
          </tbody>
        </table>
        </div>
        {sorted.length > lim && <div className="dl-more"><span className="muted">Показано {lim} из {sorted.length}</span>
          <button type="button" className="btn ghost" onClick={() => setLim(lim + 50)}>Показать ещё {Math.min(50, sorted.length - lim)}</button>
          <button type="button" className="btn ghost" onClick={() => setLim(sorted.length)}>Показать все</button></div>}
      </div>}
      {me.roles.some((r) => r.code === "manager") && !me.roles.some((r) => ["cd", "fd", "gd"].includes(r.code)) && <ColleaguesDeals />}
      </div>
      </div>
    </>
  );
}
