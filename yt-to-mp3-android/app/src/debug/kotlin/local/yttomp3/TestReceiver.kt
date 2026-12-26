package local.yttomp3

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.chaquo.python.Python

/**
 * Only in the debug build: ask the server in tests/fake_youtube.py instead of the real YouTube and LRCLIB,
 * or reach the real ones through a proxy.
 *
 *     adb reverse tcp:8200 tcp:8200
 *     adb shell am broadcast -n local.yttomp3/.TestReceiver --es fake http://127.0.0.1:8200
 */
class TestReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) = Converter.inBackground {
        val app = Converter.python.get()
        val tools = Python.getInstance().getModule("converter_debug")
        intent.getStringExtra("fake")?.let { tools.callAttr("use_fake_youtube", app, it) }
        intent.getStringExtra("proxy")?.let { tools.callAttr("use_proxy", it) }
    }
}
