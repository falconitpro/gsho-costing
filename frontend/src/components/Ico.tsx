import type { ReactElement } from "react";

/** D-222: иконки действий и разделов в двухцветном стиле (согласовано владельцем 29.11): контур + лёгкая заливка цветом.
 *  Цвет — currentColor (задаётся у кнопки или классом), закрытые формы — класс .ico-f (заливка 16 %), линии — .ico-l. */
export type IcoName = "home" | "deals" | "clients" | "assign" | "board" | "summary" | "finance" | "approve" | "send" | "bell" | "open"
  | "search" | "money" | "clock" | "doc" | "alert" | "download" | "machine" | "gear" | "box" | "route";

const P: Record<IcoName, ReactElement> = {
  home: <path className="ico-f" d="M3.5 10.5 12 3.5l8.5 7V19a1.5 1.5 0 0 1-1.5 1.5h-4.5v-6h-5v6H5A1.5 1.5 0 0 1 3.5 19z" />,
  deals: <><rect className="ico-f" x="3" y="7" width="18" height="13" rx="2.5" /><path className="ico-l" d="M8.5 7V5.5A1.5 1.5 0 0 1 10 4h4a1.5 1.5 0 0 1 1.5 1.5V7M3 12.5h18" /></>,
  clients: <><path className="ico-f" d="M4.5 20.5V5.5A1.5 1.5 0 0 1 6 4h7a1.5 1.5 0 0 1 1.5 1.5v15z" /><path className="ico-l" d="M14.5 9.5h3.5a1.5 1.5 0 0 1 1.5 1.5v9.5M8 8h3M8 11.5h3M8 15h3M2.5 20.5h19" /></>,
  assign: <><rect className="ico-f" x="4.5" y="4.5" width="15" height="16.5" rx="2.5" /><path className="ico-l" d="M9 4.5V3h6v1.5M8.5 13l2.5 2.5 4.5-5" /></>,
  board: <><rect className="ico-f" x="3.5" y="4" width="4.5" height="15" rx="1.5" /><rect className="ico-f" x="9.75" y="4" width="4.5" height="10" rx="1.5" /><rect className="ico-f" x="16" y="4" width="4.5" height="7" rx="1.5" /></>,
  summary: <><path className="ico-l" d="M4 20.5h16" /><rect className="ico-f" x="5" y="11" width="3.5" height="7" rx="1" /><rect className="ico-f" x="10.25" y="6" width="3.5" height="12" rx="1" /><rect className="ico-f" x="15.5" y="9" width="3.5" height="9" rx="1" /></>,
  finance: <><rect className="ico-f" x="3" y="6" width="18" height="14" rx="3" /><path className="ico-l" d="M3 10h18M15.5 15h2.5" /></>,
  approve: <><circle className="ico-f" cx="12" cy="12" r="8.5" /><path className="ico-l" d="M8.5 12.2l2.4 2.4 4.6-5" /></>,
  send: <><path className="ico-f" d="M20.5 3.5 3.5 10.5l6.8 2.7 2.7 6.8z" /><path className="ico-l" d="M10.3 13.2 20.5 3.5" /></>,
  bell: <><path className="ico-f" d="M6 16.5V11a6 6 0 0 1 12 0v5.5l1.5 1.5h-15z" /><path className="ico-l" d="M10 20.5a2 2 0 0 0 4 0" /></>,
  open: <><rect className="ico-f" x="4" y="6" width="14" height="14" rx="2.5" /><path className="ico-l" d="M13.5 3.5h7v7M20.5 3.5l-9 9" /></>,
  search: <><circle className="ico-f" cx="11" cy="11" r="6.5" /><path className="ico-l" d="M16 16l4.5 4.5" /></>,
  money: <><rect className="ico-f" x="3" y="6" width="18" height="12" rx="2.5" /><circle className="ico-l" cx="12" cy="12" r="2.6" /><path className="ico-l" d="M6.5 9.5v5M17.5 9.5v5" /></>,
  clock: <><circle className="ico-f" cx="12" cy="12" r="8.5" /><path className="ico-l" d="M12 7.5V12l3 2" /></>,
  doc: <><path className="ico-f" d="M6 3.5h8l4.5 4.5v12.5H6z" /><path className="ico-l" d="M14 3.5V8h4.5M9 12.5h6M9 16h6" /></>,
  machine: <><path className="ico-f" d="M3 14.5V11a1.5 1.5 0 0 1 1.5-1.5H9l1.5-3h5l1 3h2A1.5 1.5 0 0 1 20 11v3.5z" /><path className="ico-l" d="M2.5 14.5h19M7 18.5a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM17 18.5a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM20 11.5l2-2" /></>,
  gear: <><path className="ico-f" d="M12 3.5l1.6 2.2 2.7-.6.6 2.7 2.4 1.4-1.2 2.5 1.2 2.5-2.4 1.4-.6 2.7-2.7-.6L12 20.5l-1.6-2.2-2.7.6-.6-2.7-2.4-1.4 1.2-2.5-1.2-2.5 2.4-1.4.6-2.7 2.7.6z" /><path className="ico-l" d="M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z" /></>,
  box: <><path className="ico-f" d="M3.5 8 12 4l8.5 4v8.5L12 20.5l-8.5-4z" /><path className="ico-l" d="M3.5 8 12 12l8.5-4M12 12v8.5M7.75 6l8.5 4" /></>,
  route: <><path className="ico-f" d="M6 9.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5zM18 19.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z" /><path className="ico-l" d="M8.5 7h7a3 3 0 0 1 0 6h-7a3 3 0 0 0 0 6h7" /></>,
  download: <><path className="ico-f" d="M4 15.5v3A2 2 0 0 0 6 20.5h12a2 2 0 0 0 2-2v-3z" /><path className="ico-l" d="M12 3.5v11M7.5 10l4.5 4.5 4.5-4.5" /></>,
  alert: <><path className="ico-f" d="M12 3.5 21 19.5H3z" /><path className="ico-l" d="M12 9.5v4.5M12 16.8v.2" /></>,
};

export default function Ico({ name, size = 18, label }: { name: IcoName; size?: number; label?: string }) {
  return (
    <svg className="ico" width={size} height={size} viewBox="0 0 24 24" role={label ? "img" : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
      {P[name]}
    </svg>);
}
