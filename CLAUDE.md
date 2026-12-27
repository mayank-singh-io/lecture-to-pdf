# Instructions for Claude Code

This project turns lecture videos into PDF notes (screenshots beside the original captions) on Windows.
The person using it may not know how to code. Use plain language and do the technical steps for them.

## Rules
- Never summarise, rewrite or invent lecture content. The PDFs contain the original captions only.
- Never use Whisper or any other transcription to replace missing captions. Report the lecture as not converted.
- Extraction and processing stay local and deterministic. Do not send transcripts or screenshots to any AI service.
- Ask permission before installing software or changing system settings (PATH, power settings, scheduled tasks).
- Never delete the user's videos, caption files or finished PDFs.

## Steps
1. Look at the environment: Windows version, free disk space (4 GB or more is required).
2. Check `python --version` (3.11 to 3.14), `ffmpeg -version`, `ffprobe -version`, `node --version`,
   `tesseract --version`. Node.js is needed only for YouTube links.
3. Explain what is missing and why it is needed. `README.md` lists the install commands.
4. Ask before installing anything.
5. Create a virtual environment: `python -m venv .venv`
6. Install packages: `.venv\Scripts\python -m pip install -r requirements.txt`
7. If not already said, ask: a YouTube link, or a folder of videos already on this computer? Also ask where to save.
8. Run one of:
   - `.venv\Scripts\python playlist_to_pdf.py --url "LINK" --output "FOLDER"`
   - `.venv\Scripts\python playlist_to_pdf.py --input "VIDEOS" --output "FOLDER"`
   Use `--check` first to list the videos and whether captions exist. For courses other than the NPTEL
   one it was tuned on, add `--no-lecturer-filter`.
9. Long runs: start it in the background and follow `FOLDER\run.log`. If it stops, run the same command again;
   finished lectures are skipped. Failure reasons are in `FOLDER\work\<id>\failed.json` and `errors.log`.
10. Finish with `.venv\Scripts\python playlist_to_pdf.py --output "FOLDER" --verify`, and tell the user how
    many lectures were converted, which were not and why.

`--fresh` sets earlier results aside (nothing is deleted) and converts again. Use it only when asked.
