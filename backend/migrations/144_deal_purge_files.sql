CREATE TABLE IF NOT EXISTS deal_purge_files (
    kind varchar(16) NOT NULL DEFAULT 'local',
    storage_path varchar(1024) NOT NULL,
    purge_id varchar(36) NOT NULL,
    root_key varchar(64) NOT NULL,
    attempts integer NOT NULL DEFAULT 0,
    last_error varchar(255) NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (kind, storage_path)
);
CREATE INDEX IF NOT EXISTS ix_deal_purge_files_purge_id ON deal_purge_files(purge_id);
