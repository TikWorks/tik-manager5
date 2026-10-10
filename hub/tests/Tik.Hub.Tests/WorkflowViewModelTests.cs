using System.Text.Json;
using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;

namespace Tik.Hub.Tests;

/// <summary>The Publish Workflows view over the in-memory fake: wording, and the category choice's arithmetic.</summary>
public sealed class WorkflowViewModelTests
{
    private static JsonElement Json(string text) => JsonDocument.Parse(text).RootElement.Clone();

    private static (WorkflowDocument, WorkflowCheck) File(string name, string json, params WorkflowProblem[] problems) =>
        (new WorkflowDocument(name, false, $"/jobs/demo/.tik/workflows/{name}.json", Json(json), "sha256:0123456789abcdef", default, [.. problems]),
         new WorkflowCheck(!problems.Any(p => p.IsError), "sha256:0123456789abcdef", [.. problems]));

    private static async Task<(FakeHubApi Api, MainWindowViewModel Vm, TreeNode Task, TreeNode Model, TreeNode Rig)> Open()
    {
        var api = new FakeHubApi();
        var project = Make.Node("project", null, "Demo");
        var hero = Make.Node("subproject", project.Id, "Hero", "character");
        var task = Make.Node("task", hero.Id, "model");
        var model = Make.Node("category", task.Id, "Model");
        var rig = Make.Node("category", task.Id, "Rig");
        api.Nodes.AddRange([project, hero, task, model, rig]);
        api.WorkflowFiles["model"] = File("model", """{"name":"model","steps":[{"id":"ngons","plugin":"ngons"},{"id":"abc","plugin":"alembic","kind":"extractor","after":[]}]}""");
        api.WorkflowFiles["rig"] = File("rig", """{"name":"rig","steps":[]}""", new WorkflowProblem("cycle", "steps a and b run after each other", "", "error"));
        var vm = new MainWindowViewModel(api, new HubSettings(), start: _ => { });
        Assert.True(await vm.OpenProjectAsync("/jobs/demo"));
        return (api, vm, task, model, rig);
    }

    private static async Task<PublishWorkflowsDialogViewModel> Show(MainWindowViewModel vm, string id)
    {
        vm.PublishWorkflowsCommand.Execute(vm.Tree.Items[id]);
        var dialog = Assert.IsType<PublishWorkflowsDialogViewModel>(vm.Dialog);
        await dialog.Loading;
        return dialog;
    }

    private static async Task Save(DialogViewModel dialog)
    {
        await dialog.SubmitCommand.ExecuteAsync(null);
        await dialog.LastSubmit;
        Assert.Equal("", dialog.Error);
    }

    [Theory]
    [InlineData("""{"context": "category", "equals": "Animation"}""", "only when the category is “Animation”")]
    [InlineData("""{"context": "dcc", "not_equals": "maya"}""", "only when the DCC is not “maya”")]
    [InlineData("""{"metadata": "fps", "equals": 25}""", "only when metadata fps is 25")]
    [InlineData("""{"setting": "Animation.enabled", "not_equals": false}""", "only when the step's setting Animation.enabled is not false")]
    public void Conditions_read_as_sentences(string when, string words) =>
        Assert.Equal(words, WorkflowWording.Condition(Json(when)));

    [Fact]
    public async Task Steps_and_problems_are_said_in_plain_words()
    {
        var (_, vm, task, _, _) = await Open();
        var dialog = await Show(vm, task.Id);
        Assert.Equal(["model", "rig", "default"], dialog.Workflows.Select(c => c.Name));
        var model = dialog.Workflows[0];
        Assert.Equal(("runs first", "starts a branch of its own: waits for no other step"), (model.Steps[0].Order, model.Steps[1].Order));
        Assert.Equal("version 1  ·  for any DCC  ·  hash 0123456789ab", model.Subtitle);
        Assert.Equal(["Error: Steps a and b run after each other."], dialog.Workflows[1].Problems.Select(p => p.Text));
        Assert.True(dialog.Workflows[2].IsBuiltin);
        Assert.Equal([("Model", "default (built in)"), ("Rig", "default (built in)")], dialog.CategoryRows.Select(r => (r.Category, r.Workflow)));
        Assert.Equal(["default", "model", "rig"], dialog.Choices.Select(c => c.Name));
    }

