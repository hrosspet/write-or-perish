# Operational Runbooks

Internal procedures for support / on-call. Each section is self-contained;
read top to bottom and run the SQL.

---

## Restoring a soft-deleted node within the grace window

Soft-deleted nodes are recoverable via direct SQL within
`SOFT_DELETE_GRACE_DAYS` (defined in `backend/constants.py`, currently
30 days). After that window the daily Celery cleanup task wipes content
+ versions and (when no child rows remain) deletes the row entirely.

The user-facing dialog promises "support can recover it during this
window" — this is how that happens.

### Procedure

1. **Locate the row** and check whether content has already been wiped:
   ```sql
   SELECT id, deleted_at, content IS NOT NULL AS has_content
   FROM node
   WHERE id = <X>;
   ```

2. **If `has_content` is `true`** — restore is possible:
   ```sql
   UPDATE node SET deleted_at = NULL WHERE id = <X>;
   ```

3. **If `has_content` is `false`** — content + versions have already
   been wiped by the cleanup task. Restore is no longer possible. Inform
   the user.

4. **Un-cascading descendants** — if the user originally requested
   `delete_descendants=true`, every descendant the user could edit was
   soft-deleted in the same transaction and shares the exact same
   `deleted_at` timestamp. Restore them all at once:
   ```sql
   UPDATE node SET deleted_at = NULL WHERE deleted_at = '<exact timestamp from step 1>';
   ```
   If descendants were deleted across multiple transactions (different
   timestamps), restore selectively — match each set's timestamp.

   Note: `pinned_at` was only cleared on the *root* during the original
   delete; any pinned descendants kept their `pinned_at` and pop back as
   pinned after restore. This is intentional — restore preserves prior
   state including pinning.

5. **Restoring after content-wipe** — technically possible (just clear
   `deleted_at`), but the user gets back a tombstone shell with no
   content. Generally don't bother.

### Why this is the only restore path

We deliberately did not build a user-facing restore UI in v1 (see
"Q1" in the soft-delete plan). The grace window is a backend safety
buffer for ops, not a feature. Most users won't hit this; for those
that do, support runs the SQL above.

### If you change the grace period

If `SOFT_DELETE_GRACE_DAYS` changes:

- Update `backend/constants.py`.
- Update the dialog body strings in
  `frontend/src/components/DeleteConfirmDialog.js` (or, better, route
  the constant through the API config response).
- The SQL in this runbook is value-agnostic — no edits needed beyond
  updating the section header if you want it to mention the current
  value explicitly.

---

## Backups and restore

Nightly and automated, in two layers:

| layer | what | where | retention |
|---|---|---|---|
| GCP disk snapshot schedule `default-schedule-1` | whole VM disk, crash-consistent | same GCP project as the VM | 14 days |
| `write-or-perish-backup.timer` → `scripts/backup.sh` | `pg_dump` (custom format) + media directory | `BACKUP_BUCKET` in GCS, locked retention | 28 days, **undeletable** |

The snapshot is the fast whole-VM restore. The bucket is the durable,
portable one: once its retention policy is *locked*, nobody can delete or
overwrite a backup for 28 days — not the project owner, not a compromised VM.

**Why 28 days.** The terms say that after an account is deleted for good,
"Copies in our backups are erased within another 30 days"
(`frontend/src/legal/terms.json`, the one source the web and the iPhone
app show, and the privacy policy in `frontend/src/legal/privacy.json`; the deletion email in
`backend/utils/email.py` says the same). The lifecycle rule deletes each
object at age 28, but Cloud Storage runs lifecycle actions asynchronously,
so a deletion can happen some time after the object reaches that age (in
practice within about a day; Google gives no bound). 28 leaves that margin
inside the 30 days. The retention period and
the lifecycle age are both 28: a lifecycle rule never deletes an object
before it has fulfilled the retention policy, so the two don't race.
Soft delete is off on the bucket. With Google's default 7-day soft delete, a
deleted object would stay restorable, and billed, for 7 more days: about 36
days in total.

### What is (and isn't) in the bucket

- `db/<host>-<UTC stamp>.dump` — one full logical dump per night
  (`pg_dump --format=custom --no-owner --no-privileges`, compressed), so
  about 28 dumps at any time.
- `db/<host>-<UTC stamp>.dump.ok` — the dump's size in bytes, written only
  after `pg_dump` and the upload have both succeeded. **Restore only a dump
  that has its `.ok` marker.** A dump without one is from a failed run: when
  `pg_dump` dies midway, gcloud still finishes uploading what it received,
  and under retention that truncated object can't be deleted. It ages out
  with the rest.
