package org.loore.core.feature

import kotlinx.coroutines.launch
import kotlinx.coroutines.yield
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.markdown.MarkdownEdits
import java.util.concurrent.TimeUnit

/** The todo list's saves: the revision rules (#476, #477, #795, #430) and the sections. */
class TodoTest : StubbedAppTest() {
    private fun doc(content: String, revision: String) =
        """{"todo":{"id":1,"content":${kotlinx.serialization.json.JsonPrimitive(content)},"revision":"$revision","generated_by":"user"}}"""

    @Test
    fun aTickIsSavedOnTheShownRevision() = test {
        backend.stub { r ->
            when (r.method) {
                "GET" -> json(200, doc("## Today\n- [ ] milk", "r1"))
                else -> json(200, doc("## Today\n- [x] milk", "r2"))
            }
        }
        val model = TodoModel(app, scope)
        model.fetch()
        val item = TodoSections.parse(model.todo.value?.content).single().items.single()
        assertTrue(model.toggle(item))
        val sent = body("PATCH /api/todo/")!!
        assertEquals("## Today\n- [x] milk", sent["content"]?.jsonPrimitive?.content)
        assertEquals("r1", sent["base_revision"]?.jsonPrimitive?.content)
        assertEquals("r2", model.todo.value?.revision)
    }

    @Test
    fun aTickRefusedForANewerListIsUndoneWithAToast() = test {
        backend.stub { r ->
            when (r.method) {
                "GET" -> json(200, doc("- [ ] milk", "r1"))
                else -> json(409, """{"error":"changed","code":"todo_changed","todo":{"id":1,"content":"- [ ] milk\n- [ ] eggs","revision":"r3"}}""")
            }
        }
        val model = TodoModel(app, scope)
        model.fetch()
        assertFalse(model.toggle(TodoSections.parse(model.todo.value?.content).single().items.single()))
        assertEquals("- [ ] milk", model.todo.value?.content)
        assertEquals(TodoModel.NEWER_TODO_MESSAGE, app.toasts.toasts.value.last().message)
    }

    @Test
    fun quickAddFetchesTheNewestListAndRetriesOnceOnAConflict() = test {
        var patches = 0
        backend.stub { r ->
            when (r.method) {
                "GET" -> json(200, doc("## Today\n- [ ] a", "r2"))
                else -> {
                    patches += 1
                    if (patches == 1) json(409, """{"code":"todo_changed","todo":{"id":1,"content":"## Today\n- [ ] a\n- [ ] b","revision":"r3"}}""")
                    else json(200, doc("## Today\n- [ ] a\n- [ ] b\n- [ ] c", "r4"))
                }
            }
        }
        val model = TodoModel(app, scope)
        model.fetch()
        assertTrue(model.quickAdd(" c "))
        assertEquals(2, patches)
        val last = backend.seen.last { it.method == "PATCH" }.json!!
        assertEquals("## Today\n- [ ] a\n- [ ] b\n- [ ] c", last["content"]?.jsonPrimitive?.content)
        assertEquals("r3", last["base_revision"]?.jsonPrimitive?.content)
    }

    @Test
    fun theEditorsSaveSendsItsRevisionAndAConflictBringsTheNewest() = test {
        backend.stub { r ->
            when (r.method) {
                "GET" -> json(200, doc("- [ ] a", "r1"))
                else -> json(409, """{"code":"todo_changed","todo":{"id":1,"content":"- [ ] newer","revision":"r2"}}""")
            }
        }
        val model = TodoModel(app, scope)
        val opened = model.fetch()
        val result = model.save("- [ ] mine", opened)
        assertEquals(TodoModel.SaveResult.Changed(TodoDoc(1, "- [ ] newer", revision = "r2")), result)
        val sent = body("PUT /api/todo/")!!
        assertEquals("user", sent["generated_by"]?.jsonPrimitive?.content)
        assertEquals("r1", sent["base_revision"]?.jsonPrimitive?.content)
        assertEquals("- [ ] newer", model.todo.value?.content)
        model.keep("- [ ] mine")
        model.keep("- [ ] mine")
        assertEquals(listOf("- [ ] mine"), model.keptTexts.value)
    }

