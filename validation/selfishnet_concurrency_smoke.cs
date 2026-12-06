using System;
using System.Net;
using System.Net.NetworkInformation;
using System.Threading;
using SelfishNet;

internal static class SelfishNetConcurrencySmokeTest
{
    private static void Main()
    {
        VerifyAddCallbackDoesNotHoldListLock();
        VerifyDuplicateRefreshesHardwareIdentity();
        VerifyRemoveCallbackDoesNotHoldListLock();
        VerifyThrowingCallbackDoesNotLeakListLock();
        VerifyPerDeviceRateLimits();
        Console.WriteLine("PASS: PcList callbacks run outside SyncRoot and callback failures do not leak the lock.");
        Console.WriteLine("PASS: rediscovery refreshes a device MAC/name without replacing its existing PC state.");
        Console.WriteLine("PASS: independent per-device upload/download token buckets enforce configured caps.");
    }

    private static PC NewDevice(string address)
    {
        return new PC { ip = IPAddress.Parse(address), timeSinceLastRarp = DateTime.Now };
    }

    private static void VerifyAddCallbackDoesNotHoldListLock()
    {
        PcList list = new PcList();
        PC device = NewDevice("192.0.2.10");
        ManualResetEvent callbackEntered = new ManualResetEvent(false);
        ManualResetEvent releaseCallback = new ManualResetEvent(false);
        bool callbackHeldLock = true;
        Exception workerError = null;

        list.SetCallBackOnNewPC(delegate(PC added)
        {
            callbackHeldLock = Monitor.IsEntered(list.pclist.SyncRoot);
            callbackEntered.Set();
            releaseCallback.WaitOne(TimeSpan.FromSeconds(5));
        });

        Thread worker = new Thread(new ThreadStart(delegate
        {
            try { list.addPcToList(device); }
            catch (Exception ex) { workerError = ex; }
        }));
        worker.Start();

        Assert(callbackEntered.WaitOne(3000), "Add callback did not start.");
        bool readerFoundDevice = false;
        Thread reader = new Thread(new ThreadStart(delegate
        {
            readerFoundDevice = list.getPCFromIP(device.ip.GetAddressBytes()) != null;
        }));
        reader.Start();
        bool readerCompletedBeforeCallbackReleased = reader.Join(1000);

        releaseCallback.Set();
        Assert(worker.Join(3000), "Add worker did not finish.");
        Assert(reader.Join(3000), "Add reader remained blocked.");
        Assert(!callbackHeldLock, "Add callback ran while SyncRoot was held.");
        Assert(readerCompletedBeforeCallbackReleased, "List reader blocked behind the add callback.");
        Assert(readerFoundDevice, "Added device was not visible to the list reader.");
        Assert(workerError == null, "Add worker failed: " + workerError);
        callbackEntered.Dispose();
        releaseCallback.Dispose();
        list.Dispose();
    }

    private static void VerifyDuplicateRefreshesHardwareIdentity()
    {
        PcList list = new PcList();
        string ipv4 = "192.0.2.14";
        PC original = NewDevice(ipv4);
        original.mac = PhysicalAddress.Parse("001122334455");
        original.name = "Phone.local";
        Assert(list.addPcToList(original), "The initial device was not added.");

        int callbacks = 0;
        bool callbackHeldLock = true;
        list.SetCallBackOnNewPC(delegate(PC updated)
        {
            callbacks++;
            callbackHeldLock = Monitor.IsEntered(list.pclist.SyncRoot);
            Assert(Object.ReferenceEquals(updated, original),
                "Rediscovery replaced the existing PC object and lost its service state.");
        });

        PC rediscovered = NewDevice(ipv4);
        rediscovered.mac = PhysicalAddress.Parse("AABBCCDDEEFF");
        rediscovered.name = "Phone";
        Assert(!list.addPcToList(rediscovered),
            "A duplicate IP should update the existing record, not add a second row.");
        Assert(list.pclist.Count == 1, "Rediscovery created a duplicate device row.");
        Assert(original.mac.Equals(rediscovered.mac),
            "The current hardware MAC was not refreshed for the existing IPv4 address.");
        Assert(original.name == "Phone",
            "The newly resolved device name was not copied to the existing record.");
        Assert(callbacks == 1 && !callbackHeldLock,
            "A changed identity must notify consumers once and outside SyncRoot.");

        PC unchanged = NewDevice(ipv4);
        unchanged.mac = rediscovered.mac;
        Assert(!list.addPcToList(unchanged),
            "An unchanged device should not be added again.");
        Assert(callbacks == 1,
            "An unchanged rediscovery unexpectedly re-fired the identity callback.");
        Assert(original.name == "Phone",
            "An empty reverse-DNS result erased the last known device name.");

        list.Dispose();
    }