- `media/<period start>/…` — voice recordings and TTS audio from
  `AUDIO_STORAGE_PATH`, one folder per 14-day period, named after the
  period's first day (UTC). The first run of a period uploads a full copy
  (all the media, so that night's run takes longer); later runs in the
  period add new files only. The newest folder holds every file that
  existed at the last run; the folder before it stays until the lifecycle
  deletes it, about 14 days into the current period.
- **Skipped from the media:** the transient folders `drafts/` (voice-mode
  drafts), `chunks/` (chunked uploads being assembled, unencrypted) and
  `streaming/` (live recording chunks, batched into `nodes/` at the end);
  and, with encryption on, every file that does not end in `.enc`. Every
  audio writer calls `encrypt_file()`, which writes `X.enc` and then deletes
  `X`, for public and private nodes alike, so a plain file is one about to
  be replaced, being assembled, or an ffmpeg temp file. The
  `.legacy_backup` rollback copies of `backfill_legacy_chunks.py` are
  skipped by the same rule; they are never served.
- **Not included:** `.env.production` (secrets), `logs/`, the frontend build.
  Keep your own copy of `.env.production` somewhere safe — a restore is
  useless without it.

Why one folder per period: with a single additive `media/` folder, the
lifecycle rule would delete every media copy on day 28 and only the next
night's run would upload it again, so for up to a day every 28 days the
bucket would hold no copy of the recordings. Every object in the current
period's folder is less than 14 days old, so none of them has reached the
28-day delete.

The media directory is live. A file deleted between gcloud's listing and its
upload (a purge, a finished recording) makes the rsync fail, so the script
runs it a second time; the new listing no longer has the file, and
`--no-clobber` skips what the first attempt uploaded. The media sync runs
even when the dump failed.

**Encryption.** Node content and audio are KMS envelope-encrypted *before*
they reach the database or disk, so the dumps and media copies are
ciphertext. They are only readable together with the KMS key named by
`GCP_KMS_KEY_NAME`. Two consequences: the bucket is low-risk to store, and
**the KMS key and its old versions must never be destroyed** — that would
kill every backup at once. Rotate, don't destroy.

**Deleted data stays in the backups for up to about 29 days.** The last dump
and media copy made before a deletion are deleted at age 28, plus the
lifecycle's lag. That is inside the 30 days the terms promise. Every other
copy of a dump or of the media (the restore test, the off-Google copy) must
be gone by day 28 too.

### Checking that it runs

```bash
systemctl list-timers write-or-perish-backup.timer     # next / last run
systemctl status write-or-perish-backup.service        # result of the last run
journalctl -u write-or-perish-backup.service -n 50     # its log
journalctl -u write-or-perish-backup-alert.service -n 20   # failure reports
gcloud storage ls -l gs://BUCKET/db/ | tail -6          # dumps and .ok markers landing?
gcloud storage ls gs://BUCKET/media/                    # one folder per 14-day period
sudo systemctl start write-or-perish-backup.service    # run one now
```

Two alerts, both set up in the one-time setup:

- **Heartbeat** (`BACKUP_HEARTBEAT_URL`, required): the script pings it after
  every successful run. The monitor alerts when a ping is overdue, which
  catches a failing run and also a timer that never fires, for example on a
  new VM whose `.env.production` lacks `BACKUP_BUCKET`.
- **`OnFailure=`**: a failed run (or one killed by OOM or a timeout) starts
  `write-or-perish-backup-alert.service` (`scripts/backup-alert.sh`). It logs
  the failure at error priority, pings `BACKUP_HEARTBEAT_URL/fail` so the
  monitor alerts at once, and sends an error to Sentry. Sentry groups repeated
  failures into one issue and emails once; the heartbeat keeps alerting.

### One-time setup

Locking the retention policy is irreversible, so it is the last step: after
a nightly run and a test restore have worked. Until then a setup mistake can
still be corrected.

1. **VM access scope** — ✅ done on 2026-10-20 for `loore-prod-a`. Any new
   prod VM (for example after the planned VM move) needs the same scope.
   Access scopes cap what the attached service account can do regardless of
   IAM, and without a storage scope the VM cannot write to the bucket.
   Adding a scope needs a stop/start (about two minutes of downtime; the
   static IP is reserved and survives). For a new VM, use its name and zone:

   ```bash
   PROJECT=$(gcloud config get-value project)
   SA=loore-kms-sa@$PROJECT.iam.gserviceaccount.com
   gcloud compute instances stop loore-prod-a --zone us-central1-a
   gcloud compute instances set-service-account loore-prod-a --zone us-central1-a \
     --service-account "$SA" \
     --scopes https://www.googleapis.com/auth/cloudkms,https://www.googleapis.com/auth/devstorage.read_write
   gcloud compute instances start loore-prod-a --zone us-central1-a
   ```

2. **Bucket** — same region as the VM (transfer inside a region is free),
   28-day retention (not locked yet), soft delete off, lifecycle deletes at
   age 28, no public access:

   ```bash
   PROJECT=$(gcloud config get-value project)
   BUCKET=gs://loore-prod-backups     # bucket names are global — adjust if taken
   gcloud storage buckets create "$BUCKET" --location=us-central1 \
     --uniform-bucket-level-access --public-access-prevention \
     --retention-period=28d --soft-delete-duration=0
   gcloud storage buckets update "$BUCKET" --lifecycle-file=configs/gcs-backup-lifecycle.json
   gcloud storage buckets describe "$BUCKET" \
     --format="default(retention_policy,soft_delete_policy,lifecycle_config)"
   ```

   The describe must show a retention period of `2419200` seconds (28 days),
   not locked; a soft delete retention of `0`; and one `Delete` rule at age
   28. If soft delete still shows 7 days, run
   `gcloud storage buckets update --clear-soft-delete "$BUCKET"`.

3. **IAM** — the VM's service account may create and list objects, never
   delete them:

   ```bash
   SA=loore-kms-sa@$PROJECT.iam.gserviceaccount.com
   gcloud storage buckets add-iam-policy-binding "$BUCKET" \
     --member="serviceAccount:$SA" --role=roles/storage.objectCreator
   gcloud storage buckets add-iam-policy-binding "$BUCKET" \
     --member="serviceAccount:$SA" --role=roles/storage.objectViewer
   ```

4. **Heartbeat and the VM** — required, not optional:
   - Create a check on healthchecks.io (free plan): period 1 day, grace
     6 hours, email alerts on. Its ping URL is `BACKUP_HEARTBEAT_URL`.
     Another dead-man's-switch monitor works too; the `/fail` ping is
     healthchecks.io's and is simply ignored elsewhere.
   - Install the gcloud CLI on the VM if `gcloud --version` fails (Ubuntu:
     https://cloud.google.com/sdk/docs/install#deb). `gcloud auth list` must
     show the VM service account as active; if a user account is active,
     `gcloud config set account "$SA"`.
   - Add to `.env.production`:

     ```
     BACKUP_BUCKET=gs://loore-prod-backups
     BACKUP_HEARTBEAT_URL=https://hc-ping.com/<check-uuid>
     ```

5. **Deploy** (push to `main`, or run `./deploy.sh`). It installs the backup
   unit, its timer and the alert unit, and arms the timer only when
   `BACKUP_BUCKET` is set (it warns when `BACKUP_HEARTBEAT_URL` is missing).
   Then:
   - run one by hand, `sudo systemctl start write-or-perish-backup.service`,
     and check the journal and the bucket listing (see "Checking that it
     runs"): a dump with its `.ok` marker, and a `media/<period start>/`
     folder. The healthchecks.io check turns green. An `ERROR:` line about
     parallel composite uploads for a large file is harmless: with these
     roles gcloud can't read the bucket's retention setting, and the file is
     uploaded normally.
   - test the alert once: `sudo systemctl start write-or-perish-backup-alert.service`.
     The check turns red and emails you, Sentry shows "Nightly backup
     failed…", and the alert unit's journal has the error line. Run the
     backup by hand again to turn the check green.

6. **First nightly run** — the next day after 08:30 UTC, check that the timer
   ran it by itself: `systemctl list-timers write-or-perish-backup.timer`
   shows a last run, `systemctl status write-or-perish-backup.service` shows
   success, `db/` holds a second dump with its marker, and the
   healthchecks.io check logged a ping at about that time.

7. **Plaintext check** — on the VM, from the project directory. It must
   print 0:

   ```bash
   A="${AUDIO_STORAGE_PATH:-data/audio}"
   find "$A/user" "$A/nodes" -type f ! -name '*.enc' ! -name '*.legacy_backup' -mmin +60 | wc -l
   ```

   These are plain audio files older than an hour, which the backup skips.
   If there are any, list them (`… | head`, paths only) before going on. A
   file whose `.enc` sibling exists is left over from a crash between
   writing and encrypting; delete it (the app would serve it before the
   complete `.enc`). One without a sibling is audio stored before audio
   encryption was turned on: encrypt it (docs/GCP-KMS-SETUP.md, "Encrypt
   Audio Files"; one KMS call per file) so it gets backed up.

8. **Test restore** — run "Restore test" below. It must pass.

9. **Lock the retention policy.** **Irreversible**: the period can later be
   raised, never lowered or removed, and the bucket cannot be deleted while
   it holds objects under retention.

   ```bash
   gcloud storage buckets update "$BUCKET" --lock-retention-period
   gcloud storage buckets describe "$BUCKET" --format="default(retention_policy)"   # isLocked: true
   ```

   Before this step a mistake can be undone:
   `gcloud storage buckets update "$BUCKET" --clear-retention-period` removes
   the policy, after which the objects (`gcloud storage rm "$BUCKET/**"`) and
   the bucket can be deleted, and setup can restart at step 2.

Dry run without GCS: point `BACKUP_BUCKET` at a local directory and run
`bash scripts/backup.sh`. The script does a plain filesystem copy with the
same layout, markers and skip rules.

### Restore

Database — the newest dump that has its `.ok` marker, into a fresh
database, then point `DATABASE_URL` at it:

```bash
DUMP=$(gcloud storage ls gs://BUCKET/db/ | grep '\.dump\.ok$' | tail -1 | sed 's/\.ok$//')
gcloud storage cp "$DUMP" /tmp/restore.dump
createdb writeorperish_restored
pg_restore --no-owner --no-privileges -d writeorperish_restored /tmp/restore.dump
```

Once pgvector is on (see "pgvector ranking for semantic search" below), the
dump creates the `vector` extension: install the pgvector package on the
target server first, or that one step fails. The copies themselves are not
in the dump; after the restore, `flask pgvector-enable --apply` rebuilds
them, and until then searches rank in Python.

Purges re-run by themselves. Both kinds (account deletion, "Delete all my
writing") run 30 days after the request, and the oldest dump is 28 days old,
so a purge that ran after the dump was made is still scheduled in it, and
the beat runs it again.

Media — back onto disk, wherever `AUDIO_STORAGE_PATH` points. The newest
`media/<period start>/` folder holds every file that existed at the last run.
Restore the folder before it first, then the newest one, so that a newest
folder whose first run did not finish is completed from the older one:

```bash
gcloud storage ls gs://BUCKET/media/        # oldest first
gcloud storage rsync --recursive gs://BUCKET/media/<second newest> "$AUDIO_STORAGE_PATH"
gcloud storage rsync --recursive gs://BUCKET/media/<newest> "$AUDIO_STORAGE_PATH"
```

Then two clean-ups in `flask shell` on the restored instance.

The media folders are additive, so they also hold files deleted after their
upload: recordings of accounts deleted for good, of "Delete all my writing",
and the AI replies' audio, which lives under the model account's folder.
Nothing would ever delete these files again, and every new period would back
them up anew. Delete each folder whose node, profile, reference or user is
not in the restored database:

```python
import shutil
from backend.extensions import db
from backend.models import Node, User, UserProfile, ExternalItem
from backend.utils.audio_storage import AUDIO_STORAGE_ROOT as root
ids = lambda cls: {str(i) for (i,) in db.session.query(cls.id)}
nodes, users, profiles, items = ids(Node), ids(User), ids(UserProfile), ids(ExternalItem)
gone = [p for p in root.glob("user/*/node/*") if p.name not in nodes]
gone += [p for p in root.glob("nodes/*/*") if p.name not in nodes]
gone += [p for p in root.glob("user/*/profile/*") if p.name not in profiles]
gone += [p for p in root.glob("user/*/item/*") if p.name not in items]
gone += [p for p in root.glob("user/*") if p.name not in users]
gone += [p for p in root.glob("nodes/*") if p.name not in users]
print(len(gone), "folders to delete")
for p in gone:
    shutil.rmtree(p, ignore_errors=True)

```

TTS regenerated after a period's first upload is kept in that folder in its
old version (the sync never overwrites), while the restored `TTSChunk` rows
describe the new one. Clear the TTS of everything regenerated since the
newest folder's date, so it is generated again when played:

```python
from datetime import datetime
from backend.extensions import db
from backend.models import Node, UserProfile, ExternalItem, TTSChunk
from backend.utils.audio_storage import clear_tts_artifacts
cut = datetime(2026, 10, 22)   # the newest media/ folder's date (UTC)
rows = TTSChunk.query.filter(TTSChunk.completed_at >= cut).all()
for cls, key in ((Node, "node_id"), (UserProfile, "profile_id"), (ExternalItem, "item_id")):
    for e in cls.query.filter(cls.id.in_({getattr(r, key) for r in rows} - {None})):
        clear_tts_artifacts(e)

db.session.commit()
```

Both need the same `GCP_KMS_KEY_NAME` and a service account with the KMS
role, otherwise every node is unreadable ciphertext.

### Restore test — before the lock, then quarterly

Run it on your own machine, not on the prod VM (its disk and memory are
small). It restores the newest complete dump into a scratch database in the
local Docker Postgres and compares row counts with prod. Content stays
ciphertext throughout.

```bash
DUMP=$(gcloud storage ls gs://BUCKET/db/ | grep '\.dump\.ok$' | tail -1 | sed 's/\.ok$//')
gcloud storage cp "$DUMP" /tmp/restore.dump
docker compose cp /tmp/restore.dump db:/tmp/restore.dump
docker compose exec db bash -c '
  createdb -U "$POSTGRES_USER" restore_test &&
  pg_restore --no-owner --no-privileges --exit-on-error -U "$POSTGRES_USER" -d restore_test /tmp/restore.dump &&
  psql -U "$POSTGRES_USER" -d restore_test -c "select count(*) as nodes from node" -c "select count(*) as users from \"user\""'
```

It passes when `pg_restore` finishes without an error and the two counts
match prod's (`flask shell` on the VM: `Node.query.count()`,
`User.query.count()`), or are a little lower because of rows added since the
dump. If `pg_restore` stops with "unsupported version … in file header",
the local Postgres is older than prod's: run the test in a `postgres` image
of prod's major version. Once pgvector is on in prod, the dump creates the
`vector` extension, which the local `postgres` image does not have: run the
test in a throwaway `pgvector/pgvector:pg<major>` container instead.

Media — on the VM, from the project directory, compare the number of files
the backup takes with the number of objects in the newest period folder (the
bucket can hold more: files deleted since the period began; or fewer: files
added since the last run):

```bash
A="${AUDIO_STORAGE_PATH:-data/audio}"
find "$A" -type f -name '*.enc' ! -path "$A/drafts/*" ! -path "$A/chunks/*" ! -path "$A/streaming/*" | wc -l
gcloud storage ls "$(gcloud storage ls gs://BUCKET/media/ | tail -1)**" | wc -l
```

Then delete the local copies; the deletion promise covers them too:

```bash
docker compose exec db bash -c 'dropdb -U "$POSTGRES_USER" restore_test && rm /tmp/restore.dump'
rm /tmp/restore.dump
```

### Off-Google copy

Disk, snapshots and bucket all live under one Google account and one billing
account. A billing failure or account loss takes them together. Once a week,
copy the latest complete dump to a disk you own. The deletion promise in the
terms covers this copy too, so delete old copies in the same step:

```bash
DUMP=$(gcloud storage ls gs://BUCKET/db/ | grep '\.dump\.ok$' | tail -1 | sed 's/\.ok$//')
gcloud storage cp "$DUMP" ~/loore-backups/
find ~/loore-backups -name '*.dump' -mtime +20 -delete   # copied weekly, each one is gone by day 28
```

A copy of the media follows the same rule, counted from the date in the
folder's name, not from the day you copy it: the folder holds files uploaded
since that date, including those of accounts deleted since. Delete a local
copy of `media/2026-10-22/` by 2026-11-19, whenever you made it.

### Known limits

- Nightly dump + crash-consistent snapshot means up to 24 hours of data loss
  in the worst case. WAL archiving is the next step if that stops being
  acceptable.
- A restore loses everything after the dump, deletion requests included: an
  account deletion or "Delete all my writing" requested after the dump's
  time has to be requested again.
- The media sync never overwrites (the bucket refuses overwrites under
  retention). A file that changed after its upload in the current period,
  such as a TTS file regenerated after an edit, keeps its first version in
  that period's folder; the new version arrives with the next period's full
  copy, within 14 days. See "Restore" for clearing such TTS after a restore.
- A media restore also brings back files deleted after their upload; see
  "Restore" for the cleanup.
- A deletion request cannot be honoured inside backups for up to about 29
  days (28 plus the lifecycle's lag). That is the documented window, inside
  the 30 days the terms promise, not a bug.

---

## Celery queue split

Issue #379. By default one Celery worker (`write-or-perish-celery`, 4
pool processes) runs every task, so a reply or a voice turn can wait behind
profile builds and imports, and during a deploy it waits while that worker
drains. The split runs two workers instead:

| worker | unit | reads | runs |
|---|---|---|---|
| interactive | `write-or-perish-celery-interactive` | `interactive` | replies (text, voice, Read/Glean), the voice cache warm, transcription, TTS, the per-user spend-cap check |
| background | `write-or-perish-celery-background` | `background`, `celery` | profile builds, recent context, intentions, digests, poll drafts, imports and pre-fills, syncs, sweeps, purges; on `celery`: Celery's own tasks and anything queued before the switch |

The full table is `TASK_QUEUES` in `backend/celery_queues.py`; a test fails
when a task is missing from it. The unit files are in `deploy/systemd/`.

Two protections work with the split off and on (#613): a memory limit on
the worker that runs the heavy jobs ("Memory limits" below), and a slot
that runs one heavy job at a time ("Heavy-job slot" below). Both are live
from the first deploy that carries them; only the split itself waits for
the switch.

The split is off until `CELERY_SPLIT_QUEUES=true` is in `.env.production`. Off, no
routes are set and every task goes to the default queue `celery`, as before.

What `deploy.sh` does:

- No split unit enabled: what it did before the split (installs, enables
  and restarts `write-or-perish-celery`).
- A split unit enabled: copies both unit files from `deploy/systemd/` when
  they changed, restarts both workers in one call (they drain at the same
  time: the interactive worker up to 90 s, the background worker up to
  5 minutes, so a deploy can take that much longer while a long job runs),
  also restarts the single worker while it still runs,
  and no longer enables it. It never installs or enables a split unit
  itself.
- `CELERY_SPLIT_QUEUES` on without an enabled split unit: the deploy turns
  red, because tasks would wait in queues nobody reads. On while the
  single worker still runs: a warning.

### Memory limits

The single worker (`write-or-perish-celery.service`, in the repo root) and
the background worker (`deploy/systemd/write-or-perish-celery-background.service`)
have a memory limit; the interactive worker has none (its tasks are short
and small, and a limit there would cut off replies):

| unit | `MemoryMax` | `MemorySwapMax` | `OOMPolicy` |
|---|---|---|---|
| `write-or-perish-celery` | 1408M | 0 | `continue` |
| `write-or-perish-celery-background` | 1152M | 0 | `continue` |
| `write-or-perish-celery-interactive` | none | none | `continue` |

Sized for the production host: room for the worker's main process, its
pool processes and one heavy job (the heavy-job slot keeps it to one).

What happens at the limit: the kernel's OOM killer kills one process of
the unit, a pool process: each pool process raises its own
`oom_score_adj` by 300 when it starts (`backend/utils/worker_oom.py`), so
it is picked before the main process, and the one that grew is the
largest. The main process logs `Process 'ForkPoolWorker-N' ... exited with
'signal 9 (SIGKILL)'` and the task's `WorkerLostError`, and starts a new
pool process. A task with `acks_late` and `reject_on_worker_lost` (the
profile window advance, ChatGPT/Claude imports) goes back to the queue;
any other task is lost and reported. A task id killed 3 times is not run
again ("Heavy-job slot" below). `OOMPolicy=continue` matters only on
cgroup v2: there, with systemd's default (`stop`), systemd stops the whole
unit after an OOM kill in it, with every task it runs. On cgroup v1
systemd does not see the kill, and the unit stays up whatever the policy.
`MemorySwapMax=0` keeps the limit the same on a server with swap: the job
is killed, not moved to swap.

A pool process whose peak memory reached about 400 MB
(`worker_max_memory_per_child` in `backend/celery_app.py`; a pool process
at rest uses about half) is replaced once its task ends, so a heavy job's
peak does not stay with an idle process. The worker log then says
`child process exiting after exceeding memory limit (...KiB / 409600KiB)`
at WARNING; that is expected after a heavy job.

There is no `MemoryHigh`. Without swap it frees nothing; it holds a job
that grows past it in a crawl (in a test unit with a 10 % band, about a
minute and a half at 200 MB, longer at the workers' size) before the
kill, and slows every process in the unit meanwhile, which in the single
worker includes replies. Past `MemoryMax` alone, the job is killed at
once.

`deploy.sh` copies `write-or-perish-celery.service` when it changed, runs
`daemon-reload` and restarts the worker, so the limit applies from that
deploy. It copies the split units only once one is enabled (see above);
the first copy is step 2 of "Switching on".

Check what applies and what the worker uses now. `systemctl show` prints
the configured values; the cgroup file is what the kernel enforces. Both
should print `1476395008` for the single worker (1152M, `1207959552`, for
the background worker):

```bash
systemctl show -p MemoryMax -p MemorySwapMax -p OOMPolicy -p MemoryCurrent write-or-perish-celery
stat -fc %T /sys/fs/cgroup   # cgroup2fs: cgroup v2; tmpfs: cgroup v1
# cgroup v2:
cat /sys/fs/cgroup/system.slice/write-or-perish-celery.service/memory.max
# cgroup v1:
cat /sys/fs/cgroup/memory/system.slice/write-or-perish-celery.service/memory.limit_in_bytes
```

On cgroup v1 systemd writes `MemoryMax` as the v1 memory limit, and
`MemorySwapMax` has no effect (there is no swap to limit on a server
without one). `MemoryCurrent` counts the worker's file cache too, which
the kernel reclaims before it kills anything.

An OOM kill shows in the kernel log, under both cgroup versions, and in
the worker log (`journalctl -u` shows it only on cgroup v2, where systemd
watches for it):

```bash
journalctl -k --since "1 hour ago" | grep -iE "out of memory|oom-kill"
grep -E "SIGKILL|WorkerLostError" logs/celery-worker.log | tail   # celery-background.log with the split
```

Adjust with a drop-in, which deploys do not overwrite (they copy only the
unit file itself), for example after measuring:

```bash
sudo systemctl edit write-or-perish-celery   # or write-or-perish-celery-background
# in the editor:
#   [Service]
#   MemoryMax=1536M
sudo systemctl daemon-reload
sudo systemctl restart write-or-perish-celery   # 90 s drain, as in a deploy
```

`sudo systemctl revert write-or-perish-celery` removes the drop-in. A
lasting change of the default belongs in the repo's unit file.

### Heavy-job slot

The heavy jobs run one at a time, on whichever worker runs them:

- profile window passes (`profile_windows.advance_profile_windows`) and
  the synchronous profile task (`exports.update_user_profile`), which
  runs the same window pass inside it for a large build;
- imports: `chat_imports.import_conversations`,
  `imports.import_twitter_archive`;
- pre-fills: `imports.prefill_community_archive`, `imports.prefill_x_api`;
- the Community Archive snapshot refresh
  (`imports.refresh_community_archive_snapshot`).

They use `base=HeavyTask` (`backend/utils/heavy_slot.py`); a test lists
them. A heavy task takes the Redis key `loore:heavy_slot` before it runs.
When another heavy job holds it, the task is queued again in 30–40 s on
the queue it came from, with the same task id, arguments and retry count,
and shows as RETRY (an import's status reads "queued"). It is never
dropped. The holder refreshes the key's 300 s TTL every 30 s from a
heartbeat thread and deletes it when the task ends, with success or with
an error; when the holder is killed (the memory limit, the hard time
limit), the key expires within 300 s. A heartbeat stops by itself after
the task's hard time limit. When Redis cannot be reached, a heavy task
runs without the slot.

A run that is killed (the memory limit, the hard time limit) is not run
again for ever. Each start of a task id is counted under
`loore:heavy_runs:<task id>` (kept 24 h), and a run that ends in any
other way deletes the count. When a task id was killed 3 times, its next
start does not run it: the task fails (FAILURE), the message is acked,
the slot is freed and the worker logs `... was killed in 3 runs ...; it
is not run again` at ERROR (Sentry). A ChatGPT/Claude import then shows
as failed to the user ("The import stopped because it ran out of memory.
Press Confirm Import again to continue where it stopped."), and its
import lock is released so Confirm starts it at once. A profile window
build shows `Profile window build failed: HeavyJobKilled` in the admin's
Profile column, its guard is cleared, and the hourly seeder starts it
again under a new task id. Only tasks with `acks_late` and
`reject_on_worker_lost` come back after a kill, so only they reach the
count; any other killed task fails at once, as before.

```bash
redis-cli get loore:heavy_slot   # "<task name>[<task id>] <token>", or (nil)
redis-cli ttl loore:heavy_slot
grep "waiting for the heavy-job slot" logs/celery-worker.log | tail   # celery-background.log with the split
```

`redis-cli del loore:heavy_slot` frees it by hand. Only do that when the
task it names no longer runs (`celery -A backend.celery_app:celery
inspect active`): otherwise two heavy jobs run at once until it ends.

### Memory

Before switching on, on the VM:

```bash
free -m
# What the current worker uses (PSS counts shared pages once)
for p in $(pgrep -f 'backend.celery_app:celery worker'); do grep '^Pss:' /proc/$p/smaps_rollup; done | awk '{s+=$2} END {printf "%.0f MB\n", s/1024}'
pgrep -fc 'backend.celery_app:celery worker'   # 5: the main process and 4 pool processes
```

The two workers run 7 processes instead of 5 (each a main process, plus 3
and 2 pool processes), so expect them to use about 7/5 of the figure above
once they have run for a while. During steps 2–5 below the single worker
runs beside them; the heavy-job slot keeps it to one heavy job across all
three. If `available` in `free -m` is not well above that estimate, lower
`--concurrency` in the unit files first (to 2 and 1), or free memory for
the switch (for example `docker compose -p wop-staging stop`, and `start`
afterwards). Change the numbers in `deploy/systemd/` in the repo, not in
`/etc/systemd/system/`: once a split unit is enabled, every deploy copies
the repo's files over the installed ones (a drop-in, as in "Memory
limits", stays).

Concurrency. The interactive worker's 3 pool processes are how many
replies, transcriptions and speech jobs run at the same moment. A finishing
voice turn waits for its text for at most five seconds in its process; then
its task ends and is queued again every one to five seconds
(`utils/recording_finish`), and holds no process in between. The background
worker's 2 processes let one long job (an import, an export, the Community
Archive download) run while the every-minute polls go on.

### Switching on

The order matters: every queue gets a reader before any task is routed to
it, and the single worker stops only once nothing new reaches its queue
that the background worker does not also read. Run in `~/write-or-perish`:

1. **Check the code is deployed and the limits apply:**
   `grep -c celery_queues backend/celery_app.py` prints a number above 0,
   and the limit applies to the single worker (the `systemctl show` and
   cgroup file checks in "Memory limits"). Start when no heavy
   job runs (`redis-cli get loore:heavy_slot` prints `(nil)`), so the
   three workers of steps 2–5 do not run beside a job near its limit.
2. **Install and start both workers.** Nothing is routed to their queues
   yet; the background worker shares the default queue with the single
   worker.

   ```bash
   sudo cp deploy/systemd/write-or-perish-celery-interactive.service deploy/systemd/write-or-perish-celery-background.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now write-or-perish-celery-interactive write-or-perish-celery-background
   systemctl is-active write-or-perish-celery-interactive write-or-perish-celery-background
   systemctl show -p MemoryMax -p OOMPolicy write-or-perish-celery-background
   # and the cgroup file, as in "Memory limits" (1207959552)
   ```

3. **Turn the routing on** (check there is no other `CELERY_SPLIT_QUEUES`
   line first):

   ```bash
   grep -n CELERY_SPLIT_QUEUES .env.production
   echo 'CELERY_SPLIT_QUEUES=true' >> .env.production
   ```

4. **Restart every process that queues tasks**, so each reads the setting:
   both new workers (a voice turn queues its reply from a worker), beat
   (with the schedule-file cleanup `deploy.sh` does) and the site. The site
   needs a full restart, a few seconds of 502s: a reload does not re-read
   the env file.

   ```bash
   sudo systemctl restart write-or-perish-celery-interactive write-or-perish-celery-background
   sudo systemctl stop write-or-perish-celery-beat && rm -f celerybeat-schedule celerybeat-schedule.* celery-beat.pid && sudo systemctl start write-or-perish-celery-beat
   sudo systemctl restart write-or-perish
   ```

5. **Stop the single worker.** Its warm shutdown finishes what it is
   running (up to 90 s) and puts what it had reserved or scheduled (tasks
   held until a set time) back on the default queue, which the background
   worker reads, so this step needs no `inspect` check. The same holds for
   the restarts in step 4: each worker reads the queues its held tasks go
   back to.

   ```bash
   sudo systemctl disable --now write-or-perish-celery
   ```

6. **Check** that each worker reads its queues, the queues do not grow, a
   reply runs on the interactive worker, and memory is fine:

   ```bash
   source ~/miniconda3/etc/profile.d/conda.sh && conda activate write-or-perish
   celery -A backend.celery_app:celery inspect active_queues
   redis-cli llen interactive; redis-cli llen background; redis-cli llen celery
   # send a reply on the site, then:
   grep generate_llm_response logs/celery-interactive.log | tail -3
   tail -5 logs/celery-background.log   # the every-minute batch polls
   free -m
   systemctl show -p MemoryCurrent write-or-perish-celery-interactive write-or-perish-celery-background
   ```

   The next deploy's log lists `Celery workers:
   write-or-perish-celery-interactive write-or-perish-celery-background`.

### Switching off

The same steps in reverse. The two workers keep reading their queues until
those are empty, so nothing is left in a queue nobody reads:

1. Remove the setting and restart the processes that queue tasks. From
   then on every new task goes to the default queue, which the background
   worker reads:

   ```bash
   sed -i '/^CELERY_SPLIT_QUEUES=/d' .env.production
   sudo systemctl restart write-or-perish-celery-interactive write-or-perish-celery-background
   sudo systemctl stop write-or-perish-celery-beat && rm -f celerybeat-schedule celerybeat-schedule.* celery-beat.pid && sudo systemctl start write-or-perish-celery-beat
   sudo systemctl restart write-or-perish
   ```

2. Start the single worker: `sudo systemctl enable --now write-or-perish-celery`.
3. Stop the two workers once nothing is left for them. `redis-cli llen
   interactive` and `redis-cli llen background` stay at 0, and `inspect
   active`, `inspect reserved` and `inspect scheduled` list nothing under
   `interactive@…` and `background@…`, except at most a Read's batch poll
   (`generate_llm_response`, see below). A scheduled task is one a worker
   holds until a set time: an import's retry after its time limit, the
   spaced bookmark syncs, the spend-cap check 15 s after a call, a heavy
   job waiting for the heavy-job slot. Stopped before that time, it goes
   back to a queue nobody reads. A heavy job that waits keeps coming back
   to the background queue until it gets the slot and runs there, so wait
   for it too.

   ```bash
   source ~/miniconda3/etc/profile.d/conda.sh && conda activate write-or-perish
   redis-cli llen interactive; redis-cli llen background
   celery -A backend.celery_app:celery inspect active
   celery -A backend.celery_app:celery inspect reserved
   celery -A backend.celery_app:celery inspect scheduled
   # all empty for interactive@… and background@…:
   sudo systemctl disable --now write-or-perish-celery-interactive write-or-perish-celery-background
   ```

   A task a stopping worker still held goes back to its queue, which
   nobody reads any more. These recover on their own: a Read's batch poll
   (it re-queues itself to the interactive queue every 2 minutes until its
   batch ends; the 10-minute `resume_stuck_feed_batches` sweep restarts it
   on the default queue), profile seeds (the hourly seeder), digests (the
   nightly sweep) and purges (the every-minute check). An import, a
   bookmark sync or a spend-cap check stranded there does not, which is
   why step 3 waits until the workers hold nothing else.

### Docker Compose (local dev, staging)

The same setting: `CELERY_SPLIT_QUEUES=true` in `.env` (dev) or in
`.env.staging` (staging; the next staging deploy applies it), then
`docker compose up -d`, which recreates the backend, the workers and beat
with it. The `celery` service is the interactive worker and
`celery-background` the background one. Both start through
`backend/celery_queues.py`, which picks their queues from the setting.
Off, `celery` runs the same worker command as before the split and
`celery-background` starts no worker (it waits, so that Compose does not
restart it). There are no ordered steps on dev and staging; switching off
there can leave a task queued at that moment in a queue nobody reads.

---

## pgvector ranking for semantic search (#331)

Semantic search (Cmd+K, the agentic archive search, references, similar
items) ranks embeddings by cosine similarity. Without pgvector, every search
streams all of the user's vectors (6 KB each) out of Postgres and scores
them in Python. With pgvector on, Postgres ranks a copy of each vector and
returns only the top results.

It is off until these steps are done, and the deploy does not depend on
them: the models have no pgvector column, so `flask db migrate` generates
nothing for it. The copies live in their own schema, `vec`, which Alembic's
autogenerate does not compare, so it never proposes to drop them. Each web
and worker process checks once, at its first search, whether the extension
and the copy tables exist.

### Turning it on

1. Install the pgvector package for the server's PostgreSQL major version
   (`postgresql-<major>-pgvector` from the PostgreSQL project's package
   repository, or build pgvector from source).
2. As a superuser, connected to the app's database (`sudo -u postgres psql
   -d <database>`), with the app's database role as `<app role>` (the user
   in `DATABASE_URL`):

   ```sql
   CREATE EXTENSION IF NOT EXISTS vector;
   CREATE SCHEMA IF NOT EXISTS vec AUTHORIZATION <app role>;
   ```

3. From the project directory, with the app's environment: a report first.
   It changes nothing and prints how many rows will be copied and about how
   much disk that takes (~8.5 KB per embedding, about what the embedding
   table already uses). Check the free space on the database's disk against
   it.

   ```bash
   flask pgvector-enable
   ```

4. Copy. Idempotent: run it again at any time, it only copies what is
   missing. It reads 500 rows at a time and commits each chunk, so memory
   stays small; on a laptop it copied 62,000 rows in 90 s.

   ```bash
   flask pgvector-enable --apply
   ```

5. Restart the web and worker services (or deploy) so each process checks
   again. From then on the embedding sweep copies what it embeds.

### Checking that it works

```bash
flask pgvector-compare --username hrosspet
```

It takes the user's newest embedding as the query, ranks that user's
archive in SQL and in Python, prints both timings and whether the top 10
agree. It reads embedding rows only, no content. Expected: `Same top 10 in
the same order: yes`, with a score difference around 1e-7 (pgvector sums in
single precision). Each web and worker process also logs `pgvector ranking
on (schema vec)` once, at its first search.

If a SQL ranking fails, the process logs `pgvector ranking failed` (it goes
to Sentry), rolls back to a savepoint and ranks in Python until it restarts.

### Turning it off

As the app's role or a superuser, both lines in the same session:

```sql
SET lock_timeout = '5s';
DROP SCHEMA vec CASCADE;
```

The drop needs an exclusive lock on the embedding tables (the copies'
foreign keys point at them), so it waits for every running read of them,
such as the nightly dump, and every search would queue behind it. With the
timeout it gives up after 5 s instead: if it fails with `canceling
statement due to lock timeout`, run both lines again a little later.

Each web and worker process then logs one failure (`pgvector ranking
failed`, or `pgvector copy sync failed` from the embedding sweep) and ranks
in Python from then on; no restart is needed. Nothing else refers to the
schema, and the space is freed at once. The extension can stay; `DROP
EXTENSION vector;` removes it too.

A table that has copies cannot be dropped without `CASCADE` (the copies'
foreign keys point at `node_embedding` and `external_item_embedding`);
nothing in the app drops them.

## Speech engine: switching to the Realtime API (#848)

OpenAI shuts off `gpt-4o-mini-tts`, and every model of `/v1/audio/speech`,
on **2027-01-06**. From then on every spoken reply, profile and saved
reference, the streamed voice reply and the announcement and refusal clips
fail unless production runs another engine. `TTS_ENGINE` chooses the engine
for all of them; speech stays OpenAI's for everyone with the first two. The
third, `elevenlabs`, and the fourth, `azure`, send the texts to another
company: read "Switching to ElevenLabs" or "Switching to Microsoft's voice"
below first.

| Setting | Default | What it does |
|---|---|---|
| `TTS_ENGINE` | `speech` | `speech`: `/v1/audio/speech`, `gpt-4o-mini-tts`, voice `alloy` (until 2027-01-06). `realtime`: the Realtime API (`backend/utils/realtime_speech.py`). `elevenlabs`: ElevenLabs (`backend/utils/elevenlabs_speech.py`, settings in [SPEECH-ELEVENLABS.md](SPEECH-ELEVENLABS.md)). `azure`: Microsoft's Azure Speech (`backend/utils/azure_speech.py`, settings in [SPEECH-AZURE.md](SPEECH-AZURE.md)) |
| `TTS_REALTIME_MODEL` | `gpt-realtime-2.1-mini` | Needs a row in `REALTIME_SPEECH_PRICING` (`backend/config.py`); `gpt-realtime-2.1` has one too (about 3.4 times the price) |
| `TTS_REALTIME_VOICE` | `alloy` | One of alloy, ash, ballad, coral, echo, sage, shimmer, verse, marin, cedar |
| `TTS_READ_CHECK_EDGE` | on | `false` turns off the transcription of each part's first and last 6 s |
| `TTS_READ_CHECK_RETRIES` | `2` | How many more times a part is made when a reading fails a check |
| `TTS_READ_CHECK_*` (others) | see `backend/config.py` | The checks' thresholds |

A wrong engine name, a voice the Realtime API does not offer, or a model
without a price row stops the app at boot (`validate_tts_settings`), so a
typo shows as a failed deploy rather than as failing speech.

### Switching production

1. Listen first, on staging: set `TTS_ENGINE=realtime` and the voice,
   restart, and play to the end, listening for missing words and sentence
   endings:
   - one long reply (several parts of up to 4,096 characters),
   - one reply in Slovak, and one in Chinese or Japanese if an account
     writes in it (their lengths are estimated by script,
     `backend/utils/spoken_length.py`, from one short reading each),
   - a profile and a voice turn.

   Locally works too; the local images need the `websockets` package from
   the lock: `make dev-build` once (`docs/LOCAL-DEV.md`).
2. Add to the server's environment file:

   ```bash
   TTS_ENGINE=realtime
   # optional, these are the defaults:
   TTS_REALTIME_MODEL=gpt-realtime-2.1-mini
   TTS_REALTIME_VOICE=alloy
   ```

3. Restart the web and worker services (or deploy). Each process reads the
   setting at start. The deploy installs `websockets` from the lock.
4. Check: make one spoken reply. The interactive worker's log shows
   `Realtime speech: N chars, S s of audio, 1 reading(s), first audio ...`
   per part. In a flask shell, today's speech cost rows:

   ```python
   from datetime import datetime, timedelta
   from backend.models import APICostLog
   since = datetime.utcnow() - timedelta(hours=1)
   rows = APICostLog.query.filter(APICostLog.created_at >= since, APICostLog.model_id.in_(["gpt-realtime-2.1-mini", "gpt-realtime-2.1", "gpt-4o-transcribe"]), APICostLog.request_type.in_(["tts", "cohort_tts"])).all()
   [(r.model_id, r.request_ref, r.audio_duration_seconds, r.cost_microdollars) for r in rows]
   ```

   `request_ref` is `None` for a kept reading, `speech:rejected` for a
   reading that failed a check and was made again (paid all the same),
   `speech:check` for the check's transcription. Expect about 10 % of
   parts made again on `gpt-realtime-2.1-mini` (14 of 139 test readings
   left the text), far fewer on `gpt-realtime-2.1`. Sentry gets a warning
   `Speech reading rejected: <check>` for each.
5. In the first days, listen to replies to the end for missing words or a
   missing sentence ending: the checks were set on the same 139 readings
   they catch, so a kind of departure not seen there can still play.

What changes for stored audio: nothing. Complete audio is served from its
files whatever the engine. A run that stopped halfway and is retried after
the switch makes all of its parts again with the new engine (one audio,
one voice). The four announcement and refusal clips are made once more
with the new voice on their next request.

### Switching to ElevenLabs (A.237)

What it does and what was measured: [SPEECH-ELEVENLABS.md](SPEECH-ELEVENLABS.md).
On staging or locally the steps below are enough. **Not in production before
people have been told** who gets the texts (the privacy page, and the
sentences in the web and phone apps that name OpenAI for reading aloud) and
the provider's terms for this use are settled.

1. In the ElevenLabs account: switch off "Improve the models for everyone"
   (Terms and privacy, Data use); make a key with the permissions
   `text_to_speech` and `speech_history_write` and nothing else, with a limit
   of credits.
2. In the server's environment file, for the web server and the workers:

   ```bash
   TTS_ENGINE=elevenlabs
   ELEVENLABS_API_KEY=...
   # optional, these are the defaults (the voice is Brian):
   TTS_ELEVENLABS_MODEL=eleven_v4_turbo
   TTS_ELEVENLABS_VOICE=nPczCjzI2devNBz1zQrb
   ```

3. Restart the web and worker services (or deploy).
4. Check: make one spoken reply. The worker's log shows
   `ElevenLabs speech <request id>: N chars, S s of audio, first ...` per part.
   Then look into the account's history: it must be empty again. An error "the key may not
   delete from the history" means that the key lacks the second permission.
5. When speech fails: `ElevenLabsSpeechFailed` in the log carries their code
   (`quota_exceeded`: no credits left; `invalid_api_key`; `voice_not_found`).
   `HTTP 429` at the end, after five waits: the plan allows too few requests
   at the same time.

### Switching to Microsoft's voice (A.238)

What it does and what nobody has tried yet: [SPEECH-AZURE.md](SPEECH-AZURE.md).
**Not in production before people have been told** who gets the texts (the
privacy page, and the sentences in the web and phone apps that name OpenAI for
reading aloud).

1. In the Azure portal: a "Speech" resource in Germany West Central, tier S0
   (the free tier F0 is enough for step 2, but only the paid tier's sound may
   be used commercially). Take one of its two keys.
2. Listen first. A few invented sentences with this engine and without the
   app, from the repository's root, with the backend's Python:

   ```bash
   read -rs AZURE_SPEECH_KEY && export AZURE_SPEECH_KEY
   python - <<'PY'
   import os, wave
   from backend.utils import azure_speech as az
   speaker = az.Speaker(os.environ["AZURE_SPEECH_KEY"], "germanywestcentral",
                        "de-DE-SeraphinaMultilingualNeural")
   for n, text in enumerate((
           "I hear you. You wrote it down in Loore, and that was enough.",
           "Rozumím ti. Zapsala sis to v Loore a na dnešek to stačilo.",
           "Rozumiem ti. Zapísala si si to v Loore a na dnešok to stačilo.",
           "I hear you. You wrote: “Někde u starého mostu mě přešel strach "
           "z odchodu.” What made you sure?")):
       reading = speaker.speak(text)
       with wave.open(f"azure-{n}.wav", "wb") as f:
           f.setnchannels(1); f.setsampwidth(2); f.setframerate(24000)
           f.writeframes(reading.pcm)
       print(n, round(reading.first_audio_s, 2), round(reading.total_s, 2))
   PY
   ```

   Listen to the beginning of each file, and to how "Loore" is said.
3. **Only when the code with this engine is deployed and runs** (older code
   doesn't start with `TTS_ENGINE=azure`): in the server's environment file,
   for the web server and the workers, on staging first:

   ```bash
   TTS_ENGINE=azure
   AZURE_SPEECH_KEY=...
   # optional, these are the defaults:
   AZURE_SPEECH_REGION=germanywestcentral
   TTS_AZURE_VOICE=de-DE-SeraphinaMultilingualNeural
   ```

4. Restart the web and worker services. A wrong name or a missing key stops
   the app at its start and names the setting.
5. Check: make one spoken reply and one long reading in the language of most
   entries. The worker's log shows `Azure speech: N chars, S s of audio,
   first audio ...` per part; the admin's spending shows an amount for
   Azure.
6. So that people can choose their own voice (A.259), make the samples once,
   on the server, with its key. Until then there is no choice, and everybody
   hears the default:

   ```bash
   flask voice-samples          # what is missing, and the price
   flask voice-samples --make   # 0.42 dollars, about 0.48 billed; 115 requests
   ```

   `Azure refused the voice ...` in the log or in Sentry later on: Microsoft
   took a voice away. Remove its line from `backend/utils/speech_voices.json`.
7. When speech fails, `Azure speech failed after ...` in the log carries the
   status. `wrong_key_or_region (HTTP 401)`: the key belongs to another
   region. `bad_request (HTTP 400)`: the voice's name, or a sign the service
   does not take. `too_many_requests (HTTP 429)` after five waits: the service
   is full for this voice in this region, or the free tier's 20 requests a
   minute. `wrong_length` or `silence`: the sound was refused by Loore.

### Switching back

From ElevenLabs: set `TTS_ENGINE` to another engine and restart.

From Microsoft's voice: set `TTS_ENGINE` to another engine and restart the web
and worker services; the key can stay. What Microsoft's voice has read stays
and plays. **Do this before going back to code from before this engine**: with
`TTS_ENGINE=azure` that code refuses to start.

From the Realtime API, before 2027-01-06 only: remove `TTS_ENGINE` (or set
`speech`) and restart both. Audio made with the realtime engine stays and
plays; a run retried after switching back makes its parts again with the
Speech API engine. After 2027-01-06 the Speech API engine fails every
call; switch the realtime model or voice instead.

## Live voice calls: switching them on

`docs/LIVE-CALL.md` says what a call is. Everything about it is off until
`LIVE_CALL_V1` is on.

| Setting | Default | What it does |
|---|---|---|
| `LIVE_CALL_V1` | `false` | On: admins and `LIVE_CALL_USER_IDS` can call. Off: every `/api/call` route answers 404 and the page shows no entry |
| `LIVE_CALL_USER_IDS` | empty | Comma-separated user ids |
| `LIVE_CALL_FOR_ALL` | `false` | Everyone, while `LIVE_CALL_V1` is on |
| `LIVE_CALL_EFFORT` | `low` | The effort of a call's replies, for models that take one. Set but empty: the model's usual effort (about 1 s slower to the first word) |
| `LIVE_CALL_TRANSCRIBE_MODEL` | `gpt-live-transcribe` | Needs a row in `AUDIO_PRICING` (`backend/config.py`) |
| `FIRST_REFLECTION_LIVE_MINUTES` | `20` | Minutes of live conversation in the first reflection before the free period starts, altogether. Then Record records without live |

The web app and both Celery workers read them: restart all three after a
change.

A call's replies run in the interactive worker, one slot for each reply
while it is written and spoken. With three slots a third person calling at
the same time as two others, or as anybody's voice or text reply, waits for
a slot before a word is written (`queue` in `GET /api/call/timing`).
Raising the interactive worker's concurrency (see "Celery queue split") is a
condition for giving calls to anybody but the admins: in a test five calls on
three slots delayed 4 to 5 of 16 replies of other people, by up to 5.9 s.

## Limits on emails to typed-in addresses

`POST /auth/magic-link/send` (sign-in) and `POST /api/dashboard/email`
(email change) count requests per client (network address) in Redis
(`backend/utils/send_limits.py`). Two environment settings size that
bound, for both routes:

- `SEND_LIMIT_CLIENT_PER_15_MIN`: requests per client in 15 minutes;
- `SEND_LIMIT_CLIENT_PER_DAY`: requests per client in a day.

Unset, the defaults in `send_limits.py` apply. Raise them before an event
where many people sign up from one network (a workshop, a talk), then
restart the web service so it reads them. The limits per address and per
account are fixed in the code.

A client over the bound gets a 429 with a calm message. To let a network
in at once, delete its counters:
`redis-cli --scan --pattern 'loore:send-limit:*:client:*' | xargs -r redis-cli del`
(that clears every client's counters, not one network's).

Sign-in emails also have two caps a day, counted for every address alike
(with an account or without): per client, `SIGN_IN_EMAILS_PER_CLIENT_PER_DAY`
(unset: 10), and for all clients together, `SIGN_IN_EMAILS_PER_DAY`
(unset: 200; `send_limits.EMAILS_PER_CLIENT_PER_DAY`, `EMAILS_PER_DAY`).
Over a cap an address without an account gets no email, while an
account's sign-in email is always sent; the asker gets the usual "link
sent" answer either way. When the cap for all is reached, Sentry gets one
event a day ("… reached their cap of N a day. They came from M different
clients …"). New people cannot sign up by email until the 24-hour window
ends, so when that event arrives, look at whether the sign-ups are real;
if they are, raise the setting and restart the web service, or let them
in at once by deleting the counters:
`redis-cli --scan --pattern 'loore:send-limit:sign-in:all-emails*' | xargs -r redis-cli del`
(and `'loore:send-limit:sign-in:client-emails:*'` for the per-client
ones). Raise `SIGN_IN_EMAILS_PER_DAY` beforehand for a day that may bring
more sign-ups (a launch, a post that spreads), and
`SIGN_IN_EMAILS_PER_CLIENT_PER_DAY` for a workshop on one network: with
the default, the eleventh new person on one network that day gets no
email and no message saying so.

A group on one network also meets the web server's own request limits
per address (`configs/nginx.txt`, the `limit_req` lines): sign-in routes
allow 60 requests at once and then one every 3 seconds (an X sign-in is
4 requests), and `/api/` allows 200 at once and then 10 a second (opening
the app is 6 to 12). About 25 people opening the app in the same moment
on one network can reach the `/api/` limit; some first page loads then
fail and work on reload. Before such an event, raise `burst` on those
lines and deploy.

The sign-in email is handed to the mail relay after the answer has gone
out (`routes/auth._send_after_answer`), so how long the answer takes
does not depend on whether an email was sent. A relay failure shows in
the log as "Error in magic link send", as before.

## A dependency advisory email arrived: what to do

Once a day (04:13 UTC) the server looks every package of
`backend/requirements.lock.txt` and of `frontend/package-lock.json` (the
deployed checkout's) up in the OSV advisory database
(`backend/utils/dependency_check.py`, `backend/utils/npm_lock.py`). It
emails `SPEND_ALERT_EMAIL` when the findings change (a new advisory, or one
gone), and once a week while any remain. Each finding names the package,
the installed version, the advisories with links, the release that fixes
them when OSV lists one, and the command that updates the package. The
Python packages and the web app's packages have separate sections, and
the subject counts both ("1 of the server's Python packages and 2 of the
web app's packages have published advisories").

The findings are not published on GitHub on purpose: until the fix is
deployed, keep the advisory out of issues, pull request text and commit
messages.

The web app's packages are looked up in two groups:

- **Ships to browsers**: the packages reachable from the app's own
  dependencies in `frontend/package.json` (`dependencies` and
  `optionalDependencies`) through the lock's dependency graph, resolved
  the way Node resolves them (a copy nested under a package before the top
  one), without `react-scripts`, the four test libraries
  (`@testing-library/dom`, `@testing-library/jest-dom`,
  `@testing-library/react`, `@testing-library/user-event`) and what only
  they bring in. The test libraries are listed in `dependencies`, but only
  the tests import them (`TEST_TOOL_ROOTS` in `backend/utils/npm_lock.py`;
  `frontend/package.json` is left as it is). A package that both an app
  dependency and `react-scripts` or a test library use counts as shipping.
  So do `webpack`, `@babel/runtime` and `regenerator-runtime`, in every
  installed copy: the build writes their code into every bundle
  (`ALWAYS_SHIPPED` in `backend/utils/npm_lock.py`); an advisory that
  matters only while building one of them emails too. This group's
  findings are emailed exactly like the Python ones; each names the app
  dependency it ships with.
- **Build tooling**: everything else in the lock: `react-scripts` and its
  tree (compiler, bundler, test runner, dev server), the test libraries'
  trees and anything only `devDependencies` bring in. Its advisories
  matter only while the app is built, so they send no email by themselves,
  except a report of a malicious package (below). An email that goes out
  for another reason, and `flask dependency-check`, show them as one line:
  "Build tooling of the web app (react-scripts, the test libraries and the
  packages only they bring in; N checked): A advisories for P packages",
  where A counts distinct advisories and P the installed package versions
  they affect. OSV's batch answer carries no severity, so there is no
  count by severity. `flask dependency-check --build-tooling` lists them,
  one line per package with the advisory ids.

A report of a malicious package in the build tooling (OSV ids starting
`MAL-`) has an email of its own: "A package in the web app's build
tooling is reported as malicious", to the same `SPEND_ALERT_EMAIL`, only
on production, as the other emails. It names each package, its version
and the report's link. It is sent when a report appears that the last
such email did not name, and once a week while any remain; a report that
is gone sends nothing, and one that comes back is new again. The
findings email keeps counting them in its build tooling line. Do not wait
for a routine update: the build runs that code on GitHub's machines and
its output ships. Remove or replace the package as for a web finding
below; `flask dependency-check --build-tooling` on the server lists the
build tooling's advisories.

Each part keeps its own last successful lookup. When one part's lookup
fails (OSV unreachable, an error answer, its lock missing or unreadable),
the other part is reported as usual; the email says that the failed part's
lookup failed and lists its findings from the last email, which stand
until it runs again (none of them counts as gone). When a part has not
completed a lookup for more than 3 days, an email says since when and
why, once a week while it stays so.

### A Python package

1. In a checkout of `main`, on a new branch, for each package the email
   names:

   ```bash
   scripts/refresh_dependency_lock.sh --now NAME
   ```

   It moves that package alone to its newest release, without the 7-day
   wait, keeps every other package at its version, and records the
   package in `backend/requirements.cooldown-exceptions.txt` so the next
   monthly refresh keeps the release. When the email says the range in
   `backend/requirements.txt` does not allow the fixed release, change
   that range first, then run the command.
2. Commit the requirements file (if it changed), both lock files and the
   exceptions file, push, and open a pull request. A plain title is
   enough ("Update NAME to X.Y"); it need not say why.
3. CI runs the backend tests on the branch. Merge it: the push to `main`
   deploys, and `deploy.sh` installs the new lock.
4. After the deploy, from the project directory on the server, with the
   app's environment:

   ```bash
   flask dependency-check
   ```

   It looks the deployed lock up at once and prints what it finds,
   without sending an email. The next daily run (04:13 UTC) sends the
   email saying the finding is gone.

### A web app package that ships to browsers

1. In a checkout of `main`, on a new branch, in `frontend/`, for each
   package the email names, run the command it gives:
   - One of the app's own dependencies (the email says so):

     ```bash
     npm install --legacy-peer-deps NAME@FIXED
     ```

     When the email says the fixed release is a new major release, read
     its upgrade notes and try the app with it before merging.
   - A package that ships with one of the app's dependencies:

     ```bash
     npm update --legacy-peer-deps NAME
     ```

     It moves the package to the newest release the packages that use it
     allow. When `frontend/package-lock.json` still has the old version
     afterwards (`npm ls NAME` shows which package holds it back), either
     update that package, or add an override to `frontend/package.json`
     and install again:

     ```json
     "overrides": { "NAME": "FIXED" }
     ```

     ```bash
     npm install --legacy-peer-deps
     ```

     An override forces the release on packages that did not ask for
     it, so prefer it for a patch or minor release. When the email says
     the fix is a new major release, update the app dependency it names
     to a release that uses the fixed one instead.
2. Check that the app still installs, passes its tests and builds as CI
   and the deploy do:

   ```bash
   npm ci --ignore-scripts --legacy-peer-deps
   npm test -- --watchAll=false --passWithNoTests
   npm run build
   ```

3. Commit `frontend/package.json` (if it changed) and
   `frontend/package-lock.json`, push, and open a pull request. A plain
   title is enough ("Update NAME to X.Y"); it need not say why.
4. Merge it: the push to `main` deploys; the deploy workflow builds the web
   app from the new lock, and the server's checkout gets the new lock,
   which the next daily run reads. `flask dependency-check` on the server
   after the deploy shows the result at once, without sending an email.

### Either kind

When OSV lists no fixed release yet, there is nothing to update; the
weekly reminder comes until a fix is released or the package is replaced.
`DEPENDENCY_CHECK_ENABLED=false` in the server's environment, then a
restart of the Celery workers, turns the daily check off (both parts).

## The clipper in the Chrome Web Store

The References page's Chrome clipper card follows one setting,
`CLIPPER_WEB_STORE_URL`, read by the web service at start and sent to the
web app in `GET /api/dashboard` (`clipper_web_store_url`).

| Setting | Default | What it does |
|---|---|---|
| `CLIPPER_WEB_STORE_URL` | empty | Empty: the card says "The clipper is not in the Chrome Web Store yet." Set: the card links "Install the clipper from the Chrome Web Store" to this address, followed by the step that connects the clipper to Loore. |

Anything but an https address with a host stops the app at boot
(`validate_clipper_settings` in `backend/__init__.py`), so a typo shows as
a failed deploy rather than as a broken link.

Once the clipper's store page is public:

1. Add its address to the server's environment file:

   ```bash
   CLIPPER_WEB_STORE_URL=https://chromewebstore.google.com/detail/<the clipper's id>
   ```

2. Restart the web service (or deploy).
3. Check: the References page, with External references on, shows the
   link in the Chrome clipper card (reload once: the page reads the
   setting when it loads the account).

To go back, remove the line and restart.

---

## The review account (A.207)

A store's reviewer (the Chrome Web Store now; Apple's and Google Play's
later) signs in to one review account at `/review-sign-in` with its
username and a code, without a mailbox. The account is at the level
`test` (`backend/utils/review_account.py`): it uses no AI and cannot turn
AI on, everything in it stays private, and it cannot change its username
or email, connect X, delete itself or its content, invite anyone, make
API tokens other than the clipper's one-click connect, send reports or
ideas, subscribe, take a letter or a free period, fetch from the
Community Archive, bring back content the admin purged, or import more
than 5 MB at once. It saves references with the clipper, Save
a link and the share routes, as any account with External references on.

| Setting | Default | What it does |
|---|---|---|
| `REVIEW_SIGNIN_ENABLED` | off | Off: `POST /auth/review-sign-in` answers 404 and `/review-sign-in` goes to the home page. On: the page shows the username and code fields |

Only `flask review-account` sets or removes the level; the admin's plan
editor refuses it, and an admin account can never hold it.

### Setting it up

On the server, in the app's directory with its environment loaded, as
for the other `flask` commands:

1. `flask review-account create --username <name> --email <address>`:
   a new account at the level `test`, approved, External references on,
   Default AI usage None, terms not accepted (the reviewer accepts them,
   as anyone does). Use an address you can read: it also signs in by
   email link. An existing account with that username or email is
   turned into one only when it has no content, is not an admin, has no
   subscription and is not being deleted.
2. `flask review-account set-code --username <name>` prints the code
   once. Loore keeps only a salted hash of it; a lost code is replaced by
   running the command again, which also ends the sign-ins made with the
   old one.
3. Add `REVIEW_SIGNIN_ENABLED=true` to the server's environment file and
   restart the web service (or deploy).
4. Check: `flask review-account show --username <name>` says `level: test
   (review account)` and `code: set`; in a private window,
   `/review-sign-in` signs in with the username and the code and shows
   the terms dialog; Account says "This is a review account."
5. Give the address of `/review-sign-in`, the username and the code only
   in the store's private field for test instructions (the Chrome Web
   Store's test instructions; App Store Connect's and Play Console's
   review notes later), never on the store listing or anywhere public.

### During and after the review

- `flask review-account show --username <name>` gives the last review
  sign-in; never the code.
- Every attempt is logged by the web service ("Review sign-in refused
  from …", "Review sign-in of user …", "over the limit"), with the
  network address and never the code.
- Attempts are limited to 10 in 15 minutes and 30 a day per network
  address. Over the limit the page asks the person to wait; the counts
  end with their window. Attempts from other addresses never hold a
  reviewer's sign-in.
- After the review: `flask review-account clear-code --username <name>`
  ends every sign-in of the account (browsers, apps and the clipper's
  tokens), and `REVIEW_SIGNIN_ENABLED` can go off again.
- Between reviews, empty the account so the next reviewer meets nothing
  from the last: the admin panel's "Purge data" on its row (a review
  account cannot bring the content back; the purge completes after its
  grace period), or `remove` it and `create` a new review account under
  another username and email, then delete the old one from the admin
  panel.
- `flask review-account remove --username <name>` ends the level: the
  account is on the "free" plan and waits for approval like a new
  account, with no code, no sign-ins and Default AI usage None.

---

## The Beta's opening: free periods first, payments later (A.201)

The Beta can start before the payment provider is live (Peter,
2026-12-14: "The free period dialog and the 14 day counter must work for
Beta independent of Stripe"). Two settings, read by every process at
start (the web app and both Celery workers):

| Setting | What it does |
|---|---|
| `FREE_PERIODS_ENABLED` | With `COHORT_V1`: the Beta's rules (who is let in, a new account on "free", the start dialog, the 14 days, the period's usage ceiling, the first reflection's limits, the waiting list, the alpha testers' month and the alpha accounts' waiting list) with payments off. Nothing offers a way to pay. Without `COHORT_V1` it does nothing, and the app logs `FREE_PERIODS_ENABLED is set, but COHORT_V1 is off` at start. |
| `PAYMENTS_ENABLED` | Checkout, the billing portal, the webhooks and referrals. In production only with a live key; otherwise the app logs `payments stay off in production` at start and keeps them off. It also turns the Beta's rules on by itself. |

Details of what a person meets: `docs/experiments/FIRST-LETTERS.md`,
"Before the payment provider is live".

### 1. At the Beta's start

Before the Beta's branch is merged (the merge deploys), set the launch day
everywhere it is written, and commit what it changed:

```sh
python3 backend/scripts/set_launch_date.py YYYY-MM-DD
```

It changes the announcement's date, the "Last updated" line of the Terms and
the Privacy Policy, the apps' copies of the Terms and the date in the commands
below. Without a date it shows what each place says. The phone apps show the
new Terms date from their next build.

1. `COHORT_V1=true` (the letters) and `FREE_PERIODS_ENABLED=true` in the
   server's environment; `PAYMENTS_ENABLED` stays unset.
   `UNINVITED_FREE_PERIOD` as decided for people without an invitation
   (off: the waiting list).
2. Restart the web and worker services (or deploy).
3. Check:
   - the web app's start log has neither warning above;
   - `GET /api/pricing` answers 200 with `"payments_open": false`;
   - a test account made now has the plan "free"; an alpha tester keeps
     "alpha" and meets no dialog;
   - an invited test account gets the start dialog, and Account says
     "Subscriptions are not open yet." once its days run.
4. The alpha accounts (A.225), in this order. Each command shows what it
   would do; run it again with `--apply` to act. The ids below are
   made-up; take the real ones from the admin's Users tab.

   1. The free month for the alpha testers who stay, dry run first:

      ```sh
      flask alpha-free-month --start 2026-12-22 --ids 101,102,103
      flask alpha-free-month --start 2026-12-22 --ids 101,102,103 --apply
      ```

      It names every id it leaves out and why (an admin, not on "alpha",
      prepared ahead, came in by an invitation, already on the waiting
      list, no such account).
   2. Then every other alpha account someone used goes on the Beta's
      waiting list, dry run first:

      ```sh
      flask alpha-to-waiting-list
      flask alpha-to-waiting-list --apply
      ```

      The dry run lists every account it would move. That list must not
      contain a tester: if it does, stop, and give that id the month
      first (step 1). Accounts that accepted an invitation earlier are
      listed apart: they move to "free" too, but get their invitation's
      free period and are held at their letter until Start; a tester
      among them belongs in step 1.

   `--except-ids 104,105` leaves accounts as they are; `--ids` moves only
   those named. Without `--ids` it also moves accounts prepared ahead that
   nobody signed in to, and accounts that came in by their invitation, to
   "free" for their own rule, as the month command does. Admin accounts
   are never changed.

   If the order was wrong (the waiting list first, so testers 101 and 102
   were moved; the month command then names them "on the Beta's waiting
   list already" and gives nothing), take them off the waiting list and
   give the month again:

   ```sh
   flask alpha-to-waiting-list --undo --apply --ids 101,102
   flask alpha-free-month --start 2026-12-22 --ids 101,102 --apply
   ```

   `--undo` leaves an account that accepted an invitation since. Until the
   waiting-list command has run, nobody is moved to the waiting list by
   anything else, so the testers are safe between the deploy and step 1.

What it changes for accounts that exist: an alpha tester (plan "alpha"
on an account someone signed in to) keeps the alpha plan's access until
step 4 moves it. An
"alpha" account that came in by its invitation while the rules were off
moves to "free" at its next request and gets its invitation's start
dialog. An
account on the waiting list keeps waiting; Activate gives it the free
period. An account prepared ahead that nobody signed in to leaves "alpha"
at its owner's first sign-in (A.180). An approved account on "free" with
no letter, no subscription and no free run used gets the start dialog at
its next request.

After step 4: an alpha tester given the month has everything until its
end, and nothing shows a way to pay (Account says "Subscriptions are not
open yet."). An account on the alpha accounts' waiting list signs in,
reads, writes, exports and deletes its own writing; it gets no AI
replies, Voice mode, profile updates, digests or Glean, and no
background job that costs money. Account and every refused AI call say:
"Loore is now in its Beta, and your account is on the waiting list. Your
writing is saved: you can read it, export it or delete it. AI replies
are paused until you are invited." It is never offered the free period
of a person without a letter, it cannot subscribe, and it is shown no
announcement of What's new. To let one in, make an invitation for its X
handle in Cohorts: accepting it gives the invitation's free period (the
cohort's days), exactly as to a person invited from outside; before its
Start, the letter and the first reflection, as for everyone invited. An
account on the waiting list without an X account cannot be invited yet.
An alpha account that comes in later (unblocked, restored from a
deletion) joins the waiting list once the command has been run, else it
gets the month.

Who sees the Beta's announcement in What's new (it is dated the opening
day): accounts made on or before that day that were not moved to the
waiting list and did not come in by an invitation, the alpha testers
given the month among them (also one that accepted an invitation). An
account made on the opening day itself without an invitation sees it
too. An account that comes in by an invitation is shown nothing dated on
or before the UTC day it accepted it, so one invited on the opening day
does not see it. An account moved to the waiting list sees nothing while
it waits, and, however it is let in later (an invitation, a plan set by
hand), nothing dated on or before the day it was moved.

While payments are off, a period that ends keeps the account open (its
usage ceiling still counts from its start), and the person is told that
subscriptions are not open yet. The same holds for an alpha tester's
month that ends while payments are off.

### 2. The day payments open

1. In the server's environment: the live secret key, the webhook's signing
   secret and `PAYMENTS_ENABLED=true`. `FREE_PERIODS_ENABLED` may stay or
   be removed.
2. Restart the web and worker services.
3. Check:
   - the start log has no `payments stay off in production` line;
   - `GET /api/pricing` answers `"payments_open": true`;
   - after the first signed-in request, the web app's log has
     `Payments are on: N free periods started while no payment could be
     taken run until at least <time>` when there were such periods, and
     `Payments are on: N alpha testers' months given while no payment
     could be taken run until at least <time>` when there were such
     months. Each web process settles them once, at its first signed-in
     request; the first one does the work.
4. The alpha testers' month was given at the Beta's start (step 4
   there). If it was not, `flask alpha-free-month --start YYYY-MM-DD
   --ids ...` works the same now. It never gives the month to an account
   that came in under the Beta's rules.

What the switch does to periods that started while payments were off:
one that already ended, or that would end within 3 days, runs until 3
days after the switch (`SWITCH_GRACE_DAYS`), with the ordinary "ends
soon" notice; then the ordinary end, with Subscribe. One that runs longer
keeps its own end. Nothing is charged, no card trial starts and no second
free period is offered. No email is sent: the notice in the app is how
people are told. An alpha tester's month given while payments were off
follows the same rule: one that ended, or ends within 3 days, runs until
3 days after the switch (the web's "Your free month ends on …" notice
shows then), then the discounted price, or lapsed (reading, writing and
export) without a subscription.

### Turning back

- Payments off again (`PAYMENTS_ENABLED` removed, `FREE_PERIODS_ENABLED`
  on): the Beta's rules stay; ended periods are kept open again; Checkout
  answers 404. A later switch on settles the periods started meanwhile.
- Both off: the alpha's rules, as before the Beta. Accounts the gate let
  in without a running or kept-open period and without a payment wait for
  approval again (`approval.waiting_again`). Accounts on the alpha
  accounts' waiting list are on "free": with both off they have what a
  "free" account had in the alpha (AI replies, no Voice mode or profile
  updates). `flask alpha-to-waiting-list --undo --apply` puts them back
  on "alpha" (it works with both off).
