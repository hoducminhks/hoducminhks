import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import json
import os
import io
import time
import zipfile
import unicodedata
import urllib.request
import qrcode
from supabase import create_client
from fpdf import FPDF
from google import genai

st.set_page_config(page_title="Hệ Thống Kiểm Tra Toàn Trường", layout="wide")

st.markdown("""
<style>
    html, body, [class*="css"], .stMarkdown p, .stRadio label, .stTextArea textarea, .stTextInput input, .stSelectbox div {
        font-size: 19px !important;
        line-height: 1.5 !important;
    }
    [data-testid="stToolbar"], [data-testid="stDecoration"], [data-testid="stStatusWidget"], .stAppDeployButton, button[kind="manageApp"], div[class*="manageApp"] {
        display: none !important;
    }
    footer {visibility: hidden !important;}
</style>
""", unsafe_allow_html=True)

@st.cache_resource
def get_db():
    return create_client(st.secrets["SUPABASE_URL"], st.secrets["SUPABASE_KEY"])

def load_df(table_name, cols):
    try:
        res = get_db().table(table_name).select("*").execute()
        df = pd.DataFrame(res.data)
        if df.empty:
            return pd.DataFrame(columns=cols)
        for c in cols:
            if c not in df.columns:
                df[c] = ""
        return df[cols].fillna("").astype(str)
    except Exception as e:
        st.error(f"Lỗi kết nối dữ liệu ({table_name}): {e}")
        return pd.DataFrame(columns=cols)

def save_df(table_name, df):
    db = get_db()
    first_col = list(df.columns).pop(0)
    db.table(table_name).delete().neq(first_col, "___NONE___").execute()
    if not df.empty:
        records = df.fillna("").astype(str).to_dict(orient="records")
        db.table(table_name).insert(records).execute()

def load_exams():
    df = load_df("exams", ["MaDe", "Khoi", "Mon", "TenDe", "NguoiTao", "DuLieuJSON"])
    exams = {}
    for _, r in df.iterrows():
        if r["MaDe"] and r["DuLieuJSON"]:
            try:
                data = json.loads(r["DuLieuJSON"])
                data["khoi"] = r["Khoi"]
                data["mon"] = r["Mon"]
                data["tende"] = r["TenDe"]
                data["nguoitao"] = r["NguoiTao"]
                exams[r["MaDe"]] = data
            except Exception:
                pass
    return exams

def save_exam_item(ma_de, khoi, mon, ten_de, nguoi_tao, data_dict):
    db = get_db()
    db.table("exams").delete().eq("MaDe", ma_de).execute()
    row = {
        "MaDe": ma_de, "Khoi": khoi, "Mon": mon, "TenDe": ten_de,
        "NguoiTao": nguoi_tao, "DuLieuJSON": json.dumps(data_dict, ensure_ascii=False)
    }
    db.table("exams").insert([row]).execute()

def grade_ai(q, rub, max_s, ans):
    if not str(ans).strip():
        return 0.0, "Bỏ trống."
    api_key = str(st.secrets.get("GEMINI_API_KEY", "")).strip()
    if not api_key:
        return 0.0, "Chưa cấu hình GEMINI_API_KEY."
    try:
        client = genai.Client(api_key=api_key)
        prompt = f"Chấm điểm câu trả lời sau dựa trên đáp án mẫu. Câu hỏi: {q} | Đáp án mẫu: {rub} | Điểm tối đa: {max_s} | Bài làm: {ans}. Chấm lẻ đến 0.25.\nTrả về CHỈ 2 DÒNG:\nDIEM: 1.5\nNHANXET: nhận xét ngắn gọn ý đúng và ý thiếu"
        res = None
        last_err = None
        models_pool = ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-3.8-flash"]
        for attempt, m_name in enumerate(models_pool):
            try:
                res = client.models.generate_content(model=m_name, contents=prompt)
                if res and res.text:
                    break
            except Exception as err:
                last_err = err
                time.sleep(1.5 + attempt)
        if res is None or not res.text:
            raise last_err
        txt = res.text.strip()
        sc, fb = 0.0, txt
        for line in txt.splitlines():
            if ":" in line:
                k, _, v = line.partition(":")
                k, v = k.strip().upper(), v.strip()
                if k == "DIEM":
                    sc = min(float(max_s), max(0.0, float(v.replace(",", "."))))
                elif k == "NHANXET":
                    fb = v
        time.sleep(0.5)
        return sc, fb
    except Exception as e:
        return 0.0, f"Lỗi AI: {e}"

def parse_excel_exam(file):
    df = pd.read_excel(file).fillna("")
    df.columns = [str(c).strip() for c in df.columns]
    qs = []
    for _, r in df.iterrows():
        loai = str(r.get("Loai", "")).strip().upper()
        nd = str(r.get("CauHoi", "")).strip()
        if not nd:
            continue
        diem_val = float(r.get("Diem", 0.5) or 0.5)
        if loai == "TN":
            qs.append({"type": "TN", "text": nd, "score": diem_val, "options": {"A": str(r.get("A", "")), "B": str(r.get("B", "")), "C": str(r.get("C", "")), "D": str(r.get("D", ""))}, "correct": str(r.get("DapAn", "A")).strip().upper()})
        elif loai in ["DS", "ĐS", "DUNG SAI", "ĐÚNG SAI", "ĐÚNG/SAI"]:
            raw_da = str(r.get("DapAn", "Đúng,Đúng,Đúng,Đúng")).replace(";", ",")
            al = []
            for x in raw_da.split(","):
                val = x.strip().capitalize()
                if val in ["Đ", "D", "Dung", "Đúng"]:
                    al.append("Đúng")
                elif val in ["S", "Sai"]:
                    al.append("Sai")
                elif val:
                    al.append(val)
            while len(al) < 4:
                al.append("Đúng")
            a1, a2, a3, a4 = al[:4]
            qs.append({"type": "DS", "text": nd, "score": 1.0, "sub_questions": {"a": str(r.get("A", "")), "b": str(r.get("B", "")), "c": str(r.get("C", "")), "d": str(r.get("D", ""))}, "answers": {"a": a1, "b": a2, "c": a3, "d": a4}})
        elif loai in ["GD", "GHÉP ĐÔI", "GHEP DOI"]:
            lefts = [str(r.get("A", "")).strip(), str(r.get("B", "")).strip(), str(r.get("C", "")).strip(), str(r.get("D", "")).strip()]
            rights = [x.strip() for x in str(r.get("DapAn", "")).split("|")]
            while len(rights) < 4:
                rights.append("")
            pairs = []
            for idx_p in range(4):
                if lefts[idx_p] or rights[idx_p]:
                    pairs.append({"left": lefts[idx_p], "right": rights[idx_p]})
            qs.append({"type": "GD", "text": nd, "score": diem_val, "pairs": pairs})
        elif loai in ["DK", "ĐIỀN KHUYẾT", "DIEN KHUYET"]:
            blanks = [x.strip() for x in str(r.get("DapAn", "")).replace(";", ",").split(",") if x.strip()]
            qs.append({"type": "DK", "text": nd, "score": diem_val, "blanks": blanks})
        elif loai in ["TLN", "TRẢ LỜI NGẮN", "TRA LOI NGAN"]:
            qs.append({"type": "TLN", "text": nd, "score": diem_val, "answer": str(r.get("DapAn", "")).strip()})
        elif loai == "TL":
            qs.append({"type": "TL", "text": nd, "score": float(r.get("Diem", 2.0) or 2.0), "rubric": str(r.get("DapAn", ""))})
    return qs


