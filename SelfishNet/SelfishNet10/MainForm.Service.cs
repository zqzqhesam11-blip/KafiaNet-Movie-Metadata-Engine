using System;
using System.Collections.Generic;
using System.IO;
using System.Globalization;
using System.Net;
using System.ServiceProcess;
using System.Text;
using System.Windows.Forms;

namespace SelfishNet
{
    public partial class MainForm
    {
        private bool _loadingServiceDeviceState;
        private readonly Dictionary<string, long[]> _previousTrafficSnapshot =
            new Dictionary<string, long[]>(StringComparer.OrdinalIgnoreCase);
        private readonly Dictionary<string, long[]> _trafficUsageTotals =
            new Dictionary<string, long[]>(StringComparer.OrdinalIgnoreCase);
        private DateTime _previousTrafficSnapshotUtc = DateTime.MinValue;

        private string TrafficUsageSnapshotPath
        {
            get
            {
                return Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
                    "KafiaNet", "SelfishNet", "traffic-usage.csv");
            }
        }

        private static string FormatTrafficUsage(long bytes)
        {
            if (bytes < 0)
                bytes = 0;

            decimal amount = bytes;
            const decimal megabyte = 1024m * 1024m;
            const decimal gigabyte = 1024m * 1024m * 1024m;
            if (amount >= gigabyte)
                return (amount / gigabyte).ToString("0.00", CultureInfo.InvariantCulture) + " GB";
            if (amount >= megabyte)
                return (amount / megabyte).ToString("0.0", CultureInfo.InvariantCulture) + " MB";
            return (amount / 1024m).ToString("0", CultureInfo.InvariantCulture) + " KB";
        }

