"""學員個人資料遮罩（系統檢視員專用）。

規格
1. 姓名
   - 中文 2 字：遮第 2 字（王明 -> 王*）
   - 中文 3 字：遮中間字（王小明 -> 王*明）
   - 中文 4 字以上：保留頭尾，中間全遮（歐陽小明 -> 歐**明）
   - 英文：每個單字保留前 2 碼，其餘以 *** 取代（Vinny Huang -> Vi*** Hu***）
2. 信箱：@ 前保留 2~3 碼 + *** + 完整網域（vinny.huang@gmail.com -> vin***@gmail.com）；
   @ 前長度 <= 3 時只保留第 1 碼（amy@gmail.com -> a***@gmail.com）
3. 手機：去除連字號後保留前 4 碼與末 3 碼（0912345678 -> 0912***678）；
   格式不符或長度不足 7 碼時只保留前 2 碼，其餘遮罩

已遮罩過的值（含 *）不會重複遮罩。
"""
import re

CJK = re.compile(r"[㐀-鿿豈-﫿]")
TW_MOBILE = re.compile(r"09\d{8}")

NAME_KEYS = {"user_name", "student_name", "nickname", "real_name", "challenger_name", "player_name"}
EMAIL_KEYS = {"email", "user_email", "email_backup", "email_pathdemy", "student_email", "backup_email"}
PHONE_KEYS = {"phone", "mobile", "user_phone", "student_phone", "cellphone"}
PERSON_HINTS = EMAIL_KEYS | PHONE_KEYS | NAME_KEYS | {"user_id", "student_id", "platform_id", "account_type"}
# 建立者／修改者（管理員）：*_name 為姓名，created_by / updated_by 為帳號（通常是信箱）。
# 這些欄位不列入 PERSON_HINTS，避免把分類名稱等一般資料誤判為個人資料。
AUDIT_NAME_KEYS = {"created_by_name", "updated_by_name", "graded_by_name", "creator_name", "editor_name",
                   "modified_by_name", "operator_name", "admin_name"}
AUDIT_ACCOUNT_KEYS = {"created_by", "updated_by", "graded_by", "modified_by", "operator"}


def mask_name(value):
    if not isinstance(value, str) or not value.strip() or "*" in value:
        return value
    text = value.strip()
    if CJK.search(text):
        chars = re.sub(r"\s+", "", text)
        if len(chars) == 1:
            return "*"
        if len(chars) == 2:
            return chars[0] + "*"
        if len(chars) == 3:
            return chars[0] + "*" + chars[2]
        return chars[0] + "*" * (len(chars) - 2) + chars[-1]
    return " ".join(word[:2] + "***" for word in text.split())


def mask_email(value):
    if not isinstance(value, str) or not value.strip() or "*" in value:
        return value
    text = value.strip()
    if "@" not in text:
        return text[:1] + "***"
    local, domain = text.rsplit("@", 1)
    if len(local) <= 3:
        keep = local[:1]
    elif len(local) <= 5:
        keep = local[:2]
    else:
        keep = local[:3]
    return f"{keep}***@{domain}"


def mask_phone(value):
    if value is None or "*" in str(value):
        return value
    text = str(value).strip()
    if not text:
        return value
    digits = re.sub(r"[\s\-()（）.]", "", text)
    if digits.startswith("+886"):
        digits = "0" + digits[4:]
    elif digits.startswith("886") and len(digits) == 12:
        digits = "0" + digits[3:]
    if TW_MOBILE.fullmatch(digits):
        return digits[:4] + "***" + digits[-3:]
    return digits[:2] + "***"


def mask_data(data, skip_keys=()):
    """遞迴遮罩 dict / list 中的學員姓名、信箱與手機。"""
    if isinstance(data, list):
        return [mask_data(item, skip_keys) for item in data]
    if isinstance(data, tuple):
        return tuple(mask_data(item, skip_keys) for item in data)
    if hasattr(data, "keys") and not isinstance(data, dict):
        try:
            data = {key: data[key] for key in data.keys()}
        except Exception:
            return data
    if not isinstance(data, dict):
        return data
    person = bool(PERSON_HINTS & set(data.keys()))
    result = {}
    for key, value in data.items():
        if key in skip_keys:
            result[key] = value
        elif key in EMAIL_KEYS and isinstance(value, str):
            result[key] = mask_email(value)
        elif key in PHONE_KEYS and isinstance(value, (str, int)):
            result[key] = mask_phone(value)
        elif key in AUDIT_NAME_KEYS and isinstance(value, str):
            result[key] = mask_name(value)
        elif key in AUDIT_ACCOUNT_KEYS and isinstance(value, str):
            result[key] = mask_email(value) if "@" in value else mask_name(value)
        elif (key in NAME_KEYS or (key == "name" and person)) and isinstance(value, str):
            result[key] = mask_name(value)
        else:
            result[key] = mask_data(value, skip_keys)
    return result
