import os
import json
import hashlib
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

ARQUIVO_CONFIG = "config_filtros.json"
ARQUIVO_HISTORICO = "alertas_enviados.json"

CONFIG_PADRAO = {
    "geral": {"rsi_periodo": 14, "k_suavizacao": 3, "d_suavizacao": 3, "nivel_sobrevenda": 20.0, "rsi_desconto_profundo": 35.0},
    "macro": {
        "cenario_juros": "Juros Elevados / Transição para Corte (Copom)",
        "foco_alocacao": "Carteira Dinâmica: Travar taxas na Renda Fixa (IRFM11/IMAB11) e acumular Ações e FIIs descontados antes da queda da Selic.",
        "decisao_juros": {
            "Crescimento": "✅ SIM (Acumular antes da queda da Selic) — Juros caindo aliviam dívidas e impulsionam empresas de crescimento.",
            "Dividendos": "✅ SIM (Travar Yields altos agora) — Juros altos favorecem bancos/seguros; queda da Selic valoriza as ações.",
            "FII": "✅ SIM (Priorizar Tijolo descontado) — A queda da Selic é o principal gatilho de valorização das cotas de FIIs.",
            "ETF": "✅ SIM (Travar taxas prefixadas/IPCA+) — Comprar antes dos cortes do Copom gera ganho na marcação a mercado.",
            "Cripto": "⚖️ NEUTRO / PROTEÇÃO (Manter aporte regular) — Depende mais dos juros nos EUA (Fed) e funciona como proteção em dólar."
        }
    },

    "alocacao_pilares": {
        "Acoes": 25,
        "FII": 25,
        "ETF": 25,
        "Cripto": 25
    },
    "classes": {
        "Crescimento": {"top_n": 15, "liq_min": 5000000, "cresc_min": 3.0, "roe_min": 12.0, "margem_min": 3.0, "pl_max": 25.0, "fator_ema": 0.90, "rsi_min": 42.0},
        "Dividendos":  {"top_n": 15, "liq_min": 5000000, "dy_min": 6.0, "dy_max": 18.0, "roe_min": 10.0, "div_pl_max": 3.5, "pl_max": 18.0, "pvp_max": 2.5, "fator_ema": 0.85, "rsi_min": 38.0},
        "FII":         {"top_n": 15, "liq_min": 1000000, "fator_ema": 0.75, "rsi_min": 30.0},
        "ETF":         {"top_n": 15, "liq_min": 2000000, "fator_ema": 0.90, "rsi_min": 40.0},
        "Cripto":      {"top_n": 15, "fator_ema": 0.88, "rsi_min": 40.0},
    }
}

BINANCE_API_BASE_URL = "https://api." + "binance.com"
BINANCE_DATA_API_BASE_URL = "https://data-api." + "binance.vision"


def carregar_config():
    if os.path.exists(ARQUIVO_CONFIG):
        try:
            with open(ARQUIVO_CONFIG, "r", encoding="utf-8") as f:
                dados = json.load(f)
                geral = {**CONFIG_PADRAO["geral"], **dados.get("geral", {})}
                macro = {**CONFIG_PADRAO["macro"], **dados.get("macro", {})}
                alocacao = {**CONFIG_PADRAO["alocacao_pilares"], **dados.get("alocacao_pilares", {})}
                classes = {
                    k: {**CONFIG_PADRAO["classes"][k], **dados.get("classes", {}).get(k, {})}
                    for k in CONFIG_PADRAO["classes"]
                }
                return geral, macro, alocacao, classes
        except Exception as e:
            print(f"Erro ao ler {ARQUIVO_CONFIG}, usando padrão: {e}")
    return CONFIG_PADRAO["geral"], CONFIG_PADRAO["macro"], CONFIG_PADRAO["alocacao_pilares"], CONFIG_PADRAO["classes"]

CFG_GERAL, CFG_MACRO, CFG_ALOCACAO, CONFIG_CLASSES = carregar_config()

RSI_PERIODO = CFG_GERAL["rsi_periodo"]
K_SUAVIZACAO = CFG_GERAL["k_suavizacao"]
D_SUAVIZACAO = CFG_GERAL["d_suavizacao"]
NIVEL_SOBREVENDA = CFG_GERAL["nivel_sobrevenda"]
RSI_DESCONTO_PROFUNDO = CFG_GERAL["rsi_desconto_profundo"]

