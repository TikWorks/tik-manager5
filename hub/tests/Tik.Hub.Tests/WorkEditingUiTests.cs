using System.Diagnostics;
using Avalonia.Controls;
using Avalonia.Headless.XUnit;
using Avalonia.Threading;
using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;
using Tik.Hub.Views;

namespace Tik.Hub.Tests;

/// <summary>
/// A whole user journey through the real window against a real sidecar, from an empty
/// <c>tik init</c> project: build the structure, New Work from File, edit notes, another
/// artist's DCC increments and publishes (seen live through <c>events.poll</c>), Set Live and
/// Promote, then delete and restore publish versions, work versions and the work. Every step
/// goes through the controls a person uses, and is checked in the window and in the records.
/// </summary>
[Collection(Ui.Collection)]
public sealed class WorkEditingUiTests
{
    private const string Blocking = "anim_Animation_blocking";

    private static void Pick(MainWindow window, string list, Func<object, bool> match) =>
        Ui.Click(Ui.Item<object>(window, list, match));

    private static void Tab(MainWindow window, string header) =>
        Ui.Click(Ui.All<TabItem>(window).Single(t => t.Header as string == header));

    [AvaloniaFact]
    public async Task Works_versions_and_publishes_are_edited_through_the_window()
    {
        if (Engine.Python is null)
        {
            Console.WriteLine($"skipped: {Engine.WhyMissing}");
            return;
        }
        using var tmp = new TempDir();
        var root = tmp.Sub("demo");
        Engine.Tik("init", root, "--name", "Demo", "--user", "arda");
        var incoming = Directory.CreateDirectory(tmp.Sub("incoming")).FullName;
        var scene = Path.Combine(incoming, "layout_blocking.ma");
        File.WriteAllText(scene, "//Maya ASCII 2025 scene\n");
        var image = Path.Combine(incoming, "moodboard.png");
        File.WriteAllBytes(image, [0x89, 0x50, 0x4E, 0x47]);

        var started = new List<ProcessStartInfo>();
        await using var api = new SidecarHubApi(Engine.Options(tmp.Sub("run")));
        await using var vm = new MainWindowViewModel(api, HubSettings.Load(tmp.Sub("hub.json")), start: started.Add);
        var window = new MainWindow(vm) { Width = 1440, Height = 880 };
        window.Show();
        Ui.State = () => $"dialog: {vm.Dialog?.GetType().Name} “{vm.Dialog?.Error}”; hub error: “{vm.Error}”; status: “{vm.Status}”; "
            + $"works: {string.Join(", ", vm.Works.Select(w => w.Label))}; versions: {string.Join(", ", vm.WorkVersions.Select(v => v.NumberText))}; "
            + $"publish: {string.Join(", ", vm.PublishVersions.Select(p => $"{p.NumberText}{(p.IsLive ? " live" : "")}{(p.IsPromoted ? " promoted" : "")}"))}";
        Assert.True(await vm.OpenProjectAsync(root), vm.Error);
        Ui.Pump();

        // 1. The structure, from nothing: SEQ010 > anim task > Animation category.
        Ui.Click(Ui.Named<Button>(window, "NewSubprojectButton"));
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "SEQ010");
        Ui.Click(Ui.Button(window, "sequence"));
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && Ui.HasRow(window, "SEQ010"), "SEQ010");
        Ui.ContextMenu(window, Ui.Row(window, "SEQ010"), "New Task");
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "anim");
        Ui.Click(Ui.Button(window, "+ Animation"));
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && Ui.HasRow(window, "Animation"), "the Animation category");
        Ui.Click(Ui.Row(window, "Animation"));
        await Ui.Until(() => vm.HasCategory && vm.CurrentCategory?.Label == "Animation", "the category shown");
        Assert.Empty(vm.Works);

        // 2. New Work from File, from the works list's empty space. Errors stay inline.
        Ui.ContextMenu(window, Ui.Named<ListBox>(window, "WorksList"), "New Work from File…");
        Assert.IsType<WorkFromFileDialogViewModel>(vm.Dialog);
        Assert.Equal("New Work from File", Ui.Named<TextBlock>(window, "DialogTitle").Text);
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        Assert.Equal("Choose a file.", Ui.Named<TextBlock>(window, "DialogError").Text);
        Ui.Type(Ui.Named<TextBox>(window, "DialogFile"), Path.Combine(incoming, "nope.ma"));
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        Assert.StartsWith("There is no file at", Ui.Named<TextBlock>(window, "DialogError").Text);
        Ui.Type(Ui.Named<TextBox>(window, "DialogFile"), scene);
        Assert.Equal("maya", Ui.Named<TextBox>(window, "DialogDcc").Text); // from the extension
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "bad/name");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        Assert.Contains("cannot contain", Ui.Named<TextBlock>(window, "DialogError").Text);
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "blocking");
        Ui.Type(Ui.Named<TextBox>(window, "DialogNotes"), "Layout from the client");
        Assert.Equal($"Creates the Maya work {Blocking} with layout_blocking.ma copied in as v001. The original stays where it is.",
            Ui.Named<TextBlock>(window, "DialogOutcome").Text);
        Ui.Shoot(window, "12-new-work-from-file");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && vm.SelectedWork?.Label == Blocking && vm.WorkVersions.Count == 1, "the new work and its v001");
        var work = vm.SelectedWork!;
        Assert.Equal("maya", work.Dcc);
        var copied = Path.Combine(root, "SEQ010", "anim", "Animation", "maya", Blocking, $"{Blocking}_v001.ma");
        Assert.Equal("//Maya ASCII 2025 scene\n", File.ReadAllText(copied));
        Assert.True(File.Exists(scene)); // copied, never moved
        Assert.Equal(copied, vm.SelectedWorkVersion!.AbsPath);
        Assert.Equal("Layout from the client", Ui.Named<TextBlock>(window, "WorkVersionNotes").Text);

        // A file no DCC opens makes a standalone work (the button above the lists).
        Ui.Click(Ui.Named<Button>(window, "NewWorkFromFileButton"));
        Ui.Type(Ui.Named<TextBox>(window, "DialogFile"), image);
        Assert.Equal("standalone", Ui.Named<TextBox>(window, "DialogDcc").Text);
        var useSuggested = Ui.Named<Button>(window, "UseSuggestedName");
        Assert.Equal("Use “moodboard”", ((TextBlock)useSuggested.Content!).Text);
        Ui.Click(useSuggested);
        Assert.Equal("moodboard", Ui.Named<TextBox>(window, "DialogName").Text);
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && vm.Works.Count == 2, "the standalone work");
        Assert.Equal("standalone", vm.SelectedWork!.Dcc);
        Pick(window, "WorksList", o => o is WorkViewModel { Label: Blocking });
        await Ui.Until(() => vm.SelectedWork?.Label == Blocking && vm.WorkVersions.Count == 1, "back on the blocking work");

        // 3. Edit the notes of v001: an annotation; the history keeps the first text.
        Ui.Click(Ui.Named<Button>(window, "EditNotesButton"));
        var notes = Assert.IsType<NotesDialogViewModel>(vm.Dialog);
        await Ui.Until(() => notes.Log.Count == 1, "the notes log");
        Ui.Type(Ui.Named<TextBox>(window, "DialogNotes"), "Blocking approved by the sup");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && vm.SelectedWorkVersion?.Notes == "Blocking approved by the sup", "the edited notes");
        Assert.Equal("Blocking approved by the sup", Ui.Named<TextBlock>(window, "WorkVersionNotes").Text);
        Assert.True(vm.SelectedWorkVersion!.NotesEdited);
        Ui.Click(Ui.Named<Button>(window, "EditNotesButton"));
        notes = Assert.IsType<NotesDialogViewModel>(vm.Dialog);
        await Ui.Until(() => notes.Log.Count == 2, "the notes history");
        Assert.Equal(["Layout from the client", "Blocking approved by the sup"], notes.Log.Select(n => n.Text));
        Assert.True(notes.Log[1].IsCurrent);
        Ui.Shoot(window, "13-version-notes");
        Ui.Click(Ui.Named<Button>(window, "DialogCancel"));
        var record = await api.Connection!.Client.CallAsync<RecordDto>("records.get", new { handle = api.Handle, recordId = vm.SelectedWorkVersion.Id });
        Assert.Equal("Layout from the client", record!.BodyString("notes")); // records are write-once

        // 4. Another artist's DCC increments the work and publishes twice; the hub sees it live.
        await api.WaitForChangesAsync(0); // the event cursor starts here
        var dcc = Engine.DccSession(root, work.Id);
        var p1 = dcc.GetProperty("publish_version_ids")[0].GetString()!;
        var p2 = dcc.GetProperty("publish_version_ids")[1].GetString()!;
        vm.StartLiveUpdates(f => Dispatcher.UIThread.InvokeAsync(f));
        await Ui.Until(() => vm.WorkVersions.Count == 2 && vm.PublishVersions.Count == 2, "the DCC's work version and publishes, through events.poll");
        vm.StopLiveUpdates();
        Assert.Equal("Polish pass on the blocking", vm.WorkVersions[0].Notes);
        Assert.True(vm.WorkVersions.All(v => v.Published));

        // 5. Set Live and Promote from the Publish tab.
        Tab(window, "Publish");
        await Ui.Until(() => Ui.Items<PublishVersionViewModel>(window, "PublishVersionsList").Count == 2, "the publish versions list");
        Assert.True(vm.PublishVersions.Single(p => p.Id == p2).IsLive); // the newest publish is live
        Pick(window, "PublishVersionsList", o => o is PublishVersionViewModel p && p.Id == p1);
        Ui.Click(Ui.Named<Button>(window, "SetLiveButton"));
        await Ui.Until(() => vm.PublishVersions.SingleOrDefault(p => p.Id == p1)?.IsLive == true, "v001 live");
        Assert.False(Ui.Named<Button>(window, "SetLiveButton").IsEffectivelyEnabled); // it already is
        Pick(window, "PublishVersionsList", o => o is PublishVersionViewModel p && p.Id == p2);
        Ui.Click(Ui.Named<Button>(window, "PromoteButton"));
        await Ui.Until(() => vm.PublishVersions.SingleOrDefault(p => p.Id == p2)?.IsPromoted == true, "v002 promoted");
        var shown = await api.PublishVersionsAsync(work.Id);
        Assert.Equal((p1, p2), (shown.LiveId, shown.PromotedId));
        Ui.Shoot(window, "14-publish-live-promoted");

        var menu = Ui.OpenContextMenu(window, Ui.Item<PublishVersionViewModel>(window, "PublishVersionsList", p => p.Id == p2));
        Assert.Equal(["Set Live", "Promoted", "-", "Edit Notes…", "Delete Version…", "-", "Open Folder", "Copy Path"], Ui.MenuHeaders(window));
        Assert.False(menu.Items.OfType<MenuItem>().Single(m => (string)m.Header! == "Promoted").IsEnabled);
        Ui.Shoot(window, "15-publish-version-menu", menu);

        // 6. Delete the promoted publish version (confirmed), see it with Show deleted, restore it.
        Ui.ClickMenu(window, "Delete Version…");
        Assert.IsType<ConfirmDialogViewModel>(vm.Dialog);
        Assert.Equal($"Delete publish version v002 of {Blocking}?", Ui.Named<TextBlock>(window, "DeleteQuestion").Text);
        Assert.Contains(Ui.All<TextBlock>(window), t => t.Text == "It leaves the publish versions list. Nothing is promoted until you promote another one.");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && vm.PublishVersions.Count == 1, "v002 deleted");
        Assert.Null((await api.PublishVersionsAsync(work.Id)).PromotedId);
        Ui.Click(Ui.Named<CheckBox>(window, "ShowDeletedToggle"));
        await Ui.Until(() => vm.PublishVersions.Count == 2 && vm.PublishVersions.Any(p => p.IsDeleted), "the deleted v002 shown");
        Pick(window, "PublishVersionsList", o => o is PublishVersionViewModel { IsDeleted: true });
        Assert.False(Ui.Named<Button>(window, "SetLiveButton").IsEffectivelyEnabled);
        Ui.Click(Ui.Named<Button>(window, "RestorePublishVersionButton"));
        await Ui.Until(() => vm.PublishVersions.SingleOrDefault(p => p.Id == p2) is { IsDeleted: false, IsPromoted: true }, "v002 back, still promoted");

        // 7. Work versions: delete v002 from its menu, restore it the same way.
        Tab(window, "Works");
        await Ui.Until(() => Ui.Items<WorkVersionViewModel>(window, "WorkVersionsList").Count == 2, "the versions list");
        Ui.Click(Ui.Named<CheckBox>(window, "ShowDeletedToggle"));
        await Ui.Until(() => !vm.ShowDeleted && vm.LastLoad.IsCompleted && Ui.Items<WorkVersionViewModel>(window, "WorkVersionsList").Count == 2, "show deleted off");
        Ui.ContextMenu(window, Ui.Item<WorkVersionViewModel>(window, "WorkVersionsList", v => v.Number == 2), "Delete Version…");
        Assert.Equal($"Delete {Blocking} v002?", Ui.Named<TextBlock>(window, "DeleteQuestion").Text);
        Assert.Contains(Ui.All<TextBlock>(window), t => t.Text == "It leaves the versions list. Its publish versions stay as they are.");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && vm.WorkVersions.Count == 1 && vm.SelectedWorkVersion?.Number == 1, "v002 deleted, v001 selected");
        Assert.True(File.Exists(Path.Combine(root, "SEQ010", "anim", "Animation", "maya", Blocking, $"{Blocking}_v002.ma")));
        Ui.Click(Ui.Named<CheckBox>(window, "ShowDeletedToggle"));
        await Ui.Until(() => vm.WorkVersions.Count == 2, "the deleted v002 shown");
        menu = Ui.OpenContextMenu(window, Ui.Item<WorkVersionViewModel>(window, "WorkVersionsList", v => v.Number == 2));
        Assert.Equal(["Restore Version", "-", "Open Folder", "Copy Path"], Ui.MenuHeaders(window));
        Ui.ClickMenu(window, "Restore Version");
        await Ui.Until(() => vm.WorkVersions.All(v => !v.IsDeleted) && vm.SelectedWorkVersion?.Number == 2, "v002 restored");
        Ui.Click(Ui.Named<CheckBox>(window, "ShowDeletedToggle"));
        await Ui.Until(() => !vm.ShowDeleted && vm.LastLoad.IsCompleted && Ui.Items<WorkVersionViewModel>(window, "WorkVersionsList").Count == 2, "show deleted off");

        // 8. The work's own menu: Copy Path, Open Folder, Rename, Delete, Restore.
        menu = Ui.OpenContextMenu(window, Ui.Item<WorkViewModel>(window, "WorksList", w => w.Label == Blocking));
        Assert.Equal(["New Work from File…", "-", "Rename Work…", "Delete Work…", "-", "Open Folder", "Copy Path", "-", "Show Deleted"], Ui.MenuHeaders(window));
        Ui.Shoot(window, "11-works-menu", menu);
        Ui.ClickMenu(window, "Copy Path");
        var folder = Path.GetDirectoryName(copied)!;
        await Ui.Until(() => vm.LastCopied == folder, "the work's folder copied");
        Ui.ContextMenu(window, Ui.Item<WorkViewModel>(window, "WorksList", w => w.Label == Blocking), "Open Folder");
        await Ui.Until(() => started.Count > 0, "the folder opened");
        Assert.Contains(started[^1].ArgumentList, a => a.Contains(folder, StringComparison.Ordinal) || a.Contains(Blocking, StringComparison.Ordinal));

        Ui.ContextMenu(window, Ui.Item<WorkViewModel>(window, "WorksList", w => w.Label == Blocking), "Rename Work…");
        Assert.Equal("Rename Work", Ui.Named<TextBlock>(window, "DialogTitle").Text);
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "blocking?");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        Assert.Contains("cannot contain", Ui.Named<TextBlock>(window, "DialogError").Text);
        Ui.Type(Ui.Named<TextBox>(window, "DialogName"), "anim_blocking");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && vm.SelectedWork?.Label == "anim_blocking", "the work renamed");
        Assert.True(File.Exists(copied)); // folders and files keep their names

        Ui.ContextMenu(window, Ui.Item<WorkViewModel>(window, "WorksList", w => w.Label == "anim_blocking"), "Delete Work…");
        await Ui.Until(() => vm.Dialog is ConfirmDialogViewModel, "the delete confirmation");
        Assert.Equal("Delete the work “anim_blocking”?", Ui.Named<TextBlock>(window, "DeleteQuestion").Text);
        Assert.Contains(Ui.All<TextBlock>(window), t => t.Text == "The work disappears from the works list with its 2 work versions and its publish (2 publish versions).");
        Ui.Click(Ui.Named<Button>(window, "DialogSubmit"));
        await Ui.Until(() => vm.Dialog is null && vm.Works.All(w => w.Label != "anim_blocking"), "the work deleted");
        Assert.Equal("anim_Animation_moodboard", Assert.Single(vm.Works).Label);
        Assert.True(File.Exists(copied));
        Assert.DoesNotContain(await api.TreeAsync(), n => n.Id == work.Id);

        Ui.Click(Ui.Named<CheckBox>(window, "ShowDeletedToggle"));
        await Ui.Until(() => vm.Works.Any(w => w.IsDeleted), "the deleted work shown");
        menu = Ui.OpenContextMenu(window, Ui.Item<WorkViewModel>(window, "WorksList", w => w.IsDeleted));
        Assert.Equal(["Restore Work", "-", "Open Folder", "Copy Path"], Ui.MenuHeaders(window));
        Ui.ClickMenu(window, "Restore Work");
        await Ui.Until(() => vm.Works.Count == 2 && vm.Works.All(w => !w.IsDeleted) && vm.SelectedWork?.Label == "anim_blocking", "the work restored");
        await Ui.Until(() => vm.LastLoad.IsCompleted && vm.WorkVersions.Count == 2, "the restored work's 2 work versions listed");
        Assert.Contains(await api.TreeAsync(), n => n.Id == work.Id);
        // Let the restore's reload (presence included) finish before the sidecar goes away.
        await Ui.Until(() => !vm.RestoreWorkCommand.IsRunning, "the restore's reload finished");
        window.Close();
    }
}
