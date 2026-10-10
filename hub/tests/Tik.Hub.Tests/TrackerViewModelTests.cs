using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;

namespace Tik.Hub.Tests;

/// <summary>Project Settings (Production tracker), Sync with Kitsu and the tree badge, over the in-memory fake.</summary>
public sealed class TrackerViewModelTests
{
    private static async Task<(FakeHubApi Api, MainWindowViewModel Vm)> Open(Action<FakeHubApi>? setup = null)
    {
        var api = new FakeHubApi();
        var project = Make.Node("project", null, "Sintel");
        api.Nodes.Add(project);
        api.Nodes.Add(Make.Node("subproject", project.Id, "Assets", "asset") with
        {
            Trackers = [new("kitsu", "Kitsu", "root", "assets", "Assets")],
        });
        api.Nodes.Add(Make.Node("subproject", project.Id, "Library", "asset"));
        setup?.Invoke(api);
        var vm = new MainWindowViewModel(api, new HubSettings(), start: _ => { });
        Assert.True(await vm.OpenProjectAsync("/jobs/sintel"));
        return (api, vm);
    }

    private static async Task Submit(DialogViewModel dialog)
    {
        await dialog.SubmitCommand.ExecuteAsync(null);
        await dialog.LastSubmit;
    }

    [Fact]
    public async Task Linked_rows_carry_a_badge_and_unlinked_ones_do_not()
    {
        var (_, vm) = await Open();
        var assets = vm.Tree.Items.Values.Single(i => i.Label == "Assets");
        var library = vm.Tree.Items.Values.Single(i => i.Label == "Library");
        Assert.Equal(("Kitsu", true), (assets.TrackerBadge, assets.HasTracker));
        Assert.Contains("Linked to Kitsu", assets.TrackerTip);
        Assert.False(library.HasTracker);
        Assert.False(vm.IsTrackerLinked); // the project itself is not linked yet
        Assert.False(vm.SyncTrackerCommand.CanExecute(null));
    }

    [Fact]
    public async Task Settings_log_in_pick_a_project_and_link()
    {
        var (api, vm) = await Open();
        vm.ProjectSettingsCommand.Execute(null);
        var settings = Assert.IsType<ProjectSettingsDialogViewModel>(vm.Dialog);
        await settings.Loading;
        Assert.False(settings.IsLinked);
        Assert.True(settings.ShowLoginFields);

        // Save needs a Kitsu project, picked after Connect.
        settings.Url = "https://kitsu.example.test";
        await Submit(settings);
        Assert.Equal("Connect, then pick the Kitsu project to link.", settings.Error);

        // A wrong password is refused, in the dialog.
        settings.Email = "arda@studio.test";
        settings.Password = "nope";
        await settings.ConnectCommand.ExecuteAsync(null);
        await settings.LastConnect;
        Assert.Contains("wrong login or password", settings.Error);

        settings.Password = "secret";
        await settings.ConnectCommand.ExecuteAsync(null);
        await settings.LastConnect;
        Assert.Equal("", settings.Error);
        Assert.Equal("", settings.Password); // not kept in memory once used
        Assert.Equal(["Sintel Shorts", "Archive 2024"], settings.Projects.Select(p => p.Name));
        Assert.Equal("Sintel Shorts", settings.SelectedProject?.Name); // the first open one
        settings.PublishStatus = "Waiting For Approval";
        await Submit(settings);
        Assert.Null(vm.Dialog);
        Assert.Contains("tracker.link kp-1 push=True status=Waiting For Approval", api.Calls);
        Assert.StartsWith("Linked to Kitsu project “Sintel Shorts”", vm.Status);
        Assert.True(vm.IsTrackerLinked);
        Assert.Equal("Sync with Kitsu", vm.SyncTrackerText);
        Assert.Contains(vm.MenuFor(null), e => e.Header == "Sync with Kitsu…");

        // Open again: the link and the saved login are shown; statuses come from Kitsu.
        vm.ProjectSettingsCommand.Execute(null);
        settings = Assert.IsType<ProjectSettingsDialogViewModel>(vm.Dialog);
        await settings.Loading;
        Assert.True(settings.IsLinked);
        Assert.False(settings.ShowLoginFields);
        Assert.Equal("Waiting For Approval", settings.PublishStatus);
        Assert.Contains("Waiting For Approval", settings.Statuses);
        Assert.StartsWith("Linked to Kitsu project “Sintel Shorts”: 5 subprojects, 8 tasks, 12 categories linked.", settings.LinkSummary);

        await settings.UnlinkCommand.ExecuteAsync(null);
        Assert.Null(vm.Dialog);
        Assert.StartsWith("Unlinked from Kitsu", vm.Status);
        await Ui_Until(() => !vm.IsTrackerLinked);
    }

