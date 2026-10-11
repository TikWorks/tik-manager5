using System.Diagnostics;
using System.Text.Json;
using Tik.Hub.Rpc;
using Tik.Hub.Services;

namespace Tik.Hub.Tests;

/// <summary>Finds the engine checkout and a Python that can run it, for the real-sidecar tests.</summary>
public static class Engine
{
    private static readonly Lazy<(string? Python, string? RepoRoot, string Why)> Found = new(Find);

    public static string? Python => Found.Value.Python;
    public static string? RepoRoot => Found.Value.RepoRoot;
    public static string? EngineSrc => RepoRoot is null ? null : Path.Combine(RepoRoot, "src");
    public static string WhyMissing => Found.Value.Why;

    /// <summary>
    /// TIK_HUB_TEST_PYTHON wins; otherwise the nearest <c>.venv</c> above the checkout
    /// (<c>bin/python</c> or <c>Scripts/python.exe</c>).
    /// </summary>
    private static (string?, string?, string) Find()
    {
        string? repo = null;
        for (var dir = new DirectoryInfo(AppContext.BaseDirectory); dir is not null; dir = dir.Parent)
        {
            if (File.Exists(Path.Combine(dir.FullName, "pyproject.toml")) && Directory.Exists(Path.Combine(dir.FullName, "src", "tik_manager5")))
            {
                repo = dir.FullName;
                break;
            }
        }
        if (repo is null)
            return (null, null, "the tik-manager5 checkout was not found above the test binaries");
        var fromEnv = Environment.GetEnvironmentVariable("TIK_HUB_TEST_PYTHON");
        if (!string.IsNullOrEmpty(fromEnv))
            return (fromEnv, repo, "");
        for (var dir = new DirectoryInfo(repo); dir is not null; dir = dir.Parent)
        {
            foreach (var candidate in new[] { Path.Combine(".venv", "bin", "python"), Path.Combine(".venv", "Scripts", "python.exe") })
            {
                var path = Path.Combine(dir.FullName, candidate);
                if (File.Exists(path))
                    return (path, repo, "");
            }
        }
        return (null, repo, "no Python found: set TIK_HUB_TEST_PYTHON or create .venv with the engine installed");
    }

    public static void SkipIfMissing() => Skip.If(Python is null, WhyMissing);

    public static SidecarOptions Options(string runtimeDir) => new()
    {
        Python = Python!,
        EnginePath = EngineSrc,
        RuntimeDir = runtimeDir,
        AllowAttach = false,
        IdleTimeoutSeconds = 120,
    };

    /// <summary>Run Python with the checkout's src on PYTHONPATH; returns stdout, throws on failure.</summary>
    public static string Run(params string[] args)
    {
        var start = new ProcessStartInfo(Python!)
        {
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            UseShellExecute = false,
        };
        foreach (var a in args)
            start.ArgumentList.Add(a);
        start.Environment["PYTHONPATH"] = EngineSrc;
        start.Environment["PYTHONIOENCODING"] = "utf-8";
        using var p = Process.Start(start)!;
        var stdout = p.StandardOutput.ReadToEndAsync();
        var stderr = p.StandardError.ReadToEndAsync();
        if (!p.WaitForExit(120_000))
        {
            p.Kill(true);
            throw new TimeoutException($"python {string.Join(' ', args)} timed out");
        }
        if (p.ExitCode != 0)
            throw new InvalidOperationException($"python {string.Join(' ', args)} failed ({p.ExitCode}):\n{stderr.Result}\n{stdout.Result}");
        return stdout.Result;
    }

    public static string SampleScript => Path.Combine(AppContext.BaseDirectory, "sample_project.py");

    /// <summary>Build the sample project (sample_project.py) at <paramref name="root"/>.</summary>
    public static JsonElement BuildSample(string root) =>
        JsonDocument.Parse(Run(SampleScript, "build", root).Trim()).RootElement.Clone();

    public static void Heartbeat(string root) => Run(SampleScript, "heartbeat", root);

    /// <summary>Workflow files, a selection and a publish version the anim workflow made (sample_project.py workflows).</summary>
    public static JsonElement SampleWorkflows(string root) =>
        JsonDocument.Parse(Run(SampleScript, "workflows", root).Trim()).RootElement.Clone();

    /// <summary>Another artist's DCC increments the work and publishes twice (sample_project.py dcc).</summary>
    public static JsonElement DccSession(string root, string workId) =>
        JsonDocument.Parse(Run(SampleScript, "dcc", root, workId).Trim()).RootElement.Clone();

    /// <summary>
    /// Arda and Anil change <paramref name="field"/> of a record at the same time, on machines
    /// that had not synced (sample_project.py conflict). Values are JSON.
    /// </summary>
    public static JsonElement Conflict(string root, string recordId, string field, string ardaJson, string anilJson) =>
        JsonDocument.Parse(Run(SampleScript, "conflict", root, recordId, field, ardaJson, anilJson).Trim()).RootElement.Clone();

    /// <summary>
    /// A real gateway serves the sample; two freelancers join and submit three publishes, one
    /// validated by the studio (sample_project.py inbox). <paramref name="state"/> keeps the
    /// gateway's database, the studio's plugins, the seats file and Jane's sandbox.
    /// </summary>
    public static JsonElement SampleInbox(string root, string state) =>
        JsonDocument.Parse(Run(SampleScript, "inbox", root, state).Trim()).RootElement.Clone();

    /// <summary>Serve the sample's gateway again (Jane pulls first) until disposed (sample_project.py gateway).</summary>
    public static RunningProcess ServeGateway(string state)
    {
        var start = new ProcessStartInfo(Python!)
        {
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            RedirectStandardInput = true,
            UseShellExecute = false,
        };
        foreach (var a in new[] { SampleScript, "gateway", state })
            start.ArgumentList.Add(a);
        start.Environment["PYTHONPATH"] = EngineSrc;
        start.Environment["PYTHONIOENCODING"] = "utf-8";
        var p = Process.Start(start)!;
        var stderr = p.StandardError.ReadToEndAsync();
        var ready = p.StandardOutput.ReadLineAsync();
        if (!ready.Wait(60_000) || ready.Result is null)
        {
            p.Kill(true);
            throw new InvalidOperationException($"the gateway did not start: {stderr.Result}");
        }
        return new RunningProcess(p, JsonDocument.Parse(ready.Result).RootElement.Clone());
    }

    /// <summary><c>tik ...</c> through <c>tik_manager5.cli.main</c>.</summary>
    public static string Tik(params string[] args) =>
        Run(["-c", "import sys; from tik_manager5.cli import main; sys.exit(main(sys.argv[1:]))", .. args]);
}

/// <summary>A background Python process that stops when its stdin closes (or is killed on dispose).</summary>
public sealed class RunningProcess(Process process, JsonElement ready) : IDisposable
{
    public JsonElement Ready { get; } = ready;

