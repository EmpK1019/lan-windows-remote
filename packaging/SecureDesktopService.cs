using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.ServiceProcess;
using System.Text;
using System.Threading;

namespace WindowsLANRemoteSecureDesktop
{
    internal static class Program
    {
        private static void Main()
        {
            ServiceBase.Run(new SecureDesktopService());
        }
    }

    internal sealed class SecureDesktopService : ServiceBase
    {
        private const int SecureHelperPort = 8767;
        private const int InteractiveHelperPort = 8768;
        private readonly ManualResetEvent stopEvent = new ManualResetEvent(false);
        private readonly object helperLock = new object();
        private readonly object sessionStateLock = new object();
        private readonly object sessionStatePublishLock = new object();
        private Thread worker;
        private Process secureHelper;
        private Process interactiveHelper;
        private int helperSession = -1;
        private IntPtr secureHelperJob = IntPtr.Zero;
        private IntPtr interactiveHelperJob = IntPtr.Zero;
        private string lastError = String.Empty;
        private int stateSession = -1;
        private bool sessionLocked;
        private bool sessionStateKnown;

        public SecureDesktopService()
        {
            ServiceName = "WindowsLANRemoteSecureDesktop";
            CanStop = true;
            CanShutdown = true;
            CanHandleSessionChangeEvent = true;
            AutoLog = false;
        }

        protected override void OnStart(string[] args)
        {
            WriteLog("Service starting.");
            stopEvent.Reset();
            RefreshActiveSessionState();
            PublishSessionState();
            worker = new Thread(WorkerLoop);
            worker.IsBackground = true;
            worker.Name = "LAN Remote secure desktop monitor";
            worker.Start();
        }

        protected override void OnStop()
        {
            stopEvent.Set();
            if (worker != null && worker.IsAlive)
            {
                worker.Join(8000);
            }
            StopHelpers();
            lock (sessionStateLock)
            {
                sessionStateKnown = false;
            }
            PublishSessionState();
            WriteLog("Service stopped.");
        }

        protected override void OnShutdown()
        {
            OnStop();
            base.OnShutdown();
        }

        protected override void OnSessionChange(SessionChangeDescription changeDescription)
        {
            bool helpersNeedRefresh = UpdateSessionState(changeDescription);
            PublishSessionState();
            if (helpersNeedRefresh)
            {
                StopHelpers();
            }
            base.OnSessionChange(changeDescription);
        }

        private void WorkerLoop()
        {
            while (!stopEvent.WaitOne(0))
            {
                try
                {
                    RefreshActiveSessionState();
                    PublishSessionState();
                    EnsureHelpers();
                }
                catch (Exception ex)
                {
                    string message = ex.GetType().Name + ": " + ex.Message;
                    if (!String.Equals(message, lastError, StringComparison.Ordinal))
                    {
                        WriteLog("Helper launch failed: " + message);
                        lastError = message;
                    }
                    StopHelpers();
                }
                // Session-change notifications are normally immediate, but
                // Windows can miss one while the service or desktop helpers
                // are restarting. Reconcile with WTS twice a second so a
                // stale "locked" value can never strand the controller on
                // the secure-desktop compatibility stream after unlock.
                stopEvent.WaitOne(500);
            }
        }

        private void RefreshActiveSessionState()
        {
            int sessionId = unchecked((int)WTSGetActiveConsoleSessionId());
            bool locked = false;
            bool known = sessionId != -1 && TryQuerySessionLocked(sessionId, out locked);
            lock (sessionStateLock)
            {
                // Do not only refresh when the active session id changes.
                // Lock and unlock transitions normally happen inside the same
                // session, and a missed SessionUnlock event previously left
                // sessionLocked=true indefinitely.
                stateSession = sessionId;
                sessionStateKnown = known;
                sessionLocked = sessionStateKnown && locked;
            }
        }