    [Fact]
    public async Task A_category_choice_keeps_the_other_categories_and_reset_removes_only_it()
    {
        var (api, vm, task, model, rig) = await Open();
        api.Metadata[task.Id] = new() { ["publish_workflow"] = "model" }; // one workflow for the whole task

        var dialog = await Show(vm, rig.Id);
        Assert.Equal("Publishes in Rig use “model”.", dialog.UsesText);
        Assert.False(dialog.CanReset); // the task picks for all its categories
        dialog.ChooseCommand.Execute(dialog.Choices.Single(c => c.Name == "rig"));
        Assert.Equal("Save", dialog.SubmitText);
        await Save(dialog);
        Assert.Equal("""{"*":"model","Rig":"rig"}""", api.Metadata[task.Id]["publish_workflow"]);

        dialog = await Show(vm, rig.Id);
        Assert.Contains("has errors", dialog.SelectionProblem); // rig.json does not check out
        dialog = await Show(vm, model.Id);
        dialog.ChooseCommand.Execute(dialog.Choices.Single(c => c.Name == "default"));
        await Save(dialog);
        Assert.Equal("""{"*":"model","Rig":"rig","Model":"default"}""", api.Metadata[task.Id]["publish_workflow"]);

        // Reset Rig: Model keeps its own entry, so the task keeps a value of its own.
        dialog = await Show(vm, rig.Id);
        Assert.True(dialog.CanReset);
        dialog.ResetToInheritedCommand.Execute(null);
        await Save(dialog);
        Assert.Equal("""{"*":"model","Model":"default"}""", api.Metadata[task.Id]["publish_workflow"]);
        Assert.DoesNotContain(api.Calls, c => c == "metadata.unset publish_workflow");
    }

    [Fact]
    public async Task Choosing_what_is_already_set_writes_nothing()
    {
        var (api, vm, task, _, _) = await Open();
        api.Metadata[task.Id] = new() { ["publish_workflow"] = "model" };
        var dialog = await Show(vm, task.Id);
        Assert.Equal("Publishes under model use “model”.", dialog.UsesText);
        Assert.Equal("Set here (publish_workflow).", dialog.ReasonText);
        dialog.ChooseCommand.Execute(dialog.Choices.Single(c => c.Name == "model"));
        Assert.False(dialog.HasPendingChange);
        Assert.Equal("Close", dialog.SubmitText);
        dialog.ResetToInheritedCommand.Execute(null);
        await Save(dialog);
        Assert.Contains("metadata.unset publish_workflow", api.Calls);
        Assert.False(api.Metadata[task.Id].ContainsKey("publish_workflow"));
    }

    [Fact]
    public void A_publish_version_without_a_workflow_has_no_provenance()
    {
        var plain = Make.Record("publish_version", null, new { number = 1 });
        Assert.Null(PublishProvenanceViewModel.From(plain));
        var made = Make.Record("publish_version", null, new
        {
            number = 2,
            workflow = new
            {
                name = "default", version = 1, hash = "sha256:abcdef0123456789", builtin = true,
                steps = new object[] { new { id = "ngons", kind = "validator", plugin = "ngons", version = "2", state = "ok", cached = true } },
            },
        });
        var provenance = PublishProvenanceViewModel.From(made)!;
        Assert.Equal(("Built-in default", "made from the installed plugins  ·  version 1  ·  hash abcdef012345"), (provenance.Title, provenance.Subtitle));
        Assert.Equal(("ngons 2", "reused"), (provenance.Steps[0].PluginText, provenance.Steps[0].StateText));
    }
}
