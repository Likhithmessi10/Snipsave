<div align="center">

<img src="docs/images/logo.png" width="104" alt="Snipsave logo">

# Snipsave

**Save any video. Or just the good part.**

A free, open-source downloader for YouTube, Instagram, X and more.<br>
Pick the quality, trim the clip, keep the post. No ads, no account, no server.

[![Latest version](https://img.shields.io/github/v/release/Likhithmessi10/Snipsave?style=flat-square&label=version&color=EE3F2B)](https://github.com/Likhithmessi10/Snipsave/releases/latest)
[![Downloads](https://img.shields.io/github/downloads/Likhithmessi10/Snipsave/total?style=flat-square&color=2EA44F)](https://github.com/Likhithmessi10/Snipsave/releases)
[![Stars](https://img.shields.io/github/stars/Likhithmessi10/Snipsave?style=flat-square&color=F5B301)](https://github.com/Likhithmessi10/Snipsave/stargazers)
[![Issues](https://img.shields.io/github/issues/Likhithmessi10/Snipsave?style=flat-square&color=8957E5)](https://github.com/Likhithmessi10/Snipsave/issues)
[![License](https://img.shields.io/badge/license-GPL--3.0-0A7EA4?style=flat-square)](LICENSE)
![Platforms](https://img.shields.io/badge/runs_on-Windows_%7C_Android-1F6FEB?style=flat-square)

[![Download for Windows](https://img.shields.io/badge/Download_for_Windows-0078D4?style=for-the-badge)](https://github.com/Likhithmessi10/Snipsave/releases/latest/download/Snipsave-Setup.exe)
&nbsp;
[![Download for Android](https://img.shields.io/badge/Download_for_Android-2EA44F?style=for-the-badge&logo=android&logoColor=white)](https://github.com/Likhithmessi10/Snipsave/releases/latest/download/Snipsave.apk)

<sub>Windows 10 or 11 (64-bit) &nbsp;·&nbsp; Android 10 or newer</sub>

<br>

<img src="docs/images/hero.webp" width="900" alt="Snipsave on Windows trimming a YouTube video, next to the Android app">

[Features](#features) · [Install](#install) · [How to use it](#how-to-use-it) · [Questions](#questions) · [Build it](#build-it-yourself)

</div>

## Features

| | |
|---|---|
| 🎚️ **Your quality** | Every size the video comes in, up to 4K, with file sizes shown for most |
| ✂️ **Exact clips** | Drag two handles or type the times, preview, and save only that part |
| 📸 **Full-size Instagram** | Photos, reels and whole albums at the largest size Instagram offers |
| 💬 **Keep the post** | Save an X video *inside* its post, or the post itself as an image |
| ⚡ **Quick card** | Copy a link (Windows) or tap Share (Android), and a small card saves it over whatever you're doing |
| 🎵 **MP3** | Take only the sound, from a whole video or a clip |
| 🧽 **Watermark remover** | An optional extra: box a logo, username or sticker, preview, and save a clean copy |
| 📚 **Library** | Find, open and share what you saved |
| 🔄 **Updates itself** | The app tells you when a new version is out and installs it when you agree |
| 🔒 **Private** | Downloads run on your own device. There is no Snipsave server and no tracking |

### What works where

![YouTube](https://img.shields.io/badge/YouTube-FF0033?style=for-the-badge&logo=youtube&logoColor=white)
![Instagram](https://img.shields.io/badge/Instagram-E4405F?style=for-the-badge&logo=instagram&logoColor=white)
![X](https://img.shields.io/badge/X-000000?style=for-the-badge&logo=x&logoColor=white)
![More sites](https://img.shields.io/badge/and_more-6A6871?style=for-the-badge)

| | Whole video | Clip | MP3 | Photos | Post with its text |
|---|:-:|:-:|:-:|:-:|:-:|
| **YouTube** | ✅ | ✅ | ✅ | | |
| **Instagram** | ✅ | ✅ | ✅ | ✅ | |
| **X** | ✅ | ✅ | ✅ | ✅ | ✅ |
| **Other sites** | ✅ | ✅ | ✅ | | |

Many other public video sites work too, through [yt-dlp](https://github.com/yt-dlp/yt-dlp).

## Install

### Windows

1. Download **[Snipsave-Setup.exe](https://github.com/Likhithmessi10/Snipsave/releases/latest/download/Snipsave-Setup.exe)** and open it. It needs no administrator rights.
2. If Windows says *"Windows protected your PC"*, choose **More info**, then **Run anyway**. This appears because the
   installer isn't signed with a paid certificate.

### Android

1. Download **[Snipsave.apk](https://github.com/Likhithmessi10/Snipsave/releases/latest/download/Snipsave.apk)** on your phone and open it.
2. Allow installs from your browser when Android asks.

If your phone says the app isn't compatible, use [the version for older phones](https://github.com/Likhithmessi10/Snipsave/releases/latest/download/Snipsave-old-phones.apk).

## How to use it

1. **Copy** the link of a video or post. On Android you can also tap **Share** and pick Snipsave.
2. **Paste** it into Snipsave. On Windows, Ctrl+V works anywhere in the window, and you can drop links on it.
3. **Choose** the quality, trim it if you like, and save.

### Save without opening Snipsave

- **Windows:** turn on *Watch for copied links* under **Settings**, and a small card appears by itself when you copy a
  YouTube, Instagram or X link. Closing the window keeps
  Snipsave in the tray; right-click its icon and choose **Quit** to stop it.
- **Android:** tap **Share** in any app and pick **Snipsave**. The same card opens over the app you're in, with no special
  permissions.

Under **Settings**, choose what happens for each site: *ask me*, or save at once your way, such as every X link as the video in its post
at 1080p.

| | Files are saved in |
|---|---|
| **Windows** | `Downloads\Snipsave` |
| **Android** | `Movies`, `Music` or `Pictures`, in a `Snipsave` folder |

### Remove a watermark

This is optional and not part of the app until you ask for it: under **Settings**, press **Get** next to *Watermark
remover* (a download of about 60 MB). Then press the eraser next to a video or photo in your **Library**, drag a box
around each watermark, and press **Preview** to see the result before saving. Your original stays as it is.

It compares frames to find the exact shape of the mark, then an AI model on your device paints what was behind it; nothing is
uploaded. Text and small logos come out best. What a big sticker covered can only be guessed, so faces and detail behind one
won't be the real thing. It takes a while: from a few times the length of a calm video on a computer to much longer for busy
scenes on a phone. Use it on your own videos, or ones you have permission to edit.

## Questions

<details>
<summary><b>How do updates work?</b></summary>

Snipsave looks for a new version when you open it. Android also checks once a day in the background, and Windows every few
hours while the app is open. You see what changed and choose when to update. Your Library stays.
Android versions before 1.3 can't do this, so install the newest one over them once.
</details>

<details>
<summary><b>Does it read everything I copy?</b></summary>

No. It's off until you turn it on, and copied text that isn't a single YouTube, Instagram or X link is ignored on the
spot. Nothing copied is stored or sent anywhere, except to look up the link you save. On Android, Snipsave doesn't watch
what you copy at all.
</details>


<details>
<summary><b>Can it save private posts or stories?</b></summary>

No. Only public posts and videos can be saved.
</details>

<details>
<summary><b>Why does a 4K file not play?</b></summary>

Above 1080p, YouTube only offers newer video formats that some players can't open. Choose 1080p, or save a clip: clips are
converted to a format that plays almost everywhere. On phones, YouTube clips are limited to 1080p.
</details>

<details>
<summary><b>Does it contact anyone else?</b></summary>

It talks to the site you paste a link from, to GitHub for new versions and the watermark remover, and to PyPI to keep yt-dlp current. Details of X posts
come from the free service `api.fxtwitter.com`.
</details>

<details>
<summary><b>Is there an iPhone or Mac version?</b></summary>

Not as an app. You can [run Snipsave as a website](docs/website.md) and open that from any device.
</details>

<details>
<summary><b>Something went wrong. What now?</b></summary>

[Open an issue](https://github.com/Likhithmessi10/Snipsave/issues) with the link you tried and the message you saw. On Windows, the log is in
`%LOCALAPPDATA%\Snipsave\log.txt`.
</details>

## Build it yourself

![Python](https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white)
![JavaScript](https://img.shields.io/badge/JavaScript-F7DF1E?style=flat-square&logo=javascript&logoColor=black)
![C#](https://img.shields.io/badge/C%23-512BD4?style=flat-square)
![Java](https://img.shields.io/badge/Java-E76F00?style=flat-square)
![FFmpeg](https://img.shields.io/badge/FFmpeg-007808?style=flat-square&logo=ffmpeg&logoColor=white)

- [Building and releasing the apps](docs/releasing.md)
- [Running Snipsave as a website](docs/website.md)

Found a bug or have an idea? [Issues](https://github.com/Likhithmessi10/Snipsave/issues) and pull requests are welcome.

## Please use it fairly

Save only what you own or have permission to keep. Copyright still applies, and downloading may be against a site's terms.
Snipsave isn't connected to YouTube, Instagram or X.

## License

Snipsave is free software under the [GNU General Public License v3.0](LICENSE). You may use, change and share it. If you
share a changed version, share its source under the same license.

## Thanks

Built on [yt-dlp](https://github.com/yt-dlp/yt-dlp), [FFmpeg](https://ffmpeg.org), [QuickJS-ng](https://github.com/quickjs-ng/quickjs) and
[youtubedl-android](https://github.com/JunkFood02/youtubedl-android). The watermark remover uses
[LaMa](https://github.com/advimman/lama) (Apache 2.0) and [ONNX Runtime](https://onnxruntime.ai) (MIT). The apps include FFmpeg and youtubedl-android, which are under
the GPL-3.0 license. The film in the pictures is [Big Buck Bunny](https://peach.blender.org), © Blender Foundation, CC BY 3.0.

<div align="center">
<br>

**If Snipsave is useful to you, a ⭐ helps others find it.**

</div>
