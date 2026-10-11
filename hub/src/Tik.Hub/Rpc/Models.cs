using System.Text.Json;

namespace Tik.Hub.Rpc;

// Shapes from docs/sidecar-protocol.md. Property names map to snake_case JSON through
// SidecarClient.Json. Unknown fields are ignored, as the protocol asks.

public sealed record Principal(string Id, string Name, string Type);

public sealed record Hello(
    string Name,
    int ProtocolVersion,
    string EngineVersion,
    string PythonVersion,
    string Platform,
    int Pid,
    string Host,
    Principal Principal,
    DccInfo? Dcc = null);

// A sidecar served from inside a DCC (bridge/tik_bridge/dcc_host.py): engine.hello names the
// DCC, and dcc.* acts on its open scene.

/// <summary>The DCC a sidecar runs inside.</summary>
public sealed record DccInfo(
    string Name,
    string Version,
    int Pid,
    List<string> Formats,
    bool CanImport,
    bool CanReference,
    long? WindowHandle = null);

/// <summary>Where the DCC's open scene sits in the project.</summary>
public sealed record DccContext(
    string WorkVersionId,
    string WorkId,
    string CategoryId,
    string TaskId,
    int Number,
    string Author,
    bool Mine,
    bool Frozen,
    List<string> Path,
    string Category,
    string WorkName,
    string ScenePath,
    string FileFormat,
    string Label);

/// <summary>dcc.state: the open scene (empty when untitled) and its context (null outside a work).</summary>
public sealed record DccState(DccInfo Dcc, string Scene, bool Modified, DccContext? Context, int Seq);

/// <summary>What a dcc.* action did. Details list each validation and extract step.</summary>
public sealed record DccResult(
    string Action,
    bool Ok,
    string Message,
    List<string> Details,
    string? WorkVersionId,
    string? WorkId,
    string? PublishVersionId);

/// <summary>dcc.wait: the scene's change counter, and whether the DCC asked the hub to come to the front.</summary>
public sealed record DccWait(int Seq, bool Raise);

public sealed record OpenProjectResult(
    string Handle,
    string ProjectRoot,
    string? MetadataRoot,
    string Actor,
    Principal Principal,
    List<RecordDto> Projects);

/// <summary>A record envelope. Body and meta stay as JSON; typed views read what they need.</summary>
public sealed record RecordDto(
    string Kind,
    string Id,
    string? ParentId,
    int SchemaVersion,
    string CreatedBy,
    string CreatedAt,
    string Host,
    JsonElement Body,
    JsonElement Meta)
{
    public string BodyString(string name) =>
        Body.ValueKind == JsonValueKind.Object && Body.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String
            ? v.GetString() ?? ""
            : "";

    public int BodyInt(string name) =>
        Body.ValueKind == JsonValueKind.Object && Body.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number
            && v.TryGetInt32(out var i)
            ? i
            : 0;

    public IReadOnlyList<string> BodyStrings(string name)
    {
        if (Body.ValueKind != JsonValueKind.Object || !Body.TryGetProperty(name, out var v) || v.ValueKind != JsonValueKind.Array)
            return [];
        return v.EnumerateArray().Where(e => e.ValueKind == JsonValueKind.String).Select(e => e.GetString()!).ToList();
    }
}

public sealed record TreeNode(
    string Id,
    string Kind,
    string? ParentId,
    string Name,
    string Label,
    string Type,
    string? Status,
    bool Deleted,
    List<string>? Conflicts = null,
    List<TrackerRef>? Trackers = null);

/// <summary>A tree node's link to a production tracker entity (the badge): Kitsu asset “Hero”...</summary>
public sealed record TrackerRef(string Tracker, string Label, string Entity, string Id, string Name);

public sealed record TreeResult(List<TreeNode> Nodes);

public sealed record WorkVersionDetail(
    RecordDto Record,
    string? AbsPath,
    bool SceneExists,
    string? ThumbnailPath,
    string? Status,
    bool Deleted,
    bool Published,
    string? Notes = null,
    bool NotesEdited = false,
    List<string>? Conflicts = null);

