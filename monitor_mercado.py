import os
import json
import hashlib
import re
import csv
import math
import string
import copy
from functools import lru_cache
from html import escape
from numbers import Real
from urllib.parse import urlencode
from concurrent.futures import ThreadPoolExecutor, as_completed
from io import StringIO
import requests
import yfinance as yf
from yfinance.data import YfData
import pandas as pd
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from ta.momentum import StochRSIIndicator, RSIIndicator
from ta.trend import EMAIndicator
from bs4 import BeautifulSoup
from painel_cache import hash_config_geracao, hash_busca, ler_config, painel_compativel, registrar_painel
from estrategia import validar_estrategias, avaliar_estrategias, encadear_etapas, descrever_regra, descrever_resultado
from backtest import executar_backtest
from agente import Agente

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
BRAPI_TOKEN = os.environ.get("BRAPI_TOKEN", "").strip()
LINK_PAINEL = "https://danillosrangel.github" + ".io/meuradar/"


def link_pagina_ativo(classe, ticker):
    if (
        not isinstance(classe, str) or not classe.strip()
        or not isinstance(ticker, str) or not ticker.strip()
    ):
        raise ValueError("Classe e ticker são necessários para criar o link do ativo.")
    parametros = urlencode({"classe": classe, "ativo": ticker})
    return f"{LINK_PAINEL}ativo.html?{parametros}"


ARQUIVO_CONFIG = os.environ.get("MONITOR_CONFIG", "config_filtros.json")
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


BINANCE_API_BASE_URL = "https://api." + "binance.com"
BINANCE_DATA_API_BASE_URL = "https://data-api." + "binance.vision"
_CAMBIO_USD_BRL_CACHE = None
_CAMBIO_USD_BRL_ERRO = None


def carregar_config():
    dados = ler_config(ARQUIVO_CONFIG)
    obrigatorios = (
        "geral",
        "cache_mercado",
        "simulacao_acumulacao",
        "sinais_entrada",
        "legendas_status",
        "macro",
        "alocacao_pilares",
        "indicadores",
        "fontes_dados",
        "perfis_filtros",
        "classes",
        "estrategias",
    )
    ausentes = [chave for chave in obrigatorios if chave not in dados]
    if ausentes:
        raise ValueError(
            f"{ARQUIVO_CONFIG} sem seções obrigatórias: {', '.join(ausentes)}."
        )
    validar_configuracao(dados)
    return dados


def validar_configuracao(configuracao):
    validar_estrategias(configuracao["estrategias"])
    limite = configuracao["geral"].get("limite_candidatos")
    if isinstance(limite, bool) or not isinstance(limite, int) or limite < 1:
        raise ValueError("O limite de candidatos por mercado deve ser um inteiro positivo.")
    cache_mercado = configuracao.get("cache_mercado")
    if not isinstance(cache_mercado, dict) or any(
        isinstance(cache_mercado.get(chave), bool)
        or not isinstance(cache_mercado.get(chave), int)
        or not 1 <= cache_mercado[chave] <= 365
        for chave in ("dias_sem_historico", "dias_historico_curto")
    ):
        raise ValueError("Os prazos de reavaliação de históricos devem ter entre 1 e 365 dias.")
    acumulacao = configuracao.get("simulacao_acumulacao")
    capital_inicial = (
        acumulacao.get("capital_inicial_brl") if isinstance(acumulacao, dict) else None
    )
    aporte_mensal = (
        acumulacao.get("aporte_mensal_brl") if isinstance(acumulacao, dict) else None
    )
    if (
        isinstance(capital_inicial, bool) or not isinstance(capital_inicial, Real)
        or not math.isfinite(capital_inicial) or capital_inicial <= 0
        or isinstance(aporte_mensal, bool) or not isinstance(aporte_mensal, Real)
        or not math.isfinite(aporte_mensal) or aporte_mensal < 0
    ):
        raise ValueError("O capital inicial deve ser positivo e o aporte mensal não negativo.")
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
        "cruzamento": {"direcao", "tempo", "quando", "explicacao"},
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
CFG_CACHE_MERCADO = CFG_CONFIG["cache_mercado"]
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
AGENTE = Agente()

RSI_PERIODO = CFG_GERAL["rsi_periodo"]
K_SUAVIZACAO = CFG_GERAL["k_suavizacao"]
D_SUAVIZACAO = CFG_GERAL["d_suavizacao"]
HASH_CONFIG_GERACAO = hash_config_geracao(CFG_CONFIG, AGENTE.config)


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


def formatar_tipo_fii(segmento):
    if (
        not isinstance(segmento, str)
        or not segmento.strip()
        or segmento.strip() in ("—", "-")
    ):
        return "Não informado"

    segmento = segmento.strip()
    texto = segmento.casefold()
    if "fundo de fundos" in texto or "fof" in texto:
        tipo = "FOF"
    elif any(chave in texto for chave in (
        "título", "titulos", "val. mob.", "recebível", "recebivel", "papel",
    )):
        tipo = "Papel"
    elif "multicategoria" in texto or "híbrido" in texto or "hibrido" in texto:
        tipo = "Híbrido"
    elif "desenvolvimento" in texto:
        tipo = "Desenvolvimento"
    elif "fiagro" in texto or "agro" in texto:
        tipo = "Fiagro"
    elif "outro" in texto:
        tipo = "Outro"
    elif any(chave in texto for chave in (
        "tijolo", "logíst", "logist", "shopping", "escrit", "laje",
        "varejo", "residencial", "industrial", "hotel", "hospital",
        "educa", "agência", "agencia", "renda urbana", "comercial",
        "imóv", "imov",
    )):
        tipo = "Tijolo"
    else:
        tipo = "Outro"
    return f"{tipo} — {segmento}"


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


