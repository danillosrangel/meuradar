import math

import pandas as pd


HORIZONTES = (20, 60, 120)


def executar_backtest(historico, perfis, avaliar_dia, saidas=None):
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
            "perfil": perfil, "anterior": False, "sinais": [], "avaliaveis": 0,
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
        resultados.append({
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
        })
    return {
        "versao": 1,
        "inicio": dados.index[0].date().isoformat() if len(dados) else None,
        "fim": dados.index[-1].date().isoformat() if len(dados) else None,
        "periodos": len(dados),
        "resultados": resultados,
    }
