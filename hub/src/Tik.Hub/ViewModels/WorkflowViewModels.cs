using System.Collections.ObjectModel;
using System.Globalization;
using System.Text.Json;
using System.Text.Json.Nodes;
using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Tik.Hub.Rpc;

namespace Tik.Hub.ViewModels;

/// <summary>
/// Publish workflows in plain words (docs/decisions/0006): a step's order, its condition, the
/// roles it needs and writes, and what a publish version recorded. Artists never see a graph;
/// "after" edges are said as "runs after X".
/// </summary>
public static class WorkflowWording
{
    public const string Key = "publish_workflow";

    public const string DefaultName = "default";

    public const string BuiltinDefault = "every scene validator, then every extractor, then every package validator, as publishes ran before workflows";

    /// <summary>The first 12 hex digits of <c>sha256:&lt;hex&gt;</c>.</summary>
    public static string ShortHash(string? hash)
    {
        if (string.IsNullOrEmpty(hash))
            return "";
        var hex = hash.StartsWith("sha256:", StringComparison.Ordinal) ? hash[7..] : hash;
        return hex.Length > 12 ? hex[..12] : hex;
    }

    /// <summary>A JSON value as a person reads it: strings in quotes, the rest as JSON.</summary>
    public static string Value(JsonElement value) => value.ValueKind switch
    {
        JsonValueKind.String => $"“{value.GetString()}”",
        JsonValueKind.Undefined or JsonValueKind.Null => "empty",
        _ => value.GetRawText(),
    };

    /// <summary>"only when the category is “Animation”" for <c>{"context": "category", "equals": "Animation"}</c>.</summary>
    public static string Condition(JsonElement when)
    {
        if (when.ValueKind != JsonValueKind.Object)
            return "";
        string? source = null, key = null, op = null;
        JsonElement value = default;
        foreach (var p in when.EnumerateObject())
        {
            if (p.Name is "metadata" or "setting" or "context")
                (source, key) = (p.Name, p.Value.ValueKind == JsonValueKind.String ? p.Value.GetString() : p.Value.GetRawText());
            else if (p.Name is "equals" or "not_equals")
                (op, value) = (p.Name, p.Value);
        }
        if (source is null || op is null)
            return "only when " + when.GetRawText();
        var what = source switch
        {
            "context" => key switch
            {
                "category" => "the category",
                "name" => "the work name",
                "dcc" => "the DCC",
                _ => key,
            },
            "metadata" => $"metadata {key}",
            _ => $"the step's setting {key}",
        };
        return $"only when {what} is {(op == "equals" ? "" : "not ")}{Value(value)}";
    }

    public static IReadOnlyList<string> Strings(JsonElement e, string name) =>
        e.ValueKind == JsonValueKind.Object && e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Array
            ? v.EnumerateArray().Select(x => x.ValueKind == JsonValueKind.String ? x.GetString()! : x.GetRawText()).ToList()
            : [];

    public static string String(JsonElement e, string name) =>
        e.ValueKind == JsonValueKind.Object && e.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() ?? "" : "";

    public static string And(IReadOnlyList<string> items) => items.Count switch
    {
        0 => "",
        1 => items[0],
        _ => string.Join(", ", items.Take(items.Count - 1)) + " and " + items[^1],
    };

    public static string Dcc(string? dcc) => string.IsNullOrEmpty(dcc) || dcc == "*" ? "any DCC" : Display.DccName(dcc);

    /// <summary>A <c>publish_workflow</c> value in words: “anim”, or "Model → model, every other category → default".</summary>
    public static string Selection(JsonElement value)
    {
        switch (value.ValueKind)
        {
            case JsonValueKind.String:
                return $"“{value.GetString()}”";
            case JsonValueKind.Object:
                var parts = value.EnumerateObject().Where(p => p.Name != "*").Select(p => $"{p.Name} → {Name(p.Value)}").ToList();
                if (value.TryGetProperty("*", out var rest))
                    parts.Add($"every other category → {Name(rest)}");
                else
                    parts.Add("every other category → default");
                return string.Join(", ", parts);
            default:
                return value.ValueKind is JsonValueKind.Undefined or JsonValueKind.Null ? "" : value.GetRawText();
        }

        static string Name(JsonElement e) => e.ValueKind == JsonValueKind.String ? e.GetString()! : e.GetRawText();
    }
}

