import os
import json
import hashlib
import re
import csv
import math
import string
from html import escape
from numbers import Real
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import StringIO
import requests
import yfinance as yf
import pandas as pd
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from ta.momentum import StochRSIIndicator, RSIIndicator
from ta.trend import EMAIndicator
from bs4 import BeautifulSoup

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
BRAPI_TOKEN = os.environ.get("BRAPI_TOKEN", "").strip()
LINK_PAINEL = "https://danillosrangel.github" + ".io/meuradar/"


ARQUIVO_CONFIG = "config_filtros.json"
ARQUIVO_HISTORICO = "alertas_enviados.json"
DIR_CACHE_MERCADO = os.environ.get("MEURADAR_CACHE_DIR", ".market_cache")
HEADERS_FUNDAMENTUS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://www.fundamentus.com.br/",
}

CONFIG_PADRAO = {
    "geral": {
        "rsi_periodo": 14,
        "k_suavizacao": 3,
        "d_suavizacao": 3,
    },
    "legendas_status": [
        {
            "selo": "🟢 COMPRA MTF",
            "descricao": "Estrutura mensal aprovada por RSI >= 50 ou divergência altista; exige oportunidade semanal e gatilho diário por cruzamento K>D ou divergência diária, bloqueando StochRSI K diário >= 80.",
        },
    ],
    "indicadores": {
        "EMA": {
            "rotulo": "EMA",
            "descricao": "Média móvel exponencial que dá mais peso aos fechamentos recentes.",
            "tempos_graficos": {
                "1d": {"abreviatura": "D", "rotulo": "diário"},
                "1wk": {"abreviatura": "S", "rotulo": "semanal"},
                "1mo": {"abreviatura": "M", "rotulo": "mensal"},
            },
        }
    },
    "macro": {
        "cenario_juros": "Juros Elevados / Transição para Corte (Copom)",
        "foco_alocacao": "Carteira Dinâmica: Travar taxas na Renda Fixa (IRFM11/IMAB11) e acumular Ações e FIIs descontados antes da queda da Selic.",
        "decisao_juros": {
            "Crescimento": "✅ SIM (Acumular antes da queda da Selic) — Juros caindo aliviam dívidas e impulsionam empresas de crescimento.",
            "Dividendos": "✅ SIM (Travar Yields altos agora) — Juros altos favorecem bancos/seguros; queda da Selic valoriza as ações.",
            "FII": "✅ SIM (Priorizar Tijolo descontado) — A queda da Selic é o principal gatilho de valorização das cotas de FIIs.",
            "ETF": "✅ SIM (Travar taxas prefixadas/IPCA+) — Comprar antes dos cortes do Copom gera ganho na marcação a mercado.",
            "Cripto": "⚖️ NEUTRO / PROTEÇÃO (Manter aporte regular) — Depende mais dos juros nos EUA (Fed) e funciona como proteção em dólar.",
        },
    },
    "alocacao_pilares": {"Acoes": 25, "FII": 25, "ETF": 25, "Cripto": 25},
}


TEMPOS_GRAFICOS_EMA = {
    "1d": {"abreviatura": "D", "rotulo": "diário"},
    "1wk": {"abreviatura": "S", "rotulo": "semanal"},
    "1mo": {"abreviatura": "M", "rotulo": "mensal"},
}


def normalizar_emas_configuradas(emas):
    if not isinstance(emas, list):
        raise ValueError("A configuração de EMAs deve ser uma lista.")

    normalizadas = []
    ids = set()
    for ema in emas:
        if not isinstance(ema, dict):
            raise ValueError("Cada configuração de EMA deve ser um objeto.")

        identificador = ema.get("id")
        periodo = ema.get("periodo")
        timeframe = ema.get("timeframe")
        condicao = ema.get("condicao")
        filtrar = ema.get("filtrar", False)

        if not isinstance(identificador, str) or not re.fullmatch(
            r"ema_[1-9]\d*", identificador
        ):
            raise ValueError("A configuração de EMA contém um identificador inválido.")
        if identificador in ids:
            raise ValueError(f"Identificador de EMA duplicado: {identificador}.")
        if (
            isinstance(periodo, bool)
            or not isinstance(periodo, (int, float))
            or not float(periodo).is_integer()
            or not 1 <= periodo <= 1000
        ):
            raise ValueError(f"Período inválido para a EMA {identificador}.")
        if timeframe not in TEMPOS_GRAFICOS_EMA:
            raise ValueError(f"Tempo gráfico inválido para a EMA {identificador}.")
        if condicao not in ("acima", "abaixo"):
            raise ValueError(f"Condição inválida para a EMA {identificador}.")
        if not isinstance(filtrar, bool):
            raise ValueError(f"Opção de filtro inválida para a EMA {identificador}.")

        ids.add(identificador)
        normalizadas.append(
            {
                "id": identificador,
                "periodo": int(periodo),
                "timeframe": timeframe,
                "condicao": condicao,
                "filtrar": filtrar,
            }
        )
    return normalizadas


BINANCE_API_BASE_URL = "https://api." + "binance.com"
BINANCE_DATA_API_BASE_URL = "https://data-api." + "binance.vision"

def carregar_config():
    with open(ARQUIVO_CONFIG, "r", encoding="utf-8") as arquivo:
        dados = json.load(arquivo)
    obrigatorios = (
        "geral",
        "sinais_entrada",
        "legendas_status",
        "macro",
        "alocacao_pilares",
        "indicadores",
        "fontes_dados",
        "perfis_filtros",
        "classes",
    )
    ausentes = [chave for chave in obrigatorios if chave not in dados]
    if ausentes:
        raise ValueError(
            f"{ARQUIVO_CONFIG} sem seções obrigatórias: {', '.join(ausentes)}."
        )
    validar_configuracao(dados)
    return dados


def validar_configuracao(configuracao):
    indicadores = configuracao["indicadores"]
    operadores = indicadores["operadores"]
    prontos = indicadores["prontos"]
    criados = indicadores["criados"]
    fontes = configuracao["fontes_dados"]
    perfis = configuracao["perfis_filtros"]
    sinais = configuracao["sinais_entrada"]
    if not isinstance(sinais, dict):
        raise ValueError("A configuração de sinais de entrada é inválida.")
    mensagens = sinais.get("mensagens")
    modelos_status = {
        "filtros", "filtros_sem_dados", "filtros_vazios", "filtro", "filtro_com_preco", "estado_preparado", "estado_compra", "mensal", "semanal", "trava", "trava_desativada",
        "gatilho_ativo", "gatilho_aguardando", "mensal_rsi", "mensal_srsi",
        "mensal_divergencia", "semanal_div_mensal", "semanal_div_semanal",
        "semanal_rsi", "semanal_fundo", "gatilho_semanal", "gatilho_diario",
        "gatilho_divergencia",
    }
    if (
        not isinstance(mensagens, dict)
        or not isinstance(mensagens.get("status"), dict)
        or not modelos_status.issubset(mensagens["status"])
        or any(not isinstance(valor, str) or not valor.strip()
               for valor in mensagens["status"].values())
        or any(not isinstance(mensagens.get(chave), str) or not mensagens[chave].strip()
               for chave in ("faixa_indicador", "divergencia", "cruzamento",
                             "cruzamento_agora", "cruzamento_passado"))
        or not isinstance(mensagens.get("divergencias"), dict)
        or not {"alta_classica", "alta_oculta", "baixa_classica", "baixa_oculta"}.issubset(mensagens["divergencias"])
        or not isinstance(mensagens.get("cruzamentos"), dict)
        or not {"alta", "baixa", "sem_cruzamento"}.issubset(mensagens["cruzamentos"])
        or any(not isinstance(valor, str) or not valor.strip()
               for grupo in ("divergencias", "cruzamentos") for valor in mensagens[grupo].values())
    ):
        raise ValueError("Os modelos de mensagens dos indicadores são inválidos.")
    campos_status = {
        "rsi_mensal", "k_mensal", "rsi_semanal", "rsi_semanal_anterior",
        "k_semanal", "d_semanal", "k_semanal_anterior", "d_semanal_anterior",
        "k_diario", "d_diario", "k_diario_anterior", "d_diario_anterior",
        "div_mensal", "div_semanal", "div_diaria", "limite_rsi_mensal",
        "limite_k_mensal", "limite_rsi_semanal", "limite_k_semanal",
        "rsi_fundo_minimo", "rsi_fundo_maximo", "limite_trava",
        "limite_k_diario", "limite_k_anterior",
    }
    campos_extras = {
        "filtros": {"filtros"},
        "filtro": {"indicador", "valor", "regra"},
        "filtro_com_preco": {"indicador", "valor", "regra", "preco"},
        "mensal": {"motivos"},
        "semanal": {"motivos"},
        "gatilho_ativo": {"motivos"},
    }
    modelos = [
        (nome, modelo, campos_status | campos_extras.get(nome, set()))
        for nome, modelo in mensagens["status"].items()
    ]
    campos_gerais = {
        "faixa_indicador": {"maximo", "rotulo", "icone", "explicacao", "valor"},
        "divergencia": {"tipo", "direcao", "explicacao"},
        "cruzamento": {"direcao", "quando", "explicacao"},
        "cruzamento_agora": set(),
        "cruzamento_passado": {"quantidade", "unidade"},
    }
    modelos.extend((nome, mensagens[nome], campos) for nome, campos in campos_gerais.items())
    modelos.extend(
        (f"{grupo}.{nome}", texto, set())
        for grupo in ("divergencias", "cruzamentos")
        for nome, texto in mensagens[grupo].items()
    )
    for nome, modelo, campos in modelos:
        try:
            for literal, campo, formato, conversao in string.Formatter().parse(modelo):
                if "{" in literal or "}" in literal or (
                    campo is not None and (campo not in campos or formato or conversao)
                ):
                    raise ValueError("Campo ou formatação não suportada.")
        except ValueError as erro:
            raise ValueError(f"Modelo de mensagem inválido ({nome}): {erro}") from erro

    def validar_percentual(bloco, chave, nome):
        valor = bloco.get(chave) if isinstance(bloco, dict) else None
        if (
            isinstance(valor, bool)
            or not isinstance(valor, Real)
            or not 0 <= valor <= 100
        ):
            raise ValueError(f"Limite inválido para {nome}.")

    estrutura_mensal = sinais.get("estrutura_mensal")
    divergencia = sinais.get("divergencia_rsi")
    oportunidade_semanal = sinais.get("oportunidade_semanal")
    trava_diaria = sinais.get("trava_diaria")
    gatilho_diario = sinais.get("gatilho_diario")
    gatilho_semanal = sinais.get("gatilho_semanal")
    if any(
        not isinstance(bloco, dict)
        for bloco in (
            estrutura_mensal,
            divergencia,
            oportunidade_semanal,
            trava_diaria,
            gatilho_diario,
            gatilho_semanal,
        )
    ):
        raise ValueError("As etapas do algoritmo MTF estão incompletas.")
    validar_percentual(
        estrutura_mensal, "rsi_minimo", "RSI mínimo mensal"
    )
    validar_percentual(estrutura_mensal, "srsi_k_maximo", "StochRSI máximo mensal")
    if not isinstance(estrutura_mensal.get("usar_divergencia"), bool):
        raise ValueError("Opção de divergência mensal inválida.")
    validar_percentual(
        oportunidade_semanal, "rsi_maximo", "RSI máximo da janela semanal"
    )
    validar_percentual(
        oportunidade_semanal, "srsi_k_maximo", "StochRSI K máximo semanal"
    )
    for chave in ("rsi_fundo_minimo", "rsi_fundo_maximo"):
        validar_percentual(oportunidade_semanal, chave, "RSI semanal de fundo")
    if oportunidade_semanal["rsi_fundo_minimo"] > oportunidade_semanal["rsi_fundo_maximo"]:
        raise ValueError("Intervalo de RSI semanal inválido.")
    validar_percentual(gatilho_semanal, "srsi_k_anterior_maximo", "gatilho semanal")
    if any(
        not isinstance(oportunidade_semanal.get(chave), bool)
        for chave in ("usar_rsi", "usar_srsi")
    ):
        raise ValueError("Opções da janela semanal inválidas.")
    divergencias_semanal = oportunidade_semanal.get("divergencias_aceitas")
    if (
        not isinstance(divergencias_semanal, list)
        or not divergencias_semanal
        or any(tf not in ("1mo", "1wk") for tf in divergencias_semanal)
        or len(divergencias_semanal) != len(set(divergencias_semanal))
    ):
        raise ValueError("Divergências aceitas na janela semanal são inválidas.")
    if not isinstance(trava_diaria.get("ativa"), bool):
        raise ValueError("Estado da trava diária inválido.")
    validar_percentual(
        trava_diaria, "srsi_k_maximo", "trava de esticamento diária"
    )
    validar_percentual(
        gatilho_diario, "srsi_k_maximo", "gatilho diário do StochRSI"
    )
    if any(
        not isinstance(gatilho_diario.get(chave), bool)
        for chave in (
            "usar_cruzamento",
            "usar_divergencia",
        )
    ):
        raise ValueError("Opções do gatilho diário inválidas.")

    timeframes_fechados = sinais.get("timeframes_fechados")
    if (
        not isinstance(timeframes_fechados, list)
        or any(not isinstance(timeframe, str) for timeframe in timeframes_fechados)
        or len(timeframes_fechados) != len(set(timeframes_fechados))
        or not {"1wk", "1mo"}.issubset(timeframes_fechados)
    ):
        raise ValueError("Os tempos gráficos confirmados da estratégia são inválidos.")

    tipos_divergencia = divergencia.get("tipos_aceitos")
    if (
        divergencia.get("oscilador") != "RSI"
        or not isinstance(tipos_divergencia, list)
        or not tipos_divergencia
        or any(tipo not in ("classica", "oculta") for tipo in tipos_divergencia)
        or len(tipos_divergencia) != len(set(tipos_divergencia))
    ):
        raise ValueError("Os tipos de divergência RSI são inválidos.")
    ordem_pivo = divergencia.get("ordem_pivo")
    distancia_min = divergencia.get("distancia_min_periodos")
    if (
        isinstance(ordem_pivo, bool)
        or not isinstance(ordem_pivo, int)
        or ordem_pivo < 1
        or isinstance(distancia_min, bool)
        or not isinstance(distancia_min, int)
        or distancia_min < 1
    ):
        raise ValueError("Parâmetros inválidos para os pivôs de divergência.")
    janelas = divergencia.get("janela_por_tempo")
    recencias = divergencia.get("recencia_max_periodos_por_tempo")
    tempos_divergencia = {"1mo", "1wk", "1d"}
    if (
        not isinstance(janelas, dict)
        or not isinstance(recencias, dict)
        or not tempos_divergencia.issubset(janelas)
        or not tempos_divergencia.issubset(recencias)
    ):
        raise ValueError("Faltam parâmetros de divergência por tempo gráfico.")
    for timeframe in tempos_divergencia:
        janela = janelas[timeframe]
        recencia = recencias[timeframe]
        if (
            isinstance(janela, bool)
            or not isinstance(janela, int)
            or janela < ordem_pivo * 2 + 2
            or isinstance(recencia, bool)
            or not isinstance(recencia, int)
            or recencia < 1
        ):
            raise ValueError(
                f"Parâmetros inválidos para divergência em {timeframe}."
            )
    rotulos_sinais = sinais.get("rotulos")
    if not isinstance(rotulos_sinais, dict) or any(
        not isinstance(rotulos_sinais.get(chave), str)
        or not rotulos_sinais[chave].strip()
        for chave in ("sem_sinal", "aguardando_gatilho", "compra_mtf")
    ):
        raise ValueError("Os rótulos dos sinais de entrada são inválidos.")
    colunas_sinais = sinais.get("colunas")
    colunas_sinais_obrigatorias = {
        "RSI_Dia",
        "RSI_D_Media",
        "SRSI_K_Dia",
        "SRSI_D_Dia",
        "RSI_Sem",
        "SRSI_K_Sem",
        "SRSI_D_Sem",
        "RSI_Mes",
        "SRSI_K_Mes",
        "SRSI_D_Mes",
        "Divergencia_Mes",
        "Divergencia_Sem",
        "Divergencia_Dia",
    }
    if not isinstance(colunas_sinais, dict) or not colunas_sinais_obrigatorias.issubset(
        colunas_sinais
    ):
        raise ValueError("As colunas dos sinais de entrada são inválidas.")
    if any(
        not isinstance(colunas_sinais[chave], dict)
        or not isinstance(colunas_sinais[chave].get("rotulo"), str)
        or not isinstance(colunas_sinais[chave].get("descricao"), str)
        for chave in colunas_sinais_obrigatorias
    ):
        raise ValueError("Metadados das colunas de sinais inválidos.")
    visualizacao = sinais.get("visualizacao_indicadores")
    if not isinstance(visualizacao, dict):
        raise ValueError("A visualização dos indicadores RSI/StochRSI é inválida.")
    for familia in ("RSI", "SRSI"):
        faixas = visualizacao.get(familia)
        if not isinstance(faixas, list) or not faixas:
            raise ValueError(f"Faixas visuais ausentes para {familia}.")
        maximos = []
        for faixa in faixas:
            if not isinstance(faixa, dict):
                raise ValueError(f"Faixa visual inválida para {familia}.")
            validar_percentual(faixa, "maximo", f"faixa visual de {familia}")
            if any(
                not isinstance(faixa.get(chave), str)
                or not faixa[chave].strip()
                for chave in ("icone", "rotulo", "explicacao")
            ):
                raise ValueError(f"Legenda visual inválida para {familia}.")
            maximos.append(faixa["maximo"])
        if maximos != sorted(set(maximos)) or maximos[-1] != 100:
            raise ValueError(
                f"As faixas visuais de {familia} devem ser crescentes e cobrir 0–100."
            )
    if not isinstance(perfis, dict) or not perfis:
        raise ValueError("A configuração deve conter ao menos um perfil de filtro.")
    if any(not isinstance(perfil, dict) for perfil in perfis.values()):
        raise ValueError("A configuração contém um perfil de filtro inválido.")

    def validar_regra(regra, permitidos, contexto):
        if not isinstance(regra.get("ativo"), bool):
            raise ValueError(f"Estado de filtro inválido em {contexto}.")
        operador_id = regra.get("operador")
        if operador_id not in permitidos or operador_id not in operadores:
            raise ValueError(f"Operador inválido para {contexto}: {operador_id}.")
        quantidade = operadores[operador_id]["valores"]
        chaves = ("min", "max") if quantidade == 2 else ("valor",) if quantidade == 1 else ()
        valores = [regra.get(chave) for chave in chaves]
        if any(
            isinstance(valor, bool) or not isinstance(valor, (int, float))
            for valor in valores
        ):
            raise ValueError(f"Valores numéricos inválidos em {contexto}.")
        if quantidade == 2 and regra["min"] > regra["max"]:
            raise ValueError(f"Limite mínimo maior que máximo em {contexto}.")

    identificadores_prontos = set()
    for perfil in perfis.values():
        indicadores_prontos_perfil = perfil.get("indicadores_prontos")
        if isinstance(indicadores_prontos_perfil, dict):
            identificadores_prontos.update(indicadores_prontos_perfil)
    identificadores_compartilhados = {}
    for perfil_id, perfil in perfis.items():
        nome = perfil.get("nome")
        fonte_id = perfil.get("fonte")
        fonte = fontes.get(fonte_id) if isinstance(fonte_id, str) else None
        if (
            not isinstance(nome, str)
            or not nome.strip()
            or not isinstance(fonte_id, str)
            or not fonte
        ):
            raise ValueError(f"Nome ou fonte inválida para o perfil {perfil_id}.")
        indicadores_prontos = perfil.get("indicadores_prontos")
        indicadores_criados = perfil.get("indicadores_criados")
        if not isinstance(indicadores_prontos, dict) or not isinstance(
            indicadores_criados, list
        ):
            raise ValueError(f"Indicadores inválidos para o perfil {perfil_id}.")
        disponiveis = set(fonte.get("indicadores", []))
        for indicador_id, estado in indicadores_prontos.items():
            if (
                indicador_id not in prontos
                or indicador_id not in disponiveis
                or not isinstance(estado, dict)
            ):
                raise ValueError(
                    f"Indicador {indicador_id} indisponível no perfil {perfil_id}."
                )
            if not isinstance(estado.get("exibir"), bool):
                raise ValueError(f"Opção de exibição inválida para {indicador_id}.")
            definicao = prontos[indicador_id]
            if "periodo" in definicao and "timeframes" in definicao:
                periodo = estado.get("periodo")
                limites = definicao["periodo"]
                if (
                    isinstance(periodo, bool)
                    or not isinstance(periodo, int)
                    or not limites["min"] <= periodo <= limites["max"]
                    or estado.get("timeframe") not in definicao["timeframes"]
                ):
                    raise ValueError(
                        f"Período ou tempo gráfico inválido para {perfil_id}.{indicador_id}."
                    )
            regra = estado.get("filtro")
            if regra:
                validar_regra(
                    regra,
                    prontos[indicador_id].get("operadores", []),
                    f"{perfil_id}.{indicador_id}",
                )
        identificadores = set()
        for indicador in indicadores_criados:
            if not isinstance(indicador, dict):
                raise ValueError(f"Indicador criado inválido no perfil {perfil_id}.")
            indicador_id = indicador.get("id")
            tipo = indicador.get("tipo")
            definicao = criados.get(tipo)
            if (
                not isinstance(indicador_id, str)
                or not re.fullmatch(r"[a-z][a-z0-9_]*_\d+", indicador_id)
                or indicador_id in identificadores
                or indicador_id in identificadores_prontos
            ):
                raise ValueError(f"Identificador inválido/duplicado em {perfil_id}.")
            identificadores.add(indicador_id)
            if not definicao:
                raise ValueError(f"Tipo de indicador inválido em {perfil_id}: {tipo}.")
            periodo = indicador.get("periodo")
            parametros = definicao["periodo"]
            if (
                isinstance(periodo, bool)
                or not isinstance(periodo, int)
                or not parametros["min"] <= periodo <= parametros["max"]
            ):
                raise ValueError(f"Período inválido para {indicador_id}.")
            if indicador.get("timeframe") not in definicao["timeframes"]:
                raise ValueError(f"Tempo gráfico inválido para {indicador_id}.")
            configuracao_indicador = (
                tipo,
                periodo,
                indicador["timeframe"],
            )
            configuracao_anterior = identificadores_compartilhados.get(indicador_id)
            if (
                configuracao_anterior is not None
                and configuracao_anterior != configuracao_indicador
            ):
                raise ValueError(
                    f"O indicador {indicador_id} possui parâmetros diferentes entre perfis."
                )
            identificadores_compartilhados[indicador_id] = configuracao_indicador
            if not isinstance(indicador.get("exibir"), bool):
                raise ValueError(f"Opção de exibição inválida para {indicador_id}.")
            if tipo == "EMA" and indicador.get("filtro", {}).get("ativo"):
                raise ValueError(f"Filtros por EMA não são usados na estratégia: {perfil_id}.{indicador_id}.")
            validar_regra(
                indicador.get("filtro", {}),
                definicao.get("operadores", []),
                f"{perfil_id}.{indicador_id}",
            )

    for classe_id, classe in configuracao["classes"].items():
        fonte_id = classe.get("fonte")
        fonte = fontes.get(fonte_id)
        if not fonte or classe.get("estrategia") not in fonte.get("estrategias", []):
            raise ValueError(f"Fonte ou estratégia inválida para a classe {classe_id}.")
        perfil_id = classe.get("perfil_filtro")
        perfil = perfis.get(perfil_id)
        if not perfil:
            raise ValueError(
                f"Perfil de filtro inválido para a classe {classe_id}: {perfil_id}."
            )
        if perfil.get("fonte") != fonte_id:
            raise ValueError(
                f"O perfil {perfil_id} não é compatível com a fonte da classe {classe_id}."
            )
        if (
            isinstance(classe.get("top_n"), bool)
            or not isinstance(classe.get("top_n"), int)
            or classe["top_n"] < 1
        ):
            raise ValueError(f"Top N inválido para a classe {classe_id}.")


