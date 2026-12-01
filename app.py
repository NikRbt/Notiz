import os, secrets, sqlite3, time
from contextlib import contextmanager
from functools import wraps
from flask import Flask, g, jsonify, request, session, send_from_directory
from werkzeug.exceptions import HTTPException
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("DATA_DIR", os.path.join(BASE, "data"))
os.makedirs(DATA, exist_ok=True)
DB = os.path.join(DATA, "azubi.db")
UPLOAD_DIR = os.path.join(DATA, "uploads")
ONLINE_SECS = 25                                   # so lange gilt jemand als online
LOGIN_POINTS, VOTE_POINTS, MINE_POINTS, MINE_PER_DAY = 5, 1, 10, 3
MAX_FILE_SIZE = 25 * 1024 * 1024
MAX_DOCUMENT_SIZE = 50000
ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "").strip()
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
if bool(ADMIN_USERNAME) != bool(ADMIN_PASSWORD):
    raise RuntimeError("ADMIN_USERNAME und ADMIN_PASSWORD müssen gemeinsam gesetzt werden")
if ADMIN_USERNAME and not 2 <= len(ADMIN_USERNAME) <= 20:
    raise RuntimeError("ADMIN_USERNAME muss zwischen 2 und 20 Zeichen lang sein")
if ADMIN_PASSWORD and not 12 <= len(ADMIN_PASSWORD) <= 128:
    raise RuntimeError("ADMIN_PASSWORD muss zwischen 12 und 128 Zeichen lang sein")
os.makedirs(UPLOAD_DIR, exist_ok=True)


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
                  PERMANENT_SESSION_LIFETIME=30 * 24 * 3600, MAX_CONTENT_LENGTH=MAX_FILE_SIZE + 1024 * 1024)

SCHEMA = """
create table if not exists users(id integer primary key, name text unique collate nocase, pw text,
  points integer default 0, last_seen integer default 0, last_bonus integer default 0,
  role text not null default 'user', blocked integer not null default 0,
  auth_version integer not null default 0);
create table if not exists app_settings(key text primary key, value text not null);
create table if not exists chat(id integer primary key, user_id integer, text text, ts integer);
create table if not exists polls(id integer primary key, question text, created_by integer, ts integer);
create table if not exists poll_options(id integer primary key, poll_id integer, text text);
create table if not exists votes(poll_id integer, user_id integer, option_id integer, primary key(poll_id, user_id));
create table if not exists awards(user_id integer, day integer, kind text, n integer, primary key(user_id, day, kind));
create table if not exists files(id integer primary key, sender_id integer, recipient_id integer,
  original_name text, stored_name text, size integer, ts integer);
create table if not exists shared_documents(id integer primary key, title text, content text,
  created_by integer, updated_by integer, revision integer default 1, updated integer);
"""
_c = sqlite3.connect(DB)
_c.execute("pragma journal_mode=wal")
_c.executescript(SCHEMA)
user_columns = {row[1] for row in _c.execute("pragma table_info(users)")}
if "role" not in user_columns:
    _c.execute("alter table users add column role text not null default 'user'")
if "blocked" not in user_columns:
    _c.execute("alter table users add column blocked integer not null default 0")
if "auth_version" not in user_columns:
    _c.execute("alter table users add column auth_version integer not null default 0")
_c.commit()


def bootstrap_admin(connection, name, password):
    if connection.execute("select 1 from app_settings where key='admin_bootstrapped'").fetchone():
        return False
    user = connection.execute("select id from users where name=?", (name,)).fetchone()
    password_hash = generate_password_hash(password)
    if user:
        connection.execute(
            "update users set name=?,pw=?,role='admin',blocked=0,auth_version=auth_version+1 where id=?",
            (name, password_hash, user[0]))
    else:
        connection.execute(
            "insert into users(name,pw,role) values(?,?,'admin')", (name, password_hash))
    connection.execute(
        "insert into app_settings(key,value) values('admin_bootstrapped','1')")
    return True


if ADMIN_USERNAME:
    bootstrap_admin(_c, ADMIN_USERNAME, ADMIN_PASSWORD)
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
        user = session_user()
        if not user:
            session.clear()
            return err("Nicht eingeloggt", 401)
        return f(*a, **k)
    return wrap


