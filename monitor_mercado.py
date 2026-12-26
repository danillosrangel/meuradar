import os
import json
from io import StringIO
import requests
import yfinance as yf
import pandas as pd
from datetime import datetime
from zoneinfo import ZoneInfo
from ta.momentum import StochRSIIndicator
from ta.trend import EMAIndicator

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]

RSI_PERIODO = 14
K_SUAVIZACAO = 3
D_SUAVIZACAO = 3
NIVEL_SOBREVENDA = 20.0

TOP_N_CRIPTOS = 35
VOL_MIN_ACOES_BRL = 15_000_000
VOL_MIN_FIIS_ETFS_BRL = 2_000_000

ARQUIVO_HISTORICO = "alertas_enviados.json"

BINANCE_API_BASE_URL = "https://api.binance.com"
BINANCE_DATA_API_BASE_URL = "https://data-api.binance.vision"


def limpar_numero_br(serie):
    return (
        serie.astype(str)
        .str.replace("%", "", regex=False)
        .str.replace(".", "", regex=False)
        .str.replace(",", ".", regex=False)
        .apply(pd.to_numeric, errors="coerce")
        .fillna(0.0)
    )

def obter_universo_b3_dinamico():
    headers = {"User-Agent": "Mozilla/5.0"}
    ativos_categorizados = [] # Lista de tuplas: (ticker_sa, categoria, vol_minimo)

    # 1. AÇÕES: Crescimento vs. Dividendos (via Fundamentus)
    try:
        resp_acoes = requests.get("https://www.fundamentus.com.br/resultado.php", headers=headers, timeout=20)
        df_acoes = pd.read_html(StringIO(resp_acoes.text), decimal=",", thousands=".")[0]
        
        df_acoes["Liq_num"] = limpar_numero_br(df_acoes["Liq.2meses"])
        df_acoes["DY_num"] = limpar_numero_br(df_acoes["Div.Yield"])
        df_acoes["ROE_num"] = limpar_numero_br(df_acoes["ROE"])
        df_acoes["Cresc_num"] = limpar_numero_br(df_acoes["Cresc. Rec.5a"])
        df_acoes["PL_num"] = limpar_numero_br(df_acoes["P/L"])

        # Filtro base de qualidade e liquidez (> R$ 10M e empresa lucrativa)
        base_acoes = df_acoes[(df_acoes["Liq_num"] >= 10_000_000) & (df_acoes["PL_num"] > 0)]

        # Pagadoras de Dividendos (DY >= 6% e ROE >= 10%)
        divs = base_acoes[(base_acoes["DY_num"] >= 6.0) & (base_acoes["ROE_num"] >= 10.0)]
        for papel in divs["Papel"].unique():
            ativos_categorizados.append((f"{papel}.SA", "Dividendos", 10_000_000))

        # Crescimento (Crescimento de Receita >= 10% e ROE >= 15%)
        cresc = base_acoes[(base_acoes["Cresc_num"] >= 10.0) & (base_acoes["ROE_num"] >= 15.0)]
        for papel in cresc["Papel"].unique():
            ativos_categorizados.append((f"{papel}.SA", "Crescimento", 10_000_000))
    except Exception as e:
        print(f"Erro ao buscar Ações no Fundamentus: {e}")

    # 2. FUNDOS IMOBILIÁRIOS (via Fundamentus FIIs)
    fiis_conhecidos = set()
    try:
        resp_fiis = requests.get("https://www.fundamentus.com.br/fii_resultado.php", headers=headers, timeout=20)
        df_fiis = pd.read_html(StringIO(resp_fiis.text), decimal=",", thousands=".")[0]
        
        df_fiis["Liq_num"] = limpar_numero_br(df_fiis["Liquidez"])
        df_fiis["DY_num"] = limpar_numero_br(df_fiis["Dividend Yield"])
        df_fiis["PVP_num"] = limpar_numero_br(df_fiis["P/VP"])

        fiis_conhecidos = set(df_fiis["Papel"].unique())
        fiis_filtrados = df_fiis[
            (df_fiis["Liq_num"] >= 1_000_000) &
            (df_fiis["DY_num"] >= 8.0) &
            (df_fiis["PVP_num"].between(0.75, 1.10))
        ]
        for papel in fiis_filtrados["Papel"].unique():
            ativos_categorizados.append((f"{papel}.SA", "FII", 1_000_000))
    except Exception as e:
        print(f"Erro ao buscar FIIs no Fundamentus: {e}")

    # 3. ETFs e BDRs (via lista pública gratuita da brapi.dev)
    try:
        url_brapi = "https://" + "brapi.dev" + "/api/quote/list"
        resp_brapi = requests.get(url_brapi, timeout=20).json()
        for item in resp_brapi.get("stocks", []):
            ticker = item.get("stock", "")
            vol = item.get("volume", 0) or 0
            preco = item.get("close", 0) or 0
            vol_fin = vol * preco

            if ticker.endswith("11") and ticker not in fiis_conhecidos and vol_fin >= 2_000_000:
                ativos_categorizados.append((f"{ticker}.SA", "ETF", 2_000_000))
            elif (ticker.endswith("34") or ticker.endswith("35")) and vol_fin >= 2_000_000:
                ativos_categorizados.append((f"{ticker}.SA", "BDR", 2_000_000))
    except Exception as e:
        print(f"Erro ao buscar ETFs/BDRs na brapi: {e}")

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


