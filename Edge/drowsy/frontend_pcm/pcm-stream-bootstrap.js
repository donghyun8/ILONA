// Canonical source served by orin_runtime.py; independent of replaceable Vue dist.
const state = {
  enabled: null,
  socket: null,
  context: null,
  node: null,
  audioMode: null,
  fallbackSource: null,
  lastError: null,
  active: null,
  expectedSequence: 0,
  reconnectTimer: null,
  underrunCount: 0,
};

window.__ilonaPcmStream = state;

function nowMs() {
  return performance.now();
}

function send(type, extra = {}) {
  if (!state.socket || state.socket.readyState !== WebSocket.OPEN || !state.active) {
    return;
  }
  state.socket.send(
    JSON.stringify({
      type,
      stream_id: state.active.stream_id,
      event_id: state.active.event_id,
      trace_id: state.active.trace_id,
      kind: state.active.kind || "voice_reply",
      ...extra,
    }),
  );
}

// The microphone is closed while a reply plays (capture_stream leaves LISTEN at
// hard_endpoint), so anything said over the voice is dropped. This earcon marks
// the moment the turn comes back to the driver. Synthesised locally: routing a
// beep through the reply queue would add its own 200-300ms ACK round trip.
// Held back pending a decision: flip `enabled` to true to switch it on. The
// tone values below were tuned but never road-tested.
const LISTEN_CUE = {
  enabled: false,
  startHz: 1046.5, // C6
  endHz: 1568.0, // G6
  durationSec: 0.11,
  peakGain: 0.06, // quiet enough to sit under road noise without startling
  fadeSec: 0.02,
};

function playListenCue() {
  if (!LISTEN_CUE.enabled) return;
  const context = state.context;
  if (!context || context.state !== "running") return;
  try {
    const startAt = context.currentTime + 0.01;
    const endAt = startAt + LISTEN_CUE.durationSec;
    const oscillator = context.createOscillator();
    const gain = context.createGain();

    oscillator.type = "sine";
    oscillator.frequency.setValueAtTime(LISTEN_CUE.startHz, startAt);
    oscillator.frequency.linearRampToValueAtTime(LISTEN_CUE.endHz, endAt);

    // Ramped envelope; a bare start/stop clicks on most mobile outputs.
    gain.gain.setValueAtTime(0, startAt);
    gain.gain.linearRampToValueAtTime(
      LISTEN_CUE.peakGain,
      startAt + LISTEN_CUE.fadeSec,
    );
    gain.gain.setValueAtTime(LISTEN_CUE.peakGain, endAt - LISTEN_CUE.fadeSec);
    gain.gain.linearRampToValueAtTime(0, endAt);

    oscillator.connect(gain);
    gain.connect(context.destination);
    oscillator.start(startAt);
    oscillator.stop(endAt);
    oscillator.onended = () => {
      try {
        oscillator.disconnect();
        gain.disconnect();
      } catch (_error) {
        // Already torn down with the context.
      }
    };
  } catch (_error) {
    // A missing cue must never break reply playback.
  }
}

async function ensureAudio() {
  if (!state.context) {
    const AudioContextClass = window.AudioContext || window.webkitAudioContext;
    if (!AudioContextClass) throw new Error("AudioContext is unavailable");
    state.context = new AudioContextClass({ sampleRate: 32000 });
    try {
      if (!state.context.audioWorklet || !window.AudioWorkletNode) {
        throw new Error("AudioWorklet is unavailable in this browser context");
      }
      await state.context.audioWorklet.addModule(
        "/pcm-player-worklet.js?v=20260731-pcm-stream-v2",
      );
      state.node = new AudioWorkletNode(
        state.context,
        "ilona-pcm-stream-player",
        { numberOfInputs: 0, numberOfOutputs: 1, outputChannelCount: [1] },
      );
      state.node.connect(state.context.destination);
      state.node.port.onmessage = handleWorkletMessage;
      state.audioMode = "worklet_stream";
    } catch (error) {
      // AudioWorklet is unavailable on many mobile browsers over plain HTTP.
      // Keep the conversation usable by buffering PCM until reply_end and
      // playing it with AudioBufferSourceNode.
      state.node = null;
      state.audioMode = "buffered_pcm_fallback";
      state.lastError = `audio_worklet_unavailable:${error?.message || error}`;
      console.warn("ILONA PCM buffered fallback enabled", error);
    }
  }
  if (state.context.state === "suspended") {
    await state.context.resume();
  }
}

function resamplePcm16(pcmBuffer, sourceRate, targetRate) {
  const input = new Int16Array(pcmBuffer);
  if (sourceRate === targetRate) {
    const output = new Float32Array(input.length);
    for (let i = 0; i < input.length; i += 1) output[i] = input[i] / 32768;
    return output;
  }
  const ratio = sourceRate / targetRate;
  const length = Math.max(1, Math.floor(input.length / ratio));
  const output = new Float32Array(length);
  for (let i = 0; i < length; i += 1) {
    const position = i * ratio;
    const left = Math.floor(position);
    const right = Math.min(left + 1, input.length - 1);
    const fraction = position - left;
    output[i] =
      (input[left] * (1 - fraction) + input[right] * fraction) / 32768;
  }
  return output;
}

