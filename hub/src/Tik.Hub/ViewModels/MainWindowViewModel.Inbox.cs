using System.Collections.ObjectModel;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Tik.Hub.Rpc;

namespace Tik.Hub.ViewModels;

/// <summary>A seat assigned to the selected task (read-only; the gateway invites and revokes).</summary>
public sealed record AssignmentRowViewModel(string Name, string Detail, string Capabilities, bool IsExternal)
{
    public static AssignmentRowViewModel From(Assignment a)
    {
        var bits = new List<string> { a.PrincipalType is "external" ? "freelancer seat" : a.PrincipalType };
        if (a.Email.Length > 0)
            bits.Add(a.Email);
        var when = Display.When(a.CreatedAt);
        bits.Add(when.Length > 0 ? $"assigned by {a.CreatedBy} at {when}" : $"assigned by {a.CreatedBy}");
        return new AssignmentRowViewModel(a.PrincipalName, string.Join("  ·  ", bits.Where(b => b.Length > 0)), CapabilityText(a.Capabilities), a.PrincipalType == "external");
    }

    /// <summary>"sees the task and its inputs, saves work versions, submits publishes to the inbox".</summary>
    public static string CapabilityText(IReadOnlyList<string> capabilities)
    {
        var words = new List<string>();
        if (capabilities.Contains("read_meta") || capabilities.Contains("read_files"))
            words.Add(capabilities.Contains("read_files") ? "sees the task and pulls its inputs" : "sees the task");
        if (capabilities.Contains("write_work_versions"))
            words.Add("saves work versions");
        if (capabilities.Contains("submit"))
            words.Add("submits publishes to the inbox");
        if (capabilities.Contains("publish"))
            words.Add("publishes directly");
        if (capabilities.Contains("review"))
            words.Add("reviews");
        if (capabilities.Contains("configure"))
            words.Add("configures");
        return words.Count == 0 ? "no access" : WorkflowWording.And(words);
    }
}

/// <summary>One of the freelancer's own submissions, as their hub shows it.</summary>
public sealed record SeatSubmissionViewModel(string What, string State, string Reason)
{
    public string Badge => InboxWording.Badge(State);
    public bool IsQuarantined => State is "submitted" or "quarantined";
    public bool IsValidated => State == "validated";
    public bool IsLive => State == "live";
    public bool IsRejected => State == "rejected";
    public bool HasReason => Reason.Length > 0;
}

/// <summary>
/// External seats (docs/decisions/0007). In the studio: the Inbox in the top bar (with how many
/// submissions wait), the inbox dialog and the seats assigned to the selected task. On a
/// freelancer's machine, when the open project is one of their seat sandboxes: a banner saying
/// who they work as and the states of their own submissions.
/// </summary>
public sealed partial class MainWindowViewModel
{
    // The studio's inbox ----------------------------------------------------------------------

    /// <summary>Submissions waiting for the studio: quarantined or validated.</summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasInboxWaiting))]
    [NotifyPropertyChangedFor(nameof(InboxTip))]
    private int _inboxCount;

    public bool HasInboxWaiting => InboxCount > 0;

    public bool ShowInbox => IsProjectOpen && !IsSeatSandbox;

    public string InboxTip => InboxCount == 0
        ? "Freelancers' submissions: none waiting"
        : $"Freelancers' submissions: {ProjectSettingsDialogViewModel.Plural(InboxCount, "submission")} waiting to be validated or accepted";

    /// <summary>The last inbox count, so tests can await it.</summary>
    public Task LastInboxCheck { get; private set; } = Task.CompletedTask;

    partial void OnIsProjectOpenChanged(bool value)
    {
        OnPropertyChanged(nameof(ShowInbox));
        OpenInboxCommand.NotifyCanExecuteChanged();
        OnProjectOpenChangedForDcc();
    }

    /// <summary>Count what waits in the inbox. A failure (an older sidecar) only hides the count.</summary>
    public async Task RefreshInboxAsync()
    {
        if (!IsProjectOpen || IsSeatSandbox)
        {
            InboxCount = 0;
            return;
        }
        try
        {
            InboxCount = (await _api.InboxAsync(InboxWording.Waiting)).Count;
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            InboxCount = 0;
        }
    }

    private bool CanOpenInbox() => IsProjectOpen;

    [RelayCommand(CanExecute = nameof(CanOpenInbox))]
    private async Task OpenInbox()
    {
        try
        {
            await ReloadTreeAsync(); // freelancers' works arrive through the gateway at any time
        }
        catch (SidecarException ex)
        {
            Error = Friendly(ex);
            return;
        }
        ShowInboxDialog(null);
    }

