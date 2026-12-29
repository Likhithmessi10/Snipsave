/** What the main page and the small "link copied" card both need. */
import { drawCard } from './card.js';

export const $ = id => document.getElementById(id);
// Inside the Android and Windows apps, a native channel saves the files.
export const native = window.SnipsaveNative;
export const desktop = Boolean(native?.desktop), phone = native && !desktop;
export const tell = (action, data = {}) => native.postMessage(JSON.stringify({ action, ...data }));

export const icon = (name, prefix = 'i') => {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', `#${prefix}-${name}`); svg.setAttribute('aria-hidden', 'true'); svg.append(use);
  return svg;
};
export const make = (tag, props = {}, ...children) => { const node = Object.assign(document.createElement(tag), props); node.append(...children); return node; };
export const mb = bytes => bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : bytes >= 1e6 ? `${Math.round(bytes / 1e6)} MB` : `${Math.max(1, Math.round(bytes / 1e3))} KB`;

export async function api(path, options = {}) {
  let response;
  try {
    response = await fetch(path, options.body ? { ...options, method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(options.body) } : options);
  } catch { throw new Error(native ? 'Snipsave lost its connection. Close the app and open it again.' : "Can't reach the server. Check that it is running."); }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof data.detail === 'string' ? data.detail : 'That request was rejected. Try again.';
    throw Object.assign(new Error(detail), { status: response.status });
  }
  return data;
}

/** A row of choices where one can be picked. */
export function options(box, name, list, selected, change) {
  box.replaceChildren(...list.map(({ value, parts }) => {
    const input = make('input', { type: 'radio', name, value, checked: value === selected, onchange: () => change(value) });
    return make('label', {}, input, make('span', {}, ...parts));
  }));
}

// -------------------------------------------------------------------- a post

export const mediaOf = (post, what, item) => `/api/media/${post.id}/${what}${item === undefined ? '' : `?item=${item}`}`;

/** Ways to save one item of a post: [kind, label, icon]. */
export function kindsOf(post, item) {
  const kinds = [];
  if (item?.type === 'video') kinds.push(['video', 'Video', 'video']);
  if (item?.type === 'image') kinds.push(['image', 'Photo', 'image']);
  if (post.tweet && item?.type === 'video') kinds.push(['tweet_video', 'Video in post', 'post']);
  if (post.tweet) kinds.push(['tweet_image', item?.type === 'video' ? 'Post image' : 'Whole post', 'post']);
  if (item && item.type !== 'image') kinds.push(['audio', 'MP3', 'music']);
  if (kinds.length > 3) kinds[2][2] = 'image';
  return kinds;
}

/** YouTube's 1440p and 4K are huge and harder to play, so they are a choice rather than the default. */
export const usualQuality = (post, item) => (post.youtube_id && item?.qualities?.find(q => q.h264)) || item?.qualities?.[0];

/** Draws the post around one of its items. */
export function postCard(post, index, height, forVideo) {
  const item = post.items[index];
  const photos = post.items.map((p, i) => p.type === 'image' ? mediaOf(post, 'item-thumb', i) : null).filter(Boolean);
  const content = item?.type === 'video'
    ? { type: 'video', width: item.width, height: item.height, poster: item.has_thumb ? mediaOf(post, 'item-thumb', index) : null }
    : photos.length ? { type: 'image', srcs: photos } : null;
  // Widen the canvas for large landscape videos so they keep their detail.
  const scale = forVideo && item.width > item.height && height >= 1080 ? 1.6 : 1;
  return drawCard(post.tweet, post.has_avatar ? mediaOf(post, 'avatar') : null, content,
    { forVideo, scale, dark: matchMedia('(prefers-color-scheme: dark)').matches });
}

/** What the engine needs to save one item. */
export async function jobBody(post, { kind, item, height }) {
  const body = { probe_id: post.id, kind, item, height };
  if (kind === 'tweet_video') {
    const { canvas, hole } = await postCard(post, item, height, true);
    Object.assign(body, { card: canvas.toDataURL('image/png'), hole });
  }
  return body;
}

