"""Windows console-screen-buffer writer used by the ADB ConPTY integration test."""

import ctypes
import sys
import time
from ctypes import wintypes


class COORD(ctypes.Structure):
    _fields_ = [("X", wintypes.SHORT), ("Y", wintypes.SHORT)]


class SMALL_RECT(ctypes.Structure):
    _fields_ = [
        ("Left", wintypes.SHORT),
        ("Top", wintypes.SHORT),
        ("Right", wintypes.SHORT),
        ("Bottom", wintypes.SHORT),
    ]


class CONSOLE_SCREEN_BUFFER_INFO(ctypes.Structure):
    _fields_ = [
        ("dwSize", COORD),
        ("dwCursorPosition", COORD),
        ("wAttributes", wintypes.WORD),
        ("srWindow", SMALL_RECT),
        ("dwMaximumWindowSize", COORD),
    ]


class CHAR_UNION(ctypes.Union):
    _fields_ = [
        ("UnicodeChar", ctypes.c_wchar),
        ("AsciiChar", ctypes.c_char),
    ]


class CHAR_INFO(ctypes.Structure):
    _anonymous_ = ("Char",)
    _fields_ = [("Char", CHAR_UNION), ("Attributes", wintypes.WORD)]


def fail(message, code):
    sys.stdout.write(message + "\n")
    sys.stdout.flush()
    raise SystemExit(code)


kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
kernel32.GetStdHandle.restype = wintypes.HANDLE
kernel32.GetConsoleScreenBufferInfo.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(CONSOLE_SCREEN_BUFFER_INFO),
]
kernel32.GetConsoleScreenBufferInfo.restype = wintypes.BOOL
kernel32.WriteConsoleOutputW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(CHAR_INFO),
    COORD,
    COORD,
    ctypes.POINTER(SMALL_RECT),
]
kernel32.WriteConsoleOutputW.restype = wintypes.BOOL

stdout_handle = kernel32.GetStdHandle(0xFFFFFFF5)  # STD_OUTPUT_HANDLE
screen = CONSOLE_SCREEN_BUFFER_INFO()
if not stdout_handle or not kernel32.GetConsoleScreenBufferInfo(
    stdout_handle, ctypes.byref(screen)
):
    fail("CONSOLE_SCREEN_BUFFER_INFO_UNAVAILABLE", 21)

for percent in (7, 43, 91):
    # Match ADB's LinePrinter behavior: return to the current line, then
    # overwrite its cells through WriteConsoleOutputW without a newline.
    sys.stdout.write("\r")
    sys.stdout.flush()

    if not kernel32.GetConsoleScreenBufferInfo(
        stdout_handle, ctypes.byref(screen)
    ):
        fail("CONSOLE_SCREEN_BUFFER_INFO_REFRESH_FAILED", 22)

    row = f"[{percent:3d}%] /sdcard/test/console-progress.bin"
    width = min(len(row), int(screen.dwSize.X - screen.dwCursorPosition.X))
    if width <= 0:
        fail("CONSOLE_SCREEN_BUFFER_TOO_NARROW", 23)
    row = row[:width]

    cells = (CHAR_INFO * width)()
    for index, character in enumerate(row):
        cells[index].UnicodeChar = character
        cells[index].Attributes = screen.wAttributes

    target = SMALL_RECT(
        screen.dwCursorPosition.X,
        screen.dwCursorPosition.Y,
        screen.dwCursorPosition.X + width - 1,
        screen.dwCursorPosition.Y,
    )
    if not kernel32.WriteConsoleOutputW(
        stdout_handle,
        cells,
        COORD(width, 1),
        COORD(0, 0),
        ctypes.byref(target),
    ):
        fail("WRITE_CONSOLE_OUTPUT_FAILED", 24)

    time.sleep(0.25)

sys.stdout.write("\r\nPTY_NATIVE_PROGRESS_COMPLETE\n")
sys.stdout.flush()
