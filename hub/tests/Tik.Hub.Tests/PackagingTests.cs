using System.Text.RegularExpressions;
using Tik.Hub.Rpc;

namespace Tik.Hub.Tests;

/// <summary>What the installers rely on: the bundled-Python lookup, --smoke and the version stamp.</summary>
public sealed class PackagingTests
{
    [Fact]
    public void Smoke_and_version_flags_parse()
    {
        var args = HubArguments.Parse(["--smoke", "/jobs/demo", "--python", "/py"]);
        Assert.True(args.Smoke);
        Assert.False(args.Version);
        Assert.Equal("/jobs/demo", args.Project);
        Assert.True(HubArguments.Parse(["--version"]).Version);
        Assert.False(HubArguments.Parse([]).Smoke);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void Finds_the_python_an_installer_put_beside_the_hub(bool windows)
    {
        using var tmp = new TempDir();
        var home = tmp.Sub("TikManager5");
        var hub = Path.Combine(home, "hub");
        Directory.CreateDirectory(hub);
        Assert.Null(SidecarOptions.BundledPython(hub, windows));

        Directory.CreateDirectory(Path.Combine(home, "src", "tik_manager5"));
        var python = windows
            ? Path.Combine(home, "python", "python.exe")
            : Path.Combine(home, "python", "bin", "python3");
        Directory.CreateDirectory(Path.GetDirectoryName(python)!);
        File.WriteAllText(python, "");
        Assert.Equal(Path.GetFullPath(python), SidecarOptions.BundledPython(hub, windows));
        Assert.Equal(Path.GetFullPath(python), SidecarOptions.BundledPython(hub + Path.DirectorySeparatorChar, windows));
    }

    [Fact]
    public void Finds_the_python_inside_a_macos_app_bundle()
    {
        using var tmp = new TempDir();
        var contents = tmp.Sub("Tik Manager.app/Contents");
        var macos = Path.Combine(contents, "MacOS");
        var home = Path.Combine(contents, "Resources", "tik");
        Directory.CreateDirectory(macos);
        Directory.CreateDirectory(Path.Combine(home, "src", "tik_manager5"));
        Directory.CreateDirectory(Path.Combine(home, "python", "bin"));
        File.WriteAllText(Path.Combine(home, "python", "bin", "python3"), "");
        Assert.Equal(
            Path.GetFullPath(Path.Combine(home, "python", "bin", "python3")),
            SidecarOptions.BundledPython(macos, windows: false));
    }

    [Fact]
    public void Hub_version_comes_from_the_engine_version_stamp()
    {
        var init = File.ReadAllText(Path.Combine(RepoRoot(), "src", "tik_manager5", "__init__.py"));
        var pythonVersion = Regex.Match(init, "__version__\\s*=\\s*\"([^\"]+)\"").Groups[1].Value;
        // 5.0.0.dev0 -> 5.0.0-dev0
        var expected = Regex.Replace(pythonVersion, "^(\\d+\\.\\d+\\.\\d+)[.-]?(.+)$", "$1-$2");
        Assert.Equal(expected, Smoke.HubVersion);
    }

    [Fact]
    public async Task Smoke_without_a_project_fails_with_usage()
    {
        var output = new StringWriter();
        var error = new StringWriter();
        Assert.Equal(2, await Smoke.RunAsync(new SidecarOptions(), null, output, error));
        Assert.Contains("needs a project root", error.ToString());
    }

    [SkippableFact]
    public async Task Smoke_opens_a_real_project()
    {
        Engine.SkipIfMissing();
        using var tmp = new TempDir();
        var root = tmp.Sub("demo");
        Engine.Tik("init", root, "--name", "Demo", "--user", "arda");
        var output = new StringWriter();
        var error = new StringWriter();
        var code = await Smoke.RunAsync(Engine.Options(tmp.Sub("run")), root, output, error);
        Assert.True(code == 0, error.ToString());
        Assert.StartsWith("smoke ok: hub ", output.ToString());
        Assert.Contains("started sidecar", output.ToString());

        var missing = await Smoke.RunAsync(Engine.Options(tmp.Sub("run2")), tmp.Sub("nope"), new StringWriter(), error);
        Assert.Equal(1, missing);
    }

    private static string RepoRoot()
    {
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        while (dir is not null && !File.Exists(Path.Combine(dir.FullName, "pyproject.toml")))
            dir = dir.Parent;
        return dir?.FullName ?? throw new InvalidOperationException("repo root not found");
    }
}