        private bool UpdateSessionState(SessionChangeDescription changeDescription)
        {
            RefreshActiveSessionState();
            bool helpersNeedRefresh = false;
            bool stateChanged = false;
            lock (sessionStateLock)
            {
                if (changeDescription.SessionId == stateSession)
                {
                    switch (changeDescription.Reason)
                    {
                        case SessionChangeReason.SessionLock:
                            sessionLocked = true;
                            sessionStateKnown = true;
                            helpersNeedRefresh = false;
                            stateChanged = true;
                            break;
                        case SessionChangeReason.SessionUnlock:
                        case SessionChangeReason.SessionLogon:
                            sessionLocked = false;
                            sessionStateKnown = true;
                            helpersNeedRefresh = changeDescription.Reason == SessionChangeReason.SessionLogon;
                            stateChanged = true;
                            break;
                        case SessionChangeReason.SessionLogoff:
                            sessionLocked = true;
                            sessionStateKnown = true;
                            helpersNeedRefresh = true;
                            stateChanged = true;
                            break;
                        default:
                            helpersNeedRefresh = true;
                            break;
                    }
                }
            }
            if (stateChanged)
            {
                WriteLog(
                    "Session " + changeDescription.SessionId + " state changed: " +
                    changeDescription.Reason + ".");
            }
            return helpersNeedRefresh;
        }

