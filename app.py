import os
from flask import Flask, send_from_directory

BASE = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__, static_folder=None)


def find_dir():
    """index.html in static/ oder direkt neben app.py suchen."""
    for d in (os.path.join(BASE, "static"), BASE):
        if os.path.isfile(os.path.join(d, "index.html")):
            return d
    return None


@app.route("/")
def index():
    d = find_dir()
    if d:
        return send_from_directory(d, "index.html")
    inhalt = "\n".join(sorted(os.listdir(BASE)))
    return ("index.html nicht gefunden.\n"
            "Erwartet wird: static/index.html direkt neben app.py\n\n"
            "Ordner der App: " + BASE + "\nInhalt:\n" + inhalt,
            404, {"Content-Type": "text/plain; charset=utf-8"})


@app.get("/health")
def health():
    return "ok"


if __name__ == "__main__":
    app.run(debug=True, port=5000)
