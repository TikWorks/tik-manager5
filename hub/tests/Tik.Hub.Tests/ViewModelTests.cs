using System.Diagnostics;
using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;

namespace Tik.Hub.Tests;

public sealed class TreeBuilderTests
{
    [Fact]
    public void Subprojects_come_before_tasks_and_categories_keep_their_order()
    {
        var project = Make.Node("project", null, "Demo");
        var shots = Make.Node("subproject", project.Id, "shots", "sequence");
        var assets = Make.Node("subproject", project.Id, "Assets", "asset");
        var topTask = Make.Node("task", project.Id, "admin");
        var sh20 = Make.Node("subproject", shots.Id, "SH020", "shot");
        var sh10 = Make.Node("subproject", shots.Id, "SH010", "shot");
        var anim = Make.Node("task", sh10.Id, "anim");
        var layout = Make.Node("task", sh10.Id, "Layout");
        // Made first, so listed first: a task's categories keep TM4's order, not the alphabet.
        var rig = Make.Node("category", anim.Id, "Rig");
        var model = Make.Node("category", anim.Id, "Model");
        var workB = Make.Node("work", rig.Id, "blocking", "maya");
        var workA = Make.Node("work", rig.Id, "Alt", "houdini");
        var publish = Make.Node("publish", workB.Id, "blocking", "maya");

        var tree = TreeBuilder.Build([project, shots, assets, topTask, sh20, sh10, anim, layout, model, rig, workB, workA, publish]);

        Assert.Equal(["Assets", "shots", "admin"], tree.Roots.Select(r => r.Label));
        var shotsItem = tree.Roots[1];
        Assert.Equal(["SH010", "SH020"], shotsItem.Children.Select(c => c.Label));
        Assert.Equal(["anim", "Layout"], shotsItem.Children[0].Children.Select(c => c.Label));
        Assert.Equal(["Rig", "Model"], tree.Items[anim.Id].Children.Select(c => c.Label));
        Assert.Empty(tree.Items[rig.Id].Children);
        Assert.Equal(["Alt", "blocking"], tree.Works(rig.Id).Select(w => w.Label));
        Assert.Equal(rig.Id, tree.CategoryOfWork[workB.Id]);
        Assert.Empty(tree.Works(model.Id));
        Assert.Empty(tree.Works(anim.Id));
        Assert.False(tree.Items.ContainsKey(publish.Id));
        Assert.Equal("Demo  ›  shots  ›  SH010  ›  anim  ›  Rig", tree.Items[rig.Id].Breadcrumb);
        Assert.True(tree.Items[anim.Id].IsTask);
        Assert.True(tree.Items[rig.Id].IsCategory);
    }

    [Fact]
    public void Orphans_and_deleted_nodes_are_dropped_with_their_subtree()
    {
        var project = Make.Node("project", null, "Demo");
        var gone = Make.Node("subproject", project.Id, "Old", "asset", deleted: true);
        var underGone = Make.Node("task", gone.Id, "model", "model");
        var orphan = Make.Node("task", Make.Id(), "lost", "model");
        var kept = Make.Node("task", project.Id, "kept", "model");

        var tree = TreeBuilder.Build([project, gone, underGone, orphan, kept]);

        Assert.Equal(["kept"], tree.Roots.Select(r => r.Label));
        Assert.False(tree.Items.ContainsKey(underGone.Id));
        Assert.False(tree.Items.ContainsKey(orphan.Id));
    }

    [Fact]
    public void Several_projects_stay_as_roots()
    {
        var a = Make.Node("project", null, "B show");
        var b = Make.Node("project", null, "A show");
        var tree = TreeBuilder.Build([a, b, Make.Node("task", a.Id, "t")]);
        Assert.Equal(["A show", "B show"], tree.Roots.Select(r => r.Label));
        Assert.Single(tree.Roots[1].Children);
    }
}

