using System.Collections.ObjectModel;
using System.Globalization;
using System.Text;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Tik.Hub.Rpc;

namespace Tik.Hub.ViewModels;

/// <summary>
/// The name rules the engine enforces (docs/schema.md, "Editing the structure"), checked
/// here first so the dialog can say what is wrong before a round trip. The engine checks
/// again; its refusal is shown the same way.
/// </summary>
public static class NameRules
{
    public const string IllegalChars = "<>:\"/\\|?*";

    /// <summary>Null when <paramref name="name"/> (already trimmed) is usable; else a sentence.</summary>
    public static string? Check(string name, string what)
    {
        if (name.Length == 0)
            return $"Enter a {what} name.";
        if (name.IndexOfAny(IllegalChars.ToCharArray()) >= 0)
            return $"A {what} name cannot contain < > : \" / \\ | ? *";
        if (name.Any(char.IsControl))
            return $"A {what} name cannot contain control characters.";
        if (name.EndsWith('.'))
            return $"A {what} name cannot end with a dot.";
        return null;
    }

    /// <summary>Case-insensitive, Unicode-normalized comparison (the engine's collision key).</summary>
    public static bool Same(string a, string b) =>
        string.Equals(a.Normalize(NormalizationForm.FormC), b.Normalize(NormalizationForm.FormC), StringComparison.OrdinalIgnoreCase);

    public static string? Taken(string name, IEnumerable<string> siblings, string what) =>
        siblings.FirstOrDefault(s => Same(s, name)) is { } hit ? $"There is already a {what} named “{hit}” here." : null;
}

/// <summary>
/// A modal dialog drawn over the hub window. <see cref="SubmitCommand"/> validates, applies
/// through the engine and closes; an engine refusal stays in the dialog as <see cref="Error"/>.
/// </summary>
public abstract partial class DialogViewModel : ObservableObject
{
    protected DialogViewModel(IHubApi api) => Api = api;

    protected IHubApi Api { get; }

    public abstract string Title { get; }

    public virtual string SubmitText => "OK";

    /// <summary>How wide the dialog card is drawn.</summary>
    public virtual double DialogWidth => 560;

    /// <summary>The submit button is drawn as a destructive action.</summary>
    public virtual bool IsDanger => false;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasError))]
    private string _error = "";

    public bool HasError => Error.Length > 0;

    [ObservableProperty]
    private bool _isBusy;

    /// <summary>What the tree selects once the dialog is done.</summary>
    public string? SelectId { get; protected set; }

    /// <summary>The work the works list selects once the dialog is done (work dialogs).</summary>
    public string? SelectWorkId { get; protected set; }

    /// <summary>The work version or publish version selected once the dialog is done.</summary>
    public string? SelectVersionId { get; protected set; }

    /// <summary>
    /// Set by the host for dialogs about works and versions: reloads the category's lists
    /// instead of the tree once applied.
    /// </summary>
    public Func<DialogViewModel, Task>? AfterApplied { get; set; }

    /// <summary>The status line once applied.</summary>
    public string Done { get; protected set; } = "";

    /// <summary>Set by the host: called with true after a successful submit, false on cancel.</summary>
    public Func<DialogViewModel, bool, Task>? Closed { get; set; }

    /// <summary>The last submit, so tests (and the host) can await it.</summary>
    public Task LastSubmit { get; private set; } = Task.CompletedTask;

    protected abstract string? Validate();

    protected abstract Task ApplyAsync();

    [RelayCommand]
    private Task Submit() => LastSubmit = SubmitAsync();

    private async Task SubmitAsync()
    {
        if (IsBusy)
            return;
        Error = Validate() ?? "";
        if (HasError)
            return;
        IsBusy = true;
        try
        {
            await ApplyAsync();
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Error = MainWindowViewModel.Friendly(ex);
            return;
        }
        finally
        {
            IsBusy = false;
        }
        if (Closed is not null)
            await Closed(this, true);
    }

    [RelayCommand]
    private Task Cancel() => Closed is null ? Task.CompletedTask : Closed(this, false);
}

/// <summary>New Subproject and Edit Subproject: a name and a type (TM4's subproject dialog).</summary>
public sealed partial class SubprojectDialogViewModel : DialogViewModel
{
    /// <summary>TM4's subproject types; any other word is a studio type.</summary>
    public static readonly IReadOnlyList<string> KnownTypes = ["asset", "character", "sequence", "shot", "episode", "global"];

