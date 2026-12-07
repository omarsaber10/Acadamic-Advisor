-- =====================================================================
-- AI Academic Advisor - PostgreSQL schema (v5)
-- Aligned with: Suez Canal University, Faculty of Engineering bylaws 2021
--   Part 1 (general rules, chapters 3-4) + Electrical Engineering department.
-- Run:  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f schema.sql
-- Safe to re-run during development (drops and recreates everything).
-- Do NOT mix course catalogs from two different bylaws in one database:
-- the same course code can mean different courses in different bylaws.
-- =====================================================================

DROP TABLE IF EXISTS notifications, monitoring_runs, seat_alert_requests, telegram_link_tokens, student_telegram_accounts CASCADE;
DROP VIEW  IF EXISTS student_group_progress;
DROP VIEW  IF EXISTS student_summary;
DROP VIEW  IF EXISTS student_term_gpa;
DROP VIEW  IF EXISTS gpa_counted_courses;
DROP VIEW  IF EXISTS gpa_attempts;
DROP TABLE IF EXISTS enrollments, users, students, section_meeting_times, course_sections, course_offerings,
                     requirement_group_courses, requirement_groups, prerequisites,
                     courses, terms, study_levels, gpa_credit_limits, grade_scale,
                     programs, degree_requirements CASCADE;
DROP DOMAIN IF EXISTS course_category;      -- v1 leftover

-- ---------------------------------------------------------------------
-- 1. RULES / REFERENCE DATA (from the bylaws general chapters)
-- ---------------------------------------------------------------------

CREATE TABLE programs (
    id                   SERIAL PRIMARY KEY,
    code                 VARCHAR(10) UNIQUE NOT NULL,   -- POWER, COMMS, CCE, ICE
    name_en              TEXT NOT NULL,
    name_ar              TEXT,
    total_hours_required INT  NOT NULL CHECK (total_hours_required > 0),   -- 160-165 per program
    min_graduation_gpa   NUMERIC(3,2) NOT NULL DEFAULT 2.00                 -- Art. 39
);

-- Table 10 (grade points) + Table 12 (special grades) + retake caps (Art. 18, 31).
CREATE TABLE grade_scale (
    letter            VARCHAR(3) PRIMARY KEY,
    points            NUMERIC(3,2) NOT NULL,
    is_passing        BOOLEAN NOT NULL,        -- earns the credit hours
    counts_in_gpa     BOOLEAN NOT NULL DEFAULT TRUE,
    retake_cap_points NUMERIC(3,2)             -- max points when this FAILED course is later passed
);

-- Table 5: maximum load by GPA band. min_gpa inclusive, max_gpa exclusive (top band uses 4.01).
-- CHECK BYLAWS: the table header says "semester GPA"; confirm whether the band uses the last
-- term GPA or the cumulative GPA. Students on academic warning (cumulative GPA < 2.0) may only
-- register the minimum hours (Art. 40), which equals the lowest band.
CREATE TABLE gpa_credit_limits (
    id                  SERIAL PRIMARY KEY,
    term_type           VARCHAR(6) NOT NULL CHECK (term_type IN ('MAIN', 'SUMMER')),
    min_gpa             NUMERIC(3,2) NOT NULL,
    max_gpa             NUMERIC(3,2) NOT NULL,
    min_hours           INT NOT NULL,
    max_hours           INT NOT NULL,
    max_courses         INT,
    min_program_courses INT,                    -- at least N courses of the student's own program
    note                TEXT,
    CHECK (min_gpa < max_gpa AND min_hours <= max_hours)
);

-- Table 4: study level from earned (passed) credit hours.
CREATE TABLE study_levels (
    level           INT PRIMARY KEY,
    name            TEXT NOT NULL,
    min_earned_hours INT NOT NULL
);

-- Academic terms in chronological order (needed for retakes and "last term GPA").
-- code example: '2024-FALL' = Fall of academic year 2024/25.
CREATE TABLE terms (
    code          VARCHAR(20) PRIMARY KEY,
    academic_year INT NOT NULL,
    season        VARCHAR(6) NOT NULL CHECK (season IN ('FALL', 'SPRING', 'SUMMER')),
    seq           INT NOT NULL UNIQUE           -- 1, 2, 3 ... in time order
);

