using System.Collections.ObjectModel;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Tik.Hub.Rpc;

namespace Tik.Hub.ViewModels;

/// <summary>
/// Project Settings, its Production tracker section: which tracker (Kitsu, ftrack or Flow
/// Production Tracking), its address, logging in (the login is saved on this machine, in the
/// user's trackers.json, never in the project), the tracker project to link, and what a
/// publish posts back. Save links the project; Unlink removes the link (subprojects and tasks
/// keep theirs, so linking again finds them).
/// </summary>
public sealed partial class ProjectSettingsDialogViewModel : DialogViewModel
{
    /// <summary>The trackers a project can link to: (sidecar name, the name people read).</summary>
    public static readonly IReadOnlyList<(string Name, string Label)> Trackers =
        [("kitsu", "Kitsu"), ("ftrack", "ftrack"), ("flow", "Flow")];

    private ProjectLink? _link;
    private string? _savedTo;
    private bool _loading;

    public ProjectSettingsDialogViewModel(IHubApi api, string projectName) : base(api)
    {
        ProjectName = projectName;
        Loading = LoadAsync();
    }

    public string ProjectName { get; }

    public override string Title => "Project Settings";

    /// <summary>Set by the host: shows the Publish Workflows view in place of this dialog.</summary>
    public Action? OpenWorkflows { get; set; }

    [RelayCommand]
    private void ShowWorkflows() => OpenWorkflows?.Invoke();

    public override string SubmitText => "Save";

    /// <summary>The first load, so tests (and the host) can await it.</summary>
    public Task Loading { get; }

    /// <summary>The last Connect, so tests can await it.</summary>
    public Task LastConnect { get; private set; } = Task.CompletedTask;

