# NodeDesk for Android (APK)

A thin WebView shell around the NodeDesk web app (`apps/web`). On first launch it
asks for the address of your NodeDesk server, saves it on the device, and loads
the web app full-screen. No third-party libraries — it builds with the raw
Android SDK tools, so no Gradle is needed.

## What it does

- First screen: enter your server address (e.g. `https://nodedesk.yourdomain.com`)
  → saved in SharedPreferences → loaded in a WebView.
- JavaScript + DOM storage on (the web app needs them), cookies accepted.
- `<input type="file">` works: invoice PDFs/photos can be picked from the device
  (`onShowFileChooser`).
- Downloads (invoice CSV export) open in the system browser.
- Links to other hosts open in the system browser.
- Back button navigates the web app's history.

## Build it yourself

Needs JDK 17 and the Android SDK with `platforms;android-34` and
`build-tools;34.0.0`.

```bash
export JAVA_HOME=/path/to/jdk-17
export ANDROID_HOME=/path/to/android-sdk
cd apps/android
bash build.sh
# → build/NodeDesk-debug.apk
```

`build.sh` runs the raw toolchain: `aapt2 compile` → `aapt2 link` → `javac` →
`d8` → `zipalign` → `apksigner`. It creates a debug keystore on first run.

## Install on a phone

```bash
adb install build/NodeDesk-debug.apk
```

or copy the APK to the phone and open it (allow "install unknown apps").

## Honest notes

- The APK is signed with a **debug** key (password `android`). For the Play
  Store, replace it with your own keystore and rebuild.
- `usesCleartextTraffic="true"` is on so an `http://` LAN address works during
  setup; use `https://` for anything real.
- It is a shell: everything you see is the Next.js app, so a change to the web
  app needs no new APK. The APK only needs rebuilding to change the shell.
- Not tested on a physical device in the build sandbox — it was compiled,
  aligned, signed and verified with `apksigner`/`aapt2 dump badging` only.
