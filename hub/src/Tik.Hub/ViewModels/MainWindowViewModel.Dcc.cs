using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Tik.Hub.Rpc;

namespace Tik.Hub.ViewModels;

/// <summary>
/// The hub opened from a DCC's shelf runs on the sidecar inside that DCC, so it is the DCC's
/// Tik Manager window too. The DCC bar shows the open scene and TM4's work buttons: Save New
/// Work (into the selected category), Increment Version, Ingest Version (into the selected
/// work) and Publish Scene. Open in Maya loads into this Maya, and a publish version can be
/// imported or referenced into it. Each action runs in the DCC (dcc.*); the lists reload and
/// select what it saved. Opened on its own, the hub has no DCC and none of this shows.
/// </summary>
public sealed partial class MainWindowViewModel
{
    /// <summary>How long one dcc.wait poll is held open.</summary>
    public const int DccWaitMs = 25_000;

    /// <summary>The DCC this hub is attached to (null when it runs on its own).</summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(IsDccAttached))]
    [NotifyPropertyChangedFor(nameof(DccTitle))]
    [NotifyPropertyChangedFor(nameof(DccDisplayName))]
    [NotifyPropertyChangedFor(nameof(CanImportIntoDcc))]
    [NotifyPropertyChangedFor(nameof(CanReferenceIntoDcc))]
    [NotifyCanExecuteChangedFor(nameof(SaveNewWorkCommand))]
    [NotifyCanExecuteChangedFor(nameof(IngestVersionCommand))]
    private DccInfo? _dcc;

    /// <summary>The DCC's open scene, as last read.</summary>
    [ObservableProperty]
    [NotifyPropertyChangedFor(nameof(DccSceneText))]
    [NotifyPropertyChangedFor(nameof(DccSceneDetail))]
    [NotifyPropertyChangedFor(nameof(IsSceneAWork))]
    [NotifyCanExecuteChangedFor(nameof(IncrementVersionCommand))]
    [NotifyCanExecuteChangedFor(nameof(PublishSceneCommand))]
    [NotifyCanExecuteChangedFor(nameof(ShowSceneWorkCommand))]
    private DccState? _dccState;

    /// <summary>Set by the view: brings the window to the front (the DCC's shelf asked).</summary>
    public Action? RaiseWindow { get; set; }

    public bool IsDccAttached => Dcc is not null;

    public string DccTitle => Dcc is null ? "" : $"{Display.DccName(Dcc.Name)} {Dcc.Version}".Trim();

    public bool IsSceneAWork => DccState?.Context is not null;

    /// <summary>"Maya": the attached DCC's display name.</summary>
    public string DccDisplayName => Dcc is null ? "" : Display.DccName(Dcc.Name);

    public bool CanImportIntoDcc => Dcc is { CanImport: true };

    public bool CanReferenceIntoDcc => Dcc is { CanReference: true };

    /// <summary>"anim_Animation_main v003" or "untitled scene" / the file name.</summary>
    public string DccSceneText => DccState switch
    {
        null => "",
        { Context: { } ctx } => $"{ctx.WorkName} v{ctx.Number:000}" + (DccState.Modified ? " (unsaved changes)" : ""),
        { Scene.Length: > 0 } => Path.GetFileName(DccState.Scene) + (DccState.Modified ? " (unsaved changes)" : ""),
        _ => "Untitled scene",
    };

    /// <summary>Where the scene is, or what to do with a scene that is not a work yet.</summary>
    public string DccSceneDetail => DccState switch
    {
        null => "",
        { Context: { } ctx } => string.Join(" / ", ctx.Path.Append(ctx.Category)),
        _ => "Not a work yet: pick a category and Save New Work, or pick a work and Ingest Version.",
    };

    /// <summary>Ask the sidecar whether it runs inside a DCC; start following its scene when it does.</summary>
    public async Task AttachDccAsync(Func<Func<Task>, Task>? onUi = null)
    {
        try
        {
            Dcc = await _api.DccAsync();
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Dcc = null;
        }
        if (Dcc is null)
            return;
        await RefreshDccStateAsync();
        var cts = _dccLive = new CancellationTokenSource();
        onUi ??= f => f();
        _ = Task.Run(() => DccLoopAsync(onUi, cts.Token));
    }

