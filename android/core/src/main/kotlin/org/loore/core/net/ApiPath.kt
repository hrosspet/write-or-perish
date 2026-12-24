package org.loore.core.net

import java.net.URLEncoder
import java.nio.charset.StandardCharsets

/**
 * Canonical request paths (port of `APIPaths.swift`). Routes Flask registers
 * as `"/"` under a prefix are canonical with the trailing slash (the slashless
 * form costs a 308); `/api/updates`, `/api/share` and `/api/tool-approvals`
 * are the reverse (a trailing slash is a 404). Every endpoint goes through
 * here, so the slash rule lives in one place.
 */
object ApiPath {
    // Auth (non-/api: never follow redirects)
    const val MAGIC_LINK_SEND = "/auth/magic-link/send"
    const val MAGIC_LINK_VERIFY = "/auth/magic-link/verify"
    const val LOGOUT = "/auth/logout"
    /** Every sign-in of the account ends, this phone's too (A.153): a JSON POST. */
    const val SIGN_OUT_EVERYWHERE = "/auth/sign-out-everywhere"
    const val X_LOGIN = "/auth/login"
    const val X_CONNECT = "/auth/x/connect"
    const val INVITE_CHOICE_CONTINUE = "/auth/invite-choice/continue"
    const val INVITE_CHOICE_CANCEL = "/auth/invite-choice/cancel"

    // Account
    const val DASHBOARD = "/api/dashboard/"
    /** First letters (#849): the free period and the first reflection's state; starting the period. */
    const val FREE_PERIOD = "/api/free-period"
    const val FREE_PERIOD_START = "/api/free-period/start"
    /** A person without an invitation's first question as audio: one file made once for everyone (404 while it is not there). */
    const val FREE_PERIOD_QUESTION_AUDIO = "/api/free-period/question.mp3"
    /** Answering that question (`{mode}`): the thread made with the question as Loore's first message, no model call. */
    const val FREE_PERIOD_REFLECTION = "/api/free-period/reflection"
    /** Skipping that question for good. */
    const val FREE_PERIOD_QUESTION_DISMISS = "/api/free-period/question/dismiss"
    const val USER = "/api/dashboard/user"
    const val STARTING_POINT = "/api/dashboard/starting-point"
    /** Home showed "Your Loore is new and empty." (A.202): not again. */
    const val EMPTY_NOTICE = "/api/dashboard/empty-notice"
    const val PREPARED_NOTICE = "/api/dashboard/prepared-notice"
    const val TIMEZONE = "/api/dashboard/timezone"
    const val EMAIL = "/api/dashboard/email"
    const val EMAIL_CONFIRM = "/api/dashboard/email/confirm"
    const val EMAIL_PENDING = "/api/dashboard/email/pending"
    const val DISCONNECT_X = "/api/dashboard/x"
    const val TERMS_ACCEPT = "/api/terms/accept"
    const val HEALTH = "/api/health"

    // Account deletion and restore (#269)
    const val ACCOUNT_DELETE = "/api/account/delete"
    const val ACCOUNT_DELETE_CONFIRM = "/api/account/delete/confirm"
    const val ACCOUNT_RESTORE = "/api/account/restore"
    const val ACCOUNT_RESTORE_DECLINE = "/api/account/restore/decline"
    const val ACCOUNT_DATA = "/api/account/data"
    /** "Restore my content": the waiting deletion is cancelled. */
    const val ACCOUNT_DATA_RESTORE = "/api/account/data/restore"

    // Updates channel
    const val UPDATES = "/api/updates"
    fun changelog(id: String, action: String) = "/api/updates/changelog/${escape(id)}/$action"
    fun notification(id: Int, action: String) = "/api/updates/notifications/$id/$action"
    fun poll(id: Int) = "/api/updates/polls/$id"
    fun pollDraft(id: Int) = "/api/updates/polls/$id/draft"
    fun pollResponse(id: Int) = "/api/updates/polls/$id/response"
    fun pollSend(id: Int) = "/api/updates/polls/$id/send"
    fun pollDecline(id: Int) = "/api/updates/polls/$id/decline"

