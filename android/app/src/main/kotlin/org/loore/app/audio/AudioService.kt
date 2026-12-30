package org.loore.app.audio

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.IBinder
import android.os.PowerManager
import android.os.SystemClock
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import org.loore.app.MainActivity
import org.loore.app.R
import org.loore.core.voice.LocalNotice

/**
 * What the conversation's notification shows (design §3.18: the Live
 * Activity's phases, texts and buttons). [since] counts the clock up from
 * an `elapsedRealtime` base while recording.
 */
data class VoiceNotice(
    val title: String,
    val text: String? = null,
    val since: Long? = null,
    val actions: List<VoiceAction> = emptyList(),
    /** The reply plays: a media notification on the media session (play/pause, ±10 s, position, rate). */
    val media: Boolean = false,
)

/**
 * The notification's buttons. Those of a recording work on a locked
 * phone; starting a new turn or a gleaning ([needsUnlock]) asks for the
 * phone to be unlocked first.
 */
enum class VoiceAction(val label: String, val intentAction: String, val needsUnlock: Boolean = false) {
    PAUSE("Pause", "org.loore.app.voice.PAUSE"),
    RESUME("Resume", "org.loore.app.voice.RESUME"),
    STOP("Stop", "org.loore.app.voice.STOP"),
    RECORD("Record a reply", "org.loore.app.voice.RECORD", needsUnlock = true),
    GLEAN("Glean", "org.loore.app.voice.GLEAN", needsUnlock = true),
    MUTE("Mute", "org.loore.app.voice.MUTE"),
    UNMUTE("Unmute", "org.loore.app.voice.UNMUTE"),
    CONTINUE("Continue", "org.loore.app.voice.CONTINUE"),
}

/**
 * The one foreground service (design §3.18), types `microphone` and
 * `mediaPlayback`. Voice starts it at the record tap while the Voice screen
 * is in front (Android grants the microphone type only then), and it stays
 * in the foreground for the whole conversation, so Resume and Record from
 * the lock screen can open the microphone again. Its notification stands
 * for the iPhone's Live Activity; updates go through
 * `NotificationManager.notify` with the same id. A partial wake lock (10
 * minutes per wait) keeps polling and streams going with the screen off
 * between Stop and the reply's audio.
 *
 * The app's audio code talks to it through the companion: [show], [handler],
 * [stop]. An action that arrives with no conversation (the process ended
 * meanwhile) posts the iPhone's "Loore was closed in the meantime" alert.
 */
