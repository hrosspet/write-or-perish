package org.loore.core.audio

import okhttp3.mockwebserver.MockResponse
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.loore.core.StubbedAppTest
import org.loore.core.net.SseClient

/** Listen-aloud (port of the iPhone's `ListenAloud` behaviour and `ListenFailureTests`). */
class ListenAloudTest : StubbedAppTest() {
    private class Engine : QueueEngine {
        override var listener: QueueEngine.Listener? = null
        var urls = listOf<String>()
        override fun load(urls: List<String>, index: Int, offset: Double) { this.urls = urls }
        override fun add(url: String) { urls = urls + url }
        override fun removeAt(index: Int) = Unit
        override fun seek(index: Int, offset: Double) = Unit
        override fun play(rate: Float) = Unit
        override fun pause() = Unit
        override fun setRate(rate: Float) = Unit
        override fun clear() { urls = emptyList() }
        override fun position(): Pair<Int, Double>? = null
    }

    private val engine = Engine()
    private val queue = ChunkQueue(engine)
    private val toasts = mutableListOf<String>()
    private var errorSounds = 0
    private var voiceMode = true

    private fun listen() = ListenAloud(
        api = { backend.client }, sse = { SseClient(backend.client) }, queue = queue, scope = scope,
        voiceModeEnabled = { voiceMode }, toast = { t, _ -> toasts += t }, playError = { errorSounds += 1 },
        convertedRecording = { id -> "file:///cache/node-$id-recording.mp3" },
    )

    private fun stream(body: String) = MockResponse().setHeader("Content-Type", "text/event-stream").setBody(body)

