package org.loore.core.feature

import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.json.LooreJson
import org.loore.core.model.CurrentUser
import org.loore.core.model.GleanSourceChoice
import org.loore.core.model.GleanSources
import org.loore.core.model.UserCapabilities

/**
 * Account's "What Glean reads" (web AccountPage, iPhone AccountView): a switch
 * per source the server lists in `glean_source_choices`. With News open to
 * everyone (NEWS_GLEAN_FOR_ALL, Peter 2026-12-16) an account without X data
 * gleans News only, and its Account page lists People and News.
 */
class AccountGleanSourcesTest : StubbedAppTest() {
    private val newsOnlyJSON = """{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true,
        "glean_available":true,"glean_enabled":true,
        "glean_sources":[{"key":"news","name":"News"}],"glean_source":"news",
        "glean_source_choices":[
          {"key":"people","name":"People","available":true,"ticked":false,"note":null},
          {"key":"news","name":"News","available":true,"ticked":true,"note":null}]}"""

    private fun user(json: String) = CurrentUser.from(LooreJson.parseObject(json))

    @Test
    fun theChoicesAreReadFromTheUser() {
        val u = user(newsOnlyJSON)
        assertEquals(
            listOf(
                GleanSourceChoice("people", "People", available = true, ticked = false),
                GleanSourceChoice("news", "News", available = true, ticked = true),
            ),
            u.gleanSourceChoices,
        )
        // The rest of the app follows the server's list: Glean on, News its one source.
        val caps = UserCapabilities.of(u)
        assertTrue(caps.gleanEnabled)
        assertEquals(listOf("news"), caps.gleanSources.map { it.key })
        assertEquals("news", caps.gleanSource)
        assertEquals("/api/read/news/from-node/7", GleanSources.path(caps.gleanSource, 7))
        // Without the field there is no list.
        assertNull(user("""{"id":5,"glean_available":true,"glean_enabled":true}""").gleanSourceChoices)
    }

    @Test
    fun theListShowsWhileGleanIsOnAndTheHelperNamesTheSources() {
        app.useForTesting(user(newsOnlyJSON))
        val model = AccountModel(app)
        assertEquals(listOf("people", "news"), model.gleanSourceChoices?.map { it.key })
        assertEquals(AccountModel.GLEAN_SOURCES_HELPER, model.gleanHelper)
        assertTrue("tweets" !in model.gleanHelper)
        // News alone is on: locked while Glean is on; People is free.
        val (people, news) = model.gleanSourceChoices!!
        assertTrue(model.isLastGleanSource(news))
        assertFalse(model.isLastGleanSource(people))
        // Glean off: no list, and the helper is about the tweets as before.
        app.useForTesting(user(newsOnlyJSON.replace("\"glean_enabled\":true", "\"glean_enabled\":false")))
        assertNull(model.gleanSourceChoices)
        assertEquals(AccountModel.Switch.GLEAN.helper, model.gleanHelper)
    }

    @Test
    fun aSwitchSendsTheWholeTickedListAndAFailureSaysWhy() = test {
        app.useForTesting(user(newsOnlyJSON))
        backend.stub { json(200, """{"user":$newsOnlyJSON}""") }
        val model = AccountModel(app)
        model.saveGleanSources("people", on = true)
        val sent = body("PUT /api/dashboard/user")?.get("glean_sources")?.jsonArray?.map { it.jsonPrimitive.content }
        assertEquals(listOf("people", "news"), sent)
        assertFalse(model.gleanSaving)
        backend.stub { json(400, """{"error":"Tick at least one source, or turn Glean off."}""") }
        model.saveGleanSources("news", on = false)
        assertEquals("Tick at least one source, or turn Glean off.",
            model.state.value.switchErrors[AccountModel.GLEAN_SOURCES_FIELD])
        assertFalse(model.gleanSaving)
    }

    @Test
    fun theLinesAreTheWebs() {
        assertEquals(
            "When you ask, Loore reads the sources below against what you said and shows you the few items worth " +
                "your time. With Glean off, Loore shows no Glean card or button.",
            AccountModel.GLEAN_SOURCES_HELPER,
        )
        assertEquals(
            "At least one source stays on while Glean is on. To stop gleaning, turn Glean off.",
            AccountModel.LAST_GLEAN_SOURCE_HINT,
        )
        val choices = listOf(GleanSourceChoice("people", ticked = true), GleanSourceChoice("news", ticked = false))
        assertEquals(listOf("people", "news"), AccountModel.tickedSources(choices, "news", on = true))
        assertEquals(listOf<String>(), AccountModel.tickedSources(choices, "people", on = false))
    }
}
