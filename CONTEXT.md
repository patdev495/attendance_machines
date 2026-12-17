# Time Attendance Machine

A system designed to synchronize employee biometric data, track daily work shifts, and calculate attendance and canteen meal usage records.

## Language

**Attendance Machine**:
A physical biometric terminal used by employees to clock in/out. The supported vendor protocol is Hanvon.
_Avoid_: Terminal, scanner, clocking machine

**Employee**:
A unified record in the **Employee Local Registry** representing an individual, categorized by sources (Excel-synced, Machine-only, Log-only).
_Avoid_: User, staff, registry list

**Biometric Coverage**:
A per-machine view of whether an **Employee** is registered on each **Attendance Machine** and what machine role or biometric capability exists there.
_Avoid_: Coverbio, fingerprint coverage, device presence

**Machine Manager**:
An administrator identity registered directly on a Hanvon **Attendance Machine**.
_Avoid_: Dashboard admin, operator, ZKTeco privilege

**Raw Log**:
A timestamped entry representing a physical check-in or check-out event on an **Attendance Machine**, regardless of which supported vendor protocol produced it.
_Avoid_: Punch log, swipe record

**Daily Summary**:
Calculated attendance metrics (work hours, late arrival, early departure, overtime) for a single **Employee** on a given calendar day.
_Avoid_: Workday report, calculated log

**Shift Definition**:
A set of rules defining work time windows, break durations, and overtime categories (Normal, Rest, Holiday) for a specific shift code.
_Avoid_: Work shift, schedule

**Meal Tracking**:
A verification system checking meal registration status for canteen pickups on canteen-enabled **Attendance Machines**.
_Avoid_: Lunch log, food kiosk

**BarTender Print Agent**:
A lightweight client-side background service (running locally on port 8080) that automates BarTender card printing via COM.
_Avoid_: Print service, local printer driver

**Employee Card Printing**:
The process of generating layout data (6-slot grid of name, ID, department, group, and photo URLs) to print employee badges on A4 templates.
_Avoid_: Badge maker, card printing


## Relationships

- An **Employee** registry entry is linked to many **Raw Logs**
- An **Employee** can have **Biometric Coverage** on zero or more **Attendance Machines**
- An **Employee** can also be a **Machine Manager** on zero or more **Attendance Machines**
- A **Daily Summary** is computed for exactly one **Employee** on a specific date
- A **Daily Summary** uses **Raw Logs** and the active **Shift Definition** to calculate hours
- A **Meal Tracking** history log records a canteen event for one **Employee**

## Example dialogue

> **Dev:** "If an **Employee** has a **Raw Log** but no matching record in the Excel roster, how are they represented?"
> **Domain expert:** "They are saved in the **Employee Local Registry** with a source status of 'machine_only'."

## Flagged ambiguities

- "privilege" was used for ZKTeco-style employee permissions; resolved: Employee Management no longer uses global privilege filters, and Hanvon admin status is represented as per-machine **Machine Manager** coverage.

- "user" was used to mean both **Employee** in the registry and **Operator** managing the dashboard — resolved: we use **Employee** for attendance/biometric tracking and **Operator** for system management.

- "giờ quẹt trưa / lunch swipes": user requested monitoring lunch start and return times without changing existing work hour / payroll formulas — resolved: lunch swipes are captured as supplementary monitoring fields (`lunch_out`, `lunch_in`, `lunch_duration`, `lunch_late_minutes`, `lunch_status`) on **Daily Summary** and do not alter `work_hours` or `first_tap`/`last_tap` calculation. Day shifts use the inclusive 11:00–13:01 window on the work date, with 13:00 as the expected return time. Night shifts use the cross-midnight window from 23:00 on the work date through 01:01 the next day, with 01:00 as the expected return time. Within the applicable window, `lunch_out` is the first **Raw Log** and `lunch_in` is the next **Raw Log** at least 5 minutes later (`timestamp >= lunch_out + 5 min`); both logs must be inside the window. `lunch_late_minutes` records whole minutes after the expected return time. System explicitly separates work shift statuses (`MISSING_WORK_IN`, `MISSING_WORK_OUT`) from lunch break monitoring statuses (`MISSING_LUNCH_OUT`, `MISSING_LUNCH_IN`, `NO_LUNCH_SWIPE`, `OK`).

- Daily Summary and Excel use the assigned Shift Definition for the date. With no usable daily assignment, the default is the 08:00–17:00 day shift, or 08:00–20:00 for Xưởng 1一部. That department uses 12-hour day and night shifts and accrues zero overtime. Employee source status does not affect the calculation.

- Daily Summary and Excel use the same checkout rule for day and night shifts. With multiple distinct Raw Log timestamps, the first timestamp is check-in and the last qualifies as checkout starting two hours after the configured shift start. Both timestamps are compared using the work date and full datetime. A 23:00 shift accepts checkout from 01:00 on the next calendar date, under the original work date. An incomplete pair leaves checkout blank, keeps the minutes late, and records zero minutes early, work hours, overtime and night subsidy. A single distinct timestamp is classified by proximity to the shift start or end, with ties classified as check-in.
