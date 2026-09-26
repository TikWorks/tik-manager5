using System.Globalization;
using Tik.Hub.Rpc;

namespace Tik.Hub.ViewModels;

/// <summary>Text the views show. Timestamps are display only (never used for ordering).</summary>
public static class Display
{
    public static string DccName(string? dcc) => (dcc ?? "").ToLowerInvariant() switch
    {
        "maya" => "Maya",
        "houdini" => "Houdini",
        "nuke" => "Nuke",
        "blender" => "Blender",
        "" => "",
        var other => char.ToUpperInvariant(other[0]) + other[1..],
    };

    public static string VersionNumber(int number) => $"v{number:000}";

    /// <summary>
    /// A writer's ISO-8601 UTC timestamp in the viewer's time zone: "10:02" today,
    /// "24 Sep 10:02" this year, "24 Sep 2025" before. Empty when unparsable.
    /// </summary>
    public static string When(string? iso, DateTimeOffset now, TimeZoneInfo zone)
    {
        if (!DateTimeOffset.TryParse(iso, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var at))
            return "";
        var local = TimeZoneInfo.ConvertTime(at, zone);
        var today = TimeZoneInfo.ConvertTime(now, zone);
        if (local.Date == today.Date)
            return local.ToString("HH:mm", CultureInfo.InvariantCulture);
        if (local.Year == today.Year)
            return local.ToString("d MMM HH:mm", CultureInfo.InvariantCulture);
        return local.ToString("d MMM yyyy", CultureInfo.InvariantCulture);
    }

    public static string When(string? iso) => When(iso, DateTimeOffset.Now, TimeZoneInfo.Local);

    public static string Size(long? bytes)
    {
        if (bytes is null)
            return "";
        string[] units = ["B", "KB", "MB", "GB", "TB"];
        double value = bytes.Value;
        var unit = 0;
        while (value >= 1024 && unit < units.Length - 1)
        {
            value /= 1024;
            unit++;
        }
        return unit == 0 ? $"{bytes} B" : value.ToString(value < 10 ? "0.0" : "0", CultureInfo.InvariantCulture) + " " + units[unit];
    }
}

/// <summary>How presence notes read ("Anil has had this open in Maya since 10:02").</summary>
public static class PresenceText
{
    public const string Live = "live";
    public const string Assumed = "assumed";
    public const string Stale = "stale";

    private static string Who(OpenBy o) =>
        string.IsNullOrEmpty(o.Host) ? o.Name : $"{o.Name} ({o.Host})";

    private static string What(OpenBy o) =>
        o.VersionNumber is int n ? Display.VersionNumber(n) : "this";

    private static string In(OpenBy o) =>
        string.IsNullOrEmpty(o.Dcc) ? "" : $" in {Display.DccName(o.Dcc)}";

    public static string Label(OpenBy o, DateTimeOffset now, TimeZoneInfo zone)
    {
        var since = Display.When(o.Since, now, zone);
        var sinceText = since.Length > 0 ? $" since {since}" : "";
        return o.State switch
        {
            Live => $"{Who(o)} has had {What(o)} open{In(o)}{sinceText}",
            Assumed => $"{Who(o)} seems to have {What(o)} open{In(o)}{sinceText} (not confirmed yet)",
            _ => $"{Who(o)} probably closed this{LastSeen(o, now, zone)}",
        };
    }

    private static string LastSeen(OpenBy o, DateTimeOffset now, TimeZoneInfo zone)
    {
        var at = Display.When(o.HeartbeatAt, now, zone);
        return at.Length > 0 ? $"; last seen {at}" : "";
    }

    public static string Short(OpenBy o) =>
        string.IsNullOrEmpty(o.Dcc) ? o.Name : $"{o.Name} · {Display.DccName(o.Dcc)}";

    /// <summary>Live first, then assumed, then stale; then by name.</summary>
    public static IEnumerable<OpenBy> Order(IEnumerable<OpenBy> notes) =>
        notes.OrderBy(o => o.State switch { Live => 0, Assumed => 1, _ => 2 })
            .ThenBy(o => o.Name, StringComparer.CurrentCultureIgnoreCase)
            .ThenBy(o => o.Actor, StringComparer.Ordinal);
}
