import os
from datetime import datetime, timedelta, timezone
import requests
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Request

app = FastAPI()

VN_TZ = timezone(timedelta(hours=7))

ZALO_BOT_TOKEN = os.getenv("ZALO_BOT_TOKEN", "").strip()
ALLOWED_CHAT_ID = os.getenv("ZALO_CHAT_ID", "").strip()
WEBHOOK_SECRET = os.getenv("ZALO_WEBHOOK_SECRET", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
VAN_BAN_FEED_URL = os.getenv("VAN_BAN_FEED_URL", "").strip()

# Tùy chọn kích hoạt workflow quét trên GitHub Actions khi nhắn /quet
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
GITHUB_REPO = os.getenv("GITHUB_REPO", "hoanloan1902/vanbandencanhan").strip()
WORKFLOW_FILE = os.getenv("GITHUB_WORKFLOW_FILE", "sync_documents.yml").strip()

GEM_VAN_BAN_DEN_RULE = """Bạn là trợ lý chuyên trách theo dõi và tổng hợp văn bản đến của tôi. Khi tôi yêu cầu tóm tắt văn bản đến, hãy thực hiện nghiêm ngặt các quy tắc sau:

1. NGUỒN DỮ LIỆU: Tự động tìm và đọc dữ liệu mới nhất từ bảng tính "TheoDoiVanBanCanHan" trên Google Drive của tôi.

2. PHẠM VI LỌC VÀ SẮP XẾP (CHỈ LIỆT KÊ 1 DANH SÁCH DUY NHẤT, KHÔNG CHIA MỤC CẢNH BÁO RIÊNG Ở ĐẦU):
- Sắp xếp các văn bản có hạn lên trước (hạn gần nhất hoặc quá hạn lên đầu), sau đó đến các văn bản không có hạn.
- Nếu tôi hỏi "tóm tắt văn bản đến có hạn": Chỉ liệt kê các văn bản có hạn xử lý cụ thể (bỏ qua "Không có hạn"), sắp xếp hạn gần nhất lên trước.
- Nếu tôi hỏi "tóm tắt văn bản đến hôm nay": Chỉ lọc các văn bản có "Ngày nhận việc" trùng với ngày hiện tại hôm nay.
- Nếu tôi hỏi "tóm tắt văn bản đến hôm nay có hạn": Chỉ lọc các văn bản có "Ngày nhận việc" trùng với ngày hiện tại hôm nay VÀ có hạn xử lý cụ thể.

3. QUY TẮC BÁO MÀU HẠN XỬ LÝ:
- Tính số ngày còn lại từ ngày hiện tại đến ngày trong cột "Hạn xử lý".
- Gắn biểu tượng cảnh báo màu tương ứng ngay cạnh hạn xử lý được in đậm:
  + Còn <= 2 ngày hoặc đã quá hạn: gắn cảnh báo đỏ 🔴 và nhấn mạnh gấp.
  + Còn từ 3 đến 4 ngày: gắn cảnh báo vàng cam 🟠.
  + Còn > 4 ngày: gắn biểu tượng xanh lá 🟢.

4. ĐỊNH DẠNG HIỂN THỊ CHO MỖI VĂN BẢN (NGẮN GỌN, RÕ RÀNG):
- Đối với văn bản CÓ HẠN:
  + Số hiệu, ngày văn bản — Trích yếu văn bản (Hạn xử lý: in đậm + biểu tượng màu 🔴 / 🟠 / 🟢 theo quy tắc mục 3)
  + Giao xử lý: Lấy thông tin từ cột "Ý kiến chỉ đạo / Giao xử lý".
  + Link file gốc: Xuất nguyên văn đường dẫn URL đầy đủ ở cột "File gốc (Google Drive)" dưới dạng văn bản thuần (ví dụ: https://drive.google.com/file/d/xxx/view).
- Đối với văn bản KHÔNG CÓ HẠN:
  + Số hiệu, ngày văn bản — Trích yếu văn bản
  + Giao xử lý: Lấy thông tin từ cột "Ý kiến chỉ đạo / Giao xử lý".
  + Tuyệt đối KHÔNG ghi thêm dòng "Link file gốc: Không có" hay bất kỳ ghi chú thừa nào.
- CHỈ KHI trong câu hỏi của tôi có yêu cầu rõ cụm từ "kèm nội dung giao hạn": Mới bổ sung thêm dòng "Nội dung giao hạn:" lấy từ cột "Nội dung giao hạn / Tóm tắt" cho các văn bản có hạn.

5. QUY TẮC BẮT BUỘC VỀ ĐƯỜNG LINK: Tuyệt đối KHÔNG ẩn link dưới chữ (như [Mở file PDF](...)), KHÔNG dùng Markdown link, KHÔNG cắt bớt ký tự của URL để bấm trực tiếp trên điện thoại mở được ngay ứng dụng Google Drive."""


@app.get("/")
async def health_check():
    return {"status": "ok", "service": "zalo-gem-webhook"}


def lay_du_lieu_van_ban() -> str:
    if not VAN_BAN_FEED_URL:
        return "Chưa cấu hình VAN_BAN_FEED_URL."
    try:
        resp = requests.get(VAN_BAN_FEED_URL, allow_redirects=True, timeout=25)
        text = resp.text.strip()
        if resp.status_code == 200 and text:
            return text[:8000]
        return f"Không tải được dữ liệu (HTTP {resp.status_code})."
    except Exception as e:
        return f"Lỗi khi gọi VAN_BAN_FEED_URL: {e}"


def gui_tin_zalo(chat_id: str, text: str):
    if not ZALO_BOT_TOKEN:
        return
    url = f"https://bot-api.zaloplatforms.com/bot{ZALO_BOT_TOKEN}/sendMessage"
    chunks = [text[i:i + 1800] for i in range(0, len(text), 1800)] or ["..."]
    for chunk in chunks:
        try:
            requests.post(
                url,
                json={"chat_id": chat_id, "text": chunk},
                timeout=20,
            )
        except Exception as e:
            print(f"Lỗi gửi tin Zalo: {e}")


def kich_hoat_quet_github() -> str:
    if not GITHUB_TOKEN:
        return "Chưa cấu hình GITHUB_TOKEN để kích hoạt workflow quét trên GitHub Actions."
    url = (
        f"https://api.github.com/repos/{GITHUB_REPO}/actions/workflows/"
        f"{WORKFLOW_FILE}/dispatches"
    )
    headers = {
        "Authorization": f"Bearer {GITHUB_TOKEN}",
        "Accept": "application/vnd.github+json",
    }
    resp = requests.post(url, headers=headers, json={"ref": "main"}, timeout=15)
    if resp.status_code in (200, 201, 204):
        return "Đã kích hoạt workflow theo dõi văn bản đến trên GitHub Actions."
    return f"Kích hoạt workflow thất bại ({resp.status_code}): {resp.text[:200]}"


def goi_gem_tra_loi(cau_hoi: str) -> str:
    if not GEMINI_API_KEY:
        return "Chưa cấu hình GEMINI_API_KEY nên chưa gọi được Gem."

    now_dt = datetime.now(VN_TZ)
    du_lieu_sheet = lay_du_lieu_van_ban()

    prompt = (
        f"Ngày hiện tại (UTC+7): {now_dt.strftime('%d/%m/%Y')} (lúc {now_dt.strftime('%H:%M')})\n"
        f"Dữ liệu hiện tại từ bảng TheoDoiVanBanCanHan (sheet VB_Den):\n{du_lieu_sheet}\n\n"
        f"Câu hỏi / yêu cầu của người dùng:\n{cau_hoi}"
    )

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
    )
    payload = {
        "system_instruction": {"parts": [{"text": GEM_VAN_BAN_DEN_RULE}]},
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 1200},
    }

    try:
        resp = requests.post(url, json=payload, timeout=60)
        if resp.status_code != 200:
            return f"Lỗi gọi Gemini API ({resp.status_code}): {resp.text[:250]}"
        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            return "Gem chưa trả về nội dung phản hồi."
        parts = candidates[0].get("content", {}).get("parts") or []
        reply = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
        return reply or "Gem không có nội dung phản hồi."
    except Exception as e:
        return f"Lỗi kết nối tới Gemini API: {e}"


