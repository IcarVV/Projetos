"""Login compartilhado entre os sistemas da Thermic.

Os usuários, as senhas e as permissões de cada sistema ficam no banco da cronoanálise (cadastro feito na tela
/admin dela). Este módulo só LÊ esse banco, para conferir login, senha e se a pessoa pode usar ESTE sistema.
O cookie, o código de sessão e a chave de assinatura ficam no banco do próprio sistema.
"""
import glob
import os
import secrets
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

from flask import jsonify, redirect, request, session
from werkzeug.security import check_password_hash

PAGINA = """<!doctype html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<link rel="icon" href="/LogoThermic.ico"><title>Thermic - Entrar</title><style>
:root{--aco:#800812;--azul:#25040a;--mut:#5b6672;--linha:#c3cad1;--brasa:#d23b1c}*{box-sizing:border-box}
body{margin:0;background:#e6e9ec;color:var(--aco);font:16px/1.4 Bahnschrift,"DIN Alternate","Segoe UI",system-ui,sans-serif}
header{display:flex;gap:12px;align-items:center;padding:12px 20px;background:var(--aco);color:#fff}header img{background:#fff;padding:4px 8px;border-radius:2px}
h1{margin:0;font-size:22px;font-weight:600}h1 small{font-weight:400;opacity:.7;margin-left:8px;font-size:18px}
main{max-width:420px;margin:24px auto;padding:0 16px}section{background:#f7f8f9;border-top:6px solid var(--azul);padding:16px}
label{display:grid;gap:2px;font-size:13px;color:var(--mut);margin-bottom:10px}
input,button{font:inherit;min-height:42px;padding:6px 10px;border:1px solid var(--linha);border-radius:3px;background:#fff;color:var(--aco)}
button{background:var(--azul);border-color:var(--azul);color:#fff;font-weight:600;cursor:pointer;width:100%}
#m{color:var(--brasa);font-weight:600;margin:10px 0 0}.n{color:var(--mut);font-size:14px}
.pw{position:relative;display:block}.pw input{width:100%;padding-right:48px}
.olho{position:absolute;right:2px;top:2px;bottom:2px;min-height:0;width:42px;padding:0;border:0;background:transparent;color:var(--mut);display:flex;align-items:center;justify-content:center;cursor:pointer}
.olho:hover{color:var(--aco)}.olho svg{width:22px;height:22px}
</style></head><body><header><img src="/logo" alt="Logo Thermic" height="48"><h1>Thermic<small>@SISTEMA@</small></h1></header>
<main><section><form onsubmit="return e(event)"><label>Login<input id="l" autocomplete="username" autocapitalize="none"></label>
<label>Senha<span class="pw"><input id="s" type="password" autocomplete="current-password"><button type="button" class="olho"></button></span></label><button>Entrar</button></form><p id="m"></p>
<p class="n">O login e a senha são os mesmos da cronoanálise. Se aparecer "sem acesso", peça ao administrador para liberar este sistema.</p></section></main>
<script>const q=s=>document.querySelector(s);
const ABERTO='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12z"/><circle cx="12" cy="12" r="3"/></svg>';
const FECHADO='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M17.94 17.94A10.9 10.9 0 0 1 12 19c-7 0-11-7-11-7a19.8 19.8 0 0 1 5.06-5.94"/><path d="M9.9 4.24A10.9 10.9 0 0 1 12 4c7 0 11 7 11 7a19.9 19.9 0 0 1-3.17 4.19"/><path d="M14.12 14.12A3 3 0 1 1 9.88 9.88"/><line x1="1" y1="1" x2="23" y2="23"/></svg>';
document.querySelectorAll('.olho').forEach(b=>{const i=b.previousElementSibling;
 b.pinta=()=>{const v=i.type==='text';b.innerHTML=v?ABERTO:FECHADO;b.setAttribute('aria-label',v?'Ocultar senha':'Mostrar senha');b.setAttribute('aria-pressed',String(v))};
 b.onclick=()=>{i.type=i.type==='password'?'text':'password';b.pinta();i.focus()};b.pinta()});
fetch('/api/eu').then(r=>r.json()).then(u=>{if(u.logado)location='/'});
if(location.search.includes('encerrado'))q('#m').textContent='Sua sessão foi encerrada. Entre de novo.';
async function e(v){v.preventDefault();const r=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({login:q('#l').value,senha:q('#s').value})});if(r.ok)location='/';else q('#m').textContent=await r.text();return false}</script></body></html>"""


