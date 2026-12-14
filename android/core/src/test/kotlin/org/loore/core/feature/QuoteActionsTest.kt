package org.loore.core.feature

import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.json.LooreJson
import org.loore.core.markdown.ArtifactPlaceholder
import org.loore.core.markdown.InlineArtifacts
import org.loore.core.model.QuotedExternal

/** A reference card's owner actions, the pick verdicts (#502) and `{user_*}` sections, against a stubbed backend. */
class QuoteActionsTest : StubbedAppTest() {
    @Test
    fun readMarksFeedbackAndTheBookmarkSendWhatTheyShow() = test {
        backend.stub { r ->
            when (r.call) {
                "POST /api/external/items/7/read" -> json(200, """{"read_at":"2026-12-10T10:00:00Z"}""")
                "DELETE /api/external/items/7/read" -> json(200, """{"read_at":null}""")
                "POST /api/external/items/7/feedback" -> json(200, """{"feedback":"good","read_at":"2026-12-10T10:00:00Z"}""")
                "POST /api/external/items/7/save" -> json(200, """{"saved":true}""")
                else -> json(404, "{}")
            }
        }
        val readAt = QuoteActions.setRead(app.api, 7, want = true, nodeId = 40, via = "open")
        assertEquals("2026-12-10T10:00:00Z", readAt.toString())
        val read = body("POST /api/external/items/7/read")!!
        assertEquals("40", read["node_id"]?.jsonPrimitive?.content)
        assertEquals("open", read["via"]?.jsonPrimitive?.content)
        assertNull(QuoteActions.setRead(app.api, 7, want = false, nodeId = 40))
        val answer = QuoteActions.setFeedback(app.api, 7, QuoteActions.nextFeedback(null, "good"), 40)
        assertEquals("good", answer.feedback)
        assertEquals("good", body("POST /api/external/items/7/feedback")?.get("feedback")?.jsonPrimitive?.content)
        assertNull("the lit glyph clears the verdict", QuoteActions.nextFeedback("good", "good"))
        QuoteActions.setFeedback(app.api, 7, null, null)
        assertEquals(JsonNull, body("POST /api/external/items/7/feedback")?.get("feedback"))
        assertTrue(QuoteActions.setSaved(app.api, 7, want = true))
    }

    @Test
    fun aPicksVerdictsOpenFromOnePairIntoTwo() = test {
        val closed = PickVerdict.Marks()
        assertFalse(closed.opened)
        val both = PickVerdict.body(PickVerdict.Subject.PICK, "good", closed)
        assertEquals(setOf("intro", "tweet"), both.keys)
        val open = PickVerdict.Marks(intro = "good", tweet = "good")
        assertEquals(JsonNull, PickVerdict.body(PickVerdict.Subject.INTRO, "good", open)["intro"], )
        assertEquals("bad", PickVerdict.body(PickVerdict.Subject.TWEET, "bad", open)["tweet"]?.jsonPrimitive?.content)
        assertEquals("Good pick", PickVerdict.label(PickVerdict.Subject.PICK, "good"))
        assertEquals("Bad article", PickVerdict.label(PickVerdict.Subject.TWEET, "bad", "article"))
        assertEquals("The intro", PickVerdict.partTitle(PickVerdict.Subject.INTRO))
        assertEquals("The item", PickVerdict.partTitle(PickVerdict.Subject.TWEET, "item"))
        backend.stub { json(200, """{"intro_verdict":"good","feedback":"good","feedback_shared":false}""") }
        val answer = PickVerdict.send(app.api, 40, 7, both)
        assertEquals("POST /api/nodes/40/feed-picks/7/verdict", calls.single())
        assertEquals("good", answer.introVerdict)
    }

    @Test
    fun theQuotedReferenceCarriesItsOwnerAndEarlierRating() {
        val q = QuotedExternal.from(
            LooreJson.parseObject(
                """{"id":7,"user_id":5,"feedback_shared":true,"rated_before":{"feedback":"bad","at":"2026-11-01T08:00:00Z"},"recommendation_kind":"read"}""",
            ),
        )
        assertEquals(5, q.userId)
        assertTrue(q.feedbackShared)
        assertEquals("bad", q.ratedBeforeVerdict)
        assertTrue(q.recommendationKind in org.loore.core.model.GleanSources.pickKinds)
        assertEquals("article", org.loore.core.model.GleanSources.pickNounForKind("news"))
    }

    @Test
    fun userPlaceholdersShowWhatTheModelReceived() {
        val context = LooreJson.parseObject(
            """{"profile":{"id":3,"version_number":3,"content":"Profile text"},"recent":{"content":"r"},"memory":{"version_number":2,"content":"m"},
               "recent_raw":{"covers_start":"2026-11-01","covers_end":"2026-11-30","source_tokens":1234567}}""",
        )
        assertEquals("User Profile v3", InlineArtifacts.headerLabel(ArtifactPlaceholder.PROFILE, InlineArtifacts.versioned(context, ArtifactPlaceholder.PROFILE)!!))
        assertEquals("Recent Context Summary", InlineArtifacts.headerLabel(ArtifactPlaceholder.RECENT, InlineArtifacts.versioned(context, ArtifactPlaceholder.RECENT)!!))
        assertEquals("Memory v2", InlineArtifacts.headerLabel(ArtifactPlaceholder.MEMORY, InlineArtifacts.versioned(context, ArtifactPlaceholder.MEMORY)!!))
        assertNull(InlineArtifacts.versioned(context, ArtifactPlaceholder.TODO))
        assertEquals("[User TODO not available]", InlineArtifacts.unavailable(ArtifactPlaceholder.TODO))
        assertEquals("Covers 2026-11-01 to 2026-11-30 (1.2M tokens)", InlineArtifacts.rangeText(InlineArtifacts.recentRaw(context)!!))
        assertEquals("10K tokens", InlineArtifacts.formatTokens(10_000))
        assertEquals("512 tokens", InlineArtifacts.formatTokens(512))
        assertNull(InlineArtifacts.formatTokens(0))
    }
}