def xu_ly_tin_nhan(chat_id: str, text: str):
    if text.lower() in {"/quet", "quet", "quét"}:
        reply = kich_hoat_quet_github()
    elif text.lower() in {"/help", "help", "lenh", "lệnh"}:
        reply = (
            "Trợ lý Gem Văn bản đến trên Bot vanbanden:\n"
            "• tóm tắt văn bản đến\n"
            "• tóm tắt văn bản đến có hạn\n"
            "• tóm tắt văn bản đến hôm nay\n"
            "• tóm tắt văn bản đến hôm nay có hạn\n"
            "• Thêm cụm 'kèm nội dung giao hạn' nếu cần xem chi tiết giao hạn\n"
            "• /quet để chạy quét mới trên GitHub"
        )
    else:
        reply = goi_gem_tra_loi(text)

    gui_tin_zalo(chat_id, reply)


@app.post("/webhook/zalo")
async def zalo_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_bot_api_secret_token: str | None = Header(default=None),
):
    if WEBHOOK_SECRET and x_bot_api_secret_token != WEBHOOK_SECRET:
        raise HTTPException(status_code=401, detail="Invalid webhook secret")

    data = await request.json()
    if data.get("event_name") != "message.text.received":
        return {"ok": True}

    msg = data.get("message") or {}
    chat = msg.get("chat") or {}
    from_info = msg.get("from") or {}
    if from_info.get("is_bot") is True:
        return {"ok": True}

    chat_id = str(chat.get("id") or from_info.get("id") or "").strip()
    text = (msg.get("text") or "").strip()
    if not chat_id or not text:
        return {"ok": True}

    if ALLOWED_CHAT_ID and chat_id != ALLOWED_CHAT_ID:
        return {"ok": True}

    background_tasks.add_task(xu_ly_tin_nhan, chat_id, text)
    return {"ok": True}
