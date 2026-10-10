using System.Collections.ObjectModel;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Tik.Hub.Rpc;

namespace Tik.Hub.ViewModels;

/// <summary>
/// One key in the metadata editor. An inherited key shows the value from above, greyed, with
/// where it comes from; Override makes it this record's own value; Reset drops that again so
/// the record inherits (TM4's override check box).
/// </summary>
public sealed partial class MetadataRowViewModel : ObservableObject
{
    public MetadataRowViewModel(string key, string type, bool defined, string inheritedText, string? inheritedFrom,
        bool overridden, string text, bool isNew = false)
    {
        Key = key;
        Type = type;
        Defined = defined;
        InheritedText = inheritedText;
        InheritedFrom = inheritedFrom;
        OriginalOverridden = overridden && !isNew;
        OriginalText = overridden ? text : inheritedText;
        IsNew = isNew;
        _isOverridden = overridden;
        _text = overridden ? text : inheritedText;
    }

    public string Key { get; }

    /// <summary>TM4's type (integer, float, vector2Int, combo, string...); shown as a hint.</summary>
    public string Type { get; }

    /// <summary>A key TM4 (or the project's definitions) knows; others are custom keys.</summary>
    public bool Defined { get; }

    /// <summary>What the record gets without its own value ("" when nothing above sets the key).</summary>
    public string InheritedText { get; }

    /// <summary>The label of the record the inherited value comes from, or null.</summary>
    public string? InheritedFrom { get; }

    public bool HasInherited => InheritedFrom is not null;

    /// <summary>A key added in this dialog (not in the project yet).</summary>
    public bool IsNew { get; private set; }

    public bool OriginalOverridden { get; private set; }

    public string OriginalText { get; private set; }

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsInherited))]
    [NotifyPropertyChangedFor(nameof(Origin))]
    [NotifyPropertyChangedFor(nameof(State))]
    [NotifyPropertyChangedFor(nameof(HasState))]
    [NotifyPropertyChangedFor(nameof(CanOverride))]
    [NotifyPropertyChangedFor(nameof(CanReset))]
    [NotifyPropertyChangedFor(nameof(ResetText))]
    private bool _isOverridden;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(State))]
    [NotifyPropertyChangedFor(nameof(HasState))]
    private string _text;

    /// <summary>The value shown greyed: it comes from a record above.</summary>
    public bool IsInherited => !IsOverridden;

    public bool CanOverride => !IsOverridden;

    public bool CanReset => IsOverridden;

    /// <summary>Reset when there is a value above to go back to; else the key is removed here.</summary>
    public string ResetText => IsNew ? "Remove" : HasInherited ? "Reset" : "Remove";

    public string TypeHint => Type switch
    {
        "vector2Int" or "vector2Float" => "e.g. 1920x1080",
        "integer" => "whole number",
        "float" => "number",
        "boolean" => "true or false",
        "combo" => "choice",
        "string" => "text",
        _ => Type,
    };

    /// <summary>Where the value comes from, in words.</summary>
    public string Origin => IsOverridden
        ? HasInherited ? $"Set here; overrides {Show(InheritedText)} from {InheritedFrom}" : "Set here"
        : HasInherited ? $"Inherited from {InheritedFrom}" : "Not set; removed when saved";

    private static string Show(string text) => text.Length == 0 ? "“”" : text;

    public bool IsChanged => IsNew
        ? IsOverridden
        : IsOverridden != OriginalOverridden || (IsOverridden && Text.Trim() != OriginalText);

    public string State => (IsNew, IsOverridden, OriginalOverridden) switch
    {
        (true, _, _) => "new",
        (false, true, false) => "will override",
        (false, false, true) => HasInherited ? "will reset" : "will be removed",
        (false, true, true) when Text.Trim() != OriginalText => "changed",
        _ => "",
    };

    public bool HasState => State.Length > 0;

    [RelayCommand]
    private void Override()
    {
        if (IsOverridden)
            return;
        IsOverridden = true; // start from the inherited value, as TM4's override box does
    }

    /// <summary>The engine now holds this row's state (after a write).</summary>
    internal void Applied(bool overridden, string text)
    {
        IsNew = false;
        OriginalOverridden = overridden;
        OriginalText = text;
        OnPropertyChanged(nameof(State));
        OnPropertyChanged(nameof(HasState));
        OnPropertyChanged(nameof(ResetText));
    }
}

