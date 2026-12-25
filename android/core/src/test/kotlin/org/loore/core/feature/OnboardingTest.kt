package org.loore.core.feature

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.model.CurrentUser
import org.loore.core.model.PrefillConsent
import org.loore.core.model.StartingPoint
import org.loore.core.model.UpdatesPayload
import org.loore.core.nav.AppTab
import org.loore.core.nav.WebPresentation
import org.loore.core.nav.WorkspaceDocument
import org.loore.core.state.Phase

/** Ports of `StartingPointTests` (#698) and the prefill consent card. */
class OnboardingTest : StubbedAppTest() {
    private fun signIn(fields: Map<String, JsonElement> = emptyMap()) {
        val user = JsonObject(
            mapOf(
                "id" to JsonPrimitive(5), "username" to JsonPrimitive("seowriter"), "approved" to JsonPrimitive(false),
                "terms_up_to_date" to JsonPrimitive(true), "twitter_login" to JsonPrimitive(true),
            ) + fields,
        )
        app.useForTesting(CurrentUser.from(user))
    }

    @Test
    fun theUserCarriesTheStartingPoint() {
        signIn(mapOf("starting_point" to buildJsonObject { put("status", "preparing"); put("done", 3); put("total", 7) }))
        assertEquals(StartingPoint("preparing", 3, 7), app.user.value?.startingPoint)
        assertTrue(app.user.value?.startingPoint?.isUnderWay == true)
        signIn(mapOf("starting_point" to JsonNull))
        assertNull(app.user.value?.startingPoint)
        signIn(mapOf("starting_point" to buildJsonObject { put("status", "ready") }))
        assertFalse(app.user.value?.startingPoint?.isUnderWay == true)
    }

    @Test
    fun whenReadyThePersonIsLetInAndTheProfileOpens() = test {
        signIn(mapOf("starting_point" to buildJsonObject { put("status", "preparing") }))
        backend.stub { r ->
            when (r.path) {
                "/api/dashboard/starting-point" -> json(200, """{"starting_point":{"status":"ready","done":7,"total":7},"approved":true}""")
                else -> json(200, """{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"twitter_login":true}}""")
            }
        }
        app.router.select(AppTab.REFLECT)
        app.router.workspace.value = WorkspaceDocument.Todo
        val model = StartingPointModel(app, "preparing")
        assertFalse(model.checkOnce())
        assertEquals("ready", model.status.value)
        assertEquals("who-am-I reloaded: the app leaves the waitlist", true, app.user.value?.approved)
        assertTrue(calls.contains("GET /api/dashboard/"))
        assertEquals(AppTab.ARTIFACTS, app.router.selectedTab.value)
        assertEquals("their profile opens", WorkspaceDocument.Profile, app.router.workspace.value)
    }

    @Test
    fun whileLoadingItKeepsAskingAndANothingStops() = test {
        signIn(mapOf("starting_point" to buildJsonObject { put("status", "checking") }))
        backend.stub { json(200, """{"starting_point":{"status":"preparing"},"approved":false}""") }
        val model = StartingPointModel(app, "checking")
        assertTrue(model.checkOnce())
        assertEquals("preparing", model.status.value)
        backend.stub { json(200, """{"starting_point":null,"approved":false}""") }
        assertFalse("no material: nothing more to wait for", model.checkOnce())
        assertEquals("none", model.status.value)
        backend.stub { json(500, """{"error":"down"}""") }
        val retried = StartingPointModel(app, "preparing")
        assertTrue("a missed check is retried", retried.checkOnce())
        assertEquals("preparing", retried.status.value)
        backend.stub { json(200, """{"starting_point":{"status":"failed"},"approved":false}""") }
        val failed = StartingPointModel(app, "preparing")
        assertFalse(failed.checkOnce())
        assertEquals("Your starting point isn't ready yet.", StartingPointModel.title(failed.status.value))
        assertEquals(false, app.user.value?.approved)
        assertEquals(
            "Your public tweets and the profile drafted from them are on their way into your Loore. This can take a few minutes; your profile opens here when it's ready.",
            StartingPointModel.text("preparing"),
        )
        assertEquals("Something went wrong while bringing it in. We've been alerted and will set it up for you.", StartingPointModel.text("failed"))
    }

    private fun offer(state: String, kind: String? = null, profile: Boolean = false, intentions: Boolean = false) = buildJsonObject {
        put("state", state)
        kind?.let { put("kind", it) }
        put("profile", profile)
        put("intentions", intentions)
    }

