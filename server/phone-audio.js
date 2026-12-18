// 8 kHz / 16-bit / mono USB telephone audio. No recordings, no external ICE servers.
class TelephoneAudio extends AudioWorkletProcessor {
  constructor() {
    super()
    this.ratio = 8000 / sampleRate
    this.elapsed = 0
    this.sum = 0
    this.tx = new Int16Array(160)
    this.at = 0
    this.ring = new Float32Array(160 * 14)
    this.read = this.write = this.fraction = 0
    this.playing = false
    this.port.onmessage = ({data}) => {
      if (!(data instanceof ArrayBuffer) || data.byteLength!==320) return
      // Bound the queue on a network stall. Never play stale speech seconds later.
      if (this.write - this.read > 160 * 10) this.read = this.write - 160 * 4
      for (const v of new Int16Array(data)) {
        this.ring[this.write++ % this.ring.length] = v / 32768
      }
    }
  }
  process(inputs, outputs) {
    const input = inputs[0]?.[0], channel = outputs[0]?.[0]
    if (!channel) return true
    for (let n=0; n<channel.length; n++) {
      if (input) {
        // Integrate each source sample over the 8000 Hz frame boundary. This also
        // handles fractional device rates such as 44.1 kHz without clock drift.
        const a = Math.min(this.ratio, 1-this.elapsed)
        this.sum += input[n]*a
        this.elapsed += a
        if (this.elapsed >= 1-1e-9) {
          this.tx[this.at++] = Math.round(Math.max(-1, Math.min(1, this.sum))*32767)
          if (this.at === 160) {
            this.port.postMessage(this.tx.buffer,[this.tx.buffer])
            this.tx = new Int16Array(160)
            this.at = 0
          }
          this.elapsed = Math.max(0,this.ratio-a)
          this.sum = this.elapsed * input[n]
        }
      }
      const available = this.write-this.read
      if (!this.playing && available>=160*3) this.playing=true
      if (available<2) {this.playing=false;this.fraction=0}
      if (!this.playing) {channel[n]=0;continue}
      const first=this.ring[this.read%this.ring.length]
      const next=this.ring[(this.read+1)%this.ring.length]
      channel[n]=first+(next-first)*this.fraction
      this.fraction += this.ratio
      if (this.fraction>=1) {this.fraction--;this.read++}
    }
    return true
  }
}
registerProcessor('tata-telephone',TelephoneAudio)
