"""Turn a pasted link into one normalised description of what can be downloaded.

Every item is either
  * "ytdlp"  - yt-dlp picks and fetches the streams (YouTube, reels, ~1800 other sites)
  * "direct" - we already hold plain file URLs (tweets, Instagram posts)
Media URLs stay on the server: clients refer to items by probe id and index.
"""
from __future__ import annotations

import copy
import html
import ipaddress
import json
import os
import re
import shutil
import socket
import threading
import time
import uuid
from urllib.parse import parse_qs, urlparse

import httpx
import yt_dlp

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")
PROBE_TTL = 45 * 60
URL_RE = re.compile(r"https?://[^\s<>\"']+")


class SourceError(Exception):
    """A failure whose message is safe and useful to show to the user."""


# ---------------------------------------------------------------- link parsing

def clean_url(text: str) -> str:
    """Accept a bare link or shared text that contains one."""
    text = (text or "").strip()
    match = URL_RE.search(text)
    if match:
        return match.group(0).rstrip(").,;")
    if re.match(r"^[\w-]+(\.[\w-]+)+/\S+$", text):
        return "https://" + text
    raise SourceError("That doesn't look like a link. Paste the full address of the post or video.")


def _host(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return re.sub(r"^(www|m|mobile|music)\.", "", host)


def check_public(url: str) -> None:
    """Refuse links into the server's own network. Known sites skip the lookup."""
    if platform_of(url) != "other":
        return
    try:
        found = socket.getaddrinfo(urlparse(url).hostname or "", None)
    except (OSError, UnicodeError) as exc:
        raise SourceError("That site can't be found. Check the link.") from exc
    if any(not ipaddress.ip_address(entry[4][0].split("%")[0]).is_global for entry in found):
        raise SourceError("That link points to a private network, so it can't be opened.")


def platform_of(url: str) -> str:
    host = _host(url)
    if host in ("youtube.com", "youtu.be", "youtube-nocookie.com"):
        return "youtube"
    if host in ("twitter.com", "x.com", "fxtwitter.com", "vxtwitter.com", "fixupx.com"):
        return "twitter"
    if host in ("instagram.com", "instagr.am"):
        return "instagram"
    return "other"


def tweet_id(url: str) -> str | None:
    match = re.search(r"/status(?:es)?/(\d+)", urlparse(url).path)
    return match.group(1) if match else None


def instagram_code(url: str) -> str | None:
    match = re.search(r"/(?:p|reel|reels|tv)/([\w-]+)", urlparse(url).path)
    return match.group(1) if match else None


def start_offset(url: str) -> int:
    """Seconds from a YouTube ?t=1h2m3s / ?t=90 link."""
    value = (parse_qs(urlparse(url).query).get("t") or [""])[0]
    match = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s?)?", value)
    if not match:
        return 0
    h, m, s = (int(g or 0) for g in match.groups())
    return h * 3600 + m * 60 + s


# ---------------------------------------------------------------------- yt-dlp

def ydl_options(**extra) -> dict:
    options = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "playlist_items": "1",
        "socket_timeout": 20,
        "retries": 5,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 4,
        # The generic extractor would fetch any address it is given, including
        # ones on the host's own network. Only recognised sites are allowed.
        "allowed_extractors": ["default", "-generic"],
        "js_runtimes": {name: {} for name in ("deno", "node") if shutil.which(name)},
    }
    # The Android app ships its own copies of these programs.
    if os.environ.get("QUICKJS"):
        options["js_runtimes"] = {}
    if os.environ.get("FFMPEG"):
        options["ffmpeg_location"] = os.environ["FFMPEG"]
    cookies = os.environ.get("COOKIES_FILE")
    if cookies and os.path.isfile(cookies):
        options["cookiefile"] = cookies
    options.update(extra)
    return options


def format_options(height: int | None) -> dict:
    """Best stream at or below `height`, preferring H.264/AAC, which plays everywhere.

    YouTube only has H.264 up to 1080p; above that this falls through to VP9/AV1.
    """
    res = f"res:{height}" if height else "res"
    return {
        "format": "bv*+ba/b",
        "format_sort": [res, "vcodec:h264", "acodec:aac", "proto"],
        "merge_output_format": "mp4",
    }