def admin_required(f):
    @wraps(f)
    @login_required
    def wrap(*a, **k):
        if session.get("role") != "admin":
            return err("Keine Adminrechte", 403)
        return f(*a, **k)
    return wrap


def session_user():
    uid = session.get("uid")
    if not uid:
        return None
    found = rows("select id,name,role,blocked,auth_version from users where id=?", (uid,))
    if not found or found[0]["blocked"] or found[0]["auth_version"] != session.get("auth_version"):
        session.clear()
        return None
    user = found[0]
    session["name"], session["role"] = user["name"], user["role"]
    return user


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
    user = session_user()
    if not user:
        return jsonify(user=None)
    return jsonify(user=dict(id=user["id"], name=user["name"], role=user["role"]))


def start_session(uid, name, role, auth_version):
    session.clear()
    session.permanent = True
    session.update(uid=uid, name=name, role=role, auth_version=auth_version)


@app.post("/api/register")
def register():
    if throttled():
        return err("Zu viele Versuche. Bitte 5 Minuten warten.", 429)
    d = request.get_json(silent=True) or {}
    name = str(d.get("name") or "").strip()
    pw = str(d.get("pw") or "")
    if not 2 <= len(name) <= 20:
        return err("Der Name braucht 2 bis 20 Zeichen")
    if not 8 <= len(pw) <= 128:
        return err("Das Passwort muss zwischen 8 und 128 Zeichen lang sein")
    try:
        uid = run("insert into users(name,pw) values(?,?)",
                  (name, generate_password_hash(pw))).lastrowid
    except sqlite3.IntegrityError:
        return err("Dieser Name ist bereits vergeben", 409)
    FAILS.pop(client_ip(), None)
    start_session(uid, name, "user", 0)
    return jsonify(user=dict(id=uid, name=name, role="user")), 201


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
    if not r or not check_password_hash(r[0]["pw"], pw):
        fail()
        return err("Name oder Passwort falsch", 401)
    if r[0]["blocked"]:
        return err("Dieses Konto ist gesperrt.", 403)
    uid, name = r[0]["id"], r[0]["name"]
    start_session(uid, name, r[0]["role"], r[0]["auth_version"])
    return jsonify(user=dict(id=uid, name=name, role=r[0]["role"]))


@app.post("/api/logout")
def logout():
    if "uid" in session:
        run("update users set last_seen=0 where id=?", (session["uid"],))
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
        online=rows("select id,name from users where blocked=0 and last_seen>? order by name",
                    (now - ONLINE_SECS,)),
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


@app.get("/api/people")
@login_required
def people():
    now = int(time.time())
    return jsonify(rows("select id,name from users where blocked=0 and last_seen>? order by name",
                        (now - ONLINE_SECS,)))


@app.get("/api/admin/users")
@admin_required
def admin_users():
    now = int(time.time())
    counts = rows(
        "select count(*) total,coalesce(sum(blocked),0) blocked,"
        "coalesce(sum(role='admin' and blocked=0),0) admins from users")[0]
    counts["online"] = rows(
        "select count(*) n from users where blocked=0 and last_seen>?",
        (now - ONLINE_SECS,))[0]["n"]
    users = rows(
        "select id,name,role,blocked,points,"
        "case when blocked=0 and last_seen>? then 1 else 0 end online from users order by name",
        (now - ONLINE_SECS,))
    return jsonify(users=users, stats=counts)


