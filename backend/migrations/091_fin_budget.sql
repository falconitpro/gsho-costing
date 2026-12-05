-- D-287: финансовое планирование, этап 5 — БДР: статьи бюджета, статьи банковских расходов, запомненные статьи контрагентов
CREATE TABLE IF NOT EXISTS fin_budget_items (
    code VARCHAR(16) PRIMARY KEY,
    title VARCHAR(255) NOT NULL,
    kind VARCHAR(16) NOT NULL DEFAULT 'opex',
    sort INTEGER NOT NULL DEFAULT 100,
    is_active BOOLEAN NOT NULL DEFAULT true
);
CREATE TABLE IF NOT EXISTS fin_tx_budget (
    transaction_id VARCHAR(36) PRIMARY KEY REFERENCES finance_transactions(id) ON DELETE CASCADE,
    item_code VARCHAR(16) NOT NULL REFERENCES fin_budget_items(code),
    auto BOOLEAN NOT NULL DEFAULT false,
    assigned_by VARCHAR(36),
    assigned_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_fin_tx_budget_item_code ON fin_tx_budget (item_code);
CREATE TABLE IF NOT EXISTS fin_budget_rules (
    cp_key VARCHAR(255) PRIMARY KEY,
    item_code VARCHAR(16) NOT NULL REFERENCES fin_budget_items(code),
    created_by VARCHAR(36),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
INSERT INTO fin_budget_items (code, title, kind, sort) VALUES
    ('payroll', 'Оплата труда (ФОТ)', 'opex', 10),
    ('payroll_tax', 'Налоги и взносы с ФОТ', 'opex', 20),
    ('rent', 'Аренда офиса и склада', 'opex', 30),
    ('office', 'Офис и хозяйственные расходы', 'opex', 40),
    ('transport', 'Транспорт и ГСМ', 'opex', 50),
    ('it', 'Связь, IT и программы', 'opex', 60),
    ('marketing', 'Маркетинг, выставки, реклама', 'opex', 70),
    ('travel', 'Командировки', 'opex', 80),
    ('bank', 'Банковские расходы', 'opex', 90),
    ('legal', 'Юридические и консультационные услуги', 'opex', 100),
    ('other_opex', 'Прочие операционные расходы', 'opex', 110),
    ('taxes', 'Налоги (кроме НДС и взносов)', 'other', 200),
    ('interest', 'Проценты по кредитам', 'other', 210),
    ('other', 'Прочие расходы', 'other', 220)
ON CONFLICT (code) DO NOTHING;
