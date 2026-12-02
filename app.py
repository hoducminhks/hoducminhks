import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import json
import os
import io
import time
import urllib.request
from supabase import create_client
from fpdf import FPDF
from google import genai

st.set_page_config(page_title="HỆ THỐNG KIỂM TRA", layout="wide")
st.markdown("""
<style>
    html, body, [class*="css"], .stMarkdown p, .stRadio label, .stTextArea textarea, .stTextInput input, .stSelectbox div {
        font-size: 20px !important;
        line-height: 1.6 !important;
    }
    [data-testid="stToolbar"] {display: none !important;}
    [data-testid="stDecoration"] {display: none !important;}
    [data-testid="stStatusWidget"] {display: none !important;}
    .stAppDeployButton {display: none !important;}
    button[kind="manageApp"] {display: none !important;}
    div[class*="manageApp"] {display: none !important;}
    footer {visibility: hidden !important;}
</style>
""", unsafe_allow_html=True)

FONT_PATH = "DejaVuSans.ttf"
if os.path.exists(FONT_PATH) and os.path.getsize(FONT_PATH) < 50000:
    os.remove(FONT_PATH)
if not os.path.exists(FONT_PATH):
    try:
        urllib.request.urlretrieve("https://githubusercontent.com", FONT_PATH)
    except Exception:
        pass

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
        st.error(f"Lỗi kết nối Supabase ({table_name}): {e}")
        return pd.DataFrame(columns=cols)

def save_df(table_name, df):
    db = get_db()
    first_col = list(df.columns).pop(0)
    db.table(table_name).delete().neq(first_col, "___NONE___").execute()
    if not df.empty:
        records = df.fillna("").astype(str).to_dict(orient="records")
        db.table(table_name).insert(records).execute()

def load_exams():
    df = load_df("exams", ["TenDe", "DuLieuJSON"])
    exams = {}
    for _, r in df.iterrows():
        if r["TenDe"] and r["DuLieuJSON"]:
            try:
                exams[r["TenDe"]] = json.loads(r["DuLieuJSON"])
            except Exception:
                pass
    return exams

def save_exams(exams_dict):
    rows = [{"TenDe": k, "DuLieuJSON": json.dumps(v, ensure_ascii=False)} for k, v in exams_dict.items()]
    save_df("exams", pd.DataFrame(rows, columns=["TenDe", "DuLieuJSON"]))

def grade_ai(q, rub, max_s, ans):
    if not str(ans).strip():
        return 0.0, "Bỏ trống."
    api_key = str(st.secrets.get("GEMINI_API_KEY", "")).strip()
    if not api_key:
        return 0.0, "Chưa cấu hình GEMINI_API_KEY."
    try:
        client = genai.Client(api_key=api_key)
        prompt = f"""Bạn là giáo viên chấm thi. Hãy chấm điểm câu trả lời sau dựa trên đáp án mẫu:
- Câu hỏi: {q}
- Đáp án mẫu / Tiêu chí: {rub}
- Điểm tối đa: {max_s}
- Bài làm của học sinh: {ans}

Yêu cầu: Chấm khách quan theo ý đúng, điểm lẻ đến 0.25 và không vượt quá {max_s}.
Trả về kết quả CHỈ GỒM 2 DÒNG theo đúng mẫu sau:
DIEM: 1.5
NHANXET: Nhận xét ngắn gọn ý đúng và ý thiếu"""
        res = None
        last_err = None
        # Xoay vòng nhiều mô hình để tránh lỗi 503 quá tải vào giờ cao điểm
        models_pool = [
            "gemini-3.8-flash",
            "gemini-3.5-flash-lite",
            "gemini-3.8-flash",
            "gemini-3.5-flash-lite"
        ]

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
        if loai == "TN":
            qs.append({"type": "TN", "text": nd, "score": float(r.get("Diem", 0.25) or 0.25), "options": {"A": str(r.get("A", "")), "B": str(r.get("B", "")), "C": str(r.get("C", "")), "D": str(r.get("D", ""))}, "correct": str(r.get("DapAn", "A")).strip().upper()})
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
        elif loai == "TL":
            qs.append({"type": "TL", "text": nd, "score": float(r.get("Diem", 2.0) or 2.0), "rubric": str(r.get("DapAn", ""))})
    return qs

