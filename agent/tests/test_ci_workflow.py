"""Independent, offline validation of the GitHub Actions CI workflow required by
tasks/github-actions-ci.md.

The agent CI job is identified by content, not by workflow filename or job name: it is the one
job, across every file under .github/workflows/, with a step that runs pytest from the agent/
directory (via `working-directory`, a `defaults.run.working-directory`, or `cd agent`). pytest
jobs for other directories are ignored; more than one agent CI job is rejected as ambiguous, and
none at all is a failure.

Each requirement is a pure validator taking (workflow document, agent job) and returning a list
of violation messages. The real workflow must produce none. Negative tests apply one prohibited
change to a deep copy of the real workflow and prove the matching validator reports it, so every
rule is shown to actually detect what it prohibits. A final group of tests runs the required
pytest command in a subprocess to show that a failing test, a RuntimeWarning, and an unraisable
exception each produce a nonzero exit code.
"""

from __future__ import annotations

import copy
import fnmatch
import posixpath
import re
import shlex
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"

AGENT_DIR = "agent"
REQUIRED_PYTHON_VERSION = "3.12"
REQUIRED_WARNING_FLAGS = {
    "error::RuntimeWarning",
    "error::pytest.PytestUnraisableExceptionWarning",
}
REQUIRED_REQUIREMENTS = frozenset({"agent/requirements.txt", "agent/requirements-dev.txt"})
REQUIRED_TOP_LEVEL_PERMISSIONS = {"contents": "read"}
# Only the major version is pinned here, deliberately not a commit SHA.
REQUIRED_ACTION_MAJOR_VERSIONS = {"actions/checkout": "v7", "actions/setup-python": "v7"}
ALLOWED_ACTIONS = frozenset({"actions/checkout", "actions/setup-python", "actions/cache"})
PROHIBITED_PYTEST_PLUGIN_DISABLES = frozenset({"no:warnings", "no:unraisableexception"})
SECRETS_EXPR_RE = re.compile(r"\$\{\{\s*secrets\.", re.IGNORECASE)

# Matched against a parsed command's executable (and, for the second table, its subcommand), not
# as substrings of the script text, so e.g. `python scripts/release_notes.py` or `ls pages/`
# can't trip them.
DEPLOY_EXECUTABLES = frozenset({
    "flyctl", "fly", "vercel", "netlify", "kubectl", "helm", "terraform", "rsync", "scp",
    "gcloud", "aws", "az", "heroku", "render",
})
DEPLOY_SUBCOMMANDS = {
    "git": {"push"},
    "docker": {"push", "login"},
    "gh": {"release"},
    "twine": {"upload"},
}
EXTERNAL_SERVICE_HOST_MARKERS = (
    "twilio.com", "sendgrid.com", "livekit.cloud", "api.anthropic.com",
    "calendar.google.com", "googleapis.com",
)
NETWORK_COMMAND_MARKERS = ("curl ", "wget ")

COMMAND_SEPARATORS = frozenset({"&&", "||", ";", "|", "&", "(", ")", "{", "}"})
COMMAND_WRAPPERS = frozenset({"sudo", "env", "command", "exec", "time", "nohup"})
ENV_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


class WorkflowDiscoveryError(Exception):
    pass


# --- YAML / shell helpers ----------------------------------------------------------


def _load_workflow_files() -> list[Path]:
    if not WORKFLOWS_DIR.is_dir():
        return []
    return sorted(
        p for p in WORKFLOWS_DIR.iterdir()
        if p.is_file() and p.suffix in (".yml", ".yaml")
    )


def _load_workflow_docs() -> list[tuple[Path, object]]:
    docs = []
    for path in _load_workflow_files():
        try:
            docs.append((path, yaml.safe_load(path.read_text())))
        except yaml.YAMLError as exc:
            raise WorkflowDiscoveryError(f"{path}: not valid YAML ({exc})") from exc
    return docs


def _on_key(doc: dict):
    """PyYAML's YAML-1.1 resolver parses a bare `on:` mapping key as the boolean True, not the
    string "on". Valid GitHub Actions syntax is never required to quote it, so check both."""
    if "on" in doc:
        return doc["on"]
    return doc.get(True)


def _jobs(doc) -> list[tuple[str, dict]]:
    if not isinstance(doc, dict) or not isinstance(doc.get("jobs"), dict):
        return []
    return [(name, job) for name, job in doc["jobs"].items() if isinstance(job, dict)]


def _iter_steps(job: dict) -> list[dict]:
    return [s for s in job.get("steps") or [] if isinstance(s, dict)]


def _with(step: dict) -> dict:
    inputs = step.get("with")
    return inputs if isinstance(inputs, dict) else {}


def _action_name(uses):
    return uses.split("@", 1)[0] if isinstance(uses, str) else None


def _action_ref(uses):
    return uses.split("@", 1)[1] if isinstance(uses, str) and "@" in uses else None


def _action_steps(job: dict, action: str) -> list[dict]:
    return [s for s in _iter_steps(job) if _action_name(s.get("uses")) == action]


