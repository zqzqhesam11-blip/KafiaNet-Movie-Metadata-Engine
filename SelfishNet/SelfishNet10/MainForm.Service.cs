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

                List<string> blocked = new List<string>();
                List<string> noSpoof = new List<string>();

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

                        if (node.Cells[7].Value != null && Convert.ToBoolean(node.Cells[7].Value))
                            blocked.Add(address.ToString());

                        // The original grid defaults Spoof to checked. Store only exceptions.
                        if (node.Cells[8].Value != null && !Convert.ToBoolean(node.Cells[8].Value))
                            noSpoof.Add(address.ToString());
                    }
                }

                blocked.Sort(StringComparer.Ordinal);
                noSpoof.Sort(StringComparer.Ordinal);

                List<string> lines = new List<string>();
                lines.Add("Enabled=" + (enabled ? "1" : "0"));
                lines.Add("AdapterId=" + nicNet.Id);
                lines.Add("LocalIPv4=" + new IPAddress(cArp.localIP));
                lines.Add("GatewayIPv4=" + new IPAddress(cArp.routerIP));
                lines.Add("AllowlistEnabled=" + (IsAllowlistModeEnabled ? "1" : "0"));

                List<string> allowed = new List<string>(allowedIpv4);
                allowed.Sort(StringComparer.Ordinal);
                lines.Add("AllowedIPv4=" + string.Join(";", allowed.ToArray()));
                lines.Add("BlockedIPv4=" + string.Join(";", blocked.ToArray()));
                lines.Add("NoSpoofIPv4=" + string.Join(";", noSpoof.ToArray()));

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
        }
    }
}
