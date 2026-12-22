-- Незавершённая отправка переживает откат основной транзакции. Без внешнего
-- ключа на deals: независимая фиксация при удержании блокировки сделки.
CREATE TABLE IF NOT EXISTS kp_send_pending (
    deal_id varchar(36) PRIMARY KEY,
    dispatch_key varchar(64) NOT NULL UNIQUE,
    request_hash varchar(64),
    step_id varchar(36),
    actor_id varchar(36) NOT NULL,
    version_id varchar(36) NOT NULL,
    revision_no integer NOT NULL,
    file_hash varchar(64) NOT NULL,
    recipients jsonb NOT NULL,
    subject text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE kp_dispatches ADD COLUMN IF NOT EXISTS request_hash varchar(64);
