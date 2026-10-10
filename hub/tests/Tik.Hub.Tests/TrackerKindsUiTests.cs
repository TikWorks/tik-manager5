using System.Diagnostics;
using System.Text.Json;
using Avalonia.Controls;
using Avalonia.Headless.XUnit;
using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;
using Tik.Hub.Views;

namespace Tik.Hub.Tests;

/// <summary>
/// tests/trackers/fake_trackers.py as a process: a local stand-in for an ftrack server or a
/// Flow Production Tracking site, serving the same made-up Sintel Shorts project as the fake
/// Kitsu. Nothing here talks to a real tracker.
/// </summary>
public sealed class FakeTrackerProcess : IDisposable
{
    private readonly Process _process;
    private readonly HttpClient _http = new(new HttpClientHandler { UseProxy = false });

    public FakeTrackerProcess(string tracker)
    {
        var start = new ProcessStartInfo(Engine.Python!)
        {
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
        };
        start.ArgumentList.Add(Path.Combine(Engine.RepoRoot!, "tests", "trackers", "fake_trackers.py"));
        start.ArgumentList.Add("--tracker");
        start.ArgumentList.Add(tracker);
        _process = Process.Start(start)!;
        var ready = _process.StandardOutput.ReadLine() ?? throw new InvalidOperationException($"the fake {tracker} did not start: " + _process.StandardError.ReadToEnd());
        Url = JsonDocument.Parse(ready).RootElement.GetProperty("url").GetString()!;
    }

    public string Url { get; }

    /// <summary>POST a /_fake/ control (rename_named, fail_with...).</summary>
    public async Task Control(string action, object body)
    {
        using var content = new StringContent(JsonSerializer.Serialize(body), System.Text.Encoding.UTF8, "application/json");
        using var response = await _http.PostAsync($"{Url}/_fake/{action}", content);
        response.EnsureSuccessStatusCode();
    }

    public void Dispose()
    {
        try
        {
            _process.StandardInput.Close(); // the fake serves until stdin closes
            if (!_process.WaitForExit(5_000))
                _process.Kill(true);
        }
        catch (InvalidOperationException)
        {
        }
        _process.Dispose();
        _http.Dispose();
    }
}

/// <summary>
/// Project Settings > Production tracker with ftrack and with Flow, through the real window, a
/// real sidecar and the fake servers: choose the tracker (its own login fields), a refused key,
/// log in, link, Sync's dry-run preview, Apply (TM4's layout, badges named after the tracker), a
/// rename on the tracker (label only) and the tracker going down.
/// </summary>
[Collection(Ui.Collection)]
public sealed class TrackerKindsUiTests
{
    private static void ExpandAll(MainWindowViewModel vm)
    {
        foreach (var branch in vm.Tree.Items.Values)
            branch.IsExpanded = true;
    }

    private static Border Badge(MainWindow window, string label) =>
        Ui.All<TreeViewItem>(window)
            .Where(t => (t.DataContext as TreeItemViewModel)?.Label == label)
            .Select(t => Ui.All<Border>(t).FirstOrDefault(b => b.Name == "TrackerBadge" && b.DataContext is TreeItemViewModel i && i.Label == label))
            .FirstOrDefault(b => b is not null)
        ?? throw new InvalidOperationException($"no tracker badge on “{label}”");

    [AvaloniaFact]
    public Task Ftrack_through_the_window() =>
        Journey("ftrack", "ftrack", "TrackerKindFtrack", "arda", "ftrack-key-3c1d9e",
            ("FTRACK SERVER", "API user (your ftrack user name)", "API key"), "pending review", "Pending Review");

    [AvaloniaFact]
    public Task Flow_through_the_window() =>
        Journey("flow", "Flow", "TrackerKindFlow", "tik_pipeline", "flow-key-9d2e41",
            ("FLOW SITE", "Script name", "Script key"), "rev", "Pending Review");

