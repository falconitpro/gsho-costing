export type RoleCode = "manager" | "logistician" | "service_head" | "cd" | "fd" | "gd" | "admin" | "observer" | "purchasing" | "lawyer" | "clerk" | "engineer" | "payroll" | "intl_cn" | "warranty" | "accountant";

export interface Me {
  id: string;
  email: string;
  display_name: string;
  roles: { code: RoleCode; title: string }[];
  acting_roles?: string[];        // D-112: роли ФД / ЗГД сотрудников, которых он сейчас замещает
  perms?: Record<string, number>;   // группа доступа → 0 не видит / 1 видит / 2 редактирует (задача 11)
  security?: MeSecurity;
}

/** Состояние безопасности входа (docs/operations/04): без секретов. */
export interface MeSecurity {
  mfa_enabled: boolean; mfa_policy: "optional" | "required"; mfa_required: boolean; mfa_setup_required: boolean; mfa_available: boolean; mfa_key_status?: "ok" | "dev" | "missing" | "invalid";
  password_must_change: boolean; recovery_left: number; session_mfa: string;
}

/** Право по группе доступа (см. core/roles.py). */
export const can = (me: Me | null | undefined, group: string, level = 1) => !!me && (me.perms?.[group] ?? 0) >= level;

/** D-342: работает в сделке как менеджер — ответственный, его заместитель или участник сделки с полным доступом (решает сервер). */
export const managesDeal = (me: Me, deal: { manager_id: string; i_manage?: boolean }) => !!deal.i_manage || deal.manager_id === me.id;

/** D-342: права внутри сделки для участника: полный доступ — роль менеджера и его уровни полей; просмотр — уровни «видит».
 *  Сервер проверяет то же самое на каждом запросе; здесь — только чтобы показать нужные кнопки и вкладки. */
export function dealMe(me: Me, deal: { my_access?: string; my_perms?: Record<string, number> } | null): Me {
  if (!deal?.my_access) return me;
  const roles = deal.my_access === "full" && !me.roles.some((r) => r.code === "manager")
    ? [...me.roles, { code: "manager" as RoleCode, title: "Менеджер (участник сделки)" }] : me.roles;
  return { ...me, roles, perms: deal.my_perms ?? me.perms };
}

export const STATUS_TITLES: Record<string, string> = {
  draft: "Черновик", logistics_calc: "На расчёте логистики", service_calc: "На расчёте сервиса", calc_ready: "Расчёт сформирован",
  cd_approval: "На утверждении КД", fd_visa: "На визе ФД", gd_visa: "На визе ЗГД", rework: "На доработке",
  approved: "Утверждено", kp_sent: "КП отправлено", won: "Выиграна", lost: "Проиграна", cancelled: "Отменена",
  contract: "Заключение контракта", execution: "Исполнение контракта", closed: "Закрыта",
};

export const COST_ITEMS: [number, string, string][] = [
  [1, "factory_price", "Цена завода (с опциями)"], [2, "domestic_logistics", "Внутрикитайская логистика"],
  [3, "export_formalities", "Экспортные формальности КНР"], [4, "intl_freight", "Международная перевозка"],
  [5, "insurance", "Страхование"], [6, "customs_duty", "Таможенная пошлина"], [7, "import_vat", "НДС (импорт)"],
  [8, "broker_util", "Брокер и СВХ"], [9, "customs_fee", "Таможенный сбор за ДТ"], [10, "util_fee", "Утилизационный сбор"],
  [11, "certification", "Сертификация и разрешения"], [12, "rf_delivery", "Доставка по РФ"],
  [13, "finance", "Финансовые расходы"], [14, "service", "Сервис до наработки"], [15, "warranty_reserve", "Гарантийные случаи (резерв)"],
  [16, "overhead", "Накладные компании"], [17, "local_completion", "Доукомплектование в РФ"],
  [18, "external_commission", "Внешняя комиссия (от цены клиента)"], [19, "manager_commission", "Комиссия менеджера"], [20, "cd_commission", "Комиссия КД"],
];

