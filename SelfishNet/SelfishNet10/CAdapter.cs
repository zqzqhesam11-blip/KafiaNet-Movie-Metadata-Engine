using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Drawing;
using System.Net;
using System.Net.NetworkInformation;
using System.Runtime.InteropServices;
using System.Windows.Forms;

namespace SelfishNet
{
	public class CAdapter : Form
	{
		private ComboBox comboBox1;

		private Button buttonOK;

		private Button buttonCancel;

		private Label label1;

		private Label label2;

		private Label label3;

		private Label labelIpText;

		private Label labelGWText;

		private Label labelRedirectInfo;

		private Label labelIPINFO;

		private Label label4;

		private Label labelTypeText;

		private readonly List<NetworkInterface> availableNics = new List<NetworkInterface>();

		public NetworkInterface selectedNic;

		public bool packetsHaveToBeRedirected;
		private Container components;

		public CAdapter()
		{
			InitializeComponent();
			buttonOK.Enabled = false;
			packetsHaveToBeRedirected = false;
			buttonCancel.Text = "Quit";
		}

		/// <summary>
		/// Returns the IPv4 address and IPv4 gateway belonging to the same active
		/// interface. SelfishNet uses IPv4 ARP and must not accept an IPv6 gateway.
		/// </summary>
		public static bool TryGetIPv4NetworkDetails(
			NetworkInterface nic,
			out IPAddress localIPv4,
			out IPAddress gatewayIPv4)
		{
			localIPv4 = null;
			gatewayIPv4 = null;
			if (nic == null || nic.OperationalStatus != OperationalStatus.Up)
				return false;

			try
			{
				IPInterfaceProperties properties = nic.GetIPProperties();
				foreach (UnicastIPAddressInformation address in properties.UnicastAddresses)
				{
					if (address.Address == null ||
						address.Address.AddressFamily != System.Net.Sockets.AddressFamily.InterNetwork ||
						IPAddress.Any.Equals(address.Address) ||
						IPAddress.IsLoopback(address.Address) ||
						address.IPv4Mask == null)
						continue;
					localIPv4 = address.Address;
					break;
				}

				foreach (GatewayIPAddressInformation gateway in properties.GatewayAddresses)
				{
					IPAddress address = gateway.Address;
					if (address == null ||
						address.AddressFamily != System.Net.Sockets.AddressFamily.InterNetwork ||
						IPAddress.Any.Equals(address) ||
						IPAddress.None.Equals(address))
						continue;
					gatewayIPv4 = address;
					break;
				}
			}
			catch
			{
				localIPv4 = null;
				gatewayIPv4 = null;
				return false;
			}

			return localIPv4 != null && gatewayIPv4 != null;
		}

		private void buttonCancel_Click(object sender, EventArgs e)
		{
			if (buttonCancel.Text.CompareTo("Quit") != 0)
			{
				if (MainForm.instance != null && !MainForm.instance.IsDisposed)
					MainForm.instance.Enabled = true;
				base.Hide();
			}
			else
			{
				IDisposable disposable = MainForm.instance;
				if (disposable != null)
					disposable.Dispose();
			}
		}

		private void buttonOK_Click(object sender, EventArgs e)
		{
			NetworkInterface nic = selectedNic;
			IPAddress localIPv4;
			IPAddress gatewayIPv4;
			if (!TryGetIPv4NetworkDetails(nic, out localIPv4, out gatewayIPv4))
			{
				selectedNic = null;
				buttonOK.Enabled = false;
				MessageBox.Show(this,
					"The selected adapter is no longer active or has no valid IPv4 gateway. Select an active adapter again.",
					"KafiaNet SelfishNet - Network adapter",
					MessageBoxButtons.OK,
					MessageBoxIcon.Warning);
				RefreshAvailableAdapters();
				return;
			}

			try
			{
				if (MainForm.instance == null || MainForm.instance.IsDisposed)
					throw new InvalidOperationException("The main SelfishNet window is not available.");
				MainForm.instance.NicIsSelected(nic);
				buttonCancel.Text = "Cancel";
				MainForm.instance.Enabled = true;
				base.Hide();
			}
			catch (Exception exception)
			{
				buttonOK.Enabled = false;
				MessageBox.Show(this,
					"The selected network adapter could not be started:\r\n" + exception.Message,
					"KafiaNet SelfishNet - Network selection failed",
					MessageBoxButtons.OK,
					MessageBoxIcon.Error);
			}
		}

