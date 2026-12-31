import streamlit as st
import pandas as pd
import calendar
import concurrent.futures
from datetime import datetime, timedelta
import utils

# ==========================================
# 내부 헬퍼 함수
# ==========================================
# [변경] render_calendar_tab 전체를 @st.fragment로 감싸므로, 이 함수는 더 이상
# 별도 fragment가 아님 (Streamlit은 fragment 안에 fragment를 못 넣음)
def _render_quick_input_button(input_func):
    # (모달 대신 인라인 패널을 쓰는 이유는 input_mgr.render_quick_input_content 쪽 주석 참고)
    if 'show_quick_input' not in st.session_state:
        st.session_state['show_quick_input'] = False

    if st.button("➕ 휴무입력", type="primary", use_container_width=True):
        st.session_state['show_quick_input'] = not st.session_state['show_quick_input']

    if st.session_state['show_quick_input']:
        # [변경] st.dialog 없이 CSS(position:fixed)만으로 모달처럼 보이게 구성.
        # 뒷배경 강제 재렌더링은 st.dialog 자체의 문제였지, "모달처럼 보이는 것"과는 무관했음.
        st.markdown("""
        <style>
        .st-key-quick_input_backdrop {
            position: fixed; inset: 0;
            background: rgba(0,0,0,0.5);
            z-index: 999;
        }
        .st-key-quick_input_panel {
            position: fixed;
            top: 50%; left: 50%;
            transform: translate(-50%, -50%);
            width: 480px;
            max-height: 80vh;
            overflow-y: auto;
            z-index: 1000;
            background: white;
            box-shadow: 0 10px 40px rgba(0,0,0,0.35);
            border-radius: 10px;
            padding: 8px;
        }
        </style>
        """, unsafe_allow_html=True)
        # [변경] st.empty()로 감싸서, 저장 완료 시 전체 새로고침(st.rerun)이 일어나기 전에
        # 모달 자체를 먼저 지울 수 있게 함 (input_mgr.render_quick_input_content에서 사용)
        modal_slot = st.empty()
        with modal_slot.container():
            st.container(key="quick_input_backdrop")
            with st.container(border=True, key="quick_input_panel"):
                c_title, c_close = st.columns([5, 1])
                with c_title: st.markdown("#### ➕ 빠른 등록")
                with c_close:
                    if st.button("✕", key="quick_input_close"):
                        st.session_state['show_quick_input'] = False
                        st.rerun(scope="fragment")
                if input_func:
                    input_func(modal_slot)
                else:
                    st.warning("입력 기능 로드 실패")

NON_WORK_TYPES = {"휴무", "하계", "교육", "경조사", "병가", "휴직", "징계", "당일 해지", "기타"}

def _norm_date_str(val):
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    s = str(val).strip()
    if not s or s.lower() in ("nan", "none", "nat", "-"):
        return ""
    dt = pd.to_datetime(s, errors="coerce")
    if pd.isna(dt):
        return ""
    return dt.strftime("%Y-%m-%d")

def get_stats_optimized(date_str, drivers_list, today_schedules_records, history_dict):
    # [최적화] drivers_list/today_schedules_records는 렌더링 시작 시 한 번만 만든 일반 파이썬
    # list-of-dict임 (호출부 참고). iterrows()는 매 호출마다 pandas Series를 새로 만들어 느리므로,
    # 이 함수(달력 하루당 1회, 한 달이면 최대 31번 호출)에서는 가벼운 리스트 순회만 하도록 함.
    active_drivers_list = [
        dr['name'] for dr in drivers_list
        if (not dr.get('hire_date') or dr['hire_date'] <= date_str)
        and (not dr.get('resigned_date') or date_str <= dr['resigned_date'])
    ]

    total = len(active_drivers_list)
    am_cnt, pm_cnt, off_cnt = 0, 0, 0
    manual_map = {}
    for row in today_schedules_records:
        # [수정] 이름 대소문자가 달라도 같은 사람으로 인식하도록 정규화된 이름을 키로 씀
        manual_map[utils.norm_name(row['name'])] = (str(row.get('type', '')).strip(), str(row.get('shift', '자동')).strip())

    for name in active_drivers_list:
        final_shift = None
        key = utils.norm_name(name)
        if key in manual_map:
            typ, sft = manual_map[key]
            if typ in NON_WORK_TYPES:
                final_shift = '휴무'
            elif sft and sft != '자동':
                final_shift = sft
        if not final_shift:
            grp = utils.get_group_from_dict(history_dict, name, date_str)
            if grp: final_shift = utils.calculate_auto_shift(grp, date_str)
        if final_shift == '오전': am_cnt += 1
        elif final_shift == '오후': pm_cnt += 1
        elif final_shift == '휴무': off_cnt += 1

    active_work = am_cnt + pm_cnt
    full_text = f"총원 {total}명 / 현재원 {active_work}명 (오전:{am_cnt}, 오후:{pm_cnt}, 휴무/비근무:{off_cnt})"
    short_text = f"총 {total} / 전 {am_cnt} / 후 {pm_cnt}"
    return full_text, short_text

