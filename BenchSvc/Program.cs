using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Threading;
using System.Threading.Tasks;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Http;
using Microsoft.AspNetCore.Http.Json;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;

var builder = WebApplication.CreateBuilder(args);

var controlOptions = ControlOptions.FromConfiguration(builder.Configuration);
Directory.CreateDirectory(controlOptions.WorkingDirectory);

builder.Host.UseWindowsService(options => options.ServiceName = controlOptions.ServiceName);
builder.WebHost.UseUrls(controlOptions.ListenUrl);

builder.Services.ConfigureHttpJsonOptions(options =>
{
    options.SerializerOptions.PropertyNamingPolicy = JsonNamingPolicy.CamelCase;
    options.SerializerOptions.TypeInfoResolverChain.Insert(0, BenchJsonSerializerContext.Default);
});

builder.Services.AddSingleton(controlOptions);
builder.Services.AddSingleton<ServiceState>();
builder.Services.AddSingleton<CommandRunner>();
builder.Services.AddSingleton<DesktopCleaner>();
builder.Services.AddSingleton<SystemInspector>();
builder.Services.AddSingleton<DesktopHealthProbe>();

var app = builder.Build();

var serviceState = app.Services.GetRequiredService<ServiceState>();
app.Lifetime.ApplicationStarted.Register(() =>
{
    serviceState.InitializedAtUtc = DateTimeOffset.UtcNow;
    serviceState.IsInitialized = true;
});

app.MapGet("/healthz", () => Results.Ok(new { status = "ok" }));
app.MapGet("/healthz/desktop", (DesktopHealthProbe probe) => probe.IsReady()
    ? Results.Ok(new { ready = true })
    : Results.StatusCode(StatusCodes.Status503ServiceUnavailable));

app.MapPost("/prepare", async (ControlOptions options, DesktopCleaner cleaner, CancellationToken cancellationToken) =>
{
    var cleanupResult = await cleaner.CleanAsync(cancellationToken);
    FileSystemHelpers.ClearDirectory(options.WorkingDirectory);
    return Results.Ok(new
    {
        status = "prepared",
        cleanup = cleanupResult
    });
});

app.MapPost("/start_task", async (CommandRequest request, CommandRunner runner, ControlOptions options, ServiceState serviceState, CancellationToken ct) =>
{
    var result = await runner.RunAsync(request, options, serviceState, ct);
    return result.Success ? Results.Ok(result) : Results.BadRequest(result);
});

app.MapPost("/inject_event", async (EventRequest request, CommandRunner runner, ControlOptions options, ServiceState serviceState, CancellationToken ct) =>
{
    if (!string.Equals(request.Action, "run_command", StringComparison.OrdinalIgnoreCase))
    {
        return Results.BadRequest(new { message = "Only run_command action is supported." });
    }

    var command = request.ToCommandRequest();
    var result = await runner.RunAsync(command, options, serviceState, ct);
    return result.Success ? Results.Ok(result) : Results.BadRequest(result);
});

app.MapPost("/execute_event", async (HttpContext context, CommandRunner runner, ControlOptions options, ServiceState serviceState, ILogger<Program> logger, CancellationToken ct) =>
{
    using var reader = new StreamReader(context.Request.Body);
    var requestBody = await reader.ReadToEndAsync(ct);
    var request = JsonSerializer.Deserialize<ExecuteEventRequest>(requestBody, new JsonSerializerOptions
    {
        PropertyNameCaseInsensitive = true
    });

    if (request == null || string.IsNullOrWhiteSpace(request.EventType))
    {
        return Results.BadRequest(new { success = false, message = "EventType is required." });
    }

    try
    {
        var eventType = request.EventType.ToLowerInvariant();
        var parameters = request.Parameters ?? new Dictionary<string, object>();

        switch (eventType)
        {
            case "terminate_process":
                return await EventHandlers.HandleTerminateProcess(parameters, logger, ct);

            case "execute_command":
                return await EventHandlers.HandleExecuteCommand(parameters, runner, options, serviceState, logger, ct);

            case "trigger_dialog":
                return await EventHandlers.HandleTriggerDialog(parameters, logger, ct);

            default:
                return Results.BadRequest(new { success = false, message = $"Unknown event type: {request.EventType}" });
        }
    }
    catch (Exception ex)
    {
        logger.LogError(ex, "Error executing event {EventType}", request.EventType);
        return Results.BadRequest(new { success = false, message = $"Event execution failed: {ex.Message}" });
    }
});

app.MapGet("/snapshot_state", async (SystemInspector inspector, ControlOptions options, ServiceState serviceState, CancellationToken ct) =>
{
    var snapshot = await inspector.BuildSnapshotAsync(options, serviceState, ct);
    return Results.Ok(snapshot);
});

