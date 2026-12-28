import os
import json
import hashlib
import re
from io import StringIO
import requests
import yfinance as yf
import pandas as pd
from datetime import datetime
from zoneinfo import ZoneInfo
from ta.momentum import StochRSIIndicator, RSIIndicator
from ta.trend import EMAIndicator
from bs4 import BeautifulSoup
from ta.volatility import BollingerBands

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
BRAPI_TOKEN = os.environ.get("BRAPI_TOKEN", "").strip()
LINK_PAINEL = "https://danillosrangel.github" + ".io/meuradar/"


ARQUIVO_CONFIG = "config_filtros.json"
ARQUIVO_HISTORICO = "alertas_enviados.json"

CONFIG_PADRAO = {
    "geral": {
        "rsi_periodo": 14,
        "k_suavizacao": 3,
        "d_suavizacao": 3,
        "nivel_sobrevenda": 20.0,
        "rsi_desconto_profundo": 35.0,
    },
    "legendas_status": [
        {
            "selo": "💎 APORTE OURO (Divergência)",
            "descricao": "Divergência Clássica ou Oculta de Alta confirmada no gráfico semanal.",
        },
        {
            "selo": "🟢 APORTE FORTE (Desconto)",
            "descricao": "StochRSI Semanal <= nível geral de sobrevenda (ou ao limite configurado para Cripto).",
        },
        {
            "selo": "🏷️ DESCONTO PROFUNDO",
            "descricao": "RSI Semanal <= 35 ou toque na Banda Inferior de Bollinger. Gatilho de compra (Telegram): exige estabilização no diário (StochRSI Diário cruzando para cima K > D).",
        },
        {
            "selo": "🟡 ACUMULAÇÃO / DCA",
            "descricao": "Ativo lateralizado (RSI Semanal entre 40 e 62) — ideal para aporte recorrente.",
        },
        {
            "selo": "🔴 AGUARDAR (Esticado)",
            "descricao": "RSI Semanal >= 70 e StochRSI Semanal >= 80 — segurar aporte neste mês.",
        },
        {
            "selo": "⚪ SEM SINAL TÉCNICO",
            "descricao": "Ativo aprovado pelos filtros selecionados, sem classificação de oportunidade no momento.",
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
    "classes": {
        "Crescimento": {
            "top_n": 15,
            "liq_min": 5000000,
            "cresc_min": 3.0,
            "roe_min": 12.0,
            "margem_min": 3.0,
            "pl_max": 25.0,
            "rsi_max": 35.0,
            "emas": [],
            "filtros_ativos": {
                "liquidez": True,
                "pl": True,
                "crescimento_receita": True,
                "roe": True,
                "margem": True,
                "rsi_semanal": True,
            },
        },
        "Dividendos": {
            "top_n": 15,
            "liq_min": 5000000,
            "dy_min": 6.0,
            "dy_max": 18.0,
            "roe_min": 10.0,
            "div_pl_max": 3.5,
            "pl_max": 18.0,
            "pvp_max": 2.5,
            "rsi_max": 35.0,
            "emas": [],
            "filtros_ativos": {
                "liquidez": True,
                "pl": True,
                "pvp": True,
                "dy": True,
                "roe": True,
                "divida_pl": True,
                "rsi_semanal": True,
            },
        },
        "FII": {
            "top_n": 15,
            "liq_min": 1000000,
            "dy_min": 8.0,
            "dy_max": 16.0,
            "pvp_min": 0.70,
            "pvp_max": 1.05,
            "vacancia_max": 12.0,
            "rsi_max": 28.0,
            "emas": [],
            "filtros_ativos": {
                "liquidez": True,
                "dy": True,
                "pvp": True,
                "vacancia": True,
                "rsi_semanal": True,
            },
        },
        "ETF": {
            "top_n": 15,
            "liq_min": 2000000,
            "rsi_max": 35.0,
            "emas": [],
            "filtros_ativos": {
                "liquidez": True,
                "rsi_semanal": True,
            },
        },
        "Cripto": {
            "top_n": 15,
            "stoch_semanal_max": 20.0,
            "emas": [],
            "filtros_ativos": {"stoch_semanal": True},
        },
    },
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
    if os.path.exists(ARQUIVO_CONFIG):
        try:
            with open(ARQUIVO_CONFIG, "r", encoding="utf-8") as f:
                dados = json.load(f)
                geral = {**CONFIG_PADRAO["geral"], **dados.get("geral", {})}
                legendas = dados.get(
                    "legendas_status", CONFIG_PADRAO["legendas_status"]
                )
                macro = {**CONFIG_PADRAO["macro"], **dados.get("macro", {})}
                alocacao = {
                    **CONFIG_PADRAO["alocacao_pilares"],
                    **dados.get("alocacao_pilares", {}),
                }
                indicadores = {
                    **CONFIG_PADRAO["indicadores"],
                    **dados.get("indicadores", {}),
                }
                indicadores["EMA"] = {
                    **CONFIG_PADRAO["indicadores"]["EMA"],
                    **dados.get("indicadores", {}).get("EMA", {}),
                }
                classes = {}
                for chave, padrao in CONFIG_PADRAO["classes"].items():
                    classe_salva = dados.get("classes", {}).get(chave, {})
                    classes[chave] = {**padrao, **classe_salva}
                    classes[chave].pop("fator_ema", None)
                    classes[chave]["emas"] = normalizar_emas_configuradas(
                        classe_salva.get("emas", padrao["emas"])
                    )
                    if "rsi_max" not in classe_salva and "rsi_min" in classe_salva:
                        classes[chave]["rsi_max"] = classe_salva["rsi_min"]
                    classes[chave].pop("rsi_min", None)
                    classes[chave]["filtros_ativos"] = {
                        **padrao.get("filtros_ativos", {}),
                        **classe_salva.get("filtros_ativos", {}),
                    }
                    classes[chave]["filtros_ativos"].pop("ema", None)
                return geral, legendas, macro, alocacao, classes, indicadores
        except Exception as e:
            print(f"Erro ao ler {ARQUIVO_CONFIG}, usando padrão: {e}")
    return (
        CONFIG_PADRAO["geral"],
        CONFIG_PADRAO["legendas_status"],
        CONFIG_PADRAO["macro"],
        CONFIG_PADRAO["alocacao_pilares"],
        CONFIG_PADRAO["classes"],
        CONFIG_PADRAO["indicadores"],
    )


(
    CFG_GERAL,
    CFG_LEGENDAS,
    CFG_MACRO,
    CFG_ALOCACAO,
    CONFIG_CLASSES,
    CFG_INDICADORES,
) = carregar_config()

RSI_PERIODO = CFG_GERAL["rsi_periodo"]
K_SUAVIZACAO = CFG_GERAL["k_suavizacao"]
D_SUAVIZACAO = CFG_GERAL["d_suavizacao"]
NIVEL_SOBREVENDA = CFG_GERAL["nivel_sobrevenda"]
RSI_DESCONTO_PROFUNDO = CFG_GERAL["rsi_desconto_profundo"]
HASH_CONFIG_GERACAO = hashlib.sha256(
    json.dumps(
        {"geral": CFG_GERAL, "classes": CONFIG_CLASSES},
        sort_keys=True,
        ensure_ascii=False,
    ).encode("utf-8")
).hexdigest()


def filtro_ativo(cfg_classe, indicador):
    return cfg_classe.get("filtros_ativos", {}).get(indicador, True)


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
    resp.encoding = "ISO-8859-1"
    soup = BeautifulSoup(resp.text, "lxml")
    tabela = soup.find("table")
    if not tabela:
        return pd.DataFrame()
    colunas = [th.get_text(strip=True) for th in tabela.find_all("th")]
    linhas = []
    for tr in tabela.find_all("tr")[1:]:
        celulas = [td.get_text(strip=True) for td in tr.find_all("td")]
        if len(celulas) == len(colunas):
            linhas.append(celulas)
    return pd.DataFrame(linhas, columns=colunas)


def obter_universo_b3_dinamico():
    headers = {"User-Agent": "Mozilla/5.0"}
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
                print(f"Erro Telegram para {uid} ({resp.status_code}): {resp.text}")
        except Exception as e:
            print(f"Erro ao conectar Telegram para {uid}: {e}")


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
        if not isinstance(simbolo, str) or quote_volume is None:
            continue
        if simbolo.endswith("USDT") and simbolo not in ignorados:
            if not any(
                x in simbolo for x in ["UPUSDT", "DOWNUSDT", "BULLUSDT", "BEARUSDT"]
            ):
                try:
                    volume_usdt = float(quote_volume)
                except (TypeError, ValueError):
                    continue
                pares_validos.append((simbolo, volume_usdt))

    pares_validos.sort(key=lambda x: x[1], reverse=True)
    return [p[0] for p in pares_validos[:top_n]]


def obter_candles_binance(simbolo, intervalo, limite=250):
    url = f"{BINANCE_DATA_API_BASE_URL}/api/v3/klines"
    params = {"symbol": simbolo, "interval": intervalo, "limit": limite}
    dados = requests.get(url, params=params, timeout=15).json()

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
                    if len(df) >= 20:
                        return df
        except Exception as e:
            print(
                f"Aviso brapi histórico ({ticker_limpo}): {e} -> usando fallback yfinance"
            )

    # 2. Plano B automático: Yahoo Finance com saneamento anti-split
    periodo_yf = "2y" if range_brapi == "2y" else "max"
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


def detectar_divergencia_alta(df, janela=35, ordem=2):
    if len(df) < janela + ordem * 2:
        return None

    recorte = df.tail(janela).copy()

    precos = recorte["Close"].values
    rsis = recorte["rsi_padrao"].values

    fundos = []
    # Percorre candles procurando fundos locais (menores que 'ordem' vizinhos à esquerda e direita)
    for i in range(ordem, len(recorte) - ordem):
        eh_fundo = True
        for k in range(1, ordem + 1):
            if precos[i] > precos[i - k] or precos[i] > precos[i + k]:
                eh_fundo = False
                break
        if eh_fundo:
            fundos.append((i, precos[i], rsis[i]))

    if len(fundos) < 2:
        return None

    # Pega os dois fundos mais recentes (fundo1 = anterior, fundo2 = atual)
    idx1, preco1, rsi1 = fundos[-2]
    idx2, preco2, rsi2 = fundos[-1]

    # Garante que o fundo mais recente aconteceu nas últimas 6 semanas e há espaço entre eles
    if (len(recorte) - 1 - idx2) > 6 or (idx2 - idx1) < 3:
        return None

    # 1. Divergência Clássica de Alta: Preço cai (fundo mais baixo), RSI sobe (fundo mais alto)
    if preco2 < preco1 and rsi2 > rsi1 and rsi1 < 50:
        return "Clássica (Exaustão)"

    # 2. Divergência Oculta de Alta: Preço sobe (fundo mais alto), RSI cai (fundo mais baixo)
    if preco2 > preco1 and rsi2 < rsi1:
        return "Oculta (Continuação)"

    return None


def obter_fechamentos_tempo_grafico(df_sem, df_dia, timeframe):
    if timeframe == "1d":
        return df_dia["Close"]
    if timeframe == "1wk":
        return df_sem["Close"]
    if timeframe == "1mo":
        return df_sem["Close"].resample("M").last().dropna()
    raise ValueError(f"Tempo gráfico não suportado para EMA: {timeframe}.")


def avaliar_emas_configuradas(df_sem, df_dia, cfg_classe, preco):
    valores = {}
    for ema in cfg_classe["emas"]:
        fechamentos = obter_fechamentos_tempo_grafico(
            df_sem, df_dia, ema["timeframe"]
        )
        valor_ema = None
        if len(fechamentos) >= ema["periodo"]:
            serie_ema = EMAIndicator(
                close=fechamentos, window=ema["periodo"]
            ).ema_indicator()
            valor_calculado = serie_ema.iloc[-1]
            if pd.notna(valor_calculado):
                valor_ema = float(valor_calculado)
        valores[ema["id"]] = valor_ema

        if not ema["filtrar"]:
            continue
        if valor_ema is None:
            return valores, False
        if ema["condicao"] == "acima" and preco <= valor_ema:
            return valores, False
        if ema["condicao"] == "abaixo" and preco >= valor_ema:
            return valores, False

    return valores, True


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


def calcular_indicadores(df):
    df["rsi_padrao"] = RSIIndicator(close=df["Close"], window=RSI_PERIODO).rsi()
    stoch = StochRSIIndicator(
        close=df["Close"],
        window=RSI_PERIODO,
        smooth1=K_SUAVIZACAO,
        smooth2=D_SUAVIZACAO,
    )
    df["stoch_k"] = stoch.stochrsi_k() * 100
    df["stoch_d"] = stoch.stochrsi_d() * 100

    # Bandas de Bollinger (20 períodos, 2 desvios) para detectar extremos de queda
    if len(df) >= 20:
        bb = BollingerBands(close=df["Close"], window=20, window_dev=2)
        df["bb_low"] = bb.bollinger_lband()
    else:
        df["bb_low"] = df["Close"] * 0.85

    return df


def classificar_oportunidade(rsi_sem, k_sem, k_dia, div_sem, tocou_bb_low):
    extra_div = f" + Div. {div_sem}" if div_sem else ""

    if rsi_sem >= 70.0 and k_sem >= 80.0:
        return "🔴 AGUARDAR (Esticado)"
    if div_sem and rsi_sem <= 62.0:
        return f"💎 APORTE OURO (Div. {div_sem})"
    if rsi_sem <= RSI_DESCONTO_PROFUNDO or tocou_bb_low:
        return f"🏷️ DESCONTO PROFUNDO{extra_div}"
    if k_sem <= NIVEL_SOBREVENDA:
        return "🟢 APORTE FORTE (Desconto)"
    if rsi_sem <= 62.0 or k_dia <= NIVEL_SOBREVENDA:
        return "🟡 ACUMULAÇÃO / DCA"

    return None


def avaliar_ativo_mtf(
    df_sem, df_dia, info, historico, hoje_str, hora_atual, permitir_alerta=True
):
    if df_sem.empty or len(df_dia) < 2:
        return None

    cfg_classe = CONFIG_CLASSES[info["classe"]]
    eh_cripto = info["classe"] == "Cripto"

    df_sem = calcular_indicadores(df_sem)
    rsi_sem = round(float(df_sem["rsi_padrao"].iloc[-1]), 1)
    k_sem = round(float(df_sem["stoch_k"].iloc[-1]), 1)
    bb_low_sem = float(df_sem["bb_low"].iloc[-1])
    preco = float(df_dia["Close"].iloc[-1])

    if eh_cripto:
        if filtro_ativo(cfg_classe, "stoch_semanal") and (
            pd.isna(k_sem) or k_sem > cfg_classe["stoch_semanal_max"]
        ):
            return None
    else:
        if filtro_ativo(cfg_classe, "rsi_semanal") and (
            pd.isna(rsi_sem) or rsi_sem > cfg_classe["rsi_max"]
        ):
            return None

    div_sem = detectar_divergencia_alta(df_sem)

    df_dia = calcular_indicadores(df_dia)
    dia_atual, dia_ant = df_dia.iloc[-1], df_dia.iloc[-2]

    rsi_dia = round(float(dia_atual["rsi_padrao"]), 1)
    k_atual, d_atual = float(dia_atual["stoch_k"]), float(dia_atual["stoch_d"])
    k_ant, d_ant = float(dia_ant["stoch_k"]), float(dia_ant["stoch_d"])
    preco_fmt = info["fmt_preco"](preco)
    valores_ema, emas_aprovadas = avaliar_emas_configuradas(
        df_sem, df_dia, cfg_classe, preco
    )
    if not emas_aprovadas:
        return None

    tocou_bb_low = preco <= bb_low_sem * 1.01

    cruzou_cima = (k_ant <= d_ant) and (k_atual > d_atual)
    k_dia_r, d_dia_r = round(k_atual, 1), round(d_atual, 1)

    status = classificar_oportunidade(
        rsi_sem, k_sem, k_dia_r, div_sem, tocou_bb_low
    )

    if not status:
        status = "⚪ SEM SINAL TÉCNICO"

    eh_oportunidade_top = status.startswith(
        ("💎 APORTE OURO", "🟢 APORTE FORTE", "🏷️ DESCONTO PROFUNDO")
    )

    if (
        permitir_alerta
        and eh_oportunidade_top
        and cruzou_cima
        and historico.get(info["chave_hist"]) != hoje_str
    ):
        linha_div = f"• *Divergência Semanal:* {div_sem} 💎\n" if div_sem else ""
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
            f"{info['emoji']} *JANELA DE APORTE DCA [{info['classe'].upper()}] ({hora_atual})*\n"
            f"📌 *Classificação:* {status}\n"
            f"*Ativo:* {info['nome']} | *Cotação:* {preco_fmt}\n"
            f"{linha_dy}{linhas_fundamentais}"
            f"*{info['extra_label']}:* {info['extra_valor']} ✅\n\n"
            f"🏛️ *Longo Prazo (Semanal):*\n"
            f"{linha_div}"
            f"• *RSI Semanal:* {rsi_sem} | *StochRSI Semanal:* {k_sem}\n\n"
            f"🎯 *Timing (Diário):*\n"
            f"• *RSI Diário:* {rsi_dia} | *StochRSI Diário:* {k_dia_r} (D:{d_dia_r})"
        )
        enviar_telegram(msg, historico)
        historico[info["chave_hist"]] = hoje_str
        salvar_historico(historico)

    return {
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
        "RSI_Sem": rsi_sem,
        "Stoch_Sem": k_sem,
        "RSI_Dia": rsi_dia,
        "Stoch_Dia": f"{k_dia_r} (D:{d_dia_r})",
        "Stoch_Dia_Num": k_dia_r,
        "Status": status,
        **{
            ema["id"]: info["fmt_preco"](valores_ema[ema["id"]])
            if valores_ema[ema["id"]] is not None
            else "—"
            for ema in cfg_classe["emas"]
        },
    }


def coletar_e_alertar_criptos(historico, hoje_str, hora_atual):
    print("Coletando e analisando Top Criptomoedas...")
    registros = []
    top_criptos = CONFIG_CLASSES["Cripto"]["top_n"]

    for simbolo in obter_top_criptos_binance(top_criptos):
        try:
            df_sem = obter_candles_binance(simbolo, "1w", limite=250)
            df_dia = obter_candles_binance(simbolo, "1d", limite=250)
            moeda = simbolo.replace("USDT", "")

            info = {
                "classe": "Cripto",
                "nome": moeda,
                "titulo": f"CRIPTO ({moeda}/USDT)",
                "emoji": "🪙",
                "chave_hist": f"CRYPTO_{simbolo}",
                "fmt_preco": lambda v: f"${v:,.4f}",
                "extra_label": "Qualidade",
                "extra_valor": f"Top {top_criptos} Liquidez Global Binance",
                "dy": "—",
            }

            item = avaliar_ativo_mtf(
                df_sem, df_dia, info, historico, hoje_str, hora_atual
            )
            if item:
                registros.append(item)
        except Exception as e:
            print(f"Erro Cripto {simbolo}: {e}")

    return registros


def coletar_e_alertar_b3(historico, hoje_str, hora_atual, pregao_aberto):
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

            colunas_necessarias = {
                "Liquidez",
                "Cresc_Receita",
                "ROE",
                "Margem",
                "Div_PL",
                "PL",
                "PVP",
                "Vacancia",
                "DY",
                "Div_Semanal",
                "RSI_Sem",
                "Stoch_Sem",
                "RSI_Dia",
                "Stoch_Dia",
                "Hash_Config_Geracao",
            }
            colunas_necessarias.update(
                ema["id"]
                for cfg_classe in CONFIG_CLASSES.values()
                for ema in cfg_classe["emas"]
            )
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
                "chave_hist": f"B3_{categoria}_{ticker}",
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


def descricao_filtro_tecnico(cfg_classe, classe=None):
    regras = []
    if classe == "Cripto":
        if filtro_ativo(cfg_classe, "stoch_semanal"):
            regras.append(
                "StochRSI semanal <= "
                f"{cfg_classe['stoch_semanal_max']:g}"
            )
    elif filtro_ativo(cfg_classe, "rsi_semanal"):
        regras.append(f"RSI semanal <= {cfg_classe['rsi_max']:g}")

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


def salvar_painel_e_resumo(registros, historico, hoje_str, hora_atual):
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
        "RSI_Sem",
        "Stoch_Sem",
        "RSI_Dia",
        "Stoch_Dia",
        "Stoch_Dia_Num",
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

        def obter_prioridade(st):
            if str(st).startswith("💎 APORTE OURO"):
                return 0
            if str(st).startswith("🟢 APORTE FORTE"):
                return 1
            if str(st).startswith("🏷️ DESCONTO PROFUNDO"):
                return 2
            if str(st).startswith("🟡 ACUMULAÇÃO"):
                return 3
            return 4

        df_painel["Ordem"] = df_painel["Status"].apply(obter_prioridade)
        df_painel = df_painel.sort_values(by=["Classe", "Ordem", "Stoch_Sem"]).drop(
            columns=["Ordem"]
        )

    df_export = df_painel.drop(columns=["Stoch_Dia_Num"], errors="ignore")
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
            f"🧭 *Comprar no ciclo de juros atual?* {dj['Crescimento']}",
            "🧾 *Impostos (PF):* Venda com lucro: **15% IR** (isento se vendas no mês <= **R$ 20 mil**). JCP: **15% na fonte**.",
        ),
        (
            f"💰 Ações Pagadoras de Dividendos (Pilar Ações — {p_acoes}%)",
            "Dividendos",
            f"🔍 *Filtro Aplicado:* Top {c_dv['top_n']} por DY (desempate por ROE) | {descricao_filtros_fundamentais('Dividendos', c_dv)} | {descricao_filtro_tecnico(c_dv)}",
            f"🧭 *Comprar no ciclo de juros atual?* {dj['Dividendos']}",
            "🧾 *Impostos (PF):* Venda com lucro: **15% IR** (isento se vendas no mês <= **R$ 20 mil**). JCP: **15% na fonte**.",
        ),
        (
            f"🏢 Fundos Imobiliários (Pilar FIIs — {p_fii}%)",
            "FII",
            f"🔍 *Filtro Aplicado:* Top {c_fi['top_n']} FIIs por DY (desempate por liquidez) | {descricao_filtros_fundamentais('FII', c_fi)} | {descricao_filtro_tecnico(c_fi)} No fallback da brapi, os filtros fundamentais não são verificados; liquidez e critérios técnicos selecionados são aplicados.",
            f"🧭 *Comprar no ciclo de juros atual?* {dj['FII']}",
            "🧾 *Impostos (PF):* Rendimentos mensais **isentos de IR**. Venda com lucro: **20% IR** (sem isenção de R$ 20 mil).",
        ),
        (
            f"📦 ETFs Renda Fixa e Índices (Pilar Renda Fixa — {p_etf}%)",
            "ETF",
            f"🔍 *Filtro Aplicado:* Top {c_et['top_n']} ETFs por volume | {descricao_filtros_fundamentais('ETF', c_et)} | {descricao_filtro_tecnico(c_et)}",
            f"🧭 *Comprar no ciclo de juros atual?* {dj['ETF']}",
            "🧾 *Impostos (PF):* Venda com lucro: **15% IR** em ETFs de Ações (sem isenção) | **15% a 25% na fonte** em ETFs de Renda Fixa.",
        ),
        (
            f"🪙 Criptomoedas Top Liquidez (Pilar Cripto — {p_cripto}%)",
            "Cripto",
            f"🔍 *Filtro Aplicado:* Top {c_cp['top_n']} pares USDT por volume 24h na Binance, excluindo stablecoins e tokens alavancados | {descricao_filtro_tecnico(c_cp, 'Cripto')}",
            f"🧭 *Comprar no ciclo de juros atual?* {dj['Cripto']}",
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
                f"• *2. Gatilhos de Compra (de hora em hora):* Você receberá alertas no privado sempre que um ativo aprovado nos fundamentos ativar um gatilho de compra (`💎 Aporte Ouro`, `🟢 Aporte Forte` ou `🏷️ Desconto Profundo`) com cruzamento de alta no diário.\n"
                f"  ↳ *Criptomoedas:* Monitoradas 24h por dia, 7 dias por semana.\n"
                f"  ↳ *B3 (Ações, FIIs e ETFs):* Monitoradas durante o pregão (segunda a sexta, das 10h às 18h)."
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
    agora_br = datetime.now(ZoneInfo("America/Sao_Paulo"))
    hoje_str = agora_br.strftime("%Y-%m-%d")
    hora_atual = agora_br.strftime("%H:%M")

    historico = carregar_historico()
    if not os.path.exists(ARQUIVO_HISTORICO):
        enviar_telegram(
            "🤖 *Radar Cripto & B3 conectado com sucesso!* Você receberá alertas automáticos aqui sempre que surgirem oportunidades."
        )

    chaves_permanentes = {"LAST_UPDATE_ID", "INSCRITOS"}
    historico = {
        k: v for k, v in historico.items() if v == hoje_str or k in chaves_permanentes
    }
    salvar_historico(historico)
    verificar_comando_start(historico)

    pregao_aberto = (agora_br.weekday() < 5) and (10 <= agora_br.hour <= 18)

    dados_cripto = coletar_e_alertar_criptos(historico, hoje_str, hora_atual)
    dados_b3 = coletar_e_alertar_b3(historico, hoje_str, hora_atual, pregao_aberto)

    salvar_painel_e_resumo(dados_cripto + dados_b3, historico, hoje_str, hora_atual)


if __name__ == "__main__":
    main()