def calcular_stoch_rsi(df):
    stoch = StochRSIIndicator(
        close=df["Close"],
        window=RSI_PERIODO,
        smooth1=K_SUAVIZACAO,
        smooth2=D_SUAVIZACAO
    )
    df["stoch_k"] = stoch.stochrsi_k() * 100
    df["stoch_d"] = stoch.stochrsi_d() * 100
    return df

def verificar_tendencia_hibrida(df):
    qtd = len(df)
    if qtd >= 205:
        periodo_ema = 200
    elif qtd >= 55:
        periodo_ema = 50
    else:
        return False, "Histórico Insuficiente", 0.0

    ema = EMAIndicator(close=df["Close"], window=periodo_ema)
    df["ema_filtro"] = ema.ema_indicator()
    
    fechamento = df["Close"].iloc[-1]
    valor_ema = df["ema_filtro"].iloc[-1]
    return (fechamento > valor_ema), f"EMA {periodo_ema}", valor_ema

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
    df.set_index("close_time", inplace=True)
    return df

def varrer_criptos(historico, hoje_str, hora_atual):
    print("Varrendo Top Criptomoedas (24/7)...")
    top_criptos = obter_top_criptos_binance(TOP_N_CRIPTOS)
    
    for simbolo in top_criptos:
        chave_hist = f"CRYPTO_{simbolo}"
        if historico.get(chave_hist) == hoje_str:
            continue
            
        try:
            df_sem = obter_candles_binance(simbolo, "1w", limite=250)
            tend_sem, nome_ema_sem, val_ema_sem = verificar_tendencia_hibrida(df_sem)
            if not tend_sem:
                continue
                
            df_sem = calcular_stoch_rsi(df_sem)
            stoch_k_sem = df_sem["stoch_k"].iloc[-1]

            df_dia = obter_candles_binance(simbolo, "1d", limite=250)
            tend_dia, nome_ema_dia, val_ema_dia = verificar_tendencia_hibrida(df_dia)
            if not tend_dia:
                continue
                
            df_dia = calcular_stoch_rsi(df_dia)
            dia_atual = df_dia.iloc[-1]
            dia_ant = df_dia.iloc[-2]

            k_atual, d_atual = dia_atual["stoch_k"], dia_atual["stoch_d"]
            k_ant, d_ant = dia_ant["stoch_k"], dia_ant["stoch_d"]

            cruzou_cima = (k_ant <= d_ant) and (k_atual > d_atual)
            em_sobrevenda = (k_ant < NIVEL_SOBREVENDA) or (k_atual < NIVEL_SOBREVENDA)

            if cruzou_cima and em_sobrevenda:
                moeda = simbolo.replace("USDT", "")
                msg = (
                    f"🪙 *OPORTUNIDADE CRIPTO ({moeda}/USDT - {hora_atual})*\n\n"
                    f"*Cotação Atual:* ${dia_atual['Close']:,.4f}\n"
                    f"*Qualidade:* Top {TOP_N_CRIPTOS} Liquidez Global Binance ✅\n\n"
                    f"📊 *Filtro Semanal:*\n"
                    f"• Preço > {nome_ema_sem} (${val_ema_sem:,.4f}) ✅\n"
                    f"• StochRSI Semanal (K): {stoch_k_sem:.1f}\n\n"
                    f"🎯 *Gatilho Diário:*\n"
                    f"• Preço > {nome_ema_dia} (${val_ema_dia:,.4f}) ✅\n"
                    f"• StochRSI Diário: K ({k_atual:.1f}) cruzou acima de D ({d_atual:.1f})"
                )
                enviar_telegram(msg)
                historico[chave_hist] = hoje_str
                salvar_historico(historico)
                print(f"[{hora_atual}] Alerta Cripto enviado: {simbolo}")

        except Exception as e:
            print(f"Erro Cripto {simbolo}: {e}")

