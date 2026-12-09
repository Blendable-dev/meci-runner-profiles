#!/usr/bin/env python3
"""Records what a job sees on a GitHub-hosted runner image.

Run inside a job on the hosted image. Prints one JSON document: the image,
every command on the job's PATH with the tool that owns it, path-valued
environment variables, folders actions hard-code, and on macOS the Xcode
versions with their simulator runtimes. Only GitHub's public image
contents: nothing here comes from anyone's machine.

    python3 scripts/profile.py > profile.json

Standard library only, so it runs on every hosted image as is.
"""

import json
import os
import platform
import re
import subprocess
import sys

SCHEMA = 1
WINDOWS = os.name == "nt"
MACOS = sys.platform == "darwin"

# Environment variables kept: names that point at tools or folders.
ENV_KEEP = re.compile(
    r"(_HOME(_\d+_[A-Z0-9]+)?|_ROOT|_DIR|_PATH|WEBDRIVER|_INSTALLATION_ROOT)$"
    r"|^(JAVA_HOME_.*|ANDROID_.*|RUNNER_TOOL_CACHE|AGENT_TOOLSDIRECTORY"
    r"|ImageOS|ImageVersion|DOTNET_ROOT|GOROOT_.*|CONDA|VCPKG_.*|SWIFT_PATH)$",
    re.IGNORECASE,
)
# Never kept, whatever the name says.
ENV_DROP = re.compile(r"TOKEN|SECRET|PASSWORD|KEY|CREDENTIAL|^GITHUB_|^RUNNER_TEMP$|^ACTIONS_", re.IGNORECASE)

# Folders actions and tools hard-code, kept where they exist.
FOLDERS = [
    "/opt/hostedtoolcache",
    "/Users/runner/hostedtoolcache",
    "C:\\hostedtoolcache\\windows",
    "/usr/local/lib/android/sdk",
    "/Users/runner/Library/Android/sdk",
    "C:\\Android\\android-sdk",
    "/usr/share/swift",
    "/usr/local/share/vcpkg",
    "C:\\vcpkg",
    "/usr/local/share/chromedriver-linux64",
    "/home/runner/.cargo",
    "/home/runner/.rustup",
    "/Users/runner/.cargo",
    "/Users/runner/.rustup",
    "C:\\Users\\runneradmin\\.cargo",
    "C:\\Users\\runneradmin\\.rustup",
    "/home/runner/.dotnet/tools",
    "/usr/share/dotnet",
    "/Users/runner/.dotnet",
    "C:\\Program Files\\dotnet",
    "/home/linuxbrew/.linuxbrew",
    "/opt/homebrew",
    "/usr/local/Homebrew",
    "C:\\ProgramData\\chocolatey",
    "/opt/pipx",
    "/opt/pipx_bin",
    "C:\\Miniconda",
    "/usr/share/miniconda",
]


def run(cmd):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        return out.stdout if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def image():
    return {
        "os": "windows" if WINDOWS else "macos" if MACOS else "linux",
        "image_os": os.environ.get("ImageOS", ""),
        "image_version": os.environ.get("ImageVersion", ""),
        "arch": platform.machine().lower(),
    }


def dpkg_owners():
    """Linux: path -> package, from dpkg's file lists (no dpkg -S per file)."""
    owners = {}
    info = "/var/lib/dpkg/info"
    if not os.path.isdir(info):
        return owners
    for name in os.listdir(info):
        if not name.endswith(".list"):
            continue
        pkg = name[: -len(".list")].split(":")[0]
        try:
            with open(os.path.join(info, name), encoding="utf-8", errors="replace") as f:
                for line in f:
                    owners.setdefault(line.rstrip("\n"), pkg)
        except OSError:
            pass
    return owners


