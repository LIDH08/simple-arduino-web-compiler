#!/usr/bin/env python3
"""Arduino Web - colar codigo Arduino, compilar com arduino-cli e descarregar o .bin/.hex."""
import hmac
import io
import json
import os
import posixpath
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import zipfile

from flask import Flask, Response, abort, jsonify, render_template, request, send_file, send_from_directory
from werkzeug.exceptions import HTTPException
from werkzeug.utils import secure_filename

DATA = os.environ.get("DATA_DIR", "/data")
PROJ = os.path.join(DATA, "projects")
OUT = os.path.join(DATA, "output")
CACHE = os.path.join(DATA, "cache")
CFG = os.path.join(DATA, "arduino-cli.yaml")
USER = os.environ.get("APP_USER", "admin")
PASSWORD = os.environ.get("APP_PASSWORD", "")
DEFAULT_FQBN = os.environ.get("DEFAULT_FQBN", "esp32:esp32:esp32s3")

for _d in (PROJ, OUT, CACHE):
    os.makedirs(_d, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024 * 1024

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,62}$")
FILE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_\-.]{0,80}\.(ino|h|hpp|c|cpp)$")
FQBN_RE = re.compile(r"^[\w\-.]+:[\w\-.]+:[\w\-.]+(:[\w\-.=,]+)?$")
LIB_RE = re.compile(r"^[\w\- .+()@]{1,120}$")
CORE_RE = re.compile(r"^[\w\-]+:[\w\-]+(@[\w.\-]+)?$")

TPL = """void setup() {
  Serial.begin(115200);
}

void loop() {
}
"""


# ---------------------------------------------------------------- auth / erros
@app.before_request
def auth():
    if not PASSWORD or request.path == "/healthz":
        return None
    a = request.authorization
    if not a or a.username != USER or not hmac.compare_digest(a.password or "", PASSWORD):
        return Response("Autenticação necessária", 401, {"WWW-Authenticate": 'Basic realm="Arduino Web"'})
    return None


@app.errorhandler(HTTPException)
def http_err(e):
    if request.path.startswith("/api/"):
        return jsonify(error=e.description), e.code
    return e


@app.errorhandler(Exception)
def any_err(e):
    if isinstance(e, HTTPException):
        return http_err(e)
    app.logger.exception(e)
    return jsonify(error=str(e)), 500


@app.get("/healthz")
def healthz():
    return "ok"


# ---------------------------------------------------------------- arduino-cli
def cli(*args):
    return ["arduino-cli", "--config-file", CFG, "--no-color", *args]


def jcli(*args, timeout=300):
    r = subprocess.run(cli(*args, "--format", "json"), capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[:800] or "arduino-cli falhou")
    return json.loads(r.stdout) if r.stdout.strip() else None


# ---------------------------------------------------------------- tarefas (compilar, instalar...)
JOBS = {}
HEAVY = threading.Lock()  # uma operacao arduino-cli pesada de cada vez


class Job:
    def __init__(self, title):
        self.id = uuid.uuid4().hex[:12]
        self.title = title
        self.lines = []
        self.status = "queued"
        self.result = None
        self.t = time.time()

    def log(self, s):
        s = s.rstrip("\r\n")
        if not s.strip() or len(self.lines) > 20000:
            return
        # barras de progresso de downloads: substitui a linha anterior
        if self.lines and ("%" in s or "MiB" in s or "KiB" in s) and self.lines[-1][:20] == s[:20]:
            self.lines[-1] = s
            return
        self.lines.append(s)


def stream(job, cmd):
    """Corre um comando arduino-cli e envia o output para a consola da tarefa."""
    job.log("$ arduino-cli " + " ".join(cmd[4:]))
    try:
        pr = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        for line in pr.stdout:
            job.log(line)
        rc = pr.wait()
    except Exception as e:  # noqa
        job.log(f"ERRO: {e}")
        rc = -1
    if rc != 0:
        job.log(f"(código de saída {rc})")
    return rc