    public void Dispose()
    {
        try
        {
            process.StandardInput.Close();
            if (!process.WaitForExit(10_000))
                process.Kill(true);
        }
        catch (InvalidOperationException)
        {
        }
        process.Dispose();
    }
}

/// <summary>A temporary folder removed on dispose.</summary>
public sealed class TempDir : IDisposable
{
    public TempDir()
    {
        Path = System.IO.Path.Combine(System.IO.Path.GetTempPath(), "tik-hub-tests", Guid.NewGuid().ToString("N")[..12]);
        Directory.CreateDirectory(Path);
    }

    public string Path { get; }

    public string Sub(string name) => System.IO.Path.Combine(Path, name);

    public void Dispose()
    {
        try
        {
            Directory.Delete(Path, recursive: true);
        }
        catch (IOException)
        {
        }
        catch (UnauthorizedAccessException)
        {
        }
    }
}

/// <summary>Builders for protocol shapes.</summary>
public static class Make
{
    private static int _seq;

    public static string Id()
    {
        var n = Interlocked.Increment(ref _seq);
        return $"01a0db4d-0000-7000-8000-{n:000000000000}";
    }

    public static TreeNode Node(string kind, string? parent, string label, string type = "", string? id = null, bool deleted = false) =>
        new(id ?? Id(), kind, parent, label, label, type, null, deleted);

    public static RecordDto Record(string kind, string? parent, object body, string? id = null, string createdAt = "2026-09-26T10:00:00Z") =>
        new(kind, id ?? Id(), parent, 1, "arda", createdAt, "ws1",
            JsonSerializer.SerializeToElement(body, SidecarClient.Json),
            JsonSerializer.SerializeToElement(new { }));

    public static WorkVersionDetail WorkVersion(string workId, int number, string createdAt = "2026-09-26T10:00:00Z", string? thumb = null, string? absPath = null) =>
        new(Record("work_version", workId, new { number, author = "arda", notes = $"note {number}", scenePath = $"a/main_v{number:000}.ma", fileFormat = ".ma", dccVersion = "2025" }, createdAt: createdAt),
            absPath ?? $"/jobs/demo/a/main_v{number:000}.ma", true, thumb, null, false, false);

    /// <summary>TM4's five structure templates as project.templates gives them.</summary>
    public static List<ProjectTemplate> Tm4Templates()
    {
        string[] categories = ["Model", "Assembly", "LookDev", "Rig", "Animation", "Layout", "Lighting", "Fx", "Comp", "Temp", "Garbage"];
        Dictionary<string, string> Settings(string mode) => new() { ["resolution"] = "1920x1080", ["fps"] = "25", ["mode"] = mode };
        TemplatePreviewRow Main() => new(0, "task", "main", Categories: [.. categories]);
        List<TemplatePreviewRow> Assets(string? mode) =>
        [
            new(0, "subproject", "Assets", "global", mode is null ? [] : new() { ["mode"] = mode }),
            .. new[] { "Characters", "Props", "Environment", "Vehicles" }.Select(n => new TemplatePreviewRow(1, "subproject", n, "asset", [])),
        ];
        ProjectTemplate T(string id, string name, string description, Dictionary<string, string> metadata, List<TemplatePreviewRow> rows)
        {
            rows.Add(Main());
            var subs = rows.Count(r => r.Kind == "subproject");
            return new(id, name, description, "builtin", null, metadata, new TemplateTask("main", [.. categories]),
                new() { ["subproject"] = subs, ["task"] = 1, ["category"] = 11 },
                $"{subs} subproject{(subs == 1 ? "" : "s")}, 1 task, 11 categories", rows);
        }
        return
        [
            T("empty", "Empty Project", "No subprojects and no project settings: the main task alone.", [], []),
            T("simple", "Simple Project", "No subprojects; 1920x1080 at 25 fps, mode global.", Settings("global"), []),
            T("asset_only", "Asset Project", "Assets with Characters, Props, Environment and Vehicles; mode asset.", Settings("asset"), Assets(null)),
            T("asset_shot", "Asset-Shot Project", "Assets (Characters, Props, Environment, Vehicles) and Shots.", Settings("global"),
                [.. Assets("asset"), new(0, "subproject", "Shots", "shot", new() { ["mode"] = "shot" })]),
            T("asset_sequence", "Asset-Sequence Project", "Assets (Characters, Props, Environment, Vehicles) and Sequences.", Settings("global"),
                [.. Assets("asset"), new(0, "subproject", "Sequences", "shot", new() { ["mode"] = "shot" })]),
        ];
    }

    public static OpenBy Presence(string name, string state, string dcc = "maya", string since = "2026-09-26T10:02:00Z", int? number = null) =>
        new($"{name.ToLowerInvariant()}@ws", name.ToLowerInvariant(), name, "ws-" + name.ToLowerInvariant(), 42, since, since, 1, state,
            number is null ? null : Id(), number, dcc);
}

/// <summary>An in-memory <see cref="IHubApi"/>.</summary>
public sealed class FakeHubApi : IHubApi
{
    public string Root { get; set; } = "/jobs/demo";
    public List<TreeNode> Nodes { get; } = [];
    public Dictionary<string, List<WorkVersionDetail>> WorkVersions { get; } = [];
    public Dictionary<string, PublishVersionDetailsResult> PublishVersions { get; } = [];
    public Dictionary<string, List<OpenBy>> Presence { get; } = [];
    public Dictionary<string, WorkVersionLocation> Locations { get; } = [];
    public List<string> Calls { get; } = [];
    public bool IsProject { get; set; } = true;
    public RelayStatus Relay { get; set; } = RelayStatus.Off;

    public Task<RelayStatus> RelayStatusAsync(CancellationToken ct = default)
    {
        Calls.Add("relay.status");
        return Task.FromResult(Relay);
    }

    public Task<OpenProjectResult> OpenProjectAsync(string projectRoot, CancellationToken ct = default)
    {
        Calls.Add($"open {projectRoot}");
        // The project record is the project node in Nodes, so new subprojects land under it.
        var node = Nodes.FirstOrDefault(n => n.Kind == "project");
        var projects = IsProject ? new List<RecordDto> { Make.Record("project", null, new { name = node?.Name ?? "Demo" }, id: node?.Id) } : [];
        return Task.FromResult(new OpenProjectResult("p-1", projectRoot, projectRoot + "/.tik", "arda@ws1", new Principal("arda", "Arda", "user"), projects));
    }

    public Task<IReadOnlyList<TreeNode>> TreeAsync(bool includeDeleted = false, CancellationToken ct = default) =>
        Task.FromResult<IReadOnlyList<TreeNode>>(Nodes.ToList());

