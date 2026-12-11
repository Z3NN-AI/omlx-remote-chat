"""Animations to video: an HTML page with CSS animations (written by the model) recorded as an MP4.

The page is opened in WebKit (the engine of Safari) in its own process and frozen at each moment of the video:
every animation is paused and set to that time (Web Animations API), then photographed. So each frame is exact even
when the Mac is slow, and a 20 s video takes about as long to record. ffmpeg joins the frames; a sheet of six frames
lets the model look at what it made.
"""
import base64
import io
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import workspace

SIZES = {"16:9": (1280, 720), "square": (1080, 1080), "vertical": (1080, 1920)}
MAX_SECONDS = 90
DEFAULT_SECONDS = 8   # when the page has no animation with an end (all infinite)
TOOLS = [{"type": "function", "function": {
    "name": "record_animation",
    "description": "Record an HTML page of the workspace with CSS animations as an MP4 video (for explainer "
                   "animations: boxes, arrows, text and diagrams that appear and move). The page must animate with "
                   "CSS @keyframes and animation-delay (a timeline from 0 s), SVG <animate>/<animateTransform>, or define window.renderFrame(t) that "
                   "draws the moment t (seconds). Returns the video, shown to the user, and a sheet of six frames "
                   "to check how it looks.",
    "parameters": {"type": "object", "properties": {
        "path": {"type": "string", "description": "The HTML page in the workspace, e.g. 'animaciones/looped.html'."},
        "seconds": {"type": "number", "description": "Length of the video. Default: until the last animation ends."},
        "size": {"type": "string", "enum": list(SIZES), "description": "16:9 (default, 1280×720), square "
                                                                       "(1080×1080) or vertical (1080×1920)."},
        "fps": {"type": "integer", "description": "Frames per second, 24 to 60. Default 30."}},
        "required": ["path"]}}}]


def _ffmpeg():
    return next((str(Path(d) / "ffmpeg") for d in ("/opt/homebrew/bin", "/usr/local/bin")
                 if (Path(d) / "ffmpeg").exists()), shutil.which("ffmpeg"))


def run(root, args):
    """Record the page: (text for the model, sheet as a data URL or None)."""
    folder = Path(root or workspace.DEFAULT_ROOT).expanduser().resolve()
    src = workspace._safe(folder, str(args.get("path") or ""))
    if src.suffix.lower() not in (".html", ".htm") or not src.is_file():
        return f"Error: '{args.get('path')}' is not an HTML page of the workspace.", None
    ff = _ffmpeg()
    if not ff:
        return "Error: ffmpeg is not installed (brew install ffmpeg).", None
    w, h = SIZES.get(args.get("size"), SIZES["16:9"])
    fps = min(max(int(args.get("fps") or 30), 24), 60)
    seconds = float(args.get("seconds") or 0)
    with tempfile.TemporaryDirectory(prefix="omlx-anim-") as tmp:
        r = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(src), tmp, str(w), str(h), str(fps),
                            str(min(seconds, MAX_SECONDS))], capture_output=True, text=True, timeout=1800)
        frames = sorted(Path(tmp).glob("f*.jpg"))
        if r.returncode or not frames:
            lines = [x for x in r.stderr.strip().splitlines() if x.strip()]
            return f"Error: the animation could not be recorded ({lines[-1] if lines else 'no frames'}).", None
        out = src.with_suffix(".mp4")
        base, n = out, 2
        while out.exists():   # never over an earlier video
            out = base.with_name(f"{base.stem}-{n}.mp4")
            n += 1
        enc = subprocess.run([ff, "-nostdin", "-loglevel", "error", "-y", "-framerate", str(fps), "-i", f"{tmp}/f%05d.jpg",
                              "-vf", f"scale={w}:{h}:flags=lanczos", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-movflags", "+faststart",
                              str(out)], capture_output=True, text=True)
        if enc.returncode:
            return f"Error: ffmpeg could not make the video ({enc.stderr.strip()[-200:]}).", None
        try:
            scenes = json.loads((Path(tmp) / "scenes.json").read_text())
        except (OSError, ValueError):
            scenes = []
        sheet, url = _sheet(frames, out, fps, scenes)
    length = len(frames) / fps
    notes = (r.stdout or "").strip()
    return (f"Video saved to {workspace._rel(folder, out)} (full path: {out}): {length:.1f} s, {w}×{h}, {fps} fps. "
            f"It is shown to the user in the chat.\nSheet of {len(sheet['times'])} frames (at "
            f"{', '.join(f'{t:.1f}' for t in sheet['times'])} s): {workspace._rel(folder, sheet['path'])} "
            f"(full path: {sheet['path']}). Look at it: is everything readable, inside the frame and not overlapping?"
            + (f"\n{notes}" if notes else "")), url


