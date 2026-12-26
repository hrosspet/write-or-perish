package org.loore.core.model

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.loore.core.json.bool
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.requireInt
import org.loore.core.json.string
import org.loore.core.net.ApiError
import org.loore.core.voice.InterruptedDraft
import java.time.Instant

// Writing: drafts, the answers of the routes that save entries, and the rules
// for long and shared threads (`Drafts.swift`, `Nodes.swift`, `Replies.swift`,
// `ThreadLength.swift`, `SharedThread.swift`, `LLMRequestError.swift`).

/** The most characters one entry may hold, counted as JavaScript counts (UTF-16 code units). */
const val NODE_CHAR_CAP = 100_000

/** The privacy and AI usage chosen by hand for a text (A.245); null: not chosen. */
data class ChosenSettings(val privacy: PrivacyLevel? = null, val aiUsage: AIUsage? = null) {
    val isEmpty: Boolean get() = privacy == null && aiUsage == null

    /** These, and where nothing was chosen what [before] has. */
    fun after(before: ChosenSettings): ChosenSettings = ChosenSettings(privacy ?: before.privacy, aiUsage ?: before.aiUsage)

    /** Of each setting the stricter one of these and [other]; where only one of the two has it, that. */
    fun strictestWith(other: ChosenSettings?): ChosenSettings = ChosenSettings(
        listOfNotNull(privacy, other?.privacy).minByOrNull { it.openness },
        listOfNotNull(aiUsage, other?.aiUsage).minByOrNull { it.openness },
    )

    /** Of these only what is stricter than what a recording has. */
    fun stricterThan(has: ChosenSettings): ChosenSettings = ChosenSettings(
        privacy?.takeIf { level -> has.privacy?.let { level.openness < it.openness } ?: true },
        aiUsage?.takeIf { usage -> has.aiUsage?.let { usage.openness < it.openness } ?: true },
    )

    /** Of these only the settings that [other] has, too. */
    fun whereIn(other: ChosenSettings) = ChosenSettings(privacy.takeIf { other.privacy != null }, aiUsage.takeIf { other.aiUsage != null })

    /** Of these only the settings that [other] doesn't have. */
    fun whereNotIn(other: ChosenSettings) = ChosenSettings(privacy.takeIf { other.privacy == null }, aiUsage.takeIf { other.aiUsage == null })

    /** Of these only the settings that are others than in [before]. */
    fun otherThan(before: ChosenSettings) = ChosenSettings(privacy.takeIf { it != before.privacy }, aiUsage.takeIf { it != before.aiUsage })

    companion object {
        fun from(o: JsonObject) = ChosenSettings(o.string("privacy_level")?.let(::PrivacyLevel), o.string("ai_usage")?.let(::AIUsage))
    }
}

/**
 * `GET/POST /api/drafts/` (typed-text autosave). A draft from a recording also
 * carries [sessionId]: one that nobody has ended is offered
 * ([isUnfinishedRecording]); of a finished one [content] is the text, and the
 * entry gets its audio. [privacyLevel] and [aiUsage] (GET only) are what the
 * person chose by hand for it, as it holds now; null: nothing chosen, the
 * form's own start stands (A.245).
 */