    // New Project and Import TM4 Project: folders that exist and are not empty refuse a project.
    public HashSet<string> BusyFolders { get; } = new(StringComparer.Ordinal);
    public List<(string Root, string Name, IReadOnlyDictionary<string, string> Metadata, string? Template)> CreatedProjects { get; } = [];

    public Task<NewProjectCheck> CheckNewProjectAsync(string parentFolder, string name, CancellationToken ct = default)
    {
        Calls.Add($"check {parentFolder} {name}");
        name = name.Trim();
        var folder = name.Replace(':', '_').Replace('?', '_');
        var root = $"{parentFolder.TrimEnd('/')}/{folder}";
        NewProjectCheck Refuse(string code, string problem) => new(false, name, folder, root, folder != name, code, problem);
        if (name.Length == 0)
            return Task.FromResult(Refuse("empty_name", "Enter a project name."));
        if (BusyFolders.Contains(root))
            return Task.FromResult(Refuse("not_empty", $"{root} already exists and is not empty. Pick another name, or empty the folder."));
        return Task.FromResult(new NewProjectCheck(true, name, folder, root, folder != name, null, null));
    }

    /// <summary>project.templates: TM4's five, as the engine describes them.</summary>
    public TemplateList Templates { get; set; } = new(Make.Tm4Templates(), "empty", [], "/home/arda/.config/tik/templates", []);

    public Exception? TemplatesFail { get; set; }

    public Task<TemplateList> ProjectTemplatesAsync(CancellationToken ct = default)
    {
        Calls.Add("project.templates");
        return TemplatesFail is null ? Task.FromResult(Templates) : Task.FromException<TemplateList>(TemplatesFail);
    }

    public async Task<CreatedProject> CreateProjectAsync(string parentFolder, string name, IReadOnlyDictionary<string, string> metadata, string? template = null, CancellationToken ct = default)
    {
        var check = await CheckNewProjectAsync(parentFolder, name, ct);
        if (!check.Ok)
            throw new SidecarRpcException(-32007, check.Problem!, "ProjectNotCreated", null);
        var chosen = template is null ? null : Templates.Templates.FirstOrDefault(t => t.Id == template || t.Name == template)
            ?? throw new SidecarRpcException(-32007, $"There is no template “{template}”.", "InvalidTemplate", null);
        Calls.Add(chosen is null ? $"create {check.ProjectRoot}" : $"create {check.ProjectRoot} from {chosen.Id}");
        CreatedProjects.Add((check.ProjectRoot!, check.Name, metadata, chosen?.Id));
        BusyFolders.Add(check.ProjectRoot!);
        var project = Make.Record("project", null, new { name = check.Name });
        // The template's tree becomes the fake project's, so opening it shows it.
        if (chosen is not null)
        {
            Nodes.Clear();
            var root = Make.Node("project", null, check.Name, id: project.Id);
            Nodes.Add(root);
            var parents = new Dictionary<int, string> { [-1] = root.Id };
            foreach (var row in chosen.Preview ?? [])
            {
                var parent = row.Kind == "task" && row.Depth == 0 ? root.Id : parents[row.Depth - 1];
                var node = Make.Node(row.Kind, parent, row.Name, row.Type ?? "");
                Nodes.Add(node);
                if (row.Kind == "subproject")
                    parents[row.Depth] = node.Id;
                foreach (var category in row.Categories ?? [])
                    Nodes.Add(Make.Node("category", node.Id, category));
            }
        }
        return new CreatedProject(check.ProjectRoot!, check.ProjectRoot + "/.tik", project, [], chosen, []);
    }

    public List<(string Name, string Description, bool Overwrite)> SavedTemplates { get; } = [];

    public Task<SavedTemplate> SaveTemplateAsync(string name, string description = "", bool overwrite = false, CancellationToken ct = default)
    {
        var id = name.Trim().ToLowerInvariant().Replace(' ', '_');
        Calls.Add($"save_template {name}");
        if (!overwrite && (SavedTemplates.Any(t => t.Name == name) || Templates.Templates.Any(t => t.Id == id)))
            throw new SidecarRpcException(-32007, $"A template named “{name}” already exists ({Templates.UserFolder}/{id}.json). Pick another name, or replace it.", "InvalidTemplate", null);
        SavedTemplates.Add((name, description, overwrite));
        var template = new ProjectTemplate(id, name, description, "user", $"{Templates.UserFolder}/{id}.json", [], null,
            new() { ["subproject"] = Nodes.Count(n => n.Kind == "subproject"), ["task"] = 1, ["category"] = 11 },
            $"{Nodes.Count(n => n.Kind == "subproject")} subprojects, 1 task, 11 categories");
        return Task.FromResult(new SavedTemplate(template.Source!, template));
    }

    public Tm4Preview? Tm4Preview { get; set; }
    public List<Tm4ImportStatus> Tm4Statuses { get; } = [];

    public Task<Tm4Preview> PreviewTm4Async(string tm4Path, CancellationToken ct = default)
    {
        Calls.Add($"tm4.preview {tm4Path}");
        if (Tm4Preview is null)
            throw new SidecarRpcException(-32007, $"{tm4Path} is not a Tik Manager 4 project: it has no tikDatabase/project_structure.json.", "NotATM4Project", null);
        return Task.FromResult(Tm4Preview with { Tm4Path = tm4Path, ProjectRoot = tm4Path });
    }

    public Task<Tm4ImportStatus> StartTm4ImportAsync(string tm4Path, CancellationToken ct = default)
    {
        Calls.Add($"tm4.import {tm4Path}");
        return Tm4ImportStatusAsync("j-1", ct);
    }

    public Task<Tm4ImportStatus> Tm4ImportStatusAsync(string job, CancellationToken ct = default)
    {
        var next = Tm4Statuses[0];
        if (Tm4Statuses.Count > 1)
            Tm4Statuses.RemoveAt(0);
        return Task.FromResult(next);
    }

    // Structure edits: in memory, with the engine's sibling-label rule.
    private RecordDto Write(string kind, string? parentId, object body)
    {
        var record = Make.Record(kind, parentId, body);
        Calls.Add($"{kind} {parentId}");
        return record;
    }

    private void CheckFree(string? parentId, string kind, string name, string? exceptId = null)
    {
        var hit = Nodes.FirstOrDefault(n => n.ParentId == parentId && n.Kind == kind && !n.Deleted && n.Id != exceptId
            && string.Equals(n.Label, name, StringComparison.OrdinalIgnoreCase));
        if (hit is not null)
            throw new SidecarRpcException(-32006, $"there is already a {kind} named '{hit.Label}' here", "NameCollision", null);
    }

    private TreeNode Add(string kind, string parentId, string name, string type = "")
    {
        CheckFree(parentId, kind, name);
        var node = Make.Node(kind, parentId, name, type);
        Nodes.Add(node);
        return node;
    }

