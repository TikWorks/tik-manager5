using System.Collections.ObjectModel;
using CommunityToolkit.Mvvm.ComponentModel;
using Tik.Hub.Rpc;

namespace Tik.Hub.ViewModels;

/// <summary>A project, subproject, task or category in the browser tree.</summary>
public sealed partial class TreeItemViewModel(TreeNode node, TreeItemViewModel? parent) : ObservableObject
{
    public TreeNode Node { get; } = node;
    public TreeItemViewModel? Parent { get; } = parent;
    public string Id => Node.Id;
    public string Kind => Node.Kind;
    public string Label => Node.Label;
    public string Type => Node.Type;
    public bool IsTask => Node.Kind == "task";
    public bool IsCategory => Node.Kind == "category";
    public bool IsSubproject => Node.Kind == "subproject";
    public bool IsProject => Node.Kind == "project";
    public ObservableCollection<TreeItemViewModel> Children { get; } = [];

    /// <summary>This record itself is deleted (it can be restored).</summary>
    public bool IsDeleted => Node.Deleted;

    /// <summary>Deleted, or under a deleted record: drawn dimmed when deleted items are shown.</summary>
    public bool IsDimmed => IsDeleted || (Parent?.IsDimmed ?? false);

    /// <summary>Under a deleted record but not deleted itself: restore the parent instead.</summary>
    public bool IsHiddenByParent => !IsDeleted && (Parent?.IsDimmed ?? false);


    /// <summary>A badge: project, subproject (asset or shot/sequence), task, category.</summary>
    public string Glyph => Node.Kind switch
    {
        "project" => "◆",
        "task" => "●",
        "category" => "○",
        _ => Node.Type switch
        {
            "asset" or "character" or "prop" => "▣",
            "sequence" or "shot" or "episode" or "season" => "▶",
            _ => "▸",
        },
    };

    /// <summary>The production tracker this row mirrors ("Kitsu"), or "" when not linked.</summary>
    public string TrackerBadge => Node.Trackers is { Count: > 0 } links ? links[0].Label : "";

    public bool HasTracker => TrackerBadge.Length > 0;

    /// <summary>"Linked to Kitsu shot “SH0010”": the badge's tooltip.</summary>
    public string TrackerTip => Node.Trackers is { Count: > 0 } links
        ? string.Join("\n", links.Select(l => l.Entity switch
        {
            "root" => $"Linked to {l.Label}: sync puts its {(Node.Type == "shot" ? "sequences and shots" : "assets")} here",
            "project" => $"Linked to {l.Label} project “{l.Name}”",
            _ => $"Linked to {l.Label} {l.Entity.Replace('_', ' ')} “{l.Name}”",
        }))
        : "";

    public string Subtitle => IsDeleted ? (Node.Type.Length > 0 ? $"{Node.Type} · deleted" : "deleted") : Node.Type;

    /// <summary>
    /// Fields two people changed at the same time, in plain words (one line each); empty when
    /// none. Set from the record's conflict flags, then from <c>conflicts.list</c>.
    /// </summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasConflict))]
    [NotifyPropertyChangedFor(nameof(ConflictTip))]
    private string _conflictText = ConflictWording.Describe(node.Conflicts, null);

    public bool HasConflict => ConflictText.Length > 0;

    /// <summary>The badge's tooltip: what happened and how to settle it.</summary>
    public string ConflictTip => HasConflict ? $"{ConflictText}\n{ConflictWording.Hint}" : "";

    [ObservableProperty]
    private bool _isExpanded;

    /// <summary>This item and every item above it, root first.</summary>
    public IEnumerable<TreeItemViewModel> Lineage()
    {
        var chain = new List<TreeItemViewModel>();
        for (var item = this; item is not null; item = item.Parent)
            chain.Add(item);
        chain.Reverse();
        return chain;
    }

    public string Breadcrumb => string.Join("  ›  ", Lineage().Select(i => i.Label));
}

public sealed partial class PresenceViewModel(OpenBy note, DateTimeOffset now, TimeZoneInfo zone) : ObservableObject
{
    public OpenBy Note { get; } = note;
    public string State => Note.State;
    public string Label { get; } = PresenceText.Label(note, now, zone);
    public string Short { get; } = PresenceText.Short(note);
    public bool IsLive => Note.State == PresenceText.Live;
    public bool IsAssumed => Note.State == PresenceText.Assumed;
    public bool IsStale => Note.State == PresenceText.Stale;
    public string Initials => string.Concat(Note.Name.Split(' ', StringSplitOptions.RemoveEmptyEntries).Take(2).Select(p => char.ToUpperInvariant(p[0])));
}

public sealed partial class WorkViewModel(TreeNode node) : ObservableObject
{
    public TreeNode Node { get; } = node;
    public string Id => Node.Id;
    public string Label => Node.Label;
    public string Dcc => Node.Type;
    public string DccName => Display.DccName(Node.Type);
    public string DccBadge => DccName.Length > 0 ? DccName[..Math.Min(2, DccName.Length)] : "?";

