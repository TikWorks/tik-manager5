using Tik.Hub.Services;

namespace Tik.Hub.Tests;

public sealed class DccResolverTests
{
    private static Func<string, string?> Env(params (string Key, string Value)[] vars) =>
        key => vars.FirstOrDefault(v => v.Key == key).Value;

    [Fact]
    public void Settings_win_over_everything()
    {
        var fs = new FakeFileSystem(@"D:\Maya\maya.exe", @"C:\Program Files\Autodesk\Maya2025\bin\maya.exe");
        var configured = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase) { ["maya"] = @"D:\Maya\maya.exe" };
        var found = new DccResolver(configured, fs, HostOs.Windows, Env()).Resolve("maya");
        Assert.Equal(new DccExecutable("maya", @"D:\Maya\maya.exe", "settings"), found);
    }

    [Fact]
    public void A_configured_path_that_does_not_exist_falls_through()
    {
        var fs = new FakeFileSystem("/usr/autodesk/maya2024/bin/maya");
        var configured = new Dictionary<string, string> { ["maya"] = "/gone/maya" };
        var found = new DccResolver(configured, fs, HostOs.Linux, Env()).Resolve("maya");
        Assert.Equal("/usr/autodesk/maya2024/bin/maya", found!.Path);
        Assert.Equal("install folder", found.Source);
    }

    [Fact]
    public void Environment_variable_comes_second()
    {
        var fs = new FakeFileSystem("/tools/blender/blender", "/usr/bin/blender");
        var found = new DccResolver(null, fs, HostOs.Linux, Env(("TIK_BLENDER_EXE", "/tools/blender/blender"))).Resolve("blender");
        Assert.Equal(("/tools/blender/blender", "environment"), (found!.Path, found.Source));
    }

    [Fact]
    public void Windows_maya_picks_the_newest_install()
    {
        var fs = new FakeFileSystem(
            @"C:\Program Files\Autodesk\Maya2023\bin\maya.exe",
            @"C:\Program Files\Autodesk\Maya2025\bin\maya.exe",
            @"C:\Program Files\Autodesk\Maya2024\bin\maya.exe");
        var found = new DccResolver(null, fs, HostOs.Windows, Env(("ProgramFiles", @"C:\Program Files"))).Resolve("maya");
        Assert.Equal(@"C:\Program Files\Autodesk\Maya2025\bin\maya.exe", found!.Path);
    }

    [Fact]
    public void The_scene_dcc_version_is_preferred_when_installed()
    {
        var fs = new FakeFileSystem(
            @"C:\Program Files\Autodesk\Maya2024\bin\maya.exe",
            @"C:\Program Files\Autodesk\Maya2025\bin\maya.exe");
        var resolver = new DccResolver(null, fs, HostOs.Windows, Env());
        Assert.Equal(@"C:\Program Files\Autodesk\Maya2024\bin\maya.exe", resolver.Resolve("maya", "2024")!.Path);
        // Maya 2025 may not read a Maya 2019 scene the way 2019 did, and an older Maya hangs on
        // a newer scene: a version that is not installed resolves to nothing.
        Assert.Null(resolver.Resolve("maya", "2019"));
        Assert.Null(resolver.Resolve("maya", "2027"));
    }

    [Fact]
    public void Maya_is_found_on_any_fixed_drive_with_or_without_the_Autodesk_folder()
    {
        // Arda's PC: Maya 2026 under C:\Program Files\Autodesk, Maya 2027 in D:\Program Files\Maya2027.
        var fs = new FakeFileSystem(
            @"C:\Program Files\Autodesk\Maya2026\bin\maya.exe",
            @"D:\Program Files\Maya2027\bin\maya.exe");
        var resolver = new DccResolver(null, fs, HostOs.Windows, Env(("ProgramFiles", @"C:\Program Files")), ["C:", "D:"]);
        Assert.Equal(@"D:\Program Files\Maya2027\bin\maya.exe", resolver.Resolve("maya", "2027")!.Path);
        Assert.Equal(@"C:\Program Files\Autodesk\Maya2026\bin\maya.exe", resolver.Resolve("maya", "2026")!.Path);
        Assert.Equal(@"D:\Program Files\Maya2027\bin\maya.exe", resolver.Resolve("maya")!.Path);
        Assert.Equal(2, resolver.Installed("maya").Count);
    }

    [Fact]
    public void A_missing_minor_version_falls_back_within_the_same_major()
    {
        var fs = new FakeFileSystem(
            @"C:\Program Files\Blender Foundation\Blender 4.3\blender.exe",
            @"C:\Program Files\Blender Foundation\Blender 3.6\blender.exe");
        var resolver = new DccResolver(null, fs, HostOs.Windows, Env());
        Assert.Equal(@"C:\Program Files\Blender Foundation\Blender 4.3\blender.exe", resolver.Resolve("blender", "4.2.1")!.Path);
        Assert.Null(resolver.Resolve("blender", "5.0"));
    }

    [Fact]
    public void Houdini_versions_compare_numerically_and_fx_wins()
    {
        var fs = new FakeFileSystem(
            @"C:\Program Files\Side Effects Software\Houdini 20.5.278\bin\houdinifx.exe",
            @"C:\Program Files\Side Effects Software\Houdini 20.5.278\bin\houdini.exe",
            @"C:\Program Files\Side Effects Software\Houdini 20.0.625\bin\houdinifx.exe",
            @"C:\Program Files\Side Effects Software\Houdini 19.5.1000\bin\houdinifx.exe");
        var found = new DccResolver(null, fs, HostOs.Windows, Env()).Resolve("houdini");
        Assert.Equal(@"C:\Program Files\Side Effects Software\Houdini 20.5.278\bin\houdinifx.exe", found!.Path);
    }

    [Fact]
    public void Linux_nuke_skips_libraries()
    {
        var fs = new FakeFileSystem(
            "/usr/local/Nuke15.1v3/Nuke15.1",
            "/usr/local/Nuke15.1v3/Nuke15.1.so",
            "/usr/local/Nuke14.0v5/Nuke14.0");
        var found = new DccResolver(null, fs, HostOs.Linux, Env()).Resolve("nuke");
        Assert.Equal("/usr/local/Nuke15.1v3/Nuke15.1", found!.Path);
    }

    [Fact]
    public void MacOS_patterns_expand_wildcards_in_several_segments()
    {
        var fs = new FakeFileSystem(
            "/Applications/Nuke15.1v3/Nuke15.1v3.app/Contents/MacOS/Nuke15.1",
            "/Applications/Autodesk/maya2025/Maya.app/Contents/bin/maya",
            "/Applications/Blender.app/Contents/MacOS/Blender");
        var resolver = new DccResolver(null, fs, HostOs.MacOS, Env());
        Assert.Equal("/Applications/Nuke15.1v3/Nuke15.1v3.app/Contents/MacOS/Nuke15.1", resolver.Resolve("nuke")!.Path);
        Assert.Equal("/Applications/Autodesk/maya2025/Maya.app/Contents/bin/maya", resolver.Resolve("maya")!.Path);
        Assert.Equal("/Applications/Blender.app/Contents/MacOS/Blender", resolver.Resolve("blender")!.Path);
    }

    [Fact]
    public void Falls_back_to_path()
    {
        var fs = new FakeFileSystem("/home/me/bin/houdinifx");
        var found = new DccResolver(null, fs, HostOs.Linux, Env(("PATH", "/usr/bin:/home/me/bin"))).Resolve("houdini");
        Assert.Equal(("/home/me/bin/houdinifx", "PATH"), (found!.Path, found.Source));

        var win = new FakeFileSystem(@"C:\tools\blender.exe");
        var onPath = new DccResolver(null, win, HostOs.Windows, Env(("PATH", @"C:\Windows;C:\tools"))).Resolve("blender");
        Assert.Equal(@"C:\tools\blender.exe", onPath!.Path);
    }

    [Fact]
    public void Nothing_found_is_null()
    {
        Assert.Null(new DccResolver(null, new FakeFileSystem(), HostOs.Linux, Env()).Resolve("maya"));
        Assert.Null(new DccResolver(null, new FakeFileSystem(), HostOs.Windows, Env()).Resolve("katana"));
    }

    [Theory]
    [InlineData("shot_v001.ma", "maya")]
    [InlineData("shot_v001.MB", "maya")]
    [InlineData("fx_v002.hipnc", "houdini")]
    [InlineData("comp_v003.nk", "nuke")]
    [InlineData("model_v004.blend", "blender")]
    [InlineData("notes.txt", null)]
    public void Dcc_from_scene_extension(string file, string? dcc) => Assert.Equal(dcc, DccResolver.DccForFile(file));

    [Theory]
    [InlineData("maya", null, "maya")]
    [InlineData("Maya", null, "maya")]
    [InlineData("houdini_fx", null, "houdini")]
    [InlineData("", "/a/b.nk", "nuke")]
    [InlineData("standalone", "/a/b.blend", "blender")]
    [InlineData("katana", null, "katana")]
    [InlineData("", null, null)]
    public void Work_dcc_names_are_normalised(string dcc, string? scene, string? expected) =>
        Assert.Equal(expected, DccResolver.NormaliseDcc(dcc, scene));

    [Fact]
    public void Open_arguments_per_dcc()
    {
        Assert.Equal(["-file", "/s.ma"], DccResolver.OpenArguments("maya", "/s.ma"));
        Assert.Equal(["/s.hip"], DccResolver.OpenArguments("houdini", "/s.hip"));
        Assert.Equal(["/s.nk"], DccResolver.OpenArguments("nuke", "/s.nk"));
        Assert.Equal(["/s.blend"], DccResolver.OpenArguments("blender", "/s.blend"));
    }

    [Fact]
    public void Launch_sets_project_root_and_working_folder()
    {
        using var tmp = new TempDir();
        var scene = tmp.Sub("a.ma");
        var info = Launcher.OpenInDcc(new DccExecutable("maya", "/opt/maya", "settings"), scene, "/jobs/demo");
        Assert.Equal("/opt/maya", info.FileName);
        Assert.Equal("/jobs/demo", info.Environment["TIK_PROJECT_ROOT"]);
        Assert.Equal(tmp.Path, info.WorkingDirectory);
        Assert.False(info.UseShellExecute);
    }

    [Fact]
    public void Reveal_per_platform()
    {
        using var tmp = new TempDir();
        var file = tmp.Sub("a.ma");
        File.WriteAllText(file, "");
        var win = Launcher.Reveal(file, HostOs.Windows);
        Assert.Equal("explorer.exe", win.FileName);
        Assert.Equal([$"/select,{file}"], win.ArgumentList);
        var mac = Launcher.Reveal(file, HostOs.MacOS);
        Assert.Equal(["-R", file], mac.ArgumentList);
        var linux = Launcher.Reveal(file, HostOs.Linux);
        Assert.Equal(("xdg-open", tmp.Path), (linux.FileName, linux.ArgumentList.Single()));
        var missing = Launcher.Reveal(Path.Combine(tmp.Path, "gone", "deeper", "x.ma"), HostOs.Linux);
        Assert.Equal(tmp.Path, missing.ArgumentList.Single());
    }
}
