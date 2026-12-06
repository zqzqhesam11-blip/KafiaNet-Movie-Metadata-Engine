using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Net.NetworkInformation;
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
        private Button showBlockedButton;
        private Button showMainButton;
        private Button showNoInternetButton;
        private Button showTotalUsageButton;
        private CheckBox autoBlockNewDevicesCheckBox;
        private bool loadingAutoBlockSetting;
        private Panel titleBarPanel;
        private Label titleBarLabel;
        private FlowLayoutPanel titleBarButtons;
        private Button closeWindowButton;
        private Button minimizeWindowButton;
        private Button hideWindowButton;
        private Panel allowedDevicesPanel;
        private Panel deviceViewsPanel;
        private Panel noInternetPanel;
        private Panel totalUsagePanel;
        private TableLayoutPanel totalUsageLayoutPanel;
        private Label totalUsageSummaryLabel;
        private DataGridView totalUsageGrid;
        private Panel noInternetInputPanel;
        private TextBox noInternetIpTextBox;
        private Button addNoInternetIpButton;
        private DataGridView blockedDevicesGrid;
        private DataGridView noInternetDevicesGrid;
        private TableLayoutPanel noInternetLayoutPanel;
        private int _activeDeviceView;

        private sealed class SelfishNetDarkColorTable : ProfessionalColorTable
        {
            public override Color ToolStripGradientBegin { get { return Color.FromArgb(17, 27, 42); } }
            public override Color ToolStripGradientMiddle { get { return Color.FromArgb(17, 27, 42); } }
            public override Color ToolStripGradientEnd { get { return Color.FromArgb(17, 27, 42); } }
            public override Color ToolStripBorder { get { return Color.FromArgb(48, 67, 89); } }
            public override Color ButtonSelectedGradientBegin { get { return Color.FromArgb(48, 75, 101); } }
            public override Color ButtonSelectedGradientMiddle { get { return Color.FromArgb(42, 67, 92); } }
            public override Color ButtonSelectedGradientEnd { get { return Color.FromArgb(35, 58, 82); } }
            public override Color ButtonPressedGradientBegin { get { return Color.FromArgb(26, 111, 157); } }
            public override Color ButtonPressedGradientMiddle { get { return Color.FromArgb(24, 99, 143); } }
            public override Color ButtonPressedGradientEnd { get { return Color.FromArgb(22, 87, 129); } }
            public override Color SeparatorDark { get { return Color.FromArgb(51, 69, 90); } }
            public override Color SeparatorLight { get { return Color.FromArgb(51, 69, 90); } }
        }

        // This UI now uses explicit per-device Block actions. Legacy manual IPv4
        // allowlist controls remain hidden only to preserve old settings-file compatibility.
        private bool IsAllowlistModeEnabled
        {
            get { return false; }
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
            titleBarPanel.BackColor = Color.FromArgb(17, 27, 42);

            titleBarLabel = new Label();
            titleBarLabel.Dock = DockStyle.Fill;
            titleBarLabel.Text = "KafiaNet SelfishNet v1.3.0";
            titleBarLabel.TextAlign = ContentAlignment.MiddleLeft;
            titleBarLabel.ForeColor = Color.FromArgb(235, 243, 250);
            titleBarLabel.Font = new Font("Segoe UI", 10F, FontStyle.Bold);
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
            closeWindowButton.BackColor = Color.FromArgb(38, 52, 70);
            closeWindowButton.ForeColor = Color.FromArgb(235, 243, 250);
            closeWindowButton.FlatAppearance.BorderColor = Color.FromArgb(54, 73, 96);
            closeWindowButton.Click += closeWindowButton_Click;

            minimizeWindowButton = new Button();
            minimizeWindowButton.Text = "−";
            minimizeWindowButton.Size = new Size(32, 28);
            minimizeWindowButton.Margin = new Padding(1);
            minimizeWindowButton.FlatStyle = FlatStyle.Flat;
            minimizeWindowButton.BackColor = Color.FromArgb(38, 52, 70);
            minimizeWindowButton.ForeColor = Color.FromArgb(235, 243, 250);
            minimizeWindowButton.FlatAppearance.BorderColor = Color.FromArgb(54, 73, 96);
            minimizeWindowButton.Click += minimizeWindowButton_Click;

            hideWindowButton = new Button();
            hideWindowButton.Text = "Hide";
            hideWindowButton.Size = new Size(48, 28);
            hideWindowButton.Margin = new Padding(1);
            hideWindowButton.FlatStyle = FlatStyle.Flat;
            hideWindowButton.BackColor = Color.FromArgb(38, 52, 70);
            hideWindowButton.ForeColor = Color.FromArgb(235, 243, 250);
            hideWindowButton.FlatAppearance.BorderColor = Color.FromArgb(54, 73, 96);
            hideWindowButton.Click += hideWindowButton_Click;
            new ToolTip().SetToolTip(hideWindowButton,
                "Hide the application. Restore with Ctrl + Alt + Shift + F9 and enter the unlock password.");

            titleBarButtons.Controls.Add(closeWindowButton);
            titleBarButtons.Controls.Add(minimizeWindowButton);
            titleBarButtons.Controls.Add(hideWindowButton);
            titleBarPanel.Controls.Add(titleBarLabel);
            titleBarPanel.Controls.Add(titleBarButtons);
            titleBarPanel.MouseDown += titleBar_MouseDown;

            // Legacy allowlist controls are intentionally not added to the visible UI.
            blockAllExceptAllowedCheckBox = new CheckBox();
            blockAllExceptAllowedCheckBox.Checked = false;
            allowlistIpTextBox = new TextBox();
            allowIpButton = new Button();
            removeIpButton = new Button();
            allowlistToolTip = new ToolTip(this.components);

            allowlistPanel = new Panel();
            allowlistPanel.Dock = DockStyle.Fill;
            allowlistPanel.Margin = Padding.Empty;
            allowlistPanel.Padding = new Padding(6, 4, 6, 4);
            allowlistPanel.BackColor = Color.FromArgb(19, 30, 46);

            showMainButton = CreateNavigationButton("Devices", 78);
            showMainButton.Click += showMainButton_Click;

            showBlockedButton = CreateNavigationButton("Blocked (0)", 95);
            showBlockedButton.Click += showBlockedButton_Click;

            showNoInternetButton = CreateNavigationButton("No Internet (0)", 105);
            showNoInternetButton.Click += showNoInternetButton_Click;

            showTotalUsageButton = CreateNavigationButton("Total Usage", 105);
            showTotalUsageButton.Click += showTotalUsageButton_Click;

            changePasswordButton = CreateNavigationButton("Change password", 108);
            changePasswordButton.Click += changePasswordButton_Click;

            autoBlockNewDevicesCheckBox = new CheckBox();
            autoBlockNewDevicesCheckBox.AutoSize = true;
            autoBlockNewDevicesCheckBox.Text = "Auto-block new devices";
            autoBlockNewDevicesCheckBox.Checked = true;
            autoBlockNewDevicesCheckBox.Margin = new Padding(6, 7, 2, 2);
            autoBlockNewDevicesCheckBox.ForeColor = Color.FromArgb(217, 229, 241);
            autoBlockNewDevicesCheckBox.BackColor = Color.Transparent;
            autoBlockNewDevicesCheckBox.CheckedChanged += autoBlockNewDevicesCheckBox_CheckedChanged;

            allowlistStatusLabel = new Label();
            allowlistStatusLabel.AutoSize = false;
            allowlistStatusLabel.Visible = false;
            allowlistStatusLabel.TextAlign = ContentAlignment.MiddleLeft;

            FlowLayoutPanel navigation = new FlowLayoutPanel();
            navigation.Dock = DockStyle.Fill;
            navigation.Margin = Padding.Empty;
            navigation.Padding = Padding.Empty;
            navigation.WrapContents = false;
            navigation.FlowDirection = FlowDirection.LeftToRight;
            navigation.Controls.Add(showMainButton);
            navigation.Controls.Add(showBlockedButton);
            navigation.Controls.Add(showNoInternetButton);
            navigation.Controls.Add(showTotalUsageButton);
            navigation.Controls.Add(changePasswordButton);
            navigation.Controls.Add(autoBlockNewDevicesCheckBox);
            allowlistPanel.Controls.Add(navigation);

            allowedDevicesPanel = new Panel();
            allowedDevicesPanel.Dock = DockStyle.Fill;
            allowedDevicesPanel.Margin = Padding.Empty;
            allowedDevicesPanel.Controls.Add(this.deviceGrid);
            this.deviceGrid.Dock = DockStyle.Fill;
            this.deviceGrid.Margin = Padding.Empty;
            this.deviceGrid.SelectionMode = DataGridViewSelectionMode.FullRowSelect;
            this.deviceGrid.MultiSelect = false;
            this.deviceGrid.AllowUserToAddRows = false;
            this.deviceGrid.AllowUserToDeleteRows = false;
            this.deviceGrid.RowHeadersVisible = false;
            this.deviceGrid.AutoSizeColumnsMode = DataGridViewAutoSizeColumnsMode.Fill;
            this.deviceGrid.BackgroundColor = Color.FromArgb(15, 23, 36);
            this.deviceGrid.BorderStyle = BorderStyle.None;
            this.deviceGrid.ColumnHeadersHeight = 32;
            this.deviceGrid.RowTemplate.Height = 27;
            this.deviceGrid.Columns[0].MinimumWidth = 132;
            this.deviceGrid.Columns[1].MinimumWidth = 106;
            this.deviceGrid.Columns[2].MinimumWidth = 110;
            this.deviceGrid.Columns[3].FillWeight = 68F;
            this.deviceGrid.Columns[4].FillWeight = 68F;
            this.deviceGrid.Columns[5].MinimumWidth = 66;
            this.deviceGrid.Columns[6].MinimumWidth = 66;
            this.ColBlock.Visible = true;
            this.ColBlock.HeaderText = "Block";
            this.ColBlock.MinimumWidth = 54;
            this.ColBlock.FillWeight = 48;
            this.ColBlock.FlatStyle = FlatStyle.Flat;
            this.ColSpoof.Visible = false;
            StyleModernGrid(this.deviceGrid);

            blockedDevicesGrid = CreateManagedDevicesGrid(false);
            noInternetDevicesGrid = CreateManagedDevicesGrid(true);
            StyleModernGrid(blockedDevicesGrid);
            StyleModernGrid(noInternetDevicesGrid);
            blockedDevicesGrid.CellContentClick += ManagedDevicesGrid_CellContentClick;
            noInternetDevicesGrid.CellContentClick += ManagedDevicesGrid_CellContentClick;

            noInternetPanel = new Panel();
            noInternetPanel.Dock = DockStyle.Fill;
            noInternetPanel.Margin = Padding.Empty;
            noInternetPanel.BackColor = Color.FromArgb(15, 23, 36);

            noInternetInputPanel = new Panel();
            noInternetInputPanel.Dock = DockStyle.Top;
            noInternetInputPanel.Height = 44;
            noInternetInputPanel.Padding = new Padding(8, 7, 8, 5);
            noInternetInputPanel.BackColor = Color.FromArgb(19, 30, 46);

            FlowLayoutPanel noInternetEntry = new FlowLayoutPanel();
            noInternetEntry.Dock = DockStyle.Fill;
            noInternetEntry.WrapContents = false;
            noInternetEntry.FlowDirection = FlowDirection.LeftToRight;
            noInternetEntry.Margin = Padding.Empty;

            Label noInternetIpLabel = new Label();
            noInternetIpLabel.Text = "Device IPv4:";
            noInternetIpLabel.AutoSize = true;
            noInternetIpLabel.Margin = new Padding(2, 7, 6, 0);
            noInternetIpLabel.ForeColor = Color.FromArgb(221, 232, 243);

            noInternetIpTextBox = new TextBox();
            noInternetIpTextBox.Width = 190;
            noInternetIpTextBox.Margin = new Padding(2, 1, 8, 1);
            noInternetIpTextBox.BackColor = Color.FromArgb(11, 19, 31);
            noInternetIpTextBox.ForeColor = Color.FromArgb(235, 243, 250);
            noInternetIpTextBox.BorderStyle = BorderStyle.FixedSingle;

            addNoInternetIpButton = CreateNavigationButton("Add to No Internet", 150);
            addNoInternetIpButton.Click += addNoInternetIpButton_Click;

            noInternetEntry.Controls.Add(noInternetIpLabel);
            noInternetEntry.Controls.Add(noInternetIpTextBox);
            noInternetEntry.Controls.Add(addNoInternetIpButton);
            noInternetInputPanel.Controls.Add(noInternetEntry);
            // Use two explicit layout rows instead of overlapping Dock=Fill and
            // Dock=Top controls. This prevents the input strip from covering the
            // first No Internet devices when the form is compact.
            noInternetLayoutPanel = new TableLayoutPanel();
            noInternetLayoutPanel.Dock = DockStyle.Fill;
            noInternetLayoutPanel.Margin = Padding.Empty;
            noInternetLayoutPanel.Padding = Padding.Empty;
            noInternetLayoutPanel.ColumnCount = 1;
            noInternetLayoutPanel.RowCount = 2;
            noInternetLayoutPanel.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
            noInternetLayoutPanel.RowStyles.Add(new RowStyle(SizeType.Absolute, 44F));
            noInternetLayoutPanel.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
            noInternetInputPanel.Dock = DockStyle.Fill;
            noInternetDevicesGrid.Dock = DockStyle.Fill;
            noInternetLayoutPanel.Controls.Add(noInternetInputPanel, 0, 0);
            noInternetLayoutPanel.Controls.Add(noInternetDevicesGrid, 0, 1);
            noInternetPanel.Controls.Add(noInternetLayoutPanel);

            // Lifetime traffic totals have their own fourth page, not an extra
            // column in the bandwidth-control device grid.
            totalUsagePanel = new Panel();
            totalUsagePanel.Dock = DockStyle.Fill;
            totalUsagePanel.Margin = Padding.Empty;
            totalUsagePanel.BackColor = Color.FromArgb(15, 23, 36);

            totalUsageSummaryLabel = new Label();
            totalUsageSummaryLabel.Dock = DockStyle.Fill;
            totalUsageSummaryLabel.Text = "Total network usage: 0 KB";
            totalUsageSummaryLabel.TextAlign = ContentAlignment.MiddleLeft;
            totalUsageSummaryLabel.Padding = new Padding(10, 0, 8, 0);
            totalUsageSummaryLabel.BackColor = Color.FromArgb(19, 30, 46);
            totalUsageSummaryLabel.ForeColor = Color.FromArgb(235, 243, 250);
            totalUsageSummaryLabel.Font = new Font("Segoe UI", 9F, FontStyle.Bold);

            totalUsageGrid = new DataGridView();
            totalUsageGrid.Dock = DockStyle.Fill;
            totalUsageGrid.ReadOnly = true;
            totalUsageGrid.AllowUserToAddRows = false;
            totalUsageGrid.AllowUserToDeleteRows = false;
            totalUsageGrid.AllowUserToResizeRows = false;
            totalUsageGrid.MultiSelect = false;
            totalUsageGrid.RowHeadersVisible = false;
            totalUsageGrid.SelectionMode = DataGridViewSelectionMode.FullRowSelect;
            totalUsageGrid.AutoSizeColumnsMode = DataGridViewAutoSizeColumnsMode.Fill;
            totalUsageGrid.Columns.Add(new DataGridViewTextBoxColumn
            {
                Name = "DeviceName", HeaderText = "Device", FillWeight = 130, MinimumWidth = 100
            });
            totalUsageGrid.Columns.Add(new DataGridViewTextBoxColumn
            {
                Name = "IPv4", HeaderText = "IPv4", FillWeight = 86, MinimumWidth = 90
            });
            totalUsageGrid.Columns.Add(new DataGridViewTextBoxColumn
            {
                Name = "MacAddress", HeaderText = "MAC", FillWeight = 105, MinimumWidth = 100
            });
            totalUsageGrid.Columns.Add(new DataGridViewTextBoxColumn
            {
                Name = "DownloadTotal", HeaderText = "Download Total", FillWeight = 105, MinimumWidth = 100
            });
            totalUsageGrid.Columns.Add(new DataGridViewTextBoxColumn
            {
                Name = "UploadTotal", HeaderText = "Upload Total", FillWeight = 105, MinimumWidth = 100
            });
            totalUsageGrid.Columns.Add(new DataGridViewTextBoxColumn
            {
                Name = "TotalUsage", HeaderText = "Total Usage", FillWeight = 110, MinimumWidth = 100
            });
            StyleModernGrid(totalUsageGrid);

            totalUsageLayoutPanel = new TableLayoutPanel();
            totalUsageLayoutPanel.Dock = DockStyle.Fill;
            totalUsageLayoutPanel.Margin = Padding.Empty;
            totalUsageLayoutPanel.Padding = Padding.Empty;
            totalUsageLayoutPanel.BackColor = Color.FromArgb(15, 23, 36);
            totalUsageLayoutPanel.ColumnCount = 1;
            totalUsageLayoutPanel.RowCount = 2;
            totalUsageLayoutPanel.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
            totalUsageLayoutPanel.RowStyles.Add(new RowStyle(SizeType.Absolute, 36F));
            totalUsageLayoutPanel.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));
            totalUsageLayoutPanel.Controls.Add(totalUsageSummaryLabel, 0, 0);
            totalUsageLayoutPanel.Controls.Add(totalUsageGrid, 0, 1);
            totalUsagePanel.Controls.Add(totalUsageLayoutPanel);

            deviceViewsPanel = new Panel();
            deviceViewsPanel.Dock = DockStyle.Fill;
            deviceViewsPanel.Margin = Padding.Empty;
            deviceViewsPanel.Controls.Add(allowedDevicesPanel);
            deviceViewsPanel.Controls.Add(blockedDevicesGrid);
            deviceViewsPanel.Controls.Add(noInternetPanel);
            deviceViewsPanel.Controls.Add(totalUsagePanel);

            this.Controls.Remove(this.toolStrip1);
            this.Controls.Remove(this.deviceGrid);

            mainLayoutPanel = new TableLayoutPanel();
            mainLayoutPanel.Dock = DockStyle.Fill;
            mainLayoutPanel.Margin = Padding.Empty;
            mainLayoutPanel.Padding = Padding.Empty;
            mainLayoutPanel.ColumnCount = 1;
            mainLayoutPanel.RowCount = 4;
            mainLayoutPanel.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100F));
            mainLayoutPanel.RowStyles.Add(new RowStyle(SizeType.Absolute, 31F));
            mainLayoutPanel.RowStyles.Add(new RowStyle(SizeType.Absolute, 39F));
            mainLayoutPanel.RowStyles.Add(new RowStyle(SizeType.Absolute, 44F));
            mainLayoutPanel.RowStyles.Add(new RowStyle(SizeType.Percent, 100F));

            this.toolStrip1.Dock = DockStyle.Fill;
            this.toolStrip1.Margin = Padding.Empty;

            mainLayoutPanel.Controls.Add(titleBarPanel, 0, 0);
            mainLayoutPanel.Controls.Add(this.toolStrip1, 0, 1);
            mainLayoutPanel.Controls.Add(allowlistPanel, 0, 2);
            mainLayoutPanel.Controls.Add(deviceViewsPanel, 0, 3);
            this.Controls.Add(mainLayoutPanel);
            mainLayoutPanel.BringToFront();

            this.ColBlock.Visible = true;
            this.ViewMenuBlock.Visible = true;
            this.deviceGrid.DataError += deviceGrid_DataError;
            this.deviceGrid.CellValidating += deviceGrid_CellValidating;
            this.ClientSize = new Size(703, 402);
            this.MinimumSize = new Size(680, 390);
            this.BackColor = Color.FromArgb(11, 18, 30);
            mainLayoutPanel.BackColor = this.BackColor;
            deviceViewsPanel.BackColor = this.BackColor;
            allowedDevicesPanel.BackColor = this.BackColor;
            this.toolStrip1.BackColor = Color.FromArgb(17, 27, 42);
            this.toolStrip1.ForeColor = Color.FromArgb(225, 235, 245);
            this.toolStrip1.GripStyle = ToolStripGripStyle.Hidden;
            this.toolStrip1.Renderer = new ToolStripProfessionalRenderer(new SelfishNetDarkColorTable());
            this.toolStrip1.ImageScalingSize = new Size(18, 18);
            StyleToolStripButtons();
            this.StartPosition = FormStartPosition.CenterScreen;
            ShowDeviceView(0);
        }

        private void StyleToolStripButtons()
        {
            this.toolStrip1.BackColor = Color.FromArgb(17, 27, 42);
            this.toolStrip1.ForeColor = Color.FromArgb(240, 247, 253);
            foreach (ToolStripItem item in this.toolStrip1.Items)
            {
                ToolStripButton button = item as ToolStripButton;
                if (button == null)
                    continue;

                button.DisplayStyle = ToolStripItemDisplayStyle.ImageAndText;
                button.TextImageRelation = TextImageRelation.ImageBeforeText;
                button.ImageAlign = ContentAlignment.MiddleLeft;
                button.TextAlign = ContentAlignment.MiddleCenter;
                button.AutoSize = false;
                button.Size = new Size(112, 35);
                button.Margin = new Padding(3, 1, 3, 1);
                button.Padding = new Padding(7, 2, 7, 2);
                button.Font = new Font("Segoe UI", 8.5F, FontStyle.Bold);
                button.ForeColor = Color.FromArgb(240, 247, 253);
                button.BackColor = Color.FromArgb(36, 56, 78);
                button.ToolTipText = button.Text;
            }

            toolStripButton1.Text = "Scan";
            toolStripButton2.Text = "Start";
            toolStripButton3.Text = "Stop";
            toolStripButton4.Text = "Help";
        }

        private Button CreateNavigationButton(string text, int width)
        {
            Button button = new Button();
            button.Text = text;
            button.Size = new Size(width, 32);
            button.Margin = new Padding(2, 1, 2, 1);
            button.FlatStyle = FlatStyle.Flat;
            button.FlatAppearance.BorderSize = 1;
            button.FlatAppearance.BorderColor = Color.FromArgb(52, 76, 101);
            button.BackColor = Color.FromArgb(31, 48, 69);
            button.ForeColor = Color.FromArgb(225, 237, 247);
            button.UseVisualStyleBackColor = false;
            button.Font = new Font("Segoe UI", 8.5F, FontStyle.Regular);
            button.Cursor = Cursors.Hand;
            button.TabStop = true;
            return button;
        }

        private static void StyleModernGrid(DataGridView grid)
        {
            if (grid == null)
                return;

            grid.EnableHeadersVisualStyles = false;
            grid.BackgroundColor = Color.FromArgb(15, 23, 36);
            grid.GridColor = Color.FromArgb(42, 57, 76);
            grid.BorderStyle = BorderStyle.None;
            grid.CellBorderStyle = DataGridViewCellBorderStyle.SingleHorizontal;
            grid.ColumnHeadersBorderStyle = DataGridViewHeaderBorderStyle.None;
            grid.ColumnHeadersHeight = 32;
            grid.ColumnHeadersDefaultCellStyle.BackColor = Color.FromArgb(27, 42, 61);
            grid.ColumnHeadersDefaultCellStyle.ForeColor = Color.FromArgb(226, 237, 247);
            grid.ColumnHeadersDefaultCellStyle.SelectionBackColor = Color.FromArgb(27, 42, 61);
            grid.ColumnHeadersDefaultCellStyle.Font = new Font("Segoe UI", 8.5F, FontStyle.Bold);
            grid.DefaultCellStyle.BackColor = Color.FromArgb(15, 23, 36);
            grid.DefaultCellStyle.ForeColor = Color.FromArgb(220, 231, 242);
            grid.DefaultCellStyle.SelectionBackColor = Color.FromArgb(35, 70, 96);
            grid.DefaultCellStyle.SelectionForeColor = Color.White;
            grid.DefaultCellStyle.Font = new Font("Segoe UI", 8.5F, FontStyle.Regular);
            grid.AlternatingRowsDefaultCellStyle.BackColor = Color.FromArgb(19, 30, 45);
            grid.AlternatingRowsDefaultCellStyle.ForeColor = Color.FromArgb(220, 231, 242);
            grid.RowTemplate.Height = 27;
            foreach (DataGridViewColumn column in grid.Columns)
            {
                DataGridViewButtonColumn buttonColumn = column as DataGridViewButtonColumn;
                if (buttonColumn == null)
                    continue;

                buttonColumn.FlatStyle = FlatStyle.Flat;
                buttonColumn.DefaultCellStyle.BackColor = Color.FromArgb(37, 75, 103);
                buttonColumn.DefaultCellStyle.ForeColor = Color.FromArgb(247, 251, 255);
                buttonColumn.DefaultCellStyle.SelectionBackColor = Color.FromArgb(26, 111, 157);
                buttonColumn.DefaultCellStyle.SelectionForeColor = Color.White;
                buttonColumn.DefaultCellStyle.Font = new Font("Segoe UI", 8F, FontStyle.Bold);
            }
        }

        private DataGridView CreateManagedDevicesGrid(bool permanentList)
        {
            DataGridView grid = new DataGridView();
            grid.Dock = DockStyle.Fill;
            grid.AllowUserToAddRows = false;
            grid.AllowUserToDeleteRows = false;
            grid.AllowUserToResizeRows = false;
            grid.ReadOnly = true;
            grid.MultiSelect = false;
            grid.SelectionMode = DataGridViewSelectionMode.FullRowSelect;
            grid.RowHeadersVisible = false;
            grid.AutoSizeColumnsMode = DataGridViewAutoSizeColumnsMode.Fill;
            grid.BackgroundColor = SystemColors.Window;
            grid.BorderStyle = BorderStyle.None;
            grid.ColumnHeadersHeight = 30;
            grid.RowTemplate.Height = 28;

            grid.Columns.Add(new DataGridViewTextBoxColumn
            {
                Name = "DeviceName",
                HeaderText = "Device",
                FillWeight = 130,
                MinimumWidth = 100
            });
            grid.Columns.Add(new DataGridViewTextBoxColumn
            {
                Name = "IPv4",
                HeaderText = "IPv4",
                FillWeight = 80,
                MinimumWidth = 100
            });
            grid.Columns.Add(new DataGridViewTextBoxColumn
            {
                Name = "MacAddress",
                HeaderText = "MAC",
                FillWeight = 100,
                MinimumWidth = 110
            });
            if (permanentList)
            {
                grid.Columns.Add(new DataGridViewButtonColumn
                {
                    Name = "ReturnToBlocked",
                    HeaderText = "",
                    Text = "Return to Blocked",
                    UseColumnTextForButtonValue = true,
                    FillWeight = 78,
                    MinimumWidth = 120
                });
                grid.Columns.Add(new DataGridViewButtonColumn
                {
                    Name = "Allow",
                    HeaderText = "",
                    Text = "Allow",
                    UseColumnTextForButtonValue = true,
                    FillWeight = 48,
                    MinimumWidth = 72
                });
            }
            else
            {
                grid.Columns.Add(new DataGridViewButtonColumn
                {
                    Name = "Allow",
                    HeaderText = "",
                    Text = "Allow",
                    UseColumnTextForButtonValue = true,
                    FillWeight = 48,
                    MinimumWidth = 72
                });
            }
            return grid;
        }

        private void ShowDeviceView(int view)
        {
            if (allowedDevicesPanel == null || blockedDevicesGrid == null ||
                noInternetDevicesGrid == null || totalUsagePanel == null)
                return;

            // The fixed password protects entry to No Internet only.
            // Leaving that view and switching between ordinary views does not prompt.
            if (_activeDeviceView != 2 && view == 2 && !ConfirmNoInternetPassword())
                return;

            if (view < 0 || view > 3)
                return;

            _activeDeviceView = view;
            allowedDevicesPanel.Visible = view == 0;
            blockedDevicesGrid.Visible = view == 1;
            noInternetPanel.Visible = view == 2;
            totalUsagePanel.Visible = view == 3;

            Control active = view == 0
                ? (Control)allowedDevicesPanel
                : view == 1 ? (Control)blockedDevicesGrid
                : view == 2 ? (Control)noInternetPanel : (Control)totalUsagePanel;
            active.Dock = DockStyle.Fill;
            active.Visible = true;
            active.BringToFront();
            if (view == 2)
            {
                noInternetLayoutPanel.Dock = DockStyle.Fill;
                noInternetLayoutPanel.PerformLayout();
                noInternetDevicesGrid.PerformLayout();
            }
            if (view == 3)
            {
                totalUsageLayoutPanel.Dock = DockStyle.Fill;
                totalUsageLayoutPanel.PerformLayout();
                totalUsageGrid.PerformLayout();
                RefreshTotalUsageView();
            }
            deviceViewsPanel.PerformLayout();
            RefreshDeviceViews();
        }

        private void showMainButton_Click(object sender, EventArgs e)
        {
            ShowDeviceView(0);
        }

        private void showNoInternetButton_Click(object sender, EventArgs e)
        {
            ShowDeviceView(2);
        }

        private void showTotalUsageButton_Click(object sender, EventArgs e)
        {
            ShowDeviceView(3);
        }

        private void autoBlockNewDevicesCheckBox_CheckedChanged(object sender, EventArgs e)
        {
            if (loadingAutoBlockSetting || autoBlockNewDevicesCheckBox == null)
                return;

            if (cArp == null || nicNet == null)
            {
                autoBlockNewDevices = autoBlockNewDevicesCheckBox.Checked;
                return;
            }

            EnsureDeviceManagementSettingsLoaded();
            bool previous = autoBlockNewDevices;
            autoBlockNewDevices = autoBlockNewDevicesCheckBox.Checked;
            if (!PublishServiceConfiguration())
            {
                autoBlockNewDevices = previous;
                loadingAutoBlockSetting = true;
                try { autoBlockNewDevicesCheckBox.Checked = previous; }
                finally { loadingAutoBlockSetting = false; }
            }
        }

        private void addNoInternetIpButton_Click(object sender, EventArgs e)
        {
            string normalized;
            if (!TryNormalizeIpv4(noInternetIpTextBox.Text, out normalized))
            {
                MessageBox.Show(this, "Enter a valid unicast IPv4 address.",
                    "Invalid IPv4 address", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                noInternetIpTextBox.Focus();
                return;
            }

            if (cArp == null || nicNet == null || cArp.localIP == null || cArp.routerIP == null)
            {
                MessageBox.Show(this, "Select a network adapter first.",
                    "Network adapter required", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }

            string local = new IPAddress(cArp.localIP).ToString();
            string gateway = new IPAddress(cArp.routerIP).ToString();
            if (string.Equals(normalized, local, StringComparison.OrdinalIgnoreCase) ||
                string.Equals(normalized, gateway, StringComparison.OrdinalIgnoreCase) ||
                !IsAddressInSelectedSubnet(normalized))
            {
                MessageBox.Show(this, "The address must belong to this adapter's local IPv4 subnet and cannot be this PC or the gateway.",
                    "Address outside the selected network", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                noInternetIpTextBox.Focus();
                return;
            }

            MoveDeviceToNoInternet(normalized);
            if (noInternetDeviceIPv4.Contains(normalized))
            {
                noInternetIpTextBox.Clear();
                ShowDeviceView(2);
            }
        }

        private bool IsAddressInSelectedSubnet(string ipv4)
        {
            IPAddress target;
            if (!IPAddress.TryParse(ipv4, out target) ||
                target.AddressFamily != System.Net.Sockets.AddressFamily.InterNetwork ||
                nicNet == null)
                return false;

            byte[] targetBytes = target.GetAddressBytes();
            foreach (UnicastIPAddressInformation unicast in nicNet.GetIPProperties().UnicastAddresses)
            {
                if (unicast.Address.AddressFamily != System.Net.Sockets.AddressFamily.InterNetwork ||
                    unicast.IPv4Mask == null)
                    continue;

                byte[] localBytes = unicast.Address.GetAddressBytes();
                byte[] maskBytes = unicast.IPv4Mask.GetAddressBytes();
                bool matches = true;
                for (int i = 0; i < targetBytes.Length; i++)
                {
                    if ((targetBytes[i] & maskBytes[i]) != (localBytes[i] & maskBytes[i]))
                    {
                        matches = false;
                        break;
                    }
                }
                if (matches)
                    return true;
            }
            return false;
        }

        private void ManagedDevicesGrid_CellContentClick(object sender, DataGridViewCellEventArgs e)
        {
            DataGridView grid = sender as DataGridView;
            if (grid == null || e.RowIndex < 0 || e.ColumnIndex < 0)
                return;

            object value = grid.Rows[e.RowIndex].Cells["IPv4"].Value;
            if (value == null)
                return;

            string ipv4 = value.ToString();
            string action = grid.Columns[e.ColumnIndex].Name;
            if (grid == blockedDevicesGrid)
            {
                if (action == "Allow")
                    AllowDeviceFromBlockedWindow(ipv4);
            }
            else if (grid == noInternetDevicesGrid)
            {
                if (action == "ReturnToBlocked")
                    MoveDeviceToBlocked(ipv4);
                else if (action == "Allow")
                    AllowDeviceFromNoInternet(ipv4);
            }
        }

        private void AddOrUpdateManagedDeviceRow(DataGridView grid, PC device, string ipv4, bool permanentList)
        {
            if (grid == null || string.IsNullOrWhiteSpace(ipv4))
                return;

            DataGridViewRow row = null;
            foreach (DataGridViewRow existing in grid.Rows)
            {
                object current = existing.Cells["IPv4"].Value;
                if (current != null && string.Equals(current.ToString(), ipv4, StringComparison.OrdinalIgnoreCase))
                {
                    row = existing;
                    break;
                }
            }

            if (row == null)
            {
                int index = grid.Rows.Add();
                row = grid.Rows[index];
            }

            string name = NormalizeDeviceDisplayName(device == null ? null : device.name);
            if (string.IsNullOrWhiteSpace(name) ||
                string.Equals(name, "noname", StringComparison.OrdinalIgnoreCase))
                name = BuildDeviceFallbackName(ipv4);

            string mac = device == null || device.mac == null ||
                device.mac.Equals(System.Net.NetworkInformation.PhysicalAddress.None)
                ? ""
                : device.mac.ToString();

            row.Cells["DeviceName"].Value = name;
            row.Cells["DeviceName"].ToolTipText = name;
            row.Cells["IPv4"].Value = ipv4;
            row.Cells["MacAddress"].Value = mac;
            row.Tag = ipv4;
        }

        private void RemoveManagedDeviceRow(DataGridView grid, string ipv4)
        {
            if (grid == null)
                return;

            foreach (DataGridViewRow row in grid.Rows)
            {
                object value = row.Cells["IPv4"].Value;
                if (value != null && string.Equals(value.ToString(), ipv4, StringComparison.OrdinalIgnoreCase))
                {
                    grid.Rows.Remove(row);
                    return;
                }
            }
        }

        private void UpdateManagedDeviceName(DataGridView grid, string ipv4, string name)
        {
            if (grid == null || string.IsNullOrWhiteSpace(name))
                return;

            foreach (DataGridViewRow row in grid.Rows)
            {
                object value = row.Cells["IPv4"].Value;
                if (value != null && string.Equals(value.ToString(), ipv4, StringComparison.OrdinalIgnoreCase))
                {
                    row.Cells["DeviceName"].Value = NormalizeDeviceDisplayName(name);
                    row.Cells["DeviceName"].ToolTipText = NormalizeDeviceDisplayName(name);
                }
            }
        }

        private void UpdateAllowedDeviceName(string ipv4, string name)
        {
            if (deviceGrid == null || string.IsNullOrWhiteSpace(name))
                return;

            foreach (DataGridViewRow row in deviceGrid.Rows)
            {
                object value = row.Cells[1].Value;
                if (value != null && string.Equals(value.ToString(), ipv4, StringComparison.OrdinalIgnoreCase))
                {
                    row.Cells[0].Value = NormalizeDeviceDisplayName(name);
                    row.Cells[0].ToolTipText = NormalizeDeviceDisplayName(name);
                }
            }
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
            if (this.cArp == null || this.pcs == null || this.deviceGrid.Rows.Count == 0)
            {
                return;
            }

            bool allowlistEnabled = IsAllowlistModeEnabled;
            UpdateEngineAccessPolicy();

            for (int index = 0; index < this.deviceGrid.Rows.Count; index++)
            {
                DataGridViewRow node = this.deviceGrid.Rows[index];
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

        private void deviceGrid_DataError(object sender, DataGridViewDataErrorEventArgs e)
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
