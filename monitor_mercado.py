import os
import json
import hashlib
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
    df = df.set_index("close_time")
    return df


def obter_dados_yf(ticker, periodo, intervalo):
    df = yf.download(ticker, period=periodo, interval=intervalo, progress=False, auto_adjust=True)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df.dropna()

def coletar_e_alertar_criptos(historico, hoje_str, hora_atual):
    print("Coletando e analisando Top Criptomoedas (Passada Única)...")
    registros_painel = []

    for simbolo in obter_top_criptos_binance(TOP_N_CRIPTOS):
        try:
            df_sem = obter_candles_binance(simbolo, "1w", limite=250)
            tend_sem, nome_ema_sem, val_ema_sem = verificar_tendencia_hibrida(df_sem)
            if not tend_sem:
                continue

            df_sem = calcular_stoch_rsi(df_sem)
            k_sem = round(df_sem["stoch_k"].iloc[-1], 1)

            df_dia = obter_candles_binance(simbolo, "1d", limite=250)
            tend_dia, nome_ema_dia, val_ema_dia = verificar_tendencia_hibrida(df_dia)
            if not tend_dia:
                continue

            df_dia = calcular_stoch_rsi(df_dia)
            dia_atual = df_dia.iloc[-1]
            dia_ant = df_dia.iloc[-2]

            k_atual, d_atual = dia_atual["stoch_k"], dia_atual["stoch_d"]
            k_ant, d_ant = dia_ant["stoch_k"], dia_ant["stoch_d"]
            preco = float(dia_atual["Close"])

            # 1. Dispara alerta imediato se cruzou para cima na sobrevenda
            chave_hist = f"CRYPTO_{simbolo}"
            cruzou_cima = (k_ant <= d_ant) and (k_atual > d_atual)
            em_sobrevenda = (k_ant < NIVEL_SOBREVENDA) or (k_atual < NIVEL_SOBREVENDA)

            if cruzou_cima and em_sobrevenda and historico.get(chave_hist) != hoje_str:
                moeda = simbolo.replace("USDT", "")
                msg = (
                    f"🪙 *OPORTUNIDADE CRIPTO ({moeda}/USDT - {hora_atual})*\n\n"
                    f"*Cotação Atual:* ${preco:,.4f}\n"
                    f"*Qualidade:* Top {TOP_N_CRIPTOS} Liquidez Global Binance ✅\n\n"
                    f"📊 *Filtro Semanal:*\n"
                    f"• Preço > {nome_ema_sem} (${val_ema_sem:,.4f}) ✅\n"
                    f"• StochRSI Semanal (K): {k_sem:.1f}\n\n"
                    f"🎯 *Gatilho Diário:*\n"
                    f"• Preço > {nome_ema_dia} (${val_ema_dia:,.4f}) ✅\n"
                    f"• StochRSI Diário: K ({k_atual:.1f}) cruzou acima de D ({d_atual:.1f})"
                )
                enviar_telegram(msg)
                historico[chave_hist] = hoje_str
                salvar_historico(historico)
                print(f"[{hora_atual}] Alerta Cripto enviado: {simbolo}")

            # 2. Guarda para o painel e resumo semanal apenas se Stoch Semanal <= 20
            if k_sem <= NIVEL_SOBREVENDA:
                k_dia_r = round(k_atual, 1)
                d_dia_r = round(d_atual, 1)
                status = "🟢 GATILHO IMEDIATO" if (k_dia_r <= NIVEL_SOBREVENDA and k_dia_r > d_dia_r) else "🟡 ZONA DE COMPRA"
                registros_painel.append({
                    "Classe": "Cripto",
                    "Ativo": simbolo.replace("USDT", ""),
                    "Preco": f"${preco:,.4f}",
                    "EMA_Semanal": nome_ema_sem,
                    "Stoch_Semanal_K": k_sem,
                    "EMA_Diaria": nome_ema_dia,
                    "Stoch_Diario_K": k_dia_r,
                    "Stoch_Diario_D": d_dia_r,
                    "Status": status
                })
        except Exception as e:
            print(f"Erro Cripto {simbolo}: {e}")

    return registros_painel

