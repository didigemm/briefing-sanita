#!/usr/bin/env python3
"""
Pipeline di acquisizione, filtro editoriale, deduplicazione e archiviazione
per il Briefing Giornaliero di Management Sanitario (SSN Italia).

Regole rigide:
- Zero dati inventati: ogni notizia proviene da un URL effettivamente recuperato.
- Timeout 10s per sorgente, rispetto robots.txt, nessun bypass paywall/CAPTCHA.
- Isolamento errori per fonte (try/except) con stato diagnostico esplicito.
"""

from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import html
import json
import logging
import os
import re
import sys
import urllib.parse
import urllib.robotparser
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import feedparser
import requests
from bs4 import BeautifulSoup

ROME_TZ = ZoneInfo("Europe/Rome")
USER_AGENT = "SanitaBriefing/1.0 (+https://github.com/didigemm/briefing-sanita)"
REQUEST_TIMEOUT = 10

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = REPO_ROOT / "docs" / "data"
ARCHIVE_DIR = DATA_DIR / "archive"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("fetch_news")

# Mesi italiani per parsing date testuali
ITALIAN_MONTHS = {
    "gennaio": 1, "gen": 1,
    "febbraio": 2, "feb": 2,
    "marzo": 3, "mar": 3,
    "aprile": 4, "apr": 4,
    "maggio": 5, "mag": 5,
    "giugno": 6, "giu": 6,
    "luglio": 7, "lug": 7,
    "agosto": 8, "ago": 8,
    "settembre": 9, "set": 9, "sett": 9,
    "ottobre": 10, "ott": 10,
    "novembre": 11, "nov": 11,
    "dicembre": 12, "dic": 12,
}

# Termini da escludere (cronaca clinica pura, promo, auguri, autoreferenziali)
EXCLUDE_PATTERNS = [
    r"\bauguri\s+(dalla\s+redazione|di\s+buon|di\s+natale|di\s+buone\s+feste)\b",
    r"\bbuon\s+natale\b",
    r"\bbuone\s+feste\b",
    r"\bcolangite\b",
    r"\bchikungunya\b",
    r"\bpuntura\s+di\s+zanzara\b",
    r"\bdieta\s+mediterranea\b",
    r"\bricetta\b",
    r"\boroscopo\b",
    r"\bmeteo\b",
    r"\bcookie\b",
    r"\bnewsletter\b",
    r"\biscrizioni\s+aperte\s+al\s+webinar\b",
    r"\bwebinar\s+gratuito\b",
    r"\bpremio\s+aziendale\b",
    r"\bnominato\s+country\s+manager\b",
    r"\bnuovo\s+general\s+manager\s+di\s+[a-z]+\s+pharma\b",
    r"\bcondoglianze\b",
    r"\blutto\s+nel\s+mondo\b",
    r"\bè\s+morto\b",
    r"\bscomparso\s+il\s+prof\b",
]

# Parole chiave di rilevanza per Direzione Sanitaria / Management SSN
RELEVANCE_KEYWORDS = {
    # Governance & Sistema
    "ssn", "servizio sanitario", "governance", "direzione sanitaria", "direzione strategica",
    "direttore sanitario", "direttore generale", "aziende sanitarie", "azienda sanitaria",
    "asl", "asst", "ao", "aou", "irccs", "ospedale", "ospedali", "ospedalier",
    "regioni", "conferenza stato-regioni", "ministero della salute", "schillaci",
    "lea", "livelli essenziali", "liste d'attesa", "liste di attesa", "cup",
    "mobilità sanitaria", "accreditamento", "riforma", "autonomia differenziata",
    "fiaso", "agenas", "gimbe", "oasi", "cergas", "mecosan", "altems", "piano sanitario",
    "risk management", "sicurezza delle cure", "gelli", "appropriatezza", "pdta",
    "pronto soccorso", "posti letto", "degenza", "caregiver", "sostenibilità",
    "diseguaglianze", "disuguaglianze", "equità", "prevenzione", "screening",
    # Finanziamento & Manovra
    "manovra", "legge di bilancio", "finanziamento", "fondo sanitario", "fsn",
    "spesa sanitaria", "bilancio", "payback", "disavanzo", "piani di rientro",
    "miliardi", "pil", "dfp", "def", "risorse", "tariffe", "drg", "budget",
    # Personale & Contratti
    "personale", "contratti", "ccnl", "comparto", "dirigenza medica", "dirigenti medici",
    "medici", "infermieri", "carenza", "fabbisogno", "turni", "retribuzioni",
    "stipendi", "gettonisti", "assunzioni", "concorso", "bando", "tetto di spesa",
    "sindacati", "anaao", "cimo", "fnopi", "fnomceo", "benessere organizzativo",
    "risorse umane", "specializzandi", "mmg", "medici di famiglia", "pediatri",
    # Territorio & DM 77
    "dm 77", "dm77", "territorio", "sanità territoriale", "assistenza territoriale",
    "case della comunità", "casa della comunità", "ospedali di comunità", "cot",
    "centrali operative", "pnrr", "missione 6", "assistenza domiciliare", "adi",
    "distretto", "distretti", "cure primarie", "continuità assistenziale",
    "continuity of care", "integrazione sociosanitaria", "cronicità",
    # Digitale, IA & HTA
    "sanità digitale", "fascicolo sanitario", "fse", "telemedicina", "intelligenza artificiale",
    " ia ", " ai ", "algoritm", "cybersecurity", "cybersicurezza", "interoperabilità",
    "hta", "health technology assessment", "dispositivi medici", "pnla", "piattaforma",
    "digitalizzazione", "dati sanitari", "tracciabilità", "fascicolo",
    # Farmaceutica
    "farmaceutica", "aifa", "farmaci", "farmaco", "prontuario", "rimborsabilità",
    "spesa farmaceutica", "distribuzione diretta", "dpc", "brevett", "biosimilar",
    "ema", "regolatorio", "accesso ai farmaci", "innovativ",
}

CATEGORY_RULES: list[tuple[str, list[str]]] = [
    ("Finanziamento & Manovra", [
        "manovra", "legge di bilancio", "fondo sanitario", "fsn", "finanziamento",
        "spesa sanitaria", "payback", "disavanzo", "piano di rientro", "dfp",
        "bilancio", "tariffe", "drg", "pil", "miliardi", "risorse economiche",
    ]),
    ("Personale & Contratti", [
        "personale", "ccnl", "contratt", "dirigenza medica", "dirigenti medici",
        "infermier", "retribuzion", "stipend", "assunzion", "bando", "concors",
        "gettonisti", "risorse umane", "benessere organizzativo", "welfare aziendale",
        "carenza di medici", "medici di famiglia", "mmg", "pediatri", "specializzand",
        "turni", "comparto sanità",
    ]),
    ("Territorio & DM 77", [
        "dm 77", "dm77", "case della comunità", "casa della comunità",
        "ospedali di comunità", "ospedale di comunità", "sanità territoriale",
        "assistenza territoriale", "assistenza domiciliare", "adi", "distrett",
        "cure primarie", "cot", "missione 6", "nuovi luoghi di cura", "caregiver",
        "continuity of care", "continuità",
    ]),
    ("Digitale, IA & HTA", [
        "hta", "health technology", "sanità digitale", "telemedicina", "fascicolo sanitario",
        "fse", "intelligenza artificiale", "algoritm", "cybersecurity", "cybersicurezza",
        "trasformazione digitale", "digitalizzazione", "dispositivi medici in rete",
        "tracciabilità", "interoperabilità", "dati sanitari", "piattaforma nazionale",
        "ai in sanità", "ia in sanità",
    ]),
    ("Farmaceutica", [
        "aifa", "farmaceutic", "farmaci", "farmaco", "rimborsabilità", "prontuario",
        "distribuzione diretta", "dpc", "ema", "informazione scientifica sui farmaci",
        "dispositivi medici", "confindustria dm",
    ]),
    ("Governance", [
        "governance", "direzioni strategiche", "direzione sanitaria", "ssn",
        "liste d'attesa", "liste di attesa", "lea", "cure essenziali", "riforma",
        "autonomia differenziata", "mobilità sanitaria", "screening", "prevenzione",
        "determinanti", "fiaso", "agenas", "regioni", "ospedal", "pnrr",
        "frodi", "accreditamento", "sostenibilità", "brain health",
    ]),
]

