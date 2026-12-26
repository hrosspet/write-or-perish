package org.loore.core.feature

import kotlinx.coroutines.launch
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.model.AIUsage
import org.loore.core.model.NodeAudience
import org.loore.core.model.PrivacyLevel
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Circles in Android's writing form (`docs/CIRCLES.md`): nobody can be chosen here yet, and the form says who
 * reads what is shared already, in the web's words. While Circles is off it is as it was.
 */
class CirclesFormTest : StubbedAppTest() {
    private val annasThread = """{"entry_id":7,"author":"anna","is_author":false,"readers":["ben","seowriter"],"is_entry":true}"""

    private fun circlesOn() = app.useForTesting(USER.copy(circlesEnabled = true))

    /** Entry 7, at Circles; [audience]: whom the server names as its readers. */
    private fun stub(audience: String? = null) = backend.stub { r ->
        val readers = audience?.let { ""","audience":$it""" }.orEmpty()
        when (r.call) {
            "GET /api/nodes/7" -> json(200, """{"id":7,"content":"The bus was late.","node_type":"user",""" +
                """"user":{"id":6,"username":"anna"},"privacy_level":"circles","ai_usage":"chat"$readers}""")
            "GET /api/drafts/" -> json(404, """{"error":"No draft"}""")
            "POST /api/nodes/" -> json(201, """{"id":8}""")
            else -> json(200, "{}")
        }
    }

    private suspend fun reply(): NodeFormModel =
        NodeFormModel(NodeFormConfig(parentId = 7, parentPrivacy = PrivacyLevel.CIRCLES), app, scope).also { it.start() }

    private fun edit() = NodeFormModel(
        NodeFormConfig(edit = NodeFormConfig.Edit(7, "The bus was late.", PrivacyLevel.CIRCLES, AIUsage.CHAT)), app, scope,
    )

    private val sentLevel get() = body("POST /api/nodes/")?.get("privacy_level")?.jsonPrimitive?.content

    @Test
    fun whileCirclesIsOffTheFormIsAsItWas() = test {
        stub()
        val edit = edit().also { it.start() }
        assertNull(edit.circlesNote)
        val reply = reply()
        assertNull(reply.circlesNote)
        assertFalse(reply.repliesInSharedThread)
        reply.content = "Thank you."
        reply.submit()
        assertNull(reply.dialog)
        assertEquals("circles", sentLevel)
    }

    @Test
    fun aSharedEntryBeingEditedSaysWhoCanReadIt() = test {
        circlesOn()
        val edit = edit()
        assertEquals("The people you chose can see this note.", edit.circlesNote)
        stub("""{"entry_id":7,"author":"seowriter","is_author":true,"readers":["ben","mira","tom"],"is_entry":true}""")
        edit.start()
        assertEquals("@ben, @mira and @tom can read this entry and reply to it. No other user can.", edit.circlesNote)
    }

    @Test
    fun anEntryAtCirclesThatNobodyWasChosenForSaysSo() = test {
        circlesOn()
        stub()
        assertEquals("No other user can read this.", edit().also { it.start() }.circlesNote)
        // A reply under it is read by nobody else either: the level is free, and nothing is asked.
        val reply = reply()
        assertFalse(reply.repliesInSharedThread)
        reply.content = "Thank you."
        reply.submit()
        assertNull(reply.dialog)
        assertEquals(1, calls.count { it == "POST /api/nodes/" })
    }

    @Test
    fun aReplyInASharedThreadBeingEditedNamesTheThreadsPeople() = test {
        circlesOn()
        stub("""{"entry_id":3,"author":"anna","is_author":false,"readers":["ben","seowriter"],"is_entry":false}""")
        assertEquals("@anna and @ben can read this reply. No other user can.", edit().also { it.start() }.circlesNote)
    }

