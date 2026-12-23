#!/usr/bin/env python3
"""Entrypoint unico della pipeline giornaliera: acquisizione notizie + generazione podcast."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.fetch_news import run_fetch
from pipeline.generate_podcast import run_podcast

log = logging.getLogger("run_all")


def main() -> int:
    briefing = run_fetch()
    if briefing["totale_notizie"] == 0:
        log.error("Pipeline interrotta: 0 notizie raccolte.")
        return 1
    podcast = run_podcast()
    log.info(
        "Pipeline completata con successo: %d notizie | podcast %s (%d parole, %s)",
        briefing["totale_notizie"],
        podcast["durata_formattata"],
        podcast["parole_trascrizione"],
        podcast["motore_tts"],
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