class AudioService : Service() {
    private var wakeLock: PowerManager.WakeLock? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        instance = this
        running = true
        ensureChannels(this)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val action = intent?.action
        val voiceAction = VoiceAction.entries.firstOrNull { it.intentAction == action }
        if (voiceAction != null) {
            val h = handler
            if (h == null) {
                Alerts.post(this, Alerts.RECORD_FAILED, "Loore could not start recording",
                    "Loore was closed in the meantime. Open Voice in Loore to continue the conversation.")
                stopSelf()
            } else if (accepts(voiceAction, intent?.getIntExtra(EXTRA_CONVERSATION, -1) ?: -1, current)) {
                h(voiceAction)
            } else if (current == null) {
                // A late or replayed button with no conversation: nothing starts, and the service goes again.
                stopSelf()
            }
            return START_NOT_STICKY
        }
        enterForeground(current ?: VoiceNotice("Starting…", "Loore · Voice"))
        return START_NOT_STICKY
    }

    /**
     * Found on the emulator: Android refuses the microphone type, with a
     * SecurityException that ended the app, unless `RECORD_AUDIO` is granted
     * (a debug build recording a file never asks for it). The type now follows
     * the permission, and a refusal never ends the app.
     */
    private fun enterForeground(notice: VoiceNotice) {
        val mic = ContextCompat.checkSelfPermission(this, android.Manifest.permission.RECORD_AUDIO) ==
            android.content.pm.PackageManager.PERMISSION_GRANTED
        val notification = build(this, notice)
        try {
            ServiceCompat.startForeground(this, NOTIFICATION_ID, notification, foregroundTypes(mic))
        } catch (e: RuntimeException) {
            try {
                ServiceCompat.startForeground(this, NOTIFICATION_ID, notification, foregroundTypes(microphoneGranted = false))
            } catch (e2: RuntimeException) {
                running = false
                stopSelf()
            }
        }
    }

    /** The app was swiped away from Recents during a conversation: it ends as leaving the Voice screen does. */
    override fun onTaskRemoved(rootIntent: Intent?) {
        onTaskRemoved?.invoke()
        super.onTaskRemoved(rootIntent)
    }

    override fun onDestroy() {
        releaseWakeLock()
        instance = null
        running = false
        super.onDestroy()
    }

    private fun holdWakeLock() {
        val lock = wakeLock ?: (getSystemService(POWER_SERVICE) as PowerManager)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "loore:voice-wait").also { it.setReferenceCounted(false); wakeLock = it }
        lock.acquire(WAIT_LOCK_MS)
    }

    private fun releaseWakeLock() {
        wakeLock?.let { if (it.isHeld) it.release() }
    }

    companion object {
        private const val NOTIFICATION_ID = 7301
        const val CONVERSATION_CHANNEL = "voice-conversation"

        /** The iPhone's thinking cue limit: at most 10 minutes per wait. */
        private const val WAIT_LOCK_MS = 10L * 60 * 1000

        /** The service's types: the microphone only with `RECORD_AUDIO` granted, media playback always. */
        fun foregroundTypes(microphoneGranted: Boolean): Int =
            ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK or
                (if (microphoneGranted) ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE else 0)

        @Volatile
        var running: Boolean = false
            private set

        private var instance: AudioService? = null
        private var current: VoiceNotice? = null

        private const val EXTRA_CONVERSATION = "org.loore.app.voice.CONVERSATION"

        /**
         * The conversation the notification's buttons belong to: each stop
         * ends it, so a button of an earlier one (a late tap, a watch's copy,
         * a replayed intent) never acts on the next.
         */
        @Volatile
        var conversation: Int = 1
            private set

        /** The buttons' PendingIntents of the current conversation, cancelled when it ends. */
        private val issued = mutableListOf<PendingIntent>()

        /**
         * Whether a button press acts: only for the conversation it belongs to,
         * and only while the notification offers it (review 4, finding 5).
         */
        fun accepts(action: VoiceAction, fromConversation: Int, shown: VoiceNotice?): Boolean =
            fromConversation == conversation && shown != null && action in shown.actions

        /**
         * Receives the notification's buttons: set once the app's audio has a
         * conversation, for the life of the process (a stop keeps it, or the
         * next conversation's buttons would find nobody). Null only when the
         * process started again without one.
         */
        @Volatile
        var handler: ((VoiceAction) -> Unit)? = null

        /** Called when the app is swiped away from Recents while the service runs. */
        @Volatile
        var onTaskRemoved: (() -> Unit)? = null

        /**
         * The media session on the shared player (design §3.18): the lock
         * screen and the system media controls show the reply's play/pause,
         * ±10 s, position and rate. Made once per process.
         */
        @androidx.annotation.OptIn(markerClass = [androidx.media3.common.util.UnstableApi::class])
        private var session: androidx.media3.session.MediaSession? = null

        @androidx.annotation.OptIn(markerClass = [androidx.media3.common.util.UnstableApi::class])
        fun bindPlayer(context: Context, player: androidx.media3.common.Player) {
            if (session != null) return
            val open = PendingIntent.getActivity(
                context, 0, Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
            session = androidx.media3.session.MediaSession.Builder(context.applicationContext, player)
                .setId("loore-voice")
                .setSessionActivity(open)
                .build()
        }

        /** Starts the service in the foreground (the record tap, from the Voice screen in front). */
        fun start(context: Context, notice: VoiceNotice) {
            current = notice
            ContextCompat.startForegroundService(context, Intent(context, AudioService::class.java))
        }

        /** Updates the notification (same id). */
        fun show(context: Context, notice: VoiceNotice) {
            current = notice
            if (!running) return
            val manager = context.getSystemService(NotificationManager::class.java)
            runCatching { manager.notify(NOTIFICATION_ID, build(context, notice)) }
        }

        /** From Stop until audio plays, and while the queue waits: the CPU stays on (10 minutes per wait). */
        fun waiting(on: Boolean) {
            val s = instance ?: return
            if (on) s.holdWakeLock() else s.releaseWakeLock()
        }

        /** Leaves the foreground and stops; the notification goes. */
        fun stop(context: Context) {
            current = null
            endConversation()
            instance?.let {
                it.releaseWakeLock()
                ServiceCompat.stopForeground(it, ServiceCompat.STOP_FOREGROUND_REMOVE)
                it.stopSelf()
            }
        }

        /** The buttons of the conversation that ended stop working, and the next one gets its own. */
        @Synchronized
        private fun endConversation() {
            issued.forEach { it.cancel() }
            issued.clear()
            conversation += 1
        }

        fun ensureChannels(context: Context) {
            val manager = context.getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(
                NotificationChannel(CONVERSATION_CHANNEL, "Voice conversation", NotificationManager.IMPORTANCE_LOW).apply {
                    setSound(null, null)
                    lockscreenVisibility = Notification.VISIBILITY_PUBLIC
                },
            )
            Alerts.ensureChannel(context)
        }

        private fun build(context: Context, notice: VoiceNotice): Notification {
            val open = PendingIntent.getActivity(
                context, 0, Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
            val builder = NotificationCompat.Builder(context, CONVERSATION_CHANNEL)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle(notice.title)
                .setContentText(notice.text)
                .setContentIntent(open)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setSilent(true)
                .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
                .setCategory(NotificationCompat.CATEGORY_SERVICE)
                .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            notice.since?.let {
                builder.setUsesChronometer(true).setWhen(System.currentTimeMillis() - (SystemClock.elapsedRealtime() - it)).setShowWhen(true)
            }
            for (action in notice.actions) {
                val pending = actionIntent(context, action)
                builder.addAction(
                    NotificationCompat.Action.Builder(0, action.label, pending)
                        // A new turn or a gleaning from a locked phone asks for it to be unlocked first.
                        .setAuthenticationRequired(action.needsUnlock)
                        .build(),
                )
            }
            mediaStyle(builder, notice)
            return builder.build()
        }

        /** One button's intent, for this conversation only (its own request code and extra). */
        @Synchronized
        private fun actionIntent(context: Context, action: VoiceAction): PendingIntent {
            val intent = Intent(context, AudioService::class.java)
                .setAction(action.intentAction)
                .putExtra(EXTRA_CONVERSATION, conversation)
            val code = (conversation % 100_000) * 8 + action.ordinal + 1
            return PendingIntent.getService(context, code, intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
                .also { if (it !in issued) issued += it }
        }

        @androidx.annotation.OptIn(markerClass = [androidx.media3.common.util.UnstableApi::class])
        private fun mediaStyle(builder: NotificationCompat.Builder, notice: VoiceNotice) {
            val s = session ?: return
            if (!notice.media) return
            builder.setStyle(androidx.media3.session.MediaStyleNotificationHelper.MediaStyle(s))
        }
    }
}

/**
 * The five recording alerts (design §3.19), on their own channel. Silent
 * while Loore is in front (no sound, no banner), as on the iPhone; a banner
 * with sound otherwise. Each replaces its earlier copy.
 */
object Alerts {
    const val CHANNEL = "recording-alerts"
    const val RECORDING_PAUSED = 1
    const val LONG_RECORDING = 2
    const val RESUME_FAILED = 3
    const val RECORD_FAILED = 4
    const val GLEAN_FAILED = 5

    /** Whether Loore is in front (set by the app's lifecycle observer). */
    @Volatile
    var appInFront: Boolean = false

    fun ensureChannel(context: Context) {
        context.getSystemService(NotificationManager::class.java).createNotificationChannel(
            NotificationChannel(CHANNEL, "Recording alerts", NotificationManager.IMPORTANCE_HIGH).apply {
                lockscreenVisibility = Notification.VISIBILITY_PUBLIC
            },
        )
    }

    fun post(context: Context, id: Int, title: String, body: String) {
        ensureChannel(context)
        val open = PendingIntent.getActivity(
            context, 100 + id, Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val n = NotificationCompat.Builder(context, CHANNEL)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setContentIntent(open)
            .setAutoCancel(true)
            .setSilent(appInFront)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .build()
        runCatching { context.getSystemService(NotificationManager::class.java).notify(TAG, id, n) }
    }

    fun withdraw(context: Context, id: Int) {
        context.getSystemService(NotificationManager::class.java).cancel(TAG, id)
    }

    /** One of a recording's notices, with its own words unless [body] says more. */
    fun post(context: Context, notice: LocalNotice, body: String?) = post(context, id(notice), notice.title, body ?: notice.body)

    fun withdraw(context: Context, notice: LocalNotice) = withdraw(context, id(notice))

    private fun id(notice: LocalNotice) = notice.ordinal + 1

    private const val TAG = "loore-alert"
}
