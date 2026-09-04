import logging

from dotenv import load_dotenv
from livekit.agents import Agent, AgentSession, JobContext, WorkerOptions, cli, inference
from livekit.plugins import anthropic, silero

load_dotenv()
logger = logging.getLogger("voice-agent")


class Assistant(Agent):
    def __init__(self) -> None:
        super().__init__(
            instructions=(
                "You are a friendly, helpful voice assistant. Keep responses short and "
                "conversational since they will be spoken aloud. Avoid lists, markdown, "
                "or anything that only makes sense in written form."
            )
        )


async def entrypoint(ctx: JobContext):
    await ctx.connect()

    session = AgentSession(
        vad=silero.VAD.load(),
        # STT/TTS run through LiveKit Inference: billed via LiveKit Cloud, no separate
        # provider account/API key needed.
        stt=inference.STT(model="deepgram/nova-3", language="en"),
        llm=anthropic.LLM(model="claude-sonnet-4-5"),
        tts=inference.TTS(model="inworld/inworld-tts-2", voice="Ashley", language="en"),
    )

    await session.start(agent=Assistant(), room=ctx.room)
    await session.generate_reply(instructions="Greet the user briefly and ask how you can help.")


if __name__ == "__main__":
    cli.run_app(WorkerOptions(entrypoint_fnc=entrypoint))