public sealed record WorkVersionDetailsResult(List<WorkVersionDetail> WorkVersions);

public sealed record PublishElement(
    string Role,
    string Path,
    string? AbsPath,
    bool Exists,
    long? Size,
    string? Sha256,
    bool Entry);

/// <summary>A publish version another one consumed, named by its publish.</summary>
public sealed record PublishInput(string Id, int? Number, string? PublishId, string? PublishLabel);

public sealed record PublishVersionDetail(
    RecordDto Record,
    bool IsLive,
    bool IsPromoted,
    bool Deleted,
    List<PublishElement> Elements,
    List<PublishInput> Inputs,
    string? ThumbnailPath,
    string? Notes = null,
    bool NotesEdited = false,
    List<string>? Conflicts = null);

/// <summary>A work's publish and its publish versions; <c>PublishId</c> is null before the first publish.</summary>
public sealed record PublishVersionDetailsResult(
    string? PublishId,
    string? LiveId,
    string? PromotedId,
    List<PublishVersionDetail> PublishVersions)
{
    public static PublishVersionDetailsResult Empty { get; } = new(null, null, null, []);
}

public sealed record OpenBy(
    string Actor,
    string User,
    string Name,
    string Host,
    int Pid,
    string Since,
    string HeartbeatAt,
    int Beat,
    string State,
    string? WorkVersionId,
    int? WorkVersionNumber,
    string? Dcc);

public sealed record WhoHasOpenResult(Dictionary<string, List<OpenBy>> Works);

public sealed record PathStep(string Id, string Kind, string Label);

public sealed record WorkHit(
    RecordDto Work,
    string Label,
    string CategoryId,
    string TaskId,
    List<PathStep> Path,
    string Matched,
    RecordDto? Latest);

public sealed record SearchWorksResult(List<WorkHit> Hits, bool Truncated);

public sealed record WorkVersionLocation(string WorkVersionId, string WorkId, int Number, string ScenePath, string AbsPath);

public sealed record EventDto(string Actor, int Seq, string Type, string At, string? RecordId, JsonElement Payload);

public sealed record PollResult(List<EventDto> Events, Dictionary<string, int> Cursor, bool More);

public sealed record CursorResult(Dictionary<string, int> Cursor);

/// <summary><c>works.create_from_file</c>: the work (new or existing) and its new work version.</summary>
public sealed record WorkFromFileResult(RecordDto Work, RecordDto WorkVersion, bool Created);

/// <summary>One entry of a version's notes log (<c>notes.list</c>).</summary>
public sealed record NoteEntry(string Id, string Text, string Author, string At, bool Original, bool Current);

public sealed record NotesResult(List<NoteEntry> Notes);

/// <summary>The record a metadata value is set on.</summary>
public sealed record MetadataSource(string Id, string Kind, string Label);

/// <summary>
/// One key of <c>metadata.get</c>: its value (and text form), the record it comes from, whether
/// the asked record sets it itself, and what it would inherit without that.
/// </summary>
public sealed record MetadataItem(
    string Key,
    JsonElement Value,
    string Text,
    string Type,
    MetadataSource Source,
    bool Overridden,
    JsonElement Inherited,
    string InheritedText,
    MetadataSource? InheritedFrom,
    bool Conflicted,
    bool Defined);

/// <summary>A key the project knows (TM4's defaults and imported definitions).</summary>
public sealed record MetadataDefinition(string Key, string Type, JsonElement Default, string DefaultText, List<string>? Enum = null);

/// <summary><c>metadata.get</c>: what a record sees; a category or work sees its task's (<c>OwnerId</c>).</summary>
public sealed record ResolvedMetadata(string RecordId, string OwnerId, List<MetadataItem> Items, List<MetadataDefinition> Definitions)
{
    public static ResolvedMetadata Empty(string recordId) => new(recordId, recordId, [], []);
}

/// <summary>One competing value of a conflicted field: who wrote it and how it reads.</summary>
public sealed record ConflictValue(string AnnotationId, JsonElement Value, string By, string Host, bool Shown, string Text);

