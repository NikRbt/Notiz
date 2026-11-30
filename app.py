from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, render_template

app = Flask(__name__)

# Hier den lokalen Ordner mit den Obsidian-Tagesnotizen eintragen.
OBSIDIAN_PATH = Path(r"C:\work\Obsidian\01 Journal\Nik")

WOCHENTAGE = (
    "Montag",
    "Dienstag",
    "Mittwoch",
    "Donnerstag",
    "Freitag",
    "Samstag",
    "Sonntag",
)

EMOJI_RE = re.compile(
    "["
    "\U0001f000-\U0001faff"
    "\u2300-\u23ff"
    "\u2600-\u27bf"
    "\ufe0f"
    "\u200d"
    "\u20e3"
    "\U000e0020-\U000e007f"
    "]"
    "|[\U0001f1e6-\U0001f1ff]{2}"
)


def bereinige_inhalt(inhalt: str) -> str:
    """Entfernt Markdown-Syntax und Obsidian-Metadaten aus einem Notiztext."""
    inhalt = re.sub(
        r"\A---[ \t]*\r?\n.*?\r?\n(?:---|\.\.\.)[ \t]*(?:\r?\n|$)",
        "",
        inhalt,
        count=1,
        flags=re.DOTALL,
    )
    inhalt = re.sub(
        r"^[ \t]*```(?:dataview|dataviewjs)\b[^\r\n]*\r?\n.*?^[ \t]*```[ \t]*$",
        "",
        inhalt,
        flags=re.IGNORECASE | re.MULTILINE | re.DOTALL,
    )
    inhalt = re.sub(
        r"^[ \t]*#{1,6}[ \t]*Tägliche Notizen[ \t]*#*[ \t]*$",
        "",
        inhalt,
        flags=re.IGNORECASE | re.MULTILINE,
    )

    def bereinige_zeile(zeile: str) -> str:
        zeile = re.sub(r"^[ \t]{0,3}#{1,6}[ \t]+", "", zeile)
        zeile = re.sub(r"^[ \t]*>[ \t]?", "", zeile)
        zeile = re.sub(
            r"^([ \t]*(?:[-+*][ \t]+)?)\[[ xX]\][ \t]*",
            r"\1",
            zeile,
        )
        zeile = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", zeile)
        zeile = re.sub(r"\[\[([^\]]+)\]\]", r"\1", zeile)
        zeile = re.sub(r"!?\[([^\]]+)\]\([^)]+\)", r"\1", zeile)
        zeile = re.sub(r"(?<![\w#])#[\w/-]+", "", zeile)
        zeile = re.sub(r"\^[A-Za-z0-9_-]+(?=\W|$)", "", zeile)
        zeile = zeile.replace("|", " ")
        zeile = re.sub(r"\*\*|__|~~|==|`{1,3}|[*_]", "", zeile)
        zeile = re.sub(r"[ \t]{2,}", " ", zeile)
        return zeile.strip()

    inhalt = "\n".join(bereinige_zeile(zeile) for zeile in inhalt.splitlines())
    inhalt = EMOJI_RE.sub("", inhalt)
    inhalt = re.sub(r"\n(?=- )", "\n\n", inhalt)
    inhalt = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", inhalt)
    return inhalt.strip()


def _datum_aus_text(text: str) -> dt.date | None:
    """Liest gängige Datumsangaben aus Dateinamen oder Pfadbestandteilen."""
    muster = (
        r"(?<!\d)(\d{4})[-_.](\d{1,2})[-_.](\d{1,2})(?!\d)",
        r"(?<!\d)(\d{4})(\d{2})(\d{2})(?!\d)",
    )
    for mustertext in muster:
        for treffer in re.finditer(mustertext, text):
            try:
                return dt.date(*(int(teil) for teil in treffer.groups()))
            except ValueError:
                continue

    muster = r"(?<!\d)(\d{1,2})[-_.](\d{1,2})[-_.](\d{4})(?!\d)"
    for treffer in re.finditer(muster, text):
        tag, monat, jahr = (int(teil) for teil in treffer.groups())
        try:
            return dt.date(jahr, monat, tag)
        except ValueError:
            continue
    return None


def _datum_aus_ordnerstruktur(datei: Path, basis: Path) -> dt.date | None:
    """Ergänzt ISO-Wochenpfade, wenn der Dateiname nur den Monatstag enthält."""
    try:
        teile = datei.relative_to(basis).parts
    except ValueError:
        teile = datei.parts

    jahr = None
    monat = None
    kw = None
    for teil in teile[:-1]:
        if re.fullmatch(r"\d{4}", teil):
            jahr = int(teil)
        kw_match = re.fullmatch(r"KW[\s_-]*(\d{1,2})", teil, re.IGNORECASE)
        if kw_match:
            kw = int(kw_match.group(1))
        if re.fullmatch(r"\d{1,2}", teil):
            nummer = int(teil)
            if 1 <= nummer <= 12:
                monat = nummer

    if jahr is None or monat is None or kw is None:
        return None

    tag_match = re.fullmatch(r"0?(\d{1,2})", datei.stem)
    if not tag_match:
        return None
    tag = int(tag_match.group(1))
    if not 1 <= tag <= 31:
        return None

    try:
        datum = dt.date(jahr, monat, tag)
    except ValueError:
        return None
    iso_jahr, iso_kw, _ = datum.isocalendar()
    if iso_jahr == jahr and iso_kw == kw:
        return datum
    return None


