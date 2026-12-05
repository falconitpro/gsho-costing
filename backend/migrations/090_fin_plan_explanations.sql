-- D-286: финансовое планирование, этап 4 — объяснения отклонений факта от плана («блок ответов»)
CREATE TABLE IF NOT EXISTS fin_plan_explanations (
    id VARCHAR(36) PRIMARY KEY,
    year INTEGER NOT NULL,
    month INTEGER NOT NULL,
    metric VARCHAR(16) NOT NULL,
    line VARCHAR(16) NOT NULL,
    plan NUMERIC(18, 2) NOT NULL,
    fact NUMERIC(18, 2) NOT NULL,
    factors JSONB NOT NULL DEFAULT '{}'::jsonb,
    responsible_id VARCHAR(36),
    due_on DATE NOT NULL,
    status VARCHAR(16) NOT NULL DEFAULT 'requested',
    reason_code VARCHAR(16) NOT NULL DEFAULT '',
    comment TEXT NOT NULL DEFAULT '',
    expected_on DATE,
    expected_amount NUMERIC(18, 2),
    measure TEXT NOT NULL DEFAULT '',
    answered_by VARCHAR(36),
    answered_at TIMESTAMPTZ,
    reviewed_by VARCHAR(36),
    reviewed_at TIMESTAMPTZ,
    review_comment TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_fin_plan_expl UNIQUE (year, month, metric, line),
    CONSTRAINT ck_fin_plan_expl_status CHECK (status in ('requested','answered','accepted','returned'))
);
CREATE INDEX IF NOT EXISTS ix_fin_plan_explanations_responsible_id ON fin_plan_explanations (responsible_id);
