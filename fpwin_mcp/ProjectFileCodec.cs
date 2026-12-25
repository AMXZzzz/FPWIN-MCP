// Bridge to the installed 32-bit Panasonic container codec for normal FPX files.
// No password input, arbitrary DLL paths, project paths or IDE automation.
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;

sealed class ProjectFileCodec {
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern IntPtr LoadLibraryEx(string path, IntPtr file, uint flags);
    [DllImport("kernel32.dll", ExactSpelling=true, CharSet=CharSet.Ansi, SetLastError=true)]
    static extern IntPtr GetProcAddress(IntPtr handle, string name);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    delegate IntPtr FileInit(IntPtr instance, int format);
    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    delegate void FileEnd(IntPtr instance);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    [return: MarshalAs(UnmanagedType.I1)]
    delegate bool ConvertFile(IntPtr instance, IntPtr buffer, uint size);

    static Delegate Get(IntPtr h, string name, Type t) {
        IntPtr address = GetProcAddress(h, name);
        if (address == IntPtr.Zero) throw new InvalidOperationException("Unsupported codec ABI");
        return Marshal.GetDelegateForFunctionPointer(address, t);
    }

    static int Main(string[] args) {
        try {
            if (IntPtr.Size != 4 || args.Length != 1 || (args[0] != "read" && args[0] != "write")) return 2;
            string path = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),
                @"Panasonic-ID SUNX Control\Control FPWIN Pro 7\Mak\mew_lib.dll");
            using (var file = File.OpenRead(path))
            using (var hash = SHA256.Create()) {
                var id = BitConverter.ToString(hash.ComputeHash(file)).Replace("-", "").ToLowerInvariant();
                if (id != "7d62c66a5887bb22f7f01e8458e86a3e657e0d5f8fdd80365cc3e5636a4bb836" &&
                    id != "535e8174212f90d5f6ced38dde26f79c327ad3492cbd584ff6e4ffc19c76d2b0") return 3;
                IntPtr h = LoadLibraryEx(path, IntPtr.Zero, 0x900);
                if (h == IntPtr.Zero) throw new System.ComponentModel.Win32Exception();
                var init=(FileInit)Get(h, "??0CAesBitKey@@QAE@W4enumAesBitKey@@@Z", typeof(FileInit));
                var end=(FileEnd)Get(h,"??1CAesBitKey@@UAE@XZ", typeof(FileEnd));
                var f=(ConvertFile)Get(h, (args[0] == "read" ? "?Decrypt" : "?Encrypt") +
                    "@CAesDecEncryption@@SA_NABVCAesBitKey@@PAEI@Z",typeof(ConvertFile));
                using(var rd=new BinaryReader(Console.OpenStandardInput())) {
                    int n=rd.ReadInt32();
                    if (n<=0 || n>128*1024*1024 || n%16!=0) return 4;
                    var data=rd.ReadBytes(n);
                    if(data.Length!=n) return 5;
                    var obj = Marshal.AllocHGlobal(256);
                    var pin = GCHandle.Alloc(data, GCHandleType.Pinned);
                    try {
                        // The file container selector used by the installed FPX reader.
                        init(obj, 5);
                        try {
                            if(!f(obj,pin.AddrOfPinnedObject(),(uint)n)) return 6;
                        } finally { end(obj); }
                    } finally {
                        pin.Free();
                        Marshal.FreeHGlobal(obj);
                    }
                    using(var output=Console.OpenStandardOutput()) output.Write(data,0,n);
                }
            }
            return 0;
        } catch (Exception e) { Console.Error.WriteLine(e.Message); return 1; }
    }
}
