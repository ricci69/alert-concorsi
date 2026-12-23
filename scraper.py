import requests
from bs4 import BeautifulSoup
import json
import os
import re
import traceback
from dotenv import load_dotenv
from telegram import Bot

# Carica le variabili dal file .env
load_dotenv()

# Configurazione
BASE_URL = "https://www.concorsipubblici.com"
MAIN_CATEGORY_URL = f"{BASE_URL}/concorsi/occupazione/pro/settore-informatico-600"

# Parole chiave per identificare sotto-categorie informatiche rilevanti
# SOLO termini esplicitamente IT - NO "tecnico" generico (troppi falsi positivi: ingegneri civili, geometri, ecc.)
# NO "collaboratore-707" (catch-all per collaboratori di tutti i settori: sanità, admin, ricerca, ecc.)
IT_KEYWORDS = [
    'informatico', 'informatica',
    'analista', 'data-manager', 'data_manager',
    'funzionario-informatico', 'istruttore-informatico', 'dirigente-informatico',
    'tecnico-informatico', 'programmatore', 'sistemista',
]

DATA_FILE = "concorsi_visti.json"
MAX_VISTI = 500  # aumentato per gestire più concorsi da più fonti ed evitare notifiche duplicate
TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# File per il conteggio dei fallimenti consecutivi
FAILURE_COUNTER_FILE = "failures_counter.json"
MAX_CONSECUTIVE_FAILURES = 3

# Funzione per normalizzare gli URL
def normalize_url(url):
    """Rende gli URL comparabili rimuovendo slash finali e convertendo a minuscolo."""
    return url.rstrip('/').lower()

# ------------------------------------------------------------------
# Auto-discovery degli URL da monitorare
# ------------------------------------------------------------------
def discover_urls_to_monitor():
    """
    Scopre automaticamente tutti gli URL da monitorare dalla pagina principale:
    - La categoria principale
    - Tutte le sotto-categorie che contengono parole chiave IT
    - Tutte le pagine per località (sotto /loc/)
    """
    print(f"Discovering URLs from: {MAIN_CATEGORY_URL}")
    response = requests.get(MAIN_CATEGORY_URL, timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, 'html.parser')
    
    urls = set()
    
    # Aggiungi sempre la categoria principale
    urls.add(MAIN_CATEGORY_URL)
    
    # Trova tutti i link nella pagina
    for link in soup.find_all('a', href=True):
        href = link.get('href')
        if not href:
            continue
        
        # Costruisci URL assoluto
        if href.startswith('/'):
            full_url = BASE_URL + href
        else:
            full_url = href
        
        full_url = normalize_url(full_url)
        
        # Filtra: solo URL sotto /concorsi/occupazione/pro/
        if '/concorsi/occupazione/pro/' not in full_url:
            continue
        
        # Escludi la categoria principale (già aggiunta) e pagine non rilevanti
        if full_url == normalize_url(MAIN_CATEGORY_URL):
            continue
        
        # Controlla se è una pagina di località (/loc/)
        if '/loc/' in full_url:
            urls.add(full_url)
            print(f"  Found location page: {full_url}")
            continue
        
        # Controlla se è una sotto-categoria rilevante (contiene parole chiave IT)
        for keyword in IT_KEYWORDS:
            if keyword in full_url:
                urls.add(full_url)
                print(f"  Found IT sub-category: {full_url}")
                break
    
    sorted_urls = sorted(urls)
    print(f"Total URLs to monitor: {len(sorted_urls)}")
    return sorted_urls

# Cache degli URL scoperti (evita richieste ripetute se chiamato più volte)
_discovered_urls = None

def get_urls_to_monitor():
    """Restituisce la lista degli URL da monitorare (con cache)."""
    global _discovered_urls
    if _discovered_urls is None:
        _discovered_urls = discover_urls_to_monitor()
    return _discovered_urls

