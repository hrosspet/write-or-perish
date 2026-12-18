package org.loore.app

import android.content.Intent
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import org.junit.runner.RunWith

/** What another app shares into Loore (`ACTION_SEND` with text), and the launches that read none. */
@RunWith(AndroidJUnit4::class)
class SharedTextTest {
    private fun share(flags: Int = 0, type: String = "text/plain") = Intent(Intent.ACTION_SEND).apply {
        setType(type)
        addFlags(flags)
        putExtra(Intent.EXTRA_TEXT, "A page https://example.com/a")
        putExtra(Intent.EXTRA_SUBJECT, "A page")
    }

    @Test
    fun aShareGivesItsTextAndSubject() {
        assertEquals("A page https://example.com/a" to "A page", SharedText.of(share()))
    }

    /** A task a share started keeps the share as its intent: opened again from Recents, it is not read again. */
    @Test
    fun aLaunchFromRecentsReadsNoShare() {
        assertNull(SharedText.of(share(Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY)))
    }

    @Test
    fun otherIntentsReadNoShare() {
        assertNull(SharedText.of(null))
        assertNull(SharedText.of(Intent(Intent.ACTION_MAIN)))
        assertNull(SharedText.of(share(type = "image/png")))
    }
}
