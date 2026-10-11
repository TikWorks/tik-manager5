using System.Diagnostics;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;

namespace Tik.Hub.Rpc;

/// <summary>How to find or start the sidecar.</summary>
public sealed record SidecarOptions
{
    /// <summary>The Python that has the engine installed (<c>python -m tik_manager5.sidecar</c>).</summary>
    public string Python { get; init; } = DefaultPython();

    /// <summary>Optional folder prepended to PYTHONPATH (a source checkout's <c>src</c>).</summary>
    public string? EnginePath { get; init; }

    /// <summary>Where the discovery file lives; null means the per-user default.</summary>
    public string? RuntimeDir { get; init; }

    /// <summary>Reuse a running sidecar found through the discovery file.</summary>
    public bool AllowAttach { get; init; } = true;

    public int IdleTimeoutSeconds { get; init; } = 300;

    public TimeSpan StartTimeout { get; init; } = TimeSpan.FromSeconds(30);

    /// <summary>Extra environment variables for a launched sidecar (tests point TIK_TRACKERS_CONFIG at a temp file).</summary>
    public IReadOnlyDictionary<string, string>? ExtraEnvironment { get; init; }

    /// <summary><c>TIK_PYTHON</c>, then the Python an installer put beside the hub, then PATH.</summary>
    public static string DefaultPython() =>
        Environment.GetEnvironmentVariable("TIK_PYTHON") is { Length: > 0 } fromEnv
            ? fromEnv
            : BundledPython(AppContext.BaseDirectory)
              ?? (OperatingSystem.IsWindows() ? "python" : "python3");

    /// <summary>
    /// The Python of an installed Tik Manager (packaging/build.py): the hub sits in
    /// <c>&lt;home&gt;/hub</c> (on macOS in <c>TikManager.app/Contents/MacOS</c>, with the home in
    /// <c>Contents/Resources/tik</c>), and the home holds <c>python/</c> and the engine in
    /// <c>src/tik_manager5</c>. Null when the hub does not run from such a layout (a source checkout).
    /// </summary>
    public static string? BundledPython(string hubDir, bool? windows = null)
    {
        var isWindows = windows ?? OperatingSystem.IsWindows();
        var dir = Path.TrimEndingDirectorySeparator(hubDir);
        foreach (var home in new[] { Path.Combine(dir, ".."), Path.Combine(dir, "..", "Resources", "tik") })
        {
            if (!Directory.Exists(Path.Combine(home, "src", "tik_manager5")))
                continue;
            var python = isWindows
                ? Path.Combine(home, "python", "python.exe")
                : Path.Combine(home, "python", "bin", "python3");
            if (File.Exists(python))
                return Path.GetFullPath(python);
        }
        return null;
    }
}

/// <summary>The discovery file (docs/sidecar-protocol.md, section 1).</summary>
public sealed record DiscoveryInfo(int Pid, int Port, string Token, int ProtocolVersion, string? Version)
{
    public const string FileName = "sidecar.json";

    /// <summary>
    /// <c>%LOCALAPPDATA%\Tik\run</c> on Windows; <c>$XDG_RUNTIME_DIR/tik</c> when that is an existing
    /// absolute folder; else <c>~/.tik/run</c>. Mirrors <c>tik_manager5.sidecar.discovery</c>.
    /// </summary>
    public static string DefaultRuntimeDir()
    {
        if (OperatingSystem.IsWindows())
        {
            var local = Environment.GetEnvironmentVariable("LOCALAPPDATA");
            if (string.IsNullOrEmpty(local))
                local = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "AppData", "Local");
            return Path.Combine(local, "Tik", "run");
        }
        var xdg = Environment.GetEnvironmentVariable("XDG_RUNTIME_DIR");
        if (!string.IsNullOrEmpty(xdg) && Path.IsPathRooted(xdg) && Directory.Exists(xdg))
            return Path.Combine(xdg, "tik");
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".tik", "run");
    }

    public static string PathIn(string? runtimeDir) => Path.Combine(runtimeDir ?? DefaultRuntimeDir(), FileName);

    /// <summary>Parse a discovery file; null when it is missing or malformed.</summary>
    public static DiscoveryInfo? Read(string path)
    {
        try
        {
            if (JsonNode.Parse(File.ReadAllText(path)) is not JsonObject o)
                return null;
            var port = o["port"]?.GetValue<int>();
            var token = o["token"]?.GetValue<string>();
            if (port is null || string.IsNullOrEmpty(token))
                return null;
            return new DiscoveryInfo(
                o["pid"]?.GetValue<int>() ?? 0,
                port.Value,
                token,
                o["protocol_version"]?.GetValue<int>() ?? 0,
                o["version"]?.GetValue<string>());
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException or FormatException)
        {
            return null;
        }
    }
}

