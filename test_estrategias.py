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

    def test_regras_invalidas_sao_rejeitadas(self):
        for campo, valor in (("periodo", 1), ("tempo", "2mo"), ("candle", "fechado"), ("operador", "cruza_acima")):
            perfis = copy.deepcopy(self.perfis)
            regra = perfis[0]["etapas"][0]["regra"]["condicoes"][0]
            regra[campo] = valor
            if campo == "candle":
                regra["tipo"] = "DIVERGENCIA_RSI"
                regra["operador"] = "alta"
                regra["candle"] = "atual"
            with self.subTest(campo=campo), self.assertRaises(ValueError):
                estrategias.validar_estrategias(perfis)

    def test_grupos_sinal_e_indisponibilidade(self):
        def serie(_tempo, _candle):
            return pd.Series(range(100), dtype=float)

        with (
            patch.object(estrategias, "RSIIndicator") as rsi,
            patch.object(estrategias, "StochRSIIndicator") as stoch,
        ):
            rsi.return_value.rsi.return_value = pd.Series([39.0, 41.0])
            stoch.return_value.stochrsi_k.side_effect = [
                pd.Series([0.20, 0.30]), pd.Series([0.15, 0.20]), pd.Series([0.20, 0.30])
            ]
            stoch.return_value.stochrsi_d.return_value = pd.Series([0.25, 0.25])
            resultado = estrategias.avaliar_estrategias(
                self.perfis, serie, lambda *_: (None, None)
            )[0]
        self.assertIsNone(resultado["etapas"][0]["resultado"]["atendida"])
        self.assertTrue(resultado["etapas"][1]["resultado"]["atendida"])
        self.assertTrue(resultado["etapas"][2]["resultado"]["atendida"])
        self.assertFalse(resultado["compra"])

    def test_estrategias_inativas_nao_sao_avaliadas(self):
        self.perfis[0]["ativa"] = False
        self.assertEqual(
            estrategias.avaliar_estrategias(
                self.perfis, lambda *_: self.fail("Estratégia inativa avaliada"), None
            ), []
        )

    def test_limites_do_perfil_inicial_e_candle_diario_atual(self):
        def avaliar(rsi_mensal=45, rsi_semanal=32, k_semanal=25, k_diario=45, rsi_diario=41):
            requisicoes = []

            def serie(tempo, candle):
                requisicoes.append((tempo, candle))
                return pd.Series(range(100), dtype=float)

            with (
                patch.object(estrategias, "RSIIndicator") as rsi,
                patch.object(estrategias, "StochRSIIndicator") as stoch,
            ):
                rsi.return_value.rsi.side_effect = [
                    pd.Series([44.0, rsi_mensal]),
                    pd.Series([40.0, rsi_semanal]),
                    pd.Series([40.0, rsi_diario]),
                ]
                stoch.return_value.stochrsi_k.side_effect = [
                    pd.Series([0.1, 0.1]),
                    pd.Series([0.1, k_semanal / 100]),
                    pd.Series([0.1, k_diario / 100]),
                ]
                stoch.return_value.stochrsi_d.side_effect = [
                    pd.Series([0.2, 0.2]), pd.Series([0.2, 0.2]), pd.Series([0.2, 0.2])
                ]
                resultado = estrategias.avaliar_estrategias(
                    self.perfis, serie, lambda *_: (False, None)
                )[0]
            self.assertEqual(requisicoes, [("1mo", "fechado"), ("1wk", "fechado"), ("1d", "atual")])
            return resultado["compra"]

        self.assertTrue(avaliar())
        self.assertTrue(avaliar(rsi_semanal=50))
        for valores in (
            {"rsi_mensal": 44.9}, {"rsi_semanal": 31.9}, {"rsi_semanal": 50.1},
            {"k_semanal": 25.1}, {"k_diario": 45.1}, {"rsi_diario": 40},
        ):
            with self.subTest(valores=valores):
                self.assertFalse(avaliar(**valores))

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

            def entrega(_mensagem, destinatarios):
                uid = next(iter(destinatarios))
                tentativas[uid] = tentativas.get(uid, 0) + 1
                return uid != "1" or tentativas[uid] > 1

            enviar.side_effect = entrega
            resultados[0]["compra"] = True
            avaliar()
            avaliar()
            self.assertEqual(tentativas, {"0": 1, "1": 2})

    def test_configuracao_alterada_impede_envio(self):
        resposta = unittest.mock.Mock()
        resposta.json.return_value = copy.deepcopy(monitor.CFG_CONFIG)
        resposta.json.return_value["estrategias"][0]["ativa"] = False
        with patch.object(monitor.requests, "get", return_value=resposta):
            self.assertFalse(monitor.configuracao_atual_para_alerta())


if __name__ == "__main__":
    unittest.main()
