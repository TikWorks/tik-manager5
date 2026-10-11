namespace Tik.Hub.Rpc;

/// <summary>
/// What the view models need from the engine. <see cref="SidecarHubApi"/> implements it over
/// the sidecar; tests use a fake.
/// </summary>
public interface IHubApi : IAsyncDisposable
{
    /// <summary>Open a project root. Later calls act on it.</summary>
    Task<OpenProjectResult> OpenProjectAsync(string projectRoot, CancellationToken ct = default);

    // Making a project before one is open: New Project and Import TM4 Project. None of these
    // needs an open project; open the result with OpenProjectAsync.

    /// <summary>Where a new project named <paramref name="name"/> would go in <paramref name="parentFolder"/>, and whether it can.</summary>
    Task<NewProjectCheck> CheckNewProjectAsync(string parentFolder, string name, CancellationToken ct = default);

    /// <summary>The project structure templates New Project offers (TM4's, then the studio's and the user's).</summary>
    Task<TemplateList> ProjectTemplatesAsync(CancellationToken ct = default);

    /// <summary>
    /// Make the folder, the project record, the template's structure (when <paramref name="template"/> names one)
    /// and its metadata (key → typed text; an empty text drops the template's value). Refusals arrive as SidecarRpcException.
    /// </summary>
    Task<CreatedProject> CreateProjectAsync(string parentFolder, string name, IReadOnlyDictionary<string, string> metadata, string? template = null, CancellationToken ct = default);

    /// <summary>TM4's Set Project as A Structure Template: save the open project's structure as a user template.</summary>
    Task<SavedTemplate> SaveTemplateAsync(string name, string description = "", bool overwrite = false, CancellationToken ct = default);

    /// <summary>The TM4 importer's dry run on a TM4 project folder.</summary>
    Task<Tm4Preview> PreviewTm4Async(string tm4Path, CancellationToken ct = default);

    /// <summary>Start importing; returns at once with the job to poll.</summary>
    Task<Tm4ImportStatus> StartTm4ImportAsync(string tm4Path, CancellationToken ct = default);

    Task<Tm4ImportStatus> Tm4ImportStatusAsync(string job, CancellationToken ct = default);

    /// <summary>The project tree; deleted nodes (and what is under them) only when asked.</summary>
    Task<IReadOnlyList<TreeNode>> TreeAsync(bool includeDeleted = false, CancellationToken ct = default);

    // Editing the structure. Each returns the record the engine wrote; engine refusals
    // (NameCollision, InvalidName, ParentDeleted...) arrive as SidecarRpcException.

    Task<RecordDto> CreateSubprojectAsync(string parentId, string name, string subprojectType, CancellationToken ct = default);

    Task<RecordDto> CreateTaskAsync(string parentId, string name, IReadOnlyList<string> categories, CancellationToken ct = default);

    Task<RecordDto> CreateCategoryAsync(string taskId, string name, CancellationToken ct = default);

    /// <summary>A label annotation: folders on disk keep their names.</summary>
    Task<RecordDto> RenameAsync(string recordId, string label, CancellationToken ct = default);

    /// <summary>A deleted annotation: hides the record and its subtree, touches no file.</summary>
    Task<RecordDto> DeleteAsync(string recordId, CancellationToken ct = default);

    Task<RecordDto> RestoreAsync(string recordId, CancellationToken ct = default);

    Task<RecordDto> SetSubprojectTypeAsync(string subprojectId, string subprojectType, CancellationToken ct = default);

    // Metadata (TM4's fps, resolution, frame range...): set on the project, subprojects and
    // tasks, inherited down the tree. Each change is one metadata.<key> annotation.

    /// <summary>The metadata a record sees, with where each value comes from.</summary>
    Task<ResolvedMetadata> MetadataAsync(string recordId, CancellationToken ct = default);

    /// <summary>Set (override) a key from typed text (25, 1920x1080, true...), read by its type.</summary>
    Task<RecordDto> SetMetadataAsync(string recordId, string key, string text, CancellationToken ct = default);

    /// <summary>Set (override) a key to a JSON value as it is (a workflow name, an object...).</summary>
    Task<RecordDto> SetMetadataValueAsync(string recordId, string key, object value, CancellationToken ct = default);

    /// <summary>Drop the record's own value: it inherits again (TM4's reset).</summary>
    Task<RecordDto> UnsetMetadataAsync(string recordId, string key, CancellationToken ct = default);

    // Conflicts: a field two people changed at the same time (latest change wins picked one).

    /// <summary>Conflicts of one record (and everything under it with <paramref name="subtree"/>), or of the whole project when <paramref name="recordId"/> is null.</summary>
    Task<IReadOnlyList<Conflict>> ConflictsAsync(string? recordId = null, bool subtree = false, CancellationToken ct = default);

    /// <summary>Keep one competing value: an annotation of it that supersedes them all.</summary>
    Task<RecordDto> ResolveConflictAsync(string targetId, string field, string annotationId, CancellationToken ct = default);

