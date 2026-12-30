package org.loore.core.model

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.fixture

/** Port of the thread parts of `ModelDecodingTests`: the node detail, its tree, deep trees, the reply rows. */
class NodesTest {
    @Test
    fun nodeDetailTree() {
        val node = NodeDetail.parse(fixture("node_detail.json"))
        assertEquals(201084, node.id)
        assertEquals(NodeType.USER, node.nodeType)
        assertEquals(NodeAuthor(5, "seowriter"), node.user)
        assertEquals(AIUsage.CHAT, node.aiUsage)
        assertEquals(1, node.ancestors.size)
        val root = node.ancestors[0]
        assertTrue(root.systemPrompt.isSystemPrompt)
        assertEquals("textmode", root.systemPrompt.promptKey)
        assertEquals(2, node.children.size)
        val deepest = node.children.first().children.first().children.first()
        assertEquals(201088, deepest.id)
        assertEquals(NodeType.LLM, deepest.nodeType)
        assertEquals("claude-opus-5.5", deepest.llmModel)
        assertEquals(2, node.children.first().descendantCount)
    }

    /** `interrupted`: in the entry, above it, below it, in its status and in a quote of it. */
    @Test
    fun anAnswerThatWasSpokenOver() {
        val parts = """{"said": "I hear you.", "line": "You spoke here. Loore didn't say the rest:", "rest": "- [ ] Sleep"}"""
        val answer = """"content": "I hear you.\n- [ ] Sleep", "node_type": "llm", "interrupted": $parts"""
        val node = NodeDetail.parse("""{"id": 2, $answer, "ancestors": [{"id": 1, $answer}], "children": [{"id": 3, $answer, "children": []}]}""")
        val expected = SpokenOver("I hear you.", "You spoke here. Loore didn't say the rest:", "- [ ] Sleep")
        assertEquals(expected, node.spokenOver)
        assertEquals("copying and editing have all of it", "I hear you.\n- [ ] Sleep", node.content)
        assertEquals(expected, node.ancestors[0].spokenOver)
        assertEquals(expected, node.children[0].spokenOver)
        assertEquals("a card shows what was said", "I hear you.", expected.saidOnly)
        assertEquals(expected, LLMStatus.from(org.loore.core.json.LooreJson.parseObject("""{"node_id": 2, $answer}""")).spokenOver)

        val nothing = SpokenOver("", "You spoke before Loore did. It would have said:", "All of it.")
        assertEquals("You spoke before Loore did.", nothing.saidOnly)
        assertEquals("Loore didn't say this.", SpokenOver("", "Loore didn't say this:", "More.").saidOnly)
        for (none in listOf(""""interrupted": null""", """"llm_model": "m"""")) {
            assertNull(NodeDetail.parse("""{"id": 2, "content": "All.", $none}""").spokenOver)
        }
    }

    @Test
    fun aQuoteOfAnAnswerThatWasSpokenOver() {
        fun quote(said: String, rest: String) = QuotedNode(1, content = said + rest, spokenOver = SpokenOver(said, "Line:", rest))
        assertEquals("Said.", quote("Said.", "Rest.").excerpt)
        assertEquals(SpokenOver("Said.", "Line:", "r".repeat(250) + "..."), quote("Said.", "r".repeat(300)).parts)
        val long = quote("s".repeat(251), "Rest.")
        assertNull("what was said fills the card", long.parts)
        assertEquals("s".repeat(250) + "...", long.excerpt)
        assertEquals("nothing was said: the whole answer", "Rest.", quote("", "Rest.").excerpt)
    }

    @Test
    fun treeVariants() {
        val json = """
        {"id": 1, "content": "root", "node_type": "user", "created_at": "2026-09-30T10:00:00Z",
         "llm_task_status": "streaming_v2", "privacy_level": "public", "ai_usage": "train",
         "ancestors": [{"id": 0, "deleted": true, "deleted_at": "2026-09-29T10:00:00Z", "username": null,
                        "node_type": "user", "created_at": "2026-09-28T10:00:00Z", "child_count": 1,
                        "ai_usage": "chat", "privacy_level": "private", "is_system_prompt": false}],
         "children": [
           {"id": 2, "deleted": true, "deleted_at": "2026-09-30T11:00:00Z", "username": null, "node_type": "llm",
            "created_at": "2026-09-30T10:05:00Z", "child_count": 1, "descendant_count": 1,
            "children": [{"id": 3, "content": "kept", "node_type": "brand_new_type", "child_count": 0,
                          "created_at": "2026-09-30T10:06:00+00:00", "updated_at": "2026-09-30T10:06:00",
                          "username": "seowriter", "descendant_count": 0, "user_id": 5, "children": [],
                          "has_tts": false, "is_system_prompt": false}]},
           {"id": 4, "inaccessible": true}
         ]}
        """
        val node = NodeDetail.parse(json)
        assertEquals(TaskStatus("streaming_v2"), node.llmTaskStatus)
        assertEquals(PrivacyLevel.PUBLIC, node.privacyLevel)
        assertEquals(AIUsage.TRAIN, node.aiUsage)
        assertTrue(node.ancestors[0].deleted)
        assertNull(node.ancestors[0].content)
        assertTrue(node.children[0].deleted)
        assertEquals(NodeType("brand_new_type"), node.children[0].children[0].nodeType)
        assertFalse(NodeType("brand_new_type").isKnown)
        assertTrue(node.children[1].inaccessible)
        assertEquals(0, node.childCount)
    }

    @Test
    fun aChildThatDoesNotReadEmptiesItsSiblingsAsOnTheIPhone() {
        val json = """
        {"id": 1, "content": "root", "node_type": "user", "children": [
          {"id": 2, "content": "a", "children": [{"id": 3, "children": []}, {"content": "no id", "children": []}]},
          {"id": 4, "content": "b \"quoted\" {[", "children": [{"id": 5, "content": "c", "children": []}]},
          {"id": 6, "inaccessible": true}
        ], "ancestors": [{"id": 0, "children": [{"id": 99}]}]}
        """
        val node = NodeDetail.parse(json)
        assertEquals(listOf(2, 4, 6), node.children.map { it.id })
        assertEquals(emptyList<Int>(), node.children[0].children.map { it.id })
        assertEquals(listOf(5), node.children[1].children.map { it.id })
        assertEquals(listOf(0), node.ancestors.map { it.id })
    }

    /** A focal node with a single chain of [depth] replies below it. */
    private fun chain(depth: Int): String {
        val sb = StringBuilder("""{"id": 1, "content": "root", "node_type": "user", "child_count": 1, "children": [""")
        for (level in 1..depth) {
            // Content that looks like structure must not confuse the parser.
            sb.append("""{"id": ${level + 1}, "content": "level $level {\"children\": [ ] } \\", """)
            sb.append(""""node_type": "${if (level % 2 == 0) "llm" else "user"}", "child_count": 1, """)
            sb.append(""""descendant_count": ${depth - level}, "tool_calls_meta": [{"children": [1, 2]}], "children": [""")
        }
        repeat(depth) { sb.append("]}") }
        sb.append("]}")
        return sb.toString()
    }

    /** 3,000 levels (§12): well past any thread seen, enough to fail a recursive decoder. */
    @Test
    fun aDeepThreadDecodesWithoutRecursion() {
        val depth = 3_000
        val node = NodeDetail.parse(chain(depth))
        var count = 0
        var level = node.children.firstOrNull()
        var last: TreeNode? = null
        while (level != null) {
            count += 1
            assertEquals(count + 1, level.id)
            last = level
            level = level.children.firstOrNull()
        }
        assertEquals(depth, count)
        assertEquals("""level $depth {"children": [ ] } \""", last?.content)
        assertEquals(NodeType.LLM, last?.nodeType)
        val rows = ChildRow.flatten(node.children)
        assertEquals(depth, rows.size)
        assertTrue("a single chain is never indented", rows.all { row -> row.guides.none { it } })
    }

    @Test
    fun theJsonParserAloneRefusesSuchDepth() {
        val text = chain(3_000)
        val refused = runCatching { org.loore.core.json.LooreJson.parseObject(text) }.isFailure
        assertTrue("kotlinx.serialization stops at its nesting limit; the scan is why the app opens such threads", refused)
    }

    /** The scan's result equals reading the same answer as one nested JSON tree. */
    @Test
    fun theFlatDecodingMatchesTheNestedOne() {
        val tolerant = """
        {"id": 1, "content": "root", "node_type": "user", "children": [
          {"id": 2, "content": "a", "children": [{"id": 3, "children": []}, {"content": "no id", "children": []}]},
          {"id": 4, "content": "b \"quoted\" {[", "children": [{"id": 5, "content": "c", "children": []}]},
          {"id": 6, "inaccessible": true}
        ], "ancestors": [{"id": 0, "children": [{"id": 99}]}],
         "tool_calls_meta": [{"name": "x", "children": [{"id": 7}]}]}
        """
        fun shape(nodes: List<TreeNode>): String = ChildRow.flatten(nodes).joinToString(",") { "${it.key}:${it.guides}:${it.node?.content}" }
        for (text in listOf(fixture("node_detail.json"), tolerant)) {
            val nested = NodeDetail.from(org.loore.core.json.LooreJson.parseObject(text))
            val flat = NodeDetail.parse(text)
            assertEquals(nested.id, flat.id)
            assertEquals(nested.content, flat.content)
            assertEquals(nested.ancestors, flat.ancestors)
            assertEquals(shape(nested.children), shape(flat.children))
        }
        val flat = NodeDetail.parse(tolerant)
        assertEquals(listOf(2, 4, 6), flat.children.map { it.id })
        assertEquals(emptyList<Int>(), flat.children[0].children.map { it.id })
        assertEquals(listOf(5), flat.children[1].children.map { it.id })
    }

    @Test
    fun rowsAreDepthFirstWithSeparatorsBetweenSiblings() {
        val node = NodeDetail.parse(fixture("node_detail.json"))
        val rows = ChildRow.flatten(node.children, node.privacyLevel)
        assertEquals(listOf("n201086", "n201087", "n201088", "s201086", "n201085"), rows.map { it.key })
        // Two siblings at the top: that level is indented; the chain below them is not indented again.
        assertEquals(listOf(true), rows[0].guides)
        assertEquals(listOf(true, false), rows[1].guides)
        assertTrue(rows[3].isSeparator)
        assertEquals(ChildRow.MARGIN, ChildRow.indent(rows[3]))
        assertEquals(ChildRow.MARGIN + ChildRow.RULE + ChildRow.PADDING, ChildRow.indent(rows[0]))
        assertEquals(PrivacyLevel.PRIVATE, rows[0].parentPrivacy)
    }

    /**
     * The Beta walk of 2026-12-12 (#897): a first reflection's first message,
     * which Loore prepared and no model wrote, was labelled with a model's
     * name. The server marks it `by_loore` in the node, its ancestors and
     * children and the Log; the stored model is unchanged (the thread's next
     * reply picks it up on the server). Absent, it is false.
     */
    @Test
    fun aMessageLoorePreparedIsMarked() {
        val node = NodeDetail.parse(
            """
            {"id": 22, "content": "An answer.", "node_type": "user", "user": {"id": 5, "username": "ana"},
             "ancestors": [{"id": 21, "content": "Welcome. Are you ready?", "node_type": "llm", "llm_model": "gpt-6-luna",
                            "by_loore": true, "username": "gpt-6-luna"}],
             "children": [{"id": 23, "content": "A reply.", "node_type": "llm", "llm_model": "gpt-6-luna", "username": "gpt-6-luna",
                           "children": []}]}
            """.trimIndent(),
        )
        assertFalse(node.byLoore)
        assertTrue(node.ancestors.single().byLoore)
        assertEquals("gpt-6-luna", node.ancestors.single().llmModel)
        assertFalse(node.children.single().byLoore)
        val prepared = NodeDetail.parse(
            """{"id": 21, "content": "Welcome.", "node_type": "llm", "llm_model": "gpt-6-luna", "by_loore": true,
               "user": {"id": 3, "username": "gpt-6-luna"}, "children": [{"id": 22, "content": "x", "by_loore": true, "children": []}]}""",
        )
        assertTrue(prepared.byLoore)
        assertEquals("gpt-6-luna", prepared.llmModel)
        assertTrue(prepared.children.single().byLoore)
        val card = LogCard.from(org.loore.core.json.LooreJson.parseObject(
            """{"id": 21, "preview": "Welcome.", "node_type": "llm", "llm_model": "gpt-6-luna", "by_loore": true, "username": "gpt-6-luna"}""",
        ))
        assertTrue(card.byLoore)
        assertFalse(LogCard.from(org.loore.core.json.LooreJson.parseObject("""{"id": 2, "by_loore": null}""")).byLoore)
    }
}
