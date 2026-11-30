using System;
using System.Collections;
using System.Runtime.InteropServices;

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

            lock (pclist.SyncRoot)
            {
                foreach (PC item in pclist)
                {
                    if (item != null && item.ip != null &&
                        string.Equals(item.ip.ToString(), pc.ip.ToString(), StringComparison.Ordinal))
                    {
                        item.timeSinceLastRarp = DateTime.Now;
                        return false;
                    }
                }

                pclist.Add(pc);
            }

            // UI callbacks must not run while holding SyncRoot: the UI thread can
            // be reading this list while a discovery thread is dispatching a callback.
            delegateOnNewPC callback = delOnNewPC;
            if (callback != null)
                callback(pc);

            return true;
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
