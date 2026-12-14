package org.loore.app

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.loore.app.designsystem.LooreTheme
import org.loore.app.designsystem.ThemeChoice
import org.loore.app.feature.listen.MiniPlayer
import org.loore.app.feature.listen.rateText
import org.loore.core.audio.ChunkQueue
import org.loore.core.audio.QueueChapter
import org.loore.core.audio.QueueEngine

/** The mini-player (the iPhone's `MiniPlayerView`): what it shows and what its controls do. */
@RunWith(AndroidJUnit4::class)
class MiniPlayerTest {
    @get:Rule
    val compose = createComposeRule()

    private class Engine : QueueEngine {
        override var listener: QueueEngine.Listener? = null
        override fun load(urls: List<String>, index: Int, offset: Double) = Unit
        override fun add(url: String) = Unit
        override fun removeAt(index: Int) = Unit
        override fun seek(index: Int, offset: Double) = Unit
        override fun play(rate: Float) = Unit
        override fun pause() = Unit
        override fun setRate(rate: Float) = Unit
        override fun clear() = Unit
        override fun position(): Pair<Int, Double>? = null
    }

    @Test
    fun itShowsTheQueueAndItsControlsWork() {
        val queue = ChunkQueue(Engine())
        queue.load(
            listOf("https://x/a.mp3", "https://x/b.mp3"), listOf(60.0, 65.0), title = "A reply",
            source = ChunkQueue.Source.Node(5), chapters = listOf(QueueChapter("I", 0, 0.0), QueueChapter("II", 1, 60.0)),
        )
        compose.setContent { LooreTheme(ThemeChoice.DARK) { MiniPlayer(queue) } }
        compose.onNodeWithTag("miniPlayer.title").assertIsDisplayed()
        compose.onNodeWithText("0:00 / 2:05").assertIsDisplayed()
        compose.onNodeWithText("I ▾").assertIsDisplayed()
        compose.onNodeWithTag("miniPlayer.rate").performClick()
        compose.waitForIdle()
        assertEquals(1.25f, queue.rate)
        compose.onNodeWithTag("miniPlayer.playPause").performClick()
        compose.waitForIdle()
        assertFalse(queue.isPlaying)
        compose.onNodeWithTag("miniPlayer.close").performClick()
        compose.waitForIdle()
        assertFalse(queue.isLoaded)
        compose.onNodeWithTag("miniPlayer").assertDoesNotExist()
    }

    @Test
    fun aVoiceReplyIsNotShownHere() {
        val queue = ChunkQueue(Engine())
        queue.load(listOf("https://x/a.mp3"), listOf(5.0), title = "Voice", source = ChunkQueue.Source.Voice)
        compose.setContent { LooreTheme(ThemeChoice.DARK) { MiniPlayer(queue) } }
        compose.onNodeWithTag("miniPlayer").assertDoesNotExist()
    }

    @Test
    fun ratesReadAsTheIphonesDo() {
        assertEquals(listOf("1x", "1.25x", "1.5x", "2x"), ChunkQueue.RATES.map(::rateText))
    }
}
