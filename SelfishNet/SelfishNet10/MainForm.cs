using PcapNet;
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.NetworkInformation;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

namespace SelfishNet
{
    public partial class MainForm : Form
    {
        public Driver driver;

        public PcList pcs;

        public CArp cArp;

        public CAdapter cAdapter;

        public byte[] routerIP;

        public object[] resolvState;

        public NetworkInterface nicNet;
        public static MainForm instance;

        public MainForm() : this(false)
        {
        }

        public MainForm(bool startHiddenOnLaunch)
        {
            this._startHiddenOnLaunch = startHiddenOnLaunch;
            this.InitializeComponent();
            this.InitializeAllowlistControls();
            this.LoadAllowlistSettings();
            //this.imageList1.ImageStream = (ImageListStreamer)componentResourceManager.GetObject("imageList1.ImageStream");
            //this.imageList1.Images.SetKeyName(0, "pc.png");
            //this.imageList1.Images.SetKeyName(1, "Vista-network_local.png");
            this.timerStatCount = 0;
            this.driver = new Driver();
            instance = this;
        }

        //private void ArpForm()
        //{
        //	IDisposable disposable = this.cArp;
        //	if (disposable != null)
        //	{
        //		disposable.Dispose();
        //	}
        //	IContainer container = this.components;
        //	if (container != null)
        //	{
        //		container.Dispose();
        //	}
        //}

        private static string NormalizeDeviceDisplayName(string name)
        {
            string value = (name ?? string.Empty).Trim();
            while (value.EndsWith(".", StringComparison.Ordinal))
                value = value.Substring(0, value.Length - 1).TrimEnd();

            while (value.EndsWith(".local", StringComparison.OrdinalIgnoreCase))
                value = value.Substring(0, value.Length - 6).TrimEnd();

            return value;
        }

        private static string BuildDeviceFallbackName(string ipv4)
        {
            return "Device (" + (ipv4 ?? "unknown IP") + ")";
        }

        private void AddPc(PC pc)
        {
            if (pc == null || pc.ip == null)
                return;

            if (pc.isGateway)
                return;

            if (pc.isLocalPc)
                return;

            string ipv4 = pc.ip.ToString();
            EnsureDeviceManagementSettingsLoaded();
            if (autoBlockNewDevices &&
                !allowedDeviceIPv4.Contains(ipv4) &&
                !blockedDeviceIPv4.Contains(ipv4) &&
                !noInternetDeviceIPv4.Contains(ipv4))
            {
                // Queue the policy even while the engine is stopped. It is enforced
                // by the service as soon as network control is started.
                if (blockedDeviceIPv4.Add(ipv4) && !PublishServiceConfiguration())
                    blockedDeviceIPv4.Remove(ipv4);
            }

            if (IsServiceBlockedAddress(ipv4))
            {
                RemoveAllowedDeviceRow(ipv4);
                RefreshDeviceViews();
                return;
            }

            AddOrUpdateAllowedDeviceRow(pc, ipv4);
            RefreshDeviceViews();
        }

        private DataGridViewRow FindAllowedDeviceRow(string ipv4)
        {
            if (deviceGrid == null)
                return null;

            foreach (DataGridViewRow node in deviceGrid.Rows)
            {
                object value = node.Cells[1].Value;
                if (value != null && string.Equals(
                    value.ToString(), ipv4, StringComparison.OrdinalIgnoreCase))
                    return node;
            }
            return null;
        }

