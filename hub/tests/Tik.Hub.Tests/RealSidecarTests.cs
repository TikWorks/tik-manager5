using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;

namespace Tik.Hub.Tests;

/// <summary>
/// Against a real sidecar started from the checkout's Python (skipped when none is found;
/// set TIK_HUB_TEST_PYTHON to point at one with the engine installed).
/// </summary>
public sealed class RealSidecarTests
{
    [SkippableFact]
    public async Task Launches_and_serves_a_project_made_with_tik_init()
    {
        Engine.SkipIfMissing();
        using var tmp = new TempDir();
        var root = tmp.Sub("demo");
        Engine.Tik("init", root, "--name", "Demo", "--user", "arda");

        await using var connection = await SidecarConnection.ConnectAsync(Engine.Options(tmp.Sub("run")));
        Assert.True(connection.Owned);
        Assert.Equal(1, connection.Hello.ProtocolVersion);
        Assert.True(File.Exists(Path.Combine(tmp.Sub("run"), "sidecar.json")));

        var client = connection.Client;
        var opened = await client.CallAsync<OpenProjectResult>("project.open", new { projectRoot = root });
        Assert.NotNull(opened);
        var project = Assert.Single(opened.Projects);
        Assert.Equal("Demo", project.BodyString("name"));
        var h = opened.Handle;
        var folder = await client.CallAsync<RecordDto>("create.folder", new { handle = h, parentId = project.Id, name = "SH010", folderType = "shot" });
        var task = await client.CallAsync<RecordDto>("create.task", new { handle = h, parentId = folder!.Id, name = "anim", step = "animation" });
        await client.CallAsync<RecordDto>("create.work", new { handle = h, taskId = task!.Id, name = "main", dcc = "maya" });

        var tree = TreeBuilder.Build((await client.CallAsync<TreeResult>("project.tree", new { handle = h }))!.Nodes);
        var shot = Assert.Single(tree.Roots);
        Assert.Equal("SH010", shot.Label);
        Assert.Equal("anim", Assert.Single(shot.Children).Label);
        Assert.Equal("main", Assert.Single(tree.Works(task.Id)).Label);

        var err = await Assert.ThrowsAsync<SidecarRpcException>(() =>
            client.CallRawAsync("versions.details", new { handle = h, workId = task.Id }));
        Assert.Equal("WrongKind", err.Type);
        var unknown = await Assert.ThrowsAsync<SidecarRpcException>(() => client.CallRawAsync("project.tree", new { handle = "p-0000" }));
        Assert.Equal(-32020, unknown.Code);
    }

    [SkippableFact]
    public async Task A_second_hub_attaches_to_the_running_sidecar()
    {
        Engine.SkipIfMissing();
        using var tmp = new TempDir();
        await using var first = await SidecarConnection.ConnectAsync(Engine.Options(tmp.Sub("run")));
        await using var second = await SidecarConnection.ConnectAsync(Engine.Options(tmp.Sub("run")) with { AllowAttach = true });
        Assert.False(second.Owned);
        Assert.Equal(first.Client.Port, second.Client.Port);
    }

