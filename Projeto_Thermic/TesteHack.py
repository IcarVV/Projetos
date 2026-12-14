import argparse
import json
import os
import random
import re
import secrets
import statistics
import time
import unicodedata
import urllib.error
import urllib.request
from collections import Counter, defaultdict

PAUSA_BLOQUEIO = 61  # segundos: um pouco mais que o bloqueio de 60s do sistema
JANELA_BLOQUEIO = 4   # tentativas por janela (o sistema bloqueia na 5ª)

# palavras de código e termos comuns que NÃO servem como base de senha
RUIDO = {
    # HTML / CSS / JS
    "div", "span", "input", "button", "label", "form", "href", "html", "head", "body",
    "meta", "link", "title", "script", "style", "class", "value", "type", "const", "let",
    "var", "function", "return", "document", "window", "query", "selector", "innerhtml",
    "textcontent", "addeventlistener", "fetch", "async", "await", "json", "stringify",
    "parse", "true", "false", "null", "undefined", "width", "height", "color", "background",
    "border", "margin", "padding", "font", "flex", "grid", "none", "block", "auto", "center",
    "left", "right", "name", "charset", "viewport", "scale", "device", "initial", "rel",
    "icon", "svg", "path", "stroke", "fill", "http", "https", "api", "post", "get", "data",
    "content", "placeholder", "autocomplete", "onclick", "onsubmit", "forms",
    "render", "esc", "map", "join", "filter", "split", "slice", "push", "load", "event",
    "target", "element", "append", "remove", "create", "update", "delete", "status", "error",
    "then", "catch", "headers", "method", "response", "result", "list", "item", "row",
    "col", "table", "tbody", "thead", "option", "select", "checked", "disabled", "hidden",
    # Python / SQL (caso scaneie o código-fonte com --tudo)
    "def", "import", "from", "return", "self", "none", "true", "false", "and", "not", "for",
    "else", "elif", "while", "with", "class", "lambda", "try", "except", "finally", "pass",
    "yield", "global", "print", "open", "range", "len", "str", "int", "dict", "set", "list",
    "execute", "fetchone", "fetchall", "commit", "cursor", "connect", "select", "insert",
    "where", "order", "group", "values", "integer", "primary", "text", "app", "request",
    "flask", "route", "jsonify", "session", "sqlite", "secret", "config",
    # português comum / rótulos genéricos
    "para", "com", "sem", "por", "que", "não", "nao", "the", "você", "voce", "uma",
    "dos", "das", "aqui", "este", "esta", "esse", "essa", "pelo", "pela", "entrar", "voltar",
    "sistema", "sistemas", "senha", "login", "usuario", "usuarios", "nome", "todos", "data",
    "hora", "novo", "nova", "salvar", "buscar", "cancelar", "fechar", "abrir",
}

# senhas fracas que a política já recusa (ficam de fora da geração, mas avisamos se existirem)
COMUNS = {
    "12345678", "123456789", "1234567890", "senha123", "senha1234", "password1", "abc12345",
    "qwerty123", "thermic123", "thermic1234", "thermic2026", "senha@123", "mudar123",
    "admin123", "admin1234", "abcd1234", "a1234567", "q1w2e3r4",
}
SUFIXOS = ["", "1", "12", "123", "1234", "01", "00", "2024", "2025", "2026", "2027",
           "!", "@", "#", "123!", "@123", "2026!", "01!"]
LEET = {"a": "@", "e": "3", "i": "1", "o": "0", "s": "$"}
LEET_REV = {v: k for k, v in LEET.items()}
EXTENSOES_NAVEGADOR = {".html", ".htm", ".js", ".css"}  # o que o navegador recebe (padrão)
EXTENSOES_FONTE = {".py", ".json", ".txt", ".md", ".bat"}  # só com --tudo
IGNORAR_PASTAS = {"backup", "imagens", "__pycache__", "build", "dist", ".git", "node_modules"}


