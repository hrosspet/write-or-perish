package org.loore.app

import android.content.Intent
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.state.LaunchOptions
import org.loore.core.state.AppEnvironment
import java.io.File

/** Debug launch options come only from the debugger, and the session cookie only for the local backend. */
@RunWith(AndroidJUnit4::class)
class LaunchOptionsTest {
    private fun intent(flags: Int = 0) = Intent(Intent.ACTION_MAIN).apply {
        addFlags(flags)
        putExtra(LaunchOptions.EXTRA_ENVIRONMENT, "staging")
        putExtra(LaunchOptions.EXTRA_SESSION_COOKIE, "cookie")
        putExtra(LaunchOptions.EXTRA_ROUTE, "/node/1")
    }

    @Test
    fun withoutTheMarkerNoExtraIsRead() {
        assertEquals(LaunchOptions(), LaunchOptions.from(intent(), markerPresent = false))
    }

    @Test
    fun aLaunchFromRecentsReadsNoExtra() {
        assertEquals(
            LaunchOptions(),
            LaunchOptions.from(intent(Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY), markerPresent = true),
        )
    }

    @Test
    fun withTheMarkerTheExtrasAreRead() {
        val options = LaunchOptions.from(intent(), markerPresent = true)
        assertEquals(AppEnvironment.STAGING, options.environment)
        assertEquals("/node/1", options.route)
        assertEquals("cookie", options.sessionCookie)
    }

    /** A debug call's folder: a plain name, so nothing outside files/debug-audio/ is written. */
    @Test
    fun theCallsSoundIsAPlainFolderName() {
        fun folder(name: String) = LaunchOptions.from(intent().putExtra(LaunchOptions.EXTRA_CALL_SOUND, name), markerPresent = true).callSound
        assertEquals("ines", folder("ines"))
        for (name in listOf("..", ".", "../x", "a/b", "/data", "")) assertNull(name, folder(name))
        assertNull(LaunchOptions.from(intent().putExtra(LaunchOptions.EXTRA_CALL_SOUND, "ines"), markerPresent = false).callSound)
    }

    @Test
    fun theSessionCookieCountsOnlyForTheLocalBackend() {
        val options = LaunchOptions.from(intent(), markerPresent = true)
        assertNull(LaunchOptions.sessionCookie(options, AppEnvironment.STAGING))
        assertNull(LaunchOptions.sessionCookie(options, AppEnvironment.PRODUCTION))
        assertEquals("cookie", LaunchOptions.sessionCookie(options, AppEnvironment.LOCAL))
    }

    /** The extras are read once per marker, and never by an Activity re-created after the process ended. */
    @Test
    fun theOptionsAreReadOncePerMarker() {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val marker = File(context.noBackupFilesDir, LaunchOptions.MARKER_FILE)
        marker.parentFile?.mkdirs()
        marker.writeText("")
        assertEquals("/node/1", LaunchOptions.consume(context, intent(), restored = false).route)
        assertFalse("the marker is removed as it is read", marker.exists())
        assertEquals(LaunchOptions(), LaunchOptions.consume(context, intent(), restored = false))
        marker.writeText("")
        assertEquals(LaunchOptions(), LaunchOptions.consume(context, intent(), restored = true))
        assertFalse(marker.exists())
    }

    @Test
    fun theMarkerIsAFileTheAppNeverWrites() {
        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        val marker = File(context.noBackupFilesDir, LaunchOptions.MARKER_FILE)
        marker.delete()
        assertFalse(LaunchOptions.markerPresent(context))
        marker.parentFile?.mkdirs()
        marker.writeText("")
        assertTrue(LaunchOptions.markerPresent(context))
        marker.delete()
    }
}
