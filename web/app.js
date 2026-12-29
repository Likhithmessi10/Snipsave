import { parseTime, formatTime } from './time.js';
import { Player } from './player.js';
import { drawCard } from './card.js';

const $ = id => document.getElementById(id);
const player = new Player($('player'));
const isIOS = /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
// Inside the Android and Windows apps, a native channel saves the files.
const native = window.SnipsaveNative;
const desktop = Boolean(native?.desktop), phone = native && !desktop;
const tell = (action, data = {}) => native.postMessage(JSON.stringify({ action, ...data }));

let post = null;                       // what the server said about the link
let thumbs = [];                       // small pictures of its items, kept for the library
let choice = {};                       // {item, kind, height, clip, start, end}
let fetching = 0;
let current = null;                    // the download the main button is showing
const jobs = new Map();

const icon = (name, prefix = 'i') => {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', `#${prefix}-${name}`); svg.setAttribute('aria-hidden', 'true'); svg.append(use);
  return svg;
};
const make = (tag, props = {}, ...children) => { const node = Object.assign(document.createElement(tag), props); node.append(...children); return node; };

// ------------------------------------------------------------------- server

async function api(path, options = {}) {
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

const media = (what, item) => `/api/media/${post.id}/${what}${item === undefined ? '' : `?item=${item}`}`;
const mb = bytes => bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : bytes >= 1e6 ? `${Math.round(bytes / 1e6)} MB` : `${Math.max(1, Math.round(bytes / 1e3))} KB`;

let toastTimer;
function toast(text) {
  $('toast').textContent = text; $('toast').classList.add('on');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => $('toast').classList.remove('on'), 2500 + text.length * 45);
}
function problem(text) { $('problem').textContent = text || ''; $('problem').hidden = !text; }

// ------------------------------------------------------------------- screens

let view = 'home';
function show(next, { push = true } = {}) {
  if (next !== 'post') { fetching++; player.clear(); $('go').disabled = false; }
  if (next === view) return;
  view = next;
  document.body.dataset.view = next;
  for (const id of ['home', 'post', 'library']) $(id).hidden = id !== next;
  for (const tab of document.querySelectorAll('#tabs button')) tab.toggleAttribute('aria-current', tab.dataset.go === next);
  scrollTo(0, 0);
  if (!native && push) history.pushState({ view: next }, '');
  if (next === 'library') { seen(); renderLibrary(); }
  if (next === 'home') renderRecent();
}
function back() { show('home'); }
for (const button of document.querySelectorAll('[data-go]')) button.onclick = () => show(button.dataset.go);
$('back').onclick = back;
addEventListener('popstate', event => { const to = event.state?.view || 'home'; show(to === 'post' ? 'home' : to, { push: false }); });

// ---------------------------------------------------------------- open a link

async function open(url) {
  problem(); player.clear();
  show('post');
  const mine = ++fetching;
  $('result').hidden = true; $('loading').hidden = false; $('go').disabled = true;
  try {
    const found = await api('/api/probe', { body: { url } });
    if (mine !== fetching) return;
    post = found;
    $('loading').hidden = true;
    showPost();
  } catch (error) {
    const tip = /isn't a bot/.test(error.message) && document.querySelector('#getApp')?.closest('[data-apk]:not([hidden])') && !native ? ' The Android app usually avoids this.' : '';
    if (mine === fetching) { show('home'); problem(error.message + tip); }
  } finally { $('go').disabled = false; }
}

const nameAlbum = () => { $('album').textContent = `Save all ${post.items.length}${native ? '' : ' as a ZIP'}`; };
function showPost() {
  $('result').hidden = false;
  scrollTo(0, 0);
  $('title').textContent = post.title;
  $('byline').textContent = [post.author, post.site].filter(Boolean).join(' · ');
  $('badge').firstElementChild.setAttribute('href', `#b-${post.platform}`);
  const strip = $('strip'), many = post.items.length > 1;
  strip.hidden = !many;
  strip.replaceChildren(...post.items.map((item, i) => {
    const button = make('button', { type: 'button', onclick: () => selectItem(i) });
    button.setAttribute('aria-label', `${item.type === 'image' ? 'Photo' : 'Video'} ${i + 1} of ${post.items.length}`);
    if (item.has_thumb) button.style.backgroundImage = `url("${media('item-thumb', i)}")`;
    if (item.type === 'video') button.append(icon('play'));
    return button;
  }));
  $('album').hidden = !many;
  nameAlbum();
  thumbs = [];
  (post.items.length ? post.items : [{}]).forEach((item, i) => {
    const source = item.has_thumb ? media('item-thumb', i) : post.has_thumb ? media('thumb') : null;
    if (source) shrink(source, thumbs, i);
  });
  selectItem(0);
}