def obter_universo_b3_dinamico():
    headers = HEADERS_FUNDAMENTUS
    ativos = []
    acoes_conhecidas = set()
    cotacoes_brapi = {}
    fiis_disponiveis = set()

    def aplicar_cotacoes_recentes():
        return [
            ativo[:12] + (
                cotacoes_brapi.get(
                    ativo[0].replace(".SA", "")
                ),
            ) + ativo[13:]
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
        if "Liq.2meses" not in acoes and any(
            cfg.get("fonte") == "acoes_b3" for cfg in CONFIG_CLASSES.values()
        ):
            raise ValueError("Fundamentus não informou o volume financeiro das ações.")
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
        ].sort_values("Liq_num", ascending=False).drop_duplicates("Papel").head(
            CFG_CONFIG["geral"]["limite_candidatos"]
        ).copy()

        for classe_id, cfg in CONFIG_CLASSES.items():
            if cfg.get("fonte") != "acoes_b3":
                continue
            filtradas = aplicar_filtros_configuraveis(
                acoes, cfg, mapeamento_acoes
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
            filtradas = filtradas.drop_duplicates(subset=["Papel"])
            for _, linha in filtradas.iterrows():
                ativos.append((
                    f"{linha['Papel']}.SA",
                    classe_id,
                    float(linha["Liq_num"]),
                    f"{linha['DY_num']:.1f}%" if pd.notna(linha["DY_num"]) else "—",
                    f"{linha['PL_num']:.1f}" if pd.notna(linha["PL_num"]) else "—",
                    f"{linha['PVP_num']:.2f}" if pd.notna(linha["PVP_num"]) else "—",
                    "—",
                    f"{linha['Cresc_num']:.1f}%" if pd.notna(linha["Cresc_num"]) else "—",
                    f"{linha['ROE_num']:.1f}%" if pd.notna(linha["ROE_num"]) else "—",
                    f"{linha['Margem_num']:.1f}%" if pd.notna(linha["Margem_num"]) else "—",
                    f"{linha['Div_PL_num']:.2f}" if pd.notna(linha["Div_PL_num"]) else "—",
                    "—",
                    float(linha["Preco_num"]), None, "fundamentus_acoes",
                ))
            print(f"Fundamentus {classe_id} -> candidatos: {len(filtradas)}")
    except Exception as erro:
        raise RuntimeError(f"Erro ao buscar ações brasileiras no Fundamentus: {erro}") from erro

    for classe_id, cfg in CONFIG_CLASSES.items():
        if cfg.get("fonte") != "fii_b3":
            continue
        try:
            url = "https://www.funda" + "mentus.com.br/fii_resultado.php"
            fiis = ler_tabela_fundamentus(url, headers)
            if fiis.empty:
                continue
            fiis["Papel"] = fiis["Papel"].astype(str).str.strip()
            col_liq = next((c for c in fiis.columns if "Liq" in str(c)), None)
            if col_liq is None:
                raise ValueError("Fundamentus não informou o volume financeiro dos FIIs.")
            col_dy = next(c for c in fiis.columns if "Yield" in str(c))
            col_pvp = next(c for c in fiis.columns if "P/VP" in str(c))
            col_vac = next(c for c in fiis.columns if "Vac" in str(c))
            col_preco = next(
                (c for c in fiis.columns if "Cot" in str(c)), None
            )
            fiis["Liq_num"] = limpar_numero_br(fiis[col_liq]) if col_liq else float("nan")
            fiis["DY_num"] = limpar_numero_br(fiis[col_dy])
            fiis["PVP_num"] = limpar_numero_br(fiis[col_pvp])
            fiis["Vacancia_num"] = limpar_numero_br(fiis[col_vac])
            fiis["Preco_num"] = (
                limpar_numero_br(fiis[col_preco])
                if col_preco else float("nan")
            )
            fiis["Valor_Total_num"] = (
                limpar_numero_br(fiis["Valor de Mercado"])
                if "Valor de Mercado" in fiis else float("nan")
            )
            fiis = fiis.loc[
                (fiis["Preco_num"] > 0) & (fiis["Liq_num"] > 0)
            ].sort_values("Liq_num", ascending=False).drop_duplicates("Papel").head(
                CFG_CONFIG["geral"]["limite_candidatos"]
            ).copy()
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
            for _, linha in fiis.drop_duplicates("Papel").iterrows():
                ativos.append((
                    f"{linha['Papel']}.SA", classe_id, float(linha["Liq_num"]),
                    f"{linha['DY_num']:.1f}%", "—", f"{linha['PVP_num']:.2f}",
                    f"{linha['Vacancia_num']:.1f}%", "—", "—", "—", "—",
                    formatar_tipo_fii(linha.get("Segmento")),
                    float(linha["Preco_num"]),
                    float(linha["Valor_Total_num"])
                    if pd.notna(linha["Valor_Total_num"]) else None,
                    "fundamentus_fii",
                ))
            fiis_disponiveis.add(classe_id)
        except Exception as erro:
            print(f"Erro ao buscar FIIs no Fundamentus: {erro}")

    try:
        url = "https://" + "brapi.dev" + "/api/quote/list"
        itens_brapi = []
        for tipo_brapi in ("stock", "fund"):
            pagina = 1
            while True:
                resposta = requests.get(
                    url, params={"type": tipo_brapi, "limit": 2000, "page": pagina}, timeout=20
                )
                resposta.raise_for_status()
                dados = resposta.json()
                if not isinstance(dados, dict) or not isinstance(dados.get("stocks"), list):
                    raise ValueError(f"Lista Brapi inválida para {tipo_brapi}.")
                itens_brapi.extend(dados["stocks"])
                if not dados.get("hasNextPage"):
                    break
                pagina += 1
        candidatos = []
        for item in itens_brapi:
            ticker = str(item.get("stock", "")).strip()
            nome = str(item.get("name", "")).upper()
            tipo = str(item.get("type", "")).lower()
            try:
                preco = float(item.get("close", 0) or 0)
            except (TypeError, ValueError):
                print(f"Brapi: preço inválido para {ticker}.")
                continue
            try:
                volume = float(item.get("volume", 0) or 0)
            except (TypeError, ValueError):
                print(f"Brapi: volume indisponível para {ticker}.")
                volume = float("nan")
            volume_financeiro = volume * preco
            if ticker and preco > 0:
                cotacoes_brapi[ticker] = preco
            if not ticker or tipo != "fund" or ticker in acoes_conhecidas:
                continue
            if not math.isfinite(preco) or preco <= 0:
                continue
            subtipo = str(item.get("subType", "")).lower()
            fonte_candidata = "fii_b3" if subtipo == "fii" or "FII" in nome else "etf_b3"
            if subtipo and subtipo not in ("fii", "etf"):
                continue
            for classe, cfg in CONFIG_CLASSES.items():
                if cfg.get("fonte") != fonte_candidata or classe in fiis_disponiveis:
                    continue
                candidatos.append({
                    "ticker": ticker,
                    "Classe": classe,
                    "Preco_num": preco,
                    "Liq_num": volume_financeiro,
                    "Volume_num": volume,
                    "Valor_Total_num": item.get("market_cap"),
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
            grupo = grupo.loc[
                grupo["Liq_num"].map(math.isfinite) & (grupo["Liq_num"] > 0)
            ].sort_values("Liq_num", ascending=False).drop_duplicates("ticker").head(
                CFG_CONFIG["geral"]["limite_candidatos"]
            )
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
                    ("DY", "PVP", "Vacancia")
                    if cfg.get("fonte") == "fii_b3"
                    else ()
                ),
            )
            grupo = grupo.sort_values("Liq_num", ascending=False)
            for _, linha in grupo.iterrows():
                ativos.append((
                    f"{linha['ticker']}.SA", classe_id, float(linha["Liq_num"]), "—", "—", "—",
                    "—", "—", "—", "—", "—",
                    "Não informado" if cfg.get("fonte") == "fii_b3" else "—",
                    float(linha["Preco_num"]), linha["Valor_Total_num"], "brapi",
                ))
    except Exception as erro:
        raise RuntimeError(f"Erro ao buscar ETFs e FIIs na brapi: {erro}") from erro

    return aplicar_cotacoes_recentes()


def carregar_historico():
    if os.path.exists(ARQUIVO_HISTORICO):
        with open(ARQUIVO_HISTORICO, "r") as f:
            return json.load(f)
    return {}


def salvar_historico(historico):
    with open(ARQUIVO_HISTORICO, "w") as f:
        json.dump(historico, f, indent=2)


class Telegram:
    def __init__(self, token, chat_id, link):
        self.url = "https://" + "api.telegram.org/bot" + token
        self.chat_id = str(chat_id)
        self.link = link

    def enviar(
        self, mensagem, historico=None, destinatarios=None, link=None,
        rotulo_link="Abrir painel",
    ):
        if destinatarios is None:
            destinatarios = {self.chat_id} | set(
                str(uid) for uid in (historico or {}).get("INSCRITOS", [])
            )
        sucesso = True
        for uid in destinatarios:
            try:
                resp = requests.post(
                    self.url + "/sendMessage",
                    json={
                        "chat_id": uid,
                        "text": (
                            f"{mensagem}\n\n📊 {rotulo_link}: "
                            f"{self.link if link is None else link}"
                        ),
                        "disable_web_page_preview": True,
                    },
                    timeout=15,
                )
                if resp.status_code != 200:
                    sucesso = False
                    print(f"Erro Telegram para {uid} ({resp.status_code}): {resp.text}")
                elif not resp.json().get("ok"):
                    sucesso = False
                    print(f"Telegram não confirmou a entrega para {uid}.")
            except (requests.RequestException, ValueError, AttributeError) as erro:
                sucesso = False
                print(f"Erro ao conectar Telegram para {uid}: {erro}")
        return sucesso

    def verificar_comandos(self, historico):
        params = {"offset": historico.get("LAST_UPDATE_ID", 0) + 1, "timeout": 5}
        inscritos = set(str(uid) for uid in historico.get("INSCRITOS", [self.chat_id]))
        inscritos.add(self.chat_id)
        try:
            resposta = requests.get(self.url + "/getUpdates", params=params, timeout=10)
            resposta.raise_for_status()
            dados = resposta.json()
            if not dados.get("ok"):
                print("Telegram recusou a consulta de comandos.")
                return False
            maior_id = historico.get("LAST_UPDATE_ID", 0)
            novos = set()
            for item in dados.get("result", []):
                maior_id = max(maior_id, item.get("update_id", 0))
                mensagem = item.get("message", {})
                uid = str(mensagem.get("chat", {}).get("id", ""))
                texto = mensagem.get("text", "").strip().lower()
                if uid and (texto.startswith("/start") or texto.startswith("/mercado")):
                    inscritos.add(uid)
                    novos.add(uid)
            historico["INSCRITOS"] = list(inscritos)
            historico["LAST_UPDATE_ID"] = maior_id
            salvar_historico(historico)
            if novos:
                return self.enviar(
                    "🤖 Radar de Investimentos ativo. As estratégias habilitadas são avaliadas periodicamente.",
                    destinatarios=novos,
                )
            return True
        except (requests.RequestException, ValueError, TypeError) as erro:
            print(f"Erro ao ler comandos do Telegram: {erro}")
            return False


TELEGRAM = Telegram(TELEGRAM_TOKEN, CHAT_ID, LINK_PAINEL)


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
        if not isinstance(simbolo, str) or last_price is None:
            continue
        if simbolo.endswith("USDT") and simbolo not in ignorados:
            if not any(
                x in simbolo for x in ["UPUSDT", "DOWNUSDT", "BULLUSDT", "BEARUSDT"]
            ):
                try:
                    preco = float(last_price)
                except (TypeError, ValueError):
                    continue
                try:
                    volume_usdt = float(quote_volume)
                    if not math.isfinite(volume_usdt) or volume_usdt < 0:
                        raise ValueError("volume não finito ou negativo")
                except (TypeError, ValueError):
                    print(f"Volume de 24h indisponível para {simbolo}.")
                    volume_usdt = None
                if math.isfinite(preco) and preco > 0:
                    pares_validos.append((simbolo, volume_usdt, preco))

    pares_validos.sort(key=lambda x: x[1] if x[1] is not None else -1, reverse=True)
    return pares_validos[:top_n]


def obter_criptos_volume_semanal(ativos):
    resultados = []
    for inicio in range(0, len(ativos), 100):
        lote = ativos[inicio:inicio + 100]
        simbolos = [ativo[0] for ativo in lote]
        erros = []
        for base in (BINANCE_API_BASE_URL, BINANCE_DATA_API_BASE_URL):
            try:
                resposta = requests.get(
                    f"{base}/api/v3/ticker",
                    params={"symbols": json.dumps(simbolos, ensure_ascii=False, separators=(",", ":")), "windowSize": "7d", "type": "MINI"},
                    timeout=30,
                )
                resposta.raise_for_status()
                dados = resposta.json()
                if not isinstance(dados, list):
                    raise ValueError("Resposta semanal Binance sem lista de pares.")
                por_simbolo = {item["symbol"]: item for item in dados if isinstance(item, dict) and "symbol" in item}
                if set(por_simbolo) != set(simbolos):
                    raise ValueError("Resposta semanal Binance incompleta.")
                for simbolo, volume_24h, preco in lote:
                    volume = float(por_simbolo[simbolo]["quoteVolume"])
                    if not math.isfinite(volume) or volume < 0:
                        raise ValueError(f"Volume semanal inválido para {simbolo}.")
                    resultados.append((simbolo, volume / 7, preco, volume_24h))
                break
            except (requests.RequestException, ValueError, TypeError, KeyError) as erro:
                # Não reutiliza uma resposta parcialmente processada no próximo servidor.
                resultados = resultados[:inicio]
                erros.append(f"{base}: {erro}")
        else:
            raise RuntimeError("Não foi possível obter volume semanal da Binance: " + " | ".join(erros))
    return sorted(resultados, key=lambda ativo: ativo[1], reverse=True)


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


def ajustar_historico_yahoo(df):
    obrigatorias = {"Open", "High", "Low", "Close", "Adj Close", "Volume"}
    if not obrigatorias.issubset(df.columns):
        raise ValueError("Histórico Yahoo sem preços ajustados ou não ajustados.")
    df = df.copy()
    df["Close_Liquidez"] = df["Close"]
    fator = df["Adj Close"] / df["Close"]
    for coluna in ("Open", "High", "Low"):
        df[coluna] = df[coluna] * fator
    df["Close"] = df.pop("Adj Close")
    return df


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
                    df["Close_Liquidez"] = df["Close"]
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
        auto_adjust=False,
        timeout=30,
    )
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    if df.empty:
        return df
    df = ajustar_historico_yahoo(df)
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


def ler_cache_historico(
    fonte, ticker, data_referencia, preco_referencia, somente_falha=False
):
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
            and (cache.get("motivo_falha") in ("sem_historico", "historico_curto") or mesmo_preco)
        ):
            return None, "falha_cacheada"
        if somente_falha:
            return None, "sem_falha_cacheada"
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
    fonte, ticker, data_referencia, preco_referencia, historico, falha_ate=None,
    motivo_falha=None,
):
    caminho = caminho_cache_historico(fonte, ticker)
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    registro = {
        "data_referencia": data_referencia,
        "preco_referencia": preco_referencia,
        "falha_ate": falha_ate or 0,
        "motivo_falha": motivo_falha,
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
    exigir_atualizacao=False,
):
    historico, estado = ler_cache_historico(
        fonte, ticker, data_referencia, preco_referencia
    )
    if estado == "inalterado" and not atualizar_volume and not exigir_atualizacao:
        return historico
    if estado == "falha_cacheada":
        return None
    atualizacao = buscar_recente() if historico is not None else buscar_completo()
    if (
        atualizacao is None
        or atualizacao.empty
        or "Close" not in atualizacao.columns
    ):
        if exigir_atualizacao:
            print(f"Histórico atualizado indisponível para {ticker}; confirmação adiada.")
            return None
        if historico is not None:
            print(f"Histórico recente indisponível para {ticker}; mantendo o cache.")
            return historico
        salvar_cache_historico(
            fonte,
            ticker,
            data_referencia,
            preco_referencia,
            None,
            datetime.now(timezone.utc).timestamp() + CFG_CACHE_MERCADO["dias_sem_historico"] * 86400,
            motivo_falha="sem_historico",
        )
        print(f"{ticker}: histórico indisponível; consulta adiada por {CFG_CACHE_MERCADO['dias_sem_historico']} dias.")
        return None
    if exigir_atualizacao and pd.Timestamp(atualizacao.index[-1]).date().isoformat() != data_referencia:
        print(f"Histórico atualizado de {ticker} não inclui o fechamento de {data_referencia}.")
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
            datetime.now(timezone.utc).timestamp() + CFG_CACHE_MERCADO["dias_historico_curto"] * 86400,
            motivo_falha="historico_curto",
        )
        print(f"{ticker}: apenas {len(historico)} de {minimo_barras} candles; reavaliação em {CFG_CACHE_MERCADO['dias_historico_curto']} dias.")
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
        return df_dia["Close"].resample("ME").last().dropna()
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


def obter_semanais_com_diario_confirmado(df_sem, diario_confirmado, fonte):
    semanal = df_sem["Close"]
    if diario_confirmado.empty or semanal.empty:
        return semanal.iloc[:0]
    frequencia = "W-SUN" if fonte == "cripto_binance" else "W-FRI"
    ultimo_dia = pd.Timestamp(diario_confirmado.index[-1]).tz_localize(None)
    periodo_atual = ultimo_dia.to_period(frequencia)
    periodos = pd.DatetimeIndex(semanal.index).tz_localize(None).to_period(frequencia)
    semanal = semanal.loc[periodos <= periodo_atual].copy()
    if semanal.empty or periodos[periodos <= periodo_atual][-1] != periodo_atual:
        raise ValueError("Histórico semanal não contém o período do último diário confirmado.")
    semanal.iloc[-1] = diario_confirmado.iloc[-1]
    return semanal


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


def resumir_gatilhos_alerta(gatilhos):
    rotulos = {
        "ignição semanal com RSI em alta": "ignição semanal",
        "cruzamento diário com K semanal ≤ 20": "cruzamento diário",
        "divergências semanal e diária": "divergências RSI semanal/diária",
    }
    return " + ".join(
        rotulos.get(gatilho, "outro gatilho técnico")
        for gatilho in gatilhos
    ) or "gatilho técnico confirmado"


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


