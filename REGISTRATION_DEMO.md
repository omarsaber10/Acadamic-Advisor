# Registration smoke test

This project uses synthetic student records and synthetic section times. They are for demonstrating the workflow only and are not an official timetable.

## Recommended end-to-end test

1. Start the app and select an `ACTIVE` demo student in the sidebar. Seeded CCE student `20223003` is the student used by the database schedule-solver integration tests.
2. Open **Registration** and select the next main term (`2026-SPRING` in the supplied seed data).
3. With an empty registration draft, click **Build a recommended conflict-free demo schedule**.
4. The app asks the course planner for a load that satisfies the student's remaining requirements and statutory credit limits, then searches for open sections with seats and no time overlaps.
5. Review the courses, section times, warnings, and live validation errors. The button only fills a draft. It does not write a registration.
6. Click **Save registration** only after the page reports that all checks pass.

## Testing the existing conflict fixture

The seed intentionally makes `CCE452/S1` and `CCE442/S1` overlap on Tuesday 10:00–12:00. `CCE442/S2` is an available alternative. Add both courses with the colliding sections to see registration reject the timetable, then click **Find conflict-free sections for these courses**. The app should replace the draft section choices with a conflict-free, open, seat-available combination. The final Save action still runs every registration rule again.

Those two courses alone total 7 credit hours (4 + 3). That is below the 14-hour main-term minimum in the supplied load rules, so resolving the timetable clash alone is not enough to register only those two courses. Use the recommended full-plan button for a complete test, or add further eligible courses until the displayed load and minimum program-course rules are satisfied.

## What this test does not bypass

The demo does not disable prerequisites, minimum/maximum hours, course-count caps, minimum program-course counts, university-course caps, section capacity, or time-conflict checks. A conditional course may still be shown with a warning because it depends on successfully completing a current in-progress prerequisite. A load below the statutory minimum requires an Art. 15(c) one-course exception and approval by the authorized reviewer.