/** A 144px square data URL, small enough to remember. */
function shrink(source, into, index) {
  const image = new Image();
  image.onload = () => {
    const side = Math.min(image.naturalWidth, image.naturalHeight), canvas = make('canvas', { width: 144, height: 144 });
    canvas.getContext('2d').drawImage(image, (image.naturalWidth - side) / 2, (image.naturalHeight - side) / 2, side, side, 0, 0, 144, 144);
    into[index] = canvas.toDataURL('image/jpeg', .72);
    for (const job of jobs.values()) if (!job.thumb && job.from === into && job.item === index) { job.thumb = into[index]; renderJob(job, true); remember(); }
  };
  image.src = source;
}

const NAMES = { 4320: '8K', 2160: '4K Ultra HD', 1440: 'Quad HD', 1080: 'Full HD', 720: 'HD' };
function selectItem(index) {
  const item = post.items[index];
  [...$('strip').children].forEach((b, i) => b.setAttribute('aria-pressed', i === index));
  $('strip').children[index]?.scrollIntoView({ block: 'nearest', inline: 'center' });
  const kinds = [];
  if (item?.type === 'video') kinds.push(['video', 'Video', 'video']);
  if (item?.type === 'image') kinds.push(['image', 'Photo', 'image']);
  if (post.tweet && item?.type === 'video') kinds.push(['tweet_video', 'Video in post', 'post']);
  if (post.tweet) kinds.push(['tweet_image', item?.type === 'video' ? 'Post image' : 'Whole post', 'post']);
  if (item && item.type !== 'image') kinds.push(['audio', 'MP3', 'music']);
  if (kinds.length > 3) kinds[2][2] = 'image';
  const duration = item?.duration || 0;
  const start = post.start_at && post.start_at < duration ? post.start_at : 0;
  // YouTube's 1440p and 4K are huge and harder to play, so they are a choice rather than the default.
  const quality = (post.youtube_id && item?.qualities?.find(q => q.h264)) || item?.qualities?.[0];
  choice = { item: index, kind: kinds[0][0], height: quality?.height ?? null, clip: false, start, end: Math.min(duration, start + 30) };
  $('clip').checked = false;
  options($('kindList'), 'kind', kinds.map(([value, label, picture]) => ({ value, parts: [icon(picture), label] })), choice.kind, value => { choice.kind = value; refresh(); });
  $('kinds').hidden = kinds.length < 2;
  options($('qualities'), 'quality', (item?.qualities || []).map(q => ({
    value: q.height, parts: [`${q.height}p`, make('small', { textContent: q.size ? mb(q.size) : NAMES[q.height] || 'Standard' })],
  })), choice.height, value => { choice.height = Number(value); refresh(); });
  if (duration) for (const id of ['startRange', 'endRange']) $(id).max = duration;
  refresh(true);
}

function options(box, name, list, selected, change) {
  box.replaceChildren(...list.map(({ value, parts }) => {
    const input = make('input', { type: 'radio', name, value, checked: value === selected, onchange: () => change(value) });
    return make('label', {}, input, make('span', {}, ...parts));
  }));
}

let shown = '';
function refresh(force) {
  current = null;
  const item = post.items[choice.item], still = ['image', 'tweet_image'].includes(choice.kind);
  $('qualityBox').hidden = still || choice.kind === 'audio' || !item?.qualities?.length;
  $('trimBox').hidden = still || !item?.duration;
  $('trim').hidden = !choice.clip;
  const quality = item?.qualities?.find(q => q.height === choice.height);
  const phoneClip = phone && choice.clip && post.youtube_id && choice.height > 1080;
  $('codecNote').hidden = !quality || quality.h264 || (choice.clip && !phoneClip);
  $('codecNote').textContent = phoneClip ? 'On phones, YouTube clips are saved at up to 1080p. Whole videos can still be saved at this size.'
    : desktop ? "This size uses a newer video format. If your player can't open it, choose 1080p."
    : native ? 'This size uses a newer video format. If your phone struggles to play it, choose 1080p.'
    : 'This size uses a newer video format that iPhone Photos may not play. Choose 1080p or lower, or save a clip, for a file that plays anywhere.';
  const next = choice.kind.startsWith('tweet_') ? 'card' : 'media';
  if (force || next !== shown) { shown = next; showStage(next, item); }
  drawTrim();
  drawButton();
}

