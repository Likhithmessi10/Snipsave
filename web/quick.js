/** The card shown over other apps when a link is copied (Windows) or shared (Android): offers to save it, or saves it by the person's rule. */
import { $, native, desktop, tell, icon, make, mb, api, options, mediaOf, kindsOf, usualQuality, jobBody, postImage, saveImage,
  smallPicture, progressText, saveFailed, SITES, ruleFor, setRule, ruleText, plan } from './common.js';

let link = '', site = null;
let turn = 0;                 // a newer link makes older answers irrelevant to the card
let dropped = 0;              // the turn that was closed before its download began
let batch = [];               // the downloads the card is showing
const jobs = new Map();       // every download this card started, shown or not
const saved = new Set();      // links already saved, so copying one twice asks first
let timer;

const siteOf = url => /(^|\.)(youtube\.com|youtu\.be)$/.test(url.hostname) ? 'youtube' : /(^|\.)(instagram\.com|instagr\.am)$/.test(url.hostname) ? 'instagram'
  : /(^|\.)(x\.com|twitter\.com)$/.test(url.hostname) ? 'twitter' : null;

/** Phones show the card once they hear its height, so every new link repeats it, changed or not. */
function fit() { tell('size', { height: Math.ceil($('card').getBoundingClientRect().height) }); }
function hide() { clearTimeout(timer); tell('hide'); }
function hideIn(seconds) { clearTimeout(timer); timer = setTimeout(hide, seconds * 1000); }

/** Draws the card. Everything not mentioned disappears. */
function draw({ title, line, bad = false, bar, buttons = [], ask = false, picture }) {
  clearTimeout(timer);
  $('title').textContent = title; $('line').textContent = line || ''; $('line').classList.toggle('bad', bad);
  $('bar').hidden = bar === undefined; $('bar').removeAttribute('value'); if (bar) $('bar').value = bar;
  $('ask').hidden = !ask;
  if (picture !== undefined) {
    $('picture').style.backgroundImage = picture ? `url("${picture}")` : '';
    $('picture').classList.toggle('brandy', !picture && !site);
    $('picture').replaceChildren(...picture ? [] : [site ? icon(site, 'b') : icon('mark')]);
  }
  $('buttons').replaceChildren(...buttons.map(([text, run, plain]) => make('button', { type: 'button', className: plain ? 'main plain' : 'main', textContent: text, onclick: run })));
}

const more = ['More options', () => { tell('more', { url: link }); hide(); }, true];

function offer() {
  draw({ title: `${SITES[site]} link copied`, line: 'Save it with Snipsave?', picture: null, buttons: [['Save', read]] });
  hideIn(12);
}

async function read() {
  const mine = ++turn, url = link, rule = ruleFor(site), auto = rule.kind !== 'ask' && !saved.has(link);
  draw({ title: site ? `${SITES[site]} link` : 'Link', line: auto ? ruleText(site) : 'Reading the link', bar: 0, picture: null });
  try {
    const post = await api('/api/probe', { body: { url } });
    if (mine === dropped || mine !== turn && !auto) return;
    if (auto) await save(url, post, plan(post, rule), mine); else ask(url, post, mine);
  } catch (error) { if (mine === turn) failed(error.message); }
}

function failed(reason) { draw({ title: "Couldn't save this", line: reason, bad: true, buttons: [['Try again', read], more] }); }

const pictureOf = post => post.has_thumb ? mediaOf(post, 'thumb') : post.items[0]?.has_thumb ? mediaOf(post, 'item-thumb', 0) : null;

function ask(url, post, mine) {
  const item = post.items.find(i => i.type === 'video') || post.items[0], kinds = kindsOf(post, item), many = post.items.length > 1;
  const choice = { kind: kinds[0][0], height: usualQuality(post, item)?.height ?? null };
  const show = () => {
    const list = ['video', 'tweet_video'].includes(choice.kind) ? item?.qualities || [] : [];
    const size = list.find(q => q.height === choice.height)?.size;
    const label = choice.kind === 'tweet_image' ? 'Save post image' : many ? `Save all ${post.items.length}` : choice.kind === 'audio' ? 'Save MP3' : `Save${choice.kind === 'video' && size ? ` · ${mb(size)}` : ''}`;
    draw({ title: post.title, line: [post.author, post.site].filter(Boolean).join(' · '), ask: true, picture: pictureOf(post), buttons: [[label, go], more] });
    options($('kinds'), 'kind', kinds.map(([value, text, picture]) => ({ value, parts: [icon(picture), many && value === 'image' ? 'Photos' : text] })), choice.kind, value => { choice.kind = value; show(); });
    $('kinds').hidden = kinds.length < 2;
    options($('qualities'), 'quality', list.map(q => ({ value: q.height, parts: [`${q.height}p`, make('small', { textContent: q.size ? mb(q.size) : '' })] })), choice.height, value => { choice.height = Number(value); show(); });
    $('qualities').hidden = list.length < 2;
    $('qualities').querySelector(':checked')?.parentNode.scrollIntoView({ block: 'nearest', inline: 'center' });
  };
  const go = async () => {
    if ($('always').checked) {
      // Taking the best of a small video shouldn't hold bigger ones back later.
      const best = item?.qualities?.[0]?.height === choice.height || !choice.height;
      const kind = site === 'instagram' ? 'video' : choice.kind === 'image' ? 'video' : choice.kind;
      setRule(site, { kind, height: !best ? choice.height : choice.height > 1080 ? null : 1080 });
    }
    try { await save(url, post, plan(post, choice), mine); } catch (error) { if (mine === turn) failed(error.message); }
  };
  $('always').checked = false;
  $('always').closest('label').hidden = !site;
  $('alwaysText').textContent = `Always save ${SITES[site]} links like this`;
  show();
}

