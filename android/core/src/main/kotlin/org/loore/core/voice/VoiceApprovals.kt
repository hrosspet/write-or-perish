package org.loore.core.voice

import kotlinx.coroutines.CoroutineScope
import org.loore.core.feature.ToolApproval
import org.loore.core.feature.ToolApprovalsModel
import org.loore.core.net.ApiClient

/**
 * The Voice screen's approval dialog (port of `AudioCenter.makeVoiceApprovals`):
 * the thread screen's model and dialog, fed by the conversation's list
 * ([VoiceTurnController.waitingApprovals]). Kept with the conversation (in the
 * app's audio center), so a decision reaches the lock screen whichever screen
 * is showing. Made once per conversation controller; [model] is the same
 * object every time.
 *
 * - Every list the controller gets from the server goes into the model (with
 *   its node, so a later refresh asks about the same thread).
 * - Every decision in the dialog tells the controller what still waits; with
 *   nothing left, Record (the lock screen's too) is offered again at once.
 * - When one reply's calls are decided, the next reply's follow at once: the
 *   Voice dialog has no "Later", and it closes when nothing waits.
 */
class VoiceApprovals(
    api: ApiClient,
    private val voice: VoiceTurnController,
    scope: CoroutineScope,
    /** An approved call's change shows where it lives (the app's signals). */
    onApproved: (ToolApproval) -> Unit = {},
    /** A decision was made in this dialog (the app rechecks an announcement still queued). */
    private val onDecided: () -> Unit = {},
) {
    val model = ToolApprovalsModel(api, voice.approvalsNodeId ?: 0, scope, autoOpenDelayMs = 0)

    init {
        model.onApproved = onApproved
        model.onPendingChanged = { items ->
            voice.approvalsChanged(items)
            onDecided()
        }
        model.onGroupDone = { if (model.state.value.pending.isNotEmpty()) model.review() }
        voice.onApprovalsListed = { node, items ->
            model.nodeId = node
            model.update(items, autoOpen = false)
        }
    }

    /**
     * The conversation wants the dialog (the reply's audio ended, or the thread
     * opened with calls waiting): the oldest reply's calls, only while the
     * Voice screen shows. Returns whether the dialog opened.
     */
    fun openIfDue(screenVisible: Boolean): Boolean {
        if (!voice.approvalDialogDue || !screenVisible || model.state.value.pending.isEmpty()) return false
        voice.approvalDialogOpened()
        if (model.state.value.shownTurnId == null) model.review()
        return true
    }
}