# Impatti gestionali asciutti e concreti per Direzione Sanitaria (regole contestuali)
IMPACT_PATTERNS: list[tuple[list[str], str]] = [
    (["payback", "dispositivi medici"], "Monitorare l'impatto su gare, fornitori e accantonamenti di bilancio per dispositivi medici."),
    (["manovra", "fondo sanitario", "finanziamento", "bilancio", "spesa sanitaria"], "Ricalibrare budget di presidio, tetti di spesa e priorità di investimento per l'esercizio."),
    (["ccnl", "retribuzion", "comparto", "personale", "bando", "dirigenti medici", "carenza", "risorse umane"], "Verificare fabbisogni di organico, piani assunzionali, turnistica e leve di retention del personale."),
    (["direzioni strategiche", "network fiaso", "governance"], "Allineare gli obiettivi di direzione strategica e il coordinamento con i collegi di direzione aziendali."),
    (["case della comunità", "dm 77", "ospedali di comunità", "territoriale", "nuovi luoghi di cura", "domiciliare"], "Verificare stato di attivazione dei servizi DM 77, dotazione di personale distrettuale e integrazione ospedale-territorio."),
    (["caregiver"], "Adeguare i percorsi di dimissione protetta e l'integrazione sociosanitaria con i distretti per i pazienti fragili."),
    (["hta", "health technology"], "Integrare le valutazioni HTA nazionali nei processi aziendali di acquisizione e governo delle tecnologie."),
    (["cybersecurity", "dispositivi medici in rete"], "Coordinare ingegneria clinica e ICT su inventario dispositivi connessi, patch e continuità operativa."),
    (["sanità digitale", "fascicolo", "fse", "telemedicina", "pnrr", "trasformazione digitale"], "Monitorare l'adozione effettiva dei servizi digitali (FSE, telemedicina) e ridurre il divario d'accesso tra i pazienti."),
    (["intelligenza artificiale", " ai ", " ia ", "algoritm"], "Definire governance clinica, validazione e responsabilità medico-legale prima dell'adozione di strumenti di IA."),
    (["liste d'attesa", "liste di attesa", "cup", "pnla"], "Rivedere agende CUP, classi di priorità e recupero prestazioni fuori soglia rispetto agli standard regionali."),
    (["aifa", "farmaceutic", "farmaci", "rimborsabilità"], "Aggiornare prontuario aziendale, monitoraggio spesa farmaceutica ospedaliera e percorsi prescrittivi."),
    (["lea", "screening", "prevenzione", "determinanti"], "Verificare copertura degli indicatori LEA aziendali, adesione agli screening e integrazione con il dipartimento di prevenzione."),
    (["benessere organizzativo", "welfare"], "Valutare interventi sul clima organizzativo e welfare aziendale per contenere turnover e burnout."),
    (["continuity of care", "continuità"], "Allineare obiettivi manageriali e processi clinici sui percorsi di continuità assistenziale multi-setting."),
]

CATEGORY_DEFAULT_IMPACT = {
    "Governance": "Valutare ricadute su assetto organizzativo, obiettivi di mandato e coordinamento tra presidi.",
    "Finanziamento & Manovra": "Stimare gli effetti su budget aziendale, sostenibilità dei costi e priorità di allocazione.",
    "Personale & Contratti": "Verificare ricadute su dotazioni organiche, turnistica, contrattazione integrativa e reclutamento.",
    "Territorio & DM 77": "Monitorare l'attuazione operativa di Case/Ospedali di Comunità e percorsi ospedale-territorio.",
    "Digitale, IA & HTA": "Pianificare governance tecnologica, sicurezza clinica e integrazione nei flussi operativi aziendali.",
    "Farmaceutica": "Presidiare governance farmaceutica, accesso alle terapie e tenuta dei tetti di spesa.",
    "Approfondimento": "Spunto metodologico utile per revisione dei modelli organizzativi e formazione del management.",
}

# Stopwords italiane per deduplicazione
STOPWORDS = {
    "il", "lo", "la", "i", "gli", "le", "un", "uno", "una", "di", "a", "da", "in",
    "con", "su", "per", "tra", "fra", "del", "dello", "della", "dei", "degli", "delle",
    "al", "allo", "alla", "ai", "agli", "alle", "dal", "dallo", "dalla", "nel", "nello",
    "nella", "nei", "negli", "nelle", "sul", "sullo", "sulla", "sui", "sugli", "sulle",
    "e", "ed", "o", "ma", "che", "chi", "cui", "non", "più", "piu", "come", "anche",
    "solo", "sono", "alla", "essere", "stato", "stata", "dopo", "prima", "ancora",
    "nuovo", "nuova", "nuovi", "nuove", "italia", "italiana", "sanita", "sanità",
}


@dataclass
class RawArticle:
    titolo: str
    fonte: str
    url_originale: str
    data_pubblicazione: dt.datetime | None
    abstract: str = ""
    fonte_primaria: bool = False
    periodica: bool = False
    paywall_parziale: bool = False
    forced_category: str | None = None


@dataclass
class SourceStatus:
    fonte: str
    priorita_fonte: str  # "Primaria" | "Integrativa"
    metodo: str          # "RSS" | "HTML" | "RSS+HTML"
    url_fonte: str
    stato: str = "OK"    # "OK" | "Senza novità" | "Degradato"
    articoli_grezzi: int = 0
    articoli_estratti: int = 0
    note: str = ""


class RobotsCache:
    def __init__(self) -> None:
        self._cache: dict[str, urllib.robotparser.RobotFileParser | None] = {}

    def allowed(self, url: str) -> bool:
        parsed = urllib.parse.urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin not in self._cache:
            rp = urllib.robotparser.RobotFileParser()
            robots_url = f"{origin}/robots.txt"
            try:
                resp = requests.get(robots_url, headers={"User-Agent": USER_AGENT}, timeout=5)
                if resp.status_code == 200:
                    rp.parse(resp.text.splitlines())
                    self._cache[origin] = rp
                else:
                    self._cache[origin] = None
            except Exception:
                self._cache[origin] = None
        rp = self._cache[origin]
        if rp is None:
            return True
        return rp.can_fetch(USER_AGENT, url)


