#!/usr/bin/env python3
"""Después de build.py: si el demo cambió, sube la rama y abre (o actualiza) un PR.

Lo ejecuta el workflow "Actualizar el demo". NUNCA une el PR ni toca main: publicar es unir el PR,
y eso lo decide una persona.

    python tools/proponer_cambios.py --fuentes ../fuentes --informe informe.json

Siempre usa la misma rama, así no se acumulan PRs. Reglas para no pisar a nadie:
  - si la rama tiene commits que no son del bot y no se han unido, no se toca;
  - si ya está propuesto exactamente lo mismo, no se vuelve a subir;
  - si cerraste el PR sin unirlo, esa misma versión no se vuelve a abrir.

Necesita GH_TOKEN y GITHUB_REPOSITORY (los pone GitHub Actions) y `gh auth setup-git`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = "main"
RAMA = "actualizacion/demo"
BOT = "github-actions[bot]"
BOT_CORREO = "41898282+github-actions[bot]@users.noreply.github.com"
CORE_URL = "https://github.com/charlymigenes-ux/nopal"
LINEA_README = re.compile(r"^Built from core commit \*\*`([0-9a-f]+)`\*\*.*$", re.MULTILINE)
# Lo que genera build.py. Su huella dice si hay algo nuevo que proponer (README y fechas no cuentan).
GENERADO = ["index.html", "plugin_catalog.json", "plugins-static", "static/css", "static/js", "static/img",
            "static/audio", ":(exclude)static/js/demo-data.js"]


def git(*args: str, cwd: Path | None = None) -> str:
    return subprocess.check_output(["git", "-C", str(cwd or ROOT), *args], text=True, encoding="utf-8").strip()


def gh(*args: str) -> str:
    r = subprocess.run(["gh", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or r.stdout.strip())
    return r.stdout.strip()


def avisar(texto: str, nivel: str | None = None) -> None:
    """Al registro, al resumen de la ejecución y, si es aviso o error, como anotación."""
    print(f"::{nivel}::{texto}" if nivel else texto, flush=True)
    resumen = os.environ.get("GITHUB_STEP_SUMMARY")
    if resumen:
        with open(resumen, "a", encoding="utf-8") as f:
            f.write(texto + "\n\n")


def actualizar_readme(fuentes: Path) -> tuple[str, str]:
    """Devuelve (commit anterior, commit nuevo) del core."""
    core = fuentes / "nopal"
    nuevo = git("rev-parse", "--short=7", "HEAD", cwd=core)
    fecha = git("log", "-1", "--format=%cd", "--date=short", cwd=core)
    version = (core / "VERSION").read_text(encoding="utf-8").strip()
    readme = ROOT / "README.md"
    texto = readme.read_bytes().decode("utf-8")
    m = LINEA_README.search(texto)
    if not m:
        sys.exit('No encontré la línea "Built from core commit" en README.md')
    linea = f"Built from core commit **`{nuevo}`** (v{version.lstrip('v')}, {fecha})."
    readme.write_bytes((texto[: m.start()] + linea + texto[m.end():]).encode("utf-8"))
    return m.group(1), nuevo


def huella() -> str:
    return hashlib.sha256(git("ls-files", "-s", "--", *GENERADO).encode()).hexdigest()[:16]


def plugins_cambiados(fuentes: Path, archivos: list[str]) -> list[str]:
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from descargar_fuentes import repos_de_plugins

    lineas = []
    for repo in repos_de_plugins():
        manifiesto = fuentes / repo / "nopal-plugin.json"
        pid = json.loads(manifiesto.read_text(encoding="utf-8"))["id"]
        if any(a.startswith(f"plugins-static/{pid}/") for a in archivos):
            commit = git("rev-parse", "--short=7", "HEAD", cwd=fuentes / repo)
            lineas.append(f"- `{repo}` en [`{commit}`](https://github.com/charlymigenes-ux/{repo}/commit/{commit})")
    return lineas


def cuerpo_del_pr(anterior: str, nuevo: str, plugins: list[str], archivos: list[str],
                  informe: dict | None) -> str:
    partes = [
        "Este PR lo preparó el flujo **Actualizar el demo**. **No se une solo**: "
        "el sitio publicado no cambia hasta que tú lo unas.",
        "## Qué cambió",
        (f"- NOPAL: `{anterior}` → `{nuevo}` ([ver sus cambios]({CORE_URL}/compare/{anterior}...{nuevo}))"
         if anterior != nuevo else f"- NOPAL sigue en `{nuevo}`"),
    ]
    if plugins:
        partes.append("Plugins con archivos distintos:\n" + "\n".join(plugins))
    partes.append(f"Archivos modificados: {len(archivos)}")

    partes.append("## Prueba en el navegador")
    if informe is None:
        partes.append("❌ La prueba no dejó resultado. Revisa el registro de la ejecución antes de unir.")
    elif informe["ok"]:
        partes.append(f"✅ Pasó: abrió {len(informe['secciones'])} secciones dentro de `/nopal-demo/`, "
                      "sin archivos perdidos, peticiones fuera de la carpeta ni errores de JavaScript.")
    else:
        lista = "\n".join(f"- {p[:300]}" for p in informe["problemas"][:30])
        partes.append("❌ **Falló. No unas este PR hasta arreglarlo** (por eso está como borrador).\n\n" + lista)

    partes.append("## Datos simulados")
    faltan = (informe or {}).get("rutas_sin_datos")
    if faltan is None:
        partes.append("No se pudieron revisar las rutas nuevas.")
    elif faltan:
        lista = "\n".join(f"- `{r}`" for r in faltan[:60])
        partes.append(
            f"⚠️ Rutas `/api/…` nuevas que `static/js/demo-data.js` no atiende: **{len(faltan)}**. "
            "La pantalla que las use saldrá vacía. Esos datos se escriben a mano; revisa cuáles hacen falta "
            "(las que solo sirven para guardar cambios ya quedan bloqueadas).\n\n" + lista)
    else:
        partes.append("No hay rutas `/api/…` nuevas sin atender.")

    partes += [
        "## Cómo revisarlo antes de publicar",
        "En tu carpeta del repositorio, ejecuta estos comandos y abre <http://localhost:8000>:",
        f"```\ngit fetch origin\ngit switch --detach origin/{RAMA}\npython -m http.server 8000\n```",
        "Cuando termines, `git switch main` te regresa. Si te gusta, une el PR y GitHub Pages lo publica "
        "en unos minutos. Si no, ciérralo: esa misma versión no se volverá a proponer.",
        f"Puedes agregar commits a la rama `{RAMA}` (por ejemplo, datos simulados): el flujo no los sobrescribe.",
    ]
    return "\n\n".join(partes) + "\n"


def publicar_pr(repo: str, abierto: dict | None, titulo: str, cuerpo: str, ok: bool) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as f:
        f.write(cuerpo)
    if abierto:
        numero = str(abierto["number"])
        gh("pr", "edit", numero, "--repo", repo, "--title", titulo, "--body-file", f.name)
        # Borrador cuando la prueba falla: GitHub no deja unir un borrador por descuido.
        if ok and abierto["isDraft"]:
            gh("pr", "ready", numero, "--repo", repo)
        elif not ok and not abierto["isDraft"]:
            gh("pr", "ready", numero, "--repo", repo, "--undo")
        avisar(f"PR actualizado: {abierto['url']}")
        return
    args = ["pr", "create", "--repo", repo, "--base", BASE, "--head", RAMA, "--title", titulo, "--body-file", f.name]
    try:
        url = gh(*args, *([] if ok else ["--draft"]))
    except RuntimeError as e:
        if "not permitted to create" not in str(e):
            raise
        avisar(
            f"La rama `{RAMA}` ya está subida, pero GitHub no deja que Actions abra el PR. Activa "
            f"«Allow GitHub Actions to create and approve pull requests» en "
            f"https://github.com/{repo}/settings/actions y vuelve a ejecutar el flujo, o ábrelo tú: "
            f"https://github.com/{repo}/compare/{BASE}...{RAMA}?expand=1", "error")
        sys.exit(1)
    avisar(f"PR abierto: {url}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fuentes", required=True, type=Path, help="carpeta que usó descargar_fuentes.py")
    ap.add_argument("--informe", required=True, type=Path, help="JSON que dejó probar_sitio.py")
    args = ap.parse_args()
    fuentes = args.fuentes.resolve()
    repo = os.environ["GITHUB_REPOSITORY"]

    git("add", "-A")
    if not git("diff", "--cached", "--name-only"):
        avisar("Sin cambios: el demo ya está al día. No se abre ningún PR.")
        return

    anterior, nuevo = actualizar_readme(fuentes)
    git("add", "README.md")
    archivos = git("diff", "--cached", "--name-only").splitlines()
    marca = huella()
    informe = json.loads(args.informe.read_text(encoding="utf-8")) if args.informe.exists() else None
    ok = bool(informe and informe["ok"])
    titulo = f"Actualizar el demo con NOPAL {nuevo}"
    if not ok:
        titulo = f"⚠️ {titulo} (la prueba falló)"
    cuerpo = cuerpo_del_pr(anterior, nuevo, plugins_cambiados(fuentes, archivos), archivos, informe)

    prs = json.loads(gh("pr", "list", "--repo", repo, "--head", RAMA, "--base", BASE, "--state", "all",
                        "--limit", "100", "--json", "number,state,isDraft,url,headRefOid,isCrossRepository"))
    # El repo es público: un PR desde un fork puede usar el mismo nombre de rama y no es el nuestro.
    prs = [p for p in prs if not p["isCrossRepository"]]
    abierto = next((p for p in prs if p["state"] == "OPEN"), None)

    remota = git("ls-remote", "origin", f"refs/heads/{RAMA}")
    punta = remota.split()[0] if remota else None
    if punta:
        git("fetch", "--quiet", "origin", RAMA)
        # Commits de la rama que main no tiene.
        propios = [linea.split("|", 1) for linea in
                   git("log", "--format=%ae|%(trailers:key=Huella,valueonly,separator=%x2C)",
                       f"HEAD..{punta}").splitlines()]
        marca_rama = next((h for correo, h in propios if correo == BOT_CORREO and h), None)
        ajenos = any(correo != BOT_CORREO for correo, _ in propios)
        unida = any(p["state"] == "MERGED" and p["headRefOid"] == punta for p in prs)
        protegida = ajenos and not unida

        if marca_rama == marca:
            if protegida:
                avisar("Ya está propuesto y la rama tiene commits tuyos: no se toca.")
            elif abierto:
                publicar_pr(repo, abierto, titulo, cuerpo, ok)
            elif any(p["state"] == "CLOSED" and p["headRefOid"] == punta for p in prs):
                avisar(f"Cerraste sin unir el PR de esta versión, así que no se vuelve a abrir. "
                       f"Para pedirlo otra vez, borra la rama `{RAMA}` y ejecuta el flujo.")
            else:
                publicar_pr(repo, None, titulo, cuerpo, ok)
            return

        if protegida:
            texto = (f"Hay una versión más nueva del demo (NOPAL `{nuevo}`), pero la rama `{RAMA}` tiene "
                     f"commits que no son del bot y no quise sobrescribirlos. Une el PR, o borra la rama si "
                     f"ya no te sirven, y vuelve a ejecutar el flujo.")
            avisar(texto, "warning")
            if abierto:
                aviso = f"version-pendiente:{marca}"
                previos = gh("pr", "view", str(abierto["number"]), "--repo", repo, "--json", "comments")
                if aviso not in previos:
                    gh("pr", "comment", str(abierto["number"]), "--repo", repo, "--body",
                       f"{texto}\n\n<!-- {aviso} -->")
                return
            sys.exit(1)  # sin PR abierto nadie vería el aviso: que la ejecución salga en rojo

    git("-c", f"user.name={BOT}", "-c", f"user.email={BOT_CORREO}", "commit", "--quiet",
        "-m", f"Actualiza el demo con NOPAL {nuevo}", "-m", f"Huella: {marca}")
    # Con --force-with-lease: si alguien sube algo a la rama mientras tanto, el push se rechaza.
    git("push", "--quiet", f"--force-with-lease=refs/heads/{RAMA}:{punta or ''}", "origin",
        f"HEAD:refs/heads/{RAMA}")
    publicar_pr(repo, abierto, titulo, cuerpo, ok)


if __name__ == "__main__":
    for salida in (sys.stdout, sys.stderr):
        salida.reconfigure(encoding="utf-8", errors="replace")
    main()
