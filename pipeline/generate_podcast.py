#!/usr/bin/env python3
"""
Generazione Podcast Giornaliero di Management Sanitario (max 3 minuti / 180s).

Funzionalità:
- Seleziona 3-5 notizie prioritarie reali dal briefing del giorno (max 1 approfondimento periodico).
- Genera script editoriale asciutto, diretto, senza enfasi o formule di circostanza.
- Applica vincolo rigido parole (target 360-420, hard cap 440) prima del TTS.
- Applica mappa fonetica acronimi SSN SOLO allo script vocale (preservando gli acronimi nella trascrizione).
- Motore TTS: Gemini API TTS (se GEMINI_API_KEY presente) con fallback automatico a edge-tts (it-IT-DiegoNeural / it-IT-ElsaNeural).
- Normalizzazione MP3 via ffmpeg (mono, 24kHz, 64kbps, loudnorm -16 LUFS) compatibile iOS Safari e Android Chrome.
- Verifica durata reale con mutagen: se > 180s, accorcia automaticamente lo script e rigenera.
"""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import edge_tts
import requests
from mutagen.mp3 import MP3

ROME_TZ = ZoneInfo("Europe/Rome")
REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "docs" / "data"
ARCHIVE_DATA_DIR = DATA_DIR / "archive"
AUDIO_DIR = REPO_ROOT / "docs" / "audio"
ARCHIVE_AUDIO_DIR = AUDIO_DIR / "archive"

MAX_WORDS_HARD = 435
TARGET_WORDS_MIN = 360
TARGET_WORDS_MAX = 405
MAX_DURATION_SECONDS = 180.0

ITALIAN_MONTHS_FULL = [
    "", "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno",
    "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre",
]

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("generate_podcast")


def format_italian_date(iso_date: str) -> str:
    d = dt.date.fromisoformat(iso_date)
    return f"{d.day} {ITALIAN_MONTHS_FULL[d.month]} {d.year}"


def count_words(text: str) -> int:
    return len(re.findall(r"\b[\wÀ-ÖØ-öø-ÿ']+\b", text))


def clean_for_speech_prose(text: str) -> str:
    s = re.sub(r"https?://\S+", "", text)
    s = s.replace("“", '"').replace("”", '"').replace("«", '"').replace("»", '"')
    s = re.sub(r"\s+", " ", s).strip()
    return s


def apply_phonetic_acronyms(text: str) -> str:
    """
    Espande o adatta foneticamente gli acronimi sanitari italiani SOLO per il motore TTS.
    La trascrizione leggibile in interfaccia mantiene gli acronimi originali.
    """
    out = text

    # Valuta € prima dei numeri (es. "€ 20,9 miliardi" -> "20,9 miliardi di euro")
    out = re.sub(r"€\s*([0-9]+(?:[.,][0-9]+)?)\s*(miliardi|milioni)", r"\1 \2 di euro", out, flags=re.I)
    out = re.sub(r"€\s*([0-9]+(?:[.,][0-9]+)?)", r"\1 euro", out)
    out = out.replace("€", " euro ")

    # Prima occorrenza di SSN -> Servizio Sanitario Nazionale, successive -> esse esse enne
    ssn_count = 0
    def replace_ssn(m: re.Match[str]) -> str:
        nonlocal ssn_count
        ssn_count += 1
        return "Servizio Sanitario Nazionale" if ssn_count == 1 else "esse esse enne"

    out = re.sub(r"\bSSN\b|\bSsn\b", replace_ssn, out)

    replacements: list[tuple[str, str]] = [
        (r"\bDM\s*77\b|\bDm\s*77\b|\bDM77\b", "decreto ministeriale settantasette"),
        (r"\bConfindustria\s+Dm\b|\bConfindustria\s+DM\b", "Confindustria Dispositivi Medici"),
        (r"\bPNRR\b|\bPnrr\b", "pi enne erre erre"),
        (r"\bHTA\b", "acca ti a"),
        (r"\bFSE\b", "fascicolo sanitario elettronico"),
        (r"\bPNLA\b", "piattaforma nazionale liste di attesa"),
        (r"\bCUP\b", "cup"),
        (r"\bLEA\b", "lèa"),
        (r"\bAGENAS\b|\bAgenas\b", "Àgenas"),
        (r"\bGIMBE\b|\bGimbe\b", "Gìmbe"),
        (r"\bOASI\b|\bOasi\b", "Òasi"),
        (r"\bFIASO\b|\bFiaso\b", "Fiàso"),
        (r"\bALTEMS\b|\bAltems\b", "Àltems"),
        (r"\bAIFA\b|\bAifa\b", "Àifa"),
        (r"\bCCNL\b", "contratto collettivo nazionale"),
        (r"\bMMG\b", "medici di medicina generale"),
        (r"\bIRCCS\b", "ìrccs"),
        (r"\bASST\b", "a esse esse ti"),
        (r"\bASL\b", "àsl"),
        (r"\bADI\b", "assistenza domiciliare integrata"),
        (r"\bCOT\b", "centrali operative territoriali"),
        (r"\bDFP\b", "documento di finanza pubblica"),
        (r"\bPIL\b", "pìl"),
        (r"\bOCSE\b", "Òcse"),
        (r"\bDRG\b", "di erre gi"),
        (r"\bAI\b|\bIA\b", "intelligenza artificiale"),
        (r"\bICT\b", "i ci ti"),
        (r"\bAIIC\b", "associazione italiana ingegneri clinici"),
        (r"\bSDA\b", "esse di a"),
        (r"\bCeRGAS\b|\bCERGAS\b", "Cèrgas"),
        (r"\bDdL\b|\bDDL\b", "disegno di legge"),
        (r"\bDL\b", "decreto legge"),
    ]
    for pattern, repl in replacements:
        out = re.sub(pattern, repl, out)

    # Normalizza separatori e punteggiatura per pause naturali
    out = re.sub(r"\s*[—–]\s*", ", ", out)
    out = re.sub(r"\s+", " ", out).strip()
    return out


