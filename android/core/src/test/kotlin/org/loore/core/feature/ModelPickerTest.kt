package org.loore.core.feature

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.json.LooreJson
import org.loore.core.json.list

/** Port of `ModelPickerTests` (the web's `ModelSelector.test.js` `pickerOptions` and the default rule). */
class ModelPickerTest {
    private fun decode(json: String) = LooreJson.parseObject("""{"models":$json}""").list("models", ModelInfo::from)

    private val models = decode("""
        [{"id":"gpt-6-astra","name":"GPT-6 Astra","provider":"openai","featured":true,"read":false},
         {"id":"gpt-6-luna","name":"GPT-6 Luna","provider":"openai","featured":false,"read":true},
         {"id":"gpt-5.6-luna","name":"GPT-5.6 Luna","provider":"openai","featured":false,"read":true},
         {"id":"claude-opus-5.5","name":"Opus 5.5","provider":"anthropic","featured":true,"read":false},
         {"id":"claude-fable-5.1","name":"Fable 5.1","provider":"anthropic","featured":false,"read":false},
         {"id":"claude-opus-4.6","name":"Opus 4.6","provider":"anthropic","featured":true,"read":false}]
    """.trimIndent())

    private val withReadOnly = decode("""
        [{"id":"gpt-6.1-sol","name":"GPT-6.1 Sol","provider":"openai","featured":false,"read":true,"chat":false},
         {"id":"gpt-6-astra","name":"GPT-6 Astra","provider":"openai","featured":true,"read":false,"chat":true},
         {"id":"gpt-6-luna","name":"GPT-6 Luna","provider":"openai","featured":false,"read":true,"chat":true},
         {"id":"gpt-5.6-luna","name":"GPT-5.6 Luna","provider":"openai","featured":false,"read":true,"chat":true},
         {"id":"claude-sonnet-5.5","name":"Sonnet 5.5","provider":"anthropic","featured":false,"read":true,"chat":false},
         {"id":"claude-opus-5.5","name":"Opus 5.5","provider":"anthropic","featured":true,"read":false,"chat":true},
         {"id":"claude-fable-5.1","name":"Fable 5.1","provider":"anthropic","featured":false,"read":false,"chat":true},
         {"id":"claude-opus-4.6","name":"Opus 4.6","provider":"anthropic","featured":true,"read":false,"chat":true}]
    """.trimIndent())

    private fun ids(o: ModelPickerOptions) = o.allModels.map { it.id }
    private fun suggestion(id: String, source: String) = SuggestedModel(id, source)

    @Test
    fun featuredModelsAnthropicFirstThenMore() {
        val o = ModelPickerOptions.make(models, "claude-opus-4.6", ModelPurpose.CHAT, expanded = false)
        assertEquals(listOf("claude-opus-5.5", "claude-opus-4.6", "gpt-6-astra"), ids(o))
        assertTrue((o as ModelPickerOptions.Flat).more)
    }

    @Test
    fun aNonFeaturedSelectionComesFirstOnce() {
        val o = ModelPickerOptions.make(models, "claude-fable-5.1", ModelPurpose.CHAT, expanded = false)
        assertEquals(listOf("claude-fable-5.1", "claude-opus-5.5", "claude-opus-4.6", "gpt-6-astra"), ids(o))
    }

    @Test
    fun expandedGroupsByProvider() {
        val o = ModelPickerOptions.make(models, "claude-opus-4.6", ModelPurpose.CHAT, expanded = true) as ModelPickerOptions.Grouped
        assertEquals(listOf("Anthropic", "OpenAI"), o.groups.map { it.label })
        assertEquals(listOf("gpt-6-astra", "gpt-6-luna", "gpt-5.6-luna"), o.groups[1].models.map { it.id })
    }

