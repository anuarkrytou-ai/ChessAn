import base64
import io
import json
import math
import os
import queue
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import wave

import chess
import chess.engine
import chess.pgn
import pygame


# --- Платформа: Windows/Linux (desktop) или Android (python-for-android) ---
def _detect_android():
    """Android определяется по среде python-for-android; CHESSAN_FORCE_ANDROID=1/0
    позволяет принудительно включить/выключить мобильный режим (для тестов)."""
    forced = os.environ.get("CHESSAN_FORCE_ANDROID", "").strip().lower()
    if forced in ("1", "true", "yes", "on"):
        return True
    if forced in ("0", "false", "no", "off"):
        return False
    if sys.platform == "android":
        return True
    return any(k in os.environ for k in ("ANDROID_ARGUMENT", "ANDROID_PRIVATE", "ANDROID_UNPACK"))


IS_ANDROID = _detect_android()

# --- Версия приложения и обновления через GitHub Releases ---
APP_VERSION = "1.3.0"
GITHUB_REPO_DEFAULT = "anuarkrytou-ai/ChessAn"   # CHESSAN_UPDATE_REPO=<owner>/<repo> переопределяет
UPDATE_API_BASE_DEFAULT = "https://api.github.com"
UPDATE_CHECK_TIMEOUT = 9.0
UPDATE_RECHECK_INTERVAL = 3 * 3600   # фоновая перепроверка релиза, сек
UPDATE_USER_AGENT = f"ChessAn/{APP_VERSION}"

# --- Окно ---
CELL = 80
BOARD = CELL * 8
MARGIN = 54          # отступ доски сверху (над доской — плашка соперника)
BOARD_X = 66         # левый край доски (слева шкала оценки и цифры)
BAR_X = 10
BAR_W = 36
PANEL_X = BOARD_X + BOARD + 20
PANEL_W = 380
WIDTH = PANEL_X + PANEL_W + 20
HEIGHT = 768
FPS = 60              # 60 кадров/с: плавные анимации, перетаскивание и отклик мыши
DUEL_DELAY = 0.35    # пауза между ходами в дуэли Stockfish vs Stockfish
ANIM_TIME = 0.16     # длительность плавного скольжения фигуры при ходе

# Логический размер кадра. На десктопе совпадает с зоной приложения (WIDTH×HEIGHT),
# на Android окно шире (SCALED): игровая зона остаётся слева 0..WIDTH, а справа
# появляется свободная зона под тач-панель и экранную клавиатуру (см. main()).
VIEW_W = WIDTH
VIEW_H = HEIGHT
TOUCH_PANEL_W = 148  # минимальная ширина правой тач-панели на Android


class FramePacer:
    """Точный ограничитель кадров (FPS) по монотонному таймеру.

    pygame.time.Clock.tick(60) на Windows просыпается с задержкой и вместо 60
    выдаёт 35–45 FPS, а time.sleep по perf_counter держит ровные 60. Если кадр
    сильно затянулся (перетаскивание окна и т.п.), долг не копится.
    """

    def __init__(self, fps=FPS):
        self.period = 1.0 / max(1.0, float(fps))
        self.next_t = time.perf_counter()

    def reset(self):
        self.next_t = time.perf_counter()

    def wait(self):
        """Спит до начала следующего кадра (вызывается в конце каждого кадра)."""
        now = time.perf_counter()
        if now - self.next_t > self.period * 4.0:
            self.next_t = now
        self.next_t += self.period
        remaining = self.next_t - time.perf_counter()
        if remaining > 0:
            time.sleep(remaining)

# --- Цвета ---
BG = (24, 24, 28)
SEL = (246, 246, 105)
LAST = (205, 210, 106)
CHECK = (225, 70, 60)

# Темы доски: 4 готовые цветовые схемы клеток (переключаются клавишей B)
THEMES = (
    {"name": "Дерево", "light": (240, 217, 181), "dark": (181, 136, 99)},
    {"name": "Зелёная", "light": (238, 238, 210), "dark": (118, 150, 86)},
    {"name": "Синяя", "light": (222, 231, 240), "dark": (124, 156, 190)},
    {"name": "Графит", "light": (224, 224, 226), "dark": (136, 138, 144)},
)
theme_idx = 0
LIGHT = THEMES[0]["light"]
DARK = THEMES[0]["dark"]
COORDS_OUTSIDE = False   # координаты снаружи доски (клавиша C)

# Наборы фигур: PNG-набор maestro (папка pieces/) и встроенный векторный «Минимал»
PIECE_SETS = ("maestro", "minimal")
PIECE_SET_NAMES = {"maestro": "Классика", "minimal": "Минимал"}
piece_set = "maestro"

# Контроль времени: (название, секунды на партию, добавление за ход)
TIME_CONTROLS = (
    ("Без часов", None, 0),
    ("Пуля 1+0", 60, 0),
    ("Блиц 3+2", 180, 2),
    ("Блиц 5+0", 300, 0),
    ("Рапид 10+0", 600, 0),
    ("Рапид 15+10", 900, 10),
)
time_control_idx = 0

# Палитра интерфейса
WHITE = (250, 250, 250)
BLACK = (22, 22, 22)
TEXT = (235, 235, 235)
DIM = (150, 150, 165)
BTN = (49, 50, 64)
BTN_HOVER = (67, 69, 90)
BTN_ON = (58, 108, 214)
BTN_OFF = (92, 56, 58)
BTN_DISABLED = (36, 36, 44)
PANEL_BG = (30, 30, 37)
PANEL_BORDER = (46, 46, 60)
CARD = (38, 38, 48)
BORDER = (62, 64, 84)
BAR_DARK = (64, 61, 57)
BAR_LIGHT = (255, 255, 255)

# Верити (жёлтая змейка-талисман) — цвета как в snake.py
VERITY_YELLOW = (255, 221, 51)
VERITY_YELLOW_MID = (235, 190, 35)
VERITY_YELLOW_DARK = (205, 160, 25)
VERITY_FACE = (25, 22, 15)

# Цвета пометок (стрелки и подсветка клеток), как в шахматных сайтах
ANN_COLORS = (
    (60, 190, 90, 165),    # зелёный
    (250, 200, 40, 175),   # жёлтый
    (230, 70, 60, 175),    # красный
)
ANN_SHAFT = 12       # толщина стрелки
ANN_HEAD_LEN = 28    # длина наконечника
ANN_HEAD_HALF = 15   # полуширина наконечника

PIECE_GLYPHS = {
    chess.KING: "\u265A",
    chess.QUEEN: "\u265B",
    chess.ROOK: "\u265C",
    chess.BISHOP: "\u265D",
    chess.KNIGHT: "\u265E",
    chess.PAWN: "\u265F",
}

PIECE_LETTERS = {
    chess.KING: "K",
    chess.QUEEN: "Q",
    chess.ROOK: "R",
    chess.BISHOP: "B",
    chess.KNIGHT: "N",
    chess.PAWN: "P",
}
def app_dir():
    """Папка приложения: рядом с .exe (PyInstaller), с chess_game.py или распакованный Android-бандл."""
    if IS_ANDROID:
        for env_name in ("ANDROID_UNPACK", "ANDROID_APP_PATH", "ANDROID_ARGUMENT"):
            base = os.environ.get(env_name)
            if base and os.path.isdir(base):
                return base
        return os.getcwd()
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def resource_path(*parts):
    """Путь к встроенному ресурсу (pieces/, assets/, stockfish/) — работает и внутри .exe, и в APK."""
    base = getattr(sys, "_MEIPASS", None)
    if not base and IS_ANDROID:
        for env_name in ("ANDROID_UNPACK", "ANDROID_APP_PATH", "ANDROID_ARGUMENT", "ANDROID_PRIVATE"):
            cand = os.environ.get(env_name)
            if cand and os.path.isdir(os.path.join(cand, *parts)):
                base = cand
                break
    if not base:
        base = app_dir()
    return os.path.join(base, *parts)


PIECE_DIR = resource_path("pieces")


def _default_settings_path():
    """Файл настроек: на Android — в приватной папке приложения (ANDROID_PRIVATE)."""
    if IS_ANDROID:
        private = os.environ.get("ANDROID_PRIVATE")
        if private:
            return os.path.join(private, "chessan_settings.json")
    return os.path.join(app_dir(), "chessan_settings.json")


# Файл с сохранёнными настройками (тема, фигуры, движок).
# Переменная окружения CHESSAN_SETTINGS позволяет тестам писать во временный файл.
SETTINGS_PATH = os.environ.get("CHESSAN_SETTINGS") or _default_settings_path()


def _android_setup_ssl():
    """Android: Python не видит системные CA-сертификаты — подставляем встроенный
    bundle Mozilla CA (assets/cacert.pem), иначе HTTPS к chess.com не проверится."""
    if not IS_ANDROID:
        return
    try:
        ca = resource_path("assets", "cacert.pem")
        if os.path.isfile(ca):
            os.environ.setdefault("SSL_CERT_FILE", ca)
            os.environ.setdefault("REQUESTS_CA_BUNDLE", ca)
    except Exception:
        pass


_android_setup_ssl()


# ======================================================================
#  Обновления через GitHub Releases (Windows и Android)
# ======================================================================

def parse_version(value):
    """'v1.2.3' -> (1, 2, 3); непохожий на версию текст -> ()."""
    if isinstance(value, (tuple, list)):
        try:
            nums = tuple(int(x) for x in value)
        except (TypeError, ValueError):
            return ()
        return nums if nums else ()
    if not isinstance(value, str):
        return ()
    match = re.match(r"^\s*[vV]?(\d+(?:\.\d+){0,3})", value)
    if not match:
        return ()
    return tuple(int(part) for part in match.group(1).split("."))


def format_version(value):
    """Каноническая запись версии: 1.2 -> '1.2.0', v1.2.3 -> '1.2.3'."""
    parts = list(parse_version(value))
    if not parts:
        return ""
    while len(parts) < 3:
        parts.append(0)
    return ".".join(str(p) for p in parts)


def _version_key(value):
    parts = parse_version(value)
    if not parts:
        return ()
    return tuple(parts) + (0,) * max(0, 4 - len(parts))


def version_newer(remote, current=APP_VERSION):
    """True, если версия remote новее current (сравнение по числам, не строкам)."""
    a, b = _version_key(remote), _version_key(current)
    if not a or not b:
        return False
    return a > b


def normalize_repo_slug(value, default=None):
    """Приводит 'owner/repo' (или URL GitHub) к owner/repo; при ошибке — default."""
    default = GITHUB_REPO_DEFAULT if default is None else default
    text = (value or "").strip()
    if text.lower().startswith(("https://github.com/", "http://github.com/", "github.com/")):
        text = re.sub(r"^https?://", "", text, flags=re.I)
        text = re.sub(r"^github\.com/", "", text, flags=re.I)
    text = text.split("?", 1)[0].split("#", 1)[0].strip("/")
    if text.lower().endswith(".git"):
        text = text[:-4]
    parts = text.split("/")
    if len(parts) == 2 and all(re.fullmatch(r"[A-Za-z0-9_.-]+", p or "") for p in parts):
        return f"{parts[0]}/{parts[1]}"
    return default


def update_repo_slug():
    """Репозиторий с релизами: настройка CHESSAN_UPDATE_REPO или встроенный."""
    return normalize_repo_slug(os.environ.get("CHESSAN_UPDATE_REPO"), GITHUB_REPO_DEFAULT)


def update_api_base():
    return (os.environ.get("CHESSAN_UPDATE_API_BASE") or UPDATE_API_BASE_DEFAULT).strip().rstrip("/")


def latest_release_url(repo=None):
    repo = normalize_repo_slug(repo, update_repo_slug()) if repo else update_repo_slug()
    return f"{update_api_base()}/repos/{repo}/releases/latest"


def update_check_disabled():
    """Отключает авто-проверку при запуске (CHESSAN_DISABLE_UPDATE_CHECK=1)."""
    return (os.environ.get("CHESSAN_DISABLE_UPDATE_CHECK") or "").strip().lower() in (
        "1", "true", "yes", "on",
    )


def _normalize_asset(asset):
    if not isinstance(asset, dict):
        return None
    name = str(asset.get("name") or "").strip()
    url = str(asset.get("browser_download_url") or asset.get("url") or "").strip()
    if not name or not url:
        return None
    try:
        size = int(asset.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    return {"name": name, "url": url, "size": max(0, size)}


def select_update_asset(assets, version, android):
    """Выбирает файл обновления из ассетов релиза под платформу.

    Windows: предпочитает установщик ChessAn-Setup-*.exe, затем ChessAn.exe.
    Android: APK (ChessAn-Android-*.apk). Возвращает {name, url, size} или None.
    """
    normalized = [a for a in (_normalize_asset(x) for x in (assets or [])) if a]
    ver = format_version(version)
    if android:
        apks = [a for a in normalized if a["name"].lower().endswith(".apk")]
        if not apks:
            return None

        def score_apk(a):
            low = a["name"].lower()
            score = 0
            if "chessan" in low:
                score += 20
            if "android" in low:
                score += 15
            if ver and ver in low:
                score += 10
            if "debug" in low:
                score += 1
            if "symbols" in low or "source" in low:
                score -= 50
            return score

        return dict(max(apks, key=score_apk))

    exes = [a for a in normalized if a["name"].lower().endswith(".exe")]
    if not exes:
        return None

    def score_exe(a):
        low = a["name"].lower()
        score = 0
        if "chessan" in low:
            score += 20
        if "setup" in low or "installer" in low:
            score += 40
        if low == "chessan.exe":
            score += 30
        if ver and ver in low:
            score += 10
        if "portable" in low:
            score -= 15
        if any(bad in low for bad in ("stockfish", "symbols", "debug", "unins")):
            score -= 100
        return score

    return dict(max(exes, key=score_exe))


def check_for_update(repo=None, current=APP_VERSION, android=None, opener=None, timeout=None):
    """Спрашивает последний релиз GitHub и сравнивает версию с установленной.

    Никогда не бросает исключений: при сетевой/HTTP-ошибке возвращает
    {"ok": False, "error": "..."}. При успехе — ok, available, version, asset и др.
    """
    repo = normalize_repo_slug(repo, GITHUB_REPO_DEFAULT) if repo else update_repo_slug()
    if android is None:
        android = IS_ANDROID
    opener = opener or urllib.request.urlopen
    timeout = UPDATE_CHECK_TIMEOUT if timeout is None else float(timeout)
    current_txt = format_version(current) or str(current)
    result = {
        "ok": False, "available": False, "current": current_txt,
        "version": "", "tag": "", "name": "", "body": "", "html_url": "",
        "published_at": "", "asset": None, "assets": [], "repo": repo, "error": "",
    }
    url = latest_release_url(repo)
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": UPDATE_USER_AGENT,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        with opener(req, timeout=timeout) as resp:
            raw = resp.read(3_000_000)
        data = json.loads(raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else raw)
        if not isinstance(data, dict):
            raise ValueError("bad release payload")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            result["error"] = "Релиз не найден на GitHub (проверь имя репозитория)"
        elif exc.code in (403, 429):
            result["error"] = f"GitHub временно ограничил запросы (код {exc.code}) — попробуй позже"
        else:
            result["error"] = f"GitHub ответил ошибкой {exc.code}"
        return result
    except (urllib.error.URLError, TimeoutError, OSError):
        result["error"] = "Нет связи с GitHub — проверь интернет и повтори"
        return result
    except Exception:
        result["error"] = "GitHub вернул некорректный ответ"
        return result

    tag = str(data.get("tag_name") or "").strip()
    remote_parts = parse_version(tag)
    if not remote_parts:
        result["error"] = "В релизе GitHub не указана корректная версия"
        return result
    version = format_version(remote_parts)
    assets = [a for a in (_normalize_asset(x) for x in (data.get("assets") or [])) if a]
    body = str(data.get("body") or "")
    result.update({
        "ok": True,
        "available": version_newer(version, current_txt),
        "version": version,
        "tag": tag,
        "name": str(data.get("name") or tag),
        "body": body[:6000],
        "html_url": str(data.get("html_url") or f"https://github.com/{repo}/releases"),
        "published_at": str(data.get("published_at") or ""),
        "asset": select_update_asset(assets, version, android),
        "assets": assets,
        "error": "",
    })
    return result


def format_bytes(num):
    """Размер файла для интерфейса: '101,8 МБ' и т.п."""
    try:
        num = float(num)
    except (TypeError, ValueError):
        return "—"
    if num < 0:
        return "—"
    if num >= 1024 ** 3:
        return f"{num / (1024 ** 3):.2f} ГБ".replace(".", ",")
    if num >= 1024 ** 2:
        return f"{num / (1024 ** 2):.1f} МБ".replace(".", ",")
    if num >= 1024:
        return f"{num / 1024:.0f} КБ"
    return f"{int(num)} Б"


def download_update_file(url, dest_path, progress_cb=None, opener=None, timeout=30.0,
                         chunk_size=65536):
    """Скачивает файл обновления во временный .part и атомарно переименовывает.

    progress_cb(done, total) вызывается по мере загрузки (total=0, если неизвестен).
    """
    opener = opener or urllib.request.urlopen
    dest_path = os.path.abspath(dest_path)
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    part_path = dest_path + ".part"
    done = 0
    total = 0
    last_cb = -1.0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UPDATE_USER_AGENT})
        with opener(req, timeout=timeout) as resp:
            headers = getattr(resp, "headers", None)
            try:
                length = headers.get("Content-Length") if headers is not None else None
                total = max(0, int(length)) if length is not None else 0
            except (TypeError, ValueError):
                total = 0
            with open(part_path, "wb") as fh:
                while True:
                    chunk = resp.read(chunk_size)
                    if not chunk:
                        break
                    fh.write(chunk)
                    done += len(chunk)
                    if progress_cb is not None:
                        now = time.monotonic()
                        if now - last_cb >= 0.08:
                            last_cb = now
                            try:
                                progress_cb(done, total)
                            except Exception:
                                pass
        if done <= 0:
            raise IOError("Сервер вернул пустой файл")
        if total > 0 and done < total:
            raise IOError("Файл загружен не полностью")
        os.replace(part_path, dest_path)
        if progress_cb is not None:
            try:
                progress_cb(done, total or done)
            except Exception:
                pass
        return dest_path
    except Exception:
        try:
            if os.path.exists(part_path):
                os.remove(part_path)
        except OSError:
            pass
        raise


# ---------------------------------------------------- установка обновления

def update_asset_kind(name):
    """'android_apk' | 'windows_setup' | 'windows_portable' | 'other'."""
    low = (name or "").lower()
    if low.endswith(".apk"):
        return "android_apk"
    if low.endswith(".exe"):
        if "setup" in low or "installer" in low:
            return "windows_setup"
        if "chessan" in low:
            return "windows_portable"
    return "other"


def safe_update_filename(name, fallback="ChessAn-update.bin"):
    base = os.path.basename(str(name or "").replace("\\", "/"))
    base = re.sub(r"[^A-Za-z0-9._-]", "_", base).strip("._")
    return base or fallback


def windows_update_supported():
    """Автоустановка на Windows — только из собранного ChessAn.exe (не из исходников)."""
    return bool(getattr(sys, "frozen", False))


def _windows_default_install_exe():
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Programs", "ChessAn", "ChessAn.exe")


def _ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def build_windows_update_ps1(asset_path, asset_name, current_pid, target_exe, default_install_exe=None):
    """Скрипт PowerShell: дождаться выхода игры, установить обновление и перезапустить."""
    kind = update_asset_kind(asset_name)
    installer = _ps_quote(os.path.abspath(asset_path))
    target = _ps_quote(os.path.abspath(target_exe))
    default_exe = _ps_quote(os.path.abspath(default_install_exe or _windows_default_install_exe()))
    pid = int(current_pid)
    lines = [
        "$ErrorActionPreference = 'Stop'",
        "$deadline = (Get-Date).AddSeconds(60)",
        f"while ((Get-Process -Id {pid} -ErrorAction SilentlyContinue) -and ((Get-Date) -lt $deadline)) {{ Start-Sleep -Milliseconds 150 }}",
        f"if (Get-Process -Id {pid} -ErrorAction SilentlyContinue) {{ exit 1 }}",
    ]
    if kind == "windows_setup":
        lines += [
            f"$p = Start-Process -FilePath {installer} -ArgumentList '/SILENT','/CLOSEAPPLICATIONS','/NORESTART' -Wait -PassThru",
            "$code = $p.ExitCode",
            f"Remove-Item -LiteralPath {installer} -Force -ErrorAction SilentlyContinue",
            "if ($code -ne 0) { exit $code }",
            f"if (Test-Path -LiteralPath {default_exe}) {{ $exe = {default_exe} }} else {{ $exe = {target} }}",
            "if (Test-Path -LiteralPath $exe) { Start-Process -FilePath $exe -WorkingDirectory (Split-Path -Parent $exe) }",
        ]
    else:
        lines += [
            "for ($i = 0; $i -lt 20; $i++) {",
            "  try {",
            f"    Copy-Item -LiteralPath {installer} -Destination {target} -Force -ErrorAction Stop",
            "    break",
            "  } catch {",
            "    if ($i -eq 19) { exit 1 }",
            "    Start-Sleep -Milliseconds 300",
            "  }",
            "}",
            f"Remove-Item -LiteralPath {installer} -Force -ErrorAction SilentlyContinue",
            f"Start-Process -FilePath {target} -WorkingDirectory (Split-Path -Parent {target})",
        ]
    lines.append("exit 0")
    return "\r\n".join(lines)


def launch_windows_update(asset_path, asset_name, current_pid=None, target_exe=None,
                          default_install_exe=None):
    """Запускает отложенную установку обновления Windows и возвращает (ok, error).

    PowerShell-скрипт ждёт выхода текущего процесса, ставит обновление и запускает
    новую версию. Вызывающий код после ok=True должен завершить приложение.
    """
    if os.name != "nt":
        return False, "Установка обновлений поддерживается только в Windows"
    if not windows_update_supported():
        return False, "Обновление доступно только для установленной версии ChessAn.exe"
    kind = update_asset_kind(asset_name)
    if kind not in ("windows_setup", "windows_portable"):
        return False, "Этот файл не подходит для установки в Windows"
    if not asset_path or not os.path.isfile(asset_path):
        return False, "Файл обновления не найден — скачай его ещё раз"
    current_pid = os.getpid() if current_pid is None else int(current_pid)
    target_exe = target_exe or sys.executable
    script = build_windows_update_ps1(
        os.path.abspath(asset_path), asset_name, current_pid, target_exe, default_install_exe
    )
    try:
        encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        subprocess.Popen(
            [
                "powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-WindowStyle", "Hidden", "-EncodedCommand", encoded,
            ],
            creationflags=flags,
            close_fds=True,
        )
        return True, ""
    except Exception as exc:
        return False, f"Не удалось запустить установщик: {str(exc)[:80]}"


# ---------------------------------------------------- Android: загрузка APK

def _android_download_manager():
    """(activity, DownloadManager) или (None, None) вне Android/без pyjnius."""
    try:
        from jnius import autoclass
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        if activity is None:
            return None, None
        dm = activity.getSystemService("download")
        if dm is None:
            return None, None
        return activity, dm
    except Exception:
        return None, None


def _android_enqueue_update_download(url, filename, version="", size=0):
    """Ставит APK в системный DownloadManager. Возвращает (download_id, error)."""
    filename = safe_update_filename(filename, "ChessAn-update.apk")
    if not filename.lower().endswith(".apk"):
        filename += ".apk"
    try:
        from jnius import autoclass
        activity, dm = _android_download_manager()
        if activity is None or dm is None:
            return None, "Сервис загрузок Android недоступен"
        DownloadManager = autoclass("android.app.DownloadManager")
        Request = autoclass("android.app.DownloadManager$Request")
        Uri = autoclass("android.net.Uri")
        Environment = autoclass("android.os.Environment")
        request = Request(Uri.parse(url))
        try:
            request.setTitle(f"ChessAn {version}".strip())
            request.setDescription("Загрузка обновления ChessAn")
        except Exception:
            pass
        request.setMimeType("application/vnd.android.package-archive")
        request.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
        try:
            request.setAllowedOverMetered(True)
            request.setAllowedOverRoaming(False)
        except Exception:
            pass
        request.setDestinationInExternalFilesDir(activity, Environment.DIRECTORY_DOWNLOADS, filename)
        download_id = int(dm.enqueue(request))
        if download_id <= 0:
            return None, "Android не принял задачу загрузки"
        return download_id, ""
    except Exception as exc:
        return None, f"Не удалось начать загрузку APK: {str(exc)[:80]}"


def _android_query_download(download_id):
    """Состояние загрузки DownloadManager: status, bytes, total, reason, error."""
    try:
        from jnius import autoclass
        _activity, dm = _android_download_manager()
        if dm is None:
            return {"status": "error", "error": "Сервис загрузок Android недоступен"}
        DownloadManager = autoclass("android.app.DownloadManager")
        query = DownloadManager.Query()
        query.setFilterById(int(download_id))
        cursor = dm.query(query)
        if cursor is None:
            return None
        try:
            if not cursor.moveToFirst():
                return None

            def col_int(name, default=0):
                idx = cursor.getColumnIndex(name)
                if idx < 0:
                    return default
                try:
                    return int(cursor.getInt(idx))
                except Exception:
                    return default

            raw_status = col_int("status", -1)
            done = col_int("bytes_so_far", 0)
            total = col_int("total_size", 0)
            reason = col_int("reason", 0)
            status_map = {
                int(DownloadManager.STATUS_PENDING): "pending",
                int(DownloadManager.STATUS_RUNNING): "running",
                int(DownloadManager.STATUS_PAUSED): "paused",
                int(DownloadManager.STATUS_SUCCESSFUL): "successful",
                int(DownloadManager.STATUS_FAILED): "failed",
            }
            return {
                "status": status_map.get(raw_status, "unknown"),
                "bytes": max(0, done), "total": max(0, total), "reason": reason,
            }
        finally:
            try:
                cursor.close()
            except Exception:
                pass
    except Exception as exc:
        return {"status": "error", "error": f"Не удалось проверить загрузку: {str(exc)[:70]}"}


def _android_remove_download(download_id):
    try:
        _activity, dm = _android_download_manager()
        if dm is not None and download_id is not None:
            dm.remove(int(download_id))
    except Exception:
        pass


def _android_install_permission_granted():
    """Разрешена ли установка APK из этого приложения (Android 8+)."""
    try:
        from jnius import autoclass
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        if activity is None:
            return True
        sdk = int(autoclass("android.os.Build$VERSION").SDK_INT)
        if sdk < 26:
            return True
        return bool(activity.getPackageManager().canRequestPackageInstalls())
    except Exception:
        return True


def _android_open_install_permission_settings():
    """Открывает системный экран «Установка неизвестных приложений» для ChessAn."""
    try:
        from jnius import autoclass
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        if activity is None:
            return False, "Android-активность недоступна"
        Intent = autoclass("android.content.Intent")
        Settings = autoclass("android.provider.Settings")
        Uri = autoclass("android.net.Uri")
        package = str(activity.getPackageName())
        intent = Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + package))
        intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        activity.startActivity(intent)
        return True, ""
    except Exception as exc:
        return False, f"Не удалось открыть разрешение установки: {str(exc)[:70]}"


def _android_install_apk(download_id):
    """Открывает системный установщик для APK из DownloadManager. (ok, error)."""
    try:
        from jnius import autoclass
        activity, dm = _android_download_manager()
        if activity is None or dm is None:
            return False, "Сервис загрузок Android недоступен"
        uri = dm.getUriForDownloadedFile(int(download_id))
        if uri is None:
            return False, "APK не найден в загрузках — скачай обновление ещё раз"
        Intent = autoclass("android.content.Intent")
        intent = Intent(Intent.ACTION_VIEW)
        intent.setDataAndType(uri, "application/vnd.android.package-archive")
        intent.addFlags(
            Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_ACTIVITY_NEW_TASK
        )
        activity.startActivity(intent)
        return True, ""
    except Exception as exc:
        return False, f"Не удалось открыть установщик APK: {str(exc)[:80]}"


_ANDROID_DOWNLOAD_ERRORS = {
    1000: "неизвестная ошибка загрузки",
    1001: "ошибка файла",
    1002: "сервер вернул неподдерживаемый ответ",
    1003: "не удалось определить размер файла",
    1004: "ошибка передачи данных по сети",
    1005: "слишком много перенаправлений",
    1006: "недостаточно места на накопителе",
    1007: "накопитель недоступен",
    1008: "не удалось возобновить загрузку",
    1009: "файл уже существует",
    1010: "загрузка заблокирована",
}


def android_download_error_text(reason):
    """Понятный текст ошибки DownloadManager по коду reason."""
    try:
        code = int(reason)
    except (TypeError, ValueError):
        code = 0
    base = _ANDROID_DOWNLOAD_ERRORS.get(code)
    return f"Загрузка APK не удалась: {base} (код {code})" if base else f"Загрузка APK не удалась (код {code})"


def open_external_url(url):
    """Открывает https-ссылку в браузере (Windows) или в Intent Android. (ok, error)."""
    url = (url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        return False, "Некорректная ссылка на релиз"
    if IS_ANDROID:
        try:
            from jnius import autoclass
            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            if activity is None:
                return False, "Android-активность недоступна"
            Intent = autoclass("android.content.Intent")
            Uri = autoclass("android.net.Uri")
            intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            activity.startActivity(intent)
            return True, ""
        except Exception as exc:
            return False, f"Не удалось открыть ссылку: {str(exc)[:60]}"
    try:
        import webbrowser
        if webbrowser.open(url, new=2):
            return True, ""
        return False, "Не удалось открыть браузер"
    except Exception as exc:
        return False, f"Не удалось открыть браузер: {str(exc)[:60]}"


def _update_progress_pct(st):
    """Процент загрузки 0..100 из байтов (или поля progress 0..1)."""
    total = 0
    done = 0
    try:
        total = int(st.get("total") or 0)
        done = int(st.get("bytes") or 0)
    except (TypeError, ValueError):
        total, done = 0, 0
    if total > 0:
        return max(0, min(100, int(round(done * 100.0 / total))))
    try:
        return max(0, min(100, int(round(float(st.get("progress") or 0.0) * 100))))
    except (TypeError, ValueError):
        return 0


def update_badge_label(st, current=APP_VERSION):
    """Короткая подпись кнопки-бейджа обновлений в шапке панели (без экзотических глифов)."""
    st = st or {}
    status = st.get("status") or "idle"
    version = st.get("latest") or current
    if status == "checking":
        return "…"
    if status == "downloading":
        return f"{_update_progress_pct(st)}%"
    if status in ("downloaded", "need_permission", "awaiting_install"):
        return f"↓ {version}"
    if status == "installing":
        return "…"
    if status == "available" and st.get("available"):
        return f"↑ {version}"
    if status == "latest":
        return f"v{current}"
    if status == "error":
        return f"v{current}"
    return f"v{current}"


def update_touch_label(st, current=APP_VERSION, compact=False):
    """Подпись большой кнопки обновлений на Android тач-панели.

    compact=True — короткий вариант без номера версии для узких кнопок (132–160 px).
    """
    st = st or {}
    status = st.get("status") or "idle"
    version = st.get("latest") or current
    if status == "checking":
        return "Проверка…"
    if status == "downloading":
        return f"Скачать {_update_progress_pct(st)}%"
    if status in ("downloaded", "need_permission", "awaiting_install"):
        return "Установить" if compact else f"Установить {version}"
    if status == "installing":
        return "Установка…"
    if status == "available" and st.get("available"):
        return "Обновить" if compact else f"Обновить {version}"
    return "Обновления"


def update_badge_highlight(st):
    """Цветовой режим бейджа: 'available' | 'ready' | 'busy' | 'normal'."""
    st = st or {}
    status = st.get("status") or "idle"
    if status in ("downloaded", "need_permission", "awaiting_install"):
        return "ready"
    if status in ("checking", "downloading", "installing"):
        return "busy"
    if st.get("available") and status == "available":
        return "available"
    return "normal"


def update_action_label(st, is_android=False):
    """Подпись главной кнопки в центре обновлений/баннере; '' — кнопка не нужна."""
    st = st or {}
    status = st.get("status") or "idle"
    version = st.get("latest") or ""
    if status == "checking":
        return ""
    if status == "downloading":
        return f"Загрузка {_update_progress_pct(st)}%"
    if status == "downloaded":
        return "Установить APK" if is_android else "Установить и перезапустить"
    if status == "need_permission":
        return "Открыть разрешение"
    if status == "awaiting_install":
        return "Открыть установщик"
    if status == "installing":
        return ""
    if status == "available" and st.get("available"):
        if st.get("asset"):
            return f"Обновить до {version}".strip()
        return "Открыть на GitHub"
    if status == "error":
        return "Повторить проверку"
    return ""


def update_action_enabled(st):
    """Можно ли нажимать главную кнопку обновления (не во время загрузки/установки)."""
    status = (st or {}).get("status") or "idle"
    return status not in ("checking", "downloading", "installing")


def update_status_summary(st, is_android=False, current=APP_VERSION):
    """(заголовок, подробность, цвет) для карточки статуса в центре обновлений."""
    st = st or {}
    status = st.get("status") or "idle"
    version = st.get("latest") or ""
    err = st.get("error") or ""
    asset = st.get("asset") or None
    repo = st.get("repo") or update_repo_slug()
    pct = _update_progress_pct(st)
    if status == "checking":
        return ("Проверяю обновления…", f"Запрос к GitHub Releases · {repo}", (130, 200, 255))
    if status == "downloading":
        done, total = int(st.get("bytes") or 0), int(st.get("total") or 0)
        if total > 0:
            detail = f"Скачано {format_bytes(done)} из {format_bytes(total)} · {pct}%"
        else:
            detail = f"Скачано {format_bytes(done)} · {pct}%"
        return (f"Загрузка ChessAn {version}…", detail, (130, 200, 255))
    if status == "downloaded":
        if err:
            return (f"Обновление {version} скачано", err, (255, 200, 90))
        detail = (
            "APK загружен — нажми «Установить APK»"
            if is_android else "Файл загружен — нажми «Установить и перезапустить»"
        )
        return (f"Обновление {version} скачано", detail, (130, 220, 140))
    if status == "need_permission":
        return (
            "Нужно разрешение Android",
            "Включи «Установка неизвестных приложений» для ChessAn — установка начнётся сама",
            (255, 200, 90),
        )
    if status == "awaiting_install":
        return (
            "Подтверди установку",
            "Открыт системный установщик Android — нажми «Установить»",
            (130, 220, 140),
        )
    if status == "installing":
        return ("Установка обновления…", "ChessAn закроется и автоматически запустится снова", (130, 220, 140))
    if status == "available" and st.get("available"):
        headline = f"Доступно обновление ChessAn {version}"
        if err:
            detail = err
        elif asset:
            detail = f"Файл: {asset.get('name', '')} · {format_bytes(asset.get('size') or 0)}"
        else:
            detail = (
                "В релизе пока нет APK — открой релиз на GitHub"
                if is_android else "В релизе пока нет .exe — открой релиз на GitHub"
            )
        color = (255, 130, 116) if err else (255, 221, 51)
        return (headline, detail, color)
    if status == "latest":
        return ("У вас последняя версия", f"ChessAn {current} · {repo}", (130, 220, 140))
    if status == "error":
        return ("Не удалось проверить обновления", err or "Нет связи с GitHub", (255, 130, 116))
    return ("Центр обновлений", f"Установлена ChessAn {current} · {repo}", (190, 192, 215))


def update_banner_text(st, is_android=False):
    """Текст баннера-уведомления о доступном обновлении."""
    st = st or {}
    status = st.get("status") or "idle"
    version = st.get("latest") or ""
    if status == "downloading":
        return f"Загрузка обновления ChessAn {version} · {_update_progress_pct(st)}%"
    if status == "downloaded":
        return f"Обновление ChessAn {version} скачано"
    if status == "need_permission":
        return "Разреши установку обновления"
    if status == "awaiting_install":
        return f"Подтверди установку ChessAn {version}"
    if status == "available":
        return f"Доступно обновление ChessAn {version}"
    return ""


def clean_release_note_line(line):
    """Чистит строку описания релиза GitHub от Markdown-разметки для карточки «Что нового»."""
    txt = str(line or "").replace("\t", " ").strip()
    if not txt:
        return ""
    txt = re.sub(r"^#{1,6}\s*", "", txt)
    txt = re.sub(r"^[-*+]\s+", "• ", txt)
    txt = re.sub(r"\[([^\]]+)\]\((?:https?://)[^)]+\)", r"\1", txt)
    txt = txt.replace("**", "").replace("__", "").replace("`", "")
    txt = re.sub(r"\s{2,}", " ", txt).strip()
    return txt


def update_banner_visible(st):
    """Показывать ли плавающий баннер о доступном обновлении."""
    st = st or {}
    if not st.get("available") or st.get("dismissed"):
        return False
    return (st.get("status") or "idle") in (
        "available", "downloading", "downloaded", "need_permission", "awaiting_install",
    )


# Настройки движка (сохраняются в тот же JSON, только если заданы):
# пользовательский путь к .exe UCI-движка, потоки CPU и память (Hash, МБ).
engine_path_setting = None
engine_threads_setting = None
engine_hash_setting = None
ENGINE_HASH_MIN = 16
ENGINE_HASH_MAX = 4096
ENGINE_THREADS_MAX = max(1, min(64, os.cpu_count() or 4))

# Фон приложения: пользовательское фото (если None — используется встроенный assets/bg.png).
bg_path_setting = None

# Discord Rich Presence (опционально; по умолчанию включён).
DISCORD_APP_ID_DEFAULT = "1440730997460172810"
discord_rpc_enabled = True
discord_app_id_setting = None

# --- Боты-соперники ---------------------------------------------------------
# Встроенные соперники для обычной партии против движка: у каждого свой аватар
# (assets/bots), рейтинг Эло, сила Stockfish (Skill Level 0..20), время на ход
# и стиль игры. Соперники — реальные боты chess.com (имена, рейтинги и аватарки
# с chess.com); id "stockfish" — обычный движок по умолчанию.
DEFAULT_BOT_ID = "stockfish"
BOTS = (
    {"id": "martin", "name": "Мартин", "avatar": "martin.png", "elo": 250, "gen": "Мартина", "skill": 0,
     "movetime": 0.3, "style": "Новичок",
     "desc": "Учится играть с детьми: простые ходы и весёлые зевки."},
    {"id": "jimmy", "name": "Джимми", "avatar": "jimmy.png", "elo": 600, "gen": "Джимми", "skill": 1,
     "movetime": 0.4, "style": "Адаптивный",
     "desc": "Подстраивается под твой уровень — игра в удовольствие."},
    {"id": "maria", "name": "Мария", "avatar": "maria.png", "elo": 1000, "gen": "Марии", "skill": 3,
     "movetime": 0.5, "style": "Гамбит",
     "desc": "Любит жертвы и атаку — не принимай её дары без оглядки."},
    {"id": "nelson", "name": "Нельсон", "avatar": "nelson.png", "elo": 1300, "gen": "Нельсона", "skill": 5,
     "movetime": 0.55, "style": "Атака ферзём",
     "desc": "Считает ферзя лучшей фигурой и смело идёт в атаку им."},
    {"id": "stockfish", "name": "Stockfish", "avatar": "engine.png", "elo": 1500, "gen": "Stockfish", "skill": 5,
     "movetime": 0.6, "style": "Классика",
     "desc": "Универсальный движок: ровная игра без слабостей."},
    {"id": "isabel", "name": "Изабель", "avatar": "isabel.png", "elo": 1600, "gen": "Изабель", "skill": 8,
     "movetime": 0.65, "style": "Эндшпиль",
     "desc": "Эндшпиль с гроссмейстером — успей обыграть её!"},
    {"id": "wally", "name": "Уолли", "avatar": "wally.png", "elo": 1800, "gen": "Уолли", "skill": 10,
     "movetime": 0.7, "style": "Терпение",
     "desc": "Любит долгие партии и упорный эндшпиль — играет до конца."},
    {"id": "gothamchess", "name": "ГотемЧесс", "avatar": "gothamchess.png", "elo": 2500, "gen": "ГотемЧесса", "skill": 15,
     "movetime": 0.85, "style": "Шоумен",
     "desc": "Леви Розман (GothamChess): яркая игра и фирменный юмор."},
    {"id": "magnus", "name": "Магнус Карлсен", "avatar": "magnus.png", "elo": 2882, "gen": "Магнуса Карлсена", "skill": 20,
     "movetime": 1.0, "style": "Чемпион мира",
     "desc": "Сильнейший в истории — максимальная сила Stockfish."},
)
BOTS_BY_ID = {b["id"]: b for b in BOTS}
BOT_DEFAULT = BOTS_BY_ID[DEFAULT_BOT_ID]
BOT_AVATAR_SIZE = 256
bot_id_setting = None          # id выбранного бота (в JSON — только если не по умолчанию)
_bot_avatar_cache = {}


def bot_by_id(bot_id):
    """Бот-соперник по id (или None, если такого нет)."""
    if isinstance(bot_id, str):
        return BOTS_BY_ID.get(bot_id)
    return None


def bot_avatar_path(bot):
    """Путь к файлу аватарки бота (assets/bots/...)."""
    if not bot:
        return None
    return resource_path("assets", "bots", bot.get("avatar") or "")


def bot_avatar_surface(bot, size=64):
    """Аватарка бота size×size со скруглёнными углами; грузится один раз и кэшируется."""
    if not bot:
        return None
    size = max(8, int(size))
    key = (bot.get("id"), bot.get("avatar"), size)
    if key in _bot_avatar_cache:
        return _bot_avatar_cache[key]
    surf = None
    try:
        raw = pygame.image.load(bot_avatar_path(bot))
        if pygame.display.get_surface() is not None:
            raw = raw.convert_alpha()
        surf = pygame.transform.smoothscale(raw, (size, size))
        mask = pygame.Surface((size, size), pygame.SRCALPHA)
        radius = max(4, int(round(size * 0.22)))
        pygame.draw.rect(mask, (255, 255, 255, 255), (0, 0, size, size), border_radius=radius)
        surf.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
    except Exception:
        surf = None
    _bot_avatar_cache[key] = surf
    return surf


def bots_layout():
    """Раскладка окна выбора бота-соперника: рамка, карточки 3×3 и кнопка закрытия."""
    w, h = 744, 604
    box = pygame.Rect((WIDTH - w) // 2, (HEIGHT - h) // 2, w, h)
    cols = 3
    gap = 12
    pad = 26
    card_w = (w - 2 * pad - gap * (cols - 1)) // cols
    card_h = 150
    top = box.y + 84
    cards = []
    for i, bot in enumerate(BOTS):
        col, row = i % cols, i // cols
        rect = pygame.Rect(
            box.x + pad + col * (card_w + gap),
            top + row * (card_h + gap),
            card_w, card_h,
        )
        cards.append((rect, bot))
    return {
        "box": box,
        "cards": cards,
        "close": pygame.Rect(box.right - 42, box.y + 14, 28, 28),
    }


class DiscordRPC:
    """Неблокирующий Discord Rich Presence (pypresence). Если Discord не запущен
    или pypresence не установлен - просто молча отключается, игра не ломается."""

    def __init__(self, app_id, enabled=True):
        self.app_id = str(app_id or DISCORD_APP_ID_DEFAULT).strip() or DISCORD_APP_ID_DEFAULT
        self.enabled = bool(enabled)
        self.status = "выкл"
        self._lock = threading.Lock()
        self._rpc = None
        self._connected = False
        self._desired = None      # (details, state, start)
        self._last_sent = None
        self._last_sent_at = 0.0
        self._next_connect_at = 0.0
        self._stop = False
        self._start_ts = int(time.time())
        self._thread = threading.Thread(target=self._run, name="chessan-discord-rpc", daemon=True)
        self._thread.start()

    def set_enabled(self, enabled, app_id=None):
        with self._lock:
            self.enabled = bool(enabled)
            if app_id is not None:
                new_id = str(app_id or "").strip() or DISCORD_APP_ID_DEFAULT
                if new_id != self.app_id:
                    self.app_id = new_id
                    self._reset_connection_locked(clear_desired=False)
            if not self.enabled:
                self._clear_presence_locked()
                self._reset_connection_locked(clear_desired=False)
                self.status = "выкл"
            else:
                self.status = "подключение..."
                self._next_connect_at = 0.0

    def set_start(self, ts=None):
        with self._lock:
            self._start_ts = int(ts or time.time())
            self._last_sent = None

    def update(self, details, state_text):
        if not self.enabled:
            return
        payload = (str(details or "ChessAn")[:128], str(state_text or "")[:128], int(self._start_ts))
        with self._lock:
            self._desired = payload

    def _reset_connection_locked(self, clear_desired=True):
        rpc = self._rpc
        self._rpc = None
        self._connected = False
        self._last_sent = None
        if clear_desired:
            self._desired = None
        if rpc is not None:
            try:
                rpc.close()
            except Exception:
                pass

    def _clear_presence_locked(self):
        rpc = self._rpc
        if rpc is not None and self._connected:
            try:
                rpc.clear()
            except Exception:
                pass
        self._last_sent = None

    def close(self):
        with self._lock:
            self._stop = True
            self.enabled = False
            self._clear_presence_locked()
            self._reset_connection_locked(clear_desired=True)
            self.status = "выкл"

    def _connect(self):
        with self._lock:
            if self._stop or not self.enabled:
                return False
            app_id = self.app_id
        try:
            from pypresence import Presence
        except Exception:
            with self._lock:
                self.status = "нет pypresence"
                self._next_connect_at = time.time() + 30.0
            return False
        try:
            rpc = Presence(client_id=app_id)
            rpc.connect()
        except Exception:
            with self._lock:
                self.status = "Discord не найден"
                self._next_connect_at = time.time() + 15.0
            return False
        with self._lock:
            if self._stop or not self.enabled:
                try:
                    rpc.close()
                except Exception:
                    pass
                return False
            self._rpc = rpc
            self._connected = True
            self.status = "подключено"
            self._last_sent = None
        return True

    def _run(self):
        while True:
            with self._lock:
                if self._stop:
                    return
                enabled = self.enabled
                connected = self._connected
                desired = self._desired
                last_sent = self._last_sent
                next_connect = self._next_connect_at
                rpc = self._rpc
            if not enabled:
                time.sleep(0.5)
                continue
            now = time.time()
            if not connected:
                if now >= next_connect:
                    self._connect()
                time.sleep(0.5)
                continue
            if desired is None or desired == last_sent:
                time.sleep(0.5)
                continue
            try:
                rpc.update(details=desired[0], state=desired[1], start=desired[2], large_text="ChessAn")
                with self._lock:
                    self._last_sent = desired
                    self._last_sent_at = time.time()
                    self.status = "подключено"
            except Exception:
                with self._lock:
                    self.status = "переподключение..."
                    self._next_connect_at = time.time() + 15.0
                    self._reset_connection_locked(clear_desired=False)
            time.sleep(0.5)

# Шрифты заполняются в main()
font_title = None
font_mid = None
font_small = None
font_tiny = None
font_head = None
font_labels = None
font_icon_big = None
font_icon_board = None
font_icon_small = None
font_bar = None
font_coord = None
font_piece = None
font_btn = None
font_value = None
font_key = None
font_move = None
font_chip = None

_piece_cache = {}
_piece_images = {}

# Стартовая позиция партии (None — обычная начальная расстановка; FEN — после импорта)
START_FEN = None
STARTING_COUNTS = {
    chess.PAWN: 8, chess.KNIGHT: 2, chess.BISHOP: 2,
    chess.ROOK: 2, chess.QUEEN: 1, chess.KING: 1,
}
PIECE_VALUES = {
    chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3,
    chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0,
}


# ---------------------------------------------------------------- утилиты

def _android_native_lib_dir():
    """Папка нативных библиотек APK (там лежит libstockfish.so) через pyjnius."""
    try:
        from jnius import autoclass
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        if activity is None:
            return None
        folder = str(activity.getApplicationInfo().nativeLibraryDir or "")
        return folder or None
    except Exception:
        return None


def _android_stockfish_candidates():
    """Где на Android может лежать исполняемый Stockfish (libstockfish.so из APK)."""
    out = []
    env_path = os.environ.get("CHESSAN_ENGINE")
    if env_path:
        out.append(env_path)
    native = _android_native_lib_dir()
    if native:
        out.append(os.path.join(native, "libstockfish.so"))
        out.append(os.path.join(native, "stockfish"))
    private = os.environ.get("ANDROID_PRIVATE")
    if private:
        out.append(os.path.join(private, "stockfish"))
        out.append(os.path.join(private, "libstockfish.so"))
    return out


def find_stockfish():
    """Ищет движок: на Android — libstockfish.so из APK; на десктопе —
    CHESSAN_ENGINE / STOCKFISH_PATH, рядом с игрой или .exe, в stockfish/ или в PATH."""
    if IS_ANDROID:
        for path in _android_stockfish_candidates():
            if path and os.path.isfile(path):
                return path
        return None
    candidates = []
    for env_name in ("CHESSAN_ENGINE", "STOCKFISH_PATH"):
        env_path = os.environ.get(env_name)
        if env_path:
            candidates.append(env_path)
    for base in (app_dir(), getattr(sys, "_MEIPASS", None)):
        if not base:
            continue
        for name in ("stockfish.exe", "stockfish"):
            candidates.append(os.path.join(base, name))
            candidates.append(os.path.join(base, "stockfish", name))
    for name in ("stockfish", "stockfish.exe"):
        found = shutil.which(name)
        if found:
            candidates.append(found)
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def engine_display_name(path):
    """Короткое имя движка по пути к .exe: stockfish.exe -> Stockfish."""
    if not path:
        return "UCI-движок"
    base = os.path.splitext(os.path.basename(path))[0]
    if base.lower() in ("stockfish", "libstockfish"):
        return "Stockfish"
    return base[:1].upper() + base[1:]


# Перевёрнута ли доска (когда человек играет чёрными — чёрные фигуры внизу)
FLIPPED = False


def board_col_row(sq):
    """Клетка -> (столбец, строка) на экране с учётом переворота доски."""
    f = chess.square_file(sq)
    r = chess.square_rank(sq)
    if FLIPPED:
        return 7 - f, r
    return f, 7 - r


def square_rect(sq):
    col, row = board_col_row(sq)
    return pygame.Rect(BOARD_X + col * CELL, MARGIN + row * CELL, CELL, CELL)


def square_at(pos):
    px, py = pos
    col = (px - BOARD_X) // CELL
    row = (py - MARGIN) // CELL
    if 0 <= col < 8 and 0 <= row < 8:
        if FLIPPED:
            return chess.square(7 - col, row)
        return chess.square(col, 7 - row)
    return None


def board_after_plies(move_stack, plies, start_fen=None):
    """Позиция после первых plies полуходов из move_stack."""
    board = chess.Board(start_fen) if start_fen else chess.Board()
    for move in move_stack[:plies]:
        board.push(move)
    return board


def set_theme(idx):
    """Переключает цветовую тему доски (0..3)."""
    global theme_idx, LIGHT, DARK
    theme_idx = idx % len(THEMES)
    LIGHT = THEMES[theme_idx]["light"]
    DARK = THEMES[theme_idx]["dark"]
    return THEMES[theme_idx]


def _draw_minimal_piece(color, piece_type):
    """Рисует фигуру встроенного векторного набора «Минимал» (80×80, со сглаживанием)."""
    S = 320
    surf = pygame.Surface((S, S), pygame.SRCALPHA)
    k = S / 100.0
    if color == chess.WHITE:
        fill, ink, detail = (247, 245, 238), (46, 40, 34), (46, 40, 34)
    else:
        fill, ink, detail = (42, 40, 42), (12, 12, 14), (128, 122, 114)
    lw = max(2, int(round(2.6 * k)))
    lw_thin = max(2, int(round(1.8 * k)))

    def pt(x, y):
        return (x * k, y * k)

    def poly(points):
        pts = [pt(x, y) for x, y in points]
        pygame.draw.polygon(surf, fill, pts)
        pygame.draw.polygon(surf, ink, pts, lw)

    def circ(cx, cy, r):
        pygame.draw.circle(surf, fill, pt(cx, cy), r * k)
        pygame.draw.circle(surf, ink, pt(cx, cy), r * k, lw)

    def rrect(x1, y1, x2, y2, rad):
        rect = pygame.Rect(round(x1 * k), round(y1 * k), round((x2 - x1) * k), round((y2 - y1) * k))
        pygame.draw.rect(surf, fill, rect, border_radius=int(rad * k))
        pygame.draw.rect(surf, ink, rect, lw, border_radius=int(rad * k))

    def line(p1, p2, w=lw_thin, col=None):
        pygame.draw.line(surf, col or detail, pt(*p1), pt(*p2), w)

    # основание — у всех фигур
    if piece_type == chess.PAWN:
        rrect(28, 80, 72, 90, 4)
        poly([(42, 60), (58, 60), (63, 82), (37, 82)])
        rrect(35, 55, 65, 63, 4)
        circ(50, 39, 15)
    elif piece_type == chess.ROOK:
        rrect(22, 80, 78, 91, 4)
        poly([(31, 48), (69, 48), (74, 82), (26, 82)])
        poly([(26, 48), (26, 27), (38, 27), (38, 36), (45, 36), (45, 27),
              (55, 27), (55, 36), (62, 36), (62, 27), (74, 27), (74, 48)])
        line((30, 54), (70, 54))
        line((32, 72), (68, 72))
    elif piece_type == chess.KNIGHT:
        rrect(24, 80, 76, 91, 4)
        poly([(36, 82), (34, 68), (26, 62), (19, 53), (25, 44), (37, 40),
              (42, 30), (52, 21), (47, 13), (58, 17), (64, 27), (66, 40),
              (72, 54), (74, 68), (70, 82)])
        # глаз и линия гривы
        dot_col = ink if color == chess.WHITE else (215, 210, 200)
        pygame.draw.circle(surf, dot_col, pt(44, 37), 2.6 * k)
        line((59, 25), (62, 43), col=detail)
        line((66, 48), (68, 64), col=detail)
    elif piece_type == chess.BISHOP:
        rrect(26, 80, 74, 91, 4)
        poly([(39, 61), (61, 61), (66, 82), (34, 82)])
        rrect(33, 55, 67, 63, 4)
        circ(50, 40, 13)
        poly([(50, 17), (60, 34), (40, 34)])
        circ(50, 16, 4)
        line((54, 33), (61, 42))
    elif piece_type == chess.QUEEN:
        rrect(22, 80, 78, 91, 4)
        poly([(33, 58), (67, 58), (73, 82), (27, 82)])
        poly([(30, 60), (22, 35), (31, 46), (38, 27), (44, 45), (50, 23),
              (56, 45), (62, 27), (69, 46), (78, 35), (70, 60)])
        for bx, by in ((22, 33), (38, 25), (50, 21), (62, 25), (78, 33)):
            circ(bx, by, 4)
        line((34, 64), (66, 64))
        line((31, 74), (69, 74))
    elif piece_type == chess.KING:
        rrect(22, 80, 78, 91, 4)
        poly([(33, 60), (67, 60), (73, 82), (27, 82)])
        poly([(31, 60), (26, 44), (36, 48), (40, 37), (50, 46), (60, 37),
              (64, 48), (74, 44), (69, 60)])
        rrect(46, 11, 54, 38, 2)
        rrect(39, 18, 61, 25, 2)
        rrect(32, 55, 68, 62, 3)
        line((36, 68), (64, 68))
        line((33, 75), (67, 75))
    return pygame.transform.smoothscale(surf, (CELL, CELL))


def load_piece_images(set_name=None):
    """Загружает набор фигур: PNG из pieces/ (maestro) или векторный «Минимал»."""
    global piece_set
    if set_name:
        piece_set = set_name
    _piece_images.clear()
    _piece_cache.clear()
    for color in (chess.WHITE, chess.BLACK):
        for piece_type in PIECE_LETTERS:
            if piece_set == "minimal":
                _piece_images[(color, piece_type)] = _draw_minimal_piece(color, piece_type)
                continue
            prefix = "w" if color == chess.WHITE else "b"
            path = os.path.join(PIECE_DIR, prefix + PIECE_LETTERS[piece_type] + ".png")
            if os.path.isfile(path):
                try:
                    img = pygame.image.load(path).convert_alpha()
                    _piece_images[(color, piece_type)] = pygame.transform.smoothscale(
                        img, (CELL, CELL)
                    )
                except pygame.error:
                    pass


# Фон приложения (фото): assets/bg.png рисуется под доской и панелью, но не на доске.
BG_IMAGE = None
BG_DIM_ALPHA = 104
PANEL_ALPHA = 206


_panel_card_cache = {}


def draw_panel_card(screen, rect, radius=16):
    """Карточка панели: на фото-фоне слегка прозрачная (фото просвечивает), иначе — тёмная.

    Готовая карточка кэшируется по размеру и фону — каждый кадр только blit.
    """
    translucent = BG_IMAGE is not None
    key = ("panel_card", rect.width, rect.height, radius, translucent)
    card = _panel_card_cache.get(key)
    if card is None:
        if translucent:
            card = pygame.Surface((rect.width, rect.height), pygame.SRCALPHA)
            pygame.draw.rect(card, (30, 30, 37, PANEL_ALPHA), card.get_rect(), border_radius=radius)
        else:
            card = pygame.Surface((rect.width, rect.height), pygame.SRCALPHA)
            pygame.draw.rect(card, tuple(PANEL_BG) + (255,), card.get_rect(), border_radius=radius)
        pygame.draw.rect(card, tuple(PANEL_BORDER) + (255,), card.get_rect(), 1, border_radius=radius)
        if len(_panel_card_cache) > 8:
            _panel_card_cache.clear()
        _panel_card_cache[key] = card
    screen.blit(card, rect.topleft)


def load_bg_image():
    """Загружает фоновое фото приложения и масштабирует его под окно.

    Приоритет: пользовательское фото из настроек (bg_path_setting) ->
    assets/bg.png рядом с exe/игрой (можно заменить без пересборки) ->
    встроенный assets/bg.png. Ничего не удаляет: дефолтный bg.png остаётся.
    """
    global BG_IMAGE
    BG_IMAGE = None
    candidates = []
    if bg_path_setting:
        candidates.append(bg_path_setting)
    candidates.extend([
        os.path.join(app_dir(), "assets", "bg.png"),
        resource_path("assets", "bg.png"),
    ])
    path = next((p for p in candidates if p and os.path.isfile(p)), None)
    if path is None:
        return None
    try:
        raw = pygame.image.load(path).convert()
    except pygame.error:
        return None
    w, h = raw.get_size()
    if w <= 0 or h <= 0:
        return None
    # Масштабируем «по заполнению» окна (на Android — всей ширины VIEW_W) и прижимаем
    # к низу, чтобы человек был в кадре целиком
    scale = max(VIEW_W / float(w), VIEW_H / float(h))
    nw = max(VIEW_W, int(round(w * scale)))
    nh = max(VIEW_H, int(round(h * scale)))
    scaled = pygame.transform.smoothscale(raw, (nw, nh))
    canvas = pygame.Surface((VIEW_W, VIEW_H)).convert()
    canvas.blit(scaled, ((VIEW_W - nw) // 2, VIEW_H - nh))
    # Слегка затемняем фото, чтобы панель, подписи и цветные элементы читались поверх него
    dim = pygame.Surface((VIEW_W, VIEW_H)).convert()
    dim.fill((10, 10, 16))
    dim.set_alpha(BG_DIM_ALPHA)
    canvas.blit(dim, (0, 0))
    BG_IMAGE = canvas
    return BG_IMAGE


def draw_app_background(screen):
    """Фон всего окна приложения: фото (или тёмная заливка, если фото не загрузилось)."""
    if BG_IMAGE is not None:
        screen.blit(BG_IMAGE, (0, 0))
    else:
        screen.fill(BG)


# --- Новогодний снегопад на фоне (декабрь–февраль) ---------------------------
_snow_cache = {}
_SNOW_FLAKES = []


def snow_season(now=None):
    """Снегопад на фоне идёт зимой (декабрь–февраль, локальное время)."""
    return time.localtime(now).tm_mon in (12, 1, 2)


def _snow_flake_sprite(radius, alpha):
    key = (radius, alpha)
    sprite = _snow_cache.get(key)
    if sprite is None:
        size = radius * 2 + 2
        c = size // 2
        sprite = pygame.Surface((size, size), pygame.SRCALPHA)
        pygame.draw.circle(sprite, (230, 238, 255, max(16, alpha // 3)), (c, c), radius)
        pygame.draw.circle(sprite, (255, 255, 255, alpha), (c, c), max(1, radius - 1))
        _snow_cache[key] = sprite
    return sprite


def draw_snow(screen, now=None, enabled=None):
    """Лёгкие медленные снежинки на фоне (под доской и панелью)."""
    if enabled is None:
        enabled = snow_season(now)
    if not enabled:
        return
    if now is None:
        now = time.time()
    w, h = screen.get_size()
    if not _SNOW_FLAKES:
        rng = random.Random(20261231)
        for _ in range(110):
            _SNOW_FLAKES.append((
                rng.random(), rng.random(),          # доля ширины и фаза по высоте
                rng.uniform(22.0, 58.0),             # скорость падения, px/с
                rng.uniform(8.0, 26.0),              # покачивание, px
                rng.uniform(0.0, 2 * math.pi),       # фаза покачивания
                rng.uniform(0.6, 1.3),               # скорость покачивания
                rng.choice((1, 1, 2, 2, 3)),         # радиус
                rng.randint(120, 220),               # прозрачность
            ))
    count = max(60, min(len(_SNOW_FLAKES), int(w * h / 13000)))
    for fx, fy, speed, sway, phase, sway_speed, radius, base_alpha in _SNOW_FLAKES[:count]:
        y = (fy * (h + 16) + now * speed) % (h + 16) - 8
        x = (fx * w + math.sin(now * sway_speed + phase) * sway) % (w + 8) - 4
        alpha = base_alpha * (0.8 + 0.2 * math.sin(now * 1.4 + phase))
        alpha = max(40, min(235, int(alpha))) // 20 * 20
        spr = _snow_flake_sprite(radius, alpha)
        screen.blit(spr, (int(x) - spr.get_width() // 2, int(y) - spr.get_height() // 2))


# ======================================================================
#  Android: логический размер окна и правая тач-панель
# ======================================================================

def _android_screen_aspect():
    """Соотношение сторон экрана Android (шире/выше) через DisplayMetrics; None при недоступности."""
    try:
        from jnius import autoclass
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        if activity is None:
            return None
        dm = activity.getResources().getDisplayMetrics()
        w, h = float(dm.widthPixels), float(dm.heightPixels)
        if w > 0 and h > 0:
            return max(w, h) / min(w, h)
    except Exception:
        return None
    return None


def android_view_size():
    """Логический размер кадра на Android (SCALED): игровая зона WIDTH слева плюс
    свободная правая зона под тач-панель, пропорционально реальному экрану."""
    aspect = 16.0 / 9.0
    forced = os.environ.get("CHESSAN_ANDROID_ASPECT", "").strip()
    if forced:
        try:
            aspect = float(forced)
        except ValueError:
            pass
    else:
        real = _android_screen_aspect() if IS_ANDROID else None
        if real:
            aspect = real
        else:
            try:
                sizes = pygame.display.get_desktop_sizes()
                if sizes:
                    dw, dh = sizes[0]
                    if dw > 0 and dh > 0:
                        aspect = max(dw, dh) / float(min(dw, dh))
            except Exception:
                pass
    aspect = max(4.0 / 3.0, min(2.4, aspect))
    return max(WIDTH + 160, int(round(HEIGHT * aspect))), HEIGHT


# Кнопки правой тач-панели: (ключ, подпись)
TOUCH_PANEL_ITEMS = (
    ("import", "Импорт"),
    ("paste", "Вставить"),
    ("pgn", "PGN"),
    ("fen", "FEN"),
    ("update", "Обновления"),
    ("help", "Справка"),
    ("train", "Тренировка"),
)


def touch_panel_layout():
    """Раскладка правой тач-панели: крупные кнопки по центру свободной зоны справа от игры."""
    zone_x = WIDTH
    zone_w = max(1, VIEW_W - WIDTH)
    btn_w = min(260, max(132, int(zone_w * 0.78)))
    btn_h = 72
    gap = 12
    title_h = 44
    n = len(TOUCH_PANEL_ITEMS)
    col_h = title_h + n * btn_h + (n - 1) * gap
    # На низких экранах колонка может не поместиться по высоте — сжимаем шаг
    if col_h > VIEW_H - 28:
        btn_h = 60
        gap = 8
        col_h = title_h + n * btn_h + (n - 1) * gap
    top = max(10, (VIEW_H - col_h) // 2)
    x = zone_x + (zone_w - btn_w) // 2
    L = {"title": pygame.Rect(x, top, btn_w, title_h)}
    y = top + title_h
    for key, _label in TOUCH_PANEL_ITEMS:
        L[key] = pygame.Rect(x, y, btn_w, btn_h)
        y += btn_h + gap
    L["card"] = pygame.Rect(x - 14, top - 14, btn_w + 28, (y - gap) - top + 28)
    return L


def draw_touch_panel(screen, mouse_pos, state=None):
    """Правая вертикальная тач-панель Android: Импорт, Вставить, PGN, FEN, Справка, Тренировка."""
    L = touch_panel_layout()
    draw_panel_card(screen, L["card"], radius=18)
    btn_w = L["import"].width
    if IS_ANDROID:
        f_head = android_font(16, bold=True)
        f_btn = android_font(21 if btn_w >= 190 else (19 if btn_w >= 160 else 16), bold=True)
    else:
        f_head = font_labels or font_small
        f_btn = font_btn or font_small
    head = text_surf(f_head, "Инструменты", True, (200, 202, 220))
    if head is not None:
        screen.blit(head, head.get_rect(center=L["title"].center))
    train_on = bool(state and state.get("train") is not None)
    upd = (state or {}).get("update") or {}
    upd_mode = update_badge_highlight(upd)
    for key, label in TOUCH_PANEL_ITEMS:
        rect = L[key]
        base = BTN
        if key in ("import", "paste"):
            base = (58, 108, 214)
        elif key == "train" and train_on:
            base = BTN_ON
        elif key == "update":
            label = update_touch_label(upd, compact=bool(IS_ANDROID and btn_w < 170))
            if upd_mode == "available":
                base = (176, 128, 22)
            elif upd_mode == "ready":
                base = (58, 128, 86)
            elif upd_mode == "busy":
                base = (58, 108, 214)
        hover = bool(mouse_pos is not None and rect.collidepoint(mouse_pos))
        shown = fit_text(f_btn, label, rect.width - 16)
        draw_button(screen, rect, shown, base, hover, f_btn, align="center")


def load_settings():
    """Читает сохранённые настройки оформления; при ошибке возвращает {}."""
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_settings():
    """Запоминает тему, набор фигур, движок, фон и Discord RPC для следующих запусков."""
    data = {"theme": theme_idx, "piece_set": piece_set}
    if engine_path_setting:
        data["engine_path"] = engine_path_setting
    if engine_threads_setting is not None:
        data["threads"] = int(engine_threads_setting)
    if engine_hash_setting is not None:
        data["hash_mb"] = int(engine_hash_setting)
    if bg_path_setting:
        data["bg_path"] = bg_path_setting
    # Discord: сохраняем только не-дефолт, чтобы не ломать старые тесты/формат.
    if not discord_rpc_enabled:
        data["discord_rpc"] = False
    if discord_app_id_setting:
        data["discord_app_id"] = discord_app_id_setting
    # Бот-соперник: по умолчанию Stockfish, поэтому пишем только нестандартного бота.
    if bot_id_setting and bot_id_setting != DEFAULT_BOT_ID and bot_id_setting in BOTS_BY_ID:
        data["bot_id"] = bot_id_setting
    try:
        folder = os.path.dirname(SETTINGS_PATH)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = SETTINGS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, SETTINGS_PATH)
    except OSError:
        pass


def apply_settings():
    """Применяет сохранённые тему, набор фигур, движок, фон, Discord RPC и бота."""
    global engine_path_setting, engine_threads_setting, engine_hash_setting
    global bg_path_setting, discord_rpc_enabled, discord_app_id_setting, bot_id_setting
    engine_path_setting = None
    engine_threads_setting = None
    engine_hash_setting = None
    bg_path_setting = None
    discord_rpc_enabled = True
    discord_app_id_setting = None
    bot_id_setting = None
    data = load_settings()
    idx = data.get("theme")
    if isinstance(idx, int) and not isinstance(idx, bool) and 0 <= idx < len(THEMES):
        set_theme(idx)
    name = data.get("piece_set")
    if name in PIECE_SETS:
        load_piece_images(name)
    path = data.get("engine_path")
    if isinstance(path, str) and path.strip() and os.path.isfile(path):
        engine_path_setting = path
    threads = data.get("threads")
    if (isinstance(threads, int) and not isinstance(threads, bool)
            and 1 <= threads <= ENGINE_THREADS_MAX):
        engine_threads_setting = threads
    hash_mb = data.get("hash_mb")
    if (isinstance(hash_mb, int) and not isinstance(hash_mb, bool)
            and ENGINE_HASH_MIN <= hash_mb <= ENGINE_HASH_MAX):
        engine_hash_setting = hash_mb
    bgp = data.get("bg_path")
    if isinstance(bgp, str) and bgp.strip() and os.path.isfile(bgp):
        bg_path_setting = bgp
    rpc = data.get("discord_rpc")
    if isinstance(rpc, bool):
        discord_rpc_enabled = rpc
    if IS_ANDROID:
        discord_rpc_enabled = False  # Discord Rich Presence на Android не поддерживается
    app_id = data.get("discord_app_id")
    if isinstance(app_id, str) and app_id.strip().isdigit() and 10 <= len(app_id.strip()) <= 30:
        discord_app_id_setting = app_id.strip()
    saved_bot = data.get("bot_id")
    if isinstance(saved_bot, str) and saved_bot in BOTS_BY_ID and saved_bot != DEFAULT_BOT_ID:
        bot_id_setting = saved_bot
    return data


def piece_surface(piece):
    """Картинка фигуры текущего набора; если файла нет — запасной вариант шрифтом."""
    key = (piece_set, piece.symbol())
    if key in _piece_cache:
        return _piece_cache[key]

    img = _piece_images.get((piece.color, piece.piece_type))
    if img is not None:
        _piece_cache[key] = img
        return img

    glyph = PIECE_GLYPHS[piece.piece_type]
    color = WHITE if piece.color == chess.WHITE else BLACK
    surf = text_surf(font_piece, glyph, True, color).convert_alpha()

    if piece.color == chess.WHITE:
        shadow = text_surf(font_piece, glyph, True, (25, 25, 25)).convert_alpha()
        out = pygame.Surface((surf.get_width() + 6, surf.get_height() + 6), pygame.SRCALPHA)
        for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2), (-1, -1), (1, 1), (-1, 1), (1, -1)):
            out.blit(shadow, (3 + dx, 3 + dy))
        out.blit(surf, (3, 3))
        surf = out

    _piece_cache[key] = surf
    return surf


def game_status(board):
    """Текст статуса партии или None, если игра идёт."""
    if board.is_checkmate():
        loser = "чёрные" if board.turn == chess.WHITE else "белые"
        winner = "белые" if board.turn == chess.BLACK else "чёрные"
        return f"Мат! Победа: {winner}"
    if board.is_stalemate():
        return "Пат — ничья"
    if board.is_insufficient_material():
        return "Ничья: мало фигур"
    if board.is_seventyfive_moves():
        return "Ничья: правило 75 ходов"
    if board.is_fivefold_repetition():
        return "Ничья: пятикратное повторение"
    return None


# Оценка хода как на шахматных сайтах:
# ключ -> (значок, цвет кружка, подпись, подпись для легенды)
QUALITY_ORDER = (
    "brilliant", "great", "critical", "book", "best", "excellent",
    "good", "inaccuracy", "mistake", "miss", "blunder",
)
QUALITY_INFO = {
    "brilliant": {"icon": "!!", "vector": "bang2", "color": (38, 194, 163), "label": "Блестящий"},
    "great": {"icon": "!", "vector": "bang", "color": (116, 152, 188), "label": "Замечательный"},
    "critical": {"icon": "!?", "vector": "bangq", "color": (120, 100, 244), "label": "Сложно"},
    "book": {"icon": "book", "vector": "book", "color": (212, 164, 124), "label": "Теоретический"},
    "best": {"icon": "star", "vector": "star", "color": (129, 182, 76), "label": "Лучший"},
    "excellent": {"icon": "thumb", "vector": "thumb", "color": (129, 182, 76), "label": "Отличный"},
    "good": {"icon": "check", "vector": "check", "color": (149, 183, 118), "label": "Неплохой"},
    "inaccuracy": {"icon": "?!", "vector": "qbang", "color": (247, 201, 62), "label": "Неточность"},
    "mistake": {"icon": "?", "vector": "quest", "color": (255, 164, 89), "label": "Ошибка"},
    "miss": {"icon": "cross", "vector": "cross", "color": (252, 116, 104), "label": "Упущенный шанс"},
    "blunder": {"icon": "??", "vector": "quest2", "color": (250, 65, 45), "label": "Зевок"},
}

# База дебютов (ECO): UCI-линия -> (код ECO, название по-русски).
# Ход считается теоретическим, если последовательность ходов — префикс одной из линий;
# под заголовком «ХОДЫ» показывается самое глубокое известное название позиции.
OPENINGS = (
    # Дебюты королевской пешки
    ("e2e4", "B00", "Дебют королевской пешки"),
    ("e2e4 e7e5", "C20", "Открытая игра"),
    ("e2e4 e7e5 g1f3", "C40", "Дебют коня"),
    ("e2e4 e7e5 g1f3 b8c6", "C44", "Открытая игра"),
    ("e2e4 e7e5 g1f3 b8c6 f1b5", "C60", "Испанская партия"),
    ("e2e4 e7e5 g1f3 b8c6 f1b5 a7a6", "C68", "Испанская партия: защита Морфи"),
    ("e2e4 e7e5 g1f3 b8c6 f1b5 a7a6 b5a4 g8f6 e1g1 f8e7", "C84", "Испанская партия: закрытый вариант"),
    ("e2e4 e7e5 g1f3 b8c6 f1b5 g8f6", "C65", "Испанская партия: берлинская защита"),
    ("e2e4 e7e5 g1f3 b8c6 f1b5 g8f6 e1g1 f6e4 d2d4 e4d6", "C67", "Берлинская защита: открытый вариант"),
    ("e2e4 e7e5 g1f3 b8c6 f1c4", "C50", "Итальянская партия"),
    ("e2e4 e7e5 g1f3 b8c6 f1c4 f8c5", "C53", "Итальянская партия: джоко пиано"),
    ("e2e4 e7e5 g1f3 b8c6 f1c4 f8c5 c2c3 g8f6 d2d4 e5d4", "C54", "Итальянская партия: джоко пиано"),
    ("e2e4 e7e5 g1f3 b8c6 f1c4 f8c5 d2d3 g8f6 c2c3 d7d6", "C53", "Итальянская партия: джоко пиано"),
    ("e2e4 e7e5 g1f3 b8c6 f1c4 g8f6", "C55", "Защита двух коней"),
    ("e2e4 e7e5 g1f3 b8c6 f1c4 g8f6 d2d3 f8c5 c2c3 d7d6", "C55", "Защита двух коней"),
    ("e2e4 e7e5 g1f3 b8c6 d2d4", "C44", "Шотландская партия"),
    ("e2e4 e7e5 g1f3 b8c6 d2d4 e5d4 f3d4 g8f6 b1c3 f8b4", "C45", "Шотландская партия: вариант Мизеса"),
    ("e2e4 e7e5 g1f3 g8f6", "C42", "Русская партия"),
    ("e2e4 e7e5 g1f3 g8f6 f3e5 d7d6 e5f3 f6e4 d2d4 d6d5", "C42", "Русская партия: классический вариант"),
    ("e2e4 e7e5 f2f4", "C30", "Королевский гамбит"),
    ("e2e4 e7e5 b1c3", "C25", "Венская партия"),
    ("e2e4 e7e5 f1c4", "C23", "Дебют слона"),
    ("e2e4 e7e5 d2d4", "C21", "Центральный дебют"),
    # Сицилианская защита
    ("e2e4 c7c5", "B20", "Сицилианская защита"),
    ("e2e4 c7c5 g1f3", "B27", "Сицилианская защита: открытый вариант"),
    ("e2e4 c7c5 g1f3 d7d6", "B50", "Сицилианская защита: вариант Кереса"),
    ("e2e4 c7c5 g1f3 d7d6 d2d4 c5d4 f3d4 g8f6 b1c3 a7a6", "B90", "Сицилианская защита: вариант Найдорфа"),
    ("e2e4 c7c5 g1f3 d7d6 d2d4 c5d4 f3d4 g8f6 b1c3 g7g6", "B70", "Сицилианская защита: вариант Дракона"),
    ("e2e4 c7c5 g1f3 b8c6", "B30", "Сицилианская защита: вариант Россолимо"),
    ("e2e4 c7c5 g1f3 b8c6 d2d4 c5d4 f3d4 g8f6 b1c3 e7e5", "B33", "Сицилианская защита: вариант Свешникова"),
    ("e2e4 c7c5 g1f3 e7e6", "B40", "Сицилианская защита: вариант Паульсена"),
    ("e2e4 c7c5 c2c3", "B22", "Сицилианская защита: вариант Алапина"),
    ("e2e4 c7c5 b1c3", "B23", "Сицилианская защита: закрытый вариант"),
    ("e2e4 c7c5 d2d4", "B20", "Сицилианская защита: вариант Смита — Мора"),
    # Французская защита, Каро — Канн, прочие ответы на 1.e4
    ("e2e4 e7e6", "C00", "Французская защита"),
    ("e2e4 e7e6 d2d4", "C01", "Французская защита"),
    ("e2e4 e7e6 d2d4 d7d5", "C01", "Французская защита: открытый вариант"),
    ("e2e4 e7e6 d2d4 d7d5 b1c3 f8b4", "C15", "Французская защита: вариант Винавера"),
    ("e2e4 e7e6 d2d4 d7d5 b1c3 f8b4 e4e5 c7c5 a2a3 b4c3", "C18", "Французская защита: вариант Винавера"),
    ("e2e4 e7e6 d2d4 d7d5 e4e5", "C02", "Французская защита: вариант продвижения"),
    ("e2e4 e7e6 d2d4 d7d5 e4e5 c7c5 c2c3 b8c6 g1f3", "C02", "Французская защита: вариант продвижения"),
    ("e2e4 e7e6 d2d4 d7d5 e4d5 e6d5", "C01", "Французская защита: разменный вариант"),
    ("e2e4 c7c6", "B10", "Защита Каро — Канн"),
    ("e2e4 c7c6 d2d4 d7d5", "B12", "Защита Каро — Канн"),
    ("e2e4 c7c6 d2d4 d7d5 b1c3 d5e4 c3e4 c8f5 e4g3 f5g6", "B18", "Защита Каро — Канн: классический вариант"),
    ("e2e4 c7c6 d2d4 d7d5 e4e5 c8f5 g1f3 e7e6", "B12", "Защита Каро — Канн: вариант продвижения"),
    ("e2e4 d7d6", "B07", "Защита Пирца — Уфимцева"),
    ("e2e4 d7d6 d2d4 g8f6 b1c3 g7g6 f2f4 f8g7 g1f3", "B07", "Защита Пирца — Уфимцева: австрийская атака"),
    ("e2e4 g7g6", "B06", "Современная защита"),
    ("e2e4 g7g6 d2d4 f8g7 b1c3 d7d6 g1f3", "B06", "Современная защита"),
    ("e2e4 d7d5", "B01", "Скандинавская защита"),
    ("e2e4 d7d5 e4d5 d8d5 b1c3 d5a5 d2d4 g8f6", "B01", "Скандинавская защита"),
    ("e2e4 g8f6", "B02", "Защита Алёхина"),
    ("e2e4 g8f6 e4e5 f6d5 d2d4 d7d6 g1f3", "B03", "Защита Алёхина"),
    ("e2e4 b8c6", "B00", "Защита Нимцовича"),
    ("e2e4 b7b6", "B00", "Защита Оуэна"),
    # Ферзевые начала
    ("d2d4", "A40", "Дебют ферзевой пешки"),
    ("d2d4 d7d5", "D00", "Закрытая игра"),
    ("d2d4 d7d5 c2c4", "D06", "Ферзевый гамбит"),
    ("d2d4 d7d5 c2c4 e7e6", "D30", "Ферзевый гамбит: отказанный"),
    ("d2d4 d7d5 c2c4 e7e6 b1c3 g8f6 c1g5 f8e7 e2e3 e8g8", "D37", "Ферзевый гамбит: классический вариант"),
    ("d2d4 d7d5 c2c4 d5c4", "D20", "Ферзевый гамбит: принятый"),
    ("d2d4 d7d5 c2c4 d5c4 g1f3 g8f6 e2e3 e7e6 f1c4 c7c5", "D26", "Ферзевый гамбит: принятый"),
    ("d2d4 d7d5 c2c4 c7c6", "D10", "Славянская защита"),
    ("d2d4 d7d5 c2c4 c7c6 g1f3 g8f6 b1c3 d5c4 a2a4 c8f5", "D15", "Славянская защита"),
    ("d2d4 d7d5 g1f3 g8f6 c1f4", "D02", "Лондонская система"),
    ("d2d4 d7d5 g1f3 g8f6 c1f4 e7e6 e2e3 f8d6 f1d3", "D02", "Лондонская система"),
    ("d2d4 d7d5 c2c4 g8f6", "D06", "Ферзевый гамбит"),
    # Индийские защиты
    ("d2d4 g8f6", "A45", "Индийская защита"),
    ("d2d4 g8f6 c2c4", "A50", "Индийская защита"),
    ("d2d4 g8f6 c2c4 e7e6", "E00", "Индийская защита"),
    ("d2d4 g8f6 c2c4 e7e6 g1f3 b7b6", "E12", "Новоиндийская защита"),
    ("d2d4 g8f6 c2c4 e7e6 g1f3 b7b6 g2g3 c8b7 f1g2 f8e7", "E15", "Новоиндийская защита"),
    ("d2d4 g8f6 c2c4 e7e6 b1c3 f8b4", "E20", "Защита Нимцовича"),
    ("d2d4 g8f6 c2c4 e7e6 b1c3 f8b4 e2e3 e8g8 f1d3 d7d5", "E46", "Защита Нимцовича"),
    ("d2d4 g8f6 c2c4 g7g6", "E60", "Индийская защита: староиндийское начало"),
    ("d2d4 g8f6 c2c4 g7g6 b1c3 f8g7 e2e4 d7d6 g1f3 e8g8", "E90", "Староиндийская защита"),
    ("d2d4 g8f6 c2c4 g7g6 b1c3 d7d5", "D80", "Защита Грюнфельда"),
    ("d2d4 g8f6 c2c4 g7g6 b1c3 d7d5 c4d5 f6d5 e2e4 d5c3 b2c3 f8g7", "D85", "Защита Грюнфельда: разменный вариант"),
    ("d2d4 g8f6 c2c4 c7c5", "A50", "Защита Бенони"),
    ("d2d4 g8f6 c2c4 c7c5 d4d5 e7e6", "A60", "Современная защита Бенони"),
    ("d2d4 g8f6 c2c4 c7c5 d4d5 e7e6 b1c3 e6d5 c4d5 d7d6", "A60", "Современная защита Бенони"),
    ("d2d4 f7f5", "A80", "Голландская защита"),
    ("d2d4 f7f5 g2g3 g8f6 f1g2 e7e6 g1f3 f8e7", "A81", "Голландская защита: ленинградский вариант"),
    ("d2d4 e7e6", "A40", "Дебют ферзевой пешки"),
    ("d2d4 c7c5", "A40", "Староиндийская защита"),
    # Английское начало, Рети, Каталонское, фланговые дебюты
    ("c2c4", "A10", "Английское начало"),
    ("c2c4 e7e5", "A20", "Английское начало: вариант королевской пешки"),
    ("c2c4 e7e5 b1c3 g8f6 g2g3 d7d5 c4d5 f6d5 f1g2 d5b6", "A22", "Английское начало: вариант четырёх коней"),
    ("c2c4 c7c5", "A30", "Английское начало: симметричный вариант"),
    ("c2c4 c7c5 g1f3 g8f6 b1c3 b8c6 g2g3 d7d5 c4d5 f6d5", "A34", "Английское начало: симметричный вариант"),
    ("c2c4 g8f6", "A15", "Английское начало"),
    ("c2c4 g7g6", "A10", "Английское начало"),
    ("g1f3", "A04", "Дебют Рети"),
    ("g1f3 d7d5", "A06", "Дебют Рети"),
    ("g1f3 d7d5 c2c4", "A09", "Дебют Рети"),
    ("g1f3 d7d5 c2c4 e7e6 g2g3 g8f6 f1g2 f8e7 e1g1 e8g8", "A14", "Дебют Рети: улучшенный вариант"),
    ("g1f3 g8f6 c2c4", "A05", "Дебют Рети"),
    ("d2d4 g8f6 c2c4 e7e6 g2g3", "E00", "Каталонское начало"),
    ("d2d4 g8f6 c2c4 e7e6 g2g3 d7d5 f1g2 f8e7 g1f3 e8g8", "E04", "Каталонское начало: открытый вариант"),
    ("b2b3", "A01", "Дебют Ларсена"),
    ("f2f4", "A02", "Дебют Берда"),
    ("b2b4", "A00", "Дебют Сокольского"),
    ("g2g4", "A00", "Дебют Гроба"),
    ("g2g3", "A00", "Дебют Бенко"),
)

OPENING_NAMES = {}
BOOK_PREFIXES = set()
for _line, _eco, _name in OPENINGS:
    _tokens = tuple(_line.split())
    OPENING_NAMES[_tokens] = (_eco, _name)
    for _i in range(1, len(_tokens) + 1):
        BOOK_PREFIXES.add(_tokens[:_i])


def is_book_move(move_stack, move):
    """Ход из дебютного справочника (теоретический)."""
    seq = tuple(m.uci() for m in move_stack) + (move.uci(),)
    return seq in BOOK_PREFIXES


def opening_for(move_stack, upto=None):
    """(код ECO, название дебюта) для позиции после первых upto полуходов или None."""
    n = len(move_stack) if upto is None else min(upto, len(move_stack))
    if n <= 0:
        return None
    seq = tuple(m.uci() for m in move_stack[:n])
    for length in range(len(seq), 0, -1):
        found = OPENING_NAMES.get(seq[:length])
        if found is not None:
            return found
    return None


def display_san(san):
    """Пометка хода коня — буквой «г» (Nf3 → гf3)."""
    return san.replace("N", "г")


def score_to_cp(score):
    """PovScore (за белых) -> оценка в сантипешках; мат -> ±(10000 - 10*ходов)."""
    if score is None:
        return None
    # python-chess 2.0: .pov() возвращает Score (Cp/Mate), старый PovScore — .relative
    relative = getattr(score, "relative", score)
    if relative.is_mate():
        m = relative.mate()
        if m is None:
            return None
        value = 10000 - min(abs(m), 100) * 10
        return float(value if m > 0 else -value)
    cp = relative.score()
    return None if cp is None else float(cp)


def format_eval(cp):
    """Единый формат оценки для шкалы и плашки: '+0.4', '-1.2', '0.0', 'M3', '-M2' или '…'."""
    if cp is None:
        return "…"
    if abs(cp) >= 9000:
        moves = max(1, int(round((10000 - abs(cp)) / 10)))
        return f"M{moves}" if cp > 0 else f"-M{moves}"
    if abs(cp) < 5:
        return "0.0"
    tenths = int((abs(cp) + 5) // 10)
    sign = "+" if cp > 0 else "-"
    return f"{sign}{tenths // 10}.{tenths % 10}"


def classify_move(prev_cp, cur_cp, mover_is_white):
    """Базовая оценка качества хода по потере сантипешек (для стороны, делавшей ход)."""
    if prev_cp is None or cur_cp is None:
        return None
    loss = (prev_cp - cur_cp) if mover_is_white else (cur_cp - prev_cp)
    if loss <= 20:
        return "best"
    if loss <= 60:
        return "good"
    if loss <= 120:
        return "inaccuracy"
    if loss <= 250:
        return "mistake"
    return "blunder"


def win_prob(cp):
    """Вероятность победы в процентах (0..100) по оценке в сантипешках.

    Формула как на Lichess: 50% при равной позиции, плавно к 0/100.
    Удобнее сырых сантипешек: потеря 1 пешки в равной позиции и в уже
    выигранной (+9) значит совершенно разное.
    """
    if cp is None:
        return None
    if abs(cp) >= 9000:
        return 100.0 if cp > 0 else 0.0
    return 50.0 + 50.0 * (2.0 / (1.0 + math.exp(-0.00368208 * cp)) - 1.0)


def classify_move_full(
    prev_cp, cur_cp, mover_is_white,
    is_book=False, is_best=False, gap=None, sacrifice=False,
):
    """Полная классификация хода как на шахматных сайтах (11 категорий).

    prev_cp/cur_cp — оценки позиции до и после хода (сантипешки, за белых);
    is_best — ход совпал с лучшим ходом движка в позиции до хода;
    gap — насколько лучший ход движка лучше второго (сантипешки, для ходящего);
    sacrifice — фигура после хода под боем более дешёвой фигуры без равноценной защиты.

    Потеря считается по вероятности победы (win_prob), а не по сырым
    сантипешкам: в равной позиции неточность начинается с ~5 п.п., ошибка
    с ~12 п.п., зевок с ~22 п.п.; в уже решённой позиции та же потеря
    пешек оценивается мягче.
    """
    if prev_cp is None or cur_cp is None:
        return "book" if is_book else None
    sign = 1.0 if mover_is_white else -1.0
    prev_for = prev_cp * sign      # оценка до хода с точки зрения ходящего
    cur_for = cur_cp * sign        # оценка после хода с точки зрения ходящего
    loss = prev_for - cur_for                       # потеря в сантипешках
    loss_w = win_prob(prev_for) - win_prob(cur_for)  # потеря в процентах победы

    if is_book and loss <= 80:
        return "book"

    missed_mate = prev_for >= 9000 and cur_for < 9000
    missed_win = prev_for >= 500 and cur_for < 300 and loss >= 300
    if missed_mate or missed_win:
        return "miss"
    if loss_w > 22:
        return "blunder"
    if loss_w > 12:
        return "mistake"
    if loss_w > 5:
        return "inaccuracy"
    if loss_w > 2.5:
        return "good"
    # Потери почти нет: «хорошие» категории
    if not is_best:
        return "excellent"
    if sacrifice and cur_for >= -50:
        return "brilliant"
    if cur_for >= 9000:
        # мат найден (или мат остался матом) — это лучший/переломный ход
        return "great" if prev_for < 9000 else "best"
    if gap is not None and gap >= 180:
        if prev_for <= 50 and cur_for >= 150:
            return "great"       # переломный ход
        return "critical"        # единственный хороший ход
    if prev_for <= -100 and cur_for >= 0:
        return "great"           # спасение из плохой позиции
    return "best"


def is_sacrifice_move(board, ply, start_fen=None):
    """Жертва: после хода номер ply (1..N) фигура (не пешка) под боем более дешёвой фигуры."""
    if ply < 1 or ply > len(board.move_stack):
        return False
    move = board.move_stack[ply - 1]
    after = board_after_plies(board.move_stack, ply, start_fen)
    piece = after.piece_at(move.to_square)
    if piece is None or piece.piece_type in (chess.KING, chess.PAWN):
        return False
    values = {
        chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3,
        chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0,
    }
    all_attackers = [
        sq for sq in after.attackers(not piece.color, move.to_square)
        if after.piece_at(sq) is not None
    ]
    if not all_attackers:
        return False
    piece_value = values[piece.piece_type]
    defenders = [
        sq for sq in after.attackers(piece.color, move.to_square)
        if after.piece_at(sq) is not None
    ]
    min_defend = min(
        (values[after.piece_at(sq).piece_type] for sq in defenders), default=99
    )
    # Король может брать только совсем незащищённую фигуру
    non_king = [
        sq for sq in all_attackers
        if after.piece_at(sq).piece_type != chess.KING
    ]
    if non_king:
        min_attack = min(values[after.piece_at(sq).piece_type] for sq in non_king)
        return min_attack < piece_value and (
            not defenders or min_attack < min_defend
        )
    return min_defend == 99


def format_bar_eval(cp):
    """Надпись на шкале — тот же формат, что и в плашке оценки."""
    return format_eval(cp)


_eval_bar_cache = {}


def draw_eval_bar(screen, cp):
    """Шкала-«ползунок» слева от доски: тёмный верх, белый низ, число внизу.

    Готовая шкала кэшируется по оценке: перерисовывается только при смене оценки.
    """
    cp_key = cp if (cp is None or abs(cp) < 9000) else (9000 if cp > 0 else -9000)
    key = (cp_key, font_bar)
    surf = _eval_bar_cache.get(key)
    if surf is None:
        bar = pygame.Rect(0, 0, BAR_W, BOARD)
        radius = 7
        if cp is None:
            share = 0.5
        elif abs(cp) >= 9000:
            share = 1.0 if cp > 0 else 0.0
        else:
            share = 0.5 + 0.5 * math.tanh(cp / 400.0)
        white_h = int(round(BOARD * share))
        surf = pygame.Surface((BAR_W, BOARD), pygame.SRCALPHA)
        if white_h >= BOARD - 3:
            pygame.draw.rect(surf, BAR_LIGHT, bar, border_radius=radius)
        elif white_h <= 3:
            pygame.draw.rect(surf, BAR_DARK, bar, border_radius=radius)
        else:
            pygame.draw.rect(surf, BAR_DARK, bar, border_radius=radius)
            white_rect = pygame.Rect(bar.x, bar.bottom - white_h, bar.width, white_h)
            pygame.draw.rect(
                surf, BAR_LIGHT, white_rect,
                border_top_left_radius=0, border_top_right_radius=0,
                border_bottom_left_radius=radius, border_bottom_right_radius=radius,
            )
        # число внизу шкалы: тёмное, если под ним белая часть, и светлое на тёмной.
        # Цифры занимают примерно 8..21 px от нижнего края шкалы, их середина — 15 px.
        text = format_bar_eval(cp)
        text_color = BAR_DARK if white_h >= 15 else (245, 245, 248)
        label = text_surf(font_bar, text, True, text_color)
        if label is not None:
            label_rect = label.get_rect(midbottom=(BAR_W // 2, BOARD - 6))
            surf.blit(label, label_rect)
        if len(_eval_bar_cache) > 96:
            _eval_bar_cache.clear()
        _eval_bar_cache[key] = surf
    screen.blit(surf, (BAR_X, MARGIN))


def draw_verity(surface, cx, cy, r, with_body=True):
    """Жёлтая Верити (голова змейки с ушками, глазами и улыбкой) радиуса r."""
    s = r / 13.0

    def pt(dx, dy):
        return (cx + dx * s, cy + dy * s)

    if with_body:
        # туловище: два жёлтых сегмента слева-снизу от головы
        for bx, by, br, col in (
            (-1.35, 0.45, 0.60, VERITY_YELLOW_MID),
            (-2.05, 0.62, 0.42, VERITY_YELLOW_DARK),
        ):
            pygame.draw.circle(
                surface, col,
                (int(round(cx + bx * r)), int(round(cy + by * r))),
                max(1, int(round(br * r))),
            )
    # уши-треугольники
    for sign in (-1, 1):
        ear = [pt(sign * 11, -4), pt(sign * 11, -16), pt(sign * 1, -10)]
        pygame.draw.polygon(surface, VERITY_YELLOW, ear)
        pygame.draw.polygon(surface, VERITY_FACE, ear, 1)
    # голова
    pygame.draw.circle(surface, VERITY_YELLOW, (int(round(cx)), int(round(cy))), r)
    pygame.draw.circle(surface, VERITY_FACE, (int(round(cx)), int(round(cy))), r, 1)
    # глаза
    eye_r = max(1, int(round(2 * s)))
    for sign in (-1, 1):
        ex, ey = pt(sign * 4, -3)
        pygame.draw.circle(
            surface, VERITY_FACE, (int(round(ex)), int(round(ey))), eye_r
        )
    # широкая улыбка
    smile = pygame.Rect(
        round(cx - 8 * s), round(cy - 3 * s), round(16 * s), round(11 * s)
    )
    pygame.draw.arc(
        surface, VERITY_FACE, smile, math.pi, 2 * math.pi,
        max(1, int(round(3 * s))),
    )


_verity_small_cache = {}


def verity_small_surface(r=17, with_body=True):
    """Готовая картинка Верити радиуса r (кэш для шапки панели)."""
    key = (r, with_body)
    surf = _verity_small_cache.get(key)
    if surf is None:
        half = int(math.ceil(r * 2.7)) + 2
        surf = pygame.Surface((half * 2, half * 2), pygame.SRCALPHA)
        draw_verity(surf, half, half, r, with_body)
        _verity_small_cache[key] = surf
    return surf


def verity_logo_surface(size=64):
    """Квадратный логотип-значок с Верити (для иконки окна)."""
    surf = pygame.Surface((size, size), pygame.SRCALPHA)
    k = size / 64.0
    draw_verity(surf, 44 * k, 38 * k, max(4, int(round(18 * k))))
    return surf


def draw_coords(screen):
    """Буквы файлов (a–h) и цифры горизонталей (1–8) по краям доски.

    Буквы — в правом нижнем углу клеток нижнего ряда, цифры — в левом верхнем
    углу клеток левого столбца. Цвет текста противоположен цвету клетки.
    Учитывает переворот доски (FLIPPED).
    """
    if font_coord is None:
        return
    files = "abcdefgh"
    if COORDS_OUTSIDE:
        # Координаты снаружи доски: буквы под доской, цифры слева от неё
        for col in range(8):
            cx = BOARD_X + col * CELL + CELL // 2
            label = text_surf(font_coord, files[col], True, (168, 170, 188))
            screen.blit(label, label.get_rect(midtop=(cx, MARGIN + BOARD + 2)))
        for row in range(8):
            cy = MARGIN + row * CELL + CELL // 2
            label = text_surf(font_coord, str(8 - row), True, (168, 170, 188))
            screen.blit(label, label.get_rect(midright=(BOARD_X - 11, cy)))
        return
    # Буквы файлов вдоль нижнего ряда: a…h слева направо — при перевороте
    # доски они остаются на тех же местах и не переворачиваются.
    for col in range(8):
        sq = chess.square(7 - col, 7) if FLIPPED else chess.square(col, 0)
        rect = square_rect(sq)
        light = col % 2 == 1
        color = DARK if light else LIGHT
        label = text_surf(font_coord, files[col], True, color)
        screen.blit(label, (rect.right - label.get_width() - 3, rect.bottom - label.get_height() - 1))
    # Цифры горизонталей вдоль левого столбца: 8 сверху, 1 снизу —
    # при перевороте доски они остаются на тех же местах и не переворачиваются.
    for row in range(8):
        label_rank = 7 - row
        sq = chess.square(7, row) if FLIPPED else chess.square(0, 7 - row)
        rect = square_rect(sq)
        light = label_rank % 2 == 1
        color = DARK if light else LIGHT
        label = text_surf(font_coord, str(label_rank + 1), True, color)
        screen.blit(label, (rect.x + 3, rect.y + 1))


_quality_icon_cache = {}


def _icon_font(r):
    """Шрифт для текстовых значков (!, ?, !!, ?!) в зависимости от размера кружка."""
    if r >= 11 and font_icon_board is not None:
        return font_icon_board
    if r >= 9 and font_icon_big is not None:
        return font_icon_big
    if font_icon_small is not None:
        return font_icon_small
    return font_icon_big or font_icon_board


def _draw_vector_icon(surf, kind, ink, bg, c, R):
    """Векторный значок качества хода на кружке (surf — в сверхвысоком разрешении).

    Все значки рисуются примитивами в сетке 24×24 (как SVG-иконки) и
    масштабируются под радиус кружка R, поэтому остаются чёткими и с одинаковой
    толщиной штриха при любом размере — от строки ходов до крупного кружка.
    bg используется для «вырезания» деталей (прозрачный цвет при рисовании
    значка на отдельном слое).
    """
    k = R * 0.66 / 12.0

    def p(x, y):
        return (c + (x - 12.0) * k, c + (y - 12.0) * k)

    def width(px):
        return max(2, int(round(px * k)))

    def thick_line(a, b, px, mapper=p, kk=k):
        w = max(2, int(round(px * kk)))
        pygame.draw.line(surf, ink, mapper(*a), mapper(*b), w)
        rad = max(1, int(round(w / 2.0)))
        pygame.draw.circle(surf, ink, mapper(*a), rad)
        pygame.draw.circle(surf, ink, mapper(*b), rad)

    def cubic(pts, t):
        (x0, y0), (x1, y1), (x2, y2), (x3, y3) = pts
        mt = 1.0 - t
        a, b, cc, d = mt * mt * mt, 3.0 * mt * mt * t, 3.0 * mt * t * t, t * t * t
        return (
            a * x0 + b * x1 + cc * x2 + d * x3,
            a * y0 + b * y1 + cc * y2 + d * y3,
        )

    def sub(gx, gy, scale):
        """Преобразователь локальной сетки 24×24 во вспомогательный значок."""
        def mapper(x, y):
            return p(gx + (x - 12.0) * scale, gy + (y - 12.0) * scale)
        return mapper, k * scale

    def draw_bang(mapper, kk):
        """Восклицательный знак: сужающаяся книзу стойка с округлыми концами и точка."""
        y0, y1 = 3.1, 14.3
        w0, w1 = 4.1, 3.0
        top = y0 + w0 / 2.0
        bot = y1 - w1 / 2.0
        pygame.draw.polygon(surf, ink, [
            mapper(12.0 - w0 / 2.0, top),
            mapper(12.0 + w0 / 2.0, top),
            mapper(12.0 + w1 / 2.0, bot),
            mapper(12.0 - w1 / 2.0, bot),
        ])
        pygame.draw.circle(surf, ink, mapper(12.0, top), max(1.0, w0 / 2.0 * kk))
        pygame.draw.circle(surf, ink, mapper(12.0, bot), max(1.0, w1 / 2.0 * kk))
        pygame.draw.circle(surf, ink, mapper(12.0, 18.9), max(1.0, 2.4 * kk))

    def draw_quest(mapper, kk):
        """Вопросительный знак: плавный крючок из кривых Безье с округлым штрихом и точка."""
        segs = (
            ((7.9, 9.0), (7.9, 6.0), (9.6, 4.4), (12.0, 4.4)),
            ((12.0, 4.4), (14.6, 4.4), (16.4, 6.0), (16.4, 8.8)),
            ((16.4, 8.8), (16.4, 11.2), (14.3, 12.3), (12.8, 13.4)),
        )
        pts = []
        for seg in segs:
            for j in range(13):
                pts.append(mapper(*cubic(seg, j / 12.0)))
        pts.append(mapper(12.2, 14.8))
        w = max(2, int(round(3.5 * kk)))
        rad = max(1, int(round(w / 2.0)))
        for i in range(len(pts) - 1):
            pygame.draw.line(surf, ink, pts[i], pts[i + 1], w)
        for pt in pts:
            pygame.draw.circle(surf, ink, pt, rad)
        pygame.draw.circle(surf, ink, mapper(12.0, 19.0), max(1.0, 2.4 * kk))

    if kind == "bang":
        draw_bang(p, k)
    elif kind == "bang2":
        draw_bang(*sub(7.5, 12.0, 0.94))
        draw_bang(*sub(16.5, 12.0, 0.94))
    elif kind == "quest":
        draw_quest(p, k)
    elif kind == "quest2":
        draw_quest(*sub(6.4, 12.0, 0.84))
        draw_quest(*sub(17.3, 12.0, 0.84))
    elif kind == "bangq":
        draw_bang(*sub(6.5, 12.0, 0.82))
        draw_quest(*sub(14.2, 12.0, 0.82))
    elif kind == "qbang":
        draw_quest(*sub(9.6, 12.0, 0.82))
        draw_bang(*sub(17.5, 12.0, 0.82))
    elif kind == "star":
        cx, cy, ro, ri = 12.0, 12.3, 10.4, 4.6
        pts = []
        for i in range(10):
            ang = -math.pi / 2 + i * math.pi / 5
            rad = ro if i % 2 == 0 else ri
            pts.append((cx + rad * math.cos(ang), cy + rad * math.sin(ang)))
        pygame.draw.polygon(surf, ink, [p(x, y) for x, y in pts])
        # слегка скруглённые кончики лучей
        for x, y in pts:
            if (x - cx) ** 2 + (y - cy) ** 2 > ((ro + ri) / 2.0) ** 2:
                pygame.draw.circle(surf, ink, p(x, y), max(1.0, 0.55 * k))
    elif kind == "check":
        thick_line((4.6, 12.5), (9.6, 17.5), 3.5)
        thick_line((9.6, 17.5), (19.4, 6.5), 3.5)
    elif kind == "cross":
        thick_line((6.2, 6.2), (17.8, 17.8), 3.5)
        thick_line((17.8, 6.2), (6.2, 17.8), 3.5)
    elif kind == "book":
        left = [p(11.1, 6.6), p(7.4, 4.9), p(4.5, 5.5), p(4.5, 17.3),
                p(7.4, 16.7), p(11.1, 18.4)]
        right = [p(12.9, 6.6), p(16.6, 4.9), p(19.5, 5.5), p(19.5, 17.3),
                 p(16.6, 16.7), p(12.9, 18.4)]
        pygame.draw.polygon(surf, ink, left)
        pygame.draw.polygon(surf, ink, right)
        # корешок и строки «текста» — вырезаются цветом фона
        pygame.draw.line(surf, bg, p(12, 6.2), p(12, 18.8), width(1.5))
        w2 = max(1, width(0.95))
        for yy in (8.6, 11.0, 13.4):
            pygame.draw.line(surf, bg, p(6.4, yy - 0.5), p(9.8, yy + 0.3), w2)
            pygame.draw.line(surf, bg, p(14.2, yy + 0.3), p(17.6, yy - 0.5), w2)
    elif kind == "thumb":
        # манжета
        a, b = p(3.8, 10.4), p(6.8, 19.2)
        pygame.draw.rect(
            surf, ink,
            pygame.Rect(round(a[0]), round(a[1]), max(1, round(b[0] - a[0])), max(1, round(b[1] - a[1]))),
            border_radius=max(1, round(1.0 * k)),
        )
        # ладонь
        a, b = p(7.6, 10.2), p(18.2, 19.2)
        pygame.draw.rect(
            surf, ink,
            pygame.Rect(round(a[0]), round(a[1]), max(1, round(b[0] - a[0])), max(1, round(b[1] - a[1]))),
            border_radius=max(2, round(2.2 * k)),
        )
        # большой палец
        thumb = [
            p(9.4, 12.0), p(10.4, 7.2), p(11.4, 4.4),
            p(13.8, 4.2), p(14.8, 5.8), p(13.8, 9.4), p(13.8, 12.0),
        ]
        pygame.draw.polygon(surf, ink, thumb)
        pygame.draw.circle(surf, ink, p(12.6, 6.0), max(2, round(1.9 * k)))
        # линии пальцев
        w = max(1, width(0.9))
        for yy in (13.2, 15.6):
            pygame.draw.line(surf, bg, p(14.8, yy), p(17.2, yy), w)


def _draw_circle_shaded(surf, c, color):
    """Круг с лёгким вертикальным градиентом: светлее сверху, темнее снизу."""
    size = surf.get_width()
    r0, g0, b0 = color
    for y in range(size):
        dy = (y + 0.5 - c) / c
        if dy <= -1.0 or dy >= 1.0:
            continue
        half = math.sqrt(max(0.0, 1.0 - dy * dy)) * c
        if dy < 0:
            t = (-dy) ** 1.6 * 0.26
            col = (
                int(r0 + (255 - r0) * t),
                int(g0 + (255 - g0) * t),
                int(b0 + (255 - b0) * t),
            )
        else:
            t = dy ** 1.7 * 0.20
            col = (int(r0 * (1.0 - t)), int(g0 * (1.0 - t)), int(b0 * (1.0 - t)))
        x0 = max(0, int(round(c - half)))
        x1 = min(size - 1, int(round(c + half)))
        if x1 >= x0:
            pygame.draw.line(surf, col, (x0, y), (x1, y))


def quality_icon_surface(quality, r, font=None):
    """Кэшированный кружок радиуса r с белым векторным значком качества хода."""
    info = QUALITY_INFO.get(quality)
    if info is None:
        return None
    kind = info.get("vector")
    if kind is None and font is None:
        font = _icon_font(r)
    key = (quality, r, 0 if kind is not None else id(font))
    cached = _quality_icon_cache.get(key)
    if cached is not None:
        return cached
    ss = 4                              # сверхвысокое разрешение для чётких краёв
    size = 2 * r * ss
    surf = pygame.Surface((size, size), pygame.SRCALPHA)
    c = r * ss
    color = info["color"]
    _draw_circle_shaded(surf, c, color)
    if kind is not None:
        layer = pygame.Surface((size, size), pygame.SRCALPHA)
        _draw_vector_icon(layer, kind, (255, 255, 255, 255), (0, 0, 0, 0), c, c)
        surf.blit(layer, (0, 0))
    else:
        # запасной вариант для значков без векторного описания
        if font is None:
            font = pygame.font.Font(None, max(10, int(r * 1.6)))
        icon = text_surf(font, info.get("icon", "?"), True, (255, 255, 255))
        iw, ih = icon.get_size()
        max_w = c * 1.62
        max_h = c * 1.42
        scale = min(max_w / max(1, iw), max_h / max(1, ih), 1.0)
        if scale < 1.0:
            icon = pygame.transform.smoothscale(
                icon, (max(1, int(iw * scale)), max(1, int(ih * scale)))
            )
        surf.blit(icon, icon.get_rect(center=(c, c)))
    surf = pygame.transform.smoothscale(surf, (2 * r, 2 * r))
    _quality_icon_cache[key] = surf
    return surf


def draw_quality_icon(screen, cx, cy, r, quality):
    """Цветной кружок с белым значком качества хода."""
    surf = quality_icon_surface(quality, r)
    if surf is None:
        return
    screen.blit(surf, (int(round(cx - r)), int(round(cy - r))))


def apply_move(board, move, move_log):
    move_log.append(board.san(move))
    board.push(move)


def undo_move(board, move_log, engine_enabled, player_color):
    """Отменяет ход (против ИИ — сразу свой ход и ответ ИИ)."""
    if not board.move_stack:
        return
    board.pop()
    if move_log:
        move_log.pop()
    if engine_enabled:
        # откатываем до хода человека
        while board.move_stack and board.turn != player_color:
            board.pop()
            if move_log:
                move_log.pop()


# ---------------------------------------------------------------- звуки

SAMPLE_RATE = 44100


def samples_to_wav(samples):
    """Упаковывает список чисел [-1..1] в WAV-файл в памяти."""
    frames = bytearray()
    for value in samples:
        clamped = max(-1.0, min(1.0, value))
        frames += struct.pack("<h", int(clamped * 32767))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(SAMPLE_RATE)
        wav_file.writeframes(bytes(frames))
    buf.seek(0)
    return buf


def _soft_tone(t, freq, decay, attack=900.0):
    """Мягкий затухающий тон с быстрой атакой."""
    env = math.exp(-t * decay) * (1.0 - math.exp(-t * attack))
    return env * (
        math.sin(2 * math.pi * freq * t)
        + 0.3 * math.sin(2 * math.pi * freq * 2 * t)
        + 0.1 * math.sin(2 * math.pi * freq * 3 * t)
    )


def synth_move():
    """Короткий мягкий «стук» деревянной фигуры."""
    duration = 0.1
    n = int(SAMPLE_RATE * duration)
    samples = []
    for i in range(n):
        t = i / SAMPLE_RATE
        env = math.exp(-t * 55.0) * (1.0 - math.exp(-t * 1200.0))
        tone = (
            0.65 * math.sin(2 * math.pi * 180 * t)
            + 0.3 * math.sin(2 * math.pi * 390 * t)
            + 0.12 * math.sin(2 * math.pi * 720 * t)
        )
        click = random.uniform(-1.0, 1.0) * math.exp(-t * 180.0) * 0.35
        samples.append((tone * env + click) * 0.55)
    return samples_to_wav(samples)


def synth_check():
    """Два колокольчика-предупреждения: ля5 → ми6."""
    duration = 0.5
    n = int(SAMPLE_RATE * duration)
    notes = ((0.0, 880.0), (0.13, 1318.5))
    samples = []
    for i in range(n):
        t = i / SAMPLE_RATE
        value = 0.0
        for start, freq in notes:
            if t >= start:
                value += 0.42 * _soft_tone(t - start, freq, decay=7.0)
        samples.append(value)
    return samples_to_wav(samples)


def synth_mate():
    """Короткая победная арпеджио: до5 → ми5 → соль5 → до6."""
    duration = 0.9
    n = int(SAMPLE_RATE * duration)
    notes = ((0.0, 523.25), (0.11, 659.25), (0.22, 783.99), (0.33, 1046.5))
    samples = []
    for i in range(n):
        t = i / SAMPLE_RATE
        value = 0.0
        for start, freq in notes:
            if t >= start:
                value += 0.32 * _soft_tone(t - start, freq, decay=5.5)
        samples.append(value)
    return samples_to_wav(samples)


def synth_capture():
    """Более резкий «щелчок» взятия: короткий шум и низкий удар."""
    duration = 0.14
    n = int(SAMPLE_RATE * duration)
    samples = []
    for i in range(n):
        t = i / SAMPLE_RATE
        env = math.exp(-t * 42.0) * (1.0 - math.exp(-t * 2000.0))
        body = (
            0.55 * math.sin(2 * math.pi * 140 * t)
            + 0.25 * math.sin(2 * math.pi * 520 * t)
        )
        click = random.uniform(-1.0, 1.0) * math.exp(-t * 90.0) * 0.55
        samples.append((body * env + click) * 0.62)
    return samples_to_wav(samples)


def synth_castle():
    """Рокировка: два быстрых деревянных стука подряд."""
    duration = 0.24
    n = int(SAMPLE_RATE * duration)
    samples = []
    for i in range(n):
        t = i / SAMPLE_RATE
        value = 0.0
        for start, freq, amp in ((0.0, 170.0, 0.5), (0.09, 200.0, 0.42)):
            if t >= start:
                tt = t - start
                env = math.exp(-tt * 55.0) * (1.0 - math.exp(-tt * 1200.0))
                value += amp * env * (
                    math.sin(2 * math.pi * freq * tt)
                    + 0.3 * math.sin(2 * math.pi * freq * 2.2 * tt)
                )
        samples.append(value * 0.6)
    return samples_to_wav(samples)


def synth_end():
    """Спокойное завершение партии (ничья или время вышло): два тона вниз."""
    duration = 0.7
    n = int(SAMPLE_RATE * duration)
    notes = ((0.0, 659.25), (0.18, 440.0))
    samples = []
    for i in range(n):
        t = i / SAMPLE_RATE
        value = 0.0
        for start, freq in notes:
            if t >= start:
                value += 0.36 * _soft_tone(t - start, freq, decay=6.0)
        samples.append(value)
    return samples_to_wav(samples)


SOUND_SYNTHS = {
    "move": synth_move, "capture": synth_capture, "castle": synth_castle,
    "check": synth_check, "mate": synth_mate, "end": synth_end,
}


def build_sounds():
    """Создаёт звуки: готовые WAV из assets/sounds, иначе синтез в памяти.

    Готовые файлы избавляют от ~0.25 с синтеза на Python при каждом запуске
    (на Android это заметно растягивало старт).
    """
    sounds = {name: None for name in SOUND_SYNTHS}
    try:
        if not pygame.mixer.get_init():
            pygame.mixer.init(frequency=SAMPLE_RATE, size=-16, channels=1, buffer=512)
        sound_dir = resource_path("assets", "sounds")
        for name, synth in SOUND_SYNTHS.items():
            path = os.path.join(sound_dir, name + ".wav")
            if os.path.isfile(path):
                sound = pygame.mixer.Sound(path)
            else:
                sound = pygame.mixer.Sound(file=synth())
            sound.set_volume(0.6)
            sounds[name] = sound
    except Exception:
        # нет звуковой карты / mixer не запустился — просто играем молча
        pass
    return sounds


# ---------------------------------------------------------------- движок

class EnginePlayer:
    """Stockfish в отдельном потоке, чтобы окно не замирало."""

    def __init__(self, path, skill, movetime=0.6, threads=None, hash_mb=None):
        self.path = path
        engine_kwargs = {}
        if sys.platform == "win32":
            # Оконный ChessAn.exe без консоли: без CREATE_NO_WINDOW Stockfish
            # открывает собственное чёрное окно терминала.
            engine_kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
        self.engine = chess.engine.SimpleEngine.popen_uci(path, **engine_kwargs)
        self.movetime = movetime
        self.skill = max(0, min(20, int(skill)))
        # Ресурсы движка (для Stockfish и других UCI-движков с опциями Threads/Hash):
        # меньше потоков и памяти — тише ноутбук, больше — сильнее анализ.
        self.threads = threads
        self.hash_mb = hash_mb
        # Время анализа позиции: больше времени — точнее оценка ходов
        # (переопределяется переменной окружения CHESSAN_EVAL_TIME).
        self.eval_time = float(os.environ.get("CHESSAN_EVAL_TIME", "0.6"))
        self.eval_counter = 0
        self.eval_results = queue.Queue()
        self.requests = queue.Queue()
        self.results = queue.Queue()
        self.generation = 0
        self.busy = False
        self._worker = threading.Thread(target=self._run, daemon=True)
        self._worker.start()
        self.set_skill(self.skill)
        if threads is not None or hash_mb is not None:
            self.set_options({"Threads": threads, "Hash": hash_mb})

    def _run(self):
        while True:
            req = self.requests.get()
            if req is None:
                break
            kind = req[0]
            if kind == "skill":
                try:
                    if "Skill Level" in self.engine.options:
                        self.engine.configure({"Skill Level": req[1]})
                except Exception:
                    pass
            elif kind == "options":
                try:
                    wanted = req[1] or {}
                    opts = {
                        k: v for k, v in wanted.items()
                        if v is not None and k in self.engine.options
                    }
                    if opts:
                        self.engine.configure(opts)
                except Exception:
                    pass
            elif kind == "play":
                _, gen, board_copy = req
                try:
                    result = self.engine.play(
                        board_copy, chess.engine.Limit(time=self.movetime)
                    )
                    self.results.put((gen, result.move, None))
                except Exception as exc:
                    self.results.put((gen, None, exc))
            elif kind == "eval":
                _, req_id, board_copy = req
                try:
                    if board_copy.is_checkmate():
                        mate_cp = 10000 if board_copy.turn == chess.BLACK else -10000
                        payload = {
                            "score": chess.engine.PovScore(chess.engine.Cp(mate_cp), chess.WHITE),
                            "best": None,
                            "second": None,
                            "lines": [],
                        }
                    elif board_copy.is_game_over():
                        payload = {
                            "score": chess.engine.PovScore(chess.engine.Cp(0), chess.WHITE),
                            "best": None,
                            "second": None,
                            "lines": [],
                        }
                    else:
                        # Оценку считаем на полной силе: при Skill Level < 20
                        # Stockfish искажает счёт (иногда выдаёт cp 0). Сила игры
                        # при этом не меняется — options действуют только на этот анализ.
                        # Multipv=3: лучший ход, отрыв от второго для классификации
                        # и топ-3 линии для подсказки/вкладки «Линии».
                        info = self.engine.analyse(
                            board_copy,
                            chess.engine.Limit(time=self.eval_time),
                            multipv=3,
                            options={"Skill Level": 20},
                        )
                        lines = info if isinstance(info, list) else [info]
                        top = lines[0] if lines else {}
                        score = top.get("score")
                        if score is not None:
                            score = score.pov(chess.WHITE)
                        pv = top.get("pv") or []
                        best_move = pv[0].uci() if pv else None
                        second = None
                        if len(lines) > 1 and lines[1].get("score") is not None:
                            second = lines[1]["score"].pov(chess.WHITE)
                        pv_lines = []
                        for item in lines[:3]:
                            item_score = item.get("score")
                            item_pv = item.get("pv") or []
                            if item_score is None or not item_pv:
                                continue
                            cp_line = score_to_cp(item_score.pov(chess.WHITE))
                            if cp_line is None:
                                continue
                            pv_lines.append({
                                "cp": cp_line,
                                "uci": [m.uci() for m in item_pv[:12]],
                            })
                        pv_lines.sort(key=lambda ln: -ln["cp"])
                        payload = {
                            "score": score, "best": best_move,
                            "second": second, "lines": pv_lines,
                        }
                    self.eval_results.put((req_id, payload, None))
                except Exception as exc:
                    self.eval_results.put((req_id, None, exc))
        try:
            self.engine.quit()
        except Exception:
            pass

    def set_skill(self, skill):
        self.skill = max(0, min(20, int(skill)))
        self.requests.put(("skill", self.skill))

    def set_movetime(self, seconds):
        """Время на ход (сек) для следующего поиска хода бота (уже идущий поиск не меняется)."""
        try:
            value = float(seconds)
        except (TypeError, ValueError):
            return
        self.movetime = max(0.05, min(10.0, value))

    def set_options(self, options):
        """Меняет ресурсы движка (Threads, Hash и т.п.) в потоке движка."""
        if not options:
            return
        if options.get("Threads") is not None:
            self.threads = int(options["Threads"])
        if options.get("Hash") is not None:
            self.hash_mb = int(options["Hash"])
        self.requests.put(("options", dict(options)))

    def think(self, board):
        self.generation += 1
        self.busy = True
        self.requests.put(("play", self.generation, board.copy()))

    def cancel(self):
        self.generation += 1
        self.busy = False

    def poll(self):
        """Возвращает (move, error) для актуального поиска или None."""
        while True:
            try:
                gen, move, err = self.results.get_nowait()
            except queue.Empty:
                return None
            if gen == self.generation and self.busy:
                self.busy = False
                return move, err

    def request_eval(self, board):
        """Ставит в очередь оценку позиции (PovScore за белых придёт в poll_eval)."""
        self.eval_counter += 1
        req_id = self.eval_counter
        self.requests.put(("eval", req_id, board.copy()))
        return req_id

    def poll_eval(self):
        found = []
        while True:
            try:
                found.append(self.eval_results.get_nowait())
            except queue.Empty:
                return found

    def close(self):
        self.cancel()
        self.requests.put(None)


# ---------------------------------------------------------------- материал, часы, импорт/экспорт

def material_info(board):
    """Сбитые фигуры и материальный перевес.

    Возвращает словарь: captured_by_white / captured_by_black (списки chess.Piece),
    white_value / black_value и diff (diff > 0 — белые впереди).
    """
    on_board = {chess.WHITE: {}, chess.BLACK: {}}
    for piece in board.piece_map().values():
        counts = on_board[piece.color]
        counts[piece.piece_type] = counts.get(piece.piece_type, 0) + 1
    result = {
        "captured_by_white": [], "captured_by_black": [],
        "white_value": 0, "black_value": 0, "diff": 0,
    }
    for color, key, value_key in (
        (chess.BLACK, "captured_by_white", "white_value"),
        (chess.WHITE, "captured_by_black", "black_value"),
    ):
        missing = []
        for pt in (chess.PAWN, chess.KNIGHT, chess.BISHOP, chess.ROOK, chess.QUEEN):
            lost = max(0, STARTING_COUNTS[pt] - on_board[color].get(pt, 0))
            missing.extend([pt] * lost)
        # Превращённые пешки: лишние фигуры (сверх начального числа) уменьшают
        # число «пропавших» пешек, чтобы превращение не считалось взятием.
        extra = sum(
            max(0, on_board[color].get(pt, 0) - STARTING_COUNTS[pt])
            for pt in (chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT)
        )
        while extra > 0 and chess.PAWN in missing:
            missing.remove(chess.PAWN)
            extra -= 1
        missing.sort(key=lambda pt: (PIECE_VALUES[pt], pt))
        result[key] = [chess.Piece(pt, color) for pt in missing]
        result[value_key] = sum(PIECE_VALUES[pt] for pt in missing)
    result["diff"] = result["white_value"] - result["black_value"]
    return result


def format_clock(seconds):
    """Время на часах: 'M:SS', а при менее 20 секунд — 'SS.d' с десятыми."""
    if seconds is None:
        return "∞"
    seconds = max(0.0, float(seconds))
    if seconds < 20:
        return f"{seconds:.1f}"
    total = int(seconds + 0.999)
    return f"{total // 60}:{total % 60:02d}"


def new_clock(tc_index):
    """Часы для контроля времени TIME_CONTROLS[tc_index]."""
    name, base, inc = TIME_CONTROLS[tc_index]
    now = time.time()
    return {
        "idx": tc_index, "name": name, "base": base, "inc": inc,
        "w": float(base) if base is not None else None,
        "b": float(base) if base is not None else None,
        "turn": "w", "last": now, "running": base is not None, "flagged": None,
    }


def clock_tick(clock, now=None):
    """Списывает время с часов стороны, чей ход. Возвращает 'w'/'b' при флажке."""
    if clock is None or clock["base"] is None:
        return None
    if clock["flagged"] or not clock["running"]:
        return clock["flagged"]
    now = time.time() if now is None else now
    elapsed = max(0.0, now - clock["last"])
    clock["last"] = now
    key = clock["turn"]
    clock[key] = max(0.0, clock[key] - elapsed)
    if clock[key] <= 0.0:
        # Время вышло у стороны key — она проиграла
        clock["flagged"] = "b" if key == "w" else "w"
        clock["running"] = False
    return clock["flagged"]


def clock_after_move(clock, mover_color, now=None):
    """После хода: добавляет добавление за ход и передаёт часы сопернику."""
    if clock is None or clock["base"] is None or clock["flagged"]:
        return
    now = time.time() if now is None else now
    clock_tick(clock, now)
    if clock["flagged"]:
        return
    key = "w" if mover_color == chess.WHITE else "b"
    clock[key] = (clock[key] or 0.0) + clock["inc"]
    clock["turn"] = "b" if key == "w" else "w"
    clock["last"] = now


def _run_hidden(args, input_bytes=None):
    kwargs = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
    if input_bytes is not None:
        kwargs["input"] = input_bytes
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    return subprocess.run(args, **kwargs)


_win_clip = None


def _win_clipboard_api():
    """Win32 API буфера обмена через ctypes (мгновенно, без subprocess)."""
    global _win_clip
    if _win_clip is not None:
        return _win_clip
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL
    _win_clip = (user32, kernel32)
    return _win_clip


def _win_clipboard_set(text):
    import ctypes
    user32, kernel32 = _win_clipboard_api()
    data = str(text).encode("utf-16-le") + b"\x00\x00"
    handle = kernel32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
    if not handle:
        return False
    ptr = kernel32.GlobalLock(handle)
    if not ptr:
        kernel32.GlobalFree(handle)
        return False
    ctypes.memmove(ptr, data, len(data))
    kernel32.GlobalUnlock(handle)
    opened = False
    for _ in range(12):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.02)
    if not opened:
        kernel32.GlobalFree(handle)
        return False
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(13, handle):  # CF_UNICODETEXT
            kernel32.GlobalFree(handle)
            return False
    finally:
        user32.CloseClipboard()
    return True


def _win_clipboard_get():
    import ctypes
    user32, kernel32 = _win_clipboard_api()
    opened = False
    for _ in range(12):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.02)
    if not opened:
        return None
    try:
        if not user32.IsClipboardFormatAvailable(13):
            return ""
        handle = user32.GetClipboardData(13)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _android_clipboard_manager():
    """(activity, ClipboardManager) Android через pyjnius; (None, None) при недоступности."""
    try:
        from jnius import autoclass
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        if activity is None:
            return None, None
        cm = activity.getSystemService("clipboard")
        if cm is None:
            return None, None
        return activity, cm
    except Exception:
        return None, None


def _android_clipboard_set(text):
    """Копирует текст в системный буфер обмена Android (ClipData.newPlainText)."""
    try:
        from jnius import autoclass
        _activity, cm = _android_clipboard_manager()
        if cm is None:
            return False
        ClipData = autoclass("android.content.ClipData")
        clip = ClipData.newPlainText("ChessAn", str(text))
        cm.setPrimaryClip(clip)
        return True
    except Exception:
        return False


def _android_clipboard_get():
    """Читает текст из системного буфера обмена Android; при неудаче — пустая строка."""
    try:
        activity, cm = _android_clipboard_manager()
        if cm is None:
            return ""
        clip = cm.getPrimaryClip()
        if clip is None or clip.getItemCount() <= 0:
            return ""
        item = clip.getItemAt(0)
        if item is None:
            return ""
        text = item.getText()
        if text is None:
            try:
                text = item.coerceToText(activity)
            except Exception:
                text = None
        return str(text) if text is not None else ""
    except Exception:
        return ""


def copy_to_clipboard(text):
    """Копирует текст в системный буфер обмена (Android — ClipboardManager, Windows — Win32 API)."""
    text = str(text)
    if IS_ANDROID:
        return _android_clipboard_set(text)
    if sys.platform == "win32":
        try:
            if _win_clipboard_set(text):
                return True
        except Exception:
            pass
        try:
            b64 = base64.b64encode(text.encode("utf-8")).decode("ascii")
            ps = (
                "$t=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('"
                + b64 + "')); Set-Clipboard -Value $t"
            )
            proc = _run_hidden(["powershell", "-NoProfile", "-STA", "-Command", ps])
            if proc.returncode == 0:
                return True
        except Exception:
            pass
    try:
        import pygame.scrap as scrap
        if not scrap.get_init():
            scrap.init()
        scrap.put(pygame.SCRAP_TEXT, text.encode("utf-8") + b"\x00")
        return True
    except Exception:
        pass
    try:
        import tkinter
        root = tkinter.Tk()
        root.withdraw()
        root.clipboard_clear()
        root.clipboard_append(text)
        root.update()
        root.destroy()
        return True
    except Exception:
        return False


def paste_from_clipboard():
    """Читает текст из буфера обмена; при неудаче возвращает пустую строку."""
    if IS_ANDROID:
        return _android_clipboard_get()
    if sys.platform == "win32":
        try:
            got = _win_clipboard_get()
            if got is not None:
                return got
        except Exception:
            pass
        try:
            ps = (
                "$t = Get-Clipboard -Raw; if ($null -eq $t) { $t = '' }; "
                "$b=[Text.Encoding]::UTF8.GetBytes($t); $s=[Console]::OpenStandardOutput(); "
                "$s.Write($b,0,$b.Length); $s.Flush()"
            )
            proc = _run_hidden(["powershell", "-NoProfile", "-STA", "-Command", ps])
            if proc.returncode == 0:
                return proc.stdout.decode("utf-8", "replace")
        except Exception:
            pass
    try:
        import pygame.scrap as scrap
        if not scrap.get_init():
            scrap.init()
        data = scrap.get(pygame.SCRAP_TEXT)
        if data:
            if isinstance(data, bytes):
                return data.decode("utf-8", "replace").rstrip("\x00")
            return str(data)
    except Exception:
        pass
    try:
        import tkinter
        root = tkinter.Tk()
        root.withdraw()
        text = root.clipboard_get()
        root.destroy()
        return text
    except Exception:
        return ""


# ---------------------------------------------------------------- Android: выбор фона (SAF)

_ANDROID_UI = {"bg_result": None, "bg_bound": False}
_ANDROID_BG_REQUEST = 0x4341  # requestCode (16 бит) для ACTION_GET_CONTENT (фон приложения)


def _android_import_bg_uri(uri):
    """Декодирует выбранное изображение (content:// URI) и сохраняет PNG в приватной папке."""
    private = os.environ.get("ANDROID_PRIVATE") or os.path.dirname(SETTINGS_PATH) or app_dir()
    try:
        from jnius import autoclass
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        CompressFormat = autoclass("android.graphics.Bitmap$CompressFormat")
        BitmapFactory = autoclass("android.graphics.BitmapFactory")
        FileOutputStream = autoclass("java.io.FileOutputStream")
        stream = activity.getContentResolver().openInputStream(uri)
        if stream is None:
            return "", "Не удалось открыть выбранный файл"
        try:
            bmp = BitmapFactory.decodeStream(stream)
        finally:
            try:
                stream.close()
            except Exception:
                pass
        if bmp is None:
            return "", "Это не изображение"
        path = os.path.join(private, "bg_user.png")
        out = FileOutputStream(path)
        ok = False
        try:
            ok = bool(bmp.compress(CompressFormat.PNG, 100, out))
            out.flush()
        finally:
            try:
                out.close()
            except Exception:
                pass
            try:
                bmp.recycle()
            except Exception:
                pass
        if not ok or not os.path.isfile(path):
            return "", "Не удалось сохранить изображение"
        return path, ""
    except Exception as exc:
        return "", f"Не удалось загрузить фото: {str(exc)[:70]}"


def _android_on_bg_result(request_code, result_code, intent):
    """Колбэк android.activity: пользователь выбрал фото (или отменил выбор)."""
    if request_code != _ANDROID_BG_REQUEST:
        return
    try:
        if result_code != -1 or intent is None:
            _ANDROID_UI["bg_result"] = ("", "")
            return
        uri = intent.getData()
        if uri is None:
            _ANDROID_UI["bg_result"] = ("", "Файл не выбран")
            return
        path, err = _android_import_bg_uri(uri)
        _ANDROID_UI["bg_result"] = (path, err)
    except Exception as exc:
        _ANDROID_UI["bg_result"] = ("", f"Ошибка выбора фото: {str(exc)[:60]}")


def _android_choose_bg():
    """Запускает системный выбор изображения (Intent.ACTION_GET_CONTENT). Возвращает (ok, error)."""
    try:
        from jnius import autoclass
        from android.activity import bind
        activity = autoclass("org.kivy.android.PythonActivity").mActivity
        Intent = autoclass("android.content.Intent")
        if activity is None:
            return False, "Android-активность недоступна"
        if not _ANDROID_UI.get("bg_bound"):
            bind(on_activity_result=_android_on_bg_result)
            _ANDROID_UI["bg_bound"] = True
        intent = Intent(Intent.ACTION_GET_CONTENT)
        intent.setType("image/*")
        intent.addCategory(Intent.CATEGORY_OPENABLE)
        activity.startActivityForResult(intent, _ANDROID_BG_REQUEST)
        return True, ""
    except Exception as exc:
        return False, f"Не удалось открыть выбор фото: {str(exc)[:70]}"


def export_pgn(board, white="Игрок", black="Игрок", tc_name=None, result=None):
    """Собирает PGN текущей партии из ходов в move_stack."""
    game = chess.pgn.Game.from_board(board)
    game.headers["Event"] = "ChessAn"
    game.headers["Site"] = "ChessAn"
    game.headers["Date"] = time.strftime("%Y.%m.%d")
    game.headers["White"] = white
    game.headers["Black"] = black
    if tc_name:
        game.headers["TimeControl"] = tc_name
    if result:
        game.headers["Result"] = result
    exporter = chess.pgn.StringExporter(headers=True, variations=False, comments=False)
    return game.accept(exporter)


def looks_like_fen(text):
    """Похож ли текст на FEN (8 горизонталей через «/» и очередь хода w/b)."""
    tokens = (text or "").strip().split()
    if not tokens:
        return False
    rows = tokens[0].split("/")
    if len(rows) != 8:
        return False
    for row in rows:
        if not row or any(ch not in "rnbqkpRNBQKP12345678" for ch in row):
            return False
    if len(tokens) == 1:
        return True
    return tokens[1] in ("w", "b")


def import_game_text(text):
    """Разбирает PGN или FEN (определяет автоматически).

    Возвращает {"ok": True, "kind": "pgn"|"fen", ...} либо {"ok": False, "error": ...}.
    """
    raw = (text or "").strip()
    if not raw:
        return {"ok": False, "error": "Пустой текст: вставь PGN или FEN"}
    first_line = raw.splitlines()[0].strip()
    fen_candidate = None
    if raw.lower().startswith("position fen "):
        fen_candidate = raw[len("position fen "):].strip()
    elif "[" not in first_line and looks_like_fen(first_line):
        # Первая горизонталь FEN может начинаться с цифры (например, «4k3/…»),
        # поэтому проверяем структуру, а не первый символ.
        fen_candidate = " ".join(first_line.split()[:6])
    if fen_candidate is not None:
        try:
            fen_board = chess.Board(fen_candidate)
            if fen_board.king(chess.WHITE) is not None and fen_board.king(chess.BLACK) is not None:
                return {
                    "ok": True, "kind": "fen", "fen": fen_board.fen(),
                    "start_fen": None, "moves": [],
                    "info": "Позиция загружена из FEN",
                }
        except Exception:
            pass
    try:
        game = chess.pgn.read_game(io.StringIO(raw))
    except Exception as exc:
        return {"ok": False, "error": f"Не удалось разобрать PGN: {exc}"}
    if game is None:
        return {"ok": False, "error": "Не похоже ни на PGN, ни на FEN"}
    parse_errors = getattr(game, "errors", None) or []
    if parse_errors:
        return {"ok": False, "error": f"Ошибка в PGN: {parse_errors[0]}"}
    start_board = game.board()
    start_fen = None
    if start_board.fen() != chess.Board().fen():
        start_fen = start_board.fen()
    probe = start_board.copy()
    moves = []
    try:
        for move in game.mainline_moves():
            if move not in probe.legal_moves:
                return {"ok": False, "error": f"Недопустимый ход в PGN: {move.uci()}"}
            moves.append(move)
            probe.push(move)
    except Exception as exc:
        return {"ok": False, "error": f"Ошибка в PGN: {exc}"}
    if not moves and start_fen is None:
        return {"ok": False, "error": "В PGN нет ходов"}
    return {
        "ok": True, "kind": "pgn", "start_fen": start_fen, "moves": moves,
        "info": f"Импортирована партия: {len(moves)} полуходов",
    }


_pv_san_cache = {}


def pv_to_san(base_board, uci_moves, max_plies=10):
    """UCI-линия движка -> SAN с номерами ходов (кони — буквой «г» с кэшем)."""
    key = None
    try:
        key = (
            base_board._transposition_key(), base_board.fullmove_number,
            tuple(uci_moves), max_plies,
        )
        cached = _pv_san_cache.get(key)
    except TypeError:
        key = None
        cached = None
    if cached is not None:
        return cached
    probe = base_board.copy()
    parts = []
    start_white = probe.turn == chess.WHITE
    for i, uci in enumerate(uci_moves[:max_plies]):
        try:
            move = chess.Move.from_uci(uci)
        except Exception:
            break
        if move not in probe.legal_moves:
            break
        san = display_san(probe.san(move))
        if probe.turn == chess.WHITE:
            parts.append(f"{probe.fullmove_number}. {san}")
        elif i == 0 and not start_white:
            parts.append(f"{probe.fullmove_number}… {san}")
        else:
            parts.append(san)
        probe.push(move)
    result = " ".join(parts)
    if key is not None:
        if len(_pv_san_cache) >= 512:
            _pv_san_cache.clear()
        _pv_san_cache[key] = result
    return result


_wrap_cache = {}


def wrap_text(font, text, max_width, max_lines=3):
    """Разбивает текст на строки по ширине; лишние слова заменяет многоточием.

    Результат кэшируется: font.size() — дорогой вызов SDL_ttf, а подписи
    на экране в основном повторяются из кадра в кадр.
    """
    key = None
    if font is not None:
        try:
            key = (font, text, max_width, max_lines)
            cached = _wrap_cache.get(key)
        except TypeError:
            key = None
            cached = None
        if cached is not None:
            return list(cached)
    words = text.split()
    lines, cur, idx = [], "", 0
    while idx < len(words) and len(lines) < max_lines:
        word = words[idx]
        probe = (cur + " " + word).strip()
        if not cur or font.size(probe)[0] <= max_width:
            cur = probe
            idx += 1
        else:
            lines.append(cur)
            cur = ""
    if cur and len(lines) < max_lines:
        lines.append(cur)
    if idx < len(words) and lines:
        last = lines[-1]
        while last and font.size(last + "…")[0] > max_width:
            last = last[:-1]
        lines[-1] = last.rstrip() + "…"
    result = tuple(lines)
    if key is not None:
        if len(_wrap_cache) >= 1000:
            _wrap_cache.clear()
        _wrap_cache[key] = result
    return list(result)


# ---------------------------------------------------------------- отрисовка

def _lighten(color, amount):
    """Осветлить цвет на amount (0..255) по каждому каналу."""
    return tuple(min(255, int(c) + amount) for c in color)


_text_cache = {}


def text_surf(font, text, aa=True, color=(255, 255, 255)):
    """Отрендеренный текст с кэшем: одинаковые подписи не растеризуются каждый кадр.

    Сигнатура совпадает с font.render(text, True, color), поэтому вызовы легко
    заменить на text_surf(font, text, True, color). Неизвестные аргументы
    (фон, поворот и т.п.) просто передаются в font.render без кэширования.
    """
    if font is None:
        return None
    if aa is not True or not (
        isinstance(color, (tuple, list)) and len(color) in (3, 4)
        and all(isinstance(c, int) for c in color)
    ):
        return font.render(text, aa, color)
    try:
        key = (font, text, tuple(color))
        surf = _text_cache.get(key)
    except TypeError:
        return font.render(text, aa, color)
    if surf is None:
        if len(_text_cache) >= 3000:
            _text_cache.clear()
        surf = font.render(text, aa, color)
        _text_cache[key] = surf
    return surf


_dim_cache = {}


def _dim_surface(alpha=182):
    """Готовое затемнение всего окна для модальных оверлеев (кэшируется)."""
    key = (alpha, VIEW_W, VIEW_H)
    surf = _dim_cache.get(key)
    if surf is None:
        surf = pygame.Surface((VIEW_W, VIEW_H), pygame.SRCALPHA)
        surf.fill((0, 0, 0, alpha))
        _dim_cache[key] = surf
    return surf


def _render_tracked(font, text, color, tracking=1.2):
    """Текст с разрядкой между буквами (для заголовков разделов), с кэшем."""
    key = ("tracked", font, text, tuple(color), tracking)
    cached = _text_cache.get(key)
    if cached is not None:
        return cached
    if font is None:
        return pygame.Surface((1, 1), pygame.SRCALPHA)
    glyphs = [text_surf(font, ch, True, color) for ch in text]
    width = sum(g.get_width() for g in glyphs) + int(round(tracking * max(0, len(glyphs) - 1)))
    height = max((g.get_height() for g in glyphs), default=1)
    surf = pygame.Surface((max(1, width), height), pygame.SRCALPHA)
    gx = 0.0
    for g in glyphs:
        surf.blit(g, (int(round(gx)), 0))
        gx += g.get_width() + tracking
    if len(_text_cache) >= 3000:
        _text_cache.clear()
    _text_cache[key] = surf
    return surf


_button_cache = {}


def _button_surface(width, height, text, base_color, hover, f, align, enabled,
                    key=None, kf=None):
    """Рисует кнопку на отдельной поверхности (для кэша draw_button)."""
    disabled = (not enabled) or base_color == BTN_DISABLED
    if disabled:
        fill = BTN_DISABLED
        border = (46, 46, 58)
        text_color = (104, 104, 124)
    else:
        fill = _lighten(base_color, 18) if hover else base_color
        border = _lighten(fill, 30)
        text_color = (248, 248, 250)
    radius = min(10, height // 2)
    surf = pygame.Surface((width, height), pygame.SRCALPHA)
    rect = surf.get_rect()
    pygame.draw.rect(surf, fill, rect, border_radius=radius)
    pygame.draw.rect(surf, border, rect, 1, border_radius=radius)
    # тонкий блик сверху — лёгкий «объём» кнопки
    if not disabled and height >= 24:
        gloss = pygame.Rect(rect.x + radius, rect.y + 1, rect.width - 2 * radius, 1)
        pygame.draw.rect(surf, _lighten(fill, 24), gloss)

    label = text_surf(f, text, True, text_color)
    if label is None:
        return surf
    key_w = 0
    if key:
        kl = text_surf(kf, key, True, (228, 230, 242) if not disabled else (112, 112, 130))
        if kl is None:
            return surf
        kw = max(22, kl.get_width() + 12)
        kh = 20
        krect = pygame.Rect(rect.right - kw - 8, rect.centery - kh // 2, kw, kh)
        kfill = _lighten(fill, 28) if not disabled else (44, 44, 56)
        pygame.draw.rect(surf, kfill, krect, border_radius=6)
        pygame.draw.rect(
            surf, _lighten(kfill, 16) if not disabled else (56, 56, 68),
            krect, 1, border_radius=6,
        )
        surf.blit(kl, kl.get_rect(center=krect.center))
        key_w = kw + 14
    if align == "center":
        tx = rect.centerx - (label.get_width() + key_w) // 2
    else:
        tx = rect.x + 14
    surf.blit(label, (tx, rect.centery - label.get_height() // 2))
    return surf


def draw_button(screen, rect, text, base_color, hover=False, text_font=None,
                key=None, align="left", enabled=True):
    """Кнопка панели: скруглённая плашка с обводкой, подписью и клавишей-подсказкой.

    Готовая картинка кэшируется по всем параметрам: в обычном кадре это один
    blit вместо отрисовки скруглений, блика и бейджа клавиши. На Android, где
    скруглённые прямоугольники рисуются заметно медленнее, экономия ощутима.
    """
    f = text_font or font_btn or font_small
    kf = font_key or font_head or font_tiny
    try:
        ck = (
            rect.width, rect.height, text, tuple(base_color), bool(hover),
            bool(enabled), key, align, f, kf,
        )
        surf = _button_cache.get(ck)
    except TypeError:
        ck = None
        surf = None
    if surf is None:
        surf = _button_surface(rect.width, rect.height, text, base_color, hover, f,
                               align, enabled, key, kf)
        if ck is not None:
            if len(_button_cache) >= 256:
                _button_cache.clear()
            _button_cache[ck] = surf
    screen.blit(surf, rect.topleft)


_board_base_cache = {}


def draw_board_base(screen):
    """Доска с рамкой. Статичная картинка кэшируется по теме: каждый кадр — один blit
    вместо 64 заливок клеток (на 60 FPS это заметно разгружает отрисовку)."""
    key = (tuple(LIGHT), tuple(DARK))
    surf = _board_base_cache.get(key)
    if surf is None:
        pad = 6
        size = BOARD + pad * 2
        surf = pygame.Surface((size, size), pygame.SRCALPHA)
        frame = pygame.Rect(0, 0, size, size)
        pygame.draw.rect(surf, (15, 15, 19, 255), frame, border_radius=10)
        pygame.draw.rect(surf, (44, 44, 58, 255), frame, 1, border_radius=10)
        for row_i in range(8):
            for col_i in range(8):
                color = LIGHT if (row_i + col_i) % 2 == 0 else DARK
                pygame.draw.rect(surf, color, (pad + col_i * CELL, pad + row_i * CELL, CELL, CELL))
        pygame.draw.rect(surf, (12, 12, 14, 255), (pad, pad, BOARD, BOARD), 2)
        if len(_board_base_cache) > 8:
            _board_base_cache.clear()
        _board_base_cache[key] = surf
    screen.blit(surf, (BOARD_X - 6, MARGIN - 6))


def knight_corner(from_sq, to_sq):
    """Угол буквы «Г» для хода коня: сначала длинная нога (2 клетки), потом короткая."""
    ff, fr = chess.square_file(from_sq), chess.square_rank(from_sq)
    tf, tr = chess.square_file(to_sq), chess.square_rank(to_sq)
    if abs(tf - ff) == 2 and abs(tr - fr) == 1:
        return tf, fr
    if abs(tr - fr) == 2 and abs(tf - ff) == 1:
        return ff, tr
    return None


def draw_knight_path(screen, last_move, knight):
    """Подсветка хода коня буквой «Г» (от клетки к клетке через угол)."""
    if last_move is None or not knight:
        return
    corner = knight_corner(last_move.from_square, last_move.to_square)
    if corner is None:
        return

    points = [
        square_local_center(last_move.from_square),
        square_local_center(chess.square(corner[0], corner[1])),
        square_local_center(last_move.to_square),
    ]
    overlay = pygame.Surface((BOARD, BOARD), pygame.SRCALPHA)
    color = (255, 176, 48, 150)
    pygame.draw.lines(overlay, color, False, points, 14)
    for px, py in points:
        pygame.draw.circle(overlay, color, (px, py), 9)
    screen.blit(overlay, (BOARD_X, MARGIN))


def draw_highlights(screen, board, selected, last_move):
    if last_move is not None:
        # Только подсветка клеток «откуда → куда»; стрелки для коня остаются
        # за пометками, подсказкой и предходом (см. draw_move_arrow).
        for sq in (last_move.from_square, last_move.to_square):
            pygame.draw.rect(screen, LAST, square_rect(sq))
    if selected is not None:
        pygame.draw.rect(screen, SEL, square_rect(selected))


# --- Эффекты шаха и мата ----------------------------------------------------

_effect_cache = {}

_android_fonts = {}


def android_font(size, bold=False):
    """Встроенный DejaVuSans для Android (кириллица + шахматные символы ♔♕♖…).

    На Windows/Linux шрифты системные (Segoe UI), на Android их нет — поэтому
    TTF-файлы лежат в assets/fonts и пакуются в APK.
    """
    key = (int(size), bool(bold))
    font = _android_fonts.get(key)
    if font is not None:
        return font
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    path = resource_path("assets", "fonts", name)
    try:
        font = pygame.font.Font(path, int(size))
    except Exception:
        try:
            font = pygame.font.Font(None, int(size))
        except Exception:
            font = None
    _android_fonts[key] = font
    return font


def _effect_font(size):
    key = ("font", size)
    font = _effect_cache.get(key)
    if font is None:
        if IS_ANDROID:
            font = android_font(size, bold=True)
        else:
            font = pygame.font.SysFont("segoeuiblack,segoeui,arial", size)
        _effect_cache[key] = font
    return font


def _radial_glow(radius, color, max_alpha):
    """Мягкое радиальное свечение заданного радиуса (кэшируется)."""
    key = ("glow", radius, tuple(color), max_alpha)
    surf = _effect_cache.get(key)
    if surf is not None:
        return surf
    surf = pygame.Surface((radius * 2, radius * 2), pygame.SRCALPHA)
    steps = max(10, radius // 2)
    for i in range(steps, 0, -1):
        t = i / steps                      # 1 — край, 0 — центр
        rr = max(1, int(round(radius * t)))
        alpha = int(round(max_alpha * (1.0 - t) ** 1.5))
        if alpha <= 0:
            continue
        pygame.draw.circle(surf, (color[0], color[1], color[2], alpha), (radius, radius), rr)
    _effect_cache[key] = surf
    return surf


def draw_check_glow(screen, board, now, flash=0.0):
    """Шах: мягкое пульсирующее красное свечение вокруг короля (под фигурой)."""
    if not board.is_check() or board.is_checkmate():
        return
    king_sq = board.king(board.turn)
    if king_sq is None:
        return
    cx, cy = square_rect(king_sq).center
    pulse = 0.5 + 0.5 * math.sin(now * 6.0)
    glow_r = int(CELL * 0.70)
    glow = _radial_glow(glow_r, CHECK, 165)
    glow.set_alpha(int(max(0, min(255, 95 + 60 * pulse + 80 * flash))))
    screen.blit(glow, (cx - glow_r, cy - glow_r))


def draw_check_ring(screen, board, now, flash=0.0):
    """Шах: пульсирующая красная рамка вокруг клетки короля (поверх фигуры)."""
    if not board.is_check() or board.is_checkmate():
        return
    king_sq = board.king(board.turn)
    if king_sq is None:
        return
    rect = square_rect(king_sq)
    pulse = 0.5 + 0.5 * math.sin(now * 6.0)
    cell = pygame.Surface((CELL, CELL), pygame.SRCALPHA)
    inset = 3
    r = pygame.Rect(inset, inset, CELL - 2 * inset, CELL - 2 * inset)
    width = int(round(4 + 2 * pulse + 3 * flash))
    alpha = int(max(0, min(255, 165 + 80 * pulse + 60 * flash)))
    pygame.draw.rect(cell, CHECK + (alpha,), r, width, border_radius=14)
    screen.blit(cell, rect.topleft)


def draw_mate_effect(screen, board, now, since=0.0):
    """Мат: тревожное затемнение доски, расходящиеся волны от короля,
    пульсирующая рамка его клетки и баннер «МАТ!» с победителем.

    Заметно сильнее и иначе, чем пульсирующий ореол при шахе.
    """
    if not board.is_checkmate():
        return
    king_sq = board.king(board.turn)
    overlay = pygame.Surface((BOARD, BOARD), pygame.SRCALPHA)
    pulse = 0.5 + 0.5 * math.sin(now * 4.6)
    # 1) Затемнение доски с красным оттенком
    overlay.fill((26, 0, 0, int(70 + 28 * pulse)))
    if king_sq is not None:
        kx, ky = square_local_center(king_sq)
        # 2) Свечение и расходящиеся кольца-волны от матованного короля
        glow_r = int(CELL * 1.15)
        glow = _radial_glow(glow_r, (255, 48, 40), 200)
        glow.set_alpha(int(150 + 70 * pulse))
        overlay.blit(glow, (kx - glow_r, ky - glow_r))
        for k in range(3):
            phase = ((now * 0.85) + k / 3.0) % 1.0
            radius = int(CELL * (0.42 + 1.15 * phase))
            alpha = int(235 * (1.0 - phase) ** 1.6)
            if alpha <= 4:
                continue
            pygame.draw.circle(overlay, (255, 86, 66, alpha), (kx, ky), radius, 5)
        # 3) Клетка короля: тёмно-красная заливка и толстая пульсирующая рамка
        col, row = board_col_row(king_sq)
        krect = pygame.Rect(col * CELL, row * CELL, CELL, CELL)
        pygame.draw.rect(overlay, (150, 20, 16, 110), krect)
        pygame.draw.rect(
            overlay,
            (255, 96, 74, int(220 + 35 * pulse)),
            krect.inflate(-8, -8),
            int(5 + 2 * pulse),
            border_radius=12,
        )
    screen.blit(overlay, (BOARD_X, MARGIN))

    # 4) Баннер «МАТ!» по центру доски (появляется с лёгким масштабированием)
    t = max(0.0, min(1.0, since / 0.28))
    ease = 1.0 - (1.0 - t) ** 3
    scale = 0.72 + 0.28 * ease
    alpha_mul = 0.25 + 0.75 * ease
    bw, bh = 304, 92
    banner = pygame.Surface((bw, bh), pygame.SRCALPHA)
    pygame.draw.rect(banner, (46, 12, 14, int(228 * alpha_mul)), (0, 0, bw, bh), border_radius=18)
    pygame.draw.rect(banner, (255, 96, 74, int(235 * alpha_mul)), (0, 0, bw, bh), 2, border_radius=18)
    title = _effect_font(40).render("МАТ!", True, (255, 236, 160))
    sub_txt = "Победа чёрных" if board.turn == chess.WHITE else "Победа белых"
    sub = _effect_font(15).render(sub_txt, True, (255, 200, 190))
    if alpha_mul < 0.999:
        title.set_alpha(int(255 * alpha_mul))
        sub.set_alpha(int(255 * alpha_mul))
    banner.blit(title, title.get_rect(center=(bw // 2, 36)))
    banner.blit(sub, sub.get_rect(center=(bw // 2, 72)))
    if scale < 0.999:
        banner = pygame.transform.smoothscale(banner, (int(bw * scale), int(bh * scale)))
    bx = BOARD_X + (BOARD - banner.get_width()) // 2
    by = MARGIN + (BOARD - banner.get_height()) // 2
    screen.blit(banner, (bx, by))


# --- Салют в честь мата ------------------------------------------------------
FIREWORKS_DURATION = 5.2
_FIREWORKS_COLORS = (
    (255, 221, 51), (255, 96, 120), (120, 220, 255), (140, 255, 160),
    (255, 170, 80), (200, 130, 255), (235, 235, 255),
)
_fireworks_cache = {}
_fireworks_layer = {"size": None, "surface": None}


def _fireworks_bursts(seed, width, height):
    """Залпы салюта: детерминированный набор по seed (кэшируется)."""
    key = (seed, width, height)
    bursts = _fireworks_cache.get(key)
    if bursts is not None:
        return bursts
    rng = random.Random(7919 * (int(seed) + 1) + width * 3 + height)
    bursts = []
    for i in range(9):
        t0 = 0.15 + i * 0.34 + rng.uniform(0.0, 0.1)
        cx = rng.uniform(width * 0.10, width * 0.90)
        cy = rng.uniform(height * 0.12, height * 0.58)
        color = _FIREWORKS_COLORS[i % len(_FIREWORKS_COLORS)]
        accent = _FIREWORKS_COLORS[(i * 3 + 2) % len(_FIREWORKS_COLORS)]
        parts = []
        for k in range(24):
            angle = 2 * math.pi * k / 24 + rng.uniform(-0.14, 0.14)
            speed = rng.uniform(85.0, 300.0)
            parts.append((
                math.cos(angle) * speed, math.sin(angle) * speed,
                rng.uniform(0.95, 1.55),         # время жизни, с
                rng.uniform(1.5, 3.4),           # размер, px
                rng.random() < 0.32,             # акцентный цвет
            ))
        bursts.append((t0, cx, cy, color, accent, parts))
    if len(_fireworks_cache) > 4:
        _fireworks_cache.clear()
    _fireworks_cache[key] = bursts
    return bursts


def draw_fireworks(screen, since, seed=0):
    """Разноцветный салют поверх окна после мата (первые FIREWORKS_DURATION секунд)."""
    if since < 0.0 or since > FIREWORKS_DURATION:
        return
    w, h = screen.get_size()
    bursts = _fireworks_bursts(seed, w, h)
    if since > bursts[-1][0] + 1.8:
        return
    if _fireworks_layer["size"] != (w, h):
        _fireworks_layer["surface"] = pygame.Surface((w, h), pygame.SRCALPHA)
        _fireworks_layer["size"] = (w, h)
    layer = _fireworks_layer["surface"]
    layer.fill((0, 0, 0, 0))
    drawn = False
    for t0, cx, cy, color, accent, parts in bursts:
        t = since - t0
        if t < 0.0:
            continue
        if t < 0.16:
            # короткая белая вспышка в момент раскрытия залпа
            k = 1.0 - t / 0.16
            pygame.draw.circle(layer, (255, 255, 255, int(140 * k)),
                               (int(cx), int(cy)), int(10 + 30 * (1.0 - k)))
            drawn = True
        if t > 1.75:
            continue
        d = (1.0 - math.exp(-2.1 * t)) / 2.1
        t_prev = max(0.0, t - 0.055)
        d_prev = (1.0 - math.exp(-2.1 * t_prev)) / 2.1
        for vx, vy, life, size, is_accent in parts:
            if t >= life:
                continue
            k = 1.0 - t / life
            alpha = int(255 * (k ** 1.35))
            col = accent if is_accent else color
            x = cx + vx * d
            y = cy + vy * d + 58.0 * t * t
            px = cx + vx * d_prev
            py = cy + vy * d_prev + 58.0 * t_prev * t_prev
            r = max(1, int(round(size * (0.55 + 0.6 * k))))
            # искра: дымчатый ореол, след и яркое ядро
            pygame.draw.circle(layer, (col[0], col[1], col[2], max(8, alpha // 5)),
                               (int(x), int(y)), r * 3)
            if t > 0.02:
                pygame.draw.line(layer, (col[0], col[1], col[2], alpha // 3),
                                 (int(px), int(py)), (int(x), int(y)), max(1, r))
            pygame.draw.circle(layer, (col[0], col[1], col[2], max(16, alpha // 2)),
                               (int(x), int(y)), r * 2)
            pygame.draw.circle(layer, (255, 255, 255, alpha), (int(x), int(y)), max(1, r - 1))
            drawn = True
    if drawn:
        screen.blit(layer, (0, 0))


def draw_pieces(screen, board, hide=None):
    if hide is None:
        hidden = ()
    elif isinstance(hide, int):
        hidden = (hide,)
    else:
        hidden = hide
    for sq, piece in board.piece_map().items():
        if sq in hidden:
            continue  # фигуру сейчас тащат мышкой или она плавно скользит — нарисуем отдельно
        surf = piece_surface(piece)
        rect = surf.get_rect(center=square_rect(sq).center)
        screen.blit(surf, rect)


def build_animation_parts(board, move):
    """Части анимации хода: [(откуда, куда, фигура)] — для рокировки король и ладья."""
    parts = []
    piece = board.piece_at(move.from_square)
    if piece is None:
        return parts
    parts.append((move.from_square, move.to_square, piece))
    if board.is_castling(move):
        rank = chess.square_rank(move.from_square)
        king_to_file = chess.square_file(move.to_square)
        rook_from = chess.square(7 if king_to_file == 6 else 0, rank)
        rook_to = chess.square(5 if king_to_file == 6 else 3, rank)
        rook = board.piece_at(rook_from)
        if rook is not None:
            parts.append((rook_from, rook_to, rook))
    return parts


def draw_animation(screen, anim, now):
    """Плавное скольжение фигуры при ходе (ease-out)."""
    if not anim:
        return
    t = (now - anim["start"]) / max(1e-6, anim.get("duration", ANIM_TIME))
    if t >= 1.0:
        return
    t = max(0.0, t)
    ease = 1.0 - (1.0 - t) ** 3
    for from_sq, to_sq, piece in anim["parts"]:
        start = square_rect(from_sq).center
        end = square_rect(to_sq).center
        x = start[0] + (end[0] - start[0]) * ease
        y = start[1] + (end[1] - start[1]) * ease
        surf = piece_surface(piece)
        screen.blit(surf, surf.get_rect(center=(int(round(x)), int(round(y)))))


def draw_hint_arrow(screen, base_board, uci):
    """Зелёная стрелка лучшего хода движка для показанной позиции."""
    if not uci:
        return
    try:
        move = chess.Move.from_uci(uci)
    except Exception:
        return
    if move not in base_board.legal_moves:
        return
    overlay = pygame.Surface((BOARD, BOARD), pygame.SRCALPHA)
    draw_move_arrow(
        overlay, move.from_square, move.to_square, (52, 176, 86, 205)
    )
    screen.blit(overlay, (BOARD_X, MARGIN))


def draw_premove(screen, premove):
    """Подсветка и стрелки премувов: один ход (откуда, куда) или цепочка.

    Первый (ближайший) премув рисуется ярче, последующие — полупрозрачнее.
    """
    if not premove:
        return
    if (
        isinstance(premove, tuple) and len(premove) == 2
        and isinstance(premove[0], int)
    ):
        moves = [premove]
    else:
        moves = [tuple(m) for m in premove if m]
    if not moves:
        return
    overlay = pygame.Surface((BOARD, BOARD), pygame.SRCALPHA)
    for idx, (from_sq, to_sq) in enumerate(moves):
        if idx == 0:
            fill, border, arrow = (255, 140, 60, 110), (255, 160, 80, 230), (255, 150, 60, 190)
        else:
            fill, border, arrow = (255, 140, 60, 60), (255, 170, 90, 140), (255, 160, 70, 120)
        for sq in (from_sq, to_sq):
            col, row = board_col_row(sq)
            rect = pygame.Rect(col * CELL, row * CELL, CELL, CELL)
            pygame.draw.rect(overlay, fill, rect)
            pygame.draw.rect(overlay, border, rect, 3)
        draw_move_arrow(overlay, from_sq, to_sq, arrow)
    screen.blit(overlay, (BOARD_X, MARGIN))


def draw_move_badge(screen, last_move, quality):
    """Круглый значок оценки хода рядом с фигурой, сделавшей последний ход."""
    if last_move is None or quality not in QUALITY_INFO:
        return
    rect = square_rect(last_move.to_square)
    r = 13
    # правый верхний угол клетки, слегка выступает за неё — как на шахматных сайтах
    cx = rect.right - r + 2
    cy = rect.top + r - 2
    pygame.draw.circle(screen, (18, 18, 22), (cx, cy), r + 2)
    draw_quality_icon(screen, cx, cy, r, quality)


def legal_moves_between(board, from_sq, to_sq):
    return [
        m for m in board.legal_moves
        if m.from_square == from_sq and m.to_square == to_sq
    ]


def draw_legal_moves(screen, board, selected):
    if selected is None:
        return
    targets = {}
    for move in board.legal_moves:
        if move.from_square == selected:
            targets[move.to_square] = board.is_capture(move)
    for sq, is_capture in targets.items():
        rect = square_rect(sq)
        cx, cy = rect.center
        if is_capture:
            pygame.draw.circle(screen, (60, 60, 60), (cx, cy), 30, 5)
        else:
            pygame.draw.circle(screen, (60, 60, 60), (cx, cy), 10)


def toggle_mark(marks, key):
    """ПКМ-пометка: ставит цвет, при повторе меняет цвет, потом убирает.

    marks: словарь key -> индекс цвета из ANN_COLORS.
    """
    if key in marks:
        nxt = marks[key] + 1
        if nxt >= len(ANN_COLORS):
            del marks[key]
        else:
            marks[key] = nxt
    else:
        marks[key] = 0


def square_local_center(sq):
    """Центр клетки в координатах доски (0..BOARD) с учётом переворота."""
    col, row = board_col_row(sq)
    return (col * CELL + CELL // 2, row * CELL + CELL // 2)


def draw_square_marks(screen, square_marks):
    """Цветная подсветка клеток (под фигурами)."""
    if not square_marks:
        return
    overlay = pygame.Surface((BOARD, BOARD), pygame.SRCALPHA)
    for sq, idx in square_marks.items():
        col, row = board_col_row(sq)
        rect = pygame.Rect(col * CELL, row * CELL, CELL, CELL)
        pygame.draw.rect(overlay, ANN_COLORS[idx], rect)
        pygame.draw.rect(overlay, ANN_COLORS[idx][:3] + (255,), rect, 3)
    screen.blit(overlay, (BOARD_X, MARGIN))


def draw_arrow_overlay(overlay, start, end, color):
    """Стрелка на прозрачном слое (координаты внутри доски)."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(dx, dy)
    if length < 1:
        return
    ux, uy = dx / length, dy / length
    base_x = end[0] - ux * ANN_HEAD_LEN
    base_y = end[1] - uy * ANN_HEAD_LEN
    px, py = -uy, ux
    head = [
        end,
        (base_x + px * ANN_HEAD_HALF, base_y + py * ANN_HEAD_HALF),
        (base_x - px * ANN_HEAD_HALF, base_y - py * ANN_HEAD_HALF),
    ]
    pygame.draw.line(overlay, color, start, (base_x, base_y), ANN_SHAFT)
    pygame.draw.polygon(overlay, color, head)


def draw_knight_arrow(overlay, from_sq, to_sq, color):
    """Стрелка-«Г» для хода коня на прозрачном слое (координаты доски).

    Длинная нога идёт до угла, короткая — к клетке назначения, где рисуется
    наконечник. Возвращает True, если ход действительно коневый.
    """
    corner = knight_corner(from_sq, to_sq)
    if corner is None:
        return False
    start = square_local_center(from_sq)
    mid = square_local_center(chess.square(corner[0], corner[1]))
    end = square_local_center(to_sq)
    dx, dy = end[0] - mid[0], end[1] - mid[1]
    length = math.hypot(dx, dy)
    if length < 1:
        return False
    ux, uy = dx / length, dy / length
    base_x = end[0] - ux * ANN_HEAD_LEN
    base_y = end[1] - uy * ANN_HEAD_LEN
    px, py = -uy, ux
    head = [
        end,
        (base_x + px * ANN_HEAD_HALF, base_y + py * ANN_HEAD_HALF),
        (base_x - px * ANN_HEAD_HALF, base_y - py * ANN_HEAD_HALF),
    ]
    pygame.draw.line(overlay, color, start, mid, ANN_SHAFT)
    pygame.draw.line(overlay, color, mid, (base_x, base_y), ANN_SHAFT)
    pygame.draw.circle(
        overlay, color, (int(round(mid[0])), int(round(mid[1]))), ANN_SHAFT // 2
    )
    pygame.draw.polygon(overlay, color, head)
    return True


def draw_move_arrow(overlay, from_sq, to_sq, color):
    """Стрелка хода: для коня — буквой «Г», для остальных фигур — прямая."""
    if draw_knight_arrow(overlay, from_sq, to_sq, color):
        return
    draw_arrow_overlay(
        overlay, square_local_center(from_sq), square_local_center(to_sq), color
    )


def draw_arrows(screen, arrows, right_drag, mouse_pos):
    """Стрелки-пометки и предпросмотр стрелки во время перетаскивания ПКМ."""
    if not arrows and right_drag is None:
        return
    overlay = pygame.Surface((BOARD, BOARD), pygame.SRCALPHA)
    for (start_sq, end_sq), idx in arrows.items():
        draw_move_arrow(overlay, start_sq, end_sq, ANN_COLORS[idx])
    if right_drag is not None:
        mx, my = mouse_pos[0] - BOARD_X, mouse_pos[1] - MARGIN
        if 0 <= mx < BOARD and 0 <= my < BOARD:
            start = square_local_center(right_drag)
            target_sq = square_at(mouse_pos)
            if (
                target_sq is not None
                and target_sq != right_drag
                and knight_corner(right_drag, target_sq) is not None
            ):
                # Навели на клетку хода коня — сразу показываем стрелку-«Г»
                draw_knight_arrow(overlay, right_drag, target_sq, ANN_COLORS[0])
            elif math.hypot(mx - start[0], my - start[1]) > 8:
                draw_arrow_overlay(overlay, start, (mx, my), ANN_COLORS[0])
    screen.blit(overlay, (BOARD_X, MARGIN))


def promotion_buttons():
    """Кнопки выбора фигуры при превращении пешки."""
    order = [chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT]
    size = 96
    gap = 18
    total = len(order) * size + (len(order) - 1) * gap
    x0 = BOARD_X + (BOARD - total) // 2
    y0 = MARGIN + (BOARD - size) // 2
    return [
        (pt, pygame.Rect(x0 + i * (size + gap), y0, size, size))
        for i, pt in enumerate(order)
    ]


def draw_promotion(screen, board, pending):
    overlay = pygame.Surface((BOARD, BOARD), pygame.SRCALPHA)
    overlay.fill((0, 0, 0, 170))
    screen.blit(overlay, (BOARD_X, MARGIN))

    title = text_surf(font_mid, "Выбери фигуру", True, TEXT)
    screen.blit(title, title.get_rect(center=(BOARD_X + BOARD // 2, MARGIN + BOARD // 2 - 110)))

    color = board.turn
    for pt, rect in promotion_buttons():
        pygame.draw.rect(screen, LIGHT, rect, border_radius=10)
        pygame.draw.rect(screen, (90, 90, 90), rect, 2, border_radius=10)
        piece = chess.Piece(pt, color)
        surf = piece_surface(piece)
        screen.blit(surf, surf.get_rect(center=rect.center))


def quality_counts(qualities, total):
    """Счётчик категорий: {ключ: [у белых, у чёрных]}."""
    counts = {key: [0, 0] for key in QUALITY_ORDER}
    for idx in range(min(total, len(qualities))):
        q = qualities[idx]
        if q in counts:
            counts[q][idx % 2] += 1
    return counts


def make_buttons():
    """Прямоугольники всех кнопок, вкладок и чипов (единая раскладка для игры и тестов)."""
    pad_x = PANEL_X + 16
    content_w = PANEL_W - 32
    nav_w = (content_w - 8) // 2
    group_w = (content_w - 8) // 2
    b = {
        "new": pygame.Rect(pad_x, 476, content_w, 32),
        "undo": pygame.Rect(pad_x, 512, content_w, 32),
        "engine": pygame.Rect(pad_x, 548, content_w, 32),
        "side": pygame.Rect(pad_x, 584, content_w, 32),
        "duel": pygame.Rect(pad_x, 620, content_w, 32),
        "skill_minus": pygame.Rect(pad_x, 660, 40, 28),
        "skill_plus": pygame.Rect(pad_x + content_w - 40, 660, 40, 28),
        "duel_minus_w": pygame.Rect(pad_x, 660, 30, 28),
        "duel_plus_w": pygame.Rect(pad_x + group_w - 30, 660, 30, 28),
        "duel_minus_b": pygame.Rect(pad_x + group_w + 8, 660, 30, 28),
        "duel_plus_b": pygame.Rect(pad_x + content_w - 30, 660, 30, 28),
        "prev": pygame.Rect(pad_x, 696, nav_w, 30),
        "next": pygame.Rect(pad_x + nav_w + 8, 696, nav_w, 30),
    }
    # Вкладки панели: Ходы / Обзор / Линии
    tab_gap = 5
    tab_w = (content_w - 2 * tab_gap) // 3
    for i, key in enumerate(("tab_moves", "tab_review", "tab_lines")):
        b[key] = pygame.Rect(pad_x + i * (tab_w + tab_gap), 116, tab_w, 24)
    # Обзор: график оценки и кнопка «Исправить ошибки»
    b["graph"] = pygame.Rect(pad_x, 386, content_w, 80)
    b["train_btn"] = pygame.Rect(pad_x + content_w - 108, 147, 108, 22)
    # Режим исправления ошибок
    b["train_next"] = pygame.Rect(pad_x, 408, 144, 32)
    b["train_skip"] = pygame.Rect(pad_x + 150, 408, 104, 32)
    b["train_exit"] = pygame.Rect(pad_x + 260, 408, 88, 32)
    # Плашки игроков над и под доской: часы, сбитые фигуры, строка сообщений
    b["clock_top"] = pygame.Rect(BOARD_X, 12, 88, 32)
    b["clock_bottom"] = pygame.Rect(BOARD_X, 716, 88, 32)
    # Плашка бота-соперника над доской (соперник всегда сверху): аватар, имя, Эло, стиль
    b["bot_badge"] = pygame.Rect(BOARD_X + 94, 8, 184, 36)
    b["captured_top"] = pygame.Rect(BOARD_X + 284, 14, 176, 28)
    b["captured_bottom"] = pygame.Rect(BOARD_X + 94, 718, 233, 28)
    b["top_info"] = pygame.Rect(BOARD_X + 464, 8, 176, 36)
    # Чипы управления под доской
    specs = (
        ("chip_time", 56), ("chip_theme", 44), ("chip_pieces", 46),
        ("chip_flip", 44), ("chip_coords", 46), ("chip_hint", 46),
    )
    gap = 5
    total = sum(w for _, w in specs) + gap * (len(specs) - 1)
    cx = BOARD_X + BOARD - total
    for key, w in specs:
        b[key] = pygame.Rect(cx, 718, w, 28)
        cx += w + gap
    # Новые инструменты под панелью: редактор доски, «Угадай Эло», настройки движка
    tool_gap = 6
    tool_w = (content_w - 2 * tool_gap) // 3
    for i, key in enumerate(("btn_editor", "btn_guess", "btn_settings")):
        b[key] = pygame.Rect(pad_x + i * (tool_w + tool_gap), 728, tool_w, 24)
    # Строка статуса движка кликабельна — открывает настройки (O)
    b["engine_info"] = pygame.Rect(pad_x, 86, content_w, 24)
    # Маленький бейдж обновлений в шапке сразу после названия «ChessAn» (открывает центр обновлений).
    # Позиция динамическая: шрифт заголовка на Android (DejaVu) шире, чем Segoe UI на ПК.
    try:
        title_w = (font_title.size("Chess")[0] + font_title.size("An")[0]) if font_title is not None else 0
    except Exception:
        title_w = 0
    if title_w <= 0:
        title_w = 140 if IS_ANDROID else 122
    badge_w = 48 if IS_ANDROID else 54
    right_in = PANEL_X + PANEL_W - 16
    # Пилюля оценки шире всего при «+99.9»: ~101px на Android и ~91px на ПК.
    pill_min_x = right_in - (101 if IS_ANDROID else 91)
    badge_x = PANEL_X + 16 + 52 + title_w + (3 if IS_ANDROID else 8)
    badge_x = min(badge_x, pill_min_x - (4 if IS_ANDROID else 6) - badge_w)
    b["update_badge"] = pygame.Rect(badge_x, 18, badge_w, 26)
    return b


_fit_cache = {}


def fit_text(font, text, max_width):
    """Обрезает текст многоточием, если он шире max_width (с кэшем по строке)."""
    if font is None:
        return text
    key = None
    try:
        key = (font, text, max_width)
        cached = _fit_cache.get(key)
    except TypeError:
        key = None
        cached = None
    if cached is not None:
        return cached
    if font.size(text)[0] <= max_width:
        result = text
    else:
        cut = text
        while cut and font.size(cut + "…")[0] > max_width:
            cut = cut[:-1]
        result = cut.rstrip() + "…"
    if key is not None:
        if len(_fit_cache) >= 2000:
            _fit_cache.clear()
        _fit_cache[key] = result
    return result


def graph_ply_at(rect, px, total_plies):
    """Номер полухода по координате X клика на графике оценки."""
    inner_left = rect.x + 5
    inner_w = max(1, rect.width - 10)
    rel = (px - inner_left) / inner_w
    rel = max(0.0, min(1.0, rel))
    return int(round(rel * total_plies))


_captured_cache = {}


def captured_surface(piece, size=26):
    """Маленькая картинка сбитой фигуры (для плашек под доской и чипа набора)."""
    key = (piece_set, piece.symbol(), size)
    surf = _captured_cache.get(key)
    if surf is None:
        base = piece_surface(piece)
        surf = pygame.transform.smoothscale(base, (size, size))
        if piece.color == chess.BLACK:
            # Тёмные фигуры на тёмной плашке плохо видны — добавляем светлую обводку
            outlined = pygame.Surface((size, size), pygame.SRCALPHA)
            silhouette = pygame.Surface((size, size), pygame.SRCALPHA)
            pygame.mask.from_surface(surf).to_surface(
                silhouette, setcolor=(206, 208, 224, 205), unsetcolor=(0, 0, 0, 0)
            )
            for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1),
                           (-1, -1), (1, -1), (-1, 1), (1, 1)):
                outlined.blit(silhouette, (dx, dy))
            outlined.blit(surf, (0, 0))
            surf = outlined
        _captured_cache[key] = surf
    return surf


def draw_clock(screen, rect, seconds, active, has_clock):
    """Плашка часов игрока."""
    if not has_clock:
        bg, border, fg = CARD, (50, 50, 64), (110, 110, 130)
    elif active:
        bg, border, fg = (52, 54, 74), (255, 221, 51), (255, 255, 255)
    else:
        bg, border, fg = (34, 34, 44), (54, 56, 72), (192, 194, 210)
    if has_clock and seconds is not None and seconds < 20:
        fg = (255, 110, 100)
    pygame.draw.rect(screen, bg, rect, border_radius=9)
    pygame.draw.rect(screen, border, rect, 1, border_radius=9)
    text = format_clock(seconds) if has_clock else "∞"
    f = font_value or font_small or font_tiny
    surf = text_surf(f, text, True, fg)
    screen.blit(surf, surf.get_rect(center=rect.center))


_chip_cache = {}


def _chip_surface(width, height, key, label, hover, active, swatch, icon, fk, fc):
    """Рисует чип-настройку на отдельной поверхности (для кэша draw_chip)."""
    fill = (58, 60, 80) if hover else ((44, 76, 140) if active else CARD)
    border = (92, 96, 124) if hover else ((112, 152, 232) if active else (52, 52, 68))
    surf = pygame.Surface((width, height), pygame.SRCALPHA)
    rect = surf.get_rect()
    pygame.draw.rect(surf, fill, rect, border_radius=8)
    pygame.draw.rect(surf, border, rect, 1, border_radius=8)
    if fk is not None:
        kl = text_surf(fk, key, True, (156, 160, 186) if not active else (196, 214, 255))
        surf.blit(kl, (rect.x + 7, rect.centery - kl.get_height() // 2))
        cx = rect.x + 7 + kl.get_width() + 4
    else:
        cx = rect.x + 7
    if swatch:
        for i, col in enumerate(swatch[:2]):
            sq = pygame.Rect(cx, rect.centery - 8 + i * 8, 11, 8)
            pygame.draw.rect(surf, col, sq)
        pygame.draw.rect(surf, (14, 14, 18), pygame.Rect(cx, rect.centery - 8, 11, 16), 1)
        return surf
    if icon == "flip":
        cxp, cyp = cx + 7, rect.centery
        col = (226, 228, 244)
        pygame.draw.polygon(surf, col, [(cxp - 5, cyp - 2), (cxp + 5, cyp - 2), (cxp, cyp - 7)])
        pygame.draw.polygon(surf, col, [(cxp - 5, cyp + 2), (cxp + 5, cyp + 2), (cxp, cyp + 7)])
        return surf
    if icon == "bulb":
        cxp, cyp = cx + 7, rect.centery
        col = (255, 221, 51) if active else (212, 216, 236)
        pygame.draw.circle(surf, col, (cxp, cyp - 2), 5)
        pygame.draw.rect(surf, col, pygame.Rect(cxp - 2, cyp + 2, 4, 4), border_radius=1)
        return surf
    if icon == "knight":
        try:
            cs = captured_surface(chess.Piece(chess.KNIGHT, chess.WHITE), 20)
            surf.blit(cs, cs.get_rect(center=(cx + 9, rect.centery)))
        except Exception:
            pass
        return surf
    if label and fc is not None:
        lab = text_surf(fc, label, True, (244, 244, 250) if active else (214, 216, 232))
        surf.blit(lab, (cx, rect.centery - lab.get_height() // 2))
    return surf


def draw_chip(screen, rect, key, label=None, hover=False, active=False,
              swatch=None, icon=None):
    """Компактный чип-настройка под доской: клавиша + значение/иконка."""
    fk = font_key or font_chip or font_tiny
    fc = font_chip or font_tiny or font_key
    sw = tuple(tuple(c) for c in swatch[:2]) if swatch else None
    try:
        ck = (rect.width, rect.height, key, label, bool(hover), bool(active), sw, icon, fk, fc)
        surf = _chip_cache.get(ck)
    except TypeError:
        ck = None
        surf = None
    if surf is None:
        surf = _chip_surface(rect.width, rect.height, key, label, hover, active,
                             sw, icon, fk, fc)
        if ck is not None:
            if len(_chip_cache) >= 128:
                _chip_cache.clear()
            _chip_cache[ck] = surf
    screen.blit(surf, rect.topleft)


def draw_eval_graph(screen, rect, eval_history, qualities, total_plies, shown_ply,
                    has_engine=True):
    """График оценки партии: перевес белых вверх, отметки ошибок, маркер позиции."""
    pygame.draw.rect(screen, CARD, rect, border_radius=10)
    pygame.draw.rect(screen, (52, 52, 68), rect, 1, border_radius=10)
    inner = rect.inflate(-10, -8)
    mid_y = inner.centery
    pygame.draw.line(screen, (70, 72, 92), (inner.left, mid_y), (inner.right, mid_y), 1)
    pts = []
    if eval_history and total_plies > 0:
        last_ply = min(total_plies, len(eval_history) - 1)
        for ply in range(0, last_ply + 1):
            cp = eval_history[ply]
            if cp is None:
                continue
            if abs(cp) >= 9000:
                share = 1.0 if cp > 0 else 0.0
            else:
                share = 0.5 + 0.5 * math.tanh(cp / 400.0)
            px = inner.left + int(round(inner.width * ply / max(1, total_plies)))
            py = inner.bottom - int(round(inner.height * share))
            pts.append((ply, cp, px, py))
    if len(pts) < 2:
        msg = "Оценка позиций…" if has_engine else "График оценки — нужен Stockfish"
        if font_tiny is not None:
            ms = text_surf(font_tiny, msg, True, (120, 122, 142))
            screen.blit(ms, ms.get_rect(center=rect.center))
        return
    overlay = pygame.Surface((rect.width, rect.height), pygame.SRCALPHA)
    ox, oy = rect.x, rect.y
    for (_, cp1, x1, y1), (_, cp2, x2, y2) in zip(pts, pts[1:]):
        col = (228, 230, 240, 105) if (cp1 + cp2) >= 0 else (86, 90, 124, 150)
        poly = [(x1 - ox, y1 - oy), (x2 - ox, y2 - oy), (x2 - ox, mid_y - oy), (x1 - ox, mid_y - oy)]
        pygame.draw.polygon(overlay, col, poly)
    screen.blit(overlay, (ox, oy))
    for (_, cp1, x1, y1), (_, cp2, x2, y2) in zip(pts, pts[1:]):
        col = (245, 245, 250) if (cp1 + cp2) >= 0 else (150, 160, 204)
        pygame.draw.line(screen, col, (x1, y1), (x2, y2), 2)
    by_ply = {p[0]: p for p in pts}
    for ply in range(1, min(total_plies, len(qualities)) + 1):
        q = qualities[ply - 1]
        if q in ("blunder", "mistake", "miss", "inaccuracy") and ply in by_ply:
            _, _, px, py = by_ply[ply]
            pygame.draw.circle(screen, QUALITY_INFO[q]["color"], (px, py), 4)
            pygame.draw.circle(screen, (20, 20, 24), (px, py), 4, 1)
    if 0 <= shown_ply <= total_plies:
        mx = inner.left + int(round(inner.width * shown_ply / max(1, total_plies)))
        pygame.draw.line(screen, (255, 221, 51), (mx, inner.top - 2), (mx, inner.bottom + 2), 2)
        if shown_ply in by_ply:
            _, _, _, py = by_ply[shown_ply]
            pygame.draw.circle(screen, (255, 221, 51), (mx, py), 4)


CHIP_HELP = {
    "chip_time": "T — контроль времени (без часов, пуля, блиц, рапид)",
    "chip_theme": "B — тема доски",
    "chip_pieces": "V — набор фигур",
    "chip_flip": "F — перевернуть доску",
    "chip_coords": "C — координаты внутри / снаружи доски",
    "chip_hint": "H — подсказка: стрелка лучшего хода и линии движка",
}


def draw_bot_badge(screen, rect, bot, hover=False, thinking=False, turn=False, now=0.0):
    """Плашка бота-соперника: аватар, имя, Эло и стиль (или «думает…», когда его ход)."""
    if bot is None:
        return
    if thinking:
        fill, border = (42, 46, 66), (255, 221, 51)
    elif hover:
        fill, border = (46, 48, 66), (112, 118, 158)
    elif turn:
        fill, border = (36, 37, 52), (178, 158, 70)
    else:
        fill, border = (30, 30, 40), (58, 60, 80)
    radius = 9
    pygame.draw.rect(screen, fill, rect, border_radius=radius)
    pygame.draw.rect(screen, border, rect, 1, border_radius=radius)
    av_size = rect.height - 4
    ax, ay = rect.x + 2, rect.y + 2
    av = bot_avatar_surface(bot, av_size)
    if av is not None:
        screen.blit(av, (ax, ay))
    else:
        pygame.draw.rect(screen, (70, 74, 100), (ax, ay, av_size, av_size), border_radius=6)
        ch = (bot.get("name") or "?")[:1]
        f_ch = font_btn or font_small
        if f_ch is not None:
            cs = text_surf(f_ch, ch, True, (245, 245, 250))
            screen.blit(cs, cs.get_rect(center=(ax + av_size // 2, ay + av_size // 2)))
    tx = ax + av_size + 6
    max_w = rect.right - tx - 6
    f_name = font_labels or font_small
    f_sub = font_key or font_chip or font_tiny
    if f_name is not None:
        nm = text_surf(f_name, fit_text(f_name, bot.get("name") or "Бот", max_w), True, (245, 245, 250))
        screen.blit(nm, (tx, rect.y + 2))
    if f_sub is not None:
        if thinking:
            dots = "." * (1 + int(now * 3) % 3)
            sub_text, sub_col = f"думает{dots}", (130, 200, 255)
        else:
            sub_text = f"Эло {bot.get('elo', 0)} · {bot.get('style', '')}"
            sub_col = (255, 214, 120) if turn else (156, 160, 186)
        sub = text_surf(f_sub, fit_text(f_sub, sub_text, max_w), True, sub_col)
        screen.blit(sub, (tx, rect.bottom - sub.get_height() - 3))


def draw_strips(screen, board, state, buttons, mouse_pos, now=None):
    """Плашки игроков над и под доской: часы, сбитые фигуры, бот-соперник, перевес и чипы."""
    now = time.time() if now is None else now
    clock = state.get("clock")
    has_clock = bool(clock and clock.get("base") is not None)
    mat = material_info(board)
    top_color = chess.WHITE if FLIPPED else chess.BLACK
    bottom_color = chess.BLACK if FLIPPED else chess.WHITE
    paused = state.get("train") is not None or state.get("view_ply") is not None or board.is_game_over()
    for color, y_key, cap_key in ((top_color, "top", "captured_top"), (bottom_color, "bottom", "captured_bottom")):
        side_key = "w" if color == chess.WHITE else "b"
        rect = buttons.get("clock_" + y_key)
        if rect is not None:
            active = bool(
                has_clock and clock.get("running") and not paused
                and clock.get("turn") == side_key and clock.get("flagged") is None
            )
            draw_clock(screen, rect, clock.get(side_key) if has_clock else None, active, has_clock)
        cap_rect = buttons.get(cap_key)
        if cap_rect is None:
            continue
        pieces = mat["captured_by_white"] if color == chess.WHITE else mat["captured_by_black"]
        diff = mat["diff"] if color == chess.WHITE else -mat["diff"]
        cy = cap_rect.centery
        icon = 26
        n = len(pieces)
        if n:
            if n * icon <= cap_rect.width - 34:
                step = icon
            else:
                step = max(8, (cap_rect.width - 40 - icon) // max(1, n - 1))
            px = cap_rect.x
            for piece in pieces:
                surf = captured_surface(piece)
                screen.blit(surf, surf.get_rect(center=(px + icon // 2, cy)))
                px += step
            total_w = icon + step * (n - 1)
        else:
            total_w = 0
        if diff > 0:
            fc = font_chip or font_tiny
            if fc is not None:
                plus = text_surf(fc, f"+{diff}", True, (166, 220, 160))
                tx = min(cap_rect.x + total_w + 6, cap_rect.right - plus.get_width())
                screen.blit(plus, (tx, cy - plus.get_height() // 2))

    # Плашка бота-соперника над доской (соперник всегда сверху): клик открывает выбор бота
    bot = state.get("bot")
    badge = buttons.get("bot_badge")
    if bot is not None and badge is not None:
        eng = state.get("engine")
        bot_side = not state.get("player_color", chess.WHITE)
        bot_turn = bool(
            state.get("engine_enabled") and eng is not None and not state.get("duel")
            and state.get("train") is None and state.get("view_ply") is None
            and state.get("flag") is None and board.turn == bot_side
            and not board.is_game_over()
        )
        draw_bot_badge(
            screen, badge, bot,
            hover=badge.collidepoint(mouse_pos),
            thinking=bool(bot_turn and eng is not None and eng.busy),
            turn=bot_turn,
            now=now,
        )

    # Чипы управления под доской
    tc = TIME_CONTROLS[time_control_idx]
    tc_label = "∞" if tc[1] is None else f"{tc[1] // 60}+{tc[2]}"
    theme = THEMES[theme_idx]
    chip_data = (
        ("chip_time", "T", tc_label, False, None, None),
        ("chip_theme", "B", None, False, [theme["light"], theme["dark"]], None),
        ("chip_pieces", "V", None, False, None, "knight"),
        ("chip_flip", "F", None, False, None, "flip"),
        ("chip_coords", "C", "вне" if COORDS_OUTSIDE else "a1", COORDS_OUTSIDE, None, None),
        ("chip_hint", "H", None, bool(state.get("hint")), None, "bulb"),
    )
    hover_help = None
    for key, key_label, label, active, swatch, icon in chip_data:
        rect = buttons.get(key)
        if rect is None:
            continue
        hov = rect.collidepoint(mouse_pos)
        if hov:
            hover_help = CHIP_HELP.get(key)
        draw_chip(screen, rect, key_label, label=label, hover=hov, active=active,
                  swatch=swatch, icon=icon)

    # Строка сообщений/подсказки над доской справа
    info_rect = buttons.get("top_info")
    if info_rect is not None:
        f = font_tiny or font_small
        if f is None:
            return
        text, color = None, (150, 152, 172)
        toast = state.get("toast")
        if toast and toast[1] > now:
            text, color = toast[0], toast[2]
        elif hover_help:
            text, color = hover_help, (176, 180, 204)
        elif state.get("input") is not None:
            text, color = "Вставь PGN или FEN и нажми Enter", (130, 200, 255)
        if text:
            lines = wrap_text(f, text, info_rect.width, max_lines=2)
            total_h = len(lines) * f.get_height()
            ty = info_rect.centery - total_h // 2
            for ln in lines:
                surf = text_surf(f, ln, True, color)
                screen.blit(surf, (info_rect.x, ty))
                ty += f.get_height()


def draw_panel(screen, board, state, buttons, mouse_pos):
    x = PANEL_X + 16
    right = PANEL_X + PANEL_W - 16
    content_w = PANEL_W - 32

    # Новые шрифты (в тестах-заглушках могут не задаваться — берём запасные)
    f_btn = font_btn or font_small
    f_val = font_value or font_small
    f_move = font_move or font_small
    f_head = font_head or font_tiny
    f_lab = font_labels or font_small
    f_tiny = font_tiny or font_small
    f_small = font_small or font_tiny
    f_chip = font_chip or f_tiny

    # Фон панели — отдельная карточка со скруглёнными углами
    card = pygame.Rect(PANEL_X - 6, 4, PANEL_W + 12, HEIGHT - 8)
    draw_panel_card(screen, card)

    # --- Шапка: логотип Верити, название ChessAn и оценка в «пилюле» ---
    vlogo = verity_small_surface(17)
    screen.blit(vlogo, vlogo.get_rect(center=(x + 24, 31)))
    part1 = text_surf(font_title, "Chess", True, (245, 245, 248))
    part2 = text_surf(font_title, "An", True, VERITY_YELLOW)
    title_y = 31 - part1.get_height() // 2
    screen.blit(part1, (x + 52, title_y))
    screen.blit(part2, (x + 52 + part1.get_width(), title_y))

    shown_eval = state.get("shown_eval")
    eval_text = format_eval(shown_eval)
    et_probe = text_surf(font_mid, eval_text, True, TEXT)
    pill_w = max(88, et_probe.get_width() + 30)
    pill = pygame.Rect(right - pill_w, 13, pill_w, 36)
    if shown_eval is None or abs(shown_eval) <= 25:
        p_bg, p_border, p_text = (48, 50, 64), (76, 79, 102), (235, 235, 242)
    elif shown_eval > 0:
        p_bg, p_border, p_text = (238, 240, 244), (255, 255, 255), (24, 24, 30)
    else:
        p_bg, p_border, p_text = (34, 35, 46), (92, 96, 124), (240, 241, 246)
    pygame.draw.rect(screen, p_bg, pill, border_radius=18)
    pygame.draw.rect(screen, p_border, pill, 1, border_radius=18)
    et = text_surf(font_mid, eval_text, True, p_text)
    screen.blit(et, et.get_rect(center=pill.center))

    # Бейдж обновлений: доступная версия подсвечена жёлтым, скачанная — зелёным
    upd_btn = buttons.get("update_badge")
    upd = state.get("update") or {}
    badge_f = (android_font(10, bold=True) or f_chip) if IS_ANDROID else f_chip
    if upd_btn is not None and badge_f is not None:
        mode = update_badge_highlight(upd)
        badge_base = BTN
        if mode == "available":
            badge_base = (168, 122, 22)
        elif mode == "ready":
            badge_base = (58, 128, 86)
        elif mode == "busy":
            badge_base = (58, 108, 214)
        badge_label = fit_text(badge_f, update_badge_label(upd), upd_btn.width - 8)
        draw_button(
            screen, upd_btn, badge_label, badge_base,
            upd_btn.collidepoint(mouse_pos), badge_f, align="center",
        )

    status = game_status(board)
    view_ply = state.get("view_ply")
    train = state.get("train")
    flag = state.get("flag")
    if flag:
        winner = "белые" if flag == "w" else "чёрные"
        status = f"Время вышло! Победа: {winner}"
    turn_disc = None
    if train is not None:
        turn_text = "Исправление ошибок"
        turn_color = (255, 224, 130)
    elif view_ply is not None:
        turn_text = f"Просмотр: {state.get('shown_ply', 0)}/{state.get('total_plies', 0)}"
        turn_color = (255, 224, 130)
    elif status:
        turn_text = "Игра окончена"
        turn_color = (255, 205, 110)
    else:
        turn_text = "Ход: белые" if board.turn == chess.WHITE else "Ход: чёрные"
        turn_color = (245, 245, 248)
        turn_disc = "w" if board.turn == chess.WHITE else "b"
    turn_y = 56
    if turn_disc is not None:
        dcx, dcy = x + 11, turn_y + font_mid.get_height() // 2 - 1
        if turn_disc == "w":
            pygame.draw.circle(screen, (242, 242, 246), (dcx, dcy), 10)
            pygame.draw.circle(screen, (28, 28, 34), (dcx, dcy), 10, 2)
        else:
            pygame.draw.circle(screen, (24, 24, 30), (dcx, dcy), 10)
            pygame.draw.circle(screen, (150, 152, 170), (dcx, dcy), 10, 2)
        turn_x = x + 28
    else:
        turn_x = x
    screen.blit(text_surf(font_mid, turn_text, True, turn_color), (turn_x, turn_y))

    # Строка статуса / режима / «движок думает» с цветной точкой-индикатором
    info_color = DIM
    engine = state.get("engine")
    duel = state.get("duel", False)
    engine2 = state.get("duel_engine")
    premove = state.get("premove")
    bot = state.get("bot")
    bot_custom = bot is not None and bot.get("id") != DEFAULT_BOT_ID
    if train is not None:
        n_tr = len(train["plies"])
        if train.get("solved"):
            info_text, info_color = "Верно! Enter или → — дальше", (130, 220, 140)
        elif train.get("wrong") is not None:
            info_text, info_color = "Не лучший ход — попробуй ещё", (255, 150, 110)
        else:
            info_text, info_color = f"Ошибка {train['i'] + 1} из {n_tr}: найди лучший ход", (130, 200, 255)
    elif view_ply is not None:
        # В просмотре подсказываем, как вернуться к живой партии
        info_text, info_color = "→ или клик по доске — вернуться к игре", (130, 200, 255)
    elif status:
        info_text, info_color = status, (255, 200, 90)
    elif board.is_check():
        info_text, info_color = "Шах!", (255, 110, 100)
    elif state.get("engine_error"):
        info_text, info_color = "Ошибка движка :(", (255, 110, 100)
    elif premove:
        try:
            if isinstance(premove, tuple) and len(premove) == 2 and isinstance(premove[0], int):
                pm_list = [premove]
            else:
                pm_list = [tuple(m) for m in premove]
            first = pm_list[0]
            pm_txt = f"{chess.square_name(first[0])}-{chess.square_name(first[1])}"
            if len(pm_list) > 1:
                pm_txt += f" +{len(pm_list) - 1}"
        except Exception:
            pm_txt = "?"
        info_text, info_color = f"Премув: {pm_txt}", (255, 170, 90)
    elif duel and engine is not None and engine2 is not None and (engine.busy or engine2.busy):
        info_text, info_color = f"{state.get('engine_name') or 'Движок'} думает...", (130, 200, 255)
    elif duel and engine is not None and engine2 is not None:
        info_text, info_color = (
            f"Дуэль: белые {engine.skill} · чёрные {engine2.skill}",
            (255, 221, 51),
        )
    elif engine is not None and state.get("engine_enabled") and engine.busy:
        thinker = bot["name"] if bot_custom else (state.get("engine_name") or "Движок")
        info_text, info_color = f"{thinker} думает...", (130, 200, 255)
    elif engine is not None and state.get("engine_enabled"):
        if bot_custom:
            info_text = f"ИИ: {bot['name']} · Эло {bot['elo']}"
        else:
            info_text = f"ИИ: {state.get('engine_name') or 'Stockfish'} · сила {engine.skill}"
    elif engine is not None:
        info_text = "Режим: два игрока"
    else:
        info_text = "Движок не найден — O: настройки"
    info_y = 90
    info_surf = text_surf(f_small, fit_text(f_small, info_text, content_w - 92), True, info_color)
    pygame.draw.circle(screen, info_color, (x + 5, info_y + info_surf.get_height() // 2), 4)
    screen.blit(info_surf, (x + 16, info_y))
    if buttons.get("engine_info") is not None and f_head is not None:
        hs = text_surf(f_head, "НАСТРОЙКИ", True, (108, 110, 134))
        screen.blit(hs, (right - hs.get_width(), info_y + 5))

    # --- Вкладки: Ходы / Обзор / Линии ---
    tab = state.get("tab", "moves")
    for key, label, name in (
        ("tab_moves", "Ходы", "moves"),
        ("tab_review", "Обзор", "review"),
        ("tab_lines", "Линии", "lines"),
    ):
        rect = buttons.get(key)
        if rect is None:
            continue
        active = (train is None and tab == name)
        if active:
            fill, border, text_col = (54, 58, 82), (98, 106, 150), (245, 245, 250)
        else:
            fill, border, text_col = (32, 32, 42), (48, 48, 62), (148, 150, 170)
            if rect.collidepoint(mouse_pos) and train is None:
                fill = (42, 44, 60)
        pygame.draw.rect(screen, fill, rect, border_radius=8)
        pygame.draw.rect(screen, border, rect, 1, border_radius=8)
        ts = text_surf(f_chip, label, True, text_col)
        screen.blit(ts, ts.get_rect(center=rect.center))

    log = state.get("move_log", [])
    qualities = state.get("qualities", [])
    shown_ply = state.get("shown_ply", len(log))
    total = len(log)
    shown_ply = state.get("shown_ply", total)

    if train is not None:
        # ---------------- Режим «Исправить ошибки» ----------------
        screen.blit(_render_tracked(f_head, "ИСПРАВЛЕНИЕ ОШИБОК", DIM, 1.2), (x, 150))
        n_tr = len(train["plies"])
        idx_tr = train["i"]
        ply_tr = train["plies"][idx_tr]
        q_tr = qualities[ply_tr - 1] if ply_tr - 1 < len(qualities) else None
        q_info = QUALITY_INFO.get(q_tr, {"label": "Ошибка", "color": (255, 164, 89)})
        san_tr = display_san(log[ply_tr - 1]) if ply_tr - 1 < len(log) else "?"
        side_txt = "белых" if ply_tr % 2 == 1 else "чёрных"
        move_no = (ply_tr + 1) // 2
        screen.blit(text_surf(f_val, f"Ошибка {idx_tr + 1} из {n_tr}", True, (245, 245, 250)), (x, 168))
        dot_x = right - 10
        for k in range(n_tr - 1, -1, -1):
            col = (130, 220, 140) if k < idx_tr else ((255, 221, 51) if k == idx_tr else (62, 64, 84))
            pygame.draw.circle(screen, col, (dot_x, 181), 4)
            dot_x -= 13
        desc = f"Ход {move_no}. {san_tr} — {q_info['label'].lower()}"
        screen.blit(text_surf(f_lab, fit_text(f_lab, desc, content_w), True, q_info["color"]), (x, 202))
        screen.blit(text_surf(f_small, f"Найди лучший ход за {side_txt}:", True, (220, 222, 235)), (x, 230))
        fb = pygame.Rect(x - 4, 260, content_w + 8, 64)
        pygame.draw.rect(screen, CARD, fb, border_radius=10)
        pygame.draw.rect(screen, (52, 52, 68), fb, 1, border_radius=10)
        if train.get("solved"):
            best_san = train.get("best_san") or ""
            l1 = "Верно! Это лучший ход" + (f": {best_san}" if best_san else "")
            screen.blit(text_surf(f_lab, fit_text(f_lab, l1, content_w - 16), True, (140, 226, 150)), (x + 6, 270))
            l2 = "Enter или → — следующий" if idx_tr + 1 < n_tr else "Enter или → — завершить разбор"
            screen.blit(text_surf(f_tiny, l2, True, (170, 200, 180)), (x + 6, 297))
        elif train.get("wrong") is not None:
            screen.blit(text_surf(f_lab, "Не лучший ход — попробуй ещё", True, (255, 150, 110)), (x + 6, 270))
            screen.blit(text_surf(f_tiny, "Подсказки скрыты: ищи сильнейшее продолжение", True, (170, 170, 186)), (x + 6, 297))
        else:
            screen.blit(text_surf(f_lab, "Твой ход на доске", True, (230, 232, 242)), (x + 6, 270))
            screen.blit(text_surf(f_tiny, "Кликни по фигуре и клетке (или перетащи)", True, (150, 152, 170)), (x + 6, 297))
        if train.get("attempts"):
            att = text_surf(f_tiny, f"Неудачных попыток: {train['attempts']}", True, (128, 128, 148))
            screen.blit(att, (x, 334))
        solved = bool(train.get("solved"))
        b_next = buttons.get("train_next")
        b_skip = buttons.get("train_skip")
        b_exit = buttons.get("train_exit")
        if b_next is not None:
            draw_button(screen, b_next, "Дальше →", BTN_ON if solved else BTN_DISABLED,
                        solved and b_next.collidepoint(mouse_pos), f_btn, align="center", enabled=solved)
        if b_skip is not None:
            draw_button(screen, b_skip, "Пропустить", BTN, b_skip.collidepoint(mouse_pos), f_btn, align="center")
        if b_exit is not None:
            draw_button(screen, b_exit, "Выйти", BTN, b_exit.collidepoint(mouse_pos), f_btn, align="center")
    elif tab == "review":
        # ---------------- Вкладка «Обзор»: таблица оценок + график ----------------
        hdr = _render_tracked(f_head, "ОЦЕНКА ХОДОВ", DIM, 1.2)
        screen.blit(hdr, (x, 150))
        tb = buttons.get("train_btn")
        if tb is not None:
            can_train = engine is not None
            draw_button(screen, tb, "Исправить (M)", BTN if can_train else BTN_DISABLED,
                        can_train and tb.collidepoint(mouse_pos), f_chip, align="center", enabled=can_train)
        count_w_x = x + 156
        icon_cx = x + 228
        count_b_x = x + 280
        for text, px, mode in (("Белые", count_w_x, "r"), ("Ход", icon_cx, "c"), ("Чёрные", count_b_x, "l")):
            cs = text_surf(f_head, text, True, (118, 118, 140))
            if mode == "r":
                screen.blit(cs, (px - cs.get_width(), 172))
            elif mode == "c":
                screen.blit(cs, (px - cs.get_width() // 2, 172))
            else:
                screen.blit(cs, (px, 172))
        counts = quality_counts(qualities, state.get("total_plies", len(qualities)))
        row_y = 186
        for idx, key in enumerate(QUALITY_ORDER):
            info = QUALITY_INFO[key]
            cy = row_y + 8
            if idx % 2 == 1:
                stripe = pygame.Rect(x - 8, row_y, right - x + 16, 17)
                pygame.draw.rect(screen, CARD, stripe, border_radius=6)
            label = text_surf(f_lab, info["label"], True, (232, 232, 238))
            screen.blit(label, (x, cy - label.get_height() // 2))
            wc_color = info["color"] if counts[key][0] else (104, 104, 124)
            wc = text_surf(f_lab, str(counts[key][0]), True, wc_color)
            screen.blit(wc, (count_w_x - wc.get_width(), cy - wc.get_height() // 2))
            draw_quality_icon(screen, icon_cx, cy, 9, key)
            bc_color = info["color"] if counts[key][1] else (104, 104, 124)
            bc = text_surf(f_lab, str(counts[key][1]), True, bc_color)
            screen.blit(bc, (count_b_x, cy - bc.get_height() // 2))
            row_y += 17
        graph_rect = buttons.get("graph")
        if graph_rect is not None:
            draw_eval_graph(
                screen, graph_rect, state.get("eval_history"), qualities,
                state.get("total_plies", len(qualities)), shown_ply, engine is not None,
            )
    elif tab == "lines":
        # ---------------- Вкладка «Линии»: топ-3 продолжения движка ----------------
        screen.blit(_render_tracked(f_head, "ЛУЧШИЕ ПРОДОЛЖЕНИЯ", DIM, 1.2), (x, 150))
        meta = (state.get("eval_meta") or {}).get(shown_ply) or {}
        lines = meta.get("lines") or []
        if engine is None:
            screen.blit(text_surf(f_small, "Stockfish не найден —", True, (150, 150, 168)), (x, 200))
            screen.blit(text_surf(f_small, "подсказка недоступна.", True, (150, 150, 168)), (x, 224))
        elif not lines:
            screen.blit(text_surf(f_small, "Анализирую позицию…", True, (130, 200, 255)), (x, 200))
        else:
            y = 172
            shown_lines = lines[:3]
            for i, line in enumerate(shown_lines):
                cp = line.get("cp")
                eval_txt = format_eval(cp)
                ec = pygame.Rect(x, y, 56, 22)
                if cp is None or abs(cp) <= 25:
                    bg, bd, fg = (48, 50, 64), (76, 79, 102), (235, 235, 242)
                elif cp > 0:
                    bg, bd, fg = (238, 240, 244), (255, 255, 255), (24, 24, 30)
                else:
                    bg, bd, fg = (34, 35, 46), (92, 96, 124), (240, 241, 246)
                pygame.draw.rect(screen, bg, ec, border_radius=11)
                pygame.draw.rect(screen, bd, ec, 1, border_radius=11)
                es = text_surf(f_chip, eval_txt, True, fg)
                screen.blit(es, es.get_rect(center=ec.center))
                san_line = pv_to_san(board, line.get("uci") or [], max_plies=10)
                wrapped = wrap_text(f_tiny, san_line, content_w - 66, max_lines=3)
                ty = y + 1
                for ln in wrapped:
                    screen.blit(text_surf(f_tiny, ln, True, (232, 232, 240) if i == 0 else (196, 198, 212)), (x + 66, ty))
                    ty += 17
                y = max(y + 70, ty + 8)
                if i < len(shown_lines) - 1:
                    pygame.draw.line(screen, (48, 48, 62), (x, y - 6), (right, y - 6), 1)
        note = "Зелёная стрелка — лучший ход" if state.get("hint") else "H — включить подсказку"
        screen.blit(text_surf(f_tiny, note, True, (128, 128, 148)), (x, 450))
    else:
        # ---------------- Вкладка «Ходы»: дебют + просторный список ходов ----------------
        opening = opening_for(board.move_stack) if total else None
        if opening:
            op_text, op_color = f"{opening[0]} · {opening[1]}", (228, 212, 156)
        elif total == 0 or shown_ply == 0:
            op_text, op_color = "Начальная позиция", (128, 128, 148)
        else:
            op_text, op_color = "Дебют вне справочника", (128, 128, 148)
        screen.blit(text_surf(f_lab, fit_text(f_lab, op_text, content_w), True, op_color), (x, 146))
        pygame.draw.line(screen, (48, 48, 62), (x, 168), (right, 168), 1)
        if total == 0:
            empty = text_surf(f_small, "Ходов пока нет — начни партию!", True, (128, 128, 148))
            screen.blit(empty, empty.get_rect(center=(x + content_w // 2, 300)))
        else:
            rows_y = 174
            visible_rows = 14
            pair_count = (total + 1) // 2
            shown_pair = (shown_ply - 1) // 2 if shown_ply > 0 else 0
            start_pair = max(0, min(shown_pair - visible_rows // 2, pair_count - visible_rows))
            col_w = 152
            for row in range(visible_rows):
                pair = start_pair + row
                if pair >= pair_count:
                    break
                wy = rows_y + row * 20
                num_surf = text_surf(f_tiny, f"{pair + 1}.", True, (118, 118, 140))
                screen.blit(num_surf, (x + 2, wy + 10 - num_surf.get_height() // 2))
                for col in range(2):
                    idx = pair * 2 + col
                    if idx >= total:
                        break
                    ply = idx + 1
                    cx = x + 30 + col * (col_w + 4)
                    q = qualities[idx] if idx < len(qualities) else None
                    has_icon = q in QUALITY_INFO
                    san_text = display_san(log[idx])
                    cell = pygame.Rect(cx - 5, wy, col_w - 2, 20)
                    if ply == shown_ply:
                        pygame.draw.rect(screen, (62, 55, 30), cell, border_radius=6)
                        pygame.draw.rect(screen, (112, 96, 40), cell, 1, border_radius=6)
                        san_color = (255, 226, 110)
                    else:
                        san_color = (236, 236, 242)
                    san_surf = text_surf(f_move, san_text, True, san_color)
                    screen.blit(san_surf, (cx, wy + 10 - san_surf.get_height() // 2))
                    if has_icon:
                        draw_quality_icon(screen, cx + san_surf.get_width() + 15, wy + 10, 9, q)
            if pair_count > visible_rows:
                track = pygame.Rect(right - 3, rows_y, 3, visible_rows * 20)
                pygame.draw.rect(screen, (40, 40, 52), track, border_radius=2)
                thumb_h = max(16, int(track.height * visible_rows / pair_count))
                thumb_y = track.y + int((track.height - thumb_h) * (start_pair / max(1, pair_count - visible_rows)))
                pygame.draw.rect(screen, (92, 96, 128), pygame.Rect(track.x, thumb_y, 3, thumb_h), border_radius=2)

    # --- Кнопки ---
    def hover(rect):
        return rect.collidepoint(mouse_pos)

    draw_button(screen, buttons["new"], "Новая игра", BTN, hover(buttons["new"]), f_btn, key="R")
    draw_button(screen, buttons["undo"], "Отменить ход", BTN, hover(buttons["undo"]), f_btn, key="U")

    eng_name = state.get("engine_name") or "Stockfish"
    if engine is not None:
        on = state.get("engine_enabled")
        label = f"{eng_name}: ВКЛ" if on else f"{eng_name}: выкл"
        draw_button(
            screen,
            buttons["engine"],
            label,
            BTN_ON if on else BTN,
            hover(buttons["engine"]),
            f_btn,
            key="E",
        )
        if duel and engine2 is not None:
            # Дуэль: отдельная сила для белых и для чёрных — две компактные группы
            group_w = (content_w - 8) // 2
            groups = (
                ("Белые", engine, x, "duel_minus_w", "duel_plus_w"),
                ("Чёрные", engine2, x + group_w + 8, "duel_minus_b", "duel_plus_b"),
            )
            for title, eng, gx, minus_key, plus_key in groups:
                grp = pygame.Rect(gx - 2, 660, group_w + 4, 28)
                pygame.draw.rect(screen, CARD, grp, border_radius=9)
                pygame.draw.rect(screen, (50, 50, 64), grp, 1, border_radius=9)
                t1 = text_surf(f_small, title, True, (168, 168, 188))
                t2 = text_surf(f_val, str(eng.skill), True, TEXT)
                total_w = t1.get_width() + 6 + t2.get_width()
                sx = gx + group_w // 2 - total_w // 2
                screen.blit(t1, (sx, 674 - t1.get_height() // 2))
                screen.blit(t2, (sx + t1.get_width() + 6, 674 - t2.get_height() // 2))
                draw_button(screen, buttons[minus_key], "−", BTN, hover(buttons[minus_key]), f_val, align="center")
                draw_button(screen, buttons[plus_key], "+", BTN, hover(buttons[plus_key]), f_val, align="center")
        else:
            t1 = text_surf(f_small, "Сила ИИ", True, (168, 168, 188))
            t2 = text_surf(f_val, str(engine.skill), True, TEXT)
            total_w = t1.get_width() + 8 + t2.get_width()
            sx = PANEL_X + PANEL_W // 2 - total_w // 2
            screen.blit(t1, (sx, 674 - t1.get_height() // 2))
            screen.blit(t2, (sx + t1.get_width() + 8, 674 - t2.get_height() // 2))
            draw_button(screen, buttons["skill_minus"], "−", BTN, hover(buttons["skill_minus"]), f_val, align="center")
            draw_button(screen, buttons["skill_plus"], "+", BTN, hover(buttons["skill_plus"]), f_val, align="center")
    else:
        draw_button(screen, buttons["engine"], "Движок не найден", BTN_OFF, False, f_btn)

    # Дуэль движков (Stockfish vs Stockfish или выбранный UCI-движок)
    duel_btn = buttons.get("duel")
    if duel_btn is not None:
        if engine is not None:
            duel_label = f"Дуэль {eng_name}: ВКЛ" if duel else f"Дуэль {eng_name}"
            draw_button(
                screen,
                duel_btn,
                duel_label,
                BTN_ON if duel else BTN,
                hover(duel_btn),
                f_btn,
                key="D",
            )
        else:
            draw_button(screen, duel_btn, "Дуэль: нужен движок", BTN_OFF, False, f_btn)

    # Кто играет светлыми (человек может выбрать сторону)
    human_white = state.get("player_color", chess.WHITE) == chess.WHITE
    side_label = "Сторона: белые" if human_white else "Сторона: чёрные"
    draw_button(
        screen,
        buttons["side"],
        side_label,
        BTN,
        hover(buttons["side"]),
        f_btn,
        key="S",
    )

    can_prev = total > 0 and view_ply != 0 and train is None
    can_next = view_ply is not None and train is None
    draw_button(
        screen,
        buttons["prev"],
        "←  Ход назад",
        BTN if can_prev else BTN_DISABLED,
        can_prev and hover(buttons["prev"]),
        f_btn,
        align="center",
        enabled=can_prev,
    )
    draw_button(
        screen,
        buttons["next"],
        "Ход вперёд  →",
        BTN if can_next else BTN_DISABLED,
        can_next and hover(buttons["next"]),
        f_btn,
        align="center",
        enabled=can_next,
    )

    # --- Инструменты внизу панели: редактор, «Угадай Эло», настройки движка ---
    for key, label in (
        ("btn_editor", "Редактор · F2"),
        ("btn_guess", "Угадай Эло · G"),
        ("btn_settings", "Движок · O"),
    ):
        rect = buttons.get(key)
        if rect is not None:
            draw_button(screen, rect, label, BTN, hover(rect), f_chip, align="center")


def export_fen(board):
    """FEN текущей позиции на доске."""
    return board.fen()


def draw_help_overlay(screen):
    """Оверлей справки со всеми клавишами и возможностями (F1 / ?)."""
    screen.blit(_dim_surface(178), (0, 0))
    w, h = 960, 600
    box = pygame.Rect((WIDTH - w) // 2, (HEIGHT - h) // 2, w, h)
    pygame.draw.rect(screen, (30, 30, 38), box, border_radius=16)
    pygame.draw.rect(screen, (72, 74, 98), box, 1, border_radius=16)

    f_title = font_value or font_small or font_tiny
    f_key = font_chip or font_tiny
    f_txt = font_tiny or font_small
    f_head = font_head or font_tiny

    if f_title is not None:
        title = text_surf(f_title, "ChessAn — управление и подсказки", True, (245, 245, 250))
        screen.blit(title, (box.x + 30, box.y + 18))
    if f_head is not None:
        sub = text_surf(f_head, "F1 ИЛИ ? — ЗАКРЫТЬ СПРАВКУ", True, (128, 130, 152))
        screen.blit(sub, (box.right - 30 - sub.get_width(), box.y + 26))
    pygame.draw.line(screen, (54, 56, 74), (box.x + 26, box.y + 52), (box.right - 26, box.y + 52), 1)

    sections = (
        ("Игра", (
            ("ЛКМ", "сделать ход: клик или перетаскивание"),
            ("ПКМ", "пометка клетки; протяжка — стрелка"),
            ("R", "новая партия"),
            ("U", "отменить ход"),
            ("E", "включить / выключить ИИ-соперника"),
            ("S", "сменить сторону (новая партия)"),
            ("D", "дуэль Stockfish против Stockfish"),
            ("N", "боты-соперники: аватар, Эло, стиль игры"),
            ("− / +", "сила ИИ (в дуэли — отдельно за белых и чёрных)"),
            ("Q R B N", "выбор фигуры при превращении пешки"),
            ("F2", "редактор доски: очистить и расставить позицию"),
            ("G", "Угадай Эло: партия с chess.com, рейтинг скрыт"),
            ("O", "движок: .exe, потоки CPU, память Hash"),
        )),
        ("Просмотр и анализ", (
            ("← / →", "прошлый / следующий ход; → из просмотра — к игре"),
            ("клик", "в просмотре клик по доске возвращает к партии"),
            ("H", "подсказка: стрелка лучшего хода и топ-3 линии"),
            ("Tab", "вкладка: Ходы → Обзор → Линии"),
            ("график", "клик по графику в «Обзоре» — переход к позиции"),
            ("M", "режим «Исправить ошибки» (нужен движок)"),
            ("Enter / →", "в тренировке — следующая ошибка"),
            ("Esc", "отмена, выход из тренировки или просмотра"),
        )),
        ("Оформление и время", (
            ("F", "перевернуть доску (независимо от стороны)"),
            ("B", "тема доски: Дерево, Зелёная, Синяя, Графит"),
            ("V", "набор фигур: Классика, Минимал"),
            ("C", "координаты внутри / снаружи доски"),
            ("T", "контроль времени: без часов, пуля, блиц, рапид"),
            ("премув", "пока думает ИИ: ход или цепочка; Esc — отмена"),
        )),
        ("Импорт, экспорт и обновления", (
            ("I", "импорт PGN или FEN (Ctrl+V, Enter — загрузить)"),
            ("Ctrl+V", "FEN или PGN из буфера — сразу открыть"),
            ("P", "скопировать PGN партии в буфер обмена"),
            ("Shift+P", "скопировать FEN позиции в буфер обмена"),
            ("F3", "центр обновлений: проверить, скачать, установить"),
            ("F1 / ?", "эта справка (закрывается любой клавишей)"),
        )),
    )

    col_x = (box.x + 30, box.x + 500)
    col_y = [box.y + 66, box.y + 66]
    col_w = 430
    key_w = 100
    row_h = 22
    for idx, (title, rows) in enumerate(sections):
        cx = col_x[idx % 2]
        cy = col_y[idx % 2]
        if f_head is not None:
            screen.blit(_render_tracked(f_head, title.upper(), (255, 221, 51), 1.2), (cx, cy))
        cy += 24
        for key, desc in rows:
            if f_key is not None:
                ks = text_surf(f_key, key, True, (240, 224, 150))
                screen.blit(ks, (cx, cy + 1))
            if f_txt is not None:
                ds = text_surf(f_txt, fit_text(f_txt, desc, col_w - key_w), True, (212, 214, 230))
                screen.blit(ds, (cx + key_w, cy))
            cy += row_h
        col_y[idx % 2] = cy + 14

    if f_txt is not None:
        foot = text_surf(f_txt, "Нажми любую клавишу или кликни, чтобы закрыть", True, (140, 142, 164))
        screen.blit(foot, foot.get_rect(midbottom=(box.centerx, box.bottom - 14)))


def input_overlay_layout():
    """Раскладка диалога импорта PGN/FEN.

    На Android диалог компактный и прижат кверху, а кнопки «Вставить»/«ОК»/«✕»
    вынесены в верхний ряд: их не закрывает экранная клавиатура (IME).
    """
    if IS_ANDROID:
        box = pygame.Rect(BOARD_X + (BOARD - 640) // 2, 10, 640, 400)
        L = {
            "box": box,
            "title_y": box.y + 12,
            "sub_y": box.y + 20,
        }
        action_y = box.y + 48
        L["paste"] = pygame.Rect(box.x + 22, action_y, 190, 54)
        L["ok"] = pygame.Rect(L["paste"].right + 10, action_y, 130, 54)
        L["cancel"] = pygame.Rect(box.right - 22 - 54, action_y, 54, 54)
        L["area"] = pygame.Rect(box.x + 22, action_y + 64, box.width - 44, 228)
        L["msg_y"] = L["area"].bottom + 6
        L["hint2_y"] = L["msg_y"] + 20
        return L
    box = pygame.Rect(BOARD_X + (BOARD - 640) // 2, 150, 640, 400)
    area = pygame.Rect(box.x + 22, box.y + 58, box.width - 44, 244)
    return {
        "box": box, "area": area,
        "title_y": box.y + 16, "sub_y": box.y + 26,
        "msg_y": area.bottom + 10, "hint2_y": area.bottom + 30,
    }


def draw_input_overlay(screen, text_input, now, mouse_pos=None):
    """Диалог импорта PGN/FEN: поле ввода с прокруткой, ошибки и подсказки."""
    screen.blit(_dim_surface(178), (0, 0))
    Lb = input_overlay_layout()
    box = Lb["box"]
    pygame.draw.rect(screen, (30, 30, 38), box, border_radius=16)
    pygame.draw.rect(screen, (72, 74, 98), box, 1, border_radius=16)

    if IS_ANDROID:
        f_title = android_font(21, bold=True)
        f_txt = android_font(18)
        f_tiny = android_font(14)
    else:
        f_title = font_value or font_small or font_tiny
        f_txt = font_small or font_tiny
        f_tiny = font_tiny or font_small

    if f_title is not None:
        screen.blit(text_surf(f_title, "Импорт партии", True, (245, 245, 250)), (box.x + 24, Lb["title_y"]))
    if f_tiny is not None:
        sub = text_surf(f_tiny, "PGN или FEN — определится автоматически", True, (128, 130, 152))
        screen.blit(sub, (box.right - 24 - sub.get_width(), Lb["sub_y"]))

    area = Lb["area"]
    pygame.draw.rect(screen, (21, 21, 28), area, border_radius=10)
    border_col = (255, 110, 100) if text_input.get("error") else (84, 88, 116)
    pygame.draw.rect(screen, border_col, area, 1, border_radius=10)

    text = text_input.get("text", "")
    inner_w = area.width - 20
    if f_txt is not None and text:
        lines = []
        for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            if not raw_line.strip():
                lines.append("")
                continue
            lines.extend(wrap_text(f_txt, raw_line, inner_w, max_lines=40))
        line_h = f_txt.get_height() + 2
        max_visible = max(1, (area.height - 16) // line_h)
        visible = lines[-max_visible:]
        ty = area.y + 8
        for ln in visible:
            screen.blit(text_surf(f_txt, ln, True, (232, 232, 242)), (area.x + 10, ty))
            ty += line_h
        # мигающий курсор в конце последней строки
        if visible and int(now * 2) % 2 == 0:
            last_w = f_txt.size(visible[-1])[0]
            cy = area.y + 8 + (len(visible) - 1) * line_h
            pygame.draw.rect(screen, (255, 221, 51), pygame.Rect(area.x + 10 + last_w + 2, cy + 2, 2, line_h - 4))
    elif f_txt is not None:
        ph1 = "Вставь PGN или FEN — нажми «Вставить»:" if IS_ANDROID else "Вставь PGN (Ctrl+V), например:"
        ph2 = "1. e4 e5 2. Nf3 Nc6 3. Bb5 a6 …"
        ph3 = "или FEN: rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"
        screen.blit(text_surf(f_txt, ph1, True, (120, 122, 142)), (area.x + 10, area.y + 10))
        if f_tiny is not None:
            screen.blit(text_surf(f_tiny, ph2, True, (110, 112, 132)), (area.x + 10, area.y + 36))
            screen.blit(text_surf(f_tiny, fit_text(f_tiny, ph3, inner_w), True, (110, 112, 132)), (area.x + 10, area.y + 58))
        if int(now * 2) % 2 == 0:
            pygame.draw.rect(screen, (255, 221, 51), pygame.Rect(area.x + 10, area.y + 12, 2, f_txt.get_height() - 4))

    msg_y = Lb["msg_y"]
    if f_tiny is not None:
        err = text_input.get("error")
        if err:
            screen.blit(text_surf(f_tiny, fit_text(f_tiny, err, box.width - 48), True, (255, 130, 116)), (box.x + 24, msg_y))
        else:
            hint_txt = (
                "«Вставить» — из буфера · «ОК» — импортировать · «✕» — отмена"
                if IS_ANDROID
                else "Ctrl+V — вставить из буфера · Enter — импортировать · Esc — отмена"
            )
            screen.blit(text_surf(f_tiny, fit_text(f_tiny, hint_txt, box.width - 48), True, (150, 152, 174)), (box.x + 24, msg_y))
        screen.blit(
            text_surf(f_tiny, fit_text(f_tiny, "Импорт заменит текущую партию; её можно будет отменить кнопкой «Новая игра»", box.width - 48), True, (108, 110, 132)),
            (box.x + 24, Lb["hint2_y"]),
        )
    if IS_ANDROID:
        f_btn = android_font(20, bold=True)
        if f_btn is not None:
            def _hov(rect):
                return bool(mouse_pos is not None and rect.collidepoint(mouse_pos))

            draw_button(screen, Lb["paste"], "Вставить", (58, 108, 214), _hov(Lb["paste"]), f_btn, align="center")
            can_ok = bool(text.strip())
            draw_button(screen, Lb["ok"], "ОК", (58, 128, 86) if can_ok else BTN_DISABLED,
                        can_ok and _hov(Lb["ok"]), f_btn, align="center", enabled=can_ok)
            draw_button(screen, Lb["cancel"], "✕", BTN, _hov(Lb["cancel"]), f_btn, align="center")


# ======================================================================
#  Редактор доски (F2): расставить любую позицию вручную
# ======================================================================

EDITOR_PIECE_ORDER = (
    chess.KING, chess.QUEEN, chess.ROOK, chess.BISHOP, chess.KNIGHT, chess.PAWN,
)
EDITOR_CELL = 50
EDITOR_GAP = 8


def editor_layout():
    """Раскладка редактора доски: палитра фигур, переключатели и кнопки."""
    x = PANEL_X + 16
    content_w = PANEL_W - 32
    L = {"card": pygame.Rect(PANEL_X - 6, 4, PANEL_W + 12, HEIGHT - 8)}
    pal_w = 6 * EDITOR_CELL + 5 * EDITOR_GAP
    pal_x = x + (content_w - pal_w) // 2
    for row, color in enumerate((chess.WHITE, chess.BLACK)):
        y = 86 + row * (EDITOR_CELL + 10)
        for i, pt in enumerate(EDITOR_PIECE_ORDER):
            L[("piece", color, pt)] = pygame.Rect(
                pal_x + i * (EDITOR_CELL + EDITOR_GAP), y, EDITOR_CELL, EDITOR_CELL
            )
    L["erase"] = pygame.Rect(x, 210, content_w, 34)
    half = (content_w - 8) // 2
    L["turn_w"] = pygame.Rect(x, 272, half, 30)
    L["turn_b"] = pygame.Rect(x + half + 8, 272, half, 30)
    q = (content_w - 3 * 6) // 4
    for i, key in enumerate(("K", "Q", "k", "q")):
        L["castle_" + key] = pygame.Rect(x + i * (q + 6), 338, q, 30)
    L["clear"] = pygame.Rect(x, 396, content_w, 34)
    L["start"] = pygame.Rect(x, 436, content_w, 34)
    L["apply"] = pygame.Rect(x, 484, content_w, 42)
    L["close"] = pygame.Rect(x, 534, content_w, 30)
    return L


def editor_set_piece(eb, sq, piece, color):
    """Ставит фигуру в редакторе; None — стереть клетку. Возвращает текст ошибки или ''."""
    rank = chess.square_rank(sq)
    if piece is not None:
        if piece.piece_type == chess.PAWN and rank in (0, 7):
            return "Пешку нельзя ставить на 1-ю или 8-ю горизонталь"
        if piece.piece_type == chess.KING:
            # Второго короля того же цвета заменяем (на доске всегда один)
            old = eb.king(color)
            if old is not None and old != sq:
                eb.remove_piece_at(old)
    eb.remove_piece_at(sq)
    if piece is not None:
        eb.set_piece_at(sq, chess.Piece(piece.piece_type, color))
    eb.clear_stack()
    return ""


def editor_validation_error(eb):
    """Почему позицию нельзя применить ('' — всё в порядке)."""
    eb.castling_rights &= eb.clean_castling_rights()
    st = eb.status()
    if st == chess.STATUS_VALID:
        return ""
    has_white = eb.king(chess.WHITE) is not None
    has_black = eb.king(chess.BLACK) is not None
    if not has_white and not has_black:
        return "Нужны оба короля — белый и чёрный"
    if not has_white:
        return "На доске нет белого короля"
    if not has_black:
        return "На доске нет чёрного короля"
    if st & chess.STATUS_EMPTY_BOARD:
        return "Доска пуста — расставь фигуры"
    if st & chess.STATUS_PAWNS_ON_BACKRANK:
        return "Пешка не может стоять на 1-й или 8-й горизонтали"
    if st & chess.STATUS_OPPOSITE_CHECK:
        return "Шах объявлен стороне, которая не ходит — так не бывает"
    if st & chess.STATUS_TOO_MANY_KINGS:
        return "На доске слишком много королей"
    if st & chess.STATUS_IMPOSSIBLE_CHECK:
        return "Невозможная позиция: под шахом стоят оба короля"
    if st & chess.STATUS_TOO_MUCH_MATERIAL:
        return "Слишком много фигур для такой позиции"
    return "Некорректная позиция — проверь расстановку"


def draw_editor_screen(screen, editor, now, mouse_pos):
    """Полноэкранный редактор доски: доска с расставляемыми фигурами + панель."""
    draw_app_background(screen)
    draw_snow(screen, now)
    draw_board_base(screen)
    eb = editor["board"]
    # подсветка клетки под курсором
    hover_sq = square_at(mouse_pos)
    if hover_sq is not None:
        hl = pygame.Surface((CELL, CELL), pygame.SRCALPHA)
        hl.fill((255, 221, 51, 46))
        screen.blit(hl, square_rect(hover_sq).topleft)
    draw_pieces(screen, eb)
    draw_coords(screen)

    L = editor_layout()
    f_val = font_value or _effect_font(18)
    f_txt = font_small or _effect_font(16)
    f_tiny = font_tiny or _effect_font(13)
    f_head = font_head or _effect_font(11)
    f_chip = font_chip or f_tiny
    x = PANEL_X + 16
    content_w = PANEL_W - 32

    draw_panel_card(screen, L["card"])
    screen.blit(_render_tracked(f_head, "РЕДАКТОР ДОСКИ", VERITY_YELLOW, 1.2), (x, 20))
    sub = "Выбери фигуру и кликни по клетке · ПКМ — стереть"
    screen.blit(text_surf(f_tiny, fit_text(f_tiny, sub, content_w), True, (140, 142, 164)), (x, 38))

    # Палитра фигур: белые и чёрные
    for color in (chess.WHITE, chess.BLACK):
        for pt in EDITOR_PIECE_ORDER:
            rect = L[("piece", color, pt)]
            selected = editor.get("piece") == (color, pt)
            hov = rect.collidepoint(mouse_pos)
            fill = (56, 60, 86) if selected else ((46, 46, 60) if hov else CARD)
            border = SEL if selected else ((88, 92, 120) if hov else (54, 54, 70))
            pygame.draw.rect(screen, fill, rect, border_radius=10)
            pygame.draw.rect(screen, border, rect, 2 if selected else 1, border_radius=10)
            surf = captured_surface(chess.Piece(pt, color), 42)
            screen.blit(surf, surf.get_rect(center=rect.center))

    rect = L["erase"]
    erase_on = editor.get("piece") is None
    draw_button(screen, rect, "Ластик — стереть фигуру", BTN_ON if erase_on else BTN,
                rect.collidepoint(mouse_pos), f_chip, align="center")

    screen.blit(_render_tracked(f_head, "ХОДЯТ", DIM, 1.2), (x, 256))
    for color, key, label in ((chess.WHITE, "turn_w", "Белые"), (chess.BLACK, "turn_b", "Чёрные")):
        rect = L[key]
        on = eb.turn == color
        draw_button(screen, rect, label, BTN_ON if on else BTN,
                    rect.collidepoint(mouse_pos), f_chip, align="center")

    screen.blit(_render_tracked(f_head, "РОКИРОВКИ: K Q — БЕЛЫЕ, k q — ЧЁРНЫЕ", DIM, 1.2), (x, 322))
    for key, bit in (("K", chess.BB_H1), ("Q", chess.BB_A1), ("k", chess.BB_H8), ("q", chess.BB_A8)):
        rect = L["castle_" + key]
        on = bool(eb.castling_rights & bit)
        draw_button(screen, rect, key, BTN_ON if on else BTN,
                    rect.collidepoint(mouse_pos), f_chip, align="center")

    draw_button(screen, L["clear"], "Очистить доску", BTN,
                L["clear"].collidepoint(mouse_pos), f_chip, align="center")
    draw_button(screen, L["start"], "Начальная позиция", BTN,
                L["start"].collidepoint(mouse_pos), f_chip, align="center")
    draw_button(screen, L["apply"], "Применить позицию", (58, 128, 86),
                L["apply"].collidepoint(mouse_pos), f_txt, align="center")
    draw_button(screen, L["close"], "Закрыть (Esc)", BTN,
                L["close"].collidepoint(mouse_pos), f_chip, align="center")

    # Инфо-карточка: сообщение/подсказка и текущий FEN
    info = pygame.Rect(x - 4, 574, content_w + 8, 148)
    pygame.draw.rect(screen, CARD, info, border_radius=10)
    pygame.draw.rect(screen, (52, 52, 68), info, 1, border_radius=10)
    msg = editor.get("message")
    if msg:
        mcol = editor.get("message_color", (130, 220, 140))
        screen.blit(text_surf(f_tiny, fit_text(f_tiny, msg, content_w - 8), True, mcol), (x + 4, 584))
    else:
        screen.blit(text_surf(f_tiny, "Позиция для этюдов и задач из учебника:", True, (170, 172, 190)), (x + 4, 584))
    ty = 606
    for ln in wrap_text(f_tiny, eb.fen(), content_w - 8, max_lines=3):
        screen.blit(text_surf(f_tiny, ln, True, (150, 190, 230)), (x + 4, ty))
        ty += 17
    screen.blit(text_surf(f_tiny, "Enter — применить · Esc — закрыть", True, (128, 128, 148)), (x + 4, 682))
    screen.blit(text_surf(f_tiny, "Нужны оба короля; пешки — не на краю доски", True, (128, 128, 148)), (x + 4, 702))


# ======================================================================
#  Настройки UCI-движка (O): путь к .exe, потоки CPU, память Hash
# ======================================================================

def engine_settings_layout():
    box = pygame.Rect((WIDTH - 760) // 2, (HEIGHT - 640) // 2, 760, 640)
    x = box.x + 28
    right = box.right - 28
    L = {"box": box}
    L["choose"] = pygame.Rect(right - 170, box.y + 94, 170, 36)
    L["path_field"] = pygame.Rect(x, box.y + 94, right - 170 - 10 - x, 36)
    L["reset_path"] = pygame.Rect(right - 140, box.y + 134, 140, 28)
    L["threads_track"] = pygame.Rect(x, box.y + 214, box.width - 56, 8)
    L["threads_hit"] = L["threads_track"].inflate(0, 32)
    L["hash_track"] = pygame.Rect(x, box.y + 288, box.width - 56, 8)
    L["hash_hit"] = L["hash_track"].inflate(0, 32)
    # фон приложения
    L["bg_choose"] = pygame.Rect(right - 170, box.y + 414, 170, 34)
    L["bg_reset"] = pygame.Rect(right - 340, box.y + 414, 160, 34)
    L["bg_field"] = pygame.Rect(x, box.y + 414, right - 340 - 10 - x, 34)
    # Discord RPC
    L["rpc_toggle"] = pygame.Rect(x, box.y + 490, 220, 34)
    L["rpc_id"] = pygame.Rect(x + 230, box.y + 490, right - (x + 230), 34)
    L["apply"] = pygame.Rect(x, box.bottom - 62, 190, 40)
    L["close"] = pygame.Rect(x + 204, box.bottom - 62, 140, 40)
    return L


def slider_ratio_from_x(track, px):
    return max(0.0, min(1.0, (px - track.x) / max(1, track.width)))


def slider_value_from_x(track, px, lo, hi, step=1):
    """Значение ползунка по координате X (с шагом step)."""
    rel = slider_ratio_from_x(track, px)
    val = int(round((lo + rel * (hi - lo)) / step) * step)
    return max(lo, min(hi, val))


def _draw_slider(screen, L, key, value, lo, hi, mouse_pos, f_tiny, f_txt, accent):
    track = L[key + "_track"]
    hit = L[key + "_hit"]
    hov = hit.collidepoint(mouse_pos)
    ratio = 0.0 if hi <= lo else max(0.0, min(1.0, (value - lo) / (hi - lo)))
    pygame.draw.rect(screen, (52, 54, 70), track, border_radius=4)
    filled = pygame.Rect(track.x, track.y, max(0, int(track.width * ratio)), track.height)
    if filled.width > 0:
        pygame.draw.rect(screen, accent, filled, border_radius=4)
    kx = track.x + int(track.width * ratio)
    ky = track.centery
    pygame.draw.circle(screen, (18, 18, 24), (kx, ky), 12 if hov else 11)
    pygame.draw.circle(screen, accent, (kx, ky), 9 if hov else 8)
    pygame.draw.circle(screen, (250, 250, 252), (kx, ky), 3)
    # подписи краёв
    ltxt = text_surf(f_tiny, str(lo), True, (118, 120, 140))
    rtxt = text_surf(f_tiny, str(hi), True, (118, 120, 140))
    screen.blit(ltxt, (track.x, track.bottom + 6))
    screen.blit(rtxt, (track.right - rtxt.get_width(), track.bottom + 6))


def draw_settings_overlay(screen, st, mouse_pos, now):
    """Оверлей настроек движка: путь к .exe, ползунки Threads и Hash."""
    screen.blit(_dim_surface(182), (0, 0))
    L = engine_settings_layout()
    box = L["box"]
    pygame.draw.rect(screen, (30, 30, 38), box, border_radius=16)
    pygame.draw.rect(screen, (72, 74, 98), box, 1, border_radius=16)

    f_val = font_value or _effect_font(18)
    f_txt = font_small or _effect_font(16)
    f_tiny = font_tiny or _effect_font(13)
    f_head = font_head or _effect_font(11)
    f_chip = font_chip or f_tiny
    x = box.x + 28
    right = box.right - 28

    screen.blit(text_surf(f_val, "Настройки UCI-движка", True, (245, 245, 250)), (x, box.y + 18))
    sub = text_surf(f_tiny, "O / Esc — закрыть", True, (128, 130, 152))
    screen.blit(sub, (right - sub.get_width(), box.y + 24))
    pygame.draw.line(screen, (54, 56, 74), (x, box.y + 54), (right, box.y + 54), 1)

    # --- путь к движку ---
    if IS_ANDROID:
        # На Android внешние .exe-движки недоступны — работает только встроенный Stockfish
        screen.blit(text_surf(f_txt, "Движок", True, (220, 222, 236)), (x, box.y + 66))
        field = pygame.Rect(x, box.y + 94, right - x, 36)
        pygame.draw.rect(screen, (21, 21, 28), field, border_radius=9)
        pygame.draw.rect(screen, (62, 64, 84), field, 1, border_radius=9)
        ptxt_s = "Stockfish — встроен в приложение; внешние .exe на Android недоступны"
        ptxt = text_surf(f_tiny, fit_text(f_tiny, ptxt_s, field.width - 20), True, (198, 200, 220))
        screen.blit(ptxt, (field.x + 10, field.centery - ptxt.get_height() // 2))
        cur = text_surf(f_tiny,
            fit_text(f_tiny, "Сейчас: " + (st.get("engine_name") or "—"), 300), True, (128, 130, 152)
        )
        screen.blit(cur, (x, box.y + 141))
    else:
        screen.blit(text_surf(f_txt, "Путь к .exe движка (Stockfish, Lc0, Komodo, Berserk…)", True, (220, 222, 236)), (x, box.y + 66))
        field = L["path_field"]
        pygame.draw.rect(screen, (21, 21, 28), field, border_radius=9)
        pygame.draw.rect(screen, (84, 88, 116), field, 1, border_radius=9)
        path = st.get("path") or ""
        if path:
            ptxt = text_surf(f_tiny, fit_text(f_tiny, path, field.width - 20), True, (232, 232, 242))
        else:
            ptxt = text_surf(f_tiny, "Stockfish — встроенный (по умолчанию)", True, (130, 132, 152))
        screen.blit(ptxt, (field.x + 10, field.centery - ptxt.get_height() // 2))
        draw_button(screen, L["choose"], "Выбрать .exe…", BTN, L["choose"].collidepoint(mouse_pos), f_chip, align="center")
        can_reset = bool(path)
        draw_button(screen, L["reset_path"], "Сбросить путь", BTN if can_reset else BTN_DISABLED,
                    can_reset and L["reset_path"].collidepoint(mouse_pos), f_chip, align="center", enabled=can_reset)
        cur = text_surf(f_tiny, 
            fit_text(f_tiny, "Сейчас: " + (st.get("engine_name") or "—"), 300), True, (128, 130, 152)
        )
        screen.blit(cur, (x, box.y + 141))

    # --- потоки CPU ---
    screen.blit(text_surf(f_txt, "Потоки CPU (Threads)", True, (220, 222, 236)), (x, box.y + 178))
    tval = text_surf(f_val, str(st.get("threads", 1)), True, VERITY_YELLOW)
    screen.blit(tval, (right - tval.get_width(), box.y + 174))
    _draw_slider(screen, L, "threads", int(st.get("threads", 1)), 1, ENGINE_THREADS_MAX,
                 mouse_pos, f_tiny, f_txt, (255, 221, 51))

    # --- память Hash ---
    screen.blit(text_surf(f_txt, "Память (Hash), МБ", True, (220, 222, 236)), (x, box.y + 252))
    hval = text_surf(f_val, f"{st.get('hash_mb', 16)} МБ", True, VERITY_YELLOW)
    screen.blit(hval, (right - hval.get_width(), box.y + 248))
    _draw_slider(screen, L, "hash", int(st.get("hash_mb", 16)), ENGINE_HASH_MIN, ENGINE_HASH_MAX,
                 mouse_pos, f_tiny, f_txt, (255, 221, 51))

    # --- пояснение ---
    notes = (
        "Меньше потоков и памяти — тише ноутбук и меньше расход батареи.",
        "Больше — сильнее и быстрее анализ. Настройки применяются к Stockfish",
        "и другим UCI-движкам, поддерживающим опции Threads и Hash.",
    )
    ny = box.y + 326
    for ln in notes:
        screen.blit(text_surf(f_tiny, ln, True, (140, 142, 164)), (x, ny))
        ny += 18

    # --- фон приложения ---
    screen.blit(text_surf(f_txt, "Фон приложения (фото)", True, (220, 222, 236)), (x, box.y + 388))
    bg_field = L["bg_field"]
    pygame.draw.rect(screen, (21, 21, 28), bg_field, border_radius=9)
    pygame.draw.rect(screen, (84, 88, 116), bg_field, 1, border_radius=9)
    bg_path = st.get("bg_path") or ""
    if bg_path:
        bgtxt = text_surf(f_tiny, fit_text(f_tiny, os.path.basename(bg_path), bg_field.width - 20), True, (232, 232, 242))
    else:
        bgtxt = text_surf(f_tiny, "Мой фон (по умолчанию)", True, (130, 132, 152))
    screen.blit(bgtxt, (bg_field.x + 10, bg_field.centery - bgtxt.get_height() // 2))
    draw_button(screen, L["bg_choose"], "Выбрать фото…", BTN, L["bg_choose"].collidepoint(mouse_pos), f_chip, align="center")
    can_bg_reset = bool(bg_path)
    draw_button(screen, L["bg_reset"], "Мой фон", BTN if can_bg_reset else BTN_DISABLED,
                can_bg_reset and L["bg_reset"].collidepoint(mouse_pos), f_chip, align="center", enabled=can_bg_reset)

    # --- Discord RPC ---
    if IS_ANDROID:
        # На Android Discord Rich Presence не поддерживается (pypresence работает только на ПК)
        screen.blit(text_surf(f_txt, "Discord Rich Presence", True, (220, 222, 236)), (x, box.y + 464))
        rpc_note = text_surf(f_tiny, "Недоступен на Android — Rich Presence работает только в Windows-версии", True, (128, 130, 152))
        screen.blit(rpc_note, (x, box.y + 492))
    else:
        screen.blit(text_surf(f_txt, "Discord Rich Presence", True, (220, 222, 236)), (x, box.y + 464))
        rpc_on = bool(st.get("discord_rpc", True))
        rpc_label = f"RPC: {'вкл' if rpc_on else 'выкл'}"
        rpc_btn = BTN_ON if rpc_on else BTN_OFF
        draw_button(screen, L["rpc_toggle"], rpc_label, rpc_btn, L["rpc_toggle"].collidepoint(mouse_pos), f_txt, align="center")
        rpc_id = L["rpc_id"]
        pygame.draw.rect(screen, (21, 21, 28), rpc_id, border_radius=9)
        pygame.draw.rect(screen, (84, 88, 116) if st.get("editing") == "rpc_app_id" else (62, 64, 84), rpc_id, 1, border_radius=9)
        shown_id = str(st.get("discord_app_id") or DISCORD_APP_ID_DEFAULT)
        idtxt = text_surf(f_tiny, fit_text(f_tiny, "App ID: " + shown_id, rpc_id.width - 20), True, (198, 200, 220))
        screen.blit(idtxt, (rpc_id.x + 10, rpc_id.centery - idtxt.get_height() // 2))
        rpc_status = st.get("rpc_status") or "—"
        screen.blit(text_surf(f_tiny, fit_text(f_tiny, "Статус: " + rpc_status, box.width - 56), True, (140, 142, 164)), (x, box.y + 532))

    # --- статус / ошибка ---
    err = st.get("error")
    info = st.get("info")
    if err:
        screen.blit(text_surf(f_tiny, fit_text(f_tiny, err, box.width - 56), True, (255, 130, 116)), (x, box.y + 552))
    elif info:
        screen.blit(text_surf(f_tiny, fit_text(f_tiny, info, box.width - 56), True, (130, 220, 140)), (x, box.y + 552))
    else:
        screen.blit(text_surf(f_tiny, "Изменения вступят в силу после «Применить»", True, (120, 122, 142)), (x, box.y + 552))

    draw_button(screen, L["apply"], "Применить", (58, 128, 86), L["apply"].collidepoint(mouse_pos), f_txt, align="center")
    draw_button(screen, L["close"], "Закрыть", BTN, L["close"].collidepoint(mouse_pos), f_txt, align="center")


# ======================================================================
#  Центр обновлений (F3 / бейдж в шапке / кнопка на Android):
#  проверка GitHub Releases, загрузка и установка обновления
# ======================================================================

def update_overlay_layout():
    """Раскладка окна «Обновления ChessAn» (всё внутри 1126×768)."""
    box = pygame.Rect((WIDTH - 720) // 2, (HEIGHT - 520) // 2, 720, 520)
    x = box.x + 28
    right = box.right - 28
    L = {"box": box, "x": x, "right": right}
    L["status"] = pygame.Rect(x, box.y + 92, right - x, 92)
    L["progress"] = pygame.Rect(x, box.y + 196, right - x, 10)
    L["notes"] = pygame.Rect(x, box.y + 228, right - x, 198)
    y = box.bottom - 64
    L["action"] = pygame.Rect(x, y, 232, 42)
    L["release"] = pygame.Rect(x + 244, y, 136, 42)
    L["check"] = pygame.Rect(x + 392, y, 168, 42)
    L["close"] = pygame.Rect(right - 88, y, 88, 42)
    return L


def update_banner_layout():
    """Раскладка плавающего баннера обновления над верхней частью доски."""
    w, h = 604, 50
    rect = pygame.Rect(BOARD_X + (BOARD - w) // 2, MARGIN + 10, w, h)
    action = pygame.Rect(rect.right - 12 - 184, rect.y + 8, 184, 34)
    close = pygame.Rect(action.x - 8 - 26, rect.y + 12, 26, 26)
    return {"rect": rect, "action": action, "close": close}


def _update_accent_color(st):
    mode = update_badge_highlight(st)
    if mode == "available":
        return (255, 221, 51)
    if mode == "ready":
        return (130, 220, 140)
    if mode == "busy":
        return (130, 200, 255)
    return (150, 152, 172)


def update_check_enabled(st):
    """Можно ли запускать проверку обновлений (не во время загрузки/установки)."""
    status = (st or {}).get("status") or "idle"
    return status not in ("checking", "downloading", "installing")


def draw_update_overlay(screen, st, mouse_pos, now):
    """Окно центра обновлений: статус, прогресс, описание релиза и кнопки действий."""
    st = st or {}
    screen.blit(_dim_surface(182), (0, 0))
    L = update_overlay_layout()
    box = L["box"]
    pygame.draw.rect(screen, (30, 30, 38), box, border_radius=16)
    pygame.draw.rect(screen, (72, 74, 98), box, 1, border_radius=16)

    f_title = font_value or _effect_font(18)
    f_txt = font_small or _effect_font(16)
    f_tiny = font_tiny or _effect_font(13)
    f_chip = font_chip or f_tiny
    f_btn = font_btn if font_btn is not None else f_txt
    x, right = L["x"], L["right"]
    repo = st.get("repo") or update_repo_slug()

    screen.blit(text_surf(f_title, "Обновления ChessAn", True, (245, 245, 250)), (x, box.y + 16))
    sub = text_surf(f_tiny, f"Версия {APP_VERSION} · {repo}", True, (128, 130, 152))
    screen.blit(sub, (right - sub.get_width(), box.y + 22))
    pygame.draw.line(screen, (54, 56, 74), (x, box.y + 54), (right, box.y + 54), 1)

    # --- карточка статуса ---
    status_rect = L["status"]
    pygame.draw.rect(screen, (37, 38, 51), status_rect, border_radius=12)
    pygame.draw.rect(screen, (60, 62, 82), status_rect, 1, border_radius=12)
    headline, detail, color = update_status_summary(st, IS_ANDROID)
    dot_c = (status_rect.x + 24, status_rect.y + 29)
    if (st.get("status") or "") in ("checking", "downloading"):
        pulse = 0.75 + 0.25 * math.sin((now or 0.0) * 5.0)
        dot_col = tuple(int(c * pulse) for c in color)
    else:
        dot_col = color
    pygame.draw.circle(screen, dot_col, dot_c, 6)
    screen.blit(text_surf(f_title, fit_text(f_title, headline, status_rect.width - 62), True, color),
                (status_rect.x + 42, status_rect.y + 13))
    lines = wrap_text(f_txt, detail, status_rect.width - 64, max_lines=2)
    ty = status_rect.y + 43
    for ln in lines:
        screen.blit(text_surf(f_txt, ln, True, (212, 214, 230)), (status_rect.x + 42, ty))
        ty += f_txt.get_height() + 2

    # --- полоса прогресса загрузки/установки ---
    status = st.get("status") or "idle"
    if status in ("downloading", "downloaded", "need_permission", "awaiting_install") or int(st.get("bytes") or 0) > 0:
        bar = L["progress"]
        pygame.draw.rect(screen, (52, 54, 70), bar, border_radius=5)
        pct = _update_progress_pct(st)
        if status in ("downloaded", "need_permission", "awaiting_install"):
            pct = 100
        fill_w = int(bar.width * pct / 100.0)
        if fill_w > 0:
            fill_col = (130, 220, 140) if pct >= 100 else (58, 128, 214)
            pygame.draw.rect(screen, fill_col, pygame.Rect(bar.x, bar.y, max(4, fill_w), bar.height), border_radius=5)

    # --- описание релиза ---
    notes = L["notes"]
    pygame.draw.rect(screen, (23, 23, 31), notes, border_radius=12)
    pygame.draw.rect(screen, (50, 52, 70), notes, 1, border_radius=12)
    ver = st.get("latest") or ""
    notes_title = f"Что нового в ChessAn {ver}" if ver else "Описание релиза"
    screen.blit(text_surf(f_chip, notes_title, True, (255, 221, 51)), (notes.x + 16, notes.y + 12))
    body = (st.get("body") or "").strip()
    line_h = f_tiny.get_height() + 3
    ty = notes.y + 36
    if body:
        # Сохраняем разбивку на строки/пункты списка из описания релиза (Markdown → текст)
        shown_lines = []
        for raw_line in body.splitlines():
            txt_line = clean_release_note_line(raw_line)
            if not txt_line:
                continue
            left_lines = max(1, 7 - len(shown_lines))
            shown_lines.extend(wrap_text(f_tiny, txt_line, notes.width - 32, max_lines=left_lines))
            if len(shown_lines) >= 7:
                break
        for ln in shown_lines[:7]:
            screen.blit(text_surf(f_tiny, ln, True, (220, 222, 236)), (notes.x + 16, ty))
            ty += line_h
    elif status == "latest":
        screen.blit(text_surf(f_tiny, "Обновлений нет — можно спокойно играть в шахматы.", True, (160, 164, 186)),
                    (notes.x + 16, ty))
    elif status == "error":
        screen.blit(text_surf(f_tiny, "Проверь подключение к интернету и попробуй ещё раз.", True, (160, 164, 186)),
                    (notes.x + 16, ty))
    else:
        screen.blit(text_surf(f_tiny, "Автор релиза не добавил описание изменений.", True, (150, 152, 172)),
                    (notes.x + 16, ty))

    # --- кнопки ---
    action_label = update_action_label(st, IS_ANDROID)
    if action_label:
        rect = L["action"]
        enabled = update_action_enabled(st)
        base = (58, 128, 86)
        if status == "error":
            base = (58, 108, 214)
        elif status == "available" and st.get("error"):
            base = (156, 92, 40)
        draw_button(screen, rect, fit_text(f_btn, action_label, rect.width - 16), base,
                    enabled and rect.collidepoint(mouse_pos), f_btn, align="center", enabled=enabled)
    if st.get("html_url"):
        rect = L["release"]
        draw_button(screen, rect, "Релиз на GitHub", BTN, rect.collidepoint(mouse_pos), f_chip, align="center")
    rect = L["check"]
    can_check = update_check_enabled(st)
    draw_button(screen, rect, "Проверить обновления", BTN if can_check else BTN_DISABLED,
                can_check and rect.collidepoint(mouse_pos), f_chip, align="center", enabled=can_check)
    rect = L["close"]
    draw_button(screen, rect, "Закрыть", BTN, rect.collidepoint(mouse_pos), f_btn, align="center")


def draw_update_banner(screen, st, mouse_pos):
    """Плавающий баннер-уведомление о доступном обновлении (с кнопкой и крестиком)."""
    if not update_banner_visible(st):
        return
    L = update_banner_layout()
    rect = L["rect"]
    accent = _update_accent_color(st)
    shadow = rect.move(0, 3)
    pygame.draw.rect(screen, (10, 10, 15), shadow, border_radius=13)
    pygame.draw.rect(screen, (33, 35, 48), rect, border_radius=13)
    pygame.draw.rect(screen, accent, rect, 1, border_radius=13)
    f_txt = font_small or font_chip or font_tiny
    f_chip = font_chip or f_txt
    if f_txt is None:
        return
    txt = fit_text(f_txt, update_banner_text(st, IS_ANDROID), L["close"].x - 10 - (rect.x + 30))
    ts = text_surf(f_txt, txt, True, (245, 245, 250))
    screen.blit(ts, (rect.x + 30, rect.centery - ts.get_height() // 2 - 1))
    pygame.draw.circle(screen, accent, (rect.x + 17, rect.centery), 5)
    action_label = update_action_label(st, IS_ANDROID)
    if action_label and f_chip is not None:
        arect = L["action"]
        enabled = update_action_enabled(st)
        mode = update_badge_highlight(st)
        if mode == "ready":
            base = (58, 128, 86)
        elif mode == "busy":
            base = (58, 108, 214)
        else:
            base = (168, 122, 22)
        draw_button(screen, arect, fit_text(f_chip, action_label, arect.width - 12), base,
                    enabled and arect.collidepoint(mouse_pos), f_chip, align="center", enabled=enabled)
    crect = L["close"]
    chov = crect.collidepoint(mouse_pos)
    pygame.draw.rect(screen, (56, 58, 76) if chov else (42, 44, 60), crect, border_radius=8)
    if f_chip is not None:
        xs = text_surf(f_chip, "×", True, (236, 236, 244) if chov else (170, 172, 192))
        screen.blit(xs, xs.get_rect(center=crect.center))
    if (st.get("status") or "") == "downloading":
        pct = _update_progress_pct(st)
        bar = pygame.Rect(rect.x + 8, rect.bottom - 5, max(0, int((rect.width - 16) * pct / 100.0)), 3)
        if bar.width > 0:
            pygame.draw.rect(screen, (58, 128, 214), bar, border_radius=2)


# ======================================================================
#  Боты-соперники (N): выбор соперника с аватаром, Эло и стилем игры
# ======================================================================

def draw_bots_overlay(screen, state, mouse_pos, now=0.0):
    """Оверлей выбора бота-соперника: сетка 3×3 карточек с аватарами.

    Клик по карточке — назначить бота и начать новую партию, N / Esc / клик
    вне окна — закрыть. Без движка карточки неактивны (приглушены).
    """
    screen.blit(_dim_surface(182), (0, 0))
    L = bots_layout()
    box = L["box"]
    pygame.draw.rect(screen, (30, 30, 38), box, border_radius=16)
    pygame.draw.rect(screen, (72, 74, 98), box, 1, border_radius=16)

    f_title = font_value or _effect_font(18)
    f_txt = font_small or _effect_font(16)
    f_tiny = font_tiny or _effect_font(13)
    f_chip = font_chip or f_tiny
    f_lab = font_labels or f_txt
    f_head = font_head or f_tiny

    engine_ok = state.get("engine") is not None
    active_id = (state.get("bot") or BOT_DEFAULT).get("id")

    # Шапка: заголовок, подсказка, крестик закрытия
    x = box.x + 26
    title = text_surf(f_title, "Боты-соперники", True, (245, 245, 250))
    screen.blit(title, (x, box.y + 17))
    close = L["close"]
    sub = text_surf(f_tiny, "N / Esc — закрыть", True, (128, 130, 152))
    sub_x = close.x - 14 - sub.get_width()
    screen.blit(sub, (sub_x, box.y + 23))
    hint_x = x + title.get_width() + 16
    hint_w = sub_x - 12 - hint_x
    if hint_w >= 80:
        hint = text_surf(f_tiny, fit_text(f_tiny, "выбери соперника — начнётся новая партия", hint_w), True, (128, 130, 152))
        screen.blit(hint, (hint_x, box.y + 23))
    close_hov = close.collidepoint(mouse_pos)
    pygame.draw.rect(screen, (54, 56, 74) if close_hov else (40, 42, 56), close, border_radius=8)
    ccol = (245, 245, 250) if close_hov else (150, 152, 172)
    cx0, cy0 = close.center
    pygame.draw.line(screen, ccol, (cx0 - 6, cy0 - 6), (cx0 + 6, cy0 + 6), 2)
    pygame.draw.line(screen, ccol, (cx0 - 6, cy0 + 6), (cx0 + 6, cy0 - 6), 2)
    pygame.draw.line(screen, (54, 56, 74), (x, box.y + 56), (box.right - 26, box.y + 56), 1)

    for rect, bot in L["cards"]:
        selected = bool(engine_ok and bot.get("id") == active_id)
        hov = bool(engine_ok and rect.collidepoint(mouse_pos))
        if not engine_ok:
            fill, border = (26, 26, 33), (48, 50, 64)
        elif selected:
            fill, border = ((50, 53, 74) if not hov else (56, 60, 84)), (255, 221, 51)
        elif hov:
            fill, border = (44, 46, 66), (112, 118, 158)
        else:
            fill, border = (35, 36, 50), (58, 60, 80)
        pygame.draw.rect(screen, fill, rect, border_radius=12)
        pygame.draw.rect(screen, border, rect, 2 if selected else 1, border_radius=12)

        # Аватар
        av_size = 68
        ax, ay = rect.x + 14, rect.y + 16
        av = bot_avatar_surface(bot, av_size)
        if av is not None:
            screen.blit(av, (ax, ay))
        else:
            pygame.draw.rect(screen, (70, 74, 100), (ax, ay, av_size, av_size), border_radius=15)
        if not engine_ok:
            shade = pygame.Surface((av_size, av_size), pygame.SRCALPHA)
            pygame.draw.rect(shade, (20, 20, 28, 150), shade.get_rect(), border_radius=15)
            screen.blit(shade, (ax, ay))

        tx = ax + av_size + 10
        max_w = rect.right - tx - 10
        name_col = (245, 245, 250) if engine_ok else (130, 132, 150)
        nm = text_surf(f_lab, fit_text(f_lab, bot.get("name") or "Бот", max_w), True, name_col)
        screen.blit(nm, (tx, rect.y + 14))

        # Эло + индикатор силы (5 делений)
        elo_col = (255, 221, 51) if engine_ok else (126, 120, 84)
        elo = text_surf(f_chip, f"Эло {bot.get('elo', 0)}", True, elo_col)
        screen.blit(elo, (tx, rect.y + 39))
        pips_x = tx + elo.get_width() + 8
        pips_y = rect.y + 39 + elo.get_height() // 2 - 2
        if pips_x + 5 * 10 - 3 <= rect.right - 8:
            skill = max(0, min(20, int(bot.get("skill", 0))))
            filled = min(5, 1 + skill // 4)
            for i in range(5):
                if i < filled:
                    pc = (255, 221, 51) if engine_ok else (112, 106, 74)
                else:
                    pc = (66, 68, 88) if engine_ok else (44, 46, 60)
                pygame.draw.rect(screen, pc, (pips_x + i * 10, pips_y, 7, 5), border_radius=2)

        style_col = (156, 160, 186) if engine_ok else (102, 104, 124)
        style = text_surf(f_tiny, fit_text(f_tiny, bot.get("style") or "", max_w), True, style_col)
        screen.blit(style, (tx, rect.y + 61))

        pygame.draw.line(screen, (54, 56, 76), (rect.x + 14, rect.y + 90), (rect.right - 14, rect.y + 90), 1)

        desc_col = (176, 180, 204) if engine_ok else (108, 110, 130)
        ty = rect.y + 98
        for ln in wrap_text(f_tiny, bot.get("desc") or "", rect.width - 28, max_lines=2):
            ds = text_surf(f_tiny, ln, True, desc_col)
            screen.blit(ds, (rect.x + 14, ty))
            ty += f_tiny.get_height() - 1

        if selected:
            # Жёлтая галочка выбранного соперника в правом верхнем углу карточки
            ccx, ccy = rect.right - 20, rect.y + 20
            pygame.draw.circle(screen, (255, 221, 51), (ccx, ccy), 10)
            pygame.draw.lines(
                screen, (28, 28, 34), False,
                [(ccx - 5, ccy), (ccx - 1, ccy + 4), (ccx + 5, ccy - 4)], 2,
            )

    # Нижняя строка-подсказка
    if engine_ok:
        foot_txt, foot_col = "Боты с chess.com · клик по карточке — выбрать и начать новую партию", (140, 142, 164)
    else:
        foot_txt, foot_col = "Движок не найден — выбери UCI-движок в настройках (O)", (255, 150, 110)
    foot = text_surf(f_tiny, fit_text(f_tiny, foot_txt, box.width - 52), True, foot_col)
    screen.blit(foot, foot.get_rect(midbottom=(box.centerx, box.bottom - 14)))


# ======================================================================
#  Угадай Эло (G): случайная партия с chess.com, ник и аватарка видны,
#  рейтинг скрыт до ответа; точность считается в процентах
# ======================================================================

CHESSCOM_API = "https://api.chess.com/pub"
CHESSCOM_UA = "ChessAn/1.0 (desktop chess app; Guess-the-Elo mode)"
GUESS_AUTOPLAY_STEP = 0.45      # пауза между ходами в автопрокрутке, сек
GUESS_AUTOPLAY_END_PAUSE = 1.5  # пауза в конце партии перед повтором, сек
GUESS_PLAYERS = (
    "hikaru", "gothamchess", "annacramling", "erik", "chessbrah",
    "magnuscarlsen", "rookie", "thechessnerd", "gmcanty",
)
TIME_CLASS_NAMES = {"bullet": "пуля", "blitz": "блиц", "rapid": "рапид", "daily": "дейли"}
CHESSCOM_RESULTS = {
    "win": "победа", "lose": "поражение", "draw": "ничья", "agreed": "ничья",
    "repetition": "ничья", "stalemate": "ничья", "insufficient": "ничья",
    "50move": "ничья", "timevsinsufficient": "ничья", "checkmated": "поражение",
    "timeout": "поражение", "resigned": "поражение", "abandoned": "поражение",
}


def elo_closeness_percent(guess, actual):
    """Насколько ответ близок к правильному Эло, в процентах (0..100).

    Точное попадание — 100%; ошибка 100 Elo — ~78%; 400 Elo — ~37%.
    """
    try:
        err = abs(float(guess) - float(actual))
    except (TypeError, ValueError):
        return 0
    return int(round(100.0 * math.exp(-err / 400.0)))


def guess_verdict(percent):
    """Словесная оценка точности ответа."""
    if percent >= 95:
        return "Невероятно точно!"
    if percent >= 85:
        return "Очень близко!"
    if percent >= 70:
        return "Хорошая интуиция"
    if percent >= 50:
        return "Неплохо"
    if percent >= 25:
        return "Есть куда расти"
    return "Мимо — попробуй ещё"


def guess_percent_color(percent):
    if percent >= 90:
        return (120, 226, 140)
    if percent >= 75:
        return (176, 226, 120)
    if percent >= 55:
        return (255, 221, 51)
    if percent >= 30:
        return (255, 170, 90)
    return (255, 110, 100)


def _http_get(url, timeout=12.0):
    req = urllib.request.Request(url, headers={
        "User-Agent": CHESSCOM_UA, "Accept": "application/json, */*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _http_get_json(url, timeout=12.0):
    return json.loads(_http_get(url, timeout).decode("utf-8"))


def parse_chesscom_game(game, target_side, profile=None, avatar_bytes=None):
    """Данные партии chess.com -> словарь для режима «Угадай Эло»."""
    profile = profile or {}
    if target_side not in ("white", "black"):
        raise ValueError("Неизвестная сторона")
    info = game.get(target_side) or {}
    other = game.get("black" if target_side == "white" else "white") or {}
    rating = info.get("rating")
    if rating is None:
        raise ValueError("В партии нет рейтинга игрока")
    username = info.get("username") or profile.get("username") or "?"
    return {
        "user": username,
        "name": profile.get("name") or username,
        "title": profile.get("title") or "",
        "avatar_url": profile.get("avatar") or "",
        "avatar_bytes": avatar_bytes,
        "target_side": target_side,
        "rating": int(rating),
        "opponent": other.get("username") or "?",
        "opponent_rating": other.get("rating"),
        "result": info.get("result") or "",
        "result_label": CHESSCOM_RESULTS.get(info.get("result") or "", ""),
        "time_class": game.get("time_class") or "",
        "time_label": TIME_CLASS_NAMES.get(game.get("time_class") or "", game.get("time_class") or ""),
        "time_control": game.get("time_control") or "",
        "url": game.get("url") or "",
        "end_time": game.get("end_time"),
        "pgn": game.get("pgn") or "",
    }


def fetch_random_chesscom_game(rng=None, timeout=12.0, players=None, attempts=8):
    """Берёт случайную рейтинговую партию случайного игрока с chess.com.

    Возвращает данные вместе с аватаркой (байты PNG) и скрытым рейтингом.
    """
    rng = rng or random.Random()
    players = tuple(players or GUESS_PLAYERS)
    last_error = "Не удалось найти подходящую партию"
    for _ in range(max(1, attempts)):
        user = rng.choice(players)
        try:
            profile = _http_get_json(f"{CHESSCOM_API}/player/{user}", timeout)
            archives = _http_get_json(f"{CHESSCOM_API}/player/{user}/games/archives", timeout)
            archives = archives.get("archives") or []
            if not archives:
                continue
            month_url = rng.choice(archives[-12:])
            month = _http_get_json(month_url, timeout)
            games = month.get("games") or []
            cands = [
                g for g in games
                if g.get("rated") and g.get("rules") == "chess" and g.get("pgn")
                and (g.get("white") or {}).get("rating") and (g.get("black") or {}).get("rating")
                and len(g.get("pgn") or "") > 100
            ]
            if not cands:
                continue
            game = rng.choice(cands)
            target_side = rng.choice(("white", "black"))
            avatar_bytes = None
            avatar_url = profile.get("avatar")
            if avatar_url:
                try:
                    avatar_bytes = _http_get(avatar_url, timeout)
                except Exception:
                    avatar_bytes = None
            data = parse_chesscom_game(game, target_side, profile, avatar_bytes)
            data["username_key"] = user
            return data
        except Exception as exc:  # сеть/API — пробуем следующего игрока
            last_error = str(exc) or exc.__class__.__name__
            continue
    raise RuntimeError(last_error)


def avatar_surface(avatar_bytes, size=128):
    """Байты картинки-аватарки -> поверхность со скруглёнными углами."""
    if not avatar_bytes:
        return None
    try:
        raw = pygame.image.load(io.BytesIO(avatar_bytes))
        img = pygame.transform.smoothscale(raw.convert_alpha(), (size, size))
        mask = pygame.Surface((size, size), pygame.SRCALPHA)
        pygame.draw.rect(mask, (255, 255, 255, 255), (0, 0, size, size), border_radius=18)
        img.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
        return img
    except Exception:
        return None


def new_guess_state():
    """Начальное состояние режима «Угадай Эло» (партия ещё грузится)."""
    return {
        "status": "loading", "error": "", "note": "", "token": 0,
        "user": "", "name": "", "title": "", "rating": None,
        "target_side": "white", "opponent": "", "result_label": "",
        "time_label": "", "moves": [], "boards": [], "ply": 0,
        "autoplay": False, "last_step": 0.0, "answer": "", "result": None,
        "avatar": None, "data": None,
        "sans": [], "stack_board": None, "start_fen": None,
        "eval_history": [], "move_quality": [], "eval_meta": {},
        "eval_wait": None, "eval_broken": False, "eval_enabled": False,
    }


def apply_guess_data(guess, data):
    """Загружает полученную партию в состояние режима (разбор PGN и аватарка)."""
    pgn = data.get("pgn") or ""
    game = chess.pgn.read_game(io.StringIO(pgn))
    if game is None:
        raise ValueError("Не удалось разобрать PGN партии")
    start = game.board()
    probe = start.copy()
    moves = []
    boards = [start.copy(stack=False)]
    for mv in game.mainline_moves():
        if mv not in probe.legal_moves:
            break
        moves.append(mv)
        probe.push(mv)
        boards.append(probe.copy(stack=False))
    if len(moves) < 6:
        raise ValueError("Слишком короткая партия — попробуй ещё раз")
    avatar = avatar_surface(data.get("avatar_bytes"), 128)
    sans = [boards[i].san(mv) for i, mv in enumerate(moves)]
    qualities = [None] * len(moves)
    for i, mv in enumerate(moves):
        if is_book_move(moves[:i], mv):
            qualities[i] = "book"
    start_fen = start.fen() if start.fen() != chess.STARTING_FEN else None
    guess.update({
        "status": "ready",
        "error": "",
        "note": "",
        "data": data,
        "user": data.get("user") or "?",
        "name": data.get("name") or data.get("user") or "?",
        "title": data.get("title") or "",
        "rating": int(data["rating"]),
        "target_side": data.get("target_side", "white"),
        "opponent": data.get("opponent") or "?",
        "result_label": data.get("result_label") or "",
        "time_label": data.get("time_label") or "",
        "moves": moves,
        "boards": boards,
        "sans": sans,
        "stack_board": probe,
        "start_fen": start_fen,
        "eval_history": [None] * len(boards),
        "move_quality": qualities,
        "eval_meta": {},
        "eval_wait": None,
        "eval_broken": False,
        "eval_enabled": False,
        "ply": 0,
        "autoplay": True,
        "last_step": time.time(),
        "answer": "",
        "result": None,
        "avatar": avatar,
    })
    return guess


def classify_guess_ply(guess, ply):
    """Оценивает качество хода ply (1..N) в партии «Угадай Эло» по готовым оценкам."""
    moves = guess.get("moves") or []
    qualities = guess.get("move_quality")
    ev = guess.get("eval_history") or []
    if not isinstance(qualities, list) or not (1 <= ply <= len(moves)) or ply > len(qualities):
        return
    if ply - 1 >= len(ev) or ply >= len(ev):
        return
    prev_cp, cur_cp = ev[ply - 1], ev[ply]
    meta = (guess.get("eval_meta") or {}).get(ply - 1)
    if prev_cp is None or cur_cp is None or meta is None:
        return
    move = moves[ply - 1]
    stack_board = guess.get("stack_board")
    sacrifice = bool(
        stack_board is not None
        and is_sacrifice_move(stack_board, ply, guess.get("start_fen"))
    )
    q = classify_move_full(
        prev_cp, cur_cp, ply % 2 == 1,
        is_book=is_book_move(moves[:ply - 1], move),
        is_best=(meta.get("best") == move.uci()),
        gap=meta.get("gap"),
        sacrifice=sacrifice,
    )
    if q is not None:
        qualities[ply - 1] = q


def guess_check_answer(guess):
    """Проверяет введённый Эло; возвращает результат или None (с подсказкой в note)."""
    if guess.get("status") != "ready":
        return None
    raw = (guess.get("answer") or "").strip()
    if not raw.isdigit():
        guess["note"] = "Введи число — рейтинг Эло"
        return None
    value = int(raw)
    if not (100 <= value <= 4000):
        guess["note"] = "Эло обычно от 100 до 4000"
        return None
    actual = int(guess["rating"])
    percent = elo_closeness_percent(value, actual)
    guess["result"] = {
        "guess": value, "actual": actual, "percent": percent, "verdict": guess_verdict(percent),
    }
    guess["status"] = "answered"
    guess["note"] = ""
    return guess["result"]


# --- Экранная цифровая клавиатура «Угадай Эло» (только Android) ---
GUESS_KEYPAD_KEYS = ("1", "2", "3", "4", "5", "6", "7", "8", "9", "back", "0", "ok")


def guess_keypad_layout():
    """Раскладка цифровой клавиатуры ответа в свободной правой зоне экрана Android."""
    zone_x = WIDTH
    zone_w = max(1, VIEW_W - WIDTH)
    pad = 12
    gap = 10 if zone_w >= 360 else 6
    key_w = max(38, min(124, (zone_w - 2 * pad - 2 * gap) // 3))
    key_h = max(40, min(88, int(key_w * 0.78)))
    grid_w = 3 * key_w + 2 * gap
    grid_h = 4 * key_h + 3 * gap
    title_h = 44
    total_h = 2 * pad + title_h + grid_h
    card = pygame.Rect(zone_x + (zone_w - (grid_w + 2 * pad)) // 2, max(12, (VIEW_H - total_h) // 2 - 20),
                       grid_w + 2 * pad, total_h)
    L = {"card": card, "title": pygame.Rect(card.x + pad, card.y + pad, grid_w, title_h)}
    top = L["title"].bottom
    for i, key in enumerate(GUESS_KEYPAD_KEYS):
        r, c = divmod(i, 3)
        L[key] = pygame.Rect(card.x + pad + c * (key_w + gap), top + r * (key_h + gap), key_w, key_h)
    return L


def draw_guess_keypad(screen, guess, mouse_pos):
    """Цифровая клавиатура 1–9, 0, ⌫, ОК для ответа «Угадай Эло» на Android."""
    L = guess_keypad_layout()
    draw_panel_card(screen, L["card"], radius=18)
    key_w = L["1"].width
    if IS_ANDROID:
        f_title = android_font(16, bold=True)
        if key_w >= 100:
            f_key = android_font(36, bold=True)
        elif key_w >= 64:
            f_key = android_font(30, bold=True)
        elif key_w >= 52:
            f_key = android_font(26, bold=True)
        else:
            f_key = android_font(21, bold=True)
    else:
        f_title = font_labels or font_small or font_tiny
        f_key = font_mid or font_value or font_small or font_tiny
    if f_title is not None:
        t = text_surf(f_title, fit_text(f_title, "Введи рейтинг Эло", L["title"].width), True, (200, 202, 220))
        screen.blit(t, t.get_rect(center=L["title"].center))
    ans = guess.get("answer") or ""
    for key in GUESS_KEYPAD_KEYS:
        rect = L[key]
        hover = bool(mouse_pos is not None and rect.collidepoint(mouse_pos))
        if key == "ok":
            can_ok = bool(ans.strip())
            label = "ОК" if key_w >= 64 else "OK"
            draw_button(screen, rect, label, (58, 128, 86) if can_ok else BTN_DISABLED,
                        can_ok and hover, f_key, align="center", enabled=can_ok)
        elif key == "back":
            draw_button(screen, rect, "⌫", (72, 74, 96), hover, f_key, align="center")
        else:
            draw_button(screen, rect, key, (52, 54, 72), hover, f_key, align="center")


def guess_layout():
    """Раскладка экрана «Угадай Эло»."""
    pad = PANEL_X + 16
    cw = PANEL_W - 32
    return {
        "card": pygame.Rect(PANEL_X - 6, 4, PANEL_W + 12, HEIGHT - 8),
        "avatar": pygame.Rect(pad + cw // 2 - 64, 66, 128, 128),
        "field": pygame.Rect(pad, 322, cw, 46),
        "check": pygame.Rect(pad, 378, cw, 40),
        "result": pygame.Rect(pad - 4, 430, cw + 8, 148),
        "next": pygame.Rect(pad, 592, cw, 36),
        "exit": pygame.Rect(pad, 636, cw, 32),
        "prev": pygame.Rect(BOARD_X, 716, 64, 32),
        "play": pygame.Rect(BOARD_X + 70, 716, 120, 32),
        "next_move": pygame.Rect(BOARD_X + 196, 716, 64, 32),
        "first": pygame.Rect(BOARD_X + 266, 716, 96, 32),
        "last": pygame.Rect(BOARD_X + 368, 716, 96, 32),
        "top_info": pygame.Rect(BOARD_X, 12, BOARD, 34),
    }


def draw_guess_screen(screen, guess, now, mouse_pos):
    """Экран «Угадай Эло»: партия на доске + панель с ником, аватаркой и ответом."""
    draw_app_background(screen)
    draw_snow(screen, now)
    draw_board_base(screen)
    L = guess_layout()
    status = guess.get("status", "loading")
    f_val = font_value or _effect_font(18)
    f_mid = font_mid or _effect_font(22)
    f_txt = font_small or _effect_font(16)
    f_tiny = font_tiny or _effect_font(13)
    f_head = font_head or _effect_font(11)
    f_chip = font_chip or f_tiny
    f_lab = font_labels or f_txt
    x = PANEL_X + 16
    cw = PANEL_W - 32
    right = x + cw

    # --- доска с текущей позицией партии и её оценкой ---
    boards = guess.get("boards") or []
    ply = 0
    shown_eval = None
    last_move = None
    shown_quality = None
    if boards:
        ply = max(0, min(int(guess.get("ply", 0)), len(boards) - 1))
        ev = guess.get("eval_history") or []
        if 0 <= ply < len(ev):
            shown_eval = ev[ply]
        if ply > 0:
            last_move = guess["moves"][ply - 1]
            quals = guess.get("move_quality") or []
            if ply - 1 < len(quals):
                shown_quality = quals[ply - 1]
    draw_eval_bar(screen, shown_eval)
    if boards:
        if last_move is not None:
            for sq in (last_move.from_square, last_move.to_square):
                pygame.draw.rect(screen, LAST, square_rect(sq))
        draw_pieces(screen, boards[ply])
    draw_coords(screen)
    draw_move_badge(screen, last_move, shown_quality)
    if not boards:
        dots = "." * (1 + int(now * 2) % 3)
        if status == "error":
            msg, col = "Не удалось загрузить партию", (255, 130, 116)
        else:
            msg, col = "Загружаю партию с chess.com" + dots, (200, 202, 220)
        surf = text_surf(f_mid, msg, True, col)
        screen.blit(surf, surf.get_rect(center=(BOARD_X + BOARD // 2, MARGIN + BOARD // 2)))

    # --- верхняя плашка над доской ---
    top = L["top_info"]
    pygame.draw.rect(screen, CARD, top, border_radius=10)
    pygame.draw.rect(screen, (50, 50, 64), top, 1, border_radius=10)
    if boards:
        parts = ["Партия с chess.com"]
        if guess.get("time_label"):
            parts.append(guess["time_label"])
        if guess.get("result_label"):
            parts.append(guess["result_label"])
        top_txt = " · ".join(parts)
    else:
        top_txt = "Угадай Эло — партия с chess.com"
    move_txt, move_col = "", (176, 180, 204)
    if boards and ply > 0:
        sans = guess.get("sans") or []
        if ply - 1 < len(sans):
            san = sans[ply - 1]
        else:
            san = boards[ply - 1].san(guess["moves"][ply - 1])
        move_no = (ply + 1) // 2
        prefix = f"{move_no}. " if ply % 2 == 1 else f"{move_no}… "
        move_txt = prefix + display_san(san)
        q_info = QUALITY_INFO.get(shown_quality)
        if q_info is not None:
            move_txt += " · " + q_info["label"]
            move_col = q_info["color"]
        elif guess.get("eval_enabled"):
            move_txt += " · анализ…"
            move_col = (130, 200, 255)
        else:
            move_txt += " · без оценки"
            move_col = (128, 130, 152)
    right_surf = text_surf(f_tiny, move_txt, True, move_col) if move_txt else None
    avail_w = top.width - 24 - (right_surf.get_width() + 14 if right_surf is not None else 0)
    ts = text_surf(f_tiny, fit_text(f_tiny, top_txt, max(40, avail_w)), True, (176, 180, 204))
    if ts is not None:
        screen.blit(ts, (top.x + 12, top.centery - ts.get_height() // 2))
    if right_surf is not None:
        screen.blit(right_surf, (top.right - 12 - right_surf.get_width(), top.centery - right_surf.get_height() // 2))

    # --- кнопки перелистывания партии под доской ---
    can_nav = bool(boards)
    total_plies = max(0, len(boards) - 1)
    auto_on = bool(guess.get("autoplay"))
    for key, label in (("prev", "←"), ("play", "Пауза" if auto_on else "Авто"),
                       ("next_move", "→"), ("first", "В начало"), ("last", "В конец")):
        rect = L[key]
        draw_button(screen, rect, label, BTN if can_nav else BTN_DISABLED,
                    can_nav and rect.collidepoint(mouse_pos), f_chip, align="center", enabled=can_nav)
    if can_nav:
        counter = text_surf(f_tiny, f"Ход {ply} / {total_plies}", True, (170, 172, 192))
        screen.blit(counter, (BOARD_X + BOARD - counter.get_width(), 732 - counter.get_height() // 2))

    # --- панель ---
    draw_panel_card(screen, L["card"])
    screen.blit(_render_tracked(f_head, "УГАДАЙ ЭЛО", VERITY_YELLOW, 1.4), (x, 22))
    answered = status == "answered"
    sub_txt = "рейтинг открыт" if answered else "ник и рейтинг скрыты"
    sub = text_surf(f_tiny, sub_txt, True, (128, 130, 152))
    screen.blit(sub, (right - sub.get_width(), 22))

    # Аватарка и ник игрока скрыты до ответа и открываются только после проверки
    ar = L["avatar"]
    avatar = guess.get("avatar")
    if answered and avatar is not None:
        screen.blit(avatar, ar.topleft)
    else:
        pygame.draw.rect(screen, CARD, ar, border_radius=18)
        pygame.draw.rect(screen, (70, 72, 96), ar, 2, border_radius=18)
        if answered:
            initial = (guess.get("name") or guess.get("user") or "?").strip()[:1].upper()
            ini = text_surf(_effect_font(52), initial, True, VERITY_YELLOW)
            screen.blit(ini, ini.get_rect(center=ar.center))
        else:
            qm = text_surf(_effect_font(64), "?", True, VERITY_YELLOW)
            screen.blit(qm, qm.get_rect(center=ar.center))

    if status in ("ready", "answered"):
        # ник, титул, скрытый/открытый рейтинг
        if answered:
            title = guess.get("title") or ""
            nick = (title + " " if title else "") + (guess.get("name") or guess.get("user") or "?")
            nick_col = (245, 245, 250)
        else:
            nick = "???"
            nick_col = (176, 178, 200)
        ns = text_surf(f_mid, fit_text(f_mid, nick, cw), True, nick_col)
        screen.blit(ns, ns.get_rect(midtop=(x + cw // 2, 202)))
        if answered:
            user_line = "@" + (guess.get("user") or "?")
            if guess.get("opponent"):
                user_line += " · соперник: " + guess["opponent"]
        else:
            user_line = "ник и аватарка откроются после ответа"
        us = text_surf(f_tiny, fit_text(f_tiny, user_line, cw), True, (128, 130, 152))
        screen.blit(us, us.get_rect(midtop=(x + cw // 2, 230)))
        rating_txt = f"Эло: {guess['rating']}" if answered else "Эло: ???"
        rating_col = VERITY_YELLOW if answered else (170, 172, 194)
        rs = text_surf(f_val, rating_txt, True, rating_col)
        pill_w = max(120, rs.get_width() + 34)
        pill = pygame.Rect(x + cw // 2 - pill_w // 2, 256, pill_w, 32)
        pygame.draw.rect(screen, (44, 40, 24) if answered else CARD, pill, border_radius=16)
        pygame.draw.rect(screen, (120, 100, 40) if answered else (58, 58, 76), pill, 1, border_radius=16)
        screen.blit(rs, rs.get_rect(center=pill.center))

        prompt = text_surf(f_lab, "Введи рейтинг Эло этого игрока:", True, (220, 222, 236))
        screen.blit(prompt, (x, 298))

        # поле ввода ответа
        field = L["field"]
        pygame.draw.rect(screen, (21, 21, 28), field, border_radius=10)
        pygame.draw.rect(screen, (255, 221, 51) if not answered else (84, 88, 116), field, 2 if not answered else 1, border_radius=10)
        ans = guess.get("answer") or ""
        if ans:
            at = text_surf(_effect_font(26), ans, True, (245, 245, 250))
            screen.blit(at, (field.x + 14, field.centery - at.get_height() // 2))
            if not answered and int(now * 2) % 2 == 0:
                pygame.draw.rect(screen, (255, 221, 51), pygame.Rect(field.x + 18 + at.get_width(), field.centery - 13, 2, 26))
        else:
            ph = text_surf(f_txt, "например, 1500", True, (104, 106, 126))
            screen.blit(ph, (field.x + 14, field.centery - ph.get_height() // 2))
            if not answered and int(now * 2) % 2 == 0:
                pygame.draw.rect(screen, (255, 221, 51), pygame.Rect(field.x + 14, field.centery - 13, 2, 26))
        if guess.get("note"):
            nt = text_surf(f_tiny, guess["note"], True, (255, 150, 110))
            screen.blit(nt, (field.right - nt.get_width() - 10, field.centery - nt.get_height() // 2))

        can_check = (not answered) and bool(ans)
        draw_button(screen, L["check"], "Проверить (Enter)", (58, 128, 86) if can_check else BTN_DISABLED,
                    can_check and L["check"].collidepoint(mouse_pos), f_chip, align="center", enabled=can_check)

        # карточка результата
        res_rect = L["result"]
        pygame.draw.rect(screen, CARD, res_rect, border_radius=12)
        pygame.draw.rect(screen, (52, 52, 68), res_rect, 1, border_radius=12)
        result = guess.get("result")
        if result:
            pct = int(result["percent"])
            pcol = guess_percent_color(pct)
            big = text_surf(_effect_font(48), f"{pct}%", True, pcol)
            screen.blit(big, (res_rect.x + 16, res_rect.y + 8))
            cap = text_surf(f_tiny, "насколько близко", True, (140, 142, 164))
            screen.blit(cap, (res_rect.x + 20, res_rect.y + 66))
            vd = text_surf(f_lab, result["verdict"], True, pcol)
            screen.blit(vd, (res_rect.right - 16 - vd.get_width(), res_rect.y + 18))
            l1 = text_surf(f_txt, f"Ваш ответ: {result['guess']}", True, (220, 222, 236))
            l2 = text_surf(f_txt, f"Правильный ответ: {result['actual']}", True, VERITY_YELLOW)
            screen.blit(l1, (res_rect.x + 20, res_rect.y + 88))
            screen.blit(l2, (res_rect.x + 20, res_rect.y + 112))
        else:
            lines = (
                "Смотри партию и оцени силу игры.",
                "Листай ходы: ← → или кнопки под доской.",
                "Введи рейтинг (число) и нажми Enter.",
            )
            ly = res_rect.y + 22
            for i, ln in enumerate(lines):
                col = (220, 222, 236) if i == 0 else (150, 152, 172)
                screen.blit(text_surf(f_txt, fit_text(f_txt, ln, res_rect.width - 32), True, col), (res_rect.x + 18, ly))
                ly += 30
            tip = text_surf(f_tiny, "Точность = 100% при точном попадании", True, (120, 122, 142))
            screen.blit(tip, (res_rect.x + 18, res_rect.bottom - 28))

        draw_button(screen, L["next"], "Другая партия (N)", BTN, L["next"].collidepoint(mouse_pos), f_chip, align="center")
        draw_button(screen, L["exit"], "Выход (Esc)", BTN, L["exit"].collidepoint(mouse_pos), f_chip, align="center")
        hints = ("Кнопки под доской листают ходы · цифры справа — ответ" if IS_ANDROID
                 else "← → ходы · Пробел — пауза/авто · Enter — ответ · G — выход")
        hs = text_surf(f_tiny, fit_text(f_tiny, hints, cw), True, (128, 128, 148))
        screen.blit(hs, (x, 694))
    elif status == "error":
        msg = fit_text(f_mid, "Не удалось загрузить партию", cw)
        screen.blit(text_surf(f_mid, msg, True, (255, 130, 116)), (x, 230))
        for i, ln in enumerate(wrap_text(f_tiny, guess.get("error") or "Проверь интернет", cw, max_lines=4)):
            screen.blit(text_surf(f_tiny, ln, True, (170, 172, 192)), (x, 268 + i * 18))
        draw_button(screen, L["next"], "Попробовать снова (Enter)", BTN, L["next"].collidepoint(mouse_pos), f_chip, align="center")
        draw_button(screen, L["exit"], "Выход (Esc)", BTN, L["exit"].collidepoint(mouse_pos), f_chip, align="center")
    else:
        msg = "Загружаю случайную партию" + "." * (1 + int(now * 2) % 3)
        screen.blit(text_surf(f_val, msg, True, (130, 200, 255)), (x, 236))
        screen.blit(text_surf(f_tiny, "Ник и аватарка игрока появятся здесь,", True, (150, 152, 172)), (x, 270))
        screen.blit(text_surf(f_tiny, "а рейтинг Эло будет скрыт до ответа.", True, (150, 152, 172)), (x, 288))
        draw_button(screen, L["exit"], "Выход (Esc)", BTN, L["exit"].collidepoint(mouse_pos), f_chip, align="center")
    if IS_ANDROID and status == "ready":
        draw_guess_keypad(screen, guess, mouse_pos)


def main():
    global font_title, font_mid, font_small, font_tiny, font_head, font_labels
    global font_icon_big, font_icon_board, font_icon_small, font_bar, font_coord, font_piece
    global font_btn, font_value, font_key, font_move, font_chip
    global FLIPPED, START_FEN, theme_idx, COORDS_OUTSIDE, piece_set, time_control_idx
    global VIEW_W, VIEW_H
    FLIPPED = False
    START_FEN = None
    COORDS_OUTSIDE = False
    set_theme(0)
    time_control_idx = 0

    pygame.mixer.pre_init(SAMPLE_RATE, -16, 1, 512)
    # Только нужные подсистемы: pygame.init() дополнительно опрашивает джойстики
    # (pygame.joystick.init на Windows может занимать 2+ секунды), а они игре не нужны.
    pygame.display.init()
    pygame.font.init()
    try:
        if not pygame.mixer.get_init():
            pygame.mixer.init(frequency=SAMPLE_RATE, size=-16, channels=1, buffer=512)
    except pygame.error:
        pass
    # Окно:
    # — Android: SCALED + FULLSCREEN, логический кадр шире игры (VIEW_W×HEIGHT):
    #   слева игровая зона 0..WIDTH, справа свободная зона под тач-панель/клавиатуру;
    # — Windows/Linux: SCALED + вертикальная синхронизация на настоящих драйверах
    #   (плавные 60 FPS без разрывов кадров и чёткий масштаб при HiDPI);
    #   под dummy-драйвером (автотесты) — обычное окно без предупреждений.
    try:
        video_driver = pygame.display.get_driver()
    except Exception:
        video_driver = ""
    if IS_ANDROID:
        VIEW_W, VIEW_H = android_view_size()
        screen = None
        if video_driver == "dummy" or os.environ.get("CHESSAN_ANDROID_WINDOW"):
            # Отладка/автотесты на десктопе: Android-раскладка в обычном окне
            screen = pygame.display.set_mode((VIEW_W, VIEW_H))
        else:
            for flags in (pygame.FULLSCREEN | pygame.SCALED, pygame.SCALED, pygame.FULLSCREEN, 0):
                try:
                    if flags & pygame.SCALED:
                        try:
                            screen = pygame.display.set_mode((VIEW_W, VIEW_H), flags, vsync=1)
                        except Exception:
                            screen = pygame.display.set_mode((VIEW_W, VIEW_H), flags)
                    else:
                        screen = pygame.display.set_mode((VIEW_W, VIEW_H), flags)
                    break
                except Exception:
                    screen = None
            if screen is None:
                screen = pygame.display.set_mode((VIEW_W, VIEW_H))
    else:
        VIEW_W, VIEW_H = WIDTH, HEIGHT
        if video_driver == "dummy":
            screen = pygame.display.set_mode((WIDTH, HEIGHT))
        else:
            try:
                screen = pygame.display.set_mode((WIDTH, HEIGHT), pygame.SCALED, vsync=1)
            except Exception:
                try:
                    screen = pygame.display.set_mode((WIDTH, HEIGHT), pygame.SCALED)
                except Exception:
                    screen = pygame.display.set_mode((WIDTH, HEIGHT))
    pygame.display.set_caption("ChessAn")
    pygame.display.set_icon(verity_logo_surface(64))
    # Картинки-фигуры (convert_alpha) загружаются только после создания окна,
    # затем применяем сохранённые тему доски и набор фигур.
    load_piece_images("maestro")
    apply_settings()
    load_bg_image()
    clock_obj = FramePacer(FPS)
    sounds = build_sounds()

    def play_sound(name):
        sound = sounds.get(name) if sounds else None
        if sound is not None:
            try:
                sound.play()
            except pygame.error:
                pass

    if IS_ANDROID:
        # Android: встроенные DejaVuSans (кириллица + шахматные глифы ♔♕♖…),
        # системных шрифтов Segoe UI на телефоне нет.
        font_title = android_font(29, bold=True)
        font_mid = android_font(22, bold=True)
        font_small = android_font(16)
        font_tiny = android_font(13)
        font_head = android_font(11, bold=True)
        font_labels = android_font(14)
        font_btn = android_font(15)
        font_value = android_font(18, bold=True)
        font_key = android_font(11, bold=True)
        font_chip = android_font(12, bold=True)
        font_move = android_font(16)
        font_icon_big = android_font(16, bold=True)
        font_icon_board = android_font(22, bold=True)
        font_icon_small = android_font(11, bold=True)
        font_bar = android_font(12, bold=True)
        font_coord = android_font(13, bold=True)
        font_piece = android_font(62, bold=True)
    else:
        # Современные шрифты Segoe UI (запасной — Arial): чёрный для логотипа,
        # полужирный для подписей и ходов, обычный для статуса и подсказок.
        font_title = pygame.font.SysFont("segoeuiblack,arial", 29)
        font_mid = pygame.font.SysFont("segoeui,arial", 22, bold=True)
        font_small = pygame.font.SysFont("segoeui,arial", 16)
        font_tiny = pygame.font.SysFont("segoeui,arial", 13)
        font_head = pygame.font.SysFont("segoeui,arial", 11, bold=True)
        font_labels = pygame.font.SysFont("segoeuisemibold,segoeui,arial", 14)
        font_btn = pygame.font.SysFont("segoeuisemibold,segoeui,arial", 15)
        font_value = pygame.font.SysFont("segoeui,arial", 18, bold=True)
        font_key = pygame.font.SysFont("segoeui,arial", 11, bold=True)
        font_chip = pygame.font.SysFont("segoeui,arial", 12, bold=True)
        font_move = pygame.font.SysFont("segoeuisemibold,segoeui,arial", 16)
        # Текстовые значки качества хода (!, ?, !!, ?!) — плотный чёрный шрифт;
        # ★ ✓ ✕ 📖 👍 рисуются векторно (см. quality_icon_surface).
        font_icon_big = pygame.font.SysFont("segoeuiblack,arial", 16)
        font_icon_board = pygame.font.SysFont("segoeuiblack,arial", 22)
        font_icon_small = pygame.font.SysFont("segoeuiblack,arial", 11)
        font_bar = pygame.font.SysFont("segoeui,arial", 12, bold=True)
        font_coord = pygame.font.SysFont("segoeuisemibold,segoeui,arial", 13, bold=True)
        font_piece = pygame.font.SysFont(
            "segoeuisymbol,dejavusans,arialunicode", 62, bold=True
        )

    # Движок (если найден): сохранённый путь к .exe или встроенный Stockfish
    default_engine_path = find_stockfish()
    engine_path = (
        engine_path_setting
        if (engine_path_setting and os.path.isfile(engine_path_setting))
        else default_engine_path
    )
    engine = None
    engine2 = None           # второй движок для дуэли (играет чёрными)
    engine_error = ""
    skill = int(os.environ.get("STOCKFISH_SKILL", "5"))
    movetime = float(os.environ.get("STOCKFISH_MOVETIME", "0.6"))
    # Сохранённый бот-соперник: его сила и время на ход перекрывают значения по
    # умолчанию (по умолчанию — Stockfish с STOCKFISH_SKILL / STOCKFISH_MOVETIME).
    start_bot = bot_by_id(bot_id_setting) or BOT_DEFAULT
    if start_bot["id"] != DEFAULT_BOT_ID:
        skill = int(start_bot["skill"])
        movetime = float(start_bot["movetime"])
    eng_threads = engine_threads_setting
    eng_hash = engine_hash_setting
    if engine_path:
        try:
            engine = EnginePlayer(
                engine_path, skill, movetime, threads=eng_threads, hash_mb=eng_hash
            )
        except Exception as exc:
            engine_error = f"Не запустился: {exc}"
            if engine_path != default_engine_path and default_engine_path:
                # Сохранённый движок не запустился — откатываемся на Stockfish
                engine_path = default_engine_path
                try:
                    engine = EnginePlayer(
                        engine_path, skill, movetime, threads=eng_threads, hash_mb=eng_hash
                    )
                    engine_error = ""
                except Exception as exc2:
                    engine_error = f"Не запустился: {exc2}"

    player_color = chess.WHITE  # человек играет белыми против Stockfish
    engine_color = chess.BLACK

    board = chess.Board()
    move_log = []
    # Discord Rich Presence: на Android не поддерживается (pypresence — только ПК)
    discord_rpc = None
    if not IS_ANDROID:
        discord_rpc = DiscordRPC(
            discord_app_id_setting or DISCORD_APP_ID_DEFAULT,
            enabled=discord_rpc_enabled,
        )
    rpc_last_push = 0.0
    state = {
        "engine": engine,
        "engine_enabled": engine is not None,
        "engine_error": engine_error,
        "engine_name": engine_display_name(engine_path) if engine is not None else "движок",
        "move_log": move_log,
        "qualities": [],
        "total_plies": 0,
        "view_ply": None,
        "shown_ply": 0,
        "shown_eval": 0.0,
        "player_color": player_color,
        "duel": False,
        "duel_engine": None,
        "bot": start_bot,
    }

    duel = False             # дуэль Stockfish vs Stockfish (оба ходят сами)
    duel_next_move_at = 0.0  # время, когда можно делать следующий ход в дуэли
    selected = None
    last_move = None
    pending_promotion = None  # список ходов-превращений
    view_ply = None           # None — смотрим живую позицию, иначе номер полухода
    eval_history = [None] if engine is not None else [0.0]  # оценка (сантипешки, за белых) для каждой позиции
    eval_meta = {}            # позиция -> {"best": лучший ход UCI, "gap": отрыв, "lines": топ-3 линии}
    move_quality = []         # качество каждого сделанного хода
    pending_evals = {}        # id запроса оценки -> номер полухода
    square_marks = {}         # клетка -> индекс цвета пометки
    arrows = {}               # (откуда, куда) -> индекс цвета стрелки
    right_drag = None         # клетка, с которой тянут стрелку ПКМ
    drag_from = None          # клетка, с которой тащат фигуру ЛКМ
    drag_moved = False        # мышь реально сдвинулась (это перетаскивание, а не клик)
    drag_pos = (0, 0)         # текущая позиция мыши при перетаскивании
    drag_press_pos = (0, 0)   # где нажали
    drag_offset = (0, 0)      # смещение центра фигуры относительно курсора
    DRAG_THRESHOLD = 6

    # Новые возможности: подсказка, вкладки, часы, тренировка, импорт, анимация
    hint = False              # зелёная стрелка лучшего хода + вкладка «Линии»
    tab = "moves"             # moves / review / lines
    train = None              # режим «Исправить ошибки»
    flag = None               # победитель по времени: "w" / "b" / None
    premove_queue = []        # цепочка премувов: [(откуда, куда), ...] на ход соперника
    premove_color = None      # сторона, которая поставила премувы (не её ход)
    anim = None               # плавное скольжение фигуры: {"parts", "start", "duration"}
    clock = new_clock(time_control_idx)
    text_input = None         # диалог импорта: {"text", "error"}
    help_open = False         # оверлей справки (F1)
    was_game_over = False
    fx_check_key = None       # ключ позиции для вспышки шаха
    fx_check_start = 0.0
    fx_mate_key = None        # ключ позиции для появления баннера мата
    fx_mate_start = 0.0
    review_cache = {"key": None, "board": None}

    def board_at_cached(plies):
        """Позиция после plies полуходов с кэшем: в просмотре/тренировке она
        перерисовывается каждый кадр, а переигрывание ходов с нуля не нужно."""
        key = (plies, len(board.move_stack), board._transposition_key(), START_FEN)
        if review_cache["key"] != key:
            review_cache["board"] = board_after_plies(board.move_stack, plies, START_FEN)
            review_cache["key"] = key
        return review_cache["board"]

    # Новые режимы: редактор доски (F2), настройки движка (O), «Угадай Эло» (G)
    editor = None             # {"board", "piece", "message", "message_color"}
    settings_open = None      # {"path", "threads", "hash_mb", "error", "info", ...}
    bots_open = False         # оверлей выбора бота-соперника (N)
    guess = None              # состояние режима «Угадай Эло»
    guess_queue = queue.Queue()
    guess_token = 0
    guess_prev_flipped = False

    # Обновления через GitHub Releases: фоновая проверка, загрузка, установка
    update_center_open = False
    update_events = queue.Queue()
    update_check_busy = False
    update_check_manual = False
    update_download_busy = False
    update_dismissed_version = ""
    update_android_last_poll = 0.0
    update_android_perm_prompted = False
    update_state = {
        "status": "idle",
        "current": APP_VERSION,
        "repo": update_repo_slug(),
        "available": False,
        "latest": "",
        "tag": "",
        "name": "",
        "body": "",
        "html_url": "",
        "published_at": "",
        "asset": None,
        "assets": [],
        "error": "",
        "bytes": 0,
        "total": 0,
        "progress": 0.0,
        "download_path": "",
        "download_id": None,
        "dismissed": False,
        "last_checked": 0.0,
    }
    state["update"] = update_state

    buttons = make_buttons()

    def set_toast(text, color=(160, 164, 188), duration=3.0):
        state["toast"] = (text, time.time() + duration, color)

    def human_can_move():
        if view_ply is not None or train is not None or flag is not None:
            return False
        if duel:
            return False  # в дуэли движки ходят сами
        if board.is_game_over():
            return False
        if state["engine_enabled"] and board.turn != player_color:
            return False
        return True

    def premove_side():
        """Сторона, которая сейчас может планировать премув (не её ход)."""
        if state["engine_enabled"]:
            return player_color
        return not board.turn

    def premove_allowed():
        """Можно ли сейчас ставить премув (живая партия, не дуэль/тренировка)."""
        if train is not None or flag is not None or view_ply is not None or duel:
            return False
        if board.is_game_over() or pending_promotion is not None:
            return False
        if state["engine_enabled"]:
            return board.turn != player_color
        return True  # два игрока: премув доступен стороне, которая не ходит

    def clear_premoves():
        nonlocal premove_queue, premove_color
        premove_queue = []
        premove_color = None

    def select_square(sq, pos):
        """Выбирает фигуру (клик-клик или начало перетаскивания)."""
        nonlocal selected, drag_from, drag_moved, drag_pos, drag_press_pos, drag_offset
        selected = sq
        drag_from = sq
        drag_moved = False
        drag_pos = pos
        drag_press_pos = pos
        center = square_rect(sq).center
        drag_offset = (center[0] - pos[0], center[1] - pos[1])

    def premove_virtual_board(side):
        """Позиция с учётом уже запланированных премувов (чтобы строить цепочку)."""
        vb = board.copy(stack=False)
        if premove_queue:
            vb.turn = side
            for f_sq, t_sq in premove_queue:
                piece = vb.piece_at(f_sq)
                if piece is None or piece.color != side:
                    break
                mv = chess.Move(f_sq, t_sq)
                if piece.piece_type == chess.PAWN and chess.square_rank(t_sq) in (0, 7):
                    mv = chess.Move(f_sq, t_sq, promotion=chess.QUEEN)
                try:
                    vb.push(mv)
                except Exception:
                    break
                vb.turn = side
        vb.turn = side
        return vb

    def add_premove(from_sq, to_sq):
        """Добавляет премув в очередь (можно несколько ходов подряд)."""
        nonlocal premove_queue, premove_color, selected, drag_from, drag_moved
        side = premove_side()
        if premove_queue and premove_color != side:
            premove_queue = []
        vboard = premove_virtual_board(side)
        piece = vboard.piece_at(from_sq)
        ok = False
        if piece is not None and piece.color == side and from_sq != to_sq:
            mv = chess.Move(from_sq, to_sq)
            is_promo = piece.piece_type == chess.PAWN and chess.square_rank(to_sq) in (0, 7)
            if is_promo:
                mv = chess.Move(from_sq, to_sq, promotion=chess.QUEEN)
            if mv in vboard.legal_moves:
                ok = True
            elif (
                piece.piece_type == chess.PAWN
                and vboard.piece_at(to_sq) is None
                and chess.square_file(from_sq) != chess.square_file(to_sq)
            ):
                ok = True  # взятие на проходе: цель появится после хода соперника
        selected = None
        drag_from = None
        drag_moved = False
        if not ok:
            set_toast("Такой премув невозможен", (255, 150, 110), 2.0)
            return False
        premove_color = side
        premove_queue.append((from_sq, to_sq))
        txt = f"{chess.square_name(from_sq)}–{chess.square_name(to_sq)}"
        if len(premove_queue) == 1:
            set_toast(f"Премув: {txt}", (255, 170, 90), 2.5)
        else:
            set_toast(f"Премув {len(premove_queue)}: {txt}", (255, 170, 90), 2.5)
        return True

    def request_eval(ply):
        """Просит Stockfish оценить позицию после ply полуходов."""
        if engine is None:
            return
        if not (0 <= ply <= len(board.move_stack)):
            return
        if ply < len(eval_history) and eval_history[ply] is not None:
            return
        if ply in pending_evals.values():
            return
        if ply == len(board.move_stack):
            target = board
        else:
            target = board_after_plies(board.move_stack, ply, START_FEN)
        req_id = engine.request_eval(target)
        pending_evals[req_id] = ply

    def classify_ply(ply):
        """Оценивает качество хода номер ply (1..N), когда готовы оценки до и после."""
        if ply < 1 or ply > len(board.move_stack) or ply > len(move_quality):
            return
        if ply - 1 >= len(eval_history) or ply >= len(eval_history):
            return
        prev_cp = eval_history[ply - 1]
        cur_cp = eval_history[ply]
        meta = eval_meta.get(ply - 1)
        if prev_cp is None or cur_cp is None or meta is None:
            return
        move = board.move_stack[ply - 1]
        mover_is_white = (ply % 2 == 1)
        q = classify_move_full(
            prev_cp, cur_cp, mover_is_white,
            is_book=is_book_move(board.move_stack[:ply - 1], move),
            is_best=(meta.get("best") == move.uci()),
            gap=meta.get("gap"),
            sacrifice=is_sacrifice_move(board, ply, START_FEN),
        )
        if q is not None:
            move_quality[ply - 1] = q

    def exit_review():
        nonlocal view_ply, selected, drag_from, drag_moved
        view_ply = None
        selected = None
        drag_from = None
        drag_moved = False

    def go_prev():
        nonlocal view_ply, selected, drag_from, drag_moved
        if train is not None:
            return
        total = len(board.move_stack)
        if total == 0:
            return
        target = total - 1 if view_ply is None else view_ply - 1
        view_ply = max(0, target)
        selected = None
        drag_from = None
        drag_moved = False

    def go_next():
        nonlocal view_ply, selected, drag_from, drag_moved
        if train is not None or view_ply is None:
            return
        total = len(board.move_stack)
        if view_ply + 1 >= total:
            view_ply = None  # вернулись к живой партии
        else:
            view_ply += 1
        selected = None
        drag_from = None
        drag_moved = False

    def clear_annotations():
        nonlocal right_drag
        square_marks.clear()
        arrows.clear()
        right_drag = None

    def choose_move(move, keep_premoves=False):
        nonlocal selected, last_move, pending_promotion, drag_from, drag_moved
        nonlocal duel_next_move_at, anim, premove_queue, premove_color
        if flag is not None or board.is_game_over():
            return
        mover_color = board.turn
        was_capture = board.is_capture(move)
        was_castle = board.is_castling(move)
        anim_parts = build_animation_parts(board, move)
        apply_move(board, move, move_log)
        last_move = move
        selected = None
        pending_promotion = None
        drag_from = None
        drag_moved = False
        if not keep_premoves and premove_queue and mover_color == premove_color:
            # Свой обычный ход (не из очереди премувов) сбрасывает запланированную цепочку;
            # ходы соперника или движка премувы сохраняют.
            premove_queue.clear()
            premove_color = None
        clear_annotations()
        anim = {"parts": anim_parts, "start": time.time(), "duration": ANIM_TIME}
        # Новая позиция: оценка пока неизвестна, просим движок посчитать
        ply = len(board.move_stack)
        move_quality.append(None)
        eval_history.append(None)
        del eval_history[ply + 1:]
        for k in [k for k in eval_meta if k >= ply]:
            del eval_meta[k]
        # Теоретический ход виден сразу, даже без Stockfish
        if is_book_move(board.move_stack[:-1], move):
            move_quality[ply - 1] = "book"
        request_eval(ply)
        # Часы: добавление за ход и передача времени сопернику
        clock_after_move(clock, not board.turn)
        if duel:
            # В дуэли следующий ход движка — с небольшой паузой
            duel_next_move_at = time.time() + DUEL_DELAY
        # Звук: мат / шах / рокировка / взятие / обычный ход
        if board.is_checkmate():
            play_sound("mate")
        elif board.is_check():
            play_sound("check")
        elif was_castle:
            play_sound("castle")
        elif was_capture:
            play_sound("capture")
        else:
            play_sound("move")

    def new_game():
        global START_FEN
        nonlocal selected, last_move, pending_promotion, drag_from, drag_moved, view_ply
        nonlocal duel_next_move_at, anim, flag, train, clock, tab
        START_FEN = None
        board.reset()
        move_log.clear()
        selected = None
        last_move = None
        pending_promotion = None
        drag_from = None
        drag_moved = False
        view_ply = None
        eval_history[:] = [None] if engine is not None else [0.0]
        eval_meta.clear()
        move_quality.clear()
        pending_evals.clear()
        clear_annotations()
        anim = None
        flag = None
        clear_premoves()
        train = None
        tab = "moves"
        clock = new_clock(time_control_idx)
        if engine is not None:
            engine.cancel()
        if engine2 is not None:
            engine2.cancel()
        duel_next_move_at = time.time() + DUEL_DELAY
        request_eval(0)

    def toggle_side():
        """Меняет сторону человека (белые/чёрные), переворачивает доску и начинает новую партию."""
        global FLIPPED
        nonlocal player_color, engine_color
        player_color = chess.BLACK if player_color == chess.WHITE else chess.WHITE
        engine_color = not player_color
        FLIPPED = player_color == chess.BLACK  # за чёрных — чёрные фигуры внизу
        state["player_color"] = player_color
        state["flipped"] = FLIPPED
        new_game()
        set_toast(f"Сторона: {'белые' if player_color == chess.WHITE else 'чёрные'} — новая партия", (176, 180, 204))

    def toggle_duel():
        """Включает/выключает дуэль Stockfish vs Stockfish (начинается новая партия)."""
        nonlocal duel, engine2, duel_next_move_at
        if engine is None:
            return
        if not duel:
            # Второй движок (чёрные) запускается при первой дуэли
            if engine2 is None:
                try:
                    engine2 = EnginePlayer(engine_path, engine.skill, engine.movetime)
                except Exception as exc:
                    state["engine_error"] = str(exc)[:60]
                    return
            duel = True
        else:
            duel = False
            if engine2 is not None:
                engine2.cancel()
            engine.cancel()
        state["duel"] = duel
        state["duel_engine"] = engine2
        duel_next_move_at = time.time() + DUEL_DELAY
        new_game()

    def toggle_engine():
        nonlocal selected, drag_from, drag_moved
        if engine is None or duel:
            return
        state["engine_enabled"] = not state["engine_enabled"]
        selected = None
        drag_from = None
        drag_moved = False
        clear_premoves()
        if not state["engine_enabled"]:
            engine.cancel()

    def do_undo():
        nonlocal selected, last_move, pending_promotion, drag_from, drag_moved, view_ply
        nonlocal duel_next_move_at, anim, train
        if train is not None:
            exit_train()
        if not duel and engine is not None and engine.busy:
            return  # ждём ответа движка
        if not board.move_stack:
            return
        if duel:
            # В дуэли откатываем последний ход каждого движка (пару полуходов)
            if engine is not None:
                engine.cancel()
            if engine2 is not None:
                engine2.cancel()
            for _ in range(2):
                if board.move_stack:
                    board.pop()
                    if move_log:
                        move_log.pop()
            duel_next_move_at = time.time() + DUEL_DELAY
        else:
            undo_move(board, move_log, state["engine_enabled"], player_color)
        selected = None
        pending_promotion = None
        drag_from = None
        drag_moved = False
        view_ply = None
        anim = None
        clear_premoves()
        pending_evals.clear()
        plies = len(board.move_stack)
        del eval_history[plies + 1:]
        for k in [k for k in eval_meta if k > plies]:
            del eval_meta[k]
        del move_quality[plies:]
        clear_annotations()
        last_move = board.peek() if board.move_stack else None
        for p in range(0, plies + 1):
            if p < len(eval_history) and eval_history[p] is None:
                request_eval(p)

    # --- Подсказка, вкладки, темы, фигуры, координаты, переворот, время ---

    def set_tab(name):
        nonlocal tab, hint
        tab = name
        if name == "lines":
            hint = True

    def toggle_hint():
        nonlocal hint, tab
        hint = not hint
        if hint:
            tab = "lines"
            set_toast("Подсказка включена: стрелка лучшего хода и линии", (130, 200, 255), 2.5)
        else:
            set_toast("Подсказка выключена", (160, 164, 188), 2.0)

    def cycle_theme():
        t = set_theme(theme_idx + 1)
        save_settings()
        set_toast(f"Тема доски: {t['name']}", (176, 180, 204), 2.0)

    def cycle_pieces():
        i = PIECE_SETS.index(piece_set) if piece_set in PIECE_SETS else 0
        new_set = PIECE_SETS[(i + 1) % len(PIECE_SETS)]
        load_piece_images(new_set)
        save_settings()
        set_toast(f"Набор фигур: {PIECE_SET_NAMES[new_set]}", (176, 180, 204), 2.0)

    def cycle_coords():
        global COORDS_OUTSIDE
        COORDS_OUTSIDE = not COORDS_OUTSIDE
        set_toast(
            "Координаты: снаружи доски" if COORDS_OUTSIDE else "Координаты: внутри доски",
            (176, 180, 204), 2.0,
        )

    def toggle_flip():
        global FLIPPED
        FLIPPED = not FLIPPED
        set_toast(
            "Доска перевёрнута" if FLIPPED else "Доска в обычной ориентации",
            (176, 180, 204), 2.0,
        )

    def cycle_time():
        global time_control_idx
        nonlocal clock, flag
        time_control_idx = (time_control_idx + 1) % len(TIME_CONTROLS)
        name = TIME_CONTROLS[time_control_idx][0]
        clock = new_clock(time_control_idx)
        flag = None
        set_toast(f"Контроль времени: {name}", (176, 180, 204), 2.5)

    # --- Импорт / экспорт PGN и FEN ---

    def open_import():
        nonlocal text_input
        if train is not None:
            exit_train()
        text_input = {"text": "", "error": ""}

    def submit_import():
        nonlocal text_input
        if text_input is None:
            return
        res = import_game_text(text_input["text"])
        if not res["ok"]:
            text_input["error"] = res["error"]
            return
        apply_import(res)

    def apply_import(res):
        """Применяет разобранный FEN/PGN к партии (общий путь для импорта, Ctrl+V и редактора)."""
        global START_FEN
        nonlocal text_input, view_ply, selected, pending_promotion, drag_from, drag_moved
        nonlocal anim, flag, clock, train, tab, last_move, hint
        if engine is not None:
            engine.cancel()
        if engine2 is not None:
            engine2.cancel()
        pending_evals.clear()
        eval_meta.clear()
        selected = None
        pending_promotion = None
        drag_from = None
        drag_moved = False
        anim = None
        clear_premoves()
        flag = None
        train = None
        hint = False
        clear_annotations()
        view_ply = None
        clock = new_clock(time_control_idx)
        if res["kind"] == "fen":
            START_FEN = res["fen"]
            board.set_fen(res["fen"])
            move_log.clear()
            last_move = None
            eval_history[:] = [None] if engine is not None else [0.0]
            move_quality.clear()
            request_eval(0)
            tab = "review" if engine is not None else "moves"
        else:
            START_FEN = res["start_fen"]
            board.reset()
            if START_FEN:
                board.set_fen(START_FEN)
            move_log.clear()
            for mv in res["moves"]:
                move_log.append(board.san(mv))
                board.push(mv)
            last_move = board.peek() if board.move_stack else None
            n = len(board.move_stack)
            eval_history[:] = ([None] * (n + 1)) if engine is not None else ([0.0] + [None] * n)
            move_quality[:] = [None] * n
            for p in range(0, n + 1):
                request_eval(p)
            tab = "review" if n > 0 else "moves"
        text_input = None
        set_toast(res["info"], (130, 220, 140), 4.0)

    def smart_paste():
        """Ctrl+V в любом месте окна: если в буфере FEN или PGN — сразу открыть позицию/партию."""
        nonlocal text_input, editor, settings_open, guess, help_open, bots_open
        global FLIPPED
        raw = paste_from_clipboard()
        if not raw or not raw.strip():
            set_toast("Буфер обмена пуст или недоступен", (255, 200, 90), 2.5)
            return False
        res = import_game_text(raw)
        if not res["ok"]:
            set_toast("В буфере не FEN/PGN: " + res.get("error", ""), (255, 150, 110), 3.0)
            return False
        help_open = False
        bots_open = False
        text_input = None
        editor = None
        settings_open = None
        if guess is not None:
            guess = None
            FLIPPED = guess_prev_flipped
        apply_import(res)
        set_toast("Вставлено: " + res["info"], (130, 220, 140), 4.0)
        return True

    # --- Редактор доски (F2) ---

    def open_editor():
        nonlocal editor, selected, drag_from, drag_moved, pending_promotion, help_open, text_input
        if editor is not None:
            return
        eb = board.copy(stack=False)
        eb.castling_rights &= eb.clean_castling_rights()
        eb.ep_square = None
        editor = {
            "board": eb,
            "piece": (chess.WHITE, chess.KING),
            "message": "",
            "message_color": (130, 220, 140),
        }
        selected = None
        drag_from = None
        drag_moved = False
        pending_promotion = None
        help_open = False
        text_input = None

    def apply_editor():
        nonlocal editor
        if editor is None:
            return
        eb = editor["board"]
        eb.castling_rights &= eb.clean_castling_rights()
        eb.ep_square = None
        eb.clear_stack()
        err = editor_validation_error(eb)
        if err:
            editor["message"] = err
            editor["message_color"] = (255, 130, 116)
            return
        fen = eb.fen()
        editor = None
        apply_import({
            "ok": True, "kind": "fen", "fen": fen, "start_fen": None, "moves": [],
            "info": "Позиция из редактора применена",
        })
        set_toast("Позиция из редактора применена", (130, 220, 140), 3.0)

    def editor_handle_event(event):
        nonlocal editor
        if editor is None:
            return
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                editor = None
            elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                apply_editor()
            return
        if event.type != pygame.MOUSEBUTTONDOWN:
            return
        pos = event.pos
        L = editor_layout()
        eb = editor["board"]
        if event.button == 3:
            sq = square_at(pos)
            if sq is not None and eb.piece_at(sq) is not None:
                eb.remove_piece_at(sq)
                eb.clear_stack()
                editor["message"] = ""
            return
        if event.button != 1:
            return
        if L["close"].collidepoint(pos):
            editor = None
            return
        if L["apply"].collidepoint(pos):
            apply_editor()
            return
        if L["clear"].collidepoint(pos):
            eb.clear_board()
            eb.turn = chess.WHITE
            eb.castling_rights = 0
            eb.ep_square = None
            eb.fullmove_number = 1
            eb.halfmove_clock = 0
            eb.clear_stack()
            editor["message"] = "Доска очищена — расставь фигуры"
            editor["message_color"] = (130, 200, 255)
            return
        if L["start"].collidepoint(pos):
            eb.reset()
            eb.clear_stack()
            editor["message"] = "Начальная позиция"
            editor["message_color"] = (130, 200, 255)
            return
        if L["erase"].collidepoint(pos):
            editor["piece"] = None
            editor["message"] = ""
            return
        if L["turn_w"].collidepoint(pos):
            eb.turn = chess.WHITE
            eb.clear_stack()
            editor["message"] = ""
            return
        if L["turn_b"].collidepoint(pos):
            eb.turn = chess.BLACK
            eb.clear_stack()
            editor["message"] = ""
            return
        for key, bit in (("K", chess.BB_H1), ("Q", chess.BB_A1), ("k", chess.BB_H8), ("q", chess.BB_A8)):
            if L["castle_" + key].collidepoint(pos):
                eb.castling_rights ^= bit
                eb.clear_stack()
                editor["message"] = ""
                return
        for color in (chess.WHITE, chess.BLACK):
            for pt in EDITOR_PIECE_ORDER:
                if L[("piece", color, pt)].collidepoint(pos):
                    editor["piece"] = (color, pt)
                    editor["message"] = ""
                    return
        sq = square_at(pos)
        if sq is not None:
            sel = editor.get("piece")
            if sel is None:
                eb.remove_piece_at(sq)
                eb.clear_stack()
                editor["message"] = ""
            else:
                err = editor_set_piece(eb, sq, chess.Piece(sel[1], sel[0]), sel[0])
                if err:
                    editor["message"] = err
                    editor["message_color"] = (255, 130, 116)
                else:
                    editor["message"] = ""

    # --- Настройки UCI-движка (O) ---

    def build_discord_presence():
        # Короткое описание режима для Discord Rich Presence.
        if guess is not None:
            st = guess.get("status")
            if st == "answered" and guess.get("result"):
                return "Угадай Эло — результат", f"точность {guess['result'].get('percent', 0)}%"
            return "Угадай Эло", "угадывает рейтинг партии с chess.com"
        if editor is not None:
            return "Редактор доски", "расставляет позицию"
        if train is not None:
            return "Исправить ошибки", "разбирает ошибки партии"
        if duel:
            return "Дуэль движков", f"{engine_display_name(engine_path)} vs {engine_display_name(engine_path)}"
        status = game_status(board)
        side = "белыми" if player_color == chess.WHITE else "чёрными"
        cur_bot = state.get("bot") or BOT_DEFAULT
        if cur_bot.get("id") != DEFAULT_BOT_ID:
            opp_name = cur_bot.get("gen") or cur_bot.get("name") or "Бота"
        else:
            opp_name = engine_display_name(engine_path)
        mode = f"против {opp_name}" if state.get("engine_enabled") and engine is not None else "два игрока"
        detail = f"Играет {side} · {mode}"
        if status:
            return status, f"{len(board.move_stack) // 2} ход(ов) · {mode}"
        if view_ply is not None:
            return f"Просмотр партии ({view_ply}/{len(board.move_stack)})", mode
        turn = "ход белых" if board.turn == chess.WHITE else "ход чёрных"
        return detail, f"{turn} · ход {board.fullmove_number}"

    def open_settings():
        nonlocal settings_open, help_open, text_input
        if settings_open is not None:
            return
        cur_threads = engine.threads if engine is not None and engine.threads else (engine_threads_setting or 1)
        cur_hash = engine.hash_mb if engine is not None and engine.hash_mb else (engine_hash_setting or ENGINE_HASH_MIN)
        settings_open = {
            "path": engine_path if (engine_path and engine_path != default_engine_path) else "",
            "threads": max(1, min(ENGINE_THREADS_MAX, int(cur_threads))),
            "hash_mb": max(ENGINE_HASH_MIN, min(ENGINE_HASH_MAX, int(cur_hash))),
            "engine_name": engine_display_name(engine_path) if engine is not None else "не запущен",
            "bg_path": bg_path_setting or "",
            "discord_rpc": bool(discord_rpc_enabled) and not IS_ANDROID,
            "discord_app_id": discord_app_id_setting or DISCORD_APP_ID_DEFAULT,
            "rpc_status": discord_rpc.status if discord_rpc is not None else "выкл",
            "editing": None,
            "error": "", "info": "", "dragging": None,
        }
        help_open = False
        text_input = None

    def choose_engine_file():
        nonlocal settings_open
        if settings_open is None:
            return
        if IS_ANDROID:
            # На Android внешние .exe-движки не запускаются: доступен только встроенный Stockfish
            settings_open["error"] = "На Android доступен только встроенный Stockfish"
            return
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            try:
                root.attributes("-topmost", True)
            except Exception:
                pass
            path = filedialog.askopenfilename(
                title="Выбери UCI-движок (.exe)",
                filetypes=[("UCI-движок", "*.exe"), ("Все файлы", "*.*")],
            )
            root.destroy()
        except Exception:
            settings_open["error"] = "Не удалось открыть диалог выбора файла"
            return
        if path:
            settings_open["path"] = os.path.normpath(path)
            settings_open["error"] = ""
            settings_open["info"] = "Путь выбран — нажми «Применить»"

    def choose_bg_file():
        nonlocal settings_open
        if settings_open is None:
            return
        if IS_ANDROID:
            # Системный выбор фото (SAF): результат придёт в _ANDROID_UI["bg_result"]
            ok, err = _android_choose_bg()
            if ok:
                settings_open["error"] = ""
                settings_open["info"] = "Выбери фото в открывшемся окне…"
            else:
                settings_open["error"] = err
                settings_open["info"] = ""
            return
        try:
            import tkinter as tk
            from tkinter import filedialog
            root = tk.Tk()
            root.withdraw()
            try:
                root.attributes("-topmost", True)
            except Exception:
                pass
            path = filedialog.askopenfilename(
                title="Выбери фон для ChessAn",
                filetypes=[
                    ("Изображения", "*.png;*.jpg;*.jpeg;*.webp;*.bmp"),
                    ("Все файлы", "*.*"),
                ],
            )
            root.destroy()
        except Exception:
            settings_open["error"] = "Не удалось открыть диалог выбора файла"
            return
        if path:
            settings_open["bg_path"] = os.path.normpath(path)
            settings_open["error"] = ""
            settings_open["info"] = "Фон выбран — нажми «Применить»"

    def apply_engine_settings():
        nonlocal settings_open, engine, engine2, engine_path, duel, engine_error
        global engine_path_setting, engine_threads_setting, engine_hash_setting
        global bg_path_setting, discord_rpc_enabled, discord_app_id_setting
        if settings_open is None:
            return
        st = settings_open
        new_path = st["path"] or default_engine_path
        threads = int(st["threads"])
        hash_mb = int(st["hash_mb"])
        bg_path = (st.get("bg_path") or "").strip()
        rpc_on = bool(st.get("discord_rpc", True)) and not IS_ANDROID
        rpc_app_id = str(st.get("discord_app_id") or DISCORD_APP_ID_DEFAULT).strip() or DISCORD_APP_ID_DEFAULT
        st["error"] = ""
        st["info"] = ""
        if bg_path and not os.path.isfile(bg_path):
            st["error"] = "Файл фона не найден — выбери фото"
            return
        if rpc_on and (not rpc_app_id.isdigit() or not (10 <= len(rpc_app_id) <= 30)):
            st["error"] = "Discord App ID должен быть числом (17-20 цифр)"
            return
        if new_path != engine_path or engine is None:
            if not new_path or not os.path.isfile(new_path):
                st["error"] = "Файл движка не найден — выбери .exe"
                return
            base_skill = engine.skill if engine is not None else skill
            base_movetime = engine.movetime if engine is not None else movetime
            try:
                new_engine = EnginePlayer(
                    new_path, base_skill, base_movetime, threads=threads, hash_mb=hash_mb
                )
            except Exception as exc:
                st["error"] = f"Движок не запустился: {str(exc)[:90]}"
                return
            if engine is not None:
                try:
                    engine.close()
                except Exception:
                    pass
            if engine2 is not None:
                try:
                    engine2.close()
                except Exception:
                    pass
                engine2 = None
            if duel:
                duel = False
                state["duel"] = False
                state["duel_engine"] = None
            engine = new_engine
            engine_path = new_path
            engine_error = ""
            state["engine"] = engine
            state["engine_error"] = ""
            state["engine_enabled"] = True
            pending_evals.clear()
            for p in range(0, len(board.move_stack) + 1):
                if p < len(eval_history) and eval_history[p] is None:
                    request_eval(p)
        else:
            engine.set_options({"Threads": threads, "Hash": hash_mb})
            if engine2 is not None:
                engine2.set_options({"Threads": threads, "Hash": hash_mb})
        state["engine_name"] = engine_display_name(engine_path)
        engine_threads_setting = threads
        engine_hash_setting = hash_mb
        engine_path_setting = st["path"] or None
        # фон: применяем сразу (дефолтный assets/bg.png не трогаем)
        new_bg = bg_path or None
        if new_bg != bg_path_setting:
            bg_path_setting = new_bg
            load_bg_image()
        # Discord RPC
        discord_rpc_enabled = rpc_on
        discord_app_id_setting = None if rpc_app_id == DISCORD_APP_ID_DEFAULT else rpc_app_id
        if discord_rpc is not None:
            discord_rpc.set_enabled(rpc_on, app_id=rpc_app_id)
        save_settings()
        set_toast(
            f"Настройки сохранены · движок: {engine_display_name(engine_path)}",
            (130, 220, 140), 3.5,
        )
        settings_open = None

    def settings_handle_event(event):
        nonlocal settings_open
        if settings_open is None:
            return
        L = engine_settings_layout()
        st = settings_open
        if event.type == pygame.KEYDOWN:
            if st.get("editing") == "rpc_app_id":
                if event.key == pygame.K_ESCAPE:
                    st["editing"] = None
                elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                    st["editing"] = None
                elif event.key == pygame.K_BACKSPACE:
                    st["discord_app_id"] = str(st.get("discord_app_id") or "")[:-1]
                else:
                    ch = getattr(event, "unicode", "") or ""
                    if ch.isdigit() and len(str(st.get("discord_app_id") or "")) < 30:
                        st["discord_app_id"] = str(st.get("discord_app_id") or "") + ch
                return
            if event.key == pygame.K_ESCAPE:
                settings_open = None
            elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                apply_engine_settings()
            return
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            pos = event.pos
            if L["close"].collidepoint(pos):
                settings_open = None
            elif L["apply"].collidepoint(pos):
                apply_engine_settings()
            elif L["choose"].collidepoint(pos):
                if not IS_ANDROID:
                    choose_engine_file()
            elif L["reset_path"].collidepoint(pos) and not IS_ANDROID:
                st["path"] = ""
                st["error"] = ""
                st["info"] = "Будет использован встроенный Stockfish"
            elif L["bg_choose"].collidepoint(pos):
                choose_bg_file()
            elif L["bg_reset"].collidepoint(pos):
                st["bg_path"] = ""
                st["error"] = ""
                st["info"] = "Будет возвращён мой фон по умолчанию"
            elif not IS_ANDROID and L["rpc_toggle"].collidepoint(pos):
                st["discord_rpc"] = not bool(st.get("discord_rpc", True))
                st["error"] = ""
            elif not IS_ANDROID and L["rpc_id"].collidepoint(pos):
                st["editing"] = "rpc_app_id"
                st["error"] = ""
            elif L["threads_hit"].collidepoint(pos):
                st["dragging"] = "threads"
                st["editing"] = None
                st["threads"] = slider_value_from_x(L["threads_track"], pos[0], 1, ENGINE_THREADS_MAX, 1)
                st["error"] = ""
                st["info"] = ""
            elif L["hash_hit"].collidepoint(pos):
                st["dragging"] = "hash"
                st["editing"] = None
                st["hash_mb"] = slider_value_from_x(L["hash_track"], pos[0], ENGINE_HASH_MIN, ENGINE_HASH_MAX, 16)
                st["error"] = ""
                st["info"] = ""
            else:
                st["editing"] = None
        elif event.type == pygame.MOUSEMOTION and st.get("dragging"):
            pos = event.pos
            if st["dragging"] == "threads":
                st["threads"] = slider_value_from_x(L["threads_track"], pos[0], 1, ENGINE_THREADS_MAX, 1)
            elif st["dragging"] == "hash":
                st["hash_mb"] = slider_value_from_x(L["hash_track"], pos[0], ENGINE_HASH_MIN, ENGINE_HASH_MAX, 16)
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            st["dragging"] = None
    # --- Угадай Эло (G) ---

    def close_guess():
        nonlocal guess
        global FLIPPED
        if guess is None:
            return
        guess = None
        FLIPPED = guess_prev_flipped
        if engine is not None:
            # Догружаем оценки основной партии, приостановленные на время режима
            for p in range(len(eval_history)):
                if eval_history[p] is None:
                    request_eval(p)

    def start_guess_fetch():
        nonlocal guess_token
        if guess is None:
            return
        guess_token += 1
        token = guess_token
        guess["token"] = token
        guess["status"] = "loading"
        guess["error"] = ""
        guess["note"] = ""
        guess["result"] = None
        guess["answer"] = ""
        guess["boards"] = []
        guess["moves"] = []
        guess["sans"] = []
        guess["stack_board"] = None
        guess["start_fen"] = None
        guess["eval_history"] = []
        guess["move_quality"] = []
        guess["eval_meta"] = {}
        guess["eval_wait"] = None
        guess["eval_broken"] = False
        guess["eval_enabled"] = False
        guess["ply"] = 0
        guess["autoplay"] = False
        guess["avatar"] = None
        guess["data"] = None

        def worker():
            try:
                data = fetch_random_chesscom_game()
                guess_queue.put((token, data, None))
            except Exception as exc:
                guess_queue.put((token, None, str(exc) or exc.__class__.__name__))

        threading.Thread(target=worker, daemon=True).start()

    def open_guess():
        nonlocal guess, guess_prev_flipped, help_open, editor, settings_open
        nonlocal selected, drag_from, drag_moved, pending_promotion, text_input
        global FLIPPED
        if guess is not None:
            return
        guess_prev_flipped = FLIPPED
        guess = new_guess_state()
        help_open = False
        editor = None
        settings_open = None
        text_input = None
        selected = None
        drag_from = None
        drag_moved = False
        pending_promotion = None
        pending_evals.clear()
        start_guess_fetch()

    def update_guess(now):
        nonlocal guess
        global FLIPPED
        if guess is None:
            return
        while True:
            try:
                token, data, err = guess_queue.get_nowait()
            except queue.Empty:
                break
            if token != guess.get("token"):
                continue
            if err is not None or data is None:
                guess["status"] = "error"
                guess["error"] = err or "Неизвестная ошибка"
                continue
            try:
                apply_guess_data(guess, data)
            except Exception as exc:
                guess["status"] = "error"
                guess["error"] = str(exc) or "Не удалось разобрать партию"
                continue
            FLIPPED = guess.get("target_side") == "black"
            guess["last_step"] = now
        boards = guess.get("boards") or []
        if not boards:
            guess["eval_enabled"] = False
            return
        # --- Оценка позиций и качество ходов партии (Stockfish в фоне) ---
        guess["eval_enabled"] = engine is not None and not guess.get("eval_broken")
        if engine is not None:
            ev = guess.get("eval_history")
            if not isinstance(ev, list) or len(ev) != len(boards):
                ev = [None] * len(boards)
                guess["eval_history"] = ev
                guess["move_quality"] = [None] * max(0, len(boards) - 1)
                guess["eval_meta"] = {}
                guess["eval_wait"] = None
                guess["eval_broken"] = False
            meta_all = guess["eval_meta"]
            wait = guess.get("eval_wait")
            for req_id, payload, err in engine.poll_eval():
                if wait is None or req_id != wait[0]:
                    continue
                target_ply = wait[1]
                guess["eval_wait"] = None
                wait = None
                if err is not None or payload is None:
                    guess["eval_broken"] = True
                    continue
                cp = score_to_cp(payload.get("score"))
                if cp is None or not (0 <= target_ply < len(ev)):
                    guess["eval_broken"] = True
                    continue
                ev[target_ply] = cp
                gap = None
                second = payload.get("second")
                if second is not None:
                    second_cp = score_to_cp(second)
                    if second_cp is not None:
                        gap = (cp - second_cp) if target_ply % 2 == 0 else (second_cp - cp)
                        gap = max(0.0, gap)
                meta_all[target_ply] = {
                    "best": payload.get("best"), "gap": gap,
                    "lines": payload.get("lines") or [],
                }
                classify_guess_ply(guess, target_ply)
                classify_guess_ply(guess, target_ply + 1)
                cur_ply = max(0, min(int(guess.get("ply", 0)), len(boards) - 1))
                if target_ply == cur_ply:
                    # Оценка показанной позиции готова — отсчитываем паузу от неё
                    guess["last_step"] = now
        cur_ply = max(0, min(int(guess.get("ply", 0)), len(boards) - 1))
        if engine is not None and not guess.get("eval_broken") and guess.get("eval_wait") is None:
            ev = guess.get("eval_history") or []
            target = None
            for cand in (cur_ply, cur_ply - 1, cur_ply + 1):
                if 0 <= cand < len(ev) and ev[cand] is None:
                    target = cand
                    break
            if target is not None:
                req_id = engine.request_eval(boards[target])
                guess["eval_wait"] = (req_id, target)
        # --- Автопрокрутка: включена по умолчанию, ждёт оценку позиции ---
        if guess.get("autoplay") and guess.get("status") in ("ready", "answered"):
            ev = guess.get("eval_history") or []
            ev_ready = (
                engine is None or guess.get("eval_broken")
                or (0 <= cur_ply < len(ev) and ev[cur_ply] is not None)
            )
            last_step = guess.get("last_step", 0.0)
            if cur_ply >= len(boards) - 1:
                if ev_ready and now - last_step >= GUESS_AUTOPLAY_END_PAUSE:
                    guess["ply"] = 0
                    guess["last_step"] = now
            elif ev_ready and now - last_step >= GUESS_AUTOPLAY_STEP:
                guess["ply"] = cur_ply + 1
                guess["last_step"] = now

    def guess_nav(ply):
        boards = guess.get("boards") or []
        if not boards:
            return
        guess["ply"] = max(0, min(int(ply), len(boards) - 1))
        guess["last_step"] = time.time()

    def guess_handle_event(event):
        nonlocal guess
        if guess is None:
            return
        if event.type == pygame.KEYDOWN:
            key = event.key
            uni = getattr(event, "unicode", "") or ""
            status = guess.get("status")
            if key in (pygame.K_ESCAPE, pygame.K_g):
                close_guess()
                return
            if status in ("ready", "answered"):
                if key == pygame.K_BACKSPACE:
                    guess["answer"] = guess.get("answer", "")[:-1]
                    guess["note"] = ""
                elif key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                    if status == "ready":
                        guess_check_answer(guess)
                    else:
                        start_guess_fetch()
                elif uni.isdigit() and len(guess.get("answer", "")) < 4:
                    if status == "ready":
                        guess["answer"] = guess.get("answer", "") + uni
                        guess["note"] = ""
                elif key == pygame.K_LEFT:
                    guess_nav(guess.get("ply", 0) - 1)
                elif key == pygame.K_RIGHT:
                    guess_nav(guess.get("ply", 0) + 1)
                elif key == pygame.K_SPACE:
                    guess["autoplay"] = not guess.get("autoplay")
                    guess["last_step"] = time.time()
                elif key == pygame.K_n:
                    start_guess_fetch()
            elif status == "error":
                if key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_n):
                    start_guess_fetch()
            return
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            pos = event.pos
            L = guess_layout()
            status = guess.get("status")
            if IS_ANDROID and status == "ready":
                KL = guess_keypad_layout()
                hit = next((k for k in GUESS_KEYPAD_KEYS if KL[k].collidepoint(pos)), None)
                if hit == "ok":
                    guess_check_answer(guess)
                    return
                if hit == "back":
                    guess["answer"] = guess.get("answer", "")[:-1]
                    guess["note"] = ""
                    return
                if hit is not None:
                    if len(guess.get("answer", "")) < 4:
                        guess["answer"] = guess.get("answer", "") + hit
                        guess["note"] = ""
                    return
            if L["exit"].collidepoint(pos):
                close_guess()
                return
            if L["next"].collidepoint(pos):
                if status in ("error", "ready", "answered"):
                    start_guess_fetch()
                return
            if status in ("ready", "answered"):
                boards = guess.get("boards") or []
                if L["prev"].collidepoint(pos):
                    guess_nav(guess.get("ply", 0) - 1)
                elif L["next_move"].collidepoint(pos):
                    guess_nav(guess.get("ply", 0) + 1)
                elif L["first"].collidepoint(pos):
                    guess_nav(0)
                elif L["last"].collidepoint(pos):
                    guess_nav(max(0, len(boards) - 1))
                elif L["play"].collidepoint(pos):
                    guess["autoplay"] = not guess.get("autoplay")
                    guess["last_step"] = time.time()
                elif L["check"].collidepoint(pos) and status == "ready":
                    guess_check_answer(guess)

    def do_export(fen=False):
        if fen:
            text = export_fen(board)
            name = "FEN"
        else:
            if not board.move_stack:
                set_toast("В партии пока нет ходов — нечего экспортировать", (255, 200, 90), 3.0)
                return
            if duel:
                white_name, black_name = "Stockfish", "Stockfish"
            elif engine is None or not state["engine_enabled"]:
                white_name, black_name = "Игрок 1", "Игрок 2"
            else:
                cur_bot = state.get("bot") or BOT_DEFAULT
                if cur_bot.get("id") != DEFAULT_BOT_ID:
                    eng_name = f"{cur_bot.get('name') or 'Бот'} (Эло {cur_bot.get('elo', 0)})"
                else:
                    eng_name = f"Stockfish (сила {engine.skill})"
                if player_color == chess.WHITE:
                    white_name, black_name = "Игрок", eng_name
                else:
                    white_name, black_name = eng_name, "Игрок"
            tc_name = None if clock["base"] is None else f"{clock['base']}+{clock['inc']}"
            if board.is_game_over():
                result = board.result()
            elif flag == "w":
                result = "1-0"
            elif flag == "b":
                result = "0-1"
            else:
                result = None
            text = export_pgn(board, white_name, black_name, tc_name, result)
            name = "PGN"
        if copy_to_clipboard(text):
            set_toast(f"{name} скопирован в буфер обмена", (130, 220, 140), 3.5)
        else:
            fname = "chessan_last." + ("fen" if fen else "pgn")
            if IS_ANDROID:
                out_dir = os.environ.get("ANDROID_PRIVATE") or os.path.dirname(SETTINGS_PATH) or app_dir()
            else:
                out_dir = os.path.dirname(os.path.abspath(__file__))
            path = os.path.join(out_dir, fname)
            try:
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(text + "\n")
                set_toast(f"Не удалось скопировать — сохранено в {fname}", (255, 200, 90), 4.0)
            except Exception as exc:
                set_toast(f"Ошибка экспорта: {exc}", (255, 110, 100), 4.0)

    # --- Режим «Исправить ошибки» ---

    def prep_train_item():
        if train is None:
            return
        ply_tr = train["plies"][train["i"]]
        base_ply = ply_tr - 1
        meta = eval_meta.get(base_ply) or {}
        base_board = board_after_plies(board.move_stack, base_ply, START_FEN)
        best_uci = meta.get("best")
        san_best = None
        if best_uci:
            try:
                mv = chess.Move.from_uci(best_uci)
                if mv in base_board.legal_moves:
                    san_best = display_san(base_board.san(mv))
            except Exception:
                pass
        train["best_san"] = san_best

    def train_acceptable(base_ply, base_board):
        meta = eval_meta.get(base_ply) or {}
        ucis = set()
        lines = meta.get("lines") or []
        if lines:
            best_cp = lines[0].get("cp")
            for ln in lines:
                if (ln.get("uci") and best_cp is not None and ln.get("cp") is not None
                        and abs(ln["cp"] - best_cp) <= 15):
                    ucis.add(ln["uci"][0])
        if meta.get("best"):
            ucis.add(meta["best"])
        return ucis

    def start_training():
        nonlocal train, selected, drag_from, drag_moved, pending_promotion, hint, tab, view_ply
        if engine is None:
            set_toast("Для разбора ошибок нужен Stockfish", (255, 200, 90), 3.0)
            return
        if train is not None:
            exit_train()
            return
        total = len(board.move_stack)
        plies = []
        human_only = state["engine_enabled"] and not duel
        for ply in range(1, total + 1):
            q = move_quality[ply - 1] if ply - 1 < len(move_quality) else None
            if q not in ("mistake", "blunder", "miss"):
                continue
            mover_is_white = (ply % 2 == 1)
            if human_only and mover_is_white != (player_color == chess.WHITE):
                continue
            meta = eval_meta.get(ply - 1) or {}
            if not meta.get("best"):
                continue
            plies.append(ply)
        if not plies:
            if total > 0 and any(q is None for q in move_quality):
                set_toast("Оценка ходов ещё идёт — попробуй через пару секунд", (255, 200, 90), 3.0)
            else:
                set_toast("Ошибок не найдено — отличная партия!", (130, 220, 140), 3.5)
            return
        train = {
            "plies": plies, "i": 0, "solved": False, "wrong": None, "trial": None,
            "attempts": 0, "best_san": None,
        }
        selected = None
        drag_from = None
        drag_moved = False
        pending_promotion = None
        clear_premoves()
        hint = False
        tab = "lines"
        view_ply = None
        clear_annotations()
        prep_train_item()
        set_toast(f"Исправление ошибок: {len(plies)} — найди лучший ход", (255, 221, 51), 4.0)

    def train_attempt(from_sq, to_sq):
        nonlocal selected, drag_from, drag_moved
        if train is None or train.get("solved"):
            return False
        if train.get("wrong") is not None:
            train["wrong"] = None
            train["trial"] = None
        ply_tr = train["plies"][train["i"]]
        base_ply = ply_tr - 1
        base_board = board_after_plies(board.move_stack, base_ply, START_FEN)
        candidates = legal_moves_between(base_board, from_sq, to_sq)
        if not candidates:
            return False
        move = next((m for m in candidates if m.promotion == chess.QUEEN), candidates[0])
        selected = None
        drag_from = None
        drag_moved = False
        if move.uci() in train_acceptable(base_ply, base_board):
            train["solved"] = True
            train["wrong"] = None
            train["trial"] = move
            prep_train_item()
            play_sound("capture" if base_board.is_capture(move) else "move")
            set_toast("Верно! Это лучший ход", (130, 220, 140), 2.5)
        else:
            train["wrong"] = move
            train["trial"] = move
            train["attempts"] += 1
            play_sound("move")
            set_toast("Не лучший ход — попробуй ещё", (255, 150, 110), 2.0)
        return True

    def train_advance():
        nonlocal train, selected, drag_from, drag_moved
        if train is None:
            return
        train["i"] += 1
        train["solved"] = False
        train["wrong"] = None
        train["trial"] = None
        train["attempts"] = 0
        selected = None
        drag_from = None
        drag_moved = False
        if train["i"] >= len(train["plies"]):
            train = None
            set_toast("Разбор завершён! Отличная работа.", (130, 220, 140), 4.0)
            return
        prep_train_item()

    def exit_train():
        nonlocal train, selected, drag_from, drag_moved
        if train is None:
            return
        train = None
        selected = None
        drag_from = None
        drag_moved = False
        set_toast("Выход из режима исправления", (160, 164, 188), 2.0)

    # --- Боты-соперники (N) ---

    def select_bot(bot):
        """Назначает бота-соперника: сила/время хода движка, новая партия, сохранение."""
        nonlocal duel, engine2, duel_next_move_at, selected, drag_from, drag_moved
        nonlocal pending_promotion, bots_open
        global bot_id_setting
        if bot is None:
            return False
        if engine is None:
            set_toast("Бот недоступен: движок не найден — O: настройки", (255, 200, 90), 3.0)
            return False
        if duel:
            duel = False
            state["duel"] = False
            if engine2 is not None:
                engine2.cancel()
        if train is not None:
            exit_train()
        engine.set_skill(bot["skill"])
        engine.set_movetime(bot["movetime"])
        if engine2 is not None:
            engine2.set_skill(bot["skill"])
            engine2.set_movetime(bot["movetime"])
        state["engine_enabled"] = True
        state["engine_error"] = ""
        state["bot"] = bot
        bot_id_setting = bot["id"] if bot["id"] != DEFAULT_BOT_ID else None
        selected = None
        drag_from = None
        drag_moved = False
        pending_promotion = None
        bots_open = False
        save_settings()
        new_game()
        set_toast(
            f"Соперник: {bot['name']} · Эло {bot['elo']} · {bot['style']}",
            (255, 221, 51), 3.5,
        )
        return True

    def open_bots():
        nonlocal bots_open, help_open, text_input
        if bots_open:
            return
        bots_open = True
        help_open = False
        text_input = None

    def bots_handle_event(event):
        nonlocal bots_open
        if not bots_open:
            return
        if event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_ESCAPE, pygame.K_n):
                bots_open = False
            return
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            pos = event.pos
            L = bots_layout()
            if L["close"].collidepoint(pos) or not L["box"].collidepoint(pos):
                bots_open = False
                return
            for rect, bot in L["cards"]:
                if rect.collidepoint(pos):
                    select_bot(bot)
                    return

    # --- Обновления: проверка, загрузка, установка (фоновые потоки + главный цикл) ---

    def open_update_center():
        nonlocal update_center_open
        if update_center_open:
            return
        if (bots_open or settings_open is not None or editor is not None or guess is not None
                or help_open or text_input is not None or pending_promotion is not None):
            return
        update_center_open = True
        if update_state.get("status") == "idle" and not update_check_busy:
            start_update_check(manual=False)

    def close_update_center():
        nonlocal update_center_open
        update_center_open = False

    def reset_update_download():
        update_state.update({
            "bytes": 0, "total": 0, "progress": 0.0,
            "download_path": "", "download_id": None,
        })

    def start_update_check(manual=False):
        nonlocal update_check_busy, update_check_manual
        if update_check_busy:
            if manual:
                set_toast("Проверка обновлений уже идёт…", (160, 164, 188), 2.0)
            return
        if update_state.get("status") in ("downloading", "installing"):
            return
        update_check_busy = True
        update_check_manual = bool(manual)
        update_state["status"] = "checking"
        update_state["error"] = ""
        android_mode = IS_ANDROID

        def worker():
            try:
                res = check_for_update(android=android_mode)
            except Exception as exc:
                res = {"ok": False, "available": False, "error": f"Ошибка проверки: {str(exc)[:80]}"}
            update_events.put(("check_done", res, bool(manual)))

        try:
            threading.Thread(target=worker, name="ChessAnUpdateCheck", daemon=True).start()
        except Exception as exc:
            update_check_busy = False
            update_check_manual = False
            update_state["status"] = "error"
            update_state["error"] = f"Не удалось запустить проверку: {str(exc)[:60]}"
            update_state["last_checked"] = time.time()

    def apply_update_check_result(res, manual):
        nonlocal update_check_busy, update_check_manual, update_download_busy
        update_check_busy = False
        update_check_manual = False
        update_state["last_checked"] = time.time()
        if not isinstance(res, dict) or not res.get("ok"):
            err = (res or {}).get("error") if isinstance(res, dict) else None
            update_state["status"] = "error"
            update_state["error"] = err or "Не удалось проверить обновления"
            update_state["available"] = False
            if manual:
                set_toast(update_state["error"], (255, 150, 110), 3.5)
            return
        available = bool(res.get("available"))
        version = res.get("version") or ""
        asset = res.get("asset") if isinstance(res.get("asset"), dict) else None
        old_version = update_state.get("latest") or ""
        old_url = ((update_state.get("asset") or {}).get("url") or "")
        new_url = ((asset or {}).get("url") or "")
        local_path = update_state.get("download_path") or ""
        already_local = bool(local_path and os.path.isfile(local_path))
        old_download_id = update_state.get("download_id")
        same_offer = old_version == version and old_url == new_url and (already_local or bool(old_download_id))
        update_state.update({
            "repo": res.get("repo") or update_repo_slug(),
            "latest": version,
            "tag": res.get("tag") or "",
            "name": res.get("name") or "",
            "body": res.get("body") or "",
            "html_url": res.get("html_url") or "",
            "published_at": res.get("published_at") or "",
            "asset": asset,
            "assets": res.get("assets") or [],
            "available": available,
            "error": "",
        })
        if available:
            if version != update_dismissed_version:
                update_state["dismissed"] = False
            if same_offer:
                update_download_busy = False
                update_state["status"] = "downloaded"
                update_state["progress"] = 1.0
                set_toast(
                    f"Обновление ChessAn {version} готово к установке",
                    (255, 221, 51), 5.0,
                )
                return
            # Можно переиспользовать уже скачанный файл из прошлого запуска (Windows/Linux)
            reused_path = ""
            if not IS_ANDROID and asset:
                cand = os.path.join(tempfile.gettempdir(), "ChessAn-Update",
                                    safe_update_filename(asset.get("name") or ""))
                try:
                    cand_size = os.path.getsize(cand) if os.path.isfile(cand) else 0
                    want_size = int(asset.get("size") or 0)
                    if cand_size > 0 and (want_size <= 0 or cand_size == want_size):
                        reused_path = cand
                except OSError:
                    reused_path = ""
            update_download_busy = False
            if old_download_id:
                _android_remove_download(old_download_id)
            reset_update_download()
            if reused_path:
                try:
                    sz = os.path.getsize(reused_path)
                except OSError:
                    sz = 0
                update_state.update({
                    "status": "downloaded", "download_path": reused_path,
                    "bytes": sz, "total": sz, "progress": 1.0,
                })
                set_toast(f"Обновление ChessAn {version} готово к установке", (255, 221, 51), 5.0)
            else:
                update_state["status"] = "available"
                set_toast(f"Доступно обновление ChessAn {version}", (255, 221, 51), 6.0)
        else:
            update_download_busy = False
            if old_download_id:
                _android_remove_download(old_download_id)
            reset_update_download()
            update_state["status"] = "latest"
            update_state["dismissed"] = False
            if manual:
                set_toast(f"У вас последняя версия ChessAn {APP_VERSION}", (130, 220, 140), 3.5)

    def update_open_release():
        url = update_state.get("html_url") or f"https://github.com/{update_repo_slug()}/releases/latest"
        ok, err = open_external_url(url)
        if not ok:
            update_state["error"] = err
            set_toast(err, (255, 150, 110), 3.5)
        else:
            set_toast("Релиз открыт в браузере", (160, 164, 188), 2.0)

    def update_begin_download():
        nonlocal update_download_busy, update_android_last_poll, update_android_perm_prompted
        asset = update_state.get("asset")
        if not update_state.get("available") or not isinstance(asset, dict) or not asset.get("url"):
            update_open_release()
            return
        status = update_state.get("status") or ""
        if status in ("checking", "downloading", "installing"):
            return
        url = str(asset.get("url") or "")
        name = asset.get("name") or "ChessAn-update.bin"
        version = update_state.get("latest") or ""
        if not re.match(r"^https?://", url, re.I):
            update_state["error"] = "В релизе указана некорректная ссылка на файл"
            set_toast(update_state["error"], (255, 150, 110), 3.5)
            return
        update_state["error"] = ""
        if IS_ANDROID:
            total_hint = int(asset.get("size") or 0)
            download_id, err = _android_enqueue_update_download(url, name, version, total_hint)
            if not download_id:
                update_state["status"] = "available"
                update_state["error"] = err or "Не удалось начать загрузку APK"
                set_toast(update_state["error"], (255, 150, 110), 3.5)
                return
            update_download_busy = True
            update_android_last_poll = 0.0
            update_android_perm_prompted = False
            update_state.update({
                "status": "downloading", "download_id": int(download_id),
                "bytes": 0, "total": total_hint, "progress": 0.0,
                "download_path": "", "error": "",
            })
            set_toast(f"Загрузка обновления ChessAn {version}…", (130, 200, 255), 3.0)
            return
        # Windows/Linux: качаем в фоне во временную папку, затем устанавливаем
        update_download_busy = True
        update_state.update({
            "status": "downloading", "download_id": None, "bytes": 0,
            "total": int(asset.get("size") or 0), "progress": 0.0,
            "download_path": "", "error": "",
        })
        dest_dir = os.path.join(tempfile.gettempdir(), "ChessAn-Update")
        dest_path = os.path.join(dest_dir, safe_update_filename(name))

        def worker():
            try:
                def on_progress(done, total):
                    update_events.put(("download_progress", int(done), int(total)))
                path = download_update_file(url, dest_path, progress_cb=on_progress)
                update_events.put(("download_done", path, name))
            except Exception as exc:
                update_events.put(("download_error", str(exc) or exc.__class__.__name__))

        try:
            threading.Thread(target=worker, name="ChessAnUpdateDownload", daemon=True).start()
        except Exception as exc:
            update_download_busy = False
            update_state["status"] = "available"
            update_state["error"] = f"Не удалось запустить загрузку: {str(exc)[:70]}"
            set_toast(update_state["error"], (255, 150, 110), 3.5)

    def _android_update_fail(msg, download_id=None):
        nonlocal update_download_busy
        update_download_busy = False
        if download_id is not None:
            _android_remove_download(download_id)
        update_state.update({
            "status": "available",
            "error": msg or "Не удалось скачать APK",
            "bytes": 0, "progress": 0.0, "download_id": None,
        })
        set_toast(update_state["error"], (255, 150, 110), 4.0)

    def _android_update_open_installer():
        download_id = update_state.get("download_id")
        if not download_id:
            update_state.update({"status": "available", "error": "APK не найден — скачай обновление ещё раз"})
            set_toast(update_state["error"], (255, 150, 110), 4.0)
            return False
        ok, err = _android_install_apk(download_id)
        if ok:
            update_state["status"] = "awaiting_install"
            update_state["error"] = ""
            set_toast("Открыт установщик Android — подтверди установку", (130, 220, 140), 4.0)
            return True
        update_state["status"] = "downloaded"
        update_state["error"] = err or "Не удалось открыть установщик APK"
        set_toast(update_state["error"], (255, 150, 110), 4.0)
        return False

    def install_downloaded_update(auto=False):
        nonlocal running, update_android_last_poll
        status = update_state.get("status") or ""
        if not update_state.get("available") or status in (
                "idle", "checking", "latest", "error", "available", "downloading", "installing"):
            return
        if IS_ANDROID:
            if status == "awaiting_install":
                _android_update_open_installer()
                return
            if not _android_install_permission_granted():
                update_android_last_poll = 0.0
                if status != "need_permission" or not auto:
                    ok, err = _android_open_install_permission_settings()
                    if not ok:
                        update_state["status"] = "downloaded"
                        update_state["error"] = err or "Не удалось открыть настройки разрешения"
                        set_toast(update_state["error"], (255, 150, 110), 4.0)
                        return
                update_state["status"] = "need_permission"
                update_state["error"] = ""
                if auto:
                    set_toast("Разреши установку обновлений для ChessAn", (255, 200, 90), 4.5)
                return
            update_state["status"] = "downloaded"
            update_state["error"] = ""
            _android_update_open_installer()
            return
        # Windows/Linux: запускаем отложенный установщик и выходим
        path = update_state.get("download_path") or ""
        asset = update_state.get("asset") or {}
        if not path or not os.path.isfile(path):
            update_state.update({
                "status": "available", "error": "Файл обновления не найден — скачай его ещё раз",
                "bytes": 0, "progress": 0.0, "download_path": "",
            })
            set_toast(update_state["error"], (255, 150, 110), 3.5)
            return
        if not windows_update_supported():
            update_state["error"] = (
                f"Файл скачан: {path}. Автоустановка доступна только в собранной Windows-версии ChessAn.exe."
            )
            update_state["status"] = "downloaded"
            if auto:
                set_toast("Файл обновления скачан (автоустановка — в ChessAn.exe)", (255, 200, 90), 4.5)
            return
        ok, err = launch_windows_update(path, asset.get("name") or os.path.basename(path))
        if ok:
            update_state["status"] = "installing"
            update_state["error"] = ""
            running = False
        else:
            update_state["status"] = "downloaded"
            update_state["error"] = err or "Не удалось запустить установщик"
            set_toast(update_state["error"], (255, 150, 110), 4.0)

    def _android_update_tick(now):
        nonlocal update_download_busy, update_android_last_poll
        if not IS_ANDROID:
            return
        status = update_state.get("status") or ""
        download_id = update_state.get("download_id")
        if not download_id:
            return
        if status == "downloading":
            if now - update_android_last_poll < 0.4:
                return
            update_android_last_poll = now
            info = _android_query_download(download_id)
            if not isinstance(info, dict):
                _android_update_fail("Загрузка APK пропала из системы — попробуй ещё раз", download_id)
                return
            dl = info.get("status") or ""
            if dl == "error":
                _android_update_fail(info.get("error") or "Служба загрузок Android недоступна", download_id)
                return
            done = max(0, int(info.get("bytes") or 0))
            total = int(info.get("total") or 0)
            update_state["bytes"] = done
            if total > 0:
                update_state["total"] = total
            cur_total = int(update_state.get("total") or 0)
            update_state["progress"] = min(1.0, done / float(cur_total)) if cur_total > 0 else 0.0
            if dl == "successful":
                final_total = max(cur_total, done)
                update_state.update({
                    "bytes": final_total, "total": final_total,
                    "progress": 1.0, "status": "downloaded", "error": "",
                })
                update_download_busy = False
                set_toast(
                    f"Обновление ChessAn {update_state.get('latest') or ''} скачано",
                    (130, 220, 140), 3.5,
                )
                install_downloaded_update(auto=True)
            elif dl == "failed":
                _android_update_fail(android_download_error_text(info.get("reason") or 0), download_id)
            elif dl == "paused":
                msg = "Загрузка APK приостановлена — проверь сеть"
                if update_state.get("error") != msg:
                    update_state["error"] = msg
            elif dl in ("pending", "running"):
                if update_state.get("error"):
                    update_state["error"] = ""
            return
        if status == "need_permission":
            if now - update_android_last_poll < 0.6:
                return
            update_android_last_poll = now
            if _android_install_permission_granted():
                update_state["status"] = "downloaded"
                update_state["error"] = ""
                _android_update_open_installer()

    def update_primary_action():
        status = update_state.get("status") or "idle"
        if not update_action_enabled(update_state):
            return
        if status in ("downloaded", "need_permission", "awaiting_install"):
            install_downloaded_update(auto=False)
            return
        if status == "available" and update_state.get("available"):
            if update_state.get("asset"):
                update_begin_download()
            else:
                update_open_release()
            return
        if status in ("error", "latest", "idle"):
            start_update_check(manual=True)

    def dismiss_update_banner():
        nonlocal update_dismissed_version
        update_dismissed_version = update_state.get("latest") or ""
        update_state["dismissed"] = True

    def update_banner_shown():
        """Баннер обновления виден только поверх обычного экрана (не под оверлеями)."""
        if not update_banner_visible(update_state):
            return False
        return (
            editor is None and settings_open is None and not bots_open and not help_open
            and text_input is None and pending_promotion is None and train is None
            and not update_center_open
        )

    def handle_update_banner_click(pos):
        if not update_banner_shown():
            return False
        BL = update_banner_layout()
        if BL["close"].collidepoint(pos):
            dismiss_update_banner()
            return True
        if BL["action"].collidepoint(pos):
            update_primary_action()
            return True
        if BL["rect"].collidepoint(pos):
            open_update_center()
            return True
        return False

    def update_handle_event(event):
        nonlocal update_center_open
        if not update_center_open:
            return
        if event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_ESCAPE, pygame.K_F3):
                update_center_open = False
            elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                update_primary_action()
            elif event.key == pygame.K_F5:
                if update_check_enabled(update_state):
                    start_update_check(manual=True)
                else:
                    set_toast("Дождись завершения текущей операции", (160, 164, 188), 2.0)
            return
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            pos = event.pos
            L = update_overlay_layout()
            if L["close"].collidepoint(pos) or not L["box"].collidepoint(pos):
                update_center_open = False
                return
            if L["action"].collidepoint(pos):
                update_primary_action()
            elif L["release"].collidepoint(pos):
                if update_state.get("html_url"):
                    update_open_release()
            elif L["check"].collidepoint(pos):
                if update_check_enabled(update_state):
                    start_update_check(manual=True)
                else:
                    set_toast("Дождись завершения текущей операции", (160, 164, 188), 2.0)

    request_eval(0)  # оценка начальной позиции
    if not update_check_disabled():
        start_update_check(manual=False)
    running = True
    ime_active = False                  # Android: открыта ли экранная клавиатура (IME)
    BACK_KEY = getattr(pygame, "K_AC_BACK", 0)
    while running:
        mouse_pos = pygame.mouse.get_pos()
        now = time.time()

        # --- События ---
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
                break

            # Android: системная кнопка «Назад» = Esc для открытых окон, а в игре — выход
            if (IS_ANDROID and BACK_KEY and event.type == pygame.KEYDOWN
                    and getattr(event, "key", None) == BACK_KEY):
                anything_open = (
                    bots_open or settings_open is not None or editor is not None
                    or guess is not None or help_open or text_input is not None
                    or pending_promotion is not None or train is not None
                    or view_ply is not None or selected is not None or bool(premove_queue)
                    or update_center_open
                )
                if not anything_open:
                    running = False
                    break
                ev_data = dict(event.dict)
                ev_data.pop("type", None)
                ev_data["key"] = pygame.K_ESCAPE
                ev_data["unicode"] = ""
                event = pygame.event.Event(pygame.KEYDOWN, ev_data)

            # Android: текст из экранной клавиатуры (IME) приходит событиями TEXTINPUT
            if event.type == pygame.TEXTINPUT:
                if IS_ANDROID and text_input is not None:
                    chunk = getattr(event, "text", "") or ""
                    chunk = "".join(ch for ch in chunk if ch.isprintable() and ch not in "\r\n\t")
                    if chunk and len(text_input["text"]) < 6000:
                        text_input["text"] = (text_input["text"] + chunk)[:6000]
                        text_input["error"] = ""
                continue

            # Окно «Обновления» (F3 / бейдж / кнопка на Android): модальный оверлей
            if update_center_open:
                update_handle_event(event)
                continue

            if event.type == pygame.KEYDOWN:
                ev_uni = getattr(event, "unicode", "") or ""
                ev_mod = getattr(event, "mod", 0) or 0
                # Ctrl+V в любом месте окна: если в буфере FEN или PGN — сразу открыть
                if (event.key == pygame.K_v and (ev_mod & pygame.KMOD_CTRL)
                        and text_input is None):
                    smart_paste()
                    continue
                if bots_open:
                    bots_handle_event(event)
                    continue
                if settings_open is not None:
                    settings_handle_event(event)
                    continue
                if editor is not None:
                    editor_handle_event(event)
                    continue
                if guess is not None:
                    guess_handle_event(event)
                    continue
                if help_open:
                    # Справка закрывается любой клавишей (как и кликом мыши)
                    help_open = False
                    continue
                if text_input is not None:
                    if event.key == pygame.K_ESCAPE:
                        text_input = None
                    elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                        submit_import()
                    elif event.key == pygame.K_BACKSPACE:
                        text_input["text"] = text_input["text"][:-1]
                        text_input["error"] = ""
                    elif event.key == pygame.K_v and (ev_mod & pygame.KMOD_CTRL):
                        pasted = paste_from_clipboard()
                        if pasted:
                            pasted = pasted.replace("\r\n", "\n").replace("\r", "\n")
                            text_input["text"] = (text_input["text"] + pasted)[-6000:]
                            text_input["error"] = ""
                        else:
                            text_input["error"] = "Буфер обмена пуст или недоступен"
                    elif not IS_ANDROID and ev_uni and ev_uni.isprintable() and ev_uni not in "\r\n\t":
                        if len(text_input["text"]) < 6000:
                            text_input["text"] += ev_uni
                            text_input["error"] = ""
                    continue
                if pending_promotion is not None:
                    promo = {
                        pygame.K_q: chess.QUEEN,
                        pygame.K_r: chess.ROOK,
                        pygame.K_b: chess.BISHOP,
                        pygame.K_n: chess.KNIGHT,
                    }.get(event.key)
                    if promo is not None:
                        move = next((m for m in pending_promotion if m.promotion == promo), None)
                        if move is not None:
                            choose_move(move)
                    elif event.key == pygame.K_ESCAPE:
                        pending_promotion = None
                    continue
                if event.key == pygame.K_F1 or ev_uni == "?":
                    help_open = True
                    continue
                if event.key == pygame.K_F3:
                    open_update_center()
                    continue
                if event.key == pygame.K_ESCAPE:
                    if train is not None:
                        exit_train()
                    elif view_ply is not None:
                        exit_review()
                    elif premove_queue or selected is not None:
                        had = len(premove_queue)
                        clear_premoves()
                        selected = None
                        drag_from = None
                        drag_moved = False
                        if had:
                            set_toast(
                                "Премув отменён" if had == 1 else "Премувы отменены",
                                (160, 164, 188), 1.5,
                            )
                    continue
                if train is not None:
                    if event.key == pygame.K_RIGHT:
                        train_advance()
                    elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE) and train.get("solved"):
                        train_advance()
                    elif event.key == pygame.K_r:
                        new_game()
                    elif event.key == pygame.K_m:
                        exit_train()
                    continue
                if event.key == pygame.K_LEFT:
                    go_prev()
                elif event.key == pygame.K_RIGHT:
                    go_next()
                elif event.key == pygame.K_TAB:
                    order = ("moves", "review", "lines")
                    set_tab(order[(order.index(tab) + 1) % len(order)])
                elif event.key == pygame.K_r:
                    new_game()
                elif event.key == pygame.K_u:
                    do_undo()
                elif event.key == pygame.K_e:
                    toggle_engine()
                elif event.key == pygame.K_s:
                    toggle_side()
                elif event.key == pygame.K_d:
                    toggle_duel()
                elif event.key == pygame.K_h:
                    toggle_hint()
                elif event.key == pygame.K_f:
                    toggle_flip()
                elif event.key == pygame.K_t:
                    cycle_time()
                elif event.key == pygame.K_b:
                    cycle_theme()
                elif event.key == pygame.K_v:
                    cycle_pieces()
                elif event.key == pygame.K_c:
                    cycle_coords()
                elif event.key == pygame.K_i:
                    open_import()
                elif event.key == pygame.K_p:
                    do_export(fen=bool(ev_mod & pygame.KMOD_SHIFT) or ev_uni == "P")
                elif event.key == pygame.K_m:
                    start_training()
                elif event.key == pygame.K_F2:
                    open_editor()
                elif event.key == pygame.K_o:
                    open_settings()
                elif event.key == pygame.K_g:
                    open_guess()
                elif event.key == pygame.K_n:
                    open_bots()
                continue

            if update_center_open:
                update_handle_event(event)
                continue
            if bots_open:
                bots_handle_event(event)
                continue
            if settings_open is not None:
                settings_handle_event(event)
                continue
            if editor is not None:
                editor_handle_event(event)
                continue
            if guess is not None:
                guess_handle_event(event)
                continue
            if help_open or text_input is not None:
                if event.type == pygame.MOUSEBUTTONDOWN and help_open:
                    help_open = False
                elif (event.type == pygame.MOUSEBUTTONDOWN and event.button == 1
                        and text_input is not None and IS_ANDROID):
                    # Экранные кнопки диалога импорта: «Вставить» / «ОК» / «✕»
                    Lb = input_overlay_layout()
                    pos = event.pos
                    if Lb["cancel"].collidepoint(pos):
                        text_input = None
                    elif Lb["ok"].collidepoint(pos):
                        submit_import()
                    elif Lb["paste"].collidepoint(pos):
                        pasted = paste_from_clipboard()
                        if pasted:
                            pasted = pasted.replace("\r\n", "\n").replace("\r", "\n")
                            text_input["text"] = (text_input["text"] + pasted)[-6000:]
                            text_input["error"] = ""
                        else:
                            text_input["error"] = "Буфер обмена пуст или недоступен"
                continue

            # ПКМ: пометки (подсветка клеток и стрелки)
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 3:
                if pending_promotion is not None:
                    pending_promotion = None
                    right_drag = None
                else:
                    sq = square_at(event.pos)
                    if sq is not None:
                        right_drag = sq

            if event.type == pygame.MOUSEBUTTONUP and event.button == 3:
                if right_drag is not None:
                    start_sq = right_drag
                    right_drag = None
                    end_sq = square_at(event.pos)
                    if end_sq is not None and end_sq != start_sq:
                        toggle_mark(arrows, (start_sq, end_sq))
                    else:
                        toggle_mark(square_marks, start_sq)

            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                pos = event.pos

                # Правая тач-панель (Android): Импорт, Вставить, PGN, FEN, Справка, Тренировка
                if IS_ANDROID:
                    tp = touch_panel_layout()
                    if tp["import"].collidepoint(pos):
                        open_import()
                        continue
                    if tp["paste"].collidepoint(pos):
                        smart_paste()
                        continue
                    if tp["pgn"].collidepoint(pos):
                        do_export(fen=False)
                        continue
                    if tp["fen"].collidepoint(pos):
                        do_export(fen=True)
                        continue
                    if tp["update"].collidepoint(pos):
                        open_update_center()
                        continue
                    if tp["help"].collidepoint(pos):
                        help_open = True
                        continue
                    if tp["train"].collidepoint(pos):
                        start_training()
                        continue

                # Баннер «Доступно обновление» поверх доски: кнопка действия / крестик / открыть центр
                if handle_update_banner_click(pos):
                    continue

                # Выбор фигуры при превращении пешки
                if pending_promotion is not None:
                    chosen = None
                    for piece_type, rect in promotion_buttons():
                        if rect.collidepoint(pos):
                            chosen = next((m for m in pending_promotion if m.promotion == piece_type), None)
                            break
                    if chosen is not None:
                        choose_move(chosen)
                    else:
                        pending_promotion = None
                    continue

                # Кнопки панели
                if buttons["new"].collidepoint(pos):
                    new_game()
                    continue
                if buttons["undo"].collidepoint(pos):
                    do_undo()
                    continue
                if buttons["engine"].collidepoint(pos):
                    toggle_engine()
                    continue
                if buttons["side"].collidepoint(pos):
                    toggle_side()
                    continue
                if buttons["duel"].collidepoint(pos):
                    toggle_duel()
                    continue
                if buttons.get("btn_editor") is not None and buttons["btn_editor"].collidepoint(pos):
                    open_editor()
                    continue
                if buttons.get("btn_guess") is not None and buttons["btn_guess"].collidepoint(pos):
                    open_guess()
                    continue
                if buttons.get("btn_settings") is not None and buttons["btn_settings"].collidepoint(pos):
                    open_settings()
                    continue
                if buttons.get("engine_info") is not None and buttons["engine_info"].collidepoint(pos):
                    open_settings()
                    continue
                if buttons.get("update_badge") is not None and buttons["update_badge"].collidepoint(pos):
                    open_update_center()
                    continue
                if buttons.get("bot_badge") is not None and buttons["bot_badge"].collidepoint(pos):
                    open_bots()
                    continue
                if buttons["prev"].collidepoint(pos):
                    go_prev()
                    continue
                if buttons["next"].collidepoint(pos):
                    go_next()
                    continue
                if duel and engine is not None and engine2 is not None:
                    if buttons["duel_minus_w"].collidepoint(pos):
                        engine.set_skill(engine.skill - 1)
                        continue
                    if buttons["duel_plus_w"].collidepoint(pos):
                        engine.set_skill(engine.skill + 1)
                        continue
                    if buttons["duel_minus_b"].collidepoint(pos):
                        engine2.set_skill(engine2.skill - 1)
                        continue
                    if buttons["duel_plus_b"].collidepoint(pos):
                        engine2.set_skill(engine2.skill + 1)
                        continue
                elif engine is not None and state["engine_enabled"]:
                    if buttons["skill_minus"].collidepoint(pos):
                        engine.set_skill(engine.skill - 1)
                        continue
                    if buttons["skill_plus"].collidepoint(pos):
                        engine.set_skill(engine.skill + 1)
                        continue

                # Вкладки панели
                tab_clicked = False
                for key_t, name_t in (("tab_moves", "moves"), ("tab_review", "review"), ("tab_lines", "lines")):
                    rect_t = buttons.get(key_t)
                    if rect_t is not None and rect_t.collidepoint(pos):
                        if train is None:
                            set_tab(name_t)
                        tab_clicked = True
                        break
                if tab_clicked:
                    continue

                # Кнопки режима исправления ошибок
                if train is not None:
                    if buttons["train_next"].collidepoint(pos):
                        if train.get("solved"):
                            train_advance()
                        continue
                    if buttons["train_skip"].collidepoint(pos):
                        train_advance()
                        continue
                    if buttons["train_exit"].collidepoint(pos):
                        exit_train()
                        continue

                # Кнопка «Исправить ошибки» и клик по графику во вкладке «Обзор»
                if tab == "review" and train is None:
                    tb = buttons.get("train_btn")
                    if tb is not None and tb.collidepoint(pos):
                        start_training()
                        continue
                    graph_rect = buttons.get("graph")
                    total_now = len(board.move_stack)
                    if graph_rect is not None and graph_rect.collidepoint(pos) and total_now > 0:
                        ply_click = graph_ply_at(graph_rect, pos[0], total_now)
                        view_ply = None if ply_click >= total_now else ply_click
                        selected = None
                        drag_from = None
                        drag_moved = False
                        continue

                # Чипы настроек под доской
                if buttons["chip_time"].collidepoint(pos):
                    cycle_time()
                    continue
                if buttons["chip_theme"].collidepoint(pos):
                    cycle_theme()
                    continue
                if buttons["chip_pieces"].collidepoint(pos):
                    cycle_pieces()
                    continue
                if buttons["chip_flip"].collidepoint(pos):
                    toggle_flip()
                    continue
                if buttons["chip_coords"].collidepoint(pos):
                    cycle_coords()
                    continue
                if buttons["chip_hint"].collidepoint(pos):
                    toggle_hint()
                    continue

                # Нажатие на доску
                sq = square_at(pos)
                if sq is None:
                    continue

                # Режим исправления ошибок: ищем лучший ход в показанной позиции
                if train is not None:
                    if train.get("solved"):
                        continue
                    if train.get("wrong") is not None:
                        train["wrong"] = None
                        train["trial"] = None
                    ply_tr = train["plies"][train["i"]]
                    base_board = board_after_plies(board.move_stack, ply_tr - 1, START_FEN)
                    piece = base_board.piece_at(sq)
                    if selected is not None and sq != selected:
                        if legal_moves_between(base_board, selected, sq):
                            train_attempt(selected, sq)
                            continue
                    if piece is not None and piece.color == base_board.turn:
                        selected = sq
                        drag_from = sq
                        drag_moved = False
                        drag_pos = pos
                        drag_press_pos = pos
                        center = square_rect(sq).center
                        drag_offset = (center[0] - pos[0], center[1] - pos[1])
                    else:
                        selected = None
                    continue

                if view_ply is not None:
                    # Клик по доске в режиме просмотра возвращает к текущей позиции
                    # (и сразу позволяет выбрать фигуру, если сейчас ход человека)
                    view_ply = None
                    selected = None
                    drag_from = None
                    drag_moved = False
                if not human_can_move():
                    # Премув: пока ИИ думает, можно запланировать свой ход кликом
                    # или перетаскиванием; несколько ходов — цепочкой.
                    if premove_allowed():
                        side = premove_side()
                        vboard = premove_virtual_board(side)
                        vpiece = vboard.piece_at(sq)
                        if vpiece is not None and vpiece.color == side:
                            if selected == sq:
                                selected = None
                                drag_from = None
                                drag_moved = False
                            else:
                                select_square(sq, pos)
                        elif selected is not None and sq != selected:
                            add_premove(selected, sq)
                        else:
                            selected = None
                    continue
                piece = board.piece_at(sq)

                # Два игрока: сторона, которая сейчас не ходит, тоже может ставить
                # премувы (клик или перетаскивание), а ходящая — играет как обычно.
                if not state["engine_enabled"] and premove_allowed():
                    side = premove_side()
                    vboard = premove_virtual_board(side)
                    sel_piece = board.piece_at(selected) if selected is not None else None
                    normal_sel = sel_piece is not None and sel_piece.color == board.turn
                    vpiece = vboard.piece_at(sq)
                    if normal_sel:
                        if sq != selected:
                            candidates = legal_moves_between(board, selected, sq)
                            if candidates:
                                selected = None
                                if len(candidates) > 1:
                                    pending_promotion = candidates
                                else:
                                    choose_move(candidates[0])
                                continue
                        if piece is not None and piece.color == board.turn:
                            select_square(sq, pos)
                        else:
                            selected = None
                        continue
                    if selected is not None and sq == selected:
                        selected = None
                        drag_from = None
                        drag_moved = False
                        continue
                    if vpiece is not None and vpiece.color == side:
                        select_square(sq, pos)
                        continue
                    if selected is not None:
                        add_premove(selected, sq)
                        continue
                    if piece is not None and piece.color == board.turn:
                        select_square(sq, pos)
                        continue
                    selected = None
                    continue

                # Клик-клик: если фигура уже выбрана и кликнули по цели — ходим
                if selected is not None and sq != selected:
                    candidates = legal_moves_between(board, selected, sq)
                    if candidates:
                        selected = None
                        if len(candidates) > 1:
                            pending_promotion = candidates
                        else:
                            choose_move(candidates[0])
                        continue

                if piece is not None and piece.color == board.turn:
                    # Выбрали свою фигуру: можно сразу вести мышкой (drag&drop)
                    select_square(sq, pos)
                else:
                    selected = None

            # Тянем фигуру мышкой
            if event.type == pygame.MOUSEMOTION and drag_from is not None:
                drag_pos = event.pos
                if getattr(event, "buttons", (0, 0, 0))[0] and not drag_moved:
                    if (
                        abs(event.pos[0] - drag_press_pos[0]) > DRAG_THRESHOLD
                        or abs(event.pos[1] - drag_press_pos[1]) > DRAG_THRESHOLD
                    ):
                        drag_moved = True

            # Отпустили ЛКМ: либо бросок фигуры, либо обычный клик
            if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                if drag_from is not None:
                    from_sq = drag_from
                    was_drag = drag_moved
                    drag_from = None
                    drag_moved = False
                    end_sq = square_at(event.pos)

                    dropped_elsewhere = (
                        (end_sq is not None and end_sq != from_sq)
                        or (was_drag and end_sq is None)
                    )
                    if dropped_elsewhere:
                        if end_sq is None:
                            selected = None  # уронили мимо доски
                        elif train is not None:
                            if not train_attempt(from_sq, end_sq):
                                ply_tr = train["plies"][train["i"]]
                                bb = board_after_plies(board.move_stack, ply_tr - 1, START_FEN)
                                dropped_piece = bb.piece_at(end_sq)
                                if (dropped_piece is not None and dropped_piece.color == bb.turn
                                        and not train.get("solved")):
                                    selected = end_sq
                                else:
                                    selected = None
                        else:
                            candidates = legal_moves_between(board, from_sq, end_sq)
                            if candidates:
                                selected = None
                                if len(candidates) > 1:
                                    pending_promotion = candidates
                                else:
                                    choose_move(candidates[0])
                            else:
                                piece_from = board.piece_at(from_sq)
                                normal_from = (
                                    piece_from is not None and piece_from.color == board.turn
                                )
                                if normal_from:
                                    dropped_piece = board.piece_at(end_sq)
                                    if (
                                        dropped_piece is not None
                                        and dropped_piece.color == board.turn
                                    ):
                                        select_square(end_sq, event.pos)
                                    else:
                                        selected = from_sq  # фигура возвращается назад
                                elif premove_allowed():
                                    # Перетаскивание премува (или выбор фигуры для цепочки)
                                    side = premove_side()
                                    vboard = premove_virtual_board(side)
                                    vp = vboard.piece_at(from_sq)
                                    if vp is not None and vp.color == side:
                                        target = vboard.piece_at(end_sq)
                                        if target is not None and target.color == side:
                                            select_square(end_sq, event.pos)
                                        else:
                                            add_premove(from_sq, end_sq)
                                    else:
                                        selected = None
                                else:
                                    dropped_piece = board.piece_at(end_sq)
                                    if (
                                        dropped_piece is not None
                                        and dropped_piece.color == board.turn
                                    ):
                                        selected = end_sq
                                    else:
                                        selected = from_sq
                    else:
                        # обычный клик по своей фигуре — оставляем её выбранной
                        if selected != from_sq:
                            selected = from_sq

        if not running:
            break

        # --- Обновления: события фоновых потоков, опрос Android, автопроверка ---
        while True:
            try:
                uev = update_events.get_nowait()
            except queue.Empty:
                break
            kind = uev[0] if uev else ""
            if kind == "check_done":
                apply_update_check_result(uev[1], bool(uev[2]))
            elif not IS_ANDROID and (update_state.get("status") or "") == "downloading":
                if kind == "download_progress":
                    done, total = int(uev[1] or 0), int(uev[2] or 0)
                    update_state["bytes"] = max(0, done)
                    if total > 0:
                        update_state["total"] = total
                    cur_total = int(update_state.get("total") or 0)
                    update_state["progress"] = min(1.0, done / float(cur_total)) if cur_total > 0 else 0.0
                elif kind == "download_done":
                    path = uev[1]
                    try:
                        sz = os.path.getsize(path)
                    except OSError:
                        sz = int(update_state.get("bytes") or 0)
                    update_download_busy = False
                    update_state.update({
                        "status": "downloaded", "download_path": path,
                        "bytes": sz, "total": sz, "progress": 1.0, "error": "",
                    })
                    set_toast(
                        f"Обновление ChessAn {update_state.get('latest') or ''} скачано — нажми «Установить»",
                        (255, 221, 51), 5.0,
                    )
                elif kind == "download_error":
                    update_download_busy = False
                    update_state.update({
                        "status": "available",
                        "error": f"Ошибка загрузки обновления: {str(uev[1] or 'нет связи')[:90]}",
                        "bytes": 0, "total": 0, "progress": 0.0,
                    })
                    set_toast(update_state["error"], (255, 150, 110), 4.5)
        if IS_ANDROID:
            _android_update_tick(time.time())
        upd_status = update_state.get("status") or "idle"
        if (not update_check_disabled() and not update_check_busy
                and upd_status in ("idle", "latest", "error")):
            recheck_after = 600.0 if upd_status == "error" else float(UPDATE_RECHECK_INTERVAL)
            if time.time() - float(update_state.get("last_checked") or 0.0) >= recheck_after:
                start_update_check(manual=False)

        if IS_ANDROID:
            # Мягкая клавиатура Android нужна только в диалоге импорта PGN/FEN
            want_ime = text_input is not None
            if want_ime != ime_active:
                ime_active = want_ime
                try:
                    if want_ime:
                        pygame.key.start_text_input()
                    else:
                        pygame.key.stop_text_input()
                except Exception:
                    pass
            # Результат системного выбора фона (SAF) из android.activity
            if _ANDROID_UI.get("bg_result") is not None:
                bg_pick, bg_err = _ANDROID_UI["bg_result"]
                _ANDROID_UI["bg_result"] = None
                if settings_open is not None:
                    if bg_pick:
                        settings_open["bg_path"] = bg_pick
                        settings_open["error"] = ""
                        settings_open["info"] = "Фон выбран — нажми «Применить»"
                    elif bg_err:
                        settings_open["error"] = bg_err
                        settings_open["info"] = ""

        # --- Режим «Угадай Эло»: отдельный экран, партия не идёт ---
        if guess is not None:
            now = time.time()
            clock["last"] = now
            update_guess(now)
            draw_guess_screen(screen, guess, now, mouse_pos)
            pygame.display.flip()
            clock_obj.wait()
            continue

        # --- Часы: списываем время, пока идёт живая партия ---
        clock_paused = (
            view_ply is not None or train is not None or help_open or text_input is not None
            or editor is not None or settings_open is not None or bots_open
            or flag is not None or board.is_game_over()
            or update_center_open
        )
        if clock_paused:
            clock["last"] = time.time()
        else:
            winner_flag = clock_tick(clock)
            if winner_flag and flag is None:
                flag = winner_flag
                clear_premoves()
                pending_promotion = None
                if engine is not None:
                    engine.cancel()
                if engine2 is not None:
                    engine2.cancel()
                play_sound("end")
                set_toast(
                    f"Время вышло! Победа: {'белые' if winner_flag == 'w' else 'чёрные'}",
                    (255, 200, 90), 5.0,
                )

        # --- Автопереход на вкладку «Обзор», когда партия закончена ---
        game_over_now = board.is_game_over() or flag is not None
        if game_over_now and not was_game_over and tab == "moves" and train is None:
            tab = "review"
        if game_over_now and premove_queue:
            clear_premoves()
        was_game_over = game_over_now

        # --- Ходы Stockfish ---
        if train is None and flag is None and duel and engine is not None and engine2 is not None:
            # Дуэль: белые — engine, чёрные — engine2; оба ходят сами
            for eng, color in ((engine, chess.WHITE), (engine2, chess.BLACK)):
                result = eng.poll()
                if result is None:
                    continue
                move, err = result
                if err is not None:
                    state["engine_error"] = str(err)[:60]
                    state["engine_enabled"] = False
                    duel = False
                    state["duel"] = False
                    engine.cancel()
                    engine2.cancel()
                elif (
                    move is not None
                    and board.turn == color
                    and move in board.legal_moves
                    and not board.is_game_over()
                ):
                    choose_move(move)
            if (
                duel
                and not board.is_game_over()
                and not state["engine_error"]
                and time.time() >= duel_next_move_at
            ):
                mover = engine if board.turn == chess.WHITE else engine2
                if not mover.busy:
                    mover.think(board)
        elif train is None and flag is None:
            if (
                engine is not None
                and state["engine_enabled"]
                and not board.is_game_over()
                and board.turn == engine_color
                and not engine.busy
                and not state["engine_error"]
            ):
                engine.think(board)

            if engine is not None and state["engine_enabled"]:
                result = engine.poll()
                if result is not None:
                    move, err = result
                    if err is not None:
                        state["engine_error"] = str(err)[:60]
                        state["engine_enabled"] = False
                    elif (
                        move is not None
                        and move in board.legal_moves
                        and not board.is_game_over()
                    ):
                        choose_move(move)

        # --- Премувы: цепочка выполняется, как только снова ход поставившей стороны ---
        if premove_queue and train is None and flag is None and view_ply is None:
            if board.is_game_over():
                clear_premoves()
            elif board.turn == premove_color:
                from_sq, to_sq = premove_queue[0]
                candidates = legal_moves_between(board, from_sq, to_sq)
                if candidates:
                    mv = next((m for m in candidates if m.promotion == chess.QUEEN), candidates[0])
                    premove_queue.pop(0)
                    choose_move(mv, keep_premoves=True)
                    # Если ход снова остался за той же стороной (необычные позиции) —
                    # пробуем следующий премув из цепочки в этом же кадре.
                    while (
                        premove_queue and board.turn == premove_color
                        and not board.is_game_over()
                    ):
                        f2, t2 = premove_queue[0]
                        c2 = legal_moves_between(board, f2, t2)
                        if not c2:
                            break
                        m2 = next((m for m in c2 if m.promotion == chess.QUEEN), c2[0])
                        premove_queue.pop(0)
                        choose_move(m2, keep_premoves=True)
                if premove_queue and board.turn == premove_color and not board.is_game_over():
                    # Очередной премув невозможен — вся оставшаяся цепочка отменяется
                    clear_premoves()
                    set_toast("Премув невозможен — отменён", (255, 150, 110), 2.5)

        # --- Оценки позиций и лучшие ходы от Stockfish ---
        if engine is not None:
            for req_id, payload, err in engine.poll_eval():
                ply = pending_evals.pop(req_id, None)
                if ply is None or err is not None or payload is None:
                    continue
                cp = score_to_cp(payload.get("score"))
                if cp is None or not (0 <= ply < len(eval_history)):
                    continue
                eval_history[ply] = cp
                # Отрыв лучшего хода от второго — для категорий «Сложно»/«Замечательный»
                gap = None
                second = payload.get("second")
                if second is not None:
                    second_cp = score_to_cp(second)
                    if second_cp is not None:
                        # в позиции ply ходят белые при чётном ply
                        if ply % 2 == 0:
                            gap = cp - second_cp
                        else:
                            gap = second_cp - cp
                        gap = max(0.0, gap)
                eval_meta[ply] = {
                    "best": payload.get("best"), "gap": gap,
                    "lines": payload.get("lines") or [],
                }
                classify_ply(ply)
                classify_ply(ply + 1)

        # --- Подсказка: гарантируем оценку показанной позиции ---
        if hint and train is None and engine is not None:
            total_now = len(board.move_stack)
            hint_ply = total_now if view_ply is None else max(0, min(view_ply, total_now))
            request_eval(hint_ply)

        # --- Анимация хода ---
        now = time.time()
        if anim is not None and now - anim["start"] >= anim["duration"]:
            anim = None

        # --- Что показываем: живую позицию, прошлую или позицию тренировки ---
        total_plies = len(board.move_stack)
        if train is not None:
            base_ply = max(0, min(train["plies"][train["i"]] - 1, total_plies))
            shown_ply = base_ply
            shown_board = board_at_cached(base_ply)
            shown_last = board.move_stack[base_ply - 1] if base_ply > 0 else None
            shown_quality = (
                move_quality[base_ply - 1]
                if 0 < base_ply <= len(move_quality) else None
            )
            is_live = False
            if train.get("trial") is not None:
                shown_board = shown_board.copy()
                shown_board.push(train["trial"])
                shown_last = train["trial"]
                shown_quality = "best" if train.get("solved") else "mistake"
            shown_eval = eval_history[base_ply] if 0 <= base_ply < len(eval_history) else None
        elif view_ply is None:
            shown_board = board
            shown_ply = total_plies
            is_live = True
            shown_last = board.move_stack[-1] if total_plies > 0 else None
            shown_quality = (
                move_quality[shown_ply - 1]
                if 0 < shown_ply <= len(move_quality) else None
            )
            shown_eval = eval_history[shown_ply] if 0 <= shown_ply < len(eval_history) else None
        else:
            shown_ply = max(0, min(view_ply, total_plies))
            shown_board = board_at_cached(shown_ply)
            is_live = False
            shown_last = (
                board.move_stack[shown_ply - 1] if 0 < shown_ply <= total_plies else None
            )
            shown_quality = (
                move_quality[shown_ply - 1]
                if 0 < shown_ply <= len(move_quality) else None
            )
            shown_eval = (
                eval_history[shown_ply] if 0 <= shown_ply < len(eval_history) else None
            )

        hint_uci = None
        if hint and train is None:
            hint_uci = (eval_meta.get(shown_ply) or {}).get("best")

        # --- Эффекты: вспышка при шахе и появление баннера при мате ---
        fx_key = (shown_ply, len(board.move_stack), shown_board.is_checkmate())
        if shown_board.is_check() and not shown_board.is_checkmate():
            if fx_check_key != fx_key:
                fx_check_key = fx_key
                fx_check_start = now
            check_flash = max(0.0, 1.0 - (now - fx_check_start) / 0.6)
        else:
            check_flash = 0.0
        if shown_board.is_checkmate():
            if fx_mate_key != fx_key:
                fx_mate_key = fx_key
                fx_mate_start = now
            mate_since = max(0.0, now - fx_mate_start)
        else:
            fx_mate_key = None
            mate_since = 0.0

        state["total_plies"] = total_plies
        state["view_ply"] = view_ply
        state["shown_ply"] = shown_ply
        state["shown_eval"] = shown_eval
        state["qualities"] = move_quality
        state["move_log"] = move_log
        state["duel"] = duel
        state["duel_engine"] = engine2
        state["tab"] = tab
        state["hint"] = hint
        state["train"] = train
        state["flag"] = flag
        state["premove"] = list(premove_queue) if premove_queue else None
        state["clock"] = clock
        state["eval_history"] = eval_history
        state["eval_meta"] = eval_meta
        state["move_stack"] = board.move_stack
        state["input"] = text_input
        state["flipped"] = FLIPPED
        state["engine_name"] = engine_display_name(engine_path) if engine is not None else "движок"
        state["editor"] = editor
        state["settings_open"] = settings_open
        state["bots_open"] = bots_open
        state["guess"] = guess

        # --- Отрисовка ---
        draw_app_background(screen)
        draw_snow(screen, now)
        draw_board_base(screen)
        draw_eval_bar(screen, shown_eval)
        live_selected = selected if (is_live or train is not None) else None
        draw_highlights(screen, shown_board, live_selected, shown_last)
        draw_check_glow(screen, shown_board, now, check_flash)
        draw_square_marks(screen, square_marks)
        dragging = (
            drag_from is not None and drag_moved
            and (is_live or (train is not None and not train.get("solved")))
        )
        anim_active = (anim is not None and is_live and not dragging and train is None)
        hide_set = set()
        if anim_active:
            for _, to_sq, _piece in anim["parts"]:
                hide_set.add(to_sq)
        if dragging:
            hide_set.add(drag_from)
        draw_pieces(screen, shown_board, hide_set if hide_set else None)
        # Точки возможных ходов выбранной фигуры; для премува — с учётом очереди
        legal_board = shown_board
        if (
            live_selected is not None and is_live and train is None
            and premove_allowed()
        ):
            real_piece = board.piece_at(live_selected)
            sel_is_normal = (
                real_piece is not None and real_piece.color == board.turn
                and human_can_move()
            )
            if not sel_is_normal:
                side = premove_side()
                vb = premove_virtual_board(side)
                vp = vb.piece_at(live_selected)
                if vp is not None and vp.color == side:
                    legal_board = vb
        draw_legal_moves(screen, legal_board, live_selected)
        draw_arrows(screen, arrows, right_drag, mouse_pos)
        # Премувы и зелёная стрелка подсказки
        if premove_queue and is_live and train is None:
            draw_premove(screen, premove_queue)
        if hint_uci and train is None and not shown_board.is_game_over():
            draw_hint_arrow(screen, shown_board, hint_uci)
        # Координаты доски: буквы a–h и цифры 1–8
        draw_coords(screen)
        # Эффекты шаха (пульсирующая рамка) и мата (волны + баннер «МАТ!»)
        draw_check_ring(screen, shown_board, now, check_flash)
        draw_mate_effect(screen, shown_board, now, mate_since)
        # Кружок с оценкой хода рядом с фигурой, сделавшей последний ход
        draw_move_badge(screen, shown_last, shown_quality)
        # Плашки игроков (часы, сбитые фигуры, чипы) и панель
        draw_strips(screen, shown_board, state, buttons, mouse_pos, now)
        draw_panel(screen, shown_board, state, buttons, mouse_pos)
        if IS_ANDROID:
            draw_touch_panel(screen, mouse_pos, state)
        if anim_active:
            draw_animation(screen, anim, now)
        if dragging:
            piece = shown_board.piece_at(drag_from)
            if piece is not None:
                surf = piece_surface(piece)
                follow = (drag_pos[0] + drag_offset[0], drag_pos[1] + drag_offset[1])
                screen.blit(surf, surf.get_rect(center=follow))
        # Салют в честь мата — поверх доски и панели, но под окнами и баннерами
        if shown_board.is_checkmate():
            draw_fireworks(screen, mate_since, shown_ply)
        # Баннер-уведомление о доступном обновлении поверх доски (под оверлеями)
        if update_banner_shown():
            draw_update_banner(screen, update_state, mouse_pos)
        if editor is not None:
            draw_editor_screen(screen, editor, now, mouse_pos)
        elif settings_open is not None:
            draw_settings_overlay(screen, settings_open, mouse_pos, now)
        elif bots_open:
            draw_bots_overlay(screen, state, mouse_pos, now)
        elif update_center_open:
            draw_update_overlay(screen, update_state, mouse_pos, now)
        if pending_promotion is not None and is_live:
            draw_promotion(screen, shown_board, pending_promotion)
        if text_input is not None:
            draw_input_overlay(screen, text_input, now, mouse_pos)
        if help_open:
            draw_help_overlay(screen)

        # Discord Rich Presence (не чаще раза в 5 сек)
        if discord_rpc is not None and (now - rpc_last_push) >= 5.0:
            rpc_last_push = now
            try:
                if settings_open is not None:
                    settings_open["rpc_status"] = discord_rpc.status
                details, state_text = build_discord_presence()
                discord_rpc.update(details, state_text)
            except Exception:
                pass

        pygame.display.flip()
        clock_obj.wait()

    try:
        if discord_rpc is not None:
            discord_rpc.close()
    except Exception:
        pass
    if engine is not None:
        engine.close()
    if engine2 is not None:
        engine2.close()
    if IS_ANDROID:
        try:
            pygame.key.stop_text_input()
        except Exception:
            pass
    pygame.quit()
    sys.exit(0)


if __name__ == "__main__":
    main()