CFG_CONFIG = carregar_config()
CFG_GERAL = CFG_CONFIG["geral"]
CFG_LEGENDAS = CFG_CONFIG["legendas_status"]
CFG_MACRO = CFG_CONFIG["macro"]
CFG_ALOCACAO = CFG_CONFIG["alocacao_pilares"]
CFG_PERFIS_FILTROS = CFG_CONFIG["perfis_filtros"]
CFG_SINAIS_ENTRADA = CFG_CONFIG["sinais_entrada"]
CONFIG_CLASSES = {
    classe_id: {
        **classe,
        "indicadores_prontos": CFG_PERFIS_FILTROS[classe["perfil_filtro"]][
            "indicadores_prontos"
        ],
        "indicadores_criados": CFG_PERFIS_FILTROS[classe["perfil_filtro"]][
            "indicadores_criados"
        ],
        "perfil_nome": CFG_PERFIS_FILTROS[classe["perfil_filtro"]]["nome"],
    }
    for classe_id, classe in CFG_CONFIG["classes"].items()
}
CFG_INDICADORES = CFG_CONFIG["indicadores"]

RSI_PERIODO = CFG_GERAL["rsi_periodo"]
K_SUAVIZACAO = CFG_GERAL["k_suavizacao"]
D_SUAVIZACAO = CFG_GERAL["d_suavizacao"]
HASH_CONFIG_GERACAO = hashlib.sha256(
    json.dumps(
        {
            "geral": CFG_GERAL,
            "indicadores": CFG_INDICADORES,
            "perfis_filtros": CFG_PERFIS_FILTROS,
            "classes": CFG_CONFIG["classes"],
            "sinais_entrada": CFG_SINAIS_ENTRADA,
            "formato_condicoes_indicadores": 2,
        },
        sort_keys=True,
        ensure_ascii=False,
    ).encode("utf-8")
).hexdigest()


def filtro_ativo(cfg_classe, indicador):
    return cfg_classe.get("filtros_ativos", {}).get(indicador, True)


def avaliar_regra(valor, regra, preco=None):
    if not regra or not regra.get("ativo", False):
        return True
    if valor is None or pd.isna(valor):
        return False
    try:
        valor = float(valor)
        operador = regra["operador"]
        if operador == "gt":
            return valor > float(regra["valor"])
        if operador == "gte":
            return valor >= float(regra["valor"])
        if operador == "lt":
            return valor < float(regra["valor"])
        if operador == "lte":
            return valor <= float(regra["valor"])
        if operador == "between":
            return float(regra["min"]) <= valor <= float(regra["max"])
        if operador == "eq":
            return valor == float(regra["valor"])
        if operador == "neq":
            return valor != float(regra["valor"])
        if operador == "price_above":
            return preco is not None and float(preco) > valor
        if operador == "price_below":
            return preco is not None and float(preco) < valor
    except (KeyError, TypeError, ValueError):
        return False
    raise ValueError(f"Operador de filtro não suportado: {regra.get('operador')}.")


def aplicar_filtros_configuraveis(
    df, cfg_classe, colunas, indicadores_ignorados=()
):
    mascara = pd.Series(True, index=df.index, dtype=bool)
    for identificador, estado in cfg_classe.get("indicadores_prontos", {}).items():
        regra = estado.get("filtro", {})
        if not regra.get("ativo", False):
            continue
        if identificador in indicadores_ignorados:
            continue
        coluna = colunas.get(identificador)
        if coluna is None or coluna not in df.columns:
            raise ValueError(
                f"Filtro ativo para {identificador}, mas o provedor não fornece esse indicador."
            )
        valores = df[coluna].apply(lambda valor: avaliar_regra(valor, regra))
        mascara &= valores.astype(bool)
    return df[mascara]


def aplicar_filtros_indicadores(df, cfg_classe, regras):
    mascara = pd.Series(True, index=df.index, dtype=bool)
    for indicador, condicao in regras:
        if filtro_ativo(cfg_classe, indicador):
            mascara &= condicao
    return df[mascara]


def limpar_numero_br(serie):
    def converter(val):
        if pd.isna(val):
            return 0.0
        if isinstance(val, (int, float)):
            return float(val)
        s = str(val).replace("%", "").strip()
        if "," in s:
            s = s.replace(".", "").replace(",", ".")
        elif re.fullmatch(r"[+-]?\d{1,3}(?:\.\d{3})+", s):
            s = s.replace(".", "")
        try:
            return float(s)
        except ValueError:
            return 0.0

    return serie.apply(converter)


def ler_tabela_fundamentus(url, headers):
    resp = requests.get(url, headers=headers, timeout=20)
    resp.raise_for_status()
    resp.encoding = "ISO-8859-1"
    soup = BeautifulSoup(resp.text, "lxml")
    for tabela in soup.find_all("table"):
        colunas = [th.get_text(strip=True) for th in tabela.find_all("th")]
        if "Papel" not in colunas:
            continue
        linhas = []
        for tr in tabela.find_all("tr")[1:]:
            celulas = [td.get_text(strip=True) for td in tr.find_all("td")]
            if len(celulas) == len(colunas):
                linhas.append(celulas)
        if not linhas:
            raise ValueError("Tabela do Fundamentus sem linhas de ativos.")
        return pd.DataFrame(linhas, columns=colunas)
    raise ValueError(
        "Resposta do Fundamentus sem tabela de ativos com a coluna Papel."
    )


def _obter_universo_b3_dinamico_antigo():
    headers = HEADERS_FUNDAMENTUS
    ativos_categorizados = []
    acoes_conhecidas = set()

    try:
        url_acoes = "https://www.funda" + "mentus.com.br/resultado.php"
        df_acoes = ler_tabela_fundamentus(url_acoes, headers)

        df_acoes["Papel"] = df_acoes["Papel"].astype(str).str.strip()
        acoes_conhecidas = set(df_acoes["Papel"].unique())
        df_acoes["Liq_num"] = limpar_numero_br(df_acoes["Liq.2meses"])
        df_acoes["DY_num"] = limpar_numero_br(df_acoes["Div.Yield"])
        df_acoes["ROE_num"] = limpar_numero_br(df_acoes["ROE"])
        df_acoes["Cresc_num"] = limpar_numero_br(df_acoes["Cresc. Rec.5a"])
        df_acoes["PL_num"] = limpar_numero_br(df_acoes["P/L"])
        df_acoes["PVP_num"] = limpar_numero_br(df_acoes["P/VP"])
        df_acoes["Margem_num"] = limpar_numero_br(df_acoes["Mrg. Líq."])
        col_divida = [c for c in df_acoes.columns if "Brut" in str(c)][0]
        df_acoes["Div_PL_num"] = limpar_numero_br(df_acoes[col_divida])

        # --- FILTRO ISOLADO 1: AÇÕES PAGADORAS DE DIVIDENDOS (Com teto de P/L e P/VP) ---
        cfg_div = CONFIG_CLASSES["Dividendos"]
        acoes_dividendos = aplicar_filtros_indicadores(
            df_acoes,
            cfg_div,
            [
                ("liquidez", df_acoes["Liq_num"] >= cfg_div["liq_min"]),
                ("pl", df_acoes["PL_num"].between(0.1, cfg_div["pl_max"])),
                ("pvp", df_acoes["PVP_num"].between(0.1, cfg_div["pvp_max"])),
                (
                    "dy",
                    df_acoes["DY_num"].between(
                        cfg_div["dy_min"], cfg_div["dy_max"]
                    ),
                ),
                ("roe", df_acoes["ROE_num"] >= cfg_div["roe_min"]),
                ("divida_pl", df_acoes["Div_PL_num"] <= cfg_div["div_pl_max"]),
            ],
        )
        divs = (
            acoes_dividendos.sort_values(
                by=["DY_num", "ROE_num"], ascending=[False, False]
            )
            .drop_duplicates(subset=["Papel"])
            .head(cfg_div["top_n"])
        )
        for _, row in divs.iterrows():
            ativos_categorizados.append(
                (
                    f"{row['Papel']}.SA",
                    "Dividendos",
                    cfg_div["liq_min"] if filtro_ativo(cfg_div, "liquidez") else 0,
                    f"{row['DY_num']:.1f}%",
                    f"{row['PL_num']:.1f}",
                    f"{row['PVP_num']:.1f}",
                    "—",
                    f"{row['Cresc_num']:.1f}%",
                    f"{row['ROE_num']:.1f}%",
                    f"{row['Margem_num']:.1f}%",
                    f"{row['Div_PL_num']:.2f}",
                )
            )

        # --- FILTRO ISOLADO 2: AÇÕES DE CRESCIMENTO (Com teto de P/L) ---
        cfg_cresc = CONFIG_CLASSES["Crescimento"]
        acoes_crescimento = aplicar_filtros_indicadores(
            df_acoes,
            cfg_cresc,
            [
                ("liquidez", df_acoes["Liq_num"] >= cfg_cresc["liq_min"]),
                ("pl", df_acoes["PL_num"].between(0.1, cfg_cresc["pl_max"])),
                (
                    "crescimento_receita",
                    df_acoes["Cresc_num"] >= cfg_cresc["cresc_min"],
                ),
                ("roe", df_acoes["ROE_num"] >= cfg_cresc["roe_min"]),
                ("margem", df_acoes["Margem_num"] >= cfg_cresc["margem_min"]),
            ],
        )
        cresc = (
            acoes_crescimento.sort_values(
                by=["ROE_num", "Cresc_num"], ascending=[False, False]
            )
            .drop_duplicates(subset=["Papel"])
            .head(cfg_cresc["top_n"])
        )
        for _, row in cresc.iterrows():
            ativos_categorizados.append(
                (
                    f"{row['Papel']}.SA",
                    "Crescimento",
                    cfg_cresc["liq_min"]
                    if filtro_ativo(cfg_cresc, "liquidez")
                    else 0,
                    "—",
                    f"{row['PL_num']:.1f}",
                    f"{row['PVP_num']:.1f}",
                    "—",
                    f"{row['Cresc_num']:.1f}%",
                    f"{row['ROE_num']:.1f}%",
                    f"{row['Margem_num']:.1f}%",
                    f"{row['Div_PL_num']:.2f}",
                )
            )

        print(
            f"Fundamentus Ações -> Dividendos: {len(divs)} | Crescimento: {len(cresc)}"
        )
    except Exception as e:
        print(f"Erro ao buscar Ações no Fundamentus: {e}")

    # --- FILTRO ISOLADO 3: FUNDOS IMOBILIÁRIOS (DY, P/VP E VACÂNCIA VIA FUNDAMENTUS) ---
    cfg_fii = CONFIG_CLASSES["FII"]
    fiis_adicionados = 0
    try:
        url_fiis = "https://www.funda" + "mentus.com.br/fii_resultado.php"
        df_fiis = ler_tabela_fundamentus(url_fiis, headers)

        if not df_fiis.empty:
            df_fiis["Papel"] = df_fiis["Papel"].astype(str).str.strip()
            col_liq_fii = [c for c in df_fiis.columns if "Liq" in str(c)][0]
            col_dy_fii = [c for c in df_fiis.columns if "Yield" in str(c)][0]
            col_pvp_fii = [c for c in df_fiis.columns if "P/VP" in str(c)][0]
            col_vac_fii = [c for c in df_fiis.columns if "Vac" in str(c)][0]

            df_fiis["Liq_num"] = limpar_numero_br(df_fiis[col_liq_fii])
            df_fiis["DY_num"] = limpar_numero_br(df_fiis[col_dy_fii])
            df_fiis["PVP_num"] = limpar_numero_br(df_fiis[col_pvp_fii])
            df_fiis["Vac_num"] = limpar_numero_br(df_fiis[col_vac_fii])

            fiis_filtrados = aplicar_filtros_indicadores(
                df_fiis,
                cfg_fii,
                [
                    ("liquidez", df_fiis["Liq_num"] >= cfg_fii["liq_min"]),
                    (
                        "dy",
                        df_fiis["DY_num"].between(
                            cfg_fii["dy_min"], cfg_fii["dy_max"]
                        ),
                    ),
                    (
                        "pvp",
                        df_fiis["PVP_num"].between(
                            cfg_fii["pvp_min"], cfg_fii["pvp_max"]
                        ),
                    ),
                    ("vacancia", df_fiis["Vac_num"] <= cfg_fii["vacancia_max"]),
                ],
            )
            fiis_ok = (
                fiis_filtrados.sort_values(
                    by=["DY_num", "Liq_num"], ascending=[False, False]
                )
                .drop_duplicates(subset=["Papel"])
                .head(cfg_fii["top_n"])
            )
            for _, row in fiis_ok.iterrows():
                ativos_categorizados.append(
                    (
                        f"{row['Papel']}.SA",
                        "FII",
                        cfg_fii["liq_min"]
                        if filtro_ativo(cfg_fii, "liquidez")
                        else 0,
                        f"{row['DY_num']:.1f}%",
                        "—",
                        f"{row['PVP_num']:.2f}",
                        f"{row['Vac_num']:.1f}%",
                        "—",
                        "—",
                        "—",
                        "—",
                    )
                )
                fiis_adicionados += 1
            print(f"Fundamentus FIIs -> Aprovados: {fiis_adicionados}")
    except Exception as e:
        print(f"Erro ao buscar FIIs no Fundamentus (usando fallback Brapi): {e}")

    # --- FILTRO ISOLADO 4: ETFs E FALLBACK DE FIIs VIA BRAPI ---
    cfg_etf = CONFIG_CLASSES["ETF"]
    try:
        url_brapi = "https://" + "brapi.dev" + "/api/quote/list"
        resp_brapi = requests.get(url_brapi, timeout=20).json()

        candidatos_fii = []
        candidatos_etf = []

        for item in resp_brapi.get("stocks", []):
            ticker = str(item.get("stock", "")).strip()
            nome = str(item.get("name", "")).upper()
            tipo = str(item.get("type", "")).lower()
            vol = item.get("volume", 0) or 0
            preco = item.get("close", 0) or 0
            vol_fin = vol * preco

            if tipo == "fund" and ticker not in acoes_conhecidas:
                if "FII" in nome:
                    if (
                        not filtro_ativo(cfg_fii, "liquidez")
                        or vol_fin >= cfg_fii["liq_min"]
                    ):
                        candidatos_fii.append((vol_fin, f"{ticker}.SA"))
                elif (
                    not filtro_ativo(cfg_etf, "liquidez")
                    or vol_fin >= cfg_etf["liq_min"]
                ):
                    candidatos_etf.append((vol_fin, f"{ticker}.SA"))

        if fiis_adicionados == 0:
            candidatos_fii.sort(key=lambda x: x[0], reverse=True)
            for _, ticker_sa in candidatos_fii[: cfg_fii["top_n"]]:
                ativos_categorizados.append(
                    (
                        ticker_sa,
                        "FII",
                        cfg_fii["liq_min"] if filtro_ativo(cfg_fii, "liquidez") else 0,
                        "—",
                        "—",
                        "—",
                        "—",
                        "—",
                        "—",
                        "—",
                        "—",
                    )
                )
            print(
                f"Brapi Fallback FIIs -> {min(len(candidatos_fii), cfg_fii['top_n'])}"
            )

        candidatos_etf.sort(key=lambda x: x[0], reverse=True)
        for _, ticker_sa in candidatos_etf[: cfg_etf["top_n"]]:
            ativos_categorizados.append(
                (
                    ticker_sa,
                    "ETF",
                    cfg_etf["liq_min"] if filtro_ativo(cfg_etf, "liquidez") else 0,
                    "—",
                    "—",
                    "—",
                    "—",
                    "—",
                    "—",
                    "—",
                    "—",
                )
            )

        print(f"Brapi -> ETFs: {min(len(candidatos_etf), cfg_etf['top_n'])}")
    except Exception as e:
        print(f"Erro ao buscar ETFs na brapi: {e}")

    return ativos_categorizados


