import copy
import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

import pandas as pd

from backtest import executar_backtest, simular_acumulacao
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

    def test_acumulacao_aporta_e_compra_em_sinal_sem_vender(self):
        dados = pd.DataFrame(
            {"Open": [100.0] * 4, "Close": [100.0, 100.0, 100.0, 110.0]},
            index=pd.to_datetime(["2025-01-01", "2025-01-02", "2025-02-01", "2025-02-02"]),
        )

        def avaliar(diario):
            compra = len(diario) - 1 in (0, 2)
            return [{
                "id": "teste", "compra": compra,
                "etapas": [{"resultado": {"atendida": compra}} for _ in range(3)],
            }]

        resultado = executar_backtest(
            dados, [self.perfil], avaliar,
            acumulacao={"capital_inicial_brl": 10000, "aporte_mensal_brl": 3000},
        )
        acumulacao = resultado["resultados"][0]["acumulacao"]
        self.assertEqual(resultado["versao"], 2)
        self.assertEqual(resultado["resultados"][0]["sinais"], 2)
        self.assertEqual(acumulacao["compras"], 2)
        self.assertEqual(acumulacao["total_aportado_brl"], 13000)
        self.assertEqual(acumulacao["total_investido_brl"], 13000)
        self.assertEqual(acumulacao["caixa_final_brl"], 0)
        self.assertAlmostEqual(acumulacao["patrimonio_final_brl"], 14300)
        self.assertAlmostEqual(acumulacao["valorizacao_percentual"], 10)
        self.assertEqual(resultado["resultados"][0]["operacoes"]["fechadas"], 0)

    def test_acumulacao_converte_cotacoes_usd_para_reais(self):
        dados = pd.DataFrame(
            {"Open": [100.0] * 4, "Close": [100.0, 100.0, 100.0, 110.0]},
            index=pd.to_datetime(["2025-01-01", "2025-01-02", "2025-02-01", "2025-02-02"]),
        )
        cambio = pd.Series([5.0, 5.0, 6.0, 6.0], index=dados.index)
        resultado = simular_acumulacao(
            dados, [0, 2],
            {"capital_inicial_brl": 10000, "aporte_mensal_brl": 3000},
            cambio,
        )
        self.assertAlmostEqual(resultado["unidades"], 25)
        self.assertAlmostEqual(resultado["valor_posicao_brl"], 16500)
        self.assertAlmostEqual(resultado["valorizacao_brl"], 3500)

    def test_acumulacao_mantem_caixa_quando_nao_compra_unidade_completa(self):
        dados = pd.DataFrame(
            {"Open": [100.0, 100.0], "Close": [100.0, 110.0]},
            index=pd.date_range("2025-01-01", periods=2),
        )
        resultado = simular_acumulacao(
            dados, [0], {"capital_inicial_brl": 150, "aporte_mensal_brl": 0}
        )
        self.assertEqual(resultado["unidades"], 1)
        self.assertEqual(resultado["total_investido_brl"], 100)
        self.assertEqual(resultado["caixa_final_brl"], 50)
        self.assertEqual(resultado["patrimonio_final_brl"], 160)

    def test_caixa_sem_sinal_permanece_sem_rendimento_e_cambio_usa_ultima_cotacao(self):
        datas = pd.to_datetime(["2025-01-03", "2025-01-04", "2025-01-05", "2025-04-03"])
        taxas = pd.Series(
            [4.9, 5.0, 6.0],
            index=pd.to_datetime(["2025-01-02", "2025-01-03", "2025-04-03"]),
        )
        with patch.object(monitor, "obter_historico_cambio_usd_brl", return_value=taxas):
            cambio_abertura, cambio_fechamento = monitor.alinhar_cambio_backtest(
                datas, "cripto_binance"
            )
        self.assertEqual(cambio_abertura.tolist(), [4.9, 5.0, 5.0, 5.0])
        self.assertEqual(cambio_fechamento.tolist(), [5.0, 5.0, 5.0, 6.0])
        dados = pd.DataFrame({"Open": [100.0] * 4, "Close": [100.0] * 4}, index=datas)
        resultado = simular_acumulacao(
            dados, [], {"capital_inicial_brl": 10000, "aporte_mensal_brl": 3000},
            cambio_abertura, cambio_fechamento,
        )
        self.assertEqual(resultado["meses_com_aporte"], 3)
        self.assertEqual(resultado["caixa_final_brl"], 19000)
        self.assertEqual(resultado["patrimonio_final_brl"], 19000)
        self.assertEqual(resultado["valorizacao_percentual"], 0)

    def test_historico_cambial_usa_serie_diaria_do_banco_central(self):
        resposta = Mock()
        resposta.json.return_value = [
            {"data": "02/01/2025", "valor": "6,1234"},
            {"data": "03/01/2025", "valor": "6,2345"},
        ]
        monitor._CAMBIO_USD_BRL_CACHE = None
        monitor._CAMBIO_USD_BRL_ERRO = None
        try:
            with tempfile.TemporaryDirectory() as diretorio, patch.object(
                monitor, "DIR_CACHE_MERCADO", diretorio
            ):
                with patch.object(monitor.requests, "get", return_value=resposta) as requisicao:
                    cambio = monitor.obter_historico_cambio_usd_brl()
                    monitor._CAMBIO_USD_BRL_CACHE = None
                    reutilizado = monitor.obter_historico_cambio_usd_brl()
                self.assertEqual(requisicao.call_count, 1)
                self.assertTrue(os.path.exists(os.path.join(diretorio, "cambio_usd_brl.json")))
            self.assertEqual(cambio.tolist(), [6.1234, 6.2345])
            self.assertEqual(reutilizado.tolist(), cambio.tolist())
            self.assertEqual(
                cambio.index.tolist(),
                [pd.Timestamp("2025-01-02"), pd.Timestamp("2025-01-03")],
            )
            self.assertEqual(
                requisicao.call_args[0][0],
                "https://api.bcb.gov.br/dados/serie/bcdata.sgs.1/dados",
            )
            self.assertEqual(requisicao.call_args[1]["params"]["formato"], "json")
        finally:
            monitor._CAMBIO_USD_BRL_CACHE = None
            monitor._CAMBIO_USD_BRL_ERRO = None

    def test_validacao_rejeita_capital_inicial_booleano(self):
        configuracao = copy.deepcopy(monitor.CFG_CONFIG)
        configuracao["simulacao_acumulacao"]["capital_inicial_brl"] = True
        with self.assertRaises(ValueError):
            monitor.validar_configuracao(configuracao)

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
            patch.object(
                monitor, "obter_historico_cambio_usd_brl",
                return_value=pd.Series(
                    [4.9, 5.0, 5.0, 5.0],
                    index=pd.date_range("2019-12-31", periods=4),
                ),
            ),
        ):
            monitor.calcular_backtest_ativo(dados, "cripto_binance", "TESTE",
                                           pd.Timestamp("2025-01-01"))
        self.assertEqual(verificacoes, [True, True, True])

    def test_exporta_historico_confirmado_para_backtest_no_navegador(self):
        classe_id = next(
            identificador for identificador, classe in monitor.CONFIG_CLASSES.items()
            if classe["fonte"] == "acoes_b3"
        )
        historico = pd.DataFrame(
            {"Open": [10.0, 11.0], "Close": [10.5, 11.5]},
            index=pd.to_datetime(["2020-01-02", "2020-01-03"]),
        )
        indice = historico.index
        cambio = pd.Series([1.0, 1.0], index=indice)
        with (
            tempfile.TemporaryDirectory() as diretorio,
            patch.object(monitor, "ler_cache_historico", return_value=(historico, "inalterado")),
            patch.object(monitor, "alinhar_cambio_backtest", return_value=(cambio, cambio)),
        ):
            total = monitor.exportar_historicos_backtest(
                [{"Classe": classe_id, "Ativo": "TEST"}], diretorio
            )
            caminho = os.path.join(diretorio, "b3", "TEST.json")
            with open(caminho, encoding="utf-8") as arquivo:
                publicado = json.load(arquivo)
        self.assertEqual(total, 1)
        self.assertEqual(publicado["versao"], 1)
        self.assertEqual(publicado["fonte"], "acoes_b3")
        self.assertEqual(
            [item["data"] for item in publicado["dados"]],
            ["2020-01-02", "2020-01-03"],
        )
        self.assertEqual(publicado["dados"][1]["open"], 11.0)
        self.assertEqual(publicado["dados"][1]["cambio_fechamento"], 1.0)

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
            self.assertEqual(primeiro["versao"], 2)
            self.assertIn("acumulacao", primeiro["resultados"][0])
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
