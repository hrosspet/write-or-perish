package org.loore.core.voice

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.loore.core.audio.ChunkQueue
import org.loore.core.audio.UnopenedRecordings
import org.loore.core.feature.NodePrefetch
import org.loore.core.model.CurrentUser
import org.loore.core.model.GleanSources
import org.loore.core.model.ThreadLength
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState
import org.loore.core.text.SpendCap

/** The Voice screen's own requests (live: [LiveVoiceBackend]). */
interface VoiceScreenChecks {
    /** `GET /api/voice/availability?parent=<id>`: null when there is no answer (not a block). */
    suspend fun availability(threadId: Int): VoiceAvailability?

    /** `GET /api/drafts/interrupted`, newest first; empty when there is no answer. */
    suspend fun interruptedDrafts(): List<InterruptedDraft>

    /** `DELETE /api/drafts/streaming/<sid>/discard`. Never throws. */
    suspend fun discard(sessionId: String)
}

/** What only the app can do for the Voice screen (the iPhone's `AudioCenter` and permission prompts). */
interface VoiceScreenHost {
    /**
     * Microphone permission, asked when it is not granted yet (before any
     * request to the server, so a refused permission leaves nothing behind).
     * False when refused; the host has then said why.
     */
    suspend fun ensureMicrophone(): Boolean

    /** Notification permission (Android 13 and later), asked once at the first record tap. */
    suspend fun requestNotificationPermission()

    /** The Voice screen shows (true) or went away (false): the mini-player hides meanwhile. */
    fun voiceScreenVisible(visible: Boolean)

    /** A discarded recording's chunks still queued on this phone go too (M2). */
    fun forgetLocalChunks(sessionId: String)

    /** Right after a launch: a recording a killed app left is listed only once it is released. */
    suspend fun awaitAbandonedReleased()

    /** What was said without a recording on the server and could not be sent yet, the oldest first. */
    val waiting: StateFlow<List<UnopenedRecordings.Waiting>> get() = NOTHING_WAITS

    /** One of them is discarded. */
    fun discardWaiting(name: String) = Unit
}

private val NOTHING_WAITS: StateFlow<List<UnopenedRecordings.Waiting>> = MutableStateFlow(emptyList())

/**
 * The Voice screen's logic (port of the non-drawing parts of `VoiceView.swift`,
 * web `VoicePage`): the route applied once, the availability and recovery
 * checks before anything shows, the record, continue and glean presses with
 * the app's gates, the recovery banner, the AI block's ways out, Text Mode,
 * and the approval dialog when the conversation wants it. The conversation
 * itself is [voice], which outlives the screen; popping the screen (not a tab
 * switch) ends it, like the web page's unmount.
 */
