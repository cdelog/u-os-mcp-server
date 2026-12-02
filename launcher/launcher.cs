// SPDX-FileCopyrightText: 2026 Christopher Deloglos
//
// SPDX-License-Identifier: MIT
//
// Launcher shim for the u-OS MCP Server standalone bundle.
//
// Why this exists: an MCP client config should need one path and no arguments.
// Pointing a client straight at python.exe requires passing the script as an
// argument, and pointing it at run.bat fails on clients that refuse to spawn
// .bat/.cmd without a shell. This is a real executable, so any client can
// launch it, and it resolves the interpreter and script relative to its OWN
// location, so the bundle folder stays movable.
//
// Deliberately NOT using pip/uv console-script entry points: those trampolines
// embed an absolute path to the interpreter at install time, which breaks the
// moment the bundle is zipped up and extracted somewhere else.
//
// Built by build.ps1 with the in-box .NET Framework csc.exe, so no toolchain
// needs installing. Target must be a console exe: a winexe has no stdio, and
// stdio is the MCP transport.

using System;
using System.Diagnostics;
using System.IO;
using System.Text;

internal static class Launcher
{
    private const string ServerScript = "uos_mcp_server.py";
    private const string RelativeInterpreter = @"python\python.exe";

    // Matches cmd.exe's "command not found" code, which is a reasonable signal
    // for "this bundle is not intact".
    private const int ExitBundleBroken = 9009;

    private static int Main(string[] args)
    {
        string baseDir = GetBaseDirectory();
        string interpreter = Path.Combine(baseDir, RelativeInterpreter);
        string script = Path.Combine(baseDir, ServerScript);

        if (!File.Exists(interpreter))
        {
            Console.Error.WriteLine(
                "uos-mcp-server: bundled interpreter not found at " + interpreter);
            Console.Error.WriteLine(
                "The bundle is incomplete. Re-extract the release zip, keeping the "
                + "python\\ folder next to this executable.");
            return ExitBundleBroken;
        }

        if (!File.Exists(script))
        {
            Console.Error.WriteLine("uos-mcp-server: " + ServerScript + " not found in " + baseDir);
            Console.Error.WriteLine(
                "The bundle is incomplete. Re-extract the release zip.");
            return ExitBundleBroken;
        }

        ProcessStartInfo psi = new ProcessStartInfo();
        psi.FileName = interpreter;
        psi.Arguments = BuildArguments(script, args);

        // UseShellExecute=false with no redirection means the child inherits our
        // stdin/stdout/stderr handles. The JSON-RPC stream therefore flows
        // directly between the client and Python with nothing copying or
        // buffering it in between.
        psi.UseShellExecute = false;

        // Ctrl+C reaches the whole console process group, so Python gets it too.
        // Suppress it here so the shim does not exit first and orphan the child.
        Console.CancelKeyPress += delegate(object sender, ConsoleCancelEventArgs e)
        {
            e.Cancel = true;
        };

        try
        {
            using (Process child = Process.Start(psi))
            {
                child.WaitForExit();
                return child.ExitCode;
            }
        }
        catch (Exception ex)
        {
            Console.Error.WriteLine(
                "uos-mcp-server: failed to start the bundled interpreter: " + ex.Message);
            return 1;
        }
    }

    /// <summary>
    /// Directory containing this executable. Uses the real module path rather
    /// than the working directory, which the calling client controls.
    /// </summary>
    private static string GetBaseDirectory()
    {
        try
        {
            using (Process self = Process.GetCurrentProcess())
            {
                string path = self.MainModule.FileName;
                if (!string.IsNullOrEmpty(path))
                {
                    return Path.GetDirectoryName(path);
                }
            }
        }
        catch (Exception)
        {
            // Fall through to the AppDomain base directory.
        }

        return AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
    }

    private static string BuildArguments(string script, string[] args)
    {
        StringBuilder sb = new StringBuilder();

        // -E  ignore PYTHON* environment variables
        // -s  skip the per-user site-packages directory
        //     Together these stop a Python installation already on the host from
        //     leaking PYTHONHOME/PYTHONPATH into this bundled runtime. Neither
        //     affects the UOS_* variables the server reads from the environment.
        // -u  unbuffered stdio, because MCP speaks JSON-RPC over pipes
        sb.Append("-E -s -u ");
        sb.Append(Quote(script));

        foreach (string arg in args)
        {
            sb.Append(' ');
            sb.Append(Quote(arg));
        }

        return sb.ToString();
    }

    /// <summary>
    /// Quotes a single argument per the Windows command-line parsing rules that
    /// CommandLineToArgvW implements.
    /// </summary>
    private static string Quote(string value)
    {
        if (!string.IsNullOrEmpty(value)
            && value.IndexOfAny(new char[] { ' ', '\t', '"' }) < 0)
        {
            return value;
        }

        StringBuilder sb = new StringBuilder();
        sb.Append('"');

        int i = 0;
        while (i < value.Length)
        {
            int backslashes = 0;
            while (i < value.Length && value[i] == '\\')
            {
                backslashes++;
                i++;
            }

            if (i == value.Length)
            {
                // Trailing backslashes must be doubled so they do not escape the
                // closing quote.
                sb.Append('\\', backslashes * 2);
                break;
            }

            if (value[i] == '"')
            {
                sb.Append('\\', (backslashes * 2) + 1);
                sb.Append('"');
            }
            else
            {
                sb.Append('\\', backslashes);
                sb.Append(value[i]);
            }

            i++;
        }

        sb.Append('"');
        return sb.ToString();
    }
}