def limpar_numero_br(serie):
    def converter(val):
        if pd.isna(val):
            return 0.0
        if isinstance(val, (int, float)):
            return float(val)
        s = str(val).replace("%", "").strip()
        if "," in s:
            s = s.replace(".", "").replace(",", ".")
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
    ativos_categorizados = [] # Lista de tuplas: (ticker_sa, categoria, vol_minimo, dy_str)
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
        divs = (
            df_acoes[
                (df_acoes["Liq_num"] >= cfg_div["liq_min"]) &
                (df_acoes["PL_num"].between(0.1, cfg_div["pl_max"])) &
                (df_acoes["PVP_num"].between(0.1, cfg_div["pvp_max"])) &
                (df_acoes["DY_num"].between(cfg_div["dy_min"], cfg_div["dy_max"])) &
                (df_acoes["ROE_num"] >= cfg_div["roe_min"]) &
                (df_acoes["Div_PL_num"] <= cfg_div["div_pl_max"])
            ]
            .sort_values(by=["DY_num", "ROE_num"], ascending=[False, False])
            .drop_duplicates(subset=["Papel"])
            .head(cfg_div["top_n"])
        )
        for _, row in divs.iterrows():
            val_str = f"P/L: {row['PL_num']:.1f} • P/VP: {row['PVP_num']:.1f}"
            ativos_categorizados.append((f"{row['Papel']}.SA", "Dividendos", cfg_div["liq_min"], f"{row['DY_num']:.1f}%", val_str))

        # --- FILTRO ISOLADO 2: AÇÕES DE CRESCIMENTO (Com teto de P/L) ---
        cfg_cresc = CONFIG_CLASSES["Crescimento"]
        cresc = (
            df_acoes[
                (df_acoes["Liq_num"] >= cfg_cresc["liq_min"]) &
                (df_acoes["PL_num"].between(0.1, cfg_cresc["pl_max"])) &
                (df_acoes["Cresc_num"] >= cfg_cresc["cresc_min"]) &
                (df_acoes["ROE_num"] >= cfg_cresc["roe_min"]) &
                (df_acoes["Margem_num"] >= cfg_cresc["margem_min"])
            ]
            .sort_values(by=["ROE_num", "Cresc_num"], ascending=[False, False])
            .drop_duplicates(subset=["Papel"])
            .head(cfg_cresc["top_n"])
        )
        for _, row in cresc.iterrows():
            val_str = f"P/L: {row['PL_num']:.1f} • P/VP: {row['PVP_num']:.1f}"
            ativos_categorizados.append((f"{row['Papel']}.SA", "Crescimento", cfg_cresc["liq_min"], "—", val_str))

        print(f"Fundamentus Ações -> Dividendos: {len(divs)} | Crescimento: {len(cresc)}")
    except Exception as e:
        print(f"Erro ao buscar Ações no Fundamentus: {e}")
    # --- FILTROS ISOLADOS 3 & 4: FIIs E ETFs (100% DINÂMICO VIA BRAPI) ---
    cfg_fii = CONFIG_CLASSES["FII"]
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
                    if vol_fin >= cfg_fii["liq_min"]:
                        candidatos_fii.append((vol_fin, f"{ticker}.SA"))
                else:
                    if vol_fin >= cfg_etf["liq_min"]:
                        candidatos_etf.append((vol_fin, f"{ticker}.SA"))

        candidatos_fii.sort(key=lambda x: x[0], reverse=True)
        for _, ticker_sa in candidatos_fii[:cfg_fii["top_n"]]:
            ativos_categorizados.append((ticker_sa, "FII", cfg_fii["liq_min"], "—", "—"))

        candidatos_etf.sort(key=lambda x: x[0], reverse=True)
        for _, ticker_sa in candidatos_etf[:cfg_etf["top_n"]]:
            ativos_categorizados.append((ticker_sa, "ETF", cfg_etf["liq_min"], "—", "—"))

        print(f"Brapi -> FIIs: {min(len(candidatos_fii), cfg_fii['top_n'])} | ETFs: {min(len(candidatos_etf), cfg_etf['top_n'])}")
    except Exception as e:
        print(f"Erro ao buscar FIIs/ETFs na brapi: {e}")

    return ativos_categorizados
def carregar_historico():
    if os.path.exists(ARQUIVO_HISTORICO):
        with open(ARQUIVO_HISTORICO, "r") as f:
            return json.load(f)
    return {}

def salvar_historico(historico):
    with open(ARQUIVO_HISTORICO, "w") as f:
        json.dump(historico, f, indent=2)