def clip_options(platform: str, height: int | None, audio_only: bool = False) -> dict:
    """Streams ffmpeg can seek in.

    YouTube answers 403 when its plain files are read from the middle, so clips
    use its segmented (HLS) streams, which also fetch only the part needed.
    """
    options = {"format": "ba/b"} if audio_only else format_options(height)
    if platform == "youtube":
        hls = "[protocol^=m3u8]"
        # ffmpeg 7 (the Android build) can't read the VP9 used above 1080p here.
        codec = "[vcodec^=avc1]" if os.environ.get("OLD_FFMPEG") else ""
        first = f"ba{hls}" if audio_only else f"bv*{hls}{codec}+ba{hls}"
        options["format"] = f"{first}/{options['format']}"
    return options


def friendly_error(exc: Exception) -> str:
    if isinstance(exc, OSError) and exc.errno == 28:
        return "There isn't enough free space to save this."
    if isinstance(exc, OSError) and exc.filename:
        return "The file couldn't be saved. Try again."
    text = re.sub(r"\x1b\[[0-9;]*m", "", str(exc))
    low = text.lower()
    if "not a bot" in low:
        return ("YouTube is asking this internet connection to prove it isn't a bot. Try again in a "
                "few minutes, or switch between Wi-Fi and mobile data. Cloud servers are often blocked.")
    if "unsupported url" in low or "no suitable extractor" in low:
        return "This site or type of link isn't supported."
    if "no video could be found in this tweet" in low:
        return "That post has no photo or video, or it isn't public."
    if "private" in low:
        return "This post is private, so it can't be saved."
    if any(s in low for s in ("login", "log in", "sign in", "cookies", "rate-limit")):
        return "This post is private or needs a login, so it can't be saved."
    if "drm" in low:
        return "This video is DRM-protected and can't be downloaded."
    if "unavailable" in low or "not found" in low or "404" in low or "does not exist" in low:
        return "That video or post isn't available. It may have been deleted."
    text = re.sub(r"^ERROR:\s*(\[[^\]]+\]\s*)?", "", text).split("; please report")[0]
    return text[:240] or "Something went wrong reading that link."


_needs_js: set[str] = set()


def js_options(url: str) -> dict:
    """On phones QuickJS costs ten seconds or more per video, and YouTube normally
    offers the same formats without it. Use it only for links that failed without."""
    path = os.environ.get("QUICKJS")
    return {"js_runtimes": {"quickjs": {"path": path}}} if path and url in _needs_js else {}


def extract(url: str, **extra) -> dict:
    try:
        return _extract(url, **js_options(url), **extra)
    except SourceError:
        if not os.environ.get("QUICKJS") or platform_of(url) != "youtube" or url in _needs_js:
            raise
        _needs_js.add(url)
        try:
            return _extract(url, **js_options(url), **extra)
        except SourceError:
            _needs_js.discard(url)
            raise


def _extract(url: str, **extra) -> dict:
    try:
        with yt_dlp.YoutubeDL(ydl_options(**extra)) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.YoutubeDLError as exc:
        raise SourceError(friendly_error(exc)) from exc
    if info and info.get("entries") is not None:
        info = next((e for e in info["entries"] if e), None)
    if not info:
        raise SourceError("No video found at that link.")
    return info


def reselect(probe: dict, **extra) -> dict | None:
    """Pick formats from what the lookup already found, which saves asking the site again."""
    known = probe.get("raw")
    if not known or time.time() - probe.get("created", 0) > 1800:
        return None
    try:
        with yt_dlp.YoutubeDL(ydl_options(**extra)) as ydl:
            fresh = {k: v for k, v in known.items() if not k.startswith("requested_")}
            return ydl.process_ie_result(copy.deepcopy(fresh), download=False)
    except Exception:  # noqa: BLE001 - only a shortcut
        return None


def _short_side(fmt: dict) -> int | None:
    width, height = fmt.get("width"), fmt.get("height")
    return min(width, height) if width and height else height