    private static async Task Ui_Until(Func<bool> ok)
    {
        for (var i = 0; i < 100 && !ok(); i++)
            await Task.Delay(10);
        Assert.True(ok());
    }

    [Fact]
    public async Task Sync_previews_then_applies_and_posts_waiting_publishes()
    {
        var (api, vm) = await Open(api =>
        {
            api.KitsuLogin = "arda@studio.test";
            api.KitsuLink = new ProjectLink("kitsu", "https://kitsu.example.test", "kp-1", "Sintel Shorts", true, "");
            api.Nodes[0] = api.Nodes[0] with { Trackers = [new("kitsu", "Kitsu", "project", "kp-1", "Sintel Shorts")] };
            api.PendingPushes = 1;
            api.SyncChanges.Add(new SyncChange("create", "subproject", "asset_type", "at-1", "Characters", "Assets/Characters", "New subproject (asset type Characters)", null));
            api.SyncChanges.Add(new SyncChange("link", "subproject", "root", "assets", "Assets", "Assets", "Link the existing subproject", Make.Id()));
            api.SyncFindings.Add(new SyncFinding("canceled", "Assets/Props/Old Tree", "Kitsu asset Old Tree is cancelled; not created.", "a-4", null));
        });
        Assert.True(vm.IsTrackerLinked);
        vm.SyncTrackerCommand.Execute(null);
        var sync = Assert.IsType<TrackerSyncDialogViewModel>(vm.Dialog);
        await sync.Loading;
        Assert.Equal("Sync with Kitsu", sync.Title);
        Assert.Equal(["+", "="], sync.Rows.Select(r => r.Marker));
        Assert.Single(sync.Findings);
        Assert.Equal("Apply 2 changes", sync.SubmitText);
        Assert.StartsWith("From Kitsu project “Sintel Shorts”: 1 new, 1 to link, 0 to update.", sync.Summary);
        Assert.True(sync.HasPending);
        Assert.Equal(["tracker.sync dry_run=True"], api.Calls.Where(c => c.StartsWith("tracker.")));

        await Submit(sync);
        Assert.Null(vm.Dialog);
        Assert.Equal("Synced with Kitsu: 2 changes applied; 1 publish posted", vm.Status);
        Assert.Contains("tracker.sync dry_run=False", api.Calls);
        Assert.Contains("tracker.push", api.Calls);

        // Nothing left: the preview says so and Close does nothing.
        vm.SyncTrackerCommand.Execute(null);
        sync = Assert.IsType<TrackerSyncDialogViewModel>(vm.Dialog);
        await sync.Loading;
        Assert.Equal("Close", sync.SubmitText);
        Assert.StartsWith("Nothing to change", sync.Summary);
        await Submit(sync);
        Assert.Equal("Already in sync with Kitsu", vm.Status);
    }

    [Fact]
    public async Task Sync_says_when_kitsu_cannot_be_reached_and_writes_nothing()
    {
        var (api, vm) = await Open(api =>
        {
            api.KitsuLogin = "arda@studio.test";
            api.KitsuLink = new ProjectLink("kitsu", "https://kitsu.example.test", "kp-1", "Sintel Shorts", true, "");
            api.Nodes[0] = api.Nodes[0] with { Trackers = [new("kitsu", "Kitsu", "project", "kp-1", "Sintel Shorts")] };
            api.KitsuFailure = new SidecarRpcException(-32017, "Could not reach Kitsu at https://kitsu.example.test: connection refused", "TrackerUnavailable", null);
        });
        vm.SyncTrackerCommand.Execute(null);
        var sync = Assert.IsType<TrackerSyncDialogViewModel>(vm.Dialog);
        await sync.Loading;
        Assert.StartsWith("Could not reach Kitsu", sync.Error);
        Assert.Equal("Could not read Kitsu. Nothing was changed.", sync.Summary);
        Assert.Equal("Close", sync.SubmitText);
        await Submit(sync);
        Assert.Null(vm.Dialog);
        Assert.DoesNotContain("tracker.sync dry_run=False", api.Calls);
    }

