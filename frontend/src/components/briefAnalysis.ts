import type { Item } from "./TechnicalFlow";
export type Field = {
  key: string;
  name: string;
  requirement: string;
  unit: string;
  warning?: string;
  source?: { file?: string };
  internal?: boolean;
  blocked?: boolean;
  derived?: string;
  clientCheck?: string;
};
const clean = (s: string) => s.trim().replace(/\s+/g, " ");
const scales: Record<string, [string, number]> = {
  т: ["kg", 1000],
  t: ["kg", 1000],
  кг: ["kg", 1],
  kg: ["kg", 1],
  м: ["mm", 1000],
  m: ["mm", 1000],
  см: ["mm", 10],
  мм: ["mm", 1],
  mm: ["mm", 1],
  квт: ["kw", 1],
  kw: ["kw", 1],
  мвт: ["kw", 1000],
};
function interval(text: string, unit: string) {
  const m = clean(text)
    .toLowerCase()
    .match(/^(не менее|не более|от|до|>=|<=|≥|≤|>|<|=)?\s*(-?\d{1,9}(?:[.,]\d{1,6})?)\s*([a-zа-я%°³·]+)?$/);
  if (!m) return;
  const u = m[3] || unit.trim().toLowerCase();
  const [dimension, factor] = Object.prototype.hasOwnProperty.call(scales, u) ? scales[u] : [u, 1];
  const value = Math.round(Number(m[2].replace(",", ".")) * factor * 1e6);
  if (!Number.isSafeInteger(value)) return;
  const op = m[1] || "=";
  return {
    dimension,
    lo: /^(не более|до|<=|≤|<)$/.test(op) ? -Infinity : value,
    hi: /^(не менее|от|>=|≥|>)$/.test(op) ? Infinity : value,
    strict: op === ">" || op === "<",
  };
}
export function diagnosis(values: string[], unit: string) {
  const ranges = values.map((v) => interval(v, unit));
  if (ranges.some((r) => !r || r.dimension !== ranges[0]?.dimension)) return "Разные формулировки или единицы";
  const lo = Math.max(...ranges.map((r) => r!.lo)),
    hi = Math.min(...ranges.map((r) => r!.hi));
  if (lo > hi || (lo === hi && ranges.some((r) => r!.strict && (r!.lo === lo || r!.hi === hi))))
    return "Несовместимые значения";
  return ranges.every((r) => r!.lo === ranges[0]!.lo && r!.hi === ranges[0]!.hi && r!.strict === ranges[0]!.strict)
    ? "Равные границы"
    : "Совместимые границы";
}
export function analyze(items: Item[], rows: Field[]) {
  const targets = new Map(rows.map((r) => [r.key, r]));
  const groups = new Map<string, number[]>();
  const questions = new Set<string>();
  const issues: { label: string; reason: string; indices: number[]; previous?: string; merge?: Item }[] = [];
  const ask = (name: string, values: string[]) =>
    questions.add(
      "Уточните, пожалуйста, требование «" +
        name +
        "»: " +
        [...new Set(values)].map((v) => "«" + v + "»").join(" или ") +
        "? Укажите действующее значение, единицу и условия применения.",
    );
  for (const r of rows) {
    if (r.internal || r.derived || r.key.startsWith("id.") || !r.requirement) continue;
    if (r.clientCheck || r.warning || r.blocked)
      questions.add(
        (r.clientCheck ? r.clientCheck + ". " : "") +
          "Просим подтвердить параметр «" +
          r.name +
          "» (" +
          r.requirement +
          ") и уточнить единицы и условия применения.",
      );
  }
  items.forEach((x, i) => {
    if (
      x.skip ||
      x.internal ||
      !x.value.trim() ||
      /статус поставщика|supplier status|供应商身份/i.test([x.name, x.quote, x.value].join(" "))
    )
      return;
    const row = targets.get(x.key || "");
    if (row?.internal || row?.blocked || x.key?.startsWith("id.")) return;
    const name = row?.name || x.name;
    if (!name) return;
    if (x.measurement)
      questions.add("Уточните значение и единицу измерения параметра «" + name + "» (" + x.value + ").");
    const id = x.key || "name:" + clean(name).toLowerCase();
    if (!groups.has(id)) groups.set(id, []);
    groups.get(id)!.push(i);
  });
  for (const [key, indices] of groups) {
    const row = targets.get(key),
      first = items[indices[0]],
      label = row?.name || first.name!;
    const previous = row?.requirement;
    const values = indices.map((i) => items[i].value.trim());
    if (previous) values.push(previous.trim());
    if (values.length < 2) continue;
    const same = values.every((v) => v === values[0]);
    if (same && indices.length === 1) continue;
    const differentUnits = indices.some((i) => (items[i].unit || "") !== (first.unit || ""));
    const reason = differentUnits
      ? "Разные единицы · проверить"
      : same
        ? "Одинаковое значение"
        : diagnosis(values, first.unit || row?.unit || "");
    let merge: Item | undefined;
    if (
      same &&
      row &&
      !previous &&
      indices.every((i) => {
        const x = items[i];
        return (
          x.file &&
          x.quote &&
          !x.measurement &&
          !x.fromScan &&
          !x.chosen &&
          ["exact", "dictionary"].includes(x.method || "") &&
          x.unit === first.unit
        );
      })
    ) {
      const file = indices.map((i) => items[i].file).join("; "),
        quote = indices.map((i) => items[i].quote).join("\n");
      if (file.length <= 500 && quote.length <= 4000)
        merge = {
          ...first,
          file,
          quote,
          chosen: false,
          remember: false,
          explanation: "Объединены источники: " + indices.length,
        };
    }
    if (differentUnits)
      questions.add("Просим уточнить единицу измерения для параметра «" + label + "» и подтвердить значение.");
    else if (!same && reason !== "Равные границы" && reason !== "Совместимые границы") ask(label, values);
    issues.push({ label, indices, previous, reason, merge });
  }
  return { issues, questions: [...questions] };
}
