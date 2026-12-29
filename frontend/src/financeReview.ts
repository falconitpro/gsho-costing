type Row = {
  account_id?: string | null; account_title?: string;
  proposal?: { code: string; title: string; confidence: string } | null;
  currency: string; direction?: string; amount: string | null;
};

export function byConfidence<T extends Row>(rows: T[], level: string): T[] {
  return level ? rows.filter(r => r.proposal?.confidence === level) : rows;
}

export type Grouping = "article" | "account" | "both";
export function previewTotals(rows: Row[], grouping: Grouping = "article") {
  type Total = { key: string; title: string; currency: string; count: number; incoming: bigint; outgoing: bigint };
  const groups = new Map<string, Total>();
  const currencies = new Map<string, Total>();
  for (const { proposal, currency, direction, amount, account_id, account_title } of rows) {
    if (!proposal || !currency || !amount || !/^\d+(?:\.\d{1,2})?$/.test(amount) ||
        (direction !== "in" && direction !== "out")) return null;
    const [whole, fraction = ""] = amount.split(".");
    const cents = BigInt(whole + fraction.padEnd(2, "0"));
    function add(map: Map<string, Total>, key: string, title: string) {
      const entry = map.get(key) ?? { key, title, currency, count: 0, incoming: 0n, outgoing: 0n };
      entry.count++;
      if (direction === "in") entry.incoming += cents;
      else entry.outgoing += cents;
      map.set(key, entry);
    }
    const account = account_title || "Счёт не указан";
    const key = JSON.stringify([currency, grouping === "account" ? null : proposal.code,
      grouping === "article" ? null : account_id]);
    const title = grouping === "account" ? account : grouping === "both" ? proposal.title + " · " + account : proposal.title;
    add(groups, key, title);
    add(currencies, currency, "Итого");
  }
  const sorted = (map: Map<string, Total>) => [...map.values()].sort((a, b) =>
    a.currency.localeCompare(b.currency) || a.title.localeCompare(b.title, "ru"));
  return { articles: sorted(groups), totals: sorted(currencies) };
}

export function decimal(cents: bigint) {
  return String(cents / 100n) + "." + String(cents % 100n).padStart(2, "0");
}