function drawButton() {
  const button = $('download'), job = current, active = job && ['queued', 'running'].includes(job.status);
  const done = job?.status === 'done' && (!native || job.saved);
  button.classList.toggle('busy', Boolean(active || (job?.status === 'done' && !done && !job.saveError)));
  button.classList.toggle('done', Boolean(done));
  $('fill').style.width = `${Math.round((job?.progress || 0) * 100)}%`;
  let text;
  if (done) text = native ? 'Saved · Open' : 'Downloaded';
  else if (active || (job?.status === 'done' && !job.saveError)) text = progressText(job);
  else {
    const item = post.items[choice.item], quality = item?.qualities?.find(q => q.height === choice.height);
    const one = post.items.length > 1;
    if (choice.kind === 'tweet_image') text = 'Save post image';
    else if (choice.kind === 'image') text = one ? 'Save only this photo' : 'Save photo';
    else if (choice.kind === 'tweet_video' && !choice.clip) text = 'Save video in post';
    else if (choice.clip) text = `Save ${formatTime(choice.end - choice.start)} clip`;
    else if (choice.kind === 'audio') text = 'Save MP3';
    else text = one ? 'Save only this video' : `Save video${choice.kind === 'video' && quality?.size ? ` · ${mb(quality.size)}` : ''}`;
  }
  $('downloadText').textContent = text;
}
const progressText = job => job.status === 'done' ? desktop ? 'Saving to your PC' : 'Saving to your phone' : `${job.stage}${job.progress ? ` ${Math.floor(job.progress * 100)}%` : ''}`;

async function showStage(next, item) {
  $('player').style.backgroundImage = next === 'media' && post.youtube_id && post.has_thumb ? `url("${media('thumb')}")` : '';
  if (next === 'card') {
    const id = post.id, { canvas } = await card(false);
    if (post.id === id && view === 'post' && choice.kind.startsWith('tweet_')) player.showNode(canvas);
  } else if (post.youtube_id) player.showYouTube(post.youtube_id, post.start_at, post.has_thumb ? media('thumb') : null);
  else if (item?.has_preview) player.showVideo(media('preview', choice.item), item.has_thumb ? media('item-thumb', choice.item) : '');
  else if (item?.has_thumb) player.showImage(media('item-thumb', choice.item), post.title);
  else player.clear();
}

function card(forVideo) {
  const item = post.items[choice.item];
  const photos = post.items.map((p, i) => p.type === 'image' ? media('item-thumb', i) : null).filter(Boolean);
  const content = item?.type === 'video'
    ? { type: 'video', width: item.width, height: item.height, poster: item.has_thumb ? media('item-thumb', choice.item) : null }
    : photos.length ? { type: 'image', srcs: photos } : null;
  // Widen the canvas for large landscape videos so they keep their detail.
  const scale = forVideo && item.width > item.height && choice.height >= 1080 ? 1.6 : 1;
  return drawCard(post.tweet, post.has_avatar ? media('avatar') : null, content,
    { forVideo, scale, dark: matchMedia('(prefers-color-scheme: dark)').matches });
}

// ---------------------------------------------------------------------- trim

function drawTrim() {
  const duration = post?.items[choice.item]?.duration;
  if (!duration) return;
  $('startRange').value = choice.start; $('endRange').value = choice.end;
  $('startRange').setAttribute('aria-valuetext', formatTime(choice.start));
  $('endRange').setAttribute('aria-valuetext', formatTime(choice.end));
  // When both handles sit at the far right, keep the start handle reachable.
  $('startRange').style.zIndex = choice.start > duration * .9 ? 3 : 2;
  $('range').style.left = `${choice.start / duration * 100}%`;
  $('range').style.right = `${100 - choice.end / duration * 100}%`;
  for (const key of ['start', 'end']) if (document.activeElement !== $(key)) { $(key).value = formatTime(choice[key]); $(key).removeAttribute('aria-invalid'); }
  $('clipLength').textContent = formatTime(choice.end - choice.start);
}

