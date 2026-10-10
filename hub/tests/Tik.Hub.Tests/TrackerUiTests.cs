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
/// tests/trackers/fake_kitsu.py as a process: a local stand-in for a Kitsu server with a
/// recorded-looking project (Sintel Shorts). Nothing here talks to a real tracker.
/// </summary>
public sealed class FakeKitsuProcess : IDisposable
{
    private readonly Process _process;
    private readonly HttpClient _http = new(new HttpClientHandler { UseProxy = false });

    public FakeKitsuProcess()
    {
        var start = new ProcessStartInfo(Engine.Python!)
        {
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
        };
        start.ArgumentList.Add(Path.Combine(Engine.RepoRoot!, "tests", "trackers", "fake_kitsu.py"));
        _process = Process.Start(start)!;
        var ready = _process.StandardOutput.ReadLine() ?? throw new InvalidOperationException("the fake Kitsu did not start: " + _process.StandardError.ReadToEnd());
        Url = JsonDocument.Parse(ready).RootElement.GetProperty("url").GetString()!;
    }

    public const string Login = "arda@studio.test";
    public const string Password = "sintel-2026";

    public string Url { get; }

    /// <summary>POST a /_fake/ control (rename_named, fail_with...).</summary>
    public async Task Control(string action, object body)
    {
        using var content = new StringContent(JsonSerializer.Serialize(body), System.Text.Encoding.UTF8, "application/json");
        using var response = await _http.PostAsync($"{Url}/_fake/{action}", content); // sized, not chunked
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
/// The production tracker journey through the real window, a real sidecar and the fake Kitsu:
/// Project Settings > Production tracker (address, a wrong password refused, log in, pick the
/// Kitsu project, publish status), Sync with Kitsu's dry-run preview (nothing written), Apply
/// (TM4's Assets/Shots layout, badges on linked rows), a rename on Kitsu (label only, folder
/// kept), a re-sync with nothing to change, and Kitsu going down.
/// </summary>
[Collection(Ui.Collection)]
public sealed class TrackerUiTests
{
    private static Border Badge(MainWindow window, string label) =>
        Ui.All<TreeViewItem>(window)
            .Where(t => (t.DataContext as TreeItemViewModel)?.Label == label)
            .Select(t => Ui.All<Border>(t).FirstOrDefault(b => b.Name == "TrackerBadge" && b.DataContext is TreeItemViewModel i && i.Label == label))
            .FirstOrDefault(b => b is not null)
        ?? throw new InvalidOperationException($"no Kitsu badge on “{label}”");

    private static bool HasBadge(MainWindow window, string label) =>
        Ui.All<TreeViewItem>(window).Any(t => (t.DataContext as TreeItemViewModel)?.Label == label
            && Ui.All<Border>(t).Any(b => b.Name == "TrackerBadge" && b.DataContext is TreeItemViewModel i && i.Label == label));

    private static void ExpandAll(MainWindowViewModel vm)
    {
        foreach (var branch in vm.Tree.Items.Values)
            branch.IsExpanded = true;
    }

    [AvaloniaFact]
    public async Task Link_preview_sync_rename_and_outage_through_the_window()
    {
        if (Engine.Python is null)
        {
            Console.WriteLine($"skipped: {Engine.WhyMissing}");
            return;
        }
        using var tmp = new TempDir();
        using var kitsu = new FakeKitsuProcess();
        var root = tmp.Sub("sintel");
        Engine.Tik("init", root, "--name", "Sintel", "--user", "arda");
        Engine.Tik("create", "subproject", root, "Library", "--type", "asset", "--user", "arda");
        var config = Path.Combine(tmp.Sub("config"), "trackers.json");
        var options = Engine.Options(tmp.Sub("run")) with
        {
            ExtraEnvironment = new Dictionary<string, string> { ["TIK_TRACKERS_CONFIG"] = config },
        };
        await using var api = new SidecarHubApi(options);
        await using var vm = new MainWindowViewModel(api, HubSettings.Load(tmp.Sub("hub.json")), start: _ => { });
        var window = new MainWindow(vm) { Width = 1440, Height = 880 };
        window.Show();
        Ui.State = () => $"dialog: {vm.Dialog?.GetType().Name} “{vm.Dialog?.Error}”; hub error: “{vm.Error}”; status: “{vm.Status}”";
        Assert.True(await vm.OpenProjectAsync(root), vm.Error);
        Ui.Pump();
        Assert.DoesNotContain(Ui.All<Button>(window), b => b.Name == "SyncTrackerButton"); // not linked yet
        Assert.False(HasBadge(window, "Library"));

        // 1. Project Settings > Production tracker: the address, then a wrong password.
        Ui.Click(Ui.Named<Button>(window, "ProjectSettingsButton"));
        var settings = Assert.IsType<ProjectSettingsDialogViewModel>(vm.Dialog);
        await settings.Loading;
        Ui.Pump();
        Assert.Equal("Project Settings", Ui.Named<TextBlock>(window, "DialogTitle").Text);
        Assert.StartsWith("Not connected.", Ui.Named<TextBlock>(window, "TrackerLoginState").Text);
        Ui.Type(Ui.Named<TextBox>(window, "TrackerUrl"), kitsu.Url);
        Ui.Type(Ui.Named<TextBox>(window, "TrackerEmail"), FakeKitsuProcess.Login);
        Ui.Type(Ui.Named<TextBox>(window, "TrackerPassword"), "not-the-password");
        Ui.Click(Ui.Named<Button>(window, "TrackerConnect"));
        await settings.LastConnect;
        await Ui.Until(() => settings.Error.Length > 0, "the refused login");
        Assert.Contains("wrong login or password", Ui.Named<TextBlock>(window, "DialogError").Text);
        Assert.False(File.Exists(config)); // a refused login is not saved

        // 2. The right password: logged in, saved on this machine only, projects listed.
        Ui.Type(Ui.Named<TextBox>(window, "TrackerPassword"), FakeKitsuProcess.Password);
        Ui.Click(Ui.Named<Button>(window, "TrackerConnect"));
        await settings.LastConnect;
        await Ui.Until(() => settings.HasProjects, "the Kitsu projects");
        Assert.Equal("", settings.Error);
        Assert.True(File.Exists(config));
        Assert.Equal(["Archive 2024", "Sintel Shorts"], settings.Projects.Select(p => p.Name)); // by name; the open one is picked
        Assert.Equal("Sintel Shorts", (Ui.Named<ComboBox>(window, "TrackerProject").SelectedItem as TrackerProject)?.Name);
        Ui.Type(Ui.Named<TextBox>(window, "TrackerPublishStatus"), "wfa");
        Ui.Shoot(window, "60-tracker-settings");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && settings.LastSubmit.IsCompleted, "the project linked");
        Assert.StartsWith("Linked to Kitsu project “Sintel Shorts”", vm.Status);
        var status = await api.TrackerStatusAsync();
        var link = Assert.Single(status.Links);
        Assert.Equal(("Sintel Shorts", "Waiting For Approval", true), (link.ProjectName, link.PublishStatus, link.PushOnPublish));
        var written = string.Concat(Directory.GetFiles(root, "*", SearchOption.AllDirectories).Select(File.ReadAllText));
        Assert.Contains("tracker.kitsu", written);
        Assert.DoesNotContain(FakeKitsuProcess.Password, written); // logins never enter the project

        // 3. Sync with Kitsu: a dry run first. Nothing is written until Apply.
        var before = (await api.TreeAsync()).Count;
        Ui.Click(Ui.Named<Button>(window, "SyncTrackerButton"));
        var sync = Assert.IsType<TrackerSyncDialogViewModel>(vm.Dialog);
        await sync.Loading;
        Ui.Pump();
        Assert.Equal("Sync with Kitsu", Ui.Named<TextBlock>(window, "DialogTitle").Text);
        Assert.Equal(27, sync.Rows.Count);
        Assert.All(sync.Rows, r => Assert.Equal("+", r.Marker));
        Assert.Contains(sync.Rows, r => r.Path == "Assets/Character/Hero/Modeling");
        Assert.Contains(sync.Rows, r => r.Path == "Shots/SQ010/SH0010/Animation");
        Assert.Contains(sync.Findings, f => f.Path.EndsWith("Old Tree", StringComparison.Ordinal));
        Assert.Equal("Apply 27 changes", Ui.Named<Button>(window, "DialogSubmit").Content);
        Assert.Equal(before, (await api.TreeAsync()).Count);
        Ui.Shoot(window, "61-tracker-preview");

        // 4. Apply: TM4's layout, every row linked and badged.
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && sync.LastSubmit.IsCompleted, "the sync applied");
        Assert.Equal("Synced with Kitsu: 27 changes applied", vm.Status);
        await Ui.Until(() =>
        {
            ExpandAll(vm);
            return Ui.HasRow(window, "Hero") && Ui.HasRow(window, "SH0010") && Ui.HasRow(window, "Modeling");
        }, "the synced rows");
        Assert.Equal("Kitsu", (Badge(window, "Assets").Child as TextBlock)?.Text);
        Assert.True(Badge(window, "Hero").IsEffectivelyVisible);
        Assert.Equal("Linked to Kitsu asset “Hero”", ToolTip.GetTip(Badge(window, "Hero")));
        Assert.True(Badge(window, "SH0010").IsEffectivelyVisible);
        Assert.False(HasBadge(window, "Library")); // not on Kitsu: left alone, no badge
        Ui.Click(Ui.Row(window, "SH0010"));
        await vm.LastMetadataLoad;
        await Ui.Until(() => vm.SelectionMetadata.Any(r => r.Key == "end_frame"), "SH0010's frame range from Kitsu");
        Ui.Shoot(window, "62-tracker-synced");

        // 5. Hero is renamed on Kitsu: the label follows, the folder keeps its name.
        await kitsu.Control("rename_named", new { old = "Hero", name = "Hero Knight" });
        Ui.Click(Ui.Named<Button>(window, "SyncTrackerButton"));
        sync = Assert.IsType<TrackerSyncDialogViewModel>(vm.Dialog);
        await sync.Loading;
        var rename = Assert.Single(sync.Rows);
        Assert.Equal(("~", "update"), (rename.Marker, rename.OpText));
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && sync.LastSubmit.IsCompleted, "the rename applied");
        await Ui.Until(() => { ExpandAll(vm); return Ui.HasRow(window, "Hero Knight"); }, "the new label");
        var hero = (await api.TreeAsync()).Single(n => n.Label == "Hero Knight");
        Assert.Equal("Hero", hero.Name); // body.name: the folder on disk is untouched

