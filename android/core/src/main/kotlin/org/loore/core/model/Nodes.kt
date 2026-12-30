package org.loore.core.model

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import org.loore.core.json.LooreJson
import org.loore.core.json.bool
import org.loore.core.json.instant
import org.loore.core.json.int
import org.loore.core.json.obj
import org.loore.core.json.list
import org.loore.core.json.requireInt
import org.loore.core.json.string
import java.time.Instant

/** `_system_prompt_fields` on the focal node, ancestors and children (the parts the thread shows). */
data class SystemPromptFields(
    val isSystemPrompt: Boolean = false,
    val promptTitle: String? = null,
    val promptKey: String? = null,
    val promptVersionNumber: Int? = null,
    val profileVersion: Int? = null,
    val todoVersion: Int? = null,
    val shareGuidance: String? = null,
    val externalContentGuidance: String? = null,
    /** `context_artifacts.prompt`: the node carries a prompt, so an edit asks "Edit prompt for this thread only?". */
    val hasPromptArtifact: Boolean = false,
    /** `context_artifacts` as sent: the texts behind `{user_*}` placeholders. */
    val contextArtifacts: JsonObject? = null,
) {
    companion object {
        fun from(o: JsonObject): SystemPromptFields {
            val context = o.obj("context_artifacts")
            return SystemPromptFields(
                isSystemPrompt = o.bool("is_system_prompt", false),
                promptTitle = o.string("prompt_title"),
                promptKey = o.string("prompt_key"),
                promptVersionNumber = o.int("prompt_version_number"),
                profileVersion = context?.obj("profile")?.int("version_number"),
                todoVersion = context?.obj("todo")?.int("version_number"),
                shareGuidance = context?.obj("share_guidance")?.string("content"),
                externalContentGuidance = context?.obj("external_content_guidance")?.string("content"),
                hasPromptArtifact = context?.obj("prompt") != null,
                contextArtifacts = context,
            )
        }
    }
}

/** Author of the focal node: `user {id, username}` (for an AI reply, the model). */
data class NodeAuthor(val id: Int, val username: String)

/**
 * An element of `ancestors` (port of `AncestorNode`): alive ancestors carry
 * content; deleted ones the viewer could see come as tombstones.
 */
data class AncestorNode(
    val id: Int,
    val deleted: Boolean = false,
    val username: String? = null,
    val llmModel: String? = null,
    /**
     * A message Loore prepared (a first reflection's first message, made
     * ahead): labelled "Loore", not by its stored model, which no one changes
     * (`by_loore`).
     */
    val byLoore: Boolean = false,
    val content: String? = null,
    /** The person spoke over it (`interrupted`). */
    val spokenOver: SpokenOver? = null,
    val preview: String? = null,
    val nodeType: NodeType = NodeType.USER,
    val childCount: Int = 0,
    val createdAt: Instant? = null,
    val userId: Int? = null,
    val parentUserId: Int? = null,
    val aiUsage: AIUsage? = null,
    val privacyLevel: PrivacyLevel? = null,
    val systemPrompt: SystemPromptFields = SystemPromptFields(),
    /** Fetched through the X API: the editor offers no Train (#689). */
    val trainRefused: Boolean = false,
) {
    companion object {
        fun from(o: JsonObject) = AncestorNode(
            id = o.requireInt("id"),
            deleted = o.bool("deleted", false),
            username = o.string("username"),
            llmModel = o.string("llm_model"),
            byLoore = o.bool("by_loore", false),
            content = o.string("content"),
            spokenOver = SpokenOver.from(o.obj("interrupted")),
            preview = o.string("preview"),
            nodeType = o.string("node_type")?.let(::NodeType) ?: NodeType.USER,
            childCount = o.int("child_count", 0),
            createdAt = o.instant("created_at"),
            userId = o.int("user_id"),
            parentUserId = o.int("parent_user_id"),
            aiUsage = o.string("ai_usage")?.let(::AIUsage),
            privacyLevel = o.string("privacy_level")?.let(::PrivacyLevel),
            systemPrompt = SystemPromptFields.from(o),
            trainRefused = o.bool("train_refused", false),
        )
    }
}

/**
 * An element of `children`, recursive (port of `TreeNode`): a full node, a
 * tombstone (`deleted`, kept for its visible descendants) or an inaccessible
 * stub (`inaccessible`, only `id`). A plain class with identity equality: a
 * generated `equals` or `toString` would recurse through the whole tree.
 */
