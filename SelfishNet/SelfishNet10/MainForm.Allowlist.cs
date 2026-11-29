using AdvancedDataGridView;
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Windows.Forms;

namespace SelfishNet
{
    public partial class MainForm
    {
        private readonly HashSet<string> allowedIpv4 = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        private Panel allowlistPanel;
        private CheckBox blockAllExceptAllowedCheckBox;
        private TextBox allowlistIpTextBox;
        private Button allowIpButton;
        private Button removeIpButton;
        private Button changePasswordButton;
        private Label allowlistStatusLabel;
        private ToolTip allowlistToolTip;
        private bool loadingAllowlistSettings;
        private TableLayoutPanel mainLayoutPanel;
        private ToolStripButton blockSelectedButton;
        private ToolStripButton showBlockedButton;
        private Panel titleBarPanel;
        private Label titleBarLabel;
        private FlowLayoutPanel titleBarButtons;
        private Button closeWindowButton;
        private Button minimizeWindowButton;
        private Button hideWindowButton;
        private BlockedDevicesForm blockedDevicesForm;

        private bool IsAllowlistModeEnabled
        {
            get { return blockAllExceptAllowedCheckBox != null && blockAllExceptAllowedCheckBox.Checked; }
        }

        private string AllowlistSettingsPath
        {
            get
            {
                return Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "KafiaNetSelfishNet",
                    "allowlist.txt");
            }
        }