function stopActive(reason, notify = true) {
  if (!state.active) return;
  const previous = state.active;
  state.node?.port.postMessage({
    type: "cancel",
    streamId: previous.stream_id,
  });
  if (state.fallbackSource) {
    state.fallbackSource.onended = null;
    try {
      state.fallbackSource.stop();
    } catch (_error) {
      // Source may already have ended.
    }
    state.fallbackSource = null;
  }
  if (notify) {
    send("pcm_stream_ended", {
      interrupted: true,
      reason,
      underrun_count: state.underrunCount,
    });
  }
  state.active = null;
  state.expectedSequence = 0;
  state.underrunCount = 0;
}

async function startStream(message) {
  if (state.active) stopActive("superseded_by_new_stream");
  state.active = {
    ...message,
    receivedAtMs: nowMs(),
    firstChunkAtMs: null,
    bufferReadyAtMs: null,
    initializing: true,
    pendingBuffers: [],
    pendingBytes: 0,
    endPending: false,
    fallbackSamples: [],
    fallbackSampleCount: 0,
  };
  const streamId = message.stream_id;
  state.expectedSequence = 0;
  state.underrunCount = 0;
  try {
    await ensureAudio();
  } catch (error) {
    send("pcm_stream_ended", {
      interrupted: true,
      reason: `audio_context_failed:${error?.message || error}`,
    });
    state.active = null;
    return;
  }
  if (!state.active || state.active.stream_id !== streamId) return;
  const initialBufferMs = Number(message.initial_buffer_ms || 150);
  const targetSamples = Math.max(
    1,
    Math.round((state.context.sampleRate * initialBufferMs) / 1000),
  );
  if (state.audioMode === "worklet_stream") {
    state.node.port.postMessage({
      type: "start",
      streamId: message.stream_id,
      targetSamples,
    });
  }
  const pendingBuffers = state.active.pendingBuffers;
  state.active.initializing = false;
  state.active.pendingBuffers = [];
  state.active.pendingBytes = 0;
  for (const buffer of pendingBuffers) processBinary(buffer);
  if (
    state.active?.stream_id === streamId &&
    state.active.endPending &&
    state.audioMode === "worklet_stream"
  ) {
    state.node.port.postMessage({ type: "end", streamId });
  } else if (
    state.active?.stream_id === streamId &&
    state.active.endPending
  ) {
    playBufferedFallback(streamId);
  }
}

function handleBinary(buffer) {
  if (!state.active || !(buffer instanceof ArrayBuffer) || buffer.byteLength < 8) {
    return;
  }
  if (state.active.initializing) {
    state.active.pendingBytes += buffer.byteLength;
    if (state.active.pendingBytes > 4 * 1024 * 1024) {
      stopActive("audio_initialization_buffer_overflow");
      return;
    }
    state.active.pendingBuffers.push(buffer);
    return;
  }
  processBinary(buffer);
}

function processBinary(buffer) {
  if (!state.active || !(buffer instanceof ArrayBuffer) || buffer.byteLength < 8) {
    return;
  }
  const header = new Uint8Array(buffer, 0, 4);
  if (
    header[0] !== 73 ||
    header[1] !== 80 ||
    header[2] !== 67 ||
    header[3] !== 49
  ) {
    stopActive("invalid_binary_magic");
    return;
  }
  const sequence = new DataView(buffer).getUint32(4, false);
  if (sequence !== state.expectedSequence) {
    stopActive(
      `chunk_sequence_mismatch:${state.expectedSequence}:${sequence}`,
    );
    return;
  }
  state.expectedSequence += 1;
  if (state.active.firstChunkAtMs === null) {
    state.active.firstChunkAtMs = nowMs();
    send("pcm_stream_received");
  }
  const pcm = buffer.slice(8);
  if (pcm.byteLength === 0 || pcm.byteLength % 2 !== 0) {
    stopActive("invalid_pcm_chunk");
    return;
  }
  const samples = resamplePcm16(
    pcm,
    Number(state.active.sample_rate),
    state.context.sampleRate,
  );
  if (state.audioMode === "worklet_stream") {
    state.node.port.postMessage(
      {
        type: "chunk",
        streamId: state.active.stream_id,
        samples: samples.buffer,
      },
      [samples.buffer],
    );
  } else {
    state.active.fallbackSamples.push(samples);
    state.active.fallbackSampleCount += samples.length;
    if (state.active.fallbackSampleCount > state.context.sampleRate * 120) {
      stopActive("buffered_pcm_fallback_overflow");
    }
  }
}

