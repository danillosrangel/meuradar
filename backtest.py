import math

import pandas as pd


HORIZONTES = (20, 60, 120)


def simular_acumulacao(
    dados, confirmacoes, parametros, cambio=None, cambio_fechamento=None
):
    if not isinstance(parametros, dict):
        raise ValueError("Os parâmetros da simulação de acumulação são inválidos.")
    capital = parametros.get("capital_inicial_brl")
    aporte_mensal = parametros.get("aporte_mensal_brl")
    moeda_cotacao = parametros.get("moeda_cotacao", "BRL")
    incremento_unidades = parametros.get("incremento_unidades", 1.0)
    if (
        isinstance(capital, bool) or not isinstance(capital, (int, float))
        or not math.isfinite(capital) or capital <= 0
        or isinstance(aporte_mensal, bool) or not isinstance(aporte_mensal, (int, float))
        or not math.isfinite(aporte_mensal) or aporte_mensal < 0
        or isinstance(incremento_unidades, bool)
        or not isinstance(incremento_unidades, (int, float))
        or not math.isfinite(incremento_unidades) or incremento_unidades <= 0
        or not isinstance(moeda_cotacao, str)
        or moeda_cotacao not in {"BRL", "USD", "USDT"}
    ):
        raise ValueError("Parâmetros inválidos para a simulação de acumulação.")
    if dados.empty:
        raise ValueError("Não há candles para simular acumulação.")
    if cambio is None:
        cambio = pd.Series(1.0, index=dados.index)
    if not isinstance(cambio, pd.Series) or not cambio.index.equals(dados.index):
        raise ValueError("A série cambial deve estar alinhada ao histórico do ativo.")
    cambio = pd.to_numeric(cambio, errors="coerce")
    if cambio.isna().any() or not cambio.map(
        lambda valor: math.isfinite(float(valor)) and valor > 0
    ).all():
        raise ValueError("A série cambial contém cotações inválidas.")
    if cambio_fechamento is None:
        cambio_fechamento = cambio
    if (
        not isinstance(cambio_fechamento, pd.Series)
        or not cambio_fechamento.index.equals(dados.index)
    ):
        raise ValueError("A série cambial de fechamento deve estar alinhada ao histórico.")
    cambio_fechamento = pd.to_numeric(cambio_fechamento, errors="coerce")
    if cambio_fechamento.isna().any() or not cambio_fechamento.map(
        lambda valor: math.isfinite(float(valor)) and valor > 0
    ).all():
        raise ValueError("A série cambial de fechamento contém cotações inválidas.")

    dias_compra = {
        indice + 1 for indice in confirmacoes
        if isinstance(indice, int) and not isinstance(indice, bool)
        and 0 <= indice < len(dados) - 1
    }
    caixa = float(capital)
    total_aportado = float(capital)
    unidades = 0.0
    total_investido = 0.0
    compras = []
    mes_anterior = None
    meses_com_aporte = 0
    for indice, data in enumerate(dados.index):
        mes_atual = data.year * 12 + data.month
        if mes_anterior is not None and aporte_mensal:
            meses_pulados = mes_atual - mes_anterior
            caixa += float(aporte_mensal) * meses_pulados
            total_aportado += float(aporte_mensal) * meses_pulados
            meses_com_aporte += meses_pulados
        mes_anterior = mes_atual
        if indice not in dias_compra or caixa <= 0:
            continue
        taxa = float(cambio.iloc[indice])
        preco = float(dados["Open"].iloc[indice])
        unidades_brutas = caixa / (taxa * preco)
        unidades_compradas = (
            math.floor(unidades_brutas / incremento_unidades) * incremento_unidades
        )
        if unidades_compradas <= 0:
            continue
        valor_brl = unidades_compradas * taxa * preco
        unidades += unidades_compradas
        total_investido += valor_brl
        compras.append({
            "data": data.date().isoformat(),
            "valor_brl": valor_brl,
            "preco_cotacao": preco,
            "cambio_brl": taxa,
            "unidades": unidades_compradas,
        })
        caixa = max(0.0, caixa - valor_brl)

    valor_posicao = (
        unidades * float(dados["Close"].iloc[-1]) * float(cambio_fechamento.iloc[-1])
    )
    patrimonio = valor_posicao + caixa
    return {
        "capital_inicial_brl": float(capital),
        "aporte_mensal_brl": float(aporte_mensal),
        "moeda_cotacao": moeda_cotacao,
        "meses_com_aporte": meses_com_aporte,
        "total_aportado_brl": total_aportado,
        "total_investido_brl": total_investido,
        "caixa_final_brl": caixa,
        "unidades": unidades,
        "valor_posicao_brl": valor_posicao,
        "patrimonio_final_brl": patrimonio,
        "valorizacao_brl": patrimonio - total_aportado,
        "valorizacao_percentual": (patrimonio / total_aportado - 1) * 100,
        "compras": len(compras),
        "ultimas_compras": compras[-5:],
    }


