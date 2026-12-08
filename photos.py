"""The Photos library through the small helper app (helper/build/PhotosHelper.app), for the decide tool.

macOS asks the user for permission the first time. Photos kept only in iCloud are downloaded as a smaller version.
Writing is limited to adding photos to an album, and only when the user asks for it; nothing is ever deleted.
"""
import json
import subprocess
import tempfile
from pathlib import Path

HELPER = Path(__file__).resolve().parent / "helper" / "build" / "PhotosHelper.app"


def available():
    return HELPER.exists()


def _call(cmd, req=None, timeout=900):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out.json"
        argv = [cmd]
        if req is not None:
            (Path(tmp) / "req.json").write_text(json.dumps(req))
            argv.append(str(Path(tmp) / "req.json"))
        argv.append(str(out))
        try:
            subprocess.run(["open", "-W", "-n", str(HELPER), "--args", *argv], timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            subprocess.run(["pkill", "-f", str(HELPER / "Contents" / "MacOS")], check=False)
            raise RuntimeError("the Photos helper took too long")
        if not out.exists():
            raise RuntimeError("the Photos helper did not answer (was access to Photos allowed?)")
        d = json.loads(out.read_text())
    if not d.get("ok"):
        raise RuntimeError(d.get("error") or "the Photos helper failed")
    return d


def albums():
    return _call("albums")["albums"]


def list_assets(album=None, since=None, until=None, media="image"):
    """[{id, file, date, media, favorite}], oldest first."""
    req = {"media": media}
    for k, v in (("album", album), ("since", since), ("until", until)):
        if v:
            req[k] = v
    return _call("list", req)["assets"]


def export(ids, side, folder):
    """JPEGs of at most `side` pixels, written as <index>.jpg in `folder` (index in `ids`)."""
    _call("export", {"ids": list(ids), "side": int(side), "dir": str(folder)}, timeout=1800)


def add_to_album(title, ids):
    return _call("album", {"title": title, "ids": list(ids)})
