using System;
using System.Drawing;
using System.Net;
using System.IO;
using System.Net.NetworkInformation;
using System.Security.Cryptography;
using System.Globalization;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Runtime.InteropServices;

namespace SelfishNet
{
    public partial class MainForm
    {
        private const int WmHotKey = 0x0312;
        private const int WmNcLButtonDown = 0x00A1;
        private const int HtCaption = 0x0002;
        private const int UnlockHotKeyId = 0x4B4E;
        private const uint ModAlt = 0x0001;
        private const uint ModControl = 0x0002;
        private const uint ModShift = 0x0004;
        private const uint ModNoRepeat = 0x4000;
        private const uint VkF9 = 0x78;
        private const int PasswordIterations = 310000;
        private const int PasswordHashLength = 32;

        private const string PasswordVerifierFormat = "KAFIA-PBKDF2-SHA1-DPAPI";
        private static readonly byte[] PasswordEntropy =
            Encoding.UTF8.GetBytes("KafiaNet.SelfishNet.UnlockVerifier.v1");

        private bool _startHiddenOnLaunch;
        private bool _allowExitWithoutConfiguredPassword;
        private bool _unlockHotkeyRegistered;
        private bool _unlockPromptOpen;
        private bool _shutdownCleanupDone;
        private int _passwordFailures;
        private DateTime _passwordBlockedUntilUtc = DateTime.MinValue;

        private bool UnlockHotkeyRegistered
        {
            get { return _unlockHotkeyRegistered; }
        }

        private string SecurityDirectory
        {
            get
            {
                return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "KafiaNetSelfishNet");
            }
        }

        private string PasswordVerifierPath
        {
            get { return Path.Combine(SecurityDirectory, "unlock.v1"); }
        }

        private string SelectedAdapterPath
        {
            get { return Path.Combine(SecurityDirectory, "adapter.id"); }
        }

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool RegisterHotKey(IntPtr hWnd, int id, uint fsModifiers, uint vk);

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool UnregisterHotKey(IntPtr hWnd, int id);

        [DllImport("user32.dll")]
        private static extern bool ReleaseCapture();

        [DllImport("user32.dll")]
        private static extern IntPtr SendMessage(IntPtr hWnd, int message, IntPtr wParam, IntPtr lParam);

        private void titleBar_MouseDown(object sender, MouseEventArgs e)
        {
            if (e.Button != MouseButtons.Left)
                return;

            ReleaseCapture();
            SendMessage(Handle, WmNcLButtonDown, (IntPtr)HtCaption, IntPtr.Zero);
        }

        private void closeWindowButton_Click(object sender, EventArgs e)
        {
            // The normal close path keeps the existing password confirmation.
            Close();
        }

        private void minimizeWindowButton_Click(object sender, EventArgs e)
        {
            // A normal minimize remains available from the taskbar.
            ShowInTaskbar = true;
            WindowState = FormWindowState.Minimized;
        }

        private void hideWindowButton_Click(object sender, EventArgs e)
        {
            // Deliberate full hiding has no password prompt on this button.
            HideWindowSecurely();
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            RegisterUnlockHotkey();
        }

        protected override void OnHandleDestroyed(EventArgs e)
        {
            UnregisterUnlockHotkey();
            base.OnHandleDestroyed(e);
        }

        protected override void WndProc(ref Message message)
        {
            if (message.Msg == WmHotKey && message.WParam.ToInt32() == UnlockHotKeyId)
            {
                if (!Visible && !_unlockPromptOpen)
                {
                    try
                    {
                        BeginInvoke(new MethodInvoker(ShowUnlockPrompt));
                    }
                    catch (InvalidOperationException)
                    {
                        // The message loop has already stopped.
                    }
                }
                return;
            }
            base.WndProc(ref message);
        }

        private void RegisterUnlockHotkey()
        {
            if (_unlockHotkeyRegistered || !IsHandleCreated)
            {
                return;
            }

            _unlockHotkeyRegistered = RegisterHotKey(Handle, UnlockHotKeyId,
                ModControl | ModAlt | ModShift | ModNoRepeat, VkF9);
        }

