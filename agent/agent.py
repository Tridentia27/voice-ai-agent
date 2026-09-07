import logging

from dotenv import load_dotenv
from livekit.agents import AgentSession, ChatMessage, JobContext, WorkerOptions, cli, inference
from livekit.plugins import anthropic, silero

import store
from dental_agent import FrontDeskAgent, SharedState

load_dotenv()
logger = logging.getLogger("voice-agent")

store.init_db()


async def entrypoint(ctx: JobContext):
    await ctx.connect()
    # The room name (server-generated, unique per call, known to the browser) is used as the
    # conversation id so the console UI can correlate "the call I just started" with its record.
    conversation_id = ctx.room.name
    store.create_conversation(conversation_id, channel="voice")
    shared = SharedState(conversation_id)

    session = AgentSession(
        vad=silero.VAD.load(),
        # STT/TTS run through LiveKit Inference: billed via LiveKit Cloud, no separate
        # provider account/API key needed.
        stt=inference.STT(model="deepgram/nova-3", language="en"),
        # Haiku over Sonnet here: faster time-to-first-token is worth the capability tradeoff for
        # the live conversational path. turn_detection isn't set explicitly — AgentSession
        # auto-selects the installed turn-detector plugin (predicts end-of-turn from meaning +
        # acoustics, not just silence duration) over plain VAD when it's available.
        llm=anthropic.LLM(model="claude-haiku-4-5-20251001"),
        tts=inference.TTS(model="inworld/inworld-tts-2", voice="Ashley", language="en"),
        # Barge-in (interruption) is on by default; made explicit here rather than left implicit.
        # Tuned down from the 0.5s defaults for snappier turn-taking — safe to do now that the
        # turn-detector (not a fixed silence delay) is doing the semantic heavy lifting.
        allow_interruptions=True,
        min_interruption_duration=0.4,
        min_endpointing_delay=0.4,
    )

    @session.on("conversation_item_added")
    def _on_item(event):
        if not isinstance(event.item, ChatMessage) or event.item.role not in ("user", "assistant"):
            return
        speaker = "caller" if event.item.role == "user" else "agent"
        store.add_turn(conversation_id, speaker, event.item.text_content or "", shared.current_agent)

    await session.start(agent=FrontDeskAgent(shared), room=ctx.room)
    await session.generate_reply(instructions="Greet the caller briefly and ask how you can help.")

    async def _on_shutdown():
        if store.conversation_outcome(conversation_id) is None:
            store.end_conversation(conversation_id, "abandoned", "Caller disconnected before the call ended.")

    ctx.add_shutdown_callback(_on_shutdown)


if __name__ == "__main__":
    # Render is now on the Standard plan (2GB RAM), so there's no need to pay the cold-start
    # latency tax on every call (num_idle_processes=0) — pre-warm one process instead.
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint, num_idle_processes=1))
