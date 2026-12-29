#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Crawler per estrarre i film in programmazione nei cinema di Matera
da comingsoon.it e salvarli in un file JSON.
"""

import requests
from bs4 import BeautifulSoup
import json
import re
from datetime import datetime, timedelta
from typing import Dict, List, Any, Optional
from collections import defaultdict
import unicodedata

# URL dei cinema di Matera
CINEMA_URLS = {
    "Cinema Comunale Guerrieri": "https://www.comingsoon.it/cinema/matera/cinema-comunale-guerrieri/2635/",
    "Il Piccolo": "https://www.comingsoon.it/cinema/matera/il-piccolo/4976/",
    "Red Carpet Cinema": "https://www.comingsoon.it/cinema/matera/uci-cinemas-red-carpet/5635/"
}

RED_CARPET_OFFICIAL_URL = "https://matera.redcarpetcinema.it/index.php"

UCI_THEATRE_SLUG = "uci-cinemas-redcarpet-matera"
UCI_API_BASE_URL = "https://uci-backend-production-1042268733238.europe-west8.run.app/api"
WEBTIC_API_BASE_URL = "https://secure.webtic.it/api/wtjsonservices.ashx"
WEBTIC_IL_PICCOLO_LOCAL_ID = 5357
WEBTIC_RED_CARPET_LOCAL_ID = 7554
REPORT_WINDOW_DAYS = 7
TELEGRAM_MAX_MESSAGE_LENGTH = 4096

def get_page(url: str) -> BeautifulSoup:
    """
    Scarica una pagina web e restituisce un oggetto BeautifulSoup.
    
    Args:
        url: URL della pagina da scaricare
        
    Returns:
        BeautifulSoup object
    """
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
    }
    try:
        response = requests.get(url, headers=headers, timeout=10)
        response.raise_for_status()
        return BeautifulSoup(response.text, 'html.parser')
    except requests.RequestException as e:
        print(f"Errore nel caricare {url}: {e}")
        return None


def normalize_title(title: str) -> str:
    """Normalizza un titolo film per confronti tra fonti diverse."""
    if not title:
        return ""
    normalized = unicodedata.normalize("NFKD", title)
    normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    normalized = normalized.lower()
    normalized = re.sub(r"[^a-z0-9]+", " ", normalized)
    return normalized.strip()


def report_window_dates(window_days: int = REPORT_WINDOW_DAYS) -> List[str]:
    """Ritorna le date ISO da oggi per i successivi N giorni (incluso oggi)."""
    today = datetime.now().date()
    return [(today + timedelta(days=i)).isoformat() for i in range(window_days)]


def filter_programmazione_by_dates(programmazione: List[Dict[str, Any]], allowed_dates: List[str]) -> List[Dict[str, Any]]:
    """Filtra la programmazione in base alla finestra temporale desiderata."""
    allowed = set(allowed_dates)
    filtered = [p for p in programmazione if p.get("data") in allowed and p.get("orari")]
    filtered.sort(key=lambda x: x.get("data", ""))
    return filtered


# Prefissi VO Webtic: "(O.V.) X", "OV - X", "(V.O.S.) X", "(Lingua Originale) X" (Red Carpet).
# Parentesi o separatore obbligatori: evita falsi positivi su titoli come "Ovunque".
_OV_LABEL = r"(?:o\.?\s*v\.?|v\.?\s*o\.?\s*s?\.?|lingua\s+originale|versione\s+originale)"
_OV_PREFIX_RE = re.compile(
    rf"^\s*(?:\(\s*{_OV_LABEL}\s*\)|{_OV_LABEL}(?=\s*[-:–—]))\s*[-:–—]?\s*",
    re.I,
)


def strip_ov_prefix(title: str) -> str:
    """Rimuove prefissi VO dal titolo (es. '(O.V.)', '(Lingua Originale)')."""
    if not title:
        return ""
    cleaned = _OV_PREFIX_RE.sub("", title, count=1)
    return re.sub(r"\s+", " ", cleaned).strip()


def is_ov_title(title: str) -> bool:
    """Rileva titoli marcati come lingua originale in Webtic."""
    if not title:
        return False
    return _OV_PREFIX_RE.match(title) is not None


# Suffissi/prefissi Webtic che non fanno parte del titolo del film
# (es. Red Carpet: "Atmos - X", "X - Vm 14", "X - Ospiti In Sala", "X (Vos)").
_WEBTIC_PREFIX_RE = re.compile(r"^\s*(?:atmos|imax|3d|4dx|dolby|evento)\s*[-:]\s*", re.I)
_WEBTIC_VO_SUFFIX_RE = re.compile(
    r"\s*[-(\[]\s*(?:v\.?\s*o\.?\s*s?\.?|o\.?\s*v\.?|vos|versione originale|lingua originale)\s*[)\]]?\s*$", re.I
)
_WEBTIC_NOISE_SUFFIX_RE = re.compile(
    r"\s*(?:-\s*(?:vm\s*\d{1,2}|ospiti in sala|anteprima|evento speciale|atmos|3d)|\s\(?vm\s*\d{1,2}\)?)\s*$", re.I
)
_WEBTIC_LANG_PREFIX_RE = re.compile(r"^\s*\(\s*([A-Z]{2,3})\s*\)\s*")


def clean_webtic_title(raw_title: str) -> tuple:
    """Ritorna (titolo pulito, is_vo) partendo dal titolo grezzo Webtic."""
    if not raw_title:
        return "", False
    is_vo = is_ov_title(raw_title)
    title = strip_ov_prefix(raw_title)
    changed = True
    while changed:
        changed = False
        if _WEBTIC_PREFIX_RE.search(title):
            title = _WEBTIC_PREFIX_RE.sub("", title, count=1)
            changed = True
        # Codice lingua audio, es. "(JP) Your Name" / "(EN) Dune": VO se non italiano.
        lang = _WEBTIC_LANG_PREFIX_RE.match(title)
        if lang:
            title = title[lang.end():]
            if lang.group(1).upper() not in {"IT", "ITA"}:
                is_vo = True
            changed = True
    changed = True
    while changed:
        changed = False
        if _WEBTIC_VO_SUFFIX_RE.search(title):
            title = _WEBTIC_VO_SUFFIX_RE.sub("", title)
            is_vo = True
            changed = True
        if _WEBTIC_NOISE_SUFFIX_RE.search(title):
            title = _WEBTIC_NOISE_SUFFIX_RE.sub("", title)
            changed = True
    return re.sub(r"\s+", " ", title).strip(), is_vo


def _merge_truncated_vo_titles(by_title: Dict[str, Dict[str, Any]]) -> None:
    """
    Red Carpet tronca i titoli VO per far spazio al prefisso
    ("(Lingua Originale) Scrooge E Gli Spiriti" vs "Scrooge E Gli Spiriti Del Natale").
    Il taglio puo' cadere a meta' parola ("Your Na" vs "Your Name. 4k ...").
    Se un titolo solo-VO e' l'inizio di UN SOLO titolo in italiano, fonde gli orari li'.
    """
    for vo_title in list(by_title):
        vo_data = by_title[vo_title]
        if vo_data["lingue_disponibili"] != {"OV"} or len(vo_title) < 5:
            continue
        prefix = vo_title.lower()
        candidates = [
            t for t, d in by_title.items()
            if t != vo_title and "ITA" in d["lingue_disponibili"] and t.lower().startswith(prefix)
        ]
        if len(candidates) != 1:
            continue
        target = by_title[candidates[0]]
        target["lingua_originale"] = True
        target["lingue_disponibili"].add("OV")
        target["orari"].update(vo_data["orari"])
        for field in ("programmazione", "programmazione_vo", "programmazione_non_vo"):
            for day, times in vo_data[field].items():
                target[field][day].update(times)
        del by_title[vo_title]


def scrape_il_piccolo_webtic(allowed_dates: List[str], local_id: int = WEBTIC_IL_PICCOLO_LOCAL_ID) -> List[Dict[str, Any]]:
    """
    Recupera la programmazione di Il Piccolo da Webtic.
    Fallback gestito a livello chiamante: se fallisce ritorna [].
    """
    params = {
        "localid": str(local_id),
        "trackid": "33",
        "wtid": "getFullScheduling",
    }
    headers = {
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0",
    }
    try:
        response = requests.get(WEBTIC_API_BASE_URL, params=params, headers=headers, timeout=20)
        response.raise_for_status()
        payload = response.json()
    except requests.RequestException as e:
        print(f"Errore nel caricare la programmazione Webtic Il Piccolo: {e}")
        return []
    except ValueError:
        print("Risposta JSON non valida da Webtic Il Piccolo")
        return []

    events = payload.get("DS", {}).get("Scheduling", {}).get("Events", [])
    if not isinstance(events, list):
        return []

    allowed = set(allowed_dates)
    by_title: Dict[str, Dict[str, Any]] = {}

    for event in events:
        raw_title = event.get("Title", "")
        title, is_vo = clean_webtic_title(raw_title)
        if not title:
            continue

        if title not in by_title:
            by_title[title] = {
                "titolo": title,
                "orari": set(),
                "sala": None,
                "programmazione": defaultdict(set),
                "programmazione_vo": defaultdict(set),
                "programmazione_non_vo": defaultdict(set),
                "source": ["webtic"],
                "lingua_originale": False,
                "lingue_disponibili": set(),
            }

        if is_vo:
            by_title[title]["lingua_originale"] = True
            by_title[title]["lingue_disponibili"].add("OV")
        else:
            by_title[title]["lingue_disponibili"].add("ITA")

        for day_block in event.get("Days", []):
            for perf in day_block.get("Performances", []):
                start_time = perf.get("StartTime")
                if not start_time:
                    continue
                try:
                    dt_obj = datetime.fromisoformat(start_time)
                except ValueError:
                    continue
                day_iso = dt_obj.date().isoformat()
                if day_iso not in allowed:
                    continue
                hhmm = dt_obj.strftime("%H:%M")
                by_title[title]["orari"].add(hhmm.replace(":", "."))
                by_title[title]["programmazione"][day_iso].add(hhmm)
                target = "programmazione_vo" if is_vo else "programmazione_non_vo"
                by_title[title][target][day_iso].add(hhmm)

    _merge_truncated_vo_titles(by_title)

    films: List[Dict[str, Any]] = []
    for title in sorted(by_title):
        data = by_title[title]

        def build_prog(field: str) -> List[Dict[str, Any]]:
            out = []
            for date_str in sorted(data[field]):
                out.append({
                    "data": date_str,
                    "giorno": "",
                    "orari": sorted(data[field][date_str]),
                })
            return out

        # Teniamo solo film con almeno una proiezione nella finestra.
        if not data["programmazione"]:
            continue

        films.append({
            "titolo": title,
            "orari": sorted(data["orari"]),
            "sala": None,
            "programmazione": build_prog("programmazione"),
            "programmazione_vo": build_prog("programmazione_vo"),
            "programmazione_non_vo": build_prog("programmazione_non_vo"),
            "source": data["source"],
            "lingua_originale": data["lingua_originale"],
            "lingue_disponibili": sorted(data["lingue_disponibili"]),
        })

    return films


def fetch_uci_programming_for_date(day_iso: str) -> List[Dict[str, Any]]:
    """Recupera la programmazione UCI del giorno dal backend ufficiale."""
    url = f"{UCI_API_BASE_URL}/theatres/{UCI_THEATRE_SLUG}/programming/{day_iso}"
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Referer": "https://ucicinemas.it",
        "User-Agent": "Mozilla/5.0",
    }
    try:
        response = requests.get(url, headers=headers, timeout=15)
        response.raise_for_status()
        payload = response.json()
        return payload.get("data", []) if isinstance(payload, dict) else []
    except requests.RequestException as e:
        print(f"Errore nel caricare la programmazione UCI ({day_iso}): {e}")
        return []
    except ValueError:
        print(f"Risposta JSON non valida da UCI per {day_iso}")
        return []


def scrape_uci_official_window(allowed_dates: List[str]) -> List[Dict[str, Any]]:
    """
    Scrape della programmazione UCI ufficiale nella finestra data.
    Restituisce una lista film nello stesso formato usato dal progetto.
    """
    by_title: Dict[str, Dict[str, Any]] = {}

    for day_iso in allowed_dates:
        day_films = fetch_uci_programming_for_date(day_iso)
        for film in day_films:
            title = film.get("title")
            if not title:
                continue

            if title not in by_title:
                by_title[title] = {
                    "titolo": title,
                    "orari": [],
                    "sala": None,
                    "programmazione": defaultdict(set),
                    "programmazione_vo": defaultdict(set),
                    "programmazione_non_vo": defaultdict(set),
                    "source": ["uci_official"],
                    "lingua_originale": False,
                    "lingue_disponibili": set(),
                }

            screens = film.get("screens", [])
            for screen_group in screens:
                if not isinstance(screen_group, dict):
                    continue
                for variants in screen_group.values():
                    if not isinstance(variants, list):
                        continue
                    for variant in variants:
                        language = (variant.get("language") or {}).get("name")
                        lang_slug = ((variant.get("language") or {}).get("slug") or "").upper()
                        subtitles_name = (variant.get("subtitles") or {}).get("name")
                        is_vo_variant = lang_slug in {"EN", "ENG"} or (
                            language and language.upper() in {"EN", "ENG", "ENGLISH"}
                        )
                        if language:
                            by_title[title]["lingue_disponibili"].add(language)
                        if subtitles_name:
                            by_title[title]["lingue_disponibili"].add(f"sottotitoli {subtitles_name}")
                        # Consideriamo VO quando la traccia audio non e' italiana
                        if is_vo_variant:
                            by_title[title]["lingua_originale"] = True

                        performances = variant.get("performances", [])
                        for perf in performances:
                            perf_day = perf.get("day")
                            perf_time = perf.get("actual_start_at")
                            if not perf_day or not perf_time or perf_day not in allowed_dates:
                                continue
                            by_title[title]["programmazione"][perf_day].add(perf_time)
                            target_key = "programmazione_vo" if is_vo_variant else "programmazione_non_vo"
                            by_title[title][target_key][perf_day].add(perf_time)

    films = []
    for title in sorted(by_title):
        schedule_map = by_title[title]["programmazione"]
        schedule_vo_map = by_title[title]["programmazione_vo"]
        schedule_non_vo_map = by_title[title]["programmazione_non_vo"]
        programmazione = []
        programmazione_vo = []
        programmazione_non_vo = []
        all_times = set()
        for date_str in sorted(schedule_map):
            times = sorted(schedule_map[date_str])
            all_times.update(t.replace(":", ".") for t in times)
            programmazione.append({
                "data": date_str,
                "giorno": "",
                "orari": times,
            })
        for date_str in sorted(schedule_vo_map):
            programmazione_vo.append({
                "data": date_str,
                "giorno": "",
                "orari": sorted(schedule_vo_map[date_str]),
            })
        for date_str in sorted(schedule_non_vo_map):
            programmazione_non_vo.append({
                "data": date_str,
                "giorno": "",
                "orari": sorted(schedule_non_vo_map[date_str]),
            })

        films.append({
            "titolo": title,
            "orari": sorted(all_times),
            "sala": None,
            "programmazione": programmazione,
            "programmazione_vo": programmazione_vo,
            "programmazione_non_vo": programmazione_non_vo,
            "source": ["uci_official"],
            "lingua_originale": by_title[title].get("lingua_originale", False),
            "lingue_disponibili": sorted(by_title[title].get("lingue_disponibili", set())),
        })

    return films


def merge_film_entries(base: Dict[str, Any], extra: Dict[str, Any]) -> Dict[str, Any]:
    """Unisce due record film (ComingSoon + UCI) senza duplicati."""
    merged = {
        "titolo": base.get("titolo") or extra.get("titolo"),
        "orari": sorted(set((base.get("orari") or []) + (extra.get("orari") or []))),
        "sala": base.get("sala") or extra.get("sala"),
        "programmazione": [],
    }

    base_vo = base.get("lingua_originale")
    extra_vo = extra.get("lingua_originale")
    if base_vo is True or extra_vo is True:
        merged["lingua_originale"] = True
    elif base_vo is False and extra_vo is False:
        merged["lingua_originale"] = False
    else:
        # Nessuna fonte certa: lasciamo sconosciuto
        merged["lingua_originale"] = None

    lingue = sorted(set((base.get("lingue_disponibili") or []) + (extra.get("lingue_disponibili") or [])))
    if lingue:
        merged["lingue_disponibili"] = lingue

    source = []
    for s in (base.get("source") or []) + (extra.get("source") or []):
        if s not in source:
            source.append(s)
    if source:
        merged["source"] = source

    prog_map: Dict[str, set] = defaultdict(set)
    day_map: Dict[str, str] = {}
    for item in (base.get("programmazione") or []) + (extra.get("programmazione") or []):
        date_str = item.get("data")
        if not date_str:
            continue
        for time in item.get("orari", []):
            prog_map[date_str].add(time)
        if item.get("giorno"):
            day_map[date_str] = item.get("giorno")

    for date_str in sorted(prog_map):
        merged["programmazione"].append({
            "data": date_str,
            "giorno": day_map.get(date_str, ""),
            "orari": sorted(prog_map[date_str]),
        })

    def merge_programmazione_field(field_name: str) -> None:
        f_map: Dict[str, set] = defaultdict(set)
        for item in (base.get(field_name) or []) + (extra.get(field_name) or []):
            date_str = item.get("data")
            if not date_str:
                continue
            for time in item.get("orari", []):
                f_map[date_str].add(time)
        if f_map:
            merged[field_name] = [
                {"data": date_str, "giorno": "", "orari": sorted(f_map[date_str])}
                for date_str in sorted(f_map)
            ]

    merge_programmazione_field("programmazione_vo")
    merge_programmazione_field("programmazione_non_vo")

    for field in ("voto_comingsoon", "voto_tmdb", "imdb", "imdb_url", "tmdb", "poster_url"):
        if base.get(field) is not None:
            merged[field] = base.get(field)
        elif extra.get(field) is not None:
            merged[field] = extra.get(field)

    return merged


def merge_red_carpet_with_uci(comingsoon_films: List[Dict[str, Any]], uci_films: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Fonde i film del Red Carpet da ComingSoon e sito ufficiale UCI."""
    merged_by_norm: Dict[str, Dict[str, Any]] = {}

    for film in comingsoon_films:
        film_copy = dict(film)
        film_copy["source"] = ["comingsoon"]
        if "lingua_originale" not in film_copy:
            film_copy["lingua_originale"] = None
        norm = normalize_title(film_copy.get("titolo", ""))
        if not norm:
            continue
        merged_by_norm[norm] = film_copy

    for film in uci_films:
        norm = normalize_title(film.get("titolo", ""))
        if not norm:
            continue
        if norm in merged_by_norm:
            merged_by_norm[norm] = merge_film_entries(merged_by_norm[norm], film)
        else:
            merged_by_norm[norm] = film

    merged_list = list(merged_by_norm.values())
    merged_list.sort(key=lambda x: x.get("titolo", ""))
    return merged_list


