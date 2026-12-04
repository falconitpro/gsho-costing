-- D-262: ИНН другой стороны банковской операции (из выписки) — связь с контрагентом справочника по ИНН
ALTER TABLE finance_transactions ADD COLUMN IF NOT EXISTS counterparty_inn VARCHAR(12) NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS ix_finance_transactions_counterparty_inn ON finance_transactions (counterparty_inn);
