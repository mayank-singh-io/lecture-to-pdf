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

`Start.bat` creates its own Python environment (the `.venv` folder) and installs the Python packages into it,
after asking. If you use it, you can skip the manual setup below.

The first run needs internet to install things. An hour of video takes very roughly 5 to 10 minutes on a laptop.

## How it works

```mermaid
flowchart TD
    Y["YouTube link<br/>video or playlist"] --> YD["Download video and<br/>uploaded captions (yt-dlp)"]
    L["Folder of videos<br/>on your computer"] --> LM["Match each video to its<br/>.vtt or .srt file"]
    YD --> F["Sample one frame per second<br/>(FFmpeg)"]
    LM --> F
    F --> S["Choose screenshots<br/>drop repeats, lecturer-only and plain frames"]
    S --> O["Read screen text (Tesseract)<br/>saved in work folder, not printed"]
    O --> P["Build PDF<br/>screenshots with timestamped captions"]
    P --> V{"Images and captions<br/>check out?"}
    V -- Yes --> OK["PDF appears in your<br/>output folder"]
    V -- No --> X["Not published<br/>retried, then reported"]
```

Each finished step is saved, so a stopped run can continue. A video without usable captions is reported and
gets no PDF.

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

## Manual setup (only if you do not want to use Start.bat)

### 1. Install Python and the other programs

