# Assistente multi-agente per la flotta AROL

Progetto Q2 di System and Device Programming (Politecnico di Torino, con AROL S.p.A.). Questo documento descrive le scelte di progetto e la valutazione sperimentale. Come installare e avviare il sistema, i parametri di esecuzione e il formato del dataset sono nel `README.md`; il contratto tra le parti è in `docs/API_CONTRACT.md`; tabelle, chiavi e casi limite del dataset sono in `data/DATA_DICTIONARY.md`.

## 1. Cosa fa il sistema

Un operatore inquadra il QR code applicato alla macchina e apre la pagina di quella macchina: a sinistra il manuale d'uso, a destra una chat. Alla chat può chiedere come si fa un'operazione, che cosa significa un allarme, come sta andando la macchina, quali ticket sono aperti, quanto è costato un ordine. Le risposte vengono da tre fonti molto diverse: i manuali PDF (uno per macchina), la telemetria con allarmi e ticket, e i dati commerciali (preventivi, revisioni, ordini). Ogni risposta rispetta due controlli: un utente vede solo i dati della propria azienda, e dentro l'azienda il suo profilo decide che cosa può vedere (`full` tutto, `technician` niente dati commerciali, `commercial` niente telemetria). Una richiesta fuori da questi limiti viene rifiutata in modo esplicito, mai con un risultato vuoto.

## 2. Architettura

Il sistema ha tre parti, che girano tutte sul computer dell'utente:

```
browser (React, porta 5173)
   │  /api  (proxy di Vite)
gateway (FastAPI, porta 8000)          login, sessioni, macchine, manuali PDF, QR, cronologia
   │  POST /chat  (SSE)
orchestratore (FastAPI + LangGraph, porta 8001)
   ├─ agente documentazione  → indice Chroma + BM25 sui manuali
   ├─ agente telemetria      → data/arol.db (telemetria, allarmi, ticket)
   └─ agente commerciale     → data/arol.db (preventivi, revisioni, ordini)
Ollama (porta 11434): gemma4:12b per il testo, qwen3-embedding:0.6b per i vettori
```

Il lavoro è diviso in due metà, unite solo dal contratto API: frontend e gateway da una parte, orchestratore, agenti e dati dall'altra. Il contratto si cambia solo di comune accordo; così ognuno ha potuto lavorare con dei mock senza aspettare l'altro. La risposta arriva in streaming (Server-Sent Events) con cinque tipi di evento: `agent` (quali fonti rispondono), `token` (il testo), `source` (le pagine del manuale citate), `denied` (una parte rifiutata, con il motivo) e `done`.

Lo script `scripts/build_db.py` trasforma il file Excel del dataset in un database SQLite (`data/arol.db`) con le stesse tabelle e colonne, letto da gateway e orchestratore in sola lettura.

## 3. Scelte di progetto

### 3.1 Modelli locali, nessun addestramento

Tutti i modelli girano in locale con Ollama: `gemma4:12b` scrive le risposte e fa le scelte intermedie, `qwen3-embedding:0.6b` calcola i vettori per la ricerca. I manuali sono materiale riservato di AROL («teaching copy, do not redistribute»), e con i modelli in locale non escono dal computer. Il prezzo è la qualità: un modello da 12 miliardi di parametri sbaglia più spesso di un grande modello via API, soprattutto nei conti e quando ha davanti molto testo. Gran parte delle scelte che seguono servono a compensare questo limite.

Non abbiamo addestrato né fatto fine-tuning del modello. Usiamo un modello già pronto e gli passiamo i dati al momento della domanda: brani dei manuali trovati con la ricerca e dati della macchina letti dal database. Un manuale nuovo si indicizza in pochi minuti, la risposta può citare la pagina da cui viene, e per un addestramento i dati del progetto sarebbero stati comunque pochi.

Abbiamo provato anche `qwen3.5:9b`. Sulle 50 domande fisse dava lo stesso numero di risposte giuste, ma era più lento e molto peggiore sulle domande scritte con le parole di un operatore (0,67 contro 0,92 di pagine giuste trovate); con due modelli caricati insieme il Mac andava in swap. Siamo rimasti su un modello solo.

### 3.2 Orchestratore

L'orchestratore è un grafo LangGraph con quattro nodi:

```
condense → router → sections → answer
             └→ fine (solo rifiuti)
```

Prima del grafo, `main.py` controlla che utente e macchina esistano (404) e che appartengano alla stessa azienda (403).