        private void AddOrUpdateAllowedDeviceRow(PC device, string ipv4)
        {
            if (string.IsNullOrWhiteSpace(ipv4) || deviceGrid == null)
                return;

            DataGridViewRow node = FindAllowedDeviceRow(ipv4);
            bool isNewRow = node == null;
            string deviceName = NormalizeDeviceDisplayName(device == null ? null : device.name);
            if (deviceName.Length == 0 ||
                string.Equals(deviceName, "noname", StringComparison.OrdinalIgnoreCase))
                deviceName = BuildDeviceFallbackName(ipv4);
            string macAddress = device == null || device.mac == null ||
                device.mac.Equals(PhysicalAddress.None)
                ? ""
                : device.mac.ToString();

            if (node == null)
            {
                object[] values = new object[]
                {
                    deviceName, ipv4, macAddress, "0.0", "0.0", 0, 0, false, true
                };
                int rowIndex = deviceGrid.Rows.Add(values);
                node = deviceGrid.Rows[rowIndex];
                node.Cells[5].ReadOnly = false;
                node.Cells[6].ReadOnly = false;
            }
            else
            {
                if (!string.IsNullOrWhiteSpace(deviceName))
                    node.Cells[0].Value = deviceName;
                if (macAddress.Length > 0)
                    node.Cells[2].Value = macAddress;
            }

            // Restore saved caps and Block status only when a row is first created.
            // Rebuilding the list on each ARP refresh must not overwrite values being
            // edited or the live usage cells with an older configuration snapshot.
            if (isNewRow)
                RestoreServiceDeviceState(node, device);
            node.Cells[0].ToolTipText = deviceName;
            node.Cells[2].ToolTipText = macAddress;
        }

        private void RemoveAllowedDeviceRow(string ipv4)
        {
            if (deviceGrid == null)
                return;

            for (int index = 0; index < deviceGrid.Rows.Count; index++)
            {
                object value = deviceGrid.Rows[index].Cells[1].Value;
                if (value != null && string.Equals(
                    value.ToString(), ipv4, StringComparison.OrdinalIgnoreCase))
                {
                    deviceGrid.Rows.RemoveAt(index);
                    return;
                }
            }
        }

        private void MainForm_FormClosing(object sender, FormClosingEventArgs e)
        {
            bool operatingSystemShutdown =
                e.CloseReason == CloseReason.WindowsShutDown ||
                e.CloseReason == CloseReason.TaskManagerClosing;

            bool authorizedExit = true;
            if (!_allowExitWithoutConfiguredPassword && !operatingSystemShutdown)
            {
                // Application exit uses its own unlock credential. The fixed
                // No Internet password is only for entering that protected view.
                authorizedExit = ConfirmPassword("Enter the password to exit KafiaNet SelfishNet");
            }

            if (!authorizedExit)
            {
                e.Cancel = true;
                return;
            }

            if (!e.Cancel)
            {
                CleanupBeforeExit();
            }
        }

        private unsafe void MainForm_Load(object sender, EventArgs e)
        {
            if (!EnsurePasswordConfigured())
            {
                _allowExitWithoutConfiguredPassword = true;
                Close();
                return;
            }

            IntPtr hGlobalAnsi = Marshal.StringToHGlobalAnsi("npf");
            bool driverReady;
            try
            {
                driverReady = driver.openDeviceDriver((sbyte*)hGlobalAnsi) != null;
            }
            finally
            {
                Marshal.FreeHGlobal(hGlobalAnsi);
            }

            if (driverReady)
            {
                // Restore the last selected adapter, or ask for one if it is unavailable.
                if (!TryRestoreSavedAdapter())
                {
                    OpenAdapterSelector();
                }
            }
            else if (!File.Exists("license.txt"))
            {
                this.licenseAccepted();
            }
            else
            {
                CWizard cWizard = new CWizard();
                cWizard.Show(this);
                Decoder decoder = Encoding.UTF7.GetDecoder();
                using (FileStream fileStream = File.OpenRead("license.txt"))
                {
                    byte[] numArray = new byte[(int)fileStream.Length];
                    fileStream.Read(numArray, 0, numArray.Length);
                    char[] chrArray = new char[decoder.GetCharCount(numArray, 0, numArray.Length)];
                    decoder.GetChars(numArray, 0, numArray.Length, chrArray, 0);
                    cWizard.richTextBox1.Text = new string(chrArray);
                }
            }

            if (!UnlockHotkeyRegistered)
            {
                MessageBox.Show(this,
                    "The global shortcut Ctrl + Alt + Shift + F9 could not be registered. " +
                    "The application will remain visible so it cannot become inaccessible.",
                    "KafiaNet SelfishNet - Shortcut unavailable",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Warning);
            }
        }

