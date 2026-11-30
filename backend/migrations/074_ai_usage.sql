-- 074 (D-228): учёт обращений к ИИ — кто, задача, провайдер, модель, токены, стоимость, итог. Без текста вопросов и ответов.
BEGIN;
CREATE TABLE IF NOT EXISTS ai_usage (
    id VARCHAR(36) PRIMARY KEY,
    at TIMESTAMPTZ NOT NULL DEFAULT now(),
    user_id VARCHAR(36),
    task VARCHAR(32) NOT NULL,
    provider VARCHAR(32) NOT NULL DEFAULT '',
    model VARCHAR(160) NOT NULL DEFAULT '',
    tokens_in INTEGER NOT NULL DEFAULT 0,
    tokens_out INTEGER NOT NULL DEFAULT 0,
    cost_rub NUMERIC(12, 4),
    ok BOOLEAN NOT NULL DEFAULT TRUE,
    error VARCHAR(64) NOT NULL DEFAULT '',
    ms INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_ai_usage_at ON ai_usage (at);
CREATE INDEX IF NOT EXISTS ix_ai_usage_user_at ON ai_usage (user_id, at);
COMMIT;
