import Foundation

/// Canonical request paths (map B §0 "Trailing slashes").
///
/// Routes Flask registers as `"/"` under a prefix are canonical WITH the slash;
/// the slashless form costs a 308 round trip. `/api/updates` and `/api/share`
/// are the reverse: registered as `""`, a trailing slash is a 404.
/// Add new endpoints here so the slash rule lives in one place.
enum APIPath {
    // MARK: Auth (non-/api: never follow redirects)
    static let magicLinkSend = "/auth/magic-link/send"
    static let magicLinkVerify = "/auth/magic-link/verify"
    static let logout = "/auth/logout"
    /// Every sign-in of the account ends, this phone's too (A.153): a JSON POST.
    static let signOutEverywhere = "/auth/sign-out-everywhere"
    static let xLogin = "/auth/login"
    static let xConnect = "/auth/x/connect"
    /// A sign-in held because the invite it came with names someone else (#439).
    static let inviteChoiceContinue = "/auth/invite-choice/continue"
    static let inviteChoiceCancel = "/auth/invite-choice/cancel"

    // MARK: Account
    static let dashboard = "/api/dashboard/"
    static let user = "/api/dashboard/user"
    static let startingPoint = "/api/dashboard/starting-point"
    /// Home showed "Your Loore is new and empty." (A.202): not again.
    static let emptyNotice = "/api/dashboard/empty-notice"
    static let preparedNotice = "/api/dashboard/prepared-notice"
    static let timezone = "/api/dashboard/timezone"
    static let email = "/api/dashboard/email"
    static let emailConfirm = "/api/dashboard/email/confirm"
    static let emailPending = "/api/dashboard/email/pending"
    static let disconnectX = "/api/dashboard/x"
    /// The voices Loore can read in and the account's own; 404 while the server has no choice of voices.
    static let voices = "/api/voices"
    static let termsAccept = "/api/terms/accept"
    /// First letters (#849): the dialog's Start of the free period.
    static let freePeriodStart = "/api/free-period/start"
    /// An uninvited person's first question (`{mode}`): the thread made with
    /// it as Loore's first message, no model call, or opened again.
    static let freePeriodReflection = "/api/free-period/reflection"
    /// The period and the first reflection (its letter's path, its limit).
    static let freePeriod = "/api/free-period"
    static let health = "/api/health"

    // MARK: Account deletion and restore (#269)
    static let accountDelete = "/api/account/delete"
    static let accountDeleteConfirm = "/api/account/delete/confirm"
    static let accountRestore = "/api/account/restore"
    static let accountRestoreDecline = "/api/account/restore/decline"
    /// `user.data_deletion` on its own (the web's Account page reads it again on open);
    /// DELETE with `{"confirm": "<username>"}` is "Delete all my content" (#268).
    static let accountData = "/api/account/data"
    /// "Restore my content": the waiting deletion is cancelled.
    static let accountDataRestore = "/api/account/data/restore"

    // MARK: Updates channel
    static let updates = "/api/updates"
    static func changelog(_ id: String, action: String) -> String {
        "/api/updates/changelog/\(escape(id))/\(action)"
    }
    static func notification(_ id: Int, action: String) -> String { "/api/updates/notifications/\(id)/\(action)" }
    static func poll(_ id: Int) -> String { "/api/updates/polls/\(id)" }
    static func pollDraft(_ id: Int) -> String { "/api/updates/polls/\(id)/draft" }
    static func pollResponse(_ id: Int) -> String { "/api/updates/polls/\(id)/response" }
    static func pollSend(_ id: Int) -> String { "/api/updates/polls/\(id)/send" }
    static func pollDecline(_ id: Int) -> String { "/api/updates/polls/\(id)/decline" }

