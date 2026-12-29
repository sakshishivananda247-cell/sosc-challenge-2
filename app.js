
"use strict";

const byId = (id) => document.getElementById(id);

const form = byId("analyze-form");
const urlInput = byId("repo-url");
const analyzeButton = byId("analyze-button");
const errorBox = byId("error-box");
const loadingBox = byId("loading-box");
const results = byId("results");

const repoTitle = byId("repo-title");
const repoDescription = byId("repo-description");
const repoLink = byId("repo-link");
const repoMeta = byId("repo-meta");
const languageBar = byId("language-bar");
const languageList = byId("language-list");
const technologyList = byId("technology-list");
const summaryCard = byId("summary-card");
const summaryTitle = byId("summary-title");
const summaryMessage = byId("summary-message");
const summaryCount = byId("summary-count");
const filesList = byId("files-list");
const depsTitle = byId("deps-title");
const depsList = byId("deps-list");
const toolsList = byId("tools-list");
const stepsList = byId("steps-list");
const runEnvironment = byId("run-environment");
const runList = byId("run-list");
const testingCard = byId("testing-card");
const testingSteps = byId("testing-steps");
const warningsCard = byId("warnings-card");
const warningsList = byId("warnings-list");

const explainButton = byId("explain-button");
const aiExplanation = byId("ai-explanation");

let currentAnalysis = null;
let isAnalyzing = false;

const LANGUAGE_COLORS = [
    "#0f766e", "#2563eb", "#d97706", "#7c3aed",
    "#db2777", "#65a30d", "#dc2626", "#64748b"
];

function makeElement(tag, className = "", text = "") {
    const element = document.createElement(tag);

    if (className) {
        element.className = className;
    }

    if (text !== "") {
        element.textContent = text;
    }

    return element;
}

function clearElement(element) {
    element.replaceChildren();
}

function showError(message) {
    errorBox.textContent = message;
    errorBox.hidden = false;
}

function hideError() {
    errorBox.hidden = true;
    errorBox.textContent = "";
}

function setLoading(isLoading) {
    analyzeButton.disabled = isLoading;
    analyzeButton.textContent = isLoading
        ? "Analyzing..."
        : "Analyze repository";

    loadingBox.hidden = !isLoading;
}

async function copyText(text, button) {
    const originalLabel = button.textContent;
    let copied = false;

    try {
        if (navigator.clipboard && window.isSecureContext) {
            await navigator.clipboard.writeText(text);
            copied = true;
        }
    } catch (error) {
        copied = false;
    }

    if (!copied) {
        const area = document.createElement("textarea");
        area.value = text;
        area.setAttribute("readonly", "");
        area.style.position = "fixed";
        area.style.opacity = "0";

        document.body.appendChild(area);
        area.select();

        try {
            copied = document.execCommand("copy");
        } catch (error) {
            copied = false;
        }

        area.remove();
    }

    button.textContent = copied ? "Copied!" : "Copy failed";

    window.setTimeout(() => {
        button.textContent = originalLabel;
    }, 1600);
}

function createCommandBlock(command, label) {
    const block = makeElement("div", "command-block");
    const top = makeElement("div", "command-top");
    const title = makeElement("span", "", label || "Command");
    const copyButton = makeElement("button", "copy-button", "Copy");

    copyButton.type = "button";
    copyButton.title = "Copy this command";

    const commandText = String(command);

    copyButton.addEventListener("click", () => {
        copyText(commandText, copyButton);
    });

    top.append(title, copyButton);

    const pre = makeElement("pre", "command-code");
    const code = makeElement("code", "", commandText);

    pre.appendChild(code);
    block.append(top, pre);

    return block;
}

function renderMeta(repo) {
    clearElement(repoMeta);

    const items = [
        ["Stars", Number(repo.stars || 0).toLocaleString()],
        ["Forks", Number(repo.forks || 0).toLocaleString()],
        ["License", repo.license || "Not specified"],
        ["Default branch", repo.default_branch || "main"]
    ];

    items.forEach(([label, value]) => {
        const li = document.createElement("li");
        const strong = makeElement("strong", "", `${label}: `);

        li.append(strong, document.createTextNode(value));
        repoMeta.appendChild(li);
    });
}

