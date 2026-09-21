"""Independent, offline validation of the GitHub Actions CI workflow required by
tasks/github-actions-ci.md.

These tests do not assume any particular workflow filename or job name — they locate the
relevant workflow structurally (a job with a step that runs pytest) so they keep working
regardless of how the workflow file ends up named. They are expected to fail until a
conforming workflow exists under .github/workflows/.
"""

from __future__ import annotations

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

REQUIRED_PYTHON_VERSION = "3.12"
REQUIRED_WARNING_FLAGS = {
    "error::RuntimeWarning",
    "error::pytest.PytestUnraisableExceptionWarning",
}
SECRETS_EXPR_RE = re.compile(r"\$\{\{\s*secrets\.", re.IGNORECASE)

# Scoped to specific YAML fields (a step's `uses:`/`run:`), not a raw text scan of the whole
# file, so a comment or a dependency name elsewhere can't trip these.
DEPLOY_ACTION_MARKERS = ("deploy", "release", "publish-", "pages", "kubernetes", "helm")
DEPLOY_COMMAND_MARKERS = (
    "flyctl", "vercel", "netlify", "terraform apply", "kubectl", "helm upgrade",
    "aws s3 sync", "aws deploy", "gcloud app deploy", "render deploy", "git push",
    "rsync", "docker push",
)
EXTERNAL_SERVICE_HOST_MARKERS = (
    "twilio.com", "sendgrid.com", "livekit.cloud", "api.anthropic.com",
    "calendar.google.com", "googleapis.com",
)
NETWORK_COMMAND_MARKERS = ("curl ", "wget ")


def _load_workflow_files() -> list[Path]:
    if not WORKFLOWS_DIR.is_dir():
        return []
    return sorted(
        p for p in WORKFLOWS_DIR.iterdir()
        if p.is_file() and p.suffix in (".yml", ".yaml")
    )


def _on_key(doc: dict):
    """PyYAML's YAML-1.1 resolver parses a bare `on:` mapping key as the boolean True, not the
    string "on". Valid GitHub Actions syntax is never required to quote it, so check both."""
    if "on" in doc:
        return doc["on"]
    return doc.get(True)


def _iter_steps(job: dict) -> list[dict]:
    return job.get("steps") or []


def _normalize_run(script: str) -> str:
    """Collapses line continuations and arbitrary whitespace/line-wrapping so semantic command
    checks don't depend on formatting."""
    return " ".join(script.replace("\\\n", " ").split())


def _tokenize(step: dict):
    run = step.get("run")
    if not isinstance(run, str):
        return None, None
    normalized = _normalize_run(run)
    try:
        return normalized, shlex.split(normalized)
    except ValueError:
        return normalized, None


def _job_runs_pytest(job: dict) -> bool:
    for step in _iter_steps(job):
        _, tokens = _tokenize(step)
        if tokens and "pytest" in tokens:
            return True
    return False


def _find_candidate_jobs():
    """Returns [(path, doc, job_name, job)] for every job, across every workflow file, that has
    a step invoking pytest. Used to locate "the" CI workflow without assuming a filename."""
    candidates = []
    for path in _load_workflow_files():
        try:
            doc = yaml.safe_load(path.read_text())
        except yaml.YAMLError as exc:
            pytest.fail(f"{path}: not valid YAML ({exc})")
        if not isinstance(doc, dict):
            continue
        jobs = doc.get("jobs")
        if not isinstance(jobs, dict):
            continue
        for job_name, job in jobs.items():
            if isinstance(job, dict) and _job_runs_pytest(job):
                candidates.append((path, doc, job_name, job))
    return candidates


def _pytest_step(job: dict):
    for step in _iter_steps(job):
        normalized, tokens = _tokenize(step)
        if tokens and "pytest" in tokens:
            return step, normalized, tokens
    return None, None, None


@pytest.fixture(scope="module")
def workflow():
    candidates = _find_candidate_jobs()
    if not candidates:
        pytest.fail(
            f"No workflow under {WORKFLOWS_DIR} defines a job with a step that runs pytest. "
            "Expected a workflow implementing tasks/github-actions-ci.md."
        )
    if len(candidates) > 1:
        names = ", ".join(f"{p.name}:{job_name}" for p, _, job_name, _ in candidates)
        pytest.fail(
            "Multiple ambiguous candidate pytest jobs found across workflow files "
            f"(expected exactly one): {names}"
        )
    path, doc, job_name, job = candidates[0]
    return {"path": path, "doc": doc, "job_name": job_name, "job": job}


# --- structure & discovery -------------------------------------------------


def test_workflow_yaml_is_valid_and_has_expected_top_level_shape():
    files = _load_workflow_files()
    assert files, f"No workflow files found under {WORKFLOWS_DIR}"
    for path in files:
        doc = yaml.safe_load(path.read_text())
        assert isinstance(doc, dict), f"{path}: workflow root must be a mapping"
        assert _on_key(doc) is not None, f"{path}: missing top-level trigger ('on') key"
        assert isinstance(doc.get("jobs"), dict) and doc["jobs"], f"{path}: missing 'jobs'"


def test_exactly_one_pytest_job_is_identifiable(workflow):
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


# --- permissions --------------------------------------------------------------


def test_permissions_are_minimal_read_only(workflow):
    perms = workflow["doc"].get("permissions")
    if perms is None:
        perms = workflow["job"].get("permissions")
    assert isinstance(perms, dict), (
        "workflow or job must declare an explicit 'permissions' mapping "
        "(not a bare 'read-all'/'write-all' string, and not the implicit default)"
    )
    contents = str(perms.get("contents", "")).lower()
    assert contents == "read", f"'contents' permission must be exactly 'read', got {contents!r}"
    for scope, level in perms.items():
        assert "write" not in str(level).lower(), (
            f"permission '{scope}: {level}' grants write access; only read access is allowed"
        )


