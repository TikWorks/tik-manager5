using Avalonia.Controls;
using Avalonia.Headless.XUnit;
using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;
using Tik.Hub.Views;

namespace Tik.Hub.Tests;

/// <summary>
/// Conflicts through the real window against a real sidecar. Arda and Anil rename the same
/// shot on two machines that had not synced (two engines writing blind, as
/// tests/engine/test_latest_change_wins.py does): the shot's tree row gets a warning badge
/// whose tooltip says who renamed it to what, the panel says the same with a Resolve… button,
/// Resolve Conflict keeps the other name and the badge goes away. Then they edit one work
/// version's notes at once while the hub is open: a refresh badges the version, the summary
/// under the tree goes to it, and resolving from the details panel clears everything.
/// </summary>
[Collection(Ui.Collection)]
public sealed class ConflictUiTests
{
    /// <summary>The visible warning badge drawn for <paramref name="item"/>, or null.</summary>
    private static Panel? Badge(MainWindow window, object item) =>
        Ui.All<Panel>(window).FirstOrDefault(p => p.Name == "ConflictBadge" && ReferenceEquals(p.DataContext, item));

    private static TreeItemViewModel TreeItem(MainWindowViewModel vm, string id) => vm.Tree.Items[id];

    [AvaloniaFact]
    public async Task A_real_conflict_is_badged_explained_and_resolved_through_the_window()
    {
        if (Engine.Python is null)
        {
            Console.WriteLine($"skipped: {Engine.WhyMissing}");
            return;
        }
        using var tmp = new TempDir();
        var root = tmp.Sub("demo");
        var sample = Engine.BuildSample(root);
        var animWorkId = sample.GetProperty("anim_work_id").GetString()!;
        await using var api = new SidecarHubApi(Engine.Options(tmp.Sub("run")));
        await using var vm = new MainWindowViewModel(api, HubSettings.Load(tmp.Sub("hub.json")), start: _ => { });
        var window = new MainWindow(vm) { Width = 1440, Height = 880 };
        window.Show();
        Ui.State = () => $"dialog: {vm.Dialog?.GetType().Name} “{vm.Dialog?.Error}”; hub error: “{vm.Error}”; status: “{vm.Status}”; "
            + $"conflicts: {string.Join(" | ", vm.ProjectConflicts.Select(c => c.Text))}";

        // 1. Arda renames SH0010 to SH0010A while Anil renames it to SH0011; neither machine
        //    has synced, so both names compete. The hub shows one and badges the row.
        var nodes = (await OpenTreeAsync(api, root)).ToList();
        var shotId = nodes.Single(n => n.Label == "SH0010").Id;
        var written = Engine.Conflict(root, shotId, "label", "\"SH0010A\"", "\"SH0011\"");
        var shownId = written.GetProperty("shown").GetString()!;
        var (shown, other) = shownId == written.GetProperty("anil").GetString() ? ("SH0011", "SH0010A") : ("SH0010A", "SH0011");
        var sentence = $"Renamed to “SH0011” by anil and to “SH0010A” by arda at the same time; showing “{shown}”.";

        Assert.True(await vm.OpenProjectAsync(root), vm.Error);
        await Ui.Until(() =>
        {
            foreach (var branch in vm.Tree.Items.Values)
                branch.IsExpanded = true;
            return Ui.HasRow(window, shown);
        }, "the shot under its shown name");
        var shot = TreeItem(vm, shotId);
        Assert.True(shot.HasConflict);
        var badge = Badge(window, shot) ?? throw new InvalidOperationException("no badge on the shot's row");
        Assert.Equal($"{sentence}\n{ConflictWording.Hint}", ToolTip.GetTip(badge));
        Assert.All(vm.Tree.Items.Values.Where(i => i.Id != shotId), i => Assert.Null(Badge(window, i)));
        Assert.Equal("1 conflict needs a decision", Ui.Named<Button>(window, "ConflictSummaryButton").Content is StackPanel p
            ? p.Children.OfType<TextBlock>().Single().Text : "");

        // 2. Click the row: the panel says what happened, with Resolve….
        Ui.Click(Ui.Row(window, shown));
        await Ui.Until(() => Ui.All<Border>(window).Any(b => b.Name == "SelectionConflict"), "the conflict banner");
        var banner = Ui.Named<Border>(window, "SelectionConflict");
        Assert.Contains(Ui.All<TextBlock>(banner), t => t.Text == sentence);
        Ui.Shoot(window, "40-conflict-badge-and-banner");

        // 3. Right-click > Resolve Conflict…: both names, who wrote each, the shown one picked.
        Ui.OpenContextMenu(window, Ui.Row(window, shown));
        Assert.Equal("Resolve Conflict…", Ui.MenuHeaders(window)[0]);
        Ui.ClickMenu(window, "Resolve Conflict…");
        var dialog = await DialogAsync(vm);
        Assert.Equal("Resolve Conflict", Ui.Named<TextBlock>(window, "DialogTitle").Text);
        Assert.Equal("Keep", Ui.Named<Button>(window, "DialogSubmit").Content);
        var options = Ui.All<RadioButton>(window).Where(r => r.Name == "ConflictOption").ToList();
        Assert.Equal(2, options.Count);
        var texts = options.Select(o => string.Join(" ", Ui.All<TextBlock>(o).Select(t => t.Text))).ToList();
        Assert.Contains("“SH0011” by anil on ws-anil", texts.Select(t => t.Replace(" shown now", "")));
        Assert.Contains("“SH0010A” by arda on ws-arda", texts.Select(t => t.Replace(" shown now", "")));
        Assert.True(options.Single(o => o.DataContext is ConflictOptionViewModel { IsShown: true }).IsChecked);
        Ui.Shoot(window, "41-conflict-resolve-dialog");

        // 4. Keep the name that was not shown: the badge goes away and the row takes that name.
        Ui.Click(options.Single(o => o.DataContext is ConflictOptionViewModel { IsShown: false }));
        Assert.True(dialog.Choices[0].Chosen?.Value.Text == $"“{other}”");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && dialog.LastSubmit.IsCompleted && Ui.HasRow(window, other), "the conflict resolved");
        Assert.Equal($"Kept “{other}” as the name of the subproject “{shown}”", vm.Status);
        Assert.False(TreeItem(vm, shotId).HasConflict);
        Assert.Null(Badge(window, TreeItem(vm, shotId)));
        Assert.DoesNotContain(Ui.All<Border>(window), b => b.Name == "SelectionConflict");
        Assert.False(vm.HasConflicts);
        Assert.Empty(await api.ConflictsAsync());
        // In the records: one more label annotation, superseding both names.
        var labels = await api.Connection!.Client.CallAsync<System.Text.Json.JsonElement>(
            "annotations.list", new { handle = api.Handle, targetId = shotId, field = "label" });
        Assert.Single(labels.GetProperty("records").EnumerateArray(), r => r.GetProperty("body").GetProperty("value").GetString() == other
            && r.GetProperty("body").GetProperty("supersedes").GetArrayLength() == 2);
        Ui.Shoot(window, "42-conflict-resolved");

