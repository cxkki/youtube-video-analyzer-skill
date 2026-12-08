"""YouTube / TikTok / Instagram (or local) video analysis: full transcript + ffmpeg scene split.

Usage:
  python analyze.py <video_url_or_local_file> [--out DIR] [--threshold 0.3]
                    [--whisper] [--model small] [--lang tr] [--min-scene 1.0] [--copy]

Outputs (in OUT/<video title>/):
  video.mp4            downloaded video (URL sources only)
  transcript.txt       full speech as plain text
  transcript.srt       timestamped subtitles
  scenes/scene_001.mp4 each detected scene as its own clip
  scenes/scene_001.jpg first-frame thumbnail of each scene
  scenes.json          scene list with start/end and the speech inside each scene
  REPORT.md            human-readable summary (scene table + speech per scene)
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, text=True, encoding="utf-8", errors="replace", **kw)


def safe_name(s):
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", s).strip(" .")
    s = re.sub(r"[^\w\s.,()\-]", "", s)  # drop emoji/symbols (e.g. ⚠, ₺)
    s = re.sub(r"\s+", " ", s)[:50].strip(" .")  # Windows MAX_PATH: keep folder names short
    return s or "video"


def ts_srt(t):
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def ts_short(t):
    m, s = divmod(int(t), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def probe_duration(path):
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", str(path)], capture_output=True)
    return float(r.stdout.strip())


# ---------------------------------------------------------------- download
def download(url, workdir, lang, cookies_browser=None):
    import yt_dlp
    # retries + longer timeout: TikTok/Instagram connections are often flaky
    base = {"retries": 5, "extractor_retries": 3, "socket_timeout": 30}
    if cookies_browser:
        base["cookiesfrombrowser"] = (cookies_browser,)
    with yt_dlp.YoutubeDL({**base, "quiet": True, "skip_download": True, "noplaylist": True}) as y:
        info = y.extract_info(url, download=False)
    multi = bool(info.get("entries"))
    if multi:  # Instagram carousel / multi-video post: analyze the first video
        info = next(e for e in info["entries"] if e)
    platform = (info.get("extractor_key") or info.get("extractor") or "web").split(":")[0]
    title = info.get("title") or (info.get("description") or "")[:100] or info.get("id")
    if "youtube" in platform.lower():
        folder = title
    else:  # TikTok/Instagram "titles" are captions full of hashtags -> creator + id
        who = info.get("uploader") or info.get("channel") or info.get("uploader_id") or ""
        folder = f"{platform} {who} {info.get('id')}"
    out = workdir / safe_name(folder)
    out.mkdir(parents=True, exist_ok=True)
    common = {**base, "outtmpl": str(out / "video.%(ext)s"), "quiet": True,
              "no_warnings": True, "noprogress": True, "noplaylist": True}
    if multi:
        common["playlist_items"] = "1"
    with yt_dlp.YoutubeDL({**common,
                           "format": "bv*[ext=mp4][height<=1080]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b",
                           "merge_output_format": "mp4"}) as y:
        y.download([url])
    video = next(out.glob("video.mp4"), None) or next(
        p for p in out.glob("video.*") if p.suffix not in (".vtt", ".part"))

    # pick ONE subtitle track in the spoken language (never auto-translations -> avoids HTTP 429)
    spoken = (lang or info.get("language") or "").split("-")[0]
    manual = info.get("subtitles") or {}
    auto = info.get("automatic_captions") or {}
    pick, is_auto = None, False
    for code in [c for c in (lang, spoken) if c]:
        hit = [k for k in manual if k == code or k.startswith(code + "-")]
        if hit:
            pick = hit[0]
            break
    if not pick:
        for code in [c for c in (lang, spoken) if c]:
            for k in (f"{code}-orig", code):
                if k in auto:
                    pick, is_auto = k, True
                    break
            if pick:
                break
    vtt = None
    if pick:
        try:
            with yt_dlp.YoutubeDL({**common, "skip_download": True, "subtitleslangs": [pick],
                                   "writesubtitles": not is_auto, "writeautomaticsub": is_auto,
                                   "subtitlesformat": "vtt"}) as y:
                y.download([url])
            vtt = next(out.glob("video.*.vtt"), None)
        except Exception as e:  # noqa: BLE001 - fall back to whisper
            print(f"      could not download captions ({e.__class__.__name__}), falling back to whisper", flush=True)
    meta = {"title": title, "url": url, "uploader": info.get("uploader"), "platform": platform,
            "duration": info.get("duration"), "id": info.get("id")}
    return out, video, vtt, meta


# ---------------------------------------------------------------- transcript
def parse_vtt(path):
    """Parse (auto) YouTube VTT into de-duplicated segments."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    segs = []
    blocks = re.split(r"\n\s*\n", text)
    tre = re.compile(r"(\d+:)?(\d\d):(\d\d)\.(\d\d\d)\s*-->\s*(\d+:)?(\d\d):(\d\d)\.(\d\d\d)")

    def sec(h, m, s, ms):
        return int((h or "0:")[:-1]) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000

    for b in blocks:
        lines = b.strip().splitlines()
        for i, ln in enumerate(lines):
            mt = tre.search(ln)
            if mt:
                g = mt.groups()
                st, en = sec(*g[:4]), sec(*g[4:])
                body = " ".join(lines[i + 1:])
                body = re.sub(r"<[^>]+>", "", body)
                body = re.sub(r"\s+", " ", body).strip()
                if body:
                    segs.append([st, en, body])
                break
    # auto-subs repeat the previous line as a rolling window: drop overlap
    out = []
    for st, en, body in segs:
        if out:
            prev = out[-1][2]
            if body == prev or prev.endswith(body):
                out[-1][1] = max(out[-1][1], en)
                continue
            if body.startswith(prev):
                body = body[len(prev):].strip()
                if not body:
                    continue
        out.append([st, en, body])
    return [{"start": s, "end": e, "text": t} for s, e, t in out]


