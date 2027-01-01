import copy
import json
import os
import unittest
from unittest.mock import patch

import pandas as pd

import estrategias
os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("CHAT_ID", "0")
import monitor_mercado as monitor


class EstrategiasTests(unittest.TestCase):
    def setUp(self):
        with open("config_filtros.json", encoding="utf-8") as arquivo:
            self.perfis = json.load(arquivo)["estrategias"]

    def test_perfil_inicial_e_valido(self):
        estrategias.validar_estrategias(self.perfis)
        perfil = self.perfis[0]
        self.assertTrue(perfil["ativa"])
        self.assertEqual(len(perfil["etapas"]), 3)

    def test_cadeia_bloqueia_tempos_menores_ate_o_maior_ser_atendido(self):
        etapas = [
            {"nome": tempo, "resultado": {"tipo": "RSI", "tempo": tempo, "atendida": atendida}}
            for tempo, atendida in (("1d", True), ("1mo", True), ("1wk", False))
        ]
        self.assertEqual(
            [(etapa["nome"], bloqueio) for etapa, bloqueio in estrategias.encadear_etapas(etapas)],
            [("1mo", None), ("1wk", None), ("1d", "1wk")],
        )

    def test_confirmacao_de_fechamento_usa_apenas_diario_confirmado(self):
        horario = copy.deepcopy(self.perfis[0])
        horario["etapas"] = [{
            "nome": "RSI", "descricao": "RSI", "exemplo": "RSI",
            "regra": {"tipo": "RSI", "periodo": 2, "tempo": "1d",
                      "candle": "atual", "operador": "gte", "valor": 50},
        }]
        fechamento = copy.deepcopy(horario)
        fechamento.update(id="fechamento", confirmacao_gatilho="fechamento")
        for fonte, datas, hora, frequencia in (
            ("acoes_b3", ["2026-12-30", "2026-12-31", "2027-01-04"], "2027-01-04 12:00", "W-FRI"),
            ("cripto_binance", ["2027-01-01 23:59:59", "2027-01-02 23:59:59",
                                "2027-01-03 23:59:59"], "2027-01-03 12:00", "W-SUN"),
        ):
            with self.subTest(fonte=fonte):
                diario = pd.DataFrame({"Close": [100.0, 90.0, 110.0]}, index=pd.to_datetime(datas))
                semanal = diario.resample(frequencia).last()
                resultados = monitor.avaliar_perfis_estrategia(
                    semanal, diario, fonte, pd.Timestamp(hora), [horario, fechamento]
                )
                self.assertTrue(resultados[0]["compra"])
                self.assertFalse(resultados[1]["compra"])
                self.assertEqual(resultados[1]["data_fechamento"], datas[1][:10])
                resultados = monitor.avaliar_perfis_estrategia(
                    semanal, diario, fonte,
                    pd.Timestamp("2027-01-04 19:00" if fonte == "acoes_b3" else "2027-01-04 00:00"),
                    [horario, fechamento],
                )
                self.assertTrue(resultados[1]["compra"])
                self.assertEqual(resultados[1]["data_fechamento"], datas[2][:10])

    def test_confirmacao_de_fechamento_reconstroi_semana_sem_preco_parcial(self):
        diario = pd.Series(
            [90.0, 110.0], index=pd.to_datetime(["2027-01-05", "2027-01-06"])
        )
        semanal = pd.DataFrame({"Close": [110.0]}, index=pd.to_datetime(["2027-01-08"]))
        confirmado = diario.iloc[:-1]
        serie = monitor.obter_semanais_com_diario_confirmado(semanal, confirmado, "acoes_b3")
        self.assertEqual(serie.iloc[-1], 90.0)
        self.assertEqual(semanal["Close"].iloc[-1], 110.0)

    def test_confirmacao_de_gatilho_invalida_e_rejeitada(self):
        perfis = copy.deepcopy(self.perfis)
        perfis[0]["confirmacao_gatilho"] = "invalida"
        with self.assertRaises(ValueError):
            estrategias.validar_estrategias(perfis)

    def test_regras_invalidas_sao_rejeitadas(self):
        for campo, valor in (("periodo", 1), ("tempo", "2mo"), ("candle", "fechado"), ("operador", "cruza_acima")):
            perfis = copy.deepcopy(self.perfis)
            regra = perfis[0]["etapas"][2]["regra"]["condicoes"][0]["condicoes"][1]
            regra[campo] = valor
            if campo == "candle":
                regra["tipo"] = "DIVERGENCIA_RSI"
                regra["operador"] = "alta"
                regra["candle"] = "atual"
            with self.subTest(campo=campo), self.assertRaises(ValueError):
                estrategias.validar_estrategias(perfis)

    def test_grupos_sinal_e_indisponibilidade(self):
        perfil = copy.deepcopy(self.perfis[0])
        for etapa, tempo in zip(perfil["etapas"][:2], ("1mo", "1wk")):
            etapa["regra"] = {"tipo": "grupo", "modo": "ou", "condicoes": [etapa["regra"], {
                "tipo": "DIVERGENCIA_RSI", "periodo": 14, "tempo": tempo,
                "candle": "fechado", "operador": "alta",
            }]}

        def serie(_tempo, _candle):
            return pd.Series(range(100), dtype=float)

        with (
            patch.object(estrategias, "RSIIndicator") as rsi,
            patch.object(estrategias, "StochRSIIndicator") as stoch,
        ):
            rsi.return_value.rsi.return_value = pd.Series([39.0, 41.0])
            stoch.return_value.stochrsi_k.side_effect = [
                pd.Series([0.05, 0.09]), pd.Series([0.40, 0.50]),
                pd.Series([0.10, 0.19]), pd.Series([0.10, 0.19]),
            ]
            stoch.return_value.stochrsi_d.return_value = pd.Series([0.12, 0.12])
            resultado = estrategias.avaliar_estrategias(
                [perfil], serie, lambda *_: (None, None)
            )[0]
        self.assertIsNone(resultado["etapas"][0]["resultado"]["atendida"])
        self.assertIsNone(resultado["etapas"][1]["resultado"]["atendida"])
        self.assertTrue(resultado["etapas"][2]["resultado"]["atendida"])
        self.assertFalse(resultado["compra"])

    def test_estrategias_inativas_nao_sao_avaliadas(self):
        for perfil in self.perfis:
            perfil["ativa"] = False
        self.assertEqual(
            estrategias.avaliar_estrategias(
                self.perfis, lambda *_: self.fail("Estratégia inativa avaliada"), None
            ), []
        )

    def test_perfil_usa_candle_diario_atual_e_mantem_divergencias_fechadas(self):
        def avaliar(rsi_values=None, k_values=None, d_values=None, divergencias=None):
            rsi_values = rsi_values or (
                [50, 52], [40, 41], [39, 41], [38, 40],
            )
            k_values = k_values or (
                [0.35, 0.48], [0.10, 0.15], [0.10, 0.19], [0.18, 0.25],
            )
            d_values = d_values or (
                [0.40, 0.40], [0.12, 0.12], [0.12, 0.12], [0.24, 0.24],
            )
            divergencias = divergencias or {}
            requisicoes = []

            def serie(tempo, candle):
                requisicoes.append((tempo, candle))
                return pd.Series(range(100), dtype=float, name=tempo)

            with (
                patch.object(estrategias, "RSIIndicator") as rsi,
                patch.object(estrategias, "StochRSIIndicator") as stoch,
            ):
                rsi.return_value.rsi.side_effect = [pd.Series(valores) for valores in rsi_values]
                stoch.return_value.stochrsi_k.side_effect = [
                    pd.Series(valores) for valores in k_values
                ]
                stoch.return_value.stochrsi_d.side_effect = [
                    pd.Series(valores) for valores in d_values
                ]
                resultado = estrategias.avaliar_estrategias(
                    [self.perfis[0]], serie,
                    lambda _serie, _rsi, regra: (divergencias.get(regra["tempo"], False), None),
                )[0]
            self.assertEqual(
                set(requisicoes), {("1mo", "fechado"), ("1wk", "fechado"), ("1d", "atual")}
            )
            return resultado

        confirmado = avaliar()
        self.assertTrue(confirmado["compra"])
        self.assertTrue(all(etapa["resultado"]["atendida"] for etapa in confirmado["etapas"]))
        # Mensal para baixo sem sinal semanal de fundo: não compra, mesmo com o diário confirmado.
        self.assertFalse(avaliar(
            k_values=([0.35, 0.38], [0.25, 0.30], [0.10, 0.19])
        )["compra"])
        # Mensal para baixo com K semanal saindo de baixo de 20: compra sem o gatilho diário.
        self.assertTrue(avaliar(
            k_values=([0.35, 0.38], [0.10, 0.15], [0.90, 0.80])
        )["compra"])
        # Com o mensal para cima, o sinal semanal não dispensa o gatilho diário.
        self.assertFalse(avaliar(
            k_values=([0.35, 0.48], [0.10, 0.15], [0.90, 0.80])
        )["compra"])
        self.assertFalse(avaliar(
            k_values=([0.45, 0.48], [0.10, 0.15], [0.10, 0.19]),
            d_values=([0.50, 0.50], [0.17, 0.17], [0.25, 0.25]),
            divergencias={"1mo": True, "1wk": True, "1d": True},
        )["compra"])

    def test_confirmacao_semanal_vale_pelas_semanas_configuradas(self):
        regra = lambda tempo: {
            "tipo": "RSI", "periodo": 2, "tempo": tempo, "candle": "fechado",
            "operador": "lt", "valor": 30,
        }
        perfil = copy.deepcopy(self.perfis[0])
        perfil["etapas"] = [
            {**perfil["etapas"][0], "regra": regra("1mo")},
            {**perfil["etapas"][1], "regra": regra("1wk"), "validade_semanas": 4},
        ]
        semanas = pd.date_range("2026-01-05", periods=20, freq="W-MON")
        meses = pd.date_range("2025-01-31", periods=12, freq="ME")

        def avaliar(semanas_apos, mensal_atendido=True):
            # O RSI só fica abaixo de 30 na última queda, seguida por altas.
            precos = [100, 101, 102, 103, 80] + [200 + 100 * i for i in range(semanas_apos)]
            semanal = pd.Series(precos, index=semanas[:len(precos)], dtype=float)
            mensal = pd.Series(
                range(100, 88, -1) if mensal_atendido else range(100, 112),
                index=meses, dtype=float,
            )
            return estrategias.avaliar_estrategias(
                [perfil], lambda tempo, _: semanal if tempo == "1wk" else mensal, None
            )[0]

        resultado = avaliar(3)
        self.assertTrue(resultado["compra"])
        self.assertEqual(resultado["etapas"][1]["resultado"]["confirmada_em"], "2026-02-06")
        self.assertFalse(avaliar(4)["compra"])
        self.assertFalse(avaliar(1, mensal_atendido=False)["compra"])

    def test_estrategia_de_divergencia_exige_os_tres_tempos(self):
        serie = lambda *_: pd.Series(range(100), dtype=float)
        for ausente in (None, "1mo", "1wk", "1d"):
            with self.subTest(ausente=ausente):
                resultado = estrategias.avaliar_estrategias(
                    self.perfis[1:], serie,
                    lambda _serie, _rsi, regra: (regra["tempo"] != ausente, None),
                )[0]
                self.assertEqual(resultado["compra"], ausente is None)

    def test_agente_bloqueia_sinal_e_expoe_o_motivo_no_registro(self):
        classe_id = next(
            chave for chave, classe in monitor.CONFIG_CLASSES.items()
            if classe["fonte"] == "acoes_b3"
        )
        classe = {
            **monitor.CONFIG_CLASSES[classe_id],
            "indicadores_prontos": {
                "Liquidez": {
                    "filtro": {"ativo": True, "operador": "gte", "valor": 1}
                }
            },
            "indicadores_criados": [],
        }
        perfil = self.perfis[0]
        resultados = [{
            "id": perfil["id"], "compra": True, "etapas": [
                {"resultado": {"atendida": True}},
                {"resultado": {"atendida": True}},
            ],
        }]
        info = {
            "classe": classe_id, "nome": "TESTE", "fmt_preco": str,
            "emoji": "📈", "liquidez_num": 5, "cresc_receita_num": -8,
            "roe_num": 0, "margem_num": 4,
        }
        diario = pd.DataFrame({"Close": [10.0] * 30})
        sinais = {"Divergencias_Baixa": {}, "Gatilhos_Ativos": [], "Status": ""}
        with (
            patch.object(monitor, "CONFIG_CLASSES", {classe_id: classe}),
            patch.object(monitor, "AGENTE", monitor.Agente()),
            patch.object(monitor, "calcular_indicadores_criados", return_value=({}, True, {})),
            patch.object(monitor, "avaliar_sinal_entrada", return_value=(dict(sinais), "")),
            patch.object(monitor, "avaliar_perfis_estrategia", return_value=resultados),
            patch.object(monitor, "configuracao_atual_para_alerta") as confirmar,
            patch.object(monitor.TELEGRAM, "enviar") as enviar,
        ):
            registro = monitor.avaliar_ativo_mtf(
                diario, diario, info, {}, "2026-12-29", "12:00",
                permitir_alerta=False,
            )
        self.assertEqual(registro["Agente_Decisao"], "bloqueado")
        self.assertEqual(registro["Status"], "⛔ BLOQUEADO PELO AGENTE")
        self.assertIn("Receita em queda", registro["Detalhes_Status"])
        self.assertFalse(resultados[0]["compra"])
        self.assertFalse(json.loads(registro["Resultados_Estrategias"])[0]["compra"])
        self.assertFalse(json.loads(registro["Agente_Analise"])["permitir"])
        confirmar.assert_not_called()
        enviar.assert_not_called()

    def test_alertas_sao_independentes_por_perfil_e_destinatario(self):
        primeiro = copy.deepcopy(self.perfis[0])
        segundo = copy.deepcopy(primeiro)
        segundo.update(id="outra", nome="Outra estratégia", mensagem="Mensagem própria")
        cfg = {**monitor.CFG_CONFIG, "estrategias": [primeiro, segundo]}
        classe_id = next(
            chave for chave, classe in monitor.CONFIG_CLASSES.items()
            if classe["fonte"] == "cripto_binance"
        )
        classe = {**monitor.CONFIG_CLASSES[classe_id], "indicadores_prontos": {}, "indicadores_criados": []}
        resultados = [
            {"id": primeiro["id"], "compra": True, "etapas": []},
            {"id": segundo["id"], "compra": False, "etapas": []},
        ]
        historico = {"INSCRITOS": ["1"]}
        info = {"classe": classe_id, "nome": "TESTE", "fmt_preco": str, "emoji": "🪙"}
        diario = pd.DataFrame({"Close": [10, 11]})
        sinais = {"Divergencias_Baixa": {}, "Gatilhos_Ativos": [], "Status": ""}
        with (
            patch.object(monitor, "CFG_CONFIG", cfg),
            patch.object(monitor, "CONFIG_CLASSES", {classe_id: classe}),
            patch.object(monitor, "calcular_indicadores_criados", return_value=({}, True, {})),
            patch.object(monitor, "avaliar_sinal_entrada", side_effect=lambda *_: (dict(sinais), "")),
            patch.object(monitor, "avaliar_perfis_estrategia", return_value=resultados),
            patch.object(monitor, "configuracao_atual_para_alerta", return_value=True),
            patch.object(monitor.TELEGRAM, "enviar", return_value=True) as enviar,
            patch.object(monitor, "salvar_historico"),
        ):
            def avaliar():
                return monitor.avaliar_ativo_mtf(diario, diario, info, historico, "2026-12-29", "12:00")
            avaliar()
            avaliar()
            self.assertEqual(enviar.call_count, 2)
            self.assertTrue(all(primeiro["nome"] in chamada.args[0] for chamada in enviar.call_args_list))
            self.assertTrue(all(
                chamada.kwargs["link"] == monitor.link_pagina_ativo(classe_id, "TESTE")
                and chamada.kwargs["rotulo_link"] == "Abrir ativo"
                for chamada in enviar.call_args_list
            ))
            resultados[1]["compra"] = True
            avaliar()
            self.assertEqual(enviar.call_count, 4)
            self.assertTrue(all("Outra estratégia" in chamada.args[0] for chamada in enviar.call_args_list[2:]))
            resultados[0]["compra"] = False
            avaliar()
            resultados[0]["compra"] = True
            avaliar()
            self.assertEqual(enviar.call_count, 6)
            resultados[0]["compra"] = False
            avaliar()
            tentativas = {}

            def entrega(_mensagem, destinatarios, **_kwargs):
                uid = next(iter(destinatarios))
                tentativas[uid] = tentativas.get(uid, 0) + 1
                return uid != "1" or tentativas[uid] > 1

            enviar.side_effect = entrega
            resultados[0]["compra"] = True
            avaliar()
            avaliar()
            self.assertEqual(tentativas, {"0": 1, "1": 2})

    def test_alerta_no_fechamento_respeita_o_modo_de_cada_estrategia(self):
        horario = copy.deepcopy(self.perfis[0])
        fechamento = copy.deepcopy(horario)
        fechamento.update(id="fechamento", nome="Fechamento", confirmacao_gatilho="fechamento")
        cfg = {**monitor.CFG_CONFIG, "estrategias": [horario, fechamento]}
        classe_id = next(chave for chave, classe in monitor.CONFIG_CLASSES.items()
                         if classe["fonte"] == "acoes_b3")
        classe = {**monitor.CONFIG_CLASSES[classe_id], "indicadores_prontos": {}, "indicadores_criados": []}
        resultados = [
            {"id": horario["id"], "compra": True, "etapas": []},
            {"id": fechamento["id"], "compra": True, "etapas": []},
        ]
        info = {"classe": classe_id, "nome": "TESTE", "fmt_preco": str, "emoji": "📈"}
        diario = pd.DataFrame({"Close": [10, 11]})
        sinais = {"Divergencias_Baixa": {}, "Gatilhos_Ativos": [], "Status": ""}
        with (
            patch.object(monitor, "CFG_CONFIG", cfg),
            patch.object(monitor, "CONFIG_CLASSES", {classe_id: classe}),
            patch.object(monitor, "AGENTE", monitor.Agente()),
            patch.object(monitor, "calcular_indicadores_criados", return_value=({}, True, {})),
            patch.object(monitor, "avaliar_sinal_entrada", side_effect=lambda *_: (dict(sinais), "")),
            patch.object(monitor, "avaliar_perfis_estrategia", return_value=resultados),
            patch.object(monitor, "configuracao_atual_para_alerta", return_value=True),
            patch.object(monitor.TELEGRAM, "enviar", return_value=True) as enviar,
            patch.object(monitor, "salvar_historico"),
        ):
            monitor.avaliar_ativo_mtf(diario, diario, info, {}, "2027-01-04", "18:00",
                                      permitir_alerta=False, permitir_alerta_fechamento=True)
            self.assertEqual(enviar.call_count, 1)
            self.assertIn("Fechamento", enviar.call_args.args[0])

    def test_telegram_usa_link_do_ativo_e_preserva_link_padrao_do_painel(self):
        resposta = unittest.mock.Mock(status_code=200)
        resposta.json.return_value = {"ok": True}
        telegram = monitor.Telegram("token", "0", "https://painel.example/")
        with patch.object(monitor.requests, "post", return_value=resposta) as enviar:
            self.assertTrue(telegram.enviar(
                "Alerta", destinatarios={"1"},
                link="https://painel.example/ativo.html?classe=Cripto&ativo=BTC",
                rotulo_link="Abrir ativo",
            ))
            texto_ativo = enviar.call_args[1]["json"]["text"]
            self.assertTrue(texto_ativo.endswith(
                "📊 Abrir ativo: https://painel.example/ativo.html?classe=Cripto&ativo=BTC"
            ))
            self.assertTrue(telegram.enviar("Mensagem geral", destinatarios={"1"}))
            texto_painel = enviar.call_args[1]["json"]["text"]
            self.assertTrue(texto_painel.endswith("📊 Abrir painel: https://painel.example/"))

    def test_configuracao_alterada_impede_envio(self):
        filtros = unittest.mock.Mock()
        filtros.json.return_value = copy.deepcopy(monitor.CFG_CONFIG)
        filtros.json.return_value["estrategias"][0]["ativa"] = False
        agente = unittest.mock.Mock()
        agente.json.return_value = copy.deepcopy(monitor.AGENTE.config)
        with patch.object(monitor.requests, "get", side_effect=[filtros, agente]):
            self.assertFalse(monitor.configuracao_atual_para_alerta())

    def test_agente_alterado_impede_envio_de_alerta(self):
        filtros = unittest.mock.Mock()
        filtros.json.return_value = copy.deepcopy(monitor.CFG_CONFIG)
        agente = unittest.mock.Mock()
        agente.json.return_value = copy.deepcopy(monitor.AGENTE.config)
        agente.json.return_value["politica"]["dados_ausentes_bloqueiam"] = True
        with patch.object(monitor.requests, "get", side_effect=[filtros, agente]):
            self.assertFalse(monitor.configuracao_atual_para_alerta())

    def test_configuracao_atual_equivalente_permite_alerta(self):
        filtros = unittest.mock.Mock()
        filtros.json.return_value = copy.deepcopy(monitor.CFG_CONFIG)
        agente = unittest.mock.Mock()
        agente.json.return_value = copy.deepcopy(monitor.AGENTE.config)
        with patch.object(monitor.requests, "get", side_effect=[filtros, agente]):
            self.assertTrue(monitor.configuracao_atual_para_alerta())


if __name__ == "__main__":
    unittest.main()
