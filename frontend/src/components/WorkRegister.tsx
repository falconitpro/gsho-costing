import { useState, useEffect } from "react";
import { api, fmtDate } from "../api";
import type { Meta } from "../pages/OfficePage";
import { base, names, type RefItem } from "./WorkLinks";
import { confirmLeave } from "../unsaved";

type Row = {
  id: string;
  subject: string;
  number: string;
  kind_title: string;
  urgent: boolean;
  created_at: string;
  author: string;
  counterparty: string;
  status_title: string;
};
type Results = { items: Row[]; more: boolean; create: boolean };
const url = "/api/office/work/register?";
const office = "/office?t=internal";
export function LinkedWork({ obj }: { obj: string }) {
  const [data, show] = useState<Results>();
  const [error, fail] = useState("");
  useEffect(() => {
    let active = true;
    show(undefined);
    fail("");
    api
      .get<Results>(url + new URLSearchParams({ obj, compact: "true" }))
      .then((r) => {
        if (active) show(r);
      })
      .catch((e) => {
        if (active && e.status !== 404) fail(e.message);
      });
    return () => {
      active = false;
    };
  }, [obj]);
  if (!data) return error ? <div role="alert">{error}</div> : null;
  const link = office + "&obj=" + encodeURIComponent(obj);
  return (
    <div className="poa-section">
      <div className="row">
        <b>Внутренние документы</b>{" "}
        {data.create && <a href={office + "&from=" + encodeURIComponent(obj)}>+ Создать документ</a>}
        <a href={link}>Открыть реестр</a>
      </div>
      {!data.items.length && <div className="muted">Нет доступных документов</div>}
      {data.items.map((d) => (
        <div key={d.id}>
          <a href={link + "&doc=" + d.id}>
            {d.number} · {d.subject || d.kind_title}
          </a>{" "}
          · {d.status_title}
        </div>
      ))}
    </div>
  );
}

