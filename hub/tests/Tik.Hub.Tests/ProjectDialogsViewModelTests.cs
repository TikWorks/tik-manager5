using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;

namespace Tik.Hub.Tests;

/// <summary>New Project and Import TM4 Project, view models only, against the fake engine.</summary>
public sealed class ProjectDialogsViewModelTests
{
    private readonly FakeHubApi _api = new();

    private MainWindowViewModel Vm(HubSettings? settings = null) =>
        new(_api, settings ?? new HubSettings(), new DccResolver(fs: new FakeFileSystem()), _ => { });

    private NewProjectDialogViewModel NewProject(string parent = "/jobs") =>
        new(_api, parent) { CheckDelay = TimeSpan.Zero };

    [Theory]
    [InlineData("", "", "", "", null)]
    [InlineData("24", "1920x1080", "1001", "1100", null)]
    [InlineData("29.97", "2048 x 858", "-5", "", null)]
    [InlineData("fast", "", "", "", "Frame rate must be a number above 0, such as 24 or 29.97, not “fast”.")]
    [InlineData("0", "", "", "", "Frame rate must be a number above 0, such as 24 or 29.97, not “0”.")]
    [InlineData("", "1920", "", "", "Resolution must be width x height, such as 1920x1080, not “1920”.")]
    [InlineData("", "", "soon", "", "Start frame must be a whole number, such as 1001, not “soon”.")]
    [InlineData("", "", "", "1100.5", "End frame must be a whole number, such as 1100, not “1100.5”.")]
    [InlineData("", "", "1100", "1001", "The end frame (1001) comes before the start frame (1100).")]
    public void Project_settings_are_checked_in_plain_words(string fps, string resolution, string start, string end, string? expected) =>
        Assert.Equal(expected, NewProjectDialogViewModel.CheckSettings(fps, resolution, start, end));

    [Fact]
    public async Task An_empty_name_or_folder_is_refused_before_the_engine_is_asked()
    {
        var dialog = NewProject("");
        await dialog.SubmitCommand.ExecuteAsync(null);
        Assert.Equal("Enter a project name.", dialog.Error);
        dialog.Name = "Demo";
        await dialog.LastCheck;
        await dialog.SubmitCommand.ExecuteAsync(null);
        Assert.Equal("Choose the folder the project goes in.", dialog.Error);
        dialog.ParentFolder = "/jobs";
        dialog.EndFrame = "10";
        dialog.StartFrame = "20";
        await dialog.SubmitCommand.ExecuteAsync(null);
        Assert.Equal("The end frame (10) comes before the start frame (20).", dialog.Error);
        Assert.DoesNotContain(_api.Calls, c => c.StartsWith("create"));
    }

    [Fact]
    public async Task The_project_folder_shows_as_the_name_is_typed_with_the_engines_verdict()
    {
        _api.BusyFolders.Add("/jobs/Busy");
        var dialog = NewProject();
        dialog.Name = "Pilot: Ep1";
        await dialog.LastCheck;
        Assert.Equal("/jobs/Pilot_ Ep1", dialog.Folder);
        Assert.Contains("the folder is “Pilot_ Ep1”", dialog.FolderNote);
        Assert.False(dialog.HasProblem);
        dialog.Name = "Busy";
        await dialog.LastCheck;
        Assert.Equal("/jobs/Busy already exists and is not empty. Pick another name, or empty the folder.", dialog.Problem);
        Assert.False(dialog.HasFolderNote);

        // Submitting anyway: the engine refuses with the same sentence, in the dialog.
        await dialog.SubmitCommand.ExecuteAsync(null);
        Assert.Equal(dialog.Problem, dialog.Error);
        Assert.Null(dialog.Created);
    }