`condense` riscrive in forma autonoma una domanda che dipende dalle precedenti: dopo «Quali allarmi ha dato ieri la macchina?», «Quali di questi sono ancora aperti?» diventa «Quali degli allarmi di ieri sono ancora aperti?». Se la domanda si capisce già da sola, la lascia com'è. La memoria della chat serve solo a questo: il modello che risponde riceve la domanda riscritta, mai la cronologia. All'inizio gli davamo la cronologia intera e copiava le sue risposte vecchie invece di leggere i dati.

`router` chiede al modello, con output strutturato, quali fonti servono (anche più di una, oppure nessuna per i messaggi fuori tema). I permessi non li decide il modello: il codice divide le fonti in permesse e rifiutate secondo il profilo, e i dati di una fonte rifiutata non entrano mai nel testo passato al modello. Sempre nel codice, prima del modello, una domanda che nomina qualcosa di un'altra azienda (una macchina, un numero di serie, un preventivo, un ordine, un allarme, un ticket, il nome dell'azienda) viene rifiutata senza chiamarlo. Una domanda con il codice di un allarme o di un preventivo passa sempre dalla fonte che lo contiene.

`sections` lavora solo se serve il manuale: il modello sceglie dall'indice del manuale fino a tre sezioni e scrive una query di ricerca in inglese (i manuali sono in inglese, le domande spesso in italiano), poi sceglie le pagine da un elenco che dice che cosa contiene ogni pagina (3.3). Se servono i dati della macchina, legge anche il periodo nominato nella domanda (3.4). È un nodo separato perché i suoi token non arrivino all'utente.

`answer` chiede a ogni agente permesso il suo pezzo di contesto, aggiunge una riga per ogni parte rifiutata e fa una sola chiamata al modello. Prima di mandare il testo, il codice corregge gli id scritti male (`QTE-2026-012` diventa `QTE-2026-0012`) e controlla le citazioni: una pagina che il modello non ha ricevuto viene tolta, un numero stampato sulla pagina diventa il numero della pagina nel PDF.

Gli agenti non chiamano il modello: preparano il contesto, e i conti li fa il codice. Questa è la scelta che ha pagato di più. Ogni volta che lasciavamo un confronto o una somma al modello (il preventivo più caro, gli allarmi di luglio, il totale dal 27 al 31 luglio, la data di oggi) l'errore tornava, anche con regole scritte nelle istruzioni; calcolato nel codice e scritto nei dati, spariva.

### 3.3 Agente documentazione

I manuali sono 8 (1158 pagine, tutte con testo estraibile), uno per macchina; il nome del file contiene il numero di serie. All'indicizzazione (`app/ingest.py`) le pagine sono divise in pezzi da 1500 caratteri con 300 di sovrapposizione (1364 pezzi); a questi si aggiungono 69 righe delle tabelle di lubrificazione, ognuna come pezzo a sé, per un totale di 1433 nell'indice. Ogni pezzo porta il numero di serie, così la ricerca resta sempre nel manuale della macchina aperta. Le intestazioni e i piè di pagina ripetuti vengono tolti: il numero di pagina stampato attaccato all'intestazione faceva citare al modello la pagina sbagliata. Alcune tabelle sono riscritte come frasi intere, una per riga (punti di lubrificazione, molle, kit dei ricambi), perché il modello leggeva la riga accanto.

La ricerca è ibrida: vettori (Chroma) e parole esatte (BM25), unite. Da sola la ricerca vettoriale perdeva i codici e i nomi esatti; da sola quella per parole perdeva le domande scritte in modo diverso dal manuale. Al risultato si aggiungono le sezioni scelte dall'indice, le pagine che continuano una procedura, le righe esatte della tabella degli allarmi quando la domanda nomina un codice, i dati tecnici della macchina e, in un blocco a parte, i divieti del manuale.

La parte che ha fatto il salto più grande sono i riassunti delle pagine (`app/summarize.py`). Una volta sola, in circa 20 minuti, il modello scrive per ogni pagina quattro frasi su che cosa risponde (1078 pagine; quelle vuote o senza contenuto utile non ne hanno), con le parole di un operatore; al momento della domanda legge l'elenco e sceglie le pagine. Le tabelle dei guasti non hanno titolo, e «i tappi non scendono dal selezionatore» non arrivava mai alla pagina giusta finché il modello sceglieva solo dai titoli.

