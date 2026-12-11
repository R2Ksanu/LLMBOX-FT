using System;
using System.IO;
using System.Text;
using System.Threading;

namespace LlmodelBox.Common
{
    public static class AppLogger
    {
        private static readonly object Sync = new();

        public static string LogFilePath => Path.Combine(AppConstants.DataDirectory, "log.txt");

        public static void Info(string category, string message) => Write("INFO", category, message, null);

        public static void Warn(string category, string message, Exception? ex = null) => Write("WARN", category, message, ex);

        public static void Error(string category, string message, Exception? ex = null) => Write("ERROR", category, message, ex);

        public static void Write(string level, string category, string message, Exception? ex = null)
        {
            try
            {
                string dir = Path.GetDirectoryName(LogFilePath) ?? AppConstants.DataDirectory;
                if (!string.IsNullOrWhiteSpace(dir))
                    Directory.CreateDirectory(dir);

                var sb = new StringBuilder();
                sb.Append('[')
                  .Append(DateTime.UtcNow.ToString("yyyy-MM-dd HH:mm:ss.fff 'UTC'"))
                  .Append("] [")
                  .Append(level)
                  .Append("] [")
                  .Append(string.IsNullOrWhiteSpace(category) ? "app" : category)
                  .Append("] ")
                  .AppendLine(message ?? string.Empty);

                Exception? cur = ex;
                int depth = 0;
                while (cur != null && depth < 8)
                {
                    string prefix = depth == 0 ? "Exception" : $"InnerException[{depth}]";
                    sb.Append("  ").Append(prefix).Append(": ")
                      .Append(cur.GetType().FullName).Append(": ").AppendLine(cur.Message);
                    if (!string.IsNullOrWhiteSpace(cur.StackTrace))
                        sb.AppendLine(cur.StackTrace);
                    cur = cur.InnerException;
                    depth++;
                }

                lock (Sync)
                {
                    File.AppendAllText(LogFilePath, sb.ToString(), Encoding.UTF8);
                }
            }
            catch
            {
                // Logging must never crash the application.
            }
        }
    }
}