    [Fact]
    public async Task Creating_sends_the_settings_and_opens_the_project_and_remembers_it()
    {
        var settings = new HubSettings();
        settings.AddRecent("/jobs/old_show");
        var vm = Vm(settings);
        vm.NewProjectCommand.Execute(null);
        var dialog = Assert.IsType<NewProjectDialogViewModel>(vm.Dialog);
        Assert.Equal("/jobs", dialog.ParentFolder); // beside the last project
        dialog.CheckDelay = TimeSpan.Zero;
        dialog.Name = "My Show";
        dialog.Fps = "25";
        dialog.Resolution = "1920x1080";
        await dialog.SubmitCommand.ExecuteAsync(null);
        Assert.Equal("", dialog.Error);
        var (root, name, metadata) = Assert.Single(_api.CreatedProjects);
        Assert.Equal(("/jobs/My Show", "My Show"), (root, name));
        Assert.Equal(new Dictionary<string, string> { ["resolution"] = "1920x1080", ["fps"] = "25" }, metadata);
        Assert.Null(vm.Dialog);
        Assert.True(vm.IsProjectOpen);
        Assert.Contains("open /jobs/My Show", _api.Calls);
        Assert.Equal("/jobs/My Show", vm.RecentProjects[0]);
        Assert.Equal("Created project My Show in /jobs/My Show", vm.Status);
    }

    [Fact]
    public void The_projects_menu_offers_new_and_import()
    {
        var vm = Vm();
        Assert.Equal(["Open Another Project…", "-", "New Project…", "Import TM4 Project…"], vm.ProjectsMenu().Select(e => e.Header));
    }

    [Fact]
    public async Task A_tm4_project_opened_as_a_project_points_at_import()
    {
        using var tmp = new TempDir();
        var root = tmp.Sub("old");
        Directory.CreateDirectory(Path.Combine(root, "tikDatabase"));
        File.WriteAllText(Path.Combine(root, "tikDatabase", "project_structure.json"), "{}");
        _api.IsProject = false;
        var vm = Vm();
        Assert.False(await vm.OpenProjectAsync(root));
        Assert.Equal($"{root} is a Tik Manager 4 project. Bring it in with Import TM4 Project.", vm.Error);
        Assert.False(await vm.OpenProjectAsync(tmp.Sub("plain")));
        Assert.EndsWith("Make one with New Project, or bring a TM4 project in with Import TM4 Project.", vm.Error);
    }

    private static Tm4Preview Preview(bool canImport = true, string? blocked = null) => new(
        "/jobs/old", "Old Show", "/jobs/old", "/jobs/old/.tik",
        new() { ["subproject"] = 7, ["task"] = 3, ["category"] = 4, ["work"] = 3, ["work_version"] = 7, ["publish"] = 2, ["publish_version"] = 3, ["user"] = 3 },
        new() { ["subproject"] = 7, ["task"] = 3, ["category"] = 4, ["work"] = 3, ["work_version"] = 6, ["publish"] = 2, ["publish_version"] = 3, ["principal"] = 3, ["annotation"] = 10, ["project"] = 1 },
        0, false,
        [new("missing_work_file", "warning", "the scene file is missing", "tikDatabase/a.twork"), new("corrupt_json", "error", "cannot read b.twork", "tikDatabase/b.twork")],
        1, 1, canImport, blocked);

    private static Tm4ImportStatus Status(string state, int done, int total, Tm4ImportError? error = null) =>
        new("j-1", "/jobs/old", "/jobs/old", state, done, total,
            state == "done" ? new() { ["subproject"] = 7, ["work_version"] = 6 } : [], [], [], error);

