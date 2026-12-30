import sys
import requests
from bs4 import BeautifulSoup
import json
import os
import re
from dotenv import load_dotenv
from telegram import Bot

# Carica le variabili dal file .env
load_dotenv()

# Configurazione - URL della nuova fonte: Concorsando.it
BASE_URL = "https://www.concorsando.it"
URL = f"{BASE_URL}/blog/concorsi-per-laureati-in-informatica/"
DATA_FILE = "concorsi_visti.json"
MAX_VISTI = 100
TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# File per il conteggio dei fallimenti consecutivi
FAILURE_COUNTER_FILE = "failures_counter.json"
MAX_CONSECUTIVE_FAILURES = 3


def normalize_url(url):
    """Rende gli URL comparabili rimuovendo slash finali e convertendo a minuscolo."""
    return url.rstrip('/').lower()


# ------------------------------------------------------------------
# Contatore dei fallimenti consecutivi
# ------------------------------------------------------------------
def load_failures_counter():
    """Carica il contatore dei fallimenti consecutivi dal file JSON."""
    if os.path.exists(FAILURE_COUNTER_FILE):
        try:
            with open(FAILURE_COUNTER_FILE, "r") as f:
                data = json.load(f)
                return data.get("count", 0)
        except (json.JSONDecodeError, IOError):
            return 0
    return 0


def save_failures_counter(count):
    """Salva il contatore dei fallimenti consecutivi nel file JSON."""
    with open(FAILURE_COUNTER_FILE, "w") as f:
        json.dump({"count": count}, f)


def reset_failures_counter():
    """Resetta il contatore dei fallimenti consecutivi."""
    if os.path.exists(FAILURE_COUNTER_FILE):
        os.remove(FAILURE_COUNTER_FILE)


# ------------------------------------------------------------------
# Gestione lista concorsi visti
# ------------------------------------------------------------------
def load_concorsi_visti():
    """Carica la lista degli URL dei concorsi già notificati."""
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, 'r') as f:
            try:
                data = json.load(f)
                if isinstance(data, list):
                    return data
            except json.JSONDecodeError:
                pass
    return []


def save_concorsi_visti(visti_list):
    """Salva la lista degli URL mantenendo solo gli ultimi 100."""
    with open(DATA_FILE, 'w') as f:
        normalized_visti = [normalize_url(url) for url in visti_list]
        json.dump(normalized_visti[-MAX_VISTI:], f, indent=2)


# ------------------------------------------------------------------
# Estrazione concorsi da Concorsando.it
# ------------------------------------------------------------------
def estrai_concorsi():
    """Estrae i concorsi dalla pagina Concorsando.it (laureati in Informatica)."""
    response = requests.get(URL, headers={"User-Agent": "Mozilla/5.0"})
    response.raise_for_status()
    soup = BeautifulSoup(response.text, 'html.parser')

    concorsi = []
    lista = soup.find('div', class_='filtribandi-lista')
    if not lista:
        return concorsi

    # Ogni concorso è un link <a> diretto dentro la lista.
    # Le card hanno classe 'filtribandi-card' e contengono scadenza e studio
    for a in lista.find_all('a', href=True):
        href = a.get('href')
        if not href:
            continue

        # Costruisci URL assoluto
        if href.startswith('/'):
            url_concorso = BASE_URL + href
        else:
            url_concorso = href
        url_concorso = normalize_url(url_concorso)

        # Pulisci il titolo: parte prima di "Titolo di Studio"
        raw_text = a.get_text(strip=True)
        concorso_id = re.split(r'Titolo di Studio', raw_text)[0].strip()

        # Rimuovi prefisso "Primo piano" se presente
        if concorso_id.startswith('Primo piano'):
            concorso_id = concorso_id[len('Primo piano'):].strip()

        # Estrai dettagli
        dettagli = {}

        # Posti dal titolo (es. "5 posti di ...")
        posti_match = re.search(r'(\d+) post', concorso_id)
        if posti_match:
            dettagli['posti'] = posti_match.group(1)

        # Scadenza e titolo studio: cercare nei div fratelli della struttura
        # I div con info sono nei fratelli dopo l'àncora
        parent = a.find_parent('div')
        if parent:
            scad_div = a.find('div', class_='filtribandi-scad')
            if scad_div:
                scad_text = scad_div.get_text(' ', strip=True)
                date_match = re.search(
                    r'Scade il\s+(\d{1,2}\s+\w+\s+\d{4}(?:\s+alle\s+\d{2}:\d{2})?)',
                    scad_text
                )
                if date_match:
                    dettagli['scadenza'] = date_match.group(1)
                days_match = re.search(r'tra\s+(\d+)\s+giorn', scad_text)
                if days_match:
                    dettagli['giorni'] = int(days_match.group(1))

            studio_div = a.find('div', class_='filtribandi-studio')
            if studio_div:
                studio_text = studio_div.get_text(' ', strip=True)
                if 'Laurea' in studio_text:
                    dettagli['titolo_studio'] = 'Laurea'
                elif 'Diploma' in studio_text:
                    dettagli['titolo_studio'] = 'Diploma'

        concorsi.append({
            'id': concorso_id,
            'url': url_concorso,
            'dettagli': dettagli
        })

    return concorsi


