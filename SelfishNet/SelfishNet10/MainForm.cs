using AdvancedDataGridView;
using PcapNet;
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.NetworkInformation;
using System.Runtime.InteropServices;
using System.Text;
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

        private void AddPc(PC pc)
        {
            if (pc == null || pc.ip == null)
                return;

            if (pc.isGateway)
            {
                TreeGridNode root = this.treeGridView1.Nodes[0];
                root.Cells[0].Value = "Allowed devices";
                root.Cells[1].Value = "";
                root.Cells[2].Value = "";
                root.ImageIndex = 1;
                return;
            }

            // The main table is intentionally reserved for clients with access.
            // The local PC is never blocked and is not shown as a client entry.
            if (pc.isLocalPc)
                return;

            string ipv4 = pc.ip.ToString();
            if (IsServiceBlockedAddress(ipv4))
            {
                if (blockedDevicesForm != null && !blockedDevicesForm.IsDisposed)
                {
                    blockedDevicesForm.AddOrUpdateDevice(pc, ipv4);
                    UpdateBlockedDevicesButtonText();
                }
                return;
            }

            AddOrUpdateAllowedDeviceRow(pc, ipv4);
            if (blockedDevicesForm != null && !blockedDevicesForm.IsDisposed)
                blockedDevicesForm.RemoveDevice(ipv4);
            UpdateBlockedDevicesButtonText();
        }

        private TreeGridNode FindAllowedDeviceRow(string ipv4)
        {
            if (treeGridView1 == null || treeGridView1.Nodes.Count == 0)
                return null;

            foreach (TreeGridNode node in treeGridView1.Nodes[0].Nodes)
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
            if (string.IsNullOrWhiteSpace(ipv4) || treeGridView1.Nodes.Count == 0)
                return;

            TreeGridNode node = FindAllowedDeviceRow(ipv4);
            string deviceName = device == null || string.IsNullOrWhiteSpace(device.name)
                ? ""
                : device.name;
            string macAddress = device == null || device.mac == null ||
                device.mac.Equals(PhysicalAddress.None)
                ? ""
                : device.mac.ToString();

            if (node == null)
            {
                object[] values = new object[]
                {
                    deviceName, ipv4, macAddress, "", "", 0m, 0m, false, true
                };
                node = treeGridView1.Nodes[0].Nodes.Add(values);
                node.ImageIndex = 0;
                node.Cells[5].ReadOnly = false;
                node.Cells[6].ReadOnly = false;
            }
            else
            {
                if (deviceName.Length > 0)
                    node.Cells[0].Value = deviceName;
                if (macAddress.Length > 0)
                    node.Cells[2].Value = macAddress;
            }

            RestoreServiceDeviceState(node, device);
            // This helper is used only for the allowed view, including a device
            // explicitly moved back from the blocked window.
            _loadingServiceDeviceState = true;
            try { node.Cells[7].Value = false; }
            finally { _loadingServiceDeviceState = false; }
        }

        private void RemoveAllowedDeviceRow(string ipv4)
        {
            if (treeGridView1 == null || treeGridView1.Nodes.Count == 0)
                return;

            for (int index = 0; index < treeGridView1.Nodes[0].Nodes.Count; index++)
            {
                object value = treeGridView1.Nodes[0].Nodes[index].Cells[1].Value;
                if (value != null && string.Equals(
                    value.ToString(), ipv4, StringComparison.OrdinalIgnoreCase))
                {
                    treeGridView1.Nodes[0].Nodes.RemoveAt(index);
                    return;
                }
            }
        }

        private void MainForm_FormClosing(object sender, FormClosingEventArgs e)
        {
            bool operatingSystemShutdown =
                e.CloseReason == CloseReason.WindowsShutDown ||
                e.CloseReason == CloseReason.TaskManagerClosing;

            if (!_allowExitWithoutConfiguredPassword &&
                !operatingSystemShutdown &&
                !ConfirmPassword("Enter the password to exit KafiaNet SelfishNet"))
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
                // Preserve the previous ordering: ensure the row exists before DNS
                // completion can try to update its displayed device name.
                AddPc(pc);
                Dns.BeginGetHostEntry(pc.ip.ToString(), new AsyncCallback(this.EndResolvCallBack), pc);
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
                UpdateBlockedDevicesButtonText();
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
            string hostName = null;
            PC asyncState = (PC)re.AsyncState;
            try
            {
                hostName = Dns.EndGetHostEntry(re).HostName;
            }
            catch (Exception exception)
            {
            }
            if (hostName == null)
            {
                hostName = "noname";
            }
            object[] objArray = new object[2];
            this.resolvState = objArray;
            objArray[0] = asyncState;
            this.resolvState[1] = hostName;
            //Invoke(new DelUpdateName(updateTreeViewNameCallBack), this.resolvState);

            updateTreeViewNameCallBack(asyncState, hostName);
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
            pcs = new PcList();
            pcs.SetCallBackOnNewPC(CallbackOnNewPC);
            pcs.SetCallBackOnPCRemove(callbackOnPCRemove);
            nicNet = nic;
            /* modopt(System.Runtime.CompilerServices.IsConst) */
            CArp cArp = new CArp(nic, this.pcs);
            this.cArp = cArp;
            this.UpdateEngineAccessPolicy();
            cArp.startArpListener();
            this.cArp.findMacRouter();
            PC pC = new PC()
            {
                ip = new IPAddress(this.cArp.localIP),
                mac = new PhysicalAddress(this.cArp.localMAC),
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
            this.pcs.addPcToList(pC);
            this.timer2.Interval = 5000;
            this.timer2.Start();
            this.treeGridView1.Nodes[0].Expand();
            cArp.startArpDiscovery();
            SaveSelectedAdapter(nic);
            PublishServiceConfiguration();
            RestoreServiceButtonState();
            if (_startHiddenOnLaunch && UnlockHotkeyRegistered)
            {
                this.BeginInvoke(new MethodInvoker(HideWindowSecurely));
            }
        }

        private void timer1_Tick(object sender, EventArgs e)
        {
            this.timerStatCount++;
            for (int i = 0; i < this.treeGridView1.Nodes[0].Nodes.Count; i++)
            {
                try
                {
                    IPAddress ipAddress = tools.getIpAddress(this.treeGridView1.Nodes[0].Nodes[i].Cells[1].Value.ToString());
                    PC pCFromIP = pcs.getPCFromIP(ipAddress.GetAddressBytes());
                    double num = (float)pCFromIP.nbPacketReceivedSinceLastReset * 0.0009765625;
                    float interval = (float)(num / (float)(timer1.Interval / 1000) / (float)timerStatCount);
                    string str = interval.ToString();
                    double num1 = (float)pCFromIP.nbPacketSentSinceLastReset * 0.0009765625;
                    float single = (float)(num1 / (float)(timer1.Interval / 1000) / (float)timerStatCount);
                    string str1 = single.ToString();
                    if (str.Length - str.IndexOf(".") > 1)
                    {
                        int num2 = -2 - str.IndexOf(".");
                        string str2 = str;
                        str = str2.Remove(str2.IndexOf(".") + 1, str.Length + num2);
                    }
                    if (str1.Length - str1.IndexOf(".") > 1)
                    {
                        int num3 = -2 - str1.IndexOf(".");
                        string str3 = str1;
                        str1 = str3.Remove(str3.IndexOf(".") + 1, str1.Length + num3);
                    }
                    this.treeGridView1.Nodes[0].Nodes[i].Cells[3].Value = str;
                    this.treeGridView1.Nodes[0].Nodes[i].Cells[4].Value = str1;
                }
                catch (Exception)
                {
                }
            }
            this.pcs.ResetAllPacketsCount();
            this.timerStatCount = 0;
        }

        private void timer2_Tick(object sender, EventArgs e)
        {
            int num = 0;
            if (0 < this.treeGridView1.Nodes[0].Nodes.Count)
            {
                do
                {
                    IPAddress ipAddress = tools.getIpAddress(this.treeGridView1.Nodes[0].Nodes[num].Cells[1].Value.ToString());
                    PC pCFromIP = this.pcs.getPCFromIP(ipAddress.GetAddressBytes());
                    if (pCFromIP != null && !pCFromIP.isGateway && !pCFromIP.isLocalPc && DateTime.Now.Ticks - ((DateTime)pCFromIP.timeSinceLastRarp).Ticks > 3500000000L)
                    {
                        this.pcs.removePcFromList(pCFromIP);
                        num = 0;
                    }
                    num++;
                }
                while (num < this.treeGridView1.Nodes[0].Nodes.Count);
            }
            int num1 = 0;
            if (0 < this.treeGridView1.Nodes[0].Nodes.Count)
            {
                do
                {
                    IPAddress pAddress = tools.getIpAddress(this.treeGridView1.Nodes[0].Nodes[num1].Cells[1].Value.ToString());
                    PC pC = this.pcs.getPCFromIP(pAddress.GetAddressBytes());
                    if (pC != null && DateTime.Now.Ticks - ((DateTime)pC.timeSinceLastRarp).Ticks > (long)200000000)
                    {
                        this.cArp.FindMac(pC.ip.ToString());
                    }
                    num1++;
                }
                while (num1 < this.treeGridView1.Nodes[0].Nodes.Count);
            }
        }

        private void timerSpoof_Tick(object sender, EventArgs e)
        {
            this.timerSpoof.Interval = 5000;
            if (this.cArp == null || this.cArp.routerIP == null || this.pcs == null || this.treeGridView1.Nodes.Count == 0)
            {
                return;
            }

            bool enforceAllowlist = IsAllowlistModeEnabled;
            this.UpdateEngineAccessPolicy();

            for (int index = 0; index < this.treeGridView1.Nodes[0].Nodes.Count; index++)
            {
                TreeGridNode node = this.treeGridView1.Nodes[0].Nodes[index];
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
            if (pcs == null)
                return;

            List<PC> snapshot = new List<PC>();
            lock (pcs.pclist.SyncRoot)
            {
                foreach (PC device in pcs.pclist)
                {
                    if (device != null && device.ip != null)
                        snapshot.Add(device);
                }
            }

            foreach (PC device in snapshot)
            {
                if (device.isGateway || device.isLocalPc)
                    continue;

                string ipv4 = device.ip.ToString();
                if (IsServiceBlockedAddress(ipv4))
                {
                    RemoveAllowedDeviceRow(ipv4);
                    if (blockedDevicesForm != null && !blockedDevicesForm.IsDisposed)
                        blockedDevicesForm.AddOrUpdateDevice(device, ipv4);
                }
                else
                {
                    AddOrUpdateAllowedDeviceRow(device, ipv4);
                    if (blockedDevicesForm != null && !blockedDevicesForm.IsDisposed)
                        blockedDevicesForm.RemoveDevice(ipv4);
                }
            }

            // Also clear devices that were hidden only by allowlist mode but are
            // no longer blocked after the operator turns that mode off.
            if (blockedDevicesForm != null && !blockedDevicesForm.IsDisposed)
            {
                foreach (string ipv4 in blockedDevicesForm.GetDeviceAddresses())
                {
                    if (IsServiceBlockedAddress(ipv4))
                        continue;

                    blockedDevicesForm.RemoveDevice(ipv4);
                    if (FindAllowedDeviceRow(ipv4) == null)
                    {
                        PC device = pcs.getPCFromIP(IPAddress.Parse(ipv4).GetAddressBytes());
                        AddOrUpdateAllowedDeviceRow(device, ipv4);
                    }
                }
            }

            UpdateBlockedDevicesButtonText();
        }

        private void blockSelectedButton_Click(object sender, EventArgs e)
        {
            DataGridViewRow selected = treeGridView1.SelectedRows.Count > 0
                ? treeGridView1.SelectedRows[0]
                : treeGridView1.CurrentRow;
            if (selected == null || selected.Cells[1].Value == null)
            {
                MessageBox.Show(this, "Select an allowed client device first.",
                    "KafiaNet SelfishNet", MessageBoxButtons.OK, MessageBoxIcon.Information);
                return;
            }

            BlockAllowedDevice(selected.Cells[1].Value.ToString());
        }

        private void BlockAllowedDevice(string ipv4)
        {
            string normalized;
            if (!TryNormalizeIpv4(ipv4, out normalized))
                return;

            IPAddress parsed = IPAddress.Parse(normalized);
            PC device = pcs == null ? null : pcs.getPCFromIP(parsed.GetAddressBytes());
            TreeGridNode node = FindAllowedDeviceRow(normalized);
            bool insertedTemporaryRow = node == null;
            if (insertedTemporaryRow)
            {
                AddOrUpdateAllowedDeviceRow(device, normalized);
                node = FindAllowedDeviceRow(normalized);
            }
            if (node == null)
                return;

            bool removedFromAllowlist = IsAllowlistModeEnabled && allowedIpv4.Remove(normalized);
            _loadingServiceDeviceState = true;
            try { node.Cells[7].Value = true; }
            finally { _loadingServiceDeviceState = false; }

            if (removedFromAllowlist)
            {
                SaveAllowlistSettings();
                UpdateEngineAccessPolicy();
            }

            if (!PublishServiceConfiguration())
            {
                _loadingServiceDeviceState = true;
                try { node.Cells[7].Value = false; }
                finally { _loadingServiceDeviceState = false; }

                if (removedFromAllowlist)
                {
                    allowedIpv4.Add(normalized);
                    SaveAllowlistSettings();
                    UpdateEngineAccessPolicy();
                }
                if (insertedTemporaryRow)
                    RemoveAllowedDeviceRow(normalized);
                return;
            }

            RemoveAllowedDeviceRow(normalized);
            if (blockedDevicesForm == null || blockedDevicesForm.IsDisposed)
                blockedDevicesForm = new BlockedDevicesForm(AllowDeviceFromBlockedWindow);
            blockedDevicesForm.AddOrUpdateDevice(device, normalized);
            if (!blockedDevicesForm.Visible)
                blockedDevicesForm.Show(this);
            else
                blockedDevicesForm.Activate();
            blockedDevicesForm.BringToFront();

            UpdateBlockedDevicesButtonText();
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
            this.timer1.Stop();
            this.timerSpoof.Stop();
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

        private void treeGridView1_CellPainting(object sender, DataGridViewCellPaintingEventArgs e)
        {
        }

        private void treeGridView1_CellValueChanged(object sender, DataGridViewCellEventArgs e)
        {
            try
            {
                if (e.ColumnIndex == 5 && e.RowIndex >= 2)
                {
                    IPAddress ipAddress = tools.getIpAddress(this.treeGridView1.Rows[e.RowIndex].Cells[1].Value.ToString());
                    if (this.treeGridView1.Rows[e.RowIndex].Cells[0].Value.ToString().CompareTo("") != 0)
                    {
                        PC pCFromIP = this.pcs.getPCFromIP(ipAddress.GetAddressBytes());
                        if (pCFromIP != null)
                        {
                            Monitor.Enter(pCFromIP);
                            pCFromIP.CapDown = Convert.ToInt32(this.treeGridView1.Rows[e.RowIndex].Cells[5].Value) * 1024;
                            Monitor.Exit(pCFromIP);
                        }
                    }
                }
                if (e.ColumnIndex == 6 && e.RowIndex >= 2)
                {
                    IPAddress pAddress = tools.getIpAddress(this.treeGridView1.Rows[e.RowIndex].Cells[1].Value.ToString());
                    if (this.treeGridView1.Rows[e.RowIndex].Cells[0].Value.ToString().CompareTo("") != 0)
                    {
                        PC num = this.pcs.getPCFromIP(pAddress.GetAddressBytes());
                        if (num != null)
                        {
                            Monitor.Enter(num);
                            num.CapUp = Convert.ToInt32(this.treeGridView1.Rows[e.RowIndex].Cells[6].Value) * 1024;
                            Monitor.Exit(num);
                        }
                    }
                }
                if (e.ColumnIndex == 7 && e.RowIndex >= 2)
                {
                    IPAddress ipAddress1 = tools.getIpAddress(this.treeGridView1.Rows[e.RowIndex].Cells[1].Value.ToString());
                    if (this.treeGridView1.Rows[e.RowIndex].Cells[0].Value.ToString().CompareTo("") != 0)
                    {
                        PC pC = this.pcs.getPCFromIP(ipAddress1.GetAddressBytes());
                        if (pC != null && !IsAllowlistModeEnabled)
                        {
                            lock (pC)
                            {
                                // The Block checkbox is the inverse of the engine's
                                // packet-forwarding flag. Read its value rather than
                                // toggling state, so repeated edits stay consistent.
                                pC.redirect = !Convert.ToBoolean(this.treeGridView1.Rows[e.RowIndex].Cells[7].Value);
                            }
                        }
                    }
                }
                if ((e.ColumnIndex == 7 || e.ColumnIndex == 8) && e.RowIndex >= 2 &&
                    !_loadingServiceDeviceState)
                {
                    // Forwarding and spoof state are applied by the background service.
                    PublishServiceConfiguration();
                }
            }
            catch (Exception exception)
            {
            }
        }

        private void treeGridView1_CurrentCellDirtyStateChanged(object sender, EventArgs e)
        {
            if (this.treeGridView1.CurrentCell.ColumnIndex >= 7 || this.treeGridView1.CurrentCell.ColumnIndex >= 8 && this.treeGridView1.IsCurrentCellDirty)
            {
                this.treeGridView1.CommitEdit(DataGridViewDataErrorContexts.Commit);
            }
        }

        private void updateTreeViewNameCallBack(PC pc, string str)
        {
            if (pc == null || pc.ip == null || pc.isGateway || pc.isLocalPc)
                return;

            string ipv4 = pc.ip.ToString();
            Action update = delegate
            {
                TreeGridNode node = FindAllowedDeviceRow(ipv4);
                if (node != null)
                    node.Cells[0].Value = str;
                else if (blockedDevicesForm != null && !blockedDevicesForm.IsDisposed)
                    blockedDevicesForm.UpdateDeviceName(ipv4, str);
            };

            if (treeGridView1.IsHandleCreated && treeGridView1.InvokeRequired)
                treeGridView1.BeginInvoke(update);
            else if (!IsDisposed && !Disposing)
                update();
        }

        private void InvokeTreeGridViewText(TreeGridView treeGridView, string text)
        {
            treeGridView.BeginInvoke((MethodInvoker)delegate
            {
                treeGridView.Nodes[0].Cells[0].Value = text;
            });
        }
        private void InvokeTreeGridViewImageIndex(TreeGridView treeGridView, int value)
        {
            treeGridView.BeginInvoke((MethodInvoker)delegate
            {
                treeGridView.Nodes[0].ImageIndex = value;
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