    private CancellationTokenSource? _dccLive;

    public void StopDcc()
    {
        _dccLive?.Cancel();
        _dccLive = null;
    }

    // The scene's place in the project is known once a project is open.
    private void OnProjectOpenChangedForDcc()
    {
        SaveNewWorkCommand.NotifyCanExecuteChanged();
        IngestVersionCommand.NotifyCanExecuteChanged();
        if (Dcc is not null)
            _ = RefreshDccStateAsync();
    }

    public async Task RefreshDccStateAsync()
    {
        if (Dcc is null)
            return;
        try
        {
            DccState = await _api.DccStateAsync();
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Error = $"{DccDisplayName} stopped answering: {Friendly(ex)}";
        }
    }

    private async Task DccLoopAsync(Func<Func<Task>, Task> onUi, CancellationToken ct)
    {
        var seq = DccState?.Seq ?? 0;
        while (!ct.IsCancellationRequested)
        {
            try
            {
                var woke = await _api.DccWaitAsync(seq, DccWaitMs, ct);
                if (woke.Raise)
                    await onUi(() =>
                    {
                        RaiseWindow?.Invoke();
                        return Task.CompletedTask;
                    });
                if (woke.Seq != seq)
                {
                    seq = woke.Seq;
                    await onUi(RefreshDccStateAsync);
                }
            }
            catch (Exception ex) when (ex is OperationCanceledException or ObjectDisposedException)
            {
                return;
            }
            catch (Exception ex) when (ex is SidecarException or InvalidOperationException or NotSupportedException)
            {
                try
                {
                    await Task.Delay(5000, ct);
                }
                catch (OperationCanceledException)
                {
                    return;
                }
            }
        }
    }

    private IReadOnlyList<string> DccFormats => Dcc?.Formats is { Count: > 0 } formats ? formats : [""];

    private string DefaultFormat => DccState?.Context?.FileFormat is { Length: > 0 } format ? format : DccFormats[0];

    // Save New Work, Increment Version, Ingest Version, Publish Scene ------------------------------
    private bool CanSaveNewWork() => IsDccAttached && IsProjectOpen && CurrentCategory is { IsDimmed: false };

    /// <summary>TM4's Save New Work: the open scene becomes v001 of a new work in the selected category.</summary>
    [RelayCommand(CanExecute = nameof(CanSaveNewWork))]
    private void SaveNewWork()
    {
        var category = CurrentCategory;
        if (category is null || category.Parent is null || Dcc is null)
            return;
        var task = category.Parent.Node.Name;
        var dialog = new DccActionDialogViewModel(_api, DccAction.SaveNewWork, "Save New Work", category.Breadcrumb,
            DccFormats, DefaultFormat, (d, api) => api.DccSaveNewWorkAsync(category.Id, d.Name.Trim(), d.Notes, d.FileFormat))
        {
            NamePreview = name => $"{task}_{category.Node.Name}_{name}",
        };
        OpenDccDialog(dialog);
    }

    private bool CanIncrementVersion() => IsDccAttached && IsSceneAWork;

    /// <summary>TM4's Increment Version: the open work's scene saved as its next work version.</summary>
    [RelayCommand(CanExecute = nameof(CanIncrementVersion))]
    private void IncrementVersion()
    {
        var ctx = DccState?.Context;
        if (ctx is null)
            return;
        OpenDccDialog(new DccActionDialogViewModel(_api, DccAction.IncrementVersion, "Increment Version",
            $"{ctx.Label}", DccFormats, DefaultFormat, (d, api) => api.DccIncrementVersionAsync(d.Notes, d.FileFormat)));
    }

    private bool CanIngestVersion() => IsDccAttached && SelectedWork is { IsDeleted: false } && CurrentCategory is { IsDimmed: false };

    /// <summary>TM4's Ingest Version: the open scene becomes the next work version of the selected work.</summary>
    [RelayCommand(CanExecute = nameof(CanIngestVersion))]
    private void IngestVersion()
    {
        var work = SelectedWork;
        if (work is null)
            return;
        OpenDccDialog(new DccActionDialogViewModel(_api, DccAction.IngestVersion, "Ingest Version",
            $"{CurrentCategory?.Breadcrumb} / {work.Label}", DccFormats, DefaultFormat,
            (d, api) => api.DccIngestVersionAsync(work.Id, d.Notes, d.FileFormat)));
    }