        private void InitializeAllowlistControls()
        {
            titleBarPanel = new Panel();
            titleBarPanel.Dock = DockStyle.Fill;
            titleBarPanel.Margin = Padding.Empty;
            titleBarPanel.Padding = new Padding(8, 0, 4, 0);
            titleBarPanel.BackColor = SystemColors.ControlDark;

            titleBarLabel = new Label();
            titleBarLabel.Dock = DockStyle.Fill;
            titleBarLabel.Text = "KafiaNet SelfishNet v1.1.0";
            titleBarLabel.TextAlign = ContentAlignment.MiddleLeft;
            titleBarLabel.ForeColor = SystemColors.ControlText;
            titleBarLabel.Font = new Font(SystemFonts.DefaultFont, FontStyle.Bold);
            titleBarLabel.MouseDown += titleBar_MouseDown;

            titleBarButtons = new FlowLayoutPanel();
            titleBarButtons.Dock = DockStyle.Right;
            titleBarButtons.Width = 124;
            titleBarButtons.FlowDirection = FlowDirection.RightToLeft;
            titleBarButtons.WrapContents = false;
            titleBarButtons.Margin = Padding.Empty;
            titleBarButtons.Padding = Padding.Empty;

            closeWindowButton = new Button();
            closeWindowButton.Text = "×";
            closeWindowButton.Size = new Size(32, 28);
            closeWindowButton.Margin = new Padding(1);
            closeWindowButton.FlatStyle = FlatStyle.Flat;
            closeWindowButton.Click += closeWindowButton_Click;

            minimizeWindowButton = new Button();
            minimizeWindowButton.Text = "−";
            minimizeWindowButton.Size = new Size(32, 28);
            minimizeWindowButton.Margin = new Padding(1);
            minimizeWindowButton.FlatStyle = FlatStyle.Flat;
            minimizeWindowButton.Click += minimizeWindowButton_Click;

            hideWindowButton = new Button();
            hideWindowButton.Text = "Hide";
            hideWindowButton.Size = new Size(48, 28);
            hideWindowButton.Margin = new Padding(1);
            hideWindowButton.FlatStyle = FlatStyle.Flat;
            hideWindowButton.Click += hideWindowButton_Click;
            new ToolTip().SetToolTip(hideWindowButton,
                "Hide the application. Restore with Ctrl + Alt + Shift + F9 and enter the unlock password.");

            titleBarButtons.Controls.Add(closeWindowButton);
            titleBarButtons.Controls.Add(minimizeWindowButton);
            titleBarButtons.Controls.Add(hideWindowButton);
            titleBarPanel.Controls.Add(titleBarLabel);
            titleBarPanel.Controls.Add(titleBarButtons);
            titleBarPanel.MouseDown += titleBar_MouseDown;

            allowlistPanel = new Panel();
            allowlistPanel.Dock = DockStyle.Fill;
            allowlistPanel.Margin = Padding.Empty;
            allowlistPanel.Padding = new Padding(6);
            allowlistPanel.BackColor = SystemColors.Control;

            blockAllExceptAllowedCheckBox = new CheckBox();
            blockAllExceptAllowedCheckBox.AutoSize = true;
            blockAllExceptAllowedCheckBox.Location = new Point(8, 7);
            blockAllExceptAllowedCheckBox.Text = "Block all except allowed IPv4";
            blockAllExceptAllowedCheckBox.CheckedChanged += blockAllExceptAllowedCheckBox_CheckedChanged;

            allowlistIpTextBox = new TextBox();
            allowlistIpTextBox.Location = new Point(252, 5);
            allowlistIpTextBox.Size = new Size(155, 22);
            allowlistIpTextBox.Anchor = AnchorStyles.Top | AnchorStyles.Left;
            allowlistToolTip = new ToolTip(this.components);
            allowlistToolTip.SetToolTip(allowlistIpTextBox, "Enter an IPv4 address, for example 192.168.1.50");

            allowIpButton = new Button();
            allowIpButton.Location = new Point(414, 3);
            allowIpButton.Size = new Size(76, 26);
            allowIpButton.Text = "Allow IP";
            allowIpButton.Click += allowIpButton_Click;

            removeIpButton = new Button();
            removeIpButton.Location = new Point(496, 3);
            removeIpButton.Size = new Size(82, 26);
            removeIpButton.Text = "Remove IP";
            removeIpButton.Click += removeIpButton_Click;

            changePasswordButton = new Button();
            changePasswordButton.Location = new Point(584, 3);
            changePasswordButton.Size = new Size(105, 26);
            changePasswordButton.Anchor = AnchorStyles.Top | AnchorStyles.Right;
            changePasswordButton.Text = "Change password";
            changePasswordButton.Click += changePasswordButton_Click;

            allowlistStatusLabel = new Label();
            allowlistStatusLabel.Location = new Point(8, 35);
            allowlistStatusLabel.Size = new Size(675, 22);
            allowlistStatusLabel.Anchor = AnchorStyles.Top | AnchorStyles.Left | AnchorStyles.Right;
            allowlistStatusLabel.AutoEllipsis = true;
            allowlistStatusLabel.TextAlign = ContentAlignment.MiddleLeft;

            allowlistPanel.Controls.Add(blockAllExceptAllowedCheckBox);
            allowlistPanel.Controls.Add(allowlistIpTextBox);
            allowlistPanel.Controls.Add(allowIpButton);
            allowlistPanel.Controls.Add(removeIpButton);
            allowlistPanel.Controls.Add(changePasswordButton);
            allowlistPanel.Controls.Add(allowlistStatusLabel);

            blockSelectedButton = new ToolStripButton("Block selected");
            blockSelectedButton.DisplayStyle = ToolStripItemDisplayStyle.Text;
            blockSelectedButton.ToolTipText = "Move the selected allowed device to the blocked list";
            blockSelectedButton.Click += blockSelectedButton_Click;

            showBlockedButton = new ToolStripButton("Blocked (0)");
            showBlockedButton.DisplayStyle = ToolStripItemDisplayStyle.Text;
            showBlockedButton.Alignment = ToolStripItemAlignment.Right;
            showBlockedButton.ToolTipText = "Open the separate list of blocked devices";
            showBlockedButton.Click += showBlockedButton_Click;

            this.toolStrip1.Items.Add(new ToolStripSeparator());
            this.toolStrip1.Items.Add(blockSelectedButton);
            this.toolStrip1.Items.Add(showBlockedButton);

            this.ColBlock.Visible = false;
            this.ViewMenuBlock.Visible = false;
            this.treeGridView1.DataError += treeGridView1_DataError;

            this.Controls.Remove(this.toolStrip1);
            this.Controls.Remove(this.treeGridView1);

            mainLayoutPanel = new TableLayoutPanel();
            mainLayoutPanel.Dock = DockStyle.Fill;
            mainLayoutPanel.Margin = Padding.Empty;
            mainLayoutPanel.Padding = Padding.Empty;
            mainLayoutPanel.ColumnCount = 1;
            mainLayoutPanel.RowCount = 4;
            mainLayoutPanel.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
            mainLayoutPanel.RowStyles.Add(new RowStyle(SizeType.Absolute, 31F));
            mainLayoutPanel.RowStyles.Add(new RowStyle(SizeType.Absolute, 39F));
            mainLayoutPanel.RowStyles.Add(new RowStyle(SizeType.Absolute, 64F));
            mainLayoutPanel.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));

            this.toolStrip1.Dock = DockStyle.Fill;
            this.toolStrip1.Margin = Padding.Empty;
            allowlistPanel.Margin = Padding.Empty;
            this.treeGridView1.Dock = DockStyle.Fill;
            this.treeGridView1.Margin = Padding.Empty;

            mainLayoutPanel.Controls.Add(titleBarPanel, 0, 0);
            mainLayoutPanel.Controls.Add(this.toolStrip1, 0, 1);
            mainLayoutPanel.Controls.Add(allowlistPanel, 0, 2);
            mainLayoutPanel.Controls.Add(this.treeGridView1, 0, 3);
            this.Controls.Add(mainLayoutPanel);
            mainLayoutPanel.BringToFront();
        }

        private void LoadAllowlistSettings()
        {
            loadingAllowlistSettings = true;
            try
            {
                if (File.Exists(AllowlistSettingsPath))
                {
                    string[] lines = File.ReadAllLines(AllowlistSettingsPath);
                    foreach (string rawLine in lines)
                    {
                        string line = rawLine == null ? string.Empty : rawLine.Trim();
                        if (line.Length == 0)
                        {
                            continue;
                        }

                        if (line.StartsWith("Enabled=", StringComparison.OrdinalIgnoreCase))
                        {
                            blockAllExceptAllowedCheckBox.Checked =
                                line.Substring("Enabled=".Length) == "1";
                            continue;
                        }

                        string normalized;
                        if (TryNormalizeIpv4(line, out normalized))
                        {
                            allowedIpv4.Add(normalized);
                        }
                    }
                }
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, "Could not read the saved IPv4 allowlist: " + ex.Message,
                    "SelfishNet settings", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
            finally
            {
                loadingAllowlistSettings = false;
            }

            UpdateEngineAccessPolicy();
            UpdateAllowlistStatus();
        }

        private void SaveAllowlistSettings()
        {
            string path = AllowlistSettingsPath;
            string directory = Path.GetDirectoryName(path);
            string temporaryPath = path + ".tmp";

            try
            {
                Directory.CreateDirectory(directory);
                List<string> lines = new List<string>();
                lines.Add("Enabled=" + (IsAllowlistModeEnabled ? "1" : "0"));
                List<string> addresses = new List<string>(allowedIpv4);
                addresses.Sort(StringComparer.Ordinal);
                lines.AddRange(addresses);

                File.WriteAllLines(temporaryPath, lines.ToArray(), Encoding.ASCII);
                if (File.Exists(path))
                {
                    File.Replace(temporaryPath, path, null);
                }
                else
                {
                    File.Move(temporaryPath, path);
                }

                PublishServiceConfiguration();
            }
            catch (Exception ex)
            {
                try
                {
                    if (File.Exists(temporaryPath))
                    {
                        File.Delete(temporaryPath);
                    }
                }
                catch
                {
                }

                MessageBox.Show(this, "Could not save the IPv4 allowlist: " + ex.Message,
                    "SelfishNet settings", MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
        }

        private bool TryNormalizeIpv4(string input, out string normalized)
        {
            normalized = null;
            if (string.IsNullOrWhiteSpace(input))
            {
                return false;
            }

            IPAddress address;
            string trimmed = input.Trim();
            if (!IPAddress.TryParse(trimmed, out address) ||
                address.AddressFamily != AddressFamily.InterNetwork ||
                !string.Equals(address.ToString(), trimmed, StringComparison.Ordinal))
            {
                return false;
            }

            byte[] octets = address.GetAddressBytes();
            if (octets[0] == 0 || octets[0] >= 224 ||
                address.Equals(IPAddress.Any) ||
                address.Equals(IPAddress.Broadcast) ||
                IPAddress.IsLoopback(address))
            {
                return false;
            }

            normalized = address.ToString();
            return true;
        }

        private void allowIpButton_Click(object sender, EventArgs e)
        {
            string normalized;
            if (!TryNormalizeIpv4(allowlistIpTextBox.Text, out normalized))
            {
                MessageBox.Show(this, "Enter a valid unicast IPv4 address, for example 192.168.1.50.",
                    "Invalid IPv4 address", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                allowlistIpTextBox.Focus();
                return;
            }

            if (allowedIpv4.Add(normalized))
            {
                SaveAllowlistSettings();
                UpdateEngineAccessPolicy();
                if (IsAllowlistModeEnabled) ApplyAccessPolicyToKnownDevices();
            }

            // Treat the manual Allow IP action as a transfer back to the allowed list.
            AllowDeviceFromBlockedWindow(normalized);
            allowlistIpTextBox.Text = normalized;
            UpdateAllowlistStatus();
        }

        private void removeIpButton_Click(object sender, EventArgs e)
        {
            string normalized;
            if (!TryNormalizeIpv4(allowlistIpTextBox.Text, out normalized))
            {
                MessageBox.Show(this, "Enter the IPv4 address to remove from the list.",
                    "Invalid IPv4 address", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                allowlistIpTextBox.Focus();
                return;
            }

            if (IsAllowlistModeEnabled && allowedIpv4.Count == 1 && allowedIpv4.Contains(normalized))
            {
                MessageBox.Show(this,
                    "The background engine uses an empty allowlist as a safety stop. Add another allowed IPv4 address or turn off allowlist mode before removing the last address.",
                    "Keep at least one allowed IP", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            bool removed = allowedIpv4.Remove(normalized);
            if (removed)
            {
                SaveAllowlistSettings();
                UpdateEngineAccessPolicy();
                if (IsAllowlistModeEnabled)
                {
                    ApplyAccessPolicyToKnownDevices();
                    BlockAllowedDevice(normalized);
                }
            }

            UpdateAllowlistStatus();
        }

        private void blockAllExceptAllowedCheckBox_CheckedChanged(object sender, EventArgs e)
        {
            if (loadingAllowlistSettings)
            {
                return;
            }

            if (IsAllowlistModeEnabled && allowedIpv4.Count == 0)
            {
                MessageBox.Show(this,
                    "Add at least one allowed IPv4 address before enabling the allowlist. An empty list makes the background engine stop safely.",
                    "Empty IPv4 allowlist", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                loadingAllowlistSettings = true;
                blockAllExceptAllowedCheckBox.Checked = false;
                loadingAllowlistSettings = false;
            }

            SaveAllowlistSettings();
            UpdateEngineAccessPolicy();
            ApplyAccessPolicyToKnownDevices();
            UpdateAllowlistStatus();
        }

        private List<IPAddress> GetAllowedIpv4Addresses()
        {
            List<IPAddress> addresses = new List<IPAddress>();
            foreach (string value in allowedIpv4)
            {
                IPAddress address;
                if (IPAddress.TryParse(value, out address) &&
                    address.AddressFamily == AddressFamily.InterNetwork)
                {
                    addresses.Add(address);
                }
            }

            return addresses;
        }

        private void UpdateEngineAccessPolicy()
        {
            if (this.cArp != null)
            {
                this.cArp.SetAccessPolicy(IsAllowlistModeEnabled, GetAllowedIpv4Addresses());
            }
        }

        private void ApplyAccessPolicyToKnownDevices()
        {
            if (this.cArp == null || this.pcs == null || this.treeGridView1.Nodes.Count == 0)
            {
                return;
            }

            bool allowlistEnabled = IsAllowlistModeEnabled;
            UpdateEngineAccessPolicy();

            for (int index = 0; index < this.treeGridView1.Nodes[0].Nodes.Count; index++)
            {
                TreeGridNode node = this.treeGridView1.Nodes[0].Nodes[index];
                if (node.Cells[1].Value == null)
                {
                    continue;
                }

                IPAddress address;
                if (!IPAddress.TryParse(node.Cells[1].Value.ToString(), out address) ||
                    address.AddressFamily != AddressFamily.InterNetwork)
                {
                    continue;
                }

                PC device = this.pcs.getPCFromIP(address.GetAddressBytes());
                if (device == null || device.isLocalPc || device.isGateway)
                {
                    continue;
                }

                if (!allowlistEnabled)
                {
                    lock (device)
                    {
                        device.redirect = !Convert.ToBoolean(node.Cells[7].Value);
                    }
                }


            }

            // The service, not this UI process, applies the ARP spoof and forwarding policy.
            if (PublishServiceConfiguration())
                ReconcileDeviceWindows();
        }

        private void treeGridView1_DataError(object sender, DataGridViewDataErrorEventArgs e)
        {
            string detail = e.Exception == null ? "Unknown DataGridView error." : e.Exception.ToString();
            try
            {
                string directory = Path.GetDirectoryName(AllowlistSettingsPath);
                Directory.CreateDirectory(directory);
                string logPath = Path.Combine(directory, "datagrid-errors.log");
                File.AppendAllText(logPath,
                    DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") +
                    " | row=" + e.RowIndex +
                    " | column=" + e.ColumnIndex +
                    " | context=" + e.Context +
                    Environment.NewLine + detail + Environment.NewLine +
                    "----------------------------------------" + Environment.NewLine,
                    Encoding.UTF8);
            }
            catch
            {
            }

            if (allowlistStatusLabel != null)
            {
                allowlistStatusLabel.ForeColor = Color.DarkRed;
                allowlistStatusLabel.Text = "Grid data error at row " + e.RowIndex +
                    ", column " + e.ColumnIndex + ". Details saved to " +
                    AllowlistSettingsPath + ".";
            }

            // Keep the window usable; the complete exception is retained in the log.
            e.ThrowException = false;
        }
        private void UpdateAllowlistStatus()
        {
            if (allowlistStatusLabel == null)
            {
                return;
            }

            List<string> addresses = new List<string>(allowedIpv4);
            addresses.Sort(StringComparer.Ordinal);
            string addressText = addresses.Count == 0 ? "(empty)" : string.Join(", ", addresses.ToArray());

            string modeText;
            if (IsAllowlistModeEnabled)
            {
                modeText = this.toolStripButton2.Checked
                    ? "ENABLED: the background service is configured to pass only listed IPv4 clients; gateway and this PC are excluded"
                    : "ARMED: press Start to enable the background service allowlist";
                allowlistStatusLabel.ForeColor = this.toolStripButton2.Checked
                    ? Color.DarkGreen
                    : Color.DarkOrange;
            }
            else
            {
                modeText = "OFF: the original per-device Block checkboxes are in control";
                allowlistStatusLabel.ForeColor = SystemColors.ControlText;
            }

            allowlistStatusLabel.Text =
                "Allowed IPv4 (" + addresses.Count + "): " + addressText + "  |  " + modeText;
            allowlistToolTip.SetToolTip(allowlistStatusLabel, allowlistStatusLabel.Text);
        }
    }
}