/// <summary>
/// A field two people changed at the same time without seeing each other's change
/// (<c>conflicts.list</c>). <c>Values</c> lists the shown one first; <c>Text</c> says it in plain words.
/// </summary>
public sealed record Conflict(
    string TargetId,
    string Kind,
    string? ParentId,
    string Label,
    List<string> Path,
    bool Deleted,
    string Field,
    string? Key,
    string ShownId,
    List<ConflictValue> Values,
    string Text);

public sealed record ConflictsResult(List<Conflict> Conflicts);

/// <summary>
/// relay.status: whether the project claims version numbers through a relay, and whether this
/// machine reaches it. <see cref="State"/> is off, connected, unreachable, rejected, no_secret or
/// offline.
/// </summary>
public sealed record RelayStatus(bool Configured, string? Url, string State, string Message)
{
    public static readonly RelayStatus Off = new(false, null, "off", "");
}

// Production trackers (docs/sidecar-protocol.md, trackers). Logins live on the user's machine,
// never in the project; no shape here carries a password or token.

public sealed record TrackerInfo(string Name, string Label);

/// <summary>Whether this machine has a login for a tracker server, and where it comes from.</summary>
public sealed record TrackerCredentials(bool Found, string Login, string Kind, string Source, string? ConfigPath = null);

public sealed record TrackerUser(string Id, string Name, string Login);

public sealed record TrackerProject(string Id, string Name, string Status);

/// <summary>The project's link: server, tracker project and what a publish posts.</summary>
public sealed record ProjectLink(string Tracker, string Url, string ProjectId, string ProjectName, bool PushOnPublish, string PublishStatus);

public sealed record TrackerLinkStatus(
    string Tracker,
    string Url,
    string ProjectId,
    string ProjectName,
    bool PushOnPublish,
    string PublishStatus,
    string Label,
    TrackerCredentials Credentials,
    Dictionary<string, int> Linked,
    int PendingPushes);

public sealed record TrackerStatus(List<TrackerInfo> Trackers, List<TrackerLinkStatus> Links);

public sealed record TrackerLoginResult(TrackerUser User, TrackerCredentials Credentials);

public sealed record TrackerProjectsResult(TrackerUser User, List<TrackerProject> Projects);

public sealed record TrackerLinkResult(ProjectLink Link, RecordDto Record);

public sealed record TrackerStatusesResult(List<string> Statuses);

/// <summary>One thing sync creates (create), links to an existing record (link) or updates (update).</summary>
public sealed record SyncChange(string Op, string Kind, string Entity, string TrackerId, string Name, string Path, string Detail, string? RecordId);

/// <summary>Something sync noticed and left alone (gone or cancelled on the tracker, deleted here...).</summary>
public sealed record SyncFinding(string Code, string Path, string Message, string TrackerId, string? RecordId);

public sealed record SyncResult(
    string Tracker,
    string Label,
    ProjectLink Link,
    List<SyncChange> Changes,
    List<SyncFinding> Findings,
    Dictionary<string, int> Counts,
    Dictionary<string, int> Pulled,
    bool DryRun,
    int Applied,
    List<SyncFinding> Failed);

/// <summary>What happened to one publish version's post: posted, pending, would_post or skipped.</summary>
public sealed record PushOutcome(string PublishVersionId, string Tracker, string State, string Message, string TaskId, string CommentId);

public sealed record PushResult(List<PushOutcome> Outcomes);

// Publish workflows (docs/sidecar-protocol.md, workflows; docs/decisions/0006). Read-only here:
// TDs edit the files; the hub lists them, checks them and shows which one a category uses.

/// <summary>Something wrong with a workflow: an error stops it from running, a warning does not.</summary>
public sealed record WorkflowProblem(string Code, string Message, string Step, string Severity)
{
    public bool IsError => Severity == "error";
}

/// <summary>One workflow file, as <c>workflows.list</c> sums it up.</summary>
public sealed record WorkflowSummary(
    string Name,
    string Label,
    int? Version,
    string Dcc,
    int Steps,
    string? Hash,
    int Errors,
    int Warnings,
    string Path);