function setTime(key, seconds, seek = true) {
  const duration = post.items[choice.item].duration, gap = Math.min(.5, duration);
  const value = Math.min(Math.max(seconds, 0), duration);
  if (key === 'start') { choice.start = Math.min(value, duration - gap); choice.end = Math.max(choice.end, choice.start + gap); }
  else { choice.end = Math.max(value, gap); choice.start = Math.min(choice.start, choice.end - gap); }
  player.stopAt = null;
  if (seek && player.ready) player.seek(choice[key]);
  current = null;
  drawTrim(); drawButton();
}

$('clip').onchange = () => { choice.clip = $('clip').checked; refresh(); };
for (const key of ['start', 'end']) {
  $(`${key}Range`).oninput = event => setTime(key, Number(event.target.value));
  $(key).onchange = () => {
    const seconds = parseTime($(key).value);
    if (seconds === null) { $(key).setAttribute('aria-invalid', 'true'); toast('Write times like 1:23 or 1:02:03'); return; }
    $(key).removeAttribute('aria-invalid');
    setTime(key, seconds);
    $(key).value = formatTime(choice[key]);
  };
  $(key).onkeydown = event => { if (event.key === 'Enter') $(key).blur(); };
}
$('markStart').onclick = () => player.time !== null && setTime('start', player.time, false);
$('markEnd').onclick = () => player.time !== null && setTime('end', player.time, false);
$('preview').onclick = () => player.playRange(choice.start, choice.end);
setInterval(() => {
  if (view !== 'post') return;
  for (const id of ['markStart', 'markEnd', 'preview']) $(id).hidden = !player.ready;
  const now = player.tick(), duration = post?.items[choice.item]?.duration;
  $('head').hidden = now === null || !duration;
  if (now !== null && duration) $('head').style.left = `${Math.min(now / duration, 1) * 100}%`;
}, 200);

// ----------------------------------------------------------------- downloads

$('download').onclick = async () => {
  if (current) {
    if (current.saved) tell('open', current.saved);
    else if (native) show('library');
    if (native || current.status === 'running') return;
    current = null;   // the website can send the same file again
  }
  if ($('start').getAttribute('aria-invalid') || $('end').getAttribute('aria-invalid')) return toast('Fix the clip times first');
  $('download').disabled = true;
  try {
    if (choice.kind === 'tweet_image') {
      const { canvas } = await card(false);
      const blob = await new Promise(done => canvas.toBlob(done, 'image/png'));
      current = addLocal(new File([blob], `${post.tweet.handle} post.png`, { type: 'image/png' }));
      drawButton();
      return;
    }
    const body = { probe_id: post.id, kind: choice.kind, item: choice.item, height: choice.height };
    if (choice.clip) Object.assign(body, { start: choice.start, end: choice.end });
    if (choice.kind === 'tweet_video') {
      const { canvas, hole } = await card(true);
      Object.assign(body, { card: canvas.toDataURL('image/png'), hole });
    }
    if (!native) await send(body, true);
    else { current = await start(body); drawButton(); }
  } catch (error) { toast(error.message); drawButton(); } finally { $('download').disabled = false; }
};
$('album').onclick = async () => {
  $('album').disabled = true;
  try {
    if (!native) { $('album').textContent = 'Starting'; await send({ probe_id: post.id, kind: 'zip', item: 0 }); toast('Your download has started'); return; }
    for (const [i, item] of [...post.items].entries()) await start({ probe_id: post.id, item: i, kind: item.type });
    show('library');
  } catch (error) { toast(error.message); } finally { $('album').disabled = false; nameAlbum(); }
};

function add(job, item) {
  Object.assign(job, { label: post.title, item, from: thumbs, thumb: thumbs[item] || null, fresh: true });
  jobs.set(job.id, job);
  renderJob(job);
  return job;
}

async function start(body) {
  const job = add(await api('/api/jobs', { body }), body.item);
  tell('track', { id: job.id });
  poll(job);
  return job;
}

