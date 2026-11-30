using System;
using System.IO;
using System.Reflection;

internal static class SelfishNetServiceClrSmoke
{
    private static int Main()
    {
        string path = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "PcapNet.dll");
        if (!File.Exists(path))
        {
            Console.Error.WriteLine("PcapNet.dll was not found: " + path);
            return 2;
        }

        try
        {
            Assembly assembly = Assembly.LoadFrom(path);
            Console.WriteLine("PASS: mixed-mode PcapNet.dll loaded with " + assembly.FullName);
            return 0;
        }
        catch (Exception exception)
        {
            Console.Error.WriteLine(exception);
            return 1;
        }
    }
}
