"""Isola os testes das preferências editáveis em config_filtros.json.

Importe este módulo antes de monitor_mercado.
"""
import os
from pathlib import Path

CONFIG_TESTES = str(Path(__file__).with_name("config_testes.json"))

os.environ["MONITOR_CONFIG"] = CONFIG_TESTES
os.environ.setdefault("TELEGRAM_TOKEN", "test-token")
os.environ.setdefault("CHAT_ID", "0")