class VoiceScreenModel(
    private val app: AppState,
    val voice: VoiceTurnController,
    val approvals: VoiceApprovals,
    private val checks: VoiceScreenChecks,
    val player: ChunkQueue,
    private val host: VoiceScreenHost,
    private val prefetch: NodePrefetch,
    private val scope: CoroutineScope,
    val parentId: Int?,
    val resumeLLMId: Int?,
    val glean: Boolean = false,
) {
    data class ScreenState(
        /** The newest unfinished recording, offered with Continue recording / Discard. */
        val interrupted: InterruptedDraft? = null,
        val recoveryChecked: Boolean = false,
        val availabilityChecked: Boolean = false,
        /** The server's answer for the route's thread (`GET /api/voice/availability`). */
        val threadAvailability: VoiceAvailability? = null,
    ) {
        /** The screen stays blank until both checks have answered. */
        val ready: Boolean get() = recoveryChecked && availabilityChecked
    }

    private val _screen = MutableStateFlow(ScreenState())
    val screen: StateFlow<ScreenState> = _screen.asStateFlow()

    private val route = VoiceRouteParameters(parentId, resumeLLMId, glean)
    private var resumeAfterRecovery = false
    private var visible = false
    private var dueWatcher: Job? = null

    /** The thread the route continues: `parent`, else the resumed reply. */
    val routeThreadId: Int? get() = parentId ?: resumeLLMId

    /** Reachability: the offline line, and Record, Continue and Glean off while offline. */
    val online: StateFlow<Boolean> get() = app.online

    /** The signed-in person: their Default AI usage decides a fresh conversation's block. */
    val user: StateFlow<CurrentUser?> get() = app.user

    /** Why Voice mode is closed here, or null. Never while a turn runs, unless Record is there: Loore's closing words are still to come. */
    fun aiBlock(turn: VoiceTurnController.Snapshot = voice.snapshot.value, state: ScreenState = _screen.value): VoiceAIBlock? {
        if (turn.isActive && turn.phase != VoiceTurnController.Phase.READY) return null
        return turn.aiBlock ?: VoiceAIBlock.decide(routeThreadId, app.user.value?.defaultAIUsage, state.threadAvailability)
    }

    /** "Back to the thread" under a block: the thread the conversation reached, else the one the screen opened on. */
    fun backThreadId(block: VoiceAIBlock): Int? {
        if (block.scope != VoiceAIBlock.Scope.THREAD) return null
        return if (block.isThreadTooLong) voice.threadParentId ?: routeThreadId else routeThreadId
    }

    /** The Glean button's words: "Glean", or with several sources "Glean: <name>" (the person's chosen source). */
    val gleanLabel: String
        get() = app.capabilities.let { GleanSources.label(it.gleanSources, it.gleanSource) }

    /** The Glean button's hint: what it does, or why it waits. */
    fun gleanHint(turn: VoiceTurnController.Snapshot = voice.snapshot.value): String = when {
        turn.gleanAnchor != null || turn.isGleaning -> {
            val source = app.capabilities.gleanSource ?: GleanSources.PEOPLE
            GleanSources.voiceHints[source] ?: GleanSources.voiceHints[GleanSources.PEOPLE] ?: ""
        }
        turn.lastEntryHasNoText -> "Glean needs a transcribed message. This one has no text."
        else -> "Glean waits for Loore's reply to your last message"
    }

    // MARK: Appearing and leaving

    /**
     * The screen appeared (again). Before the first check the route waits: a
     * blocked thread's reply is not resumed. Back from the thread screen or
     * another tab, the dialog the conversation wanted opens now, and a change
     * still waiting brings it back.
     */
    fun appear() {
        visible = true
        host.voiceScreenVisible(true)
        // A live conversation that was left a moment ago: the server says only now that a part of it has no answer.
        voice.onInterruptedLeft = {
            if (visible && _screen.value.recoveryChecked && _screen.value.interrupted == null) scope.launch { checkInterrupted() }
        }
        if (_screen.value.availabilityChecked && aiBlock() == null) applyRoute()
        openDueApprovalDialog()
        if (voice.approvalWaiting) scope.launch { voice.refreshApprovalsIfWaiting(openDialog = true) }
        dueWatcher?.cancel()
        dueWatcher = scope.launch {
            voice.snapshot.map { it.approvalDialogDue }.distinctUntilChanged().collect { due ->
                if (due) openDueApprovalDialog()
            }
        }
    }

    /** The checks each appearance runs (the screen's task). */
    suspend fun load() {
        checkAvailability()
        checkInterrupted()
    }

    /**
     * The screen left the composition. Popped (no Voice route left in any
     * tab's stack): the conversation ends, like the web's unmount. A tab switch
     * or a configuration change keeps it.
     */
    fun disappear() {
        visible = false
        dueWatcher?.cancel()
        dueWatcher = null
        host.voiceScreenVisible(false)
        val stillOpen = app.router.paths.value.values.any { path -> path.any { it is AppRoute.Voice } }
        if (!stillOpen) voice.tearDown()
    }

    /** The route's `parent` / `resume` / `glean`, once per screen. */
    private fun applyRoute() {
        route.applyOnce(voice, app.capabilities.gleanEnabled)
    }

    /**
     * Whether Voice mode may run here, once per screen and again on every
     * return while it is closed (the setting may have changed meanwhile). The
     * account's default is read from the user; a thread asks the server. The
     * route is applied only when Voice mode is open.
     */
    suspend fun checkAvailability() {
        val firstCheck = !_screen.value.availabilityChecked
        try {
            if (_screen.value.availabilityChecked && aiBlock() == null) return
            voice.clearAIBlock()
            val threadId = routeThreadId ?: return
            val answer = checks.availability(threadId)
            _screen.update { it.copy(threadAvailability = answer) }
        } finally {
            _screen.update { it.copy(availabilityChecked = true) }
            if (aiBlock() == null) applyRoute()
            // The thread the screen opened on is getting long (#648): noted after
            // the route set up the conversation, which starts without the line.
            if (firstCheck && aiBlock() == null && _screen.value.threadAvailability?.showsNotice == true) {
                voice.noteThreadLength(ThreadLength.NOTICE)
            }
        }
    }

    /** `GET /api/drafts/interrupted` once per visit (web `useInterruptedRecovery`). */
    suspend fun checkInterrupted() {
        try {
            if (voice.state != VoiceTurnController.State.IDLE || resumeLLMId != null) return
            host.awaitAbandonedReleased()
            val first = checks.interruptedDrafts().firstOrNull() ?: return
            _screen.update { it.copy(interrupted = first) }
            if (player.isPlaying) {
                player.pause()
                resumeAfterRecovery = true
            }
        } finally {
            _screen.update { it.copy(recoveryChecked = true) }
        }
    }

    // MARK: Presses

    /** Record. Blocked before any recording starts (a long recording stopped only at the end would be lost work, web #85). */
    fun startRecording() {
        if (aiBlock() != null) return
        // The button is off while a change waits; the dialog is the way on.
        if (voice.approvalWaiting) {
            reviewApprovals()
            return
        }
        if (refusedForAccess(SpendCap.Action.RECORD)) return
        scope.launch {
            if (!host.ensureMicrophone()) return@launch
            host.requestNotificationPermission()
            voice.start()
        }
    }

    /** Continue (playback phase): a new turn in the same thread. */
    fun continueConversation() {
        if (voice.approvalWaiting) {
            reviewApprovals()
            return
        }
        if (refusedForAccess(SpendCap.Action.RECORD)) return
        voice.continueConversation()
    }

    /** The Glean button: the reply stops and a glean starts; the gleaning opens in text when it is in. */
    fun gleanPressed() {
        if (!voice.canGlean || !app.online.value) return
        if (refusedForAccess(SpendCap.Action.GLEAN)) return
        scope.launch { voice.glean() }
    }

    /**
     * The spend cap (the toast and the banner; a record press also says it
     * aloud, #651, after stopping the reply as Continue does) or, with payments
     * on, no AI replies on this account (#438: the banner). True when refused.
     */
    private fun refusedForAccess(action: SpendCap.Action): Boolean {
        if (app.spendCapped.value) {
            app.notifySpendBlocked()
            app.toasts.show(SpendCap.toastMessage(action), 8.0)
            if (action == SpendCap.Action.RECORD) scope.launch { voice.announceUsageLimit() }
            return true
        }
        if (app.subscriptionRequired.value) {
            app.notifySubscriptionRequired()
            return true
        }
        return false
    }

    /** Recovery banner: "Continue recording" (the microphone first, before the claim, #388). */
    fun continueRecording(draft: InterruptedDraft) {
        _screen.update { it.copy(interrupted = null) }
        scope.launch {
            if (!host.ensureMicrophone()) return@launch
            voice.resumeInterrupted(draft)
        }
    }

    /** Recovery banner: "Discard". A reply the banner paused plays on. */
    fun discard(draft: InterruptedDraft) {
        _screen.update { it.copy(interrupted = null) }
        scope.launch { checks.discard(draft.sessionId) }
        host.forgetLocalChunks(draft.sessionId)
        if (resumeAfterRecovery) {
            resumeAfterRecovery = false
            player.play()
        }
    }

    /** What was said without a recording on the server and still waits on this phone. */
    val waiting: StateFlow<List<UnopenedRecordings.Waiting>> get() = host.waiting

    /** Its "Discard". */
    fun discard(waiting: UnopenedRecordings.Waiting) = host.discardWaiting(waiting.name)

    /** "Start a new thread" where the thread is too long for another reply (#648): a fresh conversation, as the Voice tab opens one. */
    fun startNewThread() {
        voice.clearAIBlock()
        voice.startNewConversation(null, glean && app.capabilities.gleanEnabled)
        // A new screen without the thread: its route check finds no block.
        if (routeThreadId != null) app.router.replaceTop(AppRoute.Voice(null, null, glean))
    }

    /** "Account settings" under the AI usage block: the Default AI usage row. */
    fun openAccountSettings() = app.open(AppRoute.Account(VoiceAIBlock.ACCOUNT_ANCHOR))

    /** "Back to the thread": pop when the screen under Voice is that thread; otherwise the thread replaces Voice once its node is in. */
    fun backToThread(threadId: Int) {
        if (VoiceAIBlock.backPops(app.router.previousRoute)) {
            app.router.pop()
        } else {
            prefetch.open(threadId, app.router) { app.router.replaceTop(AppRoute.Thread(threadId)) }
        }
    }

    /**
     * "Text Mode": the conversation's place on its thread page (once its node is
     * in; [VoiceTurnController.textModeNodeId]), else a fresh Text mode.
     */
    fun openTextMode() {
        val id = voice.textModeNodeId
        if (id != null) prefetch.openThread(id, app.router, app::open) else app.open(AppRoute.TextMode())
    }

    // MARK: Changes waiting for approval (2026-11-12)

    /** The waiting line's Review. */
    fun reviewApprovals() = approvals.model.review()

    /** The conversation wants the dialog: only on this screen, never over a screen pushed on top. */
    fun openDueApprovalDialog() {
        approvals.openIfDue(visible)
    }

    /**
     * The dialog's "Open the thread": Voice gives way to the thread screen,
     * where the calls wait with their line and dialog as before. Nothing is
     * decided; back on Voice the dialog comes again.
     */
    fun openThreadForApprovals() {
        approvals.model.later()
        val id = voice.lastReplyNodeId ?: voice.approvalsNodeId
        if (id == null) {
            app.open(AppRoute.TextMode())
            return
        }
        scope.launch {
            // Let the dialog close before the push.
            delay(DIALOG_CLOSE_MS)
            prefetch.openThread(id, app.router, app::open)
        }
    }

    companion object {
        /** The dialog's closing time before the thread opens (the iPhone's 0.45 s). */
        const val DIALOG_CLOSE_MS = 450L

        const val DEFAULT_PROMPT = "What's on your mind?"

        /**
         * The question over the record button (the iPhone's `VoiceView.prompt`):
         * "What's on your mind?", or, opened under the node that holds a first
         * question without an invitation (PR 883, the web's `questionAt`), that question.
         */
        fun prompt(question: org.loore.core.model.FirstQuestion?, threadId: Int?): String {
            val node = question?.nodeId
            if (question != null && node != null && node == threadId && question.text.isNotEmpty()) return question.text
            return DEFAULT_PROMPT
        }
    }
}
