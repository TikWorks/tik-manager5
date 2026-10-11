using System.Diagnostics;
using System.Text.Json;
using Avalonia.Controls;
using Avalonia.Headless.XUnit;
using Avalonia.Threading;
using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;
using Tik.Hub.Views;

namespace Tik.Hub.Tests;

/// <summary>
/// The hub opened from Maya's shelf: it attaches to the sidecar running inside Maya (a
/// stand-in Maya, sample_project.py maya, serving tik_bridge.dcc_host) and becomes Maya's
/// Tik Manager window. Save New Work, Increment Version, Publish Scene, Load, Import and
/// Reference go through the window's buttons and act on that Maya's scene.
/// </summary>
[Collection(Ui.Collection)]
public sealed class DccAttachUiTests
{
    /// <summary>The stand-in Maya, until disposed (stdin closes and it stops serving).</summary>
    private static RunningProcess StartMaya(string runtimeDir)
    {
        var start = new ProcessStartInfo(Engine.Python!)
        {
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            RedirectStandardInput = true,
            UseShellExecute = false,
        };
        foreach (var a in new[] { Engine.SampleScript, "maya", runtimeDir })
            start.ArgumentList.Add(a);
        start.Environment["PYTHONPATH"] = Engine.EngineSrc + Path.PathSeparator + Path.Combine(Engine.RepoRoot!, "bridge");
        start.Environment["PYTHONIOENCODING"] = "utf-8";
        var p = Process.Start(start)!;
        var stderr = p.StandardError.ReadToEndAsync();
        var ready = p.StandardOutput.ReadLineAsync();
        if (!ready.Wait(60_000) || ready.Result is null)
        {
            p.Kill(true);
            throw new InvalidOperationException($"the stand-in Maya did not start: {stderr.Result}");
        }
        return new RunningProcess(p, JsonDocument.Parse(ready.Result).RootElement.Clone());
    }

