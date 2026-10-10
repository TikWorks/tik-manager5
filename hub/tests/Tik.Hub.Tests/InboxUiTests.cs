using Avalonia.Controls;
using Avalonia.Headless.XUnit;
using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;
using Tik.Hub.Views;

namespace Tik.Hub.Tests;

/// <summary>
/// The studio's inbox and freelancers' seats through the real window, a real sidecar and a
/// real gateway (sample_project.py inbox): two freelancers joined and submitted three
/// publishes. The top bar counts what waits; the inbox lists the submissions in the sidecar's
/// order with their state; a failing one is validated and says why in plain words; one is
/// rejected with a reason (required); the validated one is accepted, becomes the live publish
/// version and the hub jumps to it; the task shows its assigned seat. Then the freelancer's
/// hub opens her sandbox: a banner says who she works as, and her submissions' states (the
/// rejection's reason included) come from the gateway.
/// </summary>
[Collection(Ui.Collection)]
public sealed class InboxUiTests
{
    private static string Text(Window window, string name) => Ui.Named<TextBlock>(window, name).Text ?? "";

    private static Control RowById(Window window, string id) =>
        Ui.All<TreeViewItem>(window)
            .Where(t => (t.DataContext as TreeItemViewModel)?.Id == id)
            .Select(t => (Control)Ui.All<TextBlock>(t).First(b => b.Text == ((TreeItemViewModel)t.DataContext!).Label))
            .FirstOrDefault()
        ?? throw new InvalidOperationException($"no tree row {id}");

    private static async Task Select(Window window, InboxDialogViewModel inbox, string id)
    {
        Ui.Click(Ui.Item<InboxRowViewModel>(window, "InboxList", r => r.Id == id));
        await Ui.Until(() => inbox.Detail?.Id == id, $"submission {id} shown");
        await inbox.LastAction;
        Ui.Pump();
    }

    private static Dictionary<string, string> As(string user, string seatsConfig) => new()
    {
        ["USER"] = user,
        ["LOGNAME"] = user,
        ["TIK_SEATS_CONFIG"] = seatsConfig,
    };

