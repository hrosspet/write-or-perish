package org.loore.core.feature

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import org.loore.core.TestBackend
import org.loore.core.state.AppState
import org.loore.core.state.InMemoryPrefs

/**
 * Account's row "Loore's voice" (iPhone `VoiceChoiceTests`): the name of the
 * voice in use, and no row while the server offers no choice of voices.
 * Against a local stand-in; nothing reaches a server.
 */
class AccountVoiceTest {
    private val backend = TestBackend()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val model = AccountModel(
        AppState(backend.client, backend.auth, InMemoryPrefs(), scope, deviceZone = { "Europe/Prague" }).apply { skipUpdates = true },
    )
    private var answer: () -> MockResponse = { backend.json(404, """{"error":"not found"}""") }

    init {
        backend.server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse =
                if (request.requestUrl?.encodedPath == "/api/voices") answer() else backend.json(404, "{}")
        }
    }

    @After
    fun tearDown() {
        scope.cancel()
        backend.close()
    }

    private fun voices(current: String?) = """{"current":${current?.let { "\"$it\"" }},"default":"seraphina","voices":[
        {"id":"ada","name":"Ada","sex":"woman","home":"British English","kind":"standard","sample":"/api/voices/ada.mp3?v=abc","volume":1,"seconds":9.5},
        {"id":"seraphina","name":"Seraphina","sex":"woman","home":"German","kind":"standard","sample":null,"volume":1,"seconds":null}]}"""

    @Test
    fun theRowNamesTheChosenVoiceAndTheDefaultWithoutAChoice() = runBlocking {
        for ((current, name) in listOf("ada" to "Ada", null to "Seraphina", "no-longer-offered" to "Seraphina")) {
            answer = { backend.json(200, voices(current)) }
            model.loadVoice()
            assertEquals("$current", name, model.state.value.voiceName)
        }
    }

    @Test
    fun thereIsNoRowWhileTheServerOffersNoChoice() = runBlocking {
        model.loadVoice()
        assertNull("no such address", model.state.value.voiceName)

        answer = { backend.json(200, """{"current":null,"default":null,"voices":[]}""") }
        model.loadVoice()
        assertNull("nothing to choose from", model.state.value.voiceName)
    }

    @Test
    fun aFailureLeavesTheNameThatIsShown() = runBlocking {
        answer = { backend.json(200, voices("ada")) }
        model.loadVoice()
        answer = { backend.json(500, """{"error":"Something went wrong."}""") }
        model.loadVoice()
        assertEquals("Ada", model.state.value.voiceName)

        // The choice was switched off meanwhile: the row goes.
        answer = { backend.json(404, """{"error":"not found"}""") }
        model.loadVoice()
        assertNull(model.state.value.voiceName)
    }
}
