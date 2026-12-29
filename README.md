# Open Source Setup Checker

## Problem

Beginners often struggle to set up unfamiliar open-source GitHub projects because they do not know which development tools, dependencies, configuration files, or setup commands are required.

Open Source Setup Checker is a beginner-friendly local web app that helps you
understand and set up a public GitHub project. Paste a repository URL and the
app will:

- show the repository's languages, technologies, and important project files
- list dependencies found in common files such as `requirements.txt`,
  `package.json`, and `pom.xml`
- check whether the development tools needed for that project are installed on
  your computer
- show beginner-friendly setup steps, separate optional testing steps, and the
  commands needed to run the project (or explain why a library or framework
  does not have an automatic run command)
- let you copy each command with one click

The app only **reads** repository information through GitHub's public API and
`raw.githubusercontent.com`. It never clones, installs, builds, or runs code
from the repository. Commands are shown for you to review and run yourself.

The original command-line **Developer Setup Checker**
(`developer_setup_checker.py`) is still included. The web app reuses its local
tool-checking code.

## Requirements

- **Windows 10 or 11** for the main instructions below. macOS and Linux also work.
- **Python 3.11 or newer** (the app reads TOML files with Python's built-in
  `tomllib` module).
- An internet connection, so the app can read public GitHub repository data.
- A modern web browser such as Microsoft Edge, Google Chrome, or Firefox.
- No `pip install` steps, no GitHub account, and no API keys are needed. The
  app uses only Python's standard library.

## Run on Windows (PowerShell)

1. Open the GitHub repository:
   https://github.com/sakshishivananda247-cell/sosc-challenge-2

2. Click the green Code button and select Download ZIP.

3. Extract the downloaded ZIP file.

4. Open the extracted sosc-challenge-2 folder in File Explorer.

5. **Install Python 3.11 or newer** from
   <https://www.python.org/downloads/> if it is not already installed.
   During installation, check **"Add python.exe to PATH"**.

6. **Open PowerShell in this project folder.** For example, open the folder in
   File Explorer, hold `Shift`, right-click in an empty area, and choose
   **"Open PowerShell window here"**. Or run:

   ```powershell
   cd C:\path\to\sosc-challenge-2
   ```

7. **Check that Python works:**

   ```powershell
   py --version
   ```

   You should see Python 3.11 or newer. If `py` is not recognized, try:

   ```powershell
   python --version
   ```

8. **Start the local web app:**

   ```powershell
   py app.py
   ```

   If `py` is not recognized, use:

   ```powershell
   python app.py
   ```

   If you have several Python versions and the default is older than 3.11,
   use the newer launcher, for example:

   ```powershell
   py -3.13 app.py
   ```

9. **Open the app in your browser:**

   <http://127.0.0.1:8000>

   Keep the PowerShell window open while you use the app. Press `Ctrl+C` in
   that window to stop the server.

If port `8000` is already in use, start the app on another port:

```powershell
py app.py 8001
```

Then open <http://127.0.0.1:8001> instead. The terminal prints the exact address
to open.

### macOS or Linux

1. Open the GitHub repository:
   https://github.com/sakshishivananda247-cell/sosc-challenge-2

2. Click the green **Code** button and select **Download ZIP**.

3. Extract the downloaded ZIP file.

4. Open Terminal and navigate to the extracted `sosc-challenge-2` folder. For example:

   ```bash
   cd /path/to/sosc-challenge-2
   ```

5. Check that Python 3.11 or newer is installed:

   ```bash
   python3 --version
   ```

6. Start the local web app:

   ```bash
   python3 app.py
   ```

7. Open this address in your browser:

   <http://127.0.0.1:8000>

Keep Terminal open while using the app. Press `Ctrl+C` to stop the server.

If port 8000 is already in use, run:

```bash
python3 app.py 8001
```

Then open <http://127.0.0.1:8001>.

## Use the app

1. Paste a public GitHub repository URL, for example
   `https://github.com/pallets/flask`.
2. Click **Analyze repository**. The first analysis can take a few seconds
   while it reads GitHub data and checks tools on your computer.