/// <summary>A problem with a workflow, as a sentence (errors stop it from running).</summary>
public sealed record WorkflowProblemViewModel(string Text, bool IsError)
{
    public static WorkflowProblemViewModel From(WorkflowProblem p) =>
        new((p.IsError ? "Error: " : "Warning: ") + Sentence(p.Message), p.IsError);

    private static string Sentence(string message) =>
        message.Length == 0 ? message : char.ToUpper(message[0], CultureInfo.InvariantCulture) + message[1..] + (message.EndsWith('.') ? "" : ".");
}

/// <summary>One step of a workflow, in list order, said in plain words.</summary>
public sealed class WorkflowStepViewModel
{
    public WorkflowStepViewModel(int number, JsonElement step, string? previous, IEnumerable<WorkflowProblem> problems)
    {
        Number = number;
        Id = WorkflowWording.String(step, "id");
        Plugin = WorkflowWording.String(step, "plugin");
        var kind = WorkflowWording.String(step, "kind");
        Kind = kind.Length > 0 ? kind : "plugin";
        IsExplicitKind = kind.Length > 0;
        if (step.TryGetProperty("after", out var after) && after.ValueKind == JsonValueKind.Array)
        {
            var ids = WorkflowWording.Strings(step, "after");
            IsBranch = true;
            Order = ids.Count == 0
                ? "starts a branch of its own: waits for no other step"
                : $"runs after {WorkflowWording.And(ids)} only, not the step above";
        }
        else
        {
            Order = previous is null ? "runs first" : $"runs after {previous}";
        }
        Condition = step.TryGetProperty("when", out var when) ? WorkflowWording.Condition(when) : "";
        var needs = WorkflowWording.Strings(step, "requires");
        var roles = new List<string>();
        if (needs.Count > 0)
            roles.Add($"needs {WorkflowWording.And(needs)}");
        if (step.TryGetProperty("produces", out var produces) && produces.ValueKind == JsonValueKind.Array)
        {
            var writes = WorkflowWording.Strings(step, "produces");
            roles.Add(writes.Count == 0 ? "writes nothing" : $"writes {WorkflowWording.And(writes)}");
        }
        Roles = string.Join(" · ", roles);
        Settings = step.TryGetProperty("settings", out var settings) && settings.ValueKind == JsonValueKind.Object
            ? "settings " + settings.GetRawText()
            : "";
        Problems = problems.Select(WorkflowProblemViewModel.From).ToList();
    }

    public int Number { get; }
    public string Id { get; }
    public string Plugin { get; }

    /// <summary>validator, extractor, or "plugin" when the file leaves it to the plugin.</summary>
    public string Kind { get; }

    public bool IsExplicitKind { get; }

    /// <summary>"runs first", "runs after ngons", "runs after frame_range only, not the step above".</summary>
    public string Order { get; }

    /// <summary>An <c>after</c> edge in the file: this step is not simply next in line.</summary>
    public bool IsBranch { get; }

    public string Condition { get; }
    public bool HasCondition => Condition.Length > 0;
    public string Roles { get; }
    public bool HasRoles => Roles.Length > 0;
    public string Settings { get; }
    public bool HasSettings => Settings.Length > 0;
    public string PluginText => $"plugin {Plugin}";
    public IReadOnlyList<WorkflowProblemViewModel> Problems { get; }
    public bool HasProblems => Problems.Count > 0;
}

