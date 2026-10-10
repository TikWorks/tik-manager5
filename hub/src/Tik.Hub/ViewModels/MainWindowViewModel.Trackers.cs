using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;

namespace Tik.Hub.ViewModels;

/// <summary>
/// Production trackers (docs/decisions/0005): Project Settings links the project to Kitsu,
/// Sync with Kitsu previews and applies a pull, and tree rows linked to a Kitsu entity carry a
/// badge. Whether the project is linked comes from the project node of the tree, so no extra
/// round trip is needed.
/// </summary>
public sealed partial class MainWindowViewModel
{
    /// <summary>"Kitsu" when the project is linked to a tracker, else "".</summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsTrackerLinked))]
    [NotifyPropertyChangedFor(nameof(SyncTrackerText))]
    [NotifyCanExecuteChangedFor(nameof(SyncTrackerCommand))]
    private string _trackerLabel = "";

    public bool IsTrackerLinked => TrackerLabel.Length > 0;

    public string SyncTrackerText => $"Sync with {(IsTrackerLinked ? TrackerLabel : "Kitsu")}";

    private void UpdateTrackerLink()
    {
        var project = _nodes.FirstOrDefault(n => n.Id == _projectId);
        TrackerLabel = project?.Trackers is { Count: > 0 } links ? links[0].Label : "";
        ProjectSettingsCommand.NotifyCanExecuteChanged();
    }

    private bool CanOpenProjectSettings() => IsProjectOpen;

    [RelayCommand(CanExecute = nameof(CanOpenProjectSettings))]
    private void ProjectSettings() => OpenDialog(new ProjectSettingsDialogViewModel(_api, ProjectName));

    [RelayCommand(CanExecute = nameof(IsTrackerLinked))]
    private void SyncTracker()
    {
        if (IsTrackerLinked)
            OpenDialog(new TrackerSyncDialogViewModel(_api, TrackerLabel));
    }
}
