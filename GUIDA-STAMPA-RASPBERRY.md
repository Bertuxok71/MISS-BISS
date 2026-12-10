# Stampa automatica foglietti cucina — guida passo passo

Due parti:
- **PARTE A** — si può fare SUBITO, senza Raspberry né stampante: aggiornare l'app e mettere in sicurezza il database.
- **PARTE B** — da fare quando arrivano Raspberry e stampante.

Regola d'oro: **prima tutto sul progetto di PROVA**, poi su quello vero.
Il file `firebase-config.js` del progetto vero NON si tocca mai: nei repository non lo
sostituire con nessun file di questa cartella.

---

## PARTE A — App e sicurezza

### A1. Cosa cambia nell'app
- Prima di usarla, ogni iPhone/iPad deve fare l'**accesso** con email e password del locale (una volta sola, poi resta memorizzato).
- La schermata **Stampa** mostra se la stampa automatica è attiva: 🟢 attiva, 🔴 il Raspberry non risponde, 🟠 problema alla stampante (es. carta finita). Se c'è un problema, i foglietti arretrati compaiono lì e si stampano a mano con la Labelife, come prima.
- In Impostazioni → Altro c'è il pulsante **Esci da questo dispositivo**.
- Ho corretto anche un difetto del CSS: la schermata Home restava sempre visibile sotto le altre schermate.

### A2. Progetto di PROVA — attiva l'accesso
1. Vai su **console.firebase.google.com** e apri il progetto di prova (`miss-biss-scimmie-634ca`).
2. Menu a sinistra → **Build → Authentication** → **Inizia** (o *Get started*).
3. Scheda **Metodo di accesso** → **Email/password** → attiva il primo interruttore → **Salva**.
4. Scheda **Utenti** → **Aggiungi utente** → inserisci una email qualsiasi nel formato giusto (es. `ordini@missbiss.it`, non deve esistere davvero) e una **password lunga**. Salvale in un posto sicuro: servono su ogni dispositivo.
5. Scheda **Impostazioni** (di Authentication) → **Azioni utente** → togli la spunta a **Abilita creazione (registrazione)**, se l'opzione c'è. Così nessuno può crearsi un account da solo.

### A3. Progetto di PROVA — regole del database
1. Console Firebase → **Firestore Database** → scheda **Regole**.
2. Cancella tutto e incolla il contenuto del file `firestore.rules`.
3. Premi **Pubblica**.

Da questo momento il database risponde solo a chi ha fatto l'accesso. Il Raspberry non ne è bloccato: usa la chiave di servizio (vedi Parte B).

### A4. Carica i file nel repository di PROVA
Su GitHub, nel repository di prova → **Add file → Upload files**, trascina e poi **Commit changes**:
- `app.js`, `index.html`, `style.css` (sostituiscono quelli esistenti)
- `firebase-config-PROVA.js` → **prima rinominalo** in `firebase-config.js` (ha già le chiavi del progetto di prova, nel formato giusto per questa versione)

Aspetta un minuto, poi sull'iPad apri il link del sito di prova. Se vedi ancora la versione vecchia: chiudi l'app del tutto e riaprila, oppure ricarica da Safari.

Test: deve comparire la schermata **Accedi** → inserisci email e password → entri. Con la password sbagliata deve dire "Email o password non corrette".

### A5. Quando tutto funziona: progetto VERO
Ripeti A2 e A3 sul progetto `miss-biss`, poi carica sul repository vero **solo** `app.js`, `index.html`, `style.css`.
**NON caricare `firebase-config-PROVA.js` né sostituire il `firebase-config.js` vero.**
Fai la modifica a locale chiuso (le regole nuove bloccano subito i dispositivi senza accesso).

Nota: `import.html` scrive nel database senza accesso, quindi con le regole nuove non funziona più. Non serve più per la tua pizzeria; se un giorno ti serve per un altro locale, dimmelo e lo aggiorno.

---

## PARTE B — Raspberry e stampante

