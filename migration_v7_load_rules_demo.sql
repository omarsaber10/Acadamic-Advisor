-- v7: align summer Table 5 minimum program-course counts with the supplied bylaws.
-- Safe to run repeatedly; does not delete student, registration, or section data.
UPDATE gpa_credit_limits
SET min_program_courses = CASE
    WHEN min_gpa >= 3.00 THEN 2
    WHEN min_gpa >= 2.00 THEN 2
    ELSE 1
END,
note = CASE
    WHEN min_gpa >= 3.00 THEN 'GPA 3.00 or more; at least 2 program courses'
    WHEN min_gpa >= 2.00 THEN 'GPA 2.00 to less than 3.00; at least 2 program courses'
    ELSE 'GPA below 2.00; at least 1 program course'
END
WHERE term_type = 'SUMMER';
