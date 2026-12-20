"""App de Streamlit para explorar el catálogo de libros de books.toscrape.com."""

import altair as alt
import pandas as pd
import streamlit as st

st.set_page_config(page_title="Catálogo de libros", page_icon="📚", layout="wide")
st.title("📚 Catálogo de libros")
st.caption("Datos obtenidos por scraping de https://books.toscrape.com (tienda ficticia).")


@st.cache_data
def cargar_datos():
    return pd.read_csv("data/processed/libros.csv")


df = cargar_datos()
precio_min_total, precio_max_total = float(df["precio"].min()), float(df["precio"].max())

with st.sidebar:
    st.header("Filtros")
    busqueda = st.text_input("Buscar en el título")
    categorias = st.multiselect("Categorías", sorted(df["categoria"].unique()))
    precio_min, precio_max = st.slider(
        "Precio (£)", precio_min_total, precio_max_total, (precio_min_total, precio_max_total)
    )
    valoracion_min = st.slider("Valoración mínima", 1, 5, 1)
    unidades_min = st.slider("Unidades en stock (mínimo)", 0, int(df["unidades"].max()), 0)

filtro = (
    df["precio"].between(precio_min, precio_max)
    & (df["valoracion"] >= valoracion_min)
    & (df["unidades"] >= unidades_min)
)
if categorias:
    filtro &= df["categoria"].isin(categorias)
if busqueda:
    filtro &= df["titulo"].str.contains(busqueda, case=False, regex=False)
seleccion = df[filtro]

col1, col2, col3, col4 = st.columns(4)
col1.metric("Libros", len(seleccion))
col2.metric("Precio medio (£)", f"{seleccion['precio'].mean():.2f}" if len(seleccion) else "-")
col3.metric("Valoración media", f"{seleccion['valoracion'].mean():.1f} ★" if len(seleccion) else "-")
col4.metric("Unidades en stock", int(seleccion["unidades"].sum()))

if seleccion.empty:
    st.warning("Ningún libro cumple los filtros.")
    st.stop()

izq, der = st.columns(2)
with izq:
    st.subheader("Libros por valoración")
    st.bar_chart(seleccion["valoracion"].value_counts().sort_index(), x_label="Valoración", y_label="Libros")
with der:
    st.subheader("Precio frente a valoración")
    st.altair_chart(
        alt.Chart(seleccion)
        .mark_circle(opacity=0.6)
        .encode(
            x=alt.X("valoracion:O", title="Valoración"),
            y=alt.Y("precio:Q", title="Precio (£)"),
            color=alt.Color("categoria:N", legend=None),
            tooltip=["titulo", "categoria", "precio", "valoracion", "unidades"],
        ),
        width="stretch",
    )

st.subheader("Categorías")
por_categoria = (
    seleccion.groupby("categoria")
    .agg(libros=("titulo", "count"), precio_medio=("precio", "mean"))
    .sort_values("libros", ascending=False)
    .head(15)
)
st.bar_chart(por_categoria["libros"], horizontal=True, x_label="Libros", y_label="")

st.subheader("Detalle")
st.dataframe(
    seleccion[["titulo", "categoria", "precio", "valoracion", "unidades", "num_resenas", "url"]],
    column_config={
        "titulo": "Título",
        "categoria": "Categoría",
        "precio": st.column_config.NumberColumn("Precio", format="£%.2f"),
        "valoracion": st.column_config.NumberColumn("Valoración", format="%d ★"),
        "unidades": "Unidades",
        "num_resenas": "Reseñas",
        "url": st.column_config.LinkColumn("Ficha", display_text="Abrir"),
    },
    hide_index=True,
    width="stretch",
)

with st.expander("Ver la descripción de un libro"):
    titulo = st.selectbox("Libro", seleccion["titulo"].sort_values())
    fila = seleccion[seleccion["titulo"] == titulo].iloc[0]
    st.markdown(f"**{fila['titulo']}** · {fila['categoria']} · £{fila['precio']:.2f} · {fila['valoracion']} ★")
    st.write(fila["descripcion"] if isinstance(fila["descripcion"], str) else "Sin descripción.")
