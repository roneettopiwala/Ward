/**
 * A voice call with a persona: the browser side of the API's call WebSocket
 * (api/services/call.py). Captures the mic (with the browser's echo
 * cancellation), sends it as 16 kHz 16-bit mono PCM, plays the persona's
 * 24 kHz PCM replies as they stream in, and stops playback the moment the
 * caller talks over the persona.
 */

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
const MIC_RATE = 16000;
const SPEECH_RATE = 24000;
/** Mic audio is sent in chunks of this many samples (100 ms). */
const CHUNK = MIC_RATE / 10;

export type CallStatus = "connecting" | "listening" | "thinking" | "speaking" | "ended";

export type CallEvents = {
  onStatus: (status: CallStatus) => void;
  /** Live caption of what the caller is saying; "" clears it. */
  onPartial: (text: string) => void;
  onTurn: (turn: { speaker: "you" | "persona"; text: string }) => void;
  /** The persona was cut off mid-reply. */
  onInterrupted: () => void;
  onReady: (info: { voice: string; maxSeconds: number }) => void;
  onError: (message: string) => void;
  onEnded: (reason: string) => void;
};

// Runs on the audio thread: downsamples the mic to 16 kHz and posts Int16 chunks.
const WORKLET = `
class Mic extends AudioWorkletProcessor {
  constructor(options) {
    super();
    this.ratio = sampleRate / ${MIC_RATE};
    this.chunk = new Int16Array(${CHUNK});
    this.filled = 0;
    this.pos = 0;
  }
  process(inputs) {
    const input = inputs[0][0];
    if (!input) return true;
    for (; this.pos < input.length; this.pos += this.ratio) {
      const s = Math.max(-1, Math.min(1, input[Math.floor(this.pos)]));
      this.chunk[this.filled++] = s < 0 ? s * 0x8000 : s * 0x7fff;
      if (this.filled === this.chunk.length) {
        this.port.postMessage(this.chunk.buffer, [this.chunk.buffer]);
        this.chunk = new Int16Array(${CHUNK});
        this.filled = 0;
      }
    }
    this.pos -= input.length;
    return true;
  }
}
registerProcessor("ward-mic", Mic);
`;

export function voiceCallSupported(): boolean {
  return typeof window !== "undefined" && !!navigator.mediaDevices?.getUserMedia && "AudioWorkletNode" in window;
}

export class VoiceCall {
  private ws: WebSocket | null = null;
  private ctx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private playing: AudioBufferSourceNode[] = [];
  private playAt = 0;
  private finished = false;
  muted = false;

  constructor(
    private proposalId: string,
    private personaId: string,
    private on: CallEvents,
  ) {}

  /** Ask for the mic and connect. Rejects if the mic is refused. */
  async start(): Promise<void> {
    this.on.onStatus("connecting");
    // Made while the click still counts as a user gesture, so playback is allowed.
    this.ctx = new AudioContext();
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      });
    } catch (e) {
      void this.ctx.close();
      this.finished = true;
      throw e;
    }
    await this.ctx.resume();
    const url = URL.createObjectURL(new Blob([WORKLET], { type: "text/javascript" }));
    await this.ctx.audioWorklet.addModule(url);
    URL.revokeObjectURL(url);
    const mic = new AudioWorkletNode(this.ctx, "ward-mic");
    this.ctx.createMediaStreamSource(this.stream).connect(mic);
    // The worklet outputs silence; connecting it keeps the audio graph pulling it.
    mic.connect(this.ctx.destination);

    const ws = new WebSocket(
      `${API_URL.replace(/^http/, "ws")}/proposals/${this.proposalId}/personas/${this.personaId}/voice`,
    );
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    mic.port.onmessage = (e: MessageEvent<ArrayBuffer>) => {
      if (!this.muted && ws.readyState === WebSocket.OPEN) ws.send(e.data);
    };
    ws.onmessage = (e) => (typeof e.data === "string" ? this.event(JSON.parse(e.data)) : this.play(e.data));
    ws.onclose = () => this.finish("disconnected");
    ws.onerror = () => this.on.onError("Couldn't reach the voice service.");
  }

  /** Hang up. */
  end(): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ type: "end" }));
    this.finish("hung up");
  }

  private event(e: { type: string; [k: string]: unknown }): void {
    const text = typeof e.text === "string" ? e.text : "";
    switch (e.type) {
      case "ready":
        this.on.onReady({ voice: String(e.voice), maxSeconds: Number(e.max_seconds) });
        this.on.onStatus("listening");
        break;
      case "partial":
        this.on.onPartial(text);
        break;
      case "heard":
        this.on.onPartial("");
        this.on.onTurn({ speaker: "you", text });
        break;
      case "thinking":
        this.on.onStatus("thinking");
        break;
      case "reply":
        this.on.onTurn({ speaker: "persona", text });
        this.on.onStatus("speaking");
        break;
      case "reply_done":
        this.on.onStatus("listening");
        break;
      case "interrupted":
        this.stopPlayback();
        this.on.onInterrupted();
        this.on.onStatus("listening");
        break;
      case "error":
        this.on.onError(String(e.message));
        break;
      case "ended":
        this.finish(String(e.reason));
        break;
    }
  }

  /** Queue a chunk of the persona's speech right after the previous one. */
  private play(data: ArrayBuffer): void {
    const ctx = this.ctx;
    if (!ctx || this.finished) return;
    const pcm = new Int16Array(data);
    const buffer = ctx.createBuffer(1, pcm.length, SPEECH_RATE);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) channel[i] = pcm[i] / 0x8000;
    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(ctx.destination);
    this.playAt = Math.max(this.playAt, ctx.currentTime + 0.05);
    source.start(this.playAt);
    this.playAt += buffer.duration;
    this.playing.push(source);
    source.onended = () => {
      this.playing = this.playing.filter((s) => s !== source);
    };
  }

  private stopPlayback(): void {
    for (const s of this.playing) {
      try {
        s.stop();
      } catch {
        // Already stopped.
      }
    }
    this.playing = [];
    this.playAt = 0;
  }

  private finish(reason: string): void {
    if (this.finished) return;
    this.finished = true;
    this.stopPlayback();
    this.stream?.getTracks().forEach((t) => t.stop());
    void this.ctx?.close();
    if (this.ws && this.ws.readyState <= WebSocket.OPEN) this.ws.close();
    this.on.onStatus("ended");
    this.on.onEnded(reason);
  }
}