    /** A.202: asked only when the server says Loore knows the tweets; the answer is saved. */
    @Test
    fun theCardAsksOnlyWhenLooreKnowsTheTweets() = test {
        signIn()
        assertFalse("an X sign-in without an offer is not asked (the old card asked every one)", PrefillConsentModel(app).shows(app.user.value!!))
        signIn(mapOf("prefill_offer" to offer("checking")))
        assertFalse("still looking: not asked yet", PrefillConsentModel(app).shows(app.user.value!!))
        signIn(mapOf("prefill_offer" to offer("ask", "bundle", profile = true)))
        val model = PrefillConsentModel(app)
        assertTrue(model.shows(app.user.value!!))
        backend.stub {
            json(200, """{"user":{"id":5,"username":"seowriter","approved":false,"twitter_login":true,"prefill_consent":"yes","starting_point":{"status":"checking"}}}""")
        }
        model.answer(PrefillConsent.YES)
        assertEquals("yes", body("PUT /api/dashboard/user")?.get("prefill_consent")?.jsonPrimitive?.content)
        assertEquals(PrefillConsent.YES, model.state.value.answered)
        assertNull("no promise after a Yes: the card follows the starting point", PrefillConsentModel.noted(app.user.value!!, PrefillConsent.YES))
        assertFalse(model.shows(app.user.value!!))
        assertTrue(app.user.value?.startingPoint?.keepsWaiting == true)

        signIn(mapOf("prefill_offer" to offer("ask", "tweets")))
        val no = PrefillConsentModel(app)
        backend.stub { json(200, """{"user":{"id":5,"username":"seowriter","approved":false,"twitter_login":true,"prefill_consent":"no"}}""") }
        no.answer(PrefillConsent.NO)
        assertTrue("the card stays to say what Not now does", no.shows(app.user.value!!))
        assertEquals(
            "Noted. You can fill your account from your tweets later, on your Account page.",
            PrefillConsentModel.noted(app.user.value!!, PrefillConsent.NO),
        )
        signIn(mapOf("prefilled_handle" to JsonPrimitive("sw_tw")))
        val prefilled = PrefillConsentModel.noted(app.user.value!!, PrefillConsent.NO)!!
        assertFalse(prefilled.contains("blank page"))
        assertTrue(prefilled.contains("Your profile and intentions stay, and Loore keeps using them until you edit them."))
        assertTrue(prefilled.endsWith("You can change this on your Account page."))
    }

    /** A.202: the question's words (the web's `PrefillConsentCard.test.js`, the iPhone's `FeaturePagesTests`). */
    @Test
    fun thePrefillQuestionIsTheWebsText() {
        assertEquals("Your public tweets are in the Community Archive", PrefillText.HEADING)
        assertEquals("Yes, fill my account", PrefillText.YES)
        assertEquals("Not now", PrefillText.NOT_NOW)
        assertEquals("You can change your answer later on your Account page.", PrefillText.LATER)
        assertEquals(
            "Loore can start from them. Your tweets come into your account as private entries that no " +
                "other user can read, together with a profile and a list of intentions Loore has drafted from them. " +
                "Should Loore fill your account with them?",
            PrefillText.body(org.loore.core.model.PrefillOffer("ask", "bundle", profile = true, intentions = true)),
        )
        assertEquals(
            "Loore can start from them. Your tweets come into your account as private entries that no " +
                "other user can read, together with a profile Loore has drafted from them. Should Loore fill your " +
                "account with them?",
            PrefillText.body(org.loore.core.model.PrefillOffer("ask", "bundle", profile = true)),
        )
        assertEquals(
            "Loore can start from them. Your tweets come into your account as private entries that no " +
                "other user can read, and Loore drafts your profile from them. Should Loore fill your account with " +
                "them?",
            PrefillText.body(org.loore.core.model.PrefillOffer("ask", "tweets")),
        )
        // The tweets alone into an account with a profile (Peter, 2026-12-15), as the server says it.
        assertEquals(
            "Loore can start from them. Your tweets come into your account as private entries that no " +
                "other user can read. Loore takes them into account when it next updates your profile. Should " +
                "Loore fill your account with them?",
            PrefillText.body(
                org.loore.core.model.PrefillOffer.from(
                    buildJsonObject { put("state", "ask"); put("kind", "tweets"); put("has_profile", true) },
                ),
            ),
        )
        assertEquals("Fill your account from your tweets", PrefillText.ACCOUNT_LABEL)
        assertEquals(
            "Loore did not find your tweets in the Community Archive. To bring them in, upload your X " +
                "archive on the Import page.",
            PrefillText.refused("nothing_found"),
        )
        assertEquals(
            "Your account already holds your own writing, so Loore did not fill it from the Community " +
                "Archive. To bring in your tweets, upload your X archive on the Import page.",
            PrefillText.refused("own_writing"),
        )
        assertNull(PrefillText.refused(null))
        assertEquals(
            "Your Loore is new and empty. You can bring what you have already written: an export of your " +
                "ChatGPT or Claude conversations, your X archive, or notes as Markdown, Word or PDF.",
            PrefillText.EMPTY_NOTICE,
        )
        assertEquals("Looking for your public tweets…", PrefillText.LOOKING)
        // Words a person without an invitation sees: never "letter", no price, no place to buy.
        val all = listOf(
            PrefillText.HEADING, PrefillText.YES, PrefillText.LATER, PrefillText.ACCOUNT_LABEL, PrefillText.LOOKING,
            PrefillText.PROFILE_LATER, PrefillText.STILL_PREPARING, PrefillText.FAILED_LINE, PrefillText.EMPTY_NOTICE,
            PrefillText.body(null), PrefillText.refused("nothing_found")!!, PrefillText.refused("own_writing")!!,
        )
        for (text in all) {
            val lower = text.lowercase()
            for (word in listOf("letter", "$", "price", "subscribe", "loore.org", "http")) assertFalse("$text mentions $word", lower.contains(word))
        }
    }

