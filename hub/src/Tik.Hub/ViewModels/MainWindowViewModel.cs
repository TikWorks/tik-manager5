using System.Collections.ObjectModel;
using System.Diagnostics;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Tik.Hub.Rpc;
using Tik.Hub.Services;

namespace Tik.Hub.ViewModels;

/// <summary>
/// The hub window: project picker, the subproject / task / category tree, a category's works
/// with their work versions and their publish's publish versions, presence, search and the
/// Open / Reveal actions. UI-free: views bind to it, tests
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
    private int _workVersionsLoad;
    private int _publishVersionsLoad;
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
        ClearCategory();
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
    private string _categoryTitle = "";

    [ObservableProperty]
    private string _categoryBreadcrumb = "";

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(ShowCategoryHint))]
    private bool _hasCategory;

    public bool ShowCategoryHint => !HasCategory && !IsSearchActive;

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
        LastLoad = value is { IsCategory: true } ? LoadCategoryAsync(value) : Task.CompletedTask;
        if (value is not { IsCategory: true })
        {
            ClearCategory();
            if (value is not null)
                CategoryTitle = value.Label;
        }
    }

    private void ClearCategory()
    {
        Works.Clear();
        WorkVersions.Clear();
        PublishVersions.Clear();
        SelectedWork = null;
        OnPropertyChanged(nameof(HasPublishVersions));
        HasCategory = false;
        CategoryTitle = "";
        CategoryBreadcrumb = "";
    }

    /// <summary>
    /// Fill a category's works (from the tree; no round trip), then the selected work's work
    /// versions and publish versions, and presence.
    /// </summary>
    public async Task LoadCategoryAsync(TreeItemViewModel category, string? selectWorkId = null)
    {
        var load = ++_worksLoad;
        var keepWork = selectWorkId ?? SelectedWork?.Id;
        var keepWorkVersion = SelectedWorkVersion?.Id;
        var keepPublishVersion = SelectedPublishVersion?.Id;
        Works.Clear();
        WorkVersions.Clear();
        PublishVersions.Clear();
        foreach (var node in _tree.Works(category.Id))
            Works.Add(new WorkViewModel(node));
        HasCategory = true;
        IsSearchActive = false;
        CategoryTitle = category.Label;
        CategoryBreadcrumb = string.Join("  ›  ", category.Lineage().Where(i => i.Kind != "project").Select(i => i.Label).SkipLast(1));
        OnPropertyChanged(nameof(HasWorks));
        OnPropertyChanged(nameof(HasPublishVersions));
        var work = Works.FirstOrDefault(w => w.Id == keepWork) ?? Works.FirstOrDefault();
        if (work is not null)
        {
            _selecting = true;
            SelectedWork = work;
            _selecting = false;
            await LoadWorkVersionsAsync(work, keepWorkVersion);
            if (load == _worksLoad)
                await LoadPublishVersionsAsync(work, keepPublishVersion);
        }
        else
        {
            SelectedWork = null;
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

    public ObservableCollection<WorkVersionViewModel> WorkVersions { get; } = [];

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasSelectedWorkVersion))]
    [NotifyCanExecuteChangedFor(nameof(OpenInDccCommand))]
    [NotifyCanExecuteChangedFor(nameof(RevealWorkVersionCommand))]
    private WorkVersionViewModel? _selectedWorkVersion;

    public bool HasSelectedWorkVersion => SelectedWorkVersion is not null;

    [ObservableProperty]
    private int _selectedTab;

    partial void OnSelectedWorkChanged(WorkViewModel? value)
    {
        if (_selecting)
            return;
        LastLoad = value is null ? Task.CompletedTask : LoadWorkAsync(value);
        if (value is null)
        {
            WorkVersions.Clear();
            PublishVersions.Clear();
            OnPropertyChanged(nameof(HasPublishVersions));
        }
    }

    /// <summary>A work's work versions and its publish's publish versions.</summary>
    public async Task LoadWorkAsync(WorkViewModel work)
    {
        await LoadWorkVersionsAsync(work);
        await LoadPublishVersionsAsync(work);
    }

    public async Task LoadWorkVersionsAsync(WorkViewModel work, string? selectWorkVersionId = null)
    {
        var load = ++_workVersionsLoad;
        try
        {
            var versions = NumberOrdering.NewestFirst(await _api.WorkVersionsAsync(work.Id));
            if (load != _workVersionsLoad)
                return; // a newer selection won
            WorkVersions.Clear();
            foreach (var v in versions)
                WorkVersions.Add(new WorkVersionViewModel(v));
            SelectedWorkVersion = WorkVersions.FirstOrDefault(v => v.Id == selectWorkVersionId) ?? WorkVersions.FirstOrDefault();
            OnPropertyChanged(nameof(HasWorkVersions));
            MarkOpenWorkVersions();
        }
        catch (SidecarException ex)
        {
            Error = Friendly(ex);
        }
    }

    public bool HasWorkVersions => WorkVersions.Count > 0;

    // Publish versions ---------------------------------------------------------------------
    /// <summary>The selected work's publish versions (its one publish), newest first.</summary>
    public ObservableCollection<PublishVersionViewModel> PublishVersions { get; } = [];

    public bool HasPublishVersions => PublishVersions.Count > 0;

    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(RevealPublishVersionCommand))]
    private PublishVersionViewModel? _selectedPublishVersion;

    /// <summary>Load a work's publish versions; the live one is selected unless one is kept.</summary>
    public async Task LoadPublishVersionsAsync(WorkViewModel work, string? selectPublishVersionId = null)
    {
        var load = ++_publishVersionsLoad;
        try
        {
            var result = await _api.PublishVersionsAsync(work.Id);
            if (load != _publishVersionsLoad)
                return;
            PublishVersions.Clear();
            foreach (var p in NumberOrdering.NewestFirst(result.PublishVersions))
                PublishVersions.Add(new PublishVersionViewModel(p));
            SelectedPublishVersion = PublishVersions.FirstOrDefault(p => p.Id == selectPublishVersionId)
                ?? PublishVersions.FirstOrDefault(p => p.IsLive)
                ?? PublishVersions.FirstOrDefault();
            OnPropertyChanged(nameof(HasPublishVersions));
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
            MarkOpenWorkVersions();
        }
        catch (SidecarException ex)
        {
            Status = $"Presence unavailable: {ex.Message}";
        }
    }

    /// <summary>Tag each listed work version with who has exactly that work version open.</summary>
    private void MarkOpenWorkVersions()
    {
        var notes = SelectedWork?.Presence.Where(p => !p.IsStale).ToList() ?? [];
        foreach (var version in WorkVersions)
            version.OpenBy = string.Join(", ", notes.Where(p => p.Note.WorkVersionId == version.Id).Select(p => p.Note.Name));
    }

    // Search -------------------------------------------------------------------------------
    [ObservableProperty]
    private string _searchText = "";

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(ShowCategoryHint))]
    [NotifyPropertyChangedFor(nameof(ShowCategoryPanel))]
    private bool _isSearchActive;

    public bool ShowCategoryPanel => HasCategory && !IsSearchActive;

    partial void OnHasCategoryChanged(bool value) => OnPropertyChanged(nameof(ShowCategoryPanel));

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
    /// A path to a scene file jumps straight to its work version; anything else searches works
    /// by work, category, task and subproject names.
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
                    await RevealWorkAsync(found.WorkId, found.WorkVersionId);
                    SearchSummary = $"{Path.GetFileName(trimmed)} is {Display.Number(found.Number)}";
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

    /// <summary>Select a work (and optionally a work version) in the tree and lists.</summary>
    public async Task<bool> RevealWorkAsync(string workId, string? workVersionId = null)
    {
        if (!_tree.CategoryOfWork.TryGetValue(workId, out var categoryId))
        {
            await ReloadTreeAsync(); // written since the tree was loaded?
            if (!_tree.CategoryOfWork.TryGetValue(workId, out categoryId))
            {
                Error = "That work is not in this project's tree (deleted?).";
                return false;
            }
        }
        var category = _tree.Items[categoryId];
        foreach (var item in category.Lineage())
            item.IsExpanded = true;
        _selecting = true;
        SelectedTreeItem = category;
        _selecting = false;
        IsSearchActive = false;
        SelectedTab = 0;
        await LoadCategoryAsync(category, workId);
        if (workVersionId is not null && SelectedWorkVersion?.Id != workVersionId)
            SelectedWorkVersion = WorkVersions.FirstOrDefault(v => v.Id == workVersionId) ?? SelectedWorkVersion;
        return true;
    }

    /// <summary>Focus a work version or work id (TIK_FOCUS_ID from the DCC panel's "Open hub").</summary>
    public async Task FocusAsync(string id)
    {
        if (_tree.CategoryOfWork.ContainsKey(id))
        {
            await RevealWorkAsync(id);
            return;
        }
        try
        {
            var version = await _api.OpenWorkVersionAsync(id);
            await RevealWorkAsync(version.WorkId, version.WorkVersionId);
        }
        catch (SidecarException)
        {
            // Not a work version either; leave the selection alone.
        }
    }

    // Actions --------------------------------------------------------------------------------
    private bool CanActOnWorkVersion() => SelectedWorkVersion is not null;

    [RelayCommand(CanExecute = nameof(CanActOnWorkVersion))]
    private async Task OpenInDcc()
    {
        var version = SelectedWorkVersion;
        var work = SelectedWork;
        if (version is null || work is null)
            return;
        Error = "";
        try
        {
            var location = await _api.OpenWorkVersionAsync(version.Id);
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

    [RelayCommand(CanExecute = nameof(CanActOnWorkVersion))]
    private void RevealWorkVersion()
    {
        var path = SelectedWorkVersion?.AbsPath;
        if (path is not null)
            Reveal(path);
    }

    private bool CanRevealPublishVersion() => SelectedPublishVersion?.Folder is not null;

    [RelayCommand(CanExecute = nameof(CanRevealPublishVersion))]
    private void RevealPublishVersion()
    {
        var path = SelectedPublishVersion?.Folder;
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
            if (SelectedTreeItem is { IsCategory: true } category)
                await LoadCategoryAsync(category);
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
