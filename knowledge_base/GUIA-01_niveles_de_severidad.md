# GUIA-01 · Niveles de severidad y escalado

> Documento ficticio con fines académicos. No es normativa oficial.

## 1. Escala

| Nivel | Significado | Tiempo de respuesta |
|---|---|---|
| BAJA | Alerta temprana, sin impacto relevante | Revisión en el siguiente ciclo |
| MEDIA | Impacto en un servicio o zona | Menos de 15 minutos |
| ALTA | Impacto en varios servicios o retraso grave | Menos de 5 minutos |
| CRÍTICA | Tren detenido ≥ 60 min o retraso ≥ 60 min | Inmediato |

## 2. Escalado

- **BAJA y MEDIA:** las gestiona el operador del puesto.
- **ALTA:** se informa al responsable de turno.
- **CRÍTICA:** se informa al responsable de turno y se activa la coordinación
  con el operador ferroviario y, si procede, con emergencias.

## 3. Priorización

Cuando hay varias anomalías a la vez, se atienden en este orden:

1. Severidad (de CRÍTICA a BAJA).
2. Número de trenes o líneas afectados.
3. Número estimado de viajeros afectados (alta velocidad y Cercanías en hora
   punta primero).

## 4. Papel del asistente de IA

El asistente **propone** acciones y cita el procedimiento aplicable, pero
**nunca ejecuta** acciones sobre la red. Toda decisión la toma una persona.