export const EVENT_TITLES: Record<string, string> = {
  contract: "подписание контракта", client_prepayment: "аванс клиента", lc_opened: "открытие аккредитива", factory_contract: "контракт с заводом",
  factory_prepayment: "предоплата заводу", readiness: "готовность на заводе", shipment: "отгрузка", border: "пересечение границы (CMR)",
  declaration: "выпуск ДТ", delivery: "поставка клиенту", commissioning: "ПНР", runtime: "наработка",
};
export const TERM_UNITS: Record<string, string> = { calendar_days: "календарных дней", working_days: "рабочих дней", weeks: "недель", months: "месяцев", date: "конкретная дата" };
export const PRODUCTION_START: Record<string, string> = { factory_contract: "с подписания контракта с заводом", factory_prepayment: "с предоплаты заводу" };
export const DELIVERY_START: Record<string, string> = { client_contract: "с подписания контракта", client_prepayment: "с аванса клиента", lc_opened: "с открытия аккредитива" };

export interface ProductionTerm { value?: number | null; unit?: string; fixed_date?: string | null; start_event?: string;
  source?: string; set_by?: string | null; set_at?: string | null; comment?: string; fixed?: boolean }   // откуда срок и зафиксирован ли КД / ЗГД (D-065)
export interface DeliveryTerm { unit?: string; start_event?: string; base_plan_days?: number | null }

export interface TechParamRow {
  id?: string; no: number; code: string; name_ru: string; name_zh: string; unit: string; customer_requirement_ru: string; customer_requirement_zh?: string;
  value_ru: string; value_zh: string; comment_ru: string; comment_zh?: string; required: boolean; local_ru: boolean; source?: string; translation_status?: string;
  draft_id?: string; section?: string; req_status?: "match" | "mismatch" | "none" | "unknown";
}
export interface LocalOption {
  per_unit?: boolean;
  id: string; position_id: string; name: string; qty: number; supplier: string; cost: number; currency: string; supplier_lead_days: number; needs_install: boolean;
  install_stage: string; installer: string; install_days: number; install_cost_rub: number; status: string; comment: string; tech_param_id?: string | null;
  param_name_ru?: string | null; param_unit?: string | null; param_value_ru?: string | null;
  vat_rate?: number | null; vat_effective?: number | null; vat_from_contract?: boolean;   // D-312: суммы без НДС; null — «НДС не указан»
}
export interface PositionImage {
  id: string; position_id: string; attachment_id: string; kind: string; source: string; caption: string; has_factory_logo: boolean; in_kp: boolean; kp_order: number;
  send_to_factory: boolean; file_name?: string; url?: string; is_image?: boolean;
}

export interface Position {
  id: string; factory_id: string | null; trademark?: string; model: string; machine_type: string; qty: number; unit_price: number; currency: string;
  options_price: number; options?: { code?: string; name?: string; value?: number | null }[]; basis: string; production_days: number; delivery_days: number; batch_id: string | null;
  production_term?: ProductionTerm; delivery_term?: DeliveryTerm; factory_payments?: PaymentLine[]; factory_payments_offer?: PaymentLine[];
  execution_id?: string | null; offer_id?: string | null;
  logistics?: Record<string, unknown>; service_calc?: Record<string, unknown>; service_hours?: number | null; price_reference?: Record<string, unknown>;
  logistics_params?: Record<string, { name: string; value: unknown; unit: string }>;
  tech_params?: Record<string, { name: string; value: unknown; unit: string }>;
  rfq_import_id?: string | null;
  machine_type_id?: string | null; client_type_text?: string; type_from_catalog?: boolean; type_block?: string;   // D-352
  tech_param_rows?: TechParamRow[]; local_options?: LocalOption[]; images?: PositionImage[];
}
export interface Variant {
  id: string; name: string; position_ids: string[]; price_rub?: number | null; service_in_kp: boolean; client_payments: PaymentLine[];
  overhead_pct_override?: number | null; is_default?: boolean; in_kp?: boolean;
  price_currency?: string | null; price_amount?: number | null; price_fx_rate?: number | null;
  price_vat_included?: boolean; price_vat_pct?: number | null; price_input_amount?: number | null; price_input_currency?: string | null; price_input_units?: number | null;   // цена введена с НДС / без (D-066)
}
export interface PaymentLine { no: number; share_pct?: number; amount?: number; event: string; offset_days: number; offset_kind?: string; via?: string; guarantee?: string; guarantee_pct?: number; guarantee_months?: number }
export interface Batch { id: string; name: string; route: string; transport_units: number; transit_days: number; customs_days: number; rf_delivery_days?: number; border_planned?: string | null; border_actual?: string | null; allocation: string; items: Record<string, unknown> }

