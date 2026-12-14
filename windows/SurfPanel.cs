// The web panel in its own window. Built by build.ps1 into one exe, with the WebView2 libraries inside it.
// Written for the C# 5 compiler that is part of every Windows, so nothing has to be installed to build it.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Reflection;
using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using Microsoft.Win32;

[assembly: AssemblyTitle("CS:S Surf Panel")]
[assembly: AssemblyProduct("CS:S Surf Panel")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.7.2")]

static class Program
{
    static readonly string LocalDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "CssSurfPanel");

    [STAThread]
    static void Main(string[] args)
    {
        AppDomain.CurrentDomain.AssemblyResolve += FromInside;
        bool first;
        using (new Mutex(true, "CssSurfPanel", out first))
        {
            if (first) Run(args);
            else ShowRunning();
        }
    }

    // Kept apart from Main: the WebView2 types in here must not load before FromInside is in place.
    [MethodImpl(MethodImplOptions.NoInlining)]
    static void Run(string[] args)
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        try
        {
            Directory.CreateDirectory(LocalDir);
            string loader = Path.Combine(LocalDir, "WebView2Loader.dll");
            byte[] data = Resource("WebView2Loader.dll");
            if (!File.Exists(loader) || !Same(File.ReadAllBytes(loader), data)) File.WriteAllBytes(loader, data);
            CoreWebView2Environment.SetLoaderDllFolderPath(LocalDir);
        }
        catch (Exception e)
        {
            MessageBox.Show("Could not write to " + LocalDir + ":\n" + e.Message, "CS:S Surf Panel", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return;
        }
        Application.Run(new PanelWindow(Path.Combine(LocalDir, "WebView2"), args.Length > 0 ? args[0] : null));
    }

    static Assembly FromInside(object sender, ResolveEventArgs e)
    {
        byte[] data = Resource(new AssemblyName(e.Name).Name + ".dll");
        return data == null ? null : Assembly.Load(data);
    }

    static byte[] Resource(string name)
    {
        using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream(name))
        {
            if (s == null) return null;
            var m = new MemoryStream();
            s.CopyTo(m);
            return m.ToArray();
        }
    }

    static bool Same(byte[] a, byte[] b)
    {
        if (a.Length != b.Length) return false;
        for (int i = 0; i < a.Length; i++) if (a[i] != b[i]) return false;
        return true;
    }

    static void ShowRunning()
    {
        using (Process me = Process.GetCurrentProcess())
            foreach (Process p in Process.GetProcessesByName(me.ProcessName))
                if (p.Id != me.Id && p.MainWindowHandle != IntPtr.Zero)
                {
                    if (IsIconic(p.MainWindowHandle)) ShowWindow(p.MainWindowHandle, 9);
                    SetForegroundWindow(p.MainWindowHandle);
                }
    }

    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr w);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr w, int how);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr w);
}

