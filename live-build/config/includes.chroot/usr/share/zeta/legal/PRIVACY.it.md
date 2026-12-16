# ZETA RAYS OS: che cosa esce dal tuo computer

Questo documento dice, senza giri di parole, quali dati lasciano il computer
quando usi ZETA RAYS OS, verso chi vanno e come fermarli.

## La regola

**ZETA RAYS non raccoglie nulla.** Non c'è telemetria, non c'è un server di
ZETA RAYS a cui il sistema manda statistiche, segnalazioni di errore o
abitudini d'uso. Il sistema non ha un account e non chiede di registrarsi.

Ciò che esce dal computer esce solo per fare una cosa che hai chiesto tu, e
qui sotto c'è l'elenco completo.

## 1. Aggiornamenti del sistema

**Dove**: `deb.debian.org`, `security.debian.org` e i loro mirror.
**Quando**: quando controlli gli aggiornamenti o installi programmi
(Impostazioni › Aggiornamento software, Synaptic, oppure `apt`). Su un sistema
installato anche una volta al giorno per gli aggiornamenti di sicurezza
automatici (attivi dopo l'installazione), e una volta a settimana se attivi il
promemoria degli aggiornamenti. Mai nella sessione live, se non lo chiedi tu.
**Che cosa**: quali pacchetti chiedi. Il tuo indirizzo IP è visibile al
server, come per qualunque scaricamento.
**Gli aggiornamenti di ZETA RAYS** arrivano da `zetarays.org/apt` allo stesso
modo e negli stessi momenti: prima di ogni controllo dei pacchetti il sistema
chiede a quell'indirizzo se l'archivio di ZETA RAYS c'è (una sola piccola
richiesta, senza dati su di te o sul computer) e lo usa solo se risponde.
**Si può evitare**: sì. Disattiva "Installa automaticamente gli aggiornamenti
di sicurezza" in Impostazioni › Aggiornamento software, e non aggiornare. È
sconsigliato: gli aggiornamenti portano le correzioni di sicurezza.

## 2. Assistente ZETA

**ZETA usa solo modelli di AI che funzionano sul tuo computer.** Da ZETA
RAYS 2.5 nel sistema non ci sono servizi di AI online: nessun modello remoto
di nessuna azienda, nessuna chiave API e
nessun ripiego sul cloud quando il modello locale è occupato o ha poca
memoria (in quel caso ZETA usa un modello locale più piccolo, oppure te lo
dice). Domande, risposte, conversazione, le cose che chiedi a ZETA di
ricordare, la tua voce e i tuoi file non escono mai dal computer. Funziona
anche senza rete.

Il modello gira in Ollama, che ascolta solo su `127.0.0.1` (questo computer)
e ha le sue funzioni cloud spente (`OLLAMA_NO_CLOUD=1`): i modelli "cloud" di
Ollama, che girerebbero su ollama.com, non si possono usare, e ZETA li
rifiuta.

Dalla 4.5 il modello lo fa girare ZETA CORE, solo per il tuo utente, su un
canale privato di questo computer (un file che solo il tuo account può aprire,
senza nessuna porta di rete); se ZETA CORE non può partire risponde Ollama.
Per rispondere prima dopo una pausa, ZETA CORE tiene sul disco l'inizio della
conversazione che ha già letto: solo le istruzioni di ZETA, mai le tue domande
o le risposte, in una cartella che solo il tuo account può aprire
(`~/.cache/zeta/engine`). Colibri, il motore sperimentale per i modelli
grandi, ascolta solo su `127.0.0.1` con una chiave che solo il tuo account può
leggere, e ZETA non gli manda nulla se la porta non appartiene al tuo account.

**Scaricare un altro modello (solo se lo chiedi tu).** *Impostazioni › AI ›
Scarica un modello* prende i file del modello da `registry.ollama.ai` (la
libreria di Ollama). Parte solo il nome del modello, come in ogni download. I
modelli inclusi nell'immagine non richiedono download.

I modelli facoltativi proposti in *Impostazioni › AI* (per esempio quello
che permette a ZETA di guardare lo schermo o una foto) arrivano dalla stessa
libreria allo stesso modo, solo quando fai click su Scarica. Una volta
scaricati funzionano anche loro sul computer: le immagini che guardano non
escono mai.