    /// <summary>The inbox dialog, as a test or the host opens it.</summary>
    public InboxDialogViewModel ShowInboxDialog(string? selectId)
    {
        var inbox = new InboxDialogViewModel(_api, _settings.PluginDirs, WhereOfWork, selectId)
        {
            RequestReject = OpenReject,
            ShowPublishVersionIn = ShowAcceptedAsync,
            Changed = async done =>
            {
                Status = done;
                await RefreshInboxAsync();
            },
        };
        OpenDialog(inbox);
        return inbox;
    }

    /// <summary>"Sequences  ›  SEQ010  ›  SH0010  ›  anim  ›  Animation" for a work.</summary>
    private string WhereOfWork(string? workId) =>
        workId is not null && _tree.CategoryOfWork.TryGetValue(workId, out var categoryId) && _tree.Items.TryGetValue(categoryId, out var category)
            ? string.Join("  ›  ", category.Lineage().Where(i => i.Kind != "project").Select(i => i.Label))
            : "";

    /// <summary>Ask for the reason over the inbox; back to the inbox either way.</summary>
    private void OpenReject(InboxDialogViewModel inbox, InboxRowViewModel row)
    {
        var reject = new RejectSubmissionDialogViewModel(_api, row.Id, row.What, row.Who);
        OpenDialog(reject);
        reject.Closed = async (dialog, applied) =>
        {
            if (applied)
                Status = dialog.Done;
            Dialog = inbox;
            await inbox.ReloadAsync(row.Id);
            await RefreshInboxAsync();
        };
    }

    /// <summary>Close the inbox and select the accepted publish version beside its work's others.</summary>
    private async Task ShowAcceptedAsync(string workId, string publishVersionId, string status)
    {
        Dialog = null;
        Status = status;
        try
        {
            await ReloadTreeAsync();
            if (!await RevealWorkAsync(workId))
                return;
            SelectedTab = 1;
            SelectedPublishVersion = PublishVersions.FirstOrDefault(p => p.Id == publishVersionId) ?? SelectedPublishVersion;
        }
        catch (SidecarException ex)
        {
            Error = Friendly(ex);
        }
    }

    // Seats assigned to the selected task -------------------------------------------------------

    public ObservableCollection<AssignmentRowViewModel> SelectionAssignments { get; } = [];

    [ObservableProperty]
    private bool _showSelectionAssignments;

    [ObservableProperty]
    private string _selectionAssignmentsTitle = "";

    private int _assignmentsLoad;

    /// <summary>The last assignments load, so tests can await it.</summary>
    public Task LastAssignmentsLoad { get; private set; } = Task.CompletedTask;

    private void LoadSelectionAssignments(TreeItemViewModel? value)
    {
        if (value is not { IsTask: true, IsDimmed: false })
        {
            ++_assignmentsLoad;
            SelectionAssignments.Clear();
            ShowSelectionAssignments = false;
            return;
        }
        LastAssignmentsLoad = LoadSelectionAssignmentsAsync(value);
    }

    private async Task LoadSelectionAssignmentsAsync(TreeItemViewModel task)
    {
        var load = ++_assignmentsLoad;
        IReadOnlyList<Assignment> found;
        try
        {
            found = await _api.AssignmentsAsync(task.Id);
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            found = []; // an older sidecar without assignments.list: nothing to show
        }
        if (load != _assignmentsLoad)
            return;
        SelectionAssignments.Clear();
        foreach (var a in found)
        {
            // A seat's sandbox mirrors no principal records: the seat is the one working here.
            var own = Seat is { } seat && a.PrincipalId == seat.SeatId;
            SelectionAssignments.Add(AssignmentRowViewModel.From(own ? a with { PrincipalName = $"{Seat!.SeatName} (you)", PrincipalType = "external" } : a));
        }
        SelectionAssignmentsTitle = $"ASSIGNED TO {task.Label.ToUpperInvariant()}";
        ShowSelectionAssignments = SelectionAssignments.Count > 0;
    }

    // This machine as a freelancer's seat --------------------------------------------------------

    /// <summary>The seat whose sandbox is the open project, or null (a studio project).</summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsSeatSandbox))]
    [NotifyPropertyChangedFor(nameof(ShowInbox))]
    [NotifyPropertyChangedFor(nameof(SeatBanner))]
    [NotifyPropertyChangedFor(nameof(SeatConnection))]
    [NotifyPropertyChangedFor(nameof(SeatConnected))]
    [NotifyPropertyChangedFor(nameof(SeatProblem))]
    private SeatStatus? _seat;

