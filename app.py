# app.py — Streamlit Cloud 版（使用 st.secrets）
import pandas as pd
import streamlit as st
import gspread
from datetime import datetime
from google.oauth2.service_account import Credentials
from gspread.exceptions import WorksheetNotFound

# ===== 基本設定（可改）=====
# 主要階段（項目數即取決於此）
STAGE_ORDER = ["第 1 階段", "第 2 階段", "第 3 階段", "第 4 階段"]

# 三個款項支付節點（會在底部顯示；若不存在自動補齊）
PAYMENT_BASE = [
    ("0",   "款項支付（前置款）"),
    ("2.5", "款項支付（中期款）"),
    ("5",   "款項支付（尾款）"),
]

DEFAULT_HEADERS = ["階段","里程碑","負責人","狀態","風險/阻塞","備註","最後更新時間","最後更新者"]

st.set_page_config(page_title="專案進度儀表板（唯讀）", layout="wide")
st.title("📊 專案進度儀表板（唯讀）")

# ===== 從 secrets 讀取設定 =====
# 在 Streamlit Cloud 後台「Secrets」設定：
# SPREADSHEET_ID = "你的SheetID"
# [gcp_service_account]
# ...（整份 service account JSON）
try:
    SPREADSHEET_ID = st.secrets["SPREADSHEET_ID"]
    SA_INFO = st.secrets["gcp_service_account"]
except Exception:
    st.error("找不到 secrets。請在 Streamlit Cloud 後台填入 SPREADSHEET_ID 與 gcp_service_account。")
    st.stop()

def get_client():
    scopes = ["https://www.googleapis.com/auth/spreadsheets",
              "https://www.googleapis.com/auth/drive"]
    creds = Credentials.from_service_account_info(SA_INFO, scopes=scopes)
    return gspread.authorize(creds)

def open_or_prepare_ws(gc, sheet_id: str, ws_name: str):
    """開啟工作表；不存在則建立並寫入預設表頭。
       若既沒有「階段」也沒有「週次」，則覆蓋表頭為預設。"""
    sh = gc.open_by_key(sheet_id)
    try:
        ws = sh.worksheet(ws_name)
    except WorksheetNotFound:
        ws = sh.add_worksheet(title=ws_name, rows="200", cols="20")
        ws.update("A1", [DEFAULT_HEADERS])
        return ws, DEFAULT_HEADERS
    headers = ws.row_values(1)
    if not headers or (("階段" not in headers) and ("週次" not in headers)):
        ws.clear()
        ws.update("A1", [DEFAULT_HEADERS])
        headers = DEFAULT_HEADERS
    return ws, headers

def read_df(gc, sheet_id: str, ws_name: str):
    ws, headers = open_or_prepare_ws(gc, sheet_id, ws_name)
    rows = ws.get_all_records()
    df = pd.DataFrame(rows)

    # 欄位保底 + 相容（週次→階段）
    if "階段" not in df.columns and "週次" in df.columns:
        df["階段"] = df["週次"].astype(str).str.replace("週", "階段", regex=False)
    if "階段" not in df.columns:
        df["階段"] = ""
    for col in ["里程碑","負責人","狀態","風險/阻塞","備註","最後更新時間","最後更新者"]:
        if col not in df.columns:
            df[col] = ""

    # 清理型別
    df["階段"]   = df["階段"].astype(str).str.strip()
    df["里程碑"] = df["里程碑"].astype(str).str.strip()
    df["狀態"]   = df["狀態"].astype(str).str.strip()
    return ws, headers, df

def convert_stage_label(num_str: str, use_stage: bool) -> str:
    return f"第 {num_str} {'階段' if use_stage else '週'}"

def ensure_payment_nodes(ws, headers, df) -> int:
    """確保三個款項支付節點存在；缺的就補上（狀態=未開始）。回傳新增筆數。"""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    header_set = set(headers)
    stage_col = "階段" if "階段" in header_set else ("週次" if "週次" in header_set else None)
    if stage_col is None:
        ws.clear()
        ws.update("A1", [DEFAULT_HEADERS])
        stage_col = "階段"
        headers = DEFAULT_HEADERS

    use_stage_style = (stage_col == "階段")
    existing = set(df["階段"].dropna().astype(str)) | set(df["里程碑"].dropna().astype(str))

    to_append = []
    for num, label in PAYMENT_BASE:
        stage_label = convert_stage_label(num, use_stage_style)
        if (stage_label not in existing) and (label not in existing):
            row_map = {
                stage_col: stage_label,
                "里程碑": label,
                "負責人": "",
                "狀態": "未開始",
                "風險/阻塞": "",
                "備註": "",
                "最後更新時間": now_str,
                "最後更新者": "系統建立",
            }
            to_append.append([row_map.get(h, "") for h in headers])

    if to_append:
        ws.append_rows(to_append, value_input_option="USER_ENTERED")
    return len(to_append)

