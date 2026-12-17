using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;

namespace GeminiFlowStandalone
{
    /// <summary>
    /// Zero-copy read-only window over the embedded ZIP payload appended to the PE tail.
    /// Avoids loading ~917 MB into RAM during first-run extraction.
    /// </summary>
    internal sealed class SubStream : Stream
    {
        private readonly Stream _base;
        private readonly long _offset;
        private readonly long _length;
        private long _pos;

        public SubStream(Stream baseStream, long offset, long length)
        {
            _base = baseStream;
            _offset = offset;
            _length = length;
            _pos = 0;
            _base.Seek(_offset, SeekOrigin.Begin);
        }

        public override bool CanRead { get { return true; } }
        public override bool CanSeek { get { return true; } }
        public override bool CanWrite { get { return false; } }
        public override long Length { get { return _length; } }

        public override long Position
        {
            get { return _pos; }
            set { Seek(value, SeekOrigin.Begin); }
        }

        public override int Read(byte[] buffer, int offset, int count)
        {
            long remaining = _length - _pos;
            if (remaining <= 0) return 0;
            if (count > remaining) count = (int)remaining;
            if (_base.Position != _offset + _pos)
                _base.Seek(_offset + _pos, SeekOrigin.Begin);
            int read = _base.Read(buffer, offset, count);
            _pos += read;
            return read;
        }

        public override long Seek(long offset, SeekOrigin origin)
        {
            long next;
            if (origin == SeekOrigin.Begin) next = offset;
            else if (origin == SeekOrigin.Current) next = _pos + offset;
            else next = _length + offset;

            if (next < 0) next = 0;
            if (next > _length) next = _length;
            _pos = next;
            _base.Seek(_offset + _pos, SeekOrigin.Begin);
            return _pos;
        }

        public override void Flush() { }
        public override void SetLength(long value) { throw new NotSupportedException(); }
        public override void Write(byte[] buffer, int offset, int count) { throw new NotSupportedException(); }
    }

    internal sealed class SetupSplashForm : Form
    {
        private readonly ProgressBar _bar;
        private readonly Label _status;

        public SetupSplashForm()
        {
            Text = "Gemini Flow";
            Width = 460;
            Height = 155;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            MinimizeBox = false;
            StartPosition = FormStartPosition.CenterScreen;
            BackColor = Color.FromArgb(15, 23, 42);
            ForeColor = Color.FromArgb(241, 245, 249);
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }

            Label title = new Label();
            title.Text = "Preparing Gemini Flow Standalone App (First Launch)...";
            title.Font = new Font("Segoe UI", 10.5f, FontStyle.Bold);
            title.AutoSize = true;
            title.Location = new Point(20, 18);
            Controls.Add(title);

            _status = new Label();
            _status.Text = "Unpacking runtime & offline Whisper AI models...";
            _status.Font = new Font("Segoe UI", 9f);
            _status.ForeColor = Color.FromArgb(148, 163, 184);
            _status.AutoSize = false;
            _status.Width = 408;
            _status.Height = 20;
            _status.Location = new Point(20, 48);
            Controls.Add(_status);

            _bar = new ProgressBar();
            _bar.Minimum = 0;
            _bar.Maximum = 100;
            _bar.Value = 0;
            _bar.Style = ProgressBarStyle.Continuous;
            _bar.Location = new Point(20, 78);
            _bar.Width = 405;
            _bar.Height = 22;
            Controls.Add(_bar);
        }

