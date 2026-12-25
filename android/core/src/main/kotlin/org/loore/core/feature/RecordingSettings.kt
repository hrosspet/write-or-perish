package org.loore.core.feature

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.serialization.json.add
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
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
 * closed. One request at a time for each recording, with everything that has no
 * answer yet; one without an answer, or with a 5xx, goes again. What the server
 * has answered never goes again: another device can have chosen something else
 * for the recording since. One for each session
 * ([UnsavedDrafts]; [scope] is the session's).
 */
internal class RecordingChoices(private val scope: CoroutineScope) {
    /** What was chosen for the recording itself, and what for a text beside it: that counts only where it is stricter. */
    private data class Choice(val forIt: ChosenSettings, val ifStricter: ChosenSettings) {
        fun after(settings: ChosenSettings): ChosenSettings = forIt.after(ifStricter.strictestWith(settings))

        /** What was chosen since [sent] went out; null: nothing. */
        fun since(sent: Choice): Choice? =
            Choice(forIt.otherThan(sent.forIt), ifStricter.otherThan(sent.ifStricter)).takeUnless { it.forIt.isEmpty && it.ifStricter.isEmpty }
    }

    /** By recording (its session), until the server has it or refuses it. */
    private val onTheWay = mutableMapOf<String, Choice>()

    fun isOnTheWay(sessionId: String): Boolean = sessionId in onTheWay

    /** What was chosen for a recording whose draft had [settings] when the server was asked. */
    fun newest(sessionId: String, settings: ChosenSettings): ChosenSettings = onTheWay[sessionId]?.after(settings) ?: settings

    /**
     * [onlyStricter]: it wasn't chosen for the recording itself, for which something stricter can have been chosen
     * elsewhere in the meantime. [againMs]: the pause before a request that got no answer is made again.
     */
    fun save(api: ApiClient, sessionId: String, chosen: ChosenSettings, againMs: Long, onlyStricter: Boolean = false) {
        val before = onTheWay[sessionId]
        val forIt = before?.forIt ?: ChosenSettings()
        val ifStricter = before?.ifStricter ?: ChosenSettings()
        onTheWay[sessionId] = if (onlyStricter) {
            // Beside one for the recording itself that hasn't arrived yet, the stricter of the two is that one now.
            val both = forIt.strictestWith(chosen)
            Choice(both.whereIn(forIt), chosen.strictestWith(ifStricter).whereNotIn(forIt))
        } else {
            Choice(chosen.after(forIt), ifStricter.whereNotIn(chosen))
        }
        // This choice follows the one that is on its way.
        if (before != null) return
        scope.launch {
            while (true) {
                val sent = onTheWay[sessionId] ?: break
                if (!answered(api, sessionId, sent)) {
                    delay(againMs)
                    continue
                }
                val next = onTheWay[sessionId]?.since(sent)
                if (next == null) onTheWay.remove(sessionId) else onTheWay[sessionId] = next
            }
        }
    }

    /** Whether the server has it now, or refused it (4xx, as an entry already or as discarded): then the choice stays in the form. */
    private suspend fun answered(api: ApiClient, sessionId: String, choice: Choice): Boolean {
        val all = choice.forIt.after(choice.ifStricter)
        val body = buildJsonObject {
            all.privacy?.let { put("privacy_level", it.raw) }
            all.aiUsage?.let { put("ai_usage", it.raw) }
            // A server from before doesn't know this and takes both as they are.
            if (!choice.ifStricter.isEmpty) {
                putJsonArray("only_stricter") {
                    if (choice.ifStricter.privacy != null) add("privacy_level")
                    if (choice.ifStricter.aiUsage != null) add("ai_usage")
                }
            }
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
 * The recording whose text is still to come into a form, dictated there or
 * taken up at the offer. A privacy or AI usage chosen for it is saved at once
 * with the recording's own draft (A.245): the form has no text to save yet, and
 * that draft is what is taken up once the form was left. Once the text is in
 * the form its own draft takes the choices ([NodeFormModel]). A recording whose
 * text did not come waits in this place, so a choice still reaches it ([failed]).
 */
internal class RecordingSettings(private val api: ApiClient, private val choices: RecordingChoices, private val intervalMs: Long) {
    private class Recording(var sessionId: String?, var has: ChosenSettings) {
        /** Those of its settings that the person chose here since it began, or since they took it up. */
        var since = ChosenSettings()

        /** Its text does not come any more: it waits until the person takes it up again. */
        var failed = false
    }

    private var recording: Recording? = null

    /** What the recording whose text is still to come has by now; null: there is none. */
    val has: ChosenSettings? get() = recording?.has

    /** Which of them the person chose here since it began. */
    val since: ChosenSettings get() = recording?.since ?: ChosenSettings()

    /** A dictation begins with these settings; its id comes later ([named]). */
    fun begin(has: ChosenSettings) {
        recording = Recording(null, has)
    }

    fun named(sessionId: String) {
        val r = recording ?: return
        r.sessionId = sessionId
        save(r, r.since)
    }

    /** What this form knows of a recording whose text is to come into it, or did not come and waits. */
    fun knows(sessionId: String): ChosenSettings? = recording?.takeIf { it.sessionId == sessionId }?.has

    /** One that waited, and [has] these, is turned into text for this form. */
    fun recover(sessionId: String, has: ChosenSettings) {
        recording = Recording(sessionId, choices.newest(sessionId, has))
    }

    /**
     * What the server says that it has now: maybe chosen where it was held, since it was offered here. One that a server
     * from before doesn't name is no stricter than what a new text starts with there now. That can have become as strict
     * as this recording without this app knowing: what the offer said stays. Of what was chosen here since, and what the
     * server says, the stricter one counts: a choice that arrived is in that already.
     */
    fun hasNow(named: ChosenSettings) {
        val r = recording ?: return
        r.has = r.since.strictestWith(choices.newest(r.sessionId ?: return, named)).after(r.has)
    }

    /** The person chose [setting] just now. [held]: the recording whose text the form has already. */
    fun choose(setting: ChosenSettings, held: String?) {
        val r = recording
        if (r != null) {
            r.since = setting.after(r.since)
            save(r, setting)
        } else if (held != null && choices.isOnTheWay(held)) {
            // The text's own draft takes it. An earlier choice still on its way to the recording must not arrive last there.
            choices.save(api, held, setting, intervalMs)
        }
    }

    /** [chosen] was chosen in the form for something else: for the recording it counts only where it is stricter. */
    fun beside(chosen: ChosenSettings) {
        recording?.let { save(it, chosen.stricterThan(it.has), onlyStricter = true) }
    }

    /**
     * Its text did not come, and it waits in this place. What the person has chosen and chooses now is for it too, but
     * the form may hold another text by then: no choice makes the recording more open.
     */
    fun failed(chosen: ChosenSettings) {
        val r = recording ?: return
        // It never began.
        if (r.sessionId == null) return leave()
        r.failed = true
        save(r, chosen)
    }

    /**
     * The form is through with the recording (its text is in the form, it was left behind, is another device's, was
     * discarded or sent): what was chosen until now still goes to it, later choices are for the form's text.
     */
    fun leave() {
        recording = null
    }

    private fun save(r: Recording, settings: ChosenSettings, onlyStricter: Boolean = r.failed) {
        val forIt = if (r.failed) settings.stricterThan(r.has) else settings
        if (forIt.isEmpty) return
        r.has = forIt.after(r.has)
        // Without its id yet: it goes there with that ([named]).
        r.sessionId?.let { choices.save(api, it, forIt, intervalMs, onlyStricter) }
    }
}
