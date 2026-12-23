package org.loore.app.call

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.IBinder
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import org.loore.app.MainActivity
import org.loore.app.R
import org.loore.app.audio.AudioService
import org.loore.core.call.CallCard

/** The buttons of a call's notification. All of them work on a locked phone. */
enum class CallButton(val label: String, val action: String) {
    MUTE("Mute", "org.loore.app.call.MUTE"),
    UNMUTE("Unmute", "org.loore.app.call.UNMUTE"),
    CONTINUE("Continue", "org.loore.app.call.CONTINUE"),
    END("End", "org.loore.app.call.END");

    companion object {
        fun of(card: CallCard): List<CallButton> = when {
            card.isEnding -> emptyList()
            card.isHeld -> listOf(CONTINUE, END)
            else -> listOf(if (card.isMuted) UNMUTE else MUTE, END)
        }
    }
}

/**
 * A live call's foreground service (`docs/LIVE-CALL.md`, "Android"): with it the
 * call goes on with the screen off and with another app in front. Its types are
 * the microphone and media playback; Android gives the microphone only to a
 * service that is started while the app is in front, which a call's start is.
 *
 * Its notification says "Call with Loore" and what the call does in a word:
 * none of the words that are said, no clock. It goes with the call, after the
 * last words were sent.
 */
class CallService : Service() {
    private var isInFront = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        instance = this
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val button = CallButton.entries.firstOrNull { it.action == intent?.action }
        val card = shown
        if (button == null) {
            // Android wants the notification from every service started this way,
            // also when the call was over before it came up.
            comeToTheFront(card ?: CallCard("Ending", isEnding = true))
            if (card == null) leave()
        } else if (card == null) {
            // A button that outlived its call.
            stopSelf()
        } else if (accepts(button, intent?.getIntExtra(EXTRA_CALL, -1) ?: -1, card)) {
            handler?.invoke(button)
        }
        return START_NOT_STICKY
    }

    private fun comeToTheFront(card: CallCard) {
        val microphone = ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
        val notification = build(this, card)
        // A debug call with files instead of a microphone may lack the permission.
        val isDone = listOf(microphone, false).distinct().any { withMicrophone ->
            runCatching {
                ServiceCompat.startForeground(this, NOTIFICATION, notification, AudioService.foregroundTypes(withMicrophone))
            }.isSuccess
        }
        isInFront = isDone
        if (!isDone) stopSelf()
    }

    private fun leave() {
        isInFront = false
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    /** The app was swiped away from Recents during a call: it ends, and what was said goes out. */
    override fun onTaskRemoved(rootIntent: Intent?) {
        onTaskRemoved?.invoke()
        super.onTaskRemoved(rootIntent)
    }

    override fun onDestroy() {
        if (instance === this) instance = null
        super.onDestroy()
    }

    companion object {
        private const val NOTIFICATION = 7302
        const val CHANNEL = "live-call"
        private const val EXTRA_CALL = "org.loore.app.call.NUMBER"

        private var instance: CallService? = null
        private var shown: CallCard? = null

        /** The call the buttons belong to: a late press never acts on the next one. */
        var number = 1
            private set
        private val issued = mutableListOf<PendingIntent>()

        /** Where the buttons lead, and what a swipe from Recents does: set by the app's call. */
        var handler: ((CallButton) -> Unit)? = null
        var onTaskRemoved: (() -> Unit)? = null

        fun accepts(button: CallButton, call: Int, card: CallCard?): Boolean =
            call == number && card != null && button in CallButton.of(card)

        /** Throws when Android doesn't let it start (the app isn't in front). */
        fun start(context: Context, card: CallCard) {
            ensureChannel(context)
            shown = card
            ContextCompat.startForegroundService(context, Intent(context, CallService::class.java))
        }

        fun update(context: Context, card: CallCard) {
            if (shown == null) return
            shown = card
            if (instance?.isInFront != true) return // it comes up with the newest one
            runCatching { context.getSystemService(NotificationManager::class.java).notify(NOTIFICATION, build(context, card)) }
        }

        fun stop() {
            if (shown == null) return
            shown = null
            issued.forEach { it.cancel() }
            issued.clear()
            number += 1
            // One that isn't up yet leaves by itself (onStartCommand).
            instance?.takeIf { it.isInFront }?.leave()
        }

        private fun ensureChannel(context: Context) {
            // Not a silent channel: those are hidden on many a lock screen. It makes no sound.
            context.getSystemService(NotificationManager::class.java).createNotificationChannel(
                NotificationChannel(CHANNEL, "Call with Loore", NotificationManager.IMPORTANCE_DEFAULT).apply {
                    setSound(null, null)
                    enableVibration(false)
                    setShowBadge(false)
                    lockscreenVisibility = Notification.VISIBILITY_PUBLIC
                },
            )
        }

        internal fun build(context: Context, card: CallCard): Notification {
            val open = PendingIntent.getActivity(
                context, 0, Intent(context, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
            )
            val builder = NotificationCompat.Builder(context, CHANNEL)
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle("Call with Loore")
                .setContentText(card.word)
                .setContentIntent(open)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setShowWhen(false)
                .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
                .setCategory(NotificationCompat.CATEGORY_SERVICE)
                .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
                // From Android 16 on: beside the clock and at the top of the lock screen.
                .setRequestPromotedOngoing(true)
                .setShortCriticalText(card.word)
            for (button in CallButton.of(card)) {
                val press = PendingIntent.getService(
                    context, (number % 100_000) * 8 + button.ordinal,
                    Intent(context, CallService::class.java).setAction(button.action).putExtra(EXTRA_CALL, number),
                    PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
                )
                if (press !in issued) issued += press
                builder.addAction(NotificationCompat.Action.Builder(0, button.label, press).setAuthenticationRequired(false).build())
            }
            return builder.build()
        }
    }
}
