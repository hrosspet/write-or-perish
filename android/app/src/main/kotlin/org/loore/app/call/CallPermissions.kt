package org.loore.app.call

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.content.ContextCompat

/**
 * What a call asks Android for: the microphone, and once per phone the
 * notifications, as Voice does at its first record tap. A call works without
 * the notifications; only the card with "Mute" and "End" is missing then.
 * [launch] shows Android's questions (the call's screen has the Activity for it).
 */
class CallPermissions(private val context: Context, var launch: (Array<String>) -> Unit) {
    private var waiting: (() -> Unit)? = null

    fun ask(done: () -> Unit) {
        val missing = missing(context)
        if (missing.isEmpty()) return done()
        waiting = done
        if (Manifest.permission.POST_NOTIFICATIONS in missing) prefs(context).edit().putBoolean(ASKED_NOTIFICATIONS, true).apply()
        launch(missing.toTypedArray())
    }

    /** Android's questions are answered. */
    fun answered() {
        waiting?.invoke()
        waiting = null
    }

    companion object {
        const val ASKED_NOTIFICATIONS = "loore_asked_notifications"

        /** Shared with Voice: the notifications are asked for once. */
        fun prefs(context: Context) = context.getSharedPreferences("loore_device", Context.MODE_PRIVATE)

        fun hasMicrophone(context: Context) = has(context, Manifest.permission.RECORD_AUDIO)

        private fun has(context: Context, permission: String) =
            ContextCompat.checkSelfPermission(context, permission) == PackageManager.PERMISSION_GRANTED

        fun missing(context: Context): List<String> = buildList {
            if (!hasMicrophone(context)) add(Manifest.permission.RECORD_AUDIO)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && !has(context, Manifest.permission.POST_NOTIFICATIONS) &&
                !prefs(context).getBoolean(ASKED_NOTIFICATIONS, false)
            ) {
                add(Manifest.permission.POST_NOTIFICATIONS)
            }
        }
    }
}
