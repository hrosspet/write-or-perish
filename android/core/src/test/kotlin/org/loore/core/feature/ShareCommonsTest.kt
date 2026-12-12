package org.loore.core.feature

import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest

/** Share and the Commons against a stubbed backend. */
class ShareCommonsTest : StubbedAppTest() {
    private val list = """{"shares":[
        {"id":8,"content":"c","share_type":"insight","status":"draft","created_at":"2026-08-22T18:04:55.963211Z"},
        {"id":9,"content":"p","share_type":"need","status":"published","public_node_id":40,"published_at":"2026-08-23T10:00:00Z"},
        {"id":10,"content":"r","share_type":"other","status":"revoked","public_node_id":41,"revoked_at":"2026-08-24T10:00:00Z"}
    ]}"""

    @Test
    fun sharesAreGroupedAndOnlyAPublishedOneOpensItsThread() = test {
        backend.stub { json(200, list) }
        val model = ShareModel(app.api)
        model.fetch()
        assertEquals(listOf("Published" to listOf(9), "Drafts" to listOf(8), "Revoked" to listOf(10)), model.groups.map { (t, items) -> t to items.map { it.id } })
        val (draft, published, revoked) = model.state.value.shares
        assertNull(draft.threadId)
        assertEquals(40, published.threadId)
        assertNull("a revoked share does not open", revoked.threadId)
        assertTrue(published.dateLabel.startsWith("published "))
        assertTrue(revoked.dateLabel.startsWith("revoked "))
    }

    @Test
    fun newAndEditSendTheTextAndTheType() = test {
        backend.stub { r -> if (r.method == "GET") json(200, list) else json(200, "{}") }
        val model = ShareModel(app.api)
        assertFalse("an empty share is not sent", model.save(null, "  ", "need"))
        assertTrue(model.save(null, "new text", "offering"))
        val created = body("POST /api/share")!!
        assertEquals("new text", created["content"]?.jsonPrimitive?.content)
        assertEquals("offering", created["share_type"]?.jsonPrimitive?.content)
        assertTrue(model.save(8, "edited", "insight"))
        assertEquals("edited", body("PATCH /api/share/8")?.get("content")?.jsonPrimitive?.content)
    }

    @Test
    fun publishingSomethingThatQuotesAPrivateEntryIsRefusedWithTheList() = test {
        backend.stub { r ->
            when (r.call) {
                "POST /api/share/8/publish" ->
                    json(409, """{"error":"It quotes an entry that isn't public.","code":"quotes_not_public","quoted":[{"id":12,"can_open":true,"preview":"My note"}]}""")
                else -> json(200, list)
            }
        }
        val model = ShareModel(app.api)
        val refusal = model.publish(8)!!
        assertEquals("It quotes an entry that isn't public.", refusal.message)
        assertEquals(listOf("My note"), refusal.quoted.map { it.rowText })
        backend.stub { r -> if (r.method == "GET") json(200, list) else json(200, "{}") }
        assertNull(model.publish(8))
        model.revoke(9)
        model.delete(10)
        assertTrue(calls.containsAll(listOf("POST /api/share/9/revoke", "DELETE /api/share/10")))
    }

    @Test
    fun theCommonsPagesAndSaysWhenItCannotLoad() = test {
        backend.stub { r ->
            if (r.query?.contains("page=1") == true) {
                json(200, """{"items":[{"id":1,"username":"u","permalink":null,"content":"c","created_at":"2026-08-24T19:27:25Z","reply_count":2}],"has_more":true,"page":1}""")
            } else {
                json(200, """{"items":[{"id":2,"username":"v","content":"d","reply_count":1}],"has_more":false,"page":2}""")
            }
        }
        val model = CommonsModel(app.api)
        model.fetch(1)
        assertTrue(model.state.value.hasMore)
        assertEquals("2 responses", model.state.value.items.single().responsesLabel)
        model.fetch(2)
        assertEquals(listOf(1, 2), model.state.value.items.map { it.id })
        assertEquals("1 response", model.state.value.items[1].responsesLabel)
        assertFalse(model.state.value.hasMore)
        backend.stub { json(500, """{"error":"down"}""") }
        model.fetch(1)
        assertEquals("Error loading the commons.", model.state.value.error)
    }
}