def obter_universo_b3_dinamico():
    headers = HEADERS_FUNDAMENTUS
    ativos = []
    acoes_conhecidas = set()
    cotacoes_brapi = {}

    def aplicar_cotacoes_recentes():
        return [
            ativo[:-1] + (
                cotacoes_brapi.get(
                    ativo[0].replace(".SA", "")
                ),
            )
            for ativo in ativos
        ]

    mapeamento_acoes = {
        "Preco": "Preco_num",
        "Liquidez": "Liq_num",
        "DY": "DY_num",
        "PL": "PL_num",
        "PVP": "PVP_num",
        "Cresc_Receita": "Cresc_num",
        "ROE": "ROE_num",
        "Margem": "Margem_num",
        "Div_PL": "Div_PL_num",
    }

    try:
        url = "https://www.funda" + "mentus.com.br/resultado.php"
        acoes = ler_tabela_fundamentus(url, headers)
        acoes["Papel"] = acoes["Papel"].astype(str).str.strip()
        acoes_conhecidas = set(acoes["Papel"].unique())
        colunas = {
            "Preco_num": "Cotação",
            "Liq_num": "Liq.2meses",
            "DY_num": "Div.Yield",
            "ROE_num": "ROE",
            "Cresc_num": "Cresc. Rec.5a",
            "PL_num": "P/L",
            "PVP_num": "P/VP",
            "Margem_num": "Mrg. Líq.",
        }
        for destino, origem in colunas.items():
            if origem in acoes.columns:
                acoes[destino] = limpar_numero_br(acoes[origem])
            else:
                acoes[destino] = float("nan")
        coluna_divida = next(
            (coluna for coluna in acoes.columns if "Brut" in str(coluna)), None
        )
        acoes["Div_PL_num"] = (
            limpar_numero_br(acoes[coluna_divida])
            if coluna_divida
            else float("nan")
        )
        acoes = acoes.loc[
            (acoes["Preco_num"] > 0) & (acoes["Liq_num"] > 0)
        ].copy()

        for classe_id, cfg in CONFIG_CLASSES.items():
            if cfg.get("fonte") != "acoes_b3":
                continue
            filtradas = aplicar_filtros_configuraveis(
                acoes, cfg, mapeamento_acoes, indicadores_ignorados=("Liquidez",)
            )
            ranking = [
                (mapeamento_acoes[item["indicador"]], item["direcao"] != "desc")
                for item in cfg.get("ranking", [])
                if item.get("indicador") in mapeamento_acoes
            ]
            if ranking:
                filtradas = filtradas.sort_values(
                    by=[coluna for coluna, _ in ranking],
                    ascending=[ascendente for _, ascendente in ranking],
                    na_position="last",
                )
            filtradas = filtradas.drop_duplicates(subset=["Papel"]).head(cfg["top_n"] * 5)
            for _, linha in filtradas.iterrows():
                ativos.append((
                    f"{linha['Papel']}.SA",
                    classe_id,
                    0,
                    f"{linha['DY_num']:.1f}%" if pd.notna(linha["DY_num"]) else "—",
                    f"{linha['PL_num']:.1f}" if pd.notna(linha["PL_num"]) else "—",
                    f"{linha['PVP_num']:.2f}" if pd.notna(linha["PVP_num"]) else "—",
                    "—",
                    f"{linha['Cresc_num']:.1f}%" if pd.notna(linha["Cresc_num"]) else "—",
                    f"{linha['ROE_num']:.1f}%" if pd.notna(linha["ROE_num"]) else "—",
                    f"{linha['Margem_num']:.1f}%" if pd.notna(linha["Margem_num"]) else "—",
                    f"{linha['Div_PL_num']:.2f}" if pd.notna(linha["Div_PL_num"]) else "—",
                    float(linha["Preco_num"]),
                ))
            print(f"Fundamentus {classe_id} -> candidatos: {len(filtradas)}")
    except Exception as erro:
        print(f"Erro ao buscar ações brasileiras no Fundamentus: {erro}")

    for classe_id, cfg in CONFIG_CLASSES.items():
        if cfg.get("fonte") != "fii_b3":
            continue
        try:
            url = "https://www.funda" + "mentus.com.br/fii_resultado.php"
            fiis = ler_tabela_fundamentus(url, headers)
            if fiis.empty:
                continue
            fiis["Papel"] = fiis["Papel"].astype(str).str.strip()
            col_liq = next(c for c in fiis.columns if "Liq" in str(c))
            col_dy = next(c for c in fiis.columns if "Yield" in str(c))
            col_pvp = next(c for c in fiis.columns if "P/VP" in str(c))
            col_vac = next(c for c in fiis.columns if "Vac" in str(c))
            col_preco = next(
                (c for c in fiis.columns if "Cot" in str(c)), None
            )
            fiis["Liq_num"] = limpar_numero_br(fiis[col_liq])
            fiis["DY_num"] = limpar_numero_br(fiis[col_dy])
            fiis["PVP_num"] = limpar_numero_br(fiis[col_pvp])
            fiis["Vacancia_num"] = limpar_numero_br(fiis[col_vac])
            fiis["Preco_num"] = (
                limpar_numero_br(fiis[col_preco])
                if col_preco else float("nan")
            )
            fiis = fiis.loc[
                (fiis["Preco_num"] > 0) & (fiis["Liq_num"] > 0)
            ].copy()
            fiis = aplicar_filtros_configuraveis(
                fiis,
                cfg,
                {
                    "Preco": "Preco_num",
                    "Liquidez": "Liq_num",
                    "DY": "DY_num",
                    "PVP": "PVP_num",
                    "Vacancia": "Vacancia_num",
                },
                indicadores_ignorados=("Liquidez",),
            )
            ranking_map = {
                "Liquidez": "Liq_num",
                "DY": "DY_num",
                "PVP": "PVP_num",
                "Vacancia": "Vacancia_num",
            }
            ranking = [
                (ranking_map[item["indicador"]], item["direcao"] != "desc")
                for item in cfg.get("ranking", [])
                if item.get("indicador") in ranking_map
            ]
            if ranking:
                fiis = fiis.sort_values(
                    by=[coluna for coluna, _ in ranking],
                    ascending=[ascendente for _, ascendente in ranking],
                    na_position="last",
                )
            for _, linha in fiis.drop_duplicates("Papel").head(cfg["top_n"] * 5).iterrows():
                ativos.append((
                    f"{linha['Papel']}.SA", classe_id, 0,
                    f"{linha['DY_num']:.1f}%", "—", f"{linha['PVP_num']:.2f}",
                    f"{linha['Vacancia_num']:.1f}%", "—", "—", "—", "—",
                    float(linha["Preco_num"]),
                ))
        except Exception as erro:
            print(f"Erro ao buscar FIIs no Fundamentus: {erro}")

    try:
        url = "https://" + "brapi.dev" + "/api/quote/list"
        resposta = requests.get(url, timeout=20)
        resposta.raise_for_status()
        dados = resposta.json()
        candidatos = []
        for item in dados.get("stocks", []):
            ticker = str(item.get("stock", "")).strip()
            nome = str(item.get("name", "")).upper()
            tipo = str(item.get("type", "")).lower()
            preco = float(item.get("close", 0) or 0)
            volume = float(item.get("volume", 0) or 0)
            volume_financeiro = volume * preco
            if ticker and preco > 0:
                cotacoes_brapi[ticker] = preco
            if not ticker or tipo != "fund" or ticker in acoes_conhecidas:
                continue
            if preco <= 0 or volume_financeiro <= 0:
                continue
            fonte_candidata = "fii_b3" if "FII" in nome else "etf_b3"
            classe = next(
                (
                    chave for chave, cfg in CONFIG_CLASSES.items()
                    if cfg.get("fonte") == fonte_candidata
                ),
                None,
            )
            if not classe or classe not in CONFIG_CLASSES:
                continue
            candidatos.append({
                "ticker": ticker,
                "Classe": classe,
                "Preco_num": preco,
                "Liq_num": volume_financeiro,
                "Volume_num": volume,
            })

        if not candidatos:
            return aplicar_cotacoes_recentes()
        candidatos_df = pd.DataFrame(candidatos)
        for classe_id, cfg in CONFIG_CLASSES.items():
            if cfg.get("fonte") not in ("fii_b3", "etf_b3"):
                continue
            grupo = candidatos_df[candidatos_df["Classe"] == classe_id].copy()
            if grupo.empty:
                continue
            if cfg.get("fonte") == "fii_b3":
                filtros_nao_disponiveis = [
                    indicador
                    for indicador in ("DY", "PVP", "Vacancia")
                    if cfg.get("indicadores_prontos", {})
                    .get(indicador, {})
                    .get("filtro", {})
                    .get("ativo")
                ]
                if filtros_nao_disponiveis:
                    print(
                        "Brapi fallback FII: fundamentos não verificados: "
                        + ", ".join(filtros_nao_disponiveis)
                    )
            grupo["DY_num"] = float("nan")
            grupo["PVP_num"] = float("nan")
            grupo["Vacancia_num"] = float("nan")
            grupo["Cresc_num"] = float("nan")
            grupo["ROE_num"] = float("nan")
            grupo["Margem_num"] = float("nan")
            grupo["Div_PL_num"] = float("nan")
            grupo["PL_num"] = float("nan")
            grupo = aplicar_filtros_configuraveis(
                grupo,
                cfg,
                {
                    "Preco": "Preco_num",
                    "Liquidez": "Liq_num",
                    "Volume": "Volume_num",
                    "DY": "DY_num",
                    "PVP": "PVP_num",
                    "Vacancia": "Vacancia_num",
                },
                indicadores_ignorados=(
                    ("Liquidez", "DY", "PVP", "Vacancia")
                    if cfg.get("fonte") == "fii_b3"
                    else ("Liquidez",)
                ),
            )
            grupo = grupo.sort_values("Liq_num", ascending=False).head(cfg["top_n"] * 5)
            for _, linha in grupo.iterrows():
                ativos.append((
                    f"{linha['ticker']}.SA", classe_id, 0, "—", "—", "—",
                    "—", "—", "—", "—", "—", float(linha["Preco_num"]),
                ))
    except Exception as erro:
        print(f"Erro ao buscar ETFs e FIIs na brapi: {erro}")

    return aplicar_cotacoes_recentes()


def carregar_historico():
    if os.path.exists(ARQUIVO_HISTORICO):
        with open(ARQUIVO_HISTORICO, "r") as f:
            return json.load(f)
    return {}


def salvar_historico(historico):
    with open(ARQUIVO_HISTORICO, "w") as f:
        json.dump(historico, f, indent=2)


def enviar_telegram(mensagem, historico=None):
    url = "https://" + "api.telegram.org/bot" + TELEGRAM_TOKEN + "/sendMessage"
    texto_completo = (
        f"{mensagem}\n\n📊 [Abrir Tabela Completa em Tempo Real]({LINK_PAINEL})"
    )

    destinatarios = {str(CHAT_ID)}
    if historico and "INSCRITOS" in historico:
        for uid in historico["INSCRITOS"]:
            destinatarios.add(str(uid))

    sucesso = True
    for uid in destinatarios:
        payload = {
            "chat_id": uid,
            "text": texto_completo,
            "parse_mode": "Markdown",
            "disable_web_page_preview": True,
        }
        try:
            resp = requests.post(url, json=payload, timeout=15)
            if resp.status_code != 200:
                sucesso = False
                print(f"Erro Telegram para {uid} ({resp.status_code}): {resp.text}")
        except Exception as e:
            sucesso = False
            print(f"Erro ao conectar Telegram para {uid}: {e}")
    return sucesso


def obter_top_criptos_binance(top_n=35):
    urls = [
        f"{BINANCE_API_BASE_URL}/api/v3/ticker/24hr",
        f"{BINANCE_DATA_API_BASE_URL}/api/v3/ticker/24hr",
    ]
    resp = None
    erros = []

    for url in urls:
        try:
            resposta = requests.get(url, timeout=15)
            resposta.raise_for_status()
            dados = resposta.json()
            if not isinstance(dados, list):
                if isinstance(dados, dict):
                    erros.append(f"{url}: {dados.get('msg') or dados}")
                else:
                    erros.append(f"{url}: resposta JSON invalida")
                continue
            resp = dados
            break
        except (requests.RequestException, json.JSONDecodeError) as e:
            erros.append(f"{url}: {e}")

    if resp is None:
        raise RuntimeError(
            "Nao foi possivel obter a lista de tickers da Binance: " + " | ".join(erros)
        )

    ignorados = {
        "USDCUSDT",
        "FDUSDUSDT",
        "TUSDUSDT",
        "BUSDUSDT",
        "USDPUSDT",
        "DAIUSDT",
        "EURUSDT",
    }
    pares_validos = []

    for item in resp:
        if not isinstance(item, dict):
            continue
        simbolo = item.get("symbol")
        quote_volume = item.get("quoteVolume")
        last_price = item.get("lastPrice")
        if not isinstance(simbolo, str) or quote_volume is None or last_price is None:
            continue
        if simbolo.endswith("USDT") and simbolo not in ignorados:
            if not any(
                x in simbolo for x in ["UPUSDT", "DOWNUSDT", "BULLUSDT", "BEARUSDT"]
            ):
                try:
                    volume_usdt = float(quote_volume)
                    preco = float(last_price)
                except (TypeError, ValueError):
                    continue
                if (
                    math.isfinite(preco)
                    and math.isfinite(volume_usdt)
                    and preco > 0
                    and volume_usdt > 0
                ):
                    pares_validos.append((simbolo, volume_usdt, preco))

    pares_validos.sort(key=lambda x: x[1], reverse=True)
    return pares_validos[:top_n]


def obter_candles_binance(simbolo, intervalo, limite=250):
    url = f"{BINANCE_DATA_API_BASE_URL}/api/v3/klines"
    params = {"symbol": simbolo, "interval": intervalo, "limit": limite}
    resposta = requests.get(url, params=params, timeout=15)
    resposta.raise_for_status()
    dados = resposta.json()
    if not isinstance(dados, list):
        raise ValueError(f"Resposta inválida da Binance para {simbolo} ({intervalo}).")

    df = pd.DataFrame(
        dados,
        columns=[
            "open_time",
            "Open",
            "High",
            "Low",
            "Close",
            "Volume",
            "close_time",
            "quote_volume",
            "trades",
            "taker_base",
            "taker_quote",
            "ignore",
        ],
    )
    df["Close"] = df["Close"].astype(float)
    df["close_time"] = pd.to_datetime(df["close_time"], unit="ms")
    df = df.set_index("close_time")
    return df


def obter_dados_yf(ticker, periodo, intervalo):
    df = yf.download(
        ticker, period=periodo, interval=intervalo, progress=False, auto_adjust=True
    )
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df.dropna()


def obter_dados_b3(ticker_sa, range_brapi, intervalo):
    ticker_limpo = ticker_sa.replace(".SA", "")

    # 1. Tenta primeiro a API oficial da brapi.dev (dados da B3 com splits corrigidos)
    if BRAPI_TOKEN:
        try:
            url = "https://" + "brapi.dev" + f"/api/quote/{ticker_limpo}"
            params = {"range": range_brapi, "interval": intervalo, "token": BRAPI_TOKEN}
            resp = requests.get(url, params=params, timeout=15).json()
            resultados = resp.get("results", [])

            if resultados and "historicalDataPrice" in resultados[0]:
                hist = resultados[0]["historicalDataPrice"]
                df = pd.DataFrame(hist)
                if not df.empty and "close" in df.columns:
                    df = df.rename(
                        columns={
                            "open": "Open",
                            "high": "High",
                            "low": "Low",
                            "close": "Close",
                            "volume": "Volume",
                        }
                    )
                    df["date"] = pd.to_datetime(df["date"], unit="s")
                    df = df.set_index("date").sort_index()
                    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
                    minimo_barras = 2 if range_brapi == "5d" else 20
                    if len(df) >= minimo_barras:
                        return df
        except Exception as e:
            print(
                f"Aviso brapi histórico ({ticker_limpo}): {e} -> usando fallback yfinance"
            )

    # 2. Plano B automático: Yahoo Finance com saneamento anti-split
    periodo_yf = {
        "5d": "5d",
        "2y": "2y",
        "5y": "5y",
        "max": "max",
    }.get(range_brapi, "max")
    df = yf.download(
        ticker_sa,
        period=periodo_yf,
        interval=intervalo,
        progress=False,
        auto_adjust=True,
    )
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df.dropna()

    if len(df) > 10:
        retornos = df["Close"].pct_change()
        quebras = retornos[(retornos < -0.65) | (retornos > 1.50)]
        if not quebras.empty:
            df = df[df.index >= quebras.index[-1]]

    return df


def caminho_cache_historico(fonte, ticker):
    identificador = hashlib.sha256(
        f"{fonte}:{ticker}".encode("utf-8")
    ).hexdigest()
    return os.path.join(DIR_CACHE_MERCADO, "historicos", f"{identificador}.json")


def ler_cache_historico(fonte, ticker, data_referencia, preco_referencia):
    caminho = caminho_cache_historico(fonte, ticker)
    if not os.path.exists(caminho):
        return None, "ausente"
    try:
        with open(caminho, "r", encoding="utf-8") as arquivo:
            cache = json.load(arquivo)
        preco_cache = cache.get("preco_referencia")
        mesmo_preco = (
            preco_referencia is None and preco_cache is None
        ) or (
            preco_referencia is not None
            and preco_cache is not None
            and math.isclose(
                float(preco_referencia),
                float(preco_cache),
                rel_tol=1e-9,
                abs_tol=1e-8,
            )
        )
        if (
            cache.get("falha_ate", 0) > datetime.now(timezone.utc).timestamp()
            and mesmo_preco
        ):
            return None, "falha_cacheada"
        dados = cache.get("historico")
        historico = (
            pd.read_json(StringIO(dados), orient="table")
            if dados
            else pd.DataFrame()
        )
        if not historico.empty:
            historico.index = pd.to_datetime(historico.index)
            historico = historico.sort_index()
        if (
            not historico.empty
            and cache.get("data_referencia") == data_referencia
            and mesmo_preco
            and preco_referencia is not None
        ):
            return historico, "inalterado"
        return (historico if not historico.empty else None), "atualizar"
    except (OSError, ValueError, TypeError, KeyError) as erro:
        print(f"Cache de histórico inválido para {ticker}: {erro}")
        return None, "ausente"


def salvar_cache_historico(
    fonte, ticker, data_referencia, preco_referencia, historico, falha_ate=None
):
    caminho = caminho_cache_historico(fonte, ticker)
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    registro = {
        "data_referencia": data_referencia,
        "preco_referencia": preco_referencia,
        "falha_ate": falha_ate or 0,
        "historico": (
            historico.to_json(orient="table", date_format="iso")
            if historico is not None and not historico.empty
            else None
        ),
    }
    temporario = f"{caminho}.tmp"
    with open(temporario, "w", encoding="utf-8") as arquivo:
        json.dump(registro, arquivo, separators=(",", ":"))
    os.replace(temporario, caminho)


def mesclar_historicos(historico, atualizacao, max_barras):
    if atualizacao is None or atualizacao.empty:
        return historico
    if historico is None or historico.empty:
        combinado = atualizacao
    else:
        combinado = pd.concat([historico, atualizacao])
    combinado = combinado.sort_index()
    combinado = combinado.loc[~combinado.index.duplicated(keep="last")]
    return combinado.tail(max_barras)


def obter_historico_diario_cacheado(
    fonte,
    ticker,
    data_referencia,
    preco_referencia,
    buscar_completo,
    buscar_recente,
    max_barras=1300,
    minimo_barras=60,
    atualizar_volume=False,
):
    historico, estado = ler_cache_historico(
        fonte, ticker, data_referencia, preco_referencia
    )
    if estado == "inalterado" and not atualizar_volume:
        return historico
    if estado == "falha_cacheada":
        return None
    atualizacao = buscar_recente() if historico is not None else buscar_completo()
    if (
        atualizacao is None
        or atualizacao.empty
        or "Close" not in atualizacao.columns
    ):
        if historico is not None:
            print(f"Histórico recente indisponível para {ticker}; mantendo o cache.")
            return historico
        salvar_cache_historico(
            fonte,
            ticker,
            data_referencia,
            preco_referencia,
            None,
            datetime.now(timezone.utc).timestamp() + 6 * 60 * 60,
        )
        print(f"Sem histórico útil para {ticker}; nova tentativa após 6 horas.")
        return None
    historico = mesclar_historicos(historico, atualizacao, max_barras)
    historico = historico.dropna(subset=["Close"])
    if len(historico) < minimo_barras:
        salvar_cache_historico(
            fonte,
            ticker,
            data_referencia,
            preco_referencia,
            None,
            datetime.now(timezone.utc).timestamp() + 6 * 60 * 60,
        )
        print(f"Histórico insuficiente para {ticker}; nova tentativa após 6 horas.")
        return None
    salvar_cache_historico(
        fonte, ticker, data_referencia, preco_referencia, historico
    )
    return historico