        // 5. While the hub is open, both edit the notes of one anim work version at once. A
        //    refresh badges it; the summary under the tree goes straight to it.
        var latest = (await api.WorkVersionsAsync(animWorkId)).OrderBy(v => v.Record.BodyInt("number")).Last();
        Engine.Conflict(root, latest.Record.Id, "note", "\"Ready for lighting\"", "\"Camera still moving\"");
        await vm.RefreshCommand.ExecuteAsync(null);
        await Ui.Until(() => vm.HasConflicts, "the notes conflict found");
        Ui.Click(Ui.Named<Button>(window, "ConflictSummaryButton"));
        await Ui.Until(() => vm.SelectedWorkVersion?.Id == latest.Record.Id && vm.SelectedWorkVersion.HasConflict, "the work version shown");
        await Ui.Until(() => Ui.All<Border>(window).Any(b => b.Name == "WorkVersionConflict"), "the details banner");
        var version = vm.SelectedWorkVersion!;
        Assert.NotNull(Badge(window, version));
        Assert.StartsWith("Notes changed to “Camera still moving” by anil and to “Ready for lighting” by arda at the same time; showing",
            version.ConflictText);
        Ui.Shoot(window, "43-conflict-work-version");

        // 6. Resolve… from the details panel, keeping what is shown: the badge goes away.
        Ui.Click(Ui.Named<Button>(window, "WorkVersionConflictResolve"));
        dialog = await DialogAsync(vm);
        Assert.Equal("NOTES", dialog.Choices.Single().Heading);
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && dialog.LastSubmit.IsCompleted, "the notes conflict resolved");
        await Ui.Until(() => vm.SelectedWorkVersion is { HasConflict: false } v && v.Id == latest.Record.Id, "the version reloaded");
        Assert.Null(Badge(window, vm.SelectedWorkVersion!));
        Assert.False(vm.HasConflicts);
        Assert.Empty(await api.ConflictsAsync());
        await vm.LastMetadataLoad;
        window.Close();
    }

    private static async Task<IReadOnlyList<TreeNode>> OpenTreeAsync(SidecarHubApi api, string root)
    {
        await api.OpenProjectAsync(root);
        return await api.TreeAsync();
    }

    private static async Task<ResolveConflictDialogViewModel> DialogAsync(MainWindowViewModel vm)
    {
        await Ui.Until(() => vm.Dialog is ResolveConflictDialogViewModel, "the Resolve Conflict dialog");
        return (ResolveConflictDialogViewModel)vm.Dialog!;
    }
}
