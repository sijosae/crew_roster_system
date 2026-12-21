import re
from datetime import date
import streamlit as st
import pandas as pd
import utils


def _group_sort_key(grp_name):
    s = str(grp_name).strip() if grp_name is not None else ""
    if not s or s == "미배정":
        return (2, 9999, s)
    m = re.match(r"^(\d+)", s)
    if m:
        return (0, int(m.group(1)), s)
    return (1, 9999, s)


def _is_resigned(raw_val, today_date):
    if pd.isna(raw_val):
        return False
    s = str(raw_val).strip()
    if not s or s.lower() in ("nan", "none", "nat", "-"):
        return False
    parsed = pd.to_datetime(s, errors="coerce")
    if pd.notna(parsed):
        if parsed.year < 1990 or parsed.year > 2100:
            return False
        return parsed.date() <= today_date
    return any(k in s for k in ("퇴사", "퇴직"))


def _parse_hire_date(raw_val):
    if pd.isna(raw_val):
        return None
    s = str(raw_val).strip()
    if not s or s.lower() in ("nan", "none", "nat"):
        return None
    try:
        dt = pd.to_datetime(s, errors="coerce")
        if pd.isna(dt):
            return None
        return dt.date()
    except Exception:
        return None


def _one_year_later(d):
    try:
        return d.replace(year=d.year + 1)
    except ValueError:
        return d.replace(year=d.year + 1, month=2, day=28)


def _build_group_history_dict(gh_df):
    h_dict = {}
    if gh_df is None or gh_df.empty:
        return h_dict
    required = {"driver_name", "start_date", "group_name"}
    if not required.issubset(gh_df.columns):
        return h_dict
    for _, r in gh_df.iterrows():
        raw_name = r.get("driver_name", "")
        if pd.isna(raw_name) or not str(raw_name).strip():
            continue
        key = utils.norm_name(raw_name)
        s_date = str(r.get("start_date", "")).strip()
        if not s_date or s_date.lower() in ("nan", "none", "nat"):
            continue
        dt = pd.to_datetime(s_date, errors="coerce")
        if pd.isna(dt):
            continue
        s_date_norm = dt.strftime("%Y-%m-%d")
        grp = str(r.get("group_name", "")).strip()
        h_dict.setdefault(key, []).append((s_date_norm, grp))
    for k in h_dict:
        h_dict[k].sort(key=lambda x: x[0], reverse=True)
    return h_dict


def _resolve_summer_shift(raw_shift, grp_on_date, date_str):
    s = "" if pd.isna(raw_shift) else str(raw_shift).strip()
    if s in ("오전", "오후"):
        return s
    if not s or s == "자동":
        auto_shift = utils.calculate_auto_shift(grp_on_date, date_str)
        if auto_shift in ("오전", "오후"):
            return auto_shift
        if auto_shift:
            return f"기타/미확정({auto_shift})"
        return "기타/미확정"
    return f"기타/미확정({s})"


