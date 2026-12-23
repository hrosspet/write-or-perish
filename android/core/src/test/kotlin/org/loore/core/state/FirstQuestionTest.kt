package org.loore.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.feature.FirstQuestionModel
import org.loore.core.feature.FreePeriodStartModel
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
 * period runs, the question Loore prepares for them, until they answer or
 * skip it. Ports of the iPhone's `FreePeriodTests` for it.
 */
class FirstQuestionTest : StubbedAppTest() {
    private val question = "What would you like to understand better about your life right now?"

    private fun uninvited(state: String = "not_started", pending: Boolean = false, nodeId: String = "null", audio: String = "null") =
        """{"state": "$state", "days": 14, "source": "signup", "ending_soon": false,
           "question": {"text": "$question", "audio": $audio, "node_id": $nodeId, "pending": $pending}}"""

    private fun userJSON(freePeriod: String?, terms: Boolean = true) =
        """{"id": 5, "username": "seowriter", "approved": true, "terms_up_to_date": $terms, "payments_enabled": true,
           "subscription": {"status": "none", "state": "${if (freePeriod?.contains("running") == true) "set_by_hand" else "none"}",
                            "plan_set_by_hand": ${freePeriod?.contains("running") == true}},
           "voice_mode_enabled": true, "timezone": "UTC", "free_period": ${freePeriod ?: "null"}}"""

    private fun user(freePeriod: String?) = CurrentUser.from(LooreJson.parseObject(userJSON(freePeriod)))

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

    @Test
    fun onceStartedTheQuestionComesFirstUntilAnsweredOrSkipped() {
        val pending = user(uninvited(state = "running", pending = true, audio = "\"/api/free-period/question.mp3?v=abc\""))
        assertEquals(RootScreen.FIRST_QUESTION, screen(pending))
        assertTrue(pending.freePeriod!!.question!!.hasAudio)
        // Answered or skipped (the server's pending false), No AI (the same), not started, ended, or an invited person: no question screen.
        assertEquals(RootScreen.TABS, screen(user(uninvited(state = "running"))))
        assertEquals(RootScreen.FREE_PERIOD_START, screen(user(uninvited(pending = true))))
        assertTrue(screen(user(uninvited(state = "ended", pending = true))) != RootScreen.FIRST_QUESTION)
        assertEquals(RootScreen.TABS, screen(user("""{"state": "running", "days": 14, "source": "cohort"}""")))
        assertEquals("not approved: the waiting list", RootScreen.WAITLIST, Gates.rootScreen(Phase.SignedIn, pending.copy(approved = false)))
        // The welcome card asks the same question.
        assertEquals(question, WelcomeText.firstEntryPrompt(pending.freePeriod))
        assertEquals(WelcomeText.WELCOME_QUESTION, WelcomeText.firstEntryPrompt(null))
        assertEquals(WelcomeText.WELCOME_QUESTION, WelcomeText.firstEntryPrompt(FreePeriodState(state = "running", source = "cohort")))
    }

    private fun serveQuestion() {
        val answered = uninvited(state = "running", nodeId = "12")
        val skipped = uninvited(state = "running")
        backend.stub { r ->
            when (r.call) {
                "POST /api/free-period/reflection" -> backend.json(
                    201,
                    """{"created": true, "reflection_node_id": 11, "question_node_id": 12, "mode": "voice",
                       "open": {"text": "/node/12", "voice": "/voice?parent=12"}, "free_period": $answered}""",
                )
                "POST /api/free-period/question/dismiss" -> json(200, """{"free_period": $skipped}""")
                else -> json(500, """{"error": "unexpected"}""")
            }
        }
    }

    private val opened: List<AppRoute> get() = app.router.paths.value.values.flatten()

    @Test
    fun answeringByVoiceMakesTheThreadAndOpensVoiceUnderTheQuestion() = test {
        app.useForTesting(user(uninvited(state = "running", pending = true)))
        serveQuestion()
        val model = FirstQuestionModel(app)
        model.answer(byVoice = true)
        assertEquals(listOf("POST /api/free-period/reflection"), calls)
        assertEquals("voice", body("POST /api/free-period/reflection")?.string("mode"))
        assertNull(model.state.value.error)
        assertTrue(screen(app.user.value) != RootScreen.FIRST_QUESTION)
        assertEquals(12, app.user.value?.freePeriod?.question?.nodeId)
        assertTrue(AppRoute.Voice(parentId = 12) in opened)
        // Voice under the question shows it; anywhere else, the everyday words.
        assertEquals(question, VoiceScreenModel.prompt(app.user.value?.freePeriod?.question, 12))
        assertEquals("What's on your mind?", VoiceScreenModel.prompt(app.user.value?.freePeriod?.question, 40))
        assertEquals("What's on your mind?", VoiceScreenModel.prompt(null, null))
    }

    @Test
    fun answeringInTextOpensTheThreadAtTheQuestion() = test {
        app.useForTesting(user(uninvited(state = "running", pending = true)))
        serveQuestion()
        FirstQuestionModel(app).answer(byVoice = false)
        assertEquals("text", body("POST /api/free-period/reflection")?.string("mode"))
        assertTrue(AppRoute.Thread(12) in opened)
        assertEquals(RootScreen.TABS, screen(app.user.value))
    }

    @Test
    fun notNowSkipsTheQuestionAndOpensTheApp() = test {
        app.useForTesting(user(uninvited(state = "running", pending = true)))
        serveQuestion()
        FirstQuestionModel(app).skip()
        assertEquals(listOf("POST /api/free-period/question/dismiss"), calls)
        assertEquals("{}", backend.seen.single().body)
        assertEquals(RootScreen.TABS, screen(app.user.value))
        assertTrue(opened.isEmpty())
    }

    @Test
    fun aRefusalIsSaidOnTheScreen() = test {
        app.useForTesting(user(uninvited(state = "running", pending = true)))
        backend.stub { json(403, """{"error": "Your account is set to No AI, so Loore can't hold this conversation.", "code": "ai_usage_none"}""") }
        val model = FirstQuestionModel(app)
        model.answer(byVoice = false)
        assertEquals("Your account is set to No AI, so Loore can't hold this conversation.", model.state.value.error)
        assertEquals(RootScreen.FIRST_QUESTION, screen(app.user.value))
        backend.stub { json(500, "not json") }
        model.skip()
        assertEquals(FirstQuestionText.OPEN_FAILED, model.state.value.error)
        assertNull(model.state.value.busy)
    }

    @Test
    fun theQuestionScreensWordsAreTheWebsAndNameNoBrowserOrPrice() {
        assertEquals("Answer by voice", FirstQuestionText.ANSWER_BY_VOICE)
        assertEquals("Answer in text", FirstQuestionText.ANSWER_IN_TEXT)
        assertEquals("It is private unless you share it.", FirstQuestionText.PRIVATE_NOTE)
        assertEquals("Not now", FirstQuestionText.NOT_NOW)
        assertEquals("Listen to the question", FirstQuestionText.LISTEN)
        for (text in FirstQuestionText.all) {
            val lower = text.lowercase()
            for (word in listOf("$", "usd", "http", "loore.org", "browser", "subscribe", "price", "card")) {
                assertFalse("$text mentions $word", lower.contains(word))
            }
        }
    }
}
