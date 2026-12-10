package org.loore.app

import android.app.Application
import android.content.Intent
import org.loore.app.state.AppContainer
import org.loore.app.state.LaunchOptions

/** The process: holds the application-scoped state (docs/ANDROID-APP.md §2). */
class LooreApplication : Application() {
    private var container: AppContainer? = null

    /** The app's objects, made at the first launch with that launch's debug options. */
    fun container(intent: Intent?): AppContainer =
        container ?: AppContainer(this, LaunchOptions.from(intent, LaunchOptions.markerPresent(this))).also { container = it }
}
