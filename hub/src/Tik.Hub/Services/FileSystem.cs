namespace Tik.Hub.Services;

/// <summary>The few file system questions the DCC resolver asks, so tests can fake a machine.</summary>
public interface IFileSystem
{
    bool FileExists(string path);
    bool DirectoryExists(string path);

    /// <summary>Immediate subdirectories of <paramref name="path"/> whose name matches a <c>*</c> pattern.</summary>
    IEnumerable<string> Directories(string path, string pattern);

    /// <summary>Files directly in <paramref name="path"/> whose name matches a <c>*</c> pattern.</summary>
    IEnumerable<string> Files(string path, string pattern);
}

public sealed class RealFileSystem : IFileSystem
{
    public static readonly RealFileSystem Instance = new();

    public bool FileExists(string path) => File.Exists(path);

    public bool DirectoryExists(string path) => Directory.Exists(path);

    public IEnumerable<string> Directories(string path, string pattern) => Safe(() => Directory.EnumerateDirectories(path, pattern));

    public IEnumerable<string> Files(string path, string pattern) => Safe(() => Directory.EnumerateFiles(path, pattern));

    private static IEnumerable<string> Safe(Func<IEnumerable<string>> list)
    {
        try
        {
            return list().ToList();
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException)
        {
            return [];
        }
    }
}