3. Review the sections on the page:

   - **Repository and languages** - description, stars, license, default
     branch, language percentages, and detected technologies.
   - **Your computer / Tool check** - whether required tools are installed,
     with versions, notes, and official installation links for anything
     missing. VS Code is shown as optional.
   - **Important project files** - files that usually explain how a project is
     configured or built.
   - **Dependencies** - packages found in the project's configuration files,
     with their version requirement, source file, and group.
   - **Development tools on this computer** - each required tool, why it is
     needed, and whether it was found.
   - **Beginner-friendly setup steps** - commands such as cloning the project,
     creating a virtual environment, or installing packages. For Python
     libraries and frameworks, the normal install is labeled **Basic
     installation (Recommended)** and the editable install is labeled
     **Optional development installation**. Normal users generally do not need
     both; editable installs are for developers who want to modify the source
     code. Use the **Copy** button next to a command, then paste it into
     PowerShell.
   - **Commands to run the project** - suggested commands for the computer's
     operating system. Libraries and frameworks may show none on purpose; the
     warning below explains why.
   - **Testing (optional)** - a separate section with test commands when the
     project configures tests, such as `pytest` for Python projects or the
     configured `test` script (for example, Mocha via `npm test`) for Node.js
     projects. It explains when test dependencies must be installed first, when
     the testing framework is already installed by the setup steps, or when the
     repository does not list a test dependency. Install commands are only
     shown when the repository configuration supports them.
   - **Things to double-check** - warnings when a project uses an uncommon
     layout or an automatic command could not be detected.

4. Run the commands in the same PowerShell window, one step at a time.
   Automatic suggestions are a starting point: always check the repository's
   own README and the warnings in the app before running a command.

### After installing a missing tool

Close the running app with `Ctrl+C` in its PowerShell window. Open a new
PowerShell window (so it picks up the updated `PATH`), start the app again,
and analyze the repository again. A running app cannot see `PATH` changes made
by an installer until it is restarted.

## Supported project types

The analyzer reads the repository's root files, declared workspace manifests, and
common build files. It recognizes:

| Project type | Files and clues it reads | Typical setup and run guidance |
| --- | --- | --- |
| Python | `requirements.txt`, `pyproject.toml`, `uv.lock`, workspace member manifests, `Pipfile`, `setup.py`, `setup.cfg`, `pytest.ini`, `tox.ini`, root Python entry files | Virtual environment, `pip install`, Pipenv, basic plus optional editable development install for libraries, separate optional testing steps when pytest is configured, `requires-python` requirements, uv workspaces (`uv sync`), and run commands for Django, Flask, FastAPI (including `[tool.fastapi]` entry points), Streamlit, console scripts, or a common entry file such as `main.py` |
| Node.js | `package.json`, declared workspace manifests, `packageManager`, `package-lock.json`, `yarn.lock`, `pnpm-lock.yaml`, `bun.lock`, `bun.lockb` | `npm`, `Yarn`, `pnpm`, or `Bun` install, plus `dev`, `start`, `serve`, or `preview` scripts (including workspace targets), configured test scripts with detected test frameworks such as Mocha, and a framework/library explanation when package metadata identifies one (for example, Express) |
| Docker Compose | Root `compose.yml`/`compose.yaml`/`docker-compose.*` files and overrides | Docker Compose and PostgreSQL checks; suggests `docker compose up -d` for detected PostgreSQL services |
| Java | `pom.xml`, `build.gradle`, `build.gradle.kts`, Maven/Gradle Wrapper scripts | JDK check, Maven or Gradle build, and Spring Boot or Quarkus run commands |
| C / C++ | `CMakeLists.txt`, `Makefile`, `.c`, `.cpp`, `.cc`, `.hpp` files outside test/vendor folders | CMake, Make, or single-file compile commands, with `gcc` and `g++` checked separately |
| Go | `go.mod` | `go mod download`; `go run .` only when the root Go files are a `package main` program |
| Rust | `Cargo.toml` | `cargo build` and `cargo run` |
| PHP | `composer.json`, `artisan`, root PHP files, `public/index.php` | Composer install, Laravel setup, or PHP's built-in development server |
| Ruby | `Gemfile` together with Ruby project files outside test folders | Bundler install; Rails server command for Rails apps |
| .NET | root `.csproj` and `.sln` files | .NET SDK check, `dotnet restore`, `dotnet build`, and `dotnet run` for a project file |
| Static HTML | root `index.html` when no supported app project was found | A command to open `index.html` in the default browser |

