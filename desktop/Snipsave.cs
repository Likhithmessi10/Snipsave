// The Windows app: shows the page from web/ in its own window, runs the download engine behind it,
// saves files to Downloads\Snipsave and installs new versions. The Android app's MainActivity does the same job.
// Compiled with the C# compiler that ships with Windows, so this stays within C# 5.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Win32;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: AssemblyTitle("Snipsave")]
[assembly: AssemblyProduct("Snipsave")]
[assembly: AssemblyVersion(Snipsave.Build.FileVersion)]

namespace Snipsave {

static class Program {
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)] static extern int SetCurrentProcessExplicitAppUserModelID(string id);

    [STAThread] static void Main(string[] options) {
        bool quiet = Array.IndexOf(options, "--quiet") >= 0;   // started with Windows: straight to the tray
        // A second start brings the open window forward instead.
        bool first;
        using (var only = new Mutex(true, "Snipsave.Window", out first))
        using (var wake = new EventWaitHandle(false, EventResetMode.AutoReset, "Snipsave.Show")) {
            if (!first) { if (!quiet) wake.Set(); return; }
            SetCurrentProcessExplicitAppUserModelID("Snipsave.App");
            ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            var window = new Window(quiet);
            var waiting = new Thread(delegate() {
                while (true) {
                    wake.WaitOne();
                    try { window.BeginInvoke((Action)window.ComeForward); } catch (InvalidOperationException) { return; }
                }
            });
            waiting.IsBackground = true;
            waiting.Start();
            Application.Run(window);
            GC.KeepAlive(only);
        }
    }
}

static class Places {
    public static readonly string App = AppDomain.CurrentDomain.BaseDirectory;
    public static readonly string Data = Environment.GetEnvironmentVariable("SNIPSAVE_DATA")
        ?? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Snipsave");
    public static readonly string Saved = Path.Combine(Downloads(), "Snipsave");

    [DllImport("shell32.dll")] static extern int SHGetKnownFolderPath([MarshalAs(UnmanagedType.LPStruct)] Guid id, uint flags, IntPtr token, out IntPtr path);

    static string Downloads() {
        IntPtr text;
        if (SHGetKnownFolderPath(new Guid("374DE290-123F-4564-9164-39C4925E467B"), 0, IntPtr.Zero, out text) != 0)
            return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "Downloads");
        try { return Marshal.PtrToStringUni(text); } finally { Marshal.FreeCoTaskMem(text); }
    }

    public static void Log(string text) {
        try {
            string file = Path.Combine(Data, "log.txt");
            if (File.Exists(file) && new FileInfo(file).Length > 1000000) File.Delete(file);
            File.AppendAllText(file, DateTime.Now.ToString("s") + " " + text + Environment.NewLine);
        } catch (Exception) { /* a log must never get in the way */ }
    }
}

/// <summary>The Python download engine, a child process that answers on 127.0.0.1.</summary>
sealed class Engine {
    public readonly string Token;
    public string Address;
    Process process;

    public Engine() {
        var bytes = new byte[24];
        using (var random = RandomNumberGenerator.Create()) random.GetBytes(bytes);
        Token = BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant();
    }

    public bool Running { get { return process != null && !process.HasExited; } }

    public void Start() {
        string engine = Path.Combine(Places.App, "engine");
        var start = new ProcessStartInfo(Path.Combine(engine, @"python\python.exe"), "-X utf8 -u \"" + Path.Combine(engine, "phone_server.py") + "\"");
        start.WorkingDirectory = engine;
        start.UseShellExecute = false;
        start.CreateNoWindow = true;
        start.RedirectStandardInput = start.RedirectStandardOutput = start.RedirectStandardError = true;
        start.StandardOutputEncoding = start.StandardErrorEncoding = Encoding.UTF8;
        var env = start.EnvironmentVariables;
        env["FFMPEG"] = Path.Combine(engine, "ffmpeg.exe");
        env["QUICKJS"] = Path.Combine(engine, "qjs.exe");
        env["DATA_DIR"] = Path.Combine(Places.Data, "work");
        env["UPDATE_DIR"] = Path.Combine(Places.Data, "updates");
        env["KEEP_MINUTES"] = "10";
        env["MAX_QUEUE"] = "60";
        env["PORT"] = "47823";
        env["APP_TOKEN"] = Token;
        env.Remove("OLD_FFMPEG");
        process = Process.Start(start);
        process.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e) { if (e.Data != null) Places.Log(e.Data); };
        process.BeginErrorReadLine();
        string line;
        while ((line = process.StandardOutput.ReadLine()) != null) {
            Places.Log(line);
            if (!line.StartsWith("READY ")) continue;
            Address = "http://127.0.0.1:" + line.Split(' ')[1];
            var rest = process.StandardOutput;
            ThreadPool.QueueUserWorkItem(delegate {
                try { string next; while ((next = rest.ReadLine()) != null) Places.Log(next); } catch (Exception) { /* it ended */ }
            });
            return;
        }
        throw new IOException("The download engine stopped. Details are in " + Path.Combine(Places.Data, "log.txt"));
    }

    /// <summary>Closing its input tells the engine to stop its work and leave.</summary>
    public void Stop() {
        if (!Running) return;
        try {
            process.StandardInput.Close();
            if (!process.WaitForExit(4000)) process.Kill();
            process.WaitForExit(2000);
        } catch (Exception) { /* already gone */ }
    }

    public HttpWebRequest Request(string path) {
        var request = (HttpWebRequest)WebRequest.Create(Address + path);
        request.Proxy = null;
        request.Headers["Cookie"] = "app=" + Token;
        request.Timeout = request.ReadWriteTimeout = 60000;
        return request;
    }
}