    @Test
    fun aChunkedRecordingPlaysAsAQueueWithTheServersDurations() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/5/audio" -> json(200, """{"original_url":null,"tts_url":null,"has_audio_chunks":true}""")
                "GET /api/nodes/5/audio-chunks" -> json(200, """{"chunks":[{"url":"/media/a.mp4","duration":15.0},{"url":"/media/b.mp4","duration":4.5}]}""")
                else -> json(404, "{}")
            }
        }
        val l = listen()
        l.listen(ListenTarget.Node(5), "# Morning walk\nText")
        assertTrue(eventually { queue.isLoaded })
        assertEquals(listOf("/media/a.mp4", "/media/b.mp4"), queue.entries.map { it.url })
        assertEquals(19.5, queue.totalDuration, 0.0)
        assertEquals("Morning walk", queue.title)
        assertEquals(ChunkQueue.Source.Node(5), queue.source)
        assertTrue(eventually { l.loading.value == null })
    }

    @Test
    fun aSpokenFilePlaysWithItsChaptersAndIsKeptForTheNextTap() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/profile/3/audio" -> json(200, """{"tts_url":"/media/p.mp3","has_audio_chunks":false}""")
                "GET /api/profile/3/tts-chapters" -> json(200, """{"chapters":[{"title":"Work","start_time":0,"chunk_index":0,"section_index":0},{"title":"Habits","start_time":30.5,"chunk_index":2,"section_index":1}]}""")
                else -> json(404, "{}")
            }
        }
        val l = listen()
        l.listen(ListenTarget.Profile(3), "No heading here")
        assertTrue(eventually { queue.isLoaded })
        assertEquals("Profile 3", queue.title)
        assertEquals(listOf("Work", "Habits"), queue.chapters.map { it.title })
        assertNull("single-file chapters keep their start times", queue.chapters[1].chunkIndex)
        val before = calls.size
        queue.close()
        l.listen(ListenTarget.Profile(3), "No heading here")
        assertTrue(queue.isLoaded)
        assertEquals("the cache answers the second tap", before, calls.size)
    }

    @Test
    fun nothingYetAndVoiceModeOffDoesNotAskForSpeech() = test {
        voiceMode = false
        backend.stub { r -> if (r.call == "GET /api/nodes/7/audio") json(200, """{"has_audio_chunks":false}""") else json(200, """{"chunks":[]}""") }
        val l = listen()
        l.listen(ListenTarget.Node(7), "text")
        assertTrue(eventually { l.loading.value == null })
        assertFalse(calls.any { it.startsWith("POST") })
        assertFalse(queue.isLoaded)
    }

    /** A live call starts while the sound of an entry is being fetched. */
    @Test
    fun whatHasNotBegunToPlayDoesNotBeginAfterwards() = test {
        backend.stub { r ->
            if (r.call == "GET /api/nodes/7/audio") json(200, """{"original_url":"/media/a.mp3"}""") else json(404, "{}")
        }
        val l = listen()
        l.listen(ListenTarget.Node(7), "text")
        l.stopLoading()
        assertNull(l.loading.value)
        kotlinx.coroutines.delay(300)
        assertFalse(queue.isLoaded)
        l.listen(ListenTarget.Node(7), "text")
        assertTrue("the next tap works", eventually { queue.isLoaded })
        l.stopLoading()
        assertTrue(queue.isPlaying)
    }

    @Test
    fun generatedSpeechPlaysAsItStreamsIn() = test {
        var generated = 0
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/8/audio" -> json(200, """{"has_audio_chunks":false}""")
                "GET /api/nodes/8/audio-chunks" -> json(200, """{"chunks":[]}""")
                "POST /api/nodes/8/tts" -> json(202, """{"status":"started"}""")
                "GET /api/sse/nodes/8/tts-stream" -> stream(
                    "event: chunk_ready\ndata: {\"chunk_index\":0,\"audio_url\":\"/media/t0.mp3\",\"duration\":3.0}\n\n" +
                        "event: chunk_ready\ndata: {\"chunk_index\":1,\"audio_url\":\"/media/t1.mp3\",\"duration\":2.0}\n\n" +
                        "event: chunk_ready\ndata: {\"chunk_index\":1,\"audio_url\":\"/media/t1.mp3\",\"duration\":2.0}\n\n" +
                        "event: all_complete\ndata: {\"tts_url\":\"/media/t.mp3\"}\n\n",
                )
                else -> json(200, """{"chapters":[]}""")
            }
        }
        val l = listen()
        l.listen(ListenTarget.Node(8), "A reply", onTtsGenerated = { generated += 1 })
        assertTrue(eventually { generated == 1 })
        assertEquals("a chunk is not added twice", listOf("/media/t0.mp3", "/media/t1.mp3"), queue.entries.map { it.url })
        assertFalse(queue.generatingTTS)
        assertNull(l.loading.value)
        assertTrue(calls.contains("POST /api/nodes/8/tts"))
    }

    @Test
    fun aStreamThatFailsBeforeAnyAudioSaysSoAtOnce() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/9/audio" -> json(200, """{"has_audio_chunks":false}""")
                "POST /api/nodes/9/tts" -> json(202, "{}")
                "GET /api/sse/nodes/9/tts-stream" -> stream("event: error\ndata: {\"message\":\"failed\"}\n\n")
                else -> json(200, """{"chunks":[],"chapters":[]}""")
            }
        }
        val l = listen()
        l.listen(ListenTarget.Node(9), "text")
        assertTrue(eventually { toasts.isNotEmpty() })
        assertEquals(listOf(ListenAloud.NOTHING_ARRIVED_MESSAGE), toasts)
        assertEquals(1, errorSounds)
    }

    @Test
    fun aStreamThatFailsMidwaySaysSoAfterTheAudio() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/10/audio" -> json(200, """{"has_audio_chunks":false}""")
                "POST /api/nodes/10/tts" -> json(202, "{}")
                "GET /api/sse/nodes/10/tts-stream" -> stream(
                    "event: chunk_ready\ndata: {\"chunk_index\":0,\"audio_url\":\"/media/x.mp3\",\"duration\":1.0}\n\n" +
                        "event: error\ndata: {\"message\":\"failed\"}\n\n",
                )
                else -> json(200, """{"chunks":[],"chapters":[]}""")
            }
        }
        val l = listen()
        l.listen(ListenTarget.Node(10), "text")
        assertTrue(eventually { queue.isLoaded && l.loading.value == null })
        assertTrue(eventually { !queue.generatingTTS })
        assertEquals("nothing said while the audio plays", emptyList<String>(), toasts)
        assertTrue(l.finishedQueue())
        assertEquals(listOf(ListenAloud.PARTIAL_MESSAGE), toasts)
        assertFalse("said once", l.finishedQueue())
    }

    @Test
    fun aWebmRecordingPlaysFromTheServersMp3() = test {
        backend.stub { r ->
            when (r.call) {
                "GET /api/nodes/11/audio" -> json(200, """{"original_url":"/media/r.webm.enc","has_audio_chunks":false}""")
                else -> json(404, "{}")
            }
        }
        val l = listen()
        l.listen(ListenTarget.Node(11), "text")
        assertTrue(eventually { queue.isLoaded })
        assertEquals(listOf("file:///cache/node-11-recording.mp3"), queue.entries.map { it.url })
    }

    @Test
    fun theTitleIsTheFirstHeading() {
        assertEquals("Plans for spring", ListenTarget.title("intro\n## Plans for spring\nmore"))
        assertNull(ListenTarget.title("no heading"))
        assertEquals("Reference 4", ListenTarget.Item(4).fallbackTitle)
    }
}
