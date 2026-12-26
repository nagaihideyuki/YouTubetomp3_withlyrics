package local.yttomp3

import android.content.Context
import android.media.MediaScannerConnection
import android.net.ConnectivityManager
import android.net.Network
import android.os.Build
import android.os.Environment
import android.provider.MediaStore.Audio.Media
import android.util.Log
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.File
import java.util.concurrent.Callable
import java.util.concurrent.Executors
import java.util.concurrent.Future
import org.json.JSONObject

/** The Python side of the app: one queue, shared by the page, the share menu and the notification. */
object Converter {
    private const val TAG = "Converter"

    private val threads = Executors.newCachedThreadPool()
    private val connectionThread = Executors.newSingleThreadExecutor() // keeps "lost" and "back" in order
    internal lateinit var python: Future<PyObject> // converter.app.App

    /** Takes a second or two. Everything else waits for it on a background thread. */
    fun start(context: Context) {
        val network = context.getSystemService(ConnectivityManager::class.java)
        val isOnline = network.activeNetwork != null
        python = threads.submit(Callable {
            if (!Python.isStarted()) Python.start(AndroidPlatform(context))
            Python.getInstance().getModule("converter.app").callAttr(
                "start",
                context.packageManager.getPackageInfo(context.packageName, 0).versionName,
                context.filesDir.path,
                context.applicationInfo.nativeLibraryDir,
                @Suppress("DEPRECATION") // The Python side needs a path, which still works for an app's own music.
                Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_MUSIC).path,
                isOnline,
                Phone(context),
            )
        })
        network.registerDefaultNetworkCallback(object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) = connectionChanged(true)
            override fun onLost(network: Network) = connectionChanged(false)
        })
    }

    private fun connectionChanged(online: Boolean) = connectionThread.execute {
        runCatching { python.get().callAttr("set_online", online) }
    }

    /** Run one action of the Python side and pass on its JSON answer, both on a background thread. */
    fun call(action: String, data: String, answer: (String) -> Unit) = threads.execute {
        answer(
            try {
                python.get().callAttr("call", action, data).toString()
            } catch (error: Exception) {
                Log.e(TAG, "$action failed", error)
                JSONObject().put("error", "The app couldn’t start. ${error.cause ?: error}").toString()
            }
        )
    }

    fun inBackground(work: () -> Unit) = threads.execute { runCatching(work).onFailure { Log.e(TAG, "Failed", it) } }

    /** The user opened the app: a good moment to look for a newer yt-dlp. */
    fun opened() = inBackground { python.get().callAttr("opened") }

    /** What is being converted, as soon as it differs from the version `since`. Call it from a background thread. */
    fun batch(since: String = "", seconds: Double = 0.0): Batch {
        val batch = JSONObject(python.get().callAttr("batch", since, seconds).toString())
        return Batch(
            version = batch.getString("version"),
            running = batch.getBoolean("running"),
            online = batch.getBoolean("online"),
            total = batch.getInt("total"),
            ready = batch.getInt("ready"),
            failed = batch.getInt("failed"),
            percent = batch.getInt("percent"),
            now = batch.getString("now"),
        )
    }

    data class Batch(
        val version: String,
        val running: Boolean,
        val online: Boolean,
        val total: Int,
        val ready: Int,
        val failed: Int,
        val percent: Int,
        val now: String,
    )
}

/** What the Python side can ask of Android. */
class Phone(private val context: Context) {
    /** Have the music library read a new or changed song, or forget one that is gone. */
    @Suppress("unused") // called from Python
    fun fileChanged(path: String) {
        if (Build.VERSION.SDK_INT < 29 && !File(path).exists()) {
            // Before Android 10 the scanner skips missing files, and the old name would stay in the library.
            context.contentResolver.delete(Media.EXTERNAL_CONTENT_URI, "${Media.DATA}=?", arrayOf(path))
        } else {
            MediaScannerConnection.scanFile(context, arrayOf(path), arrayOf("audio/mpeg"), null)
        }
    }
}
