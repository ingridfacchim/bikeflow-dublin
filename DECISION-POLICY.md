# BikeFlow Dublin decision policy

BikeFlow provides evidence-based recommendations. Final decisions and
operational authorisation remain with the Head of Operations. They may accept,
reject or modify operational and strategic recommendations. The system never
authorises, schedules or records a deployment as executed. Crew availability
is an input to execution planning.

## Operational recommendations

Current station reports, operating status and source freshness determine
eligibility. Python checks the crew and route context, van and station limits,
protected inventories, shortages and persistence under the approved rules.
Historical estimates inform priority and prevention. No missing observations
are inferred. Scenario testing uses the existing two Sheet overrides and
labels the result as simulated.

For a confirmed critical shortage with a healthy nearby alternative, five
minutes of observed persistence contributes to candidate ranking. A shorter
or unknown duration leaves the shortage eligible for evaluation. The
persistence requirements for preventive moves still apply.

Evaluate beneficial transfers even outside operating hours and when the team
is on break, off duty or already deployed. When a move is feasible, report
the proposed stops, quantity, selection reason, constraints and estimated
inventory immediately after transfer. This estimate applies the transfer to
the current snapshot. Availability at arrival may differ. Hypothetical moves
appear as planning recommendations and identify unverified loading access.
A planning recommendation identifies the execution restriction and
requires fresh counts and loading checks before requesting approval. Do not
create overlapping assignments. An estimate extending beyond the pilot window
requires explicit Head of Operations approval. Hold when there is no justified
or feasible move. Use Review required when essential evidence or safety checks
prevent a reliable recommendation. Loading permissions remain unverified
where indicated. An off-hours Hold directs the supervisor to monitor and
reassess when the crew is next available within pilot hours.

Management selected daily coverage from 09:00 to 17:00 Dublin time, using
adjacent configurable windows 09:00–13:00 and 13:00–17:00. They are continuous
at 13:00. From 17:00, valid interventions appear as planning recommendations.

## Strategic advice

Compare observed zero-bike and zero-dock rates using comparable verified June
samples and valid-hour denominators across the six stations. Investigate
recurring shortages alongside redistribution timing and physical capacity.
Availability observations alone do not establish causes or justify a purchase,
expansion or additional staff. Investments remain decisions for the Head of
Operations. Gemini selects and interprets bounded verified evidence. Python
owns numerical comparisons and the fallback applies the same governance.

## Station improvement evidence

General station investment questions rank candidates by observed shortage
frequency across the six stations. The historical answer also shows how
often the leading service shortage recurred and its longest run of consecutive
hourly checks. The figures come from 1 to 16 June 2024, 2025 and 2026 between
07:00 and 19:00 Dublin time. Missing reports and day boundaries break a run.
The duration between checks is unknown. Use these findings to decide which
station merits investigation. Trip volumes, the cause of the shortages and
the effect of an investment require separate evidence.