    [AvaloniaFact]
    public async Task The_hub_opened_from_Maya_saves_publishes_and_loads_in_that_Maya()
    {
        if (Engine.Python is null)
        {
            Console.WriteLine($"skipped: {Engine.WhyMissing}");
            return;
        }
        using var tmp = new TempDir();
        var root = tmp.Sub("demo");
        var sample = Engine.BuildSample(root);
        var runtime = Directory.CreateDirectory(tmp.Sub("maya-rt")).FullName;
        using var maya = StartMaya(runtime);

        // What Maya's shelf runs: Tik.Hub --runtime-dir <Maya's folder>. The hub attaches.
        var started = new List<ProcessStartInfo>();
        await using var api = new SidecarHubApi(Engine.Options(runtime) with { AllowAttach = true });
        await using var vm = new MainWindowViewModel(api, HubSettings.Load(tmp.Sub("hub.json")), start: started.Add);
        var window = new MainWindow(vm) { Width = 1440, Height = 880 };
        window.Show();
        Ui.State = () => $"dialog: {vm.Dialog?.GetType().Name} “{vm.Dialog?.Error}”; hub error: “{vm.Error}”; status: “{vm.Status}”; "
            + $"scene: {vm.DccSceneText}; works: {string.Join(", ", vm.Works.Select(w => w.Label))}; "
            + $"versions: {string.Join(", ", vm.WorkVersions.Select(v => v.NumberText))}";
        await vm.AttachDccAsync(f => Dispatcher.UIThread.InvokeAsync(f));
        Assert.False(api.Connection!.Owned); // the sidecar is Maya's, not the hub's
        Assert.Equal("maya", vm.Dcc?.Name);
        Assert.Equal("Maya 2025", vm.DccTitle);
        Assert.True(await vm.OpenProjectAsync(root), vm.Error);
        Ui.Pump();
        Assert.True(Ui.Named<Border>(window, "DccBar").IsVisible);
        await Ui.Until(() => vm.DccSceneText == "Untitled scene", "the untitled scene in the DCC bar");
        Assert.False(Ui.Named<Button>(window, "IncrementVersionButton").IsEffectivelyEnabled); // not a work yet

        // 1. Save New Work into SH0010 > anim > Layout.
        var layout = vm.TreeRoots.SelectMany(r => r.Lineage().Concat(Descendants(r))).First(i => i.IsCategory && i.Label == "Layout" && i.Breadcrumb.Contains("SH0010"));
        foreach (var item in layout.Lineage())
            item.IsExpanded = true;
        vm.SelectedTreeItem = layout;
        await Ui.Until(() => vm.CurrentCategory?.Id == layout.Id, "the Layout category");
        Ui.Click(Ui.Named<Button>(window, "SaveNewWorkButton"));
        var save = Assert.IsType<DccActionDialogViewModel>(vm.Dialog);
        Assert.Equal("Save New Work", Ui.Named<TextBlock>(window, "DialogTitle").Text);
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        Assert.Equal("Enter a work name.", Ui.Named<TextBlock>(window, "DialogError").Text);
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "blocking");
        Ui.Type(Ui.Named<TextBox>(window, "DialogNotes"), "First pass of the camera");
        Assert.Equal("anim_Layout_blocking.ma", Ui.Named<TextBlock>(window, "DccDialogWorkName").Text);
        Ui.Shoot(window, "20-maya-save-new-work");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && vm.SelectedWork?.Label == "anim_Layout_blocking" && vm.SelectedWorkVersion?.NumberText == "v001",
            "the new work selected");
        var v001 = vm.SelectedWorkVersion!;
        Assert.True(File.Exists(v001.AbsPath));
        await Ui.Until(() => vm.DccSceneText == "anim_Layout_blocking v001", "the scene is now v001");

        // 2. Increment Version from the DCC bar.
        Ui.Click(Ui.Named<Button>(window, "IncrementVersionButton"));
        Assert.IsType<DccActionDialogViewModel>(vm.Dialog);
        Ui.Type(Ui.Named<TextBox>(window, "DialogNotes"), "Camera timing");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && vm.SelectedWorkVersion?.NumberText == "v002" && vm.DccSceneText == "anim_Layout_blocking v002",
            "v002 saved in Maya, listed and selected");
        Assert.Equal("Camera timing", vm.SelectedWorkVersion!.Notes);
        Ui.Shoot(window, "21-maya-attached");

        // 3. Publish Scene.
        Ui.Click(Ui.Named<Button>(window, "PublishSceneButton"));
        Ui.Type(Ui.Named<TextBox>(window, "DialogNotes"), "For lighting");
        Ui.Shoot(window, "22-maya-publish-scene");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && vm.SelectedTab == 1 && vm.SelectedPublishVersion is not null
            && Ui.All<Button>(window).Any(b => b.Name == "ImportPublishButton" && b.IsEffectivelyVisible && b.IsEffectivelyEnabled),
            "the publish version selected");
        Assert.True(vm.PublishVersions[0].IsLive);

        // 4. Import and Reference the publish into the open scene.
        Ui.Click(Ui.Named<Button>(window, "ImportPublishButton"));
        await Ui.Until(() => vm.Status.StartsWith("Imported"), "the import");
        Ui.Click(Ui.Named<Button>(window, "ReferencePublishButton"));
        await Ui.Until(() => vm.Status.StartsWith("Referenced"), "the reference");
        var log = File.ReadAllLines(Path.Combine(runtime, "maya.log"));
        Assert.Equal(2, log.Length);
        Assert.StartsWith("import ", log[0]);
        Assert.StartsWith("reference ", log[1]);
        Ui.Shoot(window, "23-maya-publish-import-reference");

        // 5. Open v001: it loads into this Maya, no new Maya starts.
        vm.SelectedTab = 0;
        await Ui.Until(() => vm.WorkVersions.Count == 2, "the work versions");
        vm.SelectedWorkVersion = vm.WorkVersions.Single(v => v.Id == v001.Id);
        await vm.OpenInDccCommand.ExecuteAsync(null);
        await Ui.Until(() => vm.DccSceneText == "anim_Layout_blocking v001", "v001 loaded in Maya");
        Assert.Empty(started);

        // 6. Ingest Version: the open scene becomes the next version of another work.
        Ui.Click(Ui.Named<Button>(window, "IngestVersionButton"));
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && vm.SelectedWorkVersion?.NumberText == "v003", "v003 ingested and selected");
        Ui.Shoot(window, "24-maya-ingest-version");
        window.Close();
    }

    [AvaloniaFact]
    public async Task On_its_own_the_hub_has_no_DCC_bar()
    {
        await using var vm = new MainWindowViewModel(new FakeHubApi(), new HubSettings());
        var window = new MainWindow(vm) { Width = 1440, Height = 880 };
        window.Show();
        await vm.AttachDccAsync();
        Ui.Pump();
        Assert.False(vm.IsDccAttached);
        Assert.DoesNotContain(Ui.All<Control>(window), c => c.Name is "DccBar" or "SaveNewWorkButton" && c.IsEffectivelyVisible);
        window.Close();
    }

    private static IEnumerable<TreeItemViewModel> Descendants(TreeItemViewModel item) =>
        item.Children.SelectMany(c => new[] { c }.Concat(Descendants(c)));
}
