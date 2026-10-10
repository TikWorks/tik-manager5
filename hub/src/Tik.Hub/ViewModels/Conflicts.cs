using System.Collections.ObjectModel;
using CommunityToolkit.Mvvm.ComponentModel;
using Tik.Hub.Rpc;

namespace Tik.Hub.ViewModels;

/// <summary>
/// How a conflict reads. A conflict is a field two people changed at the same time without
/// seeing each other's change: the engine keeps both, shows one (latest change wins breaks
/// the tie) and lists them in <c>conflicts.list</c> (docs/decisions/0003).
/// </summary>
public static class ConflictWording
{
    /// <summary>What the field is called in the hub: label is "name", note is "notes"...</summary>
    public static string FieldName(string field) => field switch
    {
        "label" => "name",
        "status" => "status",
        "deleted" => "deleted state",
        "subproject_type" => "type",
        "note" => "notes",
        "tag" => "tags",
        _ when field.StartsWith("metadata.", StringComparison.Ordinal) => $"{field["metadata.".Length..]} (metadata)",
        _ => field,
    };

    /// <summary>
    /// One line per conflicted field in <paramref name="fields"/>: the engine's sentence when
    /// <paramref name="known"/> has it, else a plain fallback. Empty when there are none.
    /// </summary>
    public static string Describe(IEnumerable<string>? fields, IEnumerable<Conflict>? known)
    {
        var byField = new Dictionary<string, Conflict>();
        foreach (var c in known ?? [])
            byField.TryAdd(c.Field, c);
        return string.Join("\n", (fields ?? []).Distinct().Order(StringComparer.Ordinal).Select(f => byField.TryGetValue(f, out var c)
            ? c.Text
            : $"Two people changed its {FieldName(f)} at the same time."));
    }

    public const string Hint = "Right-click it and choose Resolve Conflict… to keep one value.";
}

/// <summary>One value the user can keep.</summary>
public sealed partial class ConflictOptionViewModel(ConflictValue value, string group) : ObservableObject
{
    public ConflictValue Value { get; } = value;

    /// <summary>The radio group (one per field).</summary>
    public string Group { get; } = group;

    public string Text => Value.Text.Length == 0 ? "" : char.ToUpperInvariant(Value.Text[0]) + Value.Text[1..];

    public string By => string.IsNullOrEmpty(Value.Host) ? $"by {Value.By}" : $"by {Value.By} on {Value.Host}";

    public bool IsShown => Value.Shown;

    [ObservableProperty]
    private bool _isSelected;
}

/// <summary>One conflicted field of the record: its sentence and the values to pick from.</summary>
public sealed class ConflictChoiceViewModel
{
    public ConflictChoiceViewModel(Conflict conflict)
    {
        Conflict = conflict;
        Options = conflict.Values.Select(v => new ConflictOptionViewModel(v, $"{conflict.TargetId}/{conflict.Field}")).ToList();
        // The value shown now is picked to start with: keeping it is the common choice.
        (Options.FirstOrDefault(o => o.IsShown) ?? Options[0]).IsSelected = true;
    }

    public Conflict Conflict { get; }

    public string Heading => ConflictWording.FieldName(Conflict.Field).ToUpperInvariant();

    public string Text => Conflict.Text;

    public IReadOnlyList<ConflictOptionViewModel> Options { get; }

    public ConflictOptionViewModel? Chosen => Options.FirstOrDefault(o => o.IsSelected);
}

/// <summary>
/// Resolve Conflict: for each conflicted field of one record, pick the value to keep. Keeping
/// writes that value again as a new annotation (the engine's ordinary edit), which supersedes
/// every competing value; the others stay in the record's history.
/// </summary>
public sealed partial class ResolveConflictDialogViewModel : DialogViewModel
{
    public ResolveConflictDialogViewModel(IHubApi api, string what, IEnumerable<Conflict> conflicts) : base(api)
    {
        What = what;
        foreach (var c in conflicts)
            Choices.Add(new ConflictChoiceViewModel(c));
        SelectId = Choices.FirstOrDefault()?.Conflict.TargetId;
    }

    public override string Title => "Resolve Conflict";

    public override string SubmitText => "Keep";

    /// <summary>The record, e.g. "subproject SH0010".</summary>
    public string What { get; }

    public string Explanation =>
        $"Two people changed {What} at the same time, without seeing each other's change. Both changes are kept; the hub shows one. "
        + "Pick the value to keep. The other stays in the history.";

    public ObservableCollection<ConflictChoiceViewModel> Choices { get; } = [];

    protected override string? Validate() =>
        Choices.Count == 0 ? "Nothing to resolve: someone settled it already."
        : Choices.Any(c => c.Chosen is null) ? "Pick a value for each field." : null;

    protected override async Task ApplyAsync()
    {
        var kept = new List<string>();
        foreach (var choice in Choices.ToList())
        {
            var chosen = choice.Chosen!;
            await Api.ResolveConflictAsync(choice.Conflict.TargetId, choice.Conflict.Field, chosen.Value.AnnotationId);
            Choices.Remove(choice); // applied: a retry after a later refusal does not repeat it
            kept.Add($"{chosen.Value.Text} as the {ConflictWording.FieldName(choice.Conflict.Field)}");
        }
        Done = $"Kept {string.Join(" and ", kept)} of {What}";
    }
}