public sealed class NumberOrderingTests
{
    [Fact]
    public void Newest_first_by_claimed_number_not_by_clock()
    {
        var work = Make.Id();
        // Machine clocks disagree: v3 claims an earlier timestamp than v1.
        var v1 = Make.WorkVersion(work, 1, "2026-09-26T12:00:00Z");
        var v3 = Make.WorkVersion(work, 3, "2026-09-26T08:00:00Z");
        var v2 = Make.WorkVersion(work, 2, "2026-09-27T00:00:00Z");
        var v10 = Make.WorkVersion(work, 10, "2020-01-01T00:00:00Z");
        var sorted = NumberOrdering.NewestFirst([v1, v3, v2, v10]);
        Assert.Equal([10, 3, 2, 1], sorted.Select(v => v.Record.BodyInt("number")));
    }

    [Fact]
    public void Work_version_view_model_formats_its_fields()
    {
        var vm = new WorkVersionViewModel(Make.WorkVersion(Make.Id(), 7));
        Assert.Equal("v007", vm.NumberText);
        Assert.Equal("arda", vm.Author);
        Assert.Equal("note 7", vm.Notes);
        Assert.Equal("2025", vm.DccVersion);
        Assert.False(vm.HasThumbnail);
        Assert.Contains(".ma 2025", vm.Meta);
    }
}

public sealed class PresenceTextTests
{
    private static readonly DateTimeOffset Now = new(2026, 9, 26, 15, 0, 0, TimeSpan.Zero);
    private static readonly TimeZoneInfo Utc = TimeZoneInfo.Utc;

    [Fact]
    public void Live_note_reads_has_had_this_open()
    {
        var label = PresenceText.Label(Make.Presence("Anil", "live"), Now, Utc);
        Assert.Equal("Anil (ws-anil) has had this open in Maya since 10:02", label);
        var withVersion = PresenceText.Label(Make.Presence("Anil", "live", number: 6), Now, Utc);
        Assert.Equal("Anil (ws-anil) has had v006 open in Maya since 10:02", withVersion);
    }

    [Fact]
    public void Assumed_note_says_it_is_not_confirmed()
    {
        var label = PresenceText.Label(Make.Presence("Mia", "assumed", "houdini"), Now, Utc);
        Assert.Equal("Mia (ws-mia) seems to have this open in Houdini since 10:02 (not confirmed yet)", label);
    }

    [Fact]
    public void Stale_note_says_probably_closed()
    {
        var label = PresenceText.Label(Make.Presence("Anil", "stale", since: "2026-09-24T09:30:00Z"), Now, Utc);
        Assert.Equal("Anil (ws-anil) probably closed this; last seen 24 Sep 09:30", label);
    }

    [Fact]
    public void Times_use_the_viewer_zone_and_the_date_when_not_today()
    {
        var istanbul = TimeZoneInfo.CreateCustomTimeZone("TRT", TimeSpan.FromHours(3), "TRT", "TRT");
        Assert.Equal("13:02", Display.When("2026-09-26T10:02:00Z", Now, istanbul));
        Assert.Equal("25 Sep 23:59", Display.When("2026-09-25T23:59:00Z", Now, Utc));
        Assert.Equal("1 Jan 2025", Display.When("2025-01-01T10:00:00Z", Now, Utc));
        Assert.Equal("", Display.When("garbage", Now, Utc));
    }

    [Fact]
    public void Short_label_and_order()
    {
        Assert.Equal("Anil · Maya", PresenceText.Short(Make.Presence("Anil", "live")));
        var ordered = PresenceText.Order([Make.Presence("Zed", "stale"), Make.Presence("Bo", "assumed"), Make.Presence("Cy", "live"), Make.Presence("Al", "live")]);
        Assert.Equal(["Al", "Cy", "Bo", "Zed"], ordered.Select(o => o.Name));
    }