    private readonly string _parentId;
    private readonly IReadOnlyCollection<string> _siblings;
    private string _originalName;
    private string _originalType;

    /// <summary>A new subproject under <paramref name="parentId"/>.</summary>
    public SubprojectDialogViewModel(IHubApi api, string parentId, string where, IReadOnlyCollection<string> siblings, string type = "asset")
        : base(api)
    {
        _parentId = parentId;
        _siblings = siblings;
        Where = where;
        _originalName = "";
        _originalType = "";
        _type = type;
    }

    /// <summary>Edit an existing subproject.</summary>
    public SubprojectDialogViewModel(IHubApi api, TreeItemViewModel item, string where, IReadOnlyCollection<string> siblings)
        : base(api)
    {
        Item = item;
        _parentId = item.Node.ParentId ?? "";
        _siblings = siblings;
        Where = where;
        _originalName = item.Label;
        _originalType = item.Type;
        _name = item.Label;
        _type = item.Type;
        SelectId = item.Id;
        // TM4's Edit Subproject also edits the subproject's metadata (fps, frame range...).
        Metadata = new MetadataEditorViewModel(api, item.Id, item.Label, "subproject");
        Metadata.PropertyChanged += (_, e) =>
        {
            if (e.PropertyName == nameof(MetadataEditorViewModel.Error))
                Error = Metadata.Error;
        };
        MetadataLoading = LoadMetadataAsync();
    }

    public TreeItemViewModel? Item { get; }

    public bool IsEdit => Item is not null;

    /// <summary>The subproject's metadata (edit only); null for a new subproject.</summary>
    public MetadataEditorViewModel? Metadata { get; }

    public bool HasMetadata => Metadata is not null;

    public Task MetadataLoading { get; } = Task.CompletedTask;

    private async Task LoadMetadataAsync()
    {
        try
        {
            await Metadata!.LoadAsync();
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Error = MainWindowViewModel.Friendly(ex);
        }
    }

    public override string Title => IsEdit ? "Edit Subproject" : "New Subproject";

    public override string SubmitText => IsEdit ? "Save" : "Create";

    /// <summary>Where the subproject lives (the parent's breadcrumb).</summary>
    public string Where { get; }

    public IReadOnlyList<string> Types => KnownTypes;

    [ObservableProperty]
    private string _name = "";

    [ObservableProperty]
    private string _type;

    partial void OnNameChanged(string value) => Error = "";

    partial void OnTypeChanged(string value) => Error = "";

    [RelayCommand]
    private void PickType(string? type)
    {
        if (!string.IsNullOrEmpty(type))
            Type = type;
    }

    protected override string? Validate()
    {
        var name = Name.Trim();
        if (NameRules.Check(name, "subproject") is { } bad)
            return bad;
        if (Type.Trim().Length == 0)
            return "Pick a type, or type one (asset, shot, ...).";
        if ((!IsEdit || name != _originalName) && NameRules.Taken(name, _siblings, "subproject") is { } taken)
            return taken;
        return Metadata is { IsLoaded: true } ? Metadata.Validate() : null;
    }

    protected override async Task ApplyAsync()
    {
        var name = Name.Trim();
        var type = Type.Trim();
        if (Item is null)
        {
            var created = await Api.CreateSubprojectAsync(_parentId, name, type);
            SelectId = created.Id;
            Done = $"Created subproject {name} ({type})";
            return;
        }
        var changes = new List<string>();
        if (name != _originalName)
        {
            await Api.RenameAsync(Item.Id, name);
            changes.Add($"renamed {_originalName} to {name}");
            _originalName = name; // applied: a retry after a later failure does not repeat it
        }
        if (type != _originalType)
        {
            await Api.SetSubprojectTypeAsync(Item.Id, type);
            changes.Add($"type {type}");
            _originalType = type;
        }
        if (Metadata is { IsLoaded: true })
            changes.AddRange(await Metadata.ApplyAsync());
        Done = changes.Count == 0 ? "Nothing changed" : $"Subproject {name}: {string.Join(", ", changes)}";
    }
}

/// <summary>One category row of the task dialog.</summary>
public sealed partial class CategoryRowViewModel : ObservableObject
{
    public CategoryRowViewModel(string name, string? id = null, bool deleted = false)
    {
        Id = id;
        OriginalName = name;
        _name = name;
        WasDeleted = deleted;
        _isDeleted = deleted;
    }

