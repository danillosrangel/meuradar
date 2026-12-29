import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import pandas as pd

os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("CHAT_ID", "0")

import monitor_mercado as monitor


class SignalMtfTests(unittest.TestCase):
    def setUp(self):
        self.classe_id = next(
            classe
            for classe, config in monitor.CONFIG_CLASSES.items()
            if config.get("fonte") == "cripto_binance"
        )
        self.diario = {
            "rsi_atual": 60.0,
            "rsi_anterior": 55.0,
            "rsi_media_atual": 50.0,
            "k_atual": 30.0,
            "k_anterior": 25.0,
            "d_atual": 20.0,
            "d_anterior": 25.0,
        }
        self.semanal = {
            "rsi_atual": 52.0,
            "k_atual": 30.0,
            "k_anterior": 35.0,
            "d_atual": 32.0,
            "d_anterior": 35.0,
        }
        self.mensal = {
            "rsi_atual": 55.0,
            "k_atual": 40.0,
            "k_anterior": 42.0,
            "d_atual": 41.0,
            "d_anterior": 42.0,
        }
        self.daily_series = pd.Series(
            range(40), index=pd.date_range("2026-01-01", periods=40, freq="D")
        )
        self.weekly_series = pd.Series(
            range(200),
            index=pd.date_range("2022-01-07", periods=200, freq="W-FRI"),
        )
        self.monthly_series = pd.Series(
            range(36), index=pd.date_range("2023-01-31", periods=36, freq="ME")
        )
        self.metricas = {
            len(self.daily_series): self.diario,
            len(self.weekly_series): self.semanal,
            len(self.monthly_series): self.mensal,
        }
        for name, state in (
            ("daily_series", self.daily_series),
            ("weekly_series", self.weekly_series),
            ("monthly_series", self.monthly_series),
        ):
            self.metricas[len(getattr(self, name))]["rsi_serie"] = getattr(
                self, name
            )

    def avaliar(self, preco=100.0, divergencia=None, gatilho_k_maximo=None):
        series = {
            "1d": self.daily_series,
            "1wk": self.weekly_series,
            "1mo": self.monthly_series,
        }

        def selecionar_fechamentos(_sem, _dia, timeframe, _fonte, _agora):
            return series[timeframe]

        def selecionar_metricas(serie):
            return self.metricas[len(serie)]

        ema_periodo = monitor.CFG_SINAIS_ENTRADA[
            "estrutura_mensal"
        ]["ema200_semanal_periodo"]

        class EmaFixa:
            def __init__(self, close, window):
                if window != ema_periodo:
                    raise AssertionError("Unexpected EMA period")
                self.close = close

            def ema_indicator(self):
                return pd.Series(100.0, index=self.close.index)

        config_gatilho = monitor.CFG_SINAIS_ENTRADA["gatilho_diario"]
        valor_anterior = config_gatilho["srsi_k_maximo"]
        if gatilho_k_maximo is not None:
            config_gatilho["srsi_k_maximo"] = gatilho_k_maximo
        try:
            with (
                patch.object(
                    monitor,
                    "obter_fechamentos_sinal",
                    side_effect=selecionar_fechamentos,
                ),
                patch.object(
                    monitor,
                    "calcular_metricas_sinal",
                    side_effect=selecionar_metricas,
                ),
                patch.object(
                    monitor,
                    "detectar_divergencia_alta",
                    return_value=divergencia,
                ),
                patch.object(monitor, "EMAIndicator", EmaFixa),
            ):
                return monitor.avaliar_sinal_entrada(
                    pd.DataFrame(),
                    pd.DataFrame({"Close": [preco]}),
                    self.classe_id,
                    datetime(2026, 12, 29, tzinfo=timezone.utc),
                )
        finally:
            config_gatilho["srsi_k_maximo"] = valor_anterior

    def test_monthly_and_weekly_boundaries_allow_exact_daily_cross(self):
        self.mensal["rsi_atual"] = 50.0
        self.semanal["rsi_atual"] = 45.0
        self.diario.update(
            k_anterior=25.0,
            d_anterior=25.0,
            k_atual=45.0,
            d_atual=40.0,
        )

        columns, explanation = self.avaliar()

        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["compra_mtf"],
        )
        self.assertIn("RSI diário 60,0 > sua média de 50,0", explanation)

    def test_monthly_rsi_below_50_needs_full_ema_discount(self):
        self.mensal["rsi_atual"] = 49.0
        self.semanal["rsi_atual"] = 60.0

        columns, _ = self.avaliar(preco=85.0)
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["compra_mtf"],
        )

        columns, _ = self.avaliar(preco=85.01)
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"],
        )

    def test_monthly_closes_use_daily_data_when_enough_history_exists(self):
        dates = pd.date_range("2024-01-01", periods=600, freq="D")
        daily = pd.DataFrame({"Close": range(600)}, index=dates)
        weekly = daily.resample("W-FRI").last()

        result = monitor.obter_fechamentos_sinal(
            weekly,
            daily,
            "1mo",
            "cripto_binance",
            datetime(2026, 12, 29, tzinfo=timezone.utc),
        )

        expected = daily["Close"].resample("ME").last()
        pd.testing.assert_series_equal(result, expected)

    def test_monthly_closes_fall_back_to_weekly_history_when_daily_is_short(self):
        dates = pd.date_range("2026-01-01", periods=250, freq="D")
        daily = pd.DataFrame({"Close": range(250)}, index=dates)
        weekly = pd.Series(
            range(200),
            index=pd.date_range("2022-01-07", periods=200, freq="W-FRI"),
            name="Close",
        )
        weekly_frame = weekly.to_frame()

        result = monitor.obter_fechamentos_sinal(
            weekly_frame,
            daily,
            "1mo",
            "cripto_binance",
            datetime(2026, 12, 29, tzinfo=timezone.utc),
        )

        expected = weekly.resample("ME").last()
        pd.testing.assert_series_equal(result, expected)

    def test_weekly_divergence_or_low_stoch_rsi_opens_opportunity_window(self):
        self.semanal["rsi_atual"] = 40.0
        self.semanal["k_atual"] = 26.0

        columns, _ = self.avaliar(divergencia="Clássica (Exaustão)")
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["compra_mtf"],
        )

        columns, _ = self.avaliar()
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"],
        )

        self.semanal["k_atual"] = 25.0
        columns, _ = self.avaliar()
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["compra_mtf"],
        )

    def test_daily_cross_rsi_confirmation_and_overbought_guard(self):
        self.diario["k_anterior"] = 26.0
        columns, _ = self.avaliar()
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"],
        )

        self.diario.update(k_anterior=25.0, k_atual=46.0)
        columns, _ = self.avaliar()
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"],
        )

        self.diario.update(k_atual=30.0, rsi_atual=50.0, rsi_media_atual=50.0)
        columns, _ = self.avaliar()
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"],
        )

        self.diario.update(k_atual=80.0, rsi_atual=60.0, rsi_media_atual=50.0)
        columns, _ = self.avaliar(gatilho_k_maximo=90.0)
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"],
        )


if __name__ == "__main__":
    unittest.main()
