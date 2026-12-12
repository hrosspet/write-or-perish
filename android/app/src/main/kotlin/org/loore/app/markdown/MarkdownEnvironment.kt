package org.loore.app.markdown

import android.content.Context
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import coil3.ImageLoader
import coil3.compose.AsyncImage
import coil3.network.okhttp.OkHttpNetworkFetcherFactory
import okhttp3.OkHttpClient
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreType
import org.loore.core.markdown.MarkdownImageSource
import org.loore.core.markdown.NodeTitleStore
import org.loore.core.state.AppEnvironment

/** What markdown needs from the session: the backend (image rules), node titles, the image loader. */
class MarkdownEnvironment(val environment: AppEnvironment, val titles: NodeTitleStore?, val imageLoader: ImageLoader?)

/** Provided by the signed-in shell; without it bare links keep their URL and images stay placeholders. */
val LocalMarkdownEnvironment = staticCompositionLocalOf<MarkdownEnvironment?> { null }

/** Coil on the app's OkHttp client: `/media/…` requests carry the session's cookies (§3.24). */
fun looreImageLoader(context: Context, client: OkHttpClient): ImageLoader =
    ImageLoader.Builder(context)
        .components { add(OkHttpNetworkFetcherFactory(callFactory = client)) }
        .build()

/**
 * A markdown image (#441): Loore's own media loads as it appears; any other
 * image is a quiet placeholder with its host and alt text, and a tap loads
 * that one image (the tap is the person's consent). Without a loader (no
 * session) every image is the placeholder.
 */
@Composable
fun MarkdownImage(source: String, alt: String) {
    val c = Loore.colors
    val env = LocalMarkdownEnvironment.current
    val kind = env?.let { MarkdownImageSource.classify(source, it.environment) }
        ?: MarkdownImageSource.Remote(source, org.loore.core.net.LooseUrl.parse(source).host ?: "Loore")
    // Keyed on the source: a tap allows that image only.
    var allowed by rememberSaveable(source) { mutableStateOf(false) }
    val loader = env?.imageLoader
    when {
        kind is MarkdownImageSource.None -> Text(alt, style = LooreType.meta, color = c.textMuted)
        loader != null && (kind is MarkdownImageSource.Own || allowed) -> AsyncImage(
            model = (kind as? MarkdownImageSource.Own)?.url ?: (kind as MarkdownImageSource.Remote).url,
            contentDescription = alt.ifEmpty { null },
            imageLoader = loader,
            contentScale = ContentScale.FillWidth,
            modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp).testTag("markdown.image"),
        )
        else -> {
            val host = (kind as? MarkdownImageSource.Remote)?.host ?: "Loore"
            val label = if (alt.isEmpty()) "Image from $host" else "Image from $host: $alt"
            Row(
                Modifier.padding(vertical = 4.dp).widthIn(max = 480.dp)
                    .border(1.dp, c.border, RoundedCornerShape(6.dp))
                    .clickable(role = Role.Button, enabled = loader != null) { allowed = true }
                    .semantics { onClick(label = "Load the image") { allowed = true; true } }
                    .padding(horizontal = 10.dp, vertical = 5.dp)
                    .testTag("markdown.imagePlaceholder"),
            ) {
                Text("▣ $label", style = LooreType.meta, color = c.textMuted)
            }
        }
    }
}