        private void RefreshTrafficUsageGrid()
        {
            if (deviceGrid == null || deviceGrid.IsDisposed)
                return;
            if (!File.Exists(TrafficUsageSnapshotPath))
            {
                RefreshTotalUsageView();
                return;
            }

            try
            {
                string[] lines = File.ReadAllLines(TrafficUsageSnapshotPath);
                Dictionary<string, long[]> current =
                    new Dictionary<string, long[]>(StringComparer.OrdinalIgnoreCase);
                DateTime sampleUtc = DateTime.MinValue;
                string snapshotNetworkKey = null;

                foreach (string line in lines)
                {
                    if (string.IsNullOrWhiteSpace(line))
                        continue;

                    int split = line.IndexOf('=');
                    if (split <= 0)
                        continue;

                    string key = line.Substring(0, split).Trim();
                    string value = line.Substring(split + 1).Trim();
                    if (string.Equals(key, "NetworkKey", StringComparison.OrdinalIgnoreCase))
                    {
                        snapshotNetworkKey = value;
                        continue;
                    }
                    if (string.Equals(key, "UpdatedUtc", StringComparison.OrdinalIgnoreCase))
                    {
                        DateTime parsedUtc;
                        if (DateTime.TryParse(value, CultureInfo.InvariantCulture,
                            DateTimeStyles.RoundtripKind, out parsedUtc))
                            sampleUtc = parsedUtc.ToUniversalTime();
                        continue;
                    }

                    string normalized;
                    if (!TryNormalizeIpv4(key, out normalized))
                        continue;

                    string[] counters = value.Split(',');
                    long downloadBytes;
                    long uploadBytes;
                    if (counters.Length != 2 ||
                        !long.TryParse(counters[0], NumberStyles.None, CultureInfo.InvariantCulture, out downloadBytes) ||
                        !long.TryParse(counters[1], NumberStyles.None, CultureInfo.InvariantCulture, out uploadBytes))
                        continue;

                    current[normalized] = new long[] {
                        Math.Max(0L, downloadBytes), Math.Max(0L, uploadBytes)
                    };
                }

                string selectedNetworkKey = cArp != null && nicNet != null &&
                    cArp.localIP != null && cArp.routerIP != null
                    ? nicNet.Id + "|" + new IPAddress(cArp.localIP).ToString() + "|" +
                        new IPAddress(cArp.routerIP).ToString()
                    : null;
                if (string.IsNullOrWhiteSpace(snapshotNetworkKey) ||
                    !string.Equals(snapshotNetworkKey, selectedNetworkKey, StringComparison.Ordinal))
                {
                    _trafficUsageTotals.Clear();
                    _previousTrafficSnapshot.Clear();
                    _previousTrafficSnapshotUtc = DateTime.MinValue;
                    RefreshTotalUsageView();
                    return;
                }

                if (sampleUtc == DateTime.MinValue)
                    return;

                double elapsedSeconds = _previousTrafficSnapshotUtc == DateTime.MinValue
                    ? 0d
                    : (sampleUtc - _previousTrafficSnapshotUtc).TotalSeconds;
                if (elapsedSeconds < 0d || elapsedSeconds > 30d)
                    elapsedSeconds = 0d;

                foreach (DataGridViewRow row in deviceGrid.Rows)
                {
                    if (row.IsNewRow || row.Cells[1].Value == null)
                        continue;

                    string address = row.Cells[1].Value.ToString();
                    long[] counters;
                    if (!current.TryGetValue(address, out counters))
                        counters = new long[] { 0L, 0L };

                    double downloadKbps = 0d;
                    double uploadKbps = 0d;
                    long[] previous;
                    if (elapsedSeconds > 0d &&
                        _previousTrafficSnapshot.TryGetValue(address, out previous))
                    {
                        long downloadDelta = counters[0] >= previous[0] ? counters[0] - previous[0] : 0L;
                        long uploadDelta = counters[1] >= previous[1] ? counters[1] - previous[1] : 0L;
                        downloadKbps = downloadDelta / 1024d / elapsedSeconds;
                        uploadKbps = uploadDelta / 1024d / elapsedSeconds;
                    }

                    row.Cells[3].Value = downloadKbps.ToString("0.0", CultureInfo.InvariantCulture);
                    row.Cells[4].Value = uploadKbps.ToString("0.0", CultureInfo.InvariantCulture);
                }

                _previousTrafficSnapshot.Clear();
                _trafficUsageTotals.Clear();
                foreach (KeyValuePair<string, long[]> pair in current)
                {
                    _previousTrafficSnapshot[pair.Key] = new long[] { pair.Value[0], pair.Value[1] };
                    _trafficUsageTotals[pair.Key] = new long[] { pair.Value[0], pair.Value[1] };
                }
                _previousTrafficSnapshotUtc = sampleUtc;
                RefreshTotalUsageView();
            }
            catch (IOException)
            {
                // A concurrent atomic snapshot replacement can briefly make the file unavailable.
            }
            catch (UnauthorizedAccessException)
            {
                // The engine service owns the snapshot; keep the UI responsive if access is restricted.
            }
        }

        private static long AddTrafficBytes(long left, long right)
        {
            if (left < 0L) left = 0L;
            if (right < 0L) right = 0L;
            return left > long.MaxValue - right ? long.MaxValue : left + right;
        }

        private void GetTrafficDeviceIdentity(string ipv4, out string deviceName, out string macAddress)
        {
            deviceName = BuildDeviceFallbackName(ipv4);
            macAddress = string.Empty;

            DataGridView[] grids = new DataGridView[] {
                deviceGrid, blockedDevicesGrid, noInternetDevicesGrid
            };
            foreach (DataGridView grid in grids)
            {
                if (grid == null || grid.IsDisposed)
                    continue;

                foreach (DataGridViewRow row in grid.Rows)
                {
                    if (row.IsNewRow || row.Cells.Count < 3 || row.Cells[1].Value == null ||
                        !string.Equals(row.Cells[1].Value.ToString(), ipv4, StringComparison.OrdinalIgnoreCase))
                        continue;

                    string foundName = Convert.ToString(row.Cells[0].Value);
                    string foundMac = Convert.ToString(row.Cells[2].Value);
                    if (!string.IsNullOrWhiteSpace(foundName))
                        deviceName = foundName;
                    if (!string.IsNullOrWhiteSpace(foundMac))
                        macAddress = foundMac;
                    return;
                }
            }

            if (pcs != null)
            {
                IPAddress parsed;
                if (IPAddress.TryParse(ipv4, out parsed))
                {
                    PC device = pcs.getPCFromIP(parsed.GetAddressBytes());
                    if (device != null)
                    {
                        string foundName = NormalizeDeviceDisplayName(device.name);
                        if (!string.IsNullOrWhiteSpace(foundName) &&
                            !string.Equals(foundName, "noname", StringComparison.OrdinalIgnoreCase))
                            deviceName = foundName;
                        if (device.mac != null &&
                            !device.mac.Equals(System.Net.NetworkInformation.PhysicalAddress.None))
                            macAddress = device.mac.ToString();
                    }
                }
            }
        }