/// <summary>
/// The metadata of one project, subproject or task: every key it sees, inherited ones greyed
/// with their source, its own ones editable; keys can be overridden, reset to the inherited
/// value, and added (TM4's defined keys from chips, or any custom key). Used by the Edit
/// Metadata dialog and inside Edit Subproject.
/// </summary>
public sealed partial class MetadataEditorViewModel : ObservableObject
{
    private readonly IHubApi _api;
    private List<MetadataDefinition> _definitions = [];

    public MetadataEditorViewModel(IHubApi api, string recordId, string label, string kind)
    {
        _api = api;
        RecordId = recordId;
        Label = label;
        Kind = kind;
        Rows.CollectionChanged += (_, _) => Refresh();
    }

    public string RecordId { get; }

    public string Label { get; }

    public string Kind { get; }

    public ObservableCollection<MetadataRowViewModel> Rows { get; } = [];

    /// <summary>Defined keys not in the list yet, one click each (TM4's "new" metadata).</summary>
    public ObservableCollection<string> Presets { get; } = [];

    public bool HasPresets => Presets.Count > 0;

    public bool HasRows => Rows.Count > 0;

    public string Explanation => Kind == "project"
        ? "Values set on the project are inherited by every subproject and task, until one sets its own."
        : $"Greyed values come from above. Override one to give this {Kind} its own value; Reset goes back to the inherited one.";

    [ObservableProperty]
    private string _newKey = "";

    [ObservableProperty]
    private string _newValue = "";

    [ObservableProperty]
    private bool _isLoaded;

    /// <summary>Set when a check or the engine refuses something (the dialog shows it).</summary>
    [ObservableProperty]
    private string _error = "";

    public Task Loading { get; private set; } = Task.CompletedTask;

    public Task LoadAsync() => Loading = LoadCoreAsync();

    private async Task LoadCoreAsync()
    {
        var resolved = await _api.MetadataAsync(RecordId);
        _definitions = resolved.Definitions;
        Rows.Clear();
        foreach (var item in resolved.Items)
        {
            var overridden = item.Overridden && resolved.OwnerId == RecordId;
            Rows.Add(new MetadataRowViewModel(
                item.Key, item.Type, item.Defined,
                overridden ? item.InheritedText : item.Text,
                overridden ? item.InheritedFrom?.Label : item.Source.Label,
                overridden, item.Text));
        }
        IsLoaded = true;
        Refresh();
    }

    private void Refresh()
    {
        Presets.Clear();
        foreach (var d in _definitions.Where(d => !Rows.Any(r => r.Key == d.Key)))
            Presets.Add(d.Key);
        OnPropertyChanged(nameof(HasPresets));
        OnPropertyChanged(nameof(HasRows));
    }

    public bool HasChanges => Rows.Any(r => r.IsChanged);

    [RelayCommand]
    private void AddKey(string? key)
    {
        var fromChip = key is not null;
        key = (key ?? NewKey).Trim();
        if (key.Length == 0)
        {
            Error = "Type a key, e.g. fps or look.";
            return;
        }
        if (key.Any(char.IsControl))
        {
            Error = "A metadata key cannot contain control characters.";
            return;
        }
        var existing = Rows.FirstOrDefault(r => r.Key == key);
        if (existing is not null)
        {
            existing.IsOverridden = true;
            if (!fromChip && NewValue.Trim().Length > 0)
                existing.Text = NewValue.Trim();
        }
        else
        {
            var definition = _definitions.FirstOrDefault(d => d.Key == key);
            var text = !fromChip && NewValue.Trim().Length > 0 ? NewValue.Trim() : definition?.DefaultText ?? "";
            Rows.Add(new MetadataRowViewModel(key, definition?.Type ?? "custom", definition is not null, "", null,
                overridden: true, text, isNew: true));
        }
        Error = "";
        if (!fromChip)
        {
            NewKey = "";
            NewValue = "";
        }
    }

