// Ответ 422 от проверки полей на сервере — список [{loc, type, msg}], а не строка: без разбора пользователь видел только «HTTP 422».
type FieldError = { loc?: unknown[]; type?: string; msg?: string };

const FIELDS: Record<string, string> = {
  amount: "Сумма", amount_tx: "Сумма из операции", amount_obligation: "Сумма в валюте обязательства", sell_amount: "Продано", buy_amount: "Куплено",
  fee_amount: "Комиссия банка", rate: "Курс", fx_rate: "Курс", fx_on: "Дата курса", threshold: "Порог разрыва", as_of: "Дата и время",
  booked_at: "Дата и время операции", executed_at: "Дата и время операции", currency: "Валюта",
};

const reason = (e: FieldError) => {
  const t = e.type || "";
  if (t === "missing") return "не заполнено";
  if (/^(decimal|float|int)_/.test(t)) return "введите число, например 562197,66";
  if (/^(date|datetime)_/.test(t)) return "проверьте дату и время";
  return "неверное значение";
};

/** Текст ошибки для пользователя: строка или message сервера; для списка — «Сумма: введите число…»; иначе HTTP-код. */
export function errorMessage(status: number, detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail) && detail.length) {
    const rows = (detail as FieldError[]).map((e) => {
      const name = [...(e.loc || [])].reverse().find((x): x is string => typeof x === "string" && x !== "body" && x !== "query");
      return name ? `${FIELDS[name] || `Поле «${name}»`}: ${reason(e)}` : `Проверьте заполнение полей: ${reason(e)}`;
    });
    return [...new Set(rows)].join("; ");
  }
  return (detail as { message?: string } | null)?.message || `HTTP ${status}`;
}
