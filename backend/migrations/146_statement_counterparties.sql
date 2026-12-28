-- D-346: карточки контрагентов из банковских выписок и фоновое заполнение реквизитов по ИНН.
ALTER TABLE counterparties ADD COLUMN IF NOT EXISTS source varchar(16) NOT NULL DEFAULT '';
ALTER TABLE counterparties ADD COLUMN IF NOT EXISTS needs_review boolean NOT NULL DEFAULT false;
ALTER TABLE counterparties ADD COLUMN IF NOT EXISTS suggested_kind varchar(16) NOT NULL DEFAULT '';
ALTER TABLE counterparties ADD COLUMN IF NOT EXISTS is_foreign boolean NOT NULL DEFAULT false;
ALTER TABLE counterparties ADD COLUMN IF NOT EXISTS tax_number varchar(32) NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS registry_fills (
    id varchar(36) PRIMARY KEY,
    kind varchar(16) NOT NULL,
    owner_id varchar(36) NOT NULL,
    inn varchar(12) NOT NULL,
    status varchar(16) NOT NULL,
    source varchar(16) NOT NULL,
    attempts integer NOT NULL,
    next_at timestamptz,
    error varchar(300) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_registry_fills_owner UNIQUE (kind, owner_id)
);
CREATE INDEX IF NOT EXISTS ix_registry_fills_due ON registry_fills (status, next_at);
-- «000000000000» — банк не указал ИНН физлица: разные люди не должны объединяться под одним номером.
UPDATE finance_transactions SET counterparty_inn = '' WHERE counterparty_inn IN ('0000000000', '000000000000');
