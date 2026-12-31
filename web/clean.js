/** The optional watermark remover: marking the places on a saved video or photo, and trying it on one frame. */
import { $, tell, api, make, icon } from './common.js';

const URLS = '/api/files/';
let file = null;        // {id, width, height, duration, photo, job}
let boxes = [];         // {x, y, w, h} as shares of the picture
let time = 0, turn = 0, trying = false, tried = false, hooks;
export let installed = false;

const clamp = (value, low, high) => Math.min(Math.max(value, low), high);
export const cleanable = job => installed && job.saved && /\.(mp4|webm|mkv|mov|jpe?g|png|webp)$/i.test(job.filename || '');

// ---------------------------------------------------------------- the add-on

export async function setUp(given) {
  hooks = given;
  try { drawAddOn(await api('/api/cleaner')); } catch { /* Settings simply won't offer it */ }
}

function drawAddOn(state) {
  installed = state.installed;
  $('extras').hidden = !state.available;
  $('getCleaner').hidden = installed; $('dropCleaner').hidden = !installed;
  $('getCleaner').textContent = `Get · ${Math.max(1, Math.round(state.size / 1000))} KB`;
  $('cleanerAbout').textContent = installed ? 'Ready. In your Library, press the eraser next to a video or photo.' : "Erases logos, usernames and stickers from videos and photos you've saved.";
  hooks.changed();
}

async function change(method, button) {
  $('cleanerProblem').hidden = true; button.disabled = true;
  if (method === 'POST') button.textContent = 'Getting it';
  try { drawAddOn(await api('/api/cleaner', { method })); }
  catch (error) {
    $('cleanerProblem').textContent = error.message; $('cleanerProblem').hidden = false;
    if (method === 'POST') button.textContent = 'Try again';
  } finally { button.disabled = false; }
}
$('getCleaner').onclick = event => change('POST', event.currentTarget);
$('dropCleaner').onclick = event => change('DELETE', event.currentTarget);

// ----------------------------------------------------------------- open a file

export function openCleaner(job) {
  file = null; boxes = []; time = 0; turn++;
  $('cleanLoading').hidden = false; $('cleaner').hidden = true;
  hooks.show('clean');
  tell('edit', { id: job.id, uri: job.saved.uri, name: job.filename });
  pending = job;
}
let pending = null;

/** The app has handed the file to the engine, or couldn't. */
export function fileReady(message) {
  if (!pending || message.id !== pending.id || hooks.view() !== 'clean') return;
  if (!message.file) { hooks.toast(message.reason || "That file couldn't be opened. It may have been moved or deleted."); return hooks.show('library'); }
  file = { ...JSON.parse(message.file), job: pending };
  pending = null;
  $('cleanTimeBox').hidden = file.photo;
  $('cleanTime').max = file.duration; $('cleanTime').value = time = file.photo ? 0 : Math.min(file.duration / 3, 20);
  $('cleanLoading').hidden = true; $('cleaner').hidden = false;
  $('canvas').style.aspectRatio = `${file.width} / ${file.height}`;
  $('canvas').style.setProperty('--shape', file.width / file.height);
  $('frame').removeAttribute('src');
  draw(); loadFrame();
}

export function closeCleaner() { file = pending = null; boxes = []; turn++; $('frame').removeAttribute('src'); }

// ------------------------------------------------------------------ the picture

let waiting = false, again = false;
/** Shows the frame at the slider; while one loads, only the newest request is kept. */
async function loadFrame() {
  tried = false; drawButtons();
  if (waiting) { again = true; return; }
  waiting = true;
  const mine = turn, next = new Image();
  next.src = `${URLS}${file.id}/frame?t=${time}`;
  try { await next.decode(); if (mine === turn && !tried && !trying) $('frame').src = next.src; } catch { /* the last frame stays */ }
  waiting = false;
  if (again && file) { again = false; loadFrame(); }
}
let slide;
$('cleanTime').oninput = event => { time = Number(event.target.value); clearTimeout(slide); slide = setTimeout(loadFrame, 60); };

// -------------------------------------------------------------------- the boxes