class PanelWindow : Form
{
    static readonly string SettingsFile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "CssSurfPanel", "settings.txt");
    const int ChangeAddress = 0x1010, WM_SYSCOMMAND = 0x112, WM_DPICHANGED = 0x2E0;

    readonly WebView2 web = new WebView2();
    readonly Panel connect = new Panel();
    readonly TextBox input = new TextBox();
    readonly Label message = new Label();
    readonly Button go = new Button(), cancel = new Button();
    readonly System.Windows.Forms.Timer retry = new System.Windows.Forms.Timer();
    readonly string dataDir;
    Uri panel;              // the address in use, null until one has worked
    bool ready, busy;

    public PanelWindow(string dataDir, string address)
    {
        this.dataDir = dataDir;
        bool dark = Dark();
        Color page = dark ? Color.FromArgb(0x0c, 0x14, 0x16) : Color.FromArgb(0xf4, 0xf7, 0xf7);
        Color surface = dark ? Color.FromArgb(0x14, 0x20, 0x23) : Color.White;
        Color ink = dark ? Color.FromArgb(0xe6, 0xef, 0xf0) : Color.FromArgb(0x16, 0x26, 0x2a);
        Color line = dark ? Color.FromArgb(0x2a, 0x3a, 0x3e) : Color.FromArgb(0xd8, 0xe1, 0xe2);

        Text = "CS:S Surf Panel";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Font = new Font("Segoe UI", 10f);
        AutoScaleMode = AutoScaleMode.Dpi;
        AutoScaleDimensions = new SizeF(96f, 96f);
        BackColor = page;
        ForeColor = ink;
        ClientSize = new Size(1180, 780);
        MinimumSize = new Size(420, 400);
        StartPosition = FormStartPosition.CenterScreen;

        var title = new Label { Text = "Surf server", Font = new Font("Segoe UI Semibold", 15f), AutoSize = true, Margin = new Padding(0, 0, 0, 12) };
        var label = new Label { Text = "Address of the server", AutoSize = true, Margin = new Padding(0, 0, 0, 4) };
        input.Width = 320; input.Margin = new Padding(0, 0, 0, 10); input.BackColor = surface; input.ForeColor = ink; input.BorderStyle = BorderStyle.FixedSingle;
        foreach (Button b in new[] { go, cancel })
        {
            b.AutoSize = true; b.FlatStyle = FlatStyle.Flat; b.FlatAppearance.BorderColor = line; b.BackColor = surface;
            b.Padding = new Padding(8, 2, 8, 2); b.Margin = new Padding(0, 0, 8, 12);
        }
        go.Text = "Connect"; cancel.Text = "Cancel"; cancel.Visible = false;
        go.BackColor = dark ? Color.FromArgb(0x7f, 0xd6, 0xd0) : Color.FromArgb(0x11, 0x60, 0x6d);
        go.ForeColor = dark ? Color.FromArgb(0x07, 0x20, 0x1f) : Color.White;
        message.AutoSize = true; message.MaximumSize = new Size(320, 0);

        var buttons = new FlowLayoutPanel { AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink, Margin = Padding.Empty, WrapContents = false };
        buttons.Controls.AddRange(new Control[] { go, cancel });
        var box = new FlowLayoutPanel { AutoSize = true, AutoSizeMode = AutoSizeMode.GrowAndShrink, FlowDirection = FlowDirection.TopDown, WrapContents = false };
        box.Controls.AddRange(new Control[] { title, label, input, buttons, message });
        connect.Dock = DockStyle.Fill;
        connect.Controls.Add(box);
        EventHandler center = delegate { box.Location = new Point(Math.Max(16, (connect.Width - box.Width) / 2), Math.Max(16, (connect.Height - box.Height) / 3)); };
        connect.Resize += center; box.SizeChanged += center;

        web.Dock = DockStyle.Fill;
        web.Visible = false;
        web.DefaultBackgroundColor = page;
        Controls.Add(web);
        Controls.Add(connect);
        AcceptButton = go;

        string saved = LoadSettings();
        input.Text = string.IsNullOrWhiteSpace(address) ? saved : address;
        go.Click += delegate { Connect(input.Text, false); };
        cancel.Click += delegate { retry.Stop(); ShowPanel(); };
        retry.Interval = 5000;
        retry.Tick += delegate { Connect(input.Text, true); };
        input.TextChanged += delegate { retry.Stop(); };      // somebody is typing another address
        Load += delegate { Start(); };
        FormClosing += delegate { SaveSettings(); };
    }

    async void Start()
    {
        message.Text = "Starting...";
        try
        {
            CoreWebView2Environment env = await CoreWebView2Environment.CreateAsync(null, dataDir, null);
            await web.EnsureCoreWebView2Async(env);
        }
        catch (WebView2RuntimeNotFoundException)
        {
            go.Enabled = false;
            message.Text = "This needs Microsoft's WebView2 Runtime, which is part of Windows 11 and Edge. Get it from go.microsoft.com/fwlink/p/?LinkId=2124703 and start this again.";
            return;
        }
        catch (Exception e)
        {
            go.Enabled = false;
            message.Text = "Could not start the browser part: " + e.Message;
            return;
        }
        CoreWebView2Settings s = web.CoreWebView2.Settings;
        s.AreDevToolsEnabled = false;
        s.IsStatusBarEnabled = false;
        s.IsGeneralAutofillEnabled = false;
        s.IsPasswordAutosaveEnabled = true;     // offers to remember the panel password, encrypted by Windows
        web.CoreWebView2.NavigationStarting += (o, e) =>
        {
            // Only the panel itself runs in here, anything else belongs in the normal browser.
            if (Ours(e.Uri)) return;
            e.Cancel = true;
            OpenOutside(e.Uri);
        };
        web.CoreWebView2.NewWindowRequested += (o, e) => { e.Handled = true; OpenOutside(e.Uri); };
        web.CoreWebView2.NavigationCompleted += (o, e) =>
        {
            if (e.IsSuccess) { ShowPanel(); return; }
            if (e.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled) Lost();
        };
        web.CoreWebView2.ProcessFailed += (o, e) =>
        {
            if (e.ProcessFailedKind == CoreWebView2ProcessFailedKind.RenderProcessExited) web.CoreWebView2.Reload();
        };
        ready = true;
        if (input.Text.Trim().Length > 0) Connect(input.Text, false);
        else { message.Text = "For example 192.168.1.50. The installer showed it as the web panel address."; input.Focus(); }
    }

    async void Connect(string text, bool quiet)
    {
        if (!ready || busy) return;
        Uri url = Parse(text);
        if (url == null) { message.Text = "That is not an address. Type something like 192.168.1.50"; return; }
        busy = true;
        retry.Stop();
        if (!quiet) message.Text = "Connecting to " + url.Host + "...";
        string problem;
        try { problem = await Task.Run(() => Probe(url)); }
        finally { busy = false; }
        if (IsDisposed) return;
        if (problem == null)
        {
            panel = url;
            SaveSettings();
            web.CoreWebView2.Navigate(url.AbsoluteUri);
            return;
        }
        message.Text = problem;
        if (connect.Visible && Equals(Parse(input.Text), url)) retry.Start();
    }

    /// null when the surf panel answers at this address, otherwise what is wrong
    static string Probe(Uri url)
    {
        try
        {
            var r = (HttpWebRequest)WebRequest.Create(url);
            r.Timeout = r.ReadWriteTimeout = 4000;
            r.Proxy = null;
            r.AllowAutoRedirect = false;
            using (WebResponse a = r.GetResponse())
            using (var s = new StreamReader(a.GetResponseStream(), Encoding.UTF8))
            {
                var buf = new char[65536];
                int n = s.ReadBlock(buf, 0, buf.Length);
                if (new string(buf, 0, n).Contains("data-tab=\"maintenance\"")) return null;
            }
            return "Something answers at " + url.Authority + ", but it is not the surf panel.";
        }
        catch (WebException)
        {
            return "No answer from " + url.Authority + ". Is the VM running? Trying again every few seconds.";
        }
        catch (Exception e) { return e.Message; }
    }

    static Uri Parse(string text)
    {
        text = text.Trim();
        if (text.Length == 0) return null;
        bool scheme = text.StartsWith("http://", StringComparison.OrdinalIgnoreCase) || text.StartsWith("https://", StringComparison.OrdinalIgnoreCase);
        Uri u;
        if (!Uri.TryCreate(scheme ? text : "http://" + text, UriKind.Absolute, out u) || u.Host.Length == 0) return null;
        bool port = System.Text.RegularExpressions.Regex.IsMatch(u.OriginalString.Substring(u.Scheme.Length + 3), @"^[^/]*:\d+(/|$)");
        return new UriBuilder(u.Scheme, u.Host, port || u.Scheme == "https" ? u.Port : 8080).Uri;
    }

    bool Ours(string uri)
    {
        Uri u;
        return panel != null && Uri.TryCreate(uri, UriKind.Absolute, out u) && u.Scheme == panel.Scheme && u.Host == panel.Host && u.Port == panel.Port;
    }

    static void OpenOutside(string uri)
    {
        Uri u;
        if (Uri.TryCreate(uri, UriKind.Absolute, out u) && (u.Scheme == "http" || u.Scheme == "https"))
            Process.Start(new ProcessStartInfo(u.AbsoluteUri) { UseShellExecute = true });
    }

    void ShowPanel()
    {
        connect.Visible = false;
        web.Visible = true;
        web.Focus();
    }

    void ShowConnect(bool canCancel)
    {
        web.Visible = false;
        connect.Visible = true;
        cancel.Visible = canCancel;
        input.Text = Short(panel);
        input.SelectAll();
        input.Focus();
    }

    void Lost()
    {
        ShowConnect(false);
        Connect(input.Text, false);
    }

    static string Short(Uri u)
    {
        return u == null ? "" : u.Scheme == "http" && u.Port == 8080 ? u.Host : u.Scheme == "http" ? u.Authority : u.GetLeftPart(UriPartial.Authority);
    }

    // ------------------------------------------------------------------ window

    protected override void OnHandleCreated(EventArgs e)
    {
        base.OnHandleCreated(e);
        int on = Dark() ? 1 : 0;
        DwmSetWindowAttribute(Handle, 20, ref on, 4);
        IntPtr menu = GetSystemMenu(Handle, false);
        AppendMenu(menu, 0x800, IntPtr.Zero, null);
        AppendMenu(menu, 0, new IntPtr(ChangeAddress), "Change server address...");
    }

    protected override void WndProc(ref Message m)
    {
        if (m.Msg == WM_SYSCOMMAND && m.WParam.ToInt64() == ChangeAddress) { retry.Stop(); message.Text = ""; ShowConnect(panel != null); return; }
        base.WndProc(ref m);
        if (m.Msg == WM_DPICHANGED)     // moved to a screen with another scaling
        {
            var r = (Rect)Marshal.PtrToStructure(m.LParam, typeof(Rect));
            Bounds = Rectangle.FromLTRB(r.L, r.T, r.R, r.B);
        }
    }

    static bool Dark()
    {
        object v = Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme", 1);
        return v is int && (int)v == 0;
    }

    string LoadSettings()
    {
        string address = "";
        try
        {
            foreach (string l in File.ReadAllLines(SettingsFile))
            {
                string[] kv = l.Split(new[] { '=' }, 2);
                if (kv.Length != 2) continue;
                if (kv[0] == "address") address = kv[1];
                if (kv[0] == "maximized" && kv[1] == "1") WindowState = FormWindowState.Maximized;
                if (kv[0] == "window")
                {
                    int[] n = Array.ConvertAll(kv[1].Split(','), int.Parse);
                    var b = new Rectangle(n[0], n[1], n[2], n[3]);
                    if (Array.Exists(Screen.AllScreens, s => s.WorkingArea.IntersectsWith(b))) { StartPosition = FormStartPosition.Manual; Bounds = b; }
                }
            }
        }
        catch (Exception) { }       // first start, or a damaged file: use the defaults
        return address;
    }

    void SaveSettings()
    {
        Rectangle b = WindowState == FormWindowState.Normal ? Bounds : RestoreBounds;
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(SettingsFile));
            File.WriteAllLines(SettingsFile, new[] { "address=" + (panel != null ? Short(panel) : input.Text.Trim()),
                "window=" + b.X + "," + b.Y + "," + b.Width + "," + b.Height, "maximized=" + (WindowState == FormWindowState.Maximized ? 1 : 0) });
        }
        catch (Exception) { }       // only costs the remembered window place
    }

    [StructLayout(LayoutKind.Sequential)] struct Rect { public int L, T, R, B; }
    [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr w, int attr, ref int value, int size);
    [DllImport("user32.dll")] static extern IntPtr GetSystemMenu(IntPtr w, bool revert);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern bool AppendMenu(IntPtr menu, int flags, IntPtr id, string text);
}
