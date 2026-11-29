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
   says ARMED before Start and ENABLED after the background-service configuration is saved.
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

- The custom title bar has three separate actions: **Close** asks for the unlock password, **Minimize** keeps the application on the Windows taskbar, and **Hide** removes it from the taskbar without asking for a password at that moment.
- Restore a fully hidden window with **Ctrl + Alt + Shift + F9** and enter the unlock password.
- The main device table contains only clients currently allowed to pass traffic. The gateway and local PC are not listed as client devices.
- **Block selected** moves a client from the allowed table to a separate **Blocked** window. The **Allow** action in that window moves it straight back. The **Allow IP** and **Remove IP** controls also move devices between lists when allowlist mode is enabled.
- Closing from the window or the application's Quit action also requests the password.
- On first run, the app asks you to set the unlock password. It stores a salted PBKDF2-SHA1 verifier (310,000 iterations) encrypted with Windows DPAPI for the current Windows user. Neither the password nor its verifier is embedded in the source code or installer. Change it later from the **Change password** button. Passwords must be at least 6 characters.
- Five failed entries trigger a one-minute lockout. Password hashing runs on a worker task so the dialog remains responsive.
- The selected network adapter ID is saved per Windows user so the app can restore that adapter on the next launch. If it is unavailable, the adapter-selection window is shown instead.
- The installer registers a visible, per-user Task Scheduler logon task with the highest available run level. It starts the app in background mode and retries a crashed task up to three times. Uninstall removes that task.
- Existing allowlist settings are kept under %LOCALAPPDATA%\\KafiaNetSelfishNet.

## KafiaNet background engine service

The installer now adds a separate Windows service named **KafiaNetSelfishNetEngine**. The service runs independently from the WinForms window and is configured for automatic start with Windows.

- The service remains idle until the operator selects the adapter, verifies the gateway, and presses **Start** in the UI for the first time.
- The selected adapter ID, local IPv4 address, gateway, allowlist, per-device Block settings, and per-device Spoof exceptions are written to `%ProgramData%\KafiaNet\SelfishNet\engine.cfg`. The folder is restricted to Windows SYSTEM and Administrators.
- Once enabled, the service owns packet capture, forwarding, ARP spoofing, and the periodic refresh loop. Closing or minimizing the UI does not stop enforcement.
- The enabled state is persisted. At the next Windows startup, the service retries until the saved adapter is available, then checks that its adapter ID, local IPv4 address, and gateway still match the saved values before starting enforcement.
- If the saved adapter or gateway changed, the allowlist is empty, or packet capture cannot start, the engine fails closed and records the reason in `%ProgramData%\KafiaNet\SelfishNet\service.log`.
- Press **Stop** in the UI to disable enforcement. The service then restores ARP entries and remains installed but idle. Uninstall also disables enforcement, stops and removes the service, and removes the UI logon task.

The UI still starts in background mode at user logon and can be restored with **Ctrl + Alt + Shift + F9**. Its password prompt protects against accidental access or closure; it is not an operating-system security boundary. A local administrator can stop the service, change its configuration, or uninstall the program. The application does not disable Task Manager, Windows shortcuts, or administrator controls.

**Network scope remains IPv4 on the selected adapter's local Ethernet segment.** The service does not provide IPv6 filtering or router/VLAN-level isolation. Test on the intended LAN before relying on it for production enforcement.
