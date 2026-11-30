"""Narrow Windows UIPI bridge for Explorer file drops into an elevated app.

Qt's OLE IDropTarget path is blocked when Explorer runs at medium integrity and
the receiving application runs elevated.  For elevated launches only, this
module switches that one window to the legacy WM_DROPFILES path and allows only
the three shell messages needed for HDROP delivery on that HWND.
"""
import ctypes
import os
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter


WM_DROPFILES = 0x0233
WM_COPYDATA = 0x004A
WM_COPYGLOBALDATA = 0x0049
MSGFLT_ALLOW = 1
MSGFLT_RESET = 0
_DROP_INDEX_ALL = 0xFFFFFFFF


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", _POINT),
    ]


def is_process_elevated():
    """Return the current process token's actual UAC elevation state."""
    if os.name != "nt":
        return False

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wintypes.BOOL

    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(
        kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)
    ):
        return False

    class _TOKEN_ELEVATION(ctypes.Structure):
        _fields_ = [("TokenIsElevated", wintypes.DWORD)]

    elevation = _TOKEN_ELEVATION()
    returned = wintypes.DWORD()
    try:
        if not advapi32.GetTokenInformation(
            token,
            20,  # TokenElevation
            ctypes.byref(elevation),
            ctypes.sizeof(elevation),
            ctypes.byref(returned),
        ):
            return False
        return bool(elevation.TokenIsElevated)
    finally:
        kernel32.CloseHandle(token)


