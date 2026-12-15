import { useState } from "react";
import { api } from "../api";
import { askConfirm } from "./Dialogs";
import type { Item } from "./TechnicalFlow";

type Target = {
  key: string;
  name: string;
  section: string;
  unit: string;
  requirement: string;
  internal: boolean;
  blocked: boolean;
  answer?: { value: string };
  decision?: unknown;
};
type Props = {
  url:string;
  revision:number;
  run:(task:()=>Promise<unknown>, message?:string)=>void;
  existing?: Item[];
  warning?: string;
  rows: Target[];
  items: Item[];
  draft: (items: Item[]) => void;
  save: (body: object) => void;
  pending: boolean;
  recipient: string;
};
export default function FreeAnswer({ rows, items, draft, save, pending, recipient, warning, existing, url, revision, run }: Props) {
  const [feedback,say]=useState("");
  const [group, choose] = useState(0);
  const [page, turn] = useState(0);
  const [query, find] = useState("");
  const targets = new Map(rows.filter((r) => !r.internal && !r.blocked).map((r) => [r.key, r]));
  const counts = new Map<string, number>();
  const norm = (s?:string) => (s || "").toLowerCase().replace(/ё/g,"е").replace(/\s+/g," ").replace(/^[ :.]+|[ :.]+$/g,"");
  const names = new Set(rows.map(row=>norm(row.name)));
  const extras = new Set(existing?.map(x=>norm(x.name)));
  const occurrences = new Map<string,number>();
  for (const x of items) if (!x.skip) occurrences.set(norm(x.name), (occurrences.get(norm(x.name)) || 0)+1);
  for (const i of items) if (i.key && !i.skip) counts.set(i.key, (counts.get(i.key) || 0) + 1);
  const all = items.map((x, index) => {
    const r = targets.get(x.key || "");
    const conflict = !!x.key && (counts.get(x.key) || 0) > 1;
    const replace = !!r?.answer || !!r?.decision;
    const extra = !x.key && x.supplemental && x.name?.trim() && x.quote?.trim();
    const invalid = (!r && !extra) || !x.value.trim() || !x.file?.trim() || conflict || x.internal;
    const safe =
      !warning && !!r && !x.inferred &&
      !invalid &&
      !replace &&
      !x.fromScan &&
      !x.note &&
      !x.chineseOnly &&
      (!x.original || x.sameNumber || x.value === x.original) &&
      !x.key?.startsWith("id.") &&
      x.key !== "common.model" &&
      x.method === "exact" &&
      ["match", "fact"].includes(x.comparison || "") &&
      !x.measurement;
    return { x, index, r, conflict, replace, invalid, safe };
  });
  const active = all.filter((a) => !a.x.skip);
  const additional = new Set(active.filter(({x})=>
    !x.key && !x.internal && !x.chosen && !x.supplemental && !x.inferred && !x.fromScan &&
    !!x.name?.trim() && !!x.value.trim() && !!x.file && !!x.quote?.includes(" | ") &&
    !names.has(norm(x.name)) && !extras.has(norm(x.name)) && occurrences.get(norm(x.name)) === 1 &&
    !/^(?:условия эксплуатации|тип машины|модель|изготовитель|адрес завода|страна производства|марка|условие строки)/i.test(x.name)
  ).map(a=>a.index));
  const groups = [
    all,
    active.filter((a) => a.invalid || (!a.safe && !a.x.chosen)),
    active.filter((a) => a.x.comparison === "mismatch"),
    active.filter((a) => a.replace),
    all.filter((a) => a.x.skip),
    active.filter(a=>a.x.clarification),
    active.filter(a=>!a.r && !a.x.supplemental),
    active.filter(a=>!!a.x.note),
    active.filter(a=>a.x.supplemental),
    active.filter(a=>a.safe),
    active.filter(a=>a.x.method==="ai"),
    active.filter(a=>a.x.chosen && !a.invalid),
    active.filter(a=>a.x.method==="related"),
    active.filter(a=>a.x.method==="composite"),
  ];
  const shown = groups[group].filter(({ x, r }) =>
    [x.name, x.quote, x.value, x.note, x.original, r?.name, x.file].join(" ").toLowerCase().includes(query.trim().toLowerCase()),
  );
  const start = Math.min(page, Math.max(0, Math.ceil(shown.length / 10) - 1)) * 10;
  const update = (idx: number, patch: Partial<Item>) =>
    draft(items.map((v, i) => (i === idx ? { ...v, ...patch } : v)));
  const ready = active.filter((a) => !a.invalid && a.x.chosen);
  const replace = ready.filter((a) => a.replace).length;
  const related=active.filter(({x})=>x.relatedKey && targets.has(x.relatedKey) && !counts.has(x.relatedKey) &&
    !x.internal && !x.supplemental && x.method!=="manual" && !targets.get(x.relatedKey)?.answer && !targets.get(x.relatedKey)?.decision);
  const aiRows = shown.filter(({x})=>!x.skip && !x.internal && !x.key && !x.supplemental && x.name && x.value &&
    !/^(?:валюта|итого|зип на то|адрес|изготовитель|завод-изготовитель|страна производства)/i.test(x.name) &&
    !/^(?:—|-|\/)$/.test(x.value)).slice(0,100);
  const proposed = new Set(shown.filter(({x,invalid,replace})=>!invalid && !replace && !x.chosen && !x.skip &&
    !x.chineseOnly && !x.fromScan && !x.note && !x.clarification && !x.measurement && x.key &&
    !x.key.startsWith("id.") && x.key!=="common.model" && ["ai","component","suggestion","related"].includes(x.method||"")
  ).map(a=>a.index));
  return (
    <section className="bhfree">
      <h3>Свободный ответ · {recipient}</h3>
      <p>
        Значения останутся черновиками. Сверьте адресата, модель и источник. Подтверждение завода проверяется
        отдельно.
      </p>
      {!!items.length && (
        <>
          <div className="bhline">
            {!!related.length && !warning && <button disabled={pending} onClick={()=>{
              const additions=related.map(({x})=>({...x,key:x.relatedKey,relatedKey:undefined,chosen:false,
                method:"related",comparison:undefined,note:[x.note,x.relatedNote].filter(Boolean).join(" "),explanation:x.relatedNote||"Связь с требованием клиента. Проверьте полноту ответа."}));
              const keys=new Map(related.filter(a=>!a.x.key).map(a=>[a.index,a.x.relatedKey]));
              draft([...items.map((x,i)=>keys.has(i)?{...x,key:keys.get(i),method:"related",chosen:false,relatedKey:undefined,note:[x.note,x.relatedNote].filter(Boolean).join(" "),explanation:x.relatedNote||"Сверьте полноту ответа по ТЗ"}:x),
                ...additions.filter((_,i)=>!!related[i].x.key)]);
              choose(12);turn(0);find("");
            }}>Сопоставить с условиями ТЗ · {related.length}</button>}
            {!!aiRows.length && <button disabled={pending || !!warning} onClick={()=>run(async()=>{
              const links=await api.post<{index:number;key:string}[]>(url+"/suggest-links",{
                revision,mode:"factory",items:aiRows.map(a=>a.x)
              });
              const mapped=new Map(links.filter(l=>!counts.has(l.key)).map(l=>[aiRows[l.index].index,l.key]));
              draft(items.map((x,i)=>mapped.has(i)?{...x,key:mapped.get(i),method:"ai",comparison:undefined,
                explanation:"Предложение ИИ · проверьте узел, единицу и значение",chosen:false}:x));
              say("ИИ: новых связей "+mapped.size+". Значения не изменены.");choose(mapped.size?10:6);turn(0);find("");
            })}>ИИ · найти связи для {aiRows.length} строк</button>}
            {!!proposed.size && !warning && <button onClick={()=>{
              draft(items.map((x,i)=>proposed.has(i)?{...x,chosen:true}:x));choose(11);turn(0);find("");
            }}>Проверить пакетом без замен · {proposed.size}</button>}
            <small>ИИ получает названия полей, разделы и единицы через шлюз CRM. Сверьте предложения до записи.</small>
          </div>
          {feedback && <p role="status">{feedback}</p>}
          <div className="bhline">
            {["Все", "К проверке", "Возможные отклонения", "Замены", "Пропущено", "Дозапрос", "Без привязки", "Комментарии", "Дополнительно от завода", "Точные","Предложения ИИ","К записи","Связи с ТЗ","Собрано из нескольких строк"].map((title, i) => (
              <button
                key={i}
                aria-pressed={group === i}
                onClick={() => {
                  choose(i);
                  turn(0);
                }}
              >
                {title} · {groups[i].length}
              </button>
            ))}
          </div>
          <div className="bhline">
            <input
              type="search"
              placeholder="Поиск по ответу"
              value={query}
              onChange={(e) => {
                find(e.target.value);
                turn(0);
              }}
            />
            <button
              disabled={!active.some((a) => a.safe && !a.x.chosen)}
              title={
                !active.some((a) => a.safe && !a.x.chosen)
                  ? "Нет однозначных строк. Проверьте ответы по одному."
                  : undefined
              }
              onClick={() => draft(all.map((a) => (a.safe && !a.x.skip ? { ...a.x, chosen: true } : a.x)))}
            >
              Отметить точные без замен · {active.filter((a) => a.safe && !a.x.chosen).length}
            </button>
            {!!additional.size && !warning && <button onClick={()=>{
              draft(items.map((x,i)=>additional.has(i) ? {...x, supplemental:true, chosen:true} : x));
              choose(8); turn(0); find("");
            }}>Отметить как дополнительные · {additional.size}</button>}
            {group===8 && !!groups[8].length && <button onClick={()=>{
              draft(items.map(x=>x.supplemental ? {...x,supplemental:false,chosen:false} : x));
              choose(6); turn(0);
            }}>Снять выбор дополнений</button>}
            {shown.length > 10 && (
              <>
                <button disabled={!start} onClick={() => turn(start / 10 - 1)}>
                  Назад
                </button>
                {start + 1}–{Math.min(start + 10, shown.length)} из {shown.length}
                <button disabled={start + 10 >= shown.length} onClick={() => turn(start / 10 + 1)}>
                  Далее
                </button>
              </>
            )}
          </div>
          {shown.slice(start, start + 10).map(({ x, index, r, conflict, invalid, replace }) => (
            <article key={index} className="bhrequirement">
              <div>
                <small>
                  № {index + 1} · {x.file || "Ввод вручную"}
                </small>
                <p>{x.quote || x.name}</p>
                {x.original && <p>Оригинал: <span lang="zh">{x.original}</span></p>}
                {x.chineseOnly && <p>Нет русского значения. Проверьте перевод.</p>}
                {x.note && <p><b>Примечания и проверки:</b> {x.note}</p>}
                {x.clarification ? <small>Заводу: {x.clarification}</small> : x.explanation && <small>{x.explanation}</small>}
                {!x.skip && !x.supplemental &&
                  !x.internal &&
                  !x.key &&
                  x.suggestions
                    ?.filter((s) => targets.has(s.key))
                    .map((s) => (
                      <button
                        key={s.key}
                        title={s.reason}
                        onClick={() =>
                          update(index, {
                            key: s.key,
                            method: "manual",
                            comparison: undefined,
                            chosen: false,
                            explanation: s.measurement || s.reason,
                          })
                        }
                      >
                        {targets.get(s.key)?.name}
                      </button>
                    ))}
                {x.internal && <p>Внутренняя строка. Не переносите в ответ.</p>}
                {!x.key && !x.internal && !x.skip && x.name && x.quote && x.name !== x.value && (
                  <button aria-pressed={!!x.supplemental} onClick={()=>update(index,{
                    supplemental:!x.supplemental, chosen:!x.supplemental,
                  })}>{x.supplemental ? "Отменить дополнение" : "Дополнительно от завода"}</button>
                )}
                {x.supplemental && <p>Сохранится отдельно, не изменит ТЗ и не попадёт в спецификацию.</p>}
                {x.inferred && <p>{x.method === "partial" ? "Изменённый опросник. Сверьте с исходным запросом." : "Проверьте назначение столбцов."}</p>}
                {x.measurement && !x.clarification && <p>{x.measurement}</p>}
                {conflict && <p>Разные ответы на один параметр. Оставьте один.</p>}
                {replace && <p>Было: {r?.answer?.value} · прежняя виза будет снята</p>}
              </div>
              <div>
                <select
                  aria-label="Характеристика"
                  disabled={x.skip || x.internal || x.supplemental}
                  value={x.key || ""}
                  onChange={(e) =>
                    update(index, {
                      key: e.target.value,
                      method: "manual",
                      comparison: undefined,
                      chosen: false,
                      explanation: undefined,
                    })
                  }
                >
                  <option value="">Выберите параметр</option>
                  {[...targets.values()].map((t) => (
                    <option key={t.key} value={t.key}>
                      {t.name} · {t.unit} · {t.section}
                    </option>
                  ))}
                </select>
                {r && (
                  <small>
                    ТЗ: {r.requirement || "не задано"} {r.unit}
                  </small>
                )}
                {x.comparison === "mismatch" && <strong className="bhdiff">Возможное отклонение</strong>}
                {x.comparison === "match" && <small>По значению совпадает · не подтверждено</small>}
                <input
                  disabled={x.skip || x.internal}
                  placeholder="Значение с единицей"
                  value={x.value}
                  onChange={(e) =>
                    update(index, {
                      value: e.target.value,
                      clarification: undefined,
                      explanation: undefined,
                      method: "manual",
                      comparison: undefined,
                      chosen: false,
                    })
                  }
                />
                <input
                  disabled={x.skip}
                  placeholder="Источник"
                  value={x.file || ""}
                  onChange={(e) => update(index, { file: e.target.value, chosen: false })}
                />
              </div>
              <div>
                <label>
                  <input
                    type="checkbox"
                    checked={!!x.chosen && !invalid && !x.skip}
                    disabled={!!invalid || x.skip}
                    title={
                      x.skip
                        ? "Верните строку в разбор"
                        : invalid
                          ? "Проверьте привязку, значение и источник ответа"
                          : undefined
                    }
                    onChange={(e) => update(index, { chosen: e.target.checked })}
                  />
                  В черновик
                </label>
                <button onClick={() => update(index, { skip: !x.skip, chosen: false })}>
                  {x.skip ? "Вернуть" : "Пропустить"}
                </button>
                <button onClick={() => draft(items.filter((_, i) => i !== index))}>Убрать</button>
              </div>
            </article>
          ))}
        </>
      )}
      <div className="bhline">
        <button
          onClick={() => {
            choose(0);
            find("");
            turn(Math.floor(items.length / 10));
            draft([...items, { value: "" }]);
          }}
        >
          Добавить строку
        </button>
        {!!items.length && (
          <button
            className="bhmain"
            disabled={pending || !ready.length || !!warning}
            title={
              warning || (pending
                ? "Завершите проверку файлов или другой разбор"
                : !ready.length
                  ? "Отметьте строки для черновика"
                  : undefined)
            }
            onClick={async () => {
              if (active.length !== ready.length && !(await askConfirm(
                `Сохранить только выбранные строки: ${ready.length}? Остальные (${active.length - ready.length}) не попадут в карту. Для возврата к ним потребуется снова разобрать исходный файл.`,
                { ok: "Сохранить выбранные" },
              ))) return;
              if (
                replace &&
                !(await askConfirm(
                  "Заменить ответов: " +
                    replace +
                    "? Решения по этим строкам будут сняты. Остальные ответы не изменятся.",
                  { ok: "Заменить" },
                ))
              )
                return;
              save({ action: "draft", terms: !!replace, items: ready.map(({x}) => ({
                ...x, quote: [x.quote, x.original && "Оригинал: " + x.original, x.note && "Примечания и проверки: " + x.note].filter(Boolean).join("\n"),
              })) });
            }}
          >
            Сохранить черновик · {ready.length} из {active.length}
          </button>
        )}
      </div>
    </section>
  );
}
