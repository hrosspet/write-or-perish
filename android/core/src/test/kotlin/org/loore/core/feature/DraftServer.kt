package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.SocketPolicy
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.loore.core.Seen
import org.loore.core.StubbedAppTest
import org.loore.core.TestBackend
import org.loore.core.audio.DictationController
import org.loore.core.model.AIUsage
import org.loore.core.model.PrivacyLevel
import org.loore.core.state.UnsentTexts
import java.net.URLDecoder
import java.util.concurrent.CompletableFuture
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.TimeUnit

internal fun JsonObject.field(key: String): String? = this[key]?.jsonPrimitive?.contentOrNull

/**
 * A small stand-in for the server in tests of the writing forms (port of the web's `draftServerHarness.js`): drafts as
 * `docs/DRAFTS.md` says, entries by key as `docs/SEND-ONCE.md` says. A Send is saved at once, and its answer waits
 * until the test lets it arrive ([waiting]). [isOld]: drafts as before, one for a new entry and for each reply.
 */
internal class DraftServer(private val backend: TestBackend) {
    data class Row(
        val id: Int,
        /** "new", "reply 7", "edit 7". */
        val place: String,
        val content: String,
        /** The form that saved it; null: a recording's own draft. */
        val form: String?,
        val revision: Int = 1,
        val privacy: String? = null,
        val aiUsage: String? = null,
        val session: String? = null,
        val base: String? = null,
        val account: String? = null,
        /** What its recording has, where nothing was chosen by hand. */
        val recorded: Pair<String, String>? = null,
    ) {
        val version: String get() = "$id-$content/$privacy/$aiUsage"
        val settings: Pair<String?, String?> get() = privacy to aiUsage
    }

    class Entry(val id: Int, val body: JsonObject) {
        val content: String? get() = body.field("content")
        val key: String? get() = body.field("send_key")
        val settings: Pair<String?, String?> get() = body.field("privacy_level") to body.field("ai_usage")
    }

    /** The answer to a Send, on its way. */
    inner class Answer(private val saved: MockResponse) {
        internal val it = CompletableFuture<MockResponse>()
        fun arrives() = it.complete(saved)
        fun fails(status: Int = 500) = it.complete(backend.json(status, """{"error":"Not saved."}"""))
        fun isLost() = it.complete(noAnswer())
    }

    /** Newest first. */
    val drafts = CopyOnWriteArrayList<Row>()
    val entries = CopyOnWriteArrayList<Entry>()

    /** The bodies of the edits that were saved. */
    val edits = CopyOnWriteArrayList<JsonObject>()
    val waiting = CopyOnWriteArrayList<Answer>()

    /** The entry 7, which can be replied to and edited. */
    @Volatile
    var text = "The entry."

    /** No request gets an answer, as without a connection. */
    @Volatile
    var isOffline = false

    @Volatile
    var isOld = false

    /** Answers in place of the stand-in's own for one request ("METHOD /path"). */
    val instead = ConcurrentHashMap<String, (Seen) -> MockResponse>()
    private var ids = 0

    /** The texts of a place's drafts, newest first. */
    fun texts(place: String = "new"): List<String> = drafts.filter { it.place == place }.map { it.content }

    /** A draft as another device or an earlier visit left it. */
    @Synchronized
    fun left(
        content: String, place: String = "new", privacy: String? = null, aiUsage: String? = null, session: String? = null,
        recorded: Pair<String, String>? = null,
    ): Row = Row(
        ++ids, place, content, if (session == null) "left $ids" else null, 1, privacy, aiUsage, session, text, recorded = recorded,
    ).also { drafts.add(0, it) }