    [RelayCommand]
    private void Reset(MetadataRowViewModel? row)
    {
        if (row is null)
            return;
        if (row.IsNew)
        {
            Rows.Remove(row);
            return;
        }
        row.IsOverridden = false;
        row.Text = row.InheritedText;
    }

    /// <summary>Null when every own value can be sent; else a sentence.</summary>
    public string? Validate()
    {
        foreach (var row in Rows.Where(r => r.IsOverridden && r.IsChanged))
        {
            if (row.Text.Trim().Length == 0 && row.Type is not ("string" or "custom"))
                return $"Type a value for {row.Key}, or Reset it.";
        }
        return null;
    }

    /// <summary>Write what changed, one annotation per key. Each row is marked applied at once,
    /// so a retry after a refusal never repeats a write.</summary>
    public async Task<List<string>> ApplyAsync()
    {
        var done = new List<string>();
        foreach (var row in Rows.Where(r => r.IsChanged).ToList())
        {
            if (row.IsOverridden)
            {
                var text = row.Text.Trim();
                await _api.SetMetadataAsync(RecordId, row.Key, text); // the engine's refusal names the key
                row.Applied(true, text);
                done.Add($"{row.Key} = {text}");
            }
            else
            {
                await _api.UnsetMetadataAsync(RecordId, row.Key);
                row.Applied(false, row.InheritedText);
                done.Add(row.HasInherited ? $"{row.Key} reset to {row.InheritedText}" : $"{row.Key} removed");
            }
        }
        foreach (var row in Rows.Where(r => !r.IsOverridden && !r.HasInherited).ToList())
            Rows.Remove(row);
        return done;
    }
}

/// <summary>Edit Metadata on a project, subproject or task (TM4's metadata in its edit dialogs).</summary>
public sealed partial class MetadataDialogViewModel : DialogViewModel
{
    public MetadataDialogViewModel(IHubApi api, string recordId, string label, string kind, string where) : base(api)
    {
        Editor = new MetadataEditorViewModel(api, recordId, label, kind);
        Editor.PropertyChanged += (_, e) =>
        {
            if (e.PropertyName == nameof(MetadataEditorViewModel.Error))
                Error = Editor.Error;
        };
        Where = where;
        SelectId = kind == "project" ? null : recordId;
        Loading = LoadAsync();
    }

    public MetadataEditorViewModel Editor { get; }

    public string Where { get; }

    public override string Title => Editor.Kind == "project" ? "Project Metadata" : $"Edit Metadata: {Editor.Label}";

    public override string SubmitText => "Save";

    /// <summary>The first load, so tests (and the host) can await it.</summary>
    public Task Loading { get; }

    private async Task LoadAsync()
    {
        try
        {
            await Editor.LoadAsync();
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Error = MainWindowViewModel.Friendly(ex);
        }
    }

    protected override string? Validate() => Editor.IsLoaded ? Editor.Validate() : "Still loading the metadata…";

    protected override async Task ApplyAsync()
    {
        var done = await Editor.ApplyAsync();
        Done = done.Count == 0 ? "Nothing changed" : $"Metadata of {Editor.Label}: {string.Join(", ", done)}";
    }
}

/// <summary>One line of the metadata summary beside the tree (what the selection sees).</summary>
public sealed record MetadataSummaryRow(string Key, string Text, string Origin, bool IsOverridden)
{
    public bool IsInherited => !IsOverridden;
}
