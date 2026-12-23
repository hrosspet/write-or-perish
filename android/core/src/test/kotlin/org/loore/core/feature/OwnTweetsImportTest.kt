package org.loore.core.feature

import kotlinx.coroutines.launch
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.loore.core.Seen
import org.loore.core.StubbedAppTest
import org.loore.core.json.LooreJson
import org.loore.core.model.AIUsage
import org.loore.core.model.CurrentUser
import java.io.File

/**
 * Your own tweets from the Community Archive (A.184; web and iPhone in PR 890):
 * the Import card's fetch, poll and confirm, the confirm dialog's lines, and
 * the Community Archive card's question for the person's own handle. The
 * stub answers and refuses as the routes on `feat/own-tweets-from-community-archive`
 * do (`analyze_own_community_archive`, `confirm_own_community_archive`, the
 * import status, `/external/community-archive/fetch`).
 */
class OwnTweetsImportTest : StubbedAppTest() {
    @get:Rule
    val tmp = TemporaryFolder()

    private val workRoot: File get() = File(tmp.root, ImportFiles.DIR)

    private fun model() = ImportModel(app, scope, workRoot).apply { pollIntervalMillis = 20 }

    private fun signedIn(own: String?, ai: AIUsage = AIUsage.CHAT) =
        app.useForTesting(USER.copy(ownTweetsHandle = own, defaultAIUsage = ai))

    private val result = """{"import_token":"tok-1","source":"community_archive","handle":"ada","total_tweets":120,""" +
        """"original_count":80,"reply_count":40,"skipped_retweets":5,"total_tokens":3000,"original_tokens":2000,""" +
        """"total_size":9000,"new_count":100,"held_count":20,"in_loore_count":20,""" +
        """"prefill_count":0,"withheld_count":0,"stopped":"end","capped":false,"max_tweets":10000}"""

    /** The routes as the server answers them. [statuses] are the fetch's status answers in order (the last repeats). */
    private fun stub(
        analyze: () -> Pair<Int, String> = { 202 to """{"task_id":"t-fetch","status":"queued","handle":"ada"}""" },
        statuses: List<Pair<Int, String>> = listOf(
            200 to """{"status":"running","done":40,"total":null,"result":null,"error":null}""",
            200 to """{"status":"completed","done":120,"total":120,"result":$result,"error":null}""",
        ),
        confirm: (Seen) -> Pair<Int, String> = { r ->
            if (r.json?.get("import_token")?.jsonPrimitive?.content != "tok-1") {
                400 to """{"error":"These tweets are no longer waiting to be imported. Please fetch them again."}"""
            } else {
                202 to """{"task_id":"t-import","status":"queued","total":80}"""
            }
        },
    ) {
        var polls = 0
        backend.stub { r ->
            when (r.call) {
                "POST /api/import/community-archive/analyze" -> analyze().let { (status, body) -> json(status, body) }
                "GET /api/import/status/t-fetch" -> statuses[minOf(polls++, statuses.size - 1)].let { (status, body) -> json(status, body) }
                "POST /api/import/community-archive/confirm" -> confirm(r).let { (status, body) -> json(status, body) }
                "GET /api/import/status/t-import" ->
                    json(200, """{"status":"completed","done":80,"total":80,"result":{"created":78,"skipped":2,"restored":0,"updated":0},"error":null}""")
                else -> json(404, """{"error":"not found"}""")
            }
        }
    }

    // The user and the offer

    @Test
    fun theDashboardSaysWhichXAccountIsTheirs() {
        val base = """{"id":5,"username":"seowriter","approved":true,"terms_up_to_date":true"""
        assertEquals("ada", CurrentUser.from(LooreJson.parseObject("$base,\"own_tweets_handle\":\"ada\"}")).ownTweetsHandle)
        assertNull(CurrentUser.from(LooreJson.parseObject("$base,\"own_tweets_handle\":null}")).ownTweetsHandle)
        assertNull(CurrentUser.from(LooreJson.parseObject("$base,\"own_tweets_handle\":\"\"}")).ownTweetsHandle)
        assertNull(CurrentUser.from(LooreJson.parseObject("$base}")).ownTweetsHandle)
    }