/// <summary>One workflow file (or the built-in default) with its steps and problems.</summary>
public sealed partial class WorkflowCardViewModel : ObservableObject
{
    public WorkflowCardViewModel(WorkflowSummary summary, WorkflowDocument? document, WorkflowCheck? check)
    {
        Name = summary.Name;
        Path = summary.Path;
        var workflow = document?.Workflow ?? default;
        var label = WorkflowWording.String(workflow, "label");
        Title = label.Length > 0 ? label : summary.Label.Length > 0 ? summary.Label : summary.Name;
        Description = WorkflowWording.String(workflow, "description");
        var hash = check?.Hash ?? summary.Hash;
        var bits = new List<string>();
        if (summary.Version is { } v)
            bits.Add($"version {v}");
        bits.Add($"for {WorkflowWording.Dcc(summary.Dcc)}");
        bits.Add(WorkflowWording.ShortHash(hash) is { Length: > 0 } h ? $"hash {h}" : "no hash");
        Subtitle = string.Join("  ·  ", bits);
        var problems = check?.Problems ?? document?.Problems ?? [];
        Problems = problems.Where(p => p.Step.Length == 0).Select(WorkflowProblemViewModel.From).ToList();
        Errors = problems.Count(p => p.IsError);
        Warnings = problems.Count - Errors;
        var steps = new List<WorkflowStepViewModel>();
        if (workflow.ValueKind == JsonValueKind.Object && workflow.TryGetProperty("steps", out var list) && list.ValueKind == JsonValueKind.Array)
        {
            string? previous = null;
            foreach (var step in list.EnumerateArray())
            {
                var id = WorkflowWording.String(step, "id");
                steps.Add(new WorkflowStepViewModel(steps.Count + 1, step, previous, problems.Where(p => p.Step.Length > 0 && p.Step == id)));
                previous = id;
            }
        }
        // A problem naming a step the list could not show still reaches the TD.
        var shown = steps.Select(s => s.Id).ToHashSet();
        Problems = Problems.Concat(problems.Where(p => p.Step.Length > 0 && !shown.Contains(p.Step))
            .Select(p => WorkflowProblemViewModel.From(p with { Message = $"step {p.Step}: {p.Message}" }))).ToList();
        Steps = steps;
    }

    private WorkflowCardViewModel()
    {
        Name = WorkflowWording.DefaultName;
        Title = "Built-in default";
        IsBuiltin = true;
        Description = $"Used where nothing selects a workflow: {WorkflowWording.BuiltinDefault}. It is made from the plugins installed in each DCC.";
        Subtitle = "default  ·  made from the installed plugins";
        Problems = [];
        Steps = [];
        Path = "";
    }

    /// <summary>The engine's own default (the project has no default.json).</summary>
    public static WorkflowCardViewModel Builtin() => new();

    public string Name { get; }
    public string Title { get; }
    public string Subtitle { get; }
    public string Description { get; }
    public bool HasDescription => Description.Length > 0;
    public string Path { get; }
    public bool HasFile => Path.Length > 0;
    public bool IsBuiltin { get; }
    public bool IsDefault => Name == WorkflowWording.DefaultName;
    public int Errors { get; }
    public int Warnings { get; }
    public bool HasErrors => Errors > 0;
    public bool HasWarnings => Errors == 0 && Warnings > 0;
    public bool IsReady => !IsBuiltin && Errors == 0 && Warnings == 0;

    /// <summary>"ready", "1 warning", "1 error: cannot be used"…</summary>
    public string StatusText => IsBuiltin ? "built in"
        : Errors > 0 ? $"{ProjectSettingsDialogViewModel.Plural(Errors, "error")}: publishes using it stop"
        : Warnings > 0 ? ProjectSettingsDialogViewModel.Plural(Warnings, "warning")
        : "ready";

    /// <summary>Problems of the whole workflow (step problems sit under their step).</summary>
    public IReadOnlyList<WorkflowProblemViewModel> Problems { get; }
    public bool HasProblems => Problems.Count > 0;
    public IReadOnlyList<WorkflowStepViewModel> Steps { get; }
    public bool HasSteps => Steps.Count > 0;
    public string StepsText => ProjectSettingsDialogViewModel.Plural(Steps.Count, "step");

    /// <summary>Who selects it (filled by the dialog when known), e.g. "Selected for SH0010".</summary>
    [ObservableProperty]
    private string _usage = "";
}

/// <summary>A workflow the selection can name (a chip in the dialog).</summary>
public sealed partial class WorkflowChoiceViewModel(string name, string text) : ObservableObject
{
    public string Name { get; } = name;
    public string Text { get; } = text;

    [ObservableProperty]
    private bool _isSelected;
}

/// <summary>A category of the selected task and the workflow its publishes use.</summary>
public sealed record CategoryWorkflowRow(string Category, string Workflow, bool IsProblem);

/// <summary>
/// The Publish Workflows view: the project's workflows, each with its steps in order, kinds,
/// plugins, conditions and "after" edges in plain words and the problems a check finds; and
/// which workflow the selected project, subproject, task or category uses, which can be
/// changed or reset to the inherited one. Selection is the <c>publish_workflow</c> metadata
/// key, written like any metadata (one annotation); a category's choice goes into its task's
/// value as <c>{category: workflow}</c>, keeping what the other categories get. Workflow files
/// themselves are edited by TDs, not here.
/// </summary>
public sealed partial class PublishWorkflowsDialogViewModel : DialogViewModel
{
    private readonly string _targetId;
    private readonly string? _taskId;
    private readonly IReadOnlyList<(string Id, string Label)> _categories;
    private JsonElement _own;          // the owner's own publish_workflow value (Undefined: none)
    private JsonElement _inherited;    // what the owner gets without it
    private string? _current;          // the workflow the target uses now (by name), for the chips
    private bool _defaultBuiltin = true;