-- ---------------------------------------------------------------------
-- 2. COURSE CATALOG
-- ---------------------------------------------------------------------

CREATE TABLE courses (
    code                VARCHAR(20) PRIMARY KEY,    -- normalized: 'ELC141' (uppercase, no space)
    name_en             TEXT NOT NULL,
    name_ar             TEXT,
    credit_hours        INT  NOT NULL CHECK (credit_hours >= 0),   -- 0 = field training (ELC191...)
    -- UNIVERSITY (UNI...), COLLEGE (ENG...), PROGRAM (department codes), TRAINING (zero-credit).
    -- Used by the load rules: max 2 UNIVERSITY courses per main term, min N PROGRAM courses.
    course_type         VARCHAR(10) NOT NULL
                        CHECK (course_type IN ('UNIVERSITY', 'COLLEGE', 'PROGRAM', 'TRAINING')),
    plan_semester       INT CHECK (plan_semester > 0),   -- sample-plan semester; NULL for electives
    min_completed_hours INT NOT NULL DEFAULT 0,          -- graduation project: 124 earned hours (Art. 38)
    -- Last digit of the code: odd = FALL, even = SPRING (Table 2). TRAINING / unclear = ANY.
    offered_in          VARCHAR(10) NOT NULL DEFAULT 'ANY' CHECK (offered_in IN ('FALL', 'SPRING', 'ANY')),
    prereq_note         TEXT,                            -- e.g. "department requirements"
    description         TEXT,
    is_active           BOOLEAN NOT NULL DEFAULT TRUE
);

-- Prerequisites AS WRITTEN IN EACH PROGRAM'S TABLE (a few courses differ between programs).
-- PRE = must be PASSED in an earlier term (cannot be taken in the same term, Art. 11).
-- CO  = may be taken in the same term (allowed by the definitions article; none used so far).
-- Several rows for one course = ALL are required (the tables write "ELC 141 + ELC 131").
-- Query for a student: WHERE program_id = students.program_id.
CREATE TABLE prerequisites (
    program_id  INT NOT NULL REFERENCES programs(id),
    course_code VARCHAR(20) NOT NULL REFERENCES courses(code),
    prereq_code VARCHAR(20) NOT NULL REFERENCES courses(code),
    kind        VARCHAR(3)  NOT NULL DEFAULT 'PRE' CHECK (kind IN ('PRE', 'CO')),
    PRIMARY KEY (program_id, course_code, prereq_code),
    CHECK (course_code <> prereq_code)
);

-- OPTIONAL: courses the department actually opens in a term (Art. 16-17: a course opens only
-- with enough registered students). If this table is empty for a term, fall back to offered_in.
CREATE TABLE course_offerings (
    term        VARCHAR(20) NOT NULL REFERENCES terms(code),
    course_code VARCHAR(20) NOT NULL REFERENCES courses(code),
    PRIMARY KEY (term, course_code)
);