    /// <summary>The chosen tracker's sidecar name: "kitsu", "ftrack" or "flow".</summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(TrackerLabel), nameof(IsKitsu), nameof(IsFtrack), nameof(IsFlow), nameof(AddressHeader),
        nameof(AddressWatermark), nameof(LoginWatermark), nameof(SecretWatermark), nameof(Intro), nameof(LoginHelp),
        nameof(ProjectHeader), nameof(PushText), nameof(ConnectTip), nameof(StatusWatermark))]
    private string _tracker = "kitsu";

    public string TrackerLabel => Trackers.FirstOrDefault(t => t.Name == Tracker).Label ?? Tracker;

    public bool IsKitsu { get => Tracker == "kitsu"; set { if (value) Tracker = "kitsu"; } }

    public bool IsFtrack { get => Tracker == "ftrack"; set { if (value) Tracker = "ftrack"; } }

    public bool IsFlow { get => Tracker == "flow"; set { if (value) Tracker = "flow"; } }

    /// <summary>The tracker is chosen until the project is linked; Unlink to switch.</summary>
    public bool CanChooseTracker => !IsLinked;

    /// <summary>Kitsu logs in with a password; ftrack and Flow with a key (an API key, a script key).</summary>
    private bool UsesKey => Tracker != "kitsu";

    public string AddressHeader => Tracker switch { "ftrack" => "FTRACK SERVER", "flow" => "FLOW SITE", _ => "KITSU ADDRESS" };

    public string AddressWatermark => Tracker switch
    {
        "ftrack" => "e.g. https://mystudio.ftrackapp.com",
        "flow" => "e.g. https://mystudio.shotgrid.autodesk.com",
        _ => "e.g. https://kitsu.mystudio.com",
    };

    private string AddressNoun => Tracker switch { "ftrack" => "ftrack server address", "flow" => "Flow site address", _ => "Kitsu address" };

    private string LoginNoun => Tracker switch { "ftrack" => "ftrack API user", "flow" => "script name", _ => "Kitsu email" };

    private string SecretNoun => Tracker switch { "ftrack" => "API key", "flow" => "script key", _ => "password" };

    public string LoginWatermark => Tracker switch { "ftrack" => "API user (your ftrack user name)", "flow" => "Script name", _ => "Kitsu email" };

    public string SecretWatermark => Tracker switch { "ftrack" => "API key", "flow" => "Script key", _ => "Password" };

    public string Intro => Tracker switch
    {
        "ftrack" => "Link this project to an ftrack project. Sync then brings its asset builds, episodes, sequences, shots and tasks in as subprojects, tasks and categories, and each publish posts a version and a note to its ftrack task.",
        "flow" => "Link this project to a Flow Production Tracking (ShotGrid) project. Sync then brings its assets, episodes, sequences, shots and tasks in as subprojects, tasks and categories, and each publish posts a Version and a Note to its Flow task.",
        _ => "Link this project to a Kitsu project. Sync then brings its asset types, assets, sequences, shots and tasks in as subprojects, tasks and categories, and each publish posts a comment to its Kitsu task.",
    };

    public string LoginHelp => Tracker switch
    {
        "ftrack" => "The login stays on this computer (your user's trackers.json, or TIK_FTRACK_API_USER / TIK_FTRACK_API_KEY). It is never written into the project. Your API key is under My Account > Security settings in ftrack.",
        "flow" => "The login stays on this computer (your user's trackers.json, or TIK_FLOW_SCRIPT_NAME / TIK_FLOW_SCRIPT_KEY). It is never written into the project. A Flow admin makes the script and its key (Admin > Scripts).",
        _ => "The login stays on this computer (your user's trackers.json, or TIK_KITSU_LOGIN / TIK_KITSU_PASSWORD / TIK_KITSU_TOKEN). It is never written into the project.",
    };

    public string ProjectHeader => $"{TrackerLabel.ToUpperInvariant()} PROJECT";

    public string PushText => UsesKey
        ? $"Post a version and a note to the category's {TrackerLabel} task"
        : $"Post a comment to the category's {TrackerLabel} task";

    public string StatusWatermark => Tracker switch
    {
        "ftrack" => "Status to set, e.g. Pending Review (empty keeps the task's status)",
        "flow" => "Status to set, e.g. Pending Review or rev (empty keeps the task's status)",
        _ => "Status to set, e.g. Waiting For Approval (empty keeps the task's status)",
    };

    public string ConnectTip => $"Log in (or use the saved login) and list the {TrackerLabel} projects";

    private string NotConnected =>
        $"Not connected. Enter the {AddressNoun} and your {LoginNoun} and {SecretNoun}, then Connect. A login already saved on this computer is used when they are left empty.";

    /// <summary>Another tracker: what was typed and listed for the last one no longer applies.</summary>
    partial void OnTrackerChanged(string value)
    {
        if (_loading)
            return;
        Projects.Clear();
        OnPropertyChanged(nameof(HasProjects));
        SelectedProject = null;
        Statuses.Clear();
        OnPropertyChanged(nameof(HasStatuses));
        Email = "";
        Password = "";
        HasLogin = false;
        WantsOtherLogin = false;
        PublishStatus = "";
        _savedTo = null;
        Error = "";
        LoginState = NotConnected;
        LinkSummary = $"Not linked. Connect, pick a {TrackerLabel} project and Save.";
    }

    [ObservableProperty]
    private string _url = "";

    [ObservableProperty]
    private string _email = "";

    [ObservableProperty]
    private string _password = "";

    /// <summary>Who this machine logs in as, and where that login is kept.</summary>
    [ObservableProperty]
    private string _loginState = "Not connected. Enter the Kitsu address and your Kitsu email and password, then Connect. A login already saved on this computer is used when they are left empty.";

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(ShowLoginFields))]
    private bool _hasLogin;

    /// <summary>Email and password show until a login works (or one is already saved).</summary>
    public bool ShowLoginFields => !HasLogin || WantsOtherLogin;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(ShowLoginFields))]
    private bool _wantsOtherLogin;

    public ObservableCollection<TrackerProject> Projects { get; } = [];

    [ObservableProperty]
    private TrackerProject? _selectedProject;

    public bool HasProjects => Projects.Count > 0;

    [ObservableProperty]
    private bool _pushOnPublish = true;

    [ObservableProperty]
    private string _publishStatus = "";

    /// <summary>Statuses an artist may set on the linked project (chips under the status box).</summary>
    public ObservableCollection<string> Statuses { get; } = [];

    public bool HasStatuses => Statuses.Count > 0;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(CanUnlink), nameof(CanChooseTracker))]
    private bool _isLinked;

    public bool CanUnlink => IsLinked;

    /// <summary>"Linked to Sintel Shorts: 5 subprojects, 8 tasks, 12 categories."</summary>
    [ObservableProperty]
    private string _linkSummary = "Not linked. Connect, pick a Kitsu project and Save.";

    [ObservableProperty]
    private bool _isLoaded;

    private async Task LoadAsync()
    {
        try
        {
            var status = await Api.TrackerStatusAsync();
            var link = status.Links.FirstOrDefault(l => Trackers.Any(t => t.Name == l.Tracker));
            if (link is not null)
            {
                _loading = true;
                Tracker = link.Tracker;
                _loading = false;
                _link = new ProjectLink(link.Tracker, link.Url, link.ProjectId, link.ProjectName, link.PushOnPublish, link.PublishStatus);
                Url = link.Url;
                PushOnPublish = link.PushOnPublish;
                PublishStatus = link.PublishStatus;
                IsLinked = true;
                LinkSummary = Summary(link);
                ShowCredentials(link.Credentials);
            }
            IsLoaded = true;
            if (link is not null && link.Credentials.Found)
                await ConnectWithSavedAsync();
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            IsLoaded = true;
            Error = MainWindowViewModel.Friendly(ex);
        }
    }

    internal static string Summary(TrackerLinkStatus link)
    {
        int Count(string kind) => link.Linked.TryGetValue(kind, out var n) ? n : 0;
        var counts = $"{Plural(Count("subproject"), "subproject")}, {Plural(Count("task"), "task")}, {Plural(Count("category"), "category", "categories")}";
        var pending = link.PendingPushes > 0 ? $" {Plural(link.PendingPushes, "publish", "publishes")} wait to be posted." : "";
        return $"Linked to {link.Label} project “{link.ProjectName}”: {counts} linked.{pending}";
    }

    internal static string Plural(int n, string one, string? many = null) => $"{n} {(n == 1 ? one : many ?? one + "s")}";

    private void ShowCredentials(TrackerCredentials credentials)
    {
        HasLogin = credentials.Found;
        WantsOtherLogin = false;
        LoginState = credentials.Found
            ? $"This computer logs in as {(credentials.Login.Length > 0 ? credentials.Login : $"a {credentials.Kind}")}, from the {credentials.Source}."
            : $"This computer has no {TrackerLabel} login yet. Enter your {LoginNoun} and {SecretNoun}, then Connect.";
    }

    [RelayCommand]
    private void UseOtherLogin() => WantsOtherLogin = true;

    /// <summary>Log in with the typed login and password or key (saved for next time), or the saved login, then list projects.</summary>
    [RelayCommand]
    private Task Connect() => LastConnect = ConnectAsync();

    private async Task ConnectAsync()
    {
        Error = "";
        var url = Url.Trim();
        if (url.Length == 0)
        {
            Error = $"Enter your {AddressNoun}, {AddressWatermark}";
            return;
        }
        IsBusy = true;
        try
        {
            if (Email.Trim().Length > 0 || Password.Length > 0)
            {
                if (Email.Trim().Length == 0 || Password.Length == 0)
                {
                    Error = $"Enter both your {LoginNoun} and {SecretNoun}.";
                    return;
                }
                var logged = UsesKey
                    ? await Api.TrackerLoginAsync(url, Email.Trim(), "", token: Password, tracker: Tracker)
                    : await Api.TrackerLoginAsync(url, Email.Trim(), Password, tracker: Tracker);
                Password = "";
                ShowCredentials(logged.Credentials);
                _savedTo = logged.Credentials.ConfigPath;
            }
            else
            {
                var saved = await Api.TrackerCredentialsAsync(url, Tracker);
                ShowCredentials(saved);
                if (!saved.Found)
                    return;
            }
            await LoadProjectsAsync(url);
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Error = MainWindowViewModel.Friendly(ex);
        }
        finally
        {
            IsBusy = false;
        }
    }

    private async Task ConnectWithSavedAsync()
    {
        try
        {
            await LoadProjectsAsync(Url.Trim());
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Error = MainWindowViewModel.Friendly(ex);
        }
    }

    private async Task LoadProjectsAsync(string url)
    {
        var found = await Api.TrackerProjectsAsync(url, Tracker);
        Projects.Clear();
        foreach (var project in found.Projects)
            Projects.Add(project);
        OnPropertyChanged(nameof(HasProjects));
        SelectedProject = Projects.FirstOrDefault(p => p.Id == _link?.ProjectId)
            ?? Projects.FirstOrDefault(p => !string.Equals(p.Status, "Closed", StringComparison.OrdinalIgnoreCase))
            ?? Projects.FirstOrDefault();
        LoginState = $"Connected as {found.User.Name} ({found.User.Login}). {Plural(found.Projects.Count, "project")} on this server."
            + (_savedTo is null ? "" : $" Login saved on this computer only, in {_savedTo}.");
        HasLogin = true;
        WantsOtherLogin = false;
        if (IsLinked)
        {
            Statuses.Clear();
            foreach (var s in await Api.TrackerStatusesAsync(Tracker))
                Statuses.Add(s);
            OnPropertyChanged(nameof(HasStatuses));
        }
    }

    [RelayCommand]
    private void PickStatus(string? status) => PublishStatus = status ?? "";

    /// <summary>Remove the project's link (asks nothing: linking again restores it, records keep their links).</summary>
    [RelayCommand]
    private async Task Unlink()
    {
        Error = "";
        try
        {
            await Api.TrackerUnlinkAsync(Tracker);
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Error = MainWindowViewModel.Friendly(ex);
            return;
        }
        Done = $"Unlinked from {TrackerLabel}. Subprojects and tasks keep their links; linking again finds them.";
        if (Closed is not null)
            await Closed(this, true);
    }

    protected override string? Validate()
    {
        if (!IsLoaded)
            return "Still loading the settings…";
        if (Url.Trim().Length == 0 && !IsLinked)
            return null; // nothing to save
        if (SelectedProject is null)
            return $"Connect, then pick the {TrackerLabel} project to link.";
        return null;
    }

    protected override async Task ApplyAsync()
    {
        if (SelectedProject is null)
        {
            Done = "Nothing changed";
            return;
        }
        var linked = await Api.TrackerLinkAsync(Url.Trim(), SelectedProject.Id, PushOnPublish, PublishStatus.Trim(), Tracker);
        var first = _link is null || _link.ProjectId != linked.Link.ProjectId;
        Done = first
            ? $"Linked to {TrackerLabel} project “{linked.Link.ProjectName}”. Sync with {TrackerLabel} pulls its assets and shots."
            : $"Saved the {TrackerLabel} settings.";
    }
}

