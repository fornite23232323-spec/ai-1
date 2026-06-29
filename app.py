import os
import json
import uuid
import subprocess
from pathlib import Path
from flask import Flask, request, jsonify, send_file, send_from_directory
import requests

app = Flask(__name__, static_folder="static")

ELEVENLABS_API_KEY = os.environ.get("ELEVENLABS_API_KEY")
YOUTUBE_COOKIES = os.environ.get("YOUTUBE_COOKIES", "")
COOKIES_FILE = "/tmp/yt_cookies.txt"

def setup_cookies():
    if YOUTUBE_COOKIES:
        with open(COOKIES_FILE, "w") as f:
            f.write(YOUTUBE_COOKIES)

setup_cookies()
VOICES_FILE = "voices.json"
SONGS_DIR = Path("files/songs")
BEATS_DIR = Path("files/beats")
SONGS_DIR.mkdir(parents=True, exist_ok=True)
BEATS_DIR.mkdir(parents=True, exist_ok=True)

def load_voices():
    if os.path.exists(VOICES_FILE):
        with open(VOICES_FILE) as f:
            return json.load(f)
    return []

def save_voices(voices):
    with open(VOICES_FILE, "w") as f:
        json.dump(voices, f)

@app.route("/")
def index():
    return send_file("index.html")

@app.route("/files/songs/<path:filename>")
def serve_song(filename):
    return send_from_directory(SONGS_DIR, filename)

@app.route("/files/beats/<path:filename>")
def serve_beat(filename):
    return send_from_directory(BEATS_DIR, filename)

# ─── VOICE CLONING ─────────────────────────────────────────────────────────────