async function poll(job) {
  let misses = 0;
  while (jobs.has(job.id) && ['queued', 'running'].includes(job.status)) {
    await new Promise(done => setTimeout(done, 700));
    try { Object.assign(job, await api(`/api/jobs/${job.id}`)); misses = 0; }
    catch (error) { if (error.status || ++misses > 20) Object.assign(job, { status: 'error', error: error.message }); }
    if (jobs.has(job.id)) renderJob(job);
  }
  if (job.status === 'error') { if (job === current) { current = null; drawButton(); } toast(job.error); }
  if (job.status === 'cancelled' && job === current) { current = null; drawButton(); }
}

function addLocal(file) {
  if (!native) {
    const url = URL.createObjectURL(file);
    save(url, file.name); setTimeout(() => URL.revokeObjectURL(url), 60000);
    return { status: 'done', web: true };
  }
  const job = add({ id: crypto.randomUUID?.() || String(Math.random()), status: 'done', filename: file.name, size: file.size }, choice.item);
  const reader = new FileReader();
  reader.onload = () => tell('image', { id: job.id, name: file.name, data: reader.result.split(',')[1] });
  reader.readAsDataURL(file);
  return job;
}

function save(url, name) {
  const a = make('a', { href: url, download: name });
  document.body.append(a); a.click(); a.remove();
}

/** On the website the server passes the file straight on, and the browser saves it as it arrives. */
async function send(body, show) {
  const job = { status: 'running', stage: 'Starting', web: true };
  if (show) { current = job; drawButton(); }
  try {
    const download = await api('/api/downloads', { body });
    save(download.url, download.filename);
    job.stage = 'Downloading';
    follow(job, download.id);
  } catch (error) { if (job === current) current = null; throw error; }
}

async function follow(job, id) {
  let misses = 0;
  while (job.status === 'running') {
    await new Promise(done => setTimeout(done, 800));
    try {
      const now = await api(`/api/downloads/${id}`); misses = 0;
      if (now.state === 'done') job.status = 'done';
      if (now.state === 'error') { job.status = 'error'; toast(now.error); }
      job.progress = now.total ? now.sent / now.total : 0;
      job.stage = now.sent && !now.total ? `Downloading · ${mb(now.sent)}` : 'Downloading';
    } catch (error) { if (error.status || ++misses > 10) job.status = 'done'; }  // the browser still has the file
    if (job === current) { if (job.status === 'error') current = null; drawButton(); }
  }
}

// ------------------------------------------------------------------- library

const isActive = job => ['queued', 'running'].includes(job.status) || (job.status === 'done' && !job.saved && !job.saveError);

/** Only the apps have a library: their files stay on the device. */
function remember() {
  const kept = [...jobs.values()].filter(job => job.saved).slice(-60)
    .map(({ id, label, filename, size, saved, thumb }) => ({ id, label, filename, size, saved, thumb, status: 'done' }));
  if (desktop) return tell('remember', { library: JSON.stringify(kept) });   // the page's address can change between starts
  try { localStorage.setItem('library', JSON.stringify(kept)); } catch { /* full: the files themselves are safe */ }
}
if (native) try { for (const job of JSON.parse((desktop ? native.library : localStorage.getItem('library')) || '[]')) jobs.set(job.id, job); } catch { /* start fresh */ }

function seen() { for (const job of jobs.values()) job.fresh = false; badge(); }
function badge() {
  const count = [...jobs.values()].filter(job => job.fresh).length;
  $('count').hidden = !count; $('count').textContent = count;
}

function renderLibrary() {
  $('nothing').hidden = Boolean(jobs.size);
  for (const job of jobs.values()) renderJob(job);
}

function openJob(job) {
  if (job.saved) tell('open', job.saved);
}
function share(job) { tell('share', job.saved); }

function renderJob(job, force) {
  if (job === current) drawButton();
  badge();
  $('nothing').hidden = true;
  let row = document.getElementById(`job-${job.id}`);
  if (!row) { row = make('li', { id: `job-${job.id}` }); $('jobList').prepend(row); }
  const active = isActive(job), failed = job.status === 'error' || job.saveError;
  const state = active ? progressText(job) : failed ? job.error || job.saveError : job.status === 'cancelled' ? 'Cancelled'
    : [describe(job), mb(job.size)].filter(Boolean).join(' · ');
  const signature = JSON.stringify([state, job.status, Boolean(job.saved)]);
  if (!force && row.dataset.signature === signature) return;
  row.dataset.signature = signature;
  row.replaceChildren(thumb(job),
    make('button', { type: 'button', className: 'open', disabled: job.status !== 'done' || active, onclick: () => openJob(job) },
      make('span', { className: 'name', textContent: job.label }), make('span', { className: `state${failed ? ' bad' : ''}`, textContent: state })),
    actions(job, active));
  if (active) {
    const bar = make('progress'); bar.setAttribute('aria-label', 'Progress');
    if (job.progress) bar.value = job.progress;
    row.append(bar);
  }
}