        private void UnregisterUnlockHotkey()
        {
            if (_unlockHotkeyRegistered && IsHandleCreated)
            {
                UnregisterHotKey(Handle, UnlockHotKeyId);
            }
            _unlockHotkeyRegistered = false;
        }

        private void HideWindowSecurely()
        {
            if (!_unlockHotkeyRegistered || IsDisposed || Disposing)
            {
                return;
            }

            ShowInTaskbar = false;
            WindowState = FormWindowState.Normal;
            Hide();
        }

        private void ShowWindowAfterUnlock()
        {
            if (IsDisposed || Disposing)
            {
                return;
            }

            ShowInTaskbar = true;
            WindowState = FormWindowState.Normal;
            Show();
            Activate();
            BringToFront();
        }

        private void ShowUnlockPrompt()
        {
            if (_unlockPromptOpen || Visible || IsDisposed || Disposing)
            {
                return;
            }

            if (IsPasswordTemporarilyBlocked())
            {
                ShowPasswordLockoutMessage();
                return;
            }

            _unlockPromptOpen = true;
            try
            {
                using (PasswordEntryDialog dialog = CreatePasswordEntryDialog(
                    "Enter the password to restore KafiaNet SelfishNet"))
                {
                    if (dialog.ShowDialog() == DialogResult.OK)
                    {
                        ShowWindowAfterUnlock();
                    }
                }
            }
            finally
            {
                _unlockPromptOpen = false;
            }
        }

        private static string NormalizeNoInternetPasswordCandidate(string candidate)
        {
            if (candidate == null)
                return string.Empty;

            // Arabic input can carry invisible bidirectional formatting marks.
            // Canonicalize compatibility forms and remove formatting/control
            // characters so the six visible password letters are compared.
            string normalized = candidate.Trim().Normalize(NormalizationForm.FormKC);
            StringBuilder visible = new StringBuilder(normalized.Length);
            foreach (char character in normalized)
            {
                UnicodeCategory category = CharUnicodeInfo.GetUnicodeCategory(character);
                if (category == UnicodeCategory.Format || char.IsControl(character))
                    continue;

                visible.Append(character);
            }
            return visible.ToString();
        }

        private static bool VerifyNoInternetPassword(string candidate)
        {
            string normalizedCandidate = NormalizeNoInternetPasswordCandidate(candidate);
            if (normalizedCandidate.Length == 0)
                return false;

            // SHA-256 verifier for the fixed No Internet password.
            // The password itself is not stored as plaintext in the source.
            byte[] expected = new byte[]
            {
                0x01, 0x53, 0xF8, 0xD2, 0xEE, 0xA9, 0x0D, 0x2E,
                0x3F, 0x15, 0x47, 0x82, 0x99, 0x6F, 0x63, 0x67,
                0xD0, 0x8C, 0xC0, 0xD4, 0x1E, 0x9F, 0x33, 0x9E,
                0x98, 0xF4, 0xFF, 0xF5, 0x0D, 0x92, 0x2C, 0x1D
            };

            byte[] actual;
            using (SHA256 sha = SHA256.Create())
                actual = sha.ComputeHash(Encoding.UTF8.GetBytes(normalizedCandidate));

            int difference = actual.Length ^ expected.Length;
            for (int i = 0; i < expected.Length; i++)
                difference |= actual[i] ^ expected[i];

            Array.Clear(actual, 0, actual.Length);
            return difference == 0;
        }

        private bool ConfirmNoInternetPassword()
        {
            using (PasswordEntryDialog dialog = new PasswordEntryDialog(
                "Enter the fixed password to open No Internet",
                candidate => Task.FromResult(VerifyNoInternetPassword(candidate))))
            {
                return dialog.ShowDialog(this) == DialogResult.OK;
            }
        }

