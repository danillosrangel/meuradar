import os
import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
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

    def avaliar(self, preco=100.0, divergencias=None):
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
                side_effect=divergencias or (None, None, None),
            ),
            patch.object(monitor, "EMAIndicator", EmaFixa),
        ):
            return monitor.avaliar_sinal_entrada(
                pd.DataFrame(),
                pd.DataFrame({"Close": [preco]}),
                self.classe_id,
                datetime(2026, 12, 29, tzinfo=timezone.utc),
            )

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
        self.assertIn("RSI 60,0 > média 50,0", explanation)

    def test_monthly_structure_accepts_divergence_or_full_ema_discount(self):
        self.mensal["rsi_atual"] = 49.0

        columns, _ = self.avaliar(divergencias=("Clássica", None, None))
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["compra_mtf"],
        )
        self.assertIn("Div. 1M", columns["Qualidade_MTF"])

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

    def test_daily_divergence_only_uses_closed_candles(self):
        daily = pd.Series(
            [10.0, 11.0],
            index=pd.to_datetime(["2026-12-28", "2026-12-29"]),
        )

        in_session = monitor.obter_fechamentos_diarios_confirmados(
            daily,
            "acoes_b3",
            datetime(
                2026, 12, 29, 10, 0,
                tzinfo=ZoneInfo("America/Sao_Paulo"),
            ),
        )
        after_close = monitor.obter_fechamentos_diarios_confirmados(
            daily,
            "acoes_b3",
            datetime(
                2026, 12, 29, 19, 0,
                tzinfo=ZoneInfo("America/Sao_Paulo"),
            ),
        )

        self.assertEqual(len(in_session), 1)
        self.assertEqual(len(after_close), 2)

    def test_quality_classification_prioritizes_divergence_confluence(self):
        rotulos = monitor.CFG_SINAIS_ENTRADA[
            "classificacao_qualidade"
        ]["rotulos"]

        self.assertEqual(
            monitor.classificar_oportunidade(
                "Clássica", "Oculta", None, 20, 60, 40
            ),
            rotulos["confluencia_maxima"],
        )
        self.assertEqual(
            monitor.classificar_oportunidade(
                None, "Clássica", "Oculta", 20, 60, 40
            ),
            rotulos["confluencia_maxima"],
        )
        self.assertEqual(
            monitor.classificar_oportunidade(
                "Clássica", None, None, 20, 60, 40
            ),
            f"{rotulos['aporte_ouro']} (Div. 1M)",
        )
        self.assertEqual(
            monitor.classificar_oportunidade(
                None, None, "Oculta", -10, 60, 40
            ),
            f"{rotulos['desconto_profundo']} + Div. 1D",
        )
        self.assertEqual(
            monitor.classificar_oportunidade(
                None, None, "Oculta", 5, 60, 40
            ),
            f"{rotulos['aporte_forte']} + Div. 1D",
        )
        self.assertEqual(
            monitor.classificar_oportunidade(
                None, None, None, 20, 35, 40
            ),
            rotulos["desconto_profundo"],
        )

    def test_divergence_detector_uses_classic_and_hidden_rsi_limits(self):
        prices = [15, 14, 13, 12, 10, 11, 12, 13, 14, 12, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18]

        def detectar(preco_segundo_fundo, rsi_primeiro, rsi_segundo):
            prices_for_test = prices.copy()
            prices_for_test[10] = preco_segundo_fundo
            if preco_segundo_fundo > prices_for_test[4]:
                prices_for_test[11] = preco_segundo_fundo + 1
                prices_for_test[12:] = range(preco_segundo_fundo + 2, preco_segundo_fundo + 10)
            rsi = [50.0] * len(prices_for_test)
            rsi[4] = rsi_primeiro
            rsi[10] = rsi_segundo
            return monitor.detectar_divergencia_alta(
                pd.DataFrame({"Close": prices_for_test, "rsi": rsi}),
                janela=18,
                ordem=1,
                recencia_max_periodos=10,
                distancia_min_periodos=3,
                coluna_oscilador="rsi",
                rsi_classica_max=40,
                rsi_oculta_max=55,
                tipos_aceitos=["classica", "oculta"],
            )

        self.assertEqual(detectar(9, 40, 45), "Clássica")
        self.assertIsNone(detectar(9, 41, 45))
        self.assertEqual(detectar(11, 60, 55), "Oculta")
        self.assertIsNone(detectar(11, 60, 56))

    def test_daily_divergence_can_trigger_without_cross_but_never_above_top_limit(self):
        self.diario.update(
            k_anterior=26.0,
            d_anterior=25.0,
            k_atual=30.0,
            d_atual=35.0,
            rsi_atual=45.0,
            rsi_media_atual=50.0,
        )

        columns, explanation = self.avaliar(
            divergencias=(None, "Clássica", "Oculta")
        )
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["compra_mtf"],
        )
        self.assertIn("CONFLUÊNCIA MÁXIMA", columns["Qualidade_MTF"])
        self.assertIn("divergência altista diária confirmada (Oculta)", explanation)

        self.mensal["rsi_atual"] = 49.0
        columns, _ = self.avaliar(
            divergencias=(None, "Clássica", "Oculta")
        )
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"],
        )

        self.mensal["rsi_atual"] = 55.0
        self.diario["k_atual"] = 80.0
        columns, _ = self.avaliar(
            divergencias=(None, "Clássica", "Oculta")
        )
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"],
        )

    def test_quality_thresholds_and_cross_gates_control_signals(self):
        self.semanal.update(rsi_atual=40.0, k_atual=21.0)
        columns, _ = self.avaliar(preco=110.0)
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"],
        )

        columns, _ = self.avaliar(
            preco=110.0, divergencias=(None, "Clássica", None)
        )
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["compra_mtf"],
        )

        self.semanal["rsi_atual"] = 52.0
        self.semanal["k_atual"] = 20.0
        columns, _ = self.avaliar(preco=110.0)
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
        columns, _ = self.avaliar(
            divergencias=(None, None, "Clássica")
        )
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"],
        )


if __name__ == "__main__":
    unittest.main()
