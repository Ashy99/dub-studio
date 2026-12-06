// Audio is scheduled on one clock. Separate source nodes allow overlapping takes.
export class StudioAudio {
  constructor(video) {
    this.video = video;
    this.buffers = new Map();
    this.sources = [];
    this.project = null;
    this.serial = 0;
    this.context = null;
    this.limit = null;
    this.onLimit = () => {};
    this.video.addEventListener("waiting", () => this.stopSources());
    this.video.addEventListener("playing", () => this.schedule());
    this.video.addEventListener("pause", () => this.stopSources());
    this.video.addEventListener("ended", () => this.onLimit());
  }
  get time() {
    return this.video.currentTime || 0;
  }
  get playing() {
    return !this.video.paused && !this.video.ended;
  }
  setProject(p, url) {
    this.pause();
    this.project = p;
    this.url = url;
    this.buffers.clear();
    this.video.src = url("clip.mp4");
    this.video.muted = true;
    this.video.load();
  }
  getTracks() {
    const p = this.project;
    if (!p) return [];
    if (this.guideOnly) return [{file: "guide.wav", start: 0, end: p.duration, offset: 0, gain: 1}];
    const all = [];
    if (p.guide > 0)
      all.push({
        file: "guide.wav",
        start: 0,
        end: p.duration,
        offset: 0,
        gain: p.guide,
      });
    if (p.separated && p.backing > 0)
      all.push({
        file: "backing.wav",
        start: 0,
        end: p.duration,
        offset: 0,
        gain: p.backing,
      });
    const solo = p.roles.some((r) => r.solo);
    for (const c of p.cues) {
      const r = p.roles.find((r) => r.id === c.role),
        t = c.takes.find((x) => x.file === c.active);
      if (
        r &&
        t &&
        !r.mute &&
        (!solo || r.solo) &&
        r.gain > 0 &&
        c.id !== this.exclude
      )
        all.push({
          file: t.file,
          start: c.start,
          end: c.end,
          offset: t.offset || 0,
          gain: r.gain,
        });
    }
    return all;
  }
  async buffer(file) {
    if (!this.buffers.has(file)) {
      const ctx = this.context,
        url = this.url(file),
        cache = this.buffers;
      const entry = fetch(url)
        .then((r) => {
          if (!r.ok) throw Error("Could not open " + file);
          return r.arrayBuffer();
        })
        .then((b) => ctx.decodeAudioData(b))
        .catch((e) => {
          cache.delete(file);
          throw e;
        });
      cache.set(file, entry);
    }
    return this.buffers.get(file);
  }
  async prime() {
    if (!this.context) this.context = new AudioContext();
    await this.context.resume();
    await Promise.all(
      [...new Set(this.getTracks().map((t) => t.file))].map((x) =>
        this.buffer(x),
      ),
    );
  }
  async play(end = null, guideOnly = false) {
    this.limit = end;
    this.guideOnly = guideOnly;
    const request = ++this.serial;
    await this.prime();
    if (request !== this.serial) return false;
    await this.video.play();
    return true;
  }
  pause() {
    this.serial++;
    this.video.pause();
    this.stopSources();
    this.limit = null;
    this.guideOnly = false;
  }
  stopSources() {
    this.scheduleId = (this.scheduleId || 0) + 1;
    for (const s of this.sources) {
      try {
        s.stop();
        s.disconnect();
      } catch {}
    }
    this.sources = [];
  }
  seek(time) {
    if (!this.project) return;
    this.video.currentTime = Math.max(
      0,
      Math.min(this.project.duration - 0.001, time),
    );
    if (this.playing) this.schedule();
  }
  async schedule() {
    this.stopSources();
    if (!this.context || !this.playing) return;
    const generation = this.scheduleId;
    try {
      const tracks = this.getTracks();
      const buffers = await Promise.all(tracks.map((t) => this.buffer(t.file)));
      if (generation !== this.scheduleId || !this.playing) return;
      const at = this.time,
        base = this.context.currentTime;
      tracks.forEach((t, i) => {
        const end = Math.min(t.end, this.limit ?? Infinity);
        if (end <= at) return;
        const start = Math.max(at, t.start),
          offset = t.offset + start - t.start,
          length = Math.min(end - start, buffers[i].duration - offset);
        if (length <= 0) return;
        const node = this.context.createBufferSource(),
          gain = this.context.createGain();
        node.buffer = buffers[i];
        gain.gain.value = t.gain;
        node.connect(gain).connect(this.context.destination);
        node.start(base + start - at, offset, length);
        this.sources.push(node);
      });
    } catch (e) {
      this.pause();
      this.onError?.(e);
    }
  }
}
