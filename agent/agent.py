import asyncio
import logging

from dotenv import load_dotenv
from livekit.agents import AgentSession, ChatMessage, JobContext, WorkerOptions, cli, inference
from livekit.agents.voice.events import CloseReason, LLMError
from livekit.plugins import anthropic, silero

import store
from dental_agent import FrontDeskAgent, SharedState

load_dotenv()
logger = logging.getLogger("voice-agent")

store.init_db()

# Hard backstop against a stuck/leaked session — a LiveKit usage export turned up several early
# sessions that sat open for hours with no one on the line (one for nearly 15 hours), silently
# racking up billed room and inference time. No legitimate call should ever run this long, so
# hitting this is always a bug being caught, never a real conversation being cut short.
MAX_CALL_DURATION_SECONDS = 20 * 60

# Bounds how long job shutdown waits for an in-flight cleanup task (below) once it's actually
# scheduled on the event loop, before cancelling it and moving on — a genuinely stuck task (e.g.
# wait_for_idle() never returning) must not hold a room, and its billing, open indefinitely just
# because shutdown is polite about it. This is not a strict wall-clock ceiling on its own: each
# such task makes a synchronous, blocking store.* (sqlite3) call, which can itself block the event
# loop for up to store's own busy_timeout (10s, see store._conn()) before this wait's clock is
# even able to elapse. Worst case, shutdown can take on the order of busy_timeout plus this value,
# not just this value.
SESSION_CLEANUP_SHUTDOWN_TIMEOUT_SECONDS = 3


