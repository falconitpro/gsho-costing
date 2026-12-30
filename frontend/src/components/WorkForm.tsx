import { useEffect, useState } from "react";
import { api } from "../api";
import { askAlert } from "./Dialogs";
import { useUnsaved } from "../unsaved";
import { LinkEditor, LinkText, type RefItem } from "./WorkLinks";
import { StepsEditor } from "./StepsEditor";
import type { Doc, Meta, Step } from "../pages/OfficePage";

type Kind = {
  id: string;
  code: string;
  name: string;
  journal: string;
  group_name: string;
  base_kind: string;
  template_body: string;
  required_fields: string[];
  default_route_id: string | null;
  auto_route: { head: boolean; steps: Step[] } | null;
  default_visibility: string;
  is_active: boolean;
  editors_only: boolean;
  sort_order: number;
};
type Info = { vat?: string | null; article?: string; reason?: string; planned?: string | null; deal?: string };
export type Work = {
  doc_type_id?: string;
  stamp?: string;
  recipient_id?: string | null;
  visibility?: string;
  amount?: string | null;
  currency?: string;
  financial_details?: Info;
  department?: string;
  own?: boolean;
  created_by?: string;
  created_at?: string;
  default_route_id?: string;
  auto_route?: boolean;
  can_sign?: boolean;
  revision_no?: number;
};
const path = "/api/office/work/";
const modes = (
  <>
    <option value="members">Участники документа</option>
    <option value="extended">Расширенный доступ</option>
    <option value="secret">Конфиденциально</option>
  </>
);
const required: Record<string, string> = {
  recipient: "Адресат",
  amount: "Сумма",
  file: "Приложение",
  client: "Контрагент",
  contract: "Договор",
  deal_or_contract: "Сделка или договор",
  planned: "Новый срок или плановая дата",
};
const empty: Kind = {
  id: "new",
  code: "",
  name: "",
  journal: "ВН",
  group_name: "Внутренние",
  base_kind: "internal",
  template_body: "",
  required_fields: [],
  default_route_id: null,
  auto_route: null,
  default_visibility: "members",
  is_active: true,
  editors_only: false,
  sort_order: 100,
};

export function WorkTypes({ meta }: { meta: Meta }) {
  const [list, setList] = useState<Kind[]>([]);
  const [t, set] = useState(empty);
  const [msg, note] = useState("");
  useEffect(() => {
    api
      .get<Kind[]>(path + "types")
      .then(setList)
      .catch((e) => note(e.message));
  }, []);
  return (
    <details className="office-box office-form">
      <summary>Виды внутренних документов</summary>
      <div className="grid2">
        <label>
          Вид
          <select
            value={t.id}
            onChange={(e) => {
              set(list.find((x) => x.id === e.target.value) || empty);
              note("");
            }}
          >
            <option value="new">Добавить вид</option>
            {list.map((x) => (
              <option key={x.id} value={x.id}>
                {x.name}
                {!x.is_active ? " (отключён)" : ""}
              </option>
            ))}
          </select>
        </label>
        <label>
          Базовый тип
          <select value={t.base_kind} onChange={(e) => set({ ...t, base_kind: e.target.value, auto_route: null })}>
            <option value="memo">Записка</option>
            <option value="internal">Внутренний документ</option>
          </select>
        </label>
        {(["name", "code", "group_name", "journal"] as const).map((k, i) => (
          <label key={k}>
            {["Название", "Код", "Группа", "Журнал"][i]}
            <input value={t[k]} onChange={(e) => set({ ...t, [k]: e.target.value })} />
          </label>
        ))}
        <label>
          Доступ
          <select value={t.default_visibility} onChange={(e) => set({ ...t, default_visibility: e.target.value })}>
            {modes}
          </select>
        </label>
        {t.base_kind === "memo" && (
          <label>
            Согласующие
            <select
              value={t.auto_route ? "auto" : ""}
              onChange={(e) => set({ ...t, auto_route: e.target.value ? { head: true, steps: [] } : null })}
            >
              <option value="">Выбирает автор</option>
              <option value="auto">Определяет вид записки</option>
            </select>
          </label>
        )}
        {!t.auto_route && <label>
          Маршрут
          <select
            value={t.default_route_id || ""}
            onChange={(e) => set({ ...t, default_route_id: e.target.value || null })}
          >
            <option value="">Без предпочтения</option>
            {meta.routes
              .filter((r) => r.is_active)
              .map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name}
                </option>
              ))}
          </select>
        </label>}
        {t.auto_route && (
          <div className="span2">
            <label className="row">
              <input
                type="checkbox"
                checked={t.auto_route.head}
                onChange={(e) => set({ ...t, auto_route: { steps: t.auto_route!.steps, head: e.target.checked } })}
              />
              Первым визирует руководитель автора
            </label>
            <StepsEditor
              meta={meta}
              steps={t.auto_route.steps}
              onChange={(steps) => set({ ...t, auto_route: { head: t.auto_route!.head, steps } })}
            />
            <div className="muted">
              ЗГД добавляется последним, если сумма больше порога: «Настройки» → «Ставки и нормативы».
            </div>
          </div>
        )}
        <label className="span2">
          Шаблон текста
          <textarea value={t.template_body} onChange={(e) => set({ ...t, template_body: e.target.value })} />
        </label>
      </div>
      <div className="row">
        Обязательно:{" "}
        {Object.entries(required).map(([key, label]) => (
          <label className="row" key={key}>
            <input
              type="checkbox"
              checked={t.required_fields.includes(key)}
              onChange={(e) =>
                set({
                  ...t,
                  required_fields: e.target.checked
                    ? [...t.required_fields, key]
                    : t.required_fields.filter((k) => k !== key),
                })
              }
            />
            {label}
          </label>
        ))}
      </div>
      <div className="row">
        <label className="row">
          <input type="checkbox" checked={t.is_active} onChange={(e) => set({ ...t, is_active: e.target.checked })} />
          Активен
        </label>
        <label className="row">
          <input
            type="checkbox"
            checked={t.editors_only}
            onChange={(e) => set({ ...t, editors_only: e.target.checked })}
          />
          Только для делопроизводства
        </label>
        <button
          className="btn"
          onClick={() =>
            api
              .put<Kind[]>(path + "types/" + t.id, t)
              .then((rows) => {
                setList(rows);
                set(rows.find((x) => x.code === t.code) || empty);
                note("Вид сохранён");
              })
              .catch((e) => note(e.message))
          }
        >
          Сохранить вид
        </button>
        {msg}
      </div>
    </details>
  );
}

