package org.loore.core.nav

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.state.AppEnvironment

/**
 * Found on the first emulator run: after Android ended the process in the
 * background, the app came back on Home, not on the thread the person had
 * left (§3.1 says the stacks come back).
 */
class RouterSnapshotTest {
    private val env = AppEnvironment.LOCAL

    private fun leftRouter() = Router().apply {
        select(AppTab.LOG)
        setPath(AppTab.LOG, listOf(AppRoute.Thread(5), AppRoute.Thread(7, awaitLLM = 8)))
        setPath(AppTab.MORE, listOf(AppRoute.Account("email"), AppRoute.Prompts, AppRoute.Prompt("textmode_system")))
        setPath(AppTab.REFLECT, listOf(AppRoute.Thread(9), AppRoute.Voice(parentId = 9)))
        setPath(AppTab.COMMONS, listOf(AppRoute.Thread(11)))
        workspace.value = WorkspaceDocument.Todo
    }

    @Test
    fun theStacksComeBackAfterTheProcessEnded() {
        val lines = leftRouter().snapshot(userId = 5).encode()
        val saved = RouterSnapshot.decode(ArrayList(lines))!!
        assertEquals(5, saved.userId)

        val router = Router()
        router.restore(saved, env, commonsAvailable = true)
        assertEquals(AppTab.LOG, router.selectedTab.value)
        assertEquals(listOf(AppRoute.Thread(5), AppRoute.Thread(7, awaitLLM = 8)), router.path(AppTab.LOG))
        assertEquals(
            listOf(AppRoute.Account("email"), AppRoute.Prompts, AppRoute.Prompt("textmode_system")),
            router.path(AppTab.MORE),
        )
        assertEquals("Voice is not opened again: it would start listening", listOf(AppRoute.Thread(9)), router.path(AppTab.REFLECT))
        assertEquals(listOf(AppRoute.Thread(11)), router.path(AppTab.COMMONS))
        assertEquals(WorkspaceDocument.Todo, router.workspace.value)
    }

    @Test
    fun screensThatActWhenTheyOpenAreNotSaved() {
        for (route in listOf(
            AppRoute.Voice(), AppRoute.Voice(resumeLLMId = 3), AppRoute.Voice(glean = true), AppRoute.TextMode(glean = true),
            AppRoute.Call(), AppRoute.Call(9),
            AppRoute.ConfirmEmail("secret-token"), AppRoute.ConfirmAccountDeletion("secret-token"),
            AppRoute.WebPage("/vision"), AppRoute.BrowserPage("https://loore.org/pricing"), AppRoute.External("https://example.com"), AppRoute.Admin, AppRoute.VoiceChoice,
            AppRoute.Waitlist,
        )) {
            assertNull(route.toString(), RouterSnapshot.restorablePath(route))
        }
        assertEquals("/textmode", RouterSnapshot.restorablePath(AppRoute.TextMode()))

        val router = Router().apply {
            select(AppTab.MORE)
            setPath(AppTab.MORE, listOf(AppRoute.Account(), AppRoute.ConfirmEmail("secret-token")))
        }
        val lines = router.snapshot(5).encode()
        assertFalse("a token never goes into saved state", lines.any { "secret-token" in it })
        assertEquals(listOf("user=5", "tab=MORE", "workspace=/profile", "MORE=/account"), lines)
    }

    @Test
    fun withoutCommonsTheCommonsTabIsNotBroughtBack() {
        val router = Router().apply {
            select(AppTab.COMMONS)
            setPath(AppTab.COMMONS, listOf(AppRoute.Thread(11)))
        }
        val restored = Router()
        restored.restore(router.snapshot(5), env, commonsAvailable = false)
        assertEquals(AppTab.REFLECT, restored.selectedTab.value)
        assertTrue(restored.path(AppTab.COMMONS).isEmpty())
    }

    @Test
    fun damagedLinesAreIgnored() {
        assertNull(RouterSnapshot.decode(null))
        assertNull(RouterSnapshot.decode(emptyList()))
        assertNull("no account, nothing to restore", RouterSnapshot.decode(listOf("tab=LOG", "LOG=/node/5")))
        val saved = RouterSnapshot.decode(listOf("user=5", "tab=LOG", "LOG=/node/5", "NOPE=/node/6", "LOG=node/7", "LOG=/voice?parent=5"))!!
        val router = Router()
        router.restore(saved, env, commonsAvailable = true)
        assertEquals(listOf(AppRoute.Thread(5)), router.path(AppTab.LOG))
    }
}
