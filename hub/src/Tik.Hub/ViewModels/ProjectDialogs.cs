using System.Collections.ObjectModel;
using System.Globalization;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Tik.Hub.Rpc;

namespace Tik.Hub.ViewModels;

/// <summary>
/// New Project (TM4's Create New Project): a name, the folder it goes in, the project folder
/// that makes (shown as the user types, with the engine's verdict), and TM4's project
/// settings (fps, resolution, frame range) as project metadata. Once created the host opens it.
/// TM4's structure templates are not part of TM5, so the project starts empty.
/// </summary>
public sealed partial class NewProjectDialogViewModel : DialogViewModel
{
    private CancellationTokenSource? _checkDelay;
    private int _check;

    public NewProjectDialogViewModel(IHubApi api, string parentFolder = "", Func<Task<string?>>? pickFolder = null)
        : base(api)
    {
        PickFolder = pickFolder;
        _parentFolder = parentFolder;
        PropertyChanged += (_, e) =>
        {
            if (e.PropertyName is nameof(Error) or nameof(Problem))
                OnPropertyChanged(nameof(ShowProblem));
        };
        if (parentFolder.Length > 0)
            LastCheck = CheckSoonAsync();
    }

    public override string Title => "New Project";

    public override string SubmitText => "Create Project";

    public override double DialogWidth => 620;

    public Func<Task<string?>>? PickFolder { get; }

    /// <summary>Wait after a keystroke before asking the engine. Zero in tests.</summary>
    public TimeSpan CheckDelay { get; set; } = TimeSpan.FromMilliseconds(200);

    /// <summary>The last check of the name and folder, so tests (and the view) can await it.</summary>
    public Task LastCheck { get; private set; } = Task.CompletedTask;

    [ObservableProperty]
    private string _name = "";

    [ObservableProperty]
    private string _parentFolder;

    // TM4's project settings (its New Project dialog's root properties). Empty: not set.
    [ObservableProperty]
    private string _fps = "";

    [ObservableProperty]
    private string _resolution = "";

    [ObservableProperty]
    private string _startFrame = "";

    [ObservableProperty]
    private string _endFrame = "";

    /// <summary>The project folder the name and parent make, as the engine names it.</summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasFolder))]
    private string _folder = "";

    public bool HasFolder => Folder.Length > 0;

    /// <summary>Why the folder will not do (already a project, not empty...), or "".</summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasProblem))]
    private string _problem = "";

    public bool HasProblem => Problem.Length > 0;

    /// <summary>The problem box shows unless the dialog's error already says the same.</summary>
    public bool ShowProblem => HasProblem && Problem != Error;

    /// <summary>Said when the folder name differs from the typed name.</summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasFolderNote))]
    private string _folderNote = "";

    public bool HasFolderNote => FolderNote.Length > 0;

    /// <summary>The project the engine made (after a successful submit).</summary>
    public CreatedProject? Created { get; private set; }

    partial void OnNameChanged(string value) => LastCheck = CheckSoonAsync();

    partial void OnParentFolderChanged(string value) => LastCheck = CheckSoonAsync();

    private async Task CheckSoonAsync()
    {
        _checkDelay?.Cancel();
        var cts = _checkDelay = new CancellationTokenSource();
        var check = ++_check;
        try
        {
            if (CheckDelay > TimeSpan.Zero)
                await Task.Delay(CheckDelay, cts.Token);
            await CheckAsync(check);
        }
        catch (OperationCanceledException)
        {
        }
    }

    private async Task CheckAsync(int check)
    {
        var name = Name.Trim();
        var parent = ParentFolder.Trim().Trim('"');
        if (name.Length == 0 || parent.Length == 0)
        {
            Folder = "";
            Problem = "";
            FolderNote = "";
            return;
        }
        NewProjectCheck result;
        try
        {
            result = await Api.CheckNewProjectAsync(parent, name);
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            if (check == _check)
                Problem = MainWindowViewModel.Friendly(ex);
            return;
        }
        if (check != _check)
            return; // the user typed on
        Folder = result.ProjectRoot ?? "";
        Problem = result.Problem ?? "";
        FolderNote = result.Renamed && result.FolderName is not null
            ? $"A folder name cannot hold some of those characters, so the folder is “{result.FolderName}”. The project keeps the name “{result.Name}”."
            : "";
    }

