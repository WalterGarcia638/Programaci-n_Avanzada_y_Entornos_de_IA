<img src="https://iddigitalschool.com/wp-content/uploads/2024/03/UCJC-Horizontal_Granate.png" alt="Universidad Camilo José Cela" width="300">

# Laboratorio 2 · Gastos personales

Programación Avanzada y Entornos de Desarrollo para la IA · Tema 2

Este laboratorio analiza un conjunto de datos de gastos personales de 10.000 personas, en cinco pasos:

1. Diagnóstico de calidad.
2. Limpieza, sin eliminar filas y marcando los problemas.
3. Análisis exploratorio de qué explica la puntuación de salud financiera.
4. Preparación para modelado sin fuga de información.
5. Presentación de los resultados en un dashboard con Shiny for Python.

Datos: [Personal Expense Data](https://www.kaggle.com/datasets/sanjay3454chauhan/personal-expense-data) (Kaggle).

## Estructura

| Archivo | Contenido |
|---|---|
| `src/lab2_gastos_personales.ipynb` | Notebook completo y ejecutado: diagnóstico, limpieza, análisis, preparación y respuestas |
| `src/app_shiny.py` | Dashboard de Shiny, generado desde el notebook con `%%writefile` |
| `data/raw/personal_spending_dataset.csv` | Datos originales |
| `data/processed/gastos_limpio.csv` | Datos limpios: tipos corregidos, variables derivadas y marcas de calidad |
| `data/processed/modelado/train.csv`, `test.csv` | Conjuntos codificados y escalados (80/20) con el objetivo `financial_health_score` |
| `requirements.txt` | Dependencias |

## Instalación

Se necesita Python 3.10 o superior.

```bash
python -m venv .venv
source .venv/bin/activate        # en Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Ejecutar el notebook

```bash
jupyter lab src/lab2_gastos_personales.ipynb
```

Ejecuta todas las celdas en orden con *Run > Run All Cells*. El notebook lee `data/raw/` y escribe `data/processed/` y `src/app_shiny.py`. Las rutas son relativas a `src/`, así que hay que abrirlo desde esa carpeta, que es lo que hace Jupyter por defecto.

## Ejecutar el dashboard

```bash
shiny run src/app_shiny.py       # abre http://127.0.0.1:8000
```

El dashboard incluye:
- Filtros por ocupación, zona y edad, y un interruptor para excluir las filas con problemas de calidad.
- Cinco indicadores: personas, ingreso mediano, tasa de ahorro, salud financiera media y porcentaje con inversiones.
- Tres gráficos y una tabla resumen agrupable por ocupación, zona, edad, fuente de ingresos o estrés.

Necesita `data/processed/gastos_limpio.csv`, así que hay que ejecutar antes el notebook.

## Resultados principales

- **Calidad:** no hay nulos, duplicados ni variantes de escritura, pero sí estos problemas:

  | Problema | Filas |
  |---|---|
  | Gasto + ahorro supera el ingreso | 2.112 |
  | Desempleados con salario como fuente de ingresos | 602 |
  | `financial_health_score` recortado a 0 | 528 |
  | `savings_rate` recortado a 0 | 246 |

  No se elimina ninguna fila: se marcan con columnas `flag_…`. Los atípicos de ingresos, gastos y deuda se conservan, porque son la cola de distribuciones lognormales; en gráficos y modelado se usa escala logarítmica.
- **Salud financiera:** depende de los hábitos, no del dinero. Una regresión lineal con solo cuatro variables explica el 74,6 % de la varianza: tasa de ahorro, inversión, fondo de emergencia y estrés alto. Ingreso, deuda, edad y ocupación no aportan nada.
- **Datos sintéticos:** las proporciones de gasto son uniformes con límites redondos (vivienda entre el 25 % y el 40 % del ingreso) y los repartos son exactos (`emergency_fund` sale 5.000/5.000). Además, ocupación y fuente de ingresos son independientes. Las conclusiones describen cómo se generaron los datos, no a personas reales.
