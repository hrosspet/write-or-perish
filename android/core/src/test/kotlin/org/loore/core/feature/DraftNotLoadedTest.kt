package org.loore.core.feature

import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.audio.DictationController
import org.loore.core.audio.FakeDictationPlatform
import org.loore.core.audio.FakePermissions
import org.loore.core.audio.FakeStreams
import org.loore.core.model.AIUsage
import org.loore.core.model.PrivacyLevel
import org.loore.core.voice.FakeRecorder
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

private const val ASK = "GET /api/drafts/"

/**
 * A draft that comes in late, or not at all (#1024, #1014; port of the web's `NodeForm.draftNotLoaded.test.js`): the
 * form says so and asks again, and what was begun meanwhile stays beside it.
 */
class DraftNotLoadedTest : DraftFormsTest() {
    private val NodeFormModel.notChecked get() = drafts.state.value.notChecked
    private val asked get() = calls.count { it == ASK }

    /** The answer to the question for the draft waits until this is counted down. */
    private fun slowOpening(): CountDownLatch {
        val through = CountDownLatch(1)
        server.instead[ASK] = { r ->
            through.await(10, TimeUnit.SECONDS)
            server.now(r)
        }
        return through
    }

    @Test
    fun withoutAnAnswerItSaysSoAsksAgainAndShowsTheDraftInTheEmptyForm() = test {
        for (place in places) {
            server.left("Yesterday.", place.name)
            server.instead[ASK] = { server.noAnswer() }
            val form = open(place, againMs = 20)
            assertTrue("$place", form.notChecked)
            assertEquals(place.start, form.content)
            assertFalse(form.hasDraft)
            assertTrue(eventually { asked >= 3 })
            assertTrue(form.notChecked)
            server.instead.clear()
            becomes("Yesterday.", place) { form.content }
            assertFalse(form.notChecked)
            assertTrue(form.hasDraft)
            assertNull(form.older)
            assertEquals(listOf("Yesterday."), server.texts(place.name))
            form.close()
            server.drafts.clear()
            backend.seen.clear()
        }
    }

    /** After 3 seconds, 6, 12, 24, and from then on every 30. */
    @Test
    fun itWaitsTwiceAsLongEachTime() = test {
        val times = CopyOnWriteArrayList<Long>()
        server.instead[ASK] = {
            times += System.nanoTime() / 1_000_000
            json(503, "{}")
        }
        val form = open(newEntry, againMs = 30)
        assertTrue(eventually { times.size >= 5 })
        form.close()
        val pauses = times.zipWithNext { a, b -> b - a }
        for ((n, least) in listOf(30, 60, 120, 240).withIndex()) assertTrue("$pauses", pauses[n] >= least - 5)
        assertEquals(30_000L, DraftAutosaver.LONGEST_RETRY_MS)
    }

    @Test
    fun whatIsTypedMeanwhileIsADraftOfItsOwnAndBothAreThereInTheEnd() = test {
        for (place in places) {
            server.left("Yesterday.", place.name)
            server.instead[ASK] = { server.noAnswer() }
            val form = open(place, againMs = 100)
            form.type("Today.")
            form.drafts.flush()
            assertEquals("$place", listOf("Today.", "Yesterday."), server.texts(place.name))
            server.instead.clear()
            becomes("Yesterday.", place) { form.older }
            assertFalse(form.notChecked)
            assertEquals("Today.", form.content)
            assertFalse("it is there to copy from", form.canUseOlderDraft)
            form.type("Today. More.")
            form.drafts.flush()
            assertEquals("$place", listOf("Today. More.", "Yesterday."), server.texts(place.name))
            form.close()
            server.drafts.clear()
        }
    }

    @Test
    fun typedBeforeTheDraftIsInItIsOfferedBelowAndNotPutOverIt() = test {
        server.left("Yesterday.")
        val draftIsIn = slowOpening()
        val form = form(newEntry.config)
        val opening = scope.launch { form.start() }
        assertTrue(eventually { asked == 1 })
        form.type("Today.")
        draftIsIn.countDown()
        opening.join()
        assertEquals("Today." to "Yesterday.", form.content to form.older)
    }

    /** Emptied again before the draft is in, nothing was begun: the draft is the form's text. */
    @Test
    fun typedAndEmptiedBeforeTheDraftIsInItComesIntoTheBox() = test {
        server.left("Yesterday.")
        val draftIsIn = slowOpening()
        val form = form(newEntry.config)
        val opening = scope.launch { form.start() }
        assertTrue(eventually { asked == 1 })
        form.type("T")
        form.type("")
        draftIsIn.countDown()
        opening.join()
        assertEquals("Yesterday." to null, form.content to form.older)
    }

