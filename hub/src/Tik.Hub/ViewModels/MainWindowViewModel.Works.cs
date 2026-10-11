using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Tik.Hub.Rpc;

namespace Tik.Hub.ViewModels;

/// <summary>
/// Editing below a category, in TM4's shape: right-click a work for New Work from File,
/// Rename, Delete / Restore, Open Folder and Copy Path; a work version for Edit Notes and
/// Delete / Restore; a publish version for Set Live, Promote, Edit Notes and Delete /
/// Restore. Every change but New Work from File is an annotation the engine writes; no file
/// is moved or deleted. After each change the lists reload and keep a sensible selection.
/// </summary>
public sealed partial class MainWindowViewModel
{
    /// <summary>The category whose works are listed (null when none is).</summary>
    [ObservableProperty]
    [NotifyCanExecuteChangedFor(nameof(NewWorkFromFileCommand))]
    [NotifyCanExecuteChangedFor(nameof(SaveNewWorkCommand))]
    private TreeItemViewModel? _currentCategory;

    /// <summary>Set by the view: shows a file picker, returns the chosen path or null.</summary>
    public Func<Task<string?>>? PickFile { get; set; }

    /// <summary>Set by the view: puts text on the clipboard.</summary>
    public Func<string, Task>? CopyText { get; set; }

    /// <summary>The last text Copy Path put on the clipboard.</summary>
    public string LastCopied { get; private set; } = "";

    partial void OnSelectedWorkVersionChanged(WorkVersionViewModel? value) => NotifyWorkCommands();

    partial void OnSelectedPublishVersionChanged(PublishVersionViewModel? value) => NotifyWorkCommands();

    private void NotifyWorkCommands()
    {
        NewWorkFromFileCommand.NotifyCanExecuteChanged();
        RenameWorkCommand.NotifyCanExecuteChanged();
        DeleteWorkCommand.NotifyCanExecuteChanged();
        RestoreWorkCommand.NotifyCanExecuteChanged();
        EditWorkVersionNotesCommand.NotifyCanExecuteChanged();
        DeleteWorkVersionCommand.NotifyCanExecuteChanged();
        RestoreWorkVersionCommand.NotifyCanExecuteChanged();
        SetLiveCommand.NotifyCanExecuteChanged();
        PromoteCommand.NotifyCanExecuteChanged();
        EditPublishVersionNotesCommand.NotifyCanExecuteChanged();
        DeletePublishVersionCommand.NotifyCanExecuteChanged();
        RestorePublishVersionCommand.NotifyCanExecuteChanged();
        IngestVersionCommand.NotifyCanExecuteChanged();
        ImportPublishCommand.NotifyCanExecuteChanged();
        ReferencePublishCommand.NotifyCanExecuteChanged();
        OnPropertyChanged(nameof(IsSelectedWorkVersionDeleted));
        OnPropertyChanged(nameof(IsSelectedPublishVersionDeleted));
    }

    public bool IsSelectedWorkVersionDeleted => SelectedWorkVersion is { IsDeleted: true };

    public bool IsSelectedPublishVersionDeleted => SelectedPublishVersion is { IsDeleted: true };

    /// <summary>Every work of the current category, deleted ones too (they still own their folders).</summary>
    private List<WorkViewModel> AllWorksOfCategory() => CurrentCategory is null
        ? []
        : _nodes.Where(n => n.ParentId == CurrentCategory.Id && n.Kind == "work").Select(n => new WorkViewModel(n)).ToList();

    private void OpenWorkDialog(DialogViewModel dialog, Func<DialogViewModel, Task> after)
    {
        dialog.AfterApplied = after;
        OpenDialog(dialog);
    }

    /// <summary>Reload the tree and the category's lists, selecting what was asked (or keeping the selection).</summary>
    public async Task ReloadWorksAsync(string? workId = null, string? workVersionId = null, string? publishVersionId = null)
    {
        await ReloadTreeAsync();
        if (SelectedTreeItem is { IsCategory: true } category)
            await LoadCategoryAsync(category, workId, workVersionId, publishVersionId);
        else
            ShowSelection(SelectedTreeItem);
    }

