using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;

namespace Tik.Hub.Tests;

/// <summary>The inbox, assigned seats and the freelancer's banner over the in-memory fake.</summary>
public sealed class InboxViewModelTests
{
    private static InboxSubmission Submission(string id, string state, string who, string work, int number, string createdAt, string reason = "") =>
        new(id, state, reason, "seat-" + who, who, "w-" + work, work, "wv-" + id, number, "cache", ["cache"], "", createdAt,
            state == "validated", null,
            Make.Record("submission", "wv-" + id, new
            {
                entry = "cache",
                elements = new[] { new { role = "cache", name = "shot.abc", path = "package/cache/shot.abc", sha256 = "f38d3393d2774b0c9a1e", size = 3200 } },
            }, id: id),
            "gateway", null);

    private static async Task<(FakeHubApi Api, MainWindowViewModel Vm, TreeNode Task)> Open(string root = "/jobs/demo", HubSettings? settings = null)
    {
        var api = new FakeHubApi();
        var project = Make.Node("project", null, "Demo");
        var shot = Make.Node("subproject", project.Id, "SH0010", "shot");
        var task = Make.Node("task", shot.Id, "anim");
        api.Nodes.AddRange([project, shot, task]);
        // Two machines' clocks disagree: the sidecar's order (by id) is kept, not the times.
        api.Submissions.Add(Submission("s-1", "validated", "Jane Doe", "anim_Animation_jane", 1, "2026-10-10T11:40:00Z"));
        api.Submissions.Add(Submission("s-2", "quarantined", "Bob Freelance", "anim_Animation_bob", 1, "2026-10-10T09:00:00Z"));
        api.Submissions.Add(Submission("s-3", "rejected", "Jane Doe", "anim_Animation_jane", 2, "2026-10-10T10:00:00Z", "Arcs pop"));
        var vm = new MainWindowViewModel(api, settings ?? new HubSettings(), start: _ => { });
        Assert.True(await vm.OpenProjectAsync(root));
        await vm.LastInboxCheck;
        await vm.LastSeatCheck;
        return (api, vm, task);
    }

    private static async Task<InboxDialogViewModel> ShowInbox(MainWindowViewModel vm)
    {
        await vm.OpenInboxCommand.ExecuteAsync(null);
        var inbox = Assert.IsType<InboxDialogViewModel>(vm.Dialog);
        await inbox.Loading;
        await inbox.LastAction;
        return inbox;
    }

    [Theory]
    [InlineData("frame_range (frame_range): the cache stops at 1090", "frame_range: The cache stops at 1090.")]
    [InlineData("abc (alembic_check): no cache", "abc (alembic_check): No cache.")]
    [InlineData("element 'cache': shot.abc was changed", "Element 'cache': shot.abc was changed.")]
    public void Problems_read_as_sentences(string problem, string words) =>
        Assert.Equal(words, InboxWording.Problem(problem));

    [Fact]
    public async Task The_top_bar_counts_what_waits_and_the_list_keeps_the_sidecars_order()
    {
        var (api, vm, _) = await Open();
        Assert.Equal(2, vm.InboxCount);
        Assert.True(vm.ShowInbox);
        Assert.Contains("inbox.list submitted,quarantined,validated", api.Calls);
        var inbox = await ShowInbox(vm);
        Assert.Equal(["s-1", "s-2", "s-3"], inbox.Rows.Select(r => r.Id));
        Assert.Equal("3 submissions: 1 quarantined, 1 validated, 1 rejected.", inbox.Summary);
        Assert.Equal("s-1", inbox.SelectedRow?.Id); // the first that still waits
        Assert.Equal([("cache (entry)", "shot.abc", "3.1 KB", "f38d3393d277")], inbox.Files.Select(f => (f.RoleText, f.Name, f.Size, f.ShortHash)));
        Assert.True(inbox.AcceptCommand.CanExecute(null));
        Assert.Equal("Arcs pop.", inbox.Rows[2].Reason);
    }