        private bool ConfirmPassword(string title)
        {
            if (IsPasswordTemporarilyBlocked())
            {
                ShowPasswordLockoutMessage();
                return false;
            }

            using (PasswordEntryDialog dialog = CreatePasswordEntryDialog(title))
            {
                return dialog.ShowDialog() == DialogResult.OK;
            }
        }

        private PasswordEntryDialog CreatePasswordEntryDialog(string title)
        {
            return new PasswordEntryDialog(title, VerifyPromptPasswordAsync);
        }

        private async Task<bool> VerifyPromptPasswordAsync(string candidate)
        {
            if (IsPasswordTemporarilyBlocked())
            {
                return false;
            }

            bool valid = await Task.Run(() => VerifyPassword(candidate));
            if (valid)
            {
                _passwordFailures = 0;
                return true;
            }

            _passwordFailures++;
            if (_passwordFailures >= 5)
            {
                _passwordFailures = 0;
                _passwordBlockedUntilUtc = DateTime.UtcNow.AddMinutes(1);
            }
            return false;
        }

        private bool IsPasswordTemporarilyBlocked()
        {
            return DateTime.UtcNow < _passwordBlockedUntilUtc;
        }

        private void ShowPasswordLockoutMessage()
        {
            int seconds = Math.Max(1, (int)Math.Ceiling(
                (_passwordBlockedUntilUtc - DateTime.UtcNow).TotalSeconds));
            MessageBox.Show(
                "Too many failed attempts. Try again in " + seconds + " seconds.",
                "KafiaNet SelfishNet",
                MessageBoxButtons.OK,
                MessageBoxIcon.Warning);
        }

        private bool EnsurePasswordConfigured()
        {
            if (File.Exists(PasswordVerifierPath))
            {
                byte[] existingSalt;
                byte[] existingHash;
                int existingIterations;
                if (TryReadPasswordVerifier(out existingSalt, out existingHash, out existingIterations))
                {
                    return true;
                }

                MessageBox.Show(this,
                    "The saved unlock data cannot be opened for this Windows account. " +
                    "The application will not replace it automatically. If this Windows profile was changed or the file was damaged, " +
                    "contact the administrator to reset the local unlock file.",
                    "KafiaNet SelfishNet - Password data unavailable",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error);
                return false;
            }

            using (PasswordChangeDialog setupDialog =
                new PasswordChangeDialog("Set the KafiaNet SelfishNet unlock password"))
            {
                if (setupDialog.ShowDialog(this) != DialogResult.OK)
                {
                    return false;
                }

                try
                {
                    SavePasswordVerifier(setupDialog.NewPassword);
                    return true;
                }
                catch (Exception exception)
                {
                    MessageBox.Show(this,
                        "The unlock password could not be saved:\r\n" + exception.Message,
                        "KafiaNet SelfishNet",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error);
                    return false;
                }
            }
        }

        private bool TryReadPasswordVerifier(out byte[] salt, out byte[] expectedHash, out int iterations)
        {
            salt = null;
            expectedHash = null;
            iterations = PasswordIterations;

            try
            {
                if (!File.Exists(PasswordVerifierPath))
                {
                    return false;
                }

                byte[] protectedPayload = File.ReadAllBytes(PasswordVerifierPath);
                if (protectedPayload.Length < 32 || protectedPayload.Length > 4096)
                {
                    return false;
                }

                byte[] payload = ProtectedData.Unprotect(
                    protectedPayload,
                    PasswordEntropy,
                    DataProtectionScope.CurrentUser);

                string serialized = Encoding.UTF8.GetString(payload);
                string[] lines = serialized.Split(
                    new char[] { '\r', '\n' },
                    StringSplitOptions.RemoveEmptyEntries);

                if (lines.Length != 4 ||
                    !string.Equals(lines[0], PasswordVerifierFormat, StringComparison.Ordinal) ||
                    !int.TryParse(lines[1], out iterations) ||
                    iterations < 100000 || iterations > 2000000)
                {
                    return false;
                }

                salt = Convert.FromBase64String(lines[2]);
                expectedHash = Convert.FromBase64String(lines[3]);
                return salt.Length >= 16 && expectedHash.Length == PasswordHashLength;
            }
            catch
            {
                return false;
            }
        }