sealed class Release {
    public string Version, Notes, Url, Sha256;
    public long Size;

    // GitHub's files come from several servers, and some connections can't reach them all. Windows needs 21 seconds
    // to give up on one and try the next, so anything shorter would never get past the first.
    const int Patience = 100000;

    /// <summary>The newest published version if it is newer than this one, else null.</summary>
    public static Release Find() {
        var request = (HttpWebRequest)WebRequest.Create(Build.UpdateUrl);
        request.UserAgent = "Snipsave";
        request.Timeout = Patience;
        request.ReadWriteTimeout = 30000;
        request.CachePolicy = new System.Net.Cache.RequestCachePolicy(System.Net.Cache.RequestCacheLevel.NoCacheNoStore);
        string text;
        try {
            using (var answer = request.GetResponse())
            using (var reader = new StreamReader(answer.GetResponseStream(), Encoding.UTF8)) text = reader.ReadToEnd();
        } catch (WebException none) {
            var answer = none.Response as HttpWebResponse;
            if (answer != null && answer.StatusCode == HttpStatusCode.NotFound) return null;   // nothing published yet
            throw;
        }
        var about = Json.Read(text);
        var files = (Dictionary<string, object>)about["files"];
        if (Convert.ToInt32(about["versionCode"]) <= Build.Code || !files.ContainsKey("windows")) return null;
        var file = (Dictionary<string, object>)files["windows"];
        return new Release {
            Version = (string)about["version"], Notes = about.ContainsKey("notes") ? (string)about["notes"] : "",
            Url = (string)file["url"], Sha256 = (string)file["sha256"], Size = Convert.ToInt64(file["size"])
        };
    }

    /// <summary>Downloads the installer and returns its path once its checksum is right.</summary>
    public string Download(Action<int> progress) {
        string folder = Path.Combine(Places.Data, "installer");
        if (Directory.Exists(folder)) Directory.Delete(folder, true);
        Directory.CreateDirectory(folder);
        string target = Path.Combine(folder, "Snipsave-Setup.exe");
        var request = (HttpWebRequest)WebRequest.Create(Url);
        request.UserAgent = "Snipsave";
        request.Timeout = Patience;
        request.ReadWriteTimeout = 30000;
        using (var hash = SHA256.Create()) {
            using (var answer = request.GetResponse())
            using (var source = answer.GetResponseStream())
            using (var output = File.Create(target)) {
                var buffer = new byte[128 * 1024];
                long done = 0;
                int count, last = -1;
                while ((count = source.Read(buffer, 0, buffer.Length)) > 0) {
                    output.Write(buffer, 0, count);
                    hash.TransformBlock(buffer, 0, count, null, 0);
                    done += count;
                    int percent = (int)Math.Min(100, done * 100 / Size);
                    if (percent != last) progress(last = percent);
                }
            }
            hash.TransformFinalBlock(new byte[0], 0, 0);
            string actual = BitConverter.ToString(hash.Hash).Replace("-", "");
            if (!actual.Equals(Sha256, StringComparison.OrdinalIgnoreCase)) {
                File.Delete(target);
                throw new IOException("The update arrived damaged");
            }
        }
        return target;
    }
}

static class Json {
    static JavaScriptSerializer New() { return new JavaScriptSerializer { MaxJsonLength = 64 * 1024 * 1024 }; }
    public static Dictionary<string, object> Read(string text) { return New().Deserialize<Dictionary<string, object>>(text); }
    public static string Write(object value) { return New().Serialize(value); }
}

sealed class Window : Form {
    [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr window, int what, ref int value, int size);