    [Fact]
    public async Task Accept_waits_for_validation_and_a_failure_keeps_it_quarantined()
    {
        var settings = new HubSettings { PluginDirs = ["/studio/plugins"] };
        var (api, vm, _) = await Open(settings: settings);
        api.Reports["s-2"] = new ValidationReport(false, ["frame_range (frame_range): The cache stops at frame 1090"], [],
            [new ValidationStep("frame_range", "frame_range", "validator", "package", "failed", "The cache stops at frame 1090", false, false)],
            new ValidationSelection("anim", "publish_workflow is 'anim'", false), []);
        var inbox = await ShowInbox(vm);
        inbox.SelectedRow = inbox.Rows[1];
        await inbox.LastAction;
        Assert.False(inbox.AcceptCommand.CanExecute(null));
        Assert.True(inbox.ValidateSubmissionCommand.CanExecute(null));
        await inbox.ValidateSubmissionCommand.ExecuteAsync(null);
        await inbox.LastAction;
        Assert.Contains("inbox.validate s-2 /studio/plugins", api.Calls);
        Assert.Equal(["frame_range: The cache stops at frame 1090."], inbox.Problems);
        Assert.Equal("Validation failed: 1 problem. It stays quarantined.", inbox.ReportTitle);
        Assert.Equal("Workflow: “anim” (publish_workflow is 'anim').", inbox.ReportWorkflow);
        Assert.Equal("failed", Assert.Single(inbox.Steps).StateText);
        Assert.True(inbox.IsQuarantined);
        Assert.False(inbox.AcceptCommand.CanExecute(null));
        Assert.Equal("anim_Animation_bob v001 from Bob Freelance failed validation", vm.Status);
        Assert.DoesNotContain(api.Calls, c => c.StartsWith("inbox.accept", StringComparison.Ordinal));
    }

    [Fact]
    public async Task Reject_needs_a_reason_and_returns_to_the_inbox()
    {
        var (api, vm, _) = await Open();
        var inbox = await ShowInbox(vm);
        inbox.SelectedRow = inbox.Rows[1];
        await inbox.LastAction;
        inbox.RejectCommand.Execute(null);
        var reject = Assert.IsType<RejectSubmissionDialogViewModel>(vm.Dialog);
        await reject.SubmitCommand.ExecuteAsync(null);
        Assert.Equal("Give a reason: Bob Freelance sees it and needs to know what to fix.", reject.Error);
        Assert.DoesNotContain(api.Calls, c => c.StartsWith("inbox.reject", StringComparison.Ordinal));
        reject.Reason = "  Wrong frame range  ";
        Assert.Equal("", reject.Error);
        await reject.SubmitCommand.ExecuteAsync(null);
        Assert.Contains("inbox.reject s-2 Wrong frame range", api.Calls);
        Assert.Same(inbox, vm.Dialog);
        Assert.Equal("rejected", inbox.Detail?.State);
        Assert.False(inbox.RejectCommand.CanExecute(null)); // final
        Assert.Equal(1, vm.InboxCount);
        Assert.Equal("Rejected anim_Animation_bob v001 from Bob Freelance", vm.Status);

        // Cancel goes back too, writing nothing.
        inbox.SelectedRow = inbox.Rows[0];
        await inbox.LastAction;
        inbox.RejectCommand.Execute(null);
        await Assert.IsType<RejectSubmissionDialogViewModel>(vm.Dialog).CancelCommand.ExecuteAsync(null);
        Assert.Same(inbox, vm.Dialog);
        Assert.Equal("validated", inbox.Detail?.State);
    }

    [Fact]
    public async Task Accepting_makes_it_live()
    {
        var (api, vm, _) = await Open();
        var inbox = await ShowInbox(vm);
        await inbox.AcceptCommand.ExecuteAsync(null);
        await inbox.LastAction;
        Assert.Contains("inbox.accept s-1", api.Calls);
        Assert.True(inbox.IsLive);
        Assert.Equal("Live as publish version v003 of anim_Animation_jane.", inbox.LiveText);
        Assert.True(inbox.ShowPublishVersionCommand.CanExecute(null));
        Assert.False(inbox.ValidateSubmissionCommand.CanExecute(null));
        Assert.Equal(1, vm.InboxCount);
    }

