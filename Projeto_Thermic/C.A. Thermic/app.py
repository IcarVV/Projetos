import io
import logging
import os
import re
import secrets
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta

from flask import Flask, jsonify, redirect, request, send_file, send_from_directory, session
from werkzeug.security import check_password_hash, generate_password_hash
from openpyxl import Workbook
from openpyxl.styles import Font

from auditoria import Auditoria, achar_banco, consultar

HORA_LIMPEZA = "23:55"  # todo dia, nesse horário: backup do banco e limpeza (nenhum registro é apagado)
HORA_REINICIO = "23:30"  # todo dia, nesse horário: fecha e abre de novo sozinho (zera memória acumulada)
DIAS_BACKUP = 60  # backups mais antigos que isso são apagados
ALERTA_MIN = 15  # pausa aberta há mais minutos que isso fica em vermelho
MOTIVOS = ["Pausa pessoal", "Café/Lanche", "Solicitação de material", "Retirada de material",
           "Desvio de foco", "Manutenção de máquina", "Aguardando gestão", "Não identificado", 
           "Início/Término de serviço", "Aguardando liberação/Inspeção", "Troca de EPI",
           "Reunião/Treinamento", "Aguardando serviço", "Aguardando documentação"]

# no .exe (PyInstaller) os arquivos (index.html, logo, banco) ficam na pasta do próprio executável
PASTA = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
         else os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(PASTA, "cronoanalise.db")
BACKUP = os.path.join(PASTA, "backup")
CAMPOS = ("entrada", "saida_almoco", "volta_almoco", "saida_final")
app = Flask(__name__)


class Invalido(Exception):
    """Dado recebido fora do formato esperado (vira uma resposta 400 com a mensagem)."""


@app.errorhandler(Invalido)
def _invalido(e):
    return str(e), 400


def txt(v, n=100):
    """Texto simples: tira espaços das pontas e limita o tamanho."""
    return str(v or "").strip()[:n]


def dia_ok(d):
    try:
        return date.fromisoformat(d).isoformat() if d else date.today().isoformat()
    except (ValueError, TypeError):
        raise Invalido("Data inválida.")


