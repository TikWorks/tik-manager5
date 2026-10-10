using System.Diagnostics;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Headless;
using Avalonia.Input;
using Avalonia.Media.Imaging;
using Avalonia.Styling;
using Avalonia.Threading;
using Avalonia.VisualTree;
using Tik.Hub.ViewModels;
using Tik.Hub.Views;

namespace Tik.Hub.Tests;

/// <summary>
/// Drives a headless window the way a person does: real pointer presses at a control's
/// centre, real text input into the focused box, right-clicks that raise the context menu.
/// </summary>
public static class Ui
{
    /// <summary>
    /// The xUnit collection every window test joins. Headless windows share one UI thread,
    /// one keyboard and one pointer, so two window tests running side by side steal each
    /// other's focus and clicks; in one collection they run one after another.
    /// </summary>
    public const string Collection = "Headless windows";

    public static void Pump()
    {
        for (var i = 0; i < 3; i++)
        {
            Dispatcher.UIThread.RunJobs();
            AvaloniaHeadlessPlatform.ForceRenderTimerTick();
        }
    }

    /// <summary>What a timeout reports about the app (set by a test).</summary>
    public static Func<string>? State { get; set; }

    /// <summary>Pump the UI (and let sidecar calls finish) until <paramref name="ok"/> holds.</summary>
    public static async Task Until(Func<bool> ok, string what, int timeoutMs = 30_000)
    {
        var clock = Stopwatch.StartNew();
        while (true)
        {
            Pump();
            if (ok())
                return;
            if (clock.ElapsedMilliseconds > timeoutMs)
                throw new TimeoutException($"timed out waiting for: {what}. {State?.Invoke()}");
            await Task.Delay(20);
        }
    }

    public static IEnumerable<T> All<T>(Visual root) where T : Visual =>
        root.GetVisualDescendants().OfType<T>().Where(c => c.IsEffectivelyVisible);

    public static T Named<T>(Visual root, string name) where T : Control =>
        All<T>(root).FirstOrDefault(c => c.Name == name) ?? throw new InvalidOperationException($"no visible {typeof(T).Name} named {name}");

    private static Point Centre(Control control, Visual root)
    {
        var p = control.TranslatePoint(new Point(control.Bounds.Width / 2, control.Bounds.Height / 2), root);
        return p ?? throw new InvalidOperationException($"{control} is not in {root}");
    }

    /// <summary>Press and release a mouse button over the middle of <paramref name="control"/>.</summary>
    public static void Click(Control control, MouseButton button = MouseButton.Left)
    {
        Pump();
        Assert.True(control.IsEffectivelyVisible, $"{control.Name ?? control.ToString()} is not visible");
        Assert.True(control.IsEffectivelyEnabled, $"{control.Name ?? control.ToString()} is disabled");
        var top = TopLevel.GetTopLevel(control) ?? throw new InvalidOperationException("not in a window");
        var p = Centre(control, top);
        top.MouseMove(p);
        top.MouseDown(p, button);
        top.MouseUp(p, button);
        Pump();
    }

    /// <summary>Click into the box, select what is there and type over it.</summary>
    public static void Type(TextBox box, string text)
    {
        Click(box);
        box.SelectAll();
        TopLevel.GetTopLevel(box)!.KeyTextInput(text);
        Pump();
        Assert.Equal(text, box.Text);
    }

    public static Button Button(Visual root, string content) =>
        All<Button>(root).FirstOrDefault(b => b.Content as string == content)
        ?? throw new InvalidOperationException($"no visible button “{content}”");

    /// <summary>The label text of a tree row (where a person clicks).</summary>
    public static TextBlock Row(Window window, string label) =>
        All<TreeViewItem>(window)
            .Where(t => (t.DataContext as TreeItemViewModel)?.Label == label)
            .Select(t => All<TextBlock>(t).First(b => b.Text == label))
            .FirstOrDefault()
        ?? throw new InvalidOperationException($"no tree row “{label}”");

