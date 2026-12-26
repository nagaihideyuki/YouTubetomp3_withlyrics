package local.yttomp3

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import kotlin.concurrent.thread

/**
 * Keeps the app running while songs are being converted, and shows how far it is.
 * The work itself happens on the Python side.
 */
class ConverterService : Service() {
    private val main = Handler(Looper.getMainLooper())
    private lateinit var notifications: NotificationManager
    private lateinit var awake: PowerManager.WakeLock
    private var lastStart = 0
    private var following = false

    @Volatile
    private var stopped = false

    override fun onCreate() {
        notifications = getSystemService(NotificationManager::class.java)
        notifications.createNotificationChannels(
            listOf(
                NotificationChannel(PROGRESS, getString(R.string.channel_progress), NotificationManager.IMPORTANCE_LOW),
                NotificationChannel(FINISHED, getString(R.string.channel_finished), NotificationManager.IMPORTANCE_DEFAULT),
            )
        )
        awake = getSystemService(PowerManager::class.java).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "$packageName:convert")
        awake.setReferenceCounted(false)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        lastStart = startId
        notifications.cancel(FINISHED_ID)
        ServiceCompat.startForeground(this, PROGRESS_ID, progress(null), ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        if (!following) follow()
        return START_NOT_STICKY // Opening the app picks up whatever was cut off.
    }

    private fun follow() {
        following = true
        thread(name = "notification") {
            var batch = Converter.batch()
            while (batch.running && !stopped) {
                notifications.notify(PROGRESS_ID, progress(batch))
                // Keep the processor on while there is work, but let it sleep while waiting for the internet.
                val isWorking = batch.online || batch.now.isNotEmpty()
                if (isWorking) awake.acquire(LONGEST_SONG_MS) else awake.release()
                Thread.sleep(1000) // Android ignores notifications that change much faster.
                batch = Converter.batch(since = batch.version, seconds = 30.0)
            }
            main.post { if (!stopped) finish(batch) }
        }
    }

    private fun finish(batch: Converter.Batch) {
        following = false
        // If more songs were started in the meantime, onStartCommand is about to run again.
        if (stopSelfResult(lastStart) && !MainActivity.isVisible && batch.total > 0) {
            notifications.notify(FINISHED_ID, finished(batch))
        }
    }

    override fun onTimeout(startId: Int, fgsType: Int) {
        // Android 15 ends this kind of service after six hours a day. Opening the app continues the queue.
        stopSelf()
    }

    override fun onDestroy() {
        stopped = true
        awake.release()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun progress(batch: Converter.Batch?): Notification =
        notification(PROGRESS)
            .setContentTitle(
                when {
                    batch == null || batch.now.isEmpty() && batch.online -> getString(R.string.converting)
                    !batch.online -> getString(R.string.waiting_for_internet)
                    else -> batch.now
                }
            )
            .setContentText(batch?.let { getString(R.string.progress, it.ready + it.failed, it.total) })
            .setProgress(100, batch?.percent ?: 0, batch == null)
            .setOngoing(true)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .build()

    private fun finished(batch: Converter.Batch): Notification {
        fun count(text: Int, number: Int) = resources.getQuantityString(text, number, number)
        val parts = listOfNotNull(
            batch.ready.takeIf { it > 0 }?.let { count(R.plurals.ready, it) },
            batch.failed.takeIf { it > 0 }?.let { count(R.plurals.failed, it) },
        )
        return notification(FINISHED)
            .setContentTitle(parts.first())
            .setContentText(parts.getOrNull(1) ?: getString(R.string.open_app))
            .setAutoCancel(true)
            .build()
    }

    private fun notification(channel: String) =
        NotificationCompat.Builder(this, channel)
            .setSmallIcon(R.drawable.notification)
            .setColor(getColor(R.color.sleeve))
            .setOnlyAlertOnce(true)
            .setContentIntent(
                PendingIntent.getActivity(
                    this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE
                )
            )

    companion object {
        private const val PROGRESS = "progress"
        private const val FINISHED = "finished"
        private const val PROGRESS_ID = 1
        private const val FINISHED_ID = 2
        private const val LONGEST_SONG_MS = 3 * 3_600_000L // Renewed with every bit of progress.

        /** Call this while the app is visible. Android refuses it from the background. */
        fun start(context: Context) {
            try {
                ContextCompat.startForegroundService(context, Intent(context, ConverterService::class.java))
            } catch (error: IllegalStateException) {
                Log.w("ConverterService", "Converting without a notification", error)
            }
        }
    }
}
