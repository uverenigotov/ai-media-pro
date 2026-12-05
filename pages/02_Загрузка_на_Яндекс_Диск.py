"""Streamlit page for sending existing media-library assets to Yandex Disk."""
from pathlib import Path
import os
import streamlit as st

from media_library import (
    ensure_media_schema,
    get_media_asset,
    list_media_assets,
    read_media_asset,
)
from yandex_disk_upload import upload_file_to_yandex_disk

APP_DIR = Path(__file__).resolve().parents[1]
DB_FILE = APP_DIR / "smm_planner.db"
BRIDGE_DEFAULT = "https://functions.yandexcloud.net/d4e2o08spvmfn60pl3dg"

st.set_page_config(page_title="Загрузка на Яндекс Диск · AI MEDIA PRO", page_icon="☁️", layout="wide")
ensure_media_schema(DB_FILE, APP_DIR)

st.title("☁️ Загрузка медиаматериалов на Яндекс Диск")
st.caption("Отправка копии выбранного файла из медиатеки AI MEDIA PRO в папку «Скрины». Исходный файл в медиатеке не удаляется и не изменяется.")

try:
    api_key = str(st.secrets.get("YANDEX_DISK_BRIDGE_API_KEY", "")).strip()
    bridge_url = str(st.secrets.get("YANDEX_DISK_BRIDGE_URL", BRIDGE_DEFAULT)).strip()
except Exception:
    api_key = ""
    bridge_url = BRIDGE_DEFAULT

if not api_key:
    st.warning("Подключение не настроено. Добавьте существующий YANDEX_DISK_BRIDGE_API_KEY в Streamlit Secrets. Не вставляйте ключ сюда и не сохраняйте его в GitHub.")
    st.stop()

assets = list_media_assets(DB_FILE)
if not assets:
    st.info("Медиатека пока пуста. Сначала добавьте изображение на основной странице AI MEDIA PRO.")
    st.stop()

labels = {f"{item['original_name']} · {item['size_bytes'] / 1024:.1f} КБ · {item['id'][:8]}": item["id"] for item in assets}
selected_label = st.selectbox("Файл из медиатеки", list(labels))
asset = get_media_asset(DB_FILE, labels[selected_label])

if asset:
    st.markdown(f"**Выбран:** {asset['original_name']}  ")
    st.caption(f"Формат: {asset['mime_type']} · Размер: {asset['size_bytes'] / 1024:.1f} КБ · Источник: {asset['source']}")
    target_path = st.text_input(
        "Путь и имя файла внутри папки «Скрины»",
        value=asset["original_name"],
        help="Можно указать подпапку, например: Кампания/обложка.png. Папка должна уже существовать на Яндекс Диске.",
    )
    overwrite = st.checkbox(
        "Разрешить замену файла, если такое имя уже существует",
        value=False,
        help="По умолчанию выключено: существующий файл не будет перезаписан.",
    )
    st.warning("Загружается копия. Удаление и изменение исходного файла в медиатеке не выполняются.")
    if st.button("⬆️ Отправить копию на Яндекс Диск", type="primary"):
        try:
            file_bytes = read_media_asset(APP_DIR, asset)
            with st.spinner("Передаём файл напрямую на Яндекс Диск..."):
                result = upload_file_to_yandex_disk(
                    file_bytes,
                    target_path,
                    content_type=asset["mime_type"],
                    api_key=api_key,
                    bridge_url=bridge_url,
                    overwrite=overwrite,
                )
            st.success(f"Файл загружен: Скрины/{result['path']} · {result['size'] / 1024:.1f} КБ")
            st.caption(f"Подтверждение Яндекс Диска: HTTP {result['upload_status']}.")
        except Exception as exc:
            st.error(f"Не удалось загрузить файл: {exc}")

st.markdown("---")
st.caption("Большие файлы передаются по временной HTTPS-ссылке Яндекс Диска. Ключ доступа отправляется только мосту; в запросе PUT к временной ссылке ключ не передаётся.")