def select_podcast_articles(briefing: dict[str, Any]) -> list[dict[str, Any]]:
    """Seleziona 3-5 notizie reali più rilevanti, con al massimo 1 approfondimento periodico."""
    notizie = briefing.get("notizie", [])
    if not notizie:
        return []

    fresh = [n for n in notizie if not n.get("approfondimento_recente")]
    deep = [n for n in notizie if n.get("approfondimento_recente")]

    selected: list[dict[str, Any]] = []
    used_sources: set[str] = set()
    used_categories: set[str] = set()

    # 1. Prendi fino a 4 notizie fresche diversificando fonti e categorie
    for n in fresh:
        if len(selected) >= 4:
            break
        if n["fonte"] not in used_sources:
            selected.append(n)
            used_sources.add(n["fonte"])
            used_categories.add(n["categoria"])

    # Se meno di 4 fresche da fonti diverse, completa con altre fresche prioritarie
    for n in fresh:
        if len(selected) >= 4:
            break
        if n not in selected:
            selected.append(n)

    # 2. Aggiungi al massimo 1 approfondimento periodico (priorità a Mecosan / SDA Bocconi / GIMBE / AGENAS)
    if deep and len(selected) < 5:
        best_deep = sorted(
            deep,
            key=lambda x: (1 if x.get("fonte_primaria") else 0, 1 if x["priorita"] == "Alta" else 0, x["data_pubblicazione_iso"]),
            reverse=True,
        )[0]
        selected.append(best_deep)

    # Se comunque meno di 3 notizie totali (giornata festiva/ferma), aggiungi altri approfondimenti fino a 3
    if len(selected) < 3:
        for n in deep:
            if len(selected) >= 3:
                break
            if n not in selected:
                selected.append(n)

    return selected[:5]


def shorten_sentence(text: str, max_words: int) -> str:
    """Restituisce solo frasi grammaticalmente complete entro max_words (mai tagli a metà frase)."""
    if not text or max_words < 8:
        return ""
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    built: list[str] = []
    for s in sentences:
        # Evita frasi sorgenti già troncate con "..." o senza verbo finale chiaro
        if s.endswith("...") or s.endswith("…"):
            continue
        cand = " ".join(built + [s]).strip()
        if count_words(cand) <= max_words:
            built.append(s)
        else:
            break
    return " ".join(built)