data class Draft(
    val id: Int,
    val content: String = "",
    val nodeId: Int? = null,
    val parentId: Int? = null,
    val createdAt: Instant? = null,
    val updatedAt: Instant? = null,
    val parentDeleted: Boolean = false,
    val warning: String? = null,
    val sessionId: String? = null,
    val hasStoredChunks: Boolean = false,
    /** An edit draft last saved before its entry changed (#761): not loaded in place of the entry's text. */
    val olderThanEntry: Boolean = false,
    /** When the entry last changed (set with [olderThanEntry] or [olderDraft]). */
    val entryUpdatedAt: Instant? = null,
    /** Another draft of the place that lies under this one (#766, #1014). */
    val olderDraft: OlderEdit? = null,
    val privacyLevel: PrivacyLevel? = null,
    val aiUsage: AIUsage? = null,
    /** What the server says about the recording: a part that came late, for one (A.247). */
    val note: String? = null,
    /**
     * A recording of this place that waits for the person: this one, else one beside this text (#1027), else one
     * that another tab or device holds.
     */
    val recordingOnOffer: InterruptedDraft? = null,
    /** The server's name for this draft as it is now (`docs/DRAFTS.md`); null: a server from before. */
    val version: String? = null,
    /** What the recording has whose text this is, chosen by hand or not (A.247); null: a typed text, or a server from before. */
    val recorded: ChosenSettings? = null,
) {
    /** Nobody has ended that recording: its text is still to come, and the form offers it. */
    val isUnfinishedRecording: Boolean get() = sessionId != null && recordingOnOffer?.sessionId == sessionId

    val chosen: ChosenSettings get() = ChosenSettings(privacyLevel, aiUsage)

    /** This draft, to be offered beside the form's text. */
    fun asOlder() = OlderEdit(id, content, updatedAt, privacyLevel, aiUsage, sessionId, note, version, olderThanEntry, recorded)

    /**
     * A draft that isn't the form's text, with the settings chosen for it: offered beside that, never loaded over it
     * (#761, #766, #1014).
     */
    data class OlderEdit(
        val id: Int,
        val content: String,
        val updatedAt: Instant?,
        val privacyLevel: PrivacyLevel? = null,
        val aiUsage: AIUsage? = null,
        /** The finished recording whose text this is, and what the server says about that. */
        val sessionId: String? = null,
        val note: String? = null,
        val version: String? = null,
        /** An edit written on an older version of the entry. */
        val olderThanEntry: Boolean = false,
        val recorded: ChosenSettings? = null,
    ) {
        val chosen: ChosenSettings get() = ChosenSettings(privacyLevel, aiUsage)

        /** As the draft of its place. */
        fun asDraft() = Draft(
            id, content, updatedAt = updatedAt, sessionId = sessionId, privacyLevel = privacyLevel, aiUsage = aiUsage, note = note,
            version = version, olderThanEntry = olderThanEntry, recorded = recorded,
        )

        companion object {
            fun from(o: JsonObject): OlderEdit {
                val version = o.string("version")
                return OlderEdit(
                    o.requireInt("id"), o.string("content", ""), o.instant("updated_at"),
                    o.string("privacy_level")?.let(::PrivacyLevel), o.string("ai_usage")?.let(::AIUsage), o.string("session_id"),
                    o.string("note"), version,
                    // A server from before names no version, and only edits of that kind.
                    olderThanEntry = o.bool("older_than_entry", version == null),
                    recorded = o.obj("recorded")?.let(ChosenSettings::from),
                )
            }
        }
    }

    companion object {
        /** What a form's place has to offer beside its text: `interrupted` and `live_elsewhere`, also of a 404. */
        fun offered(o: JsonObject): InterruptedDraft? {
            fun recording(key: String) = o.obj(key)?.let { runCatching { InterruptedDraft.from(it) }.getOrNull() }
            return recording("interrupted") ?: recording("live_elsewhere")?.copy(liveElsewhere = true)
        }

        fun from(o: JsonObject) = Draft(
            id = o.requireInt("id"),
            content = o.string("content", ""),
            nodeId = o.int("node_id"),
            parentId = o.int("parent_id"),
            createdAt = o.instant("created_at"),
            updatedAt = o.instant("updated_at"),
            parentDeleted = o.bool("parent_deleted", false),
            warning = o.string("warning"),
            sessionId = o.string("session_id"),
            hasStoredChunks = o.bool("has_stored_chunks", false),
            olderThanEntry = o.bool("older_than_entry", false),
            entryUpdatedAt = o.instant("entry_updated_at"),
            olderDraft = o.obj("older_draft")?.let { runCatching { OlderEdit.from(it) }.getOrNull() },
            privacyLevel = o.string("privacy_level")?.let(::PrivacyLevel),
            aiUsage = o.string("ai_usage")?.let(::AIUsage),
            note = o.string("note"),
            recorded = o.obj("recorded")?.let(ChosenSettings::from),
            recordingOnOffer = if (o.string("session_id") != null && o.bool("has_stored_chunks", false)) InterruptedDraft.from(o) else offered(o),
            version = o.string("version"),
        )
    }
}

