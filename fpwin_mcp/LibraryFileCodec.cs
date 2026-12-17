// Local stream adapter for plain Pro7 user libraries. No library paths, passwords,
// or custom DLLs are accepted from the client. Only framed bytes go over stdio.
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;

sealed class LibraryFileCodec {
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern IntPtr LoadLibraryEx(string path, IntPtr file, uint flags);
    [DllImport("kernel32.dll", ExactSpelling=true, CharSet=CharSet.Ansi, SetLastError=true)]
    static extern IntPtr GetProcAddress(IntPtr handle, string name);
    [DllImport("kernel32.dll")]
    static extern uint SetErrorMode(uint mode);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    delegate IntPtr NewStream(IntPtr obj, int unicode, int offset, int flag, IntPtr err);
    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    delegate int Put(IntPtr obj,IntPtr data,int n,int flag,IntPtr err);
    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    delegate void EndStream(IntPtr obj);
    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    delegate int Size(IntPtr obj);
    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    delegate IntPtr BufferPtr(IntPtr obj);
    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    [return: MarshalAs(UnmanagedType.I1)]
    delegate bool Encode(IntPtr obj, ushort format);
    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    [return: MarshalAs(UnmanagedType.I1)]
    delegate bool Decode(IntPtr obj, out ushort format);

    const int Block = 2048;
    const int Limit = 16 * 1024 * 1024;

    static Delegate Get(IntPtr h, string name, Type t) {
        IntPtr address = GetProcAddress(h, name);
        if (address == IntPtr.Zero) throw new InvalidOperationException("Unsupported stream ABI");
        return Marshal.GetDelegateForFunctionPointer(address, t);
    }
    static int Main(string[] args) {
        try {
            SetErrorMode(3);
            if (IntPtr.Size != 4 || args.Length != 1 || (args[0] != "read" && args[0] != "write")) return 2;
            bool encoding = args[0] == "write";
            string path = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),
                @"Panasonic-ID SUNX Control\Control FPWIN Pro 7\Mak\sc_base.dll");
            using (var file = File.OpenRead(path))
            using (var hash = SHA256.Create()) {
                var id = BitConverter.ToString(hash.ComputeHash(file)).Replace("-", "").ToLowerInvariant();
                if (id != "4ee555515801fc903dfd197eb83b16a6cb6601a874849eeee8204612cb907f3f") return 3;
                IntPtr h = LoadLibraryEx(path, IntPtr.Zero, 0x900);
                if (h == IntPtr.Zero) throw new System.ComponentModel.Win32Exception();
                var init=(NewStream)Get(h,"??0CHeapStream@@QAE@_NH0PAW4enumStreamError@@@Z",typeof(NewStream));
                var put=(Put)Get(h,"?WriteByteData@CHeapStream@@UAEHPBEH_NPAW4enumStreamError@@@Z",typeof(Put));
                var done=(EndStream)Get(h,"??1CHeapStream@@UAE@XZ",typeof(EndStream));
                var size=(Size)Get(h,"?GetDataAreaSizeInByte@CHeapStream@@UBEHXZ",typeof(Size));
                var buf=(BufferPtr)Get(h,"?GetDataAreaPointer@CHeapStream@@UBEPAEXZ",typeof(BufferPtr));
                var write=(Encode)Get(h,"?EncryptDataArea@CHeapStream@@QAE_NG@Z",typeof(Encode));
                var read=(Decode)Get(h,"?DecryptDataArea@CHeapStream@@QAE_NPAG@Z",typeof(Decode));
                using(var rd=new BinaryReader(Console.OpenStandardInput()))
                using(var output=Console.OpenStandardOutput()) {
                    ushort format=rd.ReadUInt16();
                    int n=rd.ReadInt32();
                    if(n<=0 || n>Limit || (format!=99 && format!=101)) return 4;
                    // Use bounded native streams. Do not depend on a running IDE message loop.
                    for (int pos=0;pos<n;pos+=Block) {
                        int count=Math.Min(n-pos,Block);
                        int stored=(count+7)&~7;
                        int len=encoding?count:stored;
                        var input=new byte[encoding?count:6+stored];
                        if(!encoding) {
                            Array.Copy(BitConverter.GetBytes(format),0,input,0,2);
                            Array.Copy(BitConverter.GetBytes(count),0,input,2,4);
                        }
                        var bytes=rd.ReadBytes(len);
                        if(bytes.Length!=len) return 4;
                        Array.Copy(bytes,0,input,encoding?0:6,len);
                        IntPtr obj=Marshal.AllocHGlobal(4096);
                        IntPtr err=Marshal.AllocHGlobal(4);
                        Marshal.WriteInt32(err,0);
                        var pin=GCHandle.Alloc(input, GCHandleType.Pinned);
                        try {
                            init(obj,1,0,0,err);
                            try {
                                if(put(obj,pin.AddrOfPinnedObject(),input.Length,0,err)!=input.Length ||
                                   size(obj)!=input.Length || Marshal.ReadInt32(err)!=0) return 5;
                                if(encoding) {
                                    if(!write(obj,format) || size(obj)!=stored+6) return 6;
                                } else {
                                    ushort actual;
                                    if(!read(obj,out actual) || actual!=format || size(obj)!=count) return 7;
                                }
                                var result=new byte[encoding?stored:count];
                                Marshal.Copy(IntPtr.Add(buf(obj),encoding?6:0),result,0,result.Length);
                                output.Write(result,0,result.Length);
                            } finally {done(obj);}
                        } finally {pin.Free(); Marshal.FreeHGlobal(err); Marshal.FreeHGlobal(obj);}
                    }
                }
            }
            return 0;
        } catch (Exception e) {Console.Error.WriteLine(e.Message); return 1;}
    }
}
