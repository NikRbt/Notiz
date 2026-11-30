import os, sqlite3, time, uuid
from functools import wraps
from flask import Flask, g, jsonify, request, session, send_from_directory
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("DATA_DIR", os.path.join(BASE, "data"))
UP = os.path.join(DATA, "uploads")
os.makedirs(UP, exist_ok=True)
DB = os.path.join(DATA, "portal.db")

app = Flask(__name__, static_folder="static", static_url_path="/static")
app.secret_key = os.environ.get("SECRET_KEY", "bitte-in-render-aendern")
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024
CHANNELS = ["allgemein", "projekte", "random"]

SCHEMA = """
create table if not exists users(id integer primary key, name text unique, pw text, role text default 'user');
create table if not exists messages(id integer primary key, channel text, user_id integer, text text, ts integer);
create table if not exists todos(id integer primary key, title text, assignee integer, done integer default 0, created_by integer, ts integer);
create table if not exists vacations(id integer primary key, user_id integer, start text, end text, note text);
create table if not exists files(id integer primary key, kind text, orig text, stored text, user_id integer, ts integer);
"""


def init():
    c = sqlite3.connect(DB)
    c.executescript(SCHEMA)
    if not c.execute("select 1 from users").fetchone():
        pw = os.environ.get("ADMIN_PASSWORD", "admin")
        c.execute("insert into users(name,pw,role) values('admin',?,'admin')", (generate_password_hash(pw),))
    c.commit()
    c.close()


init()


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB)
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
    cur = db().execute(q, a)
    db().commit()
    return cur


def err(msg, code=400):
    return jsonify(error=msg), code


def login_required(admin=False):
    def deco(f):
        @wraps(f)
        def wrap(*a, **k):
            if "uid" not in session:
                return err("Nicht eingeloggt", 401)
            if admin and session.get("role") != "admin":
                return err("Nur für Admins", 403)
            return f(*a, **k)
        return wrap
    return deco


@app.route("/")
def index():
    for d in (os.path.join(BASE, "static"), BASE):
        if os.path.exists(os.path.join(d, "index.html")):
            return send_from_directory(d, "index.html")
    return "index.html nicht gefunden. Erwartet: static/index.html neben app.py (im GitHub-Repo prüfen).", 500


@app.get("/api/me")
def me():
    if "uid" not in session:
        return jsonify(user=None)
    return jsonify(user=dict(id=session["uid"], name=session["name"], role=session["role"]))


@app.post("/api/login")
def login():
    d = request.get_json(silent=True) or {}
    rs = rows("select * from users where name=?", (d.get("name", "").strip(),))
    if not rs or not check_password_hash(rs[0]["pw"], d.get("pw", "")):
        return err("Name oder Passwort falsch", 401)
    u = rs[0]
    session.update(uid=u["id"], name=u["name"], role=u["role"])
    return jsonify(user=dict(id=u["id"], name=u["name"], role=u["role"]))


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/users")
@login_required()
def users():
    return jsonify(rows("select id,name,role from users order by name"))


@app.post("/api/users")
@login_required(admin=True)
def add_user():
    d = request.get_json(silent=True) or {}
    name, pw = d.get("name", "").strip(), d.get("pw", "")
    if not name or len(pw) < 4:
        return err("Name und Passwort (mind. 4 Zeichen) nötig")
    try:
        run("insert into users(name,pw,role) values(?,?,?)",
            (name, generate_password_hash(pw), "admin" if d.get("role") == "admin" else "user"))
    except sqlite3.IntegrityError:
        return err("Name existiert schon")
    return jsonify(ok=True)


@app.delete("/api/users/<int:uid>")
@login_required(admin=True)
def del_user(uid):
    if uid == session["uid"]:
        return err("Du kannst dich nicht selbst löschen")
    run("delete from users where id=?", (uid,))
    return jsonify(ok=True)


@app.get("/api/messages")
@login_required()
def messages():
    ch = request.args.get("channel", "allgemein")
    after = int(request.args.get("after", 0))
    return jsonify(rows(
        "select m.id,m.text,m.ts,m.user_id,u.name from messages m left join users u on u.id=m.user_id "
        "where m.channel=? and m.id>? order by m.id desc limit 200", (ch, after))[::-1])