def apply_report_window(cinema_data: Dict[str, Any], allowed_dates: List[str]) -> Dict[str, Any]:
    """Applica il filtro della finestra report su un cinema."""
    filtered_films = []
    for film in cinema_data.get("film", []):
        film_copy = dict(film)
        film_copy["programmazione"] = filter_programmazione_by_dates(
            film_copy.get("programmazione", []),
            allowed_dates,
        )
        if "programmazione_vo" in film_copy:
            film_copy["programmazione_vo"] = filter_programmazione_by_dates(
                film_copy.get("programmazione_vo", []),
                allowed_dates,
            )
        if "programmazione_non_vo" in film_copy:
            film_copy["programmazione_non_vo"] = filter_programmazione_by_dates(
                film_copy.get("programmazione_non_vo", []),
                allowed_dates,
            )
        if "lingua_originale" not in film_copy:
            film_copy["lingua_originale"] = None
        filtered_films.append(film_copy)
    cinema_data["film"] = filtered_films
    return cinema_data

def extract_dates_and_times_from_ticket_page(soup: BeautifulSoup) -> List[Dict[str, Any]]:
    """
    Estrae date e orari dalla pagina dettagliata del ticket.
    
    La struttura è: ogni giorno è in un <div class="media mbm"> con:
    - <div class="media-left"> contiene: weekday, day, month
    - <div class="media-body"> contiene: pulsanti <button class="btn-fab c"> con gli orari
    
    Args:
        soup: BeautifulSoup object della pagina del ticket
        
    Returns:
        Lista di dizionari con data e orari per quella data (senza duplicati)
    """
    dates_times = []
    
    if soup is None:
        return dates_times
    
    # Cerca tutti i div con classe "media mbm" che rappresentano un giorno
    media_elements = soup.find_all('div', class_=re.compile(r'media.*mbm', re.I))
    
    # Converti mese in numero
    month_map = {
        'GEN': '01', 'FEB': '02', 'MAR': '03', 'APR': '04',
        'MAG': '05', 'GIU': '06', 'LUG': '07', 'AGO': '08',
        'SET': '09', 'OTT': '10', 'NOV': '11', 'DIC': '12'
    }
    
    # Usa un dict per raggruppare per data (evita duplicati)
    dates_dict = {}
    
    for media_elem in media_elements:
        # Estrai la data da media-left
        media_left = media_elem.find('div', class_='media-left')
        if not media_left:
            continue
        
        weekday_elem = media_left.find('span', class_='weekday')
        day_elem = media_left.find('span', class_='day')
        month_elem = media_left.find('span', class_='month')
        
        if not (weekday_elem and day_elem and month_elem):
            continue
        
        day_name = weekday_elem.get_text(strip=True)
        day_num = day_elem.get_text(strip=True)
        month = month_elem.get_text(strip=True)
        
        # Converti mese
        month_num = month_map.get(month.upper(), '01')
        
        # Costruisci la data (anno corrente)
        current_year = datetime.now().year
        now = datetime.now()
        # Se il mese è passato rispetto ad oggi, probabilmente è dell'anno prossimo
        if int(month_num) < now.month:
            current_year += 1
        elif int(month_num) == now.month and int(day_num) < now.day:
            current_year += 1
        
        date_str = f"{current_year}-{month_num}-{day_num.zfill(2)}"
        
        # Estrai gli orari da media-body
        media_body = media_elem.find('div', class_='media-body')
        times = []
        
        if media_body:
            # Cerca tutti i pulsanti con orari
            time_buttons = media_body.find_all('button', class_=re.compile(r'btn-fab', re.I))
            for btn in time_buttons:
                btn_text = btn.get_text(strip=True)
                # Estrai orari nel formato HH:MM
                if re.match(r'\d{1,2}:\d{2}', btn_text):
                    try:
                        h, m = map(int, btn_text.split(':'))
                        if 0 <= h < 24 and 0 <= m < 60:
                            times.append(btn_text)
                    except:
                        continue
        
        # Raggruppa per data (unisce orari se stessa data appare più volte)
        if date_str in dates_dict:
            # Unisci gli orari, rimuovi duplicati
            dates_dict[date_str]['orari'].extend(times)
            dates_dict[date_str]['orari'] = sorted(list(set(dates_dict[date_str]['orari'])))
        else:
            dates_dict[date_str] = {
                "data": date_str,
                "giorno": day_name,
                "orari": sorted(list(set(times))) if times else []
            }
    
    # Converti dict in lista, filtra solo quelli con orari
    dates_times = [dt for dt in dates_dict.values() if dt['orari']]
    
    # Ordina per data
    dates_times.sort(key=lambda x: x['data'])
    
    return dates_times