def obter_dados_yf(ticker, periodo, intervalo):
    df = yf.download(ticker, period=periodo, interval=intervalo, progress=False, auto_adjust=True)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df.dropna()

def varrer_b3(historico, hoje_str, hora_atual):
    print("Varrendo universo dinâmico de Qualidade na B3...")
    lista_completa = obter_universo_b3_dinamico()
    print(f"Total de ativos aprovados nos fundamentos para checagem técnica: {len(lista_completa)}")

    for ticker, categoria, vol_minimo in lista_completa:
        chave_hist = f"B3_{categoria}_{ticker}"
        if historico.get(chave_hist) == hoje_str:
            continue

        try:
            df_dia = obter_dados_yf(ticker, periodo="2y", intervalo="1d")
            if len(df_dia) < 60:
                continue

            vol_financeiro_medio = (df_dia["Close"] * df_dia["Volume"]).tail(20).mean()
            if vol_financeiro_medio < vol_minimo:
                continue

            tend_dia, nome_ema_dia, val_ema_dia = verificar_tendencia_hibrida(df_dia)
            if not tend_dia:
                continue

            df_dia = calcular_stoch_rsi(df_dia)
            dia_atual = df_dia.iloc[-1]
            dia_ant = df_dia.iloc[-2]

            if str(dia_atual.name.date()) != hoje_str:
                continue

            k_atual, d_atual = dia_atual["stoch_k"], dia_atual["stoch_d"]
            k_ant, d_ant = dia_ant["stoch_k"], dia_ant["stoch_d"]

            cruzou_cima = (k_ant <= d_ant) and (k_atual > d_atual)
            em_sobrevenda = (k_ant < NIVEL_SOBREVENDA) or (k_atual < NIVEL_SOBREVENDA)

            if not (cruzou_cima and em_sobrevenda):
                continue

            df_sem = obter_dados_yf(ticker, periodo="max", intervalo="1wk")
            tend_sem, nome_ema_sem, val_ema_sem = verificar_tendencia_hibrida(df_sem)
            if not tend_sem:
                continue

            df_sem = calcular_stoch_rsi(df_sem)
            stoch_k_sem = df_sem["stoch_k"].iloc[-1]

            nome_limpo = ticker.replace(".SA", "")
            vol_milhoes = vol_financeiro_medio / 1_000_000
            msg = (
                f"🇧🇷 *OPORTUNIDADE B3 [{categoria.upper()}] ({hora_atual})*\n\n"
                f"*Ativo:* {nome_limpo}\n"
                f"*Classe:* {categoria}\n"
                f"*Cotação Atual:* R$ {dia_atual['Close']:,.2f}\n"
                f"*Liquidez Média (20d):* R$ {vol_milhoes:,.1f} milhões/dia ✅\n\n"
                f"📊 *Filtro Semanal:*\n"
                f"• Preço > {nome_ema_sem} (R$ {val_ema_sem:,.2f}) ✅\n"
                f"• StochRSI Semanal (K): {stoch_k_sem:.1f}\n\n"
                f"🎯 *Gatilho Diário:*\n"
                f"• Preço > {nome_ema_dia} (R$ {val_ema_dia:,.2f}) ✅\n"
                f"• StochRSI Diário: K ({k_atual:.1f}) cruzou acima de D ({d_atual:.1f})"
            )
            enviar_telegram(msg)
            historico[chave_hist] = hoje_str
            salvar_historico(historico)
            print(f"[{hora_atual}] Alerta B3 ({categoria}) enviado: {nome_limpo}")

        except Exception as e:
            print(f"Erro B3 {ticker}: {e}")

