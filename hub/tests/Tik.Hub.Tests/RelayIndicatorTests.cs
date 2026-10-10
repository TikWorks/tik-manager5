using Avalonia.Controls;
using Avalonia.Controls.Shapes;
using Avalonia.Headless.XUnit;
using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;
using Tik.Hub.Views;

namespace Tik.Hub.Tests;

/// <summary>
/// The relay indicator in the status bar: hidden for a project without a relay, green
/// "Relay connected" when the relay answers, red "Relay unreachable" when it does not, with the
/// address and what that means in its tooltip. Fake engine for the window; a real sidecar for
/// the relay.status call itself.
/// </summary>
[Collection(Ui.Collection)]
public sealed class RelayIndicatorTests
{
    private const string Url = "http://relay.studio.example:8765";

    private static FakeHubApi Api()
    {
        var api = new FakeHubApi();
        var project = Make.Node("project", null, "Demo Show");
        var seq = Make.Node("subproject", project.Id, "SEQ010", "sequence");
        var anim = Make.Node("task", seq.Id, "anim");
        api.Nodes.AddRange([project, seq, anim, Make.Node("category", anim.Id, "Animation")]);
        return api;
    }

    [AvaloniaFact]
    public async Task Shows_whether_the_relay_answers()
    {
        using var tmp = new TempDir();
        var api = Api();
        await using var vm = new MainWindowViewModel(api, HubSettings.Load(tmp.Sub("hub.json")), start: _ => { });
        var window = new MainWindow(vm) { Width = 1440, Height = 880 };
        window.Show();
        bool Shown() => Ui.All<Border>(window).Any(b => b.Name == "RelayIndicator");

        // No relay: nothing in the status bar about it.
        Assert.True(await vm.OpenProjectAsync("/jobs/demo"), vm.Error);
        await vm.LastRelayCheck;
        Ui.Pump();
        Assert.Contains("relay.status", api.Calls);
        Assert.False(Shown());

        // Connected.
        api.Relay = new RelayStatus(true, Url, "connected", $"Version numbers come from the relay at {Url}.");
        await vm.RefreshRelayAsync();
        Ui.Pump();
        Assert.True(Shown());
        var indicator = Ui.Named<Border>(window, "RelayIndicator");
        Assert.Equal("Relay connected", Ui.Named<TextBlock>(window, "RelayText").Text);
        var dot = Ui.Named<Ellipse>(window, "RelayDot");
        Assert.Contains("live", dot.Classes);
        Assert.DoesNotContain("danger", dot.Classes);
        Assert.Contains(Url, ToolTip.GetTip(indicator) as string);
        Ui.Shoot(window, "50-relay-connected");

        // The relay stops answering: the next check turns the indicator red and says why.
        api.Relay = new RelayStatus(true, Url, "unreachable",
            $"the relay at {Url} is not answering (Connection refused). Saving a new version will fail until it is back (or offline mode is on).");
        await vm.RefreshRelayAsync();
        Ui.Pump();
        Assert.Equal("Relay unreachable", Ui.Named<TextBlock>(window, "RelayText").Text);
        Assert.Contains("danger", dot.Classes);
        Assert.DoesNotContain("live", dot.Classes);
        Assert.Contains("not answering", ToolTip.GetTip(indicator) as string);
        Ui.Shoot(window, "50-relay-unreachable");

        // Offline mode is a warning, not an error; closing the project hides it.
        api.Relay = new RelayStatus(true, Url, "offline", "Offline mode is on.");
        await vm.RefreshRelayAsync();
        Ui.Pump();
        Assert.Equal("Relay offline mode", Ui.Named<TextBlock>(window, "RelayText").Text);
        Assert.Contains("assumed", dot.Classes);
        vm.CloseProjectCommand.Execute(null);
        Ui.Pump();
        Assert.False(Shown());
        window.Close();
    }

    [SkippableFact]
    public async Task The_sidecar_reports_the_relay_a_project_names()
    {
        Engine.SkipIfMissing();
        using var tmp = new TempDir();
        var root = tmp.Sub("demo");
        Engine.Tik("init", root, "--name", "Demo", "--user", "arda");
        await using var api = new SidecarHubApi(Engine.Options(tmp.Sub("run")));
        await api.OpenProjectAsync(root);
        Assert.Equal(RelayStatus.Off, await api.RelayStatusAsync());

        // Point the project at a relay without giving this machine its secret (the secret
        // lives in a per-user file this test must not touch): configured, secret missing.
        Engine.Tik("relay", "use", root, "--url", "http://127.0.0.1:9");
        var status = await api.RelayStatusAsync();
        Assert.True(status.Configured);
        Assert.Equal("http://127.0.0.1:9", status.Url);
        Assert.Equal("no_secret", status.State);
        Assert.Contains("tik relay use", status.Message);
    }
}