def obter_candles_semanais_cacheados(simbolo, limite=250):
    caminho = caminho_cache_historico("binance_weekly", simbolo)
    agora = datetime.now(timezone.utc)
    if os.path.exists(caminho):
        try:
            with open(caminho, "r", encoding="utf-8") as arquivo:
                cache = json.load(arquivo)
            if cache.get("valido_ate", 0) > agora.timestamp():
                return pd.read_json(
                    StringIO(cache["historico"]), orient="table"
                )
        except (OSError, ValueError, TypeError, KeyError) as erro:
            print(f"Cache semanal inválido para {simbolo}: {erro}")

    historico = obter_candles_binance(simbolo, "1w", limite=limite)
    fechamento_semanal = agora.replace(
        hour=23, minute=59, second=59, microsecond=0
    ) + timedelta(days=(6 - agora.weekday()) % 7)
    if fechamento_semanal <= agora:
        fechamento_semanal += timedelta(days=7)
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    temporario = f"{caminho}.tmp"
    with open(temporario, "w", encoding="utf-8") as arquivo:
        json.dump({
            "valido_ate": fechamento_semanal.timestamp(),
            "historico": historico.to_json(orient="table", date_format="iso"),
        }, arquivo, separators=(",", ":"))
    os.replace(temporario, caminho)
    return historico


def detectar_divergencia_alta(
    df,
    janela,
    ordem,
    recencia_max_periodos,
    distancia_min_periodos,
    coluna_oscilador,
    tipos_aceitos,
):
    if len(df) < janela:
        return None
    if coluna_oscilador not in df.columns:
        return None

    recorte = df.tail(janela).copy()

    precos = recorte["Close"].values
    oscilador = recorte[coluna_oscilador].values

    fundos = []
    for i in range(ordem, len(recorte) - ordem):
        if pd.isna(precos[i]) or pd.isna(oscilador[i]):
            continue
        eh_fundo = True
        for k in range(1, ordem + 1):
            vizinhos = (precos[i - k], precos[i + k])
            if any(pd.isna(preco) for preco in vizinhos) or any(
                precos[i] > preco for preco in vizinhos
            ):
                eh_fundo = False
                break
        if eh_fundo:
            fundos.append((i, precos[i], oscilador[i]))

    if len(fundos) < 2:
        return None

    # Pega os dois fundos mais recentes (fundo1 = anterior, fundo2 = atual)
    idx1, preco1, rsi1 = fundos[-2]
    idx2, preco2, rsi2 = fundos[-1]

    # Garante que o último fundo seja recente e haja espaço entre os pivôs.
    if (
        (len(recorte) - 1 - idx2) > recencia_max_periodos
        or (idx2 - idx1) < distancia_min_periodos
    ):
        return None

    # 1. Divergência Clássica de Alta: Preço cai (fundo mais baixo), RSI sobe (fundo mais alto)
    if (
        "classica" in tipos_aceitos
        and preco2 <= preco1
        and rsi2 > rsi1
    ):
        return "Clássica"

    if (
        "oculta" in tipos_aceitos
        and preco2 > preco1
        and rsi2 < rsi1
    ):
        return "Oculta"

    return None


def detectar_divergencia_baixa(df, **opcoes):
    invertido = df.copy()
    invertido["Close"] = -invertido["Close"]
    coluna = opcoes["coluna_oscilador"]
    invertido[coluna] = 100 - invertido[coluna]
    return detectar_divergencia_alta(invertido, **opcoes)


def obter_fechamentos_tempo_grafico(df_sem, df_dia, timeframe):
    if timeframe == "1d":
        return df_dia["Close"]
    if timeframe == "1wk":
        return df_sem["Close"]
    if timeframe == "1mo":
        return df_sem["Close"].resample("ME").last().dropna()
    raise ValueError(f"Tempo gráfico não suportado: {timeframe}.")


def _obter_agora_fonte(fonte, agora=None):
    zona = (
        "UTC"
        if fonte == "cripto_binance"
        else "America/New_York"
        if fonte == "acoes_sp500"
        else "America/Sao_Paulo"
    )
    if agora is None:
        return datetime.now(ZoneInfo(zona))
    if agora.tzinfo is None:
        return agora.replace(tzinfo=ZoneInfo(zona))
    return agora.astimezone(ZoneInfo(zona))


def _periodo_fechado_agora(timeframe, fonte, agora):
    if fonte == "cripto_binance":
        if timeframe == "1wk":
            return agora.weekday() == 6 and (
                agora.hour,
                agora.minute,
                agora.second,
            ) >= (23, 59, 59)
        ultimo_dia = pd.Period(agora.date(), freq="M").end_time.date()
        return agora.date() > ultimo_dia or (
            agora.date() == ultimo_dia
            and (agora.hour, agora.minute, agora.second) >= (23, 59, 59)
        )

    hora_fechamento = 18 if fonte in ("acoes_b3", "fii_b3", "etf_b3") else 16
    apos_fechamento = (
        agora.hour,
        agora.minute,
        agora.second,
    ) >= (hora_fechamento, 0, 0)
    if timeframe == "1wk":
        return agora.weekday() > 4 or (agora.weekday() == 4 and apos_fechamento)

    ultimo_dia = pd.Period(agora.date(), freq="M").end_time.date()
    return agora.date() > ultimo_dia or (
        agora.date() == ultimo_dia
        and (agora.weekday() > 4 or apos_fechamento)
    )


def _remover_periodo_em_formacao(serie, timeframe, fonte, agora):
    if serie.empty or timeframe not in CFG_SINAIS_ENTRADA["timeframes_fechados"]:
        return serie

    ultimo_indice = pd.Timestamp(serie.index[-1])
    if fonte == "cripto_binance" and timeframe == "1wk":
        if ultimo_indice.tzinfo is None:
            ultimo_indice = ultimo_indice.tz_localize("UTC")
        else:
            ultimo_indice = ultimo_indice.tz_convert("UTC")
        periodo_em_formacao = ultimo_indice > pd.Timestamp(agora)
    else:
        periodo_atual = (
            pd.Timestamp(agora.date()).to_period("W-FRI")
            if timeframe == "1wk"
            else pd.Timestamp(agora.date()).to_period("M")
        )
        periodo_ultimo = ultimo_indice.to_period(
            "W-FRI" if timeframe == "1wk" else "M"
        )
        periodo_em_formacao = (
            periodo_ultimo == periodo_atual
            and not _periodo_fechado_agora(timeframe, fonte, agora)
        )

    return serie.iloc[:-1] if periodo_em_formacao else serie


def obter_fechamentos_sinal(df_sem, df_dia, timeframe, fonte, agora):
    if timeframe == "1d":
        return df_dia["Close"]

    semana = _remover_periodo_em_formacao(
        df_sem["Close"], "1wk", fonte, agora
    )
    if timeframe == "1wk":
        return semana
    if timeframe == "1mo":
        diario_mensal = df_dia["Close"].resample("ME").last().dropna()
        semanal_mensal = semana.resample("ME").last().dropna()
        janela_divergencia = CFG_SINAIS_ENTRADA[
            "divergencia_rsi"
        ]["janela_por_tempo"]["1mo"]
        mes = (
            diario_mensal
            if len(diario_mensal) >= janela_divergencia
            or len(semanal_mensal) <= len(diario_mensal)
            else semanal_mensal
        )
        return _remover_periodo_em_formacao(mes, "1mo", fonte, agora)
    raise ValueError(f"Tempo gráfico não suportado para sinal: {timeframe}.")


def obter_fechamentos_diarios_confirmados(serie, fonte, agora):
    if serie.empty:
        return serie

    ultimo_indice = pd.Timestamp(serie.index[-1])
    if fonte == "cripto_binance":
        if ultimo_indice.tzinfo is None:
            ultimo_indice = ultimo_indice.tz_localize("UTC")
        else:
            ultimo_indice = ultimo_indice.tz_convert("UTC")
        em_formacao = ultimo_indice > pd.Timestamp(agora)
    else:
        zona = (
            "America/New_York"
            if fonte == "acoes_sp500"
            else "America/Sao_Paulo"
        )
        data_indice = (
            ultimo_indice.tz_convert(zona).date()
            if ultimo_indice.tzinfo is not None
            else ultimo_indice.date()
        )
        hora_fechamento = 16 if fonte == "acoes_sp500" else 18
        mercado_fechado = (
            agora.hour,
            agora.minute,
            agora.second,
        ) >= (hora_fechamento, 0, 0)
        em_formacao = data_indice == agora.date() and not mercado_fechado

    return serie.iloc[:-1] if em_formacao else serie


def calcular_metricas_sinal(serie):
    if serie.empty:
        return None

    rsi = RSIIndicator(close=serie, window=RSI_PERIODO).rsi()
    rsi_media = rsi.rolling(window=RSI_PERIODO).mean()
    stoch = StochRSIIndicator(
        close=serie,
        window=RSI_PERIODO,
        smooth1=K_SUAVIZACAO,
        smooth2=D_SUAVIZACAO,
    )
    k = stoch.stochrsi_k() * 100
    d = stoch.stochrsi_d() * 100

    def numero_finito(valor):
        if pd.isna(valor):
            return None
        valor = float(valor)
        return valor if math.isfinite(valor) else None

    return {
        "rsi_atual": numero_finito(rsi.iloc[-1]),
        "rsi_anterior": numero_finito(rsi.iloc[-2]) if len(rsi) > 1 else None,
        "k_atual": numero_finito(k.iloc[-1]),
        "k_anterior": numero_finito(k.iloc[-2]) if len(k) > 1 else None,
        "d_atual": numero_finito(d.iloc[-1]),
        "d_anterior": numero_finito(d.iloc[-2]) if len(d) > 1 else None,
        "rsi_media_atual": numero_finito(rsi_media.iloc[-1]),
        "rsi_serie": rsi,
    }


def formatar_valor_sinal(valor):
    return f"{valor:.1f}".replace(".", ",") if valor is not None else "n/d"


def mensagens_contexto_status(contexto, classe_id=None):
    modelos = CFG_SINAIS_ENTRADA["mensagens"]["status"]
    valores = contexto["valores"]

    def formatar(chave, **extras):
        return modelos[chave].format_map({**valores, **extras})

    mensal = " ou ".join(formatar(chave) for chave in contexto["mensal"])
    semanal = " ou ".join(formatar(chave) for chave in contexto["semanal"])
    gatilho = " ou ".join(formatar(chave) for chave in contexto["gatilho"])
    filtros = contexto.get("filtros")
    if filtros is None or classe_id is None:
        texto_filtros = formatar("filtros_sem_dados")
    elif not filtros:
        texto_filtros = formatar("filtros_vazios")
    else:
        detalhes = [
            formatar(
                "filtro_com_preco" if "preco" in item else "filtro",
                indicador=item.get("rotulo") or metadados_indicador(classe_id, item["indicador"], True)["rotulo"],
                valor=str(item["valor"]),
                regra=formatar_regra_configurada(item["regra"]),
                preco=str(item.get("preco", "")),
            )
            for item in filtros
        ]
        texto_filtros = formatar("filtros", filtros="; ".join(detalhes))
    return {
        "filtros": texto_filtros,
        "mensal": formatar("mensal", motivos=mensal),
        "semanal": formatar("semanal", motivos=semanal),
        "trava": formatar("trava" if contexto["trava_ativa"] else "trava_desativada"),
        "gatilho": (
            formatar("gatilho_ativo", motivos=gatilho)
            if gatilho else formatar("gatilho_aguardando")
        ),
    }


def explicar_contexto_status(contexto, classe_id=None):
    return " ".join(mensagens_contexto_status(contexto, classe_id).values())


def detectar_cruzamento_srsi(k_anterior, d_anterior, k_atual, d_atual):
    valores = (k_anterior, d_anterior, k_atual, d_atual)
    if any(valor is None or pd.isna(valor) for valor in valores):
        return None
    if k_anterior <= d_anterior and k_atual > d_atual:
        return "alta"
    if k_anterior >= d_anterior and k_atual < d_atual:
        return "baixa"
    return None


def ultimo_cruzamento_srsi(k, d):
    for indice in range(len(k) - 1, 0, -1):
        direcao = detectar_cruzamento_srsi(
            k.iloc[indice - 1], d.iloc[indice - 1],
            k.iloc[indice], d.iloc[indice],
        )
        if direcao:
            return f"{direcao}@{len(k) - 1 - indice}"
    return "sem_cruzamento"


def obter_faixa_visual_sinal(familia, valor):
    if valor is None:
        return None
    return next(
        (
            faixa
            for faixa in CFG_SINAIS_ENTRADA["visualizacao_indicadores"][
                familia
            ]
            if valor <= faixa["maximo"]
        ),
        None,
    )


def formatar_valor_sinal_markdown(familia, metadados, valor):
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return valor
    if not math.isfinite(numero):
        return valor

    faixa = obter_faixa_visual_sinal(familia, numero)
    if faixa is None:
        return valor
    ajuda = CFG_SINAIS_ENTRADA["mensagens"]["faixa_indicador"].format_map({**faixa, "valor": valor})
    return (
        f'<span title="{escape(ajuda, quote=True)}">'
        f"{escape(faixa['icone'])} {escape(str(valor))}</span>"
    )


def avaliar_sinal_entrada(df_sem, df_dia, classe_id, agora=None):
    fonte = CONFIG_CLASSES[classe_id]["fonte"]
    agora = _obter_agora_fonte(fonte, agora)
    timeframes = {
        "diario": "1d",
        "semanal": "1wk",
        "mensal": "1mo",
    }
    series = {
        nome: obter_fechamentos_sinal(
            df_sem, df_dia, timeframe, fonte, agora
        )
        for nome, timeframe in timeframes.items()
    }
    series["semanal"] = df_sem["Close"]
    metricas = {
        nome: calcular_metricas_sinal(serie)
        for nome, serie in series.items()
    }

    mensal = metricas["mensal"]
    semanal = metricas["semanal"]
    diario = metricas["diario"]
    estrutura = CFG_SINAIS_ENTRADA["estrutura_mensal"]
    oportunidade = CFG_SINAIS_ENTRADA["oportunidade_semanal"]
    config_divergencia = CFG_SINAIS_ENTRADA["divergencia_rsi"]
    trava = CFG_SINAIS_ENTRADA["trava_diaria"]
    gatilho = CFG_SINAIS_ENTRADA["gatilho_diario"]

    divergencias = {}
    divergencias_baixa = {}
    for nome, timeframe in (
        ("mensal", "1mo"),
        ("semanal", "1wk"),
        ("diario", "1d"),
    ):
        serie_divergencia = series[nome]
        estado_divergencia = metricas[nome]
        if timeframe == "1wk":
            serie_divergencia = obter_fechamentos_sinal(
                df_sem, df_dia, timeframe, fonte, agora
            )
            estado_divergencia = calcular_metricas_sinal(serie_divergencia)
        elif timeframe == "1d":
            serie_divergencia = obter_fechamentos_diarios_confirmados(
                serie_divergencia, fonte, agora
            )
            estado_divergencia = calcular_metricas_sinal(serie_divergencia)
        divergencias[timeframe] = None
        if estado_divergencia is None:
            continue
        dados = pd.DataFrame({"Close": serie_divergencia})
        dados["rsi"] = estado_divergencia["rsi_serie"]
        opcoes_divergencia = {
            "janela": config_divergencia["janela_por_tempo"][timeframe],
            "ordem": config_divergencia["ordem_pivo"],
            "recencia_max_periodos": config_divergencia[
                "recencia_max_periodos_por_tempo"
            ][timeframe],
            "distancia_min_periodos": config_divergencia[
                "distancia_min_periodos"
            ],
            "coluna_oscilador": "rsi",
            "tipos_aceitos": config_divergencia["tipos_aceitos"],
        }
        divergencias[timeframe] = detectar_divergencia_alta(
            dados, **opcoes_divergencia
        )
        if timeframe in ("1wk", "1d"):
            divergencias_baixa[timeframe] = detectar_divergencia_baixa(
                dados, **opcoes_divergencia
            )

    div_1m = divergencias["1mo"]
    div_1w = divergencias["1wk"]
    div_1d = divergencias["1d"]
    mensal_rsi = bool(
        mensal
        and mensal["rsi_atual"] is not None
        and mensal["rsi_atual"] >= estrutura["rsi_minimo"]
    )
    mensal_srsi = bool(
        mensal and mensal["k_atual"] is not None
        and mensal["k_atual"] <= estrutura["srsi_k_maximo"]
    )
    estrutura_aprovada = mensal_rsi or mensal_srsi or bool(
        estrutura["usar_divergencia"] and div_1m
    )
    motivos_janela_semanal = []
    if (
        div_1m
        and "1mo" in oportunidade["divergencias_aceitas"]
    ):
        motivos_janela_semanal.append("semanal_div_mensal")
    if (
        div_1w
        and "1wk" in oportunidade["divergencias_aceitas"]
    ):
        motivos_janela_semanal.append("semanal_div_semanal")
    if (
        oportunidade["usar_rsi"]
        and semanal
        and semanal["rsi_atual"] is not None
        and semanal["rsi_atual"] <= oportunidade["rsi_maximo"]
    ):
        motivos_janela_semanal.append("semanal_rsi")
    fundo_semanal = bool(
        oportunidade["usar_srsi"] and semanal
        and semanal["k_atual"] is not None
        and semanal["rsi_atual"] is not None
        and semanal["k_atual"] <= oportunidade["srsi_k_maximo"]
        and oportunidade["rsi_fundo_minimo"] <= semanal["rsi_atual"]
        <= oportunidade["rsi_fundo_maximo"]
    )
    if fundo_semanal:
        motivos_janela_semanal.append("semanal_fundo")
    janela_semanal_aprovada = bool(motivos_janela_semanal)

    diario_nao_esticar = bool(
        not trava["ativa"]
        or (
            diario
            and diario["k_atual"] is not None
            and diario["k_atual"] < trava["srsi_k_maximo"]
        )
    )
    cruzamento_diario = bool(
        diario
        and detectar_cruzamento_srsi(
            diario["k_anterior"], diario["d_anterior"],
            diario["k_atual"], diario["d_atual"],
        ) == "alta"
    )
    gatilho_cruzamento = bool(
        gatilho["usar_cruzamento"]
        and cruzamento_diario
        and diario["k_atual"] <= gatilho["srsi_k_maximo"]
        and semanal and semanal["k_atual"] is not None
        and semanal["k_atual"] <= oportunidade["srsi_k_maximo"]
    )
    gatilho_semanal = bool(
        semanal
        and detectar_cruzamento_srsi(
            semanal["k_anterior"], semanal["d_anterior"],
            semanal["k_atual"], semanal["d_atual"],
        ) == "alta"
        and semanal["k_anterior"] <= CFG_SINAIS_ENTRADA["gatilho_semanal"]["srsi_k_anterior_maximo"]
        and semanal["rsi_atual"] is not None
        and semanal["rsi_anterior"] is not None
        and semanal["rsi_atual"] > semanal["rsi_anterior"]
    )
    gatilho_divergencia = bool(gatilho["usar_divergencia"] and div_1w and div_1d)
    compra = (
        estrutura_aprovada
        and janela_semanal_aprovada
        and diario_nao_esticar
        and (gatilho_semanal or gatilho_cruzamento or gatilho_divergencia)
    )
    aguardando_gatilho = (
        estrutura_aprovada
        and janela_semanal_aprovada
        and diario_nao_esticar
        and not compra
        and semanal
        and semanal["k_atual"] is not None
        and semanal["d_atual"] is not None
        and semanal["k_atual"] <= semanal["d_atual"]
        and diario
        and all(diario[chave] is not None for chave in (
            "k_atual", "d_atual", "k_anterior", "d_anterior"
        ))
        and not (cruzamento_diario and diario["k_atual"] <= gatilho["srsi_k_maximo"])
    )
    motivos_mensais = []
    if mensal_rsi:
        motivos_mensais.append("mensal_rsi")
    if mensal_srsi:
        motivos_mensais.append("mensal_srsi")
    if div_1m and estrutura["usar_divergencia"]:
        motivos_mensais.append("mensal_divergencia")
    motivos_gatilho = []
    modelos_gatilho = []
    if gatilho_semanal:
        motivos_gatilho.append("ignição semanal com RSI em alta")
        modelos_gatilho.append("gatilho_semanal")
    if gatilho_cruzamento:
        motivos_gatilho.append("cruzamento diário com K semanal ≤ 20")
        modelos_gatilho.append("gatilho_diario")
    if gatilho_divergencia:
        motivos_gatilho.append("divergências semanal e diária")
        modelos_gatilho.append("gatilho_divergencia")

    def numero(estado, chave):
        valor = (estado or {}).get(chave)
        return str(float(valor)).replace(".", ",") if valor is not None else "n/d"

    contexto = {
        "versao": 1,
        "mensal": motivos_mensais,
        "semanal": motivos_janela_semanal,
        "gatilho": modelos_gatilho,
        "trava_ativa": trava["ativa"],
        "valores": {
            "rsi_mensal": numero(mensal, "rsi_atual"),
            "k_mensal": numero(mensal, "k_atual"),
            "rsi_semanal": numero(semanal, "rsi_atual"),
            "rsi_semanal_anterior": numero(semanal, "rsi_anterior"),
            "k_semanal": numero(semanal, "k_atual"),
            "d_semanal": numero(semanal, "d_atual"),
            "k_semanal_anterior": numero(semanal, "k_anterior"),
            "d_semanal_anterior": numero(semanal, "d_anterior"),
            "k_diario": numero(diario, "k_atual"),
            "d_diario": numero(diario, "d_atual"),
            "k_diario_anterior": numero(diario, "k_anterior"),
            "d_diario_anterior": numero(diario, "d_anterior"),
            "div_mensal": div_1m or "não",
            "div_semanal": div_1w or "não",
            "div_diaria": div_1d or "não",
            "limite_rsi_mensal": str(estrutura["rsi_minimo"]),
            "limite_k_mensal": str(estrutura["srsi_k_maximo"]),
            "limite_rsi_semanal": str(oportunidade["rsi_maximo"]),
            "limite_k_semanal": str(oportunidade["srsi_k_maximo"]),
            "rsi_fundo_minimo": str(oportunidade["rsi_fundo_minimo"]),
            "rsi_fundo_maximo": str(oportunidade["rsi_fundo_maximo"]),
            "limite_trava": str(trava["srsi_k_maximo"]),
            "limite_k_diario": str(gatilho["srsi_k_maximo"]),
            "limite_k_anterior": str(CFG_SINAIS_ENTRADA["gatilho_semanal"]["srsi_k_anterior_maximo"]),
        },
    }

    def valor_coluna(estado, chave):
        valor = estado.get(chave) if estado else None
        return round(valor, 1) if valor is not None else "—"

    colunas = {
        "RSI_Dia": valor_coluna(diario, "rsi_atual"),
        "RSI_D_Media": valor_coluna(diario, "rsi_media_atual"),
        "SRSI_K_Dia": valor_coluna(diario, "k_atual"),
        "SRSI_D_Dia": valor_coluna(diario, "d_atual"),
        "RSI_Sem": valor_coluna(semanal, "rsi_atual"),
        "SRSI_K_Sem": valor_coluna(semanal, "k_atual"),
        "SRSI_D_Sem": valor_coluna(semanal, "d_atual"),
        "RSI_Mes": valor_coluna(mensal, "rsi_atual"),
        "SRSI_K_Mes": valor_coluna(mensal, "k_atual"),
        "SRSI_D_Mes": valor_coluna(mensal, "d_atual"),
        "Divergencia_Mes": div_1m or "—",
        "Divergencia_Sem": div_1w or "—",
        "Divergencia_Dia": div_1d or "—",
        "Divergencias_Baixa": divergencias_baixa,
        "Detalhes_Status": json.dumps(contexto, ensure_ascii=False, separators=(",", ":"))
        if compra or aguardando_gatilho else "",
        "Gatilhos_Ativos": motivos_gatilho if compra else [],
        "Status": CFG_SINAIS_ENTRADA["rotulos"][
            "compra_mtf" if compra
            else "aguardando_gatilho" if aguardando_gatilho
            else "sem_sinal"
        ],
    }
    explicacao = explicar_contexto_status(contexto) if compra else ""
    return colunas, explicacao


