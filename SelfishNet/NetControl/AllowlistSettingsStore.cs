using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Text.Json;

namespace NetControl
{
    public sealed class AllowlistSettings
    {
        public bool BlockAllExceptAllowed { get; set; }
        public List<string> AllowedIps { get; set; } = new();
    }

    /// <summary>Persists local allowlist preferences under the current user's profile.</summary>
    public static class AllowlistSettingsStore
    {
        private static readonly JsonSerializerOptions JsonOptions = new()
        {
            WriteIndented = true
        };

        private static string SettingsPath
        {
            get
            {
                string root = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                if (string.IsNullOrWhiteSpace(root))
                    root = AppContext.BaseDirectory;

                return Path.Combine(root, "KafiaNetSelfishNet", "allowlist.json");
            }
        }

        public static AllowlistSettings Load()
        {
            try
            {
                if (!File.Exists(SettingsPath))
                    return new AllowlistSettings();

                AllowlistSettings settings =
                    JsonSerializer.Deserialize<AllowlistSettings>(File.ReadAllText(SettingsPath), JsonOptions)
                    ?? new AllowlistSettings();

                settings.AllowedIps = (settings.AllowedIps ?? new List<string>())
                    .Where(value => IPAddress.TryParse(value, out IPAddress ip) &&
                                    ip.AddressFamily == AddressFamily.InterNetwork)
                    .Select(value => IPAddress.Parse(value).ToString())
                    .Distinct(StringComparer.Ordinal)
                    .OrderBy(value => value, StringComparer.Ordinal)
                    .ToList();

                return settings;
            }
            catch
            {
                // A corrupt or inaccessible preference file must not stop the application.
                return new AllowlistSettings();
            }
        }

        public static void Save(AllowlistSettings settings)
        {
            if (settings == null) throw new ArgumentNullException(nameof(settings));

            string directory = Path.GetDirectoryName(SettingsPath);
            Directory.CreateDirectory(directory);

            string temporaryPath = SettingsPath + ".tmp";
            string json = JsonSerializer.Serialize(settings, JsonOptions);
            File.WriteAllText(temporaryPath, json);
            File.Move(temporaryPath, SettingsPath, true);
        }
    }
}