def _normalize_run(script: str) -> str:
    """Collapses line continuations and arbitrary whitespace/line-wrapping so semantic command
    checks don't depend on formatting."""
    return " ".join(script.replace("\\\n", " ").split())


def _split_commands(script: str) -> list[list[str]]:
    """Splits a run script into individual shell commands (on newlines, `&&`, `;`, `|`, ...),
    each as a token list. Raises ValueError if the script can't be tokenized."""
    commands = []
    for line in script.replace("\\\n", " ").splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        current: list[str] = []
        for token in lexer:
            if token in COMMAND_SEPARATORS:
                if current:
                    commands.append(current)
                current = []
            else:
                current.append(token)
        if current:
            commands.append(current)
    return commands


def _command_words(command: list[str]) -> list[str]:
    """Drops leading `VAR=value` assignments and wrappers like `sudo`/`env`, leaving the real
    executable first."""
    i = 0
    while i < len(command) and (
        ENV_ASSIGNMENT_RE.match(command[i]) or command[i] in COMMAND_WRAPPERS
    ):
        i += 1
    return command[i:]


def _run_defaults_working_dir(container: dict):
    defaults = container.get("defaults")
    if isinstance(defaults, dict) and isinstance(defaults.get("run"), dict):
        return defaults["run"].get("working-directory")
    return None


def _step_working_dir(doc: dict, job: dict, step: dict) -> str:
    working_dir = (
        step.get("working-directory")
        or _run_defaults_working_dir(job)
        or _run_defaults_working_dir(doc)
        or "."
    )
    return posixpath.normpath(str(working_dir))


def _step_commands(doc: dict, job: dict, step: dict) -> list[tuple[str, list[str]]]:
    """Returns [(cwd, words)] for each command a step runs, with cwd (relative to the repo root)
    following the step's working directory and any `cd <dir>` earlier in the same script.
    Raises ValueError if the script can't be tokenized."""
    run = step.get("run")
    if not isinstance(run, str):
        return []
    cwd = _step_working_dir(doc, job, step)
    commands = []
    for command in _split_commands(run):
        words = _command_words(command)
        if not words:
            continue
        if words[0] == "cd" and len(words) == 2:
            cwd = posixpath.normpath(posixpath.join(cwd, words[1]))
            continue
        commands.append((cwd, words))
    return commands


def _is_pytest_command(words: list[str]) -> bool:
    executable = posixpath.basename(words[0])
    return executable == "pytest" or (
        executable.startswith("python") and words[1:3] == ["-m", "pytest"]
    )


def _pytest_invocations(doc: dict, job: dict) -> list[tuple[dict, str, list[str]]]:
    """Returns [(step, cwd, words)] for every pytest command anywhere in the job."""
    invocations = []
    for step in _iter_steps(job):
        try:
            commands = _step_commands(doc, job, step)
        except ValueError:
            continue
        invocations.extend(
            (step, cwd, words) for cwd, words in commands if _is_pytest_command(words)
        )
    return invocations


def _pytest_steps(doc: dict, job: dict) -> list[dict]:
    steps = []
    for step, _, _ in _pytest_invocations(doc, job):
        if not any(step is s for s in steps):
            steps.append(step)
    return steps


def _option_values(args: list[str], short: str, long: str | None = None) -> list[str]:
    """Collects the values of an option given as `-X value`, `-Xvalue`, `-X=value`,
    `--long value` or `--long=value`."""
    values = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == short or (long and arg == long):
            if i + 1 < len(args):
                values.append(args[i + 1])
            i += 2
            continue
        if long and arg.startswith(long + "="):
            values.append(arg.split("=", 1)[1])
        elif arg.startswith(short) and len(arg) > len(short) and not arg.startswith("--"):
            values.append(arg[len(short):].removeprefix("="))
        i += 1
    return values


def _pip_install_args(words: list[str]):
    executable = posixpath.basename(words[0])
    if executable in ("pip", "pip3"):
        rest = words[1:]
    elif executable.startswith("python") and words[1:3] == ["-m", "pip"]:
        rest = words[3:]
    else:
        return None
    return rest[1:] if rest[:1] == ["install"] else None


# --- agent CI job discovery -----------------------------------------------------------


def _select_agent_ci_job(docs: list[tuple[Path, object]]):
    """Returns (path, doc, job_name, job) for the single job that runs pytest from agent/.
    pytest jobs for other directories are ignored; zero or several agent jobs is an error."""
    agent_jobs = []
    other_pytest_jobs = []
    for path, doc in docs:
        for job_name, job in _jobs(doc):
            dirs = {cwd for _, cwd, _ in _pytest_invocations(doc, job)}
            if AGENT_DIR in dirs:
                agent_jobs.append((path, doc, job_name, job))
            elif dirs:
                other_pytest_jobs.append(f"{path.name}:{job_name}")
    if not agent_jobs:
        detail = (
            f" (pytest jobs found for other directories: {', '.join(other_pytest_jobs)})"
            if other_pytest_jobs else ""
        )
        raise WorkflowDiscoveryError(
            f"No workflow under {WORKFLOWS_DIR} defines a job that runs pytest from "
            f"'{AGENT_DIR}/'{detail}. Expected a workflow implementing tasks/github-actions-ci.md."
        )
    if len(agent_jobs) > 1:
        names = ", ".join(f"{p.name}:{job_name}" for p, _, job_name, _ in agent_jobs)
        raise WorkflowDiscoveryError(
            f"Multiple ambiguous agent CI jobs run pytest from '{AGENT_DIR}/' "
            f"(expected exactly one): {names}"
        )
    return agent_jobs[0]