    [AvaloniaFact]
    public async Task The_studio_validates_rejects_and_accepts_submissions_and_the_freelancer_sees_the_outcome()
    {
        if (Engine.Python is null)
        {
            Console.WriteLine($"skipped: {Engine.WhyMissing}");
            return;
        }
        using var tmp = new TempDir();
        var root = tmp.Sub("demo_show");
        Engine.BuildSample(root);
        var state = tmp.Sub("gateway");
        var sample = Engine.SampleInbox(root, state);
        string Id(string name) => sample.GetProperty(name).GetString()!;
        var (validated, failing, held) = (Id("validated"), Id("failing"), Id("held"));

        var settings = HubSettings.Load(tmp.Sub("hub.json"));
        settings.PluginDirs.Add(Id("plugins"));
        // The studio machine has joined no seats of its own.
        var options = Engine.Options(tmp.Sub("run")) with { ExtraEnvironment = As("arda", tmp.Sub("studio-seats.json")) };
        await using var api = new SidecarHubApi(options);
        await using var vm = new MainWindowViewModel(api, settings);
        var window = new MainWindow(vm) { Width = 1440, Height = 880 };
        window.Show();
        Ui.State = () => $"dialog: {vm.Dialog?.GetType().Name} “{vm.Dialog?.Error}”; hub error: “{vm.Error}”; status: “{vm.Status}”";
        Assert.True(await vm.OpenProjectAsync(root), vm.Error);
        await vm.LastInboxCheck;
        await vm.LastSeatCheck;
        Ui.Pump();

        // 1. The top bar counts the three waiting submissions; the studio is no seat sandbox.
        Assert.False(vm.IsSeatSandbox);
        Assert.True(Ui.Named<Border>(window, "InboxCount").IsEffectivelyVisible);
        Assert.Equal("3", ((TextBlock)Ui.Named<Border>(window, "InboxCount").Child!).Text);
        Assert.DoesNotContain(Ui.All<Border>(window), b => b.Name == "SeatBanner");

        // 2. The inbox lists them in the sidecar's order, each with who, what, where and state.
        Ui.Click(Ui.Named<Button>(window, "InboxButton"));
        var inbox = Assert.IsType<InboxDialogViewModel>(vm.Dialog);
        await inbox.Loading;
        await inbox.LastAction;
        Ui.Pump();
        Assert.Equal("", inbox.Error);
        Assert.Equal("Inbox", Text(window, "DialogTitle"));
        Assert.Equal("3 submissions: 2 quarantined, 1 validated.", Text(window, "InboxSummary"));
        var listed = (await api.InboxAsync()).Select(i => i.Id).ToList();
        Assert.Equal([validated, failing, held], listed);
        Assert.Equal(listed, Ui.Items<InboxRowViewModel>(window, "InboxList").Select(r => r.Id));
        Assert.Equal(
            [
                ("anim_Animation_jane v001", "Jane Doe", "validated"),
                ("anim_Animation_bob v001", "Bob Freelance", "quarantined"),
                ("anim_Animation_jane v002", "Jane Doe", "quarantined"),
            ],
            inbox.Rows.Select(r => (r.What, r.Who, r.Badge)));
        Assert.Equal("Sequences  ›  SEQ010  ›  SH0010  ›  anim  ›  Animation", inbox.Rows[0].Where);
        Assert.Equal("Sequences  ›  SEQ010  ›  SH0020  ›  anim  ›  Animation", inbox.Rows[1].Where);

        // The validated one is selected: its files, its submitter and the report that passed.
        Assert.Equal(validated, inbox.SelectedRow?.Id);
        Assert.Equal("anim_Animation_jane v001", Text(window, "InboxDetailTitle"));
        Assert.StartsWith("Submitted by Jane Doe at ", Text(window, "InboxDetailBy"));
        Assert.EndsWith(", from their work version v001.", Text(window, "InboxDetailBy"));
        Assert.Equal(
            "Validated by arda: ready to accept. Accepting publishes it as the work's live publish version.",
            Text(window, "InboxStateLine"));
        var record = (await api.InboxSubmissionAsync(validated)).Record;
        var cacheSha = record.Body.GetProperty("elements")[0].GetProperty("sha256").GetString()!;
        Assert.Equal(
            [("cache (entry)", "jane_1096.abc", cacheSha[..12]), ("preview", "jane_1096_preview.mov", "")],
            inbox.Files.Select(f => (f.RoleText, f.Name, f.Role == "cache" ? f.ShortHash : "")));
        Assert.All(inbox.Files, f => Assert.EndsWith(" KB", f.Size));
        Assert.Equal("Validation passed.", Text(window, "InboxReportTitle"));
        Assert.Equal(
            [("scene_saved", "passed"), ("alembic", "taken from the submission"), ("frame_range", "passed")],
            inbox.Steps.Select(s => (s.Step, s.StateText)));
        Assert.True(Ui.Named<Button>(window, "InboxAccept").IsEffectivelyEnabled);
        Ui.Shoot(window, "80-inbox-list");

        // 3. Bob's cache stops short of the shot: Accept is off until it validates, and
        //    Validate says why in plain words. It stays quarantined.
        await Select(window, inbox, failing);
        Assert.False(Ui.Named<Button>(window, "InboxAccept").IsEffectivelyEnabled);
        Assert.Equal("Not validated yet on a studio machine.", Ui.All<TextBlock>(window).Single(t => t.Text == "Not validated yet on a studio machine.").Text);
        Ui.Click(Ui.Named<Button>(window, "InboxValidate"));
        await Ui.Until(() => inbox.LastAction.IsCompleted && inbox.HasReport, "the validation report");
        Ui.Pump();
        Assert.Equal("", inbox.Error);
        Assert.Equal("Validation failed: 1 problem. It stays quarantined.", Text(window, "InboxReportTitle"));
        Assert.Equal(["frame_range: The cache stops at frame 1090; the shot ends at 1096."],
            Ui.All<Border>(window).Where(b => b.Name == "InboxProblem").Select(b => ((TextBlock)b.Child!).Text));
        Assert.Contains(inbox.Warnings, w => w.Contains("'preview'", StringComparison.Ordinal));
        var frameRange = inbox.Steps.Single(s => s.Step == "frame_range");
        Assert.Equal(("failed", "The cache stops at frame 1090; the shot ends at 1096."), (frameRange.StateText, frameRange.Message));
        Assert.Equal("Workflow: the built-in default (publish_workflow is not set).", inbox.ReportWorkflow);
        Assert.Equal("quarantined", inbox.Rows.Single(r => r.Id == failing).Badge);
        Assert.Equal("frame_range: The cache stops at frame 1090; the shot ends at 1096.", inbox.Rows.Single(r => r.Id == failing).Reason);
        Assert.False(Ui.Named<Button>(window, "InboxAccept").IsEffectivelyEnabled);
        Assert.Equal("anim_Animation_bob v001 from Bob Freelance failed validation", inbox.Done);
        Ui.Named<Border>(window, "InboxProblem").BringIntoView();
        Ui.Shoot(window, "81-inbox-validation-failure");

        // 4. Jane's second take is turned down: a reason is required, and she will see it.
        await Select(window, inbox, held);
        Ui.Click(Ui.Named<Button>(window, "InboxReject"));
        var reject = Assert.IsType<RejectSubmissionDialogViewModel>(vm.Dialog);
        Assert.Equal("Reject Submission", Text(window, "DialogTitle"));
        Assert.Equal("Reject anim_Animation_jane v002 from Jane Doe?", Text(window, "RejectQuestion"));
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await reject.LastSubmit;
        Ui.Pump();
        Assert.Equal("Give a reason: Jane Doe sees it and needs to know what to fix.", Text(window, "DialogError"));
        Assert.Equal("quarantined", (await api.InboxSubmissionAsync(held)).State); // nothing written
        const string reason = "The hand pops at frame 1040; smooth the arc and submit again.";
        Ui.Type(Ui.Named<TextBox>(window, "RejectReason"), reason);
        Assert.Equal("", reject.Error); // typing a reason clears the complaint
        Ui.Shoot(window, "82-inbox-reject-reason");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog == inbox && inbox.Detail is { State: "rejected" }, "back in the inbox, rejected");
        Ui.Pump();
        Assert.Equal("Rejected anim_Animation_jane v002 from Jane Doe", vm.Status);
        Assert.Equal($"Rejected by arda: {reason}", Text(window, "InboxStateLine"));
        Assert.False(Ui.Named<Button>(window, "InboxReject").IsEffectivelyEnabled); // final
        Assert.False(Ui.Named<Button>(window, "InboxValidate").IsEffectivelyEnabled);
        Assert.Equal(("rejected", reason), (inbox.Rows.Single(r => r.Id == held).Badge, inbox.Rows.Single(r => r.Id == held).Reason));
        await Ui.Until(() => vm.InboxCount == 2, "the count: the validated and the failing one still wait");

