package org.loore.core.feature

import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.model.AccountAI
import org.loore.core.model.NodeCreateResponse
import org.loore.core.model.SaveAsNodeResponse
import org.loore.core.model.TextmodeStartResponse
import org.loore.core.model.isSharedWithOthers
import org.loore.core.net.ApiPath
import org.loore.core.nav.AppRoute
import org.loore.core.state.AppState
import org.loore.core.state.PrefKey

/**
 * Text mode's submit and where it lands (port of `TextModeView.submit` and
 * `.open`, §3.14). AI usage None (the entry's, or the account's: Peter,
 * 2026-12-14): the toast and a plain `POST /api/nodes/`
 * (a dictated entry: `save-as-node` with the form's settings). Otherwise
 * `POST /api/textmode/start` (dictated: `save-as-node` with `agentic`) with
 * the stored auto-generate preference, off for an entry others can read.
 * Each of them carries the form's `send_key` (#1008).
 */
object TextMode {
    const val TITLE = "What's on your mind?"
    const val PLACEHOLDER = "Type what's on your mind…"

    /** The form's settings for Text mode (a new entry: privacy and AI usage start from the account's defaults). */
    fun config(craftMode: Boolean, glean: Boolean, app: AppState) = NodeFormConfig(
        parentId = null,
        hidePowerFeatures = !craftMode,
        placeholder = PLACEHOLDER,
        submitOverride = { submit(it, app, glean) },
    )

    suspend fun submit(s: NodeFormSubmission, app: AppState, glean: Boolean = false): NodeFormResult {
        val gleanEntry = glean && app.capabilities.gleanEnabled
        val sid = s.streamingSessionId
        // The account's None (Peter, 2026-12-14): a plain entry too, and the server's sentence for it.
        val accountOff = AccountAI.off(app.user.value?.defaultAIUsage)
        if (!s.aiUsage.allowsAI || accountOff) {
            app.toasts.show(if (accountOff) AccountAI.OFF_MESSAGE else ThreadModel.AUTO_GENERATE_TURNED_OFF, 8.0)
            if (sid != null) {
                // A dictated entry: a plain note, as a typed one is below.
                val saved = app.api.post(ApiPath.streamingSaveAsNode(sid), buildJsonObject {
                    put("content", s.content)
                    put("privacy_level", s.privacy.raw)
                    put("ai_usage", s.aiUsage.raw)
                    put("send_key", s.sendKey)
                    put("form_key", s.formKey)
                    put("revision", s.revision)
                }, SaveAsNodeResponse::from)
                app.signals.postNodeCreated(saved.id)
                return NodeFormResult(id = saved.id)
            }
            val created = app.api.post(ApiPath.NODES, buildJsonObject {
                put("content", s.content)
                put("privacy_level", s.privacy.raw)
                put("ai_usage", s.aiUsage.raw)
                put("send_key", s.sendKey)
            }, NodeCreateResponse::from)
            app.signals.postNodeCreated(created.id)
            return NodeFormResult(id = created.id)
        }
        val autoGenerate = (app.prefs.bool(PrefKey.AUTO_GENERATE) ?: true) && !s.privacy.isSharedWithOthers
        if (sid != null) {
            // A dictated entry starts the same agentic thread a typed one does.
            val saved = app.api.post(ApiPath.streamingSaveAsNode(sid), buildJsonObject {
                put("content", s.content)
                put("privacy_level", s.privacy.raw)
                put("ai_usage", s.aiUsage.raw)
                put("agentic", true)
                put("auto_generate", autoGenerate)
                if (gleanEntry) put("entry", "glean")
                put("send_key", s.sendKey)
                put("form_key", s.formKey)
                put("revision", s.revision)
            }, SaveAsNodeResponse::from)
            app.signals.postNodeCreated(saved.userNodeId ?: saved.id)
            return NodeFormResult(
                id = saved.id, userNodeId = saved.userNodeId, llmNodeId = saved.llmNodeId,
                spendCapped = saved.spendCapped, spendCapLiftsWithPayment = saved.spendCapLiftsWithPayment,
                spendCapLiftsOn = saved.spendCapLiftsOn, spendCapFreePeriodMessage = saved.freePeriodCapMessage,
                llmError = saved.llmError, subscriptionMessage = saved.subscriptionNotice, llmErrorCode = saved.llmErrorCode,
            )
        }
        val answer = app.api.post(ApiPath.TEXTMODE_START, buildJsonObject {
            put("content", s.content)
            put("privacy_level", s.privacy.raw)
            put("ai_usage", s.aiUsage.raw)
            put("auto_generate", autoGenerate)
            if (gleanEntry) put("entry", "glean")
            put("send_key", s.sendKey)
        }, TextmodeStartResponse::from)
        app.signals.postNodeCreated(answer.userNodeId)
        return NodeFormResult(
            id = answer.userNodeId, userNodeId = answer.userNodeId, llmNodeId = answer.llmNodeId,
            spendCapped = answer.spendCapped, spendCapLiftsWithPayment = answer.spendCapLiftsWithPayment,
            spendCapLiftsOn = answer.spendCapLiftsOn, spendCapFreePeriodMessage = answer.freePeriodCapMessage,
            llmError = answer.llmError, subscriptionMessage = answer.subscriptionNotice, llmErrorCode = answer.llmErrorCode,
        )
    }

    /** The thread a Text mode entry opens: the entry with its reply pending, else what there is. */
    fun destination(result: NodeFormResult): AppRoute.Thread? {
        val llm = result.llmNodeId
        val user = result.userNodeId
        return when {
            llm != null && user != null -> AppRoute.Thread(user, llm)
            llm != null -> AppRoute.Thread(llm, llm)
            user != null -> AppRoute.Thread(user)
            result.id != null -> AppRoute.Thread(result.id)
            else -> null
        }
    }
}
