# Pre-fill bundles: from the lab to production (#698)

The lab holds accounts pre-filled from the Community Archive: each member's public tweets and the profile (and intentions, where built) a model drafted from them. A **bundle** is that material for one member, written by the lab into private object storage and loaded into an account on production without running any model.

- **Lab:** `backend/scripts/prefill_bundles.py export` writes one bundle per account, keyed by the account's X id, plus a manifest (no content).
- **Production, admin:** Admin → Users → "Make ready from prepared material" (handle or X id) fills the account with that X id, or opens one under the bundle's handle, so the person's X sign-in finds it. It lets nobody in: Activate the account as for any other.
- **Production, automatic:** a signed-in person whose X id an X sign-in proved answers Yes to "Your public tweets are in the Community Archive" (until A.202: "Start from your tweets"). Since A.202 the question is asked only when Loore already knows what exists for the X id (see "Before the question" below). The request only records the Yes; a background task loads the bundle, the person sees "Preparing your starting point…" (web and iPhone), then their profile, and the account is let in. With no bundle but the person's tweets in the Community Archive, the Yes fetches the tweets instead (below).

A bundle is only ever loaded into the account whose X id is the bundle's. A "no" to the tweet seed and AI usage None are always refused. The admin's load also refuses an account someone signed in to or one with writing of its own, unless the admin ticks "Load anyway". A "no" given while a load runs stops it; what was loaded stays (linked), and a later Yes continues where it stopped.

Nothing in a bundle is trusted beyond what a pre-fill makes. Entries must be public posts Loore fetched, by the bundle's account, with no model fields (an allow-list; other fields are dropped). They are stored private, with AI usage at most "chat", and encrypted with production's key. The same holds for the profile, recent contexts and intentions. Todos, other artifact kinds and versions a person saved are refused.

Code: `backend/utils/bundle_storage.py` (storage), `backend/utils/prefill_bundles.py` (layout, manifest, exclusions), `backend/utils/prefill_bundle_load.py` (the load), `backend/tasks/prefill_bundles.py` (its runs), `backend/routes/prefill_bundles.py` (admin).

## Before the question, and without an invitation (A.202)

Peter, 2026-12-14: "do we have the pipeline ready when an uninvited person signs up via X, they opt in into the pre-fill, and they are in CA? In that case we'd like their account to be prefilled with their tweets, profile, and intentions if we have them"; "opting in to prefill shouldn't let the users in until the prefill is done"; "prefilled bundle implies profile (and possibly intentions?) - but we should be able to prefill just their tweets from CA daily parquet even if we don't have a profile for them". Code: `backend/utils/prefill_offer.py`, `backend/tasks/prefill_offer.py`, the table `prefill_offer`.

**The check.** At an X sign-in, and at the next visit of an account that has none (`GET /api/dashboard`), while the person has not answered and the account allows AI, a background task (`check_prefill_material`) finds out what exists for the X id the sign-in proved:

