"""Genera evaluacion/etiquetas.csv con el generador de datos de la actividad (Mandato/).

El generador usa una semilla fija: se ejecuta en una carpeta temporal y se comprueba que los datos
que produce son idénticos a los del repositorio antes de copiar las etiquetas.

    python scripts/generar_etiquetas.py
"""

import filecmp
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
GENERADOR = RAIZ / "Mandato" / "generar_datos.py"
DESTINO = RAIZ / "evaluacion" / "etiquetas.csv"


def main() -> None:
    if not GENERADOR.exists():
        sys.exit(f"No se encuentra {GENERADOR}.")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "gen").mkdir()
        shutil.copy(GENERADOR, tmp / "gen" / GENERADOR.name)
        subprocess.run([sys.executable, "-I", str(tmp / "gen" / GENERADOR.name)], cwd=tmp, check=True)
        for carpeta in ("data", "partes/txt"):
            comparacion = filecmp.dircmp(tmp / carpeta, RAIZ / carpeta)
            distintos = comparacion.diff_files + comparacion.left_only + comparacion.right_only
            if distintos:
                sys.exit(f"Los datos generados no coinciden con los del repositorio en {carpeta}: {distintos}")
        DESTINO.parent.mkdir(exist_ok=True)
        shutil.copy(tmp / "solucion_docente" / "etiquetas.csv", DESTINO)
    print(f"Etiquetas guardadas en {DESTINO}")


if __name__ == "__main__":
    main()
