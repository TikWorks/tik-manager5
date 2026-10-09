using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;

namespace Tik.Hub.Tests;

/// <summary>The metadata editor over the in-memory fake (fast; no window).</summary>
public sealed class MetadataViewModelTests
{
    private static async Task<(FakeHubApi Api, MainWindowViewModel Vm, TreeNode Project, TreeNode Shot)> Open()
    {
        var api = new FakeHubApi();
        var project = Make.Node("project", null, "Demo");
        var shot = Make.Node("subproject", project.Id, "SH010", "shot");
        api.Nodes.AddRange([project, shot, Make.Node("task", shot.Id, "anim")]);
        api.Metadata[project.Id] = new() { ["fps"] = "25", ["end_frame"] = "1100" };
        var vm = new MainWindowViewModel(api, new HubSettings(), start: _ => { });
        Assert.True(await vm.OpenProjectAsync("/jobs/demo"));
        return (api, vm, project, shot);
    }

    private static TreeItemViewModel Item(MainWindowViewModel vm, string label) => vm.Tree.Items.Values.Single(i => i.Label == label);

    [Fact]
    public async Task Override_reset_and_add_keys_write_one_annotation_each()
    {
        var (api, vm, _, shot) = await Open();
        vm.EditMetadataCommand.Execute(Item(vm, "SH010"));
        var dialog = Assert.IsType<MetadataDialogViewModel>(vm.Dialog);
        await dialog.Loading;
        var rows = dialog.Editor.Rows;
        Assert.Equal(["end_frame", "fps"], rows.Select(r => r.Key));
        Assert.All(rows, r => Assert.True(r.IsInherited));
        Assert.Equal("Inherited from Demo", rows[0].Origin);
        Assert.Equal(["start_frame"], dialog.Editor.Presets); // fps and end_frame are already listed

        // Override end_frame: it starts from the inherited value.
        var end = rows.Single(r => r.Key == "end_frame");
        end.OverrideCommand.Execute(null);
        Assert.Equal(("1100", "will override"), (end.Text, end.State));
        end.Text = "1050";
        dialog.Editor.AddKeyCommand.Execute("start_frame"); // a chip: TM4's default value
        Assert.Equal("1001", rows.Single(r => r.Key == "start_frame").Text);
        dialog.Editor.NewKey = "look";
        dialog.Editor.NewValue = "night";
        dialog.Editor.AddKeyCommand.Execute(null);
        Assert.Equal(["new", "new"], rows.Where(r => r.IsNew).Select(r => r.State));
        await dialog.SubmitCommand.ExecuteAsync(null);
        await dialog.LastSubmit;
        Assert.Null(vm.Dialog);
        Assert.Equal(new Dictionary<string, string> { ["end_frame"] = "1050", ["start_frame"] = "1001", ["look"] = "night" }, api.Metadata[shot.Id]);
        Assert.Contains("end_frame = 1050", vm.Status);

        // The panel beside the tree shows what the shot sees, and where from.
        await vm.LastMetadataLoad;
        Assert.True(vm.ShowSelectionMetadata);
        var summary = vm.SelectionMetadata.ToDictionary(r => r.Key);
        Assert.Equal(("1050", true), (summary["end_frame"].Text, summary["end_frame"].IsOverridden));
        Assert.Equal("set here · overrides 1100", summary["end_frame"].Origin);
        Assert.Equal("from Demo", summary["fps"].Origin);

        // Reset end_frame and remove the custom key: unset annotations.
        vm.EditMetadataCommand.Execute(Item(vm, "SH010"));
        dialog = Assert.IsType<MetadataDialogViewModel>(vm.Dialog);
        await dialog.Loading;
        end = dialog.Editor.Rows.Single(r => r.Key == "end_frame");
        Assert.Equal(("1050", "Set here; overrides 1100 from Demo", "Reset"), (end.Text, end.Origin, end.ResetText));
        dialog.Editor.ResetCommand.Execute(end);
        Assert.Equal(("1100", "will reset"), (end.Text, end.State));
        var look = dialog.Editor.Rows.Single(r => r.Key == "look");
        Assert.Equal("Remove", look.ResetText);
        dialog.Editor.ResetCommand.Execute(look);
        await dialog.SubmitCommand.ExecuteAsync(null);
        await dialog.LastSubmit;
        Assert.Equal(new Dictionary<string, string> { ["start_frame"] = "1001" }, api.Metadata[shot.Id]);
        Assert.Contains("metadata.unset end_frame", api.Calls);
        Assert.Contains("metadata.unset look", api.Calls);
    }

    [Fact]
    public async Task Engine_refusals_stay_in_the_dialog_and_retries_do_not_repeat_writes()
    {
        var (api, vm, project, _) = await Open();
        vm.EditMetadataCommand.Execute(null); // nothing selected: the project
        var dialog = Assert.IsType<MetadataDialogViewModel>(vm.Dialog);
        Assert.Equal("Project Metadata", dialog.Title);
        await dialog.Loading;
        dialog.Editor.Rows.Single(r => r.Key == "fps").Text = "24";
        dialog.Editor.AddKeyCommand.Execute("start_frame");
        dialog.Editor.Rows.Single(r => r.Key == "start_frame").Text = "soon";
        await dialog.SubmitCommand.ExecuteAsync(null);
        await dialog.LastSubmit;
        Assert.Same(dialog, vm.Dialog);
        Assert.Equal("start_frame must be a whole number, not 'soon'", dialog.Error);
        dialog.Editor.Rows.Single(r => r.Key == "start_frame").Text = "990";
        await dialog.SubmitCommand.ExecuteAsync(null);
        await dialog.LastSubmit;
        Assert.Null(vm.Dialog);
        Assert.Single(api.Calls, c => c == "metadata.set fps=24");
        Assert.Equal("990", api.Metadata[project.Id]["start_frame"]);
    }

    [Fact]
    public async Task Edit_subproject_edits_its_metadata_too()
    {
        var (api, vm, _, shot) = await Open();
        vm.EditCommand.Execute(Item(vm, "SH010"));
        var dialog = Assert.IsType<SubprojectDialogViewModel>(vm.Dialog);
        await dialog.MetadataLoading;
        Assert.True(dialog.HasMetadata);
        dialog.Metadata!.Rows.Single(r => r.Key == "fps").OverrideCommand.Execute(null);
        dialog.Metadata.Rows.Single(r => r.Key == "fps").Text = "30";
        await dialog.SubmitCommand.ExecuteAsync(null);
        await dialog.LastSubmit;
        Assert.Equal("30", api.Metadata[shot.Id]["fps"]);
        Assert.Equal("Subproject SH010: fps = 30", vm.Status);
    }
}
