# Task: Add GitHub Actions CI

## Objective

Run the complete agent test suite automatically for every pull request and every push to main.

## Requirements

1. Create a GitHub Actions workflow under `.github/workflows/`.
2. Use a supported Python version compatible with the application.
3. Install:
   - `agent/requirements.txt`
   - `agent/requirements-dev.txt`
4. Run tests from the `agent` directory.
5. Treat these warnings as errors:
   - `RuntimeWarning`
   - `pytest.PytestUnraisableExceptionWarning`
6. Do not use real LiveKit, Twilio, email, calendar or other external services.
7. Do not expose credentials or patient information in workflow logs.
8. Cache Python dependencies only if the cache key includes the relevant requirements files.

## Required test command

python -m pytest -q \
  -W error::RuntimeWarning \
  -W error::pytest.PytestUnraisableExceptionWarning

## Triggers

- Every pull request targeting `main`
- Every push to `main`

## Acceptance criteria

- The workflow runs successfully on GitHub-hosted runners.
- All existing tests pass.
- A failing test causes the workflow to fail.
- A runtime warning causes the workflow to fail.
- No production deployment occurs from this workflow.
- No application secrets are required to run the test suite.
- The workflow can later be selected as a required status check for `main`.