ROBOTS = RobotsCache()
SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "it-IT,it;q=0.9,en;q=0.5",
})


def clean_text(raw: str | None) -> str:
    if not raw:
        return ""
    text = html.unescape(raw)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("\xa0", " ").replace("\u200b", "")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def canonical_url(url: str) -> str:
    url = url.strip()
    parsed = urllib.parse.urlparse(url)
    # Remove tracking parameters
    qs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
    filtered_qs = [(k, v) for k, v in qs if not k.lower().startswith(("utm_", "fbclid", "gclid", "mc_"))]
    clean_query = urllib.parse.urlencode(filtered_qs)
    path = parsed.path.rstrip("/") or "/"
    return urllib.parse.urlunparse((parsed.scheme.lower() or "https", parsed.netloc.lower(), path, "", clean_query, ""))


def parse_any_date(text: str | None) -> dt.datetime | None:
    if not text:
        return None
    s = clean_text(text)
    if not s:
        return None

    # 1. RFC 2822 (RSS pubDate)
    try:
        parsed = email.utils.parsedate_to_datetime(s)
        if parsed:
            return parsed.astimezone(ROME_TZ) if parsed.tzinfo else parsed.replace(tzinfo=ROME_TZ)
    except Exception:
        pass

    # 2. ISO 8601
    m_iso = re.search(r"(\d{4})-(\d{2})-(\d{2})(?:[T\s](\d{2}):(\d{2})(?::(\d{2}))?)?", s)
    if m_iso:
        try:
            y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
            hh = int(m_iso.group(4) or 8)
            mm = int(m_iso.group(5) or 0)
            return dt.datetime(y, mo, d, hh, mm, tzinfo=ROME_TZ)
        except ValueError:
            pass

    # 3. Italian format: "10 dicembre 2026" or "10 dic 2026"
    m_it = re.search(r"\b(\d{1,2})\s+([a-zA-Zàèéìòù]+)\.?\s+(\d{4})\b", s.lower())
    if m_it:
        day = int(m_it.group(1))
        month_name = m_it.group(2)
        year = int(m_it.group(3))
        month = ITALIAN_MONTHS.get(month_name) or ITALIAN_MONTHS.get(month_name[:3])
        if month:
            try:
                return dt.datetime(year, month, day, 9, 0, tzinfo=ROME_TZ)
            except ValueError:
                pass

    # 4. DD/MM/YYYY or DD.MM.YYYY
    m_slash = re.search(r"\b(\d{1,2})[/.](\d{1,2})[/.](\d{4})\b", s)
    if m_slash:
        try:
            return dt.datetime(int(m_slash.group(3)), int(m_slash.group(2)), int(m_slash.group(1)), 9, 0, tzinfo=ROME_TZ)
        except ValueError:
            pass

    return None


def safe_get(url: str, timeout: int = REQUEST_TIMEOUT) -> requests.Response:
    if not ROBOTS.allowed(url):
        raise PermissionError(f"Bloccato da robots.txt: {url}")
    resp = SESSION.get(url, timeout=timeout, allow_redirects=True)
    resp.raise_for_status()
    return resp


def parse_rss_entries(
    feed_url: str,
    fonte: str,
    fonte_primaria: bool = False,
    periodica: bool = False,
    paywall_parziale: bool = False,
    limit: int = 25,
) -> list[RawArticle]:
    resp = safe_get(feed_url)
    parsed = feedparser.parse(resp.content)
    if parsed.bozo and not parsed.entries:
        raise ValueError(f"RSS non valido: {parsed.bozo_exception}")
    out: list[RawArticle] = []
    for entry in parsed.entries[:limit]:
        title = clean_text(entry.get("title", ""))
        link = (entry.get("link") or "").strip()
        if not title or not link:
            continue
        pub_dt = None
        for key in ("published", "updated", "pubDate"):
            if entry.get(key):
                pub_dt = parse_any_date(entry.get(key))
                if pub_dt:
                    break
        if not pub_dt and entry.get("published_parsed"):
            tp = entry.published_parsed
            pub_dt = dt.datetime(tp.tm_year, tp.tm_mon, tp.tm_mday, tp.tm_hour, tp.tm_min, tzinfo=dt.timezone.utc).astimezone(ROME_TZ)
        desc = clean_text(entry.get("summary") or entry.get("description") or "")
        out.append(RawArticle(
            titolo=title,
            fonte=fonte,
            url_originale=link,
            data_pubblicazione=pub_dt,
            abstract=desc,
            fonte_primaria=fonte_primaria,
            periodica=periodica,
            paywall_parziale=paywall_parziale,
        ))
    return out


# ---------------------- FETCHERS SPECIFICI PER FONTE ----------------------

def fetch_quotidiano_sanita() -> tuple[list[RawArticle], SourceStatus]:
    url = "https://www.quotidianosanita.it/rss/"
    status = SourceStatus("Quotidiano Sanità", "Primaria", "RSS", "https://www.quotidianosanita.it/", note="Cadenza quotidiana")
    try:
        items = parse_rss_entries(url, "Quotidiano Sanità", fonte_primaria=True, limit=25)
        status.articoli_grezzi = len(items)
        return items, status
    except Exception as exc:
        status.stato = "Degradato"
        status.note = f"Errore RSS: {exc}"
        log.warning("Quotidiano Sanità fallita: %s", exc)
        return [], status


def fetch_mecosan() -> tuple[list[RawArticle], SourceStatus]:
    url = "https://www.francoangeli.it/riviste/sommario/225/mecosan"
    status = SourceStatus("Mecosan", "Primaria", "HTML", url, note="Rivista trimestrale Open Access")
    try:
        resp = safe_get(url)
        soup = BeautifulSoup(resp.text, "lxml")
        # Estrai anno/fascicolo dall'intestazione della pagina
        page_text = soup.get_text(" ", strip=True)
        fasc_m = re.search(r"(?:Fascicolo|Numero|N\.)\s*(\d+[\w/-]*)\s*[,/-]?\s*(20\d{2})", page_text, re.I)
        year_m = re.search(r"Anno\s+\w+.*?(20\d{2})", page_text, re.I)
        issue_year = int(fasc_m.group(2)) if fasc_m else (int(year_m.group(1)) if year_m else dt.datetime.now(ROME_TZ).year)
        issue_label = f"Fascicolo {fasc_m.group(1)}/{fasc_m.group(2)}" if fasc_m else f"Ultimo fascicolo Open Access ({issue_year})"
        # Data stimata del fascicolo corrente (evitando date future)
        now = dt.datetime.now(ROME_TZ)
        issue_dt = min(now - dt.timedelta(days=5), dt.datetime(issue_year, 12, 1, 9, 0, tzinfo=ROME_TZ))

        items: list[RawArticle] = []
        seen_urls: set[str] = set()
        for a in soup.select('a[href*="journals.francoangeli.it/index.php/mesaoa/article/view/"]'):
            href = a.get("href", "").strip()
            raw_text = clean_text(a.get_text(" ", strip=True))
            if not href or href in seen_urls or len(raw_text) < 25:
                continue
            seen_urls.add(href)
            # Il testo di FrancoAngeli contiene "Autori, Titolo articolo"
            # Separiamo in modo pulito mantenendo il titolo leggibile
            parts = [p.strip() for p in raw_text.split(",") if p.strip()]
            if len(parts) >= 2 and len(parts[-1]) > 25:
                title = parts[-1].rstrip("* ").strip()
                authors = ", ".join(parts[:-1])
                abstract = f"Articolo Open Access Mecosan ({issue_label}). Autori: {authors}."
            else:
                title = raw_text.rstrip("* ").strip()
                abstract = f"Articolo Open Access pubblicato su Mecosan ({issue_label})."
            items.append(RawArticle(
                titolo=title,
                fonte="Mecosan",
                url_originale=href,
                data_pubblicazione=issue_dt,
                abstract=abstract,
                fonte_primaria=True,
                periodica=True,
                forced_category="Approfondimento",
            ))
        status.articoli_grezzi = len(items)
        status.note = f"Trimestrale Open Access ({issue_label})"
        return items[:8], status
    except Exception as exc:
        status.stato = "Degradato"
        status.note = f"Errore HTML: {exc}"
        log.warning("Mecosan fallita: %s", exc)
        return [], status


