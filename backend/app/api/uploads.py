"""
讀取使用者上傳的圖片（my-first-business#644）

所有上傳點共用：只接受 image/*、最多 MAX_IMAGE_BYTES、空檔拒絕；最多只讀上限 +1
bytes 進記憶體。後端只有一個 worker，一個超大檔就能撐爆記憶體讓服務重啟，
重啟又會讓記憶體裡的限流和登入鎖歸零。

呼叫端要在花錢（預扣額度、上傳 Cloudinary、呼叫 Claude）之前先讀。
"""
from typing import Optional

from fastapi import HTTPException, UploadFile

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGES_PER_REQUEST = 3
# 整個請求的上限（main.py 依 Content-Length 擋）：3 張圖加表單欄位
MAX_REQUEST_BYTES = MAX_IMAGES_PER_REQUEST * MAX_IMAGE_BYTES + 1024 * 1024


async def read_image(file: UploadFile) -> bytes:
    if not (file.content_type or "").lower().startswith("image/"):
        raise HTTPException(status_code=422, detail="只接受圖片檔案")
    data = await file.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="圖片過大，上限 10 MB")
    if not data:
        raise HTTPException(status_code=422, detail="檔案是空的")
    return data


async def read_optional_image(file: Optional[UploadFile]) -> Optional[bytes]:
    """選填的圖：沒選檔案回 None（瀏覽器送的沒有檔名的空欄位，FastAPI 也會給 None）。"""
    if file is None:
        return None
    return await read_image(file)