def resolve_overlapping_schedules(df_sched):
    """동일 승무원/동일 날짜에 '휴무'와 '하계'가 함께 있으면 '하계'를 우선 남긴다.
    타 사유(휴직/경조사/징계 등)가 겹치는 경우는 기존 동작을 유지한다.
    """
    if df_sched is None or df_sched.empty:
        return df_sched
    if not {'name', 'date', 'type'}.issubset(df_sched.columns):
        return df_sched
    norm_names = df_sched['name'].astype(str).map(utils.norm_name)
    dates = df_sched['date'].astype(str)
    types = df_sched['type'].astype(str).str.strip()
    summer_keys = set(zip(norm_names[types == '하계'], dates[types == '하계']))
    if not summer_keys:
        return df_sched
    drop_mask = (types == '휴무') & pd.Series(
        [(n, d) in summer_keys for n, d in zip(norm_names, dates)],
        index=df_sched.index
    )
    return df_sched.loc[~drop_mask].copy()

def get_streak_info(full_schedule_map, p_name, p_date_str, p_type):
    p_name = utils.norm_name(p_name)  # full_schedule_map도 정규화된 이름을 키로 씀
    if (p_name, p_date_str) not in full_schedule_map: return "", "", ""
    curr = datetime.strptime(p_date_str, "%Y-%m-%d")
    start_date, end_date = curr, curr
    # 사유가 달라도 연속된 날짜면 하나의 연속 바로 이어지도록 날짜 연속성만 확인
    while True:
        prev_d = (start_date - timedelta(days=1)).strftime("%Y-%m-%d")
        if (p_name, prev_d) in full_schedule_map: start_date -= timedelta(days=1)
        else: break
    while True:
        next_d = (end_date + timedelta(days=1)).strftime("%Y-%m-%d")
        if (p_name, next_d) in full_schedule_map: end_date += timedelta(days=1)
        else: break
    duration = (end_date - start_date).days + 1
    prefix, suffix = "", ""
    period_text = f"(~{end_date.month}/{end_date.day})"
    if duration >= 2:
        is_start = (p_date_str == start_date.strftime("%Y-%m-%d"))
        is_end = (p_date_str == end_date.strftime("%Y-%m-%d"))
        if is_start: prefix = "➡️"; 
        if is_end: suffix = "🛑"
    return prefix, suffix, period_text

def calculate_layout_rows(df_month):
    if df_month.empty: return {}, 0
    # [수정] 같은 사람의 연속된 휴무를 하나의 막대로 묶는 로직인데, 이름 대소문자가 날마다
    # 다르게 입력돼 있으면(예: "김성근B"/"김성근b") 정렬도 따로 되고 같은 사람으로도 안 묶임.
    # 정규화한 이름으로 정렬/비교하되, 화면에 보일 이름(c_name)은 원래 표기 그대로 둠.
    df_sorted = df_month.copy()
    df_sorted['_name_key'] = df_sorted['name'].astype(str).map(utils.norm_name)
    df_sorted = df_sorted.sort_values(by=['_name_key', 'date'])
    segments = []
    if not df_sorted.empty:
        curr = df_sorted.iloc[0]
        c_name, c_key, c_type, c_start, c_end = curr['name'], curr['_name_key'], curr['type'], curr['date'], curr['date']
        c_recs = [curr]
        for i in range(1, len(df_sorted)):
            row = df_sorted.iloc[i]
            pd_date = datetime.strptime(c_end, "%Y-%m-%d")
            cd = datetime.strptime(row['date'], "%Y-%m-%d")
            if row['_name_key'] == c_key and (cd - pd_date).days == 1:
                c_end = row['date']
                c_recs.append(row)
            else:
                segments.append({'name': c_name, 'type': c_type, 'start': c_start, 'end': c_end, 'records': c_recs})
                c_name, c_key, c_type, c_start, c_end = row['name'], row['_name_key'], row['type'], row['date'], row['date']
                c_recs = [row]
        segments.append({'name': c_name, 'type': c_type, 'start': c_start, 'end': c_end, 'records': c_recs})
    
    segments.sort(key=lambda x: (utils.SORT_ORDER.get(x['type'], 99), x['start'], (datetime.strptime(x['end'], "%Y-%m-%d") - datetime.strptime(x['start'], "%Y-%m-%d")).days * -1))
    lanes = {} 
    layout_map = {} 
    for seg in segments:
        seg_dates = [rec['date'] for rec in seg['records']]
        assigned_row = 0
        while True:
            is_occupied = False
            if assigned_row in lanes:
                for d in seg_dates:
                    if d in lanes[assigned_row]:
                        is_occupied = True
                        break
            if not is_occupied: break
            assigned_row += 1
        if assigned_row not in lanes: lanes[assigned_row] = set()
        lanes[assigned_row].update(seg_dates)
        recs = seg['records']
        total_len = len(recs)
        for idx, rec in enumerate(recs):
            is_start = (idx == 0)
            is_end = (idx == total_len - 1)
            layout_map[(rec['date'], assigned_row)] = { 'rec': rec, 'is_start': is_start, 'is_end': is_end, 'duration': total_len }
    max_row = max(lanes.keys()) + 1 if lanes else 0
    return layout_map, max_row