        private void PublishSessionState()
        {
            int sessionId;
            bool locked;
            bool known;
            lock (sessionStateLock)
            {
                sessionId = stateSession;
                locked = sessionLocked;
                known = sessionStateKnown;
            }

            lock (sessionStatePublishLock)
            {
                try
                {
                    string directory = Path.Combine(
                        Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
                        "Windows LAN Remote");
                    Directory.CreateDirectory(directory);
                    string statePath = Path.Combine(directory, "session-state.json");
                    string temporaryPath = statePath + ".tmp";
                    long updatedAt = (long)(DateTime.UtcNow - new DateTime(
                        1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalMilliseconds;
                    string json =
                        "{\"version\":1,\"session_id\":" + sessionId +
                        ",\"locked\":" + (locked ? "true" : "false") +
                        ",\"known\":" + (known ? "true" : "false") +
                        ",\"updated_at_ms\":" + updatedAt + "}";
                    File.WriteAllText(temporaryPath, json, new UTF8Encoding(false));
                    if (File.Exists(statePath))
                    {
                        File.Replace(temporaryPath, statePath, null);
                    }
                    else
                    {
                        File.Move(temporaryPath, statePath);
                    }
                }
                catch (Exception ex)
                {
                    WriteLog("Session state publish failed: " + ex.GetType().Name + ": " + ex.Message);
                }
            }
        }

        private static bool TryQuerySessionLocked(int sessionId, out bool locked)
        {
            locked = false;
            IntPtr buffer = IntPtr.Zero;
            int returned = 0;
            try
            {
                if (!WTSQuerySessionInformation(
                    IntPtr.Zero,
                    sessionId,
                    WTS_INFO_CLASS.WTSSessionInfoEx,
                    out buffer,
                    out returned))
                {
                    return false;
                }
                if (buffer == IntPtr.Zero || returned < Marshal.SizeOf(typeof(WTSINFOEX)))
                {
                    return false;
                }
                WTSINFOEX info = (WTSINFOEX)Marshal.PtrToStructure(buffer, typeof(WTSINFOEX));
                if (info.Level != 1)
                {
                    return false;
                }
                locked = info.Data.SessionFlags == 0;
                return true;
            }
            finally
            {
                if (buffer != IntPtr.Zero)
                {
                    WTSFreeMemory(buffer);
                }
            }
        }

        private void EnsureHelpers()
        {
            lock (helperLock)
            {
                int sessionId = unchecked((int)WTSGetActiveConsoleSessionId());
                if (sessionId == -1)
                {
                    StopHelpersUnsafe();
                    return;
                }

                if (
                    secureHelper != null &&
                    !secureHelper.HasExited &&
                    interactiveHelper != null &&
                    !interactiveHelper.HasExited &&
                    helperSession == sessionId)
                {
                    return;
                }

                StopHelpersUnsafe();
                try
                {
                    secureHelper = LaunchHelper(
                        sessionId,
                        @"winsta0\Winlogon",
                        SecureHelperPort,
                        out secureHelperJob);
                    interactiveHelper = LaunchHelper(
                        sessionId,
                        @"winsta0\Default",
                        InteractiveHelperPort,
                        out interactiveHelperJob);
                    helperSession = sessionId;
                    lastError = String.Empty;
                    WriteLog(
                        "Desktop helpers started in session " + sessionId +
                        " (secure " + SecureHelperPort +
                        ", interactive " + InteractiveHelperPort + ").");
                }
                catch
                {
                    StopHelpersUnsafe();
                    throw;
                }
            }
        }

        private Process LaunchHelper(int sessionId, string desktopName, int port, out IntPtr launchedJob)
        {
            launchedJob = IntPtr.Zero;
            string servicePath = Assembly.GetExecutingAssembly().Location;
            string serviceName = Path.GetFileName(servicePath);
            string appName = serviceName.Replace("WindowsLANRemoteService-", "WindowsLANRemote-");
            string appPath = Path.Combine(Path.GetDirectoryName(servicePath), appName);
            string tokenPath = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
                "Windows LAN Remote",
                "service-token.txt");

            if (!File.Exists(appPath) || !File.Exists(tokenPath))
            {
                throw new FileNotFoundException("LAN Remote secure desktop payload is incomplete.");
            }

            Process winlogon = null;
            foreach (Process process in Process.GetProcessesByName("winlogon"))
            {
                try
                {
                    if (process.SessionId == sessionId)
                    {
                        winlogon = process;
                        break;
                    }
                }
                catch
                {
                    process.Dispose();
                }
            }
            if (winlogon == null)
            {
                throw new InvalidOperationException("Winlogon was not found for the active console session.");
            }

            IntPtr sourceToken = IntPtr.Zero;
            IntPtr primaryToken = IntPtr.Zero;
            IntPtr job = IntPtr.Zero;
            PROCESS_INFORMATION processInfo = new PROCESS_INFORMATION();
            try
            {
                const uint tokenRights = TOKEN_ASSIGN_PRIMARY | TOKEN_DUPLICATE | TOKEN_QUERY;
                if (!OpenProcessToken(winlogon.Handle, tokenRights, out sourceToken))
                {
                    throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
                }
                if (!DuplicateTokenEx(
                    sourceToken,
                    MAXIMUM_ALLOWED,
                    IntPtr.Zero,
                    SECURITY_IMPERSONATION_LEVEL.SecurityImpersonation,
                    TOKEN_TYPE.TokenPrimary,
                    out primaryToken))
                {
                    throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
                }

                STARTUPINFO startupInfo = new STARTUPINFO();
                startupInfo.cb = Marshal.SizeOf(typeof(STARTUPINFO));
                startupInfo.lpDesktop = desktopName;
                startupInfo.dwFlags = STARTF_USESHOWWINDOW;
                startupInfo.wShowWindow = 0;

                StringBuilder commandLine = new StringBuilder();
                commandLine.Append('"').Append(appPath).Append('"');
                commandLine.Append(" --secure-helper --secure-port ").Append(port);
                commandLine.Append(" --secure-secret-file \"").Append(tokenPath).Append("\"");

                job = CreateKillOnCloseJob();
                uint creationFlags = CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | CREATE_SUSPENDED;
                if (!CreateProcessAsUser(
                    primaryToken,
                    appPath,
                    commandLine,
                    IntPtr.Zero,
                    IntPtr.Zero,
                    false,
                    creationFlags,
                    IntPtr.Zero,
                    Path.GetDirectoryName(appPath),
                    ref startupInfo,
                    out processInfo))
                {
                    throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
                }

                if (!AssignProcessToJobObject(job, processInfo.hProcess))
                {
                    throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
                }
                if (ResumeThread(processInfo.hThread) == 0xFFFFFFFF)
                {
                    throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
                }

                Process launched = Process.GetProcessById(unchecked((int)processInfo.dwProcessId));
                launchedJob = job;
                job = IntPtr.Zero;
                return launched;
            }
            finally
            {
                if (job != IntPtr.Zero) CloseHandle(job);
                if (processInfo.hThread != IntPtr.Zero) CloseHandle(processInfo.hThread);
                if (processInfo.hProcess != IntPtr.Zero) CloseHandle(processInfo.hProcess);
                if (primaryToken != IntPtr.Zero) CloseHandle(primaryToken);
                if (sourceToken != IntPtr.Zero) CloseHandle(sourceToken);
                winlogon.Dispose();
            }
        }

        private void StopHelpers()
        {
            lock (helperLock)
            {
                StopHelpersUnsafe();
            }
        }

        private void StopHelpersUnsafe()
        {
            helperSession = -1;
            StopHelper(ref secureHelper, ref secureHelperJob);
            StopHelper(ref interactiveHelper, ref interactiveHelperJob);
        }

        private static void StopHelper(ref Process helper, ref IntPtr helperJob)
        {
            Process current = helper;
            helper = null;
            IntPtr job = helperJob;
            helperJob = IntPtr.Zero;
            if (job != IntPtr.Zero) CloseHandle(job);
            if (current == null) return;
            try
            {
                if (!current.HasExited && job == IntPtr.Zero) current.Kill();
                current.WaitForExit(3000);
            }
            catch
            {
            }
            finally
            {
                current.Dispose();
            }
        }

        private static void WriteLog(string message)
        {
            try
            {
                string directory = Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
                    "Windows LAN Remote");
                Directory.CreateDirectory(directory);
                string logPath = Path.Combine(directory, "service.log");
                string backupPath = Path.Combine(directory, "service.previous.log");
                if (File.Exists(logPath) && new FileInfo(logPath).Length >= 2 * 1024 * 1024)
                {
                    if (File.Exists(backupPath)) File.Delete(backupPath);
                    File.Move(logPath, backupPath);
                }
                File.AppendAllText(
                    logPath,
                    "[" + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "] " + message + Environment.NewLine,
                    Encoding.UTF8);
            }
            catch
            {
            }
        }