export async function postImage(post, item) {
  const { canvas } = await postCard(post, item, null, false);
  const blob = await new Promise(done => canvas.toBlob(done, 'image/png'));
  return new File([blob], `${post.tweet.handle} post.png`, { type: 'image/png' });
}

/** Hands a file made on the page to the app, which saves it. */
export function saveImage(id, file) {
  const reader = new FileReader();
  reader.onload = () => tell('image', { id, name: file.name, data: reader.result.split(',')[1] });
  reader.readAsDataURL(file);
}

/** A 144px square data URL, small enough to remember. */
export function smallPicture(source) {
  return new Promise(resolve => {
    const image = new Image();
    image.onload = () => {
      const side = Math.min(image.naturalWidth, image.naturalHeight), canvas = make('canvas', { width: 144, height: 144 });
      canvas.getContext('2d').drawImage(image, (image.naturalWidth - side) / 2, (image.naturalHeight - side) / 2, side, side, 0, 0, 144, 144);
      resolve(canvas.toDataURL('image/jpeg', .72));
    };
    image.onerror = () => resolve(null);
    image.src = source;
  });
}

export const progressText = job => job.status === 'done' ? desktop ? 'Saving to your PC' : 'Saving to your phone' : `${job.stage}${job.progress ? ` ${Math.floor(job.progress * 100)}%` : ''}`;
export const saveFailed = () => `Couldn't save the file. Check that your ${desktop ? 'PC' : 'phone'} has free space.`;

// --------------------------------------------------------------------- rules

export const SITES = { youtube: 'YouTube', instagram: 'Instagram', twitter: 'X' };
/** What a copied link can do for each site. "ask" is where everyone starts. */
export const RULES = {
  youtube: [['ask', 'Ask me', 'ask'], ['video', 'Video', 'video'], ['audio', 'MP3', 'music']],
  instagram: [['ask', 'Ask me', 'ask'], ['video', 'Everything in the post', 'image']],
  twitter: [['ask', 'Ask me', 'ask'], ['tweet_video', 'Video in post', 'post'], ['video', 'Video or photos', 'video'], ['tweet_image', 'Post image', 'image']],
};
export const hasQuality = (site, kind) => site !== 'instagram' && ['video', 'tweet_video'].includes(kind);

const readRules = () => { try { return JSON.parse(localStorage.getItem('rules')) || {}; } catch { return {}; } };
/** {kind, height}; no height means the best there is. */
export function ruleFor(site) {
  const rule = readRules()[site];
  return RULES[site]?.some(([kind]) => kind === rule?.kind) ? { kind: rule.kind, height: Number(rule.height) || null } : { kind: 'ask', height: 1080 };
}
export function setRule(site, rule) {
  const text = JSON.stringify({ ...readRules(), [site]: rule });
  localStorage.setItem('rules', text);
  tell('rules', { rules: text });   // the Windows app keeps its own copy, as its page address can change
}
export function ruleText(site) {
  const { kind, height } = ruleFor(site), label = RULES[site].find(([k]) => k === kind)[1];
  return hasQuality(site, kind) ? `${label} · ${height ? `up to ${height}p` : 'best quality'}` : label;
}

/** Turns a rule into the downloads for this post. A post without that kind of file gets the nearest thing. */
export function plan(post, { kind, height }) {
  if (kind === 'tweet_image' && post.tweet || !post.items.length) return [{ kind: 'tweet_image', item: 0, height: null }];
  return post.items.map((item, index) => {
    const kinds = kindsOf(post, item).map(([k]) => k);
    const chosen = kinds.includes(kind) ? kind : kinds[0];
    const quality = item.qualities?.find(q => !height || q.height <= height) || item.qualities?.at(-1);
    return { kind: chosen, item: index, height: quality?.height ?? null };
  });
}