def quality_list(info: dict) -> list[dict]:
    """Available resolutions, largest first, with a size estimate where possible."""
    duration = info.get("duration") or 0

    def size(fmt: dict) -> float:
        return (fmt.get("filesize") or fmt.get("filesize_approx")
                or (fmt.get("tbr") or 0) * 125 * duration)

    formats = info.get("formats") or [info]
    audio = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") not in (None, "none")]
    audio_size = max((size(f) for f in audio), default=0)
    best: dict[int, tuple] = {}
    for fmt in formats:
        side = _short_side(fmt)
        if not side or fmt.get("vcodec") == "none" or fmt.get("ext") == "mhtml":
            continue
        codec = fmt.get("vcodec") or ""
        h264 = codec.startswith(("avc", "h264")) or not codec
        plain = str(fmt.get("protocol", "")).startswith("http") and "dash" not in str(fmt.get("protocol"))
        total = size(fmt) + (audio_size if fmt.get("acodec") == "none" else 0)
        rank = (h264, plain, total)
        if side not in best or rank > best[side][0]:
            best[side] = (rank, {"height": side, "size": int(total) or None, "h264": h264})
    return [best[side][1] for side in sorted(best, reverse=True)]


def _preview_stream(info: dict) -> dict | None:
    """A single file with sound that a <video> tag can play."""
    candidates = [
        f for f in info.get("formats") or [info]
        if f.get("url") and f.get("protocol") in ("https", "http") and f.get("ext") == "mp4"
        and f.get("vcodec") != "none" and f.get("acodec") != "none"
    ]
    if not candidates:
        return None
    small = [f for f in candidates if (_short_side(f) or 0) <= 720]
    chosen = max(small or candidates, key=lambda f: _short_side(f) or 0)
    return {"url": chosen["url"], "headers": chosen.get("http_headers") or {}}


def probe_ytdlp(url: str, platform: str) -> dict:
    info = extract(url)
    if info.get("is_live") or info.get("live_status") == "is_upcoming":
        raise SourceError("Live streams can't be downloaded until they finish.")
    qualities = quality_list(info)
    return {
        "raw": None if os.environ.get("QUICKJS") else info,
        "platform": platform,
        "site": {"youtube": "YouTube", "twitter": "X", "instagram": "Instagram"}.get(platform)
                or info.get("extractor_key") or "",
        "title": info.get("title") or "video",
        "author": info.get("uploader") or info.get("channel") or "",
        "thumb": info.get("thumbnail"),
        "youtube_id": info.get("id") if platform == "youtube" else None,
        "start_at": start_offset(url) if platform == "youtube" else 0,
        "items": [{
            "source": "ytdlp",
            "type": "video" if qualities else "audio",
            "thumb": info.get("thumbnail"),
            "duration": info.get("duration"),
            "width": info.get("width"),
            "height": info.get("height"),
            "qualities": qualities,
            "preview": _preview_stream(info),
        }],
    }


# --------------------------------------------------------------------- X posts

def probe_tweet(url: str) -> dict:
    status = tweet_id(url)
    if not status:
        raise SourceError("Open the post itself and copy its link; it should contain /status/.")
    try:
        response = httpx.get(f"https://api.fxtwitter.com/status/{status}", timeout=20,
                             headers={"User-Agent": "video-downloader/1.0"}, follow_redirects=True)
        tweet = response.json().get("tweet")
    except (httpx.HTTPError, ValueError):
        tweet = None
    if not tweet:
        # Metadata service down or post restricted: the video alone may still work.
        return probe_ytdlp(f"https://x.com/i/status/{status}", "twitter")
    return parse_tweet(tweet)


def parse_tweet(tweet: dict) -> dict:
    items = []
    for media in (tweet.get("media") or {}).get("all") or []:
        if media.get("type") == "photo":
            source = media["url"].split("?")[0]
            items.append({
                "source": "direct", "type": "image",
                "url": source + "?name=orig", "thumb": source + "?name=small",
                "width": media.get("width"), "height": media.get("height"),
            })
        elif media.get("type") in ("video", "gif"):
            items.append(_tweet_video(media))
    author = tweet.get("author") or {}
    text = tweet.get("text") or ""
    return {
        "platform": "twitter",
        "site": "X",
        "title": text.split("\n")[0][:90] or f"Post by {author.get('name', 'X user')}",
        "author": author.get("name") or "",
        "thumb": items[0]["thumb"] if items else author.get("avatar_url"),
        "avatar": (author.get("avatar_url") or "").replace("_normal.", "_200x200.") or None,
        "items": items,
        "tweet": {
            "name": author.get("name") or "",
            "handle": author.get("screen_name") or "",
            "verified": bool((author.get("verification") or {}).get("verified")),
            "text": text,
            "timestamp": tweet.get("created_timestamp"),
            "likes": tweet.get("likes"),
            "retweets": tweet.get("retweets"),
            "replies": tweet.get("replies"),
            "views": tweet.get("views"),
        },
    }