    Task<IReadOnlyList<WorkVersionDetail>> WorkVersionsAsync(string workId, bool includeDeleted = false, CancellationToken ct = default);

    /// <summary>The publish versions of a work's publish (empty before its first publish).</summary>
    Task<PublishVersionDetailsResult> PublishVersionsAsync(string workId, bool includeDeleted = false, CancellationToken ct = default);

    // Editing works, work versions and publish versions (TM4's right-click menus). Each is an
    // annotation except New Work from File, which copies the file in as a work version.

    /// <summary>TM4's New Work from File; <paramref name="dcc"/> null infers it from the extension.</summary>
    Task<WorkFromFileResult> CreateWorkFromFileAsync(string categoryId, string name, string filePath, string? dcc, string notes, CancellationToken ct = default);

    Task<RecordDto> RenameWorkAsync(string workId, string label, CancellationToken ct = default);

    Task<RecordDto> DeleteWorkAsync(string workId, CancellationToken ct = default);

    Task<RecordDto> RestoreWorkAsync(string workId, CancellationToken ct = default);

    Task<RecordDto> DeleteWorkVersionAsync(string workVersionId, CancellationToken ct = default);

    Task<RecordDto> RestoreWorkVersionAsync(string workVersionId, CancellationToken ct = default);

    Task<RecordDto> DeletePublishVersionAsync(string publishVersionId, CancellationToken ct = default);

    Task<RecordDto> RestorePublishVersionAsync(string publishVersionId, CancellationToken ct = default);

    /// <summary>TM4's Set Live: the live pointer moves to it, forward or back.</summary>
    Task<RecordDto> SetLiveAsync(string publishVersionId, CancellationToken ct = default);

    /// <summary>TM4's Promote.</summary>
    Task<RecordDto> PromoteAsync(string publishVersionId, CancellationToken ct = default);

    /// <summary>Edit a work version's or publish version's notes (a note annotation; a log).</summary>
    Task<RecordDto> AddNoteAsync(string recordId, string text, CancellationToken ct = default);

    Task<IReadOnlyList<NoteEntry>> NotesAsync(string recordId, CancellationToken ct = default);

    Task<IReadOnlyDictionary<string, List<OpenBy>>> WhoHasOpenAsync(
        IReadOnlyCollection<string> workIds, CancellationToken ct = default);

    Task<SearchWorksResult> SearchWorksAsync(string query, int limit = 100, CancellationToken ct = default);

    Task<WorkVersionLocation?> ContextForPathAsync(string absPath, CancellationToken ct = default);

    Task<WorkVersionLocation> OpenWorkVersionAsync(string workVersionId, CancellationToken ct = default);

    /// <summary>Whether the project gets its version numbers from a relay, and whether it answers.</summary>
    Task<RelayStatus> RelayStatusAsync(CancellationToken ct = default);
    // Production trackers (Kitsu): link the project, pull its structure, post publishes.
    // Logins come from the environment or the user's trackers.json, never the project.

    /// <summary>The project's tracker links, this machine's login for each and what is linked.</summary>
    Task<TrackerStatus> TrackerStatusAsync(CancellationToken ct = default);

    /// <summary>Whether this machine has a login for <paramref name="url"/> (never the secret).</summary>
    Task<TrackerCredentials> TrackerCredentialsAsync(string url, string tracker = "kitsu", CancellationToken ct = default);

    /// <summary>Log in; with <paramref name="remember"/> the login goes to the user's trackers.json.</summary>
    Task<TrackerLoginResult> TrackerLoginAsync(string url, string login, string password, string token = "", bool remember = true, string tracker = "kitsu", CancellationToken ct = default);

    /// <summary>The tracker projects this machine's login sees.</summary>
    Task<TrackerProjectsResult> TrackerProjectsAsync(string url, string tracker = "kitsu", CancellationToken ct = default);

    Task<TrackerLinkResult> TrackerLinkAsync(string url, string projectId, bool pushOnPublish, string publishStatus, string tracker = "kitsu", CancellationToken ct = default);

    Task<RecordDto> TrackerUnlinkAsync(string tracker = "kitsu", CancellationToken ct = default);

    /// <summary>Statuses an artist may set on the linked tracker (for the publish status).</summary>
    Task<IReadOnlyList<string>> TrackerStatusesAsync(string tracker = "kitsu", CancellationToken ct = default);

    /// <summary>Pull the linked tracker project; <paramref name="dryRun"/> only says what would change.</summary>
    Task<SyncResult> TrackerSyncAsync(bool dryRun, string tracker = "kitsu", CancellationToken ct = default);

    /// <summary>Post one publish version, or every pending one (null), to its tracker task.</summary>
    Task<IReadOnlyList<PushOutcome>> TrackerPushAsync(string? publishVersionId = null, bool dryRun = false, string tracker = "kitsu", CancellationToken ct = default);

    // Publish workflows (read-only: TDs edit the files). Which one a category uses is the
    // publish_workflow metadata key, set with SetMetadataValueAsync like any metadata.

    /// <summary>The project's workflow files and whether the default is the built-in one.</summary>
    Task<WorkflowList> WorkflowsAsync(CancellationToken ct = default);