### Come funziona (in breve)
Il Raspberry resta acceso in cassa. Ogni volta che un cameriere invia un ordine con piatti di cucina, l'app lo segna "da stampare"; il Raspberry lo vede subito, stampa il foglietto sul banco pizze e lo segna "stampato". Se la stampante è spenta o senza carta, riprova da solo finché torna a posto: l'ordine non si perde e non esce due volte. Ogni 30 secondi dice all'app "sono vivo".

### B1. Installare il sistema (dal Mac)
1. Scarica e installa **Raspberry Pi Imager** (raspberrypi.com/software).
2. Inserisci la microSD nel Mac. In Imager: **Raspberry Pi 3** → sistema **Raspberry Pi OS (other) → Raspberry Pi OS Lite (64-bit)** → scegli la microSD.
3. Quando chiede le impostazioni (ingranaggio / "Modifica impostazioni"):
   - Nome host: `pizzeria-pi`
   - Nome utente: `pizzeria` e una password (segnala dove la scrivi)
   - **Abilita SSH** con autenticazione a password
   - Fuso orario: Europe/Rome, tastiera: it
4. **Scrivi**. Poi metti la microSD nel Raspberry, collega il **cavo Ethernet al router** e l'alimentatore.

### B2. Collegarsi da remoto
Aspetta 2 minuti, poi sul Mac apri **Terminale** (Cmd+Spazio, scrivi "Terminale") e incolla:
```
ssh pizzeria@pizzeria-pi.local
```
Alla prima volta scrivi `yes`, poi la password. Se non lo trova, guarda l'indirizzo IP del Raspberry nella pagina del router e usa `ssh pizzeria@IP`.

### B3. Aggiornare e installare i pacchetti (sul Raspberry, un comando alla volta)
```
sudo apt update
sudo apt full-upgrade -y
sudo apt install -y python3-venv fonts-dejavu-core bluez
mkdir -p ~/stampa
```

### B4. Copiare i programmi
Apri una **seconda finestra** di Terminale sul Mac (non quella collegata al Raspberry). Metti la cartella `stampante-raspberry` sul Desktop, poi:
```
scp ~/Desktop/stampante-raspberry/* pizzeria@pizzeria-pi.local:~/stampa/
```
Poi, nella finestra collegata al Raspberry:
```
cd ~/stampa
python3 -m venv venv
venv/bin/pip install -r requirements.txt
```

### B5. La chiave di servizio Firebase (SEGRETA)
1. Console Firebase del progetto (prima quello di PROVA) → ingranaggio ⚙️ → **Impostazioni progetto** → scheda **Account di servizio** → **Genera nuova chiave privata** → conferma. Si scarica un file `.json`.
2. Copialo sul Raspberry (dalla finestra del Mac, correggi il nome del file scaricato):
```
scp ~/Downloads/NOME-DEL-FILE.json pizzeria@pizzeria-pi.local:~/stampa/chiave-firebase.json
```
3. Sul Raspberry:
```
chmod 600 ~/stampa/chiave-firebase.json
```
Questo file dà accesso totale al database: **non metterlo su GitHub, non mandarlo a nessuno, non incollarlo in chat.**

### B6. Configurazione
```
cd ~/stampa
cp config.ini.esempio config.ini
nano config.ini
```
Cambia solo `trasporto` (usb / bluetooth) e, se Bluetooth, `bluetooth_mac`. Salva con Ctrl+O, Invio, esci con Ctrl+X.

### B7. Collegare la stampante
**Con cavo USB** (la prova più semplice, da fare per prima):
1. Collega la stampante al Raspberry con il cavo USB e accendila.
2. ```
   ls /dev/usb/lp*
   ```
   Deve comparire `/dev/usb/lp0`.
3. Dai il permesso all'utente, poi esci e rientra con ssh:
   ```
   sudo usermod -aG lp pizzeria
   exit
   ```
   Poi di nuovo `ssh pizzeria@pizzeria-pi.local`.