    readonly Engine engine = new Engine();
    readonly Label notice = new Label();
    readonly HashSet<string> active = new HashSet<string>();
    readonly System.Windows.Forms.Timer clock = new System.Windows.Forms.Timer();
    WebView2 web;
    CoreWebView2Environment environment;
    Card card;
    readonly NotifyIcon tray = new NotifyIcon();
    Release update;
    bool starting, updating, leaving;
    readonly string libraryFile = Path.Combine(Places.Data, "library.json");
    readonly string windowFile = Path.Combine(Places.Data, "window.json");
    readonly string settingsFile = Path.Combine(Places.Data, "settings.json");
    readonly string rulesFile = Path.Combine(Places.Data, "rules.json");
    bool watching, quiet, toldAboutTray;

    public Window(bool quiet) {
        this.quiet = quiet;
        Directory.CreateDirectory(Places.Data);
        Text = "Snipsave";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        AutoScaleMode = AutoScaleMode.None;
        float scale;
        using (var screen = Graphics.FromHwnd(IntPtr.Zero)) scale = screen.DpiX / 96f;
        var room = Screen.PrimaryScreen.WorkingArea.Size;
        Size = new Size(Math.Min((int)(1180 * scale), room.Width * 9 / 10), Math.Min((int)(800 * scale), room.Height * 9 / 10));
        MinimumSize = new Size((int)(420 * scale), (int)(540 * scale));
        StartPosition = FormStartPosition.CenterScreen;
        notice.Dock = DockStyle.Fill;
        notice.TextAlign = ContentAlignment.MiddleCenter;
        notice.Font = new Font("Segoe UI", 12);
        notice.Click += delegate { if (!starting && web == null) Launch(); };
        Controls.Add(notice);
        Recolour(null, null);
        Microsoft.Win32.SystemEvents.UserPreferenceChanged += Recolour;
        clock.Interval = 60 * 60 * 1000;
        clock.Tick += delegate { CheckForUpdate(); };
        clock.Start();
        try {
            var kept = Json.Read(File.ReadAllText(settingsFile));
            watching = (bool)kept["watch"];
            toldAboutTray = (bool)kept["told"];
        } catch (Exception) { /* nothing chosen yet */ }
        tray.Text = "Snipsave";
        tray.Icon = Icon;
        tray.ContextMenuStrip = new ContextMenuStrip();
        tray.ContextMenuStrip.Items.Add("Open Snipsave", null, delegate { ComeForward(); });
        tray.ContextMenuStrip.Items.Add("Stop watching for links", null, delegate { Watch(false); });
        tray.ContextMenuStrip.Items.Add("Quit", null, delegate { quitting = true; Close(); });
        tray.MouseClick += delegate(object s, MouseEventArgs e) { if (e.Button == MouseButtons.Left) ComeForward(); };
        tray.BalloonTipClicked += delegate { ComeForward(); };
        tray.Visible = watching;
    }

    /// <summary>A quiet start loads everything but keeps the window out of sight.</summary>
    protected override void SetVisibleCore(bool value) {
        if (quiet && value) {
            quiet = false;
            if (watching) {
                CreateHandle();
                base.SetVisibleCore(false);
                Launch();
                return;
            }
        }
        base.SetVisibleCore(value);
    }

    // ------------------------------------------------------------------ window

    static bool Dark() {
        object light = Microsoft.Win32.Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme", 1);
        return light is int && (int)light == 0;
    }

    /// <summary>Match the window's own colours to the page, which follows the Windows theme by itself.</summary>
    void Recolour(object sender, Microsoft.Win32.UserPreferenceChangedEventArgs change) {
        if (InvokeRequired) { BeginInvoke((Action)delegate { Recolour(sender, change); }); return; }
        bool dark = Dark();
        BackColor = notice.BackColor = dark ? Color.FromArgb(15, 15, 18) : Color.White;
        notice.ForeColor = dark ? Color.FromArgb(246, 245, 248) : Color.FromArgb(23, 22, 26);
        if (web != null) web.DefaultBackgroundColor = BackColor;
        if (IsHandleCreated) { int on = dark ? 1 : 0; DwmSetWindowAttribute(Handle, 20, ref on, 4); }
    }

    protected override void OnHandleCreated(EventArgs e) {
        base.OnHandleCreated(e);
        Recolour(null, null);
        AddClipboardFormatListener(Handle);
    }

    protected override void OnHandleDestroyed(EventArgs e) { RemoveClipboardFormatListener(Handle); base.OnHandleDestroyed(e); }

    protected override void WndProc(ref Message m) {
        if (m.Msg == 0x031D && watching && !leaving) Copied();   // WM_CLIPBOARDUPDATE
        base.WndProc(ref m);
    }

