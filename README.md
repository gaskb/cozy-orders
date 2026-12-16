# Cozy Orders (`v1.2.0`)

Web app leggera **gaskb_style** (Material Design 3) per raccogliere e gestire gli **ordini d'asporto condivisi in ufficio** (sushi, pizza, panini, ecc.), senza login e con persistenza su **SQLite in modalità WAL**.

Esposta su `https://cozy-orders.gaskb.net`.

## Funzionalità

- **Elenco date**: tutte le date con ordini già compilati o in corso, con titolo, numero di partecipanti e totale pezzi.
- **Titolo condiviso e link al menu**: impostabile dal primo utente e modificabile da chiunque in ogni momento.
- **Inserimento rapido con prezzo opzionale**: campo prodotto (numero piatto o descrizione) + prezzo unitario `€` opzionale (accetta `.` o `,`, modificabile anche in seguito) + quantità + pulsante `Aggiungi`; totali calcolati in centesimi per prodotto, per persona e per intero ordine.
- **Merge automatico**: se due persone inseriscono lo stesso prodotto (es. `14` o `Margherita`), le quantità vengono accorpate sulla stessa riga mantenendo il dettaglio per persona.
- **Regola `+` / `−` sicura**: chiunque può aumentare (`+`) qualsiasi prodotto, ma ogni persona può diminuire (`−`) **solo** le quantità che ha inserito lui stesso (controllo applicato lato server e riflesso in UI).
- **Filtro rapido per persona**: cliccando sul nome di un collega vedi subito solo i suoi piatti e quantità; con un click torni alla vista completa di tutto l'ufficio.
- **Nessun login**: basta scrivere il proprio nome una volta (salvato in `localStorage`). Ogni modifica viene salvata nel log attività con nome utente e orario.
- **Pagina Riepilogo testuale & Chiudi/Riapri ordine**: pagina dedicata `/orders/{YYYY-MM-DD}/riepilogo` (anche in formato `text/plain` con `?format=text` e pronta per la stampa) con totali per prodotto e dettaglio per persona, più blocco/sblocco ordine.

## API Principali

- `GET /health` — stato servizio e versioni (`UI_VERSION`, `API_VERSION`).
- `GET /orders/{order_date}/riepilogo` — pagina riepilogo testuale dell'ordine (`?format=text` per `text/plain`).
- `GET /api/orders` — elenco date con riepilogo partecipanti e totali.
- `POST /api/orders` — crea un nuovo ordine per una data (`order_date`, `title`, `menu_url`, `user_name`).
- `GET /api/orders/{order_date}` — dettaglio completo ordine, partecipanti, prodotti e audit log.
- `PATCH /api/orders/{order_date}` — aggiorna titolo, link menu o stato `is_closed`.
- `POST /api/orders/{order_date}/items` — aggiunge un prodotto (con `unit_price` opzionale) o somma alla riga esistente.
- `PATCH /api/orders/{order_date}/items/{item_id}/price` — imposta o rimuove il prezzo unitario di un prodotto.
- `POST /api/orders/{order_date}/items/{item_id}/increment` — `+1` unità per `user_name`.
- `POST /api/orders/{order_date}/items/{item_id}/decrement` — `-1` unità solo se `user_name` ha unità su quel prodotto (`403` altrimenti).

## Avvio con Docker

```bash
docker compose up -d
```

Il container espone la porta `8000` (mappata su `5017` sull'host Homelab) e salva il database SQLite in `./data/cozy_orders.db`.

## Test

```bash
pytest
```

---

Se questo progetto ti è utile, puoi supportarlo su [Ko-fi](https://ko-fi.com/gaskb) ☕