    @Test
    fun twoQuickTicksAreSavedOneAfterTheOther() = test {
        var revision = 1
        backend.stub { r ->
            when (r.method) {
                "GET" -> json(200, doc("- [ ] a\n- [ ] b", "r1"))
                else -> {
                    revision += 1
                    json(200, doc(r.json?.get("content")?.jsonPrimitive?.content ?: "", "r$revision"))
                        .setHeadersDelay(100, TimeUnit.MILLISECONDS)
                }
            }
        }
        val model = TodoModel(app, scope)
        model.fetch()
        val items = TodoSections.parse(model.todo.value?.content).single().items
        val first = launch { model.toggle(items[0]) }
        yield()
        val second = launch { model.toggle(items[1]) }
        first.join()
        second.join()
        val patches = backend.seen.filter { it.method == "PATCH" }.map { it.json!! }
        assertEquals(listOf("r1", "r2"), patches.map { it["base_revision"]?.jsonPrimitive?.content })
        assertEquals("- [x] a\n- [x] b", model.todo.value?.content)
    }

    /** Review 3, finding 1: the editor's text, its base and the open question live in the (session-kept) model. */
    @Test
    fun theEditorAndItsQuestionLiveInTheModel() = test {
        backend.stub { r ->
            when (r.method) {
                "GET" -> json(200, doc("- [ ] a", "r1"))
                else -> json(409, """{"code":"todo_changed","todo":{"id":1,"content":"- [ ] newer","revision":"r2"}}""")
            }
        }
        val model = TodoModel(app, scope)
        model.openEditor(model.fetch())
        model.setEditorText("- [ ] mine")
        model.saveEditor()
        assertEquals("r1", body("PUT /api/todo/")?.get("base_revision")?.jsonPrimitive?.content)
        assertEquals("r2", model.conflict.value?.revision)
        assertEquals("the text stays in the editor", "- [ ] mine", model.editor.value?.text)
        model.showNewest()
        assertEquals(listOf("- [ ] mine"), model.keptTexts.value)
        assertEquals("- [ ] newer", model.editor.value?.text)
        assertEquals("r2", model.editor.value?.openedOn?.revision)
        assertEquals(null, model.conflict.value)
        // "Save mine anyway" saves over the newest version.
        model.setEditorText("- [ ] mine again")
        backend.stub { r -> if (r.method == "GET") json(200, doc("- [ ] newer", "r2")) else json(409, """{"code":"todo_changed","todo":{"id":1,"content":"- [ ] newest","revision":"r3"}}""") }
        model.saveEditor()
        backend.stub { json(200, doc("- [ ] mine again", "r4")) }
        model.saveMineAnyway()
        assertEquals("r3", body("PUT /api/todo/")?.get("base_revision")?.jsonPrimitive?.content)
        assertEquals("saved: the editor closes", null, model.editor.value)
    }

    @Test
    fun theHistoryListsVersionsLoadsTextAndReverts() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/todo/versions" -> json(200, """{"versions":[{"id":8,"version_number":2},{"id":7,"version_number":1}]}""")
                "GET /api/todo/versions/7" -> json(200, """{"todo":{"id":7,"content":"- [ ] old"}}""")
                "POST /api/todo/revert/7" -> json(200, doc("- [ ] old", "r9"))
                else -> json(404, "{}")
            }
        }
        var adopted: TodoDoc? = null
        val source = VersionHistorySource.todo(app.api) { adopted = it }
        assertEquals("Todo History", source.title)
        val versions = source.loadVersions()
        assertEquals(listOf(2, 1), versions.map { it.versionNumber })
        assertEquals("- [ ] old", source.loadContent(versions[1]))
        source.revert!!(versions[1])
        assertEquals("r9", adopted?.revision)
    }

    @Test
    fun sectionsNestByIndentAndQuickAddMakesToday() {
        val sections = TodoSections.parse("intro\n## Today\n- [ ] a\n  - [x] a1\n- b\n## Later\n- [ ] c")
        assertEquals(listOf("Today", "Later"), sections.map { it.title })
        assertEquals(listOf("a1"), sections[0].items[0].children.map { it.text })
        assertEquals(true, sections[0].items[0].children[0].checked)
        assertEquals(null, sections[0].items[1].checked)
        assertEquals(4, TodoSections.countAll(sections.flatMap { it.items }))
        assertEquals("## Today\n\n- [ ] new\n\n## Later\n- [ ] c\n", MarkdownEdits.appendItemToSection("## Later\n- [ ] c", "Today", "new", createAtStart = true))
        assertEquals("## Today\n- [ ] a\n- [ ] new\n\n## Later", MarkdownEdits.appendItemToSection("## Today\n- [ ] a\n\n## Later", "Today", "new"))
        assertEquals("edited manually", TodoSections.updatedByLabel("user"))
    }
}