def gerar_resumo_semanal(historico, hoje_str):
    print("Gerando resumo semanal segmentado (apenas StochRSI Semanal <= 20)...")
    ranking = {
        "Cripto": [],
        "Crescimento": [],
        "Dividendos": [],
        "FII": [],
        "ETF": [],
        "BDR": []
    }

    # 1. Criptomoedas
    for simbolo in obter_top_criptos_binance(TOP_N_CRIPTOS):
        try:
            df_sem = obter_candles_binance(simbolo, "1w", limite=250)
            tend_sem, _, _ = verificar_tendencia_hibrida(df_sem)
            if not tend_sem:
                continue

            df_sem = calcular_stoch_rsi(df_sem)
            k_sem = df_sem["stoch_k"].iloc[-1]
            if k_sem > NIVEL_SOBREVENDA:
                continue

            df_dia = obter_candles_binance(simbolo, "1d", limite=250)
            tend_dia, _, _ = verificar_tendencia_hibrida(df_dia)
            if not tend_dia:
                continue

            df_dia = calcular_stoch_rsi(df_dia)
            k_dia = df_dia["stoch_k"].iloc[-1]
            preco = df_dia["Close"].iloc[-1]
            ranking["Cripto"].append((k_sem, k_dia, simbolo.replace("USDT", ""), f"${preco:,.4f}"))
        except Exception:
            continue

    # 2. Universo B3 Categorizado
    for ticker, categoria, vol_minimo in obter_universo_b3_dinamico():
        if categoria not in ranking:
            continue
        try:
            df_dia = obter_dados_yf(ticker, periodo="2y", intervalo="1d")
            if len(df_dia) < 60:
                continue
            if (df_dia["Close"] * df_dia["Volume"]).tail(20).mean() < vol_minimo:
                continue

            tend_dia, _, _ = verificar_tendencia_hibrida(df_dia)
            if not tend_dia:
                continue

            df_sem = obter_dados_yf(ticker, periodo="max", intervalo="1wk")
            tend_sem, _, _ = verificar_tendencia_hibrida(df_sem)
            if not tend_sem:
                continue

            df_sem = calcular_stoch_rsi(df_sem)
            k_sem = df_sem["stoch_k"].iloc[-1]
            if k_sem > NIVEL_SOBREVENDA:
                continue

            df_dia = calcular_stoch_rsi(df_dia)
            k_dia = df_dia["stoch_k"].iloc[-1]
            preco = df_dia["Close"].iloc[-1]
            ranking[categoria].append((k_sem, k_dia, ticker.replace(".SA", ""), f"R$ {preco:,.2f}"))
        except Exception:
            continue

    def formatar_oportunidades(lista):
        # Ordena pelo menor Stoch Semanal e depois pelo menor Stoch Diário
        lista.sort(key=lambda x: (x[0], x[1]))
        if not lista:
            return "• Nenhuma oportunidade com Stoch Semanal <= 20 no momento."
        return "\n".join(
            [f"• *{ativo}*: {preco} (Sem: {k_sem:.1f} | Dia: {k_dia:.1f})" for k_sem, k_dia, ativo, preco in lista[:5]]
        )

    msg = (
        f"📋 *RADAR SEMANAL - APENAS OPORTUNIDADES DE COMPRA*\n"
        f"_Filtro ativo: Tendência Semanal + Diária de alta e StochRSI Semanal <= 20:_\n\n"
        f"🚀 *AÇÕES DE CRESCIMENTO:*\n{formatar_oportunidades(ranking['Crescimento'])}\n\n"
        f"💰 *PAGADORAS DE DIVIDENDOS:*\n{formatar_oportunidades(ranking['Dividendos'])}\n\n"
        f"🏢 *FUNDOS IMOBILIÁRIOS (FIIs):*\n{formatar_oportunidades(ranking['FII'])}\n\n"
        f"📦 *ETFs (RENDA FIXA / ÍNDICES):*\n{formatar_oportunidades(ranking['ETF'])}\n\n"
        f"🌎 *BDRs (EMPRESAS GLOBAIS):*\n{formatar_oportunidades(ranking['BDR'])}\n\n"
        f"🪙 *CRIPTOMOEDAS (TOP 35 LIQUIDEZ):*\n{formatar_oportunidades(ranking['Cripto'])}"
    )
    enviar_telegram(msg)
    historico["RESUMO_SEMANAL"] = hoje_str
    salvar_historico(historico)