    // Works --------------------------------------------------------------------------------
    private bool CanNewWorkFromFile(string? path) => IsProjectOpen && CurrentCategory is { IsDimmed: false };

    /// <summary>TM4's New Work from File: <paramref name="path"/> pre-fills the file (a drop, say).</summary>
    [RelayCommand(CanExecute = nameof(CanNewWorkFromFile))]
    private void NewWorkFromFile(string? path)
    {
        var category = CurrentCategory;
        if (category is null || category.Parent is null)
            return;
        var dialog = new WorkFromFileDialogViewModel(_api, category.Id, category.Parent.Node.Name, category.Node.Name,
            category.Breadcrumb, AllWorksOfCategory(), path) { PickFile = PickFile };
        OpenWorkDialog(dialog, d =>
        {
            SelectedTab = 0;
            return ReloadWorksAsync(d.SelectWorkId, d.SelectVersionId);
        });
    }

    private bool CanChangeWork(WorkViewModel? work) => (work ?? SelectedWork) is { IsDeleted: false } && CurrentCategory is { IsDimmed: false };

    private bool CanRestoreWork(WorkViewModel? work) => (work ?? SelectedWork) is { IsDeleted: true };

    [RelayCommand(CanExecute = nameof(CanChangeWork))]
    private void RenameWork(WorkViewModel? work)
    {
        work ??= SelectedWork;
        if (work is null || CurrentCategory is null)
            return;
        var siblings = AllWorksOfCategory()
            .Where(w => !w.IsDeleted && w.Id != work.Id && NameRules.Same(w.Dcc, work.Dcc))
            .Select(w => w.Label).ToList();
        OpenWorkDialog(new RenameWorkDialogViewModel(_api, work, CurrentCategory.Breadcrumb, siblings),
            d => ReloadWorksAsync(work.Id));
    }

    [RelayCommand(CanExecute = nameof(CanChangeWork))]
    private async Task DeleteWork(WorkViewModel? work)
    {
        work ??= SelectedWork;
        if (work is null)
            return;
        // Counted from the sidecar, not the lists on screen: those may still be loading.
        var parts = new List<string>();
        try
        {
            var live = (await _api.WorkVersionsAsync(work.Id)).Count;
            parts.Add(live == 1 ? "its 1 work version" : $"its {live} work versions");
            var published = (await _api.PublishVersionsAsync(work.Id)).PublishVersions.Count;
            if (published > 0)
                parts.Add(published == 1 ? "its publish (1 publish version)" : $"its publish ({published} publish versions)");
        }
        catch (Exception)
        {
            parts.Clear(); // the confirmation still opens; it just says less
        }
        var consequence = parts.Count == 0
            ? "The work disappears from the works list."
            : $"The work disappears from the works list with {string.Join(" and ", parts)}.";
        var label = work.Label;
        OpenWorkDialog(new ConfirmDialogViewModel(_api, "Delete Work", $"Delete the work “{label}”?", consequence,
                "No files are deleted from disk. Turn on Show deleted to restore it.", "Delete", danger: true,
                api => api.DeleteWorkAsync(work.Id), $"Deleted work {label} (no files were removed)"),
            d => ReloadWorksAsync(ShowDeleted ? work.Id : null));
    }

    [RelayCommand(CanExecute = nameof(CanRestoreWork))]
    private Task RestoreWork(WorkViewModel? work) =>
        RunEdit(work ?? SelectedWork, w => _api.RestoreWorkAsync(w.Id), w => $"Restored work {w.Label}", w => ReloadWorksAsync(w.Id));

    /// <summary>The folder of a work's scenes (where its work versions are).</summary>
    private async Task<string?> WorkFolderAsync(WorkViewModel work)
    {
        var path = work == SelectedWork ? WorkVersions.Select(v => v.AbsPath).FirstOrDefault(p => p is not null) : null;
        if (path is null)
        {
            var versions = await _api.WorkVersionsAsync(work.Id, includeDeleted: true);
            path = versions.Select(v => v.AbsPath).FirstOrDefault(p => p is not null);
        }
        return path is null ? null : Path.GetDirectoryName(path);
    }