def build_closing_action(selected: list[dict[str, Any]]) -> str:
    """Genera 1 snodo decisionale finale ancorato alle notizie effettivamente selezionate."""
    cats = [n["categoria"] for n in selected]
    if "Finanziamento & Manovra" in cats:
        return (
            "In chiusura, lo snodo da presidiare oggi in direzione sanitaria: verificare la tenuta "
            "dei budget di presidio e gli effetti di manovra e payback su gare e forniture in corso."
        )
    if "Territorio & DM 77" in cats:
        return (
            "In chiusura, lo snodo da presidiare oggi: verificare lo stato reale di attivazione "
            "dei servizi DM 77 e la disponibilità effettiva di personale sui distretti."
        )
    if "Personale & Contratti" in cats:
        return (
            "In chiusura, lo snodo operativo della giornata: fare il punto con le risorse umane "
            "su fabbisogni di organico, coperture turni e leve di attrattività aziendale."
        )
    if "Digitale, IA & HTA" in cats:
        return (
            "In chiusura, lo snodo da presidiare oggi: allineare ingegneria clinica e sistemi informativi "
            "su priorità HTA, sicurezza dei dispositivi connessi e accesso ai servizi digitali."
        )
    return (
        "In chiusura, lo snodo da presidiare oggi: allineare la direzione strategica sugli obiettivi "
        "operativi di breve periodo e verificare gli indicatori critici di presidio."
    )


def compose_podcast_script(
    briefing: dict[str, Any],
    selected: list[dict[str, Any]],
    word_budget: int = TARGET_WORDS_MAX,
) -> str:
    """
    Compone lo script parlato in italiano naturale, asciutto e incisivo.
    Garantisce frasi sempre complete e numero di parole <= word_budget (e <= 440).
    """
    word_budget = min(word_budget, MAX_WORDS_HARD)
    date_it = format_italian_date(briefing["data_briefing"])
    intro = f"Buongiorno, briefing di management sanitario del {date_it}."
    if briefing.get("novita_48h", 0) < 3:
        intro += " Oggi poche novità di rilievo nelle ultime quarantotto ore: includiamo gli approfondimenti più recenti."

    closing = build_closing_action(selected)

    intro_w = count_words(intro)
    closing_w = count_words(closing)
    body_budget = max(160, word_budget - intro_w - closing_w - 10)
    per_item_budget = max(55, body_budget // max(1, len(selected)))

    transitions = [
        "Primo tema",
        "Secondo punto",
        "Terzo tema",
        "Quarto punto",
        "Infine, per l'approfondimento",
    ]

    paragraphs: list[str] = [intro]
    for idx, art in enumerate(selected):
        label = transitions[idx] if idx < len(transitions) else "Altro punto"
        if art.get("approfondimento_recente") and idx == len(selected) - 1:
            label = "In chiusura di rassegna, segnaliamo un approfondimento recente"

        fonte_clean = re.sub(r"\s*\([^)]*\)", "", art["fonte"]).strip()
        titolo = clean_for_speech_prose(art["titolo"]).rstrip(".")
        sintesi = clean_for_speech_prose(art["sintesi_executiva"])
        impatto = clean_for_speech_prose(art["impatto_gestionale"]).rstrip(".")

        header = f"{label}, da {fonte_clean}: {titolo}."
        imp_clause = f" Per la direzione sanitaria: {impatto[0].lower() + impatto[1:] if impatto else ''}."
        rem_for_detail = per_item_budget - count_words(header) - count_words(imp_clause)

        detail = ""
        if rem_for_detail >= 10 and sintesi.lower()[:40] != titolo.lower()[:40]:
            detail = shorten_sentence(sintesi, rem_for_detail)

        seg = f"{header} {detail}{imp_clause}" if detail else f"{header}{imp_clause}"
        paragraphs.append(seg)

    paragraphs.append(closing)
    script = "\n\n".join(paragraphs)

    # Se ancora sopra word_budget, riduci togliendo le frasi di dettaglio prima di tagliare notizie
    guard = 0
    while count_words(script) > word_budget and guard < 10:
        guard += 1
        middle_indices = list(range(1, len(paragraphs) - 1))
        if not middle_indices:
            break
        longest_i = max(middle_indices, key=lambda i: count_words(paragraphs[i]))
        sents = re.split(r"(?<=[.!?])\s+", paragraphs[longest_i])
        if len(sents) > 2:
            # Tieni prima frase (titolo) e ultima frase (impatto gestionale)
            paragraphs[longest_i] = f"{sents[0]} {sents[-1]}"
        elif len(paragraphs) > 4:
            paragraphs.pop(-2)
        else:
            break
        script = "\n\n".join(paragraphs)

    return script


def try_gemini_tts(tts_text: str, out_raw_path: Path) -> tuple[bool, str, str]:
    """
    Tenta sintesi vocale con Gemini API TTS se GEMINI_API_KEY è impostata.
    Supporta modelli TTS configurabili via GEMINI_TTS_MODEL (es. gemini-3.8-flash-tts / gemini-2.5-flash-preview-tts).
    """
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return False, "", ""

    models_to_try = []
    env_model = os.environ.get("GEMINI_TTS_MODEL", "").strip()
    if env_model:
        models_to_try.append(env_model)
    models_to_try.extend(["gemini-3.8-flash-tts", "gemini-2.5-flash-preview-tts"])

    voice = os.environ.get("GEMINI_TTS_VOICE", "Charon")

    for model in models_to_try:
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        payload = {
            "contents": [{
                "parts": [{
                    "text": (
                        "Leggi questo briefing giornaliero di management sanitario in italiano, "
                        "con tono professionale, sobrio, chiaro e ritmo giornalistico naturale:\n\n"
                        + tts_text
                    )
                }]
            }],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {"voiceName": voice}
                    }
                },
            },
        }
        try:
            resp = requests.post(
                endpoint,
                params={"key": api_key},
                json=payload,
                timeout=60,
            )
            if resp.status_code != 200:
                log.warning("Gemini TTS (%s) HTTP %d: %s", model, resp.status_code, resp.text[:160])
                continue
            data = resp.json()
            parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
            for part in parts:
                inline = part.get("inlineData") or {}
                b64 = inline.get("data")
                mime = (inline.get("mimeType") or "").lower()
                if not b64:
                    continue
                audio_bytes = base64.b64decode(b64)
                if "pcm" in mime or "l16" in mime:
                    wav_path = out_raw_path.with_suffix(".wav")
                    with wave.open(str(wav_path), "wb") as wf:
                        wf.setnchannels(1)
                        wf.setsampwidth(2)
                        wf.setframerate(24000)
                        wf.writeframes(audio_bytes)
                    return True, f"Gemini TTS ({model})", voice
                else:
                    out_raw_path.write_bytes(audio_bytes)
                    return True, f"Gemini TTS ({model})", voice
        except Exception as exc:
            log.warning("Gemini TTS (%s) eccezione: %s", model, exc)
    return False, "", ""