def render_summer_leave_tab():
    st.markdown("### 🌴 하계유급휴가 현황")

    now_kst = utils.get_kst_now()
    today_date = now_kst.date()
    current_year = now_kst.year

    try:
        drivers_df = utils.load_data("drivers")
        gh_df = utils.load_data("group_history")
        sched_df = utils.load_data("schedules")
    except Exception as e:
        st.error(f"❌ 데이터 로딩 중 오류가 발생했습니다: {e}")
        return

    if drivers_df is None or drivers_df.empty or "name" not in drivers_df.columns:
        st.info("등록된 승무원 데이터가 없습니다.")
        return

    h_dict = _build_group_history_dict(gh_df)
    today_str = today_date.strftime("%Y-%m-%d")

    year_set = {current_year - 1, current_year, current_year + 1}
    if sched_df is not None and not sched_df.empty and "date" in sched_df.columns:
        for d_val in sched_df["date"].dropna().astype(str):
            m = re.match(r"^(\d{4})-", d_val.strip())
            if m:
                y = int(m.group(1))
                if 2000 <= y <= 2100:
                    year_set.add(y)
    year_options = sorted(year_set)
    default_year_idx = year_options.index(current_year) if current_year in year_options else len(year_options) - 1

    driver_rows = []
    group_set = set()
    has_hire_col = "hire_date" in drivers_df.columns
    has_resign_col = "resigned_date" in drivers_df.columns
    has_group_col = "group" in drivers_df.columns

    for _, row in drivers_df.iterrows():
        raw_name = row.get("name", "")
        name = "" if pd.isna(raw_name) else str(raw_name).strip()
        if not name or name.lower() == "nan":
            continue
        name_norm = utils.norm_name(name)
        resigned = _is_resigned(row.get("resigned_date", ""), today_date) if has_resign_col else False

        cur_grp = utils.get_group_from_dict(h_dict, name, today_str)
        if not cur_grp and has_group_col:
            g_fallback = "" if pd.isna(row.get("group", "")) else str(row.get("group", "")).strip()
            if g_fallback and g_fallback.lower() != "nan":
                cur_grp = g_fallback
        if not cur_grp:
            cur_grp = "미배정"
        group_set.add(cur_grp)

        hire_dt = _parse_hire_date(row.get("hire_date", "")) if has_hire_col else None
        if hire_dt is None:
            hire_display = "미등록"
        else:
            hire_display = hire_dt.strftime("%Y-%m-%d")

        driver_rows.append({
            "name": name,
            "name_norm": name_norm,
            "group": cur_grp,
            "hire_dt": hire_dt,
            "hire_display": hire_display,
            "resigned": resigned,
        })

    sorted_groups = sorted(group_set, key=_group_sort_key)

    f1, f2, f3, f4 = st.columns([1.2, 1.4, 1.8, 1.2])
    with f1:
        selected_year = st.selectbox("조회 연도", year_options, index=default_year_idx, key="summer_leave_year")
    with f2:
        selected_group = st.selectbox("소속 조", ["전체"] + sorted_groups, index=0, key="summer_leave_group")
    with f3:
        search_name = st.text_input("이름 검색", value="", placeholder="승무원 이름 입력", key="summer_leave_search")
    with f4:
        st.markdown("<div style='height:28px;'></div>", unsafe_allow_html=True)
        exclude_resigned = st.checkbox("퇴사자 제외", value=True, key="summer_leave_exclude_resigned")

    ref_date = min(today_date, date(selected_year, 12, 31))

    y_prefix = f"{selected_year}-"
    usage_by_norm = {}
    detail_rows = []
    if (
        sched_df is not None
        and not sched_df.empty
        and {"date", "name", "type"}.issubset(sched_df.columns)
    ):
        summer_df = sched_df[
            sched_df["date"].astype(str).str.startswith(y_prefix)
            & (sched_df["type"].astype(str).str.strip() == "하계")
        ].copy()
        if not summer_df.empty:
            summer_df = summer_df.sort_values(by=["date", "name"])
            for _, r in summer_df.iterrows():
                s_date = str(r.get("date", "")).strip()
                s_name = str(r.get("name", "")).strip()
                if not s_name:
                    continue
                s_norm = utils.norm_name(s_name)
                grp_on_date = utils.get_group_from_dict(h_dict, s_name, s_date)
                raw_shift = r.get("shift", "") if "shift" in summer_df.columns else ""
                resolved = _resolve_summer_shift(raw_shift, grp_on_date, s_date)

                rec = usage_by_norm.setdefault(s_norm, {"am": 0, "pm": 0, "other": 0})
                if resolved == "오전":
                    rec["am"] += 1
                elif resolved == "오후":
                    rec["pm"] += 1
                else:
                    rec["other"] += 1

                note_val = "" if "note" not in summer_df.columns or pd.isna(r.get("note", "")) else str(r.get("note", "")).strip()
                detail_rows.append({
                    "name_norm": s_norm,
                    "날짜": s_date,
                    "이름": s_name,
                    "소속 조": grp_on_date if grp_on_date else "미배정",
                    "오전/오후": resolved,
                    "비고": note_val,
                })

    q_norm = utils.norm_name(search_name) if search_name.strip() else ""
    filtered_drivers = []
    for d in driver_rows:
        if exclude_resigned and d["resigned"]:
            continue
        if selected_group != "전체" and d["group"] != selected_group:
            continue
        if q_norm and q_norm not in d["name_norm"]:
            continue
        filtered_drivers.append(d)

    filtered_drivers.sort(key=lambda x: (_group_sort_key(x["group"]), x["name"]))

    table_rows = []
    eligible_count = 0
    total_grant = 0
    total_am = 0
    total_pm = 0
    total_other = 0
    total_used = 0
    total_remain = 0
    filtered_norms = set()

    for d in filtered_drivers:
        filtered_norms.add(d["name_norm"])
        u = usage_by_norm.get(d["name_norm"], {"am": 0, "pm": 0, "other": 0})
        am_cnt = u["am"]
        pm_cnt = u["pm"]
        other_cnt = u["other"]
        used_cnt = am_cnt + pm_cnt + other_cnt

        total_am += am_cnt
        total_pm += pm_cnt
        total_other += other_cnt
        total_used += used_cnt

        if d["hire_dt"] is None:
            grant_display = "-"
            grant_disp = "-"
            remain_disp = "-"
        else:
            one_year_date = _one_year_later(d["hire_dt"])
            if one_year_date.year < selected_year:
                grant_date = date(selected_year, 1, 1)
            else:
                grant_date = one_year_date
            grant_display = grant_date.strftime("%Y-%m-%d")
            grant_days = 2 if grant_date <= ref_date else 0
            grant_disp = f"{grant_days}일"
            if grant_days > 0:
                eligible_count += 1
            total_grant += grant_days
            rem = grant_days - used_cnt
            total_remain += rem
            remain_disp = f"{rem}일"

        table_rows.append({
            "소속 조": d["group"],
            "이름": d["name"],
            "입사일": d["hire_display"],
            "발생일": grant_display,
            "부여": grant_disp,
            "오전 사용": am_cnt,
            "오후 사용": pm_cnt,
            "기타/미확정": other_cnt,
            "총 사용": used_cnt,
            "잔여일": remain_disp,
        })

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.markdown(
            f"<div style='background:#E3F2FD; padding:12px 16px; border-radius:10px; text-align:center; border:1px solid #90CAF9;'>"
            f"<div style='font-size:12px; font-weight:bold; color:#1565C0;'>👥 대상자 수 (1년 이상)</div>"
            f"<div style='font-size:20px; font-weight:bold; color:#0D47A1;'>{eligible_count}명</div>"
            f"<div style='font-size:11px; color:#555;'>조회 인원 {len(filtered_drivers)}명</div>"
            f"</div>",
            unsafe_allow_html=True,
        )
    with c2:
        st.markdown(
            f"<div style='background:#E8F5E9; padding:12px 16px; border-radius:10px; text-align:center; border:1px solid #A5D6A7;'>"
            f"<div style='font-size:12px; font-weight:bold; color:#2E7D32;'>🎁 부여 총일수</div>"
            f"<div style='font-size:20px; font-weight:bold; color:#1B5E20;'>{total_grant}일</div>"
            f"<div style='font-size:11px; color:#555;'>1년 이상 재직자 기준</div>"
            f"</div>",
            unsafe_allow_html=True,
        )
    with c3:
        sub_txt = f"오전 {total_am} / 오후 {total_pm}"
        if total_other > 0:
            sub_txt += f" / 기타 {total_other}"
        st.markdown(
            f"<div style='background:#FFF3E0; padding:12px 16px; border-radius:10px; text-align:center; border:1px solid #FFCC80;'>"
            f"<div style='font-size:12px; font-weight:bold; color:#E65100;'>📅 사용 총일수</div>"
            f"<div style='font-size:20px; font-weight:bold; color:#BF360C;'>{total_used}일</div>"
            f"<div style='font-size:11px; color:#555;'>{sub_txt}</div>"
            f"</div>",
            unsafe_allow_html=True,
        )
    with c4:
        rem_color = "#D32F2F" if total_remain < 0 else "#2E7D32"
        st.markdown(
            f"<div style='background:#F3E5F5; padding:12px 16px; border-radius:10px; text-align:center; border:1px solid #CE93D8;'>"
            f"<div style='font-size:12px; font-weight:bold; color:#6A1B9A;'>✅ 잔여 총일수</div>"
            f"<div style='font-size:20px; font-weight:bold; color:{rem_color};'>{total_remain}일</div>"
            f"<div style='font-size:11px; color:#555;'>입사일 등록자 합산 기준</div>"
            f"</div>",
            unsafe_allow_html=True,
        )

    st.markdown("<div style='height:12px;'></div>", unsafe_allow_html=True)

    if table_rows:
        df_table = pd.DataFrame(table_rows)
        st.dataframe(df_table, use_container_width=True, hide_index=True)
    else:
        st.info("조건에 해당하는 승무원이 없습니다.")

    filtered_details = [
        {k: v for k, v in row.items() if k != "name_norm"}
        for row in detail_rows
        if row["name_norm"] in filtered_norms
    ]
    with st.expander(f"📋 {selected_year}년 하계유급휴가 사용 상세 내역 ({len(filtered_details)}건)", expanded=False):
        if filtered_details:
            st.dataframe(pd.DataFrame(filtered_details), use_container_width=True, hide_index=True)
        else:
            st.info(f"{selected_year}년 조건에 해당하는 하계유급휴가 사용 내역이 없습니다.")
