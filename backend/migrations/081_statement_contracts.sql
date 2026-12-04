-- D-263: договор из назначения платежа банковской выписки — отметка «реквизиты не подтверждены» и связь операции с договором
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS unconfirmed BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS unconfirmed_since DATE;
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS confirmed_by VARCHAR(36);
ALTER TABLE contracts ADD COLUMN IF NOT EXISTS confirmed_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS ix_contracts_unconfirmed ON contracts (unconfirmed);
ALTER TABLE finance_transactions ADD COLUMN IF NOT EXISTS contract_id VARCHAR(36);
CREATE INDEX IF NOT EXISTS ix_finance_transactions_contract_id ON finance_transactions (contract_id);
