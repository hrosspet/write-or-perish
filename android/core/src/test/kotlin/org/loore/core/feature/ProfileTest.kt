package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.serialization.json.jsonPrimitive
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.json.LooreJson
import org.loore.core.model.CurrentUser

/** Ports of `ProfileGenerationWatcherTests` (the web's ProfileGenerationWatcher.test.js and the outcome rules). */
class ProfileGenerationWatcherTest {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)
    private val toasts = mutableListOf<String>()
    private var cleared = 0

    @After
    fun tearDown() = scope.cancel()

    private fun watcher(start: Boolean = true) = ProfileGenerationWatcher(scope).also { w ->
        w.showToast = { text, _ -> toasts += text }
        w.clearUserFlags = { cleared += 1 }
        w.fetch = { _, _ ->
            delay(60_000)
            throw kotlinx.coroutines.CancellationException()
        }
        if (start) w.start()
    }

    private val mergeRunning = ProfileProgress(
        running = true, source = "merge", status = "progress", progress = 95.0, message = "Integrating profile versions",
        mergeId = 7, latestProfileId = 1,
    )

    @Test
    fun aLateMergeIsFollowedAndItsVersionSaysUpdated() {
        val w = watcher(start = false)
        val user = CurrentUser.from(LooreJson.parseObject("""{"id":5,"approved":true,"profile_merge_pending":true}"""))
        assertTrue(user.profileMergePending)
        w.userLoaded(user)
        assertTrue(w.active)
        w.handle(mergeRunning)
        assertEquals("the poll after it ends asks with its id", 7, w.mergeId)
        assertEquals("one call: no percentage", "Integrating profile versions", ProfileTexts.progressLabel(w.progress.value))
        assertEquals(ProfileGenerationWatcher.Outcome.COMPLETED, w.handle(ProfileProgress(running = false, status = "completed", latestProfileId = 2)))
        assertEquals(listOf("Your profile has been updated ✓"), toasts)
        assertNull(w.mergeId)
        w.stop()
    }

    @Test
    fun aLateMergeEndingWithoutAVersionSaysNothing() {
        val w = watcher()
        w.handle(mergeRunning)
        assertNull(w.handle(ProfileProgress(running = false, status = "unchanged", latestProfileId = 2)))
        assertTrue(toasts.isEmpty())
        assertEquals(1, w.doneCount.value)
        assertEquals(1, cleared)
        assertFalse(w.active)
    }

    @Test
    fun aBatchBuildSeenBeforeAnUnchangedMergeKeepsItsToast() {
        val w = watcher()
        w.handle(ProfileProgress(running = true, source = "batch", status = "progress", latestProfileId = 1))
        w.handle(ProfileProgress(running = true, source = "merge", status = "progress", message = "Integrating profile versions", mergeId = 7, latestProfileId = 2))
        assertEquals(ProfileGenerationWatcher.Outcome.COMPLETED, w.handle(ProfileProgress(running = false, status = "unchanged", latestProfileId = 2)))
        assertEquals(listOf("Your profile has been updated ✓"), toasts)
    }

    @Test
    fun noRunningFlagStartsNothingAndThePollAsksWithTheTaskAndTheMerge() {
        val w = watcher(start = false)
        w.userLoaded(CurrentUser.from(LooreJson.parseObject("""{"id":5,"approved":true}""")))
        assertFalse(w.active)
        assertEquals(emptyList<Pair<String, String>>(), ProfileGenerationWatcher.query(null, null))
        assertEquals(listOf("merge_id" to "7"), ProfileGenerationWatcher.query(null, 7))
        assertEquals(listOf("task_id" to "t1", "merge_id" to "7"), ProfileGenerationWatcher.query("t1", 7))
        assertEquals(7, ProfileProgress.from(LooreJson.parseObject("""{"running":true,"source":"merge","status":"progress","merge_id":7}""")).mergeId)
    }

    @Test
    fun givingUpIsQuietAndAFailureIsHandledOnce() {
        val w = watcher()
        w.handle(ProfileProgress(running = true, source = "batch", status = "progress", message = "Generating profile"))
        w.gaveUp()
        assertEquals(1, w.doneCount.value)
        assertTrue("no toast when polling gave up", toasts.isEmpty())
        assertEquals(1, cleared)
        assertFalse(w.active)
        val f = watcher()
        assertEquals(ProfileGenerationWatcher.Outcome.FAILED, f.handle(ProfileProgress(running = false, status = "failed", error = "boom")))
        assertNull("inactive afterwards", f.handle(ProfileProgress(running = false, status = "failed", error = "boom")))
        assertEquals(listOf("Profile generation failed"), toasts)
    }

    /** Review 3, finding 5: no polling while the app is in the background; at once again on return. */
    @Test
    fun pausedInTheBackgroundAndPollingAgainOnReturn() {
        var fetches = 0
        val w = ProfileGenerationWatcher(scope).also { w ->
            w.fetch = { _, _ ->
                fetches += 1
                ProfileProgress(running = true, source = "sync", status = "progress")
            }
        }
        w.start()
        assertEquals(1, fetches)
        assertTrue(w.polling)
        w.pause()
        assertFalse(w.polling)
        assertTrue("the watch itself stays", w.active)
        w.resume()
        assertEquals("polls again at once", 2, fetches)
        w.stop()
        w.resume()
        assertEquals("a stopped watch does not poll", 2, fetches)
    }

    @Test
    fun idleOutcomes() {
        val w = watcher()
        w.handle(ProfileProgress(running = true, source = "sync", status = "progress", progress = 40.0, message = "Writing", taskId = "t1", latestProfileId = 1))
        assertEquals("Writing", w.progress.value?.message)
        assertEquals("Writing · 40%", ProfileTexts.progressLabel(w.progress.value))
        assertEquals(ProfileGenerationWatcher.Outcome.COMPLETED, w.handle(ProfileProgress(running = false, status = "idle", latestProfileId = 2)))
        val s = watcher()
        s.handle(ProfileProgress(running = true, source = "batch", status = "progress", latestProfileId = 1))
        assertEquals(ProfileGenerationWatcher.Outcome.STALLED, s.handle(ProfileProgress(running = false, status = "idle", latestProfileId = 1)))
        assertEquals("Profile generation stopped before finishing — it will be retried in the background", toasts.last())
        val stale = watcher()
        assertNull(stale.handle(ProfileProgress(running = false, status = "idle")))
        assertEquals(1, stale.doneCount.value)
        assertEquals("Starting generation...", ProfileTexts.progressLabel(null))
    }
}

