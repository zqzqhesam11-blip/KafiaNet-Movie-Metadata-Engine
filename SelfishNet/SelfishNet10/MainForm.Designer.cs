using DataGridViewNumericUpDownElements;
using System;
using System.ComponentModel;
using System.Drawing;
using System.Windows.Forms;

namespace SelfishNet
{
    partial class MainForm
    {
		/// <summary>
		/// Required designer variable.
		/// </summary>
		private ToolStripMenuItem ViewMenuDownloadCap;

		private ToolStripMenuItem ViewMenuUploadCap;

		private ToolStripButton toolStripButton4;

		private DataGridViewTextBoxColumn ColPCName;

		private DataGridViewTextBoxColumn ColPCIP;

		private DataGridViewTextBoxColumn ColPCMac;

		private DataGridViewTextBoxColumn ColDownload;

		private DataGridViewTextBoxColumn ColUpload;

		private DataGridViewTextBoxColumn ColDownCap;

		private DataGridViewTextBoxColumn ColUploadCap;

		private DataGridViewCheckBoxColumn ColBlock;

		private DataGridViewCheckBoxColumn ColSpoof;

		private DataGridViewTextBoxColumn ColTotalUsage;

		private System.Windows.Forms.Timer timerDiscovery;

		public int timerStatCount;

		private System.Windows.Forms.Timer timer1;

		private System.Windows.Forms.Timer timer2;

		private System.Windows.Forms.Timer timerSpoof;

		private ToolStrip toolStrip1;

		private ToolStripButton toolStripButton1;

		private ToolStripButton toolStripButton2;

		private ToolStripButton toolStripButton3;

		private ToolStripSeparator toolStripSeparator1;

		private ToolStripSeparator toolStripSeparator2;

		private DataGridView deviceGrid;

		private System.Windows.Forms.ContextMenuStrip ContextMenuViews;

		private ToolStripMenuItem ViewMenuIP;

		private ToolStripMenuItem ViewMenuMAC;

		private ToolStripMenuItem ViewMenuDownload;

		private ToolStripMenuItem ViewMenuUpload;

		private ToolStripMenuItem ViewMenuBlock;

		private ToolStripMenuItem ViewMenuSpoof;

		private ImageList imageList1;

		private System.Windows.Forms.Timer timer3;

		private IContainer components;

		/// <summary>
		/// Clean up any resources being used.
		/// </summary>
		/// <param name="disposing">true if managed resources should be disposed; otherwise, false.</param>
		protected override void Dispose(bool disposing)
        {
            if (disposing && (components != null))
            {
                components.Dispose();
            }
            base.Dispose(disposing);
        }

		#region Windows Form Designer generated code

