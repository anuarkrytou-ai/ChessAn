[app]

# Android-порт ChessAn (Buildozer + python-for-android + pygame-ce).
# Windows-версия собирается отдельно (PyInstaller) и этот файл не использует.
title = ChessAn
package.name = chessan
package.domain = org.chessan

source.dir = .
source.include_exts = py,png,jpg,jpeg,ttf,ico,pem,txt,wav
source.exclude_dirs = .buildozer,bin,build,dist,installer,stockfish,lib,p4a-recipes,__pycache__,chess/__pycache__
source.exclude_patterns = *.pyc,*.pyo,snake.py,install_stockfish.py,_probe3.py,README.md,LICENSE*

version = 1.1.0
requirements = python3,pygame-ce,android

orientation = landscape
fullscreen = 1

icon.filename = %(source.dir)s/assets/android_icon.png
presplash.filename = %(source.dir)s/assets/presplash.png
presplash_color = #0d0f16

# Локальный рецепт pygame-ce 2.5.8 (Setup для Android SDL2 = модули из meson.build).
p4a.local_recipes = ./p4a-recipes

android.archs = arm64-v8a
android.api = 35
android.minapi = 24
android.ndk_api = 24
android.accept_sdk_license = True
android.allow_backup = False
android.release_artifact = apk
android.version_code = 2
# INTERNET — «Угадай Эло» и проверка обновлений на GitHub; REQUEST_INSTALL_PACKAGES — установка APK обновления.
android.permissions = INTERNET, REQUEST_INSTALL_PACKAGES
# Официальный Stockfish 19 для Android ARM64 кладётся в lib/arm64-v8a APK.
android.add_libs_arm64_v8a = lib/arm64-v8a/libstockfish.so
android.logcat_filters = *:S python:D

[buildozer]
log_level = 2
warn_on_root = 0