    /** The web's question before a reply goes into a shared thread, also without craft mode. */
    @Test
    fun aReplyInASharedThreadIsSentAfterItsReadersWereNamed() = test {
        circlesOn()
        stub(annasThread)
        val model = reply()
        assertTrue(model.repliesInSharedThread)
        assertEquals("@anna and @ben will see it, with your name. No other user can.", model.circlesNote)
        // A level taken over from elsewhere changes nothing: the thread's people read the reply.
        model.choosePrivacy(PrivacyLevel.PRIVATE)
        model.content = "Thank you."
        model.submit()
        assertEquals(NodeFormModel.Dialog.SharedReply, model.dialog)
        assertEquals(listOf("anna", "ben"), model.sharedReplyReaders)
        assertFalse(calls.contains("POST /api/nodes/"))
        model.answerSharedReply(dontAskAgain = true)
        model.dialogSubmit?.join()
        assertEquals("circles", sentLevel)

        // Not asked again in this thread; asked in another one, and of another account.
        val again = reply().apply { content = "Another reply." }
        again.submit()
        assertNull(again.dialog)
        stub(annasThread.replace("7", "9"))
        val elsewhere = reply().apply { content = "A third one." }
        elsewhere.submit()
        assertEquals(NodeFormModel.Dialog.SharedReply, elsewhere.dialog)
        stub(annasThread)
        app.useForTesting(USER.copy(id = 12, username = "ben", circlesEnabled = true))
        val another = reply().apply { content = "A fourth one." }
        another.submit()
        assertEquals(NodeFormModel.Dialog.SharedReply, another.dialog)
        assertEquals(listOf("anna", "seowriter"), another.sharedReplyReaders)
    }

    /** Everybody else has left the thread: the form says so, and there is nobody to name before Send. */
    @Test
    fun aThreadThatEverybodyElseHasLeftNamesNobody() = test {
        circlesOn()
        stub("""{"entry_id":3,"author":"seowriter","is_author":true,"readers":[],"is_entry":false}""")
        val model = reply()
        assertTrue(model.repliesInSharedThread)
        assertEquals("No other user can read this now.", model.circlesNote)
        model.content = "Thank you."
        model.submit()
        assertNull(model.dialog)
        assertEquals("circles", sentLevel)
        assertEquals("No other user can read this now.", edit().also { it.start() }.circlesNote)
    }

    /** The entry is shared, or taken back, while the reply form is open under it: the page says so, and with whom. */
    @Test
    fun anOpenReplyGoesByWhoReadsTheEntryNow() = test {
        circlesOn()
        val answer = CountDownLatch(1)
        backend.stub { r ->
            when (r.call) {
                // As it was before the entry was shared: the answer comes after the page has said so.
                "GET /api/nodes/7" -> {
                    answer.await(5, TimeUnit.SECONDS)
                    json(200, """{"id":7,"content":"The bus was late.","node_type":"user",""" +
                        """"user":{"id":5,"username":"seowriter"},"privacy_level":"private","ai_usage":"chat"}""")
                }
                "GET /api/drafts/" -> json(404, """{"error":"No draft"}""")
                else -> json(201, """{"id":8}""")
            }
        }
        val config = NodeFormConfig(parentId = 7, parentPrivacy = PrivacyLevel.PRIVATE, parentOwned = true)
        val model = NodeFormModel(config, app, scope)
        val starting = launch { model.start() }
        assertTrue(eventually { calls.contains("GET /api/nodes/7") })
        val ben = NodeAudience(7, "seowriter", listOf("ben"), isEntry = true)
        model.parentPrivacyChanged(PrivacyLevel.CIRCLES, ben)
        answer.countDown()
        starting.join()
        assertTrue(model.repliesInSharedThread)
        assertEquals("@ben will see it, with your name. No other user can.", model.circlesNote)

        model.parentPrivacyChanged(PrivacyLevel.PRIVATE)
        assertFalse(model.repliesInSharedThread)
        assertEquals(PrivacyLevel.PRIVATE, model.effectivePrivacy)

        model.parentPrivacyChanged(PrivacyLevel.CIRCLES, ben)
        model.parentPrivacyChanged(PrivacyLevel.CIRCLES, ben.copy(readers = listOf("ben", "mira")))
        assertEquals("@ben and @mira will see it, with your name. No other user can.", model.circlesNote)
        model.content = "Thank you."
        model.submit()
        assertEquals(NodeFormModel.Dialog.SharedReply, model.dialog)
        assertFalse(calls.contains("POST /api/nodes/"))
    }

    /** The parent can't be read just now: the question comes all the same, without the names. */
    @Test
    fun withoutTheNamesTheQuestionStillComes() = test {
        circlesOn()
        backend.stub { json(500, "{}") }
        val model = reply()
        assertEquals("The people this thread is shared with.", model.circlesNote)
        model.content = "Thank you."
        model.submit()
        assertEquals(NodeFormModel.Dialog.SharedReply, model.dialog)
    }

    /** The account's data was read before Circles was switched on: the server names readers only since. */
    @Test
    fun anAnswerThatNamesReadersCountsBeforeTheAccountsData() = test {
        stub(annasThread)
        val model = reply()
        assertTrue(model.repliesInSharedThread)
        model.content = "Thank you."
        model.submit()
        assertEquals(NodeFormModel.Dialog.SharedReply, model.dialog)
    }
}