const views = {
  "": "Все доступные",
  mine: "Мои",
  draft: "Черновики",
  approve: "Мне на согласование",
  returned: "На доработке",
  control: "На контроле",
};
export function WorkRegister({
  meta,
  obj,
  refresh,
  open,
  create,
}: {
  meta: Meta;
  obj: string;
  refresh: number;
  open: (id: string) => void;
  create: () => void;
}) {
  const [types, setTypes] = useState<{ id: string; name: string }[]>([]);
  const [filters, set] = useState<Record<string, string>>({ obj });
  const [dirty, search] = useState("");
  const [data, show] = useState<Results>();
  const [err, fail] = useState("");
  const [kind, choose] = useState("contract");
  const [term, type] = useState("");
  const [choices, list] = useState<RefItem[]>([]);
  const [label, describe] = useState("");
  const update = (k: string, v: string) => set((old) => ({ ...old, [k]: v, offset: "0" }));
  useEffect(() => {
    api
      .get<typeof types>("/api/office/work/types")
      .then(setTypes)
      .catch((e) => fail(e.message));
  }, []);
  useEffect(() => {
    let active = true;
    fail("");
    show(undefined);
    const params = new URLSearchParams(Object.entries(filters).filter(([, v]) => !!v));
    api
      .get<Results>(url + params)
      .then((r) => {
        if (active) show(r);
      })
      .catch((e) => {
        if (active) fail(e.message);
      });
    return () => {
      active = false;
    };
  }, [filters, refresh]);
  useEffect(() => {
    if (!filters.obj) {
      describe("");
      return;
    }
    const [k, oid] = filters.obj.split(":");
    let active = true;
    api
      .get<{ links: RefItem[] }>(base + new URLSearchParams({ kind: k, oid }))
      .then((r) => {
        if (active) describe(r.links[0].label);
      })
      .catch((e) => {
        if (active) fail(e.message);
      });
    return () => {
      active = false;
    };
  }, [filters.obj]);
  const offset = Number(filters.offset || 0);
  const people = meta.users.map((u) => (
    <option key={u.id} value={u.id}>
      {u.name}
    </option>
  ));
  return (
    <div>
      <div className="office-bar">
        <input
          type="search"
          value={dirty}
          placeholder="Номер, тема, текст, файл"
          onChange={(e) => search(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") update("q", dirty);
          }}
        />
        <button className="btn ghost" onClick={() => update("q", dirty)}>
          Найти
        </button>
        <select aria-label="Вид" value={filters.kind || ""} onChange={(e) => update("kind", e.target.value)}>
          <option value="">Все виды</option>
          {types.map((x) => (
            <option key={x.id} value={x.id}>
              {x.name}
            </option>
          ))}
        </select>
        <select aria-label="Статус" value={filters.status || ""} onChange={(e) => update("status", e.target.value)}>
          <option value="">Все статусы</option>
          {Object.entries(meta.statuses).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
        {data?.create && (
          <button className="btn push" onClick={create}>
            Создать документ
          </button>
        )}
      </div>
      <div className="office-bar">
        {Object.entries(views).map(([k, v]) => (
          <button
            key={k}
            className={(filters.view || "") === k ? "btn" : "btn ghost"}
            onClick={() => set({ ...filters, view: k, status: "", offset: "0" })}
          >
            {v}
          </button>
        ))}
      </div>
      {filters.obj && (
        <button className="btn ghost" onClick={() => update("obj", "")}>
          {label || "Связанный объект"} ×
        </button>
      )}
      <details className="office-form">
        <summary>Дополнительные фильтры</summary>
        <div className="grid2">
          <label>
            Организация
            <select value={filters.entity || ""} onChange={(e) => update("entity", e.target.value)}>
              <option value="">Все</option>
              {meta.entities.map((x) => (
                <option key={x.id} value={x.id}>
                  {x.name}
                </option>
              ))}
            </select>
          </label>
          {Object.entries({ author: "Автор", recipient: "Адресат", approver: "Согласующий" }).map(([k, v]) => (
            <label key={k}>
              {v}
              <select value={filters[k] || ""} onChange={(e) => update(k, e.target.value)}>
                <option value="">Все</option>
                {people}
              </select>
            </label>
          ))}
          <label>
            Подразделение
            <input value={filters.department || ""} onChange={(e) => update("department", e.target.value)} />
          </label>
          <label>
            Срочность
            <select value={filters.urgent || ""} onChange={(e) => update("urgent", e.target.value)}>
              <option value="">Любая</option>
              <option value="true">Срочные</option>
            </select>
          </label>
          <label>
            Создан с<input type="date" value={filters.start || ""} onChange={(e) => update("start", e.target.value)} />
          </label>
          <label>
            По
            <input type="date" value={filters.end || ""} onChange={(e) => update("end", e.target.value)} />
          </label>
          <label>
            Связь
            <select
              value={kind}
              onChange={(e) => {
                choose(e.target.value);
                list([]);
              }}
            >
              {Object.entries(names).map(([k, v]) => (
                <option key={k} value={k}>
                  {v}
                </option>
              ))}
            </select>
          </label>
          <label>
            Название или номер
            <input value={term} onChange={(e) => type(e.target.value)} />
          </label>
        </div>
        <button
          className="btn ghost"
          onClick={() =>
            api
              .get<RefItem[]>(base + new URLSearchParams({ kind, q: term }))
              .then(list)
              .catch((e) => fail(e.message))
          }
        >
          Найти объект
        </button>
        {choices.map((x) => (
          <button
            className="btn ghost"
            key={x.id}
            onClick={() => {
              update("obj", x.kind + ":" + x.id);
              list([]);
            }}
          >
            {x.label}
          </button>
        ))}
        <button
          className="btn ghost"
          onClick={() => {
            set({});
            list([]);
            search("");
          }}
        >
          Сбросить фильтры
        </button>
      </details>
      {err && <div role="alert">{err}</div>}
      {!data && !err && <p>Загрузка…</p>}
      {data && !data.items.length && <p className="muted">По этим условиям документов нет</p>}
      {data?.items.map((r) => (
        <div key={r.id} className="office-box">
          <div className="row">
            <span className="muted">
              {r.number} · {fmtDate(r.created_at.slice(0, 10))}
            </span>
            <span className="badge">{r.status_title}</span>
            {r.urgent && <b className="txt-bad">Срочно</b>}
          </div>
          <a
            href={office + "&doc=" + r.id}
            onClick={async (e) => {
              e.preventDefault();
              if (await confirmLeave()) open(r.id);
            }}
          >
            {r.subject || "Без темы"}
          </a>
          <div className="muted">{[r.kind_title, r.author, r.counterparty].filter(Boolean).join(" · ")}</div>
        </div>
      ))}
      {offset > 0 && (
        <button className="btn ghost" onClick={() => set({ ...filters, offset: String(offset - 40) })}>
          Назад
        </button>
      )}
      {data?.more && (
        <button className="btn ghost" onClick={() => set({ ...filters, offset: String(offset + 40) })}>
          Далее
        </button>
      )}
    </div>
  );
}