    [RelayCommand]
    private async Task Browse()
    {
        if (PickFolder is null)
            return;
        var chosen = await PickFolder();
        if (!string.IsNullOrEmpty(chosen))
            ParentFolder = chosen;
    }

    /// <summary>key → typed text for the settings filled in, in TM4's order.</summary>
    public IReadOnlyDictionary<string, string> MetadataTexts()
    {
        var out_ = new Dictionary<string, string>();
        void Add(string key, string text)
        {
            if (text.Trim().Length > 0)
                out_[key] = text.Trim();
        }
        Add("resolution", Resolution);
        Add("fps", Fps);
        Add("start_frame", StartFrame);
        Add("end_frame", EndFrame);
        return out_;
    }

    /// <summary>The settings in plain words, before a round trip; the engine checks them again.</summary>
    public static string? CheckSettings(string fps, string resolution, string startFrame, string endFrame)
    {
        fps = fps.Trim();
        if (fps.Length > 0 && (!double.TryParse(fps, NumberStyles.Float, CultureInfo.InvariantCulture, out var rate) || rate <= 0))
            return $"Frame rate must be a number above 0, such as 24 or 29.97, not “{fps}”.";
        resolution = resolution.Trim();
        if (resolution.Length > 0)
        {
            var parts = resolution.Split(['x', 'X', '×', ',', ' '], StringSplitOptions.RemoveEmptyEntries);
            if (parts.Length != 2 || !parts.All(p => int.TryParse(p, NumberStyles.None, CultureInfo.InvariantCulture, out var n) && n > 0))
                return $"Resolution must be width x height, such as 1920x1080, not “{resolution}”.";
        }
        int? start = null, end = null;
        if (startFrame.Trim().Length > 0)
        {
            if (!int.TryParse(startFrame.Trim(), NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var s))
                return $"Start frame must be a whole number, such as 1001, not “{startFrame.Trim()}”.";
            start = s;
        }
        if (endFrame.Trim().Length > 0)
        {
            if (!int.TryParse(endFrame.Trim(), NumberStyles.AllowLeadingSign, CultureInfo.InvariantCulture, out var e))
                return $"End frame must be a whole number, such as 1100, not “{endFrame.Trim()}”.";
            end = e;
        }
        if (start is not null && end is not null && end < start)
            return $"The end frame ({end}) comes before the start frame ({start}).";
        return null;
    }

    protected override string? Validate()
    {
        if (Name.Trim().Length == 0)
            return "Enter a project name.";
        if (ParentFolder.Trim().Trim('"').Length == 0)
            return "Choose the folder the project goes in.";
        return CheckSettings(Fps, Resolution, StartFrame, EndFrame);
    }

    protected override async Task ApplyAsync()
    {
        _checkDelay?.Cancel();
        ++_check; // a check still on its way must not overwrite what create says
        Created = await Api.CreateProjectAsync(ParentFolder.Trim().Trim('"'), Name.Trim(), MetadataTexts());
        Folder = Created.ProjectRoot;
        Problem = "";
        SelectId = Created.Project.Id;
        Done = $"Created project {Name.Trim()} in {Created.ProjectRoot}";
    }
}

/// <summary>One line of the import preview: what TM5 makes, and how many.</summary>
public sealed record Tm4CountRow(string Label, int Count, int Found)
{
    public string CountText => Count.ToString(CultureInfo.InvariantCulture);

    public string FoundText => Found == Count ? "" : $"{Found} in TM4";
}

/// <summary>A problem the importer found, as the preview shows it.</summary>
public sealed record Tm4ProblemRow(string Severity, string Message, string Path)
{
    public bool IsError => Severity == "error";

    public string Badge => Severity switch
    {
        "error" => "left out",
        "warning" => "warning",
        _ => "note",
    };

    public bool HasPath => Path.Length > 0;
}