public sealed record WorkflowList(string Directory, List<WorkflowSummary> Workflows, bool DefaultBuiltin);

/// <summary><c>workflows.get</c>: the file's JSON (<c>Workflow</c>, null when unreadable) and what reading it found.</summary>
public sealed record WorkflowDocument(
    string Name,
    bool Builtin,
    string? Path,
    JsonElement Workflow,
    string? Hash,
    JsonElement Layout,
    List<WorkflowProblem> Problems);

public sealed record WorkflowCheck(bool Ok, string? Hash, List<WorkflowProblem> Problems);

/// <summary><c>workflows.selected</c>: which workflow a category's publishes use, and why.</summary>
public sealed record WorkflowSelection(string Name, string Reason, bool Builtin, string CategoryId, string Category);

// External seats and the studio's inbox (docs/sidecar-protocol.md, inbox, assignments, seat;
// docs/decisions/0007). A freelancer's publish arrives as a submission, held quarantined until
// a studio machine validates and accepts it.

/// <summary>
/// One submission as <c>inbox.list</c> sums it up. <see cref="State"/> is submitted,
/// quarantined, validated, live or rejected; <see cref="CreatedAt"/> is the gateway's clock,
/// for display only (the list keeps the sidecar's order).
/// </summary>
public sealed record InboxItem(
    string Id,
    string State,
    string Reason,
    string SubmittedBy,
    string SubmittedByName,
    string? WorkId,
    string WorkName,
    string WorkVersionId,
    int? WorkVersionNumber,
    string? Entry,
    List<string?> Roles,
    string Notes,
    string CreatedAt,
    bool Validated,
    string? PublishVersionId);

public sealed record InboxListResult(List<InboxItem> Submissions);

/// <summary>One step a validation ran: ok, warning, failed, skipped or blocked.</summary>
public sealed record ValidationStep(string Step, string Plugin, string Kind, string Target, string State, string Message, bool Cached, bool Ignored);

/// <summary>Which workflow validated a submission, and why that one.</summary>
public sealed record ValidationSelection(string Name, string Reason, bool Builtin);

/// <summary>What <c>inbox.validate</c> found: problems keep the submission quarantined.</summary>
public sealed record ValidationReport(
    bool Ok,
    List<string> Problems,
    List<string> Warnings,
    List<ValidationStep> Steps,
    ValidationSelection? Selection,
    Dictionary<string, string>? Files);

/// <summary><c>inbox.get</c>: the item, its record (the files are in its body) and the last report.</summary>
public sealed record InboxSubmission(
    string Id,
    string State,
    string Reason,
    string SubmittedBy,
    string SubmittedByName,
    string? WorkId,
    string WorkName,
    string WorkVersionId,
    int? WorkVersionNumber,
    string? Entry,
    List<string?> Roles,
    string Notes,
    string CreatedAt,
    bool Validated,
    string? PublishVersionId,
    RecordDto Record,
    string By,
    ValidationReport? Validation)
{
    public InboxItem Item => new(Id, State, Reason, SubmittedBy, SubmittedByName, WorkId, WorkName, WorkVersionId,
        WorkVersionNumber, Entry, Roles, Notes, CreatedAt, Validated, PublishVersionId);
}

public sealed record ValidateResult(InboxSubmission Submission, ValidationReport Report);

public sealed record AcceptResult(InboxSubmission Submission, RecordDto PublishVersion, List<string> Messages);

/// <summary>A principal (an external seat, usually) assigned to a task; <c>Ended</c> once revoked.</summary>
public sealed record Assignment(
    string Id,
    string TaskId,
    string TaskPath,
    string PrincipalId,
    string PrincipalName,
    string PrincipalType,
    string Email,
    List<string> Capabilities,
    List<string> Inputs,
    string CreatedBy,
    string CreatedAt,
    bool Ended);

public sealed record AssignmentsResult(List<Assignment> Assignments);

/// <summary>An assignment as the gateway tells the seat itself.</summary>
public sealed record SeatAssignment(string Id, string TaskId, string Path, List<string> Capabilities);

