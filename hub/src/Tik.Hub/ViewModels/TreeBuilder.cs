using Tik.Hub.Rpc;

namespace Tik.Hub.ViewModels;

/// <summary>The browser tree built from <c>project.tree</c> nodes: subprojects, tasks, categories.</summary>
public sealed class ProjectTree
{
    public List<TreeItemViewModel> Roots { get; } = [];

    /// <summary>Every tree item (projects, subprojects, tasks, categories) by id.</summary>
    public Dictionary<string, TreeItemViewModel> Items { get; } = [];

    /// <summary>Works in each category, by label.</summary>
    public Dictionary<string, List<TreeNode>> WorksByCategory { get; } = [];

    /// <summary>Work id to its category id.</summary>
    public Dictionary<string, string> CategoryOfWork { get; } = [];

    public IReadOnlyList<TreeNode> Works(string categoryId) => WorksByCategory.TryGetValue(categoryId, out var w) ? w : [];
}

public static class TreeBuilder
{
    private static readonly StringComparer Labels = StringComparer.CurrentCultureIgnoreCase;

    /// <summary>
    /// Subprojects then tasks under each parent, each group sorted by label; categories under
    /// their task in the order they were made (TM4 keeps a task's categories in order). Nodes
    /// whose parent is missing (deleted or unreadable) are dropped with their subtree. One
    /// project record is flattened: its children become the roots. With
    /// <paramref name="includeDeleted"/>, deleted nodes stay (the view dims them and what is
    /// under them) so they can be restored.
    /// </summary>
    public static ProjectTree Build(IEnumerable<TreeNode> nodes, bool includeDeleted = false)
    {
        var tree = new ProjectTree();
        var all = nodes.Where(n => includeDeleted || !n.Deleted).ToList();
        var byParent = all.GroupBy(n => n.ParentId ?? "").ToDictionary(g => g.Key, g => g.ToList());
        var projects = byParent.TryGetValue("", out var top) ? top.Where(n => n.Kind == "project").ToList() : [];

        void AddChildren(string parentId, TreeItemViewModel? parent, ICollection<TreeItemViewModel> into)
        {
            if (!byParent.TryGetValue(parentId, out var kids))
                return;
            var branches = parent is { IsTask: true }
                ? kids.Where(k => k.Kind == "category").OrderBy(k => k.Id, StringComparer.Ordinal)
                : kids.Where(k => k.Kind is "subproject" or "task")
                    .OrderBy(k => k.Kind == "task" ? 1 : 0)
                    .ThenBy(k => k.Label, Labels)
                    .ThenBy(k => k.Id, StringComparer.Ordinal);
            foreach (var kid in branches)
            {
                var item = new TreeItemViewModel(kid, parent);
                tree.Items[kid.Id] = item;
                into.Add(item);
                if (!item.IsCategory)
                    AddChildren(kid.Id, item, item.Children);
            }
            if (parent is { IsCategory: true })
                return;
            foreach (var category in kids.Where(k => k.Kind == "category" && parent is { IsTask: true }))
            {
                var works = byParent.TryGetValue(category.Id, out var inside) ? Sorted(inside.Where(k => k.Kind == "work" && (includeDeleted || !k.Deleted))) : [];
                tree.WorksByCategory[category.Id] = works;
                foreach (var work in works)
                    tree.CategoryOfWork[work.Id] = category.Id;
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

public static class NumberOrdering
{
    /// <summary>
    /// Newest first by the claimed number, never by a timestamp (clocks differ between
    /// machines). Equal numbers (should not happen) fall back to the record id.
    /// </summary>
    public static List<WorkVersionDetail> NewestFirst(IEnumerable<WorkVersionDetail> workVersions) =>
        workVersions.OrderByDescending(v => v.Record.BodyInt("number"))
            .ThenByDescending(v => v.Record.Id, StringComparer.Ordinal)
            .ToList();

    public static List<PublishVersionDetail> NewestFirst(IEnumerable<PublishVersionDetail> publishVersions) =>
        publishVersions.OrderByDescending(p => p.Record.BodyInt("number"))
            .ThenByDescending(p => p.Record.Id, StringComparer.Ordinal)
            .ToList();
}
