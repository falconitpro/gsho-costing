-- Одна отметка на дату выпуска: адресаты месяца и квартала определяются вместе.
CREATE TABLE IF NOT EXISTS finance_report_runs (
    scheduled_at timestamptz PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS finance_report_issues (
    id varchar(36) PRIMARY KEY,
    user_id varchar(36) NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    period_kind varchar(8) NOT NULL,
    date_from date NOT NULL,
    date_to date NOT NULL,
    scheduled_at timestamptz NOT NULL,
    generated_at timestamptz,
    status varchar(8) NOT NULL DEFAULT 'pending',
    attempts integer NOT NULL DEFAULT 0,
    last_attempt_at timestamptz,
    error_code varchar(64),
    warnings jsonb NOT NULL DEFAULT '[]',
    xlsx bytea,
    pdf bytea,
    read_at timestamptz,
    CONSTRAINT uq_finance_report_issue UNIQUE (user_id, period_kind, date_from),
    CHECK (period_kind IN ('month','quarter') AND date_from <= date_to),
    CHECK (status IN ('pending','failed','ready')),
    CHECK ((status='ready' AND generated_at IS NOT NULL AND xlsx IS NOT NULL AND pdf IS NOT NULL) OR
           (status<>'ready' AND generated_at IS NULL AND xlsx IS NULL AND pdf IS NULL AND read_at IS NULL))
);
