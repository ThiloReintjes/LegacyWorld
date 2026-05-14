using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.Logging;

internal sealed class DesktopHealthProbe
{
    private static readonly string[] DefaultRequiredProcesses =
    {
        "explorer",
        "StartMenuExperienceHost"
    };

    private readonly ILogger<DesktopHealthProbe> _logger;
    private readonly ServiceState _serviceState;
    private readonly string[] _requiredProcesses;
    private readonly TimeSpan? _warmupPeriod;

    public DesktopHealthProbe(ILogger<DesktopHealthProbe> logger, IConfiguration configuration, ServiceState serviceState)
    {
        _logger = logger;
        _serviceState = serviceState;
        _requiredProcesses = ParseRequiredProcesses(configuration);
        _warmupPeriod = ParseWarmupPeriod(configuration);
        EnableDebugPrivilege();
    }

    public bool IsReady()
    {
        if (!_serviceState.IsInitialized)
        {
            return false;
        }

        if (_warmupPeriod is { } warmup && _serviceState.InitializedAtUtc is { } initializedAt)
        {
            if (DateTimeOffset.UtcNow - initializedAt < warmup)
            {
                return true;
            }
        }

        var sessionId = NativeMethods.WTSGetActiveConsoleSessionId();
        if (sessionId == NativeMethods.WTS_SESSION_ID_NONE)
        {
            _logger.LogInformation("No active console session detected.");
            return false;
        }

        if (!IsSessionUnlocked(sessionId))
        {
            _logger.LogInformation("Console session {SessionId} is not unlocked.", sessionId);
            return false;
        }

        foreach (var processName in _requiredProcesses)
        {
            if (!IsProcessRunningInSession(processName, (int)sessionId))
            {
                _logger.LogInformation("Required process {Process} not running in session {SessionId}.", processName, sessionId);
                return false;
            }
        }

        return true;
    }

    private static string[] ParseRequiredProcesses(IConfiguration configuration)
    {
        var configured = configuration["Control:DesktopHealth:RequiredProcesses"];
        if (string.IsNullOrWhiteSpace(configured))
        {
            return DefaultRequiredProcesses;
        }

        var parts = configured.Split(new[] { ',', ';' }, StringSplitOptions.RemoveEmptyEntries);
        var list = new List<string>();
        foreach (var part in parts)
        {
            var entry = part.Trim();
            if (!string.IsNullOrEmpty(entry))
            {
                list.Add(entry);
            }
        }

        return list.Count == 0 ? DefaultRequiredProcesses : list.ToArray();
    }

    private static TimeSpan? ParseWarmupPeriod(IConfiguration configuration)
    {
        var value = configuration["Control:DesktopHealth:WarmupSeconds"];
        if (int.TryParse(value, out var seconds) && seconds > 0)
        {
            return TimeSpan.FromSeconds(seconds);
        }

        return null;
    }

    private static bool IsProcessRunningInSession(string processName, int sessionId)
    {
        try
        {
            var processes = Process.GetProcessesByName(processName);
            foreach (var process in processes)
            {
                using (process)
                {
                    if (!process.HasExited && process.SessionId == sessionId)
                    {
                        return true;
                    }
                }
            }
        }
        catch (Exception)
        {
            // ignored
        }

        return false;
    }

    private static bool IsSessionUnlocked(uint sessionId)
    {
        if (!NativeMethods.WTSQuerySessionInformation(IntPtr.Zero, sessionId, NativeMethods.WTS_INFO_CLASS.WTSSessionInfoEx, out var buffer, out var _))
        {
            return false;
        }

        try
        {
            var info = Marshal.PtrToStructure<NativeMethods.WTSINFOEX>(buffer);
            if (info.Level != 1)
            {
                return false;
            }

            var sessionState = info.Data.Level1.SessionState;
            var sessionFlags = info.Data.Level1.SessionFlags;

            if (sessionFlags == NativeMethods.WTS_SESSIONSTATE_UNLOCK)
            {
                return true;
            }

            if (sessionFlags == NativeMethods.WTS_SESSIONSTATE_UNKNOWN)
            {
                return sessionState == NativeMethods.WTS_CONNECTSTATE_CLASS.WTSActive;
            }

            return false;
        }
        finally
        {
            NativeMethods.WTSFreeMemory(buffer);
        }
    }

    private void EnableDebugPrivilege()
    {
        if (!NativeMethods.OpenProcessToken(Process.GetCurrentProcess().Handle, NativeMethods.TOKEN_ADJUST_PRIVILEGES | NativeMethods.TOKEN_QUERY, out var tokenHandle))
        {
            _logger.LogWarning("Failed to open process token for privilege adjustment: {Error}", Marshal.GetLastWin32Error());
            return;
        }

        try
        {
            if (!NativeMethods.LookupPrivilegeValue(null, "SeDebugPrivilege", out var luid))
            {
                _logger.LogWarning("LookupPrivilegeValue failed for SeDebugPrivilege: {Error}", Marshal.GetLastWin32Error());
                return;
            }

            var privileges = new NativeMethods.TOKEN_PRIVILEGES
            {
                PrivilegeCount = 1,
                Privileges = new[]
                {
                    new NativeMethods.LUID_AND_ATTRIBUTES
                    {
                        Luid = luid,
                        Attributes = NativeMethods.SE_PRIVILEGE_ENABLED
                    }
                }
            };

            if (!NativeMethods.AdjustTokenPrivileges(tokenHandle, false, ref privileges, 0, IntPtr.Zero, IntPtr.Zero))
            {
                _logger.LogWarning("AdjustTokenPrivileges failed for SeDebugPrivilege: {Error}", Marshal.GetLastWin32Error());
                return;
            }

            var error = Marshal.GetLastWin32Error();
            if (error == NativeMethods.ERROR_NOT_ALL_ASSIGNED)
            {
                _logger.LogWarning("Privilege SeDebugPrivilege not assigned to the service account.");
            }
            else if (error != 0)
            {
                _logger.LogWarning("AdjustTokenPrivileges returned warning {Error} for SeDebugPrivilege", error);
            }
        }
        finally
        {
            NativeMethods.CloseHandle(tokenHandle);
        }
    }