def coletar_e_alertar_b3(historico, hoje_str, hora_atual, pregao_aberto):
    # Se a B3 estiver fechada e já houver painel salvo, reaproveita os dados da B3 sem baixar tudo de novo
    if not pregao_aberto and os.path.exists("painel_mercado.csv"):
        try:
            df_antigo = pd.read_csv("painel_mercado.csv")
            df_b3_antigo = df_antigo[df_antigo["Classe"] != "Cripto"]
            print("B3 fechada: reaproveitando dados da B3 do último pregão (economia de tempo).")
            return df_b3_antigo.to_dict("records")
        except Exception:
            pass

    print("Coletando e analisando Universo Dinâmico da B3 (Passada Única)...")
    registros_painel = []
    lista_completa = obter_universo_b3_dinamico()
    print(f"Total de ativos aprovados nos fundamentos: {len(lista_completa)}")

    for ticker, categoria, vol_minimo in lista_completa:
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

            df_sem = obter_dados_yf(ticker, periodo="max", intervalo="1wk")
            tend_sem, nome_ema_sem, val_ema_sem = verificar_tendencia_hibrida(df_sem)
            if not tend_sem:
                continue

            df_sem = calcular_stoch_rsi(df_sem)
            k_sem = round(df_sem["stoch_k"].iloc[-1], 1)

            df_dia = calcular_stoch_rsi(df_dia)
            dia_atual = df_dia.iloc[-1]
            dia_ant = df_dia.iloc[-2]

            k_atual, d_atual = dia_atual["stoch_k"], dia_atual["stoch_d"]
            k_ant, d_ant = dia_ant["stoch_k"], dia_ant["stoch_d"]
            preco = float(dia_atual["Close"])

            # 1. Dispara alerta imediato apenas durante o pregão de hoje
            chave_hist = f"B3_{categoria}_{ticker}"
            cruzou_cima = (k_ant <= d_ant) and (k_atual > d_atual)
            em_sobrevenda = (k_ant < NIVEL_SOBREVENDA) or (k_atual < NIVEL_SOBREVENDA)

            if pregao_aberto and str(dia_atual.name.date()) == hoje_str:
                if cruzou_cima and em_sobrevenda and historico.get(chave_hist) != hoje_str:
                    nome_limpo = ticker.replace(".SA", "")
                    vol_milhoes = vol_financeiro_medio / 1_000_000
                    msg = (
                        f"🇧🇷 *OPORTUNIDADE B3 [{categoria.upper()}] ({hora_atual})*\n\n"
                        f"*Ativo:* {nome_limpo}\n"
                        f"*Classe:* {categoria}\n"
                        f"*Cotação Atual:* R$ {preco:,.2f}\n"
                        f"*Liquidez Média (20d):* R$ {vol_milhoes:,.1f} milhões/dia ✅\n\n"
                        f"📊 *Filtro Semanal:*\n"
                        f"• Preço > {nome_ema_sem} (R$ {val_ema_sem:,.2f}) ✅\n"
                        f"• StochRSI Semanal (K): {k_sem:.1f}\n\n"
                        f"🎯 *Gatilho Diário:*\n"
                        f"• Preço > {nome_ema_dia} (R$ {val_ema_dia:,.2f}) ✅\n"
                        f"• StochRSI Diário: K ({k_atual:.1f}) cruzou acima de D ({d_atual:.1f})"
                    )
                    enviar_telegram(msg)
                    historico[chave_hist] = hoje_str
                    salvar_historico(historico)
                    print(f"[{hora_atual}] Alerta B3 ({categoria}) enviado: {nome_limpo}")

            # 2. Guarda para o painel e resumo semanal apenas se Stoch Semanal <= 20
            if k_sem <= NIVEL_SOBREVENDA:
                k_dia_r = round(k_atual, 1)
                d_dia_r = round(d_atual, 1)
                status = "🟢 GATILHO IMEDIATO" if (k_dia_r <= NIVEL_SOBREVENDA and k_dia_r > d_dia_r) else "🟡 ZONA DE COMPRA"
                registros_painel.append({
                    "Classe": categoria,
                    "Ativo": ticker.replace(".SA", ""),
                    "Preco": f"R$ {preco:,.2f}",
                    "EMA_Semanal": nome_ema_sem,
                    "Stoch_Semanal_K": k_sem,
                    "EMA_Diaria": nome_ema_dia,
                    "Stoch_Diario_K": k_dia_r,
                    "Stoch_Diario_D": d_dia_r,
                    "Status": status
                })
        except Exception as e:
            print(f"Erro B3 {ticker}: {e}")

    return registros_painel