def extract_times_from_text(text: str) -> List[str]:
    """
    Estrae gli orari di proiezione da una stringa.
    
    Esempi di formato:
    - "17.30 / 7,00€ - 19.35 / 7,00€"
    - "Sala 1 | Posti 447  17.30 / 7,00€ - 19.35 / 7,00€"
    
    Args:
        text: Testo contenente gli orari
        
    Returns:
        Lista di orari nel formato HH.MM
    """
    # Pattern per trovare orari nel formato HH.MM o HH:MM
    time_pattern = r'\b(\d{1,2}[.:]\d{2})\b'
    matches = re.findall(time_pattern, text)
    
    # Pulisci gli orari e normalizza il formato
    cleaned_times = []
    for time in matches:
        # Normalizza i due punti in punto
        time_normalized = time.replace(':', '.')
        
        # Converti in numero per validare
        try:
            time_float = float(time_normalized.replace(',', '.'))
        except ValueError:
            continue
        
        # Filtra i prezzi (solitamente < 20 euro, quindi numeri piccoli con virgola)
        # Gli orari sono sempre >= 0 e < 24 (formato 0.00 - 23.59)
        if 0 <= time_float < 24:
            # Se ha una virgola ma è < 25, potrebbe essere un prezzo in formato europeo
            if ',' in time and time_float < 10:
                # Probabilmente è un prezzo, salta
                continue
            cleaned_times.append(time_normalized.replace(',', '.'))
        # Se è >= 24, potrebbe essere un anno o altro, salta
    
    return cleaned_times

