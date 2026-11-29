using System;
using System.Drawing;
using System.Net.NetworkInformation;
using System.Windows.Forms;

namespace SelfishNet
{
    internal sealed class BlockedDevicesForm : Form
    {
        private readonly DataGridView _grid;
        private readonly Action<string> _allowRequested;

        internal BlockedDevicesForm(Action<string> allowRequested)
        {
            _allowRequested = allowRequested;
            Text = "KafiaNet SelfishNet - Blocked devices";
            StartPosition = FormStartPosition.CenterParent;
            Size = new Size(560, 340);
            MinimumSize = new Size(440, 250);
            ShowInTaskbar = true;

            _grid = new DataGridView();
            _grid.Dock = DockStyle.Fill;
            _grid.AllowUserToAddRows = false;
            _grid.AllowUserToDeleteRows = false;
            _grid.AllowUserToResizeRows = false;
            _grid.ReadOnly = true;
            _grid.MultiSelect = false;
            _grid.SelectionMode = DataGridViewSelectionMode.FullRowSelect;
            _grid.RowHeadersVisible = false;
            _grid.AutoSizeColumnsMode = DataGridViewAutoSizeColumnsMode.Fill;
            _grid.Columns.Add(new DataGridViewTextBoxColumn
            {
                Name = "DeviceName",
                HeaderText = "Device",
                FillWeight = 115
            });
            _grid.Columns.Add(new DataGridViewTextBoxColumn
            {
                Name = "IPv4",
                HeaderText = "IPv4",
                FillWeight = 80
            });
            _grid.Columns.Add(new DataGridViewTextBoxColumn
            {
                Name = "MacAddress",
                HeaderText = "MAC",
                FillWeight = 100
            });
            _grid.Columns.Add(new DataGridViewButtonColumn
            {
                Name = "Allow",
                HeaderText = "",
                Text = "Allow",
                UseColumnTextForButtonValue = true,
                FillWeight = 48
            });
            _grid.CellContentClick += Grid_CellContentClick;
            Controls.Add(_grid);
        }

        internal int DeviceCount
        {
            get { return _grid.Rows.Count; }
        }

        internal void AddOrUpdateDevice(PC device, string ipv4)
        {
            if (string.IsNullOrWhiteSpace(ipv4))
                return;

            DataGridViewRow row = FindRow(ipv4);
            if (row == null)
            {
                int index = _grid.Rows.Add();
                row = _grid.Rows[index];
            }

            string name = device == null || string.IsNullOrWhiteSpace(device.name)
                ? "Unknown device"
                : device.name;
            string mac = device == null || device.mac == null ||
                device.mac.Equals(PhysicalAddress.None)
                ? ""
                : device.mac.ToString();

            row.Cells["DeviceName"].Value = name;
            row.Cells["IPv4"].Value = ipv4;
            row.Cells["MacAddress"].Value = mac;
            row.Tag = ipv4;
        }

        internal void RemoveDevice(string ipv4)
        {
            DataGridViewRow row = FindRow(ipv4);
            if (row != null && !row.IsNewRow)
                _grid.Rows.Remove(row);
        }

        internal void UpdateDeviceName(string ipv4, string name)
        {
            DataGridViewRow row = FindRow(ipv4);
            if (row != null && !string.IsNullOrWhiteSpace(name))
                row.Cells["DeviceName"].Value = name;
        }

        internal bool ContainsDevice(string ipv4)
        {
            return FindRow(ipv4) != null;
        }

        internal string[] GetDeviceAddresses()
        {
            System.Collections.Generic.List<string> addresses =
                new System.Collections.Generic.List<string>();

            foreach (DataGridViewRow row in _grid.Rows)
            {
                if (row.IsNewRow)
                    continue;

                object value = row.Cells["IPv4"].Value;
                if (value != null)
                    addresses.Add(value.ToString());
            }

            return addresses.ToArray();
        }

        private DataGridViewRow FindRow(string ipv4)
        {
            foreach (DataGridViewRow row in _grid.Rows)
            {
                if (row.IsNewRow)
                    continue;

                object value = row.Cells["IPv4"].Value;
                if (value != null && string.Equals(
                    value.ToString(), ipv4, StringComparison.OrdinalIgnoreCase))
                    return row;
            }
            return null;
        }

        private void Grid_CellContentClick(object sender, DataGridViewCellEventArgs e)
        {
            if (e.RowIndex < 0 || e.ColumnIndex < 0 ||
                _grid.Columns[e.ColumnIndex].Name != "Allow")
                return;

            object value = _grid.Rows[e.RowIndex].Cells["IPv4"].Value;
            if (value == null || _allowRequested == null)
                return;

            _allowRequested(value.ToString());
        }
    }
}
