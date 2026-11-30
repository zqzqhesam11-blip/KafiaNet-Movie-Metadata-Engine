"""Create a real Qt HWND, then exercise the Win32 drop-registration APIs."""
import ctypes
import os
import sys
from ctypes import wintypes

if os.name != "nt":
    print("WINDOWS NATIVE DROP HWND SMOKE TEST: SKIPPED (Windows only)")
    raise SystemExit(0)

from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication, QWindow

WM_DROPFILES = 0x0233
WM_COPYDATA = 0x004A
WM_COPYGLOBALDATA = 0x0049
MSGFLT_ALLOW = 1
MSGFLT_RESET = 0

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL
user32.ChangeWindowMessageFilterEx.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.DWORD, ctypes.c_void_p
]
user32.ChangeWindowMessageFilterEx.restype = wintypes.BOOL
shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
shell32.DragAcceptFiles.restype = None

application = QGuiApplication(sys.argv[:1])
window = QWindow()
window.setTitle("CN PlayHub native drop HWND smoke test")
window.resize(360, 180)
window.show()

def verify_native_drop_window():
    hwnd = 0
    registered_messages = []
    try:
        hwnd = int(window.winId())
        if not hwnd or not user32.IsWindow(wintypes.HWND(hwnd)):
            raise RuntimeError(f"Qt returned an invalid native HWND: 0x{hwnd:X}")

        for message in (WM_DROPFILES, WM_COPYDATA, WM_COPYGLOBALDATA):
            ctypes.set_last_error(0)
            if not user32.ChangeWindowMessageFilterEx(
                hwnd, message, MSGFLT_ALLOW, None
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            registered_messages.append(message)

        shell32.DragAcceptFiles(hwnd, True)
        print(
            "WINDOWS NATIVE DROP HWND SMOKE TEST: PASS",
            f"| HWND=0x{hwnd:X}",
            f"| messages={registered_messages}",
        )
        exit_code = 0
    except Exception as exc:
        print("WINDOWS NATIVE DROP HWND SMOKE TEST: FAIL", repr(exc))
        exit_code = 1
    finally:
        if hwnd and user32.IsWindow(wintypes.HWND(hwnd)):
            shell32.DragAcceptFiles(hwnd, False)
            for message in registered_messages:
                user32.ChangeWindowMessageFilterEx(
                    hwnd, message, MSGFLT_RESET, None
                )
        window.close()
        application.exit(exit_code)

QTimer.singleShot(150, verify_native_drop_window)
QTimer.singleShot(
    10000,
    lambda: (
        print("WINDOWS NATIVE DROP HWND SMOKE TEST: TIMEOUT"),
        application.exit(2),
    ),
)
raise SystemExit(application.exec())
