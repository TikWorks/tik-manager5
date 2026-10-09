using System.Collections.Concurrent;
using System.Globalization;
using Avalonia.Data.Converters;
using Avalonia.Media.Imaging;

namespace Tik.Hub.Views;

/// <summary>Loads a thumbnail file into a bitmap (decoded small, cached by path and write time).</summary>
public sealed class PathToBitmapConverter : IValueConverter
{
    public const int DecodeWidth = 440;

    private static readonly ConcurrentDictionary<string, (DateTime Stamp, Bitmap? Image)> Cache = new();

    public object? Convert(object? value, Type targetType, object? parameter, CultureInfo culture)
    {
        if (value is not string path || path.Length == 0)
            return null;
        try
        {
            var stamp = File.GetLastWriteTimeUtc(path);
            if (Cache.TryGetValue(path, out var hit) && hit.Stamp == stamp)
                return hit.Image;
            Bitmap? image;
            using (var stream = File.OpenRead(path))
                image = Bitmap.DecodeToWidth(stream, DecodeWidth);
            Cache[path] = (stamp, image);
            return image;
        }
        catch (Exception)
        {
            // An unreadable or undecodable thumbnail just shows the placeholder.
            return null;
        }
    }

    public object ConvertBack(object? value, Type targetType, object? parameter, CultureInfo culture) =>
        throw new NotSupportedException();
}

public static class Converters
{
    /// <summary>"Maya" to "Ma"; empty to "?".</summary>
    public static readonly IValueConverter Initials =
        new FuncValueConverter<string?, string>(s => string.IsNullOrEmpty(s) ? "?" : s[..Math.Min(2, s.Length)]);

    public static readonly IValueConverter IsZero = new FuncValueConverter<int, bool>(i => i == 0);

    public static readonly IValueConverter IsOne = new FuncValueConverter<int, bool>(i => i == 1);

    /// <summary>True to SemiBold (the note shown now, in a notes history).</summary>
    public static readonly IValueConverter Bold =
        new FuncValueConverter<bool, Avalonia.Media.FontWeight>(b => b ? Avalonia.Media.FontWeight.SemiBold : Avalonia.Media.FontWeight.Normal);
}
