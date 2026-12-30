package org.loore.core.nav

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import org.loore.core.state.AppEnvironment

/** Port of `AppRouteTests` (ios/LooreTests/AppTests.swift): link routing and the router. */
class AppRouteTest {
    private val env = AppEnvironment.PRODUCTION

    @Test
    fun nodeLinksOnOwnHosts() {
        for (link in listOf("https://loore.org/node/42", "https://www.loore.org/node/42", "https://staging.loore.org/node/42",
            "/node/42", "http://loore.org/node/42")) {
            assertEquals(link, AppRoute.Thread(42), AppRoute.parse(link, env))
            assertEquals(link, 42, AppRoute.nodeId(link, env))
        }
        assertEquals(AppRoute.Thread(42, 43), AppRoute.parse("/node/42?awaitLlm=43", env))
        assertEquals(AppRoute.Thread(7), AppRoute.parse("http://10.0.2.2:3001/node/7", AppEnvironment.LOCAL))
    }

    @Test
    fun foreignHostsAreExternal() {
        assertEquals(AppRoute.External("https://example.com/node/42"), AppRoute.parse("https://example.com/node/42", env))
        assertNull(AppRoute.nodeId("https://notloore.org/node/42", env))
        assertEquals(AppRoute.External("mailto:info@loore.org"), AppRoute.parse("mailto:info@loore.org", env))
    }

    @Test
    fun webPaths() {
        assertEquals(AppRoute.Account("model"), AppRoute.parse("/account#model", env))
        assertEquals(AppRoute.VoiceChoice, AppRoute.parse("/account/voice", env))
        // The X Bookmarks card moved to References (#870), as on the web.
        assertEquals(AppRoute.References("x-bookmarks"), AppRoute.parse("/import#x-bookmarks", env))
        assertEquals(AppRoute.References("x-bookmarks"), AppRoute.parse("/import?x_connect=ok", env))
        assertEquals(AppRoute.ImportData("own-tweets"), AppRoute.parse("/import#own-tweets", env))
        assertEquals(AppRoute.References("sources"), AppRoute.parse("/references#sources", env))
        assertEquals(AppRoute.References(), AppRoute.parse("/references", env))
        assertEquals(AppRoute.Profile, AppRoute.parse("/dashboard", env))
        assertEquals(AppRoute.Log, AppRoute.parse("/feed", env))
        assertEquals(AppRoute.Artifacts("ai_preferences"), AppRoute.parse("/ai-preferences", env))
        assertEquals(AppRoute.Artifacts("intentions"), AppRoute.parse("/artifacts/intentions", env))
        assertEquals(AppRoute.Reference(9), AppRoute.parse("/references/9", env))
        assertEquals(AppRoute.Prompt("voice"), AppRoute.parse("/prompts/voice", env))
        assertEquals(AppRoute.Voice(5, 6), AppRoute.parse("/voice?parent=5&resume=6", env))
        assertEquals(AppRoute.Voice(7), AppRoute.parse("/call?node=7", env))
        for (link in listOf("/call", "/call?node=x")) assertEquals(link, AppRoute.Voice(), AppRoute.parse(link, env))
        assertEquals(AppRoute.ConfirmEmail("abc"), AppRoute.parse("/confirm-email?token=abc", env))
        assertEquals(AppRoute.WebPage("/@seowriter"), AppRoute.parse("/@seowriter", env))
        assertEquals(AppRoute.WebPage("/@seowriter/a-slug"), AppRoute.parse("/@seowriter/a-slug", env))
        assertEquals(AppRoute.WebPage("/@seowriter"), AppRoute.parse("/dashboard/seowriter", env))
        assertEquals("seowriter" to "a-slug", AppRoute.permalink("/@seowriter/a-slug"))
        assertNull(AppRoute.permalink("/@seowriter"))
        assertNull(AppRoute.permalink("/@/a-slug"))
        assertEquals(AppRoute.WebPage("/vision"), AppRoute.parse("/vision", env))
        // The hash is kept, so the page opens at that part.
        for (link in listOf("/vision#find-your-people", "https://loore.org/vision#find-your-people")) {
            assertEquals(link, AppRoute.WebPage("/vision#find-your-people"), AppRoute.parse(link, env))
        }
        // The sign-in screen's "Terms & privacy" (#899): the public terms and privacy page.
        assertEquals(AppRoute.WebPage("/terms"), AppRoute.parse("/terms", env))
        assertEquals(AppRoute.WebPage("/privacy"), AppRoute.parse("/privacy", env))
        assertEquals(AppRoute.Waitlist, AppRoute.parse("/beta-thank-you", env))
        assertEquals(AppRoute.Waitlist, AppRoute.parse("/alpha-thank-you", env))
        assertEquals(AppRoute.Home, AppRoute.parse("/somewhere/else", env))
        assertEquals(AppRoute.Home, AppRoute.parse("/", env))
        assertEquals(AppRoute.Home, AppRoute.parse("/login", env))
        assertEquals(AppRoute.TextMode(glean = true), AppRoute.parse("/textmode?glean=1", env))
        assertNull(AppRoute.parse("", env))
    }