TOOLCACHE = re.compile(r"hostedtoolcache[/\\](?:windows[/\\])?([^/\\]+)", re.IGNORECASE)
CELLAR = re.compile(r"/Cellar/([^/]+)/")
CASKROOM = re.compile(r"/Caskroom/([^/]+)/")
PROGRAM_FILES = re.compile(r"^[a-z]:\\program files( \(x86\))?\\([^\\]+)", re.IGNORECASE)
PREFIXES = [
    # (prefix, owner): checked in order, after packages and tool caches.
    ("/usr/local/lib/android", "android"),
    ("/users/runner/library/android", "android"),
    ("c:\\android", "android"),
    ("/applications/xcode", "xcode"),
    ("/library/developer/commandlinetools", "xcode-clt"),
    ("/usr/share/dotnet", "dotnet"),
    ("/users/runner/.dotnet", "dotnet"),
    ("/usr/share/swift", "swift"),
    ("/usr/share/miniconda", "miniconda"),
    ("c:\\miniconda", "miniconda"),
    ("/usr/local/share/vcpkg", "vcpkg"),
    ("c:\\vcpkg", "vcpkg"),
    ("/opt/pipx", "pipx"),
    ("/home/runner/.cargo", "rust"),
    ("/users/runner/.cargo", "rust"),
    ("c:\\users\\runneradmin\\.cargo", "rust"),
    ("/home/linuxbrew", "homebrew"),
    ("c:\\programdata\\chocolatey", "choco"),
    ("c:\\strawberry", "strawberry-perl"),
    ("c:\\msys64", "msys2"),
    ("c:\\windows", "system"),
    ("/usr/bin", "system"),
    ("/bin", "system"),
    ("/usr/sbin", "system"),
    ("/sbin", "system"),
]


def owner(path, real, dpkg):
    for p in (path, real):
        if p in dpkg:
            return "apt:" + dpkg[p]
    for p in (real, path):
        m = TOOLCACHE.search(p)
        if m:
            return "toolcache:" + m.group(1).lower()
        m = CELLAR.search(p)
        if m:
            return "brew:" + m.group(1).lower()
        m = CASKROOM.search(p)
        if m:
            return "brew-cask:" + m.group(1).lower()
        m = PROGRAM_FILES.match(p)
        if m:
            return "program-files:" + m.group(2).lower()
    low = real.lower()
    for prefix, name in PREFIXES:
        if low.startswith(prefix):
            return name
    return "folder:" + os.path.dirname(path)


def executable(path):
    if WINDOWS:
        exts = [e.lower() for e in os.environ.get("PATHEXT", ".EXE;.BAT;.CMD").split(";") if e]
        return os.path.isfile(path) and os.path.splitext(path)[1].lower() in exts
    return os.path.isfile(path) and os.access(path, os.X_OK)


def commands():
    dpkg = {} if WINDOWS or MACOS else dpkg_owners()
    seen = {}
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if not folder or not os.path.isdir(folder):
            continue
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            if not executable(path):
                continue
            cmd = os.path.splitext(name)[0].lower() if WINDOWS else name
            if cmd in seen:
                continue  # the first on PATH is what a job runs
            seen[cmd] = owner(path, os.path.realpath(path), dpkg)
    return dict(sorted(seen.items()))


def env():
    out = {}
    for name, value in os.environ.items():
        if ENV_DROP.search(name) or not ENV_KEEP.search(name):
            continue
        if name in ("ImageOS", "ImageVersion"):
            continue  # in `image`
        out[name] = value
    return dict(sorted(out.items()))


def folders():
    return sorted(f for f in FOLDERS if os.path.isdir(f))


def xcode():
    if not MACOS:
        return None
    apps = sorted(
        a for a in os.listdir("/Applications") if a.startswith("Xcode") and a.endswith(".app")
    )
    selected = run(["xcode-select", "-p"]).strip()
    runtimes = []
    try:
        data = json.loads(run(["xcrun", "simctl", "list", "-j", "runtimes"]) or "{}")
        for r in data.get("runtimes", []):
            if r.get("isAvailable"):
                runtimes.append({"platform": r.get("platform", ""), "version": r.get("version", "")})
    except ValueError:
        pass
    devices = {}
    try:
        data = json.loads(run(["xcrun", "simctl", "list", "-j", "devices", "available"]) or "{}")
        for runtime, ds in data.get("devices", {}).items():
            if ds:
                devices[runtime] = len(ds)
    except ValueError:
        pass
    return {
        "apps": apps,
        "selected": selected,
        "runtimes": sorted(runtimes, key=lambda r: (r["platform"], r["version"])),
        "devices": dict(sorted(devices.items())),
    }


def main():
    profile = {
        "schema": SCHEMA,
        "image": image(),
        "commands": commands(),
        "env": env(),
        "folders": folders(),
    }
    x = xcode()
    if x is not None:
        profile["xcode"] = x
    json.dump(profile, sys.stdout, indent=1, sort_keys=False)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