    [RelayCommand]
    private async Task OpenWorkFolder(WorkViewModel? work)
    {
        work ??= SelectedWork;
        if (work is null)
            return;
        var folder = await WorkFolderAsync(work);
        if (folder is null)
            Error = $"{work.Label} has no work versions yet, so it has no folder.";
        else
            Reveal(folder);
    }

    [RelayCommand]
    private async Task CopyWorkPath(WorkViewModel? work)
    {
        work ??= SelectedWork;
        if (work is not null)
            await Copy(await WorkFolderAsync(work), $"the folder of {work.Label}");
    }

    // Work versions ------------------------------------------------------------------------
    private bool CanChangeWorkVersion(WorkVersionViewModel? version) =>
        (version ?? SelectedWorkVersion) is { IsDeleted: false } && SelectedWork is { IsDeleted: false };

    private bool CanRestoreWorkVersion(WorkVersionViewModel? version) =>
        (version ?? SelectedWorkVersion) is { IsDeleted: true } && SelectedWork is { IsDeleted: false };

    private string Named(string number) => SelectedWork is null ? number : $"{SelectedWork.Label} {number}";

    [RelayCommand(CanExecute = nameof(CanChangeWorkVersion))]
    private async Task EditWorkVersionNotes(WorkVersionViewModel? version)
    {
        version ??= SelectedWorkVersion;
        if (version is null)
            return;
        var dialog = new NotesDialogViewModel(_api, version.Id, Named(version.NumberText), version.Notes);
        var workId = SelectedWork?.Id;
        OpenWorkDialog(dialog, d => ReloadWorksAsync(workId, version.Id));
        await dialog.LoadAsync();
    }

    [RelayCommand(CanExecute = nameof(CanChangeWorkVersion))]
    private void DeleteWorkVersion(WorkVersionViewModel? version)
    {
        version ??= SelectedWorkVersion;
        if (version is null)
            return;
        var what = Named(version.NumberText);
        var consequence = version.Published
            ? "It leaves the versions list. Its publish versions stay as they are."
            : "It leaves the versions list.";
        // Select the next older version (or the newest left) afterwards, unless deleted ones show.
        var index = WorkVersions.IndexOf(version);
        var older = WorkVersions.Skip(index + 1).FirstOrDefault(v => !v.IsDeleted);
        var next = ShowDeleted ? version : older ?? WorkVersions.FirstOrDefault(v => v != version && !v.IsDeleted);
        var workId = SelectedWork?.Id;
        OpenWorkDialog(new ConfirmDialogViewModel(_api, "Delete Work Version", $"Delete {what}?", consequence,
                "The scene file stays on disk. Turn on Show deleted to restore it.", "Delete", danger: true,
                api => api.DeleteWorkVersionAsync(version.Id), $"Deleted {what} (the file stays on disk)"),
            d => ReloadWorksAsync(workId, next?.Id));
    }

    [RelayCommand(CanExecute = nameof(CanRestoreWorkVersion))]
    private Task RestoreWorkVersion(WorkVersionViewModel? version)
    {
        var workId = SelectedWork?.Id;
        return RunEdit(version ?? SelectedWorkVersion, v => _api.RestoreWorkVersionAsync(v.Id), v => $"Restored {Named(v.NumberText)}",
            v => ReloadWorksAsync(workId, v.Id));
    }

    [RelayCommand]
    private Task CopyWorkVersionPath(WorkVersionViewModel? version)
    {
        version ??= SelectedWorkVersion;
        return version is null ? Task.CompletedTask : Copy(version.AbsPath, $"the scene path of {Named(version.NumberText)}");
    }

    // Publish versions ---------------------------------------------------------------------
    private bool CanChangePublishVersion(PublishVersionViewModel? version) =>
        (version ?? SelectedPublishVersion) is { IsDeleted: false } && SelectedWork is { IsDeleted: false };

    private bool CanSetLive(PublishVersionViewModel? version) =>
        CanChangePublishVersion(version) && (version ?? SelectedPublishVersion) is { IsLive: false };

    private bool CanPromote(PublishVersionViewModel? version) =>
        CanChangePublishVersion(version) && (version ?? SelectedPublishVersion) is { IsPromoted: false };

    private bool CanRestorePublishVersion(PublishVersionViewModel? version) =>
        (version ?? SelectedPublishVersion) is { IsDeleted: true } && SelectedWork is { IsDeleted: false };