function draw() {
  $('marks').replaceChildren(...boxes.map((box, index) => {
    const mark = make('div', { className: 'mark', tabIndex: 0 });
    mark.setAttribute('role', 'group');
    mark.setAttribute('aria-label', `Marked place ${index + 1}. Arrow keys move it, Shift and arrow keys resize it, Delete removes it.`);
    place(mark, box);
    const close = make('button', { type: 'button', onclick: () => { boxes.splice(index, 1); edited(); draw(); } }, icon('x'));
    close.setAttribute('aria-label', `Remove mark ${index + 1}`);
    mark.append(close, make('i'));
    mark.onkeydown = event => {
      const [dx, dy] = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[event.key] || [];
      if (event.key === 'Delete' && event.target === mark) return close.click();
      if (dx === undefined) return;
      event.preventDefault();
      if (event.shiftKey) { box.w = clamp(box.w + dx * .01, .02, 1 - box.x); box.h = clamp(box.h + dy * .01, .02, 1 - box.y); }
      else { box.x = clamp(box.x + dx * .01, 0, 1 - box.w); box.y = clamp(box.y + dy * .01, 0, 1 - box.h); }
      place(mark, box); edited();
    };
    return mark;
  }));
  drawButtons();
}
const place = (mark, { x, y, w, h }) => Object.assign(mark.style, { left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` });

/** Marks changed, so a finished-looking frame no longer matches them. */
function edited() { if (tried) loadFrame(); else drawButtons(); }

function drawButtons() {
  $('tryClean').disabled = $('runClean').disabled = !boxes.length || trying;
  $('tryClean').textContent = trying ? 'Working' : tried ? 'Show original' : 'Preview';
  $('marks').classList.toggle('tried', tried);
  $('canvas').classList.toggle('working', trying);
  $('cleanHint').textContent = tried ? "This is how it will look. To adjust it, move or resize the box." : boxes.length ? 'Keep the box close to the watermark. If it moves around, mark every place it shows up.' : 'Drag a box around the watermark.';
}

$('canvas').onpointerdown = event => {
  if (event.button || event.target.closest('button') || !file || trying) return;
  event.preventDefault();
  const area = $('canvas').getBoundingClientRect(), at = e => [clamp((e.clientX - area.left) / area.width, 0, 1), clamp((e.clientY - area.top) / area.height, 0, 1)];
  const [startX, startY] = at(event), mark = event.target.closest('.mark'), sizing = event.target.tagName === 'I';
  let index = mark ? [...$('marks').children].indexOf(mark) : -1;
  if (index < 0) {
    if (boxes.length >= 6) return hooks.toast('You can mark up to 6 places at a time');
    index = boxes.push({ x: startX, y: startY, w: 0, h: 0 }) - 1; draw();
  }
  const box = boxes[index], old = { ...box }, node = $('marks').children[index], fresh = !mark;
  $('canvas').setPointerCapture(event.pointerId);
  const move = $('canvas').onpointermove = e => {
    const [x, y] = at(e);
    if (fresh) Object.assign(box, { x: Math.min(x, startX), y: Math.min(y, startY), w: Math.abs(x - startX), h: Math.abs(y - startY) });
    else if (sizing) Object.assign(box, { w: clamp(old.w + x - startX, .02, 1 - old.x), h: clamp(old.h + y - startY, .02, 1 - old.y) });
    else Object.assign(box, { x: clamp(old.x + x - startX, 0, 1 - old.w), y: clamp(old.y + y - startY, 0, 1 - old.h) });
    place(node, box);
  };
  $('canvas').onpointerup = $('canvas').onpointercancel = e => {
    if (e.type === 'pointerup') move(e);   // a slow phone may not have reported the last stretch
    $('canvas').onpointermove = $('canvas').onpointerup = $('canvas').onpointercancel = null;
    if (fresh && (box.w < .015 || box.h < .01)) boxes.splice(index, 1);   // a tap, not a box
    if (JSON.stringify(old) !== JSON.stringify(box)) edited();
    draw();
  };
};
$('addMark').onclick = () => {
  if (boxes.length >= 6) return hooks.toast('You can mark up to 6 places at a time');
  boxes.push({ x: .35, y: .44, w: .3, h: .12 }); edited(); draw(); $('marks').lastElementChild.focus();
};

// ------------------------------------------------------------------------- go

$('tryClean').onclick = async () => {
  if (tried) return loadFrame();
  const mine = turn;
  trying = true; drawButtons();
  try {
    const response = await fetch(`${URLS}${file.id}/preview`, { method: 'POST', body: JSON.stringify({ areas: boxes, t: time }) });
    if (!response.ok) throw new Error((await response.json()).detail);
    const url = URL.createObjectURL(await response.blob()), picture = new Image();
    picture.src = url; await picture.decode();
    if (mine === turn) { $('frame').src = url; tried = true; }
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) { if (mine === turn) hooks.toast(error.message || "The preview didn't work. Try again."); }
  trying = false; drawButtons();
};

$('runClean').onclick = async () => {
  $('runClean').disabled = true;
  try {
    const job = await api(`${URLS}${file.id}/clean`, { body: { areas: boxes } });
    hooks.started(job, file.job);
  } catch (error) { hooks.toast(error.message); drawButtons(); }
};
