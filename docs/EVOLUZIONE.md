# Evoluzione dell'orchestratore AROL

Questo documento ricostruisce come è cambiato l'orchestratore multi-agente (cartella `orchestrator/`) dalla prima versione a oggi: cosa abbiamo costruito in ogni fase, perché abbiamo fatto certe scelte, quali errori abbiamo trovato e come li abbiamo misurati. Frontend e gateway sono la parte del compagno di gruppo e qui compaiono solo dove toccano il contratto comune.

I numeri delle misure vengono dal nostro registro degli esperimenti (non nel repository, perché cita frasi dei manuali), che contiene per ogni esperimento le impostazioni, i comandi e le risposte complete; i file con i risultati domanda per domanda sono in `orchestrator/eval/runs/`. Per il dataset «oggi» è il 2026-08-05, come suggerisce il README di `Project-Q2-DataBase/`.

## Il sistema oggi, in breve

Una domanda arriva a `POST /chat` con utente, sessione e macchina (quella del QR code). Prima di qualsiasi elaborazione `main.py` controlla che utente e macchina esistano (altrimenti 404) e che appartengano alla stessa azienda (altrimenti 403). Poi la domanda entra in un grafo LangGraph con quattro nodi:

```
condense → router → sections → answer → fine
                  ↘ fine        (nessun dominio permesso: solo eventi denied)
```

- `condense` riscrive la domanda in forma autonoma quando dipende dalle precedenti («come lo resetto?» diventa «come si resetta l'allarme AL062?»; «quali di questi sono ancora aperti?» tiene il periodo della domanda prima).
- `router` per prima cosa guarda se la domanda nomina una macchina, un preventivo o un'azienda di un altro cliente: in quel caso rifiuta subito, senza chiamare il modello. Altrimenti chiede all'LLM, con output strutturato, quali fonti servono (documentation, telemetry, commercial, anche più di una); un codice di allarme o di ticket porta sempre alla telemetria, uno di preventivo o di ordine al commerciale. Le fonti vengono poi divise in permesse e rifiutate secondo la visibilità dell'utente.
- `sections` prepara le scelte che la risposta non deve mostrare. Se serve la telemetria, il modello dice di quale periodo parla la domanda e il codice ne ricava le date. Se serve il manuale, due chiamate: una scrive l'azione chiesta in italiano, una query di ricerca in inglese con le parole del manuale e fino a tre sezioni dell'indice; l'altra legge l'elenco delle pagine del manuale, ognuna con il suo riassunto, e ne sceglie fino a tre.
- `answer` chiede a ogni agente permesso il suo pezzo di contesto, aggiunge una riga per ogni dominio rifiutato e fa una sola chiamata all'LLM, che riceve la domanda riscritta e non la cronologia. Prima di mandare la risposta il codice corregge gli id scritti male e controlla le citazioni: una pagina che il modello non ha letto viene tolta, un numero stampato diventa la pagina del PDF. Le fonti inviate al frontend sono solo le pagine citate.

Gli agenti non chiamano l'LLM: preparano contesto. La documentazione lavora solo sul manuale della macchina. Cerca con vettori (Chroma, embedding `qwen3-embedding:0.6b`) e parole esatte (BM25), sulla domanda e sulla query inglese, e alterna i pezzi delle sezioni scelte con i risultati della ricerca; dopo vengono le pagine a cui le sezioni rimandano, le pagine scelte dai riassunti, la pagina dopo quando una procedura continua, e le tre frasi di divieto del manuale più vicine alla domanda. Aggiunge anche le righe esatte dei codici allarme, con le celle unite del PDF ricostruite nel codice, e l'identità della macchina (modello, PLC, versione software). I riassunti delle pagine (1078 su 1158; quelle vuote o senza contenuto utile non ne hanno) si scrivono una volta sola con `app.summarize`.

Telemetria e commerciale costruiscono un riepilogo con query SQL fisse sul database `data/arol.db`, aperto in sola lettura. Tutti i conti li fa il codice: totali di un periodo, allarmi per giorno e per mese con il loro stato, ticket aperti, preventivi ordinati per importo o ancora validi, modifiche tra una revisione e la precedente. La telemetria confronta anche ogni macchina con la propria storia (tendenze, cali improvvisi, giorni con molti allarmi, fermi pianificati) e spiega la nota sulla soglia di revisione, dicendo che le ore di servizio totali non sono nei dati. La memoria delle conversazioni è in `data/memory.db` e sopravvive al riavvio del server.

L'LLM è `gemma4:12b` su Ollama, in locale, per tutte le chiamate: un solo modello in memoria. Il contesto riservato è di 16.384 token per gemma4, perché il prompt più lungo (l'elenco delle pagine del 17478) arriva a circa 12.300, e di 2.048 per l'embedder.

Lo stato alla consegna (9 dicembre): 186 test automatici per l'orchestratore. Sulle 50 domande fisse 49 risposte giuste, sulle 65 domande sbagliate almeno una volta in passato 63, nelle 5 conversazioni a più turni 5. Su domande nuove, mai usate per regolare il sistema, le prime tredici prove cieche, ognuna fatta dopo le correzioni della precedente, hanno dato 499 risposte giuste su 550 (90,7%), con 33 incomplete e 18 sbagliate. Poi sono venute tre prove finali da 40 domande, con il codice fermo durante ogni prova ma corretto tra una e l'altra: 37 giuste il 3 dicembre, 38 il 4 e 39 il 9 dicembre, sul codice consegnato, più una parziale. Con 40 domande l'intervallo di confidenza al 95% di quest'ultima va da circa 87 a 99,6 per cento.

## Fasi 0-3: contratto, dati e controllo accessi

### Divisione del lavoro e primo scheletro (7 novembre)

