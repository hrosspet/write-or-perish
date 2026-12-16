package org.loore.core.feature

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.model.CurrentUser
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab

/**
 * A link shared into Loore from another app (the web's share target,
 * `linkFromShare`): the link, the sheet it opens on References, and the
 * sign-in first when signed out.
 */
class SharedLinkTest : StubbedAppTest() {
    @Test
    fun theLinkIsFoundInTheTextOrTheSubject() {
        assertEquals("https://example.com/a", SharedLink.from(" https://example.com/a ", null))
        // Apps send "Title https://…" or the link at the end of a sentence.
        assertEquals("https://example.com/a?b=1", SharedLink.from("A page worth reading https://example.com/a?b=1", "A page"))
        assertEquals("https://example.com/a", SharedLink.from("See https://example.com/a.", null))
        assertEquals("http://example.com/a", SharedLink.from("(http://example.com/a)", null))
        assertEquals("https://x.com/ada/status/1", SharedLink.from("HTTPS words? no: https://x.com/ada/status/1!", null))
        // The text has none: the subject's.
        assertEquals("https://example.com/s", SharedLink.from("just words", "https://example.com/s"))
        assertNull(SharedLink.from("just words", "a title"))
        assertNull(SharedLink.from(null, null))
        assertNull(SharedLink.from("example.com/a", null))
    }

    /**
     * A whole article shared as text: the link is looked for in the first
     * 8,000 characters of the text and of the subject, and the answer comes
     * at once.
     */
    @Test
    fun aLongSharedTextIsReadOnlyAsFarAsItsFirst8000Characters() {
        val article = "word ".repeat(100_000)
        val dots = "See https://example.com/a" + ".".repeat(500_000 - 25)
        val started = System.nanoTime()
        assertNull(SharedLink.from(article, null))
        assertEquals("https://example.com/a", SharedLink.from(dots, null))
        assertEquals("https://example.com/s", SharedLink.from(article, "https://example.com/s " + article))
        val seconds = (System.nanoTime() - started) / 1e9
        assertTrue("took $seconds s", seconds < 1.0)
        assertEquals(500_000, article.length)
        assertEquals(500_000, dots.length)
        // A link after the first 8,000 characters is not looked for.
        assertEquals("https://example.com/b", SharedLink.from("word ".repeat(1_590) + "https://example.com/b", null))
        assertNull(SharedLink.from("word ".repeat(1_600) + "https://example.com/c", null))
    }

    @Test
    fun signedInTheLinkOpensReferencesWithTheSheet() {
        app.receiveShare("Read this https://example.com/a", null)
        assertEquals("https://example.com/a", app.sharedLink.value)
        assertEquals(AppTab.MORE, app.router.selectedTab.value)
        assertEquals(listOf<AppRoute>(AppRoute.References()), app.router.path(AppTab.MORE))
    }

    @Test
    fun withoutALinkItSaysSoAndOpensNothing() {
        app.receiveShare("Just a thought, no link", "Notes")
        assertNull(app.sharedLink.value)
        assertEquals("There is no web link in what you shared. Loore saves pages and links.", app.toasts.toasts.value.last().message)
        assertEquals(AppTab.REFLECT, app.router.selectedTab.value)
    }

    @Test
    fun signedOutTheSheetWaitsForTheSignIn() {
        backend.stub { json(200, "{}") }
        app.useForTesting(null)
        app.receiveShare("https://example.com/a", null)
        assertNull("nothing opens before the sign-in", app.sharedLink.value)
        app.didLoad(CurrentUser(id = 5, approved = true, termsUpToDate = false))
        assertNull("the Terms screen comes first", app.sharedLink.value)
        app.didLoad(CurrentUser(id = 5, approved = true, termsUpToDate = true))
        assertEquals("https://example.com/a", app.sharedLink.value)
        assertEquals(listOf<AppRoute>(AppRoute.References()), app.router.path(AppTab.MORE))
    }

    /** A link waiting behind a gate is the account's that was signed in: the next account does not get it. */
    @Test
    fun aWaitingLinkIsForgottenAtTheSignOut() = test {
        backend.stub { json(200, "{}") }
        app.didLoad(CurrentUser(id = 5, approved = true, termsUpToDate = false))
        app.receiveShare("https://example.com/a", null)
        assertNull("the Terms screen comes first", app.sharedLink.value)
        app.signOutLocally()
        app.didLoad(CurrentUser(id = 6, approved = true, termsUpToDate = true))
        assertNull(app.sharedLink.value)
        assertEquals(emptyList<AppRoute>(), app.router.path(AppTab.MORE))
    }

    /** A link References has not taken yet goes at the sign-out too. */
    @Test
    fun aLinkNotYetTakenIsForgottenAtTheSignOut() = test {
        backend.stub { json(200, "{}") }
        app.receiveShare("https://example.com/a", null)
        assertEquals("https://example.com/a", app.sharedLink.value)
        app.signOutLocally()
        assertNull(app.sharedLink.value)
    }
}