        private void MainForm_Resize(object sender, EventArgs e)
        {
            // The regular title-bar minimize button keeps the window on the taskbar.
            // Full hiding is available only through the separate Hide toolbar button.
            if (base.WindowState == FormWindowState.Minimized)
                base.ShowInTaskbar = true;
        }

        // Do not synchronously wait for the UI thread from packet-discovery callbacks.
        // The caller may be a worker that previously held PcList.SyncRoot; the UI thread
        // can need that same lock while a timer refreshes the device table.
        private void PostToUiThread(Action action)
        {
            if (action == null || IsDisposed || Disposing || !IsHandleCreated)
                return;

            if (!InvokeRequired)
            {
                if (!IsDisposed && !Disposing)
                    action();
                return;
            }

            try
            {
                BeginInvoke((MethodInvoker)delegate
                {
                    if (!IsDisposed && !Disposing)
                        action();
                });
            }
            catch (ObjectDisposedException)
            {
                // The form was disposed between the lifecycle check and BeginInvoke.
            }
            catch (InvalidOperationException)
            {
                // The form handle was destroyed before the callback could be posted.
            }
        }

        private void CallbackOnNewPC(PC pc)
        {
            if (pc == null || pc.ip == null)
                return;

            PostToUiThread(delegate
            {
                AddPc(pc);
                ThreadPool.QueueUserWorkItem(delegate
                {
                    try
                    {
                        Dns.BeginGetHostEntry(pc.ip.ToString(), new AsyncCallback(this.EndResolvCallBack), pc);
                    }
                    catch
                    {
                        // Some devices do not provide a reverse-DNS record.
                    }
                });
            });
        }

        private void callbackOnPCRemove(PC pc)
        {
            if (pc == null || pc.ip == null)
                return;

            string ipv4 = pc.ip.ToString();
            PostToUiThread(delegate
            {
                RemoveAllowedDeviceRow(ipv4);
                RefreshDeviceViews();
            });
        }
        private void DownloadCapToolStripMenuItem_CheckStateChanged(object sender, EventArgs e)
        {
            this.ColDownCap.Visible = this.ViewMenuDownloadCap.Checked;
        }

        private void DownloadCapToolStripMenuItem_Click(object sender, EventArgs e)
        {
        }

        private void EndResolvCallBack(IAsyncResult re)
        {
            PC device = re.AsyncState as PC;
            if (device == null || device.ip == null)
                return;

            string hostName = null;
            try
            {
                hostName = Dns.EndGetHostEntry(re).HostName;
            }
            catch
            {
                // Phones and many consumer routers do not publish reverse-DNS records.
            }

            IPAddress parsed;
            if (string.IsNullOrWhiteSpace(hostName) || IPAddress.TryParse(hostName, out parsed))
                hostName = TryResolveNetBiosName(device.ip.ToString());

            hostName = NormalizeDeviceDisplayName(hostName);
            if (string.IsNullOrWhiteSpace(hostName) ||
                string.Equals(hostName, "noname", StringComparison.OrdinalIgnoreCase))
                hostName = BuildDeviceFallbackName(device.ip.ToString());

            device.name = hostName;
            updateTreeViewNameCallBack(device, hostName);
        }