class TreeNode(
    val id: Int,
    val deleted: Boolean = false,
    val inaccessible: Boolean = false,
    val content: String? = null,
    /** The person spoke over it (`interrupted`). */
    val spokenOver: SpokenOver? = null,
    val nodeType: NodeType = NodeType.USER,
    val childCount: Int = 0,
    val createdAt: Instant? = null,
    val username: String? = null,
    val llmModel: String? = null,
    /**
     * A message Loore prepared (a first reflection's first message, made
     * ahead): labelled "Loore", not by its stored model, which no one changes
     * (`by_loore`).
     */
    val byLoore: Boolean = false,
    val origin: String? = null,
    val descendantCount: Int = 0,
    val userId: Int? = null,
    val parentUserId: Int? = null,
    val hasTTS: Boolean = false,
    val privacyLevel: PrivacyLevel? = null,
    val aiUsage: AIUsage? = null,
    val systemPrompt: SystemPromptFields = SystemPromptFields(),
    val trainRefused: Boolean = false,
    val children: List<TreeNode> = emptyList(),
) {
    override fun toString(): String = "TreeNode($id, ${children.size} children)"

    companion object {
        /** One node's own fields, without its children. */
        fun shallow(o: JsonObject, children: List<TreeNode>) = TreeNode(
            id = o.requireInt("id"),
            deleted = o.bool("deleted", false),
            inaccessible = o.bool("inaccessible", false),
            content = o.string("content"),
            spokenOver = SpokenOver.from(o.obj("interrupted")),
            nodeType = o.string("node_type")?.let(::NodeType) ?: NodeType.USER,
            childCount = o.int("child_count", 0),
            createdAt = o.instant("created_at"),
            username = o.string("username"),
            llmModel = o.string("llm_model"),
            byLoore = o.bool("by_loore", false),
            origin = o.string("origin"),
            descendantCount = o.int("descendant_count", 0),
            userId = o.int("user_id"),
            parentUserId = o.int("parent_user_id"),
            hasTTS = o.bool("has_tts", false),
            privacyLevel = o.string("privacy_level")?.let(::PrivacyLevel),
            aiUsage = o.string("ai_usage")?.let(::AIUsage),
            systemPrompt = SystemPromptFields.from(o),
            trainRefused = o.bool("train_refused", false),
            children = children,
        )

        /**
         * The reply tree under [children], built without recursion over its
         * depth (§3.21): a post-order walk with an explicit stack, so every
         * node's children are built before the node. As on the iPhone, a
         * child that does not read (no id, not an object) leaves its whole
         * `children` array empty.
         */
        fun buildForest(children: JsonArray?): List<TreeNode> {
            if (children == null) return emptyList()
            class Frame(val obj: JsonObject?, val kids: List<JsonObject>, var failed: Boolean) {
                var next = 0
                val built = mutableListOf<TreeNode>()
            }
            fun objectsOf(array: JsonArray?): Pair<List<JsonObject>, Boolean> {
                if (array == null) return emptyList<JsonObject>() to false
                val objects = array.mapNotNull { it as? JsonObject }
                return objects to (objects.size != array.size)
            }
            val (rootKids, rootFailed) = objectsOf(children)
            val root = Frame(null, rootKids, rootFailed)
            val stack = ArrayDeque<Frame>()
            stack.addLast(root)
            while (true) {
                val top = stack.last()
                if (top.next < top.kids.size) {
                    val child = top.kids[top.next++]
                    val (kids, failed) = objectsOf(child["children"] as? JsonArray)
                    stack.addLast(Frame(child, kids, failed))
                    continue
                }
                stack.removeLast()
                val built = if (top.failed) emptyList() else top.built.toList()
                if (top.obj == null) return built
                val node = runCatching { shallow(top.obj, built) }.getOrNull()
                if (node != null) stack.last().built += node else stack.last().failed = true
            }
        }
    }
}

/**
 * `tool_calls_meta` entry: what a reply did (`name`, `status`, …), kept whole
 * because each tool adds its own fields.
 */
data class ToolCallMeta(val name: String, val raw: JsonObject) {
    val isInternal: Boolean get() = name.startsWith("_")
    val status: String? get() = raw.string("status")
    /** "started" | "completed" | "failed" for proposal apply flows. */
    val applyStatus: String? get() = raw.string("apply_status")
    val applyError: String? get() = raw.string("apply_error")