@pytest.fixture(scope="module")
def workflow():
    try:
        path, doc, job_name, job = _select_agent_ci_job(_load_workflow_docs())
    except WorkflowDiscoveryError as exc:
        pytest.fail(str(exc))
    return {"path": path, "doc": doc, "job_name": job_name, "job": job}


# --- validators: each returns a list of violation messages -----------------------------


def check_action_versions(doc: dict, job: dict) -> list[str]:
    violations = []
    for action, major in REQUIRED_ACTION_MAJOR_VERSIONS.items():
        steps = _action_steps(job, action)
        if not steps:
            violations.append(f"job must use {action}@{major}")
        for step in steps:
            ref = _action_ref(step["uses"]) or ""
            if ref != major and not ref.startswith(major + "."):
                violations.append(f"'{step['uses']}' must use major version {action}@{major}")
    return violations


def check_checkout_does_not_persist_credentials(doc: dict, job: dict) -> list[str]:
    violations = []
    for step in _action_steps(job, "actions/checkout"):
        value = _with(step).get("persist-credentials")
        if value is not False and str(value).lower() != "false":
            violations.append(
                f"actions/checkout must set persist-credentials: false (got {value!r})"
            )
    return violations


def check_permissions(doc: dict, job: dict) -> list[str]:
    """Top level must be exactly {contents: read}. Any job in the workflow may omit permissions
    or only reduce that (contents: read/none, or {}); it may never add a scope, even read-only,
    and string forms like read-all/write-all are rejected everywhere."""
    violations = []
    top = doc.get("permissions")
    if not isinstance(top, dict):
        violations.append(
            f"workflow must declare top-level 'permissions' as the mapping {{contents: read}}, "
            f"got {top!r} (string forms such as read-all/write-all and the implicit default "
            "are not allowed)"
        )
    elif {str(k): str(v).lower() for k, v in top.items()} != REQUIRED_TOP_LEVEL_PERMISSIONS:
        violations.append(f"top-level permissions must be exactly {{contents: read}}, got {top!r}")

    for job_name, other_job in _jobs(doc):
        if "permissions" not in other_job:
            continue
        perms = other_job["permissions"]
        if not isinstance(perms, dict):
            violations.append(
                f"job '{job_name}' permissions must be a mapping, got {perms!r} "
                "(string forms such as read-all/write-all are not allowed)"
            )
            continue
        for scope, level in perms.items():
            if scope not in REQUIRED_TOP_LEVEL_PERMISSIONS:
                violations.append(
                    f"job '{job_name}' introduces permission scope '{scope}: {level}' "
                    "not granted at the top level"
                )
            elif str(level).lower() not in ("read", "none"):
                violations.append(
                    f"job '{job_name}' expands permission '{scope}' to '{level}'"
                )
    return violations


def check_python_version(doc: dict, job: dict) -> list[str]:
    setup_steps = _action_steps(job, "actions/setup-python")
    if not setup_steps:
        return ["job must use actions/setup-python"]
    versions = {str(_with(s).get("python-version", "")).strip() for s in setup_steps}
    if REQUIRED_PYTHON_VERSION not in versions:
        return [
            f"actions/setup-python must request python-version '{REQUIRED_PYTHON_VERSION}', "
            f"found {versions}"
        ]
    return []


def check_requirements_installed(doc: dict, job: dict) -> list[str]:
    installed = set()
    for step in _iter_steps(job):
        try:
            commands = _step_commands(doc, job, step)
        except ValueError:
            continue
        for cwd, words in commands:
            args = _pip_install_args(words)
            if args is None:
                continue
            installed |= {
                posixpath.normpath(posixpath.join(cwd, req))
                for req in _option_values(args, "-r", "--requirement")
            }
    return [
        f"no 'pip install' step installs {req} (resolved requirements: {sorted(installed)})"
        for req in sorted(REQUIRED_REQUIREMENTS - installed)
    ]


def check_pip_cache(doc: dict, job: dict) -> list[str]:
    setup_steps = _action_steps(job, "actions/setup-python")
    if not setup_steps:
        return ["job must use actions/setup-python"]
    violations = []
    if not any(str(_with(s).get("cache", "")).strip() == "pip" for s in setup_steps):
        violations.append("actions/setup-python must enable dependency caching with 'cache: pip'")
    paths = [
        posixpath.normpath(p)
        for s in setup_steps
        for p in str(_with(s).get("cache-dependency-path") or "").split()
    ]
    for req in sorted(REQUIRED_REQUIREMENTS):
        if not any(fnmatch.fnmatchcase(req, p) for p in paths):
            violations.append(f"cache-dependency-path must cover {req} (got {paths})")
    return violations


