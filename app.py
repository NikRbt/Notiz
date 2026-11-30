import os, sqlite3, time, secrets
from contextlib import contextmanager
from functools import wraps
from flask import Flask, g, jsonify, request, session, send_from_directory
from werkzeug.exceptions import HTTPException
from werkzeug.security import generate_password_hash, check_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("DATA_DIR", os.path.join(BASE, "data"))
os.makedirs(DATA, exist_ok=True)
DB = os.path.join(DATA, "pixelboerse.db")

N = 48                                              # Leinwand N x N
ROUND = int(os.environ.get("ROUND_SECONDS", 1800))  # Wettrunde in Sekunden
START, CAP, TICK, MAXPRICE = 100, 300, 20, 50       # Startgeld, Einkommens-Deckel, Sek. pro Münze, Max-Preis


def secret_key():
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    p = os.path.join(DATA, "secret.key")  # sonst: einmal zufällig erzeugen und dauerhaft speichern
    try:  # O_EXCL: bei mehreren Workern gewinnt genau einer, alle lesen danach denselben Schlüssel
        fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    for _ in range(50):
        with open(p) as f:
            key = f.read().strip()
        if key:
            return key
        time.sleep(0.1)
    raise RuntimeError("secret.key ist leer")


app = Flask(__name__, static_folder="static", static_url_path="/static")
app.secret_key = secret_key()
app.config.update(SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",
                  PERMANENT_SESSION_LIFETIME=30 * 24 * 3600)

SCHEMA = """
create table if not exists users(id integer primary key, name text unique collate nocase, pw text, coins integer, last_tick integer);
create table if not exists pixels(x integer, y integer, color integer, owner integer, price integer, primary key(x,y));
create table if not exists log(id integer primary key, x integer, y integer);
create table if not exists rounds(id integer primary key, ends integer, resolved integer default 0, winner integer);
create table if not exists bets(id integer primary key, round_id integer, user_id integer, color integer, stake integer);
"""
_c = sqlite3.connect(DB)
_c.execute("pragma journal_mode=wal")
_c.executescript(SCHEMA)
_c.commit()
_c.close()


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB, timeout=15, isolation_level=None)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_):
    d = g.pop("db", None)
    if d:
        d.close()


def rows(q, a=()):
    return [dict(r) for r in db().execute(q, a).fetchall()]


def run(q, a=()):
    return db().execute(q, a)


@contextmanager
def tx():
    d = db()
    d.execute("begin immediate")
    try:
        yield
        d.execute("commit")
    except BaseException:
        d.execute("rollback")
        raise


def err(msg, code=400):
    return jsonify(error=msg), code


def login_required(f):
    @wraps(f)
    def wrap(*a, **k):
        if "uid" not in session or not rows("select 1 from users where id=?", (session["uid"],)):
            session.clear()
            return err("Nicht eingeloggt", 401)
        return f(*a, **k)
    return wrap


@app.errorhandler(Exception)
def on_error(e):
    http = isinstance(e, HTTPException)
    if not http:
        app.logger.exception(e)
    if request.path.startswith("/api/"):
        return jsonify(error=e.description if http else "Serverfehler"), (e.code if http else 500)
    return e if http else ("Serverfehler", 500)


FAILS = {}


def client_ip():
    return request.headers.get("X-Forwarded-For", "").split(",")[0].strip() or request.remote_addr or "?"


def throttled():
    now, ip = time.time(), client_ip()
    FAILS[ip] = [t for t in FAILS.get(ip, []) if now - t < 300]
    return len(FAILS[ip]) >= 10


def fail():
    FAILS.setdefault(client_ip(), []).append(time.time())


def earn(uid):  # in einer Transaktion aufrufen
    u = rows("select coins,last_tick from users where id=?", (uid,))[0]
    now = int(time.time())
    gain = (now - u["last_tick"]) // TICK
    if gain > 0:
        add = max(0, min(gain, CAP - u["coins"]))
        run("update users set coins=coins+?, last_tick=? where id=?", (add, now - (now - u["last_tick"]) % TICK, uid))


def settle_rounds():  # in einer Transaktion aufrufen
    now = int(time.time())
    for r in rows("select * from rounds where resolved=0 and ends<=?", (now,)):
        cnt = rows("select color, count(*) n from pixels group by color order by n desc, color")
        win = cnt[0]["color"] if cnt else None
        bets = rows("select * from bets where round_id=?", (r["id"],))
        pot = sum(b["stake"] for b in bets)
        winners = [b for b in bets if b["color"] == win]
        ws = sum(b["stake"] for b in winners)
        for b in (winners if ws else bets):  # niemand richtig getippt -> Einsätze zurück
            back = pot * b["stake"] // ws if ws else b["stake"]
            run("update users set coins=coins+? where id=?", (back, b["user_id"]))
        run("update rounds set resolved=1, winner=? where id=?", (win, r["id"]))
    if not rows("select 1 from rounds where resolved=0"):
        run("insert into rounds(ends) values(?)", (now + ROUND,))


@app.route("/")
def index():
    for d in (os.path.join(BASE, "static"), BASE):
        if os.path.exists(os.path.join(d, "index.html")):
            return send_from_directory(d, "index.html")
    return "index.html nicht gefunden. Erwartet: static/index.html neben app.py.", 500