/** `POST /api/nodes/` answer. [tipId] is the node to open when a long entry was split into a chain. */
data class NodeCreateResponse(
    val id: Int,
    val privacyLevel: PrivacyLevel? = null,
    val aiUsage: AIUsage? = null,
    val splitInto: Int? = null,
    val tipId: Int? = null,
) {
    companion object {
        fun from(o: JsonObject) = NodeCreateResponse(
            id = o.requireInt("id"),
            privacyLevel = o.string("privacy_level")?.let(::PrivacyLevel),
            aiUsage = o.string("ai_usage")?.let(::AIUsage),
            splitInto = o.int("split_into"),
            tipId = o.int("tip_id"),
        )
    }
}

/** `PUT /api/nodes/<id>` answer. */
data class NodeUpdateResponse(
    val node: NodeDetail,
    val descendantsUpdated: Int = 0,
    /** Replies "apply to my replies" left at Chat: written from X posts (#689) or an errand's pages (A.240). */
    val keptFromTrain: Int = 0,
    /** The server's sentence about why they were left there. */
    val keptFromTrainMessage: String? = null,
) {
    companion object {
        fun from(o: JsonObject) = NodeUpdateResponse(
            node = NodeDetail.from(o.obj("node") ?: throw IllegalArgumentException("missing node")),
            descendantsUpdated = o.int("descendants_updated", 0),
            keptFromTrain = o.int("kept_from_train", 0),
            keptFromTrainMessage = o.string("kept_from_train_message"),
        )
    }
}

/** `POST /api/nodes/<id>/llm` answer (202): [nodeId] is the new pending reply. */
data class LLMRequestResponse(val nodeId: Int, val status: TaskStatus? = null) {
    companion object {
        fun from(o: JsonObject) = LLMRequestResponse(o.requireInt("node_id"), o.string("status")?.let(::TaskStatus))
    }
}

/** `POST /api/textmode/start` and `/api/textmode/from-node/<id>` (202). */
data class TextmodeStartResponse(
    val conversationId: Int? = null,
    val promptNodeId: Int? = null,
    val userNodeId: Int,
    /** start only: the entry's last part when it was split into a chain (the reply sits under it). */
    val tipId: Int? = null,
    val llmNodeId: Int? = null,
    val spendCapped: Boolean = false,
    val spendCapLiftsWithPayment: Boolean = false,
    /** The day the cap resets (`spend_cap_lifts_on`), when capped. */
    override val spendCapLiftsOn: Instant? = null,
    /** First letters: the free period's cap and the server's sentence for it. */
    override val spendCapLiftsWithFounder: Boolean = false,
    override val spendCapMessage: String? = null,
    val llmError: String? = null,
    val subscriptionRequired: Boolean = false,
    val subscriptionMessage: String? = null,
    /** Why the reply was skipped, as a code: `thread_too_long` (#648), `auto_generate_off`. */
    val llmErrorCode: String? = null,
) : SpendCapCarrying {
    /** Payments on, no AI replies (#438): the message to show, or null. */
    val subscriptionNotice: String?
        get() = if (subscriptionRequired) subscriptionMessage ?: ApiError.DEFAULT_SUBSCRIPTION_MESSAGE else null

    companion object {
        fun from(o: JsonObject) = TextmodeStartResponse(
            conversationId = o.int("conversation_id"),
            promptNodeId = o.int("prompt_node_id"),
            userNodeId = o.requireInt("user_node_id"),
            tipId = o.int("tip_id"),
            llmNodeId = o.int("llm_node_id"),
            spendCapped = o.bool("spend_capped", false),
            spendCapLiftsWithPayment = o.bool("spend_cap_lifts_with_payment", false),
            spendCapLiftsOn = o.instant("spend_cap_lifts_on"),
            spendCapLiftsWithFounder = o.bool("spend_cap_lifts_with_founder", false),
            spendCapMessage = o.string("spend_cap_message"),
            llmError = o.string("llm_error"),
            subscriptionRequired = o.bool("subscription_required", false),
            subscriptionMessage = o.string("subscription_message"),
            llmErrorCode = o.string("llm_error_code"),
        )
    }
}