def calcular_indicadores_criados(df_sem, df_dia, cfg_classe, preco):
    valores = {}
    cruzamentos = {}
    aprovados = True
    for indicador in cfg_classe.get("indicadores_criados", []):
        periodo = indicador["periodo"]
        timeframe = indicador["timeframe"]
        fechamentos = obter_fechamentos_tempo_grafico(df_sem, df_dia, timeframe)
        tipo = indicador["tipo"]
        valor = None
        if len(fechamentos) >= periodo:
            if tipo == "EMA":
                serie = EMAIndicator(close=fechamentos, window=periodo).ema_indicator()
            elif tipo == "RSI":
                serie = RSIIndicator(close=fechamentos, window=periodo).rsi()
            elif tipo == "SRSI":
                stoch = StochRSIIndicator(
                    close=fechamentos,
                    window=periodo,
                    smooth1=K_SUAVIZACAO,
                    smooth2=D_SUAVIZACAO,
                )
                serie = stoch.stochrsi_k() * 100
                linha_d = stoch.stochrsi_d() * 100
                if (
                    len(serie) >= 2
                    and pd.notna(serie.iloc[-1])
                    and pd.notna(linha_d.iloc[-1])
                ):
                    cruzamentos[indicador["id"]] = ultimo_cruzamento_srsi(
                        serie, linha_d
                    )
            else:
                raise ValueError(f"Indicador calculado não suportado: {tipo}.")
            calculado = serie.iloc[-1]
            if pd.notna(calculado):
                valor = float(calculado)
        valores[indicador["id"]] = valor
        if not avaliar_regra(valor, indicador.get("filtro"), preco):
            aprovados = False
    return valores, aprovados, cruzamentos


def obter_condicoes_indicador(indicador, sinais, condicoes_internas):
    condicoes = []
    mensagens = CFG_SINAIS_ENTRADA["mensagens"]

    def adicionar_divergencia(tipo, direcao, icone):
        identificador = "classica" if tipo == "Clássica" else "oculta"
        ajuda = mensagens["divergencia"].format(
            tipo=tipo, direcao=direcao,
            explicacao=mensagens["divergencias"][f"{direcao}_{identificador}"],
        )
        condicoes.append((f"{icone} {tipo}", ajuda))

    timeframe = indicador["timeframe"]
    if (
        indicador["tipo"] == "RSI"
        and indicador["periodo"] == RSI_PERIODO
        and timeframe in ("1wk", "1d")
    ):
        divergencia = sinais.get(
            "Divergencia_Sem" if timeframe == "1wk" else "Divergencia_Dia"
        )
        if isinstance(divergencia, str) and divergencia in ("Clássica", "Oculta"):
            adicionar_divergencia(divergencia, "alta", "🔀⬆️")
        divergencia_baixa = condicoes_internas.get(f"div_{timeframe}")
        if divergencia_baixa in ("Clássica", "Oculta"):
            adicionar_divergencia(divergencia_baixa, "baixa", "🔀⬇️")
    if indicador["tipo"] == "SRSI":
        cruzamento = condicoes_internas.get(indicador["id"])
        correspondencia = re.fullmatch(
            r"(alta|baixa)(?:@(\d+))?", cruzamento or ""
        )
        if correspondencia:
            direcao, distancia = correspondencia.groups()
            distancia = int(distancia or 0)
            quando = (
                mensagens["cruzamento_agora"] if distancia == 0
                else mensagens["cruzamento_passado"].format(
                    quantidade=distancia, unidade="candle" if distancia == 1 else "candles"
                )
            )
            icone = "🟢⬆️" if direcao == "alta" else "🔴⬇️"
            ajuda = mensagens["cruzamento"].format(
                direcao=direcao, quando=quando,
                explicacao=mensagens["cruzamentos"][direcao],
            )
            condicoes.append((f"{icone} {'atual' if distancia == 0 else str(distancia) + 'c'}", ajuda))
        elif cruzamento == "sem_cruzamento":
            condicoes.append(("◌", mensagens["cruzamentos"]["sem_cruzamento"]))
    return condicoes


def ler_condicoes_indicadores(valor):
    if not isinstance(valor, str):
        return {}
    condicoes = {}
    for entrada in valor.split(";"):
        identificador, separador, direcao = entrada.partition(":")
        if separador and (
            re.fullmatch(r"(alta|baixa)(?:@\d+)?", direcao)
            or direcao in ("sem_cruzamento", "Clássica", "Oculta")
        ):
            condicoes[identificador] = direcao
    return condicoes


def rotulo_ema(ema):
    metadados = CFG_INDICADORES.get("EMA", CONFIG_PADRAO["indicadores"]["EMA"])
    tempos = metadados.get("tempos_graficos", TEMPOS_GRAFICOS_EMA)
    timeframe = tempos.get(ema["timeframe"], TEMPOS_GRAFICOS_EMA[ema["timeframe"]])
    rotulo = metadados.get("rotulo", "EMA")
    return f"{rotulo} {ema['periodo']} {timeframe['abreviatura']}"


def descricao_ema(ema):
    metadados = CFG_INDICADORES.get("EMA", CONFIG_PADRAO["indicadores"]["EMA"])
    tempos = metadados.get("tempos_graficos", TEMPOS_GRAFICOS_EMA)
    timeframe = tempos.get(ema["timeframe"], TEMPOS_GRAFICOS_EMA[ema["timeframe"]])
    descricao = metadados.get("descricao", "Média móvel exponencial.")
    return (
        f"{descricao} Calculada com {ema['periodo']} períodos no gráfico "
        f"{timeframe['rotulo']}. O filtro compara a cotação atual com essa média."
    )


def converter_valor_indicador(info, nome):
    valor = info.get(f"{nome}_num")
    if valor is not None:
        try:
            return float(valor)
        except (TypeError, ValueError):
            return None
    bruto = info.get(nome)
    if bruto is None or str(bruto).strip() in ("", "—", "-"):
        return None
    correspondencia = re.search(r"[+-]?\d+(?:[.,]\d+)?", str(bruto))
    if not correspondencia:
        return None
    try:
        return float(correspondencia.group(0).replace(",", "."))
    except ValueError:
        return None


def calcular_liquidez_media(df_dia, periodo, timeframe, fonte):
    if "quote_volume" in df_dia.columns:
        financeiro = pd.to_numeric(df_dia["quote_volume"], errors="coerce")
    elif {"Close", "Volume"}.issubset(df_dia.columns):
        financeiro = (
            pd.to_numeric(df_dia["Close"], errors="coerce")
            * pd.to_numeric(df_dia["Volume"], errors="coerce")
        )
    else:
        return None

    if financeiro.empty:
        return None
    financeiro = financeiro.where(financeiro.map(math.isfinite) & (financeiro >= 0))
    if timeframe in ("1wk", "1mo"):
        inicio = financeiro.index.min().normalize()
        frequencia = (
            "W-SUN" if fonte == "cripto_binance" else "W-FRI"
        ) if timeframe == "1wk" else "ME"
        grupos = financeiro.resample(frequencia)
        financeiro = grupos.sum(min_count=1).where(grupos.count() == grupos.size())
        if timeframe == "1wk":
            primeiro_dia = inicio - pd.Timedelta(days=inicio.weekday())
        else:
            primeiro_dia = inicio.replace(day=1)
            if fonte != "cripto_binance":
                while primeiro_dia.weekday() >= 5:
                    primeiro_dia += pd.Timedelta(days=1)
        if inicio > primeiro_dia:
            financeiro = financeiro.iloc[1:]
    elif timeframe != "1d":
        raise ValueError(f"Tempo gráfico inválido para liquidez: {timeframe}.")

    ultimos = financeiro.tail(periodo)
    if len(ultimos) < periodo or ultimos.isna().any():
        return None
    resultado = float(ultimos.mean())
    return resultado if math.isfinite(resultado) else None


def avaliar_ativo_mtf(
    df_sem, df_dia, info, historico, hoje_str, hora_atual, permitir_alerta=True
):
    if df_sem.empty or len(df_dia) < 2:
        return None

    cfg_classe = CONFIG_CLASSES[info["classe"]]
    alertas_ativos = historico.setdefault("SINAIS_ATIVOS", {})
    chave_alerta = f"{info['classe']}:{info['nome']}"
    preco = float(df_dia["Close"].iloc[-1])
    preco_fmt = info["fmt_preco"](preco)
    meta_liquidez = CFG_INDICADORES["prontos"]["Liquidez"]
    config_liquidez = cfg_classe.get("indicadores_prontos", {}).get("Liquidez")
    periodo_liquidez = (
        config_liquidez["periodo"] if config_liquidez
        else meta_liquidez["periodo"]["padrao"]
    )
    tempo_liquidez = config_liquidez["timeframe"] if config_liquidez else "1d"
    liquidez = calcular_liquidez_media(
        df_dia, periodo_liquidez, tempo_liquidez, cfg_classe["fonte"]
    )
    unidade = meta_liquidez["timeframes"][tempo_liquidez]["unidade"]
    moeda = meta_liquidez["unidade_por_fonte"][cfg_classe["fonte"]].split("/")[0]
    texto_liquidez = (
        f"{moeda} {liquidez:,.2f}/{unidade}" if liquidez is not None else "—"
    )
    if liquidez is None:
        print(
            f"Liquidez indisponível para {info['nome']}: dados insuficientes "
            f"para {periodo_liquidez} períodos em {tempo_liquidez}."
        )
    info = {
        **info,
        "liquidez_num": liquidez,
        "liquidez": texto_liquidez,
        "extra_label": f"Liquidez média {periodo_liquidez} {tempo_liquidez}",
        "extra_valor": texto_liquidez,
    }
    valores_criados, indicadores_criados_aprovados, cruzamentos = (
        calcular_indicadores_criados(df_sem, df_dia, cfg_classe, preco)
    )
    if not indicadores_criados_aprovados:
        alertas_ativos.pop(chave_alerta, None)
        return None
    valores_prontos = {
        "Preco": preco,
        "Liquidez": converter_valor_indicador(info, "liquidez"),
        "DY": converter_valor_indicador(info, "dy"),
        "PL": converter_valor_indicador(info, "pl"),
        "PVP": converter_valor_indicador(info, "pvp"),
        "Vacancia": converter_valor_indicador(info, "vacancia"),
        "Cresc_Receita": converter_valor_indicador(info, "cresc_receita"),
        "ROE": converter_valor_indicador(info, "roe"),
        "Margem": converter_valor_indicador(info, "margem"),
        "Div_PL": converter_valor_indicador(info, "div_pl"),
        "Volume": converter_valor_indicador(info, "volume"),
    }
    for identificador, estado in cfg_classe.get("indicadores_prontos", {}).items():
        regra = estado.get("filtro", {})
        if regra.get("ativo") and not avaliar_regra(
            valores_prontos.get(identificador), regra, preco
        ):
            alertas_ativos.pop(chave_alerta, None)
            return None

    sinais_entrada, explicacao_sinal = avaliar_sinal_entrada(
        df_sem, df_dia, info["classe"]
    )
    divergencias_baixa = sinais_entrada.pop("Divergencias_Baixa")
    gatilhos = sinais_entrada.pop("Gatilhos_Ativos", [])
    status = sinais_entrada["Status"]
    if status == CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"]:
        alertas_ativos.pop(chave_alerta, None)
        return None
    if status != CFG_SINAIS_ENTRADA["rotulos"]["compra_mtf"]:
        alertas_ativos.pop(chave_alerta, None)
    detalhes = sinais_entrada.get("Detalhes_Status", "")
    if detalhes.startswith("{"):
        contexto = json.loads(detalhes)

        def registrar_filtro(identificador, valor, regra):
            item = {
                "indicador": identificador,
                "rotulo": metadados_indicador(info["classe"], identificador, True)["rotulo"],
                "valor": float(valor),
                "regra": regra,
            }
            if regra["operador"] in ("price_above", "price_below"):
                item["preco"] = float(preco)
            return item

        contexto["filtros"] = [
            registrar_filtro(identificador, valores_prontos[identificador], estado["filtro"])
            for identificador, estado in cfg_classe.get("indicadores_prontos", {}).items()
            if estado.get("filtro", {}).get("ativo")
        ] + [
            registrar_filtro(indicador["id"], valores_criados[indicador["id"]], indicador["filtro"])
            for indicador in cfg_classe.get("indicadores_criados", [])
            if indicador.get("filtro", {}).get("ativo")
        ]
        sinais_entrada["Detalhes_Status"] = json.dumps(
            contexto, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        )
        if status == CFG_SINAIS_ENTRADA["rotulos"]["compra_mtf"]:
            explicacao_sinal = explicar_contexto_status(contexto, info["classe"])

    if (
        permitir_alerta
        and status == CFG_SINAIS_ENTRADA["rotulos"]["compra_mtf"]
        and any(gatilho not in alertas_ativos.get(chave_alerta, []) for gatilho in gatilhos)
    ):
        nome_classe = cfg_classe.get("nome", info["classe"])
        linha_dy = (
            f"• *Dividend Yield (12m):* {info.get('dy', '—')}\n"
            if info.get("dy", "—") != "—"
            else ""
        )
        linhas_fundamentais = "".join(
            f"• *{rotulo}:* {info.get(chave, '—')}\n"
            for chave, rotulo in (
                ("pl", "P/L"),
                ("pvp", "P/VP"),
                ("vacancia", "Vacância"),
            )
            if info.get(chave, "—") != "—"
        )
        msg = (
            f"{info['emoji']} *SINAL DE ENTRADA [{nome_classe.upper()}] ({hora_atual})*\n"
            f"📌 *Sinal:* {status}\n"
            f"*Ativo:* {info['nome']} | *Cotação:* {preco_fmt}\n"
            f"*Motivo:* {explicacao_sinal}\n"
            f"{linha_dy}{linhas_fundamentais}"
            f"*{info['extra_label']}:* {info['extra_valor']}"
            f"{' ✅' if liquidez is not None else ''}"
        )
        if enviar_telegram(msg, historico):
            alertas_ativos[chave_alerta] = gatilhos
    elif status == CFG_SINAIS_ENTRADA["rotulos"]["compra_mtf"] and chave_alerta in alertas_ativos:
        alertas_ativos[chave_alerta] = [
            gatilho for gatilho in alertas_ativos[chave_alerta] if gatilho in gatilhos
        ]

    registro = {
        "Classe": info["classe"],
        "Ativo": info["nome"],
        "Preco": preco_fmt,
        "DY": info.get("dy", "—"),
        "PL": info.get("pl", "—"),
        "PVP": info.get("pvp", "—"),
        "Vacancia": info.get("vacancia", "—"),
        "Liquidez": info.get("liquidez", "—"),
        "Cresc_Receita": info.get("cresc_receita", "—"),
        "ROE": info.get("roe", "—"),
        "Margem": info.get("margem", "—"),
        "Div_PL": info.get("div_pl", "—"),
        **sinais_entrada,
        "Condicoes_Indicadores": ";".join(
            [
                f"{identificador}:{direcao}"
                for identificador, direcao in cruzamentos.items()
            ]
            + [
                f"div_{timeframe}:{divergencia}"
                for timeframe, divergencia in divergencias_baixa.items()
                if divergencia
            ]
        ),
        "Parametros_Liquidez": f"{periodo_liquidez}:{tempo_liquidez}",
        "_ranking": {**valores_prontos, **valores_criados},
    }
    for indicador in cfg_classe.get("indicadores_criados", []):
        valor = valores_criados[indicador["id"]]
        registro[indicador["id"]] = (
            info["fmt_preco"](valor)
            if valor is not None and indicador["tipo"] == "EMA"
            else f"{valor:.1f}" if valor is not None else "—"
        )
    for identificador in cfg_classe.get("indicadores_prontos", {}):
        valor = valores_prontos.get(identificador)
        if identificador == "Preco":
            registro[identificador] = preco_fmt
        elif identificador == "Liquidez":
            registro[identificador] = info.get("liquidez", "—")
        elif identificador == "DY":
            registro[identificador] = info.get("dy", "—")
        elif identificador == "PL":
            registro[identificador] = info.get("pl", "—")
        elif identificador == "PVP":
            registro[identificador] = info.get("pvp", "—")
        elif identificador == "Vacancia":
            registro[identificador] = info.get("vacancia", "—")
        elif identificador == "Cresc_Receita":
            registro[identificador] = info.get("cresc_receita", "—")
        elif identificador == "ROE":
            registro[identificador] = info.get("roe", "—")
        elif identificador == "Margem":
            registro[identificador] = info.get("margem", "—")
        elif identificador == "Div_PL":
            registro[identificador] = info.get("div_pl", "—")
        elif identificador == "Volume":
            registro[identificador] = info.get("volume", "—")
        else:
            registro[identificador] = f"{valor:.2f}" if valor is not None else "—"
    return registro


