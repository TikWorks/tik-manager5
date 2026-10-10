using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace Tik.Hub.ViewModels;

/// <summary>
/// Production trackers (docs/decisions/0005, 0008): Project Settings links the project to
/// Kitsu, ftrack or Flow, Sync with &lt;tracker&gt; previews and applies a pull, and tree rows linked
/// to a tracker entity carry a badge. Whether the project is linked comes from the project node of the tree, so no extra
/// round trip is needed.
/// </summary>
public sealed partial class MainWindowViewModel
{
    /// <summary>"Kitsu", "ftrack" or "Flow" when the project is linked to a tracker, else "".</summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsTrackerLinked))]
    [NotifyPropertyChangedFor(nameof(SyncTrackerText))]
    [NotifyCanExecuteChangedFor(nameof(SyncTrackerCommand))]
    private string _trackerLabel = "";

    public bool IsTrackerLinked => TrackerLabel.Length > 0;

    public string SyncTrackerText => $"Sync with {(IsTrackerLinked ? TrackerLabel : "Kitsu")}";

    /// <summary>The linked tracker's sidecar name ("kitsu", "ftrack", "flow").</summary>
    private string _trackerName = "kitsu";

    private void UpdateTrackerLink()
    {
        var project = _nodes.FirstOrDefault(n => n.Id == _projectId);
        _trackerName = project?.Trackers is { Count: > 0 } named ? named[0].Tracker : "kitsu";
        TrackerLabel = project?.Trackers is { Count: > 0 } links ? links[0].Label : "";
        ProjectSettingsCommand.NotifyCanExecuteChanged();
    }

    private bool CanOpenProjectSettings() => IsProjectOpen;

    [RelayCommand(CanExecute = nameof(CanOpenProjectSettings))]
    private void ProjectSettings() =>
        OpenDialog(new ProjectSettingsDialogViewModel(_api, ProjectName) { OpenWorkflows = () => PublishWorkflows(ProjectItem) });

    // Publish workflows (docs/decisions/0006) -------------------------------------------------
    // Project Settings, the project's right-click menu and every subproject, task and category
    // open one view: the workflows in plain words, and which one the item's publishes use.

    private bool CanShowWorkflows(TreeItemViewModel? item) => IsProjectOpen && (item ?? SelectedTreeItem ?? ProjectItem) is not { IsDimmed: true };

    [RelayCommand(CanExecute = nameof(CanShowWorkflows))]
    private void PublishWorkflows(TreeItemViewModel? item)
    {
        item ??= SelectedTreeItem ?? ProjectItem;
        if (_projectId is null || item is { IsDimmed: true })
            return;
        PublishWorkflowsDialogViewModel dialog;
        if (item is null || item.IsProject)
        {
            dialog = new PublishWorkflowsDialogViewModel(_api, _projectId, "project", ProjectName, "");
        }
        else if (item.IsCategory && item.Parent is { } task)
        {
            dialog = new PublishWorkflowsDialogViewModel(_api, item.Id, "category", item.Label, item.Breadcrumb, task.Id, task.Label);
        }
        else
        {
            var categories = item.IsTask
                ? _nodes.Where(n => n.ParentId == item.Id && n.Kind == "category" && !n.Deleted).Select(n => (n.Id, n.Label)).ToList()
                : [];
            dialog = new PublishWorkflowsDialogViewModel(_api, item.Id, item.Kind, item.Label, item.Breadcrumb, categories: categories);
        }
        dialog.Reveal = Reveal;
        OpenDialog(dialog);
    }

    [RelayCommand(CanExecute = nameof(IsTrackerLinked))]
    private void SyncTracker()
    {
        if (IsTrackerLinked)
            OpenDialog(new TrackerSyncDialogViewModel(_api, TrackerLabel, _trackerName));
    }
}