def extract_comingsoon_rating(section) -> Optional[float]:
    """Estrae il voto ComingSoon (0-5, anche .5) dalle icone stella nella card film."""
    if section is None:
        return None
    score = 0.0
    found = False
    for icon in section.find_all("i", class_=True):
        classes = " ".join(icon.get("class", []))
        if re.search(r"\bstar-empty\b", classes):
            continue
        found = True
        if re.search(r"\bstar-half", classes):
            score += 0.5
        elif re.search(r"\bstar\b", classes):
            score += 1.0
    return score if found else None


def rating_to_stars(rating: float, max_stars: int = 5) -> str:
    """Converte un voto su 5 in stringa di stelline (★, ½, ☆)."""
    rating = max(0.0, min(float(max_stars), float(rating)))
    rounded = round(rating * 2) / 2
    full = int(rounded)
    half = rounded - full >= 0.5
    empty = max_stars - full - (1 if half else 0)
    return "★" * full + ("½" if half else "") + "☆" * empty


def format_rating_stars(
    voto_comingsoon: Optional[float] = None,
    voto_tmdb: Optional[float] = None,
) -> str:
    """Formatta stelline CS (0-5) e TMDB (0-10)."""
    parts: List[str] = []
    if voto_comingsoon is not None:
        parts.append(rating_to_stars(voto_comingsoon))
    if voto_tmdb is not None:
        parts.append(rating_to_stars(voto_tmdb / 2.0))
    return " ".join(parts)