class WindowsElevatedDropFilter(QAbstractNativeEventFilter):
    """Accept Explorer HDROP events on one elevated HWND and one target rect."""

    def __init__(self, hwnd, target_rect_provider, on_drop):
        super().__init__()
        self.hwnd = int(hwnd or 0)
        self._target_rect_provider = target_rect_provider
        self._on_drop = on_drop
        self.last_error = ""
        self._user32 = None
        self._shell32 = None
        self._installed = False

    @property
    def installed(self):
        return self._installed

    @staticmethod
    def point_inside_target(point_x, point_y, rect):
        """Check a physical-pixel client point against (x, y, width, height)."""
        if not rect or len(rect) != 4:
            return False
        left, top, width, height = (int(value) for value in rect)
        return (
            width > 0
            and height > 0
            and left <= int(point_x) < left + width
            and top <= int(point_y) < top + height
        )

    def install(self):
        if os.name != "nt":
            self.last_error = "Windows drag bridge is available only on Windows."
            return False
        if not self.hwnd:
            self.last_error = "Main window HWND is unavailable."
            return False
        if self._installed:
            return True

        try:
            self._user32 = ctypes.WinDLL("user32", use_last_error=True)
            self._shell32 = ctypes.WinDLL("shell32", use_last_error=True)

            self._user32.IsWindow.argtypes = [wintypes.HWND]
            self._user32.IsWindow.restype = wintypes.BOOL
            if not self._user32.IsWindow(wintypes.HWND(self.hwnd)):
                self.last_error = (
                    f"IsWindow rejected the main HWND 0x{self.hwnd:X}; "
                    "the Qt platform window is not ready yet."
                )
                return False

            self._user32.ChangeWindowMessageFilterEx.argtypes = [
                wintypes.HWND,
                wintypes.UINT,
                wintypes.DWORD,
                ctypes.c_void_p,
            ]
            self._user32.ChangeWindowMessageFilterEx.restype = wintypes.BOOL
            self._shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
            self._shell32.DragAcceptFiles.restype = None
            self._shell32.DragQueryFileW.argtypes = [
                wintypes.HANDLE,
                wintypes.UINT,
                wintypes.LPWSTR,
                wintypes.UINT,
            ]
            self._shell32.DragQueryFileW.restype = wintypes.UINT
            self._shell32.DragQueryPoint.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(_POINT),
            ]
            self._shell32.DragQueryPoint.restype = wintypes.BOOL
            self._shell32.DragFinish.argtypes = [wintypes.HANDLE]
            self._shell32.DragFinish.restype = None

            # Scope UIPI exceptions to the application's main window. Do not
            # enable process-wide message filtering or WM_COPYDATA.
            for message in (WM_DROPFILES, WM_COPYDATA, WM_COPYGLOBALDATA):
                ctypes.set_last_error(0)
                if not self._user32.ChangeWindowMessageFilterEx(
                    self.hwnd, message, MSGFLT_ALLOW, None
                ):
                    error = ctypes.get_last_error()
                    self.last_error = (
                        "ChangeWindowMessageFilterEx failed for "
                        f"0x{message:04X}: WinError {error}"
                    )
                    return False

            self._shell32.DragAcceptFiles(self.hwnd, True)
            self._installed = True
            print(
                "ELEVATED EXPLORER DROP: READY "
                f"(HWND={self.hwnd}, WM_DROPFILES scoped to main window)"
            )
            return True
        except (AttributeError, OSError, TypeError, ValueError) as exc:
            self.last_error = f"Could not initialize native Explorer drop: {exc}"
            print("ELEVATED EXPLORER DROP INITIALIZATION FAILED:", repr(exc))
            return False

    def uninstall(self):
        """Disable shell drop acceptance when the Qt HWND is replaced or exits."""
        if not self._installed:
            return

        try:
            if self._user32 is not None and self._user32.IsWindow(
                wintypes.HWND(self.hwnd)
            ):
                self._shell32.DragAcceptFiles(self.hwnd, False)
                for message in (WM_DROPFILES, WM_COPYGLOBALDATA):
                    self._user32.ChangeWindowMessageFilterEx(
                        self.hwnd, message, MSGFLT_RESET, None
                    )
        except (AttributeError, OSError, TypeError, ValueError) as exc:
            print("ELEVATED EXPLORER DROP UNINSTALL WARNING:", repr(exc))
        finally:
            self._installed = False

    def _read_paths(self, hdrop):
        count = int(
            self._shell32.DragQueryFileW(
                hdrop, _DROP_INDEX_ALL, None, 0
            )
        )
        paths = []
        for index in range(count):
            length = int(
                self._shell32.DragQueryFileW(hdrop, index, None, 0)
            )
            if length <= 0:
                continue
            buffer = ctypes.create_unicode_buffer(length + 1)
            copied = int(
                self._shell32.DragQueryFileW(
                    hdrop, index, buffer, len(buffer)
                )
            )
            if copied > 0:
                value = buffer.value.strip()
                if value:
                    paths.append(value)
        return paths

    def nativeEventFilter(self, event_type, message):
        if not self._installed:
            return False, 0

        try:
            native_message = ctypes.cast(
                int(message), ctypes.POINTER(_MSG)
            ).contents
            if (
                int(native_message.hwnd or 0) != self.hwnd
                or int(native_message.message) != WM_DROPFILES
            ):
                return False, 0
        except (TypeError, ValueError, OSError):
            return False, 0

        hdrop = wintypes.HANDLE(int(native_message.wParam or 0))
        try:
            point = _POINT()
            in_client = bool(
                self._shell32.DragQueryPoint(hdrop, ctypes.byref(point))
            )
            rect = self._target_rect_provider()
            inside_target = (
                in_client
                and self.point_inside_target(point.x, point.y, rect)
            )
            print(
                "ELEVATED EXPLORER DROP: WM_DROPFILES received",
                "| client:", in_client,
                "| point:", (int(point.x), int(point.y)),
                "| target:", rect,
                "| accepted:", inside_target,
            )
            if not inside_target:
                print(
                    "ELEVATED EXPLORER DROP: ignored outside the visible "
                    "Break Window drop target"
                )
                return True, 0

            paths = self._read_paths(hdrop)
            if paths:
                print(
                    "ELEVATED EXPLORER DROP: received",
                    len(paths),
                    "filesystem item(s)",
                )
                self._on_drop(paths)
            else:
                print("ELEVATED EXPLORER DROP: HDROP contained no paths")
        except Exception as exc:
            print("ELEVATED EXPLORER DROP ERROR:", repr(exc))
        finally:
            self._shell32.DragFinish(hdrop)

        return True, 0