    @Test
    fun theGleanPickerShowsTheServersGleanNames() {
        // Peter, 2026-12-21: everyone but an admin picks Luna or Haiku, named without
        // versions; the server flags them `read` and names them `glean_name`.
        val theirs = decode("""
            [{"id":"gpt-6.2-astra","name":"GPT-6.2 Astra","provider":"openai","featured":true,"read":false,"chat":true},
             {"id":"gpt-5.6-luna","name":"GPT-5.6 Luna","provider":"openai","featured":false,"read":true,"chat":true,"glean_name":"Luna"},
             {"id":"claude-haiku-5.5","name":"Haiku 5.5","provider":"anthropic","featured":false,"read":true,"chat":false,"glean_name":"Haiku"},
             {"id":"claude-sonnet-5.5","name":"Sonnet 5.5","provider":"anthropic","featured":false,"read":false,"chat":false}]
        """.trimIndent())
        val offered = ModelPickerOptions.make(theirs, null, ModelPurpose.READ, expanded = false).allModels
        assertEquals(listOf("gpt-5.6-luna", "claude-haiku-5.5"), offered.map { it.id })
        assertEquals(listOf("Luna", "Haiku"), offered.map { it.displayName(ModelPurpose.READ) })
        // Every other picker keeps the full name; a server without `glean_name` too.
        assertEquals(listOf("GPT-5.6 Luna", "Haiku 5.5"), offered.map { it.displayName(ModelPurpose.CHAT) })
        assertEquals("GPT-6.2 Astra", theirs[0].displayName(ModelPurpose.READ))
    }

    @Test
    fun readOffersOnlyReadModelsWithoutMore() {
        val o = ModelPickerOptions.make(models, "gpt-6-luna", ModelPurpose.READ, expanded = false)
        assertEquals(listOf("gpt-6-luna", "gpt-5.6-luna"), ids(o))
        assertFalse((o as ModelPickerOptions.Flat).more)
    }

    @Test
    fun suggestionRules() {
        // A read picker replaces a chat model with the read default.
        assertEquals("gpt-6-luna", ModelPickerOptions.appliedSuggestion(models, suggestion("gpt-6-luna", "default"), "claude-opus-4.6", ModelPurpose.READ))
        // A deprecated preference is replaced.
        assertEquals("claude-opus-4.6", ModelPickerOptions.appliedSuggestion(models, suggestion("claude-opus-4.6", "default"), "claude-opus-5", ModelPurpose.CHAT))
        // An offered selection is kept over a non-thread default.
        assertNull(ModelPickerOptions.appliedSuggestion(models, suggestion("claude-opus-4.6", "user_preference"), "gpt-6-astra", ModelPurpose.CHAT))
        // A thread predecessor always wins.
        assertEquals("claude-opus-4.6", ModelPickerOptions.appliedSuggestion(models, suggestion("claude-opus-4.6", "predecessor"), "gpt-6-astra", ModelPurpose.CHAT))
    }

    @Test
    fun offeredModelsPerPurpose() {
        assertEquals(listOf("gpt-6.1-sol", "gpt-6-luna", "gpt-5.6-luna", "claude-sonnet-5.5"),
            ModelPickerOptions.offered(withReadOnly, ModelPurpose.READ).map { it.id })
        assertEquals(listOf("gpt-6-astra", "gpt-6-luna", "gpt-5.6-luna", "claude-opus-5.5", "claude-fable-5.1", "claude-opus-4.6"),
            ModelPickerOptions.offered(withReadOnly, ModelPurpose.CHAT).map { it.id })
        // A server without the flag: every model is a chat model.
        assertEquals(models.size, ModelPickerOptions.offered(models, ModelPurpose.CHAT).size)
    }

    @Test
    fun chatPickerLeavesOutReadOnlyModelsEvenWhenSelected() {
        val collapsed = ModelPickerOptions.make(withReadOnly, "claude-sonnet-5.5", ModelPurpose.CHAT, expanded = false)
        assertEquals(listOf("claude-opus-5.5", "claude-opus-4.6", "gpt-6-astra"), ids(collapsed))
        val grouped = ModelPickerOptions.make(withReadOnly, "gpt-6.1-sol", ModelPurpose.CHAT, expanded = true) as ModelPickerOptions.Grouped
        assertEquals(listOf("Anthropic", "OpenAI"), grouped.groups.map { it.label })
        assertEquals(listOf("claude-opus-5.5", "claude-fable-5.1", "claude-opus-4.6"), grouped.groups[0].models.map { it.id })
        assertEquals(listOf("gpt-6-astra", "gpt-6-luna", "gpt-5.6-luna"), grouped.groups[1].models.map { it.id })
    }

