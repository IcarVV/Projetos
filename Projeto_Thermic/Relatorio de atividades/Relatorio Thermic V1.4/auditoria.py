"""Registro de auditoria da Thermic (o MESMO arquivo vai na pasta dos 3 sistemas).

Cada sistema grava os seus eventos numa tabela `auditoria` do PRÓPRIO banco:
  - quem entrou (e as tentativas que falharam), quem saiu;
  - toda alteração e toda exclusão (POST/PUT/PATCH/DELETE que deu certo), com o estado ANTES e os dados novos.
Senhas nunca são gravadas. A tela de consulta fica no /admin da cronoanálise e junta os 3 sistemas
(os bancos dos outros dois são abertos só para leitura).
"""
import json
import os
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from flask import g, request

SENSIVEL = ("senha", "password", "secret", "token", "tok")
MUTAVEIS = ("POST", "PUT", "PATCH", "DELETE")
MAX_DETALHE = 4000
SISTEMAS = ("cronoanalise", "ferramentaria", "relatorio")

_ACHADOS = {}
_PULAR = {"windows", "program files", "program files (x86)", "programdata", "appdata", "$recycle.bin",
          "system volume information", "node_modules", "backup", "__pycache__", "build"}


def achar_banco(pasta, nome, txt_arq):
    """Acha o banco de outro sistema: o caminho escrito em `txt_arq` (na pasta do programa) ou, se não houver,
    procura nas pastas ao redor (qualquer versão), com limite de níveis e de pastas. Vale o mexido por último."""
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


def _limpa(v, nivel=0):
    """Copia o dado sem nenhum campo de senha e com textos curtos."""
    if nivel > 6:
        return "..."
    if isinstance(v, dict):
        return {k: ("***" if any(s in str(k).lower() for s in SENSIVEL) else _limpa(x, nivel + 1)) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_limpa(x, nivel + 1) for x in v[:60]]
    if isinstance(v, str) and len(v) > 300:
        return v[:300] + "..."
    return v


def _campo(u, k):
    try:
        return str(u[k] or "")
    except (KeyError, IndexError, TypeError):
        return ""


class Auditoria:
    def __init__(self, sistema, db):
        self.sistema, self.db = sistema, db
        with db() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS auditoria(id INTEGER PRIMARY KEY AUTOINCREMENT, quando TEXT, sistema TEXT,
                usuario TEXT, login TEXT, acao TEXT, detalhe TEXT, ip TEXT)""")
            c.execute("CREATE INDEX IF NOT EXISTS ix_auditoria_quando ON auditoria(quando)")

    def registrar(self, acao, detalhe="", usuario=None, login=""):
        """Grava um evento. Nunca derruba o sistema: se falhar, só avisa na janela."""
        try:
            if not isinstance(detalhe, str):
                detalhe = json.dumps(_limpa(detalhe), ensure_ascii=False, default=str, separators=(",", ":"))
            try:
                ip = request.remote_addr or ""
            except RuntimeError:
                ip = ""
            with self.db() as c:
                c.execute("INSERT INTO auditoria(quando,sistema,usuario,login,acao,detalhe,ip) VALUES(?,?,?,?,?,?,?)",
                          (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), self.sistema, _campo(usuario, "nome"),
                           login or _campo(usuario, "login"), str(acao)[:120], detalhe[:MAX_DETALHE], ip))
        except Exception as e:
            print("Aviso: não consegui gravar a auditoria:", e)

    def instalar(self, app, quem, snapshot=None, rotulo=None, ignorar=(), comparar=False):
        """Registra sozinho toda alteração/exclusão que deu certo.
        quem()            -> usuário atual (dict ou linha do banco com nome/login) ou None
        snapshot(req)     -> estado ANTES da alteração (para saber o que foi apagado/mudado)
        rotulo(req,antes,corpo) -> texto da ação; se None/'' usa 'METODO /rota'
        ignorar           -> caminhos que já se registram sozinhos (login, logout...)
        comparar          -> se True e houver 'antes', grava só os campos que mudaram (de -> para)"""
        ignorar = tuple(ignorar)

        @app.before_request
        def _aud_antes():
            g.aud_antes = None
            if request.method in MUTAVEIS and snapshot and not request.path.startswith(ignorar):
                try:
                    g.aud_antes = snapshot(request)
                except Exception:
                    g.aud_antes = None

        @app.after_request
        def _aud_depois(r):
            if request.method not in MUTAVEIS or r.status_code >= 400 or request.path.startswith(ignorar):
                return r
            try:
                corpo = request.get_json(silent=True)
                antes = getattr(g, "aud_antes", None)
                acao = (rotulo(request, antes, corpo) if rotulo else None) or \
                    f"{request.method} {request.url_rule.rule if request.url_rule else request.path}"
                det = {}
                if request.view_args:
                    det["alvo"] = request.view_args
                if comparar and isinstance(corpo, dict) and request.method != "DELETE":
                    if isinstance(antes, dict):
                        mud = {k: {"de": antes.get(k), "para": v} for k, v in corpo.items()
                               if k not in ("criado", "atualizado") and antes.get(k) != v}
                        det["mudou"] = mud or "nada mudou"
                    else:
                        det["novo"] = corpo
                else:
                    if corpo is not None:
                        det["dados"] = corpo
                    if antes is not None:
                        det["antes"] = antes
                self.registrar(acao, det, usuario=quem())
            except Exception as e:
                print("Aviso: auditoria:", e)
            return r


def consultar(fontes, sistema="", usuario="", q="", de="", ate="", limite=300):
    """Junta os registros dos sistemas. fontes = [(nome_do_sistema, db_local_ou_None, caminho_ou_None)].
    Os bancos que não são o local são abertos SÓ para leitura. Devolve (itens, quais_fontes_foram_lidas)."""
    sql = "SELECT id, quando, sistema, usuario, login, acao, detalhe, ip FROM auditoria WHERE 1=1"
    par = []
    if usuario:
        sql += " AND (lower(usuario) LIKE ? OR lower(login) LIKE ?)"
        par += [f"%{usuario.lower()}%"] * 2
    if q:
        sql += " AND (lower(acao) LIKE ? OR lower(detalhe) LIKE ?)"
        par += [f"%{q.lower()}%"] * 2
    if de:
        sql += " AND substr(quando,1,10)>=?"
        par.append(de)
    if ate:
        sql += " AND substr(quando,1,10)<=?"
        par.append(ate)
    sql += " ORDER BY quando DESC, id DESC LIMIT ?"
    itens, lidas = [], {}
    for nome, local, caminho in fontes:
        if sistema and sistema != nome:
            continue
        c = None
        try:
            if local is not None:
                with local() as c:
                    itens += [dict(r) for r in c.execute(sql, par + [limite])]
            else:
                if not caminho or not os.path.exists(caminho):
                    lidas[nome] = False
                    continue
                c = sqlite3.connect(Path(caminho).resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
                c.row_factory = sqlite3.Row
                itens += [dict(r) for r in c.execute(sql, par + [limite])]
            lidas[nome] = True
        except sqlite3.Error:
            lidas[nome] = False  # banco achado, mas ainda sem a tabela (sistema não atualizado)
        finally:
            if c is not None and local is None:
                c.close()
    itens.sort(key=lambda x: (x["quando"], x["id"]), reverse=True)
    return itens[:limite], lidas