        public void SetProgress(int pct, string text)
        {
            if (IsDisposed) return;
            if (InvokeRequired)
            {
                try { BeginInvoke(new Action<int, string>(SetProgress), pct, text); } catch { }
                return;
            }
            if (pct < 0) pct = 0;
            if (pct > 100) pct = 100;
            _bar.Value = pct;
            if (!string.IsNullOrEmpty(text)) _status.Text = text;
        }
    }

    static class Program
    {
        private const string MAGIC = "GFLOWSFX";
        private const int TRAILER_BYTES = 32; // [8B tag][8B zipOffset][8B zipLength][8B MAGIC]

        [STAThread]
        static void Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            string selfPath = Assembly.GetExecutingAssembly().Location;
            string tag;
            long zipOffset;
            long zipLength;

            if (!ReadPayloadTrailer(selfPath, out tag, out zipOffset, out zipLength))
            {
                MessageBox.Show(
                    "Embedded Gemini Flow application payload trailer was not found.\n\nPlease rebuild using scripts/build_single_exe.py.",
                    "Gemini Flow Standalone — Error",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
                return;
            }

            string localApp = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string baseWork = Path.Combine(localApp, "GeminiFlow_Standalone", tag);
            string readyMarker = Path.Combine(baseWork, ".ready");
            string launcherExe = Path.Combine(baseWork, "Gemini Flow.exe");

            bool createdNew;
            using (Mutex mtx = new Mutex(false, "Local\\GeminiFlow_SFX_" + tag, out createdNew))
            {
                try { mtx.WaitOne(); } catch { }
                try
                {
                    if (!(File.Exists(readyMarker) && File.Exists(launcherExe)))
                    {
                        string err;
                        if (!ExtractWithSplash(selfPath, zipOffset, zipLength, baseWork, readyMarker, out err))
                        {
                            MessageBox.Show(
                                "Failed to prepare Gemini Flow standalone environment:\n" + err,
                                "Gemini Flow Standalone — Setup Error",
                                MessageBoxButtons.OK,
                                MessageBoxIcon.Error
                            );
                            return;
                        }
                    }
                }
                finally
                {
                    try { mtx.ReleaseMutex(); } catch { }
                }
            }

            try
            {
                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = launcherExe;
                psi.WorkingDirectory = baseWork;
                if (args != null && args.Length > 0)
                {
                    psi.Arguments = string.Join(" ", args);
                }
                psi.UseShellExecute = false;
                Process.Start(psi);
            }
            catch (Exception ex)
            {
                MessageBox.Show(
                    "Extracted cleanly, but failed to launch Gemini Flow:\n" + ex.Message,
                    "Gemini Flow Standalone — Launch Error",
                    MessageBoxButtons.OK,
                    MessageBoxIcon.Error
                );
            }
        }

        private static bool ReadPayloadTrailer(string exePath, out string tag, out long zipOffset, out long zipLength)
        {
            tag = "";
            zipOffset = 0;
            zipLength = 0;
            try
            {
                FileInfo fi = new FileInfo(exePath);
                if (!fi.Exists || fi.Length < TRAILER_BYTES) return false;
                using (FileStream fs = new FileStream(exePath, FileMode.Open, FileAccess.Read, FileShare.Read))
                {
                    fs.Seek(-TRAILER_BYTES, SeekOrigin.End);
                    byte[] buf = new byte[TRAILER_BYTES];
                    int read = 0;
                    while (read < TRAILER_BYTES)
                    {
                        int r = fs.Read(buf, read, TRAILER_BYTES - read);
                        if (r <= 0) return false;
                        read += r;
                    }
                    string magic = Encoding.ASCII.GetString(buf, 24, 8);
                    if (magic != MAGIC) return false;

                    tag = Encoding.ASCII.GetString(buf, 0, 8).Trim('\0', ' ');
                    if (string.IsNullOrEmpty(tag)) tag = "v2";
                    zipOffset = BitConverter.ToInt64(buf, 8);
                    zipLength = BitConverter.ToInt64(buf, 16);
                    return zipOffset > 0 && zipLength > 0 && (zipOffset + zipLength <= fi.Length - TRAILER_BYTES);
                }
            }
            catch
            {
                return false;
            }
        }

        private static bool ExtractWithSplash(
            string exePath, long zipOffset, long zipLength,
            string targetDir, string readyMarker, out string errorMsg)
        {
            string capturedErr = "";
            bool ok = false;
            SetupSplashForm splash = new SetupSplashForm();

            Thread worker = new Thread(() =>
            {
                try
                {
                    if (File.Exists(readyMarker))
                    {
                        try { File.Delete(readyMarker); } catch { }
                    }
                    Directory.CreateDirectory(targetDir);
                    string targetRootFull = Path.GetFullPath(targetDir).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;

                    using (FileStream fs = new FileStream(exePath, FileMode.Open, FileAccess.Read, FileShare.Read))
                    using (SubStream sub = new SubStream(fs, zipOffset, zipLength))
                    using (ZipArchive archive = new ZipArchive(sub, ZipArchiveMode.Read))
                    {
                        int total = archive.Entries.Count;
                        int count = 0;
                        foreach (ZipArchiveEntry entry in archive.Entries)
                        {
                            count++;
                            string rel = entry.FullName.Replace('/', Path.DirectorySeparatorChar);
                            string destPath = Path.GetFullPath(Path.Combine(targetDir, rel));
                            if (!destPath.StartsWith(targetRootFull, StringComparison.OrdinalIgnoreCase))
                            {
                                continue;
                            }
                            if (string.IsNullOrEmpty(entry.Name))
                            {
                                Directory.CreateDirectory(destPath);
                            }
                            else
                            {
                                string parent = Path.GetDirectoryName(destPath);
                                if (!string.IsNullOrEmpty(parent)) Directory.CreateDirectory(parent);
                                entry.ExtractToFile(destPath, true);
                            }

                            if (count % 80 == 0 || count == total)
                            {
                                int pct = total > 0 ? (int)((count * 100L) / total) : 100;
                                splash.SetProgress(pct, string.Format("Extracting files ({0} / {1})...", count, total));
                            }
                        }
                    }

                    File.WriteAllText(readyMarker, DateTime.UtcNow.ToString("o"));
                    ok = true;
                }
                catch (Exception ex)
                {
                    capturedErr = ex.Message;
                    ok = false;
                }
                finally
                {
                    try { splash.BeginInvoke(new Action(splash.Close)); } catch { }
                }
            });

            worker.IsBackground = true;
            splash.Shown += (s, e) => worker.Start();
            Application.Run(splash);
            try { worker.Join(3000); } catch { }

            errorMsg = capturedErr;
            return ok;
        }
    }
}
