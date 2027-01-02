import json
import unittest
from pathlib import Path

import ambiente_testes
import monitor_mercado as monitor


class ConfiguracaoPublicadaTests(unittest.TestCase):
    # Valide apenas a estrutura: valores e estratégias ativas são escolhas do usuário.
    def test_configuracao_editada_pelo_painel_e_valida(self):
        caminho = Path(__file__).with_name("config_filtros.json")
        monitor.validar_configuracao(json.loads(caminho.read_text(encoding="utf-8")))
        self.assertEqual(monitor.ARQUIVO_CONFIG, ambiente_testes.CONFIG_TESTES)