@app.patch("/api/admin/users/<int:user_id>")
@admin_required
def admin_update_user(user_id):
    data = request.get_json(silent=True) or {}
    allowed = {"name", "role", "blocked", "password"}
    if not isinstance(data, dict) or not data or set(data) - allowed:
        return err("Ungültige Verwaltungsdaten")
    if "name" in data and not isinstance(data["name"], str):
        return err("Der Anmeldename muss Text sein")
    name = data["name"].strip() if "name" in data else None
    if name is not None and not 2 <= len(name) <= 20:
        return err("Der Anmeldename braucht 2 bis 20 Zeichen")
    if "role" in data and data["role"] not in ("user", "admin"):
        return err("Ungültige Rolle")
    if "blocked" in data and not isinstance(data["blocked"], bool):
        return err("Der Sperrstatus muss wahr oder falsch sein")
    password = data.get("password", "")
    if not isinstance(password, str):
        return err("Das Passwort muss Text sein")
    if password and not 8 <= len(password) <= 128:
        return err("Das Passwort muss zwischen 8 und 128 Zeichen lang sein")
    password_hash = generate_password_hash(password) if password else None
    try:
        with tx():
            found = rows("select * from users where id=?", (user_id,))
            if not found:
                return err("Benutzer nicht gefunden", 404)
            target = found[0]
            name = name if name is not None else target["name"]
            role = data.get("role", target["role"])
            blocked = data.get("blocked", bool(target["blocked"]))
            if user_id == session["uid"] and (role != target["role"] or blocked):
                return err("Das eigene Admin-Konto kann hier weder gesperrt noch herabgestuft werden", 409)

            removes_active_admin = (target["role"] == "admin" and not target["blocked"]
                                    and (role != "admin" or blocked))
            if removes_active_admin and not rows(
                    "select 1 from users where id<>? and role='admin' and blocked=0 limit 1", (user_id,)):
                return err("Der letzte aktive Admin kann nicht gesperrt oder entfernt werden", 409)

            credentials_changed = (password_hash is not None or role != target["role"]
                                   or blocked != bool(target["blocked"]))
            auth_version = target["auth_version"] + (1 if credentials_changed else 0)
            run("update users set name=?,pw=coalesce(?,pw),role=?,blocked=?,"
                "last_seen=case when ? then 0 else last_seen end,auth_version=? where id=?",
                (name, password_hash, role, int(blocked), int(blocked), auth_version, user_id))
            user = rows("select id,name,role,blocked,points,last_seen from users where id=?", (user_id,))[0]
    except sqlite3.IntegrityError:
        return err("Dieser Anmeldename ist bereits vergeben", 409)
    return jsonify(user=user)


@app.delete("/api/admin/users/<int:user_id>")
@admin_required
def admin_delete_user(user_id):
    if user_id == session["uid"]:
        return err("Das eigene Konto kann nicht gelöscht werden", 409)
    shared_files = []
    with tx():
        found = rows("select id,role,blocked from users where id=?", (user_id,))
        if not found:
            return err("Benutzer nicht gefunden", 404)
        target = found[0]
        removes_active_admin = target["role"] == "admin" and not target["blocked"]
        if removes_active_admin and not rows(
                "select 1 from users where id<>? and role='admin' and blocked=0 limit 1", (user_id,)):
            return err("Der letzte aktive Admin kann nicht gelöscht werden", 409)
        shared_files = rows(
            "select stored_name from files where sender_id=? or recipient_id=?", (user_id, user_id))
        run("delete from votes where user_id=?", (user_id,))
        run("delete from awards where user_id=?", (user_id,))
        run("delete from chat where user_id=?", (user_id,))
        run("delete from files where sender_id=? or recipient_id=?", (user_id, user_id))
        run("update polls set created_by=null where created_by=?", (user_id,))
        run("update shared_documents set created_by=null where created_by=?", (user_id,))
        run("update shared_documents set updated_by=null where updated_by=?", (user_id,))
        run("delete from users where id=?", (user_id,))
    for shared_file in shared_files:
        try:
            os.remove(os.path.join(UPLOAD_DIR, shared_file["stored_name"]))
        except FileNotFoundError:
            pass
    return jsonify(ok=True)


@app.get("/api/files")
@login_required
def files():
    uid = session["uid"]
    return jsonify(rows(
        "select f.id,f.original_name,f.size,f.ts,f.sender_id,s.name sender_name,"
        "f.recipient_id,r.name recipient_name from files f "
        "join users s on s.id=f.sender_id join users r on r.id=f.recipient_id "
        "where f.sender_id=? or f.recipient_id=? order by f.id desc limit 100", (uid, uid)))


