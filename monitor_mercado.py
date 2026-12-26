import os
import json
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

UNIVERSO_ACOES_B3 = [
    "PETR4.SA", "VALE3.SA", "ITUB4.SA", "BBDC4.SA", "BBAS3.SA", "WEGE3.SA",
    "ABEV3.SA", "RENT3.SA", "PRIO3.SA", "SUZB3.SA", "GGBR4.SA", "JBSS3.SA",
    "B3SA3.SA", "ITSA4.SA", "ELET3.SA", "EQTL3.SA", "SBSP3.SA", "RADL3.SA",
    "RDOR3.SA", "VIVT3.SA", "TIMS3.SA", "CPLE6.SA", "CMIG4.SA", "CSAN3.SA",
    "EMBR3.SA", "TOTS3.SA", "UGPA3.SA", "VBBR3.SA", "ENEV3.SA", "RAIL3.SA"
]

UNIVERSO_FIIS_ETFS_B3 = [
    "MXRF11.SA", "HGLG11.SA", "KNCR11.SA", "KNIP11.SA", "XPML11.SA", "VISC11.SA",
    "BTLG11.SA", "XPLG11.SA", "CPTS11.SA", "IRDM11.SA", "KNRI11.SA", "HGRU11.SA",
    "TRXF11.SA", "BCFF11.SA", "BRCO11.SA", "TGAR11.SA", "RECR11.SA", "VILG11.SA",
    "IMAB11.SA", "B5P211.SA", "IRFM11.SA", "IB5M11.SA", "FIXA11.SA", "LFTB11.SA"
]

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
    payload = {"chat_id": CHAT_ID, "text": mensagem, "parse_mode": "Markdown"}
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
    print("Varrendo Ações, FIIs e ETFs da B3...")
    lista_completa = [(t, "Ação", VOL_MIN_ACOES_BRL) for t in UNIVERSO_ACOES_B3] + \
                     [(t, "FII/ETF", VOL_MIN_FIIS_ETFS_BRL) for t in UNIVERSO_FIIS_ETFS_B3]

    for ticker, categoria, vol_minimo in lista_completa:
        chave_hist = f"B3_{ticker}"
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
                f"🇧🇷 *OPORTUNIDADE B3 - {categoria.upper()} ({hora_atual})*\n\n"
                f"*Ativo:* {nome_limpo}\n"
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
            print(f"[{hora_atual}] Alerta B3 enviado: {nome_limpo}")

        except Exception as e:
            print(f"Erro B3 {ticker}: {e}")
def gerar_resumo_semanal(historico, hoje_str):
    print("Gerando resumo semanal de domingo...")
    candidatos_cripto = []
    candidatos_b3 = []

    # 1. Avalia Top Criptos
    for simbolo in obter_top_criptos_binance(TOP_N_CRIPTOS):
        try:
            df_sem = obter_candles_binance(simbolo, "1w", limite=250)
            tend_sem, _, _ = verificar_tendencia_hibrida(df_sem)
            if not tend_sem:
                continue

            df_dia = obter_candles_binance(simbolo, "1d", limite=250)
            tend_dia, _, _ = verificar_tendencia_hibrida(df_dia)
            if not tend_dia:
                continue

            df_dia = calcular_stoch_rsi(df_dia)
            k_atual = df_dia["stoch_k"].iloc[-1]
            preco = df_dia["Close"].iloc[-1]
            candidatos_cripto.append((k_atual, simbolo.replace("USDT", ""), preco))
        except Exception:
            continue

    # 2. Avalia Ativos da B3 (Ações, FIIs e ETFs)
    lista_b3 = [(t, "Ação", VOL_MIN_ACOES_BRL) for t in UNIVERSO_ACOES_B3] + \
               [(t, "FII/ETF", VOL_MIN_FIIS_ETFS_BRL) for t in UNIVERSO_FIIS_ETFS_B3]

    for ticker, categoria, vol_minimo in lista_b3:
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

            df_dia = calcular_stoch_rsi(df_dia)
            k_atual = df_dia["stoch_k"].iloc[-1]
            preco = df_dia["Close"].iloc[-1]
            candidatos_b3.append((k_atual, ticker.replace(".SA", ""), categoria, preco))
        except Exception:
            continue

    # Ordena do menor StochRSI Diário (mais próximo de < 20) para o maior
    candidatos_cripto.sort(key=lambda x: x[0])
    candidatos_b3.sort(key=lambda x: x[0])

    linhas_cripto = "\n".join(
        [f"• *{moeda}*: ${preco:,.4f} (Stoch K: `{k:.1f}`)" for k, moeda, preco in candidatos_cripto[:5]]
    ) or "• Nenhuma em tendência de alta dupla no momento."

    linhas_b3 = "\n".join(
        [f"• *{ativo}* ({cat}): R$ {preco:,.2f} (Stoch K: `{k:.1f}`)" for k, ativo, cat, preco in candidatos_b3[:7]]
    ) or "• Nenhum ativo em tendência de alta dupla no momento."

    msg = (
        f"📋 *RADAR SEMANAL - PREPARAÇÃO PARA A SEMANA*\n"
        f"_Ativos em tendência de alta (Semanal + Diário) mais próximos da zona de compra (StochRSI < 20):_\n\n"
        f"🪙 *TOP 5 CRIPTOMOEDAS NO RADAR:*\n{linhas_cripto}\n\n"
        f"🇧🇷 *TOP 7 B3 (AÇÕES, FIIs E ETFs):*\n{linhas_b3}\n\n"
        f"💡 _Quanto menor o Stoch K, mais perto o ativo está de disparar o gatilho de compra._"
    )
    enviar_telegram(msg)
    historico["RESUMO_SEMANAL"] = hoje_str
    salvar_historico(historico)
    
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

    if agora_br.weekday() < 5 and (10 <= agora_br.hour <= 18):
        varrer_b3(historico, hoje_str, hora_atual)
    else:
        print(f"[{hora_atual}] B3 fechada. Apenas criptomoedas foram verificadas.")

    # Resumo Semanal: todo domingo (6) às 20h (execução de 20:15)
    if agora_br.weekday() == 6 and agora_br.hour == 20 and historico.get("RESUMO_SEMANAL") != hoje_str:
        gerar_resumo_semanal(historico, hoje_str)
        
if __name__ == "__main__":
    main()
