package org.loore.core.markdown

import kotlinx.coroutines.ExecutorCoroutineDispatcher
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.async
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.json.LooreJson
import org.loore.core.net.ApiError
import org.loore.core.state.AppEnvironment
import java.util.concurrent.Executors

/** Ports of `NodeLinksTests` (the web's nodeLinks.test.js) and the bare-link check. */
class NodeLinksTest {
    private val main: ExecutorCoroutineDispatcher = Executors.newSingleThreadExecutor().asCoroutineDispatcher()
    private val scope = CoroutineScope(SupervisorJob() + main)

    @After
    fun tearDown() {
        scope.cancel()
        main.close()
    }

    @Test
    fun recognisesLooreHostsTheCurrentOriginAndRelativePaths() {
        val origin = "http://localhost:3001"
        assertEquals(24621, NodeLinks.nodeId("https://loore.org/node/24621"))
        assertEquals(7, NodeLinks.nodeId("https://www.loore.org/node/7/"))
        assertEquals(3, NodeLinks.nodeId("https://staging.loore.org/node/3"))
        assertEquals(12, NodeLinks.nodeId("http://localhost:3001/node/12", origin))
        assertEquals(5, NodeLinks.nodeId("/node/5"))
        for (bad in listOf("https://example.com/node/5", "https://loore.org/about", "https://loore.org/node/abc",
            "https://loore.org/node/5/edit", "mailto:x@loore.org", "", null)) {
            assertNull(bad, NodeLinks.nodeId(bad))
        }
        assertNull(NodeLinks.nodeId("http://localhost:3002/node/12", origin))
        assertTrue(NodeLinks.isBare("https://loore.org/node/5/", "https://loore.org/node/5"))
        assertFalse(NodeLinks.isBare("my entry", "https://loore.org/node/5"))
    }

    private fun title(json: String) = NodeTitle.titles(LooreJson.parseObject(json))

    @Test
    fun sameTurnLookupsShareOneRequestAndAreKept() = runBlocking(main) {
        val requests = mutableListOf<List<Int>>()
        val store = NodeTitleStore(scope) { ids ->
            requests += ids
            title("""{"titles":{"1":{"id":1,"title":"One"},"2":null}}""")
        }
        val a = async { store.lookup(1) }
        val b = async { store.lookup(2) }
        val c = async { store.lookup(1) }
        assertEquals(NodeTitleRecord.Title("One"), a.await())
        assertEquals(NodeTitleRecord.Inaccessible, b.await())
        assertEquals(NodeTitleRecord.Title("One"), c.await())
        assertEquals(1, requests.size)
        assertEquals(setOf(1, 2), requests[0].toSet())
        assertEquals(NodeTitleRecord.Title("One"), store.record(1))
        store.lookup(1)
        assertEquals(1, requests.size)
    }

    @Test
    fun aFailedLookupIsNotKeptAndDeletedAndUntitledAreTold() = runBlocking(main) {
        var calls = 0
        val store = NodeTitleStore(scope) { ids ->
            calls += 1
            if (calls == 1) throw ApiError.Transport(ApiError.TransportKind.OFFLINE, "offline")
            title("""{"titles":{"9":{"id":9,"title":"Nine"},"10":{"id":10,"deleted":true},"11":{"id":11,"title":""}}}""")
        }
        assertNull(store.lookup(9))
        assertNull(store.records.value[9])
        assertEquals(NodeTitleRecord.Title("Nine"), store.lookup(9))
        assertEquals(NodeTitleRecord.Deleted, store.lookup(10))
        assertEquals(NodeTitleRecord.Untitled, store.lookup(11))
    }

    @Test
    fun moreThanFiftyIdsGoInBatches() = runBlocking(main) {
        val sizes = mutableListOf<Int>()
        val store = NodeTitleStore(scope) { ids ->
            sizes += ids.size
            emptyMap()
        }
        val all = (1..120).map { id -> async { store.lookup(id) } }
        all.forEach { assertEquals(NodeTitleRecord.Inaccessible, it.await()) }
        assertEquals(listOf(50, 50, 20), sizes)
    }
}

/** #441: which images load without a tap (port of `MarkdownImageSourceTests`). */
class MarkdownImageSourceTest {
    private fun classify(s: String) = MarkdownImageSource.classify(s, AppEnvironment.PRODUCTION)