    [Fact]
    public void Work_summary_ignores_stale_notes()
    {
        var work = new WorkViewModel(Make.Node("work", Make.Id(), "main", "maya"));
        work.SetPresence([Make.Presence("Zed", "stale")], Now, Utc);
        Assert.False(work.HasPresence);
        Assert.Equal("", work.PresenceSummary);
        Assert.Single(work.Presence); // still listed in the details panel as "probably closed"
        work.SetPresence([Make.Presence("Anil", "live"), Make.Presence("Mia", "assumed")], Now, Utc);
        Assert.Equal("Open by Anil +1", work.PresenceSummary);
        Assert.Equal("AN", new PresenceViewModel(Make.Presence("Anil Demir", "live") with { Name = "anil nur" }, Now, Utc).Initials);
    }
}

public sealed class MainWindowViewModelTests
{
    private readonly FakeHubApi _api = new();
    private readonly List<ProcessStartInfo> _started = [];
    private readonly TreeNode _project, _shot, _anim, _animation, _layout, _main, _blocking, _publish;

    public MainWindowViewModelTests()
    {
        _project = Make.Node("project", null, "Demo");
        _shot = Make.Node("subproject", _project.Id, "SH010", "shot");
        _anim = Make.Node("task", _shot.Id, "anim");
        _animation = Make.Node("category", _anim.Id, "Animation");
        _layout = Make.Node("task", _shot.Id, "layout");
        _main = Make.Node("work", _animation.Id, "main", "maya");
        _blocking = Make.Node("work", _animation.Id, "blocking", "maya");
        _publish = Make.Node("publish", _main.Id, "main", "maya");
        _api.Nodes.AddRange([_project, _shot, _anim, _animation, _layout, _main, _blocking, _publish]);
        _api.WorkVersions[_main.Id] = [Make.WorkVersion(_main.Id, 1), Make.WorkVersion(_main.Id, 3), Make.WorkVersion(_main.Id, 2)];
        _api.Presence[_main.Id] = [Make.Presence("Anil", "live")];
        var pub1 = new PublishVersionDetail(Make.Record("publish_version", _publish.Id, new { number = 1, author = "arda" }), false, true, false,
            [new PublishElement("cache", "a/v001/anim.abc", "/jobs/demo/a/v001/anim.abc", true, 2048, "x", true)], [], null);
        var pub2 = new PublishVersionDetail(Make.Record("publish_version", _publish.Id, new { number = 2, author = "arda" }), true, false, false, [],
            [new PublishInput(Make.Id(), 4, Make.Id(), "heroGeo")], null);
        _api.PublishVersions[_main.Id] = new PublishVersionDetailsResult(_publish.Id, pub2.Record.Id, pub1.Record.Id, [pub1, pub2]);
    }

    private MainWindowViewModel Vm(HubSettings? settings = null, DccResolver? resolver = null) =>
        new(_api, settings ?? new HubSettings(), resolver ?? new DccResolver(fs: new FakeFileSystem()), _started.Add,
            () => new DateTimeOffset(2026, 9, 26, 15, 0, 0, TimeSpan.Zero), TimeZoneInfo.Utc)
        { SearchDelay = TimeSpan.Zero };

    [Fact]
    public async Task Opening_a_project_builds_the_tree()
    {
        var vm = Vm();
        Assert.True(vm.ShowPicker);
        Assert.True(await vm.OpenProjectAsync("/jobs/demo"));
        Assert.True(vm.IsProjectOpen);
        Assert.Equal("Demo", vm.ProjectName);
        Assert.Equal(["SH010"], vm.TreeRoots.Select(r => r.Label));
        Assert.True(vm.TreeRoots[0].IsExpanded);
        Assert.Equal("", vm.Error);
    }

    [Fact]
    public async Task A_folder_that_is_not_a_project_is_refused()
    {
        _api.IsProject = false;
        var vm = Vm();
        Assert.False(await vm.OpenProjectAsync("/tmp/nothing"));
        Assert.False(vm.IsProjectOpen);
        Assert.Contains("not a Tik Manager project", vm.Error);
    }

