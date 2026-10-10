using Avalonia.Controls;
using Avalonia.Headless.XUnit;
using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;
using Tik.Hub.Views;

namespace Tik.Hub.Tests;

/// <summary>
/// TM4's metadata through the real window against a real sidecar: set the project's fps and
/// frame range, see a shot and its task inherit them, override the shot's range, see the task
/// under it inherit the override while another shot keeps the project's, add a custom key from
/// Edit Subproject, have the engine refuse a bad value inline, then reset the shot so it
/// inherits again. Every step goes through the controls and is checked in the records.
/// </summary>
[Collection(Ui.Collection)]
public sealed class MetadataUiTests
{
    /// <summary>The editor row (key, value box, Override/Reset) for <paramref name="key"/>.</summary>
    private static Grid Row(MainWindow window, string key) =>
        Ui.All<Grid>(window).SingleOrDefault(g => g.DataContext is MetadataRowViewModel r && r.Key == key && g.Children.OfType<TextBox>().Any())
        ?? throw new InvalidOperationException($"no metadata row “{key}”");

    private static Button Chip(MainWindow window, string text) =>
        Ui.All<Button>(window).FirstOrDefault(b => b.Content is TextBlock t && t.Text == text)
        ?? throw new InvalidOperationException($"no chip “{text}”");

    private static string Value(MainWindow window, string key) => Ui.Named<TextBox>(Row(window, key), "MetadataValue").Text ?? "";

    private static string Origin(MainWindow window, string key) => Ui.Named<TextBlock>(Row(window, key), "MetadataOrigin").Text ?? "";

    /// <summary>key -> (text, overridden, source label) as the sidecar resolves it.</summary>
    private static async Task<Dictionary<string, (string Text, bool Overridden, string From)>> Resolved(SidecarHubApi api, string id) =>
        (await api.MetadataAsync(id)).Items.ToDictionary(i => i.Key, i => (i.Text, i.Overridden, i.Source.Label));

    /// <summary>The summary beside the tree, as shown: key -> (value, origin).</summary>
    private static Dictionary<string, (string Text, string Origin)> Summary(MainWindow window) =>
        Ui.All<Grid>(Ui.Named<ItemsControl>(window, "SelectionMetadataRows"))
            .Where(g => g.DataContext is MetadataSummaryRow)
            .Select(g => g.Children.OfType<TextBlock>().Select(t => t.Text ?? "").ToList())
            .ToDictionary(t => t[0], t => (t[1], t[2]));

    [AvaloniaFact]
    public async Task Metadata_is_set_inherited_overridden_and_reset_through_the_window()
    {
        if (Engine.Python is null)
        {
            Console.WriteLine($"skipped: {Engine.WhyMissing}");
            return;
        }
        using var tmp = new TempDir();
        var root = tmp.Sub("demo");
        Engine.Tik("init", root, "--name", "Demo", "--user", "arda");
        Engine.Tik("create", "subproject", root, "Sequences/SEQ010/SH0010", "--type", "shot", "--user", "arda");
        Engine.Tik("create", "subproject", root, "Sequences/SEQ010/SH0020", "--type", "shot", "--user", "arda");
        Engine.Tik("create", "task", root, "Sequences/SEQ010/SH0010/anim", "--categories", "Animation", "--user", "arda");
        await using var api = new SidecarHubApi(Engine.Options(tmp.Sub("run")));
        await using var vm = new MainWindowViewModel(api, HubSettings.Load(tmp.Sub("hub.json")), start: _ => { });
        var window = new MainWindow(vm) { Width = 1440, Height = 880 };
        window.Show();
        Ui.State = () => $"dialog: {vm.Dialog?.GetType().Name} “{vm.Dialog?.Error}”; hub error: “{vm.Error}”; status: “{vm.Status}”; "
            + $"summary: {string.Join(", ", vm.SelectionMetadata.Select(r => $"{r.Key}={r.Text} ({r.Origin})"))}";
        Assert.True(await vm.OpenProjectAsync(root), vm.Error);
        Ui.Pump();
        var projectId = vm.ProjectItem!.Id;
        var nodes = await api.TreeAsync();
        string Id(string label) => nodes.Single(n => n.Label == label).Id;

        // 1. Right-click the tree's empty space > Project Metadata…: nothing set yet; add fps,
        //    start_frame and end_frame from TM4's chips and type the project's values.
        Ui.OpenContextMenu(window, Ui.Named<TreeView>(window, "Tree"));
        Assert.Equal(["New Subproject", "New Task", "-", "Project Metadata…", "Project Settings…", "Publish Workflows…", "Show Deleted"], Ui.MenuHeaders(window));
        Ui.ClickMenu(window, "Project Metadata…");
        var dialog = Assert.IsType<MetadataDialogViewModel>(vm.Dialog);
        await dialog.Loading;
        Ui.Pump();
        Assert.Equal("Project Metadata", Ui.Named<TextBlock>(window, "DialogTitle").Text);
        Assert.Contains(Ui.All<TextBlock>(window), t => t.Text == "Nothing is set here or above yet. Add a key below.");
        Ui.Click(Chip(window, "+ fps"));
        Ui.Click(Chip(window, "+ start_frame"));
        Ui.Click(Chip(window, "+ end_frame"));
        Assert.Equal(("24", "1001", "1100"), (Value(window, "fps"), Value(window, "start_frame"), Value(window, "end_frame")));
        Ui.Type(Ui.Named<TextBox>(Row(window, "fps"), "MetadataValue"), "25");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && dialog.LastSubmit.IsCompleted, "the project metadata saved");
        Assert.StartsWith("Metadata of Demo: ", vm.Status);
        var project = await Resolved(api, projectId);
        Assert.Equal(("25", true, "Demo"), project["fps"]);
        Assert.Equal(("1100", true, "Demo"), project["end_frame"]);

