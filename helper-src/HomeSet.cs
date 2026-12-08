// Point the TV's Home button at another app, or put back the saved original.
// Runs on the TV as the SDK user (uid 901) under /usr/bin/dotnet, using the same two
// native calls as AeroTizen's MIT-licensed Home helper.
//
//   status
//   apply   <target> <expectedHome> <expectedMain>   refuses unless Home is currently the expected original
//   restore <home> <main>                             writes the saved original back
//   autostart <0|1>                                   "Start with Smart Hub Home" (so power-on opens Home)
//
// apply/restore change two values: the vconf key db/appfw/home_appid, and the app that owns
// the "main" operation. autostart changes one: db/menu/smart_hub/ontvsetting/auto_start.
// The startup app and boot settings are left alone.
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text.RegularExpressions;

internal static class HomeSet
{
    private const string Operation = "http://tizen.org/appcontrol/operation/main";
    private const string HomeKey = "db/appfw/home_appid";
    private const string AutoStartKey = "db/menu/smart_hub/ontvsetting/auto_start";

    [DllImport("libc.so.6")] private static extern uint getuid();
    [DllImport("libc.so.6")] private static extern void free(IntPtr value);
    [DllImport("libvconf.so.0")] private static extern IntPtr vconf_get_str(string key);
    [DllImport("libvconf.so.0")] private static extern int vconf_set_str(string key, string value);
    [DllImport("libvconf.so.0")] private static extern int vconf_get_int(string key, out int value);
    [DllImport("libvconf.so.0")] private static extern int vconf_set_int(string key, int value);
    [DllImport("libcapi-appfw-app-operation-tv.so.0")]
    private static extern int app_operation_get_current_app(string operation, out IntPtr appId);
    [DllImport("libcapi-appfw-app-operation-tv.so.0")]
    private static extern int app_operation_set_current_app(string operation, string appId);

    private static void Check(int code, string what) { if (code != 0) throw new Exception(what + " failed: " + code); }

    private static string Take(IntPtr p)
    {
        if (p == IntPtr.Zero) return null;
        try { return Marshal.PtrToStringAnsi(p); } finally { free(p); }
    }

    private static string MainOwner() { IntPtr p; Check(app_operation_get_current_app(Operation, out p), "read main owner"); return Take(p); }
    private static string Home() => Take(vconf_get_str(HomeKey));

    private static string AutoStart()
    {
        try { int v; return vconf_get_int(AutoStartKey, out v) == 0 ? v.ToString() : "?"; } catch { return "?"; }
    }

    private static void Print(string label) =>
        Console.WriteLine("HOMESET " + label + " main=" + MainOwner() + " home_appid=" + Home() + " autostart=" + AutoStart());

    private static bool ValidId(string id) =>
        !string.IsNullOrEmpty(id) && id.Length < 128 && Regex.IsMatch(id, "^[A-Za-z0-9._-]+$");

    private static bool Installed(string appId)
    {
        string package = appId.Split('.')[0];
        return Directory.Exists("/opt/usr/apps/" + package) || Directory.Exists("/opt/usr/globalapps/" + package)
            || Directory.Exists("/opt/usr/home/owner/apps_rw/" + package);
    }

    public static int Main(string[] args)
    {
        try
        {
            if (getuid() != 901) throw new Exception("expected SDK uid 901, got " + getuid());
            string cmd = args.Length > 0 ? args[0] : "status";
            Print("before");
            if (cmd == "apply")
            {
                if (args.Length != 4 || !ValidId(args[1]) || !ValidId(args[2]) || !ValidId(args[3]))
                    throw new Exception("usage: apply <target> <expectedHome> <expectedMain>");
                if (!Installed(args[1]))
                    Console.WriteLine("HOMESET warn: package folder for " + args[1] + " not found; continuing (path differs by firmware)");
                if (Home() != args[2] || MainOwner() != args[3])
                    throw new Exception("Home is not the expected original; nothing changed");
                Check(vconf_set_str(HomeKey, args[1]), "set " + HomeKey);
                int code = app_operation_set_current_app(Operation, args[1]);
                if (code != 0)
                {
                    // Never leave the two values disagreeing.
                    vconf_set_str(HomeKey, args[2]);
                    throw new Exception("set main owner failed: " + code + "; rolled back");
                }
            }
            else if (cmd == "restore")
            {
                if (args.Length != 3 || !ValidId(args[1]) || !ValidId(args[2]))
                    throw new Exception("usage: restore <home> <main>");
                Check(vconf_set_str(HomeKey, args[1]), "set " + HomeKey);
                Check(app_operation_set_current_app(Operation, args[2]), "set main owner");
            }
            else if (cmd == "autostart")
            {
                if (args.Length != 2 || (args[1] != "0" && args[1] != "1")) throw new Exception("usage: autostart <0|1>");
                Check(vconf_set_int(AutoStartKey, args[1] == "1" ? 1 : 0), "set " + AutoStartKey);
            }
            else if (cmd != "status") throw new Exception("unknown command " + cmd);
            Print("after");
            Console.WriteLine("HOMESET ok");
            return 0;
        }
        catch (Exception e)
        {
            Console.WriteLine("HOMESET error: " + e.Message);
            try { Print("now"); } catch { }
            return 1;
        }
    }
}