def _datum_der_datei(datei: Path, basis: Path) -> dt.date | None:
    datum = _datum_aus_text(datei.stem)
    if datum is None:
        datum = _datum_aus_text(str(datei.parent))
    if datum is None:
        datum = _datum_aus_ordnerstruktur(datei, basis)
    return datum


def _wochenbereich(jahr: int, kw: int) -> tuple[dt.date, dt.date]:
    montag = dt.date.fromisocalendar(jahr, kw, 1)
    return montag, montag + dt.timedelta(days=6)


def _wochen_text(jahr: int, kw: int) -> tuple[str, str]:
    start, ende = _wochenbereich(jahr, kw)
    return start.strftime("%d.%m.%Y"), ende.strftime("%d.%m.%Y")


def lese_notizen(basis: Path) -> tuple[dict[tuple[int, int], dict[dt.date, str]], list[str], str | None]:
    """Liest alle Markdown-Dateien ein und gruppiert ihren bereinigten Text."""
    if not basis.is_dir():
        return {}, [], f"Der Obsidian-Ordner wurde nicht gefunden: {basis}"

    gruppiert: dict[tuple[int, int], dict[dt.date, list[str]]] = defaultdict(
        lambda: defaultdict(list)
    )
    fehler: list[str] = []
    try:
        dateien = sorted(
            (datei for datei in basis.rglob("*") if datei.is_file() and datei.suffix.lower() == ".md"),
            key=lambda datei: str(datei).casefold(),
        )
    except OSError as exc:
        return {}, [], f"Der Notizordner konnte nicht durchsucht werden: {exc}"

    for datei in dateien:
        datum = _datum_der_datei(datei, basis)
        if datum is None:
            continue
        try:
            inhalt = bereinige_inhalt(datei.read_text(encoding="utf-8"))
        except (OSError, UnicodeError) as exc:
            fehler.append(f"{datei.name}: {exc}")
            continue
        if inhalt:
            iso_jahr, iso_kw, _ = datum.isocalendar()
            gruppiert[(iso_jahr, iso_kw)][datum].append(inhalt)

    wochen = {
        schluessel: {
            datum: "\n\n".join(inhalte)
            for datum, inhalte in tage.items()
        }
        for schluessel, tage in gruppiert.items()
    }
    return wochen, fehler, None


def wochenliste() -> tuple[list[dict[str, Any]], list[str], str | None]:
    """Liefert die Wochenübersicht und den Scan-Status für die API."""
    wochen, fehler, fehlertext = datenbestand()
    heute = dt.date.today()
    aktuelle_woche = heute.isocalendar()[:2]
    ergebnis = []

    for jahr, kw in sorted(wochen, reverse=True):
        start, ende = _wochenbereich(jahr, kw)
        ergebnis.append(
            {
                "jahr": jahr,
                "kw": kw,
                "aktuell": (jahr, kw) == aktuelle_woche,
                "tage_mit_notizen": len(wochen[(jahr, kw)]),
                "start": start.isoformat(),
                "ende": ende.isoformat(),
            }
        )
    return ergebnis, fehler, fehlertext


_cache_root: Path | None = None
_cache_daten: tuple[dict[tuple[int, int], dict[dt.date, str]], list[str], str | None] | None = None


def datenbestand() -> tuple[dict[tuple[int, int], dict[dt.date, str]], list[str], str | None]:
    """Liest das Journal beim ersten API-Aufruf ein und nutzt danach den Cache."""
    global _cache_root, _cache_daten
    basis = Path(OBSIDIAN_PATH)
    if _cache_daten is None or _cache_root != basis:
        _cache_root = basis
        _cache_daten = lese_notizen(basis)
    return _cache_daten


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/wochen")
def api_wochen():
    wochen, fehler, fehlertext = wochenliste()
    if fehlertext:
        return jsonify({"wochen": [], "fehler": fehlertext, "warnungen": fehler}), 503
    if not wochen:
        meldung = "Keine lesbaren Tagesnotizen mit einem erkennbaren Datum gefunden."
        if fehler:
            meldung += f" {len(fehler)} Datei(en) konnten nicht gelesen werden."
        return jsonify({"wochen": [], "fehler": meldung, "warnungen": fehler}), 404
    return jsonify({"wochen": wochen, "warnungen": fehler})


@app.get("/api/woche/<int:jahr>/<int:kw>")
def api_woche(jahr: int, kw: int):
    try:
        montag, _ = _wochenbereich(jahr, kw)
    except ValueError:
        return jsonify({"fehler": "Ungültiges Jahr oder ungültige Kalenderwoche."}), 400

    wochen, fehler, fehlertext = datenbestand()
    if fehlertext:
        return jsonify({"fehler": fehlertext, "warnungen": fehler}), 503
    notizen = wochen.get((jahr, kw))
    if not notizen:
        return jsonify({"fehler": f"Für KW {kw:02d}/{jahr} wurden keine Notizen gefunden."}), 404

    tage = []
    for versatz, wochentag in enumerate(WOCHENTAGE):
        datum = montag + dt.timedelta(days=versatz)
        tage.append(
            {
                "datum": datum.isoformat(),
                "wochentag": wochentag,
                "inhalt": notizen.get(datum, ""),
            }
        )
    start, ende = _wochen_text(jahr, kw)
    return jsonify(
        {
            "jahr": jahr,
            "kw": kw,
            "bereich": f"{start} – {ende}",
            "tage": tage,
            "warnungen": fehler,
        }
    )


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
