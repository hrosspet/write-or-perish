package org.loore.app.audio

import android.content.Context
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.PlaybackException
import androidx.media3.common.PlaybackParameters
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.HttpDataSource
import androidx.media3.datasource.okhttp.OkHttpDataSource
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import okhttp3.OkHttpClient
import org.loore.core.audio.QueueEngine
import org.loore.core.audio.QueueEngineEvent
import org.loore.core.call.ReplyWave

/**
 * The queue's engine on Android (design §3.15): one ExoPlayer whose
 * playlist holds every entry. Media is fetched through Media3's OkHttp data
 * source on the app's client, so cookies come from the same jar. Audio
 * attributes usage `MEDIA`, content `SPEECH`, with ExoPlayer handling audio
 * focus (a call pauses and resumes); unplugged headphones pause, no
 * automatic resume; the network wake mode keeps the CPU and Wi-Fi awake
 * while playing; ±10 s; the rate keeps the pitch.
 */
@UnstableApi
class ExoQueueEngine(context: Context, client: OkHttpClient) : QueueEngine {
    override var listener: QueueEngine.Listener? = null

    val player: ExoPlayer = ExoPlayer.Builder(context)
        .setMediaSourceFactory(DefaultMediaSourceFactory(OkHttpDataSource.Factory(client)))
        .setAudioAttributes(
            AudioAttributes.Builder().setUsage(C.USAGE_MEDIA).setContentType(C.AUDIO_CONTENT_TYPE_SPEECH).build(),
            /* handleAudioFocus = */ true,
        )
        .setHandleAudioBecomingNoisy(true)
        .setWakeMode(C.WAKE_MODE_NETWORK)
        .setSeekBackIncrementMs(10_000)
        .setSeekForwardIncrementMs(10_000)
        .build()

    private var lastIndex = 0
    private var lastPosition = 0L

    init {
        player.addListener(object : Player.Listener {
            override fun onMediaItemTransition(mediaItem: MediaItem?, reason: Int) {
                if (reason == Player.MEDIA_ITEM_TRANSITION_REASON_AUTO) {
                    listener?.event(QueueEngineEvent.Ended(lastIndex, lastPosition / 1000.0))
                }
                lastIndex = player.currentMediaItemIndex
                lastPosition = 0
            }

            override fun onPlaybackStateChanged(state: Int) {
                when (state) {
                    Player.STATE_READY -> {
                        val d = player.duration
                        if (d != C.TIME_UNSET && d > 0) listener?.event(QueueEngineEvent.Duration(player.currentMediaItemIndex, d / 1000.0))
                    }
                    Player.STATE_ENDED -> listener?.event(QueueEngineEvent.Ended(player.currentMediaItemIndex, lastPosition / 1000.0))
                }
            }

            override fun onIsPlayingChanged(isPlaying: Boolean) {
                if (isPlaying) listener?.event(QueueEngineEvent.StartedPlaying)
            }

            override fun onPlayerError(error: PlaybackException) {
                val network = error.cause is HttpDataSource.HttpDataSourceException ||
                    error.errorCode in PlaybackException.ERROR_CODE_IO_UNSPECIFIED..PlaybackException.ERROR_CODE_IO_READ_POSITION_OUT_OF_RANGE
                val index = player.currentMediaItemIndex
                // The player stops at an error: the queue moves it on (prepare again for the next item).
                player.prepare()
                listener?.event(QueueEngineEvent.Failed(index, network))
            }
        })
    }

    private fun item(url: String): MediaItem {
        val builder = MediaItem.Builder().setUri(url)
        // Originals stored as .mp4 come as octet-stream.
        if (url.substringBefore('?').lowercase().endsWith(".mp4")) builder.setMimeType(MimeTypes.AUDIO_MP4)
        return builder.build()
    }

    override fun load(urls: List<String>, index: Int, offset: Double) {
        player.setMediaItems(urls.map(::item), index, (offset * 1000).toLong())
        player.playWhenReady = false
        player.prepare()
        lastIndex = index
        lastPosition = (offset * 1000).toLong()
    }

    override fun add(url: String) = player.addMediaItem(item(url))

    override fun removeAt(index: Int) {
        if (index < player.mediaItemCount) player.removeMediaItem(index)
    }

    override fun seek(index: Int, offset: Double) {
        if (index < player.mediaItemCount) player.seekTo(index, (offset * 1000).toLong())
        lastIndex = index
        lastPosition = (offset * 1000).toLong()
    }

    override fun play(rate: Float) {
        player.playbackParameters = PlaybackParameters(rate)
        if (player.playbackState == Player.STATE_IDLE || player.playbackState == Player.STATE_ENDED) player.prepare()
        player.play()
    }

    override fun pause() = player.pause()

    override fun setRate(rate: Float) {
        player.playbackParameters = PlaybackParameters(rate)
    }

    override fun clear() {
        player.stop()
        player.clearMediaItems()
    }

    override fun position(): Pair<Int, Double>? {
        if (player.mediaItemCount == 0) return null
        lastIndex = player.currentMediaItemIndex
        lastPosition = player.currentPosition
        val d = player.duration
        if (d != C.TIME_UNSET && d > 0) listener?.event(QueueEngineEvent.Duration(lastIndex, d / 1000.0))
        return lastIndex to lastPosition / 1000.0
    }

    override fun sounding(): ReplyWave.Sounding? {
        if (!player.isPlaying) return null
        return ReplyWave.Sounding(player.currentMediaItemIndex, player.currentPosition.toDouble(), player.playbackParameters.speed)
    }

    /** The player has all of the entry [index], which it plays: reading that once more takes nothing from its sound. */
    fun hasAll(index: Int): Boolean =
        player.playbackState == Player.STATE_READY && player.currentMediaItemIndex == index &&
            player.duration != C.TIME_UNSET && player.bufferedPosition >= player.duration

    fun release() = player.release()
}
