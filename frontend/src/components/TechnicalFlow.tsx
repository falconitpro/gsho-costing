import { useEffect, useRef, useState } from "react";
import { api, ApiError, getDevUser } from "../api";
import { askConfirm } from "./Dialogs";
import TechRelease from "./TechRelease";
import FactoryFormControl from "./FactoryFormControl";
import CalculationBridge,{WorkingBatch} from "./CalculationBridge";
import TechAiActions from "./TechAiActions";
import TechnicalPilot from "./TechnicalPilot";
import DealQuestions, { type Question } from "./DealQuestions";
import QuestionDrafts from "./QuestionDrafts";
import TechnicalGuide from "./TechnicalGuide";
import ProfileFields from "./ProfileFields";
import DispatchLog, {type DispatchEntry} from "./DispatchLog";
import CardAssembly, { Changes, type RecordOfChanges } from "./CardAssembly";
import FactoryMatrix from "./FactoryMatrix";
import SpecAi from "./SpecAi";
import FactoryAi from "./FactoryAi";
import FactoryRequestPreview from "./FactoryRequestPreview";
import RequirementQueue from "./RequirementQueue";
import BriefReview from "./BriefReview";
import SourceReview, { type SourceRow } from "./SourceReview";
import TechQuality, { type Finding } from "./TechQuality";
import EngineeringReview, { type Analysis } from "./EngineeringReview";
import EngineeringHandbook from "./EngineeringHandbook";
import FreeAnswer from "./FreeAnswer";
import Knowledge from "./Knowledge";
import SharedRequirements from "./SharedRequirements";
import Obligations, { type Register, type Obligation } from "./Obligations";
import { useUnsaved } from "../unsaved";
import "./technical.css";
import {useGrid} from "./TechGrid";
import TechWorkspace from "./TechWorkspace";

type Card = { maker: string; site: string; country: string; brand: string };
type Answer = { value: string; file: string; confirmed: boolean; evidence: string; confirmation?: string; checked_via?:string;call?:string;contact?:string };
export type GridRow = Row;
type Row = {
  normalized_value?: string;
  nearby?: {key:string;note:string}[];
  linked_draft?: {value:string;file:string;fromKey:string};
  release_ready?: boolean;
  passport?: string;
  dependency_review?: {key:string;previous:{kind:string;by?:string;final?:string}};
  worklist?: string;
  follow_call?:{call:string;contact:string};
  document?:string; bulk_reason?:string; concise?:string;
  insight?:{kind:string;title:string;text:string;proposal?:string;question:string};
  proposal_draft?: {value:string;by:string};
  batch_match?: boolean;
  axes?: {
    factory: {status: "draft" | "confirmed" | "missing" | "denied"};
    compliance: {result: string; preliminary: boolean; reason: string};
    resolution: {kind: string; authority?: string | null};
  };
  fast?: boolean;
  designation?: string;
  missingParts?: string;
  preliminary?: {result:string; reason:string; variants?:{battery:string;value:string;result:string}[]};
  previous?: {value?:string; file?:string};
  question?: Question;
  quality?: Finding[];
  clientCheck?: string;
  derived?: string;
  translation?: unknown;
  warning?: string;
  cross?: string;
  critical?: boolean;
  obligation?: Obligation;
  parts?: string[];
  key: string;
  name: string;
  unit: string;
  section: string;
  requirement: string;
  hint: string;
  manual_by?: string;
  hint_origin?: string;
  internal: boolean;
  blocked: boolean;
  original: string;
  source?: {
    file?: string;
    quote?: string;
    page?: number;
    sheet?: string;
    position?: string;
    revision?: number;
  };
  state: string;
  label: string;
  answer?: Answer;
  decision?: { option?: string; final?: string; kind: string; by: string; note: string; client_method?:string; materiality?:string; deviation?:boolean };
  offer: boolean;
  contract: boolean;
};
type NextTask = { code: string; title: string; owner: string; reason: string; keys: string[] };
type Snapshot = {
  composites?: Item[];
  site_base?: Partial<Card>;
  supplemental?: Item[];
  assembly?: RecordOfChanges;
  engineering?: Analysis;
  tasks?: NextTask[];
  untranslated?: number;
  rows: Row[];
  profile: string;
  recipient: string;
  recipient_name: string;
  manufacturer: string;
  candidate: Partial<Card>;
  edition: number;
  round: number;
};
export type Position = {
  dispatch?: DispatchEntry|null;
  canFinish?:boolean;
  preliminary?: SourceRow[] | null;
  intake?: { profile: string; count: number; warnings: { name: string; value: string; reason: string }[];
    draft?:{source:number;hints:number;prefilled?:number;prefillOrigin?:string;makerChoice?:{factory_id:string;factory:string;trademark:string}|null;parameters:number;external:number;priorAnswers:number;priorDecisions:number;
      conditions?:{label:string;question:string;values:string[]}[];
      excluded:{name:string;reason:string}[];fields:{name:string;section:string;unit:string;requirement:string}[]} };
  id: string;
  model: string;
  qty: number;
  revision: number;
  impact?: [string,string|number,string|number,string][];
  options: Record<string, { name: string; value: string; parameter: string; stamp:string; impact?: {
    qty:number; perUnit:boolean; purchase:string; currency:string; install:string; lead:number; days:number;
    installer:string; supplier:string;
  } }>;
  factory: string;
  align?: boolean;
  stale: boolean;
  data: Snapshot | null;
};
export type Overview = {
  calculation?: boolean;
  aliases?:string[][];
  restriction?: string;
  register: Register;
  editable: boolean;
  director: boolean;
  gd: boolean;
  positions: Position[];
  factories: { id: string; name: string }[];
  profiles: Record<string, string>;
  documents: Record<string, string>;
};
type Version = { revision: number; author: string; action: string; at: string };
export type Item = {
  image?: string;
  checks?: string[];
  relatedKey?: string;
  relatedNote?: string;
  component?: string;
  supplemental?: boolean;
  inferred?: boolean;
  original?: string;
  note?: string;
  chineseOnly?: boolean;
  sameNumber?: boolean;
  comparison?: string;
  clarification?: string;
  previous?: string;
  confidence?: "high" | "medium" | "low";
  explanation?: string;
  lines?: Item[];
  route?: string;
  suggestions?: { key: string; reason: string; measurement?: string }[];
  fromScan?: boolean;
  topic?: string;
  measurement?: string;
  remember?: boolean;
  key?: string;
  value: string;
  name?: string;
  unit?: string;
  quote?: string;
  file?: string;
  internal?: boolean;
  method?: string;
  chosen?: boolean;
  skip?: boolean;
};
export type Preview = {
  follow?: boolean;
  token: string;
  summary?: {total:number; blank:number; retained:number; same:number; added:number; changed:number};
  changes: { key: string; name: string; previous: string; answer: Answer; state: string; prior:string }[];
};
type Incoming = {id:string;name:string;url:string;comment:string;at:string};
type IdCheck = {declared:string[];expected:string;warning:string};
export type DraftBuffer = {
  sources?: File[];
  identity?: IdCheck;
  target?: string;
  answerFile?: File;
  follow?: boolean;
  preview?: Preview;
  items: Item[];
  scans: Item[];
  report: string;
  text: string;
  files: File[];
};
export type Passport = {
  compatible?: boolean;
  brand?: string;
  conflicts?: string[];
  safe: string[];
  matches: number;
  differences: number;
  number: string;
  origin: string;
  model: string;
  same: boolean;
  date: string;
  values: Record<
    string,
    { compare: string; value: string; file: string; prior: string; decision: string; eligible: boolean }
  >;
};
type Metrics={cost:number;margin:number|null;days:number;profit:number|null};
type Scenario={name:string;before:Metrics;after:Metrics};
function OptionImpact({item,url}:{item: Position["options"][string];url:string}) {
  const [results,set]=useState<Scenario[]>([]);
  const [busy,wait]=useState(false);
  const [error,fail]=useState("");
  const fmt=(v:number|null)=>v===null?"цена не задана":v.toLocaleString("ru-RU",{maximumFractionDigits:3});
  const x=item.impact;
  if (!x) return null;
  return <div className="bhdeltas"><b>{item.name} · {x.qty} шт. на партию</b>
    <p>{x.perUnit?"На каждую машину":"На всю позицию"} · закупка {Number(x.purchase).toLocaleString("ru-RU")} {x.currency} · монтаж {Number(x.install).toLocaleString("ru-RU")} RUB</p>
    <small>{x.supplier} · поставка {x.lead} дн. · {x.installer} · монтаж {x.days} дн.</small>
    <button disabled={busy} onClick={async()=>{
      wait(true);fail("");set([]);
      try{set(await api.get<Scenario[]>(url+"?stamp="+encodeURIComponent(item.stamp)));}
      catch(e){fail(errorText(e));}finally{wait(false);}
    }}>{busy?"Сравниваем…":"Рассчитать влияние на маржу и срок"}</button>
    {error && <p role="alert">{error}</p>}
    {results.map((v,i)=><section key={i}>
      <b>{v.name} · без опции → с опцией</b>
      {(["cost","profit","margin","days"] as const).map((key,j)=>{
        const a=v.before[key],b=v.after[key];
        return <p key={key}>{["Себестоимость, RUB","Прибыль, RUB","Маржа, %","Поставка, дней"][j]}: {fmt(a)} → {fmt(b)}
          {a!==null && b!==null && <> (Δ {fmt(b-a)}{key==="margin"?" п. п.":""})</>}</p>;
      })}
      <small>Базовый сценарий по текущим данным. Не меняет расчёт, цену или согласования.</small>
    </section>)}
  </div>;
}

function ImpactSummary({list,base}:{list:Position[];base:string}) {
  const items=list.filter(p=>!p.stale).flatMap(p=>{
    const links=new Set(p.data?.rows.filter(r=>r.offer && r.decision?.kind==="local").map(r=>r.decision?.option));
    return Object.entries(p.options).filter(([id,item])=>links.has(id) && item.impact)
      .map(([id,item])=><section key={p.id+id+item.stamp}><strong>{p.model} × {p.qty}</strong><OptionImpact item={item} url={base+"/"+p.id+"/option-impact/"+id}/></section>);
  });
  return !items.length ? null : <details className="bhdeltas">
    <summary>Дооснащение · утверждённые опции: {items.length}</summary>
    <p>Прямые затраты без выезда. Курсы, налоги, маржу и итоговый срок проверьте в расчёте сделки.</p>
    {items}
  </details>;
}
const phases = [
  "Сверка",
  "Требования",
  "Запрос заводу",
  "Ответ завода",
  "Паспорта",
  "История",
  "Сравнение заводов",
  "Выпуск документов",
];
const actions: Record<string, string> = {
  translate_review: "Техническая проверка перевода",
  language: "Перевод опросника",
  preflight: "Проверка ТЗ",
  align: "Сверка с расчётом",
  invite: "Добавлен завод",
  primary: "Основной завод",
  reserve: "Резервный завод",
  critical: "Критичность",
  setup: "Новая карта",
  tracking: "Контроль обязательств",
  split: "Разделение условия",
  requirements: "Редакция ТЗ",
  draft: "Черновик ответа",
  manual_hint: "Данные Берг-Хаус для проверки заводом",
  verify_accept: "Сверено и принято",
  decision: "Решение",
  undo_decision: "Отмена решения",
  answer: "Ответ Excel",
  site: "Площадка",
  passport: "Данные паспорта",
  site_questions: "Дополнение по условиям объекта",
  confirm: "Сверка с оригиналом",
};
const empty: Card = { maker: "", site: "", country: "", brand: "" };
const titles: Card = {
  maker: "Изготовитель",
  site: "Производственная площадка",
  country: "Страна производства",
  brand: "Торговая марка",
};
const errorText = (e: unknown) => (e as Error).message || "Не удалось выполнить операцию";
const complianceName: Record<string,string> = {
  match:"Соответствует", mismatch:"Отклонение", fact:"Значение указано",
  no_requirement:"Нет ограничения", unavailable:"Нет данных для сверки",
  variants:"Выбрать исполнение", unknown:"Проверить",
};
function awaitingOnly(r:Row) {
  return r.state==="verify" && r.axes?.compliance.result==="match" &&
    r.answer?.confirmation!=="Нет / 否" && !r.decision && !r.critical && !r.derived &&
    !r.proposal_draft && !r.cross && !r.clientCheck && !r.warning && !r.missingParts &&
    !r.key.startsWith("id.") && r.key!=="common.model" &&
    !r.quality?.some(x=>x.field!=="hint");
}
const stateName: Record<string, string> = {
  fact: "Факт без ограничения",
  diff: "Отклонение",
  match: "Совпало",
  missing: "Нет ответа",
  verify: "Ответы на сверке",
  review: "Проверить",
  internal: "Внутри БХ",
  blocked: "Конфликт профиля",
};