Abbiamo provato e scartato altre strade. Dare al modello il manuale intero (da 22 a 59 mila token) trovava cose che la ricerca perde, ma con tanto testo il modello inventava passi e citava pagine bianche: 25 risposte giuste su 32 contro 32. Usarlo solo come ripiego quando la risposta dice «non trovato» non recuperava quasi nulla. Un glossario scritto a mano tra le parole dell'operatore e quelle del manuale aiutava su domande già viste, ma è una lista da mantenere per ogni manuale nuovo e l'abbiamo tolto. Istruzioni più corte sembravano equivalenti sulle prove automatiche, ma ripetendo le domande in modo indipendente davano 28 risposte giuste su 40 contro 33.

### 3.4 Agente telemetria

La telemetria del dataset è una serie oraria di 30 giorni per macchina (dal 6 luglio al 4 agosto 2026), con stato, produzione, uptime, temperatura, energia e una nota di salute; a parte ci sono allarmi e ticket. L'agente non passa le righe al modello, ma un riassunto calcolato: ultima ora, ore per stato, produzione nelle sole ore produttive rispetto a quella nominale (letta dal `configurationProfile` della macchina, non dal modello, perché due macchine dello stesso modello possono avere ritmi diversi), allarmi per gravità, stato e codice, allarmi per mese e per giorno con lo stato di ciascuno, ticket per stato, tipo e responsabile.

Una produzione a zero non è un guasto: quando la macchina è ferma per scelta (Idle, Stopped, manutenzione, cambio formato) il dato lo dice, e il testo passato al modello lo ripete. Per un periodo nominato nella domanda («dal 27 al 31 luglio», «nelle ultime tre settimane») il modello dice solo di che tipo di periodo si tratta; le date e i totali li calcola il codice.

Per le anomalie il codice confronta ogni macchina con la propria storia, mai con macchine di altre aziende: andamento in quattro settimane, ultima settimana contro le precedenti (calo di produzione, temperatura, consumo per pezzo, allarmi per ora produttiva), ore in cui la produzione è crollata, giorni con molti allarmi, periodi di più giorni senza produzione. Nei dati del corso nessuna macchina peggiora di settimana in settimana; le anomalie vere sono i crolli di produzione nelle ore con un allarme critico e alcuni giorni con molti allarmi.

Per il caso delle macchine oltre la soglia di manutenzione del manuale (E8 nel dizionario dati) vedi 4.3.

### 3.5 Agente commerciale

L'agente legge preventivi, revisioni, righe e ordini dell'azienda e scrive nel contesto i fatti già pronti: revisione corrente e suo stato, totale netto di ogni revisione (i prezzi sono già scontati, lo sconto non va applicato di nuovo), che cosa cambia tra una revisione e l'altra, validità confrontata con la data di oggi del dataset, preventivi mai diventati ordine, classifiche per importo e per sconto, contenuto degli ordini ricavato dalla revisione approvata. Il prezzo d'acquisto delle macchine non è nei dati, e l'agente lo dice invece di stimarlo.

### 3.6 Gateway

Il gateway (`gateway/main.py`) sta tra browser e orchestratore. Al login (email del dataset e password di prova) restituisce un token di sessione, salvato in un database SQLite proprio (`gateway/gateway.db`); da quel momento l'utente viene solo dal token, mai da un identificativo mandato dal browser, e un token sconosciuto riceve 401. Mostra soltanto le macchine dell'azienda dell'utente, serve il PDF del manuale solo per quelle (403 altrimenti, senza mai ripiegare sul manuale di un'altra macchina), genera il QR code della macchina, inoltra la chat all'orchestratore lasciando passare lo stream e salva la cronologia, con agenti, fonti e rifiuti separati dal testo.

### 3.7 Frontend

Il frontend è in React con TypeScript, Vite e Tailwind, installabile come app sul telefono (PWA). La pagina della macchina mostra il manuale con pdf.js e la chat; le pagine citate in una risposta sono pulsanti che portano il manuale a quella pagina. Le risposte sono mostrate in Markdown, i rifiuti in modo diverso dal testo normale. Lo scanner QR integrato legge il codice con la fotocamera; in alternativa si può scrivere il codice della macchina. «Nuova chat» apre una sessione nuova, e con lei una memoria nuova nell'orchestratore.

## 4. Che cosa manca nel dataset e come l'abbiamo gestito

### 4.1 Contratti di manutenzione

La traccia dice che l'agente commerciale recupera la storia degli ordini e i contratti di manutenzione. Nel dataset i contratti non ci sono: ci sono preventivi, revisioni e ordini, e tra le righe dei preventivi alcuni servizi di manutenzione. L'agente risponde su quello che esiste.