    private static void VerifyRemoveCallbackDoesNotHoldListLock()
    {
        PcList list = new PcList();
        PC device = NewDevice("192.0.2.11");
        list.addPcToList(device);

        ManualResetEvent callbackEntered = new ManualResetEvent(false);
        ManualResetEvent releaseCallback = new ManualResetEvent(false);
        bool callbackHeldLock = true;
        Exception workerError = null;

        list.SetCallBackOnPCRemove(delegate(PC removed)
        {
            callbackHeldLock = Monitor.IsEntered(list.pclist.SyncRoot);
            callbackEntered.Set();
            releaseCallback.WaitOne(TimeSpan.FromSeconds(5));
        });

        Thread worker = new Thread(new ThreadStart(delegate
        {
            try { list.removePcFromList(device); }
            catch (Exception ex) { workerError = ex; }
        }));
        worker.Start();

        Assert(callbackEntered.WaitOne(3000), "Remove callback did not start.");
        bool readerSawRemoval = false;
        Thread reader = new Thread(new ThreadStart(delegate
        {
            readerSawRemoval = list.getPCFromIP(device.ip.GetAddressBytes()) == null;
        }));
        reader.Start();
        bool readerCompletedBeforeCallbackReleased = reader.Join(1000);

        releaseCallback.Set();
        Assert(worker.Join(3000), "Remove worker did not finish.");
        Assert(reader.Join(3000), "Remove reader remained blocked.");
        Assert(!callbackHeldLock, "Remove callback ran while SyncRoot was held.");
        Assert(readerCompletedBeforeCallbackReleased, "List reader blocked behind the remove callback.");
        Assert(readerSawRemoval, "Removed device was still present.");
        Assert(workerError == null, "Remove worker failed: " + workerError);
        callbackEntered.Dispose();
        releaseCallback.Dispose();
        list.Dispose();
    }

    private static void VerifyThrowingCallbackDoesNotLeakListLock()
    {
        PcList list = new PcList();
        PC device = NewDevice("192.0.2.12");
        list.SetCallBackOnNewPC(delegate
        {
            throw new InvalidOperationException("Intentional regression-test callback failure.");
        });

        bool callbackExceptionObserved = false;
        try { list.addPcToList(device); }
        catch (InvalidOperationException) { callbackExceptionObserved = true; }

        bool readerFoundDevice = false;
        Thread reader = new Thread(new ThreadStart(delegate
        {
            readerFoundDevice = list.getPCFromIP(device.ip.GetAddressBytes()) != null;
        }));
        reader.Start();
        bool readerJoined = reader.Join(1000);

        Assert(callbackExceptionObserved, "The intentional callback exception was not observed.");
        Assert(readerJoined && readerFoundDevice, "A throwing callback left the device-list lock held.");
        list.Dispose();
    }

    private static void VerifyPerDeviceRateLimits()
    {
        PC device = NewDevice("192.0.2.13");
        device.SetRateCaps(1024, 512);

        Assert(device.CapDown == 1024 && device.CapUp == 512,
            "Configured per-device caps were not stored.");
        Assert(device.TryConsumePacket(true, 1500),
            "The download bucket did not permit its initial packet.");
        Assert(!device.TryConsumePacket(true, 1000000),
            "The download bucket allowed a packet beyond its available byte budget.");

        Assert(device.TryConsumePacket(false, 1500),
            "The upload bucket did not permit its initial packet.");
        Assert(!device.TryConsumePacket(false, 1000000),
            "The upload bucket allowed a packet beyond its available byte budget.");

        device.SetRateCaps(0, 0);
        Assert(device.TryConsumePacket(true, 1000000),
            "A zero download cap should mean unlimited.");
        Assert(device.TryConsumePacket(false, 1000000),
            "A zero upload cap should mean unlimited.");
    }

    private static void Assert(bool condition, string message)
    {
        if (!condition)
            throw new InvalidOperationException(message);
    }
}
