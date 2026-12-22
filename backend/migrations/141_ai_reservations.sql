CREATE TABLE IF NOT EXISTS ai_reservations (
    id varchar(36) PRIMARY KEY,
    user_id varchar(36),
    amount numeric(12,4) NOT NULL,
    expires timestamptz NOT NULL
);
