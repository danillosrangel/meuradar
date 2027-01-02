import os
import copy
import json
import tempfile
import unittest
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import pandas as pd

import ambiente_testes

import monitor_mercado as monitor
import painel_cache


class MarketCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_cache_dir = monitor.DIR_CACHE_MERCADO
        monitor.DIR_CACHE_MERCADO = self.temp_dir.name

    def tearDown(self):
        monitor.DIR_CACHE_MERCADO = self.original_cache_dir
        self.temp_dir.cleanup()

    def test_existing_panel_is_reused_and_changes_in_search_invalidate_it(self):
        diretorio = self.temp_dir.name
        csv_painel = os.path.join(diretorio, "painel_mercado.csv")
        markdown = os.path.join(diretorio, "painel_mercado.md")
        with open(csv_painel, "w", encoding="utf-8") as arquivo:
            arquivo.write("Classe,Hash_Config_Geracao\nCripto," + monitor.HASH_CONFIG_GERACAO + "\n")
        with open(markdown, "w", encoding="utf-8") as arquivo:
            arquivo.write("Painel")

        # A versão anterior ao comprovante continua reutilizável.
        self.assertTrue(painel_cache.painel_compativel(monitor.CFG_CONFIG, diretorio))
        painel_cache.registrar_painel(monitor.CFG_CONFIG, diretorio)
        with open(csv_painel, "rb") as arquivo:
            conteudo = arquivo.read()
        with open(csv_painel, "wb") as arquivo:
            arquivo.write(conteudo.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        self.assertTrue(painel_cache.painel_compativel(monitor.CFG_CONFIG, diretorio))
        config = copy.deepcopy(monitor.CFG_CONFIG)
        perfil = config["perfis_filtros"]["perfil_cripto"]
        perfil["indicadores_prontos"]["Preco"]["exibir"] = False
        config["sinais_entrada"]["mensagens"]["status"]["mensal"] = "Outro texto: {motivos}"
        config["macro"]["cenario_juros"] = "Outro contexto"
        self.assertTrue(painel_cache.painel_compativel(config, diretorio))

        perfil["indicadores_prontos"]["Liquidez"]["filtro"]["valor"] += 1
        self.assertFalse(painel_cache.painel_compativel(config, diretorio))
        with open(csv_painel, "a", encoding="utf-8") as arquivo:
            arquivo.write("incompleto")
        self.assertFalse(painel_cache.painel_compativel(monitor.CFG_CONFIG, diretorio))

    def test_empty_panel_needs_a_valid_completion_record(self):
        diretorio = self.temp_dir.name
        with open(os.path.join(diretorio, "painel_mercado.csv"), "w", encoding="utf-8") as arquivo:
            arquivo.write("Classe,Hash_Config_Geracao\n")
        with open(os.path.join(diretorio, "painel_mercado.md"), "w", encoding="utf-8") as arquivo:
            arquivo.write("Nenhum ativo aprovado")
        self.assertFalse(painel_cache.painel_compativel(monitor.CFG_CONFIG, diretorio))
        painel_cache.registrar_painel(monitor.CFG_CONFIG, diretorio)
        self.assertTrue(painel_cache.painel_compativel(monitor.CFG_CONFIG, diretorio))
        os.remove(os.path.join(diretorio, "painel_mercado.md"))
        self.assertFalse(painel_cache.painel_compativel(monitor.CFG_CONFIG, diretorio))

    def test_confirmacao_de_fechamento_nao_reutiliza_historico_sem_atualizacao(self):
        anterior = pd.DataFrame({"Close": [10.0, 11.0]})
        with patch.object(monitor, "ler_cache_historico", return_value=(anterior, "inalterado")):
            resultado = monitor.obter_historico_diario_cacheado(
                "b3", "TESTE", "2027-01-04", 11.0,
                lambda: pd.DataFrame(), lambda: pd.DataFrame(),
                minimo_barras=2, exigir_atualizacao=True,
            )
        self.assertIsNone(resultado)
        anterior = pd.DataFrame({"Close": [11.0]}, index=pd.to_datetime(["2027-01-04"]))
        antigo = pd.DataFrame({"Close": [10.0]}, index=pd.to_datetime(["2026-12-31"]))
        with patch.object(monitor, "ler_cache_historico", return_value=(anterior, "inalterado")):
            resultado = monitor.obter_historico_diario_cacheado(
                "b3", "TESTE", "2027-01-04", 11.0,
                lambda: antigo, lambda: antigo, exigir_atualizacao=True,
            )
        self.assertIsNone(resultado)

    def test_janela_de_alerta_de_fechamento(self):
        self.assertFalse(monitor.janela_alerta_fechamento("acoes_b3", datetime(2027, 1, 4, 17, 59)))
        self.assertTrue(monitor.janela_alerta_fechamento("acoes_b3", datetime(2027, 1, 4, 18)))
        self.assertFalse(monitor.janela_alerta_fechamento("acoes_b3", datetime(2027, 1, 4, 20)))
        self.assertTrue(monitor.janela_alerta_fechamento("acoes_sp500", datetime(2027, 1, 4, 16)))
        self.assertFalse(monitor.janela_alerta_fechamento("acoes_sp500", datetime(2027, 1, 3, 16)))

    def test_workflow_comparison_detects_a_filter_changed_during_scan(self):
        anterior = os.path.join(self.temp_dir.name, "anterior.json")
        atual = os.path.join(self.temp_dir.name, "atual.json")
        config = copy.deepcopy(monitor.CFG_CONFIG)
        with open(anterior, "w", encoding="utf-8") as arquivo:
            json.dump(config, arquivo)
        config["perfis_filtros"]["perfil_cripto"]["indicadores_prontos"]["Liquidez"]["filtro"]["valor"] += 1
        with open(atual, "w", encoding="utf-8") as arquivo:
            json.dump(config, arquivo)
        resultado = subprocess.run(
            [sys.executable, painel_cache.__file__, "comparar", anterior, atual],
            check=True, capture_output=True, text=True,
        )
        self.assertEqual(resultado.stdout.strip(), "false")

    def test_workflow_comparison_detects_agent_policy_changed_during_scan(self):
        anterior = os.path.join(self.temp_dir.name, "anterior.json")
        atual = os.path.join(self.temp_dir.name, "atual.json")
        agente_anterior = os.path.join(self.temp_dir.name, "agente-anterior.json")
        agente_atual = os.path.join(self.temp_dir.name, "agente-atual.json")
        with open(anterior, "w", encoding="utf-8") as arquivo:
            json.dump(monitor.CFG_CONFIG, arquivo)
        with open(atual, "w", encoding="utf-8") as arquivo:
            json.dump(monitor.CFG_CONFIG, arquivo)
        with open(agente_anterior, "w", encoding="utf-8") as arquivo:
            json.dump(monitor.AGENTE.config, arquivo)
        agente_modificado = copy.deepcopy(monitor.AGENTE.config)
        agente_modificado["frequencia_varredura_minutos"] += 1
        with open(agente_atual, "w", encoding="utf-8") as arquivo:
            json.dump(agente_modificado, arquivo)
        resultado = subprocess.run(
            [
                sys.executable, painel_cache.__file__, "comparar",
                anterior, atual, agente_anterior, agente_atual,
            ],
            check=True, capture_output=True, text=True,
        )
        self.assertEqual(resultado.stdout.strip(), "false")

    def test_main_scans_even_when_panel_is_current(self):
        with (
            patch.object(monitor, "painel_compativel", return_value=True),
            patch.object(monitor, "atualizar_indicadores_juros") as juros,
            patch.object(monitor.TELEGRAM, "verificar_comandos") as telegram,
            patch.object(monitor, "carregar_historico", return_value={}),
            patch.object(monitor.os.path, "exists", return_value=True),
            patch.object(monitor, "salvar_historico"),
            patch.object(monitor, "salvar_painel_e_resumo"),
            patch.object(monitor, "registrar_painel"),
            patch.object(monitor, "adicionar_valores_totais"),
            patch.object(monitor, "coletar_e_alertar_criptos", return_value=[]) as cripto,
            patch.object(monitor, "coletar_e_alertar_b3", return_value=[]) as b3,
            patch.object(monitor, "coletar_e_alertar_acoes_americanas", return_value=[]) as americanas,
            patch.object(monitor, "adicionar_backtests") as backtest,
            patch.object(monitor, "exportar_historicos_backtest") as exportar,
        ):
            monitor.main()
        for chamada in (juros, telegram, cripto, b3, americanas):
            chamada.assert_called_once()
        backtest.assert_called_once_with([])
        exportar.assert_called_once_with([])

    def test_main_scans_and_records_only_after_panel_is_written(self):
        etapas = []
        with (
            patch.object(monitor, "painel_compativel", return_value=False),
            patch.object(monitor, "atualizar_indicadores_juros"),
            patch.object(monitor, "carregar_historico", return_value={}),
            patch.object(monitor.os.path, "exists", return_value=True),
            patch.object(monitor, "salvar_historico"),
            patch.object(monitor.TELEGRAM, "verificar_comandos"),
            patch.object(monitor, "coletar_e_alertar_criptos", return_value=[{"Ativo": "BTC"}]),
            patch.object(monitor, "coletar_e_alertar_b3", return_value=[]),
            patch.object(monitor, "coletar_e_alertar_acoes_americanas", return_value=[]),
            patch.object(monitor, "adicionar_backtests", side_effect=lambda registros: etapas.append("backtest")) as backtest,
            patch.object(monitor, "exportar_historicos_backtest"),
            patch.object(monitor, "salvar_painel_e_resumo", side_effect=lambda *args: etapas.append("painel")),
            patch.object(monitor, "registrar_painel", side_effect=lambda *args: etapas.append("estado")),
            patch.object(monitor, "adicionar_valores_totais"),
        ):
            monitor.main()
        self.assertEqual(etapas, ["backtest", "painel", "estado"])
        backtest.assert_called_once_with([{"Ativo": "BTC"}])

    def test_closed_market_preserves_previous_data_as_stale_without_signals(self):
        anterior = os.getcwd()
        with tempfile.TemporaryDirectory() as diretorio:
            try:
                os.chdir(diretorio)
                pd.DataFrame([{
                    "Classe": "FII", "Ativo": "TESTE", "Status": "🚀 GATILHO ATIVO",
                    "Resultados_Estrategias": '[{"compra":true}]',
                    "Hash_Config_Geracao": monitor.HASH_CONFIG_GERACAO, "Versao_Liquidez": 4,
                }]).to_csv("painel_mercado.csv", index=False)
                registros = monitor.carregar_registros_desatualizados({"FII"})
            finally:
                os.chdir(anterior)
        self.assertEqual(registros[0]["Status"], "Dados desatualizados")
        self.assertEqual(registros[0]["Resultados_Estrategias"], '[{"compra":true}]')
        self.assertEqual(registros[0]["Agente_Decisao"], "dados_desatualizados")
        self.assertEqual(registros[0]["Agente_Analise"], "")

    def test_closed_market_preserves_rows_when_config_hash_changed(self):
        anterior = os.getcwd()
        with tempfile.TemporaryDirectory() as diretorio:
            try:
                os.chdir(diretorio)
                pd.DataFrame([
                    {
                        "Classe": "FII", "Ativo": "FII_ANTIGO",
                        "Hash_Config_Geracao": "hash-de-configuracao-anterior",
                        "Versao_Liquidez": 4, "Status": "🚀 GATILHO ATIVO",
                        "Resultados_Estrategias": '[{"compra":true}]',
                    },
                    {
                        "Classe": "ETF", "Ativo": "ETF_LIQUIDEZ_ANTIGA",
                        "Hash_Config_Geracao": "hash-de-configuracao-anterior",
                        "Versao_Liquidez": 2, "Status": "Aprovado",
                    },
                ]).to_csv("painel_mercado.csv", index=False)
                registros = monitor.carregar_registros_desatualizados({"FII", "ETF"})
            finally:
                os.chdir(anterior)
        self.assertEqual([registro["Ativo"] for registro in registros], ["FII_ANTIGO"])
        self.assertEqual(registros[0]["Status"], "Dados desatualizados")
        self.assertEqual(registros[0]["Resultados_Estrategias"], '[{"compra":true}]')

    def test_closed_market_does_not_reuse_unverified_old_liquidity(self):
        anterior = os.getcwd()
        try:
            os.chdir(self.temp_dir.name)
            pd.DataFrame([{
                "Classe": "FII", "Ativo": "TESTE", "Status": "Aprovado",
                "Hash_Config_Geracao": monitor.HASH_CONFIG_GERACAO, "Versao_Liquidez": 2,
            }]).to_csv("painel_mercado.csv", index=False)
            self.assertEqual(monitor.carregar_registros_desatualizados({"FII"}), [])
        finally:
            os.chdir(anterior)

    def test_equity_filter_uses_source_volume_at_the_configured_threshold(self):
        classe_id = next(chave for chave, cfg in monitor.CONFIG_CLASSES.items() if cfg["fonte"] == "acoes_b3")
        classe = {
            **monitor.CONFIG_CLASSES[classe_id],
            "indicadores_prontos": {"Liquidez": copy.deepcopy(
                monitor.CONFIG_CLASSES[classe_id]["indicadores_prontos"]["Liquidez"]
            )},
            "indicadores_criados": [],
        }
        dias = pd.bdate_range(end="2026-07-07", periods=21)
        diario = pd.DataFrame({
            "Close": [10.0] * 21, "Close_Liquidez": [10.0] * 21,
            "Volume": [500_000] * 20 + [100_000_000],
        }, index=dias)
        info = {"classe": classe_id, "nome": "TESTE", "fmt_preco": str,
                "liquidez_num": 10_000_000, "origem_volume": "fundamentus_acoes"}
        sinal = ({"Status": monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"],
                  "Divergencias_Baixa": {}}, "")
        with (
            patch.object(monitor, "CONFIG_CLASSES", {classe_id: classe}),
            patch.object(monitor, "_obter_agora_fonte", return_value=datetime(2026, 7, 7, 12)),
            patch.object(monitor, "avaliar_sinal_entrada", return_value=sinal),
            patch.object(monitor, "avaliar_perfis_estrategia", return_value=[]),
        ):
            resultado = monitor.avaliar_ativo_mtf(diario, diario, info, {}, "2026-07-07", "12:00")
            self.assertEqual(resultado["_ranking"]["Liquidez"], 10_000_000)
            info["liquidez_num"] = 9_999_999
            self.assertIsNone(monitor.avaliar_ativo_mtf(diario, diario, info, {}, "2026-07-07", "12:00"))

    def test_total_value_uses_market_cap_for_funds_and_companies(self):
        dados = {"symbol": "TEST11.SA", "currency": "BRL", "marketCap": 5000000, "totalAssets": 9000000}
        self.assertEqual(monitor.valor_total_yahoo("TEST11.SA", dados, "BRL"), 5000000)
        self.assertIsNone(monitor.valor_total_yahoo(
            "TEST11.SA", {**dados, "marketCap": None}, "BRL"
        ))
        self.assertIsNone(monitor.valor_total_yahoo("OUTRO11.SA", dados, "BRL"))
        self.assertIsNone(monitor.valor_total_yahoo("TEST11.SA", dados, "USD"))

    def test_etf_net_assets_are_converted_from_millions_to_brl(self):
        html = (
            '<div class="info__label">Patrimônio líquido (R$ MM)</div>'
            '<div class="info__value">16.363,86</div>'
        )
        self.assertEqual(
            monitor.extrair_patrimonio_etf_etfsbrasil(html),
            16_363_860_000,
        )

    def test_etf_indicator_metadata_identifies_net_assets(self):
        with patch.object(
            monitor, "CONFIG_CLASSES", {"ETF": {"fonte": "etf_b3"}}
        ):
            metadados = monitor.metadados_indicador("ETF", "Valor_Total")
        self.assertEqual(metadados["rotulo"], "Patrimônio líquido (AUM)")
        self.assertIn("ETFs Brasil", metadados["descricao"])

    def test_etf_net_assets_are_cached_for_the_day(self):
        with patch.object(
            monitor,
            "obter_valor_total_etf_etfsbrasil",
            side_effect={"BOVA11": 1000, "SPXR11": 2000}.get,
        ) as obter:
            primeira = monitor.obter_valores_patrimonio_etfs_brasil(
                {"BOVA11", "SPXR11"}
            )
            segunda = monitor.obter_valores_patrimonio_etfs_brasil({"BOVA11"})
        self.assertEqual(primeira, {"BOVA11": 1000, "SPXR11": 2000})
        self.assertEqual(segunda, {"BOVA11": 1000})
        self.assertCountEqual(
            [chamada.args[0] for chamada in obter.call_args_list],
            ["BOVA11", "SPXR11"],
        )

    def test_crypto_market_cap_requires_exact_binance_pair_and_unambiguous_coin(self):
        resposta = Mock()
        resposta.json.return_value = {"tickers": [
            {"base": "BTC", "target": "USDT", "coin_id": "bitcoin", "coin_mcap_usd": 1234},
            {"base": "ETH", "target": "USDC", "coin_id": "ethereum", "coin_mcap_usd": 5678},
            {"base": "ETH", "target": "USDT", "coin_id": "ethereum", "coin_mcap_usd": 5678},
            {"base": "ETH", "target": "USDT", "coin_id": "outro", "coin_mcap_usd": 9},
            {"base": "SOL", "target": "USDT", "coin_id": "solana", "coin_mcap_usd": 1, "is_stale": True},
        ]}
        with (
            patch.object(monitor.requests, "get", return_value=resposta) as consulta,
            patch.object(monitor, "obter_valores_mercado_cripto_coinpaprika", return_value={}),
        ):
            valores = monitor.obter_valores_mercado_cripto({"BTC", "ETH", "SOL"})
        self.assertEqual(valores, {"BTC": 1234})
        self.assertEqual(consulta.call_args.kwargs["params"]["order"], "volume_desc")

    def test_crypto_market_caps_are_reused_for_the_same_utc_day(self):
        with patch.object(
            monitor, "consultar_valores_mercado_cripto", return_value={"BTC": 1234}
        ) as consultar:
            primeira = monitor.obter_valores_mercado_cripto({"BTC"})
            segunda = monitor.obter_valores_mercado_cripto({"BTC"})
        self.assertEqual(primeira, {"BTC": 1234})
        self.assertEqual(segunda, primeira)
        consultar.assert_called_once_with({"BTC"})

    def test_crypto_market_cap_uses_coinpaprika_for_unique_symbols(self):
        resposta = Mock()
        resposta.json.return_value = [
            {"id": "btc-bitcoin", "symbol": "BTC", "quotes": {"USD": {"market_cap": 1234}}},
            {"id": "btc-another", "symbol": "BTC", "quotes": {"USD": {"market_cap": 5678}}},
            {"id": "eth-ethereum", "symbol": "ETH", "quotes": {"USD": {"market_cap": 9876}}},
        ]
        with patch.object(monitor.requests, "get", return_value=resposta):
            valores = monitor.obter_valores_mercado_cripto_coinpaprika({"BTC", "ETH"})
        self.assertEqual(valores, {"ETH": 9876})

    def test_crypto_market_cap_falls_back_when_coingecko_is_rate_limited(self):
        resposta = Mock()
        resposta.raise_for_status.side_effect = monitor.requests.HTTPError("429 Too Many Requests")
        with (
            patch.object(monitor.requests, "get", return_value=resposta),
            patch.object(
                monitor, "obter_valores_mercado_cripto_coinpaprika",
                return_value={"BTC": 1234},
            ) as fallback,
        ):
            valores = monitor.obter_valores_mercado_cripto({"BTC"})
        self.assertEqual(valores, {"BTC": 1234})
        fallback.assert_called_once_with({"BTC"})

    def test_crypto_market_cap_checks_page_boundaries_and_preserves_partial_results(self):
        primeira = Mock()
        primeira.json.return_value = {"tickers": [
            *[{"base": "AAA", "target": "USDC"} for _ in range(99)],
            {"base": "BTC", "target": "USDT", "coin_id": "bitcoin", "coin_mcap_usd": 1234},
        ]}
        segunda = Mock()
        segunda.json.return_value = {"tickers": [
            {"base": "BTC", "target": "USDT", "coin_id": "outro", "coin_mcap_usd": 9},
            {"base": "ETH", "target": "USDT", "coin_id": "ethereum", "coin_mcap_usd": 5678},
        ]}
        with (
            patch.object(monitor.requests, "get", side_effect=[primeira, segunda]) as consulta,
            patch.object(monitor, "obter_valores_mercado_cripto_coinpaprika", return_value={}),
        ):
            self.assertEqual(monitor.obter_valores_mercado_cripto({"BTC", "ETH"}), {"ETH": 5678})
            self.assertEqual(consulta.call_count, 2)
        with (
            patch.object(monitor.requests, "get", side_effect=[primeira, monitor.requests.Timeout("limite")]),
            patch.object(monitor, "obter_valores_mercado_cripto_coinpaprika", return_value={}),
        ):
            self.assertEqual(
                monitor.consultar_valores_mercado_cripto({"BTC", "ETH"}),
                {"BTC": 1234},
            )

    def test_total_value_enrichment_uses_etf_net_assets_and_preserves_legacy_caps(self):
        classes = {
            "B3": {"fonte": "acoes_b3"}, "FII": {"fonte": "fii_b3"},
            "ETF": {"fonte": "etf_b3"},
            "EUA": {"fonte": "acoes_sp500"}, "Cripto": {"fonte": "cripto_binance"},
        }
        registros = [
            {"Classe": "B3", "Ativo": "ABC3"},
            {"Classe": "FII", "Ativo": "FUND11"},
            {"Classe": "ETF", "Ativo": "ETF11"},
            {"Classe": "FII", "Ativo": "LEGADO11", "Valor_Mercado": 800},
            {"Classe": "EUA", "Ativo": "TEST", "Valor_Mercado": 1000},
            {"Classe": "Cripto", "Ativo": "BTC"},
        ]
        valores_b3 = {
            "ABC3.SA": 2000,
            "FUND11.SA": 4000,
            "ETF11.SA": 5000,
        }
        with (
            patch.object(monitor, "CONFIG_CLASSES", classes),
            patch.object(
                monitor, "obter_valor_total_b3",
                side_effect=lambda ticker: valores_b3[ticker],
            ) as yahoo,
            patch.object(
                monitor, "obter_valores_patrimonio_etfs_brasil",
                return_value={"ETF11": 5000},
            ) as patrimonio_etfs,
            patch.object(monitor, "obter_valores_mercado_cripto", return_value={"BTC": 6000}),
        ):
            monitor.adicionar_valores_totais(registros)
        self.assertEqual([item.get("Valor_Total") for item in registros], [2000, 4000, 5000, 800, 1000, 6000])
        self.assertEqual(yahoo.call_count, 2)
        patrimonio_etfs.assert_called_once_with({"ETF11"})

    def test_weekly_crypto_volume_uses_batches_and_retries_incomplete_response(self):
        ativos = [(f"C{i:03}USDT", i, 1) for i in range(101)]
        ativos[0] = ("\u5e01\u5b89\u4eba\u751fUSDT", 0, 1)
        volumes = {simbolo: volume for simbolo, volume, _ in ativos}
        chamadas = []

        def consultar(_url, params, timeout):
            simbolos = json.loads(params["symbols"])
            self.assertNotIn(" ", params["symbols"])
            self.assertNotIn("\\u", params["symbols"])
            self.assertEqual(params["windowSize"], "7d")
            chamadas.append(simbolos)
            resposta = Mock()
            dados = [{"symbol": s, "quoteVolume": str(volumes[s] * 7)} for s in simbolos]
            resposta.json.return_value = dados[:-1] if len(chamadas) == 1 else dados
            return resposta

        with patch.object(monitor.requests, "get", side_effect=consultar):
            resultado = monitor.obter_criptos_volume_semanal(ativos)
        self.assertEqual([len(lote) for lote in chamadas], [100, 100, 1])
        self.assertEqual(len(resultado), 101)
        self.assertEqual(resultado[0], ("C100USDT", 100, 1, 100))
        self.assertEqual(resultado[-1], (ativos[0][0], 0, 1, 0))

    def test_weekly_crypto_volume_fails_on_incomplete_batches(self):
        resposta = Mock()
        resposta.json.return_value = []
        with patch.object(monitor.requests, "get", return_value=resposta):
            with self.assertRaisesRegex(RuntimeError, "volume semanal"):
                monitor.obter_criptos_volume_semanal([("BTCUSDT", 100, 1)])

    def test_us_quotes_are_batched_and_validate_symbol_currency_and_volume(self):
        simbolos = [f"T{i:03}" for i in range(101)]
        cliente = Mock()

        def consultar(**opcoes):
            lote = opcoes["params"]["symbols"].split(",")
            resposta = Mock()
            resposta.json.return_value = {"quoteResponse": {"result": [
                {"symbol": s, "currency": "USD", "regularMarketPrice": 10,
                 "averageDailyVolume3Month": 100}
                for s in lote if s != "T001"
            ] + [{"symbol": "T001", "currency": "BRL", "regularMarketPrice": 10,
                  "averageDailyVolume3Month": 100}]}}
            return resposta

        cliente.get.side_effect = consultar
        with patch.object(monitor, "YfData", return_value=cliente):
            cotacoes = monitor.obter_cotacoes_sp500_lote(simbolos)
        self.assertEqual(cliente.get.call_count, 2)
        self.assertEqual(len(cotacoes), 100)
        self.assertNotIn("T001", cotacoes)

    def test_crypto_24h_volume_does_not_exclude_candidates_before_twenty_day_filter(self):
        resposta = Mock()
        resposta.json.return_value = [
            {"symbol": "BTCUSDT", "lastPrice": "10", "quoteVolume": "0"},
            {"symbol": "ETHUSDT", "lastPrice": "20"},
        ]
        with patch.object(monitor.requests, "get", return_value=resposta):
            candidatos = monitor.obter_top_criptos_binance(None)
        self.assertEqual(candidatos, [("BTCUSDT", 0.0, 10.0), ("ETHUSDT", None, 20.0)])

    def test_crypto_liquidity_filter_runs_before_weekly_history(self):
        classe = copy.deepcopy(monitor.CONFIG_CLASSES["Cripto"])
        datas = pd.date_range(end="2026-07-07 23:59:59.999", periods=21)
        historico = {"ALERTAS_ESTRATEGIAS": {"p": {"Cripto:BTC": ["1"]}}}
        diario = pd.DataFrame({
            "Close": [1.0] * 21, "quote_volume": [9_000_000.0] * 20 + [100_000_000.0],
        }, index=datas)
        with (
            patch.object(monitor, "CONFIG_CLASSES", {"Cripto": classe}),
            patch.object(monitor, "obter_top_criptos_binance", return_value=[("BTCUSDT", 100, 1)]),
            patch.object(monitor, "obter_criptos_volume_semanal", return_value=[("BTCUSDT", 9_000_000, 1, 100)]),
            patch.object(monitor, "obter_historico_diario_cacheado", return_value=diario) as historico_diario,
            patch.object(monitor, "obter_candles_semanais_cacheados") as semanal,
        ):
            self.assertEqual(monitor.coletar_e_alertar_criptos(historico, "2026-07-07", "12:00"), [])
        semanal.assert_not_called()
        historico_diario.assert_not_called()
        self.assertNotIn("Cripto:BTC", historico["ALERTAS_ESTRATEGIAS"]["p"])

    def test_crypto_limit_applies_before_daily_histories(self):
        classe = copy.deepcopy(monitor.CONFIG_CLASSES["Cripto"])
        classe["indicadores_prontos"]["Liquidez"]["filtro"]["ativo"] = False
        candidatos = [(f"C{i:03}USDT", 105 - i, 1) for i in range(105)]
        ativos = [(simbolo, volume, preco, 1) for simbolo, volume, preco in candidatos]
        with (
            patch.object(monitor, "CONFIG_CLASSES", {"Cripto": classe}),
            patch.object(monitor, "obter_top_criptos_binance", return_value=candidatos) as top,
            patch.object(
                monitor, "obter_criptos_volume_semanal",
                side_effect=lambda selecionados: ativos[:len(selecionados)],
            ) as semanal,
            patch.object(monitor, "obter_historico_diario_cacheado", return_value=None) as historico,
        ):
            with self.assertRaisesRegex(RuntimeError, "painel não será atualizado"):
                monitor.coletar_e_alertar_criptos({}, "2026-07-07", "12:00")
        top.assert_called_once_with(50)
        self.assertEqual(len(semanal.call_args.args[0]), 50)
        self.assertEqual(historico.call_count, 50)
        self.assertNotIn("C050USDT", [chamada.args[1] for chamada in historico.call_args_list])

    def test_yahoo_adjustment_preserves_original_close(self):
        dados = pd.DataFrame({
            "Open": [100.0, 120.0], "High": [110.0, 130.0], "Low": [90.0, 110.0],
            "Close": [100.0, 120.0], "Adj Close": [50.0, 60.0], "Volume": [10, 20],
        }, index=pd.date_range("2026-01-05", periods=2))
        ajustado = monitor.ajustar_historico_yahoo(dados)
        self.assertEqual(ajustado["Close"].tolist(), [50.0, 60.0])
        self.assertEqual(ajustado["Open"].tolist(), [50.0, 60.0])
        self.assertEqual(ajustado["Close_Liquidez"].tolist(), [100.0, 120.0])

    def test_b3_yahoo_download_preserves_unadjusted_prices_for_liquidity(self):
        dias = pd.date_range("2026-01-05", periods=2)
        dados = pd.DataFrame({
            "Open": [100.0, 120.0], "High": [110.0, 130.0], "Low": [90.0, 110.0],
            "Close": [100.0, 120.0], "Adj Close": [50.0, 60.0], "Volume": [10, 20],
        }, index=dias)
        with patch.object(monitor, "BRAPI_TOKEN", ""), patch.object(
            monitor.yf, "download", return_value=dados
        ) as download:
            historico = monitor.obter_dados_b3("TEST3.SA", "5d", "1d")
        self.assertFalse(download.call_args.kwargs["auto_adjust"])
        self.assertEqual(historico["Close"].tolist(), [50.0, 60.0])
        self.assertEqual(historico["Close_Liquidez"].tolist(), [100.0, 120.0])

    def test_sp500_batch_preserves_unadjusted_prices_for_liquidity(self):
        dias = pd.date_range("2026-12-28", periods=2)
        dados = pd.DataFrame({
            "Open": [100.0, 120.0], "High": [110.0, 130.0], "Low": [90.0, 110.0],
            "Close": [100.0, 120.0], "Adj Close": [50.0, 60.0], "Volume": [10, 20],
        }, index=dias)
        lote = pd.concat({"TEST": dados}, axis=1)
        classe = {
            "fonte": "acoes_sp500", "top_n": 10, "ranking": [],
            "indicadores_prontos": {}, "indicadores_criados": [],
        }

        class DataFixa(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 30, 12, tzinfo=tz)

        with (
            patch.object(monitor, "CONFIG_CLASSES", {"EUA": classe}),
            patch.object(monitor, "datetime", DataFixa),
            patch.object(monitor, "obter_constituintes_sp500", return_value=["TEST"]),
            patch.object(monitor, "obter_cotacoes_sp500_lote", return_value={"TEST": {
                "symbol": "TEST", "currency": "USD", "marketCap": 123456,
                "regularMarketPrice": 120, "averageDailyVolume3Month": 100,
            }}),
            patch.object(monitor, "obter_info_acao_americana", return_value=("TEST", {
                "currentPrice": 120, "symbol": "TEST", "currency": "USD", "marketCap": 123456,
            })),
            patch.object(monitor, "ler_cache_historico", return_value=(None, "ausente")) as cache,
            patch.object(monitor, "salvar_cache_historico"),
            patch.object(monitor.yf, "download", return_value=lote) as download,
            patch.object(monitor, "avaliar_sinal_entrada", return_value=(
                {"Status": monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"], "Divergencias_Baixa": {}}, ""
            )),
            patch.object(monitor, "avaliar_perfis_estrategia", return_value=[]),
            patch.object(monitor, "avaliar_ativo_mtf", wraps=monitor.avaliar_ativo_mtf) as avaliar,
        ):
            registros = monitor.coletar_e_alertar_acoes_americanas({}, "2026-12-30", "12:00")
        self.assertFalse(download.call_args.kwargs["auto_adjust"])
        self.assertTrue(all(call.args[0] == "sp500_liquidez_v2" for call in cache.call_args_list))
        historico = avaliar.call_args.args[1]
        self.assertEqual(historico["Close"].tolist(), [50.0, 60.0])
        self.assertEqual(historico["Close_Liquidez"].tolist(), [100.0, 120.0])
        self.assertEqual(registros[0]["Valor_Total"], 123456)

    def test_sp500_limits_candidates_before_fundamentals(self):
        simbolos = [f"T{i:03}" for i in range(105)]
        cotacoes = {
            simbolo: {"symbol": simbolo, "currency": "USD", "regularMarketPrice": 1,
                      "averageDailyVolume3Month": i + 1}
            for i, simbolo in enumerate(simbolos)
        }
        classe = {"fonte": "acoes_sp500", "top_n": 10, "ranking": [],
                  "indicadores_prontos": {}, "indicadores_criados": []}

        class DataFixa(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 30, 12, tzinfo=tz)

        with (
            patch.object(monitor, "CONFIG_CLASSES", {"EUA": classe}),
            patch.object(monitor, "datetime", DataFixa),
            patch.object(monitor, "obter_constituintes_sp500", return_value=simbolos),
            patch.object(monitor, "obter_cotacoes_sp500_lote", return_value=cotacoes),
            patch.object(monitor, "obter_info_acao_americana", side_effect=lambda s: (s, {})) as fundamentos,
            patch.object(monitor, "ler_cache_historico", return_value=(None, "ausente")),
            patch.object(monitor, "salvar_cache_historico"),
            patch.object(monitor.yf, "download", return_value=pd.DataFrame()),
        ):
            with self.assertRaisesRegex(RuntimeError, "painel não será atualizado"):
                monitor.coletar_e_alertar_acoes_americanas({}, "2026-12-30", "12:00")
        self.assertEqual(fundamentos.call_count, 50)
        self.assertNotIn("T054", [chamada.args[0] for chamada in fundamentos.call_args_list])

    def test_volume_filter_uses_provider_value_even_when_hidden(self):
        classe_id = next(
            chave for chave, cfg in monitor.CONFIG_CLASSES.items()
            if cfg.get("fonte") == "acoes_b3"
        )
        classe = {
            **monitor.CONFIG_CLASSES[classe_id],
            "indicadores_prontos": {
                "Liquidez": {
                    "exibir": False,
                    "filtro": {"ativo": True, "operador": "gte", "valor": 27},
                },
            },
            "indicadores_criados": [],
        }
        dias = pd.bdate_range("2026-01-05", periods=10)
        diario = pd.DataFrame({"Close": 1.0, "Close_Liquidez": 1.0, "Volume": range(1, 11)}, index=dias)
        semanal = diario.resample("W-FRI").last()
        info = {
            "classe": classe_id, "nome": "TESTE", "fmt_preco": str,
            "liquidez_num": 27.5, "origem_volume": "fundamentus_acoes",
        }

        def sinal(*_args):
            return ({"Status": monitor.CFG_SINAIS_ENTRADA["rotulos"]["aguardando_gatilho"],
                     "Divergencias_Baixa": {}}, "")

        with (
            patch.object(monitor, "CONFIG_CLASSES", {classe_id: classe}),
            patch.object(monitor, "avaliar_sinal_entrada", side_effect=sinal),
        ):
            resultado = monitor.avaliar_ativo_mtf(semanal, diario, info, {}, "2026-01-16", "12:00")
            self.assertEqual(resultado["_ranking"]["Liquidez"], 27.5)
            self.assertEqual(resultado["Liquidez"], "R$ 27.50/dia")
            self.assertEqual(resultado["Parametros_Liquidez"], "fundamentus_acoes")
            self.assertEqual(
                monitor.metadados_indicador(classe_id, "Liquidez")["rotulo"],
                "Volume financeiro diário (R$/dia)",
            )
            classe["indicadores_prontos"]["Liquidez"]["filtro"]["valor"] = 28
            self.assertIsNone(
                monitor.avaliar_ativo_mtf(semanal, diario, info, {}, "2026-01-16", "12:00")
            )
            classe["indicadores_prontos"]["Liquidez"]["filtro"]["ativo"] = False
            self.assertIsNotNone(
                monitor.avaliar_ativo_mtf(semanal, diario, info, {}, "2026-01-16", "12:00")
            )

    def test_b3_applies_provider_volume_before_fetching_history(self):
        classe_id = next(
            chave for chave, cfg in monitor.CONFIG_CLASSES.items()
            if cfg.get("fonte") == "acoes_b3"
        )
        classe = {
            **monitor.CONFIG_CLASSES[classe_id],
            "indicadores_prontos": {
                "Liquidez": {
                    "periodo": 20, "timeframe": "1d", "exibir": True,
                    "filtro": {"ativo": True, "operador": "gte", "valor": 1000},
                },
            },
            "ranking": [],
        }
        acoes = pd.DataFrame([
            {"Papel": "ZERO3", "Cotação": "10", "Liq.2meses": "0"},
            {"Papel": "BAIX3", "Cotação": "10", "Liq.2meses": "999"},
            {"Papel": "TOTS3", "Cotação": "10", "Liq.2meses": "1000"},
        ])
        resposta = Mock()
        resposta.json.return_value = {"stocks": []}
        with (
            patch.object(monitor, "CONFIG_CLASSES", {classe_id: classe}),
            patch.object(monitor, "ler_tabela_fundamentus", return_value=acoes),
            patch.object(monitor.requests, "get", return_value=resposta),
        ):
            candidatos = monitor.obter_universo_b3_dinamico()
        self.assertEqual([item[0] for item in candidatos], ["TOTS3.SA"])

    def test_b3_preselects_at_most_one_hundred_per_market(self):
        bases = {cfg["fonte"]: cfg for cfg in monitor.CONFIG_CLASSES.values()}
        classes = {
            nome: {**bases[fonte], "indicadores_prontos": {}, "ranking": []}
            for nome, fonte in (("Acao", "acoes_b3"), ("FII", "fii_b3"), ("ETF", "etf_b3"))
        }
        acoes = pd.DataFrame([
            {"Papel": f"A{i:03}3", "Cotação": "10", "Liq.2meses": str(i + 1)}
            for i in range(105)
        ])
        fiis = pd.DataFrame([
            {"Papel": f"F{i:03}11", "Cotação": "10", "Liquidez": str(i + 1),
             "Dividend Yield": "1", "P/VP": "1", "Vacância": "0", "Valor de Mercado": "5000000"}
            for i in range(105)
        ])
        fundos = [
            {"stock": f"E{i:03}11", "type": "fund", "subType": "etf", "close": 10, "volume": i + 1}
            for i in range(105)
        ]
        resposta = Mock()
        resposta.json.return_value = {"stocks": fundos}
        with (
            patch.object(monitor, "CONFIG_CLASSES", classes),
            patch.object(monitor, "ler_tabela_fundamentus", side_effect=lambda url, _: fiis if "fii_" in url else acoes),
            patch.object(monitor.requests, "get", return_value=resposta),
        ):
            candidatos = monitor.obter_universo_b3_dinamico()
        for classe, prefixo in (("Acao", "A"), ("FII", "F"), ("ETF", "E")):
            grupo = [item for item in candidatos if item[1] == classe]
            self.assertEqual(len(grupo), 50)
            self.assertFalse(any(item[0].startswith(f"{prefixo}050") for item in grupo))
        fii = next(item for item in candidatos if item[1] == "FII")
        self.assertEqual((fii[13], fii[14]), (5_000_000, "fundamentus_fii"))

    def test_etf_candidates_are_available_to_each_class_for_the_same_source(self):
        base = next(cfg for cfg in monitor.CONFIG_CLASSES.values() if cfg["fonte"] == "etf_b3")
        classes = {
            nome: {**base, "indicadores_prontos": {}, "ranking": []}
            for nome in ("ETF1", "ETF2")
        }
        acoes = pd.DataFrame([{"Papel": "ABC3", "Cotação": "10", "Liq.2meses": "1"}])
        resposta = Mock()
        resposta.json.return_value = {"stocks": [
            {"stock": "TEST11", "type": "fund", "subType": "etf", "close": 10, "volume": 100}
        ]}
        with (
            patch.object(monitor, "CONFIG_CLASSES", classes),
            patch.object(monitor, "ler_tabela_fundamentus", return_value=acoes),
            patch.object(monitor.requests, "get", return_value=resposta),
        ):
            candidatos = monitor.obter_universo_b3_dinamico()
        self.assertEqual({item[1] for item in candidatos}, {"ETF1", "ETF2"})

    def test_fii_universe_includes_type_from_fundamentus_segment(self):
        classe_id = next(
            chave for chave, cfg in monitor.CONFIG_CLASSES.items()
            if cfg.get("fonte") == "fii_b3"
        )
        fiis = pd.DataFrame([{
            "Papel": "TRXF11",
            "Segmento": "Multicategoria",
            "Cotação": "47,50",
            "Liquidez": "50.795.300",
            "Dividend Yield": "24,5%",
            "P/VP": "0,49",
            "Vacância Média": "0,00%",
        }])
        resposta = Mock()
        resposta.json.return_value = {"stocks": []}
        with (
            patch.object(monitor, "CONFIG_CLASSES", {classe_id: monitor.CONFIG_CLASSES[classe_id]}),
            patch.object(monitor, "ler_tabela_fundamentus", return_value=fiis),
            patch.object(monitor.requests, "get", return_value=resposta),
        ):
            candidatos = monitor.obter_universo_b3_dinamico()
        trxf11 = next(item for item in candidatos if item[0] == "TRXF11.SA")
        self.assertEqual(trxf11[11], "Híbrido — Multicategoria")

    def test_fii_candidate_requires_provider_volume_for_preselection(self):
        classe_id = next(chave for chave, cfg in monitor.CONFIG_CLASSES.items() if cfg["fonte"] == "fii_b3")
        fiis = pd.DataFrame([{
            "Papel": "TEST11", "Cotação": "10", "Dividend Yield": "1",
            "P/VP": "1", "Vacância": "0",
        }])
        classe = {**monitor.CONFIG_CLASSES[classe_id], "indicadores_prontos": {}, "ranking": []}
        resposta = Mock()
        resposta.json.return_value = {"stocks": []}
        with (
            patch.object(monitor, "CONFIG_CLASSES", {classe_id: classe}),
            patch.object(monitor, "ler_tabela_fundamentus", return_value=fiis),
            patch.object(monitor.requests, "get", return_value=resposta),
        ):
            candidatos = monitor.obter_universo_b3_dinamico()
        self.assertNotIn("TEST11.SA", [item[0] for item in candidatos])

    def test_fii_type_classification_handles_fund_categories(self):
        casos = {
            "Títulos e Val. Mob.": "Papel — Títulos e Val. Mob.",
            "Logística": "Tijolo — Logística",
            "Fundo de Fundos": "FOF — Fundo de Fundos",
            "Multicategoria": "Híbrido — Multicategoria",
            "": "Não informado",
        }
        for segmento, esperado in casos.items():
            with self.subTest(segmento=segmento):
                self.assertEqual(monitor.formatar_tipo_fii(segmento), esperado)

    def test_invalid_candidate_limit_is_rejected(self):
        for valor in (0, -1, True, 2.5):
            config = copy.deepcopy(monitor.CFG_CONFIG)
            config["geral"]["limite_candidatos"] = valor
            with self.subTest(valor=valor), self.assertRaises(ValueError):
                monitor.validar_configuracao(config)

    def test_liquidity_ranking_uses_unrounded_configured_value(self):
        rotulo = monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"]
        registros = [
            {"Ativo": "A", "Status": rotulo, "_ranking": {"Liquidez": 20.01}},
            {"Ativo": "B", "Status": rotulo, "_ranking": {"Liquidez": 20.02}},
        ]
        resultado = monitor.selecionar_registros_painel(
            registros, 1, [{"indicador": "Liquidez", "direcao": "desc"}]
        )
        self.assertEqual([item["Ativo"] for item in resultado], ["B", "A"])

    def test_monthly_crypto_indicators_request_enough_daily_history(self):
        classe_id = next(
            chave for chave, cfg in monitor.CONFIG_CLASSES.items()
            if cfg.get("fonte") == "cripto_binance"
        )
        for caso in ("osciladores",):
            with self.subTest(caso=caso):
                classe = copy.deepcopy(monitor.CONFIG_CLASSES[classe_id])
                if caso == "liquidez":
                    classe["indicadores_criados"] = []
                    classe["indicadores_prontos"]["Liquidez"].update(periodo=20, timeframe="1mo")
                requisicoes = []

                def buscar_cache(fonte, ticker, data, preco, completo, recente, **opcoes):
                    requisicoes.append((
                        fonte, opcoes["max_barras"],
                        opcoes.get("atualizar_volume", False),
                    ))
                    completo()
                    return None

                with (
                    patch.object(monitor, "CONFIG_CLASSES", {classe_id: classe}),
                    patch.object(monitor, "obter_top_criptos_binance", return_value=[("BTCUSDT", 100, 10)]),
                    patch.object(monitor, "obter_criptos_volume_semanal", return_value=[("BTCUSDT", 20_000_000, 10, 100)]),
                    patch.object(monitor, "obter_historico_diario_cacheado", side_effect=buscar_cache),
                    patch.object(monitor, "obter_candles_binance") as candles,
                ):
                    with self.assertRaisesRegex(RuntimeError, "painel não será atualizado"):
                        monitor.coletar_e_alertar_criptos({}, "2026-12-29", "12:00")
                self.assertEqual(requisicoes, [("binance_daily_1000", 1000, False)])
                candles.assert_called_once_with("BTCUSDT", "1d", limite=1000)

    def test_unchanged_quote_reuses_cached_history(self):
        dates = pd.date_range("2026-01-01", periods=80, freq="D")
        history = pd.DataFrame(
            {"Close": range(1, 81), "Volume": [100] * 80}, index=dates
        )
        monitor.salvar_cache_historico(
            "test", "ABC", "2026-03-21", 12.34, history
        )

        result = monitor.obter_historico_diario_cacheado(
            "test",
            "ABC",
            "2026-03-21",
            12.34,
            lambda: self.fail("The full history should not be downloaded"),
            lambda: self.fail("The recent history should not be downloaded"),
        )

        self.assertEqual(len(result), 80)
        self.assertEqual(result["Close"].iloc[-1], 80)

    def test_b3_scan_does_not_force_daily_history_refresh(self):
        classe_id = next(
            chave for chave, cfg in monitor.CONFIG_CLASSES.items()
            if cfg.get("fonte") == "acoes_b3"
        )
        candidato = (
            "TEST.SA", classe_id, 10_000_000, "—", "—", "—", "—",
            "—", "—", "—", "—", "—", 10.0, None, "fundamentus_acoes",
        )
        diario = pd.DataFrame(
            {"Close": [10.0, 11.0]},
            index=pd.date_range("2026-12-28", periods=2),
        )
        with (
            patch.object(monitor, "obter_universo_b3_dinamico", return_value=[candidato]),
            patch.object(
                monitor, "obter_historico_diario_cacheado", return_value=diario
            ) as cache_historico,
            patch.object(monitor, "avaliar_ativo_mtf", return_value=None),
        ):
            monitor.coletar_e_alertar_b3({}, "2026-12-29", "12:00", True)
        cache_historico.assert_called_once()
        self.assertFalse(cache_historico.call_args.kwargs.get("atualizar_volume", False))

    def test_live_strategy_results_are_reused_until_inputs_change(self):
        datas = pd.date_range("2026-01-01", periods=100, freq="D")
        diario = pd.DataFrame({"Close": range(1, 101)}, index=datas)
        agora = datetime(2026, 4, 10, 12)
        ativas = sum(perfil["ativa"] for perfil in monitor.CFG_CONFIG["estrategias"])
        with (
            patch.object(monitor, "_obter_agora_fonte", return_value=agora),
            patch.object(
                monitor, "avaliar_estrategias", wraps=monitor.avaliar_estrategias
            ) as avaliar,
        ):
            primeira = monitor.avaliar_perfis_estrategia(
                diario, diario, "acoes_b3", ticker="TESTE"
            )
            segunda = monitor.avaliar_perfis_estrategia(
                diario, diario, "acoes_b3", ticker="TESTE"
            )
            self.assertEqual(primeira, segunda)
            self.assertEqual(avaliar.call_count, ativas)

            alterado = diario.copy()
            alterado.iloc[-1, alterado.columns.get_loc("Close")] = 102
            monitor.avaliar_perfis_estrategia(
                alterado, alterado, "acoes_b3", ticker="TESTE"
            )
            self.assertEqual(avaliar.call_count, ativas * 2)

    def test_sp500_fundamentals_are_cached_until_expiration(self):
        dados = {
            "currentPrice": 100,
            "dividendYield": 0.02,
            "revenueGrowth": 0.1,
            "returnOnEquity": 0.15,
        }
        with patch.object(monitor.yf, "Ticker") as ticker:
            ticker.return_value.info = dados
            primeira = monitor.obter_info_acao_americana("TEST")
            segunda = monitor.obter_info_acao_americana("TEST")
            self.assertEqual(primeira, segunda)
            ticker.assert_called_once_with("TEST")

            caminho = monitor.caminho_cache_info_acao_americana("TEST")
            with open(caminho, "r", encoding="utf-8") as arquivo:
                cache = json.load(arquivo)
            cache["valido_ate"] = 0
            with open(caminho, "w", encoding="utf-8") as arquivo:
                json.dump(cache, arquivo)

            monitor.obter_info_acao_americana("TEST")
            self.assertEqual(ticker.call_count, 2)

    def test_duplicate_assets_share_backtest_history_and_calculation(self):
        historico = pd.DataFrame(
            {"Close": [10.0, 11.0]}, index=pd.date_range("2026-01-01", periods=2)
        )
        registros = [
            {"Classe": "Acoes A", "Ativo": "TEST"},
            {"Classe": "Acoes B", "Ativo": "TEST"},
        ]
        classes = {
            classe: {"fonte": "acoes_b3"}
            for classe in ("Acoes A", "Acoes B")
        }
        with (
            patch.object(monitor, "CONFIG_CLASSES", classes),
            patch.object(
                monitor, "ler_cache_historico", return_value=(historico, "inalterado")
            ) as ler_cache,
            patch.object(
                monitor, "calcular_backtest_ativo", return_value={"retorno": 0.1}
            ) as calcular,
        ):
            monitor.adicionar_backtests(registros)
        ler_cache.assert_called_once()
        calcular.assert_called_once_with(historico, "acoes_b3", "TEST")
        self.assertEqual(
            registros[0]["Resultados_Backtest"],
            registros[1]["Resultados_Backtest"],
        )

    def test_volume_is_refreshed_even_when_quote_is_unchanged(self):
        dates = pd.date_range("2026-01-01", periods=80, freq="D")
        history = pd.DataFrame(
            {"Close": [12.34] * 80, "Volume": [100] * 80}, index=dates
        )
        monitor.salvar_cache_historico(
            "test", "ABC", "2026-03-21", 12.34, history
        )
        recent = history.tail(1).copy()
        recent["Volume"] = 200
        result = monitor.obter_historico_diario_cacheado(
            "test", "ABC", "2026-03-21", 12.34,
            lambda: self.fail("Existing history should not use a full download"),
            lambda: recent,
            atualizar_volume=True,
        )
        self.assertEqual(result["Volume"].iloc[-1], 200)

    def test_changed_quote_fetches_recent_data_and_merges(self):
        dates = pd.date_range("2026-01-01", periods=80, freq="D")
        history = pd.DataFrame(
            {"Close": range(1, 81), "Volume": [100] * 80}, index=dates
        )
        monitor.salvar_cache_historico(
            "test", "ABC", "2026-03-21", 12.34, history
        )
        recent = pd.DataFrame(
            {"Close": [81], "Volume": [200]},
            index=pd.DatetimeIndex([dates[-1] + pd.Timedelta(days=1)]),
        )

        result = monitor.obter_historico_diario_cacheado(
            "test",
            "ABC",
            "2026-03-21",
            12.35,
            lambda: self.fail("Existing history should use a short refresh"),
            lambda: recent,
        )

        self.assertEqual(len(result), 81)
        self.assertEqual(result["Close"].iloc[-1], 81)

    def test_failed_history_is_backed_off(self):
        monitor.salvar_cache_historico(
            "test", "BAD", "2026-03-21", None, None,
            datetime.now(timezone.utc).timestamp() + 3600,
        )

        result = monitor.obter_historico_diario_cacheado(
            "test",
            "BAD",
            "2026-03-21",
            None,
            lambda: self.fail("Cached failures should be backed off"),
            lambda: self.fail("Cached failures should be backed off"),
        )

        self.assertIsNone(result)

    def test_missing_and_short_histories_are_not_repeated_when_price_changes(self):
        for nome, dados in (
            ("AUSENTE", pd.DataFrame()),
            ("CURTO", pd.DataFrame({"Close": range(10)})),
        ):
            with self.subTest(ticker=nome):
                buscar = Mock(return_value=dados)
                self.assertIsNone(monitor.obter_historico_diario_cacheado(
                    "b3", nome, "2026-12-29", 10, buscar, buscar
                ))
                self.assertIsNone(monitor.obter_historico_diario_cacheado(
                    "b3", nome, "2026-12-30", 11, buscar, buscar
                ))
                buscar.assert_called_once()
                self.assertEqual(
                    monitor.ler_cache_historico("b3", nome, "2026-12-30", None, somente_falha=True)[1],
                    "falha_cacheada",
                )

    def test_history_retry_period_is_configurable_and_validated(self):
        config = copy.deepcopy(monitor.CFG_CONFIG)
        config["cache_mercado"]["dias_sem_historico"] = 0
        with self.assertRaises(ValueError):
            monitor.validar_configuracao(config)
        with patch.dict(monitor.CFG_CACHE_MERCADO, {"dias_sem_historico": 42}):
            antes = datetime.now(timezone.utc).timestamp()
            monitor.obter_historico_diario_cacheado(
                "b3", "PRAZO", "2026-12-29", 10,
                lambda: pd.DataFrame(), lambda: pd.DataFrame(),
            )
        with open(monitor.caminho_cache_historico("b3", "PRAZO"), encoding="utf-8") as arquivo:
            falha_ate = json.load(arquivo)["falha_ate"]
        self.assertGreaterEqual(falha_ate, antes + 42 * 86400)
        self.assertLess(falha_ate, antes + 42 * 86400 + 60)

    def test_history_backoff_expires_so_a_temporary_failure_can_recover(self):
        monitor.salvar_cache_historico(
            "b3", "TESTE", "2026-12-29", 10, None,
            datetime.now(timezone.utc).timestamp() - 1,
            motivo_falha="sem_historico",
        )
        history = pd.DataFrame(
            {"Close": range(1, 81)},
            index=pd.date_range("2026-01-01", periods=80),
        )
        buscar = Mock(return_value=history)
        resultado = monitor.obter_historico_diario_cacheado(
            "b3", "TESTE", "2026-12-30", 11, buscar, buscar
        )
        self.assertEqual(len(resultado), 80)
        buscar.assert_called_once()

    def test_sp500_skips_fundamentals_for_quarantined_history(self):
        classe = {
            "fonte": "acoes_sp500", "top_n": 10, "ranking": [],
            "indicadores_prontos": {}, "indicadores_criados": [],
        }
        with (
            patch.object(monitor, "CONFIG_CLASSES", {"Teste": classe}),
            patch.object(monitor, "datetime", wraps=datetime) as relogio,
            patch.object(monitor, "obter_constituintes_sp500", return_value=["INVALIDO"]),
            patch.object(monitor, "ler_cache_historico", return_value=(None, "falha_cacheada")),
            patch.object(monitor, "obter_info_acao_americana") as fundamentos,
        ):
            relogio.now.return_value = datetime(2026, 12, 29, 12, 0)
            self.assertEqual(monitor.coletar_e_alertar_acoes_americanas({}, "2026-12-29", "12:00"), [])
        fundamentos.assert_not_called()

    def test_selic_uses_bcb_date_range_and_ignores_future_values(self):
        hoje = datetime.now().date()
        resposta = Mock()
        resposta.json.return_value = [
            {"data": (hoje - timedelta(days=30)).strftime("%d/%m/%Y"), "valor": "15.00"},
            {"data": hoje.strftime("%d/%m/%Y"), "valor": "13.75"},
            {"data": (hoje + timedelta(days=1)).strftime("%d/%m/%Y"), "valor": "10.00"},
        ]
        url = monitor.CFG_MACRO["indicadores_juros"]["selic"]["url"]
        with patch.object(monitor.requests, "get", return_value=resposta) as requisicao:
            resultado = monitor.buscar_taxa_bcb(url)
        self.assertNotIn("/ultimos/", url)
        self.assertEqual(requisicao.call_args.kwargs["params"]["dataFinal"], hoje.strftime("%d/%m/%Y"))
        self.assertEqual(resultado, {
            "valor": 13.75, "data_referencia": hoje.isoformat(), "direcao": "em queda",
            "valor_12m": 15.0, "tendencia_12m": "em queda",
        })

    def test_resposta_do_ciclo_de_juros_considera_o_longo_prazo(self):
        indicador = {
            "rotulo": "Selic", "unidade": "% a.a.", "valor": 13.75,
            "data_referencia": "2027-01-02", "direcao": "em queda",
            "valor_12m": 12.0, "tendencia_12m": "em alta",
        }
        self.assertTrue(monitor.responder_ciclo_juros(indicador).startswith("NÃO — juros em alta"))
        indicador.update(valor_12m=15.0, tendencia_12m="em queda")
        self.assertTrue(monitor.responder_ciclo_juros(indicador).startswith("SIM"))

    def test_ativacao_do_gatilho_guarda_inicio_e_fim(self):
        historico = {}
        perfil = {"id": "p", "revisao": "1"}
        resultado = {"compra": True}
        monitor.registrar_ativacao(historico, perfil, "FII:A", resultado, "2027-01-02T10:00")
        monitor.registrar_ativacao(historico, perfil, "FII:A", resultado, "2027-01-02T11:00")
        self.assertEqual(resultado["ativado_em"], "2027-01-02T10:00")
        resultado = {"compra": False}
        monitor.registrar_ativacao(historico, perfil, "FII:A", resultado, "2027-01-02T12:00")
        self.assertEqual(resultado["desativado_em"], "2027-01-02T12:00")
        resultado = {"compra": True}
        monitor.registrar_ativacao(historico, perfil, "FII:A", resultado, "2027-01-03T10:00")
        self.assertEqual(resultado["ativado_em"], "2027-01-03T10:00")
        monitor.descartar_sinais(historico, "FII:A", "2027-01-03T11:00")
        self.assertEqual(historico["ATIVACOES"]["p"]["FII:A"]["desativado_em"], "2027-01-03T11:00")

    def test_weekly_binance_history_is_reused(self):
        history = pd.DataFrame(
            {"Close": [1.0, 2.0]},
            index=pd.to_datetime(["2026-03-01", "2026-03-08"]),
        )
        with patch.object(
            monitor, "obter_candles_binance", return_value=history
        ) as fetch:
            monitor.obter_candles_semanais_cacheados("ABCUSDT")
            monitor.obter_candles_semanais_cacheados("ABCUSDT")

        fetch.assert_called_once_with("ABCUSDT", "1w", limite=250)

    def test_all_crypto_processing_failures_prevent_empty_panel_success(self):
        with (
            patch.object(
                monitor,
                "obter_top_criptos_binance",
                return_value=[("BTCUSDT", 1000.0, 50000.0)],
            ),
            patch.object(monitor, "obter_criptos_volume_semanal", return_value=[("BTCUSDT", 20_000_000, 50000, 1000)]),
            patch.object(
                monitor,
                "obter_historico_diario_cacheado",
                side_effect=RuntimeError("falha simulada"),
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "painel não será atualizado"):
                monitor.coletar_e_alertar_criptos({}, "2026-12-29", "00:00")

    def test_all_b3_processing_failures_prevent_empty_panel_success(self):
        classe_id = next(
            classe
            for classe, config in monitor.CONFIG_CLASSES.items()
            if config.get("fonte") == "acoes_b3"
        )
        candidato = (
            "ABC.SA", classe_id, 1000, "—", "—", "—", "—",
            "—", "—", "—", "—", "—", 100.0, None, "fundamentus_acoes",
        )
        with (
            patch.object(
                monitor,
                "obter_universo_b3_dinamico",
                return_value=[candidato],
            ),
            patch.object(
                monitor,
                "obter_historico_diario_cacheado",
                side_effect=RuntimeError("falha simulada"),
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "painel não será atualizado"):
                monitor.coletar_e_alertar_b3({}, "2026-12-29", "12:00", True)

    def test_unavailable_histories_do_not_publish_an_empty_panel(self):
        classe_id = next(
            classe for classe, config in monitor.CONFIG_CLASSES.items()
            if config.get("fonte") == "acoes_b3"
        )
        candidato = (
            "ABC.SA", classe_id, 0, "—", "—", "—", "—",
            "—", "—", "—", "—", "—", 10.0, None, "fundamentus_acoes",
        )
        with (
            patch.object(monitor, "obter_universo_b3_dinamico", return_value=[candidato]),
            patch.object(monitor, "obter_historico_diario_cacheado", return_value=None),
        ):
            with self.assertRaisesRegex(RuntimeError, "painel não será atualizado"):
                monitor.coletar_e_alertar_b3({}, "2026-12-29", "12:00", True)

    def test_b3_keeps_alerted_and_waiting_assets_outside_top_n(self):
        classe_id = next(
            classe for classe, config in monitor.CONFIG_CLASSES.items()
            if config.get("fonte") == "acoes_b3"
        )
        classe = {**monitor.CONFIG_CLASSES[classe_id], "top_n": 1}
        rotulos = monitor.CFG_SINAIS_ENTRADA["rotulos"]
        statuses = {
            "PRIMEIRO": rotulos["sem_sinal"],
            "TOTS3": rotulos["compra_mtf"],
            "ESPERA": rotulos["aguardando_gatilho"],
            "OUTRO": rotulos["sem_sinal"],
        }
        candidatos = [
            (f"{ticker}.SA", classe_id, 0, "—", "—", "—", "—",
             "—", "—", "—", "—", "—", 10.0, None, "fundamentus_acoes")
            for ticker in statuses
        ]
        historico = pd.DataFrame(
            {"Close": [10.0] * 80, "Volume": [100.0] * 80},
            index=pd.date_range(end="2026-12-29", periods=80),
        )

        def avaliar(_sem, _dia, info, *_args, **_kwargs):
            return {
                "Classe": classe_id,
                "Ativo": info["nome"],
                "Status": statuses[info["nome"]],
            }

        with (
            patch.object(monitor, "CONFIG_CLASSES", {classe_id: classe}),
            patch.object(monitor, "obter_universo_b3_dinamico", return_value=candidatos),
            patch.object(monitor, "obter_historico_diario_cacheado", return_value=historico),
            patch.object(monitor, "avaliar_ativo_mtf", side_effect=avaliar),
        ):
            resultado = monitor.coletar_e_alertar_b3({}, "2026-12-29", "12:00", True)
        self.assertEqual([item["Ativo"] for item in resultado], ["PRIMEIRO", "TOTS3", "ESPERA", "OUTRO"])

    def test_closed_b3_uses_empty_cache_without_scanning(self):
        original_cwd = os.getcwd()
        try:
            os.chdir(self.temp_dir.name)
            classes = {
                key for key, cfg in monitor.CONFIG_CLASSES.items()
                if cfg.get("fonte") in ("acoes_b3", "fii_b3", "etf_b3")
            }
            required = monitor.colunas_obrigatorias_cache(classes)
            self.assertIn("Tipo_FII", required)
            pd.DataFrame(columns=sorted(required)).to_csv(
                "painel_mercado.csv", index=False
            )
            with patch.object(
                monitor,
                "obter_universo_b3_dinamico",
                side_effect=AssertionError("Closed market must not scan"),
            ):
                self.assertEqual(
                    monitor.coletar_e_alertar_b3(
                        {}, "2026-03-21", "00:00", False,
                        {"hash": monitor.hash_busca(monitor.CFG_CONFIG, monitor.AGENTE.config)},
                    ),
                    [],
                )
        finally:
            os.chdir(original_cwd)

    def test_closed_b3_rechecks_missing_class_without_alerts(self):
        classes = {
            nome: monitor.CONFIG_CLASSES[nome] for nome in ("Crescimento", "Dividendos")
        }
        candidato = (
            "TEST3.SA", "Dividendos", 100_000, "5%", "10", "1", "—",
            "—", "12%", "—", "—", "—", 10.0, None, "fundamentus_acoes",
        )
        diario = pd.DataFrame(
            {"Close": [10.0, 11.0]}, index=pd.date_range("2026-12-30", periods=2)
        )
        historico = {"ALERTAS_ESTRATEGIAS": {"estrategia": {"ativo": ["1"]}}}
        original = copy.deepcopy(historico)
        estado = {"hash": "configuracao-antiga"}

        def avaliar(_sem, _dia, info, historico_teste, *_args, **kwargs):
            historico_teste.clear()
            self.assertFalse(kwargs["permitir_alerta_fechamento"])
            return {
                "Classe": info["classe"], "Ativo": info["nome"],
                "Status": "compra", "Resultados_Estrategias": "[1]",
            }

        with (
            patch.object(monitor, "CONFIG_CLASSES", classes),
            patch.object(monitor, "janela_alerta_fechamento", return_value=False),
            patch.object(monitor, "carregar_registros_cache_painel", return_value=[
                {"Classe": "Crescimento", "Ativo": "ANTIGO"}
            ]),
            patch.object(monitor, "obter_universo_b3_dinamico", return_value=[candidato]),
            patch.object(monitor, "obter_historico_diario_cacheado", return_value=diario),
            patch.object(monitor, "avaliar_ativo_mtf", side_effect=avaliar) as avaliacao,
        ):
            resultado = monitor.coletar_e_alertar_b3(
                historico, "2027-01-02", "09:00", False, estado
            )
        self.assertFalse(avaliacao.call_args.args[6])
        self.assertEqual(historico, original)
        self.assertEqual(resultado[0]["Ativo"], "ANTIGO")
        self.assertEqual(resultado[1]["Classe"], "Dividendos")
        self.assertEqual(resultado[1]["Status"], "compra")
        self.assertEqual(resultado[1]["Resultados_Estrategias"], "[1]")
        self.assertEqual(estado["hash"], monitor.hash_busca(monitor.CFG_CONFIG, monitor.AGENTE.config))

    def test_closed_b3_reevaluates_stale_panel_and_keeps_only_failed_assets_stale(self):
        classes = {"Dividendos": monitor.CONFIG_CLASSES["Dividendos"]}
        candidatos = [
            (f"{nome}.SA", "Dividendos", 100_000, "—", "—", "—", "—", "—",
             "—", "—", "—", "—", 10.0, None, "fundamentus_acoes")
            for nome in ("OK3", "FALHA3")
        ]
        diario = pd.DataFrame(
            {"Close": [10.0, 11.0]}, index=pd.date_range("2026-12-30", periods=2)
        )
        velhos = [
            {"Classe": "Dividendos", "Ativo": nome, "Status": "Dados desatualizados"}
            for nome in ("OK3", "FALHA3")
        ]
        with (
            patch.object(monitor, "CONFIG_CLASSES", classes),
            patch.object(monitor, "janela_alerta_fechamento", return_value=False),
            patch.object(monitor, "carregar_registros_cache_painel", return_value=velhos),
            patch.object(monitor, "carregar_registros_desatualizados", return_value=velhos),
            patch.object(monitor, "obter_universo_b3_dinamico", return_value=candidatos),
            patch.object(monitor, "obter_historico_diario_cacheado", side_effect=[diario, None]),
            patch.object(monitor, "avaliar_ativo_mtf", return_value={
                "Classe": "Dividendos", "Ativo": "OK3", "Status": "compra",
            }),
        ):
            resultado = monitor.coletar_e_alertar_b3(
                {}, "2027-01-02", "09:00", False,
                {"hash": monitor.hash_busca(monitor.CFG_CONFIG, monitor.AGENTE.config)},
            )
        self.assertEqual(
            [(item["Ativo"], item["Status"]) for item in resultado],
            [("OK3", "compra"), ("FALHA3", "Dados desatualizados")],
        )

    def test_closed_b3_empty_recheck_is_not_repeated_for_same_filters(self):
        classes = {"Dividendos": monitor.CONFIG_CLASSES["Dividendos"]}
        estado = {"hash": "antigo"}
        with (
            patch.object(monitor, "CONFIG_CLASSES", classes),
            patch.object(monitor, "janela_alerta_fechamento", return_value=False),
            patch.object(monitor, "carregar_registros_cache_painel", return_value=[]),
            patch.object(monitor, "obter_universo_b3_dinamico", return_value=[]) as buscar,
        ):
            for _ in range(2):
                self.assertEqual(
                    monitor.coletar_e_alertar_b3({}, "2027-01-02", "09:00", False, estado),
                    [],
                )
        buscar.assert_called_once()

    def test_incomplete_closed_b3_recheck_is_not_marked_complete(self):
        classes = {
            nome: monitor.CONFIG_CLASSES[nome] for nome in ("Crescimento", "Dividendos")
        }
        candidatos = [
            (f"{nome}.SA", nome, 100_000, "—", "—", "—", "—", "—",
             "—", "—", "—", "—", 10.0, None, "fundamentus_acoes")
            for nome in classes
        ]
        diario = pd.DataFrame(
            {"Close": [10.0, 11.0]}, index=pd.date_range("2026-12-30", periods=2)
        )
        estado = {"hash": "antigo"}
        with (
            patch.object(monitor, "CONFIG_CLASSES", classes),
            patch.object(monitor, "janela_alerta_fechamento", return_value=False),
            patch.object(monitor, "carregar_registros_cache_painel", return_value=[]),
            patch.object(monitor, "obter_universo_b3_dinamico", return_value=candidatos),
            patch.object(monitor, "obter_historico_diario_cacheado", side_effect=[diario, None]),
            patch.object(monitor, "avaliar_ativo_mtf", return_value=None),
        ):
            monitor.coletar_e_alertar_b3({}, "2027-01-02", "09:00", False, estado)
        self.assertEqual(estado["hash"], "antigo")

    def test_b3_evaluation_hash_is_persisted_with_panel(self):
        diretorio = self.temp_dir.name
        for nome in ("painel_mercado.csv", "painel_mercado.md"):
            with open(os.path.join(diretorio, nome), "w", encoding="utf-8") as arquivo:
                arquivo.write("painel")
        painel_cache.registrar_painel(monitor.CFG_CONFIG, diretorio, "hash-b3")
        with open(os.path.join(diretorio, "estado_painel.json"), encoding="utf-8") as arquivo:
            self.assertEqual(json.load(arquivo)["hash_avaliacao_b3"], "hash-b3")


if __name__ == "__main__":
    unittest.main()
