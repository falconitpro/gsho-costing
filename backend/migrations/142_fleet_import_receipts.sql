CREATE TABLE IF NOT EXISTS fleet_import_receipts (
    file_hash varchar(64) NOT NULL,
    row_no integer NOT NULL,
    machine_id varchar(36) NOT NULL REFERENCES client_machines(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (file_hash, row_no)
);
