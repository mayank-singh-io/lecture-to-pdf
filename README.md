# Lecture videos to PDF notes

Turns lecture videos into PDF notes: each screenshot (slide, diagram, derivation) sits beside the captions
spoken up to that point, with timestamps. It works from a YouTube link or from videos already on your computer.

Everything is processed on your computer. Nothing is summarised, rewritten or sent to an AI service.

**Windows only.** It has been tested on one Windows 10 laptop, not on any other computer.

## Quick start (no coding)

1. On this GitHub page choose **Code → Download ZIP**, then right-click the ZIP and choose **Extract All**.
2. Open the extracted folder and double-click **Start.bat**.
   If Windows shows "Windows protected your PC", choose **More info → Run anyway**.
3. Answer the questions:
   - It checks the required programs. It asks before installing anything.
   - Choose a YouTube link, or a folder of videos.
   - Choose where to save the PDFs.
4. Wait. Progress shows in the window. When it finishes, the PDF folder opens.

You can also **drag a folder of videos onto Start.bat**.

The first run needs internet to install things. An hour of video takes very roughly 5 to 10 minutes on a laptop.

## What you need

| Program | Version | Used for | Manual install |
|---|---|---|---|
| Python | 3.11 to 3.14 (tested: 3.14.6) | runs the tool | `winget install -e --id Python.Python.3.14` |
| FFmpeg (with ffprobe) | recent | reads video | `winget install -e --id Gyan.FFmpeg` |
| Tesseract OCR | 5.x | reads text in screenshots | `winget install -e --id UB-Mannheim.TesseractOCR` |
| Node.js | LTS or newer | YouTube links only | `winget install -e --id OpenJS.NodeJS.LTS` |

About 4 GB of free disk space is required, and more for long courses (the 36-hour course it was built for
used several GB of video).

To check them, open a new terminal and run `python --version`, `ffmpeg -version`, `node --version` and
`tesseract --version`. FFmpeg and Node.js must be on PATH or in their usual install folders; Tesseract is
also found in `C:\Program Files\Tesseract-OCR` without being on PATH.

## Using a YouTube link

A single video or a whole playlist. A link containing `list=` converts the whole playlist.

```powershell
python playlist_to_pdf.py --url "YOUTUBE_PLAYLIST_URL" --output "D:\Lecture PDFs"
```

Only captions **uploaded by the video's owner** are accepted. Videos with only automatic captions, private
videos and removed videos are reported as not converted.

## Using videos already on your computer

```powershell
python playlist_to_pdf.py --input "D:\Downloaded Lectures" --output "D:\Lecture PDFs"
```

Videos (MP4, MKV, WebM, AVI, M4V, MOV) and caption files (VTT or SRT) go in the same folder:

```text
Downloaded Lectures/
  Lecture 01 - Introduction.mp4
  Lecture 01 - Introduction.srt
  Lecture 02 - Beams.mkv
  Lecture 02 - Beams.en.vtt
```

A caption file is matched by the same file name (an ending such as `.en` is allowed), then by a shared
YouTube ID in `[brackets]`, then by a lecture number that only one video has. If no file matches, or more
than one does, that video is reported and no PDF is made for it. Subfolders are not searched. Videos are not
copied, and no network connection is used.

The tool cannot tell whether a local caption file was written by a person or generated automatically.

## Output

```text
Lecture PDFs/
  01 - Introduction.pdf
  02 - Beams (part 1).pdf     long lectures are split: at most 100 pages or about 29 MB per part
  02 - Beams (part 2).pdf
  run.log                     everything that was printed
  work/                       checkpoints and screenshots
  downloads/                  downloaded videos and captions (YouTube only)
```

## Watching progress

The window shows it. From another terminal:

```powershell
Get-Content "D:\Lecture PDFs\run.log" -Wait -Tail 20
```

If the window seems frozen after you clicked inside it, press Enter.

## Stopping and resuming

Closing the window stops the work immediately. To continue, start again with the **same source and output
folder**. Finished lectures are skipped; the step that was in progress is done again.

If the laptop sleeps, work pauses and continues when it wakes. The tool does not restart itself after a
reboot. Keep the laptop plugged in and the lid open for long runs.

## How PDFs are checked

A PDF appears in the output folder only after the tool has reopened it and confirmed that:

- the screenshots inside are byte-for-byte the selected ones, in order, with the right timestamps;
- the caption lines appear completely and in order;
- each part is within the page and size limits.

Run the check again at any time:

```powershell
python playlist_to_pdf.py --output "D:\Lecture PDFs" --verify
```

It does **not** judge whether every important moment got a screenshot.

## Options

| Option | Meaning |
|---|---|
| `--check` | list videos and caption availability; convert nothing |
| `--limit N` | only the first N lectures |
| `--lang hi` | caption language (default `en`; Tesseract needs that language's data) |
| `--work-dir DIR` | keep downloads and checkpoints somewhere else; give it again with `--verify` |
| `--workers N` | parallel image and OCR threads (default 2) |
| `--fresh` | set earlier results aside and convert again (default: resume) |
| `--no-lecturer-filter` | keep frames the lecturer rule would remove |

## The lecturer filter

Frames showing only the presenter can be removed. The rule recognises the **teal studio background of one
NPTEL structural analysis course**. In other courses it can miss lecturer shots, or wrongly drop mostly-teal
slides. It is **on** by default. `Start.bat` asks; answer `n` to keep everything. On the command line use
`--no-lecturer-filter`. With it off, stretches that show the lecturer can produce many near-identical
screenshots.

## Known limitations

- Windows only; tested on one computer. The automatic installs through `winget` have not been tested.
- Screenshot selection is rule-based and was tuned on slide-and-handwriting lectures. Frames that differ
  only by a temporary red pointer mark may be dropped, and fast software demonstrations may have gaps.
  Check the PDFs against the video for anything important.
- One lecture is converted at a time.
- YouTube changes often. A newer `yt-dlp` may be needed.

## Troubleshooting

| Problem | What to do |
|---|---|
| "Missing: ffmpeg" (or another program) | Install it (table above), then open a **new** window. |
| "not enough free disk space" | Free at least 4 GB on the output drive, or choose another drive. |
| "no supplied 'en' captions" | The video has no uploaded captions. Put the video and your own caption file in a folder and use folder mode. |
| YouTube downloads fail | `.venv\Scripts\python -m pip install -U yt-dlp yt-dlp-ejs`, then start again. |
| "already holds a conversion of something else" | Choose another output folder. |
| "another conversion is already using this folder" | Another window is still running. |
| Anything else | Look in `run.log` and `work\<id>\errors.log`. With Claude Code, open this folder and ask it for help. |

## Using it with Claude Code

Open this folder in Claude Code and say "convert my lectures". `CLAUDE.md` tells it what to do.

## Licence

The code here is MIT licensed (see `LICENSE`). It depends on separately installed software with its own
terms, including **PyMuPDF (AGPL-3.0 or commercial)** and fpdf2 (LGPL-3.0). If you redistribute a bundle or
offer this as a service, those terms apply to you.

Only convert videos you are allowed to download and copy. The PDFs contain the lecturer's material.
