using System.Diagnostics;
using System.Text.RegularExpressions;

namespace Tik.Hub.Services;

public enum HostOs
{
    Windows,
    MacOS,
    Linux,
}

/// <summary>A DCC executable found on this machine and where the answer came from.</summary>
public sealed record DccExecutable(string Dcc, string Path, string Source);

/// <summary>
/// Finds the executable for a DCC: the settings file first, then <c>TIK_&lt;DCC&gt;_EXE</c>, then
/// the usual install folders on every fixed drive (the version matching the scene's
/// <c>dcc_version</c> when present, else the newest), then PATH. A scene saved by a version
/// that is not installed resolves to nothing rather than to another major version, which may
/// not read it (Maya 2026 hangs on a Maya 2027 scene).
/// </summary>
public sealed partial class DccResolver
{
    public static readonly IReadOnlyList<string> KnownDccs = ["maya", "houdini", "nuke", "blender"];

    private readonly IFileSystem _fs;
    private readonly HostOs _os;
    private readonly Func<string, string?> _env;
    private readonly IReadOnlyDictionary<string, string> _configured;
    private readonly IReadOnlyList<string> _drives;

    public DccResolver(
        IReadOnlyDictionary<string, string>? configured = null,
        IFileSystem? fs = null,
        HostOs? os = null,
        Func<string, string?>? env = null,
        IEnumerable<string>? drives = null)
    {
        _configured = configured ?? new Dictionary<string, string>();
        _fs = fs ?? RealFileSystem.Instance;
        _os = os ?? CurrentOs();
        _env = env ?? Environment.GetEnvironmentVariable;
        _drives = (drives ?? (fs is null && _os == HostOs.Windows ? FixedDrives() : [])).ToList();
    }

    /// <summary>"C:", "D:", ...: the fixed drives that are ready.</summary>
    private static IEnumerable<string> FixedDrives()
    {
        try
        {
            return DriveInfo.GetDrives()
                .Where(d => d.DriveType == DriveType.Fixed && d.IsReady)
                .Select(d => d.Name.TrimEnd('\\', '/'))
                .ToList();
        }
        catch (IOException)
        {
            return [];
        }
        catch (UnauthorizedAccessException)
        {
            return [];
        }
    }

    public static HostOs CurrentOs() =>
        OperatingSystem.IsWindows() ? HostOs.Windows : OperatingSystem.IsMacOS() ? HostOs.MacOS : HostOs.Linux;

    private char Sep => _os == HostOs.Windows ? '\\' : '/';

    /// <summary>The DCC a scene file belongs to, from its extension; null when unknown.</summary>
    public static string? DccForFile(string path) =>
        System.IO.Path.GetExtension(path).ToLowerInvariant() switch
        {
            ".ma" or ".mb" => "maya",
            ".hip" or ".hipnc" or ".hiplc" => "houdini",
            ".nk" or ".nknc" => "nuke",
            ".blend" => "blender",
            _ => null,
        };

    /// <summary>
    /// Normalise a work's <c>dcc</c> (TM4 wrote names like "Maya" or "houdini_fx"); falls back to
    /// the scene's extension.
    /// </summary>
    public static string? NormaliseDcc(string? dcc, string? scenePath = null)
    {
        var name = (dcc ?? "").Trim().ToLowerInvariant();
        foreach (var known in KnownDccs)
        {
            if (name.StartsWith(known, StringComparison.Ordinal))
                return known;
        }
        var fromFile = scenePath is null ? null : DccForFile(scenePath);
        return fromFile ?? (name.Length > 0 ? name : null);
    }

    public DccExecutable? Resolve(string dcc, string? preferredVersion = null)
    {
        dcc = dcc.ToLowerInvariant();
        if (_configured.TryGetValue(dcc, out var configured) && !string.IsNullOrWhiteSpace(configured) && _fs.FileExists(configured))
            return new DccExecutable(dcc, configured, "settings");

        var fromEnv = _env($"TIK_{dcc.ToUpperInvariant()}_EXE");
        if (!string.IsNullOrWhiteSpace(fromEnv) && _fs.FileExists(fromEnv))
            return new DccExecutable(dcc, fromEnv, "environment");

        var installed = InstallCandidates(dcc).ToList();
        if (installed.Count > 0)
        {
            var picked = PickVersion(installed, preferredVersion);
            return picked is null ? null : new DccExecutable(dcc, picked, "install folder");
        }

        foreach (var name in PathNames(dcc))
        {
            var onPath = FindOnPath(name);
            if (onPath is not null)
                return new DccExecutable(dcc, onPath, "PATH");
        }
        return null;
    }

    /// <summary>The arguments that open <paramref name="scene"/> in the DCC.</summary>
    public static IReadOnlyList<string> OpenArguments(string dcc, string scene) =>
        dcc == "maya" ? ["-file", scene] : [scene];