    /// <summary>Deleted (listed only with Show deleted, dimmed, so it can be restored).</summary>
    public bool IsDeleted => Node.Deleted;

    public string Subtitle => IsDeleted ? $"{DccName} · deleted" : DccName;

    /// <summary>
    /// Fields two people changed at the same time, in plain words (one line each); empty when
    /// none. Set from the record's conflict flags, then from <c>conflicts.list</c>.
    /// </summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasConflict))]
    [NotifyPropertyChangedFor(nameof(ConflictTip))]
    private string _conflictText = ConflictWording.Describe(node.Conflicts, null);

    public bool HasConflict => ConflictText.Length > 0;

    /// <summary>The badge's tooltip: what happened and how to settle it.</summary>
    public string ConflictTip => HasConflict ? $"{ConflictText}\n{ConflictWording.Hint}" : "";

    public ObservableCollection<PresenceViewModel> Presence { get; } = [];

    [ObservableProperty]
    private string _presenceSummary = "";

    [ObservableProperty]
    private bool _hasPresence;

    public void SetPresence(IEnumerable<OpenBy> notes, DateTimeOffset now, TimeZoneInfo zone)
    {
        Presence.Clear();
        foreach (var note in PresenceText.Order(notes))
            Presence.Add(new PresenceViewModel(note, now, zone));
        var shown = Presence.Where(p => !p.IsStale).ToList();
        HasPresence = shown.Count > 0;
        PresenceSummary = shown.Count switch
        {
            0 => "",
            1 => $"Open by {shown[0].Note.Name}",
            _ => $"Open by {shown[0].Note.Name} +{shown.Count - 1}",
        };
    }
}

public sealed partial class WorkVersionViewModel(WorkVersionDetail detail) : ObservableObject
{
    /// <summary>"Anil, Mia" when their DCCs have this very version open.</summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsOpenByOthers))]
    private string _openBy = "";

    public bool IsOpenByOthers => OpenBy.Length > 0;

    /// <summary>
    /// Fields two people changed at the same time, in plain words (one line each); empty when
    /// none. Set from the record's conflict flags, then from <c>conflicts.list</c>.
    /// </summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasConflict))]
    [NotifyPropertyChangedFor(nameof(ConflictTip))]
    private string _conflictText = ConflictWording.Describe(detail.Conflicts, null);

    public bool HasConflict => ConflictText.Length > 0;

    /// <summary>The badge's tooltip: what happened and how to settle it.</summary>
    public string ConflictTip => HasConflict ? $"{ConflictText}\n{ConflictWording.Hint}" : "";

    public WorkVersionDetail Detail { get; } = detail;
    public string Id => Detail.Record.Id;
    public int Number => Detail.Record.BodyInt("number");
    public string NumberText => Display.Number(Number);
    public string Author => Detail.Record.BodyString("author") is { Length: > 0 } a
        ? (Submission is { } s && s.By == a && s.Name.Length > 0 ? s.Name : a)
        : Detail.Record.CreatedBy;

    /// <summary>A freelancer's submission accepted from the inbox (<c>body.submission</c>), or null.</summary>
    private (string By, string Name, string AcceptedBy)? Submission =>
        Detail.Record.Body.ValueKind == System.Text.Json.JsonValueKind.Object
        && Detail.Record.Body.TryGetProperty("submission", out var s) && s.ValueKind == System.Text.Json.JsonValueKind.Object
            ? (WorkflowWording.String(s, "submitted_by"), WorkflowWording.String(s, "submitted_by_name"), WorkflowWording.String(s, "accepted_by"))
            : null;

    /// <summary>"Submitted by Jane Doe through the inbox, accepted by arda."</summary>
    public string SubmissionText => Submission is { } s
        ? $"Submitted by {(s.Name.Length > 0 ? s.Name : s.By)} through the inbox, accepted by {s.AcceptedBy}."
        : "";

    public bool HasSubmission => Submission is not null;
    public string Date => Display.When(Detail.Record.CreatedAt);
    /// <summary>The current notes: the last edit, else what it was saved with.</summary>
    public string Notes => Detail.Notes ?? Detail.Record.BodyString("notes");
    public bool HasNotes => Notes.Length > 0;
    public bool NotesEdited => Detail.NotesEdited;
    public bool IsDeleted => Detail.Deleted;
    public string DccVersion => Detail.Record.BodyString("dcc_version");
    public string FileFormat => Detail.Record.BodyString("file_format");
    public string Workstation => Detail.Record.BodyString("workstation");
    public string ScenePath => Detail.Record.BodyString("scene_path");
    public string? AbsPath => Detail.AbsPath;
    public bool SceneExists => Detail.SceneExists;
    public bool SceneMissing => !Detail.SceneExists;
    public string? ThumbnailPath => Detail.ThumbnailPath;
    public bool HasThumbnail => ThumbnailPath is not null;
    public bool Published => Detail.Published;
    public string? Status => Detail.Status;
    public string Meta => string.Join("  ·  ", new[] { Author, Date, DccVersion.Length > 0 ? $"{FileFormat} {DccVersion}".Trim() : FileFormat }.Where(s => s.Length > 0));
}