export default function TechnicalFlow({ id, number, reloadDeal, openPosition }: { id: string; number:string; reloadDeal:()=>Promise<void>;openPosition:(id:string)=>void }) {
  const [modern,setModern]=useState(()=>{
    try{return new URLSearchParams(window.location.search).get("register")!=="mine"&&localStorage.getItem("tech.preferWorkspace")==="1"}catch{return false}
  });
  const switchView=(value:boolean)=>{
    setModern(value);
    try{localStorage.setItem("tech.preferWorkspace",value?"1":"0")}catch{/* выбор только до закрытия */}
  };
  const base = "/api/deals/" + id + "/technical";
  const [desk, set] = useState<Overview>();
  const [focus, pick] = useState(()=>new URLSearchParams(window.location.search).get("machine") || "");
  const [tabState, show] = useState(0);
  const tab=tabState===10?0:tabState;
  const [libraryVersion,refreshLibrary]=useState(0);
  const [err, fail] = useState("");
  const [notice, tell] = useState("");
  const [busy, wait] = useState(false);
  const [downloaded, rememberDownload] = useState<Record<string, number>>({});
  const [filter, choose] = useState("");
  const [queue, focusQueue] = useState<NextTask>();
  const [undo, setUndo] = useState<{pid:string; revision:number; key:string; name:string; prior:string}>();
  const [sequential, advance] = useState(true);
  const fromMachine=useRef("");
  const saving = useRef(false);
  const batchDialog = useRef<HTMLDialogElement>(null);
  const questions = useRef<HTMLDivElement>(null);
  const [sourceNo, pointTo] = useState<number>();
  const [page, turn] = useState(0);
  const [followFirst, clarify] = useState(false);
  const [format, formatSet] = useState("xlsx");
  const [search, find] = useState("");
  const [section,setSection]=useState("");
  useEffect(() => {
    turn(0);
  }, [filter, search, tab, focus, queue]);
  const [buffers] = useState(() => new Map<string, DraftBuffer>());
  const [otherDraft, markDraft] = useState(false);
  const [registry, openRegistry] = useState(
    () => new URLSearchParams(window.location.search).get("register") === "mine",
  );
  const [editingRegistry, editing] = useState(false);
  const load = () => api.get<Overview>(base).then(set);
  const grid=useGrid(base,run,load,set,saving,busy,desk);
  const hasDraft=otherDraft||grid.count>0||!!grid.call;
  useUnsaved(hasDraft, "правки технической карты");
  useEffect(() => {
    let alive = true;
    api
      .get<Overview>(base)
      .then((d) => {
        if (alive) {
          const requested=new URLSearchParams(window.location.search).get("machine");
          const selected=d.positions.find(p=>p.id===requested);
          const initial=selected || d.positions.find(p=>p.data&&!p.stale);
          if(modern&&(!initial?.data||initial.stale))setModern(false);
          pick(selected?.id || (modern?initial?.id:"") || "");
          set(d);
        }
      })
      .catch((e) => {
        if (alive) fail(errorText(e));
      });
    return () => {
      alive = false;
    };
  }, [base]);
  async function run(task: () => Promise<unknown>, message = "") {
    if (saving.current) return;
    saving.current = true;
    fail("");
    tell("");
    wait(true);
    try {
      await task();
      tell(message);
    } catch (e) {
      fail(errorText(e));
    } finally {
      saving.current = false;
      wait(false);
    }
  }
  if (!desk) return <p role="status">{err || "Открываем техническую карту…"}</p>;
  const single = desk.positions.length === 1 ? desk.positions[0] : undefined;
  const pos =
    desk.positions.find((p) => p.id === (grid.call?.pid||focus)) ||
    (!registry && tab === 0 && single?.data && !single.stale ? single : undefined);
  const list = pos ? [pos] : desk.positions;
  const rows = list.flatMap((p) => (p.stale ? [] : (p.data?.rows || []).map((r) => ({ p, r }))));
  const external = rows.filter((x) => !x.r.internal);
  const lanes = [["checkLink","Проверить связь"],["ask","Спросить завод"],["resolve","Решить БХ"],["ready","Готово к КП"]] as const;
  const sections=Array.from(new Set(rows.map(({r})=>r.section).filter(Boolean)));
  const currentSection=!queue&&sections.includes(section)?section:"";
  const possible = (r:Row) => r.axes ? r.axes.compliance.preliminary && r.axes.compliance.result==="mismatch" : r.state==="verify" && r.preliminary?.result==="mismatch";
  const variants = (r:Row) => r.preliminary?.result==="variants";
  const waiting = (r:Row) => r.state==="missing" && !!r.requirement;
  const selectedKeys = queue ? new Map(queue.keys.map((k, i) => [k, i])) : null;
  const shown = rows.filter(
    ({ r }) =>
      (!selectedKeys || selectedKeys.has(r.key)) &&
      (!currentSection||r.section===currentSection) &&
      (!filter ||
        r.state === filter ||
        r.worklist === filter ||
        (filter==="possible" && possible(r)) ||
        (filter==="variants" && variants(r)) ||
        (filter==="waiting" && waiting(r)) ||
        (filter==="attention" && !r.internal && (!r.answer?.confirmed||!r.offer||r.state==="diff"||r.warning||r.cross)) ||
        (filter==="exceptions" && r.axes?.compliance.result==="mismatch") ||
        (filter==="unconfirmed" && !r.internal&&!r.answer?.confirmed) ||
        (filter==="pending" && !r.internal&&!r.decision) ||
        (filter==="later" && !!r.follow_call) ||
        (filter==="openCall" && !r.internal&&!r.blocked&&!r.answer?.confirmed&&!r.follow_call) ||
        (filter==="insight" && !!r.insight) ||
        (!!r.requirement &&
          !r.internal &&
          ((filter === "noRequest" && r.blocked) ||
            (filter === "noOffer" && !r.offer) ||
            (filter === "noContract" && !r.contract)))) &&
      [r.name, r.requirement, r.answer?.value, r.section, r.proposal_draft?.value, r.decision?.final]
        .join(" ")
        .toLowerCase()
        .includes(search.trim().toLowerCase()),
  );
  if (selectedKeys) shown.sort((a, b) => (selectedKeys.get(a.r.key) ?? 0) - (selectedKeys.get(b.r.key) ?? 0));
  const select = (p?: Position, t = 0) => {
    if(grid.call&&(p?.id!==grid.call.pid||t!==0)){fail("Сначала завершите разговор по текущей машине.");return}
    pointTo(undefined);
    focusQueue(undefined);
    clarify(false);
    openRegistry(false);
    pick(p?.id || "");
    show(t);
    choose("");
    setSection("");
    find("");
    fail("");
    tell("");
  };
  const save = (p: Position, body: object) =>
    run(async () => {
      if (
        [...buffers.keys()].some(
          (k) =>
            k.startsWith(p.id + ":") &&
            (k !== p.id + ":" + p.revision + ":" + tab ||
              !["requirements", "draft", "language", "preflight"].includes(
                (body as { action: string }).action,
              )),
        )
      )
        throw new Error("Завершите другой разбор этой машины перед сохранением.");
      const cmd = body as { action: string; keys?: string[]; recipient?:string };
      const editRow = cmd.action === "decision" && !cmd.recipient && cmd.keys?.length === 1
        ? p.data?.rows.find(r => r.key === cmd.keys?.[0]) : undefined;
      await api.post(base + "/" + p.id, { ...body, revision: p.revision });
      setUndo(editRow ? {pid:p.id, revision:p.revision+1, key:editRow.key, name:editRow.name,
        prior:editRow.decision ? editRow.label : "Без решения"} : undefined);
      focusQueue(undefined);
      clarify(false);
      buffers.delete(p.id + ":" + p.revision + ":" + tab);
      markDraft(buffers.size > 0);
      const updated = await api.get<Overview>(base);
      set(updated);
      if (sequential && editRow && queue?.code === "dealQuestion" && editRow.question) {
        const group = editRow.question[0];
        const pending = updated.positions.flatMap(x => x.stale || x.id!==p.id ? [] : (x.data?.rows || [])
          .filter(r => r.question?.[0] === group && !(x.id === p.id && r.key === editRow.key))
          .map(r => ({x, r})));
        const next = pending.find(t => t.x.id === p.id) || pending[0];
        if (next) {
          pick(next.x.id);
          focusQueue({...queue, keys:[next.r.key], title:next.r.name});
          find("");
        }
      }
      show(modern && tab===8 && editRow ? 8 :
        ["setup", "preflight", "language", "translate_review", "site_questions"].includes(
          (body as { action: string }).action,
        )
          ? 2
          : 0,
      );
      choose("");
    }, "Версия сохранена");
  const saved = [...buffers.keys()]
    .map((k) => k.split(":"))
    .find(
      ([pid, v, t]) =>
        desk.positions.some((x) => x.id === pid && String(x.revision) === v) &&
        (pid !== pos?.id || Number(t) !== tab),
    );
  const missing = list.filter((p) => !p.data || p.stale);
  const target = pos || single;
  const unavailable = (i: number) => {
    if(grid.call&&i!==0)return "Сначала завершите разговор.";
    if (editingRegistry) return "Завершите редактирование реестра обязательств.";
    if (i === 0 || i === 1 && (!target || !target.data || target.stale)) return "";
    if (i === 5) return target?.revision ? "" : "История появится после создания первой карты.";
    if ([1, 2, 3, 4].includes(i) && !desk.editable) return desk.restriction || "Доступен только просмотр.";
    if (i !== 2 && target && (!target.data || target.stale))
      return "Откройте «Запрос заводу» и соберите актуальную карту.";
    return "";
  };
  const areas = [
    {name:"Обзор", tabs:[0]}, {name:"Требования", tabs:[1]},
    {name:"Заводы", tabs:[2,3,6,4]}, {name:"Документы", tabs:[7,5]},
  ];
  const active = areas.find(a=>a.tabs.includes(tab)) || areas[0];
  const nav = active.tabs.filter((i) => (i >= 6 ? !!rows.length : !!target || i === 0));
  const reasons = Array.from(new Set(nav.map(unavailable).filter(Boolean)));
  const tasksFor = (p: Position) => {
    const tasks = p.data?.tasks || [];
    if (downloaded[p.id] !== p.revision) return tasks;
    return [
      {
        code: "answer",
        owner: "Менеджер",
        title: "Загрузить ответ",
        reason: "Файл скачан. Отправка и получение письма не подтверждены.",
        keys: [],
      },
      ...tasks.filter((t) => !["request", "follow"].includes(t.code)),
    ];
  };
  const go = (p: Position, t: NextTask) => {
    const target =
      (
        {
          requirements: 1,
          warning: 2,
          translation: 2,
          request: 2,
          follow: 2,
          answer: 3,
          release: 7,
        } as Record<string, number>
      )[t.code] || 0;
    select(p, target);
    clarify(t.code === "follow");
    if (!target && t.keys.length) focusQueue(t);
  };
  const size = 40;
  const start = Math.min(page, Math.max(0, Math.ceil(shown.length / size) - 1)) * size;
  const eligible=shown.filter(x=>x.r.batch_match);
  const checked=eligible.filter(grid.picked);
  const matches=checked.length?checked:eligible;
  const editable=desk.editable&&!otherDraft;
  const batch = list
    .map((p) => ({
      pid: p.id,
      revision: p.revision,
      keys: matches.filter((x) => x.p.id === p.id).map((x) => x.r.key),
    }))
    .filter((g) => g.keys.length);
  if(modern && desk.positions.length){
    const p=target||desk.positions[0];
    const tab=!target&&tabState===0&&desk.positions.length>1?10:tabState;
    const all=desk.positions, live=all.filter(x=>x.data&&!x.stale), lost=all.filter(x=>!x.data||x.stale);
    const source=(x:Position,no?:number)=>{select(x,desk.editable?2:1);pointTo(no)};
    const lock=busy||hasDraft||grid.saving||!!grid.call||editingRegistry;
    const ready=!!p.data&&!p.stale;
    const reload=async()=>{await Promise.all([load(),reloadDeal()])};
    return <TechWorkspace number={number} desk={desk} p={p} tab={tab} grid={grid} base={base} locked={lock}
      discard={otherDraft&&!busy?async()=>{
        if(await askConfirm("Сбросить несохранённый разбор? Сохранённая карта не изменится.",{ok:"Сбросить черновик",danger:false})){
          buffers.delete(p.id+":"+p.revision+":"+tab);
          markDraft(buffers.size>0);
          select(p);
        }
      }:undefined}
      busy={busy} message={err||notice} error={!!err} refresh={()=>run(load)}
      leave={()=>{if(!lock){select(p);switchView(false)}}}
      navigate={(next,t)=>{if(!lock){grid.clear();select(next,t)}}}
      linkDraft={key=>save(p,{action:"linked_draft",keys:[key],terms:true})}
      accept={keys=>run(async()=>{
        await api.post(base+"/batch/accept",[{pid:p.id,revision:p.revision,keys}]);
        grid.clear();await load();
      },"Принято совпадений: "+keys.length)}
      undo={undo?.pid===p.id&&undo.revision===p.revision&&desk.editable&&!lock?
        <details><summary>Отменить решение: {undo.name}</summary>
          <button onClick={()=>save(p,{action:"undo_decision",terms:true,keys:[undo.key]})}>Вернуть «{undo.prior}» в новой версии</button></details>:null}
      decision={r=>p.data&&desk.editable&&!lock&&!r.batch_match&&!awaitingOnly(r)&&!(r.decision?.kind==="accept"&&r.offer)?
        <Decision key={p.revision+r.key} data={p.data} revision={p.revision} row={r} options={p.options}
          director={desk.director} adviceUrl={base+"/"+p.id+"/ai-row"} impactUrl={base+"/"+p.id+"/option-impact/"} save={b=>save(p,b)}/>:null}
      aside={(kind,inspect)=><>
        {kind==="quick"&&ready&&<QuickReview expanded key={p.id+":"+p.revision} position={p} disabled={lock} save={body=>save(p,body)}/>}
        {kind==="ai"&&ready&&desk.editable&&<TechAiActions key={p.id+":"+p.revision} base={base} position={p} run={run} blocked={lock}/>}
        {kind==="handbook"&&<EngineeringHandbook key={libraryVersion} base={base} profiles={desk.profiles} initial={p.data?.profile||p.intake?.profile||""}/>}
        {kind==="guide"&&<TechnicalGuide list={[p]} aliases={desk.aliases||[]} blocked={lock} editable={desk.editable}
          source={source} open={(x,title,keys)=>inspect(title,keys,x)}/>}
        {kind==="fields"&&desk.gd&&<ProfileFields base={base} profiles={desk.profiles} refresh={()=>refreshLibrary(x=>x+1)}/>}
      </>}
      tools={(inspect,notify,part)=><>
        {part==="questions"&&<>
          <DealQuestions desk={desk} blocked={lock} open={(x,key,no)=>key?inspect("Вопрос по сделке",[key],x):source(x,no)}/>
          {desk.editable&&!lock&&<QuestionDrafts base={base} positions={all} download={path=>run(()=>api.download(base+path))}/>}
          <TechnicalGuide list={all} aliases={desk.aliases||[]} blocked={lock} editable={desk.editable}
            source={source} open={(x,title,keys)=>inspect(title,keys,x)}/>
        </>}
        {part==="terms"&&<>
          {desk.editable&&live.length>1&&<SharedRequirements key={live.map(x=>x.id+":"+x.revision).join(",")} positions={live} disabled={lock}
            submit={(body,n)=>run(async()=>{await api.post(base+"/batch/requirements",body);await load()},
              "Перенесено требований: "+n+". Выгрузите новые запросы для изменённых машин.")}/>}
          <Obligations editing={editing} positions={all} catalog={desk.register} editable={desk.editable} blocked={hasDraft}
            download={()=>run(()=>api.download(base+"/register/obligations"))}
            submit={async(body,n,done)=>run(async()=>{await api.post(base+"/batch/tracking",body);done();await load()},"Обновлено обязательств: "+n)}
            inspect={(x,key)=>inspect(x.data?.rows.find(r=>r.key===key)?.name||"",[key],x)}/>
        </>}
        {part==="checks"&&<>
          <TechQuality key={all.map(x=>x.id).join(",")} list={all} all={all} inspect={(x,key)=>inspect("Качество данных",[key],x)}/>
          <EngineeringReview list={live.filter(x=>x.data?.engineering)}
            extend={desk.editable&&!lock?x=>{pick(x.id);return save(x,{action:"site_questions",terms:true})}:undefined}
            open={(x,title,keys)=>inspect(title,keys,x)}/>
          {!!lost.length&&<SourceReview key={lost.map(x=>x.id).join(",")} mixed={!!live.length} positions={lost} desk={desk} blocked={lock}
            prepare={x=>select(x,2)} align={x=>save(x,{action:"align",terms:true})}/>}
          {!all.some(x=>x.data?.rows.some(r=>r.quality?.length))&&!live.some(x=>x.data?.engineering)&&!lost.length&&
            <p>Замечаний нет: данные карт прошли автоматические проверки.</p>}
        </>}
        {part==="release"&&(live.length?<TechRelease key={all.map(x=>x.id+":"+x.revision).join(",")} list={all} pid="" base={base} blocked={hasDraft} run={run}
          calculation={desk.calculation?x=>select(x,9):undefined}
          inspect={(x,name,keys)=>inspect(name,keys,x)}/>:<p>Выпуск станет доступен после сборки первой карты.</p>)}
        {part==="run"&&<>
          {desk.editable&&!!live.length?<TechnicalPilot key={live.map(x=>x.id+":"+x.revision).join()} machines={live} base={base}
            gd={desk.gd} director={desk.director} blocked={lock} inspect={(x,name,keys)=>inspect(name,keys,x)}/>
            :<p>{live.length?desk.restriction||"Доступен только просмотр.":"Разбор станет доступен после сборки первой карты."}</p>}
          {desk.calculation&&live.length>1&&live.length===all.length&&all.length<=20&&
            <WorkingBatch key={all.map(x=>x.id+":"+x.revision).join(",")} positions={all} base={base} blocked={lock} run={run} reload={reload}/>}
        </>}
        {tab===8&&ready&&desk.editable&&<TechnicalPilot key={p.id+p.revision} notify={notify} machines={[p]} base={base} gd={desk.gd} director={desk.director} blocked={lock} inspect={(_,name,keys)=>inspect(name,keys)}/>}
        {tab===9&&ready&&<ImpactSummary list={[p]} base={base}/>}
        {tab===9&&ready&&desk.calculation&&<CalculationBridge key={p.id+p.revision} p={p} base={base} blocked={lock} run={run} reload={reload} compare={()=>select(p,6)}
          open={()=>{if(!lock){switchView(false);select(p);openPosition(p.id)}}} inspect={name=>inspect(name)}/>}
        {tab===7&&ready&&<TechRelease key={p.id+p.revision} list={[p]} pid={p.id} base={base} blocked={lock} run={run} calculation={desk.calculation?x=>select(x,9):undefined} inspect={(_,name,keys)=>inspect(name,keys)}/>}
        {tab===6&&ready&&<FactoryMatrix key={p.id+p.revision} p={p} desk={desk} base={base} run={run} blocked={hasDraft&&!buffers.has(p.id+":"+p.revision+":6")} buffers={buffers} markDraft={markDraft} refresh={load} inspect={name=>inspect(name)}/>}
        {[1,2,3,4,5].includes(tab)&&(ready||tab===2)&&<Panel downloaded={()=>rememberDownload({...downloaded,[p.id]:p.revision})}
          sourceNo={sourceNo} followFirst={followFirst} key={p.id+":"+p.revision+":"+tab} buffers={buffers} markDraft={markDraft} desk={desk} p={p} tab={tab} base={base} id={id}
          run={run} refresh={async()=>{await load();show(0);choose("")}} save={body=>save(p,body)}/>}
        {ready&&[2,3].includes(tab)&&<DispatchLog key={p.id+":"+p.revision+":"+p.dispatch?.id} p={p} base={base} editable={!!p.canFinish&&(desk.editable||p.dispatch?.action==="sent")} blocked={busy||hasDraft} reload={load}/>}
      </>}/>;
  }
  return (
    <div className="bhflow" aria-busy={busy}>
      {!!desk.positions.length&&<div className="bhline"><button type="button" className="bhmain" disabled={busy||hasDraft||grid.saving||!!grid.call||editingRegistry}
        onClick={()=>{grid.clear();select(pos||desk.positions[0]);switchView(true)}}>Новый вид · Техника</button>
        <small>Таблица на весь экран · прежний вид можно вернуть</small></div>}
      {desk.editable && tab===0 && !queue && !registry && list.some(p=>p.data&&!p.stale) &&
        <TechnicalPilot key={list.map(p=>p.id+":"+p.revision).join()} machines={list.filter(p=>p.data&&!p.stale)} base={base}
          gd={desk.gd} director={desk.director} blocked={busy||hasDraft||grid.saving||!!grid.call}
          inspect={(p,name,keys)=>{select(p,0);focusQueue({keys,code:"pilot",title:name,owner:"БХ",reason:"Проверьте все связанные строки. Решение не переносится автоматически."});turn(0);requestAnimationFrame(()=>document.querySelector('[aria-label="Поиск по карте"]')?.scrollIntoView({block:"center"}))}}/>}
      {!!list.length && <nav className="bhareas" aria-label="Разделы техники">
        {areas.map(a=>{
          const first=a.tabs.find(i=> (i>=6 ? rows.length : target || i<=1 || (i===2 && desk.editable)) && !unavailable(i));
          const reason=first===undefined ? (!target ? "Выберите машину" : unavailable(a.tabs[0]) || "Сначала подготовьте карту") : "";
          return <button key={a.name} aria-pressed={active===a} disabled={busy || first===undefined}
            title={reason || undefined} onClick={()=>first!==undefined && select(first>=6 || !first ? pos : target, first)}>
            {a.name}{reason && <small>{reason}</small>}
          </button>;
        })}
      </nav>}
      <div className="bhline">
        {single ? (
          <b>
            {single.model} × {single.qty}
          </b>
        ) : (
          <>
            <button
              disabled={editingRegistry || busy}
              aria-pressed={!pos}
              onClick={() => select(undefined, tab >= 6 || tab===1 || tab===2 ? tab : 0)}
            >
              Вся сделка
            </button>
            {desk.positions.map((p, i) => (
              <button
                disabled={editingRegistry || busy}
                key={p.id}
                aria-pressed={focus === p.id}
                onClick={() => select(p, (p.data && !p.stale) || tab===1 || tab===2 ? tab : 0)}
              >
                {i + 1} · {p.model} × {p.qty}
                {p.data?.candidate.site ? " · ЗГД" : ""}
              </button>
            ))}
          </>
        )}
        <button
          disabled={editingRegistry || busy || hasDraft}
          title={
            editingRegistry
              ? "Завершите редактирование реестра"
              : hasDraft
                ? "Сохраните или отмените открытый разбор"
                : busy
                  ? "Дождитесь окончания операции"
                  : undefined
          }
          onClick={() => {
            focusQueue(undefined);
            run(load);
          }}
        >
          Обновить
        </button>
      </div>
      {tab===0 && !registry && !queue && list.length>0 && (!!missing.length||hasDraft) && <section className="bhstart">
        <div>
          <small>Актуальные карты: {list.length-missing.length} из {list.length} · {list.filter(x=>x.dispatch?.action==="sent").length} ждут ответа по журналу</small>
          <h3>{hasDraft?"Завершите открытый разбор":missing.length?
            (missing.some(p=>p.stale)?"Сверьте новую редакцию ТЗ":"Сверьте требования перед запросом"):
            target?.dispatch?.action==="sent"?"Проверьте ответ завода":target?.data?.tasks?.[0]?.title || "Проверьте готовность по позициям"}</h3>
          <small>{!target?"Выберите машину для работы с её запросом.":!desk.editable?desk.restriction:
            missing.length?"Данные прежней таблицы не подтверждены заводом.":target.data?.tasks?.[0]?.reason || "Итоговая проверка в «Документах»."}</small>
        </div>
        {target && desk.editable && <button type="button" className="bhmain" disabled={busy || hasDraft}
          onClick={()=>select(target,2)}>Запрос заводу</button>}
      </section>}
      <details className="tpGroup" open={tab!==0} hidden={tab===0&&(registry||!!queue||!(desk.calculation&&list.some(p=>p.data&&!p.stale)||target?.dispatch||target?.data))||![0,2,3].includes(tab)}>
      <summary>Расчёт и журнал отправок</summary>
      {desk.calculation && tab===0 && !queue && !registry && !pos && list.length>1 && list.length<=20 && list.every(p=>p.data&&!p.stale) &&
        <WorkingBatch key={list.map(p=>p.id+":"+p.revision).join(",")} positions={list} base={base} blocked={busy||hasDraft||grid.saving}
          run={run} reload={async()=>{await Promise.all([load(),reloadDeal()])}}/>}
      {desk.calculation && tab===0 && !queue && !registry && list.filter(p=>p.data && !p.stale).map(p=>
        <CalculationBridge key={p.id+":"+p.revision} p={p} base={base} blocked={busy||hasDraft||grid.saving}
          run={run} reload={async()=>{await Promise.all([load(),reloadDeal()])}} compare={()=>select(p,6)}
          open={()=>openPosition(p.id)} inspect={(name)=>{select(p,0);find(name);turn(0);requestAnimationFrame(()=>document.querySelector('[aria-label="Поиск по карте"]')?.scrollIntoView({block:"center"}))}}/>)}
      {target && !registry && !queue && [0,2,3].includes(tab) && (target.data || target.dispatch) &&
        <DispatchLog key={target.id+":"+target.revision+":"+target.dispatch?.id} p={target} base={base}
          editable={!!target.canFinish && (desk.editable || target.dispatch?.action==="sent")} blocked={busy || hasDraft} reload={load}/>}
      </details>
      {tab===0 && !registry && !queue && !!external.length && <nav className="tgLanes" aria-label="Рабочие списки">
        {lanes.map(([key,title])=><button type="button" key={key} aria-pressed={filter===key}
          onClick={()=>{find("");setSection("");choose(filter===key?"":key);turn(0);grid.clear();
            requestAnimationFrame(()=>document.querySelector('[aria-label="Поиск по карте"]')?.scrollIntoView({block:"center"}));}}>
          <span>{title}</span><strong>{external.filter(({r})=>r.worklist===key).length}</strong>
        </button>)}
      </nav>}
      <details className="tpGroup" hidden={tab!==0||registry||!!queue||!external.length}>
      <summary>Сводка, сверка и выгрузки</summary>
      {tab === 0 && !registry && !!external.length && (
        <div className="bhstats">
          {[
            ["Строк заводу", external.length],
            ["Подтверждено", external.filter((x) => x.r.answer?.confirmed).length],
            ["Подтверждённые отклонения", rows.filter((x) => x.r.state === "diff").length],
            ["В предложение", rows.filter((x) => x.r.offer).length],
            ["В договор", rows.filter((x) => x.r.contract).length],
          ].map(([n, v]) => (
            <div key={n} className={n === "Подтверждённые отклонения" && v ? "bhdiff" : ""}>
              {n}
              <strong>{v}</strong>
            </div>
          ))}
        </div>
      )}
      {tab===0 && !registry && !queue && !!external.length && <section className="bhline" aria-label="Сверка до подтверждения">
        {target && desk.editable && !missing.length && <>
          <button disabled={busy || hasDraft} onClick={()=>select(target,1)}>Загрузить ТЗ</button>
          <button disabled={busy || hasDraft} onClick={()=>select(target,3)}>Загрузить ответ завода</button>
          <button disabled={busy || hasDraft} onClick={()=>{select(target,2);clarify(true)}}>Подготовить дозапрос</button>
          <button disabled={busy || hasDraft || grid.saving || !!grid.count} onClick={()=>run(()=>api.download(base+"/"+target.id+"/questions/factory?focus=true&revision="+target.revision))}>Ключевые вопросы · Excel</button>
        </>}
        {desk.editable && target?.data && !target.stale && <button disabled={busy || hasDraft || grid.saving} onClick={()=>run(()=>api.download(base+"/"+target.id+"/working-spec?revision="+target.revision))}>Рабочая спецификация · Excel</button>}
        {([["possible","Возможные отклонения",possible],["variants","Варианты исполнения",variants],["waiting","ТЗ без ответа",waiting]] as const).map(([code,title,test])=>{
          const count=external.filter(({r})=>test(r)).length;
          return <button key={code} aria-pressed={filter===code} disabled={!count} onClick={()=>{
            choose(filter===code?"":code);find("");
            requestAnimationFrame(()=>document.querySelector('[aria-label="Поиск по карте"]')?.scrollIntoView({block:"center"}));
          }}>{title} · <b className={count && code==="possible"?"bhdiff":""}>{count}</b></button>
        })}
        <button disabled={busy || hasDraft} onClick={()=>select(pos,7)}>Спецификация · в предложение {external.filter(x=>x.r.offer).length}</button>
        <small>Предварительная сверка не подтверждает ответ и не разрешает выпуск.</small>
      </section>}
      {tab===0 && desk.editable && !registry && !queue && list.map(p=>p.data && !p.stale &&
        <QuickReview key={p.id+":"+p.revision} position={p} disabled={busy||hasDraft} save={body=>save(p,body)}/>)}
      </details>
      <details className="tpGroup" open={tab===7} hidden={registry||!!queue||!(tab===0&&!!rows.length||tab===7&&target?.data&&!target.stale&&desk.editable)}>
      <summary>Подсказки, зависимости и справочники</summary>
      {(tab===0 || tab===7) && target?.data && !target.stale && desk.editable && !registry && !queue &&
        <TechAiActions key={target.id+":"+target.revision} base={base} position={target} run={run} blocked={busy || hasDraft} />}
      {tab===0 && !registry && !queue && <ImpactSummary list={list} base={base}/>}
      {tab===0 && !registry && !queue && desk.gd && <ProfileFields base={base} profiles={desk.profiles} refresh={()=>refreshLibrary(x=>x+1)}/>}
      </details>
      {(tab===0 || tab===2) && missing.filter(p=>p.stale).map(p=>
        <details key={p.id} className="bhdeltas"><summary>{p.model} · Изменения исходных данных · Было → Стало</summary>
          <p>Сравнение связанных строк ТЗ. Сверьте также исполнение, единицы и адресата. Проверьте необходимость перевыпуска КП и спецификации.</p>
          {p.impact?.map(([name,was,now,reason],i)=><p key={i}><b>{name}</b> · {was || "нет"} → {now || "нет"} · {reason}</p>)}
        </details>)}
      {tab === 0 && !registry && !queue && !filter && !search && (
        <details className="tpGroup"><summary>Инженерный справочник</summary><EngineeringHandbook
          key={libraryVersion}
          base={base}
          profiles={desk.profiles}
          initial={pos?.data?.profile || single?.intake?.profile || ""}
        /></details>
      )}
      {!list.length && <p>Откройте «Запрос клиента», разберите пакет и подтвердите состав машин.</p>}
      {!target && (tab===1 || tab===2) && <p>Выберите машину для {tab===1?"разбора требований":"подготовки запроса заводу"}. Данные разных комплектаций не объединяются.</p>}
      {(tab === 0 || tab===1 || registry ? [] : missing)
        .filter((p) => !pos || tab !== 2 || p.align)
        .map((p) => (
          <section key={p.id} className="bhstart">
            <div>
              <small>
                {p.stale
                  ? "Исходные данные изменились. Документы заблокированы."
                  : "Требования клиента · подготовка запроса"}
              </small>
              <h3>
                {desk.positions.length > 1 && "Позиция " + (desk.positions.indexOf(p) + 1) + " · "}
                {p.model} × {p.qty}
              </h3>
              <div className="bhline">
                <span>
                  Заполнено требований: <b>{p.intake?.count ?? 0}</b>
                </span>
                {p.intake?.profile && (
                  <span>
                    Предлагаем: <b>{desk.profiles[p.intake.profile]}</b>
                  </span>
                )}
                <span>
                  {desk.factories.find((f) => f.id === p.factory)?.name
                    ? "Адресат: " + desk.factories.find((f) => f.id === p.factory)?.name
                    : desk.editable
                      ? "Выберите адресата"
                      : "Только просмотр"}
                </span>
              </div>
              {!!p.intake?.warnings.length && (
                <details open={p.intake.warnings.length <= 3}>
                  <summary>Сверить с оригиналом · {p.intake.warnings.length}</summary>
                  {p.intake.warnings.map((w, i) => (
                    <p key={i}>
                      <b>
                        {w.name}: {w.value}
                      </b>{" "}
                      · {w.reason}
                    </p>
                  ))}
                  <small>
                    Исправления вносятся в карту после выбора завода. Создание карты не отправляет письмо.
                  </small>
                </details>
              )}
            </div>
            <div className="bhline">
              {p.align && desk.director && (
                <button
                  className="bhmain"
                  disabled={busy || hasDraft}
                  onClick={() => save(p, { action: "align", terms: true })}
                >
                  Связать с расчётом без сброса ответов
                </button>
              )}
              {desk.editable && !(pos && tab === 2) && (
                <button disabled={editingRegistry || busy} className="bhmain" onClick={() => select(p, 2)}>
                  {p.factory ? "Подготовить запрос" : "Выбрать завод"}
                </button>
              )}
            </div>
          </section>
        ))}
      {err && (
        <p role="alert" className="bhmsg">
          {err}
        </p>
      )}
      {notice && <p className="bhmsg">{notice}</p>}
      {busy && <p role="status">Проверяем данные…</p>}
      <fieldset disabled={busy}>
        {(tab!==0||registry)&&grid.bar}
        {undo && desk.editable && !hasDraft && desk.positions.some(p => p.id === undo.pid && p.revision === undo.revision) &&
          <details className="dqEffect">
            <summary>Отменить последнее решение: {undo.name}</summary>
            <p>Вернуть «{undo.prior}» в новой версии. Выпущенные файлы не изменятся.</p>
            <button onClick={() => save(desk.positions.find(p => p.id === undo.pid)!, {action:"undo_decision", terms:true, keys:[undo.key]})}>Вернуть прежнее решение</button>
          </details>}
        {!!list.length && (
          <nav className="bhline twnav" aria-label="Техническая работа">
            {nav.filter(i=>i!==1).map((i) => (
              <button
                key={phases[i]}
                disabled={!!unavailable(i)}
                title={unavailable(i) || undefined}
                aria-describedby={unavailable(i) ? "tech-lock-" + reasons.indexOf(unavailable(i)) : undefined}
                aria-pressed={!registry && tab === i}
                onClick={() => select(i >= 6 ? pos : pos || single, i)}
              >
                {phases[i]}
              </button>
            ))}
            {tab===0 && !!rows.length && (
              <button
                disabled={editingRegistry||!!grid.call}
                aria-pressed={registry}
                onClick={() => {
                  select();
                  openRegistry(true);
                }}
              >
                Реестр обязательств
              </button>
            )}
          </nav>
        )}
        {!!reasons.length && (
          <details className="bhlocks">
            <summary>Почему недоступны некоторые действия?</summary>
            {reasons.map((reason, index) => (
              <p id={"tech-lock-" + index} key={reason}>
                <b>
                  {nav
                    .filter((i) => unavailable(i) === reason)
                    .map((i) => phases[i])
                    .join(", ")}
                  :
                </b>{" "}
                {reason}
              </p>
            ))}
          </details>
        )}
        <div ref={questions} hidden={registry || tab !== 0 || !!queue}>
          <details className="tpGroup"><summary>Вопросы по сделке и черновики запросов</summary>
          {tab===0 && !registry && !queue && !!list.length &&
            <TechnicalGuide list={list} aliases={desk.aliases || []} blocked={hasDraft} editable={desk.editable}
              source={(p,no)=>{fromMachine.current=pos?.id || "";select(p,desk.editable?2:1);pointTo(no)}}
              open={(p,title,keys)=>
              go(p,{code:"inspect",title,keys,owner:"",reason:"Сверьте значение и источник перед решением"})}/>}
          <DealQuestions
            key={queue || sourceNo!==undefined ? fromMachine.current : pos?.id || ""}
            focus={queue || tab!==0 ? fromMachine.current : pos?.id}
            desk={desk}
            blocked={hasDraft}
            open={(p, key, no) => {
              fromMachine.current=pos?.id || "";
              if (key)
                go(p, {
                  code: "dealQuestion",
                  title: "Вопрос по сделке",
                  keys: [key],
                  owner: "",
                  reason: "Сверьте с оригиналом",
                });
              else {
                select(p, desk.editable?2:1);
                pointTo(no);
              }
            }}
          />
          {desk.editable && !registry && tab === 0 && !queue && !hasDraft &&
            <QuestionDrafts base={base} positions={list} download={path => run(() => api.download(base + path))}/>}
          </details>
        </div>
        {(queue?.code === "dealQuestion" || (tab > 0 && sourceNo !== undefined)) && (
          <button
            disabled={hasDraft}
            onClick={() => {
              select(desk.positions.find(p=>p.id===fromMachine.current));
              requestAnimationFrame(() => questions.current?.scrollIntoView({ block: "center" }));
            }}
          >
            Вернуться к вопросам сделки
          </button>
        )}
        <details className="tpGroup" hidden={registry||tab!==0||!!queue||!rows.length}><summary>Качество данных и исправление карты</summary>
        {!registry && tab === 0 && !queue && (
          <TechQuality
            key={list.map((p) => p.id).join(",")}
            list={list}
            all={desk.positions}
            inspect={(p, key) =>
              go(p, {
                code: "inspect",
                title: "Качество данных",
                keys: [key],
                owner: "",
                reason: "Сверьте с оригиналом",
              })
            }
          />
        )}
        {!registry &&
          tab === 0 &&
          desk.editable &&
          list
            .filter((p) => p.data && !p.stale)
            .map((p) => (
              <div className="bhline" key={"correct" + p.id}>
                {list.length > 1 && (
                  <b>
                    № {desk.positions.indexOf(p) + 1} · {p.model}
                  </b>
                )}
                <CardAssembly
                  targetKey={queue?.keys.length === 1 ? queue.keys[0] : undefined}
                  url={base + "/" + p.id}
                  model={p.model}
                  revision={p.revision}
                  disabled={hasDraft ? "Завершите текущий разбор" : ""}
                  refresh={async () => {
                    await load();
                    select(p, 0);
                    tell("Исправления сохранены в истории карты");
                  }}
                />
              </div>
            ))}
        </details>
        {!registry && (tab === 0 || tab===1) && !!missing.length && (
          <SourceReview
            key={missing.map((p) => p.id).join(",")+":"+sourceNo}
            initialNo={sourceNo}
            mixed={tab===0 && !!rows.length}
            positions={missing}
            desk={desk}
            blocked={hasDraft}
            prepare={(p) => select(p, 2)}
            align={(p) => save(p, { action: "align", terms: true })}
          />
        )}
        {!registry && tab === 0 && !missing.length && desk.restriction && <p>{desk.restriction}</p>}
        {saved && (
          <div className="bhmsg">
            Несохранённый разбор · {desk.positions.find((x) => x.id === saved[0])?.model}{" "}
            <button
              onClick={() =>
                select(
                  desk.positions.find((x) => x.id === saved[0]),
                  Number(saved[2]),
                )
              }
            >
              Вернуться к разбору
            </button>
          </div>
        )}
        {!registry && !search && !filter && !queue && tab === 0 && !!rows.length && (
          <EngineeringReview
            list={list.filter((p) => !p.stale && p.data?.engineering)}
            extend={
              desk.editable && !hasDraft && !busy
                ? (p) => {
                    pick(p.id);
                    return save(p, { action: "site_questions", terms: true });
                  }
                : undefined
            }
            open={(p, title, keys) =>
              go(p, { code: "inspect", title, keys, owner: "КД / ЗГД", reason: title })
            }
          />
        )}
        {!registry &&
          !search &&
          !filter &&
          !queue &&
          tab === 0 &&
          desk.editable &&
          !hasDraft &&
          !!rows.length && (
            <section className="twguide" aria-label="Следующие действия">
              {list
                .filter((p) => p.data && !p.stale)
                .map((p) => {
                  const [next, ...other] = tasksFor(p);
                  if (!next) return null;
                  const label = (t: NextTask) => t.title + (t.keys.length ? " · " + t.keys.length : "");
                  return (
                    <article key={p.id}>
                      <div className="twlead">
                        <div>
                          <small>
                            Позиция {desk.positions.indexOf(p) + 1} · {p.model} × {p.qty} · {next.owner}
                          </small>
                          <p>{next.reason}</p>
                        </div>
                        <button className="bhmain" onClick={() => go(p, next)}>
                          {label(next)}
                        </button>
                      </div>
                      {!!other.length && (
                        <details>
                          <summary>Другие действия · {other.length}</summary>
                          {other.map((t, i) => (
                            <div className="twlead" key={i}>
                              <div>
                                <small>{t.owner}</small>
                                <p>{t.reason}</p>
                              </div>
                              <button onClick={() => go(p, t)}>{label(t)}</button>
                            </div>
                          ))}
                        </details>
                      )}
                    </article>
                  );
                })}
            </section>
          )}
        {pos && tab < 6 && (tab > 1 || (!!pos.data && !pos.stale)) && (
          <>
            <Panel
              sourceNo={sourceNo}
              followFirst={followFirst}
              downloaded={() => rememberDownload({ ...downloaded, [pos.id]: pos.revision })}
              key={pos.id + ":" + pos.revision + ":" + tab}
              buffers={buffers}
              markDraft={markDraft}
              desk={desk}
              p={pos}
              tab={tab}
              base={base}
              id={id}
              run={run}
              refresh={async () => {
                await load();
                show(0);
                choose("");
              }}
              save={(body) => save(pos, body)}
            />
          </>
        )}
        {tab === 7 && (
          <TechRelease
            key={list.map((x) => x.id + ":" + x.revision).join(",")}
            list={list}
            pid={pos?.id || ""}
            base={base}
            blocked={hasDraft}
            run={run}
            inspect={(x, name, keys) => {
              select(x);
              if(keys?.length) focusQueue({keys,code:"release",title:name,owner:"БХ",reason:"Сверьте строки перед выпуском."});
              else find(name);
            }}
          />
        )}
        {tab === 6 &&
          list
            .filter((x) => x.data && !x.stale)
            .map((x) => (
              <FactoryMatrix
                key={x.id + ":" + x.revision}
                p={x}
                desk={desk}
                base={base}
                run={run}
                blocked={hasDraft && !buffers.has(x.id + ":" + x.revision + ":6")}
                buffers={buffers}
                markDraft={markDraft}
                refresh={load}
                inspect={(name) => {
                  select(x);
                  find(name);
                }}
              />
            ))}
        {!pos && registry && (
          <Obligations
            editing={editing}
            positions={list}
            catalog={desk.register}
            editable={desk.editable}
            blocked={hasDraft}
            download={() => run(() => api.download(base + "/register/obligations"))}
            submit={async (body, n, done) =>
              run(async () => {
                await api.post(base + "/batch/tracking", body);
                done();
                await load();
              }, "Обновлено обязательств: " + n)
            }
            inspect={(p, key) => {
              select(p);
              find(p.data?.rows.find((r) => r.key === key)?.name || "");
            }}
          />
        )}
        {!registry && tab === 0 && rows.length > 0 && (
          <>
            {!pos && desk.editable && list.length > 1 && (
              <SharedRequirements
                key={list.map((p) => p.id + ":" + p.revision).join(",")}
                positions={list}
                disabled={hasDraft}
                submit={(body, n) =>
                  run(
                    async () => {
                      await api.post(base + "/batch/requirements", body);
                      await load();
                    },
                    "Перенесено требований: " + n + ". Выгрузите новые запросы для изменённых машин.",
                  )
                }
              />
            )}
            {queue && (
              <div className="bhline">
                {queue.code === "dealQuestion" && <label><input type="checkbox" checked={sequential} onChange={e => advance(e.target.checked)}/> После сохранения открыть следующий вопрос группы</label>}
                <b>
                  {queue.title} · {shown.length}
                </b>
                <button onClick={() => select(pos)}>Все строки</button>
              </div>
            )}
            {grid.controls(editable)}
            {editable&&grid.session(target,shown.map(x=>x.r),currentSection,(k)=>{focusQueue(undefined);find("");setSection("");choose(k);turn(0)})}
            {!queue&&<div className="bhline tgFilters">
              {[["","Все"],["attention","Требуют внимания"],["exceptions","Отклонения"],["unconfirmed","Без подтверждения"],["pending","Без решения"]].map(([k,name])=>
                <button type="button" key={k} aria-pressed={filter===k} onClick={()=>choose(k)}>{name}</button>)}
            </div>}
            <div className="bhline">
              <input
                type="search"
                aria-label="Поиск по карте"
                placeholder="Параметр или значение"
                value={search}
                onChange={(e) => find(e.target.value)}
              />
              {!queue&&sections.length>0&&<select aria-label="Раздел характеристик" value={currentSection}
                onChange={e=>{setSection(e.target.value);turn(0);grid.clear()}}>
                <option value="">Все разделы</option>
                {sections.map(s=><option key={s} value={s}>{s}</option>)}
              </select>}
              {!queue && (
                <select value={filter} aria-label="Очередь" onChange={(e) => choose(e.target.value)}>
                  <option value="">Все состояния · {rows.length}</option>
                  {lanes.map(([key,title])=><option key={key} value={key}>{title}</option>)}
                  <option value="attention">Требуют внимания</option>
                  <option value="exceptions">Все отклонения</option>
                  <option value="unconfirmed">Без подтверждения</option>
                  <option value="pending">Без решения</option>
                  <option value="later">Завод уточнит позже</option>
                  <option value="openCall">Открытые вопросы разговора</option>
                  <option value="insight">Исполнения и расчётные подсказки</option>
                  <option value="possible">Возможные отклонения</option>
                  <option value="variants">Варианты исполнения</option>
                  <option value="waiting">Требования клиента без ответа</option>
                  <option value="noRequest">
                    Требования вне запроса · {external.filter((x) => x.r.requirement && x.r.blocked).length}
                  </option>
                  <option value="noOffer">
                    Требования вне КП · {external.filter((x) => x.r.requirement && !x.r.offer).length}
                  </option>
                  <option value="noContract">
                    Требования вне договора ·{" "}
                    {external.filter((x) => x.r.requirement && !x.r.contract).length}
                  </option>
                  {Object.entries(stateName).map(([k, v]) => (
                    <option value={k} key={k}>
                      {v} · {rows.filter((x) => x.r.state === k).length}
                    </option>
                  ))}
                </select>
              )}
              {!queue && <small>Требований клиента · {external.filter((x) => x.r.requirement).length}</small>}
              {desk.editable && !hasDraft && !grid.call && matches.length > 0 && (
                <>
                  <button onClick={() => batchDialog.current?.showModal()}>
                    {checked.length?"Принять выбранные":"Принять совпадения по фильтру"} · {matches.length}
                  </button>
                  <dialog ref={batchDialog} className="baDialog" aria-label="Принятие совпадений">
                    <div className="baLayout">
                      <div className="baTop">
                        <h3>Было → Стало · {matches.length}</h3>
                        <button onClick={() => batchDialog.current?.close()}>Закрыть</button>
                      </div>
                      <div className="baScroll baChanges">
                        <p>
                          {checked.length?"Только отмеченные строки текущего фильтра.":"Все страницы фильтра."} После принятия строки станут доступны для КП и договора.
                          Документы не отправляются.
                        </p>
                        {matches.map(({ p, r }) => (
                          <article key={p.id + r.key}>
                            <div>
                              <small>
                                № {desk.positions.indexOf(p) + 1} · {p.model}
                              </small>
                              <b>
                                {r.name} {r.unit}
                              </b>
                            </div>
                            <div>
                              <small>Было · без решения</small>
                              {r.requirement || "Нет ограничения"}
                            </div>
                            <div>
                              <small>Стало · соответствие принято</small>
                              {r.answer?.value}
                            </div>
                          </article>
                        ))}
                      </div>
                      <div className="baBottom">
                        <button
                          className="bhmain"
                          onClick={() => {
                            batchDialog.current?.close();
                            run(async () => {
                              await api.post(base + "/batch/accept", batch);
                              grid.clear();
                              focusQueue(undefined);
                              await load();
                            }, "Принято совпадений: " + matches.length);
                          }}
                        >
                          Подтвердить принятие · {matches.length}
                        </button>
                      </div>
                    </div>
                  </dialog>
                </>
              )}
            </div>
            {shown.length > size && (
              <div className="bhline">
                <button disabled={!start} onClick={() => turn(start / size - 1)}>
                  Назад
                </button>
                <span>
                  {start + 1}–{Math.min(start + size, shown.length)} из {shown.length}
                </span>
                <button disabled={start + size >= shown.length} onClick={() => turn(start / size + 1)}>
                  Далее
                </button>
                {!!matches.length && !checked.length && desk.editable && !hasDraft && (
                  <small>Групповое принятие охватывает все страницы по фильтру.</small>
                )}
              </div>
            )}
            {grid.bar}
            <div className={"bhtable tgGrid"+(grid.compact?" tgCompact":"")} key={[start, queue?.code, filter, search].join(":")}>
              <table>
                <thead>
                  <tr>
                    <th>{editable&&!!eligible.length&&<input type="checkbox" aria-label="Выбрать совпадения по фильтру" checked={checked.length===eligible.length} onChange={e=>grid.choose(eligible,e.target.checked)}/>} Характеристика</th>
                    <th>ТЗ заказчика</th>
                    <th>Ответ завода</th>
                    <th>Завод и ТЗ</th>
                    <th>Предлагаем в КП</th>
                    <th>Решение</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.slice(start, start + size).map(({ p, r }) => (
                    <tr key={p.id + r.key} className={r.batch_match&&grid.picked({p,r})?"tgSelected":""}>
                      <td>
                        <small title={p.model+" · "+r.section}>
                          {desk.positions.length > 1 && "№ " + (desk.positions.indexOf(p) + 1) + " · "}
                          {p.model} · {r.section}
                        </small>
                        {editable&&r.batch_match&&<input type="checkbox" aria-label={"Выбрать: "+r.name} checked={grid.picked({p,r})} onChange={e=>grid.choose([{p,r}],e.target.checked)}/>} <b>{r.name} {r.unit}</b>
                        {r.quality?.map((n, i) => (
                          <small className="twcheck" key={i}>
                            {n.reason} {n.action}
                          </small>
                        ))}
                      </td>
                      <td>
                        {r.requirement || "Не задано"}
                        {!grid.compact&&<small>{r.source?.file} {r.source?.sheet} {r.source?.page}</small>}
                        {grid.compact&&r.source?.file&&<details><summary>Источник</summary>{r.source.file} {r.source.sheet} {r.source.page}</details>}
                        {r.source?.quote && <details><summary>Исходный текст</summary>{r.source.quote}</details>}
                      </td>
                      <td>
                        {grid.cell(p,r,"factory",editable,desk.director)}
                        {r.designation&&!r.concise&&!grid.dirty(p,r)&&<b>{r.designation}</b>}
                        {r.follow_call&&<small>Отложено до уточнения</small>}
                        {(r.answer?.file||r.answer?.evidence)&&<details open={!grid.compact} key={String(grid.compact)}><summary>Подробнее</summary>
                          <small>{r.answer.file}</small><small>{r.answer.evidence}</small>
                        </details>}
                        {r.cross && <small className="twcheck">Сверить: {r.cross}</small>}
                        {r.missingParts && <small>{r.missingParts}</small>}
                        {r.passport && <small>Из прошлой модели. Требуется новое подтверждение завода.</small>}
                        {r.dependency_review && <small className="twcheck">Сверьте после изменения: {p.data?.rows.find(a=>a.key===r.dependency_review?.key)?.name || r.dependency_review.key}. Предыдущее решение: {r.dependency_review.previous.final || r.dependency_review.previous.by || "в истории карты"}.</small>}
                        {r.hint && (grid.compact?<details><summary>Данные БХ</summary>{r.manual_by} {r.hint}</details>:<small>{r.manual_by ? "Указано БХ · "+r.manual_by : "Наши данные"}: {r.hint}</small>)}
                      </td>
                      <td>
                        {grid.dirty(p,r)?<small>Сверка после сохранения</small>:<>
                        {r.insight&&<div className="tgInsight"><b>{r.insight.title}</b>
                          <p>{r.insight.text}</p><details><summary>Вопрос заводу</summary>{r.insight.question}</details></div>}
                        {!r.axes && possible(r) && <strong className="bhdiff">Возможное отклонение {r.preliminary?.reason}</strong>}
                        {!r.axes && r.state==="verify" && r.preliminary?.result==="match" && <small>По значению совпадает</small>}
                        {variants(r) && <div><b>Уточнить исполнение АКБ</b>
                          {r.preliminary?.variants?.map(v=><small key={v.battery+v.value} className={v.result==="mismatch"?"bhdiff":""}>{v.battery} → {v.value} · {v.result==="match"?"в пределах ТЗ":v.result==="mismatch"?"отличие":"проверить"}</small>)}
                        </div>}
                        <span data-check={r.state} className={(r.axes ? r.axes.compliance.result==="mismatch" : r.state === "diff") ? "bhdiff" : ""}>
                          {r.axes && r.axes.compliance.result!=="excluded" ? <>{r.axes.compliance.preliminary && "Предварительно · "}
                            ТЗ: {complianceName[r.axes.compliance.result] || "Проверить"}
                            {r.axes.compliance.result==="mismatch" && " "+r.axes.compliance.reason}
                          </> : stateName[r.state]}
                        </span>
                        {r.fast && <small>Ответ найден · сверить с оригиналом</small>}</>}
                      </td>
                      <td>{grid.cell(p,r,"proposal",editable,desk.director)}</td>
                      <td>
                        {r.batch_match&&!grid.dirty(p,r)&&<small>Массовое принятие</small>}
                        {awaitingOnly(r)&&!grid.dirty(p,r)&&<small>После подтверждения</small>}
                        {r.decision && (
                          <small>
                            {r.axes?.resolution.authority==="director" ? "КД/ЗГД: " : ""}{r.label} · {r.decision.by}
                            {r.decision.note&&(grid.compact?<details><summary>Подробнее</summary>{r.decision.note}</details>:r.decision.note)}
                          </small>
                        )}
                        {desk.editable && !grid.call && !hasDraft && !r.batch_match && !awaitingOnly(r) && !(r.decision?.kind==="accept"&&r.offer) && (
                          <Decision
                            key={p.revision}
                            data={p.data!}
                            adviceUrl={base+"/"+p.id+"/ai-row"}
                            revision={p.revision}
                            impactUrl={base+"/"+p.id+"/option-impact/"}
                            row={r}
                            options={p.options}
                            director={desk.director}
                            save={(b) => save(p, b)}
                          />
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {!shown.length && <p>По этому фильтру строк нет.</p>}
          </>
        )}
        {tab === 7 && !missing.length && list.length > 0 && (
          <details className="bhdocs">
            <summary>Отдельные черновики прежнего формата</summary>
            <p>
              Черновики. Неурегулированные отклонения не включаются в договор. Состав и пропуски указаны на
              каждом листе.
            </p>
            <div className="bhline">
              <select aria-label="Формат" value={format} onChange={(e) => formatSet(e.target.value)}>
                <option value="xlsx">Excel</option>
                <option value="docx">Word</option>
              </select>
              {Object.entries(desk.documents).map(([k, v]) => (
                <button
                  key={k}
                  onClick={() =>
                    run(() =>
                      api.download(
                        base + "/documents/" + k + "?fmt=" + format + (pos ? "&pid=" + pos.id : ""),
                        "BH-" + k + "." + format,
                      ),
                    )
                  }
                >
                  {v}
                </button>
              ))}
            </div>
          </details>
        )}
      </fieldset>
    </div>
  );
}

function QuickReview({position:p,disabled,save,expanded}:{position:Position;disabled:boolean;save:(body:object)=>void;expanded?:boolean}) {
  const [selected,pick]=useState<string[]>([]);
  const [stage,mode]=useState<"draft"|"verify">("draft");
  const proposals=p.data?.composites||[];
  const eligible=p.data?.rows.filter(r=>r.fast)||[];
  if(!eligible.length&&!proposals.length)return null;
  const verify=stage==="verify"||!proposals.length;
  const candidates=verify?eligible:proposals;
  const rows=new Map(p.data?.rows.map(r=>[r.key,r]));
  return <details className="bhdeltas" open={expanded||undefined}>
    <summary>{p.model} · Собрано из нескольких строк: {proposals.length} · Можно сверить и принять: {eligible.length}</summary>
    {!!proposals.length && !!eligible.length && <div className="bhline">
      <button disabled={disabled} aria-pressed={!verify} onClick={()=>{mode("draft");pick([]);}}>Собранные ответы</button>
      <button disabled={disabled} aria-pressed={verify} onClick={()=>{mode("verify");pick([]);}}>Сверка с оригиналом</button>
    </div>}
    <p>{verify?"Отметьте только значения, которые завод прямо подтвердил в оригинале. Принятые значения попадут в КП и договор.":"Из уже сохранённых данных. Сверьте состав ответа. Запись только в пустые поля, без подтверждения."}</p>
    {candidates.map(x=>{
      const r=rows.get(x.key!);
      if(!r)return null;
      const part=verify?undefined:proposals.find(a=>a.key===r.key);
      return <div className="bhmanual" key={r.key}>
        <label><input type="checkbox" checked={selected.includes(r.key)} disabled={disabled}
          onChange={e=>pick(e.target.checked?[...selected,r.key]:selected.filter(k=>k!==r.key))}/>
          <b>{r.name}</b> · {r.requirement||"Без ограничения"} → {part?.value||r.designation||r.answer?.value}</label>
        <small>{part?.file||r.answer?.file}</small>
        {part?.explanation && <small>{part.explanation}</small>}
        <small>{part?.quote||r.answer?.evidence||r.answer?.value}</small>
      </div>;
    })}
    {selected.length>100 && <small>Выберите не более 100 строк за один раз.</small>}
    <button type="button" disabled={disabled||!selected.length||selected.length>100}
      onClick={()=>save(verify?{action:"verify_accept",kind:"accept",keys:selected,terms:true}:
        {action:"draft",items:proposals.filter(a=>selected.includes(a.key!))})}>
      {verify?"Сверил с оригиналом и принимаю":"Внести в черновик"} · {selected.length}
    </button>
  </details>;
}

function ManualFields({row,data,save}:{row:Row;data:Snapshot;save:(b:object)=>void}) {
  const identity=row.key.startsWith("id.");
  const fields=identity ? data.rows.filter(r=>r.key.startsWith("id.")) : [row];
  const [values,change]=useState<Record<string,string>>({});
  const [checked,check]=useState(false);
  const locked=(r:Row)=>!!(r.internal||r.blocked||r.derived||r.answer?.confirmed||r.decision);
  const items=fields.filter(r=>!locked(r)).map(r=>({key:r.key,value:(values[r.key]??r.hint??"").trim()}))
    .filter(i=>{const r=fields.find(a=>a.key===i.key)!;return i.value!==(r.hint||"")||(!r.manual_by && (i.key===row.key||i.key in values));});
  useUnsaved(Object.keys(values).length>0,"данные для проверки заводом");
  const put=(key:string,value:string)=>{change({...values,[key]:value});check(false);};
  return <div className="bhmanual">
    <b>{identity?"Реквизиты изготовителя":"Значение Берг-Хаус"}</b>
    <small>В запросе завод увидит эти данные для подтверждения или исправления. Ответ, ТЗ и справочник не меняются.</small>
    {fields.map(r=>{
      const base=identity?data.site_base?.[r.key.slice(3) as keyof Card]:undefined;
      return <div key={r.key}>
        <label>{r.name}{r.unit?" · "+r.unit:""}
          <textarea rows={2} disabled={locked(r)} maxLength={1500} value={values[r.key]??r.hint??""} onChange={e=>put(r.key,e.target.value)}/>
        </label>
        {locked(r)?<small>Недоступно после подтверждения или решения</small>:<>
          {base && base!==(values[r.key]??r.hint) && <button type="button" onClick={()=>put(r.key,base)}>Из карточки: {base}</button>}
          {r.answer?.value && <small>Ответ завода: {r.answer.value}</small>}
        </>}
      </div>;
    })}
    <label><input type="checkbox" checked={checked} onChange={e=>check(e.target.checked)}/> Сохранить для этой позиции. При изменении значений потребуется новая выгрузка запроса.</label>
    <button type="button" disabled={!checked||!items.length||items.some(i=>!i.value||i.value.length>1500)}
      onClick={()=>save({action:"manual_hint",items})}>Сохранить наши данные</button>
  </div>;
}

function Decision({
  data,
  adviceUrl,
  revision,
  row: r,
  impactUrl,
  director,
  save,
  options,
}: {
  row: Row;
  adviceUrl: string;
  data: Snapshot;
  revision: number;
  impactUrl: string;
  options: Position["options"];
  director: boolean;
  save: (b: object) => void;
}) {
  const [kind, set] = useState("");
  const [deviation,markDifference]=useState(false);
  const [method,methodSet]=useState(r.decision?.client_method||"");
  const [level,levelSet]=useState(r.decision?.materiality||"");
  const canApprove=director && !r.derived && (["missing","verify","review"].includes(r.state)||!!r.proposal_draft) &&
    (!r.decision || ["alternative","director"].includes(r.decision.kind));
  const [option, link] = useState("");
  const [final, finish] = useState("");
  const [note, edit] = useState("");
  const [suggestions,setSuggestions]=useState<{texts:Record<string,string>;ai:string[];source:string}>();
  const [loading,start]=useState(false);
  const [error,setError]=useState("");
  const [terms, check] = useState(false);
  const effects: Record<string, string> = {
    accept: "Соответствие подтверждено · КП и договор",
    agreed: "Урегулировано с клиентом · КП и договор",
    offer: "Предложить с отклонением · только КП, не договор",
    alternative: "Дозапрос · вне КП и договора, без отправки письма",
    confirm: "Ответ подтверждён по оригиналу · потребуется решение",
    local: option ? "С дооснащением · КП и договор: " + final : "План дооснащения · без выпуска",
    reject: "Не выполняем · вне КП и договора",
  };
  if (r.internal || r.blocked) return null;
  return (
    <details>
      <summary>Решить</summary>
      {canApprove && <button type="button" className="bhmain" onClick={()=>{
        set(kind==="director"?"":"director");
        finish(r.decision?.final||r.proposal_draft?.value||r.answer?.value||r.hint||"");edit("");link("");check(false);markDifference(false);
      }}>{kind==="director"?"К другим действиям":"Заполнить и утвердить"}</button>}
      {kind==="director"?<div className="bhmanual">
        <b>{r.name} · решение КД / ЗГД</b>
        <small>ТЗ: {r.requirement||"без ограничения"} · Завод: {r.answer?.value||"нет значения"}</small>
        {r.insight && <p className="twcheck">{r.insight.title}: {r.insight.text}</p>}
        {r.insight?.proposal && <button type="button" onClick={()=>{finish(r.insight!.proposal!);check(false);}}>Взять вариант для проверки · {r.insight.proposal}</button>}
        <label>Значение для КП {r.unit}
          <textarea rows={2} value={final} maxLength={1000} onChange={e=>{finish(e.target.value);check(false);}}/>
        </label>
        {r.hint && r.hint!==final && <button type="button" onClick={()=>{finish(r.hint);check(false);}}>Взять данные БХ: {r.hint}</button>}
        <label>Основание, если нужно
          <textarea rows={2} value={note} maxLength={2000} onChange={e=>edit(e.target.value)}/>
        </label>
        <label><input type="checkbox" checked={deviation} onChange={e=>{markDifference(e.target.checked);check(false);}}/> Предложить с отклонением</label>
        <small>Только КП. Значение попадёт в следующий запрос на подтверждение. Не заменяет ответ завода и не допускается в договор.</small>
        <label><input type="checkbox" checked={terms} onChange={e=>check(e.target.checked)}/> Утверждаю значение для предложения</label>
        <button type="button" disabled={!terms||!final.trim()||final.length>1000}
          onClick={()=>save({action:"decision",keys:[r.key],kind:"director",final,terms,note,option:deviation?"deviation":""})}>
          Утвердить для КП
        </button>
      </div>:<>
      {r.fast && !kind && <div className="bhmanual">
        <small>{r.answer?.file} · {r.designation||r.answer?.value}</small>
        <label><input type="checkbox" checked={terms} onChange={e=>check(e.target.checked)}/> В оригинале завод явно указал это значение</label>
        <button type="button" disabled={!terms} onClick={()=>save({action:"verify_accept",keys:[r.key],kind:"accept",terms:true})}>Принять в КП и договор</button>
      </div>}
      {!r.derived && !r.answer?.confirmed && !r.decision && <button type="button" onClick={()=>{set(kind==="manual"?"":"manual");edit("");check(false);link("");finish("");}}>
        {kind==="manual"?"К другим действиям":r.key.startsWith("id.")?"Указать изготовителя и марку вручную":"Указать вручную"}
      </button>}
      {kind==="manual"?<ManualFields row={r} data={data} save={save}/>:<>
      <button type="button" disabled={loading} onClick={async()=>{
        setError("");start(true);
        try {setSuggestions(await api.post(adviceUrl,{key:r.key,revision}));}
        catch(e) {setError(errorText(e));}
        finally {start(false);}
      }}>{loading?"Готовим варианты…":"ИИ · варианты ответа и комментария"}</button>
      <small>Шлюз ИИ получает название, раздел, единицу и статус. Черновики требуют проверки.</small>
      {error && <small role="alert">{error}</small>}
      {suggestions && <div>
        <small>Основание: {suggestions.source||"источник не указан"} · {r.requirement||"без ограничения"} → {r.answer?.value||"нет ответа"}</small>
        {Object.entries({tip:"Что заполнить",factory:"Вопрос заводу",alternative:"Другой вариант",client:"Клиенту",clientReview:"Клиенту · оценка отличия",comment:"Внутренний комментарий"}).filter(([k])=>suggestions.texts[k]).map(([k,title])=>
          <div key={k}><b>{title} · {suggestions.ai.includes(k)?"ИИ":"шаблон"}</b>
            <p>{suggestions.texts[k]}</p>
            <button type="button" onClick={async()=>{try {await navigator.clipboard.writeText(suggestions.texts[k]);setError("");} catch {setError("Выделите и скопируйте текст вручную.");}}}>Копировать черновик</button>
            {kind==="alternative" && ["factory","alternative"].includes(k) &&
              <button type="button" onClick={()=>edit([note,suggestions.texts[k]].filter(Boolean).join("\n"))}>Добавить в вопрос</button>}
            {k==="comment" && kind && !["alternative","confirm"].includes(kind) &&
              <button type="button" onClick={()=>edit([note,suggestions.texts[k]].filter(Boolean).join("\n"))}>Добавить в комментарий</button>}
          </div>)}
      </div>}
      <select
        aria-label="Решение"
        value={kind}
        onChange={(e) => {
          set(e.target.value);
          edit("");
          link("");
          finish("");
          check(false);
        }}
      >
        <option value="">Выберите</option>
        {!r.derived && !r.answer?.confirmed && !r.decision && <option value="manual">Указать вручную</option>}
        {!r.proposal_draft&&(r.state === "match" || r.state === "fact" || (director && r.state === "review")) && (
          <option value="accept">Подтвердить соответствие</option>
        )}
        {r.state === "verify" && r.answer?.confirmation !== "Нет / 否" && (
          <option value="confirm">Сверено с оригиналом</option>
        )}
        {!r.proposal_draft&&director && ["review", "diff"].includes(r.state) && (
          <>
            <option value="offer">Предложить отклонение</option>
            <option value="agreed">Допустить в договор после согласования</option>
          </>
        )}
        <option value="alternative">Дозапрос</option>
        {!r.key.startsWith("id.") && <option value="local">Дооснащение в РФ</option>}
        <option value="reject">Не выполняем</option>
      </select>
      {kind === "local" && director && (
        <>
          <select
            value={option}
            onChange={(e) => {
              link(e.target.value);
              finish(options[e.target.value]?.value || "");
            }}
          >
            <option value="">План · без выпуска</option>
            {Object.entries(options).map(([key, x]) => (
              <option key={key} value={key}>
                {x.name} · {x.parameter} · {x.value}
              </option>
            ))}
          </select>
          {option && <small>Итог после дооснащения: {final}</small>}
          {option && options[option]?.impact && <OptionImpact key={option+options[option].stamp} item={options[option]} url={impactUrl+option}/>}
        </>
      )}
      {(kind==="offer"||kind==="agreed")&&<>
        <label>Влияние отклонения
          <select value={level} onChange={e=>levelSet(e.target.value)}>
            <option value="">Оставить предварительную оценку</option>
            {["Незначительное","Существенное","Критичное"].map(v=><option key={v}>{v}</option>)}
          </select>
        </label>
        <label>Согласие клиента
          <select value={method} onChange={e=>methodSet(e.target.value)}>
            <option value="">{kind==="offer"?"Не зафиксировано · для КП не требуется":"Укажите способ"}</option>
            {["Устно","Переписка","Встреча","Протокол","Иное"].map(v=><option key={v}>{v}</option>)}
          </select>
        </label>
        <small>Письмо не обязательно. Укажите влияние на работу машины и основание оценки. При согласии укажите, с кем и когда договорились.</small>
      </>}
      <textarea
        placeholder={
          kind === "confirm"
            ? "Документ и страница"
            : kind === "alternative"
              ? "Вопрос заводу"
              : "Комментарий"
        }
        value={note}
        onChange={(e) => edit(e.target.value)}
      />
      {["offer", "agreed", "confirm"].includes(kind) && (
        <label>
          <input type="checkbox" checked={terms} onChange={(e) => check(e.target.checked)} />
          {kind === "offer"
            ? "Закупка допускает предложение с отклонением"
            : kind === "agreed"
              ? "Условие урегулировано с клиентом. Отдельно допускаю его в договор"
              : "Завод явно подтвердил это значение в оригинале"}
        </label>
      )}
      {kind && (
        <div className="dqEffect">
          <b>Было → Стало</b>
          <small>
            Было: {r.decision ? r.label : "Без решения"} ·{" "}
            {r.contract ? "КП и договор" : r.offer ? "Только КП" : "Без выпуска"}
          </small>
          <small>Стало: {effects[kind]}</small>
        </div>
      )}
      <button
        disabled={
          !kind ||
          (["offer", "agreed", "confirm"].includes(kind) && !terms) ||
          (kind==="agreed"&&!method) ||
          (["offer","agreed"].includes(kind)&&!!(method||level)&&!note.trim()) ||
          (["reject", "alternative", "local", "confirm"].includes(kind) && !note.trim())
        }
        title={!kind ? "Сначала выберите решение по строке" : undefined}
        onClick={() =>
          save({
            action: kind === "confirm" ? "confirm" : "decision",
            ...(["offer","agreed"].includes(kind)?{client_method:method,materiality:level}:{}),
            keys: [r.key],
            kind,
            note,
            terms,
            option,
            final: option ? final : "",
          })
        }
      >
        Сохранить
      </button>
      </>}
      </>}
    </details>
  );
}

type Props = {
  followFirst: boolean;
  downloaded: () => void;
  buffers: Map<string, DraftBuffer>;
  markDraft: (dirty: boolean) => void;
  desk: Overview;
  p: Position;
  id: string;
  base: string;
  tab: number;
  save: (b: object) => void;
  run: (task: () => Promise<unknown>, message?: string) => void;
};
function Panel({
  sourceNo,
  followFirst,
  downloaded,
  desk,
  p,
  id,
  base,
  tab,
  save,
  run,
  refresh,
  buffers,
  markDraft,
}: Props & { refresh: () => Promise<void>; sourceNo?: number }) {
  const url = base + "/" + p.id,
    d = p.data;
  const [to, send] = useState(d?.recipient || p.factory || "");
  const [maker, plant] = useState(d?.manufacturer || to);
  const [card, fill] = useState<Card>(empty);
  const choice = !d && p.intake?.draft?.makerChoice;
  const [selectedBrand, setSelectedBrand] = useState("");
  const [loadedMaker, loaded] = useState("");
  const waitingCard = !!maker && loadedMaker !== maker;
  const requiredFields = (Object.keys(titles) as (keyof Card)[]).filter((k) => !card[k]?.trim());
  const [profile, select] = useState(d?.profile || p.intake?.profile || "");
  const setupReason = buffers.size
    ? "Завершите открытый разбор перед сборкой карты."
    : !profile
      ? "Выберите исполнение машины."
      : !to
        ? "Выберите адресата запроса."
        : !maker
          ? "Выберите карточку изготовителя."
          : waitingCard
            ? "Дождитесь загрузки карточки или выберите другого изготовителя."
            : requiredFields.length
              ? "Заполните реквизиты изготовителя."
              : "";
  const cacheKey = p.id + ":" + p.revision + ":" + tab;
  const savedElsewhere = [...buffers.keys()].some((k) => k.startsWith(p.id + ":") && k !== cacheKey);
  const [file, setFile] = useState<File | undefined>(() => buffers.get(cacheKey)?.answerFile);
  const [follow, mode] = useState(() => buffers.get(cacheKey)?.follow || false);
  const [preview, review] = useState<Preview | undefined>(() => buffers.get(cacheKey)?.preview);
  const [items, draft] = useState<Item[]>(() => buffers.get(cacheKey)?.items || []);
  const [scans, setScans] = useState<Item[]>(() => buffers.get(cacheKey)?.scans || []);
  const [text, paste] = useState(() => buffers.get(cacheKey)?.text || "");
  const [files, attach] = useState<File[]>(() => buffers.get(cacheKey)?.files || []);
  const [report, reportSet] = useState(() => buffers.get(cacheKey)?.report || "");
  const [sources, keepSources] = useState<File[]>(() => buffers.get(cacheKey)?.sources || []);
  const [identity, identify] = useState<IdCheck|undefined>(() => buffers.get(cacheKey)?.identity);
  const [archive, listIncoming] = useState<Incoming[]>([]);
  const [receipt, received] = useState("");
  useEffect(() => {
    let active = true;
    if (tab === 3 && desk.editable)
      api.get<Incoming[]>(url + "/incoming").then(a => { if (active) listIncoming(a); })
        .catch(() => { if (active) received("Не удалось открыть архив исходников"); });
    return () => { active = false; };
  }, [url, tab, desk.editable]);
  useEffect(() => {
    if (tab !== 1 && tab !== 3 && tab !== 2) return;
    if (items.length || scans.length || text || files.length || file || sources.length)
      buffers.set(cacheKey, { items, scans, report, text, files, answerFile: file, follow, preview, sources, identity });
    else buffers.delete(cacheKey);
    markDraft(buffers.size > 0);
  }, [buffers, cacheKey, items, scans, text, files, report, markDraft, tab, file, follow, preview, sources, identity]);
  const [versions, history] = useState<Version[]>([]);
  const [past, read] = useState<Snapshot>();
  const [passports, suggest] = useState<Passport[]>([]);
  const [reason, note] = useState("");
  const [err, fail] = useState("");
  useEffect(() => {
    let active = true;
    fail("");
    if (tab === 2 && desk.editable) {
      fill(empty);
      loaded("");
      if (maker)
        api
          .get<Card>(base + "/factory/" + maker)
          .then((x) => {
            if (active) {
              fill(selectedBrand ? {...x,brand:selectedBrand} : x);
              loaded(maker);
            }
          })
          .catch((e) => {
            if (active) fail(errorText(e));
          });
    }
    if (tab === 5)
      api
        .get<Version[]>(url + "/history")
        .then((x) => {
          if (active) history(x);
        })
        .catch((e) => {
          if (active) fail(errorText(e));
        });
    if (tab === 4)
      api
        .get<Passport[]>(url + "/passports")
        .then((x) => {
          if (active) suggest(x);
        })
        .catch((e) => {
          if (active) fail(errorText(e));
        });
    return () => {
      active = false;
    };
  }, [url, tab, base, maker, desk.editable, selectedBrand]);
  const filtered =
    d?.rows.filter(
      (r) => !r.internal && !r.blocked && !r.key.startsWith("id.") && !(tab === 1 && r.derived),
    ) || [];
  const factories = desk.factories.map((f) => (
    <option value={f.id} key={f.id}>
      {f.name}
    </option>
  ));
  const parseInput = async (input: File[], prefix = "") => {
    const result = await api.uploadMany<{
      identity?: IdCheck;
      items: Item[];
      total: number;
      scans: Item[];
      unread: { file: string; reason: string; page?: number }[];
    }>(url + "/intake", input, {
      text,
      revision: String(p.revision),
      requirements: String(tab === 1),
    });
    draft(result.items);
    identify(result.identity);
    setScans(result.scans);
    if (result.items.length || result.scans.length) {
      paste("");
      attach([]);
    }
    reportSet(
      prefix + "Непустых строк: " +
        result.total +
        " · после объединения повторов: " +
        result.items.length +
        " · замечаний: " +
        result.unread.length +
        " " +
        result.unread
          .map((x) => x.file + (x.page ? " · стр. " + x.page : "") + ": " + x.reason)
          .join("; "),
    );
    return result.items.length > 0 || result.scans.length > 0;
  };
  const loadAnswer = (token = "", input = file) =>
    api.upload<Preview>(url + "/answer", input || null, {
      revision: String(p.revision),
      apply: token,
      follow: String(follow),
      detect: String(!token),
    });
  const readReply = async (input: File[]) => {
    if (input.length + Number(!!text.trim()) > 10 || input.some(f=>f.size > 8000000)) throw new Error("До 10 файлов по 8 МБ, включая текст");
    received("");
    reportSet("");
    identify(undefined);
    review(undefined);
    setFile(undefined);
    keepSources([...input, ...(text.trim() ? [new File([text], "Ответ завода.txt", {type:"text/plain"})] : [])]);
    if (input.length === 1 && !text.trim() && /\.xls[xm]$/i.test(input[0].name) && input[0].size <= 2000000) {
      try {
        const result = await loadAnswer("", input[0]);
        setFile(input[0]);
        mode(!!result.follow);
        review(result);
        attach([]);
        return;
      } catch (e) {
        if (!(e instanceof ApiError) || e.status !== 422 || typeof e.detail !== "string") throw e;
        if (e.message.startsWith("Нет новых ответов")) {
          reportSet("Проверка опросника: " + e.message + ". Исходник можно принять отдельно.");
          return;
        }
      }
    }
    await parseInput(input, "Разбор ответа · ");
  };
  if (tab === 5)
    return (
      <div className="bhsection">
        {err}
        <div className="bhline">
          {versions.map((v) => (
            <button
              key={v.revision}
              onClick={() => run(() => api.get<Snapshot>(url + "/history?version=" + v.revision).then(read))}
            >
              v{v.revision} · {actions[v.action]} · {v.author} · {new Date(v.at).toLocaleString("ru")}
            </button>
          ))}
        </div>
        {past?.assembly && <Changes plan={past.assembly} />}
        {past && (
          <div className="bhtable">
            {past.rows.map((r) => (
              <p key={r.key}>
                {r.name} · {r.requirement || "—"} → {r.answer?.value || "—"} · {r.label} · {r.decision?.by}{" "}
                {r.decision?.note}
              </p>
            ))}
          </div>
        )}
      </div>
    );
  if (!desk.editable) return <p>Просмотр без изменения данных.</p>;
  if (tab === 2)
    return (
      <div className="bhsection">
        {d && !p.stale && desk.editable && <FactoryFormControl key={url+p.revision} url={url} revision={p.revision} gd={desk.gd} recipient={d.recipient_name}/>}
        {d && !p.stale && d.rows.some((r) => r.warning) && (
          <section className="bhrfq">
            <h3>Проверьте перед выгрузкой · {d.rows.filter((r) => r.warning).length}</h3>
            <p>
              Сверьте с оригиналом. Исправление изменит карту для всех заводов и сбросит ответы и решения по
              этой строке. Исходное ТЗ останется в истории.
            </p>
            {d.rows
              .filter((r) => r.warning)
              .map((r) => (
                <article key={r.key} className="bhmsg">
                  <b>{[r.name, r.unit, r.section].filter(Boolean).join(" · ")}</b>
                  <p>{r.warning}</p>
                  {r.blocked && (
                    <small>
                      Конфликт профиля. Сверьте исполнение с исходной таблицей перед созданием новой редакции.
                    </small>
                  )}
                  <details>
                    <summary>Исходная строка{r.source?.file && " · " + r.source.file}</summary>
                    {r.source?.sheet} {r.source?.page && "Стр. " + r.source.page}{" "}
                    {r.source?.quote || r.original || r.requirement}
                  </details>
                  <div className="bhline">
                    <textarea
                      disabled={r.blocked}
                      aria-label={"Проверить: " + r.name}
                      value={items.find((i) => i.key === r.key)?.value ?? r.requirement}
                      maxLength={4000}
                      onChange={(e) =>
                        draft([
                          ...items.filter((i) => i.key !== r.key),
                          { key: r.key, value: e.target.value },
                        ])
                      }
                    />
                    <label>
                      <input
                        type="checkbox"
                        disabled={r.blocked}
                        checked={!!items.find((i) => i.key === r.key)?.chosen}
                        onChange={(e) =>
                          draft(
                            e.target.checked
                              ? [
                                  ...items.filter((i) => i.key !== r.key),
                                  {
                                    key: r.key,
                                    value: items.find((i) => i.key === r.key)?.value ?? r.requirement,
                                    chosen: true,
                                  },
                                ]
                              : items.filter((i) => i.key !== r.key),
                          )
                        }
                      />
                      Сверено с ТЗ
                    </label>
                  </div>
                </article>
              ))}
            <div className="bhline">
              <button
                className="bhmain"
                disabled={savedElsewhere || !items.length || items.some((i) => !i.chosen || !i.value.trim())}
                title={
                  savedElsewhere
                    ? "Завершите другой разбор этой машины"
                    : !items.length || items.some((i) => !i.chosen || !i.value.trim())
                      ? "Заполните значения и отметьте «Сверено с ТЗ»"
                      : undefined
                }
                onClick={() =>
                  save({ action: "preflight", items: items.map(({ key, value }) => ({ key, value })) })
                }
              >
                Сохранить проверенные · {items.filter((i) => i.chosen).length}
              </button>
              {!!items.length && <button onClick={() => draft([])}>Сбросить правки</button>}
            </div>
          </section>
        )}
        {d && !p.stale && (
          <FactoryRequestPreview
            followFirst={followFirst}
            downloaded={downloaded}
            key={url + ":" + p.revision}
            url={url}
            revision={p.revision}
            run={run}
            blocked={d.rows.some((r) => r.warning)}
            director={desk.director}
            items={items}
            draft={draft}
            save={save}
            pending={[1, 3].some((t) => buffers.has(p.id + ":" + p.revision + ":" + t))}
          />
        )}
        <details open={!d || p.stale}>
          <summary>{d ? "Пересобрать карту" : "Настройка запроса"}</summary>
          {choice && desk.factories.some(f=>f.id===choice.factory_id) && !maker && !to && (
            <button type="button" className="btn" onClick={()=>{
              setSelectedBrand(choice.trademark); send(choice.factory_id); plant(choice.factory_id);
            }}>Подставить из модели: {[choice.factory,choice.trademark].filter(Boolean).join(" · ")}</button>
          )}
          {!d && (
            <p>
              {p.intake?.count || 0} требований из таблицы.{" "}
              {p.intake?.profile && "Исполнение предложено по описанию машины. "}
              {!!p.intake?.warnings.length &&
                "После создания карты проверьте строки: " + p.intake.warnings.length + ". "}
              Письмо не отправляется.
            </p>
          )}
          <div className="bhgrid">
            <label>
              Исполнение
              <select value={profile} onChange={(e) => select(e.target.value)}>
                <option value="">Выберите исполнение</option>
                {Object.entries(desk.profiles).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Адресат
              <select
                value={to}
                onChange={(e) => {
                  send(e.target.value);
                  if (maker !== e.target.value) setSelectedBrand("");
                  plant(e.target.value);
                }}
              >
                <option value="">Выберите</option>
                {factories}
              </select>
            </label>
            <label>
              Карточка изготовителя
              <select value={maker} onChange={(e) => {setSelectedBrand("");plant(e.target.value);}}>
                <option value="">Выберите</option>
                {factories}
              </select>
            </label>
            {(Object.keys(titles) as (keyof Card)[]).map((k) => (
              <label key={k}>
                {titles[k]}
                <input
                  disabled={!maker || waitingCard}
                  value={card[k] || ""}
                  onChange={(e) => fill({ ...card, [k]: e.target.value })}
                />
              </label>
            ))}
          </div>
          {err && <p>{err}</p>}
          {waitingCard && !err && <p role="status">Загружаем карточку изготовителя…</p>}
          {!!maker && !waitingCard && !!requiredFields.length && (
            <p>Заполните: {requiredFields.map((k) => titles[k]).join(", ")}.</p>
          )}
          {d && (
            <p>
              При пересборке из исходной таблицы прежние правки, ответы и визы останутся только в истории.
            </p>
          )}
          {setupReason && <p role="status">{setupReason}</p>}
          {sourceNo !== undefined && (
            <p>Из очереди: строка № {sourceNo}. Предпросмотр откроется на этой строке.</p>
          )}
          <CardAssembly
            sourceNo={sourceNo}
            url={url}
            model={p.model}
            revision={p.revision}
            disabled={setupReason}
            refresh={refresh}
            config={{
              profile,
              recipient: to,
              manufacturer: maker,
              details: { maker: card.maker, brand: card.brand, country: card.country, site: card.site },
            }}
          />
        </details>
      </div>
    );
  if (!d) return null;
  if (tab === 0)
    return (
      <div className="bhsection">
        <b>
          {desk.profiles[d.profile]} · {d.recipient_name}
        </b>{" "}
        · ТЗ R{d.edition} · Ответы {d.round} · v{p.revision}
        {d.candidate.site && (
          <div className="bhmsg">
            Изменение площадки · {d.candidate.maker} · {d.candidate.country} · {d.candidate.site} · Требуется
            ЗГД
            {desk.gd && (
              <div className="bhline">
                <button onClick={() => save({ action: "site", kind: "approve" })}>
                  Подтвердить в карточке
                </button>
                <input placeholder="Причина возврата" value={reason} onChange={(e) => note(e.target.value)} />
                <button onClick={() => save({ action: "site", kind: "return", note: reason })}>
                  Вернуть
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    );
  if (tab === 4)
    return <Knowledge data={passports} rows={d.rows} labels={stateName} error={err} save={save} />;
  return (
    <div className="bhsection">
      <details open={tab === 1 ? !items.length && !scans.length : !preview && !items.length && !scans.length}>
        <summary>
          {tab === 1
            ? "Вставить письмо или разобрать пакет файлов"
            : "Загрузить ответ завода"}
        </summary>
        <p>Word (.doc и .docx), Excel, CSV, PDF, сканы, текст или письмо EML. До 10 файлов по 8 МБ. Разбор локальный, без отправки и сохранения.</p>
        {tab === 3 && <p>Основной опросник, дозапрос или другой формат определяются автоматически. Загружайте материалы одной машины. Вложения письма добавьте отдельными файлами.</p>}
        <textarea
          className="bhfull"
          rows={4}
          disabled={tab === 3 && !!(preview || items.length || scans.length || sources.length)}
          value={text}
          onChange={(e) => paste(e.target.value)}
          placeholder={tab === 3 ? "Вставьте ответ из письма, таблицы или чата" : "Ширина: не более 2350 мм"}
        />
        <input
          type="file"
          multiple
          disabled={tab === 3 && !!(preview || items.length || scans.length || sources.length)}
          accept=".doc,.docx,.xlsx,.xlsm,.xls,.csv,.txt,.pdf,.eml,.jpg,.jpeg,.png,.tif,.tiff,.webp"
          onChange={(e) => {
            const selected = Array.from(e.target.files || []);
            if (tab === 3 && selected.length) run(() => readReply(selected));
            else attach(selected);
            e.target.value = "";
          }}
        />
        {!!files.length && <p>К разбору: {files.map((f) => f.name).join(", ")}</p>}
        <button
          disabled={(!text.trim() && !files.length) || items.length > 0 || scans.length > 0 || !!preview || !!sources.length}
          title={
            items.length || scans.length
              ? "Сначала завершите текущий разбор"
              : !text.trim() && !files.length
                ? "Вставьте текст или выберите файл"
                : undefined
          }
          onClick={() =>
            run(async () => {
              if (tab === 3) await readReply(files);
              else await parseInput(files);
            })
          }
        >
          Разобрать по строкам
        </button>
        <p>PDF и фото читаются локально. Сверяйте цифры и единицы с оригиналом. До 15 страниц на файл.</p>
      </details>
      {tab === 3 && <>
        {!!sources.length && <div className="bhline">
          <b>{sources.map(f=>f.name).join(", ")}</b>
          <button disabled={!!savedElsewhere} onClick={()=>run(async()=>{
            const result = await api.uploadMany<{saved:number;duplicates:number}>(url+"/incoming",sources,{revision:String(p.revision)});
            received("В карте: "+result.saved+" · уже были: "+result.duplicates+". Характеристики и визы не изменены.");
            keepSources([]);
            listIncoming(await api.get<Incoming[]>(url+"/incoming"));
          })}>Принять исходник в карту</button>
        </div>}
        {!!(sources.length || items.length || scans.length || preview || report) && <button onClick={async()=>{
          if ((items.length || scans.length || preview || sources.length) && !await askConfirm("Закрыть текущий разбор? Несохранённый выбор будет потерян. Принятые исходники останутся в карте.", {ok:"Закрыть разбор"})) return;
          keepSources([]); review(undefined); setFile(undefined); draft([]); setScans([]); attach([]); paste(""); identify(undefined); reportSet("");
        }}>Закрыть разбор</button>}
        {receipt && <p role="status">{receipt}</p>}
        {!!archive.length && <details><summary>Входящие от завода · {archive.length}</summary>
          {archive.map(a=><p key={a.id}>
            <button onClick={()=>run(()=>api.download(a.url,a.name))}>{a.name}</button> · {new Date(a.at).toLocaleString("ru")} · {a.comment}{" "}
            <button disabled={!!(sources.length || preview || items.length || scans.length || text.trim())}
              onClick={()=>run(async()=>{
                const dev = getDevUser();
                const result = await fetch(a.url, { credentials:"include", headers:dev ? {"X-Dev-User":dev} : {} });
                if(!result.ok) throw new Error(result.status===403 ? "Для повторного разбора нужно право скачивания файла" : "Не удалось получить исходник");
                await readReply([new File([await result.blob()],a.name)]);
                keepSources([]);
                received("Разбор из архива · "+a.name);
              })}>Разобрать повторно</button>
          </p>)}
        </details>}
        {identity && <p className="bhmsg">Позиция: {p.model} · В ответе: {identity.declared.join(", ") || "модель не определена"}. {identity.warning || "Перед переносом сверьте исполнение."}</p>}
        {!!d.supplemental?.length && <details><summary>Дополнительно от завода · {d.supplemental.length} · без подтверждения</summary>
          {d.supplemental.map((x,i)=><p key={i}>{x.name}: {x.value} · {x.file} · {x.quote}</p>)}
        </details>}
      </>}
      {report && <p className="bhmsg">{report}</p>}
      {scans.length > 0 && (
        <details open>
          <summary>Сканы · {scans.length} фрагм. · требуется сверка</summary>
          <p>
            Выделите текст в поле, чтобы добавить только нужную часть. Сначала проверьте заказчика и модель.
            После разбора отметьте фрагмент проверенным.
          </p>
          {scans.map((scan, i) => (
            <details key={scan.file + ":" + i}>
              <summary>
                {scan.file} · {scan.name}
              </summary>
              {scan.image && <>
                <p>Числа OCR без привязки к размерам. Сверьте точку измерения по чертежу.</p>
                {scan.checks?.map(note=><p key={note} className="twcheck">{note}</p>)}
                <div className="tgDrawing" tabIndex={0} aria-label="Чертёж с прокруткой"><img alt={scan.file} src={"data:image/jpeg;base64,"+scan.image} /></div>
              </>}
              <textarea className="bhfull" readOnly rows={scan.image?3:10} value={scan.value} />
              <div className="bhline">
                <button
                  onClick={(e) => {
                    const input = e.currentTarget.parentElement
                      ?.previousElementSibling as HTMLTextAreaElement;
                    const quote = input.value.slice(input.selectionStart, input.selectionEnd).trim();
                    if (quote && items.length < 500)
                      draft([
                        ...items,
                        { value: quote, quote, file: scan.file, method: "scan", fromScan: true },
                      ]);
                    else reportSet("Сначала выделите фрагмент текста на странице.");
                  }}
                >
                  Добавить выделенное
                </button>
                <button onClick={() => setScans(scans.filter((_, idx) => idx !== i))}>
                  Фрагмент проверен
                </button>
              </div>
              {!!scan.lines?.length && (
                <div className="bhscanrows">
                  <strong>Строки с числами · {scan.lines.length}</strong>
                  {tab === 3 && <button disabled={items.length >= 500} onClick={()=>draft([...items, ...(scan.lines || [])
                    .filter(line=>!items.some(x=>x.file===line.file && x.quote===line.quote))
                    .map(line=>({...line,fromScan:true}))].slice(0,500))}>Добавить строки фрагмента на проверку</button>}
                  <p>
                    Это черновики, не полный перечень. Сверьте с оригиналом также условия без чисел. Ошибочные
                    единицы не исправляются автоматически.
                  </p>
                  {scan.lines.map((line, n) => {
                    const added = items.some((x) => x.file === line.file && x.quote === line.quote);
                    return (
                      <div className="bhline" key={n}>
                        <span>{line.quote}</span>
                        <button
                          disabled={added || items.length >= 500}
                          onClick={() => draft([...items, { ...line, fromScan: true }])}
                        >
                          {added ? "В очереди" : "На проверку"}
                        </button>
                      </div>
                    );
                  })}
                </div>
              )}
            </details>
          ))}
        </details>
      )}
      {tab === 1 ? (
        <>
          <BriefReview items={items} rows={d.rows} draft={draft} model={p.model} />
          {!items.length && !scans.length && (
            <details>
              <summary>Дополнительно: разбор файла через ИИ CRM</summary>
              <SpecAi
                dealId={id}
                rows={filtered.map((r) => ({ ...r, current: r.requirement }))}
                onApply={(req, extra) => draft([...req, ...extra].map((v) => ({ ...v, method: "ai" })))}
              />
            </details>
          )}
          {!items.length &&
            !scans.length &&
            filtered
              .filter((r) => !!r.parts?.length)
              .map((r) => (
                <details key={r.key}>
                  <summary>
                    Составное условие · {r.name} · {r.parts?.length} частей
                  </summary>
                  <ol>
                    {r.parts?.map((part, i) => (
                      <li key={i}>{part}</li>
                    ))}
                  </ol>
                  <p>
                    В новой версии каждая строка потребует отдельного ответа. Исходник останется в истории.
                    Проверьте переносы строк до разделения.
                  </p>
                  <button onClick={() => save({ action: "split", keys: [r.key] })}>
                    Разделить на {r.parts?.length} условий
                  </button>
                </details>
              ))}
          <RequirementQueue
            rows={filtered}
            items={items}
            draft={draft}
            run={run}
            url={url}
            revision={p.revision}
            save={save}
            pending={!!scans.length}
          />
        </>
      ) : (
        <>
          {preview && <h3>{preview.follow ? "Наш дозапрос" : "Наш основной опросник"} · {file?.name}</h3>}
          {preview && (
            <>
              {preview.summary && <p role="status">Всего: {preview.summary.total} · впервые: {preview.summary.added} · изменено: {preview.summary.changed} · без изменений: {preview.summary.same} · без ответа: {preview.summary.blank} · сохранено прежних вместо пустых: {preview.summary.retained}</p>}
              <div className="bhtable">
                {preview.changes.map((x) => (
                  <p key={x.key}>
                    {x.name} · {x.previous || "—"} → {x.answer.value || x.answer.confirmation} · {x.prior === "diff" && x.state === "match" ? "Отклонение устранено" : stateName[x.state]} ·{" "}
                    {x.answer.evidence}
                  </p>
                ))}
              </div>
              <button
                className="bhmain"
                disabled={savedElsewhere || !!items.length || !!text || !!scans.length || !!files.length}
                title={
                  savedElsewhere || items.length || text || scans.length || files.length
                    ? "Завершите разбор свободного ответа и других файлов"
                    : undefined
                }
                onClick={() =>
                  run(async () => {
                    await loadAnswer(preview.token);
                    buffers.delete(cacheKey);
                    markDraft(buffers.size > 0);
                    await refresh();
                  }, "Ответы сохранены")
                }
              >
                Применить {preview.changes.length} ответов и снять их прежние визы
              </button>
            </>
          )}
          {!items.length && !file && !scans.length && !text && !files.length && (
            <details>
              <summary>Дополнительно: сопоставление с ИИ</summary>
              <FactoryAi
                dealId={id}
                rows={filtered.map((r) => ({ ...r, current: r.answer?.value || "" }))}
                onApply={draft}
              />
            </details>
          )}
        </>
      )}
      {tab === 3 && (
        <FreeAnswer
          url={url}
          revision={p.revision}
          run={run}
          existing={d.supplemental}
          warning={identity?.warning}
          rows={d.rows}
          items={items}
          draft={draft}
          save={save}
          pending={!!file || !!scans.length || savedElsewhere || !!text.trim() || !!files.length}
          recipient={d.recipient_name}
        />
      )}
    </div>
  );
}