    /// <summary>The category record, or null for one this dialog will create.</summary>
    public string? Id { get; private set; }

    public bool IsNew => Id is null;

    /// <summary>The label when the dialog opened (or when last applied).</summary>
    public string OriginalName { get; private set; }

    /// <summary>Deleted in the project when the dialog opened (or when last applied).</summary>
    public bool WasDeleted { get; private set; }

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(State))]
    [NotifyPropertyChangedFor(nameof(HasState))]
    private string _name;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(State))]
    [NotifyPropertyChangedFor(nameof(HasState))]
    [NotifyPropertyChangedFor(nameof(IsLive))]
    private bool _isDeleted;

    public bool IsLive => !IsDeleted;

    /// <summary>Say "new" beside a row made in this dialog (only useful when editing a task).</summary>
    public bool MarkNew { get; init; } = true;

    /// <summary>A row made in this dialog is removed; an existing category is deleted.</summary>
    public string RemoveText => IsNew ? "Remove" : "Delete";

    public bool IsRenamed => !IsNew && Name.Trim() != OriginalName;

    public string State => (IsNew, IsDeleted, WasDeleted) switch
    {
        (true, _, _) => MarkNew ? "new" : "",
        (false, true, true) => "deleted",
        (false, true, false) => "will be deleted",
        (false, false, true) => "will be restored",
        _ => IsRenamed ? "renamed" : "",
    };

    public bool HasState => State.Length > 0;

    /// <summary>Record that the engine now holds this row's state (after a write).</summary>
    internal void Applied(string? id = null, string? name = null, bool? deleted = null)
    {
        Id = id ?? Id;
        OriginalName = name ?? OriginalName;
        WasDeleted = deleted ?? WasDeleted;
        OnPropertyChanged(nameof(State));
        OnPropertyChanged(nameof(HasState));
        OnPropertyChanged(nameof(IsNew));
        OnPropertyChanged(nameof(RemoveText));
    }
}

/// <summary>
/// New Task and Edit Task: the task name and its categories, as TM4 picks categories when it
/// makes a task. Editing adds, renames, deletes and restores categories.
/// </summary>
public sealed partial class TaskDialogViewModel : DialogViewModel
{
    /// <summary>TM4's default category definitions, asset ones first, then shot ones.</summary>
    public static readonly IReadOnlyList<string> AssetCategories = ["Model", "Assembly", "LookDev", "Rig"];

    public static readonly IReadOnlyList<string> ShotCategories = ["Layout", "Animation", "Lighting", "Fx", "Comp"];

    private readonly string _parentId;
    private readonly IReadOnlyCollection<string> _siblings;
    private readonly IReadOnlyList<string> _presets;
    private string _originalName;

    /// <summary>A new task under <paramref name="parentId"/> (a project or subproject).</summary>
    public TaskDialogViewModel(IHubApi api, string parentId, string parentType, string where, IReadOnlyCollection<string> siblings)
        : base(api)
    {
        _parentId = parentId;
        _siblings = siblings;
        _originalName = "";
        Where = where;
        _presets = PresetsFor(parentType);
        Categories.CollectionChanged += (_, _) => RefreshPresets();
        RefreshPresets();
    }

    /// <summary>Edit a task: <paramref name="categories"/> are its category nodes, deleted ones included.</summary>
    public TaskDialogViewModel(IHubApi api, TreeItemViewModel task, string parentType, string where,
        IReadOnlyCollection<string> siblings, IEnumerable<TreeNode> categories)
        : this(api, task.Node.ParentId ?? "", parentType, where, siblings)
    {
        Item = task;
        _originalName = task.Label;
        _name = task.Label;
        SelectId = task.Id;
        foreach (var c in categories)
            Categories.Add(new CategoryRowViewModel(c.Label, c.Id, c.Deleted));
    }

    public TreeItemViewModel? Item { get; }

    public bool IsEdit => Item is not null;

    public override string Title => IsEdit ? "Edit Task" : "New Task";

    public override string SubmitText => IsEdit ? "Save" : "Create";

    public string Where { get; }

    [ObservableProperty]
    private string _name = "";

    [ObservableProperty]
    private string _newCategoryName = "";

    partial void OnNameChanged(string value) => Error = "";

    partial void OnNewCategoryNameChanged(string value) => Error = "";

    public ObservableCollection<CategoryRowViewModel> Categories { get; } = [];