def fetch_sda_bocconi() -> tuple[list[RawArticle], SourceStatus]:
    url = "https://www.sdabocconi.it/it/sda-bocconi-insight"
    status = SourceStatus("SDA Bocconi", "Primaria", "HTML", url, note="Periodica (Insight / CeRGAS / OASI)")
    try:
        resp = safe_get(url)
        soup = BeautifulSoup(resp.text, "lxml")
        health_terms = ("sanit", "ssn", "pnrr", "ospedal", "farmaceutic", "medic", "oasi", "cergas", "healthcare", "cura", "salute", "pazient", "brain health")
        items: list[RawArticle] = []
        seen: set[str] = set()
        for a in soup.select('a[href*="/sda-bocconi-insight/"]'):
            href = a.get("href", "").strip()
            full_url = urllib.parse.urljoin("https://www.sdabocconi.it", href)
            if full_url in seen or full_url.rstrip("/") == url.rstrip("/"):
                continue
            title = clean_text(a.get_text(" ", strip=True))
            if len(title) < 25:
                continue
            blob = f"{full_url} {title}".lower()
            if not any(t in blob for t in health_terms):
                continue
            seen.add(full_url)
            # Cerca eventuale data/abstract nel contenitore padre
            parent = a.find_parent(["article", "div", "li"])
            pub_dt = None
            excerpt = ""
            if parent:
                ptxt = clean_text(parent.get_text(" ", strip=True))
                pub_dt = parse_any_date(ptxt)
                p_tag = parent.find("p")
                if p_tag:
                    cand = clean_text(p_tag.get_text(" ", strip=True))
                    if cand != title and len(cand) > 30:
                        excerpt = cand
            if not pub_dt:
                # Recupera la data reale dalla pagina articolo (max 5 richieste veloci)
                if len(items) < 5:
                    try:
                        art_resp = safe_get(full_url, timeout=7)
                        art_soup = BeautifulSoup(art_resp.text, "lxml")
                        meta_d = art_soup.select_one('meta[property="article:published_time"], meta[name="date"], time')
                        if meta_d:
                            pub_dt = parse_any_date(meta_d.get("content") or meta_d.get("datetime") or meta_d.get_text())
                        if not excerpt:
                            meta_desc = art_soup.select_one('meta[name="description"], meta[property="og:description"]')
                            if meta_desc and meta_desc.get("content"):
                                excerpt = clean_text(meta_desc["content"])
                    except Exception:
                        pass
            items.append(RawArticle(
                titolo=title,
                fonte="SDA Bocconi",
                url_originale=full_url,
                data_pubblicazione=pub_dt,
                abstract=excerpt or "Approfondimento SDA Bocconi Insight su management e politiche sanitarie.",
                fonte_primaria=True,
                periodica=True,
            ))
            if len(items) >= 8:
                break
        status.articoli_grezzi = len(items)
        return items, status
    except Exception as exc:
        status.stato = "Degradato"
        status.note = f"Errore HTML: {exc}"
        log.warning("SDA Bocconi fallita: %s", exc)
        return [], status


def fetch_gimbe() -> tuple[list[RawArticle], SourceStatus]:
    url_comunicati = "https://www.gimbe.org/pagine/341/it/comunicatistampa"
    url_press = "https://press.gimbe.org/"
    status = SourceStatus("Fondazione GIMBE", "Primaria", "HTML", url_press, note="Comunicati e report Osservatorio GIMBE")
    items: list[RawArticle] = []
    try:
        resp = safe_get(url_comunicati)
        resp.encoding = "cp1252" if "charset=iso-8859" in resp.headers.get("Content-Type", "").lower() else (resp.apparent_encoding or "utf-8")
        soup = BeautifulSoup(resp.text, "lxml")
        # Struttura verificata: <p><span style="color:#01437f;">10 dicembre 2026</span><br/><strong style="color:#1a5c90;">TITOLO</strong></p><div class="news">...</div>
        for p in soup.find_all("p"):
            strong = p.find("strong")
            span = p.find("span")
            if not strong or not span:
                continue
            date_txt = clean_text(span.get_text(" ", strip=True))
            pub_dt = parse_any_date(date_txt)
            raw_heading = clean_text(strong.get_text(" ", strip=True))
            if not pub_dt or len(raw_heading) < 25:
                continue
            # I comunicati GIMBE inseriscono titolo + sottotitolo multi-frase dentro <strong>:
            # separiamo la prima frase come titolo e spostiamo i dati di dettaglio nell'abstract
            heading_parts = re.split(r"(?<=[.!?])\s+", raw_heading, maxsplit=1)
            title = heading_parts[0].rstrip(".")
            heading_rest = heading_parts[1] if len(heading_parts) > 1 else ""
            # Abstract e link dal div.news successivo
            news_div = p.find_next_sibling("div", class_="news")
            abstract = heading_rest
            link = url_press
            if news_div:
                paras = [clean_text(x.get_text(" ", strip=True)) for x in news_div.find_all("p") if len(clean_text(x.get_text(" ", strip=True))) > 40]
                if not abstract and paras:
                    abstract = paras[0]
                for a in news_div.find_all("a", href=True):
                    href = a["href"].strip()
                    if "gimbe.org" in href and not href.startswith("mailto:"):
                        link = href
                        break
            items.append(RawArticle(
                titolo=title,
                fonte="Fondazione GIMBE",
                url_originale=link,
                data_pubblicazione=pub_dt,
                abstract=abstract,
                fonte_primaria=True,
                periodica=True,
            ))
            if len(items) >= 12:
                break
        status.articoli_grezzi = len(items)
        return items, status
    except Exception as exc:
        status.stato = "Degradato"
        status.note = f"Errore HTML: {exc}"
        log.warning("Fondazione GIMBE fallita: %s", exc)
        return [], status


