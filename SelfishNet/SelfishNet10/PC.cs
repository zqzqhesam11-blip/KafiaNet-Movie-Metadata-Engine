using System;
using System.Diagnostics;
using System.Net;
using System.Net.NetworkInformation;

namespace SelfishNet
{
    public class PC
    {
        public IPAddress ip;
        public PhysicalAddress mac;
        public string name;
        public bool isGateway;
        public bool isLocalPc;
        public int CapDown { set; get; }
        public int CapUp { set; get; }
        public bool redirect;
        public /* modopt(System.Runtime.CompilerServices.IsLong) */ int totalPacketSent;
        public /* modopt(System.Runtime.CompilerServices.IsLong) */ int totalPacketReceived;
        // 64-bit cumulative traffic counters are owned by the packet-forwarding
        // service. They are exported to the UI through the shared usage snapshot.
        public long totalPacketSentBytes;
        public long totalPacketReceivedBytes;
        public int nbPacketSentSinceLastReset;
        public int nbPacketReceivedSinceLastReset;
        public /* modopt(System.Runtime.CompilerServices.IsBoxed), modopt(System.DateTime) */ ValueType timeSinceLastRarp;

        // Throttle repeat DNS/NetBIOS lookups for clients that do not answer the
        // first reverse-name query. The UI schedules another attempt on rediscovery.
        public DateTime nextNameLookupUtc = DateTime.MinValue;

        private double downloadTokensBytes = double.NaN;
        private double uploadTokensBytes = double.NaN;
        private long lastDownloadRefillTimestamp;
        private long lastUploadRefillTimestamp;

        public PC()
        {
        }

        // Caps are in bytes per second. Zero means unlimited.
        public void SetRateCaps(int downloadBytesPerSecond, int uploadBytesPerSecond)
        {
            downloadBytesPerSecond = Math.Max(0, downloadBytesPerSecond);
            uploadBytesPerSecond = Math.Max(0, uploadBytesPerSecond);
            lock (this)
            {
                if (CapDown != downloadBytesPerSecond)
                {
                    CapDown = downloadBytesPerSecond;
                    downloadTokensBytes = double.NaN;
                    lastDownloadRefillTimestamp = 0;
                }
                if (CapUp != uploadBytesPerSecond)
                {
                    CapUp = uploadBytesPerSecond;
                    uploadTokensBytes = double.NaN;
                    lastUploadRefillTimestamp = 0;
                }
            }
        }

        public bool TryConsumePacket(bool download, int packetBytes)
        {
            if (packetBytes <= 0)
                return true;

            lock (this)
            {
                int rate = download ? CapDown : CapUp;
                if (rate <= 0)
                    return true;

                long now = Stopwatch.GetTimestamp();
                if (download)
                    return TryConsume(ref downloadTokensBytes, ref lastDownloadRefillTimestamp,
                        rate, packetBytes, now);

                return TryConsume(ref uploadTokensBytes, ref lastUploadRefillTimestamp,
                    rate, packetBytes, now);
            }
        }

        private static bool TryConsume(
            ref double tokens,
            ref long lastTimestamp,
            int bytesPerSecond,
            int packetBytes,
            long now)
        {
            double capacity = Math.Max((double)bytesPerSecond, (double)packetBytes);
            if (lastTimestamp == 0 || double.IsNaN(tokens))
            {
                tokens = capacity;
                lastTimestamp = now;
            }
            else
            {
                long elapsedTicks = now - lastTimestamp;
                if (elapsedTicks > 0)
                {
                    double elapsedSeconds = (double)elapsedTicks / Stopwatch.Frequency;
                    tokens = Math.Min(capacity, tokens + elapsedSeconds * bytesPerSecond);
                    lastTimestamp = now;
                }
            }

            if (tokens + 0.000001d < packetBytes)
                return false;
            tokens -= packetBytes;
            return true;
        }
    }
}
