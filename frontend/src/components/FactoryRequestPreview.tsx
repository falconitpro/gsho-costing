import { useEffect, useState } from "react";
import { api } from "../api";
import { askConfirm } from "./Dialogs";
import LocalTranslation from "./LocalTranslation";
import type { Item } from "./TechnicalFlow";
import "./factory-request.css";

type Field = {
  rule: string;
  aliases: string[];
  units: string[];
  why: string;
  prompt: string;
  reason: string;
  proposal?: string;
  translation?: { author: string; name: string; value: string };
  returned?: { note: string; name: string; value: string };
  key: string;
  section: string;
  name: string;
  unit: string;
  zh: string;
  requirement_zh?: string;
  untranslated: boolean;
  requirement: string;
  hint: string;
  question: string;
  follow: boolean;
};
type Preview = {
  started: boolean;
  title: string;
  model: string;
  recipient: string;
  qty: number;
  edition: number;
  round: number;
  internal: number;
  fields: Field[];
};
type Props = {
  followFirst: boolean;
  url: string;
  revision: number;
  pending: boolean;
  blocked: boolean;
  downloaded: () => void;
  director: boolean;
  items: Item[];
  draft: (items: Item[]) => void;
  save: (body: object) => void;
  run: (task: () => Promise<unknown>, message?: string) => void;
};