    [Fact]
    public async Task The_preview_reads_as_counts_and_problems()
    {
        _api.Tm4Preview = Preview();
        var dialog = new Tm4ImportDialogViewModel(_api, "/jobs/old");
        await dialog.SubmitCommand.ExecuteAsync(null);
        Assert.Equal("Press Preview first to see what will be imported.", dialog.Error);
        await dialog.RunPreviewCommand.ExecuteAsync(null);
        Assert.Equal("", dialog.Error);
        Assert.Equal(
            ["Subprojects 7", "Tasks 3", "Categories 4", "Works 3", "Work versions 6", "Publishes 2", "Publish versions 3", "People 3"],
            dialog.Counts.Select(c => $"{c.Label} {c.Count}"));
        Assert.Equal("7 in TM4", dialog.Counts.Single(c => c.Label == "Work versions").FoundText);
        Assert.Equal("", dialog.Counts.Single(c => c.Label == "Tasks").FoundText);
        Assert.StartsWith("“Old Show” will be imported with 7 subprojects, 3 tasks,", dialog.Summary);
        Assert.Equal("1 problem left out, 1 warning", dialog.ProblemsTitle);
        Assert.Equal(["warning", "left out"], dialog.Problems.Select(p => p.Badge));
        Assert.Contains("/jobs/old/.tik, beside tikDatabase. TM4's files are not changed", dialog.Where);

        // A different folder needs a new preview.
        dialog.Tm4Path = "/jobs/other";
        Assert.False(dialog.HasPreview);
        Assert.Empty(dialog.Counts);
    }

    [Fact]
    public async Task A_folder_that_is_not_tm4_or_is_imported_already_says_so()
    {
        var dialog = new Tm4ImportDialogViewModel(_api, "/jobs/plain");
        await dialog.RunPreviewCommand.ExecuteAsync(null);
        Assert.Equal("/jobs/plain is not a Tik Manager 4 project: it has no tikDatabase/project_structure.json.", dialog.Error);
        Assert.False(dialog.HasPreview);

        _api.Tm4Preview = Preview(canImport: false, blocked: "Everything in this TM4 project is already imported.");
        await dialog.RunPreviewCommand.ExecuteAsync(null);
        Assert.Equal("Everything in this TM4 project is already imported.", dialog.Blocked);
        await dialog.SubmitCommand.ExecuteAsync(null);
        Assert.Equal("Everything in this TM4 project is already imported.", dialog.Error);
        Assert.DoesNotContain(_api.Calls, c => c.StartsWith("tm4.import"));
    }

    [Fact]
    public async Task Importing_shows_progress_then_opens_the_project()
    {
        _api.Tm4Preview = Preview();
        _api.Tm4Statuses.AddRange([Status("running", 0, 40), Status("running", 20, 40), Status("done", 40, 40)]);
        var vm = Vm();
        vm.ImportTm4Command.Execute(null);
        var dialog = Assert.IsType<Tm4ImportDialogViewModel>(vm.Dialog);
        dialog.PollInterval = TimeSpan.Zero;
        var progress = new List<string>();
        dialog.PropertyChanged += (_, e) =>
        {
            if (e.PropertyName == nameof(Tm4ImportDialogViewModel.ProgressText))
                progress.Add(dialog.ProgressText);
        };
        dialog.Tm4Path = "/jobs/old";
        await dialog.RunPreviewCommand.ExecuteAsync(null);
        await dialog.SubmitCommand.ExecuteAsync(null);
        Assert.Equal("", dialog.Error);
        Assert.Equal(["Starting the import…", "Importing… 0 of 40 records", "Importing… 20 of 40 records", "Importing… 40 of 40 records"], progress);
        Assert.Null(vm.Dialog);
        Assert.True(vm.IsProjectOpen);
        Assert.Contains("open /jobs/old", _api.Calls);
        Assert.Equal("Imported Old Show: 13 records, 6 work versions", vm.Status);
        Assert.Equal("/jobs/old", vm.RecentProjects[0]);
    }

    [Fact]
    public async Task A_failed_import_stays_in_the_dialog_in_plain_words()
    {
        _api.Tm4Preview = Preview();
        _api.Tm4Statuses.AddRange([Status("running", 3, 40), Status("failed", 3, 40, new("disk full", "OSError"))]);
        var dialog = new Tm4ImportDialogViewModel(_api, "/jobs/old") { PollInterval = TimeSpan.Zero };
        await dialog.RunPreviewCommand.ExecuteAsync(null);
        await dialog.SubmitCommand.ExecuteAsync(null);
        Assert.Equal("The import stopped: disk full", dialog.Error);
        Assert.False(dialog.IsImporting);
        Assert.Null(dialog.Result);
    }
}
