using System.Collections.ObjectModel;
using System.Globalization;
using System.Text.Json;
using System.Text.RegularExpressions;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Tik.Hub.Rpc;

namespace Tik.Hub.ViewModels;

/// <summary>
/// External seats' submissions in plain words (docs/decisions/0007): a freelancer's publish
/// arrives quarantined, a studio machine validates it with the category's publish workflow,
/// and accepting makes it a live publish version. Rejected and live are final.
/// </summary>
public static partial class InboxWording
{
    /// <summary>States that still wait for the studio (the top bar counts them).</summary>
    public static readonly IReadOnlyList<string> Waiting = ["submitted", "quarantined", "validated"];

    public static bool IsFinal(string state) => state is "live" or "rejected";

    /// <summary>The badge text: submitted reads as quarantined (validation treats it so).</summary>
    public static string Badge(string state) => state == "submitted" ? "quarantined" : state;

    /// <summary>"anim_Animation_jane v002".</summary>
    public static string What(string workName, int? number) =>
        number is { } n ? $"{workName} {Display.Number(n)}" : workName;

    /// <summary>"Validated", "Quarantined: held for validation"…, one line under the title.</summary>
    public static string StateLine(string state, string by, string reason) => state switch
    {
        "submitted" => "Submitted: the gateway has not quarantined it yet. Validate checks it like any other.",
        "quarantined" when reason.Length > 0 && reason != "held for validation" => $"Quarantined: {Problem(reason)}",
        "quarantined" => "Quarantined: held for validation. Nothing of it is in the project yet.",
        "validated" => $"Validated{By(by)}: ready to accept. Accepting publishes it as the work's live publish version.",
        "live" => $"Accepted{By(by)}: it is a live publish version.",
        "rejected" => $"Rejected{By(by)}: {Sentence(reason)}",
        _ => state,
    };

    private static string By(string by) => by.Length > 0 ? $" by {by}" : "";

    /// <summary>A message as a sentence: capital first letter, a full stop.</summary>
    public static string Sentence(string message)
    {
        message = message.Trim();
        if (message.Length == 0)
            return message;
        message = char.ToUpper(message[0], CultureInfo.InvariantCulture) + message[1..];
        return message.EndsWith('.') || message.EndsWith('!') || message.EndsWith('?') ? message : message + ".";
    }

    /// <summary>"frame_range (frame_range): the cache…" reads "frame_range: The cache…."; the step name keeps its case.</summary>
    public static string Problem(string problem)
    {
        var m = StepPrefix().Match(problem);
        if (m.Success)
        {
            var step = m.Groups[1].Value == m.Groups[2].Value ? m.Groups[1].Value : $"{m.Groups[1].Value} ({m.Groups[2].Value})";
            return $"{step}: {Sentence(problem[m.Length..])}";
        }
        return Sentence(problem);
    }

    [GeneratedRegex(@"^(\S+) \((\S+)\): ")]
    private static partial Regex StepPrefix();

    /// <summary>What a validation step did, in words.</summary>
    public static string StepState(ValidationStep step) => (step.State, step.Kind) switch
    {
        ("ok", "extractor") => "taken from the submission",
        ("ok", _) => "passed",
        ("warning", _) => "warning",
        ("failed", _) when step.Ignored => "failed, ignored",
        ("failed", _) => "failed",
        ("skipped", _) => "skipped",
        ("blocked", _) => "did not run",
        _ => step.State,
    };

    public static string ShortHash(string? sha) => string.IsNullOrEmpty(sha) ? "" : sha.Length > 12 ? sha[..12] : sha;
}

/// <summary>One submission in the inbox list.</summary>
public sealed class InboxRowViewModel
{
    public InboxRowViewModel(InboxItem item, string where)
    {
        Item = item;
        Where = where;
    }

