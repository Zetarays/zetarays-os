# ZETA RAYS OS: software di terze parti e licenze

*Generato automaticamente dall'immagine di ZETA RAYS OS {version} il {today}.*

ZETA RAYS OS è composto in larghissima parte da **software libero e open
source** scritto da altri. Questo documento elenca che cosa c'è dentro, con
quali licenze, e dove trovarne il testo completo.

## In breve

L'immagine contiene **{n} pacchetti** installati. Per ognuno, il testo
integrale della licenza e l'elenco degli autori sono nel sistema stesso, in
`/usr/share/doc/<nome-del-pacchetto>/copyright`.

L'elenco completo, pacchetto per pacchetto con versione e licenza, è nel file
`COMPONENTS.csv` accanto a questo documento.

## Famiglie di licenza presenti

Un pacchetto può comparire in più famiglie: molti progetti usano licenze
diverse per parti diverse del codice.

{families}

I testi delle licenze più diffuse sono in `/usr/share/common-licenses/`.

## Componenti principali

Questi sono i programmi che danno forma a ZETA RAYS. Ognuno resta dei suoi
autori e mantiene la propria licenza.

{main_components}

## Base del sistema

ZETA RAYS OS è costruito sulla distribuzione **Debian GNU/Linux 13 (trixie)**
e ne usa gli archivi dei pacchetti (`deb.debian.org`, sezioni `main`,
`contrib`, `non-free`, `non-free-firmware` e `trixie-backports`).

Debian è un marchio di SPI Inc. ZETA RAYS OS non è prodotto, sostenuto né
approvato da Debian o da SPI Inc.: è un sistema indipendente che ne usa la
base tecnica, come le licenze del software libero consentono.

## Componenti scritti per ZETA RAYS

Sono di ZETA RAYS la scrivania e le applicazioni di sistema (i comandi
`zeta-*`), i temi, le icone, il marchio e i testi dell'interfaccia con le
loro traduzioni.

**Il marchio ZETA RAYS, il nome, il simbolo e il logotipo non sono software
libero**: restano di proprietà del titolare del progetto. Le licenze del
software libero riguardano il codice, non i marchi (GPL-3 §7e, Apache-2.0 §6).

## Modelli linguistici inclusi

L'immagine include **Qwen3 4B Instruct (2507)** del team Qwen (Alibaba
Cloud) e **Granite 4.2 3B** di IBM, entrambi distribuiti con la *Apache
License 2.0*. Il testo di ogni licenza viaggia con il suo modello ed è copiato
in una cartella con il nome del modello (`qwen3/LICENSE.txt`,
`granite4.2/LICENSE.txt`) accanto a questo documento. I modelli facoltativi
proposti in Impostazioni › AI si scaricano solo se lo chiedi, ognuno con la
sua licenza.

La voce italiana di ZETA, **Sara**, viene da **Kokoro-82M** di hexgrad, anche
questo con la *Apache License 2.0*: licenza e attribuzione in `kokoro/`. Le
voci Giulia, Chiara, Marco e Luca vengono da **Kitten TTS 2 Mini** di
KittenML, *Apache License 2.0*: licenza e attribuzione in `kitten/`.

## Dati da servizi online

Quando chiedi a ZETA i fatti di oggi (Impostazioni › AI › Informazioni
aggiornate acceso), le risposte usano i dati di questi servizi, citati sotto
ogni risposta:

- **Meteo**: dati meteo di Open-Meteo.com (https://open-meteo.com/), con
  licenza CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/).
- **Nomi dei luoghi**: GeoNames (https://www.geonames.org/), CC BY 4.0,
  attraverso il servizio di ricerca dei luoghi di Open-Meteo.
- **Wikipedia**: testo delle voci con licenza CC BY-SA 4.0
  (https://creativecommons.org/licenses/by-sa/4.0/); la voce è nominata e
  collegata sotto ogni risposta.
- **Notizie**: i titoli appartengono ai loro editori. ZETA li legge dalle
  fonti pubbliche che accendi tu, come fa un lettore di notizie, e cita
  sempre la fonte.

## Firmware non libero

L'immagine include i pacchetti `firmware-*` della sezione `non-free-firmware`
di Debian, necessari perché schede di rete, schede video e adattatori senza
fili funzionino su hardware reale. Sono distribuiti dai rispettivi produttori
con licenze di sola redistribuzione, il cui testo è nei relativi file
`copyright`.

## Come ottenere il codice sorgente

Per ogni pacchetto incluso, il codice sorgente corrispondente si ottiene dagli
archivi Debian con:

    apt-get source <nome-del-pacchetto>

Questo soddisfa l'obbligo di messa a disposizione del sorgente previsto dalla
GPL e dalle licenze analoghe.