    private Task ReloadPublishAsync(string? publishVersionId)
    {
        SelectedTab = 1;
        return ReloadWorksAsync(SelectedWork?.Id, null, publishVersionId);
    }

    /// <summary>TM4's Set Live: consumers resolving "live" get this publish version.</summary>
    [RelayCommand(CanExecute = nameof(CanSetLive))]
    private Task SetLive(PublishVersionViewModel? version) =>
        RunEdit(version ?? SelectedPublishVersion, p => _api.SetLiveAsync(p.Id), p => $"{Named(p.NumberText)} is live",
            p => ReloadPublishAsync(p.Id));

    /// <summary>TM4's Promote: consumers resolving "promoted" get this publish version.</summary>
    [RelayCommand(CanExecute = nameof(CanPromote))]
    private Task Promote(PublishVersionViewModel? version) =>
        RunEdit(version ?? SelectedPublishVersion, p => _api.PromoteAsync(p.Id), p => $"{Named(p.NumberText)} is promoted",
            p => ReloadPublishAsync(p.Id));

    [RelayCommand(CanExecute = nameof(CanChangePublishVersion))]
    private async Task EditPublishVersionNotes(PublishVersionViewModel? version)
    {
        version ??= SelectedPublishVersion;
        if (version is null)
            return;
        var dialog = new NotesDialogViewModel(_api, version.Id, $"{Named(version.NumberText)} (publish)", version.Notes);
        OpenWorkDialog(dialog, d => ReloadPublishAsync(version.Id));
        await dialog.LoadAsync();
    }

    [RelayCommand(CanExecute = nameof(CanChangePublishVersion))]
    private void DeletePublishVersion(PublishVersionViewModel? version)
    {
        version ??= SelectedPublishVersion;
        if (version is null)
            return;
        var what = $"publish version {version.NumberText} of {SelectedWork?.Label}";
        var left = PublishVersions.Where(p => p != version && !p.IsDeleted).ToList();
        var notes = new List<string> { "It leaves the publish versions list." };
        if (version.IsLive)
            notes.Add(left.Count > 0 ? $"Live goes to {left[0].NumberText}, the newest one left." : "Nothing is live until the next publish.");
        if (version.IsPromoted)
            notes.Add("Nothing is promoted until you promote another one.");
        var next = ShowDeleted ? version : left.FirstOrDefault(p => p.IsLive) ?? left.FirstOrDefault();
        OpenWorkDialog(new ConfirmDialogViewModel(_api, "Delete Publish Version", $"Delete {what}?", string.Join(" ", notes),
                "Its files stay on disk. Turn on Show deleted to restore it.", "Delete", danger: true,
                api => api.DeletePublishVersionAsync(version.Id), $"Deleted {what} (the files stay on disk)"),
            d => ReloadPublishAsync(next?.Id));
    }

    [RelayCommand(CanExecute = nameof(CanRestorePublishVersion))]
    private Task RestorePublishVersion(PublishVersionViewModel? version) =>
        RunEdit(version ?? SelectedPublishVersion, p => _api.RestorePublishVersionAsync(p.Id), p => $"Restored {Named(p.NumberText)} (publish)",
            p => ReloadPublishAsync(p.Id));

    [RelayCommand]
    private Task CopyPublishVersionPath(PublishVersionViewModel? version)
    {
        version ??= SelectedPublishVersion;
        var folder = version?.Folder is { } entry ? Path.GetDirectoryName(entry) : null;
        return version is null ? Task.CompletedTask : Copy(folder, $"the folder of publish version {version.NumberText}");
    }

    // Shared -------------------------------------------------------------------------------
    /// <summary>One engine write without a dialog (restore, Set Live, Promote): status, reload, errors.</summary>
    private async Task RunEdit<T>(T? item, Func<T, Task> write, Func<T, string> done, Func<T, Task> reload) where T : class
    {
        if (item is null)
            return;
        Error = "";
        try
        {
            await write(item);
            Status = done(item);
            await reload(item);
        }
        catch (SidecarException ex)
        {
            Error = Friendly(ex);
        }
    }