/** The meta line, the source mix and the save rules (ports of the iPhone's page tests). */
class ProfileTextsTest {
    @Test
    fun sourceMixRoundsLikeJsAndLeavesLooreOut() {
        assertEquals(" (95% public tweets)", SourceMix.format(listOf("loore" to 5, "twitter" to 95)))
        assertEquals(" (1% public tweets)", SourceMix.format(listOf("twitter" to 1, "loore" to 199)))
        assertEquals(" (3% ChatGPT imports)", SourceMix.format(listOf("chatgpt" to 1, "loore" to 39)))
        assertEquals(0, SourceMix.jsRound(0.49999999999999994))
        assertEquals(3, SourceMix.jsRound(2.5))
        assertEquals(
            " (50% other, 30% public tweets, 10% Claude imports, 10% markdown imports)",
            SourceMix.format(listOf("claude" to 10, "twitter" to 30, "markdown" to 10, "other" to 50)),
        )
        assertEquals(" (50% public tweets, 50% Claude imports)", SourceMix.format(listOf("twitter" to 1, "claude" to 1)))
        assertEquals(" (50% Claude imports, 50% public tweets)", SourceMix.format(mapOf("twitter" to 1, "claude" to 1)))
        assertEquals("", SourceMix.format(listOf("loore" to 1000)))
        assertEquals("", SourceMix.format(listOf("twitter" to 0)))
        assertEquals("", SourceMix.format(listOf("twitter" to 1, "loore" to 1000)))
        assertEquals("", SourceMix.format(emptyList()))
        assertEquals("", SourceMix.format(null as Map<String, Int>?))
    }