        // 2. Open the branches and click SH0010: the panel beside the tree shows what it inherits, and from where.
        await Ui.Until(() =>
        {
            foreach (var branch in vm.Tree.Items.Values) // a live refresh may rebuild the tree meanwhile
                branch.IsExpanded = true;
            return Ui.HasRow(window, "SH0010") && Ui.HasRow(window, "anim");
        }, "the branches open");
        Ui.Click(Ui.Row(window, "SH0010"));
        await vm.LastMetadataLoad;
        await Ui.Until(() => Ui.All<ItemsControl>(window).Any(c => c.Name == "SelectionMetadataRows") && Summary(window).Count == 3, "SH0010's metadata");
        Assert.Equal(("25", "from Demo"), Summary(window)["fps"]);

        // 3. Right-click SH0010 > Edit Metadata…: inherited values are greyed (disabled) with
        //    their source; override the range's end. A bad value is refused in the dialog.
        Ui.ContextMenu(window, Ui.Row(window, "SH0010"), "Edit Metadata…");
        dialog = Assert.IsType<MetadataDialogViewModel>(vm.Dialog);
        await dialog.Loading;
        Ui.Pump();
        Assert.Equal("Edit Metadata: SH0010", Ui.Named<TextBlock>(window, "DialogTitle").Text);
        Assert.Equal(["fps", "start_frame", "end_frame"], dialog.Editor.Rows.Select(r => r.Key)); // TM4's order
        Assert.False(Ui.Named<TextBox>(Row(window, "end_frame"), "MetadataValue").IsEnabled);
        Assert.Equal(("1100", "Inherited from Demo"), (Value(window, "end_frame"), Origin(window, "end_frame")));
        Ui.Shoot(window, "16-metadata-inherited");
        Ui.Click(Ui.Named<Button>(Row(window, "end_frame"), "MetadataOverride"));
        Ui.Type(Ui.Named<TextBox>(Row(window, "end_frame"), "MetadataValue"), "1050");
        Ui.Click(Ui.Named<Button>(Row(window, "start_frame"), "MetadataOverride"));
        Ui.Type(Ui.Named<TextBox>(Row(window, "start_frame"), "MetadataValue"), "soon");
        Assert.Equal("will override", dialog.Editor.Rows.Single(r => r.Key == "end_frame").State);
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => dialog.Error.Length > 0, "the engine's refusal");
        Assert.Same(dialog, vm.Dialog);
        Assert.Contains("start_frame must be a whole number", Ui.Named<TextBlock>(window, "DialogError").Text);
        Ui.Click(Ui.Named<Button>(Row(window, "start_frame"), "MetadataReset")); // back to the project's 1001
        Assert.Equal("1001", Value(window, "start_frame"));
        Ui.Shoot(window, "17-metadata-override");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && dialog.LastSubmit.IsCompleted, "SH0010's override saved");
        var shot = await Resolved(api, Id("SH0010"));
        Assert.Equal(("1050", true, "SH0010"), shot["end_frame"]);
        Assert.Equal(("1001", false, "Demo"), shot["start_frame"]);
        var item = (await api.MetadataAsync(Id("SH0010"))).Items.Single(i => i.Key == "end_frame");
        Assert.Equal(("1100", "Demo"), (item.InheritedText, item.InheritedFrom?.Label));

        // 4. The task under the shot inherits the override; the other shot keeps the project's.
        Assert.Equal(("1050", false, "SH0010"), (await Resolved(api, Id("anim")))["end_frame"]);
        Assert.Equal(("1100", false, "Demo"), (await Resolved(api, Id("SH0020")))["end_frame"]);
        Ui.Click(Ui.Row(window, "anim"));
        await Ui.Until(() => Summary(window).TryGetValue("end_frame", out var s) && s == ("1050", "from SH0010"), "anim inherits SH0010's end_frame");
        Assert.Equal(("25", "from Demo"), Summary(window)["fps"]);
        Ui.Shoot(window, "18-metadata-child-inherits");

        // 5. Edit Subproject has the same editor: add a custom key with a value.
        Ui.ContextMenu(window, Ui.Row(window, "SH0010"), "Edit Subproject…");
        var edit = Assert.IsType<SubprojectDialogViewModel>(vm.Dialog);
        await edit.MetadataLoading;
        Ui.Pump();
        Assert.Contains(Ui.All<TextBlock>(window), t => t.Text == "METADATA");
        Assert.Equal("1050", Value(window, "end_frame"));
        Ui.Type(Ui.Named<TextBox>(window, "NewMetadataKey"), "look");
        Ui.Type(Ui.Named<TextBox>(window, "NewMetadataValue"), "night");
        Ui.Click(Ui.Named<Button>(window, "AddMetadataButton"));
        Assert.Equal(("night", "new"), (Value(window, "look"), edit.Metadata!.Rows.Single(r => r.Key == "look").State));
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && edit.LastSubmit.IsCompleted, "Edit Subproject saved");
        Assert.Equal("Subproject SH0010: look = night", vm.Status);
        Assert.Equal(("night", true, "SH0010"), (await Resolved(api, Id("SH0010")))["look"]);

        // 6. Someone else sets the sequence's fps (tik metadata); a refresh shows it below.
        Ui.Click(Ui.Row(window, "anim"));
        await vm.LastMetadataLoad;
        Engine.Tik("metadata", "set", root, "Sequences/SEQ010", "fps", "30", "--user", "arda");
        await vm.RefreshCommand.ExecuteAsync(null);
        Assert.Equal("anim", vm.SelectedTreeItem?.Label);
        await Ui.Until(() => Summary(window).TryGetValue("fps", out var s) && s == ("30", "from SEQ010"), "anim inherits SEQ010's fps");

        // 7. Reset SH0010's end_frame and remove its custom key: it inherits the project's again.
        Ui.ContextMenu(window, Ui.Row(window, "SH0010"), "Edit Metadata…");
        dialog = Assert.IsType<MetadataDialogViewModel>(vm.Dialog);
        await dialog.Loading;
        Ui.Pump();
        Assert.Equal("Set here; overrides 1100 from Demo", Origin(window, "end_frame"));
        Ui.Click(Ui.Named<Button>(Row(window, "end_frame"), "MetadataReset"));
        Assert.Equal(("1100", "will reset"), (Value(window, "end_frame"), dialog.Editor.Rows.Single(r => r.Key == "end_frame").State));
        Assert.Equal("Remove", Ui.Named<Button>(Row(window, "look"), "MetadataReset").Content);
        Ui.Click(Ui.Named<Button>(Row(window, "look"), "MetadataReset"));
        Ui.Shoot(window, "19-metadata-reset");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && dialog.LastSubmit.IsCompleted, "the reset saved");
        shot = await Resolved(api, Id("SH0010"));
        Assert.Equal(("1100", false, "Demo"), shot["end_frame"]);
        Assert.False(shot.ContainsKey("look"));
        Assert.Equal(("1100", false, "Demo"), (await Resolved(api, Id("anim")))["end_frame"]);
        await Ui.Until(() => Summary(window).TryGetValue("end_frame", out var s) && s == ("1100", "from Demo"), "SH0010 inherits again");

        // Every change is an annotation (records are write-once): end_frame on SH0010 was set to
        // 1050, then unset by a null that supersedes it.
        var history = await api.Connection!.Client.CallAsync<System.Text.Json.JsonElement>(
            "annotations.list", new { handle = api.Handle, targetId = Id("SH0010"), field = "metadata.end_frame" });
        var values = history.GetProperty("records").EnumerateArray().Select(r => r.GetProperty("body").GetProperty("value").ToString()).Order().ToList();
        Assert.Equal(["", "1050"], values);
        await vm.LastMetadataLoad;
        window.Close();
    }
}
