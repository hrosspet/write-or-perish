"""
Celery application initialization for Write or Perish.
Handles background tasks for long-running operations like transcription, LLM calls, and exports.
"""
from celery import Celery, schedules
from backend import create_app
from backend.celery_queues import split_queues_enabled, task_routes

# Create Flask app for Celery context
flask_app = create_app()

# Initialize Celery
celery = Celery(
    'write_or_perish',
    broker=flask_app.config.get('CELERY_BROKER_URL', 'redis://localhost:6379/0'),
    backend=flask_app.config.get('CELERY_RESULT_BACKEND', 'redis://localhost:6379/0')
)

TASK_TIME_LIMIT = 3600  # 1 hour hard limit
TASK_SOFT_TIME_LIMIT = 3300  # 55 minute soft limit
# How long Redis waits for a delivered message's ack before it delivers the
# message again. An acks_late task (the profile window advance, a chat
# import) is acked only when it ends, and a reserved message is unacked
# while it waits for a free worker process; with Redis's default of one
# hour, a task that ran to the hard limit was delivered a second time while
# it was still running or being killed. HEURISTIC: three hard limits: a
# reserved message may wait up to one hard limit for a free process, then
# run for one, and the third covers timers that fire late when the server
# is short of memory (the hard limit has fired many minutes late). The cost:
# a message whose worker died without acking it (the whole worker killed,
# not one process) comes back only after this time. Also above every
# countdown the code schedules (the longest fixed one is 30 minutes; the
# nightly bookmark sync staggers 30 s per account, which passes three
# hours at 360 accounts in one local hour).
BROKER_VISIBILITY_TIMEOUT = 3 * TASK_TIME_LIMIT