    private static async Task Journey(string tracker, string label, string radio, string login, string key,
        (string Header, string Login, string Secret) fields, string typedStatus, string status)
    {
        if (Engine.Python is null)
        {
            Console.WriteLine($"skipped: {Engine.WhyMissing}");
            return;
        }
        using var tmp = new TempDir();
        using var fake = new FakeTrackerProcess(tracker);
        var root = tmp.Sub("sintel");
        Engine.Tik("init", root, "--name", "Sintel", "--user", "arda");
        var config = Path.Combine(tmp.Sub("config"), "trackers.json");
        var options = Engine.Options(tmp.Sub("run")) with
        {
            ExtraEnvironment = new Dictionary<string, string> { ["TIK_TRACKERS_CONFIG"] = config },
        };
        await using var api = new SidecarHubApi(options);
        await using var vm = new MainWindowViewModel(api, HubSettings.Load(tmp.Sub("hub.json")), start: _ => { });
        var window = new MainWindow(vm) { Width = 1440, Height = 900 };
        window.Show();
        Ui.State = () => $"dialog: {vm.Dialog?.GetType().Name} “{vm.Dialog?.Error}”; hub error: “{vm.Error}”; status: “{vm.Status}”";
        Assert.True(await vm.OpenProjectAsync(root), vm.Error);
        Ui.Pump();

        // 1. Project Settings: Kitsu by default; choosing the tracker shows its own login fields.
        Ui.Click(Ui.Named<Button>(window, "ProjectSettingsButton"));
        var settings = Assert.IsType<ProjectSettingsDialogViewModel>(vm.Dialog);
        await settings.Loading;
        Ui.Pump();
        Assert.True(Ui.Named<RadioButton>(window, "TrackerKindKitsu").IsChecked);
        Assert.Equal("KITSU ADDRESS", Ui.Named<TextBlock>(window, "TrackerAddressHeader").Text);
        Ui.Click(Ui.Named<RadioButton>(window, radio));
        Ui.Pump();
        Assert.Equal(tracker, settings.Tracker);
        Assert.True(Ui.Named<RadioButton>(window, radio).IsChecked);
        Assert.False(Ui.Named<RadioButton>(window, "TrackerKindKitsu").IsChecked);
        Assert.Equal(fields.Header, Ui.Named<TextBlock>(window, "TrackerAddressHeader").Text);
        Assert.Equal(fields.Login, Ui.Named<TextBox>(window, "TrackerEmail").Watermark);
        Assert.Equal(fields.Secret, Ui.Named<TextBox>(window, "TrackerPassword").Watermark);
        Assert.Contains($"TIK_{tracker.ToUpperInvariant()}_", Ui.Named<TextBlock>(window, "TrackerLoginHelp").Text);

        // 2. A wrong key is refused and not saved; the right one lists the projects.
        Ui.Type(Ui.Named<TextBox>(window, "TrackerUrl"), fake.Url);
        Ui.Type(Ui.Named<TextBox>(window, "TrackerEmail"), login);
        Ui.Shoot(window, $"trackers-{tracker}-login"); // the tracker's own login fields
        Ui.Type(Ui.Named<TextBox>(window, "TrackerPassword"), "not-the-key");
        Ui.Click(Ui.Named<Button>(window, "TrackerConnect"));
        await settings.LastConnect;
        await Ui.Until(() => settings.Error.Length > 0, "the refused key");
        Assert.Contains("refused", Ui.Named<TextBlock>(window, "DialogError").Text);
        Assert.False(File.Exists(config));
        Ui.Type(Ui.Named<TextBox>(window, "TrackerPassword"), key);
        Ui.Click(Ui.Named<Button>(window, "TrackerConnect"));
        await settings.LastConnect;
        await Ui.Until(() => settings.HasProjects, $"the {label} projects");
        Assert.Equal("", settings.Error);
        Assert.True(File.Exists(config));
        Assert.Equal("Sintel Shorts", (Ui.Named<ComboBox>(window, "TrackerProject").SelectedItem as TrackerProject)?.Name);
        Ui.Type(Ui.Named<TextBox>(window, "TrackerPublishStatus"), typedStatus);
        Ui.Shoot(window, $"trackers-{tracker}-settings");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && settings.LastSubmit.IsCompleted, "the project linked");
        Assert.StartsWith($"Linked to {label} project “Sintel Shorts”", vm.Status);
        var link = Assert.Single((await api.TrackerStatusAsync()).Links);
        Assert.Equal((tracker, status), (link.Tracker, link.PublishStatus));
        var written = string.Concat(Directory.GetFiles(root, "*", SearchOption.AllDirectories).Select(File.ReadAllText));
        Assert.Contains($"tracker.{tracker}", written);
        Assert.DoesNotContain(key, written); // logins never enter the project

