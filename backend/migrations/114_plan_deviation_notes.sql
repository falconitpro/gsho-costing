-- 114 (D-322, этап 6в): план/факт по позициям и группам поставки. Отклонения сверх порога (срок > 5 дней, маржа > 2 п.п.)
-- записываются и уходят задачей ответственному — указать причину. Итоговая сводка при закрытии план/факта.
BEGIN;

CREATE TABLE IF NOT EXISTS plan_deviation_notes (
    id VARCHAR(36) PRIMARY KEY,
    deal_id VARCHAR(36) NOT NULL REFERENCES deals(id),
    baseline_id VARCHAR(36),
    key VARCHAR(80) NOT NULL,
    kind VARCHAR(16) NOT NULL DEFAULT 'date',
    title VARCHAR(255) NOT NULL DEFAULT '',
    position_id VARCHAR(36),
    batch_id VARCHAR(36),
    role VARCHAR(32) NOT NULL DEFAULT '',
    plan_value VARCHAR(32) NOT NULL DEFAULT '',
    fact_value VARCHAR(32) NOT NULL DEFAULT '',
    deviation NUMERIC(20, 6),
    deviation_now NUMERIC(20, 6),
    reason TEXT NOT NULL DEFAULT '',
    status VARCHAR(16) NOT NULL DEFAULT 'open',
    task_id VARCHAR(36),
    explained_by VARCHAR(36) REFERENCES users(id),
    explained_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_plan_deviation_notes_key UNIQUE (deal_id, key)
);
CREATE INDEX IF NOT EXISTS ix_plan_deviation_notes_deal_id ON plan_deviation_notes (deal_id);

ALTER TABLE deals ADD COLUMN IF NOT EXISTS closing_summary JSONB;

COMMIT;