        private string TryResolveNetBiosName(string ipv4)
        {
            try
            {
                ProcessStartInfo start = new ProcessStartInfo();
                start.FileName = "nbtstat.exe";
                start.Arguments = "-A " + ipv4;
                start.UseShellExecute = false;
                start.CreateNoWindow = true;
                start.RedirectStandardOutput = true;
                start.RedirectStandardError = true;

                using (Process process = Process.Start(start))
                {
                    if (process == null)
                        return null;

                    if (!process.WaitForExit(2500))
                    {
                        try { process.Kill(); }
                        catch { }
                        return null;
                    }

                    string output = process.StandardOutput.ReadToEnd();
                    Match match = Regex.Match(output,
                        @"^\s*(?<name>[^\r\n<]+?)\s+<00>\s+UNIQUE",
                        RegexOptions.Multiline | RegexOptions.IgnoreCase);
                    if (match.Success)
                        return match.Groups["name"].Value.Trim();
                }
            }
            catch
            {
                // NetBIOS name lookup is optional and must never block discovery.
            }
            return null;
        }

        public void licenseAccepted()
        {
            if (driver.create())
            {
                /* modopt(System.Runtime.CompilerServices.IsConst) */
                CAdapter cAdapter = new CAdapter();
                this.cAdapter = cAdapter;
                cAdapter.show(this);
            }
            else
            {
                MessageBox.Show("problem installing the drivers, do you have administrator privileges?");
                if (this != null)
                {
                    ((IDisposable)this).Dispose();
                }
            }
        }

        public void NicIsSelected(NetworkInterface nic)
        {
            IPAddress localIPv4;
            IPAddress gatewayIPv4;
            if (!CAdapter.TryGetIPv4NetworkDetails(nic, out localIPv4, out gatewayIPv4))
                throw new InvalidOperationException("The selected adapter is not active or has no usable IPv4 gateway.");

            PcList selectedPcs = new PcList();
            selectedPcs.SetCallBackOnNewPC(CallbackOnNewPC);
            selectedPcs.SetCallBackOnPCRemove(callbackOnPCRemove);

            CArp selectedArp = null;
            try
            {
                selectedArp = new CArp(nic, selectedPcs);
                if (selectedArp.localIP == null || selectedArp.netmask == null ||
                    selectedArp.routerIP == null || selectedArp.routerIP.Length != 4)
                    throw new InvalidOperationException("The selected adapter did not provide a complete IPv4 address, mask, and gateway.");

                pcs = selectedPcs;
                nicNet = nic;
                cArp = selectedArp;
                deviceListsLoaded = false;
                blockedDeviceIPv4.Clear();
                noInternetDeviceIPv4.Clear();
                UpdateEngineAccessPolicy();

                int listenerResult = selectedArp.startArpListener();
                if (listenerResult != 0)
                    throw new InvalidOperationException(
                        "The selected adapter could not open its ARP listener (code " +
                        listenerResult + "). Check Npcap and adapter permissions.");

                selectedArp.findMacRouter();

                PC localPc = new PC()
                {
                    ip = new IPAddress(selectedArp.localIP),
                    mac = new PhysicalAddress(selectedArp.localMAC),
                    CapDown = 0,
                    CapUp = 0,
                    isLocalPc = true,
                    name = "",
                    nbPacketReceivedSinceLastReset = 0,
                    nbPacketSentSinceLastReset = 0,
                    redirect = false,
                    timeSinceLastRarp = DateTime.Now,
                    totalPacketReceived = 0,
                    totalPacketSent = 0,
                    isGateway = false
                };
                selectedPcs.addPcToList(localPc);

                int discoveryResult = selectedArp.startArpDiscovery();
                if (discoveryResult != 0)
                    throw new InvalidOperationException(
                        "The selected adapter could not start IPv4 discovery (code " +
                        discoveryResult + ").");

                timer2.Interval = 5000;
                timer2.Start();
                timer1.Interval = 1000;
                timer1.Start();
                SaveSelectedAdapter(nic);
                PublishServiceConfiguration();
                RestoreServiceButtonState();
                if (_startHiddenOnLaunch && UnlockHotkeyRegistered)
                    BeginInvoke(new MethodInvoker(HideWindowSecurely));
            }
            catch
            {
                try { selectedArp?.Dispose(); }
                catch { }
                if (ReferenceEquals(cArp, selectedArp))
                    cArp = null;
                nicNet = null;
                pcs = null;
                timer2.Stop();
                throw;
            }
        }

