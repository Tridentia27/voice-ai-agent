# Task: Verify LiveKit session cleanup

## Objective

Ensure that LiveKit voice sessions are closed when a call ends,

disconnects, fails, or exceeds its permitted duration.

## Requirements

1. Normal call completion closes the session.

2. Caller disconnection closes the session.

3. Unhandled agent errors trigger cleanup.

4. Maximum call duration triggers cleanup.

5. Cleanup is safe when called more than once.

6. Cleanup failures are logged without exposing patient information.

7. Existing successful call behavior remains unchanged.

## Security and privacy

- Do not log patient names, phone numbers, appointment details, or transcripts.

- Do not log LiveKit, Anthropic, Twilio, or other credentials.

- Tests must use mocks or test fixtures rather than production services.

- Tests must not make real telephone calls or send real SMS messages.

## Acceptance criteria

- Automated tests cover normal completion, disconnection, timeout, and error.

- Cleanup is idempotent.

- No real external services are invoked by tests.

- Existing tests continue to pass.

- The implementation agent does not weaken independent tests.