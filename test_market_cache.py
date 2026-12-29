import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import pandas as pd

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("CHAT_ID", "0")

import monitor_mercado as monitor


class MarketCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_cache_dir = monitor.DIR_CACHE_MERCADO
        monitor.DIR_CACHE_MERCADO = self.temp_dir.name

    def tearDown(self):
        monitor.DIR_CACHE_MERCADO = self.original_cache_dir
        self.temp_dir.cleanup()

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
            patch.object(
                monitor,
                "obter_historico_diario_cacheado",
                side_effect=NameError("classificar_oportunidade"),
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
            "—", "—", "—", "—", 100.0,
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
                side_effect=NameError("classificar_oportunidade"),
            ),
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
             "—", "—", "—", "—", 10.0)
            for ticker in statuses
        ]
        historico = pd.DataFrame(
            {"Close": [10.0] * 80, "Volume": [100.0] * 80},
            index=pd.date_range(end="2026-12-29", periods=80),
        )

        def avaliar(_sem, _dia, info, *_args):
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
        self.assertEqual([item["Ativo"] for item in resultado], ["PRIMEIRO", "TOTS3", "ESPERA"])

    def test_closed_b3_uses_empty_cache_without_scanning(self):
        original_cwd = os.getcwd()
        try:
            os.chdir(self.temp_dir.name)
            classes = {
                key for key, cfg in monitor.CONFIG_CLASSES.items()
                if cfg.get("fonte") in ("acoes_b3", "fii_b3", "etf_b3")
            }
            required = monitor.colunas_obrigatorias_cache(classes)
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
                        {}, "2026-03-21", "00:00", False
                    ),
                    [],
                )
        finally:
            os.chdir(original_cwd)


if __name__ == "__main__":
    unittest.main()