    private void Replace(string id, Func<TreeNode, TreeNode> change)
    {
        var i = Nodes.FindIndex(n => n.Id == id);
        Nodes[i] = change(Nodes[i]);
    }

    public Task<RecordDto> CreateSubprojectAsync(string parentId, string name, string subprojectType, CancellationToken ct = default)
    {
        var node = Add("subproject", parentId, name, subprojectType);
        Calls.Add($"create.subproject {name} {subprojectType}");
        return Task.FromResult(Make.Record("subproject", parentId, new { name, subprojectType }, id: node.Id));
    }

    public Task<RecordDto> CreateTaskAsync(string parentId, string name, IReadOnlyList<string> categories, CancellationToken ct = default)
    {
        var node = Add("task", parentId, name);
        foreach (var c in categories)
            Add("category", node.Id, c);
        Calls.Add($"create.task {name} {string.Join(",", categories)}");
        return Task.FromResult(Make.Record("task", parentId, new { name }, id: node.Id));
    }

    public Task<RecordDto> CreateCategoryAsync(string taskId, string name, CancellationToken ct = default)
    {
        var node = Add("category", taskId, name);
        Calls.Add($"create.category {name}");
        return Task.FromResult(Make.Record("category", taskId, new { name }, id: node.Id));
    }

    public Task<RecordDto> RenameAsync(string recordId, string label, CancellationToken ct = default)
    {
        var node = Nodes.First(n => n.Id == recordId);
        CheckFree(node.ParentId, node.Kind, label, recordId);
        Replace(recordId, n => n with { Label = label });
        return Task.FromResult(Write("annotation", recordId, new { field = "label", value = label }));
    }

    public Task<RecordDto> DeleteAsync(string recordId, CancellationToken ct = default)
    {
        Replace(recordId, n => n with { Deleted = true });
        return Task.FromResult(Write("annotation", recordId, new { field = "deleted", value = true }));
    }

    public Task<RecordDto> RestoreAsync(string recordId, CancellationToken ct = default)
    {
        var node = Nodes.First(n => n.Id == recordId);
        CheckFree(node.ParentId, node.Kind, node.Label, recordId);
        Replace(recordId, n => n with { Deleted = false });
        return Task.FromResult(Write("annotation", recordId, new { field = "deleted", value = false }));
    }

    public Task<RecordDto> SetSubprojectTypeAsync(string subprojectId, string subprojectType, CancellationToken ct = default)
    {
        Replace(subprojectId, n => n with { Type = subprojectType });
        return Task.FromResult(Write("annotation", subprojectId, new { field = "subproject_type", value = subprojectType }));
    }

    /// <summary>Conflicts the fake reports (conflicts.list); nodes carry their fields as flags.</summary>
    public List<Conflict> Conflicts { get; } = [];

    /// <summary>A concurrent rename of <paramref name="id"/>: <paramref name="shown"/> is shown, both compete.</summary>
    public Conflict AddLabelConflict(string id, string shown, string shownBy, string other, string otherBy)
    {
        var node = Nodes.First(n => n.Id == id);
        string Q(string s) => $"“{s}”";
        var conflict = new Conflict(id, node.Kind, node.ParentId, shown, ["Demo", shown], false, "label", null, Make.Id(),
            [
                new ConflictValue(Make.Id(), JsonSerializer.SerializeToElement(shown), shownBy, "ws1", true, Q(shown)),
                new ConflictValue(Make.Id(), JsonSerializer.SerializeToElement(other), otherBy, "ws2", false, Q(other)),
            ],
            $"Renamed to {Q(shown)} by {shownBy} and to {Q(other)} by {otherBy} at the same time; showing {Q(shown)}.");
        conflict = conflict with { ShownId = conflict.Values[0].AnnotationId };
        Conflicts.Add(conflict);
        Replace(id, n => n with { Label = shown, Conflicts = [.. n.Conflicts ?? [], "label"] });
        return conflict;
    }

    public Task<IReadOnlyList<Conflict>> ConflictsAsync(string? recordId = null, bool subtree = false, CancellationToken ct = default)
    {
        Calls.Add($"conflicts.list {recordId}");
        return Task.FromResult<IReadOnlyList<Conflict>>(Conflicts.Where(c => recordId is null || c.TargetId == recordId).ToList());
    }

    public Task<RecordDto> ResolveConflictAsync(string targetId, string field, string annotationId, CancellationToken ct = default)
    {
        var conflict = Conflicts.First(c => c.TargetId == targetId && c.Field == field);
        var chosen = conflict.Values.First(v => v.AnnotationId == annotationId);
        Calls.Add($"conflicts.resolve {field}={chosen.Value}");
        Conflicts.Remove(conflict);
        Replace(targetId, n => n with
        {
            Label = field == "label" ? chosen.Value.GetString()! : n.Label,
            Conflicts = (n.Conflicts ?? []).Where(f => f != field).ToList(),
        });
        return Task.FromResult(Write("annotation", targetId, new { field, value = chosen.Value }));
    }

    /// <summary>Metadata set on each record, as text: record id -> key -> text.</summary>
    public Dictionary<string, Dictionary<string, string>> Metadata { get; } = [];

    public List<MetadataDefinition> MetadataDefinitions { get; } =
    [
        new("fps", "float", JsonSerializer.SerializeToElement(24.0), "24"),
        new("start_frame", "integer", JsonSerializer.SerializeToElement(1001), "1001"),
        new("end_frame", "integer", JsonSerializer.SerializeToElement(1100), "1100"),
    ];

    /// <summary>Nearest value wins, from the record (a category: its task) up to the project.</summary>
    public Task<ResolvedMetadata> MetadataAsync(string recordId, CancellationToken ct = default)
    {
        Calls.Add($"metadata.get {recordId}");
        var byId = Nodes.ToDictionary(n => n.Id);
        var owner = byId[recordId];
        if (owner.Kind == "category")
            owner = byId[owner.ParentId!];
        var chain = new List<TreeNode>();
        for (var n = owner; n is not null; n = n.ParentId is null ? null : byId.GetValueOrDefault(n.ParentId))
            chain.Add(n);
        var found = new Dictionary<string, List<(TreeNode Holder, string Text)>>();
        foreach (var holder in chain)
        {
            foreach (var (key, text) in Metadata.GetValueOrDefault(holder.Id) ?? [])
                (found.TryGetValue(key, out var l) ? l : found[key] = []).Add((holder, text));
        }
        var items = new List<MetadataItem>();
        foreach (var (key, list) in found.OrderBy(k => k.Key, StringComparer.Ordinal))
        {
            var (holder, text) = list[0];
            var overridden = holder.Id == recordId;
            var above = overridden ? list.Skip(1).FirstOrDefault() : list[0];
            var source = new MetadataSource(holder.Id, holder.Kind, holder.Label);
            MetadataSource? from = above.Holder is null ? null : new(above.Holder.Id, above.Holder.Kind, above.Holder.Label);
            items.Add(new MetadataItem(key, Element(text), text, "string", source, overridden,
                Element(above.Text), above.Text ?? "", from, false, MetadataDefinitions.Any(d => d.Key == key)));
        }
        return Task.FromResult(new ResolvedMetadata(recordId, owner.Id, items, MetadataDefinitions));
    }