public sealed class ElementViewModel(PublishElement element)
{
    public PublishElement Element { get; } = element;
    public string Role => Element.Role;
    public string FileName => Path.GetFileName(Element.Path);
    public string RelPath => Element.Path;
    public string? AbsPath => Element.AbsPath;
    public string Size => Display.Size(Element.Size);
    public bool Entry => Element.Entry;
    public bool Missing => !Element.Exists;
}

public sealed partial class PublishVersionViewModel(PublishVersionDetail detail) : ObservableObject
{
    /// <summary>
    /// Fields two people changed at the same time, in plain words (one line each); empty when
    /// none. Set from the record's conflict flags, then from <c>conflicts.list</c>.
    /// </summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasConflict))]
    [NotifyPropertyChangedFor(nameof(ConflictTip))]
    private string _conflictText = ConflictWording.Describe(detail.Conflicts, null);

    public bool HasConflict => ConflictText.Length > 0;

    /// <summary>The badge's tooltip: what happened and how to settle it.</summary>
    public string ConflictTip => HasConflict ? $"{ConflictText}\n{ConflictWording.Hint}" : "";

    public PublishVersionDetail Detail { get; } = detail;
    public string Id => Detail.Record.Id;
    public int Number => Detail.Record.BodyInt("number");
    public string NumberText => Display.Number(Number);
    public bool IsLive => Detail.IsLive;
    public bool IsPromoted => Detail.IsPromoted;
    public string Author => Detail.Record.BodyString("author") is { Length: > 0 } a
        ? (Submission is { } s && s.By == a && s.Name.Length > 0 ? s.Name : a)
        : Detail.Record.CreatedBy;

    /// <summary>A freelancer's submission accepted from the inbox (<c>body.submission</c>), or null.</summary>
    private (string By, string Name, string AcceptedBy)? Submission =>
        Detail.Record.Body.ValueKind == System.Text.Json.JsonValueKind.Object
        && Detail.Record.Body.TryGetProperty("submission", out var s) && s.ValueKind == System.Text.Json.JsonValueKind.Object
            ? (WorkflowWording.String(s, "submitted_by"), WorkflowWording.String(s, "submitted_by_name"), WorkflowWording.String(s, "accepted_by"))
            : null;

    /// <summary>"Submitted by Jane Doe through the inbox, accepted by arda."</summary>
    public string SubmissionText => Submission is { } s
        ? $"Submitted by {(s.Name.Length > 0 ? s.Name : s.By)} through the inbox, accepted by {s.AcceptedBy}."
        : "";

    public bool HasSubmission => Submission is not null;
    public string Date => Display.When(Detail.Record.CreatedAt);
    public string Notes => Detail.Notes ?? Detail.Record.BodyString("notes");
    public bool HasNotes => Notes.Length > 0;
    public bool NotesEdited => Detail.NotesEdited;
    public bool IsDeleted => Detail.Deleted;
    public string Dcc => Display.DccName(Detail.Record.BodyString("dcc"));
    public string? ThumbnailPath => Detail.ThumbnailPath;
    public string Meta => string.Join("  ·  ", new[] { Author, Date, Dcc }.Where(s => s.Length > 0));
    public IReadOnlyList<ElementViewModel> Elements { get; } = detail.Elements.Select(e => new ElementViewModel(e)).ToList();

    public IReadOnlyList<string> Inputs { get; } = detail.Inputs
        .Select(i => i.PublishLabel is null ? $"unknown publish version {i.Id[..8]}" : $"{i.PublishLabel} {Display.Number(i.Number ?? 0)}")
        .ToList();

    public bool HasInputs => Inputs.Count > 0;
    public string InputsText => string.Join(", ", Inputs);

    /// <summary>The publish workflow that made it, with each step's plugin version; null before workflows.</summary>
    public PublishProvenanceViewModel? Workflow { get; } = PublishProvenanceViewModel.From(detail.Record);

    public bool HasWorkflow => Workflow is not null;

    /// <summary>The entry element (inside the publish version's own directory), for Reveal.</summary>
    public string? Folder => Elements.FirstOrDefault(e => e.Entry)?.AbsPath ?? Elements.FirstOrDefault()?.AbsPath;
}

/// <summary>A search result: a work and where it lives.</summary>
public sealed class SearchHitViewModel(WorkHit hit)
{
    public WorkHit Hit { get; } = hit;
    public string Label => Hit.Label;
    public string Where => string.Join("  ›  ", Hit.Path.Where(p => p.Kind != "project").Select(p => p.Label));
    public string Dcc => Display.DccName(Hit.Work.BodyString("dcc"));
    public string Latest => Hit.Latest is null ? "no work versions" : Display.Number(Hit.Latest.BodyInt("number"));
}
