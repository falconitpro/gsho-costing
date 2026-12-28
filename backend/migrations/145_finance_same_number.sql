-- D-344: номер платёжки не уникален — операции с одним номером и разными суммами должны проводиться обе.
-- Данные не меняются: уникальный индекс заменён обычным, дубли определяет services/finance/dedup.py.
DROP INDEX IF EXISTS uq_fin_tx_account_extref;
CREATE INDEX IF NOT EXISTS ix_fin_tx_account_extref ON finance_transactions (account_id, external_ref) WHERE external_ref <> '';