def regra_estrategia_ativa(indicador, tipos, operadores=None):
    def corresponde(regra):
        if regra["tipo"] == "grupo":
            return any(corresponde(filho) for filho in regra["condicoes"])
        return (
            regra["tipo"] in tipos
            and regra["periodo"] == indicador["periodo"]
            and regra["tempo"] == indicador["timeframe"]
            and (operadores is None or regra["operador"] in operadores)
        )
    return any(
        perfil["ativa"] and any(corresponde(etapa["regra"]) for etapa in perfil["etapas"])
        for perfil in CFG_CONFIG["estrategias"]
    )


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
        and regra_estrategia_ativa(indicador, {"DIVERGENCIA_RSI"})
    ):
        divergencia = sinais.get(
            "Divergencia_Sem" if timeframe == "1wk" else "Divergencia_Dia"
        )
        if isinstance(divergencia, str) and divergencia in ("Clássica", "Oculta"):
            adicionar_divergencia(divergencia, "alta", "🔀⬆️")
        divergencia_baixa = condicoes_internas.get(f"div_{timeframe}")
        if divergencia_baixa in ("Clássica", "Oculta"):
            adicionar_divergencia(divergencia_baixa, "baixa", "🔀⬇️")
    if indicador["tipo"] == "SRSI" and regra_estrategia_ativa(
        indicador, {"SRSI_K"}, {"cruza_acima", "cruza_abaixo"}
    ):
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
                tempo={"1d": "diário", "1wk": "semanal", "1mo": "mensal"}[timeframe],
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


@lru_cache(maxsize=1)
def hash_codigo_estrategias():
    digest = hashlib.sha256()
    for caminho in (
        __file__,
        os.path.join(os.path.dirname(__file__), "estrategia.py"),
    ):
        with open(caminho, "rb") as arquivo:
            digest.update(arquivo.read())
    return digest.hexdigest()


def caminho_cache_estrategia(fonte, ticker):
    identificador = hashlib.sha256(
        f"{fonte}:{ticker}".encode("utf-8")
    ).hexdigest()
    return os.path.join(DIR_CACHE_MERCADO, "estrategias", f"{identificador}.json")


def chave_cache_estrategia(
    fonte, ticker, agora, perfis, df_sem, df_dia
):
    diario = obter_fechamentos_tempo_grafico(df_sem, df_dia, "1d")
    diarios_confirmados = obter_fechamentos_diarios_confirmados(
        diario, fonte, agora
    )
    payload = {
        "versao": 1,
        "codigo": hash_codigo_estrategias(),
        "fonte": fonte,
        "ticker": ticker,
        "data": agora.date().isoformat(),
        "diarios_confirmados": len(diarios_confirmados),
        "ultimo_diario_confirmado": (
            str(diarios_confirmados.index[-1])
            if not diarios_confirmados.empty else None
        ),
        "semana_fechada": _periodo_fechado_agora("1wk", fonte, agora),
        "mes_fechado": _periodo_fechado_agora("1mo", fonte, agora),
        "perfis": perfis,
        "divergencia": CFG_SINAIS_ENTRADA["divergencia_rsi"],
        "suavizacao": [K_SUAVIZACAO, D_SUAVIZACAO],
    }
    digest = hashlib.sha256(
        json.dumps(
            payload, sort_keys=True, ensure_ascii=False, default=str
        ).encode("utf-8")
    )
    for historico in (df_sem, df_dia):
        serie = (
            historico["Close"]
            if "Close" in historico.columns
            else pd.Series(dtype=float)
        )
        digest.update(pd.util.hash_pandas_object(serie, index=True).values.tobytes())
    return digest.hexdigest()


def avaliar_perfis_estrategia(
    df_sem, df_dia, fonte, agora=None, perfis=None, ticker=None
):
    agora = _obter_agora_fonte(fonte, agora)
    perfis_ativos = CFG_CONFIG["estrategias"] if perfis is None else perfis
    chave_cache = None
    caminho_cache = None
    if ticker is not None:
        chave_cache = chave_cache_estrategia(
            fonte, ticker, agora, perfis_ativos, df_sem, df_dia
        )
        caminho_cache = caminho_cache_estrategia(fonte, ticker)
        if os.path.exists(caminho_cache):
            try:
                with open(caminho_cache, "r", encoding="utf-8") as arquivo:
                    cache = json.load(arquivo)
                resultados_cache = cache.get("resultados")
                if (
                    cache.get("chave") == chave_cache
                    and isinstance(resultados_cache, list)
                ):
                    return resultados_cache
            except (OSError, ValueError, TypeError, AttributeError) as erro:
                print(f"Cache de estratégias inválido para {ticker}: {erro}")

    def divergencia(serie, rsi, regra):
        config = CFG_SINAIS_ENTRADA["divergencia_rsi"]
        tempo = regra["tempo"]
        janela = config["janela_por_tempo"][tempo]
        if len(serie) < janela or rsi.tail(janela).notna().sum() < config["ordem_pivo"] * 2 + 2:
            return None, None
        dados = pd.DataFrame({"Close": serie, "rsi": rsi})
        detector = detectar_divergencia_alta if regra["operador"] == "alta" else detectar_divergencia_baixa
        resultado = detector(
            dados, janela=janela, ordem=config["ordem_pivo"],
            recencia_max_periodos=config["recencia_max_periodos_por_tempo"][tempo],
            distancia_min_periodos=config["distancia_min_periodos"],
            coluna_oscilador="rsi", tipos_aceitos=config["tipos_aceitos"],
        )
        return bool(resultado), resultado

    diario_confirmado = obter_fechamentos_diarios_confirmados(df_dia["Close"], fonte, agora)
    resultados = []
    for perfil in perfis_ativos:
        if not perfil["ativa"]:
            continue
        somente_fechamento = perfil.get("confirmacao_gatilho", "horaria") == "fechamento"
        diario = df_dia.iloc[:len(diario_confirmado)] if somente_fechamento else df_dia

        def obter_serie(tempo, candle):
            if somente_fechamento and tempo == "1wk":
                serie = obter_semanais_com_diario_confirmado(df_sem, diario_confirmado, fonte)
            else:
                serie = obter_fechamentos_tempo_grafico(df_sem, diario, tempo)
            if candle == "fechado":
                if tempo == "1d":
                    return diario_confirmado
                return _remover_periodo_em_formacao(serie, tempo, fonte, agora)
            return serie

        avaliados = avaliar_estrategias(
            [perfil], obter_serie, divergencia, (K_SUAVIZACAO, D_SUAVIZACAO),
        )
        if somente_fechamento:
            for resultado in avaliados:
                resultado["data_fechamento"] = (
                    pd.Timestamp(diario_confirmado.index[-1]).date().isoformat()
                    if not diario_confirmado.empty else None
                )
        resultados.extend(avaliados)
    if caminho_cache is not None:
        os.makedirs(os.path.dirname(caminho_cache), exist_ok=True)
        temporario = f"{caminho_cache}.tmp"
        with open(temporario, "w", encoding="utf-8") as arquivo:
            json.dump(
                {"chave": chave_cache, "resultados": resultados},
                arquivo, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
            )
        os.replace(temporario, caminho_cache)
    return resultados


def obter_historico_cambio_usd_brl():
    global _CAMBIO_USD_BRL_CACHE, _CAMBIO_USD_BRL_ERRO
    if _CAMBIO_USD_BRL_ERRO is not None:
        raise RuntimeError(
            "Falha anterior ao consultar o histórico USD/BRL."
        ) from _CAMBIO_USD_BRL_ERRO
    if _CAMBIO_USD_BRL_CACHE is not None:
        return _CAMBIO_USD_BRL_CACHE.copy()
    hoje = datetime.now(timezone.utc).date()
    caminho_cache = os.path.join(DIR_CACHE_MERCADO, "cambio_usd_brl.json")
    if os.path.exists(caminho_cache):
        try:
            with open(caminho_cache, encoding="utf-8") as arquivo:
                cache = json.load(arquivo)
            if cache.get("data_referencia") == hoje.isoformat():
                valores_cache = {
                    pd.Timestamp(item["data"]): float(item["valor"])
                    for item in cache["observacoes"]
                }
                cambio_cache = pd.Series(valores_cache, dtype=float).sort_index()
                if (
                    not cambio_cache.empty and cambio_cache.notna().all()
                    and (cambio_cache > 0).all()
                    and cambio_cache.map(lambda valor: math.isfinite(float(valor))).all()
                ):
                    _CAMBIO_USD_BRL_CACHE = cambio_cache
                    return cambio_cache.copy()
                raise ValueError("O cache USD/BRL contém valores inválidos.")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as erro:
            print(f"Cache USD/BRL inválido; consultando o Banco Central: {erro}")
    try:
        inicio = hoje.replace(year=hoje.year - 10)
    except ValueError:
        inicio = hoje.replace(year=hoje.year - 10, day=28)
    try:
        resposta = requests.get(
            "https://api.bcb.gov.br/dados/serie/bcdata.sgs.1/dados",
            params={
                "formato": "json",
                "dataInicial": inicio.strftime("%d/%m/%Y"),
                "dataFinal": hoje.strftime("%d/%m/%Y"),
            },
            timeout=30,
        )
        resposta.raise_for_status()
        observacoes = resposta.json()
        if not isinstance(observacoes, list) or not observacoes:
            raise ValueError("O Banco Central não retornou o histórico USD/BRL.")
        valores = {}
        for item in observacoes:
            if (
                not isinstance(item, dict) or not isinstance(item.get("data"), str)
                or not isinstance(item.get("valor"), str)
            ):
                raise ValueError("A resposta do Banco Central contém uma cotação inválida.")
            data = pd.to_datetime(item["data"], format="%d/%m/%Y")
            valores[pd.Timestamp(data)] = float(item["valor"].replace(",", "."))
        cambio = pd.Series(valores, dtype=float).sort_index()
        if (
            cambio.empty or cambio.isna().any() or (cambio <= 0).any()
            or not cambio.map(lambda valor: math.isfinite(float(valor))).all()
        ):
            raise ValueError("O histórico USD/BRL do Banco Central contém valores inválidos.")
    except (requests.RequestException, ValueError, KeyError, TypeError, OSError) as erro:
        _CAMBIO_USD_BRL_ERRO = erro
        raise
    try:
        os.makedirs(os.path.dirname(caminho_cache), exist_ok=True)
        temporario = f"{caminho_cache}.tmp"
        with open(temporario, "w", encoding="utf-8") as arquivo:
            json.dump({
                "data_referencia": hoje.isoformat(),
                "observacoes": [
                    {"data": data.date().isoformat(), "valor": float(valor)}
                    for data, valor in cambio.items()
                ],
            }, arquivo, separators=(",", ":"), allow_nan=False)
        os.replace(temporario, caminho_cache)
    except OSError as erro:
        print(f"Não foi possível persistir o cache USD/BRL: {erro}")
    _CAMBIO_USD_BRL_CACHE = cambio
    return cambio.copy()


def alinhar_cambio_backtest(indice, fonte):
    if fonte in {"acoes_b3", "fii_b3", "etf_b3"}:
        cambio = pd.Series(1.0, index=indice)
        return cambio, cambio.copy()
    if fonte not in {"acoes_sp500", "cripto_binance"}:
        raise ValueError(f"Fonte de cotação sem conversão configurada: {fonte}.")
    historico = obter_historico_cambio_usd_brl()
    observacoes = [
        (pd.Timestamp(data).date(), float(valor))
        for data, valor in historico.items()
    ]
    valores_abertura = []
    valores_fechamento = []
    ultima_taxa = None
    indice_observacao = 0
    for data in indice:
        dia = pd.Timestamp(data).date()
        while (
            indice_observacao < len(observacoes)
            and observacoes[indice_observacao][0] < dia
        ):
            ultima_taxa = observacoes[indice_observacao][1]
            indice_observacao += 1
        if ultima_taxa is None:
            raise ValueError("Não há cotação USD/BRL anterior ao início do histórico do ativo.")
        valores_abertura.append(ultima_taxa)
        taxa_fechamento = ultima_taxa
        if (
            indice_observacao < len(observacoes)
            and observacoes[indice_observacao][0] == dia
        ):
            taxa_fechamento = observacoes[indice_observacao][1]
            ultima_taxa = taxa_fechamento
            indice_observacao += 1
        valores_fechamento.append(taxa_fechamento)
    return (
        pd.Series(valores_abertura, index=indice, dtype=float),
        pd.Series(valores_fechamento, index=indice, dtype=float),
    )


