import sys
import os
import json
import time
import hmac
import hashlib
import io
import re
import struct
import ipaddress
import threading
import secrets
import zipfile
import logging
import tempfile
import subprocess
import ctypes
from ctypes import wintypes
from logging.handlers import RotatingFileHandler
from datetime import datetime
from pathlib import Path

# Keep Arabic diagnostics from crashing when launched with a legacy Windows
# console code page. Packaged GUI builds may have no console streams at all.
for _stream in (sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass

os.environ["QT_QUICK_CONTROLS_STYLE"] = "Fusion"

from PySide6.QtCore import (
    QObject, Signal, Slot, Property, QTimer, QUrl,
    QEvent, Qt, QPoint, QPointF, QtMsgType, qInstallMessageHandler,
)
from PySide6.QtGui import QDesktopServices, QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication, QFileDialog
from PySide6.QtQml import QQmlApplicationEngine


# ---------------------------------------------------------------------------
# Persistent diagnostics for packaged GUI builds.
# stdout/stderr are often unavailable for PyInstaller windowed applications,
# so keep the existing print-based diagnostics and Qt/QML messages in a
# rotating UTF-8 file under the user's LocalAppData directory.
# ---------------------------------------------------------------------------

_DIAGNOSTIC_LOGGER = logging.getLogger("cn_playhub")
_DIAGNOSTIC_LOG_PATH = None
_DIAGNOSTIC_HANDLER = None


class _LineLoggingStream:
    """Mirror a text stream while writing complete lines to the app log."""

    def __init__(self, logger, level, prefix, original=None):
        self._logger = logger
        self._level = level
        self._prefix = prefix
        self._original = original
        self._buffer = ""
        self._lock = threading.RLock()
        self.encoding = "utf-8"
        self.errors = "replace"

    def write(self, text):
        if text is None:
            return 0
        text = str(text)
        if not text:
            return 0

        with self._lock:
            if self._original is not None:
                try:
                    self._original.write(text)
                except (OSError, ValueError):
                    pass

            self._buffer += text
            while "\n" in self._buffer:
                line, self._buffer = self._buffer.split("\n", 1)
                line = line.rstrip("\r")
                if line:
                    self._logger.log(self._level, "%s%s", self._prefix, line)
        return len(text)

    def flush(self):
        with self._lock:
            pending = self._buffer.rstrip("\r")
            self._buffer = ""
            if pending:
                self._logger.log(
                    self._level, "%s%s", self._prefix, pending
                )
            if self._original is not None:
                try:
                    self._original.flush()
                except (OSError, ValueError):
                    pass

    def isatty(self):
        return False

    def fileno(self):
        if self._original is None:
            raise OSError("No console file descriptor is available")
        return self._original.fileno()

    def writable(self):
        return True


def _qt_diagnostic_message_handler(mode, context, message):
    """Persist Qt, Qt Quick, and QML console messages with source location."""
    level = {
        QtMsgType.QtDebugMsg: logging.DEBUG,
        QtMsgType.QtInfoMsg: logging.INFO,
        QtMsgType.QtWarningMsg: logging.WARNING,
        QtMsgType.QtCriticalMsg: logging.ERROR,
        QtMsgType.QtFatalMsg: logging.CRITICAL,
    }.get(mode, logging.INFO)

    category = "default"
    source = ""
    try:
        if context is not None:
            category = getattr(context, "category", None) or "default"
            source_file = getattr(context, "file", None)
            source_line = getattr(context, "line", 0)
            source_function = getattr(context, "function", None)
            if source_file:
                source = f" [{source_file}:{source_line}"
                if source_function:
                    source += f" {source_function}"
                source += "]"
    except Exception:
        source = ""

    _DIAGNOSTIC_LOGGER.log(
        level, "QT[%s]%s %s", category, source, str(message)
    )


def _configure_diagnostics():
    """Enable persistent diagnostics without requiring a console window."""
    global _DIAGNOSTIC_LOG_PATH, _DIAGNOSTIC_HANDLER

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        log_root = Path(local_app_data) / "CN PlayHub" / "logs"
    else:
        log_root = Path.home() / "AppData" / "Local" / "CN PlayHub" / "logs"

    try:
        log_root.mkdir(parents=True, exist_ok=True)
        log_path = log_root / "cn-playhub-diagnostic.log"
        handler = RotatingFileHandler(
            log_path,
            maxBytes=5 * 1024 * 1024,
            backupCount=4,
            encoding="utf-8",
            delay=False,
        )
    except OSError:
        log_root = Path(tempfile.gettempdir()) / "CN PlayHub" / "logs"
        log_root.mkdir(parents=True, exist_ok=True)
        log_path = log_root / "cn-playhub-diagnostic.log"
        handler = RotatingFileHandler(
            log_path,
            maxBytes=5 * 1024 * 1024,
            backupCount=4,
            encoding="utf-8",
            delay=False,
        )

    handler.setFormatter(logging.Formatter(
        "%(asctime)s.%(msecs)03d %(levelname)s "
        "[%(threadName)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.addHandler(handler)

    _DIAGNOSTIC_LOGGER.setLevel(logging.DEBUG)
    _DIAGNOSTIC_LOGGER.propagate = True
    _DIAGNOSTIC_LOG_PATH = log_path
    _DIAGNOSTIC_HANDLER = handler

    original_stdout = sys.stdout
    original_stderr = sys.stderr
    sys.stdout = _LineLoggingStream(
        _DIAGNOSTIC_LOGGER, logging.INFO, "PYTHON | ", original_stdout
    )
    sys.stderr = _LineLoggingStream(
        _DIAGNOSTIC_LOGGER, logging.ERROR, "PYTHON STDERR | ", original_stderr
    )

    qInstallMessageHandler(_qt_diagnostic_message_handler)

    def _uncaught_exception(exc_type, exc_value, exc_traceback):
        _DIAGNOSTIC_LOGGER.critical(
            "UNCAUGHT PYTHON EXCEPTION",
            exc_info=(exc_type, exc_value, exc_traceback),
        )

    sys.excepthook = _uncaught_exception

    if hasattr(threading, "excepthook"):
        def _uncaught_thread_exception(args):
            _DIAGNOSTIC_LOGGER.critical(
                "UNCAUGHT THREAD EXCEPTION in %s",
                getattr(args.thread, "name", "unknown"),
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )
        threading.excepthook = _uncaught_thread_exception

    _DIAGNOSTIC_LOGGER.info(
        "DIAGNOSTICS STARTED | log_path=%s | capture=Python stdout/stderr, "
        "Qt/QML messages, uncaught exceptions, UI mouse clicks",
        log_path,
    )
    return log_path


class _UiInteractionLogger(QObject):
    """Log clicked QML control identity without recording typed field values."""

    _SENSITIVE_TEXT_TYPES = (
        "TextField", "TextInput", "TextArea", "Password", "LineEdit"
    )

    def _deepest_item_at(self, root_item, x, y):
        current = root_item
        point = QPointF(float(x), float(y))
        for _ in range(16):
            try:
                child = current.childAt(point.x(), point.y())
            except (AttributeError, RuntimeError, TypeError):
                break
            if child is None or child is current:
                break
            try:
                point = child.mapFromItem(current, point)
            except (AttributeError, RuntimeError, TypeError):
                pass
            current = child
        return current

    def _describe_target(self, item):
        parts = []
        current = item
        for _ in range(8):
            if current is None:
                break
            try:
                class_name = current.metaObject().className()
            except (AttributeError, RuntimeError):
                class_name = type(current).__name__

            details = [str(class_name)]
            try:
                object_name = current.objectName()
                if object_name:
                    details.append(f"name={object_name!r}")
            except (AttributeError, RuntimeError):
                pass

            is_sensitive_control = any(
                token.casefold() in str(class_name).casefold()
                for token in self._SENSITIVE_TEXT_TYPES
            )
            if not is_sensitive_control:
                for property_name in ("text", "title", "accessibleName"):
                    try:
                        value = current.property(property_name)
                    except (AttributeError, RuntimeError):
                        value = None
                    if isinstance(value, str) and value.strip():
                        safe_value = value.replace("\r", " ").replace("\n", " ")
                        details.append(f"{property_name}={safe_value[:100]!r}")

            parts.append(" ".join(details))
            try:
                current = current.parentItem()
            except (AttributeError, RuntimeError):
                current = None

        return " <- ".join(parts) if parts else "target=unresolved"

    def eventFilter(self, watched, event):
        try:
            if event.type() == QEvent.Type.MouseButtonRelease:
                button = event.button()
                position = event.position()
                target_description = "window target unavailable"

                content_item_getter = getattr(watched, "contentItem", None)
                if callable(content_item_getter):
                    content_item = content_item_getter()
                    if content_item is not None:
                        target = self._deepest_item_at(
                            content_item, position.x(), position.y()
                        )
                        target_description = self._describe_target(target)

                _DIAGNOSTIC_LOGGER.info(
                    "UI_CLICK | button=%s | x=%.1f y=%.1f | target=%s",
                    button, position.x(), position.y(), target_description,
                )
        except Exception:
            _DIAGNOSTIC_LOGGER.exception("UI interaction event logging failed")

        return False


# CI/runtime smoke test: importing QtWidgets alone is insufficient because
# Qt's platform plugins are loaded when QApplication is constructed.
# Build verification invokes this mode against the frozen executable.
if "--qt-import-smoke-test" in sys.argv:
    pyside_version = getattr(__import__("PySide6"), "__version__", "0.0.0")
    print("PYTHON_RUNTIME:", sys.executable)
    print("PYSIDE6_VERSION:", pyside_version)
    try:
        pyside_parts = tuple(int(part) for part in pyside_version.split(".")[:3])
    except (TypeError, ValueError):
        pyside_parts = (0, 0, 0)
    if pyside_parts < (6, 10, 1):
        raise RuntimeError(
            "Python 3.14 requires PySide6 6.10.1 or newer; "
            f"found {pyside_version}."
        )
    app = QApplication([])
    print("QTWIDGETS_QAPPLICATION_SMOKE_TEST: PASS")
    sys.exit(0)

from engine.transfer_engine import TransferEngine
from engine.adb_engine import ADBEngine
from engine.adb_serials import is_wireless_adb_serial
from engine.red_dead_shizuku_install import prepare_red_dead_shizuku_bridge, run_red_dead_shizuku_install
from engine.red_dead_turnip_profile import RED_DEAD_PACKAGE
from engine.gta_iv_auto_install import (
    GTA_IV_GAME_ROOT,
    GTA_IV_PACKAGE,
    GTA_IV_VERSION_NAME,
    is_gta_iv_install_name,
    resolve_gta_iv_sources,
    run_gta_iv_private_install,
)
from engine.android_game_storage import (
    detect_android_storage_mode,
    parse_installed_package_identity,
    resolve_android_game_storage_layout,
)
from engine.fifa_fc27_auto_install import (
    FIFA_FC27_GAME_NAME,
    FIFA_FC27_FINAL_ROOT,
    FifaFc27Sources,
    resolve_fifa_fc27_sources,
    run_fifa_fc27_private_install,
)
from engine.efootball_saf_engine import EFootballSAFEngine
from engine.path_manager import PathManager
from engine.game_config import (
    get_game,
    find_game_folder,
    discover_dashboard_games,
    resolve_dashboard_game_child,
)
from engine.windows_fullscreen import WindowsFullscreenProtection
from engine.windows_elevated_drop import (
    WindowsElevatedDropFilter,
    is_process_elevated,
)
from engine.windows_storage import enumerate_removable_storage_devices
from engine.wireless_pairing import (
    deduplicate_adb_devices,
    parse_adb_mdns_services,
    save_adb_pairing_qr,
)
from engine.iphone_transfer import IPhoneTransferService
from engine.wifi_receiver_discovery import WifiReceiverDiscovery
from engine.wifi_receiver_apk_server import WifiReceiverApkDownloadServer
from engine.wifi_receiver_transfer import (
    WifiReceiverConnectionError,
    WifiReceiverInsufficientStorageError,
    WifiReceiverTransferCancelled,
    upload_receiver_file,
)


BASE_DIR = Path(__file__).resolve().parent
VERSIONED_GAME_NAMES = ("eFootball", "Grand Theft Auto")


# ?????? Android ???????? ???????
ADB_PACKAGE_IDS = {
    "Free Fire": "com.dts.freefireth",
    "Fortnite": "com.epicgames.fortnite",
    "Genshin Impact": "com.miHoYo.GenshinImpact",
    "eFootball": "com.ziru.official",
    "PUBG Mobile": "com.tencent.ig",
    "PUBG Mobile Flash": "com.tencent.igfit",
    "Call of Duty Mobile": "com.activision.callofduty.shooter",
    "GTA IV": "com.kafianet.libertyrecomp",
    FIFA_FC27_GAME_NAME: "com.ea.gp.fifaworld1",
}

ADB_GAME_DESTINATIONS = {
    "Fortnite": "/sdcard/Android/data/com.epicgames.fortnite/",
    "Genshin Impact": "/sdcard/Android/data/com.miHoYo.GenshinImpact/",
    "eFootball": "/sdcard/Android/data/com.konami.pesam/",
    "Free Fire": "/sdcard/Android/data/com.dts.freefireth/",
    "PUBG Mobile": "/sdcard/Android/data/com.tencent.ig/files/UE4Game/ShadowTrackerExtra/ShadowTrackerExtra/Saved/",
    "PUBG Mobile Flash": "/storage/emulated/0/Android/data/com.tencent.igfit/files/UE4Game/ShadowTrackerExtra/ShadowTrackerExtra/Saved",
    "Call of Duty Mobile": "/sdcard/Android/data/com.activision.callofduty.shooter/",
    FIFA_FC27_GAME_NAME: FIFA_FC27_FINAL_ROOT + "/",
}

# ????? ?????? ??????? ??? ?????? ???? Python ??? ?? ?????
# ?????? PowerShell.
def _arabic_name(codepoints):
    return "".join(chr(x) for x in codepoints)


SERVER_GAMES_FOLDER = _arabic_name([
    0x627, 0x644, 0x639, 0x627, 0x628, 0x64a
])


def build_server_source_root():
    return Path(r"\\SERVER06\c$") / SERVER_GAMES_FOLDER


def build_usb_source_root():
    return Path(r"D:\games")


PRE_COPY_APPS_ROOT = Path(r"D:\games\تطبيقات للنسخ")


def _normalize_apk_filename(value):
    return "".join(character for character in str(value).casefold() if character.isalnum())


def _find_pre_copy_apk(app_key, default_filename):
    """Resolve an app APK from the dedicated pre-copy apps folder."""
    root = PRE_COPY_APPS_ROOT
    preferred = root / default_filename
    if preferred.is_file():
        return preferred
    if not root.is_dir():
        return preferred

    matches = []
    for candidate in root.rglob("*.apk"):
        if not candidate.is_file():
            continue
        normalized = _normalize_apk_filename(candidate.stem)
        if app_key not in normalized:
            continue
        if "kafianetshizukubridge" in normalized:
            continue
        try:
            modified = candidate.stat().st_mtime_ns
        except OSError:
            modified = 0
        matches.append((modified, str(candidate).casefold(), candidate))

    if not matches:
        return preferred
    matches.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return matches[0][2]


def build_mt_manager_apk_path():
    return _find_pre_copy_apk("mtmanager", "MT Manager.apk")


def build_shizuku_apk_path():
    return BASE_DIR / "android_support" / "Shizuku.apk"


def build_wifi_receiver_apk_path():
    return BASE_DIR / "android_support" / "CNPlayHubWiFiReceiver.apk"


def build_shizuku_helper_apk_path():
    return BASE_DIR / "android_support" / "CNPlayHubShizukuBridge.apk"


def build_kafianet_gta_iv_apk_path():
    return BASE_DIR / "android_support" / "KafiaNetGTAIV.apk"


def build_efootball_saf_helper_apk_path():
    # Backward-compatible alias: eFootball now uses the same unified helper APK.
    return build_shizuku_helper_apk_path()


def _read_axml_package_name(manifest_bytes):
    """Read the package attribute from a binary AndroidManifest.xml (AXML)."""
    if not manifest_bytes:
        return ""

    # Keep the text-XML branch useful for test fixtures and unusual APK tooling.
    text_head = manifest_bytes[:4096].decode("utf-8", errors="ignore")
    text_match = re.search(
        r"<manifest\b[^>]*\bpackage\s*=\s*['\"]([^'\"]+)['\"]",
        text_head,
        flags=re.IGNORECASE | re.DOTALL
    )
    if text_match:
        return text_match.group(1).strip()

    strings = []

    def read_u8_length(data, position):
        first = data[position]
        position += 1
        if first & 0x80:
            if position >= len(data):
                raise ValueError("Truncated UTF-8 AXML length")
            length = ((first & 0x7F) << 8) | data[position]
            position += 1
            return length, position
        return first, position

    def read_u16_length(data, position):
        first = struct.unpack_from("<H", data, position)[0]
        position += 2
        if first & 0x8000:
            second = struct.unpack_from("<H", data, position)[0]
            position += 2
            return ((first & 0x7FFF) << 16) | second, position
        return first, position

    def parse_string_pool(offset, header_size, chunk_size):
        count = struct.unpack_from("<I", manifest_bytes, offset + 8)[0]
        flags = struct.unpack_from("<I", manifest_bytes, offset + 16)[0]
        strings_start = struct.unpack_from("<I", manifest_bytes, offset + 20)[0]
        if count > 100000 or header_size < 28 or chunk_size < header_size:
            raise ValueError("Invalid AXML string pool")
        offsets_start = offset + header_size
        string_data_start = offset + strings_start
        utf8 = bool(flags & 0x100)
        parsed = []
        for index in range(count):
            relative = struct.unpack_from("<I", manifest_bytes, offsets_start + index * 4)[0]
            position = string_data_start + relative
            if position >= offset + chunk_size:
                raise ValueError("AXML string offset outside its chunk")
            if utf8:
                _, position = read_u8_length(manifest_bytes, position)
                byte_length, position = read_u8_length(manifest_bytes, position)
                value = manifest_bytes[position:position + byte_length].decode(
                    "utf-8", errors="replace"
                )
            else:
                char_length, position = read_u16_length(manifest_bytes, position)
                byte_length = char_length * 2
                value = manifest_bytes[position:position + byte_length].decode(
                    "utf-16le", errors="replace"
                )
            parsed.append(value)
        return parsed

    def string_at(index):
        if index in (0xFFFFFFFF, -1) or index < 0 or index >= len(strings):
            return ""
        return strings[index]

    try:
        if len(manifest_bytes) < 8:
            return ""
        declared_size = struct.unpack_from("<I", manifest_bytes, 4)[0]
        limit = min(len(manifest_bytes), declared_size or len(manifest_bytes))
        offset = struct.unpack_from("<H", manifest_bytes, 2)[0]
        while offset + 8 <= limit:
            chunk_type, header_size, chunk_size = struct.unpack_from(
                "<HHI", manifest_bytes, offset
            )
            if header_size < 8 or chunk_size < header_size or offset + chunk_size > limit:
                break

            if chunk_type == 0x0001:
                strings = parse_string_pool(offset, header_size, chunk_size)

            elif chunk_type == 0x0102 and strings:
                # ResXMLTree_node is 16 bytes; the element extension follows it.
                extension = offset + 16
                if extension + 20 > offset + chunk_size:
                    offset += chunk_size
                    continue
                element_name = string_at(
                    struct.unpack_from("<I", manifest_bytes, extension + 4)[0]
                )
                if element_name == "manifest":
                    attribute_start = struct.unpack_from(
                        "<H", manifest_bytes, extension + 8
                    )[0]
                    attribute_size = struct.unpack_from(
                        "<H", manifest_bytes, extension + 10
                    )[0]
                    attribute_count = struct.unpack_from(
                        "<H", manifest_bytes, extension + 12
                    )[0]
                    if attribute_size < 20 or attribute_count > 4096:
                        return ""
                    attributes = extension + attribute_start
                    for index in range(attribute_count):
                        item = attributes + index * attribute_size
                        if item + 20 > offset + chunk_size:
                            break
                        name_index = struct.unpack_from("<I", manifest_bytes, item + 4)[0]
                        if string_at(name_index) != "package":
                            continue
                        raw_value = struct.unpack_from("<I", manifest_bytes, item + 8)[0]
                        if raw_value != 0xFFFFFFFF:
                            value = string_at(raw_value)
                        else:
                            value_type = manifest_bytes[item + 15]
                            value_data = struct.unpack_from(
                                "<I", manifest_bytes, item + 16
                            )[0]
                            value = string_at(value_data) if value_type == 0x03 else ""
                        if value and re.fullmatch(
                            r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+",
                            value
                        ):
                            return value
            offset += chunk_size
    except (IndexError, struct.error, UnicodeError, ValueError):
        return ""
    return ""


def _extract_apk_package_name(apk_path):
    """Read the package id from APK/XAPK/APKS metadata without installing it."""
    path = Path(apk_path)
    if not path.is_file():
        return ""

    def package_from_apk_bytes(payload):
        try:
            with zipfile.ZipFile(io.BytesIO(payload), "r") as nested:
                manifest = nested.read("AndroidManifest.xml")
        except (OSError, KeyError, zipfile.BadZipFile):
            return ""
        return _read_axml_package_name(manifest)

    try:
        if path.suffix.casefold() == ".apk":
            with zipfile.ZipFile(path, "r") as archive:
                return _read_axml_package_name(archive.read("AndroidManifest.xml"))

        with zipfile.ZipFile(path, "r") as archive:
            if path.suffix.casefold() == ".xapk":
                try:
                    metadata = json.loads(archive.read("manifest.json").decode("utf-8-sig"))
                    package_name = str(metadata.get("package_name") or "").strip()
                    if package_name:
                        return package_name
                except (KeyError, ValueError, UnicodeError, AttributeError):
                    pass

            nested_apks = sorted(
                name for name in archive.namelist()
                if name.casefold().endswith(".apk")
                and not name.replace("\\", "/").startswith("../")
            )
            preferred = sorted(
                nested_apks,
                key=lambda name: (
                    0 if Path(name).name.casefold() in ("base.apk", "base-master.apk") else 1,
                    len(name),
                    name.casefold()
                )
            )
            for name in preferred:
                package_name = package_from_apk_bytes(archive.read(name))
                if package_name:
                    return package_name
    except (OSError, KeyError, zipfile.BadZipFile, ValueError):
        return ""
    return ""


class AppController(QObject):

    _WINDOW_PASSWORD_DEFAULT_SALT_HEX = "5c1698fab0d3d99a4fd63f40427556c5"
    _WINDOW_PASSWORD_DEFAULT_HASH = "4604842565cfb13a9e2a70a7c2c6c053af2d08fb1c6d1d23f231c5b8544a28d5"
    _WINDOW_PASSWORD_ITERATIONS = 300000
    _DATA_BACKUP_PASSWORD_SHA256 = "0153f8d2eea90d2e3f154782996f6367d08cc0d41e9f339e98f4fff50d922c1d"

    messageChanged = Signal(str)
    transferPercentChanged = Signal(int)
    transferSpeedChanged = Signal(str)
    transferEtaChanged = Signal(str)
    transferFinished = Signal(bool, str)
    operationStateChanged = Signal(str)
    transferPausedChanged = Signal(bool)
    operationRejected = Signal(str)
    transferBatchChanged = Signal(list)
    deviceProgressChanged = Signal(str, int, str, str, str, str, str)
    operationFinished = Signal(str)
    androidDataFallbackRequested = Signal(str, str, str, str)
    busyChanged = Signal(bool)
    usbChanged = Signal(str)
    destinationChanged = Signal(str)
    adbDevicesChanged = Signal(list)
    wirelessPairingChanged = Signal(dict)
    iphoneTransferChanged = Signal(dict)
    wifiReceiverProgressChanged = Signal(str, int, str, str, str, str)
    wifiReceiverFinished = Signal(str, bool, str)
    breakDevicesChanged = Signal(list)
    legacyAdbWifiChanged = Signal(dict)
    adbDiscoveryCompleted = Signal(list)
    transferHistoryChanged = Signal(list)
    transferSummaryChanged = Signal(dict)
    pubgSourceSizeChanged = Signal(str)
    selectedGameVersionChanged = Signal(str, str)
    pubgFlashSourceChanged = Signal(str)
    dashboardAutoScrollEnabledChanged = Signal(bool)
    breakMediaDropReceived = Signal(list)
    elevatedDropAvailableChanged = Signal(bool)

    @Property(str, notify=pubgFlashSourceChanged)
    def pubgFlashSourceSerial(self):
        return str(getattr(self, "_pubg_flash_source_serial", "") or "")

    @Property(bool, constant=True)
    def isRunningElevated(self):
        return bool(self._is_running_elevated)

    @Property(bool, notify=elevatedDropAvailableChanged)
    def elevatedDropAvailable(self):
        return bool(self._elevated_drop_available)

    def _set_elevated_drop_available(self, available):
        available = bool(available)
        if available == self._elevated_drop_available:
            return
        self._elevated_drop_available = available
        self.elevatedDropAvailableChanged.emit(available)

    @Slot(float, float, float, float, bool)
    def setBreakDropTargetRect(self, x, y, width, height, visible):
        """Map the QML drop rectangle through global screen coordinates into HWND client pixels."""
        if not visible or width <= 0 or height <= 0:
            self._break_drop_target_rect = None
            return

        try:
            target_window = next(
                (
                    window for window in QGuiApplication.topLevelWindows()
                    if (
                        window.objectName() == "mainWindow"
                        or window.title() == "CN PlayHub"
                    )
                ),
                None,
            )
            if target_window is None:
                raise RuntimeError("The CN PlayHub QWindow is unavailable.")

            hwnd = int(target_window.winId())
            if not hwnd:
                raise RuntimeError("The CN PlayHub HWND is unavailable.")

            # QML coordinates are device-independent scene coordinates. Let Qt
            # map both corners to the global desktop, then let Win32 map them
            # into this exact HWND's client coordinate space. This avoids
            # assuming that multiplying by DPR reproduces Windows client pixels.
            global_top_left = target_window.mapToGlobal(
                QPoint(int(round(float(x))), int(round(float(y))))
            )
            global_bottom_right = target_window.mapToGlobal(
                QPoint(
                    int(round(float(x) + float(width))),
                    int(round(float(y) + float(height))),
                )
            )

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.ScreenToClient.argtypes = [
                wintypes.HWND,
                ctypes.POINTER(wintypes.POINT),
            ]
            user32.ScreenToClient.restype = wintypes.BOOL

            top_left = wintypes.POINT(
                int(global_top_left.x()), int(global_top_left.y())
            )
            bottom_right = wintypes.POINT(
                int(global_bottom_right.x()), int(global_bottom_right.y())
            )
            for point in (top_left, bottom_right):
                ctypes.set_last_error(0)
                if not user32.ScreenToClient(hwnd, ctypes.byref(point)):
                    raise ctypes.WinError(ctypes.get_last_error())

            native_width = int(bottom_right.x - top_left.x)
            native_height = int(bottom_right.y - top_left.y)
            if native_width <= 0 or native_height <= 0:
                raise RuntimeError(
                    "The mapped native drop target has an invalid size: "
                    f"{native_width}x{native_height}"
                )

            self._break_drop_target_rect = (
                int(top_left.x),
                int(top_left.y),
                native_width,
                native_height,
            )
            print(
                "ELEVATED EXPLORER DROP TARGET RECT:",
                self._break_drop_target_rect,
                "| HWND:",
                hwnd,
            )
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError) as exc:
            self._break_drop_target_rect = None
            print("ELEVATED EXPLORER DROP TARGET MAPPING FAILED:", repr(exc))

    def __init__(self):
        super().__init__()

        self._is_running_elevated = is_process_elevated()
        self._elevated_drop_available = False
        self._break_drop_target_rect = None

        self.paths = PathManager()

        # ?????? ??????: ????? ??????
        self.engine = TransferEngine()

        # ???? ADB: ????? ???????? ??? ??????
        self.adb_engine = ADBEngine()

        # iPhone transfer is deliberately separate from the Android ADB engines.
        self._iphone_selected_paths = []
        self.iphone_transfer_service = IPhoneTransferService(self)
        self.iphone_transfer_service.stateChanged.connect(
            self.iphoneTransferChanged.emit
        )
        application = QGuiApplication.instance()
        if application is not None:
            application.aboutToQuit.connect(self.iphone_transfer_service.stop)
        self.wifi_receiver_discovery = WifiReceiverDiscovery(self)
        self.wifi_receiver_discovery.devicesChanged.connect(self._apply_wifi_receiver_devices)
        self.wifi_receiver_apk_download_server = WifiReceiverApkDownloadServer(
            build_wifi_receiver_apk_path(),
            port=8765,
        )
        if application is not None:
            application.aboutToQuit.connect(self.wifi_receiver_apk_download_server.stop)
        self.wifiReceiverProgressChanged.connect(self._on_wifi_receiver_progress)
        self.wifiReceiverFinished.connect(self._on_wifi_receiver_finished)
        if application is not None:
            application.aboutToQuit.connect(self.wifi_receiver_discovery.stop)

        # Native taskbar/shortcut protection is active only during the
        # password-protected fullscreen lock.
        self._windows_fullscreen_protection = WindowsFullscreenProtection()
        self._fullscreen_taskbar_timer = QTimer(self)
        self._fullscreen_taskbar_timer.setInterval(100)
        self._fullscreen_taskbar_timer.timeout.connect(
            self._windows_fullscreen_protection.enforce_locked_desktop
        )

        self.adb_engine.progressChanged.connect(
            self._progress
        )

        self.adb_engine.statusChanged.connect(
            self._transfer_status
        )

        self.adb_engine.logChanged.connect(
            self._transfer_log
        )

        self.adb_engine.statusChanged.connect(
            self._status
        )

        self.adb_engine.finished.connect(
            self._finished
        )

        self.engine.progressChanged.connect(
            self._progress
        )

        self.engine.statusChanged.connect(
            self._status
        )

        self.engine.finished.connect(
            self._finished
        )

        self.source_root = build_server_source_root()

        self.destination_root = Path(
            r"D:\games"
        )

        self._current_game = ""

        # ???? ADB ??????
        self.selected_device = ""
        self.selected_devices = []
        self._pubg_flash_source_serial = ""
        # Break Window Wi-Fi targets are isolated from global ADB phone selection.
        self._wifi_receiver_devices = []
        self._selected_break_targets = []
        self._wifi_receiver_operations = {}
        self._wifi_receiver_lock = threading.RLock()
        # Per-phone opt-in for the next successful game-data copy to appear in the
        # unique continuation register. This is independent of phone selection.
        self._continue_devices = set()
        # Independent opt-ins per physical handset.
        self._sync_devices = set()
        self._protected_path_devices = set()
        self._device_aliases = {}
        self._busy_deselected_device_keys = set()
        self._active_operations = {}
        self._operation_state = "IDLE"
        self._operation_busy = False
        self._transfer_paused = False
        self._device_info = {}

        # Official Android Wireless Debugging QR-pairing lifecycle.
        self._wireless_pairing_lock = threading.RLock()
        self._wireless_pairing_state_lock = threading.RLock()
        self._wireless_pairing_cancel_event = threading.Event()
        self._wireless_pairing_thread = None
        self._wireless_pairing_qr_path = ""
        self._wireless_pairing_password = ""
        self._wireless_pairing_state = {
            "status": "idle",
            "message": "جاهز لإضافة هاتف Android عبر QR.",
            "qr_url": "",
            "service_name": "",
            "device_serial": "",
        }

        # Legacy ADB-over-TCP is opt-in only: no transport changes occur during
        # normal USB/Wi-Fi discovery or until the user clicks the dedicated button.
        self._legacy_adb_wifi_lock = threading.RLock()
        self._legacy_adb_wifi_thread = None
        self._pending_adb_serial_remap = {}
        self._legacy_adb_wifi_state = {
            "status": "idle",
            "message": "حدد هاتف Android ثم اختر تفعيل الاتصال للأجهزة القديمة.",
            "device_serial": "",
            "ip": "",
        }

        self._last_adb_devices = []
        self._last_usb_devices = []
        self._usb_device_signature = ()
        self._usb_discovery_timer = QTimer(self)
        self._usb_discovery_timer.setInterval(1800)
        self._usb_discovery_timer.timeout.connect(self.refreshUsbStorageDevices)
        self._last_usb_devices = enumerate_removable_storage_devices()
        self._usb_device_signature = None
        self._usb_discovery_timer.start()

        self.current_source = "WIRELESS"
        self.custom_source_path = ""
        self._break_last_source_path = ""
        self.install_source_path = str(Path(r"D:\games") / "تثبيت")
        self._pubg_source_size = "Saved"
        self._selected_game_versions = {}
        self._oem_compatibility_checks_enabled = False
        self._dashboard_auto_scroll_enabled = True
        self._window_password_salt = bytes.fromhex(self._WINDOW_PASSWORD_DEFAULT_SALT_HEX)
        self._window_password_hash = self._WINDOW_PASSWORD_DEFAULT_HASH
        self._app_data_dir = (
            Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
            / "KafiaNetControlPro"
        )
        self._settings_file = self._app_data_dir / "settings.json"
        self._auth_session_file = self._app_data_dir / "login_session.bin"
        self._history_file = self._app_data_dir / "transfer_history.json"
        self._transfer_history = []
        self._device_first_seen = {}
        self._load_persistent_state()
        self._adb_discovery_lock = threading.Lock()
        self._adb_discovery_thread = None
        self.adbDiscoveryCompleted.connect(self._apply_adb_devices)
        try:
            apk_download_urls = self.wifi_receiver_apk_download_server.start()
            print(
                "WIFI RECEIVER APK DOWNLOAD SERVER STARTED:",
                " | ".join(apk_download_urls) or "No private IPv4 address was detected.",
            )
        except OSError as exc:
            print("WIFI RECEIVER APK DOWNLOAD SERVER START FAILED:", repr(exc))
        self.wifi_receiver_discovery.start()
        print("CONTROLLER READY")
        print("SOURCE:", self.source_root)
        print("DEST:", self.destination_root)

    def _load_persistent_state(self):
        """Load source selection, first-seen device timestamps and transfer history."""
        try:
            if self._settings_file.is_file():
                settings = json.loads(self._settings_file.read_text(encoding="utf-8"))
                self.custom_source_path = str(settings.get("custom_source_path") or "")
                self.install_source_path = str(
                    settings.get("install_source_path") or Path(r"D:\games") / "تثبيت"
                )
                saved_pubg_size = str(settings.get("pubg_source_size") or "Saved")
                if saved_pubg_size in ("Saved", "Medium", "Low"):
                    self._pubg_source_size = saved_pubg_size
                saved_versions = settings.get("selected_game_versions") or {}
                if isinstance(saved_versions, dict):
                    self._selected_game_versions = {
                        str(name): str(version)
                        for name, version in saved_versions.items()
                        if name in VERSIONED_GAME_NAMES and str(version).strip()
                    }
                self._oem_compatibility_checks_enabled = bool(
                    settings.get("oem_compatibility_checks_enabled", False)
                )
                self._dashboard_auto_scroll_enabled = bool(
                    settings.get("dashboard_auto_scroll_enabled", True)
                )
                saved_password_salt = str(settings.get("window_password_salt") or "")
                saved_password_hash = str(settings.get("window_password_hash") or "")
                if (
                    re.fullmatch(r"[0-9a-fA-F]{32}", saved_password_salt)
                    and re.fullmatch(r"[0-9a-fA-F]{64}", saved_password_hash)
                ):
                    self._window_password_salt = bytes.fromhex(saved_password_salt)
                    self._window_password_hash = saved_password_hash.lower()
                saved_seen = settings.get("device_first_seen") or {}
                self._device_first_seen = {
                    str(serial): float(timestamp)
                    for serial, timestamp in saved_seen.items()
                    if str(serial) and isinstance(timestamp, (int, float))
                }
                saved_aliases = settings.get("device_aliases") or {}
                if isinstance(saved_aliases, dict):
                    self._device_aliases = {
                        str(identity): str(alias).strip()
                        for identity, alias in saved_aliases.items()
                        if str(identity).strip() and str(alias).strip()
                        and len(str(alias).strip()) <= 32
                    }
                source = str(settings.get("source") or "WIRELESS").upper()
                if source == "USB":
                    self.current_source = "USB"
                    self.source_root = build_usb_source_root()
                elif source == "CUSTOM" and self.custom_source_path:
                    self.current_source = "CUSTOM"
                    self.source_root = Path(self.custom_source_path)
                else:
                    self.current_source = "WIRELESS"
                    self.source_root = build_server_source_root()
        except (OSError, ValueError, TypeError) as exc:
            print("SETTINGS LOAD WARNING:", exc)

        try:
            if self._history_file.is_file():
                payload = json.loads(self._history_file.read_text(encoding="utf-8"))
                if isinstance(payload, list):
                    self._transfer_history = [
                        item for item in payload if isinstance(item, dict)
                    ]
        except (OSError, ValueError, TypeError) as exc:
            print("TRANSFER HISTORY LOAD WARNING:", exc)

        if self._migrate_transfer_history():
            self._save_transfer_history()

    def _migrate_transfer_history(self):
        """Rename the legacy review label without auto-classifying repeat copies."""
        changed = False
        pending_failures = {}

        for entry in self._transfer_history:
            kind = str(entry.get("kind") or "")
            status = str(entry.get("status") or "")

            if kind == "تثبيت":
                if status == "اكتمل":
                    entry["status"] = "تم التثبيت"
                    changed = True
                elif status == "غير مكتمل":
                    entry["status"] = "فشل التثبيت"
                    changed = True
                continue

            if kind != "نسخ":
                continue

            # USB history has its own file counters and does not use the
            # per-phone Android continuation register.
            if str(entry.get("target_type") or "android") == "usb_storage":
                continue

            serial = str(entry.get("serial") or "")
            game = str(entry.get("game") or "")
            key = (serial, game) if serial and game else None

            # Preserve old visible rows under the new name. A plain repeated
            # "اكتمل" row stays successful; it is never auto-promoted.
            if status == "مراجعة":
                entry["status"] = "تكملة"
                status = "تكملة"
                changed = True

            message = str(entry.get("raw_message") or entry.get("message") or "")
            if status == "غير مكتمل" and any(
                marker in message.casefold()
                for marker in ("cancelled", "canceled", "تم إلغاء", "أُلغي", "ملغي")
            ):
                entry["status"] = "ملغي"
                changed = True
                continue

            if status in ("فشل", "غير مكتمل", "مساحة غير كافية"):
                if self._is_insufficient_storage_failure(message) and status != "مساحة غير كافية":
                    entry["status"] = "مساحة غير كافية"
                    changed = True
                if key is not None:
                    pending_failures.setdefault(key, []).append(entry)
                continue

            if status in ("اكتمل", "تكملة") and key is not None:
                # A later successful copy resolves earlier failed attempts for
                # this same phone/game without deleting their original rows.
                unresolved = pending_failures.pop(key, [])
                for failed_entry in unresolved:
                    failed_entry["status"] = "تمت المعالجة"
                    failed_entry["resolved"] = True
                    failed_entry["resolved_at"] = entry.get("date", "")
                    failed_entry["resolved_by"] = entry.get("id", "")
                    changed = True

        return changed

    def _save_settings(self):
        try:
            self._app_data_dir.mkdir(parents=True, exist_ok=True)
            payload = {
                "source": self.current_source,
                "custom_source_path": self.custom_source_path,
                "install_source_path": self.install_source_path,
                "pubg_source_size": self._pubg_source_size,
                "selected_game_versions": self._selected_game_versions,
                "oem_compatibility_checks_enabled": self._oem_compatibility_checks_enabled,
                "dashboard_auto_scroll_enabled": self._dashboard_auto_scroll_enabled,
                "window_password_salt": self._window_password_salt.hex(),
                "window_password_hash": self._window_password_hash,
                "device_first_seen": self._device_first_seen,
                "device_aliases": self._device_aliases,
            }
            temporary = self._settings_file.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8"
            )
            temporary.replace(self._settings_file)
            return True
        except (OSError, TypeError, ValueError) as exc:
            print("SETTINGS SAVE WARNING:", exc)
            return False

    def _save_transfer_history(self):
        try:
            self._app_data_dir.mkdir(parents=True, exist_ok=True)
            temporary = self._history_file.with_suffix(".tmp")
            temporary.write_text(
                json.dumps(self._transfer_history, ensure_ascii=False, indent=2),
                encoding="utf-8"
            )
            temporary.replace(self._history_file)
            return True
        except (OSError, TypeError, ValueError) as exc:
            print("TRANSFER HISTORY SAVE WARNING:", exc)
            self.messageChanged.emit("تعذر حفظ سجل النقل على هذا الكمبيوتر.")
            return False

    @Slot(result=str)
    def getPubgSourceSize(self):
        return self._pubg_source_size

    @Slot(str, result=bool)
    def setPubgSourceSize(self, value):
        selected = str(value or "").strip()
        if selected not in ("Saved", "Medium", "Low"):
            self.messageChanged.emit("حجم PUBG المحدد غير معروف.")
            return False
        if selected != self._pubg_source_size:
            self._pubg_source_size = selected
            self._save_settings()
            self.pubgSourceSizeChanged.emit(selected)
            labels = {"Saved": "كامل", "Medium": "متوسط", "Low": "منخفض"}
            self.messageChanged.emit("تم اختيار حجم PUBG: " + labels[selected])
        return True


    @Slot(str, result=bool)
    def isWirelessAdbSerial(self, serial):
        """Expose one authoritative wireless-ADB serial check to the QML button."""
        return is_wireless_adb_serial(serial)


    @Slot(str, bool, result=bool)
    def setPubgFlashSourceForDevice(self, serial, selected):
        """Select an OTG-connected phone as a PUBG source; this never starts a transfer."""
        serial = str(serial or "").strip()
        info = self._device_info.get(serial, {})
        if not serial or not info or info.get("type") == "usb_storage":
            self.messageChanged.emit("اختر هاتف Android متصلًا أولًا.")
            return False
        if serial not in self.selected_devices:
            self.messageChanged.emit("حدد الهاتف أولًا قبل اختيار FLASH مصدرًا.")
            return False
        if not is_wireless_adb_serial(serial):
            self.messageChanged.emit("FLASH يعمل عبر Wireless ADB فقط: استخدم IP:port أو Android 11+ Wireless debugging.")
            return False
        active = self._active_operations.get(serial)
        if active and not active.get("completed", False):
            self.messageChanged.emit("لا يمكن تغيير مصدر FLASH أثناء وجود عملية على الهاتف.")
            return False
        next_serial = serial if bool(selected) else ""
        if next_serial == self._pubg_flash_source_serial:
            return True
        self._pubg_flash_source_serial = next_serial
        self.pubgFlashSourceChanged.emit(next_serial)
        self.messageChanged.emit(
            "تم تحديد FLASH مصدرًا لـ PUBG. اضغط «نسخ» في بطاقة PUBG لفتح المساعد واختيار مجلد games."
            if next_serial else "تم إلغاء تحديد FLASH كمصدر لـ PUBG."
        )
        return True

    @Slot(str, result=bool)
    def startPubgFlashForDevice(self, serial):
        """Backward-compatible UI entry point: FLASH selects the source only."""
        return self.setPubgFlashSourceForDevice(serial, True)

    def _begin_pubg_flash_transfer(self, serial):
        """Begin phone-local OTG transfer only after the PUBG Copy button is pressed."""
        serial = str(serial or "").strip()
        info = self._device_info.get(serial, {})
        if not serial or not info or info.get("type") == "usb_storage":
            self.messageChanged.emit("هاتف FLASH المحدد لم يعد متصلًا.")
            return False
        if serial not in self.selected_devices:
            self.messageChanged.emit("أعد تحديد هاتف FLASH قبل بدء النسخ.")
            return False
        if not is_wireless_adb_serial(serial):
            self.messageChanged.emit("اتصال FLASH اللاسلكي غير متاح؛ أعد توصيل الهاتف عبر Wireless debugging.")
            return False
        active = self._active_operations.get(serial)
        if active and not active.get("completed", False):
            self.messageChanged.emit("هذا الهاتف ينفذ عملية أخرى؛ انتظر اكتمالها قبل FLASH.")
            return False
        package_name = ADB_PACKAGE_IDS.get("PUBG Mobile")
        destination = ADB_GAME_DESTINATIONS.get("PUBG Mobile")
        if package_name != "com.tencent.ig" or not destination:
            self.messageChanged.emit("وجهة PUBG Saved المعتمدة غير متاحة في هذا الإصدار.")
            return False
        job_id = secrets.token_hex(12)
        session_token = secrets.token_hex(24)
        operation = {
            "serial": serial,
            "model": str(info.get("display_name") or info.get("name") or info.get("model") or serial),
            "device_name": str(info.get("display_name") or info.get("name") or info.get("model") or serial),
            "target_type": "android",
            "units": 1,
            "unit_price": 500,
            "billing_value": 500,
            "game": "PUBG Mobile",
            "continue_requested": serial in self._continue_devices,
            "game_version": "",
            "kind": "copy",
            "source": "OTG://games/PUBG/Saved",
            "source_root": "فلاشة OTG المتصلة بالهاتف",
            "destination": destination,
            "target_package": package_name,
            "transfer_backend": "pubg_flash",
            "flash_job_id": job_id,
            "flash_session_token": session_token,
            "flash_source_size": self._pubg_source_size,
            "sync_enabled": serial in self._sync_devices,
            "protected_path_requested": False,
            "phase": "pubg_flash_picker",
            "status": "بانتظار اختيار مجلد games من الفلاشة",
            "percent": 0,
            "operation": "اختيار مجلد games من فلاشة OTG",
            "speed": "--",
            "eta": "--",
            "error": "",
            "completed": False,
            "cancelled": False,
            "history_recorded": False,
            "source_label": "FLASH — OTG",
        }
        self.messageChanged.emit("بدأ نسخ PUBG من FLASH. اختر مجلد games من الفلاشة على الهاتف.")
        self._start_operation(operation)
        return True

    def _find_version_apk(self, version_root):
        if not version_root or not Path(version_root).is_dir():
            return None
        try:
            candidates = [
                item for item in Path(version_root).iterdir()
                if item.is_file() and item.suffix.casefold() in (".apk", ".apks", ".xapk")
            ]
        except OSError:
            return None
        priority = {".apk": 0, ".xapk": 1, ".apks": 2}
        candidates.sort(
            key=lambda item: (
                priority.get(item.suffix.casefold(), 9),
                item.name.casefold()
            )
        )
        return candidates[0] if candidates else None

    def _configured_gta_iv_source(self):
        config = get_game("GTA IV") or {}
        configured_source = str(config.get("source") or "").strip()
        if not configured_source:
            return None
        source = Path(configured_source).expanduser()
        if not source.is_absolute():
            source = Path(self.source_root) / source
        return source

    @staticmethod
    def _gta_iv_source_info(source_root):
        try:
            return resolve_gta_iv_sources(source_root)
        except (OSError, RuntimeError, TypeError, ValueError):
            return None

    def _game_version_entry(self, game_name, version_name):
        wanted = str(version_name or "").strip().casefold()
        if not wanted:
            return None
        for entry in self.getGameVersions(game_name):
            if str(entry.get("name") or "").strip().casefold() == wanted:
                return entry
        return None

    def _version_entry_path(self, game_name, game_root, entry):
        if not entry:
            return None
        # Preserve the caller's original Windows path spelling (including short
        # 8.3 paths such as RUNNER~1). Resolve only for containment checks; using
        # the resolved path as the returned source breaks exact-path routing.
        candidate = Path(str(entry.get("path") or "")).expanduser()
        try:
            resolved_candidate = candidate.resolve(strict=True)
            if not resolved_candidate.is_dir():
                return None
            root = Path(game_root).resolve(strict=True)
            resolved_candidate.relative_to(root)
            return candidate
        except (OSError, RuntimeError, ValueError):
            if game_name == "Grand Theft Auto" and entry.get("installType") == "gta_iv_private":
                configured = self._configured_gta_iv_source()
                try:
                    if configured and candidate.resolve(strict=True) == configured.resolve(strict=True):
                        return candidate
                except (OSError, RuntimeError, ValueError):
                    pass
            return None

    def _package_id_for_version(self, game_name, version_root):
        if game_name == "eFootball":
            return ADB_PACKAGE_IDS.get("eFootball", "")
        if game_name == "Grand Theft Auto" and self._gta_iv_source_info(version_root):
            return GTA_IV_PACKAGE
        apk = self._find_version_apk(version_root)
        return _extract_apk_package_name(apk) if apk else ""

    def _resolve_selected_game_version(self, game_name, game_root, notify=True):
        if game_name not in VERSIONED_GAME_NAMES:
            return game_root
        selected_name = str(self._selected_game_versions.get(game_name) or "").strip()
        if not selected_name:
            if notify:
                self.messageChanged.emit(
                    "افتح بطاقة " + game_name + " واختر الإصدار قبل تنفيذ العملية."
                )
            return None
        entry = self._game_version_entry(game_name, selected_name)
        selected_folder = self._version_entry_path(game_name, game_root, entry)
        if selected_folder is None:
            if notify:
                self.messageChanged.emit(
                    "الإصدار المحدد لم يعد موجودًا أو خرج عن مصدر اللعبة: " + selected_name
                )
            return None
        return selected_folder

    def _read_installed_android_game_layout(self, serial, package_id):
        """Read the installed package identity before choosing official Android folders."""
        package_id = str(package_id or "").strip()
        if not package_id:
            raise ValueError("Package ID فارغ.")

        pm_result = self.adb_engine._run(
            ["-s", str(serial), "shell", "pm", "path", package_id],
            timeout=25,
        )
        pm_text = "\n".join(
            str(getattr(pm_result, key, "") or "")
            for key in ("stdout", "stderr")
        ).strip()
        dumpsys_result = self.adb_engine._run(
            ["-s", str(serial), "shell", "dumpsys", "package", package_id],
            timeout=30,
        )
        dumpsys_text = "\n".join(
            str(getattr(dumpsys_result, key, "") or "")
            for key in ("stdout", "stderr")
        ).strip()
        identity = parse_installed_package_identity(pm_text, dumpsys_text)
        if identity.get("installed") != "true":
            raise ValueError(
                "التطبيق غير مثبت على الهاتف (pm path لم يُرجع base.apk). "
                "Package ID: " + package_id
            )
        expected_data_dir = "/data/user/0/" + package_id
        expected_data_dir_user_de = "/data/user_de/0/" + package_id
        if identity.get("data_dir") not in (expected_data_dir, expected_data_dir_user_de):
            raise ValueError(
                "مسار بيانات التطبيق لا يطابق Package ID؛ رفضنا التخمين: "
                + str(identity.get("data_dir") or "غير معروف")
            )
        mode = detect_android_storage_mode(
            package_id,
            identity.get("version_name") or "",
        )
        layout = resolve_android_game_storage_layout(package_id, mode)
        if layout.installer_managed:
            raise ValueError(
                "هذا التطبيق يملك مُثبّتًا خاصًا يكتب إلى التخزين المحمي؛ "
                "لا يجوز دفع الملفات مباشرة عبر ADB."
            )
        return layout

    def _discovered_folder_package_id(self, game_name, source_path=None):
        """Resolve an unconfigured card's app ID from APK metadata in its own folder."""
        try:
            if source_path:
                game_root = resolve_dashboard_game_child(self.source_root, source_path)
            else:
                source_root = Path(self.source_root).resolve()
                game_root = find_game_folder(source_root, str(game_name))
                if game_root is None:
                    self.messageChanged.emit("لم يتم العثور على مجلد اللعبة: " + str(game_name))
                    return ""
                game_root = Path(game_root).resolve(strict=True)
                game_root.relative_to(source_root)
                if game_root == source_root or not game_root.is_dir():
                    raise ValueError("Invalid discovered game folder.")
        except (OSError, RuntimeError, ValueError, TypeError):
            self.messageChanged.emit(
                "مجلد اللعبة المحدد غير صالح أو خارج مصدر الألعاب الحالي: " + str(game_name)
            )
            return ""

        try:
            apk_files = sorted(
                (
                    item for item in game_root.rglob("*")
                    if item.is_file()
                    and item.suffix.casefold() in (".apk", ".xapk", ".apks")
                ),
                key=lambda item: (
                    0 if item.suffix.casefold() == ".apk" else
                    1 if item.suffix.casefold() == ".xapk" else 2,
                    str(item.relative_to(game_root)).casefold(),
                ),
            )
        except OSError:
            apk_files = []

        package_ids = []
        for apk_file in apk_files:
            package_id = _extract_apk_package_name(apk_file)
            if package_id and package_id not in package_ids:
                package_ids.append(package_id)
                if len(package_ids) > 1:
                    break

        if len(package_ids) == 1:
            return package_ids[0]
        if len(package_ids) > 1:
            self.messageChanged.emit(
                "يحتوي المجلد " + str(game_name)
                + " على أكثر من Package ID مختلف؛ لن أخمّن أي تطبيق للتشغيل أو الإغلاق أو الإزالة."
            )
            return ""

        self.messageChanged.emit(
            "تعذر تحديد Package ID للمجلد " + str(game_name)
            + ": لم يتم العثور على APK صالح بداخله."
        )
        return ""

    def _selected_game_package_id(self, game_name, source_path=None):
        if source_path:
            return self._discovered_folder_package_id(game_name, source_path)
        if game_name not in VERSIONED_GAME_NAMES:
            configured_package_id = ADB_PACKAGE_IDS.get(game_name, "")
            if configured_package_id:
                return configured_package_id
            return self._discovered_folder_package_id(game_name)

        try:
            game_root = find_game_folder(self.source_root, game_name)
        except (OSError, RuntimeError):
            game_root = None
        if game_root is None:
            self.messageChanged.emit("لم يتم العثور على مجلد اللعبة: " + game_name)
            return ""
        version_root = self._resolve_selected_game_version(game_name, game_root)
        if version_root is None:
            return ""
        package_id = self._package_id_for_version(game_name, version_root)
        if not package_id:
            self.messageChanged.emit(
                "تعذر تحديد Package ID الحقيقي للإصدار "
                + version_root.name
                + " من ملف APK؛ لن أنفذ عملية على مسار تخميني."
            )
        return package_id

    @Slot(str, result=list)
    def getGameVersions(self, game_name):
        game_name = str(game_name or "")
        if game_name not in VERSIONED_GAME_NAMES:
            return []
        try:
            game_root = find_game_folder(self.source_root, game_name)
            if game_root is None:
                return []
            folders = [item for item in game_root.iterdir() if item.is_dir()]
        except OSError as exc:
            print("GAME VERSION DISCOVERY FAILED:", game_name, exc)
            return []

        def version_sort_key(folder):
            years = re.findall(r"(?:19|20)\d{2}", folder.name)
            return (int(years[-1]) if years else -1, folder.name.casefold())

        result = []
        seen_paths = set()

        def append_version(folder, display_name=None, external_private=False):
            try:
                # Keep the source path exactly as discovered by the library
                # scanner. resolved_folder is used for trust/duplicate checks only.
                folder = Path(folder).expanduser()
                resolved_folder = folder.resolve(strict=True)
                children = list(folder.iterdir())
            except (OSError, RuntimeError):
                return
            if folder.is_symlink() or not resolved_folder.is_dir():
                return
            if not external_private:
                try:
                    resolved_folder.relative_to(Path(game_root).resolve(strict=True))
                except (OSError, RuntimeError, ValueError):
                    return
            if str(resolved_folder).casefold() in seen_paths:
                return
            seen_paths.add(str(resolved_folder).casefold())
            apk = self._find_version_apk(folder)
            image_candidates = sorted(
                (
                    item for item in children
                    if item.is_file()
                    and item.suffix.casefold() in (".jpg", ".jpeg", ".png", ".webp")
                ),
                key=lambda item: (
                    0 if item.name.casefold() in ("folder.jpg", "folder.jpeg", "folder.png") else 1,
                    item.name.casefold()
                )
            )
            image_path = image_candidates[0] if image_candidates else None
            data_folder = self._find_case_insensitive_child_directory(folder, "data")
            obb_folder = self._find_case_insensitive_child_directory(folder, "obb")
            gta_iv_sources = (
                self._gta_iv_source_info(folder)
                if game_name == "Grand Theft Auto" else None
            )
            install_type = "gta_iv_private" if gta_iv_sources else (
                "apk" if apk else "unknown"
            )
            package_id = (
                GTA_IV_PACKAGE if gta_iv_sources
                else self._package_id_for_version(game_name, folder)
            )
            result.append({
                "name": display_name or folder.name,
                "path": str(folder),
                "image": QUrl.fromLocalFile(str(image_path)).toString() if image_path else "",
                "apkName": apk.name if apk else "",
                "hasApk": bool(apk),
                "hasData": data_folder is not None and any(data_folder.iterdir()),
                "hasObb": obb_folder is not None and any(obb_folder.iterdir()),
                "hasIso": bool(gta_iv_sources),
                "hasTitleUpdate": bool(gta_iv_sources),
                "sourceLabel": "ISO + Title Update 8" if gta_iv_sources else "",
                "installType": install_type,
                "packageId": package_id,
                "externalSource": bool(external_private),
            })

        for folder in sorted(folders, key=version_sort_key, reverse=True):
            append_version(folder)

        # GTA IV is an installable private-storage edition of the Grand Theft
        # Auto library. Its configured source may live outside the GTA folder;
        # expose it as another version tile instead of a separate dashboard card.
        if game_name == "Grand Theft Auto":
            configured_gta_iv = self._configured_gta_iv_source()
            if configured_gta_iv and self._gta_iv_source_info(configured_gta_iv):
                append_version(
                    configured_gta_iv,
                    display_name="GTA IV",
                    external_private=True,
                )
        return result

    @Slot(str, result="QVariantMap")
    def getSelectedGameVersionDetails(self, game_name):
        selected = self.getSelectedGameVersion(game_name)
        entry = self._game_version_entry(str(game_name or ""), selected)
        return dict(entry or {})

    @Slot(str, result=str)
    def getSelectedGameVersion(self, game_name):
        return str(self._selected_game_versions.get(str(game_name or "")) or "")

    @Slot(str, str, result=bool)
    def selectGameVersion(self, game_name, version_name):
        game_name = str(game_name or "")
        version_name = str(version_name or "").strip()
        if game_name not in VERSIONED_GAME_NAMES or not version_name:
            self.messageChanged.emit("اختيار اللعبة أو الإصدار غير صالح.")
            return False
        game_root = find_game_folder(self.source_root, game_name)
        entry = self._game_version_entry(game_name, version_name)
        version_root = self._version_entry_path(game_name, game_root, entry)
        if version_root is None:
            self.messageChanged.emit(
                "لم يتم العثور على الإصدار المطلوب داخل مكتبة اللعبة: " + version_name
            )
            return False
        selected_name = str(entry.get("name") or version_root.name)
        self._selected_game_versions[game_name] = selected_name
        self._save_settings()
        self.selectedGameVersionChanged.emit(game_name, selected_name)
        self.messageChanged.emit(
            "تم تحديد " + game_name + " — الإصدار " + selected_name
        )
        return True

    @Slot(result=bool)
    def getOemCompatibilityChecksEnabled(self):
        return bool(self._oem_compatibility_checks_enabled)

    @Slot(bool, result=bool)
    def setOemCompatibilityChecksEnabled(self, enabled):
        selected = bool(enabled)
        if selected != self._oem_compatibility_checks_enabled:
            self._oem_compatibility_checks_enabled = selected
            self._save_settings()
            self.messageChanged.emit(
                "تم تفعيل فحص توافق الشركات الحقيقي."
                if selected
                else "تم تعطيل فحص توافق الشركات."
            )
        return True

    @Slot(result=bool)
    def getDashboardAutoScrollEnabled(self):
        return bool(self._dashboard_auto_scroll_enabled)

    @Slot(bool, result=bool)
    def setDashboardAutoScrollEnabled(self, enabled):
        selected = bool(enabled)
        if selected != self._dashboard_auto_scroll_enabled:
            previous = self._dashboard_auto_scroll_enabled
            self._dashboard_auto_scroll_enabled = selected
            if not self._save_settings():
                self._dashboard_auto_scroll_enabled = previous
                return False
            self.dashboardAutoScrollEnabledChanged.emit(selected)
            self.messageChanged.emit(
                "تم تفعيل التمرير التلقائي في مكتبة الألعاب."
                if selected else "تم إيقاف التمرير التلقائي في مكتبة الألعاب."
            )
        return True

    @staticmethod
    def _data_backup_password_valid(password):
        candidate = hashlib.sha256(
            str(password or "").encode("utf-8")
        ).hexdigest()
        return hmac.compare_digest(
            candidate, AppController._DATA_BACKUP_PASSWORD_SHA256
        )

    @Slot(str, result=bool)
    def exportDeviceHistoryBackup(self, password):
        if not self._data_backup_password_valid(password):
            self.messageChanged.emit("كلمة مرور تصدير البيانات غير صحيحة.")
            return False

        try:
            selected = QFileDialog.getSaveFileName(
                None,
                "تصدير قاعدة الأجهزة وسجل النقل",
                str(Path.home() / "CNPlayHub_Device_History_Backup.json"),
                "JSON Files (*.json)"
            )
            target = selected[0] if isinstance(selected, (tuple, list)) else selected
            target = str(target or "").strip()
            if not target:
                return False

            # The export is intentionally plain JSON. The password protects
            # the import/export actions only; saved data is not encrypted.
            payload = {
                "format": "cn-playhub-device-history",
                "schema_version": 1,
                "exported_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "devices": {
                    "first_seen": self._device_first_seen,
                    "aliases": self._device_aliases,
                },
                "transfer_history": self._transfer_history,
            }
            destination = Path(target).expanduser()
            destination.parent.mkdir(parents=True, exist_ok=True)
            temporary = destination.with_name(destination.name + ".tmp")
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8"
            )
            temporary.replace(destination)
            self.messageChanged.emit("تم تصدير قاعدة الأجهزة وسجل النقل بنجاح.")
            return True
        except (OSError, TypeError, ValueError) as exc:
            print("DEVICE/HISTORY BACKUP EXPORT FAILED:", repr(exc))
            self.messageChanged.emit("تعذر تصدير قاعدة الأجهزة والسجل: " + str(exc))
            return False

    @Slot(str, result=bool)
    def importDeviceHistoryBackup(self, password):
        if not self._data_backup_password_valid(password):
            self.messageChanged.emit("كلمة مرور استيراد البيانات غير صحيحة.")
            return False

        try:
            selected = QFileDialog.getOpenFileName(
                None,
                "استيراد قاعدة الأجهزة وسجل النقل",
                str(Path.home()),
                "JSON Files (*.json)"
            )
            source = selected[0] if isinstance(selected, (tuple, list)) else selected
            source = str(source or "").strip()
            if not source:
                return False

            source_path = Path(source).expanduser()
            if not source_path.is_file() or source_path.stat().st_size > 64 * 1024 * 1024:
                raise ValueError("ملف النسخة الاحتياطية غير موجود أو حجمه يتجاوز 64 MB.")

            payload = json.loads(source_path.read_text(encoding="utf-8"))
            if (
                not isinstance(payload, dict)
                or payload.get("format") != "cn-playhub-device-history"
                or payload.get("schema_version") != 1
            ):
                raise ValueError("صيغة ملف النسخة الاحتياطية أو إصداره غير مدعوم.")

            devices = payload.get("devices")
            if not isinstance(devices, dict):
                raise ValueError("قسم قاعدة الأجهزة غير صالح.")
            first_seen_source = devices.get("first_seen") or {}
            aliases_source = devices.get("aliases") or {}
            history_source = payload.get("transfer_history")

            if not isinstance(first_seen_source, dict) or len(first_seen_source) > 10000:
                raise ValueError("بيانات تواريخ الأجهزة غير صالحة.")
            if not isinstance(aliases_source, dict) or len(aliases_source) > 10000:
                raise ValueError("أسماء الأجهزة المحفوظة غير صالحة.")
            if not isinstance(history_source, list) or len(history_source) > 100000:
                raise ValueError("سجل النقل غير صالح أو كبير جداً.")
            if not all(isinstance(item, dict) for item in history_source):
                raise ValueError("يحتوي سجل النقل على صفوف غير صالحة.")

            imported_seen = {}
            for serial, timestamp in first_seen_source.items():
                key = str(serial).strip()
                if (
                    not key or len(key) > 256
                    or isinstance(timestamp, bool)
                    or not isinstance(timestamp, (int, float))
                    or not 0 < float(timestamp) < 1000000000000
                ):
                    continue
                imported_seen[key] = float(timestamp)

            imported_aliases = {}
            for identity, alias in aliases_source.items():
                key = str(identity).strip()
                value = str(alias).strip()
                if key and len(key) <= 512 and value and len(value) <= 32:
                    imported_aliases[key] = value

            previous_seen = self._device_first_seen
            previous_aliases = self._device_aliases
            previous_history = self._transfer_history
            self._device_first_seen = imported_seen
            self._device_aliases = imported_aliases
            self._transfer_history = list(history_source)
            self._migrate_transfer_history()

            settings_saved = self._save_settings()
            history_saved = self._save_transfer_history()
            if not settings_saved or not history_saved:
                self._device_first_seen = previous_seen
                self._device_aliases = previous_aliases
                self._transfer_history = previous_history
                self._save_settings()
                self._save_transfer_history()
                raise OSError("تعذر حفظ كل البيانات المستوردة؛ تمت استعادة البيانات السابقة.")
            self.transferHistoryChanged.emit(list(reversed(self._transfer_history)))
            self.refreshADBDevices()
            self.messageChanged.emit(
                "تم استيراد قاعدة الأجهزة وسجل النقل بنجاح. "
                "لم تتغير إعدادات الدخول أو بقية إعدادات التطبيق."
            )
            return True
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            print("DEVICE/HISTORY BACKUP IMPORT FAILED:", repr(exc))
            self.messageChanged.emit("تعذر استيراد قاعدة الأجهزة والسجل: " + str(exc))
            return False

    @Slot(str, result="QVariantMap")
    def inspectDeviceCompatibility(self, serial):
        if not self._oem_compatibility_checks_enabled:
            return {
                "ok": False,
                "message": "فحص توافق الشركات معطل من الإعدادات.",
            }

        serial = str(serial or "").strip()
        if not serial:
            return {
                "ok": False,
                "message": "حدد هاتف Android متصلاً أولاً.",
            }

        inspect = getattr(self.adb_engine, "inspect_device_compatibility", None)
        if not callable(inspect):
            return {
                "ok": False,
                "message": "أداة فحص ADB الفعلية غير متاحة في هذا الإصدار.",
            }

        try:
            result = dict(inspect(serial) or {})
        except Exception as exc:
            return {
                "ok": False,
                "message": "تعذر إكمال فحص ADB: " + str(exc),
            }

        if result.get("ok"):
            info = dict(self._device_info.get(serial, {}))
            info.update({
                "serial": serial,
                "manufacturer": str(result.get("manufacturer") or info.get("manufacturer") or ""),
                "model": str(result.get("model") or info.get("model") or ""),
                "name": str(result.get("model") or info.get("name") or serial),
            })
            self._device_info[serial] = info
        return result

    def _source_label(self):
        return {
            "WIRELESS": "LAN",
            "USB": "HDD",
            "CUSTOM": "مخصص"
        }.get(self.current_source, self.current_source)

    @Slot(result="QVariantMap")
    def getSourceState(self):
        return {
            "source": self.current_source,
            "path": str(self.source_root),
            "exists": bool(str(self.source_root)),
            "customPath": self.custom_source_path,
        }

    @Slot(result=list)
    def getDashboardGames(self):
        """Return the fixed cards and all currently discovered source folders."""
        return discover_dashboard_games(
            self.source_root,
            flash_source_root=build_usb_source_root(),
        )

    @Slot(str, result=list)
    def getDashboardGameChildren(self, source_path):
        """List only immediate game subfolders that have an image beside them."""
        try:
            supplied = Path(str(source_path or "")).expanduser()
            if supplied.is_symlink():
                return []
            root = Path(self.source_root).resolve(strict=True)
            parent = supplied.resolve(strict=True)
            parent.relative_to(root)
            if parent == root or not parent.is_dir():
                return []
        except (OSError, RuntimeError, ValueError, TypeError):
            return []

        image_extensions = {".jpg", ".jpeg", ".png", ".webp"}
        preferred_names = {
            "folder.jpg": 0, "folder.jpeg": 1, "folder.png": 2,
            "folder.webp": 3, "cover.jpg": 4, "cover.png": 5,
            "poster.jpg": 6, "poster.png": 7,
        }
        palette = (
            "#00D9FF", "#8A5CFF", "#00B894", "#FF9F1C",
            "#F5C542", "#28A8F4", "#FF4D4D", "#9B59B6",
        )
        cards = []
        try:
            children = sorted(parent.iterdir(), key=lambda item: item.name.casefold())
        except OSError:
            return []

        for child in children:
            try:
                if child.is_symlink() or not child.is_dir():
                    continue
                resolved_child = child.resolve(strict=True)
                resolved_child.relative_to(parent)
                image_files = [
                    item for item in child.iterdir()
                    if (
                        not item.is_symlink()
                        and item.is_file()
                        and item.suffix.casefold() in image_extensions
                    )
                ]
            except (OSError, RuntimeError, ValueError):
                continue

            if not image_files:
                continue
            image_files.sort(
                key=lambda item: (
                    preferred_names.get(item.name.casefold(), 100),
                    item.name.casefold()
                )
            )
            digest = hashlib.sha1(
                child.name.encode("utf-8", errors="replace")
            ).digest()
            color_index = int.from_bytes(digest[:4], "big") % len(palette)
            cards.append({
                "name": child.name,
                "sourcePath": str(resolved_child),
                "imageSource": QUrl.fromLocalFile(str(image_files[0])).toString(),
                "color": palette[color_index],
                "isCustom": True,
                "sourceExists": True,
            })
        return cards

    @Slot(str, result=bool)
    def openDashboardFolder(self, source_path):
        """Open only a real folder that belongs to the active source root."""
        try:
            root = Path(self.source_root).resolve()
            source = Path(str(source_path or "")).resolve(strict=True)
            source.relative_to(root)
            if source == root or not source.is_dir():
                raise ValueError("Not a child directory.")
        except (OSError, ValueError, TypeError):
            self.messageChanged.emit("مسار المجلد غير صالح أو خارج مصدر الألعاب المحدد.")
            return False
        return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(source))))

    @Slot(str, result=bool)
    def hasDiscoveredAndroidFolders(self, source_path):
        """Return whether a discovered game folder contains a safe data/obb subtree."""
        try:
            source_root = Path(self.source_root).resolve()
            source = Path(str(source_path or "")).resolve(strict=True)
            source.relative_to(source_root)
            if source == source_root or not source.is_dir():
                raise ValueError("Invalid discovered source.")
        except (OSError, RuntimeError, ValueError, TypeError):
            return False

        for child_name in ("data", "obb"):
            child = self._find_case_insensitive_child_directory(source, child_name)
            if child is None:
                continue
            try:
                resolved = child.resolve(strict=True)
                resolved.relative_to(source)
                if resolved.is_dir():
                    return True
            except (OSError, RuntimeError, ValueError):
                # Do not advertise an Android data tree whose real path escapes
                # the selected game's own folder.
                continue
        return False

    @Slot(str, str, result=bool)
    @Slot(str, str, str, result=bool)
    def copyDiscoveredFolder(self, source_path, game_name, android_destination=""):
        """Copy discovered data/obb trees to their package-specific Android roots.

        A third argument retains the manual destination path for ordinary
        discovered folders that do not contain Android data/obb directories.
        """
        name = str(game_name or "").strip()
        if not name or name in (".", "..") or "/" in name or "\\" in name:
            self.messageChanged.emit("اسم المجلد غير صالح.")
            return False

        try:
            source_root = Path(self.source_root).resolve()
            source = Path(str(source_path or "")).resolve(strict=True)
            source.relative_to(source_root)
            if source == source_root or not source.is_dir() or source.name != name:
                raise ValueError("Source/name mismatch.")
        except (OSError, RuntimeError, ValueError, TypeError):
            self.messageChanged.emit("مجلد اللعبة غير موجود داخل مصدر الألعاب الحالي.")
            return False

        target_serials = list(self.selected_devices)
        if not target_serials and self.selected_device:
            target_serials = [self.selected_device]
        if not target_serials:
            self._reject_operation("حدد هاتفًا أو فلاشة قبل نسخ المجلد المكتشف.")
            return False

        android_targets = [
            serial for serial in target_serials
            if self._device_info.get(serial, {}).get("type") != "usb_storage"
        ]
        copy_parts = []
        target_package = ""
        remote_destination = str(android_destination or "").strip().replace("\\", "/")
        auto_android_tree = False

        if android_targets:
            discovered_parts = []
            for child_name, destination_root, label in (
                ("data", "/sdcard/Android/data/", "بيانات اللعبة"),
                ("obb", "/sdcard/Android/obb/", "ملفات OBB"),
            ):
                child_folder = self._find_case_insensitive_child_directory(
                    source, child_name
                )
                if child_folder is None:
                    continue
                try:
                    child_folder = child_folder.resolve(strict=True)
                    child_folder.relative_to(source)
                    if not child_folder.is_dir():
                        raise ValueError("Not a directory.")
                except (OSError, RuntimeError, ValueError):
                    self.messageChanged.emit(
                        "مجلد " + child_name + " يخرج عن مجلد اللعبة أو ليس مجلدًا صالحًا: "
                        + str(child_folder)
                    )
                    return False
                discovered_parts.append((child_name, child_folder, destination_root, label))

            if discovered_parts:
                # The APK/XAPK metadata is the only accepted source of the app ID.
                # Never derive a package ID from the card name or folder name.
                target_package = self._discovered_folder_package_id(name)
                if not target_package:
                    return False

                for child_name, child_folder, destination_root, label in discovered_parts:
                    package_child = self._find_case_insensitive_child_directory(
                        child_folder, target_package
                    )
                    if package_child is not None:
                        try:
                            package_child = package_child.resolve(strict=True)
                            package_child.relative_to(child_folder)
                            if not package_child.is_dir():
                                raise ValueError("Not a directory.")
                        except (OSError, RuntimeError, ValueError):
                            self.messageChanged.emit(
                                "مجلد الحزمة داخل " + child_name
                                + " غير صالح أو خارج مجلد المصدر."
                            )
                            return False
                        child_folder = package_child

                    copy_parts.append({
                        "source": str(child_folder),
                        "destination": destination_root + target_package + "/",
                        "label": label,
                    })

                if not copy_parts:
                    self.messageChanged.emit(
                        "لم يتم العثور على مجلد data أو obb صالح داخل: " + str(source)
                    )
                    return False
                remote_destination = copy_parts[0]["destination"]
                auto_android_tree = True
            else:
                # Keep the old manual-path workflow for ordinary discovered
                # folders that do not contain Android data/obb subdirectories.
                unsafe_characters = any(
                    ord(character) < 32
                    or character in {chr(34), chr(39), chr(96), "$", ";", "&", "|", "<", ">", "*", "?"}
                    for character in remote_destination
                )
                remote_parts = remote_destination.rstrip("/").split("/")
                if (
                    not remote_destination.startswith("/sdcard/")
                    or len(remote_parts) < 3
                    or any(part in ("", ".", "..") for part in remote_parts[1:])
                    or unsafe_characters
                ):
                    self.messageChanged.emit(
                        "أدخل وجهة Android صريحة تبدأ بـ /sdcard/ ولا تحتوي على . أو .. "
                        "أو رموز غير مسموحة."
                    )
                    return False
                remote_destination = remote_destination.rstrip("/") + "/"

        live_usb = {}
        if any(
            self._device_info.get(serial, {}).get("type") == "usb_storage"
            for serial in target_serials
        ):
            try:
                live_usb = {
                    str(item.get("serial") or ""): item
                    for item in enumerate_removable_storage_devices()
                }
            except Exception as exc:
                print("DISCOVERED FOLDER USB VERIFY FAILED:", exc)

        started = 0
        for serial in target_serials:
            device_info = self._device_info.get(serial, {})
            target_type = str(device_info.get("type") or "android")
            device_name = str(
                device_info.get("display_name")
                or device_info.get("name")
                or device_info.get("model")
                or serial
            )
            existing = self._active_operations.get(serial)
            if existing and not existing.get("completed", False):
                self.messageChanged.emit("الجهاز لديه عملية نقل قيد التنفيذ: " + serial)
                continue

            if target_type == "usb_storage":
                live_device = live_usb.get(serial)
                if live_device is None:
                    self.messageChanged.emit("الفلاشة غير متصلة أو تغيرت وحدتها: " + device_name)
                    continue
                target_root = Path(str(live_device.get("root") or ""))
                if not target_root.is_dir():
                    self.messageChanged.emit("مسار الفلاشة غير متاح: " + str(target_root))
                    continue
                source_drive = os.path.splitdrive(os.path.abspath(str(source)))[0].casefold()
                target_drive = os.path.splitdrive(os.path.abspath(str(target_root)))[0].casefold()
                if source_drive and source_drive == target_drive:
                    self.messageChanged.emit(
                        "المصدر والفلاشة على نفس وحدة التخزين؛ اختر مصدرًا من قرص آخر."
                    )
                    continue
                operation_source = str(source)
                destination = target_root / "CN PlayHub" / name
                operation_parts = []
                phase = "local_usb_copy"
            else:
                operation_parts = list(copy_parts)
                operation_source = (
                    str(operation_parts[0]["source"]) if operation_parts else str(source)
                )
                destination = (
                    str(operation_parts[0]["destination"])
                    if operation_parts else remote_destination
                )
                phase = "adb_direct"

            operation = {
                "serial": serial,
                "model": device_name,
                "device_name": device_name,
                "target_type": target_type,
                "units": 1,
                "unit_price": 500,
                "billing_value": 500,
                "game": name,
                "game_version": "",
                "kind": "copy",
                "source": operation_source,
                "destination": str(destination),
                "copy_parts": operation_parts,
                "copy_part_index": 0,
                "status": "جاري التجهيز",
                "percent": 0,
                "operation": (
                    "نسخ مجلدي data وobb إلى وجهتهما في Android"
                    if auto_android_tree and target_type != "usb_storage"
                    else "جاري تجهيز المجلد المكتشف للنسخ"
                ),
                "speed": "--",
                "eta": "--",
                "error": "",
                "completed": False,
                "cancelled": False,
                "history_recorded": False,
                "history_excluded": True,
                "source_label": self._source_label(),
                "source_root": str(source_root),
                "target_package": target_package if target_type != "usb_storage" else "",
                "shizuku_fallback_attempted": False,
                "phase": phase,
            }
            self._start_operation(operation)
            started += 1

        if not started:
            self._reject_operation("لم يبدأ النسخ؛ تحقق من اتصال الجهاز أو انشغال العملية.")
            return False

        self.messageChanged.emit(
            "بدأ النسخ التلقائي إلى Android/data وAndroid/obb: " + name
            if auto_android_tree
            else "بدأ نسخ المجلد المكتشف: " + name
        )
        return True

    @Slot(result=bool)
    def chooseCustomSource(self):
        preferred_directory = (
            Path(self.custom_source_path)
            if self.custom_source_path
            else build_usb_source_root()
        )
        start_directory = (
            str(preferred_directory)
            if preferred_directory.is_dir()
            else str(Path.home())
        )
        selected = QFileDialog.getExistingDirectory(
            None,
            "اختيار مجلد الألعاب",
            start_directory
        )
        if not selected:
            return False

        source = Path(selected)
        if not source.is_dir():
            self.messageChanged.emit("المجلد المحدد غير متاح.")
            return False

        self.current_source = "CUSTOM"
        self.custom_source_path = str(source)
        self.source_root = source
        self._save_settings()
        self.messageChanged.emit(f"تم اختيار مصدر الألعاب المخصص: {source}")
        print("SOURCE SELECTED: CUSTOM", self.source_root)
        return True

    @staticmethod
    def _validate_break_folder_name(value):
        """Validate one Android folder segment for the Break Window copy."""
        name = str(value or "").strip()
        if not name or name in (".", "..") or len(name) > 120:
            raise ValueError("اكتب اسماً صالحاً للمجلد (من حرف واحد إلى 120 حرفاً).")
        forbidden = set('/\\<>:"|?*')
        if any(ord(character) < 32 or character in forbidden for character in name):
            raise ValueError("اسم المجلد يحتوي على فاصل أو رمز غير مسموح.")
        if name.endswith((" ", ".")):
            raise ValueError("لا تضع مسافة أو نقطة في نهاية اسم المجلد.")
        return name

    @staticmethod
    def _break_phone_destination(folder_name):
        safe_name = AppController._validate_break_folder_name(folder_name)
        return "/sdcard/كافية نت/" + safe_name


    @Slot(list)
    def _apply_wifi_receiver_devices(self, devices):
        self._wifi_receiver_devices = [
            dict(item) for item in (devices or [])
            if str(item.get("type") or "wifi_receiver") == "wifi_receiver"
            and str(item.get("serial") or "").startswith("wifi:")
        ]
        self._emit_break_devices()

    def _break_device_rows(self):
        """Return Wi-Fi receivers and removable USB volumes, never ADB phones."""
        rows = []
        busy_wifi = {
            serial for serial, operation in self._wifi_receiver_operations.items()
            if not operation.get("completed", False)
        }
        for item in self._wifi_receiver_devices:
            serial = str(item.get("serial") or "")
            if not serial:
                continue
            name = str(item.get("name") or item.get("model") or serial)
            rows.append({
                "serial": serial,
                "type": "wifi_receiver",
                "name": name,
                "model": str(item.get("model") or name),
                "manufacturer": str(item.get("manufacturer") or ""),
                "ip": str(item.get("ip") or ""),
                "port": int(item.get("port") or 0),
                "version": str(item.get("version") or ""),
                "android_sdk": int(item.get("android_sdk") or 0),
                "selected": serial in self._selected_break_targets,
                "busy": serial in busy_wifi,
            })

        busy_usb = {
            serial for serial, operation in self._active_operations.items()
            if operation.get("target_type") == "usb_storage"
            and not operation.get("completed", False)
        }
        for item in self._last_usb_devices:
            serial = str(item.get("serial") or item.get("id") or "")
            if not serial:
                continue
            name = str(item.get("name") or item.get("model") or item.get("drive") or serial)
            rows.append({
                "serial": serial,
                "type": "usb_storage",
                "name": name,
                "model": name,
                "root": str(item.get("root") or ""),
                "drive": str(item.get("drive") or ""),
                "capacityText": str(item.get("capacity_text") or ""),
                "freeText": str(item.get("free_text") or ""),
                "selected": serial in self._selected_break_targets,
                "busy": serial in busy_usb,
            })
        return rows

    def _emit_break_devices(self):
        rows = self._break_device_rows()
        known = {str(item.get("serial") or "") for item in rows}
        self._selected_break_targets = [
            serial for serial in self._selected_break_targets if serial in known
        ]
        self.breakDevicesChanged.emit(self._break_device_rows())

    @Slot(result=list)
    def getBreakDevices(self):
        return self._break_device_rows()

    @Slot(result=list)
    def getBreakTargetSelection(self):
        return list(self._selected_break_targets)

    @Slot(result=list)
    def refreshBreakDevices(self):
        self.wifi_receiver_discovery.start()
        try:
            self._last_usb_devices = enumerate_removable_storage_devices()
        except Exception as exc:
            print("BREAK USB DISCOVERY WARNING:", repr(exc))
        self._emit_break_devices()
        return self._break_device_rows()

    @Slot(list)
    def setBreakTargetSelection(self, serials):
        rows = {
            str(item.get("serial") or ""): item
            for item in self._break_device_rows()
        }
        previous = set(self._selected_break_targets)
        selected = []
        for raw in list(serials or []):
            serial = str(raw or "")
            item = rows.get(serial)
            if item is None or serial in selected:
                continue
            # Busy targets may be unchecked, but cannot be newly selected.
            if item.get("busy") and serial not in previous:
                continue
            selected.append(serial)
        self._selected_break_targets = selected
        self._emit_break_devices()


    def _start_wifi_receiver_operation(self, operation):
        serial = str(operation["serial"])
        for key, default in (
            ("percent", 0), ("status", "جاري التجهيز"),
            ("operation", "جاري تجهيز الإرسال عبر Wi-Fi"),
            ("speed", "0 B/s"), ("eta", "--"), ("error", ""),
        ):
            operation.setdefault(key, default)
        operation["cancel_event"] = threading.Event()
        with self._wifi_receiver_lock:
            self._wifi_receiver_operations[serial] = operation
        self._emit_break_devices()
        self._emit_operation_state()
        thread = threading.Thread(
            target=self._run_wifi_receiver_operation,
            args=(serial,),
            name="CNPH-WiFi-Upload-" + serial[-24:],
            daemon=True,
        )
        operation["worker"] = thread
        thread.start()

    @staticmethod
    def _format_wifi_transfer_rate(value):
        amount = max(0.0, float(value or 0))
        for unit in ("B/s", "KB/s", "MB/s", "GB/s"):
            if amount < 1024.0 or unit == "GB/s":
                return f"{amount:.1f} {unit}"
            amount /= 1024.0
        return f"{amount:.1f} GB/s"

    @staticmethod
    def _format_wifi_transfer_eta(seconds):
        seconds = max(0, int(seconds or 0))
        minutes, remainder = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return f"{hours:02d}:{minutes:02d}:{remainder:02d}" if hours else f"{minutes:02d}:{remainder:02d}"

    def _run_wifi_receiver_operation(self, serial):
        operation = self._wifi_receiver_operations.get(serial)
        if operation is None:
            return
        receiver = dict(operation.get("receiver") or {})
        cancel_event = operation.get("cancel_event") or threading.Event()
        items = []
        try:
            for part in list(operation.get("copy_parts") or []):
                source = Path(str(part.get("source") or "")).resolve(strict=True)
                folder_name = self._validate_break_folder_name(
                    part.get("folder_name") or source.stem
                )
                if source.is_dir():
                    for candidate in sorted(source.rglob("*"), key=lambda item: str(item).casefold()):
                        if candidate.is_file():
                            relative = candidate.relative_to(source)
                            subfolder = "" if str(relative.parent) == "." else relative.parent.as_posix()
                            items.append((candidate, folder_name, subfolder))
                elif source.is_file():
                    items.append((source, folder_name, ""))
                else:
                    raise ValueError("مصدر الاستراحة لم يعد متاحاً: " + str(source))

            if not items:
                raise ValueError("المجلد المحدد لا يحتوي ملفات قابلة للإرسال.")

            total_bytes = sum(path.stat().st_size for path, _, _ in items)
            completed_bytes = 0
            started_at = time.monotonic()
            last_emit = 0.0
            total_items = len(items)

            for item_index, (source, folder_name, subfolder) in enumerate(items, start=1):
                if cancel_event.is_set():
                    raise WifiReceiverTransferCancelled("تم إلغاء الإرسال.")
                file_size = source.stat().st_size

                def report_file_progress(sent, expected, file_path=source):
                    nonlocal last_emit
                    now = time.monotonic()
                    if sent < expected and now - last_emit < 0.20:
                        return
                    last_emit = now
                    elapsed = max(0.001, now - started_at)
                    current_bytes = completed_bytes + int(sent)
                    percent = (
                        int(current_bytes * 100 / total_bytes)
                        if total_bytes > 0
                        else int(item_index * 100 / total_items)
                    )
                    speed = current_bytes / elapsed
                    eta = max(0, total_bytes - current_bytes) / speed if speed else 0
                    operation_text = "رفع " + file_path.name + " إلى كافية نت/" + folder_name
                    if subfolder:
                        operation_text += "/" + subfolder
                    self.wifiReceiverProgressChanged.emit(
                        serial,
                        max(0, min(99, percent)),
                        f"إرسال {item_index}/{total_items}",
                        operation_text,
                        self._format_wifi_transfer_rate(speed),
                        self._format_wifi_transfer_eta(eta),
                    )

                if item_index == 1:
                    transfer_id = secrets.token_hex(16)

                def wait_for_receiver_reconnect(connection_error):
                    if cancel_event.is_set():
                        raise WifiReceiverTransferCancelled(
                            "تم إلغاء الإرسال أثناء انتظار عودة الهاتف."
                        ) from connection_error
                    self.wifiReceiverProgressChanged.emit(
                        serial,
                        max(0, min(99, int(completed_bytes * 100 / total_bytes)))
                        if total_bytes else 0,
                        "بانتظار إعادة الاتصال",
                        "انقطع اتصال الهاتف أثناء " + source.name
                        + ". سيُعاد إرسال هذا الملف فقط بعد عودة الهاتف.",
                        operation.get("speed", "0 B/s"),
                        operation.get("eta", "--"),
                    )
                    if cancel_event.wait(1.0):
                        raise WifiReceiverTransferCancelled(
                            "تم إلغاء الإرسال أثناء انتظار عودة الهاتف."
                        ) from connection_error
                    latest = next(
                        (
                            dict(item) for item in self._wifi_receiver_devices
                            if str(item.get("serial") or "") == str(serial)
                        ),
                        None,
                    )
                    if latest and latest.get("ip") and latest.get("port"):
                        receiver.update(latest)
                        operation["receiver"] = dict(receiver)
                    return receiver.get("ip"), receiver.get("port")

                result = upload_receiver_file(
                    receiver.get("ip"),
                    receiver.get("port"),
                    source,
                    folder_name,
                    subfolder,
                    cancel_event,
                    report_file_progress,
                    transfer_id=transfer_id,
                    transfer_total_bytes=total_bytes,
                    transfer_completed_bytes=completed_bytes,
                    transfer_file_index=item_index,
                    transfer_file_count=total_items,
                    reconnect_callback=wait_for_receiver_reconnect,
                )
                completed_bytes += file_size
                elapsed = max(0.001, time.monotonic() - started_at)
                speed = completed_bytes / elapsed
                eta = max(0, total_bytes - completed_bytes) / speed if speed else 0
                percent = (
                    int(completed_bytes * 100 / total_bytes)
                    if total_bytes > 0
                    else int(item_index * 100 / total_items)
                )
                self.wifiReceiverProgressChanged.emit(
                    serial,
                    max(0, min(99, percent)),
                    f"تم إرسال {item_index}/{total_items}",
                    (
                        "تم تخطي الملف الموجود: " + source.name
                        if result.get("skipped")
                        else "تم إرسال " + source.name
                    ),
                    self._format_wifi_transfer_rate(speed),
                    self._format_wifi_transfer_eta(eta),
                )

            self.wifiReceiverFinished.emit(serial, True, "")
        except WifiReceiverTransferCancelled as exc:
            self.wifiReceiverFinished.emit(serial, False, str(exc))
        except Exception as exc:
            self.wifiReceiverFinished.emit(serial, False, str(exc))

    @Slot(str, int, str, str, str, str)
    def _on_wifi_receiver_progress(self, serial, percent, status, operation_text, speed, eta):
        operation = self._wifi_receiver_operations.get(str(serial))
        if operation is None or operation.get("completed"):
            return
        operation["percent"] = int(percent)
        operation["status"] = str(status or "جاري الإرسال")
        operation["operation"] = str(operation_text or "")
        operation["speed"] = str(speed or "--")
        operation["eta"] = str(eta or "--")
        self.deviceProgressChanged.emit(
            str(serial), operation["percent"], operation["status"],
            operation["operation"], operation["speed"], operation["eta"],
            operation.get("error", ""),
        )
        self._emit_operation_state()

    @staticmethod
    def _is_wifi_receiver_insufficient_storage_failure(raw_message):
        text = str(raw_message or "").casefold()
        return any(marker in text for marker in (
            "insufficient_storage",
            "no space left on device",
            "not enough free space",
            "not enough space",
            "insufficient storage",
            "insufficient space",
            "storage is full",
            "storage full",
            "enospc",
            "errno 28",
        ))

    @Slot(str, bool, str)
    def _on_wifi_receiver_finished(self, serial, success, message):
        serial = str(serial)
        operation = self._wifi_receiver_operations.get(serial)
        if operation is None or operation.get("completed"):
            return
        cancelled = bool(
            operation.get("cancelled")
            or (operation.get("cancel_event") and operation["cancel_event"].is_set())
        )
        raw_message = str(message or "سبب غير معروف")
        insufficient_storage = (
            not success and not cancelled
            and self._is_wifi_receiver_insufficient_storage_failure(raw_message)
        )
        operation["completed"] = True
        operation["phase"] = "final"
        operation["retryable"] = bool(insufficient_storage)
        operation["raw_error"] = "" if success else raw_message
        operation["status"] = (
            "ملغي" if cancelled
            else "اكتمل" if success
            else "مساحة غير كافية" if insufficient_storage
            else "فشل"
        )
        operation["operation"] = (
            "تم إلغاء إرسال الاستراحة عبر Wi-Fi" if cancelled
            else "اكتمل إرسال الملفات إلى الهاتف" if success
            else "أفرغ مساحة الهاتف ثم أعد المحاولة" if insufficient_storage
            else "فشل إرسال الملفات عبر Wi-Fi"
        )
        operation["percent"] = 100 if success else operation.get("percent", 0)
        operation["error"] = (
            "" if success
            else "مساحة الهاتف غير كافية. أفرغ مساحة ثم اضغط «إعادة المحاولة»."
            if insufficient_storage
            else raw_message
        )
        operation.pop("cancel_event", None)
        operation.pop("worker", None)
        self.deviceProgressChanged.emit(
            serial, operation["percent"], operation["status"],
            operation["operation"], operation.get("speed", "--"),
            operation.get("eta", "--"), operation["error"],
        )
        self._emit_break_devices()
        self._emit_operation_state()
        device_name = str(operation.get("device_name") or serial)
        summary = (
            "اكتمل إرسال الاستراحة عبر Wi-Fi إلى " + device_name
            if success
            else ("تم إلغاء إرسال الاستراحة إلى " if cancelled else "فشل إرسال الاستراحة إلى ")
            + device_name + ((": " + str(message)) if message else "")
        )
        self.operationFinished.emit(f"{serial}: {'SUCCESS' if success else 'FAILED'}")
        if insufficient_storage:
            summary += ": مساحة الهاتف غير كافية؛ أفرغ مساحة ثم أعد المحاولة."
        self.messageChanged.emit(summary)

    @Slot(str, result=bool)
    def retryBreakCopy(self, serial):
        """Retry a Break Window Wi-Fi job after the user frees phone storage."""
        serial = str(serial or "")
        previous = self._wifi_receiver_operations.get(serial)
        if (
            previous is None
            or not previous.get("completed")
            or not previous.get("retryable")
        ):
            self.messageChanged.emit("لا توجد عملية استراحة مؤهلة لإعادة المحاولة.")
            return False
        receiver = next(
            (
                dict(item) for item in self._wifi_receiver_devices
                if str(item.get("serial") or "") == serial
            ),
            None,
        )
        if receiver is None or not receiver.get("ip") or not receiver.get("port"):
            self.messageChanged.emit(
                "الهاتف غير متصل حاليًا. افتح تطبيق الاستقبال على الهاتف ثم أعد المحاولة."
            )
            return False
        retry = dict(previous)
        retry["receiver"] = receiver
        retry["completed"] = False
        retry["cancelled"] = False
        retry["retryable"] = False
        retry["percent"] = 0
        retry["status"] = "إعادة المحاولة"
        retry["operation"] = "إعادة إرسال الملفات غير المكتملة"
        retry["error"] = ""
        retry["raw_error"] = ""
        retry["retry_count"] = int(previous.get("retry_count") or 0) + 1
        retry.pop("worker", None)
        retry.pop("cancel_event", None)
        self._start_wifi_receiver_operation(retry)
        self.messageChanged.emit("بدأت إعادة محاولة نسخ الاستراحة إلى " + serial)
        return True

    def _break_dialog_start_directory(self):
        previous = str(self._break_last_source_path or "").strip()
        if previous:
            try:
                candidate = Path(previous)
                if candidate.exists():
                    return str(candidate if candidate.is_dir() else candidate.parent)
            except OSError:
                pass

        for candidate in (Path(self.source_root), build_server_source_root(), Path.home()):
            try:
                if candidate.is_dir():
                    return str(candidate)
            except OSError:
                continue
        return str(Path.home())

    @staticmethod
    def _break_drop_path(raw_value):
        """Convert a dropped file URL or path into a validated local Windows path."""
        if hasattr(raw_value, "toLocalFile"):
            local_path = raw_value.toLocalFile()
            raw_text = local_path or str(raw_value)
        else:
            raw_text = str(raw_value or "").strip()
            url = QUrl(raw_text)
            raw_text = url.toLocalFile() if url.isLocalFile() else raw_text
        if not raw_text:
            raise ValueError("المسار المسحوب فارغ.")
        return Path(os.path.expandvars(os.path.expanduser(raw_text))).resolve(strict=True)

    @staticmethod
    def _inspect_break_media_drop_paths(raw_paths, existing_paths=None):
        """Validate and merge earlier selections with a new Explorer drop."""
        valid_paths = []
        file_paths = []
        folder_paths = []
        rejected = []
        seen = set()
        added_count = 0
        duplicate_count = 0

        def inspect_one(raw_value, is_new):
            nonlocal added_count, duplicate_count
            try:
                source = AppController._break_drop_path(raw_value)
                if not source.is_file() and not source.is_dir():
                    raise ValueError("العنصر ليس ملفاً أو مجلداً.")
                key = os.path.normcase(str(source))
                if key in seen:
                    if is_new:
                        duplicate_count += 1
                    return
                seen.add(key)
                normalized = str(source)
                valid_paths.append(normalized)
                if source.is_dir():
                    folder_paths.append(normalized)
                else:
                    file_paths.append(normalized)
                if is_new:
                    added_count += 1
            except (OSError, RuntimeError, TypeError, ValueError) as exc:
                if is_new:
                    rejected.append(str(exc))

        # Keep the original selection order, then append each new valid item.
        for raw_value in list(existing_paths or []):
            inspect_one(raw_value, False)
        for raw_value in list(raw_paths or []):
            inspect_one(raw_value, True)

        return {
            "paths": valid_paths,
            "files": file_paths,
            "folders": folder_paths,
            "addedCount": added_count,
            "duplicateCount": duplicate_count,
            "rejectedCount": len(rejected),
            "error": "" if valid_paths else (
                "لم أستطع قراءة العناصر المسحوبة. اسحب ملفات أو مجلدات محلية أو من مشاركة الشبكة."
            ),
        }

    @Slot("QVariantList", result="QVariantMap")
    def inspectBreakMediaDrop(self, raw_paths):
        """Validate one Explorer drop without carrying an earlier selection."""
        return self._inspect_break_media_drop_paths(raw_paths)

    @Slot("QVariantList", "QVariantList", result="QVariantMap")
    def inspectBreakMediaDropAccumulated(self, raw_paths, existing_paths):
        """Append a new Explorer drop to the current selection without duplicates."""
        return self._inspect_break_media_drop_paths(raw_paths, existing_paths)

    @staticmethod
    def _break_copy_batch_plan(source_paths):
        """Build one independent phone destination per selected source folder."""
        if isinstance(source_paths, (str, bytes)):
            source_paths = [source_paths]

        plans = []
        seen_paths = set()
        seen_names = set()
        for raw_path in list(source_paths or []):
            source_text = str(raw_path or "").strip()
            if not source_text:
                raise ValueError("أحد مسارات المجلدات المحددة فارغ.")

            source = Path(source_text).resolve(strict=True)
            if not source.is_dir():
                raise ValueError("يجب أن تكون كل العناصر المحددة مجلدات: " + source_text)

            path_key = os.path.normcase(str(source))
            if path_key in seen_paths:
                raise ValueError("تم تحديد المجلد نفسه أكثر من مرة: " + source.name)
            seen_paths.add(path_key)

            folder_name = AppController._suggest_break_folder_name(source)

            plans.append({
                "source": str(source),
                "destination": AppController._break_phone_destination(folder_name),
                "folder_name": folder_name,
                "label": folder_name,
            })

        if not plans:
            raise ValueError("حدد مجلد فيلم أو حلقة واحداً على الأقل.")
        return plans

    @staticmethod
    def _break_copy_file_batch_plan(source_paths, folder_name=""):
        """Plan loose files by their source folders unless a shared name is explicit."""
        shared_name = (
            AppController._validate_break_folder_name(folder_name)
            if str(folder_name or "").strip() else ""
        )
        if isinstance(source_paths, (str, bytes)):
            source_paths = [source_paths]

        plans = []
        seen_paths = set()
        seen_names = set()
        for raw_path in list(source_paths or []):
            source_text = str(raw_path or "").strip()
            if not source_text:
                raise ValueError("أحد مسارات الملفات المحددة فارغ.")
            source = Path(source_text).resolve(strict=True)
            if not source.is_file():
                raise ValueError("وضع الملفات يقبل الملفات فقط: " + source_text)

            path_key = os.path.normcase(str(source))
            if path_key in seen_paths:
                raise ValueError("تم تحديد الملف نفسه أكثر من مرة: " + source.name)
            seen_paths.add(path_key)

            # An empty shared name means keep each file under the meaningful
            # folder inferred from its own source path. Files from the same
            # inferred folder naturally share that destination.
            name = shared_name or AppController._suggest_break_folder_name(source)
            destination = AppController._break_phone_destination(name)
            plans.append({
                "source": str(source),
                "destination": destination,
                "folder_name": name,
                "label": source.name,
            })

        if not plans:
            raise ValueError("حدد ملفاً واحداً على الأقل.")
        return plans

    @staticmethod
    def _break_copy_drop_plan(source_paths, file_folder_name):
        """Plan mixed Explorer drops: each folder keeps its name; files share one named folder."""
        if isinstance(source_paths, (str, bytes)):
            source_paths = [source_paths]

        normalized_items = []
        seen_paths = set()
        file_paths = []
        folder_paths = []
        for raw_path in list(source_paths or []):
            source = AppController._break_drop_path(raw_path)
            if not source.is_file() and not source.is_dir():
                raise ValueError("العنصر المسحوب ليس ملفاً أو مجلداً: " + str(source))
            key = os.path.normcase(str(source))
            if key in seen_paths:
                continue
            seen_paths.add(key)
            normalized_items.append(str(source))
            if source.is_dir():
                folder_paths.append(str(source))
            else:
                file_paths.append(str(source))

        if not normalized_items:
            raise ValueError("اسحب ملفاً أو مجلداً واحداً على الأقل إلى منطقة الاستقبال.")

        folder_plans = (
            AppController._break_copy_batch_plan(folder_paths)
            if folder_paths else []
        )
        file_plans = (
            AppController._break_copy_file_batch_plan(file_paths, file_folder_name)
            if file_paths else []
        )

        plans_by_source = {
            item["source"]: item for item in folder_plans + file_plans
        }
        return [plans_by_source[path] for path in normalized_items]

    @staticmethod
    def _break_usb_copy_plan(source_parts, target_root):
        """Map Break Window media items into a safely revalidated USB target."""
        if not str(target_root or "").strip():
            raise ValueError("لم يتم العثور على مسار الفلاشة.")
        root = Path(target_root).resolve(strict=True)
        if not root.is_dir():
            raise ValueError("مسار الفلاشة غير متاح: " + str(root))

        target_drive = os.path.splitdrive(os.path.abspath(str(root)))[0].casefold()
        mapped = []
        for part in list(source_parts or []):
            source = Path(str(part.get("source") or "")).resolve(strict=True)
            if not source.is_file() and not source.is_dir():
                raise ValueError("مصدر الاستراحة لم يعد ملفًا أو مجلدًا صالحًا: " + str(source))

            folder_name = AppController._validate_break_folder_name(
                part.get("folder_name") or source.stem
            )
            source_drive = os.path.splitdrive(os.path.abspath(str(source)))[0].casefold()
            if source_drive and target_drive and source_drive == target_drive:
                raise ValueError(
                    "مصدر الاستراحة والفلاشة على نفس وحدة التخزين؛ اختر مصدرًا من قرص آخر."
                )

            destination_root = root / "CN PlayHub" / folder_name
            destination = destination_root if source.is_dir() else destination_root / source.name
            mapped.append({
                "source": str(source),
                "destination": str(destination),
                "folder_name": folder_name,
                "label": str(part.get("label") or source.name),
            })

        if not mapped:
            raise ValueError("لا توجد عناصر صالحة للنسخ إلى الفلاشة.")
        return mapped


    @staticmethod
    def _is_generic_break_parent_name(value):
        name = re.sub(r"[\s._-]+", " ", str(value or "").strip().casefold()).strip()
        if not name:
            return True
        if name in {
            "مترجم", "مدبلج", "ترجمة", "دبلجة",
            "translated", "dubbed", "subbed",
        }:
            return True
        if re.fullmatch(r"\d+", name):
            return True
        if re.fullmatch(r"s\s*\d+", name):
            return True
        if re.fullmatch(r"(?:season|series|part)\s*(?:no\s*)?\d+", name):
            return True
        if re.fullmatch(r"(?:موسم|الموسم|جزء|الجزء)\s*(?:\d+|[ء-ي]+)", name):
            return True
        return False

    @staticmethod
    def _suggest_break_folder_name(source_path):
        source = Path(source_path)
        current = source if source.is_dir() else source.parent
        while current != current.parent:
            candidate = current.name.strip()
            if candidate and not AppController._is_generic_break_parent_name(candidate):
                return AppController._validate_break_folder_name(candidate)
            current = current.parent
        fallback = source.stem if source.is_file() else "ملفات مختارة"
        if AppController._is_generic_break_parent_name(fallback):
            fallback = "ملفات مختارة"
        return AppController._validate_break_folder_name(fallback)

    @Slot(str, result=str)
    def suggestBreakFolderName(self, source_path):
        """Suggest a phone folder name from the selected file or directory."""
        try:
            source = Path(str(source_path or "")).resolve(strict=True)
            if not source.is_file() and not source.is_dir():
                return ""
            return self._suggest_break_folder_name(source)
        except (OSError, RuntimeError, ValueError):
            return ""

    @Slot(str, str, result=bool)
    def startBreakCopy(self, source_path, folder_name):
        """Copy one selected media file or folder into /sdcard/كافية نت/<name>.

        This operation has its own history kind and is deliberately excluded
        from the ordinary successful-copy counters and billing.
        """
        try:
            name = self._validate_break_folder_name(folder_name)
            source = Path(str(source_path or "").strip()).resolve(strict=True)
            if not source.is_file() and not source.is_dir():
                raise ValueError("اختر ملفاً أو مجلداً موجوداً من الشبكة المحلية.")
        except (OSError, RuntimeError, ValueError) as exc:
            self._reject_operation("تعذر تجهيز مصدر نافذة الاستراحة: " + str(exc))
            return False

        selected_serials = list(self.selected_devices)
        if not selected_serials and self.selected_device:
            selected_serials = [self.selected_device]
        if not selected_serials:
            self._reject_operation("حدد هاتف Android واحداً أو أكثر من زر الأجهزة أولاً.")
            return False

        usb_targets = [
            serial for serial in selected_serials
            if self._device_info.get(serial, {}).get("type") == "usb_storage"
        ]
        if usb_targets:
            self._reject_operation(
                "نافذة الاستراحة مخصصة لهواتف Android فقط. أزل تحديد أي فلاشة USB."
            )
            return False

        target_serials = []
        for serial in selected_serials:
            info = self._device_info.get(serial)
            if not info or info.get("type") == "usb_storage":
                self._reject_operation("أحد الهواتف المحددة لم يعد متصلاً: " + str(serial))
                return False
            target_serials.append(str(serial))

        busy_serials = [
            serial for serial in target_serials
            if (
                self._active_operations.get(serial)
                and not self._active_operations[serial].get("completed", False)
            )
        ]
        if busy_serials:
            self._reject_operation(
                "لا يمكن بدء نافذة الاستراحة؛ توجد عملية نقل نشطة على: "
                + "، ".join(busy_serials)
            )
            return False

        destination = self._break_phone_destination(name)
        source_root = source if source.is_dir() else source.parent
        started = 0
        for serial in target_serials:
            device_info = self._device_info[serial]
            device_name = str(
                device_info.get("display_name")
                or device_info.get("name")
                or device_info.get("model")
                or serial
            )
            operation = {
                "serial": serial,
                "model": device_name,
                "device_name": device_name,
                "target_type": "android",
                "units": 1,
                "unit_price": 0,
                "billing_value": 0,
                "game": name,
                "game_version": "",
                "kind": "break_copy",
                "source": str(source),
                "source_root": str(source_root),
                "destination": destination,
                "break_folder_name": name,
                "status": "جاري التجهيز",
                "percent": -1,
                "operation": "جاري تجهيز الفيلم أو الحلقة داخل كافية نت",
                "speed": "0 B/s",
                "eta": "--",
                "error": "",
                "completed": False,
                "cancelled": False,
                "history_recorded": False,
                "source_label": "نافذة الاستراحة",
                "phase": "break_copy",
            }
            self._start_operation(operation)
            started += 1

        if not started:
            self._reject_operation("لم يبدأ نسخ نافذة الاستراحة؛ تحقق من اتصال الهاتف.")
            return False

        self.messageChanged.emit(
            "بدأ نسخ الاستراحة إلى " + destination
            + " على " + str(started) + " هاتف."
        )
        return True


    @Slot("QVariantList", str, result=bool)
    def startBreakCopySelection(self, source_paths, folder_name):
        """Copy the ordered Break Window queue to each selected phone or USB drive."""
        try:
            parts = self._break_copy_drop_plan(source_paths, folder_name)
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            self._reject_operation("تعذر تجهيز العناصر المسحوبة: " + str(exc))
            return False

        selected_serials = list(self._selected_break_targets)
        if not selected_serials:
            self._reject_operation("حدد هاتفًا أو فلاشة واحدة على الأقل من زر الأجهزة أولاً.")
            return False

        target_infos = []
        busy_serials = []
        wifi_by_serial = {
            str(item.get("serial") or ""): dict(item)
            for item in self._wifi_receiver_devices
        }
        usb_by_serial = {
            str(item.get("serial") or item.get("id") or ""): dict(item)
            for item in self._last_usb_devices
        }
        for serial in selected_serials:
            info = wifi_by_serial.get(serial)
            if info is None:
                info = self._device_info.get(serial) or usb_by_serial.get(serial)
            if not info:
                self._reject_operation("أحد أهداف الاستراحة لم يعد متصلًا: " + str(serial))
                return False
            target_type = str(info.get("type") or (
                "wifi_receiver" if serial.startswith("wifi:") else "usb_storage"
            ))
            existing = (
                self._wifi_receiver_operations.get(serial)
                if target_type == "wifi_receiver" else self._active_operations.get(serial)
            )
            if existing and not existing.get("completed", False):
                busy_serials.append(serial)
            target_infos.append((str(serial), dict(info, type=target_type)))

        if busy_serials:
            self._reject_operation(
                "لا يمكن بدء نسخ الاستراحة؛ توجد عملية نشطة على: " + "، ".join(busy_serials)
            )
            return False

        live_usb = {}
        if any(str(info.get("type") or "android") == "usb_storage" for _, info in target_infos):
            try:
                live_usb = {
                    str(item.get("serial") or ""): item
                    for item in enumerate_removable_storage_devices()
                }
            except Exception as exc:
                self._reject_operation("تعذر التحقق من اتصال الفلاشات: " + str(exc))
                return False

        try:
            copy_part_sizes = [
                ADBEngine._build_direct_stream_manifest(part["source"])[1]
                for part in parts
            ]
        except (OSError, RuntimeError, TypeError, ValueError) as exc:
            self._reject_operation(
                "تعذر تجهيز أحجام ملفات قائمة الاستراحة لحساب التقدم الحقيقي: " + str(exc)
            )
            return False

        folder_names = list(dict.fromkeys(part["folder_name"] for part in parts))
        game_label = "مواد مسحوبة: " + "، ".join(Path(part["source"]).name for part in parts[:5])
        if len(parts) > 5:
            game_label += "، وغيرها " + str(len(parts) - 5)
        if len(game_label) > 180:
            game_label = str(len(parts)) + " عناصر من نافذة الاستراحة"

        try:
            source_root = Path(os.path.commonpath([
                str(Path(part["source"]).parent) for part in parts
            ]))
        except ValueError:
            source_root = Path(parts[0]["source"]).parent

        prepared_targets = []
        for serial, info in target_infos:
            target_type = str(info.get("type") or "android")
            device_name = str(
                info.get("display_name") or info.get("name") or info.get("model") or serial
            )
            if target_type == "usb_storage":
                live = live_usb.get(serial)
                if live is None:
                    self._reject_operation("الفلاشة غير متصلة أو تغيرت وحدتها: " + device_name)
                    return False
                try:
                    mapped_parts = self._break_usb_copy_plan(parts, str(live.get("root") or ""))
                except (OSError, RuntimeError, TypeError, ValueError) as exc:
                    self._reject_operation("تعذر تجهيز الفلاشة " + device_name + ": " + str(exc))
                    return False
                prepared_targets.append((serial, target_type, device_name, mapped_parts))
            elif target_type == "wifi_receiver":
                if not info.get("ip") or not int(info.get("port") or 0):
                    self._reject_operation("بيانات اتصال هاتف Wi-Fi غير مكتملة: " + device_name)
                    return False
                prepared_targets.append((serial, target_type, device_name, parts))
            else:
                self._reject_operation("قسم الاستراحة لا يستخدم أجهزة ADB؛ اختر هاتف Wi-Fi أو فلاشة USB.")
                return False

        started = 0
        for serial, target_type, device_name, target_parts in prepared_targets:
            first_part = target_parts[0]
            operation = {
                "serial": serial,
                "model": device_name,
                "device_name": device_name,
                "target_type": target_type,
                "units": 1,
                "unit_price": 0,
                "billing_value": 0,
                "game": game_label,
                "game_version": "",
                "kind": "break_copy",
                "source": first_part["source"],
                "source_root": str(source_root),
                "destination": first_part["destination"],
                "break_folder_name": "، ".join(folder_names),
                "break_folder_names": folder_names,
                "copy_parts": target_parts,
                "copy_part_sizes": copy_part_sizes,
                "copy_total_bytes": sum(copy_part_sizes),
                "copy_part_index": 0,
                "status": "جاري التجهيز",
                "percent": -1,
                "operation": "جاري تجهيز " + first_part["label"],
                "speed": "0 B/s",
                "eta": "--",
                "error": "",
                "completed": False,
                "cancelled": False,
                "history_recorded": False,
                "source_label": "نافذة الاستراحة",
                "phase": (
                    "local_usb_copy" if target_type == "usb_storage"
                    else "wifi_upload" if target_type == "wifi_receiver"
                    else "adb_direct"
                ),
            }
            if target_type == "wifi_receiver":
                operation["receiver"] = dict(
                    next(item for item in self._wifi_receiver_devices
                         if str(item.get("serial") or "") == serial)
                )
                self._start_wifi_receiver_operation(operation)
            else:
                self._start_operation(operation)
            started += 1

        if not started:
            self._reject_operation("لم يبدأ نسخ نافذة الاستراحة؛ تحقق من اتصال الأجهزة.")
            return False

        folder_count = sum(1 for part in parts if Path(part["source"]).is_dir())
        file_count = len(parts) - folder_count
        detail = []
        if folder_count:
            detail.append(str(folder_count) + " مجلدات")
        if file_count:
            detail.append(str(file_count) + " ملفات")
        phone_count = sum(
            1 for _, kind, _, _ in prepared_targets
            if kind in ("android", "wifi_receiver")
        )
        usb_count = len(prepared_targets) - phone_count
        targets_text = []
        if phone_count:
            targets_text.append(str(phone_count) + " هاتف")
        if usb_count:
            targets_text.append(str(usb_count) + " فلاشة")
        self._emit_break_devices()
        self.messageChanged.emit(
            "بدأ نسخ " + " و".join(detail) + " بالتتابع إلى " + " و".join(targets_text) + "."
        )
        return True

    @Slot(result=str)
    def getInstallSourcePath(self):
        return str(self.install_source_path)

    def _collect_install_batch(self):
        """Recursively collect APK/APKS/XAPK packages, grouping nested paths by game folder."""
        source_root = Path(self.install_source_path)
        if not source_root.is_dir():
            return []

        entries = []
        wrapper_names = {
            "apk", "apks", "install", "installer", "packages", "package",
            "files", "build", "release", "releases", "android", "data",
            "obb", "base", "universal", "arm64-v8a", "armeabi-v7a",
            "armeabi", "x86", "x86_64", "تثبيت", "ملفات", "ملفات التثبيت",
            "الحزم", "نسخة", "النسخة", "الاصدار", "الإصدار",
        }

        def add_group(label, apk_files, game_key):
            apk_files = sorted(
                {
                    Path(item)
                    for item in apk_files
                    if Path(item).is_file()
                    and Path(item).suffix.lower() in (".apk", ".apks", ".xapk")
                },
                key=lambda item: str(item).casefold()
            )
            if not apk_files:
                return

            xapk_bundles = [item for item in apk_files if item.suffix.lower() == ".xapk"]
            if xapk_bundles:
                for bundle in xapk_bundles:
                    entries.append({
                        "name": label if len(xapk_bundles) == 1 else label + " - " + bundle.stem,
                        "type": "xapk",
                        "path": str(bundle),
                        "fileCount": 1,
                        "gameKey": game_key,
                        "gameName": label,
                    })
                return

            bundles = [item for item in apk_files if item.suffix.lower() == ".apks"]
            if bundles:
                for bundle in bundles:
                    entries.append({
                        "name": label if len(bundles) == 1 else label + " - " + bundle.stem,
                        "type": "apks",
                        "path": str(bundle),
                        "fileCount": 1,
                        "gameKey": game_key,
                        "gameName": label,
                    })
                return

            base_apks = [
                item for item in apk_files
                if item.name.casefold() == "base.apk"
            ]
            split_apks = [
                item for item in apk_files
                if item.name.casefold().startswith("split_")
                or item.name.casefold().startswith("config.")
            ]
            if base_apks and len(apk_files) > 1 and split_apks:
                entries.append({
                    "name": label,
                    "type": "apk_group",
                    "paths": [str(item) for item in apk_files],
                    "fileCount": len(apk_files),
                    "gameKey": game_key,
                    "gameName": label,
                })
            else:
                for apk in apk_files:
                    entries.append({
                        "name": label if len(apk_files) == 1 else label + " - " + apk.stem,
                        "type": "apk",
                        "path": str(apk),
                        "fileCount": 1,
                        "gameKey": game_key,
                        "gameName": label,
                    })

        try:
            directories = [source_root]
            directories.extend(
                item for item in source_root.rglob("*")
                if item.is_dir()
            )
            directories.sort(
                key=lambda item: str(item.relative_to(source_root)).casefold()
                if item != source_root else ""
            )

            root_packages = [
                item for item in source_root.iterdir()
                if item.is_file() and item.suffix.lower() in (".apk", ".apks", ".xapk")
            ]
            if root_packages:
                base_apks = [
                    item for item in root_packages
                    if item.name.casefold() == "base.apk"
                ]
                split_apks = [
                    item for item in root_packages
                    if item.name.casefold().startswith("split_")
                    or item.name.casefold().startswith("config.")
                ]
                if base_apks and split_apks:
                    add_group(
                        "ملفات جذر المصدر",
                        root_packages,
                        "root:" + str(source_root.resolve()),
                    )
                else:
                    for package in root_packages:
                        add_group(
                            package.stem,
                            [package],
                            "root:" + str(package.resolve()),
                        )

            for directory in directories:
                if directory == source_root:
                    continue
                direct_packages = [
                    item for item in directory.iterdir()
                    if item.is_file() and item.suffix.lower() in (".apk", ".apks", ".xapk")
                ]
                if not direct_packages:
                    continue

                relative_parts = list(directory.relative_to(source_root).parts)
                game_parts = list(relative_parts)
                while len(game_parts) > 1 and game_parts[-1].casefold() in wrapper_names:
                    game_parts.pop()

                if not game_parts:
                    game_parts = relative_parts
                game_root = source_root.joinpath(*game_parts)
                game_key = str(game_root.resolve())
                label = " / ".join(game_parts[-2:]) if game_parts else directory.name
                add_group(label, direct_packages, game_key)

        except OSError as exc:
            print("INSTALL SOURCE SCAN WARNING:", exc)
            return []

        entries.sort(key=lambda item: str(item.get("name") or "").casefold())
        return entries

    @Slot(result=list)
    def previewInstallBatch(self):
        return [
            {
                "name": str(item.get("name") or ""),
                "fileCount": int(item.get("fileCount") or 1),
                "type": str(item.get("type") or "apk"),
                "gameKey": str(item.get("gameKey") or ""),
                "gameName": str(item.get("gameName") or item.get("name") or ""),
            }
            for item in self._collect_install_batch()
        ]

    @staticmethod
    def _normalize_install_amount(amount_text):
        """Parse Western or Arabic-Indic whole-number amounts."""
        normalized = str(amount_text or "").translate(str.maketrans(
            "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹",
            "01234567890123456789"
        ))
        normalized = normalized.replace(",", "").replace("٬", "").strip()
        return int(normalized) if normalized.isdecimal() else None

    @staticmethod
    def _game_count_for_amount(amount):
        """Convert currency to the configured game entitlement, never 1:1."""
        if amount is None or amount < 100:
            return 0
        return 10 + ((int(amount) - 100) * 15 + 50) // 100

    @Slot(str, result=int)
    def getGameCountForAmount(self, amount_text):
        """Return an approximate game count for any whole amount >= 100."""
        amount = self._normalize_install_amount(amount_text)
        return self._game_count_for_amount(amount)

    @Slot(result=bool)
    def chooseInstallSource(self):
        current = Path(self.install_source_path)
        start_directory = str(current) if current.is_dir() else str(build_usb_source_root())
        selected = QFileDialog.getExistingDirectory(
            None,
            "اختيار مجلد تثبيت الألعاب والتطبيقات",
            start_directory
        )
        if not selected:
            return False
        source = Path(selected)
        if not source.is_dir():
            self.messageChanged.emit("مجلد التثبيت المحدد غير متاح.")
            return False
        self.install_source_path = str(source)
        self._save_settings()
        self.messageChanged.emit("تم اختيار مصدر التثبيت: " + str(source))
        return True

    @staticmethod
    def _is_game_or_card_history_entry(entry):
        if not isinstance(entry, dict) or entry.get("history_excluded", False):
            return False
        if str(entry.get("kind") or "") != "نسخ":
            return False
        game_name = str(entry.get("game") or "").strip()
        if str(entry.get("target_type") or "android") == "usb_storage":
            card_name = str(
                entry.get("card_name") or entry.get("device_name")
                or entry.get("device") or ""
            ).strip()
            if not card_name:
                return False
            # Keep standalone USB-card rows. If a row also contains a source
            # name, it must be an actual configured game, not an arbitrary file/folder.
            return not game_name or bool(get_game(game_name))
        return bool(game_name and get_game(game_name))

    @Slot(result=list)
    def getTransferHistory(self):
        return [
            item for item in reversed(self._transfer_history)
            if self._is_game_or_card_history_entry(item)
        ]

    @staticmethod
    def _is_insufficient_storage_failure(raw_message):
        text = str(raw_message or "").casefold()
        markers = (
            "no space left on device",
            "not enough space",
            "not enough storage",
            "insufficient storage",
            "insufficient space",
            "not enough space",
            "no space left",
            "storage is full",
            "storage full",
            "disk full",
            "out of space",
            "enospc",
            "errno 28",
        )
        return any(marker in text for marker in markers)

    @staticmethod
    def _copy_entry_units(item):
        try:
            return max(1, min(int(item.get("units", 1) or 1), 100))
        except (TypeError, ValueError, OverflowError):
            return 1

    def _build_transfer_summary(self):
        completed = 0
        completed_today = 0
        failed = 0
        continue_serials = set()
        continue_legacy_count = 0
        insufficient_space = 0
        today = datetime.now().astimezone().date()
        copy_entries = [
            item for item in self._transfer_history
            if self._is_game_or_card_history_entry(item)
            and str(item.get("target_type") or "android") != "usb_storage"
        ]

        for item in copy_entries:
            status = str(item.get("status") or "")
            raw_message = item.get("raw_message") or item.get("message") or ""
            if status == "اكتمل":
                # Count each completed copy-history row, matching the Transfer History
                # page. The same phone may legitimately copy the same game again later.
                units = self._copy_entry_units(item)
                completed += units

                # Persisted ISO timestamps include the original local UTC offset.
                # Convert to this computer's local timezone before comparing dates.
                recorded_at = str(item.get("date") or "").strip()
                try:
                    recorded_datetime = datetime.fromisoformat(
                        recorded_at.replace("Z", "+00:00")
                    )
                    if recorded_datetime.tzinfo is None:
                        recorded_datetime = recorded_datetime.astimezone()
                    if recorded_datetime.astimezone().date() == today:
                        completed_today += units
                except (TypeError, ValueError, OverflowError):
                    # Legacy or malformed timestamps stay in lifetime totals,
                    # but are not assigned to today's count without reliable dates.
                    pass
            elif status == "تكملة":
                identity = str(
                    item.get("physical_id") or item.get("serial") or ""
                ).strip()
                if identity:
                    continue_serials.add(identity)
                else:
                    # Legacy rows without a stable serial cannot be safely deduplicated.
                    continue_legacy_count += 1
            elif status == "مساحة غير كافية" or (
                status == "غير مكتمل"
                and self._is_insufficient_storage_failure(raw_message)
            ):
                insufficient_space += self._copy_entry_units(item)
            elif status in ("فشل", "غير مكتمل"):
                failed += self._copy_entry_units(item)

        return {
            "completed": completed,
            "completedToday": completed_today,
            "failed": failed,
            "continue": len(continue_serials) + continue_legacy_count,
            # Keep the old summary key for callers that have not migrated yet.
            "review": len(continue_serials) + continue_legacy_count,
            "insufficientSpace": insufficient_space,
            "totalCopies": sum(self._copy_entry_units(item) for item in copy_entries),
        }

    @Slot(result="QVariantMap")
    def getTransferSummary(self):
        return self._build_transfer_summary()

    def _emit_transfer_summary(self):
        self.transferSummaryChanged.emit(self._build_transfer_summary())

    def _record_transfer_history(self, operation, success, message):
        if operation.get("history_recorded", False):
            return None
        operation["history_recorded"] = True
        if operation.get("history_excluded", False):
            return None

        operation_kind = str(operation.get("kind") or "copy")
        # Only actual game/card copies belong in the transfer-history page.
        if operation_kind != "copy":
            return None

        serial = str(operation.get("serial") or "")
        game = str(operation.get("game") or "")
        cancelled = bool(operation.get("cancelled", False))
        completed = bool(success) and not cancelled
        kind = {
            "install": "تثبيت",
            "uninstall": "إزالة تثبيت",
            "copy": "نسخ",
            "break_copy": "نسخ نافذة الاستراحة",
            "pull": "نسخ من الهاتف",
        }.get(operation_kind, "نسخ")
        entry_id = str(time.time_ns())
        raw_message = str(operation.get("raw_error") or message or "")

        if kind == "نسخ نافذة الاستراحة":
            if cancelled:
                status = "ملغي"
            elif completed and str(operation.get("target_type") or "") == "usb_storage":
                copied_files = max(0, int(operation.get("copied_files") or 0))
                skipped_files = max(0, int(operation.get("skipped_files") or 0))
                status = (
                    "تم التخطي" if copied_files == 0 and skipped_files > 0
                    else "اكتمل مع تخطي" if skipped_files > 0
                    else "اكتمل"
                )
            else:
                status = (
                    "اكتمل" if completed
                    else "مساحة غير كافية"
                    if self._is_insufficient_storage_failure(raw_message)
                    else "فشل"
                )
        elif kind == "تثبيت":
            status = "ملغي" if cancelled else "تم التثبيت" if completed else "فشل التثبيت"
        elif kind == "إزالة تثبيت":
            status = "ملغي" if cancelled else "تمت إزالة التثبيت" if completed else "فشل إزالة التثبيت"
        elif kind == "نسخ من الهاتف":
            status = "ملغي" if cancelled else "اكتمل" if completed else "فشل"
        elif cancelled:
            status = "ملغي"
        elif completed and str(operation.get("target_type") or "") == "usb_storage":
            copied_files = max(0, int(operation.get("copied_files") or 0))
            skipped_files = max(0, int(operation.get("skipped_files") or 0))
            status = (
                "تم التخطي" if copied_files == 0 and skipped_files > 0
                else "اكتمل مع تخطي" if skipped_files > 0
                else "اكتمل"
            )
        elif completed:
            # A successful retry resolves earlier failures for this same phone/game.
            resolved_at = datetime.now().astimezone().isoformat(timespec="seconds")
            for item in self._transfer_history:
                same_copy = (
                    item.get("kind") == "نسخ"
                    and str(item.get("serial") or "") == serial
                    and str(item.get("game") or "") == game
                )
                if same_copy and item.get("status") in (
                    "فشل", "مساحة غير كافية", "غير مكتمل"
                ):
                    item["status"] = "تمت المعالجة"
                    item["resolved"] = True
                    item["resolved_at"] = resolved_at
                    item["resolved_by"] = entry_id

            # Re-copying after a format, uninstall, or game update is ordinary
            # success unless the user explicitly enabled "تكملة" for this phone.
            status = "تكملة" if operation.get("continue_requested", False) else "اكتمل"
        else:
            status = (
                "مساحة غير كافية"
                if self._is_insufficient_storage_failure(raw_message)
                else "فشل"
            )

        size_labels = {"Saved": "كامل", "Medium": "متوسط", "Low": "منخفض"}
        device_name = str(
            operation.get("device_name")
            or operation.get("model")
            or serial
            or "Android"
        )
        target_type = str(operation.get("target_type") or "android")
        card_name = str(
            operation.get("card_name") or device_name
        ) if target_type == "usb_storage" else ""
        entry = {
            "id": entry_id,
            "date": datetime.now().astimezone().isoformat(timespec="seconds"),
            "serial": serial,
            "physical_id": str(
                self._device_info.get(serial, {}).get("physical_id")
                or operation.get("physical_id")
                or ""
            ).strip(),
            "device": device_name,
            "device_name": device_name,
            "card_name": card_name,
            "game": game,
            "kind": kind,
            "status": status,
            "source": str(operation.get("source_label") or self._source_label()),
            "source_path": str(operation.get("source") or operation.get("source_root") or ""),
            "source_root": str(operation.get("source_root") or ""),
            "destination": str(operation.get("destination") or ""),
            "target_type": target_type,
            "units": self._copy_entry_units(operation),
            "unit_price": max(0, int(operation.get("unit_price", 500) or 0)),
            "billing_value": max(
                0,
                int(operation.get(
                    "billing_value",
                    self._copy_entry_units(operation) * int(operation.get("unit_price", 500) or 0)
                ) or 0)
            ),
            "game_size": size_labels.get(str(operation.get("game_size") or ""), ""),
            "copied_files": max(0, int(operation.get("copied_files") or 0)),
            "skipped_files": max(0, int(operation.get("skipped_files") or 0)),
            "message": str(message or ""),
            "raw_message": raw_message,
        }
        self._transfer_history.append(entry)
        self._save_transfer_history()
        self.transferHistoryChanged.emit(list(reversed(self._transfer_history)))
        self._emit_transfer_summary()
        return status

    def _window_password_fingerprint(self):
        """Bind the remembered-login token to the currently active password."""
        return hashlib.sha256(
            self._window_password_salt + bytes.fromhex(self._window_password_hash)
        ).hexdigest()

    @staticmethod
    def _dpapi_session_transform(data, protect):
        """Protect/unprotect a small session marker using the current Windows user DPAPI."""
        if os.name != "nt":
            raise OSError("Windows DPAPI is unavailable on this platform")

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [
                ("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_byte)),
            ]

        def make_blob(value):
            buffer = ctypes.create_string_buffer(value, len(value))
            blob = DATA_BLOB(
                len(value),
                ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte)),
            )
            return blob, buffer

        source_blob, source_buffer = make_blob(bytes(data))
        entropy_blob, entropy_buffer = make_blob(b"CN PlayHub remembered login v1")
        result_blob = DATA_BLOB()
        crypt32 = ctypes.WinDLL("Crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("Kernel32", use_last_error=True)
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p

        try:
            if protect:
                transform = crypt32.CryptProtectData
                transform.argtypes = [
                    ctypes.POINTER(DATA_BLOB), wintypes.LPCWSTR,
                    ctypes.POINTER(DATA_BLOB), ctypes.c_void_p,
                    ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB),
                ]
                transform.restype = wintypes.BOOL
                succeeded = transform(
                    ctypes.byref(source_blob),
                    "CN PlayHub remembered login",
                    ctypes.byref(entropy_blob),
                    None, None, 0x1, ctypes.byref(result_blob),
                )
            else:
                transform = crypt32.CryptUnprotectData
                transform.argtypes = [
                    ctypes.POINTER(DATA_BLOB), ctypes.POINTER(wintypes.LPWSTR),
                    ctypes.POINTER(DATA_BLOB), ctypes.c_void_p,
                    ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DATA_BLOB),
                ]
                transform.restype = wintypes.BOOL
                description = wintypes.LPWSTR()
                succeeded = transform(
                    ctypes.byref(source_blob),
                    ctypes.byref(description),
                    ctypes.byref(entropy_blob),
                    None, None, 0x1, ctypes.byref(result_blob),
                )
                if description:
                    kernel32.LocalFree(ctypes.cast(description, ctypes.c_void_p))

            if not succeeded:
                raise ctypes.WinError(ctypes.get_last_error())

            return ctypes.string_at(result_blob.pbData, result_blob.cbData)
        finally:
            if result_blob.pbData:
                kernel32.LocalFree(ctypes.cast(result_blob.pbData, ctypes.c_void_p))

    def _write_remembered_login_session(self):
        try:
            self._app_data_dir.mkdir(parents=True, exist_ok=True)
            payload = json.dumps({
                "version": 1,
                "password_fingerprint": self._window_password_fingerprint(),
            }, separators=(",", ":")).encode("utf-8")
            protected = self._dpapi_session_transform(payload, True)
            temporary = self._auth_session_file.with_suffix(".tmp")
            temporary.write_bytes(protected)
            temporary.replace(self._auth_session_file)
            return True
        except (OSError, ValueError, TypeError, ctypes.ArgumentError) as exc:
            print("REMEMBERED LOGIN SAVE WARNING:", exc)
            return False

    def _has_valid_remembered_login_session(self):
        if not self._auth_session_file.is_file():
            return False
        try:
            protected = self._auth_session_file.read_bytes()
            payload = self._dpapi_session_transform(protected, False)
            session = json.loads(payload.decode("utf-8"))
            valid = (
                isinstance(session, dict)
                and session.get("version") == 1
                and hmac.compare_digest(
                    str(session.get("password_fingerprint") or ""),
                    self._window_password_fingerprint(),
                )
            )
            if not valid:
                try:
                    self._auth_session_file.unlink(missing_ok=True)
                except OSError:
                    pass
            return valid
        except (OSError, ValueError, TypeError, UnicodeError, ctypes.ArgumentError) as exc:
            print("REMEMBERED LOGIN LOAD WARNING:", exc)
            return False

    @Slot(result=bool)
    def hasRememberedLogin(self):
        return self._has_valid_remembered_login_session()

    @Slot(result=bool)
    def rememberWindowLogin(self):
        """Persist only a DPAPI-protected session marker, never the password."""
        saved = self._write_remembered_login_session()
        if saved:
            self.messageChanged.emit("تم حفظ جلسة الدخول لهذا المستخدم على هذا الجهاز.")
        else:
            self.messageChanged.emit("تعذر حفظ جلسة الدخول؛ ستحتاج إلى إدخال كلمة المرور عند التشغيل التالي.")
        return saved

    @Slot(result=bool)
    def clearRememberedLogin(self):
        try:
            self._auth_session_file.unlink(missing_ok=True)
            self.messageChanged.emit("تم تسجيل الخروج. سيُطلب إدخال كلمة المرور مجدداً.")
            return True
        except OSError as exc:
            print("REMEMBERED LOGIN CLEAR WARNING:", exc)
            self.messageChanged.emit("تعذر حذف جلسة الدخول؛ لم يتم تسجيل الخروج.")
            return False

    @Slot(str, result=bool)
    def verifyWindowPassword(self, password):
        """Verify the active local password using its PBKDF2 salt and digest."""
        candidate = hashlib.pbkdf2_hmac(
            "sha256",
            str(password or "").encode("utf-8"),
            self._window_password_salt,
            self._WINDOW_PASSWORD_ITERATIONS,
        ).hex()
        return hmac.compare_digest(candidate, self._window_password_hash)

    @Slot(str, str, result=bool)
    def changeWindowPassword(self, current_password, new_password):
        """Change the local password while retaining the first-install default."""
        if not self.verifyWindowPassword(current_password):
            self.messageChanged.emit("كلمة المرور الحالية غير صحيحة.")
            return False

        selected = str(new_password or "")
        if len(selected) < 6 or not selected.strip():
            self.messageChanged.emit("كلمة المرور الجديدة يجب أن تتكون من 6 أحرف أو أرقام على الأقل.")
            return False

        new_salt = secrets.token_bytes(16)
        new_hash = hashlib.pbkdf2_hmac(
            "sha256",
            selected.encode("utf-8"),
            new_salt,
            self._WINDOW_PASSWORD_ITERATIONS,
        ).hex()

        previous_salt = self._window_password_salt
        previous_hash = self._window_password_hash
        self._window_password_salt = new_salt
        self._window_password_hash = new_hash

        if not self._save_settings():
            self._window_password_salt = previous_salt
            self._window_password_hash = previous_hash
            self.messageChanged.emit("تعذر حفظ كلمة المرور الجديدة؛ بقيت كلمة المرور السابقة كما هي.")
            return False

        # The active user remains logged in. Refresh the encrypted marker so the
        # changed password is used to validate the next automatic startup.
        if self._write_remembered_login_session():
            self.messageChanged.emit("تم تغيير كلمة المرور وحفظ جلسة الدخول.")
        else:
            self.messageChanged.emit("تم تغيير كلمة المرور، لكن تعذر حفظ جلسة الدخول لهذا الجهاز.")
        return True


    @staticmethod
    def _find_main_window_handle():
        """Resolve the QML main window's native HWND without changing its flags."""
        try:
            windows = QGuiApplication.topLevelWindows()
        except Exception:
            return 0

        for window in windows:
            try:
                if (
                    window.objectName() == "mainWindow"
                    or window.title() == "CN PlayHub"
                ):
                    handle = int(window.winId())
                    if handle > 0:
                        return handle
            except Exception:
                continue
        return 0

    @Slot(bool, result=bool)
    def setFullscreenProtection(self, enabled):
        """Enable or release the Windows fullscreen desktop barrier."""
        if enabled:
            window_handle = self._find_main_window_handle()
            if (
                not window_handle
                or not self._windows_fullscreen_protection.set_window_handle(
                    window_handle
                )
            ):
                self._windows_fullscreen_protection.last_error = (
                    "Could not resolve the CN PlayHub native window handle."
                )
                detail = self._windows_fullscreen_protection.last_error
                self.messageChanged.emit(
                    "تعذر تفعيل حاجز سطح المكتب. سيبقى قفل كلمة المرور داخل التطبيق فقط، "
                    "ويمكن الخروج إلى سطح المكتب أو إظهار شريط المهام. التفاصيل: "
                    + detail
                )
                return False

            if self._windows_fullscreen_protection.enabled:
                if not self._windows_fullscreen_protection.enforce_locked_desktop():
                    return False
                if not self._fullscreen_taskbar_timer.isActive():
                    self._fullscreen_taskbar_timer.start()
                return True

            if not self._windows_fullscreen_protection.enable():
                detail = str(
                    getattr(self._windows_fullscreen_protection, "last_error", "") or ""
                ).strip()
                suffix = (" التفاصيل: " + detail) if detail else ""
                self.messageChanged.emit(
                    "تعذر تفعيل حاجز سطح المكتب. سيبقى قفل كلمة المرور داخل التطبيق فقط، "
                    "ويمكن الخروج إلى سطح المكتب أو إظهار شريط المهام. التفاصيل: "
                    + detail
                )
                return False

            self._fullscreen_taskbar_timer.start()
            print("WINDOWS FULLSCREEN PROTECTION: ENABLED")
            self.messageChanged.emit(
                "تم تفعيل الحاجز الإضافي: حظر اختصارات التنقل الشائعة، "
                "وتثبيت نافذة التطبيق فوق النوافذ، وإخفاء شريط المهام. "
                "هذا ليس وضع Kiosk على مستوى Windows."
            )
            return True

        self._fullscreen_taskbar_timer.stop()
        self._windows_fullscreen_protection.disable()
        print("WINDOWS FULLSCREEN PROTECTION: RELEASED")
        return True

    @Slot()
    def releaseFullscreenProtection(self):
        """Best-effort cleanup on a normal application shutdown."""
        try:
            self.setFullscreenProtection(False)
        except Exception as exc:
            print("WINDOWS FULLSCREEN PROTECTION CLEANUP WARNING:", exc)

    @Slot(str, result=bool)
    def dismissDeviceOperation(self, serial):
        operation = self._active_operations.get(serial)
        if operation is None:
            return False
        if not operation.get("completed", False):
            self.messageChanged.emit("لا يمكن إغلاق بطاقة عملية ما زالت قيد التنفيذ.")
            return False
        self._active_operations.pop(serial, None)
        self._emit_operation_state()
        return True

    @Slot(result=bool)
    def useWirelessSource(self):
        source = build_server_source_root()
        if not source.is_dir():
            self.messageChanged.emit(
                f"تعذر الوصول إلى مصدر الشبكة: {source}"
            )
            return False

        self.current_source = "WIRELESS"
        self.source_root = source
        self._save_settings()
        self.messageChanged.emit(f"تم اختيار مصدر الشبكة: {source}")
        print("SOURCE SELECTED: WIRELESS", self.source_root)
        return True

    @Slot(result=bool)
    def useUsbSource(self):
        source = build_usb_source_root()
        if not source.is_dir():
            self.messageChanged.emit(
                f"مجلد USB غير موجود أو غير متاح: {source}"
            )
            return False

        self.current_source = "USB"
        self.source_root = source
        self._save_settings()
        self.messageChanged.emit(f"تم اختيار مصدر USB: {source}")
        print("SOURCE SELECTED: USB", self.source_root)
        return True



    def _transfer_progress(self, percent, speed, eta):
        self._progress(percent, speed, eta)


    def _transfer_status(self, text):
        self._status(text)


    def _transfer_log(self, text):
        print("TRANSFER LOG:", text)

    def _get_current_game(self):
        return self._current_game

    def _set_current_game(self, value):
        if self._current_game != value:
            self._current_game = value
            self.currentGameChanged.emit()

    currentGameChanged = Signal()
    currentGame = Property(
        str,
        _get_current_game,
        _set_current_game,
        notify=currentGameChanged
    )

    def _get_operation_busy(self):
        return self._operation_busy

    operationBusy = Property(
        bool,
        _get_operation_busy,
        notify=busyChanged
    )

    def _progress(self, percent, speed, eta):
        print(
            f"PROGRESS: {percent}% | {speed} | ETA {eta}"
        )

        self.transferPercentChanged.emit(percent)
        self.transferSpeedChanged.emit(speed)
        self.transferEtaChanged.emit(eta)

        for serial, operation in self._active_operations.items():
            if operation.get("engine") is self.adb_engine:
                self._update_operation(
                    serial,
                    percent=percent,
                    speed=speed,
                    eta=eta
                )

    def _status(self, message):
        print("STATUS:", message)
        self.messageChanged.emit(message)

        for serial, operation in self._active_operations.items():
            if operation.get("engine") is self.adb_engine:
                self._update_operation(
                    serial,
                    status=message,
                    operation_text=message
                )

    def _set_operation_state(self, state):
        self._operation_state = state
        busy = any(
            not operation.get("completed", False)
            for operation in self._active_operations.values()
        )

        if self._operation_busy != busy:
            self._operation_busy = busy
            self.busyChanged.emit(busy)

        if not busy and self._transfer_paused:
            self._transfer_paused = False
            self.transferPausedChanged.emit(False)

        self.operationStateChanged.emit(state)

    def _reject_operation(self, message):
        self.messageChanged.emit(message)
        self.operationRejected.emit(message)

    def _emit_device_busy_state(self):
        """Refresh only device selection/busy flags; do not run discovery inside a transfer callback."""
        busy_serials = {
            serial for serial, operation in self._active_operations.items()
            if not operation.get("completed", False)
        }
        # Selection is independent of in-flight operations: the active operation
        # retains its target serial in _active_operations even when the user
        # deselects that phone to prepare the next transfer.
        self.selected_devices = [
            serial for serial in self.selected_devices
            if serial in self._device_info
        ]

        android_serials = {
            serial for serial, item in self._device_info.items()
            if item.get("type") != "usb_storage"
        }
        selected_android = [
            serial for serial in self.selected_devices
            if serial in android_serials
        ]
        if self.selected_device not in selected_android:
            self.selected_device = selected_android[0] if selected_android else ""

        qml_devices = []
        for serial, item in self._device_info.items():
            qml_devices.append({
                "serial": serial,
                "physicalId": str(item.get("physical_id") or ""),
                "selected": serial in self.selected_devices,
                "continueEnabled": serial in self._continue_devices,
                "syncEnabled": serial in self._sync_devices,
                "protectedPathEnabled": serial in self._protected_path_devices,
                "model": str(item.get("display_name") or item.get("name") or item.get("model") or serial),
                "name": str(item.get("display_name") or item.get("name") or item.get("model") or serial),
                "type": item.get("type", "android"),
                "units": int(item.get("units") or 1),
                "root": str(item.get("root") or ""),
                "drive": str(item.get("drive") or ""),
                "busy": serial in busy_serials,
                "capacityText": str(item.get("capacity_text") or ""),
                "freeText": str(item.get("free_text") or ""),
                "unitPrice": int(item.get("unit_price") or 500),
                "billingValue": int(item.get("billing_value") or 500),
                "firstSeen": self._device_first_seen.get(serial, 0.0),
            })
        self.adbDevicesChanged.emit(qml_devices)

    def _operation_rows(self):
        return [
            {
                "serial": operation["serial"],
                "model": operation.get("model", "Android"),
                "target_type": operation.get("target_type", "android"),
                "units": self._copy_entry_units(operation),
                "game": operation.get("game", ""),
                "kind": operation.get("kind", ""),
                "status": operation.get("status", "انتظار"),
                "percent": operation.get("percent", 0),
                "operation": operation.get("operation", ""),
                "speed": operation.get("speed", "--"),
                "eta": operation.get("eta", "--"),
                "error": operation.get("error", ""),
                "raw_error": operation.get("raw_error", ""),
                "cancelled": operation.get("cancelled", False),
                "completed": operation.get("completed", False),
                "awaitingFallback": operation.get("awaiting_root_fallback", False),
                "copied_files": operation.get("copied_files", 0),
                "skipped_files": operation.get("skipped_files", 0),
                "retryable": bool(operation.get("retryable", False)),
            }
            for operation in list(self._active_operations.values()) + list(self._wifi_receiver_operations.values())
        ]

    def _update_operation(
        self,
        serial,
        percent=None,
        status=None,
        operation_text=None,
        speed=None,
        eta=None,
        error=None
    ):
        operation = self._active_operations.get(serial)
        if operation is None:
            return

        if percent is not None:
            operation["percent"] = percent
        if status is not None:
            operation["status"] = status
        if operation_text is not None:
            operation["operation"] = operation_text
        if speed is not None:
            operation["speed"] = speed
        if eta is not None:
            operation["eta"] = eta
        if error is not None:
            operation["error"] = error

        self.deviceProgressChanged.emit(
            serial,
            operation["percent"],
            operation["status"],
            operation["operation"],
            operation["speed"],
            operation["eta"],
            operation["error"]
        )
        self.transferBatchChanged.emit(self._operation_rows())

    def _emit_operation_state(self):
        self.transferBatchChanged.emit(self._operation_rows())
        active = any(
            not operation.get("completed", False)
            for operation in list(self._active_operations.values()) + list(self._wifi_receiver_operations.values())
        )
        self._set_operation_state("ACTIVE" if active else "IDLE")

    def _operation_status_changed(self, serial, message):
        self._update_operation(serial, status=message, operation_text=message)
        operation = self._active_operations.get(serial, {})
        monitor_engine = operation.get("monitor_engine")
        if monitor_engine is not None:
            monitor_engine.update_transfer_monitor(
                int(operation.get("percent", 0)), str(operation.get("speed") or "--"),
                str(operation.get("eta") or "--"), str(message or ""), str(message or ""),
            )
        self.messageChanged.emit(message)



    @staticmethod
    def _is_fifa_fc27_install(operation):
        name = str((operation or {}).get("game") or "").strip().casefold()
        compact = re.sub(r"[\W_]+", "", name)
        return compact in {"fifa16modfc27v22", "fifafcmobile"}

    def _install_fifa_fc27_from_pc_source(self, game_name, target_devices, source_root=None):
        """Queue one source-validated private-storage FIFA install per selected phone."""
        try:
            configured_source = str(source_root or "").strip()
            if not configured_source:
                config = get_game(FIFA_FC27_GAME_NAME) or {}
                configured_source = str(config.get("source") or "").strip()
            if not configured_source:
                raise ValueError("مسار مصدر FIFA FC 27 غير مضبوط في games.json.")
            source_root = Path(configured_source).expanduser()
            if not source_root.is_absolute():
                source_root = Path(self.source_root) / source_root
            sources = resolve_fifa_fc27_sources(source_root, fast_transfer=True)
        except Exception as exc:
            self.messageChanged.emit("تعذر تجهيز مصادر FIFA FC 27: " + str(exc))
            return False

        self.currentGame = FIFA_FC27_GAME_NAME
        started = 0
        for serial in target_devices:
            existing = self._active_operations.get(serial)
            if existing and not existing.get("completed", False):
                self.messageChanged.emit(
                    "الهاتف لديه عملية أخرى قيد التنفيذ: " + str(serial)
                )
                continue
            info = self._device_info.get(serial, {})
            self._start_operation({
                "serial": serial,
                "model": info.get("display_name") or info.get("name") or info.get("model") or serial,
                "game": FIFA_FC27_GAME_NAME,
                "game_version": "FC 27 V2.2 / 3.2.113645",
                "kind": "install",
                "install_type": "fifa_fc27_private",
                "fifa_fc27_sources": sources,
                "sync_enabled": False,
                "protected_path_requested": serial in self._protected_path_devices,
                "status": "جاري تجهيز مصدر FIFA للإرسال المباشر",
                "percent": 0,
                "operation": "تحديث APK ثم نقل DATA 1 وDATA 2 وOBB إلى مساحة التطبيق",
                "speed": "--",
                "eta": "--",
                "error": "",
                "completed": False,
                "cancelled": False,
                "history_recorded": False,
                "source_label": self._source_label(),
                "source_root": sources.source_root,
            })
            started += 1

        if started:
            self.messageChanged.emit(
                f"بدأ تجهيز FIFA (FC Mobile) على {started} هاتف. "
                "سيبقى APK الأصلي ومجلدات DATA وOBB الأصلية على الكمبيوتر دون تعديل."
            )
        return started > 0

    @staticmethod
    def _is_gta_iv_install(operation):
        return is_gta_iv_install_name((operation or {}).get("game"))

    def _start_gta_iv_private_install(self, serial, operation, engine):
        """Run the KafiaNet app installer using the selected GTA IV edition source."""
        try:
            configured_source = str(operation.get("gta_iv_source_root") or "").strip()
            if not configured_source:
                config = get_game("GTA IV") or {}
                configured_source = str(config.get("source") or "").strip()
            source_root = Path(configured_source).expanduser() if configured_source else Path(r"D:\Grand Theft Auto IV (2008)\Grand Theft Auto IV")
            if not source_root.is_absolute():
                source_root = Path(self.source_root) / source_root
            sources = resolve_gta_iv_sources(source_root)
            apk_path = build_kafianet_gta_iv_apk_path()
            if not apk_path.is_file():
                raise FileNotFoundError("ملف KafiaNet GTA IV APK غير موجود داخل حزمة CN PlayHub: " + str(apk_path))
        except Exception as exc:
            operation["phase"] = "final"
            self._finished_for_device(serial, False, "تعذر تجهيز مصادر GTA IV: " + str(exc))
            return

        operation.update({
            "phase": "gta_iv_private_install",
            "gta_iv_source_iso": sources.iso_path,
            "gta_iv_source_update": sources.update_path,
            "gta_iv_bundled_apk": str(apk_path),
            "sync_enabled": False,
        })
        self._update_operation(
            serial,
            percent=0,
            status="جاري فحص توافق الهاتف وتجهيز GTA IV",
            operation_text="فحص الجهاز ثم تثبيت GTA IV في التخزين المحمي",
            speed="--",
            eta="--",
            error="",
        )
        try:
            threading.Thread(
                target=run_gta_iv_private_install,
                kwargs={
                    "engine": engine,
                    "device": serial,
                    "source_iso": sources.iso_path,
                    "source_update": sources.update_path,
                    "bundled_apk": str(apk_path),
                    "sync_enabled": False,
                },
                name="KafiaNet-GTAIV-PrivateInstall-" + str(serial),
                daemon=True,
            ).start()
        except Exception as exc:
            operation["phase"] = "final"
            self._finished_for_device(serial, False, "تعذر بدء تثبيت GTA IV: " + str(exc))


    def _start_fifa_fc27_private_install(self, serial, operation, engine):
        """Run the FIFA APK patch, device preflight, staging, and guarded promotion."""
        sources = operation.get("fifa_fc27_sources")
        if not isinstance(sources, FifaFc27Sources):
            operation["phase"] = "final"
            self._finished_for_device(
                serial, False,
                "مصادر FIFA المرفقة بالعملية غير صالحة؛ لم يبدأ النقل."
            )
            return

        if operation.get("protected_path_requested"):
            operation["phase"] = "final"
            self._finished_for_device(
                serial,
                False,
                "خيار المسار المحمي مفعّل، لكن تعديل FIFA للمسار المحمي غير متاح حاليًا "
                "لأن النسخة التجريبية السابقة عطّلت أزرار اللعبة. لم نثبّت APK أو نغيّر ملفاتها."
            )
            return

        operation.update({
            "phase": "fifa_fc27_private_install",
            "fifa_fc27_source_root": sources.source_root,
        })
        self._update_operation(
            serial,
            percent=0,
            status="جاري فحص توافق الهاتف وتجهيز APK الخاص بـ FIFA",
            operation_text="تحديث FIFA بنفس التوقيع ثم نقل DATA 1 وDATA 2 وOBB إلى AndUnpr الخاص بالتطبيق",
            speed="--",
            eta="--",
            error="",
        )
        try:
            threading.Thread(
                target=run_fifa_fc27_private_install,
                kwargs={
                    "engine": engine,
                    "device": serial,
                    "sources": sources,
                    "sync_enabled": False,
                },
                name="CNPlayHub-FIFA27-PrivateInstall-" + str(serial),
                daemon=True,
            ).start()
        except Exception as exc:
            operation["phase"] = "final"
            self._finished_for_device(
                serial, False, "تعذر بدء تثبيت FIFA FC 27: " + str(exc)
            )

    @staticmethod
    def _is_red_dead_install(operation):
        """Route only Red Dead game cards to the dedicated Shizuku installer."""
        name = str((operation or {}).get("game") or "").strip().casefold()
        compact = re.sub(r"[\W_]+", "", name)
        return compact.startswith("reddead") or compact.startswith("ريدديد")

    def _start_red_dead_shizuku_install(self, serial, operation, engine):
        apk_path = str(operation.get("apk") or "").strip()
        if not apk_path or apk_path.casefold() in ("installed", "@installed"):
            # Red Dead-only mode: the installer will acquire only installed
            # base/split APKs from the phone and perform all patching on the PC.
            package_name = RED_DEAD_PACKAGE
        else:
            try:
                package_name = _extract_apk_package_name(apk_path)
            except Exception as exc:
                package_name = ""
                print("RED DEAD PACKAGE METADATA READ FAILED:", exc)
        if not package_name:
            operation["phase"] = "final"
            self._finished_for_device(
                serial,
                False,
                "تعذر قراءة Package ID من ملف تثبيت Red Dead؛ لم يبدأ التثبيت."
            )
            return

        install_id = secrets.token_hex(12)
        session_token = secrets.token_hex(24)
        operation.update({
            "phase": "red_dead_shizuku_prepare",
            "red_dead_install_id": install_id,
            "red_dead_package_name": package_name,
        })
        self._update_operation(
            serial,
            percent=0,
            status="جاري تجهيز Shizuku لتثبيت Red Dead",
            operation_text="تجهيز تثبيت Red Dead عبر Shizuku",
            speed="--",
            eta="--",
            error="",
        )
        prepare_red_dead_shizuku_bridge(
            engine=engine,
            device=serial,
            shizuku_apk=str(build_shizuku_apk_path()),
            helper_apk=str(build_shizuku_helper_apk_path()),
            session_token=session_token,
            package_name=package_name,
            destination="/data/local/tmp/cnplayhub_install/" + install_id,
        )
        operation["red_dead_session_token"] = session_token

    def _start_operation(self, operation):
        serial = operation["serial"]
        is_usb_target = operation.get("target_type") == "usb_storage"
        if operation.get("kind") in {"copy", "install"} and not is_usb_target:
            operation.setdefault("sync_enabled", serial in self._sync_devices)
            operation.setdefault(
                "protected_path_requested",
                serial in self._protected_path_devices,
            )
        is_efootball_saf = operation.get("transfer_backend") == "efootball_saf"
        engine = (
            TransferEngine()
            if is_usb_target
            else EFootballSAFEngine()
            if is_efootball_saf
            else ADBEngine()
        )
        operation["engine"] = engine
        operation.setdefault(
            "phase",
            "local_usb_copy"
            if is_usb_target
            else "adb_direct" if operation.get("kind") == "copy"
            else "normal"
        )
        operation.setdefault("target_type", "usb_storage" if is_usb_target else "android")
        operation.setdefault("units", 1)
        # Every transfer backend emits a consistent initial row, including SAF
        # operations built by callers that do not pre-populate UI progress fields.
        operation.setdefault("percent", 0)
        operation.setdefault("status", "")
        operation.setdefault("operation", "")
        operation.setdefault("speed", "0 B/s")
        operation.setdefault("eta", "--")
        operation.setdefault("error", "")
        self._active_operations[serial] = operation
        self._emit_device_busy_state()

        engine.progressChanged.connect(
            lambda percent, speed, eta, s=serial:
            self._operation_progress(s, percent, speed, eta)
        )
        engine.statusChanged.connect(
            lambda message, s=serial:
            self._operation_status_changed(s, message)
        )
        engine.finished.connect(
            lambda success, message, s=serial:
            self._engine_finished_for_device(s, success, message)
        )

        if operation.get("kind") == "copy" and not is_usb_target and operation.get("transfer_backend") not in ("pubg_flash", "efootball_saf"):
            monitor_engine = ADBEngine()
            operation["monitor_engine"] = monitor_engine
            monitor_engine.start_transfer_monitor(
                serial, str(build_shizuku_helper_apk_path()), secrets.token_hex(24),
                str(operation.get("game") or "نقل اللعبة"),
            )

        if (
            operation.get("protected_path_requested")
            and not self._is_gta_iv_install(operation)
            and not self._is_fifa_fc27_install(operation)
        ):
            operation["phase"] = "final"
            self._finished_for_device(
                serial,
                False,
                "خيار تعديل التطبيق للمسار المحمي مفعّل، لكن لا يوجد محرك تعديل معتمد "
                "للعبة المحددة بعد. أوقفنا العملية دون نسخ إلى مسار عادي أو تعديل APK."
            )
            return

        is_install = operation.get("kind") == "install"
        is_batch_install = is_install and operation.get("install_type") == "batch"
        is_uninstall = operation.get("kind") == "uninstall"
        is_pull = operation.get("kind") == "pull"
        is_break_copy = operation.get("kind") == "break_copy"
        self._emit_operation_state()
        self._update_operation(
            serial,
            status=(
                "جاري تثبيت الألعاب المختارة عشوائيًا"
                if is_batch_install and operation.get("install_amount") is not None
                else "جاري تثبيت كل الألعاب والتطبيقات"
                if is_batch_install
                else "جاري التثبيت" if is_install
                else "جاري إزالة التثبيت" if is_uninstall
                else "جاري نسخ الملفات من الهاتف" if is_pull
                else "جاري النسخ إلى الفلاشة" if is_usb_target
                else "جاري نسخ الفيلم أو الحلقة إلى كافية نت" if is_break_copy
                else "بانتظار اختيار مساحة eFootball" if is_efootball_saf
                else "جاري النسخ المباشر عبر ADB"
            ),
            operation_text=(
                "تثبيت الألعاب المختارة عشوائيًا حسب المبلغ"
                if is_batch_install and operation.get("install_amount") is not None
                else "تثبيت حزم APK/APKS/XAPK بالتتابع دون نقل ملفات اللعبة"
                if is_batch_install
                else "تثبيت التطبيق"
                if is_install
                else "إزالة التطبيق من الهاتف"
                if is_uninstall
                else "سحب ملفات اللعبة من مسارها على الهاتف إلى الكمبيوتر"
                if is_pull
                else "نسخ ملفات جديدة إلى الفلاشة وتخطي الموجود"
                if is_usb_target
                else "نسخ فيلم أو حلقة إلى /sdcard/كافية نت/" + str(operation.get("game") or "")
                if is_break_copy
                else "اختر مجلد data لبدء النقل"
                if is_efootball_saf
                else "محاولة النسخ مباشرة إلى مجلد اللعبة"
            ),
            speed="--" if is_install or is_uninstall or is_pull else "0 B/s",
            eta="--"
        )


        if operation.get("transfer_backend") == "pubg_flash":
            operation["phase"] = "pubg_flash_picker"
            self._update_operation(
                serial,
                percent=0,
                status="جاري فتح مصدر FLASH على الهاتف",
                operation_text="اختيار مجلد games من فلاشة OTG ثم النسخ المباشر إلى PUBG Saved",
                speed="--",
                eta="--",
                error="",
            )
            engine.start_pubg_flash_picker(
                serial,
                str(build_shizuku_helper_apk_path()),
                str(operation.get("flash_session_token") or ""),
                str(operation.get("flash_job_id") or ""),
                str(operation.get("destination") or ""),
                str(operation.get("flash_source_size") or "Saved"),
                bool(operation.get("sync_enabled", False)),
            )
            return

        if is_install and self._is_gta_iv_install(operation):
            self._start_gta_iv_private_install(serial, operation, engine)
        elif is_install and self._is_fifa_fc27_install(operation):
            self._start_fifa_fc27_private_install(serial, operation, engine)
        elif is_install and self._is_red_dead_install(operation):
            self._start_red_dead_shizuku_install(serial, operation, engine)
        elif is_install:
            if operation.get("install_type") == "batch":
                engine.install_batch(serial, operation.get("batch_entries") or [])
            elif operation["install_type"] == "apks":
                engine.install_apks(serial, operation["apk"])
            elif operation["install_type"] == "xapk":
                engine.install_batch(serial, [{
                    "name": str(operation.get("game") or "التطبيق"),
                    "type": "xapk",
                    "path": operation["apk"],
                }])
            else:
                engine.install(serial, operation["apk"])
        elif is_uninstall:
            engine.uninstall(serial, operation["package_id"])
        elif is_usb_target:
            # USB remains an ordinary local filesystem copy: no ADB or Shizuku.
            engine.start(operation["source"], operation["destination"])
        elif is_pull:
            engine.pull(
                serial,
                operation["source"],
                operation["destination"],
                operation.get("comparison_destination", ""),
            )
        else:
            engine.push(
                serial,
                operation["source"],
                operation["destination"],
                bool(operation.get("sync_enabled", False)),
            )

    @staticmethod
    def _weighted_copy_progress_percent(part_sizes, part_index, part_percent):
        """Weight sequential source parts by their actual local byte sizes."""
        try:
            sizes = [max(0, int(value)) for value in list(part_sizes or [])]
            index = int(part_index)
            current_percent = max(0, min(100, int(part_percent)))
        except (TypeError, ValueError):
            return -1
        total_bytes = sum(sizes)
        if total_bytes <= 0 or index < 0 or index >= len(sizes):
            return -1
        transferred = sum(sizes[:index])
        transferred += int(sizes[index] * current_percent / 100.0)
        return max(0, min(99, int(transferred * 100 / total_bytes)))

    def _operation_progress(self, serial, percent, speed, eta):
        operation = self._active_operations.get(serial, {})
        parts = operation.get("copy_parts") or []
        if parts and operation.get("transfer_backend") != "efootball_saf":
            index = int(operation.get("copy_part_index", 0))
            percent = self._weighted_copy_progress_percent(
                operation.get("copy_part_sizes") or [],
                index,
                percent,
            )
        self._update_operation(
            serial,
            percent=int(percent),
            speed=speed,
            eta=eta
        )
        monitor_engine = operation.get("monitor_engine")
        if monitor_engine is not None:
            monitor_engine.update_transfer_monitor(
                int(percent), str(speed or "--"), str(eta or "--"),
                str(operation.get("status") or ""), str(operation.get("operation") or ""),
            )


    def _advance_copy_part(self, serial, operation):
        """Continue the next sequential copy part on the same target."""
        parts = operation.get("copy_parts") or []
        current_index = int(operation.get("copy_part_index", 0))
        next_index = current_index + 1
        if next_index >= len(parts):
            return False

        part = parts[next_index]
        operation["copy_part_index"] = next_index
        operation["source"] = str(part.get("source") or "")
        operation["destination"] = str(part.get("destination") or "")
        is_usb_target = str(operation.get("target_type") or "android") == "usb_storage"
        operation["phase"] = "local_usb_copy" if is_usb_target else "adb_direct"
        operation["percent"] = self._weighted_copy_progress_percent(
            operation.get("copy_part_sizes") or [],
            next_index,
            0,
        )
        label = str(part.get("label") or "ملفات اللعبة")

        if is_usb_target:
            previous_stats = getattr(operation.get("engine"), "copy_stats", {}) or {}
            accumulated = operation.setdefault(
                "_usb_copy_stats", {"copied_files": 0, "skipped_files": 0}
            )
            accumulated["copied_files"] += max(0, int(previous_stats.get("copied_files", 0)))
            accumulated["skipped_files"] += max(0, int(previous_stats.get("skipped_files", 0)))

        engine = TransferEngine() if is_usb_target else ADBEngine()
        operation["engine"] = engine
        engine.progressChanged.connect(
            lambda percent, speed, eta, s=serial:
            self._operation_progress(s, percent, speed, eta)
        )
        engine.statusChanged.connect(
            lambda message, s=serial:
            self._operation_status_changed(s, message)
        )
        engine.finished.connect(
            lambda success, message, s=serial:
            self._engine_finished_for_device(s, success, message)
        )

        self._update_operation(
            serial,
            percent=operation["percent"],
            status="جاري نسخ " + label,
            operation_text="الجزء " + str(next_index + 1) + " من " + str(len(parts))
                           + " — " + label,
            speed="0 B/s",
            eta="--",
            error=""
        )
        if is_usb_target:
            engine.start(operation["source"], operation["destination"])
        else:
            engine.push(
                serial,
                operation["source"],
                operation["destination"],
                bool(operation.get("sync_enabled", False)),
            )
        return True

    @staticmethod
    def _root_fallback_destination(game_name):
        folder = str(game_name or "GameData").strip()
        for character in ('\\', '/', ':', '*', '?', '"', '<', '>', '|'):
            folder = folder.replace(character, "_")
        folder = folder.replace(" ", "_").strip("._")
        if not folder:
            folder = "GameData"
        return f"/sdcard/{folder}/"