    /// <summary>Default categories not in the list yet, one click each.</summary>
    public ObservableCollection<string> Presets { get; } = [];

    public bool HasPresets => Presets.Count > 0;

    private static IReadOnlyList<string> PresetsFor(string parentType) => parentType switch
    {
        "asset" or "character" or "prop" or "build" => [.. AssetCategories, .. ShotCategories],
        "shot" or "sequence" or "episode" or "season" => [.. ShotCategories, .. AssetCategories],
        _ => [.. AssetCategories, .. ShotCategories],
    };

    private void RefreshPresets()
    {
        Presets.Clear();
        foreach (var preset in _presets.Where(p => !Categories.Any(c => NameRules.Same(c.Name.Trim(), p))))
            Presets.Add(preset);
        OnPropertyChanged(nameof(HasPresets));
    }

    [RelayCommand]
    private void AddCategory(string? name)
    {
        name = (name ?? NewCategoryName).Trim();
        if (NameRules.Check(name, "category") is { } bad)
        {
            Error = bad;
            return;
        }
        var existing = Categories.FirstOrDefault(c => NameRules.Same(c.Name.Trim(), name));
        if (existing is not null)
        {
            if (existing.IsDeleted)
                existing.IsDeleted = false; // adding a deleted one back restores it
            else
            {
                Error = $"The task already has a category named “{existing.Name.Trim()}”.";
                return;
            }
        }
        else
        {
            Categories.Add(new CategoryRowViewModel(name) { MarkNew = IsEdit });
        }
        Error = "";
        if (name == NewCategoryName.Trim())
            NewCategoryName = "";
        RefreshPresets();
    }

    [RelayCommand]
    private void RemoveCategory(CategoryRowViewModel? row)
    {
        if (row is null)
            return;
        if (row.IsNew)
            Categories.Remove(row);
        else
            row.IsDeleted = true;
        RefreshPresets();
    }

    [RelayCommand]
    private void RestoreCategory(CategoryRowViewModel? row)
    {
        if (row is not null)
            row.IsDeleted = false;
        RefreshPresets();
    }

    protected override string? Validate()
    {
        var name = Name.Trim();
        if (NameRules.Check(name, "task") is { } bad)
            return bad;
        if (!IsEdit || name != _originalName)
        {
            if (NameRules.Taken(name, _siblings, "task") is { } taken)
                return taken;
        }
        var live = Categories.Where(c => c.IsLive).ToList();
        if (live.Count == 0)
            return "Add at least one category (Model, Rig, Animation, ...).";
        for (var i = 0; i < live.Count; i++)
        {
            var category = live[i].Name.Trim();
            if (NameRules.Check(category, "category") is { } badCategory)
                return badCategory;
            if (live.Take(i).FirstOrDefault(c => NameRules.Same(c.Name.Trim(), category)) is { } twice)
                return $"Category “{category}” is listed twice (“{twice.Name.Trim()}”).";
        }
        return null;
    }

    protected override async Task ApplyAsync()
    {
        var name = Name.Trim();
        if (Item is null)
        {
            var names = Categories.Where(c => c.IsLive).Select(c => c.Name.Trim()).ToList();
            var created = await Api.CreateTaskAsync(_parentId, name, names);
            SelectId = created.Id;
            Done = $"Created task {name} with {string.Join(", ", names)}";
            return;
        }
        // Frees labels first (deletes), then brings back, renames and adds. Each step is
        // marked applied at once, so a retry after a refusal never repeats one.
        var done = new List<string>();
        foreach (var row in Categories.Where(c => !c.IsNew && c.IsDeleted && !c.WasDeleted).ToList())
        {
            await Api.DeleteAsync(row.Id!);
            row.Applied(deleted: true);
            done.Add($"deleted {row.OriginalName}");
        }
        foreach (var row in Categories.Where(c => !c.IsNew && !c.IsDeleted && c.WasDeleted).ToList())
        {
            await Api.RestoreAsync(row.Id!);
            row.Applied(deleted: false);
            done.Add($"restored {row.OriginalName}");
        }
        foreach (var row in Categories.Where(c => !c.IsNew && c.IsLive && c.IsRenamed).ToList())
        {
            var before = row.OriginalName;
            await Api.RenameAsync(row.Id!, row.Name.Trim());
            row.Applied(name: row.Name.Trim());
            done.Add($"renamed {before} to {row.OriginalName}");
        }
        foreach (var row in Categories.Where(c => c.IsNew).ToList())
        {
            var created = await Api.CreateCategoryAsync(Item.Id, row.Name.Trim());
            row.Applied(id: created.Id, name: row.Name.Trim());
            done.Add($"added {row.OriginalName}");
        }
        if (name != _originalName)
        {
            await Api.RenameAsync(Item.Id, name);
            done.Add($"renamed to {name}");
            _originalName = name;
        }
        Done = done.Count == 0 ? "Nothing changed" : $"Task {name}: {string.Join(", ", done)}";
    }
}