        private bool VerifyPassword(string candidate)
        {
            byte[] salt;
            byte[] expectedHash;
            int iterations;
            if (candidate == null || !TryReadPasswordVerifier(out salt, out expectedHash, out iterations))
            {
                return false;
            }

            try
            {
                byte[] actualHash;
                using (Rfc2898DeriveBytes derive = new Rfc2898DeriveBytes(candidate, salt, iterations))
                {
                    actualHash = derive.GetBytes(PasswordHashLength);
                }
                return ConstantTimeEquals(actualHash, expectedHash);
            }
            catch
            {
                return false;
            }
        }

        private static bool ConstantTimeEquals(byte[] left, byte[] right)
        {
            if (left == null || right == null || left.Length != right.Length)
            {
                return false;
            }

            int difference = 0;
            for (int index = 0; index < left.Length; index++)
            {
                difference |= left[index] ^ right[index];
            }
            return difference == 0;
        }

        private void SavePasswordVerifier(string newPassword)
        {
            if (string.IsNullOrEmpty(newPassword))
            {
                throw new ArgumentException("A password is required.", "newPassword");
            }

            byte[] salt = new byte[16];
            using (RandomNumberGenerator random = RandomNumberGenerator.Create())
            {
                random.GetBytes(salt);
            }

            byte[] hash;
            using (Rfc2898DeriveBytes derive = new Rfc2898DeriveBytes(newPassword, salt, PasswordIterations))
            {
                hash = derive.GetBytes(PasswordHashLength);
            }

            Directory.CreateDirectory(SecurityDirectory);
            string temporaryPath = PasswordVerifierPath + ".tmp";
            string contents = PasswordVerifierFormat + Environment.NewLine +
                PasswordIterations.ToString() + Environment.NewLine +
                Convert.ToBase64String(salt) + Environment.NewLine +
                Convert.ToBase64String(hash) + Environment.NewLine;

            byte[] protectedPayload = ProtectedData.Protect(
                Encoding.UTF8.GetBytes(contents),
                PasswordEntropy,
                DataProtectionScope.CurrentUser);

            File.WriteAllBytes(temporaryPath, protectedPayload);
            if (File.Exists(PasswordVerifierPath))
            {
                File.Replace(temporaryPath, PasswordVerifierPath, null);
            }
            else
            {
                File.Move(temporaryPath, PasswordVerifierPath);
            }
        }

        private async void changePasswordButton_Click(object sender, EventArgs e)
        {
            if (IsPasswordTemporarilyBlocked())
            {
                ShowPasswordLockoutMessage();
                return;
            }

            using (PasswordEntryDialog currentDialog = CreatePasswordEntryDialog(
                "Enter the current password to change it"))
            {
                if (currentDialog.ShowDialog() != DialogResult.OK)
                {
                    return;
                }
            }

            using (PasswordChangeDialog changeDialog = new PasswordChangeDialog())
            {
                if (changeDialog.ShowDialog(this) != DialogResult.OK)
                {
                    return;
                }

                changePasswordButton.Enabled = false;
                try
                {
                    await Task.Run(() => SavePasswordVerifier(changeDialog.NewPassword));
                    MessageBox.Show(this, "The unlock password was changed successfully.",
                        "KafiaNet SelfishNet", MessageBoxButtons.OK, MessageBoxIcon.Information);
                }
                catch (Exception exception)
                {
                    MessageBox.Show(this, "The password could not be saved:\r\n" + exception.Message,
                        "KafiaNet SelfishNet", MessageBoxButtons.OK, MessageBoxIcon.Error);
                }
                finally
                {
                    changePasswordButton.Enabled = true;
                }
            }
        }

