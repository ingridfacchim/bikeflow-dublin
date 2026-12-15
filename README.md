# BikeFlow Dublin

BikeFlow Dublin helps the academic pilot's operations team decide when and
where to redistribute bikes among six Dublin Docklands stations. It combines
live Dublinbikes station reports from Smart Dublin with verified historical
availability summaries and the resources configured in Google Sheets.

## What it does

- Shows bike and dock availability, report freshness and nearby stations on
  a dashboard with an interactive map.
- Recommends a transfer, identifies a planning opportunity, or explains why
  the crew should wait. Proposed moves show the quantity, duration, and
  expected station counts.
- Answers questions about station conditions, recurring shortages, and the
  trade-offs observed in the historical replay.
- Lets the pilot team try hypothetical changes using Scenario testing and
  the two rehearsal fields in Pilot Controls.

Python calculates availability, historical comparisons, and feasible moves.
Gemini selects and explains verified evidence. The dashboard can still show
the deterministic decision and historical evidence if Gemini is unavailable.
The Head of Operations retains final decision-making authority and approves any dispatch. Loading
access is assumed for modelling purposes and readiness varies by station.

## Project structure

- [Dashboard](docs/index.html) is the static GitHub Pages frontend.
- [Backend](backend/) contains the Python service, policy and verified summary
  files used by the assistant.
- [Pilot Controls](https://docs.google.com/spreadsheets/d/1zPFEAQdEJ2LEX3vcwJ9_5ew1iReKwnTR2I-jXhS7BWQ/edit)
  provides the published station, resource and route inputs.
- [Smart Dublin Dublinbikes API](https://data.smartdublin.ie/dataset/dublinbikes-api)
  provides current station data.

This is a Big Data and AI in Business pilot project at National College of
Ireland. Its rollout, configuration and verification steps are in the
[deployment guide](DEPLOYMENT.md). See the [decision policy](DECISION-POLICY.md) for pilot governance and how to interpret recommendations.
