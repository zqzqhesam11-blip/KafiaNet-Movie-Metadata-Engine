using System;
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
                Application.Run(new MainForm(startHidden));
                GC.KeepAlive(appMutex);
            }
        }
    }
}
