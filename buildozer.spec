[app]
title = Video Downloader
package.name = videodownloader
package.domain = org.vdl

source.dir = .
source.include_exts = py,png,jpg,kv,atlas,xml
source.exclude_dirs = bin, .buildozer, __pycache__, downloads
version = 1.0.0

# yt-dlp murni Python (di-install via pip oleh p4a). Tanpa ffmpeg.
requirements = python3,kivy==2.3.0,pyjnius,android,yt-dlp,requests,urllib3,chardet,idna,certifi,openssl

orientation = portrait
fullscreen = 0

# ---- Android ----
android.permissions = INTERNET,READ_EXTERNAL_STORAGE,WRITE_EXTERNAL_STORAGE,MANAGE_EXTERNAL_STORAGE

android.api = 33
android.minapi = 24
android.ndk = 25b
android.ndk_api = 24
android.archs = arm64-v8a, armeabi-v7a
android.accept_sdk_license = True

# Muncul di menu Share (ACTION_SEND text/plain)
android.manifest.intent_filters = intent_filter.xml
# Share saat app sudah terbuka -> onNewIntent, bukan instance baru
android.manifest.launch_mode = singleTask

android.allow_backup = True
android.logcat_filters = *:S python:D

[buildozer]
log_level = 2
warn_on_root = 1