    @Test
    fun tabs() {
        assertEquals(AppTab.ARTIFACTS, AppRoute.Profile.preferredTab)
        assertEquals(AppTab.ARTIFACTS, AppRoute.Todo.preferredTab)
        assertEquals(AppTab.MORE, AppRoute.Account().preferredTab)
        assertNull("threads push on the current tab", AppRoute.Thread(1).preferredTab)
        assertEquals(AppTab.REFLECT, AppRoute.Voice(5, 6).preferredTab)
        assertEquals("/node/3", AppRoute.Thread(3).webPath)
        assertEquals("Home", AppTab.REFLECT.title)
    }

    @Test
    fun voiceFromAnotherTabBringsItsThreadToReflect() {
        val router = Router()
        router.setPath(AppTab.REFLECT, listOf(AppRoute.Voice(), AppRoute.TextMode()))
        router.select(AppTab.LOG)
        router.setPath(AppTab.LOG, listOf(AppRoute.Thread(5), AppRoute.Thread(3)))
        router.open(AppRoute.Voice(3, 9), env, commonsAvailable = false)
        assertEquals(AppTab.REFLECT, router.selectedTab.value)
        assertEquals(listOf(AppRoute.Thread(5), AppRoute.Thread(3), AppRoute.Voice(3, 9)), router.path(AppTab.REFLECT))
        assertEquals("the Log tab keeps its screens", 2, router.path(AppTab.LOG).size)

        router.open(AppRoute.Thread(9), env, false)
        router.open(AppRoute.Voice(9, 10), env, false)
        assertEquals(5, router.path(AppTab.REFLECT).size)
        router.select(AppTab.LOG)
        router.open(AppRoute.Voice(), env, false)
        assertEquals(AppRoute.Voice(), router.path(AppTab.REFLECT).last())
        assertEquals("Home's Voice is pushed on Reflect's stack", 6, router.path(AppTab.REFLECT).size)
    }

    /**
     * `/pricing` opened Home: it opens in the phone's own browser, at the address
     * the link names (2026-12-22, the Beta announcement and the Terms).
     */
    @Test
    fun thePricingPageGoesToThePhonesBrowser() {
        val cases = mapOf(
            "https://loore.org/pricing" to "https://loore.org/pricing",
            "https://www.loore.org/pricing" to "https://www.loore.org/pricing",
            "https://loore.org/pricing/" to "https://loore.org/pricing/",
            "https://loore.org/pricing#levels" to "https://loore.org/pricing#levels",
            "https://loore.org/pricing?from=changelog" to "https://loore.org/pricing?from=changelog",
            "https://loore.org/pricing?from=changelog#levels" to "https://loore.org/pricing?from=changelog#levels",
            "/pricing" to "https://loore.org/pricing",
            "/pricing#levels" to "https://loore.org/pricing#levels",
            "/pricing?from=changelog" to "https://loore.org/pricing?from=changelog",
            "/pricing?from=changelog#levels" to "https://loore.org/pricing?from=changelog#levels",
        )
        for ((link, address) in cases) {
            val route = AppRoute.parse(link, env)
            assertEquals(link, AppRoute.BrowserPage(address), route)
            assertEquals("the sheet it was tapped in stays: $link", true, route?.opensOutside)
            assertNull(link, route?.preferredTab)
        }
        assertEquals(AppRoute.BrowserPage("https://staging.loore.org/pricing"), AppRoute.parse("/pricing", AppEnvironment.STAGING))
        // As on the web, an unknown address below it is Home.
        assertEquals(AppRoute.Home, AppRoute.parse("/pricing/other", env))
        // A page over the app closes the sheet first; other sites do not.
        assertEquals(false, AppRoute.parse("/vision#find-your-people", env)?.opensOutside)
        assertEquals(true, AppRoute.parse("https://example.com", env)?.opensOutside)
    }