        private bool TryRestoreSavedAdapter()
        {
            string savedId;
            try
            {
                if (!File.Exists(SelectedAdapterPath))
                    return false;
                savedId = File.ReadAllText(SelectedAdapterPath, Encoding.UTF8).Trim();
            }
            catch
            {
                return false;
            }

            if (savedId.Length == 0)
                return false;

            try
            {
                foreach (NetworkInterface nic in NetworkInterface.GetAllNetworkInterfaces())
                {
                    if (!string.Equals(nic.Id, savedId, StringComparison.OrdinalIgnoreCase))
                        continue;

                    IPAddress localIPv4;
                    IPAddress gatewayIPv4;
                    if (!CAdapter.TryGetIPv4NetworkDetails(nic, out localIPv4, out gatewayIPv4))
                        return false;

                    NicIsSelected(nic);
                    return true;
                }
            }
            catch
            {
                return false;
            }
            return false;
        }

        private void OpenAdapterSelector()
        {
            if (IsDisposed || Disposing)
            {
                return;
            }

            cAdapter = new CAdapter();
            cAdapter.show(this);
        }

        private void SaveSelectedAdapter(NetworkInterface nic)
        {
            if (nic == null || string.IsNullOrEmpty(nic.Id))
            {
                return;
            }

            try
            {
                Directory.CreateDirectory(SecurityDirectory);
                string temporaryPath = SelectedAdapterPath + ".tmp";
                File.WriteAllText(temporaryPath, nic.Id, new UTF8Encoding(false));
                if (File.Exists(SelectedAdapterPath))
                {
                    File.Replace(temporaryPath, SelectedAdapterPath, null);
                }
                else
                {
                    File.Move(temporaryPath, SelectedAdapterPath);
                }
            }
            catch
            {
                // Saving the adapter is best-effort; current-session operation is unaffected.
            }
        }