		/// <summary>
		/// Required method for Designer support - do not modify
		/// the contents of this method with the code editor.
		/// </summary>
		public void InitializeComponent()
		{
            this.components = new System.ComponentModel.Container();
            System.ComponentModel.ComponentResourceManager resources = new System.ComponentModel.ComponentResourceManager(typeof(MainForm));
            this.toolStrip1 = new System.Windows.Forms.ToolStrip();
            this.toolStripButton1 = new System.Windows.Forms.ToolStripButton();
            this.toolStripSeparator1 = new System.Windows.Forms.ToolStripSeparator();
            this.toolStripButton2 = new System.Windows.Forms.ToolStripButton();
            this.toolStripSeparator2 = new System.Windows.Forms.ToolStripSeparator();
            this.toolStripButton3 = new System.Windows.Forms.ToolStripButton();
            this.toolStripButton4 = new System.Windows.Forms.ToolStripButton();
            this.deviceGrid = new System.Windows.Forms.DataGridView();
            this.ColPCName = new System.Windows.Forms.DataGridViewTextBoxColumn();
            this.ColPCIP = new System.Windows.Forms.DataGridViewTextBoxColumn();
            this.ColPCMac = new System.Windows.Forms.DataGridViewTextBoxColumn();
            this.ColDownload = new System.Windows.Forms.DataGridViewTextBoxColumn();
            this.ColUpload = new System.Windows.Forms.DataGridViewTextBoxColumn();
            this.ColDownCap = new System.Windows.Forms.DataGridViewTextBoxColumn();
            this.ColUploadCap = new System.Windows.Forms.DataGridViewTextBoxColumn();
            this.ColBlock = new System.Windows.Forms.DataGridViewCheckBoxColumn();
            this.ColSpoof = new System.Windows.Forms.DataGridViewCheckBoxColumn();
            this.ColTotalUsage = new System.Windows.Forms.DataGridViewTextBoxColumn();
            this.ContextMenuViews = new System.Windows.Forms.ContextMenuStrip(this.components);
            this.ViewMenuIP = new System.Windows.Forms.ToolStripMenuItem();
            this.ViewMenuMAC = new System.Windows.Forms.ToolStripMenuItem();
            this.ViewMenuDownload = new System.Windows.Forms.ToolStripMenuItem();
            this.ViewMenuUpload = new System.Windows.Forms.ToolStripMenuItem();
            this.ViewMenuDownloadCap = new System.Windows.Forms.ToolStripMenuItem();
            this.ViewMenuUploadCap = new System.Windows.Forms.ToolStripMenuItem();
            this.ViewMenuBlock = new System.Windows.Forms.ToolStripMenuItem();
            this.ViewMenuSpoof = new System.Windows.Forms.ToolStripMenuItem();
            this.imageList1 = new System.Windows.Forms.ImageList(this.components);
            this.timer1 = new System.Windows.Forms.Timer(this.components);
            this.timer2 = new System.Windows.Forms.Timer(this.components);
            this.timerSpoof = new System.Windows.Forms.Timer(this.components);
            this.timerDiscovery = new System.Windows.Forms.Timer(this.components);
            this.toolStrip1.SuspendLayout();
            ((System.ComponentModel.ISupportInitialize)(this.deviceGrid)).BeginInit();
            this.ContextMenuViews.SuspendLayout();
            this.SuspendLayout();
            // 
            // toolStrip1
            // 
            this.toolStrip1.ImageScalingSize = new System.Drawing.Size(32, 32);
            this.toolStrip1.Items.AddRange(new System.Windows.Forms.ToolStripItem[] {
            this.toolStripButton1,
            this.toolStripSeparator1,
            this.toolStripButton2,
            this.toolStripSeparator2,
            this.toolStripButton3,
            this.toolStripButton4});
            this.toolStrip1.Location = new System.Drawing.Point(0, 0);
            this.toolStrip1.Name = "toolStrip1";
            this.toolStrip1.Size = new System.Drawing.Size(703, 39);
            this.toolStrip1.TabIndex = 0;
            this.toolStrip1.Text = "toolStrip1";
            // 
            // toolStripButton1
            // 
            this.toolStripButton1.DisplayStyle = System.Windows.Forms.ToolStripItemDisplayStyle.Image;
            this.toolStripButton1.Image = global::Properties.Resources.search;
            this.toolStripButton1.ImageTransparentColor = System.Drawing.Color.Magenta;
            this.toolStripButton1.Name = "toolStripButton1";
            this.toolStripButton1.Size = new System.Drawing.Size(36, 36);
            this.toolStripButton1.Text = "Network Discovery";
            this.toolStripButton1.Click += new System.EventHandler(this.toolStripButton1_Click);
            // 
            // toolStripSeparator1
            // 
            this.toolStripSeparator1.Name = "toolStripSeparator1";
            this.toolStripSeparator1.Size = new System.Drawing.Size(6, 39);
            // 
            // toolStripButton2
            // 
            this.toolStripButton2.DisplayStyle = System.Windows.Forms.ToolStripItemDisplayStyle.Image;
            this.toolStripButton2.Image = global::Properties.Resources.play;
            this.toolStripButton2.ImageTransparentColor = System.Drawing.Color.Magenta;
            this.toolStripButton2.Name = "toolStripButton2";
            this.toolStripButton2.Size = new System.Drawing.Size(36, 36);
            this.toolStripButton2.Text = "Start redirecting-spoofing";
            this.toolStripButton2.Click += new System.EventHandler(this.toolStripButton2_Click);
            // 
            // toolStripSeparator2
            // 
            this.toolStripSeparator2.Name = "toolStripSeparator2";
            this.toolStripSeparator2.Size = new System.Drawing.Size(6, 39);
            // 
            // toolStripButton3
            // 
            this.toolStripButton3.DisplayStyle = System.Windows.Forms.ToolStripItemDisplayStyle.Image;
            this.toolStripButton3.Image = global::Properties.Resources.pause;
            this.toolStripButton3.ImageTransparentColor = System.Drawing.Color.Magenta;
            this.toolStripButton3.Name = "toolStripButton3";
            this.toolStripButton3.Size = new System.Drawing.Size(36, 36);
            this.toolStripButton3.Text = "stop redirecting- spoofing";
            this.toolStripButton3.Click += new System.EventHandler(this.toolStripButton3_Click);
            // 
            // toolStripButton4
            // 
            this.toolStripButton4.Alignment = System.Windows.Forms.ToolStripItemAlignment.Right;
            this.toolStripButton4.DisplayStyle = System.Windows.Forms.ToolStripItemDisplayStyle.Image;
            this.toolStripButton4.ImageTransparentColor = System.Drawing.Color.Magenta;
            this.toolStripButton4.Name = "toolStripButton4";
            this.toolStripButton4.Size = new System.Drawing.Size(23, 36);
            this.toolStripButton4.Text = "Help";
            this.toolStripButton4.Click += new System.EventHandler(this.toolStripButton4_Click);
            // 
            // deviceGrid
            // 
            this.deviceGrid.AllowUserToAddRows = false;
            this.deviceGrid.AllowUserToDeleteRows = false;
            this.deviceGrid.AllowUserToOrderColumns = true;
            this.deviceGrid.AllowUserToResizeRows = false;
            this.deviceGrid.AutoSizeColumnsMode = System.Windows.Forms.DataGridViewAutoSizeColumnsMode.Fill;
            this.deviceGrid.AutoSizeRowsMode = System.Windows.Forms.DataGridViewAutoSizeRowsMode.AllCells;
            this.deviceGrid.BorderStyle = System.Windows.Forms.BorderStyle.Fixed3D;
            this.deviceGrid.CellBorderStyle = System.Windows.Forms.DataGridViewCellBorderStyle.RaisedHorizontal;
            this.deviceGrid.ColumnHeadersBorderStyle = System.Windows.Forms.DataGridViewHeaderBorderStyle.Single;
            this.deviceGrid.ColumnHeadersHeight = 35;
            this.deviceGrid.Columns.AddRange(new System.Windows.Forms.DataGridViewColumn[] {
            this.ColPCName,
            this.ColPCIP,
            this.ColPCMac,
            this.ColDownload,
            this.ColUpload,
            this.ColDownCap,
            this.ColUploadCap,
            this.ColBlock,
            this.ColSpoof,
            this.ColTotalUsage});
            this.deviceGrid.ContextMenuStrip = this.ContextMenuViews;
            this.deviceGrid.Dock = System.Windows.Forms.DockStyle.Fill;
            this.deviceGrid.EditMode = System.Windows.Forms.DataGridViewEditMode.EditOnEnter;
            this.deviceGrid.Location = new System.Drawing.Point(0, 39);
            this.deviceGrid.Name = "deviceGrid";
            this.deviceGrid.RowHeadersVisible = false;
            this.deviceGrid.ShowCellErrors = false;
            this.deviceGrid.ShowCellToolTips = false;
            this.deviceGrid.ShowEditingIcon = false;
            this.deviceGrid.ShowRowErrors = false;
            this.deviceGrid.Size = new System.Drawing.Size(703, 363);
            this.deviceGrid.TabIndex = 1;
            this.deviceGrid.CellPainting += new System.Windows.Forms.DataGridViewCellPaintingEventHandler(this.deviceGrid_CellPainting);
            this.deviceGrid.CellValueChanged += new System.Windows.Forms.DataGridViewCellEventHandler(this.deviceGrid_CellValueChanged);
            this.deviceGrid.CurrentCellDirtyStateChanged += new System.EventHandler(this.deviceGrid_CurrentCellDirtyStateChanged);
            // 
            // ColPCName
            // 
            this.ColPCName.AutoSizeMode = System.Windows.Forms.DataGridViewAutoSizeColumnMode.Fill;
            this.ColPCName.FillWeight = 180.4366F;
            this.ColPCName.HeaderText = "PC Name";
            this.ColPCName.MinimumWidth = 40;
            this.ColPCName.Name = "ColPCName";
            this.ColPCName.ReadOnly = true;
            this.ColPCName.SortMode = System.Windows.Forms.DataGridViewColumnSortMode.NotSortable;
            // 
            // ColPCIP
            // 
            this.ColPCIP.AutoSizeMode = System.Windows.Forms.DataGridViewAutoSizeColumnMode.Fill;
            this.ColPCIP.FillWeight = 119.7174F;
            this.ColPCIP.HeaderText = "IP";
            this.ColPCIP.MinimumWidth = 35;
            this.ColPCIP.Name = "ColPCIP";
            this.ColPCIP.ReadOnly = true;
            this.ColPCIP.SortMode = System.Windows.Forms.DataGridViewColumnSortMode.NotSortable;
            // 
            // ColPCMac
            // 
            this.ColPCMac.AutoSizeMode = System.Windows.Forms.DataGridViewAutoSizeColumnMode.Fill;
            this.ColPCMac.FillWeight = 106.599F;
            this.ColPCMac.HeaderText = "MAC";
            this.ColPCMac.MinimumWidth = 35;
            this.ColPCMac.Name = "ColPCMac";
            this.ColPCMac.ReadOnly = true;
            this.ColPCMac.SortMode = System.Windows.Forms.DataGridViewColumnSortMode.NotSortable;
            // 
            // ColDownload
            // 
            this.ColDownload.AutoSizeMode = System.Windows.Forms.DataGridViewAutoSizeColumnMode.Fill;
            this.ColDownload.FillWeight = 74.57431F;
            this.ColDownload.HeaderText = "Download KB/s";
            this.ColDownload.MinimumWidth = 20;
            this.ColDownload.Name = "ColDownload";
            this.ColDownload.ReadOnly = true;
            this.ColDownload.SortMode = System.Windows.Forms.DataGridViewColumnSortMode.NotSortable;
            // 
            // ColUpload
            // 
            this.ColUpload.AutoSizeMode = System.Windows.Forms.DataGridViewAutoSizeColumnMode.Fill;
            this.ColUpload.FillWeight = 70.42757F;
            this.ColUpload.HeaderText = "Upload KB/s";
            this.ColUpload.MinimumWidth = 20;
            this.ColUpload.Name = "ColUpload";
            this.ColUpload.ReadOnly = true;
            this.ColUpload.SortMode = System.Windows.Forms.DataGridViewColumnSortMode.NotSortable;
            // 
            // ColDownCap
            // 
            this.ColDownCap.AutoSizeMode = System.Windows.Forms.DataGridViewAutoSizeColumnMode.Fill;
            this.ColDownCap.FillWeight = 62F;
            this.ColDownCap.HeaderText = "Download Limit";
            this.ColDownCap.MinimumWidth = 66;
            this.ColDownCap.Name = "ColDownCap";
            this.ColDownCap.ValueType = typeof(int);
            this.ColDownCap.DefaultCellStyle.Alignment = System.Windows.Forms.DataGridViewContentAlignment.MiddleCenter;
            this.ColDownCap.DefaultCellStyle.NullValue = 0;
            // 
            // ColUploadCap
            // 
            this.ColUploadCap.AutoSizeMode = System.Windows.Forms.DataGridViewAutoSizeColumnMode.Fill;
            this.ColUploadCap.FillWeight = 62F;
            this.ColUploadCap.HeaderText = "Upload Limit";
            this.ColUploadCap.MinimumWidth = 66;
            this.ColUploadCap.Name = "ColUploadCap";
            this.ColUploadCap.ValueType = typeof(int);
            this.ColUploadCap.DefaultCellStyle.Alignment = System.Windows.Forms.DataGridViewContentAlignment.MiddleCenter;
            this.ColUploadCap.DefaultCellStyle.NullValue = 0;
            // 
            // ColBlock
            // 
            this.ColBlock.AutoSizeMode = System.Windows.Forms.DataGridViewAutoSizeColumnMode.Fill;
            this.ColBlock.FalseValue = false;
            this.ColBlock.FillWeight = 48.2451F;
            this.ColBlock.HeaderText = "Block";
            this.ColBlock.MinimumWidth = 10;
            this.ColBlock.Name = "ColBlock";
            this.ColBlock.Resizable = System.Windows.Forms.DataGridViewTriState.True;
            this.ColBlock.TrueValue = true;
            // 
            // ColSpoof
            // 
            this.ColSpoof.AutoSizeMode = System.Windows.Forms.DataGridViewAutoSizeColumnMode.Fill;
            this.ColSpoof.FalseValue = false;
            this.ColSpoof.HeaderText = "Spoof";
            this.ColSpoof.MinimumWidth = 10;
            this.ColSpoof.Name = "ColSpoof";
            this.ColSpoof.Resizable = System.Windows.Forms.DataGridViewTriState.True;
            this.ColSpoof.TrueValue = true;
            this.ColSpoof.Visible = false;
            // 
            // ColTotalUsage
            // 
            this.ColTotalUsage.AutoSizeMode = System.Windows.Forms.DataGridViewAutoSizeColumnMode.Fill;
            this.ColTotalUsage.FillWeight = 64F;
            this.ColTotalUsage.HeaderText = "Total Usage";
            this.ColTotalUsage.MinimumWidth = 62;
            this.ColTotalUsage.Name = "ColTotalUsage";
            this.ColTotalUsage.ReadOnly = true;
            this.ColTotalUsage.SortMode = System.Windows.Forms.DataGridViewColumnSortMode.NotSortable;
            // 
            // ContextMenuViews
            // 
            this.ContextMenuViews.Items.AddRange(new System.Windows.Forms.ToolStripItem[] {
            this.ViewMenuIP,
            this.ViewMenuMAC,
            this.ViewMenuDownload,
            this.ViewMenuUpload,
            this.ViewMenuDownloadCap,
            this.ViewMenuUploadCap,
            this.ViewMenuBlock,
            this.ViewMenuSpoof});
            this.ContextMenuViews.Name = "ContextMenuViews";
            this.ContextMenuViews.Size = new System.Drawing.Size(153, 180);
            this.ContextMenuViews.Text = "Columns Views";
            // 
            // ViewMenuIP
            // 
            this.ViewMenuIP.Checked = true;
            this.ViewMenuIP.CheckOnClick = true;
            this.ViewMenuIP.CheckState = System.Windows.Forms.CheckState.Checked;
            this.ViewMenuIP.Name = "ViewMenuIP";
            this.ViewMenuIP.Size = new System.Drawing.Size(152, 22);
            this.ViewMenuIP.Text = "IP";
            this.ViewMenuIP.CheckStateChanged += new System.EventHandler(this.ViewMenuIP_CheckStateChanged);
            // 
            // ViewMenuMAC
            // 
            this.ViewMenuMAC.Checked = true;
            this.ViewMenuMAC.CheckOnClick = true;
            this.ViewMenuMAC.CheckState = System.Windows.Forms.CheckState.Checked;
            this.ViewMenuMAC.Name = "ViewMenuMAC";
            this.ViewMenuMAC.Size = new System.Drawing.Size(152, 22);
            this.ViewMenuMAC.Text = "MAC";
            this.ViewMenuMAC.CheckStateChanged += new System.EventHandler(this.ViewMenuMAC_CheckStateChanged);
            // 
            // ViewMenuDownload
            // 
            this.ViewMenuDownload.Checked = true;
            this.ViewMenuDownload.CheckOnClick = true;
            this.ViewMenuDownload.CheckState = System.Windows.Forms.CheckState.Checked;
            this.ViewMenuDownload.Name = "ViewMenuDownload";
            this.ViewMenuDownload.Size = new System.Drawing.Size(152, 22);
            this.ViewMenuDownload.Text = "Download";
            this.ViewMenuDownload.CheckStateChanged += new System.EventHandler(this.ViewMenuDownload_CheckStateChanged);
            // 
            // ViewMenuUpload
            // 
            this.ViewMenuUpload.Checked = true;
            this.ViewMenuUpload.CheckOnClick = true;
            this.ViewMenuUpload.CheckState = System.Windows.Forms.CheckState.Checked;
            this.ViewMenuUpload.Name = "ViewMenuUpload";
            this.ViewMenuUpload.Size = new System.Drawing.Size(152, 22);
            this.ViewMenuUpload.Text = "Upload";
            this.ViewMenuUpload.CheckStateChanged += new System.EventHandler(this.ViewMenuUpload_CheckStateChanged);
            // 
            // ViewMenuDownloadCap
            // 
            this.ViewMenuDownloadCap.Checked = true;
            this.ViewMenuDownloadCap.CheckOnClick = true;
            this.ViewMenuDownloadCap.CheckState = System.Windows.Forms.CheckState.Checked;
            this.ViewMenuDownloadCap.Name = "ViewMenuDownloadCap";
            this.ViewMenuDownloadCap.Size = new System.Drawing.Size(152, 22);
            this.ViewMenuDownloadCap.Text = "Download Cap";
            this.ViewMenuDownloadCap.CheckStateChanged += new System.EventHandler(this.DownloadCapToolStripMenuItem_CheckStateChanged);
            this.ViewMenuDownloadCap.Click += new System.EventHandler(this.DownloadCapToolStripMenuItem_Click);
            // 
            // ViewMenuUploadCap
            // 
            this.ViewMenuUploadCap.Checked = true;
            this.ViewMenuUploadCap.CheckState = System.Windows.Forms.CheckState.Checked;
            this.ViewMenuUploadCap.Name = "ViewMenuUploadCap";
            this.ViewMenuUploadCap.Size = new System.Drawing.Size(152, 22);
            this.ViewMenuUploadCap.Text = "Upload Cap";
            this.ViewMenuUploadCap.CheckStateChanged += new System.EventHandler(this.uploadCapToolStripMenuItem_CheckStateChanged);
            // 
            // ViewMenuBlock
            // 
            this.ViewMenuBlock.Checked = true;
            this.ViewMenuBlock.CheckOnClick = true;
            this.ViewMenuBlock.CheckState = System.Windows.Forms.CheckState.Checked;
            this.ViewMenuBlock.Name = "ViewMenuBlock";
            this.ViewMenuBlock.Size = new System.Drawing.Size(152, 22);
            this.ViewMenuBlock.Text = "Block";
            this.ViewMenuBlock.CheckStateChanged += new System.EventHandler(this.ViewMenuBlock_CheckStateChanged);
            // 
            // ViewMenuSpoof
            // 
            this.ViewMenuSpoof.CheckOnClick = true;
            this.ViewMenuSpoof.Name = "ViewMenuSpoof";
            this.ViewMenuSpoof.Size = new System.Drawing.Size(152, 22);
            this.ViewMenuSpoof.Text = "Spoofed";
            this.ViewMenuSpoof.CheckStateChanged += new System.EventHandler(this.ViewMenuSpoof_CheckStateChanged);
            // 
            // imageList1
            // 
            this.imageList1.ImageStream = ((System.Windows.Forms.ImageListStreamer)(resources.GetObject("imageList1.ImageStream")));
            this.imageList1.TransparentColor = System.Drawing.Color.White;
            this.imageList1.Images.SetKeyName(0, "circle.png");
            this.imageList1.Images.SetKeyName(1, "router.png");
            // 
            // timer1
            // 
            this.timer1.Tick += new System.EventHandler(this.timer1_Tick);
            // 
            // timer2
            // 
            this.timer2.Tick += new System.EventHandler(this.timer2_Tick);
            // 
            // timerSpoof
            // 
            this.timerSpoof.Tick += new System.EventHandler(this.timerSpoof_Tick);
            // 
            // timerDiscovery
            // 
            this.timerDiscovery.Interval = 600000;
            // 
            // MainForm
            // 
            this.AutoScaleDimensions = new System.Drawing.SizeF(6F, 13F);
            this.AutoScaleMode = System.Windows.Forms.AutoScaleMode.Font;
            this.ClientSize = new System.Drawing.Size(703, 402);
            this.Controls.Add(this.deviceGrid);
            this.Controls.Add(this.toolStrip1);
            this.FormBorderStyle = System.Windows.Forms.FormBorderStyle.None;
            this.MaximizeBox = false;
            this.Name = "MainForm";
            this.Text = "KafiaNet SelfishNet v1.3.0";
            this.FormClosing += new System.Windows.Forms.FormClosingEventHandler(this.MainForm_FormClosing);
            this.Load += new System.EventHandler(this.MainForm_Load);
            this.Resize += new System.EventHandler(this.MainForm_Resize);
            this.toolStrip1.ResumeLayout(false);
            this.toolStrip1.PerformLayout();
            ((System.ComponentModel.ISupportInitialize)(this.deviceGrid)).EndInit();
            this.ContextMenuViews.ResumeLayout(false);
            this.ResumeLayout(false);
            this.PerformLayout();

		}
        #endregion
    }
}
