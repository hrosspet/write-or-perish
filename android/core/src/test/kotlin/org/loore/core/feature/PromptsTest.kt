package org.loore.core.feature

import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest

/** Prompts (craft mode): the list, a prompt's save, the default banner and the history's v0. */
class PromptsTest : StubbedAppTest() {
    private fun doc(content: String, version: Int, generatedBy: String = "user", defaultUpdated: Boolean = false) =
        """{"prompt":{"id":$version,"prompt_key":"reply","title":"Reply","content":"$content","generated_by":"$generatedBy","version_number":$version,"default_updated":$defaultUpdated}}"""

    @Test
    fun theListAndItsLabels() = test {
        backend.stub {
            json(200, """{"prompts":[{"prompt_key":"reply","title":"Reply","preview":"You are…","version_number":2,"generated_by":"user","default_updated":true},{"prompt_key":"bare","version_number":0}]}""")
        }
        val prompts = app.api.get(org.loore.core.net.ApiPath.PROMPTS, read = PromptSummary::list)
        assertEquals(listOf("Reply", "bare"), prompts.map { it.title })
        assertTrue(prompts[0].defaultUpdated)
        assertEquals("edited manually", PromptDetailModel.label("user"))
        assertEquals("default", PromptDetailModel.label("default"))
        // The first letters' reflection prompt as Loore made it for the person: their default.
        assertEquals("default", PromptDetailModel.label("cohort"))
        assertEquals("reverted", PromptDetailModel.label("revert"))
        assertEquals("gpt-6", PromptDetailModel.label("gpt-6"))
    }

    @Test
    fun saveAcceptTheNewDefaultAndDismiss() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/prompts/reply" -> json(200, doc("old", 2, defaultUpdated = true))
                "PUT /api/prompts/reply" -> json(200, doc("mine", 3, defaultUpdated = true))
                "GET /api/prompts/reply/default" -> json(200, """{"prompt":{"content":"the new default"}}""")
                "POST /api/prompts/reply/revert-to-default" -> json(200, doc("the new default", 4, "default"))
                "POST /api/prompts/reply/acknowledge-default" -> json(200, doc("mine", 3))
                else -> json(404, """{"error":"Unknown prompt key"}""")
            }
        }
        val model = PromptDetailModel(app, "reply")
        model.load()
        assertEquals("old", model.state.value.prompt?.content)
        model.startEditing()
        model.setContent("mine")
        model.save()
        assertEquals("mine", body("PUT /api/prompts/reply")?.get("content")?.jsonPrimitive?.content)
        assertFalse(model.state.value.editing)
        assertEquals(3, model.state.value.prompt?.versionNumber)
        model.viewNewDefault()
        assertEquals("the new default", model.state.value.newDefaultContent)
        model.dismissDefault()
        assertFalse(model.state.value.prompt!!.defaultUpdated)
        assertNull(model.state.value.newDefaultContent)
        model.acceptNewDefault()
        assertEquals("the new default", model.state.value.prompt?.content)
        val missing = PromptDetailModel(app, "nope")
        missing.load()
        assertNull("Prompt not found.", missing.state.value.prompt)
        assertFalse(missing.state.value.loading)
    }

    @Test
    fun theHistoryShowsTheFileDefaultAsV0AndRevertsToIt() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/prompts/reply/versions" -> json(200, """{"versions":[{"id":5,"version_number":1},{"id":"default","version_number":0}]}""")
                "GET /api/prompts/reply/default" -> json(200, """{"prompt":{"content":"file default"}}""")
                "GET /api/prompts/reply/versions/5" -> json(200, """{"prompt":{"content":"v1"}}""")
                "POST /api/prompts/reply/revert-to-default" -> json(200, doc("file default", 2, "revert"))
                else -> json(404, "{}")
            }
        }
        val model = PromptDetailModel(app, "reply")
        val source = model.historySource("Reply")
        assertEquals("Reply History", source.title)
        val versions = source.loadVersions()
        assertEquals(VersionId.FileDefault, versions[1].id)
        assertEquals("v1", source.loadContent(versions[0]))
        assertEquals("file default", source.loadContent(versions[1]))
        source.revert!!(versions[1])
        assertEquals("file default", model.state.value.prompt?.content)
    }

    /**
     * Peter, 2026-12-18: the first letters' reflection prompt is the invited person's to edit (`editable`
     * true) and read only for the founder (`editable` false: no editor, no revert), as on the web. A
     * server from before the field: every prompt is editable.
     */
    @Test
    fun aPromptTheServerMarksNotEditableOpensNoEditor() = test {
        val reflection = "cohort_first_reflection"
        fun reflectionDoc(editable: Boolean) =
            """{"prompt":{"id":3,"prompt_key":"$reflection","title":"First reflection","content":"Her prompt.","generated_by":"cohort","version_number":1,"default_updated":false,"editable":$editable}}"""
        var editable = false
        backend.stub { r ->
            when (r.call) {
                "GET /api/prompts/$reflection" -> json(200, reflectionDoc(editable))
                "GET /api/prompts/reply" -> json(200, doc("old", 2))
                else -> json(404, "{}")
            }
        }
        val founder = PromptDetailModel(app, reflection)
        founder.load()
        assertFalse(founder.state.value.prompt!!.editable)
        founder.startEditing()
        assertFalse(founder.state.value.editing)
        assertNull(founder.historySource("First reflection", editable = false).revert)
        editable = true
        val person = PromptDetailModel(app, reflection)
        person.load()
        assertTrue(person.state.value.prompt!!.editable)
        person.startEditing()
        assertTrue(person.state.value.editing)
        assertEquals("Her prompt.", person.state.value.content)
        assertTrue(person.historySource("First reflection", editable = true).revert != null)
        val older = PromptDetailModel(app, "reply")
        older.load()
        assertTrue(older.state.value.prompt!!.editable)
    }
}
