/** Draws a post as an image. For videos it leaves a transparent window the server fills. */
const FONT = 'system-ui,-apple-system,"Segoe UI",Roboto,"Noto Sans",sans-serif';
const even = n => 2 * Math.round(n / 2);

const load = src => new Promise(resolve => {
  const image = new Image();
  image.onload = () => resolve(image);
  image.onerror = () => resolve(null);
  image.src = src;
});

export function wrap(measure, text, max) {
  const lines = [];
  const split = 'Segmenter' in Intl
    ? s => [...new Intl.Segmenter(undefined, { granularity: 'word' }).segment(s)].map(p => p.segment)
    : s => s.split(/(\s+)/);
  for (const paragraph of text.split('\n')) {
    let line = '';
    for (const word of split(paragraph)) {
      if (measure(line + word) <= max) { line += word; continue; }
      if (line.trim()) lines.push(line.trimEnd());
      line = word.trimStart();
      while (line && measure(line) > max) { // one word wider than the card
        const letters = [...line];
        let n = letters.length;
        while (n > 1 && measure(letters.slice(0, n).join('')) > max) n--;
        lines.push(letters.slice(0, n).join(''));
        line = letters.slice(n).join('');
      }
    }
    lines.push(line.trimEnd());
  }
  return lines;
}

const compact = n => new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(n);

/** media: null | {type:'image', srcs:[...]} | {type:'video', width, height, poster} */
export async function drawCard(tweet, avatarSrc, media, { dark = false, forVideo = false, scale = 1 } = {}) {
  const ink = dark ? '#f2f3f5' : '#0f1419', soft = dark ? '#8b98a5' : '#536471', bg = dark ? '#000' : '#fff';
  const W = 1080, pad = 48, inner = W - pad * 2;
  const canvas = document.createElement('canvas');
  const c = canvas.getContext('2d');
  const textFont = `400 ${tweet.text.length > 280 ? 34 : 42}px ${FONT}`, leading = tweet.text.length > 280 ? 48 : 58;
  c.font = textFont;
  const lines = tweet.text.trim() ? wrap(s => c.measureText(s).width, tweet.text.trim(), inner) : [];

  const [avatar, ...pictures] = await Promise.all(
    [avatarSrc ? load(avatarSrc) : null, ...(media?.type === 'image' ? media.srcs.map(load) : [])]);
  const poster = media?.type === 'video' && !forVideo && media.poster ? await load(media.poster) : null;

  const boxes = [];
  let y = pad + 96 + 28 + lines.length * leading + (lines.length ? 24 : 0);
  if (media?.type === 'video') {
    const ratio = (media.width || 16) / (media.height || 9);
    let w = inner, h = w / ratio;
    if (h > 1200) { h = 1200; w = h * ratio; }
    boxes.push({ x: (W - w) / 2, y, w, h });
    y += h + 28;
  } else {
    const shown = pictures.filter(Boolean);
    if (shown.length === 1) {
      const h = Math.min(inner * shown[0].height / shown[0].width, 1600);
      const w = Math.min(inner, h * shown[0].width / shown[0].height);
      boxes.push({ x: (W - w) / 2, y, w, h, image: shown[0] });
      y += h + 28;
    } else if (shown.length) {
      const cell = (inner - 12) / 2;
      shown.forEach((image, i) => {
        const wide = shown.length % 2 && i === shown.length - 1;
        boxes.push({ x: pad + (i % 2) * (cell + 12), y: y + Math.floor(i / 2) * (cell + 12), w: wide ? inner : cell, h: cell, image });
      });
      y += Math.ceil(shown.length / 2) * (cell + 12) + 16;
    }
  }
  const stats = [[tweet.replies, 'replies'], [tweet.retweets, 'reposts'], [tweet.likes, 'likes'], [tweet.views, 'views']]
    .filter(([n]) => n).map(([n, label]) => `${compact(n)} ${label}`).join('   ');
  const date = tweet.timestamp ? new Date(tweet.timestamp * 1000).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : '';
  const footer = [date, stats].filter(Boolean);
  const H = y + footer.length * 44 + pad - 12;

  canvas.width = even(W * scale); canvas.height = even(H * scale);
  c.scale(scale, scale);
  c.fillStyle = bg; c.fillRect(0, 0, W, H + 2);
  c.textBaseline = 'alphabetic';

  c.save(); c.beginPath(); c.arc(pad + 48, pad + 48, 48, 0, 7); c.clip();
  c.fillStyle = soft; c.fillRect(pad, pad, 96, 96);
  if (avatar) c.drawImage(avatar, pad, pad, 96, 96);
  c.restore();

  const left = pad + 118, room = W - pad - left - (tweet.verified ? 46 : 0);
  const fit = text => { let t = [...text]; if (c.measureText(text).width <= room) return text;
    while (t.length && c.measureText(t.join('') + '…').width > room) t.pop(); return t.join('') + '…'; };
  c.fillStyle = ink; c.font = `700 36px ${FONT}`;
  const name = fit(tweet.name);
  c.fillText(name, left, pad + 42);
  if (tweet.verified) {
    const x = left + c.measureText(name).width + 26, cy = pad + 30;
    c.fillStyle = '#1d9bf0'; c.beginPath(); c.arc(x, cy, 16, 0, 7); c.fill();
    c.strokeStyle = '#fff'; c.lineWidth = 4; c.lineCap = c.lineJoin = 'round';
    c.beginPath(); c.moveTo(x - 7, cy); c.lineTo(x - 2, cy + 6); c.lineTo(x + 7, cy - 6); c.stroke();
  }
  c.fillStyle = soft; c.font = `400 32px ${FONT}`;
  c.fillText(fit('@' + tweet.handle), left, pad + 84);

  c.fillStyle = ink; c.font = textFont;
  lines.forEach((line, i) => c.fillText(line, pad, pad + 96 + 28 + (i + .75) * leading));

  let hole = null;
  for (const b of boxes) {
    c.save(); c.beginPath(); c.roundRect(b.x, b.y, b.w, b.h, 24);
    if (forVideo) {
      c.globalCompositeOperation = 'destination-out'; c.fill();
      // Slightly larger than the window, so no gap shows at its edges.
      const x = Math.max(0, Math.floor(b.x * scale / 2) * 2), top = Math.floor(b.y * scale / 2) * 2;
      hole = { x, y: top, w: Math.min(even(b.w * scale) + 2, canvas.width - x), h: Math.min(even(b.h * scale) + 2, canvas.height - top) };
    } else {
      c.clip(); c.fillStyle = '#000'; c.fillRect(b.x, b.y, b.w, b.h);
      const image = b.image || poster;
      if (image) {
        const k = Math.max(b.w / image.width, b.h / image.height), w = image.width * k, h = image.height * k;
        c.drawImage(image, b.x + (b.w - w) / 2, b.y + (b.h - h) / 2, w, h);
      }
      if (media?.type === 'video') {
        const x = b.x + b.w / 2, cy = b.y + b.h / 2;
        c.fillStyle = '#000a'; c.beginPath(); c.arc(x, cy, 60, 0, 7); c.fill();
        c.fillStyle = '#fff'; c.beginPath(); c.moveTo(x - 18, cy - 28); c.lineTo(x + 30, cy); c.lineTo(x - 18, cy + 28); c.fill();
      }
    }
    c.restore();
  }
  c.fillStyle = soft; c.font = `400 28px ${FONT}`;
  footer.forEach((line, i) => c.fillText(line, pad, y + 26 + i * 44));
  return { canvas, hole };
}
