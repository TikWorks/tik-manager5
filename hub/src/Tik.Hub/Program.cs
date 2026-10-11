using Avalonia;
using Avalonia.Threading;
using Tik.Hub.Rpc;
using Tik.Hub.Services;
using Tik.Hub.ViewModels;
using Tik.Hub.Views;

namespace Tik.Hub;

/// <summary>
/// <c>Tik.Hub [PROJECT_ROOT] [--python PATH] [--engine-path DIR] [--focus ID] [--runtime-dir DIR] [--no-attach] [--smoke] [--version]</c>.
/// Also reads <c>TIK_PROJECT_ROOT</c> and <c>TIK_FOCUS_ID</c>, which the DCC panel's "Open hub" sets.
/// <c>--smoke</c> opens the project through the sidecar without a window and exits 0 when that
/// worked (the installers' smoke tests run it).
/// </summary>
internal static class Program
{
    [STAThread]
    public static int Main(string[] args)
    {
        HubArguments parsed;
        try
        {
            parsed = HubArguments.Parse(args);
        }
        catch (ArgumentException ex)
        {
            Console.Error.WriteLine(ex.Message);
            Console.Error.WriteLine(HubArguments.Usage);
            return 2;
        }
        if (parsed.Help)
        {
            Console.WriteLine(HubArguments.Usage);
            return 0;
        }
        if (parsed.Version)
        {
            Console.WriteLine($"Tik.Hub {Smoke.HubVersion}");
            return 0;
        }

        var settings = HubSettings.Load();
        var options = new SidecarOptions
        {
            Python = parsed.Python ?? settings.Python ?? SidecarOptions.DefaultPython(),
            EnginePath = parsed.EnginePath ?? settings.EnginePath,
            RuntimeDir = parsed.RuntimeDir,
            AllowAttach = !parsed.NoAttach,
        };
        if (parsed.Smoke)
        {
            var root = parsed.Project ?? Environment.GetEnvironmentVariable("TIK_PROJECT_ROOT");
            return Smoke.RunAsync(options, root, Console.Out, Console.Error).GetAwaiter().GetResult();
        }
        var api = new SidecarHubApi(options);
        var viewModel = new MainWindowViewModel(api, settings) { Theme = settings.Theme };
        var project = parsed.Project ?? Environment.GetEnvironmentVariable("TIK_PROJECT_ROOT");
        var focus = parsed.Focus ?? Environment.GetEnvironmentVariable("TIK_FOCUS_ID");

        App.CreateMainWindow = () =>
        {
            var window = new MainWindow(viewModel);
            App.ApplyTheme(settings.Theme);
            window.Opened += async (_, _) =>
            {
                // Opened from a DCC's shelf: the sidecar runs inside it and the DCC bar shows.
                await viewModel.AttachDccAsync(f => Dispatcher.UIThread.InvokeAsync(f));
                if (viewModel.Dcc is { } dcc)
                {
                    window.Title = $"Tik Manager 5 - {Display.DccName(dcc.Name)}";
                    if (dcc.WindowHandle is { } owner)
                        WindowOwner.Set(window, owner);
                }
                if (!string.IsNullOrEmpty(project))
                {
                    viewModel.ProjectPathInput = project;
                    if (await viewModel.OpenProjectAsync(project) && !string.IsNullOrEmpty(focus))
                        await viewModel.FocusAsync(focus);
                }
                viewModel.StartLiveUpdates(f => Dispatcher.UIThread.InvokeAsync(f));
            };
            window.Closed += async (_, _) =>
            {
                viewModel.StopDcc();
                await viewModel.DisposeAsync();
            };
            return window;
        };
        return BuildAvaloniaApp().StartWithClassicDesktopLifetime(args);
    }

    public static AppBuilder BuildAvaloniaApp() =>
        AppBuilder.Configure<App>()
            .UsePlatformDetect()
            .WithInterFont()
            .LogToTrace();
}

public sealed record HubArguments(
    string? Project,
    string? Python,
    string? EnginePath,
    string? Focus,
    string? RuntimeDir,
    bool NoAttach,
    bool Help,
    bool Smoke = false,
    bool Version = false)
{
    public const string Usage =
        "usage: Tik.Hub [PROJECT_ROOT] [--python PATH] [--engine-path DIR] [--focus ID] [--runtime-dir DIR] [--no-attach] [--smoke] [--version]";

    public static HubArguments Parse(IReadOnlyList<string> args)
    {
        string? project = null, python = null, engine = null, focus = null, runtime = null;
        bool noAttach = false, help = false, smoke = false, version = false;
        for (var i = 0; i < args.Count; i++)
        {
            var arg = args[i];
            string Value() => i + 1 < args.Count ? args[++i] : throw new ArgumentException($"{arg} needs a value");
            switch (arg)
            {
                case "--python": python = Value(); break;
                case "--engine-path": engine = Value(); break;
                case "--focus": focus = Value(); break;
                case "--runtime-dir": runtime = Value(); break;
                case "--no-attach": noAttach = true; break;
                case "--smoke": smoke = true; break;
                case "--version": version = true; break;
                case "-h" or "--help": help = true; break;
                default:
                    if (arg.StartsWith("--", StringComparison.Ordinal))
                        throw new ArgumentException($"unknown option {arg}");
                    if (project is not null)
                        throw new ArgumentException("only one project root may be given");
                    project = arg;
                    break;
            }
        }
        return new HubArguments(project, python, engine, focus, runtime, noAttach, help, smoke, version);
    }
}