def selecionar_registros_painel(registros, limite, ranking=()):
    rotulos = CFG_SINAIS_ENTRADA["rotulos"]
    destaques = {rotulos["compra_mtf"], rotulos["aguardando_gatilho"]}
    if any(item["indicador"] == "Liquidez" for item in ranking):
        registros = list(registros)
        for item in reversed(ranking):
            identificador = item["indicador"]
            inverso = item["direcao"] == "desc"

            def chave(registro):
                valor = registro.get("_ranking", {}).get(identificador)
                if not isinstance(valor, Real) or not math.isfinite(valor):
                    return (1, 0)
                return (0, -valor if inverso else valor)

            registros.sort(key=chave)
    return [
        registro
        for indice, registro in enumerate(registros)
        if indice < limite or registro["Status"] in destaques
    ]


def coletar_e_alertar_criptos(historico, hoje_str, hora_atual):
    print("Coletando e analisando Top Criptomoedas...")
    registros = []
    classes = [
        (classe_id, cfg)
        for classe_id, cfg in CONFIG_CLASSES.items()
        if cfg.get("fonte") == "cripto_binance"
    ]
    if not classes:
        return registros
    maior_top = max(cfg["top_n"] for _, cfg in classes)
    ativos = obter_top_criptos_binance(maior_top)
    simbolos = [ativo[0] for ativo in ativos]
    precos = {ativo[0]: ativo[2] for ativo in ativos}
    volumes_24h = {ativo[0]: ativo[1] for ativo in ativos}
    hoje_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    falhas_processamento = 0
    maior_historico = max(
        (
            cfg.get("indicadores_prontos", {}).get("Liquidez", {}).get("periodo", 20)
            + 1
        ) * {
            "1d": 1, "1wk": 7, "1mo": 31,
        }[
            cfg.get("indicadores_prontos", {}).get("Liquidez", {}).get("timeframe", "1d")
        ]
        for _, cfg in classes
    )
    limite_diario = 1000 if maior_historico > 250 else 250
    fonte_cache = "binance_daily_1000" if limite_diario == 1000 else "binance_daily"

    for simbolo in simbolos:
        try:
            df_dia = obter_historico_diario_cacheado(
                fonte_cache,
                simbolo,
                hoje_utc,
                precos[simbolo],
                lambda: obter_candles_binance(simbolo, "1d", limite=limite_diario),
                lambda: obter_candles_binance(simbolo, "1d", limite=5),
                max_barras=limite_diario,
                atualizar_volume=True,
            )
            if df_dia is None:
                continue
            df_sem = obter_candles_semanais_cacheados(simbolo, limite=250)
            if not df_sem.empty:
                df_sem = df_sem.copy()
                df_sem.iloc[-1, df_sem.columns.get_loc("Close")] = df_dia["Close"].iloc[-1]
            moeda = simbolo.replace("USDT", "")
            volume = volumes_24h[simbolo]
            for classe_id, cfg in classes:
                if simbolo not in simbolos[: cfg["top_n"]]:
                    continue
                info = {
                    "classe": classe_id,
                    "nome": moeda,
                    "titulo": f"CRIPTO ({moeda}/USDT)",
                    "emoji": "🪙",
                    "fmt_preco": lambda v: f"${v:,.4f}",
                    "dy": "—",
                    "volume_num": volume,
                    "volume": f"{volume:,.0f} USDT/24h",
                }
                item = avaliar_ativo_mtf(
                    df_sem, df_dia, info, historico, hoje_str, hora_atual
                )
                if item:
                    registros.append(item)
        except Exception as e:
            falhas_processamento += 1
            print(f"Erro Cripto {simbolo}: {e}")

    if simbolos and falhas_processamento == len(simbolos):
        raise RuntimeError(
            f"Falha ao processar todos os {len(simbolos)} ativos de cripto; "
            "o painel não será atualizado com dados vazios."
        )
    return [
        registro
        for classe_id, cfg in classes
        for registro in selecionar_registros_painel(
            [item for item in registros if item["Classe"] == classe_id],
            cfg["top_n"],
            cfg.get("ranking", []),
        )
    ]


def obter_constituintes_sp500():
    caminho_cache = caminho_cache_historico("sp500_constituents", "all")
    agora = datetime.now(timezone.utc).timestamp()
    if os.path.exists(caminho_cache):
        try:
            with open(caminho_cache, "r", encoding="utf-8") as arquivo:
                cache = json.load(arquivo)
            if cache.get("valido_ate", 0) > agora and cache.get("tickers"):
                return cache["tickers"]
        except (OSError, ValueError, TypeError, KeyError) as erro:
            print(f"Cache de constituintes do S&P 500 inválido: {erro}")

    url = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
    resposta = requests.get(
        url, headers={"User-Agent": "Mozilla/5.0 (compatible; MeuRadar/1.0)"},
        timeout=30,
    )
    resposta.raise_for_status()
    tabelas = pd.read_html(StringIO(resposta.text), attrs={"id": "constituents"})
    if not tabelas or "Symbol" not in tabelas[0].columns:
        raise ValueError("A lista de constituintes do S&P 500 não tem o formato esperado.")
    tickers = (
        tabelas[0]["Symbol"].astype(str).str.replace(".", "-", regex=False)
        .drop_duplicates().tolist()
    )
    os.makedirs(os.path.dirname(caminho_cache), exist_ok=True)
    temporario = f"{caminho_cache}.tmp"
    with open(temporario, "w", encoding="utf-8") as arquivo:
        json.dump({
            "valido_ate": agora + 7 * 24 * 60 * 60,
            "tickers": tickers,
        }, arquivo, separators=(",", ":"))
    os.replace(temporario, caminho_cache)
    return tickers


def obter_info_acao_americana(ticker):
    _, estado_cache = ler_cache_historico(
        "sp500_info_negative", ticker, "sem-cotacao", -1
    )
    if estado_cache == "falha_cacheada":
        return ticker, {}
    try:
        dados = yf.Ticker(ticker).info
        preco = obter_numero_yahoo(dados, "currentPrice", "regularMarketPrice")
        if preco is None or preco <= 0:
            salvar_cache_historico(
                "sp500_info_negative",
                ticker,
                "sem-cotacao",
                -1,
                None,
                datetime.now(timezone.utc).timestamp() + 6 * 60 * 60,
            )
            return ticker, {}
        salvar_cache_historico(
            "sp500_info_negative", ticker, "sem-cotacao", -1, None
        )
        return ticker, dados
    except Exception as erro:
        print(f"Erro ao obter fundamentos Yahoo para {ticker}: {erro}")
        salvar_cache_historico(
            "sp500_info_negative",
            ticker,
            "sem-cotacao",
            -1,
            None,
            datetime.now(timezone.utc).timestamp() + 6 * 60 * 60,
        )
        return ticker, {}


def extrair_historico_ticker(dados, ticker):
    if dados.empty:
        return pd.DataFrame()
    if isinstance(dados.columns, pd.MultiIndex):
        niveis = [dados.columns.get_level_values(nivel) for nivel in range(dados.columns.nlevels)]
        for nivel, valores in enumerate(niveis):
            if ticker in valores:
                historico = dados.xs(ticker, axis=1, level=nivel, drop_level=True)
                if isinstance(historico.columns, pd.MultiIndex):
                    historico.columns = historico.columns.get_level_values(-1)
                return historico.dropna(how="all")
        return pd.DataFrame()
    return dados.dropna(how="all")


def obter_numero_yahoo(dados, *chaves):
    for chave in chaves:
        valor = dados.get(chave)
        if isinstance(valor, Real) and pd.notna(valor):
            return float(valor)
    return None


def coletar_e_alertar_acoes_americanas(historico, hoje_str, hora_atual):
    classes = [
        (classe_id, cfg)
        for classe_id, cfg in CONFIG_CLASSES.items()
        if cfg.get("fonte") == "acoes_sp500"
    ]
    if not classes:
        return []
    print("Coletando ações do S&P 500...")
    agora_ny = datetime.now(ZoneInfo("America/New_York"))
    minuto_ny = agora_ny.hour * 60 + agora_ny.minute
    mercado_aberto = agora_ny.weekday() < 5 and 570 <= minuto_ny < 960
    hoje_ny = agora_ny.strftime("%Y-%m-%d")
    if not mercado_aberto:
        cache = carregar_registros_cache_painel(
            {classe_id for classe_id, _ in classes}
        )
        if cache is not None:
            return cache
        print("S&P 500 fechado sem cache compatível; varredura externa ignorada.")
        return []
    simbolos = obter_constituintes_sp500()
    fundamentos = {}
    with ThreadPoolExecutor(max_workers=8) as executor:
        tarefas = [executor.submit(obter_info_acao_americana, simbolo) for simbolo in simbolos]
        for tarefa in as_completed(tarefas):
            simbolo, dados = tarefa.result()
            fundamentos[simbolo] = dados

    registros_por_classe = {classe_id: [] for classe_id, _ in classes}
    simbolos_candidatos = set()
    candidatos_por_classe = {}
    for classe_id, cfg in classes:
        linhas = []
        for simbolo in simbolos:
            dados = fundamentos.get(simbolo, {})
            preco = obter_numero_yahoo(dados, "currentPrice", "regularMarketPrice")
            if preco is None or preco <= 0:
                continue
            volume = obter_numero_yahoo(dados, "averageDailyVolume10Day", "averageVolume")
            liquidez = preco * volume if preco is not None and volume is not None else None
            dividend_rate = obter_numero_yahoo(
                dados, "dividendRate", "trailingAnnualDividendRate"
            )
            if dividend_rate is not None and preco and preco > 0:
                dy_num = (dividend_rate / preco) * 100
            else:
                raw_yield = obter_numero_yahoo(
                    dados, "dividendYield", "trailingAnnualDividendYield"
                )
                if raw_yield is None:
                    dy_num = None
                elif raw_yield > 0.15:
                    dy_num = raw_yield
                elif raw_yield > 0:
                    dy_num = raw_yield * 100
                else:
                    dy_num = 0.0
            equity = obter_numero_yahoo(dados, "totalStockholderEquity")
            debt = obter_numero_yahoo(dados, "totalDebt")
            if equity is None:
                book_value = obter_numero_yahoo(dados, "bookValue")
                shares = obter_numero_yahoo(dados, "sharesOutstanding")
                equity = book_value * shares if book_value and shares else None
            divida_pl = (
                debt / equity if debt is not None and equity
                else obter_numero_yahoo(dados, "debtToEquity")
            )
            if divida_pl is not None and debt is None:
                divida_pl /= 100
            linhas.append({
                "ticker": simbolo,
                "Preco_num": preco,
                "Liq_num": liquidez,
                "DY_num": dy_num,
                "PL_num": obter_numero_yahoo(dados, "trailingPE"),
                "PVP_num": obter_numero_yahoo(dados, "priceToBook"),
                "Cresc_num": (
                    obter_numero_yahoo(dados, "revenueGrowth") * 100
                    if obter_numero_yahoo(dados, "revenueGrowth") is not None else None
                ),
                "ROE_num": (
                    obter_numero_yahoo(dados, "returnOnEquity") * 100
                    if obter_numero_yahoo(dados, "returnOnEquity") is not None else None
                ),
                "Margem_num": (
                    obter_numero_yahoo(dados, "profitMargins") * 100
                    if obter_numero_yahoo(dados, "profitMargins") is not None else None
                ),
                "Div_PL_num": divida_pl,
                "Vacancia_num": None,
            })
        if not linhas:
            candidatos_por_classe[classe_id] = []
            continue
        tabela = pd.DataFrame(linhas)
        filtrada = aplicar_filtros_configuraveis(
            tabela,
            cfg,
            {
                "Preco": "Preco_num",
                "Liquidez": "Liq_num",
                "DY": "DY_num",
                "PL": "PL_num",
                "PVP": "PVP_num",
                "Cresc_Receita": "Cresc_num",
                "ROE": "ROE_num",
                "Margem": "Margem_num",
                "Div_PL": "Div_PL_num",
            },
            indicadores_ignorados=("Liquidez",),
        )
        mapa_ranking = {
            "Preco": "Preco_num", "Liquidez": "Liq_num", "DY": "DY_num",
            "PL": "PL_num", "PVP": "PVP_num", "Cresc_Receita": "Cresc_num",
            "ROE": "ROE_num", "Margem": "Margem_num", "Div_PL": "Div_PL_num",
        }
        ranking = [
            (mapa_ranking[item["indicador"]], item["direcao"] != "desc")
            for item in cfg.get("ranking", [])
            if item.get("indicador") in mapa_ranking
        ]
        if ranking:
            filtrada = filtrada.sort_values(
                by=[coluna for coluna, _ in ranking],
                ascending=[ascendente for _, ascendente in ranking],
                na_position="last",
            )
        candidatos = filtrada.to_dict("records")
        candidatos_por_classe[classe_id] = candidatos
        simbolos_candidatos.update(row["ticker"] for row in candidatos)

    if not simbolos_candidatos:
        return []
    historicos = {}
    referencias_preco = {
        candidato["ticker"]: candidato["Preco_num"]
        for candidatos in candidatos_por_classe.values()
        for candidato in candidatos
    }
    pendentes = {"completo": [], "recente": []}
    historicos_anteriores = {}
    simbolos_ordenados = sorted(simbolos_candidatos)
    for simbolo in simbolos_ordenados:
        cache, estado = ler_cache_historico(
            "sp500", simbolo, hoje_ny, referencias_preco[simbolo]
        )
        if estado == "falha_cacheada":
            historicos[simbolo] = pd.DataFrame()
        else:
            tipo = "recente" if cache is not None else "completo"
            pendentes[tipo].append(simbolo)
            historicos_anteriores[simbolo] = cache

    for tipo, simbolos_pendentes in pendentes.items():
        periodo = "5d" if tipo == "recente" else "5y"
        for inicio in range(0, len(simbolos_pendentes), 100):
            lote_simbolos = simbolos_pendentes[inicio:inicio + 100]
            try:
                lote = yf.download(
                    tickers=lote_simbolos,
                    period=periodo,
                    interval="1d",
                    group_by="ticker",
                    auto_adjust=True,
                    threads=True,
                    progress=False,
                    timeout=30,
                )
            except Exception as erro:
                raise RuntimeError(
                    f"Não foi possível baixar o histórico Yahoo do lote "
                    f"{inicio // 100 + 1}: {erro}"
                ) from erro
            for simbolo in lote_simbolos:
                atualizacao = extrair_historico_ticker(lote, simbolo)
                anterior = historicos_anteriores.get(simbolo)
                if atualizacao.empty or "Close" not in atualizacao.columns:
                    if anterior is not None:
                        print(
                            f"Histórico recente indisponível para {simbolo}; mantendo o cache."
                        )
                        historicos[simbolo] = anterior
                        continue
                    historicos[simbolo] = pd.DataFrame()
                    salvar_cache_historico(
                        "sp500",
                        simbolo,
                        hoje_ny,
                        referencias_preco[simbolo],
                        None,
                        datetime.now(timezone.utc).timestamp() + 6 * 60 * 60,
                    )
                    continue
                if tipo == "recente" and not atualizacao.empty:
                    atualizacao = mesclar_historicos(anterior, atualizacao, 1300)
                atualizacao = atualizacao.dropna(subset=["Close"])
                if len(atualizacao) < 60:
                    if anterior is None:
                        historicos[simbolo] = pd.DataFrame()
                        salvar_cache_historico(
                            "sp500",
                            simbolo,
                            hoje_ny,
                            referencias_preco[simbolo],
                            None,
                            datetime.now(timezone.utc).timestamp() + 6 * 60 * 60,
                        )
                    else:
                        historicos[simbolo] = anterior
                    continue
                salvar_cache_historico(
                    "sp500",
                    simbolo,
                    hoje_ny,
                    referencias_preco[simbolo],
                    atualizacao.tail(1300),
                )
                historicos[simbolo] = atualizacao
    for classe_id, cfg in classes:
        for candidato in candidatos_por_classe[classe_id]:
            simbolo = candidato["ticker"]
            df_dia = historicos.get(simbolo, pd.DataFrame())
            if df_dia.empty or "Close" not in df_dia.columns:
                continue
            df_dia = df_dia.dropna(subset=["Close"])
            if len(df_dia) < 60:
                continue
            df_sem = df_dia.resample("W-FRI").last().dropna(subset=["Close"])
            if len(df_sem) < 2:
                continue
            valores = {
                "preco": candidato.get("Preco_num"),
                "liquidez": candidato.get("Liq_num"),
                "dy": candidato.get("DY_num"),
                "pl": candidato.get("PL_num"),
                "pvp": candidato.get("PVP_num"),
                "cresc_receita": candidato.get("Cresc_num"),
                "roe": candidato.get("ROE_num"),
                "margem": candidato.get("Margem_num"),
                "div_pl": candidato.get("Div_PL_num"),
            }
            info = {
                "classe": classe_id,
                "nome": simbolo,
                "titulo": f"S&P 500 [{classe_id}]",
                "emoji": "🇺🇸",
                "fmt_preco": lambda valor: f"US$ {valor:,.2f}",
                "dy": f"{valores['dy']:.2f}%" if valores["dy"] is not None else "—",
                "pl": f"{valores['pl']:.2f}" if valores["pl"] is not None else "—",
                "pvp": f"{valores['pvp']:.2f}" if valores["pvp"] is not None else "—",
                "vacancia": "—",
                "cresc_receita": f"{valores['cresc_receita']:.1f}%" if valores["cresc_receita"] is not None else "—",
                "roe": f"{valores['roe']:.1f}%" if valores["roe"] is not None else "—",
                "margem": f"{valores['margem']:.1f}%" if valores["margem"] is not None else "—",
                "div_pl": f"{valores['div_pl']:.2f}" if valores["div_pl"] is not None else "—",
                **{f"{chave}_num": valor for chave, valor in valores.items()},
            }
            item = avaliar_ativo_mtf(
                df_sem, df_dia, info, historico, hoje_str, hora_atual,
                permitir_alerta=(
                    mercado_aberto
                    and str(df_dia.index[-1].date()) == hoje_ny
                ),
            )
            if item:
                registros_por_classe[classe_id].append(item)
        registros_por_classe[classe_id] = selecionar_registros_painel(
            registros_por_classe[classe_id], cfg["top_n"], cfg.get("ranking", [])
        )
    return [
        item
        for classe_id, _ in classes
        for item in registros_por_classe[classe_id]
    ]


def colunas_obrigatorias_cache_b3():
    classes_b3 = {
        classe_id
        for classe_id, cfg in CONFIG_CLASSES.items()
        if cfg.get("fonte") in ("acoes_b3", "fii_b3", "etf_b3")
    }
    return colunas_obrigatorias_cache(classes_b3)