# --- Python setup -------------------------------------------------------------


def test_python_3_12_is_configured(workflow):
    setup_steps = [
        s for s in _iter_steps(workflow["job"])
        if isinstance(s.get("uses"), str) and s["uses"].split("@")[0] == "actions/setup-python"
    ]
    assert setup_steps, "job must use actions/setup-python"
    versions = {
        str(s.get("with", {}).get("python-version", "")).strip()
        for s in setup_steps
    }
    assert REQUIRED_PYTHON_VERSION in versions, (
        f"actions/setup-python must request python-version '{REQUIRED_PYTHON_VERSION}', "
        f"found {versions or 'none'}"
    )


# --- dependency installation & caching ----------------------------------------


def test_both_requirements_files_are_installed(workflow):
    scripts = "\n".join(
        normalized for normalized, _ in
        (_tokenize(step) for step in _iter_steps(workflow["job"]))
        if normalized
    )
    assert "agent/requirements.txt" in scripts, "no step installs agent/requirements.txt"
    assert "agent/requirements-dev.txt" in scripts, "no step installs agent/requirements-dev.txt"
    assert re.search(r"pip\s+install[^\n]*requirements", scripts), (
        "requirements files are referenced, but no 'pip install' step installs them"
    )


def test_cache_key_covers_both_requirements_files(workflow):
    steps = _iter_steps(workflow["job"])

    setup_python_cache_paths = [
        step.get("with", {}).get("cache-dependency-path", "")
        for step in steps
        if isinstance(step.get("uses"), str)
        and step["uses"].split("@")[0] == "actions/setup-python"
    ]
    cache_action_keys = [
        step.get("with", {}).get("key", "")
        for step in steps
        if isinstance(step.get("uses"), str)
        and step["uses"].split("@")[0] == "actions/cache"
    ]

    candidates = [c for c in setup_python_cache_paths + cache_action_keys if c]
    assert candidates, (
        "no dependency cache configured (expected actions/setup-python's "
        "'cache-dependency-path' or an actions/cache step's 'key')"
    )
    combined = " ".join(str(c) for c in candidates)
    assert "agent/requirements.txt" in combined, "cache key/path must include agent/requirements.txt"
    assert "agent/requirements-dev.txt" in combined, (
        "cache key/path must include agent/requirements-dev.txt"
    )


# --- the pytest invocation itself ----------------------------------------------


def test_exact_pytest_command_is_used(workflow):
    step, normalized, tokens = _pytest_step(workflow["job"])
    assert step is not None, "no run step invokes pytest"

    assert "python" in tokens, f"expected 'python -m pytest', got: {normalized!r}"
    py_idx = tokens.index("python")
    assert tokens[py_idx:py_idx + 3] == ["python", "-m", "pytest"], (
        f"expected a contiguous 'python -m pytest' invocation, got: {normalized!r}"
    )
    assert "-q" in tokens, f"missing required '-q' flag: {normalized!r}"

    w_values = [tokens[i + 1] for i, t in enumerate(tokens) if t == "-W" and i + 1 < len(tokens)]
    assert set(w_values) == REQUIRED_WARNING_FLAGS, (
        f"expected -W flags exactly {REQUIRED_WARNING_FLAGS}, found {set(w_values)}"
    )
    assert len(w_values) == len(REQUIRED_WARNING_FLAGS), (
        f"expected exactly {len(REQUIRED_WARNING_FLAGS)} '-W' flags, found {len(w_values)}"
    )


def test_tests_run_from_agent_directory(workflow):
    job = workflow["job"]
    step, normalized, _ = _pytest_step(job)
    assert step is not None

    working_dir = (
        step.get("working-directory")
        or job.get("defaults", {}).get("run", {}).get("working-directory")
        or workflow["doc"].get("defaults", {}).get("run", {}).get("working-directory")
    )
    ran_via_cd = bool(re.match(r"^cd\s+agent(\s|/|&&|$)", normalized))
    assert working_dir == "agent" or ran_via_cd, (
        "pytest must run with its working directory set to 'agent' "
        "(via 'working-directory: agent', a matching 'defaults.run.working-directory', "
        "or 'cd agent && ...')"
    )


def test_pytest_step_cannot_silently_pass(workflow):
    step, normalized, _ = _pytest_step(workflow["job"])
    assert step is not None
    assert step.get("continue-on-error") is not True, (
        "pytest step must not set continue-on-error: true"
    )
    assert not re.search(r"\|\|\s*true\b", normalized), "pytest step suppresses failures with '|| true'"
    assert not re.search(r"\bexit\s+0\b", normalized), "pytest step suppresses failures with 'exit 0'"
    assert "set +e" not in normalized, "pytest step disables shell error propagation"


# --- no secrets / deployment / external services --------------------------------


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


def test_no_deployment_environment_configuration(workflow):
    assert "environment" not in workflow["doc"], "workflow must not declare a deployment 'environment'"
    assert "environment" not in workflow["job"], "job must not declare a deployment 'environment'"


def test_no_deployment_steps_or_actions(workflow):
    for step in _iter_steps(workflow["job"]):
        uses = step.get("uses")
        if isinstance(uses, str):
            action_name = uses.split("@")[0].lower()
            for marker in DEPLOY_ACTION_MARKERS:
                assert marker not in action_name, (
                    f"step uses '{uses}', which looks like a deployment action"
                )
        run = step.get("run")
        if isinstance(run, str):
            normalized = _normalize_run(run).lower()
            for marker in DEPLOY_COMMAND_MARKERS:
                assert marker not in normalized, (
                    f"step run script invokes a deployment command ({marker!r}): {run!r}"
                )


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