    @Test
    fun theCardForAKnownXAccountElseTheLineToConnectX() {
        assertEquals(OwnTweets.Offer.Card("ada"), OwnTweets.offer("ada", signedIn = true))
        assertEquals(OwnTweets.Offer.Hint, OwnTweets.offer(null, signedIn = true))
        assertEquals(OwnTweets.Offer.Nothing, OwnTweets.offer("ada", signedIn = false))
        assertEquals(
            "Loore can bring in your tweets as entries once it knows your X account: connect X on your Account page.",
            OwnTweets.HINT_LEAD + OwnTweets.HINT_LINK + OwnTweets.HINT_TAIL,
        )
        // The web's words, verbatim, now that the Community Archive card is on References (#870).
        assertEquals(
            "Bring in your own tweets as entries. Loore treats them as your writing: they shape your profile and intentions, " +
                "and the AI reads them like anything else you wrote. If you only want to search and quote them, save them as " +
                "references on the References page instead.",
            OwnTweets.EXPLAINED_LEAD + OwnTweets.EXPLAINED_LINK + OwnTweets.EXPLAINED_TAIL,
        )
        assertEquals(
            "Save someone's tweets from the open Community Archive, which holds the tweets of every account that donated its " +
                "archive. They are saved as references. To bring in your own tweets as your writing, use the Import page.",
            OwnTweets.CA_HELP_LEAD + OwnTweets.CA_HELP_LINK + OwnTweets.CA_HELP_TAIL,
        )
        assertEquals("Loore saves them on this page.", OwnTweets.SAVE_AS_REFERENCES_SUB)
        assertEquals("Opens the Import page, where you confirm the import.", OwnTweets.IMPORT_AS_ENTRIES_SUB)
        assertEquals(
            "Loore reads the tweets of @ada, your X account, from the open Community Archive. The archive has only what was " +
                "uploaded to it, so it may miss your newest tweets. Import Tweets below, with the archive file X lets you " +
                "download, brings in everything up to the day you downloaded it.",
            OwnTweets.source("ada"),
        )
    }

    @Test
    fun handlesCompareWithoutTheAtAndCase() {
        assertTrue(OwnTweets.sameHandle(" @Ada ", "ada"))
        assertTrue(OwnTweets.sameHandle("ADA", "@ada"))
        assertFalse(OwnTweets.sameHandle("@@ada", "ada"))
        assertFalse(OwnTweets.sameHandle("ada", null))
        assertFalse(OwnTweets.sameHandle("", ""))
        assertFalse(OwnTweets.sameHandle("adam", "ada"))
    }

    // The fetch

    @Test
    fun theFetchSendsNoBodyPollsAndOpensTheTweetsDialog() = test {
        signedIn("ada", AIUsage.TRAIN)
        stub()
        val model = model()
        model.setIncludeReplies(true)
        model.fetchOwnTweets()
        val sent = backend.seen.single { it.call == "POST /api/import/community-archive/analyze" }
        assertTrue("nothing names a handle", sent.body.isEmpty() || sent.json?.isEmpty() == true)
        val s = model.state.value
        assertFalse(s.fetchingOwnTweets)
        assertNull(s.ownTweetsMessage)
        val analysis = s.analysis!!
        assertEquals(ImportKind.COMMUNITY_ARCHIVE, analysis.kind)
        assertEquals("Confirm Twitter Import", analysis.kind.confirmTitle)
        assertEquals("tok-1", analysis.importToken)
        assertEquals("separate_nodes", s.importType)
        assertTrue("replies are always imported (Peter, 2026-12-18)", model.repliesIncluded(analysis.kind))
        assertEquals("the account's AI usage", AIUsage.TRAIN, s.aiUsage)
    }