-- Synthetic/demo timetable data for the Schedule & Conflict service.
-- Real deployment must replace these illustrative times, capacities, and seat counts with official data.
CREATE TABLE course_sections (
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
CREATE INDEX idx_sections_term_course ON course_sections(term, course_code);

CREATE TABLE section_meeting_times (
    id             SERIAL PRIMARY KEY,
    section_id     INT NOT NULL REFERENCES course_sections(id) ON DELETE CASCADE,
    day_of_week    VARCHAR(9) NOT NULL CHECK (day_of_week IN ('MONDAY', 'TUESDAY', 'WEDNESDAY', 'THURSDAY', 'FRIDAY', 'SATURDAY', 'SUNDAY')),
    start_time     TIME NOT NULL,
    end_time       TIME NOT NULL,
    meeting_type   VARCHAR(12) NOT NULL DEFAULT 'LECTURE'
                   CHECK (meeting_type IN ('LECTURE', 'TUTORIAL', 'LAB', 'OTHER')),
    CHECK (start_time < end_time)
);
CREATE INDEX idx_meetings_section_day_time ON section_meeting_times(section_id, day_of_week, start_time, end_time);

-- ---------------------------------------------------------------------
-- 3. GRADUATION REQUIREMENTS (used by the degree audit)
-- ---------------------------------------------------------------------
-- NULL courses_to_complete = take ALL courses in the group; N = choose N of them.
-- One set of groups per program (restricted electives differ per department/program).
CREATE TABLE requirement_groups (
    id                  SERIAL PRIMARY KEY,
    program_id          INT NOT NULL REFERENCES programs(id),
    name                TEXT NOT NULL,
    block               VARCHAR(12) NOT NULL CHECK (block IN ('UNIVERSITY', 'COLLEGE', 'PROGRAM', 'TRAINING')),
    courses_to_complete INT CHECK (courses_to_complete > 0),
    UNIQUE (program_id, name)
);

CREATE TABLE requirement_group_courses (
    group_id    INT NOT NULL REFERENCES requirement_groups(id) ON DELETE CASCADE,
    course_code VARCHAR(20) NOT NULL REFERENCES courses(code),
    PRIMARY KEY (group_id, course_code)
);

-- ---------------------------------------------------------------------
-- 4. STUDENT DATA (synthetic for the prototype)
-- ---------------------------------------------------------------------

CREATE TABLE students (
    id             SERIAL PRIMARY KEY,
    student_number VARCHAR(20) UNIQUE NOT NULL,
    full_name      TEXT NOT NULL,
    email          TEXT,
    program_id     INT NOT NULL REFERENCES programs(id),
    admission_term VARCHAR(20),
    -- Suspended / dismissed students should not get registration advice (Art. 25, 41).
    status         VARCHAR(10) NOT NULL DEFAULT 'ACTIVE'
                   CHECK (status IN ('ACTIVE', 'SUSPENDED', 'GRADUATED', 'DISMISSED')),
    created_at     TIMESTAMP NOT NULL DEFAULT now()
);

CREATE TABLE users (
    id            SERIAL PRIMARY KEY,
    student_id    INT UNIQUE REFERENCES students(id),
    username      VARCHAR(50) UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    role          VARCHAR(10) NOT NULL DEFAULT 'student' CHECK (role IN ('student', 'admin'))
);

-- One row per student per course attempt. Store the grade EXACTLY as earned; the views apply
-- the retake caps. Grades like W, FW, I, IP, AU live in grade_scale (counts_in_gpa = false).
CREATE TABLE enrollments (
    id          SERIAL PRIMARY KEY,
    student_id  INT NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    course_code VARCHAR(20) NOT NULL REFERENCES courses(code),
    term        VARCHAR(20) NOT NULL REFERENCES terms(code),
    section_id  INT REFERENCES course_sections(id),
    grade       VARCHAR(3)  REFERENCES grade_scale(letter),
    status      VARCHAR(12) NOT NULL
                CHECK (status IN ('COMPLETED', 'IN_PROGRESS', 'INCOMPLETE', 'WITHDRAWN')),
    UNIQUE (student_id, course_code, term),
    CHECK (status <> 'COMPLETED' OR grade IS NOT NULL)
);
CREATE INDEX idx_enrollments_student ON enrollments(student_id);

-- ---------------------------------------------------------------------
-- 5. DERIVED DATA (calculated, never typed by hand)
-- ---------------------------------------------------------------------

-- Every graded attempt that counts in the GPA, with the points actually used:
-- passing a previously FAILED course is capped (B+ normally, C- after DN; Art. 18, 31).
CREATE VIEW gpa_attempts AS
SELECT
    e.id AS enrollment_id,
    e.student_id,
    e.course_code,
    e.term,
    t.seq,
    c.credit_hours,
    g.is_passing,
    CASE WHEN g.is_passing THEN
        LEAST(g.points,
              COALESCE((SELECT MIN(fg.retake_cap_points)
                        FROM enrollments fe
                        JOIN terms ft      ON ft.code = fe.term
                        JOIN grade_scale fg ON fg.letter = fe.grade
                        WHERE fe.student_id = e.student_id
                          AND fe.course_code = e.course_code
                          AND fe.status = 'COMPLETED'
                          AND NOT fg.is_passing AND fg.counts_in_gpa
                          AND ft.seq < t.seq), g.points))
    ELSE g.points END AS eff_points
FROM enrollments e
JOIN terms t       ON t.code = e.term
JOIN courses c     ON c.code = e.course_code
JOIN grade_scale g ON g.letter = e.grade
WHERE e.status = 'COMPLETED' AND g.counts_in_gpa;

-- Cumulative GPA rows (Art. 31 f, 34, 35): per course, the BEST passing attempt counts
-- (improvement retakes), plus the FIRST failing attempt counts once.
CREATE VIEW gpa_counted_courses AS
SELECT student_id, course_code, credit_hours, eff_points
FROM (SELECT DISTINCT ON (student_id, course_code)
             student_id, course_code, credit_hours, eff_points
      FROM gpa_attempts
      WHERE is_passing
      ORDER BY student_id, course_code, eff_points DESC, seq) best_pass
UNION ALL
SELECT student_id, course_code, credit_hours, eff_points
FROM (SELECT DISTINCT ON (student_id, course_code)
             student_id, course_code, credit_hours, eff_points
      FROM gpa_attempts
      WHERE NOT is_passing
      ORDER BY student_id, course_code, seq) first_fail;

-- Semester GPA per student and term.
CREATE VIEW student_term_gpa AS
SELECT student_id, term,
       ROUND(SUM(eff_points * credit_hours) / NULLIF(SUM(credit_hours), 0), 2) AS term_gpa,
       SUM(credit_hours) AS term_hours
FROM gpa_attempts
GROUP BY student_id, term;

-- One row per student: cumulative GPA, last term GPA, earned hours, level.
CREATE VIEW student_summary AS
WITH cg AS (
    SELECT student_id,
           ROUND(SUM(eff_points * credit_hours) / NULLIF(SUM(credit_hours), 0), 2) AS cgpa
    FROM gpa_counted_courses
    GROUP BY student_id
),
earned AS (   -- each passed course counts once, however many attempts
    SELECT student_id, SUM(credit_hours) AS hours
    FROM (SELECT DISTINCT e.student_id, e.course_code, c.credit_hours
          FROM enrollments e
          JOIN courses c     ON c.code = e.course_code
          JOIN grade_scale g ON g.letter = e.grade
          WHERE e.status = 'COMPLETED' AND g.is_passing) p
    GROUP BY student_id
),
inprog AS (
    SELECT e.student_id, SUM(c.credit_hours) AS hours
    FROM enrollments e
    JOIN courses c ON c.code = e.course_code
    WHERE e.status = 'IN_PROGRESS'
    GROUP BY e.student_id
)
SELECT
    s.id AS student_id,
    s.student_number,
    s.full_name,
    s.status,
    cg.cgpa,
    (SELECT tg.term_gpa
     FROM student_term_gpa tg
     JOIN terms t ON t.code = tg.term
     WHERE tg.student_id = s.id AND t.season <> 'SUMMER'   -- last MAIN term (load limits use it)
     ORDER BY t.seq DESC
     LIMIT 1)                                   AS last_term_gpa,
    COALESCE(ea.hours, 0)                       AS earned_hours,
    COALESCE(ip.hours, 0)                       AS in_progress_hours,
    (SELECT MAX(l.level) FROM study_levels l
     WHERE l.min_earned_hours <= COALESCE(ea.hours, 0)) AS level
FROM students s
LEFT JOIN cg     ON cg.student_id = s.id
LEFT JOIN earned ea ON ea.student_id = s.id
LEFT JOIN inprog ip ON ip.student_id = s.id;

-- Per student and requirement group: how many courses are needed vs. passed.
-- Remaining hours overall = programs.total_hours_required - student_summary.earned_hours.
CREATE VIEW student_group_progress AS
WITH passed AS (
    SELECT DISTINCT e.student_id, e.course_code
    FROM enrollments e
    JOIN grade_scale g ON g.letter = e.grade
    WHERE e.status = 'COMPLETED' AND g.is_passing
),
group_size AS (
    SELECT group_id, COUNT(*) AS n_courses
    FROM requirement_group_courses
    GROUP BY group_id
)
SELECT
    s.id  AS student_id,
    rg.id AS group_id,
    rg.name AS group_name,
    rg.block,
    COALESCE(rg.courses_to_complete, gs.n_courses) AS required_courses,
    LEAST(COUNT(p.course_code), COALESCE(rg.courses_to_complete, gs.n_courses)) AS completed_courses
FROM students s
JOIN requirement_groups rg         ON rg.program_id = s.program_id
JOIN group_size gs                 ON gs.group_id = rg.id
JOIN requirement_group_courses rgc ON rgc.group_id = rg.id
LEFT JOIN passed p                 ON p.student_id = s.id AND p.course_code = rgc.course_code
GROUP BY s.id, rg.id, rg.name, rg.block, rg.courses_to_complete, gs.n_courses;

-- ---------------------------------------------------------------------
-- 6. RULE DATA TAKEN FROM THE BYLAWS (same for every program)
-- ---------------------------------------------------------------------

-- Table 10 and Table 12.
INSERT INTO grade_scale (letter, points, is_passing, counts_in_gpa, retake_cap_points) VALUES
 ('A+', 4.00, true,  true,  NULL), ('A',  4.00, true,  true,  NULL), ('A-', 3.70, true,  true,  NULL),
 ('B+', 3.30, true,  true,  NULL), ('B',  3.00, true,  true,  NULL), ('B-', 2.70, true,  true,  NULL),
 ('C+', 2.30, true,  true,  NULL), ('C',  2.00, true,  true,  NULL), ('C-', 1.70, true,  true,  NULL),
 ('D+', 1.30, true,  true,  NULL), ('D',  1.00, true,  true,  NULL),
 -- failing grades that count in the GPA. Cap after a later pass: B+ (3.30); after DN: C- (1.70).
 -- CHECK BYLAWS: the cap for BF, WF and DS is assumed to be the same as for F.
 ('F',  0.00, false, true,  3.30), ('BF', 0.00, false, true,  3.30), ('WF', 0.00, false, true,  3.30),
 ('DS', 0.00, false, true,  3.30), ('DN', 0.00, false, true,  1.70),
 -- grades that never count in the GPA
 ('P',  0.00, true,  false, NULL),   -- pass, zero-credit courses (field training)
 ('W',  0.00, false, false, NULL),   -- withdrawn
 ('FW', 0.00, false, false, NULL),   -- forced withdrawal (accepted excuse)
 ('I',  0.00, false, false, NULL),   -- incomplete
 ('IP', 0.00, false, false, NULL),   -- in progress (e.g. graduation project, first term)
 ('AU', 0.00, false, false, NULL),   -- audit
 ('S',  0.00, false, false, NULL);   -- suspension

-- Table 5. CHECK BYLAWS: which of the two columns holds the "at least N program courses" rule.
INSERT INTO gpa_credit_limits (term_type, min_gpa, max_gpa, min_hours, max_hours, max_courses, min_program_courses, note) VALUES
 ('MAIN',   3.00, 4.01, 14, 21, 7, 2, 'GPA 3.00 or more'),
 ('MAIN',   2.00, 3.00, 14, 18, 6, 2, 'GPA 2.00 to less than 3.00'),
 ('MAIN',   0.00, 2.00, 14, 14, 5, 1, 'GPA below 2.00 (academic warning: minimum hours only)'),
 ('SUMMER', 3.00, 4.01,  5,  9, 3, 2, 'GPA 3.00 or more; at least 2 program courses'),
 ('SUMMER', 2.00, 3.00,  5,  8, 3, 2, 'GPA 2.00 to less than 3.00; at least 2 program courses'),
 ('SUMMER', 0.00, 2.00,  5,  5, 2, 1, 'GPA below 2.00; at least 1 program course');

-- Table 4 (thresholds written for 165-hour programs).
INSERT INTO study_levels (level, name, min_earned_hours) VALUES
 (0, 'General level (Freshman)', 0),
 (1, 'Level 1 (Sophomore)',     33),
 (2, 'Level 2 (Junior)',        65),
 (3, 'Level 3 (Senior-1)',      98),
 (4, 'Level 4 (Senior-2)',     130);

-- Next: run seed_catalog.sql (programs, courses, prerequisites, requirement groups),
-- then seed_students.sql (terms, students, logins, enrollments).
