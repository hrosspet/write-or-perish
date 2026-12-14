package org.loore.app.feature.web

import android.annotation.SuppressLint
import android.content.Context
import android.content.MutableContextWrapper
import android.os.Handler
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.JsPromptResult
import android.webkit.JsResult
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebStorage
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBars
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlinx.coroutines.flow.MutableStateFlow
import okhttp3.Cookie
import org.loore.app.designsystem.ButtonKind
import org.loore.app.designsystem.HairlineDivider
import org.loore.app.designsystem.Loore
import org.loore.app.designsystem.LooreButton
import org.loore.app.designsystem.LooreType
import org.loore.app.navigation.openOutside
import org.loore.app.state.LocalSessionModels
import org.loore.core.auth.SessionWebView
import org.loore.core.auth.WebFlow
import org.loore.core.auth.WebLoginRouting
import org.loore.core.nav.WebPresentation
import org.loore.core.state.AppEnvironment
import org.loore.core.state.AppState

/**
 * The web views' cookie store and web storage (§3.5, §3.6). Both belong to
 * the whole process and are kept on disk, so a flow starts from an empty
 * store, gets the app's sign-in only when it needs it, and leaves nothing
 * behind. Sign-out empties them too.
 *
 * The web view may write even cookies without an expiry to its store on
 * disk (review 4, finding 6): a flow leaves a marker while it is open
 * ([flowOpened]), removed once its store is emptied, and a launch that finds
 * the marker (the process ended mid-flow) empties the store first
 * ([clearIfFlowWasCut]). Without the marker the launch does not touch the
 * web view.
 */
object WebViewData {
    private const val MARKER = "web-flow-open"

    private fun marker(context: Context) = java.io.File(context.noBackupFilesDir, MARKER)

    /** A flow opens: the marker says so until its store is emptied. */
    fun flowOpened(context: Context) {
        runCatching { marker(context).writeText("") }
    }

    /** At launch: a flow the process ended left the store as it was; empty it now. */
    fun clearIfFlowWasCut(context: Context) {
        val m = marker(context)
        if (!m.exists()) return
        runCatching { clearAll(onDone = { m.delete() }) }
    }

    /** At sign-out and when a flow ends: the store and the marker go. */
    fun clearAll(context: Context, cookies: CookieManager = CookieManager.getInstance()) {
        clearAll(cookies) { marker(context).delete() }
    }

    /**
     * Every attempt starts from an empty store: web storage is deleted, then
     * every cookie is removed, then [cookieStrings] are set for [url]
     * (session cookies, no expiry), and only then [then] runs (the first
     * load). The flow's new web view also starts with an empty cache. One
     * store for the whole process, emptied before each attempt (the iPhone
     * found that a new store per attempt left X's login unable to finish on
     * the second attempt of a run).
     */
    fun prepare(cookies: CookieManager, url: String, cookieStrings: List<String>, then: () -> Unit) {
        // Queued before the cookies' removal, whose answer starts the first load.
        WebStorage.getInstance().deleteAllData()
        cookies.removeAllCookies {
            if (cookieStrings.isEmpty()) {
                then()
                return@removeAllCookies
            }
            var left = cookieStrings.size
            cookieStrings.forEach { value ->
                cookies.setCookie(url, value) {
                    left -= 1
                    if (left == 0) then()
                }
            }
        }
    }

    /** Every cookie (the removal written to disk once done, then [onDone]) and all web storage. */
    fun clearAll(cookies: CookieManager = CookieManager.getInstance(), onDone: () -> Unit = {}) {
        cookies.removeAllCookies {
            cookies.flush()
            onDone()
        }
        WebStorage.getInstance().deleteAllData()
    }
}

/**
 * A page's dialogs as on the iPhone, whose web views have no UI delegate:
 * `alert` and `prompt` show nothing, `confirm()` answers false (so Admin's
 * actions that ask first do nothing in the app), and leaving a page that
 * asks `beforeunload` goes ahead.
 */
open class SilentDialogs : WebChromeClient() {
    override fun onJsAlert(view: WebView, url: String?, message: String?, result: JsResult): Boolean {
        result.cancel()
        return true
    }

    override fun onJsConfirm(view: WebView, url: String?, message: String?, result: JsResult): Boolean {
        result.cancel()
        return true
    }

    override fun onJsPrompt(view: WebView, url: String?, message: String?, defaultValue: String?, result: JsPromptResult): Boolean {
        result.cancel()
        return true
    }

    override fun onJsBeforeUnload(view: WebView, url: String?, message: String?, result: JsResult): Boolean {
        result.confirm()
        return true
    }
}