        private void timer1_Tick(object sender, EventArgs e)
        {
            // Rates and lifetime usage are published by the same background service
            // that forwards client packets; the UI must not reset another PC list's counters.
            RefreshTrafficUsageGrid();
        }

        private void timer2_Tick(object sender, EventArgs e)
        {
            int num = 0;
            if (0 < this.deviceGrid.Rows.Count)
            {
                do
                {
                    IPAddress ipAddress = tools.getIpAddress(this.deviceGrid.Rows[num].Cells[1].Value.ToString());
                    PC pCFromIP = this.pcs.getPCFromIP(ipAddress.GetAddressBytes());
                    if (pCFromIP != null && !pCFromIP.isGateway && !pCFromIP.isLocalPc && DateTime.Now.Ticks - ((DateTime)pCFromIP.timeSinceLastRarp).Ticks > 3500000000L)
                    {
                        this.pcs.removePcFromList(pCFromIP);
                        num = 0;
                    }
                    num++;
                }
                while (num < this.deviceGrid.Rows.Count);
            }
            int num1 = 0;
            if (0 < this.deviceGrid.Rows.Count)
            {
                do
                {
                    IPAddress pAddress = tools.getIpAddress(this.deviceGrid.Rows[num1].Cells[1].Value.ToString());
                    PC pC = this.pcs.getPCFromIP(pAddress.GetAddressBytes());
                    if (pC != null && DateTime.Now.Ticks - ((DateTime)pC.timeSinceLastRarp).Ticks > (long)200000000)
                    {
                        this.cArp.FindMac(pC.ip.ToString());
                    }
                    num1++;
                }
                while (num1 < this.deviceGrid.Rows.Count);
            }
        }

        private void timerSpoof_Tick(object sender, EventArgs e)
        {
            this.timerSpoof.Interval = 5000;
            if (this.cArp == null || this.cArp.routerIP == null || this.pcs == null || this.deviceGrid.Rows.Count == 0)
            {
                return;
            }

            bool enforceAllowlist = IsAllowlistModeEnabled;
            this.UpdateEngineAccessPolicy();

            for (int index = 0; index < this.deviceGrid.Rows.Count; index++)
            {
                DataGridViewRow node = this.deviceGrid.Rows[index];
                if (node.Cells[1].Value == null)
                {
                    continue;
                }

                IPAddress address;
                if (!IPAddress.TryParse(node.Cells[1].Value.ToString(), out address) ||
                    address.AddressFamily != System.Net.Sockets.AddressFamily.InterNetwork)
                {
                    continue;
                }

                PC device = this.pcs.getPCFromIP(address.GetAddressBytes());
                if (device == null || device.isLocalPc || device.isGateway)
                {
                    continue;
                }

                // Allowlist mode must poison every discovered client so the
                // original forwarding loop can pass or drop its traffic.
                bool shouldSpoof = enforceAllowlist || Convert.ToBoolean(node.Cells[8].Value);
                if (shouldSpoof)
                {
                    this.cArp.Spoof(device.ip, new IPAddress(this.cArp.routerIP));
                }
            }

            UpdateAllowlistStatus();
        }

        private void ReconcileDeviceWindows()
        {
            RefreshDeviceViews();
        }

        private void BlockAllowedDevice(string ipv4)
        {
            string normalized;
            if (!TryNormalizeIpv4(ipv4, out normalized))
                return;

            EnsureDeviceManagementSettingsLoaded();
            bool wasAllowed = allowedDeviceIPv4.Contains(normalized);
            allowedDeviceIPv4.Remove(normalized);
            if (!blockedDeviceIPv4.Add(normalized))
                return;

            if (!PublishServiceConfiguration())
            {
                blockedDeviceIPv4.Remove(normalized);
                if (wasAllowed) allowedDeviceIPv4.Add(normalized);
                return;
            }

            RemoveAllowedDeviceRow(normalized);
            RefreshDeviceViews();
            UpdateAllowlistStatus();
        }


