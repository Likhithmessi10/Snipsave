// The website around the downloader. Does nothing inside the installed app.
import { drawCard } from './card.js';
import { formatTime } from './time.js';

const $ = id => document.getElementById(id);
if (document.documentElement.classList.contains('site')) {
  // Section links also work from a post or the library.
  for (const link of document.querySelectorAll('a[href^="#"]')) link.addEventListener('click', () => {
    if (document.body.dataset.view !== 'home') document.querySelector('.brand[data-go]').click();
  });

  // The film strip: a toy version of the trimmer. The film is 9:56 long.
  const start = $('demoStart'), end = $('demoEnd'), film = $('film'), LENGTH = 596;
  const draw = moved => {
    const gap = 40;
    if (moved === start && +start.value > end.value - gap) start.value = end.value - gap;
    if (moved === end && +end.value < +start.value + gap) end.value = +start.value + gap;
    film.style.setProperty('--a', start.value / 1000);
    film.style.setProperty('--b', end.value / 1000);
    const [a, b] = [start, end].map(input => Math.round(input.value / 1000 * LENGTH));
    start.setAttribute('aria-valuetext', formatTime(a)); end.setAttribute('aria-valuetext', formatTime(b));
    $('demoTime').textContent = `${formatTime(a)} to ${formatTime(b)}`;
  };
  start.oninput = () => draw(start); end.oninput = () => draw(end);
  draw();

  // A sample post, drawn by the same code that makes the real ones.
  const dark = matchMedia('(prefers-color-scheme: dark)');
  const post = async () => {
    const { canvas } = await drawCard(
      { name: 'Your friend', handle: 'yourfriend', text: 'He actually made the jump.', replies: 48, retweets: 312, likes: 2900, views: 41000, timestamp: 1766900000 },
      '/site/avatar.webp', { type: 'video', width: 1280, height: 720, poster: '/site/post.webp' }, { dark: dark.matches });
    canvas.setAttribute('role', 'img'); canvas.setAttribute('aria-label', 'A sample post with a video playing inside it');
    $('samplePost').replaceChildren(canvas);
  };
  new IntersectionObserver((seen, watcher) => { if (seen.some(entry => entry.isIntersecting)) { watcher.disconnect(); post(); dark.addEventListener('change', post); } }, { rootMargin: '600px' }).observe($('samplePost'));

  // Offer the Android app only once a version is published.
  fetch('/api/app').then(r => r.json()).then(({ files = {} }) => {
    const size = files['snipsave.apk'];
    if (!size) throw 0;
    $('appSize').textContent = `Free, ${Math.round(size / 1e6)} MB`;
    $('oldApp').hidden = !files['snipsave-old-phones.apk'];
  }).catch(() => { for (const part of document.querySelectorAll('[data-apk]')) part.hidden = true; });
}