/**
 * One web flow's web view, kept for the sign-in session under its key
 * (`SessionModels.keep`): a rotation re-attaches the same page to the new
 * Activity ([MutableContextWrapper]) instead of starting the flow again. It
 * ends once: at its landing, at Cancel or Done, or when the session closes.
 * No URL it sees is logged (they carry OAuth codes and tokens).
 */
class WebFlowSession(
    val flow: WebFlow,
    private val environment: AppEnvironment,
    /** The app's cookies for the backend, copied in for the flows that carry the sign-in. */
    private val appCookies: () -> List<Cookie>,
    private val cookies: () -> CookieManager = { CookieManager.getInstance() },
) : AutoCloseable {
    /** A page is loading (the spinner next to the title). */
    val loading = MutableStateFlow(true)

    /** The phone has no usable web view (it is being updated, or missing). */
    val unavailable = MutableStateFlow(false)

    /**
     * A step of an X flow itself opened in the browser (a main-frame
     * navigation the rule sends out): the sheet says so
     * ([WebFlow.leftMessage]) until the next page starts loading in the
     * sheet. A link the person tapped that asks for a new window never sets it.
     */
    val leftToBrowser = MutableStateFlow(false)

    /** Called on the main thread with the frontend landing and, for Sign in with X, the backend's cookie header. */
    var onLanding: (url: String, cookieHeader: String?) -> Unit = { _, _ -> }

    /** A page's link to another site, or a link that asks for a new window: opened in the browser. */
    var onLeave: (url: String) -> Unit = {}

    /** The web view's page process ended (memory, a crash): the flow closes as Cancel would. */
    var onGone: () -> Unit = {}

    var ended = false
        private set

    private var context: MutableContextWrapper? = null
    var webView: WebView? = null
        private set

    /** Set once the flow wrote its marker: its end removes it with the store. */
    private var markerContext: Context? = null

    /** Web views made only to read a new window's address ([Chrome.onCreateWindow]); destroyed at the end. */
    private val probes = mutableListOf<WebView>()

    /** Sign in with X reached its landing and reads the store for the sign-in cookie. */
    private var finishing = false

    private val main = Handler(Looper.getMainLooper())

    /** The web view for [activity], made and started on the first call. */
    fun attach(activity: Context): View {
        val wrapper = context?.also { it.baseContext = activity } ?: MutableContextWrapper(activity).also { context = it }
        val view = webView ?: create(wrapper) ?: return View(activity)
        (view.parent as? ViewGroup)?.removeView(view)
        return view
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun create(context: Context): WebView? {
        if (ended) return null
        val view = try {
            WebView(context)
        } catch (_: RuntimeException) {
            // The system's WebView package is missing or being updated.
            unavailable.value = true
            return null
        }
        view.settings.apply {
            // X's pages need JavaScript; nothing of the app is exposed to it.
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            setGeolocationEnabled(false)
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            // A link that asks for a new window (X's help and terms links) reaches
            // onCreateWindow, which opens it in the browser; the page stays.
            setSupportMultipleWindows(true)
            javaScriptCanOpenWindowsAutomatically = false
        }
        view.clearCache(true)
        view.webViewClient = Client()
        view.webChromeClient = Chrome()
        webView = view
        val seed = if (flow.carriesSignIn) WebLoginRouting.cookieStrings(appCookies()) else emptyList()
        WebViewData.flowOpened(context.applicationContext)
        markerContext = context.applicationContext
        WebViewData.prepare(cookies(), environment.backendOrigin, seed) {
            if (!ended) webView?.loadUrl(flow.startUrl)
        }
        return view
    }

    /** Back: the page's history first; false when there is none. */
    fun goBack(): Boolean {
        val view = webView ?: return false
        if (ended || !view.canGoBack()) return false
        view.goBack()
        return true
    }

    private inner class Client : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            if (ended) return true
            return when (val next = flow.decide(request.url.toString(), request.isForMainFrame, environment)) {
                WebFlow.Navigation.Allow -> false
                WebFlow.Navigation.Block -> true
                is WebFlow.Navigation.Leave -> {
                    // A step of the flow itself left (main frame): the sheet says so.
                    if (flow.leftMessage != null) leftToBrowser.value = true
                    onLeave(next.url)
                    true
                }
                is WebFlow.Navigation.Finish -> {
                    finish(next.url)
                    true
                }
            }
        }

        override fun onPageStarted(view: WebView, url: String?, favicon: android.graphics.Bitmap?) {
            loading.value = true
            // The flow goes on in the sheet: the notice is over.
            leftToBrowser.value = false
        }

        override fun onPageFinished(view: WebView, url: String?) {
            loading.value = false
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (request.isForMainFrame) loading.value = false
        }

        /** Without this the app would end with the web view's page process. */
        override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
            if (view === webView) {
                close()
                onGone()
            }
            return true
        }
    }

    /**
     * A link that asks for a new window (`target=_blank`, `window.open`, X's
     * help and terms links): its address is read through a web view made for
     * that alone, and it opens in the browser, whatever its site; the page
     * and the flow stay in the sheet, and nothing is said. A window a script
     * opens without a tap is refused.
     */
    private inner class Chrome : SilentDialogs() {
        override fun onCreateWindow(view: WebView, isDialog: Boolean, isUserGesture: Boolean, resultMsg: android.os.Message): Boolean {
            if (ended || !isUserGesture) return false
            val transport = resultMsg.obj as? WebView.WebViewTransport ?: return false
            val probe = try {
                WebView(view.context)
            } catch (_: RuntimeException) {
                return false
            }
            probes += probe
            probe.settings.javaScriptEnabled = false
            var taken = false
            fun take(url: String?) {
                // window.open() first shows about:blank, then its address.
                if (taken || url == null || url.startsWith("about:")) return
                taken = true
                main.post {
                    probe.stopLoading()
                    probes.remove(probe)
                    probe.destroy()
                }
                val scheme = SessionWebView.scheme(url)
                if (!ended && (scheme == "http" || scheme == "https")) onLeave(url)
            }
            probe.webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(v: WebView, request: WebResourceRequest): Boolean {
                    take(request.url.toString())
                    return true
                }

                override fun onPageStarted(v: WebView, url: String?, favicon: android.graphics.Bitmap?) {
                    take(url)
                }
            }
            transport.webView = probe
            resultMsg.sendToTarget()
            return true
        }
    }

    /**
     * The flow reached its frontend page. Sign in with X reads the backend's
     * cookies first: the answer that sends the browser here also sets the
     * sign-in cookies, which the store may show a moment later, so it is read
     * until `remember_token` is there (up to 3 s, every 150 ms; the restore
     * landing, which comes without it, up to 3 reads). Then everything is
     * removed and the landing handed over.
     */
    private fun finish(url: String) {
        if (ended || finishing) return
        if (flow.kind != WebFlow.Kind.X_SIGN_IN) {
            close()
            onLanding(url, null)
            return
        }
        finishing = true
        val reads = if (org.loore.core.model.AccountDeletion.isRestoreLanding(url)) WebLoginRouting.RESTORE_READS else WebLoginRouting.SIGN_IN_READS
        readSignIn(url, reads)
    }

    private fun readSignIn(url: String, readsLeft: Int) {
        if (ended) return
        val header = runCatching { cookies().getCookie(environment.backendOrigin) }.getOrNull()
        if (!WebLoginRouting.holdsSignIn(header) && readsLeft > 1) {
            main.postDelayed({ readSignIn(url, readsLeft - 1) }, WebLoginRouting.READ_INTERVAL_MS)
            return
        }
        close()
        onLanding(url, header)
    }

    /** Ends the flow: the page stops, the cookies and storage go, the web view is destroyed. */
    override fun close() {
        if (ended) return
        ended = true
        loading.value = false
        val view = webView
        webView = null
        view?.stopLoading()
        probes.toList().forEach { runCatching { it.stopLoading(); it.destroy() } }
        probes.clear()
        // No web view on the phone: nothing was stored, and CookieManager would throw.
        val opened = markerContext
        runCatching { if (opened != null) WebViewData.clearAll(opened, cookies()) else WebViewData.clearAll(cookies()) }
        if (view != null) {
            view.clearHistory()
            view.clearCache(true)
            // Not inside the web view's own callback.
            main.post {
                (view.parent as? ViewGroup)?.removeView(view)
                view.destroy()
            }
        }
        context = null
    }
}

