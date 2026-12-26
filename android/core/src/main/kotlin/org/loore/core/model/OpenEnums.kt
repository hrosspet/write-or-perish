package org.loore.core.model

// String values the backend adds to without versioning (`OpenEnum.swift`):
// each type keeps the raw value, so an unknown one survives as itself
// (`isKnown` false) instead of failing the payload. Known values are constants.

/** `privacy_level` (circles: read by the people the author chose; with Circles off, or nobody chosen, by nobody else). */
@JvmInline
value class PrivacyLevel(val raw: String) {
    val isKnown: Boolean get() = raw in KNOWN

    /** 0: the strictest, and one this version does not know. */
    val openness: Int get() = if (this == PUBLIC) 2 else if (this == CIRCLES) 1 else 0

    companion object {
        val PRIVATE = PrivacyLevel("private")
        val CIRCLES = PrivacyLevel("circles")
        val PUBLIC = PrivacyLevel("public")
        private val KNOWN = setOf("private", "circles", "public")
    }
}

/**
 * `ai_usage`: `chat` and `train` let the AI read the content. The wire value
 * `"none"` is its own value, [OFF] (§2 conventions).
 */
@JvmInline
value class AIUsage(val raw: String) {
    /** Whether the AI may read content with this setting (web `utils/aiUsage.js`). */
    val allowsAI: Boolean get() = this == CHAT || this == TRAIN
    val isKnown: Boolean get() = raw in KNOWN

    /** As [PrivacyLevel.openness]. */
    val openness: Int get() = if (this == TRAIN) 2 else if (this == CHAT) 1 else 0

    companion object {
        val OFF = AIUsage("none")
        val CHAT = AIUsage("chat")
        val TRAIN = AIUsage("train")
        private val KNOWN = setOf("none", "chat", "train")
    }
}

/** `node_type`. The backend says to treat an unknown type as `user`. */
@JvmInline
value class NodeType(val raw: String) {
    val isKnown: Boolean get() = raw in KNOWN

    companion object {
        val USER = NodeType("user")
        val LLM = NodeType("llm")
        val LINK = NodeType("link")
        private val KNOWN = setOf("user", "llm", "link")
    }
}

/** Status of an async task (LLM, TTS, transcription). */
@JvmInline
value class TaskStatus(val raw: String) {
    /** The poller's terminal set: completed, failed, cancelled. */
    val isTerminal: Boolean get() = this == COMPLETED || this == FAILED || this == CANCELLED
    val isInFlight: Boolean get() = this == PENDING || this == PROCESSING

    companion object {
        val PENDING = TaskStatus("pending")
        val PROCESSING = TaskStatus("processing")
        val COMPLETED = TaskStatus("completed")
        val FAILED = TaskStatus("failed")
        val CANCELLED = TaskStatus("cancelled")
    }
}

/** `plan`: voice mode = alpha/pro or admin. */
@JvmInline
value class Plan(val raw: String) {
    companion object {
        val FREE = Plan("free")
        val ALPHA = Plan("alpha")
        val PRO = Plan("pro")
    }
}

/** `prefill_consent` answer on the consent card. */
@JvmInline
value class PrefillConsent(val raw: String) {
    companion object {
        val YES = PrefillConsent("yes")
        val NO = PrefillConsent("no")
    }
}
