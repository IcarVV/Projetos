import json
import logging
import os
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape as xe

from flask import Flask, abort, jsonify, request, send_file, send_from_directory

from auditoria import Auditoria
from auth import achar_banco, ativar

PORTA = 5002
HORA_REINICIO = "23:30"  # todo dia, nesse horário: fecha e abre de novo sozinho (zera memória acumulada)
HORA_VACUUM = "23:50"  # todo dia, nesse horário: compacta o banco (não apaga nenhum registro)
KINDS = ("relatorios", "pecas", "ops", "calculos")
PASTA = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
         else os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(PASTA, "relatorio.db")
IMGS = os.path.join(PASTA, "imagens")  # fotos anexadas aos relatórios (faça backup junto com o relatorio.db)
os.makedirs(IMGS, exist_ok=True)
ID_IMG = re.compile(r"[0-9a-f]{16}")
ID_DOC = re.compile(r"[A-Za-z0-9_-]{1,40}")
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 8_000_000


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


AUD = Auditoria("relatorio", db)  # registro de auditoria (tabela "auditoria" deste banco)
atual = ativar(app, "relatorio", "Relatório de Atividades", "thermic_rel", PASTA, db, audit=AUD.registrar)  # login e permissão vêm da cronoanálise
NOMES_K = {"relatorios": "relatório", "pecas": "peça (tempos padrão)", "calculos": "cálculo", "ops": "OP"}


def aud_antes(req):
    """Documento como estava ANTES de salvar/apagar (para mostrar o que mudou)."""
    va = req.view_args or {}
    k = va.get("k")
    if k not in KINDS:
        return None
    i = va.get("i") or (req.get_json(silent=True) or {}).get("id")
    if not i:
        return None
    with db() as c:
        r = c.execute("SELECT dados FROM docs WHERE kind=? AND id=?", (k, str(i))).fetchone()
    return json.loads(r["dados"]) if r else None


def aud_rotulo(req, antes, corpo):
    k = (req.view_args or {}).get("k")
    if req.path == "/api/img":
        return "Enviou uma foto"
    if k in NOMES_K:
        return "APAGOU " + NOMES_K[k] if req.method == "DELETE" else ("Editou " if antes else "Criou ") + NOMES_K[k]
    return None


AUD.instalar(app, atual, snapshot=aud_antes, rotulo=aud_rotulo, comparar=True, ignorar=("/api/login", "/api/logout"))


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