        private const uint TOKEN_ASSIGN_PRIMARY = 0x0001;
        private const uint TOKEN_DUPLICATE = 0x0002;
        private const uint TOKEN_QUERY = 0x0008;
        private const uint MAXIMUM_ALLOWED = 0x02000000;
        private const uint CREATE_UNICODE_ENVIRONMENT = 0x00000400;
        private const uint CREATE_NO_WINDOW = 0x08000000;
        private const uint CREATE_SUSPENDED = 0x00000004;
        private const int STARTF_USESHOWWINDOW = 0x00000001;
        private const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000;

        private static IntPtr CreateKillOnCloseJob()
        {
            IntPtr job = CreateJobObject(IntPtr.Zero, null);
            if (job == IntPtr.Zero)
            {
                throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
            }
            JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
            limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
            int length = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
            IntPtr data = Marshal.AllocHGlobal(length);
            try
            {
                Marshal.StructureToPtr(limits, data, false);
                if (!SetInformationJobObject(job, 9, data, (uint)length))
                {
                    throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
                }
            }
            catch
            {
                CloseHandle(job);
                throw;
            }
            finally
            {
                Marshal.FreeHGlobal(data);
            }
            return job;
        }

        private enum SECURITY_IMPERSONATION_LEVEL
        {
            SecurityAnonymous,
            SecurityIdentification,
            SecurityImpersonation,
            SecurityDelegation
        }

        private enum TOKEN_TYPE
        {
            TokenPrimary = 1,
            TokenImpersonation
        }

