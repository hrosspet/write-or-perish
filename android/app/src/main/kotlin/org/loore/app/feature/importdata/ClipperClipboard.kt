package org.loore.app.feature.importdata

import android.annotation.SuppressLint
import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.PersistableBundle
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.ProcessLifecycleOwner
import org.loore.core.feature.ClipperTokenCopy

/**
 * Copying a new clipper token (§3.31): the clip is marked sensitive, so
 * Android's clipboard preview does not show it, and it is taken off the
 * clipboard [ClipperTokenCopy.MINUTES_ON_CLIPBOARD] minutes later if it is
 * still the token. Android lets an app read the clipboard only while it is in
 * front; when Loore is not in front at that moment, the check runs the next
 * time Loore comes back. A clip copied after the token is never touched. On
 * the iPhone the copy carries its own end time instead.
 */
object ClipperClipboard {
    private val main = Handler(Looper.getMainLooper())

    /** The copy to take off: its timestamp (or 0 when it could not be read). */
    private var pending: Long? = null
    private var appContext: Context? = null
    private var observing = false
    private val check = Runnable { removeIfStillThere() }

    @SuppressLint("InlinedApi") // The extra is a string the system reads from Android 13 on; earlier ones ignore it.
    fun copy(context: Context, token: String) {
        val app = context.applicationContext
        val clipboard = app.getSystemService(ClipboardManager::class.java) ?: return
        val clip = ClipData.newPlainText(ClipperTokenCopy.LABEL, token)
        clip.description.extras = PersistableBundle().apply { putBoolean(ClipDescription.EXTRA_IS_SENSITIVE, true) }
        clipboard.setPrimaryClip(clip)
        appContext = app
        pending = clipboard.primaryClipDescription?.timestamp ?: 0L
        main.removeCallbacks(check)
        main.postDelayed(check, ClipperTokenCopy.MINUTES_ON_CLIPBOARD * 60_000L)
    }

    /** Takes the token off the clipboard if the clip there is still the one copied; otherwise leaves it. */
    internal fun removeIfStillThere() {
        val stamp = pending ?: return
        val clipboard = appContext?.getSystemService(ClipboardManager::class.java) ?: return
        val description = clipboard.primaryClipDescription
        if (description == null) {
            if (inFront()) {
                pending = null // Nothing on the clipboard any more.
            } else {
                checkWhenBack()
            }
            return
        }
        pending = null
        val same = description.label == ClipperTokenCopy.LABEL && (stamp == 0L || description.timestamp == stamp)
        if (same) clipboard.clearPrimaryClip()
    }

    private fun inFront(): Boolean = ProcessLifecycleOwner.get().lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)

    /** Once Loore is in front again (and has its window's focus, a moment later), checks again. */
    private fun checkWhenBack() {
        if (observing) return
        observing = true
        ProcessLifecycleOwner.get().lifecycle.addObserver(object : DefaultLifecycleObserver {
            override fun onResume(owner: LifecycleOwner) {
                owner.lifecycle.removeObserver(this)
                observing = false
                main.postDelayed(check, 1_000)
            }
        })
    }
}