def _tweet_video(media: dict) -> dict:
    duration = media.get("duration") or 0
    variants = {}
    for variant in media.get("formats") or []:
        if variant.get("container") != "mp4":
            continue
        match = re.search(r"/(\d+)x(\d+)/", variant["url"])
        side = min(map(int, match.groups())) if match else min(media["width"], media["height"])
        bitrate = variant.get("bitrate") or 0
        if side not in variants or bitrate > variants[side]["bitrate"]:
            variants[side] = {"height": side, "url": variant["url"], "bitrate": bitrate,
                              "size": int(bitrate / 8 * duration) or None, "h264": True}
    if not variants:
        side = min(media["width"], media["height"])
        variants[side] = {"height": side, "url": media["url"], "bitrate": 0, "size": None, "h264": True}
    ordered = [variants[side] for side in sorted(variants, reverse=True)]
    middle = next((v for v in ordered if v["height"] <= 720), ordered[-1])
    return {
        "source": "direct", "type": "video", "thumb": media.get("thumbnail_url"),
        "duration": duration or None, "width": media.get("width"), "height": media.get("height"),
        "variants": ordered,
        "qualities": [{k: v[k] for k in ("height", "size", "h264")} for v in ordered],
        "preview": {"url": middle["url"], "headers": {}},
    }


# ------------------------------------------------------------------- Instagram

def resolve_share(url: str) -> str:
    """instagram.com/share/... links hide the real address behind a redirect."""
    try:
        with httpx.stream("GET", url, timeout=20, follow_redirects=True,
                          headers={"User-Agent": "facebookexternalhit/1.1"}) as response:
            final = str(response.url)
            if "/share/" not in urlparse(final).path:
                return final
            page = response.read().decode("utf-8", "replace")
    except httpx.HTTPError:
        return url
    match = re.search(r'https://www\.instagram\.com/(?:[\w.]+/)?(?:p|reel|tv)/[\w-]+', html.unescape(page))
    return match.group(0) if match else ""


def probe_instagram(url: str) -> dict:
    if urlparse(url).path.startswith("/share/"):
        url = resolve_share(url)
    if "/stories/" in url:
        raise SourceError("Instagram only shows stories to signed-in accounts, so they can't be saved.")
    code = instagram_code(url)
    if not code:
        raise SourceError("Copy the link of a single Instagram post or reel (it contains /p/ or /reel/).")
    parsed = _instagram_embed(code) or _instagram_embed(code)  # it sometimes answers with an empty page
    if parsed and parsed["items"] and not (len(parsed["items"]) == 1 and parsed["items"][0]["type"] == "video"):
        return parsed
    # Single videos: yt-dlp sees higher resolutions than the embed page does.
    try:
        return probe_ytdlp(f"https://www.instagram.com/p/{code}/", "instagram")
    except SourceError:
        if parsed and parsed["items"]:
            return parsed
        raise


def _instagram_embed(code: str) -> dict | None:
    try:
        page = httpx.get(f"https://www.instagram.com/p/{code}/embed/captioned/", timeout=20,
                         headers={"User-Agent": "Mozilla/5.0"}, follow_redirects=True).text
    except httpx.HTTPError:
        return None
    return parse_embed_page(page)


def parse_embed_page(page: str) -> dict | None:
    match = re.search(r'"contextJSON":("(?:[^"\\]|\\.)*")', page)
    try:
        context = json.loads(json.loads(match.group(1))) if match else {}
    except ValueError:
        context = {}
    media = (context.get("gql_data") or {}).get("shortcode_media")
    return parse_instagram(media) if media else parse_instagram_photo(page)


