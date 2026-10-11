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
    private IReadOnlyList<TreeNode> _nodes = [];
    private string? _projectId;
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
    [NotifyPropertyChangedFor(nameof(IsTreeEmpty))]
    [NotifyCanExecuteChangedFor(nameof(NewSubprojectCommand))]
    [NotifyCanExecuteChangedFor(nameof(NewTaskCommand))]
    [NotifyCanExecuteChangedFor(nameof(EditMetadataCommand))]
    [NotifyCanExecuteChangedFor(nameof(ProjectSettingsCommand))]
    [NotifyCanExecuteChangedFor(nameof(PublishWorkflowsCommand))]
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
        Dialog = null;
        TrackerLabel = "";
        TreeRoots.Clear();
        ClearCategory();
        SearchText = "";
        Relay = null;
        Seat = null;
        InboxCount = 0;
        SeatSubmissions.Clear();
        SelectionAssignments.Clear();
        ShowSelectionAssignments = false;
    }

    // New Project and Import TM4 Project (TM4's project manager): on the start screen, and in
    // the Projects menu while a project is open. Both open the project they make.

    /// <summary>Where a new project goes by default: beside the last project opened.</summary>
    private string DefaultParentFolder()
    {
        var last = RecentProjects.FirstOrDefault();
        return last is null ? "" : Path.GetDirectoryName(last.TrimEnd('/', '\\')) ?? "";
    }

    [RelayCommand]
    private void NewProject()
    {
        var dialog = new NewProjectDialogViewModel(_api, DefaultParentFolder(), PickFolder);
        dialog.AfterApplied = async d =>
        {
            if (d is NewProjectDialogViewModel { Created: { } created } && await OpenProjectAsync(created.ProjectRoot))
            {
                Status = d.Done;
                // Show the structure the template made: its subprojects open, as TM4 shows a new project.
                if (created.Template is not null)
                    foreach (var item in Tree.Items.Values.Where(i => i.Node.Kind == "subproject"))
                        item.IsExpanded = true;
            }
        };
        OpenDialog(dialog);
    }

    [RelayCommand]
    private void ImportTm4()
    {
        var dialog = new Tm4ImportDialogViewModel(_api, "", PickFolder);
        dialog.AfterApplied = async d =>
        {
            if (d is Tm4ImportDialogViewModel { Result: { } result } && await OpenProjectAsync(result.ProjectRoot))
                Status = d.Done;
        };
        OpenDialog(dialog);
    }

    /// <summary>TM4's Set Project as A Structure Template, for the open project.</summary>
    [RelayCommand]
    private void SaveAsTemplate()
    {
        if (!IsProjectOpen)
            return;
        var dialog = new SaveTemplateDialogViewModel(_api, ProjectName);
        dialog.AfterApplied = _ => Task.CompletedTask; // nothing in the project changed
        OpenDialog(dialog);
    }

    /// <summary>The header's Projects menu while a project is open.</summary>
    public IReadOnlyList<TreeMenuEntry> ProjectsMenu() =>
    [
        new("Open Another Project…", CloseProjectCommand),
        TreeMenuEntry.Separator,
        new("New Project…", NewProjectCommand),
        new("Import TM4 Project…", ImportTm4Command),
        TreeMenuEntry.Separator,
        new("Save as Template…", SaveAsTemplateCommand),
    ];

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
                Error = File.Exists(Path.Combine(path, "tikDatabase", "project_structure.json"))
                    ? $"{path} is a Tik Manager 4 project. Bring it in with Import TM4 Project."
                    : $"{path} is not a Tik Manager project. Make one with New Project, or bring a TM4 project in with Import TM4 Project.";
                Status = "";
                return false;
            }
            ProjectRoot = opened.ProjectRoot;
            ProjectName = string.Join(", ", opened.Projects.Select(p => p.BodyString("name")));
            _projectId = opened.Projects[0].Id;
            Dialog = null;
            await ReloadTreeAsync();
            IsProjectOpen = true;
            RememberRecent(opened.ProjectRoot);
            Status = $"Opened {ProjectName} as {opened.Principal.Name}";
            Relay = null;
            LastRelayCheck = RefreshRelayAsync(); // asks the relay: never holds up the window
            Seat = null;
            SeatSubmissions.Clear();
            LastInboxCheck = RefreshInboxAsync();
            LastSeatCheck = RefreshSeatAsync(); // a freelancer's sandbox? asks their gateway too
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
    [NotifyPropertyChangedFor(nameof(IsSelectedDeleted))]
    [NotifyPropertyChangedFor(nameof(HintTitle))]
    [NotifyPropertyChangedFor(nameof(HintText))]
    [NotifyPropertyChangedFor(nameof(IsSelectedLive))]
    [NotifyCanExecuteChangedFor(nameof(EditCommand))]
    [NotifyCanExecuteChangedFor(nameof(DeleteCommand))]
    [NotifyCanExecuteChangedFor(nameof(RestoreCommand))]
    [NotifyCanExecuteChangedFor(nameof(EditMetadataCommand))]
    [NotifyCanExecuteChangedFor(nameof(PublishWorkflowsCommand))]
    private TreeItemViewModel? _selectedTreeItem;

    /// <summary>The selected item is itself deleted (the toolbar offers Restore).</summary>
    public bool IsSelectedDeleted => SelectedTreeItem is { IsDeleted: true };

    public bool IsSelectedLive => !IsSelectedDeleted;

    /// <summary>The middle panel's heading while no category is chosen.</summary>
    public string HintTitle => SelectedTreeItem is { IsCategory: false } item ? item.Label : "Pick a category";

    public string HintText => SelectedTreeItem switch
    {
        { IsDeleted: true } => "Deleted. Restore it to work in it again; nothing was removed from disk.",
        { IsDimmed: true } => "Inside a deleted item. Restore that one to bring this back.",
        { IsSubproject: true } item => $"A subproject ({item.Type}). Pick a category below it, or add subprojects and tasks with the buttons above the tree or a right-click.",
        { IsTask: true } => "A task. Pick one of its categories to see its works. Edit adds, renames and deletes categories.",
        _ => "The category's works and their publishes show here.",
    };

    /// <summary>The project has no subprojects or tasks yet: the tree shows how to add them.</summary>
    public bool IsTreeEmpty => IsProjectOpen && TreeRoots.Count == 0;

    [ObservableProperty]
    private string _categoryTitle = "";

    [ObservableProperty]
    private string _categoryBreadcrumb = "";

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(ShowCategoryHint))]
    private bool _hasCategory;

    public bool ShowCategoryHint => !HasCategory && !IsSearchActive;

    /// <summary>
    /// Reload the tree, keeping expansion and the selection: <paramref name="selectId"/> when
    /// given, else the current item, else (it was deleted) the nearest item above it.
    /// </summary>
    public async Task ReloadTreeAsync(string? selectId = null)
    {
        var previous = SelectedTreeItem;
        var expanded = _tree.Items.Values.Where(i => i.IsExpanded).Select(i => i.Id).ToHashSet();
        _nodes = await _api.TreeAsync(includeDeleted: true);
        await LoadConflictsAsync();
        _tree = TreeBuilder.Build(_nodes, ShowDeleted);
        foreach (var item in _tree.Items.Values)
            item.ConflictText = ConflictsOf(item.Id, item.Node.Conflicts);
        var candidates = new List<string>();
        if (selectId is not null)
            candidates.Add(selectId);
        if (previous is not null)
            candidates.AddRange(previous.Lineage().Reverse().Select(i => i.Id));
        var selectedId = candidates.FirstOrDefault(id => _tree.Items.TryGetValue(id, out var item) && IsShown(item));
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
        UpdateTrackerLink();
        OnPropertyChanged(nameof(Tree));
        OnPropertyChanged(nameof(IsTreeEmpty));
        OnPropertyChanged(nameof(IsSelectedDeleted));
        OnPropertyChanged(nameof(IsSelectedLive));
        EditCommand.NotifyCanExecuteChanged();
        DeleteCommand.NotifyCanExecuteChanged();
        RestoreCommand.NotifyCanExecuteChanged();
        EditMetadataCommand.NotifyCanExecuteChanged();
    }

    /// <summary>A flattened single project is not a row of the tree.</summary>
    private bool IsShown(TreeItemViewModel item) => !item.IsProject || _tree.Roots.Contains(item);

    partial void OnSelectedTreeItemChanged(TreeItemViewModel? value)
    {
        if (_selecting)
            return;
        ShowSelection(value);
    }

    /// <summary>Expand to the item and fill the middle panel for it.</summary>
    private void ShowSelection(TreeItemViewModel? value)
    {
        foreach (var parent in value?.Lineage().SkipLast(1) ?? [])
            parent.IsExpanded = true; // a selection made in code must be visible
        LastLoad = value is { IsCategory: true } ? LoadCategoryAsync(value) : Task.CompletedTask;
        LoadSelectionMetadata(value);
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
        CurrentCategory = null;
        CategoryTitle = "";
        CategoryBreadcrumb = "";
    }

    /// <summary>
    /// Fill a category's works (from the tree; no round trip), then the selected work's work
    /// versions and publish versions, and presence.
    /// </summary>
    public async Task LoadCategoryAsync(TreeItemViewModel category, string? selectWorkId = null,
        string? selectWorkVersionId = null, string? selectPublishVersionId = null)
    {
        var load = ++_worksLoad;
        var keepWork = selectWorkId ?? SelectedWork?.Id;
        var keepWorkVersion = selectWorkVersionId ?? SelectedWorkVersion?.Id;
        var keepPublishVersion = selectPublishVersionId ?? SelectedPublishVersion?.Id;
        CurrentCategory = category;
        Works.Clear();
        WorkVersions.Clear();
        PublishVersions.Clear();
        foreach (var node in _tree.Works(category.Id))
            Works.Add(new WorkViewModel(node) { ConflictText = ConflictsOf(node.Id, node.Conflicts) });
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
        NotifyWorkCommands();
    }

    // Editing the structure ------------------------------------------------------------------
    // TM4's shape: right-click the tree (or its empty space for the top level) for New
    // Subproject, New Task, Edit and Delete; the same actions sit above the tree. Every edit
    // is an annotation the engine writes; nothing on disk moves or is deleted.

    /// <summary>Show deleted subprojects, tasks and categories, dimmed, so they can be restored.</summary>
    [ObservableProperty]
    private bool _showDeleted;

    partial void OnShowDeletedChanged(bool value)
    {
        if (IsProjectOpen)
            LastLoad = ReloadAndShowAsync(null);
    }

    [RelayCommand]
    private void ToggleShowDeleted() => ShowDeleted = !ShowDeleted;

    /// <summary>The open dialog (drawn over the window), or null.</summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasDialog))]
    private DialogViewModel? _dialog;

    public bool HasDialog => Dialog is not null;

    /// <summary>The project record's tree item (a flattened single project is not a row).</summary>
    public TreeItemViewModel? ProjectItem => _projectId is not null && _tree.Items.TryGetValue(_projectId, out var p) ? p : null;

    /// <summary>Where a new subproject or task goes when <paramref name="item"/> is chosen.</summary>
    private TreeItemViewModel? ContainerFor(TreeItemViewModel? item) => item switch
    {
        null => ProjectItem,
        { IsProject: true } or { IsSubproject: true } => item,
        { IsTask: true } => item.Parent ?? ProjectItem,
        { IsCategory: true } => item.Parent?.Parent ?? ProjectItem,
        _ => ProjectItem,
    };

    private string WhereOf(TreeItemViewModel? container) => container?.Breadcrumb ?? ProjectName;

    /// <summary>Labels of the live siblings of one kind (the engine's uniqueness rule).</summary>
    private List<string> Siblings(string? parentId, string kind, string? exceptId = null) =>
        _nodes.Where(n => n.ParentId == parentId && n.Kind == kind && !n.Deleted && n.Id != exceptId)
            .Select(n => n.Label).ToList();

    private bool CanCreate(TreeItemViewModel? item) => IsProjectOpen;

    private bool CanChange(TreeItemViewModel? item) => (item ?? SelectedTreeItem) is { IsProject: false, IsDimmed: false };

    private bool CanRestore(TreeItemViewModel? item) => (item ?? SelectedTreeItem) is { IsDeleted: true };

    private TreeItemViewModel? LiveContainer(TreeItemViewModel? item)
    {
        var container = ContainerFor(item ?? SelectedTreeItem);
        if (container is { IsDimmed: true })
        {
            Error = $"{container.Label} is deleted. Restore it before adding to it.";
            return null;
        }
        return container;
    }

    [RelayCommand(CanExecute = nameof(CanCreate))]
    private void NewSubproject(TreeItemViewModel? item)
    {
        var container = LiveContainer(item);
        var parentId = container?.Id ?? _projectId;
        if (parentId is null)
            return;
        // A subproject under a sequence is usually a shot, under anything else an asset.
        var type = container is { IsSubproject: true, Type: "sequence" or "episode" } ? "shot" : "asset";
        OpenDialog(new SubprojectDialogViewModel(_api, parentId, WhereOf(container), Siblings(parentId, "subproject"), type));
    }

    [RelayCommand(CanExecute = nameof(CanCreate))]
    private void NewTask(TreeItemViewModel? item)
    {
        var container = LiveContainer(item);
        var parentId = container?.Id ?? _projectId;
        if (parentId is null)
            return;
        OpenDialog(new TaskDialogViewModel(_api, parentId, container?.IsSubproject == true ? container.Type : "", WhereOf(container), Siblings(parentId, "task")));
    }

    [RelayCommand(CanExecute = nameof(CanChange))]
    private void Edit(TreeItemViewModel? item)
    {
        item ??= SelectedTreeItem;
        if (item is null || item.IsProject)
            return;
        var parentId = item.Node.ParentId;
        var siblings = Siblings(parentId, item.Kind, item.Id);
        var where = WhereOf(item.Parent ?? ProjectItem);
        switch (item.Kind)
        {
            case "subproject":
                OpenDialog(new SubprojectDialogViewModel(_api, item, where, siblings));
                break;
            case "task":
                var categories = _nodes.Where(n => n.ParentId == item.Id && n.Kind == "category").OrderBy(n => n.Id, StringComparer.Ordinal);
                var parentType = item.Parent is { IsSubproject: true } parent ? parent.Type : "";
                OpenDialog(new TaskDialogViewModel(_api, item, parentType, where, siblings, categories));
                break;
            default:
                OpenDialog(new RenameDialogViewModel(_api, item, where, siblings));
                break;
        }
    }

    [RelayCommand(CanExecute = nameof(CanChange))]
    private void Delete(TreeItemViewModel? item)
    {
        item ??= SelectedTreeItem;
        if (item is null || item.IsProject)
            return;
        OpenDialog(new DeleteDialogViewModel(_api, item, WhereOf(item.Parent ?? ProjectItem)));
    }

    // Metadata --------------------------------------------------------------------------------
    // TM4's metadata (fps, resolution, frame range, mode, custom keys) on the project,
    // subprojects and tasks; everything below inherits the nearest value.

    /// <summary>The record whose metadata a tree item shows: itself, or a category's task.</summary>
    private TreeItemViewModel? MetadataOwner(TreeItemViewModel? item) => item switch
    {
        null => ProjectItem,
        { IsCategory: true } => item.Parent,
        _ => item,
    };

    private bool CanEditMetadata(TreeItemViewModel? item) =>
        IsProjectOpen && MetadataOwner(item ?? SelectedTreeItem) is { IsDimmed: false } owner
        && owner.Kind is "project" or "subproject" or "task";

    [RelayCommand(CanExecute = nameof(CanEditMetadata))]
    private void EditMetadata(TreeItemViewModel? item)
    {
        var owner = MetadataOwner(item ?? SelectedTreeItem);
        if (owner is null || owner.IsDimmed)
            return;
        var label = owner.IsProject ? ProjectName : owner.Label;
        var where = owner.IsProject ? ProjectRoot : WhereOf(owner.Parent ?? ProjectItem);
        OpenDialog(new MetadataDialogViewModel(_api, owner.Id, label, owner.Kind, where));
    }

    /// <summary>What the selected project, subproject or task sees (the panel beside the tree).</summary>
    public ObservableCollection<MetadataSummaryRow> SelectionMetadata { get; } = [];

    public bool HasSelectionMetadata => SelectionMetadata.Count > 0;

    [ObservableProperty]
    private string _selectionMetadataTitle = "";

    [ObservableProperty]
    private bool _showSelectionMetadata;

    private int _metadataLoad;

    /// <summary>The last metadata summary load, so tests can await it.</summary>
    public Task LastMetadataLoad { get; private set; } = Task.CompletedTask;

    private void LoadSelectionMetadata(TreeItemViewModel? value)
    {
        LoadSelectionAssignments(value);
        var owner = value is { IsCategory: true } ? null : MetadataOwner(value);
        if (owner is null || owner.IsDimmed || owner.Kind is not ("project" or "subproject" or "task"))
        {
            ++_metadataLoad;
            SelectionMetadata.Clear();
            ShowSelectionMetadata = false;
            OnPropertyChanged(nameof(HasSelectionMetadata));
            return;
        }
        LastMetadataLoad = LoadSelectionMetadataAsync(owner);
    }

    private async Task LoadSelectionMetadataAsync(TreeItemViewModel owner)
    {
        var load = ++_metadataLoad;
        ResolvedMetadata resolved;
        try
        {
            resolved = await _api.MetadataAsync(owner.Id);
        }
        catch (SidecarException ex)
        {
            Error = Friendly(ex);
            return;
        }
        if (load != _metadataLoad)
            return;
        SelectionMetadata.Clear();
        foreach (var item in resolved.Items)
        {
            var origin = item.Overridden
                ? item.InheritedFrom is null ? "set here" : $"set here · overrides {item.InheritedText}"
                : $"from {item.Source.Label}";
            SelectionMetadata.Add(new MetadataSummaryRow(item.Key, item.Text, origin, item.Overridden));
        }
        SelectionMetadataTitle = owner.IsProject ? $"{ProjectName} metadata" : $"{owner.Label} metadata";
        ShowSelectionMetadata = true;
        OnPropertyChanged(nameof(HasSelectionMetadata));
    }

    [RelayCommand(CanExecute = nameof(CanRestore))]
    private async Task Restore(TreeItemViewModel? item)
    {
        item ??= SelectedTreeItem;
        if (item is not { IsDeleted: true })
            return;
        Error = "";
        try
        {
            await _api.RestoreAsync(item.Id);
            Status = $"Restored {item.Kind} {item.Label}";
            await ReloadAndShowAsync(item.Id);
        }
        catch (SidecarException ex)
        {
            Error = Friendly(ex);
        }
    }

    private void OpenDialog(DialogViewModel dialog)
    {
        Error = "";
        dialog.Closed = OnDialogClosedAsync;
        Dialog = dialog;
    }

    private async Task OnDialogClosedAsync(DialogViewModel dialog, bool applied)
    {
        if (Dialog == dialog)
            Dialog = null;
        if (!applied)
            return;
        Status = dialog.Done;
        if (dialog.AfterApplied is not null)
        {
            try
            {
                await dialog.AfterApplied(dialog);
            }
            catch (SidecarException ex)
            {
                Error = Friendly(ex);
            }
            return;
        }
        var select = dialog is DeleteDialogViewModel deleted && ShowDeleted ? deleted.Item.Id : dialog.SelectId;
        try
        {
            await ReloadAndShowAsync(select, expand: dialog is TaskDialogViewModel);
        }
        catch (SidecarException ex)
        {
            Error = Friendly(ex);
        }
    }

    /// <summary>Reload the tree, select <paramref name="selectId"/> (or keep the selection) and show it.</summary>
    private async Task ReloadAndShowAsync(string? selectId, bool expand = false)
    {
        await ReloadTreeAsync(selectId);
        if (expand && SelectedTreeItem is { } shown)
            shown.IsExpanded = true; // a task just made or edited shows its categories
        ShowSelection(SelectedTreeItem);
        await LastLoad;
    }

    /// <summary>The right-click menu for a tree row, or for the empty space below the rows (null).</summary>
    public IReadOnlyList<TreeMenuEntry> MenuFor(TreeItemViewModel? item)
    {
        if (!IsProjectOpen)
            return [];
        var project = ProjectItem;
        if (item is null || item.IsProject)
        {
            var target = item ?? project;
            return
            [
                new("New Subproject", NewSubprojectCommand, target),
                new("New Task", NewTaskCommand, target),
                TreeMenuEntry.Separator,
                new("Project Metadata…", EditMetadataCommand, project),
                new("Project Settings…", ProjectSettingsCommand),
                new("Publish Workflows…", PublishWorkflowsCommand, project),
                .. (IsTrackerLinked ? new TreeMenuEntry[] { new($"{SyncTrackerText}…", SyncTrackerCommand) } : []),
                new(ShowDeleted ? "Hide Deleted" : "Show Deleted", ToggleShowDeletedCommand),
            ];
        }
        var kind = RenameDialogViewModel.Capital(item.Kind);
        if (item.IsDeleted)
            return WithResolve(item.HasConflict, item, [new($"Restore {kind}", RestoreCommand, item)]);
        if (item.IsDimmed)
        {
            var deleted = item.Lineage().Reverse().First(i => i.IsDeleted);
            return [new($"Restore {deleted.Label} first", null, null, IsEnabled: false)];
        }
        IReadOnlyList<TreeMenuEntry> menu = item.Kind switch
        {
            "subproject" =>
            [
                new("New Subproject", NewSubprojectCommand, item),
                new("New Task", NewTaskCommand, item),
                TreeMenuEntry.Separator,
                new("Edit Subproject…", EditCommand, item),
                new("Edit Metadata…", EditMetadataCommand, item),
                new("Publish Workflow…", PublishWorkflowsCommand, item),
                new("Delete Subproject…", DeleteCommand, item),
            ],
            "task" =>
            [
                new("Edit Task…", EditCommand, item),
                new("Edit Metadata…", EditMetadataCommand, item),
                new("Publish Workflow…", PublishWorkflowsCommand, item),
                TreeMenuEntry.Separator,
                new("Delete Task…", DeleteCommand, item),
            ],
            _ =>
            [
                new($"Rename {kind}…", EditCommand, item),
                new("Publish Workflow…", PublishWorkflowsCommand, item),
                new($"Delete {kind}…", DeleteCommand, item),
            ],
        };
        return WithResolve(item.HasConflict, item, menu);
    }

    // Works and versions ---------------------------------------------------------------------
    public ObservableCollection<WorkViewModel> Works { get; } = [];

    public bool HasWorks => Works.Count > 0;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasSelectedWork))]
    [NotifyCanExecuteChangedFor(nameof(IngestVersionCommand))]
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
        NotifyWorkCommands();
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
            var versions = NumberOrdering.NewestFirst(await _api.WorkVersionsAsync(work.Id, ShowDeleted));
            if (load != _workVersionsLoad)
                return; // a newer selection won
            WorkVersions.Clear();
            foreach (var v in versions)
                WorkVersions.Add(new WorkVersionViewModel(v) { ConflictText = ConflictsOf(v.Record.Id, v.Conflicts) });
            SelectedWorkVersion = WorkVersions.FirstOrDefault(v => v.Id == selectWorkVersionId) ?? WorkVersions.FirstOrDefault();
            OnPropertyChanged(nameof(HasWorkVersions));
            MarkOpenWorkVersions();
            NotifyWorkCommands();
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
            var result = await _api.PublishVersionsAsync(work.Id, ShowDeleted);
            if (load != _publishVersionsLoad)
                return;
            PublishVersions.Clear();
            foreach (var p in NumberOrdering.NewestFirst(result.PublishVersions))
                PublishVersions.Add(new PublishVersionViewModel(p) { ConflictText = ConflictsOf(p.Record.Id, p.Conflicts) });
            SelectedPublishVersion = PublishVersions.FirstOrDefault(p => p.Id == selectPublishVersionId)
                ?? PublishVersions.FirstOrDefault(p => p.IsLive)
                ?? PublishVersions.FirstOrDefault();
            OnPropertyChanged(nameof(HasPublishVersions));
            NotifyWorkCommands();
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

    /// <summary>
    /// Why no executable opens a <paramref name="dcc"/> scene: the version the scene was saved
    /// with is not installed (naming the ones that are), or the DCC is not found at all.
    /// </summary>
    private string DccNotFound(string dcc, string? dccVersion)
    {
        var name = Display.DccName(dcc);
        var where = $"Set its executable under Settings (dcc_executables.{dcc} in {_settings.FilePath ?? HubSettings.DefaultPath()}).";
        var installed = _resolver.Installed(dcc);
        if (installed.Count > 0 && !string.IsNullOrWhiteSpace(dccVersion))
        {
            var found = string.Join(", ", installed.Select(InstallFolderName));
            return $"This work version was saved with {name} {dccVersion}, which was not found (found: {found}). {where}";
        }
        return $"{name} was not found. {where}";
    }

    /// <summary>"Maya2027" for <c>D:\Program Files\Maya2027\bin\maya.exe</c>, on any OS.</summary>
    private static string InstallFolderName(string exe)
    {
        var parts = exe.Split(['/', '\\'], StringSplitOptions.RemoveEmptyEntries);
        return parts.Length >= 3 ? parts[^3] : exe;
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
        if (LoadsInAttachedDcc(work))
        {
            await LoadInDccAsync(work, version);
            return;
        }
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
                Error = DccNotFound(dcc, version.DccVersion);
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
    private Task Refresh() => ReloadAllAsync(announce: true);

    /// <summary>
    /// Reload the tree and what is selected. Only the Refresh button says "Up to date": a live
    /// reload (another hub, a DCC, the CLI) keeps the status of what this user just did.
    /// </summary>
    private async Task ReloadAllAsync(bool announce)
    {
        if (!IsProjectOpen)
            return;
        try
        {
            var before = SelectedTreeItem?.Id;
            await ReloadTreeAsync();
            if (SelectedTreeItem?.Id != before)
            {
                // Someone deleted what was selected: the selection moved up the tree.
                ShowSelection(SelectedTreeItem);
                await LastLoad;
            }
            else if (SelectedTreeItem is { IsCategory: true } category)
            {
                await LoadCategoryAsync(category);
            }
            else
            {
                // Metadata set elsewhere (another hub, tik metadata) shows beside the tree too.
                LoadSelectionMetadata(SelectedTreeItem);
                await LastMetadataLoad;
            }
            await RefreshInboxAsync();
            if (announce)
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
                    await onUi(() => ReloadAllAsync(announce: false));
                else if (!IsProjectOpen)
                    await Task.Delay(1000, ct);
            }
            catch (Exception ex) when (ex is OperationCanceledException or ObjectDisposedException)
            {
                return; // stopped, or the window (and its sidecar) went away mid-poll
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
                await onUi(RefreshRelayAsync);
            }
            catch (Exception ex) when (ex is OperationCanceledException or ObjectDisposedException)
            {
                return; // stopped, or the window (and its sidecar) went away mid-poll
            }
        }
    }

    // Relay ---------------------------------------------------------------------------------
    /// <summary>The project's relay as last checked; null before the first check or without a project.</summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(ShowRelay))]
    [NotifyPropertyChangedFor(nameof(RelayText))]
    [NotifyPropertyChangedFor(nameof(RelayTip))]
    [NotifyPropertyChangedFor(nameof(RelayConnected))]
    [NotifyPropertyChangedFor(nameof(RelayWarning))]
    [NotifyPropertyChangedFor(nameof(RelayProblem))]
    private RelayStatus? _relay;

    /// <summary>The last relay check, so tests (and the view) can await it.</summary>
    public Task LastRelayCheck { get; private set; } = Task.CompletedTask;

    /// <summary>The indicator shows only for a project that uses a relay.</summary>
    public bool ShowRelay => Relay is { Configured: true };

    public bool RelayConnected => Relay?.State == "connected";

    public bool RelayWarning => Relay?.State == "offline";

    public bool RelayProblem => ShowRelay && !RelayConnected && !RelayWarning;

    public string RelayText => Relay?.State switch
    {
        "connected" => "Relay connected",
        "unreachable" => "Relay unreachable",
        "rejected" => "Relay refuses this machine",
        "no_secret" => "Relay secret missing",
        "offline" => "Relay offline mode",
        _ => "",
    };

    public string RelayTip => Relay is { Configured: true } r
        ? $"Version numbers for this project come from the relay at {r.Url}.\n{r.Message}".TrimEnd()
        : "";

    /// <summary>Ask the sidecar whether the project's relay answers. A failure only hides the indicator.</summary>
    public async Task RefreshRelayAsync()
    {
        if (!IsProjectOpen)
            return;
        try
        {
            Relay = await _api.RelayStatusAsync();
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Relay = null; // an older sidecar without relay.status, or no sidecar right now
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
