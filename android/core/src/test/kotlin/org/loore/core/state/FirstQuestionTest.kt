package org.loore.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.feature.EmptyAccountNotice
import org.loore.core.feature.FirstQuestionModel
import org.loore.core.feature.FreePeriodStartModel
import org.loore.core.feature.PrefillText
import org.loore.core.feature.WelcomeText
import org.loore.core.json.LooreJson
import org.loore.core.json.string
import org.loore.core.model.CurrentUser
import org.loore.core.model.FirstQuestionText
import org.loore.core.model.FreePeriodState
import org.loore.core.model.FreePeriodText
import org.loore.core.nav.AppRoute
import org.loore.core.text.TermsText
import org.loore.core.voice.VoiceScreenModel

/**
 * A person without an invitation (PR 883; Peter, 2026-12-11): the start
 * dialog right after the terms in words without a letter, then, once the
 * period runs, the usual Home, which asks the question Loore prepares for
 * them until they have written something (Peter, 2026-12-22). Ports of the
 * iPhone's `FreePeriodTests` for it.
 */
class FirstQuestionTest : StubbedAppTest() {
    private val lead = "What brought you here, at this point in your life?"
    private val question = "$lead Take a moment to look back at the choices you made, and at the lucky and " +
        "unlucky events without which you would not be here now."
    private val mp3 = "\"/api/free-period/question.mp3?v=abc\""

    private fun uninvited(
        state: String = "not_started", pending: Boolean = false, nodeId: String = "null", audio: String = "null",
        leadJSON: String = "\"$lead\"",
    ) =
        """{"state": "$state", "days": 14, "source": "signup", "ending_soon": false,
           "question": {"text": "$question", "lead": $leadJSON, "audio": $audio, "node_id": $nodeId, "pending": $pending}}"""

    private fun userJSON(freePeriod: String?, terms: Boolean = true, wrote: Boolean? = false, more: String = "") =
        """{"id": 5, "username": "seowriter", "approved": true, "terms_up_to_date": $terms, "payments_enabled": true,
           "subscription": {"status": "none", "state": "${if (freePeriod?.contains("running") == true) "set_by_hand" else "none"}",
                            "plan_set_by_hand": ${freePeriod?.contains("running") == true}},
           "voice_mode_enabled": true, "timezone": "UTC", "has_own_entries": $wrote, "free_period": ${freePeriod ?: "null"}$more}"""

    private fun user(freePeriod: String?, wrote: Boolean? = false, more: String = "") =
        CurrentUser.from(LooreJson.parseObject(userJSON(freePeriod, wrote = wrote, more = more)))

    /** A person without an invitation inside their period, as the server answers it. */
    private fun started(pending: Boolean = true, nodeId: String = "null", audio: String = mp3, wrote: Boolean? = false, more: String = "") =
        user(uninvited(state = "running", pending = pending, nodeId = nodeId, audio = audio), wrote, more)

    private fun screen(user: CurrentUser?) = Gates.rootScreen(Phase.SignedIn, user)

    @Test
    fun aNewAccountGetsTheDialogRightAfterTheTerms() = test {
        // The first who-am-I: terms not accepted, nothing offered yet: the not-let-in screen under the terms.
        var accepted = false
        backend.stub { r ->
            when (r.path) {
                "/api/terms/accept" -> {
                    accepted = true
                    json(200, """{"message": "ok"}""")
                }
                "/api/dashboard/" -> json(200, """{"user": ${userJSON(if (accepted) uninvited() else null, terms = accepted)}}""")
                else -> json(200, "{}")
            }
        }
        app.loadUser()
        assertTrue(app.needsTerms)
        assertEquals(RootScreen.NO_SUBSCRIPTION, screen(app.user.value))
        app.acceptTerms()
        // "I Agree" names the Terms it showed; the server records only its current version (#440).
        assertEquals(TermsText.VERSION, backend.body("POST /api/terms/accept")?.string("version"))
        // Read again after the terms: the dialog, not the not-let-in screen.
        assertEquals(2, calls.count { it == "GET /api/dashboard/" })
        assertFalse(app.needsTerms)
        assertEquals(RootScreen.FREE_PERIOD_START, screen(app.user.value))
        assertTrue(app.user.value?.freePeriod?.uninvited == true)
    }