def extract_film_data(soup: BeautifulSoup, cinema_name: str) -> List[Dict[str, Any]]:
    """
    Estrae i dati dei film dalla pagina HTML.
    
    Args:
        soup: BeautifulSoup object della pagina
        cinema_name: Nome del cinema
        
    Returns:
        Lista di dizionari con i dati dei film
    """
    films = []
    
    if soup is None:
        return films
    
    # Cerca tutte le sezioni film usando la classe specifica identificata
    # Ogni film è in un div con classe "header-scheda streaming min no-bg container-fluid pbl"
    film_sections = soup.find_all('div', class_=re.compile(r'header-scheda.*streaming', re.I))
    
    # Se non trova con quella classe, prova a cercare in modo diverso
    if not film_sections:
        # Cerca la sezione "Film in programmazione" e poi tutti i div seguenti
        film_heading = soup.find('h2', string=re.compile(r'Film in programmazione', re.I))
        if film_heading:
            # Trova il section parent
            section = film_heading.find_parent('section')
            if section:
                film_sections = section.find_all('div', class_=re.compile(r'header-scheda', re.I))
    
    # Processa ogni sezione film trovata
    for section in film_sections:
        # Estrai il titolo del film - è in un <a> con classe "tit_olo h1"
        title_elem = section.find('a', class_=re.compile(r'tit_olo', re.I))
        
        if not title_elem:
            continue
        
        title = title_elem.get_text(strip=True)
        
        if not title:
            continue
        
        # Estrai gli orari e la sala
        # Gli orari sono in un div con classe "cs-btn col primary ico sala"
        schedule_elem = section.find('div', class_=re.compile(r'cs-btn.*sala', re.I))
        
        times = []
        sala_info = None
        
        if schedule_elem:
            # Estrai la sala (prima dello span con clock)
            sala_span = schedule_elem.find('span', string=re.compile(r'Sala', re.I))
            if sala_span:
                sala_text = sala_span.get_text(strip=True)
                # Estrai "Sala X | Posti Y" o solo "Sala X"
                sala_match = re.search(r'Sala\s+(\d+)[^|]*', sala_text)
                if sala_match:
                    sala_info = f"Sala {sala_match.group(1)}"
            
            # Estrai gli orari (dallo span con icona clock o qualsiasi span con orari)
            spans = schedule_elem.find_all('span')
            schedule_text = ""
            
            # Cerca lo span con gli orari (di solito il secondo span o quello con icona clock)
            for span in spans:
                span_text = span.get_text(strip=True)
                # Se contiene pattern di orari, è quello che cerchiamo
                if re.search(r'\d{1,2}[.:]\d{2}', span_text):
                    schedule_text = span_text
                    break
            
            # Se non trova in uno span specifico, prendi tutto il testo del div
            if not schedule_text:
                schedule_text = schedule_elem.get_text(strip=True)
            
            if schedule_text:
                times = extract_times_from_text(schedule_text)
        
        # Se non ha trovato orari, prova a cercare in tutto il testo della sezione
        if not times:
            all_text = section.get_text()
            times = extract_times_from_text(all_text)
            # Cerca anche la sala nel testo completo
            sala_match = re.search(r'Sala\s+(\d+)', all_text)
            if sala_match:
                sala_info = f"Sala {sala_match.group(1)}"
        
        # Cerca il link "Acquista biglietto e vedi tutte le date"
        ticket_link = None
        # Prova prima con una ricerca per href che contiene "ticket"
        ticket_elem = section.find('a', href=re.compile(r'ticket', re.I))
        if not ticket_elem:
            # Prova a cercare per testo (potrebbe essere su più righe)
            ticket_elem = section.find('a', string=re.compile(r'Acquista.*biglietto', re.I))
        
        if ticket_elem:
            ticket_href = ticket_elem.get('href', '')
            if ticket_href:
                # Costruisci l'URL completo se è relativo
                if ticket_href.startswith('/'):
                    ticket_link = f"https://www.comingsoon.it{ticket_href}"
                elif ticket_href.startswith('http'):
                    ticket_link = ticket_href
                else:
                    ticket_link = f"https://www.comingsoon.it{ticket_href}"
        
        # Se c'è il link, scrapa la pagina dettagliata per date e orari
        programmazione = []
        if ticket_link:
            print(f"  Scraping pagina dettagliata per '{title}'...")
            ticket_soup = get_page(ticket_link)
            if ticket_soup:
                programmazione = extract_dates_and_times_from_ticket_page(ticket_soup)
        
        # Crea struttura dati per il film
        if title:  # Aggiungi anche se non ci sono orari (potrebbe essere programmazione futura)
            film_data = {
                "titolo": title,
                "orari": times if times else [],  # Orari dalla pagina principale (per retrocompatibilità)
                "sala": sala_info,
                "programmazione": programmazione if programmazione else []  # Date e orari dettagliati
            }
            cs_rating = extract_comingsoon_rating(section)
            if cs_rating is not None:
                film_data["voto_comingsoon"] = cs_rating
            films.append(film_data)
    
    return films

