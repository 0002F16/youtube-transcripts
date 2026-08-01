# YouTube Transcripts

Transcript archive for the standard videos published on
[@jasonfladlien](https://www.youtube.com/@jasonfladlien).

## Contents

- `jasonfladlien/index.csv` — metadata and transcript paths for 109 videos
- `jasonfladlien/txt/` — readable transcripts with timestamps
- `jasonfladlien/json/` — structured transcript snippets with start times and durations
- `scripts/scrape_channel_transcripts.py` — resumable channel exporter

Shorts, Stories, and live uploads are excluded. The archive was generated with a
two-minute delay between transcript requests.

## Re-running the exporter

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/scrape_channel_transcripts.py \
  --channel https://www.youtube.com/@jasonfladlien \
  --output jasonfladlien \
  --types video \
  --delay 120
```