def atualizar_painel_consulta(hora_atual):
    print("Gerando painel segmentado por classe (apenas StochRSI Semanal <= 20)...")
    registros = []

    # 1. Coleta dados das Top Criptos
    for simbolo in obter_top_criptos_binance(TOP_N_CRIPTOS):
        try:
            df_sem = obter_candles_binance(simbolo, "1w", limite=250)
            tend_sem, nome_ema_sem, _ = verificar_tendencia_hibrida(df_sem)
            if not tend_sem:
                continue

            df_sem = calcular_stoch_rsi(df_sem)
            k_sem = round(df_sem["stoch_k"].iloc[-1], 1)

            # Exclui ativos com StochRSI Semanal acima de 20
            if k_sem > NIVEL_SOBREVENDA:
                continue

            df_dia = obter_candles_binance(simbolo, "1d", limite=250)
            tend_dia, nome_ema_dia, _ = verificar_tendencia_hibrida(df_dia)
            if not tend_dia:
                continue

            df_dia = calcular_stoch_rsi(df_dia)
            k_dia = round(df_dia["stoch_k"].iloc[-1], 1)
            d_dia = round(df_dia["stoch_d"].iloc[-1], 1)
            preco = round(df_dia["Close"].iloc[-1], 4)

            status = "🟢 GATILHO IMEDIATO" if (k_dia <= NIVEL_SOBREVENDA and k_dia > d_dia) else "🟡 ZONA DE COMPRA"

            registros.append({
                "Classe": "Cripto",
                "Ativo": simbolo.replace("USDT", ""),
                "Preco": f"${preco:,.4f}",
                "EMA_Semanal": nome_ema_sem,
                "Stoch_Semanal_K": k_sem,
                "EMA_Diaria": nome_ema_dia,
                "Stoch_Diario_K": k_dia,
                "Stoch_Diario_D": d_dia,
                "Status": status
            })
        except Exception:
            continue

    # 2. Coleta dados do Universo B3 Dinâmico
    for ticker, categoria, vol_minimo in obter_universo_b3_dinamico():
        try:
            df_dia = obter_dados_yf(ticker, periodo="2y", intervalo="1d")
            if len(df_dia) < 60:
                continue
            if (df_dia["Close"] * df_dia["Volume"]).tail(20).mean() < vol_minimo:
                continue

            tend_dia, nome_ema_dia, _ = verificar_tendencia_hibrida(df_dia)
            if not tend_dia:
                continue

            df_sem = obter_dados_yf(ticker, periodo="max", intervalo="1wk")
            tend_sem, nome_ema_sem, _ = verificar_tendencia_hibrida(df_sem)
            if not tend_sem:
                continue

            df_sem = calcular_stoch_rsi(df_sem)
            k_sem = round(df_sem["stoch_k"].iloc[-1], 1)

            # Exclui ativos com StochRSI Semanal acima de 20
            if k_sem > NIVEL_SOBREVENDA:
                continue

            df_dia = calcular_stoch_rsi(df_dia)
            k_dia = round(df_dia["stoch_k"].iloc[-1], 1)
            d_dia = round(df_dia["stoch_d"].iloc[-1], 1)
            preco = round(df_dia["Close"].iloc[-1], 2)

            status = "🟢 GATILHO IMEDIATO" if (k_dia <= NIVEL_SOBREVENDA and k_dia > d_dia) else "🟡 ZONA DE COMPRA"

            registros.append({
                "Classe": categoria,
                "Ativo": ticker.replace(".SA", ""),
                "Preco": f"R$ {preco:,.2f}",
                "EMA_Semanal": nome_ema_sem,
                "Stoch_Semanal_K": k_sem,
                "EMA_Diaria": nome_ema_dia,
                "Stoch_Diario_K": k_dia,
                "Stoch_Diario_D": d_dia,
                "Status": status
            })
        except Exception:
            continue

    # Salva CSV consolidado (mesmo se vazio, mantém cabeçalho limpo)
    colunas = ["Classe", "Ativo", "Preco", "EMA_Semanal", "Stoch_Semanal_K", "EMA_Diaria", "Stoch_Diario_K", "Stoch_Diario_D", "Status"]
    df_painel = pd.DataFrame(registros, columns=colunas)
    if not df_painel.empty:
        df_painel = df_painel.sort_values(by=["Classe", "Stoch_Semanal_K", "Stoch_Diario_K"])
    df_painel.to_csv("painel_mercado.csv", index=False)

    # Monta o arquivo Markdown com 1 tabela separada por classe
    secoes = [
        ("🚀 Ações de Crescimento", "Crescimento"),
        ("💰 Ações Pagadoras de Dividendos", "Dividendos"),
        ("🏢 Fundos Imobiliários (FIIs)", "FII"),
        ("📦 ETFs (Renda Fixa e Índices)", "ETF"),
        ("🌎 BDRs (Empresas Globais)", "BDR"),
        ("🪙 Criptomoedas (Top 35 Liquidez)", "Cripto"),
    ]

    blocos_md = [
        f"# 🎯 Painel de Oportunidades de Compra (Cripto & B3)",
        f"**Última atualização:** {hora_atual} (Horário de Brasília)\n",
        f"**Critérios ativos:** Preço acima da EMA Semanal e Diária + **StochRSI Semanal (K) <= 20**.\n",
        f"* **🟢 GATILHO IMEDIATO:** Semanal <= 20 e Diário cruzando para cima na sobrevenda (<= 20)\n",
        f"* **🟡 ZONA DE COMPRA:** Semanal já descontado (<= 20), aguardando cruzamento no Diário\n"
    ]

    for titulo, chave_classe in secoes:
        blocos_md.append(f"\n---\n## {titulo}\n")
        df_classe = df_painel[df_painel["Classe"] == chave_classe].drop(columns=["Classe"])
        if df_classe.empty:
            blocos_md.append("_Nenhuma oportunidade com StochRSI Semanal <= 20 nesta classe no momento._\n")
        else:
            blocos_md.append(df_classe.to_markdown(index=False) + "\n")

    with open("painel_mercado.md", "w", encoding="utf-8") as f:
        f.write("\n".join(blocos_md))

    
