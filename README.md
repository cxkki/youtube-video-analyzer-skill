# YouTube Video Analyzer — a Claude Code skill

Give your agent a **YouTube, TikTok or Instagram** link (or a local video) and get back:

- **the full transcript** (`.txt` + timestamped `.srt`),
- **every scene cut into its own clip** with ffmpeg, plus a thumbnail per scene,
- **an agent-written review**: summary, timestamped chapters, key points, editing/visual analysis, critique and the best moments for Shorts/Reels.

Works with [Claude Code](https://claude.com/claude-code) and any agent that reads `SKILL.md` skills. The script also runs on its own.

## Output

```
video-analysis/<video title>/
├── video.mp4
├── transcript.txt        # full speech
├── transcript.srt        # timestamped subtitles
├── scenes/
│   ├── scene_001.mp4     # one clip per scene
│   ├── scene_001.jpg     # thumbnail
│   └── ...
├── scenes.json           # scene times + the speech inside each scene
├── REPORT.md             # scene table + speech per scene
└── ANALYSIS.md           # agent review (written by the agent, not the script)
```

## How it works

1. **yt-dlp** downloads the video (YouTube, TikTok, Instagram Reels/posts and [many more sites](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md)) and only the caption track in the spoken language (no auto-translated tracks, which avoids HTTP 429).
2. No captions? **faster-whisper** transcribes it — GPU first, CPU fallback. If voice-activity detection finds nothing (music, singing) it retries without VAD. Audio is decoded with ffmpeg, not PyAV.
3. **ffmpeg** finds scene changes with `select='gt(scene,0.3)'`.
4. The whole video is encoded in **one ffmpeg pass**: keyframes are forced at every cut, the segment muxer splits it, and thumbnails come from the same decode. Clips are frame-accurate (≤1 frame off) and fast.
5. Speech is mapped to scenes using word-level timestamps.
6. The agent reads the transcript and thumbnails and writes `ANALYSIS.md`.

Example: 3.5 min 1080p video, 58 scenes → **~81 s** on a GTX 1050 Ti + 12-core CPU.

## Install

Requirements: Python 3.9+, `ffmpeg` on your PATH.

```bash
git clone https://github.com/cxkki/youtube-video-analyzer-skill
cd youtube-video-analyzer-skill
pip install -r requirements.txt
# optional, recommended for TikTok (browser impersonation):
pip install "yt-dlp[default,curl-cffi]"
# optional, faster transcription on NVIDIA GPUs:
pip install nvidia-cublas-cu12 "nvidia-cudnn-cu12>=9,<10"
```

Add the skill to Claude Code:

```bash
# macOS / Linux
cp -r youtube-video-analyzer ~/.claude/skills/
```

```powershell
# Windows
Copy-Item -Recurse youtube-video-analyzer $HOME\.claude\skills\
```

Then just ask: *"analyze this video: https://www.youtube.com/watch?v=..."* (or a `tiktok.com/@user/video/...` / `instagram.com/reel/...` link)

## Run the script directly

```bash
python youtube-video-analyzer/scripts/analyze.py "https://www.youtube.com/watch?v=..." --out video-analysis
```

| Flag | |
|---|---|
| `--lang en` | spoken language (auto-detected if omitted) |
| `--whisper` | ignore YouTube captions, transcribe with whisper |
| `--model small` | `tiny` / `base` / `small` / `medium` / `large-v3` |
| `--threshold 0.3` | scene sensitivity (lower = more scenes; try `0.15` for single-room TikTok/Reels) |
| `--min-scene 1.0` | minimum scene length in seconds |
| `--copy` | stream-copy cuts: much faster, but cuts snap to keyframes |
| `--device auto` | `auto` / `cuda` / `cpu` |
| `--no-scenes` | transcript only |
| `--cookies-from-browser firefox` | when YouTube asks you to sign in, or Instagram/TikTok wants a login |

## Troubleshooting

- **"Sign in to confirm you're not a bot"** — usually caused by a VPN IP. Exclude `python` from the VPN (split tunneling), or use `--cookies-from-browser`.
- **Instagram: "login required" / empty media** — Instagram often blocks logged-out downloads. Use `--cookies-from-browser`. Private posts can't be downloaded.
- **TikTok: "IP address is blocked" / impersonation warning** — install `yt-dlp[default,curl-cffi]`; VPN IPs are often blocked too.
- **Carousel posts** — only the first video is analyzed.
- **Other yt-dlp errors** — `pip install -U yt-dlp`.
- **Whisper can't use the GPU** — it falls back to CPU automatically; install the CUDA wheels above.

Respect each platform's Terms of Service and copyright: only download and process videos you own or have the right to use.

## License

MIT
