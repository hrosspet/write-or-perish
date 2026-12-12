package org.loore.core.feature

import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.json.LooreJson
import org.loore.core.nav.WorkspaceDocument

/** `GET /api/artifacts/` after #603: built-ins and the digest not deletable, custom kinds deletable. */
private const val LIST_JSON = """
{"artifacts":[
 {"id":null,"kind":"predictions","title":"Predictions","content":"","created_at":null,"deletable":false},
 {"id":null,"kind":"ai_preferences","title":"AI Interaction Preferences","content":"","created_at":null,"deletable":false},
 {"id":11,"kind":"external_digest","title":"Saved References Digest","content":"x","created_at":"2026-11-04T08:00:00Z","deletable":false},
 {"id":12,"kind":"intentions","title":"Intentions","content":"x","created_at":"2026-11-03T08:00:00Z","deletable":false},
 {"id":13,"kind":"landlord-case","title":"Landlord Case","content":"x","created_at":"2026-10-28T08:00:00Z","deletable":true},
 {"id":14,"kind":"loore-development-map","title":"Loore Development Map","content":"x","created_at":"2026-10-05T08:00:00Z","deletable":true},
 {"id":15,"kind":"memory","title":"Memory","content":"x","created_at":"2026-11-05T08:00:00Z","deletable":false},
 {"id":16,"kind":"scratchpad","title":"Scratchpad","content":"x","created_at":"2026-11-05T08:00:00Z","deletable":false},
 {"id":17,"kind":"winter-solstice-gathering","title":"Winter Solstice Gathering","content":"x","created_at":"2026-10-30T08:00:00Z","deletable":true}
],"deleted_kinds":["old-notes"]}
"""

/** The bubbles' order and menus and the selection after a delete (port of `ArtifactMenuTests`). */
class ArtifactMenuTest {
    private fun row() = WorkspaceMenu.bubbles(ArtifactList.from(LooreJson.parseObject(LIST_JSON)).artifacts)
    private fun items(title: String) = WorkspaceMenu.items(row().first { it.title == title })

    @Test
    fun theRowKeepsTheWebsOrder() {
        assertEquals(
            listOf(
                "Profile", "Intentions", "Todo", "Predictions", "Memory", "Scratchpad", "AI Interaction Preferences",
                "Landlord Case", "Loore Development Map", "Saved References Digest", "Winter Solstice Gathering", "+",
            ),
            row().map { it.title },
        )
    }

    @Test
    fun customArtifactsGetEditAndDeleteTheRestEditOnly() {
        for (title in listOf("Landlord Case", "Loore Development Map", "Winter Solstice Gathering")) {
            assertEquals(title, listOf(WorkspaceMenuItem.EDIT, WorkspaceMenuItem.DELETE), items(title))
        }
        for (title in listOf("Intentions", "Predictions", "Memory", "Scratchpad", "AI Interaction Preferences", "Saved References Digest", "Profile", "Todo")) {
            assertEquals(title, listOf(WorkspaceMenuItem.EDIT), items(title))
        }
        assertEquals(emptyList<WorkspaceMenuItem>(), items("+"))
    }

    @Test
    fun aListWithoutDeletableOffersNoDeleteAndAnUntitledOneShowsItsKind() {
        val list = ArtifactList.from(LooreJson.parseObject("""{"artifacts":[{"id":3,"kind":"my-notes","title":"My Notes","content":"x"}]}"""))
        assertEquals(emptyList<String>(), list.deletedKinds)
        val bubble = WorkspaceMenu.bubbles(list.artifacts).first { it.document == WorkspaceDocument.Artifact("my-notes") }
        assertEquals(listOf(WorkspaceMenuItem.EDIT), WorkspaceMenu.items(bubble))
        val untitled = WorkspaceMenu.bubbles(listOf(ArtifactDoc("zeta-notes", title = "", deletable = true)))
        assertEquals("zeta-notes", untitled.first { it.document == WorkspaceDocument.Artifact("zeta-notes") }.title)
    }

    @Test
    fun deletingTheOpenArtifactOpensTheNextOrThePreviousBubble() {
        val digest = WorkspaceDocument.Artifact("external_digest")
        assertEquals(digest, WorkspaceMenu.selectionAfterDeleting("loore-development-map", WorkspaceDocument.Artifact("loore-development-map"), row()))
        assertEquals(digest, WorkspaceMenu.selectionAfterDeleting("winter-solstice-gathering", WorkspaceDocument.Artifact("winter-solstice-gathering"), row()))
        val small = WorkspaceMenu.bubbles(listOf(ArtifactDoc("memory", title = "Memory"), ArtifactDoc("solo", title = "Solo", deletable = true)))
        assertEquals(WorkspaceDocument.Artifact("memory"), WorkspaceMenu.selectionAfterDeleting("solo", WorkspaceDocument.Artifact("solo"), small))
        assertNull(WorkspaceMenu.selectionAfterDeleting("landlord-case", WorkspaceDocument.Artifact("memory"), row()))
        assertNull(WorkspaceMenu.selectionAfterDeleting("landlord-case", WorkspaceDocument.Profile, row()))
    }

