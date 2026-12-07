-- =====================================================================
-- v6: registration + exception/approval workflow (additive to schema v5)
-- DROPS AND RECREATES only the four tables below (demo database reset, like schema.sql).
-- =====================================================================
DROP TABLE IF EXISTS audit_logs, exception_requests, registration_items, registrations CASCADE;
DROP SEQUENCE IF EXISTS exception_request_seq;

-- ONE registration record per student per term (UNIQUE).  "Removing" a registration sets status = REMOVED and
-- deletes its items; registering again re-activates the same row, so a second registration for a semester can
-- never exist.  `revision` counts edits.
CREATE TABLE registrations (
    id          SERIAL PRIMARY KEY,
    student_id  INT NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    term        VARCHAR(20) NOT NULL REFERENCES terms(code),
    status      VARCHAR(10) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'REMOVED')),
    revision    INT NOT NULL DEFAULT 1,
    created_at  TIMESTAMP NOT NULL DEFAULT now(),
    updated_at  TIMESTAMP NOT NULL DEFAULT now(),
    UNIQUE (student_id, term)
);

-- Next-term registrations are kept here, NOT in `enrollments`: enrollments with status IN_PROGRESS define the
-- "current term" for the whole advisor.  The registrar converts registrations to enrollments when the term starts.
CREATE TABLE registration_items (
    registration_id INT NOT NULL REFERENCES registrations(id) ON DELETE CASCADE,
    course_code     VARCHAR(20) NOT NULL REFERENCES courses(code),
    section_id      INT NOT NULL REFERENCES course_sections(id),
    credit_hours    INT NOT NULL,
    conditional     BOOLEAN NOT NULL DEFAULT FALSE,   -- depends on passing a course still in progress
    exception_id    INT,                              -- approved exception applied to this item, if any
    PRIMARY KEY (registration_id, course_code)
);
CREATE INDEX idx_reg_items_section ON registration_items(section_id);

CREATE SEQUENCE exception_request_seq START 1;
CREATE TABLE exception_requests (
    id            SERIAL PRIMARY KEY,
    request_no    VARCHAR(20) UNIQUE NOT NULL DEFAULT ('EX-' || lpad(nextval('exception_request_seq')::text, 6, '0')),
    student_id    INT NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    term          VARCHAR(20) NOT NULL REFERENCES terms(code),
    exception_type VARCHAR(40) NOT NULL,
    course_codes  TEXT[] NOT NULL DEFAULT '{}',
    justification TEXT NOT NULL,
    params        JSONB NOT NULL DEFAULT '{}',
    policy_refs   JSONB NOT NULL DEFAULT '[]',
    approver_role TEXT,
    status        VARCHAR(10) NOT NULL DEFAULT 'DRAFT'
                  CHECK (status IN ('DRAFT', 'PENDING', 'APPROVED', 'REJECTED', 'CANCELLED')),
    created_at    TIMESTAMP NOT NULL DEFAULT now(),
    submitted_at  TIMESTAMP,
    decided_by    TEXT,
    decision_note TEXT,
    decided_at    TIMESTAMP,
    consumed_at   TIMESTAMP           -- set when an approval was used by a registration
);
CREATE INDEX idx_exception_student ON exception_requests(student_id, status);

CREATE TABLE audit_logs (
    id          SERIAL PRIMARY KEY,
    student_id  INT REFERENCES students(id) ON DELETE SET NULL,
    action      VARCHAR(40) NOT NULL,
    details     JSONB NOT NULL DEFAULT '{}',
    created_at  TIMESTAMP NOT NULL DEFAULT now()
);