def enviar_telegram(mensagem):
    url = "https://" + "api.telegram.org/bot" + TELEGRAM_TOKEN + "/sendMessage"
    link_painel = "https://github" + ".com/danillosrangel/meuradar/blob/main/painel_mercado.md"
    texto_completo = f"{mensagem}\n\n📊 [Abrir Tabela Completa em Tempo Real]({link_painel})"
    
    payload = {
        "chat_id": CHAT_ID,
        "text": texto_completo,
        "parse_mode": "Markdown",
        "disable_web_page_preview": True
    }
    try:
        resp = requests.post(url, json=payload, timeout=15)
        if resp.status_code != 200:
            print(f"Erro Telegram ({resp.status_code}): {resp.text}")
    except Exception as e:
        print(f"Erro ao conectar Telegram: {e}")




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
        raise RuntimeError("Nao foi possivel obter a lista de tickers da Binance: " + " | ".join(erros))

    ignorados = {"USDCUSDT", "FDUSDUSDT", "TUSDUSDT", "BUSDUSDT", "USDPUSDT", "DAIUSDT", "EURUSDT"}
    pares_validos = []

    for item in resp:
        if not isinstance(item, dict):
            continue
        simbolo = item.get("symbol")
        quote_volume = item.get("quoteVolume")
        if not isinstance(simbolo, str) or quote_volume is None:
            continue
        if simbolo.endswith("USDT") and simbolo not in ignorados:
            if not any(x in simbolo for x in ["UPUSDT", "DOWNUSDT", "BULLUSDT", "BEARUSDT"]):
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
    
    df = pd.DataFrame(dados, columns=[
        "open_time", "Open", "High", "Low", "Close", "Volume",
        "close_time", "quote_volume", "trades", "taker_base", "taker_quote", "ignore"
    ])
    df["Close"] = df["Close"].astype(float)
    df["close_time"] = pd.to_datetime(df["close_time"], unit="ms")
    df = df.set_index("close_time")
    return df


def obter_dados_yf(ticker, periodo, intervalo):
    df = yf.download(ticker, period=periodo, interval=intervalo, progress=False, auto_adjust=True)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df.dropna()

def detectar_divergencia_alta(df, janela=35, ordem=2):
    """
    Detecta Divergência Clássica ou Oculta de Alta nos últimos 'janela' candles.
    Compara os dois últimos fundos locais (pivots) de Preço (Close/Low) vs RSI Padrão.
    """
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

def verificar_tendencia_hibrida(df, fator_ema=0.85):
    qtd = len(df)
    if qtd >= 205:
        periodo = 200
    elif qtd >= 55:
        periodo = 50
    else:
        return False, "Histórico Insuficiente", 0.0

    ema = EMAIndicator(close=df["Close"], window=periodo).ema_indicator()
    df["ma_filtro"] = ema
    fechamento = float(df["Close"].iloc[-1])
    valor_ma = float(df["ma_filtro"].iloc[-1])

    return (fechamento >= valor_ma * fator_ema), f"EMA {periodo}", valor_ma