        private void RefreshTotalUsageView()
        {
            if (totalUsageGrid == null || totalUsageGrid.IsDisposed)
                return;

            totalUsageGrid.Rows.Clear();
            List<KeyValuePair<string, long[]>> ordered =
                new List<KeyValuePair<string, long[]>>(_trafficUsageTotals);
            ordered.Sort(delegate(KeyValuePair<string, long[]> left,
                KeyValuePair<string, long[]> right)
            {
                long leftTotal = AddTrafficBytes(left.Value[0], left.Value[1]);
                long rightTotal = AddTrafficBytes(right.Value[0], right.Value[1]);
                return rightTotal.CompareTo(leftTotal);
            });

            long networkDownload = 0L;
            long networkUpload = 0L;
            foreach (KeyValuePair<string, long[]> pair in ordered)
            {
                long download = pair.Value.Length > 0 ? Math.Max(0L, pair.Value[0]) : 0L;
                long upload = pair.Value.Length > 1 ? Math.Max(0L, pair.Value[1]) : 0L;
                networkDownload = AddTrafficBytes(networkDownload, download);
                networkUpload = AddTrafficBytes(networkUpload, upload);

                string deviceName;
                string macAddress;
                GetTrafficDeviceIdentity(pair.Key, out deviceName, out macAddress);
                totalUsageGrid.Rows.Add(
                    deviceName,
                    pair.Key,
                    macAddress,
                    FormatTrafficUsage(download),
                    FormatTrafficUsage(upload),
                    FormatTrafficUsage(AddTrafficBytes(download, upload)));
            }

            long networkTotal = AddTrafficBytes(networkDownload, networkUpload);
            if (totalUsageSummaryLabel != null)
            {
                totalUsageSummaryLabel.Text =
                    "All devices  |  Download: " + FormatTrafficUsage(networkDownload) +
                    "  |  Upload: " + FormatTrafficUsage(networkUpload) +
                    "  |  Total: " + FormatTrafficUsage(networkTotal);
            }
        }

        private void LoadDeviceManagementSettings()
        {
            blockedDeviceIPv4.Clear();
            noInternetDeviceIPv4.Clear();
            allowedDeviceIPv4.Clear();

            if (cArp == null || nicNet == null || cArp.localIP == null || cArp.routerIP == null)
            {
                deviceListsLoaded = false;
                return;
            }

            deviceListsLoaded = true;
            try
            {
                Dictionary<string, string> existing = ReadServiceConfiguration();
                string autoBlockSetting;
                autoBlockNewDevices = !existing.TryGetValue("AutoBlockNewDevices", out autoBlockSetting) ||
                    !string.Equals(autoBlockSetting, "0", StringComparison.Ordinal);
                if (autoBlockNewDevicesCheckBox != null)
                {
                    loadingAutoBlockSetting = true;
                    try { autoBlockNewDevicesCheckBox.Checked = autoBlockNewDevices; }
                    finally { loadingAutoBlockSetting = false; }
                }

                if (!IsServiceConfigurationForSelectedNetwork(existing))
                    return;

                blockedDeviceIPv4.UnionWith(ReadServiceAddressSet(existing, "BlockedIPv4", true));
                noInternetDeviceIPv4.UnionWith(ReadServiceAddressSet(existing, "NoInternetIPv4", true));
                allowedDeviceIPv4.UnionWith(ReadServiceAddressSet(existing, "AllowedDeviceIPv4", true));
                blockedDeviceIPv4.UnionWith(noInternetDeviceIPv4);
            }
            catch
            {
                // An unreadable previous policy starts with an empty, safe device list.
                blockedDeviceIPv4.Clear();
                noInternetDeviceIPv4.Clear();
            }
        }

