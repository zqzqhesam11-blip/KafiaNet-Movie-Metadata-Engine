# SelfishNetv0.3
Famous SelfishNet program decompiled and inhanced

SelfishNet is Windows Forms application that is used to spoof and monitor network users behaviour and packets, the software can also block network connection for any user IP.

I'm happy to make the code available for developers and to contribute on understanding and making this program really functional.

The code until now is completely miss and needs to be refactored and cleaned.

Requirements:
You need to have WinPcap previously installed.

What have been added:

1- Upgrade to 4.7 .NET Framework.
2- Change Icons.
3- Add auto search when application starts.
3- Improve peformance by using Task instead of using Threads Directly.
4- Fix some bugs the must important one is the high CPU load when disconnected.
5- Add request for administrator privileges
## KafiaNet IPv4 allowlist mode

The KafiaNet build adds an optional "Block all except allowed IPv4" mode to the
original SelfishNet packet-forwarding engine.

1. Select the correct network adapter and wait for Network Discovery to find
   the gateway and client devices.
2. Enter a client IPv4 address and select **Allow IP** for each client that
   should retain Internet access. Use **Remove IP** to revoke an address.
3. Enable **Block all except allowed IPv4**.
4. Select **Start redirecting-spoofing** to begin enforcement. The status line
   says ARMED before the engine starts and ACTIVE only after it starts.
5. Disable the checkbox to return control to the original per-device **Block**
   column.

The allowlist is saved under
%LOCALAPPDATA%\KafiaNetSelfishNet\allowlist.txt. The local computer and the
detected gateway are excluded from the block policy. The allowlist overrides
per-device Block settings only while enabled; those manual checkbox choices
remain available when the mode is turned off.

**Scope:** enforcement is based on IPv4 packets intercepted on the selected
adapter's local Ethernet segment. It does not provide IPv6 filtering or
router/VLAN-level isolation. Devices connected through different access points
but sharing the same switch/VLAN may be affected together; this mode does not
identify which physical modem a device uses. Confirm the adapter and allowed
addresses before starting ARP enforcement.


## KafiaNet secure window and startup behavior

- Minimize hides the main window without creating a notification-area icon.
- Restore with **Ctrl + Alt + Shift + F9** and enter the unlock password.
- Closing from the window or the application's Quit action also requests the password.
- On first run, the app asks you to set the unlock password. It stores a salted PBKDF2-SHA1 verifier (310,000 iterations) encrypted with Windows DPAPI for the current Windows user. Neither the password nor its verifier is embedded in the source code or installer. Change it later from the **Change password** button. Passwords must be at least 6 characters.
- Five failed entries trigger a one-minute lockout. Password hashing runs on a worker task so the dialog remains responsive.
- The selected network adapter ID is saved per Windows user so the app can restore that adapter on the next launch. If it is unavailable, the adapter-selection window is shown instead.
- The installer registers a visible, per-user Task Scheduler logon task with the highest available run level. It starts the app in background mode and retries a crashed task up to three times. Uninstall removes that task.
- Existing allowlist settings are kept under %LOCALAPPDATA%\\KafiaNetSelfishNet.

**Important Windows design limit:** the WinForms user interface is not installed as a Windows service. Windows services run in Session 0 and must not host an interactive UI. A true service architecture would require moving the packet-forwarding engine into a separate Windows Service process and communicating with this UI through a secured IPC channel. This installer deliberately uses a normal interactive logon task instead of pretending the UI is a service.

The process remains visible to Windows Task Manager. A local administrator can end the process, stop scheduled tasks, or uninstall the application. The password prompt is a convenience barrier against accidental closure, not an operating-system security boundary. The application does not disable Task Manager, Windows shortcuts, or administrator controls.

The application starts with its saved allowlist and adapter selection, but **does not silently begin ARP enforcement** at logon. Enforcement still requires the operator to verify the correct adapter and gateway and select Start.