    @Test
    fun looreMediaLoadsEverythingElseWaitsForATap() {
        assertEquals(MarkdownImageSource.Own("https://loore.org/media/user/1/node/2/pic.png"), classify("/media/user/1/node/2/pic.png"))
        assertEquals(MarkdownImageSource.Own("https://loore.org/media/a/b.png?v=3"), classify("https://loore.org/media/a/b.png?v=3"))
        assertEquals(MarkdownImageSource.Own("https://staging.loore.org/media/a.png"), classify("https://staging.loore.org/media/a.png"))
        val url = "https://evil.example/p.png?q=private%20text"
        assertEquals(MarkdownImageSource.Remote(url, "evil.example"), classify(url))
        assertEquals(MarkdownImageSource.Remote("http://Evil.Example:8080/p.png", "evil.example:8080"), classify("http://Evil.Example:8080/p.png"))
        assertEquals("loore.org.evil.example", (classify("https://loore.org.evil.example/media/a.png") as MarkdownImageSource.Remote).host)
        for (source in listOf("/auth/logout", "/media/../auth/logout", "/media/%2e%2e/auth/logout", "/media/..%2fauth/logout",
            "https://loore.org/api/nodes/1", "https://loore.org/media/")) {
            val r = classify(source)
            assertTrue(source, r is MarkdownImageSource.Remote && r.host == "loore.org")
        }
        for (none in listOf("", "  ", "javascript:alert(1)", "data:image/png;base64,AAAA", "//evil.example/p.png")) {
            assertEquals(none, MarkdownImageSource.None, classify(none))
        }
    }
}

/** Port of `MarkdownLinkedImagesTests` (the web's markdownLinkedImages.test.js). */
class MarkdownLinkedImagesTest {
    private val img = "![A pic](https://cdn.example.com/image/fetch/w_1456/https%3A%2F%2Fmedia.example%2Fpic.jpeg)"
    private val href = "https://cdn.example.com/image/fetch/https%3A%2F%2Fmedia.example%2Fpic.jpeg"
    private val broken = "[\n\n$img\n\n]($href)"
    private val fixed = "[$img]($href)"
    private fun normalize(s: String) = MarkdownLinkedImages.normalize(s)

    @Test
    fun theBrokenShapeBecomesALinkAroundAnImage() {
        assertEquals("Intro\n\n$fixed\n\nOutro", normalize("Intro\n\n$broken\n\nOutro"))
        assertEquals("$fixed\n\ntext\n\n$fixed", normalize("$broken\n\ntext\n\n$broken"))
        assertEquals(fixed, normalize("[\n\n$img]($href)"))
        assertEquals(fixed, normalize("[$img\n\n]($href)"))
        val blocks = MarkdownModel.parse("Intro\n\n$broken\n")
        assertEquals(2, blocks.size)
        val link = (blocks[1] as MdBlock.Paragraph).inlines.single() as MdInline.Link
        assertEquals(href, link.destination)
        assertTrue(link.children.any { it is MdInline.Image })
    }

    @Test
    fun codeAndNormalMarkdownStayAsTheyAre() {
        for (text in listOf("Before\n\n```\n$broken\n```\n\nAfter", "~~~md\n$broken\n~~~", "```\n$broken", "Use `[\n$img\n]($href)` like so")) {
            assertEquals(text, normalize(text))
        }
        assertEquals("```\ncode\n```\n\n$fixed", normalize("```\ncode\n```\n\n$broken"))
        for (text in listOf("See [this](https://a.example/x) and [that](https://b.example).", img, fixed, "[ $img text ]($href)",
            "[\n$img\n]($href)", "[\n\n$img\n\n$img\n\n]($href)", "- [ ] a task\n- [x] done", "[ ]\n\n![a](b)\n\n(c)")) {
            assertEquals(text, normalize(text))
        }
    }

    @Test
    fun craftedInputStaysFast() {
        for (input in listOf(
            "[![ ".repeat(25_000) + "](x)",
            "a" + "`".repeat(100_000) + " text ](x) [ ![",
            "[\n".repeat(500_000),
            "[ ".repeat(50_000) + "![a](b) " + "](c)",
        )) {
            val start = System.nanoTime()
            normalize(input)
            assertTrue((System.nanoTime() - start) / 1e9 < 2.0)
        }
    }
}