def fetch_agenas() -> tuple[list[RawArticle], SourceStatus]:
    url = "https://www.agenas.gov.it/index.php?format=feed&type=rss"
    status = SourceStatus("AGENAS", "Integrativa", "RSS", "https://www.agenas.gov.it/", note="Documenti tecnici, DM 77, HTA")
    try:
        items = parse_rss_entries(url, "AGENAS", fonte_primaria=False, periodica=True, limit=15)
        status.articoli_grezzi = len(items)
        return items, status
    except Exception as exc:
        status.stato = "Degradato"
        status.note = f"Errore RSS: {exc}"
        log.warning("AGENAS fallita: %s", exc)
        return [], status


def fetch_trendsanita() -> tuple[list[RawArticle], SourceStatus]:
    status = SourceStatus("TrendSanità", "Integrativa", "RSS", "https://trendsanita.it/", note="Feed principale + tag management")
    try:
        items = parse_rss_entries("https://trendsanita.it/feed/", "TrendSanità", limit=15)
        try:
            mgmt_items = parse_rss_entries("https://trendsanita.it/tag/management/feed/", "TrendSanità", limit=10)
            seen = {canonical_url(x.url_originale) for x in items}
            for it in mgmt_items:
                if canonical_url(it.url_originale) not in seen:
                    items.append(it)
                    seen.add(canonical_url(it.url_originale))
        except Exception:
            pass
        status.articoli_grezzi = len(items)
        return items, status
    except Exception as exc:
        status.stato = "Degradato"
        status.note = f"Errore RSS: {exc}"
        log.warning("TrendSanità fallita: %s", exc)
        return [], status


def fetch_panorama() -> tuple[list[RawArticle], SourceStatus]:
    url = "https://www.panoramadellasanita.it/"
    status = SourceStatus("Panorama della Sanità", "Integrativa", "HTML", url, note="Cadenza quotidiana/settimanale")
    try:
        resp = safe_get(url)
        soup = BeautifulSoup(resp.text, "lxml")
        items: list[RawArticle] = []
        seen: set[str] = set()
        for art in soup.select("article, .td_module_wrap, .post, .item-details"):
            a = art.select_one("h1 a, h2 a, h3 a, h4 a, .entry-title a")
            if not a or not a.get("href"):
                continue
            href = urllib.parse.urljoin(url, a["href"].strip())
            if href in seen or "panoramadellasanita.it" not in href:
                continue
            title = clean_text(a.get_text(" ", strip=True))
            if len(title) < 20:
                continue
            seen.add(href)
            t_el = art.select_one("time, .td-post-date, .entry-date, .date")
            pub_dt = parse_any_date(t_el.get("datetime") or t_el.get_text(" ", strip=True)) if t_el else None
            ex_el = art.select_one(".td-excerpt, .entry-summary, p")
            excerpt = clean_text(ex_el.get_text(" ", strip=True)) if ex_el else ""
            items.append(RawArticle(
                titolo=title,
                fonte="Panorama della Sanità",
                url_originale=href,
                data_pubblicazione=pub_dt,
                abstract=excerpt if excerpt != title else "",
            ))
            if len(items) >= 20:
                break
        # Fallback su link diretti se i selettori standard restituiscono poco
        if len(items) < 3:
            for a in soup.select('a[href*="/site/"]'):
                href = urllib.parse.urljoin(url, a["href"].strip())
                title = clean_text(a.get_text(" ", strip=True))
                if href in seen or len(title) < 30 or "/category/" in href or "/tag/" in href:
                    continue
                seen.add(href)
                items.append(RawArticle(titolo=title, fonte="Panorama della Sanità", url_originale=href, data_pubblicazione=None))
                if len(items) >= 12:
                    break
        # Se mancano le date, arricchisci i primi 6 articoli leggendo meta og/published_time
        for it in items[:6]:
            if not it.data_pubblicazione or not it.abstract:
                try:
                    ar = safe_get(it.url_originale, timeout=7)
                    asoup = BeautifulSoup(ar.text, "lxml")
                    if not it.data_pubblicazione:
                        mt = asoup.select_one('meta[property="article:published_time"], time[datetime]')
                        if mt:
                            it.data_pubblicazione = parse_any_date(mt.get("content") or mt.get("datetime"))
                    if not it.abstract:
                        md = asoup.select_one('meta[property="og:description"], meta[name="description"]')
                        if md and md.get("content"):
                            it.abstract = clean_text(md["content"])
                except Exception:
                    pass
        status.articoli_grezzi = len(items)
        return items, status
    except Exception as exc:
        status.stato = "Degradato"
        status.note = f"Errore HTML: {exc}"
        log.warning("Panorama della Sanità fallita: %s", exc)
        return [], status


def fetch_aboutpharma() -> tuple[list[RawArticle], SourceStatus]:
    url = "https://www.aboutpharma.com/"
    status = SourceStatus("AboutPharma", "Integrativa", "HTML", url, note="Policy sanitaria, regolatorio, HTA, AI")
    try:
        resp = safe_get(url)
        soup = BeautifulSoup(resp.text, "lxml")
        items: list[RawArticle] = []
        seen: set[str] = set()
        for a in soup.select("h2 a, h3 a, .fusion-post-title a, .entry-title a, article a"):
            href = a.get("href", "").strip()
            if not href.startswith("https://www.aboutpharma.com/"):
                continue
            if any(x in href for x in ("/tag/", "/category/", "/author/", "/eventi/", "/abbonamenti", "/privacy", "/cookie", "/chi-siamo")):
                continue
            title = clean_text(a.get_text(" ", strip=True))
            if len(title) < 28 or href in seen:
                continue
            seen.add(href)
            parent = a.find_parent(["article", "div", "li"])
            pub_dt = None
            excerpt = ""
            if parent:
                t_el = parent.select_one("time, .updated, .date, .published")
                if t_el:
                    pub_dt = parse_any_date(t_el.get("datetime") or t_el.get_text(" ", strip=True))
                p_el = parent.find("p")
                if p_el:
                    cand = clean_text(p_el.get_text(" ", strip=True))
                    if cand != title and len(cand) > 30:
                        excerpt = cand
            items.append(RawArticle(
                titolo=title,
                fonte="AboutPharma",
                url_originale=href,
                data_pubblicazione=pub_dt,
                abstract=excerpt,
            ))
            if len(items) >= 25:
                break
        # Pre-filtra per rilevanza prima di arricchire date/abstract (risparmia richieste)
        relevant_candidates = [it for it in items if is_relevant_text(it.titolo + " " + it.abstract)]
        for it in relevant_candidates[:6]:
            if not it.data_pubblicazione or not it.abstract:
                try:
                    ar = safe_get(it.url_originale, timeout=7)
                    asoup = BeautifulSoup(ar.text, "lxml")
                    if not it.data_pubblicazione:
                        mt = asoup.select_one('meta[property="article:published_time"], time[datetime]')
                        if mt:
                            it.data_pubblicazione = parse_any_date(mt.get("content") or mt.get("datetime"))
                    if not it.abstract:
                        md = asoup.select_one('meta[property="og:description"], meta[name="description"]')
                        if md and md.get("content"):
                            it.abstract = clean_text(md["content"])
                except Exception:
                    pass
        status.articoli_grezzi = len(items)
        return relevant_candidates, status
    except Exception as exc:
        status.stato = "Degradato"
        status.note = f"Errore HTML: {exc}"
        log.warning("AboutPharma fallita: %s", exc)
        return [], status