def create_pdf_report(row_data):
    import unicodedata
    pdf = FPDF()
    pdf.add_page()

    # Tìm phông chữ tiếng Việt từ nhiều nguồn (Windows, Linux, hoặc tải từ CDN)
    font_candidates = [
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "DejaVuSans.ttf"
    ]
    if not any(os.path.exists(p) and os.path.getsize(p) > 50000 for p in font_candidates):
        try:
            urllib.request.urlretrieve("https://jsdelivr.net", "DejaVuSans.ttf")
        except Exception:
            pass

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
    pdf.cell(0, 8, safe_txt(f"Họ và tên: {row_data.get('HoTen', '')} | Lớp: {row_data.get('Lop', '')}"), new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 8, safe_txt(f"Bài kiểm tra: {row_data.get('TenDe', '')}"), new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 8, safe_txt(f"Điểm TN: {row_data.get('DiemTN', 0)}đ | Điểm TL: {row_data.get('DiemTL', 0)}đ | Trừ: -{row_data.get('DiemTru', 0)}đ"), new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 10, safe_txt(f"TỔNG ĐIỂM: {row_data.get('TongDiem', 0)} ĐIỂM"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.multi_cell(0, 7, safe_txt(f"Nhận xét & Ghi chú:\n{row_data.get('NhanXetAI', '')}"))
    pdf.ln(4)
    pdf.multi_cell(0, 7, safe_txt(f"CHI TIẾT BÀI LÀM:\n{row_data.get('ChiTietBaiLam', '')}"))
    return bytes(pdf.output())

def save_class():
    l = st.session_state.get("in_lop", "").strip()
    d = st.session_state.get("in_ds", "").strip()
    mk = st.session_state.get("in_mk", "").strip() or "123456"
    if l and d:
        df_old = load_df("students", ["Lop", "HoTen", "MatKhau"])
        names = [n.strip() for n in d.split("\n") if n.strip()]
        df_new = pd.DataFrame({"Lop": [l]*len(names), "HoTen": names, "MatKhau": [mk]*len(names)})
        save_df("students", pd.concat([df_old, df_new], ignore_index=True))
        st.session_state["in_lop"], st.session_state["in_ds"], st.session_state["in_mk"] = "", "", ""
        st.session_state["msg"] = f"Đã lưu {len(names)} HS vào lớp {l} (MK: {mk})!"
st.sidebar.title("🎓 Menu Hệ Thống")
role = st.sidebar.radio("Chọn vai trò:", ["Học sinh làm bài", "Giáo viên quản lý"])
import qrcode
st.sidebar.divider()
st.sidebar.markdown("**📱 Quét mã QR vào phòng thi:**")
qr_img = qrcode.make("https://kiemtra-hoducminh.streamlit.app/")
buf_qr = io.BytesIO()
qr_img.save(buf_qr, format="PNG")
st.sidebar.image(buf_qr.getvalue(), caption="Dùng Camera hoặc Zalo để quét", use_container_width=True)

if role == "Giáo viên quản lý":
    if "teacher_auth" not in st.session_state:
        st.session_state.teacher_auth = False

    if not st.session_state.teacher_auth:
        st.title("🔒 Xác thực Quyền Giáo Viên")
        t_pass = st.text_input("Nhập mật khẩu Giáo viên:", type="password")
        if st.button("🔓 Đăng nhập Quản trị", type="primary"):
            real_t_pass = str(st.secrets.get("TEACHER_PASSWORD", "admin123")).strip()
            if t_pass.strip() == real_t_pass:
                st.session_state.teacher_auth = True
                st.rerun()
            else:
                st.error("❌ Mật khẩu Giáo viên không chính xác!")
    else:
        col_hd1, col_hd2 = st.columns(2)
        col_hd1.title("👩‍🏫 Khu Vực Quản Trị Giáo Viên")
        if col_hd2.button("🔒 Đăng xuất"):
            st.session_state.teacher_auth = False
            st.rerun()

        t1, t2, t3, t4 = st.tabs(["1. Lớp & HS", "2. Tạo & Nạp Đề", "3. Sửa Đề", "4. Bảng Điểm & PDF"])
        
        with t1:
            c_l1, c_l2 = st.columns(2)
            c_l1.text_input("Tên lớp (VD: 7A1):", key="in_lop")
            c_l2.text_input("Mật khẩu khởi tạo:", placeholder="Mặc định: 123456", key="in_mk")
            st.text_area("Danh sách học sinh (mỗi tên 1 dòng):", key="in_ds")
            st.button("Lưu danh sách lớp", on_click=save_class, type="primary")
            if st.session_state.get("msg"):
                st.success(st.session_state["msg"])
                st.session_state["msg"] = ""
            st.divider()
            df_all = load_df("students", ["Lop", "HoTen", "MatKhau"])
            if not df_all.empty:
                lop_c = st.selectbox("Chọn lớp quản lý:", sorted(df_all["Lop"].unique()))
                df_l = df_all[df_all["Lop"] == lop_c].reset_index(drop=True)
                cr1, cr2 = st.columns(2)
                mk_reset = cr1.text_input("Mật khẩu mới Reset cả lớp:", value="123456", key=f"rst_{lop_c}")
                if cr2.button("🔄 Reset MK"):
                    df_all.loc[df_all["Lop"] == lop_c, "MatKhau"] = mk_reset.strip()
                    save_df("students", df_all)
                    st.rerun()
                ed_df = st.data_editor(df_l[["HoTen", "MatKhau"]], num_rows="dynamic", use_container_width=True, key=f"ed_{lop_c}")
                c1, c2 = st.columns(2)
                if c1.button("💾 Lưu thay đổi lớp", type="primary"):
                    df_o = df_all[df_all["Lop"] != lop_c]
                    ed_clean = ed_df.dropna(subset=["HoTen"]).copy()
                    ed_clean["HoTen"] = ed_clean["HoTen"].astype(str).str.strip()
                    ed_clean = ed_clean[ed_clean["HoTen"] != ""]
                    ed_clean["MatKhau"] = ed_clean["MatKhau"].fillna("123456").astype(str).str.strip()
                    ed_clean["Lop"] = lop_c
                    save_df("students", pd.concat([df_o, ed_clean[["Lop", "HoTen", "MatKhau"]]], ignore_index=True))
                    st.rerun()
                if c2.button(f"🗑️ Xóa lớp {lop_c}"):
                    save_df("students", df_all[df_all["Lop"] != lop_c])
                    st.rerun()
        with t2:
            col_ex1, col_ex2 = st.columns(2)
            ex_name = col_ex1.text_input("Tên bài kiểm tra:")
            ex_time = col_ex2.number_input("Thời gian (phút):", 1, 180, 15)
            if "tmp_q" not in st.session_state:
                st.session_state.tmp_q = []

            with st.expander("📂 Nạp đề từ file Excel (.xlsx)", expanded=True):
                mau_df = pd.DataFrame([{"Loai": "TN", "CauHoi": "Ví dụ câu hỏi?", "Diem": 0.5, "A": "ĐA A", "B": "ĐA B", "C": "ĐA C", "D": "ĐA D", "DapAn": "A"}])
                buf = io.BytesIO()
                mau_df.to_excel(buf, index=False)
                st.download_button("📥 Tải Excel mẫu", buf.getvalue(), "Mau_De.xlsx")
                up_file = st.file_uploader("Chọn file Excel (.xlsx):", type=["xlsx"])
                if up_file and st.button("⬆️ Nạp câu hỏi"):
                    st.session_state.tmp_q.extend(parse_excel_exam(up_file))
                    st.success("Đã nạp câu hỏi!")

            qt = st.selectbox("Thêm câu thủ công:", ["Trắc nghiệm 4 lựa chọn", "Trắc nghiệm Đúng/Sai (4 ý)", "Tự luận"])
            qtxt = st.text_area("Nội dung câu hỏi:")
            if qt == "Trắc nghiệm 4 lựa chọn":
                qsc = st.number_input("Điểm:", 0.1, 10.0, 0.25, 0.05)
                c1, c2 = st.columns(2)
                oa, ob = c1.text_input("A:"), c2.text_input("B:")
                oc, od = c1.text_input("C:"), c2.text_input("D:")
                cr = st.selectbox("Đáp án đúng:", ["A", "B", "C", "D"])
                if st.button("➕ Thêm TN") and qtxt:
                    st.session_state.tmp_q.append({"type": "TN", "text": qtxt, "score": qsc, "options": {"A": oa, "B": ob, "C": oc, "D": od}, "correct": cr})
            elif qt == "Trắc nghiệm Đúng/Sai (4 ý)":
                subs, ans_ds = {}, {}
                for k in ["a", "b", "c", "d"]:
                    c1, c2 = st.columns(2)
                    subs[k] = c1.text_input(f"Ý {k}):", key=f"nds_{k}")
                    ans_ds[k] = c2.selectbox(f"Đáp án {k}):", ["Đúng", "Sai"], key=f"nda_{k}")
                if st.button("➕ Thêm Đ/S") and qtxt:
                    st.session_state.tmp_q.append({"type": "DS", "text": qtxt, "score": 1.0, "sub_questions": subs, "answers": ans_ds})
            else:
                qsc = st.number_input("Điểm tối đa:", 0.25, 10.0, 2.0, 0.25)
                rb = st.text_area("Đáp án mẫu AI:")
                if st.button("➕ Thêm TL") and qtxt:
                    st.session_state.tmp_q.append({"type": "TL", "text": qtxt, "score": qsc, "rubric": rb})

            st.info(f"Số câu đang soạn: {len(st.session_state.tmp_q)}")
            if st.button("💾 LƯU ĐỀ THI", type="primary") and ex_name and st.session_state.tmp_q:
                exams = load_exams()
                exams[ex_name] = {"duration": int(ex_time), "questions": st.session_state.tmp_q}
                save_exams(exams)
                st.session_state.tmp_q = []
                st.success("Đã lưu đề lên Supabase!")

        with t3:
            exams = load_exams()
            if exams:
                edn = st.selectbox("Chọn đề sửa:", list(exams.keys()))
                raw_exam = exams[edn]
                cur_dur = raw_exam["duration"] if isinstance(raw_exam, dict) else 15
                cur_qs = raw_exam["questions"] if isinstance(raw_exam, dict) else raw_exam
                new_dur = st.number_input("Thời gian (phút):", 1, 180, int(cur_dur), key=f"dur_{edn}")
                if st.button("🗑️ Xóa đề này"):
                    del exams[edn]
                    save_exams(exams)
                    st.rerun()
                up_q = []
                for i, q in enumerate(cur_qs):
                    nt = st.text_area(f"Câu {i+1}:", q["text"], key=f"t_{edn}_{i}")
                    if q["type"] == "TN":
                        ns = st.number_input(f"Điểm {i+1}:", 0.1, 10.0, float(q["score"]), 0.05, key=f"s_{edn}_{i}")
                        c1, c2 = st.columns(2)
                        na, nb = c1.text_input("A:", q["options"]["A"], key=f"a_{edn}_{i}"), c2.text_input("B:", q["options"]["B"], key=f"b_{edn}_{i}")
                        nc, nd = c1.text_input("C:", q["options"]["C"], key=f"c_{edn}_{i}"), c2.text_input("D:", q["options"]["D"], key=f"d_{edn}_{i}")
                        ncr = st.selectbox("Đúng:", ["A", "B", "C", "D"], index=["A", "B", "C", "D"].index(q["correct"]), key=f"cr_{edn}_{i}")
                        up_q.append({"type": "TN", "text": nt, "score": ns, "options": {"A": na, "B": nb, "C": nc, "D": nd}, "correct": ncr})
                    elif q["type"] == "DS":
                        nsubs, nans = {}, {}
                        for k in ["a", "b", "c", "d"]:
                            c1, c2 = st.columns(2)
                            nsubs[k] = c1.text_input(f"Ý {k}):", q["sub_questions"][k], key=f"eds_{edn}_{i}_{k}")
                            is_dung = any(x in str(q["answers"].get(k, "")).upper() for x in ["ĐÚNG", "DUNG", "TRUE"]) or str(q["answers"].get(k, "")).strip().upper() in ["Đ", "D"]
                            nans[k] = c2.selectbox(f"Đáp án {k}):", ["Đúng", "Sai"], index=0 if is_dung else 1, key=f"eda_{edn}_{i}_{k}")

                        up_q.append({"type": "DS", "text": nt, "score": 1.0, "sub_questions": nsubs, "answers": nans})
                    else:
                        ns = st.number_input(f"Điểm {i+1}:", 0.25, 10.0, float(q["score"]), 0.25, key=f"s_{edn}_{i}")
                        nrb = st.text_area("Tiêu chí AI:", q.get("rubric", ""), key=f"rb_{edn}_{i}")
                        up_q.append({"type": "TL", "text": nt, "score": ns, "rubric": nrb})
                if st.button("💾 LƯU THAY ĐỔI", type="primary"):
                    exams[edn] = {"duration": int(new_dur), "questions": up_q}
                    save_exams(exams)
                    st.success("Đã cập nhật!")
        with t4:
            st.subheader("📊 Bảng Điểm, Xuất Excel, PDF & Quản Lý Bài Làm")
            df_r = load_df("results", ["Lop", "HoTen", "TenDe", "DiemTN", "DiemTL", "DiemTru", "TongDiem", "NhanXetAI", "ChiTietBaiLam"])
            if df_r.empty:
                st.info("Chưa có dữ liệu điểm nào.")
            else:
                c1, c2 = st.columns(2)
                cl = c1.selectbox("Lớp:", ["Tất cả"] + sorted(df_r["Lop"].unique().tolist()))
                cd = c2.selectbox("Đề:", ["Tất cả"] + sorted(df_r["TenDe"].unique().tolist()))
                df_v = df_r.copy()
                if cl != "Tất cả":
                    df_v = df_v[df_v["Lop"] == cl]
                if cd != "Tất cả":
                    df_v = df_v[df_v["TenDe"] == cd]
                
                st.dataframe(df_v.drop(columns=["ChiTietBaiLam"], errors="ignore"), use_container_width=True)
                
                col_b1, col_b2 = st.columns(2)
                col_b1.download_button(
                    "📥 Tải bảng điểm Excel",
                    df_v.drop(columns=["ChiTietBaiLam"], errors="ignore").to_csv(index=False).encode("utf-8-sig"),
                    "BangDiem.csv",
                    "text/csv"
                )
                
                if col_b2.button("🔄 Chấm lại các bài lỗi AI", type="primary"):
                    exams_db = load_exams()
                    so_bai_sua = 0
                    with st.spinner("Đang rà soát và chấm lại các câu tự luận bị lỗi..."):
                        for idx, row in df_v.iterrows():
                            if "Lỗi AI" in str(row["NhanXetAI"]):
                                ten_de = row["TenDe"]
                                if ten_de not in exams_db:
                                    continue
                                raw_ex = exams_db[ten_de]
                                qs_ex = raw_ex["questions"] if isinstance(raw_ex, dict) else raw_ex
                                blocks = str(row["ChiTietBaiLam"]).split("\n\n")
                                new_fbs, new_ct, d_tl_moi = [], [], 0.0
                                
                                for i, q in enumerate(qs_ex):
                                    blk = blocks[i] if i < len(blocks) else ""
                                    if q["type"] == "TL":
                                        bai_lam_hs = ""
                                        if "): " in blk:
                                            _, _, phan_sau = blk.partition("): ")
                                            bai_lam_hs, _, _ = phan_sau.partition("\nAI:")
                                        sc, fb = grade_ai(q["text"], q["rubric"], q["score"], bai_lam_hs)
                                        d_tl_moi += sc
                                        new_fbs.append(f"Câu {i+1}: {fb} ({sc}đ)")
                                        new_ct.append(f"Câu {i+1} (TL - {sc}đ): {bai_lam_hs}\nAI: {fb}")
                                    else:
                                        new_ct.append(blk)
                                
                                d_tn_cu = float(row["DiemTN"] or 0)
                                d_tru_cu = float(row["DiemTru"] or 0)
                                if d_tru_cu > 0:
                                    new_fbs.insert(0, f"Thoát màn hình {int(d_tru_cu/2)} lần (-{d_tru_cu}đ)")
                                
                                tong_moi = max(0.0, round(d_tn_cu + d_tl_moi - d_tru_cu, 2))
                                df_r.at[idx, "DiemTL"] = str(round(d_tl_moi, 2))
                                df_r.at[idx, "TongDiem"] = str(tong_moi)
                                df_r.at[idx, "NhanXetAI"] = " | ".join(new_fbs)
                                df_r.at[idx, "ChiTietBaiLam"] = "\n\n".join(new_ct)
                                so_bai_sua += 1
                                
                    if so_bai_sua > 0:
                        save_df("results", df_r)
                        st.success(f"Đã chấm lại thành công {so_bai_sua} bài thi bị lỗi AI!")
                        st.rerun()
                    else:
                        st.info("Không có bài thi nào trong danh sách lọc bị lỗi AI.")

                st.divider()
                if not df_v.empty:
                    st.markdown("#### 📄 Xuất PDF hoặc Xóa bài làm của từng học sinh")
                    ds_chon = [f"{idx} - {r['HoTen']} ({r['Lop']} - {r['TenDe']})" for idx, r in df_v.iterrows()]
                    mc = st.selectbox("Chọn bài làm học sinh:", ds_chon)
                    idx_sel = int(list(mc.split(" - ")).pop(0))
                    rhs = df_v.loc[idx_sel].to_dict()

                    col_act1, col_act2 = st.columns(2)
                    col_act1.download_button(
                        "📄 Tải PDF bài làm & kết quả",
                        create_pdf_report(rhs),
                        f"BaiLam_{rhs['HoTen']}.pdf",
                        "application/pdf",
                        type="primary"
                    )
                    if col_act2.button("🗑️ Xóa bài làm của em này (Cho phép thi lại)"):
                        df_con_lai = df_r.drop(index=idx_sel).reset_index(drop=True)
                        save_df("results", df_con_lai)
                        st.success(f"Đã xóa bài làm của {rhs['HoTen']}!")
                        st.rerun()
                    st.divider()
                    st.markdown(f"#### 📦 Tải toàn bộ file PDF bài làm theo bộ lọc ({len(df_v)} học sinh)")
                    target_zip_name = f"ToanBo_BaiLam_{cl}_{cd}.zip".replace(" ", "_").replace("/", "-")
                    if st.button(f"⚙️ Đóng gói {len(df_v)} file PDF (Lớp: {cl} | Đề: {cd})"):
                        import zipfile
                        zip_buf = io.BytesIO()
                        with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
                            for stt, (_, r_item) in enumerate(df_v.iterrows(), start=1):
                                pdf_data = create_pdf_report(r_item.to_dict())
                                safe_name = f"{stt}_{r_item['Lop']}_{r_item['HoTen']}_{r_item['TenDe']}.pdf".replace(" ", "_").replace("/", "-")
                                zf.writestr(safe_name, pdf_data)
                        st.session_state["zip_pdfs_data"] = zip_buf.getvalue()
                        st.session_state["zip_pdfs_name"] = target_zip_name

                    if st.session_state.get("zip_pdfs_data") and st.session_state.get("zip_pdfs_name") == target_zip_name:
                        st.download_button(
                            label=f"📥 Tải xuống gói PDF ({target_zip_name})",
                            data=st.session_state["zip_pdfs_data"],
                            file_name=target_zip_name,
                            mime="application/zip",
                            type="primary"
                        )

                    st.divider()
                    with st.expander("⚠️ Khu vực xóa hàng loạt bài làm"):
                        if st.button("🧹 Xóa các bài nộp trùng lặp (Giữ lại lần nộp đầu tiên)"):
                            df_dedup = df_r.drop_duplicates(subset=["Lop", "HoTen", "TenDe"], keep="first").reset_index(drop=True)
                            save_df("results", df_dedup)
                            st.success(f"Đã dọn sạch {len(df_r) - len(df_dedup)} bài nộp trùng lặp!")
                            st.rerun()
                        st.warning(f"Thao tác này sẽ xóa toàn bộ **{len(df_v)} bài làm** đang hiển thị theo bộ lọc hiện tại (Lớp: {cl} | Đề: {cd}) và không thể khôi phục.")
                        if st.button(f"🔥 XÓA TẤT CẢ ({len(df_v)} BÀI LÀM ĐANG LỌC)"):
                            df_con_lai = df_r.drop(index=df_v.index).reset_index(drop=True)
                            save_df("results", df_con_lai)
                            st.success("Đã xóa toàn bộ danh sách bài làm đang lọc!")
                            st.rerun()
                        

elif role == "Học sinh làm bài":
    st.title("✍️ Khu Vực Làm Bài Kiểm Tra")
    df_s = load_df("students", ["Lop", "HoTen", "MatKhau"])
    exams = load_exams()

    if df_s.empty or not exams:
        st.warning("Chưa có danh sách lớp hoặc đề thi.")
    else:
        if "stu_logged_in" not in st.session_state:
            st.session_state.stu_logged_in = False

        if not st.session_state.stu_logged_in:
            st.subheader("🔐 Đăng nhập vào phòng thi")
            c1, c2, c3 = st.columns(3)
            sel_lop = c1.selectbox("1. Chọn Lớp:", sorted(df_s["Lop"].unique()))
            sel_ten = c2.selectbox("2. Chọn Họ Tên:", df_s[df_s["Lop"] == sel_lop]["HoTen"].tolist())
            in_pass = c3.text_input("3. Nhập Mật khẩu:", type="password")
            if st.button("🔐 Đăng nhập", type="primary"):
                rp = df_s[(df_s["Lop"] == sel_lop) & (df_s["HoTen"] == sel_ten)]["MatKhau"].values
                if len(rp) > 0 and in_pass.strip() == str(list(rp).pop(0)).strip():
                    st.session_state.stu_logged_in = True
                    st.session_state.stu_lop = sel_lop
                    st.session_state.stu_ten = sel_ten
                    st.session_state.exam_started = False
                    st.rerun()
                else:
                    st.error("❌ Sai mật khẩu!")
        else:
            s_lop, s_ten = st.session_state.stu_lop, st.session_state.stu_ten
            ci1, ci2 = st.columns(2)
            ci1.success(f"👤 **{s_ten}** | Lớp: **{s_lop}**")
            if ci2.button("🚪 Đăng xuất"):
                st.session_state.stu_logged_in = False
                st.session_state.exam_started = False
                st.rerun()

            df_r = load_df("results", ["Lop", "HoTen", "TenDe", "DiemTN", "DiemTL", "DiemTru", "TongDiem", "NhanXetAI", "ChiTietBaiLam"])
            da_lam = df_r[(df_r["Lop"] == s_lop) & (df_r["HoTen"] == s_ten)]["TenDe"].tolist()
            chua_lam = [k for k in exams.keys() if k not in da_lam]

            if not chua_lam:
                st.info("🎉 Em đã hoàn thành tất cả bài kiểm tra!")
            else:
                if not st.session_state.get("exam_started"):
                    s_de = st.selectbox("Chọn đề thi:", chua_lam)
                    dur = exams[s_de]["duration"] if isinstance(exams[s_de], dict) else 15
                    st.warning(f"⚠️ Thời gian **{dur} phút**. Không thoát màn hình (trừ **2.0 điểm/lần**).")
                    if st.button("▶️ BẮT ĐẦU LÀM BÀI", type="primary"):
                        st.session_state.current_exam = s_de
                        st.session_state.exam_started = True
                        st.session_state.start_ts = int(time.time())
                        st.session_state.exam_submitted = False
                        st.session_state.confirm_submit = False
                        st.session_state.graded_done = False
                        st.rerun()
                else:
                    s_de = st.session_state.current_exam
                    raw_ex = exams[s_de]
                    dur = raw_ex["duration"] if isinstance(raw_ex, dict) else 15
                    qs = raw_ex["questions"] if isinstance(raw_ex, dict) else raw_ex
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

                            row_d = {"Lop": s_lop, "HoTen": s_ten, "TenDe": s_de, "DiemTN": d_tn, "DiemTL": d_tl, "DiemTru": dt, "TongDiem": tong, "NhanXetAI": " | ".join(fbs), "ChiTietBaiLam": "\n\n".join(ct_list)}
                            # Kiểm tra trực tiếp trên Supabase xem học sinh đã có điểm bài này chưa
                            check_exist = get_db().table("results").select("HoTen").eq("Lop", s_lop).eq("HoTen", s_ten).eq("TenDe", s_de).execute()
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