async def entrypoint(ctx: JobContext):
    await ctx.connect()
    # The room name (server-generated, unique per call, known to the browser) is used as the
    # conversation id so the console UI can correlate "the call I just started" with its record.
    conversation_id = ctx.room.name
    store.create_conversation(conversation_id, channel="voice")
    shared = SharedState(conversation_id)

    # Tracks every in-flight cleanup task (early session-close, and the normal end-of-call hangup
    # below) so job shutdown (below) can wait on them, bounded, and cancel+await whatever's still
    # pending rather than abandoning it — instead of leaving them fire-and-forget.
    _cleanup_tasks: set[asyncio.Task] = set()

    def _track_cleanup_task(task: asyncio.Task) -> None:
        _cleanup_tasks.add(task)

        def _on_done(t: asyncio.Task) -> None:
            _cleanup_tasks.discard(t)
            if not t.cancelled() and (exc := t.exception()) is not None:
                # exc_info expects a live exception context (or an explicit (type, value,
                # traceback) tuple) — passing the exception object alone here does not reliably
                # carry its traceback once the task has already finished.
                logger.error(
                    "session cleanup task failed: %s", t.get_name(),
                    exc_info=(type(exc), exc, exc.__traceback__),
                )

        task.add_done_callback(_on_done)

    def _spawn_cleanup(coro, *, name: str) -> asyncio.Task:
        # Keeps a strong reference to an otherwise fire-and-forget task so it can't be garbage
        # collected mid-flight.
        task = asyncio.create_task(coro, name=name)
        _track_cleanup_task(task)
        return task

    async def _hangup():
        # Actually end the call once the conversation is done, instead of leaving the room open
        # until the caller manually hangs up — wait for any in-flight speech (the tool result
        # itself, if the model says anything more after "Conversation closed.") to finish first,
        # then delete the room outright so every participant (browser tester or a real phone
        # caller) is disconnected, not just the agent.
        #
        # dental_agent._do_end_conversation schedules this via asyncio.create_task(shared.on_ended())
        # rather than awaiting it directly (and _on_llm_exhausted below awaits it in-line, as part
        # of its own task) — either way, tracking whichever task ends up running this body (rather
        # than wrapping it in yet another task) is what lets job shutdown wait for/cancel it below.
        task = asyncio.current_task()
        if task is not None:
            _track_cleanup_task(task)
        # delete_room() lives in a finally so it still runs even if wait_for_idle() is cancelled
        # (e.g. job shutdown cancelling a stuck hangup task after its bounded timeout, below) —
        # a plain except Exception around wait_for_idle() alone wouldn't catch that, since
        # asyncio.CancelledError is a BaseException, and would leave the room undeleted.
        try:
            try:
                await session.wait_for_idle()
            except Exception:
                logger.debug("wait_for_idle failed before hangup; deleting the room anyway", exc_info=True)
        finally:
            try:
                await ctx.delete_room()
            except Exception:
                logger.warning("failed to delete room after call ended", exc_info=True)

    shared.on_ended = _hangup

    async def _watchdog() -> None:
        await asyncio.sleep(MAX_CALL_DURATION_SECONDS)
        if store.conversation_outcome(conversation_id) is not None:
            return
        logger.warning(
            "call %s exceeded max duration (%ss) — force-ending as a stuck-session safeguard",
            conversation_id, MAX_CALL_DURATION_SECONDS,
        )
        # Neither persistence call may block reclaiming the room — this watchdog exists precisely
        # for the stuck-session case, so it must be the most robust cleanup path, not the most
        # fragile one.
        try:
            store.flag_needs_human(conversation_id)
        except Exception:
            logger.warning("watchdog failed to flag_needs_human for %s", conversation_id, exc_info=True)
        try:
            store.end_conversation(
                conversation_id, "callback", "Call exceeded the maximum allowed duration — force-ended as a safeguard."
            )
        except Exception:
            logger.warning("watchdog failed to end_conversation for %s", conversation_id, exc_info=True)
        # Deletes the room directly rather than going through shared.on_ended()/_hangup() — that
        # path waits for the session to go idle first, which is exactly what a genuinely stuck
        # session (the reason this watchdog exists) might never do. This is a force-kill, not a
        # graceful goodbye.
        try:
            await ctx.delete_room()
        except Exception:
            logger.warning("watchdog failed to delete room %s", conversation_id, exc_info=True)

    watchdog_task = asyncio.create_task(_watchdog())

    session = AgentSession(
        vad=silero.VAD.load(),
        # STT/TTS run through LiveKit Inference: billed via LiveKit Cloud, no separate
        # provider account/API key needed.
        stt=inference.STT(model="deepgram/nova-3", language="en"),
        # Haiku over Sonnet here: faster time-to-first-token is worth the capability tradeoff for
        # the live conversational path. turn_detection isn't set explicitly — AgentSession
        # auto-selects the installed turn-detector plugin (predicts end-of-turn from meaning +
        # acoustics, not just silence duration) over plain VAD when it's available.
        # caching="ephemeral": every turn otherwise resends the full system prompt, tool
        # schemas, and growing chat history at full input price — a long call was paying
        # standard-input rate ($1/MTok) for the same prefix over and over instead of the
        # cached-read rate ($0.10/MTok) after the first turn writes it to cache.
        # _strict_tool_schema=False: with it on (the plugin's default), Anthropic's own strict
        # tool-schema transform rejects SchedulerAgent's real 13-tool set outright with "Schema is
        # too complex" — reproduced directly against the live API with SchedulerAgent's actual
        # tools (fails under strict=True, succeeds under strict=False with the identical tools).
        # This is what's been causing the "trouble connecting" fallback specifically after
        # handing off to scheduling.
        llm=anthropic.LLM(model="claude-haiku-4-5-20251001", caching="ephemeral", _strict_tool_schema=False),
        # speaking_rate slightly under 1.0 (default): 0.85 (the first attempt) overcorrected and
        # read as "annoyingly slow" — 0.95 is a much smaller nudge off the default rate.
        tts=inference.TTS(
            model="inworld/inworld-tts-2", voice="Ashley", language="en", extra_kwargs={"speaking_rate": 0.95}
        ),
        # turn_handling replaces the deprecated top-level allow_interruptions/
        # min_interruption_duration/min_endpointing_delay kwargs (removed in v2.0). "adaptive" mode
        # falls back to plain VAD automatically if the deployment doesn't support it — safe to
        # request unconditionally. resume_false_interruption is the important part: a false
        # positive (agent's own reply misread as the caller interrupting) resumes the cut-off
        # speech instead of leaving it truncated, which the old flat kwargs had no way to do.
        turn_handling={
            "interruption": {
                "enabled": True,
                "mode": "adaptive",
                "min_duration": 0.4,
                "resume_false_interruption": True,
                "false_interruption_timeout": 2.0,
            },
            "endpointing": {"min_delay": 0.4},
        },
    )

    @session.on("conversation_item_added")
    def _on_item(event):
        if not isinstance(event.item, ChatMessage) or event.item.role not in ("user", "assistant"):
            return
        speaker = "caller" if event.item.role == "user" else "agent"
        store.add_turn(conversation_id, speaker, event.item.text_content or "", shared.current_agent)

    # A transient network issue between our host and Anthropic (seen intermittently — e.g. a
    # documented "elevated latency for US Midwest traffic" incident) makes the LLM call time out.
    # The framework retries on its own; LLMError.recoverable is False only once it's truly given
    # up. Before this hook, that meant total silence for the rest of the call — the caller had no
    # way to know anything was wrong. Speak a fixed apology (no LLM needed) and end the call
    # cleanly instead of leaving them talking to nothing.
    llm_exhausted = False

    @session.on("error")
    def _on_error(event):
        nonlocal llm_exhausted
        if not (isinstance(event.error, LLMError) and not event.error.recoverable) or llm_exhausted:
            return
        llm_exhausted = True
        # Tracked via _spawn_cleanup (not a raw create_task) so job shutdown can wait for, or
        # cancel-and-await, this task — the same as every other cleanup task below. Previously
        # this only entered _cleanup_tasks once it reached _hangup() at the very end of its own
        # body, leaving it invisible to shutdown for the ~15s callback-number flow and the
        # persistence calls that precede that — long enough for shutdown to record "abandoned"
        # while this task was still about to independently record "callback" for the same call.
        _spawn_cleanup(_on_llm_exhausted(), name="llm_exhausted_cleanup")

    async def _on_llm_exhausted():
        if store.conversation_outcome(conversation_id) is not None:
            return

        # A fully scripted mini-flow that never touches the (broken) LLM again: speak a fixed
        # line, capture whatever the caller says next via STT alone (conversation_item_added
        # fires as soon as a user turn is transcribed, independent of whether the framework's own
        # follow-up LLM call — which will likely also fail — ever succeeds), then close out. Best
        # effort and unvalidated by design: a human reads the raw text themselves.
        captured: dict[str, str | None] = {"text": None}
        got_reply = asyncio.Event()

        def _capture_next_user_turn(event):
            if isinstance(event.item, ChatMessage) and event.item.role == "user" and captured["text"] is None:
                captured["text"] = event.item.text_content or ""
                got_reply.set()

        session.on("conversation_item_added", _capture_next_user_turn)
        # Now that this task is tracked (_spawn_cleanup, in _on_error above), job shutdown may
        # cancel it if it's still running past the shutdown timeout — which can happen anywhere
        # below, well before shared.on_ended()/_hangup() at the very end normally deletes the
        # room. reached_hangup guards the finally below so a cancellation (or any other exit)
        # before that point still reclaims the room, instead of leaving it open because _hangup()
        # itself was never reached to do so.
        reached_hangup = False
        try:
            try:
                await session.say(
                    "I'm sorry, I'm having trouble connecting to our booking system right now. "
                    "Could you say your phone number so someone can call you back?",
                    allow_interruptions=False,
                )
                try:
                    await asyncio.wait_for(got_reply.wait(), timeout=15.0)
                except asyncio.TimeoutError:
                    pass
                await session.say(
                    "Thanks — I've got that noted, and someone from the practice will call you back "
                    "shortly. Sorry for the trouble, and have a great day.",
                    allow_interruptions=False,
                )
            except Exception:
                logger.warning("failed during the LLM-exhausted callback-number flow", exc_info=True)
            finally:
                session.off("conversation_item_added", _capture_next_user_turn)

            # None of these persistence calls may block hanging up below — a caller shouldn't stay
            # connected to a dead-air room forever just because a database write failed.
            try:
                store.flag_needs_human(conversation_id)
            except Exception:
                logger.warning("failed to flag_needs_human during LLM-exhausted cleanup", exc_info=True)
            number_note = (
                f'Caller said (raw, unverified): "{captured["text"]}"'
                if captured["text"]
                else "Caller didn't provide a callback number before the call ended."
            )
            try:
                store.set_handoff_notes(
                    conversation_id,
                    f"Technical issue reaching the AI service — the model became unreachable mid-call. {number_note}",
                )
            except Exception:
                logger.warning("failed to set_handoff_notes during LLM-exhausted cleanup", exc_info=True)
            try:
                store.end_conversation(
                    conversation_id, "callback", "Technical issue reaching the AI service — flagged for a callback."
                )
            except Exception:
                logger.warning("failed to end_conversation during LLM-exhausted cleanup", exc_info=True)

            reached_hangup = True
            await shared.on_ended()
        finally:
            if not reached_hangup:
                try:
                    await ctx.delete_room()
                except Exception:
                    logger.warning(
                        "failed to delete room after LLM-exhausted cleanup was cancelled before hangup",
                        exc_info=True,
                    )

    # Closing the AgentSession (e.g. the caller hanging up, or the framework's own retry budget
    # for repeated STT/TTS/LLM errors running out) does not by itself end the job or delete the
    # room — RoomIO's close_on_disconnect only stops the session from interacting; nothing then
    # reclaims the room, so without this the agent's own participant is left sitting in an
    # otherwise-empty room until the MAX_CALL_DURATION_SECONDS watchdog eventually catches it.
    # This reacts to that close promptly instead of relying on the watchdog as the only backstop.
    # JOB_SHUTDOWN is deliberately not handled here — that's _on_shutdown's job, below.
    # USER_INITIATED (this app never triggers it directly today) is left alone too: the existing
    # end_conversation-tool -> _hangup() path is the sole authority for a normal, agent-ended call.
    # (_cleanup_tasks/_spawn_cleanup are defined earlier, above _hangup, since _hangup needs them too.)

    @session.on("close")
    def _on_session_close(event):
        if event.reason not in (CloseReason.PARTICIPANT_DISCONNECTED, CloseReason.ERROR):
            return
        _spawn_cleanup(
            _on_session_closed_early(event.reason), name=f"session_close_cleanup:{event.reason.value}"
        )

    async def _on_session_closed_early(reason: CloseReason) -> None:
        if reason == CloseReason.PARTICIPANT_DISCONNECTED:
            outcome, summary = "abandoned", "Caller disconnected before the call ended."
        else:  # CloseReason.ERROR
            outcome, summary = "callback", "The call ended after a technical error and was not recoverable."

        try:
            try:
                closed = store.end_conversation(conversation_id, outcome, summary)
            except Exception:
                closed = False
                logger.warning(
                    "failed to record end_conversation during early session-close cleanup (%s)",
                    reason, exc_info=True,
                )

            if closed and reason == CloseReason.ERROR:
                try:
                    store.flag_needs_human(conversation_id)
                except Exception:
                    logger.warning("failed to flag_needs_human during early session-close cleanup", exc_info=True)
        finally:
            # Room deletion must not depend on either DB call above: another path may already
            # have closed the conversation record without yet deleting the room, or either call
            # here may have failed outright — either way the room still needs to be reclaimed.
            # delete_room() is already idempotent (a second delete is a harmless no-op the SDK
            # swallows internally), so calling it unconditionally here is always safe.
            try:
                await ctx.delete_room()
            except Exception:
                logger.warning("failed to delete room during early session-close cleanup", exc_info=True)

    await session.start(agent=FrontDeskAgent(shared), room=ctx.room)
    # Fixed, not LLM-generated: this is the very first thing the caller hears, with no prior turn
    # to recover in if it stalls. A generate_reply() here meant that when the Anthropic call for
    # the greeting itself hit the network latency issue above, the caller got total silence and
    # hung up before any retry (or the fallback, which only fires once retries are exhausted)
    # ever got a chance — every one of a batch of test calls did exactly this. A plain session.say()
    # doesn't touch the LLM at all, so the caller always hears something immediately.
    # allow_interruptions=False: production transcripts show spurious "caller" turns (e.g. "Okay.",
    # "Good day.") logged within tens of milliseconds of this greeting starting — far too fast to
    # be a real reply, almost certainly audio/echo noise at connection time being misread as
    # speech. With interruptions allowed, that false positive cut the greeting short mid-sentence,
    # which is what read as "rushed." The greeting is short enough to just always finish.
    await session.say(
        "Thank you for calling Meridian Dental Brookline! Can I get your name, and how can I help you today?",
        allow_interruptions=False,
    )

    async def _on_shutdown():
        watchdog_task.cancel()
        if _cleanup_tasks:
            pending = set(_cleanup_tasks)
            _done, still_pending = await asyncio.wait(pending, timeout=SESSION_CLEANUP_SHUTDOWN_TIMEOUT_SECONDS)
            if still_pending:
                for t in still_pending:
                    logger.warning(
                        "session cleanup task %s did not finish before shutdown timeout; cancelling", t.get_name()
                    )
                    t.cancel()
                # Wait for the cancellation itself to be observed rather than leaving these
                # cancelled-but-unawaited — return_exceptions=True so one task's CancelledError
                # (or anything else) doesn't stop the others from being awaited too.
                await asyncio.gather(*still_pending, return_exceptions=True)
        if store.conversation_outcome(conversation_id) is None:
            store.end_conversation(conversation_id, "abandoned", "Caller disconnected before the call ended.")

    ctx.add_shutdown_callback(_on_shutdown)


if __name__ == "__main__":
    # agent_name enables explicit dispatch, required for the PSTN dispatch rule to reach this
    # worker — but it also means automatic (nameless) dispatch stops working entirely, so the
    # server's /token endpoint must now explicitly request this same agent for browser calls too
    # (see server/main.py) or they'd silently connect to a room with no agent ever dispatched.
    #
    # Render is now on the Standard plan (2GB RAM), so there's no need to pay the cold-start
    # latency tax on every call (num_idle_processes=0) — pre-warm one process instead.
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint, agent_name="dental-front-desk", num_idle_processes=1))
