using System.Text.Json;
using System.Text.Json.Serialization;

namespace Tik.Hub.Services;

/// <summary>
/// Per-user hub settings, a small JSON file:
/// <c>%APPDATA%\Tik\hub.json</c> on Windows, <c>~/Library/Application Support/Tik/hub.json</c> on macOS,
/// <c>$XDG_CONFIG_HOME/tik/hub.json</c> (default <c>~/.config/tik/hub.json</c>) elsewhere.
/// </summary>
/// <example>
/// <code>
/// {
///   "python": "C:/tik/.venv/Scripts/python.exe",
///   "engine_path": null,
///   "dcc_executables": { "maya": "C:/Program Files/Autodesk/Maya2025/bin/maya.exe" },
///   "plugin_dirs": ["//studio/pipeline/tik_plugins"],
///   "recent_projects": ["D:/jobs/demo"],
///   "theme": "system"
/// }
/// </code>
/// </example>
public sealed class HubSettings
{
    public const int MaxRecent = 10;

    private static readonly JsonSerializerOptions Json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        PropertyNameCaseInsensitive = true,
        WriteIndented = true,
        DefaultIgnoreCondition = JsonIgnoreCondition.Never,
    };

    /// <summary>Python with the engine installed. Null: <c>TIK_PYTHON</c>, else python3 / python.</summary>
    public string? Python { get; set; }

    /// <summary>Optional engine source folder prepended to PYTHONPATH (a checkout's <c>src</c>).</summary>
    public string? EnginePath { get; set; }

    /// <summary>DCC name (maya, houdini, nuke, blender) to executable. Wins over every search.</summary>
    public Dictionary<string, string> DccExecutables { get; set; } = new(StringComparer.OrdinalIgnoreCase);

    /// <summary>
    /// Folders of plugin <c>.py</c> files the inbox's Validate loads, besides the plugins
    /// installed for the hub's Python (the studio's validators run over a freelancer's submission).
    /// </summary>
    public List<string> PluginDirs { get; set; } = [];

    public List<string> RecentProjects { get; set; } = [];

    /// <summary>system, dark or light.</summary>
    public string Theme { get; set; } = "system";

    [JsonIgnore]
    public string? FilePath { get; private set; }

    public static string DefaultPath()
    {
        string dir;
        if (OperatingSystem.IsWindows())
            dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "Tik");
        else if (OperatingSystem.IsMacOS())
            dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "Library", "Application Support", "Tik");
        else
        {
            var xdg = Environment.GetEnvironmentVariable("XDG_CONFIG_HOME");
            dir = !string.IsNullOrEmpty(xdg) && Path.IsPathRooted(xdg)
                ? Path.Combine(xdg, "tik")
                : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), ".config", "tik");
        }
        return Path.Combine(dir, "hub.json");
    }

    /// <summary>Load settings; a missing or unreadable file gives defaults (never throws).</summary>
    public static HubSettings Load(string? path = null)
    {
        path ??= DefaultPath();
        HubSettings settings;
        try
        {
            settings = File.Exists(path)
                ? JsonSerializer.Deserialize<HubSettings>(File.ReadAllText(path), Json) ?? new HubSettings()
                : new HubSettings();
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException)
        {
            settings = new HubSettings();
        }
        settings.DccExecutables = new Dictionary<string, string>(settings.DccExecutables ?? [], StringComparer.OrdinalIgnoreCase);
        settings.RecentProjects ??= [];
        settings.PluginDirs ??= [];
        settings.FilePath = path;
        return settings;
    }

    public void Save()
    {
        var path = FilePath ?? DefaultPath();
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        var tmp = path + ".tmp";
        File.WriteAllText(tmp, JsonSerializer.Serialize(this, Json));
        File.Move(tmp, path, overwrite: true);
        FilePath = path;
    }

    /// <summary>Move <paramref name="projectRoot"/> to the front of the recent list.</summary>
    public void AddRecent(string projectRoot)
    {
        var full = Path.TrimEndingDirectorySeparator(Path.GetFullPath(projectRoot));
        var comparison = OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;
        RecentProjects.RemoveAll(p => string.Equals(Path.TrimEndingDirectorySeparator(p), full, comparison));
        RecentProjects.Insert(0, full);
        if (RecentProjects.Count > MaxRecent)
            RecentProjects.RemoveRange(MaxRecent, RecentProjects.Count - MaxRecent);
    }
}