    protected override void OnLoad(EventArgs e) {
        base.OnLoad(e);
        try {
            var last = Json.Read(File.ReadAllText(windowFile));
            var bounds = new Rectangle(Convert.ToInt32(last["x"]), Convert.ToInt32(last["y"]), Convert.ToInt32(last["w"]), Convert.ToInt32(last["h"]));
            foreach (Screen screen in Screen.AllScreens) {
                var seen = Rectangle.Intersect(screen.WorkingArea, bounds);
                if (seen.Width > 200 && seen.Height > 200) { Bounds = bounds; break; }
            }
            if ((bool)last["max"]) WindowState = FormWindowState.Maximized;
        } catch (Exception) { /* first start */ }
        placed = true;
        if (web == null) Launch();
    }

    public void ComeForward() {
        Show();
        if (WindowState == FormWindowState.Minimized) WindowState = FormWindowState.Normal;
        Activate();
    }

    protected override void OnFormClosing(FormClosingEventArgs e) {
        if (!leaving && !quitting && watching && e.CloseReason == CloseReason.UserClosing) {
            e.Cancel = true;
            KeepPlace();
            Hide();
            if (!toldAboutTray) {
                toldAboutTray = true;
                KeepSettings();
                tray.ShowBalloonTip(8000, "Snipsave is still on", "It's watching for copied links. To stop it, right-click its icon here and choose Quit.", ToolTipIcon.None);
            }
            return;
        }
        if (!leaving && active.Count > 0 && e.CloseReason == CloseReason.UserClosing
            && MessageBox.Show(this, "A download is still running. Closing Snipsave will stop it.", "Snipsave",
                MessageBoxButtons.OKCancel, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.OK) {
            e.Cancel = true;
            quitting = false;
            return;
        }
        KeepPlace();
        leaving = true;
        tray.Visible = false;
        if (card != null) card.Close();
        Hide();
        engine.Stop();
        base.OnFormClosing(e);
    }

    bool placed;

    void KeepPlace() {
        if (!placed) return;   // the window never opened
        var place = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
        try {
            File.WriteAllText(windowFile, Json.Write(new Dictionary<string, object> {
                { "x", place.X }, { "y", place.Y }, { "w", place.Width }, { "h", place.Height }, { "max", WindowState == FormWindowState.Maximized } }));
        } catch (IOException) { /* the size is only a convenience */ }
    }

    // ------------------------------------------------------------------- start

    async void Launch() {
        if (starting || leaving) return;
        starting = true;
        if (web != null) { Controls.Remove(web); web.Dispose(); web = null; }
        if (card != null) { card.Dispose(); card = null; }   // its page belongs to the old engine
        notice.Text = "Getting ready";
        try {
            await Task.Run((Action)delegate { if (!engine.Running) engine.Start(); });
            if (leaving) return;
            await ShowPage();
            CheckForUpdate();
        } catch (WebView2RuntimeNotFoundException) {
            notice.Text = "Snipsave needs Microsoft Edge WebView2.\nInstall it from the page that just opened, then click here.";
            Browse("https://go.microsoft.com/fwlink/p/?LinkId=2124703");
        } catch (Exception failed) {
            Places.Log("Start failed: " + failed);
            if (web != null) { Controls.Remove(web); web.Dispose(); web = null; }
            notice.Text = "Snipsave couldn't start. Click to try again.\n\n" + failed.Message;
        } finally { starting = false; }
    }

    async Task ShowPage() {
        web = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = BackColor, Visible = false };
        Controls.Add(web);
        if (environment == null) environment = await CoreWebView2Environment.CreateAsync(null, Path.Combine(Places.Data, "web"));
        await web.EnsureCoreWebView2Async(environment);
        var core = web.CoreWebView2;
        Restrict(core);
        string home = engine.Address + "/";
        var cookie = core.CookieManager.CreateCookie("app", engine.Token, "127.0.0.1", "/");
        cookie.IsHttpOnly = true;
        cookie.SameSite = CoreWebView2CookieSameSiteKind.Strict;
        core.CookieManager.AddOrUpdateCookie(cookie);

        string library = "[]";
        try { library = File.ReadAllText(libraryFile); } catch (IOException) { /* nothing saved yet */ }
        string rules = "";
        try { rules = File.ReadAllText(rulesFile); } catch (IOException) { /* nothing chosen yet */ }
        // Only our own page gets the channel; the embedded YouTube player doesn't.
        await core.AddScriptToExecuteOnDocumentCreatedAsync(
            "if(window===top&&location.origin===" + Json.Write(engine.Address) + "){window.SnipsaveNative={desktop:true,library:" + Json.Write(library) + ",rules:" + Json.Write(rules)
            + ",postMessage:t=>chrome.webview.postMessage(t)};chrome.webview.addEventListener('message',e=>SnipsaveNative.onmessage&&SnipsaveNative.onmessage({data:e.data}))}");
        core.WebMessageReceived += delegate(object s, CoreWebView2WebMessageReceivedEventArgs e) {
            if (!e.Source.StartsWith(home)) return;
            try { Act(Json.Read(e.TryGetWebMessageAsString())); }
            catch (Exception failed) { Places.Log("Message failed: " + failed); }
        };
        core.NavigationStarting += delegate(object s, CoreWebView2NavigationStartingEventArgs e) {
            if (e.Uri.StartsWith(home)) return;
            e.Cancel = true;
            if (e.IsUserInitiated) Browse(e.Uri);
        };
        core.NewWindowRequested += delegate(object s, CoreWebView2NewWindowRequestedEventArgs e) {
            e.Handled = true;
            if (e.IsUserInitiated) Browse(e.Uri);
        };
        core.PermissionRequested += delegate(object s, CoreWebView2PermissionRequestedEventArgs e) { e.State = CoreWebView2PermissionState.Deny; };
        core.ContainsFullScreenElementChanged += delegate { Fullscreen(core.ContainsFullScreenElement); };
        core.ProcessFailed += delegate(object s, CoreWebView2ProcessFailedEventArgs e) {
            Places.Log("Page failed: " + e.ProcessFailedKind);
            if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.BrowserProcessExited || e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited)
                BeginInvoke((Action)Launch);
        };
        core.NavigationCompleted += delegate { web.Visible = true; web.BringToFront(); web.Focus(); };
        core.Navigate(home);
    }

    public static void Restrict(CoreWebView2 core) {
        core.Settings.AreDevToolsEnabled = Build.Testing;
        core.Settings.AreBrowserAcceleratorKeysEnabled = false;
        core.Settings.IsStatusBarEnabled = false;
        core.Settings.IsZoomControlEnabled = false;
        core.Settings.IsGeneralAutofillEnabled = false;
    }

    FormWindowState before;
    void Fullscreen(bool on) {
        if (on) { before = WindowState; WindowState = FormWindowState.Normal; FormBorderStyle = FormBorderStyle.None; WindowState = FormWindowState.Maximized; }
        else { FormBorderStyle = FormBorderStyle.Sizable; WindowState = before; }
    }

    // --------------------------------------------------- messages from the page

    void Send(params string[] pairs) {
        var message = new Dictionary<string, string>();
        for (int i = 0; i < pairs.Length; i += 2) message[pairs[i]] = pairs[i + 1];
        string text = Json.Write(message);
        if (web != null && web.CoreWebView2 != null) web.CoreWebView2.PostWebMessageAsString(text);
        if (card != null && pairs[1] == "saved") card.Send(text);   // each page knows its own downloads
    }

    void Later(Action work) { try { BeginInvoke(work); } catch (InvalidOperationException) { /* closing */ } }

    public void Act(Dictionary<string, object> message) {
        switch ((string)message["action"]) {
            case "ready": OfferUpdate(); TellWatch(); break;
            case "watch": Watch((bool)message["on"]); break;
            case "startup": StartWithWindows((bool)message["on"]); TellWatch(); break;
            case "rules": File.WriteAllText(rulesFile, (string)message["rules"]); break;
            case "more": ComeForward(); Send("type", "shared", "text", (string)message["url"]); break;
            case "track": Follow((string)message["id"]); break;
            case "remember": File.WriteAllText(libraryFile, (string)message["library"]); break;
            case "paste": Send("type", "paste", "text", Clipboard.ContainsText() ? Clipboard.GetText() : ""); break;
            case "browse": Browse((string)message["url"]); break;
            case "update": InstallUpdate(); break;
            case "image":
                string id = (string)message["id"], name = (string)message["name"];
                byte[] data = Convert.FromBase64String((string)message["data"]);
                Task.Run(delegate { Finish(id, name, new MemoryStream(data)); });
                break;
            case "open": WithFile(message, delegate(string file) { Process.Start(file); }); break;
            case "edit":
                string wanted = (string)message["id"], called = (string)message["name"];
                bool there = false;
                WithFile(message, delegate(string file) { there = true; Task.Run(delegate { HandOver(wanted, file, called); }); });
                if (!there) Send("type", "edit", "id", wanted);
                break;
            case "share": WithFile(message, delegate(string file) { Process.Start("explorer.exe", "/select,\"" + file + "\""); }); break;
        }
    }

    /// <summary>Gives the engine a copy of a saved file to work on, and tells the page what it is.</summary>
    void HandOver(string id, string file, string name) {
        string reason = "";
        try {
            var request = engine.Request("/api/files?name=" + Uri.EscapeDataString(name));
            request.Method = "POST";
            request.AllowWriteStreamBuffering = false;
            request.Timeout = request.ReadWriteTimeout = 180000;
            using (var source = File.OpenRead(file)) {
                request.ContentLength = source.Length;
                using (var target = request.GetRequestStream()) source.CopyTo(target, 1 << 20);
            }
            using (var answer = request.GetResponse())
            using (var reader = new StreamReader(answer.GetResponseStream(), Encoding.UTF8)) {
                string about = reader.ReadToEnd();
                Later(delegate { Send("type", "edit", "id", id, "file", about); });
                return;
            }
        } catch (WebException refused) {
            Places.Log("Could not open the file: " + refused.Message);
            if (refused.Response != null)
                using (var reader = new StreamReader(refused.Response.GetResponseStream(), Encoding.UTF8))
                    try { reason = (string)Json.Read(reader.ReadToEnd())["detail"]; } catch (Exception) { /* no details */ }
        } catch (Exception failed) { Places.Log("Could not open the file: " + failed); }
        Later(delegate { Send("type", "edit", "id", id, "reason", reason); });
    }

    static void Browse(string address) {
        Uri uri;
        if (Uri.TryCreate(address, UriKind.Absolute, out uri) && uri.Scheme == "https") Process.Start(uri.AbsoluteUri);
    }

    static readonly HashSet<string> Media = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
        ".mp4", ".webm", ".mkv", ".mov", ".m4a", ".mp3", ".jpg", ".jpeg", ".png", ".webp", ".heic", ".gif", ".zip" };

    void WithFile(Dictionary<string, object> message, Action<string> use) {
        string file = Path.GetFullPath((string)message["uri"]);
        if (!Media.Contains(Path.GetExtension(file))) return;   // only ever open what Snipsave can save
        if (!File.Exists(file)) { Send("type", "notice", "text", "That file was moved or deleted."); return; }
        try { use(file); }
        catch (System.ComponentModel.Win32Exception) { Send("type", "notice", "text", "No app on this PC can open that file."); }
    }

    // ------------------------------------------------------------ copied links

    [DllImport("user32.dll")] static extern bool AddClipboardFormatListener(IntPtr window);
    [DllImport("user32.dll")] static extern bool RemoveClipboardFormatListener(IntPtr window);
    [DllImport("user32.dll")] static extern IntPtr GetClipboardOwner();
    [DllImport("user32.dll")] static extern int GetWindowThreadProcessId(IntPtr window, out int process);

    const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
    static readonly Regex Saveable = new Regex(@"^https?://(?:(?:www\.|m\.|music\.)?youtube\.com/(?:watch\?|shorts/|live/)|youtu\.be/[\w-]"
        + @"|(?:www\.)?instagram\.com/(?:[\w.]+/)?(?:p|reels?|tv|share)/[\w-]|(?:www\.|mobile\.)?(?:x|twitter)\.com/\w+/status/\d)\S*$", RegexOptions.IgnoreCase);
    bool quitting;
    string lastLink;
    DateTime lastCopied;

    /// <summary>Only a link to a single video or post brings up the card; everything else copied is left alone.</summary>
    async void Copied() {
        string text = null;
        for (int tries = 0; tries < 5 && text == null; tries++) {
            try {
                int owner;
                GetWindowThreadProcessId(GetClipboardOwner(), out owner);
                if (owner == Process.GetCurrentProcess().Id) return;
                // Password managers mark what others shouldn't look at.
                if (Clipboard.ContainsData("ExcludeClipboardContentFromMonitorProcessing") || Clipboard.ContainsData("Clipboard Viewer Ignore")) return;
                text = Clipboard.ContainsText() ? Clipboard.GetText() : "";
            } catch (ExternalException) { /* another app is using it */ }
            if (text == null) await Task.Delay(60);
        }
        text = (text ?? "").Trim();
        if (text.Length > 2000 || !Saveable.IsMatch(text)) return;
        // Browsers often announce one copy twice.
        if (text == lastLink && DateTime.UtcNow - lastCopied < TimeSpan.FromSeconds(2)) return;
        lastLink = text;
        lastCopied = DateTime.UtcNow;
        if (environment == null || !engine.Running) return;   // still starting
        try {
            if (card == null) card = new Card(this, engine);
            await card.Offer(environment, text);
        } catch (Exception failed) {
            Places.Log("Card failed: " + failed);
            if (card != null) { card.Dispose(); card = null; }
        }
    }

    void Watch(bool on) {
        watching = tray.Visible = on;
        if (!on) StartWithWindows(false);
        KeepSettings();
        TellWatch();
        if (!on && !Visible) { quitting = true; Close(); }   // nothing left to stay open for
    }

    void KeepSettings() {
        try { File.WriteAllText(settingsFile, Json.Write(new Dictionary<string, object> { { "watch", watching }, { "told", toldAboutTray } })); }
        catch (IOException failed) { Places.Log("Settings not kept: " + failed.Message); }
    }

    void TellWatch() {
        bool startup;
        using (var key = Registry.CurrentUser.OpenSubKey(RunKey)) startup = key != null && key.GetValue("Snipsave") != null;
        Send("type", "watch", "on", watching ? "1" : "", "startup", startup ? "1" : "");
    }

    static void StartWithWindows(bool on) {
        using (var key = Registry.CurrentUser.CreateSubKey(RunKey)) {
            if (on) key.SetValue("Snipsave", "\"" + Application.ExecutablePath + "\" --quiet");
            else key.DeleteValue("Snipsave", false);
        }
    }

    // --------------------------------------------------------------- downloads

    void Follow(string id) {
        foreach (char c in id) if (!char.IsLetterOrDigit(c) && c != '-' && c != '_') return;
        if (!active.Add(id)) return;
        Task.Run(delegate {
            try {
                int misses = 0;
                while (true) {
                    Dictionary<string, object> job;
                    try {
                        using (var answer = engine.Request("/api/jobs/" + id).GetResponse())
                        using (var reader = new StreamReader(answer.GetResponseStream(), Encoding.UTF8)) job = Json.Read(reader.ReadToEnd());
                        misses = 0;
                    } catch (WebException) {
                        if (leaving || ++misses > 10) return;
                        Thread.Sleep(1000);
                        continue;
                    }
                    string status = (string)job["status"];
                    if (status == "error" || status == "cancelled") return;
                    if (status == "done") {
                        using (var answer = engine.Request("/api/jobs/" + id + "/file").GetResponse())
                            Finish(id, (string)job["filename"], answer.GetResponseStream());
                        return;
                    }
                    Thread.Sleep(500);
                }
            } catch (Exception failed) {
                Places.Log("Could not save: " + failed);
                Later(delegate { Send("type", "saved", "id", id); });
            } finally { Later(delegate { active.Remove(id); }); }
        });
    }

    static readonly object naming = new object();

    void Finish(string id, string name, Stream source) {
        string part = null;
        try {
            foreach (char bad in Path.GetInvalidFileNameChars()) name = name.Replace(bad, ' ');
            Directory.CreateDirectory(Places.Saved);
            part = Path.Combine(Places.Saved, Guid.NewGuid().ToString("N") + ".part");
            using (source) using (var output = File.Create(part)) source.CopyTo(output, 1 << 20);
            string target;
            lock (naming) {
                target = Path.Combine(Places.Saved, name);
                for (int n = 2; File.Exists(target); n++)
                    target = Path.Combine(Places.Saved, Path.GetFileNameWithoutExtension(name) + " (" + n + ")" + Path.GetExtension(name));
                File.Move(part, target);
            }
            string size = new FileInfo(target).Length.ToString();
            Later(delegate { Send("type", "saved", "id", id, "uri", target, "mime", "", "place", @"Downloads\Snipsave", "name", name, "size", size); });
        } catch (Exception failed) {
            Places.Log("Could not save: " + failed);
            try { if (part != null) File.Delete(part); } catch (IOException) { /* still open elsewhere */ }
            Later(delegate { Send("type", "saved", "id", id); });
        }
    }

    // ------------------------------------------------------------ new versions

    DateTime checkedAt;

    void CheckForUpdate() {
        if (updating || DateTime.UtcNow - checkedAt < TimeSpan.FromHours(3)) return;
        checkedAt = DateTime.UtcNow;
        Task.Run(delegate {
            try {
                Release found = Release.Find();
                Later(delegate { if (!updating) { update = found; OfferUpdate(); } });
            } catch (Exception offline) {
                Places.Log("No update check: " + offline.Message);
                Later(delegate { checkedAt = DateTime.MinValue; });   // try again in an hour
            }
        });
    }

    void OfferUpdate() {
        if (update != null && !updating) Send("type", "update", "version", update.Version, "notes", update.Notes, "size", update.Size.ToString());
    }

    void InstallUpdate() {
        if (update == null || updating) return;
        updating = true;
        Release release = update;
        Task.Run(delegate {
            try {
                string installer = release.Download(delegate(int percent) { Later(delegate { Send("type", "updating", "percent", percent.ToString()); }); });
                Later(delegate { RunInstaller(installer); });
            } catch (Exception failed) {
                Places.Log("Update failed: " + failed);
                Later(delegate { UpdateFailed("The update couldn't be downloaded. Check your connection and free space, then try again."); });
            }
        });
    }

    void RunInstaller(string installer) {
        if (active.Count > 0) { UpdateFailed("Wait for your downloads to finish, then update."); return; }
        try {
            // The installer replaces the files once this window has gone, then opens the new version.
            Process.Start(new ProcessStartInfo(installer, "/SILENT /SUPPRESSMSGBOXES /NORESTART") { UseShellExecute = false });
        } catch (Exception failed) {
            Places.Log("Installer failed: " + failed);
            UpdateFailed("Windows blocked the update. Download the new version from GitHub instead.");
            return;
        }
        leaving = true;
        Close();
    }

    void UpdateFailed(string reason) { updating = false; Send("type", "updateFailed", "reason", reason); }
}