function renderLanguages(languages) {
    clearElement(languageBar);
    clearElement(languageList);

    if (!languages.length) {
        languageBar.hidden = true;

        languageList.appendChild(
            makeElement(
                "li",
                "empty-message",
                "GitHub did not return language information for this repository."
            )
        );

        return;
    }

    languageBar.hidden = false;

    languages.forEach((language, index) => {
        const percent = Math.max(
            0,
            Math.min(100, Number(language.percent) || 0)
        );

        const color = LANGUAGE_COLORS[index % LANGUAGE_COLORS.length];
        const name = String(language.name || "Unknown");

        const segment = document.createElement("span");

        segment.style.width = `${percent}%`;
        segment.style.backgroundColor = color;
        segment.title = `${name}: ${percent}%`;

        languageBar.appendChild(segment);

        const item = makeElement("li", "chip");

        item.append(
            makeElement("span", "", name),
            makeElement("span", "chip-percent", `${percent}%`)
        );

        languageList.appendChild(item);
    });
}

function renderTechnologies(technologies) {
    clearElement(technologyList);

    if (!technologies.length) {
        technologyList.appendChild(
            makeElement(
                "li",
                "empty-message",
                "No specific technologies were identified."
            )
        );

        return;
    }

    technologies.forEach((technology) => {
        technologyList.appendChild(
            makeElement("li", "chip chip-tech", String(technology))
        );
    });
}

function renderSummary(summary) {
    const ready = Boolean(summary.ready);

    summaryCard.classList.remove("ready", "not-ready");
    summaryCard.classList.add(ready ? "ready" : "not-ready");

    summaryTitle.textContent = ready
        ? "Your computer is ready"
        : "Setup still needed";

    summaryMessage.textContent = String(summary.message || "");

    summaryCount.textContent =
        `${Number(summary.installed_count) || 0} of ${Number(summary.required_count) || 0} required tools installed`;
}

function renderFiles(files) {
    clearElement(filesList);

    if (!files.length) {
        filesList.appendChild(
            makeElement(
                "li",
                "empty-message",
                "No common project files were found at the repository root."
            )
        );

        return;
    }

    files.forEach((file) => {
        const item = makeElement("li", "file-item");

        item.append(
            makeElement("code", "file-path", String(file.path)),
            makeElement("span", "file-purpose", String(file.purpose))
        );

        filesList.appendChild(item);
    });
}

function renderDependencies(dependencies) {
    clearElement(depsList);

    depsTitle.textContent = `Dependencies (${dependencies.length})`;

    if (!dependencies.length) {
        depsList.appendChild(
            makeElement(
                "p",
                "empty-message",
                "No dependency list could be read automatically. Check the project files or the README."
            )
        );

        return;
    }

    dependencies.forEach((dependency) => {
        const item = makeElement("div", "dep-item");
        const main = makeElement("div", "dep-main");

        main.append(
            makeElement("code", "dep-name", String(dependency.name)),
            makeElement(
                "span",
                "dep-requirement",
                String(dependency.requirement || "")
            )
        );

        const meta = makeElement("div", "dep-meta");

        meta.append(
            makeElement("span", "badge", `source: ${dependency.source}`),
            makeElement("span", "badge", `group: ${dependency.group}`)
        );

        item.append(main, meta);
        depsList.appendChild(item);
    });
}