/// <summary>Rename a category (or any record): the label only.</summary>
public sealed partial class RenameDialogViewModel : DialogViewModel
{
    private readonly IReadOnlyCollection<string> _siblings;

    public RenameDialogViewModel(IHubApi api, TreeItemViewModel item, string where, IReadOnlyCollection<string> siblings) : base(api)
    {
        Item = item;
        Where = where;
        _siblings = siblings;
        _name = item.Label;
        SelectId = item.Id;
    }

    public TreeItemViewModel Item { get; }

    public string Where { get; }

    public override string Title => $"Rename {Capital(Item.Kind)}";

    public override string SubmitText => "Rename";

    [ObservableProperty]
    private string _name;

    partial void OnNameChanged(string value) => Error = "";

    protected override string? Validate()
    {
        var name = Name.Trim();
        if (NameRules.Check(name, Item.Kind) is { } bad)
            return bad;
        return name == Item.Label ? null : NameRules.Taken(name, _siblings, Item.Kind);
    }

    protected override async Task ApplyAsync()
    {
        var name = Name.Trim();
        if (name != Item.Label)
            await Api.RenameAsync(Item.Id, name);
        Done = name == Item.Label ? "Nothing changed" : $"Renamed {Item.Kind} {Item.Label} to {name}";
    }

    internal static string Capital(string word) =>
        word.Length == 0 ? word : char.ToUpper(word[0], CultureInfo.InvariantCulture) + word[1..];
}

/// <summary>"Delete Subproject?" with what else disappears and that no file is removed.</summary>
public sealed partial class DeleteDialogViewModel : DialogViewModel
{
    public DeleteDialogViewModel(IHubApi api, TreeItemViewModel item, string where) : base(api)
    {
        Item = item;
        Where = where;
        SelectId = item.Parent?.Id;
        var below = Descendants(item).GroupBy(i => i.Kind).ToDictionary(g => g.Key, g => g.Count());
        var parts = new List<string>();
        foreach (var kind in new[] { "subproject", "task", "category" })
        {
            if (below.TryGetValue(kind, out var n))
                parts.Add(n == 1 ? $"1 {kind}" : $"{n} {Plural(kind)}");
        }
        Consequence = parts.Count == 0
            ? $"The {item.Kind} disappears from the tree."
            : $"The {item.Kind} and everything under it disappear from the tree: {Join(parts)}.";
    }

    public TreeItemViewModel Item { get; }

    public string Where { get; }

    public override string Title => $"Delete {RenameDialogViewModel.Capital(Item.Kind)}";

    public override string SubmitText => "Delete";

    public override bool IsDanger => true;

    public string Question => $"Delete the {Item.Kind} “{Item.Label}”?";

    public string Consequence { get; }

    public string Reassurance => "No files are deleted from disk. Turn on Show deleted to restore it.";

    private static IEnumerable<TreeItemViewModel> Descendants(TreeItemViewModel item) =>
        item.Children.Where(c => !c.IsDeleted).SelectMany(c => new[] { c }.Concat(Descendants(c)));

    private static string Plural(string kind) => kind switch
    {
        "category" => "categories",
        _ => kind + "s",
    };

    private static string Join(List<string> parts) =>
        parts.Count == 1 ? parts[0] : string.Join(", ", parts.Take(parts.Count - 1)) + " and " + parts[^1];

    protected override string? Validate() => null;

    protected override async Task ApplyAsync()
    {
        await Api.DeleteAsync(Item.Id);
        Done = $"Deleted {Item.Kind} {Item.Label} (no files were removed)";
    }
}

/// <summary>One entry of the tree's right-click menu; "-" is a separator.</summary>
public sealed record TreeMenuEntry(string Header, System.Windows.Input.ICommand? Command = null, object? Parameter = null, bool IsEnabled = true)
{
    public static readonly TreeMenuEntry Separator = new("-");

    public bool IsSeparator => Header == "-";
}