/// <summary>The small card at the bottom of the screen. It shows quick.html and never takes the keyboard away.</summary>
sealed class Card : Form {
    [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr window, int what, ref int value, int size);

    readonly Window owner;
    readonly Engine engine;
    readonly float scale;
    WebView2 web;
    bool ready;
    string waiting;
    int tall = 130;

    public Card(Window owner, Engine engine) {
        this.owner = owner;
        this.engine = engine;
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        TopMost = true;
        StartPosition = FormStartPosition.Manual;
        AutoScaleMode = AutoScaleMode.None;
        Text = "Snipsave";
        using (var screen = Graphics.FromHwnd(IntPtr.Zero)) scale = screen.DpiX / 96f;
    }

    protected override bool ShowWithoutActivation { get { return true; } }
    protected override CreateParams CreateParams {
        get { var made = base.CreateParams; made.ExStyle |= 0x08000000 | 0x80 | 0x8; made.ClassStyle |= 0x20000; return made; }   // no activation, no Alt+Tab entry, on top, shadow
    }
    protected override void OnHandleCreated(EventArgs e) {
        base.OnHandleCreated(e);
        int round = 2;
        DwmSetWindowAttribute(Handle, 33, ref round, 4);   // Windows 11 rounds the corners
    }

    void Place() {
        var room = Screen.PrimaryScreen.WorkingArea;
        int gap = (int)(14 * scale), width = Math.Min((int)(400 * scale), room.Width - 2 * gap), height = Math.Min((int)Math.Ceiling(tall * scale), room.Height - 2 * gap);
        Bounds = new Rectangle(room.Right - width - gap, room.Bottom - height - gap, width, height);
    }

