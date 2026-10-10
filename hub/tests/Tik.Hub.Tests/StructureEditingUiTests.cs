using Avalonia.Controls;
using Avalonia.Headless;
using Avalonia.Input;
using Avalonia.Headless.XUnit;
using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;
using Tik.Hub.Views;

namespace Tik.Hub.Tests;

/// <summary>
/// The real window against a real sidecar on a project made with <c>tik init</c>: everything
/// happens through the controls (buttons above the tree, the tree's right-click menu, the
/// dialog's boxes and buttons), and the results are checked both in the tree the window
/// shows and in the records the sidecar reports.
/// </summary>
[Collection(Ui.Collection)]
public sealed class StructureEditingUiTests
{
    private static TreeNode Node(IEnumerable<TreeNode> nodes, string label) => nodes.Single(n => n.Label == label);

    private static IReadOnlyList<string> Children(MainWindowViewModel vm, string label) =>
        vm.Tree.Items.Values.Single(i => i.Label == label).Children.Select(c => c.Label).ToList();

    [AvaloniaFact]
    public async Task Builds_edits_deletes_and_restores_the_structure_through_the_window()
    {
        if (Engine.Python is null)
        {
            // CI sets TIK_HUB_TEST_PYTHON; a checkout without a Python engine cannot run this.
            Console.WriteLine($"skipped: {Engine.WhyMissing}");
            return;
        }
        using var tmp = new TempDir();
        var root = tmp.Sub("demo");
        Engine.Tik("init", root, "--name", "Demo", "--user", "arda");
        await using var api = new SidecarHubApi(Engine.Options(tmp.Sub("run")));
        await using var vm = new MainWindowViewModel(api, HubSettings.Load(tmp.Sub("hub.json")), start: _ => { });
        var window = new MainWindow(vm) { Width = 1440, Height = 880 };
        window.Show();
        Ui.State = () => $"dialog: {vm.Dialog?.GetType().Name} “{vm.Dialog?.Error}”; hub error: “{vm.Error}”; status: “{vm.Status}”; "
            + $"tree: {string.Join(", ", vm.Tree.Items.Values.Select(i => i.Label))}";
        Assert.True(await vm.OpenProjectAsync(root), vm.Error);
        Ui.Pump();

        // An empty project says how to start.
        Assert.Empty(vm.TreeRoots);
        Assert.True(vm.IsTreeEmpty);

        // 1. "+ Subproject" with nothing selected: a top-level subproject. Errors stay inline.
        Ui.Click(Ui.Named<Button>(window, "NewSubprojectButton"));
        var subDialog = Assert.IsType<SubprojectDialogViewModel>(vm.Dialog);
        Assert.Equal("New Subproject", Ui.Named<TextBlock>(window, "DialogTitle").Text);
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        Assert.Equal("Enter a subproject name.", Ui.Named<TextBlock>(window, "DialogError").Text);
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "Ass/ets");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        Assert.Contains("cannot contain", Ui.Named<TextBlock>(window, "DialogError").Text);
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "Assets");
        Ui.Click(Ui.Button(window, "global"));
        Assert.Equal("global", Ui.Named<TextBox>(window, "DialogType").Text);
        Ui.Shoot(window, "06-new-subproject-dialog");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && Ui.HasRow(window, "Assets"), "Assets in the tree");
        Assert.Equal("Assets", vm.SelectedTreeItem?.Label);
        Assert.False(vm.IsTreeEmpty);

        // The same name again is refused in the dialog, not by a crash.
        Ui.Click(Ui.Named<Button>(window, "NewSubprojectButton")); // Assets is selected: this nests
        Ui.Click(Ui.Named<Button>(window, "DialogCancel"));
        Assert.Null(vm.Dialog);
        Ui.ContextMenu(window, Ui.Named<TreeView>(window, "Tree"), "New Subproject"); // empty space: top level
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "assets");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        Assert.Equal("There is already a subproject named “Assets” here.", Ui.Named<TextBlock>(window, "DialogError").Text);
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "Characters");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && Ui.HasRow(window, "Characters"), "Characters in the tree");

        // 2. Right-click Assets > New Subproject: a nested one, typed from the chips.
        var menu = Ui.OpenContextMenu(window, Ui.Row(window, "Assets"));
        Assert.Equal(["New Subproject", "New Task", "-", "Edit Subproject…", "Edit Metadata…", "Publish Workflow…", "Delete Subproject…"], Ui.MenuHeaders(window));
        Ui.Shoot(window, "05-context-menu", menu);
        Ui.ClickMenu(window, "New Subproject");
        Assert.Equal("In Demo  ›  Assets", Ui.All<TextBlock>(window).First(t => t.Text?.StartsWith("In ") == true).Text);
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "Hero");
        Ui.Click(Ui.Button(window, "character"));
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && Ui.HasRow(window, "Hero"), "Hero under Assets");
        Assert.Equal(["Hero"], Children(vm, "Assets"));
        Assert.Equal("character", vm.SelectedTreeItem!.Type);

        // 3. Right-click Hero > New Task with categories: two presets and one typed.
        Ui.ContextMenu(window, Ui.Row(window, "Hero"), "New Task");
        Assert.IsType<TaskDialogViewModel>(vm.Dialog);
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "model");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        Assert.StartsWith("Add at least one category", Ui.Named<TextBlock>(window, "DialogError").Text);
        Ui.Click(Ui.Button(window, "+ Model"));
        Ui.Click(Ui.Button(window, "+ Rig"));
        Ui.Type(Ui.Named<TextBox>(window, "NewCategoryName"), "LookDev");
        Ui.Click(Ui.Named<Button>(window, "AddCategoryButton"));
        Assert.Equal(["Model", "Rig", "LookDev"], Ui.All<TextBox>(window).Where(t => t.Name == "CategoryName").Select(t => t.Text));
        Ui.Shoot(window, "07-new-task-dialog");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && Ui.HasRow(window, "model"), "the model task");
        Assert.Equal(["model"], Children(vm, "Hero"));
        Assert.Equal(["Model", "Rig", "LookDev"], Children(vm, "model"));
        var nodes = await api.TreeAsync();
        var task = Node(nodes, "model");
        Assert.Equal(Node(nodes, "Hero").Id, task.ParentId);
        Assert.Equal(["Model", "Rig", "LookDev"], nodes.Where(n => n.ParentId == task.Id).OrderBy(n => n.Id, StringComparer.Ordinal).Select(n => n.Label));

        // 4. Edit Hero with the toolbar: rename it and change its type.
        Ui.Click(Ui.Row(window, "Hero"));
        Assert.Equal("Hero", vm.SelectedTreeItem?.Label);
        Ui.Click(Ui.Named<Button>(window, "EditButton"));
        Assert.Equal("Edit Subproject", Ui.Named<TextBlock>(window, "DialogTitle").Text);
        Assert.Contains(Ui.All<TextBlock>(window), t => t.Text == "Renaming changes the label only; folders on disk keep their names.");
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "Heroine");
        Ui.Type(Ui.Named<TextBox>(window, "DialogType"), "asset");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && Ui.HasRow(window, "Heroine"), "Heroine renamed");
        Assert.False(Ui.HasRow(window, "Hero"));
        Assert.Equal("asset", vm.SelectedTreeItem!.Type);
        var heroine = Node(await api.TreeAsync(), "Heroine");
        Assert.Equal(("Hero", "asset"), (heroine.Name, heroine.Type)); // the record keeps its name: folders never move
        var record = await api.Connection!.Client.CallAsync<RecordDto>("records.get", new { handle = api.Handle, recordId = heroine.Id });
        Assert.Equal(("Hero", "character"), (record!.BodyString("name"), record.BodyString("subproject_type")));

        // 5. Edit the task's categories: add one, rename one, delete one.
        Ui.ContextMenu(window, Ui.Row(window, "model"), "Edit Task…");
        var taskDialog = Assert.IsType<TaskDialogViewModel>(vm.Dialog);
        Ui.Type(Ui.Named<TextBox>(window, "NewCategoryName"), "Texture");
        Ui.Click(Ui.Named<Button>(window, "AddCategoryButton"));
        var rows = Ui.All<TextBox>(window).Where(t => t.Name == "CategoryName").ToList();
        Ui.Type(rows.Single(t => t.Text == "Rig"), "Rigging");
        var lookDevRow = Ui.All<Grid>(window).Single(g => g.DataContext is CategoryRowViewModel { OriginalName: "LookDev" } && g.Children.OfType<TextBox>().Any());
        Ui.Click(Ui.Named<Button>(lookDevRow, "CategoryDelete"));
        Assert.Equal(["", "renamed", "will be deleted", "new"], taskDialog.Categories.Select(c => c.State));
        Ui.Shoot(window, "08-edit-task-categories");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && Ui.HasRow(window, "Rigging"), "categories edited");
        Assert.Equal(["Model", "Rigging", "Texture"], Children(vm, "model"));
        var all = await api.TreeAsync(includeDeleted: true);
        Assert.True(Node(all, "LookDev").Deleted);
        Assert.Equal("Rig", Node(all, "Rigging").Name);

        // ... and bring the deleted category back from the same dialog.
        Ui.ContextMenu(window, Ui.Row(window, "model"), "Edit Task…");
        lookDevRow = Ui.All<Grid>(window).Single(g => g.DataContext is CategoryRowViewModel { OriginalName: "LookDev" } && g.Children.OfType<TextBox>().Any());
        Assert.False(Ui.All<TextBox>(lookDevRow).Single().IsEnabled);
        Ui.Click(Ui.Named<Button>(lookDevRow, "CategoryRestore"));
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && Ui.HasRow(window, "LookDev"), "LookDev restored");
        Assert.Equal(["Model", "Rigging", "LookDev", "Texture"], Children(vm, "model"));

        // A category's own menu renames it.
        Ui.ContextMenu(window, Ui.Row(window, "Texture"), "Rename Category…");
        Assert.Equal("Rename Category", Ui.Named<TextBlock>(window, "DialogTitle").Text);
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "Surfacing");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && Ui.HasRow(window, "Surfacing"), "category renamed");
        Assert.Equal("Surfacing", vm.SelectedTreeItem?.Label);

        // 6. Delete Assets: it and everything under it leave the tree; no file is touched.
        var keep = Path.Combine(root, "Assets", "Hero", "keep.txt");
        Directory.CreateDirectory(Path.GetDirectoryName(keep)!);
        File.WriteAllText(keep, "still here");
        Ui.Click(Ui.Row(window, "Assets"));
        Ui.Click(Ui.Named<Button>(window, "DeleteButton"));
        Assert.IsType<DeleteDialogViewModel>(vm.Dialog);
        Assert.Equal("Delete the subproject “Assets”?", Ui.Named<TextBlock>(window, "DeleteQuestion").Text);
        Assert.Contains(Ui.All<TextBlock>(window), t => t.Text == "The subproject and everything under it disappear from the tree: 1 subproject, 1 task and 4 categories.");
        Ui.Shoot(window, "09-delete-confirm");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && !Ui.HasRow(window, "Assets"), "Assets gone");
        foreach (var gone in new[] { "Heroine", "model", "Model", "Rigging", "LookDev", "Surfacing" })
            Assert.False(Ui.HasRow(window, gone), $"{gone} should be hidden with Assets");
        Assert.Equal(["Characters"], vm.TreeRoots.Select(r => r.Label));
        Assert.Equal("still here", File.ReadAllText(keep));
        var live = await api.TreeAsync();
        Assert.DoesNotContain(live, n => n.Label is "Assets" or "Heroine" or "model" or "Rigging");
        Assert.True(Node(await api.TreeAsync(includeDeleted: true), "Assets").Deleted);

        // A new subproject cannot take the deleted one's folder: the engine says so in the dialog.
        Ui.ContextMenu(window, Ui.Named<TreeView>(window, "Tree"), "New Subproject");
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "assets");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is { HasError: true, IsBusy: false }, "the engine's refusal");
        Assert.Contains("deleted subproject 'Assets'", Ui.Named<TextBlock>(window, "DialogError").Text);
        Ui.Click(Ui.Named<Button>(window, "DialogCancel"));

        // 7. Show deleted: Assets comes back dimmed, with its subtree, and can be restored.
        Ui.Click(Ui.Named<CheckBox>(window, "ShowDeletedToggle"));
        await Ui.Until(() => Ui.HasRow(window, "Assets"), "Assets shown as deleted");
        var assets = vm.Tree.Items.Values.Single(i => i.Label == "Assets");
        Assert.True(assets.IsDeleted && assets.IsDimmed);
        assets.IsExpanded = true;
        await Ui.Until(() => Ui.HasRow(window, "Heroine"), "Heroine under the deleted Assets");
        var heroineItem = vm.Tree.Items.Values.Single(i => i.Label == "Heroine");
        Assert.True(heroineItem is { IsDeleted: false, IsDimmed: true, IsHiddenByParent: true });
        heroineItem.IsExpanded = true;
        vm.Tree.Items.Values.Single(i => i.Label == "model").IsExpanded = true;
        await Ui.Until(() => Ui.HasRow(window, "Rigging"), "the deleted subtree, expanded");
        menu = Ui.OpenContextMenu(window, Ui.Row(window, "Heroine"));
        Assert.Equal(["Restore Assets first"], Ui.MenuHeaders(window));
        Assert.False(menu.Items.OfType<MenuItem>().Single().IsEnabled);
        menu.Close();
        Ui.Click(Ui.Row(window, "Assets"));
        Assert.True(Ui.Named<Button>(window, "RestoreButton").IsEffectivelyVisible);
        Ui.Shoot(window, "10-show-deleted");

        menu = Ui.OpenContextMenu(window, Ui.Row(window, "Assets"));
        Assert.Equal(["Restore Subproject"], Ui.MenuHeaders(window));
        Ui.ClickMenu(window, "Restore Subproject");
        await Ui.Until(() => !vm.Tree.Items.Values.Single(i => i.Label == "Assets").IsDeleted, "Assets restored");
        Assert.Equal("Assets", vm.SelectedTreeItem?.Label);
        live = await api.TreeAsync();
        foreach (var back in new[] { "Assets", "Heroine", "model", "Model", "Rigging", "LookDev", "Surfacing" })
            Assert.Contains(live, n => n.Label == back);

        // Hide deleted again: the restored subtree stays.
        Ui.Click(Ui.Named<CheckBox>(window, "ShowDeletedToggle"));
        await Ui.Until(() => !vm.ShowDeleted && vm.LastLoad.IsCompleted, "show deleted off (tree reloaded)");
        Assert.Equal(["Assets", "Characters"], vm.TreeRoots.Select(r => r.Label));

        // Keyboard: Delete on a row asks, Escape cancels; F2 edits.
        Ui.Click(Ui.Row(window, "Characters"));
        window.KeyPress(Key.Delete, RawInputModifiers.None, PhysicalKey.Delete, null);
        window.KeyRelease(Key.Delete, RawInputModifiers.None, PhysicalKey.Delete, null);
        await Ui.Until(() => vm.Dialog is DeleteDialogViewModel, "the Delete key's confirmation");
        window.KeyPress(Key.Escape, RawInputModifiers.None, PhysicalKey.Escape, null);
        window.KeyRelease(Key.Escape, RawInputModifiers.None, PhysicalKey.Escape, null);
        await Ui.Until(() => vm.Dialog is null, "Escape closes the dialog");
        Assert.True(Ui.HasRow(window, "Characters"));
        Ui.Click(Ui.Row(window, "Characters"));
        window.KeyPress(Key.F2, RawInputModifiers.None, PhysicalKey.F2, null);
        window.KeyRelease(Key.F2, RawInputModifiers.None, PhysicalKey.F2, null);
        await Ui.Until(() => vm.Dialog is SubprojectDialogViewModel { IsEdit: true }, "F2 edits");
        Ui.Click(Ui.Named<Button>(window, "DialogCancel"));
        window.Close();
    }
}