def salvar_painel_e_resumo(registros, historico, hoje_str, hora_atual, enviar_resumo_domingo):
    colunas = ["Classe", "Ativo", "Preco", "EMA_Semanal", "Stoch_Semanal_K", "EMA_Diaria", "Stoch_Diario_K", "Stoch_Diario_D", "Status"]
    df_painel = pd.DataFrame(registros, columns=colunas)
    if not df_painel.empty:
        df_painel = df_painel.sort_values(by=["Classe", "Stoch_Semanal_K", "Stoch_Diario_K"])
    df_painel.to_csv("painel_mercado.csv", index=False)
    sincronizar_mensagem_fixada(df_painel, historico, hoje_str, hora_atual)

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
        f"**Última atualização:** {hoje_str} {hora_atual} (Horário de Brasília)\n",
        f"**Critérios ativos:** Preço acima da EMA Semanal e Diária + **StochRSI Semanal (K) <= 20**.\n",
        f"* **🟢 GATILHO IMEDIATO:** Semanal <= 20 e Diário cruzando para cima na sobrevenda (<= 20)\n",
        f"* **🟡 ZONA DE COMPRA:** Semanal já descontado (<= 20), aguardando cruzamento no Diário\n"
    ]

    resumo_blocos = {}
    for titulo, chave_classe in secoes:
        blocos_md.append(f"\n---\n## {titulo}\n")
        df_classe = df_painel[df_painel["Classe"] == chave_classe].drop(columns=["Classe"])
        if df_classe.empty:
            blocos_md.append("_Nenhuma oportunidade com StochRSI Semanal <= 20 nesta classe no momento._\n")
            resumo_blocos[chave_classe] = "• Nenhuma oportunidade com Stoch Semanal <= 20 no momento."
        else:
            blocos_md.append(df_classe.to_markdown(index=False) + "\n")
            top5 = df_classe.head(5)
            resumo_blocos[chave_classe] = "\n".join(
                [f"• *{row['Ativo']}*: {row['Preco']} (Sem: {row['Stoch_Semanal_K']} | Dia: {row['Stoch_Diario_K']})" for _, row in top5.iterrows()]
            )

    with open("painel_mercado.md", "w", encoding="utf-8") as f:
        f.write("\n".join(blocos_md))
    if enviar_resumo_domingo:
        msg = (
            f"📋 *RADAR SEMANAL - APENAS OPORTUNIDADES DE COMPRA*\n"
            f"_Filtro ativo: Tendência Semanal + Diária de alta e StochRSI Semanal <= 20:_\n\n"
            f"🚀 *AÇÕES DE CRESCIMENTO:*\n{resumo_blocos['Crescimento']}\n\n"
            f"💰 *PAGADORAS DE DIVIDENDOS:*\n{resumo_blocos['Dividendos']}\n\n"
            f"🏢 *FUNDOS IMOBILIÁRIOS (FIIs):*\n{resumo_blocos['FII']}\n\n"
            f"📦 *ETFs (RENDA FIXA / ÍNDICES):*\n{resumo_blocos['ETF']}\n\n"
            f"🌎 *BDRs (EMPRESAS GLOBAIS):*\n{resumo_blocos['BDR']}\n\n"
            f"🪙 *CRIPTOMOEDAS (TOP 35 LIQUIDEZ):*\n{resumo_blocos['Cripto']}"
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
    gatilhos = len(df_export[df_export["Status"].str.contains("DUPLO|PULLBACK|GATILHO", na=False)])
    radar = total - gatilhos

    # Link logo na primeira linha para aparecer direto na barra fixada do Telegram
    texto_fixado = (
        f"📊 [ABRIR TABELA COMPLETA EM TEMPO REAL]({link_painel})\n"
        f"🕒 *Atualizado:* {hoje_str} às {hora_atual}\n\n"
        f"🔥 *Gatilhos de Compra Ativos:* {gatilhos}\n"
        f"🟡 *Ativos no Radar:* {radar}\n"
        f"📋 *Total no Painel:* {total}"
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


def main():
    agora_br = datetime.now(ZoneInfo("America/Sao_Paulo"))
    hoje_str = agora_br.strftime("%Y-%m-%d")
    hora_atual = agora_br.strftime("%H:%M")

    historico = carregar_historico()

    if not os.path.exists(ARQUIVO_HISTORICO):
        enviar_telegram("🤖 *Radar Cripto & B3 conectado com sucesso!* Você receberá alertas automáticos aqui sempre que surgirem oportunidades.")
    
    chaves_permanentes = {"PAINEL_MSG_ID", "PAINEL_HASH"}
    historico = {k: v for k, v in historico.items() if v == hoje_str or k in chaves_permanentes}
    salvar_historico(historico)

    pregao_aberto = (agora_br.weekday() < 5) and (10 <= agora_br.hour <= 18)
    enviar_resumo_domingo = (agora_br.weekday() == 6) and (agora_br.hour == 20) and (historico.get("RESUMO_SEMANAL") != hoje_str)

    dados_cripto = coletar_e_alertar_criptos(historico, hoje_str, hora_atual)
    dados_b3 = coletar_e_alertar_b3(historico, hoje_str, hora_atual, pregao_aberto)

    salvar_painel_e_resumo(dados_cripto + dados_b3, historico, hoje_str, hora_atual, enviar_resumo_domingo)

if __name__ == "__main__":
    main()