def stage_completion_ratio(df: pd.DataFrame, stage_label: str) -> float:
    sub = df[df["階段"] == stage_label]
    return (sub["狀態"] == "已完成").sum() / len(sub) if len(sub) else 0.0

def payment_is_paid(df: pd.DataFrame, stage_label: str, label_text: str) -> bool:
    node_rows = df[(df["階段"] == stage_label) | (df["里程碑"].str.contains(label_text, na=False))]
    return (len(node_rows) > 0) and ((node_rows["狀態"] == "已完成").any())

gc = get_client()

# 側邊欄
st.sidebar.header("資料來源")
st.sidebar.code(f"Sheet ID:\n{SPREADSHEET_ID}", language="text")
WS_NAME = st.sidebar.text_input("工作表分頁名稱", value="Milestones")
if st.sidebar.button("重新整理 🔄"):
    st.rerun()

# 讀取 + 自動補齊付款節點
ws, headers, df = read_df(gc, SPREADSHEET_ID, WS_NAME)
added = ensure_payment_nodes(ws, headers, df)
if added:
    st.info(f"已自動建立 {added} 筆『款項支付』節點。請到 Google Sheet 調整其狀態。")
    ws, headers, df = read_df(gc, SPREADSHEET_ID, WS_NAME)

# ===== KPI（以主要階段為單位；排除款項支付）=====
payment_stage_labels = [f"第 {num} 階段" for num, _ in PAYMENT_BASE]
main_df = df[
    ~(
        df["階段"].isin(payment_stage_labels) |
        df["里程碑"].str.contains("款項支付", na=False)
     )
]

# 計算各階段完成率 + 是否有阻塞/進行中
stage_stats = {}
has_blocked, has_doing = {}, {}
for s in STAGE_ORDER:
    sub = main_df[main_df["階段"] == s]
    if len(sub) == 0:
        stage_stats[s] = 0.0
        has_blocked[s] = False
        has_doing[s] = False
    else:
        stage_stats[s] = (sub["狀態"] == "已完成").sum() / len(sub)
        has_blocked[s] = (sub["狀態"] == "阻塞").any()
        has_doing[s] = (sub["狀態"] == "進行中").any()

total_stages   = len(STAGE_ORDER)             # ← KPI「項目數」
done_stages    = sum(1 for s in STAGE_ORDER if stage_stats[s] == 1.0)
blocked_stages = sum(1 for s in STAGE_ORDER if stage_stats[s] < 1.0 and has_blocked[s])
doing_stages   = sum(1 for s in STAGE_ORDER if 0.0 < stage_stats[s] < 1.0 and not has_blocked[s])
overall_pct    = (sum(stage_stats.values()) / total_stages) if total_stages else 0.0

k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("項目數", total_stages)
k2.metric("已完成", done_stages)
k3.metric("進行中", doing_stages)
k4.metric("阻塞", blocked_stages)
k5.progress(overall_pct, text=f"整體完成度 {overall_pct:.0%}")

# 各階段進度條
st.subheader("📅 各階段完成度")
cols = st.columns(len(STAGE_ORDER))
for col, s in zip(cols, STAGE_ORDER):
    with col:
        st.write(s)
        st.progress(float(stage_stats.get(s, 0.0)))

# 明細（唯讀；不含款項支付）
st.subheader("📋 全部明細（不含款項支付）")
st.dataframe(
    main_df[["階段","里程碑","負責人","狀態","風險/阻塞","備註","最後更新時間","最後更新者"]],
    use_container_width=True,
)

# 款項支付進度（底部）
st.subheader("💰 款項支付進度")
use_stage_style = ("階段" in headers) or ("週次" not in headers)
for num, label in PAYMENT_BASE:
    stage_label = f"第 {num} {'階段' if use_stage_style else '週'}"
    paid = payment_is_paid(df, stage_label, label)
    st.markdown(f"**{label}**")
    st.progress(1.0 if paid else 0.0, text=("已支付" if paid else "未支付"))

st.caption("說明：付款節點若不存在會自動補齊到 Google Sheet；之後請在 Sheet 更新其『狀態』（已完成/未開始/進行中/阻塞）。")