async def _edge_tts_save(text: str, voice: str, rate: str, out_path: Path) -> None:
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    await communicate.save(str(out_path))


def synthesize_edge_tts(tts_text: str, out_raw_path: Path) -> tuple[str, str]:
    voices = ["it-IT-DiegoNeural", "it-IT-ElsaNeural"]
    rate = "+10%"
    last_err: Exception | None = None
    for voice in voices:
        try:
            asyncio.run(_edge_tts_save(tts_text, voice, rate, out_raw_path))
            if out_raw_path.exists() and out_raw_path.stat().st_size > 1024:
                return "edge-tts", voice
        except Exception as exc:
            last_err = exc
            log.warning("edge-tts fallito con voce %s: %s", voice, exc)
    raise RuntimeError(f"Tutti i motori TTS falliti: {last_err}")


def normalize_to_mp3(src_path: Path, dst_mp3: Path) -> float:
    """Normalizza audio MP3 mono 24kHz 64kbps (loudnorm -16 LUFS) compatibile iOS Safari / Android Chrome."""
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(src_path),
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-ac", "1",
        "-ar", "24000",
        "-b:a", "64k",
        "-c:a", "libmp3lame",
        "-write_xing", "1",
        str(dst_mp3),
    ]
    subprocess.run(cmd, check=True)
    audio = MP3(str(dst_mp3))
    return float(audio.info.length)


def format_duration(seconds: float) -> str:
    total = int(seconds)
    m, s = divmod(total, 60)
    return f"{m}:{s:02d}"


def prune_audio_archive(today: dt.date) -> None:
    cutoff = today - dt.timedelta(days=7)
    for fp in ARCHIVE_AUDIO_DIR.glob("podcast_????-??-??.mp3"):
        date_part = fp.stem.replace("podcast_", "")
        try:
            d = dt.date.fromisoformat(date_part)
        except ValueError:
            continue
        if d < cutoff:
            fp.unlink(missing_ok=True)