        private void showBlockedButton_Click(object sender, EventArgs e)
        {
            ShowBlockedDevicesWindow();
        }

        private void toolStripButton1_Click(object sender, EventArgs e)
        {
            cArp.startArpDiscovery();
        }

        private void toolStripButton2_Click(object sender, EventArgs e)
        {
            if (this.toolStripButton2.Checked)
                return;

            if (this.cArp == null || this.nicNet == null)
            {
                MessageBox.Show(this, "Select a network adapter first.", "SelfishNet", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }

            if (this.cArp.routerIP == null || this.cArp.routerMAC == null ||
                this.pcs == null || this.pcs.getRouter() == null)
            {
                MessageBox.Show(this,
                    "The gateway has not been discovered on this adapter yet. Run Network Discovery, then try Start again.",
                    "Gateway not found", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }

            if (IsAllowlistModeEnabled && allowedIpv4.Count == 0)
            {
                MessageBox.Show(this, "Add at least one allowed IPv4 address before starting the allowlist.",
                    "Empty IPv4 allowlist", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }

            if (!EnsureEngineServiceRunning())
                return;

            if (!PublishServiceConfiguration(true))
                return;

            this.toolStripButton2.Checked = true;
            this.toolStripButton2.Enabled = false;
            this.timerSpoof.Stop();
            // Stop disables the UI traffic sampler; restart it whenever enforcement is enabled.
            this.timer1.Start();
            this.timerDiscovery.Start();
            UpdateAllowlistStatus();
        }

        private void toolStripButton3_Click(object sender, EventArgs e)
        {
            if (this.toolStripButton2.Checked)
            {
                // The Windows service owns packet capture and ARP cleanup. Turning
                // enforcement off in its shared config leaves the service installed.
                if (!PublishServiceConfiguration(false))
                    return;

                this.timer1.Stop();
                this.timerSpoof.Stop();
                this.toolStripButton2.Checked = false;
                this.toolStripButton2.Enabled = true;
                this.timerDiscovery.Stop();
                UpdateAllowlistStatus();
            }
        }

        private void toolStripButton4_Click(object sender, EventArgs e)
        {
            if (!File.Exists("hlpindex.html"))
            {
                MessageBox.Show("help file is missing !");
            }
            else
            {
                Process.Start("hlpindex.html");
            }
        }

        private void toolStripButton5_Click(object sender, EventArgs e)
        {
            this.Close();
        }

        private void deviceGrid_CellPainting(object sender, DataGridViewCellPaintingEventArgs e)
        {
        }

        private void deviceGrid_CellValueChanged(object sender, DataGridViewCellEventArgs e)
        {
            try
            {
                if ((e.ColumnIndex == 5 || e.ColumnIndex == 6) && e.RowIndex >= 0)
                {
                    DataGridViewRow row = this.deviceGrid.Rows[e.RowIndex];
                    if (row.Cells[1].Value != null)
                    {
                        IPAddress address;
                        if (IPAddress.TryParse(row.Cells[1].Value.ToString(), out address))
                        {
                            PC device = this.pcs.getPCFromIP(address.GetAddressBytes());
                            if (device != null)
                            {
                                int downloadKbps = GetRateLimitKbps(row.Cells[5].Value);
                                int uploadKbps = GetRateLimitKbps(row.Cells[6].Value);
                                device.SetRateCaps(downloadKbps * 1024, uploadKbps * 1024);
                            }
                        }
                    }
                }
                if ((e.ColumnIndex == 5 || e.ColumnIndex == 6 ||
                    e.ColumnIndex == 7 || e.ColumnIndex == 8) &&
                    e.RowIndex >= 0 && !_loadingServiceDeviceState)
                {
                    // Block, spoof exceptions, and rate caps are persisted for the
                    // Windows service. Refresh the category views after a Block
                    // checkbox change so the row immediately moves to Blocked.
                    PublishServiceConfiguration();
                    if (e.ColumnIndex == 7)
                        RefreshDeviceViews();
                }
            }
            catch (Exception exception)
            {
            }
        }

        private void deviceGrid_CellValidating(object sender, DataGridViewCellValidatingEventArgs e)
        {
            if (e.RowIndex < 0 || (e.ColumnIndex != 5 && e.ColumnIndex != 6))
                return;

            string text = Convert.ToString(e.FormattedValue);
            if (string.IsNullOrWhiteSpace(text))
                return;

            int value;
            if (!int.TryParse(text.Trim(), out value) || value < 0 || value > 10000)
            {
                e.Cancel = true;
                MessageBox.Show(this,
                    "Enter a whole-number bandwidth limit from 0 to 10000 KB/s. Use 0 for unlimited.",
                    "Invalid bandwidth limit", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        private void deviceGrid_CurrentCellDirtyStateChanged(object sender, EventArgs e)
        {
            // Commit checkbox clicks immediately. Text limits must remain in edit
            // mode until the user finishes typing (otherwise "10" commits as "1").
            if (this.deviceGrid.CurrentCell != null &&
                this.deviceGrid.IsCurrentCellDirty &&
                (this.deviceGrid.CurrentCell.ColumnIndex == 7 ||
                 this.deviceGrid.CurrentCell.ColumnIndex == 8))
            {
                this.deviceGrid.CommitEdit(DataGridViewDataErrorContexts.Commit);
            }
        }

        private void updateTreeViewNameCallBack(PC pc, string str)
        {
            if (pc == null || pc.ip == null || pc.isGateway || pc.isLocalPc ||
                string.IsNullOrWhiteSpace(str))
                return;

            string ipv4 = pc.ip.ToString();
            string normalizedName = NormalizeDeviceDisplayName(str);
            if (normalizedName.Length == 0)
                normalizedName = BuildDeviceFallbackName(ipv4);
            pc.name = normalizedName;
            PostToUiThread(delegate
            {
                DataGridViewRow node = FindAllowedDeviceRow(ipv4);
                if (node != null)
                    node.Cells[0].Value = normalizedName;

                UpdateAllowedDeviceName(ipv4, normalizedName);
                UpdateManagedDeviceName(blockedDevicesGrid, ipv4, normalizedName);
                UpdateManagedDeviceName(noInternetDevicesGrid, ipv4, normalizedName);
            });
        }

        private void uploadCapToolStripMenuItem_CheckStateChanged(object sender, EventArgs e)
        {
            this.ColUploadCap.Visible = this.ViewMenuUploadCap.Checked;
        }

        private void ViewMenuBlock_CheckStateChanged(object sender, EventArgs e)
        {
            this.ColBlock.Visible = this.ViewMenuBlock.Checked;
        }

        private void ViewMenuDownload_CheckStateChanged(object sender, EventArgs e)
        {
            this.ColDownload.Visible = this.ViewMenuDownload.Checked;
        }

        private void ViewMenuIP_CheckStateChanged(object sender, EventArgs e)
        {
            this.ColPCIP.Visible = this.ViewMenuIP.Checked;
        }

        private void ViewMenuMAC_CheckStateChanged(object sender, EventArgs e)
        {
            this.ColPCMac.Visible = this.ViewMenuMAC.Checked;
        }

        private void ViewMenuSpoof_CheckStateChanged(object sender, EventArgs e)
        {
            this.ColSpoof.Visible = this.ViewMenuSpoof.Checked;
        }

        private void ViewMenuUpload_CheckStateChanged(object sender, EventArgs e)
        {
            this.ColUpload.Visible = this.ViewMenuUpload.Checked;
        }
    }
}
