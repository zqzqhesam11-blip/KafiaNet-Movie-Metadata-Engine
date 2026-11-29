using AdvancedDataGridView;
using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using System.ServiceProcess;
using System.Text;
using System.Windows.Forms;

namespace SelfishNet
{
    public partial class MainForm
    {
        private bool _loadingServiceDeviceState;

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

        private void RestoreServiceDeviceState(TreeGridNode node, PC device)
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

                _loadingServiceDeviceState = true;
                node.Cells[7].Value = blocked.Contains(address);
                node.Cells[8].Value = !noSpoof.Contains(address);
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
                Dictionary<string, string> existing = ReadServiceConfiguration();
                bool enabled = enforcementEnabled.HasValue
                    ? enforcementEnabled.Value
                    : (IsServiceConfigurationForSelectedNetwork(existing) &&
                        existing.ContainsKey("Enabled") && existing["Enabled"] == "1");

                bool sameNetwork = IsServiceConfigurationForSelectedNetwork(existing);
                HashSet<string> blocked = ReadServiceAddressSet(existing, "BlockedIPv4", sameNetwork);
                HashSet<string> noSpoof = ReadServiceAddressSet(existing, "NoSpoofIPv4", sameNetwork);

                if (treeGridView1 != null && treeGridView1.Nodes.Count > 0)
                {
                    foreach (TreeGridNode node in treeGridView1.Nodes[0].Nodes)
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
                        // Replace settings only for devices currently visible in the grid.
                        blocked.Remove(normalized);
                        noSpoof.Remove(normalized);

                        if (node.Cells[7].Value != null && Convert.ToBoolean(node.Cells[7].Value))
                            blocked.Add(normalized);

                        // The original grid defaults Spoof to checked. Store only exceptions.
                        if (node.Cells[8].Value != null && !Convert.ToBoolean(node.Cells[8].Value))
                            noSpoof.Add(normalized);
                    }
                }

                List<string> blockedSorted = new List<string>(blocked);
                List<string> noSpoofSorted = new List<string>(noSpoof);
                blockedSorted.Sort(StringComparer.Ordinal);
                noSpoofSorted.Sort(StringComparer.Ordinal);

                List<string> lines = new List<string>();
                lines.Add("Enabled=" + (enabled ? "1" : "0"));
                lines.Add("AdapterId=" + nicNet.Id);
                lines.Add("LocalIPv4=" + new IPAddress(cArp.localIP));
                lines.Add("GatewayIPv4=" + new IPAddress(cArp.routerIP));
                lines.Add("AllowlistEnabled=" + (IsAllowlistModeEnabled ? "1" : "0"));

                List<string> allowed = new List<string>(allowedIpv4);
                allowed.Sort(StringComparer.Ordinal);
                lines.Add("AllowedIPv4=" + string.Join(";", allowed.ToArray()));
                lines.Add("BlockedIPv4=" + string.Join(";", blockedSorted.ToArray()));
                lines.Add("NoSpoofIPv4=" + string.Join(";", noSpoofSorted.ToArray()));

                string directory = Path.GetDirectoryName(ServiceConfigurationPath);
                Directory.CreateDirectory(directory);
                string temporary = ServiceConfigurationPath + ".tmp";
                File.WriteAllLines(temporary, lines.ToArray(), Encoding.ASCII);

                if (File.Exists(ServiceConfigurationPath))
                    File.Replace(temporary, ServiceConfigurationPath, null);
                else
                    File.Move(temporary, ServiceConfigurationPath);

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

            // In allowlist mode, membership in the allowlist is authoritative.
            // This mirrors CArp.ShouldForward and prevents stale per-device Block
            // records from hiding an address that the operator has just allowed.
            if (IsAllowlistModeEnabled)
                return !allowedIpv4.Contains(normalized);

