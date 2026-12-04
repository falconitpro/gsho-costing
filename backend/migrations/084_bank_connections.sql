-- D-266: автоматическая загрузка банковской выписки по счёту (API банка) — выписка попадает в предпросмотр
CREATE TABLE IF NOT EXISTS bank_connections (
    id VARCHAR(36) PRIMARY KEY,
    account_id VARCHAR(36) NOT NULL REFERENCES finance_accounts(id),
    provider VARCHAR(24) NOT NULL,
    enabled BOOLEAN NOT NULL DEFAULT false,
    mode VARCHAR(16) NOT NULL DEFAULT 'preview',
    token_blob TEXT NOT NULL DEFAULT '',
    token_kid VARCHAR(16) NOT NULL DEFAULT '',
    token_expires_at TIMESTAMPTZ,
    oauth_state VARCHAR(64) NOT NULL DEFAULT '',
    loaded_through DATE,
    last_sync_at TIMESTAMPTZ,
    last_ok_at TIMESTAMPTZ,
    last_error TEXT NOT NULL DEFAULT '',
    last_batch_id VARCHAR(36),
    created_by VARCHAR(36),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_bank_connection_account ON bank_connections (account_id);