type Props = { meta: Meta; d?: Doc; onDone: (x: Doc) => void; cancel: () => void };
export function WorkForm({ meta, d, onDone, cancel }: Props) {
  const [list, setList] = useState<Kind[]>([]);
  const [err, error] = useState("");
  const [busy, wait] = useState(false);
  const [dirty, mark] = useState(false);
  const [files, choose] = useState<File[]>([]);
  const [links, setLinks] = useState<RefItem[]>(d?.links || []);
  const [main, pick] = useState<File>();
  const [entity, org] = useState(
    d?.entity_id || meta.entities.find((x) => x.code === "ru")?.id || meta.entities[0]?.id || "",
  );
  const [type, kind] = useState(d?.doc_type_id || "");
  const [body, write] = useState(d?.body || "");
  const [visibility, mode] = useState(d?.visibility || "members");
  useUnsaved(dirty, "внутренний документ");
  useEffect(() => {
    api
      .get<Kind[]>(path + "types" + (d ? "?draft_id=" + encodeURIComponent(d.id) : ""))
      .then((rows) => {
        const a = rows.filter((x) => x.id === d?.doc_type_id || (x.is_active && (!x.editors_only || meta.can_edit)));
        setList(a);
        if (!d && a.length) {
          kind(a[0].id);
          write(a[0].template_body);
          mode(a[0].default_visibility);
        }
      })
      .catch((e) => error(e.message));
  }, [d, meta.can_edit]);
  const current = list.find((x) => x.id === type);
  const users = meta.users.map((x) => (
    <option key={x.id} value={x.id}>
      {x.name}
    </option>
  ));
  const f = d?.financial_details;
  async function save(data: FormData) {
    wait(true);
    error("");
    let saved: Doc | undefined;
    try {
      saved = await api.put<Doc>(path + "draft/" + (d?.id || "new"), {
        stamp: d?.stamp || "",
        entity_id: entity,
        doc_type_id: type,
        body,
        visibility,
        subject: data.get("subject"),
        links: links.map(({ kind, id }) => ({ kind, id })),
        recipient_id: data.get("recipient") || null,
        signer_id: data.get("signer") || null,
        viewer_ids: data.getAll("viewers"),
        urgent: data.has("urgent"),
        amount: data.get("amount") || null,
        currency: data.get("currency"),
        financial_details: {
          vat: data.get("vat") || null,
          article: data.get("article"),
          planned: data.get("planned") || null,
          reason: data.get("reason"),
          deal: data.get("deal") || "",
        },
      });
      for (const file of [...(main ? [main] : []), ...files])
        saved = await api.upload<Doc>("/api/office/docs/" + saved.id + "/files", file, {
          kind: file === main ? "original" : "attachment",
        });
      mark(false);
      onDone(saved);
    } catch (e) {
      if (saved) {
        mark(false);
        onDone(saved);
        void askAlert("Черновик сохранён. Проверьте вложения: " + String(e));
      } else error(String(e));
    } finally {
      wait(false);
    }
  }
  return (
    <form
      className="office-form office-box"
      onChange={() => mark(true)}
      onSubmit={(e) => {
        e.preventDefault();
        void save(new FormData(e.currentTarget));
      }}
    >
      <h3>{d ? "Изменить черновик" : "Новый внутренний документ"}</h3>
      <div className="grid2">
        <label>
          Организация
          <select disabled={!!d} value={entity} onChange={(e) => org(e.target.value)}>
            {meta.entities.map((x) => (
              <option key={x.id} value={x.id}>
                {x.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Вид документа
          <select
            disabled={!!d}
            value={type}
            onChange={(e) => {
              const x = list.find((v) => v.id === e.target.value);
              if (x) {
                kind(x.id);
                mode(x.default_visibility);
                if (!body || body === current?.template_body) write(x.template_body);
              }
            }}
          >
            {list.map((x) => (
              <option key={x.id} value={x.id}>
                {x.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Кому
          <select name="recipient" defaultValue={d?.recipient_id || ""}>
            <option value="">Выберите адресата</option>
            {users}
          </select>
        </label>
        {current?.base_kind !== "memo" && (
        <label>
          Подписант
          <select name="signer" key={entity} defaultValue={d?.signer_id || ""}>
            <option value="">Выбрать позднее</option>
            {meta.signers
              .filter((x) => x.entity_id === entity && x.valid_today)
              .map((x) => (
                <option key={x.id} value={x.id}>
                  {x.full_name}
                </option>
              ))}
          </select>
        </label>
        )}
        <label className="span2">
          Тема
          <input name="subject" maxLength={512} defaultValue={d?.subject} />
        </label>
        <div className="span2">
          <LinkEditor
            locked={!!d}
            links={links}
            org={org}
            change={(xs) => {
              setLinks(xs);
              mark(true);
            }}
            source={d ? "" : new URLSearchParams(location.search).get("from") || ""}
          />
        </div>
        <label className="span2">
          Содержание
          <textarea rows={6} value={body} onChange={(e) => write(e.target.value)} />
        </label>
        <label>
          Видимость
          <select value={visibility} onChange={(e) => mode(e.target.value)}>
            {modes}
          </select>
        </label>
        {visibility !== "members" && (
          <label>
            Дополнительно видят
            <select name="viewers" multiple defaultValue={d?.viewer_ids}>
              {users}
            </select>
          </label>
        )}
        <label className="row">
          <input type="checkbox" name="urgent" defaultChecked={d?.urgent} />
          Срочно
        </label>
        <label>
          Основной файл
          <input type="file" onChange={(e) => pick(e.target.files?.[0])} />
        </label>
        <label>
          Приложения
          <input type="file" multiple onChange={(e) => choose(Array.from(e.target.files || []))} />
        </label>
      </div>
      <details open={!!d?.amount || current?.required_fields.some((k) => k === "amount" || k === "planned")}>
        <summary>Финансовые параметры · без проведения в учёте</summary>
        <div className="grid2">
          <label>
            Сумма
            <input name="amount" type="number" min="0" step=".01" defaultValue={d?.amount || ""} />
          </label>
          <label>
            Валюта
            <input name="currency" maxLength={3} pattern="[A-Z]{3}" defaultValue={d?.currency || "RUB"} />
          </label>
          <label>
            В том числе НДС
            <input name="vat" type="number" min="0" step=".01" defaultValue={f?.vat || ""} />
          </label>
          <label>
            Статья расходов
            <input name="article" defaultValue={f?.article} />
          </label>
          <label>
            {current?.required_fields.includes("planned") ? required.planned : "Плановая дата"}
            <input name="planned" type="date" defaultValue={f?.planned || ""} />
          </label>
          <label>
            Обоснование
            <input name="reason" defaultValue={f?.reason} />
          </label>
          <label>
            За счёт сделки
            <select name="deal" defaultValue={f?.deal || ""}>
              <option value="">Не указано</option>
              {links
                .filter((x) => x.kind === "deal")
                .map((x) => (
                  <option key={x.id} value={x.id}>
                    {x.label}
                  </option>
                ))}
            </select>
          </label>
        </div>
      </details>
      <p className="muted">
        Для отправки: тема, текст или основной файл
        {current?.required_fields.map((k) => ", " + required[k].toLowerCase())}. {current?.auto_route
          ? "Согласующих определит вид записки, список виден после сохранения."
          : "Маршрут выбирается после сохранения."}
      </p>
      {err && (
        <div role="alert" className="alert error">
          {err}
        </div>
      )}
      <div className="row">
        <button className="btn" disabled={busy || !current}>
          Сохранить черновик
        </button>
        <button className="btn ghost" type="button" disabled={busy} onClick={cancel}>
          Отмена
        </button>
      </div>
    </form>
  );
}

export function WorkInfo({ d, meta }: { d: Doc; meta: Meta }) {
  const name = (id?: string | null) => meta.users.find((u) => u.id === id)?.name || "не указан";
  const f = d.financial_details;
  type Revision = {
    no: number;
    by: string;
    at: string;
    reason: string;
    body: string;
    amount: string | null;
    currency: string;
    subject: string;
    recipient_id: string;
    files: Doc["files"];
  };
  const [items, show] = useState<Revision[]>([]);
  const [err, error] = useState("");
  const url = "/api/office/docs/" + d.id;
  const [pending, wait] = useState(false);
  return (
    <div className="office-box">
      <b>{d.number || "Проект № " + d.id.slice(0, 8)}</b> · {name(d.created_by)} {d.department} → {name(d.recipient_id)}
      <div>
        {d.visibility === "secret"
          ? "Конфиденциально"
          : d.visibility === "extended"
            ? "Расширенный доступ"
            : "Участники документа"}
        {d.viewer_ids?.map((id) => " · " + name(id))}
      </div>
      {d.amount && (
        <b>
          {d.amount} {d.currency} {f?.vat && " · НДС " + f.vat}
        </b>
      )}
      <div>{[f?.article, f?.planned, f?.reason].filter(Boolean).join(" · ")}</div>
      {d.links?.map((r) => (
        <div key={r.kind + r.id}>
          <LinkText r={r} />
          {r.id === f?.deal ? " · за счёт сделки" : ""}
        </div>
      ))}
      {d.hidden_links && <span>Часть связей недоступна, редактирование ограничено</span>}
      <div className="row">
        <button
          className="btn ghost"
          disabled={pending}
          onClick={() => {
            wait(true);
            error("");
            api
              .download(url + "/work.pdf", (d.number || "Проект-" + d.id.slice(0, 8)).split("/").join("-") + ".pdf")
              .catch((e) => error(e.message))
              .finally(() => wait(false));
          }}
        >
          {pending ? "Формирую…" : "Скачать PDF"}
        </button>
        {!!d.revision_no && (
          <button
            className="btn ghost"
            onClick={() =>
              items.length
                ? show([])
                : api
                    .get<Revision[]>(url + "/revisions")
                    .then(show)
                    .catch((e) => error(e.message))
            }
          >
            {items.length ? "Скрыть редакции" : "Редакции (" + d.revision_no + ")"}
          </button>
        )}
      </div>
      {err && <div role="alert">{err}</div>}
      {items.map((x) => (
        <details key={x.no}>
          <summary>
            Редакция {x.no} · {new Date(x.at).toLocaleString("ru-RU")} · {name(x.by)}
          </summary>
          <p>
            {x.reason} · Кому: {name(x.recipient_id)}
          </p>
          <b>{x.subject}</b>
          <div className="office-body">{x.body}</div>
          {x.amount && (
            <div>
              {x.amount} {x.currency}
            </div>
          )}
          {x.files.map((file) => (
            <button
              key={file.id}
              className="btn ghost"
              onClick={() =>
                api.download(url + "/revisions/" + x.no + "/files/" + file.id, file.name).catch((e) => error(e.message))
              }
            >
              {file.name}
            </button>
          ))}
        </details>
      ))}
    </div>
  );
}