# --------------------------------------------------------------- utilidades
def sem_acento(s):
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def esperar(segundos, motivo):
    print(f"\nAguardando {segundos}s ({motivo})...")
    restante = segundos
    while restante > 0:
        passo = min(5, restante)
        print(f"  faltam {restante}s   ", end="\r")
        time.sleep(passo)
        restante -= passo
    print(" " * 32, end="\r")


# --------------------------------------------------------------- 1) coletor de vocabulário
def _palavras(texto):
    for bruto in re.findall(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'-]{2,}", texto):
        palavra = sem_acento(bruto).lower().replace("'", "").replace("-", "")
        if 3 <= len(palavra) <= 18 and palavra not in RUIDO and not palavra.isdigit():
            yield palavra


def coletar_tokens(caminhos, incluir_fonte=False):
    """Lê os arquivos do projeto e devolve as palavras mais frequentes, já sem
    acento e minúsculas, ignorando termos de código e palavras comuns.

    Nas páginas, o que mais pesa é o TEXTO VISÍVEL (o que o usuário lê na tela:
    "Cronoanálise", "Operador", "Pausas"...), que é o vocabulário de onde as pessoas
    tiram senha. Os blocos <script> e <style> são descartados, para não entrar
    nome de variável. incluir_fonte=True acrescenta o código-fonte (.py) com peso 1."""
    extensoes = set(EXTENSOES_NAVEGADOR) | (EXTENSOES_FONTE if incluir_fonte else set())
    arquivos = []
    for c in caminhos:
        if os.path.isfile(c):
            arquivos.append(c)
        elif os.path.isdir(c):
            for raiz, pastas, nomes in os.walk(c):
                pastas[:] = [p for p in pastas if p.lower() not in IGNORAR_PASTAS]
                for n in nomes:
                    if os.path.splitext(n)[1].lower() in extensoes:
                        arquivos.append(os.path.join(raiz, n))

    cont = Counter()
    for a in arquivos:
        try:
            texto = open(a, encoding="utf-8", errors="ignore").read()
        except OSError:
            continue
        ext = os.path.splitext(a)[1].lower()
        if ext in (".html", ".htm"):
            sem_codigo = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", texto, flags=re.S | re.I)
            visivel = re.sub(r"<[^>]+>", " ", sem_codigo)                       # só o texto na tela
            rotulos = " ".join(re.findall(r'(?:placeholder|title|value|alt)="([^"]*)"', texto))
            for pal in _palavras(visivel):
                cont[pal] += 3                                                  # texto visível pesa mais
            for pal in _palavras(rotulos):
                cont[pal] += 2                                                  # rótulos de campos
        else:
            for pal in _palavras(texto):
                cont[pal] += 1
    for base in ("thermic", "cronoanalise", "crono", "ferramentaria", "relatorio"):
        cont[base] += 4                                                         # termos do domínio
    return [p for p, _ in cont.most_common(120)], cont


# --------------------------------------------------------------- 2) modelo de Markov (inventa palavras novas)
class ModeloMarkov:
    """Aprende, caractere a caractere, como são as palavras do projeto e gera
    palavras novas parecidas. É o que permite inventar bases que não estão
    literalmente no código, mas 'soam' como o vocabulário dele."""

    def __init__(self, ordem=2):
        self.ordem = ordem
        self.trans = defaultdict(Counter)

    def treinar(self, palavras):
        for p in palavras:
            s = "^" * self.ordem + p + "$"
            for i in range(len(s) - self.ordem):
                self.trans[s[i:i + self.ordem]][s[i + self.ordem]] += 1

    def gerar(self, maxlen=12):
        if not self.trans:
            return ""
        estado, saida = "^" * self.ordem, []
        for _ in range(maxlen):
            seguintes = self.trans.get(estado)
            if not seguintes:
                break
            prox = random.choices(list(seguintes), weights=list(seguintes.values()))[0]
            if prox == "$":
                break
            saida.append(prox)
            estado = (estado + prox)[-self.ordem:]
        return "".join(saida)


# --------------------------------------------------------------- 3) política do próprio sistema
def passa_na_politica(s, login="", nomes=()):
    """Devolve True se a senha SERIA aceita pelo cadastro (mesma regra do app.py).
    Só geramos candidatas que passam aqui: uma senha real teve de passar também."""
    if not 8 <= len(s) <= 128:
        return False
    if not any(c.isalpha() for c in s) or not any(c.isdigit() for c in s):
        return False
    b = s.lower()
    if len(set(b)) < 4 or b in COMUNS or b in ("thermic", "senha", "password"):
        return False
    if login and len(login) >= 3 and login.lower() in b:
        return False
    for parte in nomes:
        if len(parte) >= 4 and parte in b:
            return False
    return True


# --------------------------------------------------------------- 4) ler o padrão de uma senha digitada
def extrair_padrao(senha):
    """Olha a FORMA de uma senha digitada por você (não o conteúdo) e devolve
    o padrão: maiúscula inicial? tudo maiúsculo? que troca leet (a->@ etc.) usa
    DENTRO da palavra? qual o sufixo (o que vem depois da parte "palavra")?
    Esse padrão é reaplicado sobre o vocabulário do projeto, não sobre a senha.

    Um símbolo tipo "@" só conta como leet se vier com letra pela frente (faz
    parte da palavra, ex. "P@lavra"). Se vier colado a números no final
    (ex. "Pausa@2026"), é só um separador antes do sufixo, não uma troca leet -
    senão a IA confundiria as duas coisas e geraria candidatas erradas."""
    i, n = 0, len(senha)
    partes, leet_usado = [], set()
    while i < n:
        ch = senha[i]
        if ch.isalpha():
            partes.append(ch)
            i += 1
            continue
        if ch in LEET_REV and any(c.isalpha() for c in senha[i + 1:i + 4]):
            leet_usado.add(ch)
            partes.append(ch)
            i += 1
            continue
        break
    corpo = "".join(partes)
    sufixo = senha[i:]
    letras = "".join(c for c in corpo if c.isalpha())
    return {
        "maiuscula_inicial": bool(letras) and letras[0].isupper() and not letras.isupper(),
        "tudo_maiusculo": bool(letras) and letras.isupper() and len(letras) > 1,
        "sufixo": sufixo,
        "leet": leet_usado,
    }


def descrever_padrao(padrao):
    partes = []
    if padrao["tudo_maiusculo"]:
        partes.append("TUDO MAIÚSCULO")
    elif padrao["maiuscula_inicial"]:
        partes.append("Inicial maiúscula")
    if padrao["leet"]:
        partes.append("leet " + ",".join(f"{LEET_REV[c]}->{c}" for c in sorted(padrao["leet"])))
    if padrao["sufixo"]:
        partes.append(f"sufixo '{padrao['sufixo']}'")
    return ", ".join(partes) if partes else "sem padrão claro (palavra pura)"


# --------------------------------------------------------------- 5) a "IA": gera, evolui e segue pistas
class GeradorIA:
    def __init__(self, tokens, frequencias, login=""):
        self.freq = frequencias
        self.login = login
        self.markov = ModeloMarkov(ordem=2)
        self.markov.treinar(tokens[:80])
        # base = palavras do projeto + algumas inventadas pelo Markov (lista, não set: ordem estável)
        inventadas = [self.markov.gerar() for _ in range(40)]
        self.base = [t for t in tokens if 3 <= len(t) <= 14]
        self.base += [w for w in dict.fromkeys(inventadas) if 4 <= len(w) <= 14]

    # --- operadores que transformam uma palavra em uma senha-candidata ---
    def _aplicar_leet(self, p, grau):
        if grau == 0:
            return p
        if grau == 1:  # troca só a primeira vogal que der
            for a, b in LEET.items():
                if a in p:
                    return p.replace(a, b, 1)
            return p
        return "".join(LEET.get(c, c) for c in p)  # grau 2: troca tudo

    def _variar(self, palavra):
        """Gera algumas senhas a partir de uma palavra (maiúscula, leet, sufixo)."""
        formas = {palavra, palavra.capitalize(), palavra.upper()}
        saida = set()
        for forma in formas:
            for grau in (0, 1, 2):
                leet = self._aplicar_leet(forma, grau)
                for suf in SUFIXOS:
                    saida.add(leet + suf)
        return saida

    def _cruzar(self, a, b):
        """Junta duas palavras (ex.: 'crono' + 'ferr' -> 'Cronoferr26')."""
        return {(a + b).capitalize() + random.choice(SUFIXOS),
                a.capitalize() + b.capitalize() + random.choice(["", "123", "2026"])}

    def gerar_com_padrao(self, padrao, excluidas, limite=20):
        """Reaplica o PADRÃO de uma senha que você digitou sobre o vocabulário do
        projeto. Não usa o conteúdo do que você digitou, só a forma dele."""
        saida = []
        for palavra in self.base:
            if len(saida) >= limite:
                break
            forma = palavra
            if padrao["tudo_maiusculo"]:
                forma = forma.upper()
            elif padrao["maiuscula_inicial"]:
                forma = forma.capitalize()
            for alvo in padrao["leet"]:
                orig = LEET_REV.get(alvo)
                if orig and orig in forma.lower():
                    pos = forma.lower().index(orig)
                    forma = forma[:pos] + alvo + forma[pos + 1:]
                    break
            cand = forma + padrao["sufixo"]
            if cand not in excluidas and passa_na_politica(cand, self.login):
                saida.append(cand)
        return saida

    def pontuar(self, senha):
        """Quão provável essa senha é para um humano. Quanto maior, mais cedo testar."""
        if not passa_na_politica(senha, self.login):
            return -1
        s = 0
        if 8 <= len(senha) <= 12:
            s += 3
        elif len(senha) <= 14:
            s += 1
        corpo = sem_acento(senha).lower()
        for tok, f in self.freq.items():
            if tok in corpo and len(tok) >= 4:
                s += 2 + min(f, 4)  # contém palavra do projeto (mais pontos se frequente)
                break
        if senha[:1].isupper():
            s += 1                                   # começa com maiúscula (padrão comum)
        if re.search(r"(19|20)\d\d$", senha):
            s += 2                                   # termina com ano
        elif re.search(r"\d{1,4}$", senha):
            s += 1                                   # termina com números
        if senha[-1] in "!@#":
            s += 1                                   # termina com símbolo
        if any(c in "@3105$" for c in senha):
            s += 1                                   # tem leet
        return s

    def evoluir(self, geracoes=6, elite=40, maximo=80):
        """Começa com candidatas das palavras-base e, a cada geração, mistura e
        modifica as melhores. Devolve a lista final, diversificada por palavra-raiz,
        só com senhas que passariam na política."""
        populacao = set()
        for p in self.base[:60]:
            populacao |= self._variar(p)
        vistas = {}

        for _ in range(max(1, geracoes)):
            for cand in populacao:
                sc = self.pontuar(cand)
                if sc > 0:
                    vistas[cand] = max(vistas.get(cand, -1), sc)
            melhores = sorted(vistas, key=lambda s: (vistas[s], s), reverse=True)[:elite]
            nova = set()
            for cand in melhores:
                raiz = re.sub(r"[^A-Za-z]", "", cand).lower() or cand
                nova |= self._variar(raiz)
            for _ in range(20):
                if len(melhores) >= 2:
                    a, b = random.sample(melhores, 2)
                    ra = re.sub(r"[^A-Za-z]", "", a).lower()[:6] or a
                    rb = re.sub(r"[^A-Za-z]", "", b).lower()[:6] or b
                    if ra and rb:
                        nova |= self._cruzar(ra, rb)
            for _ in range(15):
                nova |= self._variar(self.markov.gerar())
            populacao = nova

        for cand in populacao:
            sc = self.pontuar(cand)
            if sc > 0:
                vistas[cand] = max(vistas.get(cand, -1), sc)
        ordenadas = sorted(vistas, key=lambda s: (vistas[s], s), reverse=True)
        return self._diversificar(ordenadas)[:maximo]

    @staticmethod
    def _diversificar(ordenadas):
        """Intercala por palavra-raiz: assim o topo da lista traz uma senha de cada
        palavra (variedade) antes de repetir a mesma palavra com outro ano/símbolo."""
        pos = {s: i for i, s in enumerate(ordenadas)}
        grupos = defaultdict(list)
        for s in ordenadas:
            grupos[re.sub(r"[^A-Za-zÀ-ÿ]", "", s).lower()].append(s)
        ordem = sorted(grupos, key=lambda r: pos[grupos[r][0]])
        saida, i = [], 0
        while len(saida) < len(ordenadas):
            avancou = False
            for r in ordem:
                if i < len(grupos[r]):
                    saida.append(grupos[r][i])
                    avancou = True
            if not avancou:
                break
            i += 1
        return saida


# --------------------------------------------------------------- HTTP
def tentar_login(url, login, senha, timeout=5):
    dados = json.dumps({"login": login, "senha": senha}).encode("utf-8")
    req = urllib.request.Request(url.rstrip("/") + "/api/login", data=dados,
                                 headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, time.perf_counter() - t0
    except urllib.error.HTTPError as e:
        e.read()
        return e.code, time.perf_counter() - t0
    except urllib.error.URLError as e:
        print(f"  ERRO ao conectar: {e.reason}")
        return None, time.perf_counter() - t0


# --------------------------------------------------------------- testes 1 e 2
def teste_bloqueio(url, login):
    print("\n== 1) Bloqueio por tentativas ==")
    print("Enviando 6 tentativas com senha errada (deve bloquear na 6ª)...")
    bloqueou = None
    for i in range(1, 7):
        status, dt = tentar_login(url, login, f"errada-{secrets.token_hex(3)}")
        marca = "  <- BLOQUEOU (429)" if status == 429 else ""
        print(f"  tentativa {i}: status {status} ({dt * 1000:.0f} ms){marca}")
        if status == 429 and bloqueou is None:
            bloqueou = i
    if bloqueou == 6:
        print("RESULTADO: OK. Bloqueou na 6ª, como esperado.")
    elif bloqueou:
        print(f"RESULTADO: ATENÇÃO. Bloqueou na {bloqueou}ª, não na 6ª.")
    else:
        print("RESULTADO: FALHA. Não bloqueou após 6 erros seguidos.")
    return bloqueou is not None


def teste_enumeracao(url, login_valido, repeticoes=6):
    print("\n== 2) Enumeração de login pelo tempo de resposta ==")
    print(f"Comparando '{login_valido}' (existe) com logins inventados, {repeticoes}x cada...")
    existe, inexiste = [], []
    for _ in range(repeticoes):
        _, dt = tentar_login(url, login_valido, "x"); existe.append(dt)
        _, dt = tentar_login(url, "zz" + secrets.token_hex(4), "x"); inexiste.append(dt)
    m1, m2 = statistics.mean(existe) * 1000, statistics.mean(inexiste) * 1000
    print(f"  login existente: {m1:.1f} ms | login inventado: {m2:.1f} ms | diferença: {m1 - m2:+.1f} ms")
    if m1 - m2 > 15:
        print("RESULTADO: ATENÇÃO. O login existente responde visivelmente mais devagar:")
        print("           dá para descobrir quais logins existem só pelo tempo, sem a senha.")
    else:
        print("RESULTADO: OK. Sem diferença de tempo relevante.")
    return m1 - m2


# --------------------------------------------------------------- teste 3: senhas, com pausas manuais
def _tentar_respeitando_bloqueio(url, login, senha, estado):
    """Testa uma senha. Pausa ANTES de mandar, se a janela já está no limite, e
    se mesmo assim vier 429 (o sistema bloqueou antes do esperado), aguarda e
    tenta de novo. Isso garante que uma candidata NUNCA é descartada como
    'errada' só porque pegou bloqueio - senão a senha certa pode ser perdida
    por um falso negativo, que é justamente o que não pode acontecer aqui.
    Cada pausa (esperada ou de surpresa) soma 1 em estado['bloqueios']."""
    if estado["na_janela"] >= JANELA_BLOQUEIO:
        esperar(PAUSA_BLOQUEIO, "evitar o bloqueio antes do próximo grupo")
        estado["na_janela"] = 0
        estado["bloqueios"] += 1
    status, dt = tentar_login(url, login, senha)
    if status == 429:
        print(f"  '{senha}': bloqueado de surpresa (429) - aguardando e tentando de novo, "
              f"sem contar isso como resposta...")
        esperar(PAUSA_BLOQUEIO, "o sistema bloqueou antes do esperado")
        estado["na_janela"] = 0
        estado["bloqueios"] += 1
        status, dt = tentar_login(url, login, senha)
    estado["na_janela"] += 1
    return status, dt


def teste_senhas(url, login, gerador, candidatas, bloqueios_cada=2, manual=True, max_total=80):
    """Testa as candidatas, respeitando o bloqueio do sistema. O script roda
    automático e, a cada `bloqueios_cada` BLOQUEIOS (não tentativas - o próprio
    ritmo de 1-minuto-por-bloqueio do sistema), PARA e pede uma tentativa sua.
    Isso aproveita a pausa que o sistema já ia forçar, sem custar tempo extra.
    O que você digitar: (1) é testado também; (2) tem o PADRÃO extraído e
    reaplicado sobre o vocabulário do projeto - a IA "aprimora" as próximas
    candidatas seguindo a lógica do que você digitou, em vez de força bruta."""
    print(f"\n== 3) Senhas fracas contra o login '{login}' ==")
    modo = (f"a cada {bloqueios_cada}º bloqueio, você pode digitar uma sugestão de senha"
            if manual else "sem pausas manuais")
    print(f"{len(candidatas)} candidata(s) da IA para começar ({modo}).")

    fila = list(dict.fromkeys(candidatas))  # sem duplicatas, mantendo a ordem
    testadas = set()
    achou = None
    estado = {"na_janela": 0, "bloqueios": 0}
    bloqueios_perguntados = 0   # até qual múltiplo de bloqueios_cada já perguntamos
    total = 0

    while fila and achou is None and total < max_total:
        senha = fila.pop(0)
        if senha in testadas:
            continue
        testadas.add(senha)
        status, _ = _tentar_respeitando_bloqueio(url, login, senha, estado)
        total += 1
        print(f"  '{senha}': status {status}" + ("  <- FUNCIONOU" if status == 200 else ""))
        if status == 200:
            achou = senha
            break

        proximo_marco = (bloqueios_perguntados + 1) * bloqueios_cada
        if manual and estado["bloqueios"] >= proximo_marco:
            bloqueios_perguntados += 1
            print(f"\n[{estado['bloqueios']}º bloqueio alcançado]")
            try:
                palpite = input(
                    ">> Sua vez: digite uma sugestão de senha (ou Enter para pular): ").strip()
            except EOFError:
                palpite = ""
            if palpite and palpite not in testadas:
                testadas.add(palpite)
                status, _ = _tentar_respeitando_bloqueio(url, login, palpite, estado)
                total += 1
                print(f"  (sua sugestão) '{palpite}': status {status}" +
                      ("  <- FUNCIONOU" if status == 200 else ""))
                if status == 200:
                    achou = palpite
                    break
                padrao = extrair_padrao(palpite)
                novas = gerador.gerar_com_padrao(padrao, testadas, limite=16)
                novas = [n for n in novas if n not in fila]
                fila = novas + fila   # a IA prioriza o que "segue a lógica" da sua sugestão
                print(f"  IA aprimorada: leu o padrão ({descrever_padrao(padrao)}) e colocou "
                      f"{len(novas)} candidata(s) seguindo essa lógica na frente da fila.")
            elif palpite:
                print("  (essa sugestão já tinha sido testada)")

    print()
    if achou:
        print(f"RESULTADO: FALHA. A senha '{achou}' funcionou. Troque-a agora.")
    else:
        print("RESULTADO: OK. Nenhuma das candidatas testadas funcionou.")
    return achou


# --------------------------------------------------------------- principal
def main():
    aqui = os.path.dirname(os.path.abspath(__file__))
    p = argparse.ArgumentParser(description="Teste de segurança do login Thermic (só em sistemas seus).")
    p.add_argument("--url", help="Ex.: http://127.0.0.1:5000 (obrigatório, exceto com --so-gerar)")
    p.add_argument("--login", help="Um login que EXISTE no sistema")
    p.add_argument("--projeto", default=aqui, help="Pasta a ler para montar o vocabulário (padrão: a deste script)")
    p.add_argument("--tudo", action="store_true", help="Ler também o código-fonte (.py), não só o que o navegador recebe")
    p.add_argument("--geracoes", type=int, default=6, help="Quantas gerações a IA evolui (padrão 6)")
    p.add_argument("--max-senhas", type=int, default=60, help="Máximo de senhas a gerar/testar (padrão 60)")
    p.add_argument("--semente", type=int, default=0, help="Semente do gerador: a mesma semente dá a mesma lista")
    p.add_argument("--senhas", help="Usar esta lista (um por linha) como ponto de partida em vez da IA pura")
    p.add_argument("--gerar-lista", help="Salvar as senhas geradas neste arquivo")
    p.add_argument("--so-gerar", action="store_true", help="Só gerar a lista, sem atacar nada")
    p.add_argument("--bloqueios-cada", type=int, default=2,
                    help="A cada quantos bloqueios do sistema pedir uma sugestão sua (padrão 2: pede no 2º)")
    p.add_argument("--sem-manual", action="store_true", help="Desliga as pausas para palpite manual (100%% automático)")
    p.add_argument("--pular-bloqueio", action="store_true")
    p.add_argument("--pular-enumeracao", action="store_true")
    p.add_argument("--pular-senhas", action="store_true")
    args = p.parse_args()

    random.seed(args.semente)  # geração reproduzível: mesma semente, mesma lista

    print("=" * 70)
    print(" Teste de segurança do login - use só em sistemas seus, com autorização")
    print("=" * 70)

    # monta o vocabulário e a IA (usados tanto para gerar a lista quanto para seguir seus palpites)
    print(f"Lendo o vocabulário do projeto em: {args.projeto}")
    tokens, freq = coletar_tokens([args.projeto], incluir_fonte=args.tudo)
    print(f"  {len(tokens)} palavras-base coletadas. Top: {', '.join(tokens[:10])}")
    gerador = GeradorIA(tokens, freq, login=args.login or "")

    candidatas = []
    if args.senhas:
        with open(args.senhas, encoding="utf-8") as f:
            candidatas = [l.strip() for l in f if l.strip()][:args.max_senhas]
        print(f"Usando {len(candidatas)} senha(s) do arquivo {args.senhas} como ponto de partida.")
    elif not args.pular_senhas or args.so_gerar:
        print(f"  Evoluindo por {args.geracoes} gerações...")
        candidatas = gerador.evoluir(geracoes=args.geracoes, maximo=args.max_senhas)
        print(f"  {len(candidatas)} candidatas geradas. 10 mais prováveis:")
        for c in candidatas[:10]:
            print(f"     {c}")

    if args.gerar_lista and candidatas:
        with open(args.gerar_lista, "w", encoding="utf-8") as f:
            f.write("\n".join(candidatas) + "\n")
        print(f"\nLista salva em {args.gerar_lista} ({len(candidatas)} senhas).")

    if args.so_gerar:
        print("\nModo --so-gerar: nada foi enviado a nenhum servidor.")
        return

    if not args.url or not args.login:
        print("\nPara testar um sistema, informe --url e --login. (Ou use --so-gerar para só gerar a lista.)")
        return

    print(f"\nAlvo: {args.url} | login: {args.login}")

    if not args.pular_bloqueio:
        teste_bloqueio(args.url, args.login)
        if not (args.pular_enumeracao and args.pular_senhas):
            esperar(PAUSA_BLOQUEIO, "liberar o bloqueio antes do próximo teste")
    if not args.pular_enumeracao:
        teste_enumeracao(args.url, args.login)
        if not args.pular_senhas:
            esperar(PAUSA_BLOQUEIO, "liberar o bloqueio antes do próximo teste")
    if not args.pular_senhas:
        teste_senhas(args.url, args.login, gerador, candidatas,
                      bloqueios_cada=args.bloqueios_cada, manual=not args.sem_manual, max_total=args.max_senhas)

    print("\nFim dos testes.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nCancelado.")