    /// <summary>A stored text as its JSON value: an object stays an object, anything else is a string.</summary>
    private static JsonElement Element(string? text) =>
        text is not null && text.StartsWith('{') ? JsonDocument.Parse(text).RootElement.Clone() : JsonSerializer.SerializeToElement(text);

    public Task<RecordDto> SetMetadataValueAsync(string recordId, string key, object value, CancellationToken ct = default)
    {
        var text = value is string s ? s : JsonSerializer.Serialize(value);
        Calls.Add($"metadata.set {key}={text}");
        (Metadata.TryGetValue(recordId, out var m) ? m : Metadata[recordId] = [])[key] = text;
        return Task.FromResult(Write("annotation", recordId, new { field = "metadata." + key, value }));
    }

    public Task<RecordDto> SetMetadataAsync(string recordId, string key, string text, CancellationToken ct = default)
    {
        Calls.Add($"metadata.set {key}={text}");
        if (key == "start_frame" && !int.TryParse(text, out _))
            throw new SidecarRpcException(-32007, "start_frame must be a whole number, not '" + text + "'", "InvalidMetadata", null);
        (Metadata.TryGetValue(recordId, out var m) ? m : Metadata[recordId] = [])[key] = text;
        return Task.FromResult(Write("annotation", recordId, new { field = "metadata." + key, value = text }));
    }

    public Task<RecordDto> UnsetMetadataAsync(string recordId, string key, CancellationToken ct = default)
    {
        Calls.Add($"metadata.unset {key}");
        Metadata.GetValueOrDefault(recordId)?.Remove(key);
        return Task.FromResult(Write("annotation", recordId, new { field = "metadata." + key, value = (string?)null }));
    }

    public Task<IReadOnlyList<WorkVersionDetail>> WorkVersionsAsync(string workId, bool includeDeleted = false, CancellationToken ct = default)
    {
        Calls.Add($"work_versions {workId}");
        var found = WorkVersions.TryGetValue(workId, out var v) ? v : [];
        return Task.FromResult<IReadOnlyList<WorkVersionDetail>>(found.Where(d => includeDeleted || !d.Deleted).ToList());
    }

    /// <summary>Keyed by work id, as <c>publish_versions.details</c> is.</summary>
    public Task<PublishVersionDetailsResult> PublishVersionsAsync(string workId, bool includeDeleted = false, CancellationToken ct = default)
    {
        Calls.Add($"publish_versions {workId}");
        if (!PublishVersions.TryGetValue(workId, out var p))
            return Task.FromResult(PublishVersionDetailsResult.Empty);
        return Task.FromResult(p with { PublishVersions = p.PublishVersions.Where(d => includeDeleted || !d.Deleted).ToList() });
    }

    // Works and versions: in memory, enough for the view model tests.
    public Task<WorkFromFileResult> CreateWorkFromFileAsync(string categoryId, string name, string filePath, string? dcc, string notes, CancellationToken ct = default)
    {
        Calls.Add($"works.create_from_file {name} {Path.GetFileName(filePath)} {dcc}");
        var category = Nodes.First(n => n.Id == categoryId);
        var task = Nodes.First(n => n.Id == category.ParentId);
        var full = name.Length == 0 ? $"{task.Name}_{category.Name}" : $"{task.Name}_{category.Name}_{name}";
        dcc ??= "standalone";
        var work = Nodes.FirstOrDefault(n => n.Kind == "work" && n.ParentId == categoryId && !n.Deleted && n.Name == full && n.Type == dcc);
        var created = work is null;
        if (work is null)
        {
            work = Make.Node("work", categoryId, full, dcc);
            Nodes.Add(work);
        }
        var list = WorkVersions.TryGetValue(work.Id, out var v) ? v : WorkVersions[work.Id] = [];
        var detail = Make.WorkVersion(work.Id, list.Count + 1);
        list.Add(detail);
        return Task.FromResult(new WorkFromFileResult(Make.Record("work", categoryId, new { name = full, dcc }, id: work.Id), detail.Record, created));
    }

    public Task<RecordDto> RenameWorkAsync(string workId, string label, CancellationToken ct = default) => RenameAsync(workId, label, ct);

    public Task<RecordDto> DeleteWorkAsync(string workId, CancellationToken ct = default) => DeleteAsync(workId, ct);

    public Task<RecordDto> RestoreWorkAsync(string workId, CancellationToken ct = default) => RestoreAsync(workId, ct);

    private Task<RecordDto> SetVersionDeleted(string id, bool deleted)
    {
        foreach (var list in WorkVersions.Values)
        {
            var i = list.FindIndex(d => d.Record.Id == id);
            if (i >= 0)
                list[i] = list[i] with { Deleted = deleted };
        }
        foreach (var key in PublishVersions.Keys.ToList())
        {
            var p = PublishVersions[key];
            PublishVersions[key] = p with { PublishVersions = p.PublishVersions.Select(d => d.Record.Id == id ? d with { Deleted = deleted } : d).ToList() };
        }
        return Task.FromResult(Write("annotation", id, new { field = "deleted", value = deleted }));
    }

    public Task<RecordDto> DeleteWorkVersionAsync(string workVersionId, CancellationToken ct = default) => SetVersionDeleted(workVersionId, true);

    public Task<RecordDto> RestoreWorkVersionAsync(string workVersionId, CancellationToken ct = default) => SetVersionDeleted(workVersionId, false);

    public Task<RecordDto> DeletePublishVersionAsync(string publishVersionId, CancellationToken ct = default) => SetVersionDeleted(publishVersionId, true);

    public Task<RecordDto> RestorePublishVersionAsync(string publishVersionId, CancellationToken ct = default) => SetVersionDeleted(publishVersionId, false);

    private Task<RecordDto> Point(string id, bool live)
    {
        foreach (var key in PublishVersions.Keys.ToList())
        {
            var p = PublishVersions[key];
            if (p.PublishVersions.All(d => d.Record.Id != id))
                continue;
            PublishVersions[key] = live
                ? p with { LiveId = id, PublishVersions = p.PublishVersions.Select(d => d with { IsLive = d.Record.Id == id }).ToList() }
                : p with { PromotedId = id, PublishVersions = p.PublishVersions.Select(d => d with { IsPromoted = d.Record.Id == id }).ToList() };
        }
        Calls.Add($"{(live ? "set_live" : "promote")} {id}");
        return Task.FromResult(Make.Record("publish_version", null, new { number = 1 }, id: id));
    }