/** `DELETE /api/nodes/<id>` answer. */
data class NodeDeleteResponse(
    val scheduled: Int? = null,
    val orphanedPromptDeleted: Int? = null,
    val deletedPinnedIds: List<Int> = emptyList(),
) {
    companion object {
        fun from(o: JsonObject) = NodeDeleteResponse(
            scheduled = o.int("scheduled"),
            orphanedPromptDeleted = o.int("orphaned_prompt_deleted"),
            deletedPinnedIds = (o["deleted_pinned_ids"] as? JsonArray)
                ?.let { array -> array.map { (it as? kotlinx.serialization.json.JsonPrimitive)?.content?.toIntOrNull() } }
                ?.takeIf { ids -> ids.all { it != null } }?.filterNotNull() ?: emptyList(),
        )
    }
}

/**
 * `thread_length` on `GET /api/nodes/<id>` (owner only, #648): how close the
 * next AI reply under the node is to the limit. No price, token counts or
 * percentages are shown.
 */
enum class ThreadLength(val raw: String) {
    /** From 90 % of the limit: a calm notice above the reply form. */
    NOTICE("notice"),
    /** At the limit: no AI reply here; the form offers a new thread. */
    LIMIT("limit");

    companion object {
        /** The refusal's error code (409, `llm_error_code`, `warning_code`, `error_code`). */
        const val CODE = "thread_too_long"
        const val NOTICE_TEXT = "This thread is getting long. Each AI reply reads all of it, so AI replies here " +
            "will stop soon. You can start a new thread to keep going."
        const val LIMIT_TEXT = "This thread is too long for another AI reply. Each reply reads the whole thread, " +
            "including what it quotes, and this one has grown too large. You can still write here. " +
            "To keep talking with AI, start a new thread."
        const val NEW_THREAD_LABEL = "Start a new thread"
        /** Said aloud in Voice mode when a turn is refused (#648). */
        const val SPOKEN_TEXT = "This thread is too long for another reply. Start a new thread to keep talking."
        /** The Voice screen's heading in place of the record button. */
        const val BLOCK_TITLE = "This thread is too long"

        /** Unknown values (a later server) are no state. */
        fun from(raw: String?): ThreadLength? = entries.firstOrNull { it.raw == raw }

        fun isRefusal(code: String?): Boolean = code == CODE

        /** A server text trimmed, or null when there is none to show. */
        fun message(raw: String?): String? = raw?.trim()?.takeIf { it.isNotEmpty() }
    }
}

/**
 * People other than the owner can read a node with this privacy: anything
 * but private. Loore never replies by itself in such a thread (2026-11-12).
 */
val PrivacyLevel?.isSharedWithOthers: Boolean
    get() {
        val raw = this?.raw ?: return false
        return raw.isNotEmpty() && raw != PrivacyLevel.PRIVATE.raw
    }

