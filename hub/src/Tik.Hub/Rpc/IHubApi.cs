namespace Tik.Hub.Rpc;

/// <summary>
/// What the view models need from the engine. <see cref="SidecarHubApi"/> implements it over
/// the sidecar; tests use a fake.
/// </summary>
public interface IHubApi : IAsyncDisposable
{
    /// <summary>Open a project root. Later calls act on it.</summary>
    Task<OpenProjectResult> OpenProjectAsync(string projectRoot, CancellationToken ct = default);

    Task<IReadOnlyList<TreeNode>> TreeAsync(CancellationToken ct = default);

    Task<IReadOnlyList<VersionDetail>> VersionsAsync(string workId, CancellationToken ct = default);

    Task<PublishDetailsResult> PublishesAsync(string productId, CancellationToken ct = default);

    Task<IReadOnlyDictionary<string, List<OpenBy>>> WhoHasOpenAsync(
        IReadOnlyCollection<string> workIds, CancellationToken ct = default);

    Task<SearchWorksResult> SearchWorksAsync(string query, int limit = 100, CancellationToken ct = default);

    Task<VersionLocation?> ContextForPathAsync(string absPath, CancellationToken ct = default);

    Task<VersionLocation> OpenVersionAsync(string versionId, CancellationToken ct = default);

    /// <summary>
    /// Wait up to <paramref name="waitMs"/> for records written by anyone (DCC panels, other
    /// machines). Returns true when something changed.
    /// </summary>
    Task<bool> WaitForChangesAsync(int waitMs, CancellationToken ct = default);
}
