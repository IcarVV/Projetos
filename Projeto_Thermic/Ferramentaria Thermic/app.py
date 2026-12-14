"""Thermic - Ferramentaria: registro de saída de ferramentas.

COMO RODAR (no PC da empresa):
  1) pip install flask waitress
  2) Coloque app.py, index.html, LogoThermic.png e LogoThermic.ico na mesma pasta
  3) python app.py (ou iniciar.bat)  ->  nos outros aparelhos (mesma rede): http://IP-DO-PC:5001
Os dados ficam em ferramentaria.db (copie esse arquivo para fazer backup).

INTEGRAÇÃO: para puxar OP e recurso, o programa LÊ (somente leitura) o cronoanalise.db do outro sistema.
Se ele não estiver em C:\\Cronoanalise, escreva o caminho completo dele numa linha do arquivo
caminho_cronoanalise.txt, na mesma pasta deste programa. Nada é gravado no banco da cronoanálise.
"""
import logging
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from auditoria import Auditoria
from auth import achar_banco, ativar

PORTA = 5001
MOTIVOS = ("Afiação", "Quebra", "Outro")
HORA_REINICIO = "23:30"  # todo dia, nesse horário: fecha e abre de novo sozinho (zera memória acumulada)
HORA_VACUUM = "23:50"  # todo dia, nesse horário: compacta o banco (não apaga nenhum registro)
PASTA = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
         else os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(PASTA, "ferramentaria.db")
app = Flask(__name__)


class Invalido(Exception):
    """Dado fora do formato esperado (vira uma resposta 400 com a mensagem)."""


@app.errorhandler(Invalido)
def _invalido(e):
    return str(e), 400


def txt(v, n=100):
    return str(v or "").strip()[:n]


def dia_ok(d):
    try:
        return date.fromisoformat(d).isoformat() if d else date.today().isoformat()
    except (ValueError, TypeError):
        raise Invalido("Data inválida.")


def agora():
    return datetime.now().strftime("%H:%M:%S")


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
    c.execute("""CREATE TABLE IF NOT EXISTS saidas(id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, hora TEXT,
        colaborador TEXT, op TEXT, recurso TEXT, ferramenta TEXT, qtd INTEGER, motivo TEXT, motivo_outro TEXT)""")


AUD = Auditoria("ferramentaria", db)  # registro de auditoria (tabela "auditoria" deste banco)
atual = ativar(app, "ferramentaria", "Ferramentaria", "thermic_ferr", PASTA, db, audit=AUD.registrar)  # login e permissão vêm da cronoanálise


def aud_antes(req):
    i = (req.view_args or {}).get("i")
    if not i:
        return None
    with db() as c:
        r = c.execute("SELECT * FROM saidas WHERE id=?", (i,)).fetchone()
    return dict(r) if r else None


AUD.instalar(app, atual, snapshot=aud_antes, ignorar=("/api/login", "/api/logout"),
             rotulo=lambda req, antes, corpo: {"POST": "Registrou saída de ferramenta", "DELETE": "APAGOU saída de ferramenta"}.get(req.method))


# ---------- leitura (somente leitura) do sistema de cronoanálise ----------
def caminho_crono():
    """Caminho do cronoanalise.db: o escrito em caminho_cronoanalise.txt ou o achado nas pastas ao redor."""
    return achar_banco(PASTA, "cronoanalise.db", "caminho_cronoanalise.txt") or r"C:\Cronoanalise\cronoanalise.db"


