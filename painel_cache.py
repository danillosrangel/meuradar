import csv
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path


def carregar_config_agente(diretorio="."):
    caminho = Path(diretorio) / "agente_config.json"
    if not caminho.is_file():
        caminho = Path(__file__).with_name("agente_config.json")
    return ler_config(caminho)


def hash_config_geracao(config, config_agente=None):
    dados = {
        "geral": config["geral"],
        "indicadores": config["indicadores"],
        "perfis_filtros": config["perfis_filtros"],
        "classes": config["classes"],
        "sinais_entrada": config["sinais_entrada"],
        "estrategias": config["estrategias"],
        "formato_condicoes_indicadores": 2,
        "agente": config_agente if config_agente is not None else carregar_config_agente(),
    }
    return hashlib.sha256(
        json.dumps(dados, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def hash_busca(config, config_agente=None):
    # Exibição e textos não alteram a seleção; parâmetros, filtros e ranking alteram.
    classes = {
        chave: {k: v for k, v in classe.items() if k not in {"nome", "observacao", "impostos"}}
        for chave, classe in config["classes"].items()
    }
    perfis = {}
    for chave, perfil in config["perfis_filtros"].items():
        perfis[chave] = {
            "fonte": perfil["fonte"],
            "indicadores_prontos": {
                nome: {k: v for k, v in estado.items() if k not in {"exibir", "rotulo"}}
                for nome, estado in perfil["indicadores_prontos"].items()
            },
            "indicadores_criados": [
                {k: v for k, v in item.items() if k != "exibir"}
                for item in perfil["indicadores_criados"]
            ],
        }
    sinais = {
        k: v for k, v in config["sinais_entrada"].items()
        if k not in {"mensagens", "visualizacao_indicadores", "colunas"}
    }
    sinais["colunas"] = sorted(config["sinais_entrada"]["colunas"])
    busca = {
        "geral": config["geral"],
        "classes": classes,
        "perfis": perfis,
        "sinais": sinais,
        "estrategias": config["estrategias"],
        "agente": config_agente if config_agente is not None else carregar_config_agente(),
    }
    return hashlib.sha256(
        json.dumps(busca, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def ler_config(caminho):
    """Lê a configuração e acrescenta estrategias.json da mesma pasta, se preciso."""
    with open(caminho, encoding="utf-8") as arquivo:
        config = json.load(arquivo)
    estrategias = Path(caminho).with_name("estrategias.json")
    if isinstance(config, dict) and "classes" in config and "estrategias" not in config:
        if estrategias.is_file():
            with open(estrategias, encoding="utf-8") as arquivo:
                config["estrategias"] = json.load(arquivo)["estrategias"]
    return config


def hash_arquivo(caminho):
    # Git pode converter LF para CRLF no Windows; isso não altera o conteúdo do painel.
    dados = Path(caminho).read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(dados).hexdigest()


def painel_compativel(config, diretorio="."):
    diretorio = Path(diretorio)
    csv_painel = diretorio / "painel_mercado.csv"
    markdown = diretorio / "painel_mercado.md"
    estado = diretorio / "estado_painel.json"
    if not csv_painel.is_file() or not markdown.is_file():
        return False
    # O estado comprova inclusive painéis vazios e detecta arquivos incompletos.
    if estado.exists():
        try:
            with estado.open(encoding="utf-8") as arquivo:
                anterior = json.load(arquivo)
            return (
                anterior["hash_busca"] == hash_busca(
                    config, carregar_config_agente(diretorio)
                )
                and anterior["hash_csv"] == hash_arquivo(csv_painel)
                and anterior["hash_markdown"] == hash_arquivo(markdown)
            )
        except (OSError, ValueError, KeyError, TypeError) as erro:
            print(f"Estado do painel inválido; será gerado novamente: {erro}", file=sys.stderr)
            return False

    # Compatibilidade com o painel anterior: o hash já existia em cada linha do CSV.
    try:
        with csv_painel.open(encoding="utf-8-sig", newline="") as arquivo:
            linhas = csv.DictReader(arquivo)
            if "Hash_Config_Geracao" not in (linhas.fieldnames or []):
                return False
            encontrou = False
            hash_config = hash_config_geracao(
                config, carregar_config_agente(diretorio)
            )
            for linha in linhas:
                encontrou = True
                if linha["Hash_Config_Geracao"] != hash_config:
                    return False
            return encontrou
    except (OSError, csv.Error, UnicodeError) as erro:
        print(f"Não foi possível verificar o painel anterior: {erro}", file=sys.stderr)
        return False


def registrar_painel(config, diretorio=".", hash_avaliacao_b3=None):
    diretorio = Path(diretorio)
    estado = {
        "hash_busca": hash_busca(config, carregar_config_agente(diretorio)),
        "hash_csv": hash_arquivo(diretorio / "painel_mercado.csv"),
        "hash_markdown": hash_arquivo(diretorio / "painel_mercado.md"),
    }
    if hash_avaliacao_b3 is not None:
        estado["hash_avaliacao_b3"] = hash_avaliacao_b3
    # Publica o comprovante só depois de os dois arquivos terem sido gravados.
    temporario = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=diretorio, delete=False
        ) as arquivo:
            temporario = arquivo.name
            json.dump(estado, arquivo, ensure_ascii=False, indent=2)
            arquivo.write("\n")
        os.replace(temporario, diretorio / "estado_painel.json")
    finally:
        if temporario and os.path.exists(temporario):
            os.remove(temporario)


def main():
    if sys.argv[1:] == ["verificar"]:
        reutilizar = painel_compativel(ler_config("config_filtros.json"))
        print(f"reutilizar={'true' if reutilizar else 'false'}")
    elif len(sys.argv) == 4 and sys.argv[1] == "comparar":
        igual = hash_busca(ler_config(sys.argv[2])) == hash_busca(
            ler_config(sys.argv[3])
        )
        print("true" if igual else "false")
    elif len(sys.argv) == 6 and sys.argv[1] == "comparar":
        igual = hash_busca(
            ler_config(sys.argv[2]), ler_config(sys.argv[4])
        ) == hash_busca(ler_config(sys.argv[3]), ler_config(sys.argv[5]))
        print("true" if igual else "false")
    else:
        raise SystemExit(
            "Uso: painel_cache.py verificar | comparar CONFIG1 CONFIG2 "
            "[AGENTE1 AGENTE2]"
        )


if __name__ == "__main__":
    main()
