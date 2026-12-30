// x86 child process. Only try one preselected module per process, with its file locked.
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;

sealed class ComponentProbe {
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern IntPtr LoadLibraryEx(string name, IntPtr file, uint flags);
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern uint GetModuleFileName(IntPtr module, StringBuilder path, int size);
    [DllImport("kernel32.dll", SetLastError=true)]
    static extern bool FreeLibrary(IntPtr module);
    [DllImport("kernel32.dll")]
    static extern uint SetErrorMode(uint mode);

    static int Main(string[] args) {
        SetErrorMode(0x0001 | 0x0002 | 0x8000);
        string[] names = { "sc_app.dll", "sc_base.dll", "mew_lib.dll", "fp2asc.dll", "us_cg.dll", "PxMewUserIF.dll" };
        if (IntPtr.Size != 4 || args.Length != 2 || Array.IndexOf(names, args[0]) < 0) return 2;
        string path = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),
            args[0] == "PxMewUserIF.dll" ? "PxMEWNET" : @"Panasonic-ID SUNX Control\Control FPWIN Pro 7\Mak", args[0]);
        try {
            using (var file = File.OpenRead(path))
            using (var hash = SHA256.Create()) {
                var id = BitConverter.ToString(hash.ComputeHash(file)).Replace("-", "").ToLowerInvariant();
                if (id != args[1]) return 3;
                // Search only the DLL's own directory and Windows system libraries.
                IntPtr h = LoadLibraryEx(path, IntPtr.Zero, 0x900);
                if (h == IntPtr.Zero) {
                    int error = Marshal.GetLastWin32Error();
                    Console.WriteLine(error);
                    return 4;
                }
                var actual = new StringBuilder(32768);
                bool matches = GetModuleFileName(h, actual, actual.Capacity) != 0 &&
                    String.Equals(actual.ToString(), path, StringComparison.OrdinalIgnoreCase);
                if (!FreeLibrary(h)) return 5;
                if (!matches) return 6;
            }
            Console.WriteLine("x86");
            return 0;
        } catch (Exception) { return 7; }
    }
}