        // 5. Accept the validated one: it is published as the work's live publish version, and
        //    the hub shows it beside the work's other publish versions.
        await Select(window, inbox, validated);
        Ui.Click(Ui.Named<Button>(window, "InboxAccept"));
        await Ui.Until(() => inbox.LastAction.IsCompleted && inbox.Detail is { State: "live" }, "accepted and live");
        Ui.Pump();
        Assert.Equal("", inbox.Error);
        var accepted = await api.InboxSubmissionAsync(validated);
        var pvId = accepted.PublishVersionId!;
        Assert.Equal("Live as publish version v001 of anim_Animation_jane.", Text(window, "InboxLiveText"));
        Assert.Equal("Accepted by arda: it is a live publish version.", Text(window, "InboxStateLine"));
        Assert.Equal("live", inbox.Rows.Single(r => r.Id == validated).Badge);
        Assert.Equal("3 submissions: 1 quarantined, 1 live, 1 rejected.", Text(window, "InboxSummary"));
        await Ui.Until(() => vm.InboxCount == 1, "the count: only the failing one waits");
        Assert.Equal("Accepted anim_Animation_jane v001 from Jane Doe: publish version v001 is live", vm.Status);
        Ui.Shoot(window, "83-inbox-accepted");
        Ui.Click(Ui.Named<Button>(window, "InboxShowPublishVersion"));
        await Ui.Until(() => vm.Dialog is null && vm.SelectedTab == 1 && vm.SelectedPublishVersion?.Id == pvId, "the accepted publish version selected");
        Ui.Pump();
        Assert.Equal(1, vm.SelectedTab);
        Assert.Equal("anim_Animation_jane", vm.SelectedWork?.Label);
        Assert.True(vm.SelectedPublishVersion!.IsLive);
        Assert.Equal("From Jane Doe's submission: live as publish version v001 of anim_Animation_jane", vm.Status);
        Assert.Equal("Submitted by Jane Doe through the inbox, accepted by arda.", Text(window, "PublishVersionSubmission"));
        Assert.StartsWith("Jane Doe  ·  ", vm.SelectedPublishVersion.Meta);
        var published = (await api.PublishVersionsAsync(accepted.WorkId!)).PublishVersions.Single(p => p.Record.Id == pvId).Record;
        var provenance = published.Body.GetProperty("submission");
        Assert.Equal(("Jane Doe", "arda", Id("jane_id")),
            (provenance.GetProperty("submitted_by_name").GetString(), provenance.GetProperty("accepted_by").GetString(), published.BodyString("author")));
        Ui.Shoot(window, "84-accepted-publish-version");

