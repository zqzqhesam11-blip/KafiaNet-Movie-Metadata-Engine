# KafiaNet SelfishNet v1.2.0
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
## KafiaNet device management

The device manager uses one application window and three views inside that window:

1. **Devices** shows discovered clients that currently have Internet access. Select a row and press **Block** to move it to the ordinary blocked list, or **No Internet** to place it in the permanent no-Internet group.
2. **Blocked** shows ordinary blocked clients. **Allow** restores Internet access; **No Internet** moves the client into the permanent group.
3. **No Internet** keeps devices that should remain blocked and out of the other two lists. **Return to Blocked** changes a device back to ordinary blocked status; **Allow** removes its block.

No separate blocked-device window is opened. The two blocked categories are saved in
%ProgramData%\\KafiaNet\\SelfishNet\\engine.cfg. `BlockedIPv4` contains every
blocked client, and `NoInternetIPv4` identifies the permanent subset. The background
service enforces the combined blocked list after the UI closes or Windows restarts.

Device names are resolved from reverse DNS first, then from NetBIOS where available.
If the device does not publish either name, the view uses a stable fallback such as
`Device 26` alongside its IPv4 and MAC addresses. A phone that does not advertise a
resolvable host name cannot be given its actual handset name by ARP discovery alone.

**Network scope:** enforcement is based on IPv4 packets intercepted on the selected
adapter's local Ethernet segment. It does not provide IPv6 filtering or
router/VLAN-level isolation. Devices connected through different access points
but sharing the same switch/VLAN may be affected together; this mode does not
identify which physical modem a device uses. Confirm the adapter and gateway
before starting ARP enforcement.


## KafiaNet secure window and startup behavior

- The custom title bar has three separate actions: **Close** asks for the unlock password, **Minimize** keeps the application on the Windows taskbar, and **Hide** removes it from the taskbar without asking for a password at that moment.
- Restore a fully hidden window with **Ctrl + Alt + Shift + F9** and enter the unlock password.
- The Devices view contains only clients currently allowed to pass traffic. The Blocked and No Internet views remain inside the same main window. The gateway and local PC are not listed as client devices.
- **Block** moves a selected client to the Blocked view. **No Internet** moves it to the permanent group. Both views are pages inside the same application window; no detached device-list window is opened.
- Closing from the window or the application's Quit action also requests the password.
- On first run, the app asks you to set the unlock password. It stores a salted PBKDF2-SHA1 verifier (310,000 iterations) encrypted with Windows DPAPI for the current Windows user. Neither the password nor its verifier is embedded in the source code or installer. Change it later from the **Change password** button. Passwords must be at least 6 characters.
- Five failed entries trigger a one-minute lockout. Password hashing runs on a worker task so the dialog remains responsive.
- The selected network adapter ID is saved per Windows user so the app can restore that adapter on the next launch. If it is unavailable, the adapter-selection window is shown instead.
- The installer registers a visible, per-user Task Scheduler logon task with the highest available run level. It starts the app in background mode and retries a crashed task up to three times. Uninstall removes that task.
- Legacy manual allowlist controls are no longer shown; the current device manager uses per-device Block and No Internet categories.

## KafiaNet background engine service

The installer now adds a separate Windows service named **KafiaNetSelfishNetEngine**. The service runs independently from the WinForms window and is configured for automatic start with Windows.

- The service remains idle until the operator selects the adapter, verifies the gateway, and presses **Start** in the UI for the first time.
- The selected adapter ID, local IPv4 address, gateway, allowlist, per-device Block settings, and per-device Spoof exceptions are written to `%ProgramData%\KafiaNet\SelfishNet\engine.cfg`. The folder is restricted to Windows SYSTEM and Administrators.
- Once enabled, the service owns packet capture, forwarding, ARP spoofing, and the periodic refresh loop. Closing or minimizing the UI does not stop enforcement.
- The enabled state is persisted. At the next Windows startup, the service retries until the saved adapter is available, then checks that its adapter ID, local IPv4 address, and gateway still match the saved values before starting enforcement.
- If the saved adapter or gateway changed, or packet capture cannot start, the engine fails closed and records the reason in `%ProgramData%\KafiaNet\SelfishNet\service.log`.
- Press **Stop** in the UI to disable enforcement. The service then restores ARP entries and remains installed but idle. Uninstall also disables enforcement, stops and removes the service, and removes the UI logon task.

The UI still starts in background mode at user logon and can be restored with **Ctrl + Alt + Shift + F9**. Its password prompt protects against accidental access or closure; it is not an operating-system security boundary. A local administrator can stop the service, change its configuration, or uninstall the program. The application does not disable Task Manager, Windows shortcuts, or administrator controls.

**Network scope remains IPv4 on the selected adapter's local Ethernet segment.** The service does not provide IPv6 filtering or router/VLAN-level isolation. Test on the intended LAN before relying on it for production enforcement.


## Device lists and automatic blocking (v1.3.0)

The main Devices view is a flat Windows Forms grid with no expandable TreeGridView nodes. Each allowed device has its own **Block** button in its row.

The **Blocked** view contains ordinary blocked devices and offers **Allow** only. The **No Internet** view is the only place with a manual IPv4 entry. Added addresses must belong to the selected adapter's IPv4 subnet and cannot be the local PC or gateway. Permanent entries are saved separately and also included in the service's blocked-address policy.

**Auto-block new devices** is enabled by default. Newly discovered clients are recorded in the blocked list unless they have previously been explicitly allowed. When the background network engine is stopped, those blocks are queued in the saved policy and become effective when the engine is started. Turn the checkbox off to stop auto-blocking future discoveries.

## Per-device Internet speed limits

The **Download Cap** and **Upload Cap** columns are enforced by the background packet-forwarding service, not only by the desktop window. Values are in KiB/s; **0 means unlimited**. Each direction has its own monotonic token bucket, so the configured rate is maintained independently of the device-list refresh timer. Limits are stored per IPv4 address under ProgramData in the KafiaNet SelfishNet engine.cfg configuration file and remain active while the window is hidden or closed.

## Automatic blocking without manual discovery

While enforcement is enabled, the service learns clients from both ARP requests and ARP replies and schedules another subnet discovery sweep every 60 seconds. The service applies the auto-block policy in its own forwarding loop; it does not depend solely on the desktop window's discovery callback. Explicitly allowed IPv4 addresses are exempt. Blocking and rate limiting take priority over a per-device Spoof exemption because both require the packet forwarder to see that device's traffic.

The enforcement scope remains IPv4 on the selected adapter's local Ethernet segment; it does not filter IPv6 or devices isolated on a different VLAN.