# Preserve the legacy user-confirmed retry to the internal-storage root after an actual ADB write denial.
    def _request_android_data_root_fallback(self, serial, operation, raw_message):
        raw_error = str(raw_message or "")
        operation["raw_error"] = raw_error
        message = self._device_copy_failure_summary(serial, operation, raw_error)
        destination = self._root_fallback_destination(operation.get("game", ""))
        operation.update({
            "awaiting_root_fallback": True,
            "completed": True,
            "phase": "awaiting_root_fallback",
            "status": "بانتظار اختيار وجهة بديلة",
            "operation": "بانتظار اختيار وجهة بديلة",
            "error": message,
            "result": {
                "serial": serial,
                "success": False,
                "message": message,
            },
        })
        self._emit_operation_state()
        self.operationFinished.emit(f"{serial}: FAILED")
        self.transferFinished.emit(False, message)
        self.messageChanged.emit(message)
        operation["engine"] = None

        reason = (
            str(message)
            + "\n\nرسالة ADB الأصلية:\n"
            + raw_error
        )
        self.androidDataFallbackRequested.emit(
            serial,
            str(operation.get("game", "")),
            destination,
            reason,
        )

    def _engine_finished_for_device(self, serial, success, message):
        operation = self._active_operations.get(serial)
        if operation is None or operation.get("completed"):
            return

        phase = operation.get("phase", "normal")
        engine = operation.get("engine")


        if phase == "pubg_flash_picker":
            if not success and "KAFIANET_FLASH_NEEDS_SHIZUKU" in str(message or ""):
                operation["phase"] = "pubg_flash_shizuku_prepare"
                operation["status"] = "رفض Android الكتابة — جاري تجهيز Shizuku"
                operation["operation"] = "تجهيز Shizuku ثم استئناف القراءة من الفلاشة"
                operation["percent"] = 0
                self._update_operation(
                    serial,
                    percent=0,
                    status=operation["status"],
                    operation_text=operation["operation"],
                    speed="--",
                    eta="--",
                    error="",
                )
                if engine is None:
                    operation["phase"] = "final"
                    self._finished_for_device(serial, False, "محرك ADB غير متاح لتجهيز Shizuku.")
                    return
                engine.prepare_shizuku_bridge(
                    serial,
                    str(build_shizuku_apk_path()),
                    str(build_shizuku_helper_apk_path()),
                    str(operation.get("flash_session_token") or ""),
                    str(operation.get("target_package") or "com.tencent.ig"),
                    str(operation.get("destination") or ""),
                    workflow="pubg_otg_flash_shizuku",
                )
                return
            operation["phase"] = "final"
            self._finished_for_device(serial, success, message)
            return

        if phase == "pubg_flash_shizuku_prepare":
            if not success:
                operation["phase"] = "final"
                self._finished_for_device(
                    serial,
                    False,
                    "تعذر تجهيز Shizuku؛ لم يتم نقل ملفات PUBG إلى الكمبيوتر أو إنشاء نسخة وسيطة.\n"
                    + str(message or ""),
                )
                return
            try:
                bridge = json.loads(str(message or "{}"))
                port = int(bridge["port"])
                token = str(bridge["token"])
                if port <= 0 or not token:
                    raise ValueError("Invalid FLASH Shizuku endpoint")
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                if engine is not None:
                    engine.cleanup_shizuku_bridge(serial)
                operation["phase"] = "final"
                self._finished_for_device(serial, False, "تعذر قراءة قناة Shizuku لمسار FLASH: " + str(exc))
                return
            if engine is None:
                operation["phase"] = "final"
                self._finished_for_device(serial, False, "محرك ADB غير متاح لاستئناف FLASH.")
                return
            operation["flash_shizuku_port"] = port
            operation["flash_shizuku_token"] = token
            operation["phase"] = "pubg_flash_shizuku_copy"
            operation["status"] = "جاري النسخ المباشر من الفلاشة عبر Shizuku"
            operation["operation"] = "الفلاشة إلى PUBG Saved — دون وسيط على الكمبيوتر"
            operation["percent"] = 0
            self._update_operation(
                serial,
                percent=0,
                status=operation["status"],
                operation_text=operation["operation"],
                speed="0 B/s",
                eta="--",
                error="",
            )
            engine.start_pubg_flash_shizuku(
                serial, port, token, str(operation.get("flash_job_id") or "")
            )
            return

        if phase == "pubg_flash_shizuku_copy":
            operation["phase"] = "final"
            self._finished_for_device(serial, success, message)
            return

        if phase == "gta_iv_private_install":
            operation["phase"] = "final"
            self._finished_for_device(serial, success, message)
            return

        if phase == "red_dead_shizuku_prepare":
            if not success:
                operation["phase"] = "final"
                self._finished_for_device(
                    serial,
                    False,
                    "تعذر تجهيز Shizuku لتثبيت Red Dead.\n" + str(message or "")
                )
                return
            try:
                bridge = json.loads(str(message or "{}"))
                port = int(bridge["port"])
                token = str(bridge["token"])
                if port <= 0 or not token:
                    raise ValueError("Invalid Shizuku bridge endpoint")
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                if engine is not None:
                    threading.Thread(
                        target=engine.cleanup_shizuku_bridge,
                        args=(serial,),
                        daemon=True,
                    ).start()
                operation["phase"] = "final"
                self._finished_for_device(
                    serial,
                    False,
                    "تعذر قراءة جلسة Shizuku لتثبيت Red Dead: " + str(exc)
                )
                return

            operation["phase"] = "red_dead_shizuku_install"
            self._update_operation(
                serial,
                percent=0,
                status="جاري تثبيت Red Dead عبر Shizuku",
                operation_text="تثبيت Red Dead عبر Shizuku",
                speed="--",
                eta="--",
                error="",
            )
            try:
                threading.Thread(
                    target=run_red_dead_shizuku_install,
                    kwargs={
                        "engine": engine,
                        "device": serial,
                        "apk_path": operation.get("apk"),
                        "install_type": operation.get("install_type"),
                        "package_name": operation.get("red_dead_package_name"),
                        "install_id": operation.get("red_dead_install_id"),
                        "port": port,
                        "token": token,
                        "sync_enabled": bool(operation.get("sync_enabled", False)),
                    },
                    name="KafiaNet-RedDead-Shizuku-" + str(serial),
                    daemon=True,
                ).start()
            except Exception as exc:
                if engine is not None:
                    threading.Thread(
                        target=engine.cleanup_shizuku_bridge,
                        args=(serial,),
                        daemon=True,
                    ).start()
                operation["phase"] = "final"
                self._finished_for_device(serial, False, str(exc))
            return

        if phase == "red_dead_shizuku_install":
            operation["phase"] = "final"
            self._finished_for_device(serial, success, message)
            return

        if phase == "efootball_saf":
            operation["phase"] = "final"
            self._finished_for_device(serial, success, message)
            return

        if phase == "root_helper_launch":
            operation["phase"] = "final"
            operation["local_finalize_pending"] = True
            if not success:
                message = (
                    "اكتمل النسخ إلى الجذر وبقيت الملفات محفوظة، لكن تعذر فتح مساعد الهاتف تلقائياً. "
                    "افتح KafiaNet Assistant يدوياً ثم تابع طلب إذن المجلد.\n"
                    + str(message or "")
                )
            self._finished_for_device(serial, True, message)
            return

        if phase == "local_usb_copy":
            if success and self._advance_copy_part(serial, operation):
                return
            operation["phase"] = "final"
            self._finished_for_device(serial, success, message)
            return

        if phase == "adb_direct":
            if (
                not success
                and operation.get("kind") == "copy"
                and not operation.get("cancelled", False)
                and not operation.get("root_fallback_attempted", False)
                and self._is_android_data_permission_denial(
                    operation.get("destination", ""), message
                )
            ):
                # A confirmed ADB write denial must try Shizuku first. The
                # independent-storage-root option is offered only if Shizuku
                # also reaches the destination writer and receives EACCES/EPERM.
                self._begin_shizuku_fallback(serial, operation, message)
                return
            if success and operation.get("root_fallback_attempted", False):
                self._launch_phone_local_finalize(serial, operation)
                return
            if success and self._advance_copy_part(serial, operation):
                return
            operation["phase"] = "final"
            self._finished_for_device(serial, success, message)
            return

        if phase == "shizuku_prepare":
            if not success:
                combined = (
                    "تعذر تجهيز Shizuku قبل بدء إرسال الملفات؛ لم يتم تأكيد رفض الكتابة "
                    "إلى Android/data، لذلك لم يُفتح النسخ إلى الجذر.\n"
                    + "خطأ تجهيز Shizuku: " + str(message or "سبب غير معروف")
                )
                operation["phase"] = "final"
                self._finished_for_device(serial, False, combined)
                return
            try:
                bridge = json.loads(str(message or "{}"))
                operation["shizuku_port"] = int(bridge["port"])
                operation["shizuku_token"] = str(bridge["token"])
            except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
                if engine is not None:
                    engine.cleanup_shizuku_bridge(serial)
                operation["phase"] = "final"
                self._finished_for_device(
                    serial,
                    False,
                    "تعذر قراءة بيانات جلسة Shizuku قبل بدء النقل؛ لم يتم فتح النسخ إلى الجذر. "
                    + str(exc),
                )
                return

            if engine is None:
                operation["phase"] = "final"
                self._finished_for_device(
                    serial,
                    False,
                    "محرك النقل غير متاح لاستكمال Shizuku؛ لم يتم فتح النسخ إلى الجذر.",
                )
                return
            operation["phase"] = "shizuku_copy"
            operation["status"] = "جاري نسخ الملفات عبر شيزوكو"
            operation["operation"] = "جاري نسخ الملفات عبر شيزوكو"
            operation["percent"] = 0
            operation["speed"] = "0 B/s"
            operation["eta"] = "--"
            self._update_operation(
                serial,
                percent=0,
                status=operation["status"],
                operation_text=operation["operation"],
                speed=operation["speed"],
                eta=operation["eta"],
                error=""
            )
            engine.copy_via_shizuku_bridge(
                serial,
                str(operation["shizuku_port"]),
                operation["shizuku_token"],
                operation["shizuku_job_id"],
                operation["source"],
                operation["destination"],
                operation["target_relative"]
            )
            return

        if phase == "shizuku_copy":
            if (
                not success
                and operation.get("kind") == "copy"
                and not operation.get("cancelled", False)
                and not operation.get("root_fallback_attempted", False)
            ):
                shizuku_error = str(message or "سبب غير معروف")
                if self._is_shizuku_destination_write_denial(
                    operation.get("destination"), shizuku_error
                ):
                    adb_error = str(operation.get("shizuku_original_error") or "")
                    combined = (
                        "ADB copy failed: " + adb_error
                        + "\nShizuku copy failed: " + shizuku_error
                    )
                    self._request_android_data_root_fallback(serial, operation, combined)
                    return

                # A generic Shizuku error is not proof that Android denied a
                # protected write. Keep the original destination untouched and
                # report the failure instead of opening the root-copy fallback.
                operation["phase"] = "final"
                self._finished_for_device(
                    serial,
                    False,
                    "تعذر إكمال النسخ عبر Shizuku دون تأكيد رفض الكتابة إلى المجلد المحمي. "
                    "لم يتم فتح النسخ إلى الجذر تلقائيًا.\n"
                    + shizuku_error,
                )
                return
            if success and self._advance_copy_part(serial, operation):
                return
            operation["phase"] = "final"
            self._finished_for_device(serial, success, message)
            return

        operation["phase"] = "final"
        self._finished_for_device(serial, success, message)

    def _launch_phone_local_finalize(self, serial, operation):
        """After the root copy completes, ask the unified phone helper to finish into Android/data."""
        package_name = str(operation.get("target_package") or "").strip()
        original_destination = str(
            operation.get("original_destination")
            or operation.get("destination")
            or ""
        ).replace("\\", "/").rstrip("/")
        normalized = original_destination
        if normalized.lower().startswith("/sdcard/"):
            normalized = "/storage/emulated/0/" + normalized[len("/sdcard/"):]
        package_root = "/storage/emulated/0/Android/data/" + package_name
        if not package_name:
            operation["phase"] = "final"
            self._finished_for_device(
                serial, True,
                "اكتمل النسخ إلى الجذر، لكن لم يُحدد Package ID صالح لإكمال النقل المحلي."
            )
            return
        normalized_lower = normalized.lower()
        package_root_lower = package_root.lower()
        if normalized_lower == package_root_lower:
            target_relative = ""
        elif normalized_lower.startswith(package_root_lower + "/"):
            target_relative = normalized[len(package_root):].lstrip("/")
        else:
            operation["phase"] = "final"
            self._finished_for_device(
                serial,
                True,
                "اكتمل النسخ إلى مجلد الجذر وبقيت الملفات محفوظة. "
                "لم يمكن تحديد مسار Android/data الأصلي بدقة لإكمال النقل المحلي."
            )
            return

        engine = operation.get("engine")
        if engine is None or not hasattr(engine, "launch_phone_local_finalize"):
            operation["phase"] = "final"
            self._finished_for_device(
                serial, True,
                "اكتمل النسخ إلى الجذر. تعذر تشغيل طلب الإكمال المحلي من نسخة المحرك الحالية؛ "
                "الملفات محفوظة ويمكن فتح مساعد KafiaNet يدوياً."
            )
            return

        source_root = str(operation.get("destination") or "")
        if not source_root:
            operation["phase"] = "final"
            self._finished_for_device(serial, True, "اكتمل النسخ إلى الجذر، لكن مسار نسخة الجذر غير متاح.")
            return

        operation["phase"] = "root_helper_launch"
        operation["status"] = "تم النسخ إلى الجذر — بانتظار إذن المساعد"
        operation["operation"] = "فتح مساعد الهاتف لنقل الملفات إلى المجلد المحمي"
        operation["percent"] = 100
        self._update_operation(
            serial,
            percent=100,
            status=operation["status"],
            operation_text=operation["operation"],
            speed="--",
            eta="--",
            error=""
        )
        self.messageChanged.emit(
            "اكتمل النسخ إلى الجذر. يجري فتح تطبيق KafiaNet Assistant على الهاتف "
            "لطلب إذن مجلد " + package_name + ". بعد ظهور نسبة النقل داخل المساعد يمكنك فصل USB."
        )
        engine.launch_phone_local_finalize(
            serial,
            source_root,
            package_name,
            target_relative,
            str(operation.get("game") or package_name)
        )

    @Slot(str, result=bool)
    def copyToDeviceRoot(self, serial):
        operation = self._active_operations.get(serial)
        if operation is None or not operation.get("awaiting_root_fallback", False):
            self.messageChanged.emit("لا يوجد طلب نسخ بديل معلّق لهذا الهاتف.")
            return False

        original_destination = operation.get(
            "original_destination", operation.get("destination", "")
        )
        destination = self._root_fallback_destination(operation.get("game", ""))
        operation.update({
            "original_destination": original_destination,
            "destination": destination,
            "root_fallback_attempted": True,
            "awaiting_root_fallback": False,
            "completed": False,
            "phase": "adb_direct",
            "status": "جاري النسخ إلى الجذر",
            "percent": 0,
            "operation": "نسخ إلى مجلد مستقل في جذر الذاكرة",
            "speed": "0 B/s",
            "eta": "--",
            "error": "",
            "raw_error": "",
            "history_recorded": False,
        })
        operation.pop("result", None)
        self.messageChanged.emit(
            f"إعادة نسخ {operation.get('game', 'البيانات')} إلى {destination}"
        )
        self._start_operation(operation)
        return True

    @Slot(str, result=bool)
    def declineRootFallback(self, serial):
        operation = self._active_operations.get(serial)
        if operation is None or not operation.get("awaiting_root_fallback", False):
            return False

        operation["awaiting_root_fallback"] = False
        operation["completed"] = True
        operation["phase"] = "final"
        operation["status"] = "فشل"
        operation["operation"] = "تم إلغاء النسخ إلى الجذر"
        message = "تم إلغاء النسخ إلى الجذر؛ لم يُجرَ نقل بديل."
        self._record_transfer_history(operation, False, message)
        self._emit_operation_state()
        self.messageChanged.emit(message)
        return True

    def _begin_shizuku_fallback(self, serial, operation, original_error):
        package_name = str(operation.get("target_package") or "")
        destination = str(operation.get("destination") or "")
        normalized = destination.replace("\\", "/").rstrip("/")
        if normalized.lower().startswith("/sdcard/"):
            normalized = "/storage/emulated/0/" + normalized[len("/sdcard/"):]
        package_root = "/storage/emulated/0/Android/data/" + package_name
        if not package_name or not normalized.lower().startswith((package_root + "/").lower()) and normalized.lower() != package_root.lower():
            operation["phase"] = "final"
            self._finished_for_device(
                serial, False,
                "رفض ADB الكتابة إلى Android/data، ولم يمكن تحديد مجلد اللعبة بدقة. "
                + str(original_error or "")
            )
            return

        relative = normalized[len(package_root):].lstrip("/")
        helper_apk = build_shizuku_helper_apk_path()
        shizuku_apk = build_shizuku_apk_path()
        # The engine first reuses an installed helper; the bundled APK is needed only when absent.

        job_id = secrets.token_hex(12)
        session_token = secrets.token_hex(24)
        monitor_engine = operation.get("monitor_engine")
        if monitor_engine is not None:
            monitor_engine.set_transfer_monitor_token(session_token)
        operation.update({
            "phase": "shizuku_prepare",
            "shizuku_fallback_attempted": True,
            "shizuku_original_error": str(original_error or ""),
            "shizuku_job_id": job_id,
            "shizuku_token": session_token,
            "shizuku_port": 0,
            "target_relative": relative,
            "status": "جاري نسخ الملفات عبر شيزوكو",
            "percent": 0,
            "operation": "جاري نسخ الملفات عبر شيزوكو",
            "speed": "--",
            "eta": "--",
            "error": ""
        })
        self._update_operation(
            serial,
            percent=0,
            status=operation["status"],
            operation_text=operation["operation"],
            speed="--",
            eta="--",
            error=""
        )
        self.messageChanged.emit("جاري نسخ الملفات عبر شيزوكو")
        engine = operation.get("engine")
        if engine is None:
            operation["phase"] = "final"
            self._finished_for_device(serial, False, "محرك ADB غير متاح لتثبيت Shizuku.")
            return
        engine.prepare_shizuku_bridge(
            serial,
            str(shizuku_apk),
            str(helper_apk),
            session_token,
            package_name,
            destination
        )

    def _finished(self, success, message):
        self.messageChanged.emit(message)

    def _device_copy_failure_summary(self, serial, operation, raw_message):
        """Map common OEM/Android storage denials to a useful short message."""
        if operation.get("kind") != "copy":
            return raw_message

        text = str(raw_message or "")
        lowered = text.lower()
        if "kafianet_shizuku_destination_write_denied" in lowered:
            return "رفض ADB الكتابة إلى Android/data، ثم رفض Shizuku الكتابة إلى الوجهة المحمية أيضًا. يمكنك الآن اختيار النسخ إلى مجلد مستقل في جذر الذاكرة."
        if "kafianet_shizuku_destination_access_denied" in lowered:
            return "استطاع Shizuku بدء الفحص لكنه لم يحصل على صلاحية قراءة مجلد Saved. راجع صلاحيات Shizuku وحماية الشركة المصنّعة؛ لم نعتبر المجلد مفقودًا."
        if "kafianet_shizuku_destination_missing" in lowered:
            return "تحقق Shizuku بصلاحيات النقل وأكد أن مجلد Saved غير موجود فعلًا في المسار المحدد؛ شغّل PUBG FLASH على الهاتف حتى تنشئه ثم أعد المحاولة."
        if "kafianet_shizuku_destination_not_directory" in lowered:
            return "تحقق Shizuku أكد أن مسار Saved موجود لكنه ليس مجلدًا صالحًا؛ راجع مسار PUBG FLASH على الهاتف."
        if "kafianet_destination_missing" in lowered:
            return "مجلد الوجهة غير موجود. شغّل اللعبة على الهاتف أولًا حتى تنشئ مجلد Saved ثم أعد المحاولة."
        if "kafianet_destination_not_directory" in lowered:
            return "مسار الوجهة موجود لكنه ليس مجلد Saved صالحًا."
        if "read-only file system" in lowered:
            return "الوجهة أو وحدة التخزين للقراءة فقط؛ لم يتم تشغيل Shizuku لأن هذا ليس رفض كتابة Android/data."
        if "kafianet_no_space" in lowered or self._is_insufficient_storage_failure(text):
            return "مساحة التخزين المتاحة في الهاتف غير كافية لإكمال النسخ."
        if any(marker in lowered for marker in (
            "device offline", "device not found", "unauthorized",
            "no devices/emulators found", "transport error"
        )):
            return "اتصال ADB بالهاتف غير جاهز. افحص كابل USB وموافقة تصحيح USB ثم أعد المحاولة."
        if "kafianet_shizuku_oem_permission_limited" in lowered:
            return (
                "إعدادات حماية الشركة المصنّعة منعت ADB من تشغيل خادم Shizuku. "
                "افتح إرشادات الإصلاح الخاصة بالشركة؛ لم يبدأ نقل الملفات عبر المساعد."
            )
        if "kafianet_shizuku_user_service" in lowered:
            return (
                "تعذر ربط أو تشغيل خدمة Shizuku داخل الهاتف. هذا عطل خدمة/توافق وليس رفض كتابة Saved."
            )
        if "kafianet_shizuku_android16_userservice_incompatible" in lowered:
            return (
                "بدأ Shizuku لكن خدمة النقل تعثرت بتعارض توافق معروف في بعض أجهزة Android 16/HyperOS. "
                "لم نخفض إصدار Shizuku تلقائيًا أو نحذف نسختك الشخصية."
            )
        if "kafianet_shizuku_destination_or_oem_permission_denied" in lowered:
            return (
                "تم تشغيل Shizuku، لكن صلاحية ADB Shell أو الوصول إلى مجلد Saved ما زالت مقيّدة. "
                "افتح إرشادات الإصلاح الخاصة بالشركة المصنّعة."
            )
        permission_markers = (
            "permission denied",
            "remote secure_mkdirs failed",
            "read-only file system",
            "operation not permitted",
            "eacces",
            "errno 13",
        )
        if not any(marker in lowered for marker in permission_markers):
            return raw_message

        destination = str(operation.get("destination", ""))
        if "/android/data/" in destination.lower() or destination.lower().endswith("/android/data"):
            return (
                "الهاتف منع الكتابة داخل Android/data. "
                "افتح «إرشادات الإصلاح» لمعرفة السبب والخطوات المناسبة."
            )

        return (
            "الهاتف رفض الكتابة إلى وجهة النسخ. "
            "افتح «إرشادات الإصلاح» لمعرفة خطوات التشخيص."
        )

    @Slot(str, result=str)
    def deviceCopyHelp(self, serial):
        operation = self._active_operations.get(serial, {})
        info = self._device_info.get(serial, {})
        model = str(info.get("model") or info.get("name") or "Android")
        manufacturer = str(info.get("manufacturer") or "")
        brand_text = (manufacturer + " " + model).strip()
        brand_lower = (manufacturer + " " + model).lower()
        destination = str(operation.get("destination", ""))
        raw_error = str(operation.get("raw_error") or operation.get("error") or "")

        lines = [
            "الجهاز: " + brand_text,
            "",
            "1) افتح قفل الهاتف وأبقِ الشاشة مفتوحة. إذا ظهر طلب «السماح بتصحيح USB» لهذا الكمبيوتر، وافق عليه بعد التأكد أنك تثق بهذا الكمبيوتر.",
            "2) افتح إعدادات المطوّر وتأكد من تفعيل USB debugging. افصل الكابل وأعد توصيله، ثم جرّب منفذًا وكابل بيانات آخر عند الحاجة.",
            "3) Shizuku بدون Root ليس Root؛ يعمل عادة بهوية ADB Shell (uid=2000)، لذلك لا يتجاوز كل قيود Android أو قيود الشركة المصنّعة.",
        ]

        if any(name in brand_lower for name in ("xiaomi", "redmi", "poco", "شاومي", "ريدمي")):
            lines.extend([
                "",
                "شاومي / Redmi / POCO (MIUI أو HyperOS):",
                "• الإعدادات > الإعدادات الإضافية > خيارات المطوّر > USB debugging.",
                "• إذا كان الخيار موجودًا وكان إصدار النظام يطلبه، راجع USB debugging (Security settings) واقبل التحذير بعد قراءته. قد يتطلب النظام موافقة حساب Xiaomi أو شروطًا إضافية.",
                "• خيار Install via USB يتعلق أساسًا بتثبيت APK؛ تفعيله وحده لا يمنح حق الكتابة إلى Android/data.",
                "• خيار USB debugging (Security settings) منفصل عن USB debugging العادي، ويُراجع فقط إذا أبلغ Shizuku أن صلاحيات ADB محدودة.",
            ])
        elif any(name in brand_lower for name in ("oneplus", "oppo", "ون بلس")):
            lines.extend([
                "",
                "OPPO / OnePlus (ColorOS أو OxygenOS حسب الإصدار):",
                "• تأكد أولًا من USB debugging وقبول مفتاح RSA لهذا الكمبيوتر.",
                "• إذا أبلغ Shizuku أن صلاحيات ADB محدودة، راجع Permission monitoring في خيارات المطوّر؛ لا تغيّره بسبب خطأ مسار أو مساحة أو اتصال.",
                "• اختر File transfer فقط إذا كان اتصال USB نفسه غير مستقر.",
            ])
        elif "realme" in brand_lower or "ريلمي" in brand_lower:
            lines.extend([
                "",
                "realme:",
                "• ابدأ بتصحيح USB وقبول مفتاح RSA لهذا الكمبيوتر.",
                "• في بعض إصدارات Realme UI قد يظهر خيار Disable permission monitoring؛ راجعه يدويًا فقط إذا أبلغ Shizuku عن تقييد صلاحيات ADB.",
            ])
        elif "meizu" in brand_lower or "ميزو" in brand_lower:
            lines.extend([
                "",
                "Meizu / Flyme:",
                "• إذا أبلغ Shizuku عن تقييد صلاحيات ADB، راجع Flyme payment protection في خيارات المطوّر.",
                "• لا تغيّر هذا الإعداد إذا كانت المشكلة مجلد Saved مفقودًا أو انقطاع USB.",
            ])
        else:
            lines.extend([
                "",
                "الإعدادات العامة:",
                "• خيارات المطوّر > USB debugging، ثم اقبل مفتاح RSA لهذا الكمبيوتر على شاشة الهاتف.",
            ])

        if "/android/data/" in destination.lower() or destination.lower().endswith("/android/data"):
            lines.extend([
                "",
                "مهم بخصوص Android/data:",
                "يبدأ CN PlayHub بمحاولة ADB مباشرة، ولا يثبت MT Manager أو Shizuku قبل النسخ.",
                "إذا رفض الهاتف فعليًا الكتابة داخل Android/data، يعرض CN PlayHub خيار إعادة النسخ إلى مجلد مستقل في جذر الذاكرة الداخلية.",
                "عند اختيار «نسخ إلى الجذر» يعيد التطبيق إرسال مصدر النسخ إلى /sdcard/<اسم اللعبة>/؛ ولا يبدأ تحويلًا تلقائيًا إلى Shizuku في هذا المسار.",
                "لا يغيّر CN PlayHub صلاحيات الملفات أو يحذف بيانات المصدر عند إعادة النسخ إلى الجذر.",
            ])

        if "kafianet_shizuku_android16_userservice_incompatible" in raw_error.lower():
            lines.extend([
                "",
                "توافق خدمة Shizuku:",
                "• بعض تقارير المطورين وصفت فشل UserService مع Shizuku 13.6.0 على Android 16/HyperOS. هذا لا يعني أن كل أجهزة Xiaomi متأثرة.",
                "• لم يغيّر CN PlayHub إصدار Shizuku الموجود ولم يحذفه تلقائيًا؛ افحص إصدار Shizuku وسجل الخطأ قبل أي تحديث أو تخفيض.",
            ])
        if any(marker in raw_error.lower() for marker in (
            "kafianet_shizuku_destination_write_denied",
            "kafianet_shizuku_oem_permission_limited",
        )):
            lines.extend([
                "",
                "صلاحية Shizuku / حماية الشركة:",
                "• تحقق من تشغيل خادم Shizuku ومنح المساعد الإذن. موافقة الإذن لا تضمن وحدها أن UID 2000 يستطيع الكتابة.",
                "• لا تعطّل إعدادات الحماية إلا إذا ظهر تشخيص صريح بأن صلاحيات ADB محدودة.",
            ])
        if "kafianet_shizuku_user_service" in raw_error.lower():
            lines.extend([
                "",
                "خدمة Shizuku:",
                "• هذه مشكلة ربط أو توافق في خدمة النقل، وليست رفض كتابة Saved. تحقق من إصدار Shizuku، وحالة الخادم، وسجل الخطأ قبل تغيير إعدادات الحماية.",
            ])

        if raw_error:
            lines.extend([
                "",
                "رسالة ADB الأصلية:",
                raw_error,
            ])

        return "\n".join(lines)

    @staticmethod
    def _is_android_data_permission_denial(destination, raw_message):
        target = str(destination or "").replace("\\", "/").lower()
        if "/android/data/" not in target and not target.endswith("/android/data"):
            return False

        lowered = str(raw_message or "").lower()
        # An incomplete transport response is not proof that Android denied a write.
        # Retry the interrupted ADB file before considering the Shizuku fallback.
        transport_failure_markers = (
            "incompleteread",
            "incomplete read",
            "unexpected eof",
            "unexpected end of stream",
            "connection reset",
            "connection aborted",
            "broken pipe",
            "device offline",
            "device disconnected",
        )
        if any(marker in lowered for marker in transport_failure_markers):
            return False

        # ADB may print either "secure_mkdirs failed" or "secure_mkdirs() failed".
        # Normalize the empty call suffix so both forms activate the Shizuku fallback.
        lowered = lowered.replace("secure_mkdirs()", "secure_mkdirs")
        if "kafianet_android_data_permission_denied:" in lowered:
            return True

        # ADB/platform-tools versions vary in how they describe a remote
        # create/write denial. Require both a remote-side operation and an
        # access-denied reason so local source errors do not open the root dialog.
        remote_write_markers = (
            "remote secure_mkdirs failed",
            "remote open failed",
            "remote write failed",
            "remote mkdir failed",
            "remote could not create",
            "remote couldn't create",
            "remote failed to create",
            "failed to create remote",
            "remote create failed",
            "remote file creation failed",
        )
        permission_markers = (
            "permission denied",
            "access denied",
            "operation not permitted",
            "eacces",
            "errno 13",
        )
        return (
            any(marker in lowered for marker in remote_write_markers)
            and any(marker in lowered for marker in permission_markers)
        )

    @staticmethod
    def _is_shizuku_destination_write_denial(destination, raw_message):
        target = str(destination or "").replace("\\", "/").lower()
        if target.startswith("/sdcard/"):
            target = "/storage/emulated/0/" + target[len("/sdcard/"):]
        if "/android/data/" not in target:
            return False
        # This marker is emitted only by the Shizuku-side mkdir/open/rename
        # writer after explicit EACCES or EPERM. Service startup failures,
        # a declined Shizuku prompt, missing paths, storage errors, and
        # transport failures must never offer the independent-root fallback.
        return "kafianet_shizuku_destination_write_denied:" in str(raw_message or "").lower()

    def _launch_efootball_after_transfer(self, serial):
        """Open the installed Ziru_27 game only after SAF transfer and helper removal succeed."""
        package_id = ADB_PACKAGE_IDS["eFootball"]
        engine = ADBEngine()

        def output_text(result):
            return "\n".join(
                str(getattr(result, key, "") or "").strip()
                for key in ("stdout", "stderr")
                if str(getattr(result, key, "") or "").strip()
            ).strip()

        try:
            package_result = engine._run(
                ["-s", str(serial), "shell", "pm", "path", package_id],
                timeout=20,
            )
            package_output = output_text(package_result)
            if package_result.returncode != 0 or "package:" not in package_output:
                raise RuntimeError("لعبة eFootball غير مثبتة على الهاتف.")

            resolve_result = engine._run(
                [
                    "-s", str(serial), "shell", "cmd", "package",
                    "resolve-activity", "--brief",
                    "-a", "android.intent.action.MAIN",
                    "-c", "android.intent.category.LAUNCHER",
                    "-p", package_id,
                ],
                timeout=20,
            )
            component = ""
            for line in output_text(resolve_result).splitlines():
                candidate = line.strip()
                if candidate.startswith(package_id + "/") and "/" in candidate:
                    component = candidate
                    break
            if resolve_result.returncode != 0 or not component:
                raise RuntimeError("لم يجد Android شاشة تشغيل eFootball.")

            launch_result = engine._run(
                [
                    "-s", str(serial), "shell", "am", "start", "-W",
                    "-a", "android.intent.action.MAIN",
                    "-c", "android.intent.category.LAUNCHER",
                    "-n", component,
                ],
                timeout=45,
            )
            launch_output = output_text(launch_result)
            status_ok = bool(re.search(r"(?im)^\\s*Status:\\s*ok\\s*$", launch_output))
            if launch_result.returncode != 0 or not status_ok:
                raise RuntimeError(launch_output or "لم يؤكد Android فتح اللعبة.")
            self.messageChanged.emit("اكتمل النقل وتم فتح eFootball.")
        except Exception as exc:
            self.messageChanged.emit(
                "اكتمل نقل الملفات، لكن تعذر فتح eFootball تلقائيًا: " + str(exc)
            )

    def _finished_for_device(self, serial, success, message):
        print("FINISHED:", serial, success, message)
        operation = self._active_operations.get(serial)
        if operation is None or operation.get("completed"):
            return

        monitor_engine = operation.get("monitor_engine")
        if monitor_engine is not None:
            monitor_engine.finish_transfer_monitor(bool(success), str(message or ""))

        if operation.get("target_type") == "usb_storage" or operation.get("kind") == "pull":
            engine = operation.get("engine")
            stats_name = "copy_stats" if operation.get("target_type") == "usb_storage" else "pull_stats"
            stats = getattr(engine, stats_name, {}) if engine is not None else {}
            accumulated = operation.get("_usb_copy_stats", {}) if operation.get("target_type") == "usb_storage" else {}
            operation["copied_files"] = (
                max(0, int(accumulated.get("copied_files", 0)))
                + max(0, int(stats.get("copied_files", 0)))
            )
            operation["skipped_files"] = (
                max(0, int(accumulated.get("skipped_files", 0)))
                + max(0, int(stats.get("skipped_files", 0)))
            )

        if (
            not success
            and (
                operation.get("kind") == "copy"
                or (
                    operation.get("kind") == "break_copy"
                    and operation.get("target_type") == "usb_storage"
                )
            )
        ):
            operation["raw_error"] = str(message or "")
            if operation.get("root_fallback_attempted"):
                original = str(operation.get("shizuku_original_error") or "")
                message = (
                    "فشل النسخ إلى جذر الذاكرة حتى بعد رفض ADB وShizuku.\\n"
                    + str(message or "")
                    + (("\\nخطأ ADB الأصلي: " + original) if original else "")
                )
            elif operation.get("shizuku_fallback_attempted"):
                original = str(operation.get("shizuku_original_error") or "")
                message = (
                    "فشل النسخ بعد رفض ADB وتجربة Shizuku.\\n"
                    + str(message or "")
                    + (("\\nخطأ ADB الأصلي: " + original) if original else "")
                )
            elif operation.get("target_type") == "usb_storage":
                message = (
                    "فشل النسخ إلى الفلاشة "
                    + str(operation.get("device_name") or serial)
                    + ": " + str(message or "سبب غير معروف")
                )
            else:
                message = self._device_copy_failure_summary(serial, operation, message)

        operation["completed"] = True
        operation["phase"] = "final"
        if (
            operation.get("kind") == "copy"
            and success
            and not operation.get("cancelled", False)
            and operation.get("continue_requested", False)
        ):
            self._continue_devices.discard(str(serial))
        self._emit_device_busy_state()
        operation["status"] = (
            "ملغي" if operation.get("cancelled")
            else "اكتمل" if success
            else "فشل"
        )
        operation["operation"] = (
            "تم إلغاء العملية" if operation.get("cancelled")
            else "اكتمل تثبيت جميع الحزم" if operation.get("install_type") == "batch" and success
            else "اكتمل التثبيت" if operation["kind"] == "install" and success
            else "فشل التثبيت" if operation["kind"] == "install"
            else "اكتمل إلغاء التثبيت" if operation["kind"] == "uninstall" and success
            else "فشل إزالة التثبيت" if operation["kind"] == "uninstall"
            else "اكتمل النسخ من الهاتف" if operation["kind"] == "pull" and success
            else "فشل النسخ من الهاتف" if operation["kind"] == "pull"
            else "اكتمل نسخ الاستراحة إلى الفلاشة" if operation["kind"] == "break_copy" and operation.get("target_type") == "usb_storage" and success
            else "اكتمل نسخ الاستراحة داخل كافية نت" if operation["kind"] == "break_copy" and success
            else "فشل نسخ الاستراحة" if operation["kind"] == "break_copy"
            else "اكتمل النسخ" if success
            else "فشل النسخ"
        )
        operation["percent"] = (
            100 if success and operation["kind"] in ("copy", "pull", "break_copy")
            else operation["percent"]
        )
        operation["error"] = "" if success else message
        operation["result"] = {
            "serial": serial,
            "success": success and not operation.get("cancelled"),
            "message": message
        }

        history_status = self._record_transfer_history(
            operation,
            operation["result"]["success"],
            message
        )
        if operation.get("target_type") == "usb_storage" and history_status in (
            "اكتمل مع تخطي", "تم التخطي"
        ):
            operation["status"] = history_status
            operation["operation"] = (
                f"نسخ {operation.get('copied_files', 0)} ملف جديد، "
                f"وتخطي {operation.get('skipped_files', 0)} ملف موجود"
            )
            self._update_operation(
                serial,
                status=operation["status"],
                operation_text=operation["operation"]
            )
        elif operation.get("kind") == "copy" and history_status == "تكملة":
            operation["status"] = "تكملة"
            operation["operation"] = "تم تسجيل الهاتف في سجل تكملة"
        elif operation.get("kind") == "copy" and history_status == "مساحة غير كافية":
            operation["status"] = "مساحة غير كافية"
            operation["operation"] = "مساحة التخزين غير كافية"
        if operation.get("kind") in ("copy", "break_copy") and history_status in (
            "تكملة", "مساحة غير كافية"
        ):
            self._update_operation(
                serial,
                status=operation["status"],
                operation_text=operation["operation"]
            )

        self._emit_operation_state()
        self.operationFinished.emit(
            f"{serial}: {'SUCCESS' if success else 'FAILED'}"
        )
        self.transferFinished.emit(
            operation["result"]["success"],
            operation["result"]["message"]
        )
        self.messageChanged.emit(message)
        if operation.get("engine") is not None:
            operation["engine"] = None
        if (
            success
            and operation.get("kind") == "copy"
            and operation.get("game") == "eFootball"
            and operation.get("transfer_backend") == "efootball_saf"
            and not operation.get("cancelled", False)
            and not operation.get("launch_after_transfer_started", False)
        ):
            operation["launch_after_transfer_started"] = True
            QTimer.singleShot(
                700,
                lambda selected_serial=str(serial):
                self._launch_efootball_after_transfer(selected_serial),
            )

    @Slot(result="QVariantMap")
    def getIPhoneTransferState(self):
        return self.iphone_transfer_service.state()

    @Slot(result=bool)
    def chooseIPhoneTransferFiles(self):
        selected, _ = QFileDialog.getOpenFileNames(
            None,
            "اختيار ملفات لإرسالها إلى iPhone",
            str(Path.home()),
            "All files (*.*)",
        )
        if not selected:
            return False
        self._iphone_selected_paths = list(selected)
        self.iphone_transfer_service.set_selection(self._iphone_selected_paths)
        return True

    @Slot(result=bool)
    def chooseIPhoneTransferFolder(self):
        selected = QFileDialog.getExistingDirectory(
            None,
            "اختيار مجلد لإرساله إلى iPhone",
            str(Path.home()),
            QFileDialog.Option.ShowDirsOnly,
        )
        if not selected:
            return False
        self._iphone_selected_paths = [selected]
        self.iphone_transfer_service.set_selection(self._iphone_selected_paths)
        return True

    @Slot(str, str, str, result="QVariantMap")
    def startIPhoneTransfer(self, target, receiver_url="", passcode=""):
        target = str(target or "").strip().lower()
        try:
            if target == "vlc":
                self.iphone_transfer_service.start_vlc_upload(
                    receiver_url,
                    self._iphone_selected_paths,
                    passcode,
                )
            elif target == "nplayer":
                self.iphone_transfer_service.start_nplayer_share(
                    self._iphone_selected_paths
                )
            else:
                raise ValueError("اختر VLC أو nPlayer كوجهة نقل.")
        except Exception as exc:
            self.iphone_transfer_service.report_error(str(exc))
        return self.iphone_transfer_service.state()

    @Slot()
    def stopIPhoneTransfer(self):
        self.iphone_transfer_service.stop()

    @Slot()
    def copyIPhoneTransferUrl(self):
        value = self.iphone_transfer_service.share_url
        if value:
            QGuiApplication.clipboard().setText(value)

    def _get_legacy_adb_wifi_state(self):
        with self._legacy_adb_wifi_lock:
            return dict(self._legacy_adb_wifi_state)

    def _set_legacy_adb_wifi_state(self, status, message, **updates):
        with self._legacy_adb_wifi_lock:
            state = dict(self._legacy_adb_wifi_state)
            state.update(updates)
            state["status"] = str(status)
            state["message"] = str(message)
            self._legacy_adb_wifi_state = state
        self.legacyAdbWifiChanged.emit(dict(state))
        return state

    @Slot(result="QVariantMap")
    def getLegacyAdbWifiState(self):
        return self._get_legacy_adb_wifi_state()

    @Slot(result="QVariantMap")
    def startLegacyAdbWifiForSelectedDevice(self):
        """Run legacy ADB-over-TCP setup only after an explicit user action."""
        candidates = []
        for candidate in [self.selected_device, *self.selected_devices]:
            candidate = str(candidate or "").strip()
            if candidate and candidate not in candidates:
                info = self._device_info.get(candidate, {})
                if info.get("type") != "usb_storage":
                    candidates.append(candidate)

        serial = next(
            (
                candidate for candidate in candidates
                if (
                    self._active_operations.get(candidate) is None
                    or self._active_operations[candidate].get("completed", False)
                )
            ),
            "",
        )
        if not serial:
            if candidates:
                return self._set_legacy_adb_wifi_state(
                    "error",
                    "الهاتف المحدد مشغول بعملية نقل. انتظر انتهاءها ثم أعد المحاولة.",
                    device_serial=candidates[0],
                    ip="",
                )
            return self._set_legacy_adb_wifi_state(
                "error",
                "حدد هاتف Android أولاً من قائمة الأجهزة.",
                device_serial="",
                ip="",
            )

        info = self._device_info.get(serial, {})

        with self._legacy_adb_wifi_lock:
            if (
                self._legacy_adb_wifi_thread is not None
                and self._legacy_adb_wifi_thread.is_alive()
            ):
                return dict(self._legacy_adb_wifi_state)

            state = self._set_legacy_adb_wifi_state(
                "starting",
                "يجري فحص الهاتف المحدد وتجهيز اتصال ADB عبر Wi-Fi. لا تفصل الكابل الآن.",
                device_serial=serial,
                ip="",
            )
            physical_id = str(info.get("physical_id") or "").strip()
            worker = threading.Thread(
                target=self._legacy_adb_wifi_worker,
                args=(serial, physical_id),
                name="CN-PlayHub-Legacy-ADB-WiFi",
                daemon=True,
            )
            self._legacy_adb_wifi_thread = worker
            worker.start()
            return state

    def _legacy_adb_wifi_worker(self, old_serial, expected_physical_id):
        try:
            self._set_legacy_adb_wifi_state(
                "checking",
                "يتم الآن فحص إصدار Android وعنوان Wi-Fi للهاتف المحدد...",
                device_serial=old_serial,
                ip="",
            )
            result = self.adb_engine.enable_legacy_adb_wifi(old_serial)
            if not result.get("ok"):
                self._set_legacy_adb_wifi_state(
                    "error",
                    str(result.get("message") or "تعذر تفعيل اتصال ADB عبر Wi-Fi."),
                    device_serial=old_serial,
                    ip=str(result.get("ip") or ""),
                    android_sdk=result.get("android_sdk"),
                )
                return

            endpoint = str(result.get("serial") or "").strip()
            if not endpoint:
                raise RuntimeError("لم يُرجع محرك ADB عنوان اتصال الهاتف بعد التهيئة.")

            self._set_legacy_adb_wifi_state(
                "connecting",
                "تم تفعيل وضع TCP/IP؛ يجري التحقق من ظهور الهاتف بالاتصال اللاسلكي...",
                device_serial=endpoint,
                ip=str(result.get("ip") or ""),
                android_sdk=result.get("android_sdk"),
            )
            devices = self.adb_engine.get_devices()
            connected = next(
                (
                    item for item in devices
                    if str(item.get("serial") or "") == endpoint
                ),
                None,
            )
            if connected is None:
                raise RuntimeError(
                    "نجح أمر ADB، لكن الهاتف لم يظهر ضمن الأجهزة المتصلة بعد إعادة الاكتشاف."
                )

            actual_physical_id = str(connected.get("physical_id") or "").strip()
            if (
                expected_physical_id
                and actual_physical_id
                and expected_physical_id.casefold() != actual_physical_id.casefold()
            ):
                raise RuntimeError(
                    "تغيّرت هوية الهاتف أثناء التحويل؛ أوقفت تحديث التحديد لتجنب اختيار جهاز آخر."
                )

            # Pin this explicit switch to the requested IP endpoint. ADB may
            # briefly report both USB and TCP transports for one physical phone.
            with self._legacy_adb_wifi_lock:
                self._pending_adb_serial_remap[old_serial] = endpoint
            # The UI/controller remaps the selected serial by physical identity.
            self.adbDiscoveryCompleted.emit(devices)
            self._set_legacy_adb_wifi_state(
                "connected",
                str(result.get("message") or "الهاتف جاهز للاتصال عبر Wi-Fi. يمكنك فصل الكابل."),
                device_serial=endpoint,
                ip=str(result.get("ip") or ""),
                android_sdk=result.get("android_sdk"),
            )
        except Exception as exc:
            print(
                "LEGACY ADB WIFI ACTIVATION FAILED:",
                type(exc).__name__,
                str(exc),
            )
            self._set_legacy_adb_wifi_state(
                "error",
                "تعذر تفعيل الاتصال عبر Wi-Fi: " + str(exc),
                device_serial=old_serial,
                ip="",
            )
        finally:
            with self._legacy_adb_wifi_lock:
                if self._legacy_adb_wifi_thread is threading.current_thread():
                    self._legacy_adb_wifi_thread = None

    def _get_wireless_pairing_state(self):
        with self._wireless_pairing_state_lock:
            return dict(self._wireless_pairing_state)

    def _set_wireless_pairing_state(self, status, message, **updates):
        with self._wireless_pairing_state_lock:
            state = dict(self._wireless_pairing_state)
            state.update(updates)
            state["status"] = str(status)
            state["message"] = str(message)
            self._wireless_pairing_state = state
        self.wirelessPairingChanged.emit(dict(state))
        return state

    @Slot(result="QVariantMap")
    def getWirelessPairingState(self):
        return self._get_wireless_pairing_state()

    @Slot(result="QVariantMap")
    def startWirelessPairing(self):
        """Show a short-lived AOSP-compatible QR and pair the scanning phone."""
        with self._wireless_pairing_lock:
            if (
                self._wireless_pairing_thread is not None
                and self._wireless_pairing_thread.is_alive()
            ):
                return self._get_wireless_pairing_state()

            alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
            service_name = "studio-" + "".join(
                secrets.choice(alphabet) for _ in range(10)
            )
            password = "".join(
                secrets.choice(alphabet) for _ in range(16)
            )
            qr_path = Path(tempfile.gettempdir()) / (
                "CNPlayHub-" + service_name + "-pairing.png"
            )

            try:
                save_adb_pairing_qr(qr_path, service_name, password)
            except Exception as exc:
                return self._set_wireless_pairing_state(
                    "error",
                    "تعذر إنشاء رمز QR: " + str(exc),
                    qr_url="",
                    service_name="",
                    device_serial="",
                )

            self._wireless_pairing_cancel_event.clear()
            self._wireless_pairing_qr_path = str(qr_path)
            self._wireless_pairing_password = password
            qr_url = QUrl.fromLocalFile(str(qr_path)).toString()
            state = self._set_wireless_pairing_state(
                "waiting_scan",
                "امسح رمز QR من الهاتف: تصحيح الأخطاء اللاسلكي ← الاقتران باستخدام QR.",
                qr_url=qr_url,
                service_name=service_name,
                device_serial="",
            )

            worker = threading.Thread(
                target=self._wireless_pairing_worker,
                args=(service_name, password),
                name="CN-PlayHub-Wireless-QR-Pairing",
                daemon=True,
            )
            self._wireless_pairing_thread = worker
            worker.start()
            return state

    def _wait_for_adb_mdns_service(
        self,
        service_type,
        *,
        instance_name="",
        host="",
        timeout_seconds=120,
    ):
        deadline = time.monotonic() + max(1, int(timeout_seconds))
        while time.monotonic() < deadline:
            if self._wireless_pairing_cancel_event.is_set():
                return None
            try:
                result = self.adb_engine._run(
                    ["mdns", "services"],
                    timeout=8,
                )
                if result.returncode == 0:
                    matches = parse_adb_mdns_services(
                        result.stdout,
                        service_type,
                        instance_name=instance_name,
                        host=host,
                    )
                    if matches:
                        return matches[0]
            except Exception as exc:
                print("WIRELESS QR mDNS DISCOVERY WARNING:", type(exc).__name__, str(exc))
            self._wireless_pairing_cancel_event.wait(1.0)
        return None

    def _read_adb_online_rows(self):
        try:
            result = self.adb_engine._run(["devices", "-l"], timeout=8)
        except Exception as exc:
            print("WIRELESS QR DEVICE LIST WARNING:", type(exc).__name__, str(exc))
            return []

        rows = []
        for line in (result.stdout or "").splitlines():
            parts = line.strip().split()
            if len(parts) >= 2 and parts[1] == "device":
                rows.append({"serial": parts[0], "details": " ".join(parts[2:])})
        return rows

    def _connect_qr_paired_phone(self, connect_service):
        instance = str(connect_service["instance"])
        endpoint = str(connect_service["endpoint"])
        expected_aliases = {
            instance,
            instance + "._adb-tls-connect._tcp",
            instance + "_adb-tls-connect._tcp",
        }

        # Give ADB's own mDNS auto-connect a moment to claim the advertised
        # transport. Only use an explicit endpoint fallback if it did not.
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            if self._wireless_pairing_cancel_event.is_set():
                return ""
            for row in self._read_adb_online_rows():
                if row["serial"] in expected_aliases:
                    return row["serial"]
            self._wireless_pairing_cancel_event.wait(0.5)

        if self._wireless_pairing_cancel_event.is_set():
            return ""

        connect_result = self.adb_engine._run(
            ["connect", endpoint],
            timeout=15,
        )
        connect_text = self.adb_engine._result_text(connect_result)
        print("WIRELESS QR CONNECT RESULT:", connect_text or "no output")

        state_result = self.adb_engine._run(
            ["-s", endpoint, "get-state"],
            timeout=8,
        )
        if (
            state_result.returncode == 0
            and str(state_result.stdout or "").strip().lower() == "device"
        ):
            return endpoint

        # ADB may finish its mDNS auto-connect just after the direct fallback.
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self._wireless_pairing_cancel_event.is_set():
                return ""
            for row in self._read_adb_online_rows():
                if row["serial"] in expected_aliases:
                    return row["serial"]
            self._wireless_pairing_cancel_event.wait(0.5)

        raise RuntimeError(
            "تم الاقتران، لكن تعذر إنشاء اتصال ADB. "
            "تأكد أن الهاتف والكمبيوتر على الشبكة المحلية نفسها وأن خدمة "
            "Wireless debugging ما زالت مفعّلة."
        )

    def _wireless_pairing_worker(self, service_name, password):
        try:
            self._set_wireless_pairing_state(
                "waiting_scan",
                "بانتظار مسح الرمز وظهور خدمة الاقتران على الشبكة المحلية...",
            )
            pairing_service = self._wait_for_adb_mdns_service(
                "_adb-tls-pairing._tcp",
                instance_name=service_name,
                timeout_seconds=120,
            )
            if self._wireless_pairing_cancel_event.is_set():
                self._set_wireless_pairing_state(
                    "cancelled", "تم إلغاء إضافة الهاتف.", qr_url=""
                )
                return
            if pairing_service is None:
                raise TimeoutError(
                    "لم نكتشف الهاتف بعد مسح QR. تأكد من تفعيل Wireless debugging "
                    "وأن الهاتف والكمبيوتر على الشبكة المحلية نفسها."
                )

            self._set_wireless_pairing_state(
                "pairing",
                "تم اكتشاف الهاتف؛ يجري الآن تنفيذ الاقتران المشفّر...",
            )
            try:
                pair_result = self.adb_engine._run(
                    ["pair", pairing_service["endpoint"], password],
                    timeout=35,
                )
            except subprocess.TimeoutExpired:
                raise RuntimeError(
                    "انتهت مهلة الاقتران؛ أعد فتح شاشة Pair device with QR وحاول مجددًا."
                ) from None
            pair_output = self.adb_engine._result_text(pair_result)
            safe_output = pair_output.replace(password, "[hidden]")
            if (
                pair_result.returncode != 0
                or "successfully paired" not in pair_output.casefold()
            ):
                raise RuntimeError(
                    "فشل الاقتران الرسمي عبر QR. "
                    + (safe_output or "لم يؤكد ADB نجاح الاقتران.")
                )

            self._wireless_pairing_password = ""
            qr_path = self._wireless_pairing_qr_path
            self._wireless_pairing_qr_path = ""
            if qr_path:
                try:
                    Path(qr_path).unlink(missing_ok=True)
                except OSError as cleanup_error:
                    print("WIRELESS QR IMAGE CLEANUP WARNING:", str(cleanup_error))

            if self._wireless_pairing_cancel_event.is_set():
                self._set_wireless_pairing_state(
                    "cancelled", "تم إلغاء إضافة الهاتف.", qr_url=""
                )
                return

            self._set_wireless_pairing_state(
                "connecting",
                "نجح الاقتران؛ يجري اكتشاف منفذ الاتصال والاتصال بالهاتف تلقائيًا...",
            )
            connect_service = self._wait_for_adb_mdns_service(
                "_adb-tls-connect._tcp",
                host=pairing_service["host"],
                timeout_seconds=35,
            )
            if connect_service is None:
                raise TimeoutError(
                    "نجح الاقتران، لكن لم تظهر خدمة الاتصال اللاسلكي. "
                    "اترك Wireless debugging مفعّلًا وحاول تحديث اكتشاف الأجهزة."
                )

            connected_serial = self._connect_qr_paired_phone(connect_service)
            if self._wireless_pairing_cancel_event.is_set():
                self._set_wireless_pairing_state(
                    "cancelled", "تم إلغاء إضافة الهاتف.", qr_url=""
                )
                return
            if not connected_serial:
                raise RuntimeError("لم يتم تأكيد اتصال ADB بالهاتف.")

            # Complete a fresh discovery from this worker instead of relying on
            # the periodic worker slot (which may already be occupied).
            self._discover_adb_devices()
            self._set_wireless_pairing_state(
                "connected",
                "اكتمل الاقتران والاتصال تلقائيًا. الهاتف جاهز للاستخدام.",
                device_serial=connected_serial,
            )
        except Exception as exc:
            if self._wireless_pairing_cancel_event.is_set():
                self._set_wireless_pairing_state(
                    "cancelled", "تم إلغاء إضافة الهاتف.", qr_url=""
                )
            else:
                print(
                    "WIRELESS QR PAIRING FAILED:",
                    type(exc).__name__,
                    str(exc),
                )
                self._set_wireless_pairing_state(
                    "error",
                    "تعذرت إضافة الهاتف: " + str(exc),
                )
        finally:
            self._wireless_pairing_password = ""
            with self._wireless_pairing_lock:
                if self._wireless_pairing_thread is threading.current_thread():
                    self._wireless_pairing_thread = None

    @Slot()
    def cancelWirelessPairing(self):
        self._wireless_pairing_cancel_event.set()
        self._wireless_pairing_password = ""
        path = self._wireless_pairing_qr_path
        self._wireless_pairing_qr_path = ""
        if path:
            try:
                Path(path).unlink(missing_ok=True)
            except OSError as exc:
                print("WIRELESS QR IMAGE CLEANUP WARNING:", str(exc))

        current = self._get_wireless_pairing_state()
        if current.get("status") in {
            "waiting_scan", "pairing", "connecting"
        }:
            self._set_wireless_pairing_state(
                "cancelled",
                "تم إلغاء إضافة الهاتف.",
                qr_url="",
            )

    @Slot(result=list)
    def getADBDevices(self):
        # Synchronous compatibility entry point for tests/non-UI callers.
        return self._apply_adb_devices(self.adb_engine.get_devices())

    @staticmethod
    def _usb_signature(devices):
        return tuple(sorted(
            (
                str(item.get("serial") or item.get("id") or ""),
                str(item.get("root") or ""),
                str(item.get("name") or ""),
                int(item.get("total_bytes") or 0),
            )
            for item in (devices or [])
        ))

    @Slot()
    def refreshUsbStorageDevices(self):
        """Poll removable volumes so USB flash hot-plug appears without reopening the popup."""
        try:
            devices = enumerate_removable_storage_devices()
        except Exception as exc:
            print("USB STORAGE DISCOVERY FAILED:", exc)
            devices = []

        signature = self._usb_signature(devices)
        if signature == self._usb_device_signature:
            return

        self._usb_device_signature = signature
        self._last_usb_devices = devices
        print("USB STORAGE DEVICES:", devices)
        self._apply_all_devices()

    @Slot()
    def refreshADBDevices(self):
        # ADB commands can stall on disconnected devices; never run discovery
        # directly on the Qt UI thread. USB volumes are polled independently.
        with self._adb_discovery_lock:
            if (
                self._adb_discovery_thread is not None
                and self._adb_discovery_thread.is_alive()
            ):
                return

            self._adb_discovery_thread = threading.Thread(
                target=self._discover_adb_devices,
                name="KafiaNet-ADB-Discovery",
                daemon=True
            )
            worker = self._adb_discovery_thread

        worker.start()

    def _discover_adb_devices(self):
        try:
            devices = self.adb_engine.get_devices()
        except Exception as exc:
            print("ADB DISCOVERY FAILED:", exc)
            devices = []
        self.adbDiscoveryCompleted.emit(devices)

    @Slot(list)
    def _apply_adb_devices(self, devices):
        android_devices = [
            dict(item)
            for item in (devices or [])
            if str(item.get("type") or "android") != "usb_storage"
        ]

        # A USB serial becomes IP:5555 after the explicit legacy Wi-Fi setup.
        # Keep the user's current selection attached to the same physical phone.
        previous_info = self._device_info
        incoming_serials = {
            str(item.get("serial") or "") for item in android_devices
        }
        with self._legacy_adb_wifi_lock:
            pending_serial_remap = {
                old_serial: endpoint
                for old_serial, endpoint in self._pending_adb_serial_remap.items()
                if endpoint in incoming_serials
            }
            for old_serial in pending_serial_remap:
                self._pending_adb_serial_remap.pop(old_serial, None)
        incoming_by_physical_id = {}
        incoming_info_by_serial = {}
        for item in android_devices:
            serial = str(item.get("serial") or "")
            incoming_info_by_serial[serial] = item
            physical_id = str(item.get("physical_id") or "").strip().casefold()
            if physical_id:
                incoming_by_physical_id.setdefault(physical_id, []).append(serial)

        remapped_deselected = set(self._busy_deselected_device_keys)
        for old_serial, old_item in previous_info.items():
            old_identity = self._device_identity_key(old_item)
            if not old_identity:
                continue
            physical_id = str(old_item.get("physical_id") or "").strip().casefold()
            candidates = incoming_by_physical_id.get(physical_id, []) if physical_id else []
            forced = pending_serial_remap.get(old_serial, "")
            replacement = (
                forced if forced in incoming_serials
                else next((candidate for candidate in candidates if candidate), "")
                or (old_serial if old_serial in incoming_serials else "")
            )
            if old_identity in self._busy_deselected_device_keys and replacement:
                new_identity = self._device_identity_key(incoming_info_by_serial.get(replacement, {}))
                if new_identity:
                    remapped_deselected.add(new_identity)
            old_alias = self._device_aliases.get(old_identity)
            if old_alias and replacement:
                new_identity = self._device_identity_key(incoming_info_by_serial.get(replacement, {}))
                if new_identity and new_identity != old_identity:
                    self._device_aliases.setdefault(new_identity, old_alias)
                    self._device_aliases.pop(old_identity, None)
        self._busy_deselected_device_keys = remapped_deselected

        remapped_selection = []
        for old_serial in self.selected_devices:
            old_item = previous_info.get(old_serial, {})
            if old_item.get("type") == "usb_storage":
                # ADB refreshes must never clear a selected removable drive.
                remapped_selection.append(old_serial)
                continue
            physical_id = str(old_item.get("physical_id") or "").strip().casefold()
            candidates = incoming_by_physical_id.get(physical_id, []) if physical_id else []
            forced_replacement = pending_serial_remap.get(old_serial, "")
            replacement = (
                forced_replacement
                if forced_replacement in incoming_serials
                else next((candidate for candidate in candidates if candidate), "")
            )
            candidate_serial = replacement or old_serial
            candidate_info = incoming_info_by_serial.get(candidate_serial, old_item)
            candidate_identity = self._device_identity_key(candidate_info)
            if (
                candidate_serial in incoming_serials
                and (not candidate_identity or candidate_identity not in self._busy_deselected_device_keys)
                and candidate_serial not in remapped_selection
            ):
                remapped_selection.append(candidate_serial)

        # The singular primary target must always be derived from the actual
        # multi-selection. Preserving old selected_device independently lets an
        # unchecked-but-still-connected busy phone become an implicit fallback.
        self.selected_devices = remapped_selection
        self.selected_device = next(
            (
                serial for serial in remapped_selection
                if (
                    incoming_info_by_serial.get(serial)
                    or previous_info.get(serial, {})
                ).get("type") != "usb_storage"
            ),
            "",
        )

        remapped_continue_devices = set()
        for old_serial in self._continue_devices:
            if old_serial in incoming_serials:
                remapped_continue_devices.add(old_serial)
                continue
            old_item = previous_info.get(old_serial, {})
            physical_id = str(old_item.get("physical_id") or "").strip().casefold()
            candidates = incoming_by_physical_id.get(physical_id, []) if physical_id else []
            forced_replacement = pending_serial_remap.get(old_serial, "")
            replacement = (
                forced_replacement
                if forced_replacement in incoming_serials
                else next((candidate for candidate in candidates if candidate), "")
            )
            # Keep the pending opt-in if the phone temporarily disappears. If
            # its ADB serial changes, follow the same physical phone identity.
            remapped_continue_devices.add(replacement or old_serial)
        self._continue_devices = remapped_continue_devices

        def remap_phone_option(option_serials):
            remapped = set()
            for old_serial in option_serials:
                if old_serial in incoming_serials:
                    remapped.add(old_serial)
                    continue
                old_item = previous_info.get(old_serial, {})
                physical_id = str(old_item.get("physical_id") or "").strip().casefold()
                candidates = incoming_by_physical_id.get(physical_id, []) if physical_id else []
                forced_replacement = pending_serial_remap.get(old_serial, "")
                replacement = (
                    forced_replacement
                    if forced_replacement in incoming_serials
                    else next((candidate for candidate in candidates if candidate), "")
                )
                remapped.add(replacement or old_serial)
            return remapped

        self._sync_devices = remap_phone_option(self._sync_devices)
        self._protected_path_devices = remap_phone_option(
            self._protected_path_devices
        )

        preferred_serials = set(self.selected_devices)
        if self.selected_device:
            preferred_serials.add(self.selected_device)
        preferred_serials.update(
            serial
            for serial, operation in self._active_operations.items()
            if not operation.get("completed", False)
        )
        self._last_adb_devices = deduplicate_adb_devices(
            android_devices,
            preferred_serials=preferred_serials,
        )
        return self._apply_all_devices()

    def _apply_all_devices(self):
        devices = [
            dict(item, type="android", units=1)
            for item in self._last_adb_devices
        ] + [
            dict(item, type="usb_storage", units=1)
            for item in self._last_usb_devices
        ]
        print("AVAILABLE COPY TARGETS:", devices)

        now = time.time()
        available_serials = {
            str(item.get("serial") or item.get("id") or "")
            for item in devices
            if item.get("serial") or item.get("id")
        }
        for item in devices:
            serial = str(item.get("serial") or item.get("id") or "")
            item["serial"] = serial
            if serial and serial not in self._device_first_seen:
                self._device_first_seen[serial] = now

        for serial in list(self._device_first_seen):
            if serial not in available_serials:
                self._device_first_seen.pop(serial, None)

        devices.sort(
            key=lambda item: self._device_first_seen.get(
                str(item.get("serial") or ""), 0.0
            ),
            reverse=True
        )
        self._save_settings()

        busy_serials = {
            serial for serial, operation in self._active_operations.items()
            if not operation.get("completed", False)
        }
        devices_by_serial = {str(item.get("serial") or ""): item for item in devices}
        self.selected_devices = [
            serial for serial in self.selected_devices
            if serial in available_serials
            and (not self._device_identity_key(devices_by_serial.get(serial, {}))
                 or self._device_identity_key(devices_by_serial.get(serial, {}))
                 not in self._busy_deselected_device_keys)
        ]
        self._device_info = {}
        android_serials = set()
        for item in devices:
            serial = str(item.get("serial") or "")
            item_type = str(item.get("type") or "android")
            original_name = str(item.get("name") or item.get("model") or serial or "Android").strip()
            identity = self._device_identity_key(item)
            display_name = str(self._device_aliases.get(identity) or "").strip() or original_name
            item["original_name"] = original_name
            item["display_name"] = display_name
            item["units"] = 1
            if item_type != "usb_storage":
                android_serials.add(serial)
            self._device_info[serial] = item

        selected_android = [
            serial for serial in self.selected_devices
            if serial in android_serials
        ]
        if self.selected_device not in selected_android:
            self.selected_device = (
                selected_android[0] if selected_android else ""
            )

        qml_devices = []
        for item in devices:
            serial = str(item.get("serial") or "")
            qml_devices.append({
                "serial": serial,
                "physicalId": str(item.get("physical_id") or ""),
                "selected": serial in self.selected_devices,
                "continueEnabled": serial in self._continue_devices,
                "syncEnabled": serial in self._sync_devices,
                "protectedPathEnabled": serial in self._protected_path_devices,
                "model": item.get("display_name", serial),
                "name": item.get("display_name", serial),
                "originalName": item.get("original_name", item.get("display_name", serial)),
                "type": item.get("type", "android"),
                "units": int(item.get("units") or 1),
                "root": str(item.get("root") or ""),
                "drive": str(item.get("drive") or ""),
                "busy": serial in busy_serials,
                "capacityText": str(item.get("capacity_text") or ""),
                "freeText": str(item.get("free_text") or ""),
                "unitPrice": int(item.get("unit_price") or 500),
                "billingValue": int(item.get("billing_value") or 500),
                "firstSeen": self._device_first_seen.get(serial, 0.0),
            })

        self.adbDevicesChanged.emit(qml_devices)
        self._emit_break_devices()
        return devices

    def _selected_targets_include_usb_storage(self):
        return any(
            self._device_info.get(serial, {}).get("type") == "usb_storage"
            for serial in self.selected_devices
        )

    def _reject_usb_for_android_only_action(self, action_name):
        if not self._selected_targets_include_usb_storage():
            return False
        self._reject_operation(
            "تم تحديد فلاش USB. الفلاشة مخصصة لنسخ ملفات الألعاب فقط؛ "
            "أزل تحديدها لتنفيذ " + str(action_name) + " على هواتف Android."
        )
        return True

    @Slot(str)
    def selectADBDevice(self, device):
        info = self._device_info.get(device, {})
        active = self._active_operations.get(device)
        if active and not active.get("completed", False):
            self.messageChanged.emit("هذا الجهاز مشغول بعملية نسخ جارية: " + str(device))
            return
        if info.get("type") == "usb_storage":
            self.setADBDeviceSelection([device])
            return

        identity = self._device_identity_key(info)
        if identity:
            self._busy_deselected_device_keys.discard(identity)
        self.selected_device = device
        self.selected_devices = [device] if device else []
        print("ADB DEVICE SELECTED:", device)
        self.messageChanged.emit(f"تم تحديد الجهاز: {device}")

    @staticmethod
    def _device_identity_key(device_info):
        info = device_info if isinstance(device_info, dict) else {}
        physical_id = str(info.get("physical_id") or "").strip().casefold()
        if physical_id:
            return "physical:" + physical_id
        serial = str(info.get("serial") or info.get("id") or "").strip().casefold()
        return "serial:" + serial if serial else ""

    @Slot(str, str, result=bool)
    def renameADBDevice(self, serial, new_name):
        """Change only the display label shown inside this app."""
        serial = str(serial or "").strip()
        info = self._device_info.get(serial)
        if not serial or not info or info.get("type") == "usb_storage":
            self.messageChanged.emit("اختر هاتف Android متصلاً لتغيير اسمه داخل التطبيق.")
            return False
        alias = str(new_name or "").strip()
        if not alias or len(alias) > 32 or any(ord(char) < 32 for char in alias):
            self.messageChanged.emit("اكتب اسماً من 1 إلى 32 حرفاً، دون محارف تحكم.")
            return False
        identity = self._device_identity_key(info)
        if not identity:
            self.messageChanged.emit("تعذر تحديد هوية الهاتف لحفظ الاسم المحلي.")
            return False
        original = str(info.get("original_name") or info.get("name") or info.get("model") or serial).strip()
        previous = self._device_aliases.get(identity)
        if alias.casefold() == original.casefold():
            self._device_aliases.pop(identity, None)
        else:
            self._device_aliases[identity] = alias
        if not self._save_settings():
            if previous:
                self._device_aliases[identity] = previous
            else:
                self._device_aliases.pop(identity, None)
            self.messageChanged.emit("تعذر حفظ الاسم المحلي؛ لم يتغير اسم الهاتف.")
            return False
        self._apply_all_devices()
        self.messageChanged.emit("تم تغيير الاسم المعروض داخل KafiaNet فقط؛ اسم الهاتف الأصلي لم يتغير.")
        return True

    @Slot(list)
    def setADBDeviceSelection(self, devices):
        known = set(self._device_info)
        busy = {
            serial for serial, operation in self._active_operations.items()
            if not operation.get("completed", False)
        }
        previously_selected = set(self.selected_devices)
        requested = []
        for device in devices:
            if isinstance(device, str) and device in known and device not in requested:
                requested.append(device)
        requested_set = set(requested)
        for serial in previously_selected.intersection(busy):
            if serial not in requested_set:
                identity = self._device_identity_key(self._device_info.get(serial, {}))
                if identity:
                    self._busy_deselected_device_keys.add(identity)
        for serial in requested_set:
            if serial not in busy:
                identity = self._device_identity_key(self._device_info.get(serial, {}))
                if identity:
                    self._busy_deselected_device_keys.discard(identity)
        selected = []
        for serial in requested:
            identity = self._device_identity_key(self._device_info.get(serial, {}))
            if identity and identity in self._busy_deselected_device_keys:
                continue
            if serial not in busy or serial in previously_selected:
                selected.append(serial)
        self.selected_devices = selected
        self.selected_device = next(
            (serial for serial in selected
             if self._device_info.get(serial, {}).get("type") != "usb_storage"),
            ""
        )
        if self._pubg_flash_source_serial and self._pubg_flash_source_serial not in selected:
            self._pubg_flash_source_serial = ""
            self.pubgFlashSourceChanged.emit("")
        print("COPY TARGETS SELECTED:", self.selected_devices)

    @Slot(str, bool, result=bool)
    def setDeviceContinueEnabled(self, serial, enabled):
        """Opt one Android phone into the continuation register for its next successful copy."""
        serial = str(serial or "").strip()
        info = self._device_info.get(serial, {})
        if not serial or not info or info.get("type") == "usb_storage":
            return False

        operation = self._active_operations.get(serial)
        if operation and not operation.get("completed", False):
            self.messageChanged.emit(
                "لا يمكن تغيير خيار تكملة أثناء نقل الملفات إلى هذا الهاتف."
            )
            return False

        if bool(enabled):
            self._continue_devices.add(serial)
        else:
            self._continue_devices.discard(serial)

        self._emit_device_busy_state()
        return True

    @Slot(str, bool, result=bool)
    def setDeviceSyncEnabled(self, serial, enabled):
        """Set the optional ADB/SAF sync mode for one physical phone."""
        serial = str(serial or "").strip()
        info = self._device_info.get(serial, {})
        if not serial or not info or info.get("type") == "usb_storage":
            return False
        operation = self._active_operations.get(serial)
        if operation and not operation.get("completed", False):
            self.messageChanged.emit(
                "لا يمكن تغيير خيار Sync أثناء وجود عملية على هذا الهاتف."
            )
            return False
        if bool(enabled):
            self._sync_devices.add(serial)
        else:
            self._sync_devices.discard(serial)
        self._emit_device_busy_state()
        return True

    @Slot(str, bool, result=bool)
    def setDeviceProtectedPathEnabled(self, serial, enabled):
        """Set the per-phone protected-path request; dispatch validates game support."""
        serial = str(serial or "").strip()
        info = self._device_info.get(serial, {})
        if not serial or not info or info.get("type") == "usb_storage":
            return False
        operation = self._active_operations.get(serial)
        if operation and not operation.get("completed", False):
            self.messageChanged.emit(
                "لا يمكن تغيير خيار المسار المحمي أثناء وجود عملية على هذا الهاتف."
            )
            return False
        if bool(enabled):
            self._protected_path_devices.add(serial)
        else:
            self._protected_path_devices.discard(serial)
        self._emit_device_busy_state()
        return True

    @Slot(result=int)
    def getSelectedTargetUnits(self):
        return sum(
            int(self._device_info.get(serial, {}).get("units") or 1)
            for serial in self.selected_devices
        )

    @staticmethod
    def _find_case_insensitive_child_directory(parent, name):
        parent = Path(parent)
        try:
            # Return the real child entry so its original casing is preserved
            # on case-insensitive Windows filesystems (for example "saved").
            matches = sorted(
                (
                    child for child in parent.iterdir()
                    if child.is_dir() and child.name.casefold() == str(name).casefold()
                ),
                key=lambda child: child.name.casefold()
            )
        except OSError:
            matches = []
        if matches:
            return matches[0]
        direct = parent / name
        return direct if direct.is_dir() else None

    @Slot(str)
    def copyGame(self, game_name):

        print()
        print("==============================")
        print("ADB COPY REQUEST:", game_name)
        print("==============================")

        # ==========================================
        # EXPLICITLY SELECTED ADB DEVICES
        # ==========================================

        target_devices = list(self.selected_devices)

        if not target_devices and self.selected_device:
            target_devices = [self.selected_device]

        if not target_devices:

            self._reject_operation(
                "يرجى تحديد هاتف واحد على الأقل قبل بدء النسخ."
            )
            return

        if game_name == "PUBG Mobile" and self._pubg_flash_source_serial:
            flash_serial = self._pubg_flash_source_serial
            if len(target_devices) != 1 or target_devices[0] != flash_serial:
                self.messageChanged.emit("مصدر FLASH متصل بهاتف واحد فقط. حدد هاتف FLASH وحده ثم اضغط «نسخ» في بطاقة PUBG.")
                return
            self._begin_pubg_flash_transfer(flash_serial)
            return

        if self._is_fifa_fc27_install({"game": game_name}):
            self._install_fifa_fc27_from_pc_source(game_name, target_devices)
            return

        protected_targets = [
            serial for serial in target_devices
            if serial in self._protected_path_devices
        ]
        if protected_targets:
            self.messageChanged.emit(
                "خيار المسار المحمي مفعّل على "
                + str(len(protected_targets))
                + " هاتف، لكن لا يوجد تعديل APK معتمد لهذه اللعبة حتى الآن. "
                "لم نبدأ النسخ إلى المسار العادي على تلك الهواتف."
            )
            target_devices = [
                serial for serial in target_devices
                if serial not in self._protected_path_devices
            ]
            if not target_devices:
                return

        # ==========================================
        # CHECK SOURCE
        # ==========================================
        selected_source_root = (
            build_usb_source_root()
            if game_name == "PUBG Mobile Flash"
            else self.source_root
        )
        if not selected_source_root.is_dir():

            print(
                "SOURCE NOT FOUND:",
                selected_source_root
            )

            self.messageChanged.emit(
                f"مجلد مصدر اللعبة غير موجود: {selected_source_root}"
            )

            return

        # ==========================================
        # FIND GAME
        # ==========================================

        source = find_game_folder(
            selected_source_root,
            game_name
        )

        if source is None:

            print(
                "GAME NOT FOUND:",
                game_name
            )

            self.messageChanged.emit(
                f"لم يتم العثور على اللعبة: {game_name}"
            )

            return

        selected_version_root = None
        if game_name in VERSIONED_GAME_NAMES:
            selected_version_root = self._resolve_selected_game_version(
                game_name, source
            )
            if selected_version_root is None:
                return
            source = selected_version_root
        selected_game_version = selected_version_root.name if selected_version_root else ""
        if (
            game_name == "Grand Theft Auto"
            and selected_version_root is not None
            and self._gta_iv_source_info(selected_version_root)
        ):
            self.messageChanged.emit(
                "إصدار GTA IV يُثبت عبر مُثبّت التخزين المحمي؛ لا يُنسخ كبيانات Android عادية."
            )
            return

        game = get_game(game_name)

        if not game:

            print(
                "GAME CONFIG NOT FOUND:",
                game_name
            )

            self.messageChanged.emit(
                "إعدادات اللعبة غير موجودة"
            )

            return

        # ==========================================
        # ADB SOURCE / DESTINATION
        # ==========================================

        copy_parts = []
        target_package = ADB_PACKAGE_IDS.get(game_name, "")

        if game_name == "Free Fire":

            source = source / "com.dts.freefireth"

            print("FREE FIRE DATA SOURCE:", source)

            if not source.exists() or not source.is_dir():
                print("FREE FIRE DATA NOT FOUND:", source)
                self.messageChanged.emit(
                    "مجلد Free Fire com.dts.freefireth غير موجود"
                )
                return

            adb_destination = (
                "/sdcard/Android/data/com.dts.freefireth/"
            )

        elif game_name == "eFootball":
            package_id = ADB_PACKAGE_IDS["eFootball"]
            data_folder = self._find_case_insensitive_child_directory(source, "data")
            if data_folder is None or not data_folder.is_dir():
                self.messageChanged.emit(
                    "مجلد data لمصدر eFootball غير موجود داخل الإصدار المحدد: "
                    + str(source / "data")
                )
                return
            target_package = package_id
            source = data_folder
            copy_parts = [{
                "source": str(data_folder),
                "destination": "SAF://eFootball/data",
                "label": "بيانات eFootball (Ziru_27)",
            }]
            adb_destination = copy_parts[0]["destination"]
            print("EFOOTBALL ZIRU_27 PACKAGE:", package_id)
            print("EFOOTBALL SAF SOURCE:", data_folder)
            print("EFOOTBALL SAF DESTINATION: provider data tree")

        elif game_name in VERSIONED_GAME_NAMES:
            package_id = self._package_id_for_version(game_name, source)
            if not package_id:
                self.messageChanged.emit(
                    "لم أستطع استخراج Package ID من إصدار " + source.name
                    + "؛ أوقفنا النسخ حتى لا نكتب إلى مجلد Android غير صحيح."
                )
                return
            if game_name == "Grand Theft Auto" and self._gta_iv_source_info(source):
                self.messageChanged.emit(
                    "إصدار GTA IV يستخدم مُثبّت التخزين المحمي؛ استخدم زر تثبيت من بطاقة Grand Theft Auto."
                )
                return
            target_package = package_id
            default_layout = resolve_android_game_storage_layout(package_id, "official")
            for child_name, label, storage_key in (
                ("data", "بيانات اللعبة", "data_root"),
                ("obb", "ملفات OBB", "obb_root"),
            ):
                child_folder = self._find_case_insensitive_child_directory(
                    source, child_name
                )
                if child_folder is not None:
                    package_child = self._find_case_insensitive_child_directory(
                        child_folder, package_id
                    )
                    if package_child is not None:
                        child_folder = package_child
                    copy_parts.append({
                        "source": str(child_folder),
                        "destination": getattr(default_layout, storage_key) + "/",
                        "storage_key": storage_key,
                        "label": label,
                    })
            if not copy_parts:
                self.messageChanged.emit(
                    "الإصدار المحدد لا يحتوي مجلدي data أو obb قابلين للنسخ: "
                    + str(source)
                )
                return
            adb_destination = copy_parts[0]["destination"]
            print("SELECTED GAME VERSION:", source.name)
            print("VERSION PACKAGE ID:", package_id)
            print("VERSION COPY PARTS:", copy_parts)

        elif game_name == "PUBG Mobile":

            # Select one of the sibling folders under the PUBG game directory.
            # Saved is the full package; Medium and Low are user-prepared variants.
            size_folder = self._pubg_source_size
            selected_source = self._find_case_insensitive_child_directory(
                source, size_folder
            )
            if selected_source is None:
                labels = {"Saved": "كامل", "Medium": "متوسط", "Low": "منخفض"}
                self.messageChanged.emit(
                    "مجلد حجم PUBG المحدد غير موجود: "
                    + str(source / size_folder)
                    + " (الحجم: "
                    + labels.get(size_folder, size_folder)
                    + ")"
                )
                return

            if size_folder in ("Medium", "Low"):
                nested_saved = self._find_case_insensitive_child_directory(
                    selected_source, "Saved"
                )
                if nested_saved is None:
                    self.messageChanged.emit(
                        "مجلد Saved داخل نسخة PUBG المحددة غير موجود: "
                        + str(selected_source / "Saved")
                    )
                    return
                selected_source = nested_saved
                print("PUBG VARIANT CONTAINS SAVED; COPYING ITS CONTENTS:", nested_saved)

            if selected_source.name.casefold() != "saved":
                self.messageChanged.emit(
                    "مصدر PUBG المحدد ليس مجلد Saved؛ أوقفنا النقل لمنع نسخ ملفات خارج Saved."
                )
                return

            source = selected_source
            adb_destination = (
                "/sdcard/Android/data/com.tencent.ig/"
                "files/UE4Game/ShadowTrackerExtra/"
                "ShadowTrackerExtra/Saved/"
            )

            print("PUBG SELECTED SIZE:", size_folder)
            print("PUBG SOURCE:", source)

        elif game_name == "PUBG Mobile Flash":

            if not source.is_dir():
                self.messageChanged.emit(
                    "مجلد مصدر PUBG FLASH غير موجود: " + str(source)
                )
                return

            size_folder = self._pubg_source_size
            selected_source = self._find_case_insensitive_child_directory(
                source, size_folder
            )
            if selected_source is None:
                labels = {"Saved": "كامل", "Medium": "متوسط", "Low": "منخفض"}
                self.messageChanged.emit(
                    "مجلد حجم PUBG FLASH المحدد غير موجود: "
                    + str(source / size_folder)
                    + " (الحجم: "
                    + labels.get(size_folder, size_folder)
                    + ")"
                )
                return

            if size_folder in ("Medium", "Low"):
                nested_saved = self._find_case_insensitive_child_directory(
                    selected_source, "Saved"
                )
                if nested_saved is None:
                    self.messageChanged.emit(
                        "مجلد Saved داخل نسخة PUBG FLASH المحددة غير موجود: "
                        + str(selected_source / "Saved")
                    )
                    return
                selected_source = nested_saved

            if selected_source.name.casefold() != "saved":
                self.messageChanged.emit(
                    "مصدر PUBG FLASH المحدد ليس مجلد Saved؛ أوقفنا النقل لمنع نسخ ملفات خارج Saved."
                )
                return

            source = selected_source
            adb_destination = ADB_GAME_DESTINATIONS[game_name]
            print("PUBG FLASH SELECTED SIZE:", size_folder)
            print("PUBG FLASH SOURCE:", source)
            print("PUBG FLASH DESTINATION:", adb_destination)

        elif game_name == "Call of Duty Mobile":

            # COD data is stored inside the package-named directory.
            source = source / "com.activision.callofduty.shooter"

            adb_destination = (
                "/sdcard/Android/data/com.activision.callofduty.shooter/"
            )

            print("COD PACKAGE SOURCE:", source)

            if not source.exists() or not source.is_dir():

                print(
                    "COD PACKAGE SOURCE NOT FOUND:",
                    source
                )

                self.messageChanged.emit(
                    "مجلد COD package غير موجود"
                )

                return

        else:

            adb_destination = ADB_GAME_DESTINATIONS.get(
                game_name
            )

            if not adb_destination:
                # USB storage can receive ordinary game folders even when a
                # game has no Android package destination.
                print(
                    "ADB DESTINATION NOT CONFIGURED; USB COPY REMAINS AVAILABLE:",
                    game_name
                )

        # ==========================================
        # DEBUG
        # ==========================================

        print("SOURCE:", source)
        print("SOURCE EXISTS:", source.exists())
        print("SOURCE IS DIR:", source.is_dir())
        print("ADB DEVICES:", target_devices)
        print("ADB DESTINATION:", adb_destination)

        # Avoid a duplicate source-tree walk; only the transfer engine enumerates the source for progress.

        self.currentGame = game_name

        self.messageChanged.emit(
            f"جاري تجهيز {game_name} للنسخ..."
        )

        # ==========================================
        # START ADB TRANSFER
        # ==========================================

        # Pass the source root unchanged. ADBEngine either transfers this
        # directory to the exact remote parent (when names match) or passes
        # direct children to the target root, avoiding nested Saved/saved.
        push_source = str(source)

        started = 0
        for serial in target_devices:
            existing = self._active_operations.get(serial)
            if existing and not existing.get("completed", False):
                self.messageChanged.emit(
                    f"الجهاز المحدد لديه عملية نقل قيد التنفيذ: {serial}"
                )
                continue

            device_info = self._device_info.get(serial, {})
            device_name = str(
                device_info.get("display_name")
                or device_info.get("name")
                or device_info.get("model")
                or serial
            )
            target_type = str(device_info.get("type") or "android")
            target_units = 1

            if target_type == "usb_storage":
                # Re-check the volume serial before writing. A removed drive
                # must never be replaced by a different device using the same
                # Windows drive letter.
                live_usb = {
                    str(item.get("serial") or ""): item
                    for item in enumerate_removable_storage_devices()
                }
                live_device = live_usb.get(serial)
                if live_device is None:
                    self.messageChanged.emit(
                        "تم فصل الفلاشة أو تغيرت وحدتها: " + device_name
                    )
                    continue

                target_root = Path(str(live_device.get("root") or ""))
                if not target_root.is_dir():
                    self.messageChanged.emit(
                        "مسار الفلاشة غير متاح: " + str(target_root)
                    )
                    continue

                source_drive = os.path.splitdrive(os.path.abspath(str(source)))[0].casefold()
                target_drive = os.path.splitdrive(os.path.abspath(str(target_root)))[0].casefold()
                if source_drive and source_drive == target_drive:
                    self.messageChanged.emit(
                        "المصدر والفلاشة على نفس وحدة التخزين. اختر مصدرًا من قرص آخر لتجنب النسخ داخل نفسه."
                    )
                    continue

                local_destination = target_root / "CN PlayHub" / game_name
                if selected_game_version:
                    local_destination = local_destination / selected_game_version
                if game_name == "eFootball":
                    local_destination = local_destination / "data"
                operation = {
                    "serial": serial,
                    "model": device_name,
                    "device_name": device_name,
                    "target_type": "usb_storage",
                    "units": 1,
                    "unit_price": 500,
                    "billing_value": 500,
                    "game": game_name,
                    "game_version": selected_game_version,
                    "kind": "copy",
                    "continue_requested": False,
                    "source": push_source,
                    "destination": str(local_destination),
                    "status": "جاري التجهيز",
                    "percent": 0,
                    "operation": "جاري تجهيز الفلاشة للنسخ",
                    "speed": "--",
                    "eta": "--",
                    "error": "",
                    "completed": False,
                    "cancelled": False,
                    "history_recorded": False,
                    "source_label": "HDD" if game_name == "PUBG Mobile Flash" else self._source_label(),
                    "source_root": str(selected_source_root),
                    "game_size": self._pubg_source_size if game_name in ("PUBG Mobile", "PUBG Mobile Flash") else "",
                    "phase": "local_usb_copy",
                }
                self._start_operation(operation)
                started += 1
                continue

            if not adb_destination:
                self.messageChanged.emit(
                    "لا توجد وجهة Android مهيأة لهذه اللعبة؛ يمكن نسخها إلى الفلاشة فقط."
                )
                continue

            device_copy_parts = [dict(part) for part in copy_parts]
            device_destination = str(adb_destination)
            if game_name == "Grand Theft Auto" and device_copy_parts:
                try:
                    installed_layout = self._read_installed_android_game_layout(
                        serial, target_package
                    )
                    for part in device_copy_parts:
                        storage_key = str(part.get("storage_key") or "")
                        if storage_key not in ("data_root", "obb_root"):
                            raise ValueError("مفتاح مسار Android غير معروف.")
                        part["destination"] = getattr(installed_layout, storage_key) + "/"
                    device_destination = device_copy_parts[0]["destination"]
                except Exception as exc:
                    self.messageChanged.emit(
                        "تعذر تحديد مسار تخزين الإصدار الرسمي على الهاتف "
                        + device_name + ": " + str(exc)
                    )
                    continue

            operation = {
                "serial": serial,
                "model": device_name,
                "device_name": device_name,
                "target_type": "android",
                "units": 1,
                "unit_price": 500,
                "billing_value": 500,
                "game": game_name,
                "game_version": selected_game_version,
                "kind": "copy",
                "continue_requested": serial in self._continue_devices,
                "source": str(device_copy_parts[0]["source"]) if device_copy_parts else push_source,
                "destination": str(device_copy_parts[0]["destination"]) if device_copy_parts else device_destination,
                "copy_parts": device_copy_parts,
                "copy_part_index": 0,
                "status": "جاري التجهيز",
                "percent": 0,
                "operation": "جاري بدء العملية",
                "speed": "--",
                "eta": "--",
                "error": "",
                "completed": False,
                "cancelled": False,
                "history_recorded": False,
                "source_label": "HDD" if game_name == "PUBG Mobile Flash" else self._source_label(),
                "source_root": str(selected_source_root),
                "game_size": self._pubg_source_size if game_name in ("PUBG Mobile", "PUBG Mobile Flash") else "",
                "target_package": target_package,
                "transfer_backend": "efootball_saf" if game_name == "eFootball" else "adb",
                "shizuku_fallback_attempted": False,
                "phase": "efootball_saf" if game_name == "eFootball" else "adb_direct"
            }
            self._start_operation(operation)
            started += 1

        if not started:
            self._reject_operation(
                "كل الهواتف المحددة مشغولة بعمليات نقل حالية."
            )

    def _pull_comparison_for_game(self, game_name):
        """Return the original PC copy to compare against during a phone pull."""
        if str(game_name) != "PUBG Mobile":
            return None

        # The original PUBG data stays on D:\\games; pulled files are saved
        # separately under D:\\games\\من الهاتف and never written back here.
        game_root = Path(self.destination_root) / "ببجي (PUBG)"
        size_folder = str(self._pubg_source_size or "Saved")
        selected_source = self._find_case_insensitive_child_directory(
            game_root, size_folder
        )
        if selected_source is None:
            return None

        if size_folder.casefold() in ("medium", "low"):
            nested_saved = self._find_case_insensitive_child_directory(
                selected_source, "Saved"
            )
            if nested_saved is not None:
                selected_source = nested_saved

        return selected_source

    def _pull_destination_for_game(self, game_name):
        if str(game_name) == "eFootball":
            # Ziru_27 exposes this tree through SAF, not a normal ADB path.
            return None
        game_config = get_game(str(game_name))
        if not game_config:
            return None

        source_root = (
            build_usb_source_root()
            if game_name == "PUBG Mobile Flash"
            else self.source_root
        )
        source_folder = find_game_folder(source_root, game_name)

        if game_name in VERSIONED_GAME_NAMES:
            if source_folder is None:
                return None
            selected_version = self._resolve_selected_game_version(
                game_name, source_folder, notify=False
            )
            if selected_version is None:
                return None
            try:
                relative = selected_version.relative_to(source_root) / "data"
            except ValueError:
                return None
        elif game_name == "PUBG Mobile":
            # Mirror the exact source selected by copyGame(): Saved, Medium,
            # or Low. Medium/Low may contain a nested Saved directory; when
            # present, pushGame transfers that nested directory, so pull must
            # target the same relative path rather than always using Saved.
            if source_folder is None:
                source_folder = source_root / str(
                    game_config.get("source") or game_name
                )
            size_folder = str(self._pubg_source_size or "Saved")
            selected_source = self._find_case_insensitive_child_directory(
                source_folder, size_folder
            )
            if selected_source is None:
                return None

            if size_folder.casefold() in ("medium", "low"):
                nested_saved = self._find_case_insensitive_child_directory(
                    selected_source, "Saved"
                )
                if nested_saved is not None:
                    selected_source = nested_saved

            try:
                relative = selected_source.relative_to(source_root)
            except ValueError:
                return None
        elif source_folder is not None:
            try:
                relative = source_folder.relative_to(source_root)
            except ValueError:
                return None
        else:
            relative = Path(str(game_config.get("source") or game_name))

        if relative.is_absolute() or ".." in relative.parts:
            return None

        if game_name == "Free Fire":
            relative = relative / "com.dts.freefireth"
        elif game_name == "Call of Duty Mobile":
            relative = relative / "com.activision.callofduty.shooter"

        return self.destination_root / "من الهاتف" / relative

    @Slot(str, result=str)
    def getPhoneGameDestination(self, game_name):
        game_name = str(game_name or "")
        if game_name == "eFootball":
            return ""
        if game_name == FIFA_FC27_GAME_NAME:
            return FIFA_FC27_FINAL_ROOT + "/"
        if game_name in VERSIONED_GAME_NAMES:
            package_id = self._selected_game_package_id(game_name)
            if not package_id:
                return ""
            try:
                layout = resolve_android_game_storage_layout(
                    package_id,
                    "gta_iv_private" if package_id == GTA_IV_PACKAGE else "official",
                )
                return (layout.final_root if layout.installer_managed else layout.data_root) + "/"
            except ValueError:
                return ""
        return str(ADB_GAME_DESTINATIONS.get(game_name) or "")

    @Slot(str, result=str)
    def getPullLocalDestination(self, game_name):
        destination = self._pull_destination_for_game(str(game_name))
        return str(destination) if destination is not None else ""

    @Slot(str)
    def pullGame(self, game_name):
        """Copy the configured Android game directory back to D:\\games\\من الهاتف."""
        if self._reject_usb_for_android_only_action("نسخ الملفات من الهاتف"):
            return False

        target_devices = list(self.selected_devices)
        if not target_devices and self.selected_device:
            target_devices = [self.selected_device]
        if not target_devices:
            self._reject_operation("حدد هاتفًا واحدًا على الأقل لنسخ ملفاته.")
            return False
        if len(target_devices) != 1:
            self._reject_operation(
                "اختر هاتفًا واحدًا فقط في كل عملية استرجاع؛ "
                "حتى لا تختلط ملفات هاتفين في مجلد اللعبة نفسه."
            )
            return False

        remote_source = self.getPhoneGameDestination(str(game_name))
        destination = self._pull_destination_for_game(str(game_name))
        comparison_destination = self._pull_comparison_for_game(str(game_name))
        if not remote_source or destination is None:
            self._reject_operation(
                "لا توجد وجهة هاتف أو مسار كمبيوتر آمن لهذه اللعبة: " + str(game_name)
            )
            return False
        if str(game_name) == "PUBG Mobile" and (
            comparison_destination is None or not comparison_destination.is_dir()
        ):
            expected_comparison = (
                Path(self.destination_root) / "ببجي (PUBG)"
                / str(self._pubg_source_size or "Saved")
            )
            self._reject_operation(
                "لم يتم العثور على مجلد PUBG الأصلي للمقارنة: "
                + str(expected_comparison)
                + "\nلم يبدأ النقل حتى لا يعيد نسخ ملفات اللعبة الموجودة."
            )
            return False
        started = 0
        for serial in target_devices:
            existing = self._active_operations.get(serial)
            if existing and not existing.get("completed", False):
                self.messageChanged.emit(
                    "الهاتف لديه عملية أخرى قيد التنفيذ: " + str(serial)
                )
                continue

            info = self._device_info.get(serial, {})
            device_name = str(
                info.get("display_name") or info.get("name")
                or info.get("model") or serial
            )
            operation = {
                "serial": serial,
                "model": device_name,
                "device_name": device_name,
                "target_type": "android",
                "units": 1,
                "game": str(game_name),
                "kind": "pull",
                "source": str(remote_source),
                "destination": str(destination),
                "source_label": "الهاتف",
                "source_root": str(remote_source),
                "comparison_destination": (
                    str(comparison_destination) if comparison_destination is not None else ""
                ),
                "status": "جاري مقارنة ملفات الهاتف وتخطي الموجود",
                "percent": 0,
                "operation": "ADB pull إلى الكمبيوتر",
                "speed": "--",
                "eta": "--",
                "error": "",
                "completed": False,
                "cancelled": False,
                "history_recorded": False,
                "phase": "adb_pull",
            }
            self._start_operation(operation)
            started += 1

        if not started:
            self._reject_operation("لم يبدأ النسخ؛ تحقق من انشغال الهواتف المحددة.")
            return False

        self.messageChanged.emit(
            f"بدأ نسخ {game_name} من الهاتف إلى {destination}"
        )
        return True

    @Slot(str)
    def startGameTransfer(self, game_name):
        self.copyGame(game_name)

    @Slot(str)
    @Slot(str, str)
    def launchGame(self, game_name, source_path=None):
        print()
        print("==============================")
        print("ADB LAUNCH REQUEST:", game_name)
        print("==============================")

        if self._reject_usb_for_android_only_action("launchGame"):
            return

        target_devices = list(self.selected_devices)
        if not target_devices and self.selected_device:
            target_devices = [self.selected_device]

        if not target_devices:
            self._reject_operation(
                "يرجى تحديد هاتف واحد على الأقل قبل تشغيل اللعبة."
            )
            return

        # Launching supports one explicitly selected target. For multi-select,
        # use the first selected serial consistently with selected_device.
        self.selected_device = target_devices[0]
        device = self.selected_device
        package_id = (
            self._selected_game_package_id(game_name, source_path)
            if source_path else self._selected_game_package_id(game_name)
        )

        if not package_id:
            self.messageChanged.emit(
                f"لا يوجد Package ID للعبة {game_name}"
            )
            return

        def output_text(result):
            return "\n".join(
                str(getattr(result, key, "") or "").strip()
                for key in ("stdout", "stderr")
                if str(getattr(result, key, "") or "").strip()
            ).strip()

        try:
            print("DEVICE:", device)
            print("PACKAGE:", package_id)

            # Verify the exact installed package before resolving its launcher.
            package_result = self.adb_engine._run(
                ["-s", device, "shell", "pm", "path", package_id],
                timeout=20,
            )
            package_output = output_text(package_result)
            package_paths = [
                line.strip()
                for line in package_output.splitlines()
                if line.strip().startswith("package:")
            ]
            if package_result.returncode != 0 or not package_paths:
                detail = package_output or "لم يُرجع Android مسار APK للحزمة."
                message = (
                    f"{game_name} غير مثبتة على الهاتف المحدد أو غير متاحة لهذا المستخدم. "
                    f"Package ID: {package_id}. التفاصيل: {detail}"
                )
                print("ADB LAUNCH PACKAGE CHECK FAILED:", message)
                self.messageChanged.emit(message)
                return

            # Resolve the current launcher activity from the installed APK.
            resolve_result = self.adb_engine._run(
                [
                    "-s", device, "shell", "cmd", "package",
                    "resolve-activity", "--brief",
                    "-a", "android.intent.action.MAIN",
                    "-c", "android.intent.category.LAUNCHER",
                    "-p", package_id,
                ],
                timeout=20,
            )
            resolve_output = output_text(resolve_result)
            component = ""
            for line in resolve_output.splitlines():
                candidate = line.strip()
                if (
                    "/" in candidate
                    and candidate.startswith(package_id + "/")
                    and not candidate.startswith("Warning:")
                ):
                    component = candidate
                    break

            if resolve_result.returncode != 0 or not component:
                detail = resolve_output or "لم يجد Android نشاط تشغيل رئيسيًا للحزمة."
                message = (
                    f"اللعبة مثبتة، لكن Android لم يجد شاشة تشغيل لها. "
                    f"Package ID: {package_id}. التفاصيل: {detail}"
                )
                print("ADB LAUNCH ACTIVITY RESOLUTION FAILED:", message)
                self.messageChanged.emit(message)
                return

            print("ADB LAUNCHER ACTIVITY:", component)
            launch_result = self.adb_engine._run(
                [
                    "-s", device, "shell", "am", "start", "-W",
                    "-a", "android.intent.action.MAIN",
                    "-c", "android.intent.category.LAUNCHER",
                    "-n", component,
                ],
                timeout=45,
            )
            launch_output = output_text(launch_result)
            status_ok = bool(
                re.search(r"(?im)^\s*Status:\s*ok\s*$", launch_output)
            )
            has_error = bool(
                re.search(
                    r"(?im)^\s*(?:Error:|Error type \d+|Exception|"
                    r"Activity class .* does not exist|Permission Denial)",
                    launch_output,
                )
            )
            if launch_result.returncode == 0 and status_ok and not has_error:
                print("ADB LAUNCH RESULT: PASS")
                self.messageChanged.emit(f"تم فتح {game_name}")
                return

            detail = launch_output or (
                f"am start returned exit code {launch_result.returncode} "
                "without Android confirming Status: ok."
            )
            message = (
                f"تعذر تشغيل {game_name} رغم وجود الحزمة. "
                f"النشاط: {component}. التفاصيل: {detail}"
            )
            print("ADB LAUNCH FAILED:", message)
            self.messageChanged.emit(message)

        except Exception as exc:
            print("ADB LAUNCH ERROR:", device, package_id, exc)
            self.messageChanged.emit(
                f"خطأ أثناء تشغيل {game_name} على الهاتف {device}: {exc}"
            )

    @Slot(str)
    @Slot(str, str)
    def closeGame(self, game_name, source_path=None):
        if self._reject_usb_for_android_only_action("closeGame"):
            return

        target_devices = list(self.selected_devices)
        if not target_devices and self.selected_device:
            target_devices = [self.selected_device]
        if not target_devices:
            self._reject_operation(
                "يرجى تحديد هاتف واحد على الأقل لإغلاق اللعبة."
            )
            return

        package_id = (
            self._selected_game_package_id(game_name, source_path)
            if source_path else self._selected_game_package_id(game_name)
        )
        if not package_id:
            self.messageChanged.emit(
                f"لا يوجد Package ID للعبة {game_name}"
            )
            return

        for serial in target_devices:
            threading.Thread(
                target=self._close_game_worker,
                args=(serial, game_name, package_id),
                name=f"KafiaNet-CloseGame-{serial}",
                daemon=True
            ).start()

    def _close_game_worker(self, serial, game_name, package_id):
        try:
            success, detail = self.adb_engine.force_stop_app(serial, package_id)
            if success:
                self.messageChanged.emit(
                    f"تم إغلاق {game_name} بصمت على الهاتف {serial}."
                )
            else:
                self.messageChanged.emit(
                    f"لم يتم إغلاق {game_name} على الهاتف {serial}: {detail}"
                )
        except Exception as e:
            self.messageChanged.emit(
                f"تعذر إغلاق {game_name} بصمت على الهاتف {serial}: {e}"
            )


    @Slot(str)
    @Slot(str, str)
    def uninstallGame(self, game_name, source_path=None):
        if self._reject_usb_for_android_only_action("uninstallGame"):
            return

        target_devices = list(self.selected_devices)
        if not target_devices and self.selected_device:
            target_devices = [self.selected_device]
        if not target_devices:
            self._reject_operation(
                "يرجى تحديد هاتف واحد على الأقل لإزالة تثبيت اللعبة."
            )
            return

        package_id = (
            self._selected_game_package_id(game_name, source_path)
            if source_path else self._selected_game_package_id(game_name)
        )
        if not package_id:
            self.messageChanged.emit(
                f"لا يوجد Package ID للعبة {game_name}"
            )
            return

        started = 0
        for serial in target_devices:
            existing = self._active_operations.get(serial)
            if existing and not existing.get("completed", False):
                self.messageChanged.emit(
                    f"الهاتف لديه عملية أخرى قيد التنفيذ: {serial}"
                )
                continue

            device = self._device_info.get(serial, {})
            self._start_operation({
                "serial": serial,
                "model": device.get("display_name")
                         or device.get("name")
                         or device.get("model")
                         or serial,
                "game": game_name,
                "kind": "uninstall",
                "package_id": package_id,
                "status": "جاري إزالة التثبيت",
                "percent": -1,
                "operation": "إزالة التطبيق من الهاتف",
                "speed": "--",
                "eta": "--",
                "error": "",
                "completed": False,
                "cancelled": False,
                "history_recorded": False,
                "source_label": self._source_label(),
                "source_root": str(self.source_root),
            })
            started += 1

        if not started:
            self._reject_operation(
                "كل الهواتف المحددة مشغولة بعمليات أخرى."
            )

    @Slot()
    def installAllGames(self):
        """Install every APK/APKS package found under the selected install source."""
        if self._reject_usb_for_android_only_action("تثبيت الألعاب"):
            return False

        target_devices = [
            serial for serial in self.selected_devices
            if self._device_info.get(serial, {}).get("type") != "usb_storage"
        ]
        if not target_devices and self.selected_device:
            target_devices = [self.selected_device]
        if not target_devices:
            self._reject_operation("حدد هاتفًا واحدًا على الأقل من قائمة الأجهزة أولاً.")
            return False

        source_root = Path(self.install_source_path)
        if not source_root.is_dir():
            self._reject_operation("مجلد التثبيت غير موجود: " + str(source_root))
            return False

        entries = self._collect_install_batch()
        if not entries:
            self._reject_operation(
                "لم أعثر على أي ملفات APK أو APKS داخل: " + str(source_root)
            )
            return False

        started = 0
        for serial in target_devices:
            existing = self._active_operations.get(serial)
            if existing and not existing.get("completed", False):
                self.messageChanged.emit(
                    "الهاتف لديه عملية أخرى قيد التنفيذ: " + str(serial)
                )
                continue

            info = self._device_info.get(serial, {})
            device_name = str(
                info.get("display_name") or info.get("name")
                or info.get("model") or serial
            )
            operation = {
                "serial": serial,
                "model": device_name,
                "device_name": device_name,
                "target_type": "android",
                "units": 1,
                "game": "تثبيت الكل",
                "kind": "install",
                "install_type": "batch",
                "batch_entries": entries,
                "apk_count": len(entries),
                "status": "جاري التجهيز",
                "percent": 0,
                "operation": "تثبيت ملفات APK/APKS فقط",
                "speed": "--",
                "eta": "--",
                "error": "",
                "completed": False,
                "cancelled": False,
                "history_recorded": False,
                "source_label": "الكمبيوتر",
                "source": str(source_root),
                "source_root": str(source_root),
                "destination": "Android Package Manager",
            }
            self._start_operation(operation)
            started += 1

        if not started:
            self._reject_operation("كل الهواتف المحددة مشغولة بعمليات حالية.")
            return False

        self.messageChanged.emit(
            f"بدأ تثبيت {len(entries)} حزمة على {started} هاتف/هواتف. "
            "لن يتم نقل ملفات اللعبة."
        )
        return True

    def _install_games_by_amount(self, amount_text, selected_only=False):
        """Install a random game sample on all selected phones or only the primary selected phone."""
        amount = self._normalize_install_amount(amount_text)
        if amount is None or amount < 100:
            self._reject_operation("أدخل مبلغًا صحيحًا لا يقل عن 100.")
            return False
        # The currency amount is mapped through the tariff; it is never used as a game quantity.
        requested_games = self._game_count_for_amount(amount)

        if selected_only:
            selected_phone = str(self.selected_device or "").strip()
            selected_info = self._device_info.get(selected_phone, {})
            if not selected_phone or selected_info.get("type") == "usb_storage":
                self._reject_operation(
                    "حدد هاتف Android واحدًا ليتم التثبيت عليه فقط."
                )
                return False
            target_devices = [selected_phone]
        else:
            if self._reject_usb_for_android_only_action("تثبيت الألعاب حسب المبلغ"):
                return False
            target_devices = [
                serial for serial in self.selected_devices
                if self._device_info.get(serial, {}).get("type") != "usb_storage"
            ]
            if not target_devices and self.selected_device:
                if self._device_info.get(self.selected_device, {}).get("type") != "usb_storage":
                    target_devices = [self.selected_device]
            if not target_devices:
                self._reject_operation("حدد هاتفًا واحدًا على الأقل من قائمة الأجهزة أولاً.")
                return False

        source_root = Path(self.install_source_path)
        if not source_root.is_dir():
            self._reject_operation("مجلد التثبيت غير موجود: " + str(source_root))
            return False

        entries = self._collect_install_batch()
        grouped_entries = {}
        for index, entry in enumerate(entries):
            game_key = str(entry.get("gameKey") or ("package:" + str(index)))
            grouped_entries.setdefault(game_key, []).append(entry)

        if not grouped_entries:
            self._reject_operation(
                "لم أعثر على أي مجلد ألعاب يحتوي ملفات APK أو APKS داخل: "
                + str(source_root)
            )
            return False

        all_game_keys = list(grouped_entries)
        selected_game_keys = secrets.SystemRandom().sample(
            all_game_keys,
            min(requested_games, len(all_game_keys))
        )
        selected_entries = []
        selected_games = []
        for game_key in selected_game_keys:
            game_entries = grouped_entries[game_key]
            selected_entries.extend(game_entries)
            selected_games.append(
                str(game_entries[0].get("gameName") or game_entries[0].get("name") or game_key)
            )

        started = 0
        for serial in target_devices:
            existing = self._active_operations.get(serial)
            if existing and not existing.get("completed", False):
                self.messageChanged.emit(
                    "الهاتف لديه عملية أخرى قيد التنفيذ: " + str(serial)
                )
                continue

            info = self._device_info.get(serial, {})
            device_name = str(
                info.get("display_name") or info.get("name")
                or info.get("model") or serial
            )
            operation = {
                "serial": serial,
                "model": device_name,
                "device_name": device_name,
                "target_type": "android",
                "units": 1,
                "game": f"تثبيت حسب المبلغ {amount}",
                "install_target_scope": "selected_device" if selected_only else "selected_devices",
                "kind": "install",
                "install_type": "batch",
                "batch_entries": selected_entries,
                "apk_count": len(selected_entries),
                "game_count": len(selected_game_keys),
                "requested_game_count": requested_games,
                "available_game_count": len(all_game_keys),
                "selected_games": selected_games,
                "install_amount": amount,
                "status": "جاري التجهيز",
                "percent": 0,
                "operation": f"تثبيت {len(selected_game_keys)} لعبة عشوائية",
                "speed": "--",
                "eta": "--",
                "error": "",
                "completed": False,
                "cancelled": False,
                "history_recorded": False,
                "source_label": "الكمبيوتر",
                "source": str(source_root),
                "source_root": str(source_root),
                "destination": "Android Package Manager",
            }
            self._start_operation(operation)
            started += 1

        if not started:
            self._reject_operation("كل الهواتف المحددة مشغولة بعمليات حالية.")
            return False

        target_message = (
            "على الهاتف المحدد فقط."
            if selected_only
            else f"على {started} هاتف/هواتف محددة."
        )
        message = (
            f"السعر {amount} يقابل {requested_games} لعبة وفق جدول التسعير؛ "
            f"المتاح {len(all_game_keys)} لعبة، وتم اختيار {len(selected_game_keys)} لعبة للتثبيت "
            + target_message
        )
        if len(selected_game_keys) < requested_games:
            message += (
                f" العدد المطلوب {requested_games} لكن المتاح "
                f"{len(selected_game_keys)} فقط."
            )
        self.messageChanged.emit(message)
        return True

    @Slot(str, result=bool)
    def installGamesByAmount(self, amount_text):
        """Install a random sample on all selected Android phones."""
        return self._install_games_by_amount(amount_text, selected_only=False)

    @Slot(str, result=bool)
    def installGamesByAmountOnSelectedPhone(self, amount_text):
        """Install a random sample on the one primary selected Android phone."""
        return self._install_games_by_amount(amount_text, selected_only=True)

    def _install_gta_iv_from_pc_source(
        self, game_name, target_devices, source_root=None, version_label="GTA IV"
    ):
        """Queue a private-storage install from the GTA IV edition selected in the GTA card."""
        configured_source = str(source_root or "").strip()
        if not configured_source:
            config = get_game("GTA IV") or {}
            configured_source = str(config.get("source") or "").strip()
        self.currentGame = game_name
        started = 0
        for serial in target_devices:
            existing = self._active_operations.get(serial)
            if existing and not existing.get("completed", False):
                self.messageChanged.emit("الهاتف لديه عملية أخرى قيد التنفيذ: " + str(serial))
                continue
            info = self._device_info.get(serial, {})
            self._start_operation({
                "serial": serial,
                "model": info.get("display_name") or info.get("name") or info.get("model") or serial,
                "game": "GTA IV",
                "game_version": str(version_label or "GTA IV") + " / Liberty Recompiled " + GTA_IV_VERSION_NAME,
                "kind": "install",
                "install_type": "gta_iv_private",
                "gta_iv_source_root": configured_source,
                "sync_enabled": serial in self._sync_devices,
                "status": "جاري فحص التوافق قبل إرسال ملفات GTA IV",
                "percent": 0,
                "operation": "فحص الهاتف ثم تثبيت اللعبة في التخزين المحمي",
                "speed": "--",
                "eta": "--",
                "error": "",
                "completed": False,
                "cancelled": False,
                "history_recorded": False,
                "source_label": self._source_label(),
                "source_root": configured_source,
            })
            started += 1
        if started:
            self.messageChanged.emit(
                f"بدأ فحص GTA IV وتجهيز تثبيتها تلقائيًا على {started} هاتف. "
                "لن تُحذف مصادر الكمبيوتر، ولن تُستبدل نسخة Liberty Recompiled الأصلية."
            )
        return started > 0

    def _install_red_dead_from_device_packages(self, game_name, target_devices):
        """Red Dead-only fallback: acquire the installed APK set on the PC."""
        self.currentGame = game_name
        started = 0
        for serial in target_devices:
            existing = self._active_operations.get(serial)
            if existing and not existing.get("completed", False):
                self.messageChanged.emit(
                    f"الهاتف المحدد لديه عملية نقل قيد التنفيذ: {serial}"
                )
                continue
            device_info = self._device_info.get(serial, {})
            self._start_operation({
                "serial": serial,
                "model": device_info.get("display_name")
                    or device_info.get("name")
                    or device_info.get("model")
                    or serial,
                "game": game_name,
                "game_version": "",
                "kind": "install",
                "apk": "@installed",
                "install_type": "apk",
                "sync_enabled": serial in self._sync_devices,
                "status": "جاري قراءة ملفات Red Dead المثبتة",
                "percent": -1,
                "operation": "سحب base.apk والتقسيمات إلى الكمبيوتر",
                "speed": "--",
                "eta": "--",
                "error": "",
                "completed": False,
                "cancelled": False,
                "history_recorded": False,
                "source_label": self._source_label(),
                "source_root": str(self.source_root),
            })
            started += 1

        if started:
            self.messageChanged.emit(
                f"جاري تجهيز ملفات Red Dead المثبتة على الكمبيوتر من {started} هاتف..."
            )
        return started > 0

    @Slot(str)
    @Slot(str, str)
    def installGame(self, game_name, source_path=None):

        print()
        print("==============================")
        print("ADB INSTALL REQUEST:", game_name)
        print("==============================")

        if self._reject_usb_for_android_only_action("installGame"):
            return

        target_devices = list(self.selected_devices)
        if not target_devices:
            self._reject_operation(
                "يرجى تحديد هاتف واحد على الأقل قبل بدء التثبيت."
            )
            return

        selected_dashboard_source = None
        if source_path:
            try:
                selected_dashboard_source = resolve_dashboard_game_child(
                    self.source_root, source_path
                )
            except (OSError, RuntimeError, ValueError, TypeError) as exc:
                self.messageChanged.emit(
                    "مجلد اللعبة المحدد غير صالح: " + str(exc)
                )
                return

        if selected_dashboard_source is None and self._is_gta_iv_install({"game": game_name}):
            self._install_gta_iv_from_pc_source(game_name, target_devices)
            return
        if selected_dashboard_source is not None and self._is_gta_iv_install({"game": game_name}):
            self._install_gta_iv_from_pc_source(
                game_name, target_devices,
                source_root=selected_dashboard_source,
                version_label=selected_dashboard_source.name,
            )
            return

        if selected_dashboard_source is None and self._is_fifa_fc27_install({"game": game_name}):
            self._install_fifa_fc27_from_pc_source(game_name, target_devices)
            return
        if selected_dashboard_source is not None and self._is_fifa_fc27_install({"game": game_name}):
            self._install_fifa_fc27_from_pc_source(
                game_name, target_devices, source_root=selected_dashboard_source
            )
            return

        protected_targets = [
            serial for serial in target_devices
            if serial in self._protected_path_devices
        ]
        if protected_targets:
            self.messageChanged.emit(
                "خيار المسار المحمي مفعّل على "
                + str(len(protected_targets))
                + " هاتف، ولا يوجد محرك تعديل معتمد للتطبيق المحدد بعد. "
                "أوقفنا التثبيت على تلك الهواتف دون تعديل APK."
            )
            target_devices = [
                serial for serial in target_devices
                if serial not in self._protected_path_devices
            ]
            if not target_devices:
                return

        selected_source_root = (
            selected_dashboard_source
            if selected_dashboard_source is not None
            else (
                build_usb_source_root()
                if game_name == "PUBG Mobile Flash"
                else self.source_root
            )
        )
        if not selected_source_root.exists():

            print(
                "SOURCE NOT FOUND:",
                selected_source_root
            )

            if self._is_red_dead_install({"game": game_name}):
                self._install_red_dead_from_device_packages(game_name, target_devices)
                return

            self.messageChanged.emit(
                f"المصدر غير موجود: {selected_source_root}"
            )

            return

        source = (
            selected_dashboard_source
            if selected_dashboard_source is not None
            else find_game_folder(selected_source_root, game_name)
        )

        if source is None:

            print(
                "GAME FOLDER NOT FOUND:",
                game_name
            )

            if self._is_red_dead_install({"game": game_name}):
                self._install_red_dead_from_device_packages(game_name, target_devices)
                return

            self.messageChanged.emit(
                f"لم يتم العثور على مجلد اللعبة: {game_name}"
            )

            return

        selected_version_root = None
        if selected_dashboard_source is None and game_name in VERSIONED_GAME_NAMES:
            selected_version_root = self._resolve_selected_game_version(
                game_name, source
            )
            if selected_version_root is None:
                return
            source = selected_version_root
        selected_game_version = (
            selected_dashboard_source.name
            if selected_dashboard_source is not None
            else (selected_version_root.name if selected_version_root else "")
        )

        if game_name == "Grand Theft Auto" and self._gta_iv_source_info(source):
            self._install_gta_iv_from_pc_source(
                "GTA IV",
                target_devices,
                source_root=source,
                version_label=selected_game_version,
            )
            return

        # ==========================================
        # FIND APK INSIDE GAME FOLDER ONLY
        # ==========================================

        # Never search source.parent.
        # This prevents installing unrelated APK files
        # found outside the selected game's own folder.

        apk_files = [
            p
            for p in source.rglob("*")
            if p.is_file() and p.suffix.lower() in [".apk", ".apks", ".apk+", ".xapk"]
        ]

        if not apk_files:

            print(
                "GAME APK NOT FOUND:",
                game_name
            )

            if self._is_red_dead_install({"game": game_name}):
                self._install_red_dead_from_device_packages(game_name, target_devices)
                return

            self.messageChanged.emit(
                f"لم يتم العثور على APK الخاص بـ {game_name}"
            )

            return

        if len(apk_files) > 1:

            print(
                "MULTIPLE GAME APK FILES:",
                game_name
            )

            for candidate in apk_files:
                print(
                    "APK CANDIDATE:",
                    candidate
                )

        # Prefer a real APK. If only an APKS bundle exists,
        # let ADBEngine install all split APKs together.

        xapk_bundles = [
            p for p in apk_files
            if p.suffix.lower() == ".xapk"
        ]

        normal_apks = [
            p for p in apk_files
            if p.suffix.lower() == ".apk"
        ]

        apks_bundles = [
            p for p in apk_files
            if p.suffix.lower() == ".apks"
        ]

        if xapk_bundles:
            apk = xapk_bundles[0]
            install_type = "xapk"
        elif normal_apks:
            apk = normal_apks[0]
            install_type = "apk"
        elif apks_bundles:
            apk = apks_bundles[0]
            install_type = "apks"
        else:
            self.messageChanged.emit(
                f"لم يتم العثور على APK صالح لـ {game_name}"
            )
            return

        print(
            "GAME APK SELECTED:",
            apk
        )

        print("DEVICES:", target_devices)
        print("APK:", apk)
        print("INSTALL TYPE:", install_type)

        self.currentGame = game_name

        self.messageChanged.emit(
            f"جاري تثبيت {game_name} على {len(target_devices)} جهاز..."
        )

        started = 0
        for serial in target_devices:
            existing = self._active_operations.get(serial)
            if existing and not existing.get("completed", False):
                self.messageChanged.emit(
                    f"الهاتف المحدد لديه عملية نقل قيد التنفيذ: {serial}"
                )
                continue

            self._start_operation(
                {
                    "serial": serial,
                    "model": self._device_info.get(
                        serial,
                        {}
                    ).get("display_name")
                    or self._device_info.get(serial, {}).get("name")
                    or self._device_info.get(serial, {}).get("model")
                    or serial,
                    "game": game_name,
                    "game_version": selected_game_version,
                    "kind": "install",
                    "apk": str(apk),
                    "install_type": install_type,
                    "sync_enabled": serial in self._sync_devices,
                    "status": "جاري التجهيز",
                    "percent": -1,
                    "operation": "جاري بدء العملية",
                    "speed": "--",
                    "eta": "--",
                    "error": "",
                    "completed": False,
                    "cancelled": False,
                    "history_recorded": False,
                    "source_label": "HDD" if game_name == "PUBG Mobile Flash" else self._source_label(),
                    "source_root": str(selected_source_root)
                }
            )
            started += 1

        if not started:
            self._reject_operation(
                "كل الهواتف المحددة مشغولة بعمليات تثبيت حالية."
            )

    @Slot()
    def pauseTransfer(self):
        paused_any = False

        for serial, operation in list(self._active_operations.items()):
            if operation.get("completed", False):
                continue

            engine = operation.get("engine")
            if engine is None:
                continue

            try:
                paused_any = bool(engine.pause()) or paused_any
            except Exception as e:
                print("PAUSE ERROR:", serial, e)

        if paused_any != self._transfer_paused:
            self._transfer_paused = paused_any
            self.transferPausedChanged.emit(paused_any)

        if not paused_any:
            self.messageChanged.emit(
                "لا توجد عملية نقل نشطة يمكن إيقافها مؤقتًا الآن."
            )

    @Slot()
    def resumeTransfer(self):
        resumed_any = False

        for serial, operation in list(self._active_operations.items()):
            if operation.get("completed", False):
                continue

            engine = operation.get("engine")
            if engine is None:
                continue

            try:
                resumed_any = bool(engine.resume()) or resumed_any
            except Exception as e:
                print("RESUME ERROR:", serial, e)

        if resumed_any and self._transfer_paused:
            self._transfer_paused = False
            self.transferPausedChanged.emit(False)

        if not resumed_any:
            self.messageChanged.emit(
                "لا توجد عملية نقل متوقفة مؤقتًا لاستئنافها."
            )

    @Slot()
    def cancelTransfer(self):
        if not self._operation_busy:
            return

        self.messageChanged.emit(
            "جاري إلغاء العمليات المحددة..."
        )
        for serial in list(self._active_operations):
            self.cancelDevice(serial)

    @Slot(str)
    def cancelDevice(self, serial):
        wifi_operation = self._wifi_receiver_operations.get(str(serial))
        if wifi_operation is not None and not wifi_operation.get("completed"):
            wifi_operation["cancelled"] = True
            wifi_operation["status"] = "ملغي"
            wifi_operation["operation"] = "جاري إلغاء الإرسال عبر Wi-Fi"
            cancel_event = wifi_operation.get("cancel_event")
            if cancel_event is not None:
                cancel_event.set()
            self._emit_operation_state()
            return
        operation = self._active_operations.get(serial)
        if operation is None or operation.get("completed"):
            return

        operation["cancelled"] = True
        operation["status"] = "ملغي"
        operation["operation"] = "جاري إلغاء العملية"
        self._update_operation(serial)
        engine = operation.get("engine")
        if engine is not None:
            engine.cancel()