def abrir_crono():
    p = caminho_crono()
    if not os.path.exists(p):
        return None
    try:
        c = sqlite3.connect(Path(p).resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
        c.row_factory = sqlite3.Row
        return c
    except sqlite3.Error:
        return None


def um(c, sql, args, col):
    try:
        r = c.execute(sql, args).fetchone()
        return r[col] if r else ""
    except sqlite3.Error:
        return ""


@app.get("/api/colaboradores")
def colaboradores():
    """Nomes que deram entrada hoje na cronoanálise (para sugerir na digitação)."""
    c = abrir_crono()
    if not c:
        return jsonify([])
    try:
        return jsonify([r["nome"] for r in c.execute(
            "SELECT nome FROM turnos WHERE data=? ORDER BY nome", (date.today().isoformat(),))])
    except sqlite3.Error:
        return jsonify([])
    finally:
        c.close()


@app.get("/api/colaborador")
def colaborador():
    """Recurso (processo/máquina) e OP atual do colaborador, vindos da cronoanálise."""
    nome = txt(request.args.get("nome"))
    c = abrir_crono()
    if not c:
        return jsonify(achou=False, integracao=False)
    try:
        t = c.execute("SELECT id, nome, processo FROM turnos WHERE data=? AND lower(nome)=lower(?)",
                      (date.today().isoformat(), nome)).fetchone()
        if not t:
            return jsonify(achou=False, integracao=True)
        op = (um(c, "SELECT op FROM ops WHERE turno_id=? AND fim IS NULL ORDER BY id DESC LIMIT 1", (t["id"],), "op")
              or um(c, "SELECT os FROM pausas WHERE turno_id=? AND os<>'' ORDER BY id DESC LIMIT 1", (t["id"],), "os"))
        return jsonify(achou=True, integracao=True, nome=t["nome"], op=op)
    except sqlite3.Error:
        return jsonify(achou=False, integracao=False)
    finally:
        c.close()


@app.get("/api/recursos")
def recursos():
    """Máquinas/processos já usados (nesta ferramentaria e na cronoanálise), para padronizar o nome."""
    nomes = {}
    with db() as c:
        for r in c.execute("SELECT DISTINCT recurso FROM saidas WHERE recurso<>''"):
            nomes.setdefault(r["recurso"].lower(), r["recurso"])
    c = abrir_crono()
    if c:
        try:
            for r in c.execute("SELECT DISTINCT processo FROM turnos WHERE processo<>''"):
                nomes.setdefault(r["processo"].lower(), r["processo"])
        except sqlite3.Error:
            pass
        finally:
            c.close()
    return jsonify(sorted(nomes.values(), key=str.lower))


# ---------- páginas e saídas de ferramenta ----------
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


@app.get("/api/dia")
def api_dia():
    data = dia_ok(request.args.get("data"))
    with db() as c:
        s = [dict(r) for r in c.execute("SELECT * FROM saidas WHERE data=? ORDER BY id DESC", (data,))]
    return jsonify(data=data, agora=agora(), saidas=s)


@app.post("/api/saida")
def nova_saida():
    j = request.get_json()
    col, rec, fer = txt(j.get("colaborador")), txt(j.get("recurso")), txt(j.get("ferramenta"))
    if not col:
        return "Informe o colaborador.", 400
    if not rec:
        return "Informe o recurso (máquina ou processo).", 400
    if not fer:
        return "Informe a ferramenta.", 400
    motivo, outro = j.get("motivo"), txt(j.get("motivo_outro"))
    if motivo not in MOTIVOS:
        return "Escolha o motivo da troca.", 400
    if motivo == "Outro" and not outro:
        return "Escreva qual é o motivo.", 400
    try:
        qtd = int(j.get("qtd") or 1)
    except (TypeError, ValueError):
        raise Invalido("Quantidade inválida.")
    if not 1 <= qtd <= 999:
        return "A quantidade deve ser de 1 a 999.", 400
    with db() as c:
        c.execute("INSERT INTO saidas(data,hora,colaborador,op,recurso,ferramenta,qtd,motivo,motivo_outro) VALUES(?,?,?,?,?,?,?,?,?)",
                  (date.today().isoformat(), agora(), col, txt(j.get("op")), rec, fer, qtd, motivo,
                   outro if motivo == "Outro" else ""))
    return jsonify(ok=True)


@app.delete("/api/saida/<int:i>")
def apaga_saida(i):
    with db() as c:
        c.execute("DELETE FROM saidas WHERE id=?", (i,))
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


def reiniciar():
    """Fecha este processo e abre uma cópia nova dele mesmo, na mesma pasta - pra zerar
    qualquer memória acumulada de ficar ligado o dia inteiro. Não apaga nada: os dados
    estão todos no banco, que a cópia nova lê normalmente ao abrir."""
    print(f"\nReiniciando automaticamente às {datetime.now():%H:%M} (rotina diária)...")
    try:
        cmd = [sys.executable] if getattr(sys, "frozen", False) else \
            [sys.executable, os.path.abspath(sys.argv[0])] + sys.argv[1:]
        flags = subprocess.CREATE_NEW_CONSOLE if os.name == "nt" else 0
        subprocess.Popen(cmd, cwd=PASTA, creationflags=flags)
    finally:
        os._exit(0)  # encerra na hora, mesmo com o servidor ainda rodando


def vacuum_diario():
    """Compacta o arquivo do banco. Não apaga nenhum registro."""
    try:
        c = sqlite3.connect(DB, isolation_level=None)
        c.execute("VACUUM")
        c.close()
    except sqlite3.Error as e:
        print("Falha no VACUUM:", e)


def agendador():
    feito = None
    while True:
        try:
            agora_str = datetime.now().strftime("%H:%M")
            if agora_str >= HORA_REINICIO:
                reiniciar()  # não retorna: o processo encerra dentro desta chamada
            if agora_str >= HORA_VACUUM and feito != date.today():
                feito = date.today()
                vacuum_diario()
        except Exception as e:
            print("Falha no agendador:", e)
        time.sleep(30)


if __name__ == "__main__":
    sem_quickedit()
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    print(f"\nNeste PC: http://127.0.0.1:{PORTA}\nOutros aparelhos (mesma rede): http://{ip_local()}:{PORTA}\n")
    print(f"Pasta dos arquivos: {PASTA}")
    for f in ("index.html", "LogoThermic.png", "LogoThermic.ico"):
        if not os.path.exists(os.path.join(PASTA, f)):
            print(f"ATENCAO: {f} nao foi encontrado nessa pasta")
    p = caminho_crono()
    print("Cronoanalise:", "encontrada em " + p if os.path.exists(p) else "NAO encontrada em " + p + " (OP e recurso serao digitados)", "\n")
    threading.Thread(target=agendador, daemon=True).start()
    try:
        try:
            from waitress import serve
        except ImportError:
            app.run(host="0.0.0.0", port=PORTA)
        else:
            for tentativa in range(15):  # tenta de novo se a porta ainda estiver presa (reinício automático)
                try:
                    serve(app, host="0.0.0.0", port=PORTA, threads=8)
                    break
                except OSError:
                    if tentativa == 14:
                        raise
                    time.sleep(2)
    except Exception as e:
        print("\nERRO:", e)
        input("Pressione Enter para fechar...")
