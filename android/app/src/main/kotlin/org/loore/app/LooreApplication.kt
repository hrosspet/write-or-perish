package org.loore.app

import android.app.Application
import android.content.Intent
import org.loore.app.state.AppContainer
import org.loore.app.state.LaunchOptions

/** The process: holds the application-scoped state (docs/ANDROID-APP.md §2). */
class LooreApplication : Application() {
    private var container: AppContainer? = null

    /**
     * The app's objects, made at the first launch with that launch's debug
     * options: read once per marker (the marker is removed when read), and
     * never from an Activity re-created after the process ended ([restored]).
     */
    fun container(intent: Intent?, restored: Boolean = false): AppContainer =
        container ?: AppContainer(this, LaunchOptions.consume(this, intent, restored)).also { container = it }
}