    @Test
    fun theDialogSaysWhatGoesAndNothingOfTheGracePeriod() {
        val body = ArtifactTexts.deleteBody("Loore Development Map", unsavedEdits = false)
        assertEquals("Loore Development Map and its version history will be removed. The AI will no longer see it.", body)
        assertFalse(body.contains("30"))
        assertTrue(ArtifactTexts.deleteBody("Notes", unsavedEdits = true).endsWith("The AI will no longer see it. Your unsaved edits go with it."))
    }

    @Test
    fun kindsSortTitleAndSlug() {
        val items = listOf(
            "memory" to "Memory", "zeta" to "Zeta", "alpha" to null, "scratchpad" to "Scratchpad", "b" to "",
            "intentions" to "Intentions", "ai_preferences" to "AI Preferences", "Beta" to "beta",
            "custom" to "Custom", "predictions" to "Predictions", "aa" to "Ärger",
        )
        assertEquals(
            listOf("intentions", "predictions", "memory", "scratchpad", "ai_preferences", "alpha", "aa", "b", "Beta", "custom", "zeta"),
            items.sortedWith { a, b -> ArtifactKinds.compare(a.first, a.second, b.first, b.second) }.map { it.first },
        )
        assertEquals(listOf("alpha", "Ärger", "beta", "Zeta"), listOf("Zeta", "beta", "Ärger", "alpha").sortedWith(ArtifactKinds.titleComparator))
        assertEquals("Ai Preferences", ArtifactKinds.titleFromKind("ai_preferences"))
        assertEquals("My Kind", ArtifactKinds.titleFromKind("my-kind"))
        assertEquals("X2y", ArtifactKinds.titleFromKind("x2y"))
        assertEquals("CaféX", ArtifactKinds.titleFromKind("caféx"))
        assertTrue(ArtifactKinds.isValidKind("reading_list-2"))
        assertTrue(ArtifactKinds.isValidKind("9"))
        assertTrue(ArtifactKinds.isValidKind("a".repeat(48)))
        assertFalse(ArtifactKinds.isValidKind("a".repeat(49)))
        for (bad in listOf("-lead", "_lead", "Upper", "", "kind\n")) assertFalse(bad, ArtifactKinds.isValidKind(bad))
        assertEquals("my-kind-", ArtifactKinds.sanitizeKindInput("My Kind!"))
        assertEquals("emoji--x", ArtifactKinds.sanitizeKindInput("emoji😀x"))
        assertEquals("i-stanbul", ArtifactKinds.sanitizeKindInput("İstanbul"))
        assertEquals("ok_kind-1", ArtifactKinds.sanitizeKindInput("ok_kind-1"))
    }
}

/** The history rows' labels and the version list's ids (port of `testVersionLabel`). */
class VersionLabelsTest {
    @Test
    fun versionLabel() {
        assertEquals("Manual edit", VersionLabels.versionLabel("user", null))
        assertEquals("Manual edit", VersionLabels.versionLabel("manual", "update"))
        assertEquals("Reverted", VersionLabels.versionLabel("revert", null))
        assertEquals("Orient session", VersionLabels.versionLabel("orient_session", null))
        assertEquals("Voice", VersionLabels.versionLabel("voice_session", null))
        assertEquals("Imported", VersionLabels.versionLabel("import", null))
        assertEquals("Auto-updated (gpt-5)", VersionLabels.versionLabel("gpt-5", "update"))
        assertEquals("Iterative build (gpt-5)", VersionLabels.versionLabel("gpt-5", "iterative"))
        assertEquals("Integrated profile (gpt-5)", VersionLabels.versionLabel("gpt-5", "integration"))
        assertEquals("Auto-generated (gpt-5)", VersionLabels.versionLabel("gpt-5", null))
        assertEquals("Auto-generated (null)", VersionLabels.versionLabel(null, null))
    }

    @Test
    fun versionIdsAndTheSecondLine() {
        val list = VersionSummary.list(
            LooreJson.parseObject(
                """{"versions":[{"id":"default","version_number":0},{"id":"7","version_number":"2","source_tokens_used":12345,"generated_by":"user"},{"id":9.0,"version_number":3}]}""",
            ),
        )
        assertEquals(listOf(VersionId.FileDefault, VersionId.Row(7), VersionId.Row(9)), list.map { it.id })
        assertEquals(listOf(0, 2, 3), list.map { it.versionNumber })
        assertEquals("File default · Auto-generated (null)", VersionLabels.secondLine(list[0]))
        assertEquals("File default · Manual edit · ~12,345 source tokens", VersionLabels.secondLine(list[1]))
        assertEquals("text", VersionSummary.content(LooreJson.parseObject("""{"artifact":{"content":"text"}}""")))
    }
}

