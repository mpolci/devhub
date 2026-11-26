# firmware

Firmware del MCU di controllo (STM32G0B1CEU6), in C con CMake e arm-none-eabi-gcc.

Stack (D96): HAL di STM32CubeG0 e TinyUSB per il dispositivo composito HID + CDC; nessun
RTOS, ciclo principale cooperativo con tick da 1 ms.

**Stato:** versione 0.1.0, con tutte le funzioni elencate sotto. Sul prototipo Rev A sono
verificati configurazione del hub, HID e console sulla CDC USB, aggiornamento via DFU, porte,
relè, LED, pulsanti, default in flash, eventi e watchdog. Restano le misure con strumenti
(scarica, sfasamento, guasti reali, transitori) e la console sulla UART di J9. Prove fatte,
punti aperti e anomalie hardware sono in
[../docs/lavorazioni/piano-firmware.md](../docs/lavorazioni/piano-firmware.md).

## Funzioni

- interfaccia USB HID secondo [../docs/protocollo-controllo.md](../docs/protocollo-controllo.md);
- console diagnostica a comandi di testo e log sulla UART di J9 e sulla CDC USB (D97), usata
  anche per il collaudo delle singole periferiche;
- sequenza di reset e configurazione SMBus del hub USB2517, con sorveglianza del reset (D35);
  se la configurazione non riesce il hub riparte con i default interni;
- inizializzazione dei due UCS2114-1-V/LX su bus I²C separati (D75), abilitazione e
  verifica della scarica automatica prima di accendere le porte;
- comando logico delle porte tramite EN VBUS e OE dati separati;
- cicli temporizzati autonomi OFF/ON, senza verifica VBUS; default 1 s da validare;
- accensioni sfalsate di 100 ms e gestione dei guasti segnalati dall'hardware;
- blocco della porta e interruzione del ciclo dopo guasto, LED lampeggiante e riarmo
  manuale da pulsante o PC (D73); bloccano solo sovracorrente e sovratemperatura, gli altri
  segnali del controller sono avvisi (D98);
- un LED per porta: spento, fisso, lampeggiante per guasto; LED di host collegato;
- cinque pulsanti, quattro per le porte e uno per il relè, con debounce e notifica all'host;
- comando e impulsi autonomi del relè ausiliario;
- stato di default all'accensione salvato nell'ultima pagina della flash; di fabbrica
  tutte le porte abilitate (D74); nello stesso record l'azzeramento della carica e i nomi
  delle porte;
- riavvio, salto al bootloader ST per l'aggiornamento via DFU, reset del hub, watchdog;
- temperatura del chip del MCU dal sensore interno, con le calibrazioni di fabbrica (D102);
- controllo della corrente totale contro l'alimentatore: riduzione e, se serve, spegnimento della
  porta che consuma di più (D105);
- limite di corrente di ogni porta abbassabile fino a 0,53 A, con tolleranza degli spunti fino a
  1,28 A e blocco `current_limit` (D104);
- corrente e carica erogata di ogni porta dai controller, con azzeramento a comando o a ogni
  accensione (D103);
- nessuna misura di tensione o di corrente totale, lettura delle CC d'ingresso o gestione del budget.

Pinout e note di avvio in [../docs/pinout-mcu.md](../docs/pinout-mcu.md).

## Compilazione

Servono arm-none-eabi-gcc, CMake e make. Le dipendenze sono sottomoduli git in
`third_party/` (CMSIS, HAL STM32G0, TinyUSB):

```
git submodule update --init --depth 1
cmake --preset debug          # oppure release
cmake --build build/debug
```

Il risultato è `build/debug/devhub.elf` (e `devhub.bin`). Ogni compilazione registra nel firmware
la data e l'ora (UTC), mostrate da `version` sulla console e da `devhub info`: durante lo sviluppo
la versione non cambia, ed è la data a dire quale firmware è sulla scheda.

## Programmazione

- SWD con ST-Link e OpenOCD, dal connettore J4: `cmake --build build/debug --target flash`
- DFU attraverso il hub, senza sonda: comando `dfu` sulla console (o `devhub bootloader`
  dal PC), poi `cmake --build build/debug --target dfu`

## Console

UART di J9 a 115200 8N1 e porta seriale virtuale USB, con gli stessi comandi; `help` li
elenca. I principali:

| Comando | Uso |
|---|---|
| `status` | stato di sistema, VBUS upstream, temperatura del MCU, hub, porte (logico, segnali, corrente e carica), relè, default |
| `log` | messaggi di log dall'avvio (utili sulla seriale virtuale, che all'avvio non è ancora aperta) |
| `port <n> on\|off\|cycle [ms]\|clear\|reset-charge`, `all on\|off` | comando logico delle porte, azzeramento della carica |
| `relay connect\|disconnect\|pulse <ms>` | linea del relè |
| `hub [status\|reset\|dump]` | stato del hub, nuova sequenza di reset e configurazione |
| `ucs <1\|2> id\|init\|status\|dump\|write <reg> <val>` | controller delle porte 1-2 e 3-4: identificazione, registri, scrittura di un registro |
| `led`, `btn`, `gpio en\|data <n> 0\|1` | collaudo di LED, pulsanti e singoli segnali delle porte |
| `io`, `pin <porta><n>`, `i2c <1\|2> scan` | registri GPIO, prova di un pin con pull-up e pull-down interni, scansione di un bus I²C |
| `defaults [set <maschera hex>\|charge-reset <maschera hex>\|save]` | porte abilitate all'accensione, azzeramento della carica all'accensione |
| `label [<n>\|relay [nome]]` | nomi delle porte e del relè, salvati con `defaults save` |
| `limit [<n> <mA> [tolleranza ms]\|supply <mA>]` | limite di corrente e tolleranza delle porte, corrente dell'alimentatore, salvati con `defaults save` |
| `reset`, `dfu`, `hang` | riavvio, ingresso nel bootloader, blocco del ciclo principale per provare il watchdog |

## Sorgenti

```
src/main.c        avvio e ciclo principale
src/board/        pin, clock, avvio sicuro dei GPIO, watchdog
src/drivers/      bus I²C, UART, UCS2114, USB2517, record in flash
src/app/          logica di porte e relè, pulsanti, controllo del hub, default, servizi di sistema
src/proto/        protocollo HID: costanti, comandi, coda dei report
src/usb/          descrittori e callback TinyUSB
src/console/      console e comandi diagnostici
tests/            test su PC della logica (porte, relè, protocollo)
```

La logica in `app/ports.c`, `app/relay.c` e `proto/proto.c` non dipende dall'hardware e si
prova su PC:

```
cmake -S tests -B build/tests
cmake --build build/tests
ctest --test-dir build/tests --output-on-failure
```