/**
 * A web flow or a signed-in page in a full-screen dialog (design §3.5; the
 * iPhone's `WebLoginSheet`, `CookieWebFlowSheet` and the authenticated
 * `WebPresentationView`): its title with a spinner while a page loads,
 * Cancel on the left for a flow, Done on the right for a page. System Back
 * goes back in the page's history, then closes as Cancel or Done.
 *
 * A flow calls [onLanding] once, with the frontend page it ended on and, for
 * Sign in with X, the backend's cookie header; Cancel and Done call [onClose].
 * The web view survives a rotation; the caller keeps whether the sheet shows.
 */
@Composable
fun WebFlowSheet(
    app: AppState,
    flow: WebFlow,
    onLanding: (url: String, cookieHeader: String?) -> Unit,
    onClose: () -> Unit,
) = WebFlowSheet(flow, app.environment, appCookies = { app.api.backendCookies() }, onLanding, onClose)

/** [WebFlowSheet] with the backend and the cookies to copy in given directly (the sign-in screen has no user yet). */
@Composable
fun WebFlowSheet(
    flow: WebFlow,
    environment: AppEnvironment,
    appCookies: () -> List<Cookie>,
    onLanding: (url: String, cookieHeader: String?) -> Unit,
    onClose: () -> Unit,
) {
    val c = Loore.colors
    val context = LocalContext.current
    val models = LocalSessionModels.current
    val key = "webflow/${flow.kind.name}"
    val session = remember(models, key) {
        val make = { WebFlowSession(flow, environment, appCookies) }
        when {
            models == null -> make()
            // An ended flow left under the key (its sheet kept showing): this is a new one.
            models.keep(key, make).ended -> models.drop(key).let { models.keep(key, make) }
            else -> models.keep(key, make)
        }
    }
    val currentLanding by rememberUpdatedState(onLanding)
    val currentClose by rememberUpdatedState(onClose)
    val currentContext by rememberUpdatedState(context)
    SideEffect {
        session.onLanding = { url, header ->
            models?.drop(key)
            currentLanding(url, header)
        }
        session.onLeave = { url -> openOutside(currentContext, WebPresentation(url, WebPresentation.Kind.BROWSER), c) }
        session.onGone = {
            models?.drop(key)
            currentClose()
        }
    }
    val close = {
        session.close()
        models?.drop(key)
        currentClose()
    }
    val loading by session.loading.collectAsState()
    val unavailable by session.unavailable.collectAsState()
    val leftToBrowser by session.leftToBrowser.collectAsState()
    val isPage = flow.kind == WebFlow.Kind.SESSION_PAGE

    Dialog(
        onDismissRequest = { if (!session.goBack()) close() },
        properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false, dismissOnClickOutside = false),
    ) {
        Column(Modifier.fillMaxSize().background(c.bgDeep).testTag("webflow")) {
            Row(
                Modifier
                    .fillMaxWidth()
                    .background(c.bgSurface)
                    .windowInsetsPadding(WindowInsets.statusBars)
                    .heightIn(min = 52.dp)
                    .padding(horizontal = 16.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(Modifier.weight(1f), contentAlignment = Alignment.CenterStart) {
                    if (!isPage) LooreButton(flow.closeTitle, onClick = close, kind = ButtonKind.LINK, modifier = Modifier.testTag("webflow.close"))
                }
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        flow.title,
                        style = LooreType.sans(15f),
                        color = c.textPrimary,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.semantics { heading() },
                    )
                    if (loading) CircularProgressIndicator(Modifier.size(14.dp).testTag("webflow.loading"), color = c.textMuted, strokeWidth = 1.5.dp)
                }
                Box(Modifier.weight(1f), contentAlignment = Alignment.CenterEnd) {
                    if (isPage) LooreButton(flow.closeTitle, onClick = close, kind = ButtonKind.LINK, modifier = Modifier.testTag("webflow.close"))
                }
            }
            HairlineDivider()
            val left = flow.leftMessage
            if (leftToBrowser && left != null) {
                Text(
                    left,
                    style = LooreType.sans(14.4f),
                    color = c.textSecondary,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.fillMaxWidth().background(c.bgSurface).padding(horizontal = 24.dp, vertical = 12.dp).testTag("webflow.leftToBrowser"),
                )
            }
            Box(Modifier.weight(1f).fillMaxWidth().navigationBarsPadding().imePadding()) {
                if (unavailable) {
                    Text(
                        "This phone's web view is not available right now. Please try again later.",
                        style = LooreType.sans(14.4f),
                        color = c.textSecondary,
                        textAlign = TextAlign.Center,
                        modifier = Modifier.align(Alignment.Center).padding(24.dp),
                    )
                } else {
                    AndroidView(
                        factory = { ctx -> session.attach(ctx).also { it.setBackgroundColor(c.bgDeep.toArgb()) } },
                        modifier = Modifier.fillMaxSize(),
                    )
                }
            }
        }
    }
}

/**
 * Connect X on Import's X Bookmarks card (`ImportView.swift`): the X
 * bookmarks connect (`<backend>/api/external/twitter/connect`) with the app's
 * sign-in, to its first frontend page (`/import?x_connect=ok|failed`). Show it
 * while the Import screen's kept state says so; [onLanding] gets that page's
 * URL (the iPhone ignores it), after which the card reads
 * `GET /api/external/twitter/status` again; [onClose] is Cancel.
 */
@Composable
fun XBookmarksConnectSheet(app: AppState, onLanding: (url: String) -> Unit, onClose: () -> Unit) {
    val flow = remember(app.environment) { WebFlow.xBookmarksConnect(app.environment) }
    WebFlowSheet(app, flow, onLanding = { url, _ -> onLanding(url) }, onClose = onClose)
}
