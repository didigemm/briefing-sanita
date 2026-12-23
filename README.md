# Briefing Direzione Sanitaria — SSN Management

Web app mobile-first (PWA) e podcast quotidiano automatico (≤ 3 minuti) dedicato ai dirigenti medici di direzione sanitaria per monitorare ogni mattina le novità su governance clinica, finanziamento SSN, personale, DM 77/PNRR, HTA, farmaceutica e sanità digitale.

## Architettura

- **`pipeline/fetch_news.py`**: raccoglie notizie reali dalle 12 fonti monitorate (RSS + HTML con rispetto `robots.txt`, timeout 10s, isolamento errori per sorgente, nessun bypass paywall), applica filtro editoriale manageriale, deduplicazione cross-testata e archivio mobile di 7 giorni in `docs/data/`.
- **`pipeline/generate_podcast.py`**: seleziona 3–5 notizie prioritarie, redige lo script asciutto (≤ 435 parole), adatta foneticamente gli acronimi SSN solo per la voce, sintetizza l'audio in italiano (`Gemini TTS` se `GEMINI_API_KEY` è configurata, altrimenti fallback automatico `edge-tts` `it-IT-DiegoNeural`), normalizza l'MP3 via `ffmpeg` e garantisce durata effettiva ≤ 180 secondi.
- **`docs/`**: PWA mobile-first adattiva chiaro/scuro servita via GitHub Pages.
- **`.github/workflows/daily-briefing.yml`**: aggiornamento automatico giornaliero alle **07:00 Europe/Rome** con guardiano DST (CET/CEST) per evitare doppie esecuzioni.

## Esecuzione locale

```bash
pip install -r requirements.txt
python3 pipeline/run_all.py
python3 -m http.server 8080 --directory docs
```

## Variabili d'ambiente opzionali (GitHub Secrets)

- `GEMINI_API_KEY` *(opzionale)*: se configurata nei Repository Secrets abilita la sintesi vocale via Gemini API TTS; se assente il sistema utilizza automaticamente `edge-tts` (`it-IT-DiegoNeural`).