		private void comboBox1_SelectedIndexChanged(object sender, EventArgs e)
		{
			selectedNic = null;
			buttonOK.Enabled = false;
			labelIpText.Text = "0.0.0.0";
			labelGWText.Text = "0.0.0.0";
			labelTypeText.Text = "—";

			int selectedIndex = comboBox1.SelectedIndex;
			if (selectedIndex < 0 || selectedIndex >= availableNics.Count)
				return;

			NetworkInterface current = availableNics[selectedIndex];
			IPAddress localIPv4;
			IPAddress gatewayIPv4;
			if (!TryGetIPv4NetworkDetails(current, out localIPv4, out gatewayIPv4))
			{
				labelGWText.Text = "No active IPv4 gateway";
				return;
			}

			selectedNic = current;
			labelTypeText.Text = current.NetworkInterfaceType.ToString();
			labelIpText.Text = localIPv4.ToString();
			labelGWText.Text = gatewayIPv4.ToString();
			try
			{
				IPv4InterfaceProperties ipv4Properties = current.GetIPProperties().GetIPv4Properties();
				packetsHaveToBeRedirected = ipv4Properties == null || !ipv4Properties.IsForwardingEnabled;
			}
			catch
			{
				packetsHaveToBeRedirected = true;
			}

			labelRedirectInfo.Text = packetsHaveToBeRedirected
				? "Windows IPv4 forwarding is disabled; internal redirection will be enabled."
				: "Windows IPv4 forwarding is enabled; internal redirection will be left unchanged.";
			buttonOK.Enabled = true;
		}

		protected override void Dispose([MarshalAs(UnmanagedType.U1)] bool P_0)
		{
			if (P_0)
			{
				try
				{
					_007ECAdapter();
				}
				finally
				{
					base.Dispose(disposing: true);
				}
			}
			else
			{
				base.Dispose(disposing: false);
			}
		}
		private void _007ECAdapter()
		{
			((IDisposable)components)?.Dispose();
		}

		public void InitializeComponent()
		{
			comboBox1 = new ComboBox();
			buttonOK = new Button();
			buttonCancel = new Button();
			label1 = new Label();
			label2 = new Label();
			label3 = new Label();
			labelIpText = new Label();
			labelGWText = new Label();
			labelRedirectInfo = new Label();
			labelIPINFO = new Label();
			label4 = new Label();
			labelTypeText = new Label();
			base.SuspendLayout();
			comboBox1.DropDownStyle = ComboBoxStyle.DropDownList;
			comboBox1.FormattingEnabled = true;
			Point point = new Point(15, 40);
			comboBox1.Location = point;
			comboBox1.Name = "comboBox1";
			System.Drawing.Size size = new System.Drawing.Size(328, 21);
			comboBox1.Size = size;
			comboBox1.TabIndex = 0;
			comboBox1.SelectedIndexChanged += new EventHandler(comboBox1_SelectedIndexChanged);
			Point point1 = new Point(106, 182);
			buttonOK.Location = point1;
			buttonOK.Name = "buttonOK";
			System.Drawing.Size size1 = new System.Drawing.Size(51, 33);
			buttonOK.Size = size1;
			buttonOK.TabIndex = 1;
			buttonOK.Text = "Ok";
			buttonOK.UseVisualStyleBackColor = true;
			buttonOK.Click += new EventHandler(buttonOK_Click);
			Point point2 = new Point(198, 182);
			buttonCancel.Location = point2;
			buttonCancel.Name = "buttonCancel";
			System.Drawing.Size size2 = new System.Drawing.Size(51, 33);
			buttonCancel.Size = size2;
			buttonCancel.TabIndex = 2;
			buttonCancel.Text = "Cancel";
			buttonCancel.UseVisualStyleBackColor = true;
			buttonCancel.Click += new EventHandler(buttonCancel_Click);
			label1.AutoSize = true;
			Point point3 = new Point(12, 24);
			label1.Location = point3;
			label1.Name = "label1";
			System.Drawing.Size size3 = new System.Drawing.Size(174, 13);
			label1.Size = size3;
			label1.TabIndex = 3;
			label1.Text = "Select the Network Interface Card :";
			label2.AutoSize = true;
			Point point4 = new Point(12, 85);
			label2.Location = point4;
			label2.Name = "label2";
			System.Drawing.Size size4 = new System.Drawing.Size(63, 13);
			label2.Size = size4;
			label2.TabIndex = 4;
			label2.Text = "Ip Address :";
			label3.AutoSize = true;
			Point point5 = new Point(12, 110);
			label3.Location = point5;
			label3.Name = "label3";
			System.Drawing.Size size5 = new System.Drawing.Size(55, 13);
			label3.Size = size5;
			label3.TabIndex = 5;
			label3.Text = "Gateway :";
			labelIpText.AutoSize = true;
			Point point6 = new Point(81, 85);
			labelIpText.Location = point6;
			labelIpText.Name = "labelIpText";
			System.Drawing.Size size6 = new System.Drawing.Size(40, 13);
			labelIpText.Size = size6;
			labelIpText.TabIndex = 6;
			labelIpText.Text = "0.0.0.0";
			labelGWText.AutoSize = true;
			Point point7 = new Point(81, 110);
			labelGWText.Location = point7;
			labelGWText.Name = "labelGWText";
			System.Drawing.Size size7 = new System.Drawing.Size(40, 13);
			labelGWText.Size = size7;
			labelGWText.TabIndex = 7;
			labelGWText.Text = "0.0.0.0";
			labelRedirectInfo.AutoEllipsis = true;
			labelRedirectInfo.AutoSize = true;
			Point point8 = new Point(12, 134);
			labelRedirectInfo.Location = point8;
			labelRedirectInfo.Name = "labelRedirectInfo";
			System.Drawing.Size size8 = new System.Drawing.Size(384, 13);
			labelRedirectInfo.Size = size8;
			labelRedirectInfo.TabIndex = 8;
			labelRedirectInfo.Text = "Windows does not redirect packet, however,internal redirection will be activated";
			labelIPINFO.AutoEllipsis = true;
			labelIPINFO.AutoSize = true;
			Point point9 = new Point(142, 85);
			labelIPINFO.Location = point9;
			labelIPINFO.Name = "labelIPINFO";
			System.Drawing.Size size9 = new System.Drawing.Size(0, 13);
			labelIPINFO.Size = size9;
			labelIPINFO.TabIndex = 9;
			label4.AutoSize = true;
			Point point10 = new Point(12, 64);
			label4.Location = point10;
			label4.Name = "label4";
			System.Drawing.Size size10 = new System.Drawing.Size(58, 13);
			label4.Size = size10;
			label4.TabIndex = 10;
			label4.Text = "NIC Type :";
			labelTypeText.AutoSize = true;
			Point point11 = new Point(81, 64);
			labelTypeText.Location = point11;
			labelTypeText.Name = "labelTypeText";
			System.Drawing.Size size11 = new System.Drawing.Size(47, 13);
			labelTypeText.Size = size11;
			labelTypeText.TabIndex = 11;
			labelTypeText.Text = "Ethernet";
			base.AutoScaleDimensions = new SizeF(6f, 13f);
			base.AutoScaleMode = System.Windows.Forms.AutoScaleMode.Font;
			base.ClientSize = new System.Drawing.Size(352, 244);
			base.ControlBox = false;
			base.Controls.Add(labelTypeText);
			base.Controls.Add(label4);
			base.Controls.Add(labelIPINFO);
			base.Controls.Add(labelRedirectInfo);
			base.Controls.Add(labelGWText);
			base.Controls.Add(labelIpText);
			base.Controls.Add(label3);
			base.Controls.Add(label2);
			base.Controls.Add(label1);
			base.Controls.Add(buttonCancel);
			base.Controls.Add(buttonOK);
			base.Controls.Add(comboBox1);
			base.FormBorderStyle = System.Windows.Forms.FormBorderStyle.Fixed3D;
			base.Name = "CAdapter";
			Text = "Nic selection";
			base.ResumeLayout(false);
			base.PerformLayout();
		}