@contextmanager
def db():
    """Abre o banco, confirma (commit) no fim e SEMPRE fecha a conexão."""
    c = sqlite3.connect(DB, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()


with db() as c:
    c.executescript("""
    CREATE TABLE IF NOT EXISTS turnos(id INTEGER PRIMARY KEY AUTOINCREMENT, data TEXT, nome TEXT,
        processo TEXT, entrada TEXT, saida_almoco TEXT, volta_almoco TEXT, saida_final TEXT);
    CREATE TABLE IF NOT EXISTS pausas(id INTEGER PRIMARY KEY AUTOINCREMENT, turno_id INTEGER,
        os TEXT, inicio TEXT, fim TEXT, motivo TEXT);
    CREATE TABLE IF NOT EXISTS usuarios(id INTEGER PRIMARY KEY AUTOINCREMENT, nome TEXT, login TEXT UNIQUE,
        senha TEXT, ativo INTEGER DEFAULT 1);
    CREATE TABLE IF NOT EXISTS config(chave TEXT PRIMARY KEY, valor TEXT);
    CREATE TABLE IF NOT EXISTS ops(id INTEGER PRIMARY KEY AUTOINCREMENT, turno_id INTEGER, op TEXT,
        inicio TEXT, fim TEXT);
    CREATE TABLE IF NOT EXISTS maquinas(id INTEGER PRIMARY KEY AUTOINCREMENT, turno_id INTEGER, maquina TEXT,
        inicio TEXT, fim TEXT);
    CREATE TABLE IF NOT EXISTS acessos(usuario_id INTEGER, sistema TEXT, PRIMARY KEY(usuario_id, sistema));""")
    try:  # guarda o código da sessão ativa de cada login (um login = um aparelho por vez)
        c.execute("ALTER TABLE usuarios ADD COLUMN sessao TEXT")
    except sqlite3.OperationalError:
        pass  # a coluna já existe
    if not c.execute("SELECT 1 FROM config WHERE chave='acessos_ok'").fetchone():  # só na primeira vez
        for r in c.execute("SELECT id FROM usuarios").fetchall():  # usuários antigos: cronoanálise e ferramentaria
            c.executemany("INSERT OR IGNORE INTO acessos VALUES(?,?)", [(r["id"], "cronoanalise"), (r["id"], "ferramentaria")])
        c.execute("INSERT INTO config VALUES('acessos_ok','1')")


def agora():
    return datetime.now().strftime("%H:%M:%S")


def hora(v):
    """'HH:MM' -> 'HH:MM:SS'; vazio -> None; formato inválido -> erro 400."""
    v = str(v or "").strip()
    if not v:
        return None
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d(:[0-5]\d)?", v):
        raise Invalido("Horário inválido.")
    return v if len(v) == 8 else v + ":00"


def seg(h):
    a, b, c = map(int, h.split(":"))
    return a * 3600 + b * 60 + c


def dados(data):
    """Turnos e pausas do dia, com os tempos calculados em segundos."""
    hoje = data == date.today().isoformat()
    ag = seg(agora())
    with db() as c:
        ts = [dict(r) for r in c.execute("SELECT * FROM turnos WHERE data=? ORDER BY entrada, id", (data,))]
        ps = [dict(r) for r in c.execute(
            "SELECT p.*, t.nome, t.processo FROM pausas p JOIN turnos t ON t.id=p.turno_id "
            "WHERE t.data=? ORDER BY p.inicio, p.id", (data,))]
    for p in ps:  
        fim = seg(p["fim"]) if p["fim"] else (ag if hoje else seg(p["inicio"]))
        p["dur"] = max(0, fim - seg(p["inicio"]))
    for t in ts:
        fim = seg(t["saida_final"]) if t["saida_final"] else (ag if hoje else seg(t["entrada"]))
        pres = max(0, fim - seg(t["entrada"]))
        alm = 0
        if t["saida_almoco"]:
            volta = seg(t["volta_almoco"]) if t["volta_almoco"] else fim
            alm = max(0, volta - seg(t["saida_almoco"]))
        pau = sum(p["dur"] for p in ps if p["turno_id"] == t["id"])
        t.update(pres=pres, alm=alm, pau=pau, tot=max(0, pres - alm), trab=max(0, pres - alm - pau))
    return ts, ps


def ops_do_dia(data):
    """OPs anexadas aos operadores no dia, com a duração em segundos."""
    hoje = data == date.today().isoformat()
    ag = seg(agora())
    with db() as c:
        lista = [dict(r) for r in c.execute(
            "SELECT o.*, t.nome, t.processo FROM ops o JOIN turnos t ON t.id=o.turno_id "
            "WHERE t.data=? ORDER BY o.inicio, o.id", (data,))]
    for o in lista:
        fim = seg(o["fim"]) if o["fim"] else (ag if hoje else seg(o["inicio"]))
        o["dur"] = max(0, fim - seg(o["inicio"]))
    return lista


def maquinas_do_dia(data):
    """Períodos de cada operador em cada máquina no dia, com a duração em segundos."""
    hoje = data == date.today().isoformat()
    ag = seg(agora())
    with db() as c:
        lista = [dict(r) for r in c.execute(
            "SELECT m.*, t.nome, t.saida_final FROM maquinas m JOIN turnos t ON t.id=m.turno_id "
            "WHERE t.data=? ORDER BY m.inicio, m.id", (data,))]
    for m in lista:  # período aberto vai até a saída final do operador (ou até agora, se for hoje)
        fim = seg(m["fim"]) if m["fim"] else (seg(m["saida_final"]) if m["saida_final"] else (ag if hoje else seg(m["inicio"])))
        m["dur"] = max(0, fim - seg(m["inicio"]))
    return lista


SISTEMAS = ("cronoanalise", "ferramentaria", "relatorio")


def sis_ok(lista):
    return sorted({s for s in (lista or []) if s in SISTEMAS})


# ---------- política de senha ----------
COMUNS = {"12345678", "123456789", "1234567890", "senha123", "senha1234", "password1", "abc12345", "qwerty123", "thermic123",
          "thermic1234", "thermic2026", "senha@123", "mudar123", "admin123", "admin1234", "abcd1234", "a1234567", "q1w2e3r4"}


def senha_fraca(senha, login="", nome=""):
    """Devolve o motivo (texto) se a senha for fraca, ou None se estiver boa."""
    s = senha or ""
    if len(s) < 8:
        return "A senha deve ter pelo menos 8 caracteres."
    if len(s) > 128:
        return "A senha pode ter no máximo 128 caracteres."
    if not any(ch.isalpha() for ch in s) or not any(ch.isdigit() for ch in s):
        return "A senha deve ter pelo menos uma letra e um número."
    b = s.lower()
    if len(set(b)) < 4:
        return "Senha muito repetitiva. Misture mais caracteres."
    if b in COMUNS or b in ("thermic", "senha", "password"):
        return "Essa senha é muito comum. Escolha outra."
    if login and len(login) >= 3 and login.lower() in b:
        return "A senha não pode conter o login."
    for parte in (nome or "").lower().split():
        if len(parte) >= 4 and parte in b:
            return "A senha não pode conter o nome do usuário."
    return None


# ---------- usuários (login e senha) e senha de administrador ----------
def cfg_get(k):
    with db() as c:
        r = c.execute("SELECT valor FROM config WHERE chave=?", (k,)).fetchone()
    return r["valor"] if r else None


def cfg_set(k, v):
    with db() as c:
        c.execute("INSERT OR REPLACE INTO config(chave,valor) VALUES(?,?)", (k, v))


if not cfg_get("secret"):
    cfg_set("secret", secrets.token_hex(32))  # guardada no banco: os logins sobrevivem a reinícios
app.secret_key = cfg_get("secret")
app.permanent_session_lifetime = timedelta(days=7)
app.config.update(SESSION_COOKIE_NAME="thermic_sessao", SESSION_COOKIE_SAMESITE="Lax")
PUBLICAS = ("/login", "/admin", "/logo", "/LogoThermic.ico", "/favicon.ico", "/api/login", "/api/logout", "/api/eu")
HORA_LOGOUT = (12, 30)  # todo dia, nesse horário, todos os aparelhos são deslogados


def corte_diario():
    """Momento do último logout geral (12:30 de hoje ou de ontem). Sessão aberta antes disso não vale mais."""
    ag = datetime.now()
    c = ag.replace(hour=HORA_LOGOUT[0], minute=HORA_LOGOUT[1], second=0, microsecond=0)
    if ag < c:
        c -= timedelta(days=1)
    return c.timestamp()


FALHAS = {}  # ip -> (erros seguidos, bloqueado até)


def usuario_atual():
    uid, tok = session.get("uid"), session.get("tok")
    if not uid or not tok:
        return None
    if session.get("em", 0) < corte_diario():
        return None  # logout geral diário (HORA_LOGOUT)
    with db() as c:  # a sessão só vale se for a mais recente desse login
        return c.execute("SELECT u.id, u.nome, u.login FROM usuarios u WHERE u.id=? AND u.ativo=1 AND u.sessao=? "
                         "AND EXISTS(SELECT 1 FROM acessos a WHERE a.usuario_id=u.id AND a.sistema='cronoanalise')", (uid, tok)).fetchone()


def admin_ativo():
    ate = session.get("admin_ate", 0)  # o modo administrador dura 30 min e também cai no logout geral diário
    return ate > time.time() and ate - 1800 >= corte_diario()


def bloqueado():
    return FALHAS.get(request.remote_addr, (0, 0))[1] > time.time()


AUD = Auditoria("cronoanalise", db)  # registro de auditoria (tabela "auditoria" deste banco)
ADMIN = {"nome": "Administrador", "login": "modo administrador"}


def falha(acao, detalhe="", usuario=None):
    ip = request.remote_addr
    n = FALHAS.get(ip, (0, 0))[0] + 1
    FALHAS[ip] = (0, time.time() + 60) if n >= 5 else (n, 0)
    AUD.registrar(acao, detalhe, usuario=usuario)
    if n >= 5:
        AUD.registrar("Bloqueio de 1 minuto: 5 falhas seguidas de login", f"ip {ip}", usuario=usuario)


@app.before_request
def exigir_login():
    p = request.path
    if p in PUBLICAS or p.startswith("/api/admin/") or usuario_atual():
        return None
    if p.startswith("/api/"):
        return ("Sessão encerrada." if session.get("uid") else "Faça login para continuar."), 401
    return redirect("/login")


@app.get("/login")
@app.get("/admin")
def pagina_acesso():
    return send_from_directory(PASTA, "acesso.html")


@app.get("/api/eu")
def api_eu():
    u = usuario_atual()
    return jsonify(logado=bool(u), admin=admin_ativo(), admin_definida=bool(cfg_get("admin")))


@app.post("/api/login")
def api_login():
    if bloqueado():
        return "Muitas tentativas. Aguarde 1 minuto.", 429
    j = request.get_json()
    with db() as c:
        u = c.execute("SELECT * FROM usuarios WHERE login=? AND ativo=1", ((j.get("login") or "").strip().lower(),)).fetchone()
    if not u or not check_password_hash(u["senha"], j.get("senha") or ""):
        falha("Falha de login", f"login digitado: {str(j.get('login') or '')[:40]}" + ("" if u else " (não existe ou desativado)"),
              usuario={"nome": u["nome"], "login": u["login"]} if u else None)
        return "Login ou senha incorretos.", 401
    FALHAS.pop(request.remote_addr, None)
    with db() as c:
        if not c.execute("SELECT 1 FROM acessos WHERE usuario_id=? AND sistema='cronoanalise'", (u["id"],)).fetchone():
            AUD.registrar("Login sem permissão neste sistema", usuario=u)
            return "Você não tem acesso a este sistema.", 403
    tok = secrets.token_hex(16)
    outra = bool(u["sessao"])
    with db() as c:  # este aparelho vira o único com sessão ativa; o anterior é desconectado
        c.execute("UPDATE usuarios SET sessao=? WHERE id=?", (tok, u["id"]))
    session.clear()
    session.permanent = True
    session["uid"] = u["id"]
    session["tok"] = tok
    session["em"] = time.time()  # hora do login (para o logout geral diário)
    AUD.registrar("Entrou no sistema", "derrubou o login que estava aberto em outro aparelho" if outra else "", usuario=u)
    return jsonify(ok=True)


@app.post("/api/logout")
def api_logout():
    u = usuario_atual()
    if u:
        with db() as c:
            c.execute("UPDATE usuarios SET sessao=NULL WHERE id=?", (u["id"],))
        AUD.registrar("Saiu do sistema", usuario=u)
    session.pop("uid", None)
    session.pop("tok", None)
    return jsonify(ok=True)


@app.post("/api/admin/entrar")
def admin_entrar():
    if bloqueado():
        return "Muitas tentativas. Aguarde 1 minuto.", 429
    h = cfg_get("admin")
    if not h or not check_password_hash(h, request.get_json().get("senha") or ""):
        falha("Falha na senha de administrador", usuario=ADMIN)
        return "Senha de administrador incorreta.", 401
    FALHAS.pop(request.remote_addr, None)
    session.permanent = True
    session["admin_ate"] = time.time() + 1800
    AUD.registrar("Entrou no modo administrador", usuario=ADMIN)
    return jsonify(ok=True)


@app.post("/api/admin/sair")
def admin_sair():
    if admin_ativo():
        AUD.registrar("Saiu do modo administrador", usuario=ADMIN)
    session.pop("admin_ate", None)
    return jsonify(ok=True)


@app.post("/api/admin/definir")
def admin_definir():
    """Cria a senha de administrador (só no PC do servidor) ou troca, se já estiver no modo administrador."""
    if not cfg_get("admin") and request.remote_addr not in ("127.0.0.1", "::1"):
        return "A senha de administrador só pode ser criada no PC do servidor: abra http://127.0.0.1:5000/admin nele.", 403
    if cfg_get("admin") and not admin_ativo():
        return "Entre como administrador primeiro.", 401
    nova = request.get_json().get("senha") or ""
    erro = senha_fraca(nova)
    if erro:
        return erro, 400
    primeira = not cfg_get("admin")
    cfg_set("admin", generate_password_hash(nova))
    AUD.registrar("Criou a senha de administrador" if primeira else "Trocou a senha de administrador", usuario=ADMIN)
    session.permanent = True
    session["admin_ate"] = time.time() + 1800
    return jsonify(ok=True)


@app.get("/api/admin/usuarios")
def admin_lista():
    if not admin_ativo():
        return "Entre como administrador.", 401
    with db() as c:
        us = [dict(r) for r in c.execute("SELECT id, nome, login, ativo FROM usuarios ORDER BY nome")]
        for u in us:
            u["acessos"] = [r["sistema"] for r in c.execute("SELECT sistema FROM acessos WHERE usuario_id=?", (u["id"],))]
        return jsonify(us)


@app.post("/api/admin/usuarios")
def admin_novo():
    if not admin_ativo():
        return "Entre como administrador.", 401
    j = request.get_json()
    nome, login, senha = (j.get("nome") or "").strip(), (j.get("login") or "").strip().lower(), j.get("senha") or ""
    if not nome or len(login) < 3 or " " in login:
        return "Informe o nome e um login de pelo menos 3 letras, sem espaços.", 400
    erro = senha_fraca(senha, login, nome)
    if erro:
        return erro, 400
    with db() as c:
        if c.execute("SELECT 1 FROM usuarios WHERE login=?", (login,)).fetchone():
            return "Esse login já existe.", 400
        cur = c.execute("INSERT INTO usuarios(nome,login,senha) VALUES(?,?,?)", (nome, login, generate_password_hash(senha)))
        c.executemany("INSERT OR IGNORE INTO acessos VALUES(?,?)", [(cur.lastrowid, s) for s in sis_ok(j.get("acessos"))])
    return jsonify(ok=True)


@app.post("/api/admin/usuarios/<int:i>")
def admin_edita(i):
    if not admin_ativo():
        return "Entre como administrador.", 401
    j = request.get_json()
    senha = j.get("senha") or ""
    if senha:
        with db() as c:
            alvo = c.execute("SELECT nome, login FROM usuarios WHERE id=?", (i,)).fetchone()
        erro = senha_fraca(senha, alvo["login"] if alvo else "", alvo["nome"] if alvo else "")
        if erro:
            return erro, 400
    with db() as c:
        if "ativo" in j:  # desativar não apaga nada: o histórico continua
            c.execute("UPDATE usuarios SET ativo=? WHERE id=?", (1 if j["ativo"] else 0, i))
        if senha:
            c.execute("UPDATE usuarios SET senha=?, sessao=NULL WHERE id=?", (generate_password_hash(senha), i))
        if "acessos" in j:  # vale na hora: cada pedido confere a permissão
            c.execute("DELETE FROM acessos WHERE usuario_id=?", (i,))
            c.executemany("INSERT INTO acessos VALUES(?,?)", [(i, s) for s in sis_ok(j["acessos"])])
    return jsonify(ok=True)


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
    ts, ps = dados(data)
    return jsonify(data=data, hoje=date.today().isoformat(), agora=agora(),  
                   usuario=(usuario_atual() or {"nome": ""})["nome"],
                   turnos=ts, pausas=ps, ops=ops_do_dia(data), maquinas=maquinas_do_dia(data), motivos=MOTIVOS, alerta_min=ALERTA_MIN)


@app.get("/api/operador")
def api_operador():
    """Pausas de um operador no mês (todos os dias em que ele deu entrada)."""
    nome = txt(request.args.get("nome"))
    mes = request.args.get("mes") or date.today().strftime("%Y-%m")
    if not nome or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", mes):
        raise Invalido("Operador ou mês inválido.")
    hoje, ag = date.today().isoformat(), seg(agora())
    with db() as c:
        ps = [dict(r) for r in c.execute(
            "SELECT p.os, p.inicio, p.fim, p.motivo, t.data, t.nome FROM pausas p JOIN turnos t ON t.id=p.turno_id "
            "WHERE t.data LIKE ? ORDER BY t.data, p.inicio", (mes + "-%",))]
        dias = {r["data"] for r in c.execute("SELECT data, nome FROM turnos WHERE data LIKE ?", (mes + "-%",))
                if r["nome"].casefold() == nome.casefold()}
    ps = [p for p in ps if p["nome"].casefold() == nome.casefold()]
    for p in ps:
        fim = seg(p["fim"]) if p["fim"] else (ag if p["data"] == hoje else seg(p["inicio"]))
        p["dur"] = max(0, fim - seg(p["inicio"]))
    return jsonify(nome=nome, mes=mes, dias_trab=len(dias), pausas=ps)


@app.post("/api/turno")
def novo_turno():
    j = request.get_json()
    data = dia_ok(j.get("data"))
    nome, proc = txt(j.get("nome")), txt(j.get("processo"))
    if not nome or not proc:
        return "Informe o nome e o processo do operador.", 400
    with db() as c:
        if c.execute("SELECT 1 FROM turnos WHERE data=? AND lower(nome)=lower(?)", (data, nome)).fetchone():
            return "Esse operador já tem entrada registrada neste dia.", 400
        ent = hora(j.get("hora")) or agora()
        cur = c.execute("INSERT INTO turnos(data,nome,processo,entrada) VALUES(?,?,?,?)", (data, nome, proc, ent))
        c.execute("INSERT INTO maquinas(turno_id,maquina,inicio) VALUES(?,?,?)", (cur.lastrowid, proc, ent))
    return jsonify(ok=True)


@app.post("/api/turno/<int:i>")
def set_turno(i):
    j = request.get_json()
    if j["campo"] not in CAMPOS:
        return "Campo inválido.", 400
    v = hora(j["hora"]) if "hora" in j else agora()  
    if j["campo"] == "entrada" and not v:
        return "A entrada não pode ficar vazia.", 400
    with db() as c:
        c.execute(f"UPDATE turnos SET {j['campo']}=? WHERE id=?", (v, i))
    return jsonify(ok=True)


@app.delete("/api/turno/<int:i>")
def del_turno(i):
    with db() as c:
        c.execute("DELETE FROM pausas WHERE turno_id=?", (i,))
        c.execute("DELETE FROM ops WHERE turno_id=?", (i,))
        c.execute("DELETE FROM maquinas WHERE turno_id=?", (i,))
        c.execute("DELETE FROM turnos WHERE id=?", (i,))
    return jsonify(ok=True)


@app.post("/api/pausa")
def nova_pausa():
    j = request.get_json()
    motivo = txt(j.get("motivo"))
    if not motivo:
        return "Informe o motivo da pausa.", 400
    with db() as c:
        if c.execute("SELECT 1 FROM pausas WHERE turno_id=? AND fim IS NULL", (j["turno_id"],)).fetchone():
            return "Esse operador já tem uma pausa aberta. Feche-a antes de abrir outra.", 400
        op = txt(j.get("os"))
        if not op:  # sem OP digitada: usa a OP anexada ao operador (a que está aberta)
            r = c.execute("SELECT op FROM ops WHERE turno_id=? AND fim IS NULL ORDER BY id DESC LIMIT 1", (j["turno_id"],)).fetchone()
            op = r["op"] if r else ""
        c.execute("INSERT INTO pausas(turno_id,os,inicio,motivo) VALUES(?,?,?,?)",
                  (j["turno_id"], op, hora(j.get("hora")) or agora(), motivo))
    return jsonify(ok=True)


@app.post("/api/pausa/<int:i>")
def set_pausa(i):
    j = request.get_json()
    if j["campo"] not in ("inicio", "fim"):
        return "Campo inválido.", 400
    v = hora(j["hora"]) if "hora" in j else agora()
    if j["campo"] == "inicio" and not v:
        return "O início não pode ficar vazio.", 400
    with db() as c:
        c.execute(f"UPDATE pausas SET {j['campo']}=? WHERE id=?", (v, i))
    return jsonify(ok=True)


@app.delete("/api/pausa/<int:i>")
def del_pausa(i):
    with db() as c:
        c.execute("DELETE FROM pausas WHERE id=?", (i,))
    return jsonify(ok=True)


@app.post("/api/op")
def nova_op():
    """Anexa uma OP a um operador. Se ele já tinha outra OP aberta, ela é encerrada nesse momento."""
    j = request.get_json()
    op = txt(j.get("op"))
    if not op:
        return "Informe a OP.", 400
    try:
        tid = int(j.get("turno_id"))
    except (TypeError, ValueError):
        raise Invalido("Operador inválido.")
    v = hora(j.get("hora")) or agora()
    with db() as c:
        if not c.execute("SELECT 1 FROM turnos WHERE id=?", (tid,)).fetchone():
            return "Operador não encontrado.", 400
        if c.execute("SELECT 1 FROM ops WHERE turno_id=? AND fim IS NULL AND lower(op)=lower(?)", (tid, op)).fetchone():
            return "Essa OP já está anexada a este operador.", 400
        c.execute("UPDATE ops SET fim=? WHERE turno_id=? AND fim IS NULL", (v, tid))
        c.execute("INSERT INTO ops(turno_id,op,inicio) VALUES(?,?,?)", (tid, op, v))
    return jsonify(ok=True)


@app.post("/api/op/<int:i>")
def set_op(i):
    j = request.get_json()
    if j["campo"] not in ("inicio", "fim"):
        return "Campo inválido.", 400
    v = hora(j["hora"]) if "hora" in j else agora()
    if j["campo"] == "inicio" and not v:
        return "O início não pode ficar vazio.", 400
    with db() as c:
        c.execute(f"UPDATE ops SET {j['campo']}=? WHERE id=?", (v, i))
    return jsonify(ok=True)


@app.delete("/api/op/<int:i>")
def del_op(i):
    with db() as c:
        c.execute("DELETE FROM ops WHERE id=?", (i,))
    return jsonify(ok=True)


@app.post("/api/maquina")
def troca_maquina():
    """Troca a máquina do operador: encerra o período na máquina atual e abre outro na nova."""
    j = request.get_json()
    nova = txt(j.get("maquina"))
    if not nova:
        return "Informe a nova máquina.", 400
    try:
        tid = int(j.get("turno_id"))
    except (TypeError, ValueError):
        raise Invalido("Operador inválido.")
    v = hora(j.get("hora")) or agora()
    with db() as c:
        t = c.execute("SELECT id, processo, entrada FROM turnos WHERE id=?", (tid,)).fetchone()
        if not t:
            return "Operador não encontrado.", 400
        aberto = c.execute("SELECT id, maquina FROM maquinas WHERE turno_id=? AND fim IS NULL ORDER BY id DESC LIMIT 1", (tid,)).fetchone()
        atual = aberto["maquina"] if aberto else t["processo"]
        if atual.casefold() == nova.casefold():
            return "O operador já está nessa máquina.", 400
        if aberto:
            c.execute("UPDATE maquinas SET fim=? WHERE id=?", (v, aberto["id"]))
        else:  # turno antigo, sem histórico: o período anterior vai da entrada até a troca
            c.execute("INSERT INTO maquinas(turno_id,maquina,inicio,fim) VALUES(?,?,?,?)", (tid, t["processo"], t["entrada"], v))
        c.execute("INSERT INTO maquinas(turno_id,maquina,inicio) VALUES(?,?,?)", (tid, nova, v))
        c.execute("UPDATE turnos SET processo=? WHERE id=?", (nova, tid))
    return jsonify(ok=True)


@app.post("/api/maquina/<int:i>")
def set_maquina(i):
    j = request.get_json()
    if j["campo"] not in ("inicio", "fim"):
        return "Campo inválido.", 400
    v = hora(j["hora"]) if "hora" in j else agora()
    if j["campo"] == "inicio" and not v:
        return "O início não pode ficar vazio.", 400
    with db() as c:
        c.execute(f"UPDATE maquinas SET {j['campo']}=? WHERE id=?", (v, i))
    return jsonify(ok=True)


_TAB = {"turno": "turnos", "pausa": "pausas", "op": "ops", "maquina": "maquinas"}


def aud_antes(req):
    """Estado ANTES da alteração, para o registro mostrar o que foi mudado ou apagado."""
    p = req.path.split("/")  # ['', 'api', 'turno', '5']
    i = (req.view_args or {}).get("i")
    with db() as c:
        if len(p) >= 5 and p[2] == "admin" and p[3] == "usuarios" and i:
            u = c.execute("SELECT id, nome, login, ativo FROM usuarios WHERE id=?", (i,)).fetchone()
            if not u:
                return None
            d = dict(u)
            d["acessos"] = [r["sistema"] for r in c.execute("SELECT sistema FROM acessos WHERE usuario_id=?", (i,))]
            return d
        if len(p) < 3 or p[2] not in _TAB:
            return None
        tab = _TAB[p[2]]
        if i:
            r = c.execute(f"SELECT * FROM {tab} WHERE id=?", (i,)).fetchone()
            d = dict(r) if r else None
            if d and tab == "turnos" and req.method == "DELETE":  # apagar o turno leva junto pausas, OPs e máquinas
                for t in ("pausas", "ops", "maquinas"):
                    d[t] = [dict(x) for x in c.execute(f"SELECT * FROM {t} WHERE turno_id=?", (i,))]
            elif d and "turno_id" in d:
                t = c.execute("SELECT nome, data FROM turnos WHERE id=?", (d["turno_id"],)).fetchone()
                if t:
                    d["operador"], d["dia"] = t["nome"], t["data"]
            return d
        j = req.get_json(silent=True) or {}
        if "turno_id" in j:  # criação: mostra de quem é o turno
            t = c.execute("SELECT nome, data FROM turnos WHERE id=?", (j.get("turno_id"),)).fetchone()
            return {"operador": t["nome"], "dia": t["data"]} if t else None
    return None


ROTULOS = {("POST", "/api/turno"): "Registrou a entrada de um operador",
           ("POST", "/api/turno/<int:i>"): "Alterou um horário do turno",
           ("DELETE", "/api/turno/<int:i>"): "APAGOU um turno (com pausas, OPs e máquinas)",
           ("POST", "/api/pausa"): "Abriu uma pausa", ("POST", "/api/pausa/<int:i>"): "Alterou uma pausa",
           ("DELETE", "/api/pausa/<int:i>"): "APAGOU uma pausa",
           ("POST", "/api/op"): "Anexou uma OP ao operador", ("POST", "/api/op/<int:i>"): "Alterou horário de uma OP",
           ("DELETE", "/api/op/<int:i>"): "APAGOU uma OP",
           ("POST", "/api/maquina"): "Trocou a máquina do operador", ("POST", "/api/maquina/<int:i>"): "Alterou horário de uma máquina",
           ("POST", "/api/admin/usuarios"): "Cadastrou um usuário", ("POST", "/api/admin/usuarios/<int:i>"): "Alterou um usuário"}


def aud_quem():
    return ADMIN if request.path.startswith("/api/admin/") else usuario_atual()


AUD.instalar(app, aud_quem, snapshot=aud_antes,
             rotulo=lambda req, antes, corpo: ROTULOS.get((req.method, req.url_rule.rule if req.url_rule else "")),
             ignorar=("/api/login", "/api/logout", "/api/admin/entrar", "/api/admin/sair", "/api/admin/definir"))


@app.get("/api/admin/auditoria")
def admin_auditoria():
    """Registro dos 3 sistemas juntos (só no modo administrador). Os bancos dos outros são lidos sem poder gravar."""
    if not admin_ativo():
        return "Entre como administrador.", 401
    a = request.args
    try:
        lim = max(1, min(int(a.get("limite") or 300), 2000))
    except ValueError:
        lim = 300
    fontes = [("cronoanalise", db, None),
              ("ferramentaria", None, achar_banco(PASTA, "ferramentaria.db", "caminho_ferramentaria.txt")),
              ("relatorio", None, achar_banco(PASTA, "relatorio.db", "caminho_relatorio.txt"))]
    itens, lidas = consultar(fontes, sistema=a.get("sistema") or "", usuario=(a.get("usuario") or "").strip(),
                             q=(a.get("q") or "").strip(), de=a.get("de") or "", ate=a.get("ate") or "", limite=lim)
    return jsonify(itens=itens, fontes=lidas)


@app.get("/exportar")
def exportar():
    data = dia_ok(request.args.get("data"))
    AUD.registrar("Baixou o Excel do dia", f"dia {data}", usuario=usuario_atual())
    ts, ps = dados(data)
    d = lambda s: s / 86400
    wb = Workbook()
    a = wb.active
    a.title = "Entrada e Saída"
    a.append(["Data", "Operador", "Processo", "Entrada", "Saída almoço", "Volta almoço", "Saída final",
              "Tempo presente", "Almoço", "Tempo total", "Pausas", "Tempo real de trabalho"])
    for t in ts:
        a.append([data, t["nome"], t["processo"], t["entrada"], t["saida_almoco"], t["volta_almoco"],
                  t["saida_final"], d(t["pres"]), d(t["alm"]), d(t["tot"]), d(t["pau"]), d(t["trab"])])
    b = wb.create_sheet("Pausas")
    b.append(["Data", "Operador", "Processo", "OP/Peça", "Início", "Fim", "Duração", "Motivo"])
    for p in ps:
        b.append([data, p["nome"], p["processo"], p["os"], p["inicio"], p["fim"], d(p["dur"]), p["motivo"]])
    o = wb.create_sheet("OPs")
    o.append(["Data", "Operador", "Processo", "OP/Peça", "Início", "Fim", "Duração"])
    for x in ops_do_dia(data):
        o.append([data, x["nome"], x["processo"], x["op"], x["inicio"], x["fim"], d(x["dur"])])
    mq = wb.create_sheet("Máquinas")
    mq.append(["Data", "Operador", "Máquina", "Início", "Fim", "Duração"])
    for x in maquinas_do_dia(data):
        mq.append([data, x["nome"], x["maquina"], x["inicio"], x["fim"] or x["saida_final"], d(x["dur"])])
    for ws, cols in ((a, "HIJKL"), (b, "G"), (o, "G"), (mq, "F")):
        for cel in ws[1]:
            cel.font = Font(bold=True)
        ws.freeze_panes = "A2"
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = 22
        for col in cols:
            for cel in ws[col][1:]:
                cel.number_format = "[h]:mm:ss"
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"cronoanalise_{data}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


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
    """No Windows, clicar na janela preta entra no modo de seleção e PAUSA o programa. Isto desliga esse modo."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-10)  # entrada do console
        m = ctypes.c_uint32()
        k.GetConsoleMode(h, ctypes.byref(m))
        k.SetConsoleMode(h, (m.value & ~0x0040) | 0x0080)
    except Exception:
        pass


def cabecalho():
    print(f"\nNeste PC: http://127.0.0.1:5000\nCelulares e outros PCs (mesma rede): http://{ip_local()}:5000\n")
    print(f"Pasta dos arquivos: {PASTA}")
    for f in ("index.html", "acesso.html", "LogoThermic.png", "LogoThermic.ico"):
        if not os.path.exists(os.path.join(PASTA, f)):
            print(f"ATENCAO: {f} nao foi encontrado nessa pasta")
    print(f"Limpeza diaria com backup as {HORA_LIMPEZA} (pasta backup)")
    print("Cadastro de usuarios e senha de administrador: http://127.0.0.1:5000/admin\n")


def limpeza():
    """Backup do banco, compactação e limpeza da janela. Não apaga nenhum registro."""
    os.makedirs(BACKUP, exist_ok=True)
    destino = os.path.join(BACKUP, f"cronoanalise_{date.today().isoformat()}.db")
    with db() as c:
        copia = sqlite3.connect(destino)
        try:
            c.backup(copia)
        finally:
            copia.close()
    try:  # compacta o arquivo do banco
        c = sqlite3.connect(DB, isolation_level=None)
        c.execute("VACUUM")
        c.close()
    except sqlite3.Error:
        pass
    limite = time.time() - DIAS_BACKUP * 86400
    for f in os.listdir(BACKUP):
        p = os.path.join(BACKUP, f)
        if f.endswith(".db") and os.path.getmtime(p) < limite:
            os.remove(p)
    os.system("cls" if os.name == "nt" else "clear")
    cabecalho()
    print(f"Limpeza das {datetime.now():%H:%M} concluida. Backup salvo em {destino}")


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


def agendador():
    feito = None
    while True:
        try:
            agora_str = datetime.now().strftime("%H:%M")
            if agora_str >= HORA_REINICIO:
                reiniciar()  # não retorna: o processo encerra dentro desta chamada
            if agora_str >= HORA_LIMPEZA and feito != date.today():
                feito = date.today()
                limpeza()
            agora_ts = time.time()  # aproveita e limpa bloqueios de login já expirados
            for ip in list(FALHAS):
                if FALHAS[ip][1] and FALHAS[ip][1] <= agora_ts:
                    FALHAS.pop(ip, None)
        except Exception as e:
            print("Falha na limpeza:", e)
        time.sleep(30)


def servir():
    try:
        from waitress import serve  # servidor próprio para ficar ligado por dias
    except ImportError:
        app.run(host="0.0.0.0", port=5000)
        return
    for tentativa in range(15):  # tenta de novo se a porta ainda estiver presa (ex.: reinício automático)
        try:
            serve(app, host="0.0.0.0", port=5000, threads=8)
            return
        except OSError:
            if tentativa == 14:
                raise
            time.sleep(2)


if __name__ == "__main__":
    sem_quickedit()
    logging.getLogger("werkzeug").setLevel(logging.ERROR)  # não escreve uma linha por requisição na janela
    cabecalho()
    threading.Thread(target=agendador, daemon=True).start()
    try:
        servir()
    except Exception as e:  # mostra o erro em vez de fechar a janela de uma vez
        print("\nERRO:", e)
        input("Pressione Enter para fechar...")