@app.route("/api/clone-voice", methods=["POST"])
def clone_voice():
    data = request.json
    youtube_url = data.get("url")
    voice_name = data.get("name", "Ma Voix")

    if not youtube_url:
        return jsonify({"error": "URL YouTube manquante"}), 400

    try:
        audio_path = f"/tmp/{uuid.uuid4()}.mp3"
        yt_cmd = [
            "yt-dlp", "-x", "--audio-format", "mp3", "--audio-quality", "0",
            "-o", audio_path, "--no-playlist",
            "--extractor-args", "youtube:player_client=web,mweb",
            "--no-check-certificates",
            "--add-header", "User-Agent:Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        ]
        if os.path.exists(COOKIES_FILE):
            yt_cmd += ["--cookies", COOKIES_FILE]
        yt_cmd.append(youtube_url)
        result = subprocess.run(yt_cmd, capture_output=True, text=True, timeout=180)

        if result.returncode != 0:
            return jsonify({"error": f"Erreur téléchargement: {result.stderr[-300:]}"}), 500

        trimmed_path = audio_path.replace(".mp3", "_trimmed.mp3")
        subprocess.run([
            "ffmpeg", "-i", audio_path, "-t", "120",
            "-ac", "1", "-ar", "22050", trimmed_path, "-y"
        ], capture_output=True)

        final_audio = trimmed_path if os.path.exists(trimmed_path) else audio_path

        headers = {"xi-api-key": ELEVENLABS_API_KEY}
        with open(final_audio, "rb") as af:
            response = requests.post(
                "https://api.elevenlabs.io/v1/voices/add",
                headers=headers,
                data={"name": voice_name, "description": "Voix clonée depuis YouTube"},
                files={"files": (os.path.basename(final_audio), af, "audio/mpeg")}
            )

        if response.status_code != 200:
            return jsonify({"error": f"Erreur ElevenLabs: {response.text}"}), 500

        voice_id = response.json().get("voice_id")
        voices = load_voices()
        voices.append({"id": voice_id, "name": voice_name, "source": youtube_url})
        save_voices(voices)

        for f in [audio_path, trimmed_path]:
            try: os.remove(f)
            except: pass

        return jsonify({"voice_id": voice_id, "name": voice_name, "message": "Voix clonée avec succès !"})

    except subprocess.TimeoutExpired:
        return jsonify({"error": "Timeout: la vidéo est trop longue"}), 500
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route("/api/voices", methods=["GET"])
def get_voices():
    return jsonify(load_voices())

@app.route("/api/delete-voice", methods=["POST"])
def delete_voice():
    data = request.json
    voice_id = data.get("voice_id")
    headers = {"xi-api-key": ELEVENLABS_API_KEY}
    requests.delete(f"https://api.elevenlabs.io/v1/voices/{voice_id}", headers=headers)
    voices = [v for v in load_voices() if v["id"] != voice_id]
    save_voices(voices)
    return jsonify({"message": "Voix supprimée"})

# ─── BEATS ──────────────────────────────────────────────────────────────────────

@app.route("/api/upload-beat", methods=["POST"])
def upload_beat():
    if "beat" not in request.files:
        return jsonify({"error": "Pas de fichier"}), 400
    f = request.files["beat"]
    name = request.form.get("name", f.filename)
    filename = f"{uuid.uuid4()}.mp3"
    raw_path = f"/tmp/{uuid.uuid4()}_raw"
    f.save(raw_path)
    out_path = BEATS_DIR / filename
    # Convert to mp3
    subprocess.run(["ffmpeg", "-i", raw_path, "-q:a", "2", str(out_path), "-y"], capture_output=True)
    os.remove(raw_path)

    beats = load_beats()
    beats.append({"id": filename, "name": name, "url": f"/files/beats/{filename}"})
    save_beats(beats)
    return jsonify({"id": filename, "name": name, "url": f"/files/beats/{filename}"})

@app.route("/api/beats", methods=["GET"])
def get_beats():
    return jsonify(load_beats())

@app.route("/api/delete-beat", methods=["POST"])
def delete_beat():
    data = request.json
    bid = data.get("id")
    beats = [b for b in load_beats() if b["id"] != bid]
    save_beats(beats)
    try: (BEATS_DIR / bid).unlink()
    except: pass
    return jsonify({"message": "Beat supprimé"})

def load_beats():
    bf = BEATS_DIR / "beats.json"
    if bf.exists():
        with open(bf) as f:
            return json.load(f)
    return []

def save_beats(beats):
    with open(BEATS_DIR / "beats.json", "w") as f:
        json.dump(beats, f)

# ─── GENERATE SINGLE ─────────────────────────────────────────────────────────────

STYLE_SETTINGS = {
    "triste":    {"stability": 0.72, "similarity_boost": 0.85, "style": 0.4,  "speaking_rate": 0.82},
    "chill":     {"stability": 0.65, "similarity_boost": 0.80, "style": 0.2,  "speaking_rate": 0.88},
    "énervé":    {"stability": 0.30, "similarity_boost": 0.90, "style": 0.85, "speaking_rate": 1.15},
    "melodique": {"stability": 0.75, "similarity_boost": 0.85, "style": 0.5,  "speaking_rate": 0.92},
    "agressif":  {"stability": 0.20, "similarity_boost": 0.95, "style": 1.0,  "speaking_rate": 1.25},
    "conscient": {"stability": 0.60, "similarity_boost": 0.80, "style": 0.3,  "speaking_rate": 0.93},
}

# Vocal effects per style (ffmpeg filter_complex)
VOCAL_FX = {
    "triste":    "aecho=0.8:0.7:60:0.4,equalizer=f=200:t=q:w=1:g=3",
    "chill":     "aecho=0.6:0.5:40:0.3,equalizer=f=3000:t=q:w=1:g=2",
    "énervé":    "acompressor=threshold=-12dB:ratio=4:attack=5:release=50,equalizer=f=1000:t=q:w=1:g=4",
    "melodique": "aecho=0.7:0.6:50:0.35,equalizer=f=4000:t=q:w=1:g=3",
    "agressif":  "acompressor=threshold=-10dB:ratio=6:attack=3:release=30,equalizer=f=800:t=q:w=1:g=5",
    "conscient": "aecho=0.5:0.4:30:0.2,equalizer=f=2500:t=q:w=1:g=2",
}

@app.route("/api/generate-single", methods=["POST"])
def generate_single():
    data = request.json
    voice_id   = data.get("voice_id")
    sections   = data.get("sections", [])   # [{type, lyrics}]
    style      = data.get("style", "chill")
    title      = data.get("title", "Sans titre")
    beat_id    = data.get("beat_id")        # optional
    vocal_vol  = float(data.get("vocal_vol", 1.0))    # 0.5 - 2.0
    beat_vol   = float(data.get("beat_vol", 0.5))     # 0.1 - 1.0
    add_fx     = data.get("add_fx", True)

    if not voice_id or not sections:
        return jsonify({"error": "Voix et sections requises"}), 400

    # Build full lyrics from sections
    full_lyrics = "\n\n".join(
        s["lyrics"] for s in sections if s.get("lyrics","").strip()
    )
    if not full_lyrics.strip():
        return jsonify({"error": "Paroles vides"}), 400

    settings = STYLE_SETTINGS.get(style, STYLE_SETTINGS["chill"])

    # 1. Generate vocals via ElevenLabs
    headers = {"xi-api-key": ELEVENLABS_API_KEY, "Content-Type": "application/json"}
    payload = {
        "text": full_lyrics,
        "model_id": "eleven_multilingual_v2",
        "voice_settings": {
            "stability": settings["stability"],
            "similarity_boost": settings["similarity_boost"],
            "style": settings["style"],
            "use_speaker_boost": True
        }
    }
    resp = requests.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
        headers=headers, json=payload, stream=True
    )
    if resp.status_code != 200:
        return jsonify({"error": f"Erreur ElevenLabs: {resp.text}"}), 500

    vocals_raw = f"/tmp/{uuid.uuid4()}_vocals_raw.mp3"
    with open(vocals_raw, "wb") as f:
        for chunk in resp.iter_content(8192):
            f.write(chunk)

    vocals_fx = f"/tmp/{uuid.uuid4()}_vocals_fx.mp3"

    # 2. Apply vocal FX
    if add_fx:
        fx = VOCAL_FX.get(style, "")
        subprocess.run([
            "ffmpeg", "-i", vocals_raw,
            "-af", fx,
            "-q:a", "2", vocals_fx, "-y"
        ], capture_output=True)
    else:
        vocals_fx = vocals_raw

    # 3. Mix with beat if provided
    final_id = f"{uuid.uuid4()}.mp3"
    final_path = SONGS_DIR / final_id

    if beat_id:
        beat_path = BEATS_DIR / beat_id
        if beat_path.exists():
            # Get duration of vocals
            dur_result = subprocess.run([
                "ffprobe", "-v", "quiet", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", vocals_fx
            ], capture_output=True, text=True)
            vocals_dur = float(dur_result.stdout.strip() or "0")

            # Mix: loop beat to match vocals length, then mix
            subprocess.run([
                "ffmpeg",
                "-i", vocals_fx,
                "-stream_loop", "-1", "-i", str(beat_path),
                "-filter_complex",
                f"[0:a]volume={vocal_vol}[v];[1:a]volume={beat_vol}[b];[v][b]amix=inputs=2:duration=first:dropout_transition=3[out]",
                "-map", "[out]",
                "-t", str(vocals_dur + 2),
                "-q:a", "2", str(final_path), "-y"
            ], capture_output=True)
        else:
            # No beat file, just copy vocals
            subprocess.run(["cp", vocals_fx, str(final_path)])
    else:
        subprocess.run(["cp", vocals_fx, str(final_path)])

    # Cleanup
    for f in [vocals_raw, vocals_fx]:
        try:
            if f != vocals_raw: os.remove(f)
        except: pass
    try: os.remove(vocals_raw)
    except: pass

    # Save metadata
    meta_file = SONGS_DIR / "songs.json"
    songs = []
    if meta_file.exists():
        with open(meta_file) as f:
            songs = json.load(f)

    songs.insert(0, {
        "id": final_id,
        "title": title,
        "style": style,
        "sections": sections,
        "beat_id": beat_id,
        "url": f"/files/songs/{final_id}"
    })
    with open(meta_file, "w") as f:
        json.dump(songs, f)

    return jsonify({"url": f"/files/songs/{final_id}", "filename": final_id})

@app.route("/api/songs", methods=["GET"])
def get_songs():
    meta_file = SONGS_DIR / "songs.json"
    if meta_file.exists():
        with open(meta_file) as f:
            return jsonify(json.load(f))
    return jsonify([])

@app.route("/api/delete-song", methods=["POST"])
def delete_song():
    data = request.json
    filename = data.get("filename")
    meta_file = SONGS_DIR / "songs.json"
    if meta_file.exists():
        with open(meta_file) as f:
            songs = json.load(f)
        songs = [s for s in songs if s["id"] != filename]
        with open(meta_file, "w") as f:
            json.dump(songs, f)
    return jsonify({"message": "Supprimé"})

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 7860))
    app.run(host="0.0.0.0", port=port, debug=False)