    @Test
    fun theTweetsReadSoFarShowWhileItRuns() = test {
        signedIn("ada")
        stub(statuses = listOf(200 to """{"status":"running","done":1234,"total":null,"result":null,"error":null}"""))
        val model = model().apply { stallLimitMillis = 60_000 }
        val job = launch { model.fetchOwnTweets() }
        assertTrue(eventually { model.state.value.ownTweetsRead == 1234 })
        assertTrue(model.state.value.fetchingOwnTweets)
        // No file picker opens meanwhile.
        assertFalse(model.state.value.fileImportersEnabled)
        assertFalse(model.openPicker(ImportKind.TWITTER))
        assertNull(model.picking)
        job.cancel()
    }

    @Test
    fun aFailedFetchShowsTheServersSentence() = test {
        signedIn("ada")
        val sentence = "The Community Archive has no tweets of @ada. It holds only the tweets people have uploaded to it. " +
            "To bring in your tweets, use Import Tweets with the archive file X lets you download."
        stub(statuses = listOf(200 to """{"status":"failed","done":0,"total":null,"result":null,"error":"$sentence"}"""))
        val model = model()
        model.fetchOwnTweets()
        assertEquals(sentence, model.state.value.ownTweetsMessage)
        assertNull(model.state.value.analysis)
        assertTrue(model.state.value.fileImportersEnabled)
    }

    @Test
    fun theStartsRefusalsShowTheServersSentence() = test {
        signedIn("ada")
        val refusals = listOf(
            (400 to """{"error":"Loore doesn't know your X account. Sign in with X, or connect X on your Account page, and try again.","code":"no_x_account"}""") to
                "Loore doesn't know your X account. Sign in with X, or connect X on your Account page, and try again.",
            (429 to """{"error":"You fetched from the Community Archive many times today. Please try again tomorrow.","code":"too_many_fetches"}""") to
                "You fetched from the Community Archive many times today. Please try again tomorrow.",
            (500 to """{"error":"Could not start the fetch. Please try again."}""") to "Could not start the fetch. Please try again.",
            (502 to "") to "Could not fetch your tweets. Please try again.",
        )
        for ((answer, message) in refusals) {
            stub(analyze = { answer })
            val model = model()
            model.fetchOwnTweets()
            assertEquals(message, model.state.value.ownTweetsMessage)
            assertFalse(calls.contains("GET /api/import/status/t-fetch"))
        }
    }

    /** A second press while one runs answers with that fetch's id: it is followed. */
    @Test
    fun aFetchAlreadyRunningIsFollowed() = test {
        signedIn("ada")
        stub(analyze = { 202 to """{"task_id":"t-fetch","status":"running","handle":"ada","already_running":true}""" })
        val model = model()
        model.fetchOwnTweets()
        assertEquals(ImportKind.COMMUNITY_ARCHIVE, model.state.value.analysis?.kind)
    }

    @Test
    fun fiveFailedPollsInARowLoseTrack() = test {
        signedIn("ada")
        stub(statuses = listOf(503 to """{"error":"busy"}"""))
        val model = model()
        model.fetchOwnTweets()
        assertEquals("Lost track of the fetch. Please try again.", model.state.value.ownTweetsMessage)
        assertEquals(5, calls.count { it == "GET /api/import/status/t-fetch" })
    }

    @Test
    fun noChangeForTheStallLimitLosesTrack() = test {
        signedIn("ada")
        stub(statuses = listOf(200 to """{"status":"running","done":3,"total":null,"result":null,"error":null}"""))
        val model = model().apply { stallLimitMillis = 100 }
        model.fetchOwnTweets()
        assertEquals("Lost track of the fetch. Please try again.", model.state.value.ownTweetsMessage)
    }

    // The confirm

