using Tik.Hub.Rpc;

namespace Tik.Hub.ViewModels;

/// <summary>The browser tree built from <c>project.tree</c> nodes.</summary>
public sealed class ProjectTree
{
    public List<TreeItemViewModel> Roots { get; } = [];

    /// <summary>Every tree item (projects, folders, tasks) by id.</summary>
    public Dictionary<string, TreeItemViewModel> Items { get; } = [];

    /// <summary>Works under each task, by label.</summary>
    public Dictionary<string, List<TreeNode>> WorksByTask { get; } = [];

    /// <summary>Products under each task, by label.</summary>
    public Dictionary<string, List<TreeNode>> ProductsByTask { get; } = [];

    /// <summary>Work id to its task id.</summary>
    public Dictionary<string, string> TaskOfWork { get; } = [];

    public IReadOnlyList<TreeNode> Works(string taskId) => WorksByTask.TryGetValue(taskId, out var w) ? w : [];

    public IReadOnlyList<TreeNode> Products(string taskId) => ProductsByTask.TryGetValue(taskId, out var p) ? p : [];
}

public static class TreeBuilder
{
    private static readonly StringComparer Labels = StringComparer.CurrentCultureIgnoreCase;

    /// <summary>
    /// Folders then tasks under each parent, each group sorted by label. Nodes whose parent is
    /// missing (deleted or unreadable) are dropped with their subtree. One project record is
    /// flattened: its children become the roots.
    /// </summary>
    public static ProjectTree Build(IEnumerable<TreeNode> nodes)
    {
        var tree = new ProjectTree();
        var all = nodes.Where(n => !n.Deleted).ToList();
        var byParent = all.GroupBy(n => n.ParentId ?? "").ToDictionary(g => g.Key, g => g.ToList());
        var projects = byParent.TryGetValue("", out var top) ? top.Where(n => n.Kind == "project").ToList() : [];

        void AddChildren(string parentId, TreeItemViewModel? parent, ICollection<TreeItemViewModel> into)
        {
            if (!byParent.TryGetValue(parentId, out var kids))
                return;
            var branches = kids.Where(k => k.Kind is "folder" or "task")
                .OrderBy(k => k.Kind == "task" ? 1 : 0)
                .ThenBy(k => k.Label, Labels)
                .ThenBy(k => k.Id, StringComparer.Ordinal);
            foreach (var kid in branches)
            {
                var item = new TreeItemViewModel(kid, parent);
                tree.Items[kid.Id] = item;
                into.Add(item);
                AddChildren(kid.Id, item, item.Children);
            }
            if (parent is { IsTask: true })
            {
                tree.WorksByTask[parentId] = Sorted(kids.Where(k => k.Kind == "work"));
                tree.ProductsByTask[parentId] = Sorted(kids.Where(k => k.Kind == "product"));
                foreach (var work in tree.WorksByTask[parentId])
                    tree.TaskOfWork[work.Id] = parentId;
            }
        }

        if (projects.Count == 1)
        {
            var project = new TreeItemViewModel(projects[0], null);
            tree.Items[project.Id] = project;
            AddChildren(project.Id, project, tree.Roots);
        }
        else
        {
            foreach (var p in projects.OrderBy(p => p.Label, Labels))
            {
                var item = new TreeItemViewModel(p, null) { IsExpanded = true };
                tree.Items[p.Id] = item;
                tree.Roots.Add(item);
                AddChildren(p.Id, item, item.Children);
            }
        }
        return tree;
    }

    private static List<TreeNode> Sorted(IEnumerable<TreeNode> nodes) =>
        nodes.OrderBy(n => n.Label, Labels).ThenBy(n => n.Id, StringComparer.Ordinal).ToList();
}

public static class VersionOrdering
{
    /// <summary>
    /// Newest first by the claimed version number, never by a timestamp (clocks differ between
    /// machines). Equal numbers (should not happen) fall back to the record id.
    /// </summary>
    public static List<VersionDetail> NewestFirst(IEnumerable<VersionDetail> versions) =>
        versions.OrderByDescending(v => v.Record.BodyInt("number"))
            .ThenByDescending(v => v.Record.Id, StringComparer.Ordinal)
            .ToList();

    public static List<PublishDetail> NewestFirst(IEnumerable<PublishDetail> publishes) =>
        publishes.OrderByDescending(p => p.Record.BodyInt("number"))
            .ThenByDescending(p => p.Record.Id, StringComparer.Ordinal)
            .ToList();
}