    private static class NativeMethods
    {
        public const uint WTS_SESSION_ID_NONE = 0xFFFFFFFF;
        public const int TOKEN_QUERY = 0x0008;
        public const int TOKEN_ADJUST_PRIVILEGES = 0x0020;
        public const uint SE_PRIVILEGE_ENABLED = 0x00000002;
        public const int ERROR_NOT_ALL_ASSIGNED = 1300;
        public const int WTS_SESSIONSTATE_UNKNOWN = unchecked((int)0xFFFFFFFF);
        public const int WTS_SESSIONSTATE_LOCK = 0;
        public const int WTS_SESSIONSTATE_UNLOCK = 1;
        public const int WINSTATIONNAME_LENGTH = 32;
        public const int USERNAME_LENGTH = 20;
        public const int DOMAIN_LENGTH = 17;

        [DllImport("wtsapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool WTSQuerySessionInformation(IntPtr hServer, uint sessionId, WTS_INFO_CLASS wtsInfoClass, out IntPtr ppBuffer, out uint pBytesReturned);

        [DllImport("wtsapi32.dll")]
        public static extern void WTSFreeMemory(IntPtr pMemory);

        [DllImport("kernel32.dll")]
        public static extern uint WTSGetActiveConsoleSessionId();

        [DllImport("advapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool OpenProcessToken(IntPtr processHandle, int desiredAccess, out IntPtr tokenHandle);

        [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool LookupPrivilegeValue(string? lpSystemName, string lpName, out LUID luid);

        [DllImport("advapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool AdjustTokenPrivileges(IntPtr tokenHandle, [MarshalAs(UnmanagedType.Bool)] bool disableAllPrivileges, ref TOKEN_PRIVILEGES newState, int bufferLength, IntPtr previousState, IntPtr returnLength);

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool CloseHandle(IntPtr hObject);

        [StructLayout(LayoutKind.Sequential)]
        public struct LUID
        {
            public uint LowPart;
            public int HighPart;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct LUID_AND_ATTRIBUTES
        {
            public LUID Luid;
            public uint Attributes;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct TOKEN_PRIVILEGES
        {
            public uint PrivilegeCount;

            [MarshalAs(UnmanagedType.ByValArray, SizeConst = 1)]
            public LUID_AND_ATTRIBUTES[] Privileges;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct WTSINFOEX
        {
            public uint Level;
            public uint Reserved;
            public WTSINFOEX_LEVEL Data;
        }

        [StructLayout(LayoutKind.Explicit)]
        public struct WTSINFOEX_LEVEL
        {
            [FieldOffset(0)]
            public WTSINFOEX_LEVEL1 Level1;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        public struct WTSINFOEX_LEVEL1
        {
            public uint SessionId;
            public WTS_CONNECTSTATE_CLASS SessionState;
            public int SessionFlags;

            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = WINSTATIONNAME_LENGTH + 1)]
            public string WinStationName;

            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = USERNAME_LENGTH + 1)]
            public string UserName;

            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = DOMAIN_LENGTH + 1)]
            public string DomainName;

            public long LogonTime;
            public long ConnectTime;
            public long DisconnectTime;
            public long LastInputTime;
            public long CurrentTime;
            public uint IncomingBytes;
            public uint OutgoingBytes;
            public uint IncomingFrames;
            public uint OutgoingFrames;
            public uint IncomingCompressedBytes;
            public uint OutgoingCompressedBytes;
        }

        public enum WTS_INFO_CLASS
        {
            WTSInitialProgram,
            WTSApplicationName,
            WTSWorkingDirectory,
            WTSOEMId,
            WTSSessionId,
            WTSUserName,
            WTSWinStationName,
            WTSDomainName,
            WTSConnectState,
            WTSClientBuildNumber,
            WTSClientName,
            WTSClientDirectory,
            WTSClientProductId,
            WTSClientHardwareId,
            WTSClientAddress,
            WTSClientDisplay,
            WTSClientProtocolType,
            WTSIdleTime,
            WTSLogonTime,
            WTSIncomingBytes,
            WTSOutgoingBytes,
            WTSIncomingFrames,
            WTSOutgoingFrames,
            WTSClientInfo,
            WTSSessionInfo,
            WTSSessionInfoEx,
            WTSConfigInfo,
            WTSValidationInfo,
            WTSSessionAddressV4,
            WTSIsRemoteSession
        }

        public enum WTS_CONNECTSTATE_CLASS
        {
            WTSActive,
            WTSConnected,
            WTSConnectQuery,
            WTSShadow,
            WTSDisconnected,
            WTSIdle,
            WTSListen,
            WTSReset,
            WTSDown,
            WTSInit
        }

    }
}