    @Test
    fun sendPressedBeforeTheDraftIsInDoesNotTakeItsText() = test {
        for (place in listOf(edit, newEntry)) {
            server.left("Yesterday.", place.name)
            val draftIsIn = slowOpening()
            val form = form(place.config)
            val opening = scope.launch { form.start() }
            assertTrue(eventually { asked == 1 })
            if (place.start.isEmpty()) form.type("Today.")
            val text = form.content
            val answer = send(form)
            draftIsIn.countDown()
            opening.join()
            assertEquals("$place", text to "Yesterday.", form.content to form.older)
            answer.reaches(form)
            assertEquals(1, went[form]?.size)
            assertEquals("$place", listOf("Yesterday."), server.texts(place.name))
            assertEquals(text, if (place.start.isEmpty()) server.entries.single().content else server.edits.single().field("content"))
            form.close()
            server.instead.clear()
            backend.seen.clear()
        }
    }

    // Record

    private fun dictating(place: Place): NodeFormModel {
        server.instead["POST /api/drafts/streaming/init"] = { json(201, """{"session_id":"s1"}""") }
        server.instead["POST /api/drafts/streaming/s1/finalize"] = { json(200, "{}") }
        val recorder = FakeRecorder(scope)
        val streams = FakeStreams()
        return form(place.config, makeDictation = {
            DictationController(
                app, FakeDictationPlatform { recorder }, scope, streams.opener,
                DictationController.Timings(tick = 0.01, statusPoll = 0.02, statusGiveUp = 5.0),
            )
        })
    }

    private suspend fun NodeFormModel.stop(text: String) {
        server.instead["GET /api/drafts/streaming/s1/status"] = { json(200, """{"streaming_status":"completed","content":"$text"}""") }
        server.left(text, session = "s1")
        dictationPressed(FakePermissions())
        assertTrue(eventually { !isRecording })
    }

    @Test
    fun recordPressedBeforeTheDraftIsInTheDraftIsOfferedAndNotPutIntoTheBox() = test {
        server.left("Yesterday.")
        val draftIsIn = slowOpening()
        val form = dictating(newEntry)
        val opening = scope.launch { form.start() }
        assertTrue(eventually { asked == 1 })
        form.dictationPressed(FakePermissions())
        assertTrue(eventually { form.dictation!!.state == DictationController.State.RECORDING })
        draftIsIn.countDown()
        opening.join()
        assertEquals("" to "Yesterday.", form.content to form.older)
        form.stop("Said aloud.")
        assertEquals("nor when the dictation is done", "Said aloud." to "Yesterday.", form.content to form.older)
        form.drafts.flush()
        assertEquals(listOf("Said aloud.", "Yesterday."), server.texts())
        send(form).reaches(form)
        assertEquals("Said aloud.", server.entries.single().content)
        assertEquals(listOf("Yesterday."), server.texts())
    }

    // When it asks

    @Test
    fun backOnlineItAsksAtOnceAndWithoutADraftTheLineGoes() = test {
        app.online.value = false
        server.isOffline = true
        val form = open(newEntry)
        assertTrue(form.notChecked)
        server.isOffline = false
        delay(50)
        assertTrue(form.notChecked)
        app.online.value = true
        becomes(false) { form.notChecked }
        assertEquals("", form.content)
    }

    /** The question that began before that fails afterwards. */
    @Test
    fun backOnlineWhileItStillAsksTheNextQuestionGoesAtOnce() = test {
        server.left("Yesterday.")
        app.online.value = false
        val fails = CountDownLatch(1)
        server.instead[ASK] = {
            fails.await(10, TimeUnit.SECONDS)
            json(503, "{}")
        }
        val form = form(newEntry.config)
        val opening = scope.launch { form.start() }
        assertTrue(eventually { asked == 1 })
        app.online.value = true
        server.instead.clear()
        fails.countDown()
        opening.join()
        becomes("Yesterday.") { form.content }
    }

    @Test
    fun aRefusalIsNoReasonToAskAgain() = test {
        server.instead[ASK] = { json(403, "{}") }
        val form = open(newEntry, againMs = 20)
        assertFalse(form.notChecked)
        aWhile()
        assertEquals(1, asked)
    }

    @Test
    fun aFormThatIsClosedStopsAsking() = test {
        server.instead[ASK] = { json(503, "{}") }
        val form = open(newEntry, againMs = 30)
        assertTrue(form.notChecked)
        form.close()
        val before = asked
        aWhile()
        assertEquals(before, asked)
    }