/// <summary>One of the seat's own submissions, with its state and (rejected) the reason.</summary>
public sealed record SeatSubmission(string Id, string WorkVersionId, string? Entry, List<string?> Roles, string Notes, string CreatedAt, string State, string Reason, string? PublishVersionId);

/// <summary>
/// A seat this machine's user joined (<c>seat.status</c>). <see cref="State"/> is connected,
/// unreachable, revoked, unauthorized, forbidden, error or unchecked.
/// </summary>
public sealed record SeatStatus(
    string Alias,
    string Url,
    string ProjectId,
    string ProjectName,
    string SeatId,
    string SeatName,
    string Sandbox,
    bool Default,
    string State,
    string Message,
    List<SeatAssignment>? Assignments = null,
    List<SeatSubmission>? Submissions = null);

public sealed record SeatStatusResult(List<SeatStatus> Seats);

// Making a project before one is open (docs/sidecar-protocol.md, project.check_new,
// project.create and tm4.*).

/// <summary>project.check_new: where a new project would go and, when it cannot, why (<see cref="Problem"/>).</summary>
public sealed record NewProjectCheck(bool Ok, string Name, string? FolderName, string? ProjectRoot, bool Renamed, string? Code, string? Problem);

/// <summary>project.create: the new project's folder, its project record and, made from a template, what the template wrote.</summary>
public sealed record CreatedProject(
    string ProjectRoot,
    string? MetadataRoot,
    RecordDto Project,
    List<RecordDto> Metadata,
    ProjectTemplate? Template = null,
    List<RecordDto>? Structure = null);

/// <summary>A task a project template makes (TM4's automatic main task among them).</summary>
public sealed record TemplateTask(string Name, List<string> Categories);

/// <summary>One row of a template's preview: a subproject (with its type and metadata) or a task (with its categories).</summary>
public sealed record TemplatePreviewRow(
    int Depth,
    string Kind,
    string Name,
    string? Type = null,
    Dictionary<string, string>? Metadata = null,
    List<string>? Categories = null);

/// <summary>A project structure template (docs/sidecar-protocol.md, project.templates).</summary>
public sealed record ProjectTemplate(
    string Id,
    string Name,
    string Description,
    string Origin,
    string? Source,
    Dictionary<string, string> Metadata,
    TemplateTask? MainTask,
    Dictionary<string, int> Counts,
    string Summary,
    List<TemplatePreviewRow>? Preview = null);

/// <summary>A template file that could not be read.</summary>
public sealed record TemplateProblem(string Source, string Message);

/// <summary>project.templates: every template, TM4's default choice and the files that failed.</summary>
public sealed record TemplateList(
    List<ProjectTemplate> Templates,
    string Default,
    List<TemplateProblem> Problems,
    string UserFolder,
    List<string> StudioFolders);

/// <summary>project.save_template: where the template went.</summary>
public sealed record SavedTemplate(string Path, ProjectTemplate Template);

/// <summary>One problem the TM4 importer found (severity error, warning or info).</summary>
public sealed record Tm4Problem(string Code, string Severity, string Message, string? Path);

/// <summary>tm4.preview: the importer's dry run.</summary>
public sealed record Tm4Preview(
    string Tm4Path,
    string ProjectName,
    string ProjectRoot,
    string? MetadataRoot,
    Dictionary<string, int> Found,
    Dictionary<string, int> ToCreate,
    int SkippedExisting,
    bool AlreadyImported,
    List<Tm4Problem> Problems,
    int Errors,
    int Warnings,
    bool CanImport,
    string? Blocked);

public sealed record Tm4ImportError(string Message, string Type);

/// <summary>tm4.import and tm4.import_status: a running, done or failed import job.</summary>
public sealed record Tm4ImportStatus(
    string Job,
    string Tm4Path,
    string ProjectRoot,
    string State,
    int Done,
    int Total,
    Dictionary<string, int> Created,
    Dictionary<string, int> Skipped,
    List<Tm4Problem> Problems,
    Tm4ImportError? Error);