    [Fact]
    public async Task Selecting_a_category_lists_works_work_versions_publish_versions_and_presence()
    {
        var vm = Vm();
        await vm.OpenProjectAsync("/jobs/demo");
        vm.SelectedTreeItem = vm.Tree.Items[_animation.Id];
        await vm.LastLoad;

        Assert.Equal("Animation", vm.CategoryTitle);
        Assert.Equal("SH010  ›  anim", vm.CategoryBreadcrumb);
        Assert.Equal(["blocking", "main"], vm.Works.Select(w => w.Label));
        Assert.Equal("blocking", vm.SelectedWork!.Label);
        Assert.Empty(vm.WorkVersions);
        Assert.False(vm.HasPublishVersions); // blocking was never published

        vm.SelectedWork = vm.Works.Single(w => w.Label == "main");
        await vm.LastLoad;
        Assert.Equal(["v003", "v002", "v001"], vm.WorkVersions.Select(v => v.NumberText));
        Assert.Equal("v003", vm.SelectedWorkVersion!.NumberText);

        var main = vm.Works.Single(w => w.Label == "main");
        Assert.True(main.HasPresence);
        Assert.Equal("Open by Anil", main.PresenceSummary);
        Assert.Equal("Anil (ws-anil) has had this open in Maya since 10:02", main.Presence.Single().Label);
        Assert.All(vm.WorkVersions, v => Assert.False(v.IsOpenByOthers));

        var v2 = vm.WorkVersions.Single(v => v.Number == 2);
        _api.Presence[_main.Id] = [Make.Presence("Anil", "live") with { WorkVersionId = v2.Id, WorkVersionNumber = 2 }, Make.Presence("Old", "stale") with { WorkVersionId = v2.Id }];
        await vm.RefreshPresenceAsync();
        Assert.Equal("Anil", v2.OpenBy);
        Assert.Equal("Anil (ws-anil) has had v002 open in Maya since 10:02", main.Presence[0].Label);

        Assert.True(vm.HasPublishVersions);
        Assert.Equal(["v002", "v001"], vm.PublishVersions.Select(p => p.NumberText));
        Assert.True(vm.SelectedPublishVersion!.IsLive);
        Assert.False(vm.SelectedPublishVersion.IsPromoted);
        Assert.True(vm.PublishVersions[1].IsPromoted);
        Assert.Equal(["heroGeo v004"], vm.SelectedPublishVersion.Inputs);
        Assert.Equal("2.0 KB", vm.PublishVersions[1].Elements.Single().Size);
    }

    [Fact]
    public async Task Selecting_a_subproject_or_task_clears_the_category_panel()
    {
        var vm = Vm();
        await vm.OpenProjectAsync("/jobs/demo");
        await vm.RevealWorkAsync(_main.Id);
        Assert.True(vm.HasPublishVersions);
        vm.SelectedTreeItem = vm.Tree.Items[_shot.Id];
        await vm.LastLoad;
        Assert.False(vm.HasCategory);
        Assert.Empty(vm.Works);
        Assert.Empty(vm.WorkVersions);
        Assert.Empty(vm.PublishVersions);

        vm.SelectedTreeItem = vm.Tree.Items[_anim.Id];
        await vm.LastLoad;
        Assert.False(vm.HasCategory);
        Assert.Equal("anim", vm.CategoryTitle);
    }

    [Fact]
    public async Task Search_finds_works_by_subproject_and_opens_a_hit()
    {
        var vm = Vm();
        await vm.OpenProjectAsync("/jobs/demo");
        vm.SearchText = "sh010";
        await vm.LastLoad;
        Assert.True(vm.IsSearchActive);
        Assert.Equal("2 works", vm.SearchSummary);
        var hit = vm.SearchResults.Single(h => h.Label == "main");
        Assert.Equal("SH010  ›  anim  ›  Animation", hit.Where);
        Assert.Equal("v003", hit.Latest);

        await vm.OpenSearchHitCommand.ExecuteAsync(hit);
        Assert.False(vm.IsSearchActive);
        Assert.Same(vm.Tree.Items[_animation.Id], vm.SelectedTreeItem);
        Assert.Equal("main", vm.SelectedWork!.Label);
        Assert.Equal(3, vm.SelectedWorkVersion!.Number);

        vm.SearchText = "nothing-like-this";
        await vm.LastLoad;
        Assert.Empty(vm.SearchResults);
        Assert.StartsWith("Nothing matches", vm.SearchSummary);
        vm.ClearSearchCommand.Execute(null);
        Assert.False(vm.IsSearchActive);
    }