/** AI replies in shared threads (`SharedThread.swift`). */
object SharedThread {
    const val AUTO_GENERATE_OFF_CODE = "auto_generate_off"
    const val REPLY_IN_PROGRESS_CODE = "reply_in_progress"
    const val AUTO_GENERATE_OFF_HINT = "Auto-generate is off in public and shared threads."
    const val AUTO_GENERATE_LOCKED_FORM_TEXT = AUTO_GENERATE_OFF_HINT +
        " You can tap LLM Response on the created node; the reply stays private until you change it."
    const val PRIVATE_REPLY_NOTE = "No other user sees this reply"

    /** A private AI reply of its owner's answering a node others can read. */
    fun showsPrivateReplyNote(
        isAIReply: Boolean,
        owned: Boolean,
        deleted: Boolean = false,
        privacy: PrivacyLevel?,
        parentPrivacy: PrivacyLevel?,
    ): Boolean = isAIReply && owned && !deleted && privacy == PrivacyLevel.PRIVATE && parentPrivacy.isSharedWithOthers
}

val ApiError.isAutoGenerateOff: Boolean get() = status == 409 && code == SharedThread.AUTO_GENERATE_OFF_CODE
val ApiError.isReplyInProgress: Boolean get() = status == 409 && code == SharedThread.REPLY_IN_PROGRESS_CODE
val ApiError.isThreadTooLong: Boolean get() = status == 409 && code == ThreadLength.CODE
val ApiError.isSpendCap: Boolean get() = this is ApiError.SpendCapReached

/** The server's "the text changed since the screen showed it" (#795, #799). */
val ApiError.isContentChanged: Boolean get() = status == 409 && code == "content_changed"

/**
 * 409 `quotes_not_public`: something about to be public quotes an entry that
 * isn't. Nothing was saved; the answer names each quoted entry.
 */
data class QuotesNotPublic(val message: String, val quoted: List<Quoted>) {
    data class Quoted(
        val id: Int,
        val canOpen: Boolean,
        val preview: String? = null,
        val permalink: String? = null,
        val privacyLevel: PrivacyLevel? = null,
    ) {
        /** The dialog row's text (web `QuotesNotPublicDialog`). */
        val rowText: String
            get() = when {
                !canOpen -> "An entry you can't open (#$id). Remove its quote to publish."
                !preview.isNullOrEmpty() -> preview
                else -> "Entry #$id"
            }
    }

    companion object {
        const val CODE = "quotes_not_public"
        const val FALLBACK_MESSAGE = "This can't be made public yet: it quotes an entry that isn't public. " +
            "Make the quoted entry public first, then try again."

        /** The refusal in [error], or null for any other error. */
        fun from(error: Throwable): QuotesNotPublic? {
            val apiError = error as? ApiError ?: return null
            if (apiError.status != 409 || apiError.code != CODE) return null
            val body = apiError.body
            val text = body?.error ?: ""
            val quoted = (body?.extra?.get("quoted") as? JsonArray).orEmpty().mapNotNull { element ->
                val o = element as? JsonObject ?: return@mapNotNull null
                val id = o.int("id") ?: return@mapNotNull null
                Quoted(id, o.bool("can_open", false), o.string("preview"), o.string("permalink"),
                    o.string("privacy_level")?.let(::PrivacyLevel))
            }
            return QuotesNotPublic(text.ifEmpty { FALLBACK_MESSAGE }, quoted)
        }
    }
}

/**
 * A request for an AI reply that failed or was refused (#747): a toast with
 * the server's sentence, unless the page already says it another way.
 */
object LLMRequestError {
    const val FALLBACK_MESSAGE = "Error requesting LLM response."

    fun toastMessage(error: Throwable): String? {
        val apiError = error as? ApiError ?: return FALLBACK_MESSAGE
        if (apiError.isSpendCap) return null
        // No AI replies on the account (#438): the banner says it (#776).
        if (apiError is ApiError.SubscriptionRequired) return null
        if (apiError.isAutoGenerateOff || apiError.isThreadTooLong) return null
        return apiError.userMessage(FALLBACK_MESSAGE)
    }
}