def main():
    agora_br = datetime.now(ZoneInfo("America/Sao_Paulo"))
    hoje_str = agora_br.strftime("%Y-%m-%d")
    hora_atual = agora_br.strftime("%H:%M")

    historico = carregar_historico()

    if not os.path.exists(ARQUIVO_HISTORICO):
        enviar_telegram("🤖 *Radar Cripto & B3 conectado com sucesso!* Você receberá alertas automáticos aqui sempre que surgirem oportunidades.")

    historico = {k: v for k, v in historico.items() if v == hoje_str}
    salvar_historico(historico)

    varrer_criptos(historico, hoje_str, hora_atual)

    if agora_br.weekday() < 5 and (10 <= agora_br.hour <= 18):
        varrer_b3(historico, hoje_str, hora_atual)
    else:
        print(f"[{hora_atual}] B3 fechada. Apenas criptomoedas foram verificadas.")

    # Resumo Semanal: todo domingo (6) às 20h (execução de 20:15)
    if agora_br.weekday() == 6 and agora_br.hour == 20 and historico.get("RESUMO_SEMANAL") != hoje_str:
        gerar_resumo_semanal(historico, hoje_str)

    # Atualiza a tabela de consulta no GitHub a cada execução
    atualizar_painel_consulta(f"{hoje_str} {hora_atual}")
    
if __name__ == "__main__":
    main()