    /// <summary>The installed executables of a DCC that the install folders hold (not PATH).</summary>
    public IReadOnlyList<string> Installed(string dcc) => InstallCandidates(dcc.ToLowerInvariant()).ToList();

    /// <summary>
    /// Install-folder patterns per DCC for this OS. A <c>*</c> may appear in any segment. On
    /// Windows: <c>%ProgramFiles%</c>, then <c>Program Files</c> on every fixed drive, each both
    /// with and without the vendor folder (Maya installs to <c>D:\Program Files\Maya2027</c>
    /// as well as <c>C:\Program Files\Autodesk\Maya2026</c>).
    /// </summary>
    public IReadOnlyList<string> Patterns(string dcc)
    {
        if (_os == HostOs.Windows)
        {
            var pf = _env("ProgramFiles");
            if (string.IsNullOrEmpty(pf))
                pf = @"C:\Program Files";
            var roots = new[] { pf }
                .Concat(_drives.Select(d => d.TrimEnd('\\', '/') + @"\Program Files"))
                .Distinct(StringComparer.OrdinalIgnoreCase);
            return roots.SelectMany(root => dcc switch
            {
                "maya" => new[] { $@"{root}\Autodesk\Maya*\bin\maya.exe", $@"{root}\Maya*\bin\maya.exe" },
                "houdini" => new[]
                {
                    $@"{root}\Side Effects Software\Houdini*\bin\houdinifx.exe",
                    $@"{root}\Side Effects Software\Houdini*\bin\houdini.exe",
                },
                "nuke" => new[] { $@"{root}\Nuke*\Nuke*.exe" },
                "blender" => new[]
                {
                    $@"{root}\Blender Foundation\Blender*\blender.exe",
                    $@"{root}\Blender*\blender.exe",
                },
                _ => Array.Empty<string>(),
            }).ToList();
        }
        return (_os, dcc) switch
        {
            (HostOs.MacOS, "maya") => ["/Applications/Autodesk/maya*/Maya.app/Contents/bin/maya"],
            (HostOs.MacOS, "houdini") =>
            [
                "/Applications/Houdini/Houdini*/Frameworks/Houdini.framework/Versions/Current/Resources/bin/houdinifx",
                "/Applications/Houdini/Houdini*/Frameworks/Houdini.framework/Versions/Current/Resources/bin/houdini",
            ],
            (HostOs.MacOS, "nuke") => ["/Applications/Nuke*/Nuke*.app/Contents/MacOS/Nuke*"],
            (HostOs.MacOS, "blender") => ["/Applications/Blender*.app/Contents/MacOS/Blender"],
            (HostOs.Linux, "maya") => ["/usr/autodesk/maya*/bin/maya"],
            (HostOs.Linux, "houdini") => ["/opt/hfs*/bin/houdinifx", "/opt/hfs*/bin/houdini"],
            (HostOs.Linux, "nuke") => ["/usr/local/Nuke*/Nuke*", "/opt/Nuke*/Nuke*"],
            (HostOs.Linux, "blender") => ["/opt/blender*/blender", "/usr/bin/blender", "/snap/bin/blender"],
            _ => [],
        };
    }

    private static IEnumerable<string> PathNames(string dcc) => dcc switch
    {
        "houdini" => ["houdinifx", "houdini"],
        "nuke" => ["Nuke", "nuke"],
        _ => [dcc],
    };

