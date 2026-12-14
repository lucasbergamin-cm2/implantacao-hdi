"""Painel de Implantação e Onboarding (HDI): Jira + banco → integracao_implantacao.py → Google Sheets → Streamlit."""
import html
import re
from datetime import timedelta
from pathlib import Path

import gspread
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

try:  # busca que filtra a cada tecla; sem o pacote, cai no campo padrão (filtra ao dar Enter)
    from st_keyup import st_keyup
except Exception:  # pacote ausente ou incompatível com a versão do Streamlit
    st_keyup = None

st.set_page_config(page_title="Implantação", page_icon="🚀", layout="wide")

# =============================================================================
# PALETA E CONSTANTES
# =============================================================================
AZUL, CIANO, CINZA, LIMA, LIMA_CLARO = "#078CA9", "#53D1EC", "#F2F2F2", "#C5DF16", "#DDF156"
AZUL_ESCURO, LIMA_ESCURO = "#056A80", "#8FA30E"
TINTA, TINTA_SUAVE, ALERTA = "#1E2A32", "#5B6B75", "#C0392B"
FUSO = "America/Sao_Paulo"
MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"]
DIAS_ALERTA = 7  # chamado parado na mesma fila há esse número de dias entra no alerta
DIAS_SEM_USO = 7  # revenda sem atendimento há mais que isso entra no alerta de uso
DIAS_ALERTA_ENTRADA = 10  # alertas do pop-up de entrada (onboarding sem uso, Hypercare longo)
DIAS_PARADO_CRITICO = 30  # card parado na mesma fila há mais que isso entra no pop-up
# Analistas acompanhados no painel (comparação pelo início do nome do responsável no Jira).
# "Lia" ainda não tem usuário no Jira: aparece com zero até receber cards.
ANALISTAS = ["Arthur Domingues", "Carol Rodrigues", "Lia"]
META_ADERENCIA = 0.7  # checklists de recepção ÷ passagens de chassi no DMS, no mês
# Módulos do mês (colunas do banco) mostrados no uso por revenda
MODULOS_USO = {
    "QTD_CHECKLIST_RECEPCAO": "Checklist recepção", "QTD_ORCAMENTO_RECEPCAO": "Orçamento recepção",
    "QTD_ORCAMENTO_COMPLEMENTAR": "Orçamento complementar", "QTD_CHECKLIST_OFICINA": "Checklist oficina",
    "QTD_CHECKLIST_QUALIDADE": "Checklist qualidade", "QTD_CHECKLIST_ENTREGA": "Checklist entrega",
    "QTD_CHECKLIST_PESQUISA": "Pesquisa", "QTD_OS": "OS Mobato",
}

# Quadros do Jira (filas do service desk HDI) e os status que compõem cada um
QUADROS = {
    "2. Novas implantações": [
        "Análise de Implantação", "Aguardando Dados do Cliente", "Implantação Sem Contrato", "Cadastro de Parceiro",
        "Atualizar Dados", "Analisar/Qualificar Dados", "Liberado Jurídico", "Documento Recusado",
        "Em Assinatura [E]", "Aguardando Termo Assinado", "Pendente", "Pendência Solicitante", "Pendência Cliente",
        "BackOffice",
    ],
    "3. Liberado p/ implantação": [
        "Fila de Implantação", "Configuração de ambiente", "Validação de Ambiente", "Integração",
        "Validação Checklist de Implantação", "Implantação Presencial", "Dependência externa", "Pendência DMS",
    ],
    "4. Onboarding": ["Fila Onboarding", "Kickoff", "Treinamento", "Hypercare", "Certificação", "Handoff"],
}
COR_QUADRO = {"2. Novas implantações": CIANO, "3. Liberado p/ implantação": AZUL, "4. Onboarding": LIMA_ESCURO}
QUADRO_DO_STATUS = {s: q for q, lista in QUADROS.items() for s in lista}
ORDEM_STATUS = [s for lista in QUADROS.values() for s in lista]
# Ordem do fluxo para os SLAs de etapa (nomes como estão no Jira, sem o "[HDI]")
ORDEM_ETAPAS_SLA = ["Aguardando termo assinado", "Fila Implantação", "Configuração de ambiente", "Integração",
                    "Validação", "Validação de Checklist", "Implantação presencial", "Dependência externa",
                    "Fila Onboarding", "Kickoff", "Treinamento", "Hypercare", "Certificação", "Handoff"]
# Filas que não entram nos alertas de parado nem no tempo médio por fila
FILAS_FORA_ALERTA = {"BackOffice"}
ENCERRADOS = {"Implantação Finalizada", "Implantação Cancelada", "Implantação Não Autorizada", "Fechado Sem Resposta",
              "Resolvido", "Transferido para o Suporte"}


def agora() -> pd.Timestamp:
    """Data e hora de Brasília, sem fuso (o Streamlit Cloud roda em UTC)."""
    return pd.Timestamp.now(tz=FUSO).tz_localize(None)


SOMBRA = "0 1px 2px rgba(5,60,75,.06), 0 6px 18px rgba(5,60,75,.10)"
CSS = f"""
<style>
.block-container {{ padding-top: 1.4rem; padding-bottom: 3rem; max-width: 1480px; }}
section[data-testid="stSidebar"] {{ background: #fff; box-shadow: 2px 0 14px rgba(5,60,75,.08); }}
[data-testid="stSidebarHeader"] img, [data-testid="stLogo"] {{ height: 2.6rem; max-width: 100%; }}

.hdr {{ background: {AZUL}; border-radius: 14px; padding: 20px 26px; display: flex; gap: 16px;
        justify-content: space-between; align-items: center; flex-wrap: wrap;
        box-shadow: 0 8px 24px rgba(7,140,169,.30); margin-bottom: 14px;
        border-bottom: 5px solid {LIMA}; }}
.hdr h1 {{ color: #fff; font-size: 30px; font-weight: 700; margin: 0; padding: 0; line-height: 1.15; }}
.hdr p {{ color: rgba(255,255,255,.88); margin: 4px 0 0; font-size: 14px; }}
.hdr .lido {{ background: rgba(255,255,255,.16); color: #fff; font-size: 13px; padding: 6px 12px;
              border-radius: 8px; white-space: nowrap; }}

.kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(148px, 1fr)); gap: 16px; margin: 4px 0 18px; }}
.kpi {{ background: #fff; border-radius: 12px; padding: 14px 18px 14px; box-shadow: {SOMBRA};
        border-left: 5px solid var(--c); }}
.kpi-t {{ font-size: 13px; color: {TINTA_SUAVE}; font-weight: 600; line-height: 1.3; }}
.kpi-v {{ font-size: 30px; font-weight: 700; color: {TINTA}; line-height: 1.15; margin-top: 6px;
          font-variant-numeric: tabular-nums; }}
.kpi-d {{ font-size: 12.5px; margin-top: 4px; color: {TINTA_SUAVE}; }}
.kpi-d.bom {{ color: {AZUL_ESCURO}; font-weight: 600; }}
.kpi-d.ruim {{ color: {ALERTA}; font-weight: 600; }}

div[class*="st-key-card_"] {{ background: #fff; border-radius: 12px; padding: 16px 18px 10px; box-shadow: {SOMBRA}; }}
.card-t {{ font-weight: 700; font-size: 16px; color: {TINTA}; line-height: 1.3; }}
.card-s {{ font-size: 12.5px; color: {TINTA_SUAVE}; margin-top: 2px; }}

/* abas: seletores por role valem para o Streamlit antigo (BaseWeb) e o novo (react-aria) */
.stTabs [role="tablist"] {{ gap: 4px; background: #fff; padding: 6px; border-radius: 12px; border: 0;
                            box-shadow: {SOMBRA}; margin-bottom: 14px; flex-wrap: wrap; }}
.stTabs [role="tab"] {{ height: 38px; padding: 0 16px; border-radius: 8px; display: flex; align-items: center; }}
.stTabs [role="tab"]:hover {{ background: #E8F4F7; }}
.stTabs [role="tab"][aria-selected="true"] {{ background: {AZUL}; }}
.stTabs [role="tab"][aria-selected="true"] p {{ color: #fff; font-weight: 600; }}
.stTabs [data-baseweb="tab-highlight"], .stTabs [data-baseweb="tab-border"],
.stTabs .react-aria-SelectionIndicator {{ display: none; }}

.hm-wrap {{ overflow-x: auto; }}
.hm {{ width: 100%; border-collapse: separate; border-spacing: 0; font-size: 13.5px; color: {TINTA}; margin: 0; }}
.hm, .hm * {{ border: 0 !important; }}
.hm tr {{ background: transparent !important; }}
.hm th {{ text-align: right; font-weight: 600; color: {TINTA_SUAVE}; padding: 6px 10px; white-space: nowrap; }}
.hm th:first-child, .hm td.rot {{ text-align: left; }}
.hm td {{ padding: 7px 10px; }}
.hm td.n {{ text-align: right; font-variant-numeric: tabular-nums; min-width: 64px; box-shadow: inset 0 0 0 2px #fff; }}
.hm tbody td.rot {{ box-shadow: inset 0 -1px 0 {CINZA}; }}
.hm tfoot td {{ font-weight: 700; box-shadow: inset 0 2px 0 #D5DEE2 !important; }}

.cal-wrap {{ overflow-x: auto; }}
.cal {{ display: grid; grid-template-columns: repeat(7, minmax(110px, 1fr)); gap: 5px; min-width: 780px; }}
.cal-h {{ font-size: 12px; font-weight: 600; color: {TINTA_SUAVE}; text-align: center; padding: 2px 0 4px; }}
.cal-d {{ background: #fff; border: 1px solid #E3E9ED; border-radius: 8px; min-height: 96px; padding: 4px 5px 6px; }}
.cal-d.vazio {{ background: transparent; border: 0; }}
.cal-d.hoje {{ border: 2px solid {AZUL}; }}
.cal-d.fds {{ background: #F7F9FA; }}
.cal-n {{ font-size: 12px; font-weight: 600; color: {TINTA_SUAVE}; }}
.cal-d.hoje .cal-n {{ color: {AZUL}; }}
.chip {{ display: block; font-size: 11.5px; line-height: 1.35; padding: 2px 6px; margin-top: 3px; border-radius: 5px;
         white-space: nowrap; overflow: hidden; text-overflow: ellipsis; text-decoration: none !important; }}
.chip.atrasada {{ background: #FADBD8; color: {ALERTA} !important; }}
.chip.andamento {{ background: #D6EEF3; color: {AZUL_ESCURO} !important; }}
.chip.proxima {{ background: #EEF6C6; color: #4E5C07 !important; }}
.chip.agendada {{ background: #EEF1F3; color: {TINTA} !important; }}
.chip-mais {{ font-size: 11px; color: {AZUL}; margin-top: 3px; cursor: pointer; font-weight: 600; }}
details.cal-mais > summary {{ list-style: none; }}
details.cal-mais > summary::-webkit-details-marker {{ display: none; }}
details.cal-mais[open] > summary {{ color: {TINTA_SUAVE}; }}
.cal-leg {{ display: flex; gap: 14px; flex-wrap: wrap; font-size: 12.5px; color: {TINTA_SUAVE}; margin: 4px 0 10px; }}
.cal-leg span::before {{ content: ""; display: inline-block; width: 10px; height: 10px; border-radius: 3px;
                         margin-right: 5px; vertical-align: -1px; background: var(--c); }}

.login {{ max-width: 460px; margin: 8vh auto 0; background: #fff; border-radius: 14px; padding: 28px;
          box-shadow: {SOMBRA}; border-top: 5px solid {AZUL}; }}
.login h1 {{ font-size: 26px; margin: 0 0 6px; padding: 0; color: {TINTA}; }}
.login p {{ color: {TINTA_SUAVE}; margin: 0; }}

/* ---------- Apresentação de resultados (aba própria, pronta para imprimir) ---------- */
.ap-capa {{ background: #0E2A47; border-radius: 14px; padding: 46px 40px 40px; color: #fff; position: relative;
           overflow: hidden; margin-bottom: 18px; }}
.ap-capa::after {{ content: ""; position: absolute; right: -60px; top: -60px; width: 220px; height: 220px;
                  border-radius: 50%; background: {LIMA}; opacity: .9; }}
.ap-capa .k {{ color: {LIMA}; letter-spacing: .18em; font-size: 12px; font-weight: 700; }}
.ap-capa h1 {{ color: #fff; font-size: 34px; line-height: 1.15; margin: 10px 0 8px; padding: 0; }}
.ap-capa p {{ color: #D6E4EC; margin: 0; font-size: 15px; }}
.ap-sec {{ color: {AZUL}; letter-spacing: .16em; font-size: 11.5px; font-weight: 700; margin: 6px 0 0; }}
.ap-tit {{ color: {TINTA}; font-size: 24px; font-weight: 700; margin: 2px 0 12px; }}
.ap-box {{ border-radius: 12px; padding: 14px 18px; font-size: 13.5px; line-height: 1.55; height: 100%; }}
.ap-box b.t {{ display: block; letter-spacing: .1em; font-size: 11.5px; margin-bottom: 6px; }}
.ap-box.pos {{ background: #0E2A47; color: #fff; }}
.ap-box.pos b.t {{ color: {LIMA}; }}
.ap-box.neg {{ background: #fff; border: 1.5px solid #E0A100; color: {TINTA}; }}
.ap-box.neg b.t {{ color: #B07D00; }}
.ap-box.plano {{ background: #FFF6D6; border: 1.5px solid #E0A100; color: {TINTA}; }}
.ap-box ul {{ margin: 0; padding-left: 18px; }}
.ap-ind {{ background: #fff; border-radius: 12px; padding: 14px 18px; box-shadow: {SOMBRA}; border: 1.5px solid #E3E9ED;
          height: 100%; }}
.ap-ind.ok {{ border-color: {LIMA_ESCURO}; }}
.ap-ind .h {{ font-weight: 700; font-size: 15px; color: {TINTA}; }}
.ap-ind .s {{ font-size: 12px; color: {TINTA_SUAVE}; font-style: italic; margin: 2px 0 8px; }}
.ap-ind .v {{ font-size: 20px; font-weight: 700; color: {AZUL_ESCURO}; }}
.ap-ind .n {{ font-size: 12px; color: {TINTA_SUAVE}; margin-top: 4px; }}
.ap-fonte {{ font-size: 11px; color: {TINTA_SUAVE}; margin-top: 4px; }}
.ap-bars {{ display: grid; grid-template-columns: minmax(140px, 36%) 1fr minmax(150px, auto); gap: 7px 12px;
           align-items: center; font-size: 13px; margin: 4px 0 6px; }}
.ap-bars .l {{ text-align: right; color: {TINTA}; line-height: 1.2; }}
.ap-bars .t {{ height: 14px; background: #EEF3F5; border-radius: 7px; overflow: hidden; }}
.ap-bars .t span {{ display: block; height: 100%; border-radius: 7px; background: var(--c); min-width: 3px; }}
.ap-bars .v {{ white-space: nowrap; font-weight: 700; color: {TINTA}; }}
.ap-bars .v small {{ font-weight: 400; color: {TINTA_SUAVE}; margin-left: 6px; font-size: 12px; }}

/* Botão "Imprimir": a página assume a largura da folha antes de imprimir, para os gráficos caberem */
body.modo-impressao [data-testid="stSidebar"] {{ display: none !important; }}
body.modo-impressao [data-testid="stMainBlockContainer"] {{ width: 1040px !important; max-width: 1040px !important;
                                                           margin: 0 auto !important; }}

@media print {{
  @page {{ size: A4 landscape; margin: 9mm; }}
  [data-testid="stSidebar"], [data-testid="stHeader"], [data-testid="stToolbar"], [data-testid="stDecoration"],
  [data-baseweb="tab-list"], [data-baseweb="tab-border"], [data-baseweb="tab-highlight"], .hdr,
  [class*="st-key-noprint"], [data-testid="stStatusWidget"] {{ display: none !important; }}
  .stApp, body {{ background: #fff !important; }}
  [data-testid="stMainBlockContainer"], .block-container {{ padding: 0 !important; max-width: none !important; }}
  [class*="st-key-slide_"] {{ break-after: page; page-break-after: always; break-inside: avoid; }}
  [class*="st-key-card_"] {{ box-shadow: none !important; border: 1px solid #E3E9ED; }}
  .kpi {{ box-shadow: none !important; border: 1px solid #E3E9ED; }}
  * {{ -webkit-print-color-adjust: exact !important; print-color-adjust: exact !important; }}
}}
/* Seta do expander: o Streamlit desenha com a fonte de ícones; se ela não carrega, aparece o texto
   "keyboard_arrow_right" por cima do título. Troca por uma seta desenhada em CSS. */
[data-testid="stExpander"] summary [data-testid="stIconMaterial"] {{ font-size: 0 !important; width: 1.1rem;
    display: inline-flex; justify-content: center; overflow: hidden; }}
[data-testid="stExpander"] summary [data-testid="stIconMaterial"]::before {{ content: ""; width: 7px; height: 7px;
    border-right: 2px solid currentColor; border-bottom: 2px solid currentColor; transform: rotate(-45deg);
    transition: transform .15s; }}
[data-testid="stExpander"] details[open] > summary [data-testid="stIconMaterial"]::before {{ transform: rotate(45deg); }}
</style>
"""
st.markdown(CSS, unsafe_allow_html=True)