export default function FactoryRequestPreview({
  followFirst,
  url,
  revision,
  pending,
  run,
  blocked,
  director,
  items,
  draft,
  save,
  downloaded,
}: Props) {
  const [data, setData] = useState<Preview>();
  const [error, fail] = useState("");
  const [mode, select] = useState(followFirst ? 3 : 0);
  const [query, search] = useState("");
  useEffect(() => {
    let active = true;
    api
      .get<Preview>(url + "/rfq-preview?revision=" + revision)
      .then((result) => {
        if (active) setData(result);
      })
      .catch((e) => {
        if (active) fail((e as Error).message);
      });
    return () => {
      active = false;
    };
  }, [url, revision]);
  if (error) return <p role="alert">{error}</p>;
  if (!data) return <p>Проверяем состав запроса…</p>;
  const all = data.fields;
  const waiting = all.filter((f) => f.translation);
  const downloadReason = pending
    ? "Завершите разбор требований или ответа завода."
    : blocked
      ? "Сверьте спорные требования с оригиналом в начале запроса."
      : waiting.length
        ? "Завершите проверку переводов."
        : items.length
          ? "Сохраните или отмените правки перевода."
          : "";
  const remaining = all.filter((f) => !f.translation && (!f.zh || f.untranslated));
  const questions = all.filter((f) => f.follow);
  const repeat = data.started && questions.length > 0;
  const reasons = new Map<string, number>();
  for (const f of questions) reasons.set(f.reason, (reasons.get(f.reason) || 0) + 1);
  const gaps = all.filter((f) => !f.zh || f.untranslated);
  const groups = [all, all.filter((f) => f.requirement), all.filter((f) => f.hint), questions, gaps];
  const update = (key: string, patch: Partial<Item>) => {
    const next = { key, value: "", ...items.find((i) => i.key === key), ...patch };
    draft([...items.filter((i) => i.key !== key), next].filter((i) => i.name?.trim() || i.value.trim()));
  };
  const rows = groups[mode].filter((f) =>
    [f.name, f.section, f.zh, f.requirement, f.hint, f.question, f.reason, f.prompt, f.why, ...(f.aliases || [])]
      .join(" ")
      .toLowerCase()
      .includes(query.trim().toLowerCase()),
  );
  const sections = new Map<string, Field[]>();
  for (const field of rows) {
    if (!sections.has(field.section)) sections.set(field.section, []);
    sections.get(field.section)!.push(field);
  }
  const download = async (follow: boolean) => {
    const count = gaps.filter((f) => !follow || f.follow).length;
    if (
      count &&
      !(await askConfirm(
        "Без полного перевода: " + count + ". В файле останется русский оригинал. Продолжить выгрузку?",
        { title: "Перевод не завершён", ok: "Скачать с пропусками", cancel: "Вернуться к переводу" },
      ))
    ) {
      const panel = document.getElementById("bh-language");
      panel?.setAttribute("open", "");
      panel?.scrollIntoView({ block: "center" });
      return;
    }
    run(async () => {
      await api.download(url + "/rfq?revision=" + revision + "&follow=" + follow);
      downloaded();
    }, "Файл скачан. Письмо не отправлялось. Полученный файл загрузите в «Ответ завода».");
  };
  return (
    <section className="bhrfq">
      <div className="bhrfqtitle">
        <div>
          <small>Адресат запроса</small>
          <h3>{data.recipient}</h3>
        </div>
        <div>
          <small>
            {data.title} · {data.qty} шт.
          </small>
          <h3>{data.model}</h3>
        </div>
        <div>
          <small>Редакция ТЗ</small>
          <h3>
            R{data.edition} · раунд {data.round}
          </h3>
        </div>
      </div>
      {pending && (
        <p role="alert">
          Есть незавершённый разбор требований или ответа. Завершите его перед выгрузкой этой позиции.
        </p>
      )}
      {!!waiting.length && (
        <section className="bhmsg">
          <h3>Техническая проверка перевода · {waiting.length}</h3>
          <p>
            До визы КД или ЗГД перевод не применяется. Сверьте смысл, ограничения и единицы. Утверждение снимает
            прежние ответы по изменённой строке.
          </p>
          {director && waiting.length > 1 && (
            <button
              disabled={pending || !!items.length}
              title={
                pending
                  ? "Завершите разбор по этой машине"
                  : items.length
                    ? "Сохраните или отмените изменения перевода"
                    : undefined
              }
              onClick={async () => {
                if (
                  await askConfirm(
                    "Все переводы сверены с оригиналом? Будут сняты прежние ответы и решения по этим строкам у всех заводов.",
                    { ok: "Утвердить все" },
                  )
                )
                  save({
                    action: "translate_review",
                    kind: "approve",
                    keys: waiting.map((f) => f.key),
                    terms: true,
                  });
              }}
            >
              Утвердить все проверенные · {waiting.length}
            </button>
          )}
          {waiting.map((f) => (
            <div className="bhrfqrow" key={f.key}>
              <div>
                <b>{f.name}</b> · {f.unit}
                <p>{f.requirement}</p>
              </div>
              <div>
                {f.translation?.name || f.zh}
                <p>{f.translation?.value}</p>
                <small>{f.translation?.author}</small>
              </div>
              {director && (
                <div className="bhline">
                  <button
                    disabled={pending || !!items.length}
                    title={
                      pending
                        ? "Завершите разбор по этой машине"
                        : items.length
                          ? "Сохраните или отмените изменения перевода"
                          : undefined
                    }
                    onClick={() =>
                      save({ action: "translate_review", kind: "approve", keys: [f.key], terms: true })
                    }
                  >
                    Сверено · утвердить
                  </button>
                  <button
                    disabled={pending || !!items.length}
                    title={
                      pending
                        ? "Завершите разбор по этой машине"
                        : items.length
                          ? "Сохраните или отмените изменения перевода"
                          : undefined
                    }
                    onClick={() => save({ action: "translate_review", kind: "return", keys: [f.key] })}
                  >
                    На доработку
                  </button>
                </div>
              )}
            </div>
          ))}
        </section>
      )}
      {!!gaps.filter((f) => !f.translation).length && (
        <details id="bh-language" className="bhmsg" open={!blocked && !!items.length}>
          <summary>
            Не переведено строк: {remaining.length}. Названий: {remaining.filter((f) => !f.zh).length}, требований:{" "}
            {remaining.filter((f) => f.untranslated).length}
          </summary>
          {blocked ? (
            <p>Сначала проверьте спорные требования.</p>
          ) : (
            <>
              <p>
                Сохраните числа, единицы и знаки сравнения. Изменение перевода сбросит ответы и решения по этим
                строкам у всех заводов.
              </p>
              <LocalTranslation fields={gaps} items={items} draft={draft} run={run} />
              <div className="bhline">
                <button
                  className="bhmain"
                  disabled={pending || !items.length}
                  title={
                    pending
                      ? "Завершите разбор по этой машине"
                      : !items.length
                        ? "Введите перевод хотя бы для одной строки"
                        : undefined
                  }
                  onClick={async () => {
                    if (
                      director &&
                      !(await askConfirm(
                        "Сверены технический смысл, единицы и ограничения всех выбранных строк? Предыдущие ответы по этим строкам будут сняты.",
                        { ok: "Утвердить перевод" },
                      ))
                    )
                      return;
                    save({ action: "language", items, terms: items.some((i) => i.remember) });
                  }}
                >
                  {director ? "Утвердить переводы" : "Передать КД / ЗГД"} · {items.length}
                </button>
                {!!items.length && <button onClick={() => draft([])}>Сбросить правки</button>}
              </div>
              <div className="bhlang">
                {gaps
                  .filter((f) => !f.translation)
                  .map((f) => {
                    const i = items.find((x) => x.key === f.key);
                    return (
                      <div key={f.key} className="bhrfqrow">
                        <div>
                          <b>{f.name}</b>
                          <small>
                            {f.section} · {f.unit}
                          </small>
                          {f.requirement}
                          {f.returned && (
                            <p>
                              На доработку: {f.returned.name} {f.returned.value} {f.returned.note}
                            </p>
                          )}
                          {i?.method === "local" && <small>Локальный черновик · проверьте смысл</small>}
                        </div>
                        <div>
                          {f.zh || (
                            <>
                              <input
                                aria-label={"Название CN: " + f.name}
                                placeholder="Название на китайском"
                                maxLength={512}
                                value={i?.name || ""}
                                onChange={(e) => update(f.key, { name: e.target.value })}
                              />
                              {director && i?.name && (
                                <label>
                                  <input
                                    type="checkbox"
                                    checked={!!i.remember}
                                    onChange={(e) => update(f.key, { remember: e.target.checked })}
                                  />
                                  В общий словарь
                                </label>
                              )}
                            </>
                          )}
                        </div>
                        {f.untranslated && (
                          <textarea
                            aria-label={"Требование CN: " + f.name}
                            placeholder="Перевод требования"
                            maxLength={4000}
                            value={i?.value || ""}
                            onChange={(e) => update(f.key, { value: e.target.value })}
                          />
                        )}
                      </div>
                    );
                  })}
              </div>
            </>
          )}
        </details>
      )}
      {repeat && (
        <div className="twbrief">
          <b>
            Дозапрос · {questions.length} из {all.length}
          </b>
          <p>{[...reasons].map(([reason, count]) => reason + ": " + count).join(" · ")}</p>
          <small>
            В колонке M разделены вопросы и подтверждения. Вопросы идут первыми, уточнения в L. Ответы и подтверждения вносятся в H, I и J.
            Проверьте вопросы менеджера на языке адресата.
          </small>
        </div>
      )}
      {downloadReason && <p role="status">До выгрузки: {downloadReason}</p>}
      <div className="bhline">
        {repeat && (
          <button
            className="bhmain"
            disabled={!!downloadReason}
            title={downloadReason || undefined}
            onClick={() => download(true)}
          >
            Скачать дозапрос · {questions.length}
          </button>
        )}
        <button
          disabled={!!downloadReason}
          title={downloadReason || undefined}
          className={repeat ? "" : "bhmain"}
          onClick={() => download(false)}
        >
          Скачать запрос RU/CN · {all.length}
        </button>
      </div>
      <p>
        Завод подтверждает каждую строку, включая предварительные значения. Внутренних строк исключено:{" "}
        {data.internal}.
      </p>
      <details open={followFirst}>
        <summary>Проверить состав · {sections.size} разд.</summary>
        <div className="bhline">
          {["Все", "Из ТЗ", "Предзаполнено", "К уточнению", "Без перевода"].map((name, i) => (
            <button key={name} aria-pressed={mode === i} onClick={() => select(i)}>
              {name} · {groups[i].length}
            </button>
          ))}
        </div>
        <input
          type="search"
          className="bhfull"
          value={query}
          onChange={(e) => search(e.target.value)}
          aria-label="Найти параметр или значение"
          placeholder="Параметр, синоним RU / EN / 中文 или значение"
        />
        <p>Фильтры меняют только просмотр. В Excel попадёт весь запрос либо все открытые вопросы.</p>
        {!rows.length && <p>По этому фильтру строк нет.</p>}
        {[...sections].map(([section, fields]) => (
          <details key={section} open={!!query || sections.size === 1}>
            <summary>
              {section || "Прочие параметры"} · {fields.length}
            </summary>
            {fields.map((f) => (
              <div className="bhrfqrow" key={f.key}>
                <div>
                  <b>
                    {f.name}
                    {f.unit && " · " + f.unit}
                  </b>
                  <small>{f.zh || "Без перевода"}</small>
                  <small>{f.why}</small>
                  {f.rule && <small>{f.rule}</small>}
                  {(!!f.aliases?.length || !!f.units?.length) && (
                    <details>
                      <summary>Справочник</summary>
                      {!!f.aliases.length && <p>{f.aliases.join(" · ")}</p>}
                      {!!f.units.length && (
                        <p>Распознаваемые обозначения: {f.units.join(", ")}. Заполнять в единицах карты.</p>
                      )}
                    </details>
                  )}
                </div>
                <div>
                  <small>Требование заказчика</small>
                  {f.requirement || "Запрос фактического значения"}
                  {f.requirement_zh && <p>{f.requirement_zh}</p>}
                </div>
                <div>
                  <small>Предварительно</small>
                  {f.hint || "Заполняет завод"}
                  {repeat && f.follow ? (
                    <p>
                      <b>{f.reason} · L</b>
                      <br />
                      {f.prompt}
                    </p>
                  ) : (
                    f.question && <p>Уточнить: {f.question}</p>
                  )}
                </div>
              </div>
            ))}
          </details>
        ))}
      </details>
    </section>
  );
}
