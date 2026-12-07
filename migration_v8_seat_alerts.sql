-- v8: student Telegram linking and persistent seat-alert subscriptions.
CREATE TABLE IF NOT EXISTS student_telegram_accounts (
    id SERIAL PRIMARY KEY,
    student_id INT NOT NULL UNIQUE REFERENCES students(id) ON DELETE CASCADE,
    telegram_chat_id VARCHAR(100) NOT NULL UNIQUE,
    telegram_username VARCHAR(100),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    linked_at TIMESTAMP NOT NULL DEFAULT now(),
    last_seen_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS seat_alert_requests (
    id SERIAL PRIMARY KEY,
    student_id INT NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    course_code VARCHAR(20) NOT NULL REFERENCES courses(code),
    term VARCHAR(20) NOT NULL REFERENCES terms(code),
    channel VARCHAR(20) NOT NULL CHECK (channel IN ('TELEGRAM', 'EMAIL', 'BOTH')),
    status VARCHAR(20) NOT NULL DEFAULT 'ACTIVE'
        CHECK (status IN ('ACTIVE', 'CANCELLED')),
    last_notified_seats INT,
    created_at TIMESTAMP NOT NULL DEFAULT now(),
    notified_at TIMESTAMP,
    last_notified_at TIMESTAMP,
    cancelled_at TIMESTAMP,
    UNIQUE (student_id, course_code, term)
);
CREATE INDEX IF NOT EXISTS idx_seat_alert_requests_active
    ON seat_alert_requests(status, term, course_code);

CREATE TABLE IF NOT EXISTS telegram_link_tokens (
    id SERIAL PRIMARY KEY,
    student_id INT NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    token_hash CHAR(64) NOT NULL UNIQUE,
    expires_at TIMESTAMP NOT NULL,
    used_at TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_telegram_link_tokens_active
    ON telegram_link_tokens(token_hash, expires_at) WHERE used_at IS NULL;
