---
name: youtube-video-analyzer
description: Analyze a YouTube, TikTok or Instagram (Reels/post) link or a local video file - automatically transcribe all speech (transcript.txt + .srt; uses the video's own captions when available, otherwise faster-whisper), detect every scene with ffmpeg and cut each one into its own mp4 clip + thumbnail, write a scene-by-speech report, then review the video as an agent and write ANALYSIS.md (summary, timestamped chapters, key points, visual storytelling, critique, best clips for Shorts). Use for requests like "analyze this video", "transcribe this video", "get the transcript", "split into scenes", "cut the scenes", "summarize this YouTube video", "analyze this TikTok/Reel".
---

# YouTube Video Analyzer

One command: download → transcribe → detect scenes → cut every scene into its own clip with ffmpeg → report. Then you (the agent) review the video.

## Run

```bash
python ~/.claude/skills/youtube-video-analyzer/scripts/analyze.py "<YouTube/TikTok/Instagram url or video path>" --out "<output folder>"
```

Run it in the background for long videos (>10 min). If the user names no output folder, use `video-analysis/` in the working directory.

### Options
| Flag | What it does |
|---|---|
| `--lang en` | Spoken language (caption selection + whisper). Auto-detected if omitted. |
| `--whisper` | Ignore YouTube captions and transcribe with faster-whisper (better punctuation; use when auto-captions are poor). |
| `--model small` | Whisper model: `tiny`/`base`/`small`/`medium`/`large-v3`. Bigger = more accurate but slower. `small` is a good default on modest hardware. |
| `--threshold 0.3` | Scene-change sensitivity (0-1). Too few scenes → `0.2`, too many → `0.4`. Single-location vertical videos (TikTok/Reels, same room and lighting) often give just 1 scene at 0.3 → re-run with `0.15`. |
| `--min-scene 1.0` | Scenes shorter than this (seconds) merge into the previous one. |
| `--copy` | Cut without re-encoding (very fast, but cuts snap to the nearest keyframe). Default: frame-accurate cut (libx264). |
| `--no-scenes` | Transcript only. |
| `--device auto` | Whisper device: `auto` (GPU first), `cuda`, `cpu`. |
| `--parallel` | Run transcription and scene cutting at the same time. Usually slower (whisper starves for CPU) - avoid. |
| `--cookies-from-browser firefox` | Use the browser's login when YouTube says "confirm you're not a bot" or Instagram/TikTok want a login. Ask the user first. |

Example timing (3.5 min 1080p video, 58 scenes, whisper `small`, GTX 1050 Ti + 12-core CPU): CPU 159 s → GPU 110 s → GPU + single-pass cutting **81 s**. Clips are frame-accurate.

Works for any site yt-dlp supports. YouTube folders use the video title; TikTok/Instagram folders are named `<Platform> <creator> <id>` (their titles are hashtag captions). For Instagram carousels only the first video is analyzed. TikTok/Instagram rarely have captions, so whisper usually transcribes them.

## Output (`<out>/<video title>/`)
- `video.mp4` – downloaded video
- `transcript.txt` – all speech as plain text
- `transcript.srt` – timestamped subtitles
- `scenes/scene_001.mp4 …` – one clip per scene, `scene_001.jpg` thumbnail
- `scenes.json` – scene list (start/end/length + the speech inside each scene)
- `REPORT.md` – scene table + speech per scene

## Agent review (REQUIRED after every run)
When the script finishes, review the video yourself and write `ANALYSIS.md` into the output folder, even if the user did not ask separately.

1. Read `transcript.txt`, `REPORT.md` and `scenes.json`.
2. Look at thumbnails to understand the visuals: all of them if ≤12 scenes, otherwise make contact sheets and read those:
   `ffmpeg -i "<out>/scenes/scene_%03d.jpg" -vf "scale=240:-2,tile=8x5" contact_%d.jpg` (thumbnails go left→right, top→bottom; 40 per sheet).
3. Write `ANALYSIS.md` in the user's language with these sections:
   - **Summary** – 3-5 sentences: what the video is about and who it is for.
   - **Chapters** – timestamped list (`0:00 Intro`), paste-ready for a YouTube description, with scene numbers.
   - **Key points** – bullets, short quotes where useful (≤15 words each).
   - **Visual storytelling** – scene count, average scene length, editing pace, what is on screen (talking head, screen recording, b-roll, graphics...).
   - **Critique** – strengths, weaknesses, claims to double-check, suggestions for the creator (hook, pacing, structure).
   - **Best clips for Shorts/Reels** – 3-5 scenes: scene no., time, why.
4. In chat, give the user a short summary + chapters + the path to `ANALYSIS.md`; do not paste the whole report.

Auto-generated captions often misspell names and brands - point out obvious ones. Do not quote song lyrics or long copyrighted text; summarize instead.

## Troubleshooting
- "Sign in to confirm you're not a bot" → usually a VPN IP. Exclude `python` from the VPN (split tunneling) or turn the VPN off; otherwise, with the user's OK, add `--cookies-from-browser firefox` (or chrome/edge). Chrome may not expose cookies while it is open; Firefox is the most reliable.
- Instagram "login required" / empty media → Instagram often blocks logged-out downloads; with the user's OK use `--cookies-from-browser`. Private posts can't be downloaded.
- TikTok "IP address is blocked" or an impersonation warning → `python -m pip install "yt-dlp[default,curl-cffi]"` (ask first); VPN IPs are often blocked.
- Other `yt-dlp` errors: `python -m pip install -U yt-dlp` (YouTube changes often).
- If whisper can't use the GPU (e.g. cublas64_12.dll missing) the script falls back to CPU. For NVIDIA GPUs: `python -m pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12>=9,<10"`.
- Audio is decoded with ffmpeg instead of PyAV (PyAV 19 breaks faster-whisper) - keep it that way.
- Requirements: `ffmpeg` on PATH, `python -m pip install yt-dlp faster-whisper`.