Install Python 3.11 to 3.14 from [python.org](https://www.python.org/downloads/windows/) or with the `winget`
command in the table above. If the installer offers **Add python.exe to PATH**, tick it. Install the other
programs in the table too.

### 2. Add programs to PATH, if a command is "not recognized"

1. Open the Start menu, type **environment variables**, and choose **Edit environment variables for your account**.
2. Select **Path**, choose **Edit**, then **New**, and add one folder per line.
3. For Python, add its folder **and** its `Scripts` folder. For a per-user Python 3.14 these are usually:

   ```text
   %LocalAppData%\Programs\Python\Python314\
   %LocalAppData%\Programs\Python\Python314\Scripts\
   ```

   If Python is installed somewhere else, or is another version, use that folder instead.
4. If needed, do the same for FFmpeg (the `bin` folder that contains `ffmpeg.exe`), Tesseract (usually
   `C:\Program Files\Tesseract-OCR`) and Node.js (usually `C:\Program Files\nodejs`).
5. Choose **OK**, then close and reopen the terminal.

### 3. Check Python and pip in a new terminal

```bat
python --version
python -m pip --version
```

The first must show 3.11 to 3.14. If typing `python` opens the Microsoft Store, turn off the `python` entries
under **Settings → Apps → App execution aliases**, or check the PATH steps above.

### 4. Open a terminal in the project folder

Open the extracted folder (the one containing `Start.bat` and `requirements.txt`) in File Explorer, click the
address bar, type `cmd` and press Enter. This opens Command Prompt there. For PowerShell, type `powershell`
instead. **All commands below are run from this folder.**

### 5. Create the environment and install the packages

These work in both Command Prompt and PowerShell:

```bat
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Activating the environment is optional, because the commands here name its Python directly. To activate it
anyway, in Command Prompt:

```bat
.venv\Scripts\activate.bat
```

In PowerShell:

```powershell
.venv\Scripts\Activate.ps1
```

If PowerShell says running scripts is disabled, either skip activation or first run this, which affects only
that window:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
```

### 6. Check the installation

```bat
.venv\Scripts\python.exe -m pip check
.venv\Scripts\python.exe -c "import yt_dlp, numpy, PIL, pymupdf, fpdf; print('packages OK')"
.venv\Scripts\python.exe playlist_to_pdf.py --help
```

This checks the Python packages. FFmpeg, Tesseract and Node.js are checked when a conversion starts.

If you run `Start.bat` after setting up by hand, it will ask once to install the packages again.

## Using a YouTube link

A single video or a whole playlist. A link containing `list=` converts the whole playlist.

After the manual setup, from the project folder:

```bat
.venv\Scripts\python.exe playlist_to_pdf.py --url "YOUTUBE_PLAYLIST_URL" --output "D:\Lecture PDFs"
```

Only captions **uploaded by the video's owner** are accepted. Videos with only automatic captions, private
videos and removed videos are reported as not converted.

**Videos added to a playlist later are not picked up by running it again.** The list of videos is saved in the
output folder on the first run. To read the playlist again, use a new output folder, or add `--fresh`, which
sets the earlier results aside and converts everything again.

## Using videos already on your computer

```bat
.venv\Scripts\python.exe playlist_to_pdf.py --input "D:\Downloaded Lectures" --output "D:\Lecture PDFs"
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

**Lecture numbers.** They are taken from the file names only if every video has its own number (such as
`Lecture 3` or `03 - Beams`). Otherwise the videos are numbered 1, 2, 3… in name order, so adding a video can
change the numbers. PDFs already made keep their old names, so two PDFs can then start with the same number.
Giving every video its own number avoids this.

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

```bat
.venv\Scripts\python.exe playlist_to_pdf.py --output "D:\Lecture PDFs" --verify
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
| `--fresh` | set earlier results aside, read the video list again and convert everything (default: resume) |
| `--no-lecturer-filter` | keep frames the lecturer rule would remove |

## The lecturer filter

Frames showing only the presenter can be removed. The rule recognises the **teal studio background of one
NPTEL structural analysis course**. In other courses it can miss lecturer shots, or wrongly drop mostly-teal
slides. It is **on** by default. `Start.bat` asks; answer `n` to keep everything. On the command line use
`--no-lecturer-filter`. With it off, stretches that show the lecturer can produce many near-identical
screenshots.

Separately from this filter, **plain grey or dark screens** (for example simple title cards, fades and black
screens) are removed even when the lecturer filter is off. White pages are not removed by that rule. If every
chosen screenshot would be removed, they are all kept.

## Known limitations

- Windows only; tested on one computer. The automatic installs through `winget` have not been tested.
- Screenshot selection is rule-based and was tuned on slide-and-handwriting lectures. Frames that differ
  only by a temporary red pointer mark may be dropped, and fast software demonstrations may have gaps.
  Check the PDFs against the video for anything important.
- One lecture is converted at a time.
- Not tested: other computers, Windows 11, running on Python 3.11 to 3.13, WebM, M4V and MOV files, and
  caption languages other than English.
- YouTube changes often. A newer `yt-dlp` may be needed.

## Troubleshooting

| Problem | What to do |
|---|---|
| "Missing: ffmpeg" (or another program) | Install it (table above), then open a **new** window. |
| "Python package missing" | Use `Start.bat`, or run commands with `.venv\Scripts\python.exe` after the manual setup. |
| "not enough free disk space" | Free at least 4 GB on the output drive, or choose another drive. |
| "no supplied 'en' captions" | The video has no uploaded captions. Put the video and your own caption file in a folder and use folder mode. |
| YouTube downloads fail | `.venv\Scripts\python.exe -m pip install -U yt-dlp yt-dlp-ejs`, then start again. `Start.bat` keeps the newer version until `requirements.txt` changes. |
| "already holds a conversion of something else" | Choose another output folder. |
| "another conversion is already using this folder" | Another window is still running. |
| Anything else | Look in `run.log` and `work\<id>\errors.log`. With Claude Code, open this folder and ask it for help. |

## Using it with Claude Code

Open this folder in Claude Code and say "convert my lectures". `CLAUDE.md` tells it what to do.

## Licences

The code in this repository is offered under the MIT licence (see `LICENSE`). That covers this code only. The
software it uses is not included here and has its own terms.

Pinned in `requirements.txt`, with the licence each package states:

| Package | Version | Stated licence |
|---|---|---|
| PyMuPDF (`pymupdf`) | 2.3 | GNU AGPL 3.0, or a commercial licence from Artifex |
| fpdf2 | 2.9.0 | LGPL-3.0-only |
| numpy | 2.4.6 | BSD-3-Clause and other permissive licences |
| pillow | 12.2.0 | MIT-CMU |
| yt-dlp | 2026.12.12 | Unlicense |
| yt-dlp-ejs | 0.9.0 | Unlicense, MIT and ISC |

**Layout components.** PyMuPDF 2.3 also installs `pymupdf_layout`, `pymupdf4llm`, `onnxruntime` and other
packages that are not pinned here. This tool does not load the layout components, but they are still
installed. The `pymupdf_layout` and `pymupdf4llm` 2.3 package metadata states no licence. Their publisher
[announced](https://pymupdf.io/blog/open-source-all-the-way-down-pymupdf4llm-goes-fully-agpl) that from
version 1.28.2 they are under AGPL 3.0. `onnxruntime` states MIT.

FFmpeg, Tesseract and Node.js are installed separately under their own licences.

If you redistribute this tool, bundle it with any of the above, or run it as a service for others, do not
assume there are no obligations because the dependencies are not included in this repository. Read the
licences, and get advice if it matters. This section is information, not legal advice.

Only convert videos you are allowed to download and copy. The PDFs contain the lecturer's material.