    // MARK: Write tool calls waiting for the user's approval (2026-11-12)
    /// `?node=<id>`: the waiting calls in that node's thread.
    static let toolApprovals = "/api/tool-approvals"
    static func toolApprovalApprove(_ id: Int) -> String { "/api/tool-approvals/\(id)/approve" }
    static func toolApprovalReject(_ id: Int) -> String { "/api/tool-approvals/\(id)/reject" }
    /// `?node=<reply id>`: the spoken announcement while that reply's changes wait.
    static let voiceApprovalAnnouncement = "/api/voice/approval-announcement"
    /// A refused Voice turn's sentence, by the refusal's code (#651).
    static func voiceRefusalClip(_ code: String) -> String { "/api/voice/refusal/\(code).mp3" }

    // MARK: Nodes
    static let nodes = "/api/nodes/"
    static let nodeModels = "/api/nodes/models"
    static let defaultModel = "/api/nodes/default-model"
    static let nodeTitles = "/api/nodes/titles"
    static func node(_ id: Int) -> String { "/api/nodes/\(id)" }
    static func nodeLLM(_ id: Int) -> String { "/api/nodes/\(id)/llm" }
    static func llmStatus(_ id: Int) -> String { "/api/nodes/\(id)/llm-status" }
    static func deleteImpact(_ id: Int) -> String { "/api/nodes/\(id)/delete-impact" }
    static func threadName(_ id: Int) -> String { "/api/nodes/\(id)/thread-name" }
    static func resolveQuotes(_ id: Int) -> String { "/api/nodes/\(id)/resolve-quotes" }
    static func suggestedModel(_ id: Int) -> String { "/api/nodes/\(id)/suggested-model" }
    static func pin(_ id: Int) -> String { "/api/nodes/\(id)/pin" }
    static func nodeAudio(_ id: Int) -> String { "/api/nodes/\(id)/audio" }
    static func nodeAudioChunks(_ id: Int) -> String { "/api/nodes/\(id)/audio-chunks" }
    static func nodeAudioDownload(_ id: Int) -> String { "/api/nodes/\(id)/audio-download" }
    static func nodeTTS(_ id: Int) -> String { "/api/nodes/\(id)/tts" }
    static func nodeTTSStatus(_ id: Int) -> String { "/api/nodes/\(id)/tts-status" }
    static func nodeTTSChapters(_ id: Int) -> String { "/api/nodes/\(id)/tts-chapters" }
    static func transcriptionStatus(_ id: Int) -> String { "/api/nodes/\(id)/transcription-status" }
    static func feedPicks(_ id: Int) -> String { "/api/nodes/\(id)/feed-picks" }
    static func nodeAudience(_ id: Int) -> String { "/api/nodes/\(id)/audience" }
    static let uploadInit = "/api/nodes/upload/init"
    static let uploadChunk = "/api/nodes/upload/chunk"
    static let uploadFinalize = "/api/nodes/upload/finalize"
    static let uploadCleanup = "/api/nodes/upload/cleanup"

    // MARK: Saved references quoted in replies (`{quote_ext:N}`)
    static func externalItemRead(_ id: Int) -> String { "/api/external/items/\(id)/read" }
    static func externalItemFeedback(_ id: Int) -> String { "/api/external/items/\(id)/feedback" }
    /// The bookmark on a glean's pick: POST saves it to the references, DELETE takes it back out.
    static func externalItemSave(_ id: Int) -> String { "/api/external/items/\(id)/save" }

    // MARK: Proposal accepts
    static let todoApplyDraft = "/api/todo/apply-draft"
    static let githubCreateIssue = "/api/github/create-issue"
    static let feedbackSubmit = "/api/feedback/submit"
    static let shareSaveProposal = "/api/share/save-proposal"

    // MARK: Errands (ERRANDS_V1, A.240): 404 while they are off for the person
    /// "Write the note" under an offer (`{node_id}`).
    static let errands = "/api/errands"
    /// "Not now" under an offer (`{node_id}`).
    static let errandsAside = "/api/errands/aside"
    static func errand(_ id: Int) -> String { "/api/errands/\(id)" }
    /// `answers`, `send`, `stop`, `retry`, `again`, `fine`.
    static func errand(_ id: Int, _ action: String) -> String { "/api/errands/\(id)/\(action)" }

