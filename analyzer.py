#!/usr/bin/env python3
"""Repository analysis for Open Source Setup Checker.

This module:
1. Validates a public GitHub repository URL.
2. Reads repository information from the public GitHub API.
3. Reads project files to find languages, technologies, and dependencies.
4. Checks local development tools (reusing developer_setup_checker.py).
5. Builds beginner-friendly setup steps and run commands.

It never downloads or executes code from the repository being analyzed.
"""

from __future__ import annotations

import configparser
import json
import re
import shutil
import subprocess
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import developer_setup_checker as local_checker

GITHUB_API = "https://api.github.com"
GITHUB_WEB = "https://github.com"
RAW_GITHUB = "https://raw.githubusercontent.com"
REQUEST_TIMEOUT_SECONDS = 15
MAX_MANIFEST_BYTES = 400_000
IS_WINDOWS = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"


class AnalyzerError(Exception):
    """An error with a friendly message that can be shown in the web page."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------------------
# GitHub URL and network helpers
# ---------------------------------------------------------------------------

OWNER_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
REPO_PATTERN = re.compile(r"^[A-Za-z0-9._-]+$")


def parse_github_url(url: str) -> tuple[str, str]:
    """Return (owner, repository) for a public GitHub repository URL."""
    text = url.strip()
    if not text:
        raise AnalyzerError("Please enter a GitHub repository URL.")

    if "://" not in text:
        lowered = text.lower()
        if lowered.startswith("github.com/") or lowered.startswith("www.github.com/"):
            text = "https://" + text

    try:
        parts = urllib.parse.urlsplit(text)
        _ = parts.port  # Can raise ValueError for an invalid port.
    except ValueError:
        raise AnalyzerError("That does not look like a valid GitHub URL.")

    if parts.scheme.lower() not in ("http", "https"):
        raise AnalyzerError("Please enter a full GitHub URL starting with https://github.com/.")

    host = (parts.hostname or "").lower()
    if host not in ("github.com", "www.github.com"):
        raise AnalyzerError("Please enter a GitHub repository URL from github.com.")

    if parts.username or parts.password:
        raise AnalyzerError("Please use a normal GitHub repository URL without a username or password.")

    path_parts = [part for part in parts.path.split("/") if part]
    if len(path_parts) != 2:
        raise AnalyzerError(
            "Please use the repository's main URL, like https://github.com/owner/repository."
        )

    owner, repo = path_parts
    if repo.lower().endswith(".git"):
        repo = repo[:-4]

    if not OWNER_PATTERN.match(owner) or not REPO_PATTERN.match(repo) or repo in (".", ".."):
        raise AnalyzerError("The owner or repository name in that GitHub URL does not look valid.")

    return owner, repo


def _api_headers() -> dict[str, str]:
    return {
        "Accept": "application/vnd.github+json",
        "User-Agent": "OpenSourceSetupChecker/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _github_api_get_json(url: str) -> Any:
    request = urllib.request.Request(url, headers=_api_headers())
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            raw = response.read()
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise AnalyzerError(
                "Repository not found. Check the URL and make sure the repository is public.",
                404,
            )
        if error.code == 403 and error.headers.get("X-RateLimit-Remaining") == "0":
            raise AnalyzerError(
                "GitHub's public API rate limit has been reached for this computer "
                "(60 requests per hour). Please wait a while and try again.",
                429,
            )
        if error.code in (403, 429):
            raise AnalyzerError(
                "GitHub is not accepting more requests from this computer right now. "
                "The repository may be private or the public rate limit may be reached. "
                "Please try again later.",
                429,
            )
        if error.code == 409:
            raise AnalyzerError("This repository is empty, so there is nothing to analyze yet.", 422)
        raise AnalyzerError(
            f"GitHub returned an error (HTTP {error.code}). Please try again later.",
            502,
        )
    except (urllib.error.URLError, TimeoutError, OSError):
        raise AnalyzerError(
            "Could not connect to GitHub. Check your internet connection and try again.",
            502,
        )

    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise AnalyzerError("GitHub returned an unexpected response. Please try again later.", 502)


def fetch_raw_text(owner: str, repo: str, branch: str, path: str) -> str | None:
    """Read a small text file from raw.githubusercontent.com. Never runs it."""
    encoded_branch = urllib.parse.quote(branch, safe="")
    encoded_path = urllib.parse.quote(path, safe="/")
    url = f"{RAW_GITHUB}/{owner}/{repo}/{encoded_branch}/{encoded_path}"
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "OpenSourceSetupChecker/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            data = response.read(MAX_MANIFEST_BYTES + 1)
    except (urllib.error.URLError, TimeoutError, OSError):
        return None

    if len(data) > MAX_MANIFEST_BYTES:
        return None
    return data.decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------


def add_unique(items: list[str], value: str) -> None:
    if value and value not in items:
        items.append(value)


def local_tag(tag: str) -> str:
    """Return an XML tag name without its namespace."""
    return tag.rsplit("}", 1)[-1]


def xml_child_text(element: ET.Element, name: str) -> str:
    for child in element:
        if local_tag(child.tag) == name:
            return (child.text or "").strip()
    return ""


def toml_version(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("version", "git", "path"):
            if key in value:
                return str(value[key])
    return ""


# ---------------------------------------------------------------------------
# Dependency and manifest parsers
# ---------------------------------------------------------------------------


def parse_requirement_text(text: str, source: str, group: str = "runtime") -> list[dict[str, str]]:
    """Parse requirements.txt-style lines without installing anything."""
    dependencies: list[dict[str, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("-"):
            continue
        line = re.split(r"\s+#", line, maxsplit=1)[0].strip()
        if not line:
            continue

        if " @ " in line:
            name, rest = line.split(" @ ", 1)
            name = name.strip()
            requirement = "@ " + rest.strip()
        else:
            match = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]+\])?\s*(.*)$", line)
            if not match:
                continue
            name = match.group(1) + (match.group(2) or "")
            requirement = match.group(3).strip()

        dependencies.append(
            {
                "name": name,
                "requirement": requirement or "latest",
                "source": source,
                "group": group,
            }
        )
    return dependencies


def _package_base_name(name: str) -> str:
    """Return a dependency name without extras."""
    return name.split("[", 1)[0].strip().lower()


def _collect_group_entries(
    entries: Any, source: str, group_label: str
) -> tuple[list[dict[str, str]], list[str]]:
    """Read a list of requirement strings and return (dependency rows, base names)."""
    dependencies: list[dict[str, str]] = []
    names: list[str] = []
    if not isinstance(entries, list):
        return dependencies, names
    for raw in entries:
        if not isinstance(raw, str):
            continue
        parsed = parse_requirement_text(raw, source, group_label)
        dependencies.extend(parsed)
        names.extend(_package_base_name(dep["name"]) for dep in parsed)
    return dependencies, names


def parse_pyproject_toml(text: str, source: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "dependencies": [],
        "scripts": {},
        "installable": False,
        "warning": "",
        "project_name": "",
        "classifiers": [],
        "build_backend": "",
        "pytest_configured": False,
        "optional_groups": {},
        "dependency_groups": {},
        "requires_python": "",
        "tool_uv": False,
        "uv_workspace_members": [],
        "uv_default_groups": [],
        "fastapi_entrypoint": "",
    }
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        result["warning"] = f"Could not read {source}; Python dependencies may be incomplete."
        return result

    project = data.get("project")
    if isinstance(project, dict):
        result["installable"] = True
        name = project.get("name")
        if isinstance(name, str):
            result["project_name"] = name.strip()
        classifiers = project.get("classifiers")
        if isinstance(classifiers, list):
            result["classifiers"] = [item for item in classifiers if isinstance(item, str)]
        requires_python = project.get("requires-python")
        if isinstance(requires_python, str):
            result["requires_python"] = requires_python.strip()

        for raw in project.get("dependencies", []) or []:
            if isinstance(raw, str):
                result["dependencies"].extend(parse_requirement_text(raw, source, "runtime"))

        optional = project.get("optional-dependencies")
        if isinstance(optional, dict):
            for group_name, entries in optional.items():
                deps, names = _collect_group_entries(entries, source, f"optional: {group_name}")
                result["dependencies"].extend(deps)
                result["optional_groups"][str(group_name)] = names

        scripts = project.get("scripts")
        if isinstance(scripts, dict):
            result["scripts"] = {str(name): str(target) for name, target in scripts.items()}

    raw_groups = data.get("dependency-groups")
    if isinstance(raw_groups, dict):
        for group_name, entries in raw_groups.items():
            deps, names = _collect_group_entries(entries, source, f"group: {group_name}")
            result["dependencies"].extend(deps)
            result["dependency_groups"][str(group_name)] = names

    build_system = data.get("build-system")
    if isinstance(build_system, dict):
        result["installable"] = True
        backend = build_system.get("build-backend")
        if isinstance(backend, str):
            result["build_backend"] = backend.strip()
        for raw in build_system.get("requires", []) or []:
            if isinstance(raw, str):
                result["dependencies"].extend(parse_requirement_text(raw, source, "build"))

    tool = data.get("tool")
    poetry = tool.get("poetry") if isinstance(tool, dict) else None
    if isinstance(poetry, dict):
        result["installable"] = True
        if not result["project_name"]:
            poetry_name = poetry.get("name")
            if isinstance(poetry_name, str):
                result["project_name"] = poetry_name.strip()
        poetry_classifiers = poetry.get("classifiers")
        if isinstance(poetry_classifiers, list):
            result["classifiers"].extend(
                item for item in poetry_classifiers if isinstance(item, str)
            )
        poetry_scripts = poetry.get("scripts")
        if isinstance(poetry_scripts, dict):
            for script_name, target in poetry_scripts.items():
                if isinstance(target, str):
                    result["scripts"].setdefault(str(script_name), target)
                elif isinstance(target, dict) and isinstance(target.get("reference"), str):
                    result["scripts"].setdefault(str(script_name), target["reference"])
        if not result["build_backend"]:
            result["build_backend"] = "poetry.core.masonry.api"

        poetry_deps = poetry.get("dependencies")
        if isinstance(poetry_deps, dict):
            for name, value in poetry_deps.items():
                if str(name).lower() == "python":
                    if not result["requires_python"]:
                        result["requires_python"] = toml_version(value)
                    continue
                result["dependencies"].append(
                    {
                        "name": str(name),
                        "requirement": toml_version(value) or "latest",
                        "source": source,
                        "group": "runtime",
                    }
                )

        groups = poetry.get("group")
        if isinstance(groups, dict):
            for group_name, group_data in groups.items():
                if not isinstance(group_data, dict):
                    continue
                group_deps = group_data.get("dependencies")
                if isinstance(group_deps, dict):
                    for name, value in group_deps.items():
                        result["dependencies"].append(
                            {
                                "name": str(name),
                                "requirement": toml_version(value) or "latest",
                                "source": source,
                                "group": str(group_name),
                            }
                        )

    if isinstance(tool, dict):
        uv_config = tool.get("uv")
        if isinstance(uv_config, dict):
            result["tool_uv"] = True
            uv_workspace = uv_config.get("workspace")
            if isinstance(uv_workspace, dict):
                members = uv_workspace.get("members")
                if isinstance(members, list):
                    result["uv_workspace_members"] = [
                        item for item in members if isinstance(item, str)
                    ]
            default_groups = uv_config.get("default-groups")
            if isinstance(default_groups, list):
                result["uv_default_groups"] = [
                    str(item) for item in default_groups if isinstance(item, (str, int))
                ]
            elif default_groups == "all":
                result["uv_default_groups"] = ["all"]

        fastapi_config = tool.get("fastapi")
        if isinstance(fastapi_config, dict):
            entrypoint = fastapi_config.get("entrypoint")
            if isinstance(entrypoint, str):
                result["fastapi_entrypoint"] = entrypoint.strip()

        if isinstance(tool.get("pytest"), dict):
            result["pytest_configured"] = True

    return result


def parse_pipfile(text: str, source: str) -> dict[str, Any]:
    result: dict[str, Any] = {"dependencies": [], "warning": ""}
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        result["warning"] = f"Could not read {source}; Python dependencies may be incomplete."
        return result

    for section, group in (("packages", "runtime"), ("dev-packages", "development")):
        entries = data.get(section)
        if isinstance(entries, dict):
            for name, value in entries.items():
                result["dependencies"].append(
                    {
                        "name": str(name),
                        "requirement": toml_version(value) or "*",
                        "source": source,
                        "group": group,
                    }
                )
    return result


def parse_setup_py(text: str, source: str) -> dict[str, Any]:
    result: dict[str, Any] = {"dependencies": [], "warning": "", "name": "", "scripts": {}}
    match = re.search(r"install_requires\s*=\s*\[(.*?)\]", text, re.DOTALL)
    if match:
        for raw in re.findall(r"['\"]([^'\"]+)['\"]", match.group(1)):
            result["dependencies"].extend(parse_requirement_text(raw, source, "runtime"))
    name_match = re.search(r"\bname\s*=\s*['\"]([^'\"]+)['\"]", text)
    if name_match:
        result["name"] = name_match.group(1).strip()
    for block in re.finditer(r"console_scripts\s*[\"']?\s*[:=]\s*\[(.*?)\]", text, re.DOTALL):
        for entry in re.findall(r"['\"]([^'\"]+)['\"]", block.group(1)):
            if "=" in entry:
                script_name, target = entry.split("=", 1)
                if script_name.strip():
                    result["scripts"][script_name.strip()] = target.strip()
    return result


def parse_setup_cfg(text: str, source: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "dependencies": [],
        "warning": "",
        "project_name": "",
        "classifiers": [],
        "scripts": {},
        "optional_groups": {},
        "pytest_configured": False,
    }
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(text)
    except configparser.Error:
        result["warning"] = f"Could not read {source}; Python details may be incomplete."
        return result

    if parser.has_section("metadata"):
        result["project_name"] = parser.get("metadata", "name", fallback="").strip()
        classifiers = parser.get("metadata", "classifiers", fallback="")
        result["classifiers"] = [line.strip() for line in classifiers.splitlines() if line.strip()]

    if parser.has_section("options"):
        install_requires = parser.get("options", "install_requires", fallback="")
        result["dependencies"].extend(parse_requirement_text(install_requires, source, "runtime"))

    if parser.has_section("options.entry_points"):
        for line in parser.get("options.entry_points", "console_scripts", fallback="").splitlines():
            if "=" in line:
                script_name, target = line.split("=", 1)
                if script_name.strip():
                    result["scripts"][script_name.strip()] = target.strip()

    if parser.has_section("options.extras_require"):
        for group_name, raw in parser.items("options.extras_require"):
            parsed = parse_requirement_text(raw, source, f"optional: {group_name}")
            result["optional_groups"][str(group_name)] = [
                _package_base_name(dep["name"]) for dep in parsed
            ]

    if parser.has_section("tool:pytest") or parser.has_section("pytest"):
        result["pytest_configured"] = True
    return result


def parse_package_json(text: str, source: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "dependencies": [],
        "scripts": {},
        "package_manager": "",
        "workspaces": [],
        "name": "",
        "description": "",
        "private": False,
        "has_bin": False,
        "warning": "",
    }
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        result["warning"] = f"Could not read {source}; JavaScript dependencies may be incomplete."
        return result
    if not isinstance(data, dict):
        result["warning"] = f"Could not read {source}; JavaScript dependencies may be incomplete."
        return result

    name = data.get("name")
    if isinstance(name, str):
        result["name"] = name.strip()
    description = data.get("description")
    if isinstance(description, str):
        result["description"] = description.strip()
    result["private"] = bool(data.get("private"))
    result["has_bin"] = bool(data.get("bin"))

    for field, group in (
        ("dependencies", "runtime"),
        ("devDependencies", "development"),
        ("peerDependencies", "peer"),
        ("optionalDependencies", "optional"),
    ):
        entries = data.get(field)
        if isinstance(entries, dict):
            for name, version in entries.items():
                result["dependencies"].append(
                    {
                        "name": str(name),
                        "requirement": str(version),
                        "source": source,
                        "group": group,
                    }
                )

    scripts = data.get("scripts")
    if isinstance(scripts, dict):
        result["scripts"] = {str(name): str(command) for name, command in scripts.items()}

    package_manager = data.get("packageManager")
    if isinstance(package_manager, str):
        result["package_manager"] = package_manager

    raw_workspaces = data.get("workspaces")
    if isinstance(raw_workspaces, dict):
        raw_workspaces = raw_workspaces.get("packages")
    if isinstance(raw_workspaces, list):
        result["workspaces"] = [item for item in raw_workspaces if isinstance(item, str)]
    return result


def parse_pom_xml(text: str, source: str) -> dict[str, Any]:
    result: dict[str, Any] = {"dependencies": [], "parent_artifact": "", "warning": ""}
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        result["warning"] = f"Could not read {source}; Java dependencies may be incomplete."
        return result

    dependencies_node = None
    parent_node = None
    for child in root:
        if local_tag(child.tag) == "dependencies":
            dependencies_node = child
        elif local_tag(child.tag) == "parent":
            parent_node = child

    if parent_node is not None:
        result["parent_artifact"] = xml_child_text(parent_node, "artifactId")

    if dependencies_node is not None:
        for dependency in dependencies_node:
            if local_tag(dependency.tag) != "dependency":
                continue
            group_id = xml_child_text(dependency, "groupId")
            artifact_id = xml_child_text(dependency, "artifactId")
            version = xml_child_text(dependency, "version")
            scope = xml_child_text(dependency, "scope").lower()
            if not artifact_id:
                continue
            name = f"{group_id}:{artifact_id}" if group_id else artifact_id
            result["dependencies"].append(
                {
                    "name": name,
                    "requirement": version or "managed",
                    "source": source,
                    "group": "development" if scope == "test" else "runtime",
                }
            )
    return result


GRADLE_DEPENDENCY_PATTERN = re.compile(
    r"\b(implementation|api|compileOnly|runtimeOnly|testImplementation|testRuntimeOnly|"
    r"testCompileOnly|annotationProcessor|compile|testCompile)\s*\(?\s*['\"]([^'\"]+)['\"]"
)


def parse_gradle(text: str, source: str) -> dict[str, Any]:
    result: dict[str, Any] = {"dependencies": [], "warning": ""}
    for configuration, coordinate in GRADLE_DEPENDENCY_PATTERN.findall(text):
        parts = coordinate.split(":")
        if len(parts) < 2:
            continue
        result["dependencies"].append(
            {
                "name": f"{parts[0]}:{parts[1]}",
                "requirement": parts[2] if len(parts) >= 3 else "managed",
                "source": source,
                "group": "development" if configuration.startswith("test") else "runtime",
            }
        )
    return result


def parse_go_mod(text: str, source: str) -> dict[str, Any]:
    result: dict[str, Any] = {"dependencies": [], "warning": ""}
    in_require_block = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if re.match(r"^require\s*\($", line):
            in_require_block = True
            continue
        if in_require_block and line == ")":
            in_require_block = False
            continue

        entry = ""
        if line.startswith("require "):
            entry = line[len("require "):].strip()
        elif in_require_block and line and not line.startswith("//"):
            entry = line

        if not entry:
            continue
        entry = entry.split("//", 1)[0].strip()
        parts = entry.split()
        if len(parts) >= 2:
            result["dependencies"].append(
                {
                    "name": parts[0],
                    "requirement": parts[1],
                    "source": source,
                    "group": "runtime",
                }
            )
    return result


def parse_cargo_toml(text: str, source: str) -> dict[str, Any]:
    result: dict[str, Any] = {"dependencies": [], "warning": ""}
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        result["warning"] = f"Could not read {source}; Rust dependencies may be incomplete."
        return result

    for section, group in (
        ("dependencies", "runtime"),
        ("dev-dependencies", "development"),
        ("build-dependencies", "build"),
    ):
        entries = data.get(section)
        if isinstance(entries, dict):
            for name, value in entries.items():
                result["dependencies"].append(
                    {
                        "name": str(name),
                        "requirement": toml_version(value) or "*",
                        "source": source,
                        "group": group,
                    }
                )
    return result


def parse_composer_json(text: str, source: str) -> dict[str, Any]:
    result: dict[str, Any] = {"dependencies": [], "warning": ""}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        result["warning"] = f"Could not read {source}; PHP dependencies may be incomplete."
        return result
    if not isinstance(data, dict):
        result["warning"] = f"Could not read {source}; PHP dependencies may be incomplete."
        return result

    for field, group in (("require", "runtime"), ("require-dev", "development")):
        entries = data.get(field)
        if not isinstance(entries, dict):
            continue
        for name, version in entries.items():
            lower_name = str(name).lower()
            if lower_name == "php" or lower_name.startswith(("ext-", "lib-")):
                continue
            result["dependencies"].append(
                {
                    "name": str(name),
                    "requirement": str(version),
                    "source": source,
                    "group": group,
                }
            )
    return result


def parse_gemfile(text: str, source: str) -> dict[str, Any]:
    result: dict[str, Any] = {"dependencies": [], "warning": ""}
    for match in re.finditer(
        r"^\s*gem\s+['\"]([^'\"]+)['\"](?:\s*,\s*['\"]([^'\"]+)['\"])?",
        text,
        re.MULTILINE,
    ):
        result["dependencies"].append(
            {
                "name": match.group(1),
                "requirement": match.group(2) or "latest",
                "source": source,
                "group": "runtime",
            }
        )
    return result


def parse_csproj(text: str, source: str) -> dict[str, Any]:
    result: dict[str, Any] = {"dependencies": [], "warning": ""}
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        result["warning"] = f"Could not read {source}; .NET dependencies may be incomplete."
        return result

    for element in root.iter():
        if local_tag(element.tag) != "PackageReference":
            continue
        name = element.attrib.get("Include") or element.attrib.get("Update")
        if not name:
            continue
        version = element.attrib.get("Version") or xml_child_text(element, "Version")
        result["dependencies"].append(
            {
                "name": name,
                "requirement": version or "managed",
                "source": source,
                "group": "runtime",
            }
        )
    return result


# ---------------------------------------------------------------------------
# Workspace, lockfile, and Compose helpers
# ---------------------------------------------------------------------------

IGNORED_MANIFEST_DIRS = {
    ".git", ".github", ".next", ".nuxt", ".pytest_cache", ".svelte-kit", ".tox",
    ".venv", "__pycache__", "bench", "benches", "benchmarks", "build", "coverage",
    "dist", "doc", "docs", "documentation", "env", "example", "examples", "fixtures",
    "node_modules", "out", "sample", "samples", "site-packages", "spec", "specs",
    "target", "test", "tests", "testing", "third-party", "third_party", "venv",
    "vendor",
}


def _is_ignored_manifest_dir(name: str) -> bool:
    lowered = name.strip().lower()
    return not lowered or lowered.startswith(".") or lowered in IGNORED_MANIFEST_DIRS


def _manifest_candidates(paths: list[str], filename: str, max_depth: int = 3) -> list[str]:
    """Find nested manifests in common project folders, ignoring tests/docs/vendor."""
    target = filename.lower()
    candidates: list[str] = []
    for path in paths:
        normalized = path.replace("\\", "/")
        parts = normalized.split("/")
        if len(parts) < 2 or len(parts) > max_depth or parts[-1].lower() != target:
            continue
        if any(_is_ignored_manifest_dir(part) for part in parts[:-1]):
            continue
        candidates.append(normalized)
    return sorted(set(candidates), key=lambda item: (item.count("/"), item.lower()))


def _glob_to_path_regex(pattern: str) -> str:
    regex = ""
    index = 0
    while index < len(pattern):
        if pattern.startswith("**", index):
            regex += ".*"
            index += 2
        elif pattern[index] == "*":
            regex += "[^/]*"
            index += 1
        elif pattern[index] == "?":
            regex += "[^/]"
            index += 1
        else:
            regex += re.escape(pattern[index])
            index += 1
    return regex


def _expand_workspace_patterns(
    patterns: list[str], paths: list[str], filename: str
) -> list[str]:
    """Expand simple workspace globs such as 'frontend' or 'packages/*'."""
    includes: list[str] = []
    excludes: list[str] = []
    for raw in patterns:
        pattern = str(raw).strip().replace("\\", "/")
        if not pattern:
            continue
        target = excludes if pattern.startswith("!") else includes
        pattern = pattern.lstrip("!").strip()
        while pattern.startswith("./"):
            pattern = pattern[2:]
        pattern = pattern.strip("/")
        if pattern:
            target.append(pattern)

    matches: list[str] = []
    for path in paths:
        normalized = path.replace("\\", "/")
        included = any(
            re.fullmatch(_glob_to_path_regex(pattern + "/" + filename), normalized)
            for pattern in includes
        )
        if not included:
            continue
        if any(
            re.fullmatch(_glob_to_path_regex(pattern + "/**"), normalized)
            for pattern in excludes
        ):
            continue
        matches.append(normalized)
    return sorted(set(matches), key=lambda item: (item.count("/"), item.lower()))


def _strip_json_trailing_commas(text: str) -> str:
    """Make JSONC-style lockfiles parseable without changing string contents."""
    output: list[str] = []
    in_string = False
    escaped = False
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if in_string:
            output.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            output.append(char)
            index += 1
            continue
        if char == ",":
            next_index = index + 1
            while next_index < length and text[next_index] in " \t\r\n":
                next_index += 1
            if next_index < length and text[next_index] in "}]":
                index += 1
                continue
        output.append(char)
        index += 1
    return "".join(output)


def parse_bun_lock_info(text: str, source: str) -> dict[str, Any]:
    """Read workspace names and lockfile version from Bun's JSONC lockfile."""
    result: dict[str, Any] = {
        "workspaces": [],
        "lockfile_version": "",
        "source": source,
    }
    try:
        data = json.loads(_strip_json_trailing_commas(text))
    except json.JSONDecodeError:
        return result
    if not isinstance(data, dict):
        return result
    result["lockfile_version"] = str(data.get("lockfileVersion") or "")
    workspaces = data.get("workspaces")
    if isinstance(workspaces, dict):
        for raw_name in workspaces:
            if not isinstance(raw_name, str):
                continue
            name = raw_name.replace("\\", "/").strip("/")
            if name and name not in result["workspaces"]:
                result["workspaces"].append(name)
    return result