        // 3. Sync with <tracker>: the dry run lists TM4's layout and writes nothing.
        var before = (await api.TreeAsync()).Count;
        Assert.Equal($"Sync with {label}", Ui.Named<Button>(window, "SyncTrackerButton").Content);
        Ui.Click(Ui.Named<Button>(window, "SyncTrackerButton"));
        var sync = Assert.IsType<TrackerSyncDialogViewModel>(vm.Dialog);
        await sync.Loading;
        Ui.Pump();
        Assert.Equal($"Sync with {label}", Ui.Named<TextBlock>(window, "DialogTitle").Text);
        Assert.Equal(27, sync.Rows.Count);
        Assert.Contains(sync.Rows, r => r.Path == "Assets/Character/Hero/Modeling");
        Assert.Contains(sync.Rows, r => r.Path == "Shots/SQ010/SH0010/Animation");
        Assert.Contains(sync.Findings, f => f.Path.EndsWith("Old Tree", StringComparison.Ordinal));
        Assert.Equal(before, (await api.TreeAsync()).Count);
        Ui.Shoot(window, $"trackers-{tracker}-preview");

        // 4. Apply: every row linked and badged with the tracker's name.
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && sync.LastSubmit.IsCompleted, "the sync applied");
        Assert.Equal($"Synced with {label}: 27 changes applied", vm.Status);
        await Ui.Until(() =>
        {
            ExpandAll(vm);
            return Ui.HasRow(window, "Hero") && Ui.HasRow(window, "SH0010");
        }, "the synced rows");
        Assert.Equal(label, (Badge(window, "Hero").Child as TextBlock)?.Text);
        Assert.Equal($"Linked to {label} asset “Hero”", ToolTip.GetTip(Badge(window, "Hero")));

        // 5. Renamed on the tracker: the label follows, the folder keeps its name.
        await fake.Control("rename_named", new { old = "Hero", name = "Hero Knight" });
        Ui.Click(Ui.Named<Button>(window, "SyncTrackerButton"));
        sync = Assert.IsType<TrackerSyncDialogViewModel>(vm.Dialog);
        await sync.Loading;
        Assert.Equal("update", Assert.Single(sync.Rows).OpText);
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && sync.LastSubmit.IsCompleted, "the rename applied");
        var hero = (await api.TreeAsync()).Single(n => n.Label == "Hero Knight");
        Assert.Equal("Hero", hero.Name);

        // 6. The tracker goes down: the preview says so and nothing changes.
        await fake.Control("fail_with", new { code = 503 });
        var count = (await api.TreeAsync()).Count;
        Ui.Click(Ui.Named<Button>(window, "SyncTrackerButton"));
        sync = Assert.IsType<TrackerSyncDialogViewModel>(vm.Dialog);
        await sync.Loading;
        Ui.Pump();
        Assert.Equal($"Could not read {label}. Nothing was changed.", Ui.Named<TextBlock>(window, "SyncSummary").Text);
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null, "the dialog closed");
        Assert.Equal(count, (await api.TreeAsync()).Count);
    }
}