    @Test
    fun theUserCarriesTheOfferTheRefusalAndTheNotice() {
        signIn(
            mapOf(
                "prefill_offer" to offer("ask", "bundle", profile = true), "prefill_refused" to JsonPrimitive("own_writing"),
                "empty_account_notice" to JsonPrimitive(true),
            ),
        )
        assertEquals(org.loore.core.model.PrefillOffer("ask", "bundle", profile = true), app.user.value?.prefillOffer)
        assertTrue(app.user.value?.prefillOffer?.asks == true)
        assertEquals("own_writing", app.user.value?.prefillRefused)
        assertTrue(app.user.value?.emptyAccountNotice == true)
        signIn(mapOf("prefill_offer" to offer("checking")))
        assertTrue(app.user.value?.prefillOffer?.checking == true)
        assertFalse(app.user.value?.emptyAccountNotice == true)
        signIn()
        assertNull(app.user.value?.prefillOffer)
        signIn(
            mapOf(
                "starting_point" to buildJsonObject {
                    put("status", "preparing"); put("kind", "tweets"); put("waited_out", true); put("profile_later", true)
                },
            ),
        )
        assertEquals(StartingPoint("preparing", kind = "tweets", waitedOut = true, profileLater = true), app.user.value?.startingPoint)
        assertFalse("waited out: the person goes on", app.user.value?.startingPoint?.keepsWaiting == true)
    }

    /** A.202: the tweets alone (no bundle): no profile to open yet; the card says when it comes. */
    @Test
    fun theTweetsAloneOpenNoProfile() = test {
        signIn(mapOf("starting_point" to buildJsonObject { put("status", "preparing"); put("kind", "tweets") }))
        backend.stub { json(200, """{"starting_point":{"status":"ready","kind":"tweets","profile_later":true},"approved":true}""") }
        app.router.workspace.value = WorkspaceDocument.Todo
        val model = StartingPointModel(app, "preparing", "tweets")
        assertFalse(model.checkOnce())
        assertEquals("ready", model.state.value.status)
        assertTrue(model.state.value.profileLater)
        assertEquals("no profile opens", WorkspaceDocument.Todo, app.router.workspace.value)
        assertEquals(
            "Your public tweets are in your Loore. Your profile is being drafted from your tweets. It will be ready later today.",
            StartingPointModel.text("ready", "tweets", profileLater = true),
        )
        assertEquals(
            "Your public tweets are on their way into your Loore. This can take a few minutes.",
            StartingPointModel.text("preparing", "tweets"),
        )
    }