    // MARK: Read (admin feature)
    static let readStart = "/api/read/start"
    static func readFromNode(_ id: Int) -> String { "/api/read/from-node/\(id)" }
    /// Glean's sources (NEWS_GLEAN_V1): a glean of News or World risks, and what
    /// is waiting in each enabled source.
    static func readNewsFromNode(_ id: Int) -> String { "/api/read/news/from-node/\(id)" }
    static func readWorldRisksFromNode(_ id: Int) -> String { "/api/read/world-risks/from-node/\(id)" }
    static let readSources = "/api/read/sources"
    static func readRerun(_ id: Int) -> String { "/api/read/\(id)/rerun" }

    // MARK: Log and search
    static let log = "/api/log"
    static let search = "/api/search"
    static let semanticSearch = "/api/search/semantic"

    // MARK: Drafts, recording, voice, text mode
    static let drafts = "/api/drafts/"
    static let interruptedDrafts = "/api/drafts/interrupted"
    static let streamingInit = "/api/drafts/streaming/init"
    static func streamingChunk(_ sid: String) -> String { "/api/drafts/streaming/\(escape(sid))/audio-chunk" }
    static func streamingStatus(_ sid: String) -> String { "/api/drafts/streaming/\(escape(sid))/status" }
    static func streamingFinalize(_ sid: String) -> String { "/api/drafts/streaming/\(escape(sid))/finalize" }
    static func streamingTranscribeRemaining(_ sid: String) -> String {
        "/api/drafts/streaming/\(escape(sid))/transcribe-remaining"
    }
    static func streamingSaveAsNode(_ sid: String) -> String { "/api/drafts/streaming/\(escape(sid))/save-as-node" }
    static func streamingDiscard(_ sid: String) -> String { "/api/drafts/streaming/\(escape(sid))/discard" }
    static func streamingSettings(_ sid: String) -> String { "/api/drafts/streaming/\(escape(sid))/settings" }
    static func streamingRelease(_ sid: String) -> String { "/api/drafts/streaming/\(escape(sid))/release" }
    static func streamingClaim(_ sid: String) -> String { "/api/drafts/streaming/\(escape(sid))/claim" }
    static func streamingAlive(_ sid: String) -> String { "/api/drafts/streaming/\(escape(sid))/alive" }
    static let voice = "/api/voice/"
    static func voiceFromNode(_ id: Int) -> String { "/api/voice/from-node/\(id)" }
    /// Whether Voice mode may run (`?parent=<id>` for a thread); AI usage `none` closes it.
    static let voiceAvailability = "/api/voice/availability"
    static let voiceTiming = "/api/voice/timing"
    static let voiceTimingClock = "/api/voice/timing/clock"
    static let textmodeStart = "/api/textmode/start"
    static func textmodeFromNode(_ id: Int) -> String { "/api/textmode/from-node/\(id)" }