        private void CleanupBeforeExit()
        {
            if (_shutdownCleanupDone)
            {
                return;
            }
            _shutdownCleanupDone = true;

            // The packet engine is hosted by the Windows service. Closing this
            // user interface must not turn enforcement off.
            UnregisterUnlockHotkey();
        }
    }

    internal sealed class PasswordEntryDialog : Form
    {
        private readonly Func<string, Task<bool>> _verifier;
        private readonly TextBox _passwordBox;
        private readonly Label _statusLabel;
        private readonly Button _submitButton;
        private int _failedAttempts;

        public PasswordEntryDialog(string title, Func<string, Task<bool>> verifier)
        {
            _verifier = verifier;
            Text = title;
            Width = 390;
            Height = 155;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterScreen;
            MaximizeBox = false;
            MinimizeBox = false;
            ShowInTaskbar = false;
            TopMost = true;

            Label label = new Label();
            label.Text = "Password:";
            label.AutoSize = true;
            label.Location = new Point(14, 17);

            _passwordBox = new TextBox();
            _passwordBox.Location = new Point(14, 40);
            _passwordBox.Width = 345;
            _passwordBox.UseSystemPasswordChar = true;
            _passwordBox.MaxLength = 256;
            _passwordBox.RightToLeft = RightToLeft.Yes;
            _passwordBox.TextAlign = HorizontalAlignment.Right;

            _statusLabel = new Label();
            _statusLabel.Location = new Point(14, 68);
            _statusLabel.Size = new Size(345, 18);

            _submitButton = new Button();
            _submitButton.Text = "Unlock";
            _submitButton.Location = new Point(184, 91);
            _submitButton.Size = new Size(82, 26);
            _submitButton.Click += SubmitButton_Click;

            Button cancelButton = new Button();
            cancelButton.Text = "Cancel";
            cancelButton.Location = new Point(276, 91);
            cancelButton.Size = new Size(82, 26);
            cancelButton.DialogResult = DialogResult.Cancel;

            Controls.Add(label);
            Controls.Add(_passwordBox);
            Controls.Add(_statusLabel);
            Controls.Add(_submitButton);
            Controls.Add(cancelButton);
            AcceptButton = _submitButton;
            CancelButton = cancelButton;
        }

        private async void SubmitButton_Click(object sender, EventArgs e)
        {
            string candidate = _passwordBox.Text;
            if (string.IsNullOrEmpty(candidate))
            {
                _statusLabel.Text = "Enter the password.";
                return;
            }

            _submitButton.Enabled = false;
            _statusLabel.Text = "Checking...";
            bool accepted = false;
            try
            {
                accepted = await _verifier(candidate);
            }
            catch
            {
                accepted = false;
            }

            _passwordBox.Clear();
            if (accepted)
            {
                DialogResult = DialogResult.OK;
                Close();
                return;
            }

            _failedAttempts++;
            _statusLabel.Text = "Incorrect password.";
            if (_failedAttempts >= 5)
            {
                MessageBox.Show(this, "Five attempts were rejected. Unlocking is temporarily paused.",
                    "KafiaNet SelfishNet", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                DialogResult = DialogResult.Cancel;
                Close();
                return;
            }

            _submitButton.Enabled = true;
            _passwordBox.Focus();
        }
    }

    internal sealed class PasswordChangeDialog : Form
    {
        private readonly TextBox _newPassword;
        private readonly TextBox _confirmPassword;

        public string NewPassword
        {
            get { return _newPassword.Text; }
        }

        public PasswordChangeDialog() : this("Change unlock password")
        {
        }

        public PasswordChangeDialog(string dialogTitle)
        {
            Text = dialogTitle;
            Width = 410;
            Height = 205;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            StartPosition = FormStartPosition.CenterParent;
            MaximizeBox = false;
            MinimizeBox = false;
            ShowInTaskbar = false;

            Label newLabel = new Label();
            newLabel.Text = "New password (at least 6 characters):";
            newLabel.AutoSize = true;
            newLabel.Location = new Point(14, 15);

            _newPassword = new TextBox();
            _newPassword.Location = new Point(14, 38);
            _newPassword.Width = 365;
            _newPassword.UseSystemPasswordChar = true;
            _newPassword.MaxLength = 256;

            Label confirmLabel = new Label();
            confirmLabel.Text = "Confirm new password:";
            confirmLabel.AutoSize = true;
            confirmLabel.Location = new Point(14, 68);

            _confirmPassword = new TextBox();
            _confirmPassword.Location = new Point(14, 91);
            _confirmPassword.Width = 365;
            _confirmPassword.UseSystemPasswordChar = true;
            _confirmPassword.MaxLength = 256;

            Button saveButton = new Button();
            saveButton.Text = "Save";
            saveButton.Location = new Point(204, 126);
            saveButton.Size = new Size(82, 27);
            saveButton.Click += SaveButton_Click;

            Button cancelButton = new Button();
            cancelButton.Text = "Cancel";
            cancelButton.Location = new Point(296, 126);
            cancelButton.Size = new Size(82, 27);
            cancelButton.DialogResult = DialogResult.Cancel;

            Controls.Add(newLabel);
            Controls.Add(_newPassword);
            Controls.Add(confirmLabel);
            Controls.Add(_confirmPassword);
            Controls.Add(saveButton);
            Controls.Add(cancelButton);
            AcceptButton = saveButton;
            CancelButton = cancelButton;
        }

        private void SaveButton_Click(object sender, EventArgs e)
        {
            if (string.IsNullOrEmpty(_newPassword.Text) || _newPassword.Text.Length < 6)
            {
                MessageBox.Show(this, "Use at least 6 characters.", "KafiaNet SelfishNet",
                    MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }

            if (!string.Equals(_newPassword.Text, _confirmPassword.Text, StringComparison.Ordinal))
            {
                MessageBox.Show(this, "The two passwords do not match.", "KafiaNet SelfishNet",
                    MessageBoxButtons.OK, MessageBoxIcon.Warning);
                _confirmPassword.Clear();
                _confirmPassword.Focus();
                return;
            }

            DialogResult = DialogResult.OK;
            Close();
        }
    }
}