    // Errands (A.240): every one answers 404 while they are off for the account
    const val ERRANDS = "/api/errands"
    const val ERRANDS_ASIDE = "/api/errands/aside"
    fun errand(id: Int) = "/api/errands/$id"
    /** retry, answers, send, stop, again, fine. */
    fun errand(id: Int, action: String) = "/api/errands/$id/$action"

    // Tool approvals and Voice clips
    const val TOOL_APPROVALS = "/api/tool-approvals"
    fun toolApprovalApprove(id: Int) = "/api/tool-approvals/$id/approve"
    fun toolApprovalReject(id: Int) = "/api/tool-approvals/$id/reject"
    const val VOICE_APPROVAL_ANNOUNCEMENT = "/api/voice/approval-announcement"
    fun voiceRefusalClip(code: String) = "/api/voice/refusal/$code.mp3"

    // Nodes
    const val NODES = "/api/nodes/"
    const val NODE_MODELS = "/api/nodes/models"
    const val DEFAULT_MODEL = "/api/nodes/default-model"
    const val NODE_TITLES = "/api/nodes/titles"
    fun node(id: Int) = "/api/nodes/$id"
    fun nodeLLM(id: Int) = "/api/nodes/$id/llm"
    fun llmStatus(id: Int) = "/api/nodes/$id/llm-status"
    fun deleteImpact(id: Int) = "/api/nodes/$id/delete-impact"
    fun threadName(id: Int) = "/api/nodes/$id/thread-name"
    fun resolveQuotes(id: Int) = "/api/nodes/$id/resolve-quotes"
    fun suggestedModel(id: Int) = "/api/nodes/$id/suggested-model"
    fun pin(id: Int) = "/api/nodes/$id/pin"
    fun nodeAudio(id: Int) = "/api/nodes/$id/audio"
    fun nodeAudioChunks(id: Int) = "/api/nodes/$id/audio-chunks"
    fun nodeAudioDownload(id: Int) = "/api/nodes/$id/audio-download"
    fun nodeTTS(id: Int) = "/api/nodes/$id/tts"
    fun nodeTTSStatus(id: Int) = "/api/nodes/$id/tts-status"
    fun nodeTTSChapters(id: Int) = "/api/nodes/$id/tts-chapters"
    fun transcriptionStatus(id: Int) = "/api/nodes/$id/transcription-status"
    fun feedPicks(id: Int) = "/api/nodes/$id/feed-picks"
    const val UPLOAD_INIT = "/api/nodes/upload/init"
    const val UPLOAD_CHUNK = "/api/nodes/upload/chunk"
    const val UPLOAD_FINALIZE = "/api/nodes/upload/finalize"
    const val UPLOAD_CLEANUP = "/api/nodes/upload/cleanup"

    // Log and search
    const val LOG = "/api/log"
    const val SEARCH = "/api/search"
    const val SEMANTIC_SEARCH = "/api/search/semantic"

    // Drafts, recording, voice, text mode
    const val DRAFTS = "/api/drafts/"
    const val INTERRUPTED_DRAFTS = "/api/drafts/interrupted"
    const val STREAMING_INIT = "/api/drafts/streaming/init"
    fun streamingChunk(sid: String) = "/api/drafts/streaming/${escape(sid)}/audio-chunk"
    fun streamingStatus(sid: String) = "/api/drafts/streaming/${escape(sid)}/status"
    fun streamingFinalize(sid: String) = "/api/drafts/streaming/${escape(sid)}/finalize"
    fun streamingDiscard(sid: String) = "/api/drafts/streaming/${escape(sid)}/discard"
    fun streamingRelease(sid: String) = "/api/drafts/streaming/${escape(sid)}/release"
    fun streamingClaim(sid: String) = "/api/drafts/streaming/${escape(sid)}/claim"
    fun streamingTranscribeRemaining(sid: String) = "/api/drafts/streaming/${escape(sid)}/transcribe-remaining"
    fun streamingSaveAsNode(sid: String) = "/api/drafts/streaming/${escape(sid)}/save-as-node"
    /** A dictation's live text (`content_update`, `chunk_error`, `all_complete`). */
    fun sseDraftTranscription(sid: String) = "/api/sse/drafts/${escape(sid)}/transcription-stream"
    const val VOICE = "/api/voice/"
    fun voiceFromNode(id: Int) = "/api/voice/from-node/$id"
    const val VOICE_AVAILABILITY = "/api/voice/availability"
    const val TEXTMODE_START = "/api/textmode/start"
    fun textmodeFromNode(id: Int) = "/api/textmode/from-node/$id"