    @Test
    fun anUninvitedPersonGetsTheDialogInWordsWithoutALetter() {
        val u = user(uninvited())
        val period = u.freePeriod!!
        assertTrue(period.uninvited)
        assertTrue(u.freePeriodNotStarted)
        assertEquals(question, period.question?.text)
        assertEquals(RootScreen.FREE_PERIOD_START, screen(u))
        // An invited person's period has no source from older servers, and no question.
        val invited = CurrentUser.from(LooreJson.parseObject("""{"id": 5, "approved": true, "free_period": {"state": "not_started"}}"""))
        assertFalse(invited.freePeriod!!.uninvited)
        assertNull(invited.freePeriod?.question)
        // An odd question never fails the user.
        val odd = CurrentUser.from(
            LooreJson.parseObject("""{"id": 5, "free_period": {"state": "not_started", "days": 14, "source": "signup", "question": 7}}"""),
        )
        assertTrue(odd.freePeriod!!.uninvited)
        assertNull(odd.freePeriod?.question)

        app.useForTesting(u)
        val model = FreePeriodStartModel(app)
        assertEquals("Your free period has not started.", model.title)
        assertEquals("Loore opens when you start it: 14 days of everything, with no card.", model.body)
        assertEquals("\"Not now\" keeps you here. Loore asks again the next time you open the app.", model.note)
        assertEquals("Your account is ready. Loore opens when you start your free period: ", FreePeriodText.introLead(true))
        for (text in listOf(FreePeriodText.introLead(true), model.note, model.title, model.body)) {
            val lower = text.lowercase()
            assertFalse(text, lower.contains("letter"))
            assertFalse(text, lower.contains("first reflection"))
            assertFalse(text, lower.contains("invitation"))
            assertFalse(text, lower.contains("browser"))
        }
        assertEquals(FreePeriodText.INTRO_LEAD, FreePeriodText.introLead(false))
        // An invited person keeps the letter's words.
        app.useForTesting(user("""{"state": "not_started", "days": 14, "source": "cohort"}"""))
        assertEquals(FreePeriodText.SCREEN_MESSAGE, model.title)
        assertEquals(FreePeriodText.NOT_NOW_NOTE, model.note)
    }

    /**
     * Peter, 2026-12-22: "Normal Loore home page should be displayed, with
     * this text inside the reflection. Possibly the first part of it also
     * displayed directly as text on the homepage?"
     */
    @Test
    fun afterTheStartTheUsualHomeAsksTheQuestionsFirstSentence() {
        val u = started()
        assertEquals(RootScreen.TABS, screen(u))
        assertEquals(lead, u.homeQuestion)
        assertTrue(u.firstQuestionWaits)
        assertEquals("not approved: the waiting list", RootScreen.WAITLIST, screen(u.copy(approved = false)))
        // The welcome card asks the same sentence.
        assertEquals(lead, WelcomeText.firstEntryPrompt(u.freePeriod))
        assertEquals(WelcomeText.WELCOME_QUESTION, WelcomeText.firstEntryPrompt(null))
        assertEquals(WelcomeText.WELCOME_QUESTION, WelcomeText.firstEntryPrompt(FreePeriodState(state = "running", source = "cohort")))
        // A server without the first sentence: the whole question.
        assertEquals(question, user(uninvited(state = "running", pending = true, leadJSON = "null")).homeQuestion)
    }

