"""A web page of the workspace (an HTML card or report) as PNG images, to send it where HTML is not welcome
(Telegram warns that opening an HTML file can reveal your IP address).

It runs in its own process with WebKit, the engine of Safari: the page is loaded with its styles, fonts and charts,
measured, and photographed whole. A long page comes in several images (Telegram takes photos up to 20 times
longer than wide, and they would be unreadable on a phone anyway).
"""
import subprocess
import sys
import tempfile
from pathlib import Path

WIDTH = 900        # points (the image is twice that in pixels on a Retina screen)
MAX_RATIO = 2.2    # a longer page is cut into images of at most this height/width


def to_png(html, out_dir=None):
    """The HTML file -> [PNG paths], in order. Raises RuntimeError if it cannot be drawn."""
    out_dir = Path(out_dir or tempfile.mkdtemp(prefix="omlx-shot-"))
    out_dir.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(Path(html).resolve()), str(out_dir)],
                       capture_output=True, text=True, timeout=90)
    shots = sorted(out_dir.glob("shot-*.png"))
    if r.returncode or not shots:
        lines = [x for x in r.stderr.strip().splitlines() if x.strip()]
        raise RuntimeError(lines[-1] if lines else "the page could not be drawn")
    return shots


def _main(html, out_dir):
    import AppKit
    import Foundation
    import WebKit

    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyProhibited)   # no Dock icon, no window shown
    state = {"loaded": False, "failed": None}

    class Delegate(AppKit.NSObject):
        def webView_didFinishNavigation_(self, web, nav):
            state["loaded"] = True

        def webView_didFailNavigation_withError_(self, web, nav, error):
            state["failed"] = str(error.localizedDescription())

        def webView_didFailProvisionalNavigation_withError_(self, web, nav, error):
            state["failed"] = str(error.localizedDescription())

    def wait(cond, secs):
        end = Foundation.NSDate.dateWithTimeIntervalSinceNow_(secs)
        while not cond() and Foundation.NSDate.date().compare_(end) < 0:
            Foundation.NSRunLoop.currentRunLoop().runUntilDate_(Foundation.NSDate.dateWithTimeIntervalSinceNow_(0.05))
        return cond()

    frame = ((0, 0), (WIDTH, 800))
    win = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        ((-20000, -20000), (WIDTH, 800)), AppKit.NSWindowStyleMaskBorderless, AppKit.NSBackingStoreBuffered, False)
    web = WebKit.WKWebView.alloc().initWithFrame_configuration_(frame, WebKit.WKWebViewConfiguration.alloc().init())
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
    wait(lambda: False, 1.5)   # fonts, images and charts that draw themselves after loading

    box = {}

    def js(code):
        box.pop("v", None)
        web.evaluateJavaScript_completionHandler_(code, lambda v, e: box.__setitem__("v", v))
        wait(lambda: "v" in box, 10)
        return box.get("v")

    height = int(js("Math.max(document.documentElement.scrollHeight, document.body ? document.body.scrollHeight : 0)")
                 or 800)
    height = min(max(height, 200), 30000)
    win.setContentSize_((WIDTH, height))
    web.setFrame_(((0, 0), (WIDTH, height)))
    wait(lambda: False, 0.6)   # laid out again at full height
    step = int(WIDTH * MAX_RATIO)
    cuts = list(range(0, height, step))
    if len(cuts) > 1 and height - cuts[-1] < WIDTH * 0.35:   # a thin last strip: join it to the one before
        cuts.pop()
    for n, top in enumerate(cuts):
        bottom = cuts[n + 1] if n + 1 < len(cuts) else height
        conf = WebKit.WKSnapshotConfiguration.alloc().init()
        conf.setRect_(((0, top), (WIDTH, bottom - top)))
        shot = {}
        web.takeSnapshotWithConfiguration_completionHandler_(conf, lambda img, err: shot.update(img=img, err=err))
        if not wait(lambda: shot, 20) or shot.get("img") is None:
            raise RuntimeError(str(shot["err"].localizedDescription()) if shot.get("err") else "no image")
        rep = AppKit.NSBitmapImageRep.imageRepWithData_(shot["img"].TIFFRepresentation())
        png = rep.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {})
        png.writeToFile_atomically_(str(Path(out_dir) / f"shot-{n + 1:02d}.png"), True)


if __name__ == "__main__":
    try:
        _main(Path(sys.argv[1]), Path(sys.argv[2]))
    except Exception as e:   # noqa: BLE001 - the parent shows the last line
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