    // Glean and references
    fun readFromNode(id: Int) = "/api/read/from-node/$id"
    fun readNewsFromNode(id: Int) = "/api/read/news/from-node/$id"
    fun readWorldRisksFromNode(id: Int) = "/api/read/world-risks/from-node/$id"
    fun feedPicksRead(id: Int) = "/api/nodes/$id/feed-picks/read"
    fun feedPickVerdict(nodeId: Int, itemId: Int) = "/api/nodes/$nodeId/feed-picks/$itemId/verdict"
    const val EXTERNAL_ITEMS = "/api/external/items"
    fun externalItem(id: Int) = "/api/external/items/$id"
    fun externalItemRead(id: Int) = "/api/external/items/$id/read"
    fun externalItemFeedback(id: Int) = "/api/external/items/$id/feedback"
    fun externalItemSave(id: Int) = "/api/external/items/$id/save"
    /** Save a link (needs the server from train/2026-12-11-clipper-free-period, #856). */
    const val SAVE_LINK = "/api/external/save-link"

    // Proposals
    const val TODO_APPLY_DRAFT = "/api/todo/apply-draft"
    const val GITHUB_CREATE_ISSUE = "/api/github/create-issue"
    const val FEEDBACK_SUBMIT = "/api/feedback/submit"
    const val SHARE_SAVE_PROPOSAL = "/api/share/save-proposal"

    // Workspace and sharing
    const val PROFILE = "/api/profile/"
    const val PROFILE_VERSIONS = "/api/profile/versions"
    fun profileVersion(id: Int) = "/api/profile/versions/$id"
    fun profileItem(id: Int) = "/api/profile/$id"
    fun profileRevert(id: Int) = "/api/profile/revert/$id"
    const val PROFILE_PROGRESS = "/api/export/profile-progress"
    const val TODO = "/api/todo/"
    const val TODO_VERSIONS = "/api/todo/versions"
    fun todoVersion(id: Int) = "/api/todo/versions/$id"
    fun todoRevert(id: Int) = "/api/todo/revert/$id"
    const val ARTIFACTS = "/api/artifacts/"
    fun artifact(kind: String) = "/api/artifacts/${escape(kind)}"
    fun artifactViewed(kind: String) = "/api/artifacts/${escape(kind)}/viewed"
    fun artifactVersions(kind: String) = "/api/artifacts/${escape(kind)}/versions"
    fun artifactVersion(id: Int) = "/api/artifacts/versions/$id"
    fun artifactRevert(kind: String, id: Int) = "/api/artifacts/${escape(kind)}/revert/$id"
    const val PROMPTS = "/api/prompts/"
    fun prompt(key: String) = "/api/prompts/${escape(key)}"
    fun promptVersions(key: String) = "/api/prompts/${escape(key)}/versions"
    fun promptVersion(key: String, id: Int) = "/api/prompts/${escape(key)}/versions/$id"
    fun promptDefault(key: String) = "/api/prompts/${escape(key)}/default"
    fun promptRevert(key: String, id: Int) = "/api/prompts/${escape(key)}/revert/$id"
    fun promptRevertToDefault(key: String) = "/api/prompts/${escape(key)}/revert-to-default"
    fun promptAcknowledgeDefault(key: String) = "/api/prompts/${escape(key)}/acknowledge-default"
    const val SHARE = "/api/share"
    fun shareItem(id: Int) = "/api/share/$id"
    fun sharePublish(id: Int) = "/api/share/$id/publish"
    fun shareRevoke(id: Int) = "/api/share/$id/revoke"
    const val COMMONS_FEED = "/api/commons/feed"
    fun commonsPermalink(username: String, slug: String) =
        "/api/commons/permalink/${escape(username)}/${escape(slug)}"
    const val EXPORT_THREADS = "/api/export/threads"
    const val READ_SOURCES = "/api/read/sources"

