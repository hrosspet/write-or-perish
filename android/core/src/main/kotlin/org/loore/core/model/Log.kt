package org.loore.core.model

import kotlinx.serialization.json.JsonObject
import org.loore.core.json.LooreJson
import org.loore.core.json.bool
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.list
import org.loore.core.json.requireInt
import org.loore.core.json.string
import java.time.Instant

/** `GET /api/log` answer. Pass [nextCursor] back unchanged. */
data class LogPage(
    val nodes: List<LogCard>,
    val hasMore: Boolean,
    val nextCursor: String?,
    val page: Int?,
) {
    companion object {
        fun from(o: JsonObject) = LogPage(
            nodes = o.list("nodes", LogCard::from),
            hasMore = o.bool("has_more", false),
            nextCursor = o.string("next_cursor"),
            page = o.int("page"),
        )

        fun parse(text: String): LogPage = from(LooreJson.parseObject(text))
    }
}

/** A Log card. [id] is the display node (open it); rename and delete target [threadRootId]. */
data class LogCard(
    val id: Int,
    val threadRootId: Int = id,
    val newestNodeId: Int? = null,
    val threadName: String? = null,
    val canRename: Boolean = true,
    val preview: String = "",
    val nodeType: NodeType = NodeType.USER,
    val childCount: Int = 0,
    val createdAt: Instant? = null,
    val pinnedAt: Instant? = null,
    val username: String = "",
    val humanOwnerUsername: String? = null,
    val llmModel: String? = null,
    val origin: String? = null,
    val hasOriginalAudio: Boolean = false,
    val promptKey: String? = null,
) {
    companion object {
        fun from(o: JsonObject): LogCard {
            val id = o.requireInt("id")
            return LogCard(
                id = id,
                threadRootId = o.int("thread_root_id") ?: id,
                newestNodeId = o.int("newest_node_id"),
                threadName = o.string("thread_name"),
                canRename = o.bool("can_rename", true),
                preview = o.string("preview", ""),
                nodeType = o.string("node_type")?.let(::NodeType) ?: NodeType.USER,
                childCount = o.int("child_count", 0),
                createdAt = o.instant("created_at"),
                pinnedAt = o.instant("pinned_at"),
                username = o.string("username", ""),
                humanOwnerUsername = o.string("human_owner_username"),
                llmModel = o.string("llm_model"),
                origin = o.string("origin"),
                hasOriginalAudio = o.bool("has_original_audio", false),
                promptKey = o.string("prompt_key"),
            )
        }
    }
}

/** `PUT /api/nodes/<root>/thread-name` answer. */
data class ThreadNameResponse(val threadName: String?) {
    companion object {
        fun from(o: JsonObject) = ThreadNameResponse(o.string("thread_name"))
    }
}

/** `DELETE /api/nodes/<id>` answer. */
data class NodeDeleteResponse(val scheduled: Int?, val deletedPinnedIds: List<Int>) {
    companion object {
        fun from(o: JsonObject) = NodeDeleteResponse(
            scheduled = o.int("scheduled"),
            deletedPinnedIds = (o["deleted_pinned_ids"] as? kotlinx.serialization.json.JsonArray)
                ?.mapNotNull { (it as? kotlinx.serialization.json.JsonPrimitive)?.content?.toIntOrNull() }
                ?: emptyList(),
        )
    }
}