1. a bundle: one manifest read and one exclusion read in the bundle storage (needs `PREFILL_BUNDLES_ENABLED` and `PREFILL_BUNDLE_LOCATION`). The manifest's counts say whether it holds a profile and intentions;
2. else the Community Archive: the cached daily export (`COMMUNITY_ARCHIVE_SNAPSHOT_DIR`, or the default folder beside the stored audio; the export Glean's beat keeps current): one row of `profiles.parquet` by the X id, then, only for a member, one row of `tweets.parquet` (a scan of its account column that stops at the first match). No network. When the export does not hold the account and `COMMUNITY_ARCHIVE_API_KEY` is set: one API v1 request for one tweet of the account (`/accounts/<id>/tweets?limit=1`), within 10 seconds, retries included;
3. else nothing.

It keeps whether material exists (a status, the source, two flags, a code, times), no tweet text, and calls no model. An X id on the exclusion list is offered nothing, and the archive is not asked about it. When a bundle is found, the archive is asked too, in the same way (`archive_source`: "export", "api", "none", or empty when it could not be asked), for the tweets alone below. A check that fails, or that a lost task never answered, runs again at a visit an hour later; after a Yes too. A Yes after a check found nothing sends a new check at most once a day; meanwhile the person is told at once that nothing was found.

**The question** ("Your public tweets are in the Community Archive", the who-am-I's `prefill_offer`) is asked only when the check found a bundle or the tweets, the person has not answered and the account allows AI. A bundle the load would refuse for the account's own writing is asked about as the tweets alone when the archive holds them, and not at all when it does not (below). Where: in the flow of a person without an invitation, on the first question's page, after Start and before the question (it waits up to 20 seconds on "Looking for your public tweets…" when the check has not answered yet; after that it counts as nothing found); on the waiting list, the subscribe page and Welcome, as the old card was; the Account page's select ("Fill your account from your tweets") works whatever the check found.

**The Yes.** A bundle loads as above. Tweets without a bundle are fetched by the existing Community Archive pre-fill (`tasks/imports._prefill_export_then_newer`: the account's tweets from the daily export, then the newer ones through API v1, newest first, until a page of known tweets; the export alone without the key), stored private with AI usage "chat" and the archive's provenance. It queues the existing Batch profile seed, which drafts the profile when the tweets reach its first threshold (5,000 stored units). No intentions are drafted for tweets alone. The fetch lets nobody in (the approval rules stay as they are), and a person's own fetch or load does not mark their account as prepared in advance: the day's limit also holds for a person whose prepared material loads. A no, AI usage None, and an account deactivated, deleted or held as spam stop it before it reads anything. A Yes that brought nothing in says why: the account's own writing (a bundle refused, and the tweets alone could not come either) or nothing found.

**The tweets alone instead of a refused bundle (A.208).** Peter, 2026-12-15: "when a bundle is refused for own writing, fetch the tweets alone. It gives the person what they said yes to". When the only thing that refuses a bundle is the account's own writing (`own_writing_reason`: writing no pre-fill brought in, a profile version the person wrote, or tweets with no provenance), the person is the tweets-alone case:

- The question is the tweets alone's (`kind` "tweets"), asked only when the check found the archive holding them (`archive_source` "export" or "api"). It carries `has_profile`: an account with a profile already reads "Loore can start from them. Your tweets come into your account as private entries that no other user can read. Loore takes them into account when it next updates your profile. Should Loore fill your account with them?" instead of "…, and Loore drafts your profile from them. …".
- The Yes fetches the tweets as above (the export, then the newer ones through the API), private, AI usage "chat", provenance `prefill_ca`. The bundle's drafted profile and intentions are not loaded, no bundle load or merge runs, and the fetch calls no model. The person's profile is then rebuilt by the normal import hand-off, as after an upload of their own X archive (`import_data._profile_after_import`), which reads all their writing, the tweets included:
  - on a plan that gets profile updates, `revert_profile_for_import` runs at once: the profile versions whose cutoff is at or after the oldest fetched tweet are set aside, and the current profile becomes a "revert" copy of the last version before it; when no version is that old (tweets older than the whole profile, or a profile with no cutoff, such as one written by hand), a rebuild from scratch is flagged. The rebuild runs on the Batch path (every pre-fill pins the account to it): one seed after the 30-minute quiet period, and the pre-fill's own seed at once;
  - a profile the person edited is handled as for any import: until the rebuild, replies and the Profile page read the revert copy; the edit is kept and waits as the version the rebuild merges back in through the model (#183);
  - an account without a profile: the Batch seed drafts one when the writing reaches its first threshold.
- Tweets the account already holds, from an earlier pre-fill or from the person's own X archive upload, are matched on the tweet id (`twitter:<id>`; a deleted one too, until it is purged 30 days after its deletion) and not stored again. They also keep their AI usage and provenance: no pre-fill applies its settings to tweets it matched (before, a pre-fill set an uploaded tweet marked None to Chat).
- A Yes given while the check still runs (the Account page) starts the bundle path as before; its refusal is not shown while the check may still send the tweets, and the check's answer sends them.
- The wait, its 5 minutes and the sentences are case (ii)'s. "Your profile is being drafted from your tweets. It will be ready later today." is shown only to an account with no profile yet.
- The fetch lets nobody in.
- The exclusion list is read again when the fetch runs, as a bundle load reads it after the Yes: an X id put on it since the check is not fetched (the fetch stops as "excluded"; if the list cannot be read, the fetch fails). This also holds for the tweets without a bundle.
- Known limit: a tweet the person deleted more than 30 days ago is purged with its id, so a later fetch stores it again (as every pre-fill does).

The sentence "Your account already holds your own writing, so Loore did not fill it from the Community Archive. To bring in your tweets, upload your X archive on the Import page." stays for a Yes on an account whose own writing refuses the bundle when the archive does not hold the tweets (`archive_source` "none"), or when it cannot be asked here (no cached export and no API key). A bundle checked before A.208 (no `archive_source`) gets the fetch at a Yes when the archive can be asked; if it then finds no tweets, the person reads "Loore did not find your tweets in the Community Archive." Every other refusal (a no, AI usage None, deleted, deactivated or held accounts, the exclusion list, the day's limits) is unchanged.

**The wait.** In the flow the person stays on "Preparing your starting point…" until the material is in: for a bundle, its entries, profile, intentions and the final merge (whose own 3-minute wait is unchanged); for tweets, until they are stored. Then the first question follows, so its thread pins the loaded profile and intentions. A wait longer than 5 minutes (also a Yes waiting for a check that has not answered) ends with "Your starting point is still being prepared. It will appear when it is ready." and the load continues. For tweets alone: "Your profile is being drafted from your tweets. It will be ready later today." (Peter: "yes, this").

**The first question's thread** no longer counts as the account's own writing for the load's own-writing rule: Loore asked for it (`signup_reflection.thread_node_ids`). Writing anywhere else still refuses a bundle.

**An empty account.** An account let in with no entries at all (nothing written, nothing imported, nothing being brought in, nothing to ask first) is told once, on Home (web, iPhone and Android), in a dialog (A.219): "Your Loore is new and empty." as its title, "You can bring what you have already written: an export of your ChatGPT or Claude conversations, your X archive, or notes as Markdown, Word or PDF." as its text, with "Import" and "Not now".

**A prepared account without a letter (A.210).** Peter, 2026-12-15: an invited person is neither told nor asked ("she was already told in the invitation letter. And shouldn't be asked either."); a person whose account Loore prepared without a letter is told once, on Home (web, iPhone and Android): "Loore started your account from your public tweets and drafted a profile and a list of intentions from them, so that you begin with your own words. No other user can read them. If you do not want them, "Delete all my content" on the Account page removes them." (without intentions: "…and drafted a profile from them, …"; before a profile exists: "Loore started your account from your public tweets, so that you begin …"), with a link "Account" and "Got it". The who-am-I's `prepared_account_notice` (`utils/prefill_offer.prepared_notice`) says so, with whether a profile and intentions are there, while: the account has `prefilled_handle` (an admin's pre-fill, a bundle load or `load_user.py` set it; a person's own Yes does not); its owner first signed in to it after A.209 shipped, while nobody had (`prepared_claimed_at`, set by every sign-in finisher in `prepared_accounts.leave_alpha_at_sign_in`; an account used before is never marked, so on the deploy day nobody is told); it holds no writing of the person's own (`own_writing_reason`, the first question's thread left out); its owner has not answered the tweets question; it is let in as for the empty-account notice (approved, with access, the free period not waiting to start; not deleted, deactivated or held); it holds a pre-filled tweet that is not deleted (so never together with the empty-account notice); Home has not shown it (`prepared_notice_seen_at`, set by `POST /api/dashboard/prepared-notice`); and no letter told the person (`had_letter`): no invitation bound to the account (in any state), and none for its X account (its X id, else its handle) that is still open, that the person declined, or that was opened before the founder closed it. An invitation the founder closed before anyone opened its link told nobody, so that person is told. "Delete all my content" hides at once all the account's content, not only what the pre-fill brought: the pre-filled tweets, the profile, recent contexts and intentions, and everything the person wrote or imported, their drafts, shares and saved references; it ends the X bookmark connection; the rows are deleted after 30 days. The account, its settings and its answers stay, and the purge clears `prefilled_handle`.

## Layout

Under the storage location (`gs://<BUCKET>[/<PREFIX>]`, or a directory for local development):

```
bundles/<x_id>/bundle.jsonl.gz   dump_user.py's file (format 2), as gzip parts
bundles/<x_id>/manifest.json     formats, X id, handle, counts, dates, sha256, size, part index
handles/<handle>.json            {"x_id"}: lets the admin type a handle
excluded/<x_id>.json             {"x_id", "reason", "excluded_at"}
```

The bundle is a series of gzip members: the header line alone, then 500 entries per member. `gzip -d` reads it as one file. A load reads one member at a time by its byte range and never downloads the whole object. The manifest lists each member's offset, length, line count and sha256. Before writing anything, a load checks every part and the whole object against the manifest. It checks each part again when it reads it, and refuses a format it does not know. A part is split into entries on newlines only (an entry may hold characters such as U+2028 unescaped), and must hold as many entries as its line count. The manifest is written after the bundle; a bundle without a manifest is never read.

**Posts fetched through the X API (#689).** Their content never trains, and neither do documents written from them. The export's header and manifest say whether a bundle holds such input (`x_api_input`): an entry fetched through the X API, or the lab's own record of an X API pre-fill whose posts were deleted there. The same check that runs before a load writes anything also reads every entry for X API provenance. When either says yes, the load writes the account's X API record first, in the same commit as the profile, so the profile, contexts and intentions read as Chat at most however the load ends. A bundle exported before the header carried the flag is read by that entry check alone. An account whose bundle predates the flag and that holds X API input on the lab gets a new fingerprint, so the next export writes its bundle again, with the flag.

## How the bucket's contents are protected

The bundles hold members' public tweets and the profiles drafted from them. They are **not** encrypted with production's key: each environment has its own key, and production encrypts every entry with its own key when it writes it. So access to the bucket is the protection:

- A **private** bucket with **uniform bucket-level access** (no per-object ACLs) and **public access prevention** enforced. No grant to `allUsers` or `allAuthenticatedUsers`, ever.
- **Soft delete off** on this bucket, so a removal (a deletion request) is final at once, not recoverable for days.
- **Object versioning off**, for the same reason.
- **The lab** writes: its service account gets `roles/storage.objectAdmin` **on this bucket only** (create, overwrite, delete). The lab never holds production credentials.
- **Production** reads: its service account gets `roles/storage.objectViewer` **on this bucket only** (read and list). Check that this account has no project-wide storage role (the default compute account has a broad project role; if production runs as it, the bucket grant does not limit it, and a dedicated account or narrower scopes do).
- **Staging** reads with a key of its own: a dedicated service account with `roles/storage.objectViewer` **on this bucket only** and no other role, its key in staging's env file as `PREFILL_BUNDLE_KEY_B64` (see below). With the key set, staging reads the bucket without the machine's credentials.
- The VMs' access scopes must allow it: storage read-write on the lab, at least storage read-only on production. Scopes change only while a VM is stopped.
- Google encrypts the objects at rest by default; nothing else reads them.

## One-time setup

Placeholders: `<PROJECT>`, `<BUCKET>`, `<REGION>` (the VMs' region), `<LAB_SA>` and `<PROD_SA>` (the service account emails the lab VM and the production VM run as).

```bash
gcloud storage buckets create gs://<BUCKET> --project=<PROJECT> --location=<REGION> \
  --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update gs://<BUCKET> --clear-soft-delete
gcloud storage buckets add-iam-policy-binding gs://<BUCKET> \
  --member=serviceAccount:<LAB_SA> --role=roles/storage.objectAdmin
gcloud storage buckets add-iam-policy-binding gs://<BUCKET> \
  --member=serviceAccount:<PROD_SA> --role=roles/storage.objectViewer
```

**Remove the default project bindings.** A new bucket comes with bindings for the project's editors and viewers: `projectEditor` holds the legacy bucket-owner and object-owner roles, and `projectViewer` holds the legacy bucket-reader and object-reader roles. These give everyone with a broad project role access to the bundles. Remove the editor and viewer members from those four legacy roles. Project owners may keep theirs, since they control the project anyway. The members are named by the project's number, so editing the policy file is the reliable way:

```bash
gcloud storage buckets get-iam-policy gs://<BUCKET> --format=json > bucket-policy.json
# Edit bucket-policy.json: delete every "projectEditor:…" and "projectViewer:…"
# member; drop a binding that is left with no members.
gcloud storage buckets set-iam-policy gs://<BUCKET> bucket-policy.json
# Check: no public access, uniform access on, soft delete off, and only the
# lab's grant, production's grant, staging's grant (once it is set up) and
# the project owners' legacy roles.
gcloud storage buckets describe gs://<BUCKET> \
  --format="yaml(public_access_prevention,uniform_bucket_level_access,soft_delete_policy)"
gcloud storage buckets get-iam-policy gs://<BUCKET>
```

**Environment variables** (no values in the repo; each server's env file):

| Variable | Lab | Production |
|---|---|---|
| `PREFILL_BUNDLE_LOCATION` | `gs://<BUCKET>` | `gs://<BUCKET>` |
| `PREFILL_BUNDLES_ENABLED` | not needed | `true` once the export is checked |
| `PREFILL_BUNDLE_KEY_B64` | not set | not set (the VM's service account) |

Both unset or off: nothing reads the storage and nothing loads. Switching `PREFILL_BUNDLES_ENABLED` off pauses loads under way; they continue when it is on again.

`PREFILL_BUNDLE_KEY_B64`, when set, is a service-account key that the web app, both Celery workers and `prefill_bundles.py` use for the bucket instead of the machine's default credentials. The value is the base64 of the key file on one line. A value that is not such a key makes every storage call fail with an error that names the setting (the admin's Check shows it); the value itself is never logged or shown.

**Staging** reads the bucket with a read-only key of its own. None of the steps below shows the key: it goes from `gcloud` into staging's env file without being printed, and the key file lives only in a private temporary folder. Placeholders: `<STAGING_SA_NAME>` and `<STAGING_SA>` (the new service account's name and email), `<VM>` (the staging VM, as `ssh` reaches it) and `<STAGING_DIR>` (staging's checkout on it).

The service account, with the read role on this bucket only:

```bash
gcloud iam service-accounts create <STAGING_SA_NAME> --project=<PROJECT> \
  --display-name="Staging: read pre-fill bundles"
gcloud storage buckets add-iam-policy-binding gs://<BUCKET> \
  --member=serviceAccount:<STAGING_SA> --role=roles/storage.objectViewer
# Must print nothing: the account has no role on the whole project.
gcloud projects get-iam-policy <PROJECT> --flatten="bindings[].members" \
  --filter="bindings.members:serviceAccount:<STAGING_SA>" --format="value(bindings.role)"
```

The key, straight into `.env.staging` (first setup and every replacement):

```bash
# Any line already there goes first (the example file has an empty one).
ssh <VM> "sed -i '/^PREFILL_BUNDLE_KEY_B64=/d' <STAGING_DIR>/.env.staging"
umask 077; KEYDIR=$(mktemp -d)
gcloud iam service-accounts keys create "$KEYDIR/key.json" --iam-account=<STAGING_SA>
{ echo; printf 'PREFILL_BUNDLE_KEY_B64='; base64 < "$KEYDIR/key.json" | tr -d '\n'; echo; } \
  | ssh <VM> 'cat >> <STAGING_DIR>/.env.staging && chmod 600 <STAGING_DIR>/.env.staging'
rm -rf "$KEYDIR"
```

The leading `echo` starts a new line, in case the file's last line has no newline at its end (the key would otherwise be glued onto that line). The line must be the only `PREFILL_BUNDLE_KEY_B64=` line in the file: a later one, even an empty `PREFILL_BUNDLE_KEY_B64=`, would win. Set `PREFILL_BUNDLE_LOCATION=gs://<BUCKET>` beside it (and `PREFILL_BUNDLES_ENABLED=true` to try loads), then deploy staging again: the Compose file passes all three to the backend and both workers.

Checks that print counts, never the key. On the VM, in `<STAGING_DIR>`:

```bash
grep -c '^PREFILL_BUNDLE_KEY_B64=' .env.staging          # 1
grep '^PREFILL_BUNDLE_KEY_B64=' .env.staging | wc -c     # a few thousand; 24 means empty
for s in backend celery celery-background; do            # after the deploy: the same number three times
  docker compose -p wop-staging exec -T "$s" sh -c 'printenv PREFILL_BUNDLE_KEY_B64 | wc -c' < /dev/null
done
```

To replace the key: note the old key's id, run the key step above again (it removes the old line first), deploy staging, run the checks, then delete the old key:

```bash
gcloud iam service-accounts keys list --iam-account=<STAGING_SA> --managed-by=user
gcloud iam service-accounts keys delete <OLD_KEY_ID> --iam-account=<STAGING_SA>
```

Commands that print the key (avoid them on staging, and never paste their output): `cat` (or `less`, or `grep` without `-c`) of `.env.staging`; `docker compose ... --env-file .env.staging config`; `docker inspect` of a staging container; `printenv PREFILL_BUNDLE_KEY_B64` (or `env`) in a container without `| wc -c`. Never commit the key.

**Code on the lab:** check out the branch with this code and install the requirements (`google-cloud-storage` is new). Do not run `deploy.sh` there (it generates and pushes migrations). The export reads no new tables, but the models of the newer code read every column they map: when the lab's schema is older than the code, add the missing columns first (additively, as the lab's schema sync does; never `flask db migrate`). An `export --dry-run` stops at once with "column … does not exist" when one is missing.

**Production:** the deploy creates the two new tables (`prefill_bundle_load`, `prefill_bundle_node_map`) and installs the requirements. Then set the two variables in the env file and restart the web service and both Celery workers.

## The lab export

Run with the app's virtualenv and the lab's env file loaded, as its systemd units run the app, from the checkout's root. The export refuses to run where content is encrypted (any server but the lab).

**Before the export, every prepared account must carry its X id.** Bundles are keyed by the account's numeric X id (`User.twitter_id`), the identity an X sign-in proves. An account without one is skipped as `skipped_no_x_id`. Write the ids first, from the archive's own account records, never from a handle alone.

**Name the archive snapshot.** `--archive-snapshot` names the Community Archive export the accounts were imported from, as the import's log names it. It goes into every manifest. A real export refuses to run without it. It is never taken from the server's settings, which point at whatever snapshot the server used last.

```bash
python backend/scripts/prefill_bundles.py export --dry-run                                  # counts only, writes nothing
python backend/scripts/prefill_bundles.py export --archive-snapshot <EXPORT_ID> --limit 20  # a first batch; time it
python backend/scripts/prefill_bundles.py export --archive-snapshot <EXPORT_ID>             # the rest, in tmux
python backend/scripts/prefill_bundles.py status                                            # bundles and exclusions
python backend/scripts/prefill_bundles.py status --x-id <X_ID>                              # one manifest
```

**Expected counts:** about one bundle per account with a profile (roughly 2,000). Under the summary, one line per skip reason says what it means and what would change it. The reasons:
- `skipped_ai_none`: accounts set to no AI.
- `skipped_no_profile`.
- `skipped_unfinished_profile`: a window set without its final merge; production would finish it with a model call.
- `skipped_no_x_id`: no X id stored; see above.
- `skipped_signed_in`: the account shows a sign that a person used it, such as a sign-in or terms on record, an X sign-in, a setting or answer, or a draft or token. An address on the account is not such a sign; the lab's placeholder addresses in the reserved `.invalid` domain are no address at all.
- `skipped_admin`, `skipped_excluded`, `skipped_declined`.
- `skipped_other_material`: an entry that is not a fetched tweet, a todo list, an artifact other than intentions, or a version a person saved. A bundle holds a pre-fill's material only, and production refuses anything else.

Look at any reason you did not expect before the real run. The manifests' `counts.embeddings` say whether the lab's entries carry embeddings (the lab ran without the embedding sweep, so expect 0).

**How long:** the first full run took about 85 minutes for ~2,000 accounts and ~14.7 million entries (dump, gzip, upload). The `--limit 20` run gives the rate. Memory stays flat: one account at a time; its entry ids are read once (a few MB for the largest account), then its entries, embeddings and prompt pins in batches, written to a temporary file and uploaded in chunks. No query over an account's entries carries a LIMIT: with one, Postgres picked plans that read the whole node table for every account.

**A deletion during an export holds.** The export checks the exclusion list just before it writes an account and again after. If the X id was excluded meanwhile, it removes what it wrote. A `delete` run while an export is going is therefore never undone by that export.

**Resume:** run the same command again. An account whose manifest fingerprint matches the lab's metadata is skipped as unchanged; one changed on the lab since is exported again. `--force` exports everything again. `--only <handle|x_id>` does one account.

## The production check (metadata only)

From the app's directory on production, in `flask shell`, with the env loaded. It reads one small manifest; no content.

```python
from backend.utils import prefill_bundles as pb
s = pb.configured_storage()
print(pb.bundles_enabled(), type(s).__name__)
m = pb.read_manifest(s, "<X_ID>")
print({k: m.get(k) for k in ("x_id", "handle", "exported_at", "newest_entry_at", "counts")} if m else "no bundle")
```

Then "Check" in Admin → Users → "Make ready from prepared material" shows the same metadata and the account it would go into.

## Removal and the exclusion list

Deleting an account on production does not delete its bundle (the bundle is the lab's material). These commands remove a bundle and put its X id on the exclusion list, so no export writes it again and no load reads it. Run them on the lab, or anywhere with the lab's write access:

```bash
python backend/scripts/prefill_bundles.py delete --x-id <X_ID> --reason deletion_request
python backend/scripts/prefill_bundles.py delete --x-id <X_ID> --reason declined    # a "no" on production
python backend/scripts/prefill_bundles.py delete --x-id <X_ID> --reason protected   # the X account went protected
python backend/scripts/prefill_bundles.py unexclude --x-id <X_ID>                   # they opted in again; then export --only <X_ID>
```

Reasons: `deletion_request`, `declined`, `protected`, `owner_request`, `other`. With the lab stopped, the same with `gcloud`:

```bash
echo '{"x_id": "<X_ID>", "reason": "deletion_request"}' | gcloud storage cp - gs://<BUCKET>/excluded/<X_ID>.json
gcloud storage rm gs://<BUCKET>/bundles/<X_ID>/bundle.jsonl.gz gs://<BUCKET>/bundles/<X_ID>/manifest.json
gcloud storage rm gs://<BUCKET>/handles/<handle in lower case>.json
```

A deletion request also covers the lab's own copy (the lab account); remove it there as well.

**An unclaimed loaded account** falls under the deletion of pre-filled accounts nobody signed in to (#685): every load the admin starts sets `User.prefilled_handle` (a person's own load only into an account prepared in advance), and nothing a person's own action sets (sign-in, terms, X handle, the tweet-seed answer, settings, defaults, time zone). The entries' `updated_at` is when production stored them, so the 90 days count from the load, not from the lab's import. That job removes the account, not the bundle.

## After a load: the final merge again

Decision (Peter, 2026-11-13): when the bundle's final profile was written by another model than the account's merge model, production merges the loaded window versions again once, live, with the merge model a normal build would use for this account. For a new person that is Opus 5.5. The model that wrote the final is in each manifest (`final_generated_by`, and `intentions_generated_by` for the intentions).

- **What runs.** The final merge only. Nothing reads the tweets again, and no window is written again. The windows travel in the bundle, so the merge reads those.
- **No call is made** when the lab already merged the final with that model (the outreach accounts), for an account set to no AI, after a "no", when the person's current profile is a version they wrote, or when the account was merged this way before (a second Yes, a re-load). There is also no call while another load's merge for the account is under way: the merge is claimed under a lock on the account's row, and a claim counts until its last sign of life is 65 minutes old (past the worker's 1-hour task limit).
- **Deactivated, deleted or held accounts.** An account an admin deactivated, a deleted account, and an account whose deletion waits get no load and no merge. This is checked at the Yes, at every run of a load before it reads storage and before each part, by "Make ready" before it reads the manifest of an account it knows, and by the merge before its model call.
- **Accounts held as spam (#732).** With payments on, an account marked as spam that the admin did not approve by hand (#713) gets no load and no merge either. Its Yes is saved and kept as a check in the state `held`, which reads nothing. A load under way stops before its next part and keeps its place (`held`, error `held_as_spam`); its merge is skipped before the model call. "Make ready" refuses the account. Once the account is no longer held (the mark removed, or Activate by hand), the person's next visit (any app start or sign-in, `GET /api/dashboard`) sends the held check or load from where it was, and a final merge the hold skipped is made then. A load "Make ready" started and the hold stopped is not sent again by itself: run "Make ready" again; entries already there are skipped.
- **The person's Yes** asks for the merge. The admin's "Make ready" asks for it with its option, which is on by default.
- **The request** is a normal final merge's: the same output bound (32,000 tokens), and for an OpenAI merge model the configured reasoning effort (`PROFILE_MERGE_REASONING_EFFORT_OPENAI`). An account that chose an OpenAI chat model merges on that provider's model.
- **Cost:** one paid call, on the account's cost log, before the person has a trial or a subscription. Measured on window sets of the lab's size (about 2,000 tokens per window), with output about 3,900 tokens:
  - one window: about 4,000 tokens in, about $0.09;
  - three windows: about 8,000 tokens in, about $0.11;
  - ten windows: about 22,000 tokens in, about $0.17.
  - Worst case: a call that uses the whole output allowance costs about $0.70 on Opus 5.5, so three failed attempts cost about $2.
- **Waiting.** The person sees "Preparing your starting point…" until the merge is done, at most 3 minutes. After that they are let in with the loaded profile, and the merge continues in the background, 3 attempts at most. A final failure is logged once as an error, and the admin panel shows it.
- **A failed merge stays with the load.** An output that is cut off, refused or not a profile is not saved. Its cost row has the request type `prefill_merge`, which the profile build's backoff does not read, so the failure never delays or stops the account's ordinary profile updates. The person keeps the loaded profile.
- **The person's edit wins.** A merge that lands after the person saved a version of their own is not saved.

## After a load: how current the account is

A bundle is a snapshot: tweets up to its `newest_entry_at` (the lab's Community Archive export). After a load the account is consistent: its entries, the profile drafted from them (with its cutoff), intentions where built. The profile pipeline treats that profile as current and builds nothing on its own. Newer tweets arrive only by:

- the admin's "Pre-fill from CA" on the account: it adds tweets not yet there (entries are matched on the tweet id), and the next profile update folds them in. It reads the Community Archive, whose old interface retires on 2026-11-19 (#690 moves to the keyed one);
- the person's own archive upload (Import);
- a newer lab export of the account, loaded again with "Make ready" (entries already there are skipped; the newer profile versions are added on top).

Nothing tops a loaded account up automatically.

Entries that arrive without an embedding (the lab's carry none) are embedded later by the existing embedding sweep, as after any import, also on an account nobody claimed. The sweep does 100 entries every 5 minutes, so 10,000 entries take about 8 hours. That is paid, but cheap at the embedding model's price.

## Local development

`google-cloud-storage` is a new requirement: rebuild the backend and Celery images (`make dev-build`, or `docker compose build backend celery`). Locally, bundles can live in a directory: `PREFILL_BUNDLE_LOCATION=/app/data/prefill-bundles` and `PREFILL_BUNDLES_ENABLED=true` in the local `.env` (the compose file passes both to the backend and the workers). A bundle loads into the account with its X id, which on one database is the account it was exported from; to try a load, export on one database and load on another. `backend/tests/test_prefill_bundles.py` does exactly that with sqlite files.
