"""Regression checks for the elevated Explorer drag/drop bridge and Break Window."""
import sys
from pathlib import Path

# Running a script by path places validation/ at sys.path[0], not the repo root.
# Add the repository root explicitly so the application package is importable.
REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from engine.windows_elevated_drop import (
    MSGFLT_ALLOW,
    WM_COPYDATA,
    WM_COPYGLOBALDATA,
    WM_DROPFILES,
    WindowsElevatedDropFilter,
)


def check(label, condition):
    if not condition:
        raise AssertionError(label)
    print("PASS:", label)


check("WM_DROPFILES uses the shell drop message", WM_DROPFILES == 0x0233)
check("WM_COPYDATA is included in the UIPI drop allowlist", WM_COPYDATA == 0x004A)
check("WM_COPYGLOBALDATA is included in the UIPI drop allowlist", WM_COPYGLOBALDATA == 0x0049)
check("the UIPI exception uses MSGFLT_ALLOW", MSGFLT_ALLOW == 1)


inside = (100, 80, 240, 110)
check(
    "a drop inside the source panel is accepted",
    WindowsElevatedDropFilter.point_inside_target(101, 81, inside),
)
check(
    "a drop on the right/bottom edge is outside the target",
    not WindowsElevatedDropFilter.point_inside_target(340, 190, inside),
)
check(
    "a drop outside the target is rejected",
    not WindowsElevatedDropFilter.point_inside_target(20, 20, inside),
)
check(
    "a zero-sized target is never active",
    not WindowsElevatedDropFilter.point_inside_target(100, 80, (100, 80, 0, 0)),
)
check(
    "a missing target rectangle is rejected",
    not WindowsElevatedDropFilter.point_inside_target(100, 80, None),
)

repo_root = Path(__file__).resolve().parents[1]
drop_source = (repo_root / "engine" / "windows_elevated_drop.py").read_text(encoding="utf-8")
app_source = (repo_root / "app_qml.py").read_text(encoding="utf-8")
qml_source = (repo_root / "qml" / "pages" / "BreakWindow.qml").read_text(encoding="utf-8")

check(
    "the bridge validates a live HWND before changing its UIPI filter",
    "self._user32.IsWindow" in drop_source
    and drop_source.index("self._user32.IsWindow") < drop_source.index("ChangeWindowMessageFilterEx"),
)
check(
    "the bridge can release shell drop registration and reset its per-window filter",
    "def uninstall(self)" in drop_source
    and "DragAcceptFiles(self.hwnd, False)" in drop_source
    and "for message in (WM_DROPFILES, WM_COPYDATA, WM_COPYGLOBALDATA):" in drop_source
    and "MSGFLT_RESET" in drop_source,
)
check(
    "elevated bridge setup is deferred until the Qt event loop and retried for a recreated HWND",
    "QTimer.singleShot(0, ensure_elevated_drop_filter)" in app_source
    and "elevated_drop_monitor.setInterval(750)" in app_source
    and "elevated_drop_filter.hwnd == main_window_handle" in app_source
    and "app.removeNativeEventFilter(elevated_drop_filter)" in app_source,
)

check(
    "the bridge explicitly allows all three legacy Shell drop messages",
    "for message in (WM_DROPFILES, WM_COPYDATA, WM_COPYGLOBALDATA):" in drop_source,
)
check(
    "the bridge filters the main HWND instead of enabling process-wide messages",
    "ChangeWindowMessageFilterEx" in drop_source
    and "ChangeWindowMessageFilter(" not in drop_source
    and "native_message.hwnd" in drop_source,
)
check(
    "the bridge registers legacy shell file drops and always finishes HDROP",
    "DragAcceptFiles(self.hwnd, True)" in drop_source
    and "DragFinish(hdrop)" in drop_source,
)
check(
    "elevated mode disables Qt OLE DropArea to avoid UIPI-blocked IDropTarget",
    "enabled: !root.elevatedDrag" in qml_source,
)
check(
    "native drop events enter the existing validated accumulated-path pipeline",
    "onBreakMediaDropReceived(paths)" in qml_source
    and "root.acceptDroppedUrls(paths || [])" in qml_source
    and "inspectBreakMediaDropAccumulated" in app_source,
)
check(
    "the native drop rectangle is only active while Break Window is visible",
    "setBreakDropTargetRect" in app_source
    and "root.visible" in qml_source
    and "point_inside_target" in drop_source,
)
check(
    "QML drop bounds are converted from Qt global coordinates into the receiving HWND client area",
    "mapToGlobal" in app_source
    and "ScreenToClient" in app_source
    and "devicePixelRatio" not in app_source[
        app_source.index("def setBreakDropTargetRect"):
        app_source.index("def __init__(self):", app_source.index("def setBreakDropTargetRect"))
    ],
)
check(
    "the physical left panel is the file drop/source panel and operations are mirrored to the right",
    "LayoutMirroring.enabled: true" in qml_source
    and "LayoutMirroring.childrenInherit: false" in qml_source
    and 'objectName: "breakWindowSourcePanel"' in qml_source
    and 'objectName: "breakWindowOperationsPanel"' in qml_source,
)
check(
    "Break Window successful phones reuse the exact Transfer History card geometry and style, scoped to break_copy",
    # Successful copies use the compact 48px history-style card; retryable
    # failures retain a taller 106px card for the retry action, other rows 82px.
    'height: successfulBreakCopy ? 48' in qml_source
    and 'Boolean(modelData.retryable) ? 106 : 82' in qml_source
    and 'color: successfulBreakCopy ? "#15372F" : "#111722"' in qml_source
    and '"#24644D"' in qml_source
    and 'String(modelData.model || "Android")' in qml_source
    and '+ " نسخ ناجحة"' in qml_source
    and 'text: "ناجح"' in qml_source
    and 'String(rows[i].kind || "") === "break_copy"' in qml_source,
)
check(
    "live progress remains hidden until actual transfer progress is available",
    "ProgressBar {" in qml_source
    and "Number(modelData.percent) >= 0" in qml_source
    and "بانتظار تقدم النقل الفعلي" in qml_source,
)

print("ELEVATED EXPLORER DROP SIMULATION: PASS")