# ---------------------------------------------------------------- integração (somente leitura)
def abrir_ro(nome, txt):
    """Abre o banco de outro sistema só para leitura. Devolve None se não achar."""
    p = achar_banco(PASTA, nome, txt)
    if not p or not os.path.exists(p):
        return None
    try:
        c = sqlite3.connect(Path(p).resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
        c.row_factory = sqlite3.Row
        return c
    except sqlite3.Error:
        return None


chave = lambda s: str(s or "").strip().lower()


def seg(h):
    try:
        a, b, *c = map(int, str(h).split(":"))
        return a * 3600 + b * 60 + (c[0] if c else 0)
    except (ValueError, TypeError):
        return None


def ov(a1, a2, b1, b2):
    return max(0, min(a2, b2) - max(a1, b1))


def uniao(iv):
    """Junta intervalos que se cruzam (para não descontar duas vezes o mesmo tempo)."""
    out = []
    for a, b in sorted(i for i in iv if i[1] > i[0]):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def tempo_ops(c, op=None, de=None, ate=None):
    """Tempo real por OP, em segundos: tempo da OP no turno - almoço - pausas registradas (soma dos operadores).
    Devolve {chave_da_op: {...}}."""
    hoje, ag = date.today().isoformat(), seg(datetime.now().strftime("%H:%M:%S"))
    sql = ("SELECT o.id, o.op, o.inicio, o.fim, o.turno_id, t.data, t.nome, t.saida_almoco, t.volta_almoco, t.saida_final "
           "FROM ops o JOIN turnos t ON t.id=o.turno_id WHERE 1=1")
    par = []
    if op:
        sql += " AND lower(trim(o.op))=?"
        par.append(chave(op))
    if de:
        sql += " AND t.data>=?"
        par.append(de)
    if ate:
        sql += " AND t.data<=?"
        par.append(ate)
    res = {}
    for r in c.execute(sql + " ORDER BY t.data, o.inicio", par).fetchall():
        h = r["data"] == hoje
        s_ini = seg(r["inicio"])
        if s_ini is None:
            continue
        fim_t = seg(r["saida_final"])
        e = seg(r["fim"])
        if e is None:
            e = (min(ag, fim_t) if fim_t else ag) if h else (fim_t if fim_t else s_ini)
        e = max(e, s_ini)
        limite = fim_t if fim_t else (ag if h else 86400)
        alm = []
        sa = seg(r["saida_almoco"])
        if sa is not None:
            va = seg(r["volta_almoco"])
            alm.append((sa, va if va is not None else limite))
        pau = []
        for p in c.execute("SELECT inicio, fim FROM pausas WHERE turno_id=?", (r["turno_id"],)):
            pi = seg(p["inicio"])
            if pi is None:
                continue
            pf = seg(p["fim"])
            pau.append((pi, pf if pf is not None else (ag if h else pi)))
        trab = e - s_ini
        tira = sum(ov(s_ini, e, a, b) for a, b in uniao(alm + pau))
        so_pau = sum(ov(s_ini, e, a, b) for a, b in uniao(pau))
        mq = c.execute("SELECT maquina FROM maquinas WHERE turno_id=? AND inicio<=? ORDER BY inicio DESC, id DESC LIMIT 1",
                       (r["turno_id"], r["inicio"] or "99")).fetchone()
        if not mq:
            mq = c.execute("SELECT maquina FROM maquinas WHERE turno_id=? ORDER BY inicio, id LIMIT 1", (r["turno_id"],)).fetchone()
        if not mq:
            mq = c.execute("SELECT processo AS maquina FROM turnos WHERE id=?", (r["turno_id"],)).fetchone()
        x = res.setdefault(chave(r["op"]), {"op": str(r["op"]).strip(), "trab": 0, "pau": 0, "real": 0,
                                            "nomes": [], "maquinas": [], "maquina": "", "operador": "", "dias": set()})
        x["trab"] += trab
        x["pau"] += so_pau
        x["real"] += max(0, trab - tira)
        x["dias"].add(r["data"])
        if r["nome"] not in x["nomes"]:
            x["nomes"].append(r["nome"])
        m = mq["maquina"] if mq else ""
        if m and m not in x["maquinas"]:
            x["maquinas"].append(m)
        x["maquina"], x["operador"] = m or x["maquina"], r["nome"]  # o último registro vale como o atual
    for x in res.values():
        x["dias"] = len(x["dias"])
    return res


def ferr_op(op=None, de=None, ate=None):
    """Ferramentas trocadas (e quebradas) por OP, lidas da ferramentaria. Devolve (dict, achou_banco)."""
    f = abrir_ro("ferramentaria.db", "caminho_ferramentaria.txt")
    if f is None:
        return {}, False
    try:
        sql = ("SELECT lower(trim(op)) k, COALESCE(SUM(qtd),0) t, COALESCE(SUM(CASE WHEN motivo='Quebra' THEN qtd ELSE 0 END),0) q "
               "FROM saidas WHERE 1=1")
        par = []
        if op:
            sql += " AND lower(trim(op))=?"
            par.append(chave(op))
        if de:
            sql += " AND data>=?"
            par.append(de)
        if ate:
            sql += " AND data<=?"
            par.append(ate)
        return {r["k"]: {"trocadas": r["t"], "quebradas": r["q"]} for r in f.execute(sql + " GROUP BY lower(trim(op))", par)}, True
    except sqlite3.Error:
        return {}, False
    finally:
        f.close()


def dados_op(op):
    c = abrir_ro("cronoanalise.db", "caminho_cronoanalise.txt")
    t, ok_c = {}, False
    if c is not None:
        try:
            t, ok_c = tempo_ops(c, op), True
        except sqlite3.Error:
            pass
        finally:
            c.close()
    fe, ok_f = ferr_op(op)
    x, k = t.get(chave(op)), fe.get(chave(op), {})
    return {"op": op, "crono": ok_c, "ferramentaria": ok_f, "achou": bool(x),
            "maquina": x["maquina"] if x else "", "operador": ", ".join(x["nomes"]) if x else "",
            "maquinas": x["maquinas"] if x else [],
            "real_min": round(x["real"] / 60, 1) if x else None, "trab_min": round(x["trab"] / 60, 1) if x else None,
            "pausa_min": round(x["pau"] / 60, 1) if x else None,
            "trocadas": k.get("trocadas", 0), "quebradas": k.get("quebradas", 0)}


@app.get("/api/op_dados")
def api_op_dados():
    op = (request.args.get("op") or "").strip()
    if not op:
        return "Informe a OP.", 400
    return jsonify(dados_op(op))


@app.get("/api/resumo_ops")
def api_resumo_ops():
    c = abrir_ro("cronoanalise.db", "caminho_cronoanalise.txt")
    t = {}
    if c is not None:
        try:
            t = tempo_ops(c)
        except sqlite3.Error:
            pass
        finally:
            c.close()
    fe, _ = ferr_op()
    out = {}
    for k in set(t) | set(fe):
        x, f = t.get(k), fe.get(k, {})
        out[k] = {"op": x["op"] if x else k, "real_min": round(x["real"] / 60, 1) if x else None,
                  "maquina": x["maquina"] if x else "", "operador": ", ".join(x["nomes"]) if x else "",
                  "trocadas": f.get("trocadas", 0), "quebradas": f.get("quebradas", 0)}
    return jsonify(out)


@app.post("/api/img")
def img_envia():
    d = request.get_data()
    if len(d) > 4_000_000:
        return "Foto grande demais.", 400
    if d[:3] != b"\xff\xd8\xff":
        return "Envie uma foto JPEG.", 400
    i = uuid.uuid4().hex[:16]
    with open(os.path.join(IMGS, i + ".jpg"), "wb") as f:
        f.write(d)
    return jsonify(id=i)


@app.get("/api/img/<i>")
def img_le(i):
    if not ID_IMG.fullmatch(i):
        abort(404)
    return send_from_directory(IMGS, i + ".jpg", mimetype="image/jpeg")


def img_apaga(ids):
    for i in ids:
        if ID_IMG.fullmatch(str(i)):
            try:
                os.remove(os.path.join(IMGS, i + ".jpg"))
            except OSError:
                pass


def ids_imgs(d):
    return [x["id"] for x in (d.get("imgs") or []) if isinstance(x, dict) and ID_IMG.fullmatch(str(x.get("id")))]


def limpa_orfas():
    """Apaga fotos enviadas que não ficaram em nenhum relatório (envio cancelado), com mais de 1 dia."""
    with db() as c:
        usadas = {i for r in c.execute("SELECT dados FROM docs WHERE kind='relatorios'") for i in ids_imgs(json.loads(r["dados"]))}
    for n in os.listdir(IMGS):
        p = os.path.join(IMGS, n)
        if n.endswith(".jpg") and n[:-4] not in usadas and time.time() - os.path.getmtime(p) > 86400:
            img_apaga([n[:-4]])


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
    d["id"] = str(d.get("id") or uuid.uuid4().hex[:12])
    if not ID_DOC.fullmatch(d["id"]):  # o id vai para a página (botões): só letras, números, _ e -
        return "Identificador inválido.", 400
    d.setdefault("criado", datetime.now().strftime("%Y-%m-%dT%H:%M"))  # data e hora do PC
    antes = []
    if k == "relatorios":
        d["imgs"] = [{"id": i, "leg": str(x.get("leg") or "")[:200]} for x in (d.get("imgs") or [])[:12]
                     if isinstance(x, dict) and ID_IMG.fullmatch(str(i := x.get("id")))]
    with db() as c:
        if k == "relatorios":
            r = c.execute("SELECT dados FROM docs WHERE kind=? AND id=?", (k, d["id"])).fetchone()
            antes = ids_imgs(json.loads(r["dados"])) if r else []
        c.execute("INSERT OR REPLACE INTO docs VALUES(?,?,?,?)", (k, d["id"], json.dumps(d, ensure_ascii=False), time.time()))
    img_apaga([i for i in antes if i not in ids_imgs(d)])
    return jsonify(d)


@app.delete("/api/<k>/<i>")
def apaga(k, i):
    if k not in KINDS:
        abort(404)
    with db() as c:
        r = c.execute("SELECT dados FROM docs WHERE kind=? AND id=?", (k, i)).fetchone()
        c.execute("DELETE FROM docs WHERE kind=? AND id=?", (k, i))
    if r and k == "relatorios":
        img_apaga(ids_imgs(json.loads(r["dados"])))
    return jsonify(ok=True)


# ---------------------------------------------------------------- PDF com todos os dados
def fmin(m):
    if m is None:
        return "-"
    t = int(round(abs(m)))
    return ("-" if m < 0 else "") + f"{t // 60}h{t % 60:02d}"


def fdata(d):
    return "/".join(str(d)[:10].split("-")[::-1]) if d else "-"


def num(v):
    try:
        return float(str(v).replace(",", ".")) if str(v).strip() != "" else None
    except (ValueError, TypeError):
        return None


def metricas(r):
    pl = re_ = pp = pr = 0.0
    for p, q in zip(r.get("p", []), r.get("r", [])):
        p, q = num(p), num(q)
        pl += p or 0
        re_ += q or 0
        if p is not None and q is not None:
            pp += p
            pr += q
    return pl, re_, (pr - pp) / pp * 100 if pp > 0 else None


def gerar_pdf(op="", de="", ate=""):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    VERM, CLARO = colors.HexColor("#800812"), colors.HexColor("#e6e9ec")
    st = {"n": ParagraphStyle("n", fontName="Helvetica", fontSize=8, leading=10),
          "b": ParagraphStyle("b", fontName="Helvetica-Bold", fontSize=8, leading=10),
          "h": ParagraphStyle("h", fontName="Helvetica-Bold", fontSize=8, leading=10, textColor=colors.white),
          "t": ParagraphStyle("t", fontName="Helvetica-Bold", fontSize=18, leading=22, textColor=VERM),
          "h1": ParagraphStyle("h1", fontName="Helvetica-Bold", fontSize=13, leading=16, textColor=VERM, spaceBefore=10, spaceAfter=4),
          "h2": ParagraphStyle("h2", fontName="Helvetica-Bold", fontSize=10, leading=13, spaceBefore=8, spaceAfter=3),
          "m": ParagraphStyle("m", fontName="Helvetica-Oblique", fontSize=8, leading=10, textColor=colors.HexColor("#5b6672"))}
    P = lambda t, e="n": Paragraph(xe(str(t if t is not None else "")), st[e])

    def tabela(cab, linhas, larg=None):
        dados = [[P(h, "h") for h in cab]] + [[P(x) for x in l] for l in linhas]
        t = Table(dados, colWidths=larg, repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), VERM), ("GRID", (0, 0), (-1, -1), .4, colors.HexColor("#c3cad1")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f7f8f9")]),
                               ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
        return t

    def fotos_pdf(imgs, largura):
        from reportlab.lib.utils import ImageReader
        cel = []
        for x in imgs or []:
            p = os.path.join(IMGS, str(x.get("id")) + ".jpg")
            if not (ID_IMG.fullmatch(str(x.get("id"))) and os.path.exists(p)):
                continue
            try:
                w, h = ImageReader(p).getSize()
            except Exception:
                continue
            k = min(80 * mm / w, 58 * mm / h)
            cel.append([Image(p, width=w * k, height=h * k), P(x.get("leg") or "")])
        if not cel:
            return None
        linhas = [cel[i:i + 3] for i in range(0, len(cel), 3)]
        dados = []
        for l in linhas:
            dados.append([c[0] for c in l] + [""] * (3 - len(l)))
            dados.append([c[1] for c in l] + [""] * (3 - len(l)))
        t = Table(dados, colWidths=[largura / 3] * 3)
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 1), (-1, -1), 8)]))
        return t

    def no_filtro(data, o):
        return (not de or (data or "") >= de) and (not ate or (data or "")[:10] <= ate) and (not op or chave(o) == chave(op))

    with db() as c:
        rels = [json.loads(r["dados"]) for r in c.execute("SELECT dados FROM docs WHERE kind='relatorios'")]
        cals = [json.loads(r["dados"]) for r in c.execute("SELECT dados FROM docs WHERE kind='calculos'")]
    rels = sorted([r for r in rels if no_filtro(r.get("data"), r.get("op"))], key=lambda r: (r.get("data") or "", r.get("op") or ""))
    cals = sorted([x for x in cals if no_filtro((x.get("criado") or "")[:10], x.get("op"))], key=lambda x: x.get("criado") or "")

    cc = abrir_ro("cronoanalise.db", "caminho_cronoanalise.txt")
    ff = abrir_ro("ferramentaria.db", "caminho_ferramentaria.txt")
    tops, turnos, pausas, ops_l, maqs, saidas, avisos = {}, [], [], [], [], [], []
    if cc is None:
        avisos.append("Banco da cronoanálise não encontrado: as seções da cronoanálise ficaram de fora.")
    else:
        try:
            tops = tempo_ops(cc, op or None, de or None, ate or None)
            q, par = "SELECT * FROM turnos WHERE 1=1", []
            if de:
                q += " AND data>=?"; par.append(de)
            if ate:
                q += " AND data<=?"; par.append(ate)
            if op:
                q += " AND id IN (SELECT turno_id FROM ops WHERE lower(trim(op))=?)"; par.append(chave(op))
            turnos = [dict(r) for r in cc.execute(q + " ORDER BY data, entrada", par)]
            ids = [t["id"] for t in turnos]
            nm = {t["id"]: t for t in turnos}
            marc = ",".join("?" * len(ids))
            if ids:
                pausas = [dict(r) for r in cc.execute(f"SELECT * FROM pausas WHERE turno_id IN ({marc}) ORDER BY turno_id, inicio", ids)]
                ops_l = [dict(r) for r in cc.execute(f"SELECT * FROM ops WHERE turno_id IN ({marc}) ORDER BY turno_id, inicio", ids)]
                maqs = [dict(r) for r in cc.execute(f"SELECT * FROM maquinas WHERE turno_id IN ({marc}) ORDER BY turno_id, inicio", ids)]
        except sqlite3.Error as e:
            avisos.append(f"Erro ao ler a cronoanálise: {e}")
            nm = {}
        finally:
            cc.close()
    if ff is None:
        avisos.append("Banco da ferramentaria não encontrado: a seção da ferramentaria ficou de fora.")
    else:
        try:
            q, par = "SELECT * FROM saidas WHERE 1=1", []
            if de:
                q += " AND data>=?"; par.append(de)
            if ate:
                q += " AND data<=?"; par.append(ate)
            if op:
                q += " AND lower(trim(op))=?"; par.append(chave(op))
            saidas = [dict(r) for r in ff.execute(q + " ORDER BY data, hora", par)]
        except sqlite3.Error as e:
            avisos.append(f"Erro ao ler a ferramentaria: {e}")
        finally:
            ff.close()
    fe, _ = ferr_op(op or None, de or None, ate or None)

    est = {}
    ult = {}
    for x in cals:
        ult[(chave(x.get("op")), x.get("t"))] = x
    for (k, _), x in ult.items():
        est[k] = est.get(k, 0) + (x.get("est") or 0)

    W = landscape(A4)[0] - 30 * mm
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=15 * mm, rightMargin=15 * mm, topMargin=14 * mm,
                            bottomMargin=14 * mm, title="Thermic - Relatório geral", author="Thermic")

    def rodape(cv, d):
        cv.saveState()
        cv.setFont("Helvetica", 8)
        cv.setFillColor(colors.HexColor("#5b6672"))
        cv.drawString(15 * mm, 8 * mm, "Thermic - Relatório geral de atividades")
        cv.drawRightString(landscape(A4)[0] - 15 * mm, 8 * mm, f"Página {d.page}")
        cv.restoreState()

    E = []
    logo = os.path.join(PASTA, "LogoThermic.png")
    if os.path.exists(logo):
        try:
            E.append(Image(logo, width=40 * mm, height=40 * mm * 0.3, kind="proportional"))
        except Exception:
            pass
    filtro = [f"OP: {op}" if op else "Todas as OPs", f"De: {fdata(de)}" if de else "", f"Até: {fdata(ate)}" if ate else ""]
    E += [P("Relatório geral de atividades", "t"),
          P(" | ".join(x for x in filtro if x) + f" | Gerado em {datetime.now().strftime('%d/%m/%Y %H:%M')}", "m")]
    for a in avisos:
        E.append(P("ATENÇÃO: " + a, "b"))

    # 1. resumo por OP
    E.append(P("1. Resumo por OP", "h1"))
    pad = {}
    for r in rels:
        pl, re_, dev = metricas(r)
        x = pad.setdefault(chave(r.get("op")), {"op": r.get("op"), "pl": 0, "re": 0, "n": 0, "q": 0})
        x["pl"] += pl; x["re"] += re_; x["n"] += 1; x["q"] += num(r.get("quebra")) or 0
    todas = sorted(set(pad) | set(tops) | set(est) | set(fe))
    lin = []
    for k in todas:
        a, b, f = pad.get(k), tops.get(k), fe.get(k, {})
        nome = (a or {}).get("op") or (b or {}).get("op") or k
        lin.append([nome, b["maquina"] if b else "-", ", ".join(b["nomes"]) if b else "-",
                    fmin(b["real"] / 60) if b else "-", fmin(a["pl"]) if a else "-", fmin(a["re"]) if a else "-",
                    fmin(est[k]) if k in est else "-", f.get("trocadas", 0), f.get("quebradas", 0)])
    E.append(tabela(["OP", "Máquina", "Operadores", "Tempo real atual", "Padrão (relatórios)", "Real (relatórios)", "Estimado (cálculos)",
                     "Ferr. trocadas", "Ferr. quebradas"], lin or [["Sem dados no filtro."] + [""] * 8],
                    [W * x for x in (.1, .14, .2, .1, .1, .1, .1, .08, .08)]))
    E.append(P("Tempo real atual = tempo trabalhado na OP (soma dos operadores) menos almoço e pausas registradas na cronoanálise.", "m"))

    # 2. relatórios
    E.append(P("2. Relatórios de atividade", "h1"))
    if not rels:
        E.append(P("Nenhum relatório no filtro."))
    for r in rels:
        pl, re_, dev = metricas(r)
        cab = (f"{fdata(r.get('data'))} | OP {r.get('op') or '-'} | {r.get('cliente') or '-'} | Peça: {r.get('peca') or '-'} | "
               f"Produto: {r.get('produto') or '-'}")
        sub = (f"Máquina: {r.get('maquina') or '-'} | Operador: {r.get('operador') or '-'} | Ferramentas trocadas: {r.get('trocadas', 0)} | "
               f"quebradas: {r.get('quebra') or 0} | Tempo real atual: {fmin(num(r.get('atual')))}")
        al = [[n, fmin(num(p)), fmin(num(q))] for n, p, q in zip(r.get("n", []), r.get("p", []), r.get("r", []))]
        resumo = f"Padrão {fmin(pl)}   Real {fmin(re_)}   Desvio " + ("-" if dev is None else f"{dev:+.0f}%")
        E.append(KeepTogether([P(cab, "h2"), P(sub), Spacer(1, 3), tabela(["Atividade", "Padrão", "Real"], al or [["-", "", ""]],
                [W * .5, W * .15, W * .15]), P(resumo, "b")] + ([P("Obs.: " + r["obs"])] if r.get("obs") else [])))
        fotos = fotos_pdf(r.get("imgs"), W)
        if fotos:
            E += [P("Fotos / provas do tempo real:", "b"), fotos]

    # 3. cálculos
    E.append(P("3. Cálculos de tempo estimado", "h1"))
    lin = [[(x.get("criado") or "")[:16].replace("T", " "), x.get("op"), "Friso" if x.get("t") == "f" else "Ø Externo", fmin(x.get("est")),
            " | ".join(f"{a}: {b}" for a, b in x.get("rows", []))] for x in cals]
    E.append(tabela(["Data", "OP", "Tipo", "Estimativa", "Resultado"], lin or [["Nenhum cálculo no filtro.", "", "", "", ""]],
                    [W * x for x in (.1, .08, .08, .08, .66)]))

    # 4. cronoanálise
    E.append(PageBreak())
    E.append(P("4. Cronoanálise", "h1"))
    h = lambda x: x or "-"
    E.append(P("4.1 Entradas e saídas", "h2"))
    E.append(tabela(["Data", "Operador", "Processo", "Entrada", "Saída almoço", "Volta almoço", "Saída final"],
                    [[fdata(t["data"]), t["nome"], t["processo"], h(t["entrada"]), h(t["saida_almoco"]), h(t["volta_almoco"]), h(t["saida_final"])]
                     for t in turnos] or [["Sem dados no filtro."] + [""] * 6]))
    E.append(P("4.2 Pausas", "h2"))
    E.append(tabela(["Data", "Operador", "OS", "Início", "Fim", "Motivo"],
                    [[fdata(nm[p["turno_id"]]["data"]), nm[p["turno_id"]]["nome"], h(p["os"]), h(p["inicio"]), h(p["fim"]), h(p["motivo"])]
                     for p in pausas] or [["Sem dados no filtro."] + [""] * 5]))
    E.append(P("4.3 OPs trabalhadas", "h2"))
    E.append(tabela(["Data", "Operador", "OP", "Início", "Fim"],
                    [[fdata(nm[o["turno_id"]]["data"]), nm[o["turno_id"]]["nome"], h(o["op"]), h(o["inicio"]), h(o["fim"])]
                     for o in ops_l] or [["Sem dados no filtro."] + [""] * 4]))
    E.append(P("4.4 Máquinas", "h2"))
    E.append(tabela(["Data", "Operador", "Máquina", "Início", "Fim"],
                    [[fdata(nm[m["turno_id"]]["data"]), nm[m["turno_id"]]["nome"], h(m["maquina"]), h(m["inicio"]), h(m["fim"])]
                     for m in maqs] or [["Sem dados no filtro."] + [""] * 4]))

    # 5. ferramentaria
    E.append(P("5. Ferramentaria", "h1"))
    E.append(tabela(["Data", "Hora", "Colaborador", "OP", "Recurso", "Ferramenta", "Qtd.", "Motivo"],
                    [[fdata(x["data"]), h(x["hora"]), h(x["colaborador"]), h(x["op"]), h(x["recurso"]), h(x["ferramenta"]), x["qtd"],
                      (x["motivo"] or "-") + (f" ({x['motivo_outro']})" if x.get("motivo_outro") else "")] for x in saidas]
                    or [["Sem dados no filtro."] + [""] * 7]))
    doc.build(E, onFirstPage=rodape, onLaterPages=rodape)
    buf.seek(0)
    return buf


