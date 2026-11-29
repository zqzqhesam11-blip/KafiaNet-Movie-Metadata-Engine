using System;
using System.Collections.Generic;
using System.Linq;
using System.Net;
using System.Net.Sockets;

namespace NetControl
{
    /// <summary>
    /// Thread-safe IPv4 allowlist policy. When enabled, only explicitly allowed
    /// client addresses bypass the gateway ARP block; gateway and local host
    /// exclusions remain enforced by CArp.
    /// </summary>
    public sealed class NetworkAccessPolicy
    {
        private readonly object _sync = new();
        private readonly HashSet<IPAddress> _allowedIps = new();
        private bool _blockAllExceptAllowed;

        public bool BlockAllExceptAllowed
        {
            get { lock (_sync) return _blockAllExceptAllowed; }
            set { lock (_sync) _blockAllExceptAllowed = value; }
        }

        public IReadOnlyList<IPAddress> AllowedIps
        {
            get
            {
                lock (_sync)
                {
                    return _allowedIps.OrderBy(ip => ip.ToString(), StringComparer.Ordinal).ToArray();
                }
            }
        }

        /// <summary>
        /// Returns whether an IPv4 client should be blocked. In allowlist mode,
        /// the allowlist is authoritative and takes precedence over the legacy
        /// per-device Block checkbox.
        /// </summary>
        public bool ShouldBlock(IPAddress ip, bool manuallyBlocked)
        {
            if (ip == null || ip.AddressFamily != AddressFamily.InterNetwork)
                return false;

            lock (_sync)
            {
                return _blockAllExceptAllowed
                    ? !_allowedIps.Contains(ip)
                    : manuallyBlocked;
            }
        }

        public bool AddAllowedIp(IPAddress ip)
        {
            if (ip == null || ip.AddressFamily != AddressFamily.InterNetwork)
                return false;

            lock (_sync)
            {
                return _allowedIps.Add(ip);
            }
        }

        public bool RemoveAllowedIp(IPAddress ip)
        {
            if (ip == null || ip.AddressFamily != AddressFamily.InterNetwork)
                return false;

            lock (_sync)
            {
                return _allowedIps.Remove(ip);
            }
        }

        public void ReplaceAllowedIps(IEnumerable<IPAddress> addresses)
        {
            lock (_sync)
            {
                _allowedIps.Clear();
                if (addresses == null) return;

                foreach (IPAddress ip in addresses)
                {
                    if (ip != null && ip.AddressFamily == AddressFamily.InterNetwork)
                        _allowedIps.Add(ip);
                }
            }
        }
    }
}