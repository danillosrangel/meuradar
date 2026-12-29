import copy
import os
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd

from backtest import executar_backtest
import estrategias

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("CHAT_ID", "0")
import monitor_mercado as monitor


class BacktestTests(unittest.TestCase):
    def setUp(self):
        self.perfil = {
            "id": "teste", "revisao": "1", "nome": "Teste", "ativa": True,
            "etapas": [{}, {}, {}],
        }
        self.dados = pd.DataFrame({
            "Open": [100.0 + i for i in range(130)],
            "Close": [100.5 + i for i in range(130)],
        }, index=pd.date_range("2020-01-01", periods=130))

    def test_sinais_retornos_e_venda_sem_antecipar_informacoes(self):
        visitados = []

        def avaliar(diario):
            i = len(diario) - 1
            visitados.append(diario.index[-1])
            etapas = [True, True, i in (2, 125)]
            if i == 4:
                etapas = [False, None, False]
            return [{
                "id": "teste", "compra": all(item is True for item in etapas),
                "etapas": [{"resultado": {"atendida": item}} for item in etapas],
            }, {"id": "__saida_teste", "compra": i == 5}]

        resultado = executar_backtest(
            self.dados, [self.perfil], avaliar, {"teste": "__saida_teste"}
        )["resultados"][0]
        self.assertEqual(visitados, list(self.dados.index))
        self.assertEqual(resultado["sinais"], 2)
        self.assertEqual(resultado["dias_avaliaveis"], 129)
        for periodo in (20, 60, 120):
            item = resultado["horizontes"][str(periodo)]
            self.assertEqual(item["amostra"], 1)
            self.assertAlmostEqual(item["retorno_medio"], ((102.5 + periodo) / 103 - 1) * 100)
        operacoes = resultado["operacoes"]
        self.assertEqual(operacoes["fechadas"], 1)
        self.assertEqual(operacoes["ultimas"][0]["data_entrada"], "2020-01-04")
        self.assertEqual(operacoes["ultimas"][0]["data_saida"], "2020-01-07")
        self.assertAlmostEqual(operacoes["retorno_medio"], (106 / 103 - 1) * 100)
        self.assertEqual(operacoes["posicao_aberta"]["data_entrada"], "2020-05-06")

    def test_preco_invalido_nao_gera_resultado(self):
        dados = self.dados.copy()
        dados.iloc[1, 0] = float("nan")
        with self.assertRaises(ValueError):
            executar_backtest(dados, [self.perfil], lambda _: [])

    def test_sem_regra_de_saida_nao_inventa_operacoes(self):
        perfil = {**self.perfil, "etapas": [{}]}

        def avaliar(diario):
            compra = len(diario) == 1
            return [{
                "id": "teste", "compra": compra,
                "etapas": [{"resultado": {"atendida": compra}}],
            }]

        resultado = executar_backtest(self.dados.iloc[:3], [perfil], avaliar)["resultados"][0]
        self.assertFalse(resultado["operacoes"]["saida_disponivel"])
        self.assertEqual(resultado["operacoes"]["fechadas"], 0)
        self.assertIsNone(resultado["operacoes"]["posicao_aberta"])

    def test_saida_da_estrategia_atual_usa_os_indicadores_da_compra(self):
        perfil = copy.deepcopy(monitor.CFG_CONFIG["estrategias"][0])
        saida = monitor.perfil_saida_backtest(perfil)
        condicoes = saida["etapas"][0]["regra"]["condicoes"]
        self.assertEqual([(item["tipo"], item["operador"], item["tempo"]) for item in condicoes],
                         [("SRSI_K", "cruza_abaixo", "1d"), ("RSI", "cai", "1d")])
        self.assertTrue(all(item["periodo"] == 14 for item in condicoes))
        perfil["etapas"][-1]["regra"]["condicoes"][0]["periodo"] = 20
        self.assertEqual(monitor.perfil_saida_backtest(perfil)["etapas"][0]["regra"]["condicoes"][0]["periodo"], 20)
        perfil["id"] = "outra"
        self.assertIsNone(monitor.perfil_saida_backtest(perfil))

    def test_saida_exige_cruzamento_de_baixa_e_rsi_em_queda(self):
        saida = monitor.perfil_saida_backtest(monitor.CFG_CONFIG["estrategias"][0])

        def testar(rsi_atual, k_atual):
            with (
                patch.object(estrategias, "RSIIndicator") as rsi,
                patch.object(estrategias, "StochRSIIndicator") as stoch,
            ):
                rsi.return_value.rsi.return_value = pd.Series([50.0, rsi_atual])
                stoch.return_value.stochrsi_k.return_value = pd.Series([0.3, k_atual])
                stoch.return_value.stochrsi_d.return_value = pd.Series([0.25, 0.25])
                return estrategias.avaliar_estrategias(
                    [saida], lambda *_: pd.Series(range(100), dtype=float), None
                )[0]["compra"]

        self.assertTrue(testar(49, 0.2))
        self.assertFalse(testar(51, 0.2))
        self.assertFalse(testar(49, 0.3))

    def test_candle_diario_da_binance_esta_fechado_no_backtest(self):
        config = copy.deepcopy(monitor.CFG_CONFIG)
        datas = pd.date_range("2020-01-01", periods=3) + pd.Timedelta(hours=23, minutes=59, seconds=59, milliseconds=999)
        dados = pd.DataFrame({"Open": [1.0, 2.0, 3.0], "Close": [1.0, 2.0, 3.0]}, index=datas)
        verificacoes = []

        def avaliar(_semanal, diario, fonte, momento, perfis):
            confirmados = monitor.obter_fechamentos_diarios_confirmados(
                diario["Close"], fonte, monitor._obter_agora_fonte(fonte, momento)
            )
            verificacoes.append(len(confirmados) == len(diario))
            return [{
                "id": item["id"], "compra": False,
                "etapas": [{"resultado": {"atendida": False}}],
            } for item in perfis]

        with (
            tempfile.TemporaryDirectory() as diretorio,
            patch.object(monitor, "CFG_CONFIG", config),
            patch.object(monitor, "DIR_CACHE_MERCADO", diretorio),
            patch.object(monitor, "avaliar_perfis_estrategia", side_effect=avaliar),
        ):
            monitor.calcular_backtest_ativo(dados, "cripto_binance", "TESTE",
                                           pd.Timestamp("2025-01-01"))
        self.assertEqual(verificacoes, [True, True, True])

    def test_cache_reutiliza_historico_inalterado_e_invalida_perfil_alterado(self):
        config = copy.deepcopy(monitor.CFG_CONFIG)
        dados = self.dados.iloc[:3]

        def avaliar(_semanal, _diario, _fonte, _momento, perfis):
            return [{
                "id": item["id"], "compra": False,
                "etapas": [{"resultado": {"atendida": False}}],
            } for item in perfis]

        with (
            tempfile.TemporaryDirectory() as diretorio,
            patch.object(monitor, "CFG_CONFIG", config),
            patch.object(monitor, "DIR_CACHE_MERCADO", diretorio),
            patch.object(monitor, "avaliar_perfis_estrategia", side_effect=avaliar) as chamada,
        ):
            primeiro = monitor.calcular_backtest_ativo(dados, "acoes_b3", "TESTE",
                                                       pd.Timestamp("2025-01-01"))
            segundo = monitor.calcular_backtest_ativo(dados, "acoes_b3", "TESTE",
                                                      pd.Timestamp("2025-01-01"))
            self.assertEqual(primeiro, segundo)
            self.assertEqual(chamada.call_count, 3)
            config["estrategias"][0]["revisao"] = "alterada"
            monitor.calcular_backtest_ativo(dados, "acoes_b3", "TESTE", pd.Timestamp("2025-01-01"))
            self.assertEqual(chamada.call_count, 6)

    def test_estrategia_real_nao_usa_fechamentos_futuros(self):
        config = copy.deepcopy(monitor.CFG_CONFIG)
        config["estrategias"] = [{
            "id": "diaria", "revisao": "1", "nome": "Diária", "ativa": True,
            "etapas": [
                {"nome": "Pré", "descricao": "Pré", "exemplo": "Pré",
                 "regra": {"tipo": "RSI", "periodo": 3, "tempo": "1d", "candle": "fechado",
                           "operador": "gte", "valor": 50}},
                {"nome": "Gatilho", "descricao": "Gatilho", "exemplo": "Gatilho",
                 "regra": {"tipo": "RSI", "periodo": 3, "tempo": "1d", "candle": "fechado",
                           "operador": "sobe"}},
            ],
        }]
        dados = pd.DataFrame({
            "Open": [100 + (i % 7) for i in range(60)],
            "Close": [100 + (i % 7) for i in range(60)],
        }, index=pd.bdate_range("2020-01-01", periods=60))
        avaliacoes = []
        avaliar_original = monitor.avaliar_perfis_estrategia

        def capturar(*args, **kwargs):
            resultados = avaliar_original(*args, **kwargs)
            avaliacoes.append([(item["id"], item["compra"]) for item in resultados])
            return resultados

        with (
            tempfile.TemporaryDirectory() as diretorio,
            patch.object(monitor, "CFG_CONFIG", config),
            patch.object(monitor, "DIR_CACHE_MERCADO", diretorio),
            patch.object(monitor, "avaliar_perfis_estrategia", side_effect=capturar),
        ):
            parcial = monitor.calcular_backtest_ativo(dados.iloc[:40], "acoes_b3", "TESTE",
                                                       pd.Timestamp("2025-01-01"))
            anteriores = avaliacoes[:]
            avaliacoes.clear()
            monitor.calcular_backtest_ativo(dados, "acoes_b3", "TESTE",
                                           pd.Timestamp("2025-01-01"))
        self.assertGreater(parcial["resultados"][0]["sinais"], 0)
        self.assertEqual(anteriores, avaliacoes[:40])


if __name__ == "__main__":
    unittest.main()