def run_job(title, steps, done=None):
    now = time.time()
    for k, j in list(JOBS.items()):
        if now - j.t > 3600 and j.status in ("ok", "error"):
            JOBS.pop(k, None)
    job = Job(title)
    JOBS[job.id] = job

    def worker():
        if HEAVY.locked():
            job.log("À espera que termine a tarefa anterior…")
        with HEAVY:
            job.status = "running"
            ok = True
            for st in steps:
                if callable(st):
                    try:
                        st(job)
                    except Exception as e:  # noqa
                        job.log(f"ERRO: {e}")
                        ok = False
                        break
                    continue
                if stream(job, st) != 0:
                    ok = False
                    break
            if ok and done:
                try:
                    job.result = done(job)
                except Exception as e:  # noqa
                    job.log(f"ERRO: {e}")
                    ok = False
            job.status = "ok" if ok else "error"
            job.log("✔ Concluído" if ok else "✖ Falhou")

    threading.Thread(target=worker, daemon=True).start()
    return job


@app.get("/api/jobs/latest")
def job_latest():
    if not JOBS:
        return jsonify(None)
    j = max(JOBS.values(), key=lambda x: x.t)
    return jsonify(id=j.id, status=j.status)


@app.get("/api/jobs/<jid>")
def job_get(jid):
    j = JOBS.get(jid) or abort(404, "Tarefa não encontrada")
    since = max(0, int(request.args.get("since", 0)) - 1)  # reenvia a ultima linha (progresso)
    return jsonify(id=j.id, title=j.title, status=j.status, start=since,
                   lines=j.lines[since:], total=len(j.lines), result=j.result)


# ---------------------------------------------------------------- projetos
def check_name(p):
    if not NAME_RE.match(p or ""):
        abort(400, "Nome de projeto inválido (só letras, números, _ e -)")
    return p


def check_file(f):
    if not FILE_RE.match(f or "") or ".." in f:
        abort(400, "Nome de ficheiro inválido (.ino .h .cpp .c .hpp)")
    return f


def pdir(p):
    return os.path.join(PROJ, check_name(p))


def need_project(p):
    d = pdir(p)
    if not os.path.isdir(d):
        abort(404, "Projeto não existe")
    return d


def load_settings(p):
    s = {"fqbn": DEFAULT_FQBN, "options": {}, "flags": ""}
    f = os.path.join(pdir(p), "project.json")
    if os.path.exists(f):
        try:
            with open(f, encoding="utf-8") as fh:
                s.update(json.load(fh))
        except Exception:  # noqa
            pass
    return s


def save_settings(p, s):
    with open(os.path.join(pdir(p), "project.json"), "w", encoding="utf-8") as fh:
        json.dump(s, fh, indent=2)


def full_fqbn(s):
    opts = ",".join(f"{k}={v}" for k, v in (s.get("options") or {}).items() if v)
    return s["fqbn"] + (":" + opts if opts else "")


def src_files(p, d):
    main = p + ".ino"
    fs = [f for f in os.listdir(d) if FILE_RE.match(f) and os.path.isfile(os.path.join(d, f))]
    return sorted(fs, key=lambda f: (f != main, f.lower()))


def list_artifacts(p):
    out = os.path.join(OUT, p)
    if not os.path.isdir(out):
        return []
    res = []
    for f in os.listdir(out):
        fp = os.path.join(out, f)
        if os.path.isfile(fp):
            res.append({"name": f, "size": os.path.getsize(fp), "mtime": os.path.getmtime(fp)})

    def rank(a):  # o mais util primeiro
        n = a["name"]
        if n.endswith(".ino.bin") or n.endswith(".ino.hex"):
            return 0
        if n.endswith(".merged.bin"):
            return 1
        return 2
    return sorted(res, key=lambda a: (rank(a), a["name"]))