def _sheet(frames, video, fps, scenes=()):
    """Up to six frames in one image (3 per row): one per scene once it is complete, or evenly spread. Saved next
    to the video, and as a data URL for the model."""
    from PIL import Image
    at = [min(len(frames) - 1, max(0, round(t * fps))) for t in scenes if t >= 0]
    if len(at) > 6:
        at = [at[round(i * (len(at) - 1) / 5)] for i in range(6)]
    if not at:
        at = [round(i * (len(frames) - 1) / 5) for i in range(6)] if len(frames) >= 6 else list(range(len(frames)))
    picks = [frames[i] for i in at]
    imgs = [Image.open(p).convert("RGB") for p in picks]
    tw = 640
    th = round(imgs[0].height * tw / imgs[0].width)
    cols, rows = min(3, len(imgs)), (len(imgs) + 2) // 3
    sheet = Image.new("RGB", (tw * cols + 8 * (cols + 1), th * rows + 8 * (rows + 1)), "#000")
    for i, im in enumerate(imgs):
        sheet.paste(im.resize((tw, th)), (8 + (i % 3) * (tw + 8), 8 + (i // 3) * (th + 8)))
    path = video.with_name(f"{video.stem} fotogramas.png")
    sheet.save(path)
    buf = io.BytesIO()
    small = sheet.copy()
    small.thumbnail((1536, 1536))
    small.save(buf, "JPEG", quality=85)
    times = [int(p.stem[1:]) / fps for p in picks]
    return {"path": path, "times": times}, "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


# ---------- the recorder (its own process: WebKit needs the main thread) ----------
TIMELINE_JS = """(() => {
  const ends = document.getAnimations().map(a => a.effect ? a.effect.getComputedTiming().endTime : 0);
  const finite = ends.filter(e => isFinite(e));
  const smil = document.querySelectorAll('animate, animateTransform, animateMotion, set').length;
  // when each scene is complete (80 % of its time): the frames the model should look at
  const scenes = [...document.querySelectorAll('.scene')].map(el => {
    const a = el.getAnimations()[0];
    if (!a || !a.effect) return null;
    const t = a.effect.getComputedTiming(), d = a.effect.getTiming();
    return isFinite(t.endTime) ? (d.delay + .8 * t.activeDuration) / 1000 : null;
  }).filter(x => x !== null);
  return JSON.stringify({ end: finite.length ? Math.max(...finite) : 0, infinite: ends.length - finite.length,
                          count: ends.length + smil, smil, scenes, render: typeof window.renderFrame === 'function',
                          overflow: document.documentElement.scrollWidth > innerWidth + 2 ||
                                    document.documentElement.scrollHeight > innerHeight + 2 });
})()"""
SEEK_JS = """(t => {
  if (typeof window.renderFrame === 'function') window.renderFrame(t / 1000);
  document.getAnimations().forEach(a => { a.pause(); a.currentTime = t; });
  document.querySelectorAll('svg').forEach(s => { if (s.pauseAnimations) { s.pauseAnimations(); s.setCurrentTime(t / 1000); } });
  return 1;
})(%f)"""


def _main(html, out_dir, w, h, fps, seconds):
    import json

    import AppKit
    import Foundation
    import objc
    import WebKit

    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyProhibited)   # no Dock icon, no window shown
    state = {"loaded": False, "failed": None}

    class Delegate(AppKit.NSObject):
        def webView_didFinishNavigation_(self, web, nav):
            state["loaded"] = True

        def webView_didFailProvisionalNavigation_withError_(self, web, nav, error):
            state["failed"] = str(error.localizedDescription())

    def wait(cond, secs):
        end = Foundation.NSDate.dateWithTimeIntervalSinceNow_(secs)
        while not cond() and Foundation.NSDate.date().compare_(end) < 0:
            Foundation.NSRunLoop.currentRunLoop().runUntilDate_(Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.005))
        return cond()

    win = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        ((-20000, -20000), (w, h)), AppKit.NSWindowStyleMaskBorderless, AppKit.NSBackingStoreBuffered, False)
    web = WebKit.WKWebView.alloc().initWithFrame_configuration_(((0, 0), (w, h)),
                                                                WebKit.WKWebViewConfiguration.alloc().init())
    delegate = Delegate.alloc().init()
    web.setNavigationDelegate_(delegate)
    win.setContentView_(web)
    win.orderBack_(None)
    url = Foundation.NSURL.fileURLWithPath_(str(html))
    web.loadFileURL_allowingReadAccessToURL_(url, url.URLByDeletingLastPathComponent())
    if not wait(lambda: state["loaded"] or state["failed"], 45):
        raise RuntimeError("the page took too long to load")
    if state["failed"]:
        raise RuntimeError(state["failed"])
    wait(lambda: False, 0.8)   # fonts and scripts

    box = {}

    def js(code):
        box.clear()
        web.evaluateJavaScript_completionHandler_(code, lambda v, e: box.update(v=v, e=e))
        wait(lambda: box, 10)
        return box.get("v")

    info = json.loads(js(TIMELINE_JS) or "{}")
    if not info.get("count") and not info.get("render"):
        raise RuntimeError("the page has no CSS animation and no window.renderFrame(t): nothing moves")
    total = seconds or (info["end"] / 1000 + 0.8 if info.get("end") and not info.get("smil") else DEFAULT_SECONDS)   # a moment to read the end
    total = min(total, MAX_SECONDS)
    (Path(out_dir) / "scenes.json").write_text(json.dumps(info.get("scenes") or []))
    conf = WebKit.WKSnapshotConfiguration.alloc().init()
    conf.setSnapshotWidth_(w)   # 1 pixel per point: the size of the video
    for i in range(max(1, round(total * fps))):
        with objc.autorelease_pool():   # free each frame's images: without it WebKit fails after ~800 frames
            js(SEEK_JS % (i * 1000 / fps))
            shot = {}
            web.takeSnapshotWithConfiguration_completionHandler_(conf, lambda img, err: shot.update(img=img, err=err))
            if not wait(lambda: shot, 20) or shot.get("img") is None:
                raise RuntimeError(f"frame {i} could not be taken: {shot.get('err')}")
            rep = AppKit.NSBitmapImageRep.imageRepWithData_(shot["img"].TIFFRepresentation())
            jpg = rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypeJPEG,
                                                          {AppKit.NSImageCompressionFactor: 0.92})
            jpg.writeToFile_atomically_(str(Path(out_dir) / f"f{i:05d}.jpg"), False)
            shot.clear()
    if info.get("smil") and not seconds:
        print(f"Note: SVG animations (<animate…>) do not say when they end: the video is {total:.0f} s; "
              "give 'seconds' for another length.")
    if info.get("infinite"):
        print(f"Note: {info['infinite']} animation(s) repeat forever; the video was cut at {total:.1f} s.")
    if info.get("overflow"):
        print("Note: the page is larger than the video frame: some content is outside it.")


if __name__ == "__main__":
    try:
        _main(Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]),
              float(sys.argv[6]))
    except Exception as e:   # noqa: BLE001 - the parent shows the last line
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