def check_pytest_command(doc: dict, job: dict) -> list[str]:
    invocations = _pytest_invocations(doc, job)
    if not invocations:
        return ["no run step invokes pytest"]
    violations = []
    for _, _, words in invocations:
        shown = " ".join(words)
        if words[:3] != ["python", "-m", "pytest"]:
            violations.append(f"expected a 'python -m pytest' invocation, got: {shown!r}")
        if "-q" not in words:
            violations.append(f"missing required '-q' flag: {shown!r}")
        filters = _option_values(words[1:], "-W", "--pythonwarnings")
        if sorted(filters) != sorted(REQUIRED_WARNING_FLAGS):
            violations.append(
                f"expected warning filters exactly {sorted(REQUIRED_WARNING_FLAGS)}, "
                f"found {filters}: {shown!r}"
            )
    return violations


def check_tests_run_from_agent_directory(doc: dict, job: dict) -> list[str]:
    invocations = _pytest_invocations(doc, job)
    if not invocations:
        return ["no run step invokes pytest"]
    return [
        f"pytest must run with its working directory set to '{AGENT_DIR}', ran from {cwd!r}"
        for _, cwd, _ in invocations if cwd != AGENT_DIR
    ]


def check_no_warning_plugins_disabled(doc: dict, job: dict) -> list[str]:
    violations = []
    for _, _, words in _pytest_invocations(doc, job):
        for plugin in _option_values(words[1:], "-p"):
            if plugin.lower() in PROHIBITED_PYTEST_PLUGIN_DISABLES:
                violations.append(
                    f"pytest invocation disables a warning plugin with '-p {plugin}': "
                    f"{' '.join(words)!r}"
                )
    return violations


def check_no_pytest_addopts(doc: dict, job: dict) -> list[str]:
    violations = []
    scopes = [("workflow", doc), ("job", job)] + [
        (f"step {step.get('name', '<unnamed>')!r}", step) for step in _iter_steps(job)
    ]
    for label, container in scopes:
        env = container.get("env")
        if isinstance(env, dict) and "PYTEST_ADDOPTS" in env:
            violations.append(f"{label} env sets PYTEST_ADDOPTS, which can override warning filters")
    for step in _iter_steps(job):
        run = step.get("run")
        if isinstance(run, str) and "PYTEST_ADDOPTS" in run:
            violations.append(
                f"step {step.get('name', '<unnamed>')!r} sets PYTEST_ADDOPTS in its run script, "
                "which can override warning filters"
            )
    return violations


def _is_enabled_continue_on_error(container: dict) -> bool:
    if "continue-on-error" not in container:
        return False
    value = container["continue-on-error"]
    return value is not False and str(value).strip().lower() != "false"


def check_cannot_silently_pass(doc: dict, job: dict) -> list[str]:
    violations = []
    if _is_enabled_continue_on_error(job):
        violations.append(
            f"job must not set continue-on-error (got {job['continue-on-error']!r})"
        )
    for step in _iter_steps(job):
        if _is_enabled_continue_on_error(step):
            violations.append(
                f"step {step.get('name', '<unnamed>')!r} must not set continue-on-error "
                f"(got {step['continue-on-error']!r})"
            )
    if "if" in job:
        violations.append(f"job must not be conditional (if: {job['if']!r}); it could be skipped")
    for step in _pytest_steps(doc, job):
        name = step.get("name", "<unnamed>")
        if "if" in step:
            violations.append(
                f"pytest step {name!r} must not be conditional (if: {step['if']!r}); "
                "it could be skipped"
            )
        normalized = _normalize_run(step["run"])
        if re.search(r"\|\|\s*true\b", normalized):
            violations.append(f"pytest step {name!r} suppresses failures with '|| true'")
        if re.search(r"\bexit\s+0\b", normalized):
            violations.append(f"pytest step {name!r} suppresses failures with 'exit 0'")
        if "set +e" in normalized:
            violations.append(f"pytest step {name!r} disables shell error propagation")
    return violations


def check_no_environment(doc: dict, job: dict) -> list[str]:
    violations = []
    if "environment" in doc:
        violations.append("workflow must not declare a deployment 'environment'")
    for job_name, other_job in _jobs(doc):
        if "environment" in other_job:
            violations.append(f"job '{job_name}' must not declare a deployment 'environment'")
    return violations


def check_no_deployment(doc: dict, job: dict) -> list[str]:
    """Structural: only allowlisted actions, no reusable-workflow jobs, and no command in any job
    of the workflow whose executable (or executable + subcommand) is a deployment tool."""
    violations = []
    for job_name, other_job in _jobs(doc):
        if "uses" in other_job:
            violations.append(
                f"job '{job_name}' calls a reusable workflow ({other_job['uses']!r}), "
                "which is not allowed"
            )
        for step in _iter_steps(other_job):
            uses = step.get("uses")
            if uses is not None and _action_name(uses) not in ALLOWED_ACTIONS:
                violations.append(
                    f"job '{job_name}' uses '{uses}', which is not one of the allowed actions "
                    f"{sorted(ALLOWED_ACTIONS)}"
                )
            try:
                commands = _step_commands(doc, other_job, step)
            except ValueError:
                violations.append(
                    f"job '{job_name}' has a run script that can't be parsed: {step.get('run')!r}"
                )
                continue
            for _, words in commands:
                executable = posixpath.basename(words[0])
                subcommand = next((w for w in words[1:] if not w.startswith("-")), None)
                if executable in DEPLOY_EXECUTABLES or subcommand in DEPLOY_SUBCOMMANDS.get(
                    executable, ()
                ):
                    violations.append(
                        f"job '{job_name}' runs a deployment command: {' '.join(words)!r}"
                    )
    return violations