def save_files(p, files):
    d = need_project(p)
    for f in files or []:
        name = check_file(f.get("name"))
        content = (f.get("content") or "").replace("\r\n", "\n")
        with open(os.path.join(d, name), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/projects")
def projects():
    res = []
    for n in os.listdir(PROJ):
        d = os.path.join(PROJ, n)
        if os.path.isdir(d) and NAME_RE.match(n):
            mt = max([os.path.getmtime(os.path.join(d, f)) for f in os.listdir(d)] or [os.path.getmtime(d)])
            res.append({"name": n, "mtime": mt})
    res.sort(key=lambda x: -x["mtime"])
    return jsonify(res)


@app.post("/api/projects")
def proj_create():
    b = request.get_json(silent=True) or {}
    p = check_name((b.get("name") or "").strip())
    d = pdir(p)
    if os.path.exists(d):
        abort(409, "Já existe um projeto com esse nome")
    os.makedirs(d)
    with open(os.path.join(d, p + ".ino"), "w", encoding="utf-8") as fh:
        fh.write(b.get("code") or TPL)
    s = {"fqbn": DEFAULT_FQBN, "options": {}, "flags": ""}
    if isinstance(b.get("settings"), dict):
        s.update({k: v for k, v in b["settings"].items() if k in s})
    save_settings(p, s)
    return jsonify(name=p)


@app.get("/api/projects/<p>")
def proj_get(p):
    d = need_project(p)
    files = []
    for f in src_files(p, d):
        with open(os.path.join(d, f), encoding="utf-8", errors="replace") as fh:
            files.append({"name": f, "content": fh.read()})
    return jsonify(name=p, files=files, settings=load_settings(p), artifacts=list_artifacts(p))


@app.delete("/api/projects/<p>")
def proj_delete(p):
    d = need_project(p)
    for x in (d, os.path.join(OUT, p), os.path.join(CACHE, p)):
        shutil.rmtree(x, ignore_errors=True)
    return jsonify(ok=True)


@app.post("/api/projects/<p>/save")
def proj_save(p):
    save_files(p, (request.get_json(silent=True) or {}).get("files"))
    return jsonify(ok=True)


@app.delete("/api/projects/<p>/files/<f>")
def file_delete(p, f):
    d = need_project(p)
    check_file(f)
    if f == p + ".ino":
        abort(400, "Não se pode apagar o ficheiro principal")
    fp = os.path.join(d, f)
    if os.path.exists(fp):
        os.remove(fp)
    return jsonify(ok=True)


def apply_settings(s, b):
    """Valida e aplica fqbn/options/flags vindos da interface ou de um zip importado."""
    if b.get("fqbn"):
        fq = str(b["fqbn"]).strip()
        if not FQBN_RE.match(fq):
            abort(400, f"FQBN inválido: {fq}")
        parts = fq.split(":")
        s["fqbn"] = ":".join(parts[:3])
        if len(parts) > 3 and parts[3]:  # FQBN completo com opções, ex.: esp32:esp32:esp32s3:PSRAM=opi
            s["options"] = dict(kv.split("=", 1) for kv in parts[3].split(",") if "=" in kv)
    if "options" in b:
        s["options"] = {str(k): str(v) for k, v in (b["options"] or {}).items()}
    for k, v in (s.get("options") or {}).items():
        if not re.match(r"^[\w\-.]+$", k) or not re.match(r"^[\w\-.]*$", v):
            abort(400, f"Opção de placa inválida: {k}={v}")
    if "flags" in b:
        fl = b["flags"]
        fl = " ".join(map(str, fl)) if isinstance(fl, list) else str(fl or "")
        s["flags"] = fl.replace("\n", " ").strip()
    return s


@app.put("/api/projects/<p>/settings")
def proj_settings(p):
    need_project(p)
    s = apply_settings(load_settings(p), request.get_json(silent=True) or {})
    save_settings(p, s)
    return jsonify(s)


def compile_steps(p):
    d = need_project(p)
    s = load_settings(p)
    fq = full_fqbn(s)
    out = os.path.join(OUT, p)
    cache = os.path.join(CACHE, p)

    def clean(job):
        shutil.rmtree(out, ignore_errors=True)
        os.makedirs(out, exist_ok=True)
        job.log(f"Placa: {fq}")

    cmd = cli("compile", "--fqbn", fq, "--build-path", cache, "--output-dir", out, "--warnings", "default")
    flags = s.get("flags", "").strip()
    if flags:
        cmd += ["--build-property", f"compiler.cpp.extra_flags={flags}",
                "--build-property", f"compiler.c.extra_flags={flags}"]
    libdir = os.path.join(d, "libraries")  # bibliotecas privadas do projeto (têm prioridade)
    if os.path.isdir(libdir):
        for n in sorted(os.listdir(libdir)):
            if os.path.isdir(os.path.join(libdir, n)):
                cmd += ["--library", os.path.join(libdir, n)]
    cmd.append(d)
    return [clean, cmd]


@app.post("/api/projects/<p>/compile")
def proj_compile(p):
    need_project(p)
    b = request.get_json(silent=True) or {}
    save_files(p, b.get("files"))
    job = run_job(f"Compilar {p}", compile_steps(p), done=lambda j: {"artifacts": list_artifacts(p)})
    return jsonify(job=job.id)


@app.get("/api/projects/<p>/build/<path:f>")
def build_file(p, f):
    need_project(p)
    return send_from_directory(os.path.join(OUT, p), f, as_attachment=True)


def _zip(folder, arc_prefix, names):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for n in names:
            z.write(os.path.join(folder, n), f"{arc_prefix}/{n}")
    buf.seek(0)
    return buf


@app.get("/api/projects/<p>/build.zip")
def build_zip(p):
    need_project(p)
    arts = [a["name"] for a in list_artifacts(p)]
    if not arts:
        abort(404, "Ainda não há nada compilado")
    return send_file(_zip(os.path.join(OUT, p), p, arts), mimetype="application/zip",
                     as_attachment=True, download_name=f"{p}-build.zip")


def zip_dir(d, prefix):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for root, _, fs in os.walk(d):
            for f in fs:
                fp = os.path.join(root, f)
                z.write(fp, prefix + "/" + os.path.relpath(fp, d).replace(os.sep, "/"))
    buf.seek(0)
    return buf


@app.get("/api/projects/<p>/source.zip")
def source_zip(p):
    d = need_project(p)
    return send_file(zip_dir(d, p), mimetype="application/zip", as_attachment=True, download_name=f"{p}.zip")


# ---------------------------------------------------------------- importar projeto .zip
CONF_NAMES = ("arduino-web.json", "project.json")
PART_RE = re.compile(r"^[\w\-. +()]{1,120}$")


def _clean_name(x):
    x = re.sub(r"[^A-Za-z0-9_\-]", "_", x or "").strip("_-")
    return x[:63]


def _parse_sketch_yaml(text):
    """Leitura mínima do sketch.yaml do arduino-cli (default_fqbn e bibliotecas)."""
    r = {}
    m = re.search(r"^\s*(?:default_)?fqbn:\s*['\"]?([^'\"\s#]+)", text, re.M)
    if m:
        r["fqbn"] = m.group(1)
    libs = [f"{a.strip()}@{v}" for a, v in re.findall(r"^\s*-\s*([A-Za-z0-9_][\w\- .+]*?)\s*\(([\w.\-]+)\)\s*$", text, re.M)]
    if libs:
        r["libs"] = libs
    return r


def backup_project(p):
    d = pdir(p)
    bdir = os.path.join(DATA, "backups")
    os.makedirs(bdir, exist_ok=True)
    with open(os.path.join(bdir, f"{p}-{time.strftime('%Y%m%d-%H%M%S')}.zip"), "wb") as fh:
        fh.write(zip_dir(d, p).getvalue())
    old = sorted(f for f in os.listdir(bdir) if f.startswith(p + "-") and f.endswith(".zip"))
    for f in old[:-10]:  # guarda as últimas 10 cópias por projeto
        os.remove(os.path.join(bdir, f))


@app.post("/api/import")
def import_zip():
    up = request.files.get("file") or abort(400, "Falta o ficheiro .zip")
    do_compile = request.form.get("compile", "1") == "1"
    try:
        z = zipfile.ZipFile(io.BytesIO(up.read()))
    except zipfile.BadZipFile:
        abort(400, "Não é um ficheiro .zip válido")
    if sum(i.file_size for i in z.infolist()) > 300 * 1024 * 1024:
        abort(400, "Zip demasiado grande")
    names = [n for n in z.namelist() if not n.endswith("/") and "__MACOSX" not in n
             and not posixpath.basename(n).startswith(".")]
    if not names:
        abort(400, "O zip está vazio")

    # se tudo estiver dentro de uma única pasta, essa pasta é a raiz do projeto
    tops = {n.split("/", 1)[0] for n in names}
    prefix = tops.pop() + "/" if len(tops) == 1 and all("/" in n for n in names) else ""
    rel = {}
    for n in names:
        r = n[len(prefix):]
        parts = r.split("/")
        if r.startswith("/") or any(x in ("", ".", "..") for x in parts):
            abort(400, f"Caminho inválido no zip: {n}")
        rel[r] = n

    conf = {}
    for cn in CONF_NAMES:
        if cn in rel:
            try:
                conf = json.loads(z.read(rel[cn]).decode("utf-8-sig"))
            except Exception as e:  # noqa
                abort(400, f"{cn} inválido: {e}")
            break
    if "sketch.yaml" in rel:
        for k, v in _parse_sketch_yaml(z.read(rel["sketch.yaml"]).decode("utf-8", "replace")).items():
            conf.setdefault(k, v)

    srcs = [r for r in rel if "/" not in r and FILE_RE.match(r)]
    inos = [r for r in srcs if r.endswith(".ino")]
    if not inos:
        abort(400, "O zip não tem nenhum ficheiro .ino")
    main = conf.get("main")
    if main not in inos:
        folder = prefix.rstrip("/")
        cands = ([i for i in inos if i[:-4] == folder]
                 or [i for i in inos if re.search(rb"void\s+setup\s*\(", z.read(rel[i]))] or inos)
        main = sorted(cands)[0]
    p = _clean_name(conf.get("name") or main[:-4]) or _clean_name(os.path.splitext(up.filename or "")[0]) or "projeto"
    check_name(p)

    libs = conf.get("libs") or []
    if isinstance(libs, str):
        libs = libs.split(",")
    libs = [x.strip() for x in libs if str(x).strip()]
    for x in libs:
        if not LIB_RE.match(x):
            abort(400, f"Nome de biblioteca inválido: {x}")

    d = pdir(p)
    existed = os.path.isdir(d)
    s = load_settings(p) if existed else {"fqbn": DEFAULT_FQBN, "options": {}, "flags": ""}
    s = apply_settings(s, conf)  # valida antes de mexer em ficheiros
    cores = conf.get("cores") or [":".join(s["fqbn"].split(":")[:2])]
    for c in cores:
        if not CORE_RE.match(c):
            abort(400, f"Core inválido: {c}")

    if existed:
        backup_project(p)
        for f in src_files(p, d):
            os.remove(os.path.join(d, f))
        shutil.rmtree(os.path.join(d, "libraries"), ignore_errors=True)
    else:
        os.makedirs(d)

    for r in srcs:
        target = p + ".ino" if r == main else ("_" + r if r == p + ".ino" else r)
        data = z.read(rel[r]).replace(b"\r\n", b"\n")
        with open(os.path.join(d, target), "wb") as fh:
            fh.write(data)
    nlib = 0
    for r, n in rel.items():
        parts = r.split("/")
        if parts[0] == "libraries" and len(parts) >= 3:
            if not all(PART_RE.match(x) for x in parts):
                abort(400, f"Nome inválido em {r}")
            dst = os.path.join(d, *parts)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as fh:
                fh.write(z.read(n))
            nlib += 1
    save_settings(p, s)

    privlibs = sorted(os.listdir(os.path.join(d, "libraries"))) if nlib else []

    def info(job):
        job.log(f"Projeto: {p}" + (" (atualizado — cópia anterior em backups/)" if existed else " (novo)"))
        job.log(f"Ficheiros de código: {', '.join(sorted(srcs))}" + (f"  → principal: {main}" if main != p + ".ino" else ""))
        if privlibs:
            job.log(f"Bibliotecas privadas do projeto: {', '.join(privlibs)}")
        job.log(f"Placa: {full_fqbn(s)}" + (f"  | flags: {s['flags']}" if s.get("flags") else ""))

    def ensure_cores(job):
        installed = set()
        data = jcli("core", "list") or {}
        for c in (data.get("platforms", []) if isinstance(data, dict) else data):
            installed.add(c.get("id") or (c.get("metadata") or {}).get("id"))
        missing = [c for c in cores if c.split("@")[0] not in installed]
        if not missing:
            return
        if stream(job, cli("core", "update-index")) != 0:
            raise RuntimeError("Falhou a atualização do índice de cores")
        for c in missing:
            job.log(f"Core {c} não está instalado — a instalar (pode demorar)…")
            if stream(job, cli("core", "install", c)) != 0:
                raise RuntimeError(f"Falhou a instalação do core {c}")
        _reset_boards()

    steps = [info, ensure_cores]
    if libs:
        steps.append(cli("lib", "install", *libs))
    if do_compile:
        steps += compile_steps(p)
    job = run_job(f"Importar {p}", steps, done=lambda j: {"artifacts": list_artifacts(p)})
    return jsonify(job=job.id, name=p)


# ---------------------------------------------------------------- placas
BOARDS_CACHE = {"list": None}


@app.get("/api/boards")
def boards():
    if BOARDS_CACHE["list"] is None:
        data = jcli("board", "listall")
        items = data.get("boards", []) if isinstance(data, dict) else (data or [])
        BOARDS_CACHE["list"] = sorted(
            [{"name": x.get("name", ""), "fqbn": x["fqbn"]} for x in items if x.get("fqbn")],
            key=lambda x: x["name"].lower())
    return jsonify(BOARDS_CACHE["list"])


@app.get("/api/boards/details")
def board_details():
    fq = request.args.get("fqbn", "")
    if not FQBN_RE.match(fq):
        abort(400, "FQBN inválido")
    data = jcli("board", "details", "-b", fq) or {}
    opts = []
    for o in data.get("config_options", []) or []:
        vals = [{"value": v.get("value"), "label": v.get("value_label") or v.get("value"),
                 "default": bool(v.get("selected"))} for v in o.get("values", [])]
        opts.append({"option": o.get("option"), "label": o.get("option_label") or o.get("option"), "values": vals})
    return jsonify(name=data.get("name", fq), options=opts)


def _reset_boards(job=None):
    BOARDS_CACHE["list"] = None


# ---------------------------------------------------------------- cores
@app.get("/api/cores")
def cores():
    data = jcli("core", "list")
    items = data.get("platforms", []) if isinstance(data, dict) else (data or [])
    res = []
    for c in items:
        cid = c.get("id") or (c.get("metadata") or {}).get("id")
        res.append({"id": cid,
                    "installed": c.get("installed_version") or c.get("installed"),
                    "latest": c.get("latest_version") or c.get("latest")})
    return jsonify(res)


@app.post("/api/cores/install")
def core_install():
    cid = ((request.get_json(silent=True) or {}).get("id") or "").strip()
    if not CORE_RE.match(cid):
        abort(400, "ID de core inválido (ex: esp32:esp32)")
    job = run_job(f"Instalar core {cid}", [cli("core", "update-index"), cli("core", "install", cid)], done=_reset_boards)
    return jsonify(job=job.id)


@app.post("/api/cores/uninstall")
def core_uninstall():
    cid = ((request.get_json(silent=True) or {}).get("id") or "").strip()
    if not CORE_RE.match(cid):
        abort(400, "ID de core inválido")
    job = run_job(f"Remover core {cid}", [cli("core", "uninstall", cid)], done=_reset_boards)
    return jsonify(job=job.id)


@app.post("/api/cores/upgrade")
def core_upgrade():
    job = run_job("Atualizar cores e bibliotecas",
                  [cli("update"), cli("core", "upgrade"), cli("lib", "upgrade")], done=_reset_boards)
    return jsonify(job=job.id)


@app.get("/api/cores/urls")
def core_urls():
    data = jcli("config", "get", "board_manager.additional_urls")
    return jsonify(data or [])


@app.post("/api/cores/urls")
def core_add_url():
    url = ((request.get_json(silent=True) or {}).get("url") or "").strip()
    if not re.match(r"^https?://[\w\-./~%?=&]+\.json$", url):
        abort(400, "URL inválido (tem de terminar em .json)")
    cur = jcli("config", "get", "board_manager.additional_urls") or []
    if url not in cur:
        r = subprocess.run(cli("config", "add", "board_manager.additional_urls", url), capture_output=True, text=True)
        if r.returncode != 0:
            abort(500, r.stderr or r.stdout)
    return jsonify(ok=True)


# ---------------------------------------------------------------- bibliotecas
@app.get("/api/libs")
def libs():
    data = jcli("lib", "list")
    items = data.get("installed_libraries", []) if isinstance(data, dict) else (data or [])
    res = []
    for it in items:
        lib = it.get("library", it)
        loc = str(lib.get("location", ""))
        if "platform" in loc.lower() or "builtin" in loc.lower():
            continue
        res.append({"name": lib.get("name"), "version": lib.get("version", "")})
    res.sort(key=lambda x: (x["name"] or "").lower())
    return jsonify(res)


@app.get("/api/libs/search")
def lib_search():
    q = (request.args.get("q") or "").strip()
    if not q or not LIB_RE.match(q):
        abort(400, "Pesquisa inválida")
    data = jcli("lib", "search", q, "--omit-releases-details")
    items = data.get("libraries", []) if isinstance(data, dict) else (data or [])
    res = []
    for x in items[:40]:
        latest = x.get("latest") or {}
        res.append({"name": x.get("name"), "version": latest.get("version", ""),
                    "sentence": latest.get("sentence", ""), "author": latest.get("author", "")})
    return jsonify(res)


@app.post("/api/libs/install")
def lib_install():
    b = request.get_json(silent=True) or {}
    if b.get("git"):
        url = b["git"].strip()
        if not re.match(r"^https://[\w\-./]+(\.git)?(#[\w\-.]+)?$", url):
            abort(400, "URL git inválido")
        job = run_job("Instalar biblioteca (git)", [cli("lib", "install", "--git-url", url)])
    else:
        name = (b.get("name") or "").strip()
        if not LIB_RE.match(name):
            abort(400, "Nome de biblioteca inválido")
        job = run_job(f"Instalar biblioteca {name}", [cli("lib", "install", name)])
    return jsonify(job=job.id)


@app.post("/api/libs/zip")
def lib_zip():
    f = request.files.get("file") or abort(400, "Falta o ficheiro .zip")
    tmpd = tempfile.mkdtemp(dir=DATA, prefix="tmpzip-")
    path = os.path.join(tmpd, secure_filename(f.filename or "") or "lib.zip")
    f.save(path)

    def cleanup(job):
        shutil.rmtree(tmpd, ignore_errors=True)
    job = run_job("Instalar biblioteca (.zip)", [cli("lib", "install", "--zip-path", path), cleanup])
    return jsonify(job=job.id)


@app.post("/api/libs/uninstall")
def lib_uninstall():
    name = ((request.get_json(silent=True) or {}).get("name") or "").strip()
    if not LIB_RE.match(name):
        abort(400, "Nome inválido")
    job = run_job(f"Remover biblioteca {name}", [cli("lib", "uninstall", name)])
    return jsonify(job=job.id)


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8095)), threaded=True)