/// <summary>A live sidecar: attached to a running one, or launched (and owned) by this hub.</summary>
public sealed class SidecarConnection : IAsyncDisposable
{
    public const int ProtocolVersion = 2;

    /// <summary>How long a call to a sidecar inside a DCC may take (a publish runs there).</summary>
    public static readonly TimeSpan DccCallTimeout = TimeSpan.FromMinutes(30);

    private readonly Process? _process;
    private readonly StringBuilder _stderr;

    private SidecarConnection(SidecarClient client, Hello hello, Process? process, StringBuilder stderr)
    {
        Client = client;
        Hello = hello;
        _process = process;
        _stderr = stderr;
    }

    public SidecarClient Client { get; }
    public Hello Hello { get; }

    /// <summary>True when this hub started the sidecar (it exits when the hub closes its stdin).</summary>
    public bool Owned => _process is not null;

    public string StderrTail
    {
        get
        {
            lock (_stderr)
                return _stderr.ToString();
        }
    }

    public static async Task<SidecarConnection> ConnectAsync(SidecarOptions options, CancellationToken ct = default)
    {
        if (options.AllowAttach)
        {
            var attached = await TryAttachAsync(DiscoveryInfo.PathIn(options.RuntimeDir), ct).ConfigureAwait(false);
            if (attached is not null)
                return attached;
        }
        return await LaunchAsync(options, ct).ConfigureAwait(false);
    }

    /// <summary>Attach through a discovery file when its process is alive and answers.</summary>
    public static async Task<SidecarConnection?> TryAttachAsync(string discoveryPath, CancellationToken ct = default)
    {
        var info = DiscoveryInfo.Read(discoveryPath);
        if (info is null || info.ProtocolVersion != ProtocolVersion || !IsAlive(info.Pid))
            return null;
        var client = new SidecarClient(info.Port, info.Token, TimeSpan.FromSeconds(60));
        try
        {
            using var quick = CancellationTokenSource.CreateLinkedTokenSource(ct);
            quick.CancelAfter(TimeSpan.FromSeconds(3));
            await client.CallRawAsync("engine.ping", null, quick.Token).ConfigureAwait(false);
            var hello = await client.CallAsync<Hello>("engine.hello", null, ct).ConfigureAwait(false);
            if (hello is null || hello.ProtocolVersion != ProtocolVersion)
                throw new SidecarException("protocol mismatch");
            if (hello.Dcc is not null)
            {
                // A DCC's publish (validate, extract, copy) can take minutes.
                client.Dispose();
                client = new SidecarClient(info.Port, info.Token, DccCallTimeout);
            }
            return new SidecarConnection(client, hello, null, new StringBuilder());
        }
        catch (Exception ex) when (ex is SidecarException or OperationCanceledException)
        {
            client.Dispose();
            return null;
        }
    }