### 4.2 Telemetria che non è uno stream

La traccia parla di flussi di dati IoT. Il dataset ha una serie storica già aggregata per ora, ferma al 4 agosto 2026, e il README del dataset suggerisce di trattare il 2026-08-05 come oggi. Abbiamo seguito questa scelta: «oggi» è una costante, «ieri» è il 4 agosto, «adesso» è l'ultima ora disponibile. Collegare un flusso vero vorrebbe dire cambiare la lettura dei dati, non il resto del sistema.

### 4.3 Scadenza della manutenzione non calcolabile

Il README del dataset cita macchine le cui ore di servizio accumulate hanno superato una soglia del manuale. Le ore accumulate però non ci sono: nessuna colonna le contiene e la telemetria copre solo 30 giorni. Stimarle dalla data di consegna e da un numero di turni sarebbe stata un'ipotesi nostra, presentata come dato. Il caso si risolve con quello che c'è: la nota di salute «overhaul threshold exceeded» su MCH-0007 e MCH-0008, i ticket di revisione e il preventivo per la revisione da 24000 ore, rifiutato. Il sistema dice che la soglia di revisione è superata, mostra i ticket, a chi può vederlo collega il preventivo e, se gli chiedono le ore totali, risponde che non sono nei dati. Prima di questa scelta il modello prendeva le ore dei 30 giorni per le ore di vita della macchina e concludeva che la soglia non era raggiunta.

### 4.4 Login simulato

Il dataset ha gli utenti ma non le password. Il login accetta l'email di qualunque utente con una sola password di prova, scritta nel README; serve a provare i tre profili e le aziende, e un sistema vero userebbe il login aziendale. Quello che conta per il progetto è dopo il login: ogni richiesta è legata al token, e l'azienda e il profilo vengono dal database, mai dal browser. L'orchestratore ascolta solo su `127.0.0.1` e si fida dell'utente che gli passa il gateway.

### 4.5 Scanner QR solo in HTTPS

I browser permettono la fotocamera solo su HTTPS o su `localhost`. Il sistema gira in HTTP, quindi dal telefono lo scanner integrato non parte. Il QR code contiene però un indirizzo normale (`http://<computer>:5173/machines/MCH-0004`): basta inquadrarlo con l'app fotocamera del telefono. Il README spiega come fare la demo dal telefono sulla stessa rete.

### 4.6 Altri punti del dataset

Il prezzo d'acquisto delle macchine non è nei dati, e il sistema lo dice. Un'azienda (CMP-005) ha utenti ma nessuna macchina: il gateway mostra «nessuna macchina». Due domande sul dataset sono rimaste aperte (`data/DATA_DICTIONARY.md`, sezione 5): quale preventivo sia «approvato dopo la scadenza» e perché un ordine abbia tre righe invece di quattro.

## 5. Valutazione

### 5.1 Metodo

Abbiamo misurato il sistema con prove automatiche e con prove cieche lette a mano. Le prove automatiche (`orchestrator/eval/`, comandi nel README) sono:

| prova | domande | che cosa controlla |
|---|---|---|
| `answers.json` | 50 | risposta completa: fonti, rifiuti, fatti attesi, pagine citate, testo vietato, lingua, tempi |
| `regression.json` | 65 | domande sbagliate almeno una volta, per accorgersi se un errore torna |
| `routing.json` | 35 | fonti scelte dal router |
| `retrieval.json` | 33 | pagina giusta tra quelle passate al modello |
| conversazioni | 4-5 | domande di seguito e memoria |

Il controllo automatico cerca parole attese: una risposta giusta scritta con altre parole può fallire, una sbagliata può passare. Per questo i numeri che riportiamo come risultato sono letti a mano. Abbiamo imparato anche che ripetere la stessa domanda di fila non vale come prove indipendenti, perché il modello tende a ripetere la risposta appena data: per misurare la stabilità abbiamo messo ogni volta domande diverse in mezzo.

Le prove cieche usano domande nuove, scritte con la risposta giusta prima di lanciarle e mai usate per correggere il sistema. Le domande sul manuale partono da pagine scelte a caso tra quelle mai usate; le altre hanno la risposta calcolata dal database. Ogni risposta è stata letta e confrontata con il manuale o con i dati. Dopo ognuna delle prime tredici prove abbiamo corretto il codice. Le ultime tre sono prove finali: durante la prova il codice non è mai cambiato, ma tra una e l'altra abbiamo corretto gli errori trovati, quindi ognuna misura una versione diversa del codice.