def calcular_backtest_ativo(historico, fonte, identificador, agora=None):
    agora = _obter_agora_fonte(fonte, agora)
    fechamentos = obter_fechamentos_diarios_confirmados(historico["Close"], fonte, agora)
    dados = historico.loc[fechamentos.index, ["Open", "Close"]].copy()
    cambio, cambio_fechamento = alinhar_cambio_backtest(dados.index, fonte)
    simulacao = {
        **CFG_CONFIG["simulacao_acumulacao"],
        "moeda_cotacao": (
            "BRL" if fonte in {"acoes_b3", "fii_b3", "etf_b3"}
            else "USDT" if fonte == "cripto_binance" else "USD"
        ),
        "incremento_unidades": 0.00000001 if fonte == "cripto_binance" else 1,
    }
    perfis = [perfil for perfil in CFG_CONFIG["estrategias"] if perfil["ativa"]]
    assinatura = hashlib.sha256()
    assinatura.update(pd.util.hash_pandas_object(dados, index=True).values.tobytes())
    assinatura.update(pd.util.hash_pandas_object(cambio, index=True).values.tobytes())
    assinatura.update(pd.util.hash_pandas_object(cambio_fechamento, index=True).values.tobytes())
    for arquivo_codigo in ("backtest.py", "estrategia.py", "monitor_mercado.py"):
        with open(os.path.join(os.path.dirname(__file__), arquivo_codigo), "rb") as arquivo:
            assinatura.update(arquivo.read())
    assinatura.update(json.dumps({
        "versao": 2, "fonte": fonte, "perfis": perfis,
        "simulacao_acumulacao": CFG_CONFIG["simulacao_acumulacao"],
        "sinais_entrada": CFG_SINAIS_ENTRADA,
        "suavizacao": [K_SUAVIZACAO, D_SUAVIZACAO],
    }, ensure_ascii=False, sort_keys=True).encode("utf-8"))
    chave = assinatura.hexdigest()
    caminho = caminho_cache_historico("backtest_v2", f"{fonte}:{identificador}")
    if os.path.exists(caminho):
        try:
            with open(caminho, encoding="utf-8") as arquivo:
                anterior = json.load(arquivo)
            if anterior["chave"] == chave:
                return anterior["resultado"]
        except (OSError, ValueError, KeyError, TypeError) as erro:
            print(f"Cache de backtest inválido para {identificador}: {erro}")

    def avaliar_dia(diario):
        semanal = diario.resample("W-SUN" if fonte == "cripto_binance" else "W-FRI").last()
        data = diario.index[-1]
        hora = 23 if fonte == "cripto_binance" else 16 if fonte == "acoes_sp500" else 18
        momento = data.to_pydatetime().replace(
            hour=hora, minute=59 if fonte == "cripto_binance" else 0,
            second=59 if fonte == "cripto_binance" else 0,
            microsecond=999999 if fonte == "cripto_binance" else 0,
        )
        return avaliar_perfis_estrategia(
            semanal, diario, fonte, momento, perfis
        )

    resultado = executar_backtest(
        dados, perfis, avaliar_dia,
        acumulacao=simulacao, cambio=cambio, cambio_fechamento=cambio_fechamento,
    )
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    temporario = f"{caminho}.tmp"
    with open(temporario, "w", encoding="utf-8") as arquivo:
        json.dump({"chave": chave, "resultado": resultado}, arquivo, ensure_ascii=False, allow_nan=False)
    os.replace(temporario, caminho)
    return resultado


def adicionar_backtests(registros):
    perfis = [perfil for perfil in CFG_CONFIG["estrategias"] if perfil["ativa"]]
    if not perfis:
        return
    print(f"Calculando backtests de {len(registros)} registros com estratégias ativas...")
    historicos_por_ativo = {}
    resultados_por_ativo = {}
    for registro in registros:
        registro.pop("Resultados_Backtest", None)
        registro.pop("Backtest_Erro", None)
        classe = CONFIG_CLASSES[registro["Classe"]]
        fonte = classe["fonte"]
        ativo = registro["Ativo"]
        chave_ativo = (fonte, ativo)
        if chave_ativo in resultados_por_ativo:
            resultado, erro = resultados_por_ativo[chave_ativo]
            if erro is not None:
                registro["Backtest_Erro"] = erro
            else:
                registro["Resultados_Backtest"] = resultado
            continue
        if fonte == "cripto_binance":
            caches = [("binance_daily_1000", f"{ativo}USDT"), ("binance_daily", f"{ativo}USDT")]
        elif fonte == "acoes_sp500":
            caches = [("sp500_liquidez_v2", ativo), ("sp500", ativo)]
        else:
            caches = [("b3_liquidez_v2", f"{ativo}.SA"), ("b3", f"{ativo}.SA")]
        historico = historicos_por_ativo.get(chave_ativo)
        if chave_ativo not in historicos_por_ativo:
            for origem, ticker in caches:
                historico, _ = ler_cache_historico(origem, ticker, "", None)
                if historico is not None:
                    break
            historicos_por_ativo[chave_ativo] = historico
        if historico is None:
            erro = "Histórico diário indisponível para o backtest."
            registro["Backtest_Erro"] = erro
            resultados_por_ativo[chave_ativo] = (None, erro)
            print(f"Backtest de {ativo}: histórico diário indisponível.")
            continue
        try:
            resultado = calcular_backtest_ativo(historico, fonte, ativo)
            resultado_json = json.dumps(
                resultado, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            )
            registro["Resultados_Backtest"] = resultado_json
            resultados_por_ativo[chave_ativo] = (resultado_json, None)
        except (
            requests.RequestException, ValueError, KeyError, TypeError, OSError, RuntimeError
        ) as erro:
            erro_formatado = f"Não foi possível calcular o backtest: {erro}"
            registro["Backtest_Erro"] = erro_formatado
            resultados_por_ativo[chave_ativo] = (None, erro_formatado)
            print(f"Backtest de {ativo} indisponível: {erro}")


