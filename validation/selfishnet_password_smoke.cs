using System;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static class SelfishNetPasswordSmoke
{
    [STAThread]
    private static int Main()
    {
        try
        {
            Assembly app = Assembly.LoadFrom("KafiaNetSelfishNet.exe");
            Type mainForm = app.GetType("SelfishNet.MainForm", true);
            MethodInfo verify = mainForm.GetMethod(
                "VerifyNoInternetPassword",
                BindingFlags.NonPublic | BindingFlags.Static);
            if (verify == null)
                throw new InvalidOperationException("Fixed password verifier was not found.");

            string expected = new string(new char[]
            {
                '\u0645', '\u062B', '\u0641', '\u0633', '\u0644', '\u062E'
            });
            AssertResult(verify, expected, true, "exact Arabic input");

            string withDirectionMarks = new string(new char[]
            {
                '\u200F', '\u0645', '\u200E', '\u062B', '\u0641',
                '\u200F', '\u0633', '\u0644', '\u062E', '\u200E'
            });
            AssertResult(verify, withDirectionMarks, true, "Arabic input with bidi marks");
            AssertResult(verify, new string(new char[]
            {
                '\u0645', '\u062B', '\u0641', '\u0633', '\u0644'
            }), false, "incomplete password");

            Type dialogType = app.GetType("SelfishNet.PasswordEntryDialog", true);
            Func<string, Task<bool>> acceptForDialogTest =
                candidate => Task.FromResult(true);
            object dialog = Activator.CreateInstance(
                dialogType,
                BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic,
                null,
                new object[] { "Password RTL smoke test", acceptForDialogTest },
                null);
            try
            {
                FieldInfo passwordBoxField = dialogType.GetField(
                    "_passwordBox", BindingFlags.Instance | BindingFlags.NonPublic);
                TextBox passwordBox = passwordBoxField == null
                    ? null
                    : passwordBoxField.GetValue(dialog) as TextBox;
                if (passwordBox == null)
                    throw new InvalidOperationException("Password textbox was not created.");
                if (passwordBox.RightToLeft != RightToLeft.Yes)
                    throw new InvalidOperationException("Password textbox is not right-to-left.");
                if (passwordBox.TextAlign != HorizontalAlignment.Right)
                    throw new InvalidOperationException("Password textbox is not right-aligned.");
            }
            finally
            {
                ((IDisposable)dialog).Dispose();
            }

            Console.WriteLine("PASS: Arabic password hash, bidi normalization, and RTL textbox behavior.");
            return 0;
        }
        catch (Exception exception)
        {
            Console.Error.WriteLine("FAIL: " + exception);
            return 1;
        }
    }

    private static void AssertResult(MethodInfo verifier, string candidate, bool expected, string label)
    {
        object result = verifier.Invoke(null, new object[] { candidate });
        if (!(result is bool) || (bool)result != expected)
            throw new InvalidOperationException("Password verification failed for " + label + ".");
    }
}
