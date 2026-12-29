import os
import tempfile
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
            "rsi_atual": 35.0,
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
            patch.object(monitor, "detectar_divergencia_baixa", return_value=None),
        ):
            return monitor.avaliar_sinal_entrada(
                pd.DataFrame(),
                pd.DataFrame({"Close": [preco]}),
                self.classe_id,
                datetime(2026, 12, 29, tzinfo=timezone.utc),
            )

    def test_monthly_and_weekly_boundaries_allow_exact_daily_cross(self):
        self.mensal["rsi_atual"] = 50.0
        self.semanal["rsi_atual"] = 35.0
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

    def test_monthly_structure_accepts_rsi_or_divergence_only(self):
        self.mensal["rsi_atual"] = 49.0

        columns, _ = self.avaliar(divergencias=("Clássica", None, None))
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["compra_mtf"],
        )

        columns, _ = self.avaliar()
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

    def test_signal_exposes_monthly_stochrsi_without_ema_quality(self):
        columns, _ = self.avaliar()

        self.assertIn("SRSI_K_Mes", columns)
        self.assertIn("SRSI_D_Mes", columns)
        self.assertNotIn("EMA200_Sem", columns)
        self.assertNotIn("Desconto_EMA200_Sem", columns)
        self.assertNotIn("Qualidade_MTF", columns)

    def test_weekly_opportunity_uses_rsi_srsi_or_accepted_divergence(self):
        self.semanal.update(rsi_atual=36.0, k_atual=21.0)
        columns, _ = self.avaliar()
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"],
        )

        columns, _ = self.avaliar(divergencias=(None, "Clássica", None))
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["compra_mtf"],
        )

        self.semanal.update(rsi_atual=52.0, k_atual=20.0)
        columns, _ = self.avaliar()
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["compra_mtf"],
        )

    def test_indicator_visual_bands_are_configured(self):
        faixa_rsi = monitor.obter_faixa_visual_sinal("RSI", 30.0)
        faixa_srsi = monitor.obter_faixa_visual_sinal("SRSI", 80.0)
        celula = monitor.formatar_valor_sinal_markdown(
            "RSI",
            monitor.CFG_SINAIS_ENTRADA["colunas"]["RSI_Mes"],
            55.0,
        )

        self.assertEqual(faixa_rsi["rotulo"], "sobrevendido")
        self.assertEqual(faixa_srsi["rotulo"], "faixa intermediária")
        self.assertIn("🟢 55.0", celula)
        self.assertIn("title=", celula)
        self.assertIn("Exemplo:", celula)

    def test_crosses_use_the_current_and_previous_k_and_d(self):
        self.assertEqual(monitor.detectar_cruzamento_srsi(20, 20, 30, 25), "alta")
        self.assertEqual(monitor.detectar_cruzamento_srsi(30, 30, 20, 25), "baixa")
        self.assertIsNone(monitor.detectar_cruzamento_srsi(30, 20, 35, 25))
        self.assertIsNone(monitor.detectar_cruzamento_srsi(float("nan"), 20, 30, 25))

    def test_created_srsi_records_both_cross_directions_without_changing_values(self):
        cfg = {"indicadores_criados": [
            {"id": "srsi_1", "tipo": "SRSI", "periodo": 14, "timeframe": "1wk"},
            {"id": "srsi_2", "tipo": "SRSI", "periodo": 14, "timeframe": "1d"},
        ]}
        semanal = pd.DataFrame({"Close": range(40)})
        diario = pd.DataFrame({"Close": range(40)})
        with patch.object(monitor, "StochRSIIndicator") as stoch:
            stoch.return_value.stochrsi_k.side_effect = [
                pd.Series([0.2, 0.3]), pd.Series([0.3, 0.2]),
            ]
            stoch.return_value.stochrsi_d.side_effect = [
                pd.Series([0.2, 0.25]), pd.Series([0.3, 0.25]),
            ]
            valores, aprovados, cruzamentos = monitor.calcular_indicadores_criados(
                semanal, diario, cfg, 100
            )
        self.assertTrue(aprovados)
        self.assertEqual(valores, {"srsi_1": 30.0, "srsi_2": 20.0})
        self.assertEqual(cruzamentos, {"srsi_1": "alta@0", "srsi_2": "baixa@0"})

    def test_latest_cross_is_shown_after_the_crossing_candle(self):
        k = pd.Series([20.0, 30.0, 35.0, 38.0])
        d = pd.Series([25.0, 25.0, 26.0, 27.0])
        cruzamento = monitor.ultimo_cruzamento_srsi(k, d)
        indicador = {"id": "srsi_1", "tipo": "SRSI", "periodo": 14, "timeframe": "1wk"}
        self.assertEqual(cruzamento, "alta@2")
        self.assertEqual(
            monitor.obter_condicoes_indicador(indicador, {}, {"srsi_1": cruzamento}),
            ["🟢⬆️ cruzamento de alta há 2 candles"],
        )
        self.assertEqual(
            monitor.ultimo_cruzamento_srsi(pd.Series([30.0, 35.0]), pd.Series([20.0, 25.0])),
            "sem_cruzamento",
        )
        self.assertEqual(
            monitor.obter_condicoes_indicador(
                indicador, {}, monitor.ler_condicoes_indicadores("srsi_1:baixa@1")
            ),
            ["🔴⬇️ cruzamento de baixa há 1 candle"],
        )

    def test_indicator_annotations_match_period_timeframe_and_direction(self):
        sinais = {"Divergencia_Sem": "Clássica", "Divergencia_Dia": "Oculta"}
        internos = monitor.ler_condicoes_indicadores(
            "div_1wk:Oculta;srsi_2:baixa"
        )
        semanal = {"id": "rsi_1", "tipo": "RSI", "periodo": 14, "timeframe": "1wk"}
        diario = {"id": "srsi_2", "tipo": "SRSI", "periodo": 14, "timeframe": "1d"}
        self.assertEqual(monitor.obter_condicoes_indicador(semanal, sinais, internos), [
            "🔀⬆️ divergência Clássica de alta", "🔀⬇️ divergência Oculta de baixa"
        ])
        self.assertEqual(monitor.obter_condicoes_indicador(diario, sinais, internos), [
            "🔴⬇️ cruzamento de baixa neste candle"
        ])
        self.assertEqual(
            monitor.obter_condicoes_indicador({**semanal, "periodo": 21}, sinais, internos),
            [],
        )

    def test_bearish_divergence_mirrors_bullish_detection(self):
        precos = [15, 16, 17, 18, 20, 19, 18, 17, 16, 18, 21, 20, 19, 18, 17, 16, 15, 14, 13, 12]
        rsi = [50.0] * len(precos)
        rsi[4], rsi[10] = 60.0, 55.0
        opcoes = dict(
            janela=18, ordem=1, recencia_max_periodos=10,
            distancia_min_periodos=3, coluna_oscilador="rsi",
            rsi_classica_max=40, rsi_oculta_max=55,
            tipos_aceitos=["classica", "oculta"],
        )
        dados = pd.DataFrame({"Close": precos, "rsi": rsi})
        self.assertEqual(monitor.detectar_divergencia_baixa(dados, **opcoes), "Clássica")
        dados.loc[4, "rsi"] = 59.0
        self.assertIsNone(monitor.detectar_divergencia_baixa(dados, **opcoes))
        dados.loc[10, "Close"] = 19
        dados.loc[11, "Close"] = 18
        dados.loc[12:, "Close"] = list(range(17, 9, -1))
        dados.loc[4, "rsi"], dados.loc[10, "rsi"] = 40.0, 45.0
        self.assertEqual(monitor.detectar_divergencia_baixa(dados, **opcoes), "Oculta")
        dados.loc[10, "rsi"] = 44.0
        self.assertIsNone(monitor.detectar_divergencia_baixa(dados, **opcoes))

    def test_bearish_annotations_do_not_send_a_buy_alert(self):
        classe = {
            **monitor.CONFIG_CLASSES[self.classe_id],
            "indicadores_prontos": {},
            "indicadores_criados": [
                {"id": "srsi_1", "tipo": "SRSI", "periodo": 14, "timeframe": "1wk", "exibir": True},
            ],
        }
        sinais = {
            "Status": monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"],
            "Divergencias_Baixa": {"1wk": "Oculta"},
            "Divergencia_Sem": "—",
        }
        info = {
            "classe": self.classe_id, "nome": "TESTE",
            "fmt_preco": lambda valor: str(valor),
        }
        with (
            patch.object(monitor, "CONFIG_CLASSES", {self.classe_id: classe}),
            patch.object(monitor, "calcular_indicadores_criados", return_value=(
                {"srsi_1": 30.0}, True, {"srsi_1": "baixa"}
            )),
            patch.object(monitor, "avaliar_sinal_entrada", return_value=(sinais, "")),
            patch.object(monitor, "enviar_telegram") as enviar,
        ):
            registro = monitor.avaliar_ativo_mtf(
                pd.DataFrame({"Close": [10]}),
                pd.DataFrame({"Close": [10, 11]}),
                info, {}, "2026-12-29", "12:00",
            )
        self.assertEqual(
            registro["Condicoes_Indicadores"], "srsi_1:baixa;div_1wk:Oculta"
        )
        enviar.assert_not_called()

    def test_waiting_status_never_sends_buy_alert(self):
        classe = {
            **monitor.CONFIG_CLASSES[self.classe_id],
            "indicadores_prontos": {},
            "indicadores_criados": [],
        }
        sinais = {
            "Status": monitor.CFG_SINAIS_ENTRADA["rotulos"]["aguardando_gatilho"],
            "Divergencias_Baixa": {},
        }
        info = {"classe": self.classe_id, "nome": "TESTE", "fmt_preco": str}
        with (
            patch.object(monitor, "CONFIG_CLASSES", {self.classe_id: classe}),
            patch.object(monitor, "calcular_indicadores_criados", return_value=({}, True, {})),
            patch.object(monitor, "avaliar_sinal_entrada", return_value=(sinais, "")),
            patch.object(monitor, "enviar_telegram") as enviar,
        ):
            registro = monitor.avaliar_ativo_mtf(
                pd.DataFrame({"Close": [10]}),
                pd.DataFrame({"Close": [10, 11]}),
                info, {}, "2026-12-29", "12:00",
            )
        self.assertEqual(registro["Status"], sinais["Status"])
        enviar.assert_not_called()

    def test_signals_and_waiting_assets_remain_after_the_rank_limit(self):
        rotulos = monitor.CFG_SINAIS_ENTRADA["rotulos"]
        registros = [
            {"Ativo": "PRIMEIRO", "Status": rotulos["sem_sinal"]},
            {"Ativo": "TOTS3", "Status": rotulos["compra_mtf"]},
            {"Ativo": "ESPERA", "Status": rotulos["aguardando_gatilho"]},
            {"Ativo": "OUTRO", "Status": rotulos["sem_sinal"]},
        ]
        resultado = monitor.selecionar_registros_painel(registros, 1)
        self.assertEqual([item["Ativo"] for item in resultado], ["PRIMEIRO", "TOTS3", "ESPERA"])

    def test_markdown_only_shows_configured_columns_and_keeps_csv_numeric(self):
        classe = {
            **monitor.CONFIG_CLASSES[self.classe_id],
            "indicadores_prontos": {},
            "indicadores_criados": [
                {"id": "rsi_1", "tipo": "RSI", "periodo": 14, "timeframe": "1wk", "exibir": True},
                {"id": "srsi_2", "tipo": "SRSI", "periodo": 14, "timeframe": "1d", "exibir": True},
                {"id": "rsi_2", "tipo": "RSI", "periodo": 14, "timeframe": "1d", "exibir": False},
            ],
        }
        registro = {
            "Classe": self.classe_id, "Ativo": "TESTE",
            "rsi_1": 40.0, "srsi_2": 20.0, "rsi_2": 70.0,
            "Divergencia_Sem": "Clássica", "Divergencia_Dia": "Oculta",
            "Condicoes_Indicadores": "div_1wk:Oculta;srsi_2:baixa",
            "Status": "Sem entrada",
        }
        anterior = os.getcwd()
        with tempfile.TemporaryDirectory() as diretorio:
            try:
                os.chdir(diretorio)
                with patch.object(monitor, "CONFIG_CLASSES", {self.classe_id: classe}):
                    monitor.salvar_painel_e_resumo([registro], {}, "2026-12-29", "12:00")
                with open("painel_mercado.md", encoding="utf-8") as arquivo:
                    markdown = arquivo.read()
                csv = pd.read_csv("painel_mercado.csv")
            finally:
                os.chdir(anterior)
        tabela = markdown.split("| Ativo", 1)[1]
        self.assertIn("🔀⬆️ divergência Clássica de alta", tabela)
        self.assertIn("🔀⬇️ divergência Oculta de baixa", tabela)
        self.assertIn("🔴⬇️ cruzamento de baixa", tabela)
        self.assertNotIn("RSI Diário", tabela)
        self.assertNotIn("| RSI 14 D", tabela)
        self.assertEqual(csv.loc[0, "rsi_1"], 40.0)
        self.assertEqual(csv.loc[0, "srsi_2"], 20.0)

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

    def test_weekly_thresholds_and_cross_gates_control_signals(self):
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
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["aguardando_gatilho"],
        )

        self.diario.update(k_anterior=25.0, k_atual=46.0)
        columns, _ = self.avaliar()
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["aguardando_gatilho"],
        )

        self.diario.update(k_atual=30.0, rsi_atual=50.0, rsi_media_atual=50.0)
        columns, _ = self.avaliar()
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["aguardando_gatilho"],
        )

        self.diario.update(k_atual=80.0, rsi_atual=60.0, rsi_media_atual=50.0)
        columns, _ = self.avaliar(
            divergencias=(None, None, "Clássica")
        )
        self.assertEqual(
            columns["Status"],
            monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"],
        )

    def test_waiting_requires_at_least_one_enabled_trigger(self):
        self.diario["k_anterior"] = 26.0
        with patch.dict(
            monitor.CFG_SINAIS_ENTRADA["gatilho_diario"],
            {"usar_cruzamento": False, "usar_divergencia": False},
        ):
            columns, _ = self.avaliar()
        self.assertEqual(
            columns["Status"], monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"]
        )

    def test_waiting_requires_data_to_evaluate_the_cross(self):
        self.diario.update(k_anterior=26.0, d_anterior=None)
        columns, _ = self.avaliar()
        self.assertEqual(
            columns["Status"], monitor.CFG_SINAIS_ENTRADA["rotulos"]["sem_sinal"]
        )


if __name__ == "__main__":
    unittest.main()
