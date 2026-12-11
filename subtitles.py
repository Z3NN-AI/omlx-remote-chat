"""Subtitles for a video of the workspace: its speech transcribed on this Mac sentence by sentence (or an .srt given,
for example a translation the model wrote), burned into the picture, so they show everywhere (Telegram,
WhatsApp…), and also added as a subtitle track that players can turn on and off.

ffmpeg here has no subtitle filter (no libass), so each subtitle is drawn as a transparent image with Pillow and
ffmpeg lays them over the video at their times.
"""
import base64
import io
import json
import re
import subprocess
import tempfile
from pathlib import Path

import asr
import workspace

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm"}
LINE = 42   # characters per line, two lines per subtitle at most
FONT = "/System/Library/Fonts/SFNS.ttf"
ISO3 = {"es": "spa", "en": "eng", "fr": "fra", "de": "deu", "it": "ita", "pt": "por", "ca": "cat", "nl": "nld",
        "pl": "pol", "ja": "jpn", "ko": "kor", "zh": "zho", "ar": "ara", "el": "ell", "vi": "vie", "ru": "rus"}
TOOLS = [{"type": "function", "function": {
    "name": "subtitle_video",
    "description": "Put subtitles on a video of the workspace (its own voice stays; nothing is spoken). Without "
                   "'srt': the video's own subtitle track is used if it has one, else its speech is transcribed on "
                   "this Mac sentence by sentence, with times (source 'picture' reads subtitles drawn in it); either way they are saved as "
                   "'<video>.<language>.srt'. With 'srt': that file is used. To translate: call it first without "
                   "'srt' and with 'srt_only', take the .srt it returns, write the same file with each text translated (same numbers and "
                   "times) as '<video>.<code>.srt', and call again with it ('srt_only' for the first call). A word can be coloured: "
                   "<font color=\"red\">muerto</font>. Makes a new video "
                   "'<video> con subtítulos.mp4', shown to the user: subtitles burned into the picture (they show "
                   "everywhere: Telegram, WhatsApp…) and also as a track players can turn on and off. If the video "
                   "already has subtitles drawn in its picture, 'cover' hides them under a blurred band, only while "
                   "there are subtitles.",
    "parameters": {"type": "object", "properties": {
        "path": {"type": "string", "description": "The video in the workspace, e.g. 'videos/charla.mp4'."},
        "srt": {"type": "string", "description": "An .srt file of the workspace to use instead of transcribing "
                                                 "(e.g. a translation)."},
        "language": {"type": "string", "description": "Code of the language spoken (es, en, fr…), the most "
                                                      "accurate. Default: detected. With 'srt': the language of "
                                                      "those subtitles (default: from the name, '.en.srt')."},
        "burn": {"type": "boolean", "description": "false: only the track that can be turned on, without "
                                                   "encoding the video again (fast). Default true."},
        "source": {"type": "string", "enum": ["auto", "track", "picture", "speech"],
                   "description": "Where the subtitles come from (without 'srt'). auto (default): the video's "
                                  "subtitle track, else its speech (only where someone speaks: music and noises "
                                  "are skipped). picture: read the subtitles drawn in its picture as text (exact "
                                  "times, only what the editor subtitled), when you have seen there are some."},
        "srt_only": {"type": "boolean", "description": "true: only get the subtitles (saved as .srt and returned "
                                                       "to you, e.g. to translate them); no video is made."},
        "cover": {"type": "number", "description": "Hide subtitles already drawn in the picture: height of the "
                                                   "band at the bottom to blur, in % of the video's height (e.g. "
                                                   "18). Look at a frame first to see how high they reach."}},
        "required": ["path"]}}}]


def _tool(name):
    for d in ("/opt/homebrew/bin", "/usr/local/bin"):
        if (Path(d) / name).exists():
            return str(Path(d) / name)
    raise RuntimeError("ffmpeg is not installed (brew install ffmpeg)")


def run(root, args):
    """(text for the model, a frame with subtitles as a data URL or None)."""
    folder = Path(root or workspace.DEFAULT_ROOT).expanduser().resolve()
    try:
        return _subtitle(folder, args)
    except (ValueError, OSError, RuntimeError, subprocess.SubprocessError) as e:
        return f"Error: the subtitles could not be made ({e}).", None