/// <summary>One line of the sync preview: what will be created, linked or updated.</summary>
public sealed record SyncRowViewModel(string Op, string Path, string Detail)
{
    public string Marker => Op switch { "create" => "+", "link" => "=", _ => "~" };

    public string OpText => Op switch { "create" => "new", "link" => "link", _ => "update" };
}

/// <summary>Something sync noticed and leaves alone.</summary>
public sealed record SyncFindingViewModel(string Code, string Path, string Message);

/// <summary>
/// Sync with the linked tracker (Kitsu, ftrack, Flow): opens with a dry run (nothing written) listing what would be created,
/// linked and updated, and what is left alone; Apply writes it, then posts any publishes that
/// wait. Nothing is ever deleted.
/// </summary>
public sealed partial class TrackerSyncDialogViewModel : DialogViewModel
{
    private readonly string _label;
    private readonly string _tracker;
    private SyncResult? _preview;
    private int _pending;
    private bool _failed;

    public TrackerSyncDialogViewModel(IHubApi api, string label, string tracker = "kitsu") : base(api)
    {
        _label = label;
        _tracker = tracker;
        _summary = $"Asking {label} what changed…";
        Loading = PreviewAsync();
    }

    /// <summary>The promise under the preview.</summary>
    public string Reassurance => $"Sync only adds and links. Nothing is deleted, here or on {_label}; a rename on {_label} changes the label only, folders keep their names.";

