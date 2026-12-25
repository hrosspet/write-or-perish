package org.loore.core.feature

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.loore.core.model.AIUsage
import org.loore.core.model.ChosenSettings
import org.loore.core.model.PrivacyLevel
import org.loore.core.net.ApiClient
import org.loore.core.net.ApiError
import org.loore.core.net.ApiPath
import org.loore.core.net.ApiRequest

/**
 * What was chosen for recordings, on its way to their own drafts (port of the
 * iPhone's `RecordingSettings.swift`, A.245). It is no form's: it has to
 * arrive also when the form has let go of the recording by then, or was
 * closed. One request at a time for each recording, with everything chosen so
 * far; one without an answer, or with a 5xx, goes again. One for each session
 * ([UnsavedDrafts]; [scope] is the session's).
 */
internal class RecordingChoices(private val scope: CoroutineScope) {
    /** By recording (its session), until the server has it or refuses it. */
    private val onTheWay = mutableMapOf<String, ChosenSettings>()

    fun isOnTheWay(sessionId: String): Boolean = sessionId in onTheWay

    /** What was chosen for a recording whose draft had [settings] when the server was asked. */
    fun newest(sessionId: String, settings: ChosenSettings): ChosenSettings = onTheWay[sessionId]?.after(settings) ?: settings

    /** [againMs]: the pause before a request that got no answer is made again. */
    fun save(api: ApiClient, sessionId: String, chosen: ChosenSettings, againMs: Long) {
        val before = onTheWay[sessionId]
        onTheWay[sessionId] = if (before == null) chosen else chosen.after(before)
        // This choice follows the one that is on its way.
        if (before != null) return
        scope.launch {
            while (true) {
                val sent = onTheWay[sessionId] ?: break
                if (!answered(api, sessionId, sent)) delay(againMs) else if (onTheWay[sessionId] == sent) onTheWay.remove(sessionId)
            }
        }
    }

    /** Whether the server has it now, or refused it (4xx, as an entry already or as discarded): then the choice stays in the form. */
    private suspend fun answered(api: ApiClient, sessionId: String, chosen: ChosenSettings): Boolean {
        val body = buildJsonObject {
            chosen.privacy?.let { put("privacy_level", it.raw) }
            chosen.aiUsage?.let { put("ai_usage", it.raw) }
        }
        return try {
            api.send(ApiRequest.json("POST", ApiPath.streamingSettings(sessionId), body))
            true
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            (e as? ApiError)?.status in 400..499
        }
    }
}

/**
 * The recording whose text is still to come into a form. A privacy or AI usage
 * chosen meanwhile is saved at once with the recording's own draft (A.245):
 * the form has no text to save yet, and that draft is what is taken up once
 * the form was left. Once the text is in the form its own draft takes the
 * choices ([NodeFormModel]). A recording whose text did not come is offered in
 * this place again, so a choice still reaches it ([failed]).
 */
internal class RecordingSettings(private val api: ApiClient, private val choices: RecordingChoices, private val intervalMs: Long) {
    private class Recording(var sessionId: String?) {
        /** Chosen before the recording had its id. */
        var unsent: ChosenSettings? = null

        /** Its text is in the form. */
        var hasText = false

        /**
         * Where its text may never come into this form (it failed, or was on offer): what its own draft has, and what
         * holds where that has none.
         */
        var has: ChosenSettings? = null
        var start = ChosenSettings()
    }

    private var recording: Recording? = null

    /** A recording begins; its id comes later ([named]). */
    fun begin() {
        recording = Recording(null)
    }

    /**
     * One that waited, and [has] these, is turned into text for this form ([start]: what the form shows where nothing
     * was chosen). Until that is here the form has another text, or none: no choice makes the recording more open.
     */
    fun recover(sessionId: String, has: ChosenSettings, start: ChosenSettings) {
        recording = Recording(sessionId).also {
            it.has = has
            it.start = start
        }
    }

    /** What a recording has by now that this form asked for its text; null: the form is through with it, or never asked. */
    fun settingsOf(sessionId: String): ChosenSettings? = recording?.takeIf { it.sessionId == sessionId }?.has

    fun named(sessionId: String) {
        val r = recording ?: return
        r.sessionId = sessionId
        r.unsent?.let { choices.save(api, sessionId, it, intervalMs) }
        r.unsent = null
    }

    /** What was chosen by hand so far. */
    fun save(chosen: ChosenSettings) {
        val r = recording ?: return
        val sessionId = r.sessionId
        // The text's own draft takes it. An earlier choice still on its way to the recording must not arrive last there.
        if (r.hasText && (sessionId == null || !choices.isOnTheWay(sessionId))) return
        val has = r.has
        val forIt = if (has == null) chosen else chosen.stricterThan(has.after(r.start))
        if (forIt.isEmpty) return
        if (has != null) r.has = forIt.after(has)
        if (sessionId == null) r.unsent = forIt.after(r.unsent ?: forIt) else choices.save(api, sessionId, forIt, intervalMs)
    }

    /** The text is in the form. */
    fun end() {
        recording?.hasText = true
        recording?.has = null
    }

    /**
     * Its text did not come, and it waits for the person with [privacy] and [aiUsage]. What they choose now is for
     * it too, but the form may hold another text by then: no choice makes the recording more open.
     */
    fun failed(privacy: PrivacyLevel, aiUsage: AIUsage) {
        recording?.has = ChosenSettings(privacy, aiUsage)
    }

    /**
     * The form is through with the recording (left behind, another device's, discarded, sent): what was chosen
     * until now still goes to it, later choices are for the next text.
     */
    fun leave() {
        recording = null
    }
}
