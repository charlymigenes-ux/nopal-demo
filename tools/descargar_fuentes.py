#!/usr/bin/env python3
"""Descarga NOPAL y los repos de los plugins en la carpeta que necesita build.py.

    python tools/descargar_fuentes.py ../fuentes
    python build.py --core ../fuentes/nopal --plugins ../fuentes

La lista de plugins se lee de PLUGINS en build.py: al agregar uno ahí, aquí no hay que tocar nada.
"""

from __future__ import annotations

import argparse
import ast
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DUENO = "charlymigenes-ux"
CORE = "nopal"
# Todos los repos usan "main" salvo los que se anoten aquí.
OTRAS_RAMAS = {"nopal-plugin-spoolman": "master"}


def repos_de_plugins() -> list[str]:
    """PLUGINS de build.py, leído sin ejecutarlo (así no hace falta tener Pillow)."""
    arbol = ast.parse((ROOT / "build.py").read_text(encoding="utf-8"))
    for nodo in arbol.body:
        if isinstance(nodo, ast.Assign) and any(getattr(t, "id", None) == "PLUGINS" for t in nodo.targets):
            return list(ast.literal_eval(nodo.value).values())
    raise SystemExit("No encontré PLUGINS en build.py")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("destino", type=Path, help="carpeta (vacía o nueva) donde clonar")
    destino = ap.parse_args().destino
    destino.mkdir(parents=True, exist_ok=True)
    for repo in [CORE, *repos_de_plugins()]:
        rama = OTRAS_RAMAS.get(repo, "main")
        # autocrlf=false: en Windows los archivos deben llegar igual que en GitHub.
        subprocess.run(
            ["git", "clone", "--quiet", "--depth", "1", "--branch", rama, "-c", "core.autocrlf=false",
             f"https://github.com/{DUENO}/{repo}.git", str(destino / repo)],
            check=True,
        )
        commit = subprocess.check_output(["git", "-C", str(destino / repo), "rev-parse", "--short", "HEAD"], text=True)
        print(f"  {repo} ({rama}) @ {commit.strip()}")


if __name__ == "__main__":
    main()