def calcular_indicadores(df):
    df["rsi_padrao"] = RSIIndicator(close=df["Close"], window=RSI_PERIODO).rsi()
    stoch = StochRSIIndicator(
        close=df["Close"],
        window=RSI_PERIODO,
        smooth1=K_SUAVIZACAO,
        smooth2=D_SUAVIZACAO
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

def classificar_oportunidade(acima_ema, rsi_sem, k_sem, rsi_dia, k_dia, dist_ma_sem, div_sem, tocou_bb_low, cruzou_dia_cima):
    # PORTA 1: Ativo acima do piso da EMA 200 Semanal (A favor da tendência / DCA normal)
    if acima_ema:
        if rsi_sem >= 70.0 and k_sem >= 80.0:
            return "🔴 AGUARDAR (Esticado)"
        if div_sem and rsi_sem <= 62.0:
            return "💎 APORTE OURO (Divergência)"
        if k_sem <= NIVEL_SOBREVENDA or dist_ma_sem <= 5.0:
            return "🟢 APORTE FORTE (Desconto)"
        if (40.0 <= rsi_sem <= 62.0) or (k_dia <= NIVEL_SOBREVENDA):
            return "🟡 ACUMULAÇÃO / DCA"
        return None

    # PORTA 2: Ativo excelente abaixo da EMA 200 Semanal (Desconto Profundo / Contrarian)
    # Exige RSI Semanal descontado (<= 35) ou toque na Banda Inferior de Bollinger + sinal de estabilização no diário
    exaustao_venda = (rsi_sem <= RSI_DESCONTO_PROFUNDO) or tocou_bb_low
    estabilizando = cruzou_dia_cima or (k_dia <= NIVEL_SOBREVENDA)
    if exaustao_venda and estabilizando:
        return "🏷️ DESCONTO PROFUNDO"

    return None

def avaliar_ativo_mtf(df_sem, df_dia, info, historico, hoje_str, hora_atual, permitir_alerta=True):
    regra = CONFIG_CLASSES[info["classe"]]

    acima_ema, nome_ma_sem, val_ma_sem = verificar_tendencia_hibrida(df_sem, fator_ema=regra["fator_ema"])
    if val_ma_sem == 0.0:
        return None

    df_sem = calcular_indicadores(df_sem)
    rsi_sem = round(float(df_sem["rsi_padrao"].iloc[-1]), 1)
    k_sem = round(float(df_sem["stoch_k"].iloc[-1]), 1)
    bb_low_sem = float(df_sem["bb_low"].iloc[-1])

    # Se estiver acima da EMA, respeita o RSI mínimo da classe; se estiver abaixo, avalia pela Porta 2
    if acima_ema and rsi_sem < regra["rsi_min"]:
        return None

    div_sem = detectar_divergencia_alta(df_sem)

    df_dia = calcular_indicadores(df_dia)
    dia_atual, dia_ant = df_dia.iloc[-1], df_dia.iloc[-2]

    rsi_dia = round(float(dia_atual["rsi_padrao"]), 1)
    k_atual, d_atual = float(dia_atual["stoch_k"]), float(dia_atual["stoch_d"])
    k_ant, d_ant = float(dia_ant["stoch_k"]), float(dia_ant["stoch_d"])
    preco = float(dia_atual["Close"])
    preco_fmt = info["fmt_preco"](preco)
    dist_ma_sem = round(((preco - val_ma_sem) / val_ma_sem) * 100, 1)
    tocou_bb_low = preco <= bb_low_sem * 1.01

    cruzou_cima = (k_ant <= d_ant) and (k_atual > d_atual)
    k_dia_r, d_dia_r = round(k_atual, 1), round(d_atual, 1)

    status = classificar_oportunidade(
        acima_ema, rsi_sem, k_sem, rsi_dia, k_dia_r, dist_ma_sem, div_sem, tocou_bb_low, cruzou_cima
    )
    if not status:
        return None

    eh_oportunidade_top = status in ["💎 APORTE OURO (Divergência)", "🟢 APORTE FORTE (Desconto)", "🏷️ DESCONTO PROFUNDO"]

    if permitir_alerta and eh_oportunidade_top and cruzou_cima and historico.get(info["chave_hist"]) != hoje_str:
        linha_div = f"• *Divergência Semanal:* {div_sem} 💎\n" if div_sem else ""
        linha_dy = f"• *Dividend Yield (12m):* {info.get('dy', '—')}\n" if info.get("dy", "—") != "—" else ""
        linha_val = f"• *Valuation:* {info.get('valuation', '—')}\n" if info.get("valuation", "—") != "—" else ""
        msg = (
            f"{info['emoji']} *JANELA DE APORTE DCA [{info['classe'].upper()}] ({hora_atual})*\n"
            f"📌 *Classificação:* {status}\n"
            f"*Ativo:* {info['nome']} | *Cotação:* {preco_fmt}\n"
            f"{linha_dy}{linha_val}"
            f"*{info['extra_label']}:* {info['extra_valor']} ✅\n\n"
            f"🏛️ *Longo Prazo (Semanal):*\n"
            f"• Distância p/ {nome_ma_sem}: {dist_ma_sem:+.1f}% ({info['fmt_preco'](val_ma_sem)})\n"
            f"{linha_div}"
            f"• *RSI Semanal:* {rsi_sem} | *StochRSI Semanal:* {k_sem}\n\n"
            f"🎯 *Timing (Diário):*\n"
            f"• *RSI Diário:* {rsi_dia} | *StochRSI Diário:* {k_dia_r} (D:{d_dia_r})"
        )
        enviar_telegram(msg)
        historico[info["chave_hist"]] = hoje_str
        salvar_historico(historico)

    return {
        "Classe": info["classe"],
        "Ativo": info["nome"],
        "Preco": preco_fmt,
        "DY": info.get("dy", "—"),
        "Valuation": info.get("valuation", "—"),
        "Dist_MA_Sem": f"{dist_ma_sem:+.1f}% ({nome_ma_sem})",
        "Div_Semanal": div_sem if div_sem else "—",
        "RSI_Sem": rsi_sem,
        "Stoch_Sem": k_sem,
        "RSI_Dia": rsi_dia,
        "Stoch_Dia": f"{k_dia_r} (D:{d_dia_r})",
        "Stoch_Dia_Num": k_dia_r,
        "Status": status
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
                "valuation": "—"
            }

            item = avaliar_ativo_mtf(df_sem, df_dia, info, historico, hoje_str, hora_atual)
            if item:
                registros.append(item)
        except Exception as e:
            print(f"Erro Cripto {simbolo}: {e}")

    return registros

def coletar_e_alertar_b3(historico, hoje_str, hora_atual, pregao_aberto):
    if not pregao_aberto and os.path.exists("painel_mercado.csv"):
        try:
            df_antigo = pd.read_csv("painel_mercado.csv")
            colunas_necessarias = {"Valuation", "DY", "Dist_MA_Sem", "Div_Semanal", "RSI_Sem", "Stoch_Sem", "RSI_Dia", "Stoch_Dia"}
            if colunas_necessarias.issubset(df_antigo.columns):
                df_b3 = df_antigo[df_antigo["Classe"].isin(["Crescimento", "Dividendos", "FII"])]
                if not df_b3.empty:
                    print("B3 fechada: reaproveitando dados da B3 do último pregão.")
                    return df_antigo[df_antigo["Classe"] != "Cripto"].to_dict("records")
        except Exception:
            pass

    print("Coletando e analisando Universo Dinâmico da B3...")
    registros = []
    lista_completa = obter_universo_b3_dinamico()
    print(f"Total de ativos aprovados nos fundamentos: {len(lista_completa)}")

    for ticker, categoria, vol_minimo, dy_str, val_str in lista_completa:
        try:
            df_dia = obter_dados_yf(ticker, periodo="2y", intervalo="1d")
            if len(df_dia) < 60:
                continue

            vol_medio = (df_dia["Close"] * df_dia["Volume"]).tail(20).mean()
            if vol_medio < vol_minimo:
                continue

            df_sem = obter_dados_yf(ticker, periodo="max", intervalo="1wk")
            nome_limpo = ticker.replace(".SA", "")
            permitir_alerta = pregao_aberto and (str(df_dia.index[-1].date()) == hoje_str)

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
                "valuation": val_str
            }
            item = avaliar_ativo_mtf(df_sem, df_dia, info, historico, hoje_str, hora_atual, permitir_alerta)
            if item:
                registros.append(item)
        except Exception as e:
            print(f"Erro B3 {ticker}: {e}")

    return registros