    @Test
    fun theQuestionWaitsUntilThePersonHasWrittenSomething() {
        // Its thread was opened and left unanswered: that one opens again.
        assertTrue(started(pending = false, nodeId = "12").firstQuestionWaits)
        // Skipped in an older app, or no AI on the account: Home still asks it, its cards open as always.
        val skipped = started(pending = false)
        assertFalse(skipped.firstQuestionWaits)
        assertEquals(lead, skipped.homeQuestion)
        // Once they have written something, the everyday Home.
        for (wrote in listOf(started(wrote = true), started(pending = false, nodeId = "12", wrote = true))) {
            assertFalse(wrote.firstQuestionWaits)
            assertEquals("What's on your mind?", wrote.homeQuestion)
        }
        // The thread was opened, then the account was set to No AI: the cards do what they always do.
        assertFalse(started(pending = false, nodeId = "12", more = """, "default_ai_usage": "none"""").firstQuestionWaits)
        assertTrue(started(pending = false, nodeId = "12", more = """, "default_ai_usage": "chat"""").firstQuestionWaits)
        // Not started, an invited person, or a server that does not say whether they have written.
        assertFalse(user(uninvited(pending = true)).firstQuestionWaits)
        assertFalse(user("""{"state": "running", "days": 14, "source": "cohort"}""").firstQuestionWaits)
        assertFalse(started(wrote = null).firstQuestionWaits)
        assertEquals("What's on your mind?", started(wrote = null).homeQuestion)
    }

    /**
     * A.202: whether to fill the account from the person's public tweets, and
     * the wait after a Yes, come before Home; what the wait left to say is on it.
     */
    @Test
    fun theTweetsStepComesBeforeHomeAndHomeSaysWhatTheWaitLeft() {
        for (before in listOf(
            """, "prefill_offer": {"state": "ask", "kind": "tweets"}""",
            """, "prefill_offer": {"state": "checking"}""",
            """, "prefill_consent": "yes", "starting_point": {"status": "preparing", "kind": "tweets"}""",
        )) {
            assertEquals(before, RootScreen.STEP_BEFORE_HOME, screen(started(more = before)))
            assertEquals(before, RootScreen.TABS, screen(started(pending = false, nodeId = "12", more = before)))
            // A later Yes on Account holds nobody up who has written something.
            assertEquals(before, RootScreen.TABS, screen(started(wrote = true, more = before)))
        }
        val over = """, "prefill_consent": "yes", "starting_point": {"status": "ready", "kind": "tweets", "profile_later": true}"""
        assertEquals(RootScreen.TABS, screen(started(more = over)))
        assertEquals(PrefillText.PROFILE_LATER, FirstQuestionModel.afterWait(started(more = over)))
        assertNull(FirstQuestionModel.afterWait(started(wrote = true, more = over)))
        assertNull(FirstQuestionModel.afterWait(started()))
    }

    /** Peter, 2026-12-22: "Only one click should be needed". The screen's button and the dialog's are the same press. */
    @Test
    fun theButtonSaysStartingWhileThePressIsAnswered() {
        assertEquals("Start the 14 days", FreePeriodText.startButton(14, starting = false))
        assertEquals("Starting…", FreePeriodText.startButton(14, starting = true))
    }

    /** The empty-account notice does not open over the Home the person lands on right after the start; at the next visit it does. */
    @Test
    fun theEmptyNoticeWaitsForTheVisitAfterTheStart() = test {
        app.useForTesting(user(uninvited()))
        val running = uninvited(state = "running", pending = true)
        backend.stub { r ->
            if (r.path == "/api/free-period/start") {
                json(200, """{"free_period": $running, "started": true}""")
            } else {
                json(200, """{"user": ${userJSON(running, more = """, "empty_account_notice": true""")}}""")
            }
        }
        FreePeriodStartModel(app).start()
        assertTrue(app.user.value!!.emptyAccountNotice)
        assertNull("not decided on this visit", EmptyAccountNotice.decide(app))
        assertEquals(true, EmptyAccountNotice.decide(app))
    }

    private fun serveQuestion(voicePath: String = "/voice?resume=12&parent=12", audio: String = mp3) {
        val opened = uninvited(state = "running", nodeId = "12", audio = audio)
        backend.stub { r ->
            if (r.call == "POST /api/free-period/reflection") {
                json(
                    201,
                    """{"created": true, "reflection_node_id": 11, "question_node_id": 12, "mode": "voice",
                       "open": {"text": "/node/12", "voice": "$voicePath"}, "free_period": $opened}""",
                )
            } else {
                json(500, """{"error": "unexpected"}""")
            }
        }
    }

    private val opened: List<AppRoute> get() = app.router.paths.value.values.flatten()

    @Test
    fun voiceOnHomeOpensTheThreadAndPlaysTheQuestionAsAReply() = test {
        app.useForTesting(started())
        serveQuestion()
        val model = FirstQuestionModel(app)
        model.reflect(byVoice = true, AppRoute.Voice())
        assertEquals(listOf("POST /api/free-period/reflection"), calls)
        assertEquals("voice", body("POST /api/free-period/reflection")?.string("mode"))
        assertEquals(FirstQuestionModel.State(), model.state.value)
        assertEquals(listOf<AppRoute>(AppRoute.Voice(parentId = 12, resumeLLMId = 12)), opened)
        // Its thread is known; until they write, Home opens that one again.
        val period = app.user.value?.freePeriod
        assertEquals(12, period?.question?.nodeId)
        assertFalse(period!!.questionPending)
        assertTrue(app.user.value!!.firstQuestionWaits)
        // Loore says the question, so Voice writes nothing of it; under a later message, the everyday words.
        assertNull(VoiceScreenModel.prompt(period.question, 12, spoken = true))
        assertEquals("What's on your mind?", VoiceScreenModel.prompt(period.question, 40, spoken = false))
        assertEquals("What's on your mind?", VoiceScreenModel.prompt(null, null, spoken = false))
    }

    @Test
    fun withoutItsAudioVoiceOpensAtTheRecordButtonUnderTheWrittenQuestion() = test {
        app.useForTesting(started(audio = "null"))
        serveQuestion(voicePath = "/voice?parent=12", audio = "null")
        FirstQuestionModel(app).reflect(byVoice = true, AppRoute.Voice())
        assertEquals(listOf<AppRoute>(AppRoute.Voice(parentId = 12)), opened)
        assertEquals(question, VoiceScreenModel.prompt(app.user.value?.freePeriod?.question, 12, spoken = false))
    }

    @Test
    fun textOnHomeOpensTheThreadAtTheQuestion() = test {
        app.useForTesting(started())
        serveQuestion()
        FirstQuestionModel(app).reflect(byVoice = false, AppRoute.TextMode())
        assertEquals("text", body("POST /api/free-period/reflection")?.string("mode"))
        assertEquals(listOf<AppRoute>(AppRoute.Thread(12)), opened)
    }

    @Test
    fun onceSomethingIsWrittenTheCardsOpenAsAlways() = test {
        app.useForTesting(started())
        serveQuestion()
        app.markHasOwnEntries()
        assertEquals("What's on your mind?", app.user.value?.homeQuestion)
        FirstQuestionModel(app).reflect(byVoice = false, AppRoute.TextMode())
        assertTrue(calls.isEmpty())
        assertEquals(listOf<AppRoute>(AppRoute.TextMode()), opened)
    }

    @Test
    fun aRefusalIsSaidOnHome() = test {
        app.useForTesting(started())
        backend.stub { json(403, """{"error": "Your account is set to No AI, so Loore can't hold this conversation.", "code": "ai_usage_none"}""") }
        val model = FirstQuestionModel(app)
        model.reflect(byVoice = false, AppRoute.TextMode())
        assertEquals("Your account is set to No AI, so Loore can't hold this conversation.", model.state.value.error)
        assertTrue(opened.isEmpty())
        backend.stub { json(500, "not json") }
        model.reflect(byVoice = false, AppRoute.TextMode())
        assertEquals(FirstQuestionText.OPEN_FAILED, model.state.value.error)
        assertFalse(model.state.value.opening)
    }
}