    public Task<RecordDto> SetLiveAsync(string publishVersionId, CancellationToken ct = default) => Point(publishVersionId, live: true);

    public Task<RecordDto> PromoteAsync(string publishVersionId, CancellationToken ct = default) => Point(publishVersionId, live: false);

    public Dictionary<string, List<NoteEntry>> Notes { get; } = [];

    public Task<RecordDto> AddNoteAsync(string recordId, string text, CancellationToken ct = default)
    {
        var log = Notes.TryGetValue(recordId, out var l) ? l : Notes[recordId] = [new NoteEntry(recordId, "", "arda", "", true, false)];
        log = log.Select(n => n with { Current = false }).ToList();
        log.Add(new NoteEntry(Make.Id(), text, "arda", "2026-09-26T10:00:00Z", false, true));
        Notes[recordId] = log;
        foreach (var list in WorkVersions.Values)
        {
            var i = list.FindIndex(d => d.Record.Id == recordId);
            if (i >= 0)
                list[i] = list[i] with { Notes = text, NotesEdited = true };
        }
        return Task.FromResult(Write("annotation", recordId, new { field = "note", value = text }));
    }

    public Task<IReadOnlyList<NoteEntry>> NotesAsync(string recordId, CancellationToken ct = default) =>
        Task.FromResult<IReadOnlyList<NoteEntry>>(Notes.TryGetValue(recordId, out var l) ? l : []);

    public Task<IReadOnlyDictionary<string, List<OpenBy>>> WhoHasOpenAsync(IReadOnlyCollection<string> workIds, CancellationToken ct = default)
    {
        Calls.Add($"presence {workIds.Count}");
        return Task.FromResult<IReadOnlyDictionary<string, List<OpenBy>>>(
            workIds.ToDictionary(id => id, id => Presence.TryGetValue(id, out var p) ? p : []));
    }

    public Task<SearchWorksResult> SearchWorksAsync(string query, int limit = 100, CancellationToken ct = default)
    {
        var byId = Nodes.ToDictionary(n => n.Id);
        var hits = new List<WorkHit>();
        foreach (var work in Nodes.Where(n => n.Kind == "work"))
        {
            var chain = new List<TreeNode>();
            for (var n = work; n is not null; n = n.ParentId is null ? null : byId.GetValueOrDefault(n.ParentId))
                chain.Add(n);
            var match = chain.FirstOrDefault(n => n.Label.Contains(query, StringComparison.OrdinalIgnoreCase));
            if (match is null)
                continue;
            var latest = WorkVersions.TryGetValue(work.Id, out var vs) && vs.Count > 0 ? vs.MaxBy(v => v.Record.BodyInt("number"))!.Record : null;
            hits.Add(new WorkHit(Make.Record("work", work.ParentId, new { name = work.Name, dcc = work.Type }, id: work.Id),
                work.Label, work.ParentId!, byId[work.ParentId!].ParentId!, chain.Skip(1).Reverse().Select(n => new PathStep(n.Id, n.Kind, n.Label)).ToList(), match.Kind, latest));
        }
        return Task.FromResult(new SearchWorksResult(hits, false));
    }

    public Task<WorkVersionLocation?> ContextForPathAsync(string absPath, CancellationToken ct = default) =>
        Task.FromResult(Locations.Values.FirstOrDefault(l => l.AbsPath == absPath));

    public Task<WorkVersionLocation> OpenWorkVersionAsync(string workVersionId, CancellationToken ct = default)
    {
        if (Locations.TryGetValue(workVersionId, out var loc))
            return Task.FromResult(loc);
        throw new SidecarRpcException(-32003, $"record not found: {workVersionId}", "RecordNotFound", null);
    }

    public Task<bool> WaitForChangesAsync(int waitMs, CancellationToken ct = default) => Task.FromResult(false);

    // A pretend Kitsu: one server, a saved login or not, projects, a canned sync preview.
    public string KitsuPassword { get; set; } = "secret";
    public string? KitsuLogin { get; set; }
    public List<TrackerProject> KitsuProjects { get; } = [new("kp-1", "Sintel Shorts", "Open"), new("kp-2", "Archive 2024", "Closed")];
    public ProjectLink? KitsuLink { get; set; }
    public int PendingPushes { get; set; }
    public List<SyncChange> SyncChanges { get; } = [];
    public List<SyncFinding> SyncFindings { get; } = [];

    /// <summary>Thrown by every call that would reach Kitsu (server down, bad login...).</summary>
    public SidecarRpcException? KitsuFailure { get; set; }

    private TrackerCredentials KitsuCredentials() =>
        KitsuLogin is null ? new(false, "", "", "", "/home/arda/.config/tik/trackers.json")
            : new(true, KitsuLogin, "password", "config file (/home/arda/.config/tik/trackers.json)", "/home/arda/.config/tik/trackers.json");

    private void ReachKitsu()
    {
        if (KitsuFailure is not null)
            throw KitsuFailure;
        if (KitsuLogin is null)
            throw new SidecarRpcException(-32016, "no Kitsu login on this computer", "TrackerAuthError", null);
    }

    public Task<TrackerStatus> TrackerStatusAsync(CancellationToken ct = default)
    {
        var links = KitsuLink is { } l
            ? new List<TrackerLinkStatus> { new(l.Tracker, l.Url, l.ProjectId, l.ProjectName, l.PushOnPublish, l.PublishStatus, LabelOf(l.Tracker), KitsuCredentials(), new() { ["subproject"] = 5, ["task"] = 8, ["category"] = 12 }, PendingPushes) }
            : [];
        return Task.FromResult(new TrackerStatus([new("kitsu", "Kitsu"), new("ftrack", "ftrack"), new("flow", "Flow")], links));
    }

    public Task<TrackerCredentials> TrackerCredentialsAsync(string url, string tracker = "kitsu", CancellationToken ct = default) =>
        Task.FromResult(KitsuCredentials());

    private static string LabelOf(string tracker) => tracker switch { "ftrack" => "ftrack", "flow" => "Flow", _ => "Kitsu" };

    public Task<TrackerLoginResult> TrackerLoginAsync(string url, string login, string password, string token = "", bool remember = true, string tracker = "kitsu", CancellationToken ct = default)
    {
        Calls.Add(tracker == "kitsu" ? $"tracker.login {url} {login}" : $"tracker.login {tracker} {url} {login} password={password.Length > 0} token={token.Length > 0}");
        if (KitsuFailure is not null)
            throw KitsuFailure;
        if ((tracker == "kitsu" ? password : token) != KitsuPassword)
            throw new SidecarRpcException(-32016, "Kitsu refused the login for " + login + ": wrong login or password?", "TrackerAuthError", null);
        KitsuLogin = login;
        return Task.FromResult(new TrackerLoginResult(new TrackerUser("u-1", "Arda Kutlu", login), KitsuCredentials()));
    }