    // MARK: Workspace (M4)
    static let profile = "/api/profile/"
    static let profileVersions = "/api/profile/versions"
    static func profileVersion(_ id: Int) -> String { "/api/profile/versions/\(id)" }
    static func profileItem(_ id: Int) -> String { "/api/profile/\(id)" }
    static func profileRevert(_ id: Int) -> String { "/api/profile/revert/\(id)" }
    static let profileProgress = "/api/export/profile-progress"
    static let todo = "/api/todo/"
    static let todoVersions = "/api/todo/versions"
    static func todoVersion(_ id: Int) -> String { "/api/todo/versions/\(id)" }
    static func todoRevert(_ id: Int) -> String { "/api/todo/revert/\(id)" }
    static let artifacts = "/api/artifacts/"
    static func artifact(_ kind: String) -> String { "/api/artifacts/\(escape(kind))" }
    static func artifactViewed(_ kind: String) -> String { "/api/artifacts/\(escape(kind))/viewed" }
    static func artifactVersions(_ kind: String) -> String { "/api/artifacts/\(escape(kind))/versions" }
    static func artifactVersion(_ id: Int) -> String { "/api/artifacts/versions/\(id)" }
    static func artifactRevert(_ kind: String, _ id: Int) -> String { "/api/artifacts/\(escape(kind))/revert/\(id)" }
    static let prompts = "/api/prompts/"
    static func prompt(_ key: String) -> String { "/api/prompts/\(escape(key))" }
    static func promptVersions(_ key: String) -> String { "/api/prompts/\(escape(key))/versions" }
    static func promptVersion(_ key: String, _ id: Int) -> String { "/api/prompts/\(escape(key))/versions/\(id)" }
    static func promptDefault(_ key: String) -> String { "/api/prompts/\(escape(key))/default" }
    static func promptRevert(_ key: String, _ id: Int) -> String { "/api/prompts/\(escape(key))/revert/\(id)" }
    static func promptRevertToDefault(_ key: String) -> String { "/api/prompts/\(escape(key))/revert-to-default" }
    static func promptAcknowledgeDefault(_ key: String) -> String { "/api/prompts/\(escape(key))/acknowledge-default" }
    static let share = "/api/share"
    static func shareItem(_ id: Int) -> String { "/api/share/\(id)" }
    static func sharePublish(_ id: Int) -> String { "/api/share/\(id)/publish" }
    static func shareRevoke(_ id: Int) -> String { "/api/share/\(id)/revoke" }
    // Circles
    static let circles = "/api/circles"
    static func circle(_ id: Int) -> String { "/api/circles/\(id)" }
    static func circleMembers(_ id: Int) -> String { "/api/circles/\(id)/members" }
    static func circleMemberPreview(_ id: Int) -> String { "/api/circles/\(id)/members/preview" }
    static let circlesAudiencePreview = "/api/circles/audience-preview"
    static let circlesSharedWithMe = "/api/circles/shared-with-me"
    /// POST hides a person's entries, DELETE shows them again: both name the
    /// person in the body (`{"username"}`), as removing a member does on
    /// `circleMembers`. A name never goes into an address: the address is what
    /// the server keeps as the account's last-seen place and what error
    /// reports carry.
    static let circlesMutes = "/api/circles/mutes"
    /// A reader leaves (Peter, 2026-11-23): `{"entry_id"}` from a shared entry,
    /// `{"username"}` for a person they hid; the name in the body, as above.
    /// The preview says what leaving would close and changes nothing.
    static let circlesLeavePreview = "/api/circles/leave/preview"
    static let circlesLeave = "/api/circles/leave"
    /// Whether somebody wrote in a thread of two since the user opened it.
    static let circlesLineOnHome = "/api/circles/line-on-home"
    /// `{"on"}`: whether Home says so for this thread.
    static func circlesTells(_ entryId: Int) -> String { "/api/circles/threads/\(entryId)/tells" }
    /// `{"nodes": [ids]}`: the entries of a thread of two its page has on the screen.
    static func circlesShown(_ entryId: Int) -> String { "/api/circles/threads/\(entryId)/shown" }
    static let commonsFeed = "/api/commons/feed"
    static func commonsPermalink(username: String, slug: String) -> String {
        "/api/commons/permalink/\(escape(username))/\(escape(slug))"
    }
    static let exportThreads = "/api/export/threads"

