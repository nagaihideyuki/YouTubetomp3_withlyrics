# YT to MP3 for Android

Turns a list of YouTube links into tagged MP3s, entirely on the phone. No server, no account, no zip files.

[yt-dlp](https://github.com/yt-dlp/yt-dlp) downloads the best audio stream, ffmpeg converts it, and each song is saved with
its title, artist, cover art and lyrics in `Music/YouTube`, where music players find it by themselves.

## Install

You need Android 8 or newer on a 64-bit phone.

1. Download [yt-to-mp3-1.3.apk](../yt-to-mp3-1.3.apk) on the phone and tap it.
2. Android asks whether the app you opened it with, such as Files or Chrome, may install apps. Allow it.
3. If a warning says the app is unknown, look for “More details” and “Install anyway”.

If the installation is still blocked:

- **Samsung:** turn off Auto Blocker under Settings, Security and privacy, while you install.
- **From January 2027:** Google gradually starts to check who made an app, country by country, in the end also for APKs
  you install yourself. This app isn’t registered with Google. You then first have to allow apps from unverified
  developers in Android’s developer options, once, which includes a restart and a day of waiting.
  [Google explains it here](https://developer.android.com/developer-verification).

## Use

- **Add links:** copy them and tap Paste. One per line is best, but any text works. Blank lines and duplicates are skipped,
  and anything that isn’t a YouTube video is listed with the reason.
- **Or share them:** in YouTube or YouTube Music, tap Share, then YT to MP3. You stay where you are.
- **Fix names:** tap a song to change its title and artist, before or after converting.
- **Convert:** you can leave the app meanwhile. A notification shows the progress.
- **Fix lyrics:** tap the badge under a song to read, change or replace its lyrics, before or after converting. See below.
- **Settings** has the quality (128, 192 or 320 kbps), the folder, and whether to add lyrics, clean up titles and crop
  covers.

Clearing the list never deletes an MP3.

## Lyrics

The badge under each song says which lyrics are in its MP3. The app asks these sources one after the other. It takes the
first synced lyrics it gets, and plain ones only if nobody has synced ones:

| Badge | Where they come from |
|---|---|
| Synced (LRCLIB) | [LRCLIB](https://lrclib.net), a free collection that anyone can add to |
| Synced (YouTube) | The captions somebody wrote for the video, in the language of the song |
| Synced (NetEase) | [NetEase](https://music.163.com), a music service from China that also has many songs from elsewhere |
| Synced (KuGou) | [KuGou](https://www.kugou.com), another one, with other songs |
| Plain (LRCLIB), Plain (NetEase), Plain (KuGou) | One of these three has the words, but nobody has times that fit this video |
| Plain (lyrics.ovh) | [lyrics.ovh](https://lyrics.ovh), which looks at other lyrics websites. It never has times, and doesn’t say which song it found, so check the words |
| No Lyrics | Nobody has them, or you skipped them |
| Manual | You |

A song without lyrics is converted all the same. Tap its badge to search again, to paste lyrics, or to open an `.lrc` file
from the phone. Saving puts them into the finished MP3 without downloading the song again. Plain lyrics can be replaced by
synced ones in the same way. For songs from an older version of this app, Search often finds some.

- **Times only fit the same recording.** A music video can have an intro that the album version lacks. The app takes times
  only from a version that is about as long as the video: at most 5 seconds longer or shorter on LRCLIB, 2.5 seconds on
  NetEase and KuGou. It doesn’t take them from a live version, remix or cover of the song.
- **Some times are wrong all the same,** because nobody checks them. In a test with 183 songs, those from NetEase and KuGou
  were less than 2 seconds away from LRCLIB’s for 168.
- **If all lines come too early or too late,** add a line such as `[offset:-2500]` at the top and save. The app then moves
  all of them, here to 2.5 seconds later. Without the minus they come earlier.
- **YouTube’s automatic captions** are off, because they are often wrong. Turn them on in Settings as a last resort.
- **NetEase, KuGou and lyrics.ovh** take about 10 seconds for a song that none of them has, and never more than 8 each.
  One that fails twice in a row, or says that it gets too many requests, isn’t asked for the next 5 minutes. So the list
  always goes on. Search asks them all again.
- **The right song** is found by title and artist. NetEase and KuGou often write an artist in other letters, such as
  宋冬野 for “Song Dongye”. Then the title and the length must be the same, and a note above the lyrics tells you to check
  the words. lyrics.ovh can only compare Latin letters, so it isn’t asked for other songs.
- **Lyrics from these websites are cleaned up:** HTML, extra blank lines, the names of composers and the like, and notices
  such as “12 Contributors” or “Embed” go. Letters of all languages stay.
- **In the MP3** synced lyrics are saved twice, in UTF-8: as LRC text (`USLT`) and as timed lines (`SYLT`). Whether they
  scroll along depends on your music player. Plain ones are only saved as `USLT`, so no player tries to scroll them.

## Good to know

- **YouTube changes often**, and then only a newer yt-dlp keeps working. The app looks for one when you open it, at most
  twice a day. If songs start failing, tap Update in Settings.
- **After many downloads** YouTube may suspect a bot and refuse for a while. Wait an hour or two, or switch between Wi-Fi
  and mobile data.
- **The first song takes longer**, because the phone has to work through YouTube’s player script. The result is kept until
  YouTube changes it, usually for a few days.
- **Offline**, songs wait and continue by themselves.
- **What it connects to:** YouTube, and PyPI for new versions of yt-dlp (`pypi.org`, and `files.pythonhosted.org` for the
  file itself). For lyrics, LRCLIB (`lrclib.net`) gets the title, artist and length of each song. If neither LRCLIB nor the
  video has synced ones, NetEase (`music.163.com`) gets the title and artist. If it has none either, so does KuGou
  (`mobileservice.kugou.com`, `lyrics.kugou.com`). Both are in China. If nobody has the words by then, lyrics.ovh
  (`api.lyrics.ovh`) is the last one. Nothing else. With “Auto-embed synced lyrics” off, all four are only asked when you
  tap Search.
- Age-restricted, private and members-only videos don’t work, because they need an account.

## Build it yourself

You need JDK 21, Python 3.13, and the Android SDK with platform 36 and build tools 36.0.0. `ANDROID_HOME` has to name the
SDK’s folder.

First build ffmpeg, ffprobe and QuickJS, which aren’t in this repository. That needs Linux, the Android NDK 28 or newer,
CMake, Ninja, Make and the package `autotools-dev`:

```bash
ANDROID_NDK=/path/to/ndk native/build.sh
```

Then put your signing key into this folder, as described below, and build the app:

```bash
./gradlew :app:assembleRelease
```

The APK ends up in `app/build/outputs/apk/release`. For an emulator on a PC, add `-Pabi=x86_64`.

**The signing key** is `signing.keystore`. It isn’t in this repository, and neither is its password, which belongs into
a file named `signing.properties` next to it, as the line `password=…`. Git ignores both. Android only installs an
update over the app if it is signed with the same key, so keep the file somewhere safe, and never pass it on. Raise
`versionCode` in `app/build.gradle.kts` for every update. If the key is lost, make a new one and uninstall the old app
first. The MP3s stay.

```bash
keytool -genkeypair -keystore signing.keystore -alias yttomp3 -keyalg RSA -keysize 4096 -validity 36500 -dname "CN=YT to MP3"
```

**Tests** run on a PC with ffmpeg against a small server that plays YouTube and the lyrics websites:

```bash
pip install "yt-dlp[default]" pytest
```

```bash
python -m pytest
```

### What is where

| Folder | Contents |
|---|---|
| `app/src/main/python/converter` | The converter: reading links, the queue, yt-dlp, lyrics, tags, saving |
| `app/src/main/assets/page` | The screen, as a web page inside the app |
| `app/src/main/kotlin` | The Android side: window, share menu, notification |
| `app/src/main/jniLibs` | ffmpeg, ffprobe and QuickJS, built by `native/build.sh` |
| `app/src/debug` | Only in debug builds: lets the app use the fake websites of the tests |
| `tests` | The tests, and the server with the fake websites |

## Licences

The app contains ffmpeg with LAME (GPL), mutagen (GPL), QuickJS-ng (MIT), yt-dlp (Unlicense), yt-dlp-ejs with Meriyah and
Astring (ISC and MIT), Python (PSF), OpenSSL, Requests, Kotlin, AndroidX and a table of Chinese characters from OpenCC
(Apache 2.0), certifi (MPL 2.0), urllib3, Chaquopy and charset-normalizer (MIT), idna (BSD), and the Archivo typeface (OFL).

For your own use there is nothing to do. If you give the APK to someone else, the GPL requires that they can also get this
folder, without your signing key. `native/build.sh` fetches the exact ffmpeg and LAME sources.