    fun noAnswer(): MockResponse = MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AFTER_REQUEST)

    fun answer(r: Seen): MockResponse {
        if (isOffline) return noAnswer()
        instead[r.call]?.let { return it(r) }
        return now(r)
    }

    /** The stand-in's own answer. */
    fun now(r: Seen): MockResponse {
        val query = queryOf(r)
        val recording = Regex("POST /api/drafts/streaming/(\\w+)/save-as-node").matchEntire(r.call)?.groupValues?.get(1)
        return when {
            r.call == "GET /api/drafts/" -> draft(query)
            r.call == "POST /api/drafts/" -> save(r.json!!)
            r.call == "DELETE /api/drafts/" -> delete(query)
            r.call == "GET /api/nodes/7" -> backend.json(
                200, """{"id":7,"content":"$text","user":{"id":5,"username":"seowriter"},"privacy_level":"private","ai_usage":"chat"}""",
            )
            r.call == "PUT /api/nodes/7" -> edit(r.json!!)
            r.call == "POST /api/nodes/" || r.call == "POST /api/textmode/start" -> entry(r.json!!)
            recording != null -> {
                endRecording(recording, r.json!!)
                entry(r.json!!)
            }
            else -> backend.json(404, """{"error":"unexpected ${r.call}"}""")
        }
    }

    private fun queryOf(r: Seen): List<Pair<String, String>> = r.query.orEmpty().split("&").filter { "=" in it }
        .map { it.substringBefore("=") to URLDecoder.decode(it.substringAfter("="), "UTF-8") }

    private fun placeOf(value: (String) -> String?): String =
        value("node_id")?.let { "edit $it" } ?: value("parent_id")?.let { "reply $it" } ?: "new"

    private fun placeIn(query: List<Pair<String, String>>) = placeOf { name -> query.firstOrNull { it.first == name }?.second }

    private fun shown(row: Row, under: Row? = null): JsonObject = buildJsonObject {
        put("id", row.id)
        put("content", row.content)
        put("privacy_level", row.privacy)
        put("ai_usage", row.aiUsage)
        put("updated_at", "2026-12-25T01:00:00Z")
        row.session?.let { put("session_id", it) }
        row.recorded?.let { (privacy, aiUsage) ->
            putJsonObject("recorded") {
                put("privacy_level", row.privacy ?: privacy)
                put("ai_usage", row.aiUsage ?: aiUsage)
            }
        }
        if (!isOld) put("version", row.version)
        if (row.place.startsWith("edit") && row.base != text) put("older_than_entry", true)
        under?.let { put("older_draft", shown(it)) }
    }

    @Synchronized
    private fun draft(query: List<Pair<String, String>>): MockResponse {
        val key = query.firstOrNull { it.first == "form_key" }?.second
        val here = drafts.filter { it.place == placeIn(query) && it.content.isNotEmpty() && (isOld || it.form != key) }
        val draft = here.firstOrNull() ?: return backend.json(404, """{"error":"No draft found"}""")
        val under = here.drop(1).firstOrNull { !draft.content.startsWith(it.content) }
        return backend.json(200, shown(draft, under).toString())
    }

    @Synchronized
    private fun save(sent: JsonObject): MockResponse {
        val place = placeOf(sent::field)
        val here = drafts.filter { it.place == place }
        val key = sent.field("form_key")
        val revision = sent.field("revision")?.toInt() ?: 0
        val own = here.firstOrNull { it.form == key }
        if (!isOld && own != null && own.revision > revision) return backend.json(200, shown(own).toString())
        val into = if (isOld) {
            here.firstOrNull()
        } else {
            here.firstOrNull { it.session != null && it.session == sent.field("session_id") }
                ?: own ?: here.firstOrNull { it.version == sent.field("continues") }
        }
        val row = Row(
            into?.id ?: ++ids, place, sent.field("content")!!, key, revision,
            if ("privacy_level" in sent) sent.field("privacy_level") else into?.privacy,
            if ("ai_usage" in sent) sent.field("ai_usage") else into?.aiUsage,
            into?.session, sent.field("base_content"), sent.field("user_id"), into?.recorded,
        )
        drafts.remove(into)
        drafts.add(0, row)
        return backend.json(200, shown(row).toString())
    }

    @Synchronized
    private fun delete(query: List<Pair<String, String>>): MockResponse {
        val place = placeIn(query)
        val here = drafts.filter { it.place == place }
        fun all(name: String) = query.filter { it.first == name }.map { it.second }
        val gone = if (isOld) {
            here.filter { row -> all("draft_id").let { it.isEmpty() || "${row.id}" in it } }
        } else {
            val upTo = all("revision").firstOrNull()?.toInt() ?: -1
            here.filter { row ->
                if (row.form != null && row.form in all("form_key") && upTo >= 0) row.revision <= upTo else row.version in all("shown")
            }
        }
        val entry = entries.firstOrNull { "${it.id}" in all("entry_id") }
        val earlier = here.filter { row -> !isOld && row.session == null && entry?.content?.startsWith(row.content) == true }
        drafts.removeAll(gone + earlier)
        return if (gone.isEmpty()) backend.json(404, "{}") else backend.json(200, """{"message":"Draft deleted"}""")
    }

    /** A recording saved as an entry: its draft goes, unless its text was changed since; that one is a typed draft then. */
    @Synchronized
    private fun endRecording(session: String, sent: JsonObject) {
        val upTo = sent.field("revision")?.toInt() ?: 0
        val kept = drafts.mapNotNull { row ->
            when {
                row.session != session -> row
                row.form == null || (row.form == sent.field("form_key") && row.revision <= upTo) -> null
                else -> row.copy(session = null)
            }
        }
        drafts.clear()
        drafts.addAll(kept)
    }

    private fun entry(sent: JsonObject): MockResponse {
        val same = listOf("send_key", "content", "privacy_level", "ai_usage")
        val entry = synchronized(this) {
            entries.firstOrNull { entry -> same.all { entry.body[it] == sent[it] } } ?: Entry(30 + entries.size, sent).also(entries::add)
        }
        return later(backend.json(201, """{"id":${entry.id},"user_node_id":${entry.id},"tip_id":${entry.id},"privacy_level":"private"}"""))
    }

    private fun edit(sent: JsonObject): MockResponse {
        synchronized(this) {
            if (sent.field("base_content") != text) return backend.json(409, """{"error":"changed","code":"content_changed"}""")
            edits += sent
            // The spaces around a text make no other text of it.
            if (sent.field("content")!!.trim() != text.trim()) text = sent.field("content")!!
        }
        return later(
            backend.json(
                200, """{"node":{"id":7,"content":"$text","privacy_level":"${sent.field("privacy_level")}","ai_usage":"${sent.field("ai_usage")}"}}""",
            ),
        )
    }

    private fun later(saved: MockResponse): MockResponse {
        val answer = Answer(saved)
        waiting += answer
        return answer.it.get(20, TimeUnit.SECONDS)
    }

    /** Nothing waits for an answer any more: the test is over. */
    fun end() = waiting.forEach { it.arrives() }
}

