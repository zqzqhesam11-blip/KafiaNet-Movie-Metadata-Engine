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
