package org.loore.core.feature

import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest

/** References: the list's pages and delete, a reference's page marking itself read, the verdict. */
class ReferencesTest : StubbedAppTest() {
    @Test
    fun theListPagesAndDeletes() = test {
        backend.stub { r ->
            when {
                r.method == "DELETE" -> json(200, """{"deleted":true}""")
                r.query?.contains("&page=2&") == true -> json(200, """{"items":[{"id":3,"source":"twitter_bookmark","preview":"c"}],"has_more":false}""")
                else -> json(200, """{"items":[{"id":1,"source":"web_clip","preview":"a","url":"https://youtu.be/x"},{"id":2,"source":"read_pick","preview":"b","read_at":"2026-12-01T10:00:00Z"}],"has_more":true}""")
            }
        }
        val model = ReferencesModel(app, scope)
        model.fetch(1)
        assertEquals("sort=saved&page=1&per_page=20", backend.seen.first().query)
        assertEquals(listOf("Video", "Read · Archive tweet"), model.state.value.items.map { it.tag })
        model.loadMore()
        assertTrue(eventually { model.state.value.items.size == 3 })
        assertEquals("Reference deleted", model.delete(model.state.value.items[0]))
        assertEquals(listOf(2, 3), model.state.value.items.map { it.id })
        assertEquals("DELETE /api/external/items/1", calls.last())
    }

    @Test
    fun openingAReferenceMarksItReadAndAVerdictIsSent() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/external/items/7" -> json(200, """{"id":7,"source":"web_clip","preview":"p","surfaced_count":2}""")
                "POST /api/external/items/7/read" -> json(200, """{"read_at":"2026-12-10T10:00:00Z"}""")
                else -> json(200, "{}")
            }
        }
        val model = ReferenceModel(app, 7, fromNode = 40, scope = scope)
        model.load()
        val item = model.state.value.item!!
        assertNotNull(item.readAt)
        assertEquals("open", body("POST /api/external/items/7/read")?.get("via")?.jsonPrimitive?.content)
        assertEquals(40, body("POST /api/external/items/7/read")?.get("node_id")?.jsonPrimitive?.int)
        assertEquals("Shown by Loore 2× · last x", item.surfacedLine { "x" })
        model.setFeedback("good")
        assertTrue(eventually { model.state.value.item?.feedback == "good" })
        assertEquals("good", body("POST /api/external/items/7/feedback")?.get("feedback")?.jsonPrimitive?.content)
        model.setFeedback("good")
        assertTrue(eventually { model.state.value.item?.feedback == null })
        assertEquals(JsonNull, body("POST /api/external/items/7/feedback")?.get("feedback"))
    }

    @Test
    fun aMissingReferenceSaysSo() = test {
        backend.stub { json(404, """{"error":"Not found"}""") }
        val model = ReferenceModel(app, 9, null, scope)
        model.load()
        assertEquals("This reference does not exist or was deleted.", model.state.value.error)
        assertNull(model.state.value.item)
    }
}
