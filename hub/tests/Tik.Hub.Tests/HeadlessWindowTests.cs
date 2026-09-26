using Avalonia;
using Avalonia.Controls;
using Avalonia.Headless;
using Avalonia.Headless.XUnit;
using Avalonia.Media.Imaging;
using Avalonia.Styling;
using Avalonia.Threading;
using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;
using Tik.Hub.Views;

[assembly: AvaloniaTestApplication(typeof(Tik.Hub.Tests.HeadlessApp))]

namespace Tik.Hub.Tests;

/// <summary>The real App (styles, theme dictionaries) on the headless platform, rendered by Skia.</summary>
public static class HeadlessApp
{
    public static AppBuilder BuildAvaloniaApp() =>
        AppBuilder.Configure<App>()
            .UseSkia()
            .UseHeadless(new AvaloniaHeadlessPlatformOptions { UseHeadlessDrawing = false })
            .WithInterFont();
}

/// <summary>
/// Renders the main window without a display. With a Python engine available the window shows
/// the sample project through a real sidecar; otherwise fake data. PNGs go to HUB_SHOTS_DIR
/// (default: a temp folder).
/// </summary>
public sealed class HeadlessWindowTests
{
    private static string ShotsDir()
    {
        var dir = Environment.GetEnvironmentVariable("HUB_SHOTS_DIR");
        if (string.IsNullOrEmpty(dir))
            dir = Path.Combine(Path.GetTempPath(), "tik-hub-shots");
        Directory.CreateDirectory(dir);
        return dir;
    }

    private static Bitmap Capture(Window window)
    {
        for (var i = 0; i < 3; i++)
        {
            Dispatcher.UIThread.RunJobs();
            AvaloniaHeadlessPlatform.ForceRenderTimerTick();
        }
        return window.CaptureRenderedFrame() ?? throw new InvalidOperationException("no frame rendered");
    }

    private static void Save(Window window, string name, ThemeVariant theme)
    {
        Application.Current!.RequestedThemeVariant = theme;
        using var frame = Capture(window);
        Assert.Equal(1440, frame.PixelSize.Width);
        var suffix = theme == ThemeVariant.Dark ? "dark" : "light";
        frame.Save(Path.Combine(ShotsDir(), $"{name}-{suffix}.png"));
    }

    [AvaloniaFact]
    public async Task Renders_the_picker_and_the_browser()
    {
        using var tmp = new TempDir();
        var settings = HubSettings.Load(tmp.Sub("hub.json"));
        settings.RecentProjects.AddRange(["/jobs/demo_show", "/jobs/commercial_2026", @"D:\projects\short_film"]);

        IHubApi api;
        string root;
        string? animTask = null, heroModelTask = null;
        var real = Engine.Python is not null;
        if (real)
        {
            root = tmp.Sub("demo_show");
            var sample = Engine.BuildSample(root);
            animTask = sample.GetProperty("anim_task_id").GetString();
            api = new SidecarHubApi(Engine.Options(tmp.Sub("run")));
        }
        else
        {
            root = "/jobs/demo";
            api = FakeData();
        }

        await using var vm = new MainWindowViewModel(api, settings, start: _ => { }) { SearchDelay = TimeSpan.Zero };
        var window = new MainWindow(vm) { Width = 1440, Height = 880 };
        window.Show();

        Save(window, "01-picker", ThemeVariant.Dark);
        Save(window, "01-picker", ThemeVariant.Light);

        Assert.True(await vm.OpenProjectAsync(root), vm.Error);
        var task = animTask is not null ? vm.Tree.Items[animTask] : vm.Tree.Items.Values.First(i => i.IsTask);
        foreach (var item in task.Lineage())
            item.IsExpanded = true;
        vm.SelectedTreeItem = task;
        await vm.LastLoad;
        if (real)
        {
            Engine.Heartbeat(root); // the other artists' DCCs beat: presence turns live
            await vm.RefreshPresenceAsync();
        }
        vm.SelectedWork = vm.Works.First(w => w.Label == "main");
        await vm.LastLoad;
        Assert.NotEmpty(vm.Versions);
        Assert.True(vm.SelectedWork.HasPresence);

        Save(window, "02-versions", ThemeVariant.Dark);
        Save(window, "02-versions", ThemeVariant.Light);

        vm.SelectedTab = 1;
        if (real)
        {
            heroModelTask = vm.Tree.Items.Values.First(i => i.IsTask && i.Parent?.Label == "Hero" && i.Label == "model").Id;
            vm.SelectedTreeItem = vm.Tree.Items[heroModelTask];
            await vm.LastLoad;
            vm.SelectedTab = 1;
        }
        Assert.NotEmpty(vm.Publishes);
        Save(window, "03-publishes", ThemeVariant.Dark);
        Save(window, "03-publishes", ThemeVariant.Light);

        vm.SearchText = "SH0010";
        await vm.LastLoad;
        Save(window, "04-search", ThemeVariant.Dark);
        Save(window, "04-search", ThemeVariant.Light);

        window.Close();
    }

    private static FakeHubApi FakeData()
    {
        var api = new FakeHubApi();
        var project = Make.Node("project", null, "Demo Show");
        var seq = Make.Node("folder", project.Id, "SEQ010", "sequence");
        var shot = Make.Node("folder", seq.Id, "SH0010", "shot");
        var anim = Make.Node("task", shot.Id, "animation", "animation");
        var main = Make.Node("work", anim.Id, "main", "maya");
        var cache = Make.Node("product", anim.Id, "animCache", "alembic");
        api.Nodes.AddRange([project, seq, shot, anim, main, Make.Node("work", anim.Id, "blocking", "maya"), cache]);
        api.Versions[main.Id] = Enumerable.Range(1, 5).Select(n => Make.Version(main.Id, n)).ToList();
        api.Presence[main.Id] = [Make.Presence("Anil Demir", "live"), Make.Presence("Mia Chen", "assumed")];
        var pub = new PublishDetail(Make.Record("publish", cache.Id, new { number = 1, author = "arda", notes = "First cache" }), true, false,
            [new PublishElement("cache", "anim.abc", "/jobs/demo/anim.abc", true, 16000, "x", true)], [], null);
        api.Publishes[cache.Id] = new PublishDetailsResult(pub.Record.Id, [pub]);
        return api;
    }
}