export interface Deal {
  can_purge?: boolean; start_type?: { name: string; pending: boolean; archived: boolean };
  id: string; number: string; client_id: string; client_name?: string; contact: string; site: string; region: string; requested_at: string; created_at?: string;
  kp_due: string | null; kp_due_time?: string; tender_platform?: string; tender_number?: string; seller?: import("./components/DealSeller").Seller; seller_entity_id?: string | null; priority: string; status: string; manager_id: string; my_access?: "view" | "full" | ""; i_manage?: boolean; my_perms?: Record<string, number>; base_currency: string; service_flag: boolean;
  target_hours: number | null; client_payments: PaymentLine[]; client_payment_wishes?: string; bank_guarantee?: Record<string, unknown>;
  positions: Position[]; variants: Variant[]; batches: Batch[]; offer?: Variant | null; payment_terms_set?: boolean;
  now?: import("./components/DealHeader").Now; decision_expected_on?: string | null; status_checked_on?: string | null; status_check_note?: string; checks?: string[]; check_items?: { group: string; tab: string; position_id: string | null; fields: string[]; tech: string[] }[]; report_date?: string | null; current_version_no: number; outcome?: string | null; outcome_reason?: string; outcome_partial?: boolean; outcome_codes?: string[]; competitor?: string; status_detail?: string; archived_at?: string | null; archive_reason?: string; legal_review?: { status?: string; comment?: string; by?: string; at?: string } | null; contract_steps?: Record<string, unknown>; logistics_done: boolean; service_done: boolean;
  has_alternatives?: boolean; won_variant_id?: string | null; parent_deal_id?: string | null; request_group_id?: string | null;
  kp_brand?: string; kp_images_mode?: string; contract_number?: string; contract_signed_at?: string | null; factory_contract_signed_at?: string | null; factory_contract_number?: string | null;
  in_execution?: boolean;
}

