using CommunityToolkit.Mvvm.ComponentModel;
using CommunityToolkit.Mvvm.Input;
using Tik.Hub.Services;

namespace Tik.Hub.ViewModels;

/// <summary>The settings panel: Python for the sidecar and one executable per DCC.</summary>
public sealed partial class SettingsViewModel : ObservableObject
{
    private readonly HubSettings _settings;

    public SettingsViewModel(HubSettings settings)
    {
        _settings = settings;
        Load();
    }

    public string FilePath => _settings.FilePath ?? HubSettings.DefaultPath();

    [ObservableProperty]
    private bool _isOpen;

    [ObservableProperty]
    private string _python = "";

    [ObservableProperty]
    private string _enginePath = "";

    [ObservableProperty]
    private string _maya = "";

    [ObservableProperty]
    private string _houdini = "";

    [ObservableProperty]
    private string _nuke = "";

    [ObservableProperty]
    private string _blender = "";

    [ObservableProperty]
    private string _message = "";

    private void Load()
    {
        Python = _settings.Python ?? "";
        EnginePath = _settings.EnginePath ?? "";
        Maya = Get("maya");
        Houdini = Get("houdini");
        Nuke = Get("nuke");
        Blender = Get("blender");
    }

    private string Get(string dcc) => _settings.DccExecutables.TryGetValue(dcc, out var v) ? v : "";

    [RelayCommand]
    private void Toggle()
    {
        if (!IsOpen)
        {
            Load();
            Message = "";
        }
        IsOpen = !IsOpen;
    }

    [RelayCommand]
    private void Save()
    {
        var pythonChanged = (_settings.Python ?? "") != Python.Trim() || (_settings.EnginePath ?? "") != EnginePath.Trim();
        _settings.Python = Blank(Python);
        _settings.EnginePath = Blank(EnginePath);
        Set("maya", Maya);
        Set("houdini", Houdini);
        Set("nuke", Nuke);
        Set("blender", Blender);
        try
        {
            _settings.Save();
            Message = pythonChanged ? "Saved. Restart the hub to use the new Python." : "Saved.";
            IsOpen = false;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            Message = $"Could not save: {ex.Message}";
        }
    }

    private void Set(string dcc, string value)
    {
        if (Blank(value) is { } path)
            _settings.DccExecutables[dcc] = path;
        else
            _settings.DccExecutables.Remove(dcc);
    }

    private static string? Blank(string value) => string.IsNullOrWhiteSpace(value) ? null : value.Trim().Trim('"');
}