    public override string Title => $"Sync with {_label}";

    public override string SubmitText => !IsLoaded || _failed ? "Close"
        : Rows.Count > 0 ? $"Apply {MainLabel(Rows.Count, "change")}"
        : _pending > 0 ? "Post publishes" : "Close";

    private static string MainLabel(int n, string one) => ProjectSettingsDialogViewModel.Plural(n, one);

    public Task Loading { get; }

    public ObservableCollection<SyncRowViewModel> Rows { get; } = [];

    public ObservableCollection<SyncFindingViewModel> Findings { get; } = [];

    public bool HasRows => Rows.Count > 0;

    public bool HasFindings => Findings.Count > 0;

    [ObservableProperty]
    private bool _isLoaded;

    [ObservableProperty]
    private string _summary;

    [ObservableProperty]
    private string _pulled = "";

    [ObservableProperty]
    private string _pendingText = "";

    public bool HasPending => PendingText.Length > 0;

    private async Task PreviewAsync()
    {
        try
        {
            var preview = await Api.TrackerSyncAsync(dryRun: true, tracker: _tracker);
            _preview = preview;
            foreach (var change in preview.Changes)
                Rows.Add(new SyncRowViewModel(change.Op, change.Path, change.Detail));
            foreach (var finding in preview.Findings)
                Findings.Add(new SyncFindingViewModel(finding.Code, finding.Path, finding.Message));
            int Count(string op) => preview.Counts.TryGetValue(op, out var n) ? n : 0;
            Summary = Rows.Count == 0
                ? $"Nothing to change: this project matches {_label} project “{preview.Link.ProjectName}”."
                : $"From {_label} project “{preview.Link.ProjectName}”: {Count("create")} new, {Count("link")} to link, {Count("update")} to update. Nothing is written until you Apply.";
            Pulled = "Read from " + _label + ": " + string.Join(", ", preview.Pulled.Where(p => p.Value > 0).Select(p => ProjectSettingsDialogViewModel.Plural(p.Value, p.Key.Replace('_', ' '))));
            var status = await Api.TrackerStatusAsync();
            _pending = status.Links.FirstOrDefault(l => l.Tracker == preview.Tracker)?.PendingPushes ?? 0;
            PendingText = _pending > 0
                ? $"{ProjectSettingsDialogViewModel.Plural(_pending, "publish", "publishes")} could not be posted to {_label} earlier; Apply posts {(_pending == 1 ? "it" : "them")}."
                : "";
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            _failed = true;
            Summary = $"Could not read {_label}. Nothing was changed.";
            Error = MainWindowViewModel.Friendly(ex);
        }
        finally
        {
            IsLoaded = true;
            OnPropertyChanged(nameof(HasRows));
            OnPropertyChanged(nameof(HasFindings));
            OnPropertyChanged(nameof(HasPending));
            OnPropertyChanged(nameof(SubmitText));
        }
    }

    protected override string? Validate() => IsLoaded ? null : $"Still asking {_label} what changed…";

    protected override async Task ApplyAsync()
    {
        if (_failed || _preview is null)
        {
            Done = "";
            return;
        }
        var parts = new List<string>();
        if (Rows.Count > 0)
        {
            var applied = await Api.TrackerSyncAsync(dryRun: false, tracker: _tracker);
            parts.Add($"{MainLabel(applied.Applied, "change")} applied");
            if (applied.Failed.Count > 0)
                parts.Add($"{applied.Failed.Count} failed: {applied.Failed[0].Message}");
        }
        if (_pending > 0)
        {
            var outcomes = await Api.TrackerPushAsync(tracker: _tracker);
            var posted = outcomes.Count(o => o.State == "posted");
            parts.Add($"{ProjectSettingsDialogViewModel.Plural(posted, "publish", "publishes")} posted");
            var still = outcomes.Count(o => o.State == "pending");
            if (still > 0)
                parts.Add($"{still} still waiting");
        }
        Done = parts.Count == 0 ? $"Already in sync with {_label}" : $"Synced with {_label}: {string.Join("; ", parts)}";
    }
}