    [Fact]
    public async Task Pasting_a_scene_path_jumps_to_its_work_version()
    {
        var v2 = _api.WorkVersions[_main.Id].Single(v => v.Record.BodyInt("number") == 2);
        _api.Locations[v2.Record.Id] = new WorkVersionLocation(v2.Record.Id, _main.Id, 2, "a/main_v002.ma", "/jobs/demo/a/main_v002.ma");
        var vm = Vm();
        await vm.OpenProjectAsync("/jobs/demo");
        await vm.SearchAsync("/jobs/demo/a/main_v002.ma");
        Assert.Equal("main", vm.SelectedWork!.Label);
        Assert.Equal(2, vm.SelectedWorkVersion!.Number);
        Assert.Equal("main_v002.ma is v002", vm.SearchSummary);
    }

    [Fact]
    public async Task Focus_by_work_version_id_selects_it()
    {
        var v1 = _api.WorkVersions[_main.Id].Single(v => v.Record.BodyInt("number") == 1);
        _api.Locations[v1.Record.Id] = new WorkVersionLocation(v1.Record.Id, _main.Id, 1, "a/main_v001.ma", "/jobs/demo/a/main_v001.ma");
        var vm = Vm();
        await vm.OpenProjectAsync("/jobs/demo");
        await vm.FocusAsync(v1.Record.Id);
        Assert.Equal(1, vm.SelectedWorkVersion!.Number);
        await vm.FocusAsync("not-an-id"); // ignored
        Assert.Equal(1, vm.SelectedWorkVersion!.Number);
    }

    [Fact]
    public async Task Open_in_dcc_starts_the_resolved_executable_on_the_scene()
    {
        using var tmp = new TempDir();
        var scene = tmp.Sub("main_v003.ma");
        File.WriteAllText(scene, "maya scene");
        var v3 = _api.WorkVersions[_main.Id].Single(v => v.Record.BodyInt("number") == 3);
        _api.Locations[v3.Record.Id] = new WorkVersionLocation(v3.Record.Id, _main.Id, 3, "a/main_v003.ma", scene);
        var settings = new HubSettings();
        settings.DccExecutables["maya"] = "/opt/maya/bin/maya";
        var resolver = new DccResolver(settings.DccExecutables, new FakeFileSystem("/opt/maya/bin/maya"), HostOs.Linux, _ => null);
        var vm = Vm(settings, resolver);
        await vm.OpenProjectAsync("/jobs/demo");
        await vm.RevealWorkAsync(_main.Id);

        await vm.OpenInDccCommand.ExecuteAsync(null);

        Assert.Equal("", vm.Error);
        var started = Assert.Single(_started);
        Assert.Equal("/opt/maya/bin/maya", started.FileName);
        Assert.Equal(["-file", scene], started.ArgumentList);
        Assert.Equal("/jobs/demo", started.Environment["TIK_PROJECT_ROOT"]);
        Assert.Contains("Opening main v003 in Maya", vm.Status);
    }

    [Fact]
    public async Task Open_in_dcc_explains_a_missing_executable()
    {
        using var tmp = new TempDir();
        var scene = tmp.Sub("main_v003.ma");
        File.WriteAllText(scene, "maya scene");
        var v3 = _api.WorkVersions[_main.Id].Single(v => v.Record.BodyInt("number") == 3);
        _api.Locations[v3.Record.Id] = new WorkVersionLocation(v3.Record.Id, _main.Id, 3, "a/main_v003.ma", scene);
        var vm = Vm(resolver: new DccResolver(new Dictionary<string, string>(), new FakeFileSystem(), HostOs.Linux, _ => null));
        await vm.OpenProjectAsync("/jobs/demo");
        await vm.RevealWorkAsync(_main.Id);
        await vm.OpenInDccCommand.ExecuteAsync(null);
        Assert.Empty(_started);
        Assert.Contains("Maya was not found", vm.Error);
        Assert.Contains("dcc_executables.maya", vm.Error);
    }