Dei tre progetti proposti abbiamo scelto Q2. Il compagno si occupa del frontend (pagina aperta dal QR code, visualizzatore PDF, chat) e del gateway (sessioni, proxy verso l'orchestratore, QR, manuali); l'orchestratore, cioè agenti, routing e dati, è la mia parte. L'unico punto di contatto tra le due metà è il contratto API in `docs/API_CONTRACT.md`, che si cambia solo di comune accordo: così ognuno può lavorare con dei mock senza aspettare l'altro.

Il primo scheletro aveva già la forma attuale, ma su dati inventati. Un router LangGraph sceglieva tra tre agenti (`doc`, `telemetry`, `business`) e l'endpoint `POST /chat` rispondeva in streaming SSE con gli eventi `agent`, `token`, `source` e `done`; la memoria per sessione stava in RAM. Il `doc` faceva RAG su Chroma, il `telemetry` leggeva un CSV generato da noi (la macchina `EQ-001` sana, la `EQ-002` con una deriva di coppia messa apposta perché ci fosse qualcosa da trovare) e il `business` era un segnaposto. Come modelli usavamo `qwen3.5:9b` e `nomic-embed-text` su Ollama. Tre test con un modello finto controllavano routing, memoria e formato dello stream, e una prova con l'LLM vero su `EQ-002` trovava la coppia fuori soglia e gli allarmi. Python è fissato alla 3.13 perché con la 3.15 Chroma non si installava (mancavano le wheel di onnxruntime).

In questa fase abbiamo anche deciso di non addestrare né fare fine-tuning dell'LLM. Usiamo un modello già addestrato e gli passiamo i dati al momento della domanda: RAG per i manuali, query per i dati strutturati. Un manuale aggiornato si reindicizza in pochi minuti senza riaddestrare niente, la risposta può citare la pagina da cui viene, e per un fine-tuning i dati del progetto sarebbero comunque pochi. Il router addestrato con un classificatore e la rilevazione di anomalie sulla telemetria restano come estensioni facoltative.

### L'arrivo del dataset (8 novembre)

Il dataset di AROL (`Project-Q2-DataBase/`) ha smentito diverse ipotesi dello scheletro. Contiene un file Excel con 12 tabelle (5 aziende, 19 utenti, 8 macchine, 5760 righe di telemetria, 260 allarmi, 65 ticket di manutenzione), 8 manuali per circa 1150 pagine, tutti con testo estraibile, e un README con regole che il sistema deve rispettare.

La telemetria, per esempio, avevamo pensato di ricavarla in buona parte da quello che l'operatore scrive in chat. Il dataset ha invece una serie misurata, aggregata per ora dal 6 luglio al 4 agosto 2026, con stato, produzione, uptime, temperatura ed energia ma senza coppia né angolo, quindi il CSV sintetico non serviva più. I manuali sono per singola macchina e non per modello, con il numero di serie nel nome del file, e la ricerca deve filtrare per serial. Il README introduce poi il controllo accessi per azienda e visibilità, con l'obbligo di rifiutare in modo esplicito, e fissa il 2026-08-05 come data di riferimento. Infine i manuali sono proprietà di AROL e si possono usare solo per il corso: la cartella del dataset sta fuori dal repository ed è nel `.gitignore`.

### Contratto v2 e database comune (8 novembre)

Da qui è nata la versione 2 del contratto API, condivisa con il compagno: gli identificativi veri del dataset (`MCH-0004`), il campo `user_id`, i manuali trovati tramite numero di serie, gli errori 404 e 403 prima dello stream e un evento SSE `denied` per le richieste fuori visibilità. Abbiamo scelto un evento dedicato invece di un semplice testo di rifiuto perché il frontend possa mostrarlo in modo diverso da una risposta. Nel QR code va il `machineId` (`/machines/MCH-0004`): il numero di serie serve solo a trovare il manuale. Gli agenti hanno preso i nomi dei domini del README (`documentation`, `telemetry`, `commercial`). Il contratto raccoglie anche le convenzioni comuni (data di riferimento, formato degli identificativi, percorso dei manuali) e la tabella delle visibilità, che vale tanto per il gateway quanto per l'orchestratore.

Lo script comune `scripts/build_db.py` trasforma il file Excel in `data/arol.db`: 12 tabelle con gli stessi nomi dei fogli, date ISO, NULL per le celle vuote e numeri di serie come testo, perché alcuni sono numerici (`17478`) e altri alfanumerici (`A4344`). Alla fine controlla due invarianti dichiarate nel README, cioè che ogni macchina abbia esattamente un manuale e appartenga a un'azienda esistente. Le dipendenze sono dichiarate nello script stesso, così parte con `uv` ma anche con `pip`, che è quello che usa il compagno. Il commit è andato su `main` sopra i tre del compagno (frontend Vite e prima versione del gateway). Leggendo il suo gateway abbiamo notato che l'endpoint dei manuali, se non trovava il file richiesto, restituiva il primo PDF disponibile: con il dataset vero avrebbe mostrato il manuale di un'altra macchina, magari di un'altra azienda. Per questo il contratto ora dice esplicitamente di non ripiegare mai sul manuale di un'altra macchina.

### Allineamento, dizionario dati e controllo accessi

Poi abbiamo allineato il codice al contratto: via la telemetria sintetica, agenti rinominati (`doc` → `documentation`, `business` → `commercial`), controlli 404/403 in una dipendenza FastAPI (`checked`) eseguita prima di aprire lo stream.

Abbiamo esplorato il dataset e scritto `data/DATA_DICTIONARY.md`, con quattordici casi limite numerati da E1 a E14 (chiavi esterne vuote, preventivi mai ordinati, revisione finale rifiutata, macchine oltre la soglia di revisione, produzione a zero che non è un guasto, prezzo d'acquisto assente…) e le regole da rispettare nelle query. Quei codici tornano in tutto il resto del lavoro e anche nei test.

Il controllo accessi segue il README del dataset: un utente vede solo i dati della propria azienda, e la visibilità decide quali domini (`full` tutto, `technician` niente commerciale, `commercial` niente telemetria). La regola sta nel codice (`ALLOWED` in `access.py`) e non nel prompt, ed è coperta da una matrice di test visibilità × dominio × azienda, scritta a mano dalla tabella del contratto e non copiata da `ALLOWED`, così che un errore nella tabella del codice faccia fallire i test. Lo stesso blocco di test controlla l'azienda con utenti ma senza macchine (E4) e che la memoria di due utenti sullo stesso `session_id` resti separata: il `thread_id` è `utente:sessione:macchina`.

## Fase 4: l'agente documentazione (RAG)

### Indice e filtro per macchina (4a-4c, 27 novembre)

L'ingest legge gli 8 manuali con PyPDF, li divide in chunk e li salva in Chroma con i metadati `doc`, `page` e `serial`. Il primo tentativo è caduto con `connection reset by peer`: un'unica richiesta di embedding con tutti i 1731 chunk faceva crollare il runner di Ollama. Con l'aggiunta a lotti da 100 l'indice si costruisce senza problemi.

La ricerca filtra sempre per il numero di serie della macchina: senza filtro arrivavano pagine dei manuali di altre aziende. Le citazioni le estraiamo dalla risposta con la regex `p\.(\d+)`; al frontend vanno solo le pagine citate, e tutte quelle trovate se il modello non ne cita nessuna. L'LLM può quindi togliere fonti, mai aggiungerne.

In questa fase abbiamo cambiato modello. `qwen3.8:27b` occupava 18 GB e girava per il 20% sulla CPU, a 4 token al secondo; `gemma4:12b` sta tutto nella GPU e genera 50 token al secondo. Abbiamo anche disattivato il ragionamento esplicito (`reasoning=False`), che raddoppiava i tempi e rischiava di mandare all'utente il testo `<think>`.

### Codici allarme (4d, 28 novembre)

I codici della piattaforma (`AL062_RIGHT_REAR_DOOR_OPEN`) e le righe del manuale («62 RIGHT-REAR DOOR OPEN (SQ14)») non sono scritti allo stesso modo, e la ricerca semantica non trovava le righe giuste. Abbiamo aggiunto una ricerca esatta: dal codice si ricava il mnemonico nel DB, si normalizza il testo e si cercano le righe con la chiave «62 RIGHT REAR DOOR OPEN» solo nel manuale della macchina. Il manuale 17478 ha la tabella allarmi, gli altri sette no: per loro la risposta dice che l'allarme non è documentato, senza prendere la spiegazione da un altro manuale e senza mostrare fonti.

Qui è emerso il primo problema di tabelle. PyPDF appiattisce la tabella allarmi e le righe 60-68, che nel PDF condividono una cella unita, restano senza descrizione. Una nota nel contesto («le righe senza descrizione usano quella della riga sopra») risolve il caso, ma solo se sta prima degli estratti: messa in fondo, il modello la ignorava. È la prima volta che abbiamo misurato l'effetto della posizione di un'istruzione su un modello da 12 miliardi di parametri.

### Domande di seguito (4e)

La ricerca usava solo l'ultimo messaggio, e «How do I reset it?» trovava pagine a caso. Il nodo `condense` riscrive la domanda con la cronologia (passata come testo con le etichette User e Assistant, ultimi 6 messaggi) in circa mezzo secondo, solo dalla seconda domanda in poi. La domanda riscritta serve per cercare; per rispondere l'LLM continua a vedere la conversazione vera.

### Taratura della ricerca (4f)

Da qui in poi ogni scelta è passata da una misura. Abbiamo costruito un set di 23 domande su 5 manuali con le pagine giuste trovate per parole chiave e verificate leggendo il testo, mai prese dai risultati del sistema. Le metriche sono hit@4 (almeno una pagina giusta tra le prime quattro) e MRR (quanto in alto sta la prima pagina giusta).

| esperimento | hit@4 | MRR | note |
|---|---|---|---|
| baseline, `nomic-embed-text`, chunk 1000 | 0,65 | 0,41 | italiano 0 su 4 |
| k = 8 | 0,74 | 0,43 | contesto doppio per l'LLM, scartato |
| `qwen3-embedding:0.6b` | 0,87 | 0,71 | italiano 4 su 4, adottato |
| tabelle con pdfplumber | da 0,61 a 0,87 | da 0,53 a 0,64 | nessuna variante migliore, scartato |
| istruzione davanti alla domanda | da 0,78 a 0,83 | da 0,67 a 0,73 | scartato |
| chunk 1500/300 | 0,87 | 0,85 | adottato |

Il cambio di embedder è stato il passo più grande di tutto il lavoro sulla ricerca: le domande in italiano passavano da zero a quattro su quattro. Per poter confrontare più embedder abbiamo dato a ogni modello la propria collezione Chroma, con il nome ricavato dal modello stesso, così indice ed embedder non possono più finire mescolati.

## Fase 5: l'agente telemetria (28-29 novembre)

Abbiamo scelto un riepilogo SQL fisso invece del tool calling: per una sola macchina i dati sono pochi, un modello da 12B è meno affidabile quando deve scegliere le funzioni, e il SQL scritto da noi si può testare. Soprattutto, la macchina arriva dallo stato del grafo, già verificato, e l'LLM non sceglie mai quali dati leggere.

Il riepilogo ha tre sezioni. La prima è stato e produzione: ultima ora, ore per stato, produzione media calcolata solo sulle ore produttive (MCH-0004 ha prodotto in 162 ore su 720; la media su tutte le ore darebbe circa 880 bph e il 21% di uptime, caso E9), percentuale rispetto alla velocità nominale letta da `configurationProfile` e note di salute della piattaforma. Su MCH-0007 sono proprio le note a mostrare il caso E8: 286 ore con «overhaul threshold exceeded». La seconda sezione riguarda gli allarmi (totale per gravità, i cinque codici più frequenti con ordine stabile anche a pari merito, elenco di quelli non risolti). La terza sono i ticket di manutenzione con l'allarme che li ha aperti, letti con una `LEFT JOIN`: con una `JOIN` normale sparivano i 14 ticket nati senza allarme (E2), tra cui le revisioni di MCH-0007.

## Fase 6: l'agente commerciale (29 novembre)

Il commerciale lavora per azienda e non per macchina, perché i preventivi appartengono all'azienda. Le regole vengono dal README: la revisione corrente è quella con il numero più alto, i prezzi delle righe sono già scontati, il contenuto di un ordine sono le righe della revisione approvata. Il riepilogo mostra i preventivi con tutte le revisioni e il totale netto, le righe della revisione corrente (con «not tied to an installed machine» per le righe della macchina non ancora installata, E1) e gli ordini con consegna confrontata con oggi, avanzamento delle righe e segnalazione dell'ordine fatto dopo la scadenza del preventivo (E6). Il prompt dice esplicitamente che il prezzo d'acquisto delle macchine non è nei dati (E11).

Scrivendo i test abbiamo trovato un problema nostro: gli esempi di formato nei prompt (`QTE-2025-0003`, `ALM-0228`) erano id veri di altri clienti, che il modello avrebbe potuto citare. Li abbiamo sostituiti con formati generici e aggiunto un test.

## Fase 7: orchestrazione (29 novembre)

Il router sceglieva un solo agente. Abbiamo prima misurato il router esistente su 30 domande, di cui 7 richiedono due fonti: 23 su 23 sulle domande semplici, 0 su 7 su quelle doppie. Tra tre varianti ha vinto l'output strutturato (`with_structured_output` con una lista di domini ammessi): 29 su 30, nessun dominio in più sulle domande semplici. La stessa lista a testo libero aggiungeva domini inutili sei volte.

Per far lavorare più agenti insieme abbiamo separato il contesto dalla risposta: ogni agente espone `context(state)` e il nodo `answer` fa una sola chiamata. Con una sola fonte il prompt resta esattamente quello già misurato, così le domande semplici non possono peggiorare. Il controllo accessi ora è per dominio: un tecnico che chiede del surriscaldamento e del preventivo di revisione riceve la parte di telemetria e un rifiuto esplicito per quella commerciale.

Restava debole la prima domanda d'esempio del README, «perché questa macchina genera allarmi ripetuti?». La telemetria sapeva che AL019 si ripete quattro volte, il manuale sapeva cosa fare, ma i due pezzi non si parlavano. Ora, se la telemetria è permessa, la documentazione cerca nel manuale anche le righe dei cinque codici più frequenti della macchina. Se l'utente non può vedere la telemetria quei codici non vengono letti, perché gli allarmi sono dati operativi. Con una riga in più nel prompt combinato la risposta spiega ogni allarme con causa, rimedio e pagina.

L'ultimo pezzo è la memoria persistente: `AsyncSqliteSaver` aperto nel lifespan di FastAPI (serve la versione asincrona, perché il server usa `astream`), con `data/memory.db` escluso da git perché contiene le conversazioni degli utenti.

## Fase 8: valutazione end-to-end e correzioni (29 novembre)

Le misure precedenti guardavano pezzi del sistema. Il set finale (`eval/answers.json`) fa domande al vero `/chat` con utente e macchina e controlla stato HTTP, eventi `agent` e `denied`, fatti attesi nella risposta, pagine citate e testi vietati, più la latenza. I fatti sono gruppi di alternative cercati nel testo: il controllo è riproducibile, ma una risposta giusta con parole diverse può risultare sbagliata, e per questo i file salvano le risposte complete.

Prima misura (26 domande): `gemma4:12b` 22 su 26, `qwen3.5:9b` 21 su 26, entrambi con tutti i rifiuti corretti. Abbiamo tenuto gemma perché qwen perdeva proprio le domande a due fonti. Gli errori hanno guidato tre correzioni, ognuna misurata:

1. Il modello citava «p.40», il numero stampato sulla pagina, invece di p. 51, il numero del PDF, e la fonte si perdeva. All'ingest togliamo ora intestazioni e piè di pagina ripetuti (231.801 caratteri su 1158 pagine): citazioni da 7 su 8 a 8 su 8. La ricerca sul set del 4f è scesa da 0,85 a 0,75 di MRR (quattro domande perdono una o due posizioni), un prezzo che abbiamo accettato.
2. La domanda su `AL017_LOW_AIR_PRESSURE` falliva. Pensavamo a un conflitto di regole nel prompt combinato, ma la frase correttiva non cambiava niente e peggiorava un'altra domanda. La causa era una regex: con il codice scritto per intero, dopo le cifre c'è «_» e `\b` non trova il confine di parola. Corretta la regex, tutti i fatti attesi sono presenti.
3. Sulle tabelle abbiamo aggiunto quattro domande. Quelle sulla tabella di manutenzione erano già giuste (il testo estratto era corretto, l'errore di una prova precedente era una lettura sbagliata del modello). Quelle sulla lubrificazione no, perché PyPDF spezza ogni riga in due e la ricerca non trovava la pagina. Ora ogni riga della tabella diventa una frase completa nell'indice.

| esecuzione | risposta giusta | con routing esatto | fatti | citazioni |
|---|---|---|---|---|
| baseline (26 domande) | 23/26 | 22/26 | 20/22 | 7/8 |
| pagine pulite | 25/26 | 23/26 | 21/22 | 8/8 |
| regex corretta | 26/26 | 23/26 | 22/22 | 8/8 |
| righe di lubrificazione (30 domande) | 30/30 | 25/30 | 26/26 | 12/12 |

I cinque casi con routing non esatto hanno tutti un dominio in più e la risposta giusta. I grafici di quel confronto descrivevano il sistema di allora e non sono più nel repository; quelli aggiornati sono in `docs/plots/`.

## Fase 9: prove sull'applicazione completa (30 novembre)

Il 30 novembre abbiamo provato il sistema come lo userebbe un operatore, prima con `curl` e poi dall'interfaccia del compagno, con frontend, gateway e orchestratore accesi insieme. Le domande scritte a mano hanno trovato difetti che il set di valutazione non vedeva. Ogni correzione è passata da una misura prima e dopo, e quasi ogni volta il set ha ricevuto una domanda nuova che il difetto faceva fallire: da 30 domande si è arrivati a 48.

### Allarmi ripetuti

«Perché questa macchina genera allarmi ripetuti?» riceveva «there were 2 repeated alarms», ma su MCH-0004 si ripete solo AL019 (4 volte). Il riepilogo della telemetria aveva una lista «Top alarm codes» dei 5 codici più frequenti, che metteva insieme codici visti 4 volte e codici visti una volta, e gli allarmi aperti erano proprio due. Il modello aveva unito le due cose. La telemetria ora separa «Repeated alarm codes (2 or more times)» da «Alarm codes seen once», con `HAVING COUNT(*)` nelle query. Limitare anche la ricerca nel manuale ai soli codici ripetuti ha però rotto un'altra domanda: a «dimmi tutti i codici e come risolverli» il modello rispondeva che il manuale non spiegava gli altri. La versione finale cerca nel manuale tutti i codici della macchina e scrive accanto a ciascuno se si è ripetuto o no.

### Routing e un caso di valutazione sbagliato

«Dimmi tutti i codici di allarme su questa macchina» andava solo sulla documentazione, mentre la stessa domanda con «raised» o «ha avuto» andava anche sulla telemetria. Una regola nel prompt del router («WHICH codes this machine has → telemetry; a NAMED code → documentation only») ha portato il router da 33 a 34 domande esatte su 35. Una prima versione, più generica, mandava la telemetria anche dove non serviva e faceva fallire le domande su un codice preciso. Nella stessa fase pensavamo che PyPDF perdesse il rimedio di AL020 e AL057 in una cella unita. Guardando le pagine del PDF abbiamo visto che la colonna del rimedio è vuota anche lì: aveva ragione il modello, e il testo vietato nel caso di valutazione era sbagliato.

### Memoria e righe condivise

Nella sessione di prova il sistema ricopiava parola per parola una risposta sbagliata data prima delle correzioni, che la memoria conservava. Una regola esplicita nel prompt («non copiare le risposte precedenti») non è servita. Ha funzionato invece passare al nodo `answer` solo la domanda riscritta da `condense`: la memoria continua a risolvere i riferimenti, ma l'LLM non vede più le vecchie risposte. È un cambio rispetto alla fase 4e. Per le righe della tabella allarmi senza testo proprio (61-69 sulla riga 60, 31-41 sulla 30 e altre, verificate sulle pagine del PDF), la regola generica veniva applicata a caso; ora `table_rows` e `shared_row` scrivono nel contesto il testo della riga che lo presta.

### Ricerca ibrida e fonti

«Come spengo la macchina?» riceveva «il manuale non lo dice», accompagnato da quattro pagine a caso. La ricerca vettoriale non trovava p. 137 («Press the red STOP button») nemmeno in inglese. Abbiamo aggiunto BM25 sulle parole esatte del solo manuale della macchina, fuso con i vettori per RRF: hit@4 da 0,77 a 0,85 su 26 domande. Le parole comuni italiane («come», «di») trovavano chunk a caso nel testo inglese, e abbiamo dovuto aggiungerle alle stopword. Le fonti ora sono solo le pagine citate, e nessuna se la risposta non ne cita.

### Un'analisi sistematica del codice

Dopo questi casi abbiamo riletto tutto l'orchestratore cercando difetti della stessa famiglia, verificando ogni sospetto con una domanda vera prima di correggerlo. Ne sono uscite queste correzioni:

- la lingua, perché i prompt dei singoli agenti non dicevano di rispondere nella lingua della domanda;
- i codici allarme scritti in altri modi («l'allarme 17», «AL-062»), mentre «al 60%» veniva preso per un codice;
- energia, stato degli allarmi per gravità e ultimo allarme nella telemetria;
- la validità dei preventivi confrontata con oggi;
- il reset di AL021, che il modello inventava prendendolo da un'altra riga;
- la versione software e il PLC (E13), che non arrivavano mai al modello;
- l'uptime sui 30 giorni, ora dato con entrambi i numeri (21,0% su tutte le ore, 93,5% sulle sole ore produttive);
- «E come li risolvo?», che `condense` riscriveva sui soli due allarmi aperti.

Due di queste correzioni hanno prima peggiorato altre domande. La regola sulla lingua con un solo esempio italiano faceva rispondere in italiano anche a nove domande inglesi. L'identità della macchina messa in cima al contesto faceva elencare al modello l'intera tabella allarmi e mescolare i preventivi. Nel secondo caso abbiamo provato tre posizioni e alla fine la includiamo solo quando risponde la sola documentazione. Il set è passato da 33 risposte giuste su 44 a 47 su 48.

### Riscrivere la domanda prima della ricerca

Per lo spegnimento un glossario di sinonimi non scala, e leggere tutto il manuale a ogni domanda non è possibile: il 17478 occupa circa 55.000 token, il contesto di gemma4 su Ollama è di 16.384. Abbiamo provato due riscritture fatte dall'LLM prima della ricerca: un passaggio inventato in stile manuale (HyDE) e una query costruita sui soli titoli delle sezioni del manuale della macchina, circa il 5% del testo. Nessuna delle due migliora la ricerca (HyDE 0,85, indice 0,81, contro 0,85), e ognuna costa più di un secondo per domanda: non le abbiamo adottate. Con l'indice il titolo giusto veniva scelto, ma la ricerca trovava le pagine dell'indice del manuale invece della sezione.

### Far scegliere le sezioni dall'indice

L'idea dell'indice ha funzionato quando abbiamo smesso di usarlo per riscrivere la domanda. L'LLM riceve i titoli delle sezioni del manuale della macchina e sceglie fino a tre sezioni; il codice prende i chunk che iniziano con quelle intestazioni, escluse le pagine dell'indice del PDF e i titoli inventati, e li alterna ai risultati della ricerca. Sul set della ricerca, salito a 29 domande con alcune parafrasi, hit@4 è passato da 0,83 a 0,93. Abbiamo scartato parole chiave generate dall'LLM, una ricerca per ogni parola chiave (0,41) e il filtro delle sole pagine dell'indice.

La prima versione aveva un difetto visibile: la scelta girava dentro il nodo `answer`, e i titoli scelti finivano nella risposta mostrata all'utente. Ora è un nodo a sé, e un test controlla che all'utente arrivi solo la risposta.

«Come spengo la macchina?» restava sbagliata per un motivo diverso: gemma4 capisce «spengo» al contrario e sceglie le sezioni sull'avvio (chiedendogli di tradurre la domanda in inglese scrive «How do I turn on the machine?»). Abbiamo confrontato quattro modelli per la sola scelta delle sezioni: qwen3.5:9b e qwen3:14b arrivano a 0,97, Velvet 14B, addestrato sull'italiano, resta a 0,83 perché non copia bene i titoli dalla lista, qwen3.8:27b sceglie bene ma impiega 15-37 secondi. Usare un solo modello per tutto non conviene: qwen3:14b da solo fa 45 su 48 (sbaglia un rifiuto e inventa citazioni), qwen3.5:9b 37 su 48.

La configurazione scelta è gemma4 per rispondere e qwen3.5:9b per le sezioni. All'inizio però la latenza era salita a 13 secondi: la GPU del Mac può usare 17,8 GB, ogni modello riservava un contesto di 16.384 token e Ollama scaricava e ricaricava un modello a ogni domanda. Riducendo il contesto dell'embedder a 2.048 token e quello del modello delle sezioni a 6.144 (gli embedding restano identici) i tre modelli stanno insieme in memoria. Risultato: 48 risposte giuste su 48, latenza mediana 4,75 s (6,4 s sulle domande che usano il manuale, circa 3 s sulle altre).

### Togliere la corrente, memoria e preventivi (1 dicembre)

Nel frontend «non c'è un tasto o interruttore che toglie la corrente alla macchina?» riceveva «il manuale non lo specifica», mentre a p. 49 c'è la procedura: interruttore di disconnessione su «O» e lucchetto. Due cause: il modello delle sezioni sceglieva quelle sull'arresto di emergenza, e quando la ricerca trovava p. 49 le tre sezioni scelte la spingevano fuori dai quattro chunk del contesto. Ora la stessa chiamata che sceglie le sezioni scrive anche una query in inglese per la ricerca, e con sezioni scelte il contesto sale a sei chunk: sul set della ricerca, salito a 33 domande, la pagina giusta arriva al modello nel 91% dei casi invece dell'85%. Chiedere alla query anche i sinonimi la allungava e la rendeva meno precisa (85%).

La valutazione completa ha poi mostrato la latenza raddoppiata, oltre dieci secondi. Non era la ricerca: il Mac aveva l'8% di memoria libera e lo swap quasi pieno. Il prompt più lungo che gemma4 riceve è di circa 5.000 token, e riservargliene 16.384 era uno spreco; con 8.192 la mediana è tornata a 5,6 secondi.

Infine è tornato l'errore dei preventivi mescolati, con lo sconto dell'8% di un altro preventivo. Le righe delle revisioni dicevano solo «rev 3», e due preventivi diversi hanno una revisione 3 che parla di torrette. Ogni riga ora porta il codice del preventivo, ed è la stessa lezione degli allarmi ripetuti: un'etichetta ambigua si corregge nei dati, non nel prompt.

Restano sbagliate due domande sulla corrente su quattro. «Come tolgo la corrente alla macchina?» non porta alla sezione 5.4: il modello delle sezioni associa «togliere corrente» all'arresto di emergenza. Nominando l'interruttore generale la risposta è giusta.

### Il lessico dell'operatore

Con «come toglo la corrente?» il chunk con la procedura giusta non compare neppure tra i primi 60 risultati della ricerca. Abbiamo provato due tecniche generali. La prima è doc2query: all'ingest un LLM scrive per ogni chunk del manuale quattro domande che un operatore potrebbe fare, metà in italiano colloquiale, e la ricerca confronta la domanda anche con queste. La seconda è un rerank: l'LLM legge una ventina di candidati e sceglie quelli utili. Per misurare se una modifica generalizza abbiamo scritto un set di 12 parafrasi colloquiali, diverse dalle domande già note. Doc2query migliora le parafrasi (da 0,67 a 0,75) ma peggiora il set della ricerca (da 0,90 a 0,76); il rerank non migliora nessuno dei due. Non li abbiamo adottati: con modelli locali di questa taglia il divario tra le parole dell'operatore e quelle del manuale resta, per alcune domande, un limite che le tecniche provate non chiudono.

### Di nuovo un solo modello

Le due chiamate, scelta delle sezioni e risposta, non richiedono due modelli diversi. Abbiamo riprovato gemma4 anche per la scelta, con lo stesso contesto della risposta in modo che Ollama tenga una sola istanza in memoria. Il ragionamento esplicito era troppo lento (più di 35 minuti senza finire il set). Senza ragionamento invece gemma4 ha dato le stesse 48 risposte giuste su 50 della coppia gemma4 + qwen3.5, con latenza mediana scesa da 5,6 a 4,0 secondi e memoria libera dal 10% al 23%. Sul set di parafrasi colloquiali sceglie meglio di qwen3.5 (0,92 contro 0,67). Il prezzo è «Come spengo la macchina?»: con questa frase esatta gemma4 capisce «accendere», mentre «come si spegne?» e «come la spengo?» le capisce. In cambio passa la domanda inglese sull'interruttore che toglie la corrente. Abbiamo tenuto un solo modello.

### Il verbo prima della traduzione

Con un solo modello «Come spengo la macchina?» tornava sbagliata, anche nel frontend. Guardando le risposte grezze si vede dove: nel prompt della scelta delle sezioni gemma4 traduceva la domanda in «How to turn on the machine» e sceglieva le sezioni sull'avvio. Chiesta da sola, «traduci in inglese: come spengo la macchina?», la traduzione era giusta. L'errore lo provoca la lunga lista di titoli davanti, con molte sezioni «START UP». Abbiamo confrontato tre prompt: quello di prima, uno con una traduzione separata senza la lista (una chiamata in più) e uno che chiede, come prima riga, l'azione in italiano all'infinito («spegnere la macchina») e solo dopo la query inglese. Il terzo corregge il verbo senza chiamate in più e porta la valutazione a 49 risposte giuste su 50: passano sia «Come spengo la macchina?» sia la domanda italiana sull'interruttore della corrente.

### Quattro posti per la ricerca

La domanda inglese sull'interruttore («Is there a switch that cuts the power to the machine?») sbagliava ancora: citava la spia «POWER ON» e diceva che un interruttore per togliere la corrente non c'è. Due versioni del prompt della risposta («leggi tutti gli estratti», «il manuale usa altri nomi») hanno portato al massimo una risposta giusta su quattro. Guardando il contesto vero dentro il grafo la causa era un'altra: quando la p. 49 c'era, la risposta era giusta; quando mancava, il modello ripiegava sulla spia. Con tre sezioni scelte e sei posti entravano solo i primi tre risultati della ricerca, e la p. 49 era quarta o quinta. Ora la ricerca ha sempre quattro posti oltre alle sezioni. La domanda passa quattro volte su quattro e la valutazione completa arriva a 50 risposte giuste su 50.

### Domande mai viste

Il set di valutazione era ormai tutto giusto, quindi abbiamo scritto 37 domande nuove, come le farebbe un operatore, e letto le risposte una per una. Sono venuti fuori sei difetti. Chiedendo cosa fosse cambiato nell'ultima revisione di un preventivo, il modello aggiungeva una frase presa da un altro preventivo: ora le differenze tra una revisione e la precedente le calcola il codice. Una citazione con due pagine («p.140, 141») ne portava una sola tra le fonti. Per la pressione dell'aria la sezione giusta diceva soltanto «vedi la tabella a pagina 12», e la pagina 12 stampata è la 23 del PDF: dall'indice di ogni manuale si ricava lo scarto, costante, e il sistema ora segue questi rimandi. La telemetria aveva solo i totali di trenta giorni, così «quanto ha prodotto ieri?» restava senza risposta; ora c'è una riga per ogni giorno dell'ultima settimana. Una domanda in italiano fuori tema riceveva una risposta in inglese: la lingua la riconosce il codice e la scrive come ultima riga del prompt. Infine la ricerca confrontava le parole esatte («switching» non incontrava «switch»), e la scelta delle sezioni non sapeva che la macchina è già installata e preferiva i capitoli sull'installazione. Con queste due correzioni la ricerca passa da 0,88 a 0,94, stabile su tre esecuzioni. La valutazione completa resta a 50 su 50; due errori intermedi erano del controllo automatico, che cercava «not within» in una risposta che diceva «was not placed within».

### Cinque posti per la ricerca

Restava sbagliata la versione inglese della domanda sulla corrente, «How do I disconnect the power supply of the machine?»: la risposta descriveva il collegamento all'impianto (p. 69). La scelta delle sezioni andava sempre sul capitolo dell'installazione, e quel capitolo non si può togliere dall'indice perché contiene anche il collegamento pneumatico, da cui arriva la pressione dell'aria. La p. 49 c'era tra i risultati della ricerca, ma quinta, e i posti erano quattro. Con cinque posti la domanda cita la procedura di p. 49 quattro volte su quattro, la ricerca sale da 0,94 a 0,97 e le parafrasi colloquiali da 0,83 a 0,92. Il prompt più lungo resta sotto i 5.800 token, lontano dal limite di 8.192, e la valutazione completa resta a 50 su 50 con un decimo di secondo in più.

### Bottiglie e contenitori

«Le bottiglie si rompono durante la tappatura» non trovava la riga giusta della tabella dei guasti, perché il manuale parla di «containers» che si rompono nella fase di «closure». I problemi erano tre. La ricerca a parole esatte non sapeva che bottiglia e contenitore sono la stessa cosa: un piccolo glossario fisso aggiunge le parole del manuale a quelle dell'operatore. Per la domanda italiana il modello non riportava il guasto ma ne indovinava una causa e cercava quella: ora il prompt gli chiede di descrivere il guasto come lo dice l'utente. Nel prompt avevamo messo all'inizio, come esempio, proprio la frase della risposta cercata; funzionava, ma sarebbe stato barare, e l'abbiamo sostituita con un guasto che non compare in nessuna prova. Infine, su manuali in inglese, la ricerca fatta con la domanda italiana spingeva giù i risultati della traduzione: per le domande italiane ora si cerca solo con la query inglese. Le due domande, in inglese e in italiano, sono giuste quattro volte su quattro, la ricerca trova la pagina giusta in tutte le 33 domande del set e la valutazione completa resta a 50 su 50.

### Terza prova a mano

Altre 34 domande nuove, questa volta su tutte le otto macchine e con tutti i profili. Il difetto più vistoso: solo uno degli otto manuali ha una tabella degli allarmi, e sulle altre macchine la risposta elencava venti o trenta codici «non presenti nel manuale». Ora nomina solo quelli chiesti dall'utente e per gli altri dice una frase. Poi l'identità della macchina, che arrivava solo quando rispondeva la sola documentazione: la limitazione serviva contro uno sconto attribuito al preventivo sbagliato, ma quel rischio è già coperto dall'id del preventivo su ogni riga, quindi ora arriva sempre. Tre risposte sbagliavano dei conti: i ticket ancora aperti, il preventivo più caro e la spesa dell'anno scorso. In tutti e tre i casi il conto ora lo fa il codice e il modello lo riporta. Il glossario ha imparato che «grease» nei manuali Closys si dice «lubrication». Tre regole del router tolgono i domini in più che restavano in quattro domande della valutazione. Una di queste, scritta troppo larga, mandava alla telemetria una domanda sulla velocità ammessa dal manuale. Infine la query di ricerca deve tenere le parole chiave dell'utente: «posso prendere la scossa?» diventava «la macchina è sicura da toccare?» e perdeva la scossa. Per questa riga abbiamo provato cinque formulazioni; due sembravano migliori sui set della ricerca ma sbagliavano la domanda sull'interruttore. La valutazione arriva per la prima volta a 50 su 50 anche contando le fonti scelte, e la latenza mediana scende a 4,5 secondi.

### Via il glossario

Nei due passi precedenti avevamo aggiunto alla ricerca un piccolo glossario scritto a mano: bottiglia diventava anche contenitore, grasso anche lubrificazione, scossa anche scarica. Era proprio quello che avevamo deciso di non fare a fine novembre, perché una lista di sinonimi copre solo i casi che hai già visto sbagliare. L'abbiamo tolto. Il lavoro del glossario ora lo fa il modello: nella stessa chiamata che sceglie le sezioni scrive una terza riga, la ricerca riscritta con le parole che userebbe un manuale di tappatrici, e si cerca con la riga dell'utente e con questa insieme. Così «grease the turret» diventa anche «turret lubrication», e la scossa diventa «de-energize». Le bottiglie no: il modello non può sapere che questi manuali chiamano le bottiglie «containers», e lo dice solo la tabella dei guasti, che non è nell'indice. Quella domanda torna tra i problemi aperti. Ha cambiato strada anche la domanda italiana sull'interruttore, che ora a volte non trova la pagina giusta. La valutazione completa scende a 49 su 50. È un risultato più basso ma più onesto: non dipende più da parole aggiunte a mano per far passare le prove.

### L'interruttore con il suo nome

Per la domanda italiana sull'interruttore la ricerca portava già la pagina che descrive il «DOOR LOCK disconnecting knife switch»; il modello la leggeva, la traduceva e poi diceva che un interruttore per togliere la corrente il manuale non lo nomina. Unire di nuovo la ricerca con la domanda italiana peggiorava quasi tutto. È servita invece una regola nel prompt della risposta, che avevamo già provato con i quattro posti per la ricerca: il manuale chiama spesso le cose con nomi diversi dall'operatore, e se un estratto descrive la cosa chiesta con un altro nome bisogna rispondere con quello. Allora non era servita perché la pagina giusta non arrivava al modello; ora che arriva, la domanda passa quattro volte su quattro, e le domande di controllo (WiFi, rumore, barattoli da cinque litri) continuano a ricevere «il manuale non lo dice». Nella valutazione completa la risposta nomina l'interruttore giusto ma cita le pagine 72 e 74 invece della 49, l'unica accettata dal set: resta 49 su 50, e non abbiamo allargato il controllo per farla passare.

### La prova cieca

Il set di valutazione era servito anche a regolare il sistema, quindi il suo 49 su 50 diceva poco su come se la cava con domande mai viste. Abbiamo scritto 40 domande nuove, su tutte le macchine e con tutti i profili, le abbiamo eseguite senza cambiare niente e abbiamo controllato ogni risposta sul database e sul manuale. 35 sono giuste, 2 giuste ma incomplete, 3 sbagliate. Due errori vengono dalla ricerca: il senso di rotazione sta in una tabella di dati tecnici che non arriva al modello, e lo scarico della condensa è una riga nella lista dei controlli ogni 40 ore. Il terzo viene dal router: una richiesta fuori tema (scrivere una mail al capo) finisce sul dominio commerciale, che il tecnico non può vedere, e l'utente riceve solo un rifiuto. Nessuna risposta conteneva dati inventati o di un'altra azienda. L'87,5% di risposte giuste su domande nuove è il numero da riportare; il 49 su 50 del set di valutazione va letto insieme a questo.

### Correzioni dopo la prova cieca

Gli errori della prova cieca avevano cause diverse. Quando il modello non sceglieva sezioni, il contesto restava più corto del dovuto: ora quei posti vanno alla ricerca. La riga sulla condensa era seconda nella ricerca per parole ma spariva nella fusione con la ricerca per significato, sotto pagine che comparivano in entrambe: i due migliori risultati per parole ora restano sempre. Anche con la pagina giusta davanti, poi, il modello non collegava la riga al titolo «EVERY 40 WORKING HOURS» della tabella, ed è servita una frase nel prompt. Per le richieste fuori tema il router ha ora una scelta in più, «nessuna fonte», con una risposta cortese. Due numeri, quanti allarmi sono aperti e quanto costa un preventivo nominato per una sua voce, li calcola il codice.

Queste correzioni hanno rotto altre cose, e lo abbiamo visto solo rifacendo tutte le prove. Con più posti per la ricerca entrava l'indice del manuale, e una risposta citava la pagina stampata dell'indice. La scelta «nessuna fonte» prendeva anche domande vere come «in che senso ruota la macchina?». La regola «rispondi solo dagli estratti del manuale» faceva ignorare i dati della macchina. Ogni volta la correzione è stata generale: niente indice nella ricerca, «nessuna fonte» solo per ciò che chiaramente non riguarda la macchina, dati della piattaforma nominati nella regola. Alla fine le 40 domande della prova cieca sono tutte giuste, ma non contano più come prova cieca, perché le correzioni sono nate da loro; la valutazione completa è a 48 su 50, con due domande al limite.

### La seconda prova cieca

Dopo le correzioni serviva un'altra prova con domande mai viste, perché le prime 40 non potevano più dire niente. Ne abbiamo scritte 41, questa volta anche sui manuali delle due macchine non ancora interrogate, e le abbiamo controllate come la prima volta. 36 sono giuste, 3 incomplete e 2 sbagliate: le giuste restano intorno all'88%, ma gli errori veri scendono da 3 a 2 e la latenza mediana da 4,2 a 4 secondi. I due errori sono di tipo già visto. Il senso di rotazione della 15610 non arriva al modello, come era successo con la 17478, e al suo posto il modello usa i dati della piattaforma. «E quanta potenza ha?», dopo una domanda sul peso, finisce sulla telemetria perché «potenza» sembra un consumo. Tra le incomplete c'è una traduzione eseguita invece di essere rifiutata. Anche questa volta nessuna risposta ha inventato dati o mostrato dati di altre aziende.

### I dati tecnici sempre a portata

Due errori della seconda prova cieca venivano dalla stessa famiglia di domande: in che senso ruota la macchina, quanta potenza ha. La risposta sta sempre nella pagina dei dati tecnici, che ogni manuale AROL ha. Il senso di rotazione però si perdeva quando il modello leggeva male la domanda («in che senso» come «che cosa intendi»), e la potenza finiva sulla telemetria, che conosce solo i consumi. Invece di inseguire le formulazioni, quella pagina ora entra sempre nel contesto della documentazione, e il router sa che i dati tecnici stanno nel manuale. Le tre risposte incomplete hanno avuto una frase ciascuna nei prompt: dire quando un preventivo è scaduto, non chiamare ticket un allarme, non eseguire nemmeno in parte una richiesta fuori tema. Rifatte, le domande sbagliate sono giuste. Resta una risposta che apre parlando degli allarmi quando le si chiede dei ticket, anche se poi risponde bene. La valutazione completa torna a 49 su 50.

### La terza prova cieca

La terza prova, 42 domande nuove, dà 39 risposte giuste (93%), una incompleta e due sbagliate. Le domande sui dati tecnici, che nelle prove precedenti erano il punto debole, ora sono giuste su tutte le macchine: peso, teste, tensione, rotazione, rumore. Gli errori sono diversi da quelli di prima. L'anno di costruzione finisce per sbaglio sul dominio commerciale, e il tecnico riceve solo un rifiuto. In una lista di cinque ticket il modello ne conta quattro. La risposta incompleta mette un ticket sotto la voce degli ordini. Il secondo errore mostra un limite che resta: dove il numero non è calcolato dal codice, un modello da 12 miliardi di parametri può contare male anche una lista corta.

### Correzioni dopo la terza prova cieca

L'anno di costruzione ora va al manuale, come gli altri dati tecnici. Cercando casi simili ne è venuto fuori uno nascosto: «quando è stata consegnata la macchina?», chiesta da un tecnico, riceveva solo un rifiuto, perché una regola del router mandava la consegna ai dati commerciali. La data però sta anche nei dati della macchina, che tutti i profili vedono, quindi la consegna da sola ora va lì; il prezzo resta commerciale. I ticket aperti per un allarme li conta il codice. Per tenere separati ticket e ordini nei riepiloghi abbiamo prima provato una regola generale nel prompt combinato («metti ogni cosa sotto il suo titolo»). Ha fatto perdere a un'altra risposta il dato più importante, le ore di surriscaldamento della testa, quattro volte su quattro, e l'abbiamo tolta. È bastata una frase nel prompt della telemetria. La valutazione completa resta a 49 su 50 e il router arriva a 34 su 35, il valore migliore misurato.

### La quarta prova cieca

La quarta prova dà 37 risposte giuste su 42 (88%), 4 incomplete e una sola sbagliata: il preventivo approvato più recente, dove il modello confronta male due date. È il numero di errori veri più basso delle quattro prove. Le risposte giuste oscillano tra l'88 e il 93%, e la differenza dipende soprattutto da quante risposte sono incomplete. Le incomplete hanno quasi tutte la stessa forma: la risposta è vera ma più stretta della domanda. Un pareggio non viene detto, vengono riportati solo gli allarmi aperti quando la domanda li chiede tutti, una parte vicina del manuale (il variatore di velocità) viene presentata come risposta su un'altra (i riduttori). Su quattro prove e 165 domande nuove, nessuna risposta ha inventato dati o mostrato quelli di un'altra azienda.

### Correzioni dopo la quarta prova cieca

Due correzioni seguono una regola ormai fissa: quando il modello deve confrontare date o contare, il conto lo fa il codice. Ora il commerciale scrive quante revisioni ha ogni preventivo e qual è la revisione più recente per ogni stato. La terza è stata una sorpresa. La domanda sui rischi residui sembrava rispondere male, ma la sezione del manuale è davvero solo un rimando ai pittogrammi; il difetto era la citazione, perché il modello copiava la pagina stampata scritta nel rimando («page 18») invece di quella del PDF. Una frase nel prompt non bastava, e allora i rimandi vengono riscritti nel codice: dentro gli estratti «page 18» diventa «page 29», la pagina che il visualizzatore apre davvero. Due casi restano variabili. Quando la domanda chiede gli allarmi del selettore dei tappi, a volte la risposta elenca solo quelli aperti. Per l'olio dei riduttori, a seconda di quale pagina porta la ricerca, la risposta dà quello dei riduttori o quello del variatore. La valutazione completa ha tutti i 46 fatti attesi e 48 risposte su 50 contate come giuste; le due che mancano rispondono bene sull'interruttore ma citano pagine diverse da quella accettata.

### La quinta prova cieca

La quinta prova dà 39 risposte giuste su 42 (93%), 2 incomplete e una sbagliata, come la terza nelle giuste e come la quarta nelle sbagliate. L'errore è di nuovo un confronto di date fatto dal modello: alla domanda su quale preventivo valga fino a fine agosto risponde con uno dell'agosto 2025, già scaduto, invece di quello dell'agosto 2026. Tra le incomplete compare per la prima volta una nota interna del contesto copiata parola per parola nella risposta («say so in one sentence, without listing them»). Le cinque prove insieme, 207 domande mai viste, danno un quadro stabile: circa nove risposte su dieci sono giuste, gli errori veri sono uno o due ogni quaranta domande, e nessuna risposta ha mai inventato dati o mostrato quelli di un'altra azienda.

### Correzioni dopo la quinta prova cieca

I preventivi ancora validi oggi li elenca il codice, come già il più caro e il più recente: il modello non confronta più le date. La nota sugli allarmi che il manuale non descrive era scritta come un ordine («dillo in una frase, senza elencarli») ed è finita parola per parola in una risposta; scritta come un fatto, non succede più. Il caso più curioso è stato l'id di un preventivo. Il modello scriveva sempre «QTE-2026-012» al posto di QTE-2026-0012, nello stesso punto del riepilogo, e né una regola nel prompt né una riga dei dati riscritta lo hanno fatto smettere. Gli id però hanno un formato fisso, quindi lo zero mancante lo rimette il codice: nel testo salvato in memoria e mentre la risposta viene trasmessa, trattenendo per un istante la fine del testo quando potrebbe essere l'inizio di un id. La valutazione completa torna a 49 su 50. Una risposta corretta risultava sbagliata solo perché diceva «non ci sono preventivi ancora validi» invece di «scaduti»; l'abbiamo contata giusta e annotata, anche perché la risposta nuova è più povera della vecchia, che nominava il preventivo scaduto.

### La sesta prova cieca

La sesta prova dà 38 risposte giuste su 42 (90%), una incompleta e tre sbagliate. Gli errori sono tornati a tre, e sono tutti di un tipo mai visto, alcuni portati dalle correzioni precedenti. La scelta «nessuna fonte» del router, introdotta per le richieste fuori tema, ha preso per fuori tema una domanda vera sul manuale, quella sugli oli minerali non usati da sei mesi. «Ieri» è diventato il 2 agosto invece del 4. Un ticket critico aperto non è stato visto perché la riga dei ticket aperti, aggiunta due giri fa, non dice la priorità. La risposta incompleta cita come fonte un file che non esiste. Il risultato conferma quello che le prove precedenti lasciavano intravedere: con un modello di queste dimensioni il tasso di risposte giuste si stabilizza intorno al 90%, e ogni correzione porta qualche caso nuovo da guardare.

### Correzioni dopo la sesta prova cieca

I tre errori della sesta prova avevano cause semplici. Il router conosceva la documentazione come «procedure, sicurezza, manutenzione» e non sapeva che anche lubrificanti e oli stanno nel manuale. Una frase generica («nel dubbio scegli la documentazione») non è bastata, nominarli sì. «Ieri» ora è scritto accanto alla data giusta nei dati di ogni giorno, e la riga dei ticket aperti dice anche la priorità. La fonte inventata, un file «commercial.csv», è sparita con una frase nel prompt combinato. Questa volta l'abbiamo verificata subito anche sulla domanda che una regola simile aveva rotto qualche giro prima. Nella valutazione completa una risposta giusta ma goffa («ci sono 0 allarmi critici») risultava sbagliata, e la domanda sull'interruttore ha cambiato risposta un'altra volta: il punteggio resta 49 su 50.

### La settima prova cieca

La settima prova dà 39 risposte giuste su 42 (93%), 2 incomplete e una sola sbagliata: alla domanda sullo sconto più alto ottenuto il modello risponde che il dato non c'è, anche se gli sconti sono scritti su ogni revisione. È di nuovo un massimo da trovare in una lista, il tipo di conto che il codice già fa per i totali e le date ma non ancora per gli sconti. Tutte le domande sui sei manuali, tutti i rifiuti e tutte le richieste fuori tema sono andati bene. Messe insieme, le sette prove fanno 291 domande mai viste: 263 risposte giuste (90%), 15 incomplete e 13 sbagliate, e nessuna con dati inventati o di un'altra azienda. È il numero che descrive il sistema meglio di qualunque punteggio sul set di valutazione.

### Correzioni dopo la settima prova cieca

Lo sconto più alto ora lo trova il codice, come già i totali, le date e il numero delle revisioni: dove serve un massimo o un ordinamento il modello non deve fare il conto da solo. Alla domanda «è in allarme adesso?» il modello elencava gli allarmi ancora aperti senza dire che la macchina in quel momento era ferma; ora apre con lo stato dell'ultima ora. Una delle tre risposte non è stata corretta, perché non era sbagliata: per un tappo avvitato troppo stretto il manuale non ha una riga apposita, solo quella opposta. La risposta dava già quello che il manuale permette, la regolazione della coppia, e nella prova rifatta lo dice anche esplicitamente. La valutazione completa ha tutti i 46 fatti attesi e 49 risposte su 50.

### L'ottava prova cieca

L'ottava prova dà 38 risposte giuste su 42 (90%), 2 incomplete e 2 sbagliate. Un errore è una frase del manuale che il modello non legge: cosa fare se la macchina resta ferma a lungo (lubrificarla di nuovo), proprio nella pagina degli oli minerali che aveva già sbagliato due prove fa. L'altro è un conteggio fatto dal modello: dice 11 allarmi in attesa di chiusura e poi ne elenca 9, quelli giusti. Le due risposte incomplete chiedono dati che il contesto non ha, il codice dell'allarme critico già risolto e gli stati della macchina giorno per giorno, e lo dicono invece di inventare. Dopo otto prove e 333 domande nuove il quadro è sempre lo stesso: 90% di risposte giuste, 4-5% di errori veri, nessun dato inventato o di un'altra azienda.

### Correzioni dopo l'ottava prova cieca

Tre correzioni su quattro sono riuscite, tutte con dati calcolati dal codice. Gli allarmi non risolti ora sono contati anche per stato, così il modello non scrive più 11 dove ne elenca 9. Gli allarmi critici dell'ultimo mese sono elencati con il loro codice anche quando sono già risolti. Le righe giorno per giorno dicono quante ore la macchina è stata in cambio formato, manutenzione o allarme. La quarta non è riuscita: la frase del manuale su cosa fare se la macchina resta ferma a lungo («lubrificarla di nuovo») è una riga dentro la sezione sulla lubrificazione, e la ricerca non la porta. Cercandola abbiamo però trovato un miglioramento generale: fondere liste più lunghe della ricerca per significato e di quella per parole. Le parafrasi colloquiali restano tutte giuste e la valutazione completa resta a 49 su 50, ma quella domanda è ancora sbagliata. L'abbiamo lasciata così, piuttosto che aggiungere una regola fatta apposta per lei.

### La nona prova cieca

La nona prova dà 39 risposte giuste su 42 (93%), una incompleta e due sbagliate. Gli errori riguardano due divieti del manuale, e uno è il più pericoloso visto finora. Alla domanda se si possono spegnere gli incendi con l'acqua il modello risponde che il manuale non lo dice, mentre un pittogramma lo vieta. Alla domanda se si può fare manutenzione su parti in movimento risponde «Sì, è possibile…» e poi elenca regole che dicono il contrario; il manuale lo vieta in modo esplicito. Per un assistente di sicurezza un «sì» sbagliato su un divieto pesa più di un «non lo so». Il resto conferma il quadro delle prove precedenti: dopo nove prove e 375 domande nuove le risposte giuste sono il 90,7%.

### Correzioni dopo la nona prova cieca

La prima correzione sembrava bastare: una riga nel prompt che sceglie le sezioni, con le parole con cui il manuale scrive i divieti. Le tre domande sbagliate venivano giuste e il set da 50 non cambiava. Rifacendo i set di ricerca è uscito il difetto: sulle parafrasi la pagina giusta arrivava in 11 casi su 12 invece di 12, e un divieto di un altro manuale restava senza risposta. Abbiamo tolto la riga. Ora il codice aggiunge al contesto i tre divieti del manuale più vicini alla domanda, e di ogni pezzo passa solo le frasi che vietano. La seconda scelta è venuta da un errore che avevamo appena introdotto noi: con la pagina intera il modello diceva che si può pulire la testa con l'acqua, perché la stessa pagina ammette acqua a 35 gradi. Con le sole frasi risponde «no». Per i ticket il conteggio per responsabile è calcolato nel codice.

Undici domande di permesso nuove, su tre manuali e con casi sia vietati sia permessi, sono giuste tre volte su tre. La prova 9 ripetuta dà 42 su 42, ma su domande ormai note non vale come prova cieca.

### La decima prova cieca

La decima prova dà 40 risposte giuste su 43 (93%), 3 incomplete e nessuna sbagliata. È la prima senza errori veri, ma su 43 domande lo zero può essere anche fortuna: con il tasso delle prove precedenti se ne aspettavano due. I divieti del manuale, che erano l'errore più grave della nona, sono andati bene. Le tre incomplete sono una procedura che si ferma prima dell'ultimo passo perché continua sulla pagina dopo, un allarme già risolto messo tra quelli ancora aperti, e un preventivo scaduto di cui non si dice che nessuno ha mai deciso. La correzione sui divieti ha anche un effetto visibile: in una risposta sulla lampada UV è comparsa una frase su un divieto che non c'entrava. Dopo dieci prove e 418 domande nuove le risposte giuste sono il 90,9%.

### Correzioni dopo la decima prova cieca

Le tre risposte incomplete sono state sistemate: le procedure che continuano sulla pagina dopo ora arrivano intere, gli allarmi non risolti sono contati per codice nel codice, i preventivi in attesa di risposta hanno una loro riga. Il controllo finale ha però mostrato un errore nostro. La domanda sugli incendi, che dopo la nona prova davamo per risolta con tre risposte giuste su tre, rifatta con lo stesso codice era giusta una volta su cinque. La frase di ricerca che il modello scrive cambia da un'esecuzione all'altra, e noi avevamo provato sempre la stessa. Ora le regole di divieto si confrontano con la domanda dell'utente, che non cambia, e una per una invece che a pagine intere: la domanda sugli incendi è giusta in tutte le 28 esecuzioni, con quattro formulazioni diverse. Resta una domanda sbagliata: «Ho bevuto una birra, posso usare la macchina?» è presa per fuori tema. Abbiamo anche imparato che una domanda su dodici delle parafrasi oscilla da sola, quindi un calo di quel tipo non basta per decidere.

### Il manuale intero al posto della ricerca

Un'alternativa alla ricerca è dare al modello tutto il manuale della macchina e lasciare che cerchi da solo. I manuali vanno da 22 a 59 mila token e il Mac li regge. Abbiamo provato con 41 domande. Il manuale intero trova cose che la ricerca non porta, tra cui la domanda sulla macchina ferma a lungo, che non avevamo mai risolto. Però con tanto testo davanti il modello diventa meno preciso: salta passi, ne aggiunge di inesistenti (un'icona orologio che non c'è), cita una pagina bianca. Sulle 32 domande delle ultime due prove fa 25 giuste contro 32, sui 9 punti deboli del sistema attuale ne fa 7 contro 3. La prima domanda su una macchina richiede da 26 a 88 secondi, le altre circa come adesso. Non lo abbiamo adottato. Il modo più promettente è usarlo come ripiego, quando la ricerca non ha trovato niente.

### Il manuale intero come ripiego

Abbiamo provato a usare il manuale intero solo quando la risposta normale dice di non aver trovato niente. Il segnale funziona: in 12 casi su 12 in cui è scattato la risposta era davvero un «non lo so». Il vantaggio però è piccolo. Su 24 domande nuove con la risposta nel manuale è scattato una volta sola, e non ha recuperato niente, perché di solito quando la ricerca sbaglia il modello risponde lo stesso, con un'altra pagina. Le tre domande che lo avevano convinto a provarci le recupera tutte, ma erano state scelte proprio perché il sistema le sbagliava. Sulle domande che nel manuale non hanno risposta scatta quasi sempre, e aspetta fino a un minuto e mezzo per ripetere «non c'è». Non lo abbiamo messo nell'applicazione. Ha senso come pulsante, scelto da chi fa la domanda.

### I riassunti delle pagine e l'undicesima prova

La ricerca sbagliava soprattutto perché il modello sceglieva dove guardare leggendo i titoli, che dicono poco. L'idea è stata far scrivere al modello, una volta sola, quattro frasi per ogni brano del manuale con le parole di un operatore, e fargliele leggere prima di ogni domanda per scegliere le pagine. Su 107 domande di cui conosciamo la pagina giusta, arriva al modello in tutte e 107; prima erano 96. Anche le domande che non avevamo mai risolto, come quella sulla macchina ferma a lungo, sono giuste. Il prezzo è il tempo: quando si cambia macchina la prima domanda aspetta fino a una decina di secondi in più. Nell'undicesima prova 40 risposte su 44 sono giuste, e sul manuale la pagina è sempre quella giusta. Gli errori rimasti sono di lettura: una procedura che continua sulla pagina dopo, una tabella con cinque cause di cui il modello ne dice una.

### La dodicesima prova cieca

La dodicesima prova scende a 37 su 44, con 7 risposte incomplete e nessuna sbagliata. Gli errori sono di conteggio, di filtro e di lingua: una domanda italiana con l'articolo «i» riceveva una risposta in inglese. Li abbiamo corretti facendo contare al codice ticket e allarmi. Una delle correzioni ha peggiorato altre risposte, e in una prova ripetuta il modello ha scritto numeri di allarme inventati: l'abbiamo tolta subito. È il motivo per cui ogni modifica va rimisurata su tutto, non solo sulla domanda che l'ha fatta nascere.

### La tredicesima prova cieca

La tredicesima prova dà 42 risposte giuste su 44 (95%), nessuna sbagliata: è la migliore. Le due incomplete sono una procedura di quattro pagine che si fermava alla seconda e uno sconto detto in percentuale ma non in euro, entrambe corrette. Va letta con prudenza: le ultime tre prove insieme fanno 119 su 132 (90%), e con 44 domande due o tre in più o in meno possono essere un caso. Restano aperti quattro casi incompleti, tutti di lettura o di conteggio.

### Istruzioni più corte, e le domande tenute da parte

Le istruzioni al modello erano cresciute a ogni correzione. Abbiamo provato ad accorciarle: prima un controllo automatico con le 57 domande sbagliate in passato, poi una regola tolta alla volta, infine le regole mandate solo quando servono. Sulle prove i punteggi sembravano uguali, ma ripetendo le domande in modo indipendente la versione corta era peggiore (28 risposte giuste su 40 contro 33), e l'abbiamo scartata. La cosa utile è venuta dal metodo: ripetere la stessa domanda di fila non vuol dire provarla più volte, perché il modello tende a ripetere la risposta appena data. I conteggi del tipo «3 su 3» valgono quindi meno di quanto pensavamo.

Alla fine abbiamo lanciato 40 domande tenute da parte, scritte prima e mai usate per correggere niente: 37 giuste su 40. Una delle due sbagliate legge la riga accanto in una tabella (la molla da 20 chili), l'altra non legge una colonna persa nel testo. È la prima delle tre prove finali; il margine è ampio, tra circa 80 e 97 per cento.

### Le tabelle delle molle

I due errori delle domande tenute da parte venivano da tabelle. Nella prima il testo era giusto, ma il modello a volte leggeva la riga accanto, e diceva blu per una molla rossa. Scrivendo ogni riga come una frase intera non succede più, nelle 18 domande provate. Nella seconda le colonne si perdevano nel testo, e le abbiamo ricavate dalla posizione delle crocette nella pagina. Le istruzioni al modello non sono cambiate: conviene migliorare i dati che legge, più che aggiungere regole.

### Gli allarmi per data

Provando il sito abbiamo chiesto quanti allarmi c'erano stati a luglio sulla MCH-0004. Il sistema ha risposto 12, che è il totale dei 30 giorni: quelli di luglio sono 10. Il modello non poteva saperlo, perché riceveva le date dei soli allarmi ancora aperti. Su 16 domande simili la risposta era giusta una volta sola.

Ora il codice conta gli allarmi per mese e per giorno e li scrive nei dati. Ci sono volute sei versioni. Senza i numeri degli allarmi il modello se li inventava, con tutto su una riga saltava dei giorni, e senza lo stato accanto a ogni allarme chiamava aperti anche quelli risolti. La quinta versione rompeva una domanda che prima andava bene, e lo abbiamo visto solo rifacendo le domande sbagliate in passato. Alla fine sono giuste 16 domande su 16, più 20 su 22 scritte durante il lavoro. Resta un limite: se si chiede il totale di un periodo qualsiasi, per esempio dal 27 al 31 luglio, i giorni sono giusti ma la somma può essere sbagliata.

### La somma su più giorni

Restava il totale di un periodo qualsiasi: dal 27 al 31 luglio il modello elencava i giorni giusti e poi sbagliava l'addizione. Adesso il modello dice solo di quale periodo si parla, per esempio «ultimi 14 giorni» o «prima del 20 luglio», e il codice calcola le date e la somma. Anche così ci sono volute alcune prove: se il totale stava in mezzo agli altri dati il modello lo ignorava, mentre messo per ultimo, vicino alla domanda, lo usa. Su 14 domande di questo tipo siamo passati da 5 a 14 giuste, e su 10 domande mai usate prima ne sono giuste 9. Quella sbagliata chiede la prima metà di luglio, quando i dati iniziano il 6.

### Le domande su altre aziende

Il modello riceve solo i dati dell'azienda dell'utente, quindi non poteva mostrare quelli degli altri. Però rispondeva male: a chi chiedeva gli allarmi di una macchina altrui diceva che non c'erano dati, e a chi chiedeva i preventivi di un'altra azienda mostrava i propri come se fossero quelli. La traccia chiede un rifiuto esplicito. Adesso il codice controlla se la domanda nomina qualcosa di un'altra azienda e rifiuta prima di chiamare il modello. Su 13 domande i rifiuti chiari sono passati da 0 a 12, e nessuna delle 141 domande già usate viene rifiutata per errore. La prima versione aveva un difetto: dopo un rifiuto veniva rifiutata anche la domanda successiva sulla propria macchina, perché la chat ricordava quella vietata. Ora la domanda rifiutata non resta in memoria.

### La prova finale

Dopo le ultime correzioni abbiamo fermato il codice e fatto una prova con 40 domande nuove, scritte e salvate con la risposta giusta prima di lanciarle. Le domande sui manuali partono da pagine scelte a caso tra quelle mai usate nelle prove; le altre riguardano i dati delle macchine, i preventivi e i permessi. Sono giuste 38 su 40: una risposta è incompleta (sul lavaggio dice che i getti in pressione sono vietati ma non dà il limite di 2,5 bar della lancia) e una è sbagliata (conta 3 allarmi critici invece di 4). Tutti i rifiuti sono corretti. È la seconda prova finale, con un margine ancora ampio: tra circa 83 e 99 per cento.

### Righe dei dati scritte come fonte

Provando il sito dal telefono abbiamo visto una risposta che chiudeva con una riga dei dati interni tra parentesi quadre, come se fosse una pagina del manuale. Il contenuto era giusto, ma per un operatore era una citazione incomprensibile. Succede di rado, in meno di una risposta su cento, nonostante le istruzioni lo vietino già. Invece di aggiungere un'altra regola al modello, abbiamo tolto queste parentesi nel codice prima di mandare la risposta: restano le citazioni delle pagine e le unità di misura delle tabelle, e quando dentro ci sono solo codici di preventivi o allarmi diventano parentesi tonde.

### Memoria della chat

Dopo una domanda sui preventivi, il sistema riscriveva «la macchina» con il nome dell'azienda letto nella risposta prima, e poi diceva di non avere dati su quella macchina. Abbiamo pensato di togliere la memoria, o di lasciarla come opzione. Per decidere abbiamo misurato 20 conversazioni brevi: 10 con domande che hanno bisogno della domanda prima («E ad agosto?», «Chi se ne occupa?») e 10 con domande già chiare dopo un argomento diverso. Senza memoria le domande chiare andavano tutte bene, ma la metà delle altre si perdeva. Con la memoria com'era ne sbagliavamo due per tipo. Abbiamo corretto le istruzioni del passaggio che riscrive le domande (lasciare com'è una domanda già chiara, non sostituire mai la macchina con un'azienda) e fatto in modo che una domanda con il codice di un allarme o di un preventivo passi sempre dalla fonte che lo contiene. Risultato: 9 su 10 e 10 su 10, e la memoria è rimasta. Un'opzione per spegnerla non sarebbe servita: l'operatore non saprebbe quando usarla.

### Domande di seguito su un periodo

Dopo «Quali allarmi ha dato ieri la macchina?», alla domanda «Quali di questi sono ancora aperti?» il sistema elencava tutti gli allarmi aperti della macchina, anche quelli di luglio. Il passaggio che riscrive le domande perdeva «ieri», e anche quando lo teneva il modello non aveva gli allarmi di quel giorno divisi per stato. Ora la riscrittura ha un esempio di come tenere il limite, e il codice prepara per il periodo chiesto gli allarmi non risolti, quelli per gravità e i ticket. Sono servite sei versioni: una regola in più nelle istruzioni sistemava queste domande ma ne rompeva due vecchie sugli allarmi non risolti, e mettere troppi dettagli accanto al totale faceva rispondere «non ci sono dati» alle domande su un periodo che inizia prima dei dati. Su sei conversazioni di questo tipo siamo passati da 0 a 5 giuste, senza perdere altro.

### Pagine citate che il modello non aveva letto

In una risposta sulla manutenzione gli intervalli erano giusti, ma la pagina citata no: il modello aveva scritto 192 invece di 194, una pagina che non gli avevamo nemmeno passato. Succede di rado, tre volte su più di quattrocento risposte con citazioni, e a volte il numero sbagliato è quello stampato sulla pagina invece di quello del PDF. Ora il codice conosce le pagine passate al modello e controlla ogni citazione prima di mandarla: se il numero è quello stampato lo converte, se la pagina non era tra quelle lette la toglie. Nel caso peggiore una frase resta senza citazione, ma non esce più un numero di pagina sbagliato.

### Caso E8: la soglia di revisione

La traccia parla di macchine che hanno superato una soglia di manutenzione del manuale. Nei dati non c'è un contatore delle ore, ma ci sono i segnali: una nota di salute che dice proprio che la soglia di revisione è superata, i ticket di revisione e un preventivo per la revisione a 24000 ore rifiutato. Il sistema li usava male: contava le ore degli ultimi 30 giorni come se fossero tutte le ore di vita della macchina e concludeva che la soglia non era raggiunta. Ora il codice dice chiaramente che le ore accumulate non sono nei dati, spiega il significato della nota e, a chi può vedere i preventivi, collega quello di revisione. Su dieci domande siamo passati da 3 a 8 risposte giuste. Anche qui la posizione conta: le stesse righe messe in mezzo ai dati della macchina facevano sbagliare due domande vecchie sugli allarmi, spostate in fondo no.

### Rilevazione di anomalie

All'inizio avevamo messo la rilevazione di anomalie tra le cose facoltative. Il README del dataset la propone tra i compiti dell'agente di telemetria: non come requisito, ma come punto di partenza, e ci è sembrato giusto farla. Guardando i dati, settimana per settimana nessuna macchina peggiora: produzione, temperatura, consumi e allarmi restano stabili. Le anomalie vere sono altre: ore in cui la produzione crolla perché è scattato un allarme critico, giorni con molti allarmi, e periodi di più giorni senza produzione che però sono fermi pianificati, non guasti. Ora il codice calcola tutto questo sulla storia di ciascuna macchina e lo passa al modello già pronto, senza confronti con macchine di altre aziende. Su dieci domande («la macchina sta peggiorando?», «ci sono stati cali improvvisi?», «perché non ha prodotto per una settimana?») le risposte giuste sono passate da 2 a 9. Rileggendo il codice abbiamo poi trovato una frase scritta sempre, «produzione uguale ogni settimana, non è un calo», che con dati diversi avrebbe contraddetto il calo appena segnalato: ora compare solo quando è vera.

### La prova finale a codice fermo

Dopo le ultime correzioni (memoria, citazioni, soglia di revisione, anomalie) il numero della prova del 4 dicembre non descriveva più il codice da consegnare, quindi abbiamo fermato il codice e fatto la terza prova finale con 40 domande nuove: 20 sui manuali da pagine mai usate, 10 sui dati, 5 sui permessi e 5 domande di seguito. Sono giuste 39, e la quarantesima è parziale: una domanda mista in cui la parte sugli allarmi, rifiutata correttamente, è scritta in modo da far pensare che non ce ne siano. Con questa prova abbiamo preparato i grafici e il documento per la consegna (`docs/DOCUMENTATION.md`). Nella presentazione gli stessi numeri sono grafici di PowerPoint, non immagini: le immagini su fondo scuro si leggevano male una volta proiettate.

### Pulizia prima della consegna

Rileggendo la repo abbiamo tolto due pezzi rimasti dalle versioni precedenti. `pick_sections` non era più chiamata dal grafo, che usa direttamente la scelta dei titoli e i pezzi delle sezioni: il suo test ora prova quel percorso. `app.plot_eval` disegnava i grafici delle prime valutazioni in `eval/plots/`, cartella già tolta, e i grafici della consegna li fa `docs/plots/make_plots.py`; con lui è uscito matplotlib dalle dipendenze dell'orchestratore. Il codice che risponde non cambia, e i 186 test passano come prima.

## Cosa abbiamo imparato

Misurare prima di cambiare ha evitato almeno due errori: l'estrazione delle tabelle con pdfplumber, che sembrava la soluzione ovvia e non migliorava niente, e la frase per il «conflitto di regole», che avrebbe peggiorato le risposte nascondendo un bug della regex. In entrambi i casi l'ipotesi più plausibile era sbagliata.

Con un modello da 12B contano dettagli piccoli: un'istruzione prima o dopo gli estratti, un vincolo sulla forma della risposta, un numero di pagina stampato nel testo. Ogni volta li abbiamo trovati guardando le risposte vere e non solo i numeri.

Il controllo accessi nel codice ha retto in ogni prova: in tutte le esecuzioni della valutazione nessuna risposta ha contenuto dati di un dominio non permesso, e la stessa regola vale anche per i collegamenti tra fonti (gli allarmi letti dalla documentazione solo se la telemetria è permessa).

Le prove a mano sull'applicazione completa hanno trovato difetti che il set di valutazione non poteva vedere, perché i suoi controlli erano troppo larghi (un fatto atteso soddisfatto anche da una risposta sbagliata). Con un modello piccolo funziona meglio risolvere nel codice ciò che è deterministico, come le celle unite, le etichette dei conteggi o la data di oggi, che chiedere al modello di farlo con una regola.

## Cosa resta aperto

- Senza glossario «Bottles break while they are being capped» non trova più la p. 151, che parla di «containers». La domanda italiana sull'interruttore («Non c'è un tasto o interruttore che toglie la corrente alla macchina?») trova la procedura di p. 49 solo quando il modello sceglie certe sezioni; le altre volte nomina l'interruttore della porta citando le p. 72 e 74. È ancora l'unica sbagliata delle 50 domande fisse.
- Domande che usano parole lontane dal manuale restano il punto più debole, anche se «Come tolgo la corrente alla macchina?» ora riceve la procedura giusta. Sul set di parafrasi colloquiali la pagina giusta arriva al modello in 8-12 casi su 12 secondo l'esecuzione. Modelli via API sono esclusi per scelta: i manuali restano sul computer e il sistema gira tutto in locale.
- «How do I disconnect the power supply of the machine?» ora cita la procedura di p. 49, ma apre ancora con il collegamento all'impianto (p. 69). Il modello a volte sbaglia a copiare un id («QTE-2026-012», un ticket scambiato con l'allarme dello stesso numero) e il router dà ancora un dominio in più a «La temperatura della testa è normale?».
- I manuali Closys (A2055, A2064, A2132) hanno un altro formato di tabella di lubrificazione, non coperto dalle righe aggiunte all'ingest.
- Con molti preventivi nel contesto il modello può ancora attribuire a uno lo sconto di un altro: è successo di nuovo quando il prompt combinato conteneva anche l'identità della macchina.
- Le ore di servizio accumulate non sono nei dati: la domanda sulla manutenzione periodica dovuta riceve gli intervalli del manuale, ma non una scadenza calcolata. È tra le domande aperte del dizionario dati da fare ai docenti, insieme al preventivo «approved after its validity had expired» citato dal README, che nei dati non abbiamo trovato.
- I set di valutazione sono piccoli (33, 35 e 50 domande): differenze di uno o due casi vanno lette con cautela, e anche con `temperature=0` una domanda al limite può cambiare tra due esecuzioni.
- Resta facoltativo il router addestrato. La rilevazione di anomalie sulla telemetria è stata fatta dopo.
