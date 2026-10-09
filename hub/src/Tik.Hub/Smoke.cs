using System.Reflection;
using Tik.Hub.Rpc;

namespace Tik.Hub;

/// <summary>
/// <c>Tik.Hub --smoke PROJECT_ROOT</c>: connect to (or start) the sidecar, open the project,
/// read its tree, close, exit 0. No window. The installers' CI smoke tests run it to prove
/// the installed hub finds its Python and engine.
/// </summary>
public static class Smoke
{
    public static string HubVersion =>
        typeof(Smoke).Assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion
            .Split('+')[0]
        ?? typeof(Smoke).Assembly.GetName().Version?.ToString()
        ?? "unknown";

    public static async Task<int> RunAsync(
        SidecarOptions options, string? projectRoot, TextWriter output, TextWriter error, TimeSpan? timeout = null)
    {
        if (string.IsNullOrWhiteSpace(projectRoot))
        {
            error.WriteLine("--smoke needs a project root");
            return 2;
        }
        using var cts = new CancellationTokenSource(timeout ?? TimeSpan.FromSeconds(90));
        var api = new SidecarHubApi(options);
        try
        {
            var hello = await api.ConnectAsync(cts.Token);
            var opened = await api.OpenProjectAsync(projectRoot, cts.Token);
            var tree = await api.TreeAsync(false, cts.Token);
            var project = opened.Projects.FirstOrDefault();
            output.WriteLine(
                $"smoke ok: hub {HubVersion}, engine {hello.EngineVersion} on Python {hello.PythonVersion} " +
                $"({(api.Connection?.Owned == true ? "started" : "attached to")} sidecar pid {hello.Pid}), " +
                $"project {projectRoot} with {tree.Count} tree nodes" +
                (project is null ? "" : $", {project.Kind} {project.Id}"));
            return 0;
        }
        catch (Exception ex) when (ex is SidecarException or OperationCanceledException or IOException)
        {
            error.WriteLine($"smoke failed: {ex.Message}");
            return 1;
        }
        finally
        {
            await api.DisposeAsync();
        }
    }
}