def executar_backtest(
    historico, perfis, avaliar_dia, saidas=None, acumulacao=None, cambio=None,
    cambio_fechamento=None,
):
    """Reproduz sinais no fechamento e executa ordens na abertura seguinte."""
    perfis = [perfil for perfil in perfis if perfil["ativa"]]
    saidas = saidas or {}
    dados = historico.copy()
    if not dados.index.is_monotonic_increasing or dados.index.has_duplicates:
        raise ValueError("O histórico do backtest precisa ter datas únicas e ordenadas.")
    for coluna in ("Open", "Close"):
        if coluna not in dados:
            raise ValueError(f"O histórico não contém preços de {coluna}.")
        dados[coluna] = pd.to_numeric(dados[coluna], errors="coerce")
        if dados[coluna].isna().any() or not dados[coluna].map(
            lambda valor: math.isfinite(valor) and valor > 0
        ).all():
            raise ValueError(f"O histórico contém preços de {coluna} inválidos.")

    estados = {
        perfil["id"]: {
            "perfil": perfil, "anterior": False, "sinais": [],
            "confirmacoes": [], "avaliaveis": 0,
            "posicao": None, "ordem": None, "operacoes": [],
        }
        for perfil in perfis
    }
    for indice in range(len(dados)):
        linha = dados.iloc[indice]
        data = dados.index[indice].date().isoformat()
        for estado in estados.values():
            if estado["ordem"] == "comprar":
                estado["posicao"] = {"data_entrada": data, "preco_entrada": float(linha["Open"])}
            elif estado["ordem"] == "vender":
                posicao = estado["posicao"]
                estado["operacoes"].append({
                    **posicao, "data_saida": data, "preco_saida": float(linha["Open"]),
                    "retorno": (float(linha["Open"]) / posicao["preco_entrada"] - 1) * 100,
                })
                estado["posicao"] = None
            estado["ordem"] = None

        resultados = avaliar_dia(dados.iloc[:indice + 1])
        por_id = {resultado["id"]: resultado for resultado in resultados}
        for identificador, estado in estados.items():
            resultado = por_id[identificador]
            etapas = [etapa["resultado"]["atendida"] for etapa in resultado["etapas"]]
            if all(valor is not None for valor in etapas):
                estado["avaliaveis"] += 1
            compra = resultado["compra"]
            if compra:
                estado["confirmacoes"].append(indice)
            novo_sinal = compra and not estado["anterior"]
            if novo_sinal:
                estado["sinais"].append(indice)
            if estado["posicao"] is not None:
                saida = por_id[saidas[identificador]]
                if saida["compra"]:
                    estado["ordem"] = "vender"
            elif novo_sinal and identificador in saidas:
                estado["ordem"] = "comprar"
            estado["anterior"] = compra

    resultados = []
    for estado in estados.values():
        horizontes = {}
        for horizonte in HORIZONTES:
            retornos = [
                (float(dados["Close"].iloc[i + horizonte]) / float(dados["Open"].iloc[i + 1]) - 1) * 100
                for i in estado["sinais"]
                if i + horizonte < len(dados)
            ]
            horizontes[str(horizonte)] = {
                "amostra": len(retornos),
                "retorno_medio": sum(retornos) / len(retornos) if retornos else None,
                "positivos": sum(valor > 0 for valor in retornos),
            }
        operacoes = estado["operacoes"]
        posicao = estado["posicao"]
        if posicao:
            posicao = {
                **posicao,
                "retorno_aberto": (float(dados["Close"].iloc[-1]) / posicao["preco_entrada"] - 1) * 100,
            }
        resultado = {
            "id": estado["perfil"]["id"], "revisao": estado["perfil"]["revisao"],
            "nome": estado["perfil"]["nome"], "dias_avaliaveis": estado["avaliaveis"],
            "sinais": len(estado["sinais"]), "horizontes": horizontes,
            "operacoes": {
                "fechadas": len(operacoes),
                "positivas": sum(item["retorno"] > 0 for item in operacoes),
                "retorno_medio": sum(item["retorno"] for item in operacoes) / len(operacoes) if operacoes else None,
                "ultimas": operacoes[-5:], "posicao_aberta": posicao,
                "ordem_pendente": estado["ordem"],
                "saida_disponivel": estado["perfil"]["id"] in saidas,
            },
        }
        if acumulacao is not None:
            resultado["acumulacao"] = simular_acumulacao(
                dados, estado["confirmacoes"], acumulacao, cambio, cambio_fechamento
            )
        resultados.append(resultado)
    return {
        "versao": 2 if acumulacao is not None else 1,
        "inicio": dados.index[0].date().isoformat() if len(dados) else None,
        "fim": dados.index[-1].date().isoformat() if len(dados) else None,
        "periodos": len(dados),
        "resultados": resultados,
    }