@app.get("/api/me")
def me():
    if "uid" not in session or not rows("select 1 from users where id=?", (session["uid"],)):
        return jsonify(user=None)
    return jsonify(user=dict(id=session["uid"], name=session["name"]))


@app.post("/api/login")
def login():
    if throttled():
        return err("Zu viele Fehlversuche. Bitte 5 Minuten warten.", 429)
    d = request.get_json(silent=True) or {}
    name, pw = str(d.get("name") or "").strip(), str(d.get("pw") or "")
    if not 2 <= len(name) <= 20:
        return err("Der Name braucht 2 bis 20 Zeichen")
    if len(pw) < 4:
        return err("Das Passwort braucht mindestens 4 Zeichen")
    r = rows("select * from users where name=?", (name,))
    if r:
        if not check_password_hash(r[0]["pw"], pw):
            fail()
            return err("Passwort falsch", 401)
        uid, name = r[0]["id"], r[0]["name"]
    else:
        inv = os.environ.get("INVITE_CODE")
        if inv and d.get("code") != inv:
            fail()
            return err("Neuer Name: Einladungscode fehlt oder ist falsch", 403)
        try:
            uid = run("insert into users(name,pw,coins,last_tick) values(?,?,?,?)",
                      (name, generate_password_hash(pw), START, int(time.time()))).lastrowid
        except sqlite3.IntegrityError:
            return err("Name wurde gerade vergeben, bitte nochmal versuchen", 409)
    session.clear()
    session.permanent = True
    session.update(uid=uid, name=name)
    return jsonify(user=dict(id=uid, name=name))


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/state")
@login_required
def state():
    uid = session["uid"]
    with tx():
        earn(uid)
        settle_rounds()
    try:
        since = max(0, int(request.args.get("since", 0)))
    except ValueError:
        since = 0
    last = rows("select coalesce(max(id),0) m from log")[0]["m"]
    full = since == 0 or since > last  # since > last: Datenbank wurde zurückgesetzt
    base = "select p.x,p.y,p.color,p.price,u.name owner from pixels p left join users u on u.id=p.owner"
    px = rows(base) if full else rows(
        base + " where exists(select 1 from log l where l.id>? and l.x=p.x and l.y=p.y)", (since,))
    r = rows("select * from rounds where resolved=0")[0]
    prev = rows("select winner from rounds where resolved=1 order by id desc limit 1")
    return jsonify(
        coins=rows("select coins from users where id=?", (uid,))[0]["coins"],
        last=last, full=full, pixels=px,
        round=dict(ends_in=max(0, r["ends"] - int(time.time())),
                   pot=rows("select coalesce(sum(stake),0) s from bets where round_id=?", (r["id"],))[0]["s"],
                   mine=rows("select color, sum(stake) s from bets where round_id=? and user_id=? group by color",
                             (r["id"], uid))),
        counts=rows("select color, count(*) n from pixels group by color order by n desc, color limit 5"),
        prev=prev[0]["winner"] if prev else None, has_prev=bool(prev),
        board=rows("select name, coins from users order by coins desc, name limit 10"))


def ints(d, *keys):
    try:
        return [int(d[k]) for k in keys]
    except (KeyError, ValueError, TypeError, OverflowError):
        return None


@app.post("/api/paint")
@login_required
def paint():
    v = ints(request.get_json(silent=True) or {}, "x", "y", "color")
    if not v or not (0 <= v[0] < N and 0 <= v[1] < N and 0 <= v[2] < 16):
        return err("Ungültiger Pixel oder ungültige Farbe")
    x, y, c = v
    uid = session["uid"]
    with tx():
        earn(uid)
        p = rows("select * from pixels where x=? and y=?", (x, y))
        p = p[0] if p else None
        own = bool(p and p["owner"] == uid)
        cost = 0 if own else (p["price"] if p else 1)
        coins = rows("select coins from users where id=?", (uid,))[0]["coins"]
        if cost > coins:
            return err("Zu wenig Münzen (Preis: %d, du hast %d)" % (cost, coins))
        if cost:
            run("update users set coins=coins-? where id=?", (cost, uid))
            if p and p["owner"]:
                run("update users set coins=coins+? where id=?", (cost, p["owner"]))
        price = p["price"] if own else min(cost + 1, MAXPRICE)
        run("insert or replace into pixels(x,y,color,owner,price) values(?,?,?,?,?)", (x, y, c, uid, price))
        run("insert into log(x,y) values(?,?)", (x, y))
    return jsonify(ok=True)


@app.post("/api/bet")
@login_required
def bet():
    v = ints(request.get_json(silent=True) or {}, "color", "stake")
    if not v or not 0 <= v[0] < 16 or v[1] < 1:
        return err("Bitte eine Farbe und einen Einsatz von mindestens 1 angeben")
    c, stake = v
    uid = session["uid"]
    with tx():
        earn(uid)
        settle_rounds()
        coins = rows("select coins from users where id=?", (uid,))[0]["coins"]
        if stake > coins:
            return err("Zu wenig Münzen (du hast %d)" % coins)
        r = rows("select id from rounds where resolved=0")[0]
        run("update users set coins=coins-? where id=?", (stake, uid))
        run("insert into bets(round_id,user_id,color,stake) values(?,?,?,?)", (r["id"], uid, c, stake))
    return jsonify(ok=True)


if __name__ == "__main__":
    app.run(debug=True, port=5000)
