# Deploying BikeFlow Dublin

## Structure

- docs/index.html is the static dashboard. docs/.nojekyll keeps this a static
  branch deployment without a Jekyll build.
- backend/ contains the approved Python decision engine, the Gemini adapter,
  the API server and the published Google Sheet feed URLs.
- backend/history.csv and backend/risk.csv hold verified historical summaries.
  backend/final-comparison.csv supports the existing strategy question. The
  raw historical archive, analysis outputs and SQLite files are excluded.
- render.yaml is an optional Blueprint for one Render Free Python web service.
  The service builds and runs from backend/. No datastore is provisioned.

## Deployment sequence after the repository is ready

1. Add only the prepared deployment files to the GitHub repository
   and push main after checking the staged files again. Leave GitHub Pages
   disabled while setting up the backend. Do not upload the local backup.
2. Sign in to Render and authorise GitHub access for this repository. Create
   a single Free Python web service. Use backend as the Root Directory,
   python -m pip install -r requirements.txt as the build command,
   python -B server.py as the start command, and /health as the health check.
   Set PYTHON_VERSION to 3.13.16. Use the other non-secret values in
   render.yaml. You can apply that Blueprint instead of entering the same
   settings manually. Choose Free and leave billing inactive.
3. In Render's Environment settings, enter your existing Gemini key as
   GEMINI_API_KEY. Enter the key only in Render's secret field. Set
   BIKEFLOW_ALLOWED_ORIGINS to your exact Pages origin, for example
   https://ingridfacchim.github.io. The origin excludes the repository path
   and trailing slash. The lecturer never needs to enter an API key.
4. Copy the new HTTPS Render service base URL into the bikeflow-api meta
   element in docs/index.html. That address is public and contains no key.
   Push the updated public address. In the GitHub repository, use Settings,
   Pages, Deploy from a branch, main, /docs. The project URL is normally
   https://ingridfacchim.github.io/bikeflow-dublin/.
5. Open the public Pages URL from another device. Confirm the wake message
   if Render has been idle. Check that the dashboard loads six stations, a
   supported question returns AI connected, one historical question shows
   its denominator, a follow-up retains context, New Conversation clears
   it, and both scenario switches affect only a labelled rehearsal. Restore
   any test inputs. A known-safe fallback test can be done without changing
   the public service by launching the local backend without a Gemini key.
6. For key rotation, replace GEMINI_API_KEY in Render, redeploy and verify a
   supported question before revoking the old key in Google AI Studio. Keep
   the existing shared Sheet and its three published feeds accessible.

## Hosting behaviour

Render supplies PORT. The app binds to 0.0.0.0 on Render and loopback during
local development. CORS allows the configured HTTPS Pages origin. A request
from an unrelated website is denied and the API also retains its rate,
size and concurrency limits. A Pages visit requests /health and shows a
wake message while waiting for the free instance. Chat sends one POST after
the health check succeeds. There is no background keep-alive.

Render Free usually sleeps after 15 idle minutes and can take about a minute
to wake. Its filesystem is ephemeral. A restart can clear observation
persistence, signed conversation context and app quota counters. Historical
CSV assets remain in the deployed revision. The engine still fetches the
published Sheet and Smart Dublin at each question, clearly handles absent
observation history, and retains deterministic fallback when Gemini is
unavailable. The provider quota is the shared backstop across applications.

The frontend and API are prepared and locally verified. Account-specific
Render deployment, the final Pages origin, and cross-device public
verification follow after the repository is created.

[GitHub Pages branch settings](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site)
| [Render Free limits](https://render.com/docs/free)
| [Render environment settings](https://render.com/docs/configure-environment-variables)

## 15 December 2026 pilot policy update

The Head of Operations retains final authority to accept, reject or modify
operational recommendations and investment advice. BikeFlow identifies feasible
interventions separately from whether the crew can act, and records no
authorisations or deployments. See [Decision Policy](DECISION-POLICY.md).

The daily 09:00–17:00 Dublin schedule is a management choice. The Sheet stores
two adjacent four-hour windows with continuous coverage at 13:00. The saved
historical replay keeps the original weekday 07:00–11:00 and 16:00–20:00 windows
and weekend 09:00–17:00 coverage. Its original results and assumptions apply.

The station improvement answer uses backend/shortage-runs.csv, a small
derived summary checked against history.csv. To reproduce it locally, run
python analysis/build_shortage_runs.py PATH_TO_CLEANED_ARCHIVES from the
repository root. The input folder must contain the three verified June
cleaned archives named archive-2024-06.clean.csv.gz through
archive-2026-06.clean.csv.gz. Keep these raw input files out of the deployment.

## 16 December 2026 conversation retest

Each relevant question refreshes the public feeds. The server can use the
latest usable observation already retrieved in that process if the station
is missing or its feed response is older. The configured freshness limit
still applies to the actual report time. A newer closure, invalid status,
or conflicting report blocks an earlier reading. The retained observation
cache is empty after a restart.

A targeted station request ranks the feasible transfers that address the
named station's eligible shortage using the same scoring and safeguards as
the network assessment. Follow-ups carry the prior assessment scope in a
signed context token and use newly evaluated evidence. Approval remains
with the Head of Operations.
