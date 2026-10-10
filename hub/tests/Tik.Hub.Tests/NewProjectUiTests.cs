using Avalonia.Controls;
using Avalonia.Headless.XUnit;
using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;
using Tik.Hub.Views;

namespace Tik.Hub.Tests;

/// <summary>
/// New Project and Import TM4 Project through the real window against a real sidecar, from the
/// start screen with no project open: fill the dialogs in with clicks and typing, meet the
/// plain-words refusals, then see the project open. Every step is checked on disk or in the
/// records too.
/// </summary>
[Collection(Ui.Collection)]
public sealed class NewProjectUiTests
{
    private static (MainWindow Window, MainWindowViewModel Vm) Start(SidecarHubApi api, HubSettings settings)
    {
        var vm = new MainWindowViewModel(api, settings, start: _ => { });
        var window = new MainWindow(vm) { Width = 1440, Height = 880 };
        window.Show();
        Ui.State = () => $"dialog: {vm.Dialog?.GetType().Name} “{vm.Dialog?.Error}”; hub error: “{vm.Error}”; status: “{vm.Status}”; "
            + $"tree: {string.Join(", ", vm.Tree.Items.Values.Select(i => i.Label))}";
        Ui.Pump();
        return (window, vm);
    }

    private static string Text(Window window, string name) => Ui.Named<TextBlock>(window, name).Text ?? "";

    /// <summary>A sidecar whose user templates folder is the test's own (and no studio folders).</summary>
    private static SidecarOptions Options(TempDir tmp) => Engine.Options(tmp.Sub("run")) with
    {
        ExtraEnvironment = new Dictionary<string, string> { ["TIK_USER_TEMPLATES"] = tmp.Sub("my-templates"), ["TIK_TEMPLATES_PATH"] = "" },
    };

    /// <summary>The preview rows the dialog draws: (indent, name, badge, detail).</summary>
    private static List<(double Indent, string Name, string Badge, string Detail)> PreviewRows(Window window) =>
        Ui.All<Grid>(Ui.Named<ItemsControl>(window, "DialogTemplateTree"))
            .Where(g => g.DataContext is TemplateRowViewModel && g.Children.Count == 4)
            .Select(g =>
            {
                var row = (TemplateRowViewModel)g.DataContext!;
                var shown = Ui.All<TextBlock>(g).Where(t => t.IsEffectivelyVisible).Select(t => t.Text ?? "").ToList();
                Assert.Contains(row.Name, shown); // drawn, not only bound
                if (row.HasBadge)
                    Assert.Contains(row.Badge, shown);
                if (row.HasDetail)
                    Assert.Contains(row.Detail, shown);
                return (g.Margin.Left, row.Name, row.Badge, row.Detail);
            })
            .ToList();

