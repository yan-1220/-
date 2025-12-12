# -*- coding: utf-8 -*-
"""
Created on Thu Dec 11 23:20:44 2025

@author: liang
"""

import streamlit as st
import pandas as pd
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import io
import sqlite3
import json
from datetime import datetime, timedelta, time

# --- 1. 頁面設定 ---
st.set_page_config(
    page_title="AI 智慧自行車配速器 Pro (完整版)",
    page_icon="🚴",
    layout="wide",
    initial_sidebar_state="expanded"
)

# --- 2. 資料庫管理類別 (SQLite) ---
class DatabaseManager:
    def __init__(self, db_name='ride_plans.db'):
        self.db_name = db_name
        self.init_db()

    def get_connection(self):
        return sqlite3.connect(self.db_name, check_same_thread=False)

    def init_db(self):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''CREATE TABLE IF NOT EXISTS presets 
                              (id INTEGER PRIMARY KEY AUTOINCREMENT, 
                               name TEXT NOT NULL UNIQUE, 
                               updated_at TEXT NOT NULL, 
                               params_json TEXT NOT NULL)''')
            conn.commit()

    def save_preset(self, name, params):
        updated_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        params_copy = params.copy()
        # 處理無法序列化的時間物件
        if 'start_time' in params_copy and isinstance(params_copy['start_time'], time):
            params_copy['start_time'] = params_copy['start_time'].strftime("%H:%M")
            
        params_json = json.dumps(params_copy, ensure_ascii=False)
        
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('''INSERT OR REPLACE INTO presets (name, updated_at, params_json) 
                              VALUES (?, ?, ?)''', (name, updated_at, params_json))
            conn.commit()

    def get_all_presets(self):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT id, name, updated_at FROM presets ORDER BY updated_at DESC')
            return cursor.fetchall()

    def load_preset(self, preset_id):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT params_json FROM presets WHERE id = ?', (preset_id,))
            row = cursor.fetchone()
            if row:
                return json.loads(row[0])
        return None

    def delete_preset(self, preset_id):
        with self.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('DELETE FROM presets WHERE id = ?', (preset_id,))
            conn.commit()

# --- 3. 核心演算法類別 ---
class CyclingPhysics:
    """處理自行車物理、風阻與生理疲勞的計算核心"""
    
    @staticmethod
    def estimate_speed_from_power(power, weight_rider, weight_bike, grade_percent, wind_speed_kmh=0, is_tailwind=True, cda=0.32, rho=1.226, crr=0.004):
        total_mass = weight_rider + weight_bike
        g = 9.81
        slope = grade_percent / 100.0
        
        v_wind = wind_speed_kmh / 3.6
        if is_tailwind:
            v_wind = v_wind 
        else:
            v_wind = -v_wind

        def power_func(v_g):
            v_rel = v_g - v_wind 
            # 若順風速度 > 騎乘速度，阻力變推力
            f_aero = 0.5 * rho * cda * (v_rel**2) * np.sign(v_rel)
            f_roll = crr * total_mass * g
            f_grav = total_mass * g * slope
            return ((f_aero + f_roll + f_grav) * v_g) - power
            
        low, high = 0.1, 50.0 
        for _ in range(25): 
            mid = (low + high) / 2
            p_val = power_func(mid)
            if p_val > 0:
                high = mid
            else:
                low = mid
        return mid * 3.6

    @staticmethod
    def suggest_rest_strategy(total_dist_km, avg_speed):
        segment_len = 40 
        num_checks = int(total_dist_km // segment_len)
        rest_plan = []
        safe_speed = avg_speed if avg_speed > 5 else 20.0
        for i in range(1, num_checks + 1):
            dist = i * segment_len
            time_elapsed = dist / safe_speed
            is_major_break = (time_elapsed % 4) < (segment_len / safe_speed) and time_elapsed > 3
            duration = 30 if is_major_break else 10
            rest_plan.append({"距離": dist, "時間(min)": duration})
        return rest_plan

# --- 4. Session State 初始化 (關鍵修復) ---
def init_session_state():
    """確保所有關鍵變數在存取前都已初始化，且型別正確"""
    
    # 定義選項常數
    pacing_default = "標準 (Linear, 平穩輸出)"
    wind_default = "順風 (助推)"

    defaults = {
        "weight_rider": 90.0,
        "weight_bike": 10.0,
        "ftp": 200,
        "calc_mode": "指定目標瓦數 (推算完賽時間)",
        "target_watts": 130.0,
        "target_hours": 20.0,
        "total_dist": 520.0,
        "total_elevation": 1500,
        "wind_enable": True,
        "wind_speed": 20.0,
        "wind_dir_idx": wind_default, # 存字串
        "traffic_stops_100km": 12,
        "traffic_wait_sec": 45,
        "pacing_mode_idx": pacing_default, # 存字串
        "start_time": datetime.strptime("00:00", "%H:%M").time(),
        "db": None 
    }
    
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value

# --- 5. UI 側邊欄函數 ---
def sidebar_inputs():
    db = st.session_state.db
    
    with st.sidebar:
        st.header("🚴 騎士與器材設定")
        
        # --- 設定檔管理 ---
        with st.expander("📂 參數設定檔管理 (Presets)", expanded=False):
            presets = db.get_all_presets()
            preset_options = {f"{p[1]} ({p[2]})": p[0] for p in presets}
            
            selected_preset_label = st.selectbox("選擇設定檔", options=list(preset_options.keys()) if preset_options else [])
            col_load, col_del = st.columns([1, 1])
            
            if col_load.button("讀取設定", use_container_width=True):
                if selected_preset_label:
                    preset_id = preset_options[selected_preset_label]
                    params = db.load_preset(preset_id)
                    if params:
                        for k, v in params.items():
                            if k == 'start_time':
                                try:
                                    st.session_state[k] = datetime.strptime(v, "%H:%M").time()
                                except: pass
                            else:
                                st.session_state[k] = v
                        st.success(f"已載入: {selected_preset_label.split('(')[0]}")
                        st.rerun()

            if col_del.button("刪除", type="secondary", use_container_width=True):
                if selected_preset_label:
                    preset_id = preset_options[selected_preset_label]
                    db.delete_preset(preset_id)
                    st.rerun()

            st.divider()
            save_name = st.text_input("另存新設定檔名稱", placeholder="例如: 520k雙塔_順風")
            if st.button("💾 儲存當前設定"):
                if save_name:
                    # 收集當前狀態
                    current_params = {k: st.session_state[k] for k in [
                        "weight_rider", "weight_bike", "ftp", "calc_mode", 
                        "target_watts", "target_hours", "total_dist", "total_elevation",
                        "wind_enable", "wind_speed", "wind_dir_idx", 
                        "traffic_stops_100km", "traffic_wait_sec", "pacing_mode_idx", "start_time"
                    ]}
                    db.save_preset(save_name, current_params)
                    st.success("儲存成功！")
                    st.rerun()
                else:
                    st.error("請輸入名稱")

        # --- 參數輸入區 ---
        with st.expander("基本參數", expanded=True):
            col1, col2 = st.columns(2)
            st.number_input("體重 (kg)", min_value=40.0, max_value=150.0, step=0.5, key="weight_rider")
            st.number_input("車重 (kg)", min_value=5.0, max_value=30.0, step=0.1, key="weight_bike")
            st.number_input("騎士 FTP (W)", min_value=50, max_value=600, key="ftp")
        
        st.header("🎯 計算目標設定")
        st.radio("請選擇計算基準：", ["指定目標瓦數 (推算完賽時間)", "指定完賽時間 (推算所需瓦數)"], key="calc_mode")

        if "指定目標瓦數" in st.session_state.calc_mode:
            st.number_input("目標平均瓦數 (NP)", min_value=50.0, max_value=600.0, key="target_watts")
            current_if = st.session_state.target_watts / st.session_state.ftp if st.session_state.ftp > 0 else 0
            if current_if > 0.8:
                st.warning(f"⚠️ 強度係數 (IF) {current_if:.2f} 過高！")
            else:
                st.caption(f"預估強度係數 (IF): {current_if:.2f}")
        else:
            st.number_input("目標完賽時間 (小時)", min_value=5.0, max_value=100.0, step=0.5, key="target_hours")

        st.header("🗺️ 路線與環境")
        st.number_input("總距離 (km)", min_value=10.0, max_value=2000.0, key="total_dist")
        st.number_input("總爬升 (m)", min_value=0, max_value=10000, key="total_elevation")
        
        st.subheader("🌬️ 東北季風模擬")
        st.checkbox("開啟風阻計算", key="wind_enable")
        
        if st.session_state.wind_enable:
            col_w1, col_w2 = st.columns(2)
            col_w1.number_input("基準平均風速 (km/h)", min_value=0.0, max_value=60.0, key="wind_speed")
            wind_opts = ["順風 (助推)", "逆風 (阻力)"]
            col_w2.selectbox("風向", wind_opts, key="wind_dir_idx")
            
            is_tailwind = "順風" in st.session_state.wind_dir_idx
            if is_tailwind:
                st.info("💡 已啟用「北強南弱」模型：北部強風(120%) -> 中部基準(100%) -> 南部減弱(50%)。")
        else:
            is_tailwind = True

        with st.expander("🚦 交通與延遲", expanded=False):
            st.number_input("每100km紅綠燈次數", min_value=0, max_value=100, key="traffic_stops_100km")
            st.number_input("每次停等平均秒數", min_value=0, max_value=180, key="traffic_wait_sec")
        
        st.header("📈 配速策略")
        pacing_opts = ["保守 (Negative Split, 前慢後快)", "標準 (Linear, 平穩輸出)", "積極 (Positive Split, 前快後慢)"]
        st.selectbox("配速策略", pacing_opts, key="pacing_mode_idx")
        
        st.time_input("出發時間", key="start_time")
        
        # 回傳整合字典
        return {
            "calc_mode": st.session_state.calc_mode,
            "weight_rider": st.session_state.weight_rider,
            "weight_bike": st.session_state.weight_bike,
            "ftp": st.session_state.ftp,
            "target_watts": st.session_state.target_watts,
            "target_hours": st.session_state.target_hours,
            "total_dist": st.session_state.total_dist,
            "total_elevation": st.session_state.total_elevation,
            "wind_speed": st.session_state.wind_speed if st.session_state.wind_enable else 0,
            "is_tailwind": is_tailwind,
            "traffic_stops_100km": st.session_state.traffic_stops_100km,
            "traffic_wait_sec": st.session_state.traffic_wait_sec,
            "pacing_mode": st.session_state.pacing_mode_idx,
            "start_time": st.session_state.start_time
        }

# --- 6. 核心計算邏輯 ---
def generate_smart_plan(inputs, override_watts=None):
    base_watts = override_watts if override_watts is not None else inputs['target_watts']
    ftp = inputs['ftp']
    avg_grade = (inputs['total_elevation'] / (inputs['total_dist'] * 1000)) * 100
    effective_grade = avg_grade * 0.6 
    
    # 估算基礎速度 (用於休息規劃)
    base_speed = CyclingPhysics.estimate_speed_from_power(
        base_watts, inputs['weight_rider'], inputs['weight_bike'], effective_grade,
        wind_speed_kmh=inputs['wind_speed'], is_tailwind=inputs['is_tailwind']
    )
    
    num_segments = max(10, int(inputs['total_dist'] / 20))
    segment_dist = inputs['total_dist'] / num_segments
    
    plan_data = []
    current_time_hr = 0
    
    rest_suggestions = CyclingPhysics.suggest_rest_strategy(inputs['total_dist'], base_speed)
    rest_dict = {r['距離']: r['時間(min)'] for r in rest_suggestions}
    
    # 配速策略係數
    if "保守" in inputs['pacing_mode']:
        power_factors = np.linspace(0.9, 1.05, num_segments)
    elif "積極" in inputs['pacing_mode']:
        power_factors = np.linspace(1.1, 0.8, num_segments)
    else:
        power_factors = np.linspace(1.0, 0.95, num_segments)
        
    for i in range(num_segments):
        cum_dist = (i + 1) * segment_dist
        
        # 疲勞衰退
        long_dist_fatigue = 1.0
        if cum_dist > 200: long_dist_fatigue -= 0.05
        if cum_dist > 360: long_dist_fatigue -= 0.10
        
        segment_power = base_watts * power_factors[i] * long_dist_fatigue
        
        # 北強南弱風速模型
        current_wind = inputs['wind_speed']
        if inputs['wind_speed'] > 0 and inputs['is_tailwind']:
            progress = cum_dist / inputs['total_dist']
            if progress < 0.4: current_wind *= 1.2 
            elif progress < 0.7: current_wind *= 1.0
            else: current_wind *= 0.5 
            
        seg_speed = CyclingPhysics.estimate_speed_from_power(
            segment_power, inputs['weight_rider'], inputs['weight_bike'], effective_grade,
            wind_speed_kmh=current_wind, is_tailwind=inputs['is_tailwind']
        )
        ride_time = segment_dist / seg_speed if seg_speed > 0 else 999
        
        # 休息計算 (終點不休)
        rest_time = 0
        seg_start_km = i * segment_dist
        seg_end_km = (i + 1) * segment_dist
        if i == num_segments - 1:
            rest_time = 0
        else:
            for r_dist, r_time in rest_dict.items():
                if seg_start_km < r_dist <= seg_end_km:
                    rest_time += r_time

        # 交通延遲
        traffic_count = (segment_dist / 100.0) * inputs['traffic_stops_100km']
        traffic_delay_min = traffic_count * (inputs['traffic_wait_sec'] / 60.0)
        
        total_segment_time = ride_time + (rest_time / 60.0) + (traffic_delay_min / 60.0)
        current_time_hr += total_segment_time
        
        # 指標
        kj_work = segment_power * ride_time * 3.6
        kcal_burn = kj_work * 1.0
        seg_if = segment_power / ftp if ftp > 0 else 0
        seg_tss = (ride_time * 3600 * segment_power * seg_if) / (ftp * 3600) * 100 if ftp > 0 else 0
        
        plan_data.append({
            "段數": i + 1,
            "累積距離(km)": cum_dist,
            "預估瓦數(W)": int(segment_power),
            "強度係數(IF)": round(seg_if, 2),
            "TSS": int(seg_tss),
            "預估速度(km/h)": seg_speed,
            "分段騎乘(hr)": ride_time,
            "休息時間(min)": rest_time,
            "紅綠燈(min)": round(traffic_delay_min, 1),
            "累積時間(hr)": current_time_hr,
            "消耗熱量(kCal)": int(kcal_burn),
            "當下風速(km/h)": round(current_wind, 1) 
        })
    return pd.DataFrame(plan_data)

def solve_watts_for_time(inputs, target_hours):
    low_w = 10.0
    high_w = 600.0
    best_df = pd.DataFrame()
    found_w = 0
    for _ in range(15):
        mid_w = (low_w + high_w) / 2
        df = generate_smart_plan(inputs, override_watts=mid_w)
        total_time = df['累積時間(hr)'].iloc[-1]
        if total_time > target_hours: low_w = mid_w
        else: high_w = mid_w
        best_df = df
        found_w = mid_w
    return found_w, best_df

# --- 7. 主程式 ---
def main():
    init_session_state()
    if st.session_state.db is None:
        st.session_state.db = DatabaseManager()

    st.title("🚴 AI 智慧自行車配速器 Pro")
    st.caption("v7.2 Build | 完整版")
    
    inputs = sidebar_inputs()
    
    if st.sidebar.button("🚀 開始計算", type="primary"):
        with st.spinner("運算中..."):
            if "指定完賽時間" in inputs['calc_mode']:
                req_watts, df = solve_watts_for_time(inputs, inputs['target_hours'])
                st.session_state.plan_df = df
                st.session_state.calculated_watts = req_watts
                st.session_state.mode_result = "time_target"
            else:
                df = generate_smart_plan(inputs)
                st.session_state.plan_df = df
                st.session_state.mode_result = "watts_target"

    if 'plan_df' not in st.session_state:
        st.session_state.plan_df = generate_smart_plan(inputs)
        st.session_state.mode_result = "watts_target"

    df = st.session_state.plan_df
    
    # --- 指標儀表板 ---
    st.divider()
    
    total_time_hr = df['累積時間(hr)'].iloc[-1]
    total_rest_min = df['休息時間(min)'].sum()
    total_traffic_min = df['紅綠燈(min)'].sum()
    ride_time_hr = total_time_hr - (total_rest_min / 60.0) - (total_traffic_min / 60.0)
    
    avg_speed_moving = inputs['total_dist'] / ride_time_hr if ride_time_hr > 0 else 0
    avg_speed_total = inputs['total_dist'] / total_time_hr if total_time_hr > 0 else 0
    total_kcal = df['消耗熱量(kCal)'].sum()
    total_tss = df['TSS'].sum()
    
    weighted_watts_sum = sum((df['預估瓦數(W)'] ** 4) * df['分段騎乘(hr)'])
    overall_np = (weighted_watts_sum / ride_time_hr) ** 0.25 if ride_time_hr > 0 else 0
    overall_if = overall_np / inputs['ftp'] if inputs['ftp'] > 0 else 0
    
    start_dt = datetime.combine(datetime.today(), inputs['start_time'])
    finish_dt = start_dt + timedelta(hours=total_time_hr)

    if st.session_state.get("mode_result") == "time_target":
        calc_w = st.session_state.get("calculated_watts", 0)
        st.success(f"🎯 目標 **{inputs['target_hours']} 小時** 完賽：需維持均瓦 **{int(calc_w)} W**")
    
    if total_time_hr > 12 and overall_if > 0.75:
        st.error(f"⚠️ 強度過高 (IF {overall_if:.2f})！建議降低瓦數。")
    
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("完賽時間", finish_dt.strftime("%H:%M"), f"總時 {int(total_time_hr)}h{int((total_time_hr%1)*60)}m")
    c2.metric("總均速 (含休)", f"{avg_speed_total:.1f} km/h", f"移動均速 {avg_speed_moving:.1f} km/h")
    val_watts = int(st.session_state.calculated_watts) if st.session_state.get("mode_result") == "time_target" else inputs['target_watts']
    c3.metric("生理強度 (IF/TSS)", f"{overall_if:.2f} / {int(total_tss)}", f"目標 {val_watts} W")
    c4.metric("靜止時間", f"{int(total_rest_min + total_traffic_min)} min", f"休{int(total_rest_min)} + 燈{int(total_traffic_min)}")
    c5.metric("消耗熱量", f"{int(total_kcal)} kCal", f"約 {int(total_kcal/4)}g 碳水")

    # --- 圖表與詳細表格 ---
    tab_chart, tab_data = st.tabs(["📊 視覺化分析", "📝 詳細數據表"])
    with tab_chart:
        fig = make_subplots(specs=[[{"secondary_y": True}]])
        fig.add_trace(go.Scatter(x=df['累積距離(km)'], y=df['預估速度(km/h)'], name="速度", line=dict(color='#00CC96', width=3)), secondary_y=False)
        if inputs['wind_speed'] > 0:
             fig.add_trace(go.Scatter(x=df['累積距離(km)'], y=df['當下風速(km/h)'], name="模擬風速", line=dict(color='#A0A0A0', width=1, dash='dot')), secondary_y=False)
        fig.add_trace(go.Scatter(x=df['累積距離(km)'], y=df['強度係數(IF)'], name="IF", line=dict(color='#FFA15A', width=2, dash='dot')), secondary_y=True)
        rest_points = df[df['休息時間(min)'] > 0]
        fig.add_trace(go.Scatter(x=rest_points['累積距離(km)'], y=rest_points['預估速度(km/h)'], mode='markers', name="休息點", marker=dict(symbol='circle', size=10, color='#EF553B'), text=rest_points['休息時間(min)']), secondary_y=False)
        fig.update_layout(title="速度、風速與強度分析", hovermode="x unified", height=450)
        fig.update_yaxes(title_text="速度 (km/h)", secondary_y=False)
        fig.update_yaxes(title_text="IF", secondary_y=True, range=[0, 1.2])
        st.plotly_chart(fig, use_container_width=True)

    with tab_data:
        edited_df = st.data_editor(
            df, num_rows="dynamic", use_container_width=True,
            column_config={
                "段數": st.column_config.NumberColumn(disabled=True),
                "預估速度(km/h)": st.column_config.NumberColumn(format="%.1f"),
                "預估瓦數(W)": st.column_config.NumberColumn(format="%d"),
                "強度係數(IF)": st.column_config.NumberColumn(format="%.2f", disabled=True),
                "TSS": st.column_config.NumberColumn(format="%d", disabled=True),
                "分段騎乘(hr)": st.column_config.NumberColumn(format="%.2f", disabled=True),
                "紅綠燈(min)": st.column_config.NumberColumn(format="%.1f"),
                "當下風速(km/h)": st.column_config.NumberColumn(format="%.1f", disabled=True),
                "累積距離(km)": st.column_config.NumberColumn(format="%.1f", disabled=True),
                "累積時間(hr)": st.column_config.NumberColumn(format="%.2f", disabled=True),
            }, height=500
        )
        if not edited_df.equals(df):
            cols_to_fix = ['預估速度(km/h)', '休息時間(min)', '紅綠燈(min)', '預估瓦數(W)']
            for col in cols_to_fix:
                if col in edited_df.columns: edited_df[col] = pd.to_numeric(edited_df[col], errors='coerce').fillna(0)
            new_cum_time = 0
            for idx, row in edited_df.iterrows():
                if idx > 0: dist_seg = row['累積距離(km)'] - edited_df.loc[idx-1, '累積距離(km)']
                else: dist_seg = row['累積距離(km)']
                seg_speed = row['預估速度(km/h)']
                seg_ride_time = dist_seg / seg_speed if seg_speed > 0 else 0
                edited_df.at[idx, '分段騎乘(hr)'] = seg_ride_time
                rest_min = row.get('休息時間(min)', 0)
                traffic_min = row.get('紅綠燈(min)', 0)
                new_cum_time += seg_ride_time + (rest_min / 60.0) + (traffic_min / 60.0)
                edited_df.at[idx, '累積時間(hr)'] = new_cum_time
                seg_pwr = row.get('預估瓦數(W)', 0)
                seg_if = seg_pwr / inputs['ftp'] if inputs['ftp'] > 0 else 0
                seg_tss = (seg_ride_time * 3600 * seg_pwr * seg_if) / (inputs['ftp'] * 3600) * 100 if inputs['ftp'] > 0 else 0
                edited_df.at[idx, '強度係數(IF)'] = seg_if
                edited_df.at[idx, 'TSS'] = seg_tss
            st.session_state.plan_df = edited_df
            st.rerun()

    st.divider()
    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine='openpyxl') as writer:
        df.to_excel(writer, sheet_name='Pro_Plan', index=False)
    st.download_button("📥 下載 Excel 計畫表", buffer.getvalue(), f"BikePlan_{datetime.now().strftime('%Y%m%d')}.xlsx")

if __name__ == "__main__":
    main()