using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;

namespace Tik.Hub.Tests;

/// <summary>Conflict badges and Resolve Conflict over the in-memory fake (fast; no window).</summary>
public sealed class ConflictViewModelTests
{
    [Fact]
    public void Wording_uses_the_engine_sentence_or_a_plain_fallback()
    {
        Assert.Equal("", ConflictWording.Describe(null, null));
        Assert.Equal("Two people changed its fps (metadata) at the same time.", ConflictWording.Describe(["metadata.fps"], []));
        var node = Make.Node("subproject", null, "SH0010") with { Conflicts = ["label", "status"] };
        var item = new TreeItemViewModel(node, null);
        Assert.True(item.HasConflict);
        Assert.Equal("Two people changed its name at the same time.\nTwo people changed its status at the same time.", item.ConflictText);
        Assert.EndsWith(ConflictWording.Hint, item.ConflictTip);
        Assert.False(new TreeItemViewModel(Make.Node("task", null, "anim"), null).HasConflict);
    }

    [Fact]
    public async Task A_conflicted_item_is_badged_and_resolved_with_the_chosen_value()
    {
        var api = new FakeHubApi();
        var project = Make.Node("project", null, "Demo");
        var shot = Make.Node("subproject", project.Id, "SH0010", "shot");
        api.Nodes.AddRange([project, shot, Make.Node("subproject", project.Id, "SH0020", "shot")]);
        var conflict = api.AddLabelConflict(shot.Id, "SH0011", "anil", "SH0010A", "arda");
        await using var vm = new MainWindowViewModel(api, new HubSettings(), start: _ => { });
        Assert.True(await vm.OpenProjectAsync("/jobs/demo"));

        var item = vm.Tree.Items[shot.Id];
        Assert.True(item.HasConflict);
        Assert.Equal(conflict.Text, item.ConflictText);
        Assert.False(vm.Tree.Items.Values.Single(i => i.Label == "SH0020").HasConflict);
        Assert.Equal("1 conflict needs a decision", vm.ConflictSummary);
        Assert.Equal(["Resolve Conflict…", "-", "New Subproject"], vm.MenuFor(item).Take(3).Select(e => e.Header));

        await vm.ResolveConflictCommand.ExecuteAsync(item);
        var dialog = Assert.IsType<ResolveConflictDialogViewModel>(vm.Dialog);
        Assert.Equal("the subproject “SH0011”", dialog.What);
        var choice = Assert.Single(dialog.Choices);
        Assert.Equal("NAME", choice.Heading);
        Assert.Equal(["“SH0011”", "“SH0010A”"], choice.Options.Select(o => o.Text));
        Assert.True(choice.Options[0] is { IsShown: true, IsSelected: true });
        Assert.Equal("by arda on ws2", choice.Options[1].By);
        choice.Options[1].IsSelected = true;
        choice.Options[0].IsSelected = false; // the radio group does this in the window
        await dialog.SubmitCommand.ExecuteAsync(null);
        await dialog.LastSubmit;

        Assert.Null(vm.Dialog);
        Assert.Contains("conflicts.resolve label=SH0010A", api.Calls);
        Assert.Equal("Kept “SH0010A” as the name of the subproject “SH0011”", vm.Status);
        item = vm.Tree.Items[shot.Id];
        Assert.Equal("SH0010A", item.Label);
        Assert.False(item.HasConflict);
        Assert.False(vm.HasConflicts);
        Assert.Equal(vm.Tree.Items[shot.Id], vm.SelectedTreeItem);
        Assert.Equal("New Subproject", vm.MenuFor(item)[0].Header);
    }

    [Fact]
    public async Task Resolving_what_someone_already_settled_says_so()
    {
        var api = new FakeHubApi();
        var project = Make.Node("project", null, "Demo");
        var shot = Make.Node("subproject", project.Id, "SH0010", "shot");
        api.Nodes.AddRange([project, shot]);
        api.AddLabelConflict(shot.Id, "SH0011", "anil", "SH0010A", "arda");
        await using var vm = new MainWindowViewModel(api, new HubSettings(), start: _ => { });
        Assert.True(await vm.OpenProjectAsync("/jobs/demo"));
        api.Conflicts.Clear(); // settled on another machine meanwhile
        await vm.ResolveConflictCommand.ExecuteAsync(vm.Tree.Items[shot.Id]);
        Assert.Null(vm.Dialog);
        Assert.Equal("Nothing to resolve on the subproject “SH0011”: someone settled it already", vm.Status);
    }
}
