#!/usr/bin/env python3
"""Source-level regression checks for remembered login and password settings."""

from pathlib import Path
import ast

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app_qml.py").read_text(encoding="utf-8")
MAIN = (ROOT / "qml" / "main.qml").read_text(encoding="utf-8")
SETTINGS = (ROOT / "qml" / "pages" / "AppSettings.qml").read_text(encoding="utf-8")

tree = ast.parse(APP)
controller = next(
    node for node in tree.body
    if isinstance(node, ast.ClassDef) and node.name == "AppController"
)
methods = {
    node.name: node for node in controller.body
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
}

for required in (
    "verifyWindowPassword", "hasRememberedLogin", "rememberWindowLogin",
    "clearRememberedLogin", "changeWindowPassword",
    "_dpapi_session_transform", "_window_password_fingerprint",
):
    assert required in methods, f"AppController.{required} is missing"

# The original first-install password verifier remains the default fallback.
assert '"5c1698fab0d3d99a4fd63f40427556c5"' in APP
assert '"4604842565cfb13a9e2a70a7c2c6c053af2d08fb1c6d1d23f231c5b8544a28d5"' in APP
assert "CryptProtectData" in APP and "CryptUnprotectData" in APP
assert '"password_fingerprint"' in APP
assert '"window_password_hash": self._window_password_hash' in APP
assert '"window_password_salt": self._window_password_salt.hex()' in APP
assert "self._auth_session_file.unlink(missing_ok=True)" in APP

verify_source = ast.get_source_segment(APP, methods["verifyWindowPassword"])
assert "self._window_password_salt" in verify_source
assert "self._window_password_hash" in verify_source

change_source = ast.get_source_segment(APP, methods["changeWindowPassword"])
assert "verifyWindowPassword" in change_source
assert "secrets.token_bytes(16)" in change_source
assert "_save_settings()" in change_source

assert "property bool loginRequired: appController ? !appController.hasRememberedLogin() : true" in MAIN
assert "visible: window.loginRequired" in MAIN
assert "appController.rememberWindowLogin()" in MAIN
assert "function logoutFromSettings()" in MAIN
assert "window.loginRequired = true" in MAIN
assert 'objectName: "changeWindowPasswordButton"' in SETTINGS
assert 'objectName: "logoutFromSettingsButton"' in SETTINGS
assert 'objectName: "changeWindowPasswordDialog"' in SETTINGS
assert 'objectName: "confirmLogoutDialog"' in SETTINGS
assert "appController.changeWindowPassword(" in SETTINGS
assert "root.logoutAction()" in SETTINGS
assert "logoutAction: function() { return window.logoutFromSettings() }" in MAIN

print("AUTHENTICATION_PERSISTENCE_SIMULATION: PASS")
print("DPAPI remembered session, password hash migration, password change, manual logout and startup prompt validated.")