HORA_LOGOUT = (12, 30)  # todo dia, nesse horário, todos os aparelhos são deslogados


def corte_diario():
    """Momento do último logout geral (12:30 de hoje ou de ontem). Sessão aberta antes disso não vale mais."""
    ag = datetime.now()
    c = ag.replace(hour=HORA_LOGOUT[0], minute=HORA_LOGOUT[1], second=0, microsecond=0)
    if ag < c:
        c -= timedelta(days=1)
    return c.timestamp()


_ACHADOS = {}
_PULAR = {"windows", "program files", "program files (x86)", "programdata", "appdata", "$recycle.bin",
          "system volume information", "node_modules", "backup", "__pycache__", "build"}


def achar_banco(pasta, nome, txt_arq):
    """Acha o banco de outro sistema: o caminho escrito em `txt_arq` (na pasta do programa) ou, se não houver,
    procura nas pastas ao redor (qualquer versão). A busca é limitada (poucos níveis e poucas pastas)
    e nunca começa na raiz do disco. Se houver mais de um, vale o alterado por último."""
    arq = os.path.join(pasta, txt_arq)
    if os.path.exists(arq):
        t = open(arq, encoding="utf-8").read().strip().strip('"')
        if t:
            return t
    c = _ACHADOS.get((pasta, nome))
    if c and time.time() - c[0] < (30 if c[1] else 3):  # o que não foi achado é procurado de novo em poucos segundos
        return c[1]
    pai = os.path.dirname(pasta)
    raizes = [p for p in (pai, os.path.dirname(pai)) if os.path.dirname(p) != p]
    achados, vistos = [], set()
    for raiz in raizes:
        fila, n = [(raiz, 0)], 0
        while fila and n < 3000:
            d, nivel = fila.pop(0)
            if d in vistos:
                continue
            vistos.add(d)
            n += 1
            try:
                with os.scandir(d) as it:
                    for e in it:
                        if e.is_file() and e.name.lower() == nome:
                            achados.append(e.path)
                        elif nivel < 4 and e.is_dir(follow_symlinks=False) and not e.name.startswith(".") \
                                and e.name.lower() not in _PULAR:
                            fila.append((e.path, nivel + 1))
            except OSError:
                pass
    p = max(achados, key=os.path.getmtime) if achados else ""
    _ACHADOS[(pasta, nome)] = (time.time(), p)
    return p


