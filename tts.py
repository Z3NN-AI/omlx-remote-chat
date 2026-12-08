"""Text to speech on this Mac with Qwen3-TTS (MLX, through mlx-audio): the answers can be listened to.

The voice is described in words (VoiceDesign), so it is not any system voice. It speaks sentence by sentence: a
process generates one WAV per piece of text while the window plays the ones that are ready, so it starts in a
few seconds. The process ends (and gives its ~2 GB of memory back) when the text is done or the user stops it.
The model (~1.2 GB) is downloaded from Hugging Face the first time.
Run as a script: python tts.py <out dir> <language> < text   ->  one JSON line per piece written
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import uuid
from pathlib import Path

import asr

MODEL = "mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-4bit"
VOICE = ("A female news presenter from Madrid, Spain, about 40 years old. Clear, neutral and professional "
         "Castilian Spanish accent with the Spanish 'z' and 'c' sounds. Calm, friendly, matter-of-fact tone, medium pitch.")
LANGUAGES = {"es": "spanish", "en": "english", "fr": "french", "de": "german", "it": "italian", "pt": "portuguese",
             "ja": "japanese", "ko": "korean", "zh": "chinese", "ru": "russian"}
MAX_CHARS = 8000
_jobs = {}
_lock = threading.Lock()


def available():
    return asr.available()   # the same requirement: Apple silicon and mlx-audio


def clean(text):
    """Markdown -> what is worth saying aloud."""
    text = re.sub(r"```.*?```", " ", text, flags=re.S)                 # code blocks
    text = re.sub(r"<think>.*?</think>", " ", text, flags=re.S)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text)                  # images
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)               # links -> their text
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"^[ \t]*\|?[ \t:|-]*-{2,}[ \t:|-]*$", "", text, flags=re.M)   # table rules
    text = re.sub(r"^[ \t]*\|(.*)\|[ \t]*$", lambda m: ", ".join(c.strip() for c in m.group(1).split("|") if c.strip()) + ".",
                  text, flags=re.M)                                    # a table row -> "a, b, c."
    text = re.sub(r"[`*_#>~]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()[:MAX_CHARS]


def pieces(text):
    """Sentences grouped in pieces of up to ~260 characters; the first one short, so the voice starts soon."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?…:;])\s+|\n+", text) if s.strip()]
    sentences = [s if s[-1] in ".!?…:;,)»\"" else s + "." for s in sentences]   # a title or list item: a pause after it
    out, cur = [], ""
    for s in sentences:
        limit = 120 if not out else 260
        if cur and len(cur) + len(s) > limit:
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        out.append(cur)
    return out


def start(text, lang):
    """Begin speaking `text`; any earlier speech stops. Returns the job id."""
    stop_all()
    text = clean(text)
    if not text:
        raise ValueError("there is nothing to read aloud")
    job = {"id": uuid.uuid4().hex[:10], "dir": Path(tempfile.mkdtemp(prefix="omlx-tts-")), "ready": 0,
           "done": False, "error": None}
    job["proc"] = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), str(job["dir"]),
                                    LANGUAGES.get((lang or "")[:2], "auto")],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    job["proc"].stdin.write(text)
    job["proc"].stdin.close()

    def follow():
        for line in job["proc"].stdout:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if "n" in d:
                job["ready"] = d["n"] + 1
        job["proc"].wait()
        if job["proc"].returncode and not job["done"]:
            lines = [x for x in job["proc"].stderr.read().strip().splitlines() if x.strip()]
            job["error"] = lines[-1] if lines else "the voice failed"
        job["done"] = True
    threading.Thread(target=follow, daemon=True).start()
    with _lock:
        _jobs[job["id"]] = job
    return job["id"]


def state(job_id):
    job = _jobs.get(job_id)
    if not job:
        return None
    return {"id": job_id, "ready": job["ready"], "done": job["done"], "error": job["error"]}


def piece(job_id, n):
    job = _jobs.get(job_id)
    f = job and job["dir"] / f"{int(n):03d}.wav"
    return f.read_bytes() if f and f.exists() else None


def stop_all():
    with _lock:
        for job in _jobs.values():
            job["done"] = True
            if job["proc"].poll() is None:
                job["proc"].kill()
            shutil.rmtree(job["dir"], ignore_errors=True)
        _jobs.clear()


def _main(out_dir, language):
    import wave

    import numpy as np
    from mlx_audio.tts.utils import load_model
    model = load_model(MODEL)
    for i, text in enumerate(pieces(sys.stdin.read())):
        segs = list(model.generate_voice_design(text=text, instruct=VOICE, language=language))
        audio = np.concatenate([np.asarray(s.audio, dtype=np.float32).reshape(-1) for s in segs])
        tmp = Path(out_dir) / f"{i:03d}.tmp"
        with wave.open(str(tmp), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(segs[0].sample_rate)
            w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
        tmp.rename(Path(out_dir) / f"{i:03d}.wav")
        print(json.dumps({"n": i}), flush=True)


if __name__ == "__main__":
    _main(sys.argv[1], sys.argv[2])