        // 6. Again: nothing to change.
        Ui.Click(Ui.Named<Button>(window, "SyncTrackerButton"));
        sync = Assert.IsType<TrackerSyncDialogViewModel>(vm.Dialog);
        await sync.Loading;
        Ui.Pump();
        Assert.StartsWith("Nothing to change", Ui.Named<TextBlock>(window, "SyncSummary").Text);
        Assert.Equal("Close", Ui.Named<Button>(window, "DialogSubmit").Content);
        Ui.Click(Ui.Named<Button>(window, "DialogCancel"));
        await Ui.Until(() => vm.Dialog is null, "the dialog closed");

        // 7. Kitsu goes down: the preview says so and nothing changes.
        await kitsu.Control("fail_with", new { code = 503 });
        var count = (await api.TreeAsync()).Count;
        Ui.Click(Ui.Named<Button>(window, "SyncTrackerButton"));
        sync = Assert.IsType<TrackerSyncDialogViewModel>(vm.Dialog);
        await sync.Loading;
        Ui.Pump();
        Assert.Equal("Could not read Kitsu. Nothing was changed.", Ui.Named<TextBlock>(window, "SyncSummary").Text);
        Assert.Contains("Kitsu", Ui.Named<TextBlock>(window, "DialogError").Text);
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null, "the dialog closed");
        Assert.Equal(count, (await api.TreeAsync()).Count);
        await kitsu.Control("fail_with", new { code = (int?)null });
    }
}