SCHEDULE_TYPE_OPTIONS = ["휴무", "교육", "경조사", "병가", "휴직", "징계", "당일 해지", "기타", "하계"]
SCHEDULE_SHIFT_OPTIONS = ["자동", "오전", "오후", "휴무", "기타"]

# [추가] 개인 현황 목록에서 "수정" 눌렀을 때 뜨는 패널. session_state 기반 진짜 버튼이라
# (달력 클릭 방식과 달리) 새로고침/로그인 화면 재로딩 없이 가볍게 동작함.
def _render_edit_schedule_panel(df):
    edit_id = st.session_state.get('edit_sched_id')
    if not edit_id:
        return
    match = df[df['id'] == edit_id] if not df.empty and 'id' in df.columns else pd.DataFrame()
    if match.empty:
        st.session_state['edit_sched_id'] = None
        return
    row = match.iloc[0]

    with st.container(border=True, key="formbox_editsched"):
        c_title, c_close = st.columns([5, 1])
        with c_title: st.markdown(f"#### ✏️ 일정 수정 - {row['name']}")
        with c_close:
            if st.button("✕", key="edit_sched_close"):
                st.session_state['edit_sched_id'] = None
                st.rerun(scope="fragment")

        c_date, c_type, c_shift = st.columns(3)
        with c_date:
            new_date = st.date_input("날짜", value=pd.to_datetime(row['date']), key="edit_sched_date")
        with c_type:
            t_idx = SCHEDULE_TYPE_OPTIONS.index(row['type']) if row['type'] in SCHEDULE_TYPE_OPTIONS else 0
            new_type = st.selectbox("구분", SCHEDULE_TYPE_OPTIONS, index=t_idx, key="edit_sched_type")
        with c_shift:
            s_idx = SCHEDULE_SHIFT_OPTIONS.index(row['shift']) if row['shift'] in SCHEDULE_SHIFT_OPTIONS else 0
            new_shift = st.selectbox("근무", SCHEDULE_SHIFT_OPTIONS, index=s_idx, key="edit_sched_shift")
        new_note = st.text_input("비고", value=row['note'], key="edit_sched_note")

        c_save, c_del = st.columns(2)
        with c_save:
            if st.button("💾 저장", type="primary", use_container_width=True, key="edit_sched_save"):
                with st.spinner("저장 중..."):
                    utils.update_schedule_event(edit_id, new_date.strftime("%Y-%m-%d"), new_type, new_shift, new_note)
                st.session_state['edit_sched_id'] = None
                st.toast("✅ 수정되었습니다", icon="🔄")
                st.rerun(scope="fragment")
        with c_del:
            if st.button("🗑️ 삭제", use_container_width=True, key="edit_sched_delete"):
                with st.spinner("삭제 중..."):
                    utils.delete_rows_by_ids("schedules", [edit_id])
                st.session_state['edit_sched_id'] = None
                st.toast("🗑️ 삭제되었습니다", icon="🔄")
                st.rerun(scope="fragment")

# [추가] 연속된 날짜 + 같은 구분(type)의 일정을 하나의 묶음으로 그룹화.
# 개인 현황 목록에서 "연결된 휴무 통째로 삭제" 기능에 씀.
def _group_consecutive_leaves(df_sorted):
    segments = []
    recs = df_sorted.to_dict('records')
    if not recs:
        return segments
    curr = [recs[0]]
    for rec in recs[1:]:
        prev = curr[-1]
        prev_date = datetime.strptime(prev['date'], "%Y-%m-%d")
        this_date = datetime.strptime(rec['date'], "%Y-%m-%d")
        if rec['type'] == prev['type'] and (this_date - prev_date).days == 1:
            curr.append(rec)
        else:
            segments.append(curr)
            curr = [rec]
    segments.append(curr)
    return segments

