using System.Collections.ObjectModel;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Tik.Hub.Rpc;
using Tik.Hub.Services;

namespace Tik.Hub.ViewModels;

/// <summary>
/// TM4's New Work from File (<c>create_work_from_path</c>): pick a file and a name; the DCC
/// comes from the extension (or is chosen); the engine copies the file in as v001 of the
/// work <c>&lt;task&gt;_&lt;category&gt;_&lt;name&gt;</c> in TM4's layout. A live work of that name
/// and DCC gets the file as its next work version instead.
/// </summary>
public sealed partial class WorkFromFileDialogViewModel : DialogViewModel
{
    /// <summary>The DCCs offered as chips; any other word is accepted too.</summary>
    public static readonly IReadOnlyList<string> KnownDccs = ["maya", "houdini", "nuke", "blender", Standalone];

    public const string Standalone = "standalone";

    private readonly string _categoryId;
    private readonly string _taskName;
    private readonly string _categoryName;
    private readonly IReadOnlyCollection<WorkViewModel> _works;
    private bool _dccChosen;

    /// <param name="taskName">The task's record name (the work's folder name starts with it).</param>
    /// <param name="categoryName">The category's record name.</param>
    /// <param name="works">The category's works (deleted ones too: they still own their folders).</param>
    public WorkFromFileDialogViewModel(IHubApi api, string categoryId, string taskName, string categoryName, string where,
        IReadOnlyCollection<WorkViewModel> works, string? filePath = null) : base(api)
    {
        _categoryId = categoryId;
        _taskName = taskName;
        _categoryName = categoryName;
        _works = works;
        Where = where;
        if (!string.IsNullOrEmpty(filePath))
            FilePath = filePath;
    }

    public override string Title => "New Work from File";

    public override string SubmitText => ExistingWork is null ? "Create" : "Add version";

    public string Where { get; }

    public IReadOnlyList<string> Dccs => KnownDccs;

