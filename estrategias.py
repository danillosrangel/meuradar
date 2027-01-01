import math
import re
from numbers import Real

import pandas as pd
from ta.momentum import RSIIndicator, StochRSIIndicator


TIPOS = {
    "RSI": {"gt", "gte", "lt", "lte", "between", "sobe", "cai"},
    "SRSI_K": {
        "gt", "gte", "lt", "lte", "between", "cruza_acima", "cruza_abaixo",
        "cruza_acima_de_baixo", "acima_d", "abaixo_d",
    },
    "SRSI_D": {"gt", "gte", "lt", "lte", "between"},
    "DIVERGENCIA_RSI": {"alta", "baixa"},
}
TEMPOS = {"1d", "1wk", "1mo"}


def encadear_etapas(etapas):
    """Retorna (etapa, bloqueada_por), do tempo gráfico maior para o menor.

    Etapas mistas contam pelo menor tempo que usam; o maior desempata.
    """
    ordem = {"1mo": 3, "1wk": 2, "1d": 1}

    def prioridade(etapa):
        tempos = [ordem.get(folha.get("tempo"), 0)
                  for folha in _folhas(etapa.get("resultado") or etapa["regra"])]
        return -min(tempos, default=0), -max(tempos, default=0)

    cadeia, bloqueada_por = [], None
    for etapa in sorted(etapas, key=prioridade):
        cadeia.append((etapa, bloqueada_por))
        resultado = etapa.get("resultado")
        if resultado and resultado["atendida"] is not True:
            bloqueada_por = bloqueada_por or etapa.get("nome") or "a etapa anterior"
    return cadeia


def _folhas(regra):
    if regra.get("tipo") == "grupo":
        return [folha for item in regra["condicoes"] for folha in _folhas(item)]
    return [regra]


def _fim_semana(rotulo):
    # O candle semanal pode ser rotulado na segunda ou no último dia da semana.
    data = pd.Timestamp(rotulo).tz_localize(None).normalize()
    return data + pd.Timedelta(days=max(0, 4 - data.weekday()))