Other helpful files such as `Dockerfile`, Compose overrides, `.env.example`,
and GitHub Actions workflows are shown in the results as well. Nested manifests
in declared Node.js/Bun workspaces, `[tool.uv.workspace]` members, or common
project folders are read for dependencies, requirements, and test settings.
Declared workspaces, standalone nested packages (for example, a `backend/` or
`frontend/` folder), and the detected package manager also supply grounded
setup and run commands with notes about which folder to use.

### How Python projects are handled

The analyzer uses the repository's own configuration to decide what kind of
Python project it is and which commands are safe to suggest:

- **Libraries and frameworks** (for example, Flask or Django): these are built
  to be installed and imported by other projects, not started as standalone
  apps. The app labels the normal install **Basic installation
  (Recommended)** and the editable development install (`pip install -e .`)
  **Optional development installation**. It explains that normal users
  generally do not need both, and that an editable install is useful only for
  developers who want to modify the source code. Testing commands are kept in
  the separate **Testing (optional)** section: pytest commands appear when
  pytest or test settings are found in `pyproject.toml`, `setup.cfg`,
  `pytest.ini`, `tox.ini`, or the project's dependencies. A test dependency
  install step is shown only for a test dependency group or optional extra
  that the repository actually configures; if pytest is not listed, the app
  says it must be installed separately instead of inventing an install
  command. No run command is invented for a library.
- **Runnable applications:** the app looks for real entry points such as
  `main.py`, `app.py`, `manage.py`, `run.py`, `server.py`, or `cli.py` at the
  repository root. For web apps it reads the entry file to find the Flask or
  FastAPI application object (or Flask app factory) before building a framework
  command. A `[tool.fastapi]` entry point in a configured Python manifest is
  used for FastAPI's development server command, including workspace members
  such as a `backend/pyproject.toml`. For command-line apps it uses console
  scripts declared in `pyproject.toml`, `setup.py`, or `setup.cfg`. If a
  framework command cannot be confirmed, it falls back to running the detected
  root entry file.
- **Python version requirements:** `requires-python` from project manifests is
  shown as a Python requirement (for example, `>=3.14`) and checked when
  choosing tools, with a warning if the Python running the app is older.
- **uv workspaces:** when `[tool.uv.workspace]` declares members, the app reads
  the member manifests and suggests `uv sync` plus `uv run` development and
  test commands from the member folder. Single-package projects keep the
  virtual environment and `pip` instructions described above.
- **No reliable command:** if no supported entry point, console script, or web
  framework setup is found, no run command is shown. A warning explains why and
  asks you to check the repository's README instead. Every suggested command
  comes from files or configuration in the repository, and none are executed.

