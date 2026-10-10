using System.Text.Json;
using Avalonia.Controls;
using Avalonia.Headless.XUnit;
using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;
using Tik.Hub.Views;

namespace Tik.Hub.Tests;

/// <summary>
/// Publish workflows through the real window and a real sidecar, on the sample project with
/// three workflow files (one ready, one with a warning, one with an error): Project Settings >
/// Publish Workflows lists them with their steps in plain words and the check's problems; a
/// shot shows the workflow it selects; a category whose task inherits a missing workflow shows
/// why a publish would fail, gets its own choice (written into its task's publish_workflow,
/// keeping the other categories' choice) and is reset to inherited; a task lists what each of
/// its categories uses; and a publish version shows the workflow that made it.
/// </summary>
[Collection(Ui.Collection)]
public sealed class WorkflowUiTests
{
    private static Control RowById(MainWindow window, string id) =>
        Ui.All<TreeViewItem>(window)
            .Where(t => (t.DataContext as TreeItemViewModel)?.Id == id)
            .Select(t => (Control)Ui.All<TextBlock>(t).First(b => b.Text == ((TreeItemViewModel)t.DataContext!).Label))
            .FirstOrDefault()
        ?? throw new InvalidOperationException($"no tree row {id}");

    private static WorkflowCardViewModel Card(PublishWorkflowsDialogViewModel dialog, string name) =>
        dialog.Workflows.Single(c => c.Name == name);

    private static Button Chip(MainWindow window, string text) =>
        Ui.All<Button>(Ui.Named<ItemsControl>(window, "WorkflowChoices")).FirstOrDefault(b => b.Content is TextBlock t && t.Text == text)
        ?? throw new InvalidOperationException($"no workflow chip “{text}”");

    private static string Text(MainWindow window, string name) => Ui.Named<TextBlock>(window, name).Text ?? "";

    /// <summary>The texts of the warning boxes shown in the dialog, in order.</summary>
    private static List<string> ProblemsShown(MainWindow window) =>
        Ui.All<Border>(window).Where(b => b.Name == "WorkflowProblem")
            .Select(b => (b.Child as TextBlock)?.Text ?? "").ToList();

    private static async Task<PublishWorkflowsDialogViewModel> OpenFromMenu(MainWindow window, MainWindowViewModel vm, Control row)
    {
        row.BringIntoView(); // the expanded tree is taller than the window
        Ui.Pump();
        Ui.ContextMenu(window, row, "Publish Workflow…");
        var dialog = Assert.IsType<PublishWorkflowsDialogViewModel>(vm.Dialog);
        await dialog.Loading;
        Ui.Pump();
        return dialog;
    }

    private static async Task Close(MainWindow window, MainWindowViewModel vm)
    {
        Ui.Click(Ui.Named<Button>(window, "DialogCancel"));
        await Ui.Until(() => vm.Dialog is null, "the dialog closed");
    }

