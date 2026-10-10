using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;

namespace Tik.Hub.Tests;

/// <summary>The structure-editing view models over the in-memory fake (fast; no window).</summary>
public sealed class StructureEditingViewModelTests
{
    private static async Task<(FakeHubApi Api, MainWindowViewModel Vm, TreeNode Project)> Open(params Func<TreeNode, TreeNode>[] under)
    {
        var api = new FakeHubApi();
        var project = Make.Node("project", null, "Demo");
        api.Nodes.Add(project);
        foreach (var make in under)
            api.Nodes.Add(make(project));
        var vm = new MainWindowViewModel(api, new HubSettings(), start: _ => { });
        Assert.True(await vm.OpenProjectAsync("/jobs/demo"));
        return (api, vm, project);
    }

    private static TreeItemViewModel Item(MainWindowViewModel vm, string label) => vm.Tree.Items.Values.Single(i => i.Label == label);

    private static async Task Submit(DialogViewModel dialog)
    {
        await dialog.SubmitCommand.ExecuteAsync(null);
        await dialog.LastSubmit;
    }

    [Fact]
    public void Tree_builder_keeps_deleted_nodes_only_when_asked()
    {
        var project = Make.Node("project", null, "Demo");
        var gone = Make.Node("subproject", project.Id, "Old", "asset", deleted: true);
        var under = Make.Node("task", gone.Id, "model");
        var tree = TreeBuilder.Build([project, gone, under], includeDeleted: true);
        var old = Assert.Single(tree.Roots);
        Assert.True(old is { IsDeleted: true, IsDimmed: true, Subtitle: "asset · deleted" });
        var model = Assert.Single(old.Children);
        Assert.True(model is { IsDeleted: false, IsDimmed: true, IsHiddenByParent: true });
        Assert.Empty(TreeBuilder.Build([project, gone, under]).Roots);
    }

    [Fact]
    public async Task Menus_follow_tm4_per_kind()
    {
        var (_, vm, project) = await Open(p => Make.Node("subproject", p.Id, "Assets", "asset"));
        Assert.Equal(["New Subproject", "New Task", "-", "Project Metadata…", "Project Settings…", "Publish Workflows…", "Show Deleted"], vm.MenuFor(null).Select(e => e.Header));
        var assets = Item(vm, "Assets");
        Assert.Equal(["New Subproject", "New Task", "-", "Edit Subproject…", "Edit Metadata…", "Publish Workflow…", "Delete Subproject…"], vm.MenuFor(assets).Select(e => e.Header));

        vm.NewTaskCommand.Execute(assets);
        var task = Assert.IsType<TaskDialogViewModel>(vm.Dialog);
        Assert.Equal("Demo  ›  Assets", task.Where);
        Assert.Equal("Model", task.Presets[0]); // an asset gets TM4's asset categories first
        task.Name = "model";
        task.AddCategoryCommand.Execute("Model");
        task.AddCategoryCommand.Execute("Rig");
        await Submit(task);
        Assert.Null(vm.Dialog);
        Assert.Equal("model", vm.SelectedTreeItem?.Label);
        Assert.Equal(["Edit Task…", "Edit Metadata…", "Publish Workflow…", "-", "Delete Task…"], vm.MenuFor(Item(vm, "model")).Select(e => e.Header));
        Assert.Equal(["Rename Category…", "Publish Workflow…", "Delete Category…"], vm.MenuFor(Item(vm, "Rig")).Select(e => e.Header));
        Assert.Equal(project.Id, vm.ProjectItem?.Id);
    }

    [Fact]
    public async Task Dialog_errors_are_inline_and_nothing_is_written()
    {
        var (api, vm, _) = await Open(p => Make.Node("subproject", p.Id, "Assets", "asset"));
        vm.NewSubprojectCommand.Execute(null);
        var dialog = Assert.IsType<SubprojectDialogViewModel>(vm.Dialog);
        foreach (var (name, error) in new[]
                 {
                     ("", "Enter a subproject name."),
                     ("  ", "Enter a subproject name."),
                     ("a:b", "A subproject name cannot contain < > : \" / \\ | ? *"),
                     ("Hero.", "A subproject name cannot end with a dot."),
                     ("ASSETS", "There is already a subproject named “Assets” here."),
                 })
        {
            dialog.Name = name;
            await Submit(dialog);
            Assert.Equal(error, dialog.Error);
            Assert.Same(dialog, vm.Dialog);
        }
        Assert.DoesNotContain(api.Calls, c => c.StartsWith("create.", StringComparison.Ordinal));
        dialog.Name = "Hero"; // typing clears the error
        Assert.Equal("", dialog.Error);

        // A refusal only the engine can make (the fake plays it) also stays in the dialog.
        api.Nodes.Add(Make.Node("subproject", vm.ProjectItem!.Id, "Hero", "asset"));
        await Submit(dialog);
        Assert.Equal("there is already a subproject named 'Hero' here", dialog.Error);
        Assert.Same(dialog, vm.Dialog);
        await dialog.CancelCommand.ExecuteAsync(null);
        Assert.Null(vm.Dialog);
    }

