package local.yttomp3

import android.app.Application

class App : Application() {
    override fun onCreate() {
        super.onCreate()
        Converter.start(this)
    }
}