# Logo no topo da barra lateral (também aparece na tela de login). Se o arquivo não existir, segue sem logo.
LOGO = Path(__file__).parent / "assets" / "logo_mobato.png"
if LOGO.exists():
    st.logo(str(LOGO), size="large")


def para_data(s: pd.Series) -> pd.Series:
    """Converte serial do Sheets (dias desde 1899-12-30) ou texto dd/mm/aaaa em datetime."""
    num = pd.to_numeric(s, errors="coerce")
    serial = pd.to_datetime(num, unit="D", origin="1899-12-30")
    texto = pd.to_datetime(s.where(num.isna()), format="%d/%m/%Y", errors="coerce")
    return serial.fillna(texto)


# =============================================================================
# ACESSO
# =============================================================================
def exigir_acesso() -> None:
    """Login Google + lista de e-mails em secrets ([acessos])."""
    if not st.user.is_logged_in:
        st.markdown("<div class='login'><h1>Implantação</h1>"
                    "<p>Entre com a sua conta Google da empresa para ver o painel.</p></div>",
                    unsafe_allow_html=True)
        _, meio, _ = st.columns([1, 1, 1])
        meio.button("Entrar com Google", on_click=st.login, type="primary", use_container_width=True)
        st.stop()
    acessos = {str(k).lower() for k in st.secrets["acessos"].keys()}
    if str(st.user.email).lower() not in acessos:
        st.error(f"{st.user.email} não tem acesso a este painel. Peça liberação ao time de dados.")
        st.button("Sair", on_click=st.logout)
        st.stop()


# =============================================================================
# DADOS
# =============================================================================
DATAS_IMPL = ["Data Criacao", "Data Onboarding", "Data Resolucao", "Status desde", "Data Ativacao",
              "Data Primeiro Uso (Jira)", "Data Hypercare", "Entrada Hypercare", "Saida Hypercare",
              "DATA_IMPLANTACAO", "DATA_PRIMEIRO_ATENDIMENTO", "DATA_ULTIMO_ATENDIMENTO",
              "Inicio Presencial (previsto)", "Final Presencial (previsto)", "Entrada Presencial"]
TEXTO_IMPL = ["Status", "Request Type", "Resumo", "Relator", "Regional", "Tipo Relator", "Responsável", "UF", "Cidade", "Marca",
              "Houve retrabalho", "Classificacao retrabalho", "Pesquisa recebida", "Avaliacao 7 dias",
              "Avaliacao 15 dias", "Avaliacao 30 dias", "Revenda_Banco", "Alerta_Cadastro"]
NUM_IMPL = ["Dias no status atual", "Total retrabalho", "Nota geral", "Satisfacao portal", "DIAS_IMPLANT_ATE_1O_ATEND",
            "QTD_ATENDIMENTO_CHECKLIST", "QTD_ATENDIMENTO_CHECKLIST_ACUMULADA", "QTD_ATENDIMENTO_ORCAMENTO",
            "QTD_ATENDIMENTO_ORCAMENTO_ACUMULADO", "QTD_OS", "QTD_OS_ACUMULADA"]
TEXTO_SUP = ["Resumo", "Status", "Status categoria", "Prioridade", "Request Type", "Motivo", "Relator", "Regional",
             "Responsável", "UF", "Marca", "SLA_1a_Resposta_Violado", "SLA_Resolucao_Violado"]
NUM_SUP = ["SLA_1a_Resposta_h", "Tempo_1a_Resposta_h", "Tempo_Restante_1a_Resposta_h", "SLA_Resolucao_h",
           "Tempo_Resolucao_h", "Tempo_Restante_Resolucao_h", "Satisfacao portal"]


def tipar(df: pd.DataFrame, datas: list, textos: list, numeros: list) -> pd.DataFrame:
    for c in datas + textos + numeros:
        if c not in df.columns:
            df[c] = "" if c in textos else np.nan
    for c in datas:
        df[c] = para_data(df[c])
    for c in numeros + [c for c in df.columns if c.startswith(("Horas em '", "QTD_"))]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in textos:
        df[c] = df[c].fillna("").astype(str).str.strip().replace({"": "Não Informado", "nan": "Não Informado"})
    return df


@st.cache_data(ttl=900, show_spinner="Lendo a planilha de implantação…")
def carregar() -> tuple[pd.DataFrame, pd.DataFrame, pd.Timestamp]:
    gc = gspread.service_account_from_dict(dict(st.secrets["gcp_service_account"]))
    planilha = gc.open_by_key(st.secrets["sheets"]["id"])
    impl = pd.DataFrame(planilha.sheet1.get_all_records(value_render_option="UNFORMATTED_VALUE"))
    try:
        sup = pd.DataFrame(planilha.worksheet("SUPORTE").get_all_records(value_render_option="UNFORMATTED_VALUE"))
    except gspread.exceptions.WorksheetNotFound:
        sup = pd.DataFrame(columns=["Chamado", "Data Criacao", "Data Resolucao"])
    if len(impl) < 50:
        raise RuntimeError(f"A planilha veio com {len(impl)} linhas; provavelmente está sendo atualizada.")

    url_jira = st.secrets.get("jira", {}).get("url", "").rstrip("/")
    link = lambda d: (url_jira + "/browse/" + d["Chamado"].astype(str)) if url_jira else d["Chamado"].astype(str)  # noqa: E731

    impl = tipar(impl, DATAS_IMPL, TEXTO_IMPL, NUM_IMPL)
    impl = impl[impl["Data Criacao"].notna()].copy()
    impl["Quadro"] = impl["Status"].map(QUADRO_DO_STATUS).fillna("Outros")
    impl["Aberto"] = ~impl["Status"].isin(ENCERRADOS)
    impl["Inicio Hypercare"] = impl["Data Hypercare"].fillna(impl["Entrada Hypercare"])
    impl["Primeiro uso"] = impl["Data Primeiro Uso (Jira)"].fillna(impl["DATA_PRIMEIRO_ATENDIMENTO"])
    impl["Revenda"] = impl["Revenda_Banco"].where(impl["Revenda_Banco"] != "Não Informado", impl["Resumo"])
    impl["Link"] = link(impl)

    sup = tipar(sup, ["Data Criacao", "Data Resolucao"], TEXTO_SUP, NUM_SUP)
    sup = sup[sup["Data Criacao"].notna()].copy()
    sup["Aberto"] = sup["Data Resolucao"].isna() & (sup["Status categoria"] != "Itens concluídos")
    sup["SLA 1ª resposta OK"] = sup["SLA_1a_Resposta_Violado"].map({"Não": 1.0, "Sim": 0.0})
    sup["SLA resolução OK"] = sup["SLA_Resolucao_Violado"].map({"Não": 1.0, "Sim": 0.0}).where(~sup["Aberto"])
    sup["Link"] = link(sup)
    return impl, sup, agora()


# =============================================================================
# FORMATAÇÃO
# =============================================================================
def num(n: float) -> str:
    return "—" if pd.isna(n) else f"{n:,.0f}".replace(",", ".")


def pct(x: float) -> str:
    return "—" if pd.isna(x) else f"{x:.1%}".replace(".", ",")


def horas(x: float) -> str:
    return "—" if pd.isna(x) else f"{x:.1f} h".replace(".", ",")


def razao(a: float, b: float) -> float:
    return a / b if b else np.nan


def rotulo_mes(ts, parciais: set = frozenset()) -> str:
    ts = pd.Timestamp(ts)
    return f"{MESES[ts.month - 1]}/{ts:%y}" + ("*" if ts in parciais else "")


def meses_parciais(ini: pd.Timestamp, fim: pd.Timestamp) -> set:
    """Meses cortados pelo período escolhido (ou pelo dia de hoje)."""
    meses = pd.period_range(ini, fim, freq="M")
    ultimo_dia = min(fim, agora().normalize())
    return {m.to_timestamp() for m in meses
            if m.start_time.normalize() < ini or m.end_time.normalize() > ultimo_dia}


def delta_qtd(atual: float, anterior: float) -> tuple[str, str] | None:
    if not anterior:
        return None
    seta = "▲" if atual > anterior else "▼" if atual < anterior else "="
    return f"{seta} {num(abs(atual - anterior))} vs. anterior", ""


def delta_pp(atual: float, anterior: float, maior_melhor: bool = True) -> tuple[str, str] | None:
    if pd.isna(atual) or pd.isna(anterior):
        return None
    d = (atual - anterior) * 100
    tom = "" if abs(d) < 0.05 else ("bom" if (d > 0) == maior_melhor else "ruim")
    seta = "▲" if d > 0 else "▼" if d < 0 else "="
    return f"{seta} {abs(d):.1f} p.p. vs. anterior".replace(".", ",", 1), tom


def delta_h(atual: float, anterior: float) -> tuple[str, str] | None:
    if pd.isna(atual) or pd.isna(anterior):
        return None
    d = atual - anterior
    tom = "" if abs(d) < 0.05 else ("bom" if d < 0 else "ruim")
    seta = "▲" if d > 0 else "▼" if d < 0 else "="
    return f"{seta} {horas(abs(d))} vs. anterior", tom


# =============================================================================
# COMPONENTES VISUAIS
# =============================================================================
def kpis(itens: list[dict]) -> None:
    """Linha de cartões: dict(t=título, v=valor, d=(texto, tom) | None, c=cor da borda)."""
    blocos = []
    for i in itens:
        delta = ""
        if i.get("d"):
            texto, tom = i["d"]
            delta = f"<div class='kpi-d {tom}'>{html.escape(texto)}</div>"
        blocos.append(f"<div class='kpi' style='--c:{i.get('c', AZUL)}'>"
                      f"<div class='kpi-t'>{html.escape(i['t'])}</div>"
                      f"<div class='kpi-v'>{html.escape(i['v'])}</div>{delta}</div>")
    st.markdown(f"<div class='kpis'>{''.join(blocos)}</div>", unsafe_allow_html=True)


def card(chave: str, titulo: str, subtitulo: str | None = None):
    """Container branco com sombra e título; use com `with`."""
    c = st.container(key=f"card_{chave}")
    sub = f"<div class='card-s'>{html.escape(subtitulo)}</div>" if subtitulo else ""
    c.markdown(f"<div class='card-t'>{html.escape(titulo)}</div>{sub}", unsafe_allow_html=True)
    return c


def estilo(fig: go.Figure, altura: int = 300, legenda: bool = False, y_titulo: str | None = None) -> go.Figure:
    fig.update_layout(
        height=altura, margin=dict(l=4, r=8, t=28 if legenda else 12, b=4), separators=",.",
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", bargap=0.28, bargroupgap=0.08,
        font=dict(family="Source Sans Pro, Source Sans 3, Segoe UI, sans-serif", color=TINTA, size=13),
        showlegend=legenda, legend=dict(orientation="h", yanchor="bottom", y=1.0, x=0, title=None),
        hoverlabel=dict(bgcolor="#fff", font_color=TINTA),
    )
    fig.update_xaxes(showgrid=False, linecolor="#D5DEE2", title=None, tickfont=dict(color=TINTA_SUAVE))
    fig.update_yaxes(showgrid=True, gridcolor="#EDF1F3", zeroline=False, tickfont=dict(color=TINTA_SUAVE),
                     title=dict(text=y_titulo, font=dict(size=12, color=TINTA_SUAVE)) if y_titulo else None)
    return fig


def barras(x, y, cor=AZUL, horizontal=False, fmt="%{y:,.0f}", y_titulo=None, altura=300, contorno=None):
    texto = fmt.replace("%{y", "%{x") if horizontal else fmt
    fig = go.Figure(go.Bar(
        x=y if horizontal else x, y=x if horizontal else y, orientation="h" if horizontal else "v",
        marker=dict(color=cor, line=dict(color=contorno or cor, width=1 if contorno else 0)),
        texttemplate=texto, textposition="outside", cliponaxis=False,
        textfont=dict(color=TINTA, size=12.5), hovertemplate=texto + "<extra></extra>",
    ))
    fig = estilo(fig, altura, y_titulo=y_titulo)
    if horizontal:
        fig.update_yaxes(autorange="reversed", automargin=True)
        maior = max((len(str(r)) for r in x), default=10)
        fig.update_layout(margin=dict(l=min(340, 8 * maior), r=36))  # rótulos longos à esquerda, valor à direita
    return fig


def grafico(fig: go.Figure, chave: str) -> None:
    st.plotly_chart(fig, key=chave, config={"displayModeBar": False})


def ordenar(valores, ordem: list[str]) -> list[str]:
    presentes = set(valores)
    return [v for v in ordem if v in presentes] + sorted(presentes - set(ordem))



def selecao(fig: go.Figure, chave: str, eixo: str = "x") -> list:
    """Mostra o gráfico e devolve os rótulos das barras clicadas (vazio = nenhuma)."""
    evento = st.plotly_chart(fig, key=chave, on_select="rerun", selection_mode="points",
                             config={"displayModeBar": False})
    pontos = (evento or {}).get("selection", {}).get("points", []) if isinstance(evento, dict) else \
        getattr(getattr(evento, "selection", None), "points", []) or []
    return [p.get(eixo) for p in pontos if p.get(eixo) is not None]


def lista(df: pd.DataFrame, colunas: list, chave: str, altura: int = 320, extra: dict | None = None) -> None:
    config = {"Link": COL_LINK, "Data Criacao": COL_CRIADO, **(extra or {})}
    rotulos = {"Início": "Início previsto", "Fim": "Fim previsto"}
    for c in colunas:  # toda coluna de data aparece como dia/mês/ano, onde quer que a lista seja usada
        if c in df.columns and pd.api.types.is_datetime64_any_dtype(df[c]):
            config.setdefault(c, st.column_config.DateColumn(rotulos.get(c, c), format="DD/MM/YYYY"))
    st.dataframe(df[colunas], hide_index=True, height=min(altura, 38 + 35 * max(len(df), 1)), key=chave,
                 column_config=config)


