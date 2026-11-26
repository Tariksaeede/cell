"""Central configuration file loader.

[EN] Reads ``config/simulation.yaml`` (or the file named by ``CBS_CONFIG_FILE``).
     Only parameters live there; secrets come from environment variables.
[TR] ``config/simulation.yaml`` dosyasını (veya ``CBS_CONFIG_FILE`` ile verilen
     dosyayı) okur. Orada yalnızca parametreler bulunur; gizli bilgiler ortam
     değişkenlerinden gelir.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml

DEFAULT_PATH = "config/simulation.yaml"


def load_config(env: dict | None = None) -> dict:
    """[EN] Load the YAML file; a missing default file means "use built-in defaults".
    [TR] YAML dosyasını yükler; varsayılan dosya yoksa yerleşik varsayılanlar kullanılır."""
    env = os.environ if env is None else env
    explicit = env.get("CBS_CONFIG_FILE")
    path = Path(explicit or DEFAULT_PATH)
    if not path.exists():
        if explicit:
            raise FileNotFoundError(f"configuration file {path} does not exist")
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a mapping at the top level")
    return data


def pick(config: dict, dotted: str, default: Any = None) -> Any:
    """[EN] ``pick(cfg, "sms.max_chars", 320)`` - nested lookup with a default.
    [TR] ``pick(cfg, "sms.max_chars", 320)`` - varsayılanlı iç içe okuma."""
    node: Any = config
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return default if node is None and default is not None else node