def _render_delete_confirm_box():
    info = st.session_state.get('leave_delete_confirm')
    if not info:
        return
    with st.container(border=True):
        if len(info['ids']) <= 1:
            st.warning(f"**{info['start']}** 휴무를 삭제하시겠습니까?")
            c1, c2 = st.columns(2)
            with c1:
                if st.button("삭제", type="primary", use_container_width=True, key="confirm_del_single"):
                    utils.delete_rows_by_ids("schedules", info['ids'])
                    st.session_state['leave_delete_confirm'] = None
                    st.toast("🗑️ 삭제되었습니다", icon="🔄")
                    st.rerun(scope="fragment")
            with c2:
                if st.button("취소", use_container_width=True, key="cancel_del_single"):
                    st.session_state['leave_delete_confirm'] = None
                    st.rerun(scope="fragment")
        else:
            st.warning(f"연결된 휴무도 함께 삭제하시겠습니까? ( **{info['start']} ~ {info['end']}** )")
            c1, c2, c3 = st.columns(3)
            with c1:
                if st.button("✅ 전체 삭제", type="primary", use_container_width=True, key="confirm_del_all"):
                    utils.delete_rows_by_ids("schedules", info['ids'])
                    st.session_state['leave_delete_confirm'] = None
                    st.toast(f"🗑️ {info['start']} ~ {info['end']} 전체 삭제되었습니다", icon="🔄")
                    st.rerun(scope="fragment")
            with c2:
                if st.button(f"이 날짜만 삭제 ({info['single_date']})", use_container_width=True, key="confirm_del_one"):
                    utils.delete_rows_by_ids("schedules", [info['single_id']])
                    st.session_state['leave_delete_confirm'] = None
                    st.toast("🗑️ 삭제되었습니다", icon="🔄")
                    st.rerun(scope="fragment")
            with c3:
                if st.button("취소", use_container_width=True, key="cancel_del_group"):
                    st.session_state['leave_delete_confirm'] = None
                    st.rerun(scope="fragment")

# [추가] "개인 현황" 서브탭 - 승무원 한 명을 골라 그 달의 휴무를 목록으로 보고
# 목록의 진짜 버튼으로 수정/삭제함 (달력 클릭 방식의 새로고침 문제를 완전히 피함)
def _render_individual_leave_view():
    is_admin = st.session_state.get('auth_status') == 'admin'
    now = utils.get_kst_now()
    if 'leave_view_year' not in st.session_state:
        st.session_state.leave_view_year = now.year
    if 'leave_view_month' not in st.session_state:
        st.session_state.leave_view_month = now.month

    drivers = utils.load_data("drivers")
    if drivers.empty:
        st.warning("등록된 승무원이 없습니다.")
        return

    df = utils.load_data("schedules")
    year, month = st.session_state.leave_view_year, st.session_state.leave_view_month

    # [추가] 휴무 입력 때 오타 등으로 등록 안 된 이름이 그대로 저장된 경우, 정상 승무원
    # 목록에는 안 뜨니까 찾아서 지울 방법이 없었음 -> schedules에는 있는데 drivers엔 없는
    # 이름을("이상등록자") 목록 맨 아래에 따로 표시해서 선택할 수 있게 함
    # [수정] 대소문자만 다른 이름("김성근b" vs "김성근B")도 같은 사람으로 봐야 하는데,
    # 그냥 문자열로 비교하면 서로 다른 사람 취급돼서 정상 등록자가 이상등록자로 잘못
    # 표시되던 문제가 있었음 - 비교는 항상 utils.norm_name()을 거침
    ABNORMAL_SUFFIX = " (미등록)"
    valid_names_norm = set(drivers['name'].astype(str).map(utils.norm_name))
    abnormal_names = []
    if not df.empty:
        sched_names_raw = df['name'].astype(str).str.strip()
        abnormal_names = sorted({n for n in sched_names_raw if n and utils.norm_name(n) not in valid_names_norm})

    include_all = st.checkbox("휴무 일정이 없는 직원 포함", key="leave_include_all")

    # [추가] 기본은 "이 달에 휴무가 있는 사람만" - 체크하면 승무원 전체가 보임.
    # 월을 바꾸면(아래 render_month_nav) 이 목록도 그 달 기준으로 다시 계산됨.
    if include_all or df.empty:
        base_names = sorted(drivers['name'].tolist())
    else:
        month_df = df[df['date'].astype(str).str.startswith(f"{year}-{month:02d}")]
        names_with_leave_norm = set(month_df['name'].astype(str).map(utils.norm_name))
        base_names = sorted([n for n in drivers['name'].tolist() if utils.norm_name(n) in names_with_leave_norm])

    PLACEHOLDER = "승무원을 선택하세요"
    driver_options = [PLACEHOLDER] + base_names
    if abnormal_names:
        driver_options += [f"⚠️ {n}{ABNORMAL_SUFFIX}" for n in abnormal_names]
    # 월/필터가 바뀌어서 이전에 고른 사람이 목록에서 빠졌으면 안전하게 초기화
    if st.session_state.get('leave_view_driver') not in driver_options:
        st.session_state['leave_view_driver'] = PLACEHOLDER

    with st.container(key="formbox_indiv_nav"):
        c_nm, c_nav = st.columns([1, 1.2])
        with c_nm:
            target = st.selectbox("승무원 선택", driver_options, key="leave_view_driver", label_visibility="collapsed")
        with c_nav:
            utils.render_month_nav("leave_month", "leave_view_year", "leave_view_month")

    st.divider()

    if target == PLACEHOLDER:
        st.info("👆 승무원을 선택하면 휴무 현황이 표시됩니다.")
        return

    if target.startswith("⚠️ ") and target.endswith(ABNORMAL_SUFFIX):
        actual_name = target[len("⚠️ "):-len(ABNORMAL_SUFFIX)]
        st.warning(f"'{actual_name}'은(는) 승무원 명단에 없는 이름입니다 — 입력 시 오타 등으로 잘못 등록됐을 가능성이 높습니다. 아래에서 확인 후 수정/삭제해주세요.")
    else:
        actual_name = target

    if is_admin:
        _render_delete_confirm_box()
        _render_edit_schedule_panel(df)

    if df.empty:
        st.info("등록된 일정이 없습니다.")
        return

    my_df = df[(df['name'] == actual_name) & (df['date'].astype(str).str.startswith(f"{year}-{month:02d}"))].copy()
    if my_df.empty:
        st.info(f"{year}년 {month}월에 등록된 휴무가 없습니다.")
        return
    my_df = my_df.sort_values(by='date')

    segments = _group_consecutive_leaves(my_df)
    streak_map = {}
    for seg in segments:
        ids = [r['id'] for r in seg]
        start, end = seg[0]['date'], seg[-1]['date']
        for r in seg:
            streak_map[r['id']] = {'ids': ids, 'start': start, 'end': end}

    for rec in my_df.to_dict('records'):
        col_color = utils.get_type_color(rec['type'])
        cols = st.columns([1.4, 1, 2, 1.6]) if is_admin else st.columns([1.4, 1, 2])
        with cols[0]:
            st.markdown(
                f"**{rec['date']}** <span style='background:{col_color}; color:white; padding:1px 8px; border-radius:10px; font-size:11px;'>{rec['type']}</span>",
                unsafe_allow_html=True)
        with cols[1]:
            st.caption(rec['shift'] or "-")
        with cols[2]:
            st.caption(rec['note'] or "-")
        if is_admin:
            with cols[3]:
                bc1, bc2 = st.columns(2)
                with bc1:
                    if st.button("✏️", key=f"leave_edit_{rec['id']}", help="수정", use_container_width=True):
                        st.session_state['edit_sched_id'] = rec['id']
                        st.rerun(scope="fragment")
                with bc2:
                    if st.button("🗑️", key=f"leave_del_{rec['id']}", help="삭제", use_container_width=True):
                        info = streak_map.get(rec['id'], {'ids': [rec['id']], 'start': rec['date'], 'end': rec['date']})
                        st.session_state['leave_delete_confirm'] = {
                            'ids': info['ids'], 'start': info['start'], 'end': info['end'],
                            'single_id': rec['id'], 'single_date': rec['date']
                        }
                        st.rerun(scope="fragment")