def scrape_cinema(url: str, cinema_name: str) -> Dict[str, Any]:
    """
    Scrape i dati di un singolo cinema.
    
    Args:
        url: URL della pagina del cinema
        cinema_name: Nome del cinema
        
    Returns:
        Dizionario con i dati del cinema
    """
    print(f"Scraping {cinema_name}...")

    if cinema_name == "Il Piccolo":
        allowed_dates = report_window_dates(REPORT_WINDOW_DAYS)
        webtic_films = scrape_il_piccolo_webtic(allowed_dates)
        if webtic_films:
            print(f"  Webtic: trovati {len(webtic_films)} film per Il Piccolo")
            return {
                "cinema": cinema_name,
                "url": f"https://www.webtic.it/app/shop?action=loadLocal&localId={WEBTIC_IL_PICCOLO_LOCAL_ID}",
                "film": webtic_films,
            }
        print("  Webtic non disponibile, fallback a ComingSoon")

    if cinema_name == "Red Carpet Cinema":
        allowed_dates = report_window_dates(REPORT_WINDOW_DAYS)
        webtic_films = scrape_il_piccolo_webtic(allowed_dates, local_id=WEBTIC_RED_CARPET_LOCAL_ID)
        if webtic_films:
            print(f"  Webtic: trovati {len(webtic_films)} film per Red Carpet")
            return {
                "cinema": cinema_name,
                "url": RED_CARPET_OFFICIAL_URL,
                "film": webtic_films,
            }
        print("  Webtic Red Carpet non disponibile, fallback a ComingSoon")

    if cinema_name == "Cinema Comunale Guerrieri":
        from guerrieri import (
            GUERRIERI_OFFICIAL_URL,
            WEBTIC_GUERRIERI_LOCAL_ID,
            scrape_guerrieri_official,
        )

        allowed_dates = report_window_dates(REPORT_WINDOW_DAYS)
        webtic_films = scrape_il_piccolo_webtic(allowed_dates, local_id=WEBTIC_GUERRIERI_LOCAL_ID)
        official_films = scrape_guerrieri_official(allowed_dates, webtic_films=webtic_films)
        if official_films:
            print(f"  Sito ufficiale Guerrieri: {len(official_films)} film")
            return {
                "cinema": cinema_name,
                "url": GUERRIERI_OFFICIAL_URL,
                "film": official_films,
            }
        # Il sito ufficiale a volte e' vuoto ("Nessun evento trovato") mentre la
        # biglietteria Webtic ha gia' gli spettacoli: meglio quelli che niente.
        if webtic_films:
            print(f"  Sito ufficiale Guerrieri vuoto, uso Webtic: {len(webtic_films)} film")
            return {
                "cinema": cinema_name,
                "url": GUERRIERI_OFFICIAL_URL,
                "film": webtic_films,
            }
        print("  Sito ufficiale Guerrieri non disponibile, fallback a ComingSoon")

    soup = get_page(url)
    
    films = extract_film_data(soup, cinema_name)
    
    return {
        "cinema": cinema_name,
        "url": url,
        "film": films
    }