/** Writing forms at a [DraftServer], as the app has them open: one [UnsavedDrafts] for all. */
abstract class DraftFormsTest : StubbedAppTest() {
    internal val server = DraftServer(backend)

    /** One sign-in session of the running app: its forms and what they have on the way. */
    protected var session = newSession()

    private fun newSession() = CoroutineScope(scope.coroutineContext + SupervisorJob(scope.coroutineContext[Job]))

    /** Long pauses: what a test sees saved was saved because of what it did, not because time passed. */
    internal var unsaved = unsaved()

    internal fun unsaved(intervalMs: Long = 60_000, onPhone: UnsentTexts? = null) =
        UnsavedDrafts(app.api, session, intervalMs, app.online, onPhone)

    /** The app ends, and with it what it had in memory; it starts again with nothing. */
    protected fun appEnds() {
        session.cancel()
        session = newSession()
        unsaved = unsaved()
    }

    /** What each form handed to its host. */
    protected val went = mutableMapOf<NodeFormModel, MutableList<NodeFormResult>>()
    protected val stayed = mutableMapOf<NodeFormModel, MutableList<NodeFormResult>>()

    @Before
    fun standIn() = backend.stub(server::answer)

    @After
    fun answerAll() = server.end()

    /** A place, its name at the stand-in, and what is in its box at the start. */
    protected class Place(val name: String, val config: NodeFormConfig, val start: String = "") {
        override fun toString() = name
    }

    protected val newEntry get() = Place("new", WriteNewEntry.config(craftMode = true))
    protected val textMode get() = Place("new", TextMode.config(craftMode = true, glean = false, app))
    protected val reply = Place("reply 7", NodeFormConfig(parentId = 7))
    protected val edit get() = server.text.let {
        Place("edit 7", NodeFormConfig(edit = NodeFormConfig.Edit(7, it, PrivacyLevel.PRIVATE, AIUsage.CHAT)), it)
    }
    protected val places get() = listOf(newEntry, textMode, reply, edit)

    protected fun form(
        config: NodeFormConfig, againMs: Long = 60_000, makeDictation: (() -> DictationController)? = null,
    ) = NodeFormModel(
        config, app, session, debounceMs = 60_000, intervalMs = againMs, makeDictation = makeDictation, unsavedDrafts = unsaved,
    ).also { model ->
        model.onSuccess = { went.getOrPut(model, ::mutableListOf) += it }
        model.onSavedMeanwhile = { stayed.getOrPut(model, ::mutableListOf) += it }
    }

    protected suspend fun open(place: Place, againMs: Long = 60_000): NodeFormModel = form(place.config, againMs).also {
        it.start()
        it.formAppeared()
    }

    protected fun NodeFormModel.type(text: String) = contentChanged(content, text)

    /** What the two selectors show. */
    protected val NodeFormModel.shown: Pair<String, String> get() = privacy.raw to aiUsage.raw
    protected val NodeFormModel.saidSaved: Boolean get() = state.value.savedMeanwhile != null
    protected val NodeFormModel.older: String? get() = olderDraft?.content

    /** Send is pressed, and the entry is saved; its answer is on the way. */
    internal suspend fun send(model: NodeFormModel): DraftServer.Answer {
        val before = server.waiting.size
        session.launch { model.submit() }
        assertTrue("the entry arrives", eventually { server.waiting.size > before })
        return server.waiting.last()
    }

    /** The answer reaches the form that sent, and what follows from it is done. */
    internal suspend fun DraftServer.Answer.reaches(model: NodeFormModel) {
        arrives()
        assertTrue(eventually { !model.loading })
        unsaved.arrived(model.drafts.place)
    }

    protected suspend fun <T> becomes(expected: T, what: Any = "", actual: () -> T) {
        eventually { actual() == expected }
        assertEquals("$what", expected, actual())
    }

    /** Time passes in which something could happen that must not. */
    protected suspend fun aWhile() = delay(120)
}