    /// <summary>Set by the host: shows a file picker, returns the chosen path or null.</summary>
    public Func<Task<string?>>? PickFile { get; set; }

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(Outcome))]
    [NotifyPropertyChangedFor(nameof(SubmitText))]
    private string _filePath = "";

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(WorkName))]
    [NotifyPropertyChangedFor(nameof(Outcome))]
    [NotifyPropertyChangedFor(nameof(SubmitText))]
    private string _name = "";

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(Outcome))]
    [NotifyPropertyChangedFor(nameof(SubmitText))]
    private string _dcc = "";

    [ObservableProperty]
    private string _notes = "";

    /// <summary>The DCC a file's extension names; <c>standalone</c> for anything else.</summary>
    public static string DccFor(string path) => DccResolver.DccForFile(path) ?? Standalone;

    partial void OnFilePathChanged(string value)
    {
        Error = "";
        var path = value.Trim().Trim('"');
        if (!_dccChosen && path.Length > 0)
            Dcc = DccFor(path);
        OnPropertyChanged(nameof(SuggestedName));
        OnPropertyChanged(nameof(HasSuggestedName));
    }

    /// <summary>The file's name without its extension, offered as the work name (one click).</summary>
    public string SuggestedName
    {
        get
        {
            var stem = Path.GetFileNameWithoutExtension(FilePath.Trim().Trim('"'));
            return stem.Length > 0 && !NameRules.Same(stem, Name.Trim()) && NameRules.Check(stem, "work") is null ? stem : "";
        }
    }

    public bool HasSuggestedName => SuggestedName.Length > 0;

    partial void OnNameChanged(string value)
    {
        Error = "";
        OnPropertyChanged(nameof(SuggestedName));
        OnPropertyChanged(nameof(HasSuggestedName));
    }

    partial void OnDccChanged(string value) => Error = "";

    [RelayCommand]
    private void PickDcc(string? dcc)
    {
        if (string.IsNullOrEmpty(dcc))
            return;
        _dccChosen = true;
        Dcc = dcc;
    }

    [RelayCommand]
    private async Task Browse()
    {
        if (PickFile is null)
            return;
        var chosen = await PickFile();
        if (!string.IsNullOrEmpty(chosen))
            FilePath = chosen;
    }

    [RelayCommand]
    private void UseSuggestedName()
    {
        if (SuggestedName.Length > 0)
            Name = SuggestedName;
    }

    /// <summary>TM4's constructed name: <c>&lt;task&gt;_&lt;category&gt;_&lt;name&gt;</c>.</summary>
    public string WorkName => Name.Trim().Length == 0 ? $"{_taskName}_{_categoryName}" : $"{_taskName}_{_categoryName}_{Name.Trim()}";

    /// <summary>The live work that would get the file as its next work version, if any.</summary>
    public WorkViewModel? ExistingWork => _works.FirstOrDefault(w => !w.IsDeleted && NameRules.Same(w.Node.Name, WorkName)
        && NameRules.Same(w.Dcc, Dcc.Trim()));

    public string Outcome
    {
        get
        {
            var file = Path.GetFileName(FilePath.Trim().Trim('"'));
            var dcc = Display.DccName(Dcc.Trim());
            if (file.Length == 0)
                return $"The file is copied in as v001 of {WorkName}; the original stays where it is.";
            return ExistingWork is { } existing
                ? $"{file} becomes the next work version of {existing.Label} ({dcc}), as TM4 does for an existing work."
                : $"Creates the {dcc} work {WorkName} with {file} copied in as v001. The original stays where it is.";
        }
    }

    protected override string? Validate()
    {
        var path = FilePath.Trim().Trim('"');
        if (path.Length == 0)
            return "Choose a file.";
        if (Directory.Exists(path))
            return "That is a folder. Pick one file.";
        if (!File.Exists(path))
            return $"There is no file at {path}.";
        if (Path.GetExtension(path).Length <= 1)
            return $"{Path.GetFileName(path)} has no extension, so no application can open it.";
        var name = Name.Trim();
        if (name.Length > 0 && NameRules.Check(name, "work") is { } bad)
            return bad;
        if (Dcc.Trim().Length == 0)
            return "Pick a DCC, or standalone for a plain file.";
        var deleted = _works.FirstOrDefault(w => w.IsDeleted && NameRules.Same(w.Node.Name, WorkName) && NameRules.Same(w.Dcc, Dcc.Trim()));
        if (ExistingWork is null && deleted is not null)
            return $"The deleted work “{deleted.Label}” still owns that folder. Restore it (Show deleted), or pick another name.";
        return null;
    }

    protected override async Task ApplyAsync()
    {
        var path = FilePath.Trim().Trim('"');
        var result = await Api.CreateWorkFromFileAsync(_categoryId, Name.Trim(), path, Dcc.Trim(), Notes.Trim());
        SelectWorkId = result.Work.Id;
        SelectVersionId = result.WorkVersion.Id;
        var number = Display.Number(result.WorkVersion.BodyInt("number"));
        Done = result.Created
            ? $"Created {result.Work.BodyString("name")} ({Display.DccName(result.Work.BodyString("dcc"))}) with {number} from {Path.GetFileName(path)}"
            : $"Added {number} to {result.Work.BodyString("name")} from {Path.GetFileName(path)}";
    }
}

/// <summary>Rename a work: the label only; its folder and files keep their names.</summary>
public sealed partial class RenameWorkDialogViewModel : DialogViewModel
{
    private readonly IReadOnlyCollection<string> _siblings;

    /// <param name="siblings">Labels of the other live works of the same DCC in the category.</param>
    public RenameWorkDialogViewModel(IHubApi api, WorkViewModel work, string where, IReadOnlyCollection<string> siblings) : base(api)
    {
        Work = work;
        Where = where;
        _siblings = siblings;
        _name = work.Label;
        SelectWorkId = work.Id;
    }

    public WorkViewModel Work { get; }

    public string Where { get; }

    public override string Title => "Rename Work";

    public override string SubmitText => "Rename";

    [ObservableProperty]
    private string _name;

