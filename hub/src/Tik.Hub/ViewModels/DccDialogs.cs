using CommunityToolkit.Mvvm.ComponentModel;
using Tik.Hub.Rpc;

namespace Tik.Hub.ViewModels;

public enum DccAction
{
    SaveNewWork,
    IncrementVersion,
    IngestVersion,
    Publish,
}

/// <summary>
/// TM4's Save New Work, Increment Version, Ingest Version and Publish Scene dialogs, run in the
/// attached DCC: a name (Save New Work only), notes and the file format. The DCC's answer
/// stays in the dialog when it refuses (with each failed step for a publish).
/// </summary>
public sealed partial class DccActionDialogViewModel : DialogViewModel
{
    private readonly Func<DccActionDialogViewModel, IHubApi, Task<DccResult>> _run;

    public DccActionDialogViewModel(IHubApi api, DccAction action, string title, string where,
        IReadOnlyList<string> formats, string? fileFormat, Func<DccActionDialogViewModel, IHubApi, Task<DccResult>> run) : base(api)
    {
        Action = action;
        Title = title;
        Where = where;
        Formats = formats.Where(f => f.Length > 0).ToList();
        _fileFormat = fileFormat ?? Formats.FirstOrDefault();
        _run = run;
    }

    public DccAction Action { get; }

    public override string Title { get; }

    public override string SubmitText => Action switch
    {
        DccAction.SaveNewWork => "Save New Work",
        DccAction.Publish => "Publish",
        _ => "Save Version",
    };

    public string Where { get; }

    public bool AsksName => Action == DccAction.SaveNewWork;

    public IReadOnlyList<string> Formats { get; }

    public bool AsksFormat => Formats.Count > 1;

    /// <summary>Set by the host for Save New Work: the work's full name for a typed name.</summary>
    public Func<string, string>? NamePreview { get; init; }

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(WorkName))]
    private string _name = "";

    [ObservableProperty]
    private string _notes = "";

    [ObservableProperty]
    private string? _fileFormat;

    public string WorkName => NamePreview is null || Name.Trim().Length == 0 ? "" : NamePreview(Name.Trim()) + (FileFormat ?? "");

    /// <summary>What the DCC answered.</summary>
    public DccResult? Result { get; private set; }

    partial void OnNameChanged(string value) => Error = "";

    partial void OnFileFormatChanged(string? value) => OnPropertyChanged(nameof(WorkName));

    protected override string? Validate() => AsksName ? NameRules.Check(Name.Trim(), "work") : null;

    protected override async Task ApplyAsync()
    {
        var result = Result = await _run(this, Api);
        if (!result.Ok)
        {
            var details = result.Details.Count > 0 ? "\n" + string.Join("\n", result.Details) : "";
            throw new InvalidOperationException(result.Message + details);
        }
        Done = result.Message;
    }
}