def salvar_painel_e_resumo(registros, historico, hoje_str, hora_atual, enviar_resumo_domingo):
    colunas = ["Classe", "Ativo", "Preco", "DY", "Valuation", "Dist_MA_Sem", "Div_Semanal", "RSI_Sem", "Stoch_Sem", "RSI_Dia", "Stoch_Dia", "Stoch_Dia_Num", "Status"]
    df_painel = pd.DataFrame(registros, columns=colunas)

    if not df_painel.empty:
        ordem_status = {
            "💎 APORTE OURO (Divergência)": 0,
            "🟢 APORTE FORTE (Desconto)": 1,
            "🏷️ DESCONTO PROFUNDO": 2,
            "🟡 ACUMULAÇÃO / DCA": 3,
            "🔴 AGUARDAR (Esticado)": 4
        }
        df_painel["Ordem"] = df_painel["Status"].map(ordem_status).fillna(4)
        df_painel = df_painel.sort_values(by=["Classe", "Ordem", "Stoch_Sem"]).drop(columns=["Ordem"])

    df_export = df_painel.drop(columns=["Stoch_Dia_Num"], errors="ignore")
    df_export.to_csv("painel_mercado.csv", index=False)
    sincronizar_mensagem_fixada(df_export, historico, hoje_str, hora_atual)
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
            f"🔍 *Filtro Aplicado:* Top {c_cr['top_n']} por ROE | Liquidez >= R$ {c_cr['liq_min']/1_000_000:g}M/dia, P/L <= {c_cr['pl_max']:g}, Cresc. Receita 5a >= {c_cr['cresc_min']:g}%, ROE >= {c_cr['roe_min']:g}%, Margem Líq. >= {c_cr['margem_min']:g}% | Técnico: >= {int(c_cr['fator_ema']*100)}% EMA 200 e RSI >= {c_cr['rsi_min']:g}.",
            f"🧭 *Comprar no ciclo de juros atual?* {dj['Crescimento']}",
            "🧾 *Impostos (PF):* Venda com lucro: **15% IR** (isento se vendas no mês <= **R$ 20 mil**). JCP: **15% na fonte**."
        ),
        (
            f"💰 Ações Pagadoras de Dividendos (Pilar Ações — {p_acoes}%)",
            "Dividendos",
            f"🔍 *Filtro Aplicado:* Top {c_dv['top_n']} por DY | Liquidez >= R$ {c_dv['liq_min']/1_000_000:g}M/dia, P/L <= {c_dv['pl_max']:g}, P/VP <= {c_dv['pvp_max']:g}, DY {c_dv['dy_min']:g}%–{c_dv['dy_max']:g}%, ROE >= {c_dv['roe_min']:g}%, Dív/PL <= {c_dv['div_pl_max']:g} | Técnico: >= {int(c_dv['fator_ema']*100)}% EMA 200 e RSI >= {c_dv['rsi_min']:g}.",
            f"🧭 *Comprar no ciclo de juros atual?* {dj['Dividendos']}",
            "🧾 *Impostos (PF):* Venda com lucro: **15% IR** (isento se vendas no mês <= **R$ 20 mil**). JCP: **15% na fonte**."
        ),
        (
            f"🏢 Fundos Imobiliários (Pilar FIIs — {p_fii}%)",
            "FII",
            f"🔍 *Filtro Aplicado:* Top {c_fi['top_n']} FIIs por Liquidez >= R$ {c_fi['liq_min']/1_000_000:g}M/dia | Técnico: >= {int(c_fi['fator_ema']*100)}% EMA 200 e RSI >= {c_fi['rsi_min']:g}.",
            f"🧭 *Comprar no ciclo de juros atual?* {dj['FII']}",
            "🧾 *Impostos (PF):* Rendimentos mensais **isentos de IR**. Venda com lucro: **20% IR** (sem isenção de R$ 20 mil)."
        ),
        (
            f"📦 ETFs Renda Fixa e Índices (Pilar Renda Fixa — {p_etf}%)",
            "ETF",
            f"🔍 *Filtro Aplicado:* Top {c_et['top_n']} ETFs por Liquidez >= R$ {c_et['liq_min']/1_000_000:g}M/dia | Técnico: >= {int(c_et['fator_ema']*100)}% EMA 200 e RSI >= {c_et['rsi_min']:g}.",
            f"🧭 *Comprar no ciclo de juros atual?* {dj['ETF']}",
            "🧾 *Impostos (PF):* Venda com lucro: **15% IR** em ETFs de Ações (sem isenção) | **15% a 25% na fonte** em ETFs de Renda Fixa."
        ),
        (
            f"🪙 Criptomoedas Top Liquidez (Pilar Cripto — {p_cripto}%)",
            "Cripto",
            f"🔍 *Filtro Aplicado:* Top {c_cp['top_n']} pares USDT por Volume 24h na Binance | Técnico: >= {int(c_cp['fator_ema']*100)}% EMA 200 e RSI >= {c_cp['rsi_min']:g}.",
            f"🧭 *Comprar no ciclo de juros atual?* {dj['Cripto']}",
            "🧾 *Impostos (PF):* Corretora Nacional: **15% IR** (isento se vendas no mês <= **R$ 35 mil**) | Exterior: **15% IR** anual."
        ),
    ]

    blocos_md = [
        f"# 🏛️ Painel de Aportes Mensais (Carteira Dinâmica: {resumo_pilares})",
        f"**Última atualização:** {hoje_str} {hora_atual} (Horário de Brasília)\n",
        f"> 🧭 **Termômetro Macro ({CFG_MACRO['cenario_juros']}):** {CFG_MACRO['foco_alocacao']}\n",
        f"* **💎 APORTE OURO (Divergência):** Divergência Clássica ou Oculta de Alta confirmada no gráfico semanal\n",
        f"* **🟢 APORTE FORTE (Desconto):** StochRSI Semanal <= 20 ou preço encostado na EMA 200 semanal (<= +5%)\n",
        f"* **🏷️ DESCONTO PROFUNDO:** Ativo excelente abaixo da EMA 200 semanal com exaustão de venda (RSI Semanal <= {RSI_DESCONTO_PROFUNDO:g} ou Banda Inferior de Bollinger) + estabilização no diário\n",
        f"* **🟡 ACUMULAÇÃO / DCA:** Ativo lateralizado (RSI Semanal entre 40 e 62) — ideal para aporte recorrente\n",
        f"* **🔴 AGUARDAR (Esticado):** RSI Semanal >= 70 e StochRSI Semanal >= 80 — segurar aporte neste mês\n"
    ]

    resumo_blocos = {}

    for titulo, chave_classe, desc_filtro, nota_juros, nota_fiscal in secoes:
        blocos_md.append(f"\n---\n## {titulo}\n{desc_filtro}\n\n{nota_juros}\n\n{nota_fiscal}\n")
        df_classe = df_export[df_export["Classe"] == chave_classe].drop(columns=["Classe"])

        if chave_classe != "Dividendos":
            df_classe = df_classe.drop(columns=["DY"], errors="ignore")
        if chave_classe not in ["Crescimento", "Dividendos"]:
            df_classe = df_classe.drop(columns=["Valuation"], errors="ignore")

        if df_classe.empty:
            blocos_md.append("_Nenhum ativo desta classe dentro dos critérios técnicos e fundamentalistas no momento._\n")
            resumo_blocos[chave_classe] = "• Nenhuma oportunidade dentro dos critérios no momento."
        else:
            blocos_md.append(df_classe.to_markdown(index=False) + "\n")
            top5 = df_classe.head(5)
            linhas_resumo = []
            for _, row in top5.iterrows():
                extra_dy = f" | DY: {row['DY']}" if chave_classe == "Dividendos" else ""
                linhas_resumo.append(
                    f"• *{row['Ativo']}* ({row['Preco']}{extra_dy}) — RSI Sem: {row['RSI_Sem']} | Stoch Sem: {row['Stoch_Sem']}"
                )
            resumo_blocos[chave_classe] = "\n".join(linhas_resumo)

    with open("painel_mercado.md", "w", encoding="utf-8") as f:
        f.write("\n".join(blocos_md))

    if enviar_resumo_domingo:
        msg = (
            f"📋 *RADAR SEMANAL - CARTEIRA ({resumo_pilares})*\n"
            f"🧭 _{CFG_MACRO['cenario_juros']}_\n\n"
            f"🚀 *AÇÕES DE CRESCIMENTO:*\n{resumo_blocos['Crescimento']}\n\n"
            f"💰 *PAGADORAS DE DIVIDENDOS:*\n{resumo_blocos['Dividendos']}\n\n"
            f"🏢 *FUNDOS IMOBILIÁRIOS (FIIs):*\n{resumo_blocos['FII']}\n\n"
            f"📦 *ETFs (RENDA FIXA / ÍNDICES):*\n{resumo_blocos['ETF']}\n\n"
            f"🪙 *CRIPTOMOEDAS (TOP {c_cp['top_n']} LIQUIDEZ):*\n{resumo_blocos['Cripto']}"
        )
        enviar_telegram(msg)
        historico["RESUMO_SEMANAL"] = hoje_str
        salvar_historico(historico)