# ------------------------------------------------------------------
# Funzioni per gestire il contatore dei fallimenti consecutivi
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
# Funzioni per gestire i concorsi visti
# ------------------------------------------------------------------
def load_concorsi_visti():
    """Carica la lista degli URL dei concorsi già notificati (tutti)."""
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
    """Salva la lista degli URL mantenendo solo gli ultimi MAX_VISTI in ordine cronologico."""
    with open(DATA_FILE, 'w') as f:
        # Normalizza gli URL prima di salvarli
        normalized_visti = [normalize_url(url) for url in visti_list]
        json.dump(normalized_visti[-MAX_VISTI:], f, indent=2)

def estrai_concorsi_da_url(url):
    """Estrae i concorsi da un singolo URL."""
    try:
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        soup = BeautifulSoup(response.text, 'html.parser')
        concorsi = []
        # Trova tutti i contenitori principali
        containers = soup.find_all('div', class_='views-rows')
        for container in containers:
            # Itera su tutti gli <h2> all'interno del container
            for item in container.find_all('h2'):
                link = item.find('a')
                if not link:
                    continue
                href = link.get('href')
                if not href:
                    continue
                # Costruisce URL assoluto come identificativo univoco
                if href.startswith('/'):
                    url_concorso = BASE_URL + href
                else:
                    url_concorso = href
                # Normalizza l'URL
                url_concorso = normalize_url(url_concorso)
                concorso_id = link.text.strip()
                parent = item.parent
                dettagli = {}
                # Estrai ente
                ente_elem = parent.find(string=re.compile(r'Ente', re.IGNORECASE))
                if ente_elem:
                    ente_link = ente_elem.parent.find('a')
                    if ente_link:
                        dettagli['ente'] = ente_link.text.strip()
                # Estrai scadenza
                scadenza_elem = parent.find(string=re.compile(r'Scadenza', re.IGNORECASE))
                if scadenza_elem:
                    scadenza = scadenza_elem.parent.find_next('div').text.strip()
                    dettagli['scadenza'] = scadenza
                # Estrai località
                localita_elem = parent.find(string=re.compile(r'Località', re.IGNORECASE))
                if localita_elem:
                    localita = localita_elem.parent.find_next('div').text.strip()
                    dettagli['localita'] = localita
                # Estrai occupazione
                occupazione_elem = parent.find(string=re.compile(r'Occupazione', re.IGNORECASE))
                if occupazione_elem:
                    occupazione = occupazione_elem.parent.find_next('div').text.strip()
                    dettagli['occupazione'] = occupazione
                # Estrai posti
                posti_elem = parent.find(string=re.compile(r'Posti', re.IGNORECASE))
                if posti_elem:
                    posti = posti_elem.parent.find_next('div').text.strip()
                    dettagli['posti'] = posti
                # Estrai descrizione
                descrizione_elem = parent.find('p') or parent.find('div', class_=re.compile(r'descrizione|testo', re.IGNORECASE))
                if descrizione_elem:
                    dettagli['descrizione'] = descrizione_elem.text.strip()
                concorsi.append({
                    'id': concorso_id,
                    'url': url_concorso,
                    'dettagli': dettagli
                })
        return concorsi
    except Exception as e:
        print(f"Errore durante lo scraping di {url}: {e}")
        return []

def estrai_concorsi():
    """Estrae i concorsi da tutti gli URL scoperti, deduplicando per URL."""
    urls = get_urls_to_monitor()
    tutti_concorsi = []
    visti_urls = set()
    
    for url in urls:
        print(f"Scraping: {url}")
        concorsi = estrai_concorsi_da_url(url)
        for concorso in concorsi:
            if concorso['url'] not in visti_urls:
                visti_urls.add(concorso['url'])
                tutti_concorsi.append(concorso)
    
    print(f"Totale concorsi unici estratti: {len(tutti_concorsi)}")
    return tutti_concorsi