@app.get("/pdf")
def pdf():
    de, ate, op = [(request.args.get(k) or "").strip() for k in ("de", "ate", "op")]
    AUD.registrar("Gerou o PDF geral", f"OP: {op or 'todas'} | de {de or '-'} até {ate or '-'}", usuario=atual())
    try:
        import reportlab.lib.colors  # noqa: F401
        import PIL  # noqa: F401
    except ImportError as e:
        falta = "pillow" if "PIL" in str(e) else "reportlab"
        return (f"Falta instalar o {falta} neste PC. Abra o Prompt de Comando (cmd) e rode:  pip install {falta}  "
                "- depois feche e abra o sistema de novo."), 503
    return send_file(gerar_pdf(op, de, ate), mimetype="application/pdf", download_name=f"Thermic_Relatorio_{date.today().isoformat()}.pdf")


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
    limpa_orfas()
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    print(f"\nNeste PC: http://127.0.0.1:{PORTA}\nOutros aparelhos (mesma rede): http://{ip_local()}:{PORTA}\n")
    print(f"Pasta dos arquivos: {PASTA}")
    for f in ("index.html", "auth.py", "pecas_iniciais.json", "LogoThermic.png", "LogoThermic.ico"):
        if not os.path.exists(os.path.join(PASTA, f)):
            print(f"ATENCAO: {f} nao foi encontrado nessa pasta")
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