def create_pdf_report(row_data):
    pdf = FPDF()
    pdf.add_page()
    font_candidates = [
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "DejaVuSans.ttf"
    ]
    has_viet_font = False
    for f_path in font_candidates:
        if os.path.exists(f_path) and os.path.getsize(f_path) > 50000:
            try:
                pdf.add_font("VietFont", "", f_path)
                pdf.set_font("VietFont", size=12)
                has_viet_font = True
                break
            except Exception:
                continue

    def safe_txt(s):
        s = str(s)
        if has_viet_font:
            return s
        s = s.replace("đ", "d").replace("Đ", "D")
        return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii")

    if not has_viet_font:
        pdf.set_font("helvetica", size=12)

    pdf.cell(0, 10, safe_txt("PHIẾU BÀI LÀM VÀ KẾT QUẢ KIỂM TRA"), new_x="LMARGIN", new_y="NEXT", align="C")
    pdf.ln(4)
    pdf.cell(0, 8, safe_txt(f"Họ và tên: {row_data.get('HoTen', '')} | Lớp: {row_data.get('Lop', '')} (Khối {row_data.get('Khoi', '')})"), new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 8, safe_txt(f"Môn: {row_data.get('Mon', '')} | Bài kiểm tra: {row_data.get('TenDe', '')}"), new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 8, safe_txt(f"Điểm TN: {row_data.get('DiemTN', 0)}đ | Điểm TL: {row_data.get('DiemTL', 0)}đ | Trừ: -{row_data.get('DiemTru', 0)}đ"), new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 10, safe_txt(f"TỔNG ĐIỂM: {row_data.get('TongDiem', 0)} ĐIỂM"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.multi_cell(0, 7, safe_txt(f"Nhận xét & Ghi chú:\n{row_data.get('NhanXetAI', '')}"))
    pdf.ln(4)
    pdf.multi_cell(0, 7, safe_txt(f"CHI TIẾT BÀI LÀM:\n{row_data.get('ChiTietBaiLam', '')}"))
    return bytes(pdf.output())
def render_exam_creator(creator_name, allowed_subjects=None, key_prefix="adm"):
    c1, c2, c3, c4 = st.columns([1, 2.2, 3, 1])
    khoi_sel = c1.selectbox("Khối lớp:", ["6", "7", "8", "9", "10", "11", "12"], key=f"{key_prefix}_khoi")
    
    # Tự động tổng hợp danh sách môn học chuẩn hóa từ bảng Giáo viên
    if allowed_subjects:
        ds_mon_chuan = sorted(list(set([m.strip() for m in allowed_subjects if m.strip()])))
    else:
        df_gv_mon = load_df("teachers", ["MonDay"])
        mon_set = set()
        for raw_m in df_gv_mon["MonDay"]:
            for m_item in str(raw_m).split(","):
                if m_item.strip():
                    mon_set.add(m_item.strip())
        ds_mon_chuan = sorted(list(mon_set))

    if ds_mon_chuan:
        mon_sel = c2.selectbox("Môn học:", ds_mon_chuan, key=f"{key_prefix}_mon")
    else:
        c2.warning("Chưa có môn học nào!")
        mon_sel = ""

    ex_name = c3.text_input("Tên bài kiểm tra:", key=f"{key_prefix}_tende").strip()
    ex_time = c4.number_input("Phút:", 1, 180, 15, key=f"{key_prefix}_time")


    state_q_key = f"{key_prefix}_tmp_q"
    if state_q_key not in st.session_state:
        st.session_state[state_q_key] = []

    with st.expander("📂 Nạp nhanh đề & đáp án từ file Excel (.xlsx)", expanded=True):
        mau_df = pd.DataFrame([
            {"Loai": "TN", "CauHoi": "Câu trắc nghiệm 4 lựa chọn?", "Diem": 0.25, "A": "ĐA A", "B": "ĐA B", "C": "ĐA C", "D": "ĐA D", "DapAn": "A"},
            {"Loai": "DS", "CauHoi": "Câu hỏi Đúng/Sai:", "Diem": 1.0, "A": "Ý a", "B": "Ý b", "C": "Ý c", "D": "Ý d", "DapAn": "Đúng,Sai,Đúng,Sai"},
            {"Loai": "GD", "CauHoi": "Ghép cột A với cột B tương ứng:", "Diem": 1.0, "A": "Vế trái 1", "B": "Vế trái 2", "C": "Vế trái 3", "D": "Vế trái 4", "DapAn": "Vế phải 1 | Vế phải 2 | Vế phải 3 | Vế phải 4"},
            {"Loai": "DK", "CauHoi": "Điền từ vào chỗ trống: Thủ đô Việt Nam là ___ và nằm ở miền ___.", "Diem": 0.5, "A": "", "B": "", "C": "", "D": "", "DapAn": "Hà Nội, Bắc"},
            {"Loai": "TLN", "CauHoi": "1 byte bằng bao nhiêu bit?", "Diem": 0.5, "A": "", "B": "", "C": "", "D": "", "DapAn": "8; 8 bit"},
            {"Loai": "TL", "CauHoi": "Nêu cảm nhận của em...", "Diem": 2.0, "A": "", "B": "", "C": "", "D": "", "DapAn": "Tiêu chí chấm AI"}
        ])
        buf = io.BytesIO()
        mau_df.to_excel(buf, index=False)
        st.download_button("📥 Tải file Excel mẫu chuẩn (Đủ 6 dạng câu)", buf.getvalue(), "Mau_De_Thi_6_Dang.xlsx", key=f"{key_prefix}_dl_mau")
        up_file = st.file_uploader("Chọn file Excel (.xlsx):", type=["xlsx"], key=f"{key_prefix}_up")
        if up_file and st.button("⬆️ Nạp câu hỏi từ file", key=f"{key_prefix}_btn_up"):
            st.session_state[state_q_key].extend(parse_excel_exam(up_file))
            st.success(f"Đã nạp thành công! Tổng số câu hiện tại: {len(st.session_state[state_q_key])}")

    ds_dang_cau = [
        "Trắc nghiệm 4 lựa chọn",
        "Trắc nghiệm Đúng/Sai (4 ý)",
        "Ghép đôi (Nối cột)",
        "Điền khuyết",
        "Trả lời ngắn",
        "Tự luận (AI chấm)"
    ]
    qt = st.selectbox("Hoặc thêm thủ công từng câu:", ds_dang_cau, key=f"{key_prefix}_qt")
    qtxt = st.text_area("Nội dung câu hỏi (Với Điền khuyết, dùng dấu ___ cho mỗi chỗ trống):", key=f"{key_prefix}_qtxt")

    if qt == "Trắc nghiệm 4 lựa chọn":
        qsc = st.number_input("Điểm:", 0.1, 10.0, 0.25, 0.05, key=f"{key_prefix}_qsc_tn")
        ca, cb = st.columns(2)
        oa, ob = ca.text_input("A:", key=f"{key_prefix}_oa"), cb.text_input("B:", key=f"{key_prefix}_ob")
        oc, od = ca.text_input("C:", key=f"{key_prefix}_oc"), cb.text_input("D:", key=f"{key_prefix}_od")
        cr = st.selectbox("Đáp án đúng:", ["A", "B", "C", "D"], key=f"{key_prefix}_cr")
        if st.button("➕ Thêm TN", key=f"{key_prefix}_add_tn") and qtxt:
            st.session_state[state_q_key].append({"type": "TN", "text": qtxt, "score": qsc, "options": {"A": oa, "B": ob, "C": oc, "D": od}, "correct": cr})
            st.success("Đã thêm câu Trắc nghiệm!")

    elif qt == "Trắc nghiệm Đúng/Sai (4 ý)":
        subs, ans_ds = {}, {}
        for k in ["a", "b", "c", "d"]:
            c_1, c_2 = st.columns([3, 1])
            subs[k] = c_1.text_input(f"Ý {k}):", key=f"{key_prefix}_nds_{k}")
            ans_ds[k] = c_2.selectbox(f"Đáp án {k}):", ["Đúng", "Sai"], key=f"{key_prefix}_nda_{k}")
        if st.button("➕ Thêm Đ/S", key=f"{key_prefix}_add_ds") and qtxt:
            st.session_state[state_q_key].append({"type": "DS", "text": qtxt, "score": 1.0, "sub_questions": subs, "answers": ans_ds})
            st.success("Đã thêm câu Đúng/Sai!")

    elif qt == "Ghép đôi (Nối cột)":
        qsc = st.number_input("Tổng điểm câu ghép đôi:", 0.25, 10.0, 1.0, 0.25, key=f"{key_prefix}_qsc_gd")
        st.caption("Nhập 4 cặp nội dung tương ứng đúng (Khi thi hệ thống sẽ tự xáo trộn cột phải):")
        pairs_list = []
        for idx_p in range(1, 5):
            cg1, cg2 = st.columns(2)
            l_txt = cg1.text_input(f"Cột trái {idx_p}:", key=f"{key_prefix}_gdl_{idx_p}").strip()
            r_txt = cg2.text_input(f"Cột phải tương ứng {idx_p}:", key=f"{key_prefix}_gdr_{idx_p}").strip()
            if l_txt or r_txt:
                pairs_list.append({"left": l_txt, "right": r_txt})
        if st.button("➕ Thêm câu Ghép đôi", key=f"{key_prefix}_add_gd") and qtxt and len(pairs_list) >= 2:
            st.session_state[state_q_key].append({"type": "GD", "text": qtxt, "score": qsc, "pairs": pairs_list})
            st.success("Đã thêm câu Ghép đôi!")

    elif qt == "Điền khuyết":
        qsc = st.number_input("Tổng điểm câu điền khuyết:", 0.25, 10.0, 0.5, 0.25, key=f"{key_prefix}_qsc_dk")
        dk_ans = st.text_input("Đáp án cho các chỗ trống theo thứ tự (cách nhau bởi dấu phẩy):", placeholder="VD: Hà Nội, Bắc", key=f"{key_prefix}_dk_ans")
        if st.button("➕ Thêm câu Điền khuyết", key=f"{key_prefix}_add_dk") and qtxt and dk_ans:
            blanks = [x.strip() for x in dk_ans.replace(";", ",").split(",") if x.strip()]
            st.session_state[state_q_key].append({"type": "DK", "text": qtxt, "score": qsc, "blanks": blanks})
            st.success(f"Đã thêm câu Điền khuyết ({len(blanks)} chỗ trống)!")

    elif qt == "Trả lời ngắn":
        qsc = st.number_input("Điểm câu trả lời ngắn:", 0.25, 10.0, 0.5, 0.25, key=f"{key_prefix}_qsc_tln")
        tln_ans = st.text_input("Đáp án đúng (Nếu có nhiều cách viết đúng, ngăn cách bằng dấu ;):", placeholder="VD: 8; 8 bit", key=f"{key_prefix}_tln_ans")
        if st.button("➕ Thêm câu Trả lời ngắn", key=f"{key_prefix}_add_tln") and qtxt and tln_ans:
            st.session_state[state_q_key].append({"type": "TLN", "text": qtxt, "score": qsc, "answer": tln_ans.strip()})
            st.success("Đã thêm câu Trả lời ngắn!")

    else:
        qsc = st.number_input("Điểm tối đa:", 0.25, 10.0, 2.0, 0.25, key=f"{key_prefix}_qsc_tl")
        rb = st.text_area("Đáp án mẫu / Tiêu chí AI:", key=f"{key_prefix}_rb")
        if st.button("➕ Thêm Tự luận", key=f"{key_prefix}_add_tl") and qtxt:
            st.session_state[state_q_key].append({"type": "TL", "text": qtxt, "score": qsc, "rubric": rb})
            st.success("Đã thêm câu Tự luận!")

    st.info(f"Số câu hỏi trong đề đang soạn: **{len(st.session_state[state_q_key])} câu**")
    if st.button("💾 LƯU ĐỀ THI LÊN HỆ THỐNG", type="primary", key=f"{key_prefix}_save_ex"):
        if not mon_sel or not ex_name or not st.session_state[state_q_key]:
            st.error("Vui lòng nhập đầy đủ Môn học, Tên bài kiểm tra và ít nhất 1 câu hỏi!")
        else:
            ma_de = f"K{khoi_sel}_{mon_sel}_{ex_name}"
            save_exam_item(ma_de, khoi_sel, mon_sel, ex_name, creator_name, {"duration": int(ex_time), "questions": st.session_state[state_q_key]})
            st.session_state[state_q_key] = []
            st.success(f"Đã lưu đề '{ex_name}' (Khối {khoi_sel} - Môn {mon_sel})!")

def render_exam_editor(exams_dict, key_prefix="adm"):
    if not exams_dict:
        st.info("Chưa có đề thi nào để chỉnh sửa.")
        return
    edn = st.selectbox("Chọn đề cần sửa:", list(exams_dict.keys()), key=f"{key_prefix}_sel_sua")
    raw_ex = exams_dict[edn]
    new_dur = st.number_input("Thời gian làm bài (phút):", 1, 180, int(raw_ex.get("duration", 15)), key=f"{key_prefix}_dur_{edn}")
    if st.button("🗑️ Xóa đề thi này", key=f"{key_prefix}_del_ex"):
        get_db().table("exams").delete().eq("MaDe", edn).execute()
        st.rerun()
    up_q = []
    for i, q in enumerate(raw_ex.get("questions", [])):
        nt = st.text_area(f"Câu {i+1} ({q['type']}):", q["text"], key=f"{key_prefix}_t_{edn}_{i}")
        if q["type"] == "TN":
            ns = st.number_input(f"Điểm câu {i+1}:", 0.1, 10.0, float(q["score"]), 0.05, key=f"{key_prefix}_s_{edn}_{i}")
            ca, cb = st.columns(2)
            na, nb = ca.text_input("A:", q["options"]["A"], key=f"{key_prefix}_a_{edn}_{i}"), cb.text_input("B:", q["options"]["B"], key=f"{key_prefix}_b_{edn}_{i}")
            nc, nd = ca.text_input("C:", q["options"]["C"], key=f"{key_prefix}_c_{edn}_{i}"), cb.text_input("D:", q["options"]["D"], key=f"{key_prefix}_d_{edn}_{i}")
            ncr = st.selectbox("Đúng:", ["A", "B", "C", "D"], index=["A", "B", "C", "D"].index(q["correct"]), key=f"{key_prefix}_cr_{edn}_{i}")
            up_q.append({"type": "TN", "text": nt, "score": ns, "options": {"A": na, "B": nb, "C": nc, "D": nd}, "correct": ncr})
        elif q["type"] == "DS":
            nsubs, nans = {}, {}
            for k in ["a", "b", "c", "d"]:
                c_1, c_2 = st.columns([3, 1])
                nsubs[k] = c_1.text_input(f"Ý {k}):", q["sub_questions"][k], key=f"{key_prefix}_eds_{edn}_{i}_{k}")
                is_dung = any(x in str(q["answers"].get(k, "")).upper() for x in ["ĐÚNG", "DUNG", "TRUE"]) or str(q["answers"].get(k, "")).strip().upper() in ["Đ", "D"]
                nans[k] = c_2.selectbox(f"Đáp án {k}):", ["Đúng", "Sai"], index=0 if is_dung else 1, key=f"{key_prefix}_eda_{edn}_{i}_{k}")
            up_q.append({"type": "DS", "text": nt, "score": 1.0, "sub_questions": nsubs, "answers": nans})
        elif q["type"] == "GD":
            ns = st.number_input(f"Điểm câu {i+1}:", 0.1, 10.0, float(q["score"]), 0.1, key=f"{key_prefix}_s_{edn}_{i}")
            new_pairs = []
            for idx_p, pr in enumerate(q.get("pairs", [])):
                cg1, cg2 = st.columns(2)
                nl = cg1.text_input(f"Trái {idx_p+1}:", pr.get("left", ""), key=f"{key_prefix}_gdl_{edn}_{i}_{idx_p}")
                nr = cg2.text_input(f"Phải {idx_p+1}:", pr.get("right", ""), key=f"{key_prefix}_gdr_{edn}_{i}_{idx_p}")
                new_pairs.append({"left": nl, "right": nr})
            up_q.append({"type": "GD", "text": nt, "score": ns, "pairs": new_pairs})
        elif q["type"] == "DK":
            ns = st.number_input(f"Điểm câu {i+1}:", 0.1, 10.0, float(q["score"]), 0.1, key=f"{key_prefix}_s_{edn}_{i}")
            nb_str = st.text_input("Các đáp án điền khuyết (cách nhau dấu phẩy):", ", ".join(q.get("blanks", [])), key=f"{key_prefix}_dk_{edn}_{i}")
            up_q.append({"type": "DK", "text": nt, "score": ns, "blanks": [x.strip() for x in nb_str.split(",") if x.strip()]})
        elif q["type"] == "TLN":
            ns = st.number_input(f"Điểm câu {i+1}:", 0.1, 10.0, float(q["score"]), 0.1, key=f"{key_prefix}_s_{edn}_{i}")
            na_str = st.text_input("Đáp án trả lời ngắn:", q.get("answer", ""), key=f"{key_prefix}_tln_{edn}_{i}")
            up_q.append({"type": "TLN", "text": nt, "score": ns, "answer": na_str.strip()})
        else:
            ns = st.number_input(f"Điểm câu {i+1}:", 0.25, 10.0, float(q["score"]), 0.25, key=f"{key_prefix}_s_{edn}_{i}")
            nrb = st.text_area("Tiêu chí AI:", q.get("rubric", ""), key=f"{key_prefix}_rb_{edn}_{i}")
            up_q.append({"type": "TL", "text": nt, "score": ns, "rubric": nrb})
    if st.button("💾 LƯU THAY ĐỔI ĐỀ", type="primary", key=f"{key_prefix}_save_ed"):
        save_exam_item(edn, raw_ex["khoi"], raw_ex["mon"], raw_ex["tende"], raw_ex["nguoitao"], {"duration": int(new_dur), "questions": up_q})
        st.success("Đã cập nhật đề thi!")

st.sidebar.title("🏫 Hệ Thống Thi Trực Tuyến")
st.sidebar.title("Xây dựng và phát triển bởi Hồ Đức Minh")
role = st.sidebar.radio("Chọn vai trò truy cập:", ["Học sinh làm bài", "Giáo viên bộ môn", "Quản trị viên"])

st.sidebar.divider()
st.sidebar.markdown("**📱 Quét mã QR vào phòng thi:**")
qr_img = qrcode.make("https://streamlit.app")
buf_qr = io.BytesIO()
qr_img.save(buf_qr, format="PNG")
st.sidebar.image(buf_qr.getvalue(), caption="Dùng Camera hoặc Zalo để quét", use_container_width=True)
if role == "Quản trị viên":
    if "admin_auth" not in st.session_state:
        st.session_state.admin_auth = False

    if not st.session_state.admin_auth:
        st.title("🛡️ Đăng Nhập Quản Trị Viên")
        adm_pass = st.text_input("Nhập mật khẩu Quản trị:", type="password")
        if st.button("🔓 Đăng nhập Quản trị", type="primary"):
            real_adm = str(st.secrets.get("ADMIN_PASSWORD", st.secrets.get("TEACHER_PASSWORD", "admin123"))).strip()
            if adm_pass.strip() == real_adm:
                st.session_state.admin_auth = True
                st.rerun()
            else:
                st.error("❌ Mật khẩu Quản trị không chính xác!")
    else:
        c_top1, c_top2 = st.columns([4, 1])
        c_top1.title("🛡️ Bảng Điều Khiển Quản Trị Toàn Trường")
        if c_top2.button("🔒 Đăng xuất"):
            st.session_state.admin_auth = False
            st.rerun()

        t_hs, t_gv, t_de, t_sua, t_diem = st.tabs([
            "1. Lớp & Học sinh", "2. Giáo viên", "3. Nạp Đề Thi", "4. Sửa Đề Thi", "5. Bảng Điểm & PDF"
        ])

        with t_hs:
            st.subheader("➕ Thêm Lớp & Danh Sách Học Sinh")
            
            def handle_save_class_admin():
                k_val = st.session_state.get("adm_k", "6")
                l_val = st.session_state.get("adm_l", "").strip()
                mk_val = st.session_state.get("adm_mk", "123456").strip() or "123456"
                ds_val = st.session_state.get("adm_ds", "").strip()
                if l_val and ds_val:
                    df_old = load_df("students", ["Khoi", "Lop", "HoTen", "MatKhau"])
                    names = [n.strip() for n in ds_val.split("\n") if n.strip()]
                    df_new = pd.DataFrame({
                        "Khoi": [k_val] * len(names),
                        "Lop": [l_val] * len(names),
                        "HoTen": names,
                        "MatKhau": [mk_val] * len(names)
                    })
                    save_df("students", pd.concat([df_old, df_new], ignore_index=True))
                    st.session_state["adm_l"] = ""
                    st.session_state["adm_ds"] = ""
                    st.session_state["adm_msg"] = f"Đã thêm {len(names)} học sinh vào lớp {l_val} (Khối {k_val})!"

            c1, c2, c3 = st.columns(3)
            c1.selectbox("Chọn Khối:", ["6", "7", "8", "9", "10", "11", "12"], key="adm_k")
            c2.text_input("Tên Lớp (VD: 6A, 7B):", key="adm_l")
            c3.text_input("Mật khẩu khởi tạo:", value="123456", key="adm_mk")
            st.text_area("Danh sách họ tên học sinh (mỗi em 1 dòng):", key="adm_ds")
            st.button("💾 Lưu danh sách lớp", type="primary", on_click=handle_save_class_admin)

            if st.session_state.get("adm_msg"):
                st.success(st.session_state["adm_msg"])
                st.session_state["adm_msg"] = ""


            st.divider()
            df_all_s = load_df("students", ["Khoi", "Lop", "HoTen", "MatKhau"])
            if not df_all_s.empty:
                lop_sel = st.selectbox("Chọn lớp cần quản lý / sửa / reset mật khẩu:", sorted(df_all_s["Lop"].unique()))
                df_l = df_all_s[df_all_s["Lop"] == lop_sel].reset_index(drop=True)
                khoi_cua_lop = df_l["Khoi"].iloc[0] if not df_l.empty else "6"
                cr1, cr2 = st.columns([3, 1])
                mk_rst = cr1.text_input("Mật khẩu mới Reset cả lớp:", value="123456", key=f"rst_s_{lop_sel}")
                if cr2.button("🔄 Reset MK cả lớp"):
                    df_all_s.loc[df_all_s["Lop"] == lop_sel, "MatKhau"] = mk_rst.strip()
                    save_df("students", df_all_s)
                    st.success(f"Đã đặt lại mật khẩu lớp {lop_sel} thành '{mk_rst}'!")
                    st.rerun()

                ed_s = st.data_editor(df_l[["HoTen", "MatKhau"]], num_rows="dynamic", use_container_width=True, key=f"ed_s_{lop_sel}")
                b1, b2 = st.columns(2)
                if b1.button("💾 Lưu thay đổi lớp", type="primary"):
                    df_o = df_all_s[df_all_s["Lop"] != lop_sel]
                    ed_clean = ed_s.dropna(subset=["HoTen"]).copy()
                    ed_clean["HoTen"] = ed_clean["HoTen"].astype(str).str.strip()
                    ed_clean = ed_clean[ed_clean["HoTen"] != ""]
                    ed_clean["MatKhau"] = ed_clean["MatKhau"].fillna("123456").astype(str).str.strip()
                    ed_clean["Khoi"] = khoi_cua_lop
                    ed_clean["Lop"] = lop_sel
                    save_df("students", pd.concat([df_o, ed_clean[["Khoi", "Lop", "HoTen", "MatKhau"]]], ignore_index=True))
                    st.success("Đã lưu cập nhật!")
                    st.rerun()
                if b2.button(f"🗑️ Xóa toàn bộ lớp {lop_sel}"):
                    save_df("students", df_all_s[df_all_s["Lop"] != lop_sel])
                    st.rerun()

        with t_gv:
            st.subheader("👩‍🏫 Quản Lý Tài Khoản Giáo Viên Bộ Môn")
            
            def handle_save_gv():
                tk = st.session_state.get("gv_tk", "").strip()
                ten = st.session_state.get("gv_ten", "").strip()
                mk = st.session_state.get("gv_mk", "123456").strip() or "123456"
                mon = st.session_state.get("gv_mon", "").strip()
                if tk and ten and mon:
                    df_gv = load_df("teachers", ["TaiKhoan", "HoTen", "MatKhau", "MonDay"])
                    df_gv = df_gv[df_gv["TaiKhoan"] != tk]
                    new_gv = pd.DataFrame([{"TaiKhoan": tk, "HoTen": ten, "MatKhau": mk, "MonDay": mon}])
                    save_df("teachers", pd.concat([df_gv, new_gv], ignore_index=True))
                    st.session_state["gv_tk"] = ""
                    st.session_state["gv_ten"] = ""
                    st.session_state["gv_mon"] = ""
                    st.session_state["gv_msg"] = f"Đã lưu tài khoản giáo viên {ten}!"

            cg1, cg2, cg3, cg4 = st.columns([2, 2.5, 1.8, 3.2])
            cg1.text_input("Tên đăng nhập:", key="gv_tk")
            cg2.text_input("Họ và tên GV:", key="gv_ten")
            cg3.text_input("Mật khẩu:", value="123456", key="gv_mk")
            cg4.text_input("Môn phụ trách (cách nhau dấu phẩy):", placeholder="VD: Tin học, Toán", key="gv_mon")
            
            st.button("➕ Thêm / Cập nhật Giáo viên", type="primary", on_click=handle_save_gv)
            if st.session_state.get("gv_msg"):
                st.success(st.session_state["gv_msg"])
                st.session_state["gv_msg"] = ""


            st.divider()
            df_gv_all = load_df("teachers", ["TaiKhoan", "HoTen", "MatKhau", "MonDay"])
            if not df_gv_all.empty:
                st.caption("Chỉnh sửa trực tiếp họ tên, mật khẩu hoặc môn dạy của giáo viên trong bảng dưới:")
                ed_gv = st.data_editor(df_gv_all, num_rows="dynamic", use_container_width=True, key="ed_gv_tbl")
                if st.button("💾 Lưu bảng Giáo viên"):
                    ed_gv_clean = ed_gv.dropna(subset=["TaiKhoan"]).copy()
                    ed_gv_clean = ed_gv_clean[ed_gv_clean["TaiKhoan"].astype(str).str.strip() != ""]
                    save_df("teachers", ed_gv_clean[["TaiKhoan", "HoTen", "MatKhau", "MonDay"]])
                    st.success("Đã cập nhật danh sách giáo viên!")
                    st.rerun()
        with t_de:
            st.subheader("📝 Nạp & Tạo Đề Kiểm Tra (Quyền Quản Trị)")
            render_exam_creator("Quản trị viên", allowed_subjects=None, key_prefix="adm")

        with t_sua:
            st.subheader("✏️ Chỉnh Sửa / Xóa Đề Kiểm Tra")
            render_exam_editor(load_exams(), key_prefix="adm")

            if exams:
                edn = st.selectbox("Chọn đề cần sửa:", list(exams.keys()), key="adm_sel_sua")
                raw_ex = exams[edn]
                cur_dur = int(raw_ex.get("duration", 15))
                cur_qs = raw_ex.get("questions", [])
                new_dur = st.number_input("Thời gian làm bài (phút):", 1, 180, cur_dur, key=f"adm_dur_{edn}")
                if st.button("🗑️ Xóa đề thi này", key="adm_del_ex"):
                    get_db().table("exams").delete().eq("MaDe", edn).execute()
                    st.rerun()
                up_q = []
                for i, q in enumerate(cur_qs):
                    nt = st.text_area(f"Câu {i+1} ({q['type']}):", q["text"], key=f"adm_t_{edn}_{i}")
                    if q["type"] == "TN":
                        ns = st.number_input(f"Điểm câu {i+1}:", 0.1, 10.0, float(q["score"]), 0.05, key=f"adm_s_{edn}_{i}")
                        ca, cb = st.columns(2)
                        na, nb = ca.text_input("A:", q["options"]["A"], key=f"adm_a_{edn}_{i}"), cb.text_input("B:", q["options"]["B"], key=f"adm_b_{edn}_{i}")
                        nc, nd = ca.text_input("C:", q["options"]["C"], key=f"adm_c_{edn}_{i}"), cb.text_input("D:", q["options"]["D"], key=f"adm_d_{edn}_{i}")
                        ncr = st.selectbox("Đúng:", ["A", "B", "C", "D"], index=["A", "B", "C", "D"].index(q["correct"]), key=f"adm_cr_{edn}_{i}")
                        up_q.append({"type": "TN", "text": nt, "score": ns, "options": {"A": na, "B": nb, "C": nc, "D": nd}, "correct": ncr})
                    elif q["type"] == "DS":
                        nsubs, nans = {}, {}
                        for k in ["a", "b", "c", "d"]:
                            c_1, c_2 = st.columns([3, 1])
                            nsubs[k] = c_1.text_input(f"Ý {k}):", q["sub_questions"][k], key=f"adm_eds_{edn}_{i}_{k}")
                            is_dung = any(x in str(q["answers"].get(k, "")).upper() for x in ["ĐÚNG", "DUNG", "TRUE"]) or str(q["answers"].get(k, "")).strip().upper() in ["Đ", "D"]
                            nans[k] = c_2.selectbox(f"Đáp án {k}):", ["Đúng", "Sai"], index=0 if is_dung else 1, key=f"adm_eda_{edn}_{i}_{k}")
                        up_q.append({"type": "DS", "text": nt, "score": 1.0, "sub_questions": nsubs, "answers": nans})
                    else:
                        ns = st.number_input(f"Điểm câu {i+1}:", 0.25, 10.0, float(q["score"]), 0.25, key=f"adm_s_{edn}_{i}")
                        nrb = st.text_area("Tiêu chí AI:", q.get("rubric", ""), key=f"adm_rb_{edn}_{i}")
                        up_q.append({"type": "TL", "text": nt, "score": ns, "rubric": nrb})
                if st.button("💾 LƯU THAY ĐỔI ĐỀ", type="primary", key="adm_save_edit"):
                    save_exam_item(edn, raw_ex["khoi"], raw_ex["mon"], raw_ex["tende"], raw_ex["nguoitao"], {"duration": int(new_dur), "questions": up_q})
                    st.success("Đã cập nhật đề thi!")

        with t_diem:
            st.subheader("📊 Bảng Điểm Toàn Trường, Xuất PDF & Chấm Lại AI")
            df_r = load_df("results", ["Khoi", "Lop", "HoTen", "Mon", "TenDe", "DiemTN", "DiemTL", "DiemTru", "TongDiem", "NhanXetAI", "ChiTietBaiLam"])
            if df_r.empty:
                st.info("Chưa có dữ liệu điểm nào.")
            else:
                f1, f2, f3, f4 = st.columns(4)
                fk = f1.selectbox("Khối:", ["Tất cả"] + sorted(df_r["Khoi"].unique().tolist()), key="adm_fk")
                fl = f2.selectbox("Lớp:", ["Tất cả"] + sorted(df_r["Lop"].unique().tolist()), key="adm_fl")
                fm = f3.selectbox("Môn:", ["Tất cả"] + sorted(df_r["Mon"].unique().tolist()), key="adm_fm")
                fd = f4.selectbox("Đề:", ["Tất cả"] + sorted(df_r["TenDe"].unique().tolist()), key="adm_fd")
                df_v = df_r.copy()
                if fk != "Tất cả": df_v = df_v[df_v["Khoi"] == fk]
                if fl != "Tất cả": df_v = df_v[df_v["Lop"] == fl]
                if fm != "Tất cả": df_v = df_v[df_v["Mon"] == fm]
                if fd != "Tất cả": df_v = df_v[df_v["TenDe"] == fd]

                st.dataframe(df_v.drop(columns=["ChiTietBaiLam"], errors="ignore"), use_container_width=True)
                b_1, b_2, b_3 = st.columns(3)
                b_1.download_button("📥 Tải Excel", df_v.drop(columns=["ChiTietBaiLam"], errors="ignore").to_csv(index=False).encode("utf-8-sig"), "BangDiem_ToanTruong.csv", "text/csv")
                if b_2.button("🧹 Xóa bài nộp trùng lặp"):
                    df_dedup = df_r.drop_duplicates(subset=["Lop", "HoTen", "Mon", "TenDe"], keep="first").reset_index(drop=True)
                    if len(df_r) > len(df_dedup):
                        save_df("results", df_dedup)
                        st.rerun()
                if b_3.button("🔄 Chấm lại các bài lỗi AI", type="primary"):
                    exams_db = load_exams()
                    so_sua = 0
                    with st.spinner("Đang chấm lại các câu lỗi AI..."):
                        for idx, row in df_v.iterrows():
                            if "Lỗi AI" in str(row["NhanXetAI"]):
                                ma_de_tim = f"K{row['Khoi']}_{row['Mon']}_{row['TenDe']}"
                                if ma_de_tim not in exams_db: continue
                                qs_ex = exams_db[ma_de_tim].get("questions", [])
                                blocks = str(row["ChiTietBaiLam"]).split("\n\n")
                                new_fbs, new_ct, d_tl_moi = [], [], 0.0
                                for i, q in enumerate(qs_ex):
                                    blk = blocks[i] if i < len(blocks) else ""
                                    if q["type"] == "TL":
                                        bai_hs = blk.partition("): ")[2].partition("\nAI:")[0] if "): " in blk else ""
                                        sc, fb = grade_ai(q["text"], q["rubric"], q["score"], bai_hs)
                                        d_tl_moi += sc
                                        new_fbs.append(f"Câu {i+1}: {fb} ({sc}đ)")
                                        new_ct.append(f"Câu {i+1} (TL - {sc}đ): {bai_hs}\nAI: {fb}")
                                    else:
                                        new_ct.append(blk)
                                d_tn_cu, d_tru_cu = float(row["DiemTN"] or 0), float(row["DiemTru"] or 0)
                                if d_tru_cu > 0: new_fbs.insert(0, f"Thoát màn hình {int(d_tru_cu/2)} lần (-{d_tru_cu}đ)")
                                df_r.at[idx, "DiemTL"] = str(round(d_tl_moi, 2))
                                df_r.at[idx, "TongDiem"] = str(max(0.0, round(d_tn_cu + d_tl_moi - d_tru_cu, 2)))
                                df_r.at[idx, "NhanXetAI"] = " | ".join(new_fbs)
                                df_r.at[idx, "ChiTietBaiLam"] = "\n\n".join(new_ct)
                                so_sua += 1
                    if so_sua > 0:
                        save_df("results", df_r)
                        st.success(f"Đã chấm lại {so_sua} bài!")
                        st.rerun()

                if not df_v.empty:
                    st.divider()
                    ds_chon = [f"{idx} - {r['HoTen']} ({r['Lop']} - {r['Mon']} - {r['TenDe']})" for idx, r in df_v.iterrows()]
                    mc = st.selectbox("Chọn bài làm:", ds_chon, key="adm_mc")
                    idx_sel = int(list(mc.split(" - ")).pop(0))
                    rhs = df_v.loc[idx_sel].to_dict()
                    ca1, ca2, ca3 = st.columns(3)
                    ca1.download_button("📄 Tải PDF bài này", create_pdf_report(rhs), f"BaiLam_{rhs['HoTen']}.pdf", "application/pdf")
                    if ca2.button("🗑️ Xóa bài làm này"):
                        save_df("results", df_r.drop(index=idx_sel).reset_index(drop=True))
                        st.rerun()
                    zip_name = f"PDF_{fk}_{fl}_{fm}.zip".replace(" ", "_")
                    if ca3.button(f"📦 Đóng gói {len(df_v)} PDF"):
                        zbuf = io.BytesIO()
                        with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
                            for stt, (_, r_it) in enumerate(df_v.iterrows(), 1):
                                zf.writestr(f"{stt}_{r_it['Lop']}_{r_it['HoTen']}.pdf".replace(" ", "_"), create_pdf_report(r_it.to_dict()))
                        st.session_state["adm_zip"] = zbuf.getvalue()
                    if st.session_state.get("adm_zip"):
                        st.download_button("📥 Tải gói ZIP toàn bộ PDF", st.session_state["adm_zip"], zip_name, "application/zip", type="primary")
elif role == "Giáo viên bộ môn":
    if "gv_logged_in" not in st.session_state:
        st.session_state.gv_logged_in = False

    if not st.session_state.gv_logged_in:
        st.title("👩‍🏫 Đăng Nhập Giáo Viên Bộ Môn")
        df_gv = load_df("teachers", ["TaiKhoan", "HoTen", "MatKhau", "MonDay"])
        if df_gv.empty:
            st.warning("Chưa có tài khoản giáo viên nào. Vui lòng liên hệ Quản trị viên để cấp tài khoản.")
        else:
            c1, c2 = st.columns(2)
            sel_tk = c1.selectbox("Chọn tài khoản Giáo viên:", df_gv["TaiKhoan"].tolist(), format_func=lambda x: f"{x} - {df_gv[df_gv['TaiKhoan']==x]['HoTen'].values[0]}")
            in_gv_pass = c2.text_input("Nhập mật khẩu:", type="password")
            if st.button("🔓 Đăng nhập", type="primary"):
                row_gv = df_gv[df_gv["TaiKhoan"] == sel_tk].iloc[0]
                if in_gv_pass.strip() == str(row_gv["MatKhau"]).strip():
                    st.session_state.gv_logged_in = True
                    st.session_state.gv_info = row_gv.to_dict()
                    st.rerun()
                else:
                    st.error("❌ Mật khẩu không chính xác!")
    else:
        gv = st.session_state.gv_info
        mon_list = [m.strip() for m in str(gv["MonDay"]).split(",") if m.strip()]
        cg1, cg2 = st.columns([4, 1])
        cg1.title(f"👩‍🏫 GV: {gv['HoTen']} (Môn: {', '.join(mon_list)})")
        if cg2.button("🚪 Đăng xuất"):
            st.session_state.gv_logged_in = False
            st.rerun()

        gt1, gt2, gt3 = st.tabs(["1. Ra Đề Theo Khối & Môn", "2. Sửa Đề Của Tôi", "3. Bảng Điểm Môn Dạy"])
        with gt1:
            render_exam_creator(gv["HoTen"], allowed_subjects=mon_list, key_prefix="gv")

        with gt2:
            exams = load_exams()
            my_exams = {k: v for k, v in exams.items() if v.get("mon") in mon_list}
            render_exam_editor(my_exams, key_prefix="gv")

            if my_exams:
                edn = st.selectbox("Chọn đề sửa:", list(my_exams.keys()), key="gv_sel_sua")
                raw_ex = my_exams[edn]
                new_dur = st.number_input("Thời gian (phút):", 1, 180, int(raw_ex.get("duration", 15)), key=f"gv_dur_{edn}")
                if st.button("🗑️ Xóa đề này", key="gv_del_ex"):
                    get_db().table("exams").delete().eq("MaDe", edn).execute()
                    st.rerun()
                up_q = []
                for i, q in enumerate(raw_ex.get("questions", [])):
                    nt = st.text_area(f"Câu {i+1}:", q["text"], key=f"gv_t_{edn}_{i}")
                    if q["type"] == "TN":
                        ns = st.number_input(f"Điểm {i+1}:", 0.1, 10.0, float(q["score"]), 0.05, key=f"gv_s_{edn}_{i}")
                        ca, cb = st.columns(2)
                        na, nb = ca.text_input("A:", q["options"]["A"], key=f"gv_a_{edn}_{i}"), cb.text_input("B:", q["options"]["B"], key=f"gv_b_{edn}_{i}")
                        nc, nd = ca.text_input("C:", q["options"]["C"], key=f"gv_c_{edn}_{i}"), cb.text_input("D:", q["options"]["D"], key=f"gv_d_{edn}_{i}")
                        ncr = st.selectbox("Đúng:", ["A", "B", "C", "D"], index=["A", "B", "C", "D"].index(q["correct"]), key=f"gv_cr_{edn}_{i}")
                        up_q.append({"type": "TN", "text": nt, "score": ns, "options": {"A": na, "B": nb, "C": nc, "D": nd}, "correct": ncr})
                    elif q["type"] == "DS":
                        nsubs, nans = {}, {}
                        for k in ["a", "b", "c", "d"]:
                            c_1, c_2 = st.columns([3, 1])
                            nsubs[k] = c_1.text_input(f"Ý {k}):", q["sub_questions"][k], key=f"gv_eds_{edn}_{i}_{k}")
                            is_dung = any(x in str(q["answers"].get(k, "")).upper() for x in ["ĐÚNG", "DUNG", "TRUE"]) or str(q["answers"].get(k, "")).strip().upper() in ["Đ", "D"]
                            nans[k] = c_2.selectbox(f"Đáp án {k}):", ["Đúng", "Sai"], index=0 if is_dung else 1, key=f"gv_eda_{edn}_{i}_{k}")
                        up_q.append({"type": "DS", "text": nt, "score": 1.0, "sub_questions": nsubs, "answers": nans})
                    else:
                        ns = st.number_input(f"Điểm {i+1}:", 0.25, 10.0, float(q["score"]), 0.25, key=f"gv_s_{edn}_{i}")
                        nrb = st.text_area("Tiêu chí AI:", q.get("rubric", ""), key=f"gv_rb_{edn}_{i}")
                        up_q.append({"type": "TL", "text": nt, "score": ns, "rubric": nrb})
                if st.button("💾 LƯU THAY ĐỔI", type="primary", key="gv_save_ed"):
                    save_exam_item(edn, raw_ex["khoi"], raw_ex["mon"], raw_ex["tende"], raw_ex["nguoitao"], {"duration": int(new_dur), "questions": up_q})
                    st.success("Đã cập nhật đề thi!")

        with gt3:
            st.subheader("📊 Bảng Điểm Môn Dạy & Xuất Phiếu Bài Làm PDF")
            df_r = load_df("results", ["Khoi", "Lop", "HoTen", "Mon", "TenDe", "DiemTN", "DiemTL", "DiemTru", "TongDiem", "NhanXetAI", "ChiTietBaiLam"])
            df_gv_r = df_r[df_r["Mon"].isin(mon_list)]
            if df_gv_r.empty:
                st.info("Chưa có dữ liệu điểm thuộc môn học của bạn.")
            else:
                c1, c2 = st.columns(2)
                cl = c1.selectbox("Lớp:", ["Tất cả"] + sorted(df_gv_r["Lop"].unique().tolist()), key="gv_fl")
                cd = c2.selectbox("Đề:", ["Tất cả"] + sorted(df_gv_r["TenDe"].unique().tolist()), key="gv_fd")
                df_v = df_gv_r.copy()
                if cl != "Tất cả":
                    df_v = df_v[df_v["Lop"] == cl]
                if cd != "Tất cả":
                    df_v = df_v[df_v["TenDe"] == cd]

                st.dataframe(df_v.drop(columns=["ChiTietBaiLam"], errors="ignore"), use_container_width=True)
                st.download_button(
                    "📥 Tải Excel điểm môn dạy",
                    df_v.drop(columns=["ChiTietBaiLam"], errors="ignore").to_csv(index=False).encode("utf-8-sig"),
                    f"Diem_BoMon_{cl}_{cd}.csv".replace(" ", "_"),
                    "text/csv"
                )

                if not df_v.empty:
                    st.divider()
                    st.markdown("#### 📄 Xuất Phiếu Bài Làm PDF (Cá nhân & Hàng loạt)")
                    ds_chon = [f"{idx} - {r['HoTen']} ({r['Lop']} - {r['Mon']} - {r['TenDe']})" for idx, r in df_v.iterrows()]
                    mc = st.selectbox("Chọn học sinh cần xuất PDF:", ds_chon, key="gv_mc")
                    idx_sel = int(list(mc.split(" - ")).pop(0))
                    rhs = df_v.loc[idx_sel].to_dict()

                    ca1, ca2 = st.columns(2)
                    ca1.download_button(
                        "📄 Tải PDF bài làm của em này",
                        create_pdf_report(rhs),
                        f"BaiLam_{rhs['Lop']}_{rhs['HoTen']}.pdf".replace(" ", "_"),
                        "application/pdf"
                    )

                    gv_zip_name = f"PDF_BoMon_{cl}_{cd}.zip".replace(" ", "_").replace("/", "-")
                    if ca2.button(f"📦 Đóng gói {len(df_v)} file PDF đang lọc", key="gv_btn_zip"):
                        zbuf = io.BytesIO()
                        with zipfile.ZipFile(zbuf, "w", zipfile.ZIP_DEFLATED) as zf:
                            for stt, (_, r_it) in enumerate(df_v.iterrows(), 1):
                                safe_pdf = f"{stt}_{r_it['Lop']}_{r_it['HoTen']}_{r_it['TenDe']}.pdf".replace(" ", "_").replace("/", "-")
                                zf.writestr(safe_pdf, create_pdf_report(r_it.to_dict()))
                        st.session_state["gv_zip_data"] = zbuf.getvalue()
                        st.session_state["gv_zip_name"] = gv_zip_name

                    if st.session_state.get("gv_zip_data") and st.session_state.get("gv_zip_name") == gv_zip_name:
                        st.download_button(
                            f"📥 Tải xuống gói ZIP ({gv_zip_name})",
                            st.session_state["gv_zip_data"],
                            gv_zip_name,
                            "application/zip",
                            type="primary",
                            key="gv_dl_zip"
                        )

elif role == "Học sinh làm bài":
    st.title("✍️ Khu Vực Làm Bài Kiểm Tra")
    df_s = load_df("students", ["Khoi", "Lop", "HoTen", "MatKhau"])
    exams = load_exams()

    if df_s.empty or not exams:
        st.warning("Hệ thống chưa có danh sách lớp hoặc đề kiểm tra.")
    else:
        if "stu_logged_in" not in st.session_state:
            st.session_state.stu_logged_in = False

        if not st.session_state.stu_logged_in:
            st.subheader("🔐 Đăng nhập vào phòng thi")
            c1, c2, c3 = st.columns(3)

            ds_lop = ["-- Chọn Lớp --"] + sorted(df_s["Lop"].unique().tolist())
            sel_lop = c1.selectbox("1. Chọn Lớp:", ds_lop, key="stu_sel_lop")
            has_lop = (sel_lop != "-- Chọn Lớp --")

            if has_lop:
                ds_ten = ["-- Chọn Họ Tên --"] + df_s[df_s["Lop"] == sel_lop]["HoTen"].tolist()
            else:
                ds_ten = ["-- Vui lòng chọn lớp trước --"]
            sel_ten = c2.selectbox("2. Chọn Họ Tên:", ds_ten, disabled=not has_lop, key="stu_sel_ten")
            has_ten = has_lop and (sel_ten != "-- Chọn Họ Tên --")

            in_pass = c3.text_input("3. Nhập Mật khẩu:", type="password", disabled=not has_ten, key="stu_in_pass")

            if st.button("🔐 Đăng nhập phòng thi", type="primary", disabled=not has_ten):
                sub_s = df_s[(df_s["Lop"] == sel_lop) & (df_s["HoTen"] == sel_ten)]
                if not sub_s.empty:
                    real_p = str(list(sub_s["MatKhau"]).pop(0)).strip()
                    stu_khoi = str(list(sub_s["Khoi"]).pop(0)).strip()
                    if in_pass.strip() == real_p:
                        st.session_state.stu_logged_in = True
                        st.session_state.stu_khoi = stu_khoi
                        st.session_state.stu_lop = sel_lop
                        st.session_state.stu_ten = sel_ten
                        st.session_state.exam_started = False
                        st.rerun()
                    else:
                        st.error("❌ Mật khẩu không chính xác!")
        else:
            s_khoi, s_lop, s_ten = st.session_state.stu_khoi, st.session_state.stu_lop, st.session_state.stu_ten
            ci1, ci2 = st.columns([4, 1])
            ci1.success(f"👤 Học sinh: **{s_ten}** | Lớp: **{s_lop}** (Khối {s_khoi})")
            if ci2.button("🚪 Đăng xuất"):
                st.session_state.stu_logged_in = False
                st.session_state.exam_started = False
                st.rerun()

            df_r = load_df("results", ["Khoi", "Lop", "HoTen", "Mon", "TenDe", "DiemTN", "DiemTL", "DiemTru", "TongDiem", "NhanXetAI", "ChiTietBaiLam"])
            da_lam = set(zip(df_r[(df_r["Lop"] == s_lop) & (df_r["HoTen"] == s_ten)]["Mon"], df_r[(df_r["Lop"] == s_lop) & (df_r["HoTen"] == s_ten)]["TenDe"]))

            de_phu_hop = {}
            for ma_de, ex_val in exams.items():
                ex_khoi = str(ex_val.get("khoi", "")).strip()
                ex_mon = str(ex_val.get("mon", "")).strip()
                ex_tende = str(ex_val.get("tende", "")).strip()
                if ex_khoi == s_khoi and (ex_mon, ex_tende) not in da_lam:
                    de_phu_hop[f"[Môn {ex_mon}] {ex_tende}"] = ma_de

            if not de_phu_hop:
                st.info(f"🎉 Hiện không còn bài kiểm tra nào dành cho Khối {s_khoi} mà em chưa làm!")
            else:
                if not st.session_state.get("exam_started", False):
                    chon_nhan = st.selectbox("Chọn môn & bài kiểm tra:", list(de_phu_hop.keys()))
                    ma_de_chon = de_phu_hop[chon_nhan]
                    dur = int(exams[ma_de_chon].get("duration", 15))
                    st.warning(f"⚠️ Thời gian làm bài **{dur} phút**. Không thoát màn hình hoặc mở tab khác (trừ **2.0 điểm/lần** vi phạm)!")
                    if st.button("▶️ BẮT ĐẦU LÀM BÀI", type="primary"):
                        st.session_state.current_ma_de = ma_de_chon
                        st.session_state.exam_started = True
                        st.session_state.start_ts = int(time.time())
                        st.session_state.exam_submitted = False
                        st.session_state.confirm_submit = False
                        st.session_state.graded_done = False
                        st.rerun()
                else:
                    ma_de_chon = st.session_state.current_ma_de
                    raw_ex = exams[ma_de_chon]
                    s_mon, s_de = raw_ex["mon"], raw_ex["tende"]
                    dur = int(raw_ex.get("duration", 15))
                    qs = raw_ex.get("questions", [])
                    sid = str(st.session_state.get("start_ts", 0))
                    rem = max(0, dur * 60 - int(time.time() - st.session_state.start_ts))

                    html_code = """
                    <div style="background:#fff3cd; border:2px solid #ffc107; padding:10px; border-radius:8px; font-family:sans-serif;">
                        <div style="display:flex; justify-content:space-between;">
                            <b>⏳ Còn lại: <span id="timer" style="color:red;">--:--</span></b>
                            <b style="color:red;">🚨 Thoát màn hình: <span id="v_c">0</span> lần (-<span id="v_p">0</span>đ)</b>
                        </div>
                        <div id="wb" style="display:none; color:#721c24; margin-top:5px;">⚠️ Cảnh báo: Em vừa rời màn hình thi (-2đ)!</div>
                    </div>
                    <script>
                        const pW = window.parent, pD = pW.document, sk = 'v_SID_VAL';
                        let s = REM_VAL; pW._sub = false;
                        function sync() {
                            let v = parseInt(sessionStorage.getItem(sk) || '0');
                            document.getElementById('v_c').innerText = v;
                            document.getElementById('v_p').innerText = v * 2;
                            if (v > 0) document.getElementById('wb').style.display = 'block';
                            const inp = pD.querySelector('input[aria-label="V_TRACKER"]');
                            if (inp) {
                                Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set.call(inp, v.toString());
                                inp.dispatchEvent(new Event('input', { bubbles: true }));
                            }
                        }
                        if (pW._vh) pD.removeEventListener("visibilitychange", pW._vh);
                        pW._vh = function() {
                            if (pD.hidden && !pW._sub) {
                                sessionStorage.setItem(sk, parseInt(sessionStorage.getItem(sk) || '0') + 1);
                                sync();
                            }
                        };
                        pD.addEventListener("visibilitychange", pW._vh); sync();
                        setInterval(() => {
                            if (s > 0) s--;
                            let m = Math.floor(s/60), sc = s%60;
                            document.getElementById('timer').innerText = (m<10?'0':'')+m+':'+(sc<10?'0':'')+sc;
                            if (s === 0 && !pW._sub) {
                                pW._sub = true;
                                pD.querySelectorAll('button').forEach(b => { if (b.innerText.includes('NỘP BÀI')) b.click(); });
                            }
                        }, 1000);
                    </script>
                    """.replace("SID_VAL", sid).replace("REM_VAL", str(rem))
                    components.html(html_code, height=95)
                    v_str = st.text_input("V_TRACKER", value="0", label_visibility="collapsed")
                    st.markdown("<style>div[data-testid='stTextInput']:has(input[aria-label='V_TRACKER']){display:none !important;}</style>", unsafe_allow_html=True)

                    is_locked = st.session_state.get("exam_submitted", False)
                    confirm_step = st.session_state.get("confirm_submit", False)

                    with st.form("exam_form"):
                        st.subheader(f"📝 Môn: {s_mon} | Bài thi: {s_de}")
                        ans_map = {}
                        for i, q in enumerate(qs):
                            st.markdown(f"**Câu {i+1} ({q['score']}đ):** {q['text']}")
                            if q["type"] == "TN":
                                opts = [f"{k}. {v}" for k, v in q["options"].items()]
                                chon = st.radio("Chọn:", opts, key=f"q_{i}", index=None, disabled=is_locked)
                                ans_map[i] = list(chon.split(".")).pop(0) if chon else ""
                            elif q["type"] == "DS":
                                sa = {}
                                for k in ["a", "b", "c", "d"]:
                                    ct, cr = st.columns(2)
                                    ct.write(f"**{k})** {q['sub_questions'][k]}")
                                    sa[k] = cr.radio(f"{k}", ["Đúng", "Sai"], key=f"q_{i}_{k}", index=None, horizontal=True, label_visibility="collapsed", disabled=is_locked)
                                ans_map[i] = sa
                            elif q["type"] == "GD":
                                pairs = q.get("pairs", [])
                                right_opts = ["-- Chọn đáp án nối --"] + sorted([p["right"] for p in pairs if p.get("right")])
                                gd_ans = {}
                                for idx_p, pr in enumerate(pairs):
                                    cg1, cg2 = st.columns(2)
                                    cg1.write(f"**{idx_p+1}.** {pr['left']}")
                                    gd_ans[idx_p] = cg2.selectbox(f"Nối mục {idx_p+1}:", right_opts, key=f"q_{i}_gd_{idx_p}", label_visibility="collapsed", disabled=is_locked)
                                ans_map[i] = gd_ans
                            elif q["type"] == "DK":
                                blanks = q.get("blanks", [])
                                dk_ans = []
                                cols_dk = st.columns(max(1, len(blanks)))
                                for idx_b in range(len(blanks)):
                                    val_b = cols_dk[idx_b].text_input(f"Chỗ trống ({idx_b+1}):", key=f"q_{i}_dk_{idx_b}", disabled=is_locked)
                                    dk_ans.append(val_b)
                                ans_map[i] = dk_ans
                            elif q["type"] == "TLN":
                                ans_map[i] = st.text_input("Nhập câu trả lời ngắn:", key=f"q_{i}_tln", disabled=is_locked)
                            else:
                                ans_map[i] = st.text_area("Trả lời:", key=f"q_{i}", disabled=is_locked)

                        btn_label = "✅ ĐÃ NỘP BÀI" if is_locked else "🚀 NỘP BÀI & CHẤM ĐIỂM"
                        submitted = st.form_submit_button(btn_label, type="primary", disabled=is_locked)

                    if submitted and not is_locked:
                        st.session_state.confirm_submit = True
                        st.rerun()

                    if confirm_step and not is_locked:
                        st.warning("⚠️ **XÁC NHẬN NỘP BÀI:** Em có chắc chắn muốn nộp bài không? Sau khi xác nhận sẽ không thể sửa lại bài làm.")
                        col_cf1, col_cf2 = st.columns(2)
                        if col_cf1.button("✅ Xác nhận nộp bài", type="primary"):
                            st.session_state.confirm_submit = False
                            st.session_state.exam_submitted = True
                            st.rerun()
                        if col_cf2.button("❌ Hủy, quay lại làm tiếp"):
                            st.session_state.confirm_submit = False
                            st.rerun()

                    if is_locked and not st.session_state.get("graded_done", False):
                        components.html("<script>const pW=window.parent; pW._sub=true; if(pW._vh){pW.document.removeEventListener('visibilitychange', pW._vh);}</script>", height=0)
                        with st.spinner("Đang chấm điểm và lưu kết quả..."):
                            d_tn, d_tl, fbs, ct_list = 0.0, 0.0, [], []
                            b_ds = {0: 0.0, 1: 0.1, 2: 0.25, 3: 0.5, 4: 1.0}
                            for i, q in enumerate(qs):
                                a = ans_map.get(i, "")
                                if q["type"] == "TN":
                                    if a == q["correct"]:
                                        d_tn += q["score"]
                                    ct_list.append(f"Câu {i+1} (TN): Chọn {a} | Đúng {q['correct']}")
                                elif q["type"] == "DS":
                                    syd = sum(1 for k in ["a", "b", "c", "d"] if a.get(k) == q["answers"][k])
                                    d_tn += b_ds[syd]
                                    ct_list.append(f"Câu {i+1} (Đ/S): Đúng {syd}/4 ý (+{b_ds[syd]}đ)")
                                elif q["type"] == "GD":
                                    pairs = q.get("pairs", [])
                                    dung_gd = sum(1 for idx_p, pr in enumerate(pairs) if str(a.get(idx_p, "")).strip() == str(pr.get("right", "")).strip())
                                    diem_gd = round(float(q["score"]) * (dung_gd / len(pairs)), 2) if pairs else 0.0
                                    d_tn += diem_gd
                                    ct_list.append(f"Câu {i+1} (Ghép đôi): Đúng {dung_gd}/{len(pairs)} cặp (+{diem_gd}đ)")
                                elif q["type"] == "DK":
                                    blanks = q.get("blanks", [])
                                    dung_dk = sum(1 for idx_b, ans_b in enumerate(blanks) if idx_b < len(a) and str(a[idx_b]).strip().lower() == str(ans_b).strip().lower())
                                    diem_dk = round(float(q["score"]) * (dung_dk / len(blanks)), 2) if blanks else 0.0
                                    d_tn += diem_dk
                                    ct_list.append(f"Câu {i+1} (Điền khuyết): Điền {a} | Đúng {dung_dk}/{len(blanks)} chỗ (+{diem_dk}đ)")
                                elif q["type"] == "TLN":
                                    valid_ans = [x.strip().lower() for x in str(q.get("answer", "")).split(";") if x.strip()]
                                    dung_tln = str(a).strip().lower() in valid_ans
                                    diem_tln = float(q["score"]) if dung_tln else 0.0
                                    d_tn += diem_tln
                                    ct_list.append(f"Câu {i+1} (Trả lời ngắn): '{a}' -> {'Đúng' if dung_tln else 'Sai'} (+{diem_tln}đ)")
                                else:
                                    sc, fb = grade_ai(q["text"], q["rubric"], q["score"], a)
                                    d_tl += sc
                                    fbs.append(f"Câu {i+1}: {fb} ({sc}đ)")
                                    ct_list.append(f"Câu {i+1} (TL - {sc}đ): {a}\nAI: {fb}")

                            slt = int(v_str) if v_str.isdigit() else 0
                            dt = slt * 2.0
                            d_tn = round(d_tn, 2)
                            tong = max(0.0, round(d_tn + d_tl - dt, 2))
                            if slt > 0:
                                fbs.insert(0, f"Thoát màn hình {slt} lần (-{dt}đ)")

                            row_d = {
                                "Khoi": s_khoi, "Lop": s_lop, "HoTen": s_ten, "Mon": s_mon, "TenDe": s_de,
                                "DiemTN": d_tn, "DiemTL": d_tl, "DiemTru": dt, "TongDiem": tong,
                                "NhanXetAI": " | ".join(fbs), "ChiTietBaiLam": "\n\n".join(ct_list)
                            }
                            check_exist = get_db().table("results").select("HoTen").eq("Lop", s_lop).eq("HoTen", s_ten).eq("Mon", s_mon).eq("TenDe", s_de).execute()
                            if not check_exist.data:
                                get_db().table("results").insert([row_d]).execute()
                            else:
                                st.warning("⚠️ Hệ thống ghi nhận em đã nộp bài này trước đó, kết quả đầu tiên được giữ nguyên.")

                            st.session_state.graded_done = True
                            st.session_state.last_result = row_d
                            st.session_state.last_fbs = fbs
                            st.rerun()

                    if is_locked and st.session_state.get("graded_done", False):
                        res_d = st.session_state.last_result
                        st.success(f"Hoàn thành! Tổng điểm: {res_d['TongDiem']} (TN: {res_d['DiemTN']}đ | TL: {res_d['DiemTL']}đ | Trừ: -{res_d['DiemTru']}đ)")
                        st.download_button("📄 Tải phiếu PDF", create_pdf_report(res_d), f"KetQua_{s_ten}.pdf", "application/pdf")
                        if st.session_state.get("last_fbs"):
                            st.info("Chi tiết nhận xét:\n" + "\n".join(st.session_state.last_fbs))