@app.post("/api/messages")
@login_required()
def post_message():
    d = request.get_json(silent=True) or {}
    text = (d.get("text") or "").strip()[:2000]
    if d.get("channel") not in CHANNELS or not text:
        return err("Ungültige Nachricht")
    run("insert into messages(channel,user_id,text,ts) values(?,?,?,?)",
        (d["channel"], session["uid"], text, int(time.time())))
    return jsonify(ok=True)


@app.get("/api/todos")
@login_required()
def todos():
    return jsonify(rows(
        "select t.*, u.name as assignee_name from todos t left join users u on u.id=t.assignee "
        "order by t.done, t.id desc"))


@app.post("/api/todos")
@login_required()
def add_todo():
    d = request.get_json(silent=True) or {}
    title = (d.get("title") or "").strip()[:300]
    if not title:
        return err("Titel fehlt")
    run("insert into todos(title,assignee,created_by,ts) values(?,?,?,?)",
        (title, d.get("assignee") or None, session["uid"], int(time.time())))
    return jsonify(ok=True)


@app.patch("/api/todos/<int:tid>")
@login_required()
def toggle_todo(tid):
    run("update todos set done=1-done where id=?", (tid,))
    return jsonify(ok=True)


@app.delete("/api/todos/<int:tid>")
@login_required()
def del_todo(tid):
    run("delete from todos where id=?", (tid,))
    return jsonify(ok=True)


@app.get("/api/vacations")
@login_required()
def vacations():
    return jsonify(rows(
        "select v.*, u.name from vacations v left join users u on u.id=v.user_id order by v.start"))


@app.post("/api/vacations")
@login_required()
def add_vacation():
    d = request.get_json(silent=True) or {}
    s, e = d.get("start", ""), d.get("end", "")
    if not s or not e or e < s:
        return err("Bitte gültigen Zeitraum angeben")
    run("insert into vacations(user_id,start,end,note) values(?,?,?,?)",
        (session["uid"], s, e, (d.get("note") or "")[:200]))
    return jsonify(ok=True)


@app.delete("/api/vacations/<int:vid>")
@login_required()
def del_vacation(vid):
    r = rows("select user_id from vacations where id=?", (vid,))
    if r and (r[0]["user_id"] == session["uid"] or session["role"] == "admin"):
        run("delete from vacations where id=?", (vid,))
        return jsonify(ok=True)
    return err("Nicht erlaubt", 403)


@app.get("/api/files")
@login_required()
def files():
    return jsonify(rows(
        "select f.id,f.kind,f.orig,f.ts,f.user_id,u.name from files f left join users u on u.id=f.user_id "
        "where f.kind=? order by f.id desc", (request.args.get("kind", "doc"),)))


@app.post("/api/files")
@login_required()
def upload():
    f = request.files.get("file")
    kind = request.form.get("kind", "doc")
    if not f or not f.filename or kind not in ("doc", "template"):
        return err("Keine Datei")
    stored = uuid.uuid4().hex + "_" + secure_filename(f.filename)
    f.save(os.path.join(UP, stored))
    run("insert into files(kind,orig,stored,user_id,ts) values(?,?,?,?,?)",
        (kind, f.filename, stored, session["uid"], int(time.time())))
    return jsonify(ok=True)


@app.get("/api/files/<int:fid>/download")
@login_required()
def download(fid):
    r = rows("select * from files where id=?", (fid,))
    if not r:
        return err("Nicht gefunden", 404)
    return send_from_directory(UP, r[0]["stored"], as_attachment=True, download_name=r[0]["orig"])


@app.delete("/api/files/<int:fid>")
@login_required()
def del_file(fid):
    r = rows("select * from files where id=?", (fid,))
    if r and (r[0]["user_id"] == session["uid"] or session["role"] == "admin"):
        try:
            os.remove(os.path.join(UP, r[0]["stored"]))
        except OSError:
            pass
        run("delete from files where id=?", (fid,))
        return jsonify(ok=True)
    return err("Nicht erlaubt", 403)


@app.errorhandler(413)
def too_big(_):
    return err("Datei zu groß (max. 25 MB)", 413)


if __name__ == "__main__":
    app.run(debug=True, port=5000)
