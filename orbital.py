import hashlib, json, os, platform, shutil, subprocess, tarfile, threading, zipfile
from pathlib import Path
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen
import webview

DADOS = Path.home() / ".orbital"
JOGOS = DADOS / "jogos"
ESTADO = DADOS / "estado.json"
SO = {"Windows": "windows", "Darwin": "macos"}.get(platform.system(), "linux")


def web(url):
    return isinstance(url, str) and urlparse(url).scheme in ("http", "https")


class Api:
    def __init__(self):
        JOGOS.mkdir(parents=True, exist_ok=True)
        self._trava = threading.Lock()
        self._progresso = {}
        try:
            self._estado = json.loads(ESTADO.read_text("utf-8"))
        except (OSError, ValueError):
            self._estado = {"listas": {}, "baixados": {}}

    def _salvar(self):
        with self._trava:
            ESTADO.write_text(json.dumps(self._estado, ensure_ascii=False, indent=2), "utf-8")

    def _jogos(self):
        todos = {}
        for lista, jogos in list(self._estado["listas"].items()):
            for j in jogos:
                jid = hashlib.sha1((j["nome"] + j["url"]).encode()).hexdigest()[:12]
                todos[jid] = {**j, "id": jid, "lista": lista}
        return todos

    def estado(self):
        jogos = list(self._jogos().values())
        for j in jogos:
            caminho = self._estado["baixados"].get(j["id"])
            j["baixado"] = bool(caminho and Path(caminho).exists())
        return {"so": SO, "jogos": jogos, "listas": list(self._estado["listas"])}

    def importar(self, nome, texto):
        try:
            dados = json.loads(texto.lstrip("\ufeff"))
            if isinstance(dados, dict):
                dados = dados["jogos"]
            jogos = []
            for j in dados:
                if not web(j["url"]):
                    raise ValueError(f"a url de '{j['nome']}' precisa ser http ou https")
                so = j.get("sistema") or ["windows", "linux", "macos"]
                so = [so] if isinstance(so, str) else so
                capa = str(j.get("capa", ""))
                jogos.append({
                    "nome": str(j["nome"]),
                    "descricao": str(j.get("descricao", "")),
                    "capa": capa if web(capa) else "",
                    "sistema": [str(s).lower() for s in so],
                    "url": j["url"],
                    "sem_terminal": j.get("terminal") is False,
                    "sha256": str(j.get("sha256", "")).lower(),
                })
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            return f"{nome}: JSON inválido ({e})"
        self._estado["listas"][nome] = jogos
        self._salvar()
        return ""

    def remover_lista(self, nome):
        self._estado["listas"].pop(nome, None)
        self._salvar()

    def baixar(self, jid):
        jogo = self._jogos().get(jid)
        if not jogo or self._progresso.get(jid, {}).get("ativo"):
            return
        self._progresso[jid] = {"ativo": True, "pct": 0, "erro": ""}
        threading.Thread(target=self._baixar, args=(jogo,), daemon=True).start()

    def progresso(self, jid):
        return self._progresso.get(jid)

    def _baixar(self, jogo):
        p = self._progresso[jogo["id"]]
        pasta = JOGOS / jogo["id"]
        parcial = pasta / "download.part"
        try:
            pasta.mkdir(exist_ok=True)
            req = Request(jogo["url"], headers={"User-Agent": "Orbital/1.0"})
            with urlopen(req, timeout=30) as r, open(parcial, "wb") as f:
                nome = r.headers.get_filename() or unquote(urlparse(r.geturl()).path)
                nome = Path(nome.replace("\\", "/")).name or "instalador"
                total = int(r.headers.get("Content-Length") or 0)
                feito, soma = 0, hashlib.sha256()
                while bloco := r.read(262144):
                    f.write(bloco)
                    soma.update(bloco)
                    feito += len(bloco)
                    p["pct"] = int(feito * 100 / total) if total else -1
            if total and feito < total:
                raise ValueError("o download veio incompleto")
            if jogo["sha256"] and soma.hexdigest() != jogo["sha256"]:
                raise ValueError("o arquivo não confere com o sha256 da lista")
            destino = pasta / nome
            parcial.replace(destino)
            self._estado["baixados"][jogo["id"]] = str(destino)
            self._salvar()
            self._executar(destino, jogo.get("sem_terminal"))
        except Exception as e:
            p["erro"] = str(e)
            parcial.unlink(missing_ok=True)
        p["ativo"] = False

    def abrir(self, jid):
        try:
            self._executar(Path(self._estado["baixados"][jid]),
                           self._jogos().get(jid, {}).get("sem_terminal"))
            return ""
        except Exception as e:
            return str(e)

    def apagar(self, jid):
        if jid in self._jogos() or jid in self._estado["baixados"]:
            shutil.rmtree(JOGOS / jid, ignore_errors=True)
            self._estado["baixados"].pop(jid, None)
            self._salvar()

    def _executar(self, arq, sem_terminal=False):
        if arq.name.lower().endswith((".zip", ".tar.gz", ".tar.xz", ".tar.bz2", ".tgz")):
            saida = arq.parent / "extraido"
            if not saida.exists():
                if arq.suffix.lower() == ".zip":
                    with zipfile.ZipFile(arq) as z:
                        z.extractall(saida)
                else:
                    with tarfile.open(arq) as t:
                        t.extractall(saida, filter="data")
            achado = self._procurar(saida)
            if not achado:
                return self._abrir_no_sistema(saida)
            arq = achado
        if SO != "linux":
            if SO == "macos" and self._tipo(arq) in ("elf", "script"):
                arq.chmod(arq.stat().st_mode | 0o755)
                return subprocess.Popen([str(arq)], cwd=arq.parent)
            return self._abrir_no_sistema(arq)
        ext, tipo = arq.suffix.lower(), self._tipo(arq)
        if tipo == "windows" or ext in (".msi", ".bat"):
            if not shutil.which("wine"):
                raise RuntimeError("instale o wine: sudo apt install wine")
            antes = {".msi": ["msiexec", "/i"], ".bat": ["cmd", "/c"]}.get(ext, [])
            cmd = ["wine", *antes, str(arq)]
        elif ext == ".jar":
            cmd = ["java", "-jar", str(arq)]
        elif ext == ".py":
            cmd = ["python3", str(arq)]
        elif tipo in ("elf", "script") or ext == ".sh":
            arq.chmod(arq.stat().st_mode | 0o755)
            cmd = ["bash", str(arq)] if ext == ".sh" and tipo != "script" else [str(arq)]
        else:
            return self._abrir_no_sistema(arq)
        if not sem_terminal:
            if shutil.which("kitty"):
                cmd = ["kitty", "--hold", *cmd]
            elif shutil.which("x-terminal-emulator"):
                espera = '"$@"; echo; read -p "Aperte Enter para fechar"'
                cmd = ["x-terminal-emulator", "-e", "bash", "-c", espera, "orbital", *cmd]
        subprocess.Popen(cmd, cwd=arq.parent)

    def _tipo(self, arq):
        with open(arq, "rb") as f:
            inicio = f.read(4)
        if inicio == b"\x7fELF":
            return "elf"
        if inicio.startswith(b"#!"):
            return "script"
        return "windows" if inicio.startswith(b"MZ") else ""

    def _procurar(self, pasta):
        nativos = ("elf", "script") if SO != "windows" else ("windows",)
        todos = [a for a in pasta.rglob("*") if a.is_file() and not a.is_symlink()
                 and ".so" not in a.suffixes and a.suffix.lower() not in (".dll", ".dylib")]
        for tipos in (nativos, ("windows",)):
            bons = [a for a in todos if self._tipo(a) in tipos]
            if bons:
                # o mais perto da raiz e, no empate, o maior
                return min(bons, key=lambda a: (len(a.parts), -a.stat().st_size))

    def _abrir_no_sistema(self, alvo):
        if SO == "windows":
            os.startfile(alvo)
        else:
            subprocess.Popen(["open" if SO == "macos" else "xdg-open", str(alvo)])


if __name__ == "__main__":
    webview.create_window("Orbital", str(Path(__file__).with_name("ui.html")),
                          js_api=Api(), width=1180, height=760, min_size=(720, 520),
                          background_color="#121829")
    webview.start()