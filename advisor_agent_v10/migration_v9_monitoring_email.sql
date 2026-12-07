/* =====================================================================
   v9: Proactive Academic Monitoring (guide section 4.7) + e-mail channel.
   Idempotent: safe to run on a fresh database or on an existing v8 database.

   1. Real test inboxes for four randomly selected ACTIVE students (the
      other students keep generated addresses on the reserved example.edu
      domain, so a misconfigured workflow can never mail a real stranger).
   2. seat_alert_requests: expiry (watch stops when the registration period
      ends), EXPIRED status, last revalidation result.
   3. notifications: every message n8n sends (or fails to send) is logged,
      so you can prove the workflow ran.
   4. monitoring_runs: heartbeat written each time n8n polls the API.
   ===================================================================== */

UPDATE students SET email = 'aa1714520@gmail.com'          WHERE student_number = '20243002';
UPDATE students SET email = 'omar789shoman@gmail.com'      WHERE student_number = '20253001';
UPDATE students SET email = 'yousefey55@gmail.com'         WHERE student_number = '20214002';
UPDATE students SET email = 'eng.omar.saber.ali@gmail.com' WHERE student_number = '20223003';

ALTER TABLE seat_alert_requests ADD COLUMN IF NOT EXISTS expires_at TIMESTAMP;
ALTER TABLE seat_alert_requests ADD COLUMN IF NOT EXISTS last_revalidation JSONB;
ALTER TABLE seat_alert_requests ADD COLUMN IF NOT EXISTS expired_at TIMESTAMP;
UPDATE seat_alert_requests SET expires_at = created_at + interval '30 days' WHERE expires_at IS NULL;
ALTER TABLE seat_alert_requests ALTER COLUMN expires_at SET DEFAULT (now() + interval '30 days');

ALTER TABLE seat_alert_requests DROP CONSTRAINT IF EXISTS seat_alert_requests_status_check;
ALTER TABLE seat_alert_requests ADD CONSTRAINT seat_alert_requests_status_check
    CHECK (status IN ('ACTIVE', 'CANCELLED', 'EXPIRED'));

CREATE TABLE IF NOT EXISTS notifications (
    id             SERIAL PRIMARY KEY,
    student_id     INT NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    seat_alert_id  INT REFERENCES seat_alert_requests(id) ON DELETE SET NULL,
    channel        VARCHAR(20) NOT NULL CHECK (channel IN ('EMAIL', 'TELEGRAM')),
    recipient      TEXT,
    subject        TEXT,
    body           TEXT,
    seats_available INT,
    status         VARCHAR(10) NOT NULL CHECK (status IN ('SENT', 'FAILED')),
    error          TEXT,
    created_at     TIMESTAMP NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_notifications_student ON notifications(student_id, created_at DESC);

CREATE TABLE IF NOT EXISTS monitoring_runs (
    id          SERIAL PRIMARY KEY,
    source      VARCHAR(40) NOT NULL DEFAULT 'n8n',
    due_count   INT NOT NULL DEFAULT 0,
    created_at  TIMESTAMP NOT NULL DEFAULT now()
);
