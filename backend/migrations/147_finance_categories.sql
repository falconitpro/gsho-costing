-- D-347: статья банковской операции, указанная человеком, и правило «для этого контрагента — всегда».
-- Статьи расходов бюджета хранятся, как раньше, в fin_tx_budget; здесь — остальные (поставщики, займы, депозиты …).
CREATE TABLE IF NOT EXISTS finance_tx_categories (
    transaction_id varchar(36) PRIMARY KEY REFERENCES finance_transactions(id) ON DELETE CASCADE,
    code varchar(24) NOT NULL,
    assigned_by varchar(36),
    assigned_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_finance_tx_categories_code ON finance_tx_categories (code);
CREATE TABLE IF NOT EXISTS finance_category_rules (
    cp_key varchar(255) NOT NULL,
    direction varchar(3) NOT NULL,
    code varchar(24) NOT NULL,
    created_by varchar(36),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (cp_key, direction)
);
CREATE TABLE IF NOT EXISTS finance_views (
    id varchar(36) PRIMARY KEY,
    user_id varchar(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title varchar(80) NOT NULL,
    query varchar(1000) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_finance_views_user_title UNIQUE (user_id, title)
);
