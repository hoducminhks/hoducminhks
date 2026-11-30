import streamlit as st
import streamlit.components.v1 as components
import pandas as pd
import json
import os
import time
import urllib.request
#from docx import Document
from fpdf import FPDF
from google import genai
from pydantic import BaseModel

st.set_page_config(page_title="Hệ Thống Kiểm Tra AI", layout="wide")

if not os.path.exists("students.csv"):
    pd.DataFrame(columns=["Lop", "HoTen", "MatKhau"]).to_csv("students.csv", index=False)
if not os.path.exists("results.csv"):
    pd.DataFrame(columns=["Lop", "HoTen", "TenDe", "DiemTN", "DiemTL", "DiemTru", "TongDiem", "NhanXetAI", "ChiTietBaiLam"]).to_csv("results.csv", index=False)
if not os.path.exists("exams.json"):
    with open("exams.json", "w", encoding="utf-8") as f:
        json.dump({}, f)

# Tự động tải font tiếng Việt để xuất file PDF không bị lỗi dấu
FONT_PATH = "DejaVuSans.ttf"
if not os.path.exists(FONT_PATH):
    try:
        urllib.request.urlretrieve("https://github.com", FONT_PATH)
    except Exception:
        pass

class GradingResult(BaseModel):
    score: float
    feedback: str

def grade_ai(api_key, q, rub, max_s, ans):
    if not str(ans).strip():
        return 0.0, "Bỏ trống."
    api_key = str(api_key).strip()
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
        models_to_try = ["gemini-3.8-flash", "gemini-3.8-flash", "gemini-3.0-flash", "gemini-2.5-flash"]
        for m_name in models_to_try:
            try:
                res = client.models.generate_content(model=m_name, contents=prompt)
                if res and res.text:
                    break
            except Exception as err:
                last_err = err
                time.sleep(2)
                
        if res is None or not res.text:
            raise last_err

        txt = res.text.strip()
        sc = 0.0
        fb = txt
        for line in txt.splitlines():
            parts = line.split(":", 1)
            if len(parts) == 2:
                key = parts[0].strip().upper()
                val = parts[1].strip()
                if key == "DIEM":
                    sc = min(float(max_s), max(0.0, float(val.replace(",", "."))))
                elif key == "NHANXET":
                    fb = val
        return sc, fb
    except Exception as e:
        return 0.0, f"Lỗi AI: {e}"


def parse_excel_exam(file):
    df = pd.read_excel(file).fillna("")
    qs = []
    for _, r in df.iterrows():
        loai = str(r.get("Loai", "")).strip().upper()
        nd = str(r.get("CauHoi", "")).strip()
        if not nd:
            continue
        if loai == "TN":
            qs.append({
                "type": "TN", "text": nd, "score": float(r.get("Diem", 0.25) or 0.25),
                "options": {"A": str(r.get("A", "")), "B": str(r.get("B", "")), "C": str(r.get("C", "")), "D": str(r.get("D", ""))},
                "correct": str(r.get("DapAn", "A")).strip().upper()
            })
        elif loai == "DS":
            ans_list = [x.strip() for x in str(r.get("DapAn", "Đúng,Đúng,Đúng,Đúng")).split(",")]
            while len(ans_list) < 4:
                ans_list.append("Đúng")
            qs.append({
                "type": "DS", "text": nd, "score": 1.0,
                "sub_questions": {"a": str(r.get("A", "")), "b": str(r.get("B", "")), "c": str(r.get("C", "")), "d": str(r.get("D", ""))},
                "answers": {"a": ans_list[0], "b": ans_list[1], "c": ans_list[2], "d": ans_list[3]}
            })
        elif loai == "TL":
            qs.append({"type": "TL", "text": nd, "score": float(r.get("Diem", 2.0) or 2.0), "rubric": str(r.get("DapAn", ""))})
    return qs

def parse_word_exam(file):
        return []