    /** A.202: in the step before Home the wait ends at ready, at the server's limit, or at nothing; the user is read again and nothing opens. */
    @Test
    fun inTheFlowTheWaitEndsAndTheUserIsReadAgain() = test {
        signIn(mapOf("starting_point" to buildJsonObject { put("status", "preparing"); put("kind", "bundle") }))
        var waitedOut = false
        backend.stub { r ->
            when (r.path) {
                "/api/dashboard/starting-point" ->
                    json(200, """{"starting_point":{"status":"preparing","kind":"bundle","waited_out":$waitedOut},"approved":true}""")
                else -> json(
                    200,
                    """{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"twitter_login":true,"starting_point":{"status":"preparing","kind":"bundle","waited_out":true}}}""",
                )
            }
        }
        app.router.workspace.value = WorkspaceDocument.Todo
        val model = StartingPointModel(app, "preparing", "bundle", endsWait = true)
        assertTrue("still to be waited for", model.checkOnce())
        assertFalse(model.state.value.waitEnded)
        waitedOut = true
        assertFalse(model.checkOnce())
        assertTrue(model.state.value.waitEnded)
        assertTrue(calls.contains("GET /api/dashboard/"))
        assertEquals("no profile opens", WorkspaceDocument.Todo, app.router.workspace.value)
        assertEquals(
            "Your starting point is still being prepared. It will appear when it is ready.",
            PrefillText.afterWait(app.user.value),
        )
        assertEquals(
            "Your public tweets and the profile drafted from them are on their way into your Loore. This can take a few minutes.",
            StartingPointModel.text("preparing", "bundle", inFlow = true),
        )
    }

    @Test
    fun aNothingFoundSaysSo() = test {
        signIn(mapOf("starting_point" to buildJsonObject { put("status", "checking") }))
        backend.stub { json(200, """{"starting_point":null,"approved":true,"prefill_refused":"nothing_found"}""") }
        val model = StartingPointModel(app, "checking")
        assertFalse(model.checkOnce())
        assertEquals("nothing_found", model.state.value.refused)
        assertEquals("none", model.state.value.status)
    }

    /** A.202 review: a check that has not answered within the limit lets the person on; a Yes that found nothing says so on Home. */
    @Test
    fun afterTheWaitTheLineThatFits() {
        signIn(
            mapOf(
                "prefill_consent" to JsonPrimitive("yes"),
                "starting_point" to buildJsonObject { put("status", "checking"); put("waited_out", true) },
            ),
        )
        assertEquals(
            "Your starting point is still being prepared. It will appear when it is ready.",
            PrefillText.afterWait(app.user.value),
        )
        assertFalse(app.user.value?.startingPoint?.keepsWaiting == true)
        assertFalse(app.user.value!!.asksOrFillsFromTweets)
        signIn(mapOf("prefill_consent" to JsonPrimitive("yes"), "prefill_refused" to JsonPrimitive("nothing_found")))
        assertEquals(
            "Loore did not find your tweets in the Community Archive. To bring them in, upload your X archive on the Import page.",
            PrefillText.afterWait(app.user.value),
        )
        signIn(mapOf("prefill_consent" to JsonPrimitive("no"), "prefill_refused" to JsonPrimitive("nothing_found")))
        assertNull(PrefillText.afterWait(app.user.value))
        signIn(mapOf("starting_point" to buildJsonObject { put("status", "failed") }))
        assertEquals(PrefillText.FAILED_LINE, PrefillText.afterWait(app.user.value))
    }

    /** What the step before Home shows: the question about the tweets, the wait after a Yes, or the looking line. */
    @Test
    fun theStepBeforeHome() = test {
        signIn(mapOf("prefill_offer" to offer("ask", "tweets")))
        assertTrue(app.user.value!!.asksOrFillsFromTweets)
        signIn(mapOf("starting_point" to buildJsonObject { put("status", "preparing") }))
        assertTrue(app.user.value!!.asksOrFillsFromTweets)
        signIn(mapOf("prefill_offer" to offer("checking")))
        assertFalse(app.user.value!!.asksOrFillsFromTweets)
        assertTrue(app.user.value!!.prefillOffer!!.checking)
        // Looking reads the user again until the server no longer says "checking".
        var reads = 0
        backend.stub {
            reads += 1
            val offer = if (reads < 2) ""","prefill_offer":{"state":"checking"}""" else ""
            json(200, """{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"twitter_login":true$offer}}""")
        }
        val started = System.currentTimeMillis()
        LookingForTweets.run(app)
        assertEquals(2, reads)
        assertTrue("every 2 s", System.currentTimeMillis() - started >= 2 * LookingForTweets.POLL_MS)
        assertNull(app.user.value!!.prefillOffer)
        signIn()
        assertFalse(app.user.value!!.asksOrFillsFromTweets)
    }

