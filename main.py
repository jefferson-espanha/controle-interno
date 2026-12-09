import asyncio
import gc
import os
from pathlib import Path
from nicegui import ui
import pandas as pd

PASTA_TRABALHO = Path("dados_tcesp")


def converter_valor_br(serie: pd.Series) -> pd.Series:
  limpo = (
      serie.astype(str)
      .str.strip()
      .str.replace(".", "", regex=False)
      .str.replace(",", ".", regex=False)
  )
  return pd.to_numeric(limpo, errors="coerce").fillna(0.0)


def formatar_moeda_brl(valor: float) -> str:
  numero = float(valor or 0.0)
  sinal = "-" if numero < 0 else ""
  absoluto = abs(numero)
  parte_inteira, parte_decimal = f"{absoluto:,.2f}".split(".")
  inteira_br = parte_inteira.replace(",", ".")
  return f"{sinal}R$ {inteira_br},{parte_decimal}"


def encontrar_coluna_valor(
    df: pd.DataFrame, preferenciais: list[str]
) -> str | None:
  for col in preferenciais:
    if col in df.columns:
      return col
  for col in df.columns:
    if col.lower().startswith("vl_"):
      return col
  return None


def ler_parquet_seguro(
    nome_base: str, colunas_valor_preferenciais: list[str]
) -> tuple[pd.DataFrame, str | None, str]:
  cache_path = PASTA_TRABALHO / f"francisco_morato_{nome_base}.parquet"
  if not cache_path.exists():
    return (
        pd.DataFrame(),
        None,
        f"Arquivo {cache_path.name} não encontrado em {PASTA_TRABALHO}/.",
    )

  df = pd.read_parquet(cache_path)
  if df.empty:
    return df, None, f"{cache_path.name} está vazio."

  col_val = encontrar_coluna_valor(df, colunas_valor_preferenciais)
  if col_val:
    df["vl_num"] = converter_valor_br(df[col_val])
    df["vl_moeda_fmt"] = df["vl_num"].map(formatar_moeda_brl)

  gc.collect()
  return df, col_val, f"Carregado de {cache_path.name}"


def montar_aba_controle(
    titulo: str,
    nome_base: str,
    colunas_valor_preferenciais: list[str],
    colunas_contexto: list[tuple[str, str]],
):
  ui.label(titulo).classes("text-h6 font-bold")
  status = ui.label("Aguardando leitura dos dados...").classes("text-grey-7")
  tabela = ui.table(columns=[], rows=[], pagination={"rowsPerPage": 25}).classes(
      "w-full"
  )

  with ui.row():
    btn_recarregar = ui.button("Recarregar dados")

  async def executar_carga():
    btn_recarregar.disable()
    status.text = f"Carregando {nome_base} de Francisco Morato..."

    try:
      df, col_val, origem = await asyncio.to_thread(
          ler_parquet_seguro,
          nome_base,
          colunas_valor_preferenciais,
      )
    except Exception as exc:
      status.text = f"Erro ao ler {nome_base}: {type(exc).__name__}: {exc}"
      tabela.rows = []
      btn_recarregar.enable()
      return

    if df.empty:
      status.text = (
          f"{origem} Gere o arquivo com 'python preparar_dados.py' e envie ao"
          " repositório."
      )
      tabela.rows = []
      btn_recarregar.enable()
      return

    colunas_def = []
    campos_dados = []

    for campo, rotulo in colunas_contexto:
      if campo in df.columns:
        campos_dados.append(campo)
        colunas_def.append({
            "name": campo,
            "label": rotulo,
            "field": campo,
            "align": "left",
        })

    if not campos_dados:
      for col in list(df.columns)[:6]:
        if col not in ("vl_num", "vl_moeda_fmt"):
          campos_dados.append(col)
          colunas_def.append(
              {"name": col, "label": col, "field": col, "align": "left"}
          )

    if "vl_moeda_fmt" in df.columns:
      campos_dados.append("vl_moeda_fmt")
      colunas_def.append({
          "name": "vl_moeda_fmt",
          "label": col_val or "Valor",
          "field": "vl_moeda_fmt",
          "align": "right",
      })

    tabela.columns = colunas_def
    tabela.rows = df[campos_dados].to_dict(orient="records")
    total = df["vl_num"].sum() if "vl_num" in df.columns else 0.0
    status.text = (
        f"{origem} | Francisco Morato: {len(df)} registros | Total"
        f" ({col_val or 'valor'}): {formatar_moeda_brl(total)}"
    )
    btn_recarregar.enable()

  btn_recarregar.on_click(executar_carga)
  ui.timer(0.15, executar_carga, once=True)


@ui.page("/")
def pagina_principal():
  ui.label("Controle Interno — Francisco Morato (2025)").classes(
      "text-h5 font-bold"
  )

  with ui.tabs().classes("w-full") as abas:
    aba_receitas = ui.tab("Receitas")
    aba_despesas = ui.tab("Despesas")

  with ui.tab_panels(abas, value=aba_receitas).classes("w-full"):
    with ui.tab_panel(aba_receitas):
      montar_aba_controle(
          titulo="Receitas — Francisco Morato (2025)",
          nome_base="receitas-2025",
          colunas_valor_preferenciais=["vl_arrecadacao"],
          colunas_contexto=[
              ("ds_municipio", "Município"),
              ("ds_orgao", "Órgão"),
              ("mes_referencia", "Mês"),
              ("ds_categoria", "Categoria"),
              ("ds_fonte_recurso", "Fonte de Recurso"),
          ],
      )

    with ui.tab_panel(aba_despesas):
      montar_aba_controle(
          titulo="Despesas — Francisco Morato (2025)",
          nome_base="despesas-2025",
          colunas_valor_preferenciais=[
              "vl_despesa",
              "vl_pago",
              "vl_liquidado",
              "vl_empenhado",
          ],
          colunas_contexto=[
              ("ds_municipio", "Município"),
              ("ds_orgao", "Órgão"),
              ("mes_referencia", "Mês"),
              ("ds_funcao", "Função"),
              ("ds_fornecedor", "Fornecedor"),
              ("ds_elemento", "Elemento"),
          ],
      )


ui.run(
    host="0.0.0.0",
    port=int(os.environ.get("PORT", 8080)),
    reload=False,
    show=False,
)
