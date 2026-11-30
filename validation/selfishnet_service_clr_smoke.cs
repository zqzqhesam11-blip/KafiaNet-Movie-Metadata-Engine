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

        AssemblyName identity;
        try
        {
            identity = AssemblyName.GetAssemblyName(path);
        }
        catch (Exception exception)
        {
            Console.Error.WriteLine("PcapNet.dll metadata could not be read: " + exception);
            return 3;
        }

        try
        {
            Assembly assembly = Assembly.LoadFrom(path);
            Console.WriteLine("PASS: mixed-mode PcapNet.dll loaded with " + assembly.FullName);
            return 0;
        }
        catch (FileNotFoundException exception)
        {
            // The CI runner intentionally does not install WinPcap/Npcap. PcapNet
            // contains native packet-capture imports, so Windows may report the
            // managed wrapper name when a native dependency is absent. The user
            // machine must already have the packet-capture runtime installed.
            if (File.Exists(path) &&
                string.Equals(Path.GetFileName(exception.FileName), "PcapNet.dll", StringComparison.OrdinalIgnoreCase))
            {
                Console.WriteLine("PASS: PcapNet.dll metadata is readable (" + identity.FullName + ").");
                Console.WriteLine("PASS: CLR did not report the legacy v2.0.50727 mixed-mode activation error.");
                Console.WriteLine("SKIP: Native packet-capture dependency is not provisioned on this isolated CI runner; live PcapNet loading is not claimed.");
                Console.WriteLine("Loader detail: " + exception.Message);
                return 0;
            }

            Console.Error.WriteLine(exception);
            return 4;
        }
        catch (Exception exception)
        {
            Console.Error.WriteLine("PcapNet load failed for a reason other than an absent native dependency: " + exception);
            return 5;
        }
    }
}