    [Fact]
    public async Task Open_in_dcc_does_not_open_a_scene_in_another_maya_version()
    {
        // Saved with Maya 2025; only 2024 and 2026 are installed. Before, the hub opened it in
        // the newest Maya it found, and an older Maya hangs on a newer scene.
        using var tmp = new TempDir();
        var scene = tmp.Sub("main_v003.ma");
        File.WriteAllText(scene, "maya scene");
        var v3 = _api.WorkVersions[_main.Id].Single(v => v.Record.BodyInt("number") == 3);
        _api.Locations[v3.Record.Id] = new WorkVersionLocation(v3.Record.Id, _main.Id, 3, "a/main_v003.ma", scene);
        var fs = new FakeFileSystem("/usr/autodesk/maya2024/bin/maya", "/usr/autodesk/maya2026/bin/maya");
        var vm = Vm(resolver: new DccResolver(new Dictionary<string, string>(), fs, HostOs.Linux, _ => null));
        await vm.OpenProjectAsync("/jobs/demo");
        await vm.RevealWorkAsync(_main.Id);
        await vm.OpenInDccCommand.ExecuteAsync(null);
        Assert.Empty(_started);
        Assert.Contains("saved with Maya 2025, which was not found (found: maya2024, maya2026)", vm.Error);
        Assert.Contains("dcc_executables.maya", vm.Error);
    }

    [Fact]
    public async Task Open_in_dcc_refuses_a_missing_scene_file()
    {
        var v3 = _api.WorkVersions[_main.Id].Single(v => v.Record.BodyInt("number") == 3);
        _api.Locations[v3.Record.Id] = new WorkVersionLocation(v3.Record.Id, _main.Id, 3, "a/x.ma", "/nonexistent/x.ma");
        var vm = Vm();
        await vm.OpenProjectAsync("/jobs/demo");
        await vm.RevealWorkAsync(_main.Id);
        await vm.OpenInDccCommand.ExecuteAsync(null);
        Assert.Empty(_started);
        Assert.Contains("scene file is missing", vm.Error);
    }

    [Fact]
    public async Task Reveal_starts_the_file_browser()
    {
        var vm = Vm();
        await vm.OpenProjectAsync("/jobs/demo");
        await vm.RevealWorkAsync(_main.Id);
        vm.RevealWorkVersionCommand.Execute(null);
        var started = Assert.Single(_started);
        Assert.Contains(started.FileName, new[] { "explorer.exe", "open", "xdg-open" });
    }

    [Fact]
    public async Task Recent_projects_are_remembered_newest_first()
    {
        using var tmp = new TempDir();
        var settings = HubSettings.Load(tmp.Sub("hub.json"));
        var vm = Vm(settings);
        await vm.OpenProjectAsync(tmp.Sub("a"));
        await vm.OpenProjectAsync(tmp.Sub("b"));
        await vm.OpenProjectAsync(tmp.Sub("a"));
        Assert.Equal([tmp.Sub("a"), tmp.Sub("b")], vm.RecentProjects);
        Assert.Equal([tmp.Sub("a"), tmp.Sub("b")], HubSettings.Load(tmp.Sub("hub.json")).RecentProjects);
    }

    [Fact]
    public async Task Refresh_keeps_the_selection()
    {
        var vm = Vm();
        await vm.OpenProjectAsync("/jobs/demo");
        await vm.RevealWorkAsync(_main.Id);
        vm.SelectedWorkVersion = vm.WorkVersions.Single(v => v.Number == 2);
        _api.Nodes.Add(Make.Node("work", _animation.Id, "cleanup", "maya"));
        await vm.RefreshCommand.ExecuteAsync(null);
        Assert.Equal(["blocking", "cleanup", "main"], vm.Works.Select(w => w.Label));
        Assert.Equal("main", vm.SelectedWork!.Label);
        Assert.Equal(2, vm.SelectedWorkVersion!.Number);
        Assert.Equal(_animation.Id, vm.SelectedTreeItem!.Id);
    }

