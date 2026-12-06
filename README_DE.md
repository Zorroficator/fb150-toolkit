<img src="docs/banner.svg" alt="fb150-toolkit banner" width="100%">

> [!WARNING]
> **Diese Skripte schreiben in den Flash-Speicher des Dongles.** Falsche
> Benutzung kann den Dongle dauerhaft unbrauchbar machen. Nur am eigenen Gerät
> verwenden. Ohne Gewähr; es gilt der Haftungsausschluss der MIT-Lizenz (siehe
> [LICENSE](LICENSE), englisch). Das Projekt steht in keiner Verbindung zu
> Fitbit oder Google. Es wurde unter macOS getestet; unter Linux liefen nur die
> lesenden Skripte `query.py` und `rx_sweep.py`. Die gehärteten
> Versionen aller fünf gerätverändernden Skripte (`destroy.py`, `erase.py`,
> `write_restore.py`, `enable.py`, `reboot.py`) sind noch nicht am Gerät
> erprobt. Der vollständige Ablauf wurde mit früheren Versionen der Skripte
> durchgeführt; danach antwortete der Dongle byte-gleich wie vorher.
> `rx_sweep.py` und `rx_rssi_test.py` sind englische Portierungen von Skripten,
> die am Gerät liefen; die portierten Versionen selbst wurden noch nicht am
> Gerät ausgeführt.

# fb150-toolkit

Deutsch | [English](README.md)

## Motivation

