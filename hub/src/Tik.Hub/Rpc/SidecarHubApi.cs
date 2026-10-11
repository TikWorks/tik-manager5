namespace Tik.Hub.Rpc;

/// <summary>
/// <see cref="IHubApi"/> over a sidecar. Reconnects once when the sidecar went away (launching a
/// new one) and reopens the project when the handle is unknown (the sidecar restarted).
/// </summary>
public sealed class SidecarHubApi : IHubApi
{
    private readonly SidecarOptions _options;
    private readonly SemaphoreSlim _connectLock = new(1, 1);
    private SidecarConnection? _connection;
    private string? _projectRoot;
    private string? _handle;
    private Dictionary<string, int>? _cursor;

    public SidecarHubApi(SidecarOptions options) => _options = options;

    public SidecarConnection? Connection => _connection;

    /// <summary>The open project's handle (null before OpenProjectAsync).</summary>
    public string? Handle => _handle;

    public async Task<Hello> ConnectAsync(CancellationToken ct = default)
    {
        await _connectLock.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            _connection ??= await SidecarConnection.ConnectAsync(_options, ct).ConfigureAwait(false);
            return _connection.Hello;
        }
        finally
        {
            _connectLock.Release();
        }
    }

    public async Task<OpenProjectResult> OpenProjectAsync(string projectRoot, CancellationToken ct = default)
    {
        await ConnectAsync(ct).ConfigureAwait(false);
        var opened = await OpenOnAsync(_connection!, projectRoot, ct).ConfigureAwait(false);
        await CloseHandleAsync().ConfigureAwait(false);
        _projectRoot = projectRoot;
        _handle = opened.Handle;
        _cursor = null;
        return opened;
    }

    private static async Task<OpenProjectResult> OpenOnAsync(SidecarConnection connection, string root, CancellationToken ct) =>
        await connection.Client.CallAsync<OpenProjectResult>("project.open", new { projectRoot = root }, ct).ConfigureAwait(false)
        ?? throw new SidecarException("project.open returned nothing");

    private async Task CloseHandleAsync()
    {
        if (_handle is null || _connection is null)
            return;
        try
        {
            await _connection.Client.CallRawAsync("project.close", new { handle = _handle }).ConfigureAwait(false);
        }
        catch (SidecarException)
        {
        }
    }

    /// <summary>Run a project call; recover once from a lost sidecar or an unknown handle.</summary>
    private async Task<T> RunAsync<T>(Func<SidecarClient, string, Task<T>> call, CancellationToken ct)
    {
        if (_handle is null || _connection is null)
            throw new InvalidOperationException("no project is open");
        try
        {
            return await call(_connection.Client, _handle).ConfigureAwait(false);
        }
        catch (SidecarTransportException ex) when (ex.Unreachable)
        {
            await RecoverAsync(relaunch: true, ct).ConfigureAwait(false);
        }
        catch (SidecarRpcException ex) when (ex.Type == "UnknownHandle")
        {
            await RecoverAsync(relaunch: false, ct).ConfigureAwait(false);
        }
        return await call(_connection!.Client, _handle!).ConfigureAwait(false);
    }

    private async Task RecoverAsync(bool relaunch, CancellationToken ct)
    {
        await _connectLock.WaitAsync(ct).ConfigureAwait(false);
        try
        {
            if (relaunch)
            {
                var old = _connection;
                _connection = null;
                if (old is not null)
                    await old.DisposeAsync().ConfigureAwait(false);
                _connection = await SidecarConnection.ConnectAsync(_options, ct).ConfigureAwait(false);
            }
            var opened = await OpenOnAsync(_connection!, _projectRoot!, ct).ConfigureAwait(false);
            _handle = opened.Handle;
            _cursor = null;
        }
        finally
        {
            _connectLock.Release();
        }
    }

    /// <summary>A call that needs no project: connects first, and relaunches once if the sidecar went away.</summary>
    private async Task<T> NoProjectAsync<T>(string method, object parameters, CancellationToken ct) where T : class
    {
        await ConnectAsync(ct).ConfigureAwait(false);
        try
        {
            return await _connection!.Client.CallAsync<T>(method, parameters, ct).ConfigureAwait(false)
                ?? throw new SidecarException($"{method} returned nothing");
        }
        catch (SidecarTransportException ex) when (ex.Unreachable)
        {
            await _connectLock.WaitAsync(ct).ConfigureAwait(false);
            try
            {
                var old = _connection;
                _connection = null;
                if (old is not null)
                    await old.DisposeAsync().ConfigureAwait(false);
                _connection = await SidecarConnection.ConnectAsync(_options, ct).ConfigureAwait(false);
                if (_projectRoot is not null)
                    _handle = (await OpenOnAsync(_connection, _projectRoot, ct).ConfigureAwait(false)).Handle;
            }
            finally
            {
                _connectLock.Release();
            }
            return await _connection.Client.CallAsync<T>(method, parameters, ct).ConfigureAwait(false)
                ?? throw new SidecarException($"{method} returned nothing");
        }
    }

    public Task<NewProjectCheck> CheckNewProjectAsync(string parentFolder, string name, CancellationToken ct = default) =>
        NoProjectAsync<NewProjectCheck>("project.check_new", new { parentFolder, name }, ct);

    public Task<TemplateList> ProjectTemplatesAsync(CancellationToken ct = default) =>
        NoProjectAsync<TemplateList>("project.templates", new { }, ct);

    public Task<CreatedProject> CreateProjectAsync(string parentFolder, string name, IReadOnlyDictionary<string, string> metadata, string? template = null, CancellationToken ct = default) =>
        NoProjectAsync<CreatedProject>("project.create", new { parentFolder, name, metadata, template }, ct);

    public Task<SavedTemplate> SaveTemplateAsync(string name, string description = "", bool overwrite = false, CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<SavedTemplate>("project.save_template", new { handle = h, name, description, overwrite }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("project.save_template returned nothing"), ct);

    public Task<Tm4Preview> PreviewTm4Async(string tm4Path, CancellationToken ct = default) =>
        NoProjectAsync<Tm4Preview>("tm4.preview", new { tm4Path }, ct);

    public Task<Tm4ImportStatus> StartTm4ImportAsync(string tm4Path, CancellationToken ct = default) =>
        NoProjectAsync<Tm4ImportStatus>("tm4.import", new { tm4Path }, ct);

    public Task<Tm4ImportStatus> Tm4ImportStatusAsync(string job, CancellationToken ct = default) =>
        NoProjectAsync<Tm4ImportStatus>("tm4.import_status", new { job }, ct);

    public Task<IReadOnlyList<TreeNode>> TreeAsync(bool includeDeleted = false, CancellationToken ct = default) =>
        RunAsync<IReadOnlyList<TreeNode>>(async (c, h) =>
            (await c.CallAsync<TreeResult>("project.tree", new { handle = h, includeDeleted }, ct).ConfigureAwait(false))?.Nodes ?? [], ct);

    private Task<RecordDto> WriteAsync(string method, Func<string, object> parameters, CancellationToken ct) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<RecordDto>(method, parameters(h), ct).ConfigureAwait(false)
            ?? throw new SidecarException($"{method} returned nothing"), ct);

    public Task<RecordDto> CreateSubprojectAsync(string parentId, string name, string subprojectType, CancellationToken ct = default) =>
        WriteAsync("create.subproject", h => new { handle = h, parentId, name, subprojectType }, ct);

    public Task<RecordDto> CreateTaskAsync(string parentId, string name, IReadOnlyList<string> categories, CancellationToken ct = default) =>
        WriteAsync("create.task", h => new { handle = h, parentId, name, categories }, ct);

    public Task<RecordDto> CreateCategoryAsync(string taskId, string name, CancellationToken ct = default) =>
        WriteAsync("create.category", h => new { handle = h, taskId, name }, ct);

    public Task<RecordDto> RenameAsync(string recordId, string label, CancellationToken ct = default) =>
        WriteAsync("structure.rename", h => new { handle = h, recordId, label }, ct);

    public Task<RecordDto> DeleteAsync(string recordId, CancellationToken ct = default) =>
        WriteAsync("structure.delete", h => new { handle = h, recordId }, ct);

    public Task<RecordDto> RestoreAsync(string recordId, CancellationToken ct = default) =>
        WriteAsync("structure.restore", h => new { handle = h, recordId }, ct);

    public Task<RecordDto> SetSubprojectTypeAsync(string subprojectId, string subprojectType, CancellationToken ct = default) =>
        WriteAsync("subproject.set_type", h => new { handle = h, subprojectId, subprojectType }, ct);

    public Task<ResolvedMetadata> MetadataAsync(string recordId, CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<ResolvedMetadata>("metadata.get", new { handle = h, recordId }, ct).ConfigureAwait(false)
            ?? ResolvedMetadata.Empty(recordId), ct);

    public Task<RecordDto> SetMetadataAsync(string recordId, string key, string text, CancellationToken ct = default) =>
        WriteAsync("metadata.set", h => new { handle = h, recordId, key, text }, ct);

    public Task<RecordDto> SetMetadataValueAsync(string recordId, string key, object value, CancellationToken ct = default) =>
        WriteAsync("metadata.set", h => new { handle = h, recordId, key, value }, ct);

    public Task<RecordDto> UnsetMetadataAsync(string recordId, string key, CancellationToken ct = default) =>
        WriteAsync("metadata.unset", h => new { handle = h, recordId, key }, ct);

    public Task<IReadOnlyList<Conflict>> ConflictsAsync(string? recordId = null, bool subtree = false, CancellationToken ct = default) =>
        RunAsync<IReadOnlyList<Conflict>>(async (c, h) =>
            (await c.CallAsync<ConflictsResult>("conflicts.list", new { handle = h, recordId, subtree }, ct).ConfigureAwait(false))?.Conflicts ?? [], ct);

    public Task<RelayStatus> RelayStatusAsync(CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<RelayStatus>("relay.status", new { handle = h }, ct).ConfigureAwait(false) ?? RelayStatus.Off, ct);

    public Task<RecordDto> ResolveConflictAsync(string targetId, string field, string annotationId, CancellationToken ct = default) =>
        WriteAsync("conflicts.resolve", h => new { handle = h, targetId, field, annotationId }, ct);

    public Task<IReadOnlyList<WorkVersionDetail>> WorkVersionsAsync(string workId, bool includeDeleted = false, CancellationToken ct = default) =>
        RunAsync<IReadOnlyList<WorkVersionDetail>>(async (c, h) =>
            (await c.CallAsync<WorkVersionDetailsResult>("work_versions.details", new { handle = h, workId, includeDeleted }, ct).ConfigureAwait(false))?.WorkVersions ?? [], ct);

    public Task<PublishVersionDetailsResult> PublishVersionsAsync(string workId, bool includeDeleted = false, CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<PublishVersionDetailsResult>("publish_versions.details", new { handle = h, workId, includeDeleted }, ct).ConfigureAwait(false)
            ?? PublishVersionDetailsResult.Empty, ct);

    public Task<WorkFromFileResult> CreateWorkFromFileAsync(string categoryId, string name, string filePath, string? dcc, string notes, CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<WorkFromFileResult>("works.create_from_file", new { handle = h, categoryId, name, filePath, dcc, notes }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("works.create_from_file returned nothing"), ct);

    public Task<RecordDto> RenameWorkAsync(string workId, string label, CancellationToken ct = default) =>
        WriteAsync("works.rename", h => new { handle = h, workId, label }, ct);

    public Task<RecordDto> DeleteWorkAsync(string workId, CancellationToken ct = default) =>
        WriteAsync("works.delete", h => new { handle = h, workId }, ct);

    public Task<RecordDto> RestoreWorkAsync(string workId, CancellationToken ct = default) =>
        WriteAsync("works.restore", h => new { handle = h, workId }, ct);

    public Task<RecordDto> DeleteWorkVersionAsync(string workVersionId, CancellationToken ct = default) =>
        WriteAsync("work_versions.delete", h => new { handle = h, workVersionId }, ct);

    public Task<RecordDto> RestoreWorkVersionAsync(string workVersionId, CancellationToken ct = default) =>
        WriteAsync("work_versions.restore", h => new { handle = h, workVersionId }, ct);

    public Task<RecordDto> DeletePublishVersionAsync(string publishVersionId, CancellationToken ct = default) =>
        WriteAsync("publish_versions.delete", h => new { handle = h, publishVersionId }, ct);

    public Task<RecordDto> RestorePublishVersionAsync(string publishVersionId, CancellationToken ct = default) =>
        WriteAsync("publish_versions.restore", h => new { handle = h, publishVersionId }, ct);

    public Task<RecordDto> SetLiveAsync(string publishVersionId, CancellationToken ct = default) =>
        WriteAsync("publish_versions.set_live", h => new { handle = h, publishVersionId }, ct);

    public Task<RecordDto> PromoteAsync(string publishVersionId, CancellationToken ct = default) =>
        WriteAsync("publish_versions.promote", h => new { handle = h, publishVersionId }, ct);

    public Task<RecordDto> AddNoteAsync(string recordId, string text, CancellationToken ct = default) =>
        WriteAsync("notes.add", h => new { handle = h, recordId, text }, ct);

    public Task<IReadOnlyList<NoteEntry>> NotesAsync(string recordId, CancellationToken ct = default) =>
        RunAsync<IReadOnlyList<NoteEntry>>(async (c, h) =>
            (await c.CallAsync<NotesResult>("notes.list", new { handle = h, recordId }, ct).ConfigureAwait(false))?.Notes ?? [], ct);

    public Task<IReadOnlyDictionary<string, List<OpenBy>>> WhoHasOpenAsync(
        IReadOnlyCollection<string> workIds, CancellationToken ct = default) =>
        RunAsync<IReadOnlyDictionary<string, List<OpenBy>>>(async (c, h) =>
            (await c.CallAsync<WhoHasOpenResult>("presence.who_has_open", new { handle = h, workIds }, ct).ConfigureAwait(false))?.Works
            ?? new Dictionary<string, List<OpenBy>>(), ct);

    public Task<SearchWorksResult> SearchWorksAsync(string query, int limit = 100, CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<SearchWorksResult>("search.works", new { handle = h, query, limit }, ct).ConfigureAwait(false)
            ?? new SearchWorksResult([], false), ct);

    public Task<WorkVersionLocation?> ContextForPathAsync(string absPath, CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<WorkVersionLocation>("work_versions.context_for_path", new { handle = h, path = absPath }, ct).ConfigureAwait(false), ct);

    public Task<WorkVersionLocation> OpenWorkVersionAsync(string workVersionId, CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<WorkVersionLocation>("work_versions.open", new { handle = h, workVersionId }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("work_versions.open returned nothing"), ct);

    public Task<TrackerStatus> TrackerStatusAsync(CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<TrackerStatus>("tracker.status", new { handle = h }, ct).ConfigureAwait(false)
            ?? new TrackerStatus([], []), ct);

    public Task<TrackerCredentials> TrackerCredentialsAsync(string url, string tracker = "kitsu", CancellationToken ct = default) =>
        RunAsync(async (c, _) =>
            await c.CallAsync<TrackerCredentials>("tracker.credentials", new { tracker, url }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("tracker.credentials returned nothing"), ct);

    public Task<TrackerLoginResult> TrackerLoginAsync(string url, string login, string password, string token = "", bool remember = true, string tracker = "kitsu", CancellationToken ct = default) =>
        RunAsync(async (c, _) =>
            await c.CallAsync<TrackerLoginResult>("tracker.login", new { tracker, url, login, password, token, remember }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("tracker.login returned nothing"), ct);

    public Task<TrackerProjectsResult> TrackerProjectsAsync(string url, string tracker = "kitsu", CancellationToken ct = default) =>
        RunAsync(async (c, _) =>
            await c.CallAsync<TrackerProjectsResult>("tracker.projects", new { tracker, url }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("tracker.projects returned nothing"), ct);

    public Task<TrackerLinkResult> TrackerLinkAsync(string url, string projectId, bool pushOnPublish, string publishStatus, string tracker = "kitsu", CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<TrackerLinkResult>("tracker.link", new { handle = h, tracker, url, projectId, pushOnPublish, publishStatus }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("tracker.link returned nothing"), ct);

    public Task<RecordDto> TrackerUnlinkAsync(string tracker = "kitsu", CancellationToken ct = default) =>
        WriteAsync("tracker.unlink", h => new { handle = h, tracker }, ct);

    public Task<IReadOnlyList<string>> TrackerStatusesAsync(string tracker = "kitsu", CancellationToken ct = default) =>
        RunAsync<IReadOnlyList<string>>(async (c, h) =>
            (await c.CallAsync<TrackerStatusesResult>("tracker.statuses", new { handle = h, tracker }, ct).ConfigureAwait(false))?.Statuses ?? [], ct);

    public Task<SyncResult> TrackerSyncAsync(bool dryRun, string tracker = "kitsu", CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<SyncResult>("tracker.sync", new { handle = h, tracker, dryRun }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("tracker.sync returned nothing"), ct);

    public Task<IReadOnlyList<PushOutcome>> TrackerPushAsync(string? publishVersionId = null, bool dryRun = false, string tracker = "kitsu", CancellationToken ct = default) =>
        RunAsync<IReadOnlyList<PushOutcome>>(async (c, h) =>
            (await c.CallAsync<PushResult>("tracker.push", new { handle = h, tracker, publishVersionId, dryRun }, ct).ConfigureAwait(false))?.Outcomes ?? [], ct);

    public Task<WorkflowList> WorkflowsAsync(CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<WorkflowList>("workflows.list", new { handle = h }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("workflows.list returned nothing"), ct);

    public Task<WorkflowDocument> WorkflowAsync(string name, CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<WorkflowDocument>("workflows.get", new { handle = h, name }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("workflows.get returned nothing"), ct);

    public Task<WorkflowCheck> CheckWorkflowAsync(string name, CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<WorkflowCheck>("workflows.check", new { handle = h, name }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("workflows.check returned nothing"), ct);

    public Task<WorkflowSelection> SelectedWorkflowAsync(string recordId, CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<WorkflowSelection>("workflows.selected", new { handle = h, recordId }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("workflows.selected returned nothing"), ct);

    public Task<IReadOnlyList<InboxItem>> InboxAsync(IReadOnlyList<string>? states = null, CancellationToken ct = default) =>
        RunAsync<IReadOnlyList<InboxItem>>(async (c, h) =>
            (await c.CallAsync<InboxListResult>("inbox.list", new { handle = h, states }, ct).ConfigureAwait(false))?.Submissions ?? [], ct);

    public Task<InboxSubmission> InboxSubmissionAsync(string submissionId, CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<InboxSubmission>("inbox.get", new { handle = h, submissionId }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("inbox.get returned nothing"), ct);

    public Task<ValidateResult> ValidateSubmissionAsync(string submissionId, IReadOnlyList<string>? pluginDirs = null, CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<ValidateResult>("inbox.validate", new { handle = h, submissionId, pluginDirs }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("inbox.validate returned nothing"), ct);

    public Task<AcceptResult> AcceptSubmissionAsync(string submissionId, string? notes = null, CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<AcceptResult>("inbox.accept", new { handle = h, submissionId, notes }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("inbox.accept returned nothing"), ct);

    public Task<InboxSubmission> RejectSubmissionAsync(string submissionId, string reason, CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<InboxSubmission>("inbox.reject", new { handle = h, submissionId, reason }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("inbox.reject returned nothing"), ct);

    public Task<IReadOnlyList<Assignment>> AssignmentsAsync(string? taskId = null, bool includeEnded = false, CancellationToken ct = default) =>
        RunAsync<IReadOnlyList<Assignment>>(async (c, h) =>
            (await c.CallAsync<AssignmentsResult>("assignments.list", new { handle = h, taskId, includeEnded }, ct).ConfigureAwait(false))?.Assignments ?? [], ct);

    public async Task<IReadOnlyList<SeatStatus>> SeatStatusAsync(bool check = true, CancellationToken ct = default)
    {
        await ConnectAsync(ct).ConfigureAwait(false);
        var result = await _connection!.Client.CallAsync<SeatStatusResult>("seat.status", new { check }, ct).ConfigureAwait(false);
        return result?.Seats ?? [];
    }

    public Task<bool> WaitForChangesAsync(int waitMs, CancellationToken ct = default) =>
        RunAsync(async (c, h) =>
        {
            _cursor ??= (await c.CallAsync<CursorResult>("events.cursor", new { handle = h }, ct).ConfigureAwait(false))?.Cursor ?? [];
            var poll = await c.CallAsync<PollResult>("events.poll", new { handle = h, after = _cursor, waitMs }, ct).ConfigureAwait(false);
            if (poll is null)
                return false;
            _cursor = poll.Cursor;
            return poll.Events.Count > 0;
        }, ct);

    public async ValueTask DisposeAsync()
    {
        await CloseHandleAsync().ConfigureAwait(false);
        if (_connection is not null)
            await _connection.DisposeAsync().ConfigureAwait(false);
        _connection = null;
        _connectLock.Dispose();
    }

    // The DCC this sidecar runs inside -------------------------------------------------------
    public async Task<DccInfo?> DccAsync(CancellationToken ct = default) => (await ConnectAsync(ct).ConfigureAwait(false)).Dcc;

    public async Task<DccState> DccStateAsync(CancellationToken ct = default)
    {
        await ConnectAsync(ct).ConfigureAwait(false);
        return await _connection!.Client.CallAsync<DccState>("dcc.state", new { handle = _handle }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("dcc.state returned nothing");
    }

    public async Task<DccWait> DccWaitAsync(int since, int waitMs, CancellationToken ct = default)
    {
        await ConnectAsync(ct).ConfigureAwait(false);
        return await _connection!.Client.CallAsync<DccWait>("dcc.wait", new { since, timeoutMs = waitMs }, ct).ConfigureAwait(false)
            ?? throw new SidecarException("dcc.wait returned nothing");
    }

    private Task<DccResult> DccRunAsync(string method, Func<string, object> parameters, CancellationToken ct) =>
        RunAsync(async (c, h) =>
            await c.CallAsync<DccResult>(method, parameters(h), ct).ConfigureAwait(false)
            ?? throw new SidecarException($"{method} returned nothing"), ct);

    public Task<DccResult> DccSaveNewWorkAsync(string categoryId, string name, string notes, string? fileFormat, CancellationToken ct = default) =>
        DccRunAsync("dcc.save_new_work", h => new { handle = h, categoryId, name, notes, fileFormat }, ct);

    public Task<DccResult> DccIncrementVersionAsync(string notes, string? fileFormat, CancellationToken ct = default) =>
        DccRunAsync("dcc.increment_version", h => new { handle = h, notes, fileFormat }, ct);

    public Task<DccResult> DccIngestVersionAsync(string workId, string notes, string? fileFormat, CancellationToken ct = default) =>
        DccRunAsync("dcc.ingest_version", h => new { handle = h, workId, notes, fileFormat }, ct);

    public Task<DccResult> DccPublishAsync(string notes, CancellationToken ct = default) =>
        DccRunAsync("dcc.publish", h => new { handle = h, notes }, ct);

    public Task<DccResult> DccLoadAsync(string workVersionId, bool force, CancellationToken ct = default) =>
        DccRunAsync("dcc.load", h => new { handle = h, workVersionId, force }, ct);

    public Task<DccResult> DccIngestAsync(string path, string? publishVersionId, bool reference, CancellationToken ct = default) =>
        DccRunAsync(reference ? "dcc.reference" : "dcc.import", h => new { handle = h, path, publishVersionId }, ct);
}