    companion object {
        fun from(o: JsonObject) = ToolCallMeta(o.string("name", ""), o)
    }
}

/**
 * The focal node of `GET /api/nodes/<id>` with its ancestors and whole reply
 * tree (port of `NodeDetail`). A data class so a page can change one field
 * (an edit, a pin, a finished reply) with `copy`; its children are
 * [TreeNode]s, compared by identity.
 */
data class NodeDetail(
    val id: Int,
    val content: String,
    /**
     * The text with the marks of other languages (`<lang cs>…</lang>`), which
     * [content] leaves out; null when it has none or the viewer can't edit it.
     */
    val rawContent: String? = null,
    /** The person spoke over it (`interrupted`). */
    val spokenOver: SpokenOver? = null,
    val nodeType: NodeType = NodeType.USER,
    val createdAt: Instant? = null,
    val updatedAt: Instant? = null,
    val permalink: String? = null,
    val user: NodeAuthor? = null,
    val privacyLevel: PrivacyLevel = PrivacyLevel.PRIVATE,
    /** Who reads a shared entry or a reply in its thread (Circles); null: the server names nobody. */
    val audience: NodeAudience? = null,
    val aiUsage: AIUsage = AIUsage.OFF,
    /** Fetched through the X API: the AI usage selector offers no Train (#689). */
    val trainRefused: Boolean = false,
    val pinnedAt: Instant? = null,
    val llmModel: String? = null,
    /**
     * A message Loore prepared (a first reflection's first message, made
     * ahead): labelled "Loore", not by its stored model, which no one changes
     * (`by_loore`).
     */
    val byLoore: Boolean = false,
    val origin: String? = null,
    val llmTaskStatus: TaskStatus? = null,
    val llmTaskError: String? = null,
    val hasOriginalAudio: Boolean = false,
    val hasTTS: Boolean = false,
    val streamingContent: String? = null,
    val toolCallsMeta: List<ToolCallMeta>? = null,
    val feedPicksCount: Int? = null,
    val systemPrompt: SystemPromptFields = SystemPromptFields(),
    val readReply: Boolean = false,
    val readWindow: JsonObject? = null,
    val gleanSource: String? = null,
    val newsWindow: JsonObject? = null,
    val worldRisksWindow: JsonObject? = null,
    val childCount: Int = 0,
    val ancestors: List<AncestorNode> = emptyList(),
    val children: List<TreeNode> = emptyList(),
    val parentUserId: Int? = null,
    val inReadThread: Boolean = false,
    val readReplyAbove: Boolean = false,
    /** The AI usage a reply under this node starts with (else [aiUsage]). */
    val replyAIUsage: AIUsage? = null,
    /** The thread was started from the Glean card. */
    val gleanThread: Boolean = false,
    /** `pending_approvals`, read by the tool approvals model. */
    val pendingApprovals: List<JsonObject> = emptyList(),
    /** How close the next AI reply here is to the thread's limit (owner only, #648). */
    val threadLength: ThreadLength? = null,
    val threadLengthMessage: String? = null,
) {
    val isLLM: Boolean get() = nodeType == NodeType.LLM

    /** What an edit form opens on. */
    val editText: String get() = rawContent ?: content
    val authorUsername: String get() = user?.username ?: ""

    override fun toString(): String = "NodeDetail($id, ${children.size} children)"

    companion object {
        /** [children] already built (by [NodeTreeDecoding]), or read from [o]'s own `children`. */
        fun from(o: JsonObject, children: List<TreeNode>? = null) = NodeDetail(
            id = o.requireInt("id"),
            content = o.string("content", ""),
            rawContent = o.string("raw_content"),
            spokenOver = SpokenOver.from(o.obj("interrupted")),
            nodeType = o.string("node_type")?.let(::NodeType) ?: NodeType.USER,
            createdAt = o.instant("created_at"),
            updatedAt = o.instant("updated_at"),
            permalink = o.string("permalink"),
            user = o.obj("user")?.let { u -> u.int("id")?.let { NodeAuthor(it, u.string("username", "")) } },
            privacyLevel = o.string("privacy_level")?.let(::PrivacyLevel) ?: PrivacyLevel.PRIVATE,
            audience = o.obj("audience")?.let(NodeAudience::from),
            aiUsage = o.string("ai_usage")?.let(::AIUsage) ?: AIUsage.OFF,
            trainRefused = o.bool("train_refused", false),
            pinnedAt = o.instant("pinned_at"),
            llmModel = o.string("llm_model"),
            byLoore = o.bool("by_loore", false),
            origin = o.string("origin"),
            llmTaskStatus = o.string("llm_task_status")?.let(::TaskStatus),
            llmTaskError = o.string("llm_task_error"),
            hasOriginalAudio = o.bool("has_original_audio", false),
            hasTTS = o.bool("has_tts", false),
            streamingContent = o.string("streaming_content"),
            toolCallsMeta = if (o["tool_calls_meta"] is JsonArray) o.list("tool_calls_meta", ToolCallMeta::from) else null,
            feedPicksCount = o.int("feed_picks_count"),
            systemPrompt = SystemPromptFields.from(o),
            readReply = o.bool("read_reply", false),
            readWindow = o.obj("read_window"),
            gleanSource = o.string("glean_source"),
            newsWindow = o.obj("news_window"),
            worldRisksWindow = o.obj("world_risks_window"),
            childCount = o.int("child_count", 0),
            ancestors = o.list("ancestors", AncestorNode::from),
            children = children ?: TreeNode.buildForest(o["children"] as? JsonArray),
            parentUserId = o.int("parent_user_id"),
            inReadThread = o.bool("in_read_thread", false),
            readReplyAbove = o.bool("read_reply_above", false),
            replyAIUsage = o.string("reply_ai_usage")?.let(::AIUsage),
            gleanThread = o.bool("glean_thread", false),
            pendingApprovals = (o["pending_approvals"] as? JsonArray)?.mapNotNull { it as? JsonObject } ?: emptyList(),
            threadLength = ThreadLength.from(o.string("thread_length")),
            threadLengthMessage = ThreadLength.message(o.string("thread_length_message")),
        )

        /** Parses the answer at any depth of replies ([NodeTreeDecoding]). */
        fun parse(text: String): NodeDetail = NodeTreeDecoding.decodeNodeDetail(text)
    }
}

