-- «Персонал», этап 1: дела расчётного участка, отсутствия, ведомости, расчётный период, настройки сроков, остатки отпуска.
-- Только новые таблицы и одна новая колонка work_tasks.hr_case_id. История дел и периодов — только добавление (триггер).
BEGIN;
CREATE TABLE IF NOT EXISTS hr_absences (
    id VARCHAR(36) NOT NULL,
    employer_id VARCHAR(36) NOT NULL,
    employee_id VARCHAR(36) NOT NULL,
    employment_id VARCHAR(36) NOT NULL,
    kind VARCHAR(16) NOT NULL,
    date_from DATE NOT NULL,
    date_to DATE,
    status VARCHAR(16) NOT NULL,
    by_schedule BOOLEAN NOT NULL,
    ext_no_enc TEXT NOT NULL,
    kid VARCHAR(16) NOT NULL,
    zup_posted_on DATE,
    zup_doc_no VARCHAR(64) NOT NULL,
    zup_confirm VARCHAR(16) NOT NULL,
    case_id VARCHAR(36),
    cancel_reason TEXT NOT NULL,
    version INTEGER NOT NULL,
    created_by VARCHAR(36),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(employer_id) REFERENCES legal_entities (id),
    FOREIGN KEY(employee_id) REFERENCES hr_employees (id),
    FOREIGN KEY(employment_id) REFERENCES hr_employments (id),
    FOREIGN KEY(created_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_absences_date_from ON hr_absences (date_from);
CREATE INDEX IF NOT EXISTS ix_hr_absences_case_id ON hr_absences (case_id);
CREATE INDEX IF NOT EXISTS ix_hr_absences_employment_id ON hr_absences (employment_id);
CREATE INDEX IF NOT EXISTS ix_hr_absences_employer_id ON hr_absences (employer_id);
CREATE INDEX IF NOT EXISTS ix_hr_absences_employee_id ON hr_absences (employee_id);
CREATE TABLE IF NOT EXISTS hr_payroll_sheets (
    id VARCHAR(36) NOT NULL,
    employer_id VARCHAR(36) NOT NULL,
    period DATE NOT NULL,
    kind VARCHAR(16) NOT NULL,
    ext_no VARCHAR(64) NOT NULL,
    ext_date DATE,
    headcount INTEGER,
    amount_enc TEXT NOT NULL,
    kid VARCHAR(16) NOT NULL,
    pay_due DATE,
    review_status VARCHAR(16) NOT NULL,
    handover_status VARCHAR(16) NOT NULL,
    handover_to VARCHAR(36),
    handover_on DATE,
    paid_status VARCHAR(16) NOT NULL,
    paid_on DATE,
    paid_confirm VARCHAR(16) NOT NULL,
    finance_obligation_id VARCHAR(36),
    case_id VARCHAR(36),
    version INTEGER NOT NULL,
    created_by VARCHAR(36),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(employer_id) REFERENCES legal_entities (id),
    FOREIGN KEY(handover_to) REFERENCES users (id),
    FOREIGN KEY(created_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_payroll_sheets_case_id ON hr_payroll_sheets (case_id);
CREATE INDEX IF NOT EXISTS ix_hr_payroll_sheets_period ON hr_payroll_sheets (period);
CREATE INDEX IF NOT EXISTS ix_hr_payroll_sheets_employer_id ON hr_payroll_sheets (employer_id);
CREATE TABLE IF NOT EXISTS hr_cases (
    id VARCHAR(36) NOT NULL,
    number VARCHAR(32) NOT NULL,
    employer_id VARCHAR(36) NOT NULL,
    kind VARCHAR(24) NOT NULL,
    template_version INTEGER NOT NULL,
    sensitivity VARCHAR(16) NOT NULL,
    employee_id VARCHAR(36),
    employment_id VARCHAR(36),
    absence_id VARCHAR(36),
    sheet_id VARCHAR(36),
    period DATE,
    step VARCHAR(32) NOT NULL,
    status VARCHAR(16) NOT NULL,
    due_on DATE,
    first_due_on DATE,
    deferred_to DATE,
    owner_id VARCHAR(36),
    watcher_ids JSONB NOT NULL,
    priority VARCHAR(16) NOT NULL,
    version INTEGER NOT NULL,
    idem_key VARCHAR(64),
    created_by VARCHAR(36),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    closed_at TIMESTAMP WITH TIME ZONE,
    PRIMARY KEY (id),
    UNIQUE (number),
    FOREIGN KEY(employer_id) REFERENCES legal_entities (id),
    FOREIGN KEY(employee_id) REFERENCES hr_employees (id),
    FOREIGN KEY(employment_id) REFERENCES hr_employments (id),
    FOREIGN KEY(absence_id) REFERENCES hr_absences (id),
    FOREIGN KEY(sheet_id) REFERENCES hr_payroll_sheets (id),
    FOREIGN KEY(owner_id) REFERENCES users (id),
    UNIQUE (idem_key),
    FOREIGN KEY(created_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_cases_status ON hr_cases (status);
CREATE INDEX IF NOT EXISTS ix_hr_cases_employee_id ON hr_cases (employee_id);
CREATE INDEX IF NOT EXISTS ix_hr_cases_kind ON hr_cases (kind);
CREATE INDEX IF NOT EXISTS ix_hr_cases_employer_id ON hr_cases (employer_id);
CREATE INDEX IF NOT EXISTS ix_hr_cases_due_on ON hr_cases (due_on);
CREATE INDEX IF NOT EXISTS ix_hr_cases_owner_id ON hr_cases (owner_id);
CREATE INDEX IF NOT EXISTS ix_hr_cases_period ON hr_cases (period);
CREATE TABLE IF NOT EXISTS hr_case_entries (
    id VARCHAR(36) NOT NULL,
    case_id VARCHAR(36) NOT NULL,
    action VARCHAR(24) NOT NULL,
    step VARCHAR(32) NOT NULL,
    confirm VARCHAR(16) NOT NULL,
    ext_no VARCHAR(64) NOT NULL,
    ext_date DATE,
    data JSONB NOT NULL,
    comment TEXT NOT NULL,
    idem_key VARCHAR(64),
    actor_id VARCHAR(36),
    at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(case_id) REFERENCES hr_cases (id),
    UNIQUE (idem_key),
    FOREIGN KEY(actor_id) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_case_entries_case_id ON hr_case_entries (case_id);
CREATE TABLE IF NOT EXISTS hr_case_links (
    id VARCHAR(36) NOT NULL,
    case_id VARCHAR(36) NOT NULL,
    kind VARCHAR(24) NOT NULL,
    target_id VARCHAR(36) NOT NULL,
    created_by VARCHAR(36),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_hr_case_links UNIQUE (case_id, kind, target_id),
    FOREIGN KEY(case_id) REFERENCES hr_cases (id),
    FOREIGN KEY(created_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_case_links_target_id ON hr_case_links (target_id);
CREATE INDEX IF NOT EXISTS ix_hr_case_links_case_id ON hr_case_links (case_id);
CREATE TABLE IF NOT EXISTS hr_case_files (
    id VARCHAR(36) NOT NULL,
    case_id VARCHAR(36) NOT NULL,
    step VARCHAR(32) NOT NULL,
    file_name VARCHAR(255) NOT NULL,
    mime VARCHAR(128) NOT NULL,
    size INTEGER NOT NULL,
    sha256 VARCHAR(64) NOT NULL,
    storage_path TEXT NOT NULL,
    kid VARCHAR(16) NOT NULL,
    archived BOOLEAN NOT NULL,
    uploaded_by VARCHAR(36),
    uploaded_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(case_id) REFERENCES hr_cases (id),
    FOREIGN KEY(uploaded_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_case_files_case_id ON hr_case_files (case_id);
CREATE TABLE IF NOT EXISTS hr_periods (
    id VARCHAR(36) NOT NULL,
    employer_id VARCHAR(36) NOT NULL,
    month DATE NOT NULL,
    state VARCHAR(16) NOT NULL,
    closed_at TIMESTAMP WITH TIME ZONE,
    closed_by VARCHAR(36),
    version INTEGER NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_hr_periods_employer_month UNIQUE (employer_id, month),
    FOREIGN KEY(employer_id) REFERENCES legal_entities (id),
    FOREIGN KEY(closed_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_periods_employer_id ON hr_periods (employer_id);
CREATE TABLE IF NOT EXISTS hr_period_entries (
    id VARCHAR(36) NOT NULL,
    period_id VARCHAR(36) NOT NULL,
    action VARCHAR(16) NOT NULL,
    check_code VARCHAR(32) NOT NULL,
    ext_no VARCHAR(64) NOT NULL,
    ext_date DATE,
    snapshot JSONB NOT NULL,
    comment TEXT NOT NULL,
    idem_key VARCHAR(64),
    actor_id VARCHAR(36),
    at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(period_id) REFERENCES hr_periods (id),
    UNIQUE (idem_key),
    FOREIGN KEY(actor_id) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_period_entries_period_id ON hr_period_entries (period_id);
CREATE TABLE IF NOT EXISTS hr_settings (
    id VARCHAR(36) NOT NULL,
    employer_id VARCHAR(36),
    key VARCHAR(48) NOT NULL,
    value JSONB NOT NULL,
    valid_from DATE NOT NULL,
    valid_to DATE,
    source TEXT NOT NULL,
    checked_on DATE,
    comment TEXT NOT NULL,
    changed_by VARCHAR(36),
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(employer_id) REFERENCES legal_entities (id),
    FOREIGN KEY(changed_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_settings_key ON hr_settings (key);
CREATE INDEX IF NOT EXISTS ix_hr_settings_employer_id ON hr_settings (employer_id);
CREATE TABLE IF NOT EXISTS hr_vacation_balances (
    id VARCHAR(36) NOT NULL,
    employee_id VARCHAR(36) NOT NULL,
    employment_id VARCHAR(36) NOT NULL,
    employer_id VARCHAR(36) NOT NULL,
    days NUMERIC(7, 2) NOT NULL,
    as_of DATE NOT NULL,
    source VARCHAR(16) NOT NULL,
    comment TEXT NOT NULL,
    recorded_by VARCHAR(36),
    recorded_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(employee_id) REFERENCES hr_employees (id),
    FOREIGN KEY(employment_id) REFERENCES hr_employments (id),
    FOREIGN KEY(employer_id) REFERENCES legal_entities (id),
    FOREIGN KEY(recorded_by) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_vacation_balances_employment_id ON hr_vacation_balances (employment_id);
CREATE INDEX IF NOT EXISTS ix_hr_vacation_balances_employer_id ON hr_vacation_balances (employer_id);
CREATE INDEX IF NOT EXISTS ix_hr_vacation_balances_employee_id ON hr_vacation_balances (employee_id);
ALTER TABLE work_tasks ADD COLUMN IF NOT EXISTS hr_case_id VARCHAR(36) REFERENCES hr_cases(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS ix_work_tasks_hr_case_id ON work_tasks (hr_case_id);
CREATE OR REPLACE FUNCTION hr_ops_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION USING MESSAGE = TG_TABLE_NAME || ': только добавление (ошибочное действие отменяется новым действием с причиной)';
END $$;
DROP TRIGGER IF EXISTS hr_case_entries_no_update ON hr_case_entries;
CREATE TRIGGER hr_case_entries_no_update BEFORE UPDATE OR DELETE ON hr_case_entries
    FOR EACH ROW EXECUTE FUNCTION hr_ops_append_only();
DROP TRIGGER IF EXISTS hr_case_entries_no_truncate ON hr_case_entries;
CREATE TRIGGER hr_case_entries_no_truncate BEFORE TRUNCATE ON hr_case_entries
    FOR EACH STATEMENT EXECUTE FUNCTION hr_ops_append_only();
DROP TRIGGER IF EXISTS hr_period_entries_no_update ON hr_period_entries;
CREATE TRIGGER hr_period_entries_no_update BEFORE UPDATE OR DELETE ON hr_period_entries
    FOR EACH ROW EXECUTE FUNCTION hr_ops_append_only();
DROP TRIGGER IF EXISTS hr_period_entries_no_truncate ON hr_period_entries;
CREATE TRIGGER hr_period_entries_no_truncate BEFORE TRUNCATE ON hr_period_entries
    FOR EACH STATEMENT EXECUTE FUNCTION hr_ops_append_only();
DROP TRIGGER IF EXISTS hr_vacation_balances_no_update ON hr_vacation_balances;
CREATE TRIGGER hr_vacation_balances_no_update BEFORE UPDATE OR DELETE ON hr_vacation_balances
    FOR EACH ROW EXECUTE FUNCTION hr_ops_append_only();
DROP TRIGGER IF EXISTS hr_vacation_balances_no_truncate ON hr_vacation_balances;
CREATE TRIGGER hr_vacation_balances_no_truncate BEFORE TRUNCATE ON hr_vacation_balances
    FOR EACH STATEMENT EXECUTE FUNCTION hr_ops_append_only();
COMMIT;
