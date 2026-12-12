// Local monitoring keeps note attacks independent of the network and AI buffer.
export class LiveKeys {
  private audio = new AudioContext({ latencyHint: "interactive" });
  private output = this.audio.createGain();
  private voices = new Map<string, () => void>();
  private tone = this.audio.createPeriodicWave(
    new Float32Array(7),
    new Float32Array([0, 1, 0.38, 0.17, 0.09, 0.04, 0.02]),
  );

  constructor(volume: number) {
    this.output.gain.value = volume;
    const limiter = this.audio.createDynamicsCompressor();
    limiter.threshold.value = -10;
    limiter.ratio.value = 8;
    this.output.connect(limiter).connect(this.audio.destination);
  }

  setVolume(volume: number) {
    this.output.gain.setTargetAtTime(volume, this.audio.currentTime, 0.012);
  }

  press(id: string, pitch: number, velocity: number) {
    this.release(id);
    const ctx = this.audio;
    if (ctx.state === "suspended") void ctx.resume();
    const start = ctx.currentTime;
    const tone = ctx.createOscillator();
    tone.setPeriodicWave(this.tone);
    tone.frequency.value = 440 * 2 ** ((pitch - 69) / 12);
    const envelope = ctx.createGain();
    const peak = 0.31 * Math.sqrt(velocity / 127);
    envelope.gain.setValueAtTime(0, start);
    envelope.gain.linearRampToValueAtTime(peak, start + 0.005);
    envelope.gain.setTargetAtTime(peak * 0.32, start + 0.005, 0.22);
    const release = ctx.createGain();
    tone.connect(envelope).connect(release).connect(this.output);
    tone.start(start);
    this.voices.set(id, () => {
      // Keep very short taps audible, including the first tap while resuming.
      const end = Math.max(start + 0.055, ctx.currentTime);
      release.gain.setTargetAtTime(0, end, 0.065);
      tone.stop(end + 0.45);
    });
  }

  release(id: string) {
    this.voices.get(id)?.();
    this.voices.delete(id);
  }

  silence() {
    for (const id of this.voices.keys()) this.release(id);
  }

  close() {
    this.silence();
    void this.audio.close();
  }
}