# Celery configuration
celery.conf.update(
    task_serializer='json',
    accept_content=['json'],
    result_serializer='json',
    timezone='UTC',
    enable_utc=True,
    task_track_started=True,
    task_time_limit=TASK_TIME_LIMIT,
    task_soft_time_limit=TASK_SOFT_TIME_LIMIT,
    broker_transport_options={'visibility_timeout': BROKER_VISIBILITY_TIMEOUT},
    worker_prefetch_multiplier=1,  # Process one task at a time
    worker_max_tasks_per_child=50,  # Restart worker after 50 tasks (prevent memory leaks)
    result_expires=86400,  # Keep results for 24 hours
    beat_schedule={
        'check-profile-updates': {
            'task': 'backend.tasks.exports.check_pending_profile_updates',
            'schedule': 3600.0,  # every hour
        },
        # Submits each due user's recent context as a provider batch
        # (#380, ~50% cheaper); the collector below saves the results.
        'check-recent-context-updates': {
            'task': 'backend.tasks.recent_context.check_pending_recent_context_updates',
            'schedule': 600.0,  # every 10 minutes
        },
        # Until a user's batch is collected, prompts read their previous
        # summary, so collect promptly. No-op when nothing is pending.
        'collect-recent-context-batches': {
            'task': 'backend.tasks.recent_context.collect_recent_context_batches',
            'schedule': 60.0,  # batches typically finish in 1-5 min
        },
        # Emails the owner when the server disk is nearly full. No-op
        # unless DISK_ALERT_ENABLED (backend/utils/disk_alert.py).
        'check-disk-usage': {
            'task': 'backend.tasks.disk_monitor.check_disk_usage',
            'schedule': 3600.0,  # every hour
        },
        # The server's locked Python packages and the web app's locked
        # packages looked up in the OSV advisory database
        # (backend/utils/dependency_check.py): an email
        # to the admin when the findings change, and once a week while
        # any remain; the results never go to GitHub. Production only;
        # DEPENDENCY_CHECK_ENABLED=false turns it off. A fixed time
        # (#614); 04:13 UTC is away from the other fixed times and the
        # :00, :07, :22, :37 and :43 hourly jobs.
        'check-dependency-advisories': {
            'task': 'backend.tasks.dependency_check.check_dependencies',
            'schedule': schedules.crontab(hour=4, minute=13),  # daily, 04:13 UTC
        },
        # A daily job gets a fixed time, never an interval: deploy.sh
        # deletes beat's schedule file, so an interval's countdown starts
        # over on every deploy and the job only runs after 24 h without
        # one (#614). Beat runs in UTC (timezone/enable_utc above).
        # 03:17 UTC: away from the :00 hourly jobs and the 05:00 sweep.
        'cleanup-deleted-nodes': {
            'task': 'backend.tasks.node_cleanup.cleanup_deleted_nodes',
            'schedule': schedules.crontab(hour=3, minute=17),  # daily, 03:17 UTC
        },
        # Recordings that never received audio, a week old (bounded per
        # run; tasks/recording_cleanup). 03:37 UTC: after the node
        # cleanup, away from the :00 hourly jobs.
        'remove-abandoned-empty-recordings': {
            'task': 'backend.tasks.recording_cleanup.remove_abandoned_empty_recordings',
            'schedule': schedules.crontab(hour=3, minute=37),  # daily, 03:37 UTC
        },
        # A stopped recording whose finalize task was lost with its worker is
        # finished by another run (utils/recording_finish). One query when
        # nothing is lost.
        'finish-lost-recordings': {
            'task': 'backend.tasks.streaming_transcription.finish_lost_recordings',
            'schedule': 60.0,  # every minute
        },
        # Backstop for the {ca_tweets} batch poll: a hard worker kill loses
        # the scheduled retry; this re-dispatches nodes whose poll
        # heartbeat stopped (see llm_completion.resume_stuck_feed_batches).
        'resume-stuck-feed-batches': {
            'task': 'backend.tasks.llm_completion.resume_stuck_feed_batches',
            'schedule': 600.0,  # every 10 minutes
        },
        # Keep the cached Community Archive export current for reads (the
        # archive exports nightly ~07:00 UTC). One manifest GET per run;
        # the ~900 MB download only when the export changed, and only
        # where a snapshot already exists.
        'refresh-community-archive-snapshot': {
            'task': 'backend.tasks.imports.refresh_community_archive_snapshot',
            'schedule': 1800.0,  # every 30 minutes
        },
        # Semantic-search embedding sweep (issue #155).
        'sweep-embeddings': {
            'task': 'backend.tasks.embeddings.sweep_embeddings',
            'schedule': 300.0,  # every 5 min — new content searchable fast
        },
        # Profile batch pipeline (issue #173). No-ops unless a user is
        # selected via PROFILE_USE_BATCH / PROFILE_BATCH_USER_IDS.
        'seed-profile-batches': {
            'task': 'backend.tasks.profile_batch.seed_profile_batches',
            'schedule': 3600.0,  # hourly, alongside the sync check
        },
        'poll-profile-batches': {
            'task': 'backend.tasks.profile_batch.poll_profile_batches',
            'schedule': 60.0,  # ~1 min — batches typically finish in 1-5 min
        },
        # No-op unless ANTHROPIC_SPEND_LIMIT_USD is set (issue #85).
        'check-api-spend': {
            'task': 'backend.tasks.spend_monitor.check_api_spend',
            'schedule': 3600.0,  # hourly
        },
        # The spend cap's carry into the new month (#594): caps the users
        # whose carry alone reaches their limit. A fixed minute, not an
        # interval (which starts over on every deploy), so a new month's
        # caps are set by 00:07 UTC on the 1st. Touches only users not yet
        # rolled this month.
        'roll-spend-carry': {
            'task': 'backend.tasks.spend_monitor.roll_carries',
            'schedule': schedules.crontab(minute=7),  # hourly, at :07 UTC
        },
        # The day's count of trials started by accounts not prepared in
        # advance, with an email to the admin above
        # OUTSIDE_TRIALS_EMAIL_PER_DAY (utils/trial_alerts). A fixed minute,
        # so a deploy does not put the check off. Nothing while payments
        # are off.
        'check-trials-started': {
            'task': 'backend.tasks.spend_monitor.check_trials',
            'schedule': schedules.crontab(minute=22),  # hourly, at :22 UTC
        },
        # A subscription whose stored period has ended, or whose renewal
        # payment failed, is read again from Stripe and settled as its
        # event would be (utils/period_reread): a renewal whose event is
        # late still starts the next period, and a late payment whose
        # events were lost still gives access again. A fixed minute, so a
        # deploy does not put the run off. Nothing while payments are off.
        'reread-ended-periods': {
            'task': 'backend.tasks.spend_monitor.reread_periods',
            'schedule': schedules.crontab(minute=37),  # hourly, at :37 UTC
        },
        # Poll drafts ride the Batch API (#207); no-op when none pending.
        'collect-poll-draft-batches': {
            'task': 'backend.tasks.poll_draft.collect_poll_draft_batches',
            'schedule': 60.0,  # batches typically finish in 1-5 min
        },
        # Nightly X bookmark refresh (#208): an HOURLY gate that dispatches
        # each account when its user's local clock hits ~3am (User.timezone)
        # — users sync in their own night, wherever they are. A 20h min-gap
        # guard stops double-syncs when beat restarts shift the phase.
        # No-op until X_CLIENT_ID is configured.
        'sync-twitter-bookmarks-nightly-gate': {
            'task': 'backend.tasks.external_sync.sync_all_twitter_bookmarks',
            'schedule': 3600.0,  # hourly; the task itself gates on local 3am
        },
        # Nightly external-references digest rebuild: an HOURLY gate that
        # dispatches a user at local ~4am (an hour after the bookmark sync
        # above) and only when their saved references changed since the
        # last rebuild. The digest is ONE LLM call over the whole corpus,
        # so it must never ride individual saves.
        'sweep-external-digests': {
            'task': 'backend.tasks.external_digest.sweep_external_digests',
            'schedule': 3600.0,  # hourly; the task itself gates on local 4am
        },
        # The sweep submits digests as a provider batch (~50% cheaper);
        # this collects finished batches. Nobody waits on a digest, so a
        # slow poll is fine. No-op when nothing is pending.
        'collect-external-digest-batches': {
            'task': 'backend.tasks.external_digest.collect_external_digest_batches',
            'schedule': 600.0,  # every 10 min
        },
        # Nightly publicness check for saved tweets nobody has vouched
        # for (#295 step 0): JSON-imported bookmarks, tweets clipped
        # without a visible lock, bookmarks synced before the sync asked
        # X about the author. An HOURLY gate like the two above — a
        # daily interval starts its countdown over on every deploy,
        # which deletes the beat schedule file (deploy.sh) — that runs
        # the sweep at 05:00 UTC, bounded per run (see the task's
        # constants). X's free oEmbed endpoint: no API credits, nothing
        # waits on it.
        'verify-public-source-nightly': {
            'task': 'backend.tasks.external_sync.verify_public_source_sweep',
            'schedule': 3600.0,  # hourly; the task itself gates on 05:00 UTC
        },
        # User data purge (#268): starts a purge when the user's 30-day
        # grace period ends (at once for an admin purge) and resumes one
        # whose runner died. One indexed query on a small table when
        # nothing is due.
        'process-user-data-purges': {
            'task': 'backend.tasks.user_purge.process_user_data_purges',
            'schedule': 60.0,  # every minute
        },
        # Pre-filled accounts nobody claimed within UNCLAIMED_ACCOUNT_DAYS
        # (#685): a dry run that only logs unless
        # UNCLAIMED_ACCOUNT_DELETION_ENABLED; on, it schedules at most a
        # few account deletions, which the purge beat above runs. A fixed
        # time (#614); 02:41 UTC is away from the :00 and :07 hourly jobs
        # and the 03:17 cleanup.
        'delete-unclaimed-accounts': {
            'task': 'backend.tasks.unclaimed_accounts.delete_unclaimed_accounts',
            'schedule': schedules.crontab(hour=2, minute=41),  # daily, 02:41 UTC
        },
        # Import stashes (an analyzed ChatGPT/Claude export, encrypted, or
        # a Twitter archive's tweets) that nobody confirmed within their
        # 24 h TTL. A directory listing when there is nothing to remove.
        'sweep-import-stashes': {
            'task': 'backend.tasks.chat_imports.sweep_import_stashes',
            'schedule': 3600.0,  # hourly
        },
        # A ChatGPT/Claude import whose worker was killed outright would
        # wait an hour for Redis to hand it out again (#546); this sends
        # it again once its lock stops getting heartbeats (3 min). A glob
        # over the import folders when nothing stalled.
        'resume-stalled-imports': {
            'task': 'backend.tasks.chat_imports.resume_stalled_imports',
            'schedule': 60.0,  # every minute
        },
        # A pre-fill bundle load (#698) whose run stopped without a trace
        # (a killed worker, a lost message) is sent again once its
        # heartbeat is 5 min old. Nothing while PREFILL_BUNDLES_ENABLED is
        # off; one indexed query when no load is under way.
        'resume-stalled-prefill-bundle-loads': {
            'task': 'backend.tasks.prefill_bundles.resume_stalled_bundle_loads',
            'schedule': 120.0,  # every 2 min
        },
        # Anthropic Message Batches Loore no longer needs (#693): most
        # are deleted right after their results are saved; this deletes
        # the rest (a crash or a failed delete, batches given up on).
        # A fixed minute, so a deploy does not restart its countdown.
        # One indexed query when nothing is left.
        'sweep-anthropic-batches': {
            'task': 'backend.tasks.anthropic_batch_deletion.sweep_anthropic_batches',
            'schedule': schedules.crontab(minute=43),  # hourly, at :43 UTC
        },
        # Invites (#439): an unused one expires after INVITE_EXPIRY_DAYS,
        # and the handle or address in it is deleted. One indexed query
        # when nothing is due.
        'expire-invites': {
            'task': 'backend.tasks.invites.expire_invites',
            'schedule': 3600.0,  # hourly
        },
        # The news collector (NEWS_GLEAN_V1, experimental): reads the
        # public feeds in backend/news_feeds.py and stores new articles
        # for the news glean. Returns at once while the switch is off.
        'fetch-news-feeds': {
            'task': 'backend.tasks.news.fetch_news_feeds',
            'schedule': 1800.0,  # every 30 minutes
        },
        # The Sentinel monitor's digest (NEWS_GLEAN_V1, the World risks
        # glean): twice a day; nothing without a stored sign-in.
        'fetch-sentinel-digest': {
            'task': 'backend.tasks.news.fetch_sentinel_digest',
            'schedule': schedules.crontab(hour='7,19', minute=23),
        },
        # First letters' letter screen (COHORT_V1): collects the letter
        # drafts' batches and moves their steps on. Returns at once while
        # the flag is off; one query when no draft is at work.
        'poll-letter-drafts': {
            'task': 'backend.tasks.letter_drafts.poll_letter_drafts',
            'schedule': 60.0,  # every minute
        },
        # Introductions (INTRODUCTIONS_V1): a person gets one request at a
        # time. The next one's turn, when the one before ended without an
        # answer; an answer hands it over at once. Returns at once while
        # the switch is off; one query when nobody waits.
        'hand-over-next-introduction-requests': {
            'task': 'backend.tasks.introductions.next_requests',
            'schedule': 600.0,  # every 10 minutes
        },
        # Intentions runs (A.167: the admin's Infer intentions and the
        # letter screen's step 5): collects their window batches, sends
        # the merge, collects it and saves the list. Not behind COHORT_V1;
        # one indexed query when no run is under way.
        'poll-intentions-runs': {
            'task': 'backend.tasks.intentions_windows.poll_intentions_runs',
            'schedule': 60.0,  # every minute
        },
        # Errands (A.240): sends one again that has something to do and no
        # worker at it (killed by a deploy, or no free place). Returns at
        # once while ERRANDS_V1 is off; one indexed query otherwise.
        'poll-errands': {
            'task': 'backend.tasks.errands.poll_errands',
            'schedule': 60.0,  # every minute
        },
    },
)