function renderTools(tools) {
    clearElement(toolsList);

    tools.forEach((tool) => {
        const installed = Boolean(tool.installed);
        const required = Boolean(tool.required);

        const item = makeElement("li", "tool-item");
        const head = makeElement("div", "tool-head");
        const nameWrap = makeElement("div", "tool-name-wrap");

        nameWrap.append(
            makeElement("span", "tool-name", String(tool.name)),
            makeElement(
                "span",
                `badge ${required ? "badge-required" : "badge-optional"}`,
                required ? "Required" : "Optional"
            )
        );

        let statusClass = "badge-optional";
        let statusText = "Not installed (optional)";

        if (required && installed) {
            statusClass = "badge-ok";
            statusText = "Installed";
        } else if (required && !installed) {
            statusClass = "badge-missing";
            statusText = "Missing";
        } else if (!required && installed) {
            statusClass = "badge-optional-ready";
            statusText = "Installed";
        }

        const status = makeElement(
            "span",
            `badge ${statusClass}`,
            statusText
        );

        const statusWrap = makeElement("div", "tool-name-wrap");

        statusWrap.appendChild(status);

        if (tool.version) {
            const versionLabel = installed
                ? `Version ${tool.version}`
                : `Detected: ${tool.version}`;

            statusWrap.appendChild(
                makeElement("span", "tool-version", versionLabel)
            );
        } else if (installed) {
            statusWrap.appendChild(
                makeElement("span", "tool-version", "Version not detected")
            );
        }

        head.append(nameWrap, statusWrap);

        item.appendChild(head);

        item.appendChild(
            makeElement("p", "tool-why", String(tool.why || ""))
        );

        if (tool.note) {
            item.appendChild(
                makeElement("p", "tool-note", String(tool.note))
            );
        }

        if (!installed && tool.install_url) {
            const actions = makeElement("div", "tool-actions");

            const link = makeElement(
                "a",
                "install-link",
                `Install ${tool.name}`
            );

            link.href = tool.install_url;
            link.target = "_blank";
            link.rel = "noopener noreferrer";

            actions.appendChild(link);
            item.appendChild(actions);
        }

        toolsList.appendChild(item);
    });
}

function renderStepList(steps, target) {
    clearElement(target);

    steps.forEach((step) => {
        const item = makeElement("li", "step");

        item.appendChild(
            makeElement("h3", "step-title", String(step.title || ""))
        );

        if (step.detail) {
            item.appendChild(
                makeElement("p", "step-detail", String(step.detail))
            );
        }

        (step.commands || []).forEach((command) => {
            item.appendChild(
                createCommandBlock(command, "Terminal command")
            );
        });

        target.appendChild(item);
    });
}

function renderSteps(steps) {
    renderStepList(steps, stepsList);
}

function renderTestingSteps(steps) {
    renderStepList(steps, testingSteps);
    testingCard.hidden = steps.length === 0;
}

function renderRunCommands(commands, environment) {
    clearElement(runList);

    runEnvironment.textContent = environment
        ? `Commands are written for ${environment} on this computer. Review each command before running it.`
        : "Review each command before running it.";

    if (!commands.length) {
        runList.appendChild(
            makeElement(
                "p",
                "empty-message",
                "No automatic run command was found. Check the repository README for how to start the project."
            )
        );

        return;
    }

    commands.forEach((entry) => {
        const item = makeElement("div", "run-item");

        item.appendChild(
            createCommandBlock(
                entry.command,
                entry.label || "Run command"
            )
        );

        if (entry.note) {
            item.appendChild(
                makeElement("p", "command-note", String(entry.note))
            );
        }

        runList.appendChild(item);
    });
}

function renderWarnings(warnings) {
    clearElement(warningsList);
    warningsCard.hidden = !warnings.length;

    warnings.forEach((warning) => {
        warningsList.appendChild(
            makeElement("li", "warning-item", String(warning))
        );
    });
}

function renderResults(data) {
    const repo = data.repository || {};

    repoTitle.textContent = String(
        repo.full_name || repo.name || "Repository"
    );

    repoDescription.textContent = String(
        repo.description || "No description provided."
    );

    repoLink.href = repo.url || "#";

    renderMeta(repo);
    renderLanguages(data.languages || []);
    renderTechnologies(data.technologies || []);
    renderSummary(data.summary || {});
    renderFiles(data.important_files || []);
    renderDependencies(data.dependencies || []);
    renderTools(data.tools || []);
    renderSteps(data.setup_steps || []);

    renderRunCommands(
        data.run_commands || [],
        data.command_environment || ""
    );

    renderTestingSteps(data.testing_steps || []);
    renderWarnings(data.warnings || []);
}