def parse_uv_lock_info(text: str, source: str) -> dict[str, str]:
    """Read the Python requirement recorded in a uv lockfile without executing it."""
    result = {"requires_python": "", "source": source}
    match = re.search(r'(?m)^requires-python\s*=\s*"([^"]+)"', text)
    if match:
        result["requires_python"] = match.group(1).strip()
    return result


def normalize_python_requirement(spec: str) -> str:
    """Show Python's minimum supported version, e.g. '>=3.14,<4' -> '>=3.14'."""
    text = str(spec).strip()
    if not text:
        return ""
    clauses = [part.strip() for part in text.split(",") if part.strip()]
    preferred = next(
        (
            clause
            for clause in clauses
            if clause.startswith((">=", ">", "~=", "==", "===", "^"))
        ),
        clauses[0] if clauses else "",
    )
    if preferred.startswith("^"):
        version = preferred[1:].strip()
        return f">={version}" if version else ""
    if preferred.startswith("~") and not preferred.startswith("~="):
        version = preferred.lstrip("~").strip()
        return f">={version}" if version else ""
    if preferred.startswith("~="):
        version = preferred[2:].strip()
        return f">={version}" if version else ""
    if preferred.startswith(">="):
        version = preferred[2:].strip()
        return f">={version}" if version else ""
    if preferred.startswith(">"):
        version = preferred[1:].strip()
        return f">{version}" if version else ""
    if preferred.startswith("=="):
        version = preferred.lstrip("=").strip().rstrip(".*")
        return f">={version}" if version else ""
    if re.match(r"^[0-9]", preferred):
        return f">={preferred}"
    return preferred


def _minimum_python_version(requirement: str) -> tuple[int, ...]:
    match = re.match(r"^(?:>=|>)\s*(\d+)\.(\d+)(?:\.(\d+))?", requirement.strip())
    if not match:
        return ()
    return (
        int(match.group(1)),
        int(match.group(2)),
        int(match.group(3) or 0),
    )


def _is_compose_filename(name: str) -> bool:
    lowered = name.lower()
    if lowered in ("compose.yml", "compose.yaml", "docker-compose.yml", "docker-compose.yaml"):
        return True
    return lowered.startswith(("compose.", "docker-compose.")) and lowered.endswith(
        (".yml", ".yaml")
    )


def parse_compose_requirements(text: str, source: str) -> dict[str, Any]:
    """Find PostgreSQL services in a Docker Compose file using only its text."""
    services: list[dict[str, str]] = []
    in_services = False
    services_indent = 0
    service_indent: int | None = None
    current: dict[str, str] | None = None
    postgres: list[dict[str, str]] = []

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if not in_services:
            if re.match(r"^services\s*:\s*(?:#.*)?$", stripped):
                in_services = True
                services_indent = indent
                service_indent = None
                current = None
            continue
        if indent <= services_indent:
            in_services = False
            current = None
            continue
        if service_indent is None:
            service_indent = indent
        if indent == service_indent:
            service_match = re.match(r"^([A-Za-z0-9_.-]+)\s*:\s*(?:#.*)?$", stripped)
            if service_match:
                current = {"name": service_match.group(1), "image": ""}
                services.append(current)
            else:
                current = None
            continue
        if current is not None and not current["image"]:
            image_match = re.match(r"^image\s*:\s*['\"]?([^'\"#]+?)['\"]?\s*$", stripped)
            if image_match:
                current["image"] = image_match.group(1).strip()

    for service in services:
        image = service["image"].lower()
        if "postgres" in image or "postgis" in image:
            postgres.append(service)
    return {"services": services, "postgres_services": postgres}


def _directory_component_label(directory: str) -> str:
    text = directory.replace("\\", "/").strip("/")
    if not text:
        return ""
    name = text.split("/")[-1]
    return re.sub(r"[-_]+", " ", name).strip().title()


# ---------------------------------------------------------------------------
# Tool checks
# ---------------------------------------------------------------------------

