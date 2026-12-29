# Snipsave

Save videos, clips and posts from YouTube, X, Instagram and the other sites yt-dlp supports.
Browsers get a full website with the downloader at the top. The Android app and copies installed from the
browser show the plain app instead. Both are the same page in `web/`; website-only parts live in
`web/site.css`, `web/site.js` and `web/site/`.

| Source | What you can save |
|---|---|
| YouTube | Whole video at a chosen quality (up to 4K), an exact clip, or MP3 |
| X | The video, original-size photos, the video inside its post, or the post as an image |
| Instagram | Reels, photos and albums at the largest size Instagram serves |
| Other sites | Whole video, clip or MP3 |

## Run it on Windows

Needs Python 3.10+ (3.12 recommended), ffmpeg 8 or newer, and Node or Deno.

```powershell
powershell -ExecutionPolicy Bypass -File start.ps1
```

Add `-Lan` for phones on the same Wi-Fi, or `-Public` for an `https://` address that works anywhere.
Anyone who has the address can use it.

**Python 3.10 is being dropped by yt-dlp.** Once it is, updates stop and YouTube will break soon after.
Install Python 3.12, delete `server\.venv`, and run `start.ps1` again.

## Android app

Get it from the [latest release](https://github.com/Likhithmessi10/Snapsave/releases/latest).
`Snipsave.apk` is a complete app: the download engine runs on the phone, so no PC or server is needed.
Use `Snipsave-old-phones.apk` only if a phone says the first one isn't compatible. Android 10 or newer.

1. Copy the APK to the phone and open it.
2. Allow installs from that app (Files, WhatsApp, Drive…) when Android asks.
3. In YouTube, X or Instagram, tap Share and pick Snipsave, or paste a link.

From version 1.3 the app looks for new versions when it opens and once a day in the background. It shows
what changed and an Update button; the person confirms and Android installs it over the old one, keeping the
Library. Version 1.2 and older can't do this, so install 1.3 over them by hand once.

The Library tab lists the last 60 saved items. Removing one there keeps its file. Private Instagram posts
and stories can't be saved.

Files go to Movies, Music or Pictures, in a `Snipsave` folder. The app updates its yt-dlp engine from PyPI
by itself, at most once a day. YouTube clips are limited to 1080p on phones; whole videos are not.

### Release an update

Needs Android Studio, on the PC that has `android/signing/`.

1. Fix the bug, then build the next version. The notes are what users will read:

   ```powershell
   powershell -ExecutionPolicy Bypass -File build-apk.ps1 -Version 1.4 -Notes "Fixed Instagram albums"
   ```
2. Commit and push the code.
3. Open the link the script prints, drop in all three files from the `release` folder
   (`Snipsave.apk`, `Snipsave-old-phones.apk`, `update.json`) and press **Publish release**.

Phones offer the update from then on, and the website's download button serves it too. Pushing code alone
doesn't notify anyone. Keep the tag the page suggests, and don't tick "pre-release": phones only see the
release GitHub marks as latest. Don't rename the repository or make it private, or installed apps stop
finding updates.

**Back up `android/signing/`** somewhere private. Without that key phones refuse updates, and everyone would
have to uninstall first. Never share or commit it; `.gitignore` keeps it out.

The app includes youtubedl-android and ffmpeg (GPL-3.0). If you give the APK to others, offer them the source too.

## Install the web version on phones

Installing needs an `https://` address (`-Public`, or Tailscale below).

- **Android:** open the address in Chrome and tap *Install app*. Snipsave then also appears in the
  Share menu of YouTube, X and Instagram.
- **iPhone:** open it in Safari, tap Share, then *Add to Home Screen*. Finished videos
  download to the Files app; open one and tap Share to put it in Photos.

A store app isn't a free option: Apple charges a yearly developer fee, and both stores reject
YouTube downloaders.

## Deploy the website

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

## Tests

```
cd server
.venv\Scripts\python -m pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest            # offline
.venv\Scripts\python tests\live_check.py  # real downloads; start the server first
```

## Good to know

- Clips are re-encoded to H.264 so they start and end exactly where you chose and play everywhere.
- Above 1080p YouTube only offers VP9/AV1. Those files may not play in iPhone Photos.
- X post details come from the free third-party service `api.fxtwitter.com`. If it is down, only the
  plain video can be saved. Quoted posts aren't drawn in the post image.
- Downloading may break a site's terms, and copyright still applies. Save only what you own or have
  permission to keep. An open public site can receive takedown requests, and some hosts forbid downloaders.