    public Task<TrackerProjectsResult> TrackerProjectsAsync(string url, string tracker = "kitsu", CancellationToken ct = default)
    {
        ReachKitsu();
        return Task.FromResult(new TrackerProjectsResult(new TrackerUser("u-1", "Arda Kutlu", KitsuLogin!), KitsuProjects.ToList()));
    }

    public Task<TrackerLinkResult> TrackerLinkAsync(string url, string projectId, bool pushOnPublish, string publishStatus, string tracker = "kitsu", CancellationToken ct = default)
    {
        ReachKitsu();
        Calls.Add(tracker == "kitsu" ? $"tracker.link {projectId} push={pushOnPublish} status={publishStatus}" : $"tracker.link {tracker} {projectId} push={pushOnPublish} status={publishStatus}");
        var project = KitsuProjects.First(p => p.Id == projectId);
        KitsuLink = new ProjectLink(tracker, url, projectId, project.Name, pushOnPublish, publishStatus);
        SetProjectTrackers([new(tracker, LabelOf(tracker), "project", projectId, project.Name)]);
        return Task.FromResult(new TrackerLinkResult(KitsuLink, Make.Record("annotation", null, new { field = "tracker." + tracker })));
    }

    public Task<RecordDto> TrackerUnlinkAsync(string tracker = "kitsu", CancellationToken ct = default)
    {
        Calls.Add(tracker == "kitsu" ? "tracker.unlink" : $"tracker.unlink {tracker}");
        KitsuLink = null;
        SetProjectTrackers(null);
        return Task.FromResult(Make.Record("annotation", null, new { field = "tracker.kitsu" }));
    }

    private void SetProjectTrackers(List<TrackerRef>? trackers)
    {
        var i = Nodes.FindIndex(n => n.Kind == "project");
        if (i >= 0)
            Nodes[i] = Nodes[i] with { Trackers = trackers };
    }

    public Task<IReadOnlyList<string>> TrackerStatusesAsync(string tracker = "kitsu", CancellationToken ct = default)
    {
        ReachKitsu();
        return Task.FromResult<IReadOnlyList<string>>(["Todo", "Work In Progress", "Waiting For Approval", "Retake"]);
    }

    public Task<SyncResult> TrackerSyncAsync(bool dryRun, string tracker = "kitsu", CancellationToken ct = default)
    {
        ReachKitsu();
        Calls.Add(tracker == "kitsu" ? $"tracker.sync dry_run={dryRun}" : $"tracker.sync {tracker} dry_run={dryRun}");
        var counts = SyncChanges.GroupBy(c => c.Op).ToDictionary(g => g.Key, g => g.Count());
        var result = new SyncResult(tracker, LabelOf(tracker), KitsuLink!, SyncChanges.ToList(), SyncFindings.ToList(), counts,
            new() { ["asset"] = 5, ["shot"] = 3 }, dryRun, dryRun ? 0 : SyncChanges.Count, []);
        if (!dryRun)
            SyncChanges.Clear();
        return Task.FromResult(result);
    }

    public Task<IReadOnlyList<PushOutcome>> TrackerPushAsync(string? publishVersionId = null, bool dryRun = false, string tracker = "kitsu", CancellationToken ct = default)
    {
        Calls.Add(tracker == "kitsu" ? "tracker.push" : $"tracker.push {tracker}");
        var outcomes = Enumerable.Range(0, PendingPushes).Select(i => new PushOutcome(Make.Id(), tracker, "posted", "Posted", "t-1", $"c-{i}")).ToList();
        PendingPushes = 0;
        return Task.FromResult<IReadOnlyList<PushOutcome>>(outcomes);
    }

    // Publish workflows: files in memory, selection from publish_workflow as the engine picks.
    public string WorkflowsDirectory { get; set; } = "/jobs/demo/.tik/workflows";
    public Dictionary<string, (WorkflowDocument Document, WorkflowCheck Check)> WorkflowFiles { get; } = [];

    public Task<WorkflowList> WorkflowsAsync(CancellationToken ct = default)
    {
        Calls.Add("workflows.list");
        var summaries = WorkflowFiles.OrderBy(w => w.Key, StringComparer.Ordinal).Select(w =>
        {
            var doc = w.Value.Document;
            var errors = w.Value.Check.Problems.Count(p => p.IsError);
            var steps = doc.Workflow.ValueKind == JsonValueKind.Object && doc.Workflow.TryGetProperty("steps", out var s) ? s.GetArrayLength() : 0;
            return new WorkflowSummary(w.Key, "", 1, "*", steps, w.Value.Check.Hash, errors, w.Value.Check.Problems.Count - errors, doc.Path ?? "");
        }).ToList();
        return Task.FromResult(new WorkflowList(WorkflowsDirectory, summaries, !WorkflowFiles.ContainsKey("default")));
    }

    public Task<WorkflowDocument> WorkflowAsync(string name, CancellationToken ct = default)
    {
        Calls.Add($"workflows.get {name}");
        return Task.FromResult(WorkflowFiles[name].Document);
    }

    public Task<WorkflowCheck> CheckWorkflowAsync(string name, CancellationToken ct = default)
    {
        Calls.Add($"workflows.check {name}");
        return Task.FromResult(WorkflowFiles[name].Check);
    }

    public async Task<WorkflowSelection> SelectedWorkflowAsync(string recordId, CancellationToken ct = default)
    {
        Calls.Add($"workflows.selected {recordId}");
        var category = Nodes.Single(n => n.Id == recordId);
        var resolved = await MetadataAsync(category.ParentId!, ct);
        var value = resolved.Items.FirstOrDefault(i => i.Key == "publish_workflow")?.Value ?? default;
        string name = "default", reason = "publish_workflow is not set";
        if (value.ValueKind == JsonValueKind.String)
            (name, reason) = (value.GetString()!, $"publish_workflow is '{value.GetString()}'");
        else if (value.ValueKind == JsonValueKind.Object)
        {
            var hit = value.EnumerateObject().FirstOrDefault(p => p.Name == category.Label);
            if (hit.Value.ValueKind == JsonValueKind.Undefined)
                hit = value.EnumerateObject().FirstOrDefault(p => p.Name == "*");
            (name, reason) = hit.Value.ValueKind == JsonValueKind.String
                ? (hit.Value.GetString()!, $"publish_workflow names it for {category.Label}")
                : ("default", $"publish_workflow names no workflow for {category.Label}");
        }
        if (name == "default" && !WorkflowFiles.ContainsKey("default"))
            return new WorkflowSelection(name, reason, true, category.Id, category.Label);
        if (!WorkflowFiles.ContainsKey(name))
            throw new SidecarRpcException(-32018, $"workflow '{name}' is selected ({reason}) but {WorkflowsDirectory}/{name}.json does not exist", "WorkflowError", null);
        return new WorkflowSelection(name, reason, false, category.Id, category.Label);
    }

