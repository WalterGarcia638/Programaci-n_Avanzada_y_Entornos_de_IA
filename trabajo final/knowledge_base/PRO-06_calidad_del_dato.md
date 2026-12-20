# PRO-06 · Calidad del dato y fuentes de información

> Documento ficticio con fines académicos. No es normativa oficial.

## 1. Objeto

Definir cómo valorar la fiabilidad de los datos que alimentan el centro de
control y qué hacer cuando una fuente falla.

## 2. Fuentes utilizadas

- **Trenalia:** posiciones y retrasos de larga y media distancia, incidencias
  publicadas por Adif y Renfe, y alertas inferidas (trenes parados).
- **RadarDeTrenes:** flota en circulación, incluida Cercanías.
- **Muestra local:** copia guardada de las fuentes, usada solo si las
  anteriores no están disponibles.

Todas las posiciones y horas son **estimaciones** y no son aptas para la
seguridad ferroviaria.

## 3. Reglas de validación

- Se descartan posiciones fuera del territorio español.
- Se descartan retrasos negativos inferiores a −30 min o superiores a 24 h.
- Se eliminan duplicados; en caso de conflicto prevalece Trenalia para larga
  distancia.
- Se descartan incidencias caducadas.

## 4. Fuente no disponible

1. El panel debe indicar claramente qué fuente ha fallado.
2. Si fallan todas, se muestra la muestra local con un aviso visible de que
   los datos **no son actuales**.
3. No se deben tomar decisiones sobre datos con más de 10 minutos de
   antigüedad sin verificarlos por otra vía.

## 5. Uso de la IA

El asistente de IA solo puede responder con los datos que devuelven sus
herramientas y con los documentos de esta base de conocimiento. Si no tiene
datos para responder, debe decirlo, en lugar de inventar.