    public static async Task<SidecarConnection> LaunchAsync(SidecarOptions options, CancellationToken ct = default)
    {
        var start = new ProcessStartInfo(options.Python)
        {
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
            CreateNoWindow = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
        };
        foreach (var arg in LaunchArguments(options))
            start.ArgumentList.Add(arg);
        start.Environment["PYTHONUNBUFFERED"] = "1";
        start.Environment["PYTHONIOENCODING"] = "utf-8";
        foreach (var (name, value) in options.ExtraEnvironment ?? new Dictionary<string, string>())
            start.Environment[name] = value;
        if (!string.IsNullOrEmpty(options.EnginePath))
        {
            var existing = Environment.GetEnvironmentVariable("PYTHONPATH");
            start.Environment["PYTHONPATH"] = string.IsNullOrEmpty(existing)
                ? options.EnginePath
                : options.EnginePath + Path.PathSeparator + existing;
        }

        Process process;
        try
        {
            process = Process.Start(start) ?? throw new SidecarException("could not start the sidecar");
        }
        catch (System.ComponentModel.Win32Exception ex)
        {
            throw new SidecarException($"could not run {options.Python}: {ex.Message}. Set the Python path in Settings.");
        }

        var stderr = new StringBuilder();
        process.ErrorDataReceived += (_, e) =>
        {
            if (e.Data is null)
                return;
            lock (stderr)
            {
                stderr.AppendLine(e.Data);
                if (stderr.Length > 16_000)
                    stderr.Remove(0, stderr.Length - 16_000);
            }
        };
        process.BeginErrorReadLine();

        try
        {
            var ready = await ReadReadyLineAsync(process, options.StartTimeout, ct).ConfigureAwait(false);
            var discovery = ready["discovery"]?.GetValue<string>() ?? DiscoveryInfo.PathIn(options.RuntimeDir);
            var info = DiscoveryInfo.Read(discovery) ?? throw new SidecarException($"no discovery file at {discovery}");
            // Compare with the ready line, not process.Id: a Windows venv python.exe is a
            // launcher that runs the real interpreter as a child.
            if (ready["pid"]?.GetValue<int>() is int readyPid && info.Pid != readyPid)
                throw new SidecarException("the discovery file names another sidecar");
            var client = new SidecarClient(info.Port, info.Token, TimeSpan.FromSeconds(60));
            var hello = await client.CallAsync<Hello>("engine.hello", null, ct).ConfigureAwait(false)
                ?? throw new SidecarException("engine.hello returned nothing");
            if (hello.ProtocolVersion != ProtocolVersion)
                throw new SidecarException($"sidecar speaks protocol {hello.ProtocolVersion}, the hub speaks {ProtocolVersion}");
            return new SidecarConnection(client, hello, process, stderr);
        }
        catch (Exception ex)
        {
            Stop(process);
            string tail;
            lock (stderr)
                tail = stderr.ToString().Trim();
            if (ex is SidecarException && tail.Length == 0)
                throw;
            throw new SidecarException($"the sidecar did not start: {ex.Message}{(tail.Length > 0 ? "\n" + tail : "")}");
        }
    }

    public static IReadOnlyList<string> LaunchArguments(SidecarOptions options)
    {
        var args = new List<string>
        {
            "-m", "tik_manager5.sidecar", "--parent-stdin", "--idle-timeout",
            options.IdleTimeoutSeconds.ToString(System.Globalization.CultureInfo.InvariantCulture),
        };
        if (!string.IsNullOrEmpty(options.RuntimeDir))
        {
            args.Add("--runtime-dir");
            args.Add(options.RuntimeDir);
        }
        return args;
    }

    private static async Task<JsonObject> ReadReadyLineAsync(Process process, TimeSpan timeout, CancellationToken ct)
    {
        using var cts = CancellationTokenSource.CreateLinkedTokenSource(ct);
        cts.CancelAfter(timeout);
        while (true)
        {
            string? line;
            try
            {
                line = await process.StandardOutput.ReadLineAsync(cts.Token).ConfigureAwait(false);
            }
            catch (OperationCanceledException) when (!ct.IsCancellationRequested)
            {
                throw new SidecarException($"no ready line within {timeout.TotalSeconds:0} s");
            }
            if (line is null)
                throw new SidecarException("the sidecar exited before it was ready");
            try
            {
                if (JsonNode.Parse(line) is JsonObject o && o["event"]?.GetValue<string>() == "ready")
                    return o;
            }
            catch (JsonException)
            {
                // Not the ready line (a stray print); keep reading.
            }
        }
    }

    public static bool IsAlive(int pid)
    {
        if (pid <= 0)
            return false;
        try
        {
            using var p = Process.GetProcessById(pid);
            return !p.HasExited;
        }
        catch (Exception ex) when (ex is ArgumentException or InvalidOperationException)
        {
            return false;
        }
    }

    private static void Stop(Process process)
    {
        try
        {
            if (!process.HasExited)
            {
                process.StandardInput.Close(); // --parent-stdin: EOF means exit
                if (!process.WaitForExit(3000))
                    process.Kill(entireProcessTree: true);
            }
        }
        catch (Exception ex) when (ex is InvalidOperationException or IOException or System.ComponentModel.Win32Exception)
        {
        }
        process.Dispose();
    }

    public ValueTask DisposeAsync()
    {
        Client.Dispose();
        if (_process is not null)
            Stop(_process);
        return ValueTask.CompletedTask;
    }
}