COL_PCT_BARRA = st.column_config.ProgressColumn(format="%.1f%%", min_value=0, max_value=100)
COL_LINK = st.column_config.LinkColumn("Chamado", display_text=r"([A-Z]+-\d+)$")
COL_CRIADO = st.column_config.DateColumn("Criado em", format="DD/MM/YYYY")
COLS_CARD = ["Link", "Resumo", "Status", "Relator", "UF", "Marca"]


# =============================================================================
# APP
# =============================================================================
exigir_acesso()
try:
    impl_todos, sup_todos, lido_em = carregar()
except Exception as e:
    st.error(f"Não foi possível ler a planilha: {e}")
    st.button("Tentar de novo", on_click=carregar.clear)
    st.stop()

# Colunas novas podem faltar numa leitura antiga guardada em cache (ou antes de o script gravá-las):
# completa aqui, fora do cache, para o app nunca quebrar por isso.
for _df, _cols in ((impl_todos, TEXTO_IMPL), (sup_todos, TEXTO_SUP)):
    for _c in _cols:
        if _c not in _df.columns:
            _df[_c] = "Não Informado"

with st.sidebar:
    st.caption(f"Conectado como {st.user.email}")
    slot_alertas = st.container()  # botão "⚠️ N alertas", preenchido depois de aplicar os filtros
    min_d = min(impl_todos["Data Criacao"].min(), sup_todos["Data Criacao"].min()
                if not sup_todos.empty else impl_todos["Data Criacao"].min()).date()
    max_d = agora().date()
    periodo = st.date_input("Criados entre", (max(min_d, max_d - timedelta(days=180)), max_d),
                            min_value=min_d, max_value=max_d, format="DD/MM/YYYY")
    ini, fim = (periodo[0], periodo[-1]) if periodo else (min_d, max_d)

    def multi(rotulo: str, coluna: str) -> list:
        opcoes = sorted(set(impl_todos[coluna]) | set(sup_todos[coluna] if coluna in sup_todos else []))
        return st.multiselect(rotulo, opcoes, placeholder="Todos")

    f_marca, f_uf = multi("Marca", "Marca"), multi("UF", "UF")
    f_regional, f_relator = multi("Regional", "Regional"), multi("Relator", "Relator")
    st.divider()
    if st.button("Recarregar dados", use_container_width=True):
        carregar.clear()
        st.rerun()
    st.button("Sair", on_click=st.logout, use_container_width=True)


def filtrar(df: pd.DataFrame) -> pd.DataFrame:
    for col, sel in (("Marca", f_marca), ("UF", f_uf), ("Regional", f_regional), ("Relator", f_relator)):
        if sel and col in df.columns:
            df = df[df[col].isin(sel)]
    return df


ini_ts, fim_ts = pd.Timestamp(ini), pd.Timestamp(fim)
impl = filtrar(impl_todos)                                   # estado atual: sem corte de período
impl_per = impl[impl["Data Criacao"].between(ini_ts, fim_ts)]
sup = filtrar(sup_todos)
sup_per = sup[sup["Data Criacao"].between(ini_ts, fim_ts)]
hoje = agora().normalize()

# ---------- Alertas de entrada ----------
# ---------- Agenda da implantação presencial ----------
SITUACOES_AGENDA = {"Atrasada": "atrasada", "Em andamento": "andamento", "Próximos 7 dias": "proxima",
                    "Agendada": "agendada"}


def preparar_agenda() -> tuple[pd.DataFrame, pd.DataFrame]:
    """(agenda, em presencial sem data).

    Entra na agenda todo card com data prevista preenchida (qualquer status) que ainda NÃO saiu da
    Implantação Presencial. Ao sair dela (termo, onboarding…), o card deixa a agenda.
    """
    tem_data = impl["Inicio Presencial (previsto)"].notna() | impl["Final Presencial (previsto)"].notna()
    nao_saiu = (impl["Status"] == "Implantação Presencial") | impl["Data Ativacao"].isna()
    ag = impl[tem_data & nao_saiu & ~impl["Status"].isin(ENCERRADOS)].copy()
    ag["Início"] = ag["Inicio Presencial (previsto)"].fillna(ag["Final Presencial (previsto)"])
    ag["Fim"] = ag["Final Presencial (previsto)"].fillna(ag["Início"])
    ag["Situação"] = np.select(
        [ag["Fim"] < hoje, ag["Início"] <= hoje, ag["Início"] <= hoje + timedelta(days=7)],
        ["Atrasada", "Em andamento", "Próximos 7 dias"], default="Agendada")
    ag["Dias de atraso"] = np.where(ag["Situação"] == "Atrasada", (hoje - ag["Fim"]).dt.days, np.nan)
    ag["Dias para começar"] = np.where(ag["Início"] > hoje, (ag["Início"] - hoje).dt.days, np.nan)
    # Começa em até 3 dias e o card ainda está numa etapa anterior à presencial
    ag["Atenção"] = np.where((ag["Dias para começar"] <= 3) & (ag["Status"] != "Implantação Presencial"),
                             "Começa em breve e ainda está em " + ag["Status"], "")
    sem_data = impl[(impl["Status"] == "Implantação Presencial") & ~tem_data].copy()
    sem_data["Dias na presencial"] = (hoje - sem_data["Entrada Presencial"].fillna(sem_data["Status desde"])).dt.days
    return ag, sem_data


