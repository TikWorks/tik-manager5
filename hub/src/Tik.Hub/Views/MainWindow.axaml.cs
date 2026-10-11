using System.ComponentModel;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Input;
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
        WorksList.ContextRequested += OnWorksContextRequested;
        PublishWorksList.ContextRequested += OnWorksContextRequested;
        WorkVersionsList.ContextRequested += OnWorkVersionsContextRequested;
        PublishVersionsList.ContextRequested += OnPublishVersionsContextRequested;
        ProjectsButton.Click += OnProjectsClick;
        DragDrop.SetAllowDrop(WorksList, true);
        WorksList.AddHandler(DragDrop.DragOverEvent, OnWorksDragOver);
        WorksList.AddHandler(DragDrop.DropEvent, OnWorksDrop);
    }

    public MainWindow(MainWindowViewModel viewModel) : this()
    {
        DataContext = viewModel;
        viewModel.PickFolder = PickFolderAsync;
        viewModel.PickFile = PickFileAsync;
        viewModel.CopyText = CopyTextAsync;
        viewModel.ApplyTheme = App.ApplyTheme;
        viewModel.RaiseWindow = BringToFront;
        viewModel.PropertyChanged += OnViewModelChanged;
    }

    private MainWindowViewModel? ViewModel => DataContext as MainWindowViewModel;

    /// <summary>The DCC's shelf asked for the hub: restore it and bring it forward.</summary>
    private void BringToFront()
    {
        if (WindowState == WindowState.Minimized)
            WindowState = WindowState.Normal;
        Topmost = true; // Activate alone may only flash the taskbar entry
        Activate();
        Topmost = false;
    }

    /// <summary>The menu the last right-click opened, on the tree or a list (tests read it).</summary>
    public ContextMenu? Menu { get; private set; }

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
        OpenMenu(vm.MenuFor(item), row ?? (Control)Tree, e);
    }

    /// <summary>A list row under the pointer (selected first, as TM4 does), or null for empty space.</summary>
    private static T? RowItem<T>(ContextRequestedEventArgs e) where T : class =>
        (e.Source as Visual)?.FindAncestorOfType<ListBoxItem>(includeSelf: true)?.DataContext as T;

    private void OnWorksContextRequested(object? sender, ContextRequestedEventArgs e)
    {
        if (ViewModel is not { } vm || sender is not ListBox list)
            return;
        var work = RowItem<WorkViewModel>(e);
        if (work is not null)
            vm.SelectedWork = work;
        OpenMenu(vm.WorkMenuFor(work), (Control?)list.ContainerFromItem(work ?? new object()) ?? list, e);
    }

    private void OnWorkVersionsContextRequested(object? sender, ContextRequestedEventArgs e)
    {
        if (ViewModel is not { } vm || sender is not ListBox list || RowItem<WorkVersionViewModel>(e) is not { } version)
            return;
        vm.SelectedWorkVersion = version;
        OpenMenu(vm.WorkVersionMenuFor(version), (Control?)list.ContainerFromItem(version) ?? list, e);
    }

    private void OnPublishVersionsContextRequested(object? sender, ContextRequestedEventArgs e)
    {
        if (ViewModel is not { } vm || sender is not ListBox list || RowItem<PublishVersionViewModel>(e) is not { } version)
            return;
        vm.SelectedPublishVersion = version;
        OpenMenu(vm.PublishVersionMenuFor(version), (Control?)list.ContainerFromItem(version) ?? list, e);
    }

    /// <summary>The header's Projects menu: another project, New Project, Import TM4 Project.</summary>
    private void OnProjectsClick(object? sender, Avalonia.Interactivity.RoutedEventArgs e)
    {
        if (ViewModel is not { } vm)
            return;
        Menu?.Close();
        Menu = BuildMenu(vm.ProjectsMenu());
        Menu.Placement = PlacementMode.BottomEdgeAlignedRight;
        Menu.Open(ProjectsButton);
        e.Handled = true;
    }

    private void OpenMenu(IReadOnlyList<TreeMenuEntry> entries, Control target, ContextRequestedEventArgs e)
    {
        if (entries.Count == 0)
            return;
        Menu?.Close();
        Menu = BuildMenu(entries);
        Menu.Open(target);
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

    // A file dropped on the works list starts New Work from File with it.
    private static string? DroppedFile(DragEventArgs e) =>
        e.DataTransfer.TryGetFiles()?.Select(f => f.TryGetLocalPath()).FirstOrDefault(p => p is not null && File.Exists(p));

    private void OnWorksDragOver(object? sender, DragEventArgs e)
    {
        var ok = ViewModel?.NewWorkFromFileCommand.CanExecute(null) == true && DroppedFile(e) is not null;
        e.DragEffects = ok ? DragDropEffects.Copy : DragDropEffects.None;
        e.Handled = true;
    }

    private void OnWorksDrop(object? sender, DragEventArgs e)
    {
        if (ViewModel is { } vm && DroppedFile(e) is { } path && vm.NewWorkFromFileCommand.CanExecute(path))
            vm.NewWorkFromFileCommand.Execute(path);
        e.Handled = true;
    }

    /// <summary>Put the caret in a dialog's first box when it opens.</summary>
    private void OnViewModelChanged(object? sender, PropertyChangedEventArgs e)
    {
        if (e.PropertyName != nameof(MainWindowViewModel.Dialog) || ViewModel?.Dialog is not { } dialog)
            return;
        var first = dialog switch
        {
            WorkFromFileDialogViewModel { FilePath.Length: 0 } => "DialogFile",
            NotesDialogViewModel => "DialogNotes",
            Tm4ImportDialogViewModel => "DialogTm4Path",
            _ => "DialogName",
        };
        Dispatcher.UIThread.Post(() =>
        {
            var box = this.GetVisualDescendants().OfType<TextBox>().FirstOrDefault(t => t.Name == first && t.IsEffectivelyVisible);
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
            Title = "Choose a folder",
            AllowMultiple = false,
        });
        return folders.Count > 0 ? folders[0].TryGetLocalPath() : null;
    }

    private async Task<string?> PickFileAsync()
    {
        var files = await StorageProvider.OpenFilePickerAsync(new FilePickerOpenOptions
        {
            Title = "New Work from File",
            AllowMultiple = false,
        });
        return files.Count > 0 ? files[0].TryGetLocalPath() : null;
    }

    private async Task CopyTextAsync(string text)
    {
        if (Clipboard is null)
            throw new InvalidOperationException("no clipboard here");
        await Clipboard.SetTextAsync(text);
    }
}