def _subtitle(folder, args):
    video = workspace._safe(folder, str(args.get("path") or ""))
    if video.suffix.lower() not in VIDEO_EXT or not video.is_file():
        return f"Error: '{args.get('path')}' is not a video of the workspace ({', '.join(sorted(VIDEO_EXT))}).", None
    probe = json.loads(subprocess.run([_tool("ffprobe"), "-v", "error", "-show_entries",
                                       "stream=index,codec_type,codec_name,width,height:stream_tags=language:"
                                       "format=duration", "-of", "json", str(video)],
                                      capture_output=True, text=True, check=True).stdout)
    streams = probe.get("streams") or []
    pic = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not pic:
        return f"Error: '{args.get('path')}' has no picture.", None
    w, h = int(pic["width"]), int(pic["height"])
    lang = str(args.get("language") or "").strip().lower()[:2]
    want = str(args.get("source") or "auto").lower()
    if args.get("srt"):
        srt = workspace._safe(folder, str(args["srt"]))
        if not srt.is_file():
            return f"Error: '{args['srt']}' is not a file of the workspace.", None
        cues = _parse(srt.read_text(encoding="utf-8-sig", errors="replace"))
        lang = lang or (re.search(r"\.([a-z]{2})\.srt$", srt.name.lower()) or [None, ""])[1]
        if not cues:
            return f"Error: no subtitles found in '{args['srt']}' (it must be SRT: number, 'hh:mm:ss,ms --> …', text).", None
        source = f"from {args['srt']}"
    elif want in ("auto", "track") and (track := next(
            (s for s in streams if s.get("codec_type") == "subtitle"
             and s.get("codec_name") in ("subrip", "mov_text", "webvtt", "ass", "ssa", "text")), None)):
        own = subprocess.run([_tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-i", str(video), "-map",
                              f"0:{track['index']}", "-c:s", "srt", "-f", "srt", "-"],
                             capture_output=True, text=True, check=True).stdout
        cues = _parse(own)
        if not cues:
            return "Error: the video's subtitle track is empty.", None
        code = (track.get("tags") or {}).get("language", "")
        lang = lang or next((k for k, v in ISO3.items() if v == code), code[:2] if len(code) == 2 else "")
        srt = video.with_name(f"{video.stem}.{lang or 'orig'}.srt")
        srt.write_text(_srt(cues), encoding="utf-8")
        source = "taken from the video's own subtitle track"
    elif want == "picture":   # only when asked: titles and captions in the picture are not subtitles
        cues, reach, (low, moves) = _from_picture(video)
        if not cues:
            return "Error: no subtitles could be read in the picture. Try source 'speech'.", None
        srt = video.with_name(f"{video.stem}.{lang or 'orig'}.srt")
        srt.write_text(_srt(cues), encoding="utf-8")
        if low > 15 or moves:   # not at the foot, or changing place: text placed by the editor, part of the edit
            source = ("read from the text drawn in the picture. It " + ("moves from place to place" if moves else
                      f"sits in the middle of the picture (around {low:.0f} % of the height)") + ": it is styled "
                      "text of the edit, not ordinary subtitles at the foot. Do not cover it (a band at the bottom "
                      "would hide nothing and spoil the edit); the new subtitles go at the bottom. Its words may be "
                      "incomplete or include a signature: check them against what you know")
        else:
            source = (f"read from the subtitles drawn in the picture, which reach {reach:.0f} % of the height: to "
                      f"hide them use cover {min(60, round(reach) + 3)}")
    else:
        if not any(s.get("codec_type") == "audio" for s in streams):
            return ("Error: the video has no sound, so there is nothing to transcribe. Write the subtitles yourself "
                    "as an .srt file and call again with 'srt'."), None
        if not asr.available():
            return "Error: transcribing needs mlx-audio 0.6.10 or later on a Mac with Apple silicon.", None
        cues = _wrap(asr.cues(video, lang))
        if not cues:
            return "Error: no speech was found in the video.", None
        srt = video.with_name(f"{video.stem}.{lang or 'auto'}.srt")
        srt.write_text(_srt(cues), encoding="utf-8")
        source = "transcribed from its speech"
    if args.get("srt_only") and not args.get("srt"):
        text = srt.read_text(encoding="utf-8")
        sheet = _look(video, cues, w, h)
        return (f"{len(cues)} subtitles ({source}), language {lang or 'detected'}, saved to "
                f"{workspace._rel(folder, srt)}. No video made yet."
                + ("\nThe image attached: frames at the middle of some subtitles, with lines at 10, 20, 30 and 40 % of "
                   "the height from the bottom. Look whether subtitles are already drawn in the picture: if so, "
                   "'cover' = the line just above the highest one (+3); if not, no 'cover'." if sheet else "")
                + "\n\n" + (text if len(text) <= 20_000 else text[:20_000] + "\n[… cut: read the file for the rest]")), sheet
    out = video.with_name(f"{video.stem} con subtítulos.mp4")
    base, n = out, 2
    while out.exists() or out == video:   # never over an earlier video
        out = base.with_name(f"{base.stem} {n}.mp4")
        n += 1
    with tempfile.TemporaryDirectory(prefix="omlx-subs-") as tmp:
        clean = Path(tmp) / "subs.srt"   # the track: our lines, even if the .srt given had other formatting
        clean.write_text(_srt(cues, plain=True), encoding="utf-8")
        cmd = [_tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-y", "-i", str(video)]
        cover = min(max(float(args.get("cover") or 0), 0), 60)
        burn = args.get("burn") is not False or cover > 0
        if burn:
            cmd += ["-f", "concat", "-safe", "0", "-i", _overlays(cues, w, h, Path(tmp))]
        cmd += ["-i", str(clean)]
        sub_in = 2 if burn else 1
        if burn:
            band = 2 * round(h * cover / 200)   # even, for the encoder
            spans = []   # the band only while there are subtitles (the old ones show then too), a little longer
            for c in cues:
                a, b = max(0, c["start"] - 0.4), c["end"] + 0.4
                if spans and a <= spans[-1][1]:
                    spans[-1][1] = max(spans[-1][1], b)
                else:
                    spans.append([a, b])
            when = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in spans)
            hide = (f"[0:v]split[a][b];[b]crop=iw:{band}:0:ih-{band},boxblur=14:2,eq=brightness=-0.12[c];"
                    f"[a][c]overlay=0:H-{band}:enable='{when}'[base];") if band else "[0:v]null[base];"
            cmd += ["-filter_complex", hide + "[1:v]format=rgba[s];[base][s]overlay=0:0:eof_action=pass[v]", "-map", "[v]",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20"]
        else:
            cmd += ["-map", "0:v", "-c:v", "copy"]
        cmd += ["-map", "0:a?", "-c:a", "copy", "-map", f"{sub_in}:s", "-c:s", "mov_text",
                "-metadata:s:s:0", f"language={ISO3.get(lang, 'und')}", "-movflags", "+faststart", str(out)]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode:
            out.unlink(missing_ok=True)
            return f"Error: ffmpeg could not make the video ({r.stderr.strip()[-300:]}).", None
    frame = _frame(out, cues[0]) if burn else None
    rel = lambda p: workspace._rel(folder, p)
    lines = "\n".join(f"{c['start']:.1f}–{c['end']:.1f} s: {c['text']}" for c in cues[:8])
    return (f"Video with subtitles saved to {rel(out)} (full path: {out}). It is shown to the user in the chat.\n"
            f"{len(cues)} subtitles ({source}), language {lang or 'detected'}"
            f"{', burned into the picture and' if burn else ','} as a track that can be turned on. "
            f"Subtitles file: {rel(srt)}.\nFirst ones:\n{lines}"
            + ("\nThe image attached is a frame with the first subtitle: check it is readable"
               + (" and that the old subtitles are hidden (if not, a larger 'cover')." if cover else ".") if frame else "")), frame


def _parse(text):
    """SRT -> [{start, end, text}]."""
    def secs(t):
        hh, mm, rest = t.replace(".", ",").split(":")
        s, ms = (rest.split(",") + ["0"])[:2]
        return int(hh) * 3600 + int(mm) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "").strip()):
        lines = block.strip().split("\n")
        at = next((i for i, x in enumerate(lines) if "-->" in x), None)
        if at is None:
            continue
        a, b = (x.strip().split(" ")[0] for x in lines[at].split("-->"))
        body = _marks(" ".join(x.strip() for x in lines[at + 1:]))
        if body:
            cues.append({"start": secs(a), "end": secs(b), "text": body})
    return _wrap(cues, keep_times=True)