/**
 * The reply tree as rows (port of `ChildRow.flatten`): depth first, a
 * separator between siblings, and for each row whether each level above it is
 * indented (a level is indented only when it has more than one sibling).
 * Built without recursion.
 */
class ChildRow(
    val key: String,
    /** The node, or null for a separator. */
    val node: TreeNode?,
    val guides: List<Boolean>,
    /** The privacy of the node this row's node answers. */
    val parentPrivacy: PrivacyLevel?,
) {
    val isSeparator: Boolean get() = node == null

    companion object {
        fun flatten(nodes: List<TreeNode>, parentPrivacy: PrivacyLevel? = null): List<ChildRow> {
            val rows = mutableListOf<ChildRow>()
            class Level(val nodes: List<TreeNode>, val guides: List<Boolean>, val parentPrivacy: PrivacyLevel?) {
                var next = 0
            }
            val stack = ArrayDeque<Level>()
            stack.addLast(Level(nodes, emptyList(), parentPrivacy))
            while (stack.isNotEmpty()) {
                val level = stack.last()
                if (level.next >= level.nodes.size) {
                    stack.removeLast()
                    continue
                }
                val i = level.next
                val child = level.nodes[i]
                val own = level.guides + (level.nodes.size > 1)
                if (i > 0) {
                    val previous = level.nodes[i - 1]
                    rows += ChildRow("s${previous.id}", null, own, level.parentPrivacy)
                }
                rows += ChildRow("n${child.id}", child, own, level.parentPrivacy)
                level.next += 1
                if (child.children.isNotEmpty()) stack.addLast(Level(child.children, own, child.privacyLevel))
            }
            return rows
        }

        /** Indent per nested sibling level: margin 14, rule 2, padding 8 (the web's 20 + 2 + 10). */
        const val MARGIN = 14
        const val RULE = 2
        const val PADDING = 8

        fun indent(row: ChildRow): Int = row.guides.withIndex().sumOf { (index, indented) ->
            when {
                !indented -> 0
                row.isSeparator && index == row.guides.size - 1 -> MARGIN
                else -> MARGIN + RULE + PADDING
            }
        }
    }
}
