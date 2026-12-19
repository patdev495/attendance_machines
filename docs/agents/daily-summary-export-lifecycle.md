# Daily Summary export lifecycle

## Runtime ownership

`backend/src/features/daily_summary/export_jobs.py` owns attempts, active processing,
cancellation, result claims and cleanup. `export_service.py` reads attendance data
and builds the existing workbook. `router.py` translates the HTTP contract.

Run **one application process / one Uvicorn worker**. The active export slot and
attempt records live in process memory. Multiple workers or replicas require
shared coordination before enabling them. The current production service runs
`uv run python backend/src/main.py --host 0.0.0.0 --port 8005`.

Only accepted/running/cancelling attempts occupy the processing slot. A ready
result keeps its own identity while another attempt processes. An attempt becomes
ready only after workbook saving and resource cleanup succeed. Cancellation does
not interrupt a query already executing; checkpoints stop subsequent work.

An unclaimed result expires after 30 minutes. Each result can be claimed once;
cleanup runs after its response, including interrupted transfers. A claim does
not guarantee that the browser saved the file. Terminal records expire later.
Cleanup runs periodically while the app is alive and at graceful shutdown.
An abrupt process/OS crash can leave an OS temporary file; attempts are not
recovered after restart.

## Workbook writer

`DAILY_SUMMARY_EXPORT_WRITER=openpyxl` is the default. Set it to `xlsxwriter`
in `backend/.env` and restart to enable sequential row writing. Both settings
use the same attendance calculations, sheet layout, endpoints and job states.
XlsxWriter writes sheet XML to a per-export directory in the system temporary
location, so that volume needs space for both the XML and the final XLSX
during packaging. Cleanup runs before the active slot is released.

Use staging to compare calendar-month exports before enabling the writer in
production. To roll back, wait for the current job to finish, restore
`DAILY_SUMMARY_EXPORT_WRITER=openpyxl` and restart the service.

## HTTP contract

- `POST /api/daily-summary/export`: period and `view_mode=time|hours|both`, returns
  HTTP 200 and a new `job_id`; HTTP 409 `export_busy` does not join another attempt.
- `GET /api/daily-summary/export/status?job_id=...`: immutable status snapshot;
  an unknown/lost ID returns HTTP 404.
- `POST /api/daily-summary/export/cancel?job_id=...`: requests cancellation.
  A terminal attempt returns HTTP 409 with its current state.
- `GET /api/daily-summary/export/download?job_id=...`: claims a ready XLSX once.
  Not ready/already being transferred returns HTTP 409; consumed/expired returns
  HTTP 410. The response is not cacheable and its filename identifies the period.

No operation falls back to the most recent attempt when an ID is missing.
The state is authoritative; `progress == 100` alone does not trigger a download.

## Browser ownership

`frontend/src/stores/export.js` is the single export owner for the tab. Both the
Daily Summary page and AppHeader display that state. Only the attempt ID is kept
in sessionStorage. Reload checks the server: ready can be handed off, downloading
is observed, consumed is never downloaded again. A browser request that never
reached the server must not make an unclaimed result permanently unavailable.

## Verification

Run `uv run pytest backend/tests` from the repository root. Test configuration
isolates databases and hardware before app import; do not run against deployment
configuration. HTTP tests live in `test_daily_summary_export_lifecycle.py`.

From `frontend`, install dev dependencies and Chromium once with
`npx playwright install chromium`, then run
`npm run test:e2e -- daily-summary-export.spec.js`. The harness uses its own SQLite
DB, application process and Vite ports 8019/5179. It verifies a per-run server
marker before using the backend and never reuses a deployment server.

For a non-publishing build, override Vite's output directory to a checked
temporary path. The default `npm run build` replaces `backend/static` and is
reserved for preparing the committed production bundle.

## Production release

Target documented in root `README`: `Admin@192.168.209.62`, checkout
`D:\projects_production\NY_attendance_sys_new`, branch `dev`, Windows service
`ny-attendance-8005`, URL `http://192.168.209.62:8005`.

1. Finish HTTP/browser checks and build the matching frontend into tracked static
   assets. Commit only release files; leave local demo DB and configuration alone.
2. Inspect the remote checkout and service. Save the previous commit and copy
   `machines.txt` / `backend\.env` to a dated backup outside the checkout. Do not
   print their contents or commit them.
3. With a clean tracked remote checkout, fetch and fast-forward to the exact
   release commit. Preserve untracked configuration; avoid `reset --hard`.
4. Sync locked Python dependencies and restart the existing service. Backend and
   frontend must be released together. Existing browser tabs should reload.
5. Verify the service, root page, expected static bundle, HTTP contract and a
   bounded export/download. Keep the previous commit and configuration backup
   for rollback; do not change MSSQL data or hardware configuration for a smoke
   check.
