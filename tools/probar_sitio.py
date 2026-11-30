#!/usr/bin/env python3
"""Prueba el demo en un navegador sin ventana, servido dentro de /nopal-demo/ como en GitHub Pages.

    python tools/probar_sitio.py                    # con el Chromium de Playwright
    python tools/probar_sitio.py --canal msedge     # con el Edge ya instalado (Windows)

Sirve el sitio DENTRO de una subcarpeta a propósito: desde la raíz, una ruta como "/static/x.png"
funciona en local y se rompe publicada.

Recorre todas las secciones y falla si:
  - algún archivo responde 4xx o 5xx, o la conexión falla;
  - algo se pide fuera de /nopal-demo/ o a otro servidor (salvo las tipografías de Google);
  - hay errores de JavaScript o de consola;
  - falta en el menú una sección esperada (incluidas las de los plugins) o no llega a abrirse.

Con --base REF además lista las rutas "/api/…" que no estaban en REF y que demo-data.js no atiende.
Eso es solo un aviso: no hace fallar la prueba.

Necesita: pip install -r tools/requirements.txt
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import sys
import threading
from pathlib import Path

sys.dont_write_bytecode = True
from rutas_api import rutas_actuales, rutas_en_git  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
PREFIJO = "/nopal-demo/"
EXTERNOS_PERMITIDOS = ("https://fonts.googleapis.com/", "https://fonts.gstatic.com/")
# Secciones del core que un visitante debe encontrar en el menú. Las de los plugins se preguntan al demo.
SECCIONES_DEL_MENU = ["dashboard", "models", "gcode", "queue", "gcode-editor", "console", "plugins", "ai", "settings"]


class Manejador(http.server.SimpleHTTPRequestHandler):
    # Tipos fijos: en Windows el registro puede declarar .js como texto y el navegador rechaza los módulos.
    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
        ".webp": "image/webp", ".svg": "image/svg+xml",
    }
    problemas: list[str] = []

    def translate_path(self, path: str) -> str:
        if path.startswith(PREFIJO):
            return super().translate_path("/" + path[len(PREFIJO):])
        return str(Path(self.directory) / "__fuera_de_la_subcarpeta__")

    def log_request(self, code="-", size="-") -> None:
        # El servidor lo ve todo, también lo que pidan los web workers.
        if not self.path.startswith(PREFIJO):
            self.problemas.append(f"Petición fuera de {PREFIJO}: {self.path}")
        elif str(getattr(code, "value", code))[:1] in ("4", "5"):
            self.problemas.append(f"Respuesta {getattr(code, 'value', code)}: {self.path}")

    def log_message(self, *args) -> None:
        pass


class Servidor(http.server.ThreadingHTTPServer):
    # El panel pide decenas de archivos a la vez; con la cola por defecto (5) Windows rechaza conexiones.
    request_queue_size = 128


def recorrer(pagina, base_url: str, problemas: list[str], pausa_ms: int) -> list[str]:
    pagina.goto(base_url + PREFIJO, wait_until="load")
    pagina.wait_for_timeout(5000)

    plugins = pagina.evaluate(
        """async () => (await (await fetch('/api/plugins')).json()).plugins
                .filter(p => p.installed).map(p => p.frontend.section)"""
    )
    if not plugins:
        problemas.append("El demo no declara ningún plugin instalado")
    esperadas = SECCIONES_DEL_MENU + plugins
    try:
        pagina.wait_for_function(
            "ids => ids.every(id => document.querySelector(`.nav-item[data-section=\"${id}\"]`) "
            "&& document.getElementById(`${id}-section`))",
            arg=esperadas, timeout=20000,
        )
    except Exception:
        pass  # lo que falte se informa abajo, sección por sección

    todas = pagina.evaluate(
        "() => [...document.querySelectorAll('.view-section[id$=\"-section\"]')].map(e => e.id.slice(0, -8))"
    )
    # Primero las esperadas (aunque no existan, para informarlo) y luego el resto, incluidas las ocultas.
    orden = list(dict.fromkeys(esperadas + todas))
    visitadas = []
    for seccion in orden:
        # El aviso de "fin del recorrido" del demo tapa el menú tras varias secciones.
        pagina.evaluate("() => document.getElementById('demo-panel-final')?.remove()")
        boton = pagina.locator(f'.nav-item[data-section="{seccion}"]').first
        en_menu = boton.count() > 0 and boton.is_visible()
        try:
            if en_menu:
                boton.click(timeout=5000)
            elif seccion in esperadas:
                problemas.append(f"La sección «{seccion}» no aparece en el menú")
                continue
            else:
                pagina.evaluate("id => switchSection(id)", seccion)
        except Exception as e:
            problemas.append(f"No se pudo abrir la sección «{seccion}»: {str(e).splitlines()[0]}")
            continue
        pagina.wait_for_timeout(pausa_ms)
        if not pagina.evaluate("id => !!document.getElementById(id + '-section')?.classList.contains('active')", seccion):
            problemas.append(f"La sección «{seccion}» no llegó a abrirse")
            continue
        visitadas.append(seccion)
        print(f"  ✓ {seccion}", flush=True)
    pagina.wait_for_timeout(pausa_ms)
    return visitadas


def sin_datos_simulados(pagina, rutas: list[str]) -> list[str]:
    """De esas rutas, las que reciben la respuesta vacía por defecto de demo-data.js."""
    return pagina.evaluate(
        """async rutas => {
            const generica = await (await fetch('/api/__ruta_que_no_existe__')).text();
            const faltan = [];
            for (const ruta of rutas) {
                try {
                    // 7211 es el puerto de una impresora del demo: algunas rutas exigen un número.
                    const r = await fetch(ruta.replaceAll('{x}', '7211'));
                    if (r.status === 200 && await r.text() === generica) faltan.push(ruta);
                } catch (_) { faltan.push(ruta); }
            }
            return faltan;
        }""",
        rutas,
    )


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sitio", type=Path, default=ROOT, help="carpeta del sitio (por defecto, este repo)")
    ap.add_argument("--base", help="ref de git contra el que buscar rutas /api/ nuevas (p. ej. HEAD)")
    ap.add_argument("--informe", type=Path, help="dónde guardar el resultado en JSON")
    ap.add_argument("--canal", help="navegador instalado a usar (msedge, chrome)")
    ap.add_argument("--pausa", type=int, default=2500, help="milisegundos en cada sección")
    args = ap.parse_args()
    for salida in (sys.stdout, sys.stderr):
        salida.reconfigure(encoding="utf-8", errors="replace")

    from playwright.sync_api import sync_playwright

    sitio = args.sitio.resolve()
    problemas = Manejador.problemas
    servidor = Servidor(("127.0.0.1", 0), functools.partial(Manejador, directory=str(sitio)))
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{servidor.server_port}"

    visitadas: list[str] = []
    rutas_nuevas: list[str] | None = None
    faltantes: list[str] | None = None
    try:
        with sync_playwright() as p:
            navegador = p.chromium.launch(**({"channel": args.canal} if args.canal else {}))
            contexto = navegador.new_context(viewport={"width": 1440, "height": 900}, locale="es-MX")

            def interceptar(route):
                url = route.request.url
                if url.startswith(base_url):
                    return route.continue_()
                if url.startswith(EXTERNOS_PERMITIDOS):
                    # Respuesta vacía: la prueba no depende de que Google conteste.
                    return route.fulfill(status=200, content_type="text/css", body="")
                problemas.append(f"Petición a otro servidor: {url}")
                return route.abort()

            contexto.route("**/*", interceptar)
            contexto.on("requestfailed", lambda r: r.failure != "net::ERR_ABORTED"
                        and problemas.append(f"Falló la petición ({r.failure}): {r.url}"))
            pagina = contexto.new_page()
            pagina.on("pageerror", lambda e: problemas.append(f"Error de JavaScript: {e}"))
            pagina.on("console", lambda m: m.type == "error" and problemas.append(
                f"Error en la consola: {m.text}" + (f" ({m.location['url']})" if m.location.get("url") else "")))
            pagina.on("websocket", lambda w: problemas.append(f"Intento de WebSocket: {w.url}"))
            pagina.on("dialog", lambda d: d.dismiss())

            visitadas = recorrer(pagina, base_url, problemas, args.pausa)

            # Se hace al final y con el recorrido ya evaluado: consultar rutas no debe ensuciarlo.
            del_recorrido = list(problemas)
            if args.base:
                rutas_nuevas = sorted(rutas_actuales(sitio) - rutas_en_git(sitio, args.base))
                faltantes = sin_datos_simulados(pagina, rutas_nuevas) if rutas_nuevas else []
            navegador.close()
    except Exception as e:
        del_recorrido = problemas + [f"La prueba no pudo completarse: {str(e).splitlines()[0]}"]
    finally:
        servidor.shutdown()

    unicos = list(dict.fromkeys(del_recorrido))
    informe = {
        "ok": not unicos,
        "secciones": visitadas,
        "problemas": unicos,
        "rutas_nuevas": rutas_nuevas,
        "rutas_sin_datos": faltantes,
    }
    if args.informe:
        args.informe.write_text(json.dumps(informe, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"\nSecciones recorridas: {len(visitadas)}")
    if faltantes is not None:
        print(f"Rutas /api/ nuevas: {len(rutas_nuevas)}; sin datos simulados: {len(faltantes)}")
        for ruta in faltantes:
            print(f"  ? {ruta}")
    if unicos:
        print(f"\n❌ La prueba falló ({len(unicos)} problemas):")
        for problema in unicos:
            print(f"  - {problema}")
        return 1
    print("✅ La prueba pasó.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