def create_pdf_report(row_data):
    pdf = FPDF()
    pdf.add_page()
    
    # Ưu tiên lấy phông Arial có sẵn trên Windows để hỗ trợ 100% tiếng Việt
    win_font = r"C:\Windows\Fonts\arial.ttf"
    font_to_use = win_font if os.path.exists(win_font) else FONT_PATH

    if os.path.exists(font_to_use):
        pdf.add_font("VietFont", "", font_to_use)
        pdf.set_font("VietFont", size=12)
    else:
        pdf.set_font("helvetica", size=12)
    
    pdf.cell(0, 10, "PHIẾU BÀI LÀM VÀ KẾT QUẢ KIỂM TRA", new_x="LMARGIN", new_y="NEXT", align="C")
    pdf.ln(4)
    pdf.cell(0, 8, f"Họ và tên học sinh: {row_data.get('HoTen', '')}   |   Lớp: {row_data.get('Lop', '')}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 8, f"Bài kiểm tra: {row_data.get('TenDe', '')}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 8, f"Điểm Trắc nghiệm: {row_data.get('DiemTN', 0)}đ  |  Điểm Tự luận: {row_data.get('DiemTL', 0)}đ  |  Điểm trừ: -{row_data.get('DiemTru', 0)}đ", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 10, f"TỔNG ĐIỂM CHÍNH THỨC: {row_data.get('TongDiem', 0)} ĐIỂM", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.multi_cell(0, 7, f"Nhận xét & Ghi chú hệ thống:\n{row_data.get('NhanXetAI', '')}")
    pdf.ln(4)
    pdf.multi_cell(0, 7, f"CHI TIẾT BÀI LÀM CỦA HỌC SINH:\n{row_data.get('ChiTietBaiLam', 'Không có dữ liệu chi tiết.')}")
    return bytes(pdf.output())

def save_class():
    l = st.session_state.get("in_lop", "").strip()
    d = st.session_state.get("in_ds", "").strip()
    mk = st.session_state.get("in_mk", "").strip() or "123456"
    if l and d:
        df_old = pd.read_csv("students.csv", dtype=str)
        names = [n.strip() for n in d.split("\n") if n.strip()]
        df_new = pd.DataFrame({"Lop": [l]*len(names), "HoTen": names, "MatKhau": [mk]*len(names)})
        pd.concat([df_old, df_new], ignore_index=True).to_csv("students.csv", index=False)
        st.session_state["in_lop"], st.session_state["in_ds"], st.session_state["in_mk"] = "", "", ""
        st.session_state["msg"] = f"Đã lưu {len(names)} HS vào lớp {l} (Mật khẩu: {mk})!"
st.sidebar.title("🎓 Menu Hệ Thống")
role = st.sidebar.radio("Chọn vai trò:", ["Học sinh làm bài", "Giáo viên quản lý"])

if role == "Giáo viên quản lý":
    if "teacher_auth" not in st.session_state:
        st.session_state.teacher_auth = False

    if not st.session_state.teacher_auth:
        st.title("🔒 Xác thực Quyền Giáo Viên")
        st.info("Khu vực này được bảo vệ để tránh học sinh xem đáp án hoặc chỉnh sửa điểm số.")
        t_pass = st.text_input("Nhập mật khẩu Giáo viên:", type="password")
        if st.button("🔓 Đăng nhập Quản trị", type="primary"):
            real_t_pass = str(st.secrets.get("TEACHER_PASSWORD", "admin123")).strip()
            if t_pass.strip() == real_t_pass:
                st.session_state.teacher_auth = True
                st.rerun()
            else:
                st.error("❌ Mật khẩu Giáo viên không chính xác!")
    else:
        col_hd1, col_hd2 = st.columns([4, 1])
        col_hd1.title("👩‍🏫 Khu Vực Quản Trị Giáo Viên")
        if col_hd2.button("🔒 Khóa / Đăng xuất"):
            st.session_state.teacher_auth = False
            st.rerun()

        t1, t2, t3, t4 = st.tabs(["1. Lớp & HS", "2. Tạo & Nạp Đề", "3. Sửa Đề", "4. Bảng Điểm & PDF"])
        
        with t1:
            c_l1, c_l2 = st.columns(2)
            c_l1.text_input("Tên lớp (VD: 7A1):", key="in_lop")
            c_l2.text_input("Mật khẩu khởi tạo cho lớp:", placeholder="Mặc định: 123456", key="in_mk")
            st.text_area("Danh sách học sinh (mỗi tên 1 dòng):", key="in_ds")
            st.button("Lưu danh sách lớp", on_click=save_class, type="primary")
            if st.session_state.get("msg"):
                st.success(st.session_state["msg"])
                st.session_state["msg"] = ""
            st.divider()
            df_all = load_df("students", ["Lop", "HoTen", "MatKhau"])
            if not df_all.empty:
                lop_c = st.selectbox("Chọn lớp để Sửa / Thêm / Xóa / Reset mật khẩu:", sorted(df_all["Lop"].unique()))
                df_l = df_all[df_all["Lop"] == lop_c].reset_index(drop=True)
                cr1, cr2 = st.columns([3, 1])
                mk_reset = cr1.text_input("Mật khẩu mới để Reset cả lớp:", value="123456", key=f"rst_{lop_c}")
                if cr2.button("🔄 Reset MK cả lớp"):
                    df_all.loc[df_all["Lop"] == lop_c, "MatKhau"] = mk_reset.strip()
                    save_df("students", df_all)
                    st.success(f"Đã đặt lại mật khẩu lớp {lop_c} thành '{mk_reset}'!")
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
                    st.success("Đã cập nhật lên Supabase!")
                    st.rerun()
                if c2.button(f"🗑️ Xóa lớp {lop_c}"):
                    save_df("students", df_all[df_all["Lop"] != lop_c])
                    st.rerun()

        with t2:
            col_ex1, col_ex2 = st.columns([3, 1])
            ex_name = col_ex1.text_input("Tên bài kiểm tra:")
            ex_time = col_ex2.number_input("Thời gian (phút):", min_value=1, max_value=180, value=15)
            if "tmp_q" not in st.session_state:
                st.session_state.tmp_q = []
    
            # NẠP ĐỀ TỪ FILE WORD HOẶC EXCEL
            with st.expander("📂 Nạp nhanh đề thi & đáp án từ file Word (.docx) hoặc Excel (.xlsx)", expanded=True):
                st.caption("Cấu trúc bảng 8 cột: `Loai` (TN / DS / TL) | `CauHoi` | `Diem` | `A` | `B` | `C` | `D` | `DapAn` (Với TN ghi A/B/C/D; với DS ghi Đúng,Sai,Đúng,Sai; với TL ghi đáp án mẫu)")
                mau_df = pd.DataFrame([
                    {"Loai": "TN", "CauHoi": "Nhạc sĩ Văn Cao sáng tác bài nào?", "Diem": 0.5, "A": "Tiến quân ca", "B": "Bụi phấn", "C": "Làng tôi", "D": "Cả A và C", "DapAn": "D"},
                    {"Loai": "DS", "CauHoi": "Xét tính đúng sai về nhịp 2/4:", "Diem": 1.0, "A": "Có 2 phách", "B": "Phách 1 nhẹ", "C": "Phách 2 mạnh", "D": "Mỗi phách bằng 1 nốt đen", "DapAn": "Đúng,Sai,Sai,Đúng"},
                    {"Loai": "TL", "CauHoi": "Nêu cảm nhận về bài hát Mùa thu ngày khai trường.", "Diem": 2.0, "A": "", "B": "", "C": "", "D": "", "DapAn": "Giai điệu vui tươi, rộn ràng, gợi nhớ kỷ niệm tựu trường."}
                ])
                import io
                buf = io.BytesIO()
                mau_df.to_excel(buf, index=False)
                st.download_button("📥 Tải file Excel mẫu chuẩn", buf.getvalue(), "Mau_De_Thi.xlsx")
    
                up_file = st.file_uploader("Chọn file Excel (.xlsx) hoặc Word (.docx):", type=["xlsx", "docx"])
                if up_file and st.button("⬆️ Nạp câu hỏi từ file vào đề"):
                    try:
                        loaded_qs = parse_excel_exam(up_file) if up_file.name.endswith(".xlsx") else parse_word_exam(up_file)
                        st.session_state.tmp_q.extend(loaded_qs)
                        st.success(f"Đã nạp thành công {len(loaded_qs)} câu hỏi từ file!")
                    except Exception as e:
                        st.error(f"Lỗi đọc file: {e}")
    
            st.divider()
            qt = st.selectbox("Hoặc thêm thủ công từng câu:", ["Trắc nghiệm 4 lựa chọn", "Trắc nghiệm Đúng/Sai (4 ý)", "Tự luận"])
            qtxt = st.text_area("Nội dung câu hỏi (hoặc đề dẫn chung):")
    
            if qt == "Trắc nghiệm 4 lựa chọn":
                qsc = st.number_input("Điểm:", 0.1, 10.0, 0.25, 0.05)
                c1, c2 = st.columns(2)
                oa, ob = c1.text_input("A:"), c2.text_input("B:")
                oc, od = c1.text_input("C:"), c2.text_input("D:")
                cr = st.selectbox("Đáp án đúng:", ["A", "B", "C", "D"])
                if st.button("➕ Thêm câu TN") and qtxt:
                    st.session_state.tmp_q.append({"type": "TN", "text": qtxt, "score": qsc, "options": {"A": oa, "B": ob, "C": oc, "D": od}, "correct": cr})
                    st.success("Đã thêm câu TN!")
            elif qt == "Trắc nghiệm Đúng/Sai (4 ý)":
                subs, ans_ds = {}, {}
                for k in ["a", "b", "c", "d"]:
                    c1, c2 = st.columns([3, 1])
                    subs[k] = c1.text_input(f"Ý {k}):", key=f"new_ds_{k}")
                    ans_ds[k] = c2.selectbox(f"Đáp án {k}):", ["Đúng", "Sai"], key=f"new_ans_{k}")
                if st.button("➕ Thêm câu Đúng/Sai") and qtxt:
                    st.session_state.tmp_q.append({"type": "DS", "text": qtxt, "score": 1.0, "sub_questions": subs, "answers": ans_ds})
                    st.success("Đã thêm câu Đúng/Sai!")
            else:
                qsc = st.number_input("Điểm tối đa:", 0.25, 10.0, 2.0, 0.25)
                rb = st.text_area("Đáp án mẫu / Tiêu chí AI:")
                if st.button("➕ Thêm câu Tự luận") and qtxt:
                    st.session_state.tmp_q.append({"type": "TL", "text": qtxt, "score": qsc, "rubric": rb})
                    st.success("Đã thêm câu Tự luận!")
    
            st.info(f"Tổng số câu trong đề đang soạn: {len(st.session_state.tmp_q)} câu")
            if st.button("💾 LƯU TOÀN BỘ ĐỀ THI", type="primary") and ex_name and st.session_state.tmp_q:
                exams = json.load(open("exams.json", encoding="utf-8"))
                exams[ex_name] = {"duration": int(ex_time), "questions": st.session_state.tmp_q}
                json.dump(exams, open("exams.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                st.session_state.tmp_q = []
                st.success(f"Đã lưu đề '{ex_name}'!")
    
        with t3:
            exams = json.load(open("exams.json", encoding="utf-8"))
            if exams:
                edn = st.selectbox("Chọn đề sửa:", list(exams.keys()))
                raw_exam = exams[edn]
                cur_dur = raw_exam["duration"] if isinstance(raw_exam, dict) else 15
                cur_qs = raw_exam["questions"] if isinstance(raw_exam, dict) else raw_exam
                new_dur = st.number_input("Thời gian làm bài (phút):", 1, 180, int(cur_dur), key=f"dur_{edn}")
                if st.button("🗑️ Xóa đề này"):
                    del exams[edn]
                    json.dump(exams, open("exams.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                    st.rerun()
                up_q = []
                for i, q in enumerate(cur_qs):
                    st.markdown(f"**--- Câu {i+1} ({q['type']}) ---**")
                    nt = st.text_area(f"Nội dung câu {i+1}:", q["text"], key=f"t_{edn}_{i}")
                    if q["type"] == "TN":
                        ns = st.number_input(f"Điểm câu {i+1}:", 0.1, 10.0, float(q["score"]), 0.05, key=f"s_{edn}_{i}")
                        c1, c2 = st.columns(2)
                        na, nb = c1.text_input("A:", q["options"]["A"], key=f"a_{edn}_{i}"), c2.text_input("B:", q["options"]["B"], key=f"b_{edn}_{i}")
                        nc, nd = c1.text_input("C:", q["options"]["C"], key=f"c_{edn}_{i}"), c2.text_input("D:", q["options"]["D"], key=f"d_{edn}_{i}")
                        ncr = st.selectbox("Đúng:", ["A", "B", "C", "D"], index=["A", "B", "C", "D"].index(q["correct"]), key=f"cr_{edn}_{i}")
                        up_q.append({"type": "TN", "text": nt, "score": ns, "options": {"A": na, "B": nb, "C": nc, "D": nd}, "correct": ncr})
                    elif q["type"] == "DS":
                        nsubs, nans = {}, {}
                        for k in ["a", "b", "c", "d"]:
                            c1, c2 = st.columns([3, 1])
                            nsubs[k] = c1.text_input(f"Ý {k}):", q["sub_questions"][k], key=f"eds_{edn}_{i}_{k}")
                            nans[k] = c2.selectbox(f"Đáp án {k}):", ["Đúng", "Sai"], index=["Đúng", "Sai"].index(q["answers"][k]), key=f"eda_{edn}_{i}_{k}")
                        up_q.append({"type": "DS", "text": nt, "score": 1.0, "sub_questions": nsubs, "answers": nans})
                    else:
                        ns = st.number_input(f"Điểm câu {i+1}:", 0.25, 10.0, float(q["score"]), 0.25, key=f"s_{edn}_{i}")
                        nrb = st.text_area("Tiêu chí AI:", q.get("rubric", ""), key=f"rb_{edn}_{i}")
                        up_q.append({"type": "TL", "text": nt, "score": ns, "rubric": nrb})
                if st.button("💾 LƯU THAY ĐỔI", type="primary"):
                    exams[edn] = {"duration": int(new_dur), "questions": up_q}
                    json.dump(exams, open("exams.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
                    st.success("Đã cập nhật đề thi!")
        with t4:
            st.subheader("📊 Bảng Điểm, Xuất Excel & In Bài Làm PDF")
            df_r = pd.read_csv("results.csv")
            if df_r.empty:
                st.info("Chưa có dữ liệu điểm nào.")
            else:
                col_loc1, col_loc2 = st.columns(2)
                ds_lop_diem = ["Tất cả các lớp"] + sorted(df_r["Lop"].astype(str).unique().tolist())
                ds_de_diem = ["Tất cả bài kiểm tra"] + sorted(df_r["TenDe"].astype(str).unique().tolist())
                chon_lop_xem = col_loc1.selectbox("Lọc theo Lớp:", ds_lop_diem)
                chon_de_xem = col_loc2.selectbox("Lọc theo Bài kiểm tra:", ds_de_diem)
                df_hien_thi = df_r.copy()
                if chon_lop_xem != "Tất cả các lớp":
                    df_hien_thi = df_hien_thi[df_hien_thi["Lop"].astype(str) == chon_lop_xem]
                if chon_de_xem != "Tất cả bài kiểm tra":
                    df_hien_thi = df_hien_thi[df_hien_thi["TenDe"].astype(str) == chon_de_xem]
                
                st.dataframe(df_hien_thi.drop(columns=["ChiTietBaiLam"], errors="ignore"), use_container_width=True)
                ten_file = f"Diem_{chon_lop_xem}_{chon_de_xem}.csv".replace(" ", "_")
                st.download_button(f"📥 Tải bảng điểm Excel ({len(df_hien_thi)} HS)", df_hien_thi.drop(columns=["ChiTietBaiLam"], errors="ignore").to_csv(index=False).encode("utf-8-sig"), ten_file, "text/csv")
    
                st.divider()
                st.markdown("#### 📄 Xuất file PDF bài làm & kết quả chi tiết của học sinh")
                if not df_hien_thi.empty:
                    ds_chon_pdf = [f"{idx} - {r['HoTen']} (Lớp {r['Lop']} - {r['TenDe']})" for idx, r in df_hien_thi.iterrows()]
                    muc_chon = st.selectbox("Chọn học sinh cần xuất phiếu PDF:", ds_chon_pdf)
                    idx_chon = int(muc_chon.split(" - ")[0])
                    row_hs = df_hien_thi.loc[idx_chon].to_dict()
                    pdf_bytes = create_pdf_report(row_hs)
                    ten_pdf = f"BaiLam_{row_hs['Lop']}_{row_hs['HoTen']}.pdf".replace(" ", "_")
                    st.download_button("📄 Tải phiếu bài làm & kết quả (PDF)", data=pdf_bytes, file_name=ten_pdf, mime="application/pdf", type="primary")

elif role == "Học sinh làm bài":
    st.title("✍️ Khu Vực Làm Bài Kiểm Tra")
    df_s = pd.read_csv("students.csv", dtype=str)
    exams = json.load(open("exams.json", encoding="utf-8"))
    try:
        secret_key = st.secrets["GEMINI_API_KEY"]
    except Exception:
        secret_key = ""

    if df_s.empty or not exams:
        st.warning("Chưa có danh sách lớp hoặc đề thi.")
    else:
        if "stu_logged_in" not in st.session_state:
            st.session_state.stu_logged_in = False

        if not st.session_state.stu_logged_in:
            st.subheader("🔐 Đăng nhập vào phòng thi")
            c1, c2, c3 = st.columns(3)
            sel_lop = c1.selectbox("1. Chọn Lớp:", sorted(df_s["Lop"].unique()))
            ds_ten_lop = df_s[df_s["Lop"] == sel_lop]["HoTen"].tolist()
            sel_ten = c2.selectbox("2. Chọn Họ Tên:", ds_ten_lop)
            in_pass = c3.text_input("3. Nhập Mật khẩu:", type="password")

            if st.button("🔐 Đăng nhập", type="primary"):
                real_pass = df_s[(df_s["Lop"] == sel_lop) & (df_s["HoTen"] == sel_ten)]["MatKhau"].values[0]
                if in_pass.strip() == str(real_pass).strip():
                    st.session_state.stu_logged_in = True
                    st.session_state.stu_lop = sel_lop
                    st.session_state.stu_ten = sel_ten
                    st.session_state.exam_started = False
                    st.rerun()
                else:
                    st.error("❌ Mật khẩu không chính xác!")
        else:
            s_lop = st.session_state.stu_lop
            s_ten = st.session_state.stu_ten
            col_info1, col_info2 = st.columns([4, 1])
            col_info1.success(f"👤 Học sinh: **{s_ten}** | Lớp: **{s_lop}**")
            if col_info2.button("🚪 Đăng xuất"):
                st.session_state.stu_logged_in = False
                st.session_state.exam_started = False
                st.rerun()

            df_r = pd.read_csv("results.csv", dtype=str)
            de_da_lam = df_r[(df_r["Lop"] == s_lop) & (df_r["HoTen"] == s_ten)]["TenDe"].tolist()
            de_chua_lam = [ten_de for ten_de in exams.keys() if ten_de not in de_da_lam]

            if not de_chua_lam:
                st.info("🎉 Em đã hoàn thành tất cả các bài kiểm tra hiện có!")
            else:
                if "exam_started" not in st.session_state:
                    st.session_state.exam_started = False

                if not st.session_state.exam_started:
                    s_de = st.selectbox("Chọn bài kiểm tra cần làm:", de_chua_lam)
                    api_k = secret_key if secret_key else st.text_input("Mã phòng thi (Gemini API Key):", type="password")
                    raw_exam = exams[s_de]
                    duration_min = raw_exam["duration"] if isinstance(raw_exam, dict) else 15
                    st.warning(f"⚠️ Thời gian làm bài **{duration_min} phút**. Không thoát màn hình hoặc mở tab khác (trừ **2.0 điểm/lần** vi phạm)!")
                    if st.button("▶️ BẮT ĐẦU LÀM BÀI", type="primary"):
                        if not api_k:
                            st.error("Vui lòng nhập mã phòng thi!")
                        else:
                            st.session_state.current_exam = s_de
                            st.session_state.current_api = api_k
                            st.session_state.exam_started = True
                            st.session_state.start_ts = int(time.time())
                            st.rerun()
                else:
                    s_de = st.session_state.current_exam
                    api_k = st.session_state.current_api
                    raw_exam = exams[s_de]
                    duration_min = raw_exam["duration"] if isinstance(raw_exam, dict) else 15
                    qs = raw_exam["questions"] if isinstance(raw_exam, dict) else raw_exam

                    session_id = str(st.session_state.get("start_ts", 0))
                    rem_sec = max(0, duration_min * 60 - int(time.time() - st.session_state.start_ts))

                    components.html(f"""
                    <div style="background:#fff3cd; border:2px solid #ffc107; padding:12px; border-radius:8px; font-family:sans-serif;">
                        <div style="display:flex; justify-content:space-between; align-items:center;">
                            <div style="font-size:18px; font-weight:bold; color:#856404;">⏳ Thời gian còn lại: <span id="timer" style="color:#d9534f; font-size:22px;">--:--</span></div>
                            <div style="font-size:16px; font-weight:bold; color:#dc3545;">🚨 Thoát màn hình: <span id="v_count">0</span> lần (Phạt: <span id="v_pen">0</span>đ)</div>
                        </div>
                        <div id="warn_box" style="display:none; margin-top:8px; padding:6px 10px; background:#f8d7da; color:#721c24; border-radius:4px; font-weight:bold; font-size:14px;">
                            ⚠️ CẢNH BÁO GIAN LẬN: Em vừa rời khỏi màn hình làm bài! Hệ thống đã ghi nhận trừ 2.0 điểm.
                        </div>
                    </div>
                    <script>
                        const pWin = window.parent, pDoc = pWin.document, storageKey = 'exam_v_{session_id}';
                        let sec = {rem_sec}; pWin._isSubmitting = false;
                        function syncViolations() {{
                            let v = parseInt(sessionStorage.getItem(storageKey) || '0');
                            document.getElementById('v_count').innerText = v;
                            document.getElementById('v_pen').innerText = v * 2;
                            if (v > 0) document.getElementById('warn_box').style.display = 'block';
                            const inp = pDoc.querySelector('input[aria-label="V_TRACKER"]');
                            if (inp) {{
                                Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set.call(inp, v.toString());
                                inp.dispatchEvent(new Event('input', {{ bubbles: true }}));
                            }}
                        }}
                        if (pWin._visHandler) pDoc.removeEventListener("visibilitychange", pWin._visHandler);
                        pWin._visHandler = function() {{
                            if (pDoc.hidden && !pWin._isSubmitting) {{
                                let v = parseInt(sessionStorage.getItem(storageKey) || '0') + 1;
                                sessionStorage.setItem(storageKey, v);
                                syncViolations();
                            }}
                        }};
                        pDoc.addEventListener("visibilitychange", pWin._visHandler); syncViolations();
                        setInterval(() => {{
                            if (sec > 0) sec--;
                            let m = Math.floor(sec / 60), s = sec % 60;
                            document.getElementById('timer').innerText = (m<10?'0':'')+m+':'+(s<10?'0':'')+s;
                            if (sec === 0 && !pWin._isSubmitting) {{
                                pWin._isSubmitting = true;
                                pDoc.querySelectorAll('button').forEach(b => {{ if (b.innerText.includes('NỘP BÀI')) b.click(); }});
                            }}
                        }}, 1000);
                    </script>
                    """, height=110)


                    v_str = st.text_input("V_TRACKER", value="0", label_visibility="collapsed")
                    st.markdown("<style>div[data-testid='stTextInput']:has(input[aria-label='V_TRACKER']){display:none !important;}</style>", unsafe_allow_html=True)

                    with st.form("exam_form"):
                        st.subheader(f"📝 Bài thi: {s_de}")
                        ans_map = {}
                        for i, q in enumerate(qs):
                            st.markdown(f"**Câu {i+1} ({q['score']}đ):** {q['text']}")
                            if q["type"] == "TN":
                                opts = [f"{k}. {v}" for k, v in q["options"].items()]
                                chon = st.radio("Chọn đáp án:", opts, key=f"q_{i}", index=None)
                                ans_map[i] = chon.split(".")[0] if chon else ""
                            elif q["type"] == "DS":
                                sub_ans = {}
                                for k in ["a", "b", "c", "d"]:
                                    c_txt, c_rad = st.columns([3, 1])
                                    c_txt.write(f"**{k})** {q['sub_questions'][k]}")
                                    sub_ans[k] = c_rad.radio(f"Chọn {k}):", ["Đúng", "Sai"], key=f"q_{i}_{k}", index=None, horizontal=True, label_visibility="collapsed")
                                ans_map[i] = sub_ans
                            else:
                                ans_map[i] = st.text_area("Trả lời:", key=f"q_{i}")
                        submitted = st.form_submit_button("🚀 NỘP BÀI & CHẤM ĐIỂM", type="primary")

                    if submitted:
                        with st.spinner("Đang chấm điểm..."):
                            d_tn, d_tl, fbs, chi_tiet = 0.0, 0.0, [], []
                            bang_diem_ds = {0: 0.0, 1: 0.1, 2: 0.25, 3: 0.5, 4: 1.0}
                            for i, q in enumerate(qs):
                                a = ans_map.get(i, "")
                                if q["type"] == "TN":
                                    dung = (a == q["correct"])
                                    if dung:
                                        d_tn += q["score"]
                                    chi_tiet.append(f"Câu {i+1} (TN): {q['text']}\n   -> HS chọn: {a or 'Bỏ trống'} | Đáp án đúng: {q['correct']} ({'Đúng' if dung else 'Sai'})")
                                elif q["type"] == "DS":
                                    so_y_dung = sum(1 for k in ["a", "b", "c", "d"] if a.get(k) == q["answers"][k])
                                    d_tn += bang_diem_ds[so_y_dung]
                                    chi_tiet.append(f"Câu {i+1} (Đ/S): {q['text']}\n   -> HS chọn: {a} | Đúng {so_y_dung}/4 ý (+{bang_diem_ds[so_y_dung]}đ)")
                                else:
                                    sc, fb = grade_ai(api_k, q["text"], q["rubric"], q["score"], a)
                                    d_tl += sc
                                    fbs.append(f"Câu {i+1}: {fb} ({sc}đ)")
                                    chi_tiet.append(f"Câu {i+1} (TL - {sc}/{q['score']}đ): {q['text']}\n   -> Bài làm HS: {a or 'Bỏ trống'}\n   -> Nhận xét: {fb}")

                            so_lan_thoat = int(v_str) if v_str.isdigit() else 0
                            diem_tru = so_lan_thoat * 2.0
                            d_tn = round(d_tn, 2)
                            tong = max(0.0, round(d_tn + d_tl - diem_tru, 2))
                            if so_lan_thoat > 0:
                                fbs.insert(0, f"Vi phạm thoát màn hình {so_lan_thoat} lần (-{diem_tru}đ)")

                            row_dict = {"Lop": s_lop, "HoTen": s_ten, "TenDe": s_de, "DiemTN": d_tn, "DiemTL": d_tl, "DiemTru": diem_tru, "TongDiem": tong, "NhanXetAI": " | ".join(fbs), "ChiTietBaiLam": "\n\n".join(chi_tiet)}
                            df_r_save = pd.read_csv("results.csv")
                            pd.concat([df_r_save, pd.DataFrame([row_dict])], ignore_index=True).to_csv("results.csv", index=False)
                            st.session_state.exam_started = False
                            st.success(f"Hoàn thành! Tổng điểm: {tong} (TN: {d_tn}đ | TL: {d_tl}đ | Trừ vi phạm: -{diem_tru}đ)")
                            st.download_button("📄 Tải phiếu bài làm & kết quả của em (PDF)", data=create_pdf_report(row_dict), file_name=f"KetQua_{s_ten}.pdf", mime="application/pdf")