# ==========================================
# 3. 메인 렌더링 함수 (수정됨: 메모장 추가)
# ==========================================
# [최적화] 이 탭 전체를 fragment로 감싸서, 여기서 일어나는 상호작용(빠른입력 저장,
# 년월 이동 등)이 다른 5개 탭까지 다시 실행시키지 않고 이 탭만 다시 그리게 함
@st.fragment
def render_calendar_tab(input_func=None):
    section = utils.render_submenu(["전체현황", "개인 현황"], "submenu_cal")
    if section == "개인 현황":
        _render_individual_leave_view()
    else:
        _render_total_view(input_func)

def _render_total_view(input_func=None):
    if st.session_state.get('last_error_msg'):
        st.error("오류 발생")
        st.code(st.session_state['last_error_msg'])

    view_mode = st.radio("보기", ["가로 스크롤", "달력"], horizontal=True, label_visibility="collapsed")

    utils.inject_custom_css()

    now = utils.get_kst_now()
    if 'view_year' not in st.session_state:
        st.session_state.view_year = now.year
    if 'view_month' not in st.session_state:
        st.session_state.view_month = now.month

    c_nav, c_input, c_legend = st.columns([2.4, 1.3, 5.3])
    with c_nav:
        utils.render_month_nav("cal_month", "view_year", "view_month")
    with c_input:
        if st.session_state.get('auth_status') == 'admin':
            _render_quick_input_button(input_func)
    with c_legend:
        types = ["휴무", "교육", "경조사", "징계", "당일 해지", "병가", "휴직", "기타", "하계"]
        legend_html = "<div style='display:flex; flex-wrap:wrap; gap:5px; align-items:center; justify-content:flex-end; height:100%;'>"
        for t in types:
            c = utils.get_type_color(t)
            legend_html += f"<span style='background:{c}; color:white; border:1px solid #333; padding:2px 8px; border-radius:12px; font-size:11px; font-weight:bold;'>{t}</span>"
        legend_html += "</div>"
        st.markdown(legend_html, unsafe_allow_html=True)

    st.divider()

    year, month = st.session_state.view_year, st.session_state.view_month

    # [최적화] 서로 무관한 시트 4개를 순차적으로 기다리는 대신 동시에 요청.
    # 캐시 미스 상황(cold cache)에서는 "합산 대기시간"이 "가장 느린 것 1개" 수준으로 줄어듦
    # (스피너는 app.py에서 전체 탭을 한 번에 감싸므로 여기서는 따로 두지 않음)
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as _ex:
        _f_schedules = _ex.submit(utils.load_data, "schedules")
        _f_events = _ex.submit(utils.load_data, "company_events")
        _f_drivers = _ex.submit(utils.load_data, "drivers")
        _f_group_hist = _ex.submit(utils.load_data, "group_history")
        try:
            df = _f_schedules.result()
            df_events = _f_events.result()
            all_drivers = _f_drivers.result()
            group_history_df = _f_group_hist.result()
        except Exception as e:
            st.error(f"❌ 데이터 로딩 중 오류가 발생했습니다: {e}")
            st.stop()

    # 동일 날짜에 휴무와 하계가 함께 등록된 경우 하계를 우선 표시
    df_resolved = resolve_overlapping_schedules(df)
    df_month = df_resolved[df_resolved['date'].astype(str).str.startswith(f"{year}-{month:02d}")] if not df_resolved.empty else pd.DataFrame()

    full_schedule_map = {}
    if not df_resolved.empty:
        # [최적화] iterrows() 대신 zip으로 순회 (7천+행 규모라 Series 생성 비용을 피함)
        # [수정] get_streak_info와 짝을 맞춰 정규화된 이름을 키로 씀
        for n, d, t in zip(df_resolved['name'], df_resolved['date'].astype(str), df_resolved['type']):
            full_schedule_map[(utils.norm_name(n), d)] = t

    df_events_month = df_events[df_events['date'].astype(str).str.startswith(f"{year}-{month:02d}")] if not df_events.empty else pd.DataFrame()

    # [최적화] 하루 렌더링(get_day_html)마다 반복 호출되는 get_stats_optimized가
    # DataFrame.iterrows()를 매번 새로 돌지 않도록, 여기서 딱 한 번만 일반 리스트로 변환해둠
    if not all_drivers.empty:
        hire_series = all_drivers['hire_date'] if 'hire_date' in all_drivers.columns else [''] * len(all_drivers)
        resign_series = all_drivers['resigned_date'] if 'resigned_date' in all_drivers.columns else [''] * len(all_drivers)
        drivers_list = [
            {
                'name': n,
                'hire_date': _norm_date_str(h),
                'resigned_date': _norm_date_str(r),
            }
            for n, h, r in zip(all_drivers['name'], hire_series, resign_series)
        ]
    else:
        drivers_list = []

    history_dict = {}
    if not group_history_df.empty:
        for _, row in group_history_df.iterrows():
            # [수정] utils.get_group_from_dict과 짝을 맞춰 정규화된 이름을 키로 씀
            s_date = _norm_date_str(row['start_date'])
            if not s_date:
                continue
            key = utils.norm_name(row['driver_name'])
            if key not in history_dict: history_dict[key] = []
            history_dict[key].append((s_date, row['group_name']))
        for k in history_dict: history_dict[k].sort(key=lambda x:x[0], reverse=True)

    _, last_day = calendar.monthrange(year, month)

    def get_day_html(day, is_horiz=True):
        d_str = f"{year}-{month:02d}-{day:02d}"
        wd_idx = datetime(year, month, day).weekday()

        today_sch = df_month[df_month['date'] == d_str] if not df_month.empty else pd.DataFrame()
        today_evt = df_events_month[df_events_month['date'] == d_str] if not df_events_month.empty else pd.DataFrame()

        today_sch_records = today_sch.to_dict('records') if not today_sch.empty else []
        full_stat, short_stat = get_stats_optimized(d_str, drivers_list, today_sch_records, history_dict)
        
        box_style = ""
        if d_str == now.strftime("%Y-%m-%d"):
            box_style = "box-shadow: inset 0 0 0 2px #fbc02d; background-color: #fff9c4;"
        elif d_str == (now + timedelta(days=1)).strftime("%Y-%m-%d"):
            box_style = "box-shadow: inset 0 0 0 1px #ef5350; background-color: #ffebee;"
        else:
            box_style = "background-color: white;"

        day_color = "#333"
        if wd_idx == 6 or utils.is_holiday(datetime(year, month, day)): day_color = "#d32f2f"
        elif wd_idx == 5: day_color = "#1976D2"
        
        html = f'<div class="calendar-day-box {"calendar-day-box-horiz" if is_horiz else "calendar-day-box-grid"}" style="{box_style}">'
        html += f'<div class="day-header"><div style="display:flex; justify-content:space-between; padding:0 3px;"><span style="font-weight:bold; color:{day_color};">{day}일({utils.WEEKDAY_KOREAN[wd_idx]})</span><span style="font-size:11px;">{len(today_sch)}명</span></div>'
        html += f'<div class="group-info-box">{utils.get_daily_shift_summary(d_str)}</div></div>'
        if is_horiz: html += f'<div class="daily-stats-box" title="{full_stat}">{short_stat}</div>'
        
        html += '<div class="event-container">'
        if not today_evt.empty:
            for _, e in today_evt.iterrows(): html += f"<div style='background:#E3F2FD; color:#1565C0; font-size:10px; text-align:center;'>{e['title']}</div>"
        html += '</div>'
        
        if not is_horiz and not today_sch.empty:
            today_sch['rank'] = today_sch['type'].map(lambda x: utils.SORT_ORDER.get(x, 99))
            today_sch = today_sch.sort_values(by=['rank', 'name'])
            for _, row in today_sch.iterrows():
                col = utils.get_type_color(row['type'])
                pre, suf, period_text = get_streak_info(full_schedule_map, row['name'], d_str, row['type'])
                grp = utils.get_group_from_dict(history_dict, row['name'], d_str)
                orig = utils.calculate_auto_shift(grp, d_str)
                
                orig_mk = ""
                if orig == '오전': orig_mk = "<span style='color:#87CEEB; font-weight:bold;'>(전)</span> "
                elif orig == '오후': orig_mk = "<span style='color:#FFB6C1; font-weight:bold;'>(후)</span> "
                
                inner = f"""<div style="position:relative; width:100%; display:flex; justify-content:center; align-items:center;">
                    <div style="position:absolute; left:2px;">{pre}</div>
                    <div style="width:100%; text-align:center; overflow:hidden; text-overflow:ellipsis; padding:0 14px;">{row['name']}</div>
                    <div style="position:absolute; right:2px;">{suf}</div></div>"""
                
                n_txt = row['note'] if row['note'] else row['type']
                if period_text: n_txt += f" {period_text}"
                
                sub_txt = f"<div style='font-size:9px; opacity:0.9;'>{orig_mk}{n_txt}</div>"
                html += f"<div class='schedule-bar bar-single' style='background:{col}; border:3px solid #222; color:white;' title='{row['type']} ({d_str}) | 원래: {orig} ({grp})'>{inner}{sub_txt}</div>"
        
        html += '</div>'
        return html

    if "가로" in view_mode:
        l_map, m_row = calculate_layout_rows(df_month)
        h_html = '<div class="horizontal-scroll-container">'
        for d in range(1, last_day+1):
            d_str = f"{year}-{month:02d}-{d:02d}"
            h_html += get_day_html(d, True)[:-6]
            for r in range(m_row):
                if (d_str, r) in l_map:
                    it = l_map[(d_str, r)]
                    row = it['rec']
                    col = utils.get_type_color(row['type'])
                    pre, suf, period_text = get_streak_info(full_schedule_map, row['name'], d_str, row['type'])
                    
                    grp = utils.get_group_from_dict(history_dict, row['name'], d_str)
                    orig = utils.calculate_auto_shift(grp, d_str)
                    orig_mk = ""
                    if orig == '오전': orig_mk = "<span style='color:#87CEEB; font-weight:bold;'>(전)</span> "
                    elif orig == '오후': orig_mk = "<span style='color:#FFB6C1; font-weight:bold;'>(후)</span> "
                    
                    inner = f"""<div style="position:relative; width:100%; display:flex; justify-content:center; align-items:center;">
                        <div style="position:absolute; left:2px;">{pre}</div>
                        <div style="width:100%; text-align:center; overflow:hidden; text-overflow:ellipsis; padding:0 14px;">{row['name']}</div>
                        <div style="position:absolute; right:2px;">{suf}</div></div>"""
                    
                    n_txt = row['note'] if row['note'] else row['type']
                    if period_text: n_txt += f" {period_text}"
                    
                    sub = f"<div style='font-size:9px; opacity:0.9;'>{orig_mk}{n_txt}</div>"
                    
                    cls = "bar-single"
                    b_style = "border:3px solid #222;"
                    if it['duration'] >= 2:
                        if it['is_start']: cls = "bar-start"; b_style="border-top:3px solid #222; border-bottom:3px solid #222; border-left:3px solid #222;"
                        elif it['is_end']: cls = "bar-end"; b_style="border-top:3px solid #222; border-bottom:3px solid #222; border-right:3px solid #222;"
                        else: cls = "bar-mid"; b_style="border-top:3px solid #222; border-bottom:3px solid #222;"
                        
                    h_html += f"<div class='schedule-bar {cls}' style='background:{col}; {b_style} color:white;' title='{row['type']} ({d_str}) | 원래: {orig} ({grp})'>{inner}{sub}</div>"
                else: h_html += "<div class='schedule-spacer'></div>"
            h_html += "</div>"
        h_html += "</div>"
        st.markdown(h_html, unsafe_allow_html=True)
    else:
        cols = st.columns(7)
        for i, w in enumerate(utils.WEEKDAY_KOREAN): cols[i].markdown(f"<div style='text-align:center; font-weight:bold; color:{'#d32f2f' if i==6 else '#1976D2' if i==5 else 'black'};'>{w}</div>", unsafe_allow_html=True)
        for week in calendar.monthcalendar(year, month):
            cols = st.columns(7)
            for i, d in enumerate(week):
                with cols[i]:
                    if d == 0: st.markdown("<div class='calendar-day-box' style='background:#f8f9fa;'></div>", unsafe_allow_html=True)
                    else: st.markdown(get_day_html(d, False), unsafe_allow_html=True)

    # [추가] 관리자 전용 메모장 (하단 배치 - 2열 그리드 UI)
    if st.session_state.get('auth_status') == 'admin':
        st.divider()
        st.subheader("🔒 관리자 전용 메모 (징계/중요사항 및 추가 메모)")
        st.info("이 내용은 DB에 저장되며, 관리자에게만 보입니다.")

        # A1(기존 중요사항 메모) 및 A2:B(추가 메모 목록) 로드
        current_memo = utils.get_admin_memo()
        extra_memos = utils.get_admin_extra_memos()

        # 2열 그리드: 기존 중요사항 메모 + 추가 메모 카드 배치
        grid_cols = st.columns(2)

        with grid_cols[0]:
            with st.container(border=True):
                st.markdown("**📌 중요사항 메모 (기본)**")
                new_memo = st.text_area(
                    "내용 입력",
                    value=current_memo,
                    height=180,
                    key="admin_memo_area",
                    label_visibility="collapsed",
                )
                if st.button("기본 메모 저장", type="primary", key="save_admin_main_memo_btn", use_container_width=True):
                    with st.spinner("저장 중..."):
                        utils.save_admin_memo(new_memo)
                    st.success("기본 메모가 저장되었습니다.")
                    st.rerun(scope="fragment")

        for i, item in enumerate(extra_memos):
            col_idx = (i + 1) % 2
            with grid_cols[col_idx]:
                with st.container(border=True):
                    m_title = st.text_input(
                        "제목",
                        value=item.get("title", ""),
                        key=f"admin_extra_title_{i}",
                        placeholder="메모 제목",
                    )
                    m_content = st.text_area(
                        "내용",
                        value=item.get("content", ""),
                        height=120,
                        key=f"admin_extra_content_{i}",
                        label_visibility="collapsed",
                    )
                    btn_c1, btn_c2 = st.columns(2)
                    with btn_c1:
                        if st.button("저장", key=f"save_extra_memo_{i}", use_container_width=True):
                            updated = [dict(x) for x in extra_memos]
                            updated[i] = {"title": m_title.strip(), "content": m_content}
                            with st.spinner("저장 중..."):
                                utils.save_admin_extra_memos(updated)
                            st.success("저장되었습니다.")
                            st.rerun(scope="fragment")
                    with btn_c2:
                        if st.button("삭제", key=f"del_extra_memo_{i}", use_container_width=True):
                            updated = [dict(x) for j, x in enumerate(extra_memos) if j != i]
                            with st.spinner("삭제 중..."):
                                utils.save_admin_extra_memos(updated)
                            st.success("삭제되었습니다.")
                            st.rerun(scope="fragment")

        # 새 추가 메모 등록 카드 (다음 빈 칸에 배치)
        next_col = (len(extra_memos) + 1) % 2
        with grid_cols[next_col]:
            with st.container(border=True):
                st.markdown("**➕ 새 메모 추가**")
                new_extra_title = st.text_input(
                    "새 메모 제목",
                    key="new_admin_extra_title",
                    placeholder="예: 공지사항, 확인 필요 항목",
                )
                new_extra_content = st.text_area(
                    "새 메모 내용",
                    height=120,
                    key="new_admin_extra_content",
                    placeholder="내용을 입력하세요...",
                    label_visibility="collapsed",
                )
                if st.button("메모 추가", type="primary", key="add_admin_extra_memo_btn", use_container_width=True):
                    if not new_extra_title.strip() and not new_extra_content.strip():
                        st.warning("제목 또는 내용을 입력해 주세요.")
                    else:
                        updated = [dict(x) for x in extra_memos]
                        updated.append({
                            "title": new_extra_title.strip(),
                            "content": new_extra_content,
                        })
                        with st.spinner("추가 중..."):
                            utils.save_admin_extra_memos(updated)
                        st.success("새 메모가 추가되었습니다.")
                        st.rerun(scope="fragment")