    @Test
    fun theLastLettersOfAClosedFormAreInBeforeTheNextFormAsks() = test {
        val first = open(newEntry)
        first.type("The last let")
        first.drafts.flush()
        server.instead["POST /api/drafts/"] = { r ->
            Thread.sleep(200)
            server.now(r)
        }
        first.type("The last letters.")
        first.close()
        val next = open(newEntry)
        assertEquals("The last letters.", next.content)
        assertNull(next.older)
        assertEquals(listOf("The last letters."), server.texts())
    }

    @Test
    fun itWaitsFiveSecondsAtMost() = test {
        val hangs = CountDownLatch(1)
        val first = open(newEntry)
        first.type("The last letters.")
        server.instead["POST /api/drafts/"] = { r ->
            hangs.await(15, TimeUnit.SECONDS)
            server.now(r)
        }
        first.close()
        server.left("Yesterday.")
        backend.seen.clear()
        val next = form(newEntry.config)
        val opening = scope.launch { next.start() }
        becomes("The last letters.") { next.content }
        delay(UnsavedDrafts.LONGEST_WAIT_MS - 1_000)
        assertEquals(0, asked)
        opening.join()
        assertEquals("Yesterday.", next.older)
        hangs.countDown()
        assertEquals(5_000L, UnsavedDrafts.LONGEST_WAIT_MS)
    }

    // A recording left behind

    @Test
    fun theDraftUnderARecordingLeftBehindIsOfferedWhereSomethingWasTyped() = test {
        for (typed in listOf("", "Today.")) {
            server.instead[ASK] = {
                json(
                    200,
                    """{"id":90,"content":"The first","version":"90-","session_id":"s9","has_stored_chunks":true,""" +
                        """"older_draft":{"id":1,"content":"Typed before.","version":"1-","updated_at":"2026-12-25T01:00:00Z"}}""",
                )
            }
            val form = form(newEntry.config)
            if (typed.isNotEmpty()) form.type(typed)
            form.start()
            assertEquals("Recover", form.offer?.goOn)
            assertEquals(typed.ifEmpty { "Typed before." }, form.content)
            assertEquals(if (typed.isEmpty()) null else "Typed before.", form.older)
            form.close()
        }
    }

    // A server from before

    /** Its next save would go over the draft, so both have to be in the box. */
    @Test
    fun atAnOlderServerTheDraftThatComesInLateGoesBeforeWhatWasTyped() = test {
        server.isOld = true
        for (place in listOf(newEntry, reply)) {
            server.left("Yesterday.", place.name)
            val draftIsIn = slowOpening()
            val form = form(place.config)
            val opening = scope.launch { form.start() }
            assertTrue(eventually { asked > 0 })
            form.type("Today.")
            draftIsIn.countDown()
            opening.join()
            assertEquals("$place", "Yesterday.\n\nToday.", form.content)
            assertNull(form.older)
            becomes(listOf("Yesterday.\n\nToday."), place) { server.texts(place.name) }
            form.close()
            server.drafts.clear()
            backend.seen.clear()
        }
    }

    /** It names the text of the form's own draft as another one than the form had when it asked. */
    @Test
    fun aTextDiscardedWhileTheFormAsksDoesNotComeBack() = test {
        server.isOld = true
        val asks = CountDownLatch(1)
        val saved = CountDownLatch(1)
        val answered = CountDownLatch(1)
        val discarded = CountDownLatch(1)
        server.instead[ASK] = { r ->
            asks.countDown()
            saved.await(10, TimeUnit.SECONDS)
            server.now(r).also {
                answered.countDown()
                discarded.await(10, TimeUnit.SECONDS)
            }
        }
        val form = form(newEntry.config)
        val opening = scope.launch { form.start() }
        assertTrue(eventually { asks.count == 0L })
        form.type("Today.")
        form.drafts.flush()
        saved.countDown()
        assertTrue(eventually { answered.count == 0L })
        form.discardDraft()
        becomes(emptyList()) { server.texts() }
        discarded.countDown()
        opening.join()
        assertEquals(2, asked)
        assertEquals("" to null, form.content to form.older)
    }

    /** What was chosen here before that was meant for what was typed: the stricter one counts for both. */
    @Test
    fun theDraftThatComesInLateIsNotOpenedByAChoiceMadeBefore() = test {
        server.isOld = true
        server.left("Yesterday.", privacy = "private")
        val draftIsIn = slowOpening()
        val form = form(newEntry.config)
        val opening = scope.launch { form.start() }
        assertTrue(eventually { asked > 0 })
        form.type("Today.")
        form.choosePrivacy(PrivacyLevel.PUBLIC)
        form.chooseAIUsage(AIUsage.TRAIN)
        draftIsIn.countDown()
        opening.join()
        assertEquals("Yesterday.\n\nToday.", form.content)
        becomes(listOf("private" to "train")) { server.drafts.map { it.settings } }
    }
}