    /** Peter, 2026-12-15: the prepared account's sentence is the web's (`PreparedAccountNotice.test.js`). */
    @Test
    fun thePreparedNoticeIsTheWebsText() {
        val rest = "so that you begin with your own words. No other user can read them. If you do not want them, " +
            "\"Delete all my content\" on the Account page removes them."
        assertEquals(
            "Loore started your account from your public tweets and drafted a profile and a list of intentions " +
                "from them, $rest",
            PrefillText.preparedNotice(org.loore.core.model.PreparedNotice(profile = true, intentions = true)),
        )
        assertEquals(
            "Loore started your account from your public tweets and drafted a profile from them, $rest",
            PrefillText.preparedNotice(org.loore.core.model.PreparedNotice(profile = true)),
        )
        assertEquals(
            "Loore started your account from your public tweets, $rest",
            PrefillText.preparedNotice(org.loore.core.model.PreparedNotice()),
        )
        assertEquals("Account", PrefillText.PREPARED_LINK)
        assertEquals("Got it", PrefillText.PREPARED_DISMISS)
    }

    /** The user carries the notice; Home shows it once on this phone, per account, and tells the server. */
    @Test
    fun thePreparedNoticeIsShownOnceAndTellsTheServer() = test {
        backend.stub { json(200, """{"user":{"id":5,"username":"seowriter","approved":true}}""") }
        signIn(mapOf("prepared_account_notice" to buildJsonObject { put("profile", true); put("intentions", false) }))
        assertEquals(org.loore.core.model.PreparedNotice(profile = true), app.user.value?.preparedAccountNotice)
        assertFalse(PreparedAccountNotice.seenHere(5, prefs))
        assertEquals(org.loore.core.model.PreparedNotice(profile = true), PreparedAccountNotice.decide(app))
        assertTrue(PreparedAccountNotice.seenHere(5, prefs))
        assertFalse(PreparedAccountNotice.seenHere(8, prefs))
        assertNull("once", PreparedAccountNotice.decide(app))
        PreparedAccountNotice.tellServer(app)
        assertEquals("POST /api/dashboard/prepared-notice", calls.last())
        signIn()
        assertNull(app.user.value?.preparedAccountNotice)
        backend.stub { json(500, "{}") }
        PreparedAccountNotice.tellServer(app) // offline or refused: nothing thrown
    }

    /** A.202: the empty-account notice is shown once on this phone, per account, and tells the server. */
    @Test
    fun theEmptyNoticeIsShownOnceAndTellsTheServer() = test {
        // A truly empty account: the user read again still says so.
        val empty = """{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"timezone":"UTC","empty_account_notice":true}}"""
        backend.stub { r -> if (r.path == "/api/dashboard/") json(200, empty) else json(200, """{"user":{"id":5,"username":"seowriter","approved":true}}""") }
        signIn(mapOf("empty_account_notice" to JsonPrimitive(true)))
        assertFalse(EmptyAccountNotice.seenHere(5, prefs))
        assertEquals(true, EmptyAccountNotice.decide(app))
        assertEquals("read again before it is shown", listOf("GET /api/dashboard/"), calls)
        // Decided while the Terms (or another modal) are showing: not marked, server not told.
        assertFalse(EmptyAccountNotice.seenHere(5, prefs))
        assertFalse(calls.contains("POST /api/dashboard/empty-notice"))
        // Presented: marked and told, once.
        EmptyAccountNotice.present(app)
        EmptyAccountNotice.present(app)
        assertTrue(EmptyAccountNotice.seenHere(5, prefs))
        assertEquals(1, calls.count { it == "POST /api/dashboard/empty-notice" })
        assertFalse(EmptyAccountNotice.seenHere(8, prefs))
        assertEquals("Home built again before the user is read again", false, EmptyAccountNotice.decide(app))
        assertEquals("seen: not read again", 1, calls.count { it == "GET /api/dashboard/" })
        signIn()
        assertEquals("the server does not say so", false, EmptyAccountNotice.decide(app))
        assertEquals("nothing to read again", 1, calls.count { it == "GET /api/dashboard/" })
        backend.stub { json(500, "{}") }
        EmptyAccountNotice.tellServer(app) // offline or refused: nothing thrown
    }