**Con Bluetooth** (stampante a 5-6 m): serve il Bluetooth *classico*; chiedi conferma al venditore (se è solo "BLE" non funziona).
1. Accendi la stampante e mettila in modalità abbinamento (vedi manuale).
2. ```
   bluetoothctl
   ```
   poi, dentro bluetoothctl, uno alla volta:
   ```
   power on
   agent on
   scan on
   ```
   Aspetta che compaia il nome della stampante con il suo indirizzo (tipo `AA:BB:CC:DD:EE:FF`), poi:
   ```
   scan off
   pair AA:BB:CC:DD:EE:FF
   trust AA:BB:CC:DD:EE:FF
   quit
   ```
   (se chiede un PIN prova `0000` o `1234`).
3. Metti l'indirizzo in `config.ini` (`bluetooth_mac`) e `trasporto = bluetooth`.
Se il canale 1 non funziona, dimmelo: si trova con un comando e si cambia `bluetooth_canale`.

### B8. Prova della stampante (senza database)
```
cd ~/stampa
venv/bin/python prova_stampa.py
```
Deve uscire un foglietto di prova. Controlla che accenti e caratteri grandi siano giusti e che il taglio funzioni. Se esce solo una striscia vuota o strani simboli, fermati e dimmi esattamente cosa vedi (e modello/conferma del venditore su ESC/POS).

### B9. Prova completa (database → stampante), sul progetto di PROVA
Finestra 1 (programma di stampa, resta in ascolto):
```
cd ~/stampa
venv/bin/python servizio_stampa.py
```
Sull'iPad, nell'app di prova, fai l'accesso e invia un ordine con una pizza da un tavolo: il foglietto deve uscire entro pochi secondi, e nella schermata Stampa deve comparire 🟢.
In alternativa, in una seconda finestra: `venv/bin/python crea_ordine_prova.py`.
Prove da fare apposta: spegni la stampante, invia un ordine, accendila → deve uscire (una sola volta); togli la carta → l'app mostra 🟠; stacca il cavo Ethernet 1 minuto e ricollegalo.
Per fermare il programma: Ctrl+C.

### B10. Farlo partire da solo all'accensione
```
sudo cp ~/stampa/pizzeria-stampa.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now pizzeria-stampa
```
Controlli utili:
```
systemctl status pizzeria-stampa
journalctl -u pizzeria-stampa -f
```
(Ctrl+C per uscire dal registro.) Poi `sudo reboot` e verifica che, dopo 1-2 minuti, un ordine esca di nuovo.

### B11. Passare al progetto VERO
Quando tutto funziona sul progetto di prova: genera la chiave di servizio del progetto `miss-biss` (B5), sostituisci `~/stampa/chiave-firebase.json` con quella, poi `sudo systemctl restart pizzeria-stampa`. All'avvio il registro scrive "Collegato al progetto Firebase: …": controlla che sia quello giusto.

### Uso quotidiano e problemi
- **Spegnere il Raspberry**: meglio lasciarlo sempre acceso. Se serve: `sudo shutdown now` e aspetta che il LED verde smetta di lampeggiare, poi stacca. Togliere la corrente di colpo può rovinare la microSD.
- **Stampante spenta / fuori portata / senza carta**: l'app mostra 🟠; i foglietti escono appena risolto, oppure si stampano a mano dalla schermata Stampa (il Raspberry non li ristampa se li hai già fatti a mano).
- **Foglietto con la scritta POSSIBILE DOPPIONE**: la stampa si è interrotta a metà e il programma non può sapere cosa è uscito; ignoralo se il primo è completo.
- **🔴 Raspberry non risponde**: controlla alimentazione e cavo Ethernet; poi `ssh` e `systemctl status pizzeria-stampa`. Nel frattempo si stampa a mano.
- **Internet assente**: l'app non riceve ordini, e il Raspberry stampa quelli già arrivati appena torna la rete.

### Più locali
Ogni pizzeria avrà il suo progetto Firebase, il suo account, il suo Raspberry e il suo `config.ini`. Il programma non contiene nomi o dati della Miss Biss: cambia solo la chiave e la configurazione.