async function save(url, post, steps, mine) {
  const picture = pictureOf(post), mineBatch = [], shown = () => mine === turn;
  if (shown()) { batch = mineBatch; draw({ title: post.title, line: 'Starting', bar: 0, picture }); }
  for (const step of steps) {
    const source = post.items[step.item]?.has_thumb ? mediaOf(post, 'item-thumb', step.item) : picture;
    let job;
    if (step.kind === 'tweet_image') {
      const file = await postImage(post, step.item);
      job = { id: crypto.randomUUID?.() || String(Math.random()), status: 'done', stage: 'Saving', filename: file.name, size: file.size };
      keep(job); saveImage(job.id, file);
    } else {
      job = await api('/api/jobs', { body: await jobBody(post, step) });
      keep(job); tell('track', { id: job.id }); poll(job);
    }
    function keep(job) {
      Object.assign(job, { label: post.title, url, batch: mineBatch, thumb: source && smallPicture(source) });
      jobs.set(job.id, job); mineBatch.push(job);
    }
  }
  progress(mineBatch);
}

async function poll(job) {
  let misses = 0;
  while (['queued', 'running'].includes(job.status)) {
    await new Promise(done => setTimeout(done, 700));
    let now;
    try { now = await api(`/api/jobs/${job.id}`); misses = 0; }
    catch (error) { if (!error.status && ++misses <= 20) continue; now = { status: 'error', error: error.message }; }
    if (job.saved) return;
    Object.assign(job, now);
    progress(job.batch);
  }
}

function progress(list) {
  if (list !== batch || !list.length) return;
  const bad = list.find(job => job.status === 'error'), going = list.filter(job => !job.saved && !['error', 'cancelled'].includes(job.status));
  if (going.length) {
    const part = list.reduce((sum, job) => sum + (job.saved ? 1 : job.progress || 0), 0) / list.length;
    const line = list.length > 1 ? `Saving ${list.length - going.length + 1} of ${list.length}` : progressText(going[0]);
    if ($('buttons').textContent !== 'Cancel') draw({ title: list[0].label, line, bar: part, buttons: [['Cancel', () => {
      for (const job of list) if (['queued', 'running'].includes(job.status)) api(`/api/jobs/${job.id}`, { method: 'DELETE' }).catch(() => {});
      batch = []; hide();
    }, true]] });
    $('line').textContent = line; if (part) $('bar').value = part;
    return;
  }
  if (bad) return failed(bad.error);
  const done = list.filter(job => job.saved);
  if (!done.length) return hide();
  draw({ title: list[0].label, line: done.length > 1 ? `Saved ${done.length} files to ${done[0].saved.place}` : `Saved to ${done[0].saved.place}`,
    buttons: [['Open', () => { tell('open', done[0].saved); hide(); }], ...desktop ? [['Show in folder', () => { tell('share', done[0].saved); hide(); }, true]] : []] });
  hideIn(6);
}

/** Leaves the file for the main page's library, which picks it up at once or when it next opens. */
async function remember(job) {
  const { id, label, filename, size, saved } = job, entry = { id, label, filename, size, saved, thumb: await job.thumb, status: 'done' };
  let list = [];
  try { list = JSON.parse(localStorage.getItem('quick')) || []; } catch { /* start over */ }
  try { localStorage.setItem('quick', JSON.stringify([...list, entry].slice(-60))); } catch { /* full: the file itself is safe */ }
}

$('close').onclick = () => { dropped = turn; turn++; batch = []; hide(); };   // downloads carry on without the card

native.onmessage = event => {
  const message = JSON.parse(event.data);
  if (message.type === 'link') {
    const found = message.text.match(/https?:\/\/[^\s<>"']+/)?.[0];
    let url = null;
    try { url = new URL(found); } catch { /* not a link */ }
    turn++; batch = [];
    if (!url) {
      link = ''; site = null;
      draw({ title: 'No link found', line: 'Share a video or post, not only text.', picture: null });
      return hideIn(5);
    }
    link = found; site = siteOf(url);
    if (message.offer && ruleFor(site).kind === 'ask') offer(); else read();
    fit();
  }
  if (message.type === 'saved' && jobs.has(message.id)) {
    const job = jobs.get(message.id);
    if (message.uri) {
      Object.assign(job, { status: 'done', progress: 1, filename: job.filename || message.name, size: job.size || Number(message.size) || 0,
        saved: { uri: message.uri, mime: message.mime, place: message.place } });
      saved.add(job.url); remember(job);
    } else Object.assign(job, { status: 'error', error: saveFailed() });
    progress(job.batch);
  }
};

new ResizeObserver(fit).observe($('card'));
tell('ready');