EXTRA_TOOL_SPECS: dict[str, dict[str, Any]] = {
    "npm": {
        "name": "npm",
        "command": "npm",
        "version_args": ["--version"],
        "why": "Install the JavaScript packages listed in package.json.",
        "install_url": "https://docs.npmjs.com/downloading-and-installing-node-js-and-npm",
    },
    "Bun": {
        "name": "Bun",
        "command": "bun",
        "version_args": ["--version"],
        "version_regex": r"([0-9][^\s]*)",
        "why": "Install JavaScript packages and run scripts listed in package.json.",
        "install_url": "https://bun.sh/docs/installation",
    },
    "Yarn": {
        "name": "Yarn",
        "command": "yarn",
        "version_args": ["--version"],
        "why": "Install the JavaScript packages using the project's yarn.lock file.",
        "install_url": "https://yarnpkg.com/getting-started/install",
    },
    "pnpm": {
        "name": "pnpm",
        "command": "pnpm",
        "version_args": ["--version"],
        "why": "Install the JavaScript packages using the project's pnpm-lock.yaml file.",
        "install_url": "https://pnpm.io/installation",
    },
    "uv": {
        "name": "uv",
        "command": "uv",
        "version_args": ["--version"],
        "version_regex": r"uv\s+([0-9][^\s]*)",
        "why": "Create Python environments and install dependencies from pyproject.toml and uv.lock.",
        "install_url": "https://docs.astral.sh/uv/getting-started/installation/",
    },
    "Docker Compose": {
        "name": "Docker Compose",
        "command": "docker",
        "version_args": ["compose", "version"],
        "version_regex": r"Docker Compose version\s+v?([0-9][^\s]*)",
        "why": "Run the multi-container services defined in the project's Compose file.",
        "install_url": "https://docs.docker.com/compose/install/",
    },
    "PostgreSQL": {
        "name": "PostgreSQL",
        "command": "psql",
        "version_args": ["--version"],
        "version_regex": r"psql\s+\(PostgreSQL\)\s+([0-9][^\s]*)",
        "why": "Connect to and inspect the PostgreSQL database used by this project.",
        "install_url": "https://www.postgresql.org/download/",
    },
    "Maven": {
        "name": "Maven",
        "command": "mvn",
        "version_args": ["-version"],
        "version_regex": r"Apache Maven\s+([0-9][^\s]*)",
        "why": "Download Java dependencies and build the Maven project.",
        "install_url": "https://maven.apache.org/download.cgi",
    },
    "Gradle": {
        "name": "Gradle",
        "command": "gradle",
        "version_args": ["--version"],
        "version_regex": r"Gradle\s+([0-9][^\s]*)",
        "search_all_output": True,
        "why": "Download Java dependencies and build the Gradle project.",
        "install_url": "https://gradle.org/install/",
    },
    "CMake": {
        "name": "CMake",
        "command": "cmake",
        "version_args": ["--version"],
        "version_regex": r"cmake version\s+([0-9][^\s]*)",
        "why": "Configure and build the C/C++ project.",
        "install_url": "https://cmake.org/download/",
    },
    "Make": {
        "name": "Make",
        "command": "make",
        "version_args": ["--version"],
        "version_regex": r"GNU Make\s+([0-9][^\s]*)",
        "why": "Run the build steps written in the project's Makefile.",
        "install_url": "https://www.gnu.org/software/make/",
    },
    "Go": {
        "name": "Go",
        "command": "go",
        "version_args": ["version"],
        "version_regex": r"go version\s+(go[^\s]+)",
        "why": "Download Go modules and run the Go project.",
        "install_url": "https://go.dev/dl/",
    },
    "Cargo": {
        "name": "Cargo (Rust)",
        "command": "cargo",
        "version_args": ["--version"],
        "version_regex": r"cargo\s+([0-9][^\s]*)",
        "why": "Build and run the Rust project.",
        "install_url": "https://www.rust-lang.org/tools/install",
    },
    "PHP": {
        "name": "PHP",
        "command": "php",
        "version_args": ["--version"],
        "version_regex": r"PHP\s+([0-9][^\s]*)",
        "why": "Run the PHP project.",
        "install_url": "https://www.php.net/downloads.php",
    },
    "Composer": {
        "name": "Composer",
        "command": "composer",
        "version_args": ["--version"],
        "version_regex": r"Composer version\s+([0-9][^\s]*)",
        "why": "Install the PHP packages listed in composer.json.",
        "install_url": "https://getcomposer.org/download/",
    },
    "Ruby": {
        "name": "Ruby",
        "command": "ruby",
        "version_args": ["--version"],
        "version_regex": r"ruby\s+([0-9][^\s]*)",
        "why": "Run the Ruby project.",
        "install_url": "https://www.ruby-lang.org/en/downloads/",
    },
    "Bundler": {
        "name": "Bundler",
        "command": "bundle",
        "version_args": ["--version"],
        "version_regex": r"Bundler version\s+([0-9][^\s]*)",
        "why": "Install the Ruby gems listed in the Gemfile.",
        "install_url": "https://bundler.io/",
    },
    ".NET SDK": {
        "name": ".NET SDK",
        "command": "dotnet",
        "version_args": ["--version"],
        "why": "Restore packages, build, and run the .NET project.",
        "install_url": "https://dotnet.microsoft.com/download",
    },
}


