"""Text to speech on this Mac with Qwen3-TTS (MLX, through mlx-audio): the answers can be listened to.

The voice is chosen once and then kept: Qwen3-TTS VoiceDesign makes candidate voices from a description in
words, the user listens to them and picks one (Settings › Voice), and every answer is read by cloning that voice
with Qwen3-TTS Base. (VoiceDesign alone would invent a different voice for every sentence.) A recording of a real
voice can be used the same way.
It speaks sentence by sentence: a process makes one WAV per piece of text while the window plays the ones that are
ready. The process ends (and gives its memory back) when the text is done or the user stops it.
The models (~1.2 GB and ~1 GB) are downloaded from Hugging Face the first time.
Run as a script:  python tts.py speak <out dir> <language> <voice.wav> < text
                  python tts.py design <out dir> <first number> <how many> < description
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

DESIGN_MODEL = "mlx-community/Qwen3-TTS-12Hz-1.7B-VoiceDesign-4bit"
BASE_MODEL = "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-8bit"
DESCRIPTION = ("A female news presenter from Madrid, Spain, about 40 years old. Clear, neutral and professional "
               "Castilian Spanish accent with the Spanish 'z' and 'c' sounds. Calm, friendly, matter-of-fact tone, medium pitch.")
SAMPLE = ("Hola, soy la voz de tu asistente. Puedo leerte las respuestas, los informes y las noticias del mercado "
          "con calma y claridad.")   # what every candidate says; also the transcript of the voice for cloning
LANGUAGES = {"es": "spanish", "en": "english", "fr": "french", "de": "german", "it": "italian", "pt": "portuguese",
             "ja": "japanese", "ko": "korean", "zh": "chinese", "ru": "russian"}
VOICES = None   # set by setup(): candidates/<n>.wav, voice.wav (the chosen one), state.json
MAX_CHARS = 8000
_jobs = {}
_lock = threading.Lock()
_making = {"busy": False, "error": None}


def setup(data_dir):
    global VOICES
    VOICES = Path(data_dir) / "voices"
    (VOICES / "candidates").mkdir(parents=True, exist_ok=True)


def _vstate():
    try:
        return json.loads((VOICES / "state.json").read_text())
    except (OSError, ValueError):
        return {}


def _vsave(**kw):
    (VOICES / "state.json").write_text(json.dumps({**_vstate(), **kw}, ensure_ascii=False))


def voices():
    """For the voice picker."""
    nums = sorted(int(f.stem) for f in (VOICES / "candidates").glob("*.wav") if f.stem.isdigit())
    st = _vstate()
    return {"candidates": nums, "chosen": st.get("chosen") if (VOICES / "voice.wav").exists() else None,
            "description": st.get("description") or DESCRIPTION, "making": _making["busy"], "error": _making["error"]}


def make_voices(description, how_many=4):
    """Make new candidate voices in the background (about 10 s each, plus loading the model)."""
    if _making["busy"]:
        return
    description = (description or "").strip() or DESCRIPTION
    _vsave(description=description)
    first = max([int(f.stem) for f in (VOICES / "candidates").glob("*.wav") if f.stem.isdigit()] or [0]) + 1
    _making.update(busy=True, error=None)

    def run():
        try:
            r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "design", str(VOICES / "candidates"),
                                str(first), str(how_many)], input=description, capture_output=True, text=True, timeout=1800)
            if r.returncode:
                lines = [x for x in r.stderr.strip().splitlines() if x.strip()]
                _making["error"] = lines[-1] if lines else "the voices could not be made"
        except subprocess.TimeoutExpired:
            _making["error"] = "making the voices took too long"
        finally:
            _making["busy"] = False
    threading.Thread(target=run, daemon=True).start()


def candidate(n):
    f = VOICES / "candidates" / f"{int(n)}.wav"
    return f.read_bytes() if f.exists() else None


def choose(n):
    f = VOICES / "candidates" / f"{int(n)}.wav"
    if not f.exists():
        raise ValueError("that voice does not exist")
    shutil.copy(f, VOICES / "voice.wav")
    _vsave(chosen=int(n))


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
    job["proc"] = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "speak", str(job["dir"]),
                                    LANGUAGES.get((lang or "")[:2], "auto"), str(VOICES / "voice.wav")],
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


def _write(path, segs):
    import wave

    import numpy as np
    audio = np.concatenate([np.asarray(x.audio, dtype=np.float32).reshape(-1) for x in segs])
    tmp = Path(path).with_suffix(".tmp")
    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(segs[0].sample_rate)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    tmp.rename(path)


def _design(out_dir, first, how_many, description):
    import mlx.core as mx
    from mlx_audio.tts.utils import load_model
    model = load_model(DESIGN_MODEL)
    for n in range(first, first + how_many):
        mx.random.seed(n)   # a different voice for each number, and the same one if made again
        _write(Path(out_dir) / f"{n}.wav", list(model.generate_voice_design(text=SAMPLE, instruct=description,
                                                                             language="spanish")))
        print(json.dumps({"made": n}), flush=True)


def _speak(out_dir, language, voice):
    from mlx_audio.tts.utils import load_model
    text = sys.stdin.read()
    voice = Path(voice)
    if not voice.exists():   # no voice chosen yet: make one and keep it, so every answer sounds the same
        cand = voice.parent / "candidates"
        _design(cand, 1, 1, DESCRIPTION) if not (cand / "1.wav").exists() else None
        shutil.copy(cand / "1.wav", voice)
        (voice.parent / "state.json").write_text(json.dumps({"chosen": 1}))
    model = load_model(BASE_MODEL)
    for i, piece_text in enumerate(pieces(text)):
        _write(Path(out_dir) / f"{i:03d}.wav", list(model.generate(text=piece_text, ref_audio=str(voice), ref_text=SAMPLE,
                                                                   lang_code=language)))
        print(json.dumps({"n": i}), flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "design":
        _design(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), sys.stdin.read().strip() or DESCRIPTION)
    else:
        _speak(sys.argv[2], sys.argv[3], sys.argv[4])
