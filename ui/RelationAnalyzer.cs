using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Net;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyInformationalVersion("0.5.3+dev.20261129T0130+0800")]
[assembly: System.Reflection.AssemblyMetadata("IIIFRelationAnalyzer.DevStamp", "dev-2026-11-29T01:30+08:00")]

namespace IIIFRelationAnalyzer
{
    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            if (args.Length > 0 && args[0] == "--test")
                return HeadlessTest(args);
            if (args.Length > 0 && args[0] == "--self-check")
                return SelfCheckCli(args);
            if (args.Length > 0 && args[0] == "--screenshot")
                return Screenshot(args);

            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new MainForm());
            return 0;
        }

        private static int SelfCheckCli(string[] args)
        {
            RunOptions opt = new RunOptions();
            opt.Json = args.Length > 1 ? args[1] : "";
            opt.OutDir = args.Length > 2 ? args[2] : Directory.GetCurrentDirectory();
            opt.Manifest = args.Length > 3 ? args[3] : "";
            opt.ServiceBase = args.Length > 4 ? args[4] : "";
            opt.CanvasSize = args.Length > 5 ? args[5] : "";
            string outWarning;
            string writableOut = Analyzer.EnsureWritableOutputDir(opt.OutDir, Analyzer.OutputLeaf(opt), out outWarning);
            if (writableOut == null)
            {
                Console.Error.WriteLine("[失败] " + outWarning);
                return 1;
            }
            opt.OutDir = writableOut;
            string report = Analyzer.SelfCheck(opt);
            File.WriteAllText(Path.Combine(opt.OutDir, "relation-selfcheck.txt"), report, Encoding.UTF8);
            return report.Contains("[失败]") ? 1 : 0;
        }

        private static int HeadlessTest(string[] args)
        {
            if (args.Length < 3)
            {
                Console.Error.WriteLine("usage: --test <annotations.json> <outdir> [manifest] [service] [canvas]");
                return 2;
            }
            string outdir = args[2];
            Directory.CreateDirectory(outdir);
            RunOptions opt = new RunOptions();
            opt.Json = args[1];
            opt.OutDir = outdir;
            opt.Manifest = args.Length > 3 ? args[3] : "";
            opt.ServiceBase = args.Length > 4 ? args[4] : "";
            opt.CanvasSize = args.Length > 5 ? args[5] : "";
            opt.Title = "IIIF 标注视觉关系 · " + Path.GetFileNameWithoutExtension(opt.Json);
            StringBuilder log = new StringBuilder();
            RunResult result = Analyzer.Run(opt, delegate(string line) { log.AppendLine(line); });
            log.AppendLine("exit=" + result.ExitCode);
            File.WriteAllText(Path.Combine(outdir, "relation-analyzer-test.log"), log.ToString(), Encoding.UTF8);
            return result.ExitCode;
        }

        private static int Screenshot(string[] args)
        {
            if (args.Length < 2)
            {
                Console.Error.WriteLine("usage: --screenshot <png> [annotations.json] [service]");
                return 2;
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            MainForm form = new MainForm();
            if (args.Length > 2) form.Prefill(args[2], args.Length > 3 ? args[3] : "");
            form.Show();
            Application.DoEvents();
            System.Threading.Thread.Sleep(1500);
            Application.DoEvents();
            Bitmap bmp = new Bitmap(form.Width, form.Height);
            form.DrawToBitmap(bmp, new Rectangle(0, 0, form.Width, form.Height));
            bmp.Save(args[1], System.Drawing.Imaging.ImageFormat.Png);
            bmp.Dispose();
            form.Close();
            return 0;
        }
    }

    internal class RunOptions
    {
        public string Json = "";
        public string OutDir = "";
        public string Manifest = "";
        public string ServiceBase = "";
        public string CanvasSize = "";
        public string Title = "IIIF 标注视觉关系";
        public double NearRel = 0.35;
        public double DirectionMaxRel = 2.5;
        public double ContainTol = 0.005;
        public bool IncludeSame = false;
    }

    internal class RunResult
    {
        public int ExitCode = -1;
        public string Mode = "";
        public string Message = "";
        public string Log = "";
        public List<string> Files = new List<string>();
    }

    internal class PyInfo
    {
        public string Path = "";
        public string Prefix = "";
    }

    internal class Availability
    {
        public string Mode = "";
        public string Message = "";
        public string Size = "";
        public string ServiceBase = "";
        public string Problem = "";
    }

    internal static class Analyzer
    {
        public static string BaseDir
        {
            get { return AppDomain.CurrentDomain.BaseDirectory; }
        }

        public static string ScriptPath
        {
            get { return Path.Combine(BaseDir, "annotation_relations.py"); }
        }

        public static string ExtractManifest(string jsonPath)
        {
            try
            {
                string text = File.ReadAllText(jsonPath, Encoding.UTF8).Replace("\\/", "/");
                Match m = Regex.Match(text, @"https?://[^""\s]+/manifest[^""\s]*\.json", RegexOptions.IgnoreCase);
                return m.Success ? m.Value : "";
            }
            catch { return ""; }
        }

        public static string DeriveService(string manifest)
        {
            Match m = Regex.Match(manifest, @"^(https?://[^/]+)/manifest/(.+?)(?:-v3)?\.json$",
                RegexOptions.IgnoreCase);
            if (!m.Success) return "";
            return m.Groups[1].Value + "/iiif/2/" + m.Groups[2].Value;
        }

        public static string OutputLeaf(RunOptions opt)
        {
            if (string.IsNullOrWhiteSpace(opt.Json)) return "";
            try { return Path.GetFileNameWithoutExtension(opt.Json.Trim()); }
            catch { return ""; }
        }

        public static string NormalizeOutputDir(string preferred, string leaf)
        {
            if (string.IsNullOrWhiteSpace(leaf)) return preferred;
            string docs = Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
            string baseDir = string.IsNullOrWhiteSpace(preferred)
                ? Path.Combine(docs, "IIIF关系分析结果")
                : Path.GetFullPath(preferred.Trim().TrimEnd('\\'));
            string baseLeaf = Path.GetFileName(baseDir.TrimEnd('\\'));
            if (string.Equals(baseLeaf, leaf, StringComparison.OrdinalIgnoreCase))
                return baseDir;
            return Path.Combine(baseDir, leaf);
        }

        public static string EnsureWritableOutputDir(string preferred, string leaf, out string warning)
        {
            warning = "";
            string normalized = NormalizeOutputDir(preferred, leaf);
            List<string> candidates = new List<string>();
            if (!string.IsNullOrWhiteSpace(normalized)) candidates.Add(normalized);
            string docs = Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
            if (!string.IsNullOrWhiteSpace(docs))
            {
                string root = Path.Combine(docs, "IIIF关系分析结果");
                candidates.Add(string.IsNullOrWhiteSpace(leaf) ? root : Path.Combine(root, leaf));
            }
            string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            if (!string.IsNullOrWhiteSpace(local))
            {
                string root = Path.Combine(local, "IIIF关系分析结果");
                candidates.Add(string.IsNullOrWhiteSpace(leaf) ? root : Path.Combine(root, leaf));
            }
            candidates.Add(string.IsNullOrWhiteSpace(leaf)
                ? Path.Combine(Path.GetTempPath(), "IIIF关系分析结果")
                : Path.Combine(Path.GetTempPath(), "IIIF关系分析结果", leaf));

            string lastError = "";
            foreach (string candidate in candidates)
            {
                if (string.IsNullOrWhiteSpace(candidate)) continue;
                try
                {
                    Directory.CreateDirectory(candidate);
                    string probe = Path.Combine(candidate,
                        "writable-" + Guid.NewGuid().ToString("N") + ".tmp");
                    File.WriteAllText(probe, "ok", Encoding.UTF8);
                    File.Delete(probe);
                    string chosen = Path.GetFullPath(candidate);
                    if (!string.IsNullOrWhiteSpace(normalized) &&
                        !string.Equals(Path.GetFullPath(normalized).TrimEnd('\\'),
                                       chosen.TrimEnd('\\'), StringComparison.OrdinalIgnoreCase))
                    {
                        warning = "原输出目录不可写（" + lastError + "），已改用：" + chosen;
                    }
                    return chosen;
                }
                catch (Exception ex)
                {
                    lastError = ex.Message;
                }
            }
            warning = "找不到可写输出目录。最后错误：" + lastError;
            return null;
        }

        public static string ServiceInfoUrl(string serviceBase)
        {
            string s = (serviceBase ?? "").Trim().TrimEnd('/');
            if (s.Length == 0) return "";
            if (s.EndsWith("/info.json", StringComparison.OrdinalIgnoreCase)) return s;
            return s + "/info.json";
        }

        public static bool HttpOk(string url, int timeoutMs, out string body, out string error)
        {
            body = "";
            error = "";
            if (string.IsNullOrWhiteSpace(url)) { error = "URL 为空"; return false; }
            try
            {
                HttpWebRequest req = (HttpWebRequest)WebRequest.Create(url);
                req.Method = "GET";
                req.Timeout = timeoutMs;
                req.ReadWriteTimeout = timeoutMs;
                req.UserAgent = "IIIFRelationAnalyzer/1.0";
                using (HttpWebResponse resp = (HttpWebResponse)req.GetResponse())
                {
                    int code = (int)resp.StatusCode;
                    using (StreamReader sr = new StreamReader(resp.GetResponseStream(), Encoding.UTF8))
                        body = sr.ReadToEnd();
                    if (code < 200 || code >= 300) { error = "HTTP " + code; return false; }
                    return true;
                }
            }
            catch (WebException ex)
            {
                error = ex.Message;
                return false;
            }
            catch (Exception ex)
            {
                error = ex.Message;
                return false;
            }
        }

        public static string ParseSize(string infoJson)
        {
            Match w = Regex.Match(infoJson ?? "", @"""width""\s*:\s*(\d+)");
            Match h = Regex.Match(infoJson ?? "", @"""height""\s*:\s*(\d+)");
            if (w.Success && h.Success) return w.Groups[1].Value + "x" + h.Groups[1].Value;
            return "";
        }

        public static Availability CheckAvailability(RunOptions opt)
        {
            Availability a = new Availability();
            PyInfo python = FindPython();
            if (python == null)
            {
                a.Message = "未找到 Python 3.10+";
                a.Problem = "未找到 Python 3.10+。请安装 Python 并勾选 Add to PATH，或设置 IIIF_PYTHON。" +
                            "\n\nGUI 依赖 Python 做 HTTP 访问（可继承系统/环境代理），请先修复 Python。";
                return a;
            }

            if (!string.IsNullOrWhiteSpace(opt.Manifest))
            {
                string service, size, error;
                if (ProbeManifest(python, opt.Manifest, out service, out size, out error))
                {
                    a.Mode = "manifest";
                    a.ServiceBase = service;
                    a.Size = size;
                    a.Message = "Manifest 在线：" + opt.Manifest;
                    if (service.Length > 0) a.Message += "\n图像服务：" + service;
                    return a;
                }
                a.Message = "Manifest 不可达：" + error;
            }

            if (!string.IsNullOrWhiteSpace(opt.ServiceBase))
            {
                string size, error;
                if (ProbeInfo(python, ServiceInfoUrl(opt.ServiceBase), out size, out error))
                {
                    a.Mode = "service";
                    a.Size = size;
                    a.Message = "图像服务在线：" + ServiceInfoUrl(opt.ServiceBase) +
                                (size.Length > 0 ? "（" + size + "）" : "");
                    return a;
                }
                a.Message = "图像服务不可达：" + error;
            }

            if (a.Message.Length == 0) a.Message = "请填写 Manifest URL 或 IIIF 图像服务基址。";
            a.Problem = a.Message + "\n\n请确认标注所属的 IIIF 图像服务可访问（本地服务先启动；托管服务检查网络/代理）。" +
                        "\n提示：托管服务（如 Internet Archive）必须通过可用的 HTTP(S) 代理访问。";
            return a;
        }

        private static bool ProbeManifest(PyInfo python, string url, out string service,
            out string size, out string error)
        {
            service = "";
            size = "";
            error = "";
            string output;
            string args = (python.Prefix.Length > 0 ? python.Prefix + " " : "") +
                          "-B " + Q(ScriptPath) + " --probe-manifest " + Q(url);
            if (!RunCapture(python.Path, args, 45000, out output))
            {
                error = FirstLine(output);
                return false;
            }
            bool ok = false;
            foreach (string raw in output.Replace("\r", "").Split('\n'))
            {
                string line = raw.Trim();
                if (line == "OK") ok = true;
                else if (line.StartsWith("SERVICE ", StringComparison.Ordinal))
                    service = line.Substring("SERVICE ".Length).Trim();
                else if (line.StartsWith("SIZE ", StringComparison.Ordinal))
                    size = line.Substring("SIZE ".Length).Trim();
            }
            if (!ok) error = FirstLine(output);
            return ok;
        }

        private static bool ProbeInfo(PyInfo python, string url, out string size, out string error)
        {
            size = "";
            error = "";
            string output;
            string args = (python.Prefix.Length > 0 ? python.Prefix + " " : "") +
                          "-B " + Q(ScriptPath) + " --probe-url " + Q(url);
            if (!RunCapture(python.Path, args, 45000, out output))
            {
                error = FirstLine(output);
                return false;
            }
            bool ok = false;
            foreach (string raw in output.Replace("\r", "").Split('\n'))
            {
                string line = raw.Trim();
                if (line == "OK") ok = true;
                else if (line.StartsWith("SIZE ", StringComparison.Ordinal))
                    size = line.Substring("SIZE ".Length).Trim();
            }
            if (!ok) error = FirstLine(output);
            return ok;
        }

        public static string SelfCheck(RunOptions opt)
        {
            StringBuilder report = new StringBuilder();
            report.AppendLine("=== 运行环境自检 ===");
            int failures = 0;

            PyInfo python = FindPython();
            if (python == null)
            {
                report.AppendLine("[失败] 未找到 Python 3.10+；设置 IIIF_PYTHON 或加入 PATH。");
                failures++;
            }
            else
            {
                report.AppendLine("[通过] Python：" + python.Path + (python.Prefix.Length > 0 ? " " + python.Prefix : ""));
                string output;
                string code = "import sys, PIL; print(sys.version.split()[0]); print(PIL.__version__)";
                string args = (python.Prefix.Length > 0 ? python.Prefix + " " : "") + "-B -c " + Q(code);
                if (RunCapture(python.Path, args, 15000, out output))
                {
                    string[] lines = output.Replace("\r", "").Split('\n');
                    string pyVersion = lines.Length > 0 ? lines[0].Trim() : "?";
                    string pilVersion = lines.Length > 1 ? lines[1].Trim() : "";
                    report.AppendLine("[通过] Python 版本：" + pyVersion);
                    if (pilVersion.Length > 0) report.AppendLine("[通过] Pillow 版本：" + pilVersion);
                    else { report.AppendLine("[失败] 无法读取 Pillow 版本。"); failures++; }
                }
                else
                {
                    report.AppendLine("[失败] Python/Pillow 检查失败：" + FirstLine(output));
                    failures++;
                }
            }

            string[] required = new string[] { ScriptPath, Path.Combine(BaseDir, "parse_annotation_list.py") };
            foreach (string f in required)
            {
                if (File.Exists(f)) report.AppendLine("[通过] 文件存在：" + Path.GetFileName(f));
                else { report.AppendLine("[失败] 缺少文件：" + f); failures++; }
            }

            string outWarning;
            string writableOut = EnsureWritableOutputDir(opt.OutDir, OutputLeaf(opt), out outWarning);
            if (writableOut == null)
            {
                report.AppendLine("[失败] 输出目录不可写：" + outWarning);
                failures++;
            }
            else
            {
                if (!string.IsNullOrWhiteSpace(outWarning))
                {
                    report.AppendLine("[警告] " + outWarning);
                    opt.OutDir = writableOut;
                }
                else
                {
                    opt.OutDir = writableOut;
                }
                report.AppendLine("[通过] 输出目录可写：" + writableOut);
            }

            if (!string.IsNullOrWhiteSpace(opt.Json))
            {
                if (File.Exists(opt.Json)) report.AppendLine("[通过] 标注 JSON：" + opt.Json);
                else { report.AppendLine("[失败] 标注 JSON 不存在：" + opt.Json); failures++; }
            }
            else
            {
                report.AppendLine("[警告] 还没有选择标注 JSON。");
            }

            Availability av = CheckAvailability(opt);
            if (av.Problem.Length > 0)
            {
                report.AppendLine("[警告] IIIF 服务：" + av.Message);
                report.AppendLine("       分析前请确认标注所属的 IIIF 图像服务可访问（本地或托管）。");
            }
            else
            {
                report.AppendLine("[通过] " + av.Message);
            }

            report.AppendLine(failures == 0 ? "[结论] 环境自检通过。" : "[结论] 有 " + failures + " 项需要处理。");
            return report.ToString();
        }

        private static bool RunCapture(string fileName, string arguments, int timeoutMs, out string output)
        {
            output = "";
            try
            {
                ProcessStartInfo psi = new ProcessStartInfo(fileName, arguments);
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.RedirectStandardOutput = true;
                psi.RedirectStandardError = true;
                psi.StandardOutputEncoding = Encoding.UTF8;
                psi.StandardErrorEncoding = Encoding.UTF8;
                using (Process p = new Process())
                {
                    p.StartInfo = psi;
                    p.Start();
                    string stdout = p.StandardOutput.ReadToEnd();
                    string stderr = p.StandardError.ReadToEnd();
                    if (!p.WaitForExit(timeoutMs))
                    {
                        try { p.Kill(); } catch { }
                        output = "[超时]";
                        return false;
                    }
                    p.WaitForExit();
                    output = (stdout + "\n" + stderr).Trim();
                    return p.ExitCode == 0;
                }
            }
            catch (Exception ex)
            {
                output = ex.Message;
                return false;
            }
        }

        private static string FirstLine(string value)
        {
            if (string.IsNullOrEmpty(value)) return "";
            string[] lines = value.Replace("\r", "").Split('\n');
            foreach (string line in lines)
            {
                if (line.Trim().Length > 0) return line.Trim();
            }
            return "";
        }

        public static PyInfo FindPython()
        {
            string env = Environment.GetEnvironmentVariable("IIIF_PYTHON");
            if (!string.IsNullOrWhiteSpace(env) && File.Exists(env))
                return new PyInfo { Path = env, Prefix = IsPyLauncher(env) ? "-3" : "" };

            string path = FindOnPath("python.exe");
            if (IsUsablePython(path)) return new PyInfo { Path = path, Prefix = "" };
            path = FindOnPath("python3.exe");
            if (IsUsablePython(path)) return new PyInfo { Path = path, Prefix = "" };

            string[] roots = new string[]
            {
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\Python"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Python"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86), "Python")
            };
            foreach (string root in roots)
            {
                if (!Directory.Exists(root)) continue;
                string[] dirs = Directory.GetDirectories(root, "Python*");
                Array.Sort(dirs, StringComparer.OrdinalIgnoreCase);
                for (int i = dirs.Length - 1; i >= 0; i--)
                {
                    string candidate = Path.Combine(dirs[i], "python.exe");
                    if (File.Exists(candidate)) return new PyInfo { Path = candidate, Prefix = "" };
                }
            }

            string py = FindOnPath("py.exe");
            if (IsUsablePython(py)) return new PyInfo { Path = py, Prefix = "-3" };
            return null;
        }

        private static bool IsUsablePython(string path)
        {
            if (string.IsNullOrEmpty(path) || !File.Exists(path)) return false;
            return path.IndexOf("\\WindowsApps\\", StringComparison.OrdinalIgnoreCase) < 0;
        }

        private static bool IsPyLauncher(string path)
        {
            return string.Equals(Path.GetFileName(path), "py.exe", StringComparison.OrdinalIgnoreCase);
        }

        private static string FindOnPath(string fileName)
        {
            string path = Environment.GetEnvironmentVariable("PATH");
            if (string.IsNullOrEmpty(path)) return null;
            foreach (string raw in path.Split(';'))
            {
                string dir = raw.Trim().Trim('"');
                if (dir.Length == 0) continue;
                try
                {
                    string full = Path.Combine(dir, fileName);
                    if (File.Exists(full)) return full;
                }
                catch { }
            }
            return null;
        }

        private static string Q(string value)
        {
            return "\"" + (value ?? "").Replace("\"", "\\\"") + "\"";
        }

        public static RunResult Run(RunOptions opt, Action<string> log)
        {
            RunResult result = new RunResult();
            try
            {
                if (!File.Exists(opt.Json)) throw new Exception("标注 JSON 不存在：" + opt.Json);
                if (!File.Exists(ScriptPath)) throw new Exception("找不到分析内核：" + ScriptPath);
                string outWarning;
                string writableOut = EnsureWritableOutputDir(opt.OutDir, OutputLeaf(opt), out outWarning);
                if (writableOut == null) throw new Exception(outWarning);
                opt.OutDir = writableOut;
                if (!string.IsNullOrWhiteSpace(outWarning)) log("[输出] " + outWarning);

                Availability av = CheckAvailability(opt);
                result.Mode = av.Mode;
                log(av.Message);
                if (av.Problem.Length > 0)
                {
                    result.Message = av.Problem;
                    result.ExitCode = 4;
                    return result;
                }
                if (string.IsNullOrWhiteSpace(opt.CanvasSize) && av.Size.Length > 0)
                    opt.CanvasSize = av.Size;

                PyInfo python = FindPython();
                if (python == null)
                {
                    result.Message = "未找到 Python 3.10+。请安装 Python 并勾选 Add to PATH，或设置 IIIF_PYTHON。";
                    result.ExitCode = 5;
                    return result;
                }

                StringBuilder args = new StringBuilder();
                if (!string.IsNullOrEmpty(python.Prefix)) args.Append(python.Prefix).Append(' ');
                args.Append("-B ");
                args.Append(Q(ScriptPath)).Append(' ').Append(Q(opt.Json));
                args.Append(" --outdir ").Append(Q(opt.OutDir));
                args.Append(" --title ").Append(Q(opt.Title));
                if (av.Mode == "manifest")
                {
                    args.Append(" --manifest ").Append(Q(opt.Manifest));
                    // Manifest 可取画布尺寸；图像服务基址已知时用它取缩放图，避免整幅大图超时
                    if (av.ServiceBase.Length > 0)
                        args.Append(" --image-service ").Append(Q(av.ServiceBase));
                }
                else
                {
                    args.Append(" --image-service ").Append(Q(opt.ServiceBase));
                    args.Append(" --no-fetch");
                    if (!string.IsNullOrWhiteSpace(opt.CanvasSize))
                        args.Append(" --canvas-size ").Append(Q(opt.CanvasSize));
                }
                args.Append(" --near-rel ").Append(opt.NearRel.ToString("0.###", CultureInfo.InvariantCulture));
                args.Append(" --direction-max-rel ").Append(opt.DirectionMaxRel.ToString("0.##", CultureInfo.InvariantCulture));
                args.Append(" --contain-tol ").Append(opt.ContainTol.ToString("0.####", CultureInfo.InvariantCulture));
                if (opt.IncludeSame) args.Append(" --include-same");

                log("Python: " + python.Path + " " + python.Prefix);
                log("命令: " + args.ToString());
                log("分析中…");

                ProcessStartInfo psi = new ProcessStartInfo(python.Path, args.ToString());
                psi.WorkingDirectory = BaseDir;
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.RedirectStandardOutput = true;
                psi.RedirectStandardError = true;
                psi.StandardOutputEncoding = Encoding.UTF8;
                psi.StandardErrorEncoding = Encoding.UTF8;
                psi.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";

                StringBuilder stdout = new StringBuilder();
                using (Process p = new Process())
                {
                    p.StartInfo = psi;
                    p.OutputDataReceived += delegate(object s, DataReceivedEventArgs a)
                    {
                        if (a.Data != null) { stdout.AppendLine(a.Data); log(a.Data); }
                    };
                    p.ErrorDataReceived += delegate(object s, DataReceivedEventArgs a)
                    {
                        if (a.Data != null) { stdout.AppendLine("[stderr] " + a.Data); log("[stderr] " + a.Data); }
                    };
                    p.Start();
                    p.BeginOutputReadLine();
                    p.BeginErrorReadLine();
                    if (!p.WaitForExit(300000))
                    {
                        try { p.Kill(); } catch { }
                        result.Message = "分析超时（5 分钟）。";
                        result.ExitCode = 6;
                        return result;
                    }
                    p.WaitForExit();
                    result.ExitCode = p.ExitCode;
                }

                string[] patterns = new string[] { "*.relations.html", "*.relations.png", "*.relations.csv" };
                foreach (string pattern in patterns)
                {
                    string[] found = Directory.GetFiles(opt.OutDir, pattern);
                    foreach (string f in found) result.Files.Add(f);
                }
                result.Log = stdout.ToString();
                result.Message = result.ExitCode == 0
                    ? "完成：已生成关系 HTML、PNG 与 CSV。"
                    : "分析进程返回 " + result.ExitCode + "，请查看日志。";
                return result;
            }
            catch (Exception ex)
            {
                result.ExitCode = 7;
                result.Message = ex.Message;
                log("[错误] " + ex.Message);
                return result;
            }
        }
    }

    internal class MainForm : Form
    {
        private TextBox txtJson;
        private TextBox txtManifest;
        private TextBox txtService;
        private TextBox txtOut;
        private TextBox txtCanvas;
        private NumericUpDown numNear;
        private NumericUpDown numDirection;
        private NumericUpDown numContain;
        private CheckBox chkSame;
        private TextBox txtLog;
        private Label lblStatus;
        private Button btnSelfCheck;
        private Button btnAnalyze;
        private Button btnOpenFolder;
        private Button btnOpenHtml;
        private Button btnCheck;
        private bool busy = false;
        private bool autoOut = true;
        private bool suppressOutChange = false;

        public MainForm()
        {
            Text = "IIIF 标注关系分析器 v0.5.3";
            Font = new Font("Microsoft YaHei UI", 9F);
            ClientSize = new Size(1000, 820);
            MinimumSize = new Size(960, 740);
            StartPosition = FormStartPosition.CenterScreen;
            AutoScaleMode = AutoScaleMode.Font;
            try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }
            BuildUi();
            txtLog.Text = "1. 选择 IIIF 标注 JSON；\r\n2. 确认 Manifest URL 或图像服务基址在线；\r\n3. 点【开始分析】。";
            UpdateButtons(false);
        }

        private void BuildUi()
        {
            SuspendLayout();

            TableLayoutPanel root = new TableLayoutPanel();
            root.Dock = DockStyle.Fill;
            root.ColumnCount = 1;
            root.RowCount = 6;
            root.Padding = new Padding(10);
            root.RowStyles.Add(new RowStyle(SizeType.Absolute, 54));
            root.RowStyles.Add(new RowStyle(SizeType.Absolute, 280));
            root.RowStyles.Add(new RowStyle(SizeType.Absolute, 140));
            root.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            root.RowStyles.Add(new RowStyle(SizeType.Absolute, 62));
            root.RowStyles.Add(new RowStyle(SizeType.Absolute, 32));
            Controls.Add(root);

            TableLayoutPanel head = new TableLayoutPanel();
            head.Dock = DockStyle.Fill;
            head.AutoSize = true;
            head.ColumnCount = 1;
            head.RowCount = 1;
            head.RowStyles.Add(new RowStyle(SizeType.Absolute, 44));
            head.Margin = new Padding(2, 0, 2, 4);
            Label title = new Label();
            title.Text = "IIIF 标注关系分析器";
            title.Font = new Font("Microsoft YaHei UI", 15F, FontStyle.Bold);
            title.AutoSize = true;
            title.Margin = new Padding(2, 2, 2, 0);
            head.Controls.Add(title, 0, 0);
            root.Controls.Add(head, 0, 0);

            GroupBox input = new GroupBox();
            input.Text = "输入";
            input.Dock = DockStyle.Fill;
            input.Padding = new Padding(8);
            root.Controls.Add(input, 0, 1);

            TableLayoutPanel grid = new TableLayoutPanel();
            grid.Dock = DockStyle.Fill;
            grid.ColumnCount = 4;
            grid.RowCount = 5;
            grid.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            grid.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            grid.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            grid.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            for (int i = 0; i < 5; i++) grid.RowStyles.Add(new RowStyle(SizeType.Percent, 20));
            input.Controls.Add(grid);

            grid.Controls.Add(MakeLabel("标注 JSON"), 0, 0);
            txtJson = MakeText();
            grid.Controls.Add(txtJson, 1, 0);
            Button btnJson = MakeButton("浏览…");
            btnJson.Click += delegate { BrowseJson(); };
            grid.Controls.Add(btnJson, 2, 0);
            grid.SetColumnSpan(btnJson, 2);

            grid.Controls.Add(MakeLabel("Manifest URL"), 0, 1);
            txtManifest = MakeText();
            grid.Controls.Add(txtManifest, 1, 1);
            grid.SetColumnSpan(txtManifest, 3);

            grid.Controls.Add(MakeLabel("图像服务基址"), 0, 2);
            txtService = MakeText();
            grid.Controls.Add(txtService, 1, 2);
            btnCheck = MakeButton("检测");
            btnCheck.Click += delegate { CheckServiceAsync(true); };
            grid.Controls.Add(btnCheck, 2, 2);

            grid.Controls.Add(MakeLabel("输出目录"), 0, 3);
            txtOut = MakeText();
            txtOut.TextChanged += delegate { if (!suppressOutChange) autoOut = false; };
            grid.Controls.Add(txtOut, 1, 3);
            Button btnOut = MakeButton("浏览…");
            btnOut.Click += delegate { BrowseOut(); };
            grid.Controls.Add(btnOut, 2, 3);
            grid.SetColumnSpan(btnOut, 2);

            grid.Controls.Add(MakeLabel("画布尺寸"), 0, 4);
            txtCanvas = MakeText();
            txtCanvas.Width = 140;
            grid.Controls.Add(txtCanvas, 1, 4);
            Label canvasHint = new Label();
            canvasHint.Text = "可选；留空则自动推断";
            canvasHint.ForeColor = Color.FromArgb(110, 104, 96);
            canvasHint.AutoSize = true;
            canvasHint.Margin = new Padding(4, 8, 2, 2);
            grid.Controls.Add(canvasHint, 2, 4);
            grid.SetColumnSpan(canvasHint, 2);

            GroupBox param = new GroupBox();
            param.Text = "参数";
            param.Dock = DockStyle.Fill;
            param.Padding = new Padding(8);
            root.Controls.Add(param, 0, 2);

            FlowLayoutPanel flow = new FlowLayoutPanel();
            flow.Dock = DockStyle.Fill;
            flow.WrapContents = true;
            flow.Padding = new Padding(4, 6, 4, 2);
            param.Controls.Add(flow);

            flow.Controls.Add(MakeFlowLabel("邻近阈值"));
            numNear = new NumericUpDown();
            numNear.DecimalPlaces = 2;
            numNear.Increment = 0.05M;
            numNear.Minimum = 0.05M;
            numNear.Maximum = 5M;
            numNear.Value = 0.35M;
            numNear.Width = 72;
            numNear.Margin = new Padding(2, 4, 2, 2);
            flow.Controls.Add(numNear);
            flow.Controls.Add(MakeFlowHint("× 较小框等效边长"));

            flow.Controls.Add(MakeFlowLabel("方位截断"));
            numDirection = new NumericUpDown();
            numDirection.DecimalPlaces = 2;
            numDirection.Increment = 0.1M;
            numDirection.Minimum = 0M;
            numDirection.Maximum = 20M;
            numDirection.Value = 2.5M;
            numDirection.Width = 66;
            numDirection.Margin = new Padding(2, 4, 2, 2);
            flow.Controls.Add(numDirection);
            Label dirHint = MakeFlowHint("× 等效边长");
            flow.Controls.Add(dirHint);
            flow.SetFlowBreak(dirHint, true);

            flow.Controls.Add(MakeFlowLabel("包含容差"));
            numContain = new NumericUpDown();
            numContain.DecimalPlaces = 3;
            numContain.Increment = 0.005M;
            numContain.Minimum = 0M;
            numContain.Maximum = 0.2M;
            numContain.Value = 0.005M;
            numContain.Width = 82;
            numContain.Margin = new Padding(2, 4, 14, 2);
            flow.Controls.Add(numContain);

            chkSame = new CheckBox();
            chkSame.Text = "输出重合（重复框）";
            chkSame.AutoSize = true;
            chkSame.Margin = new Padding(4, 8, 14, 2);
            flow.Controls.Add(chkSame);

            GroupBox logBox = new GroupBox();
            logBox.Text = "运行日志";
            logBox.Dock = DockStyle.Fill;
            logBox.Padding = new Padding(8);
            logBox.MinimumSize = new Size(0, 220);
            root.Controls.Add(logBox, 0, 3);
            txtLog = new TextBox();
            txtLog.Multiline = true;
            txtLog.ReadOnly = true;
            txtLog.ScrollBars = ScrollBars.Vertical;
            txtLog.Font = new Font("Consolas", 8.5F);
            txtLog.Dock = DockStyle.Fill;
            logBox.Controls.Add(txtLog);

            TableLayoutPanel bottom = new TableLayoutPanel();
            bottom.Dock = DockStyle.Fill;
            bottom.ColumnCount = 2;
            bottom.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            bottom.ColumnStyles.Add(new ColumnStyle(SizeType.Absolute, 220));
            root.Controls.Add(bottom, 0, 4);

            FlowLayoutPanel actions = new FlowLayoutPanel();
            actions.Dock = DockStyle.Fill;
            actions.AutoSize = true;
            actions.WrapContents = false;
            actions.Padding = new Padding(0, 4, 0, 0);
            bottom.Controls.Add(actions, 0, 0);

            btnSelfCheck = MakeButton("运行环境自检");
            btnSelfCheck.Click += delegate { SelfCheckAsync(); };
            actions.Controls.Add(btnSelfCheck);
            btnAnalyze = MakeButton("开始分析");
            btnAnalyze.Click += delegate { AnalyzeAsync(); };
            actions.Controls.Add(btnAnalyze);
            btnOpenFolder = MakeButton("打开输出目录");
            btnOpenFolder.Click += delegate { OpenFolder(); };
            actions.Controls.Add(btnOpenFolder);
            btnOpenHtml = MakeButton("打开 HTML");
            btnOpenHtml.Click += delegate { OpenHtml(); };
            actions.Controls.Add(btnOpenHtml);
            Button btnClear = MakeButton("清空日志");
            btnClear.Click += delegate { txtLog.Clear(); };
            actions.Controls.Add(btnClear);
            Button btnClose = MakeButton("退出");
            btnClose.Click += delegate { Close(); };
            actions.Controls.Add(btnClose);

            lblStatus = new Label();
            lblStatus.Text = "就绪";
            lblStatus.AutoSize = false;
            lblStatus.Dock = DockStyle.Fill;
            lblStatus.TextAlign = ContentAlignment.MiddleRight;
            lblStatus.Padding = new Padding(0, 0, 14, 0);
            lblStatus.Margin = new Padding(0, 6, 0, 0);
            bottom.Controls.Add(lblStatus, 1, 0);

            Label brand = new Label();
            brand.Text = "Design by FuJiawei";
            brand.Dock = DockStyle.Fill;
            brand.TextAlign = ContentAlignment.MiddleRight;
            brand.ForeColor = Color.FromArgb(125, 120, 112);
            brand.Font = new Font("Segoe UI", 8.25F);
            brand.Padding = new Padding(0, 0, 12, 2);
            root.Controls.Add(brand, 0, 5);

            ResumeLayout(false);
            PerformLayout();
        }

        private static Label MakeLabel(string text)
        {
            Label l = new Label();
            l.Text = text;
            l.AutoSize = true;
            l.TextAlign = ContentAlignment.MiddleLeft;
            l.Margin = new Padding(2, 8, 6, 2);
            return l;
        }

        private static Label MakeFlowLabel(string text)
        {
            Label l = new Label();
            l.Text = text;
            l.AutoSize = true;
            l.Margin = new Padding(4, 8, 4, 2);
            return l;
        }

        private static Label MakeFlowHint(string text)
        {
            Label l = new Label();
            l.Text = text;
            l.AutoSize = true;
            l.ForeColor = Color.FromArgb(110, 104, 96);
            l.Margin = new Padding(4, 8, 18, 2);
            return l;
        }

        private static TextBox MakeText()
        {
            TextBox t = new TextBox();
            t.Dock = DockStyle.Fill;
            t.Margin = new Padding(2, 6, 2, 6);
            return t;
        }

        private static Button MakeButton(string text)
        {
            Button b = new Button();
            b.Text = text;
            b.AutoSize = true;
            b.AutoSizeMode = AutoSizeMode.GrowAndShrink;
            b.MinimumSize = new Size(78, 30);
            b.Margin = new Padding(3, 5, 3, 3);
            return b;
        }

        public void Prefill(string json, string service)
        {
            if (!string.IsNullOrWhiteSpace(json))
            {
                txtJson.Text = json;
                txtJson.SelectionStart = 0;
                txtJson.SelectionLength = 0;
                LoadFromJson(json);
            }
            if (!string.IsNullOrWhiteSpace(service)) txtService.Text = service;
        }

        private void BrowseJson()
        {
            using (OpenFileDialog dlg = new OpenFileDialog())
            {
                dlg.Title = "选择 IIIF 标注 JSON";
                dlg.Filter = "IIIF 标注 JSON (*.json)|*.json|所有文件 (*.*)|*.*";
                if (dlg.ShowDialog(this) != DialogResult.OK) return;
                txtJson.Text = dlg.FileName;
                txtJson.SelectionStart = 0;
                txtJson.SelectionLength = 0;
                LoadFromJson(dlg.FileName);
            }
        }

        private void LoadFromJson(string path)
        {
            try
            {
                if (autoOut || string.IsNullOrWhiteSpace(txtOut.Text))
                {
                    string stem = Path.GetFileNameWithoutExtension(path);
                    string docs = Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
                    SetOutputText(Path.Combine(docs, "IIIF关系分析结果", stem), true);
                }
                string manifest = Analyzer.ExtractManifest(path);
                if (manifest.Length > 0)
                {
                    txtManifest.Text = manifest;
                    string service = Analyzer.DeriveService(manifest);
                    if (service.Length > 0) txtService.Text = service;
                }
                else
                {
                    txtManifest.Text = "";
                    if (string.IsNullOrWhiteSpace(txtService.Text))
                        txtService.Text = "http://localhost:8182/iiif/2/";
                }
                CheckServiceAsync(false);
            }
            catch (Exception ex)
            {
                MessageBox.Show(this, ex.Message, "读取 JSON 失败", MessageBoxButtons.OK, MessageBoxIcon.Warning);
            }
        }

        private void SetOutputText(string path, bool auto)
        {
            suppressOutChange = true;
            try { txtOut.Text = path; }
            finally { suppressOutChange = false; }
            autoOut = auto;
        }

        private void BrowseOut()
        {
            using (FolderBrowserDialog dlg = new FolderBrowserDialog())
            {
                dlg.Description = "选择输出目录";
                if (Directory.Exists(txtOut.Text)) dlg.SelectedPath = txtOut.Text;
                if (dlg.ShowDialog(this) == DialogResult.OK)
                {
                    txtOut.Text = dlg.SelectedPath;
                    autoOut = false;
                }
            }
        }

        private RunOptions CurrentOptions()
        {
            RunOptions opt = new RunOptions();
            opt.Json = txtJson.Text.Trim();
            opt.OutDir = txtOut.Text.Trim();
            opt.Manifest = txtManifest.Text.Trim();
            opt.ServiceBase = txtService.Text.Trim();
            opt.CanvasSize = txtCanvas.Text.Trim();
            opt.NearRel = (double)numNear.Value;
            opt.ContainTol = (double)numContain.Value;
            opt.IncludeSame = chkSame.Checked;
            opt.Title = "IIIF 标注视觉关系 · " + Path.GetFileNameWithoutExtension(opt.Json);
            return opt;
        }

        private async void CheckServiceAsync(bool userAction)
        {
            RunOptions opt = CurrentOptions();
            if (string.IsNullOrWhiteSpace(opt.Manifest) && string.IsNullOrWhiteSpace(opt.ServiceBase))
            {
                SetStatus("未填写 Manifest / 图像服务", false);
                return;
            }
            btnCheck.Enabled = false;
            SetStatus("检测 IIIF 服务…", null);
            Availability av = await Task.Run(() => Analyzer.CheckAvailability(opt));
            btnCheck.Enabled = true;
            bool ok = av.Problem.Length == 0;
            SetStatus(ok ? "IIIF 服务在线" : "IIIF 服务离线", ok);
            if (ok && string.IsNullOrWhiteSpace(txtCanvas.Text) && !string.IsNullOrWhiteSpace(av.Size))
                txtCanvas.Text = av.Size;
            if (ok && av.ServiceBase.Length > 0 &&
                (string.IsNullOrWhiteSpace(txtService.Text) ||
                 txtService.Text.StartsWith("http://localhost:8182/iiif/2", StringComparison.OrdinalIgnoreCase)))
                txtService.Text = av.ServiceBase;
            AppendLog(ok ? "[检测] " + av.Message : "[检测] " + av.Problem);
            if (!ok && userAction)
                MessageBox.Show(this, av.Problem, "IIIF 图像服务不可达", MessageBoxButtons.OK, MessageBoxIcon.Warning);
        }

        private async void SelfCheckAsync()
        {
            if (busy) return;
            btnSelfCheck.Enabled = false;
            SetStatus("自检中…", null);
            RunOptions opt = CurrentOptions();
            string requestedOut = opt.OutDir;
            string report = await Task.Run(() => Analyzer.SelfCheck(opt));
            if (!string.Equals(opt.OutDir, requestedOut, StringComparison.OrdinalIgnoreCase) &&
                !string.IsNullOrWhiteSpace(opt.OutDir))
                SetOutputText(opt.OutDir, true);
            AppendLog(report);
            btnSelfCheck.Enabled = true;
            bool ok = !report.Contains("[失败]");
            SetStatus(ok ? "自检通过" : "自检有问题", ok);
            MessageBox.Show(this, report, "运行环境自检", MessageBoxButtons.OK,
                ok ? MessageBoxIcon.Information : MessageBoxIcon.Warning);
        }

        private async void AnalyzeAsync()
        {
            if (busy) return;
            RunOptions opt = CurrentOptions();
            if (!File.Exists(opt.Json))
            {
                MessageBox.Show(this, "请先选择标注 JSON。", "缺少输入", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            if (string.IsNullOrWhiteSpace(opt.OutDir))
            {
                MessageBox.Show(this, "请选择输出目录。", "缺少输出", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                return;
            }
            if (Directory.Exists(opt.OutDir) && Directory.GetFiles(opt.OutDir, "*.relations.htm*").Length > 0)
            {
                if (MessageBox.Show(this, "输出目录已有关系结果，继续会覆盖同名文件。是否继续？",
                    "覆盖确认", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
            }

            Availability av = Analyzer.CheckAvailability(opt);
            if (av.Problem.Length > 0)
            {
                MessageBox.Show(this, av.Problem, "IIIF 图像服务不可达", MessageBoxButtons.OK, MessageBoxIcon.Warning);
                SetStatus("服务离线", false);
                return;
            }
            if (string.IsNullOrWhiteSpace(opt.CanvasSize) && av.Size.Length > 0) opt.CanvasSize = av.Size;

            string requestedOut = opt.OutDir;
            busy = true;
            UpdateButtons(true);
            SetStatus("分析中…", null);
            txtLog.Clear();
            AppendLog("[模式] " + (av.Mode == "manifest" ? "Manifest" : "图像服务") + " · " + av.Message);
            if (!string.IsNullOrWhiteSpace(opt.CanvasSize)) AppendLog("[画布] " + opt.CanvasSize);

            RunResult result = await Task.Run(() => Analyzer.Run(opt,
                delegate(string line) { BeginInvoke(new Action(delegate { AppendLog(line); })); }));

            if (!string.Equals(opt.OutDir, requestedOut, StringComparison.OrdinalIgnoreCase) &&
                !string.IsNullOrWhiteSpace(opt.OutDir))
            {
                SetOutputText(opt.OutDir, true);
                AppendLog("[输出] 已改用可写目录：" + opt.OutDir);
            }
            busy = false;
            UpdateButtons(false);
            SetStatus(result.ExitCode == 0 ? "完成" : "失败", result.ExitCode == 0);
            if (result.ExitCode == 0)
            {
                AppendLog("[完成] " + result.Message);
                foreach (string f in result.Files) AppendLog("  " + f);
                if (result.Files.Count == 0)
                    AppendLog("[警告] 未发现预期的 HTML/PNG/CSV，请检查日志。");
            }
            else
            {
                AppendLog("[失败] " + result.Message);
                MessageBox.Show(this, result.Message, "分析失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
        }

        private void UpdateButtons(bool running)
        {
            btnSelfCheck.Enabled = !running;
            btnAnalyze.Enabled = !running;
            btnOpenFolder.Enabled = !running && Directory.Exists(txtOut.Text);
            btnOpenHtml.Enabled = !running && Directory.Exists(txtOut.Text) &&
                Directory.GetFiles(txtOut.Text, "*.relations.html").Length > 0;
        }

        private void SetStatus(string text, bool? ok)
        {
            lblStatus.Text = text;
            lblStatus.ForeColor = ok == null ? Color.FromArgb(90, 85, 78)
                : (ok.Value ? Color.FromArgb(30, 130, 70) : Color.FromArgb(190, 50, 50));
        }

        private void AppendLog(string line)
        {
            if (txtLog.IsDisposed) return;
            txtLog.AppendText(line + "\r\n");
            txtLog.SelectionStart = txtLog.TextLength;
            txtLog.ScrollToCaret();
        }

        private void OpenFolder()
        {
            string dir = txtOut.Text.Trim();
            if (!Directory.Exists(dir)) { MessageBox.Show(this, "输出目录不存在。", "提示"); return; }
            Process.Start(new ProcessStartInfo("explorer.exe", "\"" + dir + "\"") { UseShellExecute = true });
        }

        private void OpenHtml()
        {
            string dir = txtOut.Text.Trim();
            if (!Directory.Exists(dir)) return;
            string[] files = Directory.GetFiles(dir, "*.relations.html");
            if (files.Length == 0)
            {
                MessageBox.Show(this, "还没有 HTML 结果，请先分析。", "提示");
                return;
            }
            Array.Sort(files, StringComparer.OrdinalIgnoreCase);
            Process.Start(new ProcessStartInfo(files[files.Length - 1]) { UseShellExecute = true });
        }
    }
}
