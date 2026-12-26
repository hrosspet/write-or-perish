package org.loore.app.state

import android.content.Context
import android.os.Build
import androidx.lifecycle.DefaultLifecycleObserver
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.ProcessLifecycleOwner
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.launch
import org.loore.app.BuildConfig
import org.loore.core.auth.AuthService
import org.loore.core.auth.CookieVault
import org.loore.core.auth.EncryptedFileStore
import org.loore.core.feature.ShareFiles
import org.loore.core.nav.RouterSnapshot
import org.loore.core.nav.snapshot
import org.loore.core.net.ApiClient
import org.loore.core.net.MemoryCookieJar
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState
import org.loore.core.state.PrefKey
import org.loore.core.state.ThemeManager
import org.loore.core.voice.LocalNotice
import java.io.File

/**
 * The application-scoped objects (§2): preferences, the client with its
 * in-memory cookie jar, the encrypted session store, and [AppState]. Made once
 * per process, from the first launch's options. [process]: when the app comes
 * to the front and leaves it (a test gives its own).
 */
class AppContainer(context: Context, val options: LaunchOptions, private val process: Lifecycle = ProcessLifecycleOwner.get().lifecycle) {
    private val appContext = context.applicationContext

    /** The main-thread scope everything app-wide runs in. */
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)

    /** Preference writes, one at a time in order. */
    private val prefsScope = CoroutineScope(SupervisorJob() + Dispatchers.IO.limitedParallelism(1))

    val prefs = DataStorePrefs.load(appContext, prefsScope)
    val environment: AppEnvironment = LaunchOptions.resolveEnvironment(options, prefs)
    val theme = ThemeManager(prefs, forced = options.theme)

    val api = ApiClient(
        environment = environment,
        cookieJar = MemoryCookieJar(),
        userAgent = ApiClient.userAgent(BuildConfig.VERSION_NAME, Build.VERSION.RELEASE),
    )

    /** The sign-in record: AES-256-GCM with a Keystore key, in noBackupFilesDir (§3.6). */
    private val sessionStore = EncryptedFileStore(File(appContext.noBackupFilesDir, "auth"), KeystoreKeyProvider())

    val auth = AuthService(api, CookieVault(sessionStore, environment))

    val app = AppState(
        api = api,
        auth = auth,
        prefs = prefs,
        scope = scope,
        clearPlatformSession = ::clearWebData,
        debugSessionCookie = LaunchOptions.sessionCookie(options, environment),
    )

    /** The recording upload queue, its WorkManager copies and the recording log (§3.12). */
    val uploads = org.loore.app.audio.RecordingUploads(appContext, app, scope)

    private var audioCenter: org.loore.app.audio.AudioCenter? = null

    /** The app's audio: the reply queue, Voice, the notification (made at first use, on the main thread). */
    val audio: org.loore.app.audio.AudioCenter
        get() = audioCenter ?: org.loore.app.audio.AudioCenter(appContext, this).also { audioCenter = it }

    init {
        app.launchRoute = options.route
        app.skipUpdates = options.skipUpdates
        app.recordingHooks = uploads
        app.unsentTexts = org.loore.core.state.UnsentTexts(
            File(appContext.noBackupFilesDir, "unsent-texts/${environment.id}"),
            CoroutineScope(SupervisorJob() + Dispatchers.IO.limitedParallelism(1)),
        )
    }

    /** A sign-in session's models; its writing forms dictate through the app's audio. */
    private fun newSession() = SessionModels(app, dictationPlatform = { audio.dictationAudio })

    private val _session = MutableStateFlow(newSession())

    /** The screens' models for the current sign-in session; new ones at every sign-out. */
    val session: StateFlow<SessionModels> = _session.asStateFlow()

    private var started = false

    /** What the Activity saves of the stacks (§3.1): the signed-in account's, or nothing. */
    fun savedStacks(): ArrayList<String>? {
        val user = app.user.value ?: return null
        if (app.phase.value != org.loore.core.state.Phase.SignedIn) return null
        return app.router.snapshot(user.id).encode()
    }

    /**
     * Restores the sign-in and loads the user, once per process. [savedStacks]:
     * the stacks an Activity saved before Android ended the process (§3.1); a
     * rotation's re-created Activity finds the process running and they are not read.
     */
    fun start(savedStacks: ArrayList<String>? = null) {
        if (started) return
        started = true
        app.stacksBeforeProcessEnded = RouterSnapshot.decode(savedStacks)
        // Before the first screen: opened without a connection, it says so.
        NetworkStatus(appContext, app.online).start()
        // Android does not say when another app has read a shared file: they go at the next launch.
        scope.launch(Dispatchers.IO) { ShareFiles.clear(File(appContext.cacheDir, ShareFiles.DIR)) }
        // A web flow the process ended left the web view's store as it was (with the sign-in it carried).
        org.loore.app.feature.web.WebViewData.clearIfFlowWasCut(appContext)
        // A dictation's copy for "Save audio" left by a process that ended.
        scope.launch(Dispatchers.IO) { org.loore.app.audio.dictationCopies(appContext).deleteRecursively() }
        // An import's copies left by a process that ended mid-import.
        scope.launch(Dispatchers.IO) { org.loore.core.feature.ImportFiles.clear(File(appContext.cacheDir, org.loore.core.feature.ImportFiles.DIR)) }
        scope.launch {
            app.session.drop(1).collect {
                // Sign-out: the conversation ends and the queue closes.
                audioCenter?.signedOut()
                _session.value.close()
                _session.value = newSession()
            }
        }
        scope.launch { app.start() }
        // Nothing closes after a content deletion or restore while a recording runs (no audio yet: none runs).
        app.recordingInProgress = { audioCenter?.recordingInProgress?.value == true }
        // A Logout while a recording runs asks, and sends its last piece first (#768).
        app.recordingRunning = { audioCenter?.isRecording == true }
        app.leaveRecording = { audioCenter?.leaveRecordingBeforeSignOut() }
        // A sign-in that ends by itself during a recording is said, also with the screen off (A.249).
        app.alertSignedOut = { audioCenter?.alertSignedOut() }
        app.withdrawSignedOut = { audioCenter?.withdraw(LocalNotice.SIGNED_OUT) }
        // The first request after a return can fail because the connection isn't back yet.
        scope.launch {
            app.online.drop(1).collect { if (it && org.loore.app.audio.Alerts.appInFront) launch { app.refreshOnReturn() } }
        }
        // What changed on another device shows when the app comes back, not only at the next launch: a
        // subscription started or ended on the web (#438), the account's defaults (A.254).
        process.addObserver(object : DefaultLifecycleObserver {
            override fun onStart(owner: LifecycleOwner) {
                scope.launch { app.refreshOnReturn() }
                // A deletion of the content may have reached its date or finished (#268).
                scope.launch { app.refreshDataDeletionIfPending() }
                // A deleted account's date may have passed since: its recorded audio goes (#777). At the app's start too.
                uploads.uploader.removeEnded()
                // The profile watcher polls only while the app is in front (review 3, finding 5).
                app.profileWatcher.resume()
                org.loore.app.audio.Alerts.appInFront = true
                uploads.cameToFront()
                scope.launch(Dispatchers.IO) { app.unsentTexts?.removeEnded() }
                audioCenter?.appBecameActive()
            }

            override fun onStop(owner: LifecycleOwner) {
                app.profileWatcher.pause()
                // Chunks still to send go to WorkManager when no audio service keeps the process (§3.12).
                if (!org.loore.app.audio.AudioService.running) uploads.handOffToBackground()
                org.loore.app.audio.Alerts.appInFront = false
                audioCenter?.appWentToBackground()
            }
        })
    }

    /**
     * Debug builds: switch the backend. Signs out of the current one, stores
     * the choice and the local URLs, and restarts the app, which then makes
     * its objects for the new backend.
     */
    fun switchEnvironment(context: Context, env: AppEnvironment, localBackend: String, localFrontend: String) {
        if (!BuildConfig.DEBUG) return
        scope.launch {
            app.signOut()
            prefs.setStringNow(PrefKey.LOCAL_BACKEND_URL, localBackend.trim().ifEmpty { AppEnvironment.DEFAULT_LOCAL_BACKEND })
            prefs.setStringNow(PrefKey.LOCAL_FRONTEND_URL, localFrontend.trim().ifEmpty { AppEnvironment.DEFAULT_LOCAL_FRONTEND })
            prefs.setStringNow(PrefKey.ENVIRONMENT, env.id)
            val launch = context.packageManager.getLaunchIntentForPackage(context.packageName) ?: return@launch
            launch.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK or android.content.Intent.FLAG_ACTIVITY_CLEAR_TASK)
            context.startActivity(launch)
            Runtime.getRuntime().exit(0)
        }
    }

    /**
     * WebView cookies and storage are shared by every web view in the process
     * and kept on disk: removed at sign-out (§3.5, §3.6).
     */
    private fun clearWebData() {
        // Files shared out of the last session (the export) go with it.
        ShareFiles.clear(File(appContext.cacheDir, ShareFiles.DIR))
        // So do an import's copies (the session's scope, which ends now, stops the import itself).
        org.loore.core.feature.ImportFiles.clear(File(appContext.cacheDir, org.loore.core.feature.ImportFiles.DIR))
        // The removal is written to disk once it is done (flush in its callback, not before it).
        runCatching { org.loore.app.feature.web.WebViewData.clearAll(appContext) }
    }
}