def parse_instagram_photo(page: str) -> dict | None:
    """Single photos come without the data block; the picture is only in the markup."""
    tag = re.search(r'<img[^>]*class="EmbeddedMediaImage"[^>]*>', page)
    if not tag or 'data-media-type="GraphVideo"' in page:
        return None
    source = re.search(r'\ssrc="([^"]+)"', tag.group(0))
    choices = re.search(r'srcset="([^"]+)"', tag.group(0))
    sizes = [(int(width), html.unescape(link)) for link, width in
             re.findall(r'(https://[^\s"]+) (\d+)w', choices.group(1) if choices else "")]
    if not sizes and not source:
        return None
    # max() keeps the first of equal widths, which is the uncropped one.
    width, largest = max(sizes, key=lambda s: s[0]) if sizes else (None, html.unescape(source.group(1)))
    preview = next((link for w, link in sizes if w == 720), largest)
    owner = re.search(r'class="(?:UsernameText|CaptionUsername)"[^>]*>([^<]+)', page)
    owner = html.unescape(owner.group(1)).strip() if owner else ""
    caption = re.search(r'<div class="Caption">(.*?)(?:<div class="CaptionComments">|</div>)', page, re.S)
    text = ""
    if caption:
        body = re.sub(r'<a class="CaptionUsername".*?</a>', "", caption.group(1), flags=re.S)
        body = re.sub(r"<br\s*/?>", "\n", body)
        text = html.unescape(re.sub(r"<[^>]+>", "", body)).strip()
    return {
        "platform": "instagram", "site": "Instagram",
        "title": text.split("\n")[0][:90] or f"Post by {owner or 'Instagram user'}",
        "author": owner, "thumb": preview,
        "items": [{"source": "direct", "type": "image", "url": largest, "thumb": preview,
                   "width": width, "height": None}],
    }


def parse_instagram(media: dict) -> dict:
    edges = (media.get("edge_sidecar_to_children") or {}).get("edges") or []
    nodes = [edge["node"] for edge in edges] or [media]
    items = []
    for node in nodes:
        size = node.get("dimensions") or {}
        largest = max(node.get("display_resources") or [], key=lambda r: r.get("config_width") or 0,
                      default={"src": node.get("display_url")})
        item = {"source": "direct", "thumb": node.get("display_url") or largest["src"],
                "width": size.get("width"), "height": size.get("height")}
        if node.get("is_video"):
            if not node.get("video_url"):
                continue
            side = min(size.get("width") or 720, size.get("height") or 720)
            variant = {"height": side, "size": None, "h264": True}
            item.update(type="video", duration=node.get("video_duration"),
                        variants=[{**variant, "url": node["video_url"]}], qualities=[variant],
                        preview={"url": node["video_url"], "headers": {}})
        else:
            item.update(type="image", url=largest["src"])
        items.append(item)
    captions = (media.get("edge_media_to_caption") or {}).get("edges") or []
    owner = (media.get("owner") or {}).get("username") or ""
    caption = captions[0]["node"]["text"] if captions else ""
    return {
        "platform": "instagram", "site": "Instagram",
        "title": caption.split("\n")[0][:90] or f"Post by {owner}",
        "author": owner, "thumb": items[0]["thumb"] if items else None, "items": items,
    }


# ----------------------------------------------------------------- probe cache

_probes: dict[str, dict] = {}
_lock = threading.Lock()


def probe(text: str) -> dict:
    url = clean_url(text)
    check_public(url)
    platform = platform_of(url)
    handler = {"twitter": probe_tweet, "instagram": probe_instagram}.get(platform)
    result = handler(url) if handler else probe_ytdlp(url, platform)
    if not result["items"] and not result.get("tweet"):
        raise SourceError("There's no photo or video in that post.")
    result.update(id=uuid.uuid4().hex, url=url, created=time.time())
    with _lock:
        for key in [k for k, v in _probes.items() if time.time() - v["created"] > PROBE_TTL]:
            del _probes[key]
        _probes[result["id"]] = result
    return result


def get_probe(probe_id: str) -> dict:
    with _lock:
        found = _probes.get(probe_id)
    if not found or time.time() - found["created"] > PROBE_TTL:
        raise SourceError("That link was opened a while ago. Fetch it again.")
    return found


def public_view(result: dict) -> dict:
    """What the client sees: no media URLs, only flags saying what can be proxied."""
    hidden = {"source", "variants", "url", "thumb", "preview"}
    items = [{**{k: v for k, v in item.items() if k not in hidden},
              "index": i, "has_thumb": bool(item.get("thumb")), "has_preview": bool(item.get("preview"))}
             for i, item in enumerate(result["items"])]
    keep = ("id", "url", "platform", "site", "title", "author", "youtube_id", "start_at", "tweet")
    return {**{k: result.get(k) for k in keep}, "items": items,
            "has_thumb": bool(result.get("thumb")), "has_avatar": bool(result.get("avatar"))}
