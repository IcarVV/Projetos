import json
import logging
import os
import socket
import sqlite3
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import date, datetime

from flask import Flask, abort, jsonify, request, send_from_directory

PORTA = 5002
KINDS = ("relatorios", "pecas")
PASTA = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
         else os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(PASTA, "relatorio.db")
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 1_000_000


@contextmanager
def db():
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()


with db() as c:
    c.execute("CREATE TABLE IF NOT EXISTS docs(kind TEXT, id TEXT, dados TEXT, atualizado REAL, PRIMARY KEY(kind, id))")
    arq = os.path.join(PASTA, "pecas_iniciais.json")
    if os.path.exists(arq) and not c.execute("SELECT 1 FROM docs WHERE kind='pecas' LIMIT 1").fetchone():
        for p in json.load(open(arq, encoding="utf-8")):  # tabela de tempos padrão inicial
            c.execute("INSERT INTO docs VALUES('pecas',?,?,?)", (p["id"], json.dumps(p, ensure_ascii=False), time.time()))


@app.get("/")
def index():
    return send_from_directory(PASTA, "index.html")


@app.get("/logo")
def logo():
    return send_from_directory(PASTA, "LogoThermic.png")


@app.get("/LogoThermic.ico")
@app.get("/favicon.ico")
def favicon():
    return send_from_directory(PASTA, "LogoThermic.ico")


@app.get("/api/info")
def info():  # data e hora sempre do PC onde o programa roda
    return jsonify(hoje=date.today().isoformat(), agora=datetime.now().strftime("%Y-%m-%dT%H:%M"))


@app.get("/api/<k>")
def lista(k):
    if k not in KINDS:
        abort(404)
    with db() as c:
        return jsonify([json.loads(r["dados"]) for r in c.execute(
            "SELECT dados FROM docs WHERE kind=? ORDER BY atualizado DESC", (k,))])


@app.post("/api/<k>")
def salva(k):
    d = request.get_json()
    if k not in KINDS or not isinstance(d, dict):
        return "Dados inválidos.", 400
    d["id"] = str(d.get("id") or uuid.uuid4().hex[:12])[:40]
    with db() as c:
        c.execute("INSERT OR REPLACE INTO docs VALUES(?,?,?,?)", (k, d["id"], json.dumps(d, ensure_ascii=False), time.time()))
    return jsonify(d)


@app.delete("/api/<k>/<i>")
def apaga(k, i):
    if k not in KINDS:
        abort(404)
    with db() as c:
        c.execute("DELETE FROM docs WHERE kind=? AND id=?", (k, i))
    return jsonify(ok=True)


def ip_local():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def sem_quickedit():
    """No Windows, clicar na janela preta pausa o programa. Isto desliga esse modo."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h, m = k.GetStdHandle(-10), ctypes.c_uint32()
        k.GetConsoleMode(h, ctypes.byref(m))
        k.SetConsoleMode(h, (m.value & ~0x0040) | 0x0080)
    except Exception:
        pass


if __name__ == "__main__":
    sem_quickedit()
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    print(f"\nNeste PC: http://127.0.0.1:{PORTA}\nOutros aparelhos (mesma rede): http://{ip_local()}:{PORTA}\n")
    print(f"Pasta dos arquivos: {PASTA}")
    for f in ("index.html", "pecas_iniciais.json", "LogoThermic.png", "LogoThermic.ico"):
        if not os.path.exists(os.path.join(PASTA, f)):
            print(f"ATENCAO: {f} nao foi encontrado nessa pasta")
    try:
        try:
            from waitress import serve
        except ImportError:
            app.run(host="0.0.0.0", port=PORTA)
        else:
            serve(app, host="0.0.0.0", port=PORTA, threads=8)
    except Exception as e:
        print("\nERRO:", e)
        input("Pressione Enter para fechar...")
