package org.loore.app.state

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.merge
import kotlinx.coroutines.launch
import org.loore.core.audio.DictationController
import org.loore.core.audio.DictationPlatform
import org.loore.core.feature.LogModel
import org.loore.core.feature.NodeFormModel
import org.loore.core.feature.NodePrefetch
import org.loore.core.feature.SignInModel
import org.loore.core.feature.ThreadModel
import org.loore.core.feature.UnsavedDrafts
import org.loore.core.nav.AppRoute
import org.loore.core.nav.AppTab
import org.loore.core.net.SseClient
import org.loore.core.state.AppState
import org.loore.core.voice.VoicePage

/**
 * The screens' models for one sign-in session. They outlive configuration
 * changes (they belong to the process, not to an Activity) and end at
 * sign-out, so the next account starts with empty screens, as the iPhone's
 * screens start over.
 */
class SessionModels(
    val app: AppState,
    /** The device side of the writing forms' dictation (the app's audio); null: no microphone button (tests). */
    private val dictationPlatform: (() -> DictationPlatform)? = null,
) {
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    val signIn: SignInModel by lazy { SignInModel(app, scope) }

    /** The Log; reloads on `nodeCreated` and `logChanged`. */
    val log: LogModel by lazy {
        LogModel(app.api, scope).also { model ->
            scope.launch {
                merge(app.signals.nodeCreated.drop(1), app.signals.logChanged.drop(1)).collect { model.refresh() }
            }
        }
    }

    /** Opening a node without a loading page. */
    val prefetch = NodePrefetch(scope, fetch = { ThreadModel.fetch(app.api, it) })

    /** Opens [id]'s thread once its node is in. */
    fun openThread(id: Int) = prefetch.openThread(id, app.router, app::open)

    /** Opens [id]'s thread, watching the pending reply [awaitLLM] when there is one. */
    fun openThread(id: Int, awaitLLM: Int?) = prefetch.openThread(id, app.router, app::open, awaitLLM)

    private val threads = mutableMapOf<String, ThreadModel>()

    /** Server-sent events (a reply being written). */
    val sse = SseClient(app.api)

    /** LLM Response requests on their way, by node: a page opened again does not send a second one. */
    val llmInFlight = org.loore.core.feature.LLMRequestsInFlight()

    /**
     * Titles of nodes that bare links point at, kept for the session. Its own
     * scope on `Dispatchers.Main` (not `immediate`), so the asks of one frame
     * share one request.
     */
    private val titleScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    val nodeTitles = org.loore.core.markdown.NodeTitleStore(titleScope) { ids ->
        app.api.get(
            org.loore.core.net.ApiPath.NODE_TITLES, listOf("ids" to ids.joinToString(",")),
            read = org.loore.core.markdown.NodeTitle::titles,
        )
    }

    private val kept = mutableMapOf<String, Any>()

    /**
     * A screen's model under [key], made once and kept for the session (review
     * 3, finding 1): an editor's text, its base version and its open question
     * survive a tab switch and a configuration change, as the writing forms do.
     */
    @Suppress("UNCHECKED_CAST")
    fun <T : Any> keep(key: String, make: () -> T): T = kept.getOrPut(key, make) as T

    fun drop(key: String) {
        kept.remove(key)
    }

    /** The offers of errands under replies (A.240), and each errand's page: an unsaved note stays on its sheet. */
    val errandOffers = org.loore.core.feature.ErrandOffers(app, scope)

    fun errand(id: Int): org.loore.core.feature.ErrandModel =
        keep("errand/$id") { org.loore.core.feature.ErrandModel(id, app, scope, errandOffers, prefetch, inVoice = ::voiceShowsBelow) }

    /** The artifact list behind the workspace's bubbles, kept for the session. */
    val artifacts = org.loore.core.feature.ArtifactsStore(app.api)

    /** The models, fetched once per session (the pickers). */
    val modelCatalog = org.loore.core.feature.ModelCatalog(app.api)

    /** The model of the thread page at [index] of [tab]'s stack: one per page, kept while the page is on the stack. */
    fun thread(tab: AppTab, index: Int, route: AppRoute.Thread): ThreadModel = threads.getOrPut("${tab.name}/$index/${route.id}") {
        ThreadModel(route.id, route.awaitLLM, app, prefetch, scope, sse, llmInFlight)
    }

    private var voicePlace = ""
    private var voicePage = VoicePage()

    /**
     * The Voice page at [index] of [tab]'s stack, for a screen that is made for it: coming back to it from
     * an errand or another tab goes on with its conversation. Only the page opened last is kept, because
     * opening another one, or the same one again, begins a conversation of its own.
     */
    fun voicePage(tab: AppTab, index: Int, route: AppRoute.Voice): VoicePage {
        val place = "${app.router.voiceOpenings}/${tab.name}/$index/$route"
        if (place != voicePlace) {
            voicePlace = place
            voicePage = VoicePage()
        }
        return voicePage
    }

    /** The page under the top one is Voice, and [nodeId] is the reply that stands there. */
    fun voiceShowsBelow(nodeId: Int): Boolean {
        val tab = app.router.selectedTab.value
        val below = app.router.previousRoute as? AppRoute.Voice ?: return false
        return voicePage(tab, app.router.path(tab).size - 2, below).shows(nodeId)
    }

    private val forms = mutableMapOf<String, NodeFormModel>()

    /** The writing forms and what they have that Loore doesn't yet, for the session. */
    val unsavedDrafts = UnsavedDrafts(app.api, scope, online = app.online, onPhone = app.unsentTexts)

    init {
        // What an app that has ended left on the phone is saved once its account is signed in.
        scope.launch { app.user.collect { unsavedDrafts.restore(it?.id) } }
    }

    /** A writing form's model, kept under [key] while its screen exists (a rotation keeps the text). */
    fun form(key: String, make: () -> NodeFormModel): NodeFormModel = forms.getOrPut(key, make)

    /**
     * Makes a writing form's dictation, on this session's scope: it lives as
     * long as its form, so a tab switch or a page over the form keeps it
     * recording. Null without the app's audio (tests, previews).
     */
    val makeDictation: (() -> DictationController)? = dictationPlatform?.let { platform ->
        { DictationController(app, platform(), scope, DictationController.StreamOpener { p, q, o, r -> sse.subscribe(p, q, o, r) }) }
    }

    /**
     * The form under [key] is done (sent, its sheet closed, its page left the
     * stacks): the next one starts fresh, and a dictation still recording in
     * it is left for recovery (#753).
     */
    fun dropForm(key: String) {
        forms.remove(key)?.close()
    }

    /** Drops the models of pages no longer on any stack. */
    fun prune(paths: Map<AppTab, List<AppRoute>>) {
        val live = paths.flatMap { (tab, path) ->
            path.withIndex().mapNotNull { (i, route) -> (route as? AppRoute.Thread)?.let { "${tab.name}/$i/${it.id}" } }
        }.toSet()
        threads.keys.retainAll { key ->
            (key in live).also { kept -> if (!kept) threads[key]?.stop() }
        }
        // A thread page's own forms (its inline reply) go with the page.
        forms.keys.filter { key -> key.startsWith(PAGE_FORM) && key.removePrefix(PAGE_FORM).substringBefore("#") !in live }
            .forEach(::dropForm)
        // Text mode's form outlives its screen (its text stays for the next visit), a recording does not:
        // with no Text mode on any stack, its dictation is left as a closed form leaves it (#753).
        if (paths.values.none { path -> path.any { it is AppRoute.TextMode } }) {
            forms.filterKeys { it.startsWith(TEXT_MODE_FORM) }.values.forEach { it.leave() }
        }
    }

    /** The key of a form that belongs to the thread page [tab]/[index]/[id] (`#` and a name follow). */
    fun pageFormKey(tab: AppTab, index: Int, id: Int, name: String) = "$PAGE_FORM${tab.name}/$index/$id#$name"

    companion object {
        private const val PAGE_FORM = "page/"

        /** The start of Text mode's form keys. */
        const val TEXT_MODE_FORM = "textmode/"
    }

    fun close() {
        // A web flow still open (a sign-out under the Admin page) ends with its web view.
        for (model in kept.values) {
            if (model is AutoCloseable) runCatching { model.close() }
        }
        kept.clear()
        // Sign-out: a dictation stops at once (the audio center has stopped the one recording).
        forms.values.forEach { it.cancelDictation() }
        prefetch.reset()
        scope.cancel()
        titleScope.cancel()
    }
}