    @Test
    fun metaLineAndSaveTargets() {
        val profile = LatestProfile.from(
            LooreJson.parseObject(
                """{"id":1,"content":"c","generated_by":"claude-opus-5.5","tokens_used":10,"source_tokens_used":120000,"source_origin_stats":{"loore":{"tokens":3000},"twitter":{"tokens":96000},"chatgpt":{"tokens":3000}},"source_data_cutoff":"2026-09-12T00:00:00Z"}""",
            ),
        )!!
        assertTrue(ProfileTexts.metaLine(profile).startsWith("Built from ~120,000 tokens of writing (94% public tweets, 3% ChatGPT imports) · claude-opus-5.5 · Data through "))
        assertEquals(ProfileTexts.SaveTarget.Update(7), ProfileTexts.saveTarget(7, 7))
        assertEquals(ProfileTexts.SaveTarget.Create, ProfileTexts.saveTarget(null, null))
        assertEquals(ProfileTexts.SaveTarget.NewerVersionArrived, ProfileTexts.saveTarget(7, 8))
        assertEquals("writing the first profile while one is generated", ProfileTexts.SaveTarget.NewerVersionArrived, ProfileTexts.saveTarget(null, 8))
        assertEquals(ProfileTexts.SaveTarget.Update(7), ProfileTexts.saveAsNewTarget(7))
        assertEquals(ProfileTexts.SaveTarget.Create, ProfileTexts.saveAsNewTarget(null))
    }
}

/** The page says when an edit of the person's waits to be merged into the text it shows (#619). */
class ProfileWaitingEditTest {
    private fun line(field: String): String? =
        ProfileTexts.waitingLine(LatestProfile.from(LooreJson.parseObject("""{"id":1,"content":"c"$field}"""))!!)

    @Test
    fun aWaitingEditHasItsLine() =
        assertEquals("Some of your edits are not in this version yet. The next update adds them.", line(",\"edits_waiting\":true"))

    @Test
    fun withNothingWaitingThereIsNoLine() = assertNull(line(",\"edits_waiting\":false"))

    @Test
    fun aServerThatDoesNotSayMeansNoLine() {
        assertNull(line(""))
        assertNull(line(",\"edits_waiting\":null"))
    }
}

/** The page's saves against a stubbed backend. */
class ProfileModelTest : StubbedAppTest() {
    private fun dashboard(id: Int, content: String, tts: Boolean = false) =
        """{"user":{"id":5,"username":"seowriter","approved":true},"latest_profile":{"id":$id,"content":"$content","has_tts":$tts}}"""

    @Test
    fun anEditAsksAboutTheAudioThenSavesOnTheVersionItStartedFrom() = test {
        var latest = dashboard(7, "old", tts = true)
        backend.stub { r ->
            when (r.call) {
                "GET /api/dashboard/" -> json(200, latest)
                "GET /api/profile/versions" -> json(200, """{"versions":[{"id":7,"version_number":3}]}""")
                else -> json(200, "{}")
            }
        }
        val model = ProfileModel(app)
        model.fetchProfile()
        assertEquals(1, model.state.value.versionNumber)
        model.startEditing()
        model.setContent("new")
        model.save()
        assertEquals(ProfileModel.Question.REGENERATE_TTS, model.state.value.question)
        assertFalse(calls.any { it.startsWith("PUT") })
        model.dismissQuestion()
        latest = dashboard(8, "new")
        model.save(regenerateTts = true)
        val sent = body("PUT /api/profile/7")!!
        assertEquals("new", sent["content"]?.jsonPrimitive?.content)
        assertEquals("true", sent["regenerate_tts"]?.jsonPrimitive?.content)
        assertFalse(model.state.value.editing)
        assertEquals(8, model.state.value.profile?.id)
    }

    @Test
    fun aVersionGeneratedWhileEditingAsksAndSaveMineUpdatesTheBase() = test {
        var latest = dashboard(7, "old")
        backend.stub { r ->
            when (r.call) {
                "GET /api/dashboard/" -> json(200, latest)
                "GET /api/profile/versions" -> json(200, """{"versions":[]}""")
                else -> json(200, "{}")
            }
        }
        val model = ProfileModel(app)
        model.fetchProfile()
        model.startEditing()
        model.setContent("mine")
        latest = dashboard(8, "generated")
        model.fetchProfile()
        assertEquals("the editor keeps the person's text", "mine", model.state.value.content)
        model.save()
        assertEquals(ProfileModel.Question.NEWER_VERSION, model.state.value.question)
        model.saveAsNew()
        assertEquals("mine", body("PUT /api/profile/7")?.get("content")?.jsonPrimitive?.content)
        assertNull(model.state.value.question)
    }
}