    private async Task Copy(string? text, string what)
    {
        if (string.IsNullOrEmpty(text))
        {
            Error = $"There is no path to copy for {what}.";
            return;
        }
        LastCopied = text;
        try
        {
            if (CopyText is not null)
                await CopyText(text);
            Status = $"Copied {what}: {text}";
        }
        catch (Exception ex) when (ex is InvalidOperationException or NotSupportedException)
        {
            Error = $"Could not copy to the clipboard: {ex.Message}";
        }
    }

    // Menus --------------------------------------------------------------------------------
    /// <summary>The right-click menu of a work, or of the empty space under the works (null).</summary>
    public IReadOnlyList<TreeMenuEntry> WorkMenuFor(WorkViewModel? work)
    {
        if (!IsProjectOpen || CurrentCategory is null)
            return [];
        var showDeleted = new TreeMenuEntry(ShowDeleted ? "Hide Deleted" : "Show Deleted", ToggleShowDeletedCommand);
        if (work is null)
            return [new("New Work from File…", NewWorkFromFileCommand), TreeMenuEntry.Separator, showDeleted];
        if (work.IsDeleted)
        {
            return WithResolve(work.HasConflict, work,
            [
                new("Restore Work", RestoreWorkCommand, work),
                TreeMenuEntry.Separator,
                new("Open Folder", OpenWorkFolderCommand, work),
                new("Copy Path", CopyWorkPathCommand, work),
            ]);
        }
        return WithResolve(work.HasConflict, work,
        [
            new("New Work from File…", NewWorkFromFileCommand),
            TreeMenuEntry.Separator,
            new("Rename Work…", RenameWorkCommand, work),
            new("Delete Work…", DeleteWorkCommand, work),
            TreeMenuEntry.Separator,
            new("Open Folder", OpenWorkFolderCommand, work),
            new("Copy Path", CopyWorkPathCommand, work),
            TreeMenuEntry.Separator,
            showDeleted,
        ]);
    }

    /// <summary>The right-click menu of a work version.</summary>
    public IReadOnlyList<TreeMenuEntry> WorkVersionMenuFor(WorkVersionViewModel version)
    {
        if (version.IsDeleted)
        {
            return WithResolve(version.HasConflict, version,
            [
                new("Restore Version", RestoreWorkVersionCommand, version, SelectedWork is { IsDeleted: false }),
                TreeMenuEntry.Separator,
                new("Open Folder", RevealWorkVersionCommand),
                new("Copy Path", CopyWorkVersionPathCommand, version),
            ]);
        }
        return WithResolve(version.HasConflict, version,
        [
            new($"Open in {SelectedWork?.DccName ?? "DCC"}", OpenInDccCommand),
            TreeMenuEntry.Separator,
            new("Edit Notes…", EditWorkVersionNotesCommand, version),
            new("Delete Version…", DeleteWorkVersionCommand, version),
            TreeMenuEntry.Separator,
            new("Open Folder", RevealWorkVersionCommand),
            new("Copy Path", CopyWorkVersionPathCommand, version),
        ]);
    }

    /// <summary>The right-click menu of a publish version.</summary>
    public IReadOnlyList<TreeMenuEntry> PublishVersionMenuFor(PublishVersionViewModel version)
    {
        if (version.IsDeleted)
        {
            return WithResolve(version.HasConflict, version,
            [
                new("Restore Version", RestorePublishVersionCommand, version, SelectedWork is { IsDeleted: false }),
                TreeMenuEntry.Separator,
                new("Open Folder", RevealPublishVersionCommand),
                new("Copy Path", CopyPublishVersionPathCommand, version),
            ]);
        }
        return WithResolve(version.HasConflict, version,
        [
            new(version.IsLive ? "Live" : "Set Live", SetLiveCommand, version, !version.IsLive),
            new(version.IsPromoted ? "Promoted" : "Promote", PromoteCommand, version, !version.IsPromoted),
            TreeMenuEntry.Separator,
            new("Edit Notes…", EditPublishVersionNotesCommand, version),
            new("Delete Version…", DeletePublishVersionCommand, version),
            TreeMenuEntry.Separator,
            new("Open Folder", RevealPublishVersionCommand),
            new("Copy Path", CopyPublishVersionPathCommand, version),
        ]);
    }
}
