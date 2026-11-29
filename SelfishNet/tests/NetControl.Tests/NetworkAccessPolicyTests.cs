using System.Net;
using NetControl;
using Xunit;

namespace NetControl.Tests
{
    public class NetworkAccessPolicyTests
    {
        [Fact]
        public void DisabledMode_PreservesExistingPerDeviceBlockChoice()
        {
            var policy = new NetworkAccessPolicy();
            var ip = IPAddress.Parse("192.168.1.44");

            Assert.False(policy.ShouldBlock(ip, manuallyBlocked: false));
            Assert.True(policy.ShouldBlock(ip, manuallyBlocked: true));
        }

        [Fact]
        public void EnabledMode_BlocksEveryAddressNotInAllowlist()
        {
            var policy = new NetworkAccessPolicy
            {
                BlockAllExceptAllowed = true
            };

            Assert.True(policy.ShouldBlock(IPAddress.Parse("192.168.1.44"), manuallyBlocked: false));
            Assert.True(policy.ShouldBlock(IPAddress.Parse("192.168.1.45"), manuallyBlocked: false));
        }

        [Fact]
        public void AllowlistedAddress_IsNeverBlockedByWhitelistMode()
        {
            var policy = new NetworkAccessPolicy
            {
                BlockAllExceptAllowed = true
            };
            var allowed = IPAddress.Parse("192.168.1.50");
            Assert.True(policy.AddAllowedIp(allowed));

            // The allowlist intentionally overrides the legacy per-device Block flag.
            Assert.False(policy.ShouldBlock(allowed, manuallyBlocked: true));
        }

        [Fact]
        public void DisablingMode_RestoresManualBlockSemantics()
        {
            var policy = new NetworkAccessPolicy
            {
                BlockAllExceptAllowed = true
            };
            var allowed = IPAddress.Parse("192.168.1.50");
            policy.AddAllowedIp(allowed);

            Assert.False(policy.ShouldBlock(allowed, manuallyBlocked: false));
            policy.BlockAllExceptAllowed = false;

            Assert.True(policy.ShouldBlock(allowed, manuallyBlocked: true));
            Assert.False(policy.ShouldBlock(allowed, manuallyBlocked: false));
        }

        [Fact]
        public void Allowlist_RejectsIpv6Addresses()
        {
            var policy = new NetworkAccessPolicy();
            Assert.False(policy.AddAllowedIp(IPAddress.IPv6Loopback));
            Assert.Empty(policy.AllowedIps);
        }
    }
}