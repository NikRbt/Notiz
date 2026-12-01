import os, secrets, sqlite3, time
from contextlib import contextmanager
from functools import wraps
from flask import Flask, g, jsonify, request, session, send_from_directory
from werkzeug.exceptions import HTTPException
from werkzeug.security import generate_password_hash, check_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("DATA_DIR", os.path.join(BASE, "data"))
os.makedirs(DATA, exist_ok=True)
DB = os.path.join(DATA, "azubi.db")
ONLINE_SECS = 25                                   # so lange gilt jemand als online
LOGIN_POINTS, VOTE_POINTS, MINE_POINTS, MINE_PER_DAY = 5, 1, 10, 3


def secret_key():
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    p = os.path.join(DATA, "secret.key")  # sonst einmal erzeugen und dauerhaft speichern (alle Worker nutzen denselben)
    try:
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


app = Flask(__name__, static_folder=None)
app.secret_key = secret_key()
app.config.update(SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",
                  PERMANENT_SESSION_LIFETIME=30 * 24 * 3600)

SCHEMA = """
create table if not exists users(id integer primary key, name text unique collate nocase, pw text,
  points integer default 0, last_seen integer default 0, last_bonus integer default 0);
create table if not exists chat(id integer primary key, user_id integer, text text, ts integer);
create table if not exists polls(id integer primary key, question text, created_by integer, ts integer);
create table if not exists poll_options(id integer primary key, poll_id integer, text text);
create table if not exists votes(poll_id integer, user_id integer, option_id integer, primary key(poll_id, user_id));
create table if not exists awards(user_id integer, day integer, kind text, n integer, primary key(user_id, day, kind));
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


def ints(d, *keys):
    try:
        return [int(d[k]) for k in keys]
    except (KeyError, ValueError, TypeError, OverflowError):
        return None


def find_dir():
    for d in (os.path.join(BASE, "static"), BASE):
        if os.path.isfile(os.path.join(d, "index.html")):
            return d
    return None


@app.route("/")
def index():
    d = find_dir()
    if d:
        return send_from_directory(d, "index.html")
    return ("index.html nicht gefunden.\nErwartet: static/index.html direkt neben app.py\n\nInhalt:\n"
            + "\n".join(sorted(os.listdir(BASE))), 404, {"Content-Type": "text/plain; charset=utf-8"})


@app.get("/health")
def health():
    return "ok"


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
            uid = run("insert into users(name,pw) values(?,?)", (name, generate_password_hash(pw))).lastrowid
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


def polls_payload(uid):
    out = rows("select p.id, p.question, u.name by_name from polls p left join users u on u.id=p.created_by order by p.id desc limit 8")
    for p in out:
        p["by"] = p.pop("by_name")
        p["options"] = rows("select o.id, o.text, (select count(*) from votes v where v.option_id=o.id) n "
                            "from poll_options o where o.poll_id=? order by o.id", (p["id"],))
        my = rows("select option_id from votes where poll_id=? and user_id=?", (p["id"], uid))
        p["my"] = my[0]["option_id"] if my else None
    return out


@app.get("/api/sync")
@login_required
def sync():
    uid, now = session["uid"], int(time.time())
    day, bonus = now // 86400, 0
    with tx():
        if (rows("select last_bonus from users where id=?", (uid,))[0]["last_bonus"] or 0) != day:
            bonus = LOGIN_POINTS
            run("update users set points=points+?, last_bonus=? where id=?", (bonus, day, uid))
        run("update users set last_seen=? where id=?", (now, uid))
    try:
        cs = max(0, int(request.args.get("chat", 0)))
    except ValueError:
        cs = 0
    return jsonify(
        bonus=bonus,
        points=rows("select points from users where id=?", (uid,))[0]["points"],
        online=rows("select name from users where last_seen>? order by name", (now - ONLINE_SECS,)),
        chat=rows("select * from (select c.id,c.text,c.ts,u.name from chat c left join users u on u.id=c.user_id "
                  "where c.id>? order by c.id desc limit 60) order by id", (cs,)),
        board=rows("select name, points from users order by points desc, name limit 10"),
        polls=polls_payload(uid))


@app.post("/api/chat")
@login_required
def chat_post():
    t = str((request.get_json(silent=True) or {}).get("text") or "").strip()[:300]
    if not t:
        return err("Leere Nachricht")
    run("insert into chat(user_id,text,ts) values(?,?,?)", (session["uid"], t, int(time.time())))
    return jsonify(ok=True)


@app.post("/api/polls")
@login_required
def poll_new():
    d = request.get_json(silent=True) or {}
    q = str(d.get("question") or "").strip()[:120]
    raw = d.get("options") if isinstance(d.get("options"), list) else []
    opts = [str(o).strip()[:60] for o in raw if str(o).strip()][:5]
    if len(q) < 3 or len(opts) < 2:
        return err("Eine Frage (mind. 3 Zeichen) und mindestens 2 Antworten angeben")
    with tx():
        pid = run("insert into polls(question,created_by,ts) values(?,?,?)", (q, session["uid"], int(time.time()))).lastrowid
        for o in opts:
            run("insert into poll_options(poll_id,text) values(?,?)", (pid, o))
    return jsonify(ok=True)


@app.post("/api/vote")
@login_required
def vote():
    v = ints(request.get_json(silent=True) or {}, "option")
    uid = session["uid"]
    with tx():
        o = rows("select poll_id from poll_options where id=?", (v[0],)) if v else []
        if not o:
            return err("Diese Antwort gibt es nicht")
        if rows("select 1 from votes where poll_id=? and user_id=?", (o[0]["poll_id"], uid)):
            return err("Du hast bei dieser Umfrage schon abgestimmt")
        run("insert into votes(poll_id,user_id,option_id) values(?,?,?)", (o[0]["poll_id"], uid, v[0]))
        run("update users set points=points+? where id=?", (VOTE_POINTS, uid))
    return jsonify(ok=True)


@app.post("/api/award")
@login_required
def award():
    if (request.get_json(silent=True) or {}).get("kind") != "mine":
        return err("Unbekannte Belohnung")
    uid, day = session["uid"], int(time.time()) // 86400
    with tx():
        n = rows("select n from awards where user_id=? and day=? and kind='mine'", (uid, day))
        n = n[0]["n"] if n else 0
        if n >= MINE_PER_DAY:
            return jsonify(gain=0)
        run("insert or replace into awards(user_id,day,kind,n) values(?,?,'mine',?)", (uid, day, n + 1))
        run("update users set points=points+? where id=?", (MINE_POINTS, uid))
    return jsonify(gain=MINE_POINTS)


if __name__ == "__main__":
    app.run(debug=True, port=5000)