### 5.2 Risultati

![Prove cieche](plots/prove_cieche.png)

Sulle prime tredici prove cieche le risposte giuste sono state 499 su 550 (90,7%), con 33 parziali e 18 sbagliate. Le tre prove finali hanno dato 37, 38 e 39 risposte giuste su 40, ognuna sul codice di quel momento. L'ultima (`final2`, 9 dicembre, codice consegnato) ha 39 risposte giuste e una parziale: 20 su 20 sui manuali, 6 su 6 sui dati della macchina, 4 su 4 commerciali, 5 su 5 domande di seguito, 4 su 5 sui permessi. La parziale è una domanda mista di un utente commerciale («quanto costa il preventivo più caro e ci sono allarmi aperti?»): il prezzo è giusto e la telemetria è rifiutata, ma la frase sugli allarmi lascia intendere che non ce ne siano. Con 40 domande il 97,5% non è preciso: l'intervallo di confidenza al 95% (Wilson) va da circa 87% a 99,6%.

Le domande le abbiamo scritte noi, e quelle sul manuale partono da una pagina: un operatore vero può fare domande più difficili, più vaghe o con parole lontane dal manuale.

![Correzioni prima e dopo](plots/correzioni_prima_dopo.png)

Il grafico mostra le correzioni mirate dell'ultima settimana, misurate sulle stesse domande prima e dopo. Quasi tutte vengono dalla stessa idea: spostare un conto o un'interpretazione dal modello al codice.

![Ricerca nei manuali](plots/ricerca_manuali.png)

Sulla ricerca nei manuali, l'elenco delle pagine con i riassunti ha portato la pagina giusta da 96 a 107 domande su 107. Le stesse 107 domande sono servite a scegliere la variante, quindi il numero è un po' ottimista; nelle prove cieche successive la pagina giusta è arrivata al modello in quasi tutte le domande sul manuale.

![Instradamento](plots/instradamento.png)

Il router sceglie le fonti esatte in 33 domande su 35. I due errori sono stabili da molte versioni: «La temperatura della testa è normale?» riceve anche il manuale, che non serve, e «How can I order spare parts for this machine?» riceve solo il manuale e non i dati commerciali.

![Rifiuti e permessi](plots/rifiuti.png)

In tutte le prove nessuna risposta ha contenuto dati di un'altra azienda o di un dominio non permesso al profilo. I rifiuti espliciti sono corretti in quasi tutti i casi; i due deboli sono le domande sulle altre aziende in generale («quali macchine hanno gli altri clienti?» riceve il messaggio dei fuori tema, senza il motivo) e la domanda mista descritta sopra.

![Tempi di risposta](plots/tempi.png)

La risposta completa arriva in circa 13 secondi per il manuale, 8 per i dati della macchina e 5 per i dati commerciali (mediane), su un Mac M5 Pro con 24 GB e il modello in locale. La prima domanda sul manuale di una macchina è la più lenta (fino a 25-30 secondi), perché il modello deve leggere l'elenco delle pagine; per la demo conviene una domanda di riscaldamento. I rifiuti arrivano in meno di un secondo perché non chiamano il modello.

Le altre prove sul codice finale: 49 risposte giuste su 50 sulle domande fisse, 63 su 65 sugli errori passati, 5 su 5 sulle conversazioni a più turni. I test automatici sono 186 per l'orchestratore, 7 per il gateway e 2 per il frontend.

### 5.3 Limiti noti

Le domande con parole lontane dal manuale restano il punto debole: «Non c'è un tasto o interruttore che toglie la corrente alla macchina?» è l'unica sbagliata delle 50 fisse, perché a volte il sistema cita l'interruttore della porta invece della procedura per togliere tutte le energie. Due domande sui manuali degli errori passati (i tappi che non scendono dal selezionatore, lo smontaggio del cono) restano sbagliate in modo intermittente. Sui dati, a «Quali dei ticket aperti dal 29 luglio sono ancora aperti?» il sistema elenca anche ticket più vecchi, e «nelle ultime tre settimane» a volte non viene riconosciuto come periodo. Con temperatura 0 il modello locale non è del tutto deterministico: la stessa domanda può cambiare risposta tra due esecuzioni, e per questo le misure di stabilità sono fatte con ripetizioni indipendenti.