app.MapPost("/fetch_file", async (HttpContext context, ControlOptions options, ServiceState serviceState, CancellationToken ct) =>
{
    using var reader = new StreamReader(context.Request.Body);
    var requestBody = await reader.ReadToEndAsync(ct);
    var request = JsonSerializer.Deserialize<FetchFileRequest>(requestBody, new JsonSerializerOptions
    {
        PropertyNameCaseInsensitive = true
    });

    if (request is null || string.IsNullOrWhiteSpace(request.RelativePath))
    {
        return Results.BadRequest(new { message = "RelativePath is required." });
    }

    var workingDirectory = serviceState.WorkingDirectoryOverride ?? options.WorkingDirectory;
    var root = Path.GetFullPath(workingDirectory);
    var sanitized = request.RelativePath.Replace('/', Path.DirectorySeparatorChar).Replace("..", string.Empty).TrimStart(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
    var combined = Path.Combine(root, sanitized);
    var fullPath = Path.GetFullPath(combined);

    if (!fullPath.StartsWith(root, StringComparison.OrdinalIgnoreCase))
    {
        return Results.BadRequest(new { message = "Requested path is outside the working directory." });
    }

    if (!File.Exists(fullPath))
    {
        return Results.NotFound(new { message = $"File not found: {request.RelativePath}" });
    }

    try
    {
        await using var stream = new FileStream(fullPath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite);
        await using var memory = new MemoryStream();
        await stream.CopyToAsync(memory, ct);
        var base64 = Convert.ToBase64String(memory.ToArray());
        return Results.Ok(new { relativePath = request.RelativePath, content = base64 });
    }
    catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
    {
        return Results.BadRequest(new { message = $"Failed to read file: {ex.Message}" });
    }
});

app.MapPost("/set_working_directory", async (HttpContext context, ServiceState serviceState) =>
{
    using var reader = new StreamReader(context.Request.Body);
    var requestBody = await reader.ReadToEndAsync();
    var request = JsonSerializer.Deserialize<SetWorkingDirectoryRequest>(requestBody, new JsonSerializerOptions
    {
        PropertyNameCaseInsensitive = true
    });

    if (request == null || string.IsNullOrWhiteSpace(request.WorkingDirectory))
    {
        return Results.BadRequest(new { message = "WorkingDirectory is required." });
    }

    var expandedPath = Environment.ExpandEnvironmentVariables(request.WorkingDirectory);
    var fullPath = Path.GetFullPath(expandedPath);

    try
    {
        Directory.CreateDirectory(fullPath);
        serviceState.WorkingDirectoryOverride = fullPath;
        return Results.Ok(new { workingDirectory = fullPath });
    }
    catch (Exception ex)
    {
        return Results.BadRequest(new { message = $"Failed to set working directory: {ex.Message}" });
    }
});

app.Run();

internal sealed class CommandRunner
{
    private readonly ILogger<CommandRunner> _logger;

    public CommandRunner(ILogger<CommandRunner> logger)
    {
        _logger = logger;
    }

    public async Task<CommandResult> RunAsync(CommandRequest request, ControlOptions options, ServiceState serviceState, CancellationToken cancellationToken)
    {
        if (string.IsNullOrWhiteSpace(request.CommandPath))
        {
            return CommandResult.Failure("CommandPath is required.");
        }

        var workingDirectory = ResolveWorkingDirectory(request.WorkingDirectory, options.WorkingDirectory, serviceState.WorkingDirectoryOverride);
        Directory.CreateDirectory(workingDirectory);

        var startInfo = new ProcessStartInfo
        {
            FileName = Environment.ExpandEnvironmentVariables(request.CommandPath),
            Arguments = string.IsNullOrWhiteSpace(request.Arguments) ? string.Empty : request.Arguments,
            WorkingDirectory = workingDirectory,
            UseShellExecute = false,
            RedirectStandardOutput = request.WaitForExit,
            RedirectStandardError = request.WaitForExit,
            CreateNoWindow = true
        };

        Process? process = null;
        var startedAt = DateTimeOffset.UtcNow;

        try
        {
            process = new Process { StartInfo = startInfo, EnableRaisingEvents = false };
            if (!process.Start())
            {
                return CommandResult.Failure("Process failed to start.");
            }

            if (!request.WaitForExit)
            {
                _logger.LogInformation("Started process {Path} with PID {Pid}", request.CommandPath, process.Id);
                return CommandResult.Started(process.Id, startedAt);
            }

            await WaitForProcessAsync(process, request.TimeoutSeconds, cancellationToken);

            var stdout = await process.StandardOutput.ReadToEndAsync(cancellationToken);
            var stderr = await process.StandardError.ReadToEndAsync(cancellationToken);
            var completedAt = DateTimeOffset.UtcNow;

            return CommandResult.Completed(process.Id, process.ExitCode, startedAt, completedAt, stdout, stderr);
        }
        catch (OperationCanceledException)
        {
            _logger.LogWarning("Command execution cancelled ({Path}).", request.CommandPath);
            if (process is not null && !process.HasExited)
            {
                TryKill(process, true);
            }

            return CommandResult.Failure("Command execution cancelled.");
        }
        catch (TimeoutException ex)
        {
            _logger.LogWarning("Command timed out ({Path}): {Message}", request.CommandPath, ex.Message);
            if (process is not null && !process.HasExited)
            {
                TryKill(process, true);
            }

            return CommandResult.Failure(ex.Message);
        }
        catch (Exception ex)
        {
            _logger.LogWarning("Command failed to start ({Path}): {Message}", request.CommandPath, ex.Message);
            return CommandResult.Failure(ex.Message);
        }
        finally
        {
            process?.Dispose();
        }
    }

    private static async Task WaitForProcessAsync(Process process, int? timeoutSeconds, CancellationToken cancellationToken)
    {
        if (timeoutSeconds is null)
        {
            await process.WaitForExitAsync(cancellationToken);
            return;
        }

        using var timeoutCts = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        timeoutCts.CancelAfter(TimeSpan.FromSeconds(timeoutSeconds.Value));

        try
        {
            await process.WaitForExitAsync(timeoutCts.Token);
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            throw new TimeoutException($"Process exceeded timeout of {timeoutSeconds.Value} seconds.");
        }
    }

    private static string ResolveWorkingDirectory(string? requestedPath, string defaultPath, string? overridePath)
    {
        // If an override is set, use it as the base directory instead of the default
        var basePath = overridePath ?? defaultPath;

        if (string.IsNullOrWhiteSpace(requestedPath))
        {
            return basePath;
        }

        var expanded = Environment.ExpandEnvironmentVariables(requestedPath);
        if (Path.IsPathRooted(expanded))
        {
            return Path.GetFullPath(expanded);
        }

        return Path.GetFullPath(Path.Combine(basePath, expanded));
    }

    private static void TryKill(Process process, bool entireProcessTree)
    {
        try
        {
            process.Kill(entireProcessTree);
        }
        catch
        {
            // ignored
        }
    }
}

internal sealed class DesktopCleaner
{
    private const int GracefulCloseTimeoutSeconds = 5;

    private static readonly HashSet<string> DefaultAllowList = new(StringComparer.OrdinalIgnoreCase)
    {
        "Idle",
        "System",
        "smss",
        "csrss",
        "wininit",
        "services",
        "lsass",
        "winlogon",
        "fontdrvhost",
        "dwm",
        "explorer",
        "sihost",
        "ctfmon",
        "RuntimeBroker",
        "ShellExperienceHost",
        "StartMenuExperienceHost",
        "SearchApp",
        "taskhostw",
        "TextInputHost"
    };

    private readonly ILogger<DesktopCleaner> _logger;
    private readonly HashSet<string> _allowList;

    public DesktopCleaner(ILogger<DesktopCleaner> logger, IConfiguration configuration)
    {
        _logger = logger;
        _allowList = new HashSet<string>(DefaultAllowList, StringComparer.OrdinalIgnoreCase);

        var serviceName = Path.GetFileNameWithoutExtension(Environment.ProcessPath);
        if (!string.IsNullOrWhiteSpace(serviceName))
        {
            _allowList.Add(serviceName);
        }

        var additionalAllowList = configuration["Control:DesktopCleaning:ProcessAllowList"]
            ?? Environment.GetEnvironmentVariable("BENCHSVC_DESKTOP_ALLOWLIST");
        if (!string.IsNullOrWhiteSpace(additionalAllowList))
        {
            foreach (var entry in additionalAllowList.Split(new[] { ',', ';' }, StringSplitOptions.RemoveEmptyEntries))
            {
                _allowList.Add(entry.Trim());
            }
        }

        EnableRequiredPrivileges();
    }

    public async Task<DesktopCleanupResult> CleanAsync(CancellationToken cancellationToken)
    {
        var targetSessions = ResolveTargetSessions();
        if (targetSessions.Count == 0)
        {
            _logger.LogInformation("No active user sessions detected; skipping desktop cleanup.");
            return DesktopCleanupResult.None;
        }

        var attempted = 0;
        var terminated = 0;
        var errors = new List<string>();

        foreach (var process in Process.GetProcesses())
        {
            using (process)
            {
                if (cancellationToken.IsCancellationRequested)
                {
                    break;
                }

                if (!targetSessions.Contains(unchecked((uint)process.SessionId)))
                {
                    continue;
                }

                if (ShouldSkipProcess(process))
                {
                    continue;
                }

                var processName = SafeGetProcessName(process);

                attempted++;

                try
                {
                    if (process.CloseMainWindow())
                    {
                        if (await WaitForExitAsync(process, TimeSpan.FromSeconds(GracefulCloseTimeoutSeconds), cancellationToken))
                        {
                            terminated++;
                            continue;
                        }
                    }

                    if (!process.HasExited)
                    {
                        _logger.LogInformation("Force terminating {Name} ({Pid})", processName, process.Id);
                        process.Kill(entireProcessTree: true);
                        terminated++;
                    }
                }
                catch (Exception ex) when (ex is InvalidOperationException or NotSupportedException or Win32Exception)
                {
                    _logger.LogWarning(ex, "Failed to terminate {Name} ({Pid})", processName, process.Id);
                    errors.Add($"Failed: {processName} ({process.Id}) - {ex.Message}");
                }
            }
        }

        _logger.LogInformation("Desktop cleanup attempted to stop {Attempted} processes and force terminated {Terminated}.", attempted, terminated);
        return new DesktopCleanupResult(targetSessions.ToArray(), attempted, terminated, errors);
    }

    private bool ShouldSkipProcess(Process process)
    {
        if (process.HasExited)
        {
            return true;
        }

        if (process.Id == Environment.ProcessId)
        {
            return true;
        }

        var processName = SafeGetProcessName(process);

        if (_allowList.Contains(processName))
        {
            return true;
        }

        var executableName = SafeGetProcessFileName(process);
        if (!string.IsNullOrEmpty(executableName))
        {
            var nameWithoutExtension = Path.GetFileNameWithoutExtension(executableName);
            if (!string.IsNullOrEmpty(nameWithoutExtension) && _allowList.Contains(nameWithoutExtension))
            {
                return true;
            }
        }

        return false;
    }

    private HashSet<uint> ResolveTargetSessions()
    {
        var sessions = new HashSet<uint>();

        var consoleSession = NativeMethods.WTSGetActiveConsoleSessionId();
        if (consoleSession != NativeMethods.WTS_SESSION_ID_NONE)
        {
            sessions.Add(consoleSession);
        }

        if (NativeMethods.WTSEnumerateSessions(IntPtr.Zero, 0, 1, out var sessionInfoPtr, out var sessionCount))
        {
            try
            {
                var dataSize = Marshal.SizeOf<NativeMethods.WTS_SESSION_INFO>();
                for (var i = 0; i < sessionCount; i++)
                {
                    var current = IntPtr.Add(sessionInfoPtr, i * dataSize);
                    var sessionInfo = Marshal.PtrToStructure<NativeMethods.WTS_SESSION_INFO>(current);
                    if (sessionInfo.State == NativeMethods.WTS_CONNECTSTATE_CLASS.WTSActive)
                    {
                        sessions.Add(sessionInfo.SessionId);
                    }
                }
            }
            finally
            {
                NativeMethods.WTSFreeMemory(sessionInfoPtr);
            }
        }

        return sessions;
    }

    private void EnableRequiredPrivileges()
    {
        if (!NativeMethods.OpenProcessToken(Process.GetCurrentProcess().Handle, NativeMethods.TOKEN_ADJUST_PRIVILEGES | NativeMethods.TOKEN_QUERY, out var tokenHandle))
        {
            _logger.LogWarning("Failed to open process token for privilege adjustment: {Error}", Marshal.GetLastWin32Error());
            return;
        }

        try
        {
            foreach (var privilege in new[] { "SeDebugPrivilege", "SeIncreaseQuotaPrivilege" })
            {
                EnablePrivilege(tokenHandle, privilege);
            }
        }
        finally
        {
            NativeMethods.CloseHandle(tokenHandle);
        }
    }

    private void EnablePrivilege(IntPtr tokenHandle, string privilegeName)
    {
        if (!NativeMethods.LookupPrivilegeValue(null, privilegeName, out var luid))
        {
            _logger.LogWarning("LookupPrivilegeValue failed for {Privilege}: {Error}", privilegeName, Marshal.GetLastWin32Error());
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
            _logger.LogWarning("AdjustTokenPrivileges failed for {Privilege}: {Error}", privilegeName, Marshal.GetLastWin32Error());
            return;
        }

        var error = Marshal.GetLastWin32Error();
        if (error == NativeMethods.ERROR_NOT_ALL_ASSIGNED)
        {
            _logger.LogWarning("Privilege {Privilege} not assigned to the service account.", privilegeName);
        }
        else if (error != 0)
        {
            _logger.LogWarning("AdjustTokenPrivileges returned warning {Error} for {Privilege}", error, privilegeName);
        }
    }

    private static string? SafeGetProcessFileName(Process process)
    {
        try
        {
            return process.MainModule?.FileName;
        }
        catch (Exception ex) when (ex is Win32Exception or InvalidOperationException)
        {
            return null;
        }
    }

    private static string SafeGetProcessName(Process process)
    {
        try
        {
            return process.ProcessName;
        }
        catch (Exception ex) when (ex is InvalidOperationException or Win32Exception)
        {
            return $"<unknown:{process.Id}>";
        }
    }

    private static async Task<bool> WaitForExitAsync(Process process, TimeSpan timeout, CancellationToken cancellationToken)
    {
        using var delayCts = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        delayCts.CancelAfter(timeout);

        try
        {
            await process.WaitForExitAsync(delayCts.Token);
            return true;
        }
        catch (OperationCanceledException)
        {
            return process.HasExited;
        }
    }

    private static class NativeMethods
    {
        public const uint WTS_SESSION_ID_NONE = 0xFFFFFFFF;
        public const int TOKEN_QUERY = 0x0008;
        public const int TOKEN_ADJUST_PRIVILEGES = 0x0020;
        public const uint SE_PRIVILEGE_ENABLED = 0x00000002;
        public const int ERROR_NOT_ALL_ASSIGNED = 1300;

        [DllImport("kernel32.dll")]
        public static extern uint WTSGetActiveConsoleSessionId();

        [DllImport("wtsapi32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool WTSEnumerateSessions(IntPtr hServer, int reserved, int version, out IntPtr ppSessionInfo, out int pCount);

        [DllImport("wtsapi32.dll")]
        public static extern void WTSFreeMemory(IntPtr pMemory);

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
        public struct WTS_SESSION_INFO
        {
            public uint SessionId;

            [MarshalAs(UnmanagedType.LPWStr)]
            public string? pWinStationName;

            public WTS_CONNECTSTATE_CLASS State;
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

internal sealed class SystemInspector
{
    public Task<SystemSnapshot> BuildSnapshotAsync(ControlOptions options, ServiceState serviceState, CancellationToken cancellationToken)
    {
        return Task.Run(() => CollectSnapshot(options, serviceState), cancellationToken);
    }

    private static SystemSnapshot CollectSnapshot(ControlOptions options, ServiceState serviceState)
    {
        var files = new List<FileEntry>();
        var truncated = false;
        var totalFiles = 0;
        var maxFiles = Math.Max(0, options.SnapshotMaxFiles);
        var recentFiles = new PriorityQueue<FileEntry, DateTime>();

        // Use working directory override if set, otherwise use default
        var workingDirectory = serviceState.WorkingDirectoryOverride ?? options.WorkingDirectory;

        if (Directory.Exists(workingDirectory))
        {
            var root = Path.GetFullPath(workingDirectory);
            var directories = new Stack<string>();
            directories.Push(root);

            string MakeRelativePath(string path)
            {
                var relative = Path.GetRelativePath(root, path);
                return string.IsNullOrEmpty(relative) ? "." : relative;
            }

            bool ShouldInclude(DateTime candidateTimestampUtc)
            {
                if (maxFiles == 0)
                {
                    return false;
                }

                if (recentFiles.Count < maxFiles)
                {
                    return true;
                }

                if (recentFiles.TryPeek(out _, out var oldestTimestampUtc))
                {
                    return candidateTimestampUtc >= oldestTimestampUtc;
                }

                return false;
            }

            void ConsiderEntry(DateTime lastWriteTimeUtc, Func<FileEntry> entryFactory)
            {
                totalFiles++;

                if (maxFiles == 0)
                {
                    truncated = totalFiles > 0 || truncated;
                    return;
                }

                if (!ShouldInclude(lastWriteTimeUtc))
                {
                    truncated = true;
                    return;
                }

                var entry = entryFactory();

                if (recentFiles.Count < maxFiles)
                {
                    recentFiles.Enqueue(entry, lastWriteTimeUtc);
                }
                else
                {
                    recentFiles.EnqueueDequeue(entry, lastWriteTimeUtc);
                    truncated = true;
                }
            }

            while (directories.Count > 0)
            {
                var currentDirectory = directories.Pop();

                try
                {
                    foreach (var file in Directory.EnumerateFiles(currentDirectory))
                    {
                        var relativePath = MakeRelativePath(file);

                        try
                        {
                            var info = new FileInfo(file);
                            var lastWriteTimeUtc = info.LastWriteTimeUtc;
                            ConsiderEntry(lastWriteTimeUtc, () => new FileEntry
                            {
                                RelativePath = relativePath,
                                Length = info.Length,
                                LastWriteTimeUtc = lastWriteTimeUtc,
                                Sha256Hex = TryComputeSha256(file)
                            });
                        }
                        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
                        {
                            var errorTimestamp = DateTime.UtcNow;
                            ConsiderEntry(errorTimestamp, () => new FileEntry
                            {
                                RelativePath = relativePath,
                                Length = 0,
                                LastWriteTimeUtc = errorTimestamp,
                                Notes = ex.Message
                            });
                        }
                    }
                }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
                {
                    var errorTimestamp = DateTime.UtcNow;
                    ConsiderEntry(errorTimestamp, () => new FileEntry
                    {
                        RelativePath = MakeRelativePath(currentDirectory),
                        Length = 0,
                        LastWriteTimeUtc = errorTimestamp,
                        Notes = $"Failed to enumerate files: {ex.Message}"
                    });
                }

                try
                {
                    foreach (var subDirectory in Directory.EnumerateDirectories(currentDirectory))
                    {
                        if (IsReparsePoint(subDirectory))
                        {
                            continue;
                        }

                        directories.Push(subDirectory);
                    }
                }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
                {
                    var errorTimestamp = DateTime.UtcNow;
                    ConsiderEntry(errorTimestamp, () => new FileEntry
                    {
                        RelativePath = MakeRelativePath(currentDirectory),
                        Length = 0,
                        LastWriteTimeUtc = errorTimestamp,
                        Notes = $"Failed to enumerate directories: {ex.Message}"
                    });
                }
            }

            if (maxFiles > 0)
            {
                files = recentFiles.UnorderedItems
                    .Select(item => item.Element)
                    .OrderByDescending(entry => entry.LastWriteTimeUtc)
                    .ThenBy(entry => entry.RelativePath, StringComparer.OrdinalIgnoreCase)
                    .ToList();
            }
        }

        if (maxFiles == 0)
        {
            files = new List<FileEntry>();
            truncated = totalFiles > 0;
        }

        return new SystemSnapshot
        {
            CapturedAtUtc = DateTimeOffset.UtcNow,
            MachineName = Environment.MachineName,
            WorkingDirectory = workingDirectory,
            Files = files,
            FilesTruncated = truncated
        };
    }

    private static string? TryComputeSha256(string path)
    {
        try
        {
            using var stream = File.Open(path, FileMode.Open, FileAccess.Read, FileShare.Read);
            using var sha = SHA256.Create();
            var hash = sha.ComputeHash(stream);
            return System.Convert.ToHexString(hash).ToLowerInvariant();
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            return null;
        }
    }

    private static bool IsReparsePoint(string path)
    {
        try
        {
            var attributes = File.GetAttributes(path);
            return (attributes & FileAttributes.ReparsePoint) != 0;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            return false;
        }
    }
}

internal static class FileSystemHelpers
{
    public static void ClearDirectory(string path)
    {
        Directory.CreateDirectory(path);
        var directory = new DirectoryInfo(path);

        foreach (var file in directory.EnumerateFiles())
        {
            file.Delete();
        }

        foreach (var dir in directory.EnumerateDirectories())
        {
            dir.Delete(true);
        }
    }
}

internal sealed class ControlOptions
{
    public const string DefaultServiceName = "Bench Control Service";
    public const int DefaultSnapshotMaxFiles = 200;

    public string ServiceName { get; set; } = DefaultServiceName;
    public string WorkingDirectory { get; set; } = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "BenchSvc", "work");
    public string ListenUrl { get; set; } = "http://127.0.0.1:5000";
    public int SnapshotMaxFiles { get; set; } = DefaultSnapshotMaxFiles;

    public static ControlOptions FromConfiguration(ConfigurationManager configuration)
    {
        var options = new ControlOptions();

        var workingDir = configuration["Control:WorkingDirectory"] ?? Environment.GetEnvironmentVariable("BENCHSVC_WORKDIR");
        if (!string.IsNullOrWhiteSpace(workingDir))
        {
            options.WorkingDirectory = Environment.ExpandEnvironmentVariables(workingDir);
        }

        var serviceName = configuration["Control:ServiceName"] ?? Environment.GetEnvironmentVariable("BENCHSVC_SERVICENAME");
        if (!string.IsNullOrWhiteSpace(serviceName))
        {
            options.ServiceName = serviceName;
        }

        var listenUrl = configuration["Control:ListenUrl"] ?? Environment.GetEnvironmentVariable("BENCHSVC_LISTENURL");
        if (!string.IsNullOrWhiteSpace(listenUrl))
        {
            options.ListenUrl = listenUrl;
        }

        if (int.TryParse(configuration["Control:SnapshotMaxFiles"], out var maxFiles) && maxFiles > 0)
        {
            options.SnapshotMaxFiles = Math.Min(maxFiles, DefaultSnapshotMaxFiles);
        }

        options.WorkingDirectory = Path.GetFullPath(options.WorkingDirectory);
        options.ListenUrl = options.ListenUrl.Trim();

        return options;
    }
}

internal sealed record CommandRequest
{
    public string CommandPath { get; init; } = string.Empty;
    public string? Arguments { get; init; }
    public string? WorkingDirectory { get; init; }
    public bool WaitForExit { get; init; }
    public int? TimeoutSeconds { get; init; }
}

internal sealed record SetWorkingDirectoryRequest
{
    public string WorkingDirectory { get; init; } = string.Empty;
}

internal sealed record FetchFileRequest
{
    public string RelativePath { get; init; } = string.Empty;
}

internal sealed record ExecuteEventRequest
{
    public string EventType { get; init; } = string.Empty;
    public Dictionary<string, object>? Parameters { get; init; }
}

internal sealed record CommandResult
{
    public bool Success { get; init; }
    public string? Message { get; init; }
    public int? ProcessId { get; init; }
    public int? ExitCode { get; init; }
    public DateTimeOffset? StartedAtUtc { get; init; }
    public DateTimeOffset? CompletedAtUtc { get; init; }
    public string? StandardOutput { get; init; }
    public string? StandardError { get; init; }

    public static CommandResult Failure(string message) => new()
    {
        Success = false,
        Message = message
    };

    public static CommandResult Started(int processId, DateTimeOffset startedAtUtc) => new()
    {
        Success = true,
        Message = "Process started.",
        ProcessId = processId,
        StartedAtUtc = startedAtUtc
    };

    public static CommandResult Completed(int processId, int exitCode, DateTimeOffset startedAtUtc, DateTimeOffset completedAtUtc, string? stdout, string? stderr) => new()
    {
        Success = true,
        Message = "Process completed.",
        ProcessId = processId,
        ExitCode = exitCode,
        StartedAtUtc = startedAtUtc,
        CompletedAtUtc = completedAtUtc,
        StandardOutput = stdout,
        StandardError = stderr
    };
}

internal sealed class ServiceState
{
    public string? WorkingDirectoryOverride { get; set; }
    public bool IsInitialized { get; set; }
    public DateTimeOffset? InitializedAtUtc { get; set; }
}

internal sealed record EventRequest
{
    public string Action { get; init; } = string.Empty;
    public Dictionary<string, string>? Parameters { get; init; }

    public CommandRequest ToCommandRequest()
    {
        var parameters = Parameters is null
            ? new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase)
            : new Dictionary<string, string>(Parameters, StringComparer.OrdinalIgnoreCase);

        parameters.TryGetValue("path", out var commandPath);
        parameters.TryGetValue("arguments", out var arguments);
        parameters.TryGetValue("workingDirectory", out var workingDirectory);
        parameters.TryGetValue("waitForExit", out var waitForExitValue);
        parameters.TryGetValue("timeoutSeconds", out var timeoutSecondsValue);

        bool waitForExit = bool.TryParse(waitForExitValue, out var waitParsed) && waitParsed;
        int? timeoutSeconds = int.TryParse(timeoutSecondsValue, out var timeoutParsed) ? timeoutParsed : null;

        return new CommandRequest
        {
            CommandPath = commandPath ?? string.Empty,
            Arguments = arguments,
            WorkingDirectory = workingDirectory,
            WaitForExit = waitForExit,
            TimeoutSeconds = timeoutSeconds
        };
    }
}

internal sealed record SystemSnapshot
{
    public DateTimeOffset CapturedAtUtc { get; init; }
    public string MachineName { get; init; } = string.Empty;
    public string WorkingDirectory { get; init; } = string.Empty;
    public IReadOnlyList<FileEntry> Files { get; init; } = Array.Empty<FileEntry>();
    public bool FilesTruncated { get; init; }
}

internal sealed record FileEntry
{
    public string RelativePath { get; init; } = string.Empty;
    public long Length { get; init; }
    public DateTime LastWriteTimeUtc { get; init; }
    public string? Sha256Hex { get; init; }
    public string? Notes { get; init; }
}

internal static class EventHandlers
{
    private static string? GetStringParameter(Dictionary<string, object> parameters, string key)
    {
        if (!parameters.TryGetValue(key, out var value))
        {
            return null;
        }

        // Handle JsonElement (from System.Text.Json deserialization)
        if (value is JsonElement jsonElement)
        {
            return jsonElement.ValueKind == JsonValueKind.String ? jsonElement.GetString() : null;
        }

        return value?.ToString();
    }

    public static Task<IResult> HandleTerminateProcess(Dictionary<string, object> parameters, ILogger logger, CancellationToken ct)
    {
        var processName = GetStringParameter(parameters, "processName");
        
        if (string.IsNullOrWhiteSpace(processName))
        {
            return Task.FromResult(Results.BadRequest(new { success = false, message = "processName parameter is required." }));
        }

        try
        {
            var processes = Process.GetProcessesByName(processName);
            if (processes.Length == 0)
            {
                logger.LogWarning("No processes found with name {ProcessName}", processName);
                return Task.FromResult<IResult>(Results.Ok(new { success = true, message = $"No processes found with name '{processName}'", terminated = 0 }));
            }

            var terminated = 0;
            foreach (var process in processes)
            {
                try
                {
                    using (process)
                    {
                        if (!process.HasExited)
                        {
                            logger.LogInformation("Terminating process {ProcessName} (PID: {Pid})", processName, process.Id);
                            process.Kill(entireProcessTree: true);
                            terminated++;
                        }
                    }
                }
                catch (Exception ex) when (ex is InvalidOperationException or Win32Exception)
                {
                    logger.LogWarning(ex, "Failed to terminate process {ProcessName} (PID: {Pid})", processName, process.Id);
                }
            }

            logger.LogInformation("Terminated {Count} process(es) with name {ProcessName}", terminated, processName);
            return Task.FromResult<IResult>(Results.Ok(new { success = true, message = $"Terminated {terminated} process(es)", terminated }));
        }
        catch (Exception ex)
        {
            logger.LogError(ex, "Error terminating process {ProcessName}", processName);
            return Task.FromResult<IResult>(Results.BadRequest(new { success = false, message = $"Failed to terminate process: {ex.Message}" }));
        }
    }

    public static async Task<IResult> HandleExecuteCommand(Dictionary<string, object> parameters, CommandRunner runner, ControlOptions options, ServiceState serviceState, ILogger logger, CancellationToken ct)
    {
        try
        {
            var commandPath = GetStringParameter(parameters, "commandPath");
            if (string.IsNullOrWhiteSpace(commandPath))
            {
                return Results.BadRequest(new { success = false, message = "commandPath parameter is required." });
            }

            var arguments = GetStringParameter(parameters, "arguments");
            var workingDirectory = GetStringParameter(parameters, "workingDirectory");
            
            bool waitForExit = false;
            if (parameters.TryGetValue("waitForExit", out var waitForExitObj))
            {
                if (waitForExitObj is JsonElement waitJsonElement && waitJsonElement.ValueKind == JsonValueKind.True)
                {
                    waitForExit = true;
                }
                else if (waitForExitObj is bool waitBool)
                {
                    waitForExit = waitBool;
                }
            }

            int? timeoutSeconds = null;
            if (parameters.TryGetValue("timeoutSeconds", out var timeoutObj))
            {
                if (timeoutObj is JsonElement timeoutJsonElement && timeoutJsonElement.ValueKind == JsonValueKind.Number)
                {
                    timeoutSeconds = timeoutJsonElement.GetInt32();
                }
                else if (timeoutObj is int timeoutInt)
                {
                    timeoutSeconds = timeoutInt;
                }
            }

            var command = new CommandRequest
            {
                CommandPath = commandPath,
                Arguments = arguments,
                WorkingDirectory = workingDirectory,
                WaitForExit = waitForExit,
                TimeoutSeconds = timeoutSeconds
            };

            var result = await runner.RunAsync(command, options, serviceState, ct);
            return Results.Ok(new { success = result.Success, message = result.Message, result });
        }
        catch (Exception ex)
        {
            logger.LogError(ex, "Error executing command");
            return Results.BadRequest(new { success = false, message = $"Failed to execute command: {ex.Message}" });
        }
    }

    public static Task<IResult> HandleTriggerDialog(Dictionary<string, object> parameters, ILogger logger, CancellationToken ct)
    {
        var dialogType = GetStringParameter(parameters, "dialogType");
        if (string.IsNullOrWhiteSpace(dialogType))
        {
            return Task.FromResult(Results.BadRequest(new { success = false, message = "dialogType parameter is required." }));
        }

        try
        {
            var dialogTypeLower = dialogType.ToLowerInvariant();
            switch (dialogTypeLower)
            {
                case "message_box":
                    var title = GetStringParameter(parameters, "title") ?? "Message";
                    var message = GetStringParameter(parameters, "message") ?? "This is a test message";
                    
                    // Use msg.exe to show a message box (non-blocking for the service)
                    var msgProcess = new Process
                    {
                        StartInfo = new ProcessStartInfo
                        {
                            FileName = "msg.exe",
                            Arguments = $"* /TIME:30 \"{message}\"",
                            UseShellExecute = false,
                            CreateNoWindow = true
                        }
                    };
                    msgProcess.Start();
                    logger.LogInformation("Triggered message box with title '{Title}'", title);
                    return Task.FromResult<IResult>(Results.Ok(new { success = true, message = "Message box triggered" }));

                default:
                    logger.LogWarning("Unsupported dialog type: {DialogType}", dialogType);
                    return Task.FromResult<IResult>(Results.BadRequest(new { success = false, message = $"Unsupported dialog type: {dialogType}" }));
            }
        }
        catch (Exception ex)
        {
            logger.LogError(ex, "Error triggering dialog {DialogType}", dialogType);
            return Task.FromResult<IResult>(Results.BadRequest(new { success = false, message = $"Failed to trigger dialog: {ex.Message}" }));
        }
    }
}

internal sealed record DesktopCleanupResult
{
    public static DesktopCleanupResult None { get; } = new()
    {
        TargetSessions = Array.Empty<uint>(),
        Attempted = 0,
        Terminated = 0,
        Errors = Array.Empty<string>()
    };

    public IReadOnlyList<uint> TargetSessions { get; init; } = Array.Empty<uint>();
    public int Attempted { get; init; }
    public int Terminated { get; init; }
    public IReadOnlyList<string> Errors { get; init; } = Array.Empty<string>();

    public DesktopCleanupResult()
    {
    }

    public DesktopCleanupResult(IReadOnlyList<uint> targetSessions, int attempted, int terminated, IReadOnlyList<string> errors)
    {
        TargetSessions = targetSessions;
        Attempted = attempted;
        Terminated = terminated;
        Errors = errors;
    }
}

[JsonSerializable(typeof(CommandRequest))]
[JsonSerializable(typeof(CommandResult))]
[JsonSerializable(typeof(EventRequest))]
[JsonSerializable(typeof(SetWorkingDirectoryRequest))]
[JsonSerializable(typeof(FetchFileRequest))]
[JsonSerializable(typeof(SystemSnapshot))]
[JsonSerializable(typeof(FileEntry))]
[JsonSerializable(typeof(DesktopCleanupResult))]
[JsonSerializable(typeof(Dictionary<string, string>))]
internal partial class BenchJsonSerializerContext : JsonSerializerContext;
