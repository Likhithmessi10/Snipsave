# Running Snipsave as a website

The apps don't need any of this. Browsers get a full website with the downloader at the top; both apps show the plain
page. All of them share `web/`, and website-only parts live in `web/site.css`, `web/site.js` and `web/site/`.

## Run it on a PC

Needs Python 3.10+ (3.12 recommended), ffmpeg 8 or newer, and Node or Deno.

```powershell
powershell -ExecutionPolicy Bypass -File start.ps1
```

Add `-Lan` for phones on the same Wi-Fi, or `-Public` for an `https://` address that works anywhere.
Anyone who has the address can use it.

**Python 3.10 is being dropped by yt-dlp.** Once it is, updates stop and YouTube will break soon after.
Install Python 3.12, delete `server\.venv`, and run `start.ps1` again.

## Install it on phones

Installing needs an `https://` address (`-Public`, or Tailscale below).

- **Android:** open the address in Chrome and tap *Install app*. Snipsave then also appears in the
  Share menu of YouTube, X and Instagram.
- **iPhone:** open it in Safari, tap Share, then *Add to Home Screen*. Finished videos
  download to the Files app; open one and tap Share to put it in Photos.

A store app isn't a free option: Apple charges a yearly developer fee, and both stores reject
YouTube downloaders.

## Deploy it

The website and the download engine run together in one container, so the host must run Docker.

1. Push this folder to GitHub. `.gitignore` leaves out the signing key, cookies and the APKs.
2. On your host, create a web service from that repository and choose Docker. Nothing else needs building.
3. No settings are needed. Anyone who opens the site can download.
4. Open `/api/health` on your address. It should answer `{"ok":true}`.
5. Try one YouTube link. If it is refused, the host is blocked: see the table below.

The Android section appears by itself once a release is published, and always offers the newest one.

### Nothing is stored

The server passes each file on to the visitor while it arrives, so it needs no disk space and keeps no copies.
YouTube's separate picture and sound are joined on the way through. Traffic counts twice, once in and once
out, so check your host's monthly allowance: one hour at 1080p is roughly 1 to 2 GB each way. Clips and
videos inside posts also use the processor while they run.

## Free hosting

YouTube blocks most cloud servers ("confirm you're not a bot") and accepts home connections, so where
the server runs matters more than which company hosts it.

| Option | Cost | YouTube | Notes |
|---|---|---|---|
| **Your PC + Tailscale Funnel** (recommended) | Free | Works | Address never changes. PC must be on. |
| Your PC + `start.ps1 -Public` | Free | Works | No account. Address changes on every start. |
| Oracle Cloud Always Free | Free, card needed | Usually blocked | Always on. Use the Dockerfile. |
| Render free plan | Free | Usually blocked | Sleeps after 15 min, small monthly bandwidth. Use the Dockerfile. |

Static hosts (Vercel, Netlify, GitHub Pages) can't run this: it needs ffmpeg and long downloads.

### Tailscale Funnel

1. Install Tailscale and sign in.
2. Run `start.ps1`.
3. In a second window run `tailscale funnel 8000`. It prints your permanent `https://….ts.net` address.

### Docker

```
docker build -t snipsave .
docker run -p 8000:8000 snipsave
```


## Private posts

Some Instagram, X and Vimeo links need a signed-in account. Export that site's cookies to a
`cookies.txt` file and set `COOKIES_FILE` to its path before starting. This covers videos handled by
yt-dlp, not private Instagram photos. Cookies are as good as a password: never share the file, and prefer
a spare account, since sites may restrict accounts used this way.

## Settings (environment variables)

| Name | Default | Meaning |
|---|---|---|
| `COOKIES_FILE` | none | Cookies for signed-in downloads |
| `MAX_DOWNLOADS` | 8 | Downloads the whole site runs at once |
| `PER_VISITOR` | 3 | Downloads one visitor can run at once |
