import java.util.Properties

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

val signing = Properties().apply {
    val file = rootProject.file("signing.properties")
    if (file.exists()) file.inputStream().use(::load)
}

android {
    namespace = "local.yttomp3"
    compileSdk = 36
    buildToolsVersion = "36.0.0"

    defaultConfig {
        applicationId = "local.yttomp3"
        minSdk = 26
        targetSdk = 36
        versionCode = 3
        versionName = "1.2"
        ndk {
            // Phones are arm64. For an emulator on a PC, build with -Pabi=x86_64.
            abiFilters += (findProperty("abi") ?: "arm64-v8a").toString()
        }
    }

    signingConfigs {
        create("release") {
            // Android only accepts an update that is signed with the same key, so keep this file.
            // Neither the key nor signing.properties, which has its password, belongs into Git.
            storeFile = rootProject.file("signing.keystore")
            storePassword = signing.getProperty("password")
            keyAlias = "yttomp3"
            keyPassword = signing.getProperty("password")
        }
    }

    buildTypes {
        release {
            signingConfig = signingConfigs["release"]
        }
    }

    packaging {
        // Unpack ffmpeg, ffprobe and qjs at installation. Android can't run them from inside the APK.
        jniLibs.useLegacyPackaging = true
        jniLibs.keepDebugSymbols += "**/*.so" // they are stripped already
    }
}

kotlin {
    jvmToolchain(21)
}

chaquopy {
    defaultConfig {
        version = "3.13"
        pip {
            // Everything needed is on PyPI, so Chaquopy's own server isn't asked.
            options("--index-url", "https://pypi.org/simple")
            install("yt-dlp==2026.12.12")
            install("yt-dlp-ejs==0.9.0")
            install("mutagen==1.48.1")
            install("requests==2.34.2")
            install("certifi==2026.11.20")
            install("urllib3==2.8.1")
            install("idna==3.22")
            install("charset-normalizer==3.5.3")
        }
    }
}

dependencies {
    implementation("androidx.activity:activity:1.13.1")
    implementation("androidx.core:core:1.18.0")
    implementation("androidx.webkit:webkit:1.18.0")
}
