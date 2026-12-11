-- 113 (D-321, этап 6б): снимок плана на подписании контракта — неизменяемый. Себестоимость, цена и маржа по позициям,
-- даты этапов (производство, отгрузка, поставка, приёмка), график платежей. Изменения потом идут в прогноз, снимок не трогается.
-- Пересъёмка (после допсоглашения) — новая запись с причиной; прежние снимки остаются.
BEGIN;

CREATE TABLE IF NOT EXISTS deal_plan_baselines (
    id VARCHAR(36) PRIMARY KEY,
    deal_id VARCHAR(36) NOT NULL REFERENCES deals(id),
    seq INTEGER NOT NULL DEFAULT 1,
    deal_version_id VARCHAR(36),
    variant_id VARCHAR(36),
    reason VARCHAR(32) NOT NULL DEFAULT 'contract',
    note TEXT NOT NULL DEFAULT '',
    backfilled BOOLEAN NOT NULL DEFAULT FALSE,
    data JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_by VARCHAR(36) REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_deal_plan_baselines_seq UNIQUE (deal_id, seq)
);
CREATE INDEX IF NOT EXISTS ix_deal_plan_baselines_deal_id ON deal_plan_baselines (deal_id);

COMMIT;
