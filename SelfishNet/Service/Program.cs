using SelfishNet;
using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Globalization;
using System.Linq;
using System.Net;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.ServiceProcess;
using System.Threading;

namespace KafiaNet.SelfishNetService
{
    internal sealed class DeviceRateLimit
    {
        internal int DownloadKbps;
        internal int UploadKbps;
    }

    internal sealed class EngineConfiguration
    {
        internal bool Enabled;
        internal bool AllowlistEnabled;
        internal bool AutoBlockNewDevices = true;
        internal string AdapterId = "";
        internal string LocalIPv4 = "";
        internal string GatewayIPv4 = "";
        internal readonly HashSet<string> AllowedIPv4 = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        internal readonly HashSet<string> AllowedDeviceIPv4 = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        internal readonly HashSet<string> BlockedIPv4 = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        internal readonly HashSet<string> NoSpoofIPv4 = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        internal readonly Dictionary<string, DeviceRateLimit> RateLimitsIPv4 =
            new Dictionary<string, DeviceRateLimit>(StringComparer.OrdinalIgnoreCase);

        internal string NetworkKey
        {
            get { return AdapterId + "|" + LocalIPv4 + "|" + GatewayIPv4; }
        }

        internal string PolicyKey
        {
            get
            {
                string rateLimits = string.Join(";",
                    RateLimitsIPv4.OrderBy(x => x.Key, StringComparer.Ordinal)
                        .Select(x => x.Key + ":" +
                            x.Value.DownloadKbps.ToString(CultureInfo.InvariantCulture) + ":" +
                            x.Value.UploadKbps.ToString(CultureInfo.InvariantCulture)));
                return (AllowlistEnabled ? "1" : "0") + "|" +
                    (AutoBlockNewDevices ? "1" : "0") + "|" +
                    string.Join(";", AllowedIPv4.OrderBy(x => x, StringComparer.Ordinal)) + "|" +
                    string.Join(";", BlockedIPv4.OrderBy(x => x, StringComparer.Ordinal)) + "|" +
                    string.Join(";", NoSpoofIPv4.OrderBy(x => x, StringComparer.Ordinal)) + "|" +
                    string.Join(";", AllowedDeviceIPv4.OrderBy(x => x, StringComparer.Ordinal)) + "|" +
                    rateLimits;
            }
        }

        internal static string ConfigPath
        {
            get
            {
                return Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
                    "KafiaNet", "SelfishNet", "engine.cfg");
            }
        }

        internal static string TrafficUsagePath
        {
            get
            {
                return Path.Combine(
                    Path.GetDirectoryName(ConfigPath),
                    "traffic-usage.csv");
            }
        }

        internal static EngineConfiguration Load()
        {
            EngineConfiguration result = new EngineConfiguration();
            if (!File.Exists(ConfigPath))
                return result;

            Dictionary<string, string> values = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            foreach (string raw in File.ReadAllLines(ConfigPath))
            {
                if (string.IsNullOrWhiteSpace(raw))
                    continue;
                int split = raw.IndexOf('=');
                if (split <= 0)
                    continue;
                values[raw.Substring(0, split).Trim()] = raw.Substring(split + 1).Trim();
            }

            string value;
            if (values.TryGetValue("Enabled", out value)) result.Enabled = value == "1";
            if (values.TryGetValue("AllowlistEnabled", out value)) result.AllowlistEnabled = value == "1";
            if (values.TryGetValue("AdapterId", out value)) result.AdapterId = value;
            if (values.TryGetValue("LocalIPv4", out value)) result.LocalIPv4 = value;
            if (values.TryGetValue("GatewayIPv4", out value)) result.GatewayIPv4 = value;
            if (values.TryGetValue("AutoBlockNewDevices", out value))
                result.AutoBlockNewDevices = value != "0";
            ReadAddresses(values, "AllowedIPv4", result.AllowedIPv4);
            ReadAddresses(values, "AllowedDeviceIPv4", result.AllowedDeviceIPv4);
            ReadAddresses(values, "BlockedIPv4", result.BlockedIPv4);
            // The permanent category is also enforced as blocked, even if a writer
            // ever persists it separately from the combined BlockedIPv4 list.
            ReadAddresses(values, "NoInternetIPv4", result.BlockedIPv4);
            ReadAddresses(values, "NoSpoofIPv4", result.NoSpoofIPv4);
            ReadRateLimits(values, "RateLimitsIPv4", result.RateLimitsIPv4);
            return result;
        }