**Cercare informazioni aggiornate (acceso di serie).** Un modello conosce il
mondo solo fino alla data del suo addestramento. Per le domande su fatti
attuali (chi ricopre una carica, notizie, prezzi, versioni, meteo, risultati)
ZETA consulta prima fonti pubbliche, così la risposta è aggiornata. Solo
quelle domande: tutto il resto resta sul computer. Puoi spegnerlo con
l'interruttore in *Impostazioni › AI › Informazioni aggiornate*: allora non
parte niente di quello che c'è qui sotto, compresi meteo, notizie e pagine
web.

| Cosa | Dove va |
|---|---|
| La tua domanda, ridotta alle parole chiave | `it.wikipedia.org` o `en.wikipedia.org` (ricerca ed estratto della pagina) |
| La stessa, solo se accendi anche questa opzione | `api.duckduckgo.com` (risposte istantanee) |
| Una domanda su Linux o su un comando, ridotta alle parole chiave | `wiki.archlinux.org` (l'ArchWiki; la pagina di manuale del comando si legge sul computer) |
| Il nome di una città e la lingua della tua domanda | `geocoding-api.open-meteo.com` |
| La posizione di quella città, arrotondata a due decimali | `api.open-meteo.com` |
| Nient'altro che la richiesta stessa | l'indirizzo di ogni fonte di notizie che hai acceso |
| Nient'altro che la richiesta stessa | la pagina di cui hai dato l'indirizzo |

**Meteo.** Quando chiedi il meteo, ZETA manda a Open-Meteo il nome della
città che hai detto e la lingua della domanda, per trovare dove si trova, e
poi la posizione di quella città, arrotondata a circa un chilometro, per avere
le previsioni. La città è quella che dici tu: ZETA non ricava mai dove sei
dalla tua connessione. Resta salvata sul computer
(`~/.config/zeta/place.json`) e puoi cambiarla o cancellarla in
*Impostazioni › AI › I fatti di oggi*.

**Notizie.** Quando chiedi le notizie, ZETA scarica le fonti che hai acceso in
*Impostazioni › AI › I fatti di oggi*, come fa un lettore di notizie. Ogni
editore vede una richiesta per la sua fonte e niente su di te.

**Pagine web.** Quando dai a ZETA l'indirizzo di una pagina da leggere o
riassumere, o chiedi di più su una notizia, ZETA scarica quella sola pagina.
Il sito vede una richiesta per quella pagina. ZETA non apre mai un indirizzo
che non hai dato tu, e mai un indirizzo della tua rete di casa se non l'hai
scritto tu. Il testo della pagina lo legge il modello sul tuo computer e non
viene conservato.

Parte solo la domanda: mai la conversazione, mai i tuoi file, nient'altro.
Nessun cookie viene conservato, le richieste si presentano come ZETA RAYS
(User-Agent) e si fermano dopo 5 secondi (8 secondi per una pagina web). Le
fonti usate compaiono sotto la risposta, con indirizzo e data. Con
l'interruttore spento, o senza rete, ZETA dice che i fatti attuali non si
possono verificare.

**Email.** Quando chiedi a ZETA di scrivere un'email, il modello locale
scrive una bozza e ZETA la apre nel tuo programma di posta. ZETA non invia
mai niente: leggi la bozza e la invii tu. L'indirizzo della persona che
nomini viene cercato nella rubrica del programma di posta, sul computer.

Quello che ZETA ricorda sta in un solo file, `~/.local/share/zeta/memory.db`,
leggibile solo da te (permessi 600, cartella 700): l'ultima conversazione
(conservata 30 giorni, se non scegli diversamente), i ricordi a lungo termine
che hai chiesto e le fonti web di risposte precedenti. *Impostazioni › AI ›
Memoria* li elenca, li esporta e li cancella; `zeta --forget-all` li cancella
dal terminale. Niente viene ricordato a lungo termine se non lo chiedi tu.

**La modalità ospite** (*Impostazioni › Privacy*, oppure il Centro di
controllo) serve quando il computer lo usa qualcun altro: ZETA risponde
ancora, ma non legge e non scrive la tua conversazione, i tuoi ricordi, i
tuoi promemoria e quello che ha fatto.

Le versioni precedenti potevano conservare chiavi API di servizi online in
`~/.config/zeta/keys/`. ZETA RAYS 2.5 non le legge più; puoi cancellare quella
cartella.

## 3. Voce, sottotitoli e «Ehi ZETA»

Il riconoscimento vocale avviene **sul tuo computer**, con il motore Vosk e i
modelli inclusi nell'immagine: le conversazioni con ZETA, la dettatura e
«Ehi ZETA» quando lo accendi (fino ad allora è spento). L'audio del microfono
non esce dal computer e non viene registrato su disco: viene trascritto e
scartato. Anche la voce di ZETA viene creata sul computer.

**I sottotitoli in tempo reale** trasformano in testo quello che il computer
riproduce (un video, una chiamata), sul computer e allo stesso modo: niente
viene registrato o salvato. Se accendi la traduzione dei sottotitoli, le
frasi vanno solo al modello locale.

Quando un programma usa il microfono o la fotocamera, o condivide lo schermo,
nella barra compare un segnale; *Impostazioni › Privacy* dice quale programma.

## 4. Ricerca nei file e riconoscimento del testo

L'indice dei documenti e il riconoscimento del testo nelle immagini (OCR)
funzionano **solo in locale**, con Tesseract. L'indice sta in
`~/.cache/zeta/` e non esce dal computer. Lo stesso vale per «cosa c'è sullo
schermo?» e «Chiedi a ZETA di riassumere»: l'immagine della finestra viene
letta sul computer e cancellata subito, e il testo va solo al modello locale.

**La cronologia degli appunti** (Super+V) tiene le ultime 100 cose copiate in
`~/.cache/cliphist`, leggibile solo da te. Ciò che i gestori di password
segnano come password non viene mai salvato. L'interruttore nel pannello la
spegne e la cancella; «Cancella tutto» la svuota quando vuoi.

**Le catture e le registrazioni dello schermo** vengono salvate solo dove le
vedi (Immagini/Screenshots, Video/Screen recordings).

**Foto.** L'app Foto legge le tue immagini sul computer. Se scarichi il
modello facoltativo che vede le immagini, Foto può descriverle, così le trovi
per quello che contengono: succede sul computer, solo mentre è bloccato e
collegato alla corrente, e le descrizioni restano in `~/.cache/zeta/`.

## 5. Monitor di sistema: posizione di rete

Questa è l'unica richiesta esterna che può sorprendere, quindi vale la pena
leggerla.

La pagina *Mappa* del Monitor mostra da dove risulta collegato il computer.
Per farlo interroga **`ipwho.is`**, un servizio esterno, che dal tuo indirizzo
IP pubblico ricava città, paese e operatore.

- **Che cosa viene inviato**: il tuo indirizzo IP pubblico (implicitamente,
  come in ogni connessione) e gli indirizzi pubblici dei computer a cui il tuo
  è collegato (fino a 30), per metterli sulla mappa.
- **Che cosa non viene inviato**: nessun dato del computer, nessun nome
  utente, nessun contenuto.
- **Quando**: solo dopo che hai acceso la funzione nel Monitor (è spenta
  finché non lo fai, e la scelta resta in `~/.config/zeta/monitor.json`), e
  solo mentre il Monitor è aperto.
- **Memoria**: il risultato resta in `~/.cache/zeta/geo.json` per non ripetere
  la richiesta.
- **Come fermarla**: spegnila di nuovo nel Monitor. Con quella spenta,
  nessuna richiesta parte.

Un `ping` verso un host che scrivi tu, sempre nel Monitor, contatta
ovviamente quell'host: è il senso del comando.

## 6. Collegamento al telefono, hotspot, programmi Windows

**Collegamento al telefono** (*Impostazioni › Telefono*, spento di serie).
Usa KDE Connect, che viene installato dall'archivio dei programmi solo se lo
chiedi. Mentre è acceso, il computer e il telefono si parlano direttamente
sulla tua rete di casa: il firewall apre le sue porte solo alla rete locale, e
niente passa da internet o da un nostro server. Si spegne con lo stesso
interruttore, e da quel momento non gira più niente. Su un computer con più
account le porte sono condivise: se un account lo spegne, si chiudono per
tutti.

**Hotspot** (*Impostazioni › Wi-Fi e rete*). Condividere la connessione fa
di questo computer una piccola rete Wi-Fi per gli altri tuoi dispositivi; il
loro traffico esce dalla tua connessione, come con qualunque router.

**Programmi Windows.** Wine viene installato dall'archivio dei programmi solo
se lo chiedi. La sua proposta di scaricare altri pezzi da internet è spenta.

**«Chiama mia figlia»**: ZETA legge il numero dalla rubrica di Thunderbird e,
solo dopo la tua conferma, lo manda al telefono collegato sulla rete di casa;
la chiamata la fai tu dal telefono. Non viene mandato da nessun'altra parte.

## 7. Controllo genitori (filtro web)

È spento, finché un amministratore non lo accende per un account in
*Impostazioni › Utenti*. Mentre è acceso, i nomi dei siti visitati da
quell'account vanno al servizio DNS per famiglie scelto dall'amministratore
(Cloudflare for Families, AdGuard DNS Family o CleanBrowsing Family), che
blocca i siti per adulti. Gli altri account non cambiano. *Impostazioni ›
Privacy* lo mostra quando è acceso. Il tempo davanti allo schermo si conta
solo sul computer.

## 8. Navigatore web

Firefox ESR ha una propria informativa e propri collegamenti a Mozilla
(aggiornamenti, protezione dal tracciamento). ZETA RAYS non li modifica e non
li intercetta: vale l'informativa di Mozilla.

## 9. Sorveglianza della sicurezza (ZETA WATCH)

ZETA WATCH lavora **solo sul computer**. Legge i registri del sistema
(accessi, azioni da amministratore, nuovi utenti, firewall, porte aperte) e
scrive quello che trova in `/var/log/zeta-watch/`, leggibile solo dagli
amministratori. Nessun evento, nessun indirizzo e nessun registro viene
mandato da nessuna parte. Il blocco di un indirizzo dopo troppe password SSH
sbagliate avviene nel firewall del computer.

Due strumenti di sicurezza scaricano solo i propri dati, mai niente su di te:

- **ClamAV** (antivirus) aggiorna le firme dei virus da
  `database.clamav.net`, al massimo una volta al giorno e a bassa priorità,
  solo su un sistema installato.
- **Suricata** (sorveglianza della rete) non è installato di serie. Se lo
  accendi in *Impostazioni › ZETA WATCH*, viene installato da Debian e
  scarica le regole Emerging Threats Open da `rules.emergingthreats.net`.

I controlli contro i rootkit (rkhunter, chkrootkit) lavorano senza rete.

**I punti di ripristino** (*Impostazioni › Backup*) sono copie dei file di
sistema sul disco del computer stesso, fatte con Timeshift prima degli
aggiornamenti. Le tue cartelle personali non vengono copiate, e niente viene
mandato da nessuna parte.

## Dove stanno i tuoi dati, sul computer

| Che cosa | Dove |
|---|---|
| Impostazioni della scrivania | `~/.config/zeta/` |
| Conversazioni e ricordi di ZETA (con le correzioni che ha imparato) | `~/.local/share/zeta/memory.db` |
| Che cosa ha fatto ZETA sul computer (password nascoste) | `~/.local/share/zeta/actions.log` |
| Che cosa ha fatto ZETA oggi, per Annulla | `~/.local/share/zeta/journal.jsonl` |
| Promemoria, timer, sveglie, note | `~/.local/share/zeta/reminders.db` |
| Le app aperte l'ultima volta («riprendi da dove eri») | `~/.local/share/zeta/sessions.json` |
| Tempo davanti allo schermo | `~/.local/share/zeta/screentime/` |
| Le tue regole («quando… fai…») e le routine | `~/.local/share/zeta/rules.json`, `~/.local/share/zeta/routines.json` |
| «ZETA parla per prima»: che cosa ti ha già detto oggi | `~/.local/share/zeta/nudges-state.json` |
| L'ora della tua prossima sveglia (solo un numero), per risvegliare il computer | `/var/lib/zeta/wake/` |
| La città per il meteo | `~/.config/zeta/place.json` |
| Indice della ricerca, cache | `~/.cache/zeta/` |
| Cronologia degli appunti | `~/.cache/cliphist/` |
| Catture e registrazioni | `~/Pictures/Screenshots/`, `~/Videos/Screen recordings/` |
| Registro degli accessi | `/var/lib/wtmpdb/` |
| Eventi di ZETA WATCH | `/var/log/zeta-watch/` (solo amministratori) |

Sono file tuoi, sul tuo disco. Si cancellano cancellandoli.

## Sistema live

Avviando da chiavetta o da immagine senza installare, **nulla viene scritto
sul disco del computer**: tutto sta in memoria e sparisce allo spegnimento.

---

*Ultimo aggiornamento: con ZETA RAYS OS 5.1.*
