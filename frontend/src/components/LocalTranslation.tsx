import { useEffect, useState } from "react";
import type { Item } from "./TechnicalFlow";

type Model = { translate: (text: string) => Promise<string>; destroy: () => void };
type Config = { sourceLanguage: string; targetLanguage: string };
type Engine = { availability: (o: Config) => Promise<string>; create: (o: Config) => Promise<Model> };
type Field = {
  key: string;
  name: string;
  zh: string;
  requirement: string;
  untranslated: boolean;
  proposal?: string;
  translation?: unknown;
};
const engine = (globalThis as typeof globalThis & { Translator?: Engine }).Translator;
const pair = { sourceLanguage: "ru", targetLanguage: "zh" };

// Возвращаем защищённые значения только при совпадении состава и порядка маркеров.
export async function localText(model: Model, text: string) {
  const locked: string[] = [];
  const protectedText = text.replace(
    /(?:не менее|не более|не выше|не ниже|[<>≤≥≈=±+−-]+)?\s*\d[\d,. ]*\s*(?:кВт·ч|кВт|кг|мм|МПа|км\/ч|°[СC]|%|[тмВА](?![а-я]))?|[A-Z]{2,}[\w./-]*/gu,
    (m) => {
      const unit: Record<string, string> = {
        "кВт·ч": "kWh",
        кВт: "kW",
        кг: "kg",
        мм: "mm",
        МПа: "MPa",
        "км/ч": "km/h",
        "°С": "°C",
        т: "t",
        м: "m",
        В: "V",
        А: "A",
        "не менее": "≥",
        "не ниже": "≥",
        "не более": "≤",
        "не выше": "≤",
      };
      const value = m.replace(
        /не менее|не более|не выше|не ниже|кВт·ч|кВт|кг|мм|МПа|км\/ч|°С|[тмВА]$/gu,
        (s) => unit[s],
      );
      locked.push(value);
      return " [[BH" + locked.length + "]] ";
    },
  );
  if (!/[а-яё]/i.test(protectedText)) return "";
  let n = 0,
    valid = true;
  const output = (await model.translate(protectedText))
    .replace(/\[\[BH(\d+)\]\]/g, (_, id) => {
      n++;
      if (Number(id) !== n) valid = false;
      return locked[n - 1] || "";
    })
    .trim();
  return valid && n === locked.length && /[\u3400-\u9fff]/.test(output) && !/[а-яё]/i.test(output) ? output : "";
}

export default function LocalTranslation({
  fields,
  items,
  draft,
  run,
}: {
  fields: Field[];
  items: Item[];
  draft: (items: Item[]) => void;
  run: (task: () => Promise<unknown>) => void;
}) {
  const [state, set] = useState("unavailable");
  const [info, say] = useState("");
  useEffect(() => {
    engine
      ?.availability(pair)
      .then(set)
      .catch(() => set("unavailable"));
  }, []);
  const proposals = fields.filter((f) => !f.translation && !items.some((i) => i.key === f.key) && f.proposal);
  const generate = async () => {
    if (!engine) return;
    const model = await engine.create(pair);
    try {
      set("available");
      const result = [...items];
      const todo = fields.filter((f) => !f.translation && !items.some((i) => i.key === f.key)).slice(0, 50);
      for (const [index, f] of todo.entries()) {
        say("Локально: " + (index + 1) + " из " + todo.length);
        const name = f.zh ? "" : await localText(model, f.name);
        const value = f.untranslated ? f.proposal || (await localText(model, f.requirement)) : "";
        if ((name || value) && name.length <= 512 && value.length <= 4000)
          result.push({ key: f.key, value, name, method: "local" });
      }
      draft(result);
      say("Подготовлено: " + (result.length - items.length) + ". Остальные строки проверьте вручную.");
    } finally {
      model.destroy();
    }
  };
  return (
    <div className="bhline">
      {!!proposals.length && (
        <button
          onClick={() =>
            draft([...items, ...proposals.map((f) => ({ key: f.key, value: f.proposal!, method: "local" }))])
          }
        >
          Из словаря · {proposals.length}
        </button>
      )}
      {state === "downloadable" && (
        <button
          onClick={() =>
            run(async () => {
              if (engine) {
                const model = await engine.create(pair);
                model.destroy();
                set("available");
              }
            })
          }
        >
          Скачать языковой пакет RU → 中文 на устройство
        </button>
      )}
      {state === "available" && (
        <button onClick={() => run(generate)}>Перевести на устройстве · до 50 строк</button>
      )}
      <small>
        {state === "unavailable"
          ? "Перевод в этом браузере доступен по словарю и вручную."
          : "Языковой пакет работает на устройстве. Документы не отправляются в облако."}{" "}
        {info}
      </small>
    </div>
  );
}
