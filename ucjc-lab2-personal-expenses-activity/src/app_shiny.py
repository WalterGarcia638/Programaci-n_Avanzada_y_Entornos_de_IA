"""Dashboard de Shiny for Python para explorar los gastos personales.

Lánzalo desde la raíz del proyecto con:  shiny run src/app_shiny.py
"""

from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
import seaborn as sns
from matplotlib.ticker import PercentFormatter
from shiny import App, reactive, render, ui

RUTA_DATOS = Path(__file__).resolve().parent.parent / "data" / "processed" / "gastos_limpio.csv"
NIVELES = ["Low", "Medium", "High"]
GASTOS = {
    "housing_expense": "Vivienda",
    "food_expense": "Comida",
    "transport_expense": "Transporte",
    "entertainment_expense": "Ocio",
    "shopping_expense": "Compras",
    "healthcare_expense": "Salud",
}
AGRUPAR_POR = {
    "occupation": "Ocupación",
    "area": "Zona",
    "age_group": "Grupo de edad",
    "income_source": "Fuente de ingresos",
    "financial_stress": "Estrés financiero",
}

datos = pd.read_csv(RUTA_DATOS)
datos["financial_stress"] = pd.Categorical(datos["financial_stress"], categories=NIVELES, ordered=True)
SI_NO = {True: "Sí", False: "No"}
sns.set_theme(style="whitegrid")

app_ui = ui.page_sidebar(
    ui.sidebar(
        ui.input_checkbox_group(
            "ocupacion", "Ocupación", sorted(datos["occupation"].unique()),
            selected=sorted(datos["occupation"].unique()),
        ),
        ui.input_checkbox_group(
            "area", "Zona", ["Rural", "Suburban", "Urban"], selected=["Rural", "Suburban", "Urban"],
        ),
        ui.input_slider("edad", "Edad", int(datos["age"].min()), int(datos["age"].max()),
                        value=(int(datos["age"].min()), int(datos["age"].max()))),
        ui.input_switch("excluir", "Excluir filas con problemas de calidad", value=False),
        ui.input_select("agrupar", "Agrupar la tabla por", AGRUPAR_POR, selected="occupation"),
        title="Filtros",
        width=300,
    ),
    ui.layout_columns(
        ui.value_box("Personas", ui.output_text("kpi_personas")),
        ui.value_box("Ingreso mediano", ui.output_text("kpi_ingreso")),
        ui.value_box("Tasa de ahorro media", ui.output_text("kpi_ahorro")),
        ui.value_box("Salud financiera media", ui.output_text("kpi_salud")),
        ui.value_box("Con inversiones", ui.output_text("kpi_inversion")),
    ),
    ui.layout_columns(
        ui.card(ui.card_header("Salud financiera según inversión y fondo de emergencia"),
                ui.output_plot("grafico_salud")),
        ui.card(ui.card_header("Ahorro y salud financiera"), ui.output_plot("grafico_ahorro")),
    ),
    ui.layout_columns(
        ui.card(ui.card_header("Proporción del ingreso por categoría de gasto"), ui.output_plot("grafico_gasto")),
        ui.card(ui.card_header("Resumen por grupo"), ui.output_data_frame("tabla_resumen")),
    ),
    title="Gastos personales · Salud financiera",
    fillable=False,
)


def server(input, output, session):
    @reactive.calc
    def filtrados():
        d = datos[
            datos["occupation"].isin(input.ocupacion())
            & datos["area"].isin(input.area())
            & datos["age"].between(*input.edad())
        ]
        if input.excluir():
            d = d[~d["has_quality_issue"]]
        return d

    def si_hay(func):
        d = filtrados()
        return func(d) if len(d) else "-"

    @render.text
    def kpi_personas():
        return f"{len(filtrados()):,}".replace(",", ".")

    @render.text
    def kpi_ingreso():
        return si_hay(lambda d: f"{d['monthly_income'].median():,.0f}".replace(",", "."))

    @render.text
    def kpi_ahorro():
        return si_hay(lambda d: f"{d['savings_rate'].mean():.1%}")

    @render.text
    def kpi_salud():
        return si_hay(lambda d: f"{d['financial_health_score'].mean():.1f}")

    @render.text
    def kpi_inversion():
        return si_hay(lambda d: f"{d['investment'].mean():.0%}")

    @render.plot
    def grafico_salud():
        d = filtrados()
        fig, ax = plt.subplots()
        if len(d):
            d = d.assign(investment=d["investment"].map(SI_NO), emergency_fund=d["emergency_fund"].map(SI_NO))
            sns.barplot(x="investment", y="financial_health_score", hue="emergency_fund", data=d,
                        order=["No", "Sí"], hue_order=["No", "Sí"], ax=ax)
            ax.set_xlabel("Tiene inversiones")
            ax.set_ylabel("Salud financiera media")
            ax.legend(title="Fondo de emergencia")
        return fig

    @render.plot
    def grafico_ahorro():
        d = filtrados()
        fig, ax = plt.subplots()
        if len(d):
            muestra = d.sample(min(len(d), 1500), random_state=0)
            sns.scatterplot(x="savings_rate", y="financial_health_score", hue="financial_stress",
                            hue_order=NIVELES, data=muestra, alpha=0.6, ax=ax)
            ax.set_xlabel("Tasa de ahorro")
            ax.set_ylabel("Salud financiera")
            ax.xaxis.set_major_formatter(PercentFormatter(1))
            ax.legend(title="Estrés financiero")
        return fig

    @render.plot
    def grafico_gasto():
        d = filtrados()
        fig, ax = plt.subplots()
        if len(d):
            proporcion = d[list(GASTOS)].div(d["monthly_income"], axis=0).mean().rename(GASTOS).sort_values()
            proporcion.plot.barh(ax=ax)
            ax.xaxis.set_major_formatter(PercentFormatter(1))
            ax.set_xlabel("Proporción media del ingreso")
        return fig

    @render.data_frame
    def tabla_resumen():
        d = filtrados()
        if not len(d):
            return pd.DataFrame()
        tabla = (
            d.groupby(input.agrupar(), observed=True)
            .agg(
                personas=("age", "size"),
                ingreso_mediano=("monthly_income", "median"),
                ahorro_medio=("savings_rate", "mean"),
                deuda_mediana=("debt", "median"),
                salud_media=("financial_health_score", "mean"),
                con_problemas=("has_quality_issue", "mean"),
            )
            .round(2)
            .reset_index()
            .rename(columns={
                input.agrupar(): AGRUPAR_POR[input.agrupar()],
                "personas": "Personas",
                "ingreso_mediano": "Ingreso med.",
                "ahorro_medio": "Ahorro",
                "deuda_mediana": "Deuda med.",
                "salud_media": "Salud",
                "con_problemas": "% marcadas",
            })
        )
        return render.DataGrid(tabla, width="100%")


app = App(app_ui, server)
