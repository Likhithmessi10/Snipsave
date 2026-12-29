/** "1:02:03.5", "2:03", "95" or "1h2m3s" -> seconds, or null if unreadable. */
export function parseTime(text) {
  const value = text.trim().toLowerCase().replace(',', '.');
  const units = value.match(/^(?:(\d+)h)?\s*(?:(\d+)m)?\s*(?:(\d+(?:\.\d+)?)s)?$/);
  if (value && units) return (+units[1] || 0) * 3600 + (+units[2] || 0) * 60 + (+units[3] || 0);
  if (!/^\d+(:\d{1,2}){0,2}(\.\d+)?$/.test(value)) return null;
  return value.split(':').reduce((total, part) => total * 60 + Number(part), 0);
}

/** Seconds -> "2:03" or "1:02:03.5"; tenths only when present. */
export function formatTime(seconds) {
  const tenths = Math.round(seconds * 10);
  const whole = Math.floor(tenths / 10), rest = tenths % 10;
  const h = Math.floor(whole / 3600), m = Math.floor(whole / 60) % 60, s = whole % 60;
  const pad = n => String(n).padStart(2, '0');
  return (h ? `${h}:${pad(m)}` : m) + ':' + pad(s) + (rest ? '.' + rest : '');
}