def fetch_salute_internazionale() -> tuple[list[RawArticle], SourceStatus]:
    url = "https://saluteinternazionale.info/feed/"
    status = SourceStatus("SaluteInternazionale", "Integrativa", "RSS", "https://www.saluteinternazionale.info/", note="Cadenza settimanale (sistemi sanitari)")
    try:
        items = parse_rss_entries(url, "SaluteInternazionale", periodica=True, limit=15)
        status.articoli_grezzi = len(items)
        return items, status
    except Exception as exc:
        status.stato = "Degradato"
        status.note = f"Errore RSS: {exc}"
        log.warning("SaluteInternazionale fallita: %s", exc)
        return [], status


def fetch_altems() -> tuple[list[RawArticle], SourceStatus]:
    url = "https://altems.unicatt.it/altems-news-ed-eventi"
    status = SourceStatus("ALTEMS (Università Cattolica)", "Integrativa", "HTML", url, note="Periodica (ricerca e formazione manageriale)")
    try:
        resp = safe_get(url)
        soup = BeautifulSoup(resp.text, "lxml")
        items: list[RawArticle] = []
        seen: set[str] = set()
        for a in soup.select('a[href*="/news/"]'):
            href = urllib.parse.urljoin("https://altems.unicatt.it", a.get("href", "").strip())
            title = clean_text(a.get_text(" ", strip=True))
            if href in seen or len(title) < 25:
                continue
            seen.add(href)
            parent = a.find_parent(["article", "div", "li"])
            pub_dt = parse_any_date(parent.get_text(" ", strip=True)) if parent else None
            # Estrai anno dall'URL es. /news/2026/...
            if not pub_dt:
                ym = re.search(r"/news/(20\d{2})/", href)
                if ym:
                    # Verifica data nella pagina dettaglio per i primi 4
                    if len(items) < 4:
                        try:
                            ar = safe_get(href, timeout=7)
                            asoup = BeautifulSoup(ar.text, "lxml")
                            mt = asoup.select_one('meta[property="article:published_time"], time, .date')
                            if mt:
                                pub_dt = parse_any_date(mt.get("content") or mt.get_text(" ", strip=True))
                        except Exception:
                            pass
            items.append(RawArticle(
                titolo=title,
                fonte="ALTEMS (Università Cattolica)",
                url_originale=href,
                data_pubblicazione=pub_dt,
                abstract="Aggiornamento ricerca, report e iniziative manageriali ALTEMS (Università Cattolica).",
                periodica=True,
                forced_category="Approfondimento",
            ))
            if len(items) >= 8:
                break
        status.articoli_grezzi = len(items)
        return items, status
    except Exception as exc:
        status.stato = "Degradato"
        status.note = f"Errore HTML: {exc}"
        log.warning("ALTEMS fallita: %s", exc)
        return [], status


def fetch_fiaso() -> tuple[list[RawArticle], SourceStatus]:
    url = "https://www.fiaso.it/"
    status = SourceStatus("FIASO", "Integrativa", "HTML", url, note="Posizioni e iniziative aziende sanitarie")
    try:
        resp = safe_get(url)
        soup = BeautifulSoup(resp.text, "lxml")
        items: list[RawArticle] = []
        seen: set[str] = set()
        for art in soup.select(".home-notizia-titolo, article, .post, .elementor-post, .card, h2, h3"):
            a = art.find("a", href=True) if art.name != "a" else art
            if not a:
                continue
            href = urllib.parse.urljoin(url, a["href"].strip())
            if not href.startswith("https://www.fiaso.it/") or href == url:
                continue
            if any(x in href for x in ("/category/", "/tag/", "/chi-siamo", "/contatti", "/privacy", "/cookie", "/eventi/", "/formazione/", "informativa-")):
                continue
            title = clean_text(a.get_text(" ", strip=True))
            if len(title) < 28 or href in seen:
                continue
            seen.add(href)
            pub_dt = parse_any_date(art.get_text(" ", strip=True))
            p = art.find("p")
            excerpt = clean_text(p.get_text(" ", strip=True)) if p else ""
            items.append(RawArticle(
                titolo=title,
                fonte="FIASO",
                url_originale=href,
                data_pubblicazione=pub_dt,
                abstract=excerpt if excerpt != title else "",
                periodica=True,
            ))
            if len(items) >= 12:
                break
        # Arricchisci data reale e abstract dai meta delle prime 6 pagine
        for it in items[:6]:
            if not it.data_pubblicazione or not it.abstract:
                try:
                    ar = safe_get(it.url_originale, timeout=7)
                    asoup = BeautifulSoup(ar.text, "lxml")
                    if not it.data_pubblicazione:
                        mt = asoup.select_one('meta[property="article:published_time"], time[datetime]')
                        if mt:
                            it.data_pubblicazione = parse_any_date(mt.get("content") or mt.get("datetime"))
                    if not it.abstract:
                        md = asoup.select_one('meta[property="og:description"], meta[name="description"]')
                        if md and md.get("content"):
                            it.abstract = clean_text(md["content"])
                except Exception:
                    pass
        status.articoli_grezzi = len(items)
        return items, status
    except Exception as exc:
        status.stato = "Degradato"
        status.note = f"Errore HTML: {exc}"
        log.warning("FIASO fallita: %s", exc)
        return [], status


def fetch_sanita24() -> tuple[list[RawArticle], SourceStatus]:
    url = "https://www.ilsole24ore.com/rss/salute.xml"
    status = SourceStatus(
        "Sanità24 (Il Sole 24 Ore)",
        "Integrativa",
        "RSS",
        "https://sanita24.ilsole24ore.com/",
        note="Paywall parziale: solo titolo, data e abstract pubblico",
    )
    try:
        items = parse_rss_entries(url, "Sanità24 (Il Sole 24 Ore)", paywall_parziale=True, limit=20)
        status.articoli_grezzi = len(items)
        return items, status
    except Exception as exc:
        status.stato = "Degradato"
        status.note = f"Errore RSS: {exc}"
        log.warning("Sanità24 fallita: %s", exc)
        return [], status


# ---------------------- FILTRO, CATEGORIZZAZIONE E SINTESI ----------------------

def is_relevant_text(text: str) -> bool:
    low = f" {text.lower()} "
    for pat in EXCLUDE_PATTERNS:
        if re.search(pat, low):
            return False
    return any(kw in low for kw in RELEVANCE_KEYWORDS)


def classify_category(article: RawArticle) -> str:
    if article.forced_category:
        # Per Mecosan/ALTEMS se il titolo ha un tema manageriale netto lo manteniamo comunque Approfondimento
        # se è un approfondimento periodico, altrimenti mappiamo
        return article.forced_category
    blob = f" {article.titolo} {article.abstract} ".lower()
    scores: dict[str, int] = {}
    for cat, kws in CATEGORY_RULES:
        score = sum(2 if kw in article.titolo.lower() else 1 for kw in kws if kw in blob)
        if score > 0:
            scores[cat] = score
    if not scores:
        return "Approfondimento" if article.periodica else "Governance"
    return max(scores.items(), key=lambda kv: kv[1])[0]