    [Fact]
    public async Task A_task_lists_its_assigned_seats()
    {
        var api = new FakeHubApi();
        var project = Make.Node("project", null, "Demo");
        var task = Make.Node("task", project.Id, "anim");
        var other = Make.Node("task", project.Id, "light");
        api.Nodes.AddRange([project, task, other]);
        api.Assignments.Add(new Assignment("a-1", task.Id, "anim", "seat-1", "Jane Doe", "external", "jane@example.com",
            ["read_meta", "read_files", "write_work_versions", "submit"], [], "arda", "2026-09-01T10:00:00Z", false));
        api.Assignments.Add(new Assignment("a-2", task.Id, "anim", "seat-2", "Bob", "external", "", ["read_meta"], [], "arda", "2026-09-01T10:00:00Z", true));
        var vm = new MainWindowViewModel(api, new HubSettings(), start: _ => { });
        Assert.True(await vm.OpenProjectAsync("/jobs/demo"));
        vm.SelectedTreeItem = vm.Tree.Items[task.Id];
        await vm.LastAssignmentsLoad;
        Assert.True(vm.ShowSelectionAssignments);
        var row = Assert.Single(vm.SelectionAssignments); // the ended one is not shown
        Assert.Equal("Jane Doe", row.Name);
        Assert.StartsWith("freelancer seat  ·  jane@example.com  ·  assigned by arda at ", row.Detail);
        Assert.Equal("sees the task and pulls its inputs, saves work versions and submits publishes to the inbox", row.Capabilities);
        vm.SelectedTreeItem = vm.Tree.Items[other.Id];
        await vm.LastAssignmentsLoad;
        Assert.False(vm.ShowSelectionAssignments);
    }

    [Fact]
    public async Task A_seat_sandbox_shows_who_the_freelancer_works_as_and_their_submissions()
    {
        var api = new FakeHubApi();
        var project = Make.Node("project", null, "Demo");
        api.Nodes.Add(project);
        api.Submissions.Add(Submission("s-1", "quarantined", "seat-jane", "anim_Animation_jane", 1, "2026-10-10T11:40:00Z", "held for validation"));
        api.Seats.Add(new SeatStatus("demo", "https://gw.studio.example", "p-1", "Demo Show", "seat-jane", "Jane Doe", "/home/jane/TikSeats/demo",
            true, "connected", "", [], [
                new SeatSubmission("s-1", "wv-s-1", "cache", ["cache"], "", "", "rejected", "Arcs pop at 1040", null),
                new SeatSubmission("s-9", "wv-9", "cache", ["cache"], "", "", "quarantined", "held for validation", null),
            ]));
        var vm = new MainWindowViewModel(api, new HubSettings(), start: _ => { });
        Assert.True(await vm.OpenProjectAsync("/home/jane/TikSeats/demo/"));
        await vm.LastSeatCheck;
        Assert.True(vm.IsSeatSandbox);
        Assert.False(vm.ShowInbox);
        Assert.Equal("Working as Jane Doe for Demo Show — only your assigned tasks are shown", vm.SeatBanner);
        Assert.Equal("Studio gateway connected", vm.SeatConnection);
        Assert.Equal(
            [("anim_Animation_jane v001", "rejected", "Arcs pop at 1040."), ("Submission of cache (pull to see its work)", "quarantined", "")],
            vm.SeatSubmissions.Select(s => (s.What, s.Badge, s.Reason)));
        Assert.Contains("seat.status False", api.Calls);
        Assert.Contains("seat.status True", api.Calls);

        // Another folder is a studio project: no banner.
        Assert.True(await vm.OpenProjectAsync("/jobs/demo"));
        await vm.LastSeatCheck;
        Assert.False(vm.IsSeatSandbox);
        Assert.True(vm.ShowInbox);
    }
}