def sincronizar_mensagem_fixada(df_export, historico, hoje_str, hora_atual):
    link_painel = "https://github" + ".com/danillosrangel/meuradar/blob/main/painel_mercado.md"
    
    # Gera uma assinatura única do conteúdo atual da tabela (ignorando horário)
    conteudo_tabela = df_export.to_csv(index=False)
    hash_atual = hashlib.md5(conteudo_tabela.encode("utf-8")).hexdigest()
    hash_anterior = historico.get("PAINEL_HASH", "")

    # Se a tabela não mudou nada desde a última atualização, não faz nada
    if hash_atual == hash_anterior and historico.get("PAINEL_MSG_ID"):
        print("Tabela sem alterações. Nenhuma atualização necessária no Telegram.")
        return

    total = len(df_export)
    aporte_forte = len(df_export[df_export["Status"].str.contains("APORTE OURO|APORTE FORTE|DESCONTO PROFUNDO", na=False)])
    acumulacao = len(df_export[df_export["Status"].str.contains("ACUMULAÇÃO", na=False)])
    
    texto_fixado = (
        f"📊 [ABRIR TABELA COMPLETA DE APORTES DCA]({link_painel})\n"
        f"🕒 *Atualizado:* {hoje_str} às {hora_atual}\n\n"
        f"🟢 *Aporte Forte (Desconto):* {aporte_forte}\n"
        f"🟡 *Acumulação / Lateralizado:* {acumulacao}\n"
        f"📋 *Total Aprovados nos Fundamentos:* {total}"
    )

    base_url = "https://" + "api.telegram.org/bot" + TELEGRAM_TOKEN
    msg_id = historico.get("PAINEL_MSG_ID")

    # Tenta editar a mensagem fixada existente
    if msg_id:
        resp_edit = requests.post(
            f"{base_url}/editMessageText",
            json={
                "chat_id": CHAT_ID,
                "message_id": msg_id,
                "text": texto_fixado,
                "parse_mode": "Markdown",
                "disable_web_page_preview": True
            },
            timeout=15
        ).json()

        if resp_edit.get("ok"):
            historico["PAINEL_HASH"] = hash_atual
            salvar_historico(historico)
            print("Mensagem fixada no Telegram editada com sucesso!")
            return
        else:
            print(f"Não foi possível editar a mensagem anterior ({resp_edit.get('description')}). Criando nova...")

    # Se não existia mensagem anterior (ou foi apagada), envia uma nova e fixa no topo
    resp_send = requests.post(
        f"{base_url}/sendMessage",
        json={
            "chat_id": CHAT_ID,
            "text": texto_fixado,
            "parse_mode": "Markdown",
            "disable_web_page_preview": True
        },
        timeout=15
    ).json()

    if resp_send.get("ok"):
        novo_msg_id = resp_send["result"]["message_id"]
        historico["PAINEL_MSG_ID"] = novo_msg_id
        historico["PAINEL_HASH"] = hash_atual
        salvar_historico(historico)

        # Fixa a mensagem automaticamente no topo do chat
        requests.post(
            f"{base_url}/pinChatMessage",
            json={
                "chat_id": CHAT_ID,
                "message_id": novo_msg_id,
                "disable_notification": True
            },
            timeout=10
        )
        print("Nova mensagem criada e fixada automaticamente no Telegram!")