    @Test
    fun theConfirmSendsTheXArchivesBodyToItsOwnRouteRepliesIncluded() = test {
        signedIn("ada", AIUsage.CHAT)
        stub()
        val model = model()
        model.fetchOwnTweets()
        // The archive file's checkbox left off: one's own tweets still bring their replies in.
        model.setIncludeReplies(false)
        model.setAIUsage(AIUsage.OFF)
        model.confirm()
        val body = body("POST /api/import/community-archive/confirm")!!
        assertEquals("tok-1", body["import_token"]?.jsonPrimitive?.content)
        assertEquals("separate_nodes", body["import_type"]?.jsonPrimitive?.content)
        assertEquals(true, body["include_replies"]?.jsonPrimitive?.boolean)
        assertEquals("private", body["privacy_level"]?.jsonPrimitive?.content)
        assertEquals("none", body["ai_usage"]?.jsonPrimitive?.content)
        assertFalse(calls.contains("POST /api/import/twitter/confirm"))
        assertEquals(78, model.state.value.result?.created)
    }

    @Test
    fun anExpiredStashSaysFetchAgain() = test {
        signedIn("ada")
        stub(confirm = { 400 to """{"error":"These tweets are no longer waiting to be imported. Please fetch them again."}""" })
        val model = model()
        model.fetchOwnTweets()
        model.confirm()
        assertEquals("These tweets are no longer waiting to be imported. Please fetch them again.", model.state.value.error)
    }

    @Test
    fun deletedTweetsAskThenRetryWithTheChoice() = test {
        signedIn("ada")
        var attempt = 0
        stub(confirm = { r ->
            attempt += 1
            if (r.json?.containsKey("on_deleted") != true) {
                409 to """{"error":"deleted_content_matches","deleted_matches":3}"""
            } else {
                202 to """{"task_id":"t-import","status":"queued","total":80}"""
            }
        })
        val model = model()
        model.fetchOwnTweets()
        model.confirm()
        assertEquals(3, model.state.value.deletedMatches)
        model.resolveDeleted("restore")
        assertEquals("restore", body("POST /api/import/community-archive/confirm")?.get("on_deleted")?.jsonPrimitive?.content)
        assertEquals(2, attempt)
        assertEquals(78, model.state.value.result?.created)
    }

    // The dialog's lines

    /** The fetch's result with [extra]'s fields in place of its own. */
    private fun analysis(extra: String) = ImportAnalysis(
        ImportKind.COMMUNITY_ARCHIVE,
        kotlinx.serialization.json.JsonObject(LooreJson.parseObject(result) + LooreJson.parseObject("{$extra}")),
    )

    @Test
    fun theReadLineSaysHowTheReadEnded() {
        assertEquals(
            "Found 120 tweets of @ada in the Community Archive (80 original, 40 replies)",
            analysis("\"x\":0").readLine,
        )
        assertEquals(
            "Read the 120 newest tweets of @ada in the Community Archive (80 original, 40 replies). " +
                "Older tweets are already in Loore, so the read stopped there.",
            analysis("\"stopped\":\"known_page\"").readLine,
        )
        assertEquals(
            "Read the 120 newest tweets of @ada in the Community Archive (80 original, 40 replies).",
            analysis("\"stopped\":\"cap\"").readLine,
        )
    }

    /** The web's and the iPhone's words (the second review of #890). */
    @Test
    fun theNewAndInLooreLinesCountOriginalsAndReplies() {
        val a = analysis("\"x\":0")
        assertEquals("100 of them would be imported now. 20 are already in Loore.", a.newLine)
        assertEquals("20 tweets already in Loore become part of this import and take the AI usage chosen here.", a.inLooreLine)
        val one = analysis("\"new_count\":1,\"held_count\":1,\"in_loore_count\":1")
        assertEquals("1 of them would be imported now. 1 is already in Loore.", one.newLine)
        assertEquals("1 tweet already in Loore becomes part of this import and takes the AI usage chosen here.", one.inLooreLine)
        val none = analysis("\"new_count\":0,\"held_count\":0,\"in_loore_count\":0")
        assertEquals("None of them would be imported now.", none.newLine)
        assertNull(none.inLooreLine)
        assertEquals(
            "1,234 of them would be imported now.",
            analysis("\"new_count\":1234,\"held_count\":0").newLine,
        )
        assertEquals(
            "None of them would be imported now. 200 are already in Loore.",
            analysis("\"new_count\":0,\"held_count\":200").newLine,
        )
    }