    private IEnumerable<string> InstallCandidates(string dcc)
    {
        // One executable per install folder: the first pattern that matches it wins
        // (houdinifx over houdini in the same bin folder).
        var folders = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var pattern in Patterns(dcc))
        {
            foreach (var path in Glob(pattern))
            {
                if (IsLibrary(path))
                    continue;
                if (folders.Add(path[..Math.Max(0, path.LastIndexOfAny(['/', '\\']))]))
                    yield return path;
            }
        }
    }

    private static bool IsLibrary(string path)
    {
        var ext = System.IO.Path.GetExtension(path).ToLowerInvariant();
        return ext is ".so" or ".dll" or ".dylib" or ".py" or ".txt";
    }

    /// <summary>Expand a pattern whose segments may hold <c>*</c>, against the file system.</summary>
    public IEnumerable<string> Glob(string pattern)
    {
        var segments = pattern.Split(['/', '\\'], StringSplitOptions.None);
        var start = segments[0] + Sep; // "/" or "C:\"
        var current = new List<string> { start };
        for (var i = 1; i < segments.Length; i++)
        {
            var segment = segments[i];
            if (segment.Length == 0)
                continue;
            var last = i == segments.Length - 1;
            var next = new List<string>();
            foreach (var dir in current)
            {
                if (segment.Contains('*'))
                {
                    if (_fs.DirectoryExists(dir))
                        next.AddRange(last ? _fs.Files(dir, segment) : _fs.Directories(dir, segment));
                }
                else
                {
                    var joined = Join(dir, segment);
                    if (last ? _fs.FileExists(joined) : _fs.DirectoryExists(joined))
                        next.Add(joined);
                }
            }
            current = next;
            if (current.Count == 0)
                break;
        }
        return current;
    }

    private string Join(string dir, string name) => dir.EndsWith(Sep) ? dir + name : dir + Sep + name;

    /// <summary>
    /// The candidate matching <paramref name="preferredVersion"/> when there is one, else the
    /// newest of the same major version (Blender 4.3 for a 4.2.1 scene), else null: another
    /// major version may not read the scene. With no preferred version, the newest by the
    /// numbers in its path (Maya2025 over Maya2024, Houdini 20.5.278 over 20.0.625).
    /// </summary>
    public static string? PickVersion(IReadOnlyList<string> candidates, string? preferredVersion)
    {
        IEnumerable<string> pool = candidates;
        var wanted = (preferredVersion ?? "").Trim();
        if (wanted.Length > 0)
        {
            var matching = candidates.Where(c => c.Contains(wanted, StringComparison.OrdinalIgnoreCase)).ToList();
            if (matching.Count == 0 && Numbers().Match(wanted) is { Success: true } major)
                matching = candidates.Where(c => VersionKey(c).FirstOrDefault().ToString() == major.Value).ToList();
            if (matching.Count == 0)
                return null;
            pool = matching;
        }
        return pool.OrderByDescending(VersionKey, VersionComparer.Instance).ThenBy(c => c, StringComparer.Ordinal).First();
    }

    private static IReadOnlyList<int> VersionKey(string path) =>
        Numbers().Matches(path).Select(m => int.TryParse(m.Value, out var n) ? n : 0).ToList();

    [GeneratedRegex(@"\d+")]
    private static partial Regex Numbers();

    private sealed class VersionComparer : IComparer<IReadOnlyList<int>>
    {
        public static readonly VersionComparer Instance = new();

        public int Compare(IReadOnlyList<int>? x, IReadOnlyList<int>? y)
        {
            x ??= [];
            y ??= [];
            for (var i = 0; i < Math.Min(x.Count, y.Count); i++)
            {
                var c = x[i].CompareTo(y[i]);
                if (c != 0)
                    return c;
            }
            return x.Count.CompareTo(y.Count);
        }
    }

    private string? FindOnPath(string name)
    {
        var path = _env("PATH") ?? "";
        var dirs = path.Split(_os == HostOs.Windows ? ';' : ':', StringSplitOptions.RemoveEmptyEntries);
        var names = _os == HostOs.Windows ? new[] { name + ".exe", name + ".bat", name + ".cmd" } : [name];
        foreach (var dir in dirs)
        {
            foreach (var n in names)
            {
                var candidate = Join(dir, n);
                if (_fs.FileExists(candidate))
                    return candidate;
            }
        }
        return null;
    }
}

/// <summary>Starts a DCC on a scene, and reveals files in the OS file browser.</summary>
public static class Launcher
{
    /// <summary>The process that opens <paramref name="scene"/> in <paramref name="exe"/>.</summary>
    public static ProcessStartInfo OpenInDcc(DccExecutable exe, string scene, string projectRoot)
    {
        var info = new ProcessStartInfo(exe.Path) { UseShellExecute = false };
        foreach (var arg in DccResolver.OpenArguments(exe.Dcc, scene))
            info.ArgumentList.Add(arg);
        info.Environment["TIK_PROJECT_ROOT"] = projectRoot;
        var dir = Path.GetDirectoryName(scene);
        if (!string.IsNullOrEmpty(dir) && Directory.Exists(dir))
            info.WorkingDirectory = dir;
        return info;
    }

    /// <summary>
    /// Show <paramref name="path"/> in Explorer / Finder (selected), or open its folder with
    /// xdg-open on Linux. A missing file reveals its nearest existing folder.
    /// </summary>
    public static ProcessStartInfo Reveal(string path, HostOs? os = null)
    {
        var host = os ?? DccResolver.CurrentOs();
        var fileExists = File.Exists(path);
        var folder = fileExists ? Path.GetDirectoryName(path)! : path;
        while (!string.IsNullOrEmpty(folder) && !Directory.Exists(folder))
            folder = Path.GetDirectoryName(folder);
        folder ??= path;
        ProcessStartInfo info;
        switch (host)
        {
            case HostOs.Windows:
                info = new ProcessStartInfo("explorer.exe");
                info.ArgumentList.Add(fileExists ? $"/select,{path}" : folder);
                break;
            case HostOs.MacOS:
                info = new ProcessStartInfo("open");
                if (fileExists)
                    info.ArgumentList.Add("-R");
                info.ArgumentList.Add(fileExists ? path : folder);
                break;
            default:
                info = new ProcessStartInfo("xdg-open");
                info.ArgumentList.Add(folder);
                break;
        }
        info.UseShellExecute = false;
        return info;
    }

    public static void Start(ProcessStartInfo info)
    {
        using var _ = Process.Start(info);
    }
}
