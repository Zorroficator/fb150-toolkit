# Radio Watch (contrib)

Deutsch | [English](README.md)

Ein dauerhaft laufender 2,4-GHz-Monitor auf Basis des Kanalscanners. Er läuft
als Dienst auf einem Linux-Rechner mit eingestecktem Dongle und liefert eine
Webseite: Live-Spektrum, Wasserfall (letzte 5 Minuten oder letzte 24 Stunden),
eine Liste, wer gerade sendet, ein Ereignisprotokoll und die Auslastung pro
Stunde.

Dieser Ordner ist ein Beitrag und nicht Teil des Kern-Toolkits. Er spricht
`/dev/hidraw` direkt an und nutzt `scripts/fb150_hid.py` nicht.

## Was an den Dongle geht

Nur die Versionsabfrage `02 01`, TEST_RECEIVER Typ 0 `04 0B 00 k` (k 0-39),
READ_RSSI `02 10` und TEST_END Typ 0 `03 0C 00`. `Dongle.allowed()` prüft
jeden Frame vor dem Schreiben. Es wird nichts gesendet und der Flash nie
berührt. Ein laufender Empfangstest wird bei Fehlern und bei SIGTERM beendet.
`tests/test_radiowatch.py` prüft die Liste erlaubter Befehle, den Ablauf eines
ganzen Durchlaufs und beide Aufräumwege.

## Woher die Daten kommen

- **Dongle:** ein Durchlauf über 40 Kanäle pro Sekunde, 8 READ_RSSI-Werte pro
  Kanal. Daraus entstehen Spektrum, Wasserfall und Auslastung.
- **WLAN:** `iw dev wlan0 scan passive` auf dem Rechner, einmal pro Minute.
  Netzwerknamen, Kanäle und dBm.
- **Bluetooth LE:** `bluetoothctl scan`, einmal pro Minute. Geräte werden
  gezählt. Einen Namen bekommen nur Geräte aus `known.json` oder gekoppelte.
- **Mikrowelle:** eine Schätzung. Breite Energie über 2442-2480 MHz in 3
  Durchläufen hintereinander startet das Ereignis, 5 ruhige beenden es.

## dBm-Werte (angenommen, nicht kalibriert)

"dBm-Versatz unbekannt" aus dem Haupt-README gilt weiter. Radio Watch startet
mit `dBm = roh - 94`, einem Startwert, der an diesem Dongle nicht gemessen
wurde. Sobald ein WLAN zwischen -90 und -50 dBm in Reichweite ist, passt es
den Versatz anhand der WLAN-Messwerte des Rechners an und speichert ihn in
`calibration.json`. Stärkere Netze werden übersprungen, weil die Rohwerte
dort sättigen. dBm-Zahlen sind Schätzungen auf wenige dB, die Rohwerte sind
die eigentlichen Daten.

## Voraussetzungen

- Linux mit Dongle, Python 3.9+ (nur Standardbibliothek).
- `iw`, `iproute2` und `bluez` für die WLAN- und Bluetooth-Listen. Ohne sie
  läuft der Dongle-Teil trotzdem.
- Root, oder eine udev-Regel, die dem Dienstnutzer Zugriff auf `/dev/hidraw`
  gibt. `iw scan` braucht ebenfalls root.
- Der Dienst belegt den Dongle. Vor `rx_sweep.py` oder anderen Skripten den
  Dienst stoppen.

## Starten

```
sudo RW_DATA=/tmp/rw python3 contrib/radiowatch/radiowatch.py
# http://localhost:8650/ öffnen
```

| Variable | Standard | Bedeutung |
|---|---|---|
| `RW_DATA` | `/var/lib/radiowatch` | Datenordner |
| `RW_BIND` | `0.0.0.0` | Adresse, auf der gelauscht wird |
| `RW_PORT` | `8650` | HTTP-Port |
| `RW_WLAN` | `wlan0` | WLAN-Schnittstelle für den passiven Scan |

Für eigene Namen `known.example.json` nach `known.json` kopieren (neben das
Skript oder nach `RW_DATA`) und anpassen. Bluetooth-Schlüssel sind eine
MAC-Adresse oder `name:<beworbener Name>`. `known.json` steht in
`.gitignore`.

## Als Dienst einrichten

```
sudo install -d /opt/radiowatch /var/lib/radiowatch
sudo install -m 644 contrib/radiowatch/{radiowatch.py,index.html} /opt/radiowatch/
sudo install -m 644 contrib/radiowatch/radiowatch.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now radiowatch
```

Die Unit lauscht auf 127.0.0.1. Davor einen Reverse-Proxy setzen, oder
`RW_BIND=0.0.0.0` setzen und den Port in der Firewall begrenzen. Die Seite
nutzt relative URLs und läuft daher auch unter einem Unterpfad wie `/radio/`.

## HTTP-Endpunkte (nur lesend)

| Pfad | Liefert |
|---|---|
| `/` | die Seite |
| `/api/snapshot` | aktueller Zustand und der 5-Minuten-Wasserfall |
| `/api/stream` | Server-Sent Events, eines pro Durchlauf |
| `/api/history?hours=24` | eine Zeile pro Minute, bis zu 168 Stunden |

## Geschriebene Dateien

In `RW_DATA`, etwa 1 MB pro Tag: `minutes-JJJJ-MM-TT.csv` (Auslastung und
Spitzenwert pro Kanal, eine Zeile pro Minute), `events-JJJJ-MM-TT.jsonl`,
`waterfall.json` (beim Start wiederhergestellt, wenn jünger als 15 Minuten),
`calibration.json` und `seen_networks.json`. Nichts wird automatisch
gelöscht.

## Stand

Geprüft an einem Dongle (App-Firmware 2.5) auf einem Raspberry Pi 5 mit
Debian 13, seit dem 06.12.2026 als Dienst in Betrieb. Mikrowellenerkennung und
dBm-Anpassung sind Heuristiken.
