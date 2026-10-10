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
    Principal Principal);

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
    List<string>? Conflicts = null);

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
