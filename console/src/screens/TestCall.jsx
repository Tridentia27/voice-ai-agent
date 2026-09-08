import { Room, RoomEvent } from "livekit-client";
import { useEffect, useRef, useState } from "react";
import { Phone, PhoneOff } from "lucide-react";
import { api } from "../api";
import { AGENT_LABEL, AGENT_TONE, C } from "../theme";
import { Btn, Card, CardHead, Pill } from "../components/primitives";

export default function TestCall() {
  const [status, setStatus] = useState("disconnected"); // disconnected | connecting | connected
  const [conversationId, setConversationId] = useState(null);
  const [detail, setDetail] = useState(null);
  const roomRef = useRef(null);
  const audioContainerRef = useRef(null);

  useEffect(() => {
    // Deliberately does NOT depend on `status` — a transient LiveKit connection-state flicker
    // shouldn't silently kill polling for a call that's still being recorded. Polling only stops
    // when conversationId itself changes (a new call) or this component unmounts.
    if (!conversationId) return;
    let cancelled = false;
    const load = () => api.getConversation(conversationId).then((d) => !cancelled && setDetail(d)).catch(() => {});
    load();
    const id = setInterval(load, 1500);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [conversationId]);

  // Defensive cleanup: only matters if this component ever actually unmounts (it stays mounted
  // across tab switches by design — see App.jsx — but Vite's hot-reload can still remount it).
  useEffect(() => {
    return () => {
      roomRef.current?.disconnect();
    };
  }, []);

  const connect = async () => {
    if (roomRef.current) {
      // A stale connection from a previous attempt — close it before opening a new one instead
      // of leaking it (this was causing "start call again" to silently fail).
      await roomRef.current.disconnect();
      roomRef.current = null;
    }
    setStatus("connecting");
    setDetail(null);
    try {
      const identity = `console-${Math.floor(Math.random() * 100000)}`;
      const { token, url, room } = await api.getToken(identity);
      setConversationId(room);

      const lkRoom = new Room();
      roomRef.current = lkRoom;

      lkRoom.on(RoomEvent.Disconnected, () => setStatus("disconnected"));
      lkRoom.on(RoomEvent.TrackSubscribed, (track) => {
        if (track.kind === "audio") {
          const el = track.attach();
          audioContainerRef.current?.appendChild(el);
        }
      });

      await lkRoom.connect(url, token);
      await lkRoom.localParticipant.setMicrophoneEnabled(true);
      setStatus("connected");
    } catch (err) {
      console.error(err);
      setStatus("disconnected");
    }
  };

  const disconnect = async () => {
    await roomRef.current?.disconnect();
    roomRef.current = null;
    setStatus("disconnected");
  };

  return (
    <div className="space-y-5">
      <Card>
        <CardHead
          title="Test call"
          sub="Talk to the agent right here — a browser tab is standing in for a real phone call."
        />
        <div className="p-5 flex items-center gap-4">
          {status === "connected" ? (
            <Btn primary tone="amber" icon={PhoneOff} onClick={disconnect}>
              Hang up
            </Btn>
          ) : (
            <Btn primary icon={Phone} onClick={connect} disabled={status === "connecting"}>
              {status === "connecting" ? "Connecting…" : "Start call"}
            </Btn>
          )}
          <span className="text-sm" style={{ color: C.muted }}>
            {status === "connected"
              ? "Connected — talk to the agent"
              : status === "connecting"
                ? "Requesting token and joining the room…"
                : "Not connected"}
          </span>
          {conversationId && (
            <span className="text-xs font-mono ml-auto" style={{ color: C.muted }}>
              {conversationId}
            </span>
          )}
        </div>
        <div ref={audioContainerRef} className="hidden" />
      </Card>

      {detail && (
        <Card>
          <CardHead
            title="Live transcript"
            sub="Updates every 1.5s — including which agent is currently handling the call."
          />
          <div className="px-5 py-4 space-y-3 max-h-[420px] overflow-y-auto">
            {detail.turns.length === 0 && (
              <div className="text-sm" style={{ color: C.muted }}>
                Say something once connected — the transcript appears here.
              </div>
            )}
            {detail.turns.map((t) => (
              <div key={t.id} className={t.speaker === "agent" ? "flex justify-start" : "flex justify-end"}>
                <div
                  className="max-w-[85%] rounded-xl px-3.5 py-2.5 text-sm whitespace-pre-line"
                  style={{ background: t.speaker === "agent" ? C.mint : C.mintPale, border: `1px solid ${C.line}`, color: C.text }}
                >
                  <div className="text-xs font-semibold mb-1" style={{ color: t.speaker === "agent" ? C.teal : C.muted }}>
                    {t.speaker === "agent" ? (
                      <Pill tone={AGENT_TONE[t.agent] || "neutral"}>{AGENT_LABEL[t.agent] || t.agent}</Pill>
                    ) : (
                      "Caller (you)"
                    )}
                  </div>
                  {t.text}
                </div>
              </div>
            ))}
          </div>
          {detail.outcome && (
            <div className="px-5 py-3 text-sm" style={{ borderTop: `1px solid ${C.line}`, color: C.muted }}>
              Call ended — outcome: <strong style={{ color: C.text }}>{detail.outcome}</strong>. Full detail and
              action trail are in the Inbox.
            </div>
          )}
        </Card>
      )}
    </div>
  );
}