function formatExplanation(text) {
    let safeText = String(text)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;");

    safeText = safeText
        .replace(/\\\*/g, "*")
        .replace(/\\`/g, "`");

    const lines = safeText.split("\n");
    let html = "";
    let inList = false;
    let inCode = false;

    lines.forEach((line) => {
        const trimmed = line.trim();

        if (trimmed.startsWith("```")) {
            if (inList) {
                html += "</ul>";
                inList = false;
            }

            html += inCode ? "</code></pre>" : "<pre><code>";
            inCode = !inCode;
            return;
        }

        if (inCode) {
            html += line + "\n";
            return;
        }

        if (/^[-*]\s+/.test(trimmed)) {
            if (!inList) {
                html += "<ul>";
                inList = true;
            }

            html += `<li>${trimmed.replace(/^[-*]\s+/, "")}</li>`;
            return;
        }

        if (inList) {
            html += "</ul>";
            inList = false;
        }

        if (/^###\s+/.test(trimmed)) {
            html += `<h3>${trimmed.replace(/^###\s+/, "")}</h3>`;
        } else if (/^##\s+/.test(trimmed) || /^#\s+/.test(trimmed)) {
            html += `<h2>${trimmed.replace(/^#+\s+/, "")}</h2>`;
        } else if (trimmed === "---") {
            html += "<hr>";
        } else if (trimmed) {
            const formatted = trimmed
                .replace(/\*\*(.*?)\*\*/g, "<strong>$1</strong>")
                .replace(/\*(.*?)\*/g, "<em>$1</em>")
                .replace(/`([^`]+)`/g, "<code>$1</code>");

            html += `<p>${formatted}</p>`;
        }
    });

    if (inList) {
        html += "</ul>";
    }

    if (inCode) {
        html += "</code></pre>";
    }

    return html;
}

form.addEventListener("submit", async (event) => {
    event.preventDefault();

    if (isAnalyzing) {
        return;
    }

    hideError();

    const url = urlInput.value.trim();

    if (!url) {
        showError("Please enter a public GitHub repository URL.");
        urlInput.focus();
        return;
    }

    isAnalyzing = true;
    setLoading(true);
    results.hidden = true;
    currentAnalysis = null;

    aiExplanation.textContent = "";

    try {
        const response = await fetch("/api/analyze", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({ url })
        });

        let data = null;

        try {
            data = await response.json();
        } catch (error) {
            data = null;
        }

        if (!response.ok) {
            throw new Error(
                (data && data.error) ||
                "Could not analyze that repository. Please try again."
            );
        }

        if (!data || !data.repository) {
            throw new Error(
                "The local server returned an unexpected response. Please try again."
            );
        }

        currentAnalysis = data;

        renderResults(data);

        results.hidden = false;

        results.scrollIntoView({
            behavior: "smooth",
            block: "start"
        });

    } catch (error) {
        const message = error instanceof TypeError
            ? "Could not reach the local Python server. Make sure app.py is still running, then try again."
            : (
                error.message ||
                "Could not analyze that repository. Please try again."
            );

        showError(message);

        errorBox.scrollIntoView({
            behavior: "smooth",
            block: "nearest"
        });

    } finally {
        isAnalyzing = false;
        setLoading(false);
    }
});

explainButton.addEventListener("click", async () => {
    if (!currentAnalysis) {
        aiExplanation.textContent =
            "Please analyze a repository first.";
        return;
    }

    explainButton.disabled = true;
    explainButton.textContent = "Generating explanation...";
    aiExplanation.textContent = "";

    try {
        const response = await fetch("/api/explain", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                analysis: currentAnalysis
            })
        });

        const data = await response.json();

        if (!response.ok) {
            throw new Error(
                data.error || "Unable to generate explanation."
            );
        }

        aiExplanation.innerHTML = formatExplanation(data.explanation);

    } catch (error) {
        aiExplanation.textContent =
            error.message || "Unable to generate explanation.";

    } finally {
        explainButton.disabled = false;
        explainButton.textContent = "Explain setup with AI";
    }
});