    // Import: archives, references from elsewhere, clipper tokens
    const val IMPORT_MARKDOWN_ANALYZE = "/api/import/analyze"
    const val IMPORT_MARKDOWN_CONFIRM = "/api/import/confirm"
    const val IMPORT_CLAUDE_ANALYZE = "/api/import/claude/analyze"
    const val IMPORT_CLAUDE_CONFIRM = "/api/import/claude/confirm"
    const val IMPORT_CHATGPT_ANALYZE = "/api/import/chatgpt/analyze"
    const val IMPORT_CHATGPT_CONFIRM = "/api/import/chatgpt/confirm"
    const val IMPORT_TWITTER_ANALYZE = "/api/import/twitter/analyze"
    const val IMPORT_TWITTER_CONFIRM = "/api/import/twitter/confirm"
    /**
     * Your own tweets from the Community Archive (A.184; the server from
     * `feat/own-tweets-from-community-archive`): the fetch takes no body (the
     * server reads the account's X account), its result comes from
     * [importStatus], and the confirm takes the X archive confirm's body.
     */
    const val IMPORT_COMMUNITY_ARCHIVE_ANALYZE = "/api/import/community-archive/analyze"
    const val IMPORT_COMMUNITY_ARCHIVE_CONFIRM = "/api/import/community-archive/confirm"
    fun importStatus(taskId: String) = "/api/import/status/${escape(taskId)}"
    const val IMPORT_PROFILE_REBUILD = "/api/import/profile-rebuild"
    const val TWITTER_STATUS = "/api/external/twitter/status"
    const val TWITTER_SYNC = "/api/external/twitter/sync"
    const val TWITTER_CONNECT = "/api/external/twitter/connect"
    const val COMMUNITY_ARCHIVE_FETCH = "/api/external/community-archive/fetch"
    const val BOOKMARKS_IMPORT = "/api/external/bookmarks/import"
    const val API_TOKENS = "/api/external/tokens"
    fun apiToken(id: Int) = "/api/external/tokens/$id"

    // Server-sent events
    fun sseLLMStream(nodeId: Int) = "/api/sse/nodes/$nodeId/llm-stream"

    /** Blueprint roots registered as `"/"`: canonical with a trailing slash. */
    val slashRoots = setOf(
        "/api/dashboard", "/api/nodes", "/api/drafts", "/api/todo", "/api/artifacts",
        "/api/profile", "/api/prompts", "/api/voice",
    )

    /** Registered as `""`: a trailing slash is a 404. */
    val noSlashRoots = setOf("/api/updates", "/api/share", "/api/tool-approvals")

    /** The canonical form of [path] (query string untouched). */
    fun canonical(path: String): String {
        val q = path.indexOf('?')
        var bare = if (q >= 0) path.substring(0, q) else path
        val query = if (q >= 0) path.substring(q) else ""
        if (bare in slashRoots) {
            bare += "/"
        } else if (bare.endsWith("/") && bare.dropLast(1) in noSlashRoots) {
            bare = bare.dropLast(1)
        }
        return bare + query
    }

    /** A path segment, percent-encoded (`/` included, as `urlPathAllowed` minus `/`). */
    fun escape(segment: String): String =
        URLEncoder.encode(segment, StandardCharsets.UTF_8)
            .replace("+", "%20")
            // Characters URLEncoder escapes that a path segment may keep.
            .replace("%7E", "~")
            .replace("%21", "!").replace("%24", "$").replace("%26", "&").replace("%27", "'")
            .replace("%28", "(").replace("%29", ")").replace("%2A", "*")
            .replace("%2B", "+").replace("%2C", ",").replace("%3B", ";").replace("%3D", "=")
            .replace("%3A", ":").replace("%40", "@")
}