def assign_priority(article: RawArticle, categoria: str, age_hours: float, is_approfondimento: bool) -> str:
    blob = f" {article.titolo} {article.abstract} ".lower()
    score = 0
    if article.fonte_primaria:
        score += 3
    if age_hours <= 36 and not is_approfondimento:
        score += 3
    elif age_hours <= 72 and not is_approfondimento:
        score += 1
    elif is_approfondimento:
        score -= 1

    high_impact_terms = [
        "manovra", "fondo sanitario", "payback", "dm 77", "case della comunità",
        "ospedali di comunità", "pnrr", "liste d'attesa", "liste di attesa",
        "ccnl", "direzioni strategiche", "dirigenti medici", "lea", "hta",
        "sanità digitale", "riforma", "ssn", "caregiver", "aifa",
    ]
    hits = sum(1 for t in high_impact_terms if t in blob)
    score += min(hits, 4)

    if categoria in ("Finanziamento & Manovra", "Governance", "Territorio & DM 77", "Personale & Contratti"):
        score += 1

    if score >= 7:
        return "Alta"
    if score >= 4:
        return "Media"
    return "Bassa"


def build_executive_summary(article: RawArticle) -> str:
    """Genera una sintesi asciutta di massimo 2 frasi basata solo su abstract/titolo reali."""
    raw = clean_text(article.abstract)
    # Rimuovi prefissi ridondanti o ripetizioni del titolo
    if raw:
        raw = re.sub(r"^(?:ROMA|MILANO|BOLOGNA|TORINO)\s*[-–:]\s*", "", raw)
        raw = re.sub(r"\s*Leggi\s+tutto\.?$", "", raw, flags=re.I)
        raw = re.sub(r"\s*\[\u2026\]|\s*\[\.\.\.\]", ".", raw)
        # Se l'abstract inizia ripetendo esattamente il titolo, toglilo
        if raw.lower().startswith(article.titolo.lower()[:50]):
            rest = raw[len(article.titolo):].lstrip(" .:-–")
            if len(rest) > 40:
                raw = rest

    if not raw or len(raw) < 35:
        if article.paywall_parziale:
            return f"{article.titolo}. Sintesi integrale riservata agli abbonati sulla testata originale."
        return f"{article.titolo} (approfondimento pubblicato su {article.fonte})."

    # Spezza in frasi e prendi massimo 2 frasi (max ~280 caratteri)
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-ZÀÈÉÌÒÙ0-9\"«])", raw)
    selected: list[str] = []
    total_len = 0
    for s in sentences:
        s = s.strip()
        if not s:
            continue
        if len(selected) == 0 and len(s) > 260:
            s = s[:255].rsplit(" ", 1)[0].rstrip(" ,;:") + "."
            selected.append(s)
            break
        if total_len + len(s) <= 290 or not selected:
            if not s.endswith((".", "!", "?")):
                s += "."
            selected.append(s)
            total_len += len(s)
        if len(selected) >= 2:
            break
    summary = " ".join(selected)
    # Evita aggettivi enfatici se presenti in residui promozionali
    return summary


def build_management_impact(article: RawArticle, categoria: str) -> str:
    blob = f" {article.titolo} {article.abstract} ".lower()
    for triggers, impact in IMPACT_PATTERNS:
        if any(t in blob for t in triggers):
            return impact
    return CATEGORY_DEFAULT_IMPACT.get(categoria, CATEGORY_DEFAULT_IMPACT["Governance"])


def normalize_title_tokens(title: str) -> set[str]:
    words = re.findall(r"[a-zàèéìòù0-9]{3,}", title.lower())
    return {w for w in words if w not in STOPWORDS}