    /// <param name="kind">project, subproject, task or category.</param>
    /// <param name="taskId">For a category: its task, which holds the value.</param>
    /// <param name="categories">For a task: its live categories, each shown with its workflow.</param>
    public PublishWorkflowsDialogViewModel(IHubApi api, string targetId, string kind, string label, string where,
        string? taskId = null, string? taskLabel = null, IReadOnlyList<(string Id, string Label)>? categories = null) : base(api)
    {
        _targetId = targetId;
        Kind = kind;
        TargetLabel = label;
        Where = where;
        _taskId = taskId;
        TaskLabel = taskLabel ?? "";
        _categories = categories ?? [];
        SelectId = kind == "project" ? null : targetId;
        Loading = LoadAsync();
    }

    public override string Title => "Publish Workflows";

    public override double DialogWidth => 880;

    public override string SubmitText => HasPendingChange ? "Save" : "Close";

    public string Kind { get; }
    public string TargetLabel { get; }
    public string Where { get; }
    public string TaskLabel { get; }
    public bool IsCategory => Kind == "category";

    /// <summary>Set by the host: opens a file or folder in the system's file browser.</summary>
    public Action<string>? Reveal { get; set; }

    public Task Loading { get; private set; }

    /// <summary>The last Check again, so tests can await it.</summary>
    public Task LastCheck { get; private set; } = Task.CompletedTask;

    [ObservableProperty]
    private bool _isLoaded;

    [ObservableProperty]
    private string _directory = "";

    /// <summary>"3 workflows in …/.tik/workflows. Where nothing selects one, publishes use the built-in default."</summary>
    [ObservableProperty]
    private string _summary = "Reading the project's workflows…";

    [ObservableProperty]
    private string _checkedText = "";

    public ObservableCollection<WorkflowCardViewModel> Workflows { get; } = [];

    public ObservableCollection<WorkflowChoiceViewModel> Choices { get; } = [];

    public ObservableCollection<CategoryWorkflowRow> CategoryRows { get; } = [];

    public bool HasCategoryRows => CategoryRows.Count > 0;

    /// <summary>"Publishes in Animation use “anim” (Animation publish)."</summary>
    [ObservableProperty]
    private string _usesText = "";

    /// <summary>Why: "publish_workflow names it for Animation, set on anim." or "Inherited from SH0010."</summary>
    [ObservableProperty]
    private string _reasonText = "";

    /// <summary>The selected workflow cannot run here (its file is missing, or it has errors).</summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasSelectionProblem))]
    private string _selectionProblem = "";