def load_audio(video):
    """Decode audio with ffmpeg to 16 kHz mono float32 (avoids PyAV version issues)."""
    import numpy as np
    r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(video), "-vn",
                        "-ac", "1", "-ar", "16000", "-f", "f32le", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, dtype=np.float32).copy()


def add_nvidia_dll_dirs():
    """Make pip-installed CUDA libs (nvidia-cublas-cu12, nvidia-cudnn-cu12) loadable on Windows."""
    import site
    for sp in site.getsitepackages() + [site.getusersitepackages()]:
        nv = Path(sp) / "nvidia"
        if nv.is_dir():
            for b in nv.glob("*/bin"):
                os.environ["PATH"] = str(b) + os.pathsep + os.environ.get("PATH", "")
                if hasattr(os, "add_dll_directory"):
                    os.add_dll_directory(str(b))


def whisper_transcribe(video, model_size, lang, device="auto"):
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    import warnings
    warnings.filterwarnings("ignore")
    add_nvidia_dll_dirs()
    from faster_whisper import WhisperModel
    audio = load_audio(video)
    model = None
    tries = [("cuda", "float16"), ("cuda", "int8"), ("cpu", "int8")]
    if device != "auto":
        tries = [t for t in tries if t[0] == device]
    for device, ctype in tries:
        try:
            model = WhisperModel(model_size, device=device, compute_type=ctype)
            # force a tiny run to surface CUDA/cuDNN errors early
            print(f"[whisper] model={model_size} device={device} compute={ctype}", flush=True)
            print(f"[whisper] audio: {len(audio) / 16000:.1f}s", flush=True)
            segments, info = model.transcribe(audio, language=lang or None, vad_filter=True,
                                              beam_size=5, word_timestamps=True)
            segments = list(segments)
            if not segments:
                # VAD drops singing/music-backed speech: retry without it
                print("[whisper] VAD found no speech (music?), retrying without it…", flush=True)
                segments, info = model.transcribe(audio, language=lang or None, vad_filter=False,
                                                  beam_size=5, word_timestamps=True)
            result = []
            for s in segments:
                words = [{"start": w.start, "end": w.end, "text": w.word} for w in (s.words or [])]
                result.append({"start": s.start, "end": s.end, "text": s.text.strip(), "words": words})
                print(f"  [{ts_short(s.start)}] {s.text.strip()}", flush=True)
            print(f"[whisper] detected language: {info.language}", flush=True)
            return result
        except Exception as e:  # noqa: BLE001 - fall through to next device
            print(f"[whisper] {device}/{ctype} failed: {e}", flush=True)
            model = None
    raise RuntimeError("faster-whisper could not run on any device")


def write_transcript(segs, out):
    (out / "transcript.txt").write_text(
        "\n".join(s["text"] for s in segs) + "\n", encoding="utf-8")
    with open(out / "transcript.srt", "w", encoding="utf-8") as f:
        for i, s in enumerate(segs, 1):
            f.write(f"{i}\n{ts_srt(s['start'])} --> {ts_srt(s['end'])}\n{s['text']}\n\n")


# ---------------------------------------------------------------- scenes
FF_THREADS = []  # e.g. ["-threads", "4"] when sharing the CPU with whisper