def run_podcast() -> dict[str, Any]:
    latest_json = DATA_DIR / "briefing_latest.json"
    if not latest_json.exists():
        raise FileNotFoundError(f"File briefing non trovato: {latest_json}. Eseguire prima fetch_news.py.")

    briefing = json.loads(latest_json.read_text(encoding="utf-8"))
    selected = select_podcast_articles(briefing)
    if not selected:
        raise RuntimeError("Nessuna notizia disponibile per generare il podcast.")

    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    ARCHIVE_AUDIO_DIR.mkdir(parents=True, exist_ok=True)

    final_mp3 = AUDIO_DIR / "podcast_latest.mp3"
    date_str = briefing["data_briefing"]
    archive_mp3 = ARCHIVE_AUDIO_DIR / f"podcast_{date_str}.mp3"

    budget = TARGET_WORDS_MAX
    engine_used = ""
    voice_used = ""
    script_written = ""
    script_tts = ""
    duration_sec = 999.0

    for attempt in range(1, 5):
        script_written = compose_podcast_script(briefing, selected, word_budget=budget)
        w_written = count_words(script_written)
        script_tts = apply_phonetic_acronyms(script_written)
        w_tts = count_words(script_tts)
        log.info("Tentativo %d — parole trascrizione: %d | parole TTS: %d (budget=%d)", attempt, w_written, w_tts, budget)

        with tempfile.TemporaryDirectory() as td:
            raw_path = Path(td) / "raw_audio.mp3"
            ok_gem, eng, voc = try_gemini_tts(script_tts, raw_path)
            if ok_gem:
                src = raw_path.with_suffix(".wav") if raw_path.with_suffix(".wav").exists() else raw_path
                engine_used, voice_used = eng, voc
            else:
                engine_used, voice_used = synthesize_edge_tts(script_tts, raw_path)
                src = raw_path

            tmp_norm = Path(td) / "norm.mp3"
            duration_sec = normalize_to_mp3(src, tmp_norm)
            log.info("Durata effettiva MP3: %.2fs (%s) con %s / %s", duration_sec, format_duration(duration_sec), engine_used, voice_used)

            if duration_sec <= MAX_DURATION_SECONDS:
                shutil.copy2(tmp_norm, final_mp3)
                shutil.copy2(tmp_norm, archive_mp3)
                break
            else:
                log.warning("Durata %.1fs > 180s! Accorcio lo script e rigenero...", duration_sec)
                budget = max(220, int(budget * (168.0 / duration_sec)))

    if duration_sec > MAX_DURATION_SECONDS:
        raise RuntimeError(f"Impossibile rientrare nei 180 secondi (durata finale: {duration_sec:.1f}s)")

    podcast_meta = {
        "titolo": f"Briefing Direzione Sanitaria — {format_italian_date(date_str)}",
        "data": date_str,
        "audio_url": "audio/podcast_latest.mp3",
        "audio_archivio": f"audio/archive/podcast_{date_str}.mp3",
        "durata_secondi": round(duration_sec, 1),
        "durata_formattata": format_duration(duration_sec),
        "parole_trascrizione": count_words(script_written),
        "parole_tts": count_words(script_tts),
        "motore_tts": engine_used,
        "voce": voice_used,
        "notizie_incluse": [
            {"id": n["id"], "titolo": n["titolo"], "fonte": n["fonte"], "url_originale": n["url_originale"]}
            for n in selected
        ],
        "trascrizione": script_written,
    }

    briefing["podcast"] = podcast_meta
    latest_json.write_text(json.dumps(briefing, ensure_ascii=False, indent=2), encoding="utf-8")

    day_json = ARCHIVE_DATA_DIR / f"{date_str}.json"
    if day_json.exists():
        day_json.write_text(json.dumps(briefing, ensure_ascii=False, indent=2), encoding="utf-8")

    prune_audio_archive(dt.date.fromisoformat(date_str))

    # Aggiorna archive_index.json con la durata del podcast
    idx_path = DATA_DIR / "archive_index.json"
    if idx_path.exists():
        idx = json.loads(idx_path.read_text(encoding="utf-8"))
        for row in idx.get("giorni", []):
            if row.get("data") == date_str:
                row["audio_file"] = podcast_meta["audio_archivio"]
                row["durata_formattata"] = podcast_meta["durata_formattata"]
        idx_path.write_text(json.dumps(idx, ensure_ascii=False, indent=2), encoding="utf-8")

    log.info(
        "Podcast salvato: %s (%s, %d parole, motore: %s / %s)",
        final_mp3,
        podcast_meta["durata_formattata"],
        podcast_meta["parole_trascrizione"],
        engine_used,
        voice_used,
    )
    return podcast_meta


if __name__ == "__main__":
    run_podcast()