    public async Task Offer(CoreWebView2Environment environment, string link) {
        waiting = Json.Write(new Dictionary<string, object> { { "type", "link" }, { "text", link }, { "offer", true } });
        BackColor = owner.BackColor;
        if (ready) { Deliver(); return; }
        if (web != null) return;   // still loading; it will take the newest link
        web = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = BackColor };
        Controls.Add(web);
        await web.EnsureCoreWebView2Async(environment);
        var core = web.CoreWebView2;
        Window.Restrict(core);
        string home = engine.Address + "/";
        await core.AddScriptToExecuteOnDocumentCreatedAsync("if(window===top&&location.origin===" + Json.Write(engine.Address)
            + "){window.SnipsaveNative={desktop:true,postMessage:t=>chrome.webview.postMessage(t)};chrome.webview.addEventListener('message',e=>SnipsaveNative.onmessage&&SnipsaveNative.onmessage({data:e.data}))}");
        core.WebMessageReceived += delegate(object s, CoreWebView2WebMessageReceivedEventArgs e) {
            if (!e.Source.StartsWith(home)) return;
            try { Act(Json.Read(e.TryGetWebMessageAsString())); }
            catch (Exception failed) { Places.Log("Card message failed: " + failed); }
        };
        core.NavigationStarting += delegate(object s, CoreWebView2NavigationStartingEventArgs e) { if (!e.Uri.StartsWith(home)) e.Cancel = true; };
        core.NewWindowRequested += delegate(object s, CoreWebView2NewWindowRequestedEventArgs e) { e.Handled = true; };
        core.PermissionRequested += delegate(object s, CoreWebView2PermissionRequestedEventArgs e) { e.State = CoreWebView2PermissionState.Deny; };
        core.ProcessFailed += delegate { ready = false; Hide(); Controls.Remove(web); web.Dispose(); web = null; };
        core.Navigate(home + "quick.html");
    }

    void Deliver() {
        web.DefaultBackgroundColor = BackColor;
        Send(waiting);
        waiting = null;
        Place();
        Show();
    }

    public void Send(string message) { if (web != null && web.CoreWebView2 != null) web.CoreWebView2.PostWebMessageAsString(message); }

    void Act(Dictionary<string, object> message) {
        switch ((string)message["action"]) {
            case "ready": ready = true; if (waiting != null) Deliver(); break;
            case "size": tall = Math.Max(60, Convert.ToInt32(message["height"])); Place(); break;
            case "hide": Hide(); break;
            case "track": case "image": case "open": case "share": case "more": case "rules": owner.Act(message); break;
        }
    }
}
}