def ativar(app, sistema, rotulo, cookie, pasta, db_local, audit=None):
    """Liga o login neste sistema. `sistema` é o nome da permissão (cronoanalise, ferramentaria ou relatorio).
    `audit` (opcional) é Auditoria.registrar: grava entradas, falhas de login e saídas no registro de auditoria."""
    reg = audit or (lambda *a, **k: None)
    falhas = {}

    with db_local() as c:
        c.execute("CREATE TABLE IF NOT EXISTS auth_config(chave TEXT PRIMARY KEY, valor TEXT)")
        c.execute("CREATE TABLE IF NOT EXISTS auth_sessoes(uid INTEGER PRIMARY KEY, tok TEXT)")
        if not c.execute("SELECT 1 FROM auth_config WHERE chave='secret'").fetchone():
            c.execute("INSERT INTO auth_config VALUES('secret',?)", (secrets.token_hex(32),))
        app.secret_key = c.execute("SELECT valor FROM auth_config WHERE chave='secret'").fetchone()["valor"]
    app.permanent_session_lifetime = timedelta(days=7)
    app.config.update(SESSION_COOKIE_NAME=cookie, SESSION_COOKIE_SAMESITE="Lax")

    def caminho():
        return achar_banco(pasta, "cronoanalise.db", "caminho_cronoanalise.txt")

    def crono():
        p = caminho()
        if not p or not os.path.exists(p):
            return None
        try:
            c = sqlite3.connect(Path(p).resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
            c.row_factory = sqlite3.Row
            return c
        except sqlite3.Error:
            return None

    def pode(c, uid):  # usuário ativo e com permissão para este sistema
        return c.execute("SELECT u.id, u.nome, u.login FROM usuarios u JOIN acessos a ON a.usuario_id=u.id "
                         "WHERE u.id=? AND u.ativo=1 AND a.sistema=?", (uid, sistema)).fetchone()

    def atual():
        uid, tok = session.get("uid"), session.get("tok")
        if not uid or not tok:
            return None
        if session.get("em", 0) < corte_diario():
            return None  # logout geral diário (HORA_LOGOUT)
        with db_local() as c:
            if not c.execute("SELECT 1 FROM auth_sessoes WHERE uid=? AND tok=?", (uid, tok)).fetchone():
                return None  # o mesmo login foi aberto em outro aparelho
        cr = crono()
        if not cr:
            return None
        try:
            return pode(cr, uid)
        except sqlite3.Error:
            return None
        finally:
            cr.close()

    @app.before_request
    def exigir_login():
        p = request.path
        if p in ("/login", "/api/login", "/api/logout", "/api/eu", "/logo", "/LogoThermic.ico", "/favicon.ico") or atual():
            return None
        if p.startswith("/api/"):
            return ("Sessão encerrada." if session.get("uid") else "Faça login para continuar."), 401
        return redirect("/login")

    @app.get("/login")
    def pagina_login():
        return PAGINA.replace("@SISTEMA@", rotulo)

    @app.get("/api/eu")
    def api_eu():
        u = atual()
        return jsonify(logado=bool(u), nome=u["nome"] if u else "")

    @app.post("/api/login")
    def api_login():
        ip = request.remote_addr
        if falhas.get(ip, (0, 0))[1] > time.time():
            return "Muitas tentativas. Aguarde 1 minuto.", 429
        j = request.get_json() or {}
        cr = crono()
        if not cr:
            return "Não achei o banco de usuários da cronoanálise.", 503
        try:
            u = cr.execute("SELECT id, nome, login, senha, ativo FROM usuarios WHERE login=?", ((j.get("login") or "").strip().lower(),)).fetchone()
            if not (u and u["ativo"] and check_password_hash(u["senha"], j.get("senha") or "")):
                n = falhas.get(ip, (0, 0))[0] + 1
                falhas[ip] = (0, time.time() + 60) if n >= 5 else (n, 0)
                reg("Falha de login", f"login digitado: {str(j.get('login') or '')[:40]}" + ("" if u else " (não existe ou desativado)"),
                    usuario={"nome": u["nome"], "login": u["login"]} if u else None)
                if n >= 5:
                    reg("Bloqueio de 1 minuto: 5 falhas seguidas de login", f"ip {ip}")
                return "Login ou senha incorretos.", 401
            if not pode(cr, u["id"]):
                reg("Login sem permissão neste sistema", usuario=u)
                return "Você não tem acesso a este sistema.", 403
        finally:
            cr.close()
        falhas.pop(ip, None)
        tok = secrets.token_hex(16)
        with db_local() as c:  # este aparelho vira o único com sessão ativa para esse login
            outra = bool(c.execute("SELECT 1 FROM auth_sessoes WHERE uid=?", (u["id"],)).fetchone())
            c.execute("INSERT OR REPLACE INTO auth_sessoes VALUES(?,?)", (u["id"], tok))
        session.clear()
        session.permanent = True
        session["uid"], session["tok"], session["em"] = u["id"], tok, time.time()
        reg("Entrou no sistema", "derrubou o login que estava aberto em outro aparelho" if outra else "", usuario=u)
        return jsonify(ok=True)

    @app.post("/api/logout")
    def api_logout():
        u = atual()
        if u:
            with db_local() as c:
                c.execute("DELETE FROM auth_sessoes WHERE uid=?", (u["id"],))
            reg("Saiu do sistema", usuario=u)
        session.clear()
        return jsonify(ok=True)

    return atual
