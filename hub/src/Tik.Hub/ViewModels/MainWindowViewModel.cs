using System.Collections.ObjectModel;
using System.Diagnostics;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Tik.Hub.Rpc;
using Tik.Hub.Services;

namespace Tik.Hub.ViewModels;

/// <summary>
/// The hub window: project picker, folder/task tree, works with versions, products with
/// publishes, presence, search and the Open / Reveal actions. UI-free: views bind to it, tests
/// drive it with a fake <see cref="IHubApi"/>.
/// </summary>
public sealed partial class MainWindowViewModel : ObservableObject, IAsyncDisposable
{
    public const int PresencePollSeconds = 30;
    public const int EventWaitMs = 25_000;

    private readonly IHubApi _api;
    private readonly HubSettings _settings;
    private readonly DccResolver _resolver;
    private readonly Action<ProcessStartInfo> _start;
    private readonly Func<DateTimeOffset> _now;
    private readonly TimeZoneInfo _zone;
    private ProjectTree _tree = new();
    private CancellationTokenSource? _live;
    private CancellationTokenSource? _searchDelay;
    private int _worksLoad;
    private int _versionsLoad;
    private int _publishesLoad;
    private bool _selecting;

    public MainWindowViewModel(
        IHubApi api,
        HubSettings settings,
        DccResolver? resolver = null,
        Action<ProcessStartInfo>? start = null,
        Func<DateTimeOffset>? now = null,
        TimeZoneInfo? zone = null)
    {
        _api = api;
        _settings = settings;
        _resolver = resolver ?? new DccResolver(settings.DccExecutables);
        _start = start ?? Launcher.Start;
        _now = now ?? (() => DateTimeOffset.Now);
        _zone = zone ?? TimeZoneInfo.Local;
        foreach (var recent in settings.RecentProjects)
            RecentProjects.Add(recent);
        Settings = new SettingsViewModel(settings);
    }

    public SettingsViewModel Settings { get; }

    /// <summary>Set by the view: shows a folder picker, returns the chosen path or null.</summary>
    public Func<Task<string?>>? PickFolder { get; set; }

    /// <summary>Set by the view: applies "system", "dark" or "light".</summary>
    public Action<string>? ApplyTheme { get; set; }

    /// <summary>The last selection-driven load, so tests (and the view) can await it.</summary>
    public Task LastLoad { get; private set; } = Task.CompletedTask;

    // Project -----------------------------------------------------------------------------
    public ObservableCollection<string> RecentProjects { get; } = [];