export interface CashGap { amount_rub: number; starts_on: string | null; days: number }
export interface CashflowPoint { on: string; inflow: number; outflow: number; balance: number }
export interface Sensitivity { margin_delta_pct_per_1pct_fx: number; margin_delta_rub_per_1pct_fx: number; breakeven_fx_factor: number | null; breakeven_rate_base_ccy: number | null }
export interface DeliveryTermResult { start_event: string; start_on: string; delivery_on: string; calc_days: number; unit: string; reserve_pct: number; with_reserve: number; promised: number; text: string; install_days: number; operational_promised?: number | null; target_on?: string | null }
export interface ScenarioResult {
  variant_id: string; scenario: string; items_rub: Record<string, number>; cost_total_rub: number; cost_total_base_ccy: number;
  price_rub: number | null; margin_pct: number | null; markup_pct: number | null; profit_rub: number | null; profit_before_finance_rub: number | null;
  cash_gap: CashGap; cashflow: CashflowPoint[]; finance_breakdown: Record<string, number>; delivery_days: number; sensitivity?: Sensitivity | null;
  payment_dates?: { no: number; event: string; on: string; amount_rub: number; via: string; default: boolean }[];
  client_fx_diff_rub?: number;
  vat?: { pct: number; from_client_rub: number; input_rub?: number; import_deducted: boolean; import: { on: string; amount_rub: number }[]; budget: { quarter: string; amount_rub: number; dates: string[] }[] }; guarantee_cost_rub?: number;
  defaults_used?: Record<string, boolean>;
  positions?: { position_id: string; items_rub: Record<string, number>; items_fx?: Record<string, { amount: number; currency: string }> }[];
}
export interface FxComponent {
  payment_ref: string; currency: string; on: string; t_days: number; k_cbr: number; comp_a_forward: number; comp_b_trend: number; comp_c_season: number;
  season_spread: [number, number]; comp_g_expert: number | null; weights: [number, number, number]; forecast: number; dk_pct: Record<string, number>;
  rate_by_scenario: Record<string, number>; fixed: boolean;
}
export interface CalcResponse {
  group_chain?: any;   // маржа группы через компанию группы (D-161), есть при праве «Цепочка компаний группы»
  fd_declined?: { comment: string; at: string | null; user: string } | null;
  input: { variants?: {id: string; model_prices?: {plan?: import("./components/ModelPrices").PricePlan}}[]; base_currency: string; calc_date?: string; fx: { as_of: string; rates: Record<string, number>; source: string; note?: string }; thresholds: { margin_threshold_pct: number } };
  result: { variants: Record<string, Record<string, ScenarioResult>>; fx_components: FxComponent[]; approval: { financial: boolean; general: boolean; reasons: string[] }; warnings: string[] };
  threshold_by_variant?: Record<string, number>; margin_scale?: { up_to_rub: number | null; pct: number }[];
  sales_vat_pct?: number; contract_currency?: { code: string; source: string; rate: number | null };
  deal_currency?: { code: string; chosen: string | null; offer: string };
  units?: Record<string, number>;
  negotiated?: Record<string, { price_rub?: number; first_rub?: number; revision_no?: number; client_payments?: PaymentLine[]; step_no?: number }>;
  production?: Record<string, import("./components/ProductionTermBlock").ProductionInfo>; can_edit_production?: boolean;
  approval_flags: Record<string, boolean>; threshold_pct: number; warnings: string[]; comments: { from: string; item: string; ref: string; comment: string }[];
  factory_price_history?: { model: string; unit_price: number; currency: string; on: string }[];
  client_kp_history?: { deal: string; variant: string; price_rub: number; unit_price_rub?: number | null; status: string; version_no?: number; on?: string;
    qty?: number; currency?: string; unit_price?: number | null; total?: number | null; models?: string[] }[]; status: string;
  cd_checks?: string[];
  terms?: Record<string, { position_id: string; model: string; delivery_term: DeliveryTermResult | null; events: Record<string, string> }[]>;
  payment_terms?: { client_payments: PaymentLine[]; client_payment_wishes: string; bank_guarantee: Record<string, unknown>; default_client: PaymentLine[]; default_factory: PaymentLine[];
    advance_guarantee_default: { enabled: boolean; mode: string; value: number };
    positions: { id: string; model: string; factory_payments: PaymentLine[]; factory_payments_offer: PaymentLine[]; delivery_term: DeliveryTerm; production_term: ProductionTerm }[] };
  events?: Record<string, string>; kp_brand?: string; kp_images_mode?: string;
}
export interface Task { id: string; deal_id: string; deal_number: string; title: string; role: string; block: string; due: string; overdue: boolean; deal_status: string;
  days_left?: number; client_name?: string; site?: string; equipment?: string; hint?: string; tab?: string; can_close?: boolean; kind?: string; url?: string }

export interface Stage {
  id: string; code: string; title: string; planned_on: string | null; actual_on: string | null; amount?: number | null; currency: string; actual_amount?: number | null; amount_rub_net?: number | null; with_vat?: boolean; ref_rate?: number | null;
  responsible_roles: string[]; kind: string; finance?: { status: string; transaction_id: string; url: string }; position_id: string | null; position: string | null; batch_id: string | null; batch: string | null; note: string; done: boolean; overdue: boolean; can_set: boolean;
  baseline_on?: string | null; refined_on?: string | null; refined_note?: string; deviation_days?: number | null;
  factory_date?: boolean; history?: { kind: string; kind_title: string; on: string | null; note: string; by_name: string; at: string }[];
  can_mark_actual?: boolean; in_supply?: boolean;
}
