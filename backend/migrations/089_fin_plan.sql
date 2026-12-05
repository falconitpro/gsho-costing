-- D-284: финансовое планирование, этап 1 — версии плана на год и строки плана (показатель × направление × месяц)
CREATE TABLE IF NOT EXISTS fin_plan_versions (
    id VARCHAR(36) PRIMARY KEY,
    year INTEGER NOT NULL,
    title VARCHAR(255) NOT NULL DEFAULT '',
    kind VARCHAR(16) NOT NULL DEFAULT 'budget',
    status VARCHAR(16) NOT NULL DEFAULT 'draft',
    fx_rates JSONB NOT NULL DEFAULT '{}'::jsonb,
    based_on_id VARCHAR(36),
    reason TEXT NOT NULL DEFAULT '',
    comment TEXT NOT NULL DEFAULT '',
    created_by VARCHAR(36),
    approved_by VARCHAR(36),
    approved_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT ck_fin_plan_status CHECK (status in ('draft','approved','archived'))
);
CREATE INDEX IF NOT EXISTS ix_fin_plan_year_status ON fin_plan_versions (year, status);
CREATE TABLE IF NOT EXISTS fin_plan_lines (
    id VARCHAR(36) PRIMARY KEY,
    version_id VARCHAR(36) NOT NULL REFERENCES fin_plan_versions(id) ON DELETE CASCADE,
    metric VARCHAR(16) NOT NULL,
    line VARCHAR(16) NOT NULL,
    entity_key VARCHAR(36) NOT NULL DEFAULT '',
    manager_key VARCHAR(36) NOT NULL DEFAULT '',
    month INTEGER NOT NULL,
    amount NUMERIC(18, 2) NOT NULL,
    CONSTRAINT uq_fin_plan_line UNIQUE (version_id, metric, line, entity_key, manager_key, month),
    CONSTRAINT ck_fin_plan_month CHECK (month between 1 and 12),
    CONSTRAINT ck_fin_plan_amount CHECK (amount >= 0)
);
CREATE INDEX IF NOT EXISTS ix_fin_plan_lines_version_id ON fin_plan_lines (version_id);
