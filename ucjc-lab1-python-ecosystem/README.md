<img src="https://iddigitalschool.com/wp-content/uploads/2024/03/UCJC-Horizontal_Granate.png" alt="Universidad Camilo José Cela" width="300">

# Laboratorio 1 · Catálogo de libros

Programación Avanzada y Entornos de Desarrollo para la IA · Tema 1

Scraping de la tienda ficticia https://books.toscrape.com, procesamiento y análisis
de los datos en un notebook, y una app de Streamlit para explorarlos.

## Qué incluye

| Paso | Dónde | Contenido |
|---|---|---|
| 1. Entorno | `requirements.txt`, `.venv/` | Entorno virtual y dependencias |
| 2. Scraping | Notebook, sección 2 | 50 categorías con paginación y, como reto, la ficha de cada libro (UPC, unidades en stock, reseñas, descripción) |
| 3. Procesamiento | Notebook, sección 3 | Precio numérico, valoración 1-5, unidades en stock, categorías erróneas agrupadas, codificación y duplicados |
| 4. Análisis | Notebook, sección 4 | Estadísticos, 4 gráficos y respuestas a las preguntas |
| 5. Datos | `data/raw/`, `data/processed/` | CSV crudo y CSV procesado |
| 6. App | `app.py` | Filtros (búsqueda, categoría, precio, valoración, stock), métricas, gráficos, tabla y descripción |
| 7. Reflexión | Notebook, sección 7 | Librerías usadas y por qué |

## Instalación

Requisitos: Python 3.10 o superior.

```bash
python3 -m venv .venv
source .venv/bin/activate        # en Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Uso

**Notebook:** abre `lab1_catalogo_libros.ipynb` en tu IDE o en JupyterLab y selecciona
el Python de `.venv`. Los datos crudos ya están en `data/raw/libros_raw.csv`, así que el
notebook no repite el scraping. Para repetirlo, borra ese fichero (tarda unos 10-15
minutos por las pausas entre peticiones).

**App:**

```bash
streamlit run app.py
```

Se abre en http://localhost:8501.

## Estructura

```
├── lab1_catalogo_libros.ipynb   Notebook completo y ejecutado
├── app.py                       App de Streamlit (generada desde el notebook con %%writefile)
├── requirements.txt
├── data/
│   ├── raw/libros_raw.csv       Datos tal como salen del scraping
│   └── processed/libros.csv     Datos limpios que lee la app
└── README.md
```

## Scraping responsable

- `robots.txt` no existe en la web (404), así que no define restricciones.
- Las peticiones se identifican con un `User-Agent` propio.
- Hay una pausa de 0,5 s entre peticiones y se reutiliza la conexión con `requests.Session`.
- Los datos se guardan en local para no repetir el scraping.
