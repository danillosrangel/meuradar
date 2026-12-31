import unittest

from agente import Agente


class AgenteTests(unittest.TestCase):
    def setUp(self):
        self.agente = Agente()

    def test_bloqueia_sinal_de_acao_com_receita_em_queda_e_rentabilidade_fraca(self):
        resultados = [{"id": "estrategia", "compra": True}]
        analise = self.agente.gerenciar_estrategias(
            resultados,
            "acoes_b3",
            {"Cresc_Receita": -8.0, "ROE": 0.0, "Margem": 4.0},
        )
        self.assertEqual(analise["decisao"], "bloqueado")
        self.assertFalse(analise["permitir"])
        self.assertFalse(resultados[0]["compra"])
        self.assertTrue(resultados[0]["sinal_tecnico"])
        self.assertTrue(resultados[0]["bloqueio_agente"])

    def test_dados_ausentes_nao_criam_bloqueio_automatico(self):
        analise = self.agente.analisar(
            "acoes_sp500",
            {"Cresc_Receita": -8.0, "ROE": None, "Margem": None},
        )
        self.assertTrue(analise["permitir"])
        self.assertEqual(analise["decisao"], "revisao_manual")
        self.assertTrue(any("ausentes" in aviso for aviso in analise["alertas"]))

    def test_volatilidade_relativa_gera_contexto_sem_bloquear(self):
        precos = [100.0]
        for indice in range(300):
            precos.append(precos[-1] * (1.001 if indice % 2 else 0.999))
        precos[-1] *= 1.08
        analise = self.agente.analisar("cripto_binance", {}, precos)
        self.assertTrue(analise["permitir"])
        self.assertTrue(analise["volatilidade"]["elevada"])
        self.assertTrue(any("Volatilidade" in aviso for aviso in analise["alertas"]))
        self.assertFalse(any("P/L e P/VP" in aviso for aviso in analise["alertas"]))


if __name__ == "__main__":
    unittest.main()