MARK = re.compile("\x01([^\x02]*)\x02")   # before a word: the colour it is drawn in


def _marks(text):
    """SRT text -> plain text where each word inside <font color="…"> carries a colour mark; other tags go."""
    text = re.sub(r"</?(?!font\b)[a-z][^>]*>", "", text, flags=re.I)   # <b>, <i>…
    out = []
    for m in re.finditer(r'<font[^>]*?color\s*=\s*["\']?([^"\'\s>]+)[^>]*>(.*?)</font>|([^<]+)', text, flags=re.I | re.S):
        color, part = (m[1], m[2]) if m[1] else ("", m[3] or "")
        for w in re.sub(r"<[^>]+>", "", part).split():
            out.append(f"\x01{color}\x02{w}" if color else w)
    return " ".join(out)


def _plain(text):
    return MARK.sub("", text)


def _split(words, parts):
    """Words in `parts` runs of about the same length."""
    size = lambda ws: len(_plain(" ".join(ws)))
    total = size(words)
    out, cur = [], []
    for w in words:
        if cur and len(out) < parts - 1 and size(cur + [w]) > total / parts * (len(out) + 1) - size(sum(out, [])):
            out.append(cur)
            cur = []
        cur.append(w)
    return out + [cur]


def _groups(text):
    """The subtitles a text needs (each up to two lines of LINE characters), balanced: no word left alone."""
    words = text.split()
    k = 1
    while True:
        groups = _split(words, k)
        lines = [_split(g, 2) if len(_plain(" ".join(g))) > LINE else [g] for g in groups]
        if all(len(_plain(" ".join(x))) <= LINE for ls in lines for x in ls) or k > len(words):
            return ["\n".join(" ".join(x) for x in ls if x) for ls in lines]
        k += 1


