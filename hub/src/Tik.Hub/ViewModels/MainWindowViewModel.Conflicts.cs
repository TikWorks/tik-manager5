using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Tik.Hub.Rpc;

namespace Tik.Hub.ViewModels;

/// <summary>
/// Conflicts: a field two people changed at the same time without seeing each other's change
/// (docs/decisions/0003). The engine keeps both values and shows one; the hub badges the record
/// (tree row, work, work version, publish version), says what happened in its tooltip and a
/// banner, and Resolve Conflict… lets someone keep one value: an ordinary edit that supersedes
/// both, so the badge goes away for everyone.
/// </summary>
public sealed partial class MainWindowViewModel
{
    /// <summary>Record id to its conflicts, from the last <c>conflicts.list</c> of the project.</summary>
    private Dictionary<string, List<Conflict>> _conflicts = [];

    private int _nextConflict;

    /// <summary>Every conflict in the project, as of the last tree load.</summary>
    public IReadOnlyList<Conflict> ProjectConflicts { get; private set; } = [];

    /// <summary>"2 conflicts need a decision" under the tree; empty when there are none.</summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(HasConflicts))]
    private string _conflictSummary = "";

    public bool HasConflicts => ConflictSummary.Length > 0;

    [ObservableProperty]
    private string _conflictSummaryTip = "";

    private async Task LoadConflictsAsync()
    {
        IReadOnlyList<Conflict> found;
        try
        {
            found = await _api.ConflictsAsync();
        }
        catch (SidecarException)
        {
            found = []; // the badges still show from the records' conflict flags
        }
        ProjectConflicts = found;
        _conflicts = found.GroupBy(c => c.TargetId).ToDictionary(g => g.Key, g => g.ToList());
        ConflictSummary = found.Count switch
        {
            0 => "",
            1 => "1 conflict needs a decision",
            var n => $"{n} conflicts need a decision",
        };
        ConflictSummaryTip = found.Count == 0
            ? ""
            : string.Join("\n", found.Select(c => $"{string.Join(" › ", c.Path.Skip(1))}: {c.Text}"))
              + "\n\nClick to go to the next one.";
    }

    /// <summary>A record's conflict lines (its flags, worded by <c>conflicts.list</c> when known).</summary>
    private string ConflictsOf(string id, IEnumerable<string>? fields) =>
        ConflictWording.Describe(fields, _conflicts.GetValueOrDefault(id));

    /// <summary>A conflicted record's menu starts with Resolve Conflict….</summary>
    private IReadOnlyList<TreeMenuEntry> WithResolve(bool conflicted, object target, IReadOnlyList<TreeMenuEntry> menu) =>
        conflicted ? [new("Resolve Conflict…", ResolveConflictCommand, target), TreeMenuEntry.Separator, .. menu] : menu;

    private static string Quoted(string label) => $"“{label}”";

    /// <summary>
    /// Open Resolve Conflict for a tree item, work, work version, publish version or a
    /// <see cref="Conflict"/> (the selected tree item when null). The conflicts are read again
    /// first: someone may have settled them meanwhile.
    /// </summary>
    [RelayCommand]
    private async Task ResolveConflict(object? target)
    {
        target ??= SelectedTreeItem;
        string id, what;
        Func<DialogViewModel, Task>? after = null;
        switch (target)
        {
            case TreeItemViewModel item:
                (id, what) = (item.Id, $"the {item.Kind} {Quoted(item.Label)}");
                break;
            case WorkViewModel work:
                (id, what) = (work.Id, $"the work {Quoted(work.Label)}");
                after = _ => ReloadWorksAsync(work.Id);
                break;
            case WorkVersionViewModel version:
            {
                (id, what) = (version.Id, $"work version {Named(version.NumberText)}");
                var workId = SelectedWork?.Id;
                after = _ => ReloadWorksAsync(workId, version.Id);
                break;
            }
            case PublishVersionViewModel version:
                (id, what) = (version.Id, $"publish version {version.NumberText} of {SelectedWork?.Label}");
                after = _ => ReloadPublishAsync(version.Id);
                break;
            case Conflict conflict:
                (id, what) = (conflict.TargetId, $"the {conflict.Kind.Replace('_', ' ')} {Quoted(conflict.Label)}");
                after = _ => ReloadWorksAsync();
                break;
            default:
                return;
        }
        Error = "";
        IReadOnlyList<Conflict> conflicts;
        try
        {
            conflicts = await _api.ConflictsAsync(id);
        }
        catch (SidecarException ex)
        {
            Error = Friendly(ex);
            return;
        }
        if (conflicts.Count == 0)
        {
            Status = $"Nothing to resolve on {what}: someone settled it already";
            await ReloadWorksAsync();
            return;
        }
        var dialog = new ResolveConflictDialogViewModel(_api, what, conflicts);
        if (after is null)
            OpenDialog(dialog);
        else
            OpenWorkDialog(dialog, after);
    }

    /// <summary>The conflict summary under the tree: go to the next conflicted record.</summary>
    [RelayCommand]
    private async Task ShowNextConflict()
    {
        if (ProjectConflicts.Count == 0)
            return;
        var conflict = ProjectConflicts[_nextConflict++ % ProjectConflicts.Count];
        Error = "";
        if (!await RevealConflictAsync(conflict))
            await ResolveConflict(conflict); // not shown anywhere (deleted, or the project itself): ask right away
    }

    /// <summary>Select the conflicted record where it is shown. False when it is not shown.</summary>
    private async Task<bool> RevealConflictAsync(Conflict conflict)
    {
        if (conflict.Deleted && !ShowDeleted)
            return false;
        switch (conflict.Kind)
        {
            case "subproject" or "task" or "category":
                if (!_tree.Items.TryGetValue(conflict.TargetId, out var item) || !IsShown(item))
                    return false;
                IsSearchActive = false;
                SelectedTreeItem = item;
                await LastLoad;
                return true;
            case "work":
                return _tree.CategoryOfWork.ContainsKey(conflict.TargetId) && await RevealWorkAsync(conflict.TargetId);
            case "work_version" when conflict.ParentId is { } workId:
                return _tree.CategoryOfWork.ContainsKey(workId) && await RevealWorkAsync(workId, conflict.TargetId);
            case "publish_version" when conflict.ParentId is { } publishId:
            {
                var workId = _nodes.FirstOrDefault(n => n.Id == publishId)?.ParentId;
                if (workId is null || !_tree.CategoryOfWork.ContainsKey(workId) || !await RevealWorkAsync(workId))
                    return false;
                SelectedTab = 1;
                SelectedPublishVersion = PublishVersions.FirstOrDefault(p => p.Id == conflict.TargetId) ?? SelectedPublishVersion;
                return true;
            }
            default:
                return false;
        }
    }
}