    [Fact]
    public async Task Settings_choose_ftrack_or_flow_and_show_their_login_fields()
    {
        var (api, vm) = await Open();
        vm.ProjectSettingsCommand.Execute(null);
        var settings = Assert.IsType<ProjectSettingsDialogViewModel>(vm.Dialog);
        await settings.Loading;
        Assert.True(settings.IsKitsu && settings.CanChooseTracker);
        Assert.Equal(("KITSU ADDRESS", "Kitsu email", "Password"), (settings.AddressHeader, settings.LoginWatermark, settings.SecretWatermark));

        // Flow: a site, a script name and its key.
        settings.Url = "https://kitsu.example.test";
        settings.Email = "typed for Kitsu";
        settings.IsFlow = true;
        Assert.Equal(("flow", "Flow"), (settings.Tracker, settings.TrackerLabel));
        Assert.Equal(("FLOW SITE", "Script name", "Script key"), (settings.AddressHeader, settings.LoginWatermark, settings.SecretWatermark));
        Assert.Contains("TIK_FLOW_SCRIPT_NAME", settings.LoginHelp);
        Assert.Equal("", settings.Email); // what was typed for Kitsu does not carry over
        Assert.StartsWith("Not connected. Enter the Flow site address and your script name and script key", settings.LoginState);

        // ftrack: a server, an API user and an API key, sent as a key (not a password).
        settings.IsFtrack = true;
        Assert.Equal(("FTRACK SERVER", "API key", "FTRACK PROJECT"), (settings.AddressHeader, settings.SecretWatermark, settings.ProjectHeader));
        Assert.Equal("Post a version and a note to the category's ftrack task", settings.PushText);
        settings.Url = "https://studio.ftrackapp.test";
        settings.Email = "arda";
        settings.Password = "nope";
        await settings.ConnectCommand.ExecuteAsync(null);
        await settings.LastConnect;
        Assert.Contains("refused", settings.Error);
        Assert.Contains("tracker.login ftrack https://studio.ftrackapp.test arda password=False token=True", api.Calls);
        settings.Password = "secret";
        await settings.ConnectCommand.ExecuteAsync(null);
        await settings.LastConnect;
        Assert.Equal("", settings.Error);
        Assert.Equal("Sintel Shorts", settings.SelectedProject?.Name);
        await Submit(settings);
        Assert.Null(vm.Dialog);
        Assert.Contains("tracker.link ftrack kp-1 push=True status=", api.Calls);
        Assert.StartsWith("Linked to ftrack project “Sintel Shorts”", vm.Status);
        Assert.Equal("Sync with ftrack", vm.SyncTrackerText);

        // Open again: ftrack is chosen and locked until Unlink.
        vm.ProjectSettingsCommand.Execute(null);
        settings = Assert.IsType<ProjectSettingsDialogViewModel>(vm.Dialog);
        await settings.Loading;
        Assert.True(settings.IsFtrack && settings.IsLinked);
        Assert.False(settings.CanChooseTracker);
        Assert.Equal("https://studio.ftrackapp.test", settings.Url);
        await settings.CancelCommand.ExecuteAsync(null);

        // Sync asks ftrack, not Kitsu.
        vm.SyncTrackerCommand.Execute(null);
        var sync = Assert.IsType<TrackerSyncDialogViewModel>(vm.Dialog);
        await sync.Loading;
        Assert.Equal("Sync with ftrack", sync.Title);
        Assert.Contains("tracker.sync ftrack dry_run=True", api.Calls);
        Assert.Contains("on ftrack", sync.Reassurance);
    }
}
