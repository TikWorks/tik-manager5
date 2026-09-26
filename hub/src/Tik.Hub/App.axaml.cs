using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Markup.Xaml;
using Avalonia.Styling;

namespace Tik.Hub;

public partial class App : Application
{
    /// <summary>Builds the main window once the framework is up (set by Program).</summary>
    public static Func<Window>? CreateMainWindow { get; set; }

    public override void Initialize() => AvaloniaXamlLoader.Load(this);

    public override void OnFrameworkInitializationCompleted()
    {
        if (ApplicationLifetime is IClassicDesktopStyleApplicationLifetime desktop && CreateMainWindow is not null)
            desktop.MainWindow = CreateMainWindow();
        base.OnFrameworkInitializationCompleted();
    }

    /// <summary>"dark", "light" or anything else for the system theme.</summary>
    public static void ApplyTheme(string theme)
    {
        if (Current is null)
            return;
        Current.RequestedThemeVariant = theme switch
        {
            "dark" => ThemeVariant.Dark,
            "light" => ThemeVariant.Light,
            _ => ThemeVariant.Default,
        };
    }
}