    /// <summary>One workflow file's JSON and what reading it found.</summary>
    Task<WorkflowDocument> WorkflowAsync(string name, CancellationToken ct = default);

    /// <summary>Check a saved workflow again (graph, conditions, roles), without a DCC's plugins.</summary>
    Task<WorkflowCheck> CheckWorkflowAsync(string name, CancellationToken ct = default);

    /// <summary>Which workflow publishes under a category (or a work, version... in it) use. A missing file is WorkflowError.</summary>
    Task<WorkflowSelection> SelectedWorkflowAsync(string recordId, CancellationToken ct = default);

    // External seats and the studio's inbox (docs/decisions/0007). A freelancer's publish is a
    // submission, quarantined until a studio machine validates and accepts it.

    /// <summary>The project's submissions in the sidecar's order (oldest first); <paramref name="states"/> null: all.</summary>
    Task<IReadOnlyList<InboxItem>> InboxAsync(IReadOnlyList<string>? states = null, CancellationToken ct = default);

    /// <summary>One submission: its files, who submitted it, its state and the last validation report.</summary>
    Task<InboxSubmission> InboxSubmissionAsync(string submissionId, CancellationToken ct = default);

    /// <summary>Run the category's publish workflow over it (with these plugin folders too): validated, or still quarantined.</summary>
    Task<ValidateResult> ValidateSubmissionAsync(string submissionId, IReadOnlyList<string>? pluginDirs = null, CancellationToken ct = default);

    /// <summary>Publish a validated submission: it becomes the live publish version of its work's publish.</summary>
    Task<AcceptResult> AcceptSubmissionAsync(string submissionId, string? notes = null, CancellationToken ct = default);

    /// <summary>Turn it down; the reason (required) is what the seat sees. Final.</summary>
    Task<InboxSubmission> RejectSubmissionAsync(string submissionId, string reason, CancellationToken ct = default);

    /// <summary>Who is assigned to a task (or every task when null): external seats, usually.</summary>
    Task<IReadOnlyList<Assignment>> AssignmentsAsync(string? taskId = null, bool includeEnded = false, CancellationToken ct = default);

    /// <summary>The seats this machine's user joined (tik seat join); with <paramref name="check"/> each gateway is asked. Needs no project.</summary>
    Task<IReadOnlyList<SeatStatus>> SeatStatusAsync(bool check = true, CancellationToken ct = default);

    /// <summary>
    /// Wait up to <paramref name="waitMs"/> for records written by anyone (DCC panels, other
    /// machines). Returns true when something changed.
    /// </summary>
    Task<bool> WaitForChangesAsync(int waitMs, CancellationToken ct = default);

    // The DCC this hub is attached to (a sidecar served from inside Maya...): null when the hub
    // runs on its own. The dcc.* calls act on that DCC's open scene, on its main thread.

    /// <summary>The DCC the sidecar runs inside, or null. Connects first.</summary>
    Task<DccInfo?> DccAsync(CancellationToken ct = default) => Task.FromResult<DccInfo?>(null);

    Task<DccState> DccStateAsync(CancellationToken ct = default) => throw new NotSupportedException("not attached to a DCC");

    /// <summary>Long poll: returns once the scene changed after <paramref name="since"/>, the DCC asked to raise the hub, or the wait ran out.</summary>
    Task<DccWait> DccWaitAsync(int since, int waitMs, CancellationToken ct = default) => throw new NotSupportedException("not attached to a DCC");

    /// <summary>TM4's Save New Work: the open scene becomes v001 of a new work in the category.</summary>
    Task<DccResult> DccSaveNewWorkAsync(string categoryId, string name, string notes, string? fileFormat, CancellationToken ct = default) =>
        throw new NotSupportedException("not attached to a DCC");

    /// <summary>TM4's Increment Version on the open work.</summary>
    Task<DccResult> DccIncrementVersionAsync(string notes, string? fileFormat, CancellationToken ct = default) =>
        throw new NotSupportedException("not attached to a DCC");

    /// <summary>TM4's Ingest Version: the open scene becomes the next work version of <paramref name="workId"/>.</summary>
    Task<DccResult> DccIngestVersionAsync(string workId, string notes, string? fileFormat, CancellationToken ct = default) =>
        throw new NotSupportedException("not attached to a DCC");

    /// <summary>TM4's Publish Scene on the open work version.</summary>
    Task<DccResult> DccPublishAsync(string notes, CancellationToken ct = default) => throw new NotSupportedException("not attached to a DCC");

    /// <summary>TM4's Load; <paramref name="force"/> drops the scene's unsaved changes.</summary>
    Task<DccResult> DccLoadAsync(string workVersionId, bool force, CancellationToken ct = default) =>
        throw new NotSupportedException("not attached to a DCC");

    /// <summary>TM4's Import or Reference of a file (a publish version's element) into the open scene.</summary>
    Task<DccResult> DccIngestAsync(string path, string? publishVersionId, bool reference, CancellationToken ct = default) =>
        throw new NotSupportedException("not attached to a DCC");
}