    [AvaloniaFact]
    public async Task New_project_from_the_start_screen_validates_then_opens_with_its_metadata()
    {
        if (Engine.Python is null)
        {
            Console.WriteLine($"skipped: {Engine.WhyMissing}");
            return;
        }
        using var tmp = new TempDir();
        var jobs = tmp.Sub("jobs");
        Directory.CreateDirectory(Path.Combine(jobs, "Busy"));
        File.WriteAllText(Path.Combine(jobs, "Busy", "notes.txt"), "someone's files");
        var settings = HubSettings.Load(tmp.Sub("hub.json"));
        await using var api = new SidecarHubApi(Options(tmp));
        var (window, vm) = Start(api, settings);
        vm.PickFolder = () => Task.FromResult<string?>(jobs);

        // 1. The start screen points at the new buttons instead of the command line.
        Assert.True(vm.ShowPicker);
        Assert.StartsWith("Pick a Tik Manager project folder. To start one, use New Project;", Text(window, "PickerHint"));
        Ui.Shoot(window, "90-start-screen");

        // 2. New Project: an empty name is refused in plain words.
        Ui.Click(Ui.Named<Button>(window, "NewProjectButton"));
        var dialog = Assert.IsType<NewProjectDialogViewModel>(vm.Dialog);
        dialog.CheckDelay = TimeSpan.Zero;
        Assert.Equal("New Project", Text(window, "DialogTitle"));
        Assert.Equal("Create Project", Ui.Named<Button>(window, "DialogSubmit").Content);
        await dialog.TemplatesLoading;
        Ui.Pump();
        Assert.Equal("Empty Project", dialog.SelectedTemplate?.Name); // TM4's default choice
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        Assert.Equal("Enter a project name.", Text(window, "DialogError"));

        // 3. Browse… picks the parent; a name whose folder is not empty is refused as typed,
        //    and again (by the engine) on Create.
        Ui.Click(Ui.Named<Button>(window, "DialogBrowseParent"));
        await Ui.Until(() => Ui.Named<TextBox>(window, "DialogParent").Text == jobs, "Browse… fills the parent folder");
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "Busy");
        await dialog.LastCheck;
        await Ui.Until(() => dialog.HasProblem, "the folder check");
        var busy = Path.Combine(jobs, "Busy");
        Assert.Equal($"{busy} already exists and is not empty. Pick another name, or empty the folder.", Text(window, "DialogFolderProblem"));
        Ui.Type(Ui.Named<TextBox>(window, "DialogFps"), "25");
        Ui.Type(Ui.Named<TextBox>(window, "DialogResolution"), "1920x1080");
        Ui.Type(Ui.Named<TextBox>(window, "DialogStartFrame"), "1001");
        Ui.Type(Ui.Named<TextBox>(window, "DialogEndFrame"), "1100");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => dialog.LastSubmit.IsCompleted && dialog.HasError, "Create is refused");
        Assert.Equal(dialog.Problem, Text(window, "DialogError"));
        Assert.False(dialog.ShowProblem); // said once, as the dialog's error
        Assert.False(Directory.Exists(Path.Combine(busy, ".tik")));
        Ui.Shoot(window, "91-new-project-validation");

        // 4. A name with a character no folder can hold: the folder is made safe, the name kept.
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "Sintel: Shorts");
        await dialog.LastCheck;
        await Ui.Until(() => Text(window, "DialogProjectFolder") == Path.Combine(jobs, "Sintel_ Shorts") && !dialog.HasProblem, "the new folder shows");
        Assert.Contains("the folder is “Sintel_ Shorts”. The project keeps the name “Sintel: Shorts”.", Text(window, "DialogFolderNote"));
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && vm.IsProjectOpen, "the new project opens");

        // 5. It opens at once with Empty Project's structure (TM4's main task) and is remembered;
        //    its metadata is the project's.
        var root = Path.Combine(jobs, "Sintel_ Shorts");
        Assert.True(Directory.Exists(Path.Combine(root, ".tik")));
        Assert.Equal("Sintel: Shorts", vm.ProjectName);
        Assert.Equal(root, vm.ProjectRoot);
        Assert.Equal($"Created project Sintel: Shorts in {root}", vm.Status);
        Assert.Equal(root, vm.RecentProjects[0]);
        Assert.Equal(root, HubSettings.Load(tmp.Sub("hub.json")).RecentProjects[0]); // saved
        Assert.Equal(["main"], vm.TreeRoots.Select(i => i.Label));
        Assert.True(Ui.HasRow(window, "main"));
        var metadata = (await api.MetadataAsync(vm.ProjectItem!.Id)).Items.ToDictionary(i => i.Key, i => (i.Text, i.Overridden));
        Assert.Equal(("25", true), metadata["fps"]);
        Assert.Equal(("1920x1080", true), metadata["resolution"]);
        Assert.Equal(("1001", true), metadata["start_frame"]);
        Assert.Equal(("1100", true), metadata["end_frame"]);
        Ui.Shoot(window, "92-new-project-created");
        // The tree's rows now fill the middle of the tree, so ask for the project's menu itself.
        Assert.Contains(vm.MenuFor(null), e => e.Header == "Project Metadata…");
        vm.EditMetadataCommand.Execute(vm.ProjectItem);
        var metadataDialog = Assert.IsType<MetadataDialogViewModel>(vm.Dialog);
        await metadataDialog.Loading;
        Ui.Pump();
        Assert.Equal(["resolution", "fps", "start_frame", "end_frame"], metadataDialog.Editor.Rows.Select(r => r.Key));
        Ui.Shoot(window, "92b-new-project-metadata");
        Ui.Click(Ui.Named<Button>(window, "DialogCancel"));

        // 6. With a project open, the header's Projects menu offers both again.
        Ui.Click(Ui.Named<Button>(window, "ProjectsButton"));
        Assert.Equal(["Open Another Project…", "-", "New Project…", "Import TM4 Project…", "-", "Save as Template…"], Ui.MenuHeaders(window));
        Ui.ClickMenu(window, "New Project…");
        var again = Assert.IsType<NewProjectDialogViewModel>(vm.Dialog);
        Assert.Equal(jobs, again.ParentFolder); // beside the project just made
        Ui.Click(Ui.Named<Button>(window, "DialogCancel"));
        Assert.Null(vm.Dialog);
        Assert.True(vm.IsProjectOpen);
    }

    [AvaloniaFact]
    public async Task Import_tm4_project_previews_then_imports_and_opens_the_tree()
    {
        if (Engine.Python is null)
        {
            Console.WriteLine($"skipped: {Engine.WhyMissing}");
            return;
        }
        using var tmp = new TempDir();
        var tm4 = tmp.Sub("old_show");
        CopyTree(Path.Combine(Engine.RepoRoot!, "tests", "fixtures", "tm4", "clean"), tm4);
        var before = Directory.EnumerateFiles(tm4, "*", SearchOption.AllDirectories).ToDictionary(f => f, File.ReadAllBytes);
        var settings = HubSettings.Load(tmp.Sub("hub.json"));
        await using var api = new SidecarHubApi(Engine.Options(tmp.Sub("run")));
        var (window, vm) = Start(api, settings);

        // 1. A folder that is not a TM4 project is refused in plain words.
        Ui.Click(Ui.Named<Button>(window, "ImportTm4Button"));
        var dialog = Assert.IsType<Tm4ImportDialogViewModel>(vm.Dialog);
        dialog.PollInterval = TimeSpan.FromMilliseconds(20);
        Assert.Equal("Import TM4 Project", Text(window, "DialogTitle"));
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        Assert.Equal("Choose the TM4 project folder.", Text(window, "DialogError"));
        Ui.Type(Ui.Named<TextBox>(window, "DialogTm4Path"), tmp.Path);
        Ui.Click(Ui.Named<Button>(window, "DialogPreview"));
        await dialog.LastPreview;
        await Ui.Until(() => dialog.HasError, "the refusal");
        Assert.Equal($"{tmp.Path} is not a Tik Manager 4 project: it has no tikDatabase/project_structure.json.", Text(window, "DialogError"));

        // 2. A TM4 project with problems: the preview lists them in plain words (warnings are
        //    imported with a note, errors are left out).
        var messy = tmp.Sub("messy_show");
        CopyTree(Path.Combine(Engine.RepoRoot!, "tests", "fixtures", "tm4", "messy"), messy);
        Ui.Type(Ui.Named<TextBox>(window, "DialogTm4Path"), messy);
        Ui.Click(Ui.Named<Button>(window, "DialogPreview"));
        await dialog.LastPreview;
        await Ui.Until(() => dialog.HasPreview, "the messy preview");
        Assert.NotEmpty(dialog.Problems);
        Assert.Contains(dialog.Problems, p => p.IsError);
        Assert.Matches(@"^\d+ problems? left out, \d+ warnings?$", dialog.ProblemsTitle);
        Ui.Shoot(window, "93a-import-tm4-problems");

        // 3. The clean TM4 project: Import before Preview asks for it; Preview shows the counts.
        Ui.Type(Ui.Named<TextBox>(window, "DialogTm4Path"), tm4);
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        Assert.Equal("Press Preview first to see what will be imported.", Text(window, "DialogError"));
        Ui.Click(Ui.Named<Button>(window, "DialogPreview"));
        await dialog.LastPreview;
        await Ui.Until(() => dialog.HasPreview, "the preview");
        Assert.Equal("", dialog.Error);
        Assert.StartsWith("“old_show” will be imported with 7 subprojects, 3 tasks, 4 categories, 3 works, 6 work versions, 2 publishes, 3 publish versions",
            Text(window, "Tm4Summary"));
        var shown = Ui.All<Border>(Ui.Named<ItemsControl>(window, "Tm4Counts"))
            .Where(b => b.DataContext is Tm4CountRow)
            .Select(b => string.Join(" ", Ui.All<TextBlock>(b).Select(t => t.Text)))
            .ToList();
        Assert.Equal(["7 Subprojects", "3 Tasks", "4 Categories", "3 Works", "6 Work versions", "2 Publishes", "3 Publish versions", "3 People"], shown);
        Assert.Contains(".tik, beside tikDatabase. TM4's files are not changed", Text(window, "Tm4Where"));
        Assert.Empty(dialog.Problems);
        Ui.Shoot(window, "93-import-tm4-preview");

        // 4. Import: progress, then the project opens with the imported tree.
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && vm.IsProjectOpen, "the import finishes and the project opens", 60_000);
        Assert.Equal(tm4, vm.ProjectRoot);
        Assert.StartsWith("Imported old_show: ", vm.Status);
        Assert.EndsWith(", 6 work versions", vm.Status);
        Assert.Equal(tm4, vm.RecentProjects[0]);
        Assert.True(Ui.HasRow(window, "Assets"));
        Assert.True(Ui.HasRow(window, "Shots"));
        foreach (var item in vm.Tree.Items.Values)
            item.IsExpanded = true;
        await Ui.Until(() => Ui.HasRow(window, "Bob"), "the branches open");
        Ui.Click(Ui.Row(window, "Model"));
        await vm.LastLoad;
        await Ui.Until(() => vm.Works.Count > 0 && vm.WorkVersions.Count > 0, "Bob's model works");
        Ui.Shoot(window, "94-import-tm4-imported-tree");
        var nodes = await api.TreeAsync(includeDeleted: true); // TM4 had one subproject deleted
        Assert.Equal(7, nodes.Count(n => n.Kind == "subproject"));
        Assert.Equal(3, nodes.Count(n => n.Kind == "work"));

        // TM4's files are untouched; TM5's records sit beside them in .tik.
        foreach (var (file, bytes) in before)
            Assert.Equal(bytes, File.ReadAllBytes(file));
        Assert.True(Directory.Exists(Path.Combine(tm4, ".tik")));

        // 5. Importing again: nothing new, and the preview says so.
        Ui.Click(Ui.Named<Button>(window, "ProjectsButton"));
        Ui.ClickMenu(window, "Import TM4 Project…");
        var again = Assert.IsType<Tm4ImportDialogViewModel>(vm.Dialog);
        Ui.Type(Ui.Named<TextBox>(window, "DialogTm4Path"), tm4);
        Ui.Click(Ui.Named<Button>(window, "DialogPreview"));
        await again.LastPreview;
        await Ui.Until(() => again.HasPreview, "the second preview");
        Assert.Equal("Everything in this TM4 project is already imported.", Text(window, "Tm4Blocked"));
        Ui.Click(Ui.Named<Button>(window, "DialogCancel"));
    }

    [AvaloniaFact]
    public async Task New_project_from_the_asset_shot_template_previews_then_opens_with_its_tree_and_saves_as_a_template()
    {
        if (Engine.Python is null)
        {
            Console.WriteLine($"skipped: {Engine.WhyMissing}");
            return;
        }
        using var tmp = new TempDir();
        var jobs = tmp.Sub("jobs");
        Directory.CreateDirectory(jobs);
        var settings = HubSettings.Load(tmp.Sub("hub.json"));
        await using var api = new SidecarHubApi(Options(tmp));
        var (window, vm) = Start(api, settings);

        // 1. New Project lists TM4's templates, Empty Project chosen, with what each makes.
        Ui.Click(Ui.Named<Button>(window, "NewProjectButton"));
        var dialog = Assert.IsType<NewProjectDialogViewModel>(vm.Dialog);
        dialog.CheckDelay = TimeSpan.Zero;
        await dialog.TemplatesLoading;
        Ui.Pump();
        Assert.Equal(["Empty Project", "Simple Project", "Asset Project", "Asset-Shot Project", "Asset-Sequence Project"],
            Ui.Items<TemplateOptionViewModel>(window, "DialogTemplates").Select(t => t.Name));
        Assert.Equal("No project settings", Text(window, "DialogTemplateSettings"));
        Assert.Equal([(0.0, "main", "task", "11 categories: Model, Assembly, LookDev, Rig, Animation, Layout, Lighting, Fx, Comp, Temp, Garbage")], PreviewRows(window));

        // 2. Pick Asset-Shot Project: the preview shows its tree; its settings fill the boxes.
        Ui.Type(Ui.Named<TextBox>(window, "DialogParent"), jobs);
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "Spring Short");
        Ui.Click(Ui.Item<TemplateOptionViewModel>(window, "DialogTemplates", t => t.Name == "Asset-Shot Project"));
        await dialog.LastCheck;
        await Ui.Until(() => dialog.SelectedTemplate?.Id == "asset_shot" && dialog.HasFolder, "Asset-Shot chosen");
        Assert.Equal("Assets (Characters, Props, Environment, Vehicles) and Shots.", Text(window, "DialogTemplateDescription"));
        Assert.Equal("1920x1080 · 25 fps · mode global", Text(window, "DialogTemplateSettings"));
        var rows = PreviewRows(window);
        Assert.Equal(
            [(0.0, "Assets", "global", "mode asset"), (18.0, "Characters", "asset", ""), (18.0, "Props", "asset", ""),
             (18.0, "Environment", "asset", ""), (18.0, "Vehicles", "asset", ""), (0.0, "Shots", "shot", "mode shot")],
            rows.Take(6));
        Assert.Equal(("main", "task"), (rows[6].Name, rows[6].Badge));
        Assert.Equal("25", Ui.Named<TextBox>(window, "DialogFps").Text);
        Assert.Equal("1920x1080", Ui.Named<TextBox>(window, "DialogResolution").Text);
        Ui.Type(Ui.Named<TextBox>(window, "DialogStartFrame"), "1001");
        Ui.Type(Ui.Named<TextBox>(window, "DialogEndFrame"), "1240");
        Ui.Shoot(window, "95-new-project-template-preview");

        // 3. Create: the project opens with the template's tree, its subprojects open.
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && vm.IsProjectOpen, "the new project opens");
        var root = Path.Combine(jobs, "Spring Short");
        Assert.Equal(root, vm.ProjectRoot);
        Assert.Equal(["Assets", "Shots", "main"], vm.TreeRoots.Select(i => i.Label));
        foreach (var name in new[] { "Assets", "Characters", "Props", "Environment", "Vehicles", "Shots", "main" })
            await Ui.Until(() => Ui.HasRow(window, name), $"the {name} row");
        var nodes = await api.TreeAsync();
        string TypeOf(string label) => nodes.Single(n => n.Label == label).Type;
        Assert.Equal(("global", "asset", "shot"), (TypeOf("Assets"), TypeOf("Characters"), TypeOf("Shots")));
        var main = nodes.Single(n => n.Label == "main");
        Assert.Equal(11, nodes.Count(n => n.ParentId == main.Id && n.Kind == "category"));
        var project = vm.ProjectItem!.Id;
        var metadata = (await api.MetadataAsync(project)).Items.ToDictionary(i => i.Key, i => i.Text);
        Assert.Equal(new Dictionary<string, string> { ["mode"] = "global", ["resolution"] = "1920x1080", ["fps"] = "25", ["start_frame"] = "1001", ["end_frame"] = "1240" },
            metadata);
        var characters = (await api.MetadataAsync(nodes.Single(n => n.Label == "Characters").Id)).Items.ToDictionary(i => i.Key, i => (i.Text, i.Overridden));
        Assert.Equal(("asset", false), characters["mode"]); // inherited from Assets, as in TM4
        Ui.Click(Ui.Row(window, "Shots"));
        Ui.Shoot(window, "95-new-project-asset-shot-created");

        // 4. Save as Template (TM4's Set Project as A Structure Template): New Project offers it.
        Ui.Click(Ui.Named<Button>(window, "ProjectsButton"));
        Ui.ClickMenu(window, "Save as Template…");
        var save = Assert.IsType<SaveTemplateDialogViewModel>(vm.Dialog);
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "Spring Layout");
        Ui.Type(Ui.Named<TextBox>(window, "DialogTemplateDescriptionBox"), "Spring's assets and shots");
        Ui.Shoot(window, "95-save-as-template");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null, "the template is saved");
        Assert.Equal("Saved template Spring Layout (6 subprojects, 1 task, 11 categories). New Project offers it from now on.", vm.Status);
        Assert.True(File.Exists(Path.Combine(tmp.Sub("my-templates"), "spring_layout.json")));
        Ui.Click(Ui.Named<Button>(window, "ProjectsButton"));
        Ui.ClickMenu(window, "New Project…");
        var again = Assert.IsType<NewProjectDialogViewModel>(vm.Dialog);
        await again.TemplatesLoading;
        Ui.Pump();
        var mine = Assert.Single(Ui.Items<TemplateOptionViewModel>(window, "DialogTemplates"), t => t.Name == "Spring Layout");
        Assert.Equal("yours", mine.OriginBadge);
        Assert.Equal(save.Saved!.Template.Summary, mine.Summary);
        Ui.Click(Ui.Named<Button>(window, "DialogCancel"));
    }

    private static void CopyTree(string from, string to)
    {
        Directory.CreateDirectory(to);
        foreach (var dir in Directory.EnumerateDirectories(from, "*", SearchOption.AllDirectories))
            Directory.CreateDirectory(Path.Combine(to, Path.GetRelativePath(from, dir)));
        foreach (var file in Directory.EnumerateFiles(from, "*", SearchOption.AllDirectories))
            File.Copy(file, Path.Combine(to, Path.GetRelativePath(from, file)));
    }
}