            try
            {
                Dictionary<string, string> values = ReadServiceConfiguration();
                if (!IsServiceConfigurationForSelectedNetwork(values))
                    return false;

                HashSet<string> blocked = ReadServiceAddressSet(values, "BlockedIPv4", true);
                return blocked.Contains(normalized);
            }
            catch
            {
                // An unreadable service file must not hide clients in normal mode.
                return false;
            }
        }

        private void UpdateBlockedDevicesButtonText()
        {
            if (showBlockedButton == null)
                return;

            int count = blockedDevicesForm != null && !blockedDevicesForm.IsDisposed
                ? blockedDevicesForm.DeviceCount
                : GetBlockedDeviceCountFromConfiguration();
            showBlockedButton.Text = "Blocked (" + count + ")";
        }

        private int GetBlockedDeviceCountFromConfiguration()
        {
            try
            {
                if (IsAllowlistModeEnabled)
                {
                    HashSet<string> notAllowed = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    if (pcs != null)
                    {
                        lock (pcs.pclist.SyncRoot)
                        {
                            foreach (PC device in pcs.pclist)
                            {
                                if (device == null || device.ip == null || device.isGateway || device.isLocalPc)
                                    continue;

                                string ipv4 = device.ip.ToString();
                                if (!allowedIpv4.Contains(ipv4))
                                    notAllowed.Add(ipv4);
                            }
                        }
                    }
                    return notAllowed.Count;
                }

                Dictionary<string, string> values = ReadServiceConfiguration();
                if (!IsServiceConfigurationForSelectedNetwork(values))
                    return 0;

                return ReadServiceAddressSet(values, "BlockedIPv4", true).Count;
            }
            catch
            {
                return 0;
            }
        }

        private void ShowBlockedDevicesWindow()
        {
            if (blockedDevicesForm == null || blockedDevicesForm.IsDisposed)
            {
                blockedDevicesForm = new BlockedDevicesForm(AllowDeviceFromBlockedWindow);
                blockedDevicesForm.FormClosed += delegate { UpdateBlockedDevicesButtonText(); };
            }

            RefreshBlockedDevicesWindow();
            if (!blockedDevicesForm.Visible)
                blockedDevicesForm.Show(this);
            else
                blockedDevicesForm.Activate();

            blockedDevicesForm.BringToFront();
            UpdateBlockedDevicesButtonText();
        }

        private void RefreshBlockedDevicesWindow()
        {
            if (blockedDevicesForm == null || blockedDevicesForm.IsDisposed)
                return;

            Dictionary<string, string> values = ReadServiceConfiguration();
            bool sameNetwork = IsServiceConfigurationForSelectedNetwork(values);
            bool allowlistEnabled = IsAllowlistModeEnabled;
            if (!sameNetwork && !allowlistEnabled)
                return;

            HashSet<string> blocked = sameNetwork
                ? ReadServiceAddressSet(values, "BlockedIPv4", true)
                : new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            if (allowlistEnabled)
            {
                // Old per-device block records are ignored while allowlist mode is active.
                blocked.RemoveWhere(address => allowedIpv4.Contains(address));
            }

            if (pcs != null)
            {
                lock (pcs.pclist.SyncRoot)
                {
                    foreach (PC device in pcs.pclist)
                    {
                        if (device == null || device.ip == null || device.isGateway || device.isLocalPc)
                            continue;

                        string ipv4 = device.ip.ToString();
                        if (allowlistEnabled ? !allowedIpv4.Contains(ipv4) : blocked.Contains(ipv4))
                            blockedDevicesForm.AddOrUpdateDevice(device, ipv4);
                    }
                }
            }

            foreach (string ipv4 in blocked)
            {
                PC device = pcs == null ? null : pcs.getPCFromIP(IPAddress.Parse(ipv4).GetAddressBytes());
                blockedDevicesForm.AddOrUpdateDevice(device, ipv4);
            }

            UpdateBlockedDevicesButtonText();
        }

        private void AllowDeviceFromBlockedWindow(string ipv4)
        {
            string normalized;
            if (!TryNormalizeIpv4(ipv4, out normalized))
                return;

            PC device = null;
            if (pcs != null)
                device = pcs.getPCFromIP(IPAddress.Parse(normalized).GetAddressBytes());

            bool addedToAllowlist = false;
            if (IsAllowlistModeEnabled && allowedIpv4.Add(normalized))
            {
                addedToAllowlist = true;
                SaveAllowlistSettings();
                UpdateEngineAccessPolicy();
            }

            AddOrUpdateAllowedDeviceRow(device, normalized);
            if (!PublishServiceConfiguration())
            {
                RemoveAllowedDeviceRow(normalized);
                if (addedToAllowlist)
                {
                    allowedIpv4.Remove(normalized);
                    SaveAllowlistSettings();
                    UpdateEngineAccessPolicy();
                }
                return;
            }

            if (blockedDevicesForm != null && !blockedDevicesForm.IsDisposed)
                blockedDevicesForm.RemoveDevice(normalized);

            UpdateBlockedDevicesButtonText();
            UpdateAllowlistStatus();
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