def _assert_no_violations(violations: list[str]):
    assert not violations, "\n".join(violations)


# --- structure & discovery -------------------------------------------------


def test_workflow_yaml_is_valid_and_has_expected_top_level_shape():
    files = _load_workflow_files()
    assert files, f"No workflow files found under {WORKFLOWS_DIR}"
    for path in files:
        doc = yaml.safe_load(path.read_text())
        assert isinstance(doc, dict), f"{path}: workflow root must be a mapping"
        assert _on_key(doc) is not None, f"{path}: missing top-level trigger ('on') key"
        assert isinstance(doc.get("jobs"), dict) and doc["jobs"], f"{path}: missing 'jobs'"


def test_exactly_one_agent_ci_job_is_identifiable(workflow):
    assert workflow["path"].exists()


# --- triggers ---------------------------------------------------------------


def test_triggers_on_pull_request_and_push_to_main(workflow):
    on = _on_key(workflow["doc"])
    assert isinstance(on, dict), "workflow 'on' must explicitly declare trigger types"

    pr = on.get("pull_request")
    assert pr is not None, "workflow must trigger on pull_request"
    pr_branches = pr.get("branches") if isinstance(pr, dict) else None
    assert pr_branches and "main" in pr_branches, "pull_request trigger must target 'main'"

    push = on.get("push")
    assert push is not None, "workflow must trigger on push"
    push_branches = push.get("branches") if isinstance(push, dict) else None
    assert push_branches and "main" in push_branches, "push trigger must target 'main'"


# --- validators against the real workflow -------------------------------------------


@pytest.mark.parametrize("validator", [
    check_action_versions,
    check_checkout_does_not_persist_credentials,
    check_permissions,
    check_python_version,
    check_requirements_installed,
    check_pip_cache,
    check_pytest_command,
    check_tests_run_from_agent_directory,
    check_no_warning_plugins_disabled,
    check_no_pytest_addopts,
    check_cannot_silently_pass,
    check_no_environment,
    check_no_deployment,
], ids=lambda v: v.__name__)
def test_workflow_satisfies(workflow, validator):
    _assert_no_violations(validator(workflow["doc"], workflow["job"]))


# --- no secrets / external services --------------------------------


