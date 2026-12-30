#!/usr/bin/env bash
# Build the NodeDesk Android APK with the raw Android SDK tools (no Gradle).
#
# Needs: JDK 17 (JAVA_HOME) and the Android SDK (ANDROID_HOME) with
#   platforms;android-34  and  build-tools;34.0.0
#
#   ./build.sh            → build/NodeDesk-debug.apk (signed with a debug key)
#
# The APK is a WebView shell around apps/web; it has no third-party libraries.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"

: "${JAVA_HOME:?set JAVA_HOME to a JDK 17}"
: "${ANDROID_HOME:?set ANDROID_HOME to an Android SDK}"
export PATH="$JAVA_HOME/bin:$PATH"
BT="$ANDROID_HOME/build-tools/34.0.0"
PLATFORM="$ANDROID_HOME/platforms/android-34/android.jar"

OUT=build
rm -rf "$OUT"
mkdir -p "$OUT/gen" "$OUT/classes" "$OUT/dex"

echo "→ aapt2 compile"
"$BT/aapt2" compile --dir res -o "$OUT/res.zip"

echo "→ aapt2 link"
"$BT/aapt2" link -o "$OUT/base.apk" -I "$PLATFORM" \
  --manifest AndroidManifest.xml \
  --java "$OUT/gen" --min-sdk-version 24 --target-sdk-version 34 \
  "$OUT/res.zip"

echo "→ javac"
find java "$OUT/gen" -name "*.java" > "$OUT/sources.txt"
"$JAVA_HOME/bin/javac" -source 8 -target 8 -nowarn \
  -classpath "$PLATFORM" -d "$OUT/classes" @"$OUT/sources.txt"

echo "→ d8 (dex)"
"$BT/d8" -JXmx512M --lib "$PLATFORM" --min-api 24 --output "$OUT/dex" \
  $(find "$OUT/classes" -name "*.class")

echo "→ package + align"
cp "$OUT/base.apk" "$OUT/unsigned.apk"
(cd "$OUT/dex" && zip -q -j ../unsigned.apk classes.dex)
"$BT/zipalign" -f 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"

echo "→ sign"
if [ ! -f "$OUT/debug.keystore" ]; then
  "$JAVA_HOME/bin/keytool" -genkeypair -keystore "$OUT/debug.keystore" -alias nodedesk \
    -keyalg RSA -keysize 2048 -validity 10000 \
    -storepass android -keypass android -dname "CN=NodeDesk, O=NodeDesk, C=IN" >/dev/null
fi
"$BT/apksigner" sign --ks "$OUT/debug.keystore" --ks-pass pass:android --key-pass pass:android \
  --out "$OUT/NodeDesk-debug.apk" "$OUT/aligned.apk"

echo "→ verify"
"$BT/apksigner" verify --print-certs "$OUT/NodeDesk-debug.apk" | head -4
ls -la "$OUT/NodeDesk-debug.apk"
echo "OK: $HERE/$OUT/NodeDesk-debug.apk"