def calendario_html(ag: pd.DataFrame, mes: pd.Period) -> str:
    dias = pd.date_range(mes.start_time, mes.end_time.normalize(), freq="D")
    cab = "".join(f"<div class='cal-h'>{d}</div>" for d in ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"])
    celulas = ["<div class='cal-d vazio'></div>"] * dias[0].weekday()
    for d in dias:
        ev = ag[(ag["Início"] <= d) & (ag["Fim"] >= d)].sort_values("Início")
        chip = lambda r: (  # noqa: E731
            f"<a class='chip {SITUACOES_AGENDA[r['Situação']]}' href='{html.escape(r['Link'])}' target='_blank' "
            f"title='{html.escape(str(r['Revenda']))} | {html.escape(r['Status'])}'>{html.escape(str(r['Revenda'])[:26])}</a>")
        chips = "".join(chip(r) for _, r in ev.head(4).iterrows())
        # "+N mais" é clicável: abre as demais revendas do dia dentro da própria célula
        mais = (f"<details class='cal-mais'><summary class='chip-mais'>+{len(ev) - 4} mais</summary>"
                + "".join(chip(r) for _, r in ev.iloc[4:].iterrows()) + "</details>") if len(ev) > 4 else ""
        classes = "cal-d" + (" hoje" if d == hoje else "") + (" fds" if d.weekday() >= 5 else "")
        celulas.append(f"<div class='{classes}'><div class='cal-n'>{d.day}</div>{chips}{mais}</div>")
    legenda = "".join(f"<span style='--c:{c}'>{s}</span>" for s, c in
                      [("Atrasada", "#FADBD8"), ("Em andamento", "#D6EEF3"), ("Próximos 7 dias", "#EEF6C6"),
                       ("Agendada", "#EEF1F3")])
    return f"<div class='cal-leg'>{legenda}</div><div class='cal-wrap'><div class='cal'>{cab}{''.join(celulas)}</div></div>"


ALERTA_SEM_USO = f"Implantação presencial sem uso há {DIAS_ALERTA_ENTRADA}+ dias"
ALERTA_PARADOS = f"Parados na mesma fila há {DIAS_PARADO_CRITICO}+ dias"


def calcular_alertas() -> dict:
    """Listas de cards que merecem atenção imediata (situação atual, com os filtros da barra lateral)."""
    # Revendas em Implantação Presencial que ainda não usam a ferramenta
    onb = impl[(impl["Status"] == "Implantação Presencial") & impl["Aberto"]].copy()
    inicio_onb = onb["Entrada Presencial"].fillna(onb["Status desde"])
    onb["Dias na presencial"] = (hoje - inicio_onb).dt.days
    ultimo = onb["DATA_ULTIMO_ATENDIMENTO"].where(onb["DATA_ULTIMO_ATENDIMENTO"] <= hoje)
    onb["Dias sem uso"] = (hoje - ultimo).dt.days
    nunca = onb["DATA_PRIMEIRO_ATENDIMENTO"].isna()
    onb["Situação de uso"] = np.where(nunca, "Nunca usou", "Sem atendimento recente")
    sem_uso = onb[(nunca & (onb["Dias na presencial"] >= DIAS_ALERTA_ENTRADA))
                  | (onb["Dias sem uso"] >= DIAS_ALERTA_ENTRADA)]

    hyp = impl[(impl["Status"] == "Hypercare") & impl["Inicio Hypercare"].notna()].copy()
    hyp["Dias em Hypercare"] = (hoje - hyp["Inicio Hypercare"]).dt.days
    hyp = hyp[hyp["Dias em Hypercare"] >= DIAS_ALERTA_ENTRADA]
    hyp["Avaliações pendentes"] = [
        ", ".join(f"{m} dias" for m in (7, 15, 30) if d >= m and r[f"Avaliacao {m} dias"] != "Sim") or "—"
        for d, (_, r) in zip(hyp["Dias em Hypercare"], hyp.iterrows())]

    parados = impl[impl["Aberto"] & (impl["Quadro"] != "Outros") & ~impl["Status"].isin(FILAS_FORA_ALERTA)
                   & (impl["Dias no status atual"] >= DIAS_PARADO_CRITICO)]
    sup_estourado = sup[sup["Aberto"] & (sup["Tempo_Restante_Resolucao_h"] < 0)].copy()
    sup_estourado["Dias em aberto"] = (hoje - sup_estourado["Data Criacao"]).dt.days
    cadastro = impl[impl["Alerta_Cadastro"] != "Não Informado"]
    return {
        ALERTA_SEM_USO: (
            sem_uso.sort_values("Dias na presencial", ascending=False),
            ["Link", "Revenda", "Status", "Situação de uso", "Dias na presencial", "Dias sem uso", "Relator", "UF"]),
        f"Em Hypercare há {DIAS_ALERTA_ENTRADA}+ dias": (
            hyp.sort_values("Dias em Hypercare", ascending=False),
            ["Link", "Resumo", "Inicio Hypercare", "Dias em Hypercare", "Avaliações pendentes", "Relator", "UF"]),
        ALERTA_PARADOS: (
            parados.sort_values("Dias no status atual", ascending=False),
            ["Link", "Resumo", "Status", "Dias no status atual", "Responsável", "Relator"]),
        "Suporte com SLA de resolução estourado": (
            sup_estourado.sort_values("Dias em aberto", ascending=False),
            ["Link", "Resumo", "Motivo", "Status", "Dias em aberto", "Responsável"]),
        "Implantações presenciais com data vencida": (
            agenda[agenda["Situação"] == "Atrasada"].sort_values("Dias de atraso", ascending=False),
            ["Link", "Revenda", "Status", "Início", "Fim", "Dias de atraso", "Responsável", "Relator"]),
        "Alertas de cadastro no banco": (
            cadastro, ["Link", "Resumo", "Status", "Alerta_Cadastro", "Relator"]),
    }


@st.dialog("Alertas de hoje", width="large")
def popup_alertas(alertas: dict) -> None:
    ativos = {k: v for k, v in alertas.items() if len(v[0])}
    st.markdown(f"**{len(ativos)} tipo(s) de alerta** com cards que precisam de atenção. Clique para ver a lista.")
    for i, (titulo, (df, cols)) in enumerate(ativos.items()):
        with st.expander(f"{titulo}: {num(len(df))}"):
            if titulo == ALERTA_PARADOS:
                filas = st.multiselect("Fila", ordenar(df["Status"], ORDEM_STATUS), placeholder="Todas as filas",
                                       key="pop_filas")
                df = df[df["Status"].isin(filas)] if filas else df
                st.caption(f"{num(len(df))} cards")
            lista(df, cols, f"pop_{i}", altura=360)
    st.caption("Os mesmos dados estão nas abas Funil, Onboarding, Suporte e Uso da ferramenta.")
    if st.button("Entendi", type="primary"):
        st.rerun()


agenda, presencial_sem_data = preparar_agenda()
alertas_entrada = calcular_alertas()
total_tipos = sum(1 for df, _ in alertas_entrada.values() if len(df))
if total_tipos:
    reabrir = slot_alertas.button(f"⚠️ {total_tipos} tipo(s) de alerta", use_container_width=True)
    if reabrir or not st.session_state.get("alertas_vistos"):
        st.session_state.alertas_vistos = True  # fechar no X também conta como visto
        popup_alertas(alertas_entrada)

st.markdown(
    f"<div class='hdr'><div><h1>Implantação e Onboarding</h1>"
    f"<p>Período de {ini:%d/%m/%Y} a {fim:%d/%m/%Y}. Filas e alertas mostram a situação atual.</p></div>"
    f"<div class='lido'>Base lida às {lido_em:%H:%M}</div></div>",
    unsafe_allow_html=True,
)
aba_funil, aba_agenda, aba_onb, aba_sup, aba_uso, aba_analista, aba_regional, aba_cards, aba_apres = st.tabs(
    ["Funil (Quadros 2 a 4)", "Agenda presencial", "Onboarding (Quadro 4)", "Suporte (Quadro 5)",
     "Uso da ferramenta", "Por analista", "Por regional", "Cards", "Apresentação de resultados"])

# ---------- Funil ----------
with aba_funil:
    abertos = impl[impl["Aberto"] & (impl["Quadro"] != "Outros")]  # só os Quadros 2, 3 e 4
    parados = abertos[(abertos["Dias no status atual"] >= DIAS_ALERTA) & ~abertos["Status"].isin(FILAS_FORA_ALERTA)]
    kpis([dict(t="Em andamento", v=num(len(abertos)))]
         + [dict(t=q, v=num((abertos["Quadro"] == q).sum()), c=COR_QUADRO[q]) for q in QUADROS]
         + [dict(t=f"Parados há {DIAS_ALERTA}+ dias", v=num(len(parados)), c=ALERTA)])

    with card("q_fila", "1. Chamados por fila agora", "Chamados não concluídos. Clique numa barra para ver os cards"):
        por = abertos.groupby("Status").size().reindex([s for s in ORDEM_STATUS if s in set(abertos["Status"])]
                                                       + sorted(set(abertos["Status"]) - set(ORDEM_STATUS)))
        cores = [COR_QUADRO.get(QUADRO_DO_STATUS.get(s), CIANO) for s in por.index]
        fig = barras(por.index, por.values, cor=cores, y_titulo="Chamados", altura=320)
        fig.update_xaxes(tickangle=-30)
        clicados = selecao(fig, "g_fila")
        sel = abertos[abertos["Status"].isin(clicados)] if clicados else abertos
        st.caption(f"{'Fila: ' + ', '.join(clicados) if clicados else 'Todas as filas'} ({num(len(sel))} cards)")
        lista(sel.sort_values("Dias no status atual", ascending=False),
              COLS_CARD + ["Quadro", "Dias no status atual"], "l_fila")

    with card("q_tempo", "2. Tempo médio em cada fila",
              "Dias, entre os cards criados no período que passaram pela fila (inclui os que já saíram). "
              "Clique numa barra para ver os cards"):
        linhas = []
        for s in [s for s in ORDEM_STATUS if s not in FILAS_FORA_ALERTA]:
            col = f"Horas em '{s}'"
            if col in impl_per.columns:
                passou = impl_per[impl_per[col] > 0]
                if len(passou):
                    linhas.append((s, passou[col].mean() / 24, len(passou)))
        tempos = pd.DataFrame(linhas, columns=["Fila", "Dias", "Cards"])
        if tempos.empty:
            st.info("Nenhum card no período.")
        else:
            fig = barras(tempos["Fila"], tempos["Dias"], cor=[COR_QUADRO.get(QUADRO_DO_STATUS.get(s), CIANO)
                                                               for s in tempos["Fila"]],
                         fmt="%{y:.1f}", y_titulo="Dias (média)", altura=320)
            fig.update_xaxes(tickangle=-30)
            clicados = selecao(fig, "g_tempo")
            fila_sel = clicados[0] if clicados else tempos.sort_values("Dias").iloc[-1]["Fila"]
            col = f"Horas em '{fila_sel}'"
            passou = impl_per[impl_per[col] > 0].assign(**{"Dias na fila": lambda d: (d[col] / 24).round(1)})
            st.caption(f"Cards que passaram por **{fila_sel}**"
                       + ("" if clicados else " (a fila mais demorada; clique em outra barra para trocar)"))
            lista(passou.sort_values("Dias na fila", ascending=False), COLS_CARD + ["Dias na fila"], "l_tempo")

    etapas = [m.group(1) for c in impl.columns
              if (m := re.match(r"^Estourou (.+)$", c)) and m.group(1) not in {"Treinamento"}]
    etapas.sort(key=lambda e: ORDEM_ETAPAS_SLA.index(e) if e in ORDEM_ETAPAS_SLA else len(ORDEM_ETAPAS_SLA))
    if etapas:
        with card("q_sla_etapa", "SLA por etapa (meta do Jira)",
                  "Cards criados no período que já tiveram o SLA da etapa medido. "
                  "Clique numa barra para ver os que estouraram"):
            linhas = []
            for etapa in etapas:
                est = impl_per[f"Estourou {etapa}"].astype(str)
                medidos = est.isin(["Sim", "Não"])
                if medidos.any():
                    linhas.append((etapa, (est[medidos] == "Não").mean() * 100, int(medidos.sum()),
                                   int((est == "Sim").sum())))
            res_etapa = pd.DataFrame(linhas, columns=["Etapa", "No prazo (%)", "Medidos", "Estourados"])
            if res_etapa.empty:
                st.info("Nenhum card do período com SLA de etapa medido.")
            else:
                fig = barras(res_etapa["Etapa"], res_etapa["No prazo (%)"], cor=LIMA, contorno=LIMA_ESCURO,
                             fmt="%{y:.0f}%", y_titulo="% no prazo", altura=300)
                fig.update_yaxes(range=[0, 110])
                clicados = selecao(fig, "g_sla_etapa")
                etapa_sel = clicados[0] if clicados else res_etapa.sort_values("No prazo (%)").iloc[0]["Etapa"]
                estourados = impl_per[impl_per[f"Estourou {etapa_sel}"].astype(str) == "Sim"].copy()
                estourados["Tempo na etapa (h)"] = pd.to_numeric(estourados[f"SLA {etapa_sel} (h)"], errors="coerce")
                st.caption(f"Estouraram o SLA de **{etapa_sel}**: {num(len(estourados))} de "
                           f"{num(res_etapa.set_index('Etapa').loc[etapa_sel, 'Medidos'])} medidos"
                           + ("" if clicados else " (a etapa com pior resultado; clique em outra barra para trocar)"))
                lista(estourados.sort_values("Tempo na etapa (h)", ascending=False),
                      COLS_CARD + ["Tempo na etapa (h)"], "l_sla_etapa",
                      extra={"Tempo na etapa (h)": st.column_config.NumberColumn(format="%.1f")})

    with card("q_alerta", "4. Alerta de chamado parado na mesma fila",
              "Chamados abertos sem trocar de fila, do mais antigo para o mais recente"):
        c1, c2 = st.columns([1, 2])
        limite = c1.slider("Dias sem sair da fila", 3, 60, DIAS_ALERTA, key="lim_alerta")
        sem_bo = abertos[~abertos["Status"].isin(FILAS_FORA_ALERTA)]
        filas_sel = c2.multiselect("Fila", ordenar(sem_bo["Status"], ORDEM_STATUS), placeholder="Todas as filas",
                                   key="filas_alerta")
        par = sem_bo[(sem_bo["Dias no status atual"] >= limite)
                     & (sem_bo["Status"].isin(filas_sel) if filas_sel else True)].copy()
        par["Faixa"] = pd.cut(par["Dias no status atual"], [-1, 14, 29, np.inf],
                              labels=["7 a 14 dias", "15 a 29 dias", "30 dias ou mais"])
        kpis([dict(t="7 a 14 dias", v=num((par["Faixa"] == "7 a 14 dias").sum()), c=CIANO),
              dict(t="15 a 29 dias", v=num((par["Faixa"] == "15 a 29 dias").sum()), c=AZUL_ESCURO),
              dict(t="30 dias ou mais", v=num((par["Faixa"] == "30 dias ou mais").sum()), c=ALERTA)])
        lista(par.sort_values("Dias no status atual", ascending=False),
              ["Link", "Resumo", "Status", "Dias no status atual", "Faixa", "Status desde", "Relator", "UF"], "l_alerta")


# ---------- Agenda presencial ----------
with aba_agenda:
    st.caption("Cards com data prevista de implantação presencial (campos \"Início\" e \"Final da Implantação\", "
               "preenchidos na abertura), em qualquer status, até saírem da Implantação Presencial. A data é uma "
               "previsão: as atrasadas são as que precisam de nova data.")
    contagem = agenda["Situação"].value_counts()
    kpis([
        dict(t="Atrasadas", v=num(contagem.get("Atrasada", 0)), c=ALERTA),
        dict(t="Em andamento hoje", v=num(contagem.get("Em andamento", 0)), c=AZUL),
        dict(t="Próximos 7 dias", v=num(contagem.get("Próximos 7 dias", 0)), c=LIMA_ESCURO),
        dict(t="Agendadas depois", v=num(contagem.get("Agendada", 0)), c=CIANO),
        dict(t="Em presencial sem data", v=num(len(presencial_sem_data)), c=AZUL_ESCURO),
    ])

    with card("ag_cal", "Calendário", "Clique numa revenda para abrir o card no Jira"):
        meses_ag = pd.period_range(min(hoje, agenda["Início"].min()) if len(agenda) else hoje,
                                   max(hoje, agenda["Fim"].max()) if len(agenda) else hoje, freq="M")
        meses_ag = [m for m in meses_ag if m >= hoje.to_period("M") - 3]  # no máximo 3 meses para trás
        mes_sel = st.selectbox("Mês", meses_ag, index=meses_ag.index(hoje.to_period("M")),
                               format_func=lambda m: rotulo_mes(m.to_timestamp()), key="ag_mes")
        st.markdown(calendario_html(agenda, mes_sel), unsafe_allow_html=True)

    cols_ag = ["Link", "Revenda", "Status", "Início", "Fim", "Responsável", "Relator", "UF"]
    extra_ag = {"Início": st.column_config.DateColumn("Início previsto", format="DD/MM/YYYY"),
                "Fim": st.column_config.DateColumn("Fim previsto", format="DD/MM/YYYY"),
                "Dias de atraso": st.column_config.NumberColumn(format="%d"),
                "Dias para começar": st.column_config.NumberColumn(format="%d")}
    with card("ag_atr", "Atrasadas: cobrar nova data", "A data prevista já passou e o card ainda não saiu da "
              "Implantação Presencial"):
        atr = agenda[agenda["Situação"] == "Atrasada"].sort_values("Dias de atraso", ascending=False)
        if atr.empty:
            st.success("Nenhuma implantação presencial atrasada.")
        else:
            lista(atr, cols_ag[:5] + ["Dias de atraso"] + cols_ag[5:], "l_ag_atr", extra=extra_ag)
    with card("ag_prox", "Em andamento e próximas", "Da mais próxima para a mais distante"):
        prox = agenda[agenda["Situação"] != "Atrasada"].sort_values("Início")
        lista(prox, cols_ag[:5] + ["Situação", "Dias para começar", "Atenção"] + cols_ag[5:], "l_ag_prox",
              altura=420, extra=extra_ag)
    with card("ag_sem", "Em Implantação Presencial sem data prevista",
              "Estão na etapa, mas os campos de data estão vazios"):
        lista(presencial_sem_data.sort_values("Dias na presencial", ascending=False),
              ["Link", "Revenda", "Dias na presencial", "Responsável", "Relator", "UF"], "l_ag_sem")


# ---------- Onboarding ----------
with aba_onb:
    st.caption("Indicadores dos cards criados no período escolhido, exceto o Hypercare, que mostra a situação atual.")

    with card("q_pesq", "3. Pesquisa de satisfação"):
        enviadas = impl_per[impl_per["Pesquisa recebida"].isin(["Sim", "Não"])]
        respondidas = impl_per[impl_per["Pesquisa recebida"] == "Sim"]
        kpis([dict(t="Pesquisas respondidas", v=num(len(respondidas))),
              dict(t="Nota média", v="—" if respondidas["Nota geral"].isna().all()
                   else f"{respondidas['Nota geral'].mean():.1f}".replace(".", ","), c=LIMA),
              dict(t="Taxa de resposta", v=pct(razao(len(respondidas), len(enviadas))), c=CIANO)])
        lista(respondidas.sort_values("Nota geral"), COLS_CARD + ["Nota geral"], "l_pesq",
              extra={"Nota geral": st.column_config.NumberColumn("Nota", format="%.1f")})

    with card("q_retrab", "5. Retrabalho"):
        com = impl_per[impl_per["Houve retrabalho"] == "Sim"]
        kpis([dict(t="Chamados com retrabalho", v=num(len(com)), c=ALERTA),
              dict(t="Ocorrências de retrabalho", v=num(com["Total retrabalho"].fillna(1).sum()), c=AZUL_ESCURO),
              dict(t="% dos chamados do período", v=pct(razao(len(com), len(impl_per))), c=CIANO)])
        lista(com.sort_values("Total retrabalho", ascending=False),
              COLS_CARD + ["Total retrabalho", "Classificacao retrabalho"], "l_retrab")

    with card("q_uso", "6. Revendas sem registro de primeiro uso",
              "Ativadas (saíram de Implantação Presencial) e sem data de primeiro uso no Jira nem no banco"):
        sem_uso = impl[impl["Data Ativacao"].notna() & impl["Primeiro uso"].isna()
                       & ~impl["Status"].isin(["Implantação Cancelada", "Implantação Não Autorizada"])].copy()
        sem_uso["Dias desde a ativação"] = (hoje - sem_uso["Data Ativacao"]).dt.days
        kpis([dict(t="Revendas sem primeiro uso", v=num(len(sem_uso)), c=ALERTA),
              dict(t="Há mais de 15 dias", v=num((sem_uso["Dias desde a ativação"] > 15).sum()), c=AZUL_ESCURO)])
        lista(sem_uso.sort_values("Dias desde a ativação", ascending=False),
              ["Link", "Revenda", "UF", "Relator", "Data Ativacao", "Dias desde a ativação", "Status"], "l_semuso")

    with card("q_hyper", "7. Acompanhamento do Hypercare",
              "Marcos de 7, 15 e 30 dias contados a partir do início do Hypercare"):
        hyp = impl[(impl["Status"] == "Hypercare") | impl["Saida Hypercare"].notna()].copy()
        hyp = hyp[hyp["Inicio Hypercare"].notna()]
        hyp["Em Hypercare"] = hyp["Status"] == "Hypercare"
        hyp["Dias em Hypercare"] = ((hyp["Saida Hypercare"].where(~hyp["Em Hypercare"], hoje)
                                     - hyp["Inicio Hypercare"]).dt.days)
        tabela, pend = {}, []
        for m in (7, 15, 30):
            feito = hyp[f"Avaliacao {m} dias"] == "Sim"
            dentro = hyp["Em Hypercare"]
            tabela[f"{m} dias"] = {
                "Total em Hypercare": int(dentro.sum()),
                "No prazo": int((dentro & ~feito & (hyp["Dias em Hypercare"] < m)).sum()),
                "Atrasada": int((dentro & ~feito & (hyp["Dias em Hypercare"] >= m)).sum()),
                "Realizada": int((dentro & feito).sum()),
            }
            pend.append(np.where(dentro & ~feito & (hyp["Dias em Hypercare"] >= m), f"{m} dias", ""))
        completos = ~hyp["Em Hypercare"] & (hyp[[f"Avaliacao {m} dias" for m in (7, 15, 30)]] == "Sim").all(axis=1)
        resumo_h = pd.DataFrame(tabela)
        resumo_h.loc["Encerrado completo"] = int(completos.sum())
        resumo_h.loc["Encerrado incompleto"] = int((~hyp["Em Hypercare"] & ~completos).sum())
        st.dataframe(resumo_h, use_container_width=True)
        hyp["Avaliação atrasada"] = [", ".join(p for p in trio if p) for trio in zip(*pend)] if len(hyp) else []
        atrasados = hyp[hyp["Avaliação atrasada"] != ""]
        st.markdown(f"**Fila de alerta: avaliações atrasadas** ({num(len(atrasados))})")
        lista(atrasados.sort_values("Dias em Hypercare", ascending=False),
              ["Link", "Resumo", "UF", "Relator", "Inicio Hypercare", "Dias em Hypercare", "Avaliação atrasada"],
              "l_hyp_atr")
        incompletos = hyp[~hyp["Em Hypercare"] & ~completos]
        with st.expander(f"Saíram do Hypercare com avaliação em branco ({num(len(incompletos))})"):
            lista(incompletos, ["Link", "Resumo", "UF", "Relator", "Inicio Hypercare", "Saida Hypercare",
                                "Avaliacao 7 dias", "Avaliacao 15 dias", "Avaliacao 30 dias"], "l_hyp_inc")
        with st.expander(f"Todos em Hypercare agora ({num(int(hyp['Em Hypercare'].sum()))})"):
            lista(hyp[hyp["Em Hypercare"]], ["Link", "Resumo", "UF", "Relator", "Inicio Hypercare",
                                             "Dias em Hypercare", "Avaliacao 7 dias", "Avaliacao 15 dias",
                                             "Avaliacao 30 dias"], "l_hyp_todos")

# ---------- Suporte ----------
with aba_sup:
    if sup.empty:
        st.info("A aba SUPORTE ainda não existe na planilha. Rode o integracao_implantacao.py atualizado.")
    else:
        mes_atual = hoje.to_period("M")
        no_mes = sup[sup["Data Criacao"].dt.to_period("M") == mes_atual]
        mes_ant = sup[sup["Data Criacao"].dt.to_period("M") == mes_atual - 1]
        var = razao(len(no_mes) - len(mes_ant), len(mes_ant))
        resolvidos = sup_per[~sup_per["Aberto"]]
        kpis([
            dict(t=f"8. Chamados em {rotulo_mes(mes_atual.to_timestamp())}", v=num(len(no_mes)),
                 d=None if pd.isna(var) else (f"{'▲' if var > 0 else '▼'} {abs(var):.0%} vs. mês anterior"
                                             .replace(".", ","), "")),
            dict(t="9. 1ª resposta no SLA", v=pct(sup_per["SLA 1ª resposta OK"].mean()), c=LIMA,
                 d=(f"tempo médio {horas(sup_per['Tempo_1a_Resposta_h'].mean())}", "")),
            dict(t="10. Resolução no SLA", v=pct(resolvidos["SLA resolução OK"].mean()), c=LIMA,
                 d=(f"tempo médio {horas(resolvidos['Tempo_Resolucao_h'].mean())}", "")),
            dict(t="Em aberto agora", v=num(sup["Aberto"].sum()), c=CIANO),
        ])
        with st.expander(f"Chamados de {rotulo_mes(mes_atual.to_timestamp())} ({num(len(no_mes))})"):
            lista(no_mes.sort_values("Data Criacao", ascending=False),
                  ["Link", "Resumo", "Status", "Motivo", "Relator", "UF", "Data Criacao"], "l_mes")

        e, d = st.columns(2, gap="medium")
        with e, card("q_sla1", "9. 1ª resposta fora do prazo ou em risco",
                     "Fora do prazo no período e abertos com menos de 25% do prazo restante"):
            risco1 = sup[sup["Aberto"] & (sup["Tempo_Restante_1a_Resposta_h"] <= 0.25 * sup["SLA_1a_Resposta_h"])]
            fora1 = pd.concat([sup_per[sup_per["SLA_1a_Resposta_Violado"] == "Sim"], risco1]).drop_duplicates("Chamado")
            fora1["Situação"] = np.where(fora1["SLA_1a_Resposta_Violado"] == "Sim", "Fora do prazo", "Em risco")
            lista(fora1.sort_values("Data Criacao", ascending=False),
                  ["Link", "Situação", "Relator", "Tempo_1a_Resposta_h", "Status"], "l_sla1",
                  extra={"Tempo_1a_Resposta_h": st.column_config.NumberColumn("Tempo decorrido (h)", format="%.1f")})
        with d, card("q_sla2", "10. Resolução estourada ou próxima de estourar",
                     "Abertos com o prazo estourado ou com menos de 25% restante"):
            risco2 = sup[sup["Aberto"] & (sup["Tempo_Restante_Resolucao_h"] <= 0.25 * sup["SLA_Resolucao_h"])].copy()
            risco2["Situação"] = np.where(risco2["Tempo_Restante_Resolucao_h"] < 0, "Estourado", "Próximo de estourar")
            risco2["Dias em aberto"] = (hoje - risco2["Data Criacao"]).dt.days
            lista(risco2.sort_values("Dias em aberto", ascending=False),
                  ["Link", "Situação", "Status", "Relator", "Dias em aberto"], "l_sla2")

        with card("q_motivo", "11. Motivos dos chamados", "Chamados do período. Clique numa barra para ver os cards"):
            mot = sup_per["Motivo"].value_counts()
            if mot.empty:
                st.info("Nenhum chamado no período.")
            else:
                rot = [f"{m} ({v / mot.sum():.0%})" for m, v in mot.items()]
                fig = barras(rot, mot.values, cor=AZUL, horizontal=True, fmt="%{y:,.0f}",
                             altura=max(260, 34 * len(mot)))
                clicados = selecao(fig, "g_motivo", eixo="y")
                escolhidos = [re.sub(r" \(\d+%\)$", "", c) for c in clicados]
                sel = sup_per[sup_per["Motivo"].isin(escolhidos)] if escolhidos else sup_per
                st.caption(f"{', '.join(escolhidos) if escolhidos else 'Todos os motivos'} ({num(len(sel))} cards)")
                lista(sel.sort_values("Data Criacao", ascending=False),
                      ["Link", "Resumo", "Motivo", "Status", "Relator", "UF", "Data Criacao"], "l_motivo")

        with card("q_evol", "12. Recebidos × resolvidos nos últimos 12 meses",
                  "Barras: chamados criados e resolvidos em cada mês. Linha: saldo em aberto no fim do mês. "
                  "Clique num mês para ver os cards recebidos"):
            meses = pd.period_range(mes_atual - 11, mes_atual, freq="M")
            receb = sup["Data Criacao"].dt.to_period("M").value_counts().reindex(meses, fill_value=0)
            resol = sup["Data Resolucao"].dt.to_period("M").value_counts().reindex(meses, fill_value=0)
            saldo = [((sup["Data Criacao"].dt.to_period("M") <= m)
                      & ~(sup["Data Resolucao"].dt.to_period("M") <= m)).sum() for m in meses]
            rot = [rotulo_mes(m.to_timestamp()) for m in meses]
            fig = go.Figure()
            fig.add_bar(name="Recebidos", x=rot, y=receb.values, marker_color=AZUL, texttemplate="%{y}",
                        textposition="outside", cliponaxis=False)
            fig.add_bar(name="Resolvidos", x=rot, y=resol.values, marker=dict(color=LIMA, line=dict(color=LIMA_ESCURO, width=1)),
                        texttemplate="%{y}", textposition="outside", cliponaxis=False)
            fig.add_scatter(name="Saldo em aberto", x=rot, y=saldo, mode="lines+markers",
                            line=dict(color=ALERTA, width=3))
            fig.update_layout(barmode="group")
            clicados = selecao(estilo(fig, 340, legenda=True, y_titulo="Chamados"), "g_evol")
            if clicados:
                mes_sel = meses[rot.index(clicados[0])]
                rec_mes = sup[sup["Data Criacao"].dt.to_period("M") == mes_sel]
                st.caption(f"Recebidos em {clicados[0]} ({num(len(rec_mes))})")
                lista(rec_mes.sort_values("Data Criacao"), ["Link", "Resumo", "Motivo", "Status", "Relator",
                                                            "Data Criacao", "Data Resolucao"], "l_evol")

# ---------- Uso da ferramenta ----------
with aba_uso:
    st.caption("Uso vindo do banco da Mobato, ligado ao card pelo CNPJ. Os números \"do mês\" vão do dia 1 até hoje; "
               "a aderência compara checklists de recepção com as passagens de chassi no DMS no mesmo período.")
    escopo_uso = st.segmented_control(
        "Mostrar", ["Em onboarding (Quadro 4)", "Implantação finalizada", "Todas com revenda no banco"],
        default="Em onboarding (Quadro 4)", key="escopo_uso") or "Em onboarding (Quadro 4)"
    rev = impl[impl["Revenda_Banco"] != "Não Informado"].copy()
    if escopo_uso.startswith("Em onboarding"):
        rev = rev[rev["Status"].isin(QUADROS["4. Onboarding"])]
    elif escopo_uso.startswith("Implantação finalizada"):
        rev = rev[rev["Status"] == "Implantação Finalizada"]

    ultimo = rev["DATA_ULTIMO_ATENDIMENTO"].where(rev["DATA_ULTIMO_ATENDIMENTO"] <= hoje)  # ignora datas futuras
    rev["Dias sem uso"] = (hoje - ultimo).dt.days
    rev["Uso acumulado"] = rev[["QTD_ATENDIMENTO_CHECKLIST_ACUMULADA", "QTD_ATENDIMENTO_ORCAMENTO_ACUMULADO",
                                "QTD_OS_ACUMULADA"]].fillna(0).sum(axis=1)
    passagens = rev["QTD_PASSAGENS_CHASSI"].where(rev["QTD_PASSAGENS_CHASSI"] > 0)
    rev["Aderência"] = (rev["QTD_CHECKLIST_RECEPCAO"] / passagens * 100).clip(upper=150)
    rev["OS Mobato ÷ DMS"] = rev["QTD_OS"] / rev["QTD_OS_DMS"].where(rev["QTD_OS_DMS"] > 0) * 100
    rev["Situação de uso"] = np.select(
        [rev["DATA_PRIMEIRO_ATENDIMENTO"].isna(),  # nenhum atendimento de qualquer tipo no banco
         rev["Dias sem uso"] > DIAS_SEM_USO,
         rev["Aderência"] < META_ADERENCIA * 100],
        ["Nunca usou", f"Parado há mais de {DIAS_SEM_USO} dias", f"Aderência abaixo de {META_ADERENCIA:.0%}"],
        default="Em uso")

    kpis([
        dict(t="Revendas", v=num(len(rev))),
        dict(t="Nunca usaram", v=num((rev["Situação de uso"] == "Nunca usou").sum()), c=ALERTA),
        dict(t=f"Paradas há mais de {DIAS_SEM_USO} dias", v=num(rev["Situação de uso"].str.startswith("Parado").sum()),
             c=AZUL_ESCURO),
        dict(t=f"Aderência abaixo de {META_ADERENCIA:.0%}", v=num(rev["Situação de uso"].str.startswith("Aderência").sum()),
             c=CIANO),
        dict(t="Aderência mediana no mês", v="—" if rev["Aderência"].isna().all()
             else f"{rev['Aderência'].median():.0f}%", c=LIMA),
    ])

    alerta_uso = rev[rev["Situação de uso"] != "Em uso"]
    ordem_sit = {"Nunca usou": 0, f"Parado há mais de {DIAS_SEM_USO} dias": 1}
    with card("q_uso_alerta", "Alerta de uso", f"{escopo_uso}: revendas que nunca usaram, estão sem atendimento há mais "
              f"de {DIAS_SEM_USO} dias ou com aderência abaixo da meta"):
        if alerta_uso.empty:
            st.success("Nenhuma revenda em alerta neste recorte.")
        else:
            lista(alerta_uso.assign(_o=alerta_uso["Situação de uso"].map(ordem_sit).fillna(2))
                  .sort_values(["_o", "Dias sem uso"], ascending=[True, False]),
                  ["Link", "Revenda_Banco", "Situação de uso", "Status", "Dias no status atual", "DATA_PRIMEIRO_ATENDIMENTO",
                   "DATA_ULTIMO_ATENDIMENTO", "Dias sem uso", "Aderência", "QTD_CHECKLIST_RECEPCAO",
                   "QTD_PASSAGENS_CHASSI", "Relator", "UF"], "l_uso_alerta", altura=420,
                  extra={"Revenda_Banco": "Revenda",
                         "DATA_PRIMEIRO_ATENDIMENTO": st.column_config.DateColumn("1º atendimento", format="DD/MM/YYYY"),
                         "DATA_ULTIMO_ATENDIMENTO": st.column_config.DateColumn("Último atendimento", format="DD/MM/YYYY"),
                         "Dias no status atual": "Dias na etapa",
                         "Aderência": st.column_config.ProgressColumn("Aderência no mês", format="%.0f%%",
                                                                      min_value=0, max_value=100),
                         "QTD_CHECKLIST_RECEPCAO": "Checklists no mês", "QTD_PASSAGENS_CHASSI": "Passagens no mês"})

    e, d = st.columns([3, 2], gap="medium")
    with e, card("q_uso_ader", "Aderência no mês por revenda",
                 f"Checklists de recepção ÷ passagens de chassi no DMS. Linha tracejada: meta de {META_ADERENCIA:.0%}. "
                 "Clique numa barra para ver o detalhe"):
        ad = rev.dropna(subset=["Aderência"]).sort_values("Aderência").head(25)
        if ad.empty:
            st.info("Nenhuma revenda com passagens no DMS neste mês.")
        else:
            nomes_ad = ad["Revenda_Banco"].str.slice(0, 32).tolist()
            fig = barras(nomes_ad, ad["Aderência"].values, horizontal=True, fmt="%{y:.0f}%",
                         cor=[ALERTA if v < META_ADERENCIA * 100 else LIMA for v in ad["Aderência"]],
                         altura=max(300, 26 * len(ad)))
            fig.add_vline(x=META_ADERENCIA * 100, line_dash="dash", line_color=TINTA_SUAVE)
            clicados = selecao(fig, "g_uso_ader", eixo="y")
            if clicados:
                det = ad[ad["Revenda_Banco"].str.slice(0, 32).isin(clicados)]
                lista(det, ["Link", "Revenda_Banco", "Status", "QTD_CHECKLIST_RECEPCAO", "QTD_PASSAGENS_CHASSI",
                            "QTD_OS", "QTD_OS_DMS", "DATA_ULTIMO_ATENDIMENTO"], "l_uso_ader",
                      extra={"Revenda_Banco": "Revenda", "QTD_CHECKLIST_RECEPCAO": "Checklists",
                             "QTD_PASSAGENS_CHASSI": "Passagens", "QTD_OS": "OS Mobato", "QTD_OS_DMS": "OS DMS"})
    with d, card("q_uso_mod", "Uso por módulo no mês", "Soma das revendas do recorte"):
        mods = pd.Series({rot: rev[col].sum() for col, rot in MODULOS_USO.items() if col in rev}).sort_values(ascending=False)
        grafico(barras(mods.index, mods.values, cor=AZUL, horizontal=True, fmt="%{y:,.0f}",
                       altura=max(300, 34 * len(mods))), "g_uso_mod")

    with card("q_usotab", "Uso por revenda", "Mês corrente por módulo, acumulado e datas de uso"):
        cols_mod = [c for c in MODULOS_USO if c in rev.columns]
        lista(rev.sort_values("Dias sem uso", ascending=False),
              ["Link", "Revenda_Banco", "Situação de uso", "Status", "Marca", "UF", "DATA_IMPLANTACAO",
               "DATA_PRIMEIRO_ATENDIMENTO", "DIAS_IMPLANT_ATE_1O_ATEND", "DATA_ULTIMO_ATENDIMENTO", "Dias sem uso",
               "Aderência", "OS Mobato ÷ DMS"] + cols_mod + ["Uso acumulado"], "l_uso", altura=520,
              extra={"Revenda_Banco": "Revenda",
                     "DATA_IMPLANTACAO": st.column_config.DateColumn("Implantação", format="DD/MM/YYYY"),
                     "DATA_PRIMEIRO_ATENDIMENTO": st.column_config.DateColumn("1º atendimento", format="DD/MM/YYYY"),
                     "DATA_ULTIMO_ATENDIMENTO": st.column_config.DateColumn("Último atendimento", format="DD/MM/YYYY"),
                     "DIAS_IMPLANT_ATE_1O_ATEND": "Dias até o 1º atend.",
                     "Aderência": st.column_config.NumberColumn("Aderência no mês", format="%.0f%%"),
                     "OS Mobato ÷ DMS": st.column_config.NumberColumn(format="%.0f%%"),
                     **{c: MODULOS_USO[c] for c in cols_mod}})

    alertas = impl[impl["Alerta_Cadastro"] != "Não Informado"]
    if len(alertas):
        with card("q_cad", "Alertas de cadastro", "Em etapa que exige a revenda criada no banco, mas o CNPJ não foi encontrado"):
            lista(alertas, ["Link", "Resumo", "Status", "Relator", "UF", "Alerta_Cadastro"], "l_cad")


# ---------- Por analista ----------
ETAPAS_ANALISTA = [m.group(1) for c in impl.columns
                   if (m := re.match(r"^Estourou (.+)$", c)) and m.group(1) not in {"Treinamento"}]


def etapas_medidas(df: pd.DataFrame) -> tuple[pd.Series, pd.Series, pd.Series]:
    """Por card: etapas com SLA medido, etapas estouradas e os nomes das estouradas."""
    if not ETAPAS_ANALISTA:
        vazio = pd.Series(0, index=df.index)
        return vazio, vazio, pd.Series("", index=df.index)
    est = df[[f"Estourou {e}" for e in ETAPAS_ANALISTA]].astype(str)
    est.columns = ETAPAS_ANALISTA
    nomes = est.apply(lambda r: ", ".join(e for e in ETAPAS_ANALISTA if r[e] == "Sim"), axis=1)
    return est.isin(["Sim", "Não"]).sum(axis=1), (est == "Sim").sum(axis=1), nomes


def estourou_suporte(df: pd.DataFrame) -> pd.Series:
    return (df["SLA_1a_Resposta_Violado"].eq("Sim") | df["SLA_Resolucao_Violado"].eq("Sim")
            | (df["Aberto"] & (df["Tempo_Restante_Resolucao_h"] < 0)))


def do_analista(df: pd.DataFrame, nome: str) -> pd.Series:
    """Cards cujo responsável começa com o nome configurado ("Lia" pega "Lia Souza", por exemplo)."""
    return df["Responsável"].str.lower().str.startswith(nome.lower())


def resumo_impl(g: pd.DataFrame, g_per: pd.DataFrame) -> dict:
    abertos_g = g[g["Aberto"] & (g["Quadro"] != "Outros")]
    finalizados = g[(g["Status"] == "Implantação Finalizada") & g["Data Resolucao"].between(ini_ts, fim_ts)]
    medidos, estourados, _ = etapas_medidas(g_per)
    return {
        "Em andamento": len(abertos_g),
        f"Parados {DIAS_ALERTA}+ dias": int((abertos_g["Dias no status atual"] >= DIAS_ALERTA).sum()),
        "Criados no período": len(g_per),
        "Finalizados no período": len(finalizados),
        "Dias médios de implantação": (finalizados["Data Resolucao"] - finalizados["Data Criacao"]).dt.days.mean(),
        "SLA de etapa no prazo": razao(medidos.sum() - estourados.sum(), medidos.sum()) * 100,
        "Etapas estouradas": int(estourados.sum()),
    }


def resumo_sup(g: pd.DataFrame, g_per: pd.DataFrame) -> dict:
    resolvidos = g_per[~g_per["Aberto"]]
    return {
        "Chamados no período": len(g_per),
        "Resolvidos no período": int(g["Data Resolucao"].between(ini_ts, fim_ts).sum()),
        "Em aberto agora": int(g["Aberto"].sum()),
        "1ª resposta no SLA": g_per["SLA 1ª resposta OK"].mean() * 100,
        "Média 1ª resposta (h)": g_per["Tempo_1a_Resposta_h"].mean(),
        "Resolução no SLA": resolvidos["SLA resolução OK"].mean() * 100,
        "Média resolução (h)": resolvidos["Tempo_Resolucao_h"].mean(),
        "SLAs estourados": int(estourou_suporte(g_per).sum()),
    }


with aba_analista:
    st.caption("Analista é o **responsável atual** do card no Jira. Mostra só os analistas do time de implantação "
               "(lista `ANALISTAS` no código). Os números \"no período\" usam o período da barra lateral.")
    analista = st.selectbox("Ver detalhe do analista", ANALISTAS, index=None, placeholder="Escolha um analista")
    if analista:
        mi, mi_per = impl[do_analista(impl, analista)], impl_per[do_analista(impl_per, analista)]
        ms, ms_per = sup[do_analista(sup, analista)], sup_per[do_analista(sup_per, analista)]
        if mi.empty and ms.empty:
            st.info(f"{analista} ainda não tem cards no Jira como responsável.")
        ri, rs = resumo_impl(mi, mi_per), resumo_sup(ms, ms_per)
        st.markdown("**Implantação**")
        kpis([
            dict(t="Em andamento", v=num(ri["Em andamento"])),
            dict(t=f"Parados há {DIAS_ALERTA}+ dias", v=num(ri[f"Parados {DIAS_ALERTA}+ dias"]), c=ALERTA),
            dict(t="Finalizados no período", v=num(ri["Finalizados no período"]), c=LIMA),
            dict(t="Dias médios de implantação", v="—" if pd.isna(ri["Dias médios de implantação"])
                 else f"{ri['Dias médios de implantação']:.0f}", c=AZUL_ESCURO),
            dict(t="SLA de etapa no prazo", v=pct(ri["SLA de etapa no prazo"] / 100), c=CIANO,
                 d=(f"{num(ri['Etapas estouradas'])} etapas estouradas", "")),
        ])
        st.markdown("**Suporte**")
        kpis([
            dict(t="Chamados no período", v=num(rs["Chamados no período"])),
            dict(t="Em aberto agora", v=num(rs["Em aberto agora"]), c=CIANO),
            dict(t="1ª resposta no SLA", v=pct(rs["1ª resposta no SLA"] / 100), c=LIMA,
                 d=(f"tempo médio {horas(rs['Média 1ª resposta (h)'])}", "")),
            dict(t="Resolução no SLA", v=pct(rs["Resolução no SLA"] / 100), c=LIMA,
                 d=(f"tempo médio {horas(rs['Média resolução (h)'])}", "")),
            dict(t="Chamados com SLA estourado", v=num(rs["SLAs estourados"]), c=ALERTA),
        ])

        e, d = st.columns(2, gap="medium")
        with e, card("an_impl_ab", "Implantações em andamento", "Da mais parada para a menos parada"):
            lista(mi[mi["Aberto"] & (mi["Quadro"] != "Outros")].sort_values("Dias no status atual", ascending=False),
                  ["Link", "Resumo", "Status", "Dias no status atual", "UF", "Relator"], "l_an_impl_ab")
        with d, card("an_sup_ab", "Suporte em aberto", "Do mais antigo para o mais recente"):
            ab_s = ms[ms["Aberto"]].assign(**{"Dias em aberto": lambda x: (hoje - x["Data Criacao"]).dt.days})
            lista(ab_s.sort_values("Dias em aberto", ascending=False),
                  ["Link", "Resumo", "Motivo", "Status", "Dias em aberto", "Relator"], "l_an_sup_ab")

        e, d = st.columns(2, gap="medium")
        with e, card("an_impl_est", "Implantações com SLA de etapa estourado", "Cards criados no período"):
            _, est_n, est_nomes = etapas_medidas(mi_per)
            lista(mi_per.assign(**{"Etapas estouradas": est_nomes})[est_n > 0].sort_values("Data Criacao", ascending=False),
                  ["Link", "Resumo", "Status", "Etapas estouradas", "UF"], "l_an_impl_est")
        with d, card("an_sup_est", "Suporte com SLA estourado", "Chamados criados no período"):
            se = ms_per[estourou_suporte(ms_per)].copy()
            se["SLA estourado"] = np.where(se["SLA_1a_Resposta_Violado"].eq("Sim"), "1ª resposta", "") + \
                np.where(se["SLA_Resolucao_Violado"].eq("Sim") | (se["Aberto"] & (se["Tempo_Restante_Resolucao_h"] < 0)),
                         np.where(se["SLA_1a_Resposta_Violado"].eq("Sim"), ", resolução", "resolução"), "")
            lista(se.sort_values("Data Criacao", ascending=False),
                  ["Link", "Resumo", "SLA estourado", "Motivo", "Status", "Data Criacao"], "l_an_sup_est")

    with card("an_tab_impl", "Implantação por analista", f"\"No período\": cards criados ou finalizados de "
              f"{ini:%d/%m/%Y} a {fim:%d/%m/%Y}; \"Em andamento\" e \"Parados\" são a situação atual"):
        tab_i = pd.DataFrame({a: resumo_impl(impl[do_analista(impl, a)], impl_per[do_analista(impl_per, a)])
                              for a in ANALISTAS}).T.rename_axis("Analista").reset_index()
        tab_i[tab_i.columns[1:]] = tab_i[tab_i.columns[1:]].apply(pd.to_numeric, errors="coerce")
        st.dataframe(tab_i.sort_values("Em andamento", ascending=False), hide_index=True, key="t_an_impl",
                     column_config={**{c: st.column_config.NumberColumn(format="%d") for c in tab_i.columns
                                       if c not in ("Analista", "SLA de etapa no prazo", "Dias médios de implantação")},
                                    "SLA de etapa no prazo": COL_PCT_BARRA,
                                    "Dias médios de implantação": st.column_config.NumberColumn(format="%.0f")})
    with card("an_tab_sup", "Suporte por analista", f"Chamados criados de {ini:%d/%m/%Y} a {fim:%d/%m/%Y}; "
              "\"Em aberto agora\" considera qualquer data"):
        tab_s = pd.DataFrame({a: resumo_sup(sup[do_analista(sup, a)], sup_per[do_analista(sup_per, a)])
                              for a in ANALISTAS}).T.rename_axis("Analista").reset_index()
        tab_s[tab_s.columns[1:]] = tab_s[tab_s.columns[1:]].apply(pd.to_numeric, errors="coerce")
        if not tab_s.empty:
            st.dataframe(tab_s.sort_values("Chamados no período", ascending=False), hide_index=True, key="t_an_sup",
                         column_config={**{c: st.column_config.NumberColumn(format="%d") for c in
                                           ("Chamados no período", "Resolvidos no período", "Em aberto agora",
                                            "SLAs estourados")},
                                        "1ª resposta no SLA": COL_PCT_BARRA, "Resolução no SLA": COL_PCT_BARRA,
                                        "Média 1ª resposta (h)": st.column_config.NumberColumn(format="%.1f"),
                                        "Média resolução (h)": st.column_config.NumberColumn(format="%.1f")})


# ---------- Por regional ----------
with aba_regional:
    st.caption("Regional da rede de vendas de quem abriu o card (relator), pelo gestores.csv. Quem está fora da "
               "rede aparece pela origem do e-mail: \"Brazzo fora da lista da rede\" (falta no gestores.csv), "
               "\"Revise (interno)\", \"Concessionária / cliente\", \"Formulário automático\" ou "
               "\"Sem e-mail visível no Jira\".")
    em_andamento = impl[impl["Aberto"] & (impl["Quadro"] != "Outros")]
    sem_uso_alerta = alertas_entrada[ALERTA_SEM_USO][0]
    finalizados_per = impl[(impl["Status"] == "Implantação Finalizada") & impl["Data Resolucao"].between(ini_ts, fim_ts)]
    tab_r = pd.DataFrame({
        "Em andamento": em_andamento.groupby("Regional").size(),
        f"Parados {DIAS_ALERTA}+ dias": em_andamento[em_andamento["Dias no status atual"] >= DIAS_ALERTA]
        .groupby("Regional").size(),
        "Criados no período": impl_per.groupby("Regional").size(),
        "Finalizados no período": finalizados_per.groupby("Regional").size(),
        f"Presencial sem uso {DIAS_ALERTA_ENTRADA}+ dias": sem_uso_alerta.groupby("Regional").size(),
        "Presenciais atrasadas": agenda[agenda["Situação"] == "Atrasada"].groupby("Regional").size(),
        "Suporte no período": sup_per.groupby("Regional").size(),
    }).fillna(0).astype(int).sort_values("Em andamento", ascending=False).rename_axis("Regional").reset_index()

    with card("rg_graf", "Implantações em andamento por regional", "Quadros 2 a 4, por etapa. Clique numa barra "
              "para ver os cards da regional"):
        if em_andamento.empty:
            st.info("Nenhuma implantação em andamento com esses filtros.")
        else:
            ordem_rg = tab_r["Regional"].tolist()
            fig = go.Figure()
            for q, cor in COR_QUADRO.items():
                v = em_andamento[em_andamento["Quadro"] == q].groupby("Regional").size().reindex(ordem_rg, fill_value=0)
                fig.add_bar(name=q, x=v.index, y=v.values, marker_color=cor)
            fig.update_layout(barmode="stack")
            fig.update_xaxes(tickangle=-25)
            clicados = selecao(estilo(fig, 340, legenda=True, y_titulo="Cards"), "g_regional")
            rg_sel = clicados[0] if clicados else None
            sel = em_andamento[em_andamento["Regional"] == rg_sel] if rg_sel else em_andamento
            st.caption(f"{rg_sel or 'Todas as regionais'} ({num(len(sel))} cards)")
            lista(sel.sort_values("Dias no status atual", ascending=False),
                  ["Link", "Resumo", "Regional", "Relator", "Status", "Quadro", "Dias no status atual", "UF"],
                  "l_regional")

    with card("rg_tab", "Resumo por regional", f"\"No período\": de {ini:%d/%m/%Y} a {fim:%d/%m/%Y}. Os demais "
              "números são a situação atual"):
        st.dataframe(tab_r, hide_index=True, key="t_regional",
                     column_config={c: st.column_config.NumberColumn(format="%d") for c in tab_r.columns[1:]})


# ---------- Cards ----------
with aba_cards:
    origem = st.radio("Base", ["Implantação", "Suporte"], horizontal=True)
    base_cards = impl_per if origem == "Implantação" else sup_per
    dica = "Número do card: 48 mostra os que começam com 48, 488 afunila, e assim por diante"
    busca = (st_keyup("Buscar card", placeholder=dica, debounce=300, key="busca_card") if st_keyup
             else st.text_input("Buscar card", placeholder=dica, key="busca_card"))
    prefixos = tuple(re.findall(r"\d+", busca or ""))
    if prefixos:
        todos = impl if origem == "Implantação" else sup
        numero = todos["Chamado"].astype(str).str.extract(r"(\d+)$", expand=False).fillna("")
        base_cards = todos[numero.str.startswith(prefixos)]
    with card("q_cards", f"Cards de {origem.lower()}", f"{num(len(base_cards))} cards"):
        colunas = (["Link", "Resumo", "Status", "Quadro", "Request Type", "Relator", "Responsável", "UF", "Marca",
                    "Data Criacao", "Dias no status atual"] if origem == "Implantação" else
                   ["Link", "Resumo", "Status", "Motivo", "Relator", "Responsável", "UF", "Marca", "Data Criacao",
                    "Data Resolucao", "SLA_1a_Resposta_Violado", "SLA_Resolucao_Violado"])
        lista(base_cards.sort_values("Data Criacao", ascending=False), colunas, "l_cards", altura=560)
        csv = base_cards.drop(columns=["Link"]).to_csv(index=False, sep=";", decimal=",", date_format="%d/%m/%Y")
        st.download_button("Baixar CSV", csv.encode("utf-8-sig"), f"cards_{origem.lower()}.csv", "text/csv")


# ---------- Apresentação de resultados ----------
def tipo_solicitacao(rt: pd.Series) -> pd.Series:
    t = rt.str.lower()
    return np.select([t.str.contains("nova implanta"), t.str.contains("regulariza"), t.str.contains("atualiza")],
                     ["Nova implantação", "Regularização jurídica", "Atualização cadastral"], default="Outros")


def dias(x: float, casas: int = 1) -> str:
    return "—" if pd.isna(x) else f"{x:.{casas}f} dias".replace(".", ",")


def var_txt(atual: float, anterior: float) -> str:
    v = razao(atual - anterior, anterior)
    if pd.isna(v):
        return "—"
    return ("▲ +" if v > 0 else "▼ " if v < 0 else "▬ ") + f"{v:.1%}".replace(".", ",")


def caixa(classe: str, titulo: str, texto: str) -> None:
    itens = "".join(f"<li>{html.escape(l.lstrip('•-* ').strip())}</li>" for l in texto.splitlines() if l.strip())
    st.markdown(f"<div class='ap-box {classe}'><b class='t'>{html.escape(titulo)}</b><ul>{itens}</ul></div>",
                unsafe_allow_html=True)


def barras_html(linhas: list[tuple]) -> None:
    """Lista de barras horizontais em HTML (nítida na tela e na impressão).
    linhas: (rótulo, valor da barra, texto em destaque, texto secundário, cor)."""
    maximo = max((v for _, v, *_ in linhas), default=0) or 1
    corpo = "".join(
        f"<div class='l'>{html.escape(r)}</div><div class='t'><span style='width:{100 * v / maximo:.1f}%;--c:{c}'>"
        f"</span></div><div class='v'>{html.escape(d)}<small>{html.escape(sub)}</small></div>"
        for r, v, d, sub, c in linhas)
    st.markdown(f"<div class='ap-bars'>{corpo}</div>", unsafe_allow_html=True)


def secao(rotulo: str, titulo: str) -> None:
    st.markdown(f"<div class='ap-sec'>{html.escape(rotulo)}</div><div class='ap-tit'>{html.escape(titulo)}</div>",
                unsafe_allow_html=True)


def fonte(texto: str) -> None:
    st.markdown(f"<div class='ap-fonte'>Fonte: {html.escape(texto)}</div>", unsafe_allow_html=True)


# Etapas somadas no TTV (criação do card → fim da Integração) e no lead time da implantação.
# "Aguardando Termo Assinado" é o termo de entrega e "Validação de Ambiente" é a antiga fila de onboarding:
# as duas acontecem DEPOIS da ativação técnica e ficam fora do TTV (como na apresentação executiva).
ETAPAS_TTV = [s for s in QUADROS["2. Novas implantações"]
              if s not in FILAS_FORA_ALERTA | {"Aguardando Termo Assinado"}] + [
    "Fila de Implantação", "Configuração de ambiente", "Integração", "Dependência externa", "Pendência DMS"]
ETAPAS_LEAD = ["Fila de Implantação", "Dependência externa", "Integração"]
ETAPAS_DEPOIS_ATIVACAO = ["Validação de Ambiente", "Validação Checklist de Implantação", "Implantação Presencial",
                          "Fila Onboarding", "Kickoff", "Treinamento", "Hypercare", "Certificação", "Handoff",
                          "Aguardando Termo Assinado"]


def kaplan_meier(duracao: pd.Series, evento: pd.Series) -> pd.Series:
    """Curva de Kaplan-Meier: S(t) = chance de ainda NÃO ter ativado depois de t dias.

    Os cards em andamento entram com o tempo que já acumularam (censurados), em vez de ficarem de fora:
    sem isso o TTV sai otimista, porque só conta quem já terminou.
    """
    d = pd.DataFrame({"t": duracao.astype(float), "e": evento.astype(bool)}).dropna()
    if not d["e"].any():
        return pd.Series(dtype=float)
    tempos = np.sort(d.loc[d["e"], "t"].unique())
    t, e = d["t"].to_numpy(), d["e"].to_numpy()
    em_risco = np.array([(t >= x).sum() for x in tempos])
    eventos = np.array([((t == x) & e).sum() for x in tempos])
    return pd.Series(np.cumprod(1 - eventos / em_risco), index=tempos)


def mediana_km(curva: pd.Series) -> float:
    """Tempo em que metade dos cards já ativou; NaN se ainda não chegou a 50%."""
    abaixo = curva[curva <= 0.5]
    return float(abaixo.index[0]) if len(abaixo) else np.nan


def ativados_ate(curva: pd.Series, dias_lim: float) -> float:
    """% dos cards ativados em até N dias, pela curva."""
    if curva.empty:
        return np.nan
    antes = curva[curva.index <= dias_lim]
    return 1 - (antes.iloc[-1] if len(antes) else 1.0)
SUPORTE_RESOLVIDO = {"Resolvido", "Fechado Sem Resposta"}
CANCELADOS = {"Implantação Cancelada", "Implantação Não Autorizada", "Fechado Sem Resposta"}

with aba_apres:
    meses_ap = pd.period_range(ini_ts, fim_ts, freq="M")
    rot_ap = [rotulo_mes(m.to_timestamp()) for m in meses_ap]
    periodo_txt = f"{rotulo_mes(ini_ts)} a {rotulo_mes(fim_ts)}" if len(meses_ap) > 1 else rotulo_mes(ini_ts)
    filtros_txt = " · ".join(f"{n}: {', '.join(v)}" for n, v in
                             (("Marca", f_marca), ("UF", f_uf), ("Regional", f_regional), ("Relator", f_relator)) if v)

    # ---- base de cálculo (tudo respeita o período e os filtros da barra lateral)
    sol = impl_per[~impl_per["Status"].isin(CANCELADOS)].copy()
    sol["Tipo"] = tipo_solicitacao(sol["Request Type"])
    sol["Mes"] = sol["Data Criacao"].dt.to_period("M")
    ant_ini, ant_fim = ini_ts - pd.DateOffset(years=1), fim_ts - pd.DateOffset(years=1)
    sol_ant = impl[impl["Data Criacao"].between(ant_ini, ant_fim) & ~impl["Status"].isin(CANCELADOS)].copy()
    sol_ant["Tipo"] = tipo_solicitacao(sol_ant["Request Type"])
    concluidos = sol["Status"].isin({"Implantação Finalizada", "BackOffice"})
    backlog = impl[impl["Aberto"] & (impl["Quadro"] != "Outros")]

    col_h = lambda s: f"Horas em '{s}'"  # noqa: E731
    horas_de = lambda df, etapas: df[[col_h(s) for s in etapas if col_h(s) in df.columns]].fillna(0).sum(axis=1)  # noqa: E731
    # Chegou à ativação técnica: passou pela Integração, por alguma etapa posterior ou já foi finalizado
    chegou_int = ((horas_de(sol, ["Integração"] + ETAPAS_DEPOIS_ATIVACAO) > 0)
                  | (sol["Status"] == "Implantação Finalizada"))
    dur_ttv = horas_de(sol, ETAPAS_TTV) / 24
    ttv = dur_ttv[chegou_int]
    ttv = ttv[(ttv > 0) & (ttv < 1000)]  # descarta registros inconsistentes
    # Kaplan-Meier: já ativados + em andamento (com o tempo acumulado até hoje). Fechados sem ativar ficam de fora.
    em_andamento = sol["Aberto"] & ~chegou_int
    base_km = (chegou_int | em_andamento) & (dur_ttv > 0) & (dur_ttv < 1000)
    curva_ttv = kaplan_meier(dur_ttv[base_km], chegou_int[base_km])
    ttv_km = mediana_km(curva_ttv)
    n_andamento = int((base_km & em_andamento).sum())
    lead = (horas_de(sol, ETAPAS_LEAD) / 24)[chegou_int]
    lead = lead[(lead >= 0) & (lead < 1000)]

    sup_res = sup_per[sup_per["Status"].isin(SUPORTE_RESOLVIDO)]  # transferidos para o suporte não contam
    taxa_res = razao(len(sup_res), len(sup_per))
    vol_mes = sol[sol["Tipo"] == "Nova implantação"].groupby("Mes").size().reindex(meses_ap, fill_value=0)
    melhor_mes = rot_ap[int(np.argmax(vol_mes.values))] if vol_mes.sum() else "—"
    novas, novas_ant = (sol["Tipo"] == "Nova implantação").sum(), (sol_ant["Tipo"] == "Nova implantação").sum()

    # ---- controles (não aparecem na impressão)
    with st.container(key="noprint_ap"):
        st.caption("Relatório executivo com o período e os filtros da barra lateral. Para gerar o PDF, use o botão "
                   "**Imprimir / salvar PDF** (não o Ctrl+P, que não ajusta os gráficos à folha), escolha **Salvar "
                   "como PDF**, orientação **paisagem** e marque **Gráficos de plano de fundo**. Cada bloco sai numa "
                   "página.")
        import streamlit.components.v1 as components
        # Antes de imprimir, a página assume a largura da folha (os gráficos se redesenham), depois volta ao normal
        components.html("""
<button id="imp" style="background:#078CA9;color:#fff;border:0;border-radius:8px;padding:9px 18px;
        font:600 14px sans-serif;cursor:pointer">Imprimir / salvar PDF</button>
<script>
document.getElementById('imp').onclick = () => {
  const w = window.parent, b = w.document.body;
  b.classList.add('modo-impressao'); w.dispatchEvent(new Event('resize'));
  setTimeout(() => { w.print();
    setTimeout(() => { b.classList.remove('modo-impressao'); w.dispatchEvent(new Event('resize')); }, 600);
  }, 2500);
};
</script>""", height=48)

    destaques_auto = "\n".join([
        f"{melhor_mes} foi o mês com mais novas solicitações de implantação ({num(vol_mes.max())}).",
        f"Tempo mediano de 1ª resposta do suporte de implantação: {horas(sup_per['Tempo_1a_Resposta_h'].median())}.",
        f"{pct(taxa_res)} dos chamados de suporte do período resolvidos.",
    ])
    atencao_auto = "\n".join([
        f"Novas implantações {var_txt(novas, novas_ant)} frente ao mesmo período do ano anterior ({num(novas_ant)} → {num(novas)}).",
        f"TTV mediano de {dias(ttv_km)} contando os {num(n_andamento)} cards ainda em andamento "
        f"({dias(ttv.median())} olhando só os já ativados); {pct(1 - ativados_ate(curva_ttv, 90))} ainda não "
        "tinham ativado após 90 dias.",
        f"Backlog de {num(len(backlog))} cards em andamento nos Quadros 2 a 4.",
    ])
    chave_txt = f"{ini_ts:%Y%m%d}{fim_ts:%Y%m%d}{filtros_txt}"
    with st.container(key="noprint_textos"):
        with st.expander("Editar textos da apresentação (destaques, atenção e plano de ação)"):
            t_pos = st.text_area("Destaques positivos (um por linha)", destaques_auto, key=f"ap_pos_{chave_txt}")
            t_neg = st.text_area("Pontos de atenção (um por linha)", atencao_auto, key=f"ap_neg_{chave_txt}")
            t_plano = st.text_area("Plano de ação (um por linha)", "\n".join([
                "Priorizar a redução do tempo nas filas com maior espera (ver Jornada do Cliente).",
                "Reduzir o backlog: higienizar cards antigos sem atualização.",
                "Ampliar a coleta da pesquisa de satisfação pós-implantação.",
            ]), key=f"ap_plano_{chave_txt}")

    # ---- 1. Capa
    with st.container(key="slide_capa"):
        st.markdown(
            "<div class='ap-capa'><div class='k'>RELATÓRIO EXECUTIVO · CUSTOMER SUCCESS & IMPLANTAÇÃO</div>"
            "<h1>Performance de Implantação,<br>Onboarding e Suporte</h1>"
            f"<p>{html.escape(periodo_txt)}{' · ' + html.escape(filtros_txt) if filtros_txt else ''}</p>"
            f"<p style='margin-top:18px;font-size:13px'>Gerado em {hoje:%d/%m/%Y}</p></div>", unsafe_allow_html=True)

    # ---- 2. Resumo executivo
    with st.container(key="slide_resumo"):
        secao("RESUMO", "Resumo Executivo")
        kpis([
            dict(t="Solicitações de implantação", v=num(len(sol)), d=(f"{num(novas)} novas implantações", "")),
            dict(t="Concluídas (Finalizada ou BackOffice)", v=num(concluidos.sum()), c=LIMA_ESCURO,
                 d=(f"conversão de {pct(razao(concluidos.sum(), len(sol)))}", "")),
            dict(t="TTV mediano (criação → ativação técnica)", v=dias(ttv_km), c=AZUL_ESCURO,
                 d=(f"inclui {num(n_andamento)} em andamento", "")),
            dict(t="Ativados em até 30 dias", v=pct(ativados_ate(curva_ttv, 30)), c=AZUL_ESCURO),
            dict(t="Tickets de suporte", v=num(len(sup_per)), c=CIANO),
            dict(t="Taxa de resolução do suporte", v=pct(taxa_res), c=LIMA),
        ])
        e, d = st.columns(2, gap="medium")
        with e:
            caixa("pos", "DESTAQUES POSITIVOS", t_pos)
        with d:
            caixa("neg", "PONTOS DE ATENÇÃO", t_neg)
        fonte(f"chamados de implantação criados em {periodo_txt}, sem cancelados; suporte de implantação no mesmo período.")

    # ---- 3. Volume
    with st.container(key="slide_volume"):
        secao("VISÃO GERAL", "Volume de Implantações — Evolução e Comparativo Anual")
        e, d = st.columns([3, 2], gap="medium")
        with e, card("ap_vol", "Evolução mensal — solicitações por tipo", "Mês de criação do card"):
            fig = go.Figure()
            for tipo, cor in (("Nova implantação", AZUL_ESCURO), ("Regularização jurídica", "#E0A100"),
                              ("Atualização cadastral", CIANO)):
                v = sol[sol["Tipo"] == tipo].groupby("Mes").size().reindex(meses_ap, fill_value=0)
                if v.sum():
                    fig.add_bar(name=tipo, x=rot_ap, y=v.values, marker_color=cor, texttemplate="%{y}",
                                textposition="outside", cliponaxis=False)
            fig.update_layout(barmode="group")
            grafico(estilo(fig, 320, legenda=True, y_titulo="Solicitações"), "ap_g_vol")
        with d, card("ap_ano", "Comparativo anual", f"{periodo_txt} contra o mesmo período do ano anterior"):
            comp = pd.DataFrame({str(ant_ini.year) if ant_ini.year == ant_fim.year else "Ano anterior":
                                 sol_ant["Tipo"].value_counts(),
                                 str(ini_ts.year) if ini_ts.year == fim_ts.year else "Período": sol["Tipo"].value_counts()}
                                ).fillna(0).astype(int)
            comp.loc["Total"] = comp.sum()
            comp["Variação"] = [var_txt(b, a) for a, b in zip(comp.iloc[:, 0], comp.iloc[:, 1])]
            fig = barras(comp.columns[:2].tolist(), comp.loc["Total"].iloc[:2].values, cor=[CIANO, AZUL_ESCURO],
                         y_titulo="Solicitações", altura=200)
            fig.update_xaxes(type="category")
            grafico(fig, "ap_g_ano")
            st.dataframe(comp.rename_axis("Tipo").reset_index(), hide_index=True, key="ap_t_ano")
        fonte("Status Implantação (Jira HDI), tipo de solicitação do card; sem cancelados.")

    # ---- 4. Marcas e regionais
    with st.container(key="slide_marcas"):
        secao("VISÃO GERAL", "Top 10 Marcas e Regionais — Novas Implantações")
        nov = sol[sol["Tipo"] == "Nova implantação"]
        ult, pen = meses_ap[-1], meses_ap[-2] if len(meses_ap) > 1 else None
        e, d = st.columns(2, gap="medium")
        with e, card("ap_marca", "Top 10 marcas", f"Acumulado no período, último mês e tendência ({rotulo_mes(ult.to_timestamp())} "
                     f"vs mês anterior)"):
            tm = nov.groupby("Marca").agg(Acumulado=("Chamado", "size"),
                                          Ultimo=("Mes", lambda m: int((m == ult).sum())),
                                          Anterior=("Mes", lambda m: int((m == pen).sum()) if pen is not None else 0))
            tm = tm.sort_values("Acumulado", ascending=False).head(10)
            tm["Tendência"] = [("▲ novo" if a == 0 and u > 0 else var_txt(u, a) if a else "▬ 0")
                               for u, a in zip(tm["Ultimo"], tm["Anterior"])]
            st.dataframe(tm.rename(columns={"Ultimo": rotulo_mes(ult.to_timestamp())}).drop(columns="Anterior")
                         .reset_index(), hide_index=True, key="ap_t_marca", height=400)
        with d, card("ap_reg", "Top 10 regionais", "Regional da rede de vendas de quem abriu o card"):
            da_rede = nov["Regional"].str.upper().str.startswith(("REGIONAL", "EQUIPE"))
            tr = nov.loc[da_rede, "Regional"].value_counts().head(10)
            grafico(barras(tr.index, tr.values, cor="#E0A100", horizontal=True, fmt="%{x}", altura=380), "ap_g_reg")
            st.caption(f"{num((~da_rede).sum())} novas implantações abertas por quem não está na rede de vendas "
                       "(time interno, concessionária, formulário) ficam fora do ranking.")
        fonte("Status Implantação (Jira HDI), apenas 'Nova implantação'.")

    # ---- 5. Solicitadas x concluídas
    with st.container(key="slide_conv"):
        secao("VISÃO GERAL", "Implantações Solicitadas x Concluídas")
        kpis([dict(t="Solicitadas no período", v=num(len(sol))),
              dict(t="Concluídas (Finalizada ou BackOffice)", v=num(concluidos.sum()), c=LIMA_ESCURO),
              dict(t="Taxa de conversão", v=pct(razao(concluidos.sum(), len(sol))), c=AZUL_ESCURO),
              dict(t="Backlog hoje (Quadros 2 a 4)", v=num(len(backlog)), c="#E0A100")])
        with card("ap_conv", "Evolução mensal — solicitadas x concluídas", "Pelo mês de criação do card: dos "
                  "solicitados no mês, quantos já foram concluídos"):
            s_m = sol.groupby("Mes").size().reindex(meses_ap, fill_value=0)
            c_m = sol[concluidos].groupby("Mes").size().reindex(meses_ap, fill_value=0)
            fig = go.Figure()
            fig.add_scatter(name="Solicitadas", x=rot_ap, y=s_m.values, mode="lines+markers+text", text=s_m.values,
                            textposition="top center", line=dict(color=CIANO, width=3))
            fig.add_scatter(name="Concluídas", x=rot_ap, y=c_m.values, mode="lines+markers+text", text=c_m.values,
                            textposition="bottom center", line=dict(color=AZUL_ESCURO, width=3))
            grafico(estilo(fig, 330, legenda=True, y_titulo="Cards"), "ap_g_conv")
        fonte("Status Implantação (Jira HDI); meses recentes ainda em andamento.")

    # ---- 6. Jornada do cliente
    with st.container(key="slide_jornada"):
        secao("JORNADA DO CLIENTE", "Tempo em cada fila — Quadros 2, 3 e 4")
        st.caption("Mediana de dias em cada fila, entre os cards criados no período que passaram por ela (sem "
                   "cancelados e sem BackOffice). Em amarelo, as 2 maiores esperas de cada quadro.")
        col_e, col_d = st.columns(2, gap="medium")
        cols_q = [col_e, col_d, col_d]
        for (quadro, filas), col_q in zip(QUADROS.items(), cols_q):
            linhas = []
            for f in filas:
                if f in FILAS_FORA_ALERTA or col_h(f) not in sol.columns:
                    continue
                h = sol[col_h(f)]
                h = h[h > 0] / 24
                if len(h):
                    linhas.append((f, h.median(), h.mean(), len(h)))
            tq = pd.DataFrame(linhas, columns=["Fila", "Mediana", "Média", "n"])
            with col_q, card(f"ap_q_{quadro[:1]}", quadro):
                if tq.empty:
                    st.info("Sem dados no período.")
                    continue
                top2 = set(tq.nlargest(2, "Mediana")["Fila"])
                barras_html([(f, m, dias(m), f"média {a:.0f} d · {n} cards".replace(".", ","),
                              "#E0A100" if f in top2 else AZUL)
                             for f, m, a, n in zip(tq["Fila"], tq["Mediana"], tq["Média"], tq["n"])])
                st.markdown(f"<div class='ap-fonte'>Soma das medianas: {dias(tq['Mediana'].sum())} (ilustrativa)</div>",
                            unsafe_allow_html=True)
        fonte("Status Implantação — colunas 'Horas em …', cards criados no período.")

    # ---- 7. Tempo de ciclo
    with st.container(key="slide_ciclo"):
        secao("TEMPO DE CICLO", "TTV e Lead Time da Implantação")
        kpis([dict(t="TTV mediano (todos os cards)", v=dias(ttv_km), c=AZUL_ESCURO,
                   d=(f"{num(int(base_km.sum()))} cards, {num(n_andamento)} em andamento", "")),
              dict(t="TTV mediano (só os já ativados)", v=dias(ttv.median()), c=AZUL_ESCURO,
                   d=(f"média {dias(ttv.mean())} · n={num(len(ttv))}", "")),
              dict(t="Ativados em até 30 dias", v=pct(ativados_ate(curva_ttv, 30)), c=LIMA_ESCURO),
              dict(t="Sem ativação após 90 dias", v=pct(1 - ativados_ate(curva_ttv, 90)), c=ALERTA),
              dict(t="Lead time da implantação (mediana)", v=dias(lead.median()), c=CIANO,
                   d=(f"média {dias(lead.mean())}", ""))])
        st.caption("TTV = criação do card até o fim da Integração (ativação técnica), somando o tempo em cada fila "
                   "antes da ativação (sem BackOffice, Validação de Ambiente e Termo, que vêm depois). "
                   "O TTV de todos os cards usa a curva de Kaplan-Meier: os cards ainda em andamento entram com o "
                   "tempo que já acumularam, em vez de ficarem de fora; olhar só os já ativados deixa o número "
                   "otimista. Lead time = Fila de Implantação + Dependência externa + Integração.")
        e, d = st.columns(2, gap="medium")
        with e, card("ap_km", "Curva de ativação", "% dos cards já ativados conforme os dias passam (Kaplan-Meier)"):
            if curva_ttv.empty:
                st.info("Nenhum card ativado no período.")
            else:
                x = np.concatenate([[0], curva_ttv.index.to_numpy()])
                y = np.concatenate([[0], (1 - curva_ttv.to_numpy()) * 100])
                fig = go.Figure(go.Scatter(x=x, y=y, mode="lines", line=dict(color=AZUL, width=3, shape="hv"),
                                           hovertemplate="%{y:.0f}% ativados em até %{x:.0f} dias<extra></extra>"))
                for marco in (30, 60, 90):
                    v = ativados_ate(curva_ttv, marco) * 100
                    fig.add_scatter(x=[marco], y=[v], mode="markers", marker=dict(color=AZUL_ESCURO, size=9),
                                    showlegend=False, hoverinfo="skip")
                    fig.add_annotation(x=marco, y=v, text=f"<b>{v:.0f}%</b> em {marco} dias", showarrow=False,
                                       yshift=16, font=dict(size=12, color=AZUL_ESCURO), bgcolor="rgba(255,255,255,.85)")
                if pd.notna(ttv_km):
                    fig.add_hline(y=50, line_dash="dot", line_color=TINTA_SUAVE)
                estilo(fig, 320, y_titulo="% ativados")
                fig.update_yaxes(range=[0, 100], ticksuffix="%")
                fig.update_xaxes(title=dict(text="Dias desde a criação do card"),
                                 range=[0, max(min(x.max(), 180), 100) * 1.05])
                grafico(fig, "ap_g_km")
        with d, card("ap_ttv", "Ativados em até 30 dias, por mês", "Barras: cards recebidos · linha: % ativados em "
                     "até 30 dias (só meses com 30+ dias de vida)"):
            rec_m = sol.groupby("Mes").size().reindex(meses_ap, fill_value=0)
            limite = impl["Data Criacao"].max() - pd.Timedelta(days=30)  # data mais recente da planilha
            ate30_m = []
            for m in meses_ap:
                g = base_km & (sol["Mes"] == m)
                maduro = m.end_time <= limite
                ate30_m.append(ativados_ate(kaplan_meier(dur_ttv[g], chegou_int[g]), 30) * 100
                               if maduro and g.any() else np.nan)
            fig = go.Figure()
            fig.add_bar(name="Cards recebidos", x=rot_ap, y=rec_m.values, marker_color="#D6EEF3")
            fig.add_scatter(name="% em 30 dias", x=rot_ap, y=ate30_m, yaxis="y2",
                            mode="lines+markers+text", textposition="top center", line=dict(color=AZUL_ESCURO, width=3),
                            text=[f"{v:.0f}%" if pd.notna(v) else "" for v in ate30_m])
            fig.update_layout(yaxis2=dict(overlaying="y", side="right"))
            estilo(fig, 320, legenda=True, y_titulo="Cards")
            fig.update_layout(yaxis2=dict(showgrid=False, range=[0, 110], tickvals=[0, 25, 50, 75, 100],
                                          ticksuffix="%", title=dict(text="% ativados em 30 dias")))
            grafico(fig, "ap_g_ttv")
        fonte("Status Implantação — soma das 'Horas em …' por card; cards em andamento contados até hoje.")

    # ---- 8. Onboarding
    with st.container(key="slide_onb"):
        secao("ONBOARDING", "Indicadores de Onboarding")
        impl_ok = impl[impl["DATA_IMPLANTACAO"].between(ini_ts, fim_ts) & impl["DATA_PRIMEIRO_ATENDIMENTO"].notna()]
        d1 = (impl_ok["DATA_PRIMEIRO_ATENDIMENTO"] - impl_ok["DATA_IMPLANTACAO"]).dt.days.clip(lower=0)
        resp_ret = impl_per[impl_per["Houve retrabalho"].isin(["Sim", "Não"])]
        notas = impl_per.loc[impl_per["Pesquisa recebida"] == "Sim", "Nota geral"].dropna()
        ader_base = impl[impl["Status"].isin(QUADROS["4. Onboarding"] + ["Implantação Finalizada"])
                         & (impl.get("QTD_PASSAGENS_CHASSI", 0) > 0)]
        ader_total = razao(ader_base["QTD_CHECKLIST_RECEPCAO"].sum(), ader_base["QTD_PASSAGENS_CHASSI"].sum())

        def indicador(ok: bool, titulo: str, sub: str, valor: str, nota: str) -> str:
            return (f"<div class='ap-ind {'ok' if ok else ''}'><div class='h'>{'✓' if ok else '!'} {html.escape(titulo)}</div>"
                    f"<div class='s'>{html.escape(sub)}</div><div class='v'>{html.escape(valor)}</div>"
                    f"<div class='n'>{html.escape(nota)}</div></div>")
        cards_onb = [
            indicador(len(d1) > 0, "Primeiro uso do app", "Data da implantação → primeiro atendimento registrado",
                      f"{pct((d1 <= 7).mean())} usam em até 7 dias" if len(d1) else "Sem dados no período",
                      f"n={num(len(d1))} implantações · mediana de {dias(d1.median(), 0)} · "
                      f"{pct((d1 <= 30).mean())} em até 30 dias" if len(d1) else ""),
            indicador(len(resp_ret) > 0, "Retrabalho pós-implantação", "Cards com retrabalho ÷ cards avaliados",
                      pct((resp_ret['Houve retrabalho'] == 'Sim').mean()) if len(resp_ret) else "Campo ainda não preenchido no Jira",
                      f"n={num(len(resp_ret))} cards com o campo preenchido" if len(resp_ret) else ""),
            indicador(len(notas) > 0, "Satisfação da implantação", "Nota geral da pesquisa pós-implantação (Jira)",
                      f"{notas.mean():.1f}".replace(".", ",") if len(notas) else "Pesquisa ainda não preenchida no Jira",
                      f"n={num(len(notas))} respostas" if len(notas) else ""),
            indicador(len(ader_base) > 0, "Adoção pós go-live", "Checklists de recepção ÷ passagens no DMS (mês corrente)",
                      pct(ader_total) if len(ader_base) else "Sem dados de passagens",
                      f"{num(len(ader_base))} revendas em onboarding ou finalizadas com passagens no mês"
                      if len(ader_base) else ""),
        ]
        e, d = st.columns(2, gap="medium")
        e.markdown(cards_onb[0] + "<div style='height:14px'></div>" + cards_onb[2], unsafe_allow_html=True)
        d.markdown(cards_onb[1] + "<div style='height:14px'></div>" + cards_onb[3], unsafe_allow_html=True)
        fonte("Status Implantação (Jira HDI) e banco Mobato (datas de implantação e atendimento, checklists e passagens).")

    # ---- 9. Suporte
    with st.container(key="slide_suporte"):
        secao("SUPORTE", "Indicadores de Suporte de Implantação")
        kpis([dict(t="Chamados abertos", v=num(len(sup_per))),
              dict(t="Resolvidos", v=num(len(sup_res)), c=LIMA_ESCURO),
              dict(t="1ª resposta (mediana)", v=horas(sup_per["Tempo_1a_Resposta_h"].median()), c=CIANO,
                   d=(f"média {horas(sup_per['Tempo_1a_Resposta_h'].mean())}", "")),
              dict(t="Resolução (mediana)", v=horas(sup_res["Tempo_Resolucao_h"].median()), c=AZUL_ESCURO,
                   d=(f"média {horas(sup_res['Tempo_Resolucao_h'].mean())}", "")),
              dict(t="Taxa de resolução", v=pct(taxa_res), c=LIMA)])
        e, d = st.columns([3, 2], gap="medium")
        with e, card("ap_sup", "Recebidos x resolvidos por mês"):
            r_m = sup_per["Data Criacao"].dt.to_period("M").value_counts().reindex(meses_ap, fill_value=0)
            z_m = sup_res["Data Resolucao"].dt.to_period("M").value_counts().reindex(meses_ap, fill_value=0)
            fig = go.Figure()
            fig.add_scatter(name="Recebidos", x=rot_ap, y=r_m.values, mode="lines+markers+text", text=r_m.values,
                            textposition="top center", line=dict(color=AZUL_ESCURO, width=3))
            fig.add_scatter(name="Resolvidos", x=rot_ap, y=z_m.values, mode="lines+markers+text", text=z_m.values,
                            textposition="bottom center", line=dict(color="#E0A100", width=3))
            grafico(estilo(fig, 250, legenda=True, y_titulo="Chamados"), "ap_g_sup")
        with d, card("ap_mot", "Principais motivos (top 6)"):
            mot = sup_per["Motivo"].value_counts().head(6)
            barras_html([(m if len(m) <= 40 else m[:38] + "…", v, num(v), pct(v / len(sup_per)), AZUL)
                         for m, v in mot.items()])
        with card("ap_status", "Status dos chamados no período"):
            stt = sup_per["Status"].value_counts()
            cor_st = {"Resolvido": LIMA_ESCURO, "Fechado Sem Resposta": "#9DB4BF", "Transferido para o Suporte": "#E0A100"}
            barras_html([(nome_s, v, num(v), pct(v / stt.sum()), cor_st.get(nome_s, AZUL)) for nome_s, v in stt.items()])
        fonte("Suporte de implantação (aba SUPORTE), chamados criados no período. SLA registrado a partir de mai/2026.")

    # ---- 10. Análise executiva
    with st.container(key="slide_analise"):
        secao("ANÁLISE EXECUTIVA", "Evoluções, Riscos e Plano de Ação")
        a1, a2, a3 = st.columns(3, gap="medium")
        with a1:
            caixa("pos", "EVOLUÇÕES", t_pos)
        with a2:
            caixa("neg", "RISCOS", t_neg)
        with a3:
            caixa("plano", "PLANO DE AÇÃO RECOMENDADO", t_plano)