Der FB150 war ein USB-Zubehörteil, um alte Fitbit-Tracker mit einem Computer zu
synchronisieren. Die FCC-Zulassung der Baureihe (XRAFB150) trägt das Datum
6. November 2012, die Bauart ist also etwa 14 Jahre alt; das getestete Exemplar
trägt eine CMIIT-Kennung von 2014. Die Computer-Synchronisation,
für die der Dongle gebaut wurde, hat Fitbit inzwischen eingestellt: Am
13. Oktober 2022 entfiel die Möglichkeit, ein Gerät über die Fitbit-Connect-App
am Computer zu synchronisieren; Fitbit verwies auf die Handy-App
([Android Police](https://www.androidpolice.com/fitbit-disconnect-connect-app-october/),
[Thurrott](https://www.thurrott.com/wearables/fitbit/270755/fitbit-is-killing-desktop-sync); beide zitieren
Fitbits Hilfeartikel, dessen alte Adresse heute auf eine andere Seite weiterleitet). Ob aktuelle
Software den Dongle noch nutzt, wurde nicht geprüft; neuere Fitbit-Geräte
synchronisieren über die Handy-App.

Statt ihn wegzuwerfen, bekommt der Dongle hier einen neuen Zweck. Er enthält
einen TI CC2540 (8051-Kern und 2,4-GHz-BLE-Funk). Er lässt sich allein per USB
neu bespielen, ohne das Gehäuse zu öffnen und ohne Debugger. Bisher ergibt das
einen belegten Sicherungs- und Wiederherstellungsablauf per USB und einen
einfachen 2,4-GHz-Kanalscanner, der mit der Original-Firmware läuft. Eine eigene
Firmware wurde noch nicht versucht.

## Überblick

Die Firmware des Fitbit-FB150-Sync-Dongles per USB sichern und zurückspielen,
ohne das Gehäuse zu öffnen, und seine Original-Firmware als
40-Kanal-Empfangspegelmesser für 2,4 GHz nutzen.

Der FB150 ist der kleine USB-Bluetooth-LE-Dongle, der älteren Fitbit-Trackern
beilag. Darin steckt ein **TI CC2540F128** (8051-Kern, 128 KB Flash, BLE-Funk,
USB). Dieses Repository beschreibt, was seine USB-Schnittstelle kann, und
enthält Python-Skripte für den USB-Bootloader und die Funk-Testbefehle des
Dongles.

- **Flashen:** Der vollständige Ablauf DESTROY, ERASE, WRITE, ENABLE, REBOOT
  wurde an einem Dongle per USB durchgeführt. Danach lief die Original-Firmware
  wieder und antwortete byte-gleich wie vorher.
- **Kanalscanner:** Die Original-Firmware hat einen Empfangstest im Bluetooth
  Direct Test Mode (DTM). Zusammen mit READ_RSSI liefert er einen Roh-Empfangspegel
  je Kanal für die Kanäle 0–39 (2402–2480 MHz nach DTM-Konvention, siehe Bekannte Grenzen). Dafür muss
  nichts geflasht werden, und es wird nichts gesendet.

Das Repository enthält **keine** Fitbit-Firmware, keine Fitbit-Software und
keine Firmware-Dumps. Es enthält aber zwei Konstanten, die zum Wiederherstellen
des Dongles nötig sind (siehe Rechtliches). Aussagen sind gekennzeichnet als
**belegt** (am Gerät beobachtet oder direkt im Code nachgeprüft) oder **vermutet** (plausibel, nicht
bewiesen). Die ausführliche Doku unter `docs/` ist auf Englisch.

## Warnhinweise

- **Auf eigenes Risiko.** Flashen kann den Dongle im Bootloader hängen lassen
  oder unbrauchbar machen. Ohne Gewähr; es gilt der Haftungsausschluss der
  MIT-Lizenz (siehe [LICENSE](LICENSE), englisch).
- **Nur eigene Geräte verwenden.**
- Alles wurde an **einem** Dongle (App-Firmware 2.5, Bootloader 0.8) unter macOS
  getestet (unter Linux nur `query.py` und `rx_sweep.py`). Andere Versionen
  können sich anders verhalten.
- `destroy.py`, `erase.py`, `write_restore.py`, `enable.py` und `reboot.py`
  **verändern das Gerät**. Vorher [docs/flashing.md](docs/flashing.md) lesen.
  `destroy.py`, `erase.py` und `enable.py` verlangen zuerst ein eingetipptes
  Wort; `reboot.py` fragt nur, wenn das Prüfwort ungültig ist.
  `write_restore.py` fragt nicht: Es beginnt zu schreiben, sobald der Flash leer
  ist. `erase.py` und `enable.py` vergleichen zuerst den ganzen Flash mit deiner
  Sicherungsdatei. Nur die Sicherung verwenden, die von genau diesem Dongle
  stammt: Mit einer fremden Sicherung kann `erase.py` bis zu 4 Bytes
  akzeptieren, die von ihr abweichen, und ERASE zerstört dann deren
  ursprüngliche Werte. Details: [docs/flashing.md](docs/flashing.md).
- **Den Sendetest-Befehl (`0x0A`) nie senden.** Der Dongle sendet dann, bis ein
  passender TEST_END-Befehl kommt oder er abgesteckt wird; die Firmware kennt kein
  Zeitlimit (statische Analyse, nie am Gerät ausgeführt). Stürzt ein Skript während
  des Tests ab, sendet der Dongle weiter. Er kann auch einen gleichbleibenden,
  unmodulierten Träger senden, der andere 2,4-GHz-Geräte in der Nähe stören kann. Kein
  Skript in diesem Repo sendet diesen Befehl; sie nutzen nur den Empfangstest (`0x0B`).

## Hardware

| Punkt | Wert |
|---|---|
| Gerät | Fitbit Wireless Sync Dongle FB150 (FCC ID XRAFB150) |
| Chip | TI CC2540F128 (USB-Versionsantwort passt zur 128-KB-Variante; Chip auf einem veröffentlichten Teardown-Foto desselben Dongle-Modells identifiziert, das getestete Gerät wurde nicht geöffnet) |
| USB | `2687:fb01`, „Fitbit Base Station“, Full Speed, HID |
| Getestete Firmware | App 2.5, Bootloader 0.8 |

## Voraussetzungen

- Python 3
- [hidapi](https://pypi.org/project/hidapi/) (`pip install hidapi`, am besten in einer Venv)
- Fitbit Connect oder andere Programme, die den Dongle nutzen, dürfen nicht laufen.
- Linux: die lesenden Skripte funktionieren. `query.py` und `rx_sweep.py` liefen
  auf einem Raspberry Pi 5 (Debian 13, Kernel 6.18, hidapi 0.15.0 aus pip). Die
  Flash-Skripte liefen unter Linux noch nicht. Das libusb-Backend von hidapi
  meldet unter Linux für jede Schnittstelle Usage Page 0; deshalb fand eine
  frühere Version keine Steuerschnittstelle. Meldet keine Schnittstelle eine
  Usage Page, nehmen die Skripte jetzt Interface 1 und sagen das
  (`control_candidates()` in `fb150_hid.py`); wird eine Usage Page gemeldet,
  gilt wie bisher die strenge Prüfung auf `0xFF0A`. Ohne sudo braucht es eine
  udev-Regel, zum Beispiel `/etc/udev/rules.d/99-fb150.rules`:

  ```
  SUBSYSTEM=="usb", ATTRS{idVendor}=="2687", ATTRS{idProduct}=="fb01", MODE="0660", GROUP="plugdev"
  ```

  danach `sudo udevadm control --reload && sudo udevadm trigger` und den eigenen
  Benutzer in diese Gruppe aufnehmen. Das libusb-Backend nimmt Interface 1
  während eines Laufs dem HID-Treiber des Kernels weg; danach meldet der Kernel
  es wieder an.

```
python3 -m venv .venv
.venv/bin/pip install hidapi
.venv/bin/python scripts/query.py
```

Die meisten Skripte geben irgendwann die Versionsantwort des Dongles aus (`02 01`
oder `02 FD`); sie enthält die BLE-Geräteadresse des Dongles (`rx_sweep.py` nur
mit `--verbose` oder bei abweichender Version). Log-Dateien enthalten dieselben
Zeilen. Vor dem Veröffentlichen von Ausgaben oder Logs die Adresse schwärzen.

## Protokollüberblick

Details: [docs/protocol.md](docs/protocol.md).

- Steuerschnittstelle: HID-Interface 1, Usage Page `0xFF0A`, 32-Byte-Reports.
  Byte 0 ist die Länge, Byte 1 der Opcode, danach Parameter in Little-Endian.
  Unter hidapi ein führendes `00` schreiben (keine Report-ID).
- Antworten: ACK `02 FE`, NAK `02 FF`. Unbekannte Opcodes beantwortet die App
  mit `04 FF 02 30` (Fehler `0x3002`).
- App: `0x01` Version, `0x09` DESTROY_IMAGE (Neustart in den Bootloader),
  Funk-Testbefehle `0x0A`–`0x10` und `0x16`.
- Bootloader (gleiche USB-ID): `0xFD` Version, `0xF8` READ_FLASH, `0xF9`
  WRITE_FLASH, `0xFA` ERASE, `0xFB` ENABLE_FIRMWARE, `0xFC` REBOOT.
- Flash-Aufteilung: Bootloader `0x0000–0x1FFF` (lesbar, kein Leseschutz),
  App `0x2000–0x1E7FF`. Der Bootloader startet die App nur, wenn im Prüfwort bei
  `0x2090` Byte 0–1 das Komplement von Byte 2–3 ist.
- Keine Signaturprüfung gesehen (vermutet, aus statischer Analyse).

## Flashen

Schritt für Schritt mit beobachteten Ergebnissen: [docs/flashing.md](docs/flashing.md).

Reihenfolge: `query.py`, `destroy.py`, `boot_dump.py` (Sicherung), `erase.py`,
`write_restore.py`, `enable.py`, `reboot.py`, `query.py`.

Sicherheitsregeln:

1. **Direkt nach DESTROY sichern**, zweimal lesen und vergleichen. Vor DESTROY
   verweigert die App das Lesen des Flashs.
2. **WRITE nur in `0x2000–0x1E7FF`.** Der Bootloader prüft keine Adressen.
   Ein Schreibzugriff daneben könnte den Bootloader beschädigen.
3. **Prüfwort zuletzt.** `write_restore.py` lässt `0x2090–0x2093` beim
   Schreiben auf `FF FF FF FF`. `enable.py --image <dump.bin>` liest den
   ganzen Bereich `0x2000–0x1E7FF` zurück und sendet ENABLE nur, wenn er
   byte-gleich zur Datei ist (das Prüfwort wird im Gerät als `FF FF FF FF`
   erwartet, in der Datei steht `00 00 00 00`). Ein abgebrochenes Schreiben
   lässt den Dongle dann im Bootloader, wo ERASE und WRITE wiederholt werden können.
4. Vor jedem Schritt den Modus prüfen (Bootloader: `02 FD` liefert Version 0.8).
5. Eine Art gerätverändernder Befehl pro Skriptlauf. Vor dem nächsten Schritt die
   Ausgabe prüfen.
6. **`destroy.py` nur ausführen, wenn du den ganzen Ablauf zu Ende bringen
   kannst.** Nach DESTROY verlässt der Dongle den Bootloader nur durch ERASE,
   WRITE, ENABLE und REBOOT. `destroy.py` prüft, dass genau ein Dongle mit
   App 2.5 angeschlossen ist, und wartet auf die Eingabe von `DESTROY`. Der
   ENABLE-Code steht in `enable.py` und ist in
   [docs/protocol.md](docs/protocol.md) dokumentiert.

`scripts/enable.py` sendet den ENABLE_FIRMWARE-Frame
`0A FB E2 38 B4 35 1D C7 4B CA` (siehe [docs/protocol.md](docs/protocol.md);
`0A` ist hier das Längenbyte, nicht TEST_TRANSMITTER, und `FB` der Opcode).
Es sendet ihn nur, wenn der ganze aus dem Gerät gelesene Anwendungsbereich
gleich der Image-Datei ist, und nach Eingabe von `ENABLE`. Danach liest es das
Prüfwort zurück und meldet das Ergebnis.

```
python scripts/boot_dump.py backup                 # nach DESTROY, liest zweimal
python scripts/erase.py --backup backup/fb150_flash_02000-1E7FF.bin
python scripts/write_restore.py backup/fb150_flash_02000-1E7FF.bin
python scripts/enable.py --image backup/fb150_flash_02000-1E7FF.bin
python scripts/reboot.py
```

Die Skripte importieren `scripts/fb150_hid.py`; die Dateien im selben Ordner
lassen. Dump- und Image-Dateien werden als neue Dateien angelegt, nur für dich
lesbar, und nie überschrieben.

Bisher wurde nur die eigene Sicherung des Dongles zurückgeschrieben. Eine eigene
Firmware für den Bootloader (gelinkt ab `0x2000`) wurde nicht versucht.

## Kanalscanner

Details und Beispielergebnisse: [docs/channel_scanner.md](docs/channel_scanner.md).

```
python scripts/rx_rssi_test.py 19                   # ein Kanal
python scripts/rx_sweep.py --samples 50 --csv sweep.csv
python scripts/rx_sweep.py --drain-ms 2 --sample-us 0   # Zeitoptionen, siehe Doku
```

Die Skripte senden nur Versionsabfrage, READ_RSSI, TEST_RECEIVER (Typ 0) und
TEST_END (Typ 0), jeweils gegen eine Liste erlaubter Befehle geprüft. Einen
laufenden Test beenden sie immer, auch bei Fehlern oder Strg-C. `--csv` und
`--log` legen neue Dateien an; eine vorhandene Datei stoppt das Skript vor jedem
Gerätezugriff.

Eine dauerhaft laufende Variante mit Webseite (Live-Spektrum, 24-Stunden-
Wasserfall, WLAN- und Bluetooth-Namen vom Rechner) liegt in
[contrib/radiowatch](contrib/radiowatch/README_DE.md).

## Bekannte Grenzen

- **dBm-Versatz unbekannt.** READ_RSSI liefert einen Rohwert des Registers
  (`0x80` = ungültig). Nur als relativen Pegel verwenden.
- **Frequenzzuordnung:** Kanal `k` = `2402 + 2·k` MHz (DTM-Konvention); ein
  Lasttest passt zu dieser Zuordnung (Lage und Breite eines WLAN-Kanals stimmen
  überein; der WLAN-Kanal wurde abgeleitet, nicht vom Access Point abgelesen,
  siehe [docs/channel_scanner.md](docs/channel_scanner.md)). Das ist keine
  Pegelkalibrierung.
- **Testbefehle antworten immer mit ACK**, auch wenn der Test nicht startet.
  Nur sich ändernde RSSI-Werte zeigen, dass der Empfänger läuft.
- Ein Einzelkanal-Test lieferte höhere Rohwerte (25–27) als der Durchlauf auf
  demselben Kanal (16–18). Ursache unklar. Der Roh-Ruhepegel schwankte zwischen
  Läufen und Aufbauten (grob 16–18 in einem Aufbau, 20–24 in einem anderen, und
  er änderte sich auch zwischen Läufen im selben Aufbau); die Ursache ist nicht
  geklärt. Kanäle nur innerhalb eines Laufs vergleichen.
- Nur an einem Gerät und einer Firmware-Version getestet.

## Aufbau des Repositorys

```
README.md, README_DE.md, LICENSE
docs/banner.svg              README-Banner
docs/protocol.md            USB-Protokoll, Bootloader, Flash-Aufteilung
docs/flashing.md            Flash-Ablauf, Sicherheitsregeln, beobachtete Ergebnisse
docs/channel_scanner.md     DTM-Empfangspegelmesser, Beispielergebnisse
docs/notes/hidapi_timeout.md  Erkenntnis: hidapi read(n, 0) blockiert
scripts/                    hidapi-Skripte (siehe Tabelle)
tests/                      Offline-Unit-Tests mit hidapi-Stub (kein Gerät nötig)
contrib/radiowatch/         dauerhafter 2,4-GHz-Monitor mit Webseite (Beitrag)
```

| Skript | Verändert Gerät | Zweck |
|---|---|---|
| `query.py` | nein | Version / Hardware-Info (App-Modus) |
| `destroy.py` | **ja** | DESTROY_IMAGE, Wechsel in den Bootloader (mit Bestätigung) |
| `boot_dump.py` | nein | Flash im Bootloader zweimal lesen, bei Gleichheit speichern (neue Datei, nur für dich lesbar) |
| `erase.py` | **ja** | ERASE von `0x2000–0x1E7FF`; braucht `--backup`, vergleicht, fragt `ERASE` |
| `write_restore.py` | **ja** | Sicherung zurückschreiben (Dateiargument Pflicht, Flash muss leer sein), Prüfwort bleibt ungültig |
| `enable.py` | **ja** | ENABLE_FIRMWARE; braucht `--image`, vollständiger Rücklese-Vergleich, fragt `ENABLE` |
| `reboot.py` | **ja** | REBOOT (fragt `REBOOT`, wenn das Prüfwort ungültig ist) |
| `fb150_hid.py` | nein | gemeinsame Hilfsfunktionen (Bibliothek, nicht direkt starten) |
| `rx_rssi_test.py` | nein (nur RAM) | DTM-Empfangstest auf einem Kanal |
| `rx_sweep.py` | nein (nur RAM) | Kanal-Durchlauf 0–39 |

## Tests

Die Tests laufen ohne Gerät, mit einem Stub statt hidapi, und brauchen nur die
Standardbibliothek:

```
python3 -m unittest discover -s tests
```

Sie laufen auch mit `python3 -O`.

## Quellen

- [galileo](https://pypi.org/project/galileo/): quelloffenes Fitbit-Sync-Werkzeug, Aufbau der Versionsantwort.
- AllAboutCircuits, [Teardown Tuesday: Fitbit Charge](https://www.allaboutcircuits.com/news/teardown-tuesday-fitbit-charge-fitness-tracker/) (Platinenfoto des Dongles im Bonus-Abschnitt).
- TI, CC253x/CC254x User's Guide (SWRU191) und CC2540-Datenblatt (SWRS084).
- FCC ID [XRAFB150](https://fccid.io/XRAFB150) (Zulassungsdatum 06.11.2012).
- Ende der Computer-Synchronisation über Fitbit Connect (13. Oktober 2022): [Android Police](https://www.androidpolice.com/fitbit-disconnect-connect-app-october/), [Thurrott](https://www.thurrott.com/wearables/fitbit/270755/fitbit-is-killing-desktop-sync).

## Rechtliches

- Fitbit und Google sind Marken ihrer jeweiligen Inhaber. Der Name Fitbit dient
  hier nur zur Beschreibung der Hardware. Dieses Projekt steht in keiner
  Verbindung zu Fitbit oder Google und wird von ihnen weder unterstützt noch
  gefördert.
- Das Repository enthält keine Fitbit-Firmware, keine Fitbit-Software und keine
  Firmware-Dumps. Es enthält zwei aus der Original-Software ermittelte
  Konstanten, den DESTROY- und den ENABLE-Code, weil sie für die
  Interoperabilität nötig sind. Alles andere sind eigene Beschreibungen,
  Schnittstellendetails und eigene Skripte.
- Nur an eigenen Geräten und im Rahmen der geltenden Funkvorschriften verwenden.

## Lizenz

[MIT](LICENSE)