async def invia_telegram(concorso):
    """Invia notifica via Telegram con tutti i dettagli disponibili."""
    bot = Bot(token=TELEGRAM_TOKEN)
    message = f"🆕 *Nuovo concorso informatico!*\n\n"
    message += f"📌 *{concorso['id']}*\n"
    message += f"🔗 {concorso['url']}\n"
    if 'ente' in concorso['dettagli']:
        message += f"Ente: {concorso['dettagli']['ente']}\n"
    # Tronca i campi lunghi a 50 caratteri
    if 'scadenza' in concorso['dettagli']:
        scadenza = concorso['dettagli']['scadenza'][:50]
        message += f"Scadenza: {scadenza}\n"
    if 'localita' in concorso['dettagli']:
        localita = concorso['dettagli']['localita'][:50]
        message += f"Località: {localita}\n"
    if 'occupazione' in concorso['dettagli']:
        occupazione = concorso['dettagli']['occupazione'][:50]
        message += f"Occupazione: {occupazione}\n"
    if 'posti' in concorso['dettagli']:
        posti = concorso['dettagli']['posti'][:50]
        message += f"Posti: {posti}\n"
    if 'descrizione' in concorso['dettagli']:
        message += f"\nDettagli:\n{concorso['dettagli']['descrizione']}\n"
    await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=message, parse_mode='Markdown')

async def invia_avviso_telegram(testo):
    """Invia un semplice avviso Telegram (usato per i fallimenti consecutivi)."""
    bot = Bot(token=TELEGRAM_TOKEN)
    await bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=testo, parse_mode='HTML')

# ------------------------------------------------------------------
# Logica principale con gestione dei fallimenti consecutivi
# ------------------------------------------------------------------
async def main():
    # Carica il contatore dei fallimenti consecutivi
    consecutive_failures = load_failures_counter()

    try:
        concorsi = estrai_concorsi()

        # Se la lista è vuota, consideralo un fallimento
        if not concorsi:
            consecutive_failures += 1
            save_failures_counter(consecutive_failures)
            print("Nessun concorso estratto, considerata come fallimento.")
            # Esci dal flusso principale: il prossimo cron job proverà di nuovo
            return

        # Success: resetta il contatore dei fallimenti
        reset_failures_counter()

        concorsi_visti = load_concorsi_visti()
        concorsi_nuovi = []
        for concorso in concorsi:
            normalized_current = normalize_url(concorso['url'])
            # Controlla se l'URL normalizzato è già presente nella lista
            if not any(normalize_url(u) == normalized_current for u in concorsi_visti):
                concorsi_nuovi.append(concorso)
                concorsi_visti.append(normalized_current)
        for concorso in concorsi_nuovi:
            await invia_telegram(concorso)
            print(f"Notificato: {concorso['url']}")
        save_concorsi_visti(concorsi_visti)
        print(f"Trovati {len(concorsi_nuovi)} nuovi concorsi su {len(concorsi)} totali")

    except requests.exceptions.HTTPError as e:
        # Errore HTTP (es. 500, 404, ecc.)
        consecutive_failures += 1
        save_failures_counter(consecutive_failures)
        status_code = e.response.status_code if e.response is not None else "N/A"
        error_msg = f"Errore HTTP {status_code}"
        print(f"{error_msg} (tentativo {consecutive_failures}/{MAX_CONSECUTIVE_FAILURES})")

        if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
            await invia_avviso_telegram(
                f"⚠️ <b>Avviso Scraper</b> ⚠️\n\n"
                f"Lo scraper ha fallito <b>{MAX_CONSECUTIVE_FAILURES} volte consecutive</b>.\n"
                f"Ultimo errore: <code>{error_msg}</code>"
            )
            reset_failures_counter()

    except Exception as e:
        # Altri errori (es. sito irraggiungibile, errore di rete)
        consecutive_failures += 1
        save_failures_counter(consecutive_failures)
        error_msg = str(e)
        print(f"Errore durante lo scraping (tentativo {consecutive_failures}/{MAX_CONSECUTIVE_FAILURES}): {error_msg}")

        if consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
            await invia_avviso_telegram(
                f"⚠️ <b>Avviso Scraper</b> ⚠️\n\n"
                f"Lo scraper ha fallito <b>{MAX_CONSECUTIVE_FAILURES} volte consecutive</b>.\n"
                f"Ultimo errore: <code>{error_msg[:4096]}</code>"
            )
            reset_failures_counter()

if __name__ == "__main__":
    import asyncio
    asyncio.run(main())