    public bool HasSelectionProblem => SelectionProblem.Length > 0;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasPendingChange))]
    [NotifyPropertyChangedFor(nameof(SubmitText))]
    private WorkflowChoiceViewModel? _pendingChoice;

    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasPendingChange))]
    [NotifyPropertyChangedFor(nameof(SubmitText))]
    private bool _resetPending;

    public bool HasPendingChange => PendingChoice is not null || ResetPending;

    /// <summary>What Save will write, in words.</summary>
    [ObservableProperty]
    private string _pendingText = "";

    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(ResetToInheritedCommand))]
    private bool _canReset;

    /// <summary>Why Reset is off, or what it does.</summary>
    [ObservableProperty]
    private string _resetHint = "";

    public string SelectionTitle => Kind switch
    {
        "project" => "WHICH WORKFLOW THE PROJECT USES",
        "category" => $"WHICH WORKFLOW {TargetLabel.ToUpperInvariant()} PUBLISHES USE",
        _ => $"WHICH WORKFLOW {TargetLabel.ToUpperInvariant()} USES",
    };

    public string ChooseText => Kind == "category"
        ? $"Use for {TargetLabel} (saved on the task {TaskLabel}; its other categories keep theirs):"
        : $"Use for everything in {TargetLabel} (subprojects, tasks and categories below can pick their own):";

    private async Task LoadAsync()
    {
        try
        {
            await LoadWorkflowsAsync();
            await LoadSelectionAsync();
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Error = MainWindowViewModel.Friendly(ex);
        }
        finally
        {
            IsLoaded = true;
        }
    }

    private async Task LoadWorkflowsAsync()
    {
        var list = await Api.WorkflowsAsync();
        _defaultBuiltin = list.DefaultBuiltin;
        Directory = list.Directory;
        var cards = new List<WorkflowCardViewModel>();
        foreach (var summary in list.Workflows)
        {
            var document = await Api.WorkflowAsync(summary.Name);
            var check = await Api.CheckWorkflowAsync(summary.Name);
            cards.Add(new WorkflowCardViewModel(summary, document, check));
        }
        Workflows.Clear();
        foreach (var card in cards)
            Workflows.Add(card);
        if (list.DefaultBuiltin)
            Workflows.Add(WorkflowCardViewModel.Builtin());
        var files = list.Workflows.Count;
        var defaultText = list.DefaultBuiltin
            ? "Where nothing selects a workflow, publishes use the built-in default."
            : "Where nothing selects a workflow, publishes use default.json.";
        Summary = files == 0
            ? $"This project has no workflow files yet, so every publish uses the built-in default: {WorkflowWording.BuiltinDefault}. TDs add workflows as JSON files in {list.Directory} (tik workflow init)."
            : $"{ProjectSettingsDialogViewModel.Plural(files, "workflow file")} in {list.Directory}. {defaultText}";
        var errors = cards.Sum(c => c.Errors);
        var warnings = cards.Sum(c => c.Warnings);
        CheckedText = files == 0 ? "" : errors + warnings == 0
            ? $"Checked {ProjectSettingsDialogViewModel.Plural(files, "workflow")}: no problems."
            : $"Checked {ProjectSettingsDialogViewModel.Plural(files, "workflow")}: {ProjectSettingsDialogViewModel.Plural(errors, "error")}, {ProjectSettingsDialogViewModel.Plural(warnings, "warning")}.";
        Choices.Clear();
        Choices.Add(new WorkflowChoiceViewModel(WorkflowWording.DefaultName, list.DefaultBuiltin ? "default (built in)" : "default"));
        foreach (var card in cards.Where(c => !c.IsDefault))
            Choices.Add(new WorkflowChoiceViewModel(card.Name, card.Name));
    }

    private WorkflowCardViewModel? Card(string name) => Workflows.FirstOrDefault(c => c.Name == name);

    private string Named(string name, bool builtin)
    {
        if (builtin || (name == WorkflowWording.DefaultName && _defaultBuiltin))
            return $"the built-in default ({WorkflowWording.BuiltinDefault})";
        var card = Card(name);
        return card is null || card.Title == name ? $"“{name}”" : $"“{name}” ({card.Title})";
    }

    /// <summary>The owner's publish_workflow: its own value, what it inherits, and from where.</summary>
    private async Task<MetadataItem?> ReadOwnerAsync(string ownerId)
    {
        var resolved = await Api.MetadataAsync(ownerId);
        var item = resolved.Items.FirstOrDefault(i => i.Key == WorkflowWording.Key);
        var own = item is { Overridden: true } && resolved.OwnerId == ownerId;
        _own = own ? item!.Value : default;
        _inherited = item is null ? default : own ? item.Inherited : item.Value;
        return item;
    }

    private static bool Present(JsonElement e) => e.ValueKind is not (JsonValueKind.Undefined or JsonValueKind.Null);

    private async Task LoadSelectionAsync()
    {
        SelectionProblem = "";
        PendingChoice = null;
        ResetPending = false;
        PendingText = "";
        CategoryRows.Clear();
        _current = null;
        if (IsCategory)
            await LoadCategorySelectionAsync();
        else
            await LoadRecordSelectionAsync();
        foreach (var choice in Choices)
            choice.IsSelected = choice.Name == _current;
        foreach (var card in Workflows)
            card.Usage = card.Name == _current || (card.IsBuiltin && _current == WorkflowWording.DefaultName) ? $"Used by {TargetLabel}" : "";
        OnPropertyChanged(nameof(HasCategoryRows));
    }

    private async Task LoadCategorySelectionAsync()
    {
        var item = await ReadOwnerAsync(_taskId!);
        try
        {
            var selection = await Api.SelectedWorkflowAsync(_targetId);
            _current = selection.Name;
            UsesText = $"Publishes in {TargetLabel} use {Named(selection.Name, selection.Builtin)}.";
            if (Card(selection.Name) is { HasErrors: true })
                SelectionProblem = $"“{selection.Name}” has errors, so a publish in {TargetLabel} would stop before anything runs. Fix the file, or pick another workflow.";
        }
        catch (SidecarRpcException ex) when (ex.Type == "WorkflowError" || ex.Code == -32018)
        {
            UsesText = $"Publishes in {TargetLabel} would fail.";
            SelectionProblem = ex.RpcMessage;
        }
        ReasonText = item is null
            ? $"Nothing selects a workflow for {TargetLabel}, on its task or above."
            : Present(_own)
                ? $"{WorkflowWording.Key} on the task {TaskLabel}: {WorkflowWording.Selection(_own)}."
                : $"{WorkflowWording.Key} inherited by {TaskLabel} from {item.Source.Label}: {WorkflowWording.Selection(item.Value)}.";
        var hasOwnEntry = _own.ValueKind == JsonValueKind.Object && OwnKey(_own, TargetLabel) is not null;
        CanReset = hasOwnEntry;
        ResetHint = hasOwnEntry
            ? $"Reset takes {TargetLabel} out of {TaskLabel}'s choice; it follows the task's other categories again."
            : _own.ValueKind == JsonValueKind.String
                ? $"{TaskLabel} picks one workflow for all its categories. Pick one here to give {TargetLabel} its own."
                : $"{TargetLabel} has no choice of its own: it follows {TaskLabel} and above.";
    }

    private async Task LoadRecordSelectionAsync()
    {
        var item = await ReadOwnerAsync(_targetId);
        var value = item?.Value ?? default;
        var here = Kind == "project" ? "Publishes in this project" : $"Publishes under {TargetLabel}";
        if (!Present(value))
        {
            _current = WorkflowWording.DefaultName;
            UsesText = $"{here} use {Named(WorkflowWording.DefaultName, false)}.";
            ReasonText = Kind == "project" ? "Nothing selects a workflow on the project." : $"Nothing selects a workflow on {TargetLabel} or above.";
        }
        else if (value.ValueKind == JsonValueKind.String)
        {
            _current = value.GetString();
            UsesText = $"{here} use {Named(_current!, false)}.";
            if (_current != WorkflowWording.DefaultName && Card(_current!) is null)
                SelectionProblem = $"No workflow file is named “{_current}”, so publishes here would fail. Add {_current}.json, or pick another workflow.";
            else if (Card(_current!) is { HasErrors: true })
                SelectionProblem = $"“{_current}” has errors, so publishes here would stop before anything runs.";
        }
        else
        {
            UsesText = $"{here} pick a workflow by category: {WorkflowWording.Selection(value)}.";
        }
        if (Present(value))
        {
            ReasonText = Present(_own)
                ? Present(_inherited) && item!.InheritedFrom is not null
                    ? $"Set here ({WorkflowWording.Key}); it overrides {WorkflowWording.Selection(_inherited)} from {item.InheritedFrom.Label}."
                    : $"Set here ({WorkflowWording.Key})."
                : $"Inherited from {item!.Source.Label} ({WorkflowWording.Key}).";
        }
        CanReset = Present(_own);
        ResetHint = CanReset
            ? Present(_inherited) ? $"Reset goes back to {WorkflowWording.Selection(_inherited)} from above." : "Reset removes the choice; publishes use the default again."
            : $"{(Kind == "project" ? "The project" : TargetLabel)} has no choice of its own.";
        foreach (var (id, label) in _categories)
        {
            try
            {
                var selection = await Api.SelectedWorkflowAsync(id);
                CategoryRows.Add(new CategoryWorkflowRow(label, selection.Builtin ? "default (built in)" : selection.Name, Card(selection.Name) is { HasErrors: true }));
            }
            catch (SidecarRpcException ex) when (ex.Type == "WorkflowError" || ex.Code == -32018)
            {
                CategoryRows.Add(new CategoryWorkflowRow(label, ex.RpcMessage, true));
            }
        }
    }

    /// <summary>The key of <paramref name="category"/> in a by-category value: exact, then ignoring case (the engine's match).</summary>
    private static string? OwnKey(JsonElement map, string category)
    {
        var names = map.EnumerateObject().Select(p => p.Name).ToList();
        return names.FirstOrDefault(n => n == category)
            ?? names.FirstOrDefault(n => string.Equals(n, category, StringComparison.OrdinalIgnoreCase));
    }

    [RelayCommand]
    private void Choose(WorkflowChoiceViewModel? choice)
    {
        if (choice is null)
            return;
        ResetPending = false;
        foreach (var c in Choices)
            c.IsSelected = c == choice;
        PendingChoice = AlreadyOwn(choice.Name) ? null : choice;
        PendingText = PendingChoice is null ? "" : Kind == "category"
            ? $"Save writes {WorkflowWording.Key} on {TaskLabel}: {WorkflowWording.Selection(CategoryValue(choice.Name))}."
            : $"Save sets {WorkflowWording.Key} on {(Kind == "project" ? "the project" : TargetLabel)} to “{choice.Name}”.";
    }

    /// <summary>The record (a category: its entry in the task's value) already names <paramref name="name"/> itself.</summary>
    private bool AlreadyOwn(string name)
    {
        if (!IsCategory)
            return _own.ValueKind == JsonValueKind.String && _own.GetString() == name;
        return _own.ValueKind == JsonValueKind.Object && OwnKey(_own, TargetLabel) is { } key
            && _own.GetProperty(key) is { ValueKind: JsonValueKind.String } v && v.GetString() == name;
    }

    private bool CanResetToInherited() => CanReset;

    [RelayCommand(CanExecute = nameof(CanResetToInherited))]
    private void ResetToInherited()
    {
        PendingChoice = null;
        ResetPending = true;
        foreach (var c in Choices)
            c.IsSelected = false;
        PendingText = IsCategory
            ? $"Save takes {TargetLabel} out of {TaskLabel}'s {WorkflowWording.Key}; it follows the other categories again."
            : $"Save removes {(Kind == "project" ? "the project" : TargetLabel)}'s own {WorkflowWording.Key}; it inherits again.";
    }

    /// <summary>The task's value with <paramref name="name"/> for this category, keeping the other categories' choices.</summary>
    private JsonElement CategoryValue(string? name)
    {
        var map = new JsonObject();
        var basis = Present(_own) ? _own : _inherited;
        if (basis.ValueKind == JsonValueKind.Object)
        {
            foreach (var p in basis.EnumerateObject())
                map[p.Name] = JsonNode.Parse(p.Value.GetRawText());
        }
        else if (basis.ValueKind == JsonValueKind.String)
        {
            map["*"] = basis.GetString();
        }
        if (OwnKey(JsonSerializer.SerializeToElement(map), TargetLabel) is { } key)
            map.Remove(key);
        if (name is not null)
            map[TargetLabel] = name;
        return JsonSerializer.SerializeToElement(map);
    }

    /// <summary>The by-category value without this category gives nothing the task would not inherit anyway.</summary>
    private bool SameAsInherited(JsonElement value)
    {
        if (value.ValueKind == JsonValueKind.Object && !value.EnumerateObject().Any())
            return true;
        if (!Present(_inherited))
            return false;
        if (_inherited.ValueKind == JsonValueKind.String)
        {
            var only = value.EnumerateObject().ToList();
            return only.Count == 1 && only[0].Name == "*" && only[0].Value.ValueKind == JsonValueKind.String
                && only[0].Value.GetString() == _inherited.GetString();
        }
        return JsonNode.DeepEquals(JsonNode.Parse(value.GetRawText()), JsonNode.Parse(_inherited.GetRawText()));
    }

    /// <summary>Read the files and the selection again (a TD may have just fixed a file).</summary>
    [RelayCommand]
    private Task CheckAgain() => LastCheck = CheckAgainAsync();

    private async Task CheckAgainAsync()
    {
        Error = "";
        IsBusy = true;
        try
        {
            await LoadWorkflowsAsync();
            await LoadSelectionAsync();
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Error = MainWindowViewModel.Friendly(ex);
        }
        finally
        {
            IsBusy = false;
        }
    }

    [RelayCommand]
    private void RevealFile(WorkflowCardViewModel? card)
    {
        if (card is { HasFile: true })
            Reveal?.Invoke(card.Path);
    }

    [RelayCommand]
    private void RevealFolder()
    {
        if (Directory.Length > 0)
            Reveal?.Invoke(System.IO.Directory.Exists(Directory) ? Directory : System.IO.Path.GetDirectoryName(Directory) ?? Directory);
    }

    protected override string? Validate() => IsLoaded ? null : "Still reading the workflows…";

    protected override async Task ApplyAsync()
    {
        if (!HasPendingChange)
        {
            Done = "";
            return;
        }
        if (IsCategory)
        {
            var value = CategoryValue(ResetPending ? null : PendingChoice!.Name);
            if (ResetPending && SameAsInherited(value))
                await Api.UnsetMetadataAsync(_taskId!, WorkflowWording.Key);
            else
                await Api.SetMetadataValueAsync(_taskId!, WorkflowWording.Key, value);
            Done = ResetPending
                ? $"Publish workflow of {TargetLabel} reset: it follows {TaskLabel} again"
                : $"Publish workflow of {TargetLabel}: {PendingChoice!.Name}";
        }
        else if (ResetPending)
        {
            await Api.UnsetMetadataAsync(_targetId, WorkflowWording.Key);
            Done = $"Publish workflow of {TargetLabel} reset: it inherits again";
        }
        else
        {
            await Api.SetMetadataValueAsync(_targetId, WorkflowWording.Key, PendingChoice!.Name);
            Done = $"Publish workflow of {TargetLabel}: {PendingChoice.Name}";
        }
    }
}