/** Port of `intentions.test.js` / `IntentionsParserTests` (with neutral sample text). */
class IntentionsParserTest {
    private val sample = """
        # Endorsed
        ## Help people become more intentional through Loore
        *held since early — active*
        The meta-intention.

        ## Finish the garden shed
        *held since early — fulfilled 2026-06-25*
        The roof went on before the rain, so the tools can't rust.
        - 2026-06-25: User confirmed this is fulfilled.

        # Inferred
        ## Keep a steady writing practice
        *noticed early — inferred, unconfirmed*
        Mornings, before the phone.
    """.trimIndent()

    @Test
    fun splitsIntoSectionsWithEntries() {
        val sections = IntentionsParser.parse(sample)
        assertEquals(listOf("Endorsed", "Inferred"), sections.map { it.title })
        assertEquals(listOf(2, 1), sections.map { it.entries.size })
        val shed = sections[0].entries[1]
        assertEquals("Finish the garden shed", shed.name)
        assertEquals("held since early — fulfilled 2026-06-25", shed.status)
        assertTrue(shed.body.joinToString(" ").contains("can't rust"))
        assertEquals(listOf("2026-06-25: User confirmed this is fulfilled."), shed.notes)
        val meta = sections[0].entries[0]
        assertEquals(listOf("The meta-intention."), meta.body)
        assertEquals(emptyList<String>(), meta.notes)
    }

    @Test
    fun noEntriesAndLooseEntries() {
        assertFalse(IntentionsParser.parse("just some freeform text, no headings").any { it.entries.isNotEmpty() })
        assertEquals(
            listOf(IntentionsParser.Section("", listOf(IntentionsParser.Entry("Loose", "quietly held", listOf("body", "*not a status now*"))))),
            IntentionsParser.parse("## Loose\n_quietly held_\nbody\n*not a status now*"),
        )
        assertEquals(emptyList<IntentionsParser.Section>(), IntentionsParser.parse(null))
    }

    @Test
    fun statusState() {
        assertEquals(IntentionsParser.Status.FULFILLED, IntentionsParser.statusState("held since early — Fulfilled 2026-06-25"))
        assertEquals(IntentionsParser.Status.RELEASED, IntentionsParser.statusState("released 2026-07-01"))
        assertEquals(IntentionsParser.Status.INFERRED, IntentionsParser.statusState("noticed early — inferred, unconfirmed"))
        assertEquals(IntentionsParser.Status.INFERRED, IntentionsParser.statusState("Unconfirmed"))
        assertEquals(IntentionsParser.Status.ACTIVE, IntentionsParser.statusState("held since early — active"))
        assertEquals(IntentionsParser.Status.ACTIVE, IntentionsParser.statusState(null))
    }
}

/** The store's delete, deleted links, and the artifact page's Save (ports of `ArtifactsStoreDeletionTests`, #799). */
class ArtifactsStoreTest : StubbedAppTest() {
    private val store = ArtifactsStore(app.api)

    private suspend fun load() {
        backend.stub { json(200, LIST_JSON) }
        store.refresh()
    }

    @Test
    fun deleteSendsADeleteAndTheCallerRemovesTheBubble() = test {
        load()
        backend.stub { json(200, """{"deleted":"landlord-case","versions":6,"grace_days":30}""") }
        assertEquals(ArtifactsStore.DeleteResult.Deleted, store.delete("landlord-case"))
        assertEquals("DELETE /api/artifacts/landlord-case", calls.last())
        assertNotNull(store.artifact("landlord-case"))
        store.markDeleted("landlord-case")
        assertNull(store.artifact("landlord-case"))
        assertTrue(store.isDeleted("landlord-case"))
        assertNull(store.resolve("landlord-case"))
    }

    @Test
    fun aKindDeletedElsewhereCountsAsDoneAndRefusalsSayWhy() = test {
        load()
        backend.stub { json(404, """{"error":"This artifact was deleted.","deleted":true}""") }
        assertEquals(ArtifactsStore.DeleteResult.Deleted, store.delete("landlord-case"))
        backend.stub { json(403, """{"error":"Built-in artifacts can't be deleted."}""") }
        assertEquals(ArtifactsStore.DeleteResult.Failed("Built-in artifacts can't be deleted."), store.delete("memory"))
        backend.stub { json(404, """{"error":"Artifact not found"}""") }
        assertEquals(ArtifactsStore.DeleteResult.Failed("Artifact not found"), store.delete("nope"))
        backend.stub { okhttp3.mockwebserver.MockResponse().setResponseCode(500).setBody("<html></html>") }
        assertEquals(ArtifactsStore.DeleteResult.Failed(ArtifactsStore.DELETE_FAILED_MESSAGE), store.delete("landlord-case"))
        assertEquals(9, store.artifacts.size)
        assertFalse(store.isDeleted("landlord-case"))
    }