    public InboxItem Item { get; }
    public string Id => Item.Id;
    public string State => Item.State;
    public string Who => Item.SubmittedByName.Length > 0 ? Item.SubmittedByName : Item.SubmittedBy;
    public string What => InboxWording.What(Item.WorkName, Item.WorkVersionNumber);

    /// <summary>The task and category it belongs to, "SEQ010 › SH0010 › anim › Animation".</summary>
    public string Where { get; }

    /// <summary>The gateway's clock, display only: the list keeps the sidecar's order.</summary>
    public string When => Display.When(Item.CreatedAt);

    public string Subtitle => string.Join("  ·  ", new[] { Who, When }.Where(s => s.Length > 0));
    public string Badge => InboxWording.Badge(State);
    public bool IsQuarantined => State is "submitted" or "quarantined";
    public bool IsValidated => State == "validated";
    public bool IsLive => State == "live";
    public bool IsRejected => State == "rejected";

    /// <summary>Why it was rejected, or the first problem of a failed validation.</summary>
    public string Reason => Item.Reason == "held for validation" ? "" : InboxWording.Problem(Item.Reason);
    public bool HasReason => Reason.Length > 0 && (IsRejected || IsQuarantined);
}

/// <summary>A submitted file: its role, name, size and the start of its SHA-256.</summary>
public sealed record SubmissionFileViewModel(string Role, string Name, string Size, string ShortHash, string Sha256, bool IsEntry)
{
    public string RoleText => IsEntry ? $"{Role} (entry)" : Role;
}

/// <summary>One step the validation ran, said plainly.</summary>
public sealed record ValidationStepViewModel(string Step, string Plugin, string Kind, string StateText, string Message, bool IsFailed, bool IsWarning, bool IsSkipped)
{
    public string PluginText => Plugin.Length > 0 && Plugin != Step ? $"{Kind} · plugin {Plugin}" : Kind;
    public bool HasMessage => Message.Length > 0;
    public bool IsOk => !IsFailed && !IsWarning && !IsSkipped;
}

/// <summary>
/// The studio's inbox: freelancers' submissions in the order the sidecar lists them, each with
/// who sent it, for which task, category and work, its state and its files; Validate runs the
/// category's publish workflow over it (failures said in plain words), Accept publishes a
/// validated one as the live publish version, Reject asks the host for a reason.
/// </summary>
public sealed partial class InboxDialogViewModel : DialogViewModel
{
    private readonly IReadOnlyList<string> _pluginDirs;
    private readonly Func<string?, string> _whereOf;
    private int _detailLoad;

    /// <param name="pluginDirs">Folders of studio plugins Validate loads (hub settings).</param>
    /// <param name="whereOf">A work id to "SEQ010 › SH0010 › anim › Animation".</param>
    public InboxDialogViewModel(IHubApi api, IReadOnlyList<string> pluginDirs, Func<string?, string> whereOf, string? selectId = null) : base(api)
    {
        _pluginDirs = pluginDirs;
        _whereOf = whereOf;
        Loading = ReloadAsync(selectId);
    }

    public override string Title => "Inbox";

    public override double DialogWidth => 1120;

    public override string SubmitText => "Close";

    /// <summary>Set by the host: ask for a reason, then reject (a dialog of its own).</summary>
    public Action<InboxDialogViewModel, InboxRowViewModel>? RequestReject { get; set; }

    /// <summary>Set by the host: close the inbox and show the work's publish version (work, publish version, status line).</summary>
    public Func<string, string, string, Task>? ShowPublishVersionIn { get; set; }

    /// <summary>Set by the host: a submission changed state; the status line says how (and the top bar recounts).</summary>
    public Func<string, Task>? Changed { get; set; }

    public Task Loading { get; private set; }

    /// <summary>The last Validate, Accept or detail load, so tests can await it.</summary>
    public Task LastAction { get; private set; } = Task.CompletedTask;

    public ObservableCollection<InboxRowViewModel> Rows { get; } = [];

    public bool HasRows => Rows.Count > 0;

