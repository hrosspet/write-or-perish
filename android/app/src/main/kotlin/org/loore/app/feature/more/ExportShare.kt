package org.loore.app.feature.more

import android.content.Context
import android.content.Intent
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.FileProvider
import kotlinx.coroutines.launch
import org.loore.core.feature.DataExport
import org.loore.core.feature.ShareFiles
import org.loore.core.net.ApiError
import org.loore.core.state.AppState
import java.io.File

/** `cacheDir/share/`: what the app shares out (cleared at launch and at sign-out). */
fun shareDir(context: Context): File = File(context.cacheDir, ShareFiles.DIR)

/** Offers [file] to other apps through the system chooser, readable only through the granted link. */
fun shareFile(context: Context, file: File, mime: String) {
    val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", file)
    val send = Intent(Intent.ACTION_SEND).apply {
        type = mime
        putExtra(Intent.EXTRA_STREAM, uri)
        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }
    context.startActivity(Intent.createChooser(send, null).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
}

/** The export's state for a button: whether it runs, and the action that starts it. */
class ExportAction(val running: Boolean, val start: () -> Unit)

/**
 * "Export data" (More, craft) and "Download your data" (the not-let-in
 * pages): `GET /api/export/threads` into the share folder, then the share
 * sheet. [failure] is the toast when it fails.
 */
@Composable
fun rememberExport(app: AppState, failure: String = DataExport.FAILED_MESSAGE): ExportAction {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var running by remember { mutableStateOf(false) }
    return ExportAction(running) {
        if (running) return@ExportAction
        running = true
        scope.launch {
            try {
                val file = DataExport.download(app.api, shareDir(context))
                shareFile(context, file, "text/plain")
            } catch (e: ApiError) {
                app.toasts.show(failure)
            }
            running = false
        }
    }
}
