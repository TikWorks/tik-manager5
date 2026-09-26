using System.Diagnostics;
using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;

namespace Tik.Hub.Tests;

public sealed class TreeBuilderTests
{
    [Fact]
    public void Folders_come_before_tasks_and_labels_sort_case_insensitively()
    {
        var project = Make.Node("project", null, "Demo");
        var shots = Make.Node("folder", project.Id, "shots", "sequence");
        var assets = Make.Node("folder", project.Id, "Assets", "asset");
        var topTask = Make.Node("task", project.Id, "admin", "admin");
        var sh20 = Make.Node("folder", shots.Id, "SH020", "shot");
        var sh10 = Make.Node("folder", shots.Id, "SH010", "shot");
        var anim = Make.Node("task", sh10.Id, "anim", "animation");
        var layout = Make.Node("task", sh10.Id, "Layout", "layout");
        var workB = Make.Node("work", anim.Id, "blocking", "maya");
        var workA = Make.Node("work", anim.Id, "Alt", "houdini");
        var product = Make.Node("product", anim.Id, "animCache", "alembic");

        var tree = TreeBuilder.Build([project, shots, assets, topTask, sh20, sh10, anim, layout, workB, workA, product]);

        Assert.Equal(["Assets", "shots", "admin"], tree.Roots.Select(r => r.Label));
        var shotsItem = tree.Roots[1];
        Assert.Equal(["SH010", "SH020"], shotsItem.Children.Select(c => c.Label));
        Assert.Equal(["anim", "Layout"], shotsItem.Children[0].Children.Select(c => c.Label));
        Assert.Equal(["Alt", "blocking"], tree.Works(anim.Id).Select(w => w.Label));
        Assert.Equal(["animCache"], tree.Products(anim.Id).Select(p => p.Label));
        Assert.Equal(anim.Id, tree.TaskOfWork[workB.Id]);
        Assert.Empty(tree.Works(layout.Id));
        Assert.Equal("Demo  ›  shots  ›  SH010  ›  anim", tree.Items[anim.Id].Breadcrumb);
        Assert.True(tree.Items[anim.Id].IsTask);
    }