    [ObservableProperty]
    private string _projectPathInput = "";

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(ShowPicker))]
    private bool _isProjectOpen;

    public bool ShowPicker => !IsProjectOpen;

    [ObservableProperty]
    private string _projectName = "";

    [ObservableProperty]
    private string _projectRoot = "";

    [ObservableProperty]
    private string _status = "";

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasError))]
    private string _error = "";

    public bool HasError => Error.Length > 0;

    [ObservableProperty]
    private bool _isBusy;

    [ObservableProperty]
    private string _theme = "system";

    public bool HasRecent => RecentProjects.Count > 0;

    [RelayCommand]
    private Task OpenProject(string? path) => OpenProjectAsync(path ?? ProjectPathInput);

    [RelayCommand]
    private async Task Browse()
    {
        if (PickFolder is null)
            return;
        var chosen = await PickFolder();
        if (!string.IsNullOrEmpty(chosen))
            await OpenProjectAsync(chosen);
    }

    [RelayCommand]
    private void CloseProject()
    {
        StopLiveUpdates();
        IsProjectOpen = false;
        TreeRoots.Clear();
        ClearTask();
        SearchText = "";
    }

    public async Task<bool> OpenProjectAsync(string path)
    {
        path = (path ?? "").Trim().Trim('"');
        if (path.Length == 0)
        {
            Error = "Choose a project folder first.";
            return false;
        }
        Error = "";
        IsBusy = true;
        Status = "Opening project…";
        try
        {
            var opened = await _api.OpenProjectAsync(path);
            if (opened.Projects.Count == 0)
            {
                Error = $"{path} is not a Tik Manager project. Create one with `tik init` or import a TM4 project with `tik import-tm4`.";
                Status = "";
                return false;
            }
            ProjectRoot = opened.ProjectRoot;
            ProjectName = string.Join(", ", opened.Projects.Select(p => p.BodyString("name")));
            await ReloadTreeAsync();
            IsProjectOpen = true;
            RememberRecent(opened.ProjectRoot);
            Status = $"Opened {ProjectName} as {opened.Principal.Name}";
            return true;
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Error = Friendly(ex);
            Status = "";
            return false;
        }
        finally
        {
            IsBusy = false;
        }
    }

    private void RememberRecent(string root)
    {
        _settings.AddRecent(root);
        RecentProjects.Clear();
        foreach (var r in _settings.RecentProjects)
            RecentProjects.Add(r);
        OnPropertyChanged(nameof(HasRecent));
        TrySaveSettings();
    }

    private void TrySaveSettings()
    {
        if (_settings.FilePath is null)
            return;
        try
        {
            _settings.Save();
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            Status = $"Could not save settings: {ex.Message}";
        }
    }

    // Tree ------------------------------------------------------------------------------
    public ObservableCollection<TreeItemViewModel> TreeRoots { get; } = [];

    public ProjectTree Tree => _tree;

    [ObservableProperty]
    private TreeItemViewModel? _selectedTreeItem;

    [ObservableProperty]
    private string _taskTitle = "";

    [ObservableProperty]
    private string _taskBreadcrumb = "";

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(ShowTaskHint))]
    private bool _hasTask;

    public bool ShowTaskHint => !HasTask && !IsSearchActive;

    public async Task ReloadTreeAsync()
    {
        var selectedId = SelectedTreeItem?.Id;
        var expanded = _tree.Items.Values.Where(i => i.IsExpanded).Select(i => i.Id).ToHashSet();
        _tree = TreeBuilder.Build(await _api.TreeAsync());
        _selecting = true;
        try
        {
            TreeRoots.Clear();
            foreach (var root in _tree.Roots)
                TreeRoots.Add(root);
            foreach (var id in expanded)
            {
                if (_tree.Items.TryGetValue(id, out var item))
                    item.IsExpanded = true;
            }
            if (TreeRoots.Count <= 3)
            {
                foreach (var root in TreeRoots)
                    root.IsExpanded = true;
            }
            SelectedTreeItem = selectedId is not null && _tree.Items.TryGetValue(selectedId, out var again) ? again : null;
        }
        finally
        {
            _selecting = false;
        }
        OnPropertyChanged(nameof(Tree));
    }

    partial void OnSelectedTreeItemChanged(TreeItemViewModel? value)
    {
        if (_selecting)
            return;
        foreach (var parent in value?.Lineage().SkipLast(1) ?? [])
            parent.IsExpanded = true; // a selection made in code must be visible
        LastLoad = value is { IsTask: true } ? LoadTaskAsync(value) : Task.CompletedTask;
        if (value is not { IsTask: true })
        {
            ClearTask();
            if (value is not null)
                TaskTitle = value.Label;
        }
    }

    private void ClearTask()
    {
        Works.Clear();
        Products.Clear();
        Versions.Clear();
        Publishes.Clear();
        SelectedWork = null;
        SelectedProduct = null;
        HasTask = false;
        TaskTitle = "";
        TaskBreadcrumb = "";
    }

    /// <summary>Fill works and products for a task (from the tree; no round trip) and presence.</summary>
    public async Task LoadTaskAsync(TreeItemViewModel task, string? selectWorkId = null)
    {
        var load = ++_worksLoad;
        var keepWork = selectWorkId ?? SelectedWork?.Id;
        var keepVersion = SelectedVersion?.Id;
        var keepProduct = SelectedProduct?.Id;
        Works.Clear();
        Products.Clear();
        Versions.Clear();
        Publishes.Clear();
        foreach (var node in _tree.Works(task.Id))
            Works.Add(new WorkViewModel(node));
        foreach (var node in _tree.Products(task.Id))
            Products.Add(new ProductViewModel(node));
        HasTask = true;
        IsSearchActive = false;
        TaskTitle = task.Label;
        TaskBreadcrumb = string.Join("  ›  ", task.Lineage().Where(i => i.Kind != "project").Select(i => i.Label).SkipLast(1));
        OnPropertyChanged(nameof(HasWorks));
        OnPropertyChanged(nameof(HasProducts));
        var work = Works.FirstOrDefault(w => w.Id == keepWork) ?? Works.FirstOrDefault();
        if (work is not null)
        {
            _selecting = true;
            SelectedWork = work;
            _selecting = false;
            await LoadVersionsAsync(work, keepVersion);
        }
        else
        {
            SelectedWork = null;
        }
        if (Products.Count > 0 && load == _worksLoad)
        {
            var product = Products.FirstOrDefault(p => p.Id == keepProduct) ?? Products[0];
            _selecting = true;
            SelectedProduct = product;
            _selecting = false;
            await LoadPublishesAsync(product);
        }
        if (load == _worksLoad)
            await RefreshPresenceAsync();
    }

    // Works and versions ---------------------------------------------------------------------
    public ObservableCollection<WorkViewModel> Works { get; } = [];

    public bool HasWorks => Works.Count > 0;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasSelectedWork))]
    private WorkViewModel? _selectedWork;

    public bool HasSelectedWork => SelectedWork is not null;

    public ObservableCollection<VersionViewModel> Versions { get; } = [];

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasSelectedVersion))]
    [NotifyCanExecuteChangedFor(nameof(OpenInDccCommand))]
    [NotifyCanExecuteChangedFor(nameof(RevealVersionCommand))]
    private VersionViewModel? _selectedVersion;

    public bool HasSelectedVersion => SelectedVersion is not null;

    [ObservableProperty]
    private int _selectedTab;

    partial void OnSelectedWorkChanged(WorkViewModel? value)
    {
        if (_selecting)
            return;
        LastLoad = value is null ? Task.CompletedTask : LoadVersionsAsync(value);
        if (value is null)
            Versions.Clear();
    }

    public async Task LoadVersionsAsync(WorkViewModel work, string? selectVersionId = null)
    {
        var load = ++_versionsLoad;
        try
        {
            var versions = VersionOrdering.NewestFirst(await _api.VersionsAsync(work.Id));
            if (load != _versionsLoad)
                return; // a newer selection won
            Versions.Clear();
            foreach (var v in versions)
                Versions.Add(new VersionViewModel(v));
            SelectedVersion = Versions.FirstOrDefault(v => v.Id == selectVersionId) ?? Versions.FirstOrDefault();
            OnPropertyChanged(nameof(HasVersions));
            MarkOpenVersions();
        }
        catch (SidecarException ex)
        {
            Error = Friendly(ex);
        }
    }

    public bool HasVersions => Versions.Count > 0;

    // Products and publishes --------------------------------------------------------------------
    public ObservableCollection<ProductViewModel> Products { get; } = [];

    public bool HasProducts => Products.Count > 0;

    [ObservableProperty]
    private ProductViewModel? _selectedProduct;

    public ObservableCollection<PublishViewModel> Publishes { get; } = [];

    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(RevealPublishCommand))]
    private PublishViewModel? _selectedPublish;

    partial void OnSelectedProductChanged(ProductViewModel? value)
    {
        if (_selecting)
            return;
        LastLoad = value is null ? Task.CompletedTask : LoadPublishesAsync(value);
        if (value is null)
            Publishes.Clear();
    }

    public async Task LoadPublishesAsync(ProductViewModel product)
    {
        var load = ++_publishesLoad;
        try
        {
            var result = await _api.PublishesAsync(product.Id);
            if (load != _publishesLoad)
                return;
            Publishes.Clear();
            foreach (var p in VersionOrdering.NewestFirst(result.Publishes))
                Publishes.Add(new PublishViewModel(p));
            SelectedPublish = Publishes.FirstOrDefault(p => p.IsLive) ?? Publishes.FirstOrDefault();
        }
        catch (SidecarException ex)
        {
            Error = Friendly(ex);
        }
    }

    // Presence -----------------------------------------------------------------------------
    public async Task RefreshPresenceAsync()
    {
        if (Works.Count == 0)
            return;
        var works = Works.ToList();
        try
        {
            var seen = await _api.WhoHasOpenAsync(works.Select(w => w.Id).ToList());
            var now = _now();
            foreach (var work in works)
                work.SetPresence(seen.TryGetValue(work.Id, out var notes) ? notes : [], now, _zone);
            MarkOpenVersions();
        }
        catch (SidecarException ex)
        {
            Status = $"Presence unavailable: {ex.Message}";
        }
    }

    /// <summary>Tag each listed version with who has exactly that version open.</summary>
    private void MarkOpenVersions()
    {
        var notes = SelectedWork?.Presence.Where(p => !p.IsStale).ToList() ?? [];
        foreach (var version in Versions)
            version.OpenBy = string.Join(", ", notes.Where(p => p.Note.VersionId == version.Id).Select(p => p.Note.Name));
    }

    // Search -------------------------------------------------------------------------------
    [ObservableProperty]
    private string _searchText = "";

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(ShowTaskHint))]
    [NotifyPropertyChangedFor(nameof(ShowTaskPanel))]
    private bool _isSearchActive;

    public bool ShowTaskPanel => HasTask && !IsSearchActive;

    partial void OnHasTaskChanged(bool value) => OnPropertyChanged(nameof(ShowTaskPanel));

    public ObservableCollection<SearchHitViewModel> SearchResults { get; } = [];

    [ObservableProperty]
    private string _searchSummary = "";

    partial void OnSearchTextChanged(string value)
    {
        _searchDelay?.Cancel();
        if (string.IsNullOrWhiteSpace(value))
        {
            SearchResults.Clear();
            IsSearchActive = false;
            SearchSummary = "";
            return;
        }
        var cts = _searchDelay = new CancellationTokenSource();
        LastLoad = DelayedSearchAsync(value, cts.Token);
    }

    private async Task DelayedSearchAsync(string query, CancellationToken ct)
    {
        try
        {
            await Task.Delay(SearchDelay, ct);
            await SearchAsync(query, ct);
        }
        catch (OperationCanceledException)
        {
        }
    }

    /// <summary>Wait before searching while the user types. Zero in tests.</summary>
    public TimeSpan SearchDelay { get; set; } = TimeSpan.FromMilliseconds(250);

    /// <summary>
    /// A path to a scene file jumps straight to its version; anything else searches works by
    /// work, task and folder names.
    /// </summary>
    public async Task SearchAsync(string query, CancellationToken ct = default)
    {
        if (!IsProjectOpen || string.IsNullOrWhiteSpace(query))
            return;
        try
        {
            var trimmed = query.Trim().Trim('"');
            if (Path.IsPathRooted(trimmed) && DccResolver.DccForFile(trimmed) is not null)
            {
                var found = await _api.ContextForPathAsync(trimmed, ct);
                if (found is not null)
                {
                    await RevealWorkAsync(found.WorkId, found.VersionId);
                    SearchSummary = $"{Path.GetFileName(trimmed)} is {Display.VersionNumber(found.Number)}";
                    return;
                }
            }
            var result = await _api.SearchWorksAsync(trimmed, 100, ct);
            ct.ThrowIfCancellationRequested();
            SearchResults.Clear();
            foreach (var hit in result.Hits)
                SearchResults.Add(new SearchHitViewModel(hit));
            IsSearchActive = true;
            SearchSummary = result.Hits.Count switch
            {
                0 => $"Nothing matches “{trimmed}”",
                1 => "1 work",
                var n => result.Truncated ? $"First {n} works" : $"{n} works",
            };
        }
        catch (SidecarException ex)
        {
            Error = Friendly(ex);
        }
    }

    [RelayCommand]
    private Task OpenSearchHit(SearchHitViewModel? hit) =>
        hit is null ? Task.CompletedTask : RevealWorkAsync(hit.Hit.Work.Id, hit.Hit.Latest?.Id);

    [RelayCommand]
    private void ClearSearch() => SearchText = "";

    /// <summary>Select a work (and optionally a version) in the tree and lists.</summary>
    public async Task<bool> RevealWorkAsync(string workId, string? versionId = null)
    {
        if (!_tree.TaskOfWork.TryGetValue(workId, out var taskId))
        {
            await ReloadTreeAsync(); // written since the tree was loaded?
            if (!_tree.TaskOfWork.TryGetValue(workId, out taskId))
            {
                Error = "That work is not in this project's tree (deleted?).";
                return false;
            }
        }
        var task = _tree.Items[taskId];
        foreach (var item in task.Lineage())
            item.IsExpanded = true;
        _selecting = true;
        SelectedTreeItem = task;
        _selecting = false;
        IsSearchActive = false;
        SelectedTab = 0;
        await LoadTaskAsync(task, workId);
        if (versionId is not null && SelectedVersion?.Id != versionId)
            SelectedVersion = Versions.FirstOrDefault(v => v.Id == versionId) ?? SelectedVersion;
        return true;
    }

    /// <summary>Focus a version or work id (TIK_FOCUS_ID from the DCC panel's "Open hub").</summary>
    public async Task FocusAsync(string id)
    {
        if (_tree.TaskOfWork.ContainsKey(id))
        {
            await RevealWorkAsync(id);
            return;
        }
        try
        {
            var version = await _api.OpenVersionAsync(id);
            await RevealWorkAsync(version.WorkId, version.VersionId);
        }
        catch (SidecarException)
        {
            // Not a version either; leave the selection alone.
        }
    }

    // Actions --------------------------------------------------------------------------------
    private bool CanActOnVersion() => SelectedVersion is not null;

    [RelayCommand(CanExecute = nameof(CanActOnVersion))]
    private async Task OpenInDcc()
    {
        var version = SelectedVersion;
        var work = SelectedWork;
        if (version is null || work is null)
            return;
        Error = "";
        try
        {
            var location = await _api.OpenVersionAsync(version.Id);
            if (!File.Exists(location.AbsPath))
            {
                Error = $"The scene file is missing: {location.AbsPath}";
                return;
            }
            var dcc = DccResolver.NormaliseDcc(work.Dcc, location.AbsPath);
            if (dcc is null)
            {
                Error = $"Cannot tell which application opens {Path.GetFileName(location.AbsPath)}.";
                return;
            }
            var exe = _resolver.Resolve(dcc, version.DccVersion);
            if (exe is null)
            {
                Error = $"{Display.DccName(dcc)} was not found. Set its executable under Settings (dcc_executables.{dcc} in {_settings.FilePath ?? HubSettings.DefaultPath()}).";
                return;
            }
            _start(Launcher.OpenInDcc(exe, location.AbsPath, ProjectRoot));
            Status = $"Opening {work.Label} {version.NumberText} in {Display.DccName(dcc)} ({exe.Path})";
        }
        catch (Exception ex) when (ex is SidecarException or System.ComponentModel.Win32Exception or InvalidOperationException)
        {
            Error = Friendly(ex);
        }
    }

    [RelayCommand(CanExecute = nameof(CanActOnVersion))]
    private void RevealVersion()
    {
        var path = SelectedVersion?.AbsPath;
        if (path is not null)
            Reveal(path);
    }

    private bool CanRevealPublish() => SelectedPublish?.Folder is not null;

    [RelayCommand(CanExecute = nameof(CanRevealPublish))]
    private void RevealPublish()
    {
        var path = SelectedPublish?.Folder;
        if (path is not null)
            Reveal(path);
    }

    [RelayCommand]
    private void RevealElement(ElementViewModel? element)
    {
        if (element?.AbsPath is not null)
            Reveal(element.AbsPath);
    }

    private void Reveal(string path)
    {
        try
        {
            _start(Launcher.Reveal(path));
        }
        catch (Exception ex) when (ex is System.ComponentModel.Win32Exception or InvalidOperationException)
        {
            Error = $"Could not open the file browser: {ex.Message}";
        }
    }

    [RelayCommand]
    private async Task Refresh()
    {
        if (!IsProjectOpen)
            return;
        try
        {
            await ReloadTreeAsync();
            if (SelectedTreeItem is { IsTask: true } task)
                await LoadTaskAsync(task);
            Status = "Up to date";
        }
        catch (SidecarException ex)
        {
            Error = Friendly(ex);
        }
    }

    [RelayCommand]
    private void DismissError() => Error = "";

    [RelayCommand]
    private void ToggleTheme()
    {
        Theme = Theme switch
        {
            "dark" => "light",
            "light" => "system",
            _ => "dark",
        };
        _settings.Theme = Theme;
        ApplyTheme?.Invoke(Theme);
        TrySaveSettings();
    }

    // Live updates -------------------------------------------------------------------------
    /// <summary>Long-poll events and poll presence while a project is open.</summary>
    public void StartLiveUpdates(Func<Func<Task>, Task>? onUi = null)
    {
        StopLiveUpdates();
        var cts = _live = new CancellationTokenSource();
        onUi ??= f => f();
        _ = Task.Run(() => EventLoopAsync(onUi, cts.Token));
        _ = Task.Run(() => PresenceLoopAsync(onUi, cts.Token));
    }

    public void StopLiveUpdates()
    {
        _live?.Cancel();
        _live = null;
    }

    private async Task EventLoopAsync(Func<Func<Task>, Task> onUi, CancellationToken ct)
    {
        while (!ct.IsCancellationRequested)
        {
            try
            {
                if (IsProjectOpen && await _api.WaitForChangesAsync(EventWaitMs, ct))
                    await onUi(Refresh);
                else if (!IsProjectOpen)
                    await Task.Delay(1000, ct);
            }
            catch (OperationCanceledException)
            {
                return;
            }
            catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
            {
                await onUi(() =>
                {
                    Status = $"Live refresh paused: {ex.Message}";
                    return Task.CompletedTask;
                });
                try
                {
                    await Task.Delay(5000, ct);
                }
                catch (OperationCanceledException)
                {
                    return;
                }
            }
        }
    }

    private async Task PresenceLoopAsync(Func<Func<Task>, Task> onUi, CancellationToken ct)
    {
        while (!ct.IsCancellationRequested)
        {
            try
            {
                await Task.Delay(TimeSpan.FromSeconds(PresencePollSeconds), ct);
                await onUi(RefreshPresenceAsync);
            }
            catch (OperationCanceledException)
            {
                return;
            }
        }
    }

    internal static string Friendly(Exception ex) => ex switch
    {
        SidecarRpcException rpc => rpc.RpcMessage,
        SidecarTransportException { Unreachable: true } => "The engine helper (sidecar) is not running. Check the Python path in Settings.",
        _ => ex.Message,
    };

    public async ValueTask DisposeAsync()
    {
        StopLiveUpdates();
        await _api.DisposeAsync();
    }
}
