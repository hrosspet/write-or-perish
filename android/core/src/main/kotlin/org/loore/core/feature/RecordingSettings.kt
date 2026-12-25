package org.loore.core.feature

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.model.AIUsage
import org.loore.core.model.PrivacyLevel
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest

/**
 * A privacy or AI usage chosen in the form while it dictates, or before the
 * text is in it, is saved at once with the recording's own draft (A.245): the
 * form has no text to save yet, and that draft is what is taken up once the
 * form was left. One request at a time, with everything chosen so far; one
 * without an answer, or with a 5xx, goes again after [intervalMs], also when
 * the form has let go of the recording by then or was closed ([scope] is the
 * session's). Once the text is in the form its own draft takes the choices
 * ([NodeFormModel]). A recording whose text did not come is offered in this
 * place again, so a choice still reaches it ([failed]).
 */
internal class RecordingSettings(private val api: ApiClient, private val scope: CoroutineScope, private val intervalMs: Long) {
    private class Recording(var sessionId: String?) {
        /** What the recording's draft has not taken yet. */
        var unsaved: JsonObject? = null
        var sending = false

        /** Its text is in the form. */
        var hasText = false

        /** The strictest settings it has had, once it failed. */
        var strictest: Pair<PrivacyLevel, AIUsage>? = null
    }

    private var recording: Recording? = null

    /** A recording begins (its id comes later: [named]), or one left behind is turned into text. */
    fun begin(sessionId: String? = null) {
        recording = Recording(sessionId)
    }

    fun named(sessionId: String) {
        val r = recording ?: return
        r.sessionId = sessionId
        send(r)
    }

    /** What was chosen by hand so far (null: not chosen). */
    fun save(privacy: PrivacyLevel?, aiUsage: AIUsage?) {
        val r = recording ?: return
        // The text's own draft takes it. An earlier choice still on its way to the recording must not arrive last there.
        if (r.hasText && r.unsaved == null) return
        r.strictest = r.strictest?.let { (level, usage) ->
            minOf(level, privacy ?: level, compareBy { it.openness }) to minOf(usage, aiUsage ?: usage, compareBy { it.openness })
        }
        r.unsaved = buildJsonObject {
            privacy?.let { put("privacy_level", (r.strictest?.first ?: it).raw) }
            aiUsage?.let { put("ai_usage", (r.strictest?.second ?: it).raw) }
        }
        send(r)
    }

    /** The text is in the form. */
    fun end() {
        recording?.hasText = true
    }

    /**
     * Its text did not come, and it waits for the person with [privacy] and [aiUsage]. What they choose now is for
     * it too, but the form may hold another text by then: no choice makes the recording more open.
     */
    fun failed(privacy: PrivacyLevel, aiUsage: AIUsage) {
        recording?.strictest = privacy to aiUsage
    }

    /**
     * The form is through with the recording (left behind, another device's, discarded, sent): what was chosen
     * until now still goes to it, later choices are for the next text.
     */
    fun leave() {
        recording = null
    }

    private fun send(r: Recording) {
        val path = ApiPath.streamingSettings(r.sessionId ?: return)
        if (r.sending) return
        r.sending = true
        scope.launch {
            while (true) {
                val settings = r.unsaved ?: break
                try {
                    api.send(ApiRequest.json("POST", path, settings))
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    // Refused (4xx), as an entry already or as discarded: the choice stays in the form.
                    if ((e as? ApiError)?.status !in 400..499) {
                        delay(intervalMs)
                        continue
                    }
                }
                if (r.unsaved === settings) r.unsaved = null
            }
            r.sending = false
        }
    }
}
