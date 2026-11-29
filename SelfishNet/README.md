# KafiaNet SelfishNet

Standalone Windows network-control tool added as an independent subproject. It is based on the MIT-licensed NetControl project (the modern successor to SelfishNet) and retains the upstream attribution in [LICENSE](LICENSE) and [UPSTREAM.md](UPSTREAM.md).

## What changed

- Separate Avalonia/.NET 8 desktop app; it does not alter CN PlayHub's Python/QML app.
- IPv4 allowlist mode: when enabled, every discovered controllable IPv4 client is blocked unless its IP address is explicitly listed.
- Allowed addresses override the legacy per-device Block checkbox while allowlist mode is enabled.
- Allowlist mode also disables per-device Redirect so an explicitly allowed address is left on its normal gateway path.
- The allowlist and mode are saved locally to `%LOCALAPPDATA%\KafiaNetSelfishNet\allowlist.json`.
- Unit tests cover default/manual behavior, default-deny behavior, allowlist override, mode switching, and IPv6 rejection.

## Build

Requirements on Windows:
- .NET 8 SDK
- Npcap installed with **WinPcap API-compatible Mode** enabled
- Run the app as Administrator to access the network capture adapter and send ARP frames

Commands from the repository root:

```powershell
dotnet restore SelfishNet\NetControl.sln
dotnet test SelfishNet\NetControl.sln -c Release --no-restore
dotnet publish SelfishNet\NetControl\NetControl.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true -o .\publish\selfishnet-win-x64
```

The GitHub Actions workflow builds and tests the Windows package and uploads a ZIP artifact. It does not publish a GitHub Release, so it cannot replace CN PlayHub's latest release.

## How to use allowlist mode

1. Run KafiaNet SelfishNet as Administrator.
2. Select the network adapter that is connected to the target LAN and scan.
3. Add the IPv4 addresses that should retain normal gateway access.
4. Enable **Block all except allowed IPv4**.
5. Start ARP enforcement. The policy is applied by the active ARP loop and also applies to devices discovered while it is running.
6. Disable allowlist mode or stop ARP enforcement to restore the original per-device behavior.

Use DHCP reservations or static IPv4 addresses for allowed devices so their addresses do not change.

## Network limitations and safety

- This is IPv4 ARP control. IPv6 traffic is not filtered and can bypass an IPv4-only policy.
- ARP control works only for devices on the same Layer-2 broadcast segment as the selected adapter. It does not cross routers or VLAN boundaries.
- The app protects the local host and detected gateway from the block loop.
- Same-subnet device-to-device traffic normally stays local and does not traverse the gateway; access to services on another subnet may still be affected.
- This is a network administration tool. Use ARP enforcement only on a network you own or are explicitly authorized to manage.