    public bool IsSeatSandbox => Seat is not null;

    /// <summary>"Working as Jane Doe for Demo Show — only your assigned tasks are shown".</summary>
    public string SeatBanner => Seat is { } s ? $"Working as {s.SeatName} for {s.ProjectName} — only your assigned tasks are shown" : "";

    public bool SeatConnected => Seat?.State == "connected";

    public bool SeatProblem => Seat is { State: not ("connected" or "unchecked") };

    public string SeatConnection => Seat?.State switch
    {
        "connected" => "Studio gateway connected",
        "unchecked" => "Asking the studio's gateway…",
        "unreachable" => "Gateway unreachable: states as last pulled",
        "revoked" => "This seat was revoked: the job has ended",
        "unauthorized" => "Gateway refuses this seat: join again",
        "forbidden" => "Gateway forbids this seat",
        null => "",
        _ => "Gateway error: states as last pulled",
    };

    public ObservableCollection<SeatSubmissionViewModel> SeatSubmissions { get; } = [];

    public bool HasSeatSubmissions => SeatSubmissions.Count > 0;

    /// <summary>The last seat check, so tests can await it.</summary>
    public Task LastSeatCheck { get; private set; } = Task.CompletedTask;

    private static bool SamePath(string a, string b)
    {
        if (a.Length == 0 || b.Length == 0)
            return false;
        try
        {
            a = Path.TrimEndingDirectorySeparator(Path.GetFullPath(a));
            b = Path.TrimEndingDirectorySeparator(Path.GetFullPath(b));
        }
        catch (Exception ex) when (ex is ArgumentException or NotSupportedException or PathTooLongException)
        {
            return false;
        }
        return string.Equals(a, b, OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal);
    }

    /// <summary>
    /// Is the open project one of this user's seat sandboxes (tik seat join)? Then show who they
    /// work as and their submissions: the gateway's states when it answers, else the sandbox's
    /// mirror as last pulled.
    /// </summary>
    public async Task RefreshSeatAsync()
    {
        var root = ProjectRoot;
        if (!IsProjectOpen)
            return;
        try
        {
            var mine = (await _api.SeatStatusAsync(check: false)).FirstOrDefault(s => SamePath(s.Sandbox, root));
            if (ProjectRoot != root)
                return;
            Seat = mine;
            if (mine is null)
                return;
            await RefreshInboxAsync();
            await LoadSeatSubmissionsAsync(null);
            var checkedSeat = (await _api.SeatStatusAsync(check: true)).FirstOrDefault(s => s.Alias == mine.Alias) ?? mine;
            if (ProjectRoot != root)
                return;
            Seat = checkedSeat;
            await LoadSeatSubmissionsAsync(checkedSeat.State == "connected" ? checkedSeat.Submissions : null);
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            // An older sidecar without seat.status: a plain project.
        }
    }

    /// <summary>Their submissions: the mirror's (work names), with the gateway's states over them.</summary>
    private async Task LoadSeatSubmissionsAsync(IReadOnlyList<SeatSubmission>? live)
    {
        IReadOnlyList<InboxItem> mirrored;
        try
        {
            mirrored = await _api.InboxAsync();
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            mirrored = [];
        }
        var byId = live?.ToDictionary(s => s.Id) ?? [];
        SeatSubmissions.Clear();
        foreach (var item in mirrored)
        {
            var state = byId.TryGetValue(item.Id, out var now) ? now.State : item.State;
            var reason = byId.TryGetValue(item.Id, out now) ? now.Reason : item.Reason;
            SeatSubmissions.Add(Row(InboxWording.What(item.WorkName, item.WorkVersionNumber), state, reason));
        }
        foreach (var s in live ?? [])
        {
            if (mirrored.All(m => m.Id != s.Id))
                SeatSubmissions.Add(Row($"Submission of {string.Join(", ", s.Roles.Where(r => r is not null))} (pull to see its work)", s.State, s.Reason));
        }
        OnPropertyChanged(nameof(HasSeatSubmissions));

        static SeatSubmissionViewModel Row(string what, string state, string reason) =>
            new(what, state, state is "rejected" || (state is "quarantined" && reason != "held for validation") ? InboxWording.Problem(reason) : "");
    }
}
