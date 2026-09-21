# HealthAITest Coding Agent Instructions

## Project

This repository contains the SquawkVoice Dental voice-agent application.

## Before editing

For every nontrivial change, first provide:

1. Requirement interpretation

2. Files expected to change

3. Interfaces affected

4. Data-model changes

5. Failure modes

6. Security implications

7. Testing strategy

8. Backward-compatibility concerns

Wait for approval before implementing major changes.

## Engineering rules

- Make only task-relevant changes.

- Do not modify unrelated files.

- Do not delete or weaken tests to make them pass.

- Preserve existing behavior unless the requirement explicitly changes it.

- Never commit credentials, tokens, patient data, or `.env` files.

- Do not log patient information or authentication credentials.

- Review the complete diff before committing.

- Never push directly to `main`.

## Voice-agent requirements

- Avoid leaving LiveKit sessions open after calls end.

- Handle timeouts, disconnections, and cancellation explicitly.

- Do not retry non-idempotent actions automatically.

- Appointment changes must not be duplicated.

- SMS messages must not be sent more than once.

- External-service failures must be observable.

- Patient information must not appear in ordinary application logs.

## Completion requirements

Before completing a task:

1. Run relevant tests.

2. Review changed files.

3. Report tests executed and results.

4. Report known risks or limitations.

5. Provide the commit hash if a commit was created.