    partial void OnNameChanged(string value) => Error = "";

    protected override string? Validate()
    {
        var name = Name.Trim();
        if (NameRules.Check(name, "work") is { } bad)
            return bad;
        if (name == Work.Label)
            return null;
        return _siblings.FirstOrDefault(s => NameRules.Same(s, name)) is { } hit
            ? $"There is already a {Work.DccName} work named “{hit}” here."
            : null;
    }

    protected override async Task ApplyAsync()
    {
        var name = Name.Trim();
        if (name != Work.Label)
            await Api.RenameWorkAsync(Work.Id, name);
        Done = name == Work.Label ? "Nothing changed" : $"Renamed work {Work.Label} to {name}";
    }
}

/// <summary>One line of a version's notes log.</summary>
public sealed class NoteEntryViewModel(NoteEntry entry)
{
    public NoteEntry Entry { get; } = entry;
    public string Text => Entry.Text.Length > 0 ? Entry.Text : "(empty)";
    public string Meta => $"{(Entry.Original ? "saved with it" : "edited")} by {Entry.Author}{(Display.When(Entry.At) is { Length: > 0 } at ? $" · {at}" : "")}{(Entry.Current ? " · shown" : "")}";
    public bool IsCurrent => Entry.Current;
}

/// <summary>
/// Edit a work version's or publish version's notes, as TM4 does. Each save is a note
/// annotation: the record keeps the notes it was saved with and the earlier text stays in
/// the log shown here.
/// </summary>
public sealed partial class NotesDialogViewModel : DialogViewModel
{
    private string _original;

    public NotesDialogViewModel(IHubApi api, string recordId, string what, string notes) : base(api)
    {
        RecordId = recordId;
        What = what;
        _original = notes;
        _notes = notes;
    }

    public string RecordId { get; }

    /// <summary>"anim_Animation_main v003".</summary>
    public string What { get; }

    public override string Title => "Edit Notes";

    public override string SubmitText => "Save";

    [ObservableProperty]
    private string _notes;

    partial void OnNotesChanged(string value) => Error = "";

    public ObservableCollection<NoteEntryViewModel> Log { get; } = [];

    public bool HasHistory => Log.Count > 1;

    /// <summary>Fill the log (the notes it was saved with, then every edit).</summary>
    public async Task LoadAsync()
    {
        try
        {
            var entries = await Api.NotesAsync(RecordId);
            Log.Clear();
            foreach (var e in entries)
                Log.Add(new NoteEntryViewModel(e));
            OnPropertyChanged(nameof(HasHistory));
        }
        catch (SidecarException ex)
        {
            Error = MainWindowViewModel.Friendly(ex);
        }
    }

    protected override string? Validate() => null;

    protected override async Task ApplyAsync()
    {
        var text = Notes.TrimEnd();
        if (text == _original.TrimEnd())
        {
            Done = "Nothing changed";
            return;
        }
        await Api.AddNoteAsync(RecordId, text);
        _original = text;
        Done = $"Notes of {What} saved";
    }
}

/// <summary>A yes/no question before something is deleted (or another action that needs a confirm).</summary>
public sealed partial class ConfirmDialogViewModel : DialogViewModel
{
    private readonly Func<IHubApi, Task> _apply;
    private readonly string _title;
    private readonly string _submit;
    private readonly bool _danger;

    public ConfirmDialogViewModel(IHubApi api, string title, string question, string consequence, string reassurance,
        string submit, bool danger, Func<IHubApi, Task> apply, string done) : base(api)
    {
        _title = title;
        _submit = submit;
        _danger = danger;
        _apply = apply;
        Question = question;
        Consequence = consequence;
        Reassurance = reassurance;
        Done = done;
    }

    public override string Title => _title;

    public override string SubmitText => _submit;

    public override bool IsDanger => _danger;

    public string Question { get; }

    public string Consequence { get; }

    public string Reassurance { get; }

    protected override string? Validate() => null;

    protected override Task ApplyAsync() => _apply(Api);
}
