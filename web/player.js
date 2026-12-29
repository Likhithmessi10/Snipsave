/** One small interface over the YouTube embed and a plain <video>. */
let apiReady;
function youtubeApi() {
  apiReady ??= new Promise((resolve, reject) => {
    window.onYouTubeIframeAPIReady = () => resolve(window.YT);
    const script = document.createElement('script');
    script.src = 'https://www.youtube.com/iframe_api';
    script.onerror = () => { apiReady = null; reject(new Error('YouTube player blocked')); };
    document.head.append(script);
  });
  return apiReady;
}

export class Player {
  constructor(box) { this.box = box; this.generation = 0; this.stopAt = null; }

  clear() {
    this.generation++;
    this.stopAt = null;
    this.video?.pause();
    try { this.yt?.destroy(); } catch { /* already gone */ }
    this.video = this.yt = null;
    this.box.className = '';
    this.box.replaceChildren();
  }

  showImage(src, alt) {
    this.clear();
    const image = new Image();
    image.src = src; image.alt = alt;
    this.box.append(image);
  }

  showNode(node) { this.clear(); this.box.className = 'card'; this.box.append(node); }

  showVideo(src, poster) {
    this.clear();
    const video = document.createElement('video');
    Object.assign(video, { src, controls: true, playsInline: true, preload: 'metadata' });
    if (poster) video.poster = poster;
    this.video = video;
    this.box.append(video);
  }

  async showYouTube(videoId, start, fallback) {
    this.clear();
    const mine = this.generation;
    const mount = document.createElement('div');
    this.box.append(mount);
    try {
      const YT = await youtubeApi();
      if (mine !== this.generation) return;
      const player = new YT.Player(mount, {
        videoId, host: 'https://www.youtube-nocookie.com',
        playerVars: { playsinline: 1, rel: 0, start: Math.floor(start) || undefined },
        events: { onReady: () => { if (mine === this.generation) this.yt = player; } },
      });
    } catch {
      if (mine === this.generation && fallback) this.showImage(fallback, '');
    }
  }

  get ready() { return Boolean(this.video || this.yt); }
  get time() { return this.video ? this.video.currentTime : this.yt?.getCurrentTime?.() ?? null; }

  seek(seconds) {
    if (this.video) this.video.currentTime = seconds;
    else this.yt?.seekTo(seconds, true);
  }

  playRange(start, end) {
    this.seek(start);
    this.stopAt = end;
    if (this.video) this.video.play().catch(() => {}); else this.yt?.playVideo();
  }

  /** Called on a timer: stops at the end of a previewed clip. */
  tick() {
    const now = this.time;
    if (this.stopAt !== null && now !== null && now >= this.stopAt) {
      this.stopAt = null;
      if (this.video) this.video.pause(); else this.yt?.pauseVideo();
    }
    return now;
  }
}