    [Fact]
    public void Orphans_and_deleted_nodes_are_dropped_with_their_subtree()
    {
        var project = Make.Node("project", null, "Demo");
        var gone = Make.Node("folder", project.Id, "Old", "asset", deleted: true);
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

public sealed class VersionOrderingTests
{
    [Fact]
    public void Newest_first_by_claimed_number_not_by_clock()
    {
        var work = Make.Id();
        // Machine clocks disagree: v3 claims an earlier timestamp than v1.
        var v1 = Make.Version(work, 1, "2026-09-26T12:00:00Z");
        var v3 = Make.Version(work, 3, "2026-09-26T08:00:00Z");
        var v2 = Make.Version(work, 2, "2026-09-27T00:00:00Z");
        var v10 = Make.Version(work, 10, "2020-01-01T00:00:00Z");
        var sorted = VersionOrdering.NewestFirst([v1, v3, v2, v10]);
        Assert.Equal([10, 3, 2, 1], sorted.Select(v => v.Record.BodyInt("number")));
    }

    [Fact]
    public void Version_view_model_formats_its_fields()
    {
        var vm = new VersionViewModel(Make.Version(Make.Id(), 7));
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
    private readonly TreeNode _project, _shot, _anim, _layout, _main, _blocking, _cache;

    public MainWindowViewModelTests()
    {
        _project = Make.Node("project", null, "Demo");
        _shot = Make.Node("folder", _project.Id, "SH010", "shot");
        _anim = Make.Node("task", _shot.Id, "anim", "animation");
        _layout = Make.Node("task", _shot.Id, "layout", "layout");
        _main = Make.Node("work", _anim.Id, "main", "maya");
        _blocking = Make.Node("work", _anim.Id, "blocking", "maya");
        _cache = Make.Node("product", _anim.Id, "animCache", "alembic");
        _api.Nodes.AddRange([_project, _shot, _anim, _layout, _main, _blocking, _cache]);
        _api.Versions[_main.Id] = [Make.Version(_main.Id, 1), Make.Version(_main.Id, 3), Make.Version(_main.Id, 2)];
        _api.Presence[_main.Id] = [Make.Presence("Anil", "live")];
        var pub1 = new PublishDetail(Make.Record("publish", _cache.Id, new { number = 1, author = "arda" }), false, false,
            [new PublishElement("cache", "a/v001/anim.abc", "/jobs/demo/a/v001/anim.abc", true, 2048, "x", true)], [], null);
        var pub2 = new PublishDetail(Make.Record("publish", _cache.Id, new { number = 2, author = "arda" }), true, false, [],
            [new PublishInput(Make.Id(), 4, Make.Id(), "heroGeo")], null);
        _api.Publishes[_cache.Id] = new PublishDetailsResult(pub2.Record.Id, [pub1, pub2]);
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
    public async Task Selecting_a_task_lists_works_versions_products_and_presence()
    {
        var vm = Vm();
        await vm.OpenProjectAsync("/jobs/demo");
        vm.SelectedTreeItem = vm.Tree.Items[_anim.Id];
        await vm.LastLoad;

        Assert.Equal("anim", vm.TaskTitle);
        Assert.Equal("SH010", vm.TaskBreadcrumb);
        Assert.Equal(["blocking", "main"], vm.Works.Select(w => w.Label));
        Assert.Equal("blocking", vm.SelectedWork!.Label);
        Assert.Empty(vm.Versions);

        vm.SelectedWork = vm.Works.Single(w => w.Label == "main");
        await vm.LastLoad;
        Assert.Equal(["v003", "v002", "v001"], vm.Versions.Select(v => v.NumberText));
        Assert.Equal("v003", vm.SelectedVersion!.NumberText);

        var main = vm.Works.Single(w => w.Label == "main");
        Assert.True(main.HasPresence);
        Assert.Equal("Open by Anil", main.PresenceSummary);
        Assert.Equal("Anil (ws-anil) has had this open in Maya since 10:02", main.Presence.Single().Label);
        Assert.All(vm.Versions, v => Assert.False(v.IsOpenByOthers));

        var v2 = vm.Versions.Single(v => v.Number == 2);
        _api.Presence[_main.Id] = [Make.Presence("Anil", "live") with { VersionId = v2.Id, VersionNumber = 2 }, Make.Presence("Old", "stale") with { VersionId = v2.Id }];
        await vm.RefreshPresenceAsync();
        Assert.Equal("Anil", v2.OpenBy);
        Assert.Equal("Anil (ws-anil) has had v002 open in Maya since 10:02", main.Presence[0].Label);

        Assert.Equal(["animCache"], vm.Products.Select(p => p.Label));
        Assert.Equal(["v002", "v001"], vm.Publishes.Select(p => p.NumberText));
        Assert.True(vm.SelectedPublish!.IsLive);
        Assert.Equal(["heroGeo v004"], vm.SelectedPublish.Inputs);
        Assert.Equal("2.0 KB", vm.Publishes[1].Elements.Single().Size);
    }

    [Fact]
    public async Task Selecting_a_folder_clears_the_task_panel()
    {
        var vm = Vm();
        await vm.OpenProjectAsync("/jobs/demo");
        vm.SelectedTreeItem = vm.Tree.Items[_anim.Id];
        await vm.LastLoad;
        vm.SelectedTreeItem = vm.Tree.Items[_shot.Id];
        await vm.LastLoad;
        Assert.False(vm.HasTask);
        Assert.Empty(vm.Works);
        Assert.Empty(vm.Versions);
    }

    [Fact]
    public async Task Search_finds_works_by_folder_and_opens_a_hit()
    {
        var vm = Vm();
        await vm.OpenProjectAsync("/jobs/demo");
        vm.SearchText = "sh010";
        await vm.LastLoad;
        Assert.True(vm.IsSearchActive);
        Assert.Equal("2 works", vm.SearchSummary);
        var hit = vm.SearchResults.Single(h => h.Label == "main");
        Assert.Equal("SH010  ›  anim", hit.Where);
        Assert.Equal("v003", hit.Latest);

        await vm.OpenSearchHitCommand.ExecuteAsync(hit);
        Assert.False(vm.IsSearchActive);
        Assert.Same(vm.Tree.Items[_anim.Id], vm.SelectedTreeItem);
        Assert.Equal("main", vm.SelectedWork!.Label);
        Assert.Equal(3, vm.SelectedVersion!.Number);

        vm.SearchText = "nothing-like-this";
        await vm.LastLoad;
        Assert.Empty(vm.SearchResults);
        Assert.StartsWith("Nothing matches", vm.SearchSummary);
        vm.ClearSearchCommand.Execute(null);
        Assert.False(vm.IsSearchActive);
    }

    [Fact]
    public async Task Pasting_a_scene_path_jumps_to_its_version()
    {
        var v2 = _api.Versions[_main.Id].Single(v => v.Record.BodyInt("number") == 2);
        _api.Locations[v2.Record.Id] = new VersionLocation(v2.Record.Id, _main.Id, 2, "a/main_v002.ma", "/jobs/demo/a/main_v002.ma");
        var vm = Vm();
        await vm.OpenProjectAsync("/jobs/demo");
        await vm.SearchAsync("/jobs/demo/a/main_v002.ma");
        Assert.Equal("main", vm.SelectedWork!.Label);
        Assert.Equal(2, vm.SelectedVersion!.Number);
        Assert.Equal("main_v002.ma is v002", vm.SearchSummary);
    }

    [Fact]
    public async Task Focus_by_version_id_selects_it()
    {
        var v1 = _api.Versions[_main.Id].Single(v => v.Record.BodyInt("number") == 1);
        _api.Locations[v1.Record.Id] = new VersionLocation(v1.Record.Id, _main.Id, 1, "a/main_v001.ma", "/jobs/demo/a/main_v001.ma");
        var vm = Vm();
        await vm.OpenProjectAsync("/jobs/demo");
        await vm.FocusAsync(v1.Record.Id);
        Assert.Equal(1, vm.SelectedVersion!.Number);
        await vm.FocusAsync("not-an-id"); // ignored
        Assert.Equal(1, vm.SelectedVersion!.Number);
    }

    [Fact]
    public async Task Open_in_dcc_starts_the_resolved_executable_on_the_scene()
    {
        using var tmp = new TempDir();
        var scene = tmp.Sub("main_v003.ma");
        File.WriteAllText(scene, "maya scene");
        var v3 = _api.Versions[_main.Id].Single(v => v.Record.BodyInt("number") == 3);
        _api.Locations[v3.Record.Id] = new VersionLocation(v3.Record.Id, _main.Id, 3, "a/main_v003.ma", scene);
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
        var v3 = _api.Versions[_main.Id].Single(v => v.Record.BodyInt("number") == 3);
        _api.Locations[v3.Record.Id] = new VersionLocation(v3.Record.Id, _main.Id, 3, "a/main_v003.ma", scene);
        var vm = Vm(resolver: new DccResolver(new Dictionary<string, string>(), new FakeFileSystem(), HostOs.Linux, _ => null));
        await vm.OpenProjectAsync("/jobs/demo");
        await vm.RevealWorkAsync(_main.Id);
        await vm.OpenInDccCommand.ExecuteAsync(null);
        Assert.Empty(_started);
        Assert.Contains("Maya was not found", vm.Error);
        Assert.Contains("dcc_executables.maya", vm.Error);
    }

    [Fact]
    public async Task Open_in_dcc_refuses_a_missing_scene_file()
    {
        var v3 = _api.Versions[_main.Id].Single(v => v.Record.BodyInt("number") == 3);
        _api.Locations[v3.Record.Id] = new VersionLocation(v3.Record.Id, _main.Id, 3, "a/x.ma", "/nonexistent/x.ma");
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
        vm.RevealVersionCommand.Execute(null);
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
        vm.SelectedVersion = vm.Versions.Single(v => v.Number == 2);
        _api.Nodes.Add(Make.Node("work", _anim.Id, "cleanup", "maya"));
        await vm.RefreshCommand.ExecuteAsync(null);
        Assert.Equal(["blocking", "cleanup", "main"], vm.Works.Select(w => w.Label));
        Assert.Equal("main", vm.SelectedWork!.Label);
        Assert.Equal(2, vm.SelectedVersion!.Number);
        Assert.Equal(_anim.Id, vm.SelectedTreeItem!.Id);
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
