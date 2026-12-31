import copy
import json
import math
from numbers import Real
from pathlib import Path
from statistics import stdev


ARQUIVO_CONFIG = Path(__file__).with_name("agente_config.json")


def carregar_config(caminho=ARQUIVO_CONFIG):
    with open(caminho, encoding="utf-8") as arquivo:
        config = json.load(arquivo)
    if config.get("versao") != 1:
        raise ValueError("Versão de configuração do agente não suportada.")
    if not isinstance(config.get("politica"), dict) or not isinstance(
        config.get("licoes"), list
    ):
        raise ValueError("Configuração do agente inválida.")
    return config


class Agente:
    def __init__(self, configuracao=None):
        self.config = copy.deepcopy(
            carregar_config() if configuracao is None else configuracao
        )
        if self.config.get("versao") != 1:
            raise ValueError("Versão de configuração do agente não suportada.")
        if not isinstance(self.config.get("politica"), dict):
            raise ValueError("Política do agente inválida.")

    @staticmethod
    def _numero(valor):
        if isinstance(valor, bool) or not isinstance(valor, Real):
            return None
        numero = float(valor)
        return numero if math.isfinite(numero) else None

    def _volatilidade(self, precos):
        configuracao = self.config["politica"]["risco_volatilidade"]
        janela = configuracao["janela_dias"]
        historico = configuracao["historico_dias"]
        percentile = configuracao["percentil_alerta"]
        precos_validos = [
            numero
            for numero in (
                self._numero(valor) for valor in ([] if precos is None else precos)
            )
            if numero is not None and numero > 0
        ]
        retornos = [
            precos_validos[indice] / precos_validos[indice - 1] - 1
            for indice in range(1, len(precos_validos))
        ]
        if len(retornos) < janela:
            return {
                "anualizada_percentual": None,
                "percentil_historico": None,
                "elevada": False,
            }

        volatilidades = [
            stdev(retornos[indice - janela + 1 : indice + 1]) * math.sqrt(252)
            for indice in range(janela - 1, len(retornos))
        ]
        atual = volatilidades[-1]
        amostra = volatilidades[-(historico + 1) : -1]
        limite = None
        if amostra:
            ordenada = sorted(amostra)
            posicao = max(0, math.ceil(percentile * len(ordenada)) - 1)
            limite = ordenada[posicao]
        return {
            "anualizada_percentual": round(atual * 100, 2),
            "percentil_historico": round(limite * 100, 2) if limite is not None else None,
            "elevada": limite is not None and atual > limite,
        }

    def analisar(self, fonte, indicadores, precos_diarios=None):
        if not isinstance(fonte, str) or not fonte.strip():
            raise ValueError("A fonte do ativo é obrigatória para a análise do agente.")
        if not isinstance(indicadores, dict):
            raise TypeError("Os indicadores do ativo devem ser informados em um dicionário.")

        ids_indicadores = (
            "Cresc_Receita", "Margem", "ROE", "PL", "PVP", "DY", "Div_PL"
        )
        valores = {
            identificador: self._numero(indicadores.get(identificador))
            for identificador in ids_indicadores
        }
        bloqueios = []
        alertas = []
        politica = self.config["politica"]
        fontes_com_filtro = politica["fontes_com_filtro_fundamental"]
        receita = valores["Cresc_Receita"]
        rentabilidade = {
            nome: valores[nome] for nome in ("Margem", "ROE")
        }
        receita_em_queda = (
            fonte in fontes_com_filtro
            and receita is not None
            and receita < politica["receita_em_queda_abaixo_de"]
        )
        rentabilidade_fraca = [
            nome
            for nome, valor in rentabilidade.items()
            if valor is not None
            and valor <= politica["rentabilidade_nao_positiva_ate"]
        ]
        if receita_em_queda and rentabilidade_fraca:
            bloqueios.append(
                "Receita em queda combinada com rentabilidade não positiva "
                f"({', '.join(rentabilidade_fraca)})."
            )
        elif (
            fonte in fontes_com_filtro
            and receita_em_queda
            and not any(valor is not None for valor in rentabilidade.values())
        ):
            alertas.append(
                "Receita em queda, mas ROE e margem estão indisponíveis; "
                "a condição não permite bloqueio automático."
            )

        if (
            fonte in politica["fontes_com_valoracao"]
            and valores["PL"] is None
            and valores["PVP"] is None
        ):
            alertas.append("P/L e P/VP indisponíveis; valuation requer revisão manual.")
        fundamentos_ausentes = [
            nome
            for nome in ("Cresc_Receita", "Margem", "ROE")
            if valores[nome] is None
        ]
        if fonte in fontes_com_filtro and fundamentos_ausentes:
            alertas.append(
                "Indicadores fundamentais ausentes "
                f"({', '.join(fundamentos_ausentes)}); dados ausentes não bloqueiam alertas."
            )

        volatilidade = self._volatilidade(precos_diarios)
        if volatilidade["elevada"]:
            alertas.append(
                "Volatilidade de 20 pregões acima do percentil histórico definido; "
                "risco adicional para revisão manual."
            )
        decisao = "bloqueado" if bloqueios else "revisao_manual"
        resumo = (
            "Ativo bloqueado pelo filtro quantitativo; sinais técnicos não devem gerar alertas."
            if bloqueios
            else "Sem bloqueio quantitativo; valide fatores qualitativos e o perfil de risco manualmente."
        )
        revisao_manual = [
            licao["id"]
            for licao in self.config["licoes"]
            if licao.get("revisao_manual") is True
        ]
        return {
            "versao": self.config["versao"],
            "decisao": decisao,
            "permitir": not bloqueios,
            "resumo": resumo,
            "bloqueios": bloqueios,
            "alertas": alertas,
            "revisao_manual": revisao_manual,
            "indicadores": valores,
            "volatilidade": volatilidade,
        }

    def gerenciar_estrategias(
        self, resultados, fonte, indicadores, precos_diarios=None
    ):
        if not isinstance(resultados, list):
            raise TypeError("Os resultados de estratégia devem ser informados em uma lista.")
        analise = self.analisar(fonte, indicadores, precos_diarios)
        for resultado in resultados:
            if not isinstance(resultado, dict):
                raise TypeError("Cada resultado de estratégia deve ser um dicionário.")
            sinal_tecnico = resultado.get("compra") is True
            resultado.pop("sinal_tecnico", None)
            resultado.pop("bloqueio_agente", None)
            resultado["agente"] = {
                "decisao": analise["decisao"],
                "permitir": analise["permitir"],
            }
            if sinal_tecnico and not analise["permitir"]:
                resultado["compra"] = False
                resultado["sinal_tecnico"] = True
                resultado["bloqueio_agente"] = analise["bloqueios"]
        return analise