    /**
     * Peter, 17 December 2026: "the card's text is good, but it should be a
     * modal". The dialog keeps the card's words (its title and its text),
     * offers Import and Not now, and waits while another modal of the app is
     * on screen: the Terms, the Updates sheet, a signed-in page's sheet.
     */
    @Test
    fun theEmptyNoticeDialogKeepsTheWordsAndWaitsForOtherModals() {
        assertEquals("Your Loore is new and empty.", PrefillText.EMPTY_NOTICE_TITLE)
        assertEquals(
            "You can bring what you have already written: an export of your ChatGPT or Claude conversations, " +
                "your X archive, or notes as Markdown, Word or PDF.",
            PrefillText.EMPTY_NOTICE_BODY,
        )
        assertEquals(PrefillText.EMPTY_NOTICE_TITLE + " " + PrefillText.EMPTY_NOTICE_BODY, PrefillText.EMPTY_NOTICE)
        assertEquals("Import", PrefillText.EMPTY_NOTICE_LINK)
        assertEquals("Not now", PrefillText.EMPTY_NOTICE_NOT_NOW)
        val user = CurrentUser(id = 5, approved = true, termsUpToDate = true, emptyAccountNotice = true)
        assertFalse("nothing else on screen", EmptyAccountNotice.waits(Phase.SignedIn, user, null, null))
        assertTrue("the Terms first", EmptyAccountNotice.waits(Phase.SignedIn, user.copy(termsUpToDate = false), null, null))
        assertTrue("the Updates sheet first", EmptyAccountNotice.waits(Phase.SignedIn, user, UpdatesPayload(), null))
        val admin = WebPresentation("https://loore.test/admin", WebPresentation.Kind.AUTHENTICATED, "Admin")
        assertTrue("a signed-in page's sheet first", EmptyAccountNotice.waits(Phase.SignedIn, user, null, admin))
        val outside = WebPresentation("https://loore.test/terms", WebPresentation.Kind.BROWSER)
        assertFalse("a page in the browser leaves the app", EmptyAccountNotice.waits(Phase.SignedIn, user, null, outside))
    }

    /**
     * Review of PR 920: the person answers the first question, writes a reply
     * and goes to Home. The user the app held still said the account was
     * empty; Home reads it again and shows nothing.
     */
    @Test
    fun afterTheFirstAnswerAndAReplyHomeSaysNothing() = test {
        val question = """{"text":"Q?","pending":true}"""
        val running = """{"state":"running","days":14,"source":"signup","question":$question}"""
        app.useForTesting(
            CurrentUser.from(
                org.loore.core.json.LooreJson.parseObject(
                    """{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"timezone":"UTC",
                       "empty_account_notice":true,"has_own_entries":false,"free_period":$running}""",
                ),
            ),
        )
        var wrote = false
        backend.stub { r ->
            when (r.call) {
                "POST /api/free-period/reflection" -> json(
                    201,
                    """{"created":true,"question_node_id":12,"free_period":{"state":"running","days":14,"source":"signup","question":{"text":"Q?","node_id":12,"pending":false}}}""",
                )
                "POST /api/nodes/" -> {
                    wrote = true
                    json(201, """{"id":13,"privacy_level":"private"}""")
                }
                "GET /api/dashboard/" ->
                    json(200, """{"user":{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,"timezone":"UTC","empty_account_notice":${!wrote}}}""")
                else -> json(404, """{"error":"No draft"}""")
            }
        }
        FirstQuestionModel(app).reflect(byVoice = false, org.loore.core.nav.AppRoute.TextMode())
        assertTrue(app.user.value!!.firstQuestionWaits)
        assertTrue("the app still holds the old answer", app.user.value!!.emptyAccountNotice)
        val reply = NodeFormModel(NodeFormConfig(parentId = 12), app, scope)
        reply.start()
        reply.content = "My first answer."
        reply.submit()
        assertTrue(eventually { wrote })
        assertTrue("answered: Home's cards open as always", eventually { !app.user.value!!.firstQuestionWaits })
        assertEquals("What's on your mind?", app.user.value!!.homeQuestion)
        assertEquals("Home: no notice", false, EmptyAccountNotice.decide(app))
        assertFalse(EmptyAccountNotice.seenHere(5, prefs))
        assertFalse(calls.contains("POST /api/dashboard/empty-notice"))
        assertFalse(app.user.value!!.emptyAccountNotice)
    }
}