    /// <summary>The row of a list (by the list's name) whose item matches.</summary>
    public static ListBoxItem Item<T>(Window window, string list, Func<T, bool> match) where T : class =>
        All<ListBoxItem>(Named<ListBox>(window, list)).FirstOrDefault(i => i.DataContext is T item && match(item))
        ?? throw new InvalidOperationException($"no row in {list} matches");

    public static IReadOnlyList<T> Items<T>(Window window, string list) where T : class =>
        All<ListBoxItem>(Named<ListBox>(window, list)).Select(i => i.DataContext).OfType<T>().ToList();

    public static bool HasRow(Window window, string label) =>
        All<TreeViewItem>(window).Any(t => (t.DataContext as TreeItemViewModel)?.Label == label);

    /// <summary>Right-click a tree row (or the tree's empty space) and pick a menu entry.</summary>
    public static void ContextMenu(MainWindow window, Control target, string entry)
    {
        OpenContextMenu(window, target);
        ClickMenu(window, entry);
    }

    public static ContextMenu OpenContextMenu(MainWindow window, Control target)
    {
        var before = window.Menu;
        Click(target, MouseButton.Right);
        var menu = window.Menu;
        Assert.True(menu is not null && menu != before && menu.IsOpen, "right-click did not open a menu");
        return menu!;
    }

    public static IReadOnlyList<string> MenuHeaders(MainWindow window) =>
        window.Menu!.Items.Select(i => i is MenuItem m ? (string)m.Header! : "-").ToList();

    public static void ClickMenu(MainWindow window, string entry)
    {
        var menu = window.Menu!;
        var item = menu.Items.OfType<MenuItem>().FirstOrDefault(m => (string?)m.Header == entry)
            ?? throw new InvalidOperationException($"no menu entry “{entry}” in [{string.Join(", ", MenuHeaders(window))}]");
        Pump();
        Click(item); // the menu is its own popup window; the press lands on the item there
        Assert.False(menu.IsOpen, $"the menu stayed open after clicking “{entry}”");
    }

    // Screenshots ---------------------------------------------------------------------------
    public static string ShotsDir()
    {
        var dir = Environment.GetEnvironmentVariable("HUB_SHOTS_DIR");
        if (string.IsNullOrEmpty(dir))
            dir = Path.Combine(Path.GetTempPath(), "tik-hub-shots");
        Directory.CreateDirectory(dir);
        return dir;
    }

    /// <summary>The window's frame with any open popup (a context menu) drawn where it is.</summary>
    public static Bitmap Frame(Window window, ContextMenu? menu = null)
    {
        Pump();
        var frame = window.CaptureRenderedFrame() ?? throw new InvalidOperationException("no frame rendered");
        if (menu is not { IsOpen: true } || menu.GetVisualRoot() is not TopLevel popup || popup == window)
            return frame;
        using var popupFrame = popup.CaptureRenderedFrame() ?? throw new InvalidOperationException("no popup frame");
        var at = popup.PointToScreen(new Point(0, 0)) - window.PointToScreen(new Point(0, 0));
        var scale = window.RenderScaling;
        var target = new RenderTargetBitmap(frame.PixelSize, frame.Dpi);
        using (var ctx = target.CreateDrawingContext())
        {
            ctx.DrawImage(frame, new Rect(0, 0, frame.PixelSize.Width / scale, frame.PixelSize.Height / scale));
            ctx.DrawImage(popupFrame, new Rect(at.X / scale, at.Y / scale, popupFrame.PixelSize.Width / scale, popupFrame.PixelSize.Height / scale));
        }
        frame.Dispose();
        return target;
    }

    /// <summary>Save <c>&lt;name&gt;-dark.png</c> and <c>&lt;name&gt;-light.png</c>.</summary>
    public static void Shoot(Window window, string name, ContextMenu? menu = null)
    {
        foreach (var theme in new[] { ThemeVariant.Dark, ThemeVariant.Light })
        {
            Application.Current!.RequestedThemeVariant = theme;
            Pump();
            using var frame = Frame(window, menu);
            frame.Save(Path.Combine(ShotsDir(), $"{name}-{(theme == ThemeVariant.Dark ? "dark" : "light")}.png"));
        }
        Application.Current!.RequestedThemeVariant = ThemeVariant.Dark;
        Pump();
    }
}
