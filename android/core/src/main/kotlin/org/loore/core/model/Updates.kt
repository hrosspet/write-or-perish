package org.loore.core.model

import kotlinx.serialization.json.JsonObject
import org.loore.core.json.bool
import org.loore.core.json.flexibleInt
import org.loore.core.json.instant
import org.loore.core.json.list
import org.loore.core.json.obj
import org.loore.core.json.requireInt
import org.loore.core.json.string
import java.time.Instant

/** `GET /api/updates`: the dev-update channel (port of `Updates.swift`). */
data class UpdatesPayload(
    val changelog: List<ChangelogSection> = emptyList(),
    val notifications: List<UpdateNotification> = emptyList(),
    val polls: List<PendingPoll> = emptyList(),
) {
    val totalCount: Int get() = changelog.size + notifications.size + polls.size
    val isEmpty: Boolean get() = totalCount == 0

    companion object {
        fun from(o: JsonObject) = UpdatesPayload(
            changelog = o.list("changelog", ChangelogSection::from),
            notifications = o.list("notifications", UpdateNotification::from),
            polls = o.list("polls", PendingPoll::from),
        )
    }
}

data class ChangelogSection(
    /** Section slug from `backend/user_changelog.md`. */
    val id: String,
    val title: String,
    /** Date-only ("2026-09-28"), shown verbatim. */
    val date: String?,
    /** Markdown; may contain in-app links such as `/account#model`. */
    val body: String,
) {
    companion object {
        fun from(o: JsonObject): ChangelogSection? {
            val id = o.string("id") ?: return null
            return ChangelogSection(id, o.string("title", ""), o.string("date"), o.string("body", ""))
        }
    }
}

data class UpdateNotification(
    val id: Int,
    /** Open set: "profile_ready", "fix_ready", "issue_declined", "x_disconnected", … */
    val type: String,
    val title: String,
    val body: String? = null,
    /** In-app path ("/profile") or absolute https URL. */
    val link: String? = null,
    val createdAt: Instant? = null,
    val version: Int? = null,
    val versionCreatedAt: Instant? = null,
) {
    companion object {
        fun from(o: JsonObject): UpdateNotification {
            val meta = o.obj("meta")
            return UpdateNotification(
                id = o.requireInt("id"),
                type = o.string("type", ""),
                title = o.string("title", ""),
                body = o.string("body"),
                link = o.string("link"),
                createdAt = o.instant("created_at"),
                version = meta?.flexibleInt("version"),
                versionCreatedAt = meta?.instant("created_at"),
            )
        }
    }
}

data class PollResponse(
    /** "drafting" | "draft" | "draft_failed" | "sent" | "declined" */
    val status: String,
    val content: String,
    /** Model id when the text is the AI draft verbatim. */
    val generatedBy: String?,
    /** That model's name as the apps show it (the server's `generated_by_name`, 2026-12-14); null from a server without it. */
    val generatedByName: String? = null,
) {
    /**
     * The "Drafted by" line's model (web `draftedBy`): the one that wrote the
     * draft, else (a server without `generated_by_name`) [fallback], the one a
     * new draft would use.
     */
    fun draftedBy(fallback: String): String = generatedByName?.trim()?.takeIf { it.isNotEmpty() } ?: fallback

    companion object {
        fun from(o: JsonObject) = PollResponse(
            o.string("status", ""),
            o.string("content", ""),
            o.string("generated_by"),
            o.string("generated_by_name"),
        )
    }
}

data class PendingPoll(
    val id: Int,
    val question: String,
    val active: Boolean? = null,
    /** Display name of the model that would draft the answer. */
    val draftModel: String? = null,
    /** "derived" | "recent_window" */
    val draftDataSource: String? = null,
    val response: PollResponse? = null,
) {
    companion object {
        fun from(o: JsonObject): PendingPoll {
            val terms = o.obj("draft_terms")
            return PendingPoll(
                id = o.requireInt("id"),
                question = o.string("question", ""),
                active = o.bool("active"),
                draftModel = terms?.string("model"),
                draftDataSource = terms?.string("data_source"),
                response = o.obj("response")?.let(PollResponse::from),
            )
        }
    }
}