def colunas_obrigatorias_cache(classes):
    colunas_indicadores = {
        identificador
        for classe_id in classes
        if classe_id in CONFIG_CLASSES
        for identificador in (
            list(CONFIG_CLASSES[classe_id].get("indicadores_prontos", {}))
            + [
                indicador["id"]
                for indicador in CONFIG_CLASSES[classe_id].get(
                    "indicadores_criados", []
                )
            ]
        )
    }
    return {
        "Classe",
        "Ativo",
        "Preco",
        "Status",
        "Hash_Config_Geracao",
        "Condicoes_Indicadores",
        "Detalhes_Status",
        "Parametros_Liquidez",
    } | colunas_indicadores | set(CFG_SINAIS_ENTRADA["colunas"])


def carregar_registros_cache_painel(classes):
    if not os.path.exists("painel_mercado.csv"):
        return None
    try:
        dados_cache = pd.read_csv("painel_mercado.csv")
    except (OSError, pd.errors.EmptyDataError, pd.errors.ParserError) as erro:
        print(f"Não foi possível ler o cache do painel: {erro}")
        return None
    obrigatorias = colunas_obrigatorias_cache(classes)
    if (
        not obrigatorias.issubset(dados_cache.columns)
        or not dados_cache["Hash_Config_Geracao"].eq(
            HASH_CONFIG_GERACAO
        ).all()
    ):
        return None
    dados_classe = dados_cache[dados_cache["Classe"].isin(classes)]
    print("Mercado fechado: reutilizando o painel compatível.")
    return dados_classe.drop(
        columns=["Hash_Config_Geracao"]
    ).to_dict("records")


def _coletar_e_alertar_b3_antigo(historico, hoje_str, hora_atual, pregao_aberto):
    if not pregao_aberto and os.path.exists("painel_mercado.csv"):
        try:
            df_antigo = pd.read_csv("painel_mercado.csv")
            if "Valuation" in df_antigo.columns:
                valuation_legado = df_antigo["Valuation"].fillna("").astype(str)
                for coluna, expressao in (
                    ("PL", r"P/L:\s*([+-]?\d+(?:[.,]\d+)?)"),
                    ("PVP", r"P/VP:\s*([+-]?\d+(?:[.,]\d+)?)"),
                    ("Vacancia", r"Vac:\s*([+-]?\d+(?:[.,]\d+)?%?)"),
                ):
                    if coluna not in df_antigo.columns:
                        df_antigo[coluna] = (
                            valuation_legado.str.extract(
                                expressao, flags=re.IGNORECASE, expand=False
                            ).fillna("—")
                        )
                df_antigo = df_antigo.drop(columns=["Valuation"])

            colunas_necessarias = colunas_obrigatorias_cache_b3()
            if colunas_necessarias.issubset(df_antigo.columns):
                df_b3 = df_antigo[
                    df_antigo["Classe"].isin(["Crescimento", "Dividendos", "FII"])
                ]
                hash_config_valido = (
                    "Hash_Config_Geracao" in df_antigo.columns
                    and df_antigo["Hash_Config_Geracao"].eq(HASH_CONFIG_GERACAO).all()
                )
                if not df_b3.empty and hash_config_valido:
                    print("B3 fechada: reaproveitando dados da B3 do último pregão.")
                    df_cache = df_antigo.drop(columns=["Hash_Config_Geracao"])
                    return df_cache[df_cache["Classe"] != "Cripto"].to_dict("records")
                print("Cache da B3 ausente ou desatualizado; regenerando os ativos.")
        except Exception as e:
            print(f"Não foi possível reutilizar o cache da B3: {e}")

    print("Coletando e analisando Universo Dinâmico da B3...")
    registros = []
    lista_completa = obter_universo_b3_dinamico()
    print(f"Total de ativos aprovados nos fundamentos: {len(lista_completa)}")

    for (
        ticker,
        categoria,
        vol_minimo,
        dy_str,
        pl_str,
        pvp_str,
        vacancia_str,
        cresc_receita_str,
        roe_str,
        margem_str,
        div_pl_str,
        _preco_referencia,
    ) in lista_completa:
        try:
            df_dia = obter_dados_b3(ticker, range_brapi="2y", intervalo="1d")
            if len(df_dia) < 60:
                continue

            vol_medio = (df_dia["Close"] * df_dia["Volume"]).tail(20).mean()
            if vol_medio < vol_minimo:
                continue

            df_sem = obter_dados_b3(ticker, range_brapi="5y", intervalo="1wk")

            nome_limpo = ticker.replace(".SA", "")
            permitir_alerta = pregao_aberto and (
                str(df_dia.index[-1].date()) == hoje_str
            )

            info = {
                "classe": categoria,
                "nome": nome_limpo,
                "titulo": f"B3 [{categoria.upper()}]",
                "emoji": "🇧🇷",
                "fmt_preco": lambda v: f"R$ {v:,.2f}",
                "extra_label": "Liquidez Média (20d)",
                "extra_valor": f"R$ {vol_medio / 1_000_000:,.1f} milhões/dia",
                "dy": dy_str,
                "pl": pl_str,
                "pvp": pvp_str,
                "vacancia": vacancia_str,
                "roe": roe_str,
                "cresc_receita": cresc_receita_str,
                "margem": margem_str,
                "div_pl": div_pl_str,
                "liquidez": f"R$ {vol_medio / 1_000_000:,.1f}M/dia",
            }
            item = avaliar_ativo_mtf(
                df_sem, df_dia, info, historico, hoje_str, hora_atual, permitir_alerta
            )
            if item:
                registros.append(item)
        except Exception as e:
            print(f"Erro B3 {ticker}: {e}")

    return registros


def coletar_e_alertar_b3(historico, hoje_str, hora_atual, pregao_aberto):
    classes_b3 = {
        classe_id
        for classe_id, cfg in CONFIG_CLASSES.items()
        if cfg.get("fonte") in ("acoes_b3", "fii_b3", "etf_b3")
    }
    if not pregao_aberto:
        cache = carregar_registros_cache_painel(classes_b3)
        if cache is not None:
            return cache
        print("B3 fechada sem cache compatível; varredura externa ignorada.")
        return []

    registros = []
    candidatos_universo = obter_universo_b3_dinamico()
    candidatos = []
    candidatos_vistos = set()
    for candidato in candidatos_universo:
        chave = (candidato[0], candidato[1])
        if chave not in candidatos_vistos:
            candidatos.append(candidato)
            candidatos_vistos.add(chave)
    print(f"Total de candidatos brasileiros: {len(candidatos)}")
    falhas_processamento = 0
    historicos_por_ticker = {}

    def numero(texto):
        if texto is None or str(texto).strip() in ("", "—", "-"):
            return None
        correspondencia = re.search(r"[+-]?\d+(?:[.,]\d+)?", str(texto))
        return float(correspondencia.group(0).replace(",", ".")) if correspondencia else None

    for (
        ticker, categoria, _volume_minimo, dy_str, pl_str, pvp_str,
        vacancia_str, crescimento_str, roe_str, margem_str, divida_pl_str,
        preco_referencia,
    ) in candidatos:
        try:
            buscar_historico = lambda periodo: obter_dados_b3(
                ticker, range_brapi=periodo, intervalo="1d"
            )
            if ticker not in historicos_por_ticker:
                historicos_por_ticker[ticker] = obter_historico_diario_cacheado(
                    "b3",
                    ticker,
                    hoje_str,
                    preco_referencia,
                    lambda: buscar_historico("5y"),
                    lambda: buscar_historico("5d"),
                    atualizar_volume=True,
                )
            df_dia = historicos_por_ticker[ticker]
            if df_dia is None or len(df_dia) < 60:
                continue
            df_sem = df_dia.resample("W-FRI").last().dropna(subset=["Close"])
            ticker_limpo = ticker.replace(".SA", "")
            info = {
                "classe": categoria,
                "nome": ticker_limpo,
                "titulo": f"B3 [{categoria.upper()}]",
                "emoji": "🇧🇷",
                "fmt_preco": lambda valor: f"R$ {valor:,.2f}",
                "dy": dy_str,
                "pl": pl_str,
                "pvp": pvp_str,
                "vacancia": vacancia_str,
                "cresc_receita": crescimento_str,
                "roe": roe_str,
                "margem": margem_str,
                "div_pl": divida_pl_str,
                "dy_num": numero(dy_str),
                "pl_num": numero(pl_str),
                "pvp_num": numero(pvp_str),
                "vacancia_num": numero(vacancia_str),
                "cresc_receita_num": numero(crescimento_str),
                "roe_num": numero(roe_str),
                "margem_num": numero(margem_str),
                "div_pl_num": numero(divida_pl_str),
            }
            permitir_alerta = pregao_aberto and (
                str(df_dia.index[-1].date()) == hoje_str
            )
            item = avaliar_ativo_mtf(
                df_sem, df_dia, info, historico, hoje_str, hora_atual,
                permitir_alerta,
            )
            if item:
                registros.append(item)
        except Exception as erro:
            falhas_processamento += 1
            print(f"Erro B3 {ticker}: {erro}")
    if candidatos and falhas_processamento == len(candidatos):
        raise RuntimeError(
            f"Falha ao processar todos os {len(candidatos)} candidatos da B3; "
            "o painel não será atualizado com dados vazios."
        )
    return [
        registro
        for classe_id, cfg in CONFIG_CLASSES.items()
        if classe_id in classes_b3
        for registro in selecionar_registros_painel(
            [item for item in registros if item["Classe"] == classe_id],
            cfg["top_n"],
            cfg.get("ranking", []),
        )
    ]


def descricao_filtro_tecnico(cfg_classe, classe=None):
    regras = []
    for ema in cfg_classe["emas"]:
        if not ema["filtrar"]:
            continue
        condicao = "acima da" if ema["condicao"] == "acima" else "abaixo da"
        regras.append(f"Cotação {condicao} {rotulo_ema(ema)}")

    return f"Técnico: {' e '.join(regras)}." if regras else "Técnico: nenhum indicador selecionado."


def descricao_filtros_fundamentais(classe, cfg_classe):
    regras = []

    if filtro_ativo(cfg_classe, "liquidez"):
        regras.append(
            f"Liquidez >= R$ {cfg_classe['liq_min'] / 1_000_000:g}M/dia"
        )
    if classe == "Crescimento":
        if filtro_ativo(cfg_classe, "pl"):
            regras.append(f"P/L entre 0.1 e {cfg_classe['pl_max']:g}")
        if filtro_ativo(cfg_classe, "crescimento_receita"):
            regras.append(
                f"Cresc. Receita 5a >= {cfg_classe['cresc_min']:g}%"
            )
        if filtro_ativo(cfg_classe, "roe"):
            regras.append(f"ROE >= {cfg_classe['roe_min']:g}%")
        if filtro_ativo(cfg_classe, "margem"):
            regras.append(f"Margem Líq. >= {cfg_classe['margem_min']:g}%")
    elif classe == "Dividendos":
        if filtro_ativo(cfg_classe, "pl"):
            regras.append(f"P/L entre 0.1 e {cfg_classe['pl_max']:g}")
        if filtro_ativo(cfg_classe, "pvp"):
            regras.append(f"P/VP entre 0.1 e {cfg_classe['pvp_max']:g}")
        if filtro_ativo(cfg_classe, "dy"):
            regras.append(
                f"DY {cfg_classe['dy_min']:g}%–{cfg_classe['dy_max']:g}%"
            )
        if filtro_ativo(cfg_classe, "roe"):
            regras.append(f"ROE >= {cfg_classe['roe_min']:g}%")
        if filtro_ativo(cfg_classe, "divida_pl"):
            regras.append(f"Dív/PL <= {cfg_classe['div_pl_max']:g}")
    elif classe == "FII":
        if filtro_ativo(cfg_classe, "dy"):
            regras.append(
                f"DY {cfg_classe['dy_min']:g}%–{cfg_classe['dy_max']:g}%"
            )
        if filtro_ativo(cfg_classe, "pvp"):
            regras.append(
                f"P/VP {cfg_classe['pvp_min']:g}–{cfg_classe['pvp_max']:g}"
            )
        if filtro_ativo(cfg_classe, "vacancia"):
            regras.append(f"Vacância <= {cfg_classe['vacancia_max']:g}%")

    return ", ".join(regras) if regras else "Nenhum filtro fundamental selecionado"


def _salvar_painel_e_resumo_antigo(registros, historico, hoje_str, hora_atual):
    colunas = [
        "Classe",
        "Ativo",
        "Preco",
        "Liquidez",
        "DY",
        "PL",
        "PVP",
        "Vacancia",
        "Cresc_Receita",
        "ROE",
        "Margem",
        "Div_PL",
        *CFG_SINAIS_ENTRADA["colunas"],
        "Status",
    ]
    colunas.extend(
        sorted(
            {
                ema["id"]
                for cfg_classe in CONFIG_CLASSES.values()
                for ema in cfg_classe["emas"]
            }
        )
    )
    df_painel = pd.DataFrame(registros, columns=colunas)

    if not df_painel.empty:
        df_painel = df_painel.sort_values(["Classe", "Ativo"])

    df_export = df_painel.copy()
    df_csv = df_export.copy()
    df_csv["Hash_Config_Geracao"] = HASH_CONFIG_GERACAO
    df_csv.to_csv("painel_mercado.csv", index=False)

    c_cr = CONFIG_CLASSES["Crescimento"]
    c_dv = CONFIG_CLASSES["Dividendos"]
    c_fi = CONFIG_CLASSES["FII"]
    c_et = CONFIG_CLASSES["ETF"]
    c_cp = CONFIG_CLASSES["Cripto"]
    p_acoes = CFG_ALOCACAO["Acoes"]
    p_fii = CFG_ALOCACAO["FII"]
    p_etf = CFG_ALOCACAO["ETF"]
    p_cripto = CFG_ALOCACAO["Cripto"]
    resumo_pilares = f"{p_acoes}% Ações / {p_fii}% FIIs / {p_etf}% Renda Fixa (ETFs) / {p_cripto}% Cripto"
    dj = CFG_MACRO["decisao_juros"]

    secoes = [
        (
            f"🚀 Ações de Crescimento (Pilar Ações — {p_acoes}%)",
            "Crescimento",
            f"🔍 *Filtro Aplicado:* Top {c_cr['top_n']} por ROE (desempate por crescimento da receita) | {descricao_filtros_fundamentais('Crescimento', c_cr)} | {descricao_filtro_tecnico(c_cr)}",
            f"🧭 *Contexto de juros:* {dj['Crescimento']}",
            "🧾 *Impostos (PF):* Venda com lucro: **15% IR** (isento se vendas no mês <= **R$ 20 mil**). JCP: **15% na fonte**.",
        ),
        (
            f"💰 Ações Pagadoras de Dividendos (Pilar Ações — {p_acoes}%)",
            "Dividendos",
            f"🔍 *Filtro Aplicado:* Top {c_dv['top_n']} por DY (desempate por ROE) | {descricao_filtros_fundamentais('Dividendos', c_dv)} | {descricao_filtro_tecnico(c_dv)}",
            f"🧭 *Contexto de juros:* {dj['Dividendos']}",
            "🧾 *Impostos (PF):* Venda com lucro: **15% IR** (isento se vendas no mês <= **R$ 20 mil**). JCP: **15% na fonte**.",
        ),
        (
            f"🏢 Fundos Imobiliários (Pilar FIIs — {p_fii}%)",
            "FII",
            f"🔍 *Filtro Aplicado:* Top {c_fi['top_n']} FIIs por DY (desempate por liquidez) | {descricao_filtros_fundamentais('FII', c_fi)} | {descricao_filtro_tecnico(c_fi)} No fallback da brapi, os filtros fundamentais não são verificados; liquidez e critérios técnicos selecionados são aplicados.",
            f"🧭 *Contexto de juros:* {dj['FII']}",
            "🧾 *Impostos (PF):* Rendimentos mensais **isentos de IR**. Venda com lucro: **20% IR** (sem isenção de R$ 20 mil).",
        ),
        (
            f"📦 ETFs Renda Fixa e Índices (Pilar Renda Fixa — {p_etf}%)",
            "ETF",
            f"🔍 *Filtro Aplicado:* Top {c_et['top_n']} ETFs por volume | {descricao_filtros_fundamentais('ETF', c_et)} | {descricao_filtro_tecnico(c_et)}",
            f"🧭 *Contexto de juros:* {dj['ETF']}",
            "🧾 *Impostos (PF):* Venda com lucro: **15% IR** em ETFs de Ações (sem isenção) | **15% a 25% na fonte** em ETFs de Renda Fixa.",
        ),
        (
            f"🪙 Criptomoedas Top Liquidez (Pilar Cripto — {p_cripto}%)",
            "Cripto",
            f"🔍 *Filtro Aplicado:* Top {c_cp['top_n']} pares USDT por volume 24h na Binance, excluindo stablecoins e tokens alavancados | {descricao_filtro_tecnico(c_cp, 'Cripto')}",
            f"🧭 *Contexto de juros:* {dj['Cripto']}",
            "🧾 *Impostos (PF):* Corretora Nacional: **15% IR** (isento se vendas no mês <= **R$ 35 mil**) | Exterior: **15% IR** anual.",
        ),
    ]
    linhas_legenda = [
        f"* **{item['selo']}:** {item['descricao']}\n" for item in CFG_LEGENDAS
    ]
    blocos_md = [
        f"# 🏛️ Painel de Aportes Mensais (Carteira Dinâmica: {resumo_pilares})",
        f"**Última atualização:** {hoje_str} {hora_atual} (Horário de Brasília)\n",
        f"> 🧭 **Termômetro Macro ({CFG_MACRO['cenario_juros']}):** {CFG_MACRO['foco_alocacao']}\n",
        *linhas_legenda,
    ]
    rotulos_colunas = {
        chave: metadados.get("rotulo", chave)
        for chave, metadados in CFG_INDICADORES.items()
    }

    for titulo, chave_classe, desc_filtro, nota_juros, nota_fiscal in secoes:
        blocos_md.append(
            f"\n---\n## {titulo}\n{desc_filtro}\n\n{nota_juros}\n\n{nota_fiscal}\n"
        )
        df_classe = df_export[df_export["Classe"] == chave_classe].drop(
            columns=["Classe"]
        )
        ids_emas = {
            ema["id"]
            for cfg_classe in CONFIG_CLASSES.values()
            for ema in cfg_classe["emas"]
        }
        ids_emas_classe = {
            ema["id"] for ema in CONFIG_CLASSES[chave_classe]["emas"]
        }
        df_classe = df_classe.drop(
            columns=list(ids_emas - ids_emas_classe), errors="ignore"
        )

        if chave_classe not in ["Dividendos", "FII"]:
            df_classe = df_classe.drop(columns=["DY"], errors="ignore")
        if chave_classe not in ["Crescimento", "Dividendos"]:
            df_classe = df_classe.drop(columns=["PL"], errors="ignore")
        if chave_classe not in ["Crescimento", "Dividendos", "FII"]:
            df_classe = df_classe.drop(columns=["PVP"], errors="ignore")
        if chave_classe != "FII":
            df_classe = df_classe.drop(columns=["Vacancia"], errors="ignore")
        if chave_classe == "Dividendos":
            df_classe = df_classe.drop(
                columns=["Cresc_Receita", "Margem"], errors="ignore"
            )
        elif chave_classe not in ["Crescimento"]:
            df_classe = df_classe.drop(
                columns=["Cresc_Receita", "ROE", "Margem", "Div_PL"],
                errors="ignore",
            )
        if chave_classe == "Cripto":
            df_classe = df_classe.drop(columns=["Liquidez"], errors="ignore")

        rotulos_classe = {
            ema["id"]: rotulo_ema(ema)
            for ema in CONFIG_CLASSES[chave_classe]["emas"]
        }
        df_classe = df_classe.rename(columns={**rotulos_colunas, **rotulos_classe})

        if df_classe.empty:
            blocos_md.append(
                "_Nenhum ativo desta classe dentro dos critérios técnicos e fundamentalistas no momento._\n"
            )
        else:
            blocos_md.append(df_classe.to_markdown(index=False) + "\n")

    with open("painel_mercado.md", "w", encoding="utf-8") as f:
        f.write("\n".join(blocos_md))