function playBufferedFallback(streamId) {
  if (
    !state.active ||
    state.active.stream_id !== streamId ||
    state.audioMode !== "buffered_pcm_fallback"
  ) {
    return;
  }
  const sampleCount = state.active.fallbackSampleCount;
  if (sampleCount <= 0) {
    stopActive("empty_pcm_reply");
    return;
  }
  const channel = new Float32Array(sampleCount);
  let offset = 0;
  for (const samples of state.active.fallbackSamples) {
    channel.set(samples, offset);
    offset += samples.length;
  }
  state.active.fallbackSamples = [];
  const audioBuffer = state.context.createBuffer(
    1,
    sampleCount,
    state.context.sampleRate,
  );
  audioBuffer.copyToChannel(channel, 0);
  const readyAtMs = nowMs();
  state.active.bufferReadyAtMs = readyAtMs;
  send("pcm_stream_buffer_ready", {
    buffered_ms: (sampleCount * 1000) / state.context.sampleRate,
    buffer_fill_ms: readyAtMs - state.active.firstChunkAtMs,
    playback_mode: state.audioMode,
    fallback_reason: state.lastError,
  });
  const source = state.context.createBufferSource();
  source.buffer = audioBuffer;
  source.connect(state.context.destination);
  state.fallbackSource = source;
  source.onended = () => {
    if (!state.active || state.active.stream_id !== streamId) return;
    send("pcm_stream_ended", {
      interrupted: false,
      underrun_count: 0,
      playback_mode: state.audioMode,
    });
    state.active = null;
    state.expectedSequence = 0;
    state.fallbackSource = null;
    playListenCue();
  };
  source.start();
  const playedAtMs = nowMs();
  send("pcm_stream_play_started", {
    buffered_ms: (sampleCount * 1000) / state.context.sampleRate,
    buffer_fill_ms: playedAtMs - state.active.firstChunkAtMs,
    first_chunk_to_play_ms: playedAtMs - state.active.firstChunkAtMs,
    playback_mode: state.audioMode,
    fallback_reason: state.lastError,
  });
}

function handleWorkletMessage(event) {
  const message = event.data || {};
  if (!state.active || message.streamId !== state.active.stream_id) return;
  if (message.type === "buffer_ready") {
    state.active.bufferReadyAtMs = nowMs();
    send("pcm_stream_buffer_ready", {
      buffered_ms:
        (Number(message.queuedSamples) * 1000) / state.context.sampleRate,
      buffer_fill_ms:
        state.active.bufferReadyAtMs - state.active.firstChunkAtMs,
    });
  } else if (message.type === "play_started") {
    const playedAtMs = nowMs();
    send("pcm_stream_play_started", {
      buffered_ms:
        (Number(message.queuedSamples) * 1000) / state.context.sampleRate,
      buffer_fill_ms: playedAtMs - state.active.firstChunkAtMs,
      first_chunk_to_play_ms: playedAtMs - state.active.firstChunkAtMs,
    });
  } else if (message.type === "underrun") {
    state.underrunCount = Number(message.underrunCount || 0);
    send("pcm_stream_underrun", {
      underrun_count: state.underrunCount,
      queued_samples: Number(message.queuedSamples || 0),
    });
  } else if (message.type === "ended") {
    send("pcm_stream_ended", {
      interrupted: false,
      underrun_count: Number(message.underrunCount || 0),
    });
    state.active = null;
    state.expectedSequence = 0;
    // Orin opens the forced LISTEN window on this ACK, so the cue and the
    // reopened microphone line up. Interrupted playback goes through
    // stopActive() instead and stays silent — no turn is handed over.
    playListenCue();
  }
}

function handleControl(message) {
  if (message.type === "pcm_audio_ready") {
    state.enabled = Boolean(message.enabled);
    if (!state.enabled) state.socket?.close(1000, "pcm disabled");
    return;
  }
  if (message.type === "pcm_stream_start") {
    startStream(message);
  } else if (message.type === "pcm_stream_end") {
    if (state.active?.stream_id === message.stream_id) {
      if (state.active.initializing) {
        state.active.endPending = true;
      } else if (state.audioMode === "buffered_pcm_fallback") {
        playBufferedFallback(message.stream_id);
      } else {
        state.node?.port.postMessage({
          type: "end",
          streamId: message.stream_id,
        });
      }
    }
  } else if (message.type === "pcm_stream_cancel") {
    if (state.active?.stream_id === message.stream_id) {
      stopActive(message.reason || "server_cancelled");
    }
  }
}

function connect() {
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${scheme}://${location.host}/ws/audio-stream`);
  socket.binaryType = "arraybuffer";
  state.socket = socket;
  socket.onmessage = (event) => {
    if (typeof event.data === "string") {
      try {
        handleControl(JSON.parse(event.data));
      } catch (_error) {
        // Ignore malformed observation messages; audio integrity is checked separately.
      }
    } else {
      handleBinary(event.data);
    }
  };
  socket.onclose = () => {
    stopActive("audio_stream_socket_closed", false);
    state.socket = null;
    if (state.enabled !== false) {
      clearTimeout(state.reconnectTimer);
      state.reconnectTimer = setTimeout(connect, 1000);
    }
  };
}

for (const eventName of ["pointerdown", "touchstart", "keydown"]) {
  window.addEventListener(
    eventName,
    () => {
      ensureAudio().catch(() => {});
    },
    { passive: true, once: true },
  );
}

connect();
