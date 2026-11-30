"""Encuentra las rutas "/api/…" que aparecen en el frontend, para avisar de las nuevas.

Es una lectura del texto de los .js, no un análisis completo: reconoce las rutas escritas tal cual,
las plantillas (`/api/printers/${port}/pause` -> /api/printers/{x}/pause) y las que usan una
constante del mismo archivo (`${API_BASE}/status`).
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

HUECO = r"\$\{(?:[^{}]|\{[^{}]*\})*\}"
RUTA = re.compile(r"""["'`](/api/(?:""" + HUECO + r"""|[^"'`?#\s$\\<>(),;])*)""")
CONSTANTE = re.compile(r"""\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(["'`])(/api/[^"'`$?\s]*)\2""")


def _normalizar(ruta: str) -> str | None:
    # Un hueco que ocupa un tramo entero es un parámetro; uno pegado a texto suele ser la consulta
    # ("/api/jobs/history${qs}"), así que la ruta termina ahí.
    partes: list[str] = []
    resto = ruta
    while True:
        m = re.search(HUECO, resto)
        if not m:
            partes.append(resto)
            break
        antes = resto[: m.start()]
        partes.append(antes)
        if not "".join(partes).endswith("/"):
            break
        partes.append("{x}")
        resto = resto[m.end():]
    limpia = "".join(partes).rstrip(".:")
    if limpia.endswith("/"):  # "/api/x/" + id
        limpia += "{x}"
    return None if limpia in ("/api/{x}", "/api") else limpia


def rutas_en_texto(texto: str) -> set[str]:
    for nombre, _, valor in CONSTANTE.findall(texto):
        texto = texto.replace("`${" + nombre + "}", "`" + valor.rstrip("/"))
    return {r for r in (_normalizar(m) for m in RUTA.findall(texto)) if r}


def _es_frontend(ruta: str) -> bool:
    return (
        ruta.endswith(".js")
        and (ruta.startswith("static/js/") or ruta.startswith("plugins-static/"))
        and not ruta.endswith(("demo-data.js", ".min.js"))
        and "/vendor/" not in ruta
    )


def rutas_actuales(sitio: Path) -> set[str]:
    encontradas: set[str] = set()
    for f in [*sitio.glob("static/js/**/*.js"), *sitio.glob("plugins-static/**/*.js")]:
        if _es_frontend(f.relative_to(sitio).as_posix()):
            encontradas |= rutas_en_texto(f.read_text(encoding="utf-8"))
    return encontradas


def rutas_en_git(sitio: Path, ref: str) -> set[str]:
    def git(*args: str) -> str:
        return subprocess.check_output(["git", "-C", str(sitio), *args], text=True, encoding="utf-8")

    encontradas: set[str] = set()
    for nombre in git("ls-tree", "-r", "--name-only", ref).splitlines():
        if _es_frontend(nombre):
            encontradas |= rutas_en_texto(git("show", f"{ref}:{nombre}"))
    return encontradas