def canonical_title(raw_title: str) -> str:
    """Normalizza il titolo per deduplicare varianti tipo 'C.A.'."""
    if not raw_title:
        return ""
    t = raw_title.strip()
    t = re.sub(r"\s*[\-–—]?\s*C\.?\s*A\.?\s*$", "", t, flags=re.I)
    t = re.sub(r"\s*\(?(contenuto alternativo)\)?\s*$", "", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def film_merge_key(title: str, imdb_url: str = "") -> str:
    """Chiave stabile per unire varianti titolo (&/and, maiuscole) e duplicati UCI."""
    if imdb_url:
        match = re.search(r"tt\d+", imdb_url)
        if match:
            return match.group(0)
    t = canonical_title(title)
    t = t.replace("&", " and ")
    t = re.sub(r"[^\w\s]", " ", t, flags=re.UNICODE)
    return re.sub(r"\s+", " ", t).casefold().strip()


def short_imdb_url(url: str) -> str:
    match = re.search(r"(tt\d+)", url)
    return f"imdb.com/title/{match.group(1)}" if match else url


def group_consecutive_dates(date_times: Dict[str, set]) -> List[tuple]:
    """Raggruppa giorni consecutivi con gli stessi orari (es. 21-27 mag)."""
    if not date_times:
        return []
    dates = sorted(date_times.keys())
    groups: List[tuple] = []
    start = dates[0]
    end = dates[0]
    current_times = sorted(date_times[start])

    for date in dates[1:]:
        times = sorted(date_times[date])
        prev = datetime.strptime(end, "%Y-%m-%d")
        nxt = datetime.strptime(date, "%Y-%m-%d")
        if (nxt - prev).days == 1 and times == current_times:
            end = date
            continue
        groups.append((start, end, current_times))
        start = end = date
        current_times = times

    groups.append((start, end, current_times))
    return groups


def _build_telegram_message(data: Dict[str, Any], level: int = 0) -> str:
    """
    Un solo messaggio compatto. level 0..4 = compressione progressiva se > 4096 caratteri.
    """
    from collections import defaultdict
    from datetime import datetime as dt_class

    cinema_labels = {
        "Cinema Comunale Guerrieri": "Guerrieri",
        "Il Piccolo": "Piccolo",
        "Red Carpet Cinema": "Red Carpet",
        "UCI Cinemas Red Carpet": "Red Carpet",
    }
    cinema_display = {
        "Guerrieri": "Cinema Comunale Guerrieri",
        "Piccolo": "Cinema Piccolo",
        "Red Carpet": "Red Carpet",
    }

    mesi_italiano = {
        "01": "gen", "02": "feb", "03": "mar", "04": "apr",
        "05": "mag", "06": "giu", "07": "lug", "08": "ago",
        "09": "set", "10": "ott", "11": "nov", "12": "dic",
    }

    def format_date(date_str: str) -> str:
        _, mese, giorno = date_str.split("-")
        return f"{int(giorno)} {mesi_italiano.get(mese, mese)}"

    def format_range(start_date: str, end_date: str) -> str:
        if start_date == end_date:
            return format_date(start_date)
        _, a_m, a_d = start_date.split("-")
        _, b_m, b_d = end_date.split("-")
        if a_m == b_m:
            return f"{int(a_d)}-{int(b_d)} {mesi_italiano.get(a_m, a_m)}"
        return f"{format_date(start_date)}→{format_date(end_date)}"

    include_imdb = level < 2
    include_ratings = level < 3
    group_dates = level < 4
    compact_min = 4 if level <= 2 else 2
    ultra = level >= 4

    if level < 3:
        lines = ["🎬 MATERA - PROIEZIONI DEI PROSSIMI 7 GIORNI\n\n"]
        if include_ratings:
            has_cs = any(
                film.get("voto_comingsoon") is not None
                for cinema in data.get("cinema", [])
                for film in cinema.get("film", [])
            )
            has_tmdb = any(
                film.get("voto_tmdb") is not None
                for cinema in data.get("cinema", [])
                for film in cinema.get("film", [])
            )
            if has_cs and has_tmdb:
                lines.append("(1ª fila stelline = ComingSoon, 2ª = TMDB)\n\n")
            elif has_tmdb:
                lines.append("(stelline = voto TMDB)\n\n")
            elif has_cs:
                lines.append("(stelline = voto ComingSoon)\n\n")
    else:
        lines = ["🎬 MATERA\n\n"]

    films_all = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
    films_vo = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
    films_non_vo = defaultdict(lambda: defaultdict(lambda: defaultdict(set)))
    film_meta: Dict[str, Dict[str, str]] = {}
    display_titles: Dict[str, str] = {}
    vo_keys = set()

    def pick_display(key: str, candidate: str) -> None:
        candidate = canonical_title(candidate)
        if not candidate:
            return
        prev = display_titles.get(key)
        if not prev:
            display_titles[key] = candidate
            return
        if len(candidate) < len(prev) or ("&" in candidate and " and " in prev.lower()):
            display_titles[key] = candidate

    for cinema in data.get("cinema", []):
        cinema_name = cinema.get("cinema", "")
        cinema_short = cinema_labels.get(cinema_name, cinema_name)
        for film in cinema.get("film", []):
            raw_title = film.get("titolo")
            if not raw_title:
                continue
            imdb_id = film.get("imdb")
            imdb_url = film.get("imdb_url") or (
                f"https://www.imdb.com/title/{imdb_id}/" if imdb_id else ""
            )
            key = film_merge_key(raw_title, imdb_url)
            if not key:
                continue
            pick_display(key, raw_title)
            if imdb_url:
                film_meta.setdefault(key, {})["imdb_url"] = imdb_url
            meta = film_meta.setdefault(key, {})
            cs = film.get("voto_comingsoon")
            if cs is not None:
                meta["voto_comingsoon"] = cs
            tmdb_v = film.get("voto_tmdb")
            if tmdb_v is not None:
                meta["voto_tmdb"] = tmdb_v
            def add_times(target, prog_list):
                for prog in prog_list:
                    date = prog.get("data")
                    for time in prog.get("orari", []):
                        if date and time:
                            target[key][cinema_short][date].add(time.replace(".", ":"))

            add_times(films_all, film.get("programmazione", []))
            add_times(films_vo, film.get("programmazione_vo", []))
            add_times(films_non_vo, film.get("programmazione_non_vo", []))

            # In sezione VO solo se c'è almeno uno spettacolo VO nella finestra.
            if film.get("lingua_originale") is True:
                if "programmazione_vo" not in film and "programmazione_non_vo" not in film:
                    add_times(films_vo, film.get("programmazione", []))
                    vo_keys.add(key)
                elif film.get("programmazione_vo"):
                    vo_keys.add(key)

    def format_times(times: List[str]) -> str:
        if len(times) >= compact_min:
            if level >= 3:
                return f"{len(times)} spett. {times[0]}-{times[-1]}"
            return f"{len(times)} spett. {times[0]}-{times[-1]}"
        if len(times) == 1:
            return times[0]
        if len(times) == 2:
            return f"{times[0]} {times[1]}"
        return "-".join(times)

    def schedule_lines(cinema_map) -> List[str]:
        out: List[str] = []
        for cinema_short in sorted(cinema_map):
            date_map = cinema_map[cinema_short]
            if not date_map:
                continue
            out.append(f"🎪 {cinema_display.get(cinema_short, cinema_short)}\n")
            if group_dates and not ultra:
                for start, end, times in group_consecutive_dates(date_map):
                    label = format_range(start, end)
                    out.append(f" {label} {format_times(times)}\n")
            elif ultra:
                parts = []
                for start, end, times in group_consecutive_dates(date_map):
                    parts.append(f"{format_range(start, end)} {format_times(times)}")
                out.append(f" {'; '.join(parts)}\n")
            else:
                for date in sorted(date_map):
                    times = sorted(date_map[date])
                    out.append(f" {format_date(date)} {format_times(times)}\n")
        return out

    def build_block(key: str, mark_vo: bool) -> str:
        display = display_titles.get(key, key)
        prefix = "📽️🌐 " if mark_vo else "📽️ "
        meta = film_meta.get(key, {})
        imdb_url = meta.get("imdb_url", "")
        ratings = ""
        if include_ratings:
            ratings = format_rating_stars(
                meta.get("voto_comingsoon"),
                meta.get("voto_tmdb"),
            )
            if ratings:
                ratings = f"{ratings} "
        if include_imdb and imdb_url:
            head = f"{prefix}{ratings}{display} {short_imdb_url(imdb_url)}\n"
        else:
            head = f"{prefix}{ratings}{display}\n"

        if mark_vo:
            cinema_map = films_vo[key]
        elif key in vo_keys:
            cinema_map = films_non_vo[key]
        else:
            cinema_map = films_all[key]

        sched = schedule_lines(cinema_map)
        if not sched:
            return head + " —\n"
        return head + "".join(sched) + "\n"

    vo_list = sorted(vo_keys)
    altri_keys = sorted(set(films_all.keys()) - vo_keys)
    for key in vo_list:
        if films_non_vo.get(key):
            altri_keys.append(key)
    altri_keys = sorted(set(altri_keys))

    if vo_list:
        if level < 3:
            lines.append("🌐 PROIEZIONI IN VERSIONE ORIGINALE:\n")
        else:
            lines.append("🌐\n")
        for key in vo_list:
            lines.append(build_block(key, mark_vo=True))

    if altri_keys:
        if level < 3:
            lines.append("🎞️ PROIEZIONI IN ITALIANO:\n")
        else:
            lines.append("🎞️\n")
        for key in altri_keys:
            lines.append(build_block(key, mark_vo=False))

    timestamp = data.get("timestamp")
    if timestamp:
        try:
            dt_obj = dt_class.fromisoformat(timestamp.replace("Z", "+00:00"))
            if level >= 3:
                lines.append(f"\nAgg. {dt_obj.strftime('%d/%m %H:%M')}")
            else:
                lines.append(f"\nAggiornato {dt_obj.strftime('%d/%m/%Y %H:%M')}")
        except Exception:
            pass

    return "".join(lines).rstrip() + "\n"


def format_telegram_message(data: Dict[str, Any]) -> str:
    """Un messaggio unico, compresso fino a max 4096 caratteri (Telegram / copia WhatsApp)."""
    for level in range(5):
        msg = _build_telegram_message(data, level=level)
        if len(msg) <= TELEGRAM_MAX_MESSAGE_LENGTH:
            return msg
    msg = _build_telegram_message(data, level=4)
    if len(msg) > TELEGRAM_MAX_MESSAGE_LENGTH:
        return msg[: TELEGRAM_MAX_MESSAGE_LENGTH - 1] + "…"
    return msg


def format_telegram_messages(data: Dict[str, Any]) -> List[str]:
    """Restituisce sempre un singolo messaggio in lista (compatibilità API)."""
    return [format_telegram_message(data)]

def main():
    """
    Funzione principale che esegue lo scraping di tutti i cinema.
    """
    print("Inizio scraping dei cinema di Matera...")
    
    allowed_dates = report_window_dates(REPORT_WINDOW_DAYS)

    all_data = {
        "timestamp": datetime.now().isoformat(),
        "report_window": {
            "days": REPORT_WINDOW_DAYS,
            "from": allowed_dates[0],
            "to": allowed_dates[-1]
        },
        "cinema": []
    }
    
    for cinema_name, url in CINEMA_URLS.items():
        cinema_data = scrape_cinema(url, cinema_name)
        cinema_data = apply_report_window(cinema_data, allowed_dates)


        all_data["cinema"].append(cinema_data)
        print(f"Trovati {len(cinema_data['film'])} film per {cinema_name}")

    try:
        from tmdb_enrich import enrich_films_from_tmdb
        enrich_films_from_tmdb(all_data["cinema"])
        print("Matching TMDB (id, IMDb, locandine, voti) aggiunto.")
    except Exception as exc:
        msg = str(exc)
        if "TMDB_API_KEY" in msg or "TMDB_ACCESS_TOKEN" in msg:
            print("TMDB_ACCESS_TOKEN / TMDB_API_KEY non impostata: niente id IMDb né locandine.")
        else:
            raise
    
    # Salva i dati in JSON
    output_file = "programmazione_cinema_matera.json"
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(all_data, f, ensure_ascii=False, indent=2)
    
    print(f"\nDati salvati in {output_file}")
    print(f"Totale cinema: {len(all_data['cinema'])}")
    print(f"Totale film: {sum(len(c['film']) for c in all_data['cinema'])}")
    
    telegram_msg = format_telegram_message(all_data)
    telegram_file = "messaggio_telegram.txt"
    with open(telegram_file, "w", encoding="utf-8") as f:
        f.write(telegram_msg)

    print(f"\nMessaggio salvato in {telegram_file} ({len(telegram_msg)} caratteri)")
    print("\n" + "=" * 50)
    print(telegram_msg)
    print("=" * 50)

if __name__ == "__main__":
    main()