    [SkippableFact]
    public async Task Hub_api_reads_the_sample_project_end_to_end()
    {
        Engine.SkipIfMissing();
        using var tmp = new TempDir();
        var root = tmp.Sub("show");
        var sample = Engine.BuildSample(root);
        var animWork = sample.GetProperty("anim_work_id").GetString()!;

        await using var api = new SidecarHubApi(Engine.Options(tmp.Sub("run")));
        var opened = await api.OpenProjectAsync(root);
        Assert.Equal("Demo Show", opened.Projects[0].BodyString("name"));

        var versions = await api.VersionsAsync(animWork);
        Assert.Equal([1, 2, 3, 4, 5, 6], versions.Select(v => v.Record.BodyInt("number")));
        Assert.All(versions, v => Assert.True(v.SceneExists));
        Assert.All(versions, v => Assert.True(File.Exists(v.ThumbnailPath)));
        Assert.True(versions[^1].Published);

        var product = sample.GetProperty("hero_geo_product_id").GetString()!;
        var publishes = await api.PublishesAsync(product);
        Assert.Equal(2, publishes.Publishes.Count);
        Assert.Equal(publishes.LiveId, publishes.Publishes[1].Record.Id);
        Assert.All(publishes.Publishes[0].Elements, e => Assert.True(e.Exists));

        var who = await api.WhoHasOpenAsync([animWork]);
        Assert.Equal(["Anil Demir", "Mia Chen"], who[animWork].Select(o => o.Name).Order());
        Assert.All(who[animWork], o => Assert.Equal("assumed", o.State)); // first sight
        Engine.Heartbeat(root);
        who = await api.WhoHasOpenAsync([animWork]);
        Assert.All(who[animWork], o => Assert.Equal("live", o.State));

        var hits = await api.SearchWorksAsync("SH0010");
        Assert.Equal(4, hits.Hits.Count); // anim main + blocking, lighting, comp
        var scene = sample.GetProperty("anim_scene").GetString()!;
        var located = await api.ContextForPathAsync(scene);
        Assert.Equal(6, located!.Number);
        Assert.Equal(animWork, located.WorkId);

        // The live-refresh long poll sees records the DCC panel writes.
        Assert.False(await api.WaitForChangesAsync(0));
        Engine.Run("-c",
            "import sys; from tik.engine import Engine, Principal; "
            + "e = Engine.open(sys.argv[1], Principal('anil', 'Anil', 'user'), host='ws-anil'); "
            + "e.create_folder(sys.argv[2], 'SH0030', 'shot')",
            root, sample.GetProperty("project_id").GetString()!);
        Assert.True(await api.WaitForChangesAsync(5000));
        Assert.Contains(await api.TreeAsync(), n => n.Label == "SH0030");
    }

    [SkippableFact]
    public async Task Recovers_when_the_sidecar_goes_away()
    {
        Engine.SkipIfMissing();
        using var tmp = new TempDir();
        var root = tmp.Sub("demo");
        Engine.Tik("init", root, "--name", "Demo");
        await using var api = new SidecarHubApi(Engine.Options(tmp.Sub("run")));
        await api.OpenProjectAsync(root);
        Assert.DoesNotContain(await api.TreeAsync(), n => n.Kind != "project");
        await api.Connection!.Client.CallRawAsync("engine.shutdown");
        await Task.Delay(800);
        // The next call finds the sidecar gone, launches a new one and reopens the project.
        var nodes = await api.TreeAsync();
        Assert.Equal("project", Assert.Single(nodes).Kind);
    }

    [SkippableFact]
    public async Task A_tm4_project_imported_with_tik_import_tm4_opens_in_the_hub()
    {
        Engine.SkipIfMissing();
        using var tmp = new TempDir();
        var fixtures = Path.Combine(Engine.RepoRoot!, "tests", "fixtures", "tm4");
        var root = tmp.Sub("tm4show");
        CopyTree(Path.Combine(fixtures, "clean"), root);
        Engine.Tik("import-tm4", root, "--commons", Path.Combine(fixtures, "commons"), "--principal", "arda");

        await using var api = new SidecarHubApi(Engine.Options(tmp.Sub("run")));
        var vm = new MainWindowViewModel(api, new HubSettings(), start: _ => { });
        Assert.True(await vm.OpenProjectAsync(root), vm.Error);
        Assert.NotEmpty(vm.TreeRoots);
        var workWithVersions = vm.Tree.TaskOfWork.Keys.First();
        Assert.True(await vm.RevealWorkAsync(workWithVersions));
        Assert.NotNull(vm.SelectedWork);
        var anyVersions = false;
        foreach (var work in vm.Tree.TaskOfWork.Keys)
            anyVersions |= (await api.VersionsAsync(work)).Count > 0;
        Assert.True(anyVersions);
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