    @Test
    fun deletedKindsAndUnusedNames() = test {
        load()
        assertTrue(store.isDeleted("old-notes"))
        assertNull(store.resolve("old-notes"))
        assertEquals(15, store.resolve("memory")?.rowId)
        val unused = store.resolve("fresh-idea")
        assertEquals("Fresh Idea", unused?.title)
        assertEquals(false, unused?.exists)
        store.markDeleted("landlord-case")
        backend.stub {
            json(200, """{"artifacts":[{"id":40,"kind":"landlord-case","title":"Landlord Case","content":"new","created_at":"2026-11-06T09:00:00Z","deletable":true}],"deleted_kinds":[]}""")
        }
        store.refresh()
        assertFalse(store.isDeleted("landlord-case"))
        assertEquals(40, store.resolve("landlord-case")?.rowId)
    }

    @Test
    fun aListFetchedBeforeTheDeleteDoesNotBringTheBubbleBack() = test {
        load()
        val fresh = LIST_JSON.lines().filter { !it.contains("\"kind\":\"landlord-case\"") }.joinToString("\n")
            .replace("\"deleted_kinds\":[\"old-notes\"]", "\"deleted_kinds\":[\"old-notes\",\"landlord-case\"]")
        val lists = ArrayDeque(listOf(LIST_JSON, fresh))
        backend.stub {
            // The first list was on its way when the delete landed.
            if (lists.size == 2) kotlinx.coroutines.runBlocking(main) { store.markDeleted("landlord-case") }
            json(200, lists.removeFirst())
        }
        val before = backend.seen.count { it.call == "GET /api/artifacts/" }
        store.refresh()
        assertEquals(2, backend.seen.count { it.call == "GET /api/artifacts/" } - before)
        assertTrue(store.isDeleted("landlord-case"))
    }

    @Test
    fun theSaveSendsTheTextTheFormOpenedOnAndARefusalKeepsTheText() = test {
        load()
        backend.stub { r ->
            when (r.call) {
                "PUT /api/artifacts/memory" -> json(409, """{"error":"changed","code":"content_changed"}""")
                "GET /api/artifacts/memory/versions" -> json(200, """{"versions":[{"id":1,"version_number":1},{"id":2,"version_number":2}]}""")
                else -> json(200, LIST_JSON)
            }
        }
        val page = ArtifactPageModel("memory", app, store, scope)
        page.load()
        assertEquals(2, page.state.value.versionNumber)
        page.startEditing()
        assertFalse(page.dirty)
        page.setContent("x and mine")
        page.setDescription("  facts  ")
        assertTrue(page.dirty)
        assertNull(page.save())
        val sent = body("PUT /api/artifacts/memory")!!
        assertEquals("x", sent["base_content"]?.jsonPrimitive?.content)
        assertEquals("facts", sent["description"]?.jsonPrimitive?.content)
        assertEquals("user", sent["generated_by"]?.jsonPrimitive?.content)
        assertTrue(page.state.value.newerVersion)
        assertEquals(ArtifactTexts.NEWER_ARTIFACT_EDIT_MESSAGE, page.state.value.saveError)
        assertEquals("x and mine", page.state.value.content)
        assertTrue(page.state.value.editing)
        assertTrue(eventually { calls.contains("POST /api/artifacts/memory/viewed") })
    }

    @Test
    fun aNewArtifactNeedsAValidKindAndADescriptionAndOpensWhenSaved() = test {
        load()
        backend.stub { r -> if (r.method == "PUT") json(200, """{"artifact":{"id":50}}""") else json(200, LIST_JSON) }
        val page = ArtifactPageModel(null, app, store, scope)
        assertTrue(page.state.value.editing)
        page.setNewKind("Reading List")
        assertEquals("reading-list", page.state.value.newKind)
        page.setContent("books")
        assertFalse(page.saveEnabled)
        page.setDescription("What I read")
        assertTrue(page.saveEnabled)
        assertEquals(WorkspaceDocument.Artifact("reading-list"), page.save())
        val sent = body("PUT /api/artifacts/reading-list")!!
        assertFalse(sent.containsKey("base_content"))
        assertFalse(page.state.value.editing)
        assertEquals(1, app.signals.artifactsChanged.value)
    }
}