    /** The system's browser gets the page and the app stays where it is. */
    @Test
    fun openingThePricingPageLeavesTheAppWhereItIs() {
        val router = Router()
        router.select(AppTab.LOG)
        router.push(AppRoute.Thread(5))
        router.open(AppRoute.BrowserPage("https://loore.org/pricing"), env, false)
        assertEquals(WebPresentation("https://loore.org/pricing", WebPresentation.Kind.SYSTEM), router.presentedWeb.value)
        assertEquals(AppTab.LOG, router.selectedTab.value)
        assertEquals(listOf<AppRoute>(AppRoute.Thread(5)), router.path(AppTab.LOG))

        router.open(AppRoute.WebPage("/vision#find-your-people"), env, false)
        assertEquals("https://loore.org/vision#find-your-people", router.presentedWeb.value?.url)
        assertEquals(WebPresentation.Kind.BROWSER, router.presentedWeb.value?.kind)
    }

    @Test
    fun routerOpens() {
        val router = Router()
        router.select(AppTab.LOG)
        router.open(AppRoute.Thread(5), env, false)
        assertEquals(AppTab.LOG, router.selectedTab.value)
        assertEquals(listOf<AppRoute>(AppRoute.Thread(5)), router.path(AppTab.LOG))

        router.open(AppRoute.Profile, env, false)
        assertEquals(AppTab.ARTIFACTS, router.selectedTab.value)
        assertEquals(emptyList<AppRoute>(), router.path(AppTab.ARTIFACTS))
        assertEquals(WorkspaceDocument.Profile, router.workspace.value)

        router.open(AppRoute.Commons, env, false)
        assertEquals("no Commons tab without the flag", AppTab.REFLECT, router.selectedTab.value)
        assertEquals(listOf<AppRoute>(AppRoute.Commons), router.path(AppTab.REFLECT))

        router.open(AppRoute.WebPage("/vision"), env, false)
        assertEquals("https://loore.org/vision", router.presentedWeb.value?.url)
        assertEquals(WebPresentation.Kind.BROWSER, router.presentedWeb.value?.kind)

        router.open(AppRoute.Admin, env, false)
        assertEquals(WebPresentation.Kind.AUTHENTICATED, router.presentedWeb.value?.kind)

        // "Loore's voice" needs the sign-in too, and opens over the screen it was opened from.
        router.presentedWeb.value = null
        val tab = router.selectedTab.value
        router.open(AppRoute.VoiceChoice, env, false)
        assertEquals(
            WebPresentation("https://loore.org/account/voice", WebPresentation.Kind.AUTHENTICATED, "Loore's voice"),
            router.presentedWeb.value,
        )
        assertEquals(tab, router.selectedTab.value)
    }

    @Test
    fun onlyWebLinksReachTheBrowser() {
        assertEquals(Router.ExternalHandling.BROWSER, Router.externalHandling("https://x.com/u/status/1"))
        assertEquals(Router.ExternalHandling.BROWSER, Router.externalHandling("HTTP://example.com"))
        assertEquals(Router.ExternalHandling.SYSTEM, Router.externalHandling("mailto:someone@example.com"))
        for (link in listOf("x.com/u/status/1", "javascript:alert(1)", "shortcuts://run", "file:///etc/hosts",
            "ftp://example.com/a", "tel:123", "http:no-host")) {
            assertEquals(link, Router.ExternalHandling.IGNORE, Router.externalHandling(link))
        }
        val router = Router()
        router.open(AppRoute.External("x.com/u/status/1"), env, false)
        assertNull(router.presentedWeb.value)
        router.open(AppRoute.External("https://x.com/u/status/1"), env, false)
        assertEquals(WebPresentation.Kind.BROWSER, router.presentedWeb.value?.kind)
    }

    @Test
    fun systemBackPopsThenGoesHomeThenLeaves() {
        val router = Router()
        router.select(AppTab.LOG)
        router.push(AppRoute.Thread(1))
        assertEquals(true, router.back())
        assertEquals(AppTab.LOG, router.selectedTab.value)
        assertEquals(true, router.back())
        assertEquals(AppTab.REFLECT, router.selectedTab.value)
        assertEquals(false, router.back())
    }
}