/// <summary>One step a publish version's workflow ran, with the plugin version it pinned.</summary>
public sealed record ProvenanceStepViewModel(string Id, string Kind, string Plugin, string Version, string Sha, string State, bool Cached)
{
    public string PluginText => Version.Length > 0 ? $"{Plugin} {Version}" : Plugin;

    public string StateText => (State, Cached) switch
    {
        (_, true) => "reused",
        ("ok", _) => "ran",
        ("warning", _) => "warning",
        ("failed", _) => "failed, ignored",
        ("skipped", _) => "skipped",
        ("blocked", _) => "did not run",
        _ => State,
    };

    public bool IsWarning => State is "warning" or "failed";
    public bool IsSkipped => State is "skipped" or "blocked";
    public string Tip => Sha.Length > 0 ? $"{Kind} {Plugin}, version {Version}, source sha256 {Sha}" : $"{Kind} {Plugin}";
}

/// <summary>
/// The workflow a publish version recorded (its body's <c>workflow</c>): name, version, short
/// hash and every step with its plugin version and what it did. Null when it has none.
/// </summary>
public sealed class PublishProvenanceViewModel
{
    private PublishProvenanceViewModel(JsonElement w)
    {
        Name = WorkflowWording.String(w, "name");
        Version = w.TryGetProperty("version", out var v) && v.ValueKind == JsonValueKind.Number ? v.GetInt32() : (int?)null;
        Hash = WorkflowWording.String(w, "hash");
        Builtin = w.TryGetProperty("builtin", out var b) && b.ValueKind == JsonValueKind.True;
        var steps = new List<ProvenanceStepViewModel>();
        if (w.TryGetProperty("steps", out var list) && list.ValueKind == JsonValueKind.Array)
        {
            foreach (var s in list.EnumerateArray())
            {
                var sha = WorkflowWording.String(s, "sha256");
                steps.Add(new ProvenanceStepViewModel(
                    WorkflowWording.String(s, "id"), WorkflowWording.String(s, "kind"), WorkflowWording.String(s, "plugin"),
                    WorkflowWording.String(s, "version"), sha.Length > 12 ? sha[..12] : sha, WorkflowWording.String(s, "state"),
                    s.TryGetProperty("cached", out var c) && c.ValueKind == JsonValueKind.True));
            }
        }
        Steps = steps;
    }

    public static PublishProvenanceViewModel? From(RecordDto record) =>
        record.Body.ValueKind == JsonValueKind.Object && record.Body.TryGetProperty("workflow", out var w) && w.ValueKind == JsonValueKind.Object
            ? new PublishProvenanceViewModel(w)
            : null;

    public string Name { get; }
    public int? Version { get; }
    public string Hash { get; }
    public bool Builtin { get; }
    public string ShortHash => WorkflowWording.ShortHash(Hash);

    /// <summary>"anim  ·  version 3  ·  18f1d62d440b" (or "built-in default").</summary>
    public string Title => Builtin ? "Built-in default" : Name;

    public string Subtitle => string.Join("  ·  ", new[]
    {
        Builtin ? "made from the installed plugins" : "",
        Version is { } v ? $"version {v}" : "",
        ShortHash.Length > 0 ? $"hash {ShortHash}" : "",
    }.Where(s => s.Length > 0));

    public IReadOnlyList<ProvenanceStepViewModel> Steps { get; }
}
