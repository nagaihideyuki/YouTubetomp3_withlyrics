package local.yttomp3

import android.Manifest.permission.POST_NOTIFICATIONS
import android.Manifest.permission.WRITE_EXTERNAL_STORAGE
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.ClipboardManager
import android.content.Intent
import android.content.pm.PackageManager.PERMISSION_GRANTED
import android.graphics.Color
import android.media.MediaScannerConnection
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.DocumentsContract
import android.view.View
import android.view.ViewGroup
import android.webkit.JavascriptInterface
import android.webkit.MimeTypeMap
import android.webkit.RenderProcessGoneDetail
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.SystemBarStyle
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts.OpenDocument
import androidx.activity.result.contract.ActivityResultContracts.RequestPermission
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.webkit.ProxyConfig
import androidx.webkit.ProxyController
import androidx.webkit.WebViewFeature
import java.io.File
import java.io.IOException
import org.json.JSONObject

/** Shows the page in assets/page and connects it to the Python side. */
class MainActivity : ComponentActivity() {
    private lateinit var web: WebView

    @Volatile
    private var insets = "{}"

    private val closeSheet = object : OnBackPressedCallback(false) {
        override fun handleOnBackPressed() = web.evaluateJavascript("closeSheet()", null)
    }

    private var afterPermission: (() -> Unit)? = null
    private val askPermission = registerForActivityResult(RequestPermission()) {
        afterPermission?.invoke()
        afterPermission = null
    }

    private var giveFile: ValueCallback<Array<Uri>>? = null
    private val chooseFile = registerForActivityResult(OpenDocument()) { file ->
        giveFile?.onReceiveValue(file?.let { arrayOf(it) })
        giveFile = null
    }