# A pool process whose memory reached this after a task (a heavy job's
# peak) is replaced once the task ends, so that memory goes back to the
# server instead of staying with an idle process (#613). In KiB (Celery
# reads the process's peak resident memory); a pool process at rest uses
# about half of it. HEURISTIC: about 400 MB.
WORKER_MAX_MEMORY_PER_CHILD_KIB = 400 * 1024
celery.conf.worker_max_memory_per_child = WORKER_MAX_MEMORY_PER_CHILD_KIB

# Queue split (#379, backend/celery_queues.py): off unless
# CELERY_SPLIT_QUEUES is set. Off, no routes are set and every task goes
# to the default queue, as before; on, each task goes to the interactive
# or the background queue.
if split_queues_enabled():
    celery.conf.task_routes = task_routes(True)

# Keep third-party HTTP/SDK loggers off DEBUG so request bodies (which can
# contain user content, e.g. profile prompts) never get logged — even when the
# worker runs at --loglevel=debug (staging). These set their own level, so it
# holds regardless of the root level Celery configures.
import logging  # noqa: E402
for _noisy_logger in ("anthropic", "openai", "httpx", "httpcore"):
    logging.getLogger(_noisy_logger).setLevel(logging.WARNING)

# When a worker reaches its unit's memory limit, the kernel kills a pool
# process, not the main process (#613, backend/utils/worker_oom.py).
# (`from celery import signals`: test files that put a stand-in for the
# celery package in sys.modules still import this module.)
from celery import signals as celery_signals  # noqa: E402
from backend.utils import worker_oom  # noqa: E402
celery_signals.worker_process_init.connect(
    worker_oom.on_pool_process_start, weak=False)