        private enum WTS_INFO_CLASS
        {
            WTSSessionInfoEx = 25
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct WTSINFOEX_LEVEL1
        {
            public int SessionId;
            public int SessionState;
            public int SessionFlags;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 33)]
            public string WinStationName;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 21)]
            public string UserName;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 18)]
            public string DomainName;
            public long LogonTime;
            public long ConnectTime;
            public long DisconnectTime;
            public long LastInputTime;
            public long CurrentTime;
            public int IncomingBytes;
            public int OutgoingBytes;
            public int IncomingFrames;
            public int OutgoingFrames;
            public int IncomingCompressedBytes;
            public int OutgoingCompressedBytes;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct WTSINFOEX
        {
            public int Level;
            public WTSINFOEX_LEVEL1 Data;
        }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        private struct STARTUPINFO
        {
            public int cb;
            public string lpReserved;
            public string lpDesktop;
            public string lpTitle;
            public int dwX;
            public int dwY;
            public int dwXSize;
            public int dwYSize;
            public int dwXCountChars;
            public int dwYCountChars;
            public int dwFillAttribute;
            public int dwFlags;
            public short wShowWindow;
            public short cbReserved2;
            public IntPtr lpReserved2;
            public IntPtr hStdInput;
            public IntPtr hStdOutput;
            public IntPtr hStdError;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct PROCESS_INFORMATION
        {
            public IntPtr hProcess;
            public IntPtr hThread;
            public uint dwProcessId;
            public uint dwThreadId;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_BASIC_LIMIT_INFORMATION
        {
            public long PerProcessUserTimeLimit;
            public long PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize;
            public UIntPtr MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass;
            public uint SchedulingClass;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct IO_COUNTERS
        {
            public ulong ReadOperationCount;
            public ulong WriteOperationCount;
            public ulong OtherOperationCount;
            public ulong ReadTransferCount;
            public ulong WriteTransferCount;
            public ulong OtherTransferCount;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        {
            public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
            public IO_COUNTERS IoInfo;
            public UIntPtr ProcessMemoryLimit;
            public UIntPtr JobMemoryLimit;
            public UIntPtr PeakProcessMemoryUsed;
            public UIntPtr PeakJobMemoryUsed;
        }

        [DllImport("kernel32.dll")]
        private static extern uint WTSGetActiveConsoleSessionId();

        [DllImport("wtsapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern bool WTSQuerySessionInformation(
            IntPtr serverHandle,
            int sessionId,
            WTS_INFO_CLASS infoClass,
            out IntPtr buffer,
            out int bytesReturned);

        [DllImport("wtsapi32.dll")]
        private static extern void WTSFreeMemory(IntPtr buffer);

        [DllImport("advapi32.dll", SetLastError = true)]
        private static extern bool OpenProcessToken(IntPtr processHandle, uint desiredAccess, out IntPtr tokenHandle);

        [DllImport("advapi32.dll", SetLastError = true)]
        private static extern bool DuplicateTokenEx(
            IntPtr existingToken,
            uint desiredAccess,
            IntPtr tokenAttributes,
            SECURITY_IMPERSONATION_LEVEL impersonationLevel,
            TOKEN_TYPE tokenType,
            out IntPtr newToken);

        [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        private static extern bool CreateProcessAsUser(
            IntPtr token,
            string applicationName,
            StringBuilder commandLine,
            IntPtr processAttributes,
            IntPtr threadAttributes,
            bool inheritHandles,
            uint creationFlags,
            IntPtr environment,
            string currentDirectory,
            ref STARTUPINFO startupInfo,
            out PROCESS_INFORMATION processInformation);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool CloseHandle(IntPtr handle);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        private static extern IntPtr CreateJobObject(IntPtr jobAttributes, string name);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool SetInformationJobObject(IntPtr job, int informationClass, IntPtr information, uint informationLength);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool AssignProcessToJobObject(IntPtr job, IntPtr process);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern uint ResumeThread(IntPtr thread);
    }
}