/// <summary>
/// Import TM4 Project: pick a TM4 project folder, see the importer's dry run (what it will make
/// and what it found wrong), then import with progress. TM5 keeps the records in the same
/// folder (<c>.tik</c> beside <c>tikDatabase</c>); TM4's files are never changed. Once done
/// the host opens the project.
/// </summary>
public sealed partial class Tm4ImportDialogViewModel : DialogViewModel
{
    /// <summary>The kinds a person counts, in the order TM4 shows its project, with their names.</summary>
    public static readonly IReadOnlyList<(string Kind, string Label)> Kinds =
    [
        ("subproject", "Subprojects"),
        ("task", "Tasks"),
        ("category", "Categories"),
        ("work", "Works"),
        ("work_version", "Work versions"),
        ("publish", "Publishes"),
        ("publish_version", "Publish versions"),
        ("principal", "People"),
    ];

    private string? _previewedPath;

    public Tm4ImportDialogViewModel(IHubApi api, string tm4Path = "", Func<Task<string?>>? pickFolder = null)
        : base(api)
    {
        PickFolder = pickFolder;
        _tm4Path = tm4Path;
    }

    public override string Title => "Import TM4 Project";

    public override string SubmitText => "Import";

    public override double DialogWidth => 660;

    public Func<Task<string?>>? PickFolder { get; }

    /// <summary>How often a running import is asked for its progress.</summary>
    public TimeSpan PollInterval { get; set; } = TimeSpan.FromMilliseconds(150);