For Node.js projects, package manager clues come from `packageManager`,
lockfiles (including `bun.lock` and `bun.lockb`), and declared workspaces.
Scripts are read from `package.json` (and nested workspace manifests);
`dev`, `start`, `serve`, and `preview` are shown when present, and a warning
appears when none of them exist. A configured `test` script (or a
`test`-prefixed script when `test` is missing or is npm's placeholder) appears
in **Testing (optional)** with the package manager's real test command; no
test command is shown when the manifest does not configure one. The testing
framework (for example, Mocha) is identified from the script or the listed
dependencies, and package metadata that describes a library or framework (or
a known framework package name such as Express) produces an explanation
instead of an invented run command. No repository command is executed.

### Tools the app checks

The web app checks required tools on this computer and reuses the original
checker's logic:

- **Always required:** Git
- **Depending on the project:** Python, Node.js, npm, Yarn, pnpm, Bun, uv,
  Docker Compose, PostgreSQL, Java (JDK), Maven, Gradle, GCC (`gcc` for C and
  `g++` for C++), CMake, Make, Go, Cargo (Rust), PHP, Composer, Ruby, Bundler,
  and the .NET SDK
- **Optional:** VS Code

Notes in the tool list explain special cases, such as a JDK compiler without
the Java runtime, C support without C++ support, or VS Code being installed
outside `PATH`.

## How it works and its limits

- The Python server serves the page and provides one small JSON endpoint:
  `POST /api/analyze`.
- Repository details, the file tree, and language percentages come from the
  public GitHub API. Small manifest files are read from
  `raw.githubusercontent.com`. Nothing is written to the repository and no
  repository code is executed.
- Local tool checks run only fixed version commands such as `git --version` or
  `python --version`. They do not use a shell and do not run anything from the
  repository.
- **GitHub rate limit:** GitHub allows 60 unauthenticated API requests per hour
  per IP address. Each analysis uses 3 requests, so you can analyze about 20
  repositories per hour. No paid API or token is used. If the limit is reached,
  the app explains it; wait for the hour to reset and try again.
- Analysis is based on common file names and manifest formats. It may not find
  custom build scripts, dependencies generated dynamically, or projects whose
  code lives only in subfolders. In those cases the app shows a warning; follow
  the repository's README.
- The app shows commands for the operating system it is running on. On
  Windows, commands are written for **PowerShell**.

## Project files

| File | Purpose |
| --- | --- |
| `app.py` | Local Python web server: serves the page and handles `POST /api/analyze`. |
| `analyzer.py` | Validates GitHub URLs, reads repository data, detects languages/files/dependencies, and builds the setup guide. |
| `developer_setup_checker.py` | Original command-line checker. Its local tool checks are reused by the web app. |
| `static/index.html` | The single page layout. |
| `static/styles.css` | Page styling and responsive layout. |
| `static/app.js` | Calls the local API and displays results and copy buttons. |
| `README.md` | These instructions. |

## Troubleshooting

**`py` is not recognized, or `app.py` cannot be found.**

- Make sure PowerShell is in the project folder (the folder containing
  `app.py`).
- Try `python app.py` instead of `py app.py`.
- If neither works, reinstall Python from python.org with the PATH option
  enabled, then open a new PowerShell window.

**The app says it needs Python 3.11 or newer.**

Install the latest Python from <https://www.python.org/downloads/>. On Windows
you can then run `py -3.13 app.py` (use the version you installed). The
command-line checker still works on older Python versions if needed.

**The address cannot be reached or the page will not load.**

- Keep the PowerShell window open; closing it stops the server.
- Use the exact address printed in the terminal, usually
  <http://127.0.0.1:8000>.
- If the terminal says the port could not be started, another program may be
  using it. Run `py app.py 8001` (or another number from 1024 to 65535) and
  open the matching address.

**"Repository not found" or a rate-limit message appears.**

- Use the repository's main public URL, like
  `https://github.com/owner/repository`. Do not paste a link to an issue, a
  subfolder, or a private repository.
- If GitHub's public rate limit was reached, wait for it to reset. The app
  does not use API keys or paid services.

**A tool says "Missing", but I just installed it.**

Restart the app: press `Ctrl+C` in its PowerShell window, open a new PowerShell
window, run `py app.py` again, and analyze the repository again. Also check the
tool directly in the new terminal, for example `node --version` or
`php --version`.

**A Python setup step fails when activating `.venv` in PowerShell.**

PowerShell may block scripts by default. In that PowerShell window only, run:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.venv\Scripts\Activate.ps1
```

Then continue with the next setup steps.

**The Copy button says "Copy failed".**

Select the command text manually in the dark command box and press `Ctrl+C`.
Clipboard access can be blocked by browser settings; the commands themselves
are still shown in full.

**There is no command under "Commands to run the project", or a warning is shown.**

The app does not guess custom entry points. If the repository is a Python or
Node.js library or framework (such as Flask or Express), having no run command
is expected: it is installed and imported by other projects instead of being
started directly.
Otherwise, check the repository's README and the **Things to double-check**
section, then use the project's own documented run command.

## Original command-line checker

The original Developer Setup Checker is still available and uses only Python's
standard library:

```powershell
py developer_setup_checker.py
```

(Or `python developer_setup_checker.py` on Windows, and
`python3 developer_setup_checker.py` on macOS/Linux.)

It checks six tools - Python, Node.js, Git, Java (JDK), GCC, and VS Code -
shows versions, reasons, notes, and installation links, and prints a plain-text
report you can select and copy. Java checks both `javac` and `java`; GCC checks
both `gcc` and `g++`. No extra packages or internet connection are needed for
the CLI's local checks.
