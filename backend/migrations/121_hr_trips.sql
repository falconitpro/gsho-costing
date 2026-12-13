-- «Персонал», этап 2: командировки, авансовые отчёты, табели. Только новые таблицы; даты командировки — в hr_absences (kind=trip),
-- выплата подотчёта — обязательство в finance_obligations (source_type=hr_trip). История — в hr_case_entries (только добавление).
BEGIN;
CREATE TABLE IF NOT EXISTS hr_trips (
    id VARCHAR(36) NOT NULL,
    case_id VARCHAR(36) NOT NULL,
    absence_id VARCHAR(36) NOT NULL,
    employer_id VARCHAR(36) NOT NULL,
    employee_id VARCHAR(36) NOT NULL,
    destination VARCHAR(255) NOT NULL,
    purpose TEXT NOT NULL,
    approver_id VARCHAR(36),
    approved_at TIMESTAMP WITH TIME ZONE,
    advance_enc TEXT NOT NULL,
    per_diem_enc TEXT NOT NULL,
    advance_on DATE,
    finance_obligation_id VARCHAR(36),
    returned_on DATE,
    report_case_id VARCHAR(36),
    version INTEGER NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(case_id) REFERENCES hr_cases (id),
    FOREIGN KEY(absence_id) REFERENCES hr_absences (id),
    FOREIGN KEY(employer_id) REFERENCES legal_entities (id),
    FOREIGN KEY(employee_id) REFERENCES hr_employees (id),
    FOREIGN KEY(approver_id) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_trips_absence_id ON hr_trips (absence_id);
CREATE INDEX IF NOT EXISTS ix_hr_trips_case_id ON hr_trips (case_id);
CREATE INDEX IF NOT EXISTS ix_hr_trips_employee_id ON hr_trips (employee_id);
CREATE INDEX IF NOT EXISTS ix_hr_trips_employer_id ON hr_trips (employer_id);
CREATE INDEX IF NOT EXISTS ix_hr_trips_report_case_id ON hr_trips (report_case_id);
CREATE TABLE IF NOT EXISTS hr_advance_reports (
    id VARCHAR(36) NOT NULL,
    case_id VARCHAR(36) NOT NULL,
    trip_id VARCHAR(36),
    employer_id VARCHAR(36) NOT NULL,
    employee_id VARCHAR(36) NOT NULL,
    basis TEXT NOT NULL,
    issued_enc TEXT NOT NULL,
    spent_enc TEXT NOT NULL,
    result VARCHAR(16) NOT NULL,
    returned_on DATE,
    version INTEGER NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(case_id) REFERENCES hr_cases (id),
    FOREIGN KEY(trip_id) REFERENCES hr_trips (id),
    FOREIGN KEY(employer_id) REFERENCES legal_entities (id),
    FOREIGN KEY(employee_id) REFERENCES hr_employees (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_advance_reports_case_id ON hr_advance_reports (case_id);
CREATE INDEX IF NOT EXISTS ix_hr_advance_reports_employee_id ON hr_advance_reports (employee_id);
CREATE INDEX IF NOT EXISTS ix_hr_advance_reports_employer_id ON hr_advance_reports (employer_id);
CREATE INDEX IF NOT EXISTS ix_hr_advance_reports_trip_id ON hr_advance_reports (trip_id);
CREATE TABLE IF NOT EXISTS hr_advance_docs (
    id VARCHAR(36) NOT NULL,
    report_id VARCHAR(36) NOT NULL,
    kind VARCHAR(16) NOT NULL,
    title VARCHAR(255) NOT NULL,
    state VARCHAR(16) NOT NULL,
    remark TEXT NOT NULL,
    amount_enc TEXT NOT NULL,
    received_on DATE,
    file_id VARCHAR(36),
    version INTEGER NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    FOREIGN KEY(report_id) REFERENCES hr_advance_reports (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_advance_docs_report_id ON hr_advance_docs (report_id);
CREATE TABLE IF NOT EXISTS hr_timesheets (
    id VARCHAR(36) NOT NULL,
    case_id VARCHAR(36) NOT NULL,
    employer_id VARCHAR(36) NOT NULL,
    period DATE NOT NULL,
    schedule VARCHAR(16) NOT NULL,
    label VARCHAR(128) NOT NULL,
    sender_id VARCHAR(36),
    employment_ids JSONB NOT NULL,
    files_count INTEGER NOT NULL,
    review_status VARCHAR(16) NOT NULL,
    version INTEGER NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT uq_hr_timesheets UNIQUE (employer_id, period, schedule, label),
    FOREIGN KEY(case_id) REFERENCES hr_cases (id),
    FOREIGN KEY(employer_id) REFERENCES legal_entities (id),
    FOREIGN KEY(sender_id) REFERENCES users (id)
);
CREATE INDEX IF NOT EXISTS ix_hr_timesheets_case_id ON hr_timesheets (case_id);
CREATE INDEX IF NOT EXISTS ix_hr_timesheets_employer_id ON hr_timesheets (employer_id);
CREATE INDEX IF NOT EXISTS ix_hr_timesheets_period ON hr_timesheets (period);COMMIT;
