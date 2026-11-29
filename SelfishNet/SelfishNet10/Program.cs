using System;
using System.IO;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace SelfishNet
{
    internal static class Program
    {
        [STAThread]
        private static void Main(string[] args)
        {
            bool createdNew;
            using (Mutex appMutex = new Mutex(true, @"Local\KafiaNetSelfishNet.UI", out createdNew))
            {
                if (!createdNew)
                {
                    MessageBox.Show(
                        "KafiaNet SelfishNet is already running. Use Ctrl + Alt + Shift + F9 to restore it.",
                        "KafiaNet SelfishNet",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Information);
                    return;
                }

                bool startHidden = false;
                if (args != null)
                {
                    foreach (string argument in args)
                    {
                        if (string.Equals(argument, "--background", StringComparison.OrdinalIgnoreCase))
                        {
                            startHidden = true;
                            break;
                        }
                    }
                }

                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                try
                {
                    Application.Run(new MainForm(startHidden));
                }
                catch (Exception exception)
                {
                    string logPath = Path.Combine(
                        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                        "KafiaNetSelfishNet",
                        "startup-errors.log");
                    try
                    {
                        Directory.CreateDirectory(Path.GetDirectoryName(logPath));
                        File.AppendAllText(logPath,
                            DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") +
                            " | fatal application error" + Environment.NewLine +
                            exception + Environment.NewLine +
                            "----------------------------------------" + Environment.NewLine,
                            Encoding.UTF8);
                    }
                    catch
                    {
                        // Keep the original failure visible even if diagnostic logging is unavailable.
                    }

                    MessageBox.Show(
                        "KafiaNet SelfishNet could not start or continue safely." +
                        Environment.NewLine + Environment.NewLine +
                        exception.Message + Environment.NewLine + Environment.NewLine +
                        "Diagnostic details: " + logPath,
                        "KafiaNet SelfishNet - Application error",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error);
                }
                GC.KeepAlive(appMutex);
            }
        }
    }
}