    [Fact]
    public async Task Editing_a_task_deletes_restores_renames_and_adds_categories()
    {
        var (api, vm, _) = await Open();
        vm.NewTaskCommand.Execute(null);
        var create = Assert.IsType<TaskDialogViewModel>(vm.Dialog);
        create.Name = "anim";
        create.AddCategoryCommand.Execute("Layout");
        create.AddCategoryCommand.Execute("Animation");
        create.AddCategoryCommand.Execute("Temp");
        Assert.Equal(["", "", ""], create.Categories.Select(c => c.State)); // a new task's rows are all new
        create.RemoveCategoryCommand.Execute(create.Categories[2]);
        Assert.Equal(["Layout", "Animation"], create.Categories.Select(c => c.Name));
        await Submit(create);

        vm.EditCommand.Execute(Item(vm, "anim"));
        var edit = Assert.IsType<TaskDialogViewModel>(vm.Dialog);
        Assert.Equal("Edit Task", edit.Title);
        edit.RemoveCategoryCommand.Execute(edit.Categories[0]);
        edit.Categories[1].Name = "Anim";
        edit.NewCategoryName = "Fx";
        edit.AddCategoryCommand.Execute(null);
        Assert.Equal(["will be deleted", "renamed", "new"], edit.Categories.Select(c => c.State));
        Assert.Equal(["Delete", "Delete", "Remove"], edit.Categories.Select(c => c.RemoveText));
        await Submit(edit);
        Assert.Equal(["Anim", "Fx"], Item(vm, "anim").Children.Select(c => c.Label));
        Assert.Equal("Task anim: deleted Layout, renamed Animation to Anim, added Fx", vm.Status);

        vm.EditCommand.Execute(Item(vm, "anim"));
        edit = Assert.IsType<TaskDialogViewModel>(vm.Dialog);
        Assert.Equal("deleted", edit.Categories[0].State);
        edit.AddCategoryCommand.Execute("layout"); // adding a deleted one's name brings it back
        Assert.Equal("will be restored", edit.Categories[0].State);
        await Submit(edit);
        Assert.Equal(["Layout", "Anim", "Fx"], Item(vm, "anim").Children.Select(c => c.Label));
        Assert.Contains(api.Calls, c => c.Contains("annotation", StringComparison.Ordinal));
    }

    [Fact]
    public async Task Delete_selects_the_parent_and_show_deleted_brings_it_back_to_restore()
    {
        var (api, vm, _) = await Open(p => Make.Node("subproject", p.Id, "Assets", "asset"));
        var assets = Item(vm, "Assets");
        vm.NewSubprojectCommand.Execute(assets);
        var sub = Assert.IsType<SubprojectDialogViewModel>(vm.Dialog);
        sub.Name = "Hero";
        await Submit(sub);
        Assert.Equal("Hero", vm.SelectedTreeItem?.Label);

        vm.DeleteCommand.Execute(null); // the toolbar: acts on the selection
        var confirm = Assert.IsType<DeleteDialogViewModel>(vm.Dialog);
        Assert.Equal("Delete the subproject “Hero”?", confirm.Question);
        Assert.Equal("The subproject disappears from the tree.", confirm.Consequence);
        await Submit(confirm);
        Assert.Equal("Assets", vm.SelectedTreeItem?.Label);
        Assert.Empty(Item(vm, "Assets").Children);

        vm.ShowDeleted = true;
        await vm.LastLoad;
        var hero = Item(vm, "Hero");
        Assert.True(hero.IsDeleted);
        Assert.False(vm.EditCommand.CanExecute(hero));
        Assert.True(vm.RestoreCommand.CanExecute(hero));
        Assert.Equal(["Restore Subproject"], vm.MenuFor(hero).Select(e => e.Header));
        await vm.RestoreCommand.ExecuteAsync(hero);
        Assert.False(Item(vm, "Hero").IsDeleted);
        Assert.Equal("Hero", vm.SelectedTreeItem?.Label);
        Assert.Equal("Restored subproject Hero", vm.Status);
        Assert.DoesNotContain(api.Nodes, n => n.Deleted);
    }
}