def _walk_strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for v in node.values():
            yield from _walk_strings(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk_strings(v)


def test_no_secrets_expressions_anywhere_in_workflow(workflow):
    for s in _walk_strings(workflow["doc"]):
        assert not SECRETS_EXPR_RE.search(s), f"found a '${{{{ secrets.* }}}}' reference: {s!r}"


def test_no_external_service_commands_or_credentials(workflow):
    for step in _iter_steps(workflow["job"]):
        run = step.get("run")
        if not isinstance(run, str):
            continue
        normalized = _normalize_run(run).lower()
        for marker in NETWORK_COMMAND_MARKERS:
            assert marker not in normalized, (
                f"step invokes a network command ({marker!r}); external calls are not allowed: {run!r}"
            )
        for marker in EXTERNAL_SERVICE_HOST_MARKERS:
            assert marker not in normalized, (
                f"step references an external service host ({marker!r}): {run!r}"
            )


# --- negative tests: each prohibited configuration is detected --------------------------


@pytest.fixture
def mutable(workflow):
    """A deep copy of the real workflow and its agent job, safe to mutate per test."""
    doc = copy.deepcopy(workflow["doc"])
    return doc, doc["jobs"][workflow["job_name"]]


def _setitem(mapping: dict, key, value):
    mapping[key] = value


def _setup_python(doc: dict, job: dict) -> dict:
    return _action_steps(job, "actions/setup-python")[0]


def _checkout(doc: dict, job: dict) -> dict:
    return _action_steps(job, "actions/checkout")[0]


def _pytest_step(doc: dict, job: dict) -> dict:
    return _pytest_steps(doc, job)[0]


def _install_step(doc: dict, job: dict) -> dict:
    for step in _iter_steps(job):
        if any(_pip_install_args(w) is not None for _, w in _step_commands(doc, job, step)):
            return step
    raise AssertionError("real workflow has no pip install step")


def _append_pytest_args(doc: dict, job: dict, args: str):
    step = _pytest_step(doc, job)
    step["run"] = step["run"].rstrip() + " " + args


def _insert_step_before_pytest(doc: dict, job: dict, step: dict):
    job["steps"].insert(job["steps"].index(_pytest_step(doc, job)), step)


NEGATIVE_CASES = [
    # continue-on-error at job and step level
    ("job-continue-on-error-true", lambda d, j: _setitem(j, "continue-on-error", True),
     check_cannot_silently_pass, "job must not set continue-on-error"),
    ("job-continue-on-error-expression",
     lambda d, j: _setitem(j, "continue-on-error", "${{ true }}"),
     check_cannot_silently_pass, "job must not set continue-on-error"),
    ("pytest-step-continue-on-error-true",
     lambda d, j: _setitem(_pytest_step(d, j), "continue-on-error", True),
     check_cannot_silently_pass, "must not set continue-on-error"),
    ("install-step-continue-on-error-true",
     lambda d, j: _setitem(_install_step(d, j), "continue-on-error", True),
     check_cannot_silently_pass, "must not set continue-on-error"),
    # disabled pytest step / job
    ("pytest-step-if-false", lambda d, j: _setitem(_pytest_step(d, j), "if", False),
     check_cannot_silently_pass, "pytest step"),
    ("pytest-step-if-false-expression",
     lambda d, j: _setitem(_pytest_step(d, j), "if", "${{ false }}"),
     check_cannot_silently_pass, "pytest step"),
    ("job-if-false", lambda d, j: _setitem(j, "if", False),
     check_cannot_silently_pass, "job must not be conditional"),
    # top-level permissions
    ("top-level-write-all", lambda d, j: _setitem(d, "permissions", "write-all"),
     check_permissions, "top-level 'permissions'"),
    ("top-level-read-all", lambda d, j: _setitem(d, "permissions", "read-all"),
     check_permissions, "top-level 'permissions'"),
    ("top-level-contents-write", lambda d, j: _setitem(d["permissions"], "contents", "write"),
     check_permissions, "top-level permissions must be exactly"),
    ("top-level-extra-read-scope",
     lambda d, j: _setitem(d["permissions"], "pull-requests", "read"),
     check_permissions, "top-level permissions must be exactly"),
    ("top-level-missing", lambda d, j: d.pop("permissions"),
     check_permissions, "top-level 'permissions'"),
    # job-level permissions
    ("job-write-all", lambda d, j: _setitem(j, "permissions", "write-all"),
     check_permissions, "must be a mapping"),
    ("job-read-all", lambda d, j: _setitem(j, "permissions", "read-all"),
     check_permissions, "must be a mapping"),
    ("job-contents-write", lambda d, j: _setitem(j, "permissions", {"contents": "write"}),
     check_permissions, "expands permission 'contents'"),
    ("job-additional-read-scope", lambda d, j: _setitem(j, "permissions", {"issues": "read"}),
     check_permissions, "introduces permission scope 'issues"),
    ("job-contents-plus-extra-read-scope",
     lambda d, j: _setitem(j, "permissions", {"contents": "read", "actions": "read"}),
     check_permissions, "introduces permission scope 'actions"),
    ("other-job-in-workflow-write-all",
     lambda d, j: _setitem(d["jobs"], "extra", {"runs-on": "ubuntu-latest",
                                                "permissions": "write-all",
                                                "steps": [{"run": "echo hi"}]}),
     check_permissions, "job 'extra' permissions must be a mapping"),
    # warning plugin disables
    ("p-no-warnings", lambda d, j: _append_pytest_args(d, j, "-p no:warnings"),
     check_no_warning_plugins_disabled, "-p no:warnings"),
    ("p-joined-no-warnings", lambda d, j: _append_pytest_args(d, j, "-pno:warnings"),
     check_no_warning_plugins_disabled, "-p no:warnings"),
    ("p-equals-no-warnings", lambda d, j: _append_pytest_args(d, j, "-p=no:warnings"),
     check_no_warning_plugins_disabled, "-p no:warnings"),
    ("p-no-unraisableexception",
     lambda d, j: _append_pytest_args(d, j, "-p no:unraisableexception"),
     check_no_warning_plugins_disabled, "-p no:unraisableexception"),
    ("p-joined-no-unraisableexception",
     lambda d, j: _append_pytest_args(d, j, "-pno:unraisableexception"),
     check_no_warning_plugins_disabled, "-p no:unraisableexception"),
    ("second-pytest-step-disables-warnings",
     lambda d, j: j["steps"].append({"name": "Extra tests", "working-directory": "agent",
                                     "run": "python -m pytest -p no:warnings"}),
     check_no_warning_plugins_disabled, "-p no:warnings"),
    # PYTEST_ADDOPTS overrides
    ("workflow-env-pytest-addopts",
     lambda d, j: _setitem(d, "env", {"PYTEST_ADDOPTS": "-W ignore"}),
     check_no_pytest_addopts, "workflow env sets PYTEST_ADDOPTS"),
    ("job-env-pytest-addopts", lambda d, j: _setitem(j, "env", {"PYTEST_ADDOPTS": "-W ignore"}),
     check_no_pytest_addopts, "job env sets PYTEST_ADDOPTS"),
    ("step-env-pytest-addopts",
     lambda d, j: _setitem(_pytest_step(d, j), "env", {"PYTEST_ADDOPTS": "-p no:warnings"}),
     check_no_pytest_addopts, "env sets PYTEST_ADDOPTS"),
    ("inline-pytest-addopts",
     lambda d, j: _setitem(_pytest_step(d, j), "run",
                           'PYTEST_ADDOPTS="-W ignore" ' + _pytest_step(d, j)["run"]),
     check_no_pytest_addopts, "in its run script"),
    ("github-env-pytest-addopts",
     lambda d, j: _insert_step_before_pytest(
         d, j, {"name": "Tweak", "run": 'echo "PYTEST_ADDOPTS=-W ignore" >> "$GITHUB_ENV"'}),
     check_no_pytest_addopts, "in its run script"),
    # extra warning filter via joined -W
    ("joined-w-ignore", lambda d, j: _append_pytest_args(d, j, "-Wignore::RuntimeWarning"),
     check_pytest_command, "expected warning filters exactly"),
    # caching
    ("cache-pip-removed", lambda d, j: _with(_setup_python(d, j)).pop("cache"),
     check_pip_cache, "cache: pip"),
    ("cache-not-pip", lambda d, j: _setitem(_with(_setup_python(d, j)), "cache", "pipenv"),
     check_pip_cache, "cache: pip"),
    ("cache-path-missing-dev-requirements",
     lambda d, j: _setitem(_with(_setup_python(d, j)), "cache-dependency-path",
                           "agent/requirements.txt"),
     check_pip_cache, "agent/requirements-dev.txt"),
    # requirements installation
    ("install-missing-dev-requirements",
     lambda d, j: _setitem(_install_step(d, j), "run",
                           "python -m pip install -r agent/requirements.txt"),
     check_requirements_installed, "agent/requirements-dev.txt"),
    ("install-paths-wrong-for-working-directory",
     lambda d, j: _setitem(_install_step(d, j), "working-directory", "agent"),
     check_requirements_installed, "agent/requirements.txt"),
    # action versions & checkout credentials
    ("checkout-v4", lambda d, j: _setitem(_checkout(d, j), "uses", "actions/checkout@v4"),
     check_action_versions, "actions/checkout@v7"),
    ("setup-python-v5",
     lambda d, j: _setitem(_setup_python(d, j), "uses", "actions/setup-python@v5"),
     check_action_versions, "actions/setup-python@v7"),
    ("checkout-persist-credentials-missing", lambda d, j: _checkout(d, j).pop("with"),
     check_checkout_does_not_persist_credentials, "persist-credentials: false"),
    ("checkout-persist-credentials-true",
     lambda d, j: _setitem(_with(_checkout(d, j)), "persist-credentials", True),
     check_checkout_does_not_persist_credentials, "persist-credentials: false"),
    # deployment
    ("disallowed-action",
     lambda d, j: j["steps"].append({"uses": "peaceiris/actions-gh-pages@v4"}),
     check_no_deployment, "not one of the allowed actions"),
    ("git-push", lambda d, j: j["steps"].append({"run": "git push origin main"}),
     check_no_deployment, "deployment command"),
    ("docker-push", lambda d, j: j["steps"].append({"run": "docker build . && docker push img"}),
     check_no_deployment, "deployment command"),
    ("flyctl-deploy", lambda d, j: j["steps"].append({"run": "flyctl deploy --remote-only"}),
     check_no_deployment, "deployment command"),
    ("deploy-job-in-same-workflow",
     lambda d, j: _setitem(d["jobs"], "deploy", {"runs-on": "ubuntu-latest",
                                                 "steps": [{"run": "kubectl apply -f k8s/"}]}),
     check_no_deployment, "job 'deploy' runs a deployment command"),
    ("reusable-workflow-job",
     lambda d, j: _setitem(d["jobs"], "release", {"uses": "org/repo/.github/workflows/d.yml@v1"}),
     check_no_deployment, "reusable workflow"),
    ("job-environment", lambda d, j: _setitem(j, "environment", "production"),
     check_no_environment, "must not declare a deployment 'environment'"),
]


@pytest.mark.parametrize(
    "mutate, validator, expected",
    [case[1:] for case in NEGATIVE_CASES],
    ids=[case[0] for case in NEGATIVE_CASES],
)
def test_prohibited_configuration_is_detected(mutable, mutate, validator, expected):
    doc, job = mutable
    assert validator(doc, job) == [], "precondition: real workflow must pass this validator"
    mutate(doc, job)
    violations = validator(doc, job)
    assert any(expected in v for v in violations), (
        f"expected a violation containing {expected!r}, got {violations}"
    )


# --- allowed configurations are not flagged (false-positive guards) ----------------------


ALLOWED_CASES = [
    ("relative-requirements-with-working-directory",
     lambda d, j: (_setitem(_install_step(d, j), "working-directory", "agent"),
                   _setitem(_install_step(d, j), "run",
                            "python -m pip install -r requirements.txt -r requirements-dev.txt")),
     check_requirements_installed),
    ("relative-requirements-with-cd",
     lambda d, j: _setitem(_install_step(d, j), "run",
                           "cd agent && pip install --requirement=requirements.txt "
                           "-rrequirements-dev.txt"),
     check_requirements_installed),
    ("job-permissions-same-as-top-level",
     lambda d, j: _setitem(j, "permissions", {"contents": "read"}), check_permissions),
    ("job-permissions-reduced-to-none",
     lambda d, j: _setitem(j, "permissions", {"contents": "none"}), check_permissions),
    ("job-permissions-empty", lambda d, j: _setitem(j, "permissions", {}), check_permissions),
    ("continue-on-error-false", lambda d, j: _setitem(j, "continue-on-error", False),
     check_cannot_silently_pass),
    ("deploy-like-words-in-ordinary-commands",
     lambda d, j: j["steps"].append({"name": "Publish release notes preview",
                                     "run": "python scripts/release_notes.py\n"
                                            "ls pages/ && echo 'deploy later'\n"
                                            "git status"}),
     check_no_deployment),
    ("allowlisted-cache-action",
     lambda d, j: j["steps"].append({"uses": "actions/cache@v4",
                                     "with": {"path": "x", "key": "k"}}),
     check_no_deployment),
    ("pytest-plugin-enabled-not-disabled",
     lambda d, j: _append_pytest_args(d, j, "-p pytest_asyncio"),
     check_no_warning_plugins_disabled),
]


@pytest.mark.parametrize(
    "mutate, validator",
    [case[1:] for case in ALLOWED_CASES],
    ids=[case[0] for case in ALLOWED_CASES],
)
def test_allowed_configuration_is_not_flagged(mutable, mutate, validator):
    doc, job = mutable
    mutate(doc, job)
    _assert_no_violations(validator(doc, job))


# --- discovery of the agent CI job across multiple workflows ------------------------------


def _other_pytest_workflow() -> dict:
    return {
        "on": {"push": {"branches": ["main"]}},
        "jobs": {"docs": {"runs-on": "ubuntu-latest",
                          "steps": [{"working-directory": "docs", "run": "python -m pytest"}]}},
    }


def test_discovery_ignores_pytest_jobs_for_other_directories(workflow):
    docs = [(Path("docs.yml"), _other_pytest_workflow()), (workflow["path"], workflow["doc"])]
    path, _, job_name, _ = _select_agent_ci_job(docs)
    assert (path, job_name) == (workflow["path"], workflow["job_name"])


def test_discovery_rejects_ambiguous_agent_jobs_across_files(workflow):
    docs = [(workflow["path"], workflow["doc"]), (Path("copy.yml"), copy.deepcopy(workflow["doc"]))]
    with pytest.raises(WorkflowDiscoveryError, match="Multiple ambiguous agent CI jobs"):
        _select_agent_ci_job(docs)


def test_discovery_rejects_ambiguous_agent_jobs_in_one_file(mutable, workflow):
    doc, job = mutable
    doc["jobs"]["test-again"] = copy.deepcopy(job)
    with pytest.raises(WorkflowDiscoveryError, match="Multiple ambiguous agent CI jobs"):
        _select_agent_ci_job([(workflow["path"], doc)])


def test_discovery_fails_when_pytest_does_not_run_from_agent(mutable, workflow):
    doc, job = mutable
    _pytest_step(doc, job)["working-directory"] = "."
    with pytest.raises(WorkflowDiscoveryError, match="No workflow .* runs pytest from 'agent/'"):
        _select_agent_ci_job([(workflow["path"], doc)])


def test_discovery_fails_with_no_workflows():
    with pytest.raises(WorkflowDiscoveryError, match="No workflow"):
        _select_agent_ci_job([])


# --- mechanical proof that the required command fails on warnings/failures -----


REQUIRED_PYTEST_ARGS = [
    "-q",
    "-W", "error::RuntimeWarning",
    "-W", "error::pytest.PytestUnraisableExceptionWarning",
]


def _run_required_command(tmp_path: Path, source: str) -> subprocess.CompletedProcess:
    test_file = tmp_path / "test_fixture.py"
    test_file.write_text(textwrap.dedent(source))
    return subprocess.run(
        [sys.executable, "-m", "pytest", str(test_file), *REQUIRED_PYTEST_ARGS],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_required_command_passes_an_ordinary_test(tmp_path):
    result = _run_required_command(tmp_path, """
        def test_ok():
            assert True
    """)
    assert result.returncode == 0, result.stdout + result.stderr


def test_required_command_fails_an_ordinary_failing_test(tmp_path):
    result = _run_required_command(tmp_path, """
        def test_fails():
            assert 1 == 2
    """)
    assert result.returncode != 0, result.stdout + result.stderr


def test_required_command_fails_on_runtime_warning(tmp_path):
    result = _run_required_command(tmp_path, """
        import warnings

        def test_warns():
            warnings.warn("bad state", RuntimeWarning)
    """)
    assert result.returncode != 0, result.stdout + result.stderr


def test_required_command_fails_on_unraisable_exception(tmp_path):
    result = _run_required_command(tmp_path, """
        import gc

        class _Boom:
            def __del__(self):
                raise ValueError("boom during finalization")

        def test_unraisable():
            obj = _Boom()
            del obj
            gc.collect()
    """)
    assert result.returncode != 0, result.stdout + result.stderr