def exportar_historicos_backtest(registros, diretorio="historicos_backtest"):
    os.makedirs(diretorio, exist_ok=True)
    if not any(perfil["ativa"] for perfil in CFG_CONFIG["estrategias"]):
        return 0

    grupos = {
        "acoes_b3": "b3",
        "fii_b3": "b3",
        "etf_b3": "b3",
        "acoes_sp500": "sp500",
        "cripto_binance": "cripto",
    }
    caches = {
        "cripto_binance": lambda ativo: (
            ("binance_daily_1000", f"{ativo}USDT"),
            ("binance_daily", f"{ativo}USDT"),
        ),
        "acoes_sp500": lambda ativo: (
            ("sp500_liquidez_v2", ativo),
            ("sp500", ativo),
        ),
    }
    caches_b3 = (
        ("b3_liquidez_v2", "{}.SA"),
        ("b3", "{}.SA"),
    )
    historicos = {}
    exportados = 0
    falhas_fonte = set()
    agora_por_fonte = {}

    for registro in registros:
        classe = CONFIG_CLASSES[registro["Classe"]]
        fonte = classe["fonte"]
        grupo = grupos.get(fonte)
        ticker = registro["Ativo"]
        if not grupo or not re.fullmatch(r"[A-Za-z0-9._-]+", ticker):
            continue
        chave = (fonte, ticker)
        caminho = os.path.join(diretorio, grupo, f"{ticker}.json")
        if chave in historicos:
            continue
        historicos[chave] = None

        if fonte == "cripto_binance":
            opcoes_cache = caches[fonte](ticker)
        elif fonte == "acoes_sp500":
            opcoes_cache = caches[fonte](ticker)
        else:
            opcoes_cache = tuple((origem, simbolo.format(ticker)) for origem, simbolo in caches_b3)
        historico = None
        for origem, simbolo in opcoes_cache:
            historico, _ = ler_cache_historico(origem, simbolo, "", None)
            if historico is not None:
                break
        if historico is None or historico.empty or not {"Open", "Close"}.issubset(historico.columns):
            print(f"Histórico para backtest indisponível: {ticker} ({fonte}).")
            continue

        try:
            if fonte not in agora_por_fonte:
                agora_por_fonte[fonte] = _obter_agora_fonte(fonte)
            agora = agora_por_fonte[fonte]
            datas = obter_fechamentos_diarios_confirmados(historico["Close"], fonte, agora).index
            dados = historico.loc[datas, ["Open", "Close"]]
            if dados.empty:
                print(f"Histórico confirmado vazio para backtest: {ticker} ({fonte}).")
                continue
            cambio, cambio_fechamento = alinhar_cambio_backtest(dados.index, fonte)
            conteudo = {
                "versao": 1,
                "fonte": fonte,
                "ticker": ticker,
                "dados": [
                    {
                        "data": pd.Timestamp(data).date().isoformat(),
                        "open": float(linha.Open),
                        "close": float(linha.Close),
                        "cambio_abertura": float(cambio.loc[data]),
                        "cambio_fechamento": float(cambio_fechamento.loc[data]),
                    }
                    for data, linha in dados.iterrows()
                ],
            }
            os.makedirs(os.path.dirname(caminho), exist_ok=True)
            temporario = f"{caminho}.tmp"
            with open(temporario, "w", encoding="utf-8") as arquivo:
                json.dump(conteudo, arquivo, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            os.replace(temporario, caminho)
            historicos[chave] = caminho
            exportados += 1
        except (
            requests.RequestException, ValueError, KeyError, TypeError, OSError, RuntimeError
        ) as erro:
            if fonte not in falhas_fonte:
                print(f"Não foi possível exportar históricos de {fonte}: {erro}")
                falhas_fonte.add(fonte)

    print(f"Históricos exportados para backtests sob demanda: {exportados}.")
    return exportados


def configuracao_atual_para_alerta():
    base = "https://raw.githubusercontent.com/danillosrangel/meuradar/main/"

    def baixar(arquivo):
        resposta = requests.get(
            base + arquivo, params={"t": datetime.now(timezone.utc).isoformat()},
            timeout=15, headers={"Cache-Control": "no-cache"},
        )
        resposta.raise_for_status()
        return resposta.json()

    try:
        config = baixar("config_filtros.json")
        config_agente = baixar("agente_config.json")
        if "estrategias" not in config:
            config["estrategias"] = baixar("estrategias.json")["estrategias"]
        if hash_busca(config, config_agente) != hash_busca(CFG_CONFIG, AGENTE.config):
            print("Alerta adiado: configuração alterada durante a varredura.")
            return False
        return True
    except (requests.RequestException, ValueError, KeyError, TypeError) as erro:
        print(f"Alerta adiado: não foi possível confirmar a configuração atual: {erro}")
        return False


def registrar_ativacao(historico, perfil, chave, resultado, momento):
    """Guarda quando o gatilho foi ativado e desativado e anota no resultado."""
    estados = historico.setdefault("ATIVACOES", {}).setdefault(perfil["id"], {})
    if estados.get("_revisao") != perfil["revisao"]:
        estados.clear()
        estados["_revisao"] = perfil["revisao"]
    registro = estados.get(chave)
    if resultado["compra"]:
        if not registro or registro.get("desativado_em"):
            registro = estados[chave] = {"ativado_em": momento, "desativado_em": None}
    elif registro and not registro.get("desativado_em"):
        registro["desativado_em"] = momento
    if registro:
        resultado.update(registro)


def descartar_sinais(historico, chave, momento):
    for estados in historico.setdefault("ALERTAS_ESTRATEGIAS", {}).values():
        estados.pop(chave, None)
    for estados in historico.get("ATIVACOES", {}).values():
        registro = estados.get(chave)
        if registro and not registro.get("desativado_em"):
            registro["desativado_em"] = momento


def avaliar_ativo_mtf(
    df_sem, df_dia, info, historico, hoje_str, hora_atual, permitir_alerta=True,
    permitir_alerta_fechamento=None,
):
    if df_sem.empty or len(df_dia) < 2:
        return None

    cfg_classe = CONFIG_CLASSES[info["classe"]]
    alertas_ativos = historico.setdefault("ALERTAS_ESTRATEGIAS", {})
    chave_alerta = f"{info['classe']}:{info['nome']}"
    preco = float(df_dia["Close"].iloc[-1])
    preco_fmt = info["fmt_preco"](preco)
    config_liquidez = cfg_classe.get("indicadores_prontos", {}).get("Liquidez")
    liquidez = info.get("liquidez_num")
    if not isinstance(liquidez, Real) or not math.isfinite(liquidez) or liquidez < 0:
        liquidez = None
    moeda = CFG_INDICADORES["prontos"]["Liquidez"]["unidade_por_fonte"][cfg_classe["fonte"]].split("/")[0]
    texto_liquidez = (
        f"{moeda} {liquidez:,.2f}/dia" if liquidez is not None else "—"
    )
    if liquidez is None:
        print(f"Volume financeiro indisponível para {info['nome']}.")
    regra_liquidez = (config_liquidez or {}).get("filtro")
    momento = f"{hoje_str}T{hora_atual}"
    if regra_liquidez and not avaliar_regra(liquidez, regra_liquidez, preco):
        descartar_sinais(historico, chave_alerta, momento)
        return None
    info = {
        **info,
        "liquidez_num": liquidez,
        "liquidez": texto_liquidez,
        "extra_label": "Volume financeiro diário",
        "extra_valor": texto_liquidez,
    }
    valores_criados, indicadores_criados_aprovados, cruzamentos = (
        calcular_indicadores_criados(df_sem, df_dia, cfg_classe, preco)
    )
    if not indicadores_criados_aprovados:
        descartar_sinais(historico, chave_alerta, momento)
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
            descartar_sinais(historico, chave_alerta, momento)
            return None

    sinais_entrada, _ = avaliar_sinal_entrada(
        df_sem, df_dia, info["classe"]
    )
    divergencias_baixa = sinais_entrada.pop("Divergencias_Baixa")
    sinais_entrada.pop("Gatilhos_Ativos", None)
    resultados = avaliar_perfis_estrategia(
        df_sem, df_dia, cfg_classe["fonte"], ticker=info["nome"]
    )
    compra_tecnica = any(resultado["compra"] for resultado in resultados)
    preparado_tecnico = any(
        len(resultado["etapas"]) > 1
        and all(
            etapa["resultado"]["atendida"] is True
            for etapa, _ in encadear_etapas(resultado["etapas"])[:-1]
        )
        for resultado in resultados
    )
    analise_agente = AGENTE.gerenciar_estrategias(
        resultados,
        cfg_classe["fonte"],
        valores_prontos,
        df_dia["Close"].iloc[:-1],
    )
    perfis = {perfil["id"]: perfil for perfil in CFG_CONFIG["estrategias"] if perfil["ativa"]}
    for resultado in resultados:
        perfil = perfis[resultado["id"]]
        alerta_permitido = permitir_alerta
        if perfil.get("confirmacao_gatilho", "horaria") == "fechamento":
            if permitir_alerta_fechamento is not None:
                alerta_permitido = permitir_alerta_fechamento
            elif cfg_classe["fonte"] == "cripto_binance":
                agora_fonte = _obter_agora_fonte(cfg_classe["fonte"])
                confirmados = obter_fechamentos_diarios_confirmados(
                    df_dia["Close"], cfg_classe["fonte"], agora_fonte
                )
                alerta_permitido = (
                    permitir_alerta and not confirmados.empty
                    and pd.Timestamp(confirmados.index[-1]).date()
                    >= agora_fonte.date() - timedelta(days=1)
                )
        estados = alertas_ativos.setdefault(perfil["id"], {})
        if estados.get("_revisao") != perfil["revisao"]:
            estados.clear()
            estados["_revisao"] = perfil["revisao"]
        registrar_ativacao(historico, perfil, chave_alerta, resultado, momento)
        if not resultado["compra"]:
            estados.pop(chave_alerta, None)
        elif alerta_permitido:
            referencia = (
                f"Fechamento diário: {resultado['data_fechamento']}\n"
                if resultado.get("data_fechamento") else ""
            )
            msg = (
                f"{info['emoji']} SINAL DE ENTRADA [{cfg_classe.get('nome', info['classe'])}] ({hora_atual})\n"
                f"Estratégia: {perfil['nome']}\n"
                f"{referencia}"
                f"Ativo: {info['nome']} | Cotação: {preco_fmt}\n"
                f"{perfil['mensagem']}\n"
                f"{descrever_resultado(resultado)}\n"
                "Agente: sem bloqueio quantitativo; valide os fatores qualitativos manualmente."
            )
            enviados = set(estados.get(chave_alerta, []))
            destinatarios = {TELEGRAM.chat_id} | set(str(uid) for uid in historico.get("INSCRITOS", []))
            pendentes = destinatarios - enviados
            if pendentes and configuracao_atual_para_alerta():
                for uid in pendentes:
                    if TELEGRAM.enviar(
                        msg, destinatarios={uid},
                        link=link_pagina_ativo(info["classe"], info["nome"]),
                        rotulo_link="Abrir ativo",
                    ):
                        enviados.add(uid)
                        estados[chave_alerta] = sorted(enviados)
                        salvar_historico(historico)
    rotulos = CFG_SINAIS_ENTRADA["rotulos"]
    compra = any(resultado["compra"] for resultado in resultados)
    preparado = preparado_tecnico and analise_agente["permitir"]
    sinal_bloqueado = (
        not analise_agente["permitir"]
        and (compra_tecnica or preparado_tecnico)
    )
    sinais_entrada["Status"] = (
        "⛔ BLOQUEADO PELO AGENTE" if sinal_bloqueado
        else rotulos["compra_mtf"] if compra
        else rotulos["aguardando_gatilho"] if preparado
        else rotulos["sem_sinal"]
    )
    sinais_entrada["Detalhes_Status"] = (
        "Bloqueio quantitativo: " + " ".join(analise_agente["bloqueios"])
        if sinal_bloqueado else ""
    )

    registro = {
        "Classe": info["classe"],
        "Ativo": info["nome"],
        "Preco": preco_fmt,
        "DY": info.get("dy", "—"),
        "PL": info.get("pl", "—"),
        "PVP": info.get("pvp", "—"),
        "Vacancia": info.get("vacancia", "—"),
        "Tipo_FII": info.get("tipo_fii", "—"),
        "Liquidez": info.get("liquidez", "—"),
        "Valor_Total": info.get("valor_total_num"),
        "Cresc_Receita": info.get("cresc_receita", "—"),
        "ROE": info.get("roe", "—"),
        "Margem": info.get("margem", "—"),
        "Div_PL": info.get("div_pl", "—"),
        "Agente_Decisao": analise_agente["decisao"],
        "Agente_Analise": json.dumps(
            analise_agente,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ),
        **sinais_entrada,
        "Resultados_Estrategias": json.dumps(resultados, ensure_ascii=False, separators=(",", ":"), allow_nan=False),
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
        "Parametros_Liquidez": info.get("origem_volume", ""),
        "Versao_Liquidez": 4,
        "Avaliado_Em": momento,
        "Data_Dados": pd.Timestamp(df_dia.index[-1]).date().isoformat(),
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
    return list(registros)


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
    limite_candidatos = CFG_CONFIG["geral"]["limite_candidatos"]
    candidatos = obter_top_criptos_binance(limite_candidatos)[:limite_candidatos]
    ativos = obter_criptos_volume_semanal(candidatos)[:limite_candidatos]
    simbolos = [ativo[0] for ativo in ativos]
    precos = {ativo[0]: ativo[2] for ativo in ativos}
    volumes_semanais = {ativo[0]: ativo[1] for ativo in ativos}
    volumes_24h = {ativo[0]: ativo[3] for ativo in ativos}
    hoje_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    falhas_processamento = 0
    historicos_validos = 0
    historicos_solicitados = 0
    tem_indicador_mensal = any(
        indicador["timeframe"] == "1mo"
        for _, cfg in classes
        for indicador in cfg.get("indicadores_criados", [])
    )
    limite_diario = 1000 if tem_indicador_mensal else 250
    fonte_cache = "binance_daily_1000" if limite_diario == 1000 else "binance_daily"

    for simbolo in simbolos:
        try:
            moeda = simbolo.removesuffix("USDT")
            classes_liquidas = []
            for classe_id, cfg in classes:
                regra = cfg.get("indicadores_prontos", {}).get("Liquidez", {}).get("filtro")
                if regra and not avaliar_regra(volumes_semanais[simbolo], regra):
                    descartar_sinais(historico, f"{classe_id}:{moeda}", f"{hoje_str}T{hora_atual}")
                    continue
                classes_liquidas.append((classe_id, cfg))
            if not classes_liquidas:
                continue
            historicos_solicitados += 1
            df_dia = obter_historico_diario_cacheado(
                fonte_cache,
                simbolo,
                hoje_utc,
                precos[simbolo],
                lambda: obter_candles_binance(simbolo, "1d", limite=limite_diario),
                lambda: obter_candles_binance(simbolo, "1d", limite=5),
                max_barras=limite_diario,
                minimo_barras=2,
            )
            if df_dia is None:
                continue
            historicos_validos += 1
            df_sem = obter_candles_semanais_cacheados(simbolo, limite=250)
            if not df_sem.empty:
                df_sem = df_sem.copy()
                df_sem.iloc[-1, df_sem.columns.get_loc("Close")] = df_dia["Close"].iloc[-1]
            volume = volumes_24h[simbolo]
            for classe_id, cfg in classes_liquidas:
                info = {
                    "classe": classe_id,
                    "nome": moeda,
                    "titulo": f"CRIPTO ({moeda}/USDT)",
                    "emoji": "🪙",
                    "fmt_preco": lambda v: f"${v:,.4f}",
                    "dy": "—",
                    "volume_num": volume,
                    "volume": f"{volume:,.0f} USDT/24h" if volume is not None else "—",
                    "liquidez_num": volumes_semanais[simbolo],
                    "origem_volume": "binance_7d",
                }
                item = avaliar_ativo_mtf(
                    df_sem, df_dia, info, historico, hoje_str, hora_atual
                )
                if item:
                    registros.append(item)
        except Exception as e:
            falhas_processamento += 1
            print(f"Erro Cripto {simbolo}: {e}")

    if (historicos_solicitados and not historicos_validos) or (
        simbolos and falhas_processamento == len(simbolos)
    ):
        raise RuntimeError(
            f"Nenhum histórico de cripto pôde ser processado entre {len(simbolos)} ativos; "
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
    caminho_cache = caminho_cache_info_acao_americana(ticker)
    agora = datetime.now(timezone.utc).timestamp()
    dados_antigos = None
    if os.path.exists(caminho_cache):
        try:
            with open(caminho_cache, "r", encoding="utf-8") as arquivo:
                cache = json.load(arquivo)
            dados_cache = cache.get("dados")
            if not isinstance(dados_cache, dict):
                raise ValueError("Fundamentos sem objeto de dados.")
            dados_antigos = dados_cache
            if cache.get("valido_ate", 0) > agora:
                return ticker, dados_cache
        except (OSError, ValueError, TypeError, AttributeError) as erro:
            print(f"Cache de fundamentos inválido para {ticker}: {erro}")

    _, estado_cache = ler_cache_historico(
        "sp500_info_negative", ticker, "sem-cotacao", -1
    )
    if estado_cache == "falha_cacheada":
        return ticker, dados_antigos or {}
    try:
        dados_brutos = yf.Ticker(ticker).info
    except (
        OSError, requests.RequestException, ValueError, TypeError, KeyError,
        yf.exceptions.YFException,
    ) as erro:
        print(f"Erro ao obter fundamentos Yahoo para {ticker}: {erro}")
        registrar_falha_info_acao_americana(ticker)
        return ticker, dados_antigos or {}
    if not isinstance(dados_brutos, dict):
        print(f"Erro ao obter fundamentos Yahoo para {ticker}: resposta inválida.")
        registrar_falha_info_acao_americana(ticker)
        return ticker, dados_antigos or {}

    preco = obter_numero_yahoo(
        dados_brutos, "currentPrice", "regularMarketPrice"
    )
    if preco is None or not math.isfinite(preco) or preco <= 0:
        registrar_falha_info_acao_americana(ticker)
        return ticker, dados_antigos or {}
    campos = (
        "currentPrice", "regularMarketPrice", "dividendRate",
        "trailingAnnualDividendRate", "dividendYield",
        "trailingAnnualDividendYield", "totalStockholderEquity",
        "totalDebt", "bookValue", "sharesOutstanding", "debtToEquity",
        "trailingPE", "priceToBook", "revenueGrowth", "returnOnEquity",
        "profitMargins",
    )
    dados = {}
    for campo in campos:
        valor = obter_numero_yahoo(dados_brutos, campo)
        dados[campo] = valor if valor is not None and math.isfinite(valor) else None
    try:
        salvar_cache_info_acao_americana(
            ticker, dados, agora + 24 * 60 * 60
        )
    except OSError as erro:
        print(f"Não foi possível salvar fundamentos em cache para {ticker}: {erro}")
    try:
        salvar_cache_historico(
            "sp500_info_negative", ticker, "sem-cotacao", -1, None
        )
    except OSError as erro:
        print(f"Não foi possível limpar falha cacheada de {ticker}: {erro}")
    return ticker, dados


def registrar_falha_info_acao_americana(ticker):
    try:
        salvar_cache_historico(
            "sp500_info_negative",
            ticker,
            "sem-cotacao",
            -1,
            None,
            datetime.now(timezone.utc).timestamp() + 6 * 60 * 60,
        )
    except OSError as erro:
        print(f"Não foi possível registrar falha de fundamentos para {ticker}: {erro}")


def caminho_cache_info_acao_americana(ticker):
    identificador = hashlib.sha256(ticker.encode("utf-8")).hexdigest()
    return os.path.join(
        DIR_CACHE_MERCADO, "fundamentos_sp500", f"{identificador}.json"
    )


def salvar_cache_info_acao_americana(ticker, dados, valido_ate):
    caminho = caminho_cache_info_acao_americana(ticker)
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    temporario = f"{caminho}.tmp"
    with open(temporario, "w", encoding="utf-8") as arquivo:
        json.dump(
            {"valido_ate": valido_ate, "dados": dados},
            arquivo, separators=(",", ":"), allow_nan=False,
        )
    os.replace(temporario, caminho)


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


def valor_total_yahoo(ticker, dados, moeda):
    if dados.get("symbol") != ticker or dados.get("currency") != moeda:
        print(f"Valor total indisponível para {ticker}: símbolo ou moeda não confirmados no Yahoo.")
        return None
    valor = obter_numero_yahoo(dados, "marketCap")
    return valor if valor is not None and math.isfinite(valor) and valor > 0 else None


def obter_valor_total_b3(ticker):
    try:
        dados = yf.Ticker(ticker).info
        return valor_total_yahoo(ticker, dados, "BRL")
    except (OSError, ValueError, TypeError, KeyError, yf.exceptions.YFException) as erro:
        print(f"Valor total Yahoo indisponível para {ticker}: {erro}")
        return None


def extrair_patrimonio_etf_etfsbrasil(html):
    soup = BeautifulSoup(html, "lxml")
    texto_rotulo = soup.find(string="Patrimônio líquido (R$ MM)")
    rotulo = texto_rotulo.parent if texto_rotulo else None
    valor = rotulo.find_next_sibling("div") if rotulo else None
    if valor is None:
        raise ValueError("Página sem patrimônio líquido do ETF.")
    patrimonio_milhoes = limpar_numero_br(
        pd.Series([valor.get_text(strip=True)])
    ).iloc[0]
    if not math.isfinite(patrimonio_milhoes) or patrimonio_milhoes <= 0:
        raise ValueError("Patrimônio líquido do ETF inválido.")
    return float(patrimonio_milhoes * 1_000_000)


def obter_valor_total_etf_etfsbrasil(ticker):
    if not isinstance(ticker, str) or not re.fullmatch(r"[A-Z0-9]{4,6}", ticker):
        print(f"Ticker inválido para consulta de patrimônio do ETF: {ticker!r}.")
        return None
    try:
        resposta = requests.get(
            f"https://www.etfsbrasil.com.br/etfs/{ticker.lower()}",
            headers={"User-Agent": HEADERS_FUNDAMENTUS["User-Agent"]},
            timeout=20,
        )
        resposta.raise_for_status()
        resposta.encoding = resposta.apparent_encoding
        return extrair_patrimonio_etf_etfsbrasil(resposta.text)
    except (requests.RequestException, ValueError, TypeError) as erro:
        print(f"Patrimônio líquido do ETF indisponível para {ticker}: {erro}")
        return None


def obter_valores_patrimonio_etfs_brasil(tickers):
    procurados = set(tickers)
    if not procurados:
        return {}
    data_referencia = datetime.now(timezone.utc).date().isoformat()
    caminho = os.path.join(DIR_CACHE_MERCADO, "patrimonio_etfs_brasil.json")
    valores = {}
    if os.path.exists(caminho):
        try:
            with open(caminho, "r", encoding="utf-8") as arquivo:
                cache = json.load(arquivo)
            if cache.get("data_referencia") == data_referencia:
                dados_cache = cache.get("valores")
                if not isinstance(dados_cache, dict):
                    raise ValueError("Lista de patrimônios inválida.")
                valores = {
                    ticker: float(valor)
                    for ticker, valor in dados_cache.items()
                    if isinstance(ticker, str)
                    and isinstance(valor, Real)
                    and not isinstance(valor, bool)
                    and math.isfinite(valor)
                    and valor > 0
                }
        except (OSError, ValueError, TypeError, AttributeError) as erro:
            print(f"Cache de patrimônio de ETFs inválido: {erro}")

    faltantes = procurados.difference(valores)
    if faltantes:
        with ThreadPoolExecutor(max_workers=8) as executor:
            tarefas = {
                executor.submit(obter_valor_total_etf_etfsbrasil, ticker): ticker
                for ticker in faltantes
            }
            for tarefa in as_completed(tarefas):
                ticker = tarefas[tarefa]
                valor = tarefa.result()
                if (
                    isinstance(valor, Real)
                    and not isinstance(valor, bool)
                    and math.isfinite(valor)
                    and valor > 0
                ):
                    valores[ticker] = float(valor)
        if valores:
            os.makedirs(os.path.dirname(caminho), exist_ok=True)
            temporario = f"{caminho}.tmp"
            with open(temporario, "w", encoding="utf-8") as arquivo:
                json.dump(
                    {"data_referencia": data_referencia, "valores": valores},
                    arquivo,
                    separators=(",", ":"),
                )
            os.replace(temporario, caminho)
    return {ticker: valores[ticker] for ticker in procurados if ticker in valores}


def obter_valores_mercado_cripto_coinpaprika(simbolos):
    procurados = set(simbolos)
    if not procurados:
        return {}
    try:
        resposta = requests.get(
            "https://api.coinpaprika.com/v1/tickers",
            params={"quotes": "USD"},
            timeout=20,
        )
        resposta.raise_for_status()
        tickers = resposta.json()
        if not isinstance(tickers, list):
            raise ValueError("Resposta CoinPaprika sem lista de moedas.")
        candidatos = {}
        for item in tickers:
            if not isinstance(item, dict):
                raise ValueError("Moeda CoinPaprika inválida.")
            simbolo = item.get("symbol")
            simbolo = simbolo.upper() if isinstance(simbolo, str) else None
            identificador = item.get("id")
            if (simbolo not in procurados or not isinstance(identificador, str)
                or not identificador):
                continue
            cotacoes = item.get("quotes")
            cotacao_usd = cotacoes.get("USD") if isinstance(cotacoes, dict) else None
            valor = cotacao_usd.get("market_cap") if isinstance(cotacao_usd, dict) else None
            if (isinstance(valor, bool) or not isinstance(valor, Real) or
                not math.isfinite(valor) or valor <= 0):
                valor = None
            candidatos.setdefault(simbolo, {})[identificador] = valor
        return {
            simbolo: next(iter(valores.values()))
            for simbolo, valores in candidatos.items()
            if len(valores) == 1 and next(iter(valores.values())) is not None
        }
    except (requests.RequestException, ValueError, TypeError) as erro:
        print(f"Capitalização cripto indisponível na CoinPaprika: {erro}")
        return {}


def consultar_valores_mercado_cripto(simbolos):
    procurados = set(simbolos)
    if not procurados:
        return {}
    candidatos = {}
    pagina = 1
    try:
        while pagina <= 100:
            resposta = requests.get(
                "https://api.coingecko.com/api/v3/exchanges/binance/tickers",
                params={"order": "volume_desc", "page": pagina, "depth": "false"},
                timeout=15,
            )
            resposta.raise_for_status()
            dados = resposta.json()
            tickers = dados.get("tickers") if isinstance(dados, dict) else None
            if not isinstance(tickers, list):
                raise ValueError("Resposta CoinGecko sem lista de pares.")
            if not tickers:
                break
            for item in tickers:
                if not isinstance(item, dict) or not isinstance(item.get("base"), str):
                    raise ValueError("Par CoinGecko sem ativo base.")
                base = item["base"].upper()
                identificador = item.get("coin_id")
                if (base not in procurados or item.get("target") != "USDT" or
                    not isinstance(identificador, str) or item.get("is_stale") is True):
                    continue
                valor = item.get("coin_mcap_usd")
                if (isinstance(valor, bool) or
                    not isinstance(valor, Real) or not math.isfinite(valor) or valor <= 0):
                    valor = None
                candidatos.setdefault(base, {})[identificador] = valor
            if procurados.issubset(candidatos) or len(tickers) < 100:
                break
            pagina += 1
        else:
            raise ValueError("Limite de páginas CoinGecko atingido.")
    except (requests.RequestException, ValueError, TypeError) as erro:
        print(f"Capitalização cripto indisponível na CoinGecko: {erro}")
    valores = {
        simbolo: next(iter(identificadores.values()))
        for simbolo, identificadores in candidatos.items()
        if len(identificadores) == 1 and next(iter(identificadores.values())) is not None
    }
    faltantes = procurados.difference(valores)
    valores.update(obter_valores_mercado_cripto_coinpaprika(faltantes))
    return valores


def obter_valores_mercado_cripto(simbolos):
    procurados = set(simbolos)
    if not procurados:
        return {}
    data_referencia = datetime.now(timezone.utc).date().isoformat()
    caminho = os.path.join(DIR_CACHE_MERCADO, "capitalizacao_cripto.json")
    valores = {}
    if os.path.exists(caminho):
        try:
            with open(caminho, "r", encoding="utf-8") as arquivo:
                cache = json.load(arquivo)
            if cache.get("data_referencia") == data_referencia:
                dados_cache = cache.get("valores")
                if not isinstance(dados_cache, dict):
                    raise ValueError("Lista de capitalizações inválida.")
                valores = {
                    simbolo: float(valor)
                    for simbolo, valor in dados_cache.items()
                    if isinstance(simbolo, str)
                    and isinstance(valor, Real)
                    and not isinstance(valor, bool)
                    and math.isfinite(valor)
                    and valor > 0
                }
        except (OSError, ValueError, TypeError, AttributeError) as erro:
            print(f"Cache de capitalização cripto inválido: {erro}")

    faltantes = procurados.difference(valores)
    if faltantes:
        consultados = consultar_valores_mercado_cripto(faltantes)
        for simbolo, valor in consultados.items():
            if (
                isinstance(valor, Real)
                and not isinstance(valor, bool)
                and math.isfinite(valor)
                and valor > 0
            ):
                valores[simbolo] = float(valor)
        if valores:
            os.makedirs(os.path.dirname(caminho), exist_ok=True)
            temporario = f"{caminho}.tmp"
            with open(temporario, "w", encoding="utf-8") as arquivo:
                json.dump(
                    {"data_referencia": data_referencia, "valores": valores},
                    arquivo, separators=(",", ":"), allow_nan=False,
                )
            os.replace(temporario, caminho)
    return {simbolo: valores[simbolo] for simbolo in procurados if simbolo in valores}


def adicionar_valores_totais(registros):
    fontes_yahoo_b3 = ("acoes_b3", "fii_b3")
    b3 = set()
    etfs = {
        registro["Ativo"]
        for registro in registros
        if CONFIG_CLASSES[registro["Classe"]]["fonte"] == "etf_b3"
    }
    criptos = {
        registro["Ativo"]
        for registro in registros
        if CONFIG_CLASSES[registro["Classe"]]["fonte"] == "cripto_binance"
    }
    for registro in registros:
        fonte = CONFIG_CLASSES[registro["Classe"]]["fonte"]
        valor = registro.get("Valor_Total")
        valido = (
            isinstance(valor, Real)
            and math.isfinite(valor)
            and valor > 0
        )
        if not valido:
            legado = registro.get("Valor_Mercado")
            if isinstance(legado, Real) and math.isfinite(legado) and legado > 0:
                registro["Valor_Total"] = legado
                valido = True
        if fonte in fontes_yahoo_b3:
            if not valido:
                b3.add(registro["Ativo"])

    valores_b3 = {}
    if b3:
        with ThreadPoolExecutor(max_workers=8) as executor:
            tarefas = {
                executor.submit(obter_valor_total_b3, f"{ticker}.SA"): ticker
                for ticker in b3
            }
            for tarefa in as_completed(tarefas):
                valores_b3[tarefas[tarefa]] = tarefa.result()
    valores_etfs = obter_valores_patrimonio_etfs_brasil(etfs)
    valores_cripto = obter_valores_mercado_cripto(criptos)
    for registro in registros:
        fonte = CONFIG_CLASSES[registro["Classe"]]["fonte"]
        if fonte in fontes_yahoo_b3:
            if registro["Ativo"] in valores_b3 and valores_b3[registro["Ativo"]] is not None:
                registro["Valor_Total"] = valores_b3[registro["Ativo"]]
            elif not (
                isinstance(registro.get("Valor_Total"), Real)
                and math.isfinite(registro["Valor_Total"])
                and registro["Valor_Total"] > 0
            ):
                registro["Valor_Total"] = None
        elif fonte == "etf_b3":
            registro["Valor_Total"] = valores_etfs.get(registro["Ativo"])
        elif fonte == "cripto_binance":
            if registro["Ativo"] in valores_cripto:
                registro["Valor_Total"] = valores_cripto[registro["Ativo"]]


def obter_cotacoes_sp500_lote(simbolos):
    cotacoes = {}
    cliente = YfData()
    for inicio in range(0, len(simbolos), 100):
        lote = simbolos[inicio:inicio + 100]
        try:
            resposta = cliente.get(
                url="https://query1.finance.yahoo.com/v7/finance/quote",
                params={
                    "symbols": ",".join(lote),
                    "fields": "regularMarketPrice,averageDailyVolume3Month,marketCap",
                },
                timeout=30,
            )
            resposta.raise_for_status()
            dados = resposta.json()["quoteResponse"]["result"]
            if not isinstance(dados, list):
                raise ValueError("Resposta Yahoo sem lista de cotações.")
            for item in dados:
                if not isinstance(item, dict):
                    raise ValueError("Cotação Yahoo inválida.")
                simbolo = item.get("symbol")
                if simbolo in lote and item.get("currency") == "USD":
                    preco = obter_numero_yahoo(item, "regularMarketPrice")
                    volume = obter_numero_yahoo(item, "averageDailyVolume3Month")
                    if preco and volume and math.isfinite(preco * volume) and preco > 0 and volume > 0:
                        cotacoes[simbolo] = item
            ausentes = set(lote) - set(cotacoes)
            if ausentes:
                print("Cotações Yahoo sem preço ou volume válido: " + ", ".join(sorted(ausentes)))
        except (OSError, requests.RequestException, ValueError, TypeError, KeyError, yf.exceptions.YFException) as erro:
            raise RuntimeError(f"Falha ao buscar cotações Yahoo em lote: {erro}") from erro
    if simbolos and not cotacoes:
        raise RuntimeError("Nenhuma cotação Yahoo válida para a pré-seleção do S&P 500.")
    return cotacoes


def janela_alerta_fechamento(fonte, agora):
    hora = 16 if fonte == "acoes_sp500" else 18
    return agora.weekday() < 5 and hora <= agora.hour < hora + 2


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
    confirmar_fechamento = janela_alerta_fechamento("acoes_sp500", agora_ny) and any(
        perfil["ativa"] and perfil.get("confirmacao_gatilho", "horaria") == "fechamento"
        for perfil in CFG_CONFIG["estrategias"]
    )
    hoje_ny = agora_ny.strftime("%Y-%m-%d")
    if mercado_aberto or confirmar_fechamento:
        return _varrer_acoes_americanas(
            classes, historico, hoje_str, hora_atual, hoje_ny,
            mercado_aberto, confirmar_fechamento,
        )
    ids_classes = {classe_id for classe_id, _ in classes}
    cache = carregar_registros_cache_painel(ids_classes)
    if cache is not None and not tem_registros_desatualizados(cache):
        return cache
    print("Mercado fechado: reavaliando as estratégias com o último fechamento.")
    try:
        return _varrer_acoes_americanas(
            classes, historico_sem_alertas(historico), hoje_str, hora_atual, hoje_ny,
            False, False,
        )
    except Exception as erro:
        print(f"Reavaliação do S&P 500 indisponível: {erro}")
        return carregar_registros_desatualizados(ids_classes)


def _varrer_acoes_americanas(
    classes, historico, hoje_str, hora_atual, hoje_ny, mercado_aberto, confirmar_fechamento,
):
    simbolos = obter_constituintes_sp500()
    # Um histórico ausente ou curto não deve causar novas consultas de fundamentos.
    simbolos = [
        simbolo for simbolo in simbolos
        if ler_cache_historico("sp500_liquidez_v2", simbolo, hoje_ny, None, somente_falha=True)[1] != "falha_cacheada"
    ]
    cotacoes = obter_cotacoes_sp500_lote(simbolos)
    simbolos = sorted(
        cotacoes,
        key=lambda simbolo: cotacoes[simbolo]["regularMarketPrice"] * cotacoes[simbolo]["averageDailyVolume3Month"],
        reverse=True,
    )[:CFG_CONFIG["geral"]["limite_candidatos"]]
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
            preco = obter_numero_yahoo(cotacoes[simbolo], "regularMarketPrice")
            if preco is None or preco <= 0:
                continue
            volume = obter_numero_yahoo(cotacoes[simbolo], "averageDailyVolume3Month")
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
                "Valor_Total_num": valor_total_yahoo(
                    simbolo, cotacoes[simbolo], "USD"
                ),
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
            "sp500_liquidez_v2", simbolo, hoje_ny, referencias_preco[simbolo]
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
                    auto_adjust=False,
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
                    if confirmar_fechamento and anterior is not None:
                        print(f"Histórico atualizado indisponível para {simbolo}; confirmação adiada.")
                        historicos[simbolo] = pd.DataFrame()
                        continue
                    if anterior is not None:
                        print(
                            f"Histórico recente indisponível para {simbolo}; mantendo o cache."
                        )
                        historicos[simbolo] = anterior
                        continue
                    historicos[simbolo] = pd.DataFrame()
                    salvar_cache_historico(
                        "sp500_liquidez_v2",
                        simbolo,
                        hoje_ny,
                        referencias_preco[simbolo],
                        None,
                        datetime.now(timezone.utc).timestamp() + CFG_CACHE_MERCADO["dias_sem_historico"] * 86400,
                        motivo_falha="sem_historico",
                    )
                    continue
                atualizacao = ajustar_historico_yahoo(atualizacao)
                if confirmar_fechamento and (
                    atualizacao.empty or pd.Timestamp(atualizacao.index[-1]).date().isoformat() != hoje_ny
                ):
                    print(f"Histórico atualizado de {simbolo} não inclui o fechamento de {hoje_ny}.")
                    historicos[simbolo] = pd.DataFrame()
                    continue
                if tipo == "recente" and not atualizacao.empty:
                    atualizacao = mesclar_historicos(anterior, atualizacao, 1300)
                atualizacao = atualizacao.dropna(subset=["Close"])
                if len(atualizacao) < 2:
                    if anterior is None:
                        historicos[simbolo] = pd.DataFrame()
                        salvar_cache_historico(
                            "sp500_liquidez_v2",
                            simbolo,
                            hoje_ny,
                            referencias_preco[simbolo],
                            None,
                            datetime.now(timezone.utc).timestamp() + CFG_CACHE_MERCADO["dias_historico_curto"] * 86400,
                            motivo_falha="historico_curto",
                        )
                    else:
                        historicos[simbolo] = anterior
                    continue
                salvar_cache_historico(
                    "sp500_liquidez_v2",
                    simbolo,
                    hoje_ny,
                    referencias_preco[simbolo],
                    atualizacao.tail(1300),
                )
                historicos[simbolo] = atualizacao
    if not any(not dados.empty for dados in historicos.values()):
        raise RuntimeError(
            "Nenhum histórico dos candidatos do S&P 500 está disponível; "
            "o painel não será atualizado com dados vazios."
        )
    for classe_id, cfg in classes:
        for candidato in candidatos_por_classe[classe_id]:
            simbolo = candidato["ticker"]
            df_dia = historicos.get(simbolo, pd.DataFrame())
            if df_dia.empty or "Close" not in df_dia.columns:
                continue
            df_dia = df_dia.dropna(subset=["Close"])
            if len(df_dia) < 2:
                continue
            df_sem = df_dia.resample("W-FRI").last().dropna(subset=["Close"])
            if df_sem.empty:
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
                "valor_total": candidato.get("Valor_Total_num"),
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
                "origem_volume": "yahoo_3m",
                **{f"{chave}_num": valor for chave, valor in valores.items()},
            }
            item = avaliar_ativo_mtf(
                df_sem, df_dia, info, historico, hoje_str, hora_atual,
                permitir_alerta=(
                    mercado_aberto
                    and str(df_dia.index[-1].date()) == hoje_ny
                ),
                permitir_alerta_fechamento=(
                    confirmar_fechamento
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
        "Resultados_Estrategias",
        "Agente_Decisao",
        "Agente_Analise",
        "Parametros_Liquidez",
        "Versao_Liquidez",
        "Liquidez",
        "Valor_Total",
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


def tem_registros_desatualizados(registros):
    return any(registro.get("Status") == "Dados desatualizados" for registro in registros)


def historico_sem_alertas(historico):
    """Cópia para reavaliar fora do pregão, mantendo apenas o registro de ativações."""
    copia = copy.deepcopy(historico)
    if "ATIVACOES" in historico:
        copia["ATIVACOES"] = historico["ATIVACOES"]
    return copia


def carregar_registros_desatualizados(classes):
    if not os.path.exists("painel_mercado.csv"):
        print("Mercado fechado e nenhum painel anterior disponível.")
        return []
    try:
        dados = pd.read_csv("painel_mercado.csv").fillna("")
    except (OSError, pd.errors.EmptyDataError, pd.errors.ParserError) as erro:
        raise RuntimeError(f"Não foi possível preservar o painel anterior: {erro}") from erro
    if "Classe" not in dados:
        raise ValueError("O painel anterior não possui a coluna Classe.")
    registros = dados[dados["Classe"].isin(classes)].to_dict("records")
    registros = [
        registro for registro in registros
        if str(registro.get("Versao_Liquidez")) in ("4", "4.0")
    ]
    marcar_registros_desatualizados(registros)
    print(
        "Mercado fechado: preservando dados anteriores com liquidez compatível, "
        "marcados como desatualizados."
    )
    return registros


def marcar_registros_desatualizados(registros):
    for registro in registros:
        # Os últimos resultados das estratégias continuam visíveis, sinalizados como desatualizados.
        registro["Status"] = "Dados desatualizados"
        registro["Detalhes_Status"] = ""
        registro["Agente_Decisao"] = "dados_desatualizados"
        registro["Agente_Analise"] = ""


def carregar_hash_avaliacao_b3():
    if not os.path.exists("estado_painel.json"):
        return None
    try:
        with open("estado_painel.json", encoding="utf-8") as arquivo:
            estado = json.load(arquivo)
        return estado.get("hash_avaliacao_b3")
    except (OSError, ValueError, AttributeError) as erro:
        print(f"Não foi possível ler o estado da avaliação da B3: {erro}")
        return None


def coletar_e_alertar_b3(historico, hoje_str, hora_atual, pregao_aberto, estado_b3=None):
    if estado_b3 is None:
        estado_b3 = {"hash": carregar_hash_avaliacao_b3()}
    classes_b3 = {
        classe_id
        for classe_id, cfg in CONFIG_CLASSES.items()
        if cfg.get("fonte") in ("acoes_b3", "fii_b3", "etf_b3")
    }
    confirmar_fechamento = janela_alerta_fechamento(
        "acoes_b3", _obter_agora_fonte("acoes_b3")
    ) and any(
        perfil["ativa"] and perfil.get("confirmacao_gatilho", "horaria") == "fechamento"
        for perfil in CFG_CONFIG["estrategias"]
    )
    mercado_fechado = not pregao_aberto and not confirmar_fechamento
    hash_atual = hash_busca(CFG_CONFIG, AGENTE.config)
    if mercado_fechado:
        # Fora do pregão o último fechamento é o dado atual: reavalia o que estiver velho, sem alertas.
        cache = carregar_registros_cache_painel(classes_b3)
        reaproveitar = cache is not None and not tem_registros_desatualizados(cache)
        anteriores = cache if reaproveitar else carregar_registros_desatualizados(classes_b3)
        classes_avaliar = (
            classes_b3 - {item["Classe"] for item in anteriores}
            if reaproveitar else classes_b3
        )
        if reaproveitar and (not classes_avaliar or estado_b3.get("hash") == hash_atual):
            return anteriores
        print("Mercado fechado: reavaliando as estratégias com o último fechamento.")
        historico = historico_sem_alertas(historico)

    registros = []
    try:
        candidatos_universo = obter_universo_b3_dinamico()
    except Exception as erro:
        if not mercado_fechado:
            raise
        print(f"Universo da B3 indisponível com o mercado fechado: {erro}")
        return anteriores
    candidatos = []
    candidatos_vistos = set()
    for candidato in candidatos_universo:
        if mercado_fechado and candidato[1] not in classes_avaliar:
            continue
        chave = (candidato[0], candidato[1])
        if chave not in candidatos_vistos:
            candidatos.append(candidato)
            candidatos_vistos.add(chave)
    print(f"Total de candidatos brasileiros: {len(candidatos)}")
    falhas_processamento = 0
    historicos_por_ticker = {}
    historicos_validos = set()
    classes_com_historico = set()

    def numero(texto):
        if texto is None or str(texto).strip() in ("", "—", "-"):
            return None
        correspondencia = re.search(r"[+-]?\d+(?:[.,]\d+)?", str(texto))
        return float(correspondencia.group(0).replace(",", ".")) if correspondencia else None

    for (
        ticker, categoria, liquidez, dy_str, pl_str, pvp_str,
        vacancia_str, crescimento_str, roe_str, margem_str, divida_pl_str,
        tipo_fii, preco_referencia, valor_total, origem_volume,
    ) in candidatos:
        try:
            buscar_historico = lambda periodo: obter_dados_b3(
                ticker, range_brapi=periodo, intervalo="1d"
            )
            if ticker not in historicos_por_ticker:
                historicos_por_ticker[ticker] = obter_historico_diario_cacheado(
                    "b3_liquidez_v2",
                    ticker,
                    hoje_str,
                    preco_referencia,
                    lambda: buscar_historico("5y"),
                    lambda: buscar_historico("5d"),
                    minimo_barras=2,
                    atualizar_volume=confirmar_fechamento,
                    exigir_atualizacao=confirmar_fechamento,
                )
            df_dia = historicos_por_ticker[ticker]
            if df_dia is None or len(df_dia) < 2:
                continue
            historicos_validos.add(ticker)
            classes_com_historico.add(categoria)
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
                "tipo_fii": tipo_fii,
                "liquidez_num": liquidez,
                "valor_total_num": valor_total,
                "origem_volume": origem_volume,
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
                permitir_alerta_fechamento=(
                    confirmar_fechamento and str(df_dia.index[-1].date()) == hoje_str
                ),
            )
            if item:
                registros.append(item)
        except Exception as erro:
            falhas_processamento += 1
            print(f"Erro B3 {ticker}: {erro}")
    if candidatos and (falhas_processamento == len(candidatos) or not historicos_validos):
        if mercado_fechado and anteriores:
            print("Nenhum histórico da B3 disponível com o mercado fechado; mantendo o painel anterior.")
            marcar_registros_desatualizados(anteriores)
            return anteriores
        raise RuntimeError(
            f"Nenhum histórico da B3 pôde ser processado entre {len(candidatos)} candidatos; "
            "o painel não será atualizado com dados vazios."
        )
    selecionados = [
        registro
        for classe_id, cfg in CONFIG_CLASSES.items()
        if classe_id in classes_b3
        for registro in selecionar_registros_painel(
            [item for item in registros if item["Classe"] == classe_id],
            cfg["top_n"],
            cfg.get("ranking", []),
        )
    ]
    if mercado_fechado:
        if reaproveitar:
            selecionados = anteriores + selecionados
        else:
            sem_historico = {
                (candidato[1], candidato[0].replace(".SA", ""))
                for candidato in candidatos if candidato[0] not in historicos_validos
            }
            preservados = [
                item for item in anteriores
                if (item["Classe"], item["Ativo"]) in sem_historico
            ]
            marcar_registros_desatualizados(preservados)
            selecionados = selecionados + preservados
    classes_sem_historico = {candidato[1] for candidato in candidatos} - classes_com_historico
    if not falhas_processamento and not classes_sem_historico:
        estado_b3["hash"] = hash_atual
    else:
        print("A avaliação da B3 foi incompleta; classes ausentes serão reavaliadas.")
    return selecionados


def metadados_indicador(classe_id, identificador, incluir_parametros=False):
    classe = CONFIG_CLASSES[classe_id]
    if identificador == "Valor_Total":
        fonte = classe.get("fonte")
        if fonte == "etf_b3":
            return {
                "rotulo": "Patrimônio líquido (AUM)",
                "descricao": "Patrimônio líquido total do ETF, atualizado diariamente pela ETFs Brasil.",
            }
        if fonte == "fii_b3":
            return {
                "rotulo": "Capitalização de mercado",
                "descricao": "Capitalização de mercado informada pela fonte.",
            }
        if fonte == "cripto_binance":
            return {
                "rotulo": "Capitalização de mercado",
                "descricao": "Capitalização em dólares informada pela CoinGecko, com CoinPaprika como fonte alternativa.",
            }
        return {
            "rotulo": "Capitalização de mercado",
            "descricao": "Capitalização de mercado informada pela fonte.",
        }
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


def formatar_estrategias_markdown(valor):
    if not isinstance(valor, str) or not valor:
        return "Aguardando avaliação"
    resultados = json.loads(valor)
    if not resultados:
        return "Sem estratégia ativa"
    partes = []
    for resultado in resultados:
        etapas = []
        for etapa, bloqueada_por in encadear_etapas(resultado["etapas"]):
            regra = etapa.get("resultado") or {}
            atendida = regra.get("atendida")
            icone = "🔒" if bloqueada_por else "✅" if atendida is True else "❌" if atendida is False else "⚪"
            texto = f"{icone} {etapa['nome']}"
            ajuda = (
                descrever_regra(regra) if "tipo" in regra
                else " ".join(
                    texto for texto in (
                        etapa.get("descricao"),
                        f"Exemplo: {etapa['exemplo']}" if etapa.get("exemplo") else "",
                    ) if texto
                )
            )
            confirmada = regra.get("confirmada_em")
            if confirmada:
                ajuda = f"Confirmada em {'/'.join(reversed(confirmada.split('-')))}. {ajuda}"
            if bloqueada_por:
                ajuda = f"Aguarda {bloqueada_por}. {ajuda}"
            etapas.append(f'<span title="{escape(ajuda, quote=True).replace("|", "&#124;")}">{escape(texto).replace("|", "&#124;")}</span>')
        partes.append(f"{escape(resultado['nome']).replace('|', '&#124;')}: {' '.join(etapas)}")
    return "<br>".join(partes)


def salvar_painel_e_resumo(registros, historico, hoje_str, hora_atual):
    identificadores = []
    for classe in CONFIG_CLASSES.values():
        for identificador in classe.get("indicadores_prontos", {}):
            if identificador not in identificadores:
                identificadores.append(identificador)
        for indicador in classe.get("indicadores_criados", []):
            if indicador["id"] not in identificadores:
                identificadores.append(indicador["id"])
    if "Liquidez" not in identificadores:
        identificadores.append("Liquidez")
    if "Valor_Total" not in identificadores:
        identificadores.append("Valor_Total")
    colunas = [
        "Classe",
        "Ativo",
        *identificadores,
        *CFG_SINAIS_ENTRADA["colunas"],
        "Condicoes_Indicadores",
        "Detalhes_Status",
        "Resultados_Estrategias",
        "Agente_Decisao",
        "Agente_Analise",
        "Resultados_Backtest",
        "Backtest_Erro",
        "Parametros_Liquidez",
        "Versao_Liquidez",
        "Avaliado_Em",
        "Data_Dados",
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
        "\n> ✅ condição atendida · ❌ não atendida · ⚪ histórico insuficiente.",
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
        linhas.append("**Ativos aprovados pelos filtros**" + (f" · {ranking}" if ranking else ""))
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
                *(
                    ["Tipo_FII"]
                    if classe.get("fonte") == "fii_b3"
                    else []
                ),
                "Valor_Total",
                *indicadores_visiveis,
                "Status",
            ]
            if coluna in df_export.columns
        ]
        dados_classe = df_export[df_export["Classe"] == classe_id]
        tabela = dados_classe[colunas_classe].copy()
        if not dados_classe.empty and "Status" in tabela.columns:
            tabela["Status"] = dados_classe.apply(
                lambda linha: "Dados desatualizados"
                if linha["Status"] == "Dados desatualizados"
                else formatar_estrategias_markdown(linha.get("Resultados_Estrategias")),
                axis=1,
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
            for coluna in ["Valor_Total", *indicadores_visiveis]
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


def main():
    agora_br = datetime.now(ZoneInfo("America/Sao_Paulo"))
    atualizar_indicadores_juros()
    hoje_str = agora_br.strftime("%Y-%m-%d")
    hora_atual = agora_br.strftime("%H:%M")

    historico = carregar_historico()
    if not os.path.exists(ARQUIVO_HISTORICO):
        TELEGRAM.enviar(
            "🤖 Radar de Mercado conectado. Você receberá alertas das estratégias ativas."
        )

    chaves_permanentes = {"LAST_UPDATE_ID", "INSCRITOS", "ALERTAS_ESTRATEGIAS", "ATIVACOES"}
    historico = {
        k: v for k, v in historico.items() if k in chaves_permanentes
    }
    ativos = {perfil["id"] for perfil in CFG_CONFIG["estrategias"] if perfil["ativa"]}
    for secao in ("ALERTAS_ESTRATEGIAS", "ATIVACOES"):
        historico[secao] = {
            chave: valor for chave, valor in historico.get(secao, {}).items()
            if chave in ativos
        }
    salvar_historico(historico)
    TELEGRAM.verificar_comandos(historico)

    pregao_aberto = (agora_br.weekday() < 5) and (10 <= agora_br.hour < 18)

    dados_cripto = coletar_e_alertar_criptos(historico, hoje_str, hora_atual)
    estado_b3 = {"hash": carregar_hash_avaliacao_b3()}
    dados_b3 = coletar_e_alertar_b3(
        historico, hoje_str, hora_atual, pregao_aberto, estado_b3
    )
    dados_americanas = coletar_e_alertar_acoes_americanas(
        historico, hoje_str, hora_atual
    )
    salvar_historico(historico)

    registros = dados_cripto + dados_b3 + dados_americanas
    adicionar_valores_totais(registros)
    adicionar_backtests(registros)
    exportar_historicos_backtest(registros)
    salvar_painel_e_resumo(
        registros,
        historico,
        hoje_str,
        hora_atual,
    )
    registrar_painel(CFG_CONFIG, ".", estado_b3["hash"])


def buscar_taxa_bcb(url):
    hoje = datetime.now().date()
    resposta = requests.get(
        url,
        params={
            "dataInicial": (hoje - timedelta(days=366)).strftime("%d/%m/%Y"),
            "dataFinal": hoje.strftime("%d/%m/%Y"),
        },
        timeout=20,
    )
    resposta.raise_for_status()
    observacoes = resposta.json()
    if not isinstance(observacoes, list):
        raise ValueError("Resposta inesperada da série do BCB.")

    dados = []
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
        **tendencia_longo_prazo(dados),
    }


def tendencia_longo_prazo(observacoes):
    data_atual, valor_atual = observacoes[-1]
    limite = data_atual - timedelta(days=360)
    _, valor_base = next(
        (item for item in reversed(observacoes) if item[0] <= limite),
        observacoes[0],
    )
    return {
        "valor_12m": valor_base,
        "tendencia_12m": classificar_tendencia(valor_atual, valor_base),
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
        **tendencia_longo_prazo(observacoes),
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
        macro["decisao_juros"][classe_id] = responder_ciclo_juros(indicador)

    dados = dict(CFG_CONFIG)
    with open(ARQUIVO_CONFIG, encoding="utf-8") as arquivo:
        if "estrategias" not in json.load(arquivo):
            dados.pop("estrategias", None)
    with open(ARQUIVO_CONFIG, "w", encoding="utf-8") as arquivo:
        json.dump(dados, arquivo, ensure_ascii=False, indent=2)
        arquivo.write("\n")


def responder_ciclo_juros(indicador):
    rotulo = formatar_taxa_juros(indicador)
    referencia = formatar_data_referencia_juros(indicador)
    base = indicador.get("valor_12m")
    if not isinstance(base, Real):
        resposta = "Sem resposta: não há histórico de 12 meses disponível."
    else:
        base_texto = f"{base:.2f}".replace(".", ",") + f" {indicador['unidade']}"
        if indicador.get("tendencia_12m") == "em queda":
            resposta = f"SIM — juros em queda no longo prazo (há 12 meses: {base_texto})."
        else:
            situacao = "em alta" if indicador.get("tendencia_12m") == "em alta" else "sem queda"
            resposta = f"NÃO — juros {situacao} no longo prazo (há 12 meses: {base_texto})."
    return (
        f"{resposta} {rotulo} ({indicador['direcao']}; dados de {referencia}). "
        "Critério apenas macroeconômico; não é um sinal de compra isolado."
    )


if __name__ == "__main__":
    main()