def validar_estrategias(perfis):
    if not isinstance(perfis, list):
        raise ValueError("Os perfis de estratégia devem formar uma lista.")
    ids = set()

    def validar_regra(regra, profundidade=0):
        if not isinstance(regra, dict) or profundidade > 8:
            raise ValueError("Regra de estratégia inválida ou aninhamento excessivo.")
        if regra.get("tipo") == "grupo":
            itens = regra.get("condicoes")
            if regra.get("modo") not in ("e", "ou") or not isinstance(itens, list) or not itens:
                raise ValueError("Cada grupo deve ter ao menos uma condição e um operador E/OU.")
            for item in itens:
                validar_regra(item, profundidade + 1)
            return
        tipo = regra.get("tipo")
        operador = regra.get("operador")
        periodo = regra.get("periodo")
        if tipo not in TIPOS or operador not in TIPOS[tipo]:
            raise ValueError("Indicador ou condição de estratégia inválido.")
        if isinstance(periodo, bool) or not isinstance(periodo, int) or not 2 <= periodo <= 1000:
            raise ValueError("O período da estratégia deve estar entre 2 e 1000.")
        if regra.get("tempo") not in TEMPOS or regra.get("candle") not in ("atual", "fechado"):
            raise ValueError("Tempo gráfico ou confirmação do candle inválido.")
        if tipo == "DIVERGENCIA_RSI" and regra["candle"] != "fechado":
            raise ValueError("Divergências exigem candles fechados.")
        campos = ("min", "max") if operador == "between" else (
            ("valor",) if operador in ("gt", "gte", "lt", "lte", "cruza_acima_de_baixo") else ()
        )
        for campo in campos:
            valor = regra.get(campo)
            if isinstance(valor, bool) or not isinstance(valor, Real) or not math.isfinite(valor):
                raise ValueError("Limite numérico inválido na estratégia.")
        if operador == "between" and regra["min"] > regra["max"]:
            raise ValueError("O mínimo não pode exceder o máximo.")

    for perfil in perfis:
        if not isinstance(perfil, dict):
            raise ValueError("Perfil de estratégia inválido.")
        identificador = perfil.get("id")
        if not isinstance(identificador, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", identificador) or identificador in ids:
            raise ValueError("Identificador de estratégia inválido ou duplicado.")
        ids.add(identificador)
        if any(not isinstance(perfil.get(campo), str) or not perfil[campo].strip()
               for campo in ("nome", "descricao", "mensagem", "revisao")):
            raise ValueError("Nome, descrição e mensagem da estratégia são obrigatórios.")
        if not isinstance(perfil.get("ativa"), bool):
            raise ValueError("Estado da estratégia inválido.")
        if perfil.get("confirmacao_gatilho", "horaria") not in ("horaria", "fechamento"):
            raise ValueError("A confirmação do gatilho deve ser horária ou no fechamento diário.")
        etapas = perfil.get("etapas")
        if not isinstance(etapas, list) or not etapas:
            raise ValueError("A estratégia deve ter ao menos uma etapa de gatilho.")
        for etapa in etapas:
            if not isinstance(etapa, dict) or any(
                not isinstance(etapa.get(campo), str) or not etapa[campo].strip()
                for campo in ("nome", "descricao", "exemplo")
            ):
                raise ValueError("Cada etapa deve ter nome, explicação e exemplo.")
            validar_regra(etapa.get("regra"))
            if "validade_semanas" in etapa:
                semanas = etapa["validade_semanas"]
                if type(semanas) is not int or not 2 <= semanas <= 52 or any(
                    folha["tempo"] != "1wk" or folha["candle"] != "fechado"
                    for folha in _folhas(etapa["regra"])
                ):
                    raise ValueError(
                        "A validade deve ter de 2 a 52 semanas e exige regras semanais fechadas."
                    )


def avaliar_estrategias(perfis, obter_serie, detectar_divergencia, suavizacao=(3, 3)):
    series = {}
    calculos = {}

    def obter(chave):
        if chave not in series:
            series[chave] = obter_serie(*chave)
        return series[chave]

    def avaliar_regra(regra, corte=None):
        if regra["tipo"] == "grupo":
            filhos = [avaliar_regra(item, corte) for item in regra["condicoes"]]
            resultados = [item["atendida"] for item in filhos]
            if regra["modo"] == "e":
                atendida = False if False in resultados else None if None in resultados else True
            else:
                atendida = True if True in resultados else None if None in resultados else False
            return {"tipo": "grupo", "modo": regra["modo"], "atendida": atendida, "condicoes": filhos}

        tipo, operador = regra["tipo"], regra["operador"]
        chave = (regra["tempo"], regra["candle"])
        serie = obter(chave)
        if corte is not None:
            serie = serie[pd.DatetimeIndex(serie.index).tz_localize(None).normalize() <= corte]
        periodo = regra["periodo"]
        chave_calculo = (*chave, periodo, corte)
        if chave_calculo not in calculos:
            rsi = RSIIndicator(close=serie, window=periodo).rsi() if not serie.empty else pd.Series(dtype=float)
            if serie.empty:
                k = d = pd.Series(dtype=float)
            else:
                stoch = StochRSIIndicator(close=serie, window=periodo, smooth1=suavizacao[0], smooth2=suavizacao[1])
                k, d = stoch.stochrsi_k() * 100, stoch.stochrsi_d() * 100
            calculos[chave_calculo] = (rsi, k, d)
        rsi, k, d = calculos[chave_calculo]
        dados = {"RSI": rsi, "SRSI_K": k, "SRSI_D": d}
        valor = None
        atendida = None
        if tipo == "DIVERGENCIA_RSI":
            atendida, valor = detectar_divergencia(serie, rsi, regra)
        else:
            valores = dados[tipo]
            if len(valores) and pd.notna(valores.iloc[-1]) and math.isfinite(float(valores.iloc[-1])):
                valor = float(valores.iloc[-1])
                if operador in ("gt", "gte", "lt", "lte", "between"):
                    atendida = {
                        "gt": lambda: valor > regra["valor"],
                        "gte": lambda: valor >= regra["valor"],
                        "lt": lambda: valor < regra["valor"],
                        "lte": lambda: valor <= regra["valor"],
                        "between": lambda: regra["min"] <= valor <= regra["max"],
                    }[operador]()
                elif operador in ("acima_d", "abaixo_d"):
                    # Empate não é cruzamento: vale o lado do último candle em que K e D diferiram.
                    diferencas = (k - d).dropna()
                    diferencas = diferencas[diferencas.abs() > 1e-9]
                    if len(d) and pd.notna(d.iloc[-1]) and len(diferencas):
                        atendida = bool((diferencas.iloc[-1] > 0) == (operador == "acima_d"))
                elif operador in ("sobe", "cai") and len(valores) > 1 and pd.notna(valores.iloc[-2]):
                    anterior = float(valores.iloc[-2])
                    if math.isfinite(anterior):
                        atendida = bool(valor > anterior if operador == "sobe" else valor < anterior)
                elif operador in ("cruza_acima", "cruza_abaixo", "cruza_acima_de_baixo") and len(k) > 1 and len(d) > 1:
                    anterior_k, anterior_d, atual_d = k.iloc[-2], d.iloc[-2], d.iloc[-1]
                    if all(pd.notna(item) and math.isfinite(float(item)) for item in (anterior_k, anterior_d, atual_d)):
                        if operador == "cruza_abaixo":
                            atendida = bool(anterior_k >= anterior_d and valor < atual_d)
                        else:
                            atendida = bool(anterior_k <= anterior_d and valor > atual_d)
                            if operador == "cruza_acima_de_baixo":
                                atendida = atendida and bool(anterior_k < regra["valor"])
        return {**regra, "atendida": atendida, "valor_atual": valor}

    def confirmacao_valida(etapa, anteriores):
        """Procura a etapa semanal atendida nas semanas anteriores ainda válidas."""
        semanal = obter(("1wk", "fechado"))
        for atras in range(1, min(etapa["validade_semanas"], len(semanal))):
            corte = _fim_semana(semanal.index[-1 - atras])
            passado = avaliar_regra(etapa["regra"], corte)
            # O mensal pode fechar no meio da semana em que o cruzamento vale.
            if passado["atendida"] is True and all(
                any(
                    avaliar_regra(anterior["regra"], momento)["atendida"] is True
                    for momento in (corte, corte + pd.Timedelta(days=6))
                )
                for anterior in anteriores
            ):
                return {
                    **passado, "confirmada_em": corte.date().isoformat(),
                    "validade_semanas": etapa["validade_semanas"],
                }
        return None

    resultados = []
    for perfil in perfis:
        if not perfil["ativa"]:
            continue
        etapas = [
            {**{campo: etapa[campo] for campo in ("nome", "descricao", "exemplo")},
             "resultado": avaliar_regra(etapa["regra"])}
            for etapa in perfil["etapas"]
        ]
        cadeia = [etapa for etapa, _ in encadear_etapas(perfil["etapas"])]
        for posicao, etapa in enumerate(cadeia):
            avaliada = etapas[perfil["etapas"].index(etapa)]
            if "validade_semanas" in etapa and avaliada["resultado"]["atendida"] is not True:
                avaliada["resultado"] = (
                    confirmacao_valida(etapa, cadeia[:posicao]) or avaliada["resultado"]
                )
        resultados_etapas = [etapa["resultado"]["atendida"] for etapa in etapas]
        decisao = all(resultado is True for resultado in resultados_etapas)
        resultados.append({"id": perfil["id"], "revisao": perfil["revisao"], "nome": perfil["nome"], "etapas": etapas, "compra": decisao})
    return resultados