    // MARK: References and external sources (M4)
    static let externalItems = "/api/external/items"
    static func externalItem(_ id: Int) -> String { "/api/external/items/\(id)" }
    /// Save a link: the server opens the page and keeps it as a reference.
    static let saveLink = "/api/external/save-link"
    static func feedPicksRead(_ id: Int) -> String { "/api/nodes/\(id)/feed-picks/read" }
    /// A gleaning pick's verdicts, on the intro and the tweet (#502).
    static func feedPickVerdict(_ nodeId: Int, item itemId: Int) -> String {
        "/api/nodes/\(nodeId)/feed-picks/\(itemId)/verdict"
    }
    static let twitterStatus = "/api/external/twitter/status"
    static let twitterSync = "/api/external/twitter/sync"
    static let twitterConnect = "/api/external/twitter/connect"
    static let communityArchiveFetch = "/api/external/community-archive/fetch"
    static let bookmarksImport = "/api/external/bookmarks/import"
    static let apiTokens = "/api/external/tokens"
    static func apiToken(_ id: Int) -> String { "/api/external/tokens/\(id)" }
    /// The share sheet's token (A.171): POST while signed in, DELETE {token} at Logout.
    static let shareToken = "/api/external/share-token"

    // MARK: Import (M4)
    static let importMarkdownAnalyze = "/api/import/analyze"
    static let importMarkdownConfirm = "/api/import/confirm"
    static let importClaudeAnalyze = "/api/import/claude/analyze"
    static let importClaudeConfirm = "/api/import/claude/confirm"
    static let importChatGPTAnalyze = "/api/import/chatgpt/analyze"
    static let importChatGPTConfirm = "/api/import/chatgpt/confirm"
    static let importTwitterAnalyze = "/api/import/twitter/analyze"
    static let importTwitterConfirm = "/api/import/twitter/confirm"
    /// Your own tweets from the Community Archive (A.184): the fetch takes no
    /// body (the server reads the account's X account); its result comes from
    /// `importStatus`, and the confirm takes the X archive confirm's body.
    static let importCommunityArchiveAnalyze = "/api/import/community-archive/analyze"
    static let importCommunityArchiveConfirm = "/api/import/community-archive/confirm"
    static func importStatus(_ taskId: String) -> String { "/api/import/status/\(escape(taskId))" }
    /// The yes to an import's rebuild question (#625).
    static let importProfileRebuild = "/api/import/profile-rebuild"

    // MARK: Server-sent events
    static func sseLLMStream(_ nodeId: Int) -> String { "/api/sse/nodes/\(nodeId)/llm-stream" }
    static func sseNodeTTS(_ nodeId: Int) -> String { "/api/sse/nodes/\(nodeId)/tts-stream" }
    static func sseProfileTTS(_ profileId: Int) -> String { "/api/sse/profiles/\(profileId)/tts-stream" }
    static func sseItemTTS(_ itemId: Int) -> String { "/api/sse/items/\(itemId)/tts-stream" }
    static func sseDraftTranscription(_ sid: String) -> String {
        "/api/sse/drafts/\(escape(sid))/transcription-stream"
    }

    /// Blueprint roots registered as `"/"`: canonical with a trailing slash.
    static let slashRoots: Set<String> = [
        "/api/dashboard", "/api/nodes", "/api/drafts", "/api/todo", "/api/artifacts",
        "/api/profile", "/api/prompts", "/api/voice",
    ]

    /// Registered as `""`: a trailing slash is a 404.
    static let noSlashRoots: Set<String> = ["/api/updates", "/api/share", "/api/circles", "/api/tool-approvals", "/api/errands"]

    /// Returns the canonical form of `path` (query string untouched).
    static func canonical(_ path: String) -> String {
        let parts = path.split(separator: "?", maxSplits: 1, omittingEmptySubsequences: false)
        var bare = String(parts[0])
        let query = parts.count > 1 ? "?" + parts[1] : ""
        if slashRoots.contains(bare) {
            bare += "/"
        } else if bare.hasSuffix("/"), noSlashRoots.contains(String(bare.dropLast())) {
            bare.removeLast()
        }
        return bare + query
    }

    private static func escape(_ segment: String) -> String {
        segment.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed.subtracting(CharacterSet(charactersIn: "/")))
            ?? segment
    }
}