def _wrap(cues, keep_times=False):
    """Lines of up to LINE characters, two per subtitle; a longer text becomes several subtitles, its time shared
    by length. Each subtitle is kept at least 1 s on screen when there is room."""
    out = []
    for c in cues:
        groups = _groups(c["text"])
        total = sum(len(_plain(g)) for g in groups) or 1
        t = c["start"]
        for g in groups:
            d = (c["end"] - c["start"]) * len(_plain(g)) / total
            out.append({"start": round(t, 2), "end": round(t + d, 2), "text": g})
            t += d
    if not keep_times:
        for a, b in zip(out, out[1:] + [None]):
            limit = b["start"] if b else a["end"] + 1
            a["end"] = round(min(max(a["end"], a["start"] + 1), max(limit, a["end"])), 2)
    return out


def _srt(cues, plain=False):
    def clock(t):
        ms = int(round(t * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"

    def text(t):
        if plain:
            return _plain(t)
        return re.sub("\x01([^\x02]*)\x02(\\S+)", r'<font color="\1">\2</font>', t)
    return "\n".join(f"{i}\n{clock(c['start'])} --> {clock(c['end'])}\n{text(c['text'])}\n"
                     for i, c in enumerate(cues, 1))


def _rgb(name):
    """A colour from the .srt: a readable red for "red", else any name or #hex Pillow knows; white if unknown."""
    from PIL import ImageColor
    if name.lower() in ("red", "#ff0000", "#f00"):
        return (255, 82, 82, 255)
    try:
        return ImageColor.getrgb(name)[:3] + (255,)
    except ValueError:
        return (255, 255, 255, 255)


def _overlays(cues, w, h, tmp):
    """Each subtitle as a transparent image the size of the video, in an ffmpeg concat list with its times."""
    from PIL import Image, ImageDraw, ImageFont
    size = max(18, round(h * 0.05))
    try:
        font = ImageFont.truetype(FONT, size)
        font.set_variation_by_name("Semibold")
    except (OSError, ValueError, AttributeError):
        font = ImageFont.load_default(size)
    blank = tmp / "blank.png"
    Image.new("RGBA", (w, h), (0, 0, 0, 0)).save(blank)
    entries, t = [], 0.0
    for i, c in enumerate(cues):
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        lines = c["text"].split("\n")
        gap, pad = round(size * 0.25), round(size * 0.45)
        boxes = [d.textbbox((0, 0), _plain(x), font=font) for x in lines]
        y = h - round(h * 0.07) - sum(b[3] - b[1] for b in boxes) - gap * (len(lines) - 1)
        space = d.textlength(" ", font=font)
        for line, b in zip(lines, boxes):
            lw, lh = b[2] - b[0], b[3] - b[1]
            x = (w - lw) // 2
            d.rounded_rectangle((x - pad, y - pad * 0.6, x + lw + pad, y + lh + pad * 0.6), radius=pad // 2,
                                fill=(0, 0, 0, 170))
            at = x - b[0]
            for word in line.split(" "):   # word by word: some may be in colour
                m = MARK.match(word)
                plain = _plain(word)
                d.text((at, y - b[1]), plain, font=font, fill=_rgb(m[1]) if m else (255, 255, 255, 255))
                at += d.textlength(plain, font=font) + space
            y += lh + gap
        f = tmp / f"s{i:05d}.png"
        img.save(f)
        if c["start"] > t:
            entries.append((blank, c["start"] - t))
        entries.append((f, max(0.04, c["end"] - max(t, c["start"]))))
        t = max(t, c["end"])
    entries.append((blank, 1.0))
    listing = tmp / "subs.txt"
    listing.write_text("ffconcat version 1.0\n" + "".join(f"file '{p}'\nduration {d:.3f}\n" for p, d in entries)
                       + f"file '{blank}'\n")
    return str(listing)


OCR_FPS = 3
BAND = 0.45   # subtitles drawn in the picture are looked for in this lower part of it


def _ocr_frames(folder):
    """Text read in each image of a folder (sorted): [(lines, top, bottom)] with how high the text reaches and
    where its lowest line sits, as shares of the image's height from its bottom."""
    import Foundation
    import Vision
    out = []
    for f in sorted(Path(folder).glob("*.jpg")):
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(0)   # accurate
        req.setUsesLanguageCorrection_(True)
        handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(Foundation.NSURL.fileURLWithPath_(str(f)), Foundation.NSDictionary.dictionary())
        ok, _ = handler.performRequests_error_([req], None)
        lines, top, bottom = [], 0.0, 1.0
        for obs in (req.results() or []) if ok else []:
            cand = obs.topCandidates_(1)
            if not cand or cand[0].confidence() < 0.3:   # a word still fading in is dim
                continue
            box = obs.boundingBox()   # 0–1, origin at the bottom left
            if box.origin.x + box.size.width / 2 < 0.15 or box.origin.x + box.size.width / 2 > 0.85:
                continue   # subtitles are near the middle; logos and handles sit in the corners
            lines.append((box.origin.y + box.size.height, str(cand[0].string()).strip()))
            top = max(top, box.origin.y + box.size.height)
            bottom = min(bottom, box.origin.y)
        out.append(([t for _, t in sorted(lines, reverse=True) if len(t) > 1], top, bottom))
    return out


def _from_picture(video):
    """Subtitles drawn in the picture, read with macOS text recognition: (cues, how high they reach and where they
    usually sit, in % of the height from the bottom)."""
    import difflib
    with tempfile.TemporaryDirectory(prefix="omlx-ocr-") as tmp:
        crop = f"crop=iw:ih*{BAND}:0:ih*{1 - BAND},scale=min(1280\\,iw):-2"
        subprocess.run([_tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-i", str(video), "-vf",
                        f"fps={OCR_FPS},{crop}", "-q:v", "3", f"{tmp}/f%05d.jpg"], capture_output=True, check=True)
        seen = _ocr_frames(tmp)
    # a line in more than half of the frames is not a subtitle (a watermark, a channel name…)
    count = {}
    for lines, _, _ in seen:
        for t in set(lines):
            count[t] = count.get(t, 0) + 1
    fixed = {t for t, n in count.items() if n > len(seen) / 2}
    cues, top, lows = [], 0.0, []
    for i, (lines, t, low) in enumerate(seen):
        text = " ".join(x for x in lines if x not in fixed).strip()
        if not text:
            continue
        top = max(top, t)
        lows.append(low)
        at = i / OCR_FPS
        last = cues[-1] if cues else None
        if last and abs(last["end"] - at) < 0.01 and (text.lower().startswith(last["texts"][-1].lower())   # growing
                                                      or difflib.SequenceMatcher(None, last["texts"][-1], text).ratio() > 0.75):
            last["end"] = at + 1 / OCR_FPS
            last["texts"].append(text)
        else:
            cues.append({"start": at, "end": at + 1 / OCR_FPS, "texts": [text]})
    out = []
    for c in cues:
        if c["end"] - c["start"] < 0.6:   # one frame: a misreading or text in passing
            continue
        # the most complete reading: subtitles that appear word by word (karaoke) are whole only at the end
        text = max(set(c["texts"]), key=lambda x: (len(x.split()), c["texts"].count(x)))
        out.append({"start": round(c["start"], 2), "end": round(c["end"], 2), "text": text})
    lows = sorted(x * BAND * 100 for x in lows)
    low = lows[len(lows) // 2] if lows else 0   # where the text usually sits
    moves = lows[3 * len(lows) // 4] - lows[len(lows) // 4] > 5 if lows else False   # ordinary subtitles stay put
    return _wrap(out), top * BAND * 100, (low, moves)   # at least 1 s on screen when there is room: a translation must be read


def _look(video, cues, w, h):
    """Up to six frames at the middle of subtitles spread over the video, with height lines (10–40 % from the
    bottom), in one image: for the model to see if subtitles are drawn in the picture and how high."""
    from PIL import Image, ImageDraw
    picks = [cues[round(i * (len(cues) - 1) / 5)] for i in range(6)] if len(cues) > 6 else cues
    picks = list({c["start"]: c for c in picks}.values())
    tw = 480
    th = round(tw * h / w)
    imgs = []
    for c in picks:
        try:
            png = subprocess.run([_tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-ss",
                                  f"{(c['start'] + c['end']) / 2:.2f}", "-i", str(video), "-frames:v", "1",
                                  "-vf", f"scale={tw}:{th}", "-f", "image2", "-c:v", "png", "-"],
                                 capture_output=True, check=True).stdout
            img = Image.open(io.BytesIO(png)).convert("RGB")
        except (subprocess.SubprocessError, OSError):
            continue
        d = ImageDraw.Draw(img)
        for pct in (10, 20, 30, 40):
            y = th - round(th * pct / 100)
            d.line((0, y, tw, y), fill=(255, 210, 0), width=1)
            d.text((4, y - 12), f"{pct}%", fill=(255, 210, 0))
        imgs.append(img)
    if not imgs:
        return None
    cols = min(3, len(imgs))
    rows = (len(imgs) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw + (cols + 1) * 6, rows * th + (rows + 1) * 6), "#000")
    for i, img in enumerate(imgs):
        sheet.paste(img, (6 + (i % cols) * (tw + 6), 6 + (i // cols) * (th + 6)))
    buf = io.BytesIO()
    sheet.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _frame(video, cue):
    """A frame in the middle of a subtitle, small, as a data URL for the model to look at."""
    try:
        png = subprocess.run([_tool("ffmpeg"), "-nostdin", "-loglevel", "error", "-ss",
                              f"{(cue['start'] + cue['end']) / 2:.2f}", "-i", str(video), "-frames:v", "1",
                              "-vf", "scale=960:-2", "-f", "image2", "-c:v", "png", "-"],
                             capture_output=True, check=True).stdout
        return "data:image/png;base64," + base64.b64encode(png).decode() if png else None
    except (subprocess.SubprocessError, RuntimeError):
        return None