function describe(job) {
  const clip = job.filename?.match(/\[([\d.]+)-([\d.]+)\]/), type = job.filename?.split('.').pop();
  const kind = { mp3: 'Audio', zip: 'Album', mp4: 'Video', webm: 'Video', mkv: 'Video' }[type] || 'Photo';
  return clip ? `${kind === 'Audio' ? 'Audio clip' : 'Clip'} ${clip[1].replaceAll('.', ':')} to ${clip[2].replaceAll('.', ':')}` : kind;
}

function thumb(job) {
  const box = make('span', { className: 'thumb' });
  if (job.thumb) box.style.backgroundImage = `url("${job.thumb}")`;
  else box.append(icon(/mp3$/.test(job.filename) ? 'music' : /(jpe?g|png|webp|heic)$/.test(job.filename) ? 'image' : 'video'));
  return box;
}

function actions(job, active) {
  const button = (picture, label, run) => { const b = make('button', { type: 'button', className: 'icon', onclick: run }, icon(picture)); b.setAttribute('aria-label', `${label}: ${job.label}`); if (desktop) b.title = label; return b; };
  const box = make('div', { className: 'acts' });
  if (job.saved) box.append(desktop ? button('folder', 'Show in folder', () => share(job)) : button('share', 'Share', () => share(job)));
  if (active && job.status !== 'done') box.append(button('x', 'Cancel', () => api(`/api/jobs/${job.id}`, { method: 'DELETE' }).catch(error => toast(error.message))));
  else if (!active) box.append(button('x', 'Remove from list', () => {
    jobs.delete(job.id); document.getElementById(`job-${job.id}`).remove(); $('nothing').hidden = Boolean(jobs.size);
    remember(); badge();
    if (job.saved) toast(`Removed from this list. The file is still in ${job.saved.place}`);
  }));
  return box;
}

function renderRecent() {
  const saved = [...jobs.values()].filter(job => job.status === 'done' && !isActive(job)).reverse().slice(0, 8);
  $('recent').hidden = !saved.length;
  $('tip').hidden = saved.length > 0;
  $('recentList').replaceChildren(...saved.map(job => make('li', {},
    make('button', { type: 'button', onclick: () => openJob(job) }, thumb(job), make('b', { textContent: job.label })))));
}

// ------------------------------------------------------------ page and install

$('form').onsubmit = event => { event.preventDefault(); $('url').blur(); open($('url').value); };
const typed = () => { const has = Boolean($('url').value); $('clear').hidden = !has; $('paste').hidden = has || (!native && !navigator.clipboard?.readText); };
const fill = text => { $('url').value = text.trim(); typed(); if ($('url').value) open($('url').value); else toast('Your clipboard is empty'); };
const take = text => { if (text.trim()) { $('url').value = text.trim(); typed(); open($('url').value); } };
$('url').oninput = () => { problem(); typed(); };
$('clear').onclick = () => { $('url').value = ''; problem(); typed(); $('url').focus(); };
$('paste').onclick = async () => {
  if (native) return tell('paste');
  try { fill(await navigator.clipboard.readText()); } catch { $('url').focus(); }
};
$('sources').replaceChildren(...[['youtube', 'YouTube', 'https://www.youtube.com/'], ['instagram', 'Instagram', 'https://www.instagram.com/'], ['twitter', 'X', 'https://x.com/'], ['other', 'More', '']].map(([id, name, url]) => {
  const parts = [icon(id, 'b'), name];
  if (!url) return make('button', { type: 'button', onclick: () => toast('Many other public video sites work too. Paste a link to try one.') }, ...parts);
  const node = native ? make('button', { type: 'button', onclick: () => tell('browse', { url }) }, ...parts)
    : make('a', { href: url, target: '_blank', rel: 'noopener', style: 'color:inherit;text-decoration:none' }, ...parts);
  node.setAttribute('aria-label', `Open ${name}`);
  return node;
}));

