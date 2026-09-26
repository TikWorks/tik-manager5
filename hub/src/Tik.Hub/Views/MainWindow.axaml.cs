using System.ComponentModel;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Platform.Storage;
using Avalonia.Threading;
using Avalonia.VisualTree;
using Tik.Hub.ViewModels;

namespace Tik.Hub.Views;

public partial class MainWindow : Window
{
    public MainWindow()
    {
        InitializeComponent();
        Tree.ContextRequested += OnTreeContextRequested;
    }

    public MainWindow(MainWindowViewModel viewModel) : this()
    {
        DataContext = viewModel;
        viewModel.PickFolder = PickFolderAsync;
        viewModel.ApplyTheme = App.ApplyTheme;
        viewModel.PropertyChanged += OnViewModelChanged;
    }

    private MainWindowViewModel? ViewModel => DataContext as MainWindowViewModel;

    /// <summary>The menu the last right-click on the tree opened (tests read it).</summary>
    public ContextMenu? TreeMenu { get; private set; }

    /// <summary>
    /// Right-click on a row: select it and offer what TM4 offers there. Right-click on the
    /// empty space below the rows: the top-level menu (New Subproject, New Task at the root).
    /// </summary>
    private void OnTreeContextRequested(object? sender, ContextRequestedEventArgs e)
    {
        var vm = ViewModel;
        if (vm is null)
            return;
        var row = (e.Source as Visual)?.FindAncestorOfType<TreeViewItem>(includeSelf: true);
        var item = row?.DataContext as TreeItemViewModel;
        if (item is not null)
            vm.SelectedTreeItem = item;
        var entries = vm.MenuFor(item);
        if (entries.Count == 0)
            return;
        TreeMenu?.Close();
        TreeMenu = BuildMenu(entries);
        TreeMenu.Open(row ?? (Control)Tree);
        e.Handled = true;
    }

    internal static ContextMenu BuildMenu(IEnumerable<TreeMenuEntry> entries)
    {
        var menu = new ContextMenu();
        foreach (var entry in entries)
        {
            if (entry.IsSeparator)
            {
                menu.Items.Add(new Separator());
                continue;
            }
            menu.Items.Add(new MenuItem
            {
                Header = entry.Header,
                Command = entry.Command,
                CommandParameter = entry.Parameter,
                IsEnabled = entry.IsEnabled,
            });
        }
        return menu;
    }

    /// <summary>Put the caret in a dialog's name box when it opens.</summary>
    private void OnViewModelChanged(object? sender, PropertyChangedEventArgs e)
    {
        if (e.PropertyName != nameof(MainWindowViewModel.Dialog) || ViewModel?.Dialog is null)
            return;
        Dispatcher.UIThread.Post(() =>
        {
            var box = this.GetVisualDescendants().OfType<TextBox>().FirstOrDefault(t => t.Name == "DialogName" && t.IsEffectivelyVisible);
            if (box is null)
                return;
            box.Focus();
            box.SelectAll();
        }, DispatcherPriority.Loaded);
    }

    private async Task<string?> PickFolderAsync()
    {
        var folders = await StorageProvider.OpenFolderPickerAsync(new FolderPickerOpenOptions
        {
            Title = "Open a Tik Manager project",
            AllowMultiple = false,
        });
        return folders.Count > 0 ? folders[0].TryGetLocalPath() : null;
    }
}