    @Test
    fun theArchiveFileKeepsItsIncludeReplies() = test {
        signedIn("ada")
        val model = model()
        assertFalse(model.repliesIncluded(ImportKind.TWITTER))
        model.setIncludeReplies(true)
        assertTrue(model.repliesIncluded(ImportKind.TWITTER))
        model.setIncludeReplies(false)
        assertTrue(model.repliesIncluded(ImportKind.COMMUNITY_ARCHIVE))
    }

    @Test
    fun theWithheldAndCapLines() {
        assertNull(analysis("\"x\":0").withheldLine)
        assertEquals(
            "You said no to “Start from your tweets”, so the AI has not read the tweet Loore prepared for you. " +
                "After this import it reads it, unless AI usage is None.",
            analysis("\"withheld_count\":1").withheldLine,
        )
        assertEquals(
            "You said no to “Start from your tweets”, so the AI has not read the 7 tweets Loore prepared for you. " +
                "After this import it reads them, unless AI usage is None.",
            analysis("\"withheld_count\":7").withheldLine,
        )
        // The cap line names retweets only when some were skipped (the fixture skipped 5).
        val capped = analysis("\"capped\":true,\"stopped\":\"cap\"")
        assertTrue(capped.capped)
        assertEquals(
            "Loore reads up to your newest 10,000 tweets from the archive at once, and this read reached that limit. " +
                "Retweets count toward it but are not imported. For older ones, use Import Tweets with your X archive file.",
            capped.capLine,
        )
        assertEquals(
            "Loore reads up to your newest 10,000 tweets from the archive at once, and this read reached that limit. " +
                "For older ones, use Import Tweets with your X archive file.",
            analysis("\"capped\":true,\"stopped\":\"cap\",\"skipped_retweets\":0").capLine,
        )
    }

    // The Community Archive card on References' "Add from other sources"

    private fun references() = ImportReferencesModel(app, scope, workRoot).apply { archivePollMillis = 20 }

    private fun stubArchive() = backend.stub { r ->
        when (r.call) {
            "POST /api/external/community-archive/fetch" -> json(202, """{"status":"queued"}""")
            else -> json(200, """{"items":[],"total":0,"has_more":false,"counts":{}}""")
        }
    }

    @Test
    fun theirOwnHandleAsksFirstAndSavesNothing() = test {
        signedIn("Ada")
        stubArchive()
        val model = references()
        model.setCAUsername(" @ada ")
        model.fetchCommunityArchive()
        assertEquals("Ada", model.state.value.ownTweetsChoice)
        assertFalse(calls.contains("POST /api/external/community-archive/fetch"))

        model.chooseOwnTweets(null)
        assertNull(model.state.value.ownTweetsChoice)
        model.fetchCommunityArchive()
        model.chooseOwnTweets(false)
        assertFalse("entries: nothing saved here", calls.contains("POST /api/external/community-archive/fetch"))

        model.fetchCommunityArchive()
        model.chooseOwnTweets(true)
        assertTrue(eventually { calls.contains("POST /api/external/community-archive/fetch") })
        assertEquals("@ada", body("POST /api/external/community-archive/fetch")?.get("username")?.jsonPrimitive?.content)
    }

    @Test
    fun anyOtherHandleIsSavedAtOnce() = test {
        signedIn("ada")
        stubArchive()
        val model = references()
        model.setCAUsername("grace")
        model.fetchCommunityArchive()
        assertNull(model.state.value.ownTweetsChoice)
        assertTrue(eventually { calls.contains("POST /api/external/community-archive/fetch") })

        signedIn(null)
        val other = references()
        other.setCAUsername("ada")
        other.fetchCommunityArchive()
        assertNull("no X account known: no question", other.state.value.ownTweetsChoice)
    }
}