		private void RefreshAvailableAdapters()
		{
			availableNics.Clear();
			comboBox1.BeginUpdate();
			try
			{
				comboBox1.Items.Clear();
				foreach (NetworkInterface current in NetworkInterface.GetAllNetworkInterfaces())
				{
					IPAddress localIPv4;
					IPAddress gatewayIPv4;
					if (!TryGetIPv4NetworkDetails(current, out localIPv4, out gatewayIPv4))
						continue;

					// The exact NIC object and visible ComboBox item always have the same index.
					availableNics.Add(current);
					string displayName = string.IsNullOrWhiteSpace(current.Name)
						? current.Description
						: current.Name;
					comboBox1.Items.Add(displayName + " [" + localIPv4 + "] - " + current.Description);
				}
			}
			finally
			{
				comboBox1.EndUpdate();
			}
			selectedNic = null;
			buttonOK.Enabled = false;
			labelIpText.Text = "0.0.0.0";
			labelGWText.Text = "0.0.0.0";
			labelTypeText.Text = "—";
		}

		public void show(IWin32Window owner)
		{
			base.Show(owner);
			if (MainForm.instance != null && !MainForm.instance.IsDisposed)
				MainForm.instance.Enabled = false;

			try
			{
				RefreshAvailableAdapters();
			}
			catch (Exception exception)
			{
				MessageBox.Show(this,
					"Network adapters could not be enumerated:\r\n" + exception.Message,
					"KafiaNet SelfishNet - Network adapters",
					MessageBoxButtons.OK,
					MessageBoxIcon.Error);
				return;
			}

			if (availableNics.Count == 0)
			{
				labelGWText.Text = "No IPv4 gateway found";
				MessageBox.Show(this,
					"No active network adapter with both an IPv4 address and an IPv4 gateway was found.",
					"KafiaNet SelfishNet - Network adapters",
					MessageBoxButtons.OK,
					MessageBoxIcon.Warning);
				return;
			}

			comboBox1.SelectedIndex = 0;
		}

	}
}