using System;
using System.Collections;
using System.Runtime.InteropServices;
using System.Net.NetworkInformation;

namespace SelfishNet
{
    public class PcList : IDisposable
    {
        private delegateOnNewPC delOnNewPC;
        private delegateOnNewPC delOnPCRemove;

        public ArrayList pclist;
        private bool disposedValue;

        public PcList()
        {
            pclist = new ArrayList();
        }

        public bool addPcToList(PC pc)
        {
            if (pc == null || pc.ip == null)
                return false;

            PC callbackDevice = pc;
            bool added = true;
            bool changed = false;

            lock (pclist.SyncRoot)
            {
                foreach (PC item in pclist)
                {
                    if (item == null || item.ip == null ||
                        !string.Equals(item.ip.ToString(), pc.ip.ToString(), StringComparison.Ordinal))
                        continue;

                    // DHCP leases and Android randomized-MAC settings can change the
                    // hardware address while the IPv4 address stays the same. Keep the
                    // existing PC object (rate caps and counters live on it), but refresh
                    // the identity used by ARP enforcement.
                    if (pc.mac != null && !pc.mac.Equals(PhysicalAddress.None) &&
                        (item.mac == null || !item.mac.Equals(pc.mac)))
                    {
                        item.mac = pc.mac;
                        changed = true;
                    }

                    string incomingName = (pc.name ?? string.Empty).Trim();
                    if (incomingName.Length > 0 &&
                        !string.Equals(item.name, incomingName, StringComparison.Ordinal))
                    {
                        item.name = incomingName;
                        changed = true;
                    }

                    if (pc.isGateway && !item.isGateway)
                    {
                        item.isGateway = true;
                        changed = true;
                    }

                    // Devices that only expose a generic fallback name may acquire
                    // a hostname later (for example after Wi-Fi reconnect). Retry lookup
                    // at a bounded interval rather than flooding DNS on every ARP packet.
                    string knownName = (item.name ?? string.Empty).Trim();
                    bool nameUnresolved = knownName.Length == 0 ||
                        knownName.StartsWith("Device (", StringComparison.OrdinalIgnoreCase) ||
                        knownName.StartsWith("Device ", StringComparison.OrdinalIgnoreCase);
                    if (nameUnresolved && DateTime.UtcNow >= item.nextNameLookupUtc)
                    {
                        item.nextNameLookupUtc = DateTime.UtcNow.AddMinutes(1);
                        changed = true;
                    }

                    item.timeSinceLastRarp = pc.timeSinceLastRarp ?? (ValueType)DateTime.Now;
                    callbackDevice = item;
                    added = false;
                    break;
                }

                if (added)
                {
                    if (string.IsNullOrWhiteSpace(pc.name))
                        pc.nextNameLookupUtc = DateTime.UtcNow.AddMinutes(1);
                    pclist.Add(pc);
                }
            }

            // Notify consumers only after the item has been added/updated and SyncRoot
            // released. A changed MAC must refresh the UI and the hostname lookup too.
            delegateOnNewPC callback = delOnNewPC;
            if (callback != null && (added || changed))
                callback(callbackDevice);

            return added;
        }

        public PC getLocalPC()
        {
            lock (pclist.SyncRoot)
            {
                foreach (PC item in pclist)
                {
                    if (item != null && item.isLocalPc)
                        return item;
                }
            }

            return null;
        }

        public PC getPCFromIP(byte[] ip)
        {
            if (ip == null)
                return null;

            lock (pclist.SyncRoot)
            {
                foreach (PC item in pclist)
                {
                    if (item != null && item.ip != null &&
                        tools.areValuesEqual(item.ip.GetAddressBytes(), ip))
                        return item;
                }
            }

            return null;
        }

        public PC getPCFromMac(byte[] mac)
        {
            if (mac == null)
                return null;

            lock (pclist.SyncRoot)
            {
                foreach (PC item in pclist)
                {
                    if (item != null && item.mac != null &&
                        tools.areValuesEqual(item.mac.GetAddressBytes(), mac))
                        return item;
                }
            }

            return null;
        }

        public PC getRouter()
        {
            lock (pclist.SyncRoot)
            {
                foreach (PC item in pclist)
                {
                    if (item != null && item.isGateway)
                        return item;
                }
            }

            return null;
        }

        [return: MarshalAs(UnmanagedType.U1)]
        public bool removePcFromList(PC pc)
        {
            if (pc == null || pc.ip == null)
                return false;

            PC removed = null;
            lock (pclist.SyncRoot)
            {
                for (int index = 0; index < pclist.Count; index++)
                {
                    PC item = pclist[index] as PC;
                    if (item == null || item.ip == null ||
                        !string.Equals(item.ip.ToString(), pc.ip.ToString(), StringComparison.Ordinal))
                        continue;

                    removed = item;
                    pclist.RemoveAt(index);
                    break;
                }
            }

            if (removed == null)
                return false;

            // Notify consumers only after the item has been removed and SyncRoot released.
            delegateOnNewPC callback = delOnPCRemove;
            if (callback != null)
                callback(removed);

            return true;
        }

        public void ResetAllPacketsCount()
        {
            lock (pclist.SyncRoot)
            {
                foreach (PC item in pclist)
                {
                    if (item == null)
                        continue;

                    item.nbPacketReceivedSinceLastReset = 0;
                    item.nbPacketSentSinceLastReset = 0;
                }
            }
        }

        public void SetCallBackOnNewPC(delegateOnNewPC callback)
        {
            delOnNewPC = callback;
        }

        public void SetCallBackOnPCRemove(delegateOnNewPC callback)
        {
            delOnPCRemove = callback;
        }

        protected virtual void Dispose(bool disposing)
        {
            if (!disposedValue)
                disposedValue = true;
        }

        public void Dispose()
        {
            Dispose(true);
            GC.SuppressFinalize(this);
        }
    }
}