def verificar_comando_start(historico):
    url = "https://" + "api.telegram.org/bot" + TELEGRAM_TOKEN + "/getUpdates"
    ultimo_id = historico.get("LAST_UPDATE_ID", 0)
    params = {"offset": ultimo_id + 1, "timeout": 5}

    try:
        resp = requests.get(url, params=params, timeout=10).json()
        if not resp.get("ok"):
            return False

        pediu_start = False
        maior_id = ultimo_id

        for item in resp.get("result", []):
            update_id = item.get("update_id", 0)
            if update_id > maior_id:
                maior_id = update_id

            msg = item.get("message", {})
            chat_remetente = str(msg.get("chat", {}).get("id", ""))
            texto = msg.get("text", "").strip().lower()

            if chat_remetente == str(CHAT_ID) and (texto.startswith("/start") or texto.startswith("/mercado")):
                pediu_start = True

        if maior_id > ultimo_id:
            historico["LAST_UPDATE_ID"] = maior_id
            salvar_historico(historico)

        return pediu_start
    except Exception as e:
        print(f"Erro ao ler comandos do Telegram: {e}")
        return False
        
def main():
    agora_br = datetime.now(ZoneInfo("America/Sao_Paulo"))
    hoje_str = agora_br.strftime("%Y-%m-%d")
    hora_atual = agora_br.strftime("%H:%M")

    historico = carregar_historico()

    if not os.path.exists(ARQUIVO_HISTORICO):
        enviar_telegram("🤖 *Radar Cripto & B3 conectado com sucesso!* Você receberá alertas automáticos aqui sempre que surgirem oportunidades.")
    
    chaves_permanentes = {"PAINEL_MSG_ID", "PAINEL_HASH", "LAST_UPDATE_ID"}
    historico = {k: v for k, v in historico.items() if v == hoje_str or k in chaves_permanentes}
    salvar_historico(historico)

    # Se você enviou /start (por exemplo, após apagar o chat), força o reenvio e fixação do painel
    if verificar_comando_start(historico):
        historico.pop("PAINEL_MSG_ID", None)
        historico.pop("PAINEL_HASH", None)
        salvar_historico(historico)
        print("Comando /start detectado: recriando mensagem fixada com o link do painel...")

    pregao_aberto = (agora_br.weekday() < 5) and (10 <= agora_br.hour <= 18)
    enviar_resumo_domingo = (agora_br.weekday() == 6) and (agora_br.hour == 20) and (historico.get("RESUMO_SEMANAL") != hoje_str)

    dados_cripto = coletar_e_alertar_criptos(historico, hoje_str, hora_atual)
    dados_b3 = coletar_e_alertar_b3(historico, hoje_str, hora_atual, pregao_aberto)

    salvar_painel_e_resumo(dados_cripto + dados_b3, historico, hoje_str, hora_atual, enviar_resumo_domingo)

if __name__ == "__main__":
    main()