    // External seats: submissions, their reports, assignments and this machine's seats.
    public List<InboxSubmission> Submissions { get; } = [];
    public Dictionary<string, ValidationReport> Reports { get; } = [];
    public List<Assignment> Assignments { get; } = [];
    public List<SeatStatus> Seats { get; } = [];

    public Task<IReadOnlyList<InboxItem>> InboxAsync(IReadOnlyList<string>? states = null, CancellationToken ct = default)
    {
        Calls.Add(states is null ? "inbox.list" : $"inbox.list {string.Join(",", states)}");
        return Task.FromResult<IReadOnlyList<InboxItem>>(Submissions.Where(s => states is null || states.Contains(s.State)).Select(s => s.Item).ToList());
    }

    public Task<InboxSubmission> InboxSubmissionAsync(string submissionId, CancellationToken ct = default)
    {
        Calls.Add($"inbox.get {submissionId}");
        return Task.FromResult(Submissions.Single(s => s.Id == submissionId));
    }

    private InboxSubmission Change(string id, Func<InboxSubmission, InboxSubmission> change)
    {
        var i = Submissions.FindIndex(s => s.Id == id);
        if (Submissions[i].State is "live" or "rejected")
            throw new SidecarRpcException(-32019, $"the submission is {Submissions[i].State} already", "SubmissionError", null);
        Submissions[i] = change(Submissions[i]);
        return Submissions[i];
    }

    public Task<ValidateResult> ValidateSubmissionAsync(string submissionId, IReadOnlyList<string>? pluginDirs = null, CancellationToken ct = default)
    {
        Calls.Add($"inbox.validate {submissionId} {string.Join(",", pluginDirs ?? [])}");
        var report = Reports.TryGetValue(submissionId, out var r) ? r : new ValidationReport(true, [], [], [], new ValidationSelection("default", "publish_workflow is not set", true), []);
        var changed = Change(submissionId, s => s with
        {
            State = report.Ok ? "validated" : "quarantined",
            Reason = report.Ok ? "" : report.Problems[0],
            Validated = report.Ok,
            Validation = report,
            By = "arda",
        });
        return Task.FromResult(new ValidateResult(changed, report));
    }

    public Task<AcceptResult> AcceptSubmissionAsync(string submissionId, string? notes = null, CancellationToken ct = default)
    {
        Calls.Add($"inbox.accept {submissionId}");
        if (Submissions.Single(s => s.Id == submissionId).State != "validated")
            throw new SidecarRpcException(-32019, "the submission is quarantined: validate it before accepting it", "SubmissionError", null);
        var pv = Make.Record("publish_version", "pub-1", new { number = 3 }, id: "pv-" + submissionId);
        var changed = Change(submissionId, s => s with { State = "live", PublishVersionId = pv.Id, By = "arda" });
        return Task.FromResult(new AcceptResult(changed, pv, []));
    }

    public Task<InboxSubmission> RejectSubmissionAsync(string submissionId, string reason, CancellationToken ct = default)
    {
        Calls.Add($"inbox.reject {submissionId} {reason}");
        return Task.FromResult(Change(submissionId, s => s with { State = "rejected", Reason = reason, By = "arda" }));
    }

    public Task<IReadOnlyList<Assignment>> AssignmentsAsync(string? taskId = null, bool includeEnded = false, CancellationToken ct = default)
    {
        Calls.Add($"assignments.list {taskId}");
        return Task.FromResult<IReadOnlyList<Assignment>>(Assignments.Where(a => (taskId is null || a.TaskId == taskId) && (includeEnded || !a.Ended)).ToList());
    }

    public Task<IReadOnlyList<SeatStatus>> SeatStatusAsync(bool check = true, CancellationToken ct = default)
    {
        Calls.Add($"seat.status {check}");
        return Task.FromResult<IReadOnlyList<SeatStatus>>(Seats.Select(s => check ? s : s with { State = "unchecked", Submissions = null }).ToList());
    }

    public ValueTask DisposeAsync() => ValueTask.CompletedTask;
}

/// <summary>A pretend machine for DCC resolution: a set of files, directories inferred.</summary>
public sealed class FakeFileSystem(params string[] files) : IFileSystem
{
    private readonly HashSet<string> _files = new(files, StringComparer.OrdinalIgnoreCase);

    private static string Trim(string p) => p.TrimEnd('/', '\\');

    private static string Parent(string p)
    {
        var i = Trim(p).LastIndexOfAny(['/', '\\']);
        return i <= 0 ? "" : p[..i];
    }

    public bool FileExists(string path) => _files.Contains(path);

    public bool DirectoryExists(string path)
    {
        var dir = Trim(path);
        if (dir.Length == 0 || (dir.Length == 2 && dir[1] == ':'))
            return true;
        return _files.Any(f => f.StartsWith(dir + "/", StringComparison.OrdinalIgnoreCase) || f.StartsWith(dir + "\\", StringComparison.OrdinalIgnoreCase));
    }

    private static bool Matches(string name, string pattern)
    {
        var regex = "^" + System.Text.RegularExpressions.Regex.Escape(pattern).Replace("\\*", ".*") + "$";
        return System.Text.RegularExpressions.Regex.IsMatch(name, regex, System.Text.RegularExpressions.RegexOptions.IgnoreCase);
    }

    private IEnumerable<string> Children(string path)
    {
        var dir = Trim(path);
        foreach (var f in _files)
        {
            if (!f.StartsWith(dir, StringComparison.OrdinalIgnoreCase) || f.Length <= dir.Length + 1)
                continue;
            var sep = f[dir.Length];
            if (sep != '/' && sep != '\\' && !(dir.Length == 0))
                continue;
            var rest = f[(dir.Length + 1)..];
            var cut = rest.IndexOfAny(['/', '\\']);
            yield return cut < 0 ? f : f[..(dir.Length + 1 + cut)];
        }
    }

    public IEnumerable<string> Directories(string path, string pattern) =>
        Children(path).Where(c => !_files.Contains(c)).Distinct(StringComparer.OrdinalIgnoreCase)
            .Where(c => Matches(c[(Parent(c).Length + 1)..], pattern)).ToList();

    public IEnumerable<string> Files(string path, string pattern) =>
        Children(path).Where(c => _files.Contains(c)).Distinct(StringComparer.OrdinalIgnoreCase)
            .Where(c => Matches(c[(Parent(c).Length + 1)..], pattern)).ToList();
}
