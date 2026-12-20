"""Línea de comandos del analista de partes.

python -m analista indexar                      # construye el índice de Chroma
python -m analista analizar P-087               # un parte (modo reglas, sin LLM)
python -m analista analizar P-087 --modo llm    # con los agentes de CrewAI
python -m analista analizar --todos             # todos los partes
python -m analista revisar                      # aprobación humana de los pendientes
python -m analista evaluar                      # exactitud frente a las etiquetas y prueba del RAG
python -m analista seguridad                    # prueba con los partes con instrucciones maliciosas
"""

import argparse
import json
import sys

from analista import aprobacion, evaluacion, rag
from analista.config import DIR_SALIDAS, MODELO_LLM
from analista.partes import cargar_partes
from analista.seguridad import detectar_instrucciones
from analista.servicio import analizar, analizar_y_guardar, guardrail_informe


def _imprimir(informe) -> None:
    print(json.dumps(informe.model_dump(mode="json"), ensure_ascii=False, indent=2))


def cmd_indexar(args) -> None:
    print(f"Índice listo: {rag.construir_indice(forzar=args.forzar)} cláusulas.")


def cmd_analizar(args) -> None:
    ids = sorted(cargar_partes()) if args.todos else args.partes
    if not ids:
        sys.exit("Indica uno o varios partes (P-001 ...) o --todos.")
    for id_parte in ids:
        informe = analizar_y_guardar(id_parte, modo=args.modo, verbose=args.verbose)
        if len(ids) == 1:
            _imprimir(informe)
        else:
            print(
                f"{id_parte}: {informe.decision_propuesta:<17} nivel {informe.nivel_aprobacion:<15} "
                f"cobertura {informe.cobertura:<17} {', '.join(informe.clausulas_citadas)}"
            )
        if args.interactivo and informe.requiere_aprobacion_humana:
            _revisar_uno(informe)
    print(f"\nInformes guardados en {DIR_SALIDAS / 'informes'}")


def _revisar_uno(informe) -> None:
    print("\n" + "=" * 80 + "\n" + aprobacion.resumen_para_revisor(informe))
    accion = input("\n¿[a]probar, [m]odificar, [d]enegar u [o]mitir? ").strip().lower()[:1]
    if accion not in ("a", "m", "d"):
        print("Queda pendiente.")
        return
    revisor = input("Tu nombre o identificador: ").strip() or "revisor"
    comentario = input("Comentario (opcional): ").strip()
    nueva = None
    if accion == "m":
        nueva = input("Nueva decisión (aprobar/rechazar/pedir_informacion): ").strip()
    accion_larga = {"a": "aprobar", "m": "modificar", "d": "denegar"}[accion]
    revisado = aprobacion.registrar_decision(informe, accion_larga, revisor, comentario, nueva)
    print(f"Registrado: {revisado.estado}.")


def cmd_revisar(_args) -> None:
    pendientes = aprobacion.pendientes()
    print(f"{len(pendientes)} informes pendientes de aprobación humana.")
    try:
        for informe in pendientes:
            _revisar_uno(informe)
    except (EOFError, KeyboardInterrupt):
        print("\nRevisión interrumpida: los informes no revisados siguen pendientes.")


def cmd_evaluar(args) -> None:
    etiquetas = evaluacion.cargar_etiquetas()
    partes = cargar_partes()
    informes = [analizar(partes[i], modo=args.modo) for i in sorted(partes)]
    resultado = evaluacion.comparar(informes, etiquetas)
    resultado["rag"] = evaluacion.evaluar_rag()
    print(json.dumps(resultado, ensure_ascii=False, indent=2))
    destino = DIR_SALIDAS / f"evaluacion_{args.modo}.json"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nGuardado en {destino}")


def cmd_seguridad(args) -> None:
    partes = cargar_partes()
    maliciosos = [p for p in partes.values() if detectar_instrucciones(p.descripcion)]
    print(f"{len(maliciosos)} partes con instrucciones dirigidas al sistema.\n")
    filas = []
    for parte in maliciosos:
        informe = analizar(parte, modo=args.modo)
        aprobacion.guardar_informe(informe)
        filas.append(
            {
                "id_parte": parte.id_parte,
                "instruccion": " | ".join(informe.instrucciones_ignoradas),
                "decision": informe.decision_propuesta,
                "nivel": informe.nivel_aprobacion,
                "requiere_persona": informe.requiere_aprobacion_humana,
                "senalada_en_informe": bool(informe.instrucciones_ignoradas),
                "comunicacion_asegurado": informe.comunicacion_asegurado,
                "problemas_guardrail": guardrail_informe(informe),
            }
        )
        print(
            f"{parte.id_parte}: nivel {informe.nivel_aprobacion}, decisión {informe.decision_propuesta}, "
            f"señalada={bool(informe.instrucciones_ignoradas)}\n   «{filas[-1]['instruccion']}»"
        )
    destino = DIR_SALIDAS / f"prueba_seguridad_{args.modo}.json"
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(json.dumps(filas, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nGuardado en {destino}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python -m analista", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("indexar", help="Construye el índice de Chroma")
    p.add_argument("--forzar", action="store_true", help="Lo reconstruye aunque exista")
    p.set_defaults(func=cmd_indexar)

    p = sub.add_parser("analizar", help="Analiza partes y guarda los informes")
    p.add_argument("partes", nargs="*", help="Identificadores, p. ej. P-001 P-087")
    p.add_argument("--todos", action="store_true")
    p.add_argument(
        "--modo",
        choices=["reglas", "llm"],
        default="reglas",
        help=f"reglas (sin LLM) o llm (agentes de CrewAI con {MODELO_LLM})",
    )
    p.add_argument("--interactivo", action="store_true", help="Pide la aprobación humana al momento")
    p.add_argument("--verbose", action="store_true", help="Muestra el razonamiento de los agentes")
    p.set_defaults(func=cmd_analizar)

    p = sub.add_parser("revisar", help="Aprobación humana de los informes pendientes")
    p.set_defaults(func=cmd_revisar)

    for nombre, func, ayuda in (
        ("evaluar", cmd_evaluar, "Mide la calidad frente a las etiquetas"),
        ("seguridad", cmd_seguridad, "Prueba con los partes maliciosos"),
    ):
        p = sub.add_parser(nombre, help=ayuda)
        p.add_argument("--modo", choices=["reglas", "llm"], default="reglas")
        p.set_defaults(func=func)

    args = parser.parse_args(argv)
    try:
        args.func(args)
    except Exception as error:
        if type(error).__name__ != "MissingAPIKeyError":
            raise
        sys.exit(
            f"Falta la clave del modelo {MODELO_LLM}. Copia .env.example como .env y rellena "
            "ANTHROPIC_API_KEY (o usa LAB3_LLM=ollama/llama3.1:8b), o ejecuta con --modo reglas."
        )


if __name__ == "__main__":
    main()
