# Kariera queue release

This change is confined to the Kariera importer. It follows public HTML pagination,
uses structured job data, and retries explicit Cloudflare challenges and curl read
timeouts with fresh connections and delays. Both share a maximum of three requests
per URL, with five- and fifteen-second backoffs. A plain access refusal or rate limit stops
the import. Continued access to an external site cannot be guaranteed.

Kariera uses a private, synchronous translation client. It preserves input order,
deduplicates requests, skips empty text, splits long text without truncation, and
paces requests. Translation errors stop the current batch before database writes.
Other importers keep their existing HTTP and translation clients and event loop.

## Build and validate

Use an immutable existing queue image containing curl-cffi 0.17.0 as `QUEUE_BASE`.
Build from the repository root using `deployment/kariera/Dockerfile`. Do not rebuild
the entire unpinned dependency list during this source-only production release.
The API, database, Selenium, and skill extractor images need no replacement.

Run the Kariera tests against a disposable PostgreSQL database with `pg_trgm`:

```text
python manage.py test api.test_kariera api.test_kariera_transport api.test_kariera_snapshot api.test_kariera_translation
```

Validate actual website access, translation, skill extraction, and a ten-record
import against an isolated database before activating the queue image. The
isolated runner must not have production database credentials or its network.

## Activate and verify

Keep the previous image, Git revision, and exact Compose override for rollback.
Confirm the queue is idle; gracefully signal Django Q's Python parent and allow
workers to finish. Replace only the queue using Compose with `--no-deps --no-build
--pull never`. Do not force-kill active imports or restart the other services.
Check worker readiness, API health, and unchanged IDs/restart counts of the other
containers. Restore the previous queue image and override if these checks fail.

For the explicitly requested production smoke test, mount a private host backup
directory at `/kariera-backups` on the queue. Submit exactly one saved Django Q
task to `api.tasks.kariera._import_kariera_jobs` with `limit=10` and
`snapshot_dir="/kariera-backups"`. This private function runs only Kariera; the
scheduled `insert_jobs` function retains the existing LesJeudis continuation.
An exhausted Kariera read failure is re-raised after that continuation, so Django Q
records failure instead of a misleading success. Verify `max_attempts=1` before
deployment to avoid automatically repeating the whole combined task.

The snapshot saves old values and relations only for the selected jobs and
companies, and aborts the manual import if backup creation fails or a selected
company is referenced by another source. Keep the snapshot outside the container.
Successful tasks appear in Django Q's admin success list; failures in its failure
list. Logs report processed, persisted, and invalid-record counts separately.
The existing rule that excludes jobs without extracted skills still applies;
processing ten jobs does not necessarily persist all ten. Upserts can update
existing matching Kariera records, which is why the manual test keeps a snapshot.