        // 6. The shot's anim task shows who is assigned to it: Jane's seat.
        var task = Id("sh10_anim_task_id");
        await Ui.Until(() =>
        {
            foreach (var branch in vm.Tree.Items.Values)
                branch.IsExpanded = true;
            return Ui.All<TreeViewItem>(window).Any(t => (t.DataContext as TreeItemViewModel)?.Id == task);
        }, "the task's row");
        var row = RowById(window, task);
        row.BringIntoView();
        Ui.Pump();
        Ui.Click(row);
        await Ui.Until(() => vm.SelectedTreeItem?.Id == task, "the task selected");
        await vm.LastAssignmentsLoad;
        await vm.LastMetadataLoad;
        Ui.Pump();
        Assert.True(Ui.Named<Border>(window, "SelectionAssignmentsCard").IsEffectivelyVisible);
        var seat = Assert.Single(vm.SelectionAssignments);
        Assert.Equal("Jane Doe", seat.Name);
        Assert.StartsWith("freelancer seat  ·  assigned by arda at ", seat.Detail);
        Assert.Equal("sees the task and pulls its inputs, saves work versions and submits publishes to the inbox", seat.Capabilities);
        Assert.Equal("ASSIGNED TO ANIM", vm.SelectionAssignmentsTitle);
        Ui.Shoot(window, "85-task-assigned-seats");
        // A task without seats shows no card.
        var light = (await api.TreeAsync()).Single(n => n.Kind == "task" && n.Label == "light").Id;
        Ui.Click(RowById(window, light));
        await Ui.Until(() => vm.SelectedTreeItem?.Label == "light", "another task selected");
        await vm.LastAssignmentsLoad;
        Ui.Pump();
        Assert.DoesNotContain(Ui.All<Border>(window), b => b.Name == "SelectionAssignmentsCard");
        window.Close();

        // 7. Jane's machine: her hub opens her sandbox while the studio's gateway runs. A banner
        //    says who she works as; her submissions carry the studio's decisions.
        using var gateway = Engine.ServeGateway(state);
        await using var janeApi = new SidecarHubApi(Engine.Options(tmp.Sub("run-jane")) with { ExtraEnvironment = As("jane", Id("seats_config")) });
        await using var jane = new MainWindowViewModel(janeApi, HubSettings.Load(tmp.Sub("jane-hub.json")));
        var janeWindow = new MainWindow(jane) { Width = 1440, Height = 880 };
        janeWindow.Show();
        Ui.State = () => $"seat: {jane.Seat?.State} {jane.Seat?.Message}; hub error: “{jane.Error}”";
        Assert.True(await jane.OpenProjectAsync(Id("sandbox")), jane.Error);
        await jane.LastSeatCheck;
        await Ui.Until(() => jane.SeatConnected, "the gateway answers");
        Ui.Pump();
        Assert.Equal("Working as Jane Doe for Demo Show — only your assigned tasks are shown", Text(janeWindow, "SeatBannerText"));
        Assert.Equal("Studio gateway connected", Text(janeWindow, "SeatConnectionText"));
        Assert.Equal(
            [("anim_Animation_jane v001", "live", ""), ("anim_Animation_jane v002", "rejected", reason)],
            jane.SeatSubmissions.Select(s => (s.What, s.Badge, s.Reason)));
        Assert.DoesNotContain(Ui.All<Button>(janeWindow), b => b.Name == "InboxButton");
        await Ui.Until(() =>
        {
            foreach (var branch in jane.Tree.Items.Values)
                branch.IsExpanded = true;
            return Ui.All<TreeViewItem>(janeWindow).Any(t => (t.DataContext as TreeItemViewModel)?.Id == task);
        }, "her task's row");
        Assert.True(Ui.HasRow(janeWindow, "SH0010"));
        Assert.False(Ui.HasRow(janeWindow, "SH0020")); // Bob's shot is not hers
        Assert.False(Ui.HasRow(janeWindow, "Lantern"));
        Ui.Click(RowById(janeWindow, task));
        await Ui.Until(() => jane.SelectedTreeItem?.Id == task, "her task selected");
        Ui.Pump();
        await jane.LastAssignmentsLoad;
        Ui.Pump();
        Assert.Equal("Jane Doe (you)", Assert.Single(jane.SelectionAssignments).Name);
        Ui.Shoot(janeWindow, "86-freelancer-banner");
        Assert.Equal(Id("gateway_url"), gateway.Ready.GetProperty("url").GetString());
        janeWindow.Close();
    }
}