def main():
    diagnostic_log_path = _configure_diagnostics()
    print("DIAGNOSTIC LOG PATH:", diagnostic_log_path)
    print("STARTING CN PLAYHUB")

    app = QApplication(sys.argv)
    app.setApplicationName("CN PlayHub")
    app.setApplicationDisplayName("CN PlayHub")
    app.setOrganizationName("CN PlayHub")
    engine = QQmlApplicationEngine()

    try:
        import ui_resources_rc
        app_icon = QIcon(":/assets/app_icon.png")
        if not app_icon.isNull():
            app.setWindowIcon(app_icon)
        qml_entry = QUrl("qrc:/qml/main.qml")
        print("LOADING EMBEDDED QML:", qml_entry.toString())
    except ImportError:
        app_icon_path = BASE_DIR / "assets" / "app_icon.png"
        if app_icon_path.is_file():
            app.setWindowIcon(QIcon(str(app_icon_path)))
        qml_entry = QUrl.fromLocalFile(str(BASE_DIR / "qml" / "main.qml"))
        print("LOADING SOURCE QML:", qml_entry.toString())

    def report_qml_warnings(warnings):
        for warning in warnings or []:
            try:
                detail = warning.toString()
            except Exception:
                detail = str(warning)
            print("QML LOAD WARNING:", detail, file=sys.stderr)

    engine.warnings.connect(report_qml_warnings)
    controller = AppController()
    app.aboutToQuit.connect(controller.releaseFullscreenProtection)
    app.aboutToQuit.connect(controller.cancelWirelessPairing)
    engine.rootContext().setContextProperty("appController", controller)
    engine.rootContext().setContextProperty("baseDirectory", str(BASE_DIR))
    engine.load(qml_entry)

    root_count = len(engine.rootObjects())
    print("ROOT OBJECTS:", root_count)
    if not root_count:
        print("QML FAILED TO LOAD")
        return 2

    # Explorer and an elevated Qt OLE IDropTarget run at different integrity
    # levels, so Windows blocks their drag/drop negotiation. In elevated mode
    # only, replace that OLE path with a narrowly filtered WM_DROPFILES target
    # on the main HWND. Normal launches continue using the standard QML DropArea.
    elevated_drop_filter = None
    elevated_drop_monitor = None
    if controller.isRunningElevated:
        # QML's visible=true only posts the window-show request. At this point
        # the Windows platform may not have created the real HWND yet. Trying
        # ChangeWindowMessageFilterEx synchronously here can therefore fail
        # with ERROR_INVALID_WINDOW_HANDLE (1400), disabling elevated drops.
        # Defer setup until the Qt event loop has created the native window,
        # and keep checking for a recreated HWND while the app is running.
        last_drop_setup_error = {"value": ""}

        def ensure_elevated_drop_filter():
            nonlocal elevated_drop_filter
            if not controller.isRunningElevated:
                return

            main_window_handle = controller._find_main_window_handle()
            if not main_window_handle:
                controller._set_elevated_drop_available(False)
                return

            if (
                elevated_drop_filter is not None
                and elevated_drop_filter.installed
                and elevated_drop_filter.hwnd == main_window_handle
            ):
                return

            if elevated_drop_filter is not None:
                app.removeNativeEventFilter(elevated_drop_filter)
                elevated_drop_filter.uninstall()
                elevated_drop_filter = None

            candidate = WindowsElevatedDropFilter(
                main_window_handle,
                lambda: controller._break_drop_target_rect,
                lambda paths: controller.breakMediaDropReceived.emit(paths),
            )
            if candidate.install():
                app.installNativeEventFilter(candidate)
                elevated_drop_filter = candidate
                controller._set_elevated_drop_available(True)
                last_drop_setup_error["value"] = ""
                print(
                    "ELEVATED EXPLORER DROP: INSTALLED AFTER HWND VALIDATION:",
                    f"0x{main_window_handle:X}",
                )
                return

            controller._set_elevated_drop_available(False)
            if candidate.last_error != last_drop_setup_error["value"]:
                print(
                    "ELEVATED EXPLORER DROP: WAITING FOR A VALID HWND:",
                    candidate.last_error,
                )
                last_drop_setup_error["value"] = candidate.last_error

        # The first attempt runs after QApplication enters its event loop.
        QTimer.singleShot(0, ensure_elevated_drop_filter)
        elevated_drop_monitor = QTimer(app)
        elevated_drop_monitor.setInterval(750)
        elevated_drop_monitor.timeout.connect(ensure_elevated_drop_filter)
        elevated_drop_monitor.start()

        def release_elevated_drop_filter():
            elevated_drop_monitor.stop()
            if elevated_drop_filter is not None:
                app.removeNativeEventFilter(elevated_drop_filter)
                elevated_drop_filter.uninstall()

        app.aboutToQuit.connect(release_elevated_drop_filter)

    ui_interaction_logger = _UiInteractionLogger(app)
    interaction_windows = 0
    for root_object in engine.rootObjects():
        try:
            root_object.installEventFilter(ui_interaction_logger)
            interaction_windows += 1
        except (AttributeError, RuntimeError) as exc:
            print("UI INTERACTION LOGGER INSTALL WARNING:", exc)
    print("UI INTERACTION LOGGER INSTALLED:", interaction_windows)

    print("QML LOADED SUCCESSFULLY")
    if "--protected-build-smoke-test" in sys.argv:
        root = engine.rootObjects()[0]
        required_objects = (
            "mainSidebar",
            "dashboardPage",
            "transferPanel",
            "fullscreenLockButton",
            "windowUnlockDialog",
            "transferCompletedCountToggle",
            "wirelessPairingButton",
            "wirelessPairingDialog",
            "iphoneTransferDialog",
            "iphoneTransferOpenButton",
            "adbAutoDiscoveryTimer",
        )
        found_objects = {
            name: root.findChild(QObject, name)
            for name in required_objects
        }
        missing_objects = [
            name for name, obj in found_objects.items() if obj is None
        ]
        if missing_objects:
            print(
                "UI_SMOKE_TEST_FAILED: missing QML objects: "
                + ", ".join(missing_objects),
                file=sys.stderr,
            )
            return 3

        expected_game_count = len(controller.getDashboardGames())
        if int(root.property("totalGames") or 0) != expected_game_count:
            print(
                "UI_SMOKE_TEST_FAILED: sidebar game count does not match "
                "the discovered game folders.",
                file=sys.stderr,
            )
            return 7

        root.setProperty("sidebarCollapsed", True)
        if int(root.property("sidebarWidth") or 0) != 78:
            print(
                "UI_SMOKE_TEST_FAILED: collapsed sidebar width is incorrect.",
                file=sys.stderr,
            )
            return 8
        root.setProperty("sidebarCollapsed", False)
        if int(root.property("sidebarWidth") or 0) != 240:
            print(
                "UI_SMOKE_TEST_FAILED: expanded sidebar width is incorrect.",
                file=sys.stderr,
            )
            return 9
        print("SIDEBAR_COLLAPSE_UI_SMOKE_TEST: PASS")
        print("DASHBOARD_GAME_COUNT_SMOKE_TEST: PASS")

        # Simulate the controller's real transfer-list signal. The panel is
        # hidden while idle, so this verifies the signal that reveals it during
        # a genuine copy/install operation.
        controller.transferBatchChanged.emit([
            {
                "serial": "CI-SMOKE-DEVICE",
                "model": "CI Smoke Device",
                "game": "PUBG Mobile",
                "kind": "copy",
                "status": "جاري النسخ",
                "percent": 25,
                "operation": "اختبار ظهور لوحة النقل",
                "speed": "1 MB/s",
                "eta": "00:01",
                "error": "",
                "cancelled": False,
                "raw_error": "",
            }
        ])
        for _ in range(3):
            app.processEvents()

        panel = found_objects["transferPanel"]
        if not bool(panel.property("visible")):
            print(
                "UI_SMOKE_TEST_FAILED: transfer panel did not become visible "
                "after the transfer-list signal.",
                file=sys.stderr,
            )
            return 4

        root.setProperty("activePage", "سجل النقل")
        for _ in range(5):
            app.processEvents()
        history_status_list = root.findChild(QObject, "transferHistoryStatusList")
        success_devices_list = root.findChild(QObject, "successDevicesVerticalList")
        if history_status_list is None or success_devices_list is None:
            print(
                "UI_SMOKE_TEST_FAILED: split transfer-history columns did not load.",
                file=sys.stderr,
            )
            return 5

        print("DASHBOARD_UI_SMOKE_TEST: PASS")
        print("TRANSFER_PANEL_SIGNAL_SMOKE_TEST: PASS")
        print("HISTORY_SPLIT_UI_SMOKE_TEST: PASS")

        root.setProperty("activePage", "الاستراحة")
        for _ in range(5):
            app.processEvents()
        break_operations_panel = root.findChild(QObject, "breakWindowOperationsPanel")
        break_operations_list = root.findChild(QObject, "breakWindowOperationsList")
        break_drop_target = root.findChild(QObject, "breakWindowDropTarget")
        break_source_panel = root.findChild(QObject, "breakWindowSourcePanel")
        if any(
            item is None
            for item in (
                break_operations_panel,
                break_operations_list,
                break_drop_target,
                break_source_panel,
            )
        ):
            print(
                "UI_SMOKE_TEST_FAILED: Break Window split layout or drop target did not load.",
                file=sys.stderr,
            )
            return 10
        print("BREAK_WINDOW_SPLIT_UI_SMOKE_TEST: PASS")

        with tempfile.TemporaryDirectory(prefix="cn-playhub-qr-smoke-") as qr_directory:
            qr_test_path = Path(qr_directory) / "wireless-pairing-test.png"
            save_adb_pairing_qr(
                qr_test_path,
                "studio-CNPlayHub1",
                "CNPlayHubQR1234",
            )
            if not qr_test_path.is_file() or qr_test_path.stat().st_size < 256:
                print("UI_SMOKE_TEST_FAILED: wireless pairing QR image was not created.", file=sys.stderr)
                return 8
        print("WIRELESS_QR_RENDER_SMOKE_TEST: PASS")
        root.setProperty("activePage", "الإعدادات")
        for _ in range(5):
            app.processEvents()
        settings_switch = root.findChild(QObject, "oemCompatibilitySwitch")
        if settings_switch is None:
            print(
                "UI_SMOKE_TEST_FAILED: real OEM diagnostics settings page did not load.",
                file=sys.stderr,
            )
            return 6

        print("WINDOW_LOCK_UI_SMOKE_TEST: PASS")
        print("OEM_DIAGNOSTICS_SETTINGS_UI_SMOKE_TEST: PASS")
        print("PROTECTED_BUILD_SMOKE_TEST: PASS")
        return 0

    print("STARTING QT EVENT LOOP")
    exit_code = app.exec()
    print("QT EVENT LOOP ENDED:", exit_code)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())