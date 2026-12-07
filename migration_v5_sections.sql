-- Optional additive migration from the previous v4 schema to v5 timetable support.
-- Unlike schema.sql, this script preserves existing students, courses and enrollments.
-- All section/meeting/seat values added below are SYNTHETIC demo data, not official.
BEGIN;

CREATE TABLE IF NOT EXISTS course_sections (
    id              SERIAL PRIMARY KEY,
    term            VARCHAR(20) NOT NULL REFERENCES terms(code),
    course_code     VARCHAR(20) NOT NULL REFERENCES courses(code),
    section_code    VARCHAR(12) NOT NULL,
    capacity        INT NOT NULL CHECK (capacity >= 0),
    enrolled_count  INT NOT NULL DEFAULT 0 CHECK (enrolled_count >= 0 AND enrolled_count <= capacity),
    status          VARCHAR(10) NOT NULL DEFAULT 'OPEN'
                    CHECK (status IN ('OPEN', 'CLOSED', 'CANCELLED')),
    instructor      TEXT,
    UNIQUE (term, course_code, section_code)
);
CREATE INDEX IF NOT EXISTS idx_sections_term_course ON course_sections(term, course_code);

CREATE TABLE IF NOT EXISTS section_meeting_times (
    id             SERIAL PRIMARY KEY,
    section_id     INT NOT NULL REFERENCES course_sections(id) ON DELETE CASCADE,
    day_of_week    VARCHAR(9) NOT NULL CHECK (day_of_week IN ('MONDAY', 'TUESDAY', 'WEDNESDAY', 'THURSDAY', 'FRIDAY', 'SATURDAY', 'SUNDAY')),
    start_time     TIME NOT NULL,
    end_time       TIME NOT NULL,
    meeting_type   VARCHAR(12) NOT NULL DEFAULT 'LECTURE'
                   CHECK (meeting_type IN ('LECTURE', 'TUTORIAL', 'LAB', 'OTHER')),
    CHECK (start_time < end_time)
);
CREATE INDEX IF NOT EXISTS idx_meetings_section_day_time ON section_meeting_times(section_id, day_of_week, start_time, end_time);

ALTER TABLE enrollments ADD COLUMN IF NOT EXISTS section_id INT REFERENCES course_sections(id);

-- Future academic-year code convention: 2026-SPRING means Spring 2027.
WITH wanted(code, academic_year, season, offset_num) AS (
    VALUES ('2026-SPRING', 2026, 'SPRING', 1),
           ('2026-SUMMER', 2026, 'SUMMER', 2),
           ('2027-FALL',   2027, 'FALL',   3)
), base AS (SELECT COALESCE(MAX(seq), 0) AS seq_max FROM terms)
INSERT INTO terms (code, academic_year, season, seq)
SELECT wanted.code, wanted.academic_year, wanted.season, base.seq_max + wanted.offset_num
FROM wanted CROSS JOIN base
ON CONFLICT (code) DO NOTHING;

INSERT INTO course_offerings (term, course_code)
SELECT t.code, c.code
FROM terms t CROSS JOIN courses c
WHERE t.code IN ('2026-SPRING', '2026-SUMMER', '2027-FALL')
  AND ((t.season = 'FALL' AND c.offered_in IN ('FALL', 'ANY') AND c.course_type <> 'TRAINING')
    OR (t.season = 'SPRING' AND c.offered_in IN ('SPRING', 'ANY') AND c.course_type <> 'TRAINING')
    OR (t.season = 'SUMMER' AND (c.course_type = 'TRAINING' OR c.offered_in = 'ANY'))
)
ON CONFLICT (term, course_code) DO NOTHING;

INSERT INTO course_sections (term, course_code, section_code, capacity, enrolled_count, status, instructor)
SELECT o.term, o.course_code, 'S' || sn.section_no,
       CASE WHEN sn.section_no = 2 THEN 24 ELSE 30 END,
       CASE WHEN sn.section_no = 2 AND o.course_code IN ('CCE452', 'ELC141') THEN 24 ELSE 0 END,
       'OPEN', CASE WHEN sn.section_no = 1 THEN 'Demo Instructor A' ELSE 'Demo Instructor B' END
FROM course_offerings o CROSS JOIN (VALUES (1), (2)) AS sn(section_no)
WHERE o.term IN ('2026-SPRING', '2026-SUMMER', '2027-FALL')
ON CONFLICT (term, course_code, section_code) DO NOTHING;

WITH ranked AS (
    SELECT s.id, s.term, s.course_code, s.section_code,
           DENSE_RANK() OVER (PARTITION BY s.term ORDER BY s.course_code) AS course_rank
    FROM course_sections s
    WHERE s.term IN ('2026-SPRING', '2026-SUMMER', '2027-FALL')
)
INSERT INTO section_meeting_times (section_id, day_of_week, start_time, end_time, meeting_type)
SELECT r.id,
       (ARRAY['MONDAY','TUESDAY','WEDNESDAY','THURSDAY','FRIDAY'])[
           ((r.course_rank::INT + CASE WHEN r.section_code = 'S2' THEN 2 ELSE 0 END - 1) % 5) + 1
       ],
       (ARRAY[TIME '09:00', TIME '11:00', TIME '13:00', TIME '15:00', TIME '17:00'])[
           ((r.course_rank::INT * 2 + CASE WHEN r.section_code = 'S2' THEN 1 ELSE 0 END - 1) % 5) + 1
       ],
       (ARRAY[TIME '09:00', TIME '11:00', TIME '13:00', TIME '15:00', TIME '17:00'])[
           ((r.course_rank::INT * 2 + CASE WHEN r.section_code = 'S2' THEN 1 ELSE 0 END - 1) % 5) + 1
       ] + INTERVAL '2 hours',
       'LECTURE'
FROM ranked r
WHERE NOT EXISTS (SELECT 1 FROM section_meeting_times mt WHERE mt.section_id = r.id);

-- Deterministic conflict/repair fixture for demonstrations and tests.
UPDATE section_meeting_times mt
SET day_of_week = 'TUESDAY', start_time = TIME '10:00', end_time = TIME '12:00'
FROM course_sections s
WHERE mt.section_id = s.id AND s.term = '2026-SPRING'
  AND s.course_code IN ('CCE452', 'CCE442') AND s.section_code = 'S1'
  AND s.instructor LIKE 'Demo Instructor%';

UPDATE section_meeting_times mt
SET day_of_week = 'WEDNESDAY', start_time = TIME '13:00', end_time = TIME '15:00'
FROM course_sections s
WHERE mt.section_id = s.id AND s.term = '2026-SPRING'
  AND s.course_code = 'CCE442' AND s.section_code = 'S2'
  AND s.instructor LIKE 'Demo Instructor%';

COMMIT;