def detect_scenes(video, threshold, min_scene, duration):
    cmd = ["ffmpeg", "-hide_banner", "-nostats", *FF_THREADS, "-i", str(video), "-an", "-sn",
           "-vf", f"select='gt(scene,{threshold})',showinfo", "-f", "null", "-"]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    cuts = [float(m) for m in re.findall(r"pts_time:([\d.]+)", r.stderr)]
    bounds = [0.0]
    for c in cuts:
        if c - bounds[-1] >= min_scene and duration - c >= min_scene:
            bounds.append(c)
    bounds.append(duration)
    return [(bounds[i], bounds[i + 1]) for i in range(len(bounds) - 1)]


def cut_scenes(video, scenes, out, copy):
    sd = out / "scenes"
    if sd.exists():
        shutil.rmtree(sd)
    sd.mkdir()
    # ONE ffmpeg pass: encode the whole video once, force keyframes at every cut, split with the
    # segment muxer, and grab one thumbnail per scene from the same decode.
    cuts = ",".join(f"{st:.3f}" for st, _ in scenes[1:])
    thumb_t = [st + min(0.2, (en - st) / 2) for st, en in scenes]
    sel = "+".join(f"lt(prev_pts*TB\\,{t:.3f})*gte(pts*TB\\,{t:.3f})" for t in thumb_t)
    graph = f"[0:v]split=2[v][t];[t]select='{sel}',scale=480:-2[th]"
    if copy:
        enc = ["-map", "0:v:0", "-map", "0:a:0?", "-c", "copy"]
        graph = f"[0:v]select='{sel}',scale=480:-2[th]"
    else:
        enc = ["-map", "[v]", "-map", "0:a:0?", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
               "-c:a", "aac", "-b:a", "160k"]
        if cuts:
            enc += ["-force_key_frames", cuts]
    seg = ["-f", "segment", "-reset_timestamps", "1", "-segment_start_number", "1",
           "-segment_format_options", "movflags=+faststart"]
    if cuts:
        seg += ["-segment_times", cuts]
    else:
        seg += ["-segment_time", "999999"]
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *FF_THREADS, "-i", str(video),
         "-filter_complex", graph,
         *enc, *FF_THREADS, *seg, str(sd / "scene_%03d.mp4"),
         "-map", "[th]", "-fps_mode", "passthrough", "-q:v", "3", "-start_number", "1",
         str(sd / "scene_%03d.jpg")])
    for i, (st, en) in enumerate(scenes, 1):
        print(f"  scene_{i:03}  {ts_short(st)} - {ts_short(en)}  ({en - st:.1f}s)", flush=True)