def metadados_indicador(classe_id, identificador, incluir_parametros=False):
    classe = CONFIG_CLASSES[classe_id]
    criado = next(
        (
            item for item in classe.get("indicadores_criados", [])
            if item["id"] == identificador
        ),
        None,
    )
    if criado:
        definicao = CFG_INDICADORES["criados"][criado["tipo"]]
        tempo = definicao["timeframes"][criado["timeframe"]]
        rotulo = definicao.get("rotulo", criado["tipo"])
        if definicao.get("exibir_parametros_no_rotulo", True) or incluir_parametros:
            rotulo = f"{rotulo} {criado['periodo']} {tempo['abreviatura']}"
        unidade = (
            classe.get("moeda", definicao.get("unidade", ""))
            if criado["tipo"] == "EMA"
            else definicao.get("unidade", "")
        )
        descricao = (
            f"{definicao.get('descricao', '')} Período {criado['periodo']}; "
            f"gráfico {tempo['rotulo']}."
        )
    else:
        definicao = CFG_INDICADORES["prontos"].get(identificador, {})
        estado = classe.get("indicadores_prontos", {}).get(identificador, {})
        rotulo = estado.get("rotulo", definicao.get("rotulo", identificador))
        unidade = definicao.get("unidade_por_fonte", {}).get(
            classe.get("fonte"), definicao.get("unidade", "")
        )
        descricao = definicao.get("descricao", "")
        tempo = definicao.get("timeframes", {}).get(estado.get("timeframe"))
        if tempo:
            rotulo = f"{rotulo} {estado['periodo']} {tempo['abreviatura']}"
            if unidade and tempo.get("unidade"):
                unidade = f"{unidade.split('/')[0]}/{tempo['unidade']}"
            descricao += f" Período {estado['periodo']}; gráfico {tempo['rotulo']}."
    return {
        "rotulo": f"{rotulo} ({unidade})" if unidade else rotulo,
        "descricao": descricao,
    }


def formatar_regra_configurada(regra):
    operadores = CFG_INDICADORES.get("operadores", {})
    operador = operadores.get(regra.get("operador"), {})
    quantidade = operador.get("valores", 0)
    if quantidade == 0:
        return operador.get("rotulo", regra.get("operador", ""))
    if quantidade == 2:
        return f"{operador['rotulo']} {regra['min']} e {regra['max']}"
    return f"{operador['rotulo']} {regra['valor']}"


def formatar_status_markdown(status, detalhes, classe_id):
    status_html = escape(str(status))
    if not isinstance(detalhes, str) or not detalhes:
        return status_html
    if not detalhes.startswith("{"):
        return f'<span title="{escape(detalhes, quote=True).replace("|", "&#124;")}">{status_html}</span>'
    contexto = json.loads(detalhes)
    if contexto.get("versao") != 1:
        raise ValueError("Versão dos detalhes de status não suportada.")
    mensagens = mensagens_contexto_status(contexto, classe_id)
    valores = contexto["valores"]

    def resumir(chave):
        valor = valores[chave]
        if valor == "n/d":
            return valor
        numero = float(valor.replace(",", "."))
        resumo = formatar_valor_sinal(numero)
        return ("≈" if float(resumo.replace(",", ".")) != numero else "") + resumo

    itens = [
        ("✓ F", mensagens["filtros"]),
        (f"✓ M {resumir('rsi_mensal')}/{resumir('k_mensal')}", mensagens["mensal"]),
        (f"✓ S {resumir('rsi_semanal')}/{resumir('k_semanal')}", mensagens["semanal"]),
        (f"{'✓' if contexto['trava_ativa'] else '—'} D {resumir('k_diario')}", mensagens["trava"]),
        ("🚀 G" if contexto["gatilho"] else "⏳ G", mensagens["gatilho"]),
    ]
    return status_html + " " + " ".join(
        f'<span title="{escape(ajuda, quote=True).replace("|", "&#124;")}">{escape(texto)}</span>'
        for texto, ajuda in itens
    )


def salvar_painel_e_resumo(registros, historico, hoje_str, hora_atual):
    identificadores = []
    for classe in CONFIG_CLASSES.values():
        for identificador in classe.get("indicadores_prontos", {}):
            if identificador not in identificadores:
                identificadores.append(identificador)
        for indicador in classe.get("indicadores_criados", []):
            if indicador["id"] not in identificadores:
                identificadores.append(indicador["id"])
    colunas = [
        "Classe",
        "Ativo",
        *identificadores,
        *CFG_SINAIS_ENTRADA["colunas"],
        "Condicoes_Indicadores",
        "Detalhes_Status",
        "Parametros_Liquidez",
        "Status",
    ]
    df_painel = pd.DataFrame(registros).reindex(columns=colunas)
    if not df_painel.empty:
        ordem = {
            CFG_SINAIS_ENTRADA["rotulos"]["compra_mtf"]: 0,
            CFG_SINAIS_ENTRADA["rotulos"]["aguardando_gatilho"]: 1,
        }
        df_painel = (
            df_painel.assign(_ordem=df_painel["Status"].map(ordem).fillna(2))
            .sort_values(["Classe", "_ordem", "Ativo"])
            .drop(columns=["_ordem"])
        )
    df_export = df_painel.copy()
    df_csv = df_export.copy()
    df_csv["Hash_Config_Geracao"] = HASH_CONFIG_GERACAO
    df_csv.to_csv("painel_mercado.csv", index=False)

    macro = CFG_MACRO
    linhas = [
        "# 📡 Monitor de Mercado",
        f"**Última atualização:** {hoje_str} {hora_atual} (Horário de Brasília)",
        f"\n> **Termômetro macro:** {macro.get('cenario_juros', '')} — {macro.get('foco_alocacao', '')}",
        "\n> 🔀⬆️ / 🔀⬇️ divergência de alta / baixa confirmada no RSI (candles fechados); "
        "🟢⬆️ / 🔴⬇️ último cruzamento de K sobre / sob D no StochRSI "
        "(o candle atual pode estar em formação).",
        "",
    ]
    linhas.extend(
        f"- **{item['selo']}:** {item['descricao']}"
        for item in CFG_LEGENDAS
    )
    for classe_id, classe in CONFIG_CLASSES.items():
        linhas.append(f"\n---\n## {classe.get('nome', classe_id)}")
        linhas.append(f"**Perfil de filtro:** {classe['perfil_nome']}")
        ranking = " · ".join(
            f"{item['indicador']} {'↑' if item['direcao'] == 'asc' else '↓'}"
            for item in classe.get("ranking", [])
        )
        linhas.append(
            f"**Top {classe['top_n']} + ativos com sinal ou aguardando gatilho**"
            + (f" · {ranking}" if ranking else "")
        )
        regras = []
        for identificador, estado in classe.get("indicadores_prontos", {}).items():
            filtro = estado.get("filtro", {})
            if filtro.get("ativo"):
                meta = metadados_indicador(classe_id, identificador)
                regras.append(
                    f"{meta['rotulo']}: {formatar_regra_configurada(filtro)}"
                )
        for indicador in classe.get("indicadores_criados", []):
            filtro = indicador.get("filtro", {})
            if filtro.get("ativo"):
                meta = metadados_indicador(classe_id, indicador["id"])
                regras.append(
                    f"{meta['rotulo']}: {formatar_regra_configurada(filtro)}"
                )
        linhas.append("**Filtros:** " + (" · ".join(regras) if regras else "Nenhum"))
        decisao = macro.get("decisao_juros", {}).get(classe_id)
        if decisao:
            linhas.append(f"**Contexto de juros:** {decisao}")
        if classe.get("observacao"):
            linhas.append(f"**Observação:** {classe['observacao']}")
        if classe.get("impostos"):
            linhas.append(f"**Impostos:** {classe['impostos']}")

        indicadores_visiveis = [
            identificador
            for identificador, estado in classe.get("indicadores_prontos", {}).items()
            if estado.get("exibir", True)
        ]
        indicadores_visiveis.extend(
            indicador["id"]
            for indicador in classe.get("indicadores_criados", [])
            if indicador.get("exibir", True)
        )
        colunas_classe = [
            coluna
            for coluna in [
                "Ativo",
                *indicadores_visiveis,
                "Status",
            ]
            if coluna in df_export.columns
        ]
        dados_classe = df_export[df_export["Classe"] == classe_id]
        tabela = dados_classe[colunas_classe].copy()
        if not dados_classe.empty and "Detalhes_Status" in dados_classe.columns and "Status" in tabela.columns:
            tabela["Status"] = dados_classe.apply(
                lambda linha: formatar_status_markdown(
                    linha["Status"], linha["Detalhes_Status"], classe_id
                ), axis=1
            )
        for indicador in classe.get("indicadores_criados", []):
            identificador = indicador["id"]
            if (
                identificador not in tabela.columns
                or indicador["tipo"] not in ("RSI", "SRSI")
            ):
                continue
            tabela[identificador] = tabela[identificador].astype(object)
            for indice, registro in dados_classe.iterrows():
                condicoes = obter_condicoes_indicador(
                    indicador, registro, ler_condicoes_indicadores(
                        registro.get("Condicoes_Indicadores")
                    ),
                )
                valor = tabela.at[indice, identificador]
                if condicoes and pd.notna(valor) and valor != "—":
                    tabela.at[indice, identificador] = (
                        f"{tabela.at[indice, identificador]} ("
                        + " ".join(
                            f'<span title="{escape(ajuda, quote=True).replace("|", "&#124;")}">{escape(texto)}</span>'
                            for texto, ajuda in condicoes
                        )
                        + ")"
                    )
        rotulos_colunas_classe = {
            coluna: metadados_indicador(
                classe_id, coluna, incluir_parametros=True
            )["rotulo"]
            for coluna in indicadores_visiveis
        }
        rotulos_colunas_classe.update(
            {
                coluna: metadados["rotulo"]
                for coluna, metadados in CFG_SINAIS_ENTRADA["colunas"].items()
            }
        )
        tabela = tabela.rename(columns=rotulos_colunas_classe)
        linhas.append(
            tabela.to_markdown(index=False)
            if not tabela.empty
            else "\n_Nenhum ativo aprovado pelos filtros no momento._"
        )
    with open("painel_mercado.md", "w", encoding="utf-8") as arquivo:
        arquivo.write("\n".join(linhas))


def verificar_comando_start(historico):
    url = "https://" + "api.telegram.org/bot" + TELEGRAM_TOKEN + "/getUpdates"
    ultimo_id = historico.get("LAST_UPDATE_ID", 0)
    params = {"offset": ultimo_id + 1, "timeout": 5}

    inscritos = set(str(x) for x in historico.get("INSCRITOS", [str(CHAT_ID)]))
    inscritos.add(str(CHAT_ID))

    try:
        resp = requests.get(url, params=params, timeout=10).json()
        if not resp.get("ok"):
            return

        maior_id = ultimo_id
        novos_pedidos = set()

        for item in resp.get("result", []):
            update_id = item.get("update_id", 0)
            if update_id > maior_id:
                maior_id = update_id

            msg = item.get("message", {})
            chat_remetente = str(msg.get("chat", {}).get("id", ""))
            texto = msg.get("text", "").strip().lower()

            if chat_remetente and (
                texto.startswith("/start") or texto.startswith("/mercado")
            ):
                inscritos.add(chat_remetente)
                novos_pedidos.add(chat_remetente)

        historico["INSCRITOS"] = list(inscritos)
        if maior_id > ultimo_id:
            historico["LAST_UPDATE_ID"] = maior_id
        salvar_historico(historico)

        for uid in novos_pedidos:
            boas_vindas = (
                f"🤖 *Radar de Investimentos Ativo!*\n\n"
                f"📊 [ACESSAR PAINEL INTERATIVO E CARTEIRA]({LINK_PAINEL})\n\n"
                f"🕒 *Como funcionam as mensagens aqui:*\n"
                f"• *1. Boas-vindas (/start):* Envia este link direto para o painel (dica: fixe esta mensagem no topo do chat).\n"
                f"• *2. Gatilho de aporte:* pré-requisitos mensal, semanal e trava diária aprovados, seguidos de ignição semanal, cruzamento diário em fundo semanal ou divergências semanal e diária.\n"
                f"  ↳ *Criptomoedas:* Monitoradas 24h por dia, 7 dias por semana.\n"
                f"  ↳ *B3 (Ações, FIIs e ETFs):* Monitoradas durante o pregão.\n"
                f"  ↳ *Ações dos EUA (S&P 500):* Monitoradas durante o pregão americano."
            )
            requests.post(
                "https://" + "api.telegram.org/bot" + TELEGRAM_TOKEN + "/sendMessage",
                json={
                    "chat_id": uid,
                    "text": boas_vindas,
                    "parse_mode": "Markdown",
                    "disable_web_page_preview": True,
                },
                timeout=15,
            )
            print(f"Novo usuário cadastrado e respondido: {uid}")

    except Exception as e:
        print(f"Erro ao ler comandos do Telegram: {e}")
        return False


def main():
    atualizar_indicadores_juros()
    agora_br = datetime.now(ZoneInfo("America/Sao_Paulo"))
    hoje_str = agora_br.strftime("%Y-%m-%d")
    hora_atual = agora_br.strftime("%H:%M")

    historico = carregar_historico()
    if not os.path.exists(ARQUIVO_HISTORICO):
        enviar_telegram(
            "🤖 *Radar de Mercado conectado com sucesso!* Você receberá alertas automáticos aqui sempre que surgirem oportunidades."
        )

    chaves_permanentes = {"LAST_UPDATE_ID", "INSCRITOS", "SINAIS_ATIVOS"}
    historico = {
        k: v for k, v in historico.items() if k in chaves_permanentes
    }
    salvar_historico(historico)
    verificar_comando_start(historico)

    pregao_aberto = (agora_br.weekday() < 5) and (10 <= agora_br.hour < 18)

    dados_cripto = coletar_e_alertar_criptos(historico, hoje_str, hora_atual)
    dados_b3 = coletar_e_alertar_b3(historico, hoje_str, hora_atual, pregao_aberto)
    dados_americanas = coletar_e_alertar_acoes_americanas(
        historico, hoje_str, hora_atual
    )
    salvar_historico(historico)

    salvar_painel_e_resumo(
        dados_cripto + dados_b3 + dados_americanas,
        historico,
        hoje_str,
        hora_atual,
    )


def buscar_taxa_bcb(url):
    resposta = requests.get(url, timeout=20)
    resposta.raise_for_status()
    observacoes = resposta.json()
    if not isinstance(observacoes, list):
        raise ValueError("Resposta inesperada da série do BCB.")

    dados = []
    hoje = datetime.now().date()
    futuras = 0
    for observacao in observacoes:
        data = datetime.strptime(observacao["data"], "%d/%m/%Y").date()
        if data > hoje:
            futuras += 1
            continue
        valor = float(str(observacao["valor"]).replace(",", "."))
        if not 0 <= valor <= 100:
            raise ValueError("Observação inválida na série do BCB.")
        dados.append((data, valor))
    if futuras:
        print(f"BCB: ignoradas {futuras} observações com data futura.")
    if not dados:
        raise ValueError("A série do BCB não retornou observações.")

    dados.sort()
    data_atual, valor_atual = dados[-1]
    valor_anterior = next(
        (
            valor
            for _, valor in reversed(dados[:-1])
            if valor != valor_atual
        ),
        None,
    )
    return {
        "valor": valor_atual,
        "data_referencia": data_atual.isoformat(),
        "direcao": classificar_tendencia(valor_atual, valor_anterior),
    }


def buscar_taxa_fred(url, coluna_csv):
    resposta = requests.get(url, timeout=20)
    resposta.raise_for_status()
    observacoes = []
    hoje = datetime.now().date()
    futuras = 0
    for observacao in csv.DictReader(StringIO(resposta.text)):
        valor_bruto = observacao.get(coluna_csv, "").strip()
        if not valor_bruto or valor_bruto == ".":
            continue
        data = datetime.strptime(observacao["observation_date"], "%Y-%m-%d").date()
        if data > hoje:
            futuras += 1
            continue
        valor = float(valor_bruto)
        if not 0 <= valor <= 100:
            raise ValueError("Observação inválida na série FEDFUNDS.")
        observacoes.append((data, valor))
    if futuras:
        print(f"FRED: ignoradas {futuras} observações com data futura.")
    if not observacoes:
        raise ValueError("A série FEDFUNDS não retornou observações.")

    data_atual, valor_atual = observacoes[-1]
    valor_anterior = next(
        (
            valor
            for _, valor in reversed(observacoes[:-1])
            if valor != valor_atual
        ),
        None,
    )
    return {
        "valor": valor_atual,
        "data_referencia": data_atual.isoformat(),
        "direcao": classificar_tendencia(valor_atual, valor_anterior),
    }


def classificar_tendencia(valor_atual, valor_anterior):
    if valor_anterior is None:
        return "sem mudança observada no período"
    if valor_atual > valor_anterior:
        return "em alta"
    if valor_atual < valor_anterior:
        return "em queda"
    return "estável"


def formatar_taxa_juros(indicador):
    valor = f"{indicador['valor']:.2f}".replace(".", ",")
    return f"{indicador['rotulo']}: {valor} {indicador['unidade']}"


def formatar_data_referencia_juros(indicador):
    data = datetime.strptime(indicador["data_referencia"], "%Y-%m-%d")
    return data.strftime("%d/%m/%Y")


def atualizar_indicadores_juros():
    macro = CFG_MACRO
    indicadores = macro.setdefault("indicadores_juros", {})
    fontes = {
        "selic": lambda indicador: buscar_taxa_bcb(indicador["url"]),
        "fed_funds": lambda indicador: buscar_taxa_fred(
            indicador["url"], indicador["coluna_csv"]
        ),
    }

    for identificador, buscar in fontes.items():
        indicador = indicadores.get(identificador)
        if not indicador:
            print(f"Configuração ausente para o indicador de juros {identificador}.")
            continue
        try:
            indicador.update(buscar(indicador))
        except (
            requests.RequestException,
            ValueError,
            KeyError,
            TypeError,
        ) as erro:
            print(
                f"Erro ao atualizar {indicador.get('rotulo', identificador)}: "
                f"{erro}. Mantendo a última leitura disponível."
            )

    selic = indicadores.get("selic", {})
    fed_funds = indicadores.get("fed_funds", {})
    if not all(
        isinstance(indicador.get("valor"), Real)
        and not isinstance(indicador.get("valor"), bool)
        and indicador.get("data_referencia")
        and indicador.get("direcao")
        for indicador in (selic, fed_funds)
    ):
        print("Narrativa macro não atualizada: faltam leituras válidas de juros.")
        return

    resumo_selic = formatar_taxa_juros(selic)
    resumo_fed = formatar_taxa_juros(fed_funds)
    macro["cenario_juros"] = (
        f"{resumo_selic} (dados de {formatar_data_referencia_juros(selic)}); "
        f"{resumo_fed} (dados de {formatar_data_referencia_juros(fed_funds)})."
    )
    macro["foco_alocacao"] = (
        f"Trajetória recente: Selic {selic['direcao']}; Fed Funds "
        f"{fed_funds['direcao']}. Acompanhe esses movimentos como contexto "
        "macroeconômico; eles não alteram automaticamente os filtros."
    )
    macro["decisao_juros"] = {}
    for classe_id, classe in CONFIG_CLASSES.items():
        indicador = (
            selic
            if classe.get("fonte") in {"acoes_b3", "fii_b3", "etf_b3"}
            else fed_funds
        )
        macro["decisao_juros"][classe_id] = (
            f"{formatar_taxa_juros(indicador)} "
            f"({indicador['direcao']}; dados de "
            f"{formatar_data_referencia_juros(indicador)}). "
            "Informação macroeconômica; não é um sinal de compra isolado."
        )

    with open(ARQUIVO_CONFIG, "w", encoding="utf-8") as arquivo:
        json.dump(CFG_CONFIG, arquivo, ensure_ascii=False, indent=2)
        arquivo.write("\n")


if __name__ == "__main__":
    main()
