"""Speech to text on this Mac with Cohere Transcribe 2.0 (MLX, 4-bit, ~1.5 GB of memory while it works).

Each transcription runs in its own process, one at a time, so the memory is given back when it ends.
The model (~1.6 GB) is downloaded from Hugging Face the first time.
Run as a script: python asr.py <audio file> <language or auto>  ->  JSON {text, segments: [{start, text}]}
"""
import json
import platform
import subprocess
import sys
import threading
from pathlib import Path

MODEL = "nativ-community/cohere-transcribe-2.0-4bit"
LANGUAGES = {"ar", "de", "el", "en", "es", "fr", "it", "ja", "ko", "nl", "pl", "pt", "vi", "zh"}
AUDIO_EXT = {".mp3", ".m4a", ".wav", ".aac", ".flac", ".ogg", ".opus", ".aiff", ".aif", ".caf",
             ".mp4", ".mov", ".m4v", ".mkv", ".webm"}
_lock = threading.Lock()   # one at a time: each one takes ~1.5 GB

TOOLS = [{"type": "function", "function": {
    "name": "transcribe_audio",
    "description": "Transcribe an audio or video file of the workspace (a voice memo, a recording, a downloaded "
                   "video…) on this Mac with Cohere Transcribe 2.0, with a time mark about every half minute. "
                   "The text is saved as Markdown in transcripts/ and returned (a long one is cut; the file has it all).",
    "parameters": {"type": "object", "properties": {
        "path": {"type": "string", "description": "File in the workspace, e.g. 'audio/meeting.m4a'."},
        "language": {"type": "string", "description": "Language code (es, en, fr, de, it, pt, ja, ko, zh…). "
                                                     "Default: detected."},
            "folder": {"type": "string", "description": "Workspace folder to save it in, e.g. 'finance videos'. "
                                                       "Default: 'transcripts'."}},
        "required": ["path"]}}}]


def available():
    if platform.machine() != "arm64":
        return False
    try:
        import importlib.metadata as md
        major, minor, patch = (int(x) for x in md.version("mlx-audio").split(".")[:3])
        return (major, minor, patch) >= (0, 6, 10)
    except Exception:
        return False


def transcribe(path, language=None, timeout=3600):
    """{text, segments} or raises RuntimeError."""
    lang = (language or "").lower()[:2]
    lang = lang if lang in LANGUAGES else "auto"
    with _lock:
        r = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(path), lang],
                           capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        lines = [x for x in (r.stderr or "").strip().splitlines() if x.strip()]
        raise RuntimeError(lines[-1] if lines else "the transcription failed")
    return json.loads(r.stdout.strip().splitlines()[-1])


def with_marks(result, clock):
    """Text with a [mm:ss] mark at each segment (the model cuts long audio in ~35 s pieces)."""
    parts = [f"[{clock(s.get('start') or 0)}] {s['text'].strip()}" for s in result.get("segments") or []
             if s.get("text", "").strip()]
    return "\n".join(parts) or result.get("text", "")


def _main():
    from mlx_audio.stt import load
    path, lang = sys.argv[1], sys.argv[2]
    model = load(MODEL)
    out = model.generate(path, language=None if lang == "auto" else lang, transcript_mode="clean")
    segments = [{"start": round(float(s.get("start") or 0), 1), "text": s.get("text", "")} for s in out.segments or []]
    print(json.dumps({"text": out.text, "segments": segments}, ensure_ascii=False))


if __name__ == "__main__":
    _main()
