namespace Tik.Hub.Rpc;

/// <summary>
/// What the view models need from the engine. <see cref="SidecarHubApi"/> implements it over
/// the sidecar; tests use a fake.
/// </summary>
public interface IHubApi : IAsyncDisposable
{
    /// <summary>Open a project root. Later calls act on it.</summary>
    Task<OpenProjectResult> OpenProjectAsync(string projectRoot, CancellationToken ct = default);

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

    Task<IReadOnlyList<WorkVersionDetail>> WorkVersionsAsync(string workId, CancellationToken ct = default);

    /// <summary>The publish versions of a work's publish (empty before its first publish).</summary>
    Task<PublishVersionDetailsResult> PublishVersionsAsync(string workId, CancellationToken ct = default);

    Task<IReadOnlyDictionary<string, List<OpenBy>>> WhoHasOpenAsync(
        IReadOnlyCollection<string> workIds, CancellationToken ct = default);

    Task<SearchWorksResult> SearchWorksAsync(string query, int limit = 100, CancellationToken ct = default);

    Task<WorkVersionLocation?> ContextForPathAsync(string absPath, CancellationToken ct = default);

    Task<WorkVersionLocation> OpenWorkVersionAsync(string workVersionId, CancellationToken ct = default);

    /// <summary>
    /// Wait up to <paramref name="waitMs"/> for records written by anyone (DCC panels, other
    /// machines). Returns true when something changed.
    /// </summary>
    Task<bool> WaitForChangesAsync(int waitMs, CancellationToken ct = default);
}