    public bool IsEmpty => IsLoaded && Rows.Count == 0;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsEmpty))]
    private bool _isLoaded;

    /// <summary>"3 submissions: 2 quarantined, 1 validated."</summary>
    [ObservableProperty]
    private string _summary = "Reading the inbox…";

    public string PluginsText => _pluginDirs.Count == 0
        ? "Validate runs each category's publish workflow with the plugins installed for the hub's Python. Add the studio's plugin folders under Settings."
        : $"Validate runs each category's publish workflow with the plugins installed for the hub's Python and {ProjectSettingsDialogViewModel.Plural(_pluginDirs.Count, "plugin folder")} from Settings.";

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasSelection))]
    private InboxRowViewModel? _selectedRow;

    public bool HasSelection => SelectedRow is not null;

    partial void OnSelectedRowChanged(InboxRowViewModel? value) => LastAction = LoadDetailAsync(value);

    // The selected submission ---------------------------------------------------------------

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsQuarantined))]
    [NotifyPropertyChangedFor(nameof(IsValidated))]
    [NotifyPropertyChangedFor(nameof(IsLive))]
    [NotifyPropertyChangedFor(nameof(IsRejected))]
    [NotifyPropertyChangedFor(nameof(Badge))]
    [NotifyCanExecuteChangedFor(nameof(ValidateSubmissionCommand))]
    [NotifyCanExecuteChangedFor(nameof(AcceptCommand))]
    [NotifyCanExecuteChangedFor(nameof(RejectCommand))]
    [NotifyCanExecuteChangedFor(nameof(ShowPublishVersionCommand))]
    private InboxSubmission? _detail;

    public string State => Detail?.State ?? "";
    public string Badge => InboxWording.Badge(State);
    public bool IsQuarantined => State is "submitted" or "quarantined";
    public bool IsValidated => State == "validated";
    public bool IsLive => State == "live";
    public bool IsRejected => State == "rejected";

    [ObservableProperty]
    private string _detailTitle = "";

    [ObservableProperty]
    private string _detailWhere = "";

    /// <summary>"Submitted by Jane Doe at 11:31 from work version v002."</summary>
    [ObservableProperty]
    private string _detailBy = "";

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasDetailNotes))]
    private string _detailNotes = "";

    public bool HasDetailNotes => DetailNotes.Length > 0;

    [ObservableProperty]
    private string _stateLine = "";

    public ObservableCollection<SubmissionFileViewModel> Files { get; } = [];

    /// <summary>"Live as publish version v003 of anim_Animation_jane."</summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasLiveText))]
    private string _liveText = "";

    public bool HasLiveText => LiveText.Length > 0;

    // The validation report -----------------------------------------------------------------

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasReport))]
    private string _reportTitle = "";

    public bool HasReport => ReportTitle.Length > 0;

    [ObservableProperty]
    private bool _reportOk;

    [ObservableProperty]
    private string _reportWorkflow = "";

    public ObservableCollection<string> Problems { get; } = [];
    public ObservableCollection<string> Warnings { get; } = [];
    public ObservableCollection<ValidationStepViewModel> Steps { get; } = [];
    public bool HasProblems => Problems.Count > 0;
    public bool HasWarnings => Warnings.Count > 0;
    public bool HasSteps => Steps.Count > 0;

    /// <summary>What the buttons can do now, in words (why Accept is off, for one).</summary>
    [ObservableProperty]
    private string _actionHint = "";

    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(ValidateSubmissionCommand))]
    [NotifyCanExecuteChangedFor(nameof(AcceptCommand))]
    [NotifyCanExecuteChangedFor(nameof(RejectCommand))]
    private bool _isWorking;

    /// <summary>Read the list again; select <paramref name="selectId"/>, else keep the selection.</summary>
    public async Task ReloadAsync(string? selectId = null)
    {
        selectId ??= SelectedRow?.Id;
        try
        {
            var items = await Api.InboxAsync();
            Rows.Clear();
            foreach (var item in items) // the sidecar's order: never re-sorted by a clock
                Rows.Add(new InboxRowViewModel(item, _whereOf(item.WorkId)));
            Summary = SummaryOf(items);
            OnPropertyChanged(nameof(HasRows));
            var row = Rows.FirstOrDefault(r => r.Id == selectId)
                ?? Rows.FirstOrDefault(r => !InboxWording.IsFinal(r.State))
                ?? Rows.FirstOrDefault();
            if (row is not null && row == SelectedRow)
                LastAction = LoadDetailAsync(row);
            else
                SelectedRow = row;
            if (row is null)
                ClearDetail();
            await LastAction;
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Error = MainWindowViewModel.Friendly(ex);
        }
        finally
        {
            IsLoaded = true;
            OnPropertyChanged(nameof(IsEmpty));
        }
    }

    public static string SummaryOf(IReadOnlyList<InboxItem> items)
    {
        if (items.Count == 0)
            return "No submissions yet. A freelancer's publish arrives here, quarantined, until the studio validates and accepts it.";
        var counts = items.GroupBy(i => InboxWording.Badge(i.State))
            .OrderBy(g => Array.IndexOf(new[] { "quarantined", "validated", "live", "rejected" }, g.Key))
            .Select(g => $"{g.Count()} {g.Key}");
        return $"{ProjectSettingsDialogViewModel.Plural(items.Count, "submission")}: {string.Join(", ", counts)}.";
    }

    private void ClearDetail()
    {
        Detail = null;
        DetailTitle = DetailWhere = DetailBy = DetailNotes = StateLine = LiveText = ActionHint = "";
        Files.Clear();
        ShowReport(null);
    }

    private async Task LoadDetailAsync(InboxRowViewModel? row)
    {
        var load = ++_detailLoad;
        if (row is null)
        {
            ClearDetail();
            return;
        }
        Error = "";
        try
        {
            var detail = await Api.InboxSubmissionAsync(row.Id);
            if (load == _detailLoad)
                await ShowDetailAsync(detail, row.Where, load);
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Error = MainWindowViewModel.Friendly(ex);
        }
    }

    private async Task ShowDetailAsync(InboxSubmission detail, string where, int load, RecordDto? publishVersion = null)
    {
        Detail = detail;
        DetailTitle = InboxWording.What(detail.WorkName, detail.WorkVersionNumber);
        DetailWhere = where;
        var who = detail.SubmittedByName.Length > 0 ? detail.SubmittedByName : detail.SubmittedBy;
        var when = Display.When(detail.CreatedAt);
        DetailBy = $"Submitted by {who}" + (when.Length > 0 ? $" at {when}" : "")
            + (detail.WorkVersionNumber is { } n ? $", from their work version {Display.Number(n)}." : ".");
        DetailNotes = detail.Notes;
        StateLine = InboxWording.StateLine(detail.State, detail.By, detail.Reason);
        Files.Clear();
        foreach (var element in Elements(detail.Record))
            Files.Add(element);
        ShowReport(detail.Validation);
        LiveText = "";
        if (detail.State == "live" && detail.PublishVersionId is { } pvId)
        {
            var number = publishVersion?.BodyInt("number") ?? 0;
            if (number == 0 && detail.WorkId is { } workId)
            {
                try
                {
                    var versions = await Api.PublishVersionsAsync(workId);
                    number = versions.PublishVersions.FirstOrDefault(p => p.Record.Id == pvId)?.Record.BodyInt("number") ?? 0;
                }
                catch (SidecarException)
                {
                }
            }
            if (load != _detailLoad)
                return;
            LiveText = number > 0
                ? $"Live as publish version {Display.Number(number)} of {detail.WorkName}."
                : $"Live as a publish version of {detail.WorkName}.";
        }
        ActionHint = detail.State switch
        {
            "submitted" or "quarantined" when detail.Validation is { Ok: false } =>
                "Fix needed: the freelancer submits again, or Reject tells them why. Validate runs it again (after a plugin changed).",
            "submitted" or "quarantined" => "Validate runs the category's publish workflow over the submitted files. Accept is possible once it passes.",
            "validated" => "Accept publishes it through the normal publish path, with the freelancer as its author.",
            "live" => "Accepted. Show it beside the work's other publish versions.",
            "rejected" => "Rejected: the freelancer sees the reason in tik seat status and their hub.",
            _ => "",
        };
    }

    /// <summary>The record's elements: role, name, size, hash; the entry first.</summary>
    public static IEnumerable<SubmissionFileViewModel> Elements(RecordDto record)
    {
        if (record.Body.ValueKind != JsonValueKind.Object || !record.Body.TryGetProperty("elements", out var list) || list.ValueKind != JsonValueKind.Array)
            return [];
        var entry = record.BodyString("entry");
        return list.EnumerateArray().Where(e => e.ValueKind == JsonValueKind.Object).Select(e =>
        {
            var role = WorkflowWording.String(e, "role");
            var sha = WorkflowWording.String(e, "sha256");
            long? size = e.TryGetProperty("size", out var s) && s.ValueKind == JsonValueKind.Number ? s.GetInt64() : null;
            return new SubmissionFileViewModel(role, WorkflowWording.String(e, "name"), Display.Size(size), InboxWording.ShortHash(sha), sha, role == entry);
        }).OrderBy(f => f.IsEntry ? 0 : 1).ToList();
    }

    private void ShowReport(ValidationReport? report)
    {
        Problems.Clear();
        Warnings.Clear();
        Steps.Clear();
        if (report is null)
        {
            ReportTitle = "";
            ReportWorkflow = "";
        }
        else
        {
            ReportOk = report.Ok;
            ReportTitle = report.Ok
                ? "Validation passed."
                : $"Validation failed: {ProjectSettingsDialogViewModel.Plural(report.Problems.Count, "problem")}. It stays quarantined.";
            ReportWorkflow = report.Selection is { } sel
                ? sel.Builtin
                    ? $"Workflow: the built-in default ({sel.Reason})."
                    : $"Workflow: “{sel.Name}” ({sel.Reason})."
                : "";
            foreach (var p in report.Problems)
                Problems.Add(InboxWording.Problem(p));
            foreach (var w in report.Warnings)
                Warnings.Add(InboxWording.Problem(w));
            foreach (var s in report.Steps)
            {
                var message = s is { State: "ok", Kind: "extractor" } ? "" : s.Message; // its state says it
                Steps.Add(new ValidationStepViewModel(s.Step, s.Plugin, s.Kind, InboxWording.StepState(s), message,
                    s.State is "failed" or "blocked" && !s.Ignored, s.State == "warning" || (s.State == "failed" && s.Ignored), s.State == "skipped"));
            }
        }
        OnPropertyChanged(nameof(HasProblems));
        OnPropertyChanged(nameof(HasWarnings));
        OnPropertyChanged(nameof(HasSteps));
    }

    private bool CanValidate() => Detail is { } d && !InboxWording.IsFinal(d.State) && !IsWorking;

    private bool CanAccept() => Detail is { State: "validated" } && !IsWorking;

    private bool CanReject() => Detail is { } d && !InboxWording.IsFinal(d.State) && !IsWorking;

    private bool CanShowPublishVersion() => Detail is { State: "live", PublishVersionId: not null, WorkId: not null };

    [RelayCommand(CanExecute = nameof(CanValidate))]
    private Task ValidateSubmission() => LastAction = RunAsync(async row =>
    {
        var result = await Api.ValidateSubmissionAsync(row.Id, _pluginDirs.Count > 0 ? _pluginDirs : null);
        Done = result.Report.Ok ? $"Validated {row.What} from {row.Who}" : $"{row.What} from {row.Who} failed validation";
        return (result.Submission, null);
    });

    [RelayCommand(CanExecute = nameof(CanAccept))]
    private Task Accept() => LastAction = RunAsync(async row =>
    {
        var result = await Api.AcceptSubmissionAsync(row.Id);
        Done = $"Accepted {row.What} from {row.Who}: publish version {Display.Number(result.PublishVersion.BodyInt("number"))} is live";
        return (result.Submission, result.PublishVersion);
    });

    [RelayCommand(CanExecute = nameof(CanReject))]
    private void Reject()
    {
        if (SelectedRow is { } row)
            RequestReject?.Invoke(this, row);
    }

    [RelayCommand(CanExecute = nameof(CanShowPublishVersion))]
    private async Task ShowPublishVersion()
    {
        if (Detail is { WorkId: { } workId, PublishVersionId: { } pvId } && ShowPublishVersionIn is not null)
            await ShowPublishVersionIn(workId, pvId, $"From {Detail.SubmittedByName}'s submission: {(LiveText.Length > 0 ? char.ToLowerInvariant(LiveText[0]) + LiveText[1..].TrimEnd('.') : "live")}");
    }

    /// <summary>Run one action on the selected submission, then show it and the list as they are now.</summary>
    private async Task RunAsync(Func<InboxRowViewModel, Task<(InboxSubmission Submission, RecordDto? PublishVersion)>> action)
    {
        if (SelectedRow is not { } row || IsWorking)
            return;
        Error = "";
        IsWorking = true;
        try
        {
            var (submission, publishVersion) = await action(row);
            var load = ++_detailLoad;
            var items = await Api.InboxAsync();
            Rows.Clear();
            foreach (var item in items)
                Rows.Add(new InboxRowViewModel(item, _whereOf(item.WorkId)));
            Summary = SummaryOf(items);
            _detailLoad = load; // the reselection below must not reload what we hold
            var again = Rows.FirstOrDefault(r => r.Id == row.Id);
#pragma warning disable MVVMTK0034 // set the field: selecting again must not reload the detail
            _selectedRow = again;
#pragma warning restore MVVMTK0034
            OnPropertyChanged(nameof(SelectedRow));
            OnPropertyChanged(nameof(HasSelection));
            await ShowDetailAsync(submission, row.Where, load, publishVersion);
            if (Changed is not null)
                await Changed(Done);
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Error = MainWindowViewModel.Friendly(ex);
        }
        finally
        {
            IsWorking = false;
        }
    }

    protected override string? Validate() => null;

    protected override Task ApplyAsync()
    {
        var waiting = Rows.Count(r => !InboxWording.IsFinal(r.State));
        Done = waiting == 0 ? "Inbox: nothing waiting" : $"Inbox: {waiting} waiting";
        return Task.CompletedTask;
    }
}

/// <summary>Reject a submission: the reason is required, and the freelancer sees it.</summary>
public sealed partial class RejectSubmissionDialogViewModel(IHubApi api, string submissionId, string what, string who) : DialogViewModel(api)
{
    public override string Title => "Reject Submission";

    public override string SubmitText => "Reject";

    public override bool IsDanger => true;

    public string SubmissionId { get; } = submissionId;

    public string Question => $"Reject {what} from {who}?";

    public string Consequence => $"{who} sees the reason in tik seat status and in their hub. The submission stays in the inbox, rejected; nothing is published and its files stay held. Rejecting is final: they submit again to try once more.";

    [ObservableProperty]
    private string _reason = "";

    partial void OnReasonChanged(string value)
    {
        if (value.Trim().Length > 0)
            Error = "";
    }

    protected override string? Validate() =>
        string.IsNullOrWhiteSpace(Reason) ? $"Give a reason: {who} sees it and needs to know what to fix." : null;

    protected override async Task ApplyAsync()
    {
        await Api.RejectSubmissionAsync(SubmissionId, Reason.Trim());
        Done = $"Rejected {what} from {who}";
    }
}