        private static void ReadRateLimits(
            Dictionary<string, string> values,
            string key,
            Dictionary<string, DeviceRateLimit> output)
        {
            string serialized;
            if (!values.TryGetValue(key, out serialized) || string.IsNullOrWhiteSpace(serialized))
                return;

            foreach (string entry in serialized.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
            {
                string[] fields = entry.Split(':');
                if (fields.Length != 3)
                    continue;

                IPAddress address;
                int downloadKbps;
                int uploadKbps;
                if (!IPAddress.TryParse(fields[0], out address) ||
                    address.AddressFamily != AddressFamily.InterNetwork ||
                    !string.Equals(address.ToString(), fields[0], StringComparison.Ordinal) ||
                    !int.TryParse(fields[1], NumberStyles.None, CultureInfo.InvariantCulture, out downloadKbps) ||
                    !int.TryParse(fields[2], NumberStyles.None, CultureInfo.InvariantCulture, out uploadKbps) ||
                    downloadKbps < 0 || downloadKbps > 10000 ||
                    uploadKbps < 0 || uploadKbps > 10000)
                    continue;

                if (downloadKbps == 0 && uploadKbps == 0)
                    continue;

                output[address.ToString()] = new DeviceRateLimit
                {
                    DownloadKbps = downloadKbps,
                    UploadKbps = uploadKbps
                };
            }
        }

        private static void ReadAddresses(Dictionary<string, string> values, string key, HashSet<string> output)
        {
            string text;
            if (!values.TryGetValue(key, out text) || string.IsNullOrWhiteSpace(text))
                return;

            foreach (string item in text.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
            {
                IPAddress address;
                if (IPAddress.TryParse(item.Trim(), out address) &&
                    address.AddressFamily == AddressFamily.InterNetwork)
                    output.Add(address.ToString());
            }
        }
    }

    internal static class ServiceLog
    {
        private static readonly object Sync = new object();

        internal static void Write(string message)
        {
            try
            {
                string directory = Path.GetDirectoryName(EngineConfiguration.ConfigPath);
                Directory.CreateDirectory(directory);
                string path = Path.Combine(directory, "service.log");
                lock (Sync)
                {
                    File.AppendAllText(path,
                        DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + " | " +
                        message + Environment.NewLine);
                }
            }
            catch
            {
                // Logging must not crash the packet engine.
            }
        }
    }

    internal sealed class NetworkEngine : IDisposable
    {
        private readonly PcList _devices = new PcList();
        private readonly CArp _arp;
        private EngineConfiguration _configuration;
        private readonly HashSet<string> _currentlySpoofed = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        private readonly HashSet<string> _automaticallyBlockedAddresses =
            new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        private readonly Dictionary<string, long[]> _restoredTrafficUsage =
            new Dictionary<string, long[]>(StringComparer.OrdinalIgnoreCase);
        private readonly Dictionary<string, DateTime> _nextMacRefreshUtc =
            new Dictionary<string, DateTime>(StringComparer.OrdinalIgnoreCase);
        private DateTime _nextGatewayMacRefreshUtc = DateTime.MinValue;
        private DateTime _nextSpoofUtc = DateTime.MinValue;
        private DateTime _nextNetworkValidationUtc = DateTime.MinValue;
        private DateTime _nextDiscoveryUtc;
        private DateTime _nextUsageSnapshotUtc = DateTime.MinValue;
        private bool _disposed;

        private NetworkEngine(NetworkInterface adapter, EngineConfiguration configuration)
        {
            _configuration = configuration;
            _nextDiscoveryUtc = DateTime.UtcNow.AddSeconds(60);
            LoadPreviousTrafficUsage(configuration.NetworkKey);
            _arp = new CArp(adapter, _devices, ServiceLog.Write);

            IPAddress local = new IPAddress(_arp.localIP);
            PhysicalAddress mac = adapter.GetPhysicalAddress();
            _devices.addPcToList(new PC
            {
                ip = local,
                mac = mac,
                CapDown = 0,
                CapUp = 0,
                isLocalPc = true,
                isGateway = false,
                name = Environment.MachineName,
                redirect = false,
                timeSinceLastRarp = DateTime.Now
            });
        }

        internal static NetworkEngine Start(EngineConfiguration configuration, WaitHandle stopSignal)
        {
            if (string.IsNullOrWhiteSpace(configuration.AdapterId) ||
                string.IsNullOrWhiteSpace(configuration.LocalIPv4) ||
                string.IsNullOrWhiteSpace(configuration.GatewayIPv4))
                throw new InvalidOperationException("No validated adapter, local IPv4 address, or gateway is saved.");

            if (configuration.AllowlistEnabled && configuration.AllowedIPv4.Count == 0)
                throw new InvalidOperationException("The IPv4 allowlist is empty. Enforcement was not started.");

            NetworkInterface adapter = NetworkInterface.GetAllNetworkInterfaces()
                .FirstOrDefault(x => string.Equals(x.Id, configuration.AdapterId, StringComparison.OrdinalIgnoreCase));

            if (adapter == null || adapter.OperationalStatus != OperationalStatus.Up)
                throw new InvalidOperationException("The saved network adapter is unavailable or disconnected.");

            NetworkEngine engine = new NetworkEngine(adapter, configuration);
            try
            {
                ValidateExpectedNetwork(adapter, configuration);
                engine._arp.SetAccessPolicy(configuration.AllowlistEnabled,
                    configuration.AllowedIPv4.Select(IPAddress.Parse).ToArray());

                int listener = engine._arp.startArpListener();
                if (listener != 0)
                    throw new InvalidOperationException("ARP listener could not start. Error code: " + listener);

                engine._arp.findMacRouter();
                int discovery = engine._arp.startArpDiscovery();
                if (discovery != 0)
                    throw new InvalidOperationException("Network discovery could not start. Error code: " + discovery);

                DateTime deadline = DateTime.UtcNow.AddSeconds(20);
                while (DateTime.UtcNow < deadline && !stopSignal.WaitOne(200))
                {
                    PC gateway = engine._devices.getRouter();
                    if (gateway != null && engine._arp.routerMAC != null)
                        break;
                }

                if (stopSignal.WaitOne(0))
                    throw new OperationCanceledException("Service is stopping.");

                PC discoveredGateway = engine._devices.getRouter();
                if (discoveredGateway == null || engine._arp.routerMAC == null)
                    throw new InvalidOperationException("The saved gateway did not answer ARP discovery; enforcement remains off.");

                int redirector = engine._arp.startRedirector();
                if (redirector != 0)
                    throw new InvalidOperationException("The packet forwarder could not start. Error code: " + redirector);

                ServiceLog.Write("Packet engine active on adapter " + adapter.Name +
                    " (" + configuration.LocalIPv4 + " -> " + configuration.GatewayIPv4 + ").");
                return engine;
            }
            catch
            {
                engine.Dispose();
                throw;
            }
        }

        private static void ValidateExpectedNetwork(NetworkInterface adapter, EngineConfiguration configuration)
        {
            IPInterfaceProperties properties = adapter.GetIPProperties();
            IPAddress local = properties.UnicastAddresses
                .Select(x => x.Address)
                .FirstOrDefault(x => x.AddressFamily == AddressFamily.InterNetwork);
            IPAddress gateway = properties.GatewayAddresses
                .Select(x => x.Address)
                .FirstOrDefault(x => x.AddressFamily == AddressFamily.InterNetwork &&
                    !x.Equals(IPAddress.Any));

            if (local == null || gateway == null)
                throw new InvalidOperationException("The saved adapter does not currently have an IPv4 address and gateway.");

            if (!string.Equals(local.ToString(), configuration.LocalIPv4, StringComparison.Ordinal) ||
                !string.Equals(gateway.ToString(), configuration.GatewayIPv4, StringComparison.Ordinal))
                throw new InvalidOperationException("The adapter IPv4 address or gateway changed. Select and verify the adapter again before starting enforcement.");
        }

        internal void UpdateConfiguration(EngineConfiguration configuration)
        {
            if (_disposed)
                return;

            if (!string.Equals(_configuration.NetworkKey, configuration.NetworkKey, StringComparison.Ordinal))
                throw new InvalidOperationException("The selected adapter or gateway changed while the service was active.");

            if (configuration.AllowlistEnabled && configuration.AllowedIPv4.Count == 0)
                throw new InvalidOperationException("The IPv4 allowlist became empty. Enforcement was stopped.");

            if (!string.Equals(_configuration.PolicyKey, configuration.PolicyKey, StringComparison.Ordinal))
            {
                HashSet<string> releasedAddresses =
                    new HashSet<string>(_configuration.BlockedIPv4, StringComparer.OrdinalIgnoreCase);
                releasedAddresses.ExceptWith(configuration.BlockedIPv4);
                releasedAddresses.UnionWith(configuration.AllowedDeviceIPv4);

                _configuration = configuration;
                _arp.SetAccessPolicy(configuration.AllowlistEnabled,
                    configuration.AllowedIPv4.Select(IPAddress.Parse).ToArray());

                // Release a device immediately when it leaves Blocked / No Internet.
                // Auto-block state is cleared before the next sweep, forwarding is
                // restored at once, and a fresh ARP mapping is requested for the phone.
                if (releasedAddresses.Count > 0)
                {
                    // Refresh the gateway mapping once as well; a stale router MAC
                    // can prevent an allowed phone's packets from being forwarded.
                    _arp.FindMac(configuration.GatewayIPv4);
                    _nextGatewayMacRefreshUtc = DateTime.MinValue;

                    ArrayList snapshot;
                    lock (_devices.pclist.SyncRoot)
                        snapshot = new ArrayList(_devices.pclist);

                    foreach (object item in snapshot)
                    {
                        PC device = item as PC;
                        if (device == null || device.ip == null)
                            continue;

                        string address = device.ip.ToString();
                        if (!releasedAddresses.Contains(address))
                            continue;

                        _automaticallyBlockedAddresses.Remove(address);
                        _nextMacRefreshUtc.Remove(address);
                        lock (device)
                            device.redirect = true;
                        _arp.FindMac(address);
                        ServiceLog.Write("Released client " + address +
                            "; forwarding restored and ARP identity refresh requested.");
                    }
                }

                _nextSpoofUtc = DateTime.MinValue;
                _nextDiscoveryUtc = DateTime.MinValue;
                ServiceLog.Write("Updated auto-block, device access, and bandwidth policy; immediate enforcement scheduled.");
            }
        }

        private void LoadPreviousTrafficUsage(string expectedNetworkKey)
        {
            try
            {
                if (!File.Exists(EngineConfiguration.TrafficUsagePath))
                    return;

                string savedNetworkKey = null;
                Dictionary<string, long[]> loaded =
                    new Dictionary<string, long[]>(StringComparer.OrdinalIgnoreCase);

                foreach (string line in File.ReadAllLines(EngineConfiguration.TrafficUsagePath))
                {
                    if (string.IsNullOrWhiteSpace(line))
                        continue;

                    int split = line.IndexOf('=');
                    if (split <= 0)
                        continue;

                    string address = line.Substring(0, split).Trim();
                    string value = line.Substring(split + 1).Trim();
                    if (string.Equals(address, "NetworkKey", StringComparison.OrdinalIgnoreCase))
                    {
                        savedNetworkKey = value;
                        continue;
                    }

                    IPAddress parsedAddress;
                    if (!IPAddress.TryParse(address, out parsedAddress) ||
                        parsedAddress.AddressFamily != AddressFamily.InterNetwork)
                        continue;

                    string[] counters = value.Split(',');
                    long downloadBytes;
                    long uploadBytes;
                    if (counters.Length != 2 ||
                        !long.TryParse(counters[0], NumberStyles.None, CultureInfo.InvariantCulture, out downloadBytes) ||
                        !long.TryParse(counters[1], NumberStyles.None, CultureInfo.InvariantCulture, out uploadBytes) ||
                        downloadBytes < 0 || uploadBytes < 0)
                        continue;

                    loaded[parsedAddress.ToString()] = new long[] { downloadBytes, uploadBytes };
                }

                if (string.Equals(savedNetworkKey, expectedNetworkKey, StringComparison.Ordinal))
                {
                    foreach (KeyValuePair<string, long[]> pair in loaded)
                        _restoredTrafficUsage[pair.Key] = pair.Value;
                    ServiceLog.Write("Restored cumulative traffic counters for " +
                        _restoredTrafficUsage.Count + " client address(es).");
                }
            }
            catch (Exception ex)
            {
                ServiceLog.Write("Could not restore prior traffic counters: " + ex.Message);
            }
        }

        private void RestoreTrafficCountersIfAvailable(PC device)
        {
            if (device == null || device.ip == null)
                return;

            string address = device.ip.ToString();
            long[] saved;
            if (!_restoredTrafficUsage.TryGetValue(address, out saved))
                return;

            long currentDownload = Interlocked.Read(ref device.totalPacketReceivedBytes);
            long currentUpload = Interlocked.Read(ref device.totalPacketSentBytes);
            if (currentDownload < saved[0])
                Interlocked.Exchange(ref device.totalPacketReceivedBytes, saved[0]);
            if (currentUpload < saved[1])
                Interlocked.Exchange(ref device.totalPacketSentBytes, saved[1]);
        }

        internal void Tick()
        {
            if (_disposed)
                return;

            DateTime now = DateTime.UtcNow;
            WriteTrafficUsageSnapshot(now);
            if (now >= _nextNetworkValidationUtc)
            {
                NetworkInterface adapter = NetworkInterface.GetAllNetworkInterfaces()
                    .FirstOrDefault(x => string.Equals(x.Id, _configuration.AdapterId, StringComparison.OrdinalIgnoreCase));
                if (adapter == null || adapter.OperationalStatus != OperationalStatus.Up)
                    throw new InvalidOperationException("The selected network adapter disconnected.");
                ValidateExpectedNetwork(adapter, _configuration);
                _nextNetworkValidationUtc = now.AddSeconds(10);
            }

            // Continue to sweep for silent clients while also learning passive
            // ARP requests/replies from devices as they appear on the LAN.
            if (now >= _nextDiscoveryUtc)
            {
                _nextDiscoveryUtc = now.AddSeconds(60);
                int discovery = _arp.startArpDiscovery();
                if (discovery != 0)
                    ServiceLog.Write("Periodic ARP discovery could not start. Error code: " + discovery);
            }

            if (now < _nextSpoofUtc)
                return;

            _nextSpoofUtc = now.AddSeconds(4);
            PC gateway = _devices.getRouter();
            if (gateway == null)
                throw new InvalidOperationException("The gateway disappeared from ARP discovery.");

            ArrayList snapshot;
            lock (_devices.pclist.SyncRoot)
                snapshot = new ArrayList(_devices.pclist);

            foreach (object item in snapshot)
            {
                PC device = item as PC;
                if (device == null || device.isGateway || device.isLocalPc || device.ip == null)
                    continue;

                string address = device.ip.ToString();
                RestoreTrafficCountersIfAvailable(device);
                bool explicitlyAllowed = _configuration.AllowedDeviceIPv4.Contains(address);
                if (explicitlyAllowed)
                {
                    _automaticallyBlockedAddresses.Remove(address);
                }
                else if (_configuration.AutoBlockNewDevices &&
                    !_configuration.BlockedIPv4.Contains(address) &&
                    _automaticallyBlockedAddresses.Add(address))
                {
                    ServiceLog.Write("Auto-blocked newly detected client " + address + ".");
                }

                bool blocked = _configuration.BlockedIPv4.Contains(address) ||
                    _automaticallyBlockedAddresses.Contains(address);

                DeviceRateLimit rateLimit;
                bool hasRateLimit = _configuration.RateLimitsIPv4.TryGetValue(address, out rateLimit);
                device.SetRateCaps(
                    hasRateLimit ? rateLimit.DownloadKbps * 1024 : 0,
                    hasRateLimit ? rateLimit.UploadKbps * 1024 : 0);

                lock (device)
                    device.redirect = !blocked;

                // Blocking and bandwidth caps both require interception, so they
                // override a per-device Spoof exemption.
                bool shouldSpoof = blocked || hasRateLimit ||
                    _configuration.AllowlistEnabled ||
                    !_configuration.NoSpoofIPv4.Contains(address);

                if (shouldSpoof)
                {
                    if (_arp.TrySpoof(device.ip, gateway.ip))
                    {
                        _currentlySpoofed.Add(address);
                        _nextMacRefreshUtc.Remove(address);
                    }
                    else
                    {
                        _currentlySpoofed.Remove(address);

                        DateTime retryAt;
                        if (!_nextMacRefreshUtc.TryGetValue(address, out retryAt) ||
                            now >= retryAt)
                        {
                            // A phone can retain its IP while its randomized MAC
                            // changes, and ARP may not have refreshed our cache yet.
                            // Ask for a new mapping and retry enforcement on the
                            // next sweep instead of silently treating this as blocked.
                            _arp.FindMac(address);
                            _nextMacRefreshUtc[address] = now.AddSeconds(15);

                            if (now >= _nextGatewayMacRefreshUtc)
                            {
                                _arp.FindMac(gateway.ip.ToString());
                                _nextGatewayMacRefreshUtc = now.AddSeconds(15);
                            }

                            ServiceLog.Write("ARP enforcement pending fresh MAC mapping for client " +
                                address + (blocked ? " (blocked / No Internet)." : "."));
                        }
                    }
                }
                else
                {
                    _nextMacRefreshUtc.Remove(address);
                    if (_currentlySpoofed.Remove(address))
                        _arp.UnSpoof(device.ip, gateway.ip);
                }
            }
        }

        private void WriteTrafficUsageSnapshot(DateTime now)
        {
            if (now < _nextUsageSnapshotUtc)
                return;

            _nextUsageSnapshotUtc = now.AddSeconds(1);
            try
            {
                ArrayList snapshot;
                lock (_devices.pclist.SyncRoot)
                    snapshot = new ArrayList(_devices.pclist);

                List<string> lines = new List<string>();
                HashSet<string> writtenAddresses =
                    new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                lines.Add("NetworkKey=" + _configuration.NetworkKey);
                lines.Add("UpdatedUtc=" + now.ToString("o", CultureInfo.InvariantCulture));
                foreach (object item in snapshot)
                {
                    PC device = item as PC;
                    if (device == null || device.ip == null ||
                        device.isGateway || device.isLocalPc)
                        continue;

                    string address = device.ip.ToString();
                    RestoreTrafficCountersIfAvailable(device);
                    long downloadBytes = Interlocked.Read(ref device.totalPacketReceivedBytes);
                    long uploadBytes = Interlocked.Read(ref device.totalPacketSentBytes);
                    _restoredTrafficUsage[address] = new long[] { downloadBytes, uploadBytes };
                    writtenAddresses.Add(address);
                    lines.Add(address + "=" +
                        downloadBytes.ToString(CultureInfo.InvariantCulture) + "," +
                        uploadBytes.ToString(CultureInfo.InvariantCulture));
                }

                // Keep totals for devices that are temporarily offline so their
                // lifetime usage is not lost when the service rewrites the snapshot.
                foreach (KeyValuePair<string, long[]> pair in _restoredTrafficUsage)
                {
                    if (writtenAddresses.Contains(pair.Key))
                        continue;

                    lines.Add(pair.Key + "=" +
                        pair.Value[0].ToString(CultureInfo.InvariantCulture) + "," +
                        pair.Value[1].ToString(CultureInfo.InvariantCulture));
                }

                string directory = Path.GetDirectoryName(EngineConfiguration.TrafficUsagePath);
                Directory.CreateDirectory(directory);
                string temporary = EngineConfiguration.TrafficUsagePath + ".tmp";
                File.WriteAllLines(temporary, lines.ToArray());
                if (File.Exists(EngineConfiguration.TrafficUsagePath))
                    File.Replace(temporary, EngineConfiguration.TrafficUsagePath, null);
                else
                    File.Move(temporary, EngineConfiguration.TrafficUsagePath);
            }
            catch (Exception ex)
            {
                ServiceLog.Write("Could not publish traffic usage snapshot: " + ex.Message);
            }
        }

        public void Dispose()
        {
            if (_disposed)
                return;

            _disposed = true;
            try
            {
                _arp.Dispose();
            }
            catch (Exception ex)
            {
                ServiceLog.Write("Engine cleanup error: " + ex.Message);
            }
            _devices.Dispose();
            ServiceLog.Write("Packet engine stopped and ARP cleanup requested.");
        }
    }

    internal sealed class KafiaNetSelfishNetWindowsService : ServiceBase
    {
        private readonly ManualResetEvent _stop = new ManualResetEvent(false);
        private Thread _worker;

        internal KafiaNetSelfishNetWindowsService()
        {
            ServiceName = "KafiaNetSelfishNetEngine";
            CanStop = true;
            CanShutdown = true;
            AutoLog = false;
        }

        protected override void OnStart(string[] args)
        {
            _stop.Reset();
            _worker = new Thread(WorkerLoop)
            {
                IsBackground = true,
                Name = "KafiaNet SelfishNet engine supervisor"
            };
            _worker.Start();
            ServiceLog.Write("Windows service started; waiting for saved engine configuration.");
        }

        protected override void OnStop()
        {
            _stop.Set();
            if (_worker != null)
                _worker.Join(TimeSpan.FromSeconds(15));
            ServiceLog.Write("Windows service stopped.");
        }

        protected override void OnShutdown()
        {
            OnStop();
            base.OnShutdown();
        }

        private void WorkerLoop()
        {
            NetworkEngine engine = null;
            string activeNetworkKey = null;
            string activePolicyKey = null;
            DateTime retryAfterUtc = DateTime.MinValue;

            while (!_stop.WaitOne(1000))
            {
                EngineConfiguration configuration;
                try
                {
                    configuration = EngineConfiguration.Load();
                }
                catch (Exception ex)
                {
                    ServiceLog.Write("Could not read engine configuration: " + ex.Message);
                    continue;
                }

                if (!configuration.Enabled)
                {
                    if (engine != null)
                    {
                        engine.Dispose();
                        engine = null;
                        activeNetworkKey = null;
                        activePolicyKey = null;
                    }
                    continue;
                }

                if (engine == null)
                {
                    if (DateTime.UtcNow < retryAfterUtc)
                        continue;

                    try
                    {
                        engine = NetworkEngine.Start(configuration, _stop);
                        activeNetworkKey = configuration.NetworkKey;
                        activePolicyKey = configuration.PolicyKey;
                    }
                    catch (OperationCanceledException)
                    {
                        break;
                    }
                    catch (Exception ex)
                    {
                        ServiceLog.Write("Engine start failed; retrying safely: " + ex.Message);
                        retryAfterUtc = DateTime.UtcNow.AddSeconds(10);
                    }
                    continue;
                }

                try
                {
                    if (!string.Equals(activeNetworkKey, configuration.NetworkKey, StringComparison.Ordinal))
                        throw new InvalidOperationException("The network adapter or gateway configuration changed.");

                    if (!string.Equals(activePolicyKey, configuration.PolicyKey, StringComparison.Ordinal))
                    {
                        engine.UpdateConfiguration(configuration);
                        activePolicyKey = configuration.PolicyKey;
                    }

                    engine.Tick();
                }
                catch (Exception ex)
                {
                    ServiceLog.Write("Engine stopped after a safety or runtime error: " + ex.Message);
                    engine.Dispose();
                    engine = null;
                    activeNetworkKey = null;
                    activePolicyKey = null;
                    retryAfterUtc = DateTime.UtcNow.AddSeconds(10);
                }
            }

            if (engine != null)
                engine.Dispose();
        }
    }

    internal static class Program
    {
        private static void Main()
        {
            ServiceBase.Run(new KafiaNetSelfishNetWindowsService());
        }
    }
}