    [ObservableProperty]
    private string _tm4Path;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasPreview))]
    [NotifyPropertyChangedFor(nameof(CanImport))]
    private Tm4Preview? _preview;

    public bool HasPreview => Preview is not null;

    public bool CanImport => Preview is { CanImport: true };

    [ObservableProperty]
    private bool _isPreviewing;

    /// <summary>The last preview, so tests (and the view) can await it.</summary>
    public Task LastPreview { get; private set; } = Task.CompletedTask;

    public ObservableCollection<Tm4CountRow> Counts { get; } = [];

    public ObservableCollection<Tm4ProblemRow> Problems { get; } = [];

    public bool HasProblems => Problems.Count > 0;

    [ObservableProperty]
    private string _summary = "";

    [ObservableProperty]
    private string _problemsTitle = "";

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasBlocked))]
    private string _blocked = "";

    public bool HasBlocked => Blocked.Length > 0;

    [ObservableProperty]
    private string _where = "Pick a TM4 project folder (the one holding tikDatabase), then Preview.";

    // Progress while importing.
    [ObservableProperty]
    private bool _isImporting;

    [ObservableProperty]
    private double _progress;

    [ObservableProperty]
    private string _progressText = "";

    /// <summary>The finished import (after a successful submit).</summary>
    public Tm4ImportStatus? Result { get; private set; }

    partial void OnTm4PathChanged(string value)
    {
        if (Preview is not null && !SamePath(value, _previewedPath))
            ClearPreview();
    }

    private static bool SamePath(string? a, string? b) =>
        string.Equals((a ?? "").Trim().Trim('"'), (b ?? "").Trim().Trim('"'), StringComparison.Ordinal);

    private void ClearPreview()
    {
        Preview = null;
        _previewedPath = null;
        Counts.Clear();
        Problems.Clear();
        Summary = "";
        Blocked = "";
        ProblemsTitle = "";
        OnPropertyChanged(nameof(HasProblems));
    }

    [RelayCommand]
    private async Task Browse()
    {
        if (PickFolder is null)
            return;
        var chosen = await PickFolder();
        if (string.IsNullOrEmpty(chosen))
            return;
        Tm4Path = chosen;
        await (LastPreview = PreviewAsync());
    }

    [RelayCommand]
    private Task RunPreview() => LastPreview = PreviewAsync();

    private async Task PreviewAsync()
    {
        var path = Tm4Path.Trim().Trim('"');
        Error = "";
        if (path.Length == 0)
        {
            Error = "Choose the TM4 project folder.";
            return;
        }
        ClearPreview();
        IsPreviewing = true;
        try
        {
            Show(await Api.PreviewTm4Async(path), path);
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Error = MainWindowViewModel.Friendly(ex);
        }
        finally
        {
            IsPreviewing = false;
        }
    }

    private void Show(Tm4Preview preview, string path)
    {
        _previewedPath = path;
        foreach (var (kind, label) in Kinds)
        {
            var count = preview.ToCreate.GetValueOrDefault(kind);
            var found = preview.Found.GetValueOrDefault(kind == "principal" ? "user" : kind, count);
            if (count > 0 || found > 0)
                Counts.Add(new Tm4CountRow(label, count, found));
        }
        foreach (var p in preview.Problems)
            Problems.Add(new Tm4ProblemRow(p.Severity, p.Message, p.Path ?? ""));
        OnPropertyChanged(nameof(HasProblems));
        var made = Counts.Where(c => c.Count > 0).Select(c => $"{c.Count} {(c.Count == 1 ? Singular(c.Label) : c.Label.ToLowerInvariant())}").ToList();
        Summary = made.Count == 0
            ? $"“{preview.ProjectName}”: nothing new to import."
            : $"“{preview.ProjectName}” will be imported with {Join(made)}.";
        if (preview.AlreadyImported)
            Summary += $" {preview.SkippedExisting} records were imported before and are left as they are.";
        ProblemsTitle = (preview.Errors, preview.Warnings) switch
        {
            (0, 0) => $"{Problems.Count} notes",
            (var e, var w) => $"{Plural(e, "problem")} left out, {Plural(w, "warning")}",
        };
        Blocked = preview.Blocked ?? "";
        Where = $"The TM5 project is this same folder: its records go to {preview.MetadataRoot ?? Path.Combine(preview.ProjectRoot, ".tik")}, beside tikDatabase. TM4's files are not changed, and TM4 can keep using the project; importing again later brings over only what is new.";
        Preview = preview;
    }

    private static string Singular(string label) => label switch
    {
        "Categories" => "category",
        "Publishes" => "publish",
        "People" => "person",
        _ => label.ToLowerInvariant().TrimEnd('s'),
    };

    private static string Plural(int n, string word) => n == 1 ? $"1 {word}" : $"{n} {word}s";

    private static string Join(IReadOnlyList<string> parts) =>
        parts.Count == 1 ? parts[0] : string.Join(", ", parts.Take(parts.Count - 1)) + " and " + parts[^1];

    protected override string? Validate()
    {
        if (Tm4Path.Trim().Trim('"').Length == 0)
            return "Choose the TM4 project folder.";
        if (Preview is null || !SamePath(Tm4Path, _previewedPath))
            return "Press Preview first to see what will be imported.";
        if (!Preview.CanImport)
            return Preview.Blocked ?? "This folder cannot be imported.";
        return null;
    }

    protected override async Task ApplyAsync()
    {
        IsImporting = true;
        Progress = 0;
        ProgressText = "Starting the import…";
        try
        {
            var status = await Api.StartTm4ImportAsync(Tm4Path.Trim().Trim('"'));
            while (status.State == "running")
            {
                ShowProgress(status);
                await Task.Delay(PollInterval);
                status = await Api.Tm4ImportStatusAsync(status.Job);
            }
            if (status.State != "done")
                throw new SidecarException(status.Error?.Message is { Length: > 0 } m ? $"The import stopped: {m}" : "The import stopped.");
            ShowProgress(status);
            Result = status;
            var works = status.Created.GetValueOrDefault("work_version");
            Done = $"Imported {Preview?.ProjectName ?? "the TM4 project"}: {Plural(status.Created.Values.Sum(), "record")}, {Plural(works, "work version")}";
        }
        finally
        {
            IsImporting = false;
        }
    }

    private void ShowProgress(Tm4ImportStatus status)
    {
        Progress = status.Total > 0 ? 100.0 * status.Done / status.Total : 0;
        ProgressText = status.Total > 0 ? $"Importing… {status.Done} of {status.Total} records" : "Importing…";
    }
}