@app.post("/api/files")
@login_required
def upload_file():
    upload = request.files.get("file")
    if not upload or not upload.filename:
        return err("Bitte zuerst eine Datei auswählen")
    try:
        recipient_id = int(request.form.get("recipient", ""))
    except (TypeError, ValueError):
        return err("Bitte einen Empfänger auswählen")
    uid, now = session["uid"], int(time.time())
    recipient = rows("select id,last_seen from users where id=? and blocked=0", (recipient_id,))
    if not recipient or recipient_id == uid:
        return err("Empfänger nicht gefunden")
    if recipient[0]["last_seen"] <= now - ONLINE_SECS:
        return err("Der Empfänger ist nicht mehr online. Bitte erneut auswählen", 409)

    original_name = str(upload.filename)[:255]
    safe_name = secure_filename(original_name)
    if not safe_name:
        return err("Der Dateiname ist ungültig")
    stored_name = secrets.token_hex(16) + "_" + safe_name
    stored_path = os.path.join(UPLOAD_DIR, stored_name)
    upload.save(stored_path)
    size = os.path.getsize(stored_path)
    if size > MAX_FILE_SIZE:
        os.remove(stored_path)
        return err("Datei zu groß (maximal 25 MB)", 413)
    try:
        with tx():
            file_id = run(
                "insert into files(sender_id,recipient_id,original_name,stored_name,size,ts) "
                "values(?,?,?,?,?,?)",
                (uid, recipient_id, original_name, stored_name, size, now)).lastrowid
    except sqlite3.Error:
        os.remove(stored_path)
        raise
    return jsonify(id=file_id, ok=True), 201


@app.get("/api/files/<int:file_id>/download")
@login_required
def download_file(file_id):
    found = rows("select sender_id,recipient_id,original_name,stored_name from files where id=?", (file_id,))
    if not found:
        return err("Datei nicht gefunden", 404)
    file = found[0]
    if session["uid"] not in (file["sender_id"], file["recipient_id"]):
        return err("Du bist nicht berechtigt, diese Datei herunterzuladen", 403)
    return send_from_directory(UPLOAD_DIR, file["stored_name"], as_attachment=True,
                               download_name=file["original_name"])


def document_data(document):
    updated_by = rows("select name from users where id=?", (document["updated_by"],))
    return dict(id=document["id"], title=document["title"], content=document["content"],
                revision=document["revision"], updated=document["updated"],
                updated_by=updated_by[0]["name"] if updated_by else "?")


@app.get("/api/documents")
@login_required
def documents():
    return jsonify(rows(
        "select d.id,d.title,d.revision,d.updated,u.name updated_by from shared_documents d "
        "left join users u on u.id=d.updated_by order by d.updated desc limit 100"))


@app.post("/api/documents")
@login_required
def create_document():
    data = request.get_json(silent=True) or {}
    title = str(data.get("title") or "").strip()[:100]
    content = data.get("content", "")
    if not title:
        return err("Bitte einen Titel eingeben")
    if not isinstance(content, str) or len(content) > MAX_DOCUMENT_SIZE:
        return err("Der Text darf höchstens 50.000 Zeichen enthalten")
    now = int(time.time())
    with tx():
        doc_id = run(
            "insert into shared_documents(title,content,created_by,updated_by,revision,updated) "
            "values(?,?,?,?,1,?)", (title, content, session["uid"], session["uid"], now)).lastrowid
        document = rows("select * from shared_documents where id=?", (doc_id,))[0]
        result = document_data(document)
    return jsonify(document=result), 201


@app.get("/api/documents/<int:doc_id>")
@login_required
def get_document(doc_id):
    found = rows("select * from shared_documents where id=?", (doc_id,))
    if not found:
        return err("Gemeinsamer Text nicht gefunden", 404)
    return jsonify(document=document_data(found[0]))


@app.patch("/api/documents/<int:doc_id>")
@login_required
def update_document(doc_id):
    data = request.get_json(silent=True) or {}
    revision = ints(data, "revision")
    content = data.get("content")
    if not revision or revision[0] < 1:
        return err("Eine gültige Dokumentversion fehlt")
    if not isinstance(content, str) or len(content) > MAX_DOCUMENT_SIZE:
        return err("Der Text darf höchstens 50.000 Zeichen enthalten")
    with tx():
        found = rows("select * from shared_documents where id=?", (doc_id,))
        if not found:
            return err("Gemeinsamer Text nicht gefunden", 404)
        if found[0]["revision"] != revision[0]:
            return jsonify(error="Der Text wurde zwischenzeitlich geändert", latest=document_data(found[0])), 409
        now = int(time.time())
        run("update shared_documents set content=?,updated_by=?,revision=revision+1,updated=? where id=?",
            (content, session["uid"], now, doc_id))
        document = rows("select * from shared_documents where id=?", (doc_id,))[0]
        result = document_data(document)
    return jsonify(document=result)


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