    @Test
    fun moreModelsCountsOnlyChatModels() {
        val all = decode("""
            [{"id":"gpt-6.1-sol","name":"GPT-6.1 Sol","provider":"openai","featured":false,"read":true,"chat":false},
             {"id":"gpt-6-astra","name":"GPT-6 Astra","provider":"openai","featured":true,"read":false,"chat":true},
             {"id":"claude-sonnet-5.5","name":"Sonnet 5.5","provider":"anthropic","featured":false,"read":true,"chat":false},
             {"id":"claude-opus-5.5","name":"Opus 5.5","provider":"anthropic","featured":true,"read":false,"chat":true}]
        """.trimIndent())
        val o = ModelPickerOptions.make(all, "claude-opus-5.5", ModelPurpose.CHAT, expanded = false)
        assertEquals(listOf("claude-opus-5.5", "gpt-6-astra"), ids(o))
        assertFalse((o as ModelPickerOptions.Flat).more)
    }

    @Test
    fun readPickerOffersReadOnlyModels() {
        val o = ModelPickerOptions.make(withReadOnly, "claude-sonnet-5.5", ModelPurpose.READ, expanded = false)
        assertEquals(listOf("gpt-6.1-sol", "gpt-6-luna", "gpt-5.6-luna", "claude-sonnet-5.5"), ids(o))
    }

    @Test
    fun suggestionRulesForReadOnlyModels() {
        assertEquals("claude-opus-5.5", ModelPickerOptions.appliedSuggestion(withReadOnly, suggestion("claude-opus-5.5", "default"), "claude-sonnet-5.5", ModelPurpose.CHAT))
        assertEquals("gpt-6-astra", ModelPickerOptions.appliedSuggestion(withReadOnly, suggestion("gpt-6-astra", "user_preference"), "gpt-6.1-sol", ModelPurpose.CHAT))
        // The Glean picker keeps a selection the person picked there; one it did not
        // pick follows the default, which a Glean without a pick runs on (review of PR 960).
        assertNull(ModelPickerOptions.appliedSuggestion(withReadOnly, suggestion("gpt-6-luna", "default"), "gpt-6.1-sol", ModelPurpose.READ, picked = "gpt-6.1-sol"))
        assertEquals("gpt-6-luna", ModelPickerOptions.appliedSuggestion(withReadOnly, suggestion("gpt-6-luna", "default"), "gpt-6.1-sol", ModelPurpose.READ))
        assertEquals("claude-sonnet-5.5", ModelPickerOptions.appliedSuggestion(withReadOnly, suggestion("claude-sonnet-5.5", "default"), "claude-opus-5.5", ModelPurpose.READ))
    }
}

/** The catalog: the models once per session, then the node's suggestion. */
class ModelCatalogTest : StubbedAppTest() {
    @Test
    fun theModelsLoadOnceAndTheThreadsModelIsSuggested() = test {
        backend.stub { r ->
            when (r.path) {
                "/api/nodes/models" -> json(200, """{"models":[{"id":"a","provider":"anthropic","featured":true},{"id":"b","provider":"openai","featured":true}]}""")
                "/api/nodes/10/suggested-model" -> json(200, """{"suggested_model":"b","source":"predecessor"}""")
                else -> json(200, """{"suggested_model":"a","source":"default"}""")
            }
        }
        val catalog = ModelCatalog(app.api)
        assertEquals("b", catalog.suggestion(10, "a", ModelPurpose.CHAT))
        assertEquals("a", catalog.suggestion(null, "a", ModelPurpose.CHAT))
        assertEquals(1, calls.count { it == "GET /api/nodes/models" })
        assertTrue(calls.contains("GET /api/nodes/default-model"))
    }
}