if (!native) document.body.classList.add('web');
if (native) {
  if (phone) { $('tipShare').textContent = 'Tap Share'; $('tipPick').textContent = 'Pick Snipsave'; }
  else {
    $('tipShare').previousElementSibling.replaceChildren(icon('link'));
    $('tipShare').textContent = 'Copy its link'; $('tipPick').textContent = 'Paste or drop it here';
    // Ctrl+V, or a link dropped anywhere in the window, opens it.
    addEventListener('paste', event => { if (!/^(INPUT|TEXTAREA)$/.test(event.target.tagName)) take(event.clipboardData.getData('text')); });
    addEventListener('dragover', event => event.preventDefault());
    addEventListener('drop', event => { event.preventDefault(); take(event.dataTransfer.getData('text/uri-list') || event.dataTransfer.getData('text')); });
    addEventListener('keydown', event => { if (event.key === 'Escape' && view === 'post' && event.target.tagName !== 'INPUT') back(); });
  }
  const updating = on => { $('updateNow').disabled = on; $('updateLater').hidden = on; $('updateBar').hidden = !on; };
  $('updateLater').onclick = () => { $('update').hidden = true; };
  $('updateNow').onclick = () => {
    if ([...jobs.values()].some(isActive)) return toast('Wait for your downloads to finish, then update');
    $('updateProblem').hidden = true; $('updateBar').value = 0; updating(true); $('updateNow').textContent = 'Downloading'; tell('update');
  };
  native.onmessage = event => {
    const message = JSON.parse(event.data);
    if (message.type === 'update') {
      $('updateTitle').textContent = `Snipsave ${message.version} is ready`;
      $('updateNotes').textContent = message.notes || 'Fixes and improvements.';
      $('updateNow').textContent = `Update · ${Math.round(message.size / 1e6)} MB`;
      $('updateNow').dataset.label = $('updateNow').textContent;
      $('update').hidden = false;
    }
    if (message.type === 'updating') {
      $('update').hidden = false; $('updateProblem').hidden = true; updating(true); $('updateBar').value = message.percent;
      $('updateNow').textContent = message.percent === '100' ? 'Installing' : `Downloading ${message.percent}%`;
    }
    if (message.type === 'updateFailed') {
      updating(false); $('updateNow').textContent = $('updateNow').dataset.label || 'Update';
      $('updateProblem').textContent = message.reason; $('updateProblem').hidden = !message.reason;
    }
    if (message.type === 'notice') toast(message.text);
    if (message.type === 'paste') fill(message.text);
    if (message.type === 'shared') { $('url').value = message.text; typed(); open(message.text); }
    if (message.type === 'back') { if (view === 'home') tell('exit'); else back(); }
    if (message.type === 'saved' && jobs.has(message.id)) {
      const job = jobs.get(message.id);
      if (message.uri) job.saved = { uri: message.uri, mime: message.mime, place: message.place };
      else job.saveError = "Couldn't save the file. Check that your " + (desktop ? 'PC' : 'phone') + ' has free space.';
      if (job.saved && view !== 'post') toast(`Saved to ${job.saved.place}`);
      if (job.saveError && job === current) current = null, toast(job.saveError), drawButton();
      // The page may hear about the save before its own progress check does.
      if (job.status !== 'done') Object.assign(job, { status: 'done', progress: 1, filename: job.filename || message.name, size: job.size || Number(message.size) || 0 });
      renderJob(job); remember();
      if (view === 'home') renderRecent();
    }
  };
}

const installed = matchMedia('(display-mode: standalone)').matches || navigator.standalone;
let installPrompt;
addEventListener('beforeinstallprompt', event => { event.preventDefault(); installPrompt = event; $('install').hidden = false; });
addEventListener('appinstalled', () => { $('install').hidden = true; });
if (isIOS && !installed) $('install').hidden = false;
$('install').onclick = () => installPrompt ? installPrompt.prompt() : $('iosHelp').showModal();
if (!native && 'serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});

typed(); renderLibrary(); renderRecent();
if (native) tell('ready');

// Links shared from other Android apps, or opened as /?url=...
const query = new URLSearchParams(location.search);
const shared = query.get('url') || query.get('text') || query.get('title');
if (shared) { history.replaceState(null, '', '/'); $('url').value = shared; typed(); open(shared); }
