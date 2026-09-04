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
        llm=anthropic.LLM(model="claude-sonnet-5"),
        tts=inference.TTS(model="inworld/inworld-tts-2", voice="Ashley", language="en"),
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
    # num_idle_processes defaults to the CPU count in production ("start") mode — each pre-warmed
    # process loads its own copy of the VAD/turn-detection models, which is fine on a dev machine
    # but can OOM-crash-loop on a small deployment (e.g. Render's free 512MB tier). Pin to 1.
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint, num_idle_processes=1))
