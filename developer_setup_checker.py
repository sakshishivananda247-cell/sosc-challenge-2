#!/usr/bin/env python3
"""Developer Setup Checker.

Checks whether six common development tools are installed, shows their
versions, explains why each tool is useful, and prints a copyable report.
Uses only Python's standard library.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

COMMAND_TIMEOUT_SECONDS = 10


@dataclass(frozen=True)
class Tool:
    name: str
    why_needed: str
    install_url: str
    checker: Callable[[], Tuple[bool, str, str]]


@dataclass(frozen=True)
class Result:
    tool: Tool
    installed: bool
    version: str
    note: str


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def get_version(executable: str, args: Sequence[str], prefix: str = "") -> Tuple[str, str]:
    """Run a version command and return (version, note).

    The returned version is "Unknown" when the command cannot be read. In that
    case, the note explains what went wrong.
    """
    try:
        completed = subprocess.run(
            [executable, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=COMMAND_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return "Unknown", f"Version check timed out after {COMMAND_TIMEOUT_SECONDS} seconds."
    except OSError as error:
        return "Unknown", f"Could not run the version check: {error}"

    if completed.returncode != 0:
        return "Unknown", f"Version command exited with code {completed.returncode}."

    # Some tools print their version to stdout, others to stderr.
    parts = [part.strip() for part in (completed.stdout, completed.stderr) if part and part.strip()]
    output = "\n".join(parts)
    if not output:
        return "Unknown", "The version command did not return any output."

    first_line = output.splitlines()[0].strip()
    if prefix and first_line.lower().startswith(prefix.lower()):
        first_line = first_line[len(prefix):].strip()
    if not first_line:
        return "Unknown", "The version command returned an unexpected result."

    return first_line, ""


def join_notes(*notes: str) -> str:
    """Combine non-empty notes into one sentence-friendly string."""
    return " ".join(note.strip() for note in notes if note and note.strip())


# ---------------------------------------------------------------------------
# Individual tool checks
# Each checker returns (installed, version, note).
# ---------------------------------------------------------------------------


def check_python() -> Tuple[bool, str, str]:
    # If this script is running, Python is installed.
    return True, platform.python_version(), "Using the Python interpreter that is running this script."


def check_node() -> Tuple[bool, str, str]:
    executable = shutil.which("node")
    if not executable:
        return False, "", ""
    version, note = get_version(executable, ["--version"])
    return True, version, note


def check_git() -> Tuple[bool, str, str]:
    executable = shutil.which("git")
    if not executable:
        return False, "", ""
    version, note = get_version(executable, ["--version"], prefix="git version ")
    return True, version, note


def check_java_jdk() -> Tuple[bool, str, str]:
    # Check javac (JDK compiler) and java (Java runtime) separately so the
    # result can explain which parts are available.
    java = shutil.which("java")
    javac = shutil.which("javac")

    if not javac and not java:
        return False, "", ""

    if not javac:
        return (
            False,
            "",
            "JDK compiler (javac): Not found. Java runtime (java): Available. "
            "You can run Java programs, but you need a JDK to compile them.",
        )

    version, version_note = get_version(javac, ["-version"], prefix="javac ")
    if version == "Unknown":
        jdk_detail = "JDK compiler (javac): Available, but its version could not be read."
    else:
        jdk_detail = f"JDK compiler (javac): Available (version {version})."

    if java:
        runtime_detail = "Java runtime (java): Available. You can compile and run Java programs."
    else:
        runtime_detail = (
            "Java runtime (java): Not found. You can compile Java programs, "
            "but not run them until the java command is available."
        )

    return True, version, join_notes(jdk_detail, runtime_detail, version_note)


def read_gcc_version(executable: str) -> Tuple[str, str]:
    """Run a GCC-family compiler and extract its version number."""
    version_line, note = get_version(executable, ["--version"])
    if version_line == "Unknown":
        return version_line, note

    # Example lines:
    #   gcc (MinGW.org GCC-6.3.0-1) 6.3.0
    #   gcc (Ubuntu 13.3.0-6ubuntu2~24.04) 13.3.0
    #   Apple clang version 16.0.0 (clang-1600.0.26.6)
    match = re.search(r"\d+\.\d+(?:\.\d+)?", version_line)
    version = match.group(0) if match else version_line
    return version, note


def compiler_detail(label: str, command: str, version: Optional[str]) -> str:
    """Describe whether one compiler was found and which version it reported."""
    if version is None:
        return f"{label} ({command}): Not found."
    if version == "Unknown":
        return f"{label} ({command}): Available, but its version could not be read."
    return f"{label} ({command}): Available (version {version})."


def check_gcc() -> Tuple[bool, str, str]:
    # gcc compiles C, while g++ compiles C++. Check both so the result can
    # explain which languages are available.
    gcc = shutil.which("gcc")
    gpp = shutil.which("g++")

    if not gcc and not gpp:
        return False, "", ""

    c_version: Optional[str] = None
    cpp_version: Optional[str] = None
    version_parts: List[str] = []
    notes: List[str] = []

    if gcc:
        c_version, c_note = read_gcc_version(gcc)
        if c_note:
            notes.append(c_note)
        if c_version == "Unknown":
            version_parts.append("gcc (version unknown)")
        else:
            version_parts.append(f"gcc {c_version}")

    if gpp:
        cpp_version, cpp_note = read_gcc_version(gpp)
        if cpp_note:
            notes.append(cpp_note)
        if cpp_version == "Unknown":
            version_parts.append("g++ (version unknown)")
        else:
            version_parts.append(f"g++ {cpp_version}")

    details = [
        compiler_detail("C compiler", "gcc", c_version),
        compiler_detail("C++ compiler", "g++", cpp_version),
    ]
    if c_version is not None and cpp_version is not None:
        details.append("C and C++ compilation are both available.")
    elif c_version is not None:
        details.append("C compilation is available, but C++ compilation is not.")
    else:
        details.append("C++ compilation is available, but C compilation is not.")

    version = ", ".join(version_parts)
    return True, version, join_notes(*details, *notes)


def find_vscode_outside_path() -> Optional[str]:
    """Look in common install locations when the `code` command is not on PATH."""
    home = Path.home()

    if sys.platform.startswith("win"):
        candidates = []
        for env_name, subfolder in (
            ("LOCALAPPDATA", Path("Programs") / "Microsoft VS Code"),
            ("PROGRAMFILES", Path("Microsoft VS Code")),
            ("PROGRAMFILES(X86)", Path("Microsoft VS Code")),
        ):
            base = os.environ.get(env_name)
            if base:
                candidates.append(Path(base) / subfolder / "bin" / "code.cmd")
    elif sys.platform == "darwin":
        candidates = [
            Path("/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"),
            home / "Applications/Visual Studio Code.app/Contents/Resources/app/bin/code",
        ]
    else:
        candidates = [
            Path("/usr/bin/code"),
            Path("/usr/share/code/bin/code"),
            Path("/snap/bin/code"),
            Path("/var/lib/flatpak/exports/bin/com.visualstudio.code"),
        ]

    for candidate in candidates:
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return None


def check_vscode() -> Tuple[bool, str, str]:
    executable = shutil.which("code")
    note = ""

    if not executable:
        executable = find_vscode_outside_path()
        if not executable:
            return False, "", ""
        note = "Found outside PATH; the 'code' command may not be available in a terminal."

    version, version_note = get_version(executable, ["--version"])
    return True, version, join_notes(note, version_note)


# ---------------------------------------------------------------------------
# Tool definitions (order here is the order shown to the user)
# ---------------------------------------------------------------------------

TOOLS: List[Tool] = [
    Tool(
        name="Python",
        why_needed="Runs Python programs and installs the packages that Python projects use.",
        install_url="https://www.python.org/downloads/",
        checker=check_python,
    ),
    Tool(
        name="Node.js",
        why_needed="Runs JavaScript tools and development servers used by many web projects.",
        install_url="https://nodejs.org/en/download",
        checker=check_node,
    ),
    Tool(
        name="Git",
        why_needed="Tracks changes in your code and lets you collaborate through services like GitHub.",
        install_url="https://git-scm.com/downloads",
        checker=check_git,
    ),
    Tool(
        name="Java (JDK)",
        why_needed="Provides the Java compiler (javac) and runtime needed to build and run Java programs.",
        install_url="https://www.oracle.com/java/technologies/downloads/",
        checker=check_java_jdk,
    ),
    Tool(
        name="GCC",
        why_needed="Compiles C and C++ code; gcc compiles C and g++ compiles C++.",
        install_url="https://gcc.gnu.org/install/",
        checker=check_gcc,
    ),
    Tool(
        name="VS Code",
        why_needed="A popular code editor for writing, running, and debugging code.",
        install_url="https://code.visualstudio.com/Download",
        checker=check_vscode,
    ),
]


# ---------------------------------------------------------------------------
# Running checks and displaying results
# ---------------------------------------------------------------------------


def run_checks() -> List[Result]:
    results: List[Result] = []
    for tool in TOOLS:
        try:
            installed, version, note = tool.checker()
        except Exception as error:  # Keep one unexpected failure from stopping the report.
            installed, version, note = False, "", f"Unexpected error while checking this tool: {error}"
        results.append(Result(tool=tool, installed=installed, version=version, note=note))
    return results


def print_results(results: Sequence[Result]) -> None:
    print("\nDeveloper Setup Checker")
    print("=" * 72)

    for result in results:
        status = "Installed" if result.installed else "Not Installed"
        version = result.version if result.installed else "Not detected"

        print(f"\n{result.tool.name}: {status}")
        print(f"  Version: {version}")
        if result.note:
            print(f"  Note: {result.note}")
        print(f"  Why it's needed: {result.tool.why_needed}")
        if not result.installed:
            print(f"  Install from: {result.tool.install_url}")


def build_report(results: Sequence[Result]) -> str:
    installed_count = sum(result.installed for result in results)
    missing = [result for result in results if not result.installed]

    lines = [
        "Developer Setup Report",
        f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        "",
        f"{'Tool':<12} {'Status':<15} Version",
        f"{'-' * 12} {'-' * 15} {'-' * 20}",
    ]

    for result in results:
        status = "Installed" if result.installed else "Not Installed"
        version = result.version if result.installed else "-"
        lines.append(f"{result.tool.name:<12} {status:<15} {version}")

    lines.extend(["", f"Summary: {installed_count} of {len(results)} tools installed."])

    noted = [result for result in results if result.note]
    if noted:
        lines.extend(["", "Notes:"])
        for result in noted:
            lines.append(f"- {result.tool.name}: {result.note}")

    if missing:
        lines.extend(["", "Installation links for missing tools:"])
        for result in missing:
            lines.append(f"- {result.tool.name}: {result.tool.install_url}")
    else:
        lines.extend(["", "All six tools are installed. You are ready to go!"])

    return "\n".join(lines)


def main() -> None:
    results = run_checks()
    print_results(results)

    report = build_report(results)
    print("\n" + "=" * 72)
    print("Copyable report (select and copy the text between the lines)")
    print("=" * 72)
    print(report)
    print("=" * 72)


if __name__ == "__main__":
    main()