def _load_provider_clients(**_):
    """The providers' libraries load most of their modules at the first
    call (OpenAI's take 0.4 s), and each new pool process would make a
    person in a live call wait for that. Loaded once, before the processes
    are forked, where there are calls (LIVE_CALL_V1): it takes 22 MB."""
    if not flask_app.config.get("LIVE_CALL_V1"):
        return
    import anthropic.resources  # noqa: F401
    import openai.resources  # noqa: F401


celery_signals.worker_init.connect(_load_provider_clients, weak=False)

# Import tasks to register them with Celery
# This must be done after celery app is created
from backend.tasks import transcription  # noqa: F401
from backend.tasks import llm_completion  # noqa: F401
from backend.tasks import tts  # noqa: F401
from backend.tasks import speech_history  # noqa: F401
from backend.tasks import exports  # noqa: F401
from backend.tasks import streaming_transcription  # noqa: F401
from backend.tasks import voice_todo_merge  # noqa: F401
from backend.tasks import recent_context  # noqa: F401
from backend.tasks import node_cleanup  # noqa: F401
from backend.tasks import profile_batch  # noqa: F401
from backend.tasks import profile_windows  # noqa: F401
from backend.tasks import spend_monitor  # noqa: F401
from backend.tasks import disk_monitor  # noqa: F401
from backend.tasks import embeddings  # noqa: F401
from backend.tasks import poll_draft  # noqa: F401
from backend.tasks import external_sync  # noqa: F401
from backend.tasks import external_digest  # noqa: F401
from backend.tasks import imports  # noqa: F401
from backend.tasks import chat_imports  # noqa: F401
from backend.tasks import intentions  # noqa: F401
from backend.tasks import user_purge  # noqa: F401
from backend.tasks import recording_cleanup  # noqa: F401
from backend.tasks import call_recording  # noqa: F401
from backend.tasks import prefill_bundles  # noqa: F401
from backend.tasks import unclaimed_accounts  # noqa: F401
from backend.tasks import anthropic_batch_deletion  # noqa: F401
from backend.tasks import invites  # noqa: F401
from backend.tasks import news  # noqa: F401
from backend.tasks import dependency_check  # noqa: F401
from backend.tasks import cohort_notices  # noqa: F401
from backend.tasks import letter_drafts  # noqa: F401
from backend.tasks import first_reflection  # noqa: F401
from backend.tasks import introductions  # noqa: F401
from backend.tasks import intentions_windows  # noqa: F401
from backend.tasks import share_suggestions  # noqa: F401
from backend.tasks import feedback_notices  # noqa: F401
from backend.tasks import prefill_offer  # noqa: F401
from backend.tasks import year  # noqa: F401
from backend.tasks import own_home  # noqa: F401
from backend.tasks import fix_requests  # noqa: F401
from backend.tasks import errands  # noqa: F401