        private void EnsureDeviceManagementSettingsLoaded()
        {
            if (!deviceListsLoaded && cArp != null && nicNet != null &&
                cArp.localIP != null && cArp.routerIP != null)
                LoadDeviceManagementSettings();
        }

        private readonly HashSet<string> blockedDeviceIPv4 = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        private readonly HashSet<string> noInternetDeviceIPv4 = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        private readonly HashSet<string> allowedDeviceIPv4 = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        private bool autoBlockNewDevices = true;
        private bool deviceListsLoaded;


        private string ServiceConfigurationPath
        {
            get
            {
                return Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
                    "KafiaNet", "SelfishNet", "engine.cfg");
            }
        }

        private Dictionary<string, string> ReadServiceConfiguration()
        {
            Dictionary<string, string> values =
                new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);

            if (!File.Exists(ServiceConfigurationPath))
                return values;

            foreach (string raw in File.ReadAllLines(ServiceConfigurationPath))
            {
                if (string.IsNullOrWhiteSpace(raw))
                    continue;

                int split = raw.IndexOf('=');
                if (split <= 0)
                    continue;

                values[raw.Substring(0, split).Trim()] = raw.Substring(split + 1).Trim();
            }

            return values;
        }

        private HashSet<string> ReadServiceAddressSet(Dictionary<string, string> values, string key, bool preserve)
        {
            HashSet<string> result = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            string serialized;
            if (!preserve || !values.TryGetValue(key, out serialized) || string.IsNullOrWhiteSpace(serialized))
                return result;

            foreach (string raw in serialized.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
            {
                string normalized;
                if (TryNormalizeIpv4(raw.Trim(), out normalized))
                    result.Add(normalized);
            }
            return result;
        }

        private Dictionary<string, int[]> ReadServiceRateLimits(
            Dictionary<string, string> values,
            bool preserve)
        {
            Dictionary<string, int[]> result =
                new Dictionary<string, int[]>(StringComparer.OrdinalIgnoreCase);
            string serialized;
            if (!preserve || !values.TryGetValue("RateLimitsIPv4", out serialized) ||
                string.IsNullOrWhiteSpace(serialized))
                return result;

            foreach (string entry in serialized.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
            {
                string[] fields = entry.Split(':');
                string normalized;
                int downloadKbps;
                int uploadKbps;
                if (fields.Length != 3 || !TryNormalizeIpv4(fields[0], out normalized) ||
                    !int.TryParse(fields[1], NumberStyles.None, CultureInfo.InvariantCulture, out downloadKbps) ||
                    !int.TryParse(fields[2], NumberStyles.None, CultureInfo.InvariantCulture, out uploadKbps) ||
                    downloadKbps < 0 || downloadKbps > 10000 ||
                    uploadKbps < 0 || uploadKbps > 10000 ||
                    (downloadKbps == 0 && uploadKbps == 0))
                    continue;
                result[normalized] = new int[] { downloadKbps, uploadKbps };
            }
            return result;
        }

        private static int GetRateLimitKbps(object value)
        {
            if (value == null)
                return 0;
            decimal numeric;
            try { numeric = Convert.ToDecimal(value, CultureInfo.InvariantCulture); }
            catch { return 0; }
            if (numeric <= 0)
                return 0;
            if (numeric >= 10000)
                return 10000;
            return decimal.ToInt32(decimal.Truncate(numeric));
        }

        private void RestoreServiceDeviceState(DataGridViewRow node, PC device)
        {
            if (node == null || (device != null && (device.isGateway || device.isLocalPc)))
                return;

            string address = node.Cells[1].Value == null ? null : node.Cells[1].Value.ToString();
            if (string.IsNullOrWhiteSpace(address))
                return;

            try
            {
                Dictionary<string, string> existing = ReadServiceConfiguration();
                if (!IsServiceConfigurationForSelectedNetwork(existing))
                    return;

                HashSet<string> blocked = ReadServiceAddressSet(existing, "BlockedIPv4", true);
                HashSet<string> noSpoof = ReadServiceAddressSet(existing, "NoSpoofIPv4", true);
                Dictionary<string, int[]> rateLimits = ReadServiceRateLimits(existing, true);
                int[] rate;
                int downloadKbps = rateLimits.TryGetValue(address, out rate) ? rate[0] : 0;
                int uploadKbps = rateLimits.TryGetValue(address, out rate) ? rate[1] : 0;

                _loadingServiceDeviceState = true;
                node.Cells[5].Value = downloadKbps;
                node.Cells[6].Value = uploadKbps;
                node.Cells[7].Value = blocked.Contains(address);
                node.Cells[8].Value = !noSpoof.Contains(address);
                if (device != null)
                    device.SetRateCaps(downloadKbps * 1024, uploadKbps * 1024);
            }
            catch
            {
                // Keep the original grid defaults when a prior per-device state cannot be read.
            }
            finally
            {
                _loadingServiceDeviceState = false;
            }
        }

        private bool IsServiceConfigurationForSelectedNetwork(Dictionary<string, string> values)
        {
            string adapterId;
            string localIp;
            string gatewayIp;

            return cArp != null && nicNet != null &&
                values.TryGetValue("AdapterId", out adapterId) &&
                values.TryGetValue("LocalIPv4", out localIp) &&
                values.TryGetValue("GatewayIPv4", out gatewayIp) &&
                string.Equals(adapterId, nicNet.Id, StringComparison.OrdinalIgnoreCase) &&
                string.Equals(localIp, new IPAddress(cArp.localIP).ToString(), StringComparison.Ordinal) &&
                cArp.routerIP != null &&
                string.Equals(gatewayIp, new IPAddress(cArp.routerIP).ToString(), StringComparison.Ordinal);
        }

        private bool IsServiceEnforcementConfigured()
        {
            try
            {
                Dictionary<string, string> values = ReadServiceConfiguration();
                string enabled;
                return IsServiceConfigurationForSelectedNetwork(values) &&
                    values.TryGetValue("Enabled", out enabled) && enabled == "1";
            }
            catch
            {
                return false;
            }
        }

        private bool PublishServiceConfiguration(bool? enforcementEnabled = null)
        {
            if (cArp == null || nicNet == null || cArp.localIP == null || cArp.routerIP == null)
                return false;

            try
            {
                EnsureDeviceManagementSettingsLoaded();
                Dictionary<string, string> existing = ReadServiceConfiguration();
                bool sameNetwork = IsServiceConfigurationForSelectedNetwork(existing);
                bool enabled = enforcementEnabled.HasValue
                    ? enforcementEnabled.Value
                    : (sameNetwork && existing.ContainsKey("Enabled") && existing["Enabled"] == "1");

                HashSet<string> blocked = new HashSet<string>(blockedDeviceIPv4, StringComparer.OrdinalIgnoreCase);
                HashSet<string> permanent = new HashSet<string>(noInternetDeviceIPv4, StringComparer.OrdinalIgnoreCase);
                HashSet<string> allowed = new HashSet<string>(allowedDeviceIPv4, StringComparer.OrdinalIgnoreCase);
                blocked.UnionWith(permanent);

                // Keep the original "do not spoof" exceptions without mixing them
                // with the two user-facing blocked-device categories.
                HashSet<string> noSpoof = ReadServiceAddressSet(existing, "NoSpoofIPv4", sameNetwork);
                Dictionary<string, int[]> rateLimits = ReadServiceRateLimits(existing, sameNetwork);
                if (deviceGrid != null && deviceGrid.Rows.Count > 0)
                {
                    foreach (DataGridViewRow node in deviceGrid.Rows)
                    {
                        if (node.Cells[1].Value == null)
                            continue;

                        IPAddress address;
                        if (!IPAddress.TryParse(node.Cells[1].Value.ToString(), out address) ||
                            address.AddressFamily != System.Net.Sockets.AddressFamily.InterNetwork)
                            continue;

                        string normalized = address.ToString();
                        string localAddress = new IPAddress(cArp.localIP).ToString();
                        string gatewayAddress = new IPAddress(cArp.routerIP).ToString();
                        if (string.Equals(normalized, localAddress, StringComparison.Ordinal) ||
                            string.Equals(normalized, gatewayAddress, StringComparison.Ordinal))
                            continue;

                        // The real Block checkbox (column 7) is part of the
                        // service policy, not merely a local PC.redirect flag.
                        bool blockFromGrid = node.Cells[7].Value != null &&
                            Convert.ToBoolean(node.Cells[7].Value);
                        if (blockFromGrid)
                        {
                            blocked.Add(normalized);
                            allowed.Remove(normalized);
                        }
                        else if (!permanent.Contains(normalized))
                        {
                            blocked.Remove(normalized);
                        }

                        int downloadKbps = GetRateLimitKbps(node.Cells[5].Value);
                        int uploadKbps = GetRateLimitKbps(node.Cells[6].Value);
                        if (downloadKbps == 0 && uploadKbps == 0)
                            rateLimits.Remove(normalized);
                        else
                            rateLimits[normalized] = new int[] { downloadKbps, uploadKbps };

                        noSpoof.Remove(normalized);
                        // The visible Spoof checkbox remains an advanced per-device exception.
                        if (node.Cells[8].Value != null && !Convert.ToBoolean(node.Cells[8].Value))
                            noSpoof.Add(normalized);
                    }
                }

                List<string> blockedSorted = new List<string>(blocked);
                List<string> permanentSorted = new List<string>(permanent);
                List<string> allowedSorted = new List<string>(allowed);
                List<string> noSpoofSorted = new List<string>(noSpoof);
                List<string> rateLimitAddresses = new List<string>(rateLimits.Keys);
                List<string> rateLimitEntries = new List<string>();
                blockedSorted.Sort(StringComparer.Ordinal);
                permanentSorted.Sort(StringComparer.Ordinal);
                allowedSorted.Sort(StringComparer.Ordinal);
                noSpoofSorted.Sort(StringComparer.Ordinal);
                rateLimitAddresses.Sort(StringComparer.Ordinal);
                foreach (string address in rateLimitAddresses)
                {
                    int[] rate = rateLimits[address];
                    rateLimitEntries.Add(address + ":" +
                        rate[0].ToString(CultureInfo.InvariantCulture) + ":" +
                        rate[1].ToString(CultureInfo.InvariantCulture));
                }

                List<string> lines = new List<string>();
                lines.Add("Enabled=" + (enabled ? "1" : "0"));
                lines.Add("AdapterId=" + nicNet.Id);
                lines.Add("LocalIPv4=" + new IPAddress(cArp.localIP));
                lines.Add("GatewayIPv4=" + new IPAddress(cArp.routerIP));
                lines.Add("AllowlistEnabled=0");
                lines.Add("AllowedIPv4=");
                lines.Add("AutoBlockNewDevices=" + (autoBlockNewDevices ? "1" : "0"));
                lines.Add("AllowedDeviceIPv4=" + string.Join(";", allowedSorted.ToArray()));
                lines.Add("BlockedIPv4=" + string.Join(";", blockedSorted.ToArray()));
                lines.Add("NoInternetIPv4=" + string.Join(";", permanentSorted.ToArray()));
                lines.Add("NoSpoofIPv4=" + string.Join(";", noSpoofSorted.ToArray()));
                lines.Add("RateLimitsIPv4=" + string.Join(";", rateLimitEntries.ToArray()));

                string directory = Path.GetDirectoryName(ServiceConfigurationPath);
                Directory.CreateDirectory(directory);
                string temporary = ServiceConfigurationPath + ".tmp";
                File.WriteAllLines(temporary, lines.ToArray(), Encoding.ASCII);

                if (File.Exists(ServiceConfigurationPath))
                    File.Replace(temporary, ServiceConfigurationPath, null);
                else
                    File.Move(temporary, ServiceConfigurationPath);

                blockedDeviceIPv4.Clear();
                blockedDeviceIPv4.UnionWith(blocked);
                allowedDeviceIPv4.Clear();
                allowedDeviceIPv4.UnionWith(allowed);
                noInternetDeviceIPv4.UnionWith(permanent);
                return true;
            }
            catch (Exception ex)
            {
                MessageBox.Show(this,
                    "Could not save the background network-engine settings:\r\n" + ex.Message,
                    "KafiaNet SelfishNet",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error);
                return false;
            }
        }

        private bool EnsureEngineServiceRunning()
        {
            try
            {
                using (ServiceController service = new ServiceController("KafiaNetSelfishNetEngine"))
                {
                    service.Refresh();
                    if (service.Status == ServiceControllerStatus.Stopped)
                        service.Start();

                    service.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(15));
                    return true;
                }
            }
            catch (Exception ex)
            {
                MessageBox.Show(this,
                    "The KafiaNet background engine service is not installed or could not start.\r\n" +
                    "Repair or reinstall KafiaNet SelfishNet, then try again.\r\n\r\n" + ex.Message,
                    "Background engine unavailable",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error);
                return false;
            }
        }

        private bool IsServiceBlockedAddress(string ipv4)
        {
            string normalized;
            if (!TryNormalizeIpv4(ipv4, out normalized))
                return false;

            EnsureDeviceManagementSettingsLoaded();
            return blockedDeviceIPv4.Contains(normalized) || noInternetDeviceIPv4.Contains(normalized);
        }

        private void UpdateBlockedDevicesButtonText()
        {
            EnsureDeviceManagementSettingsLoaded();
            int permanent = noInternetDeviceIPv4.Count;
            int ordinary = blockedDeviceIPv4.Count;
            foreach (string ipv4 in noInternetDeviceIPv4)
                ordinary -= blockedDeviceIPv4.Contains(ipv4) ? 1 : 0;

            if (showBlockedButton != null)
                showBlockedButton.Text = "Blocked (" + Math.Max(0, ordinary) + ")";
            if (showNoInternetButton != null)
                showNoInternetButton.Text = "No Internet (" + permanent + ")";
        }

        private int GetBlockedDeviceCountFromConfiguration()
        {
            EnsureDeviceManagementSettingsLoaded();
            int count = blockedDeviceIPv4.Count;
            foreach (string ipv4 in noInternetDeviceIPv4)
                if (blockedDeviceIPv4.Contains(ipv4))
                    count--;
            return Math.Max(0, count);
        }

        private void ShowBlockedDevicesWindow()
        {
            ShowDeviceView(1);
            UpdateBlockedDevicesButtonText();
        }

        private void RefreshBlockedDevicesWindow()
        {
            RefreshDeviceViews();
        }

        private void AllowDeviceFromBlockedWindow(string ipv4)
        {
            string normalized;
            if (!TryNormalizeIpv4(ipv4, out normalized))
                return;

            bool wasBlocked = blockedDeviceIPv4.Contains(normalized);
            bool wasPermanent = noInternetDeviceIPv4.Contains(normalized);
            bool wasAllowed = allowedDeviceIPv4.Contains(normalized);
            blockedDeviceIPv4.Remove(normalized);
            noInternetDeviceIPv4.Remove(normalized);
            allowedDeviceIPv4.Add(normalized);
            if (!PublishServiceConfiguration())
            {
                if (wasBlocked) blockedDeviceIPv4.Add(normalized);
                if (wasPermanent) noInternetDeviceIPv4.Add(normalized);
                if (!wasAllowed) allowedDeviceIPv4.Remove(normalized);
                return;
            }

            RefreshDeviceViews();
            UpdateAllowlistStatus();
        }


        private void MoveDeviceToNoInternet(string ipv4)
        {
            string normalized;
            if (!TryNormalizeIpv4(ipv4, out normalized))
                return;

            bool wasBlocked = blockedDeviceIPv4.Contains(normalized);
            bool wasPermanent = noInternetDeviceIPv4.Contains(normalized);
            bool wasAllowed = allowedDeviceIPv4.Contains(normalized);
            allowedDeviceIPv4.Remove(normalized);
            blockedDeviceIPv4.Add(normalized);
            noInternetDeviceIPv4.Add(normalized);
            if (!PublishServiceConfiguration())
            {
                if (!wasBlocked) blockedDeviceIPv4.Remove(normalized);
                if (!wasPermanent) noInternetDeviceIPv4.Remove(normalized);
                if (wasAllowed) allowedDeviceIPv4.Add(normalized);
                return;
            }

            RefreshDeviceViews();
        }

        private void MoveDeviceToBlocked(string ipv4)
        {
            string normalized;
            if (!TryNormalizeIpv4(ipv4, out normalized))
                return;

            bool wasBlocked = blockedDeviceIPv4.Contains(normalized);
            bool wasPermanent = noInternetDeviceIPv4.Contains(normalized);
            bool wasAllowed = allowedDeviceIPv4.Contains(normalized);
            allowedDeviceIPv4.Remove(normalized);
            blockedDeviceIPv4.Add(normalized);
            noInternetDeviceIPv4.Remove(normalized);
            if (!PublishServiceConfiguration())
            {
                if (!wasBlocked) blockedDeviceIPv4.Remove(normalized);
                if (wasPermanent) noInternetDeviceIPv4.Add(normalized);
                if (wasAllowed) allowedDeviceIPv4.Add(normalized);
                return;
            }

            RefreshDeviceViews();
        }

        private void AllowDeviceFromNoInternet(string ipv4)
        {
            AllowDeviceFromBlockedWindow(ipv4);
        }

        private void RefreshDeviceViews()
        {
            EnsureDeviceManagementSettingsLoaded();
            if (blockedDevicesGrid == null || noInternetDevicesGrid == null)
                return;

            List<PC> snapshot = new List<PC>();
            if (pcs != null)
            {
                lock (pcs.pclist.SyncRoot)
                {
                    foreach (PC device in pcs.pclist)
                    {
                        if (device != null && device.ip != null && !device.isGateway && !device.isLocalPc)
                            snapshot.Add(device);
                    }
                }
            }

            Dictionary<string, PC> known = new Dictionary<string, PC>(StringComparer.OrdinalIgnoreCase);
            HashSet<string> visibleAllowedAddresses =
                new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            blockedDevicesGrid.Rows.Clear();
            noInternetDevicesGrid.Rows.Clear();

            foreach (PC device in snapshot)
            {
                string ipv4 = device.ip.ToString();
                known[ipv4] = device;
                if (IsServiceBlockedAddress(ipv4))
                {
                    RemoveAllowedDeviceRow(ipv4);
                }
                else
                {
                    visibleAllowedAddresses.Add(ipv4);
                    AddOrUpdateAllowedDeviceRow(device, ipv4);
                }
            }

            // Remove stale rows without recreating every visible row. Keeping the
            // existing row preserves bandwidth limits and live counters on routine
            // discovery refreshes.
            if (deviceGrid != null)
            {
                for (int index = deviceGrid.Rows.Count - 1; index >= 0; index--)
                {
                    object value = deviceGrid.Rows[index].Cells[1].Value;
                    string address = value == null ? null : value.ToString();
                    if (string.IsNullOrWhiteSpace(address) ||
                        !visibleAllowedAddresses.Contains(address))
                        deviceGrid.Rows.RemoveAt(index);
                }
            }

            HashSet<string> ordinaryBlocked = new HashSet<string>(blockedDeviceIPv4, StringComparer.OrdinalIgnoreCase);
            ordinaryBlocked.ExceptWith(noInternetDeviceIPv4);

            foreach (string ipv4 in ordinaryBlocked)
            {
                PC device;
                known.TryGetValue(ipv4, out device);
                if (device == null && pcs != null)
                    device = pcs.getPCFromIP(IPAddress.Parse(ipv4).GetAddressBytes());
                AddOrUpdateManagedDeviceRow(blockedDevicesGrid, device, ipv4, false);
            }

            foreach (string ipv4 in noInternetDeviceIPv4)
            {
                PC device;
                known.TryGetValue(ipv4, out device);
                if (device == null && pcs != null)
                    device = pcs.getPCFromIP(IPAddress.Parse(ipv4).GetAddressBytes());
                AddOrUpdateManagedDeviceRow(noInternetDevicesGrid, device, ipv4, true);
            }

            UpdateBlockedDevicesButtonText();
            RefreshTotalUsageView();
        }

        private void RestoreServiceButtonState()
        {
            bool enabled = IsServiceEnforcementConfigured();
            toolStripButton2.Checked = enabled;
            toolStripButton2.Enabled = !enabled;

            if (enabled)
                timerDiscovery.Start();
            else
                timerDiscovery.Stop();

            UpdateAllowlistStatus();
            UpdateBlockedDevicesButtonText();
        }
    }
}