    [AvaloniaFact]
    public async Task Workflows_are_listed_selected_changed_reset_and_recorded_through_the_window()
    {
        if (Engine.Python is null)
        {
            Console.WriteLine($"skipped: {Engine.WhyMissing}");
            return;
        }
        using var tmp = new TempDir();
        var root = tmp.Sub("demo_show");
        Engine.BuildSample(root);
        var sample = Engine.SampleWorkflows(root);
        var animHash = sample.GetProperty("hash").GetString()!;
        var madeById = sample.GetProperty("publish_version_id").GetString()!;
        // SH0020 selects a workflow nobody wrote yet: its publishes would fail.
        Engine.Tik("metadata", "set", root, "Sequences/SEQ010/SH0020", "publish_workflow", "layout", "--user", "arda");

        await using var api = new SidecarHubApi(Engine.Options(tmp.Sub("run")));
        var revealed = new List<string>();
        await using var vm = new MainWindowViewModel(api, HubSettings.Load(tmp.Sub("hub.json")),
            start: p => revealed.Add(string.Join(" ", p.ArgumentList)));
        var window = new MainWindow(vm) { Width = 1440, Height = 880 };
        window.Show();
        Ui.State = () => $"dialog: {vm.Dialog?.GetType().Name} “{vm.Dialog?.Error}”; hub error: “{vm.Error}”; status: “{vm.Status}”";
        Assert.True(await vm.OpenProjectAsync(root), vm.Error);
        Ui.Pump();
        var nodes = await api.TreeAsync();
        string Under(string label, string parentLabel, string grandLabel) =>
            nodes.Single(n => n.Label == label
                && nodes.Single(p => p.Id == n.ParentId) is var parent && parent.Label == parentLabel
                && nodes.Single(g => g.Id == parent.ParentId).Label == grandLabel).Id;
        var sh20Animation = Under("Animation", "anim", "SH0020");
        var sh20Layout = Under("Layout", "anim", "SH0020");
        var sh20Anim = nodes.Single(n => n.Id == nodes.Single(c => c.Id == sh20Animation).ParentId).Id;

        // 1. Project Settings > Publish Workflows: every file, its steps in plain words, problems.
        Ui.Click(Ui.Named<Button>(window, "ProjectSettingsButton"));
        var settings = Assert.IsType<ProjectSettingsDialogViewModel>(vm.Dialog);
        await settings.Loading;
        Ui.Pump();
        Ui.Named<Button>(window, "ShowWorkflowsButton").BringIntoView();
        Ui.Click(Ui.Named<Button>(window, "ShowWorkflowsButton"));
        var dialog = Assert.IsType<PublishWorkflowsDialogViewModel>(vm.Dialog);
        await dialog.Loading;
        Ui.Pump();
        Assert.Equal("Publish Workflows", Text(window, "DialogTitle"));
        Assert.Equal("", dialog.Error);
        Assert.StartsWith("3 workflow files in ", Text(window, "WorkflowsSummary"));
        Assert.EndsWith("Where nothing selects a workflow, publishes use the built-in default.", Text(window, "WorkflowsSummary"));
        Assert.Equal("Checked 3 workflows: 1 error, 1 warning.", Text(window, "WorkflowsChecked"));
        Assert.Equal(["anim", "lookdev", "model", "default"], dialog.Workflows.Select(c => c.Name));
        Assert.Equal("Publishes in this project use the built-in default (every scene validator, then every extractor, then every package validator, as publishes ran before workflows).",
            Text(window, "WorkflowUses"));
        var anim = Card(dialog, "anim");
        Assert.Equal(("Animation publish", "ready"), (anim.Title, anim.StatusText));
        Assert.Equal($"version 3  ·  for Maya  ·  hash {animHash[7..19]}", anim.Subtitle);
        Assert.Equal(["ngons", "frame_range", "source", "alembic", "abc_check", "turntable", "playblast"], anim.Steps.Select(s => s.Id));
        var steps = anim.Steps.ToDictionary(s => s.Id);
        Assert.Equal(("validator", "runs first"), (steps["ngons"].Kind, steps["ngons"].Order));
        Assert.Equal((false, "runs after ngons"), (steps["frame_range"].IsExplicitKind, steps["frame_range"].Order)); // kind from the plugin
        Assert.Equal("only when the category is “Animation”", steps["alembic"].Condition);
        Assert.Equal("settings {\"sub_steps\":2}", steps["alembic"].Settings);
        Assert.Equal("needs cache", steps["abc_check"].Roles);
        Assert.Equal("only when metadata mode is “turntable”", steps["turntable"].Condition);
        Assert.Equal("runs after frame_range only, not the step above", steps["playblast"].Order);
        Assert.True(steps["playblast"].IsBranch);
        Assert.Contains(Ui.All<TextBlock>(window), t => t.Text == "runs after frame_range only, not the step above");
        Assert.Equal(("1 warning", "plugin fbx"), (Card(dialog, "model").StatusText, Card(dialog, "model").Steps[2].PluginText));
        Assert.Equal("only when metadata export_fbx is not false", Card(dialog, "model").Steps[2].Condition);
        Assert.Equal("1 error: publishes using it stop", Card(dialog, "lookdev").StatusText);
        Assert.Equal(
            [
                "Error: Requires 'textures', but no step it runs after produces it.",
                "Warning: Not in canonical formatting; `tik workflow format` rewrites it.",
            ],
            ProblemsShown(window));
        Assert.True(Card(dialog, "default").IsBuiltin);
        Assert.Equal("Used by Demo Show", Card(dialog, "default").Usage);
        Ui.Shoot(window, "70-workflows-project");
        Ui.All<Border>(window).First(b => b.Name == "WorkflowProblem").BringIntoView();
        Ui.Shoot(window, "70b-workflows-problems");
        Ui.Named<Button>(window, "WorkflowsRevealFolder").BringIntoView();
        Ui.Click(Ui.Named<Button>(window, "WorkflowsRevealFolder"));
        Assert.Contains(revealed, r => r.Contains(Path.Combine(".tik", "workflows")));
        await Close(window, vm);

        // 2. The shot SH0010 selects anim itself.
        await Ui.Until(() =>
        {
            foreach (var branch in vm.Tree.Items.Values)
                branch.IsExpanded = true;
            return Ui.HasRow(window, "SH0010") && Ui.All<TreeViewItem>(window).Any(t => (t.DataContext as TreeItemViewModel)?.Id == sh20Animation);
        }, "the branches open");
        dialog = await OpenFromMenu(window, vm, Ui.Row(window, "SH0010"));
        Assert.Equal("WHICH WORKFLOW SH0010 USES", dialog.SelectionTitle);
        Assert.Equal("Publishes under SH0010 use “anim” (Animation publish).", Text(window, "WorkflowUses"));
        Assert.Equal("Set here (publish_workflow).", Text(window, "WorkflowReason"));
        Assert.Contains("selected", Chip(window, "anim").Classes);
        Assert.True(Ui.Named<Button>(window, "WorkflowReset").IsEffectivelyEnabled);
        Assert.Equal("Used by SH0010", Card(dialog, "anim").Usage);
        Ui.Shoot(window, "71-workflows-shot");
        await Close(window, vm);

        // 3. SH0020's Animation inherits the missing "layout": the view says a publish would
        //    fail and why. Give Animation its own workflow: written on its task, keeping
        //    "layout" for the task's other categories.
        dialog = await OpenFromMenu(window, vm, RowById(window, sh20Animation));
        Assert.Equal("WHICH WORKFLOW ANIMATION PUBLISHES USE", dialog.SelectionTitle);
        Assert.Equal("Publishes in Animation would fail.", Text(window, "WorkflowUses"));
        var problem = Ui.Named<Border>(window, "WorkflowSelectionProblem");
        Assert.Contains(Ui.All<TextBlock>(problem), t => (t.Text ?? "").StartsWith("workflow 'layout' is selected (publish_workflow is 'layout') but ", StringComparison.Ordinal));
        Assert.Equal("publish_workflow inherited by anim from SH0020: “layout”.", Text(window, "WorkflowReason"));
        Assert.False(Ui.Named<Button>(window, "WorkflowReset").IsEffectivelyEnabled);
        Assert.Equal("Close", Ui.Named<Button>(window, "DialogSubmit").Content);
        Ui.Click(Chip(window, "anim"));
        Assert.Equal("Save writes publish_workflow on anim: Animation → anim, every other category → layout.", Text(window, "WorkflowPending"));
        Assert.Equal("Save", Ui.Named<Button>(window, "DialogSubmit").Content);
        Ui.Shoot(window, "72-workflows-category-choose");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && dialog.LastSubmit.IsCompleted, "the choice saved");
        Assert.Equal("Publish workflow of Animation: anim", vm.Status);
        var selected = await api.SelectedWorkflowAsync(sh20Animation);
        Assert.Equal(("anim", "publish_workflow names it for Animation"), (selected.Name, selected.Reason));
        var still = await Assert.ThrowsAsync<SidecarRpcException>(() => api.SelectedWorkflowAsync(sh20Layout));
        Assert.Equal((-32018, "WorkflowError"), (still.Code, still.Type)); // Layout keeps "layout"
        var own = (await api.MetadataAsync(sh20Anim)).Items.Single(i => i.Key == "publish_workflow");
        Assert.True(own.Overridden);
        Assert.Equal("""{"*":"layout","Animation":"anim"}""", JsonSerializer.Serialize(own.Value));

