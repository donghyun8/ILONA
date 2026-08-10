// Canonical source served by orin_runtime.py; independent of replaceable Vue dist.
class IlonaPcmStreamProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.reset();
    this.port.onmessage = (event) => this.handleMessage(event.data || {});
  }

  reset() {
    this.streamId = null;
    this.queue = [];
    this.offset = 0;
    this.queuedSamples = 0;
    this.targetSamples = 0;
    this.started = false;
    this.ended = false;
    this.endReported = false;
    this.underrunning = false;
    this.underrunCount = 0;
  }

  handleMessage(message) {
    if (message.type === "start") {
      this.reset();
      this.streamId = message.streamId;
      this.targetSamples = Math.max(1, Number(message.targetSamples) || 1);
      return;
    }
    if (message.streamId !== this.streamId) return;
    if (message.type === "chunk" && message.samples) {
      const samples = new Float32Array(message.samples);
      if (samples.length) {
        this.queue.push(samples);
        this.queuedSamples += samples.length;
        this.underrunning = false;
        this.maybeStart();
      }
    } else if (message.type === "end") {
      this.ended = true;
      this.maybeStart(true);
    } else if (message.type === "cancel") {
      this.reset();
    }
  }

  maybeStart(force = false) {
    if (
      !this.started &&
      this.streamId &&
      (this.queuedSamples >= this.targetSamples || (force && this.queuedSamples > 0))
    ) {
      this.started = true;
      const payload = {
        streamId: this.streamId,
        queuedSamples: this.queuedSamples,
      };
      this.port.postMessage({ type: "buffer_ready", ...payload });
      this.port.postMessage({ type: "play_started", ...payload });
    }
  }

  process(_inputs, outputs) {
    const output = outputs[0] && outputs[0][0];
    if (!output) return true;
    output.fill(0);
    if (!this.started) return true;

    let written = 0;
    while (written < output.length && this.queue.length) {
      const head = this.queue[0];
      const available = head.length - this.offset;
      const count = Math.min(available, output.length - written);
      output.set(head.subarray(this.offset, this.offset + count), written);
      written += count;
      this.offset += count;
      this.queuedSamples -= count;
      if (this.offset >= head.length) {
        this.queue.shift();
        this.offset = 0;
      }
    }

    if (written < output.length) {
      if (this.ended && this.queuedSamples === 0) {
        if (!this.endReported) {
          this.endReported = true;
          this.port.postMessage({
            type: "ended",
            streamId: this.streamId,
            underrunCount: this.underrunCount,
          });
        }
        this.started = false;
      } else if (!this.underrunning) {
        this.underrunning = true;
        this.underrunCount += 1;
        this.port.postMessage({
          type: "underrun",
          streamId: this.streamId,
          underrunCount: this.underrunCount,
          queuedSamples: this.queuedSamples,
        });
      }
    }
    return true;
  }
}

registerProcessor("ilona-pcm-stream-player", IlonaPcmStreamProcessor);
