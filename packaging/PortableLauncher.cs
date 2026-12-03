using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class PortableLauncher
{
    [STAThread]
    private static int Main()
    {
        string directory = AppDomain.CurrentDomain.BaseDirectory;
        string command = Environment.CommandLine.TrimStart();
        // Keep the original quoting of arguments, including paths with spaces.
        int index = 0;
        bool quoted = false;
        for (; index < command.Length; index++)
        {
            if (command[index] == '"') quoted = !quoted;
            else if (!quoted && Char.IsWhiteSpace(command[index])) break;
        }
        var start = new ProcessStartInfo {
            FileName = Path.Combine(directory, "runtime", "pythonw.exe"),
            Arguments = "\"" + Path.Combine(directory, "lan_remote.py") + "\"" + command.Substring(index),
            WorkingDirectory = directory,
            UseShellExecute = false
        };
        try
        {
            using (var process = Process.Start(start))
            {
                process.WaitForExit();
                return process.ExitCode;
            }
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "LAN Remote", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