        // 4. Reopen: Animation now uses anim; reset it, and the task inherits "layout" again.
        dialog = await OpenFromMenu(window, vm, RowById(window, sh20Animation));
        Assert.Equal("Publishes in Animation use “anim” (Animation publish).", Text(window, "WorkflowUses"));
        Assert.Equal("publish_workflow on the task anim: Animation → anim, every other category → layout.", Text(window, "WorkflowReason"));
        Assert.False(dialog.HasSelectionProblem);
        Ui.Click(Ui.Named<Button>(window, "WorkflowReset"));
        Assert.Equal("Save takes Animation out of anim's publish_workflow; it follows the other categories again.", Text(window, "WorkflowPending"));
        Ui.Shoot(window, "73-workflows-category-reset");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && dialog.LastSubmit.IsCompleted, "the reset saved");
        Assert.Equal("Publish workflow of Animation reset: it follows anim again", vm.Status);
        own = (await api.MetadataAsync(sh20Anim)).Items.Single(i => i.Key == "publish_workflow");
        Assert.False(own.Overridden); // unset: the task inherits SH0020's again
        Assert.Equal("SH0020", own.Source.Label);
        await Assert.ThrowsAsync<SidecarRpcException>(() => api.SelectedWorkflowAsync(sh20Animation));

        // 5. Hero's model task picks by category: each category says what it uses.
        dialog = await OpenFromMenu(window, vm, RowById(window, nodes.Single(n => n.Kind == "task" && n.Label == "model"
            && nodes.Single(p => p.Id == n.ParentId).Label == "Hero").Id));
        Assert.Equal("Publishes under model pick a workflow by category: Model → model, every other category → default.", Text(window, "WorkflowUses"));
        Assert.Equal([("Model", "model"), ("LookDev", "default (built in)")], dialog.CategoryRows.Select(r => (r.Category, r.Workflow)));
        await Close(window, vm);

        // 6. A publish version made by the anim workflow says so, step by step.
        var sh10Animation = RowById(window, Under("Animation", "anim", "SH0010"));
        sh10Animation.BringIntoView();
        Ui.Pump();
        Ui.Click(sh10Animation);
        await vm.LastLoad;
        Ui.Click(Ui.All<TabItem>(window).Single(t => t.Header as string == "Publish"));
        await Ui.Until(() => Ui.Items<WorkViewModel>(window, "PublishWorksList").Count > 0, "the publish works");
        Ui.Click(Ui.Item<WorkViewModel>(window, "PublishWorksList", w => w.Label == "anim_Animation_main"));
        await Ui.Until(() => Ui.Items<PublishVersionViewModel>(window, "PublishVersionsList").Count == 2, "two publish versions");
        Ui.Click(Ui.Item<PublishVersionViewModel>(window, "PublishVersionsList", p => p.Number == 1));
        await Ui.Until(() => vm.SelectedPublishVersion?.Number == 1, "v001 selected");
        Assert.Contains(Ui.All<TextBlock>(window), t => t.Text == "No workflow recorded: published before workflows, or without the plugin runner.");
        Ui.Click(Ui.Item<PublishVersionViewModel>(window, "PublishVersionsList", p => p.Id == madeById));
        await Ui.Until(() => vm.SelectedPublishVersion?.Id == madeById, "v002 selected");
        Assert.Equal("anim", Text(window, "PublishWorkflowName"));
        Assert.Equal($"version 3  ·  hash {animHash[7..19]}", Text(window, "PublishWorkflowMeta"));
        var made = vm.SelectedPublishVersion!.Workflow!;
        Assert.Equal(
            [
                ("ngons", "ngons 2", "ran"), ("frame_range", "frame_range 1.4", "warning"), ("source", "source 3", "ran"),
                ("alembic", "alembic 2", "ran"), ("abc_check", "abc_check 1", "ran"), ("turntable", "turntable 1", "skipped"),
                ("playblast", "playblast 1", "ran"),
            ],
            made.Steps.Select(s => (s.Id, s.PluginText, s.StateText)));
        Assert.Equal(7, Ui.All<Grid>(Ui.Named<ItemsControl>(window, "PublishWorkflowSteps")).Count(g => g.DataContext is ProvenanceStepViewModel));
        Ui.Named<StackPanel>(window, "PublishWorkflow").BringIntoView();
        Ui.Shoot(window, "74-publish-version-workflow");
        window.Close();
    }
}
