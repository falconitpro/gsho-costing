CREATE TABLE IF NOT EXISTS contract_risk_reviews (
    id varchar(36) PRIMARY KEY,
    contract_id varchar(36) NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
    source jsonb NOT NULL,
    status varchar(16) NOT NULL,
    result jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_by varchar(36) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_contract_risk_reviews_contract_id ON contract_risk_reviews(contract_id);