# ---------------------------------------------------------------- report
def build_report(out, meta, scenes, segs, source):
    # word-level units when whisper gave them, else whole segments
    units = []
    for s in segs:
        if s.get("words"):
            units += [(w["start"], w["end"], w["text"], True) for w in s["words"]]
        else:
            units.append((s["start"], s["end"], s["text"], False))
    items = []
    for i, (st, en) in enumerate(scenes, 1):
        last = i == len(scenes)
        parts = [(t, is_word) for a, b, t, is_word in units
                 if (a + b) / 2 >= st and ((a + b) / 2 < en or last)]
        speech = "".join(t if w else " " + t for t, w in parts)
        speech = re.sub(r"\s+", " ", speech).strip()
        items.append({"scene": i, "file": f"scenes/scene_{i:03}.mp4", "thumb": f"scenes/scene_{i:03}.jpg",
                      "start": round(st, 3), "end": round(en, 3), "duration": round(en - st, 3),
                      "speech": speech})
    (out / "scenes.json").write_text(json.dumps({"meta": meta, "transcript_source": source,
                                                 "scenes": items}, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    lines = [f"# {meta.get('title')}", ""]
    if meta.get("url"):
        lines.append(f"- Source: {meta['url']}")
    lines += [f"- Duration: {ts_short(scenes[-1][1])}", f"- Scenes: {len(scenes)}",
              f"- Transcript source: {source}", "", "## Scenes", "",
              "| # | Start | End | Length | Speech |", "|---|---|---|---|---|"]
    for it in items:
        sp = it["speech"].replace("|", "/")
        sp = (sp[:140] + "…") if len(sp) > 140 else sp
        lines.append(f"| [{it['scene']}]({it['file']}) | {ts_short(it['start'])} | {ts_short(it['end'])} | "
                     f"{it['duration']:.1f}s | {sp} |")
    lines += ["", "## Speech per scene", ""]
    for it in items:
        lines += [f"### Scene {it['scene']} ({ts_short(it['start'])} - {ts_short(it['end'])})",
                  f"![]({it['thumb']})", "", it["speech"] or "_(no speech)_", ""]
    (out / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("--out", default=str(Path.cwd() / "video-analysis"))
    ap.add_argument("--threshold", type=float, default=0.3, help="scene change sensitivity 0-1 (lower = more scenes)")
    ap.add_argument("--min-scene", type=float, default=1.0, help="minimum scene length in seconds")
    ap.add_argument("--whisper", action="store_true", help="ignore platform captions, transcribe with faster-whisper")
    ap.add_argument("--model", default="small", help="whisper model: tiny/base/small/medium/large-v3")
    ap.add_argument("--lang", default=None, help="speech language code, e.g. tr, en (auto if omitted)")
    ap.add_argument("--copy", action="store_true", help="cut with stream copy (fast, cuts snap to keyframes)")
    ap.add_argument("--no-scenes", action="store_true")
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"], help="whisper device")
    ap.add_argument("--ffmpeg-threads", type=int, default=0, help="ffmpeg threads in parallel mode (default cores/3)")
    ap.add_argument("--parallel", action="store_true",
                    help="run transcript and scene cutting at the same time (usually slower: whisper starves for CPU)")
    ap.add_argument("--cookies-from-browser", default=None,
                    help="use this browser's login (YouTube 'not a bot', Instagram/TikTok login walls) (firefox, chrome, edge, brave)")
    a = ap.parse_args()

    workdir = Path(a.out).resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    src = a.source
    if re.match(r"https?://", src):
        print("[1/4] downloading (yt-dlp)…", flush=True)
        try:
            out, video, vtt, meta = download(src, workdir, a.lang, a.cookies_from_browser)
        except Exception as e:  # noqa: BLE001
            msg = str(e).lower()
            if "not a bot" in msg or "sign in" in msg:
                sys.exit("\nERROR: YouTube asked to confirm you are not a bot (try turning off your VPN) or re-run "
                         "with --cookies-from-browser firefox|chrome|edge.")
            if any(k in msg for k in ("login", "log in", "cookies", "private", "rate-limit", "empty media")):
                sys.exit("\nERROR: the site wants you to log in, or the post is private/restricted (common on "
                         "Instagram/TikTok). If the post is public, re-run with --cookies-from-browser firefox|chrome|edge.")
            raise
    else:
        video = Path(src).resolve()
        out = workdir / safe_name(video.stem)
        out.mkdir(parents=True, exist_ok=True)
        vtt, meta = None, {"title": video.stem, "url": None}
    print(f"      folder: {out}", flush=True)
    duration = probe_duration(video)

    timings = {}

    def do_transcript():
        t0 = time.perf_counter()
        print("[2/4] transcript…", flush=True)
        segs, source = [], None
        if vtt and not a.whisper:
            segs = parse_vtt(vtt)
            source = f"{meta.get('platform') or 'YouTube'} captions ({vtt.name.split('.')[1]})"
        if not segs:
            segs = whisper_transcribe(video, a.model, a.lang, a.device)
            source = f"faster-whisper ({a.model})"
        write_transcript(segs, out)
        for v in out.glob("video.*.vtt"):
            v.unlink()
        timings["transcript"] = time.perf_counter() - t0
        print(f"      {len(segs)} lines -> transcript.txt / transcript.srt ({source})", flush=True)
        return segs, source

    def do_scenes():
        t0 = time.perf_counter()
        if a.no_scenes:
            return [(0.0, duration)]
        print(f"[3/4] detecting scenes (threshold {a.threshold})…", flush=True)
        scenes = detect_scenes(video, a.threshold, a.min_scene, duration)
        print(f"      {len(scenes)} scenes found, cutting…", flush=True)
        cut_scenes(video, scenes, out, a.copy)
        timings["scenes"] = time.perf_counter() - t0
        return scenes

    t_all = time.perf_counter()
    if not a.parallel:
        segs, source = do_transcript()
        scenes = do_scenes()
    else:
        # whisper (GPU) and ffmpeg scene cutting (CPU) run at the same time;
        # cap ffmpeg threads so whisper's CPU-side work is not starved
        n = a.ffmpeg_threads or max(1, (os.cpu_count() or 4) // 3)
        FF_THREADS[:] = ["-threads", str(n)]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=1) as ex:
            fut = ex.submit(do_scenes)
            segs, source = do_transcript()
            scenes = fut.result()
    timings["total (transcript+scenes)"] = time.perf_counter() - t_all

    print("[4/4] writing report…", flush=True)
    print("      timings: " + ", ".join(f"{k} {v:.1f}s" for k, v in timings.items()), flush=True)
    build_report(out, meta, scenes, segs, source)
    print(f"\nDONE: {out}\n  REPORT.md, transcript.txt, transcript.srt, scenes.json, scenes/", flush=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