    private bool CanPublishScene() => IsDccAttached && IsSceneAWork;

    /// <summary>TM4's Publish Scene: validate, extract and publish the open work version.</summary>
    [RelayCommand(CanExecute = nameof(CanPublishScene))]
    private void PublishScene()
    {
        var ctx = DccState?.Context;
        if (ctx is null)
            return;
        OpenDccDialog(new DccActionDialogViewModel(_api, DccAction.Publish, "Publish Scene",
            $"{ctx.Label}", [], null, (d, api) => api.DccPublishAsync(d.Notes)));
    }

    private bool CanShowSceneWork() => IsSceneAWork;

    /// <summary>Select the open scene's work version in the lists.</summary>
    [RelayCommand(CanExecute = nameof(CanShowSceneWork))]
    private async Task ShowSceneWork()
    {
        if (DccState?.Context is { } ctx)
            await RevealWorkAsync(ctx.WorkId, ctx.WorkVersionId);
    }

    private void OpenDccDialog(DccActionDialogViewModel dialog)
    {
        dialog.AfterApplied = async d =>
        {
            var result = ((DccActionDialogViewModel)d).Result;
            await RefreshDccStateAsync();
            if (result?.PublishVersionId is { } publishVersion && (result.WorkId ?? SelectedWork?.Id) is { } publishedWork)
            {
                SelectedTab = 1;
                await ReloadWorksAsync(publishedWork, null, publishVersion);
            }
            else if (result?.WorkId is { } workId)
            {
                await RevealWorkAsync(workId, result.WorkVersionId);
            }
        };
        OpenDialog(dialog);
    }

    // Loading, importing and referencing into the DCC ------------------------------------------
    /// <summary>True when Open loads into the attached DCC instead of starting a new one.</summary>
    private bool LoadsInAttachedDcc(WorkViewModel work) =>
        Dcc is not null && string.Equals(work.Dcc, Dcc.Name, StringComparison.OrdinalIgnoreCase);

    private async Task LoadInDccAsync(WorkViewModel work, WorkVersionViewModel version)
    {
        await RefreshDccStateAsync();
        var what = $"{work.Label} {version.NumberText}";
        if (DccState is { Modified: true })
        {
            OpenDialog(new ConfirmDialogViewModel(_api, "Load", $"Load {what} in {DccDisplayName}?",
                "The open scene has unsaved changes. They are lost.", "Save them first with Increment Version to keep them.",
                "Discard and Load", danger: true, api => LoadAsync(api, version.Id, force: true), $"Loaded {what}")
            {
                AfterApplied = _ => RefreshDccStateAsync(),
            });
            return;
        }
        Error = "";
        try
        {
            await LoadAsync(_api, version.Id, force: false);
            Status = $"Loaded {what} in {Display.DccName(work.Dcc)}";
            await RefreshDccStateAsync();
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Error = Friendly(ex);
        }
    }

    private static async Task LoadAsync(IHubApi api, string workVersionId, bool force)
    {
        var result = await api.DccLoadAsync(workVersionId, force);
        if (!result.Ok)
            throw new InvalidOperationException(result.Message);
    }

    private bool CanIngestPublish() => IsDccAttached && SelectedPublishVersion is { IsDeleted: false, Folder: not null };

    [RelayCommand(CanExecute = nameof(CanIngestPublish))]
    private Task ImportPublish() => IngestPublishAsync(reference: false);

    [RelayCommand(CanExecute = nameof(CanIngestPublish))]
    private Task ReferencePublish() => IngestPublishAsync(reference: true);

    private async Task IngestPublishAsync(bool reference)
    {
        var version = SelectedPublishVersion;
        var path = version?.Folder;
        if (version is null || path is null)
            return;
        Error = "";
        try
        {
            var result = await _api.DccIngestAsync(path, version.Id, reference);
            if (result.Ok)
                Status = $"{result.Message} ({SelectedWork?.Label} publish {version.NumberText})";
            else
                Error = result.Message;
            await RefreshDccStateAsync();
        }
        catch (Exception ex) when (ex is SidecarException or InvalidOperationException)
        {
            Error = Friendly(ex);
        }
    }
}
