#!/usr/bin/env python3
"""Build a Windows x64 portable archive on a Mac or Windows with a .NET SDK."""
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "build" / "windows-base"
NATIVE_COMPONENTS = (
    "WindowsLANRemoteVideo.dll", "WindowsLANRemoteVideoEncoder.exe",
    "Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll",
)


def inputs():
    CACHE.mkdir(parents=True, exist_ok=True)
    artifacts = []
    for line in (ROOT / "packaging/windows-portable-inputs.txt").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        digest, url = line.split()
        path = CACHE / url.rsplit("/", 1)[1]
        if not path.exists():
            with tempfile.TemporaryDirectory(dir=CACHE) as temp:
                download = Path(temp) / path.name
                subprocess.run(["curl", "--fail", "--location", "--retry", "2", "-o", str(download), url], check=True)
                if hashlib.sha256(download.read_bytes()).hexdigest() != digest:
                    raise ValueError(f"Download checksum mismatch: {path.name}")
                download.replace(path)
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Cached input checksum mismatch: {path}")
        artifacts.append(path)
    return artifacts


def csharp_compiler():
    dotnet = os.environ.get("DOTNET") or shutil.which("dotnet")
    if not dotnet:
        raise SystemExit("Install a .NET SDK or set DOTNET to its dotnet executable.")
    sdks = subprocess.check_output([dotnet, "--list-sdks"], text=True).splitlines()
    for line in reversed(sdks):
        match = re.fullmatch(r"(\S+) \[(.+)\]", line)
        if match:
            compiler = Path(match[2]) / match[1] / "Roslyn/bincore/csc.dll"
            if compiler.is_file():
                return [dotnet, str(compiler)]
    raise SystemExit("No SDK with the Roslyn C# compiler was found.")


def build():
    compiler = csharp_compiler()
    # The released native codec is valid only for these matching source files.
    subprocess.run(["git", "diff", "--exit-code", "--quiet", "v1.3.0", "--", "native"], cwd=ROOT, check=True)
    source = ROOT / "lan_remote.py"
    version = re.search(r'^APP_VERSION = "([^"]+)"$', source.read_text(encoding="utf-8"), re.M)[1]
    artifacts = inputs()
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=CACHE) as temp:
        stage = Path(temp)
        app = stage / "LAN Remote"
        runtime = app / "runtime"
        runtime.mkdir(parents=True)
        for path in artifacts:
            with ZipFile(path) as archive:
                if path.suffix == ".whl":
                    archive.extractall(runtime / "Lib/site-packages")
                elif path.suffix == ".nupkg":
                    archive.extractall(stage / "reference")
                elif path.name.startswith("python-"):
                    archive.extractall(runtime)
                else:
                    for name in NATIVE_COMPONENTS:
                        archive.extract(name, app)
                    # dxcam's NumPy extension links the OpenMP runtime. Load it
                    # from the application directory beside pythonw.exe.
                    (runtime / "VCOMP140.DLL").write_bytes(archive.read("_internal/VCOMP140.DLL"))
        (runtime / "python313._pth").write_bytes(b"python313.zip\r\n.\r\nLib/site-packages\r\n..\r\n")
        for name in ("lan_remote.py", "windows_abi.py", "web/index.html", "assets/lan-remote-icon.png", "assets/lan-remote-icon.ico"):
            dest = app / name
            dest.parent.mkdir(exist_ok=True)
            shutil.copyfile(ROOT / name, dest)
        refs = stage / "reference/build/.NETFramework/v4.8"
        options = [
            *compiler, "/nologo", "/noconfig", "/nostdlib+", "/deterministic+", "/optimize+", "/platform:x64",
            *[f"/reference:{refs / name}.dll" for name in (
                "mscorlib", "System", "System.Core", "System.Drawing", "System.Windows.Forms", "System.Web", "System.Web.Extensions",
            )],
        ]
        gui_options = [*options, "/target:winexe", f"/win32icon:{app / 'assets/lan-remote-icon.ico'}"]
        subprocess.run([
            *gui_options, f"/out:{app / 'WindowsLANRemoteControlHost.exe'}",
            *[f"/reference:{app / name}" for name in NATIVE_COMPONENTS if name.startswith("Microsoft.")],
            str(ROOT / "packaging/ControlWindowHost.cs"),
        ], check=True)
        subprocess.run([
            *gui_options, f"/out:{app / 'LAN Remote.exe'}", str(ROOT / "packaging/PortableLauncher.cs"),
        ], check=True)
        # Retain the compiled host tests under build/ for execution on a Windows desktop.
        subprocess.run([
            *options, "/target:exe", f"/out:{CACHE / 'ControlWindowHostTests.exe'}",
            str(ROOT / "tests/ControlWindowHostTests.cs"),
        ], check=True)
        archive_name = f"LANRemote-{version}-Windows-x64-portable.zip"
        staged_zip = stage / archive_name
        with ZipFile(staged_zip, "w", compression=ZIP_DEFLATED, compresslevel=6) as archive:
            for path in sorted(app.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(stage))
        with ZipFile(staged_zip) as archive:
            if archive.testzip() is not None:
                raise RuntimeError("Portable archive failed the CRC check.")
        staged_zip.replace(dist / archive_name)
        print(dist / archive_name)


if __name__ == "__main__":
    build()