def is_duplicate(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if canonical_url(a["url_originale"]) == canonical_url(b["url_originale"]):
        return True
    t1 = a["titolo"].lower()
    t2 = b["titolo"].lower()
    if SequenceMatcher(None, t1, t2).ratio() >= 0.72:
        return True
    tok1 = normalize_title_tokens(t1)
    tok2 = normalize_title_tokens(t2)
    if tok1 and tok2:
        inter = len(tok1 & tok2)
        union = len(tok1 | tok2)
        if union > 0 and (inter / union) >= 0.58 and inter >= 4:
            return True
    return False


def deduplicate(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    prio_rank = {"Alta": 3, "Media": 2, "Bassa": 1}
    # Ordina prima i più autorevoli (fonte primaria, priorità alta, non paywall)
    ordered = sorted(
        items,
        key=lambda x: (
            1 if x["fonte_primaria"] else 0,
            0 if x.get("paywall_parziale") else 1,
            prio_rank.get(x["priorita"], 0),
            x["data_pubblicazione_iso"],
        ),
        reverse=True,
    )
    kept: list[dict[str, Any]] = []
    for cand in ordered:
        matched = None
        for existing in kept:
            if is_duplicate(cand, existing):
                matched = existing
                break
        if matched:
            altre = matched.setdefault("altre_fonti", [])
            if cand["fonte"] != matched["fonte"] and cand["fonte"] not in altre:
                altre.append(cand["fonte"])
        else:
            kept.append(cand)
    return kept


def run_fetch() -> dict[str, Any]:
    now = dt.datetime.now(ROME_TZ)
    log.info("Avvio acquisizione fonti — %s (%s)", now.strftime("%Y-%m-%d %H:%M"), now.tzname())

    fetchers = [
        fetch_quotidiano_sanita,
        fetch_mecosan,
        fetch_sda_bocconi,
        fetch_gimbe,
        fetch_agenas,
        fetch_trendsanita,
        fetch_panorama,
        fetch_aboutpharma,
        fetch_salute_internazionale,
        fetch_altems,
        fetch_fiaso,
        fetch_sanita24,
    ]

    all_processed: list[dict[str, Any]] = []
    statuses: list[SourceStatus] = []

    for fn in fetchers:
        raw_items, st = fn()
        # Filtro editoriale rilevanza
        relevant = [it for it in raw_items if is_relevant_text(f"{it.titolo} {it.abstract}")]

        # Selezione finestra temporale:
        # 1) Prima proviamo ultime 48h (72h per weekend/lunedì o fonti senza orario preciso)
        fresh: list[tuple[RawArticle, float, bool]] = []
        recent_extended: list[tuple[RawArticle, float, bool]] = []

        max_ext_days = 180 if st.fonte == "Mecosan" else (45 if st.fonte in ("ALTEMS (Università Cattolica)", "SDA Bocconi") else 21)

        for it in relevant:
            if it.data_pubblicazione is None:
                # Se la pagina non espone data ma è in home/ultimo numero:
                # per periodiche trattala come approfondimento recente, per quotidiane assegna data odierna stimata solo se prima pagina
                if it.periodica:
                    recent_extended.append((it, 24.0 * 7, True))
                else:
                    fresh.append((it, 24.0, False))
                continue

            age_h = max(0.0, (now - it.data_pubblicazione).total_seconds() / 3600.0)
            if age_h <= 48.0:
                fresh.append((it, age_h, False))
            elif (it.periodica or st.fonte in ("AGENAS", "Fondazione GIMBE", "FIASO", "SaluteInternazionale")) and age_h <= max_ext_days * 24.0:
                recent_extended.append((it, age_h, True))

        chosen = fresh
        if not chosen and recent_extended:
            # Fonti a bassa frequenza: includi i 2-3 approfondimenti più recenti
            recent_extended.sort(key=lambda t: t[1])
            cap = 3 if st.fonte in ("Mecosan", "SDA Bocconi", "Fondazione GIMBE") else 2
            chosen = recent_extended[:cap]
        elif st.fonte == "Mecosan" and not chosen and relevant:
            chosen = [(it, 24.0 * 14, True) for it in relevant[:3]]

        # Cap per fonte per mantenere il feed bilanciato e leggibile in 3 minuti
        per_source_cap = 6 if st.priorita_fonte == "Primaria" else 4
        chosen.sort(key=lambda t: t[1])
        chosen = chosen[:per_source_cap]

        for it, age_h, is_approf in chosen:
            pub_dt = it.data_pubblicazione or now
            cat = classify_category(it)
            if is_approf and st.fonte in ("Mecosan", "ALTEMS (Università Cattolica)"):
                cat = "Approfondimento"
            prio = assign_priority(it, cat, age_h, is_approf)
            c_url = canonical_url(it.url_originale)
            art_id = hashlib.sha1(c_url.encode("utf-8")).hexdigest()[:12]

            all_processed.append({
                "id": art_id,
                "titolo": it.titolo,
                "fonte": it.fonte,
                "fonte_primaria": it.fonte_primaria,
                "url_originale": it.url_originale,
                "data_pubblicazione": pub_dt.strftime("%Y-%m-%d"),
                "data_pubblicazione_iso": pub_dt.isoformat(),
                "categoria": cat,
                "priorita": prio,
                "sintesi_executiva": build_executive_summary(it),
                "impatto_gestionale": build_management_impact(it, cat),
                "approfondimento_recente": is_approf,
                "paywall_parziale": it.paywall_parziale,
                "altre_fonti": [],
            })

        st.articoli_estratti = len(chosen)
        if st.stato == "OK" and st.articoli_estratti == 0:
            st.stato = "Senza novità"
            if not st.note:
                st.note = "Nessun contenuto gestionale recente nella finestra attiva"
        elif st.stato == "OK" and chosen and all(x[2] for x in chosen):
            st.note = f"{st.note} — inclusi approfondimenti recenti".strip(" —")

        statuses.append(st)
        log.info("  %-28s | %-4s | %-12s | raw=%2d kept=%2d", st.fonte, st.metodo, st.stato, st.articoli_grezzi, st.articoli_estratti)

    # Deduplicazione cross-testata
    deduped = deduplicate(all_processed)

    # Ordinamento finale: priorità (Alta > Media > Bassa), poi freschezza (non approfondimento prima), poi data desc
    prio_rank = {"Alta": 3, "Media": 2, "Bassa": 1}
    deduped.sort(
        key=lambda x: (
            prio_rank.get(x["priorita"], 0),
            0 if x["approfondimento_recente"] else 1,
            1 if x["fonte_primaria"] else 0,
            x["data_pubblicazione_iso"],
        ),
        reverse=True,
    )

    # Conta novità fresche (<= 48h)
    fresh_count = sum(1 for x in deduped if not x["approfondimento_recente"])
    nota_giornata = ""
    if fresh_count < 4:
        nota_giornata = "Oggi poche novità di rilievo nelle ultime 48 ore: inclusi gli approfondimenti più recenti delle fonti periodiche."

    # Top 3 priorità del giorno (diversificando le fonti se possibile)
    top3: list[str] = []
    used_sources: set[str] = set()
    for art in deduped:
        if len(top3) >= 3:
            break
        if art["fonte"] not in used_sources or len(deduped) <= 3:
            top3.append(art["id"])
            used_sources.add(art["fonte"])
    for art in deduped:
        if len(top3) >= 3:
            break
        if art["id"] not in top3:
            top3.append(art["id"])

    ok_count = sum(1 for s in statuses if s.stato == "OK")
    no_news_count = sum(1 for s in statuses if s.stato == "Senza novità")
    degraded_count = sum(1 for s in statuses if s.stato == "Degradato")

    briefing = {
        "data_briefing": now.strftime("%Y-%m-%d"),
        "generato_il_iso": now.isoformat(),
        "aggiornato_alle": f"{now.strftime('%H:%M')} {now.tzname()}",
        "nota_giornata": nota_giornata,
        "totale_notizie": len(deduped),
        "novita_48h": fresh_count,
        "top3_ids": top3,
        "notizie": deduped,
        "diagnostica_fonti": {
            "totale": len(statuses),
            "ok": ok_count,
            "senza_novita": no_news_count,
            "degradate": degraded_count,
            "riepilogo": f"{ok_count}/{len(statuses)} fonti OK"
            + (f" — {no_news_count} senza novità" if no_news_count else "")
            + (f" — {degraded_count} degradate" if degraded_count else ""),
            "dettaglio": [
                {
                    "fonte": s.fonte,
                    "priorita_fonte": s.priorita_fonte,
                    "metodo": s.metodo,
                    "stato": s.stato,
                    "articoli_grezzi": s.articoli_grezzi,
                    "articoli_estratti": s.articoli_estratti,
                    "note": s.note,
                    "url_fonte": s.url_fonte,
                }
                for s in statuses
            ],
        },
        "podcast": None,  # popolato da generate_podcast.py
    }

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)

    latest_path = DATA_DIR / "briefing_latest.json"
    latest_path.write_text(json.dumps(briefing, ensure_ascii=False, indent=2), encoding="utf-8")

    # Salva copia datata nell'archivio (ultimi 7 giorni)
    day_path = ARCHIVE_DIR / f"{briefing['data_briefing']}.json"
    day_path.write_text(json.dumps(briefing, ensure_ascii=False, indent=2), encoding="utf-8")
    prune_and_index_archive(now.date())

    log.info("Completato: %d notizie uniche salvate in %s", len(deduped), latest_path)
    return briefing


def prune_and_index_archive(today: dt.date) -> None:
    cutoff = today - dt.timedelta(days=7)
    entries: list[dict[str, Any]] = []
    for fp in sorted(ARCHIVE_DIR.glob("????-??-??.json"), reverse=True):
        try:
            d = dt.date.fromisoformat(fp.stem)
        except ValueError:
            continue
        if d < cutoff:
            fp.unlink(missing_ok=True)
            continue
        try:
            payload = json.loads(fp.read_text(encoding="utf-8"))
            pod = payload.get("podcast") or {}
            entries.append({
                "data": fp.stem,
                "totale_notizie": payload.get("totale_notizie", 0),
                "aggiornato_alle": payload.get("aggiornato_alle", ""),
                "file": f"data/archive/{fp.name}",
                "audio_file": pod.get("audio_archivio"),
                "durata_formattata": pod.get("durata_formattata"),
            })
        except Exception:
            continue
    (DATA_DIR / "archive_index.json").write_text(
        json.dumps({"giorni": entries[:7]}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


if __name__ == "__main__":
    result = run_fetch()
    if result["totale_notizie"] == 0:
        log.error("Nessuna notizia estratta da alcuna fonte.")
        sys.exit(1)