# ------------------------------------------------------------------
# Notifiche Telegram
# ------------------------------------------------------------------
def format_telegram_message(concorso):
    """Costruisce il messaggio Telegram per un concorso."""
    message = f"🆕 *Nuovo concorso informatico!*\n\n"
    message += f"📌 *{concorso['id']}*\n"
    message += f"🔗 {concorso['url']}\n"
    if 'posti' in concorso['dettagli']:
        message += f"Posti: {concorso['dettagli']['posti']}\n"
    if 'titolo_studio' in concorso['dettagli']:
        message += f"Titolo di studio: {concorso['dettagli']['titolo_studio']}\n"
    if 'scadenza' in concorso['dettagli']:
        message += f"Scadenza: {concorso['dettagli']['scadenza']}\n"
    return message


async def invia_telegram(concorso):
    """Invia notifica via Telegram con tutti i dettagli disponibili."""
    bot = Bot(token=TELEGRAM_TOKEN)
    message = format_telegram_message(concorso)
    await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=message, parse_mode='Markdown')


async def invia_avviso_telegram(testo):
    """Invia un semplice avviso Telegram (usato per i fallimenti consecutivi)."""
    bot = Bot(token=TELEGRAM_TOKEN)
    await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=testo, parse_mode='HTML')


# ------------------------------------------------------------------
# Logica principale
# ------------------------------------------------------------------
async def main():
    consecutive_failures = load_failures_counter()

    concorsi = estrai_concorsi()
    if not concorsi:
        consecutive_failures += 1
        save_failures_counter(consecutive_failures)
        print("Nessun concorso estratto, considerata come fallimento.")
        return

    # Dry-run: esegui estrazione e mostra cosa sarebbe notificato
    if '--dry-run' in sys.argv:
        print(f"Dry-run: {len(concorsi)} concorsi trovati")
        
        # Carica URL già visti per mostrare cosa è nuovo vs già notificato
        concorsi_visti = load_concorsi_visti()
        concorsi_visti_norm = set()
        for u in concorsi_visti:
            concorsi_visti_norm.add(normalize_url(u))
            
        # Conta nuovi vs già notificati
        nuovi = []
        gia_visti = []
        for c in concorsi:
            norm = normalize_url(c['url'])
            if norm in concorsi_visti_norm:
                gia_visti.append(c)
            else:
                nuovi.append(c)
                
        print(f"  -> Di questi, {len(nuovi)} sono NUOVI e {len(gia_visti)} già notificati")
        if nuovi:
            print("  Nuovi concorsi - messaggi che sarebbero inviati su Telegram:")
            for i, concorso in enumerate(nuovi):
                print(f"  ── Messaggio {i+1} ──")
                print(format_telegram_message(concorso))
                print()
        print("Dry-run completato - nessun messaggio inviato")
        return

    try:
        reset_failures_counter()

        concorsi_visti = load_concorsi_visti()
        concorsi_nuovi = []
        for concorso in concorsi:
            normalized_current = normalize_url(concorso['url'])
            if not any(normalize_url(u) == normalized_current for u in concorsi_visti):
                concorsi_nuovi.append(concorso)
                concorsi_visti.append(normalized_current)
        for concorso in concorsi_nuovi:
            await invia_telegram(concorso)
            print(f"Notificato: {concorso['url']}")
        save_concorsi_visti(concorsi_visti)
        print(f"Trovati {len(concorsi_nuovi)} nuovi concorsi su {len(concorsi)} totali")

    except requests.exceptions.HTTPError as e:
        consecutive_failures += 1
        save_failures_counter(consecutive_failures)
        status_code = e.response.status_code if e.response is not None else "N/A"
        error_msg = f"Errore HTTP {status_code}"
        print(f"{error_msg} (tentativo {consecutive_failures}/{MAX_CONSECUTIVE_FAILURES})")

        if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
            await invia_avviso_telegram(
                f"⚠️ <b>Avviso Scraper</b> ⚠️\\n\\n"
                f"Lo scraper ha fallito <b>{MAX_CONSECUTIVE_FAILURES} volte consecutive</b>.\n"
                f"Ultimo errore: <code>{error_msg}</code>"
            )
            reset_failures_counter()

    except Exception as e:
        consecutive_failures += 1
        save_failures_counter(consecutive_failures)
        error_msg = str(e)
        print(f"Errore durante lo scraping (tentativo {consecutive_failures}/{MAX_CONSECUTIVE_FAILURES}): {error_msg}")

        if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
            await invia_avviso_telegram(
                f"⚠️ <b>Avviso Scraper</b> ⚠️\\n\\n"
                f"Lo scraper ha fallito <b>{MAX_CONSECUTIVE_FAILURES} volte consecutive</b>.\n"
                f"Ultimo errore: <code>{error_msg[:4096]}</code>"
            )
            reset_failures_counter()


if __name__ == "__main__":
    import asyncio
    asyncio.run(main())