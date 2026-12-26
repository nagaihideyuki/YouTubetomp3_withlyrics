package local.yttomp3

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.widget.Toast
import androidx.core.content.ContextCompat
import org.json.JSONObject

/** Receives a link from the share menu and adds it to the list. All there is to see is a short message. */
class ShareActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val text = intent.getStringExtra(Intent.EXTRA_TEXT).orEmpty()
        val app = applicationContext
        Converter.call("add", JSONObject().put("text", text).toString()) { answer ->
            ContextCompat.getMainExecutor(app).execute {
                Toast.makeText(app, describe(JSONObject(answer)), Toast.LENGTH_LONG).show()
                finish()
            }
        }
        // Being in front keeps Android from slowing the app down, but don't block the screen for long.
        Handler(Looper.getMainLooper()).postDelayed({ finish() }, 5000)
    }

    private fun describe(answer: JSONObject): String {
        val result = answer.optJSONObject("result") ?: return answer.getString("error")
        val waiting = result.getInt("waiting")
        return when {
            result.getInt("added") > 0 -> resources.getQuantityString(R.plurals.shared, waiting, waiting)
            result.getInt("duplicates") > 0 -> getString(R.string.already_listed)
            else -> result.getJSONArray("rejected").optJSONObject(0)?.getString("reason") ?: getString(R.string.no_link)
        }
    }
}
