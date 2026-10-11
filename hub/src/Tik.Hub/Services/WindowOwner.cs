using System.Runtime.InteropServices;
using Avalonia.Controls;

namespace Tik.Hub.Services;

/// <summary>
/// Makes the hub an owned window of a DCC's main window (Windows only): it stays in front of
/// the DCC while the DCC has focus, and minimises and restores with it. Elsewhere it does
/// nothing and the hub is a free window.
/// </summary>
public static class WindowOwner
{
    private const int GwlpHwndParent = -8;

    /// <summary>True when <paramref name="owner"/> became the owner of <paramref name="window"/>.</summary>
    public static bool Set(Window window, long owner)
    {
        if (!OperatingSystem.IsWindows() || owner == 0)
            return false;
        var handle = window.TryGetPlatformHandle()?.Handle ?? IntPtr.Zero;
        if (handle == IntPtr.Zero || !IsWindow(new IntPtr(owner)))
            return false;
        if (IntPtr.Size == 8)
            SetWindowLongPtr(handle, GwlpHwndParent, new IntPtr(owner));
        else
            SetWindowLong(handle, GwlpHwndParent, (int)owner);
        return true;
    }

    [DllImport("user32.dll", EntryPoint = "SetWindowLongPtrW", SetLastError = true)]
    private static extern IntPtr SetWindowLongPtr(IntPtr hWnd, int nIndex, IntPtr dwNewLong);

    [DllImport("user32.dll", EntryPoint = "SetWindowLongW", SetLastError = true)]
    private static extern int SetWindowLong(IntPtr hWnd, int nIndex, int dwNewLong);

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool IsWindow(IntPtr hWnd);
}