def _read_version_from_all_output(
    executable: str, args: list[str], pattern: str
) -> tuple[str, str]:
    """Read a version number anywhere in a command's output (for banner output)."""
    try:
        completed = subprocess.run(
            [executable, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=local_checker.COMMAND_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return (
            "Unknown",
            f"Version check timed out after {local_checker.COMMAND_TIMEOUT_SECONDS} seconds.",
        )
    except OSError as error:
        return "Unknown", f"Could not run the version check: {error}"

    if completed.returncode != 0:
        return "Unknown", f"Version command exited with code {completed.returncode}."

    output = "\n".join(
        part.strip() for part in (completed.stdout, completed.stderr) if part and part.strip()
    )
    if not output:
        return "Unknown", "The version command did not return any output."

    match = re.search(pattern, output)
    if match:
        return match.group(1), ""
    return "Unknown", "The command was found, but its version number could not be read."


def check_extra_tool(key: str) -> dict[str, Any]:
    """Check one command-line tool using the existing version helpers."""
    spec = EXTRA_TOOL_SPECS[key]
    executable = shutil.which(spec["command"])
    if not executable:
        return {"installed": False, "version": "", "note": ""}

    if spec.get("search_all_output") and spec.get("version_regex"):
        version, note = _read_version_from_all_output(
            executable, spec["version_args"], spec["version_regex"]
        )
    else:
        version, note = local_checker.get_version(executable, spec["version_args"])
        if version != "Unknown" and spec.get("version_regex"):
            match = re.search(spec["version_regex"], version)
            if match:
                version = match.group(1)

    return {"installed": True, "version": version, "note": note}


# ---------------------------------------------------------------------------
# Project file descriptions and framework labels
# ---------------------------------------------------------------------------

IMPORTANT_FILE_PURPOSES = {
    "requirements.txt": "Python packages needed by the project (pip)",
    "pyproject.toml": "Python project settings, build system, and dependencies",
    "Pipfile": "Python dependencies managed by Pipenv",
    "setup.py": "Python package setup script",
    "setup.cfg": "Python package metadata, console scripts, and test settings",
    "pytest.ini": "pytest test runner configuration",
    "tox.ini": "Test environments and automation settings",
    "package.json": "Node.js project settings, scripts, and JavaScript dependencies",
    "package-lock.json": "Exact npm dependency versions",
    "yarn.lock": "Exact Yarn dependency versions",
    "pnpm-lock.yaml": "Exact pnpm dependency versions",
    "bun.lock": "Exact Bun dependency versions and workspace lockfile",
    "bun.lockb": "Exact Bun dependency versions (binary lockfile)",
    "uv.lock": "Exact Python dependency versions managed by uv",
    "poetry.lock": "Exact Python dependency versions managed by Poetry",
    "pdm.lock": "Exact Python dependency versions managed by PDM",
    "pom.xml": "Maven project settings and Java dependencies",
    "build.gradle": "Gradle project settings and Java dependencies",
    "build.gradle.kts": "Gradle (Kotlin DSL) project settings and Java dependencies",
    "mvnw": "Maven Wrapper script for macOS/Linux",
    "mvnw.cmd": "Maven Wrapper script for Windows",
    "gradlew": "Gradle Wrapper script for macOS/Linux",
    "gradlew.bat": "Gradle Wrapper script for Windows",
    "CMakeLists.txt": "CMake build settings for a C/C++ project",
    "Makefile": "Build steps for the make tool",
    "makefile": "Build steps for the make tool",
    "GNUmakefile": "Build steps for the make tool",
    "go.mod": "Go module name and dependency versions",
    "Cargo.toml": "Rust project settings and dependencies",
    "composer.json": "PHP project settings and dependencies",
    "Gemfile": "Ruby gems (dependencies) managed by Bundler",
    "Dockerfile": "Instructions for building a Docker container",
    "docker-compose.yml": "Multi-container Docker setup",
    "docker-compose.yaml": "Multi-container Docker setup",
    "compose.yaml": "Multi-container Docker setup",
    "compose.yml": "Multi-container Docker setup and supporting services",
    "compose.override.yml": "Local Docker Compose overrides",
    "compose.override.yaml": "Local Docker Compose overrides",
    "compose.deploy.yml": "Deployment Docker Compose overrides",
    "compose.deploy.yaml": "Deployment Docker Compose overrides",
    ".env.example": "Example environment variables (copy to .env)",
    ".env.sample": "Example environment variables (copy to .env)",
    ".env.template": "Example environment variables (copy to .env)",
    "development.md": "Developer setup and local development instructions",
    "README.md": "Project documentation and usually the original setup instructions",
    "README.rst": "Project documentation and usually the original setup instructions",
    "README.txt": "Project documentation and usually the original setup instructions",
}

FRAMEWORK_TECHNOLOGIES = {
    "flask": "Flask",
    "django": "Django",
    "fastapi": "FastAPI",
    "streamlit": "Streamlit",
    "numpy": "NumPy",
    "pandas": "pandas",
    "react": "React",
    "react-dom": "React",
    "next": "Next.js",
    "vue": "Vue.js",
    "@angular/core": "Angular",
    "svelte": "Svelte",
    "express": "Express",
    "@nestjs/core": "NestJS",
    "vite": "Vite",
    "typescript": "TypeScript",
    "tailwindcss": "Tailwind CSS",
    "jest": "Jest",
    "vitest": "Vitest",
    "mocha": "Mocha",
    "hibernate-core": "Hibernate",
    "laravel/framework": "Laravel",
    "symfony/framework-bundle": "Symfony",
    "rails": "Ruby on Rails",
    "rspec": "RSpec",
    "xunit": "xUnit",
    "nunit": "NUnit",
}


NODE_TEST_FRAMEWORK_PACKAGES = {
    "mocha": "Mocha",
    "jest": "Jest",
    "vitest": "Vitest",
    "ava": "AVA",
    "jasmine": "Jasmine",
    "jasmine-core": "Jasmine",
    "tape": "Tape",
    "uvu": "uvu",
    "@playwright/test": "Playwright Test",
    "cypress": "Cypress",
    "tap": "node-tap",
}

NODE_TEST_FRAMEWORK_SCRIPT_PATTERNS = (
    (re.compile(r"(?<![\w-])mocha(?![\w-])", re.IGNORECASE), "Mocha"),
    (re.compile(r"(?<![\w-])jest(?![\w-])", re.IGNORECASE), "Jest"),
    (re.compile(r"(?<![\w-])vitest(?![\w-])", re.IGNORECASE), "Vitest"),
    (re.compile(r"(?<![\w-])ava(?![\w-])", re.IGNORECASE), "AVA"),
    (re.compile(r"(?<![\w-])jasmine(?![\w-])", re.IGNORECASE), "Jasmine"),
    (re.compile(r"(?<![\w-])cypress(?![\w-])", re.IGNORECASE), "Cypress"),
    (re.compile(r"(?<![\w-])playwright\s+test(?![\w-])", re.IGNORECASE), "Playwright Test"),
    (re.compile(r"(?<![\w-])node\s+--test(?![\w-])", re.IGNORECASE), "Node.js test runner"),
)

NODE_LIBRARY_DESCRIPTION_PATTERN = re.compile(
    r"\b(?:framework|library)\b", re.IGNORECASE
)


def _node_package_library_label(package_result: dict[str, Any]) -> str:
    """Return a framework/library label when package metadata describes a library."""
    name = str(package_result.get("name") or "").strip().lower()
    if name and name in FRAMEWORK_TECHNOLOGIES:
        return FRAMEWORK_TECHNOLOGIES[name]
    if package_result.get("private") or package_result.get("has_bin"):
        return ""
    description = str(package_result.get("description") or "")
    if NODE_LIBRARY_DESCRIPTION_PATTERN.search(description):
        return "Node.js framework/library"
    return ""


def _detect_node_test_framework(
    script_text: str, package_dependencies: list[dict[str, str]]
) -> tuple[str, dict[str, str] | None]:
    """Identify a testing framework from the test script or package dependencies."""
    for pattern, label in NODE_TEST_FRAMEWORK_SCRIPT_PATTERNS:
        if pattern.search(script_text):
            for dependency in package_dependencies:
                if (
                    NODE_TEST_FRAMEWORK_PACKAGES.get(
                        _package_base_name(dependency["name"])
                    )
                    == label
                ):
                    return label, dependency
            return label, None
    for dependency in package_dependencies:
        label = NODE_TEST_FRAMEWORK_PACKAGES.get(
            _package_base_name(dependency["name"])
        )
        if label:
            return label, dependency
    return "", None


def _add_framework_technologies(dependencies: list[dict[str, str]], technologies: list[str]) -> None:
    for dependency in dependencies:
        name = dependency["name"].lower()
        base_name = _package_base_name(name)
        if base_name in FRAMEWORK_TECHNOLOGIES:
            add_unique(technologies, FRAMEWORK_TECHNOLOGIES[base_name])
        if "spring-boot" in name:
            add_unique(technologies, "Spring Boot")
        if "quarkus" in name:
            add_unique(technologies, "Quarkus")
        if base_name.startswith("pytest"):
            add_unique(technologies, "pytest")
        if base_name.startswith("junit"):
            add_unique(technologies, "JUnit")
        if base_name.startswith("psycopg") or base_name in ("asyncpg", "pg8000"):
            add_unique(technologies, "PostgreSQL")


def _python_command() -> str:
    candidates = ("python", "py") if IS_WINDOWS else ("python3", "python")
    for candidate in candidates:
        if shutil.which(candidate):
            return candidate
    return "python"


# Files in these top-level folders are usually tests, docs, examples, or
# third-party code. They should not make their language a required runtime
# for running the project itself.
NON_PROJECT_SOURCE_DIRS = {
    ".github", "assets", "bench", "benches", "benchmarks", "doc", "docs",
    "documentation", "example", "examples", "fixtures", "node_modules",
    "sample", "samples", "spec", "specs", "test", "tests", "testing",
    "third-party", "third_party", "vendor",
}


def _is_project_source_path(path: str) -> bool:
    top_folder = path.replace("\\", "/").split("/", 1)[0].lower()
    return top_folder not in NON_PROJECT_SOURCE_DIRS


def _is_ruby_source_path(path: str) -> bool:
    lower = path.lower()
    filename = lower.rsplit("/", 1)[-1]
    return lower.endswith((".rb", ".gemspec")) or filename == "config.ru"


def _activate_command() -> str:
    return r".venv\Scripts\Activate.ps1" if IS_WINDOWS else "source .venv/bin/activate"


PYTHON_ENTRY_FILES = ("main.py", "app.py", "manage.py", "run.py", "server.py", "cli.py")
PYTHON_RUN_ENTRY_FILES = ("main.py", "app.py", "run.py", "server.py", "cli.py")
KNOWN_PYTHON_FRAMEWORK_PACKAGES = {
    "django", "fastapi", "flask", "jinja2", "numpy", "pandas", "requests",
    "scikit-learn", "streamlit", "tensorflow", "torch", "werkzeug",
}
FRAMEWORK_EXTENSION_PREFIXES = ("dash", "django", "fastapi", "flask", "starlette", "streamlit")
PYTHON_APP_FRAMEWORK_DEPENDENCIES = {
    "dash", "django", "fastapi", "flask", "gradio", "streamlit", "uvicorn",
}
EDITABLE_BUILD_BACKENDS = (
    "setuptools.build_meta",
    "flit_core.buildapi",
    "hatchling.build",
    "poetry.core.masonry.api",
    "pdm.backend",
    "pdm.pep517.api",
)
TEST_GROUP_PRIORITY = ("tests", "test", "testing", "dev", "development")


def _normalize_python_package_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name.strip().lower()).strip("-")


def _has_framework_metadata(project_name: str, classifiers: list[str]) -> bool:
    """Return True when project metadata describes a library or framework."""
    if _normalize_python_package_name(project_name) in KNOWN_PYTHON_FRAMEWORK_PACKAGES:
        return True
    for classifier in classifiers:
        lowered = classifier.strip().lower()
        if lowered.startswith("framework ::") or "libraries :: application frameworks" in lowered:
            return True
    return False


def _is_framework_extension(project_name: str, dependency_names: set[str]) -> bool:
    """Return True for add-on libraries such as flask-login that extend a framework."""
    normalized = _normalize_python_package_name(project_name)
    return any(
        normalized.startswith(prefix + "-") and prefix in dependency_names
        for prefix in FRAMEWORK_EXTENSION_PREFIXES
    )


def _editable_install_supported(build_backend: str, has_setup_py: bool, installable: bool) -> bool:
    if has_setup_py:
        return True
    backend = build_backend.strip().lower()
    if not backend:
        return installable
    return any(backend.startswith(prefix) for prefix in EDITABLE_BUILD_BACKENDS)


def _framework_app_attribute(source: str, class_name: str, allow_factory: bool = False) -> str:
    """Return the variable (or Flask factory) that creates an app in Python source."""
    if not source:
        return ""
    escaped = re.escape(class_name)
    assignment = re.search(
        rf"(?m)^([A-Za-z_][A-Za-z0-9_]*)\s*(?::[^=\n]+)?=\s*"
        rf"(?:[A-Za-z_][A-Za-z0-9_]*\.)*{escaped}\s*\(",
        source,
    )
    if assignment:
        return assignment.group(1)
    if allow_factory and re.search(r"(?m)^def\s+create_app\s*\(", source):
        if re.search(rf"(?:[A-Za-z_][A-Za-z0-9_]*\.)*{escaped}\s*\(", source):
            return "create_app"
    return ""


def _find_test_group(groups: dict[str, list[str]]) -> str:
    for candidate in TEST_GROUP_PRIORITY:
        if candidate in groups and "pytest" in groups[candidate]:
            return candidate
    for group_name, names in groups.items():
        if "pytest" in names:
            return group_name
    return ""


def _run_tool_build(
    required: dict[str, str],
    baseline: dict[str, Any],
    needs_c: bool,
    needs_cpp: bool,
) -> list[dict[str, Any]]:
    """Build the list of required tools and their local check results."""
    tools: list[dict[str, Any]] = []
    for key, why in required.items():
        if key in baseline:
            result = baseline[key]
            installed = result.installed
            note = result.note

            # A Java project needs both the compiler and the runtime.
            if key == "Java (JDK)" and "Java runtime (java): Not found" in note:
                installed = False

            # For C/C++ projects, the compiler needed by the project must exist.
            if key == "GCC":
                if needs_c and "C compiler (gcc): Not found" in note:
                    installed = False
                if needs_cpp and "C++ compiler (g++): Not found" in note:
                    installed = False

            tools.append(
                {
                    "name": result.tool.name,
                    "required": True,
                    "installed": installed,
                    "version": result.version,
                    "note": note,
                    "why": why,
                    "install_url": result.tool.install_url,
                }
            )
        else:
            spec = EXTRA_TOOL_SPECS[key]
            check = check_extra_tool(key)
            tools.append(
                {
                    "name": spec["name"],
                    "required": True,
                    "installed": check["installed"],
                    "version": check["version"],
                    "note": check["note"],
                    "why": why,
                    "install_url": spec["install_url"],
                }
            )

    vs_code = baseline["VS Code"]
    tools.append(
        {
            "name": "VS Code",
            "required": False,
            "installed": vs_code.installed,
            "version": vs_code.version,
            "note": vs_code.note,
            "why": "Optional code editor for reading and editing the project's files.",
            "install_url": vs_code.tool.install_url,
        }
    )
    return tools


def _summary(tools: list[dict[str, Any]]) -> dict[str, Any]:
    required_tools = [tool for tool in tools if tool["required"]]
    missing = [tool["name"] for tool in required_tools if not tool["installed"]]
    installed_count = sum(1 for tool in required_tools if tool["installed"])

    if missing:
        message = (
            f"Install the missing required tool{'s' if len(missing) > 1 else ''}: "
            + ", ".join(missing)
            + ". After installing, restart this app and analyze the repository again."
        )
    else:
        message = "All required development tools are installed on this computer."

    return {
        "ready": not missing,
        "installed_count": installed_count,
        "required_count": len(required_tools),
        "missing": missing,
        "message": message,
    }


# ---------------------------------------------------------------------------
# Main analysis function
# ---------------------------------------------------------------------------


def analyze_repository(url: str) -> dict[str, Any]:
    """Analyze a public GitHub repository and return a setup guide as a dict."""
    owner, repo = parse_github_url(url)
    repo_url = f"{GITHUB_WEB}/{owner}/{repo}"

    repo_data = _github_api_get_json(f"{GITHUB_API}/repos/{owner}/{repo}")
    if not isinstance(repo_data, dict):
        raise AnalyzerError("GitHub returned unexpected repository information.", 502)

    branch = str(repo_data.get("default_branch") or "main")
    encoded_branch = urllib.parse.quote(branch, safe="")
    tree_data = _github_api_get_json(
        f"{GITHUB_API}/repos/{owner}/{repo}/git/trees/{encoded_branch}?recursive=1"
    )
    if not isinstance(tree_data, dict):
        raise AnalyzerError("GitHub returned an unexpected file list.", 502)

    languages_data = _github_api_get_json(f"{GITHUB_API}/repos/{owner}/{repo}/languages")
    if not isinstance(languages_data, dict):
        languages_data = {}

    warnings: list[str] = []
    if tree_data.get("truncated"):
        warnings.append(
            "This repository has a very large file tree, so some deeper files may not have been analyzed."
        )

    paths: list[str] = []
    for item in tree_data.get("tree", []) or []:
        if (
            isinstance(item, dict)
            and item.get("type") == "blob"
            and isinstance(item.get("path"), str)
        ):
            paths.append(item["path"])

    path_set = set(paths)
    root_files = sorted(path for path in paths if "/" not in path)
    root_lower = {name.lower(): name for name in root_files}

    def root_file(name: str) -> str | None:
        return root_lower.get(name.lower())

    # Languages and percentages from the GitHub API.
    language_entries: list[tuple[str, float]] = []
    for name, value in languages_data.items():
        if isinstance(value, (int, float)) and value > 0:
            language_entries.append((str(name), float(value)))
    total_language_bytes = sum(value for _, value in language_entries)
    language_entries.sort(key=lambda item: item[1], reverse=True)
    languages = [
        {
            "name": name,
            "percent": round((value / total_language_bytes) * 100, 1) if total_language_bytes else 0.0,
        }
        for name, value in language_entries[:8]
    ]
    if len(language_entries) > 8 and total_language_bytes:
        other_bytes = sum(value for _, value in language_entries[8:])
        languages.append({"name": "Other", "percent": round((other_bytes / total_language_bytes) * 100, 1)})
    language_names = [entry[0] for entry in language_entries[:8]]

    technologies: list[str] = []
    for name in language_names:
        add_unique(technologies, name)

    # Important project files.
    important_files: list[dict[str, str]] = []
    seen_important: set[str] = set()

    def add_important_file(path: str, purpose: str) -> None:
        if path and path not in seen_important:
            important_files.append({"path": path, "purpose": purpose})
            seen_important.add(path)

    for name, purpose in IMPORTANT_FILE_PURPOSES.items():
        actual = root_file(name)
        if actual and actual not in seen_important:
            important_files.append({"path": actual, "purpose": purpose})
            seen_important.add(actual)
    csproj_files = [name for name in root_files if name.lower().endswith(".csproj")]
    solution_files = [name for name in root_files if name.lower().endswith(".sln")]
    for name in csproj_files:
        add_important_file(name, ".NET project file with build settings and package references")
    for name in solution_files:
        add_important_file(name, ".NET solution file that groups one or more projects")

    # Manifest contents are fetched only after the tree is known. Nothing is executed.
    manifest_cache: dict[str, str | None] = {}
    source_cache: dict[str, str | None] = {}

    def read_manifest_at(path: str, warn: bool = True) -> str | None:
        actual = path.replace("\\", "/").strip("/")
        if not actual:
            return None
        if actual not in manifest_cache:
            text = fetch_raw_text(owner, repo, branch, actual)
            manifest_cache[actual] = text
            if text is None and warn:
                warnings.append(
                    f"Could not read {actual}; some dependencies or setup details may be missing."
                )
        return manifest_cache[actual]

    def read_manifest(name: str) -> str | None:
        actual = root_file(name)
        if not actual:
            return None
        return read_manifest_at(actual)

    def read_root_source(name: str) -> str | None:
        """Read a root repository file to inspect it as text. Never executes it."""
        actual = root_file(name)
        if not actual:
            return None
        if actual in manifest_cache:
            return manifest_cache[actual]
        if actual not in source_cache:
            source_cache[actual] = fetch_raw_text(owner, repo, branch, actual)
        return source_cache[actual]

    dependencies: list[dict[str, str]] = []
    setup_steps: list[dict[str, Any]] = [
        {
            "title": "Clone the repository",
            "detail": "Download the project files, then move into the new project folder.",
            "commands": [f"git clone {repo_url}.git", f"cd {repo}"],
        }
    ]
    run_commands: list[dict[str, str]] = []
    testing_steps: list[dict[str, Any]] = []
    required: dict[str, str] = {
        "Git": "Download (clone) the repository onto your computer.",
    }

    # GitHub Actions and Docker technologies.
    if any(
        path.startswith(".github/workflows/") and path.lower().endswith((".yml", ".yaml"))
        for path in paths
    ):
        add_unique(technologies, "GitHub Actions")

    def _compose_priority(name: str) -> int:
        lowered = name.lower()
        if lowered in (
            "compose.yml",
            "compose.yaml",
            "docker-compose.yml",
            "docker-compose.yaml",
        ):
            return 0
        if ".override." in lowered:
            return 1
        return 2

    compose_files = sorted(
        (name for name in root_files if _is_compose_filename(name)),
        key=lambda name: (_compose_priority(name), name.lower()),
    )
    if root_file("Dockerfile") or compose_files:
        add_unique(technologies, "Docker")

    compose_postgres_services: list[dict[str, str]] = []
    compose_primary_source = ""
    for compose_file in compose_files:
        compose_text = read_manifest_at(compose_file)
        if compose_text is None:
            continue
        parsed_compose = parse_compose_requirements(compose_text, compose_file)
        for service in parsed_compose["postgres_services"]:
            existing_service = next(
                (
                    entry
                    for entry in compose_postgres_services
                    if entry["name"] == service["name"]
                ),
                None,
            )
            if existing_service is None:
                compose_postgres_services.append(
                    {
                        "name": service["name"],
                        "image": service["image"],
                        "source": compose_file,
                    }
                )
                if not compose_primary_source:
                    compose_primary_source = compose_file
            elif not existing_service["image"] and service["image"]:
                existing_service["image"] = service["image"]

    if compose_files:
        add_unique(technologies, "Docker Compose")
        compose_list = ", ".join(compose_files[:3])
        if len(compose_files) > 3:
            compose_list += ", and other Compose files"
        required["Docker Compose"] = (
            f"Run the multi-container services defined in {compose_list}."
        )

    if compose_postgres_services:
        add_unique(technologies, "PostgreSQL")
        postgres_service_names = [
            service["name"] for service in compose_postgres_services
        ]
        postgres_names = ", ".join(postgres_service_names)
        postgres_images = ", ".join(
            sorted(
                {
                    service["image"]
                    for service in compose_postgres_services
                    if service["image"]
                }
            )
        )
        required["PostgreSQL"] = (
            f"Use the PostgreSQL database service{'s' if len(postgres_service_names) > 1 else ''} "
            f"'{postgres_names}'"
            + (f" ({postgres_images})" if postgres_images else "")
            + f" defined in {compose_primary_source or compose_files[0]}."
        )
        setup_steps.append(
            {
                "title": "Start PostgreSQL with Docker Compose",
                "detail": (
                    f"Starts the PostgreSQL service{'s' if len(postgres_service_names) > 1 else ''} "
                    f"'{postgres_names}' from {compose_primary_source or compose_files[0]} "
                    "in the background. Run this from the project root before starting the "
                    "application."
                ),
                "commands": ["docker compose up -d " + " ".join(postgres_service_names)],
            }
        )

    python_cmd = _python_command()
    python_relevant = False
    python_min_requirement = ""
    python_min_version: tuple[int, ...] = ()
    nested_package_candidates = _manifest_candidates(paths, "package.json", max_depth=3)
    nested_pyproject_candidates = _manifest_candidates(paths, "pyproject.toml", max_depth=3)
    package_json_present = (
        root_file("package.json") is not None or bool(nested_package_candidates)
    )
    java_project = False
    c_cpp_project = False
    go_project = False
    rust_project = False
    php_project = False
    ruby_project = False
    dotnet_project = False
    needs_c = False
    needs_cpp = False

    # ------------------------------------------------------------------
    # Python
    # ------------------------------------------------------------------
    has_requirements = root_file("requirements.txt") is not None
    has_pyproject = root_file("pyproject.toml") is not None
    has_pipfile = root_file("Pipfile") is not None
    has_setup_py = root_file("setup.py") is not None
    has_setup_cfg = root_file("setup.cfg") is not None
    # Only root Python files are used so helper scripts in other kinds of
    # projects (for example, tools/migrate.py inside a C project) do not make
    # Python look like a required language.
    root_python_files = [name for name in root_files if name.lower().endswith(".py")]
    python_relevant = (
        has_requirements
        or has_pyproject
        or has_pipfile
        or has_setup_py
        or has_setup_cfg
        or bool(root_python_files)
        or bool(nested_pyproject_candidates)
    )

    if python_relevant:
        required["Python"] = "Create the virtual environment and run the Python project."
        pyproject_installable = False
        python_dependencies: list[dict[str, str]] = []
        python_project_name = ""
        python_scripts: dict[str, str] = {}
        scripts_source = ""
        python_classifiers: list[str] = []
        build_backend = ""
        optional_dep_groups: dict[str, list[str]] = {}
        optional_group_sources: dict[str, str] = {}
        dependency_groups: dict[str, list[str]] = {}
        dependency_group_sources: dict[str, str] = {}
        pytest_sources: list[str] = []
        requires_python_entries: list[dict[str, str]] = []
        uv_workspace_patterns: list[str] = []
        uv_default_groups: list[str] = []
        fastapi_entries: list[tuple[str, str]] = []
        python_pyproject_path = ""
        python_working_dir = ""

        if has_requirements:
            add_unique(technologies, "pip")
            text = read_manifest("requirements.txt")
            if text is not None:
                python_dependencies.extend(
                    parse_requirement_text(text, root_file("requirements.txt") or "requirements.txt")
                )

        pyproject_entries: list[tuple[str, dict[str, Any]]] = []
        root_pyproject_path = root_file("pyproject.toml")
        if has_pyproject:
            actual = root_pyproject_path or "pyproject.toml"
            text = read_manifest("pyproject.toml")
            if text is not None:
                parsed = parse_pyproject_toml(text, actual)
                pyproject_entries.append((actual, parsed))
                uv_workspace_patterns.extend(parsed.get("uv_workspace_members") or [])

        workspace_pyprojects = _expand_workspace_patterns(
            uv_workspace_patterns, paths, "pyproject.toml"
        )
        nested_pyprojects: list[str] = []
        for candidate in list(workspace_pyprojects) + list(nested_pyproject_candidates):
            if candidate == root_pyproject_path or candidate in nested_pyprojects:
                continue
            nested_pyprojects.append(candidate)
        for actual in nested_pyprojects[:12]:
            text = read_manifest_at(actual)
            if text is None:
                continue
            parsed = parse_pyproject_toml(text, actual)
            pyproject_entries.append((actual, parsed))
            add_important_file(
                actual,
                "Python workspace member settings, dependencies, scripts, and test configuration",
            )

        for actual, parsed in pyproject_entries:
            python_dependencies.extend(parsed["dependencies"])
            if parsed["warning"]:
                warnings.append(parsed["warning"])
            if parsed.get("requires_python"):
                raw_requirement = str(parsed["requires_python"])
                display_requirement = normalize_python_requirement(raw_requirement)
                if display_requirement:
                    requires_python_entries.append(
                        {
                            "requirement": display_requirement,
                            "raw": raw_requirement,
                            "source": actual,
                            "dir": "/".join(actual.split("/")[:-1]),
                        }
                    )
            for group_name in parsed.get("uv_default_groups") or []:
                group_key = str(group_name)
                if group_key not in uv_default_groups:
                    uv_default_groups.append(group_key)
            if parsed.get("fastapi_entrypoint"):
                fastapi_entries.append((actual, str(parsed["fastapi_entrypoint"])))
            for group_name, names in (parsed.get("optional_groups") or {}).items():
                group_key = str(group_name)
                bucket = optional_dep_groups.setdefault(group_key, [])
                for name in names:
                    if name not in bucket:
                        bucket.append(name)
                optional_group_sources.setdefault(group_key, actual)
            for group_name, names in (parsed.get("dependency_groups") or {}).items():
                group_key = str(group_name)
                bucket = dependency_groups.setdefault(group_key, [])
                for name in names:
                    if name not in bucket:
                        bucket.append(name)
                if "pytest" in names or group_key not in dependency_group_sources:
                    dependency_group_sources[group_key] = actual
            if parsed.get("pytest_configured"):
                pytest_sources.append(actual)

        root_pyproject_state = next(
            (entry for entry in pyproject_entries if entry[0] == root_pyproject_path),
            None,
        )
        nested_pyproject_states = [
            entry for entry in pyproject_entries if entry[0] != root_pyproject_path
        ]
        primary_pyproject: tuple[str, dict[str, Any]] | None = None
        if root_pyproject_state and (
            root_pyproject_state[1].get("installable")
            or root_pyproject_state[1].get("project_name")
        ):
            primary_pyproject = root_pyproject_state
        if primary_pyproject is None:
            primary_pyproject = next(
                (
                    entry
                    for entry in nested_pyproject_states
                    if entry[1].get("installable")
                    or entry[1].get("project_name")
                    or entry[1].get("dependencies")
                ),
                None,
            )
        if primary_pyproject is None:
            primary_pyproject = root_pyproject_state or (
                nested_pyproject_states[0] if nested_pyproject_states else None
            )

        if primary_pyproject is not None:
            python_pyproject_path, primary_parsed = primary_pyproject
            python_working_dir = "/".join(python_pyproject_path.split("/")[:-1])
            pyproject_installable = bool(primary_parsed.get("installable"))
            python_project_name = str(primary_parsed.get("project_name") or "")
            python_classifiers.extend(primary_parsed.get("classifiers") or [])
            if root_pyproject_state and root_pyproject_state is not primary_pyproject:
                python_classifiers.extend(root_pyproject_state[1].get("classifiers") or [])
            build_backend = str(primary_parsed.get("build_backend") or "")
            parsed_scripts = primary_parsed.get("scripts") or {}
            if parsed_scripts:
                python_scripts = dict(parsed_scripts)
                scripts_source = python_pyproject_path

        primary_pyproject_is_nested = bool(
            primary_pyproject
            and python_working_dir
            and python_pyproject_path != (root_pyproject_path or "")
        )
        primary_install_target = (
            f"./{python_working_dir}" if primary_pyproject_is_nested else "."
        )

        fastapi_entrypoint = ""
        fastapi_entrypoint_source = ""
        if primary_pyproject and primary_pyproject[1].get("fastapi_entrypoint"):
            fastapi_entrypoint = str(primary_pyproject[1]["fastapi_entrypoint"])
            fastapi_entrypoint_source = primary_pyproject[0]
        elif fastapi_entries:
            fastapi_entrypoint_source, fastapi_entrypoint = fastapi_entries[0]

        python_uses_uv = bool(uv_workspace_patterns) and bool(python_pyproject_path)
        uv_label = ""
        if python_uses_uv:
            uv_label = (
                _directory_component_label(python_working_dir)
                or python_project_name
                or ""
            )
            required["uv"] = EXTRA_TOOL_SPECS["uv"]["why"]
            add_unique(technologies, "uv")

        def add_python_requirement(raw_spec: str, source: str) -> str:
            display = normalize_python_requirement(raw_spec)
            if not display:
                return ""
            dependencies.append(
                {
                    "name": "Python",
                    "requirement": display,
                    "source": source,
                    "group": "runtime",
                }
            )
            return display

        python_min_requirement = ""
        primary_requirement_entry = next(
            (
                entry
                for entry in requires_python_entries
                if python_pyproject_path and entry["source"] == python_pyproject_path
            ),
            requires_python_entries[0] if requires_python_entries else None,
        )
        if primary_requirement_entry is not None:
            python_min_requirement = add_python_requirement(
                primary_requirement_entry["raw"],
                primary_requirement_entry["source"],
            )
        if python_uses_uv and root_file("uv.lock"):
            lock_path = root_file("uv.lock") or "uv.lock"
            lock_text = read_manifest_at(lock_path, warn=False)
            if lock_text:
                lock_info = parse_uv_lock_info(lock_text, lock_path)
                lock_spec = str(lock_info.get("requires_python") or "")
                if lock_spec and not python_min_requirement:
                    python_min_requirement = add_python_requirement(lock_spec, lock_path)

        if python_min_requirement:
            required["Python"] = (
                "Create the virtual environment and run the Python project. "
                f"Requires Python {python_min_requirement}."
            )
            python_min_version = _minimum_python_version(python_min_requirement)
            if python_min_version and sys.version_info[:3] < python_min_version:
                running_python = ".".join(str(part) for part in sys.version_info[:3])
                warnings.append(
                    f"This project requires Python {python_min_requirement}, but the Python "
                    f"running this app is {running_python}. Install a compatible Python version "
                    "before running the Python setup steps."
                )

        if has_pipfile:
            actual = root_file("Pipfile") or "Pipfile"
            text = read_manifest("Pipfile")
            if text is not None:
                parsed = parse_pipfile(text, actual)
                python_dependencies.extend(parsed["dependencies"])
                if parsed["warning"]:
                    warnings.append(parsed["warning"])
            add_unique(technologies, "Pipenv")

        if has_setup_py:
            actual = root_file("setup.py") or "setup.py"
            text = read_manifest("setup.py")
            if text is not None:
                parsed = parse_setup_py(text, actual)
                python_dependencies.extend(parsed["dependencies"])
                if parsed.get("name") and not python_project_name:
                    python_project_name = str(parsed["name"])
                if parsed.get("scripts") and not python_scripts:
                    python_scripts = dict(parsed["scripts"])
                    scripts_source = actual

        if has_setup_cfg:
            actual = root_file("setup.cfg") or "setup.cfg"
            text = read_manifest("setup.cfg")
            if text is not None:
                parsed = parse_setup_cfg(text, actual)
                python_dependencies.extend(parsed["dependencies"])
                if parsed.get("project_name") and not python_project_name:
                    python_project_name = str(parsed["project_name"])
                if parsed.get("scripts") and not python_scripts:
                    python_scripts = dict(parsed["scripts"])
                    scripts_source = actual
                python_classifiers.extend(parsed.get("classifiers") or [])
                setup_cfg_optional_groups = parsed.get("optional_groups") or {}
                optional_dep_groups.update(setup_cfg_optional_groups)
                for group_name in setup_cfg_optional_groups:
                    optional_group_sources[str(group_name)] = actual
                if parsed.get("pytest_configured"):
                    pytest_sources.append(actual)
                if parsed["warning"]:
                    warnings.append(parsed["warning"])

        pytest_ini = root_file("pytest.ini")
        if pytest_ini:
            pytest_sources.append(pytest_ini)
        tox_ini = root_file("tox.ini")
        if tox_ini:
            tox_text = read_root_source("tox.ini")
            if tox_text and re.search(r"(?im)^\s*\[(?:tool:)?pytest\]\s*$", tox_text):
                pytest_sources.append(tox_ini)

        dependencies.extend(python_dependencies)

        # Classify the Python project before choosing install or run guidance.
        python_dep_bases = {_package_base_name(dep["name"]) for dep in python_dependencies}
        installable_python = pyproject_installable or has_setup_py
        root_python_entry = next((name for name in PYTHON_ENTRY_FILES if root_file(name)), None)
        normalized_project_name = python_project_name.strip().lower()
        if normalized_project_name in FRAMEWORK_TECHNOLOGIES:
            add_unique(technologies, FRAMEWORK_TECHNOLOGIES[normalized_project_name])
        framework_metadata = _has_framework_metadata(python_project_name, python_classifiers)
        framework_extension = _is_framework_extension(python_project_name, python_dep_bases)
        app_framework_dependency = bool(python_dep_bases & PYTHON_APP_FRAMEWORK_DEPENDENCIES)
        # Libraries/frameworks are importable packages without an app entry file.
        # Console scripts and app framework dependencies mark runnable CLI or web apps.
        python_library = bool(
            installable_python
            and root_python_entry is None
            and (
                framework_metadata
                or framework_extension
                or (not python_scripts and not app_framework_dependency)
            )
        )
        editable_supported = _editable_install_supported(
            build_backend, has_setup_py, installable_python
        )

        using_pipenv = False
        install_commands: list[str] = []
        if python_library and installable_python and not python_uses_uv:
            # The package metadata is the source of truth for installing a library.
            if has_requirements:
                install_commands.append("python -m pip install -r requirements.txt")
            install_commands.append(f"python -m pip install {primary_install_target}")
            add_unique(technologies, "pip")
        elif has_requirements and not python_uses_uv:
            install_commands.append("python -m pip install -r requirements.txt")
        elif pyproject_installable and not python_uses_uv:
            install_commands.append(f"python -m pip install {primary_install_target}")
            add_unique(technologies, "pip")
        elif has_pipfile and not python_uses_uv:
            using_pipenv = True
        elif has_setup_py and not python_uses_uv:
            install_commands.append("python -m pip install .")
            add_unique(technologies, "pip")
        install_command = bool(install_commands)
        has_optional_dev_install = (
            python_library and editable_supported and install_command
        )

        use_venv = False
        if using_pipenv:
            setup_steps.append(
                {
                    "title": "Install Python dependencies with Pipenv",
                    "detail": (
                        "Pipenv creates a separate environment for this project and installs "
                        "the packages listed in the Pipfile."
                    ),
                    "commands": [f"{python_cmd} -m pip install pipenv", "pipenv install"],
                }
            )
        elif install_commands:
            use_venv = True
            setup_steps.append(
                {
                    "title": "Create a Python virtual environment",
                    "detail": (
                        "A virtual environment keeps this project's packages separate from other "
                        "Python projects on your computer."
                    ),
                    "commands": [f"{python_cmd} -m venv .venv"],
                }
            )
            setup_steps.append(
                {
                    "title": "Activate the virtual environment",
                    "detail": (
                        "Run this in the same terminal. Next, choose either the basic installation "
                        "(recommended) or, if you plan to modify the source code, the optional "
                        "development installation below."
                        if has_optional_dev_install
                        else "Run this in the same terminal, then continue with the next step."
                    ),
                    "commands": [_activate_command()],
                }
            )
            if python_library:
                library_name = python_project_name or "the library"
                basic_install_note = (
                    "Most users only need this basic installation; you do not need the optional "
                    "development installation below unless you plan to modify the source code."
                )
                if len(install_commands) > 1:
                    install_title = (
                        "Basic installation (Recommended): Install "
                        f"{library_name} and listed requirements"
                    )
                    install_detail = (
                        "Installs the packages listed in requirements.txt, then installs "
                        f"{library_name} from the cloned source into the virtual environment so "
                        f"other Python code can import it. {basic_install_note}"
                    )
                else:
                    install_title = (
                        f"Basic installation (Recommended): Install the {python_project_name} library"
                        if python_project_name
                        else "Basic installation (Recommended): Install the Python library"
                    )
                    install_detail = (
                        f"Installs {library_name} from the cloned source into the virtual environment "
                        f"so other Python code can import it. {basic_install_note}"
                    )
            elif python_scripts and not root_python_entry:
                install_title = "Install the project and its command-line scripts"
                install_detail = (
                    "Installs the project from the cloned source into the virtual environment "
                    "and makes its console scripts available in the terminal."
                )
            else:
                install_title = "Install the Python dependencies"
                install_detail = "Install the packages listed in the project's Python configuration."
            setup_steps.append(
                {
                    "title": install_title,
                    "detail": install_detail,
                    "commands": install_commands,
                }
            )

        if using_pipenv:
            run_python = "pipenv run python"
        elif use_venv:
            run_python = "python"
        else:
            run_python = python_cmd

        if python_uses_uv:
            label_prefix = f"{uv_label}: " if uv_label else ""
            location = (
                f"the {python_working_dir} folder"
                if python_working_dir
                else "the project root"
            )
            config_location = python_pyproject_path or "pyproject.toml"
            setup_steps.append(
                {
                    "title": f"{label_prefix}Install Python dependencies with uv",
                    "detail": (
                        f"Run this from {location}. uv reads {config_location} and uv.lock, "
                        "creates or updates a virtual environment, and installs the project's "
                        "packages and default dependency groups."
                    ),
                    "commands": ["uv sync"],
                }
            )
            run_python = "uv run python"

        if has_optional_dev_install:
            library_label = python_project_name or "the library"
            backend_label = build_backend or (
                "setuptools (setup.py)" if has_setup_py else "setuptools"
            )
            setup_steps.append(
                {
                    "title": (
                        f"Optional development installation: Install {library_label} in editable mode"
                    ),
                    "detail": (
                        "Use this instead of the basic installation only if you are a developer who "
                        "wants to modify the source code. An editable install links the cloned source "
                        "to the virtual environment, so changes you make to the source code take effect "
                        "immediately. Normal users generally do not need both installation options. "
                        f"This project's {backend_label} build configuration supports editable installs."
                    ),
                    "commands": [f"{run_python} -m pip install -e {primary_install_target}"],
                }
            )

        has_pytest_dependency = "pytest" in python_dep_bases
        pytest_configured = bool(pytest_sources) or has_pytest_dependency

        if pytest_configured and python_uses_uv:
            add_unique(technologies, "pytest")
            uv_test_group = _find_test_group(dependency_groups)
            uv_test_group_kind = "dependency group" if uv_test_group else ""
            if not uv_test_group:
                uv_test_group = _find_test_group(optional_dep_groups)
                uv_test_group_kind = "optional dependency group" if uv_test_group else ""
            location = (
                f"the {python_working_dir} folder"
                if python_working_dir
                else "the project root"
            )
            uv_test_detail = (
                f"Runs the project's tests with pytest. Run this from {location}. "
            )
            uv_test_install_step: dict[str, Any] | None = None
            if uv_test_group and uv_test_group_kind == "dependency group":
                group_source = dependency_group_sources.get(
                    uv_test_group, python_pyproject_path or "pyproject.toml"
                )
                installed_by_default = (
                    uv_test_group == "dev"
                    or uv_test_group in uv_default_groups
                    or "all" in uv_default_groups
                )
                if installed_by_default:
                    uv_test_detail += (
                        f"Pytest is listed in the '{uv_test_group}' dependency group in "
                        f"{group_source}, which uv sync installs by default, so no separate test "
                        "dependency step is needed."
                    )
                else:
                    uv_test_install_step = {
                        "title": "Install test dependencies (needed before testing)",
                        "detail": (
                            f"Run this from {location}. Pytest is listed in the "
                            f"'{uv_test_group}' dependency group in {group_source}. This command "
                            "installs that group for the workspace."
                        ),
                        "commands": [f"uv sync --group {uv_test_group}"],
                    }
                    uv_test_detail += (
                        "The test dependencies installed in the previous step are required before "
                        "running this command."
                    )
            elif uv_test_group and uv_test_group_kind == "optional dependency group":
                group_source = optional_group_sources.get(
                    uv_test_group, python_pyproject_path or "pyproject.toml"
                )
                uv_test_install_step = {
                    "title": "Install test dependencies (needed before testing)",
                    "detail": (
                        f"Run this from {location}. Pytest is listed in the "
                        f"'{uv_test_group}' optional dependency group in {group_source}. This "
                        "command installs that optional dependency group for the workspace."
                    ),
                    "commands": [f"uv sync --extra {uv_test_group}"],
                }
                uv_test_detail += (
                    "The test dependencies installed in the previous step are required before "
                    "running this command."
                )
            else:
                uv_test_detail += (
                    "Pytest was detected, but no dependency group containing it was found in the "
                    "project configuration. Check the README for how to install test dependencies "
                    "before running this command."
                )
            if uv_test_install_step:
                testing_steps.append(uv_test_install_step)
            testing_steps.append(
                {
                    "title": "Run the test suite",
                    "detail": uv_test_detail,
                    "commands": ["uv run pytest"],
                }
            )

        if pytest_configured and not python_uses_uv:
            add_unique(technologies, "pytest")
            dep_test_group = _find_test_group(dependency_groups)
            optional_test_group = _find_test_group(optional_dep_groups)
            test_group = ""
            test_group_kind = ""
            test_group_source = ""
            test_location_note = (
                f"Run this from the {python_working_dir} folder. "
                if primary_pyproject_is_nested and python_working_dir
                else ""
            )
            if dep_test_group:
                test_group, test_group_kind = dep_test_group, "dependency group"
                test_group_source = dependency_group_sources.get(
                    dep_test_group, "pyproject.toml"
                )
            elif optional_test_group:
                test_group, test_group_kind = optional_test_group, "optional dependency group"
                test_group_source = optional_group_sources.get(
                    optional_test_group, "the project configuration"
                )

            pytest_entries = [
                dep
                for dep in python_dependencies
                if _package_base_name(dep["name"]) == "pytest"
            ]
            pytest_runtime_sources: list[str] = []
            pytest_other_groups: list[str] = []
            for dep in pytest_entries:
                if dep["group"] == "runtime":
                    add_unique(pytest_runtime_sources, dep["source"])
                else:
                    add_unique(pytest_other_groups, dep["group"])

            # Was pytest installed by the normal setup steps, or does it need its own step?
            pytest_runtime_installed = False
            if pytest_runtime_sources:
                if python_library:
                    pytest_runtime_installed = install_command
                elif has_requirements:
                    pytest_runtime_installed = any(
                        dep["source"].lower() == "requirements.txt"
                        for dep in pytest_entries
                        if dep["group"] == "runtime"
                    )
                elif using_pipenv or install_command:
                    pytest_runtime_installed = True

            unique_sources: list[str] = []
            for source_name in pytest_sources:
                add_unique(unique_sources, source_name)
            config_sentence = ""
            if unique_sources:
                config_sentence = "Pytest is configured in " + ", ".join(unique_sources) + "."

            test_install_step: dict[str, Any] | None = None
            if test_group_kind == "dependency group":
                test_install_step = {
                    "title": "Install test dependencies (needed before testing)",
                    "detail": (
                        test_location_note
                        + "You only need these test dependencies to run the tests. They are not part "
                        f"of the basic installation; they are listed in the '{test_group}' dependency "
                        f"group in {test_group_source}. The command below installs that group "
                        "(pip 25.1 or newer is needed for --group)."
                    ),
                    "commands": [f"{run_python} -m pip install --group {test_group}"],
                }
                dependency_sentence = (
                    "The test dependencies installed in the previous step are required before "
                    "running this command."
                )
            elif test_group_kind == "optional dependency group" and installable_python:
                if editable_supported:
                    test_install_command = (
                        f'{run_python} -m pip install -e ".[{test_group}]"'
                    )
                else:
                    test_install_command = f'{run_python} -m pip install ".[{test_group}]"'
                test_install_step = {
                    "title": "Install test dependencies (needed before testing)",
                    "detail": (
                        test_location_note
                        + "You only need these test dependencies to run the tests. They are not part "
                        f"of the basic installation; they are listed in the '{test_group}' optional "
                        f"dependency group in {test_group_source}. The command below installs the "
                        "project together with that group."
                    ),
                    "commands": [test_install_command],
                }
                dependency_sentence = (
                    "The test dependencies installed in the previous step are required before "
                    "running this command."
                )
            elif test_group_kind == "optional dependency group":
                dependency_sentence = (
                    f"Pytest is listed in the optional dependency group '{test_group}' in "
                    f"{test_group_source}, but the repository does not have installable project "
                    "metadata (pyproject.toml or setup.py), so no automatic install command is "
                    "shown. Check the README for how to install the test dependencies before "
                    "running this command."
                )
            elif pytest_runtime_installed:
                dependency_sentence = (
                    "Pytest is included in the regular Python dependencies installed by the setup "
                    "steps above, so no separate test dependency installation is needed."
                )
            elif pytest_runtime_sources:
                dependency_sentence = (
                    "Pytest is listed in the regular Python dependencies, but the setup steps "
                    "above do not install that source. Check the README for how to install the "
                    "test dependencies before running this command."
                )
            elif pytest_other_groups:
                group_names = ", ".join(f"'{group}'" for group in pytest_other_groups)
                dependency_sentence = (
                    f"Pytest is listed in the project's {group_names} dependency group, which the "
                    "setup steps above do not install automatically. Check the README for how to "
                    "install the test dependencies before running this command."
                )
            else:
                dependency_sentence = (
                    "Pytest is not listed in the project's Python configuration, so you must "
                    "install pytest yourself in the virtual environment before running this "
                    "command. No install command is generated because the repository does not "
                    "list it."
                )

            test_detail = f"{test_location_note}Runs the project's tests with pytest."
            if config_sentence:
                test_detail += " " + config_sentence
            test_detail += " " + dependency_sentence
            if test_install_step:
                testing_steps.append(test_install_step)
            testing_steps.append(
                {
                    "title": "Run the test suite",
                    "detail": test_detail,
                    "commands": [f"{run_python} -m pytest"],
                }
            )

        py_names = [dep["name"].lower() for dep in python_dependencies]

        def has_py_dep(fragment: str) -> bool:
            return any(fragment in name for name in py_names)

        python_run_commands: list[dict[str, str]] = []
        framework_entry_unclear = False
        if python_library:
            library_label = f"the {python_project_name} " if python_project_name else "a "
            warnings.append(
                f"This repository is {library_label}Python library/framework, not necessarily a "
                "standalone application. It is built to be installed and imported by other projects, "
                "so there is no automatic command to run it as an app. Check the README for how to "
                "use it in your own project."
            )
        elif fastapi_entrypoint and has_py_dep("fastapi"):
            location = (
                f"the {python_working_dir} folder"
                if python_working_dir
                else "the project root"
            )
            fastapi_dev_command = (
                "uv run fastapi dev" if python_uses_uv else "fastapi dev"
            )
            fastapi_label = (
                f"{uv_label} development: Start the FastAPI development server"
                if uv_label
                else "Start the FastAPI development server"
            )
            python_run_commands.append(
                {
                    "label": fastapi_label,
                    "command": fastapi_dev_command,
                    "note": (
                        f"Run this from {location}. It uses the FastAPI entrypoint "
                        f"'{fastapi_entrypoint}' configured in {fastapi_entrypoint_source}."
                    ),
                }
            )
        elif root_file("manage.py") and has_py_dep("django"):
            python_run_commands.extend(
                [
                    {
                        "label": "Apply Django database migrations",
                        "command": f"{run_python} manage.py migrate",
                        "note": "Run this once before starting the Django server for the first time.",
                    },
                    {
                        "label": "Start the Django development server",
                        "command": f"{run_python} manage.py runserver",
                        "note": "The development server is usually available at http://127.0.0.1:8000.",
                    },
                ]
            )
        elif has_py_dep("streamlit"):
            entry = next(
                (
                    root_file(name)
                    for name in ("streamlit_app.py", "app.py", "main.py")
                    if root_file(name)
                ),
                None,
            )
            if entry:
                python_run_commands.append(
                    {
                        "label": "Start the Streamlit app",
                        "command": f"{run_python} -m streamlit run {entry}",
                        "note": (
                            f"Runs the Streamlit script {entry} found in the repository root. "
                            "Check README if the project uses a different entry file."
                        ),
                    }
                )
        elif has_py_dep("flask"):
            flask_entry = next(
                (
                    root_file(name)
                    for name in ("app.py", "wsgi.py", "main.py")
                    if root_file(name)
                ),
                None,
            )
            if flask_entry:
                module = Path(flask_entry).stem
                source = read_root_source(flask_entry)
                attr = _framework_app_attribute(source or "", "Flask", allow_factory=True)
                if attr:
                    python_run_commands.append(
                        {
                            "label": "Start the Flask development server",
                            "command": f"{run_python} -m flask --app {module}:{attr} run",
                            "note": (
                                f"Starts the Flask app '{attr}' detected in {flask_entry} with Flask's "
                                "built-in development server. Check README for required environment "
                                "variables or a different start command."
                            ),
                        }
                    )
            else:
                framework_entry_unclear = True
                warnings.append(
                    "Flask is listed as a dependency, but no app.py, wsgi.py, or main.py entry file "
                    "was found at the repository root. Check README for the run command."
                )
        elif has_py_dep("fastapi") and has_py_dep("uvicorn"):
            fastapi_entry = next(
                (
                    root_file(name)
                    for name in ("main.py", "app.py")
                    if root_file(name)
                ),
                None,
            )
            if fastapi_entry:
                module = Path(fastapi_entry).stem
                source = read_root_source(fastapi_entry)
                attr = _framework_app_attribute(source or "", "FastAPI")
                if attr:
                    python_run_commands.append(
                        {
                            "label": "Start the FastAPI development server",
                            "command": f"{run_python} -m uvicorn {module}:{attr} --reload",
                            "note": (
                                f"Starts the FastAPI app '{attr}' detected in {fastapi_entry} with "
                                "Uvicorn's auto-reload option for local development. Check README for "
                                "required environment variables or a different start command."
                            ),
                        }
                    )
            else:
                framework_entry_unclear = True
                warnings.append(
                    "FastAPI and Uvicorn are listed as dependencies, but no main.py or app.py entry "
                    "file was found at the repository root. Check README for the run command."
                )

        if not python_library and not python_run_commands and not framework_entry_unclear:
            entry = next(
                (root_file(name) for name in PYTHON_RUN_ENTRY_FILES if root_file(name)),
                None,
            )
            if entry:
                python_run_commands.append(
                    {
                        "label": "Run the Python program",
                        "command": f"{run_python} {entry}",
                        "note": (
                            f"Runs the root entry file {entry} found in the repository. Check README "
                            "if the project needs arguments, environment variables, or a different "
                            "starting file."
                        ),
                    }
                )
            elif python_scripts:
                for script_name in list(python_scripts)[:5]:
                    script_command = (
                        f"uv run {script_name}" if python_uses_uv else script_name
                    )
                    python_run_commands.append(
                        {
                            "label": f"Run the {script_name} command-line program",
                            "command": script_command,
                            "note": (
                                f"Installed by the console script entry point '{script_name}' in "
                                f"{scripts_source or 'the project configuration'}. Check README for "
                                "the arguments or subcommands to use."
                            ),
                        }
                    )

        if python_run_commands:
            run_commands.extend(python_run_commands)
        elif not python_library and not framework_entry_unclear:
            warnings.append(
                "No reliable Python run command was detected: no supported entry point (such as "
                "main.py, app.py, or manage.py) or configured start command was found. Check the "
                "README for how to start the project."
            )

        if not (
            has_requirements
            or has_pyproject
            or has_pipfile
            or has_setup_py
            or has_setup_cfg
        ) and not pyproject_entries:
            warnings.append(
                "Python files were found, but no requirements.txt, pyproject.toml, Pipfile, "
                "setup.py, or setup.cfg was found. There may be no extra packages to install."
            )

    # ------------------------------------------------------------------
    # Node.js
    # ------------------------------------------------------------------
    if package_json_present:
        required["Node.js"] = "Run JavaScript tooling and the project's package manager."
        add_unique(technologies, "Node.js")
        node_result: dict[str, Any] = {
            "dependencies": [],
            "scripts": {},
            "package_manager": "",
            "workspaces": [],
            "warning": "",
        }
        root_package_path = root_file("package.json") or "package.json"
        root_package_text = read_manifest("package.json")
        root_package_present = root_package_text is not None
        if root_package_text is not None:
            node_result = parse_package_json(root_package_text, root_package_path)
            dependencies.extend(node_result["dependencies"])
            if node_result["warning"]:
                warnings.append(node_result["warning"])

        bun_lock_path = root_file("bun.lock")
        bun_lock_workspaces: list[str] = []
        if bun_lock_path:
            bun_lock_text = read_manifest_at(bun_lock_path, warn=False)
            if bun_lock_text:
                bun_lock_info = parse_bun_lock_info(bun_lock_text, bun_lock_path)
                bun_lock_workspaces = list(bun_lock_info.get("workspaces") or [])

        workspace_patterns: list[str] = []
        for pattern in list(node_result.get("workspaces") or []) + bun_lock_workspaces:
            if pattern not in workspace_patterns:
                workspace_patterns.append(pattern)
        declared_workspace_paths = (
            _expand_workspace_patterns(workspace_patterns, paths, "package.json")
            if root_package_present
            else []
        )
        declared_workspace_set = set(declared_workspace_paths)
        nested_package_paths: list[str] = []
        for candidate in list(declared_workspace_paths) + list(nested_package_candidates):
            if candidate == root_package_path or candidate in nested_package_paths:
                continue
            nested_package_paths.append(candidate)

        workspace_states: list[tuple[str, dict[str, Any]]] = []
        standalone_nested_states: list[tuple[str, dict[str, Any]]] = []
        for actual in nested_package_paths[:12]:
            text = read_manifest_at(actual)
            if text is None:
                continue
            parsed = parse_package_json(text, actual)
            dependencies.extend(parsed["dependencies"])
            if parsed["warning"]:
                warnings.append(parsed["warning"])
            if actual in declared_workspace_set:
                workspace_states.append((actual, parsed))
            else:
                standalone_nested_states.append((actual, parsed))
            add_important_file(
                actual,
                "JavaScript workspace package settings, scripts, and dependencies",
            )

        package_manager_field = str(node_result.get("package_manager") or "")
        declared_manager = package_manager_field.split("@", 1)[0].lower()
        nested_declared_managers = [
            str(parsed.get("package_manager") or "").split("@", 1)[0].lower()
            for _, parsed in workspace_states + standalone_nested_states
            if parsed.get("package_manager")
        ]
        has_bun_lock = (
            root_file("bun.lock") is not None or root_file("bun.lockb") is not None
        )
        if declared_manager == "bun" or (not declared_manager and has_bun_lock):
            node_pm_key = "Bun"
        elif declared_manager == "yarn":
            node_pm_key = "Yarn"
        elif declared_manager == "pnpm":
            node_pm_key = "pnpm"
        elif declared_manager == "npm":
            node_pm_key = "npm"
        elif has_bun_lock or "bun" in nested_declared_managers:
            node_pm_key = "Bun"
        elif root_file("pnpm-lock.yaml"):
            node_pm_key = "pnpm"
        elif root_file("yarn.lock"):
            node_pm_key = "Yarn"
        else:
            node_pm_key = "npm"

        pm_command = {
            "npm": "npm",
            "Yarn": "yarn",
            "pnpm": "pnpm",
            "Bun": "bun",
        }[node_pm_key]
        pm_label = {
            "npm": "npm",
            "Yarn": "Yarn",
            "pnpm": "pnpm",
            "Bun": "Bun",
        }[node_pm_key]
        add_unique(technologies, pm_label)
        required[node_pm_key] = EXTRA_TOOL_SPECS[node_pm_key]["why"]

        workspace_dirs: list[str] = []
        frontend_workspace: tuple[str, dict[str, Any]] | None = None
        for actual, parsed in workspace_states:
            directory = "/".join(actual.split("/")[:-1])
            if directory and directory not in workspace_dirs:
                workspace_dirs.append(directory)
            if (
                frontend_workspace is None
                and directory
                and any(
                    part.lower() == "frontend" for part in directory.split("/")
                )
            ):
                frontend_workspace = (directory, parsed)

        primary_standalone: tuple[str, dict[str, Any]] | None = None
        if not root_package_present and standalone_nested_states:
            primary_standalone = next(
                (
                    entry
                    for entry in standalone_nested_states
                    if any(
                        part.lower() == "frontend"
                        for part in entry[0].split("/")[:-1]
                    )
                ),
                standalone_nested_states[0],
            )

        primary_package_result: dict[str, Any] | None = None
        if root_package_present:
            primary_package_result = node_result
        elif primary_standalone is not None:
            primary_package_result = primary_standalone[1]
        if primary_package_result is not None:
            package_name = str(primary_package_result.get("name") or "").strip().lower()
            if package_name in FRAMEWORK_TECHNOLOGIES:
                add_unique(technologies, FRAMEWORK_TECHNOLOGIES[package_name])
        node_library_label = (
            _node_package_library_label(primary_package_result)
            if primary_package_result is not None
            else ""
        )

        if frontend_workspace:
            workspace_summary = ", ".join(workspace_dirs[:5])
            setup_steps.append(
                {
                    "title": f"Frontend: Install dependencies with {pm_label}",
                    "detail": (
                        f"From the project root, {pm_label} reads package.json and installs "
                        "the workspace packages declared for the frontend"
                        + (f" ({workspace_summary})." if workspace_summary else ".")
                    ),
                    "commands": [f"{pm_command} install"],
                }
            )
        elif workspace_states:
            workspace_summary = ", ".join(workspace_dirs[:5])
            setup_steps.append(
                {
                    "title": f"Install workspace JavaScript dependencies with {pm_label}",
                    "detail": (
                        f"From the project root, {pm_label} reads package.json and installs "
                        f"the declared workspace packages ({workspace_summary})."
                    ),
                    "commands": [f"{pm_command} install"],
                }
            )
        elif primary_standalone is not None:
            primary_package_path, _ = primary_standalone
            primary_package_dir = "/".join(primary_package_path.split("/")[:-1])
            primary_package_label = (
                _directory_component_label(primary_package_dir)
                or primary_package_dir
            )
            primary_is_frontend = any(
                part.lower() == "frontend"
                for part in primary_package_dir.split("/")
            )
            setup_steps.append(
                {
                    "title": (
                        f"Frontend: Install dependencies with {pm_label}"
                        if primary_is_frontend
                        else f"{primary_package_label}: Install dependencies with {pm_label}"
                    ),
                    "detail": (
                        f"Run this from the {primary_package_dir} folder. {pm_label} reads "
                        f"{primary_package_path} and installs the package's JavaScript dependencies."
                    ),
                    "commands": [f"{pm_command} install"],
                }
            )
        else:
            setup_steps.append(
                {
                    "title": f"Install Node.js dependencies with {pm_label}",
                    "detail": "This reads package.json and installs the project's JavaScript packages.",
                    "commands": [f"{pm_command} install"],
                }
            )

        def node_script_target(script_text: str) -> str:
            match = re.search(r"--filter(?:=|\s+)([^\s]+)", script_text)
            if not match:
                match = re.search(r"--workspace(?:=|\s+)([^\s]+)", script_text)
            return match.group(1).strip("'\"") if match else ""

        package_scripts = node_result.get("scripts") or {}
        script_choices = (
            ("dev", "Start the development server"),
            ("start", "Start the project"),
            ("serve", "Start the local server"),
            ("preview", "Preview the built project"),
        )
        node_run_commands: list[dict[str, str]] = []
        for script_name, default_label in script_choices:
            if script_name not in package_scripts:
                continue
            script_text = str(package_scripts.get(script_name) or "")
            target = node_script_target(script_text)
            is_frontend_target = target.lower() == "frontend" or (
                frontend_workspace is not None
                and script_name == "dev"
                and not target
            )
            if is_frontend_target:
                label = (
                    "Frontend development: Start the frontend development server"
                    if script_name == "dev"
                    else f"Frontend: {default_label}"
                )
            elif target:
                label = (
                    f"{_directory_component_label(target)}: {default_label}"
                )
            else:
                label = default_label
            note = f"Script '{script_name}' from package.json."
            if frontend_workspace or target:
                note = f"Run this from the project root. {note}"
            if target:
                note += f" It targets the '{target}' workspace."
            node_run_commands.append(
                {
                    "label": label,
                    "command": f"{pm_command} run {script_name}",
                    "note": note,
                }
            )

        if not node_run_commands and workspace_states:
            for actual, parsed in workspace_states[:4]:
                workspace_dir = "/".join(actual.split("/")[:-1])
                workspace_name = workspace_dir.split("/")[-1] if workspace_dir else ""
                workspace_scripts = parsed.get("scripts") or {}
                script_name = next(
                    (name for name, _ in script_choices if name in workspace_scripts),
                    "",
                )
                if not workspace_name or not script_name:
                    continue
                if node_pm_key == "Bun":
                    workspace_command = (
                        f"bun run --filter {workspace_name} {script_name}"
                    )
                elif node_pm_key == "pnpm":
                    workspace_command = (
                        f"pnpm --filter {workspace_dir} run {script_name}"
                    )
                elif node_pm_key == "Yarn":
                    workspace_command = (
                        f"yarn workspace {workspace_name} run {script_name}"
                    )
                else:
                    workspace_command = (
                        f"npm --workspace {workspace_dir} run {script_name}"
                    )
                default_label = dict(script_choices).get(
                    script_name, "Start the project"
                )
                node_run_commands.append(
                    {
                        "label": (
                            f"{_directory_component_label(workspace_dir)}: {default_label}"
                        ),
                        "command": workspace_command,
                        "note": (
                            f"Runs script '{script_name}' from {actual} using the "
                            f"workspace declared in package.json."
                        ),
                    }
                )

        if not node_run_commands and primary_standalone is not None:
            primary_package_path, primary_package = primary_standalone
            primary_package_dir = "/".join(primary_package_path.split("/")[:-1])
            primary_package_label = (
                _directory_component_label(primary_package_dir)
                or primary_package_dir
            )
            primary_is_frontend = any(
                part.lower() == "frontend"
                for part in primary_package_dir.split("/")
            )
            primary_scripts = primary_package.get("scripts") or {}
            for script_name, default_label in script_choices:
                if script_name not in primary_scripts:
                    continue
                if primary_is_frontend:
                    label = (
                        "Frontend development: Start the frontend development server"
                        if script_name == "dev"
                        else f"Frontend: {default_label}"
                    )
                else:
                    label = f"{primary_package_label}: {default_label}"
                node_run_commands.append(
                    {
                        "label": label,
                        "command": f"{pm_command} run {script_name}",
                        "note": (
                            f"Run this from the {primary_package_dir} folder. "
                            f"Script '{script_name}' from {primary_package_path}."
                        ),
                    }
                )

        if node_run_commands:
            run_commands.extend(node_run_commands)
        elif node_library_label:
            library_phrase = (
                "a Node.js framework/library"
                if node_library_label == "Node.js framework/library"
                else f"the {node_library_label} Node.js framework/library"
            )
            warnings.append(
                f"This repository is {library_phrase}, not necessarily a standalone application. "
                "It is built to be installed and imported by other projects, so there is no automatic "
                "command to start it as an app. Check the README for how to use it in your own project."
            )
        else:
            warnings.append(
                "package.json was found, but it has no common start script "
                "(dev, start, serve, or preview). Check README for the run command."
            )

        if root_package_present:
            test_manifest_path = root_package_path
            test_manifest_scripts = node_result.get("scripts") or {}
            test_manifest_dependencies = node_result.get("dependencies") or []
            test_manifest_dir = ""
        elif primary_standalone is not None:
            test_manifest_path, test_package_result = primary_standalone
            test_manifest_scripts = test_package_result.get("scripts") or {}
            test_manifest_dependencies = test_package_result.get("dependencies") or []
            test_manifest_dir = "/".join(test_manifest_path.split("/")[:-1])
        else:
            test_manifest_path = ""
            test_manifest_scripts = {}
            test_manifest_dependencies = []
            test_manifest_dir = ""

        def is_placeholder_test_script(script_text: str) -> bool:
            lowered = script_text.lower()
            return "no test specified" in lowered and "exit 1" in lowered

        test_script_name = ""
        test_script_text = ""
        test_script_candidates: list[str] = []
        if "test" in test_manifest_scripts:
            test_script_candidates.append("test")
        for candidate_name in test_manifest_scripts:
            lowered_name = str(candidate_name).lower()
            if candidate_name != "test" and lowered_name.startswith(
                ("test:", "test-", "test_")
            ):
                test_script_candidates.append(candidate_name)
        for candidate_name in test_script_candidates:
            raw_script = str(test_manifest_scripts.get(candidate_name) or "").strip()
            if raw_script and not is_placeholder_test_script(raw_script):
                test_script_name = candidate_name
                test_script_text = raw_script
                break

        test_script_targets_workspace = bool(
            test_script_text
            and workspace_states
            and (
                node_script_target(test_script_text)
                or re.search(r"--(?:filter|workspace)(?:=|\s)", test_script_text)
            )
        )
        if test_script_name and not test_script_targets_workspace:
            test_framework, framework_entry = _detect_node_test_framework(
                test_script_text, test_manifest_dependencies
            )
            if test_framework:
                add_unique(technologies, test_framework)
            if test_script_name == "test" and node_pm_key in ("npm", "Yarn", "pnpm"):
                test_command = f"{pm_command} test"
            else:
                test_command = f"{pm_command} run {test_script_name}"
            test_detail = ""
            if test_manifest_dir:
                test_detail += f"Run this from the {test_manifest_dir} folder. "
            test_detail += (
                f"Runs the '{test_script_name}' script configured in {test_manifest_path}."
            )
            if test_framework:
                test_detail += f" Testing framework: {test_framework}"
                if framework_entry is not None:
                    dependency_group = str(framework_entry.get("group") or "")
                    group_label = (
                        "development dependency"
                        if dependency_group == "development"
                        else f"{dependency_group or 'package'} dependency"
                    )
                    test_detail += (
                        f" ({framework_entry['name']} {framework_entry.get('requirement', '')}, "
                        f"listed as a {group_label} in {test_manifest_path})"
                    )
                test_detail += "."
            else:
                test_detail += (
                    " No separate testing framework was identified from the manifest; "
                    "this command runs only the script configured in the repository."
                )
            test_detail += (
                f" The {pm_label} install step installs the packages listed in "
                f"{test_manifest_path}, including test dependencies."
            )
            testing_steps.append(
                {
                    "title": (
                        f"Run the test suite with {test_framework}"
                        if test_framework
                        else "Run the test suite"
                    ),
                    "detail": test_detail,
                    "commands": [test_command],
                }
            )

    # ------------------------------------------------------------------
    # Java (Maven and Gradle)
    # ------------------------------------------------------------------
    has_pom = root_file("pom.xml") is not None
    gradle_build_file = root_file("build.gradle") or root_file("build.gradle.kts")
    if has_pom or gradle_build_file:
        java_project = True
        required["Java (JDK)"] = "Compile the Java project with javac and run it with the Java runtime."
        if has_pom:
            add_unique(technologies, "Maven")
        if gradle_build_file:
            add_unique(technologies, "Gradle")

        if has_pom:
            actual = root_file("pom.xml") or "pom.xml"
            text = read_manifest("pom.xml")
            pom_result: dict[str, Any] = {
                "dependencies": [],
                "parent_artifact": "",
                "warning": "",
            }
            if text is not None:
                pom_result = parse_pom_xml(text, actual)
                dependencies.extend(pom_result["dependencies"])
                if pom_result["warning"]:
                    warnings.append(pom_result["warning"])

            pom_names = [dep["name"].lower() for dep in pom_result["dependencies"]]
            pom_text = (text or "").lower()
            spring_boot = "spring-boot" in pom_text or "spring-boot" in pom_names
            quarkus = "quarkus" in pom_text or any("quarkus" in name for name in pom_names)

            wrapper = root_file("mvnw.cmd" if IS_WINDOWS else "mvnw")
            if wrapper:
                maven_cmd = r".\mvnw.cmd" if IS_WINDOWS else "./mvnw"
            else:
                maven_cmd = "mvn"
                required["Maven"] = EXTRA_TOOL_SPECS["Maven"]["why"]

            build_command = f"{maven_cmd} clean package -DskipTests"
            setup_steps.append(
                {
                    "title": "Build the Java project with Maven",
                    "detail": (
                        "Maven downloads the project's Java dependencies and compiles it. "
                        "The first build can take a few minutes."
                    ),
                    "commands": [build_command],
                }
            )
            if spring_boot:
                run_commands.append(
                    {
                        "label": "Start the Spring Boot application",
                        "command": f"{maven_cmd} spring-boot:run",
                        "note": "Spring Boot runs the application from the Maven project.",
                    }
                )
            elif quarkus:
                run_commands.append(
                    {
                        "label": "Start the Quarkus development server",
                        "command": f"{maven_cmd} quarkus:dev",
                        "note": "Quarkus dev mode starts the application for local development.",
                    }
                )
            else:
                run_commands.append(
                    {
                        "label": "Build the Java project",
                        "command": build_command,
                        "note": (
                            "No standard Java run command was detected. Check README for how to "
                            "start the built application."
                        ),
                    }
                )

        elif gradle_build_file:
            actual = gradle_build_file
            text = read_manifest(actual)
            gradle_result: dict[str, Any] = {"dependencies": [], "warning": ""}
            if text is not None:
                gradle_result = parse_gradle(text, actual)
                dependencies.extend(gradle_result["dependencies"])
                if gradle_result["warning"]:
                    warnings.append(gradle_result["warning"])

            gradle_names = [dep["name"].lower() for dep in gradle_result["dependencies"]]
            gradle_text = (text or "").lower()
            spring_boot = "spring-boot" in gradle_text or "spring-boot" in gradle_names
            quarkus = "quarkus" in gradle_text or any("quarkus" in name for name in gradle_names)

            wrapper = root_file("gradlew.bat" if IS_WINDOWS else "gradlew")
            if wrapper:
                gradle_cmd = r".\gradlew.bat" if IS_WINDOWS else "./gradlew"
            else:
                gradle_cmd = "gradle"
                required["Gradle"] = EXTRA_TOOL_SPECS["Gradle"]["why"]

            build_command = f"{gradle_cmd} build -x test"
            setup_steps.append(
                {
                    "title": "Build the Java project with Gradle",
                    "detail": (
                        "Gradle downloads the project's Java dependencies and compiles it. "
                        "The first build can take a few minutes."
                    ),
                    "commands": [build_command],
                }
            )
            if spring_boot:
                run_commands.append(
                    {
                        "label": "Start the Spring Boot application",
                        "command": f"{gradle_cmd} bootRun",
                        "note": "Spring Boot runs the application from the Gradle project.",
                    }
                )
            elif quarkus:
                run_commands.append(
                    {
                        "label": "Start the Quarkus development server",
                        "command": f"{gradle_cmd} quarkusDev",
                        "note": "Quarkus dev mode starts the application for local development.",
                    }
                )
            else:
                run_commands.append(
                    {
                        "label": "Build the Java project",
                        "command": build_command,
                        "note": (
                            "No standard Java run command was detected. Check README for how to "
                            "start the built application."
                        ),
                    }
                )

    # ------------------------------------------------------------------
    # C and C++
    # ------------------------------------------------------------------
    c_files = [
        path
        for path in paths
        if path.lower().endswith(".c") and _is_project_source_path(path)
    ]
    cpp_files = [
        path
        for path in paths
        if path.lower().endswith((".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx"))
        and _is_project_source_path(path)
    ]
    c_header_files = [
        path
        for path in paths
        if path.lower().endswith(".h") and _is_project_source_path(path)
    ]
    primary_language = language_names[0] if language_names else ""
    needs_cpp = bool(cpp_files) or primary_language == "C++"
    # For header-only C libraries, GitHub may report C as the primary language
    # even though there are no .c source files.
    needs_c = bool(c_files) or (primary_language == "C" and bool(c_header_files))
    has_cmake = root_file("CMakeLists.txt") is not None
    makefile_name = root_file("Makefile") or root_file("makefile") or root_file("GNUmakefile")
    has_make = makefile_name is not None
    # A Makefile alone does not mean this is a C/C++ project: Go, Python, and
    # other projects often use Make as a task runner. Only use Make for C/C++
    # when C or C++ sources (or CMake) were also found.
    c_cpp_project = needs_c or needs_cpp or has_cmake

    if c_cpp_project:
        if needs_c and needs_cpp:
            gcc_why = "Compile the project's C code with gcc and C++ code with g++."
        elif needs_cpp:
            gcc_why = "Compile the project's C++ code with g++."
        else:
            gcc_why = "Compile the project's C code with gcc."
        required["GCC"] = gcc_why

        if has_cmake:
            add_unique(technologies, "CMake")
        if has_make:
            add_unique(technologies, "Make")

        if has_cmake:
            required["CMake"] = EXTRA_TOOL_SPECS["CMake"]["why"]
            configure_command = "cmake -S . -B build"
            build_command = "cmake --build build"
            setup_steps.append(
                {
                    "title": "Configure and build the C/C++ project with CMake",
                    "detail": (
                        "CMake creates a build folder, finds the compilers, and compiles the project."
                    ),
                    "commands": [configure_command, build_command],
                }
            )
            run_commands.extend(
                [
                    {
                        "label": "Configure the build with CMake",
                        "command": configure_command,
                        "note": "Run this once to create the build files.",
                    },
                    {
                        "label": "Compile the C/C++ project",
                        "command": build_command,
                        "note": (
                            "The compiled program is written inside the build folder. "
                            "Check README for its name and how to launch it."
                        ),
                    },
                ]
            )
        elif has_make:
            required["Make"] = EXTRA_TOOL_SPECS["Make"]["why"]
            setup_steps.append(
                {
                    "title": "Build the project with Make",
                    "detail": "Make runs the build steps written in the project's Makefile.",
                    "commands": ["make"],
                }
            )
            run_commands.append(
                {
                    "label": "Build the project with Make",
                    "command": "make",
                    "note": "Check README for how to launch the program that Make builds.",
                }
            )
        else:
            entry = next(
                (
                    name
                    for name in ("main.cpp", "main.cc", "main.cxx", "main.c")
                    if root_file(name)
                ),
                None,
            )
            if entry:
                is_cpp = entry.lower().endswith((".cpp", ".cc", ".cxx"))
                compiler = "g++" if is_cpp else "gcc"
                compile_command = f"{compiler} {entry} -o main"
                run_program = r".\main.exe" if IS_WINDOWS else "./main"
                language_label = "C++" if is_cpp else "C"
                setup_steps.append(
                    {
                        "title": f"Compile the {language_label} program",
                        "detail": (
                            f"This compiles the detected {entry} file with {compiler}. "
                            "Check README if the project needs more files or extra compiler flags."
                        ),
                        "commands": [compile_command],
                    }
                )
                run_commands.extend(
                    [
                        {
                            "label": f"Compile the {language_label} program",
                            "command": compile_command,
                            "note": "Run this after changing the source code.",
                        },
                        {
                            "label": "Run the compiled program",
                            "command": run_program,
                            "note": (
                                "This assumes the file only needs the shown compile command. "
                                "Check README for extra files or flags."
                            ),
                        },
                    ]
                )
            else:
                warnings.append(
                    "C/C++ files were detected, but no CMakeLists.txt, Makefile, or "
                    "main.c/main.cpp file was found at the repository root. "
                    "Check README for build instructions."
                )

    # ------------------------------------------------------------------
    # Go
    # ------------------------------------------------------------------
    if root_file("go.mod"):
        go_project = True
        add_unique(technologies, "Go modules")
        required["Go"] = EXTRA_TOOL_SPECS["Go"]["why"]
        actual = root_file("go.mod") or "go.mod"
        text = read_manifest("go.mod")
        if text is not None:
            parsed = parse_go_mod(text, actual)
            dependencies.extend(parsed["dependencies"])
        setup_steps.append(
            {
                "title": "Download Go dependencies",
                "detail": "Go reads go.mod and downloads the modules used by the project.",
                "commands": ["go mod download"],
            }
        )
        go_root_sources = [
            name
            for name in root_files
            if name.lower().endswith(".go") and not name.lower().endswith("_test.go")
        ]
        if not go_root_sources:
            warnings.append(
                "go.mod was found, but no Go source file was found in the repository root. "
                "Check README for the run command and folder."
            )
        else:
            # All non-test .go files in one folder share a package, so reading
            # the first root source file tells us whether `go run .` can work.
            go_source = fetch_raw_text(owner, repo, branch, go_root_sources[0])
            if go_source is None:
                warnings.append(
                    f"Could not read {go_root_sources[0]}; no Go run command was suggested. "
                    "Check README for how to run the project."
                )
            elif re.search(r"(?m)^\s*package\s+main\b", go_source):
                run_commands.append(
                    {
                        "label": "Run the Go program",
                        "command": "go run .",
                        "note": (
                            "This is the usual command for a Go program in the repository root. "
                            "Check README if it needs flags or a different folder."
                        ),
                    }
                )
            else:
                warnings.append(
                    "go.mod was found, but the Go files in the repository root are not a "
                    "runnable 'package main' program (this may be a Go library). "
                    "Check README for how to use or run the project."
                )

    # ------------------------------------------------------------------
    # Rust
    # ------------------------------------------------------------------
    if root_file("Cargo.toml"):
        rust_project = True
        add_unique(technologies, "Cargo")
        required["Cargo"] = EXTRA_TOOL_SPECS["Cargo"]["why"]
        actual = root_file("Cargo.toml") or "Cargo.toml"
        text = read_manifest("Cargo.toml")
        if text is not None:
            parsed = parse_cargo_toml(text, actual)
            dependencies.extend(parsed["dependencies"])
            if parsed["warning"]:
                warnings.append(parsed["warning"])
        setup_steps.append(
            {
                "title": "Build the Rust project",
                "detail": "Cargo downloads the crates listed in Cargo.toml and compiles the project.",
                "commands": ["cargo build"],
            }
        )
        run_commands.append(
            {
                "label": "Run the Rust project",
                "command": "cargo run",
                "note": "Check README if the project needs arguments or a specific binary.",
            }
        )

    # ------------------------------------------------------------------
    # PHP
    # ------------------------------------------------------------------
    has_composer = root_file("composer.json") is not None
    root_php_files = [name for name in root_files if name.lower().endswith(".php")]
    php_project = (
        has_composer
        or bool(root_php_files)
        or "public/index.php" in path_set
        or root_file("artisan") is not None
    )
    if php_project:
        required["PHP"] = EXTRA_TOOL_SPECS["PHP"]["why"]
        if has_composer:
            add_unique(technologies, "Composer")
            required["Composer"] = EXTRA_TOOL_SPECS["Composer"]["why"]
            actual = root_file("composer.json") or "composer.json"
            text = read_manifest("composer.json")
            if text is not None:
                parsed = parse_composer_json(text, actual)
                dependencies.extend(parsed["dependencies"])
                if parsed["warning"]:
                    warnings.append(parsed["warning"])
            setup_steps.append(
                {
                    "title": "Install PHP dependencies",
                    "detail": "Composer reads composer.json and installs the packages into vendor/.",
                    "commands": ["composer install"],
                }
            )

        if root_file("artisan"):
            run_commands.append(
                {
                    "label": "Start the Laravel development server",
                    "command": "php artisan serve",
                    "note": "Laravel serves the app at http://127.0.0.1:8000 by default.",
                }
            )
        elif "public/index.php" in path_set:
            run_commands.append(
                {
                    "label": "Start the PHP development server",
                    "command": "php -S localhost:8000 -t public",
                    "note": "Open http://localhost:8000 after the server starts.",
                }
            )
        elif root_file("index.php"):
            run_commands.append(
                {
                    "label": "Start the PHP development server",
                    "command": "php -S localhost:8000",
                    "note": "Open http://localhost:8000 after the server starts.",
                }
            )
        else:
            warnings.append(
                "PHP files were detected, but no common entry point (index.php, "
                "public/index.php, or artisan) was found at the repository root. "
                "Check README for the run command."
            )

    # ------------------------------------------------------------------
    # Ruby
    # ------------------------------------------------------------------
    has_gemfile = root_file("Gemfile") is not None
    ruby_source_files = [
        path
        for path in paths
        if _is_ruby_source_path(path) and _is_project_source_path(path)
    ]
    # A Gemfile alone can be for tests or linting (for example, in a Go repo).
    # Require actual Ruby project files outside test/example/vendor folders.
    ruby_project = bool(ruby_source_files)
    if ruby_project:
        required["Ruby"] = EXTRA_TOOL_SPECS["Ruby"]["why"]
        if has_gemfile:
            add_unique(technologies, "Bundler")
            required["Bundler"] = EXTRA_TOOL_SPECS["Bundler"]["why"]
            actual = root_file("Gemfile") or "Gemfile"
            text = read_manifest("Gemfile")
            if text is not None:
                parsed = parse_gemfile(text, actual)
                dependencies.extend(parsed["dependencies"])
            setup_steps.append(
                {
                    "title": "Install Ruby gems with Bundler",
                    "detail": "Bundler installs the gems listed in the Gemfile.",
                    "commands": ["bundle install"],
                }
            )
        if root_file("Gemfile") and "bin/rails" in path_set:
            run_commands.append(
                {
                    "label": "Start the Ruby on Rails server",
                    "command": "bundle exec rails server",
                    "note": "Rails usually serves the app at http://127.0.0.1:3000.",
                }
            )
        else:
            warnings.append(
                "Ruby files were detected, but no standard run command was found. "
                "Check README for how to start the application."
            )

    # ------------------------------------------------------------------
    # .NET (C#)
    # ------------------------------------------------------------------
    dotnet_project = bool(csproj_files or solution_files)
    if dotnet_project:
        add_unique(technologies, ".NET")
        required[".NET SDK"] = EXTRA_TOOL_SPECS[".NET SDK"]["why"]
        if csproj_files:
            project_file = csproj_files[0]
            text = read_manifest(project_file)
            if text is not None:
                parsed = parse_csproj(text, project_file)
                dependencies.extend(parsed["dependencies"])
                if parsed["warning"]:
                    warnings.append(parsed["warning"])
            setup_steps.append(
                {
                    "title": "Restore and build the .NET project",
                    "detail": "The .NET SDK downloads the project's NuGet packages and compiles it.",
                    "commands": [
                        f'dotnet restore "{project_file}"',
                        f'dotnet build "{project_file}" --no-restore',
                    ],
                }
            )
            run_commands.append(
                {
                    "label": "Run the .NET project",
                    "command": f'dotnet run --project "{project_file}"',
                    "note": "Check README if the project needs arguments or a different startup project.",
                }
            )
        else:
            solution_file = solution_files[0]
            setup_steps.append(
                {
                    "title": "Restore and build the .NET solution",
                    "detail": "The .NET SDK downloads the solution's NuGet packages and compiles it.",
                    "commands": [
                        f'dotnet restore "{solution_file}"',
                        f'dotnet build "{solution_file}" --no-restore',
                    ],
                }
            )
            run_commands.append(
                {
                    "label": "Build the .NET solution",
                    "command": f'dotnet build "{solution_file}"',
                    "note": (
                        "A solution can contain several projects, so no single run command was "
                        "detected. Check README for the startup project."
                    ),
                }
            )

    # ------------------------------------------------------------------
    # Static HTML page (only when no server or build project was found)
    # ------------------------------------------------------------------
    any_project = any(
        (
            python_relevant,
            package_json_present,
            java_project,
            c_cpp_project,
            go_project,
            rust_project,
            php_project,
            ruby_project,
            dotnet_project,
        )
    )
    if not any_project and root_file("index.html"):
        if IS_WINDOWS:
            open_command = "start index.html"
        elif IS_MAC:
            open_command = "open index.html"
        else:
            open_command = "xdg-open index.html"
        setup_steps.append(
            {
                "title": "Open the web page",
                "detail": "This looks like a static website, so there is no package install or build step.",
                "commands": [open_command],
            }
        )
        run_commands.append(
            {
                "label": "Open the static web page",
                "command": open_command,
                "note": "Opens index.html in your default web browser.",
            }
        )
    elif not any_project:
        warnings.append(
            "No supported project configuration (such as requirements.txt, package.json, "
            "or pom.xml) was found at the repository root. Follow the repository README "
            "for setup steps."
        )

    # Optional .env file step.
    env_example = next(
        (
            actual
            for actual in (root_file(".env.example"), root_file(".env.sample"), root_file(".env.template"))
            if actual
        ),
        None,
    )
    if env_example:
        env_command = f"Copy-Item {env_example} .env" if IS_WINDOWS else f"cp {env_example} .env"
        setup_steps.append(
            {
                "title": "Create your environment file",
                "detail": (
                    "Copy the example file, then fill in any values it asks for. "
                    "Never commit real secrets or API keys to Git."
                ),
                "commands": [env_command],
            }
        )

    if env_example and root_file("artisan") and root_file("composer.json"):
        setup_steps.append(
            {
                "title": "Generate the Laravel application key",
                "detail": (
                    "Laravel uses this key to protect session and cookie data. "
                    "Run this once after creating your .env file."
                ),
                "commands": ["php artisan key:generate"],
            }
        )

    # Remove duplicate dependency rows, keeping the first occurrence.
    unique_dependencies: list[dict[str, str]] = []
    seen_dependencies: set[tuple[str, str, str]] = set()
    for dependency in dependencies:
        key = (dependency["name"].lower(), dependency["source"].lower(), dependency["group"])
        if key not in seen_dependencies:
            seen_dependencies.add(key)
            unique_dependencies.append(dependency)
    dependencies = unique_dependencies

    _add_framework_technologies(dependencies, technologies)

    # Avoid duplicate warnings while keeping their order.
    unique_warnings: list[str] = []
    for warning in warnings:
        add_unique(unique_warnings, warning)
    warnings = unique_warnings

    baseline = {result.tool.name: result for result in local_checker.run_checks()}
    tools = _run_tool_build(required, baseline, needs_c, needs_cpp)

    if (
        python_min_requirement
        and python_min_version
        and sys.version_info[:3] < python_min_version
    ):
        running_python = ".".join(str(part) for part in sys.version_info[:3])
        for tool in tools:
            if tool["name"] == "Python" and tool["required"]:
                tool["installed"] = False
                tool["note"] = (
                    f"Python {running_python} is installed, but this project requires "
                    f"Python {python_min_requirement}."
                )
                break

    if IS_WINDOWS:
        command_environment = "Windows PowerShell"
    elif IS_MAC:
        command_environment = "macOS Terminal"
    else:
        command_environment = "Linux terminal"

    license_info = repo_data.get("license") if isinstance(repo_data.get("license"), dict) else {}
    license_name = str(license_info.get("spdx_id") or license_info.get("name") or "Not specified")
    if license_name == "NOASSERTION":
        license_name = str(license_info.get("name") or "Not specified")

    def int_field(field: str) -> int:
        value = repo_data.get(field)
        return value if isinstance(value, int) else 0

    return {
        "repository": {
            "owner": owner,
            "name": repo,
            "full_name": f"{owner}/{repo}",
            "url": repo_url,
            "description": str(repo_data.get("description") or "No description provided."),
            "default_branch": branch,
            "stars": int_field("stargazers_count"),
            "forks": int_field("forks_count"),
            "open_issues": int_field("open_issues_count"),
            "license": license_name,
        },
        "languages": languages,
        "technologies": technologies,
        "important_files": important_files,
        "dependencies": dependencies,
        "tools": tools,
        "setup_steps": setup_steps,
        "run_commands": run_commands,
        "testing_steps": testing_steps,
        "warnings": warnings,
        "summary": _summary(tools),
        "command_environment": command_environment,
    }

