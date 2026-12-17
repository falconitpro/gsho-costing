import {
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type MutableRefObject,
} from "react";
import type { Position, GridRow, Overview } from "./TechnicalFlow";
import FactorySession, { type Session } from "./FactorySession";
import { api } from "../api";

type Edit = {
  key: string;
  factory?: string;
  proposal?: string;
  confirm?: string;
  defer?: boolean;
};
type Entry = { pid: string; revision: number; edit: Edit };
type Item = { p: Position; r: GridRow };
type Run = (task: () => Promise<unknown>, message: string) => Promise<void>;
const preference = "bh.tech.grid.compact";
const via = {
  phone: "Телефон",
  message: "Переписка",
  document: "Документ",
  meeting: "Встреча",
};
const idOf = (p: Position, r: GridRow) =>
  JSON.stringify([p.id, p.revision, r.key]);

type Batch = {
  pid: string;
  revision: number;
  edits: Edit[];
  call?: string;
  contact?: string;
  bulk?: boolean;
  reviewed?: boolean;
  document?: string;
  source_id?: string;
};
type Undo = { pid: string; revision: number; keys: string[] }[];
export function useGrid(
  base: string,
  run: Run,
  reload: () => Promise<void>,
  update: (d: Overview) => void,
  lock: MutableRefObject<boolean>,
  busy: boolean,
  desk?: Overview,
) {
  const [dense, setCompact] = useState(() => {
    try {
      return localStorage.getItem(preference) === "1";
    } catch {
      return false;
    }
  });
  const [call, session] = useState<Session>();
  const compact = !!call || dense;
  const [undo, setUndo] = useState<Undo>([]);
  const [saving, writing] = useState(false);
  const [warning, warn] = useState("");
  const [saved, stamp] = useState("");
  const [pause, hold] = useState(false);
  const [channel, setChannel] = useState<keyof typeof via>("phone");
  const [pending, setPending] = useState<Record<string, Entry>>({});
  const [selected, select] = useState<Set<string>>(new Set());
  const count = Object.keys(pending).length;
  const canUndo =
    undo.length > 0 &&
    undo.every((g) =>
      desk?.positions.some(
        (p) => p.id === g.pid && p.revision === g.revision && !p.stale,
      ),
    );
  function revert() {
    if (!canUndo || count || saving) return;
    return run(async () => {
      await api.post(base + "/batch/undo-grid", undo);
      setUndo([]);
      stamp("");
      select(new Set());
      await reload();
    }, "Последняя запись отменена новой версией");
  }
  function remembered(groups: Batch[]) {
    setUndo(
      groups.map((g) => ({
        pid: g.pid,
        revision: g.revision + 1,
        keys: g.edits.map((e) => e.key),
      })),
    );
    stamp(new Date().toLocaleTimeString("ru-RU"));
  }
  function groupsFor(entries: Record<string, Entry>) {
    const groups = new Map<string, Batch>();
    for (const { pid, revision, edit } of Object.values(entries)) {
      const g: Batch = groups.get(pid) || {
        pid,
        revision,
        edits: [],
        ...(call?.pid === pid ? { call: call.id, contact: call.contact } : {}),
      };
      if (g.revision !== revision)
        throw new Error("Правки относятся к разным версиям");
      g.edits.push(edit);
      groups.set(pid, g);
    }
    return Array.from(groups.values());
  }
  const saveRef = useRef<() => void>(() => {});
  useEffect(() => {
    saveRef.current = async () => {
      if (lock.current || saving || !count || warning || pause) return;
      lock.current = true;
      writing(true);
      try {
        const groups = groupsFor(pending);
        await api.post(base + "/batch/grid", groups);
        const fresh = await api.get<Overview>(base);
        if (
          !groups.every((g) =>
            fresh.positions.some(
              (p) =>
                p.id === g.pid && p.revision === g.revision + 1 && !p.stale,
            ),
          )
        ) {
          throw new Error(
            "После сохранения карта изменилась. Сверьте последнюю версию.",
          );
        }
        setPending((latest) => {
          const kept: Record<string, Entry> = {};
          for (const [id, entry] of Object.entries(latest)) {
            if (pending[id] === entry) continue;
            const p = fresh.positions.find((x) => x.id === entry.pid);
            const r = p?.data?.rows.find((x) => x.key === entry.edit.key);
            if (!p || !r || !groups.some((g) => g.pid === p.id)) {
              kept[id] = entry;
              continue;
            }
            const edit = { ...entry.edit };
            if (edit.factory?.trim() === r.answer?.value) delete edit.factory;
            if (edit.proposal === pending[id]?.edit.proposal)
              delete edit.proposal;
            if (edit.factory !== undefined || edit.proposal !== undefined)
              kept[idOf(p, r)] = { ...entry, revision: p.revision, edit };
          }
          return kept;
        });
        update(fresh);
        select(new Set());
        remembered(groups);
      } catch (e) {
        warn(e instanceof Error ? e.message : "Не удалось сохранить правки");
      } finally {
        lock.current = false;
        writing(false);
      }
    };
  });
  useEffect(() => {
    if (!count || busy || saving || pause || warning) return;
    const timer = setTimeout(() => saveRef.current(), 1400);
    return () => clearTimeout(timer);
  }, [pending, busy, saving, pause, warning, count]);
  function entry(p: Position, r: GridRow): Entry {
    return (
      pending[idOf(p, r)] || {
        pid: p.id,
        revision: p.revision,
        edit: { key: r.key },
      }
    );
  }
  function change(
    p: Position,
    r: GridRow,
    field: "factory" | "proposal",
    value: string,
    original: string,
  ) {
    const id = idOf(p, r),
      current = entry(p, r),
      edit = { ...current.edit };
    warn("");
    if (value === original && !saving) delete edit[field];
    else edit[field] = value;
    const next = { ...pending };
    if (Object.keys(edit).length === 1) delete next[id];
    else next[id] = { ...current, edit };
    setPending(next);
  }
  function commit(confirm?: Item, defer = false) {
    if (saving) return;
    const entries = { ...pending };
    if (confirm) {
      const { p, r } = confirm,
        current = entry(p, r);
      entries[idOf(p, r)] = {
        ...current,
        edit: {
          ...current.edit,
          ...(defer ? { defer: true } : { confirm: call ? "phone" : channel }),
        },
      };
    }
    return run(
      async () => {
        const groups = groupsFor(entries);
        if (!groups.length) return;
        await api.post(base + "/batch/grid", groups);
        remembered(groups);
        warn("");
        setPending({});
        select(new Set());
        await reload();
      },
      defer
        ? "Отложено до уточнения"
        : confirm
          ? "Ответ завода подтверждён · " + via[call ? "phone" : channel]
          : "Изменения сохранены · " + count,
    );
  }
  function move(e: KeyboardEvent<HTMLTextAreaElement>, field: string) {
    if (e.nativeEvent.isComposing) return;
    if (e.key === "Tab" && !e.ctrlKey && !e.metaKey && !e.altKey) {
      const cells = Array.from(
        e.currentTarget
          .closest("table")!
          .querySelectorAll<HTMLTextAreaElement>("textarea[data-grid]"),
      );
      const next =
        cells[cells.indexOf(e.currentTarget) + (e.shiftKey ? -1 : 1)];
      if (next) {
        e.preventDefault();
        next.focus();
        next.select();
      }
      return;
    }
    if (e.key !== "Enter" || e.shiftKey) return;
    e.preventDefault();
    if (e.ctrlKey || e.metaKey) {
      commit();
      return;
    }
    const inputs = Array.from(
      e.currentTarget
        .closest("table")!
        .querySelectorAll<HTMLTextAreaElement>(
          'textarea[data-grid="' + field + '"]',
        ),
    );
    const next = inputs[inputs.indexOf(e.currentTarget) + 1];
    if (next) {
      next.focus();
      next.select();
    } else if (count) commit();
  }
  function choose(items: Item[], on: boolean) {
    const next = new Set(selected);
    for (const { p, r } of items) {
      const k = idOf(p, r);
      if (on) next.add(k);
      else next.delete(k);
    }
    select(next);
  }
  const picked = ({ p, r }: Item) => selected.has(idOf(p, r));
  return {
    count,
    canUndo,revert,
    applyGroup(p:Position,rows:GridRow[],kind:"source"|"facts"|"match"){
      if(!desk?.editable||busy||saving||count||call||p.stale||!rows.length)return;
      const keys=rows.map(r=>r.key);
      const change={pid:p.id,revision:p.revision,keys};
      return run(async()=>{
        if(kind==="source"){
          await api.post(base+"/batch/grid",[{pid:p.id,revision:p.revision,bulk:true,reviewed:true,
            document:rows[0].document,source_id:rows[0].source_group,edits:keys.map(key=>({key,confirm:"document"}))}]);
        }else{
          await api.post(base+"/batch/accept",[{...change,facts:kind==="facts"}]);
        }
        setUndo([{...change,revision:p.revision+1}]);
        select(new Set());
        await reload();
      },(kind==="source"?"Подтверждено по документу, без допуска в КП: ":kind==="facts"?"Принято параметров без предела ТЗ: ":"Принято совпадений: ")+keys.length);
    },
    saveProposals(p:Position,edits:{key:string;proposal:string}[]){
      if(busy||saving||count||call||!desk?.editable||p.stale||!edits.length)return;
      if(edits.some(e=>!p.data?.rows.some(r=>r.key===e.key&&!r.derived&&!r.internal&&!r.blocked&&!r.decision&&!r.proposal_draft&&!r.dependency_review)))return;
      const groups:Batch[]=[{pid:p.id,revision:p.revision,edits:edits.map(({key,proposal})=>({key,proposal}))}];
      return run(async()=>{
        await api.post(base+"/batch/grid",groups);
        remembered(groups);
        await reload();
      },"Исполнение перенесено в черновик КП. Подтверждения не изменены.");
    },
    compact,
    picked,
    choose,
    clear: () => select(new Set()),
    call,
    saving,
    session: (
      p: Position | undefined,
      visible: GridRow[],
      section: string,
      filter: (name: string) => void,
    ) => (
      <FactorySession
        key={p?.id}
        position={p}
        visible={visible}
        section={section}
        call={call}
        setCall={session}
        disabled={!!count || saving || busy}
        filter={filter}
        channel={call ? "phone" : channel}
        submit={(rows, document) => {
          if (!p || count || saving) return;
          const g: Batch = {
            pid: p.id,
            revision: p.revision,
            bulk: true,
            reviewed: true,
            document,
            source_id: !call && channel==="document" ? rows[0]?.source_group : undefined,
            call: call?.id,
            contact: call?.contact,
            edits: rows.map((r) => ({
              key: r.key,
              confirm: call ? "phone" : channel,
            })),
          };
          return run(
            async () => {
              await api.post(base + "/batch/grid", [g]);
              remembered([g]);
              select(new Set());
              await reload();
            },
            "Подтверждено заводом: " + rows.length + " · без решения по КП",
          );
        }}
      />
    ),
    dirty: (p: Position, r: GridRow) => entry(p, r).edit.factory !== undefined,
    controls: (editable: boolean, workspace=false) => (
      <div
        className="bhline tgControls"
        onKeyDown={(e) => {
          if (
            editable &&
            canUndo &&
            !count &&
            !busy &&
            !saving &&
            !e.repeat &&
            (e.ctrlKey || e.metaKey) &&
            !e.altKey &&
            !e.shiftKey &&
            e.key.toLowerCase() === "z" &&
            e.target instanceof HTMLButtonElement
          ) {
            e.preventDefault();
            revert();
          }
        }}
      >
        {!workspace&&<label>
          <input
            type="checkbox"
            role="switch"
            checked={compact}
            disabled={!!call}
            onChange={(e) => {
              setCompact(e.target.checked);
              try {
                localStorage.setItem(preference, e.target.checked ? "1" : "0");
              } catch {
                /* Session only */
              }
            }}
          />{" "}
          Компактный режим
        </label>}
        {editable && !call && (
          <label>
            Источник подтверждения{" "}
            <select
              value={channel}
              onChange={(e) => setChannel(e.target.value as keyof typeof via)}
            >
              {Object.entries(via).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
        )}
        {editable && !compact && !workspace && (
          <small>
            Enter ↓ · Shift + Enter перенос строки · Ctrl / ⌘ + Enter сохранить
          </small>
        )}
        {editable && saved && !count && (
          <small role="status">Сохранено {saved}</small>
        )}
        {editable && canUndo && !count && (
          <button
            type="button"
            title="Ctrl / ⌘ + Z на панели таблицы"
            onClick={revert}
          >
            Отменить последнюю запись · строк:{" "}
            {undo.reduce((s, g) => s + g.keys.length, 0)}
          </button>
        )}
      </div>
    ),
    bar: count > 0 && (
      <div className="bhline tgSave">
        <b>Изменено строк: {count}</b>
        <button
          type="button"
          className="bhmain"
          disabled={saving}
          onClick={() => commit()}
        >
          {saving ? "Сохраняем…" : "Сохранить сейчас"}
        </button>
        <button
          type="button"
          disabled={saving}
          onClick={() => {
            setPending({});
            warn("");
          }}
        >
          Отменить правки
        </button>
        {warning ? (
          <strong role="alert">Автосохранение остановлено: {warning}</strong>
        ) : (
          <small>Автосохранение · без подтверждения и утверждения</small>
        )}
      </div>
    ),
    cell: (
      p: Position,
      r: GridRow,
      field: "factory" | "proposal",
      editable: boolean,
      director: boolean,
      workspace=false,
    ) => {
      const factory = field === "factory",
        edit = entry(p, r).edit,
        a = r.answer;
      const answer = edit.factory ?? a?.value ?? "";
      const excluded = r.internal || r.blocked;
      const original = factory
        ? a?.value || ""
        : r.decision?.final ||
          r.proposal_draft?.value ||
          (edit.factory === undefined && r.concise) ||
          answer;
      const value = edit[field] ?? original;
      const writable =
        editable &&
        !excluded &&
        (!r.decision || (factory && r.decision.kind === "alternative")) &&
        (factory || !r.derived);
      const confirmed = a?.confirmed && edit.factory === undefined;
      const canConfirm =
        editable &&
        !excluded &&
        answer.trim() &&
        !confirmed &&
        (!r.decision ||
          (r.decision.kind === "director" && director) ||
          (r.decision.kind === "alternative" && edit.factory !== undefined)) &&
        (edit.factory !== undefined ||
          (a?.confirmation !== "Нет / 否" &&
            r.preliminary?.result !== "variants"));
      const custom =
        edit.proposal !== undefined
          ? !!edit.proposal && edit.proposal !== answer
          : !!r.proposal_draft;
      return (
        <>
          {writable ? (
            <textarea
              data-grid={field}
              aria-label={
                (factory ? "Ответ завода: " : "Предлагаем в КП: ") + r.name
              }
              maxLength={factory ? 4000 : 1000}
              placeholder={factory ? "Ввести ответ" : "Ввести для КП"}
              rows={workspace || compact ? 1 : 2}
              title={workspace?value:undefined}
              value={value}
              onCompositionStart={() => hold(true)}
              onCompositionEnd={() => hold(false)}
              onKeyDown={(e) => {
                if (
                  e.altKey &&
                  e.key === "Enter" &&
                  factory &&
                  canConfirm &&
                  !e.nativeEvent.isComposing
                ) {
                  e.preventDefault();
                  commit({ p, r });
                  return;
                }
                move(e, field);
              }}
              onChange={(e) => change(p, r, field, e.target.value, original)}
            />
          ) : (
            <span>{excluded && !factory ? "—" : value || "—"}</span>
          )}
          {factory ? (
            <>
              {canConfirm ? (
                <button
                  type="button"
                  className="tgConfirm"
                  disabled={saving || (count > 0 && !pending[idOf(p, r)])}
                  title={"Alt + Enter · " + via[call ? "phone" : channel]}
                  onClick={() => commit({ p, r })}
                >
                  {r.decision?.kind === "director"
                    ? "Подтвердить и снять решение КП"
                    : count
                      ? "Сохранить правки и подтвердить строку"
                      : "Подтвердить"}{" "}
                  · {via[call ? "phone" : channel]}
                </button>
              ) : (
                !excluded && (!workspace||!!answer||a?.confirmation==="Нет / 否") && (
                  <small data-confirmed={!!confirmed}>
                    {confirmed
                      ? "Подтверждено" +
                        (a?.checked_via ? " · " + a.checked_via : "")
                      : a?.confirmation === "Нет / 否"
                        ? "Завод не подтвердил"
                        : answer
                          ? "Не подтверждено"
                          : "Нет ответа"}
                  </small>
                )
              )}
              {call?.pid === p.id &&
                !excluded &&
                !r.decision &&
                !confirmed &&
                editable && (
                  <button
                    className="tgConfirm"
                    disabled={!!count || saving || !!r.follow_call}
                    type="button"
                    onClick={() => commit({ p, r }, true)}
                  >
                    {r.follow_call ? "На уточнении" : "Уточнят позже"}
                  </button>
                )}
            </>
          ) : (
            !excluded && (!workspace||r.offer||r.decision||custom||edit.proposal==="") && (
              <small>
                {r.offer
                  ? "Принято в КП"
                  : r.decision
                    ? "Вне КП"
                    : custom
                      ? "Черновик БХ"
                      : edit.proposal === ""
                        ? "Вернётся ответ завода"
                        : answer
                          ? "По ответу завода · проект"
                          : "Нет значения"}
                {r.insight?.proposal &&
                  writable &&
                  !custom &&
                  edit.factory === undefined && (
                    <button
                      className="tgConfirm"
                      type="button"
                      onClick={() =>
                        change(p, r, "proposal", r.insight!.proposal!, original)
                      }
                    >
                      В черновик: {r.insight.proposal}
                    </button>
                  )}
                {r.proposal_draft && writable && (
                  <button
                    type="button"
                    className="tgConfirm"
                    onClick={() => change(p, r, "proposal", "", original)}
                  >
                    Сбросить черновик
                  </button>
                )}
              </small>
            )
          )}
        </>
      );
    },
  };
}
