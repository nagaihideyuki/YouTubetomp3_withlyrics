#!/bin/bash
# Builds the programs the app runs on the phone: ffmpeg, ffprobe and qjs (a JavaScript engine for yt-dlp).
# They only contain what the app needs. The result goes to app/src/main/jniLibs, named like
# libraries, because Android only allows an app to run programs from its library folder.
#
#   ANDROID_NDK=/path/to/ndk native/build.sh [arm64-v8a] [x86_64]
set -euo pipefail

: "${ANDROID_NDK:?Set ANDROID_NDK to the folder of the Android NDK, version 28 or newer}"
here=$(cd "$(dirname "$0")" && pwd)
work=${BUILD_DIR:-$here/build}
jobs=${JOBS:-$(nproc)}
api=26
bin=$ANDROID_NDK/toolchains/llvm/prebuilt/linux-x86_64/bin
abis=("$@")
[ ${#abis[@]} -gt 0 ] || abis=(arm64-v8a x86_64)

# What ffmpeg can do. Everything else is left out, which keeps it at 5 MB instead of 80.
declare -A parts=(
  [protocol]="file pipe"
  [demuxer]="matroska mov mp3 ogg aac flac wav mpegts image2 image2pipe image_webp_pipe image_jpeg_pipe mjpeg"
  [muxer]="mp3 mp4 ipod mov adts ogg wav image2 image2pipe mjpeg null"
  [decoder]="opus vorbis aac mp3float flac ac3 eac3 pcm_s16le webp vp8 mjpeg"
  [encoder]="libmp3lame pcm_s16le mjpeg wrapped_avframe"
  [parser]="opus vorbis aac mpegaudio flac ac3 webp vp8 mjpeg"
  [bsf]="aac_adtstoasc extract_extradata null"
  [filter]="aresample aformat anull crop cropdetect format loop null scale"
)

ubuntu=https://archive.ubuntu.com/ubuntu/pool
mkdir -p "$work"

download() { # file, sha256, address
  [ -f "$work/$1" ] || curl -fsSL "$3" -o "$work/$1"
  echo "$2  $work/$1" | sha256sum --check --quiet
}
download ffmpeg.tar.xz 464beb5e7bf0c311e68b45ae2f04e9cc2af88851abb4082231742a74d97b524c "$ubuntu/universe/f/ffmpeg/ffmpeg_8.1.2.orig.tar.xz"
download lame.tar.gz ddfe36cab873794038ae2c1210557ad34857a4b6bdc515785d1da9e175b1da1e "$ubuntu/main/l/lame/lame_3.100.orig.tar.gz"
[ -d "$work/quickjs" ] || git clone -q --depth 1 -b v0.19.0 https://github.com/quickjs-ng/quickjs "$work/quickjs"
[ "$(git -C "$work/quickjs" rev-parse HEAD)" = 1be9d97be830a174ac53ff64fa3d819d264c62df ] || { echo "Unexpected QuickJS commit"; exit 1; }

build() {
  local abi=$1 arch target
  case $abi in
    arm64-v8a) arch=aarch64 target=aarch64-linux-android ;;
    x86_64) arch=x86_64 target=x86_64-linux-android ;;
    *) echo "Unknown ABI $abi"; exit 1 ;;
  esac
  local out=$work/$abi cc=$bin/$target$api-clang
  mkdir -p "$out"/{lame,ffmpeg,quickjs,prefix}

  # LAME, the MP3 encoder
  if [ ! -f "$out/prefix/lib/libmp3lame.a" ]; then
    tar xf "$work/lame.tar.gz" -C "$out/lame" --strip-components 1
    cp /usr/share/misc/config.{sub,guess} "$out/lame/" # the ones from 2017 don't know Android
    (cd "$out/lame" && ./configure --quiet --host="$target" --prefix="$out/prefix" --disable-shared --disable-frontend \
      --disable-decoder --disable-gtktest CC="$cc" AR="$bin/llvm-ar" RANLIB="$bin/llvm-ranlib" CFLAGS="-O3 -fPIC -w" \
      && make -s -j"$jobs" && make -s install)
  fi

  # ffmpeg: read what YouTube serves, write MP3 and JPEG
  tar xf "$work/ffmpeg.tar.xz" -C "$out/ffmpeg" --strip-components 1 --skip-old-files
  (
    cd "$out/ffmpeg"
    options=(
      --prefix="$out/prefix" --enable-cross-compile --target-os=android --arch="$arch" --cc="$cc" --cxx="$cc++"
      --ar="$bin/llvm-ar" --ranlib="$bin/llvm-ranlib" --nm="$bin/llvm-nm" --strip="$bin/llvm-strip" --pkg-config=false
      --disable-everything --disable-autodetect --disable-network --disable-doc --disable-debug --disable-ffplay
      --disable-avdevice --enable-pic
      --enable-gpl # for the cropdetect filter
      --enable-libmp3lame --extra-cflags="-I$out/prefix/include"
      --extra-ldflags="-L$out/prefix/lib -Wl,-z,max-page-size=16384"
    )
    for kind in "${!parts[@]}"; do
      for name in ${parts[$kind]}; do options+=("--enable-$kind=$name"); done
    done
    ./configure "${options[@]}"
    # configure quietly leaves out what it can't build. Don't let that go unnoticed.
    for kind in "${!parts[@]}"; do
      for name in ${parts[$kind]}; do
        grep -qi "^#define CONFIG_${name}_$kind 1$" config_components.h || { echo "Missing in ffmpeg: $kind $name"; exit 1; }
      done
    done
    make -s -j"$jobs" ffmpeg ffprobe
  )

  # QuickJS
  cmake -S "$work/quickjs" -B "$out/quickjs" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_TOOLCHAIN_FILE="$ANDROID_NDK/build/cmake/android.toolchain.cmake" -DANDROID_ABI="$abi" -DANDROID_PLATFORM="android-$api" > /dev/null
  cmake --build "$out/quickjs" -j "$jobs" --target qjs_exe > /dev/null

  local libs=$here/../app/src/main/jniLibs/$abi
  mkdir -p "$libs"
  "$bin/llvm-strip" "$out/ffmpeg/ffmpeg" -o "$libs/libffmpeg.so"
  "$bin/llvm-strip" "$out/ffmpeg/ffprobe" -o "$libs/libffprobe.so"
  "$bin/llvm-strip" "$out/quickjs/qjs" -o "$libs/libqjs.so"
  ls -la "$libs"
}

for abi in "${abis[@]}"; do build "$abi"; done