    @SuppressLint("SetJavaScriptEnabled") // It only ever shows the app's own page.
    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge(statusBarStyle = SystemBarStyle.dark(Color.TRANSPARENT))
        super.onCreate(savedInstanceState)
        keepOffline()
        web = WebView(this)
        web.setBackgroundColor(getColor(R.color.page))
        web.settings.javaScriptEnabled = true
        web.webViewClient = Page()
        web.webChromeClient = FileChooser()
        web.addJavascriptInterface(Bridge(), "Android")
        val frame = FrameLayout(this)
        frame.setBackgroundColor(getColor(R.color.page))
        frame.addView(web)
        setContentView(frame)
        followInsets(frame)
        onBackPressedDispatcher.addCallback(this, closeSheet)
        web.loadUrl("$ORIGIN/index.html")
    }

    /** The page needs nothing from the internet. Left alone, a WebView asks Google about the forms on it. */
    private fun keepOffline() {
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.PROXY_OVERRIDE)) return
        val nowhere = ProxyConfig.Builder().addProxyRule("127.0.0.1:9").removeImplicitRules().build()
        ProxyController.getInstance().setProxyOverride(nowhere, ContextCompat.getMainExecutor(this)) {}
    }

    override fun onStart() {
        super.onStart()
        isVisible = true
        Converter.opened()
        keepConverting()
    }

    override fun onStop() {
        isVisible = false
        super.onStop()
    }

    override fun onDestroy() {
        (web.parent as ViewGroup).removeView(web) // Android wants it out of the window before it ends.
        web.destroy()
        super.onDestroy()
    }

    /** If songs are being converted, continue when the user leaves the app. */
    private fun keepConverting() = Converter.inBackground {
        if (Converter.batch().running) runOnUiThread { if (isVisible) ConverterService.start(this) }
    }

    /**
     * The page draws behind the system bars, so tell it how much they cover. The keyboard makes it smaller instead.
     * That takes a frame around the page: a WebView ignores its own padding.
     */
    private fun followInsets(frame: View) = ViewCompat.setOnApplyWindowInsetsListener(frame) { _, all ->
        val bars = all.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
        val keyboard = all.getInsets(WindowInsetsCompat.Type.ime()).bottom
        frame.setPadding(0, 0, 0, keyboard)
        fun pixels(size: Int) = Math.round(size / resources.displayMetrics.density)
        insets = JSONObject()
            .put("top", pixels(bars.top))
            .put("right", pixels(bars.right))
            .put("bottom", if (keyboard > 0) 0 else pixels(bars.bottom))
            .put("left", pixels(bars.left))
            .toString()
        web.evaluateJavascript("window.setInsets?.($insets)", null)
        WindowInsetsCompat.CONSUMED
    }

    /** What Android only allows after asking the user. It depends on the Android version. */
    private fun permissionFor(action: String, data: String): String? {
        val savesFiles = action in STARTS_CONVERTING || action in CHANGES_SONG || JSONObject(data).has("folder")
        return when {
            Build.VERSION.SDK_INT <= 29 && savesFiles -> WRITE_EXTERNAL_STORAGE
            Build.VERSION.SDK_INT >= 33 && action in STARTS_CONVERTING -> POST_NOTIFICATIONS
            else -> null
        }
    }

    /** Ask for a permission, then continue whatever the answer was. */
    private fun ask(permission: String, then: () -> Unit) {
        afterPermission = then
        askPermission.launch(permission)
    }

    private fun isGranted(permission: String) = checkSelfPermission(permission) == PERMISSION_GRANTED

    private fun open(intent: Intent, otherwise: String) =
        try {
            startActivity(intent)
        } catch (_: ActivityNotFoundException) {
            toast(otherwise)
        } catch (_: SecurityException) {
            toast(otherwise)
        }

    private fun toast(text: String) = Toast.makeText(this, text, Toast.LENGTH_LONG).show()

    /** What the page can ask for. Android calls these on a background thread. */
    private inner class Bridge {
        @JavascriptInterface
        fun call(id: Int, action: String, data: String) {
            val permission = permissionFor(action, data)
            if (permission == null || isGranted(permission)) return pass(id, action, data)
            runOnUiThread {
                ask(permission) {
                    // Songs can be converted without a notification, but not without a place to save them.
                    if (permission == WRITE_EXTERNAL_STORAGE && !isGranted(permission)) {
                        answer(id, JSONObject().put("error", getString(R.string.storage_denied)).toString())
                    } else {
                        pass(id, action, data)
                    }
                }
            }
        }

        private fun pass(id: Int, action: String, data: String) = Converter.call(action, data) { answer ->
            answer(id, answer)
            if (action in STARTS_CONVERTING) keepConverting()
        }

        private fun answer(id: Int, json: String) = runOnUiThread {
            if (!isDestroyed) web.evaluateJavascript("answer($id, $json)", null)
        }

        @JavascriptInterface
        fun insets() = insets

        @JavascriptInterface
        fun sheetOpened(isOpen: Boolean) = runOnUiThread { closeSheet.isEnabled = isOpen }

        @JavascriptInterface
        fun clipboard(): String {
            val clip = getSystemService(ClipboardManager::class.java).primaryClip ?: return ""
            return (0 until clip.itemCount).joinToString("\n") { clip.getItemAt(it).coerceToText(this@MainActivity) }
        }

        /** Play a song in the user's music player. */
        @JavascriptInterface
        fun play(path: String) =
            MediaScannerConnection.scanFile(applicationContext, arrayOf(path), arrayOf("audio/mpeg")) { _, uri: Uri? ->
                runOnUiThread {
                    if (uri == null || !File(path).exists()) {
                        toast(getString(R.string.song_gone))
                    } else {
                        val view = Intent(Intent.ACTION_VIEW).setDataAndType(uri, "audio/mpeg")
                        open(view.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), getString(R.string.no_player))
                    }
                }
            }

        /** Show a folder such as "Music/YouTube" in the phone's file manager. */
        @JavascriptInterface
        fun openFolder(folder: String) = runOnUiThread {
            val uri = DocumentsContract.buildDocumentUri("com.android.externalstorage.documents", "primary:$folder")
            val view = Intent(Intent.ACTION_VIEW).setDataAndType(uri, DocumentsContract.Document.MIME_TYPE_DIR)
            open(view, getString(R.string.no_file_manager, folder))
        }
    }

    /** Serves the page and the covers from the phone. Nothing on it comes from the internet. */
    private inner class Page : WebViewClient() {
        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse {
            val path = request.url.path.orEmpty().trimStart('/')
            return try {
                if (!request.url.toString().startsWith("$ORIGIN/")) throw IOException("Not part of the page")
                val cover = COVER.matchEntire(path)?.groupValues?.get(1)
                val content = if (cover != null) File(filesDir, "tracks/$cover/picture.jpg").inputStream() else assets.open("page/$path")
                val type = MimeTypeMap.getSingleton().getMimeTypeFromExtension(path.substringAfterLast('.')) ?: "font/woff2"
                WebResourceResponse(type, "utf-8", content)
            } catch (_: IOException) {
                WebResourceResponse("text/plain", "utf-8", 404, "Not found", emptyMap(), null)
            }
        }

        /** Links lead to YouTube. Open them in its app or in the browser. */
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            open(Intent(Intent.ACTION_VIEW, request.url), getString(R.string.no_browser))
            return true
        }

        /** When memory is short, Android stops the page but not the app. Converting goes on, so show it again. */
        override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
            recreate()
            return true
        }
    }

    /** The page opens a lyrics file. Android has no type for .lrc, so offer every file. */
    private inner class FileChooser : WebChromeClient() {
        override fun onShowFileChooser(
            view: WebView,
            callback: ValueCallback<Array<Uri>>,
            params: FileChooserParams,
        ): Boolean {
            giveFile = callback
            try {
                chooseFile.launch(arrayOf("*/*"))
            } catch (_: ActivityNotFoundException) {
                giveFile = null
                callback.onReceiveValue(null)
                toast(getString(R.string.no_file_chooser))
            }
            return true
        }
    }

    companion object {
        // Reserved by Android for pages inside an app, so no website can have it.
        private const val ORIGIN = "https://appassets.androidplatform.net"
        private val COVER = Regex("covers/([0-9a-f]+)\\.jpg")
        private val STARTS_CONVERTING = setOf("start", "retry")
        private val CHANGES_SONG = setOf("edit", "save_lyrics")

        var isVisible = false
            private set
    }
}