    [Fact]
    public void Theme_cycles_and_is_saved()
    {
        var applied = new List<string>();
        var vm = Vm();
        vm.ApplyTheme = applied.Add;
        vm.ToggleThemeCommand.Execute(null);
        vm.ToggleThemeCommand.Execute(null);
        vm.ToggleThemeCommand.Execute(null);
        Assert.Equal(["dark", "light", "system"], applied);
    }

    [Fact]
    public void Friendly_errors()
    {
        Assert.Equal("record not found: x", MainWindowViewModel.Friendly(new SidecarRpcException(-32003, "record not found: x", "RecordNotFound", null)));
        Assert.Contains("not running", MainWindowViewModel.Friendly(new SidecarTransportException(null, "refused")));
    }
}

public sealed class SettingsTests
{
    [Fact]
    public void Round_trips_through_json_with_snake_case_keys()
    {
        using var tmp = new TempDir();
        var path = tmp.Sub("cfg/hub.json");
        var settings = HubSettings.Load(path);
        Assert.Null(settings.Python);
        settings.Python = "/venv/bin/python";
        settings.DccExecutables["Maya"] = "/opt/maya/bin/maya";
        settings.Save();
        var text = File.ReadAllText(path);
        Assert.Contains("\"dcc_executables\"", text);
        Assert.Contains("\"recent_projects\"", text);
        var again = HubSettings.Load(path);
        Assert.Equal("/venv/bin/python", again.Python);
        Assert.Equal("/opt/maya/bin/maya", again.DccExecutables["maya"]); // case-insensitive keys
    }

    [Fact]
    public void A_broken_file_gives_defaults()
    {
        using var tmp = new TempDir();
        var path = tmp.Sub("hub.json");
        File.WriteAllText(path, "{ nope");
        var settings = HubSettings.Load(path);
        Assert.Empty(settings.RecentProjects);
        Assert.Equal("system", settings.Theme);
    }

    [Fact]
    public void Recent_list_is_capped()
    {
        var settings = new HubSettings();
        for (var i = 0; i < 15; i++)
            settings.AddRecent(Path.Combine(Path.GetTempPath(), $"p{i}"));
        Assert.Equal(HubSettings.MaxRecent, settings.RecentProjects.Count);
        Assert.EndsWith("p14", settings.RecentProjects[0]);
    }

    [Fact]
    public void Settings_panel_saves_dcc_paths()
    {
        using var tmp = new TempDir();
        var settings = HubSettings.Load(tmp.Sub("hub.json"));
        var vm = new SettingsViewModel(settings) { Nuke = "  /usr/local/Nuke15.1v3/Nuke15.1 ", Python = "/py" };
        vm.SaveCommand.Execute(null);
        Assert.Equal("/usr/local/Nuke15.1v3/Nuke15.1", settings.DccExecutables["nuke"]);
        Assert.False(settings.DccExecutables.ContainsKey("maya"));
        Assert.Contains("Restart", vm.Message);
        Assert.Equal("/py", HubSettings.Load(tmp.Sub("hub.json")).Python);
    }

    [Fact]
    public void Command_line_arguments()
    {
        var args = HubArguments.Parse(["/jobs/demo", "--python", "/py", "--focus", "abc", "--no-attach"]);
        Assert.Equal("/jobs/demo", args.Project);
        Assert.Equal("/py", args.Python);
        Assert.Equal("abc", args.Focus);
        Assert.True(args.NoAttach);
        Assert.Throws<ArgumentException>(() => HubArguments.Parse(["--python"]));
        Assert.Throws<ArgumentException>(() => HubArguments.Parse(["--bogus"]));
        Assert.Throws<ArgumentException>(() => HubArguments.Parse(["a", "b"]));
    }
}
