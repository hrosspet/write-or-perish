package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.model.ChangelogSection
import org.loore.core.model.PendingPoll
import org.loore.core.model.PollResponse
import org.loore.core.model.UpdateNotification
import org.loore.core.model.UpdatesPayload
import org.loore.core.json.obj
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest
import org.loore.core.text.LooreDateFormat

/**
 * "While you were away" (port of `UpdatesSheet.swift`; web `UpdatesModal`):
 * unread notifications, then developer polls, then changelog sections.
 * "Got it" dismisses an item for good, "Later" keeps it for next time;
 * following a link records a skip. Later, Got it and No thanks do not wait
 * for an answer. The sheet closes when nothing is left.
 */
class UpdatesModel(payload: UpdatesPayload, private val api: ApiClient, private val scope: CoroutineScope) {
    private val _items = MutableStateFlow(payload)
    val items: StateFlow<UpdatesPayload> = _items.asStateFlow()

    /** Half height for a single notification, as the web card; full otherwise. */
    val startsHalfHeight: Boolean = payload.totalCount == 1 && payload.polls.isEmpty() && payload.changelog.isEmpty()

    private fun fireAndForget(path: String) {
        scope.launch { runCatching { api.send(ApiRequest("POST", path)) } }
    }

    fun markNotification(n: UpdateNotification, action: String) {
        fireAndForget(ApiPath.notification(n.id, action))
        _items.update { it.copy(notifications = it.notifications.filterNot { x -> x.id == n.id }) }
    }

    /** "Take a look": looking is not acknowledging, so a skip is recorded. */
    fun lookAtNotification(n: UpdateNotification) = fireAndForget(ApiPath.notification(n.id, "skip"))

    fun markChangelog(section: ChangelogSection, action: String) {
        fireAndForget(ApiPath.changelog(section.id, action))
        _items.update { it.copy(changelog = it.changelog.filterNot { x -> x.id == section.id }) }
    }

    /** Following a changelog link: a skip. */
    fun followedChangelogLink(section: ChangelogSection) = fireAndForget(ApiPath.changelog(section.id, "skip"))

    /** "Later" on a poll: kept for next time, nothing sent. */
    fun pollLater(poll: PendingPoll) = _items.update { it.copy(polls = it.polls.filterNot { x -> x.id == poll.id }) }

    /** "No thanks". */
    fun declinePoll(poll: PendingPoll) {
        fireAndForget(ApiPath.pollDecline(poll.id))
        pollLater(poll)
    }

    companion object {
        val eyebrows = mapOf(
            "fix_ready" to "Your issue has been fixed",
            "issue_declined" to "Your issue — closed without a fix",
            "x_disconnected" to "Action needed",
        )

        /**
         * The line about an errand's end only says that something waits behind
         * its link: there "Take a look" is the main button, in the last place
         * (web `UpdatesModal`).
         */
        fun looksFirst(n: UpdateNotification): Boolean = n.type == "errand" && !n.link.isNullOrEmpty()

        /** "v7 · Aug 9, 2026" for `profile_ready`. */
        fun stamp(n: UpdateNotification): String? {
            val version = n.version ?: return null
            val whenText = LooreDateFormat.date(n.versionCreatedAt)
            return if (whenText.isEmpty()) "v$version" else "v$version · $whenText"
        }

        val dataSourceLabels = mapOf(
            "derived" to "your profile, recent summary and intentions",
            "recent_window" to "your recent writing (as much as fits its context window)",
        )
    }
}

/**
 * One developer poll (two-phase opt-in): asking for an AI draft and sending
 * an answer are separate, explicit steps; nothing leaves until "Send to
 * developer".
 */
class PollModel(val poll: PendingPoll, private val api: ApiClient, private val scope: CoroutineScope, private val onDone: () -> Unit) {
    data class State(
        val response: PollResponse?,
        val text: String,
        val writing: Boolean,
        val busy: Boolean = false,
        val error: String? = null,
    ) {
        val drafting: Boolean get() = response?.status == "drafting"
    }

    private val _state = MutableStateFlow(
        State(poll.response, poll.response?.content.orEmpty(), poll.response?.content.orEmpty().isNotEmpty()),
    )
    val state: StateFlow<State> = _state.asStateFlow()
    private var polling: Job? = null

    val draftModel: String get() = poll.draftModel ?: "the AI"

    /** The draft in the form names the model that wrote it (web `draftedBy`, 2026-12-14). */
    val draftedBy: String get() = _state.value.response?.draftedBy(draftModel) ?: draftModel

    /** The note above a draft that is still the model's text, word for word. */
    val draftedByNote: String
        get() = "Drafted by $draftedBy from $draftSource — please review and edit before sending."
    val draftSource: String
        get() = UpdatesModel.dataSourceLabels[poll.draftDataSource ?: ""] ?: UpdatesModel.dataSourceLabels.getValue("derived")

    init {
        if (_state.value.drafting) startPolling()
    }

    fun setText(value: String) = _state.update { it.copy(text = value) }
    fun writeOwn() = _state.update { it.copy(writing = true) }

    fun requestDraft() {
        _state.update { it.copy(error = null, busy = true) }
        scope.launch {
            try {
                val response = api.post(ApiPath.pollDraft(poll.id)) { it.obj("response")?.let(PollResponse::from) }
                _state.update { it.copy(response = response, busy = false) }
                if (response?.status == "drafting") startPolling()
            } catch (e: ApiError) {
                _state.update {
                    it.copy(error = e.userMessage("Couldn't start the draft — you can still write your own answer."), writing = true, busy = false)
                }
            }
        }
    }

    /** While the AI draft generates (a batch job, minutes): `GET` every 5 s. */
    private fun startPolling() {
        if (polling?.isActive == true) return
        polling = scope.launch {
            while (true) {
                delay(POLL_INTERVAL_MS)
                val latest = try {
                    api.get(ApiPath.poll(poll.id), poll = true, read = PendingPoll::from)
                } catch (_: ApiError) {
                    continue
                }
                val r = latest.response ?: continue
                if (r.status == "drafting") continue
                _state.update { s ->
                    when (r.status) {
                        "draft" -> s.copy(response = r, text = r.content, writing = true)
                        "draft_failed" -> s.copy(response = r, error = "Drafting didn't work this time — you can still write your own answer.", writing = true)
                        else -> s.copy(response = r)
                    }
                }
                return@launch
            }
        }
    }

    fun send() {
        val text = _state.value.text
        if (text.isBlank()) return
        _state.update { it.copy(error = null, busy = true) }
        scope.launch {
            try {
                api.put(ApiPath.pollResponse(poll.id), buildJsonObject { put("content", text) }) { it }
                api.post(ApiPath.pollSend(poll.id)) { it }
                _state.update { it.copy(busy = false) }
                onDone()
            } catch (e: ApiError) {
                _state.update { it.copy(error = e.userMessage("Sending failed — try again?"), busy = false) }
            }
        }
    }

    fun stop() {
        polling?.cancel()
    }

    /** Shown again (after a rotation or a tab switch): a draft still being written is watched again. */
    fun resume() {
        if (_state.value.response?.status == "drafting") startPolling()
    }

    companion object {
        const val POLL_INTERVAL_MS = 5_000L
    